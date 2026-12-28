"""Tests of the restore drill (add-on `restore-drill`, issues 603 and 604)."""

from __future__ import annotations

import contextlib
import http.client
import importlib.util
import json
import runpy
import sys
import urllib.error
from datetime import UTC, datetime
from email.message import Message
from pathlib import Path
from typing import Any

import pytest
import yaml

ADDONS = Path(__file__).resolve().parents[2] / "platform/addons"
FILES = ADDONS / "restore-drill/files/restore-drill"
SPEC = importlib.util.spec_from_file_location("rd", FILES / "restore_drill.py")
assert SPEC and SPEC.loader
rd: Any = importlib.util.module_from_spec(SPEC)
sys.modules["rd"] = rd  # the dataclasses look their module up
with pytest.MonkeyPatch.context() as patch:
    # A pinned chart may hold no __pycache__.
    patch.setattr(sys, "dont_write_bytecode", True)
    SPEC.loader.exec_module(rd)

LSN = 100 * rd.SEGMENT
PATH = "/apis/postgresql.cnpg.io/v1/namespaces/databases/clusters"
NAME = "pg-drill-latest"
LABELS = {"app.kubernetes.io/name": "restore-drill"}


def write(
    work: Path,
    label: str,
    tables: dict[str, tuple[int, int]],
    *,
    database: str = "core",
    lsn: int = LSN,
    smoke: str = "t",
    extra: tuple[str, ...] = (),
    done: bool = True,
    writes: int = 0,
) -> None:
    lines = [f"lsn\t{lsn}", f"smoke\t{smoke}", *extra]
    lines += [
        f"table\t{name}\t{rows}\t{total}\t{writes}"
        for name, (rows, total) in tables.items()
    ]
    path = work / label / f"{database}.tsv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([*lines, *(["done"] if done else [])]) + "\n")


def three(work: Path, restored: dict[str, tuple[int, int]], **options: Any) -> None:
    """The source holds t1 without a change, and t2 that grows during the drill."""
    write(work, rd.SOURCE, {"public.t1": (3, 7), "public.t2": (1, 1)})
    write(work, rd.RESTORED, restored, **options)
    write(work, rd.SOURCE_AFTER, {"public.t1": (3, 7), "public.t2": (2, 5)})


# ---------------------------------------------------------------------- comparison


def test_equal_tables_pass_and_a_moving_table_is_only_looked_for(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    three(tmp_path, {"public.t1": (3, 7), "public.t2": (9, 9)}, lsn=LSN - rd.SEGMENT)
    assert rd.judge(tmp_path, ["core"], alone=False)
    out = capsys.readouterr().out
    assert out == "PASS core: 2 tables, 12 rows, 1 equal to the source\n"


@pytest.mark.parametrize(
    ("restored", "options", "problem"),
    [
        ({"public.t1": (2, 7), "public.t2": (1, 1)}, {}, "t1 differs: 2 rows, the"),
        ({"public.t1": (3, 8), "public.t2": (1, 1)}, {}, "t1 differs: 3 rows, the"),
        ({"public.t2": (1, 1)}, {}, "public.t1 is missing"),
        ({"public.t1": (3, 7)}, {}, "public.t2 is missing"),
        (
            {"public.t1": (3, 7), "public.t2": (1, 1)},
            {"lsn": LSN - rd.SEGMENT - 1},
            "bytes of WAL behind",
        ),
        (
            {"public.t1": (3, 7), "public.t2": (1, 1)},
            {"smoke": "f"},
            "smoke query did not give t",
        ),
        (
            {"public.t1": (3, 7), "public.t2": (1, 1)},
            {"extra": ("unreadable\tpublic.x",)},
            "no right to read public.x",
        ),
        ({}, {"done": False}, "restored database cannot be read"),
    ],
)
def test_a_difference_fails_the_database(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    restored: dict[str, tuple[int, int]],
    options: dict[str, Any],
    problem: str,
) -> None:
    three(tmp_path, restored, **options)
    assert not rd.judge(tmp_path, ["core"], alone=False)
    out = capsys.readouterr().out
    assert out.startswith("FAIL core:")
    assert problem in out


@pytest.mark.parametrize(
    ("source", "found", "writes", "result"),
    [
        ((0, 0), (1, 9), 6, ([], 0)),
        ((50, 1), (51, 9), 6, ([], 0)),
        ((50, 1), (50, 1), 6, ([], 1)),
        ((50, 1), (51, 9), 4, (["q differs: 51 rows, the source has 50"], 0)),
        ((50, 1), (0, 0), 6, (["q lost more rows than were written meanwhile"], 0)),
        ((50, 1), (10, 9), 6, (["q lost more rows than were written meanwhile"], 0)),
        ((50, 1), (48, 9), 6, ([], 0)),
        ((50, 1), (0, 0), 54, (["q differs: 0 rows, the source has 50"], 0)),
    ],
)
def test_a_row_that_came_and_went_excuses_a_difference_but_no_empty_copy(
    tmp_path: Path,
    source: tuple[int, int],
    found: tuple[int, int],
    writes: int,
    result: tuple[list[str], int],
) -> None:
    """The source looks the same before and after, but its counter may have moved."""
    write(tmp_path, rd.SOURCE, {"q": source}, writes=4)
    write(tmp_path, rd.RESTORED, {"q": found})
    write(tmp_path, rd.SOURCE_AFTER, {"q": source}, writes=writes)
    states = [
        rd.read_state(tmp_path / label / "core.tsv")
        for label in (rd.SOURCE, rd.RESTORED, rd.SOURCE_AFTER)
    ]
    assert rd.compare(*states) == result


@pytest.mark.parametrize(
    ("before", "found", "after", "reported"),
    [
        ((50, 1), (0, 0), (51, 2), True),
        ((50, 1), (49, 3), (51, 2), False),
        ((0, 0), (0, 0), (1, 2), False),
        ((50, 1), (0, 0), (0, 0), False),
    ],
)
def test_a_busy_table_that_came_back_empty_is_reported(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    before: tuple[int, int],
    found: tuple[int, int],
    after: tuple[int, int],
    reported: bool,
) -> None:
    rows = zip((rd.SOURCE, rd.RESTORED, rd.SOURCE_AFTER), (before, found, after))
    for label, busy in rows:
        write(tmp_path, label, {"busy": busy, "quiet": (1, 1)})
        write(tmp_path, label, {"busy": busy}, database="users")
    assert rd.judge(tmp_path, ["core"], alone=False)
    assert ("note: busy came back empty" in capsys.readouterr().out) is reported
    rd.judge(tmp_path, ["core", "users"], alone=False)
    assert ("FAIL users" in capsys.readouterr().out) is reported


@pytest.mark.parametrize(
    ("found", "after", "writes", "lost"),
    [
        ((10, 3), (51, 2), 1, True),
        ((50, 3), (51, 2), 1, False),
        ((10, 3), (9, 2), 41, False),
        ((0, 0), (0, 0), 1, False),
    ],
)
def test_a_busy_table_may_lose_only_as_many_rows_as_were_written(
    tmp_path: Path,
    found: tuple[int, int],
    after: tuple[int, int],
    writes: int,
    lost: bool,
) -> None:
    """The last case is a table that was truncated, which counts no row."""
    write(tmp_path, rd.SOURCE, {"busy": (50, 1)})
    write(tmp_path, rd.RESTORED, {"busy": found})
    write(tmp_path, rd.SOURCE_AFTER, {"busy": after}, writes=writes)
    states = [
        rd.read_state(tmp_path / label / "core.tsv")
        for label in (rd.SOURCE, rd.RESTORED, rd.SOURCE_AFTER)
    ]
    problems, _ = rd.compare(*states)
    assert any("lost more rows" in problem for problem in problems) is lost


def test_a_database_without_a_quiet_table_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for label, total in ((rd.SOURCE, 1), (rd.RESTORED, 2), (rd.SOURCE_AFTER, 3)):
        write(tmp_path, label, {"a": (1, total)})
    assert not rd.judge(tmp_path, ["core"], alone=False)
    assert "no content was compared" in capsys.readouterr().out


def test_a_table_dropped_during_the_drill_is_no_problem(tmp_path: Path) -> None:
    write(tmp_path, rd.SOURCE, {"a": (1, 1), "b": (1, 1)})
    write(tmp_path, rd.RESTORED, {"a": (1, 1)})
    write(tmp_path, rd.SOURCE_AFTER, {"a": (1, 1)})
    assert rd.judge(tmp_path, ["core"], alone=False)


def test_an_unreachable_source_or_database_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path, rd.RESTORED, {"a": (1, 1)})
    assert not rd.judge(tmp_path, ["core", "users"], alone=False)
    out = capsys.readouterr().out
    assert "FAIL core" in out
    assert "FAIL users" in out
    assert "the source database cannot be read" in out


def test_one_failed_database_fails_the_drill(tmp_path: Path) -> None:
    for database, total in (("core", 7), ("users", 8)):
        for label in (rd.SOURCE, rd.SOURCE_AFTER):
            write(tmp_path, label, {"a": (3, 7)}, database=database)
        write(tmp_path, rd.RESTORED, {"a": (3, total)}, database=database)
    assert not rd.judge(tmp_path, ["core", "users"], alone=False)
    assert rd.judge(tmp_path, ["core"], alone=False)


def test_a_drill_that_checked_nothing_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for label in (rd.SOURCE, rd.RESTORED, rd.SOURCE_AFTER):
        write(tmp_path, label, {})
    assert not rd.judge(tmp_path, ["core"], alone=False)
    assert "the drill proves nothing" in capsys.readouterr().out


def test_an_old_target_is_judged_on_its_own(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path, rd.RESTORED, {"a": (4, 1)})
    assert rd.judge(tmp_path, ["core"], alone=True)
    assert "PASS core: 1 tables, 4 rows, 1 read" in capsys.readouterr().out


# --------------------------------------------------------------------- the cluster


class Cluster:
    """A Kubernetes API with one scratch cluster."""

    def __init__(self, tmp_path: Path) -> None:
        self.clock = datetime(2026, 12, 23, 12, tzinfo=UTC).timestamp()
        self.existing: dict[str, Any] | None = None
        self.calls: list[tuple[str, str, Any]] = []
        self.create_status = 201
        self.ready_after = 2
        self.stuck = False
        self.work = tmp_path / "work"
        self.work.mkdir()
        self.file = tmp_path / "cluster.json"
        manifest = {
            "metadata": {"name": NAME, "namespace": "databases", "labels": LABELS},
            "spec": {"bootstrap": {"recovery": {"source": "pg"}}},
        }
        self.file.write_text(json.dumps(manifest))
        self.drill = rd.Drill(self.api, lambda: self.clock, self.sleep)

    def sleep(self, seconds: float) -> None:
        self.clock += seconds

    def api(self, method: str, path: str, body: Any) -> tuple[int, dict[str, Any]]:
        self.calls.append((method, path, body))
        if method == "POST":
            if self.create_status == 201:
                self.existing = body
            return self.create_status, {}
        assert path == f"{PATH}/{NAME}"
        if self.existing is None:
            return 404, {}
        if method == "DELETE":
            assert body == {"propagationPolicy": "Foreground"}
            self.existing = self.existing if self.stuck else None
            return 200, {}
        self.ready_after -= 1
        ready = "True" if self.ready_after < 0 else "False"
        status = {
            "phase": "Setting up",
            "conditions": [{"type": "Ready", "status": ready}],
        }
        return 200, {**self.existing, "status": status}

    def main(self, command: str, *extra: str) -> int:
        paths = [f"--work={self.work}", f"--cluster={self.file}"]
        return rd.main([command, *paths, *extra], self.drill)

    def restore(self, *extra: str) -> dict[str, Any]:
        assert self.main("restore", "--settle-seconds=90", "--minutes=1", *extra) == 0
        return json.loads((self.work / "restore.json").read_text())

    def created(self) -> dict[str, Any]:
        (body,) = [body for method, _, body in self.calls if method == "POST"]
        return body


@pytest.fixture
def cluster(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Cluster:
    monkeypatch.setenv("POD_NAME", "drill-1")
    monkeypatch.setenv("POD_UID", "uid-1")
    return Cluster(tmp_path)


def test_restore_waits_for_the_archive_and_ties_the_cluster_to_the_pod(
    cluster: Cluster,
) -> None:
    start = cluster.clock
    assert cluster.restore() == {"seconds": 2 * rd.POLL_SECONDS}
    assert cluster.clock == start + 90 + 2 * rd.POLL_SECONDS
    body = cluster.created()
    assert body["metadata"]["ownerReferences"][0]["uid"] == "uid-1"
    assert "recoveryTarget" not in body["spec"]["bootstrap"]["recovery"]


def test_restore_of_an_old_target_does_not_wait(cluster: Cluster) -> None:
    cluster.restore("--age-hours=335")
    recovery = cluster.created()["spec"]["bootstrap"]["recovery"]
    assert recovery["recoveryTarget"] == {"targetTime": "2026-12-09 13:00:00+00"}


def test_restore_removes_a_leftover_of_an_earlier_drill(cluster: Cluster) -> None:
    cluster.existing = {"metadata": {"labels": LABELS}}
    assert "seconds" in cluster.restore()
    assert [method for method, _, _ in cluster.calls[:3]] == ["GET", "DELETE", "GET"]


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        ({"create_status": 403}, "was refused (status 403)"),
        ({"ready_after": 10**6}, "no restored cluster after 1 minutes: Setting up"),
        ({"existing": {"metadata": {}}}, "or not of the drill"),
        (
            {"existing": {"metadata": {"labels": LABELS}}, "stuck": True},
            "is still there",
        ),
    ],
)
def test_a_failed_restore_leaves_its_reason_for_the_verdict(
    cluster: Cluster,
    capsys: pytest.CaptureFixture[str],
    setup: dict[str, Any],
    reason: str,
) -> None:
    for key, value in setup.items():
        setattr(cluster, key, value)
    assert reason in cluster.restore()["error"]
    assert cluster.main("verdict", "core") == 1
    assert "restore drill FAILED" in capsys.readouterr().out


def test_a_restore_that_breaks_still_ends_with_a_verdict_and_no_cluster(
    cluster: Cluster,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Without a result the verdict would not start, and the copy would stay."""

    def broken(drill: rd.Drill, manifest: dict[str, Any], args: Any) -> int:
        drill.api("POST", PATH, {**manifest})
        raise KeyError("a detail that must not be shown")

    monkeypatch.setattr(rd, "restore", broken)
    assert cluster.restore() == {"error": "the restore step broke (KeyError)"}
    assert cluster.main("verdict", "core") == 1
    assert cluster.existing is None
    assert "a detail" not in capsys.readouterr().out


def test_verdict_passes_and_deletes_the_scratch_cluster(
    cluster: Cluster, capsys: pytest.CaptureFixture[str]
) -> None:
    cluster.restore()
    three(cluster.work, {"public.t1": (3, 7), "public.t2": (1, 1)})
    assert cluster.main("verdict", "core") == 0
    assert cluster.existing is None
    out = capsys.readouterr().out
    assert "restored in 10 seconds" in out
    assert out.endswith("restore drill passed\n")


def test_verdict_fails_when_the_scratch_cluster_stays(
    cluster: Cluster, capsys: pytest.CaptureFixture[str]
) -> None:
    cluster.restore()
    write(cluster.work, rd.RESTORED, {"a": (1, 1)})
    cluster.stuck = True
    assert cluster.main("verdict", "--alone", "core") == 1
    assert "delete it by hand" in capsys.readouterr().out


class Bridge:
    """alert-bridge, which fails ``failures`` times before it takes a report."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, failures: int) -> None:
        self.failures = failures
        self.reports: list[dict[str, Any]] = []
        monkeypatch.setattr(rd.urllib.request, "urlopen", self.open)

    def open(self, request: Any, timeout: int) -> Any:
        assert (request.method, request.full_url) == ("POST", "http://bridge/drills")
        if self.failures:
            self.failures -= 1
            raise urllib.error.HTTPError(request.full_url, 503, "no", Message(), None)
        self.reports.append(json.loads(request.data))
        return contextlib.nullcontext()


REPORT = ("--drill=latest", "--report=http://bridge/drills")


def test_the_report_names_the_databases_and_no_number_of_rows(
    cluster: Cluster, monkeypatch: pytest.MonkeyPatch
) -> None:
    bridge = Bridge(monkeypatch, failures=2)
    cluster.restore()
    three(cluster.work, {"public.t1": (3, 7)})
    assert cluster.main("verdict", *REPORT, "core", "users") == 1
    lines = ["FAIL core", "FAIL users"]
    report = {"drill": "latest", "passed": False, "lines": lines, "seconds": 10}
    assert bridge.reports == [report]


@pytest.mark.parametrize(
    ("setup", "code", "lines"),
    [
        ({}, 0, ["PASS core"]),
        ({"stuck": True}, 1, ["PASS core", "FAIL the removal of the scratch cluster"]),
    ],
)
def test_the_report_has_the_verdict(
    cluster: Cluster,
    monkeypatch: pytest.MonkeyPatch,
    setup: dict[str, Any],
    code: int,
    lines: list[str],
) -> None:
    bridge = Bridge(monkeypatch, failures=0)
    cluster.restore()
    write(cluster.work, rd.RESTORED, {"a": (1, 1)})
    for key, value in setup.items():
        setattr(cluster, key, value)
    assert cluster.main("verdict", "--alone", *REPORT, "core") == code
    assert bridge.reports[0]["passed"] is (code == 0)
    assert bridge.reports[0]["lines"] == lines


def test_a_failed_restore_is_reported_without_the_reason(
    cluster: Cluster, monkeypatch: pytest.MonkeyPatch
) -> None:
    bridge = Bridge(monkeypatch, failures=0)
    cluster.create_status = 403
    cluster.restore()
    assert cluster.main("verdict", *REPORT, "core") == 1
    lines = ["FAIL the restore"]
    assert bridge.reports == [{"drill": "latest", "passed": False, "lines": lines}]


def test_a_lost_report_does_not_change_the_verdict(
    cluster: Cluster,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    Bridge(monkeypatch, failures=99)
    cluster.restore()
    write(cluster.work, rd.RESTORED, {"a": (1, 1)})
    assert cluster.main("verdict", "--alone", *REPORT, "core") == 0
    assert "note: the report was not sent (HTTPError)" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("setup", "message"),
    [
        ({}, "restored in 10 seconds\nPASS core\nrestore drill passed"),
        (
            {"create_status": 403},
            "the scratch cluster was refused (status 403)\nFAIL the restore\n"
            "restore drill FAILED",
        ),
    ],
)
def test_the_last_message_has_the_verdict_and_no_number_of_rows(
    cluster: Cluster, tmp_path: Path, setup: dict[str, Any], message: str
) -> None:
    for key, value in setup.items():
        setattr(cluster, key, value)
    cluster.restore()
    write(cluster.work, rd.RESTORED, {"public.secret": (3, 1)})
    path = tmp_path / "message"
    cluster.main("verdict", "--alone", f"--message={path}", "core")
    assert path.read_text() == message


def test_a_lost_message_does_not_change_the_verdict(
    cluster: Cluster, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cluster.restore()
    write(cluster.work, rd.RESTORED, {"a": (1, 1)})
    path = tmp_path / "no-folder" / "message"
    assert cluster.main("verdict", "--alone", f"--message={path}", "core") == 0
    out = capsys.readouterr().out
    assert "note: the message was not written (FileNotFoundError)" in out


# ----------------------------------------------------------------- by hand and effects


def test_check_reads_both_clusters_with_the_script(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The real collect.sh with a fake psql; the second database is unreachable."""
    psql = tmp_path / "bin/psql"
    psql.parent.mkdir()
    psql.write_text(
        '#!/bin/sh\necho "$@" >> "$CALLS"\n'
        'case "$*" in *--dbname=gone*) exit 2;; esac\n'
        '[ "$PGPASSWORD" = pw ] || exit 3\n'
        "printf 'lsn\\t5\\nsmoke\\tt\\ntable\\tpublic.a\\t1\\t2\\t3\\ndone\\n'\n"
    )
    psql.chmod(0o755)
    calls = tmp_path / "calls"
    monkeypatch.setenv("PATH", f"{psql.parent}:/usr/bin:/bin")
    monkeypatch.setenv("CALLS", str(calls))
    monkeypatch.setenv("ATTEMPTS", "1")
    for name in ("core", "gone"):
        (tmp_path / "logins" / name).mkdir(parents=True)
        (tmp_path / "logins" / name / "username").write_text(f"{name}-user")
        (tmp_path / "logins" / name / "password").write_text("pw")
    argv = ["check", "--source=127.0.0.1:5001", "--restored=127.0.0.1:5002"]
    argv += [f"--logins={tmp_path / 'logins'}"]
    assert rd.main([*argv, "core"]) == 0
    assert "PASS core: 1 tables" in capsys.readouterr().out
    lines = calls.read_text().splitlines()
    assert ["--port=5001" in line for line in lines] == [True, False, True]
    assert all("--username=core-user" in line and "pw" not in line for line in lines)
    assert rd.main([*argv, "core", "gone"]) == 1
    assert "FAIL gone" in capsys.readouterr().out


def test_api_client_sends_the_token_and_reports_errors_as_a_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "token").write_text("abc")
    monkeypatch.setattr(rd, "TOKEN_DIR", tmp_path)
    monkeypatch.setenv("KUBERNETES_SERVICE_HOST", "10.0.0.1")
    monkeypatch.setattr(rd.ssl, "create_default_context", lambda cafile: cafile)
    seen = []

    class Response:
        status = 201

        def __enter__(self) -> Response:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def read(self) -> bytes:
            return b'{"a": 1}'

    def respond(request: Any, timeout: int, context: str) -> Response:
        seen.append((request.full_url, request.data, request.headers["Authorization"]))
        return Response()

    monkeypatch.setattr(rd.urllib.request, "urlopen", respond)
    monkeypatch.setattr(rd, "Drill", lambda api, now, sleep: api)
    monkeypatch.setattr(rd, "run_verdict", lambda api, args: api("POST", "/x", {})[0])
    assert rd.main(["verdict", "--work=w", "--cluster=c", "core"]) == 0
    api = rd.cluster_api()
    assert api("GET", "/x", None) == (201, {"a": 1})
    assert seen == [
        ("https://10.0.0.1/x", b"{}", "Bearer abc"),
        ("https://10.0.0.1/x", None, "Bearer abc"),
    ]

    def fail(error: Exception) -> Any:
        def call(*_: Any, **__: Any) -> None:
            raise error

        return call

    naps: list[float] = []
    monkeypatch.setattr(rd.time, "sleep", naps.append)
    refused = urllib.error.HTTPError("u", 409, "conflict", {}, None)  # type: ignore[arg-type]
    cut = http.client.IncompleteRead(b"{")
    for error, status in ((refused, 409), (OSError("no route"), 0), (cut, 0)):
        monkeypatch.setattr(rd.urllib.request, "urlopen", fail(error))
        assert api("GET", "/x", None) == (status, {})
    assert len(naps) == 2 * rd.API_ATTEMPTS


def test_the_command_line_names_what_is_missing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["restore_drill.py"])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(str(FILES / "restore_drill.py"), run_name="__main__")
    assert exit_info.value.code == 2
    assert "restore,verdict,check" in capsys.readouterr().err


def test_the_drill_repeats_what_the_databases_say() -> None:
    """Another image, a missing database or a smaller limit would fail the restore."""
    drill, databases = (
        yaml.safe_load((ADDONS / name / "values.yaml").read_text("utf-8"))
        for name in ("restore-drill", "databases")
    )
    assert drill["cluster"]["image"] == databases["cluster"]["image"]
    assert drill["cluster"]["parameters"] == databases["cluster"]["parameters"]
    assert drill["databases"] == sorted(databases["databases"])
    for env in ("test", "prod"):
        own = yaml.safe_load((ADDONS / f"databases/values-{env}.yaml").read_text())
        assert set(own["databases"]) <= set(drill["databases"])
        assert not {"image", "parameters"} & own["cluster"].keys()


def test_a_drill_of_prod_never_compares() -> None:
    """With ``compare`` a drill connects to `pg` and gets a rule for it."""
    values = yaml.safe_load((ADDONS / "restore-drill/values-prod.yaml").read_text())
    drills = values["restoreDrill"]["drills"].values()
    assert drills
    assert not any("compare" in drill for drill in drills)
