"""Tests of the offline guard run behind the check Local Battery (issue 768)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import contabo_guard_battery as battery  # noqa: E402
import contabo_preapply_guard as guard  # noqa: E402

WORKFLOW = battery.ROOT / ".github/workflows/contabo-pulumi.yml"


def _answer(monkeypatch: pytest.MonkeyPatch, command: str, *findings: str) -> None:
    """Replace one guard command with a fixed answer."""
    result = guard.GuardResult(command, findings)
    monkeypatch.setitem(guard.COMMANDS, command, lambda args: [result])


def test_the_committed_files_pass_and_every_bad_preview_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert battery.main() == 0
    assert "8 accepted and 5 refused" in capsys.readouterr().out


@pytest.mark.parametrize("command", ["preview", "firewall"])
def test_a_guard_that_accepts_everything_fails_the_check(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    """The check must notice when a guard stops refusing."""
    _answer(monkeypatch, command)
    assert battery.main() == 1
    assert "was not refused" in capsys.readouterr().out


def test_a_refusal_for_another_reason_does_not_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _answer(monkeypatch, "preview", "other")
    wrong = battery.problems(battery.ROOT)
    assert sum("was not refused" in line for line in wrong) == 4


def test_a_missing_file_is_a_problem(tmp_path: Path) -> None:
    wrong = battery.problems(tmp_path)
    total = len(battery.accepted_commands(tmp_path)) + len(battery.REFUSED)
    assert len(wrong) == total


def test_every_refused_fixture_is_used() -> None:
    names = {path.name for path in (battery.ROOT / battery.FIXTURES).iterdir()}
    assert names == {"accepted.json", *(name for name, _, _ in battery.REFUSED)}


def test_the_apply_job_runs_the_same_guard_commands() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    commands = {argv[0] for argv in battery.accepted_commands(battery.ROOT)}
    for command in commands:
        assert f'"${{guard[@]}}" {command} ' in text, command
    assert f"RECORD_PATH: {battery.RECORD}" in text
