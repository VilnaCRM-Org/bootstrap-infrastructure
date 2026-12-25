"""Contract tests for the Contabo state-backup workflow (issue 749, FR-16).

Static YAML assertions only: the schedule, the dispatch guard, the absence
of any Contabo credential, and that only the GPG-encrypted export is ever
uploaded.
"""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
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
        'after="$(fingerprint "${drill}/restored.json")"',
        '[ "${after}" = "${before}" ] || content=differs',
        'shred -u "${drill}/${STACK}.json" "${drill}/restored.json"',
    ):
        assert command in proof
    assert "--show-secrets" not in run
    names = [s.get("uses", s.get("name", "")) for s in _steps()]
    assert "upload-artifact" in names[-2]


def test_an_unencrypted_secret_fails_the_job_after_the_upload() -> None:
    """S1.4: the scan sees the plain export; a finding never stops the backup."""
    export = next(s for s in _steps() if "gpg" in s.get("run", ""))
    run = export["run"]
    scan = run.index("contabo_state_scan.py")
    assert run.index("stack export") < scan < run.index("shred -u")
    assert "|| plaintext=found" in run
    last = _steps()[-1]
    assert last["env"] == {
        "PLAINTEXT": "${{ steps.export.outputs.plaintext }}",
        "CONTENT": "${{ steps.export.outputs.content }}",
    }
    assert export["id"] == "export"
    for plaintext, content, status in (
        ("clean", "same", 0),
        ("found", "same", 1),
        ("", "same", 1),
        ("clean", "differs", 1),
        ("clean", "", 1),
        ("found", "differs", 1),
    ):
        environment = {
            "PLAINTEXT": plaintext,
            "CONTENT": content,
            "PATH": "/usr/bin:/bin",
        }
        result = subprocess.run(
            ["bash", "-c", last["run"]],
            env=environment,
            check=False,
            capture_output=True,
            text=True,
        )
        assert result.returncode == status
        problems = (plaintext != "clean") + (content != "same")
        assert result.stdout.count("::error::") == problems


def test_alert_job_reports_failures_and_missed_runs_without_a_secret() -> None:
    """S39.6: a failed or stale backup opens an issue; a good run closes it."""
    job = JOBS["alert"]
    assert job["needs"] == ["dispatch-guard", "backup", "copy"]
    assert job["if"].startswith("always()")
    assert job["permissions"] == {
        "actions": "read",
        "issues": "write",
    }
    # One group for scheduled and manual runs: two alerts never race on the issue.
    assert job["concurrency"] == {
        "group": "contabo-state-backup-alert",
        "cancel-in-progress": False,
    }
    assert "secrets." not in yaml.safe_dump(job)
    ((run,),) = [[s["run"] for s in job["steps"]]]
    assert "contabo-state-backup.yml/runs?event=schedule" in run
    assert run.index("stale=true") < run.index("stale=false")
    for command in ("gh issue create", "gh issue comment", "gh issue close"):
        assert command in run
    assert float(WORKFLOW["env"]["MAX_GAP_HOURS"]) == 30


FAKE_GH = """#!/bin/bash
echo "$1 $2" >> "${CALLS}"
case "$1 $2" in
  api*) cat "${RUNS}" ;;
  "issue list") echo "${OPEN_ISSUES}" ;;
esac
"""


def _alert(
    tmp_path: Path,
    result: str,
    runs: str,
    issues: str,
    copied: str = "skipped",
    enabled: str = "",
    ref: str = "refs/heads/main",
) -> set[str]:
    """Run the alert script with a fake gh and return its issue commands."""
    tool = tmp_path / "gh"
    tool.write_text(FAKE_GH, "utf-8")
    tool.chmod(0o755)
    (tmp_path / "runs.json").write_text(runs, "utf-8")
    calls = tmp_path / "calls"
    calls.write_text("", "utf-8")
    environment = {
        "PATH": f"{tmp_path}:/usr/local/bin:/usr/bin:/bin",
        "CALLS": str(calls),
        "RUNS": str(tmp_path / "runs.json"),
        "OPEN_ISSUES": issues,
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_REPOSITORY": "o/r",
        "GITHUB_SERVER_URL": "https://example.test",
        "GITHUB_RUN_ID": "9",
        "MAX_GAP_HOURS": "30",
        "BACKUP_RESULT": result,
        "COPY_RESULT": copied,
        "COPY_ENABLED": enabled,
        "GITHUB_REF": ref,
    }
    script = JOBS["alert"]["steps"][-1]["run"]
    subprocess.run(["bash", "-c", script], env=environment, check=True)
    lines = calls.read_text("utf-8").splitlines()
    return {x for x in lines if x.startswith("issue") and x != "issue list"}


def _runs(hours: float, conclusion: str) -> str:
    """Return a run list with this run and one earlier scheduled run."""
    now = datetime.now(UTC)
    form = "%Y-%m-%dT%H:%M:%SZ"
    earlier = (now - timedelta(hours=hours)).strftime(form)
    own = {"id": 9, "created_at": now.strftime(form), "conclusion": None}
    run = {"id": 8, "created_at": earlier, "conclusion": conclusion}
    return json.dumps({"workflow_runs": [own, run]})


OPEN = '[{"number": 5, "title": "Contabo state backup failed or is stale"}]'


@pytest.mark.parametrize(
    ("result", "runs", "issues", "expected"),
    [
        ("success", _runs(24, "success"), "[]", set()),
        ("success", _runs(24, "failure"), OPEN, {"issue close"}),
        ("success", '{"workflow_runs": []}', "[]", set()),
        ("failure", _runs(24, "success"), "[]", {"issue create"}),
        ("failure", _runs(24, "success"), OPEN, {"issue comment"}),
        ("success", _runs(49, "success"), "[]", {"issue create"}),
        ("success", _runs(24, "cancelled"), "[]", {"issue create"}),
        ("success", "not json", "[]", {"issue create"}),
    ],
)
def test_alert_script(
    tmp_path: Path, result: str, runs: str, issues: str, expected: set[str]
) -> None:
    """The script itself runs: failed, stale and unreadable cases raise the issue."""
    assert _alert(tmp_path, result, runs, issues) == expected


def test_runs_for_both_stacks_via_a_matrix() -> None:
    """Both the test and prod stacks are backed up."""
    assert JOBS["backup"]["strategy"]["matrix"]["stack"] == ["test", "prod"]
    assert JOBS["backup"]["permissions"] == {"contents": "read"}


@pytest.mark.parametrize(
    ("copied", "expected"),
    [
        ("success", set()),
        ("failure", {"issue create"}),
        ("", {"issue create"}),
        ("skipped", {"issue create"}),
    ],
)
def test_a_failed_copy_raises_the_issue(
    tmp_path: Path, copied: str, expected: set[str]
) -> None:
    """S1.14: a copy that is old, damaged or not written is an alert."""
    assert (
        _alert(tmp_path, "success", _runs(24, "success"), "[]", copied, "true")
        == expected
    )


def test_a_good_run_on_a_branch_leaves_the_issue_alone(tmp_path: Path) -> None:
    """It made no copy, so it can neither open nor close the alert."""
    issue = '[{"number": 5, "title": "Contabo state backup failed or is stale"}]'
    for issues in ("[]", issue):
        runs = _runs(24, "success")
        branch = (tmp_path, "success", runs, issues, "skipped", "true", "refs/heads/x")
        assert _alert(*branch) == set()


def test_the_copy_for_the_custodians_is_off_and_runs_only_on_main() -> None:
    """S39.6: a switch, one environment, and its secrets in one step only."""
    job = JOBS["copy"]
    assert "vars.STATE_COPY_ENABLED == 'true'" in job["if"]
    assert "github.ref == 'refs/heads/main'" in job["if"]
    assert job["environment"] == "state-copy"
    assert job["permissions"] == {"contents": "read"}
    *others, last = job["steps"]
    assert all("secrets." not in yaml.safe_dump(step) for step in others)
    assert last["run"].index("state-put") < last["run"].index("state-check")
    for step in others:
        assert "uses" not in step or "@" in step["uses"]
