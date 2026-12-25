"""Tests for the locked copy of the backups (issue 696, S36.14)."""

from __future__ import annotations

import base64
import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests/unit")]

import backup_copy as bc  # noqa: E402
import r2_objects as r2  # noqa: E402
from r2_fakes import ACCOUNT, START, FakeR2  # noqa: E402

SSE = base64.b64encode(b"k" * 32).decode()
WORKFLOW = ROOT / ".github/workflows/backup-copy.yml"


@pytest.fixture(name="fake")
def fixture_fake(monkeypatch: pytest.MonkeyPatch) -> FakeR2:
    """Give the script fake buckets, a fixed time and every key pair."""
    fake = FakeR2()
    fake.buckets = {name: {} for name in (*bc.SOURCES, bc.LOCKED, "scratch-restore")}
    fake.locked = {bc.LOCKED}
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
    assert fake.buckets[bc.LOCKED] == {}
    assert bc.main([*copy, "--go"]) == bc.main([*copy, "--go"]) == 0
    assert len(fake.buckets[bc.LOCKED]) == 1
    fake.put("backups-etcd", "main/a", b"two")
    assert bc.main([*copy, "--go"]) == 0
    names = sorted(fake.buckets[bc.LOCKED])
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
    assert len(fake.buckets[bc.LOCKED]) == 1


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
    fake.put(bc.LOCKED, "backups-pg/pg/backup.info@1", b"old", START)
    fake.put(bc.LOCKED, "backups-pg/pg/backup.info@2", b"new", START + timedelta(1))
    fake.put(bc.LOCKED, "backups-pg/no-version", b"x", START)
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
    with pytest.raises(SystemExit):
        bc.main([*command, "--before", "2026-12-25T12:00:00"])


def test_fetch_writes_a_new_private_folder(fake: FakeR2, tmp_path: Path) -> None:
    """The copy outside Cloudflare; a name cannot lead out of the folder."""
    fake.put(bc.LOCKED, "backups-etcd/main/a@1", b"a")
    command = ["fetch", "--bucket", "backups-etcd", "--go", "--to"]
    assert bc.main([*command, str(tmp_path / "out")]) == 0
    assert (tmp_path / "out/main/a").read_bytes() == b"a"
    assert (tmp_path / "out").stat().st_mode & 0o777 == 0o700
    for name in ("../a", "/a"):
        fake.buckets[bc.LOCKED] = {}
        fake.put(bc.LOCKED, f"backups-etcd/{name}@1", b"a")
        assert bc.main([*command, str(tmp_path / "bad")]) == 1
    assert not (tmp_path / "bad").exists()


def test_the_lock_is_proved_by_a_refused_delete(
    fake: FakeR2, capsys: pytest.CaptureFixture[str]
) -> None:
    """S36.13: a delete that works is a failure of the drill."""
    assert bc.main(["lock"]) == 0
    assert "would prove" in capsys.readouterr().out
    assert fake.buckets[bc.LOCKED] == {}
    assert bc.main(["lock", "--go"]) == 0
    assert "refused, as it must be" in capsys.readouterr().out
    fake.locked = set()
    fake.now += timedelta(seconds=1)
    assert bc.main(["lock", "--go"]) == 1
    assert "has no lock" in capsys.readouterr().err
    # An error that is not a refusal proves nothing.
    for number, answer in enumerate((503, TimeoutError()), start=2):
        fake.now = START + timedelta(seconds=number)
        fake.fail = lambda method, bucket, key, a=answer: (  # type: ignore[misc]
            a if method == "DELETE" else None
        )
        fake.locked = {bc.LOCKED}
        assert bc.main(["lock", "--go"]) == 1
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
    assert len(fake.buckets[bc.LOCKED]) == 1
    assert not any(r.full_url.endswith("backups-pg/base") for r in fake.requests)


def test_the_chart_holds_the_scripts_and_no_reader_of_etcd() -> None:
    """The three files are links, so the cluster runs what the tests run."""
    chart = ROOT / "charts/backup-copy"
    for name in ("backup_copy.py", "r2_objects.py", "_sigv4.py"):
        assert (chart / "files" / name).resolve() == ROOT / "scripts" / name
    values = yaml.safe_load((chart / "values.yaml").read_text("utf-8"))["backupCopy"]
    assert values["enabled"] is False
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
