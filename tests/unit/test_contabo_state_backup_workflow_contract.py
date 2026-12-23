"""Contract tests for the Contabo state-backup workflow (issue 749, FR-16).

Static YAML assertions only: the schedule, the dispatch guard, the absence
of any Contabo credential, and that only the GPG-encrypted export is ever
uploaded.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "contabo-state-backup.yml"
WORKFLOW_TEXT = WORKFLOW_PATH.read_text(encoding="utf-8")
WORKFLOW: dict[Any, Any] = yaml.safe_load(WORKFLOW_TEXT)
JOBS: dict[str, dict[str, Any]] = WORKFLOW["jobs"]
PINNED_ACTIONS = {
    "actions/checkout@34e114876b0b11c390a56381ad16ebd13914f8d5",
    "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02",
    "actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065",
}


def _triggers() -> dict[str, Any]:
    """Return the ``on:`` mapping (PyYAML reads the bare key as True)."""
    return WORKFLOW.get("on", WORKFLOW.get(True))


def _steps() -> list[dict[str, Any]]:
    """Return the steps of the one real job."""
    return JOBS["backup"]["steps"]


def test_runs_daily_and_behind_the_dispatch_guard() -> None:
    """A daily schedule plus a guarded workflow_dispatch, nothing else."""
    triggers = _triggers()
    assert set(triggers) == {"schedule", "workflow_dispatch"}
    assert triggers["schedule"] == [{"cron": "17 2 * * *"}]
    guard = JOBS["dispatch-guard"]
    assert guard["uses"] == "./.github/workflows/dispatch-guard.yml"
    assert guard["with"]["allowlist"] == "Kravalg,dmytrocraft"
    assert guard.get("needs") is None
    assert JOBS["backup"]["needs"] == "dispatch-guard"
    assert (
        "github.event_name != 'workflow_dispatch' || "
        "github.triggering_actor == github.actor" in JOBS["backup"]["if"]
    )


def test_actions_are_pinned_to_the_reviewed_shas() -> None:
    """Every action is one of the three reviewed full-SHA pins."""
    uses = {step["uses"] for step in _steps() if "uses" in step}
    assert uses == PINNED_ACTIONS


def test_holds_no_contabo_credential() -> None:
    """FR-16: this workflow never references a Contabo secret."""
    for forbidden in (
        "CONTABO_CLIENT_ID",
        "CONTABO_CLIENT_SECRET",
        "CONTABO_API_USER",
        "CONTABO_API_PASSWORD",
        "CNTB_OAUTH2",
    ):
        assert forbidden not in WORKFLOW_TEXT


def test_r2_and_passphrase_secrets_are_scoped_to_one_step() -> None:
    """R2 credentials and the passphrase appear on exactly one named step."""
    step = next(
        s
        for s in _steps()
        if s.get("name")
        == "Log in, export and encrypt the stack (no Contabo credential)"
    )
    assert step["env"] == {
        "AWS_ACCESS_KEY_ID": "${{ secrets.R2_ACCESS_KEY_ID }}",
        "AWS_SECRET_ACCESS_KEY": "${{ secrets.R2_SECRET_ACCESS_KEY }}",
        "PULUMI_CONFIG_PASSPHRASE": "${{ secrets.PULUMI_CONFIG_PASSPHRASE }}",
    }
    for other in _steps():
        if other is not step:
            assert "secrets." not in yaml.safe_dump(other)


def test_passphrase_is_never_passed_on_a_command_line() -> None:
    """The passphrase reaches gpg only through a file descriptor."""
    step = next(
        s
        for s in _steps()
        if s.get("name")
        == "Log in, export and encrypt the stack (no Contabo credential)"
    )
    run = step["run"]
    assert "--passphrase-fd 3" in run
    assert "3<<<" in run
    assert "--passphrase " not in run
    assert "PULUMI_CONFIG_PASSPHRASE}" not in run.split("3<<<")[0]


def test_only_the_encrypted_export_is_ever_uploaded() -> None:
    """The plaintext export is shredded; only the .gpg file is an artifact."""
    export_step = next(s for s in _steps() if "gpg" in s.get("run", ""))
    assert "shred -u" in export_step["run"]
    upload = next(s for s in _steps() if "upload-artifact" in s.get("uses", ""))
    assert upload["with"]["path"].endswith(".json.gpg")
    assert upload["with"]["retention-days"] == 90
    assert ".json" not in upload["with"]["path"].replace(".json.gpg", "")


def test_fails_closed_without_the_durable_backend() -> None:
    """An unset vars.R2_ACCOUNT_ID stops the backup before any credential."""
    index = next(
        i
        for i, s in enumerate(_steps())
        if s.get("name") == "Refuse the backup without the durable R2 backend"
    )
    secret_index = next(
        i for i, s in enumerate(_steps()) if "secrets." in yaml.safe_dump(s)
    )
    assert index < secret_index
    assert '-z "${R2_ACCOUNT_ID}"' in _steps()[index]["run"]


def test_every_export_is_restored_before_it_is_uploaded() -> None:
    """S39.6: the encrypted file itself is decrypted and imported again."""
    run = next(s for s in _steps() if "gpg" in s.get("run", ""))["run"]
    proof = run.split("# Restore proof", 1)[1]
    for command in (
        "gpg --batch --yes --decrypt --passphrase-fd 3",
        "PULUMI_BACKEND_URL=file://${drill}/backend",
        'init "${STACK}" --secrets-provider passphrase',
        'import --stack "${STACK}"',
        '[ "${restored}" != "${exported}" ]',
        'shred -u "${drill}/${STACK}.json" "${drill}/restored.json"',
    ):
        assert command in proof
    assert "--show-secrets" not in run
    names = [s.get("uses", s.get("name", "")) for s in _steps()]
    assert "upload-artifact" in names[-1]


def test_alert_job_reports_failures_and_missed_runs_without_a_secret() -> None:
    """S39.6: a failed or stale backup opens an issue; a good run closes it."""
    job = JOBS["alert"]
    assert job["needs"] == ["dispatch-guard", "backup"]
    assert job["if"].startswith("always()")
    assert job["permissions"] == {
        "actions": "read",
        "contents": "read",
        "issues": "write",
    }
    assert "secrets." not in yaml.safe_dump(job)
    assert {s["uses"] for s in job["steps"] if "uses" in s} <= PINNED_ACTIONS
    run = job["steps"][-1]["run"]
    assert "contabo_drift.py gap" in run
    assert "contabo-state-backup.yml/runs?event=schedule" in run
    assert run.index("stale=true") < run.index("stale=false")
    for command in ("gh issue create", "gh issue comment", "gh issue close"):
        assert command in run
    assert float(WORKFLOW["env"]["MAX_GAP_HOURS"]) == 30


def test_runs_for_both_stacks_via_a_matrix() -> None:
    """Both the test and prod stacks are backed up."""
    assert JOBS["backup"]["strategy"]["matrix"]["stack"] == ["test", "prod"]
    assert JOBS["backup"]["permissions"] == {"contents": "read"}
