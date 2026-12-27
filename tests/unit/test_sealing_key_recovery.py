"""Tests for new offline bundles after a lost passphrase."""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pyrage
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _cluster_secrets_keys as keys  # noqa: E402
import custody  # noqa: E402

WORKFLOW = ROOT / ".github/workflows/sealing-key-recovery.yml"
NEW = "n" * 20
OWNER, OTHER = (pyrage.x25519.Identity.generate() for _ in range(2))
PAIR = keys.new_sealing()
SECOND = keys.new_sealing()

Command = Callable[..., int]


@pytest.fixture(name="run")
def fixture_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Command:
    """A committed fingerprint and public key, both secrets, and a private folder."""
    digest = keys.fingerprint(PAIR[1])
    monkeypatch.setattr(custody, "committed_fingerprint", lambda _environment: digest)
    recipient = tmp_path / "recipient.txt"
    recipient.write_text(f"{OWNER.to_public()}\n", encoding="utf-8")
    monkeypatch.setattr(custody.recovery_recipient, "__defaults__", (recipient,))
    store(monkeypatch, *PAIR)
    (tmp_path / "id").write_text(f"{OWNER}\n", encoding="utf-8")
    (tmp_path / "offline").mkdir(mode=0o700)
    common = ["--environment", "test"]

    def run(command: str, *extra: str) -> int:
        if command == "escrow-export":
            extra = ("--output", str(tmp_path / "out.age"), *extra)
        else:
            where = ["--file", str(tmp_path / "out.age"), "--escrow-dir"]
            extra = (*where, str(tmp_path / "offline"), *extra)
            extra = ("--identity", str(tmp_path / "id"), *extra)
        return custody.main([command, *common, *extra], prompt=lambda _text: NEW)

    return run


def store(monkeypatch: pytest.MonkeyPatch, key: Any, cert: Any) -> None:
    """Set the two secrets like the workflow does."""
    monkeypatch.setenv("K3S_SEALING_KEY_PEM", keys.key_pem(key))
    monkeypatch.setenv("K3S_SEALING_CERT_PEM", keys.cert_pem(cert))


def test_a_new_bundle_opens_with_the_new_passphrase(
    run: Command, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The way of the runbook, without a secret in the output."""
    assert run("escrow-export") == 0
    exported = tmp_path / "out.age"
    assert exported.stat().st_mode & 0o777 == 0o600
    assert b"PRIVATE" not in exported.read_bytes()
    assert run("escrow-import") == 0
    bundle = next((tmp_path / "offline").iterdir())
    key, cert = keys.read_escrow(bundle, NEW)
    assert (keys.key_pem(key), cert) == (keys.key_pem(PAIR[0]), PAIR[1])
    captured = capsys.readouterr()
    assert str(OWNER.to_public()) in captured.out
    assert "PRIVATE" not in captured.out + captured.err


@pytest.mark.parametrize(
    "content", ["", "age1wrong", f"{OWNER.to_public()}\n{OTHER.to_public()}"]
)
def test_only_one_public_key_is_accepted(
    run: Command, tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str
) -> None:
    """Nothing is written for a missing, wrong or second recipient."""
    (tmp_path / "recipient.txt").write_text(content, encoding="utf-8")
    assert run("escrow-export") == 1
    assert "one public key of age" in capsys.readouterr().err
    assert not (tmp_path / "out.age").exists()


@pytest.mark.parametrize(
    ("pair", "message"),
    [
        (SECOND, "does not hold the key of sealingCertSha256"),
        ((SECOND[0], PAIR[1]), "does not hold the key of sealingCertSha256"),
        (None, "do not hold a key and a certificate"),
    ],
)
def test_wrong_secrets_are_not_exported(
    run: Command,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    pair: Any,
    message: str,
) -> None:
    """Another pair, a mixed pair and an unreadable secret, which is not quoted."""
    if pair is None:
        monkeypatch.setenv("K3S_SEALING_KEY_PEM", "not-a-key")
    else:
        store(monkeypatch, *pair)
    assert run("escrow-export") == 1
    error = capsys.readouterr().err
    assert message in error and "not-a-key" not in error
    assert not (tmp_path / "out.age").exists()


def test_a_stranger_and_a_damaged_file_open_nothing(
    run: Command, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only the key of the owner opens an export."""
    assert run("escrow-export") == 0
    (tmp_path / "id").write_text(f"{OTHER}\n", encoding="utf-8")
    assert run("escrow-import") == 1
    (tmp_path / "id").write_text(f"{OWNER}\n", encoding="utf-8")
    public = OWNER.to_public()
    (tmp_path / "out.age").write_bytes(pyrage.encrypt(b"[1]", [public]))
    assert run("escrow-import") == 1
    assert "does not open with this key" in capsys.readouterr().err
    assert not list((tmp_path / "offline").iterdir())


def test_the_workflow_gives_the_key_to_one_step_of_main() -> None:
    """The owner starts it on main, approves it, and one step sees the secrets."""
    text = WORKFLOW.read_text(encoding="utf-8")
    document = yaml.safe_load(text)
    assert document[True] == {"workflow_dispatch": None}
    assert document["permissions"] == {}
    guard, job = document["jobs"]["dispatch-guard"], document["jobs"]["export"]
    assert guard["with"] == {"allowlist": "Kravalg"}
    assert job["needs"] == "dispatch-guard"
    assert job["if"].startswith("github.ref == 'refs/heads/main' && ")
    assert job["environment"] == "contabo-${{ matrix.environment }}"
    assert job["strategy"]["matrix"] == {"environment": ["test", "prod"]}
    assert job["permissions"] == {"contents": "read"}
    holders = [step for step in job["steps"] if "secrets." in str(step)]
    assert [step["name"] for step in holders] == ["Encrypt the key to the owner"]
    assert text.count("${{ secrets.") == 2
    upload = job["steps"][-1]["with"]
    assert upload["retention-days"] == 1
    assert upload["path"].endswith("/sealing-${{ matrix.environment }}.age")
