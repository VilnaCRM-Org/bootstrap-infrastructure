"""Tests for the copies of the custodians (S1.14, S39.6 and S39.9)."""

from __future__ import annotations

import base64
import json
import sys
from collections.abc import Mapping, Sequence
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pyrage
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests/unit")]

import _cluster_secrets_keys as keys  # noqa: E402
import custody  # noqa: E402
import r2_objects as r2  # noqa: E402
from r2_fakes import ACCOUNT, START, FakeR2  # noqa: E402

PASS = "p" * 20
STATE = {"deployment": {"resources": [{"urn": "a", "type": "t"}]}}
ONE, TWO, OTHER = (pyrage.x25519.Identity.generate() for _ in range(3))


@pytest.fixture(name="fake")
def fixture_fake(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeR2:
    """Two custodians, both buckets, and a stored export of each stack."""
    fake = FakeR2()
    fake.buckets = {custody.STATE_BUCKET: {}, custody.ESCROW_BUCKET: {}}
    monkeypatch.setattr(r2, "default_opener", lambda: fake)
    monkeypatch.setattr(r2, "utc_now", lambda: fake.now)
    people = tmp_path / "custodians.json"
    write_people(people, ("a", ONE), ("b", TWO))
    monkeypatch.setattr(custody.custodians, "__defaults__", (people,))
    monkeypatch.setattr(custody.committed_keys, "__defaults__", (people,))
    for name, value in (
        ("R2_ACCOUNT_ID", ACCOUNT),
        ("CUSTODY_ACCESS_KEY_ID", "id"),
        ("CUSTODY_SECRET_ACCESS_KEY", "key"),
        ("PULUMI_CONFIG_PASSPHRASE", PASS),
    ):
        monkeypatch.setenv(name, value)
    for stack in custody.CONFIG_FILES:
        folder = tmp_path / "exports" / stack
        folder.mkdir(parents=True)
        (folder / f"{stack}.json.gpg").write_bytes(b"encrypted " + stack.encode())
    (tmp_path / "id").write_text(f"# created: today\n{TWO}\n", encoding="utf-8")
    return fake


def write_people(path: Path, *people: tuple[str, Any]) -> None:
    """Write a file of custodians."""
    entries = [{"name": n, "recipient": str(i.to_public())} for n, i in people]
    public = custody.signing_key(PASS).public_key().public_bytes_raw().hex()
    document = {"custodians": entries, "stateKey": public}
    path.write_text(json.dumps(document), encoding="utf-8")


def put(tmp_path: Path) -> int:
    """Store both exports."""
    return custody.main(["state-put", "--exports", str(tmp_path / "exports")])


class Tools:
    """Stand-ins for gpg and pulumi that work on files."""

    def __init__(self, restored: Any = STATE) -> None:
        """Remember the calls and what the restored stack exports."""
        self.calls: list[tuple[list[str], Mapping[str, str]]] = []
        self.restored = restored

    def __call__(self, argv: Sequence[str], environ: Mapping[str, str]) -> None:
        """Write what the real command would write."""
        self.calls.append((list(argv), environ))
        if argv[0] == "gpg":
            secret = Path(argv[argv.index("--passphrase-file") + 1])
            assert secret.read_text("utf-8") == PASS
            assert Path(argv[-1]).read_bytes() == b"encrypted test"
            target, document = argv[argv.index("--output") + 1], STATE
        elif "export" in argv:
            target, document = argv[-1], self.restored
        else:
            return
        Path(target).write_text(json.dumps(document), encoding="utf-8")


def test_the_committed_file_names_nobody_yet() -> None:
    """Until the owner writes a key, every command that encrypts stops."""
    with pytest.raises(custody.CustodyError, match="names no custodian"):
        custody.custodians(ROOT / "pulumi/clusters/custodians.json")


def test_one_custodian_is_enough_and_nobody_counts_twice(tmp_path: Path) -> None:
    """One key twice, one name twice and a wrong key are refused."""
    path = tmp_path / "people.json"
    write_people(path, ("a", ONE))
    (only,) = custody.custodians(path)
    data = custody.sealed({"a": "b"}, [only])
    assert custody.open_copy(data, ONE) == {"a": "b"}
    with pytest.raises(custody.CustodyError, match="does not open"):
        custody.open_copy(data, TWO)
    for people, field in (
        ((("a", ONE), ("b", ONE)), "recipient"),
        ((("a", ONE), ("a", TWO)), "name"),
    ):
        write_people(path, *people)
        with pytest.raises(custody.CustodyError, match=f"the same {field} twice"):
            custody.custodians(path)
    write_people(path, ("a", ONE), ("b", TWO))
    path.write_text(path.read_text("utf-8").replace("age1", "bad1"), "utf-8")
    with pytest.raises(custody.CustodyError, match="wrong public key"):
        custody.custodians(path)


def test_a_state_copy_opens_for_each_custodian_only(
    fake: FakeR2, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The copy holds the encrypted export and the passphrase, and no clear text."""
    assert put(tmp_path) == custody.main(["state-check"]) == 0
    assert capsys.readouterr().out.count("good: ") == 2
    stored = fake.buckets[custody.STATE_BUCKET]
    assert sorted(name.split("/")[0] for name in stored) == ["prod", "test"]
    data = next(value[0] for name, value in stored.items() if name[:4] == "test")
    assert PASS.encode() not in data
    for person in (ONE, TWO):
        opened = custody.open_copy(data, person)
        assert opened["passphrase"] == PASS
        assert base64.b64decode(opened["export"]) == b"encrypted test"
    with pytest.raises(custody.CustodyError, match="does not open"):
        custody.open_copy(data, OTHER)


def test_put_needs_the_passphrase_and_one_export_of_each_stack(
    fake: FakeR2,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing input stops the job."""
    (tmp_path / "exports/test/test.json.gpg").unlink()
    assert put(tmp_path) == 1
    assert "0 exports are named test.json.gpg" in capsys.readouterr().err
    (stored,) = fake.buckets[custody.STATE_BUCKET]
    assert stored.startswith("prod/")
    monkeypatch.delenv("PULUMI_CONFIG_PASSPHRASE")
    assert put(tmp_path) == 1
    monkeypatch.delenv("CUSTODY_ACCESS_KEY_ID")
    assert custody.main(["state-check"]) == 1
    assert "CUSTODY_ACCESS_KEY_ID" in capsys.readouterr().err


def test_an_old_a_damaged_and_a_missing_copy_fail(
    fake: FakeR2, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """S1.14: older than 24 hours or a bad checksum fails."""
    assert custody.main(["state-check"]) == 1
    assert "there is no copy of test" in capsys.readouterr().err
    put(tmp_path)
    fake.now = START + timedelta(hours=24, seconds=1)
    assert custody.main(["state-check"]) == 1
    assert "older than 24 hours" in capsys.readouterr().err
    fake.now = START
    stored = fake.buckets[custody.STATE_BUCKET]
    for name, (data, when, headers) in stored.items():
        stored[name] = (data[:-1] + b"?", when, headers)
    assert custody.main(["state-check"]) == 1
    assert "is damaged" in capsys.readouterr().err


def test_a_copy_that_ci_did_not_sign_is_refused(
    fake: FakeR2, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Anyone can encrypt to the public keys, or store an old good copy again."""
    put(tmp_path)
    stored = fake.buckets[custody.STATE_BUCKET]
    good = max(name for name in stored if name.startswith("test/"))
    document = {"stack": "test", "passphrase": "x", "export": ""}
    forged = custody.sealed(document, custody.custodians())
    body = custody.copy_name("test", START + timedelta(hours=1))
    signature = custody.signing_key("x" * 20).sign(custody.signed_text(body, forged))
    later = custody.copy_name("test", START + timedelta(hours=2))
    bad = {
        f"{body}.{signature.hex()}.age": forged,
        f"{later}.{good.split('.')[1]}.age": stored[good][0],
        "test/zzz.age": b"junk",
        f"test/99999999T999999Z.{'0' * 128}.age": b"junk",
        "unreadable": b"",
    }
    opened = ["state-open", "--stack", "test", "--identity", str(tmp_path / "id")]
    for number, (name, data) in enumerate(bad.items()):
        if name == "unreadable":
            name = f"test/29990101T000000Z.{'0' * 128}.age"
            fake.fail = lambda method, bucket, key, bad=name: (  # type: ignore[misc]
                400 if key == bad else None
            )
        fake.put(custody.STATE_BUCKET, name, data)
        assert custody.main(["state-check"]) == 1
        assert "error: " in capsys.readouterr().err
        # In an emergency the good copy below it is still found.
        folder = tmp_path / f"out{number}"
        assert custody.main([*opened, "--to", str(folder)]) == 0
        out = capsys.readouterr()
        assert "skipped test/" in out.err and "first run it again" in out.out
        assert (folder / "test.json.gpg").read_bytes() == b"encrypted test"
        assert (folder / "passphrase").read_text("utf-8") == PASS
        assert {path.stat().st_mode & 0o777 for path in folder.iterdir()} == {0o600}
        assert folder.stat().st_mode & 0o777 == 0o700
        del stored[name]


def test_put_names_the_public_key_to_commit(
    fake: FakeR2,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The first run, and a run with a new passphrase, write nothing."""
    monkeypatch.setenv("PULUMI_CONFIG_PASSPHRASE", "n" * 20)
    assert put(tmp_path) == 1
    public = custody.signing_key("n" * 20).public_key().public_bytes_raw().hex()
    assert f"as stateKey: {public}" in capsys.readouterr().err
    assert fake.buckets[custody.STATE_BUCKET] == {}


def test_the_drill_restores_and_previews(
    fake: FakeR2,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The drill uses only the copy and the key of one custodian."""
    put(tmp_path)
    tools = Tools()
    monkeypatch.setattr(custody.state_drill, "__defaults__", (tools,))
    drill = ["state-drill", "--stack", "test", "--identity", str(tmp_path / "id")]
    assert custody.main(drill) == 0
    assert "The drill passed" in capsys.readouterr().out
    last, environ = tools.calls[-1]
    assert "--expect-no-changes" in last
    used = Path(last[last.index("--config-file") + 1])
    assert used.name == "Pulumi.rehearsal.yaml" and ROOT not in used.parents
    assert not any(k.startswith("CUSTODY_") for _a, env in tools.calls for k in env)
    fake.now = START + timedelta(days=9)
    assert custody.main(drill) == 1
    assert custody.main([*drill, "--any-age"]) == 0
    fake.now = START
    assert environ["PULUMI_CONFIG_PASSPHRASE"] == PASS
    assert environ["PULUMI_BACKEND_URL"].startswith("file://")
    assert not Path(environ["PULUMI_BACKEND_URL"][7:]).exists()
    assert all(PASS not in word for argv, _env in tools.calls for word in argv)
    assert custody.main([*drill, "--no-preview"]) == 0
    assert "not complete" in capsys.readouterr().out
    tools.restored = {"deployment": {"resources": []}}
    assert custody.main(drill) == 1
    assert "differs from the copy" in capsys.readouterr().err


def test_the_drill_refuses_another_stack_and_a_wrong_key_file(tmp_path: Path) -> None:
    """A swapped object cannot pass as the other stack."""
    with pytest.raises(custody.CustodyError, match="is of prod, not of test"):
        custody.state_drill({"stack": "prod"}, "test", False, Tools())
    for text in ("", "AGE-SECRET-KEY-1WRONG"):
        (tmp_path / "bad").write_text(text, encoding="utf-8")
        with pytest.raises(custody.CustodyError, match="not a private key"):
            custody.identity(tmp_path / "bad")


def test_a_failed_command_stops_the_drill() -> None:
    """The real runner uses no shell and names only the program."""
    custody.system_run([sys.executable, "-c", "pass"], {})
    with pytest.raises(custody.CustodyError, match="failed; see its message"):
        custody.system_run([sys.executable, "-c", "raise SystemExit(3)"], {})


@pytest.fixture(name="escrow", scope="module")
def fixture_escrow(tmp_path_factory: pytest.TempPathFactory) -> SimpleNamespace:
    """One offline bundle, made like the real one."""
    folder = tmp_path_factory.mktemp("offline")
    folder.chmod(0o700)
    key, cert = keys.new_sealing()
    keys.write_escrow(folder / "x.p12", "test", key, cert, PASS)
    return SimpleNamespace(
        path=folder / "x.p12", digest=keys.fingerprint(cert), key=key, cert=cert
    )


def test_the_sealing_key_goes_into_the_escrow_and_comes_back(
    fake: FakeR2,
    escrow: SimpleNamespace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """S39.9: once, only the right key, and the same fingerprint afterwards."""
    monkeypatch.setattr(custody, "stack_fingerprint", lambda config: escrow.digest)
    bundle = ["--bundle", str(escrow.path)]
    where = ["--environment", "test"]
    folder = tmp_path / "usb"
    folder.mkdir(mode=0o700)
    reopen = ["escrow-open", *where, "--identity", str(tmp_path / "id")]
    reopen += ["--escrow-dir", str(folder)]
    assert custody.main(reopen, lambda _text: PASS) == 1
    assert "no good copy" in capsys.readouterr().err
    store = ["escrow-put", *where, *bundle]
    assert custody.main(store, lambda _text: PASS) == 0
    assert "would store it" in capsys.readouterr().out
    assert fake.buckets[custody.ESCROW_BUCKET] == {}
    fake.put(custody.ESCROW_BUCKET, f"sealing-test/{escrow.digest}/0.age", b"junk")
    assert custody.main([*store, "--go"], lambda _text: PASS) == 1
    assert "stored already" in capsys.readouterr().err
    assert custody.main([*store, "--go", "--again"], lambda _text: PASS) == 0
    assert len(fake.buckets[custody.ESCROW_BUCKET]) == 2
    unreadable = f"sealing-test/{escrow.digest}/1.age"
    fake.put(custody.ESCROW_BUCKET, unreadable, b"")
    fake.fail = lambda method, bucket, key: 400 if key == unreadable else None
    assert custody.main(reopen, lambda _text: "q" * 20) == 0
    (written,) = folder.iterdir()
    assert keys.open_escrow(written, "q" * 20) == escrow.digest


@pytest.mark.parametrize(
    ("digest", "text"), [("0" * 64, "nothing written"), (None, "not committed yet")]
)
def test_a_wrong_fingerprint_writes_nothing(
    fake: FakeR2,
    escrow: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    digest: str | None,
    text: str,
) -> None:
    """S39.9: the third criterion."""
    monkeypatch.setattr(custody, "stack_fingerprint", lambda config: digest)
    command = ["escrow-put", "--environment", "test", "--bundle", str(escrow.path)]
    assert custody.main(command, lambda _text: PASS) == 1
    assert text in capsys.readouterr().err
    assert fake.buckets[custody.ESCROW_BUCKET] == {}


def test_a_copy_with_another_key_is_refused(
    fake: FakeR2,
    escrow: SimpleNamespace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The content is compared with the committed fingerprint, not its name."""
    monkeypatch.setattr(custody, "stack_fingerprint", lambda config: escrow.digest)
    wrong = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    document = {"key": wrong.decode(), "certificate": keys.cert_pem(escrow.cert)}
    data = custody.sealed(document, custody.custodians())
    name = f"sealing-test/{escrow.digest}/1.age"
    fake.put(custody.ESCROW_BUCKET, name, data)
    (tmp_path / "usb").mkdir(mode=0o700)
    command = ["escrow-open", "--environment", "test"]
    command += [
        "--identity",
        str(tmp_path / "id"),
        "--escrow-dir",
        str(tmp_path / "usb"),
    ]
    assert custody.main(command, lambda _text: PASS) == 1
    text = capsys.readouterr().err
    assert "skipped " in text and "no good copy" in text
    assert list((tmp_path / "usb").iterdir()) == []
