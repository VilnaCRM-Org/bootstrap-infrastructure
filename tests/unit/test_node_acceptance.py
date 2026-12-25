"""Unit tests of the first-week acceptance tests (issue 758, S38.10).

The files in tests/fixtures/acceptance are real output: fio 3.41, pg_test_fsync of
PostgreSQL 19.0 and k6 with one threshold that was crossed on purpose.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import node_acceptance as acceptance  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "acceptance"
NODES = ("main-1", "main-2", "main-3", "rehearsal-1")
WANTED = 864


def _steal(nodes: tuple[str, ...], values: list[float], **extra: Any) -> dict[str, Any]:
    samples = [[1_000_000 + 300 * i, str(value)] for i, value in enumerate(values)]
    result = [{"metric": {"node": node}, "values": samples} for node in nodes]
    return {"status": "success", "data": {"result": result}, **extra}


def _write(path: Path, content: Any) -> None:
    path.write_text(json.dumps(content), encoding="utf-8")


@pytest.fixture
def results(tmp_path: Path) -> Path:
    """Return a folder in which every test passed."""
    for node in NODES:
        shutil.copy(FIXTURES / "fio.json", tmp_path / f"fio-{node}.json")
        shutil.copy(FIXTURES / "fsync.txt", tmp_path / f"fsync-{node}.txt")
    _write(tmp_path / "steal-prod.json", _steal(NODES[:3], [0.01] * WANTED))
    _write(tmp_path / "steal-test.json", _steal(NODES[3:], [0.01] * WANTED))
    held = {"http_req_duration": {"thresholds": {"p(95)<500": False}}, "vus": {}}
    for profile in ("smoke", "average"):
        _write(tmp_path / f"k6-{profile}.json", {"metrics": held})
    summary = {"http_req_duration": {"thresholds": {"p(95)<500": {"ok": True}}}}
    _write(tmp_path / "k6-stress.json", {"metrics": summary})
    loss = {node: {"seconds": 83, "lostWrites": 0} for node in NODES[:3]}
    restore = {"seconds": 1800, "checksumsEqual": True}
    _write(tmp_path / "drills.json", {"nodeLoss": loss, "restore": restore})
    return tmp_path


def _failed(directory: Path) -> list[tuple[str, str, str]]:
    rows = acceptance.evaluate(directory, NODES[:3], NODES[3])
    return [(r.test, r.subject, r.measured) for r in rows if not r.passed]


def test_all_five_tests_pass(results: Path, capsys: pytest.CaptureFixture[str]) -> None:
    output = results / "record.md"
    assert acceptance.main(["check", str(results), "--output", str(output)]) == 0
    text = capsys.readouterr().out
    assert output.read_text("utf-8") == text
    assert "The owner may sign the 12-month term" in text
    assert "| fio, sync latency p99 | main-1 | 0.57 ms |" in text
    assert "| pg_test_fsync, fdatasync | main-1 | 16260 a second |" in text
    assert "30 minutes, checksums equal" in text


def test_nothing_measured_keeps_the_monthly_term(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert acceptance.main(["check", str(tmp_path)]) == 1
    text = capsys.readouterr().out
    assert "**19 of 19 checks failed: stay on the monthly term**" in text
    assert "not run: no fio-main-1.json" in text


def test_a_missing_folder_is_a_usage_error(tmp_path: Path) -> None:
    assert acceptance.main(["check", str(tmp_path / "gone")]) == 2


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"error": 5}, "not readable: fio reports an error"),
        ({"write": {"iops": 0}}, "not readable: fio measured nothing"),
        ({"write": {"iops": True}}, "not readable: not a number"),
        ({"write": {"iops": float("nan")}}, "not readable: not a usable number"),
        ({"write": {}}, "not readable: KeyError"),
        ({"write": {"iops": 499}}, "499 a second"),
        ({"sync": {"lat_ns": {"percentile": {"99.000000": 10_000_000}}}}, "10.00 ms"),
    ],
)
def test_a_slow_or_broken_fio_result_fails(
    results: Path, change: dict[str, Any], reason: str
) -> None:
    document = json.loads((FIXTURES / "fio.json").read_text("utf-8"))
    document["jobs"][0].update(change)
    _write(results / "fio-main-2.json", document)
    ((_, node, measured),) = _failed(results)
    assert (node, measured) == ("main-2", reason)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("        fdatasync       499.000 ops/sec  2000 usecs/op", "499 a second"),
        ("could not open output file", "not readable: no fdatasync line"),
    ],
)
def test_a_slow_or_empty_fsync_result_fails(
    results: Path, text: str, reason: str
) -> None:
    (results / "fsync-main-1.txt").write_text(text, encoding="utf-8")
    assert _failed(results) == [
        (
            "pg_test_fsync, fdatasync" if "499" in text else "pg_test_fsync",
            "main-1",
            reason,
        )
    ]


@pytest.mark.parametrize(
    ("values", "passed"),
    [
        ([0.01] * 400 + [0.05] * 2 + [0.01] * 462, True),
        ([0.01] * 400 + [0.05] * 3 + [0.01] * 461, False),
        ([0.01] * 400 + [float("nan")] * 3 + [0.01] * 461, False),
        ([0.01] * 778, True),
        ([0.01] * 777, False),
    ],
)
def test_steal_must_not_last_and_needs_three_days(
    results: Path, values: list[float], passed: bool
) -> None:
    _write(results / "steal-test.json", _steal(NODES[3:], values))
    assert (not _failed(results)) is passed


def test_a_gap_ends_a_run_of_steal() -> None:
    samples = [(0.0, 0.1), (300.0, 0.1), (900.0, 0.1)]
    assert acceptance.longest_run(samples) == 2


@pytest.mark.parametrize(
    "document",
    [{"status": "error"}, _steal(NODES[3:], [0.0] * WANTED, isPartial=True)],
)
def test_an_incomplete_steal_answer_fails_every_server(
    results: Path, document: dict[str, Any]
) -> None:
    _write(results / "steal-test.json", document)
    reasons = {measured for _, _, measured in _failed(results)}
    assert reasons == {"not readable: steal-test.json is no complete answer"}


def test_a_crossed_k6_threshold_fails(results: Path) -> None:
    shutil.copy(FIXTURES / "k6-crossed.json", results / "k6-smoke.json")
    assert _failed(results) == [("k6, smoke", "test", "http_req_duration p(95)<0.0001")]


def test_k6_without_a_latency_threshold_fails(results: Path) -> None:
    metrics = {"http_req_failed": {"thresholds": {"rate<0.01": False}}}
    _write(results / "k6-average.json", {"metrics": metrics})
    ((_, _, measured),) = _failed(results)
    assert measured == "not readable: no threshold for the latency"


@pytest.mark.parametrize(
    ("loss", "restore", "failed"),
    [
        ({"seconds": 301, "lostWrites": 0}, {}, "Node loss"),
        ({"seconds": 80, "lostWrites": 1}, {}, "Node loss"),
        ({"seconds": -1, "lostWrites": 0}, {}, "Node loss"),
        ({}, {"checksumsEqual": False}, "Full restore from R2"),
        ({}, {"seconds": 0}, "Full restore from R2"),
    ],
)
def test_a_failed_drill_fails(
    results: Path, loss: dict[str, Any], restore: dict[str, Any], failed: str
) -> None:
    drills = json.loads((results / "drills.json").read_text("utf-8"))
    drills["nodeLoss"]["main-1"].update(loss)
    drills["restore"].update(restore)
    _write(results / "drills.json", drills)
    assert [test for test, _, _ in _failed(results)] == [failed]


def test_the_disk_commands_are_bounded_and_clean_up(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert acceptance.main(["commands", "--node", "main-1"]) == 0
    lines = capsys.readouterr().out.splitlines()
    commands = [line for line in lines if not line.startswith("#")]
    assert len(commands) == 2
    assert all("node/main-1 " in line and "@sha256:" in line for line in commands)
    assert all("timeout " in line for line in commands)
    assert "--size=256m" in commands[0] and "--runtime=30" in commands[0]
    assert "; rm -f /host/var/tmp/vilna-fio.tmp'" in commands[0]


def test_the_steal_command_reads_both_clusters(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert acceptance.main(["commands", "--steal", "prod"]) == 0
    assert "> steal-prod.json" in capsys.readouterr().out


def test_a_server_name_cannot_carry_a_command(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        acceptance.main(["commands", "--node", "x; reboot"])
    assert "is no server name" in capsys.readouterr().err


def test_the_images_are_the_reviewed_ones() -> None:
    runbook = (ROOT / "docs/runbooks/k3s-upgrade.md").read_text("utf-8")
    own = (ROOT / "docs/runbooks/first-week-acceptance.md").read_text("utf-8")
    assert acceptance.SHELL_IMAGE in runbook
    assert acceptance.SHELL_IMAGE in own
