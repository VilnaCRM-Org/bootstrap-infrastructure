"""Unit tests of the triage of the open items (issue 307, S0.3)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _stories as st  # noqa: E402
import backlog_triage as bt  # noqa: E402


def item(number: int, rule: str = "KEEP", **changes: object) -> dict[str, Any]:
    raw = {"number": number, "pull": False, "title": "A title", "rule": rule}
    return raw | {"note": "A reason, see crm#1.", "question": ""} | changes


def triage(
    *items: dict[str, Any], name: str = "crm", **changes: object
) -> dict[str, Any]:
    data = {"open": len(items), "inRegister": 0, "items": list(items)}
    return {"asOf": "2026-12-25", "planned": {}, "repositories": {name: data | changes}}


@pytest.fixture
def register() -> st.Register:
    return st.load()[1]


@pytest.fixture
def directory(tmp_path: Path) -> Path:
    for name in (st.PLAN, st.REGISTER, bt.TRIAGE):
        shutil.copy(st.SPEC / name, tmp_path / name)
    return tmp_path


def test_committed_triage_reconciles_and_its_page_is_current(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert bt.main(["check"]) == 0
    assert "all of them have one rule or a question" in capsys.readouterr().out
    data = json.loads((st.SPEC / bt.TRIAGE).read_text(encoding="utf-8"))
    assert (st.SPEC / bt.PAGE).read_text(encoding="utf-8") == bt.page(data)


@pytest.mark.parametrize(
    ("line", "message"),
    [
        (item(1, ""), "needs one rule or one question"),
        (item(1, question="Close it?"), "needs one rule or one question"),
        (item(1, "LATER"), "has the unknown rule LATER"),
        (item(1, "CLOSE-PR"), "is an issue, so CLOSE-PR does not fit"),
        (item(1, "MOVE", note=""), "has no reason"),
        (item(1, "CLOSE-DUPLICATE", note="Twice."), "does not name the issue"),
    ],
)
def test_an_item_with_a_wrong_rule_is_named(
    register: st.Register, line: dict[str, Any], message: str
) -> None:
    found = bt.problems_of(triage(line), register)
    assert len(found) == 1
    assert found[0].startswith("crm#1 ")
    assert message in found[0]


def test_counts_must_reconcile(register: st.Register) -> None:
    wrong = triage(item(1), item(1), open=3)
    assert bt.problems_of(wrong, register) == [
        "crm: an item is there twice",
        "crm: 3 open items, but the list has another sum",
    ]
    issue = register.entries["S1.1"].issue
    assert bt.problems_of(triage(item(issue), name=st.PLATFORM), register) == [
        "bootstrap-infrastructure: an issue of a story is in the triage"
    ]


def answers(*pages: list[int]) -> Any:
    """Return a stand-in for ``subprocess.run`` that gives one page after the other."""
    left = list(pages)
    return lambda *_, **__: SimpleNamespace(stdout=json.dumps(left.pop(0)))


def test_live_check_reads_every_page_and_names_what_changed(
    register: st.Register, monkeypatch: pytest.MonkeyPatch
) -> None:
    known = list(range(1000, 1000 + bt.PER_PAGE))
    data = triage(*(item(number) for number in known), item(7))
    assert bt.changes(data, register, answers(known, [8])) == [
        "crm: new since the triage: #8",
        "crm: closed since the triage: #7",
    ]
    story = register.entries["S1.1"].issue
    ours = triage(item(7), name=st.PLATFORM)
    current = {e.issue for e in register.entries.values() if e.issueOpen}
    monkeypatch.setattr(bt, "PER_PAGE", 1000)
    assert bt.changes(ours, register, answers([7, *current])) == []
    assert bt.changes(ours, register, answers([7, *(current - {story})])) == [
        "S1.1: issueOpen in story-register.json is out of date"
    ]


def test_live_check_reports_a_change_and_a_silent_github(
    directory: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (directory / bt.TRIAGE).write_text(json.dumps(triage(item(7))), encoding="utf-8")
    call = ["--directory", str(directory), "check", "--live"]
    monkeypatch.setattr(bt.subprocess, "run", answers([7], [8]))
    assert bt.main(call) == 0
    assert bt.main(call) == 1
    assert "crm: new since the triage: #8" in capsys.readouterr().out

    def refuse(*_: object, **__: object) -> None:
        raise subprocess.CalledProcessError(1, "gh", stderr="HTTP 403")

    monkeypatch.setattr(bt.subprocess, "run", refuse)
    assert bt.main(call) == 1
    assert "GitHub did not answer: HTTP 403" in capsys.readouterr().out


def test_write_makes_the_page(directory: Path) -> None:
    assert bt.main(["--directory", str(directory), "write"]) == 0
    assert (directory / bt.PAGE).read_bytes() == (st.SPEC / bt.PAGE).read_bytes()


def test_an_unreadable_triage_is_refused(
    directory: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (directory / bt.TRIAGE).write_text("{", encoding="utf-8")
    assert bt.main(["--directory", str(directory), "check"]) == 1
    assert "cannot check the triage" in capsys.readouterr().out
