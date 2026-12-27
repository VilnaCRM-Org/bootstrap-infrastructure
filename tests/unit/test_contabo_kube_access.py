"""Unit tests of the personal kube credentials helper (issues 751 and 375).

The system ``openssl`` runs on throwaway keys in a temporary directory. No cluster, no
server and no GitHub is contacted: ``kubectl``, the k3s server and the remote are local
stand-ins.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import ssl
import stat
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import contabo_kube_access as access  # noqa: E402

LOGIN = "octo-admin"
SERVER = "var/lib/rancher/k3s/server"
# Empty, and stays after every renewal; only the kernel lock on it counts.
LOCK = "test-octo-admin.lock"


def _run(
    directory: Path,
    command: str,
    *extra: str,
    login: str = LOGIN,
    environment: str = "test",
) -> int:
    arguments = ["--environment", environment, "--login", login]
    return access.main([command, *arguments, "--directory", str(directory), *extra])


def _authority(directory: Path, name: str = "ca") -> tuple[Path, Path]:
    """Create a throwaway certificate authority."""
    key, certificate = directory / f"{name}.pkey", directory / f"{name}.crt"
    curve = ("-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes")
    output = ("-keyout", str(key), "-out", str(certificate))
    access.openssl("req", "-x509", *curve, "-subj", f"/CN={name}", *output)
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
    for login in ("x/CN=root", "agent:octo", "../x", "a'b"):
        assert _run(tmp_path, "request", login=login) == 1
        assert "GitHub login" in capsys.readouterr().err
    assert not (tmp_path / "a").exists()


def test_a_directory_that_others_can_read_is_tightened(tmp_path: Path) -> None:
    directory = tmp_path / "kube"
    directory.mkdir()
    directory.chmod(0o755)
    assert _run(directory, "request") == 0
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700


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


# ---------------------------------------------------------------- the rescue script


@pytest.fixture
def node(tmp_path: Path) -> Path:
    """Return the disk of a node with a throwaway cluster."""
    disk = tmp_path / "disk"
    tls = disk / SERVER / "tls"
    tls.mkdir(parents=True)
    _authority(tls, "client-ca")
    _authority(tls, "server-ca")
    (tls / "client-ca.pkey").rename(tls / "client-ca.key")
    config = disk / "etc/rancher/k3s/config.yaml"
    config.parent.mkdir(parents=True)
    config.write_text("node-name: rehearsal-1\nnode-ip: 10.89.1.1\n")
    return disk


def _git(directory: Path, *arguments: str) -> str:
    command = ["git", "-C", str(directory), *arguments]
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout


def _push_main(checkout: Path) -> None:
    _git(checkout, "add", "--all")
    _git(checkout, "commit", "-q", "-m", "reviewed")
    _git(checkout, "push", "-q", "origin", "HEAD:refs/heads/main")


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Return a checkout with the reviewed files, whose origin is a local folder."""
    remote, folder = tmp_path / "remote", tmp_path / "checkout"
    for repository, options in ((remote, ["--bare"]), (folder, [])):
        repository.mkdir()
        _git(repository, "init", "-q", *options)
    _git(folder, "remote", "add", "origin", str(remote))
    for name, value in (("user.name", "test"), ("user.email", "test@example.org")):
        _git(folder, "config", name, value)
    (folder / "scripts").mkdir()
    for name in access.REVIEWED:
        (folder / name).write_bytes((ROOT / name).read_bytes())
    _push_main(folder)
    monkeypatch.setattr(access, "ROOT", folder)
    return folder


def _boot_rescue(script: Path, disk: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["sh", str(script), str(disk)], capture_output=True, text=True, check=False
    )


def test_rescue_prints_two_lines_that_run_only_the_right_file(
    home: Path, checkout: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    assert _run(home, "rescue") == 0
    script = home / "test-octo-admin.rescue.sh"
    text = script.read_text("utf-8")
    assert "PRIVATE KEY" not in text
    assert not re.search(r"@[A-Z]+@", text)
    lines = capsys.readouterr().out.splitlines()
    digest = hashlib.sha256(script.read_bytes()).hexdigest()
    branch = f"rescue-test-{digest[:8]}"
    url = "https://github.com/VilnaCRM-Org/bootstrap-infrastructure/raw"
    assert lines[1] == f"  wget -O s {url}/{branch}/s"
    assert digest[:24] in lines[2]
    assert lines[-1] == f"  git push origin --delete {branch}"

    def typed(content: str) -> str:
        (tmp_path / "s").write_text(content)
        command = ["sh", "-c", lines[2]]
        return subprocess.run(
            command, cwd=tmp_path, capture_output=True, text=True, check=False
        ).stdout

    assert typed("echo it ran\n") == "WRONG FILE\n"
    lines[2] = lines[2].replace(
        digest[:24], hashlib.sha256(b"echo it ran\n").hexdigest()[:24]
    )
    assert typed("echo it ran\n") == "it ran\n"


def test_rescue_refuses_a_foreign_node_or_request(
    home: Path, tmp_path: Path, checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(home, "rescue", "--node", "main-1") == 1
    assert "main-1 is not a node of test" in capsys.readouterr().err
    foreign = _request_as(home, f"/O={access.ADMIN_GROUP}/CN=somebody")
    foreign.replace(home / "test-octo-admin.csr")
    assert _run(home, "rescue") == 1
    assert "another person or group" in capsys.readouterr().err
    other = tmp_path / "other"
    assert _run(other, "request") == 0
    (other / "test-octo-admin.csr").replace(home / "test-octo-admin.csr")
    assert _run(home, "rescue") == 1
    assert "the request does not belong to the key" in capsys.readouterr().err
    assert not (home / "test-octo-admin.rescue.sh").exists()


@pytest.mark.parametrize("name", access.REVIEWED)
def test_rescue_refuses_files_that_are_not_those_of_main(
    home: Path, checkout: Path, name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    file = checkout / name
    reviewed = file.read_bytes()
    file.write_bytes(reviewed + b"# changed\n")
    assert _run(home, "rescue") == 1
    assert f"{name} differs from origin/main" in capsys.readouterr().err
    _push_main(checkout)
    # The other way round: main has moved on, and this checkout is old.
    file.write_bytes(reviewed)
    assert _run(home, "rescue") == 1
    assert f"{name} differs from origin/main" in capsys.readouterr().err
    assert not (home / "test-octo-admin.rescue.sh").exists()


def test_rescue_script_signs_only_this_admin_and_binds_the_group(
    home: Path, node: Path, checkout: Path
) -> None:
    assert _run(home, "rescue") == 0
    result = _boot_rescue(home / "test-octo-admin.rescue.sh", node)
    assert result.returncode == 0, result.stderr
    assert "PRIVATE" not in result.stdout + result.stderr
    ca = (node / SERVER / "tls/server-ca.crt").read_bytes()
    shown = hashlib.sha256(ca).hexdigest()[:24]
    assert " ".join(re.findall("....", shown)) in result.stdout
    assert "Break-glass drill" in result.stdout
    assert f"First run: cd /; umount {node}" in result.stdout
    published = node / SERVER / "static/vilna-access"
    assert [item.name for item in published.iterdir()] == ["admin.crt"]
    certificate = published / "admin.crt"
    owner = access.Identity(home, "test", LOGIN)
    access.check_certificate(owner, certificate)
    details = access.openssl("x509", "-in", str(certificate), "-noout", "-text")
    assert "CA:FALSE" in details
    assert "TLS Web Client Authentication" in details
    within = ("x509", "-in", str(certificate), "-noout", "-checkend")
    access.openssl(*within, str(29 * 86400))
    with pytest.raises(access.AccessError):
        access.openssl(*within, str(31 * 86400))
    binding = yaml.safe_load(
        (node / SERVER / "manifests/vilna-infra-admins.yaml").read_text("utf-8")
    )
    assert binding["kind"] == "ClusterRoleBinding"
    assert binding["roleRef"]["name"] == "cluster-admin"
    assert binding["subjects"] == [
        {
            "apiGroup": "rbac.authorization.k8s.io",
            "kind": "Group",
            "name": access.ADMIN_GROUP,
        }
    ]


def test_rescue_script_stops_before_it_signs(
    home: Path, node: Path, checkout: Path
) -> None:
    assert _run(home, "rescue") == 0
    script = home / "test-octo-admin.rescue.sh"
    good = script.read_text("utf-8")
    script.write_text(good.replace("login='octo-admin'", "login='somebody'"))
    result = _boot_rescue(script, node)
    assert result.returncode == 1
    assert "names somebody else" in result.stderr
    script.write_text(good)
    config = node / "etc/rancher/k3s/config.yaml"
    config.write_text("node-name: rehearsal-10\n")
    result = _boot_rescue(script, node)
    assert result.returncode == 1
    assert "not the disk of rehearsal-1" in result.stderr
    config.write_text("node-name: rehearsal-1\n")
    (node / SERVER / "tls/client-ca.key").unlink()
    result = _boot_rescue(script, node)
    assert result.returncode == 1
    assert "openssl could not sign" in result.stderr
    assert not (node / SERVER / "static").exists()
    assert not (node / SERVER / "manifests").exists()


def test_rescue_script_finds_and_mounts_the_disk_of_the_node(
    home: Path,
    node: Path,
    checkout: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``lsblk``, ``mount`` and ``umount`` are stand-ins that move a link."""
    assert _run(home, "rescue") == 0
    script = home / "test-octo-admin.rescue.sh"
    mount_point, programs = tmp_path / "mnt/node", tmp_path / "bin"
    text = script.read_text("utf-8").replace("/mnt/node", str(mount_point))
    script.write_text(text)
    empty = tmp_path / "empty"
    empty.mkdir()
    programs.mkdir()
    stand_ins = {
        "lsblk": "printf '/dev/x\\n/dev/x1 vfat\\n/dev/x2 ext4\\n/dev/x3 ext4\\n'",
        "mount": f"""echo "mount $*" >>"{programs}/log"
case "$3" in
  /dev/x2) rmdir "$4" && ln -s "{empty}" "$4" ;;
  /dev/x3) rmdir "$4" && ln -s "{node}" "$4" ;;
esac""",
        "umount": f"""echo "umount $*" >>"{programs}/log"
rm "$1" && mkdir "$1" """,
    }
    for name, body in stand_ins.items():
        (programs / name).write_text(f"#!/bin/sh\n{body}\n")
        (programs / name).chmod(0o755)
    monkeypatch.setenv("PATH", str(programs), prepend=":")
    command = ["sh", str(script)]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    assert "The disk is unmounted. Now leave" in result.stdout
    assert (node / SERVER / "static/vilna-access/admin.crt").is_file()
    assert (programs / "log").read_text().splitlines() == [
        f"mount -o ro /dev/x2 {mount_point}",
        f"umount {mount_point}",
        f"mount -o ro /dev/x3 {mount_point}",
        f"mount -o remount,rw {mount_point}",
        f"umount {mount_point}",
    ]
    (node / SERVER / "tls/client-ca.key").unlink()
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    assert result.returncode == 1
    assert "no disk with k3s found" in result.stderr


def test_publish_pushes_the_script_alone_and_replaces_no_branch(
    home: Path, checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    assert _run(home, "rescue", "--publish") == 0
    branch = capsys.readouterr().out.split()[-1]
    remote = checkout.with_name("remote")
    first = _git(remote, "rev-parse", branch)
    assert _git(remote, "ls-tree", "-r", "--name-only", branch).split() == ["s"]
    assert len(_git(remote, "rev-list", branch).split()) == 1
    script = (home / "test-octo-admin.rescue.sh").read_text("utf-8")
    assert _git(remote, "show", f"{branch}:s") == script
    assert _run(home, "rescue", "--publish") == 0
    assert _git(remote, "rev-parse", branch) == first


# ------------------------------------------------------- collect, from a k3s stand-in


class _K3s:
    """A TLS server with the two public routes of k3s."""

    def __init__(self, folder: Path) -> None:
        self.files: dict[str, bytes] = {}
        files = self.files

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                body = files.get(self.path)
                self.send_response(200 if body is not None else 404)
                self.end_headers()
                self.wfile.write(body or b"")

            def log_message(self, format: str, *args: Any) -> None:
                """Stay silent."""

        key, certificate = _authority(folder, "serving")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(certificate, key)
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def k3s(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_K3s]:
    """Run the stand-in on the local port of the test cluster."""
    server = _K3s(tmp_path)
    port = server.server.server_address[1]
    monkeypatch.setattr(access, "PORTS", {"test": port, "prod": 1})
    yield server
    server.server.shutdown()
    server.server.server_close()


def test_collect_turns_the_rescue_result_into_a_kubeconfig(
    home: Path,
    node: Path,
    checkout: Path,
    k3s: _K3s,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _run(home, "rescue") == 0
    assert _boot_rescue(home / "test-octo-admin.rescue.sh", node).returncode == 0
    ca = (node / SERVER / "tls/server-ca.crt").read_bytes()
    k3s.files["/cacerts"] = ca
    digest = hashlib.sha256(ca).hexdigest()
    shown = " ".join(re.findall("....", digest[:24])).upper()
    assert _run(home, "collect", "--fingerprint", shown) == 1
    assert "answered 404" in capsys.readouterr().err
    published = node / SERVER / "static/vilna-access/admin.crt"
    k3s.files["/static/vilna-access/admin.crt"] = published.read_bytes()
    assert _run(home, "collect", "--fingerprint", shown) == 0
    assert (home / "test-ca.crt").read_bytes() == ca
    document = yaml.safe_load((home / "test-octo-admin.yaml").read_text("utf-8"))
    assert document["users"][0]["name"] == "vilna-test-octo-admin"


def test_collect_refuses_another_cluster_and_keeps_a_good_certificate(
    home: Path, tmp_path: Path, k3s: _K3s, capsys: pytest.CaptureFixture[str]
) -> None:
    ca = _sign(home, home / "test-octo-admin.csr").read_bytes()
    good = (home / "test-octo-admin.crt").read_bytes()
    k3s.files["/cacerts"] = ca
    fingerprint = hashlib.sha256(ca).hexdigest()[:24]
    for wrong, reason in (("0" * 24, "do not go on"), ("12ab", "24 characters")):
        assert _run(home, "collect", "--fingerprint", wrong) == 1
        assert reason in capsys.readouterr().err
    other = tmp_path / "other"
    assert _run(other, "request") == 0
    _sign(other, other / "test-octo-admin.csr")
    foreign = (other / "test-octo-admin.crt").read_bytes()
    k3s.files["/static/vilna-access/admin.crt"] = foreign
    assert _run(home, "collect", "--fingerprint", fingerprint) == 1
    assert "does not belong to the key" in capsys.readouterr().err
    assert (home / "test-octo-admin.crt").read_bytes() == good
    closed = ("collect", "--fingerprint", fingerprint)
    assert _run(home, *closed, environment="prod") == 1
    assert "no answer on port 1" in capsys.readouterr().err


# --------------------------------------------------- renew, with a stand-in of kubectl

KUBECTL = """#!{python}
import base64, json, pathlib, subprocess, sys
import yaml
state = pathlib.Path({state!r})
words = [word for word in sys.argv[1:] if not word.startswith("--")]
with (state / "calls").open("a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
if (state / "refuse").exists():
    sys.exit("error: the server says no")
if words[0] == "create":
    document = yaml.safe_load(sys.stdin)
    (state / "request.yaml").write_text(yaml.safe_dump(document))
elif words[0] == "certificate":
    document = yaml.safe_load((state / "request.yaml").read_text())
    assert words[1:] == ["approve", document["metadata"]["name"]]
    (state / "csr").write_bytes(base64.b64decode(document["spec"]["request"]))
elif (state / "slow").exists():
    (state / "slow").unlink()
elif not (state / "stuck").exists():
    authority = ["-CA", state / "ca.crt", "-CAkey", state / "ca.pkey"]
    command = ["openssl", "x509", "-req", "-in", state / "csr", *authority]
    command += ["-set_serial", "9", "-days", "7"]
    signed = subprocess.run(command, capture_output=True, check=True).stdout
    print(base64.b64encode(signed).decode(), end="")
"""


@pytest.fixture
def cluster(home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Give the admin access and put a ``kubectl`` stand-in first in the path."""
    ca = _sign(home, home / "test-octo-admin.csr")
    ca.replace(home / "test-ca.crt")
    assert _run(home, "kubeconfig", "--ca", str(home / "test-ca.crt")) == 0
    state = tmp_path / "state"
    state.mkdir()
    _authority(state)
    program = state / "kubectl"
    program.write_text(KUBECTL.format(python=sys.executable, state=str(state)))
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(state), prepend=":")
    monkeypatch.setattr(access, "WAIT_SECONDS", 0.0)
    return state


def test_renew_replaces_the_key_and_the_certificate(home: Path, cluster: Path) -> None:
    (cluster / "slow").touch()
    key = home / "test-octo-admin.key"
    before = key.read_bytes()
    names = {item.name for item in home.iterdir()}
    assert _run(home, "renew") == 0
    assert key.read_bytes() != before
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert {item.name for item in home.iterdir()} == names | {LOCK}
    owner = access.Identity(home, "test", LOGIN)
    access.check_certificate(owner, owner.file("crt"))
    document = yaml.safe_load((cluster / "request.yaml").read_text())
    assert document["spec"]["expirationSeconds"] == 30 * 86400
    assert re.fullmatch("admin-octo-admin-[0-9a-f]{8}", document["metadata"]["name"])
    calls = [json.loads(line) for line in (cluster / "calls").read_text().splitlines()]
    admin = f"--kubeconfig={home / 'test-octo-admin.yaml'}"
    assert [call[0] for call in calls] == [admin] * 4


def test_renew_changes_nothing_when_the_cluster_does_not_sign(
    home: Path, cluster: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = {item.name: item.read_bytes() for item in home.iterdir()} | {LOCK: b""}
    (cluster / "stuck").touch()
    assert _run(home, "renew") == 1
    assert "signed no certificate" in capsys.readouterr().err
    (cluster / "refuse").touch()
    assert _run(home, "renew") == 1
    error = capsys.readouterr().err
    assert "kubectl create failed: error: the server says no" in error
    assert {item.name: item.read_bytes() for item in home.iterdir()} == before


@pytest.mark.parametrize("stop", range(8))
def test_an_interrupted_renewal_loses_no_access(
    home: Path, cluster: Path, monkeypatch: pytest.MonkeyPatch, stop: int
) -> None:
    """Stop at every file step; the next renewal starts with a pair that fits."""
    owner = access.Identity(home, "test", LOGIN)
    names = {item.name for item in home.iterdir()}
    steps = iter(range(9))

    def stopping(real: Any) -> Any:
        def step(path: Path, *args: Any, **options: Any) -> Any:
            if home in (path.parent, *(Path(item).parent for item in args)):
                if next(steps) == stop:
                    raise KeyboardInterrupt
            return real(path, *args, **options)

        return step

    with monkeypatch.context() as patch:
        fresh = access.replace(owner, directory=home / "fresh")
        fresh.directory.mkdir(mode=0o700)
        access.request(fresh)
        certificate = access.sign_in_cluster(
            owner.file("yaml"), "admin-x", access.manifest(fresh, "admin-x")
        )
        fresh.file("crt").write_text(certificate, "ascii")
        patch.setattr(Path, "replace", stopping(Path.replace))
        patch.setattr(Path, "unlink", stopping(Path.unlink))
        if stop < 7:
            with pytest.raises(KeyboardInterrupt):
                access.replace_pair(owner, fresh)
        else:
            access.replace_pair(owner, fresh)
    shutil.rmtree(fresh.directory)
    usable = owner.file("key").read_bytes() if access.pair_works(owner) else None
    access.restore_pair(owner)
    # A pair that works stays: a leftover copy never replaces a newer one.
    assert usable in (None, owner.file("key").read_bytes())
    # Only between the new key and the new certificate the pair does not fit.
    assert (usable is None) == (stop in (3, 4))
    access.check_certificate(owner, owner.file("crt"))
    assert stat.S_IMODE(owner.file("key").stat().st_mode) == 0o600
    assert {item.name for item in home.iterdir()} == names
    assert _run(home, "renew") == 0


def test_a_restore_that_was_interrupted_goes_on(home: Path, cluster: Path) -> None:
    """The old certificate is back in its place, the old key is not yet."""
    owner = access.Identity(home, "test", LOGIN)
    owner.file("key").rename(owner.file("key.old"))
    access.restore_pair(owner)
    access.check_certificate(owner, owner.file("crt"))
    assert not owner.file("key.old").exists()


def test_a_second_renewal_is_refused_while_one_runs(
    home: Path,
    cluster: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    real = access.sign_in_cluster
    second: list[int] = []

    def overlapped(*arguments: str) -> str:
        if not second:
            second.append(-1)
            second[0] = _run(home, "renew")
        return real(*arguments)

    monkeypatch.setattr(access, "sign_in_cluster", overlapped)
    assert _run(home, "renew") == 0
    assert second == [1]
    error = capsys.readouterr().err
    assert "another renew for octo-admin in test is running" in error
    assert stat.S_IMODE((home / LOCK).stat().st_mode) == 0o600


def test_a_killed_renewal_leaves_no_lock(home: Path, cluster: Path) -> None:
    code = f"""
import sys, time
from pathlib import Path
sys.path.insert(0, {str(ROOT / "scripts")!r})
import contabo_kube_access as access
with access.only_renewal(access.Identity(Path({str(home)!r}), "test", {LOGIN!r})):
    print("locked", flush=True)
    time.sleep(60)
"""
    command = [sys.executable, "-c", code]
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as holder:
        try:
            assert holder.stdout is not None
            assert holder.stdout.readline() == "locked\n"
            assert _run(home, "renew") == 1
            # The lock is per identity: the other cluster is free.
            with access.only_renewal(access.Identity(home, "prod", LOGIN)):
                pass  # Taking it is the whole check.
        finally:
            holder.kill()
    assert _run(home, "renew") == 0


def test_an_interrupted_write_keeps_the_kubeconfig(
    home: Path, cluster: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = home / "test-octo-admin.yaml"
    before = target.read_bytes()
    names = {item.name for item in home.iterdir()}
    real = Path.write_text

    def stopping(path: Path, *args: Any, **options: Any) -> int:
        if path.suffix != ".yaml":
            return real(path, *args, **options)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        real(path, "")
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_text", stopping)
        with pytest.raises(KeyboardInterrupt):
            _run(home, "renew")
    assert target.read_bytes() == before
    assert {item.name for item in home.iterdir()} == names | {LOCK}
    assert _run(home, "renew") == 0


def test_renew_first_restores_the_pair_of_an_interrupted_renewal(
    home: Path, cluster: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kubeconfig reads the pair, so it must fit before the cluster is asked."""
    owner = access.Identity(home, "test", LOGIN)
    names = {item.name for item in home.iterdir()}
    for kind in ("crt", "key"):
        shutil.copy2(owner.file(kind), owner.file(f"{kind}.old"))
    fresh = access.replace(owner, directory=home / "fresh")
    fresh.directory.mkdir(mode=0o700)
    access.request(fresh)
    fresh.file("key").replace(owner.file("key"))
    shutil.rmtree(fresh.directory)
    assert not access.pair_works(owner)
    real, asked = access.sign_in_cluster, []

    def sign(*args: Any) -> str:
        asked.append(access.pair_works(owner))
        return real(*args)

    monkeypatch.setattr(access, "sign_in_cluster", sign)
    assert _run(home, "renew") == 0
    assert asked == [True]
    assert access.pair_works(owner)
    assert {item.name for item in home.iterdir()} == names | {LOCK}


def test_renew_needs_access(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(home, "renew") == 1
    assert "there is no access to renew" in capsys.readouterr().err


def test_renew_needs_the_ca_before_it_changes_anything(
    home: Path, cluster: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (home / "test-ca.crt").unlink()
    before = {item.name: item.read_bytes() for item in home.iterdir()}
    assert _run(home, "renew") == 1
    assert "test-ca.crt is missing" in capsys.readouterr().err
    assert {item.name: item.read_bytes() for item in home.iterdir()} == before
    assert not (cluster / "calls").exists()


def test_both_clusters_can_be_open_at_once() -> None:
    assert len(set(access.PORTS.values())) == len(access.PORTS) == len(access.NODES)
