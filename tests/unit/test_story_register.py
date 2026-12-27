"""Unit tests of the story register (issue 307, S0.1 and S0.8)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _stories as st  # noqa: E402
import story_register as reg  # noqa: E402

PLAN = """# Plan

## E1 First

### S1.1 Servers

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · x

**Depends on:** none

### S1.2 Chart | values

**Repository:** `website` · **Phase:** P2 · **Milestone:** after M-WEB · x

**Depends on:** S1.1, S1.3

### S1.3 Old way (superseded, ADR-47)

**Repository:** `website` · **Phase:** P2 · **Size:** 0
"""


def story(name: str, **changes: object) -> dict[str, Any]:
    """Return one line of a register that has no problem."""
    raw = {
        "id": name,
        "issue": int(name[-1]) + 10,
        "issueOpen": True,
        "repository": "website",
        "state": "not_started",
        "evidence": "Nothing on main, see website#7 and #8.",
        "paths": [],
        "pullRequests": [],
        "missing": "Everything.",
        "proposeDrop": "",
    }
    return raw | changes


def stories() -> list[dict[str, Any]]:
    """Return a register that fits ``PLAN``."""
    first = {"repository": st.PLATFORM, "state": "done", "missing": ""}
    return [
        story("S1.1", paths=["a.txt"], **first),
        story("S1.2"),
        story("S1.3", state="dropped", missing=""),
    ]


@pytest.fixture
def directory(tmp_path: Path) -> Path:
    """Return a folder with a small plan and its register."""
    (tmp_path / st.PLAN).write_text(PLAN, encoding="utf-8")
    write(tmp_path, stories())
    return tmp_path


def write(directory: Path, lines: object) -> None:
    raw = {
        "asOf": "2026-12-25",
        "commits": [],
        "epicIssues": {"E1": 1},
        "stories": lines,
    }
    (directory / st.REGISTER).write_text(json.dumps(raw), encoding="utf-8")


def problems(directory: Path, lines: list[dict[str, Any]]) -> list[str]:
    write(directory, lines)
    return st.problems_of(*st.load(directory))


def test_committed_register_matches_the_plan(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert reg.main(["check", "--paths"]) == 0
    assert capsys.readouterr().out == "408 stories, all of them match epics.md\n"


def test_committed_page_is_written_from_the_register() -> None:
    page = (st.SPEC / reg.LISTS).read_text(encoding="utf-8")
    assert page == reg.owner_lists(*st.load())


def test_plan_gives_each_field_of_a_story() -> None:
    plan = st.parse_plan(PLAN)
    assert plan["S1.2"] == st.Planned(
        "S1.2", "Chart | values", "website", "P2", "after M-WEB", ("S1.1", "S1.3")
    )
    assert plan["S1.2"].epic == "E1"
    assert plan["S1.3"].superseded
    assert plan["S1.3"].milestone == ""


@pytest.mark.parametrize(
    ("text", "message"),
    [("# Empty\n", "has no story"), (PLAN + PLAN, "has S1.1 twice")],
)
def test_a_plan_that_cannot_be_used_is_refused(text: str, message: str) -> None:
    with pytest.raises(st.StoryError, match=message):
        st.parse_plan(text)


@pytest.mark.parametrize(
    ("lines", "message"),
    [
        (["S1.1"], "not an object"),
        ([{"id": "S1.1"}], "S1.1: unknown or missing fields: evidence, issue"),
        ([{}], "a story without an id: unknown"),
        ([story("S1.1", evidence=3)], "S1.1: a field has the wrong type"),
        ([story("S1.1", paths="a.txt")], "wrong type"),
        ([story("S1.1", pullRequests=[1])], "wrong type"),
        ([story("S1.1", issue=True)], "wrong type"),
        ([story("S1.1", issueOpen="yes")], "wrong type"),
        ([story("S1.1"), story("S1.1")], "has a story twice"),
        (3, "cannot be read"),
    ],
)
def test_a_register_with_a_wrong_line_is_refused(
    directory: Path, capsys: pytest.CaptureFixture[str], lines: object, message: str
) -> None:
    write(directory, lines)
    assert reg.main(["--directory", str(directory), "percentages"]) == 1
    assert message in capsys.readouterr().out


def test_a_missing_file_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert reg.main(["--directory", str(tmp_path), "check"]) == 1
    assert "epics.md" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"state": "almost"}, "unknown state almost"),
        ({"state": "done", "paths": ["a"]}, "is done but names something missing"),
        ({"missing": ""}, "does not say what is missing"),
        (
            {"state": "done", "paths": ["a"], "missing": "", "proposeDrop": "Void."},
            "cannot be proposed for a drop",
        ),
        ({"state": "in_open_pull_request"}, "names no pull request"),
        ({"state": "merged_with_rest"}, "names neither a path nor a pull request"),
        ({"repository": "crm"}, "the plan gives it to website"),
        ({"issue": 0}, "has no issue"),
        ({"evidence": " "}, "has no evidence"),
        ({"pullRequests": ["PR 1"]}, "PR 1 is not written like"),
    ],
)
def test_an_entry_that_contradicts_itself_is_named(
    directory: Path, changes: dict[str, object], message: str
) -> None:
    lines = stories()
    lines[1] |= changes
    found = problems(directory, lines)
    assert len(found) == 1
    assert found[0].startswith("S1.2: ")
    assert message in found[0]


def test_a_superseded_story_must_be_dropped(directory: Path) -> None:
    lines = stories()
    lines[2] = story("S1.3")
    assert problems(directory, lines) == [
        "S1.3: the plan has superseded it, so the state must be dropped"
    ]


def test_plan_and_register_must_have_the_same_stories(directory: Path) -> None:
    assert problems(directory, [*stories()[:2], story("S9.4", issue=11)]) == [
        "S1.3: missing in story-register.json",
        "S9.4: not in epics.md",
        "#11: is the issue of two stories",
    ]


def test_the_order_and_the_epic_issues_are_checked(directory: Path) -> None:
    write(directory, stories()[::-1])
    plan, register = st.load(directory)
    register.epic_issues.clear()
    assert st.problems_of(plan, register) == [
        "story-register.json is not in the order of epics.md",
        "E1: no issue in epicIssues",
    ]


def test_missing_paths_are_named_only_where_they_can_be_seen(
    directory: Path, tmp_path: Path
) -> None:
    lines = stories()
    lines[1]["paths"] = ["b.txt"]
    write(directory, lines)
    _, register = st.load(directory)
    ours = "S1.1: no a.txt in bootstrap-infrastructure"
    assert reg.missing_paths(register, tmp_path, None) == [ours]
    assert reg.missing_paths(register, tmp_path, tmp_path) == [
        ours,
        "S1.2: no b.txt in website",
    ]


def test_percentages_leave_dropped_stories_out(
    directory: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert reg.main(["--directory", str(directory), "percentages"]) == 0
    assert capsys.readouterr().out.splitlines()[2:] == [
        "| E1 | 2 | 1 | 0 | 0 | 1 | 1 | 50 % | 50 % |",
        "| M-WEB | 1 | 1 | 0 | 0 | 0 | 0 | 100 % | 100 % |",
        "| All | 2 | 1 | 0 | 0 | 1 | 1 | 50 % | 50 % |",
    ]


def test_an_epic_without_work_has_no_percentage(directory: Path) -> None:
    lines = stories()
    for line in lines:
        line |= {"state": "dropped", "missing": ""}
    write(directory, lines)
    assert reg.percentages(*st.load(directory))[2].endswith("| - | - |")


def test_write_lists_what_to_close_and_what_to_drop(directory: Path) -> None:
    lines = stories()
    lines[1]["proposeDrop"] = "Not needed."
    lines[2]["issueOpen"] = False
    write(directory, lines)
    assert reg.main(["--directory", str(directory), "write"]) == 0
    page = (directory / reg.LISTS).read_text(encoding="utf-8")
    assert "Issues that can be closed (1)" in page
    assert "### The whole story (1)" in page
    assert "### Only the rest of it (0)" in page
    assert "Closed on GitHub, but not finished (0)" in page
    assert "| Chart \\| values | Not needed. |" in page


def test_close_is_a_dry_run_unless_it_is_told_to_run(
    directory: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(
        reg.subprocess, "run", lambda command, **_: calls.append(command)
    )
    call = ["--directory", str(directory), "close"]
    assert reg.main(call) == 0
    out = capsys.readouterr().out
    assert "gh issue close 11 --repo VilnaCRM-Org/bootstrap-infrastructure" in out
    assert "--reason 'not planned'" in out
    assert "see VilnaCRM-Org/website#7 and #8." in out
    assert out.endswith("# dry run: 2 issues, nothing was closed\n")
    assert calls == []
    assert reg.main([*call, "S1.1", "--run"]) == 0
    assert [command[3] for command in calls] == ["11"]
    assert reg.main([*call, "all", "--run"]) == 0
    assert [command[3] for command in calls] == ["11", "11", "13"]


def test_close_refuses_an_unclear_order(
    directory: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(reg.subprocess, "run", lambda *_, **__: pytest.fail("ran"))
    call = ["--directory", str(directory), "close", "--run"]
    assert reg.main(call) == 1
    assert "needs the names" in capsys.readouterr().err
    assert reg.main([*call, "S1.1", "S1.2"]) == 1
    assert "not finished, or already closed: S1.2" in capsys.readouterr().err


def test_close_stops_at_the_first_refusal_of_github(
    directory: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(command: list[str], **_: object) -> None:
        if command[3] == "13":
            raise subprocess.CalledProcessError(1, "gh")

    monkeypatch.setattr(reg.subprocess, "run", refuse)
    assert reg.main(["--directory", str(directory), "close", "all", "--run"]) == 1
    out = capsys.readouterr().out
    assert "stopped at S1.3, the ones before it are closed: " in out


def test_the_website_milestone_includes_its_exit() -> None:
    plan = st.load()[0]
    assert plan["S19.6"].mweb
    assert plan["S39.1"].milestone == "after M-WEB"
    assert not plan["S39.1"].mweb
