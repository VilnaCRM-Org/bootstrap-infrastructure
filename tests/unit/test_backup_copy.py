"""Tests for the locked copy of the backups (issue 696, S36.14)."""

from __future__ import annotations

import base64
import inspect
import os
import signal
import sys
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests/unit")]

import backup_copy as bc  # noqa: E402
import contabo_preapply_guard as guard  # noqa: E402
import r2_objects as r2  # noqa: E402
from r2_fakes import ACCOUNT, START, FakeR2  # noqa: E402

ADDON = ROOT / "platform/addons/backup-copy"
ETCD_COPY, PG_COPY = bc.LOCKED["backups-etcd"], bc.LOCKED["backups-pg"]
SSE = base64.b64encode(b"k" * 32).decode()
BUCKETS = (*bc.LOCKED, ETCD_COPY, PG_COPY, "scratch-restore")
LOCK = ["lock", "--bucket", "backups-etcd"]
WORKFLOW = ROOT / ".github/workflows/backup-copy.yml"


@pytest.fixture(name="fake")
def fixture_fake(monkeypatch: pytest.MonkeyPatch) -> FakeR2:
    """Give the script fake buckets, a fixed time and every key pair."""
    fake = FakeR2()
    fake.buckets = {name: {} for name in BUCKETS}
    fake.locked = {ETCD_COPY, PG_COPY}
    monkeypatch.setattr(r2, "default_opener", lambda: fake)
    monkeypatch.setattr(r2, "utc_now", lambda: fake.now)
    monkeypatch.setenv("R2_ACCOUNT_ID", ACCOUNT)
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    for role in ("SOURCE", "COPY", "RESTORE"):
        monkeypatch.setenv(f"{role}_ACCESS_KEY_ID", role)
        monkeypatch.setenv(f"{role}_SECRET_ACCESS_KEY", "x")
    return fake


def test_the_copy_keeps_every_version(
    fake: FakeR2, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dry run writes nothing; a changed object gets a second copy."""
    fake.put("backups-etcd", "main/a", b"one")
    copy = ["copy", "--bucket", "backups-etcd"]
    assert bc.main(copy) == 0
    assert "1 objects of backups-etcd without a copy" in capsys.readouterr().out
    assert fake.buckets[ETCD_COPY] == {}
    assert bc.main([*copy, "--go"]) == bc.main([*copy, "--go"]) == 0
    assert len(fake.buckets[ETCD_COPY]) == 1
    fake.put("backups-etcd", "main/a", b"two")
    assert bc.main([*copy, "--go"]) == 0
    names = sorted(fake.buckets[ETCD_COPY])
    assert len(names) == 2
    assert all(name.startswith("backups-etcd/main/a@") for name in names)


def broken_read(*_size: int) -> bytes:
    """Fail like a connection that breaks off."""
    raise TimeoutError


def test_one_bad_object_does_not_stop_the_others(
    fake: FakeR2, capsys: pytest.CaptureFixture[str]
) -> None:
    """The run fails, but copies the rest."""
    fake.put("backups-etcd", "main/a", b"a")
    fake.put("backups-etcd", "main/b", b"b")
    fake.fail = lambda method, bucket, key: 500 if key == "main/a" else None
    # The answer may also break off while its reason is read.
    fake.body = lambda: SimpleNamespace(read=broken_read, close=lambda: None)  # type: ignore[assignment,return-value]
    assert bc.main(["copy", "--bucket", "backups-etcd", "--go"]) == 1
    assert "error: main/a: GET on backups-etcd" in capsys.readouterr().err
    assert len(fake.buckets[ETCD_COPY]) == 1


def test_a_run_never_ends_without_a_line(
    fake: FakeR2, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing else tells why a Job failed; the text of an error may hold a value."""
    command = ["copy", "--bucket", "backups-etcd", "--go"]
    fake.put("backups-etcd", "main/a", b"a")
    fake.put("backups-etcd", "main/b", b"b")

    def broken(*_args: object) -> None:
        raise KeyError("a value")

    monkeypatch.setattr(bc, "move", broken)
    assert bc.main(command) == 1
    assert capsys.readouterr().err == "error: the run broke (KeyError)\n"
    # The cluster ends the run: not only this object fails, the whole run ends.
    monkeypatch.setattr(bc, "move", lambda *_: os.kill(os.getpid(), signal.SIGTERM))
    assert bc.main(command) == 1
    text = "error: the run was stopped before its end\n"
    assert capsys.readouterr().err == text
    assert not fake.buckets[ETCD_COPY]


@pytest.mark.parametrize(
    ("work", "verb", "bucket"),
    [
        (bc.copy, "GET", "backups-pg"),
        (bc.copy, "PUT", PG_COPY),
        (bc.prune, "DELETE", PG_COPY),
    ],
)
def test_the_end_of_the_run_is_not_the_failure_of_one_object(
    fake: FakeR2, work: Callable[..., Any], verb: str, bucket: str
) -> None:
    """``Stopped`` in the request of an object leaves the loop at once."""
    fake.locked = set()
    for name in ("a", "b"):
        fake.put(PG_COPY, f"backups-pg/{name}@1", b"old")
    fake.now = START + bc.KEEP + timedelta(days=1)
    _base(fake, "1")
    seen = []

    def end(method: str, name: str, key: str) -> Exception | None:
        if (method, name) != (verb, bucket) or not key:
            return None
        seen.append(key)
        return bc.Stopped()

    source, locked = fake.bucket("backups-pg"), fake.bucket(PG_COPY)
    fake.fail = end
    with pytest.raises(bc.Stopped):
        work(source, locked, None, go=True)
    assert len(seen) == 1


def test_the_check_fails_after_an_hour(
    fake: FakeR2, capsys: pytest.CaptureFixture[str]
) -> None:
    """S36.14: within one hour is good, later is late, an empty source is an error."""
    check = ["check", "--bucket", "backups-etcd"]
    assert bc.main(check) == 1
    assert "is empty" in capsys.readouterr().err
    fake.put("backups-etcd", "main/a", b"a")
    fake.now = START + timedelta(hours=1)
    assert bc.main(check) == 0
    fake.now += timedelta(seconds=1)
    assert bc.main(check) == 1
    assert "no copy after an hour: main/a" in capsys.readouterr().err


def test_the_check_takes_the_read_token_of_ci(
    fake: FakeR2, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without a key pair the token is used; without both it stops."""
    for role in ("SOURCE", "COPY"):
        monkeypatch.delenv(f"{role}_ACCESS_KEY_ID")
        monkeypatch.delenv(f"{role}_SECRET_ACCESS_KEY")
    fake.put("backups-etcd", "main/a", b"a")
    assert bc.main(["check", "--bucket", "backups-etcd"]) == 1
    assert "COPY_ACCESS_KEY_ID" in capsys.readouterr().err
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "t")
    monkeypatch.setattr(r2, "pair_of_token", lambda account, token: (account, token))
    assert bc.main(["check", "--bucket", "backups-etcd"]) == 0


def test_restore_writes_the_state_of_a_time(
    fake: FakeR2, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only the locked copy is used, with the first names and our key."""
    monkeypatch.setenv("BACKUP_SSE_KEY", SSE)
    fake.put(PG_COPY, "backups-pg/pg/backup.info@1", b"old", START)
    fake.put(PG_COPY, "backups-pg/pg/backup.info@2", b"new", START + timedelta(1))
    fake.put(PG_COPY, "backups-pg/no-version", b"x", START)
    command = ["restore", "--bucket", "backups-pg", "--to-bucket", "scratch-restore"]
    command += ["--before", "2026-12-25T12:00:00Z"]
    assert bc.main(command) == 0
    assert "1 objects of backups-pg, 3 bytes" in capsys.readouterr().out
    assert fake.buckets["scratch-restore"] == {}
    assert bc.main([*command, "--go"]) == 0
    ((name, (data, _when, headers)),) = fake.buckets["scratch-restore"].items()
    assert (name, data) == ("pg/backup.info", b"old")
    assert SSE in headers.values()
    assert bc.main([*command, "--go"]) == 1
    assert "scratch-restore is not empty" in capsys.readouterr().err
    command[4] = "backups-pg"
    assert bc.main([*command, "--go"]) == 1
    assert "never into a bucket in use" in capsys.readouterr().err


def test_restore_needs_a_copy_and_a_time_with_a_zone(
    fake: FakeR2, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing to restore is an error, not an empty success."""
    command = ["fetch", "--bucket", "backups-pg", "--to", "x"]
    assert bc.main(command) == 1
    assert "no copy of backups-pg" in capsys.readouterr().err
    with pytest.raises(SystemExit) as end:
        bc.main([*command, "--before", "2026-12-25T12:00:00"])
    assert end.value.code == 2
    # The one line of it that the collector knows, so it holds no argument.
    last = capsys.readouterr().err.splitlines()[-1]
    assert last == "error: the command line is not valid"
    with pytest.raises(SystemExit) as end:
        bc.main(["--help"])
    assert end.value.code == 0
    assert not capsys.readouterr().err


def test_a_missing_key_pair_is_named_without_a_value(
    fake: FakeR2, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The names of the variables, in a sentence that the log records know."""
    monkeypatch.setenv("COPY_ACCESS_KEY_ID", "")
    assert bc.main(["check", "--bucket", "backups-pg"]) == 1
    error = "error: the key pair is not set: COPY_ACCESS_KEY_ID and "
    assert capsys.readouterr().err == f"{error}COPY_SECRET_ACCESS_KEY\n"


def test_fetch_writes_a_new_private_folder(fake: FakeR2, tmp_path: Path) -> None:
    """The copy outside Cloudflare; a name cannot lead out of the folder."""
    fake.put(ETCD_COPY, "backups-etcd/main/a@1", b"a")
    command = ["fetch", "--bucket", "backups-etcd", "--go", "--to"]
    assert bc.main([*command, str(tmp_path / "out")]) == 0
    assert (tmp_path / "out/main/a").read_bytes() == b"a"
    assert (tmp_path / "out").stat().st_mode & 0o777 == 0o700
    for name in ("../a", "/a"):
        fake.buckets[ETCD_COPY] = {}
        fake.put(ETCD_COPY, f"backups-etcd/{name}@1", b"a")
        assert bc.main([*command, str(tmp_path / "bad")]) == 1
    assert not (tmp_path / "bad").exists()


def test_the_lock_is_proved_by_a_refused_delete(
    fake: FakeR2, capsys: pytest.CaptureFixture[str]
) -> None:
    """S36.13: a delete that works is a failure of the drill."""
    assert bc.main(LOCK) == 0
    assert "would prove" in capsys.readouterr().out
    assert fake.buckets[ETCD_COPY] == {}
    assert bc.main([*LOCK, "--go"]) == 0
    assert "refused, as it must be" in capsys.readouterr().out
    fake.locked = set()
    fake.now += timedelta(seconds=1)
    assert bc.main([*LOCK, "--go"]) == 1
    assert "has no lock" in capsys.readouterr().err
    # An error that is not a refusal proves nothing.
    for number, answer in enumerate((503, TimeoutError()), start=2):
        fake.now = START + timedelta(seconds=number)
        fake.fail = lambda method, bucket, key, a=answer: (  # type: ignore[misc]
            a if method == "DELETE" else None
        )
        fake.locked = {ETCD_COPY}
        assert bc.main([*LOCK, "--go"]) == 1
        assert "proved" not in capsys.readouterr().out


def test_the_scope_is_proved_by_a_refused_write_and_delete(
    fake: FakeR2, capsys: pytest.CaptureFixture[str]
) -> None:
    """S38.4: the token of one bucket gets nothing from another."""
    scope = ["scope", "--bucket", "backups-pg-rehearsal", "--own", "home"]
    fake.buckets["home"] = {}
    assert bc.main(scope) == 0
    assert "would prove the scope with backups-pg-rehearsal" in capsys.readouterr().out
    assert fake.requests == []
    assert bc.main([*scope, "--go"]) == 1
    assert "can read or change" in capsys.readouterr().err
    fake.fail = lambda method, bucket, key: 403
    assert bc.main([*scope, "--go"]) == 1
    assert "proved" not in capsys.readouterr().out
    fake.fail = lambda method, bucket, key: None if bucket == "home" else 403
    assert bc.main([*scope, "--go"]) == 0
    assert capsys.readouterr().out.count("HTTP 403 (Refused)") == 3


def test_a_too_large_object_is_refused_before_its_download(
    fake: FakeR2, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """It would fill the disk of the pod, and the others wait behind it."""
    monkeypatch.setattr(r2, "MAX_PUT", 3)
    fake.put("backups-pg", "base", b"four")
    fake.put("backups-pg", "wal", b"one")
    assert bc.main(["copy", "--bucket", "backups-pg", "--go"]) == 1
    assert "multipart upload" in capsys.readouterr().err
    assert len(fake.buckets[PG_COPY]) == 1
    assert not any(r.full_url.endswith("backups-pg/base") for r in fake.requests)


DONE = b"begin_wal=1\nstatus=DONE\n"
PRUNE = ["copy", "--bucket", "backups-pg", "--prune", "--go"]


def _base(fake: FakeR2, day: str, *names: str, info: bytes = DONE) -> None:
    """Put the files of one base backup into the bucket of the databases."""
    for name in names or ("backup.info", "data.tar"):
        fake.put("backups-pg", f"pg-19/base/{day}/{name}", info, fake.now)


def test_prune_deletes_only_what_is_old_and_gone(
    fake: FakeR2, capsys: pytest.CaptureFixture[str]
) -> None:
    """A copy goes 35 days after it was made, and only when its object is gone."""
    fake.put("backups-pg", "gone", b"1")
    fake.put("backups-pg", "stays", b"2")
    fake.now = START + timedelta(days=1)
    _base(fake, "1")
    assert bc.main(PRUNE) == 0
    del fake.buckets["backups-pg"]["gone"]
    fake.now += bc.KEEP
    _base(fake, "2")
    assert bc.main(PRUNE) == 0
    assert len(fake.buckets[PG_COPY]) == 6
    fake.now += timedelta(seconds=1)
    assert bc.main(PRUNE[:-1]) == 0
    assert "1 old copies of backups-pg, 0 not deleted" in capsys.readouterr().out
    assert len(fake.buckets[PG_COPY]) == 6
    # The lock of the bucket has the last word.
    assert bc.main(PRUNE) == 1
    assert "error: backups-pg/gone@" in capsys.readouterr().err
    fake.locked = set()
    assert bc.main([*PRUNE[:3], "--go"]) == 0
    assert len(fake.buckets[PG_COPY]) == 6
    assert bc.main(PRUNE) == 0
    assert len(fake.buckets[PG_COPY]) == 5
    assert not any("/gone@" in name for name in fake.buckets[PG_COPY])


@pytest.mark.parametrize("names", [(), ("backup.info",), ("data.tar",)])
def test_no_copy_goes_while_the_base_backups_stand_still(
    fake: FakeR2, capsys: pytest.CaptureFixture[str], names: tuple[str, ...]
) -> None:
    """Only the WAL files go on, so the old copy of the base is the last one."""
    fake.locked = set()
    _base(fake, "1")
    assert bc.main(PRUNE) == 0
    fake.buckets["backups-pg"].clear()
    fake.now = START + timedelta(days=40)
    fake.put("backups-pg", "pg-19/wals/1", b"9")
    if names:
        _base(fake, "2", *names)
    else:
        # Complete, and one second too old.
        fake.now -= bc.BASE_AGE
        _base(fake, "2")
        fake.now += bc.BASE_AGE
    assert bc.main(PRUNE) == 1
    assert "no new base backup, so no copy may go" in capsys.readouterr().err
    kept = [name for name in fake.buckets[PG_COPY] if "/base/1/" in name]
    assert len(kept) == 2


def test_a_failed_base_backup_does_not_count(
    fake: FakeR2, capsys: pytest.CaptureFixture[str]
) -> None:
    """Barman also writes ``backup.info`` when it starts and when it fails."""
    _base(fake, "1", info=b"status=FAILED\nerror=status=DONE\n")
    assert bc.main(PRUNE) == 1
    assert "no new base backup" in capsys.readouterr().err


def test_nothing_is_pruned_after_a_failed_copy_or_from_an_empty_source(
    fake: FakeR2,
) -> None:
    """Whoever empties the bucket of the backups must not empty the copy with it."""
    fake.put(PG_COPY, "backups-pg/old@1", b"1")
    fake.locked = set()
    fake.now = START + timedelta(days=99)
    assert bc.main(PRUNE) == 1
    _base(fake, "1")
    fake.fail = lambda method, bucket, key: 500 if key.endswith("data.tar") else None
    assert bc.main(PRUNE) == 1
    assert "backups-pg/old@1" in fake.buckets[PG_COPY]


def test_the_locked_buckets_exist_and_the_databases_have_their_own() -> None:
    """The pod that copies the databases must not read the snapshots of etcd."""
    assert PG_COPY != ETCD_COPY
    locks = guard.R2_BUCKET_LOCKS
    for name in (ETCD_COPY, PG_COPY):
        assert name in guard.R2_MAIN_BUCKETS
        assert locks[name]["maxAgeSeconds"] < bc.KEEP.total_seconds()


def test_the_addon_holds_the_scripts_and_no_reader_of_etcd() -> None:
    """The cluster runs what the tests run; a pinned chart may hold no links.

    Its pod gets finished key pairs, so the exchange of a Cloudflare token stays out.
    """
    exchange = inspect.getsource(r2.pair_of_token) + "\n\n"
    call = """    token = environ.get("CLOUDFLARE_API_TOKEN")
    if token and not any(pair):
        pair = r2.pair_of_token(account, token)
"""
    cut = {
        "backup_copy.py": (call,),
        "r2_objects.py": (exchange, "import json\n", f'API = "{r2.API}"\n'),
    }
    for name in ("backup_copy.py", "r2_objects.py", "_sigv4.py"):
        script = (ROOT / "scripts" / name).read_text("utf-8")
        for part in cut.get(name, ()):
            assert script.count(part) == 1
            script = script.replace(part, "")
        copied = (ADDON / "files" / name).read_text("utf-8")
        assert copied == script, f"copy {name} again"
    chart = (ADDON / "templates/backup-copy.yaml").read_text("utf-8")
    assert "CLOUDFLARE_API_TOKEN" not in chart
    values = yaml.safe_load((ADDON / "values.yaml").read_text("utf-8"))["backupCopy"]
    assert set(values["buckets"]) == {"backups-pg"}


def test_the_workflow_is_off_and_keeps_its_tokens_in_one_step() -> None:
    """Two runs within an hour after each snapshot, on main only, behind a switch."""
    workflow = yaml.safe_load(WORKFLOW.read_text("utf-8"))
    assert workflow[True]["schedule"] == [{"cron": "14,44 0,6,12,18 * * *"}]
    job = workflow["jobs"]["copy"]
    assert "vars.BACKUP_COPY_ENABLED == 'true'" in job["if"]
    assert "github.ref == 'refs/heads/main'" in job["if"]
    assert job["environment"] == "backup-copy"
    assert job["permissions"] == {"contents": "read"}
    *others, last, databases = job["steps"]
    assert all("secrets." not in yaml.safe_dump(step) for step in others)
    assert databases["run"].endswith("check --bucket backups-pg")
    assert "vars.BACKUP_COPY_DATABASES == 'true'" in databases["if"]
    assert last["run"].index(" copy ") < last["run"].index(" check ")
    alert = workflow["jobs"]["alert"]
    assert "needs.copy.result != 'skipped'" in alert["if"]
    assert "secrets." not in yaml.safe_dump(alert)
