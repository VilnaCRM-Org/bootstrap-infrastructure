"""Contract tests for the scheduled R2 backup inventory workflow (issue 752).

Static YAML assertions only: the schedule, the dispatch guard, that the read
token reaches one step, that an alert fails the job and that nothing is
uploaded as an artifact.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "r2-backup-inventory.yml"
WORKFLOW_TEXT = WORKFLOW_PATH.read_text(encoding="utf-8")
WORKFLOW: dict[Any, Any] = yaml.safe_load(WORKFLOW_TEXT)
JOBS: dict[str, dict[str, Any]] = WORKFLOW["jobs"]
PINNED_ACTIONS = {
    "actions/checkout@34e114876b0b11c390a56381ad16ebd13914f8d5",
    "actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065",
}
FETCH_NAME = "Fetch the bucket listings (read-only token)"


def _triggers() -> dict[str, Any]:
    """Return the ``on:`` mapping (PyYAML reads the bare key as True)."""
    return WORKFLOW.get("on", WORKFLOW.get(True))


def _steps() -> list[dict[str, Any]]:
    """Return the steps of the one real job."""
    return JOBS["inventory"]["steps"]


def test_runs_daily_and_behind_the_dispatch_guard() -> None:
    """A daily schedule plus a guarded workflow_dispatch, nothing else."""
    triggers = _triggers()
    assert set(triggers) == {"schedule", "workflow_dispatch"}
    assert triggers["schedule"] == [{"cron": "41 5 * * *"}]
    guard = JOBS["dispatch-guard"]
    assert guard["uses"] == "./.github/workflows/dispatch-guard.yml"
    assert guard["with"]["allowlist"] == "Kravalg,dmytrocraft"
    assert guard.get("needs") is None
    assert JOBS["inventory"]["needs"] == "dispatch-guard"
    assert (
        "github.event_name != 'workflow_dispatch' || "
        "github.triggering_actor == github.actor" in JOBS["inventory"]["if"]
    )
    assert "dispatch-{0}" in WORKFLOW["concurrency"]["group"]


def test_permissions_are_empty_at_top_and_read_only_in_the_job() -> None:
    """The workflow token can only read contents."""
    assert WORKFLOW["permissions"] == {}
    assert JOBS["inventory"]["permissions"] == {"contents": "read"}


def test_actions_are_pinned_to_the_reviewed_shas() -> None:
    """Every action is a reviewed full-SHA pin."""
    uses = {step["uses"] for step in _steps() if "uses" in step}
    assert uses == PINNED_ACTIONS
    checkout = next(s for s in _steps() if "checkout" in s.get("uses", ""))
    assert checkout["with"] == {"persist-credentials": False}


def test_runs_for_both_stacks_without_failing_fast() -> None:
    """Both layouts are checked even if one fails."""
    strategy = JOBS["inventory"]["strategy"]
    assert strategy["fail-fast"] is False
    assert strategy["matrix"]["stack"] == ["main", "rehearsal"]


def test_read_token_reaches_only_the_fetch_step() -> None:
    """The read token is on one step and nowhere else."""
    fetch = next(s for s in _steps() if s.get("name") == FETCH_NAME)
    assert fetch["env"] == {
        "CLOUDFLARE_API_TOKEN": "${{ secrets.CLOUDFLARE_R2_READ_TOKEN }}"
    }
    assert "r2_backup_inventory.py fetch" in fetch["run"]
    assert WORKFLOW_TEXT.count("secrets.") == 1
    assert WORKFLOW_TEXT.count("CLOUDFLARE_R2_READ_TOKEN") == 1
    for other in _steps():
        if other is not fetch:
            assert "secrets." not in yaml.safe_dump(other)
    assert "CLOUDFLARE_R2_ADMIN_TOKEN" not in WORKFLOW_TEXT


def test_fails_closed_without_the_r2_account_id_before_the_token() -> None:
    """An unset vars.R2_ACCOUNT_ID stops the job before the token is used."""
    steps = _steps()
    index = next(
        i for i, s in enumerate(steps) if s.get("name", "").startswith("Refuse")
    )
    assert index < next(i for i, s in enumerate(steps) if s.get("name") == FETCH_NAME)
    assert '-z "${R2_ACCOUNT_ID}"' in steps[index]["run"]
    assert "exit 1" in steps[index]["run"]


def test_an_alert_fails_the_job_and_the_summary_is_appended() -> None:
    """evaluate runs with --fail-on-alert; its exit code ends the step."""
    evaluate = next(
        s for s in _steps() if "r2_backup_inventory.py evaluate" in s.get("run", "")
    )
    run = evaluate["run"]
    assert "--fail-on-alert" in run
    assert "--markdown" in run
    assert '>> "${GITHUB_STEP_SUMMARY}"' in run
    assert run.index("GITHUB_STEP_SUMMARY") < run.index('exit "${status}"')
    assert run.rstrip().endswith('exit "${status}"')
    assert "secrets." not in yaml.safe_dump(evaluate)


def test_no_artifact_is_uploaded() -> None:
    """The workflow reads metadata and keeps nothing."""
    assert "upload-artifact" not in WORKFLOW_TEXT
