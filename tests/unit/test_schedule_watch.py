"""Unit tests of the watch for stopped schedules (S37.2 and S39.6)."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import schedule_watch as watch  # noqa: E402

NOW = datetime(2026, 12, 23, 12, tzinfo=UTC)
GOOD = {
    "workflow_runs": [{"created_at": "2026-12-23T02:20:00Z", "conclusion": "success"}]
}


def _workflows(state: str = "active", total: int = 2) -> dict[str, Any]:
    return {
        "total_count": total,
        "workflows": [
            {"path": ".github/workflows/a.yml", "state": state},
            {"path": "dynamic/dependabot/update", "state": "disabled_manually"},
        ],
    }


def _main(tmp_path: Path, workflows: object, backups: object) -> int:
    paths = []
    for name, document in (("w", workflows), ("b", backups)):
        path = tmp_path / name
        path.write_text(json.dumps(document), "utf-8")
        paths.append(str(path))
    return watch.main(["--workflows", paths[0], "--backups", paths[1]], NOW)


@pytest.mark.parametrize("state", ["active", "deleted"])
def test_active_workflows_and_a_fresh_backup_are_good(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], state: str
) -> None:
    assert _main(tmp_path, _workflows(state), GOOD) == 0
    assert "Every workflow is active" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("workflows", "backups", "expected"),
    [
        (_workflows("disabled_inactivity"), GOOD, "a.yml is disabled_inactivity"),
        (_workflows(total=101), GOOD, "longer than one page"),
        (_workflows(), {"workflow_runs": []}, "newest: none found"),
        (
            _workflows(),
            {
                "workflow_runs": [
                    {"created_at": "2026-12-23T02:20:00Z", "conclusion": "failure"},
                    {"created_at": "2026-12-22T02:20:00Z", "conclusion": "success"},
                ]
            },
            "newest: 2026-12-22",
        ),
        ({"message": "Not Found"}, GOOD, "not readable"),
        (_workflows(), [], "not readable"),
    ],
)
def test_each_problem_is_named(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    workflows: object,
    backups: object,
    expected: str,
) -> None:
    assert _main(tmp_path, workflows, backups) == 1
    assert expected in capsys.readouterr().out


def test_an_empty_answer_is_a_problem_with_the_real_clock(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.write_text("", "utf-8")
    assert watch.main(["--workflows", str(empty), "--backups", str(empty)]) == 1
