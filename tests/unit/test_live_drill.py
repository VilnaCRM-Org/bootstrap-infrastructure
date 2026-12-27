"""Tests for the guide through the live drills."""

from __future__ import annotations

import json
import shlex
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import live_drill as ld  # noqa: E402

CATALOG = ld.load()
DRILL = {
    "id": "demo",
    "title": "Demo",
    "stories": ["S0.0"],
    "where": "test",
    "needs": "nothing",
    "downtime": "none",
    "back": "undo it",
    "stop": ["it burns"],
    "steps": [
        {"do": "Begin.", "mark": "start"},
        {"do": "Run.", "run": "tool ~/x --node {node}", "mark": "end"},
    ],
    "limit": {"from": "start", "to": "end", "minutes": 5, "rule": "NFR-0"},
}


def answers(*texts: str) -> Any:
    """Return an ``ask`` that gives these answers."""
    left: Iterator[str] = iter(texts)
    return lambda _question: next(left)


def ticks(step: float) -> Any:
    """Return a clock that moves by one step at each call."""
    times = iter(range(100))
    return lambda: 1_800_000_000 + step * next(times)


@pytest.fixture(name="demo")
def fixture_demo(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Put one small drill into the catalog."""
    monkeypatch.setattr(ld, "load", lambda: {"intro": [], "drills": [DRILL]})
    return DRILL


def test_the_page_is_made_from_the_catalog() -> None:
    """Nobody edits the page by hand."""
    committed = (ROOT / "docs/runbooks/live-drills.md").read_text("utf-8")
    assert committed == ld.page(CATALOG)


def test_the_drills_on_prod_come_last_and_the_names_are_unique() -> None:
    """The owner can stop after any drill and has touched only test."""
    names = [drill["id"] for drill in CATALOG["drills"]]
    assert len(names) == len(set(names))
    prod = [drill["where"].startswith("prod") for drill in CATALOG["drills"]]
    assert prod == sorted(prod) and any(prod)


@pytest.mark.parametrize("drill", CATALOG["drills"], ids=lambda drill: drill["id"])
def test_every_drill_names_existing_tools_and_its_marks(drill: dict[str, Any]) -> None:
    """A command starts with a known program, and a script in it exists."""
    makefile = (ROOT / "Makefile").read_text("utf-8")
    for step in drill["steps"]:
        words = shlex.split(step.get("run", "make edge-tls-probe"))
        assert words[0] in ("uv", "make", "kubectl", "pulumi")
        if words[0] == "uv":
            assert (ROOT / words[3]).is_file()
        if words[0] == "make":
            assert f"\n{words[1]}:" in makefile
    marks = [step["mark"] for step in drill["steps"] if "mark" in step]
    limit = drill.get("limit")
    assert marks == ([limit["from"], limit["to"]] if limit else [])


def test_node_loss_measures_the_deployments_after_the_taint() -> None:
    """The other servers still answer, so a good site proves no recovery."""
    (drill,) = [d for d in CATALOG["drills"] if d["id"] == "node-loss"]
    runs = [step.get("run", "") for step in drill["steps"]]
    (taint,) = [i for i, run in enumerate(runs) if run.endswith(":NoExecute")]
    (mark,) = [i for i, s in enumerate(drill["steps"]) if s.get("mark") == "recovered"]
    assert taint < mark and "get deployments" in runs[mark]


def test_every_story_with_a_live_part_has_a_drill() -> None:
    """The stories of this change that only a live drill can finish."""
    covered = {story for drill in CATALOG["drills"] for story in drill["stories"]}
    assert covered >= {
        "S1.12",
        "S1.13",
        "S1.14",
        "S29.4",
        "S36.13",
        "S36.14",
        "S38.4",
        "S38.10",
        "S39.9",
        "S39.11",
        "S39.13",
    }


def test_an_empty_field_is_refused(tmp_path: Path) -> None:
    """No drill without its way back and its stop conditions."""
    path = tmp_path / "x.json"
    path.write_text(json.dumps({"drills": [{**DRILL, "stop": [], "back": ""}]}))
    with pytest.raises(ld.DrillError, match="nothing in back, stop"):
        ld.load(path)


def test_without_go_nothing_runs(
    demo: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """The dry run shows the steps, the way back and the stop conditions."""
    assert ld.main(["run", "demo"], answers(), pytest.fail) == 0
    text = capsys.readouterr().out
    for part in ("Way back: undo it", "Stop if: it burns", "{node}", "Nothing ran"):
        assert part in text
    assert ld.main(["list"]) == ld.main(["page"]) == 0
    assert "1. demo: Demo (test)" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("minutes", "status", "text"),
    [(4, 0, "**PASSED**: 4.0 of 5"), (6, 1, "**OVER THE LIMIT**: 6.0 of 5")],
)
def test_the_time_is_compared_with_its_limit(
    demo: dict[str, Any], tmp_path: Path, minutes: float, status: int, text: str
) -> None:
    """The record has every step with its time and the result."""
    ran: list[Any] = []
    record = tmp_path / "record.md"
    command = ["run", "demo", "--go", "--record", str(record), "--set", "node=main-1"]
    code = ld.main(
        command,
        answers("y", "Y", "y"),
        lambda argv: bool(ran.append(argv)),
        ticks(minutes * 60),
    )
    assert code == status
    assert ran == [["tool", str(Path("~/x").expanduser()), "--node", "main-1"]]
    written = record.read_text("utf-8")
    assert text in written
    assert written.count("| done |") == 2


@pytest.mark.parametrize(
    ("texts", "result"),
    [
        (("n",), "STOPPED"),
        (("y", ""), "STOPPED"),
        (("y", "y", "r", ""), "FAILED"),
    ],
)
def test_a_stop_and_a_failure_end_the_drill_with_the_way_back(
    demo: dict[str, Any],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    texts: tuple[str, ...],
    result: str,
) -> None:
    """Nothing runs after it, and the record stays."""
    record = tmp_path / "record.md"
    command = ["run", "demo", "--go", "--record", str(record), "--set", "node=a"]
    assert ld.main(command, answers(*texts), lambda argv: 1, ticks(1)) == 1
    assert "The drill ends here. Way back: undo it" in capsys.readouterr().out
    assert f"**{result}**" in record.read_text("utf-8")


def test_a_failed_command_can_run_again_and_a_person_judges_the_output(
    demo: dict[str, Any], tmp_path: Path
) -> None:
    """An API that still starts is no failure; a wrong list with exit code 0 is one."""
    for last, status in (("y", 0), ("n", 1)):
        codes = iter((1, 0, 0))
        command = ["run", "demo", "--go", "--set", "node=a"]
        command += ["--record", str(tmp_path / last)]
        ask = answers("y", "y", "r", "R", last)
        assert ld.main(command, ask, lambda argv, c=codes: next(c), ticks(1)) == status  # type: ignore[misc]


def test_a_drill_without_a_limit_just_passes() -> None:
    """Some drills prove a refusal, not a time."""
    assert ld.verdict({}, {}, "done") == "**PASSED**"
    assert ld.page({"intro": [], "drills": [{**DRILL, "steps": []}]})


def test_a_step_without_a_mark_has_no_time(tmp_path: Path) -> None:
    """Only the two marked steps count for the limit."""
    drill = {**DRILL, "steps": [{"do": "Look."}], "limit": None}
    record = tmp_path / "record.md"
    assert ld.walk(drill, {}, record, answers("y"), pytest.fail, ticks(1))


@pytest.mark.parametrize(
    ("command", "text"),
    [
        (["run", "other"], "no drill is named other"),
        (["run", "demo", "--set", "node=a b"], "without spaces"),
        (["run", "demo", "--set", "node=--all"], "without spaces"),
        (["run", "demo", "--go"], "--set node="),
        (["run", "demo", "--go", "--set", "node=a"], "a new file"),
        (["run", "demo", "--go", "--set", "node=a", "--record", "/"], "a new file"),
    ],
)
def test_wrong_input_is_refused_before_the_first_step(
    demo: dict[str, Any],
    capsys: pytest.CaptureFixture[str],
    command: list[str],
    text: str,
) -> None:
    """A setting cannot smuggle in another word."""
    assert ld.main(command, answers(), pytest.fail) == 1
    assert text in capsys.readouterr().err


def test_the_real_runner(capsys: pytest.CaptureFixture[str]) -> None:
    """No shell; a missing program is a failed step."""
    assert ld.system_run([sys.executable, "-c", "raise SystemExit(3)"]) == 3
    assert ld.system_run(["/no/such/program"]) == 127
    assert "FileNotFoundError" in capsys.readouterr().err
