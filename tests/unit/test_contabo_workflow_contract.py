"""Contract tests for the Contabo PR-comment workflow (issue 749, S4).

The workflow is inert until merged (issue_comment runs from the default
branch), so its acceptance is static: these tests parse the YAML and assert
the trigger, pins, permissions, intake, ordering and secret placement.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import contabo_stack as stack  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "contabo-pr-commands.yml"
WORKFLOW_TEXT = WORKFLOW_PATH.read_text(encoding="utf-8")
WORKFLOW: dict[Any, Any] = yaml.safe_load(WORKFLOW_TEXT)
JOBS: dict[str, dict[str, Any]] = WORKFLOW["jobs"]
PINNED_ACTIONS = {
    "actions/checkout@34e114876b0b11c390a56381ad16ebd13914f8d5",
    "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02",
    "actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065",
}
SECRET_STEPS = {
    ("preview", "Discover and preview with Contabo credentials"),
    ("apply", "Re-preview and save the plan with Contabo credentials"),
    ("apply", "Apply only the saved plan"),
}
CONTABO_SECRETS = {
    "CNTB_OAUTH2_CLIENT_ID": "${{ secrets.CONTABO_CLIENT_ID }}",
    "CNTB_OAUTH2_CLIENT_SECRET": "${{ secrets.CONTABO_CLIENT_SECRET }}",
    "CNTB_OAUTH2_USER": "${{ secrets.CONTABO_API_USER }}",
    "CNTB_OAUTH2_PASS": "${{ secrets.CONTABO_API_PASSWORD }}",
}


def _triggers() -> dict[str, Any]:
    """Return the ``on:`` mapping (PyYAML reads the bare key as True)."""
    return WORKFLOW.get("on", WORKFLOW.get(True))


def _steps(job: str) -> list[dict[str, Any]]:
    """Return the steps of one job."""
    return JOBS[job]["steps"]


def _index(job: str, predicate: Any) -> int:
    """Return the index of the first step of a job matching a predicate."""
    return next(i for i, step in enumerate(_steps(job)) if predicate(step))


def _all_steps() -> list[tuple[str, dict[str, Any]]]:
    """Return every (job name, step) pair."""
    return [(name, step) for name, job in JOBS.items() for step in job["steps"]]


def _uses_secrets(step: dict[str, Any]) -> bool:
    """Return True when a step references any repository secret."""
    return "secrets." in yaml.safe_dump(step)


def test_trigger_is_issue_comment_only() -> None:
    """issue_comment created is the only trigger; no workflow_dispatch exists."""
    assert _triggers() == {"issue_comment": {"types": ["created"]}}
    assert "workflow_dispatch" not in WORKFLOW_TEXT
    assert "pull_request_target" not in WORKFLOW_TEXT


def test_actions_are_pinned_to_the_reviewed_shas() -> None:
    """Every action is one of the three reviewed full-SHA pins."""
    uses = {step["uses"] for _job, step in _all_steps() if "uses" in step}
    assert uses == PINNED_ACTIONS
    assert all("uses" not in job for job in JOBS.values())


def test_concurrency_never_cancels_in_progress() -> None:
    """Every concurrency block keeps cancel-in-progress false; apply is serial."""
    blocks = [WORKFLOW.get("concurrency")] + [
        job.get("concurrency") for job in JOBS.values()
    ]
    present = [block for block in blocks if block is not None]
    assert present
    for block in present:
        assert block["cancel-in-progress"] is False
    assert JOBS["apply"]["concurrency"] == {
        "group": "contabo-apply",
        "cancel-in-progress": False,
    }


def test_run_scripts_never_interpolate_expressions() -> None:
    """Untrusted input reaches shells only through env:, never ${{ }} in run."""
    for job, step in _all_steps():
        assert "${{" not in step.get("run", ""), (job, step.get("name"))
    authorize = _steps("intake")[_index("intake", lambda s: s.get("id") == "authorize")]
    assert authorize["env"]["COMMENT_BODY"] == "${{ github.event.comment.body }}"


def test_secrets_appear_only_on_named_steps() -> None:
    """Secrets are mapped on the three named steps and nowhere else."""
    assert "secrets." not in yaml.safe_dump(WORKFLOW.get("env", {}))
    for job in JOBS.values():
        assert "secrets." not in yaml.safe_dump(job.get("env", {}))
        assert "secrets." not in yaml.safe_dump(job.get("outputs", {}))
    secret_steps = {
        (job, step.get("name")) for job, step in _all_steps() if _uses_secrets(step)
    }
    assert secret_steps == SECRET_STEPS
    for job, name in SECRET_STEPS:
        step = next(s for s in _steps(job) if s.get("name") == name)
        assert set(step) == {"name", "env", "run"}
        for key, value in CONTABO_SECRETS.items():
            assert step["env"][key] == value


def test_permissions_are_least_privilege() -> None:
    """The workflow grants nothing; jobs grant read or comment scopes only."""
    assert WORKFLOW["permissions"] == {}
    allowed = {"contents": "read", "pull-requests": "read"}
    assert JOBS["intake"]["permissions"] == allowed
    assert JOBS["preview"]["permissions"] == {"contents": "read"}
    assert JOBS["apply"]["permissions"] == {**allowed, "actions": "read"}
    for name in ("reject", "report", "apply-report"):
        assert "contents" not in JOBS[name]["permissions"]
        assert not any(_uses_secrets(step) for step in _steps(name))
        assert not any("uses" in step for step in _steps(name))


def test_project_directory_comes_from_one_env_var() -> None:
    """PROJECT_DIR is the only spelling of the Pulumi project directory."""
    assert WORKFLOW["env"]["PROJECT_DIR"] == stack.PROJECT_DIR
    standalone = rf"(?<![\w/.-]){re.escape(stack.PROJECT_DIR)}(?![\w.-])"
    assert len(re.findall(standalone, WORKFLOW_TEXT)) == 1
    assert WORKFLOW["env"]["RECORD_PATH"] == stack.RECORD_PATH
    assert WORKFLOW_TEXT.count(stack.RECORD_PATH) == 1


def test_intake_rejects_forks_closed_prs_and_re_runs() -> None:
    """Intake runs only for open PR comments by the commenter and authorizes."""
    condition = JOBS["intake"]["if"]
    assert "github.event.issue.pull_request != null" in condition
    assert "github.event.issue.state == 'open'" in condition
    assert "github.triggering_actor == github.actor" in condition
    run = _steps("intake")[_index("intake", lambda s: s.get("id") == "authorize")][
        "run"
    ]
    assert "trusted/scripts/contabo_stack.py authorize" in run
    assert '--repository "${GITHUB_REPOSITORY}"' in run
    assert "/collaborators/${COMMENT_ACTOR}/permission" in run
    assert "/pulls/${PR_NUMBER}" in run
    for name in ("preview", "apply"):
        assert "github.triggering_actor == github.actor" in JOBS[name]["if"]
    assert "needs.intake.outputs.authorized == 'true'" in JOBS["preview"]["if"]


def test_double_checkout_keeps_guards_on_the_trusted_tree() -> None:
    """Trusted github.sha supplies every guard; the PR head is only the program."""
    for job in ("preview", "apply"):
        checkouts = [s for s in _steps(job) if "checkout" in s.get("uses", "")]
        assert [c["with"]["path"] for c in checkouts] == ["trusted", "head"]
        assert checkouts[0]["with"]["ref"] == "${{ github.sha }}"
        assert checkouts[1]["with"]["ref"] == "${{ needs.intake.outputs.head_sha }}"
        assert all(c["with"]["persist-credentials"] is False for c in checkouts)
    for _job, step in _all_steps():
        if step.get("uses", "").startswith("actions/checkout@"):
            assert step["with"]["persist-credentials"] is False
    calls = re.findall(r"(\S*)scripts/contabo_\w+\.py", WORKFLOW_TEXT)
    assert calls
    assert set(calls) == {"trusted/"}
    assert "PYTHONPATH=trusted/scripts" in WORKFLOW_TEXT


def test_apply_is_gated_by_environment_and_protection_check() -> None:
    """apply needs preview, runs in the environment, checks protection first."""
    apply = JOBS["apply"]
    assert apply["needs"] == ["intake", "preview"]
    assert apply["environment"] == "${{ needs.intake.outputs.environment }}"
    assert "needs.intake.outputs.action == 'up'" in apply["if"]
    assert "needs.preview.result == 'success'" in apply["if"]
    protection = _index(
        "apply",
        lambda s: s.get("name") == "Verify environment protection without secrets",
    )
    first_secret = _index("apply", _uses_secrets)
    assert protection == 0
    assert protection < first_secret
    run = _steps("apply")[protection]["run"]
    assert "repos/${GITHUB_REPOSITORY}/environments/${TARGET_ENVIRONMENT}" in run
    assert '== ["Kravalg"]' in run
    assert "prevent_self_review" in run
    assert ".can_admins_bypass == false" in run
    assert "exit 1" in run


def test_guard_runs_before_up_and_up_uses_the_saved_plan() -> None:
    """The guard and digest check precede the only up, which replays the plan."""
    guard_index = _index(
        "apply", lambda s: "contabo_preapply_guard.py" in s.get("run", "")
    )
    up_index = _index(
        "apply",
        lambda s: (
            re.search(r"\bup\b", s.get("run", "")) and ("--plan" in s.get("run", ""))
        ),
    )
    assert guard_index < up_index
    guard_run = _steps("apply")[guard_index]["run"]
    for command in (" pin ", " nodes", " firewall ", " preview ", " unset "):
        assert command in guard_run
    assert "--operation up" in guard_run
    assert '"${digest}" != "${PREVIEW_DIGEST}"' in guard_run
    up_run = _steps("apply")[up_index]["run"]
    assert '--plan "${RUNNER_TEMP}/contabo/plan.json"' in up_run
    for forbidden in ("--target-dependents", "destroy", "--skip-preview", "--target"):
        assert forbidden not in WORKFLOW_TEXT
    up_lines = [
        line
        for line in WORKFLOW_TEXT.splitlines()
        if re.search(r"--non-interactive up\b", line)
    ]
    assert len(up_lines) == 1
    preview_run = _steps("apply")[up_index - 2]["run"]
    assert "--save-plan" in preview_run


def test_up_fails_closed_without_a_durable_backend() -> None:
    """An unset vars.PULUMI_BACKEND_URL stops up before any credential."""
    for job in ("preview", "apply"):
        assert JOBS[job]["env"]["BACKEND_URL"] == "${{ vars.PULUMI_BACKEND_URL }}"
        index = _index(
            job, lambda s: s.get("name") == "Refuse up without a durable backend"
        )
        assert index < _index(job, _uses_secrets)
        run = _steps(job)[index]["run"]
        assert '-z "${BACKEND_URL}"' in run
        assert "exit 1" in run
    assert (
        '[ "${ACTION}" = "up" ]'
        in _steps("preview")[
            _index(
                "preview",
                lambda s: s.get("name") == "Refuse up without a durable backend",
            )
        ]["run"]
    )


def test_apply_refuses_a_stale_head_and_uploads_only_the_summary() -> None:
    """The head SHA is rechecked; only the redacted summary is uploaded."""
    stale = _index("apply", lambda s: s.get("name") == "Refuse a stale PR head")
    assert stale < _index("apply", _uses_secrets)
    assert '"open false ${HEAD_SHA}"' in _steps("apply")[stale]["run"]
    uploads = [
        step for _job, step in _all_steps() if "upload-artifact" in step.get("uses", "")
    ]
    assert len(uploads) == 1
    assert uploads[0]["with"]["path"].endswith("/contabo/summary/summary.md")


@pytest.mark.parametrize("job", sorted(JOBS))
def test_every_job_has_a_timeout_and_no_inherited_secrets(job: str) -> None:
    """Each job sets a timeout and never inherits all secrets."""
    assert isinstance(JOBS[job]["timeout-minutes"], int)
    assert JOBS[job].get("secrets") is None
