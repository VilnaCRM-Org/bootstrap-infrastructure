"""Unit tests of the personal kube credentials helper (issue 751).

The system ``openssl`` runs on throwaway keys in a temporary directory.
"""

from __future__ import annotations

import base64
import stat
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import contabo_kube_access as access  # noqa: E402

LOGIN = "octo-admin"


def _run(directory: Path, command: str, *extra: str, login: str = LOGIN) -> int:
    arguments = ["--environment", "test", "--login", login]
    return access.main([command, *arguments, "--directory", str(directory), *extra])


def _authority(directory: Path) -> tuple[Path, Path]:
    """Create a throwaway certificate authority."""
    key, certificate = directory / "ca.pkey", directory / "ca.crt"
    curve = ("-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes")
    output = ("-keyout", str(key), "-out", str(certificate))
    access.openssl("req", "-x509", *curve, "-subj", "/CN=ca", *output)
    return key, certificate


def _sign(home: Path, csr: Path) -> Path:
    """Sign the request with the throwaway authority and return its certificate."""
    key, certificate = _authority(home)
    authority = ("-CA", str(certificate), "-CAkey", str(key), "-set_serial", "7")
    target = home / "test-octo-admin.crt"
    arguments = ("-req", "-in", str(csr), *authority, "-days", "1")
    access.openssl("x509", *arguments, "-out", str(target))
    return certificate


def _request_as(home: Path, subject: str) -> Path:
    """Return a request of the same key that carries another subject."""
    key, csr = home / "test-octo-admin.key", home / "foreign.csr"
    named = ("-key", str(key), "-subj", subject)
    access.openssl("req", "-new", *named, "-out", str(csr))
    return csr


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """Return a directory with a fresh key and request."""
    directory = tmp_path / "kube"
    assert _run(directory, "request") == 0
    return directory


def test_request_keeps_the_key_private_and_is_never_repeated(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    key = home / "test-octo-admin.key"
    before = key.read_bytes()
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert stat.S_IMODE(home.stat().st_mode) == 0o700
    assert "PRIVATE KEY" not in capsys.readouterr().out
    assert _run(home, "request") == 1
    assert "move it away" in capsys.readouterr().err
    assert key.read_bytes() == before


def test_request_refuses_a_git_repository_and_a_bad_login(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".git").mkdir()
    assert _run(tmp_path / "a" / "b", "request") == 1
    assert "inside a git repository" in capsys.readouterr().err
    assert _run(tmp_path, "request", login="x/CN=root") == 1
    assert "GitHub login" in capsys.readouterr().err
    assert not (tmp_path / "a").exists()


def test_manifest_asks_for_a_short_client_certificate(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    assert _run(home, "manifest") == 0
    document = yaml.safe_load(capsys.readouterr().out)
    spec = document["spec"]
    assert document["metadata"]["name"] == "admin-octo-admin"
    assert spec["signerName"] == "kubernetes.io/kube-apiserver-client"
    assert spec["usages"] == ["client auth"]
    assert spec["expirationSeconds"] == 2592000
    csr = (home / "test-octo-admin.csr").read_bytes()
    assert base64.b64decode(spec["request"]) == csr


def test_kubeconfig_points_at_the_files_and_holds_no_key(home: Path) -> None:
    ca = _sign(home, home / "test-octo-admin.csr")
    assert _run(home, "kubeconfig", "--ca", str(ca)) == 0
    target = home / "test-octo-admin.yaml"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    document = yaml.safe_load(target.read_text("utf-8"))
    assert document["current-context"] == "vilna-test"
    assert document["clusters"][0]["cluster"] == {
        "server": "https://127.0.0.1:16443",
        "certificate-authority": str(ca),
    }
    assert document["users"][0]["user"] == {
        "client-certificate": str(home / "test-octo-admin.crt"),
        "client-key": str(home / "test-octo-admin.key"),
    }


def test_kubeconfig_refuses_a_foreign_certificate(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ca = _sign(home, _request_as(home, f"/O={access.ADMIN_GROUP}/CN=somebody"))
    assert _run(home, "kubeconfig", "--ca", str(ca)) == 1
    assert "another person or group" in capsys.readouterr().err
    ca = _sign(home, _request_as(home, f"/O=system:masters/CN={LOGIN}"))
    assert _run(home, "kubeconfig", "--ca", str(ca)) == 1
    assert "another person or group" in capsys.readouterr().err
    other = tmp_path / "other"
    assert _run(other, "request") == 0
    ca = _sign(home, other / "test-octo-admin.csr")
    assert _run(home, "kubeconfig", "--ca", str(ca)) == 1
    assert "does not belong to the key" in capsys.readouterr().err
    (home / "test-octo-admin.crt").unlink()
    assert _run(home, "kubeconfig", "--ca", str(ca)) == 1
    assert "openssl x509 failed" in capsys.readouterr().err
