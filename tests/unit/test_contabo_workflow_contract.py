"""Contract tests for the Contabo workflows (issue 749, fix-brief-4).

The intake workflow (`contabo-pr-commands.yml`, `issue_comment`) and the
dispatched Pulumi workflow (`contabo-pulumi.yml`, `workflow_dispatch` only)
are both inert until merged, so their acceptance is static: these tests
parse the YAML and assert the trigger, pins, permissions, the intake/
dispatch split (no PR-head checkout or secret ever reaches intake), the
dispatch-guard/verify gate, the single pinned checkout, the credentialed/
credential-free job split (H3) and the backend-URL consistency check (G1).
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
import workflow_dispatch_inventory as inventory  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
INTAKE_PATH = ROOT / ".github" / "workflows" / "contabo-pr-commands.yml"
PULUMI_PATH = ROOT / ".github" / "workflows" / "contabo-pulumi.yml"
INTAKE_TEXT = INTAKE_PATH.read_text(encoding="utf-8")
PULUMI_TEXT = PULUMI_PATH.read_text(encoding="utf-8")
INTAKE: dict[Any, Any] = yaml.safe_load(INTAKE_TEXT)
PULUMI: dict[Any, Any] = yaml.safe_load(PULUMI_TEXT)
INTAKE_JOBS: dict[str, dict[str, Any]] = INTAKE["jobs"]
PULUMI_JOBS: dict[str, dict[str, Any]] = PULUMI["jobs"]
PINNED_ACTIONS = {
    "actions/checkout@34e114876b0b11c390a56381ad16ebd13914f8d5",
    "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02",
    "actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065",
}
CREDENTIALED_JOBS = {"preview-run", "apply-plan", "apply-run"}
CREDENTIAL_FREE_JOBS = {"preview-check", "apply-guard"}
SECRET_STEPS = {
    (
        "preview-run",
        "Log in to the backend, discover, preview and check with credentials",
    ),
    ("apply-plan", "Log in, re-preview, check and save the plan with credentials"),
    ("apply-run", "Apply only the re-verified saved plan"),
}
CONTABO_SECRETS = {
    "CNTB_OAUTH2_CLIENT_ID": "${{ secrets.CONTABO_CLIENT_ID }}",
    "CNTB_OAUTH2_CLIENT_SECRET": "${{ secrets.CONTABO_CLIENT_SECRET }}",
    "CNTB_OAUTH2_USER": "${{ secrets.CONTABO_API_USER }}",
    "CNTB_OAUTH2_PASS": "${{ secrets.CONTABO_API_PASSWORD }}",
}
R2_SECRETS = {
    "AWS_ACCESS_KEY_ID": "${{ secrets.R2_ACCESS_KEY_ID }}",
    "AWS_SECRET_ACCESS_KEY": "${{ secrets.R2_SECRET_ACCESS_KEY }}",
    "PULUMI_CONFIG_PASSPHRASE": "${{ secrets.PULUMI_CONFIG_PASSPHRASE }}",
}
CLOUDFLARE_TOKEN_BY_JOB = {
    "preview-run": "${{ secrets.CLOUDFLARE_R2_READ_TOKEN }}",
    "apply-plan": "${{ secrets.CLOUDFLARE_R2_READ_TOKEN }}",
    "apply-run": "${{ secrets.CLOUDFLARE_R2_ADMIN_TOKEN }}",
}


def _triggers(workflow: dict[Any, Any]) -> dict[str, Any]:
    """Return the ``on:`` mapping (PyYAML reads the bare key as True)."""
    return workflow.get("on", workflow.get(True))


def _steps(jobs: dict[str, dict[str, Any]], job: str) -> list[dict[str, Any]]:
    """Return the steps of one job."""
    return jobs[job]["steps"]


def _index(jobs: dict[str, dict[str, Any]], job: str, predicate: Any) -> int:
    """Return the index of the first step of a job matching a predicate."""
    return next(i for i, step in enumerate(_steps(jobs, job)) if predicate(step))


def _all_steps(jobs: dict[str, dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """Return every (job name, step) pair; reusable-workflow-call jobs have none."""
    return [(name, step) for name, job in jobs.items() for step in job.get("steps", [])]


def _uses_secrets(step: dict[str, Any]) -> bool:
    """Return True when a step references any repository secret."""
    return "secrets." in yaml.safe_dump(step)


# ------------------------------------------------------------------- intake


def test_intake_trigger_is_issue_comment_only() -> None:
    """issue_comment created is the only trigger; no dispatch, no PR-target."""
    assert _triggers(INTAKE) == {"issue_comment": {"types": ["created"]}}


def test_intake_holds_no_secret_and_no_pulumi_cli() -> None:
    """fix-brief-4: intake never reads a secret and never installs Pulumi."""
    assert "secrets." not in yaml.safe_dump(INTAKE_JOBS)
    for _job, step in _all_steps(INTAKE_JOBS):
        run = step.get("run", "")
        assert "pulumi -C" not in run
        assert "pulumi login" not in run
        assert "pulumi --non-interactive" not in run
        text = yaml.safe_dump(step)
        assert "CNTB_OAUTH2" not in text
        assert "PULUMI_CONFIG_PASSPHRASE" not in text


def test_intake_checks_out_only_the_default_branch() -> None:
    """fix-brief-4 (the CodeQL fix): intake never checks out a PR head."""
    checkouts = [
        step
        for _job, step in _all_steps(INTAKE_JOBS)
        if "checkout" in step.get("uses", "")
    ]
    assert len(checkouts) == 1
    assert checkouts[0]["with"]["ref"] == "${{ github.sha }}"
    assert checkouts[0]["with"]["persist-credentials"] is False
    assert "needs.intake.outputs.head_sha" not in INTAKE_TEXT
    assert "scripts/contabo_preapply_guard.py" not in INTAKE_TEXT


def test_intake_actions_are_pinned() -> None:
    """Every action intake uses is one of the reviewed full-SHA pins."""
    uses = {step["uses"] for _job, step in _all_steps(INTAKE_JOBS) if "uses" in step}
    assert uses <= PINNED_ACTIONS
    assert uses


def test_intake_run_scripts_never_interpolate_expressions() -> None:
    """Untrusted input reaches shells only through env:, never ${{ }} in run."""
    for job, step in _all_steps(INTAKE_JOBS):
        assert "${{" not in step.get("run", ""), (job, step.get("name"))
    authorize = _steps(INTAKE_JOBS, "intake")[
        _index(INTAKE_JOBS, "intake", lambda s: s.get("id") == "authorize")
    ]
    assert authorize["env"]["COMMENT_BODY"] == "${{ github.event.comment.body }}"


def test_intake_rejects_forks_closed_prs_and_re_runs() -> None:
    """Intake runs only for open PR comments by the commenter and authorizes.

    The job ``if`` uses a cheap ``contains(...)`` prefilter (not
    ``startsWith``), so a command preceded by blank lines or leading
    whitespace still reaches ``authorize``, which makes the exact decision.
    """
    condition = INTAKE_JOBS["intake"]["if"]
    assert "github.event.issue.pull_request != null" in condition
    assert "github.event.issue.state == 'open'" in condition
    assert "github.triggering_actor == github.actor" in condition
    assert "contains(github.event.comment.body, '/pulumi')" in condition
    assert "startsWith(github.event.comment.body" not in condition
    authorize_step = _steps(INTAKE_JOBS, "intake")[
        _index(INTAKE_JOBS, "intake", lambda s: s.get("id") == "authorize")
    ]
    assert authorize_step["env"]["COMMENT_ACTOR"] == (
        "${{ github.event.comment.user.login }}"
    )
    run = authorize_step["run"]
    assert "scripts/contabo_stack.py authorize" in run
    assert '--repository "${GITHUB_REPOSITORY}"' in run
    assert "/collaborators/${COMMENT_ACTOR}/permission" in run
    assert "/pulls/${PR_NUMBER}" in run
    assert (
        'gh api "repos/${GITHUB_REPOSITORY}/pulls/${PR_NUMBER}" > "${pull_json}"' in run
    )
    assert "export ACTOR_PERMISSION" in run
    assert '--pull-request "${pull_json}"' in run


def test_intake_permissions_are_least_privilege() -> None:
    """The workflow grants nothing; jobs grant only what dispatch/comment need."""
    assert INTAKE["permissions"] == {}
    assert INTAKE_JOBS["intake"]["permissions"] == {
        "contents": "read",
        "actions": "write",
        "issues": "write",
        "pull-requests": "write",
    }
    assert INTAKE_JOBS["reject"]["permissions"] == {
        "issues": "write",
        "pull-requests": "write",
    }
    for job in INTAKE_JOBS.values():
        assert (
            "contents" not in job["permissions"]
            or job["permissions"]["contents"] == "read"
        )


def test_intake_dispatches_the_pulumi_workflow_on_the_validated_branch() -> None:
    """The dispatch step passes the regex-validated head ref only via env."""
    steps = _steps(INTAKE_JOBS, "intake")
    dispatch = next(
        s for s in steps if s.get("name", "").startswith("Dispatch the Pulumi")
    )
    assert dispatch["if"] == "steps.authorize.outputs.authorized == 'true'"
    assert dispatch["env"]["HEAD_REF"] == "${{ steps.authorize.outputs.head_ref }}"
    assert dispatch["env"]["HEAD_SHA"] == "${{ steps.authorize.outputs.head_sha }}"
    run = dispatch["run"]
    assert "HEAD_REF" in run
    assert re.search(r"\[\[\s*\"\$\{HEAD_REF\}\"\s*=~", run)
    assert "gh workflow run contabo-pulumi.yml" in run
    assert '--ref "refs/heads/${HEAD_REF}"' in run
    assert '-f command="${ACTION}"' in run
    assert '-f stack="${TARGET_ENVIRONMENT}"' in run
    assert '-f sha="${HEAD_SHA}"' in run
    assert '-f pr="${PR_NUMBER}"' in run
    assert "gh pr comment" in run


def test_intake_has_no_destructive_or_pulumi_state_reference() -> None:
    """Intake cannot itself touch the backend, the record, or order anything."""
    for forbidden in ("PROJECT_DIR", "RECORD_PATH", "R2_ACCOUNT_ID", "preview-run"):
        assert forbidden not in INTAKE_TEXT


def test_reject_job_unchanged() -> None:
    """A rejected command still fails the job after commenting the reason."""
    assert (
        "needs.intake.outputs.skip == 'false'" in INTAKE_JOBS["reject"]["if"]
        and "needs.intake.outputs.authorized != 'true'" in INTAKE_JOBS["reject"]["if"]
    )
    run = _steps(INTAKE_JOBS, "reject")[0]["run"]
    assert "exit 1" in run
    assert "${REASON}" in run


# ------------------------------------------------------------------- pulumi


def test_pulumi_trigger_is_workflow_dispatch_only() -> None:
    """workflow_dispatch with the four declared inputs is the only trigger."""
    triggers = _triggers(PULUMI)
    assert set(triggers) == {"workflow_dispatch"}
    inputs = triggers["workflow_dispatch"]["inputs"]
    assert inputs["command"]["type"] == "choice"
    assert inputs["command"]["options"] == ["preview", "up"]
    assert inputs["stack"]["type"] == "choice"
    assert inputs["stack"]["options"] == ["test", "prod"]
    assert inputs["sha"]["type"] == "string"
    assert inputs["pr"]["type"] == "string"
    assert all(spec["required"] for spec in inputs.values())
    assert "issue_comment" not in PULUMI_TEXT
    assert "pull_request_target" not in PULUMI_TEXT


def test_pulumi_dispatch_guard_is_first_and_satisfies_the_inventory_lint() -> None:
    """The shared, independently tested dispatch-guard lint reports no problem."""
    assert next(iter(PULUMI_JOBS)) == "dispatch-guard"
    assert PULUMI_JOBS["dispatch-guard"]["uses"] == inventory.GUARD_USES
    assert PULUMI_JOBS["dispatch-guard"]["with"]["allowlist"] == (
        "Kravalg,dmytrocraft,github-actions[bot]"
    )
    assert inventory.guard_problems(PULUMI_JOBS) == []


def test_pulumi_verify_job_checks_sha_pr_state_and_command_stack() -> None:
    """verify runs first (after the guard) with one checkout of its own ref."""
    assert PULUMI_JOBS["verify"]["needs"] == "dispatch-guard"
    checkouts = [
        s for s in _steps(PULUMI_JOBS, "verify") if "checkout" in s.get("uses", "")
    ]
    assert len(checkouts) == 1
    assert checkouts[0]["with"]["ref"] == "${{ github.sha }}"
    verify_step = next(
        s for s in _steps(PULUMI_JOBS, "verify") if s.get("id") == "verify"
    )
    assert verify_step["env"]["EVENT_SHA"] == "${{ github.sha }}"
    assert verify_step["env"]["DISPATCH_SHA"] == "${{ inputs.sha }}"
    assert verify_step["env"]["COMMAND"] == "${{ inputs.command }}"
    assert verify_step["env"]["STACK_INPUT"] == "${{ inputs.stack }}"
    run = verify_step["run"]
    assert "scripts/contabo_stack.py verify-dispatch" in run
    assert "--event-sha" in run
    assert "--dispatch-sha" in run
    assert "--operation" in run
    assert "--environment" in run
    assert "/pulls/${PR_NUMBER}" in run


def test_pulumi_every_job_carries_the_rerun_condition() -> None:
    """Every non-guard job keeps the rerun actor check as a top-level conjunct."""
    rerun = (
        "(github.event_name != 'workflow_dispatch' || "
        "github.triggering_actor == github.actor)"
    )
    for name, job in PULUMI_JOBS.items():
        if name == "dispatch-guard":
            continue
        assert rerun in job["if"], name


def test_pulumi_status_function_jobs_need_the_guard_directly() -> None:
    """report and apply-report use always() and must not run past a failed guard."""
    for name in ("report", "apply-report", "preview-check"):
        job = PULUMI_JOBS[name]
        assert "always()" in job["if"]
        assert "dispatch-guard" in job["needs"]
        assert "needs.dispatch-guard.result == 'success'" in job["if"]


def test_pulumi_actions_are_pinned_to_the_reviewed_shas() -> None:
    """Every action is one of the three reviewed full-SHA pins."""
    uses = {
        step["uses"]
        for _job, step in _all_steps(PULUMI_JOBS)
        if "uses" in step and "dispatch-guard.yml" not in step["uses"]
    }
    assert uses == PINNED_ACTIONS


def test_pulumi_concurrency_never_cancels_in_progress() -> None:
    """Every concurrency block keeps cancel-in-progress false; apply-run is serial."""
    blocks = [PULUMI.get("concurrency")] + [
        job.get("concurrency") for job in PULUMI_JOBS.values()
    ]
    present = [block for block in blocks if block is not None]
    assert present
    for block in present:
        assert block["cancel-in-progress"] is False
    assert PULUMI_JOBS["apply-run"]["concurrency"] == {
        "group": "contabo-apply",
        "cancel-in-progress": False,
    }


def test_pulumi_run_scripts_never_interpolate_expressions() -> None:
    """Untrusted input reaches shells only through env:, never ${{ }} in run."""
    for job, step in _all_steps(PULUMI_JOBS):
        assert "${{" not in step.get("run", ""), (job, step.get("name"))


def test_pulumi_secrets_appear_only_on_named_steps() -> None:
    """Secrets are mapped on the three named credentialed steps and nowhere else."""
    assert "secrets." not in yaml.safe_dump(PULUMI.get("env", {}))
    for job in PULUMI_JOBS.values():
        assert "secrets." not in yaml.safe_dump(job.get("env", {}))
        assert "secrets." not in yaml.safe_dump(job.get("outputs", {}))
    secret_steps = {
        (job, step.get("name"))
        for job, step in _all_steps(PULUMI_JOBS)
        if _uses_secrets(step)
    }
    assert secret_steps == SECRET_STEPS
    for job, name in SECRET_STEPS:
        matches = [s for s in _steps(PULUMI_JOBS, job) if s.get("name") == name]
        assert len(matches) == 1, (job, name)
        step = matches[0]
        assert set(step) <= {"name", "id", "env", "run"}
        for key, value in {**CONTABO_SECRETS, **R2_SECRETS}.items():
            assert step["env"][key] == value


def test_pulumi_cloudflare_tokens_are_mapped_per_job_on_the_pulumi_step_only() -> None:
    """D1: read token on preview-run/apply-plan, admin token on `up --plan` only."""
    for job, token in CLOUDFLARE_TOKEN_BY_JOB.items():
        assert _secret_step(job)["env"]["CLOUDFLARE_API_TOKEN"] == token
    holders = {
        (job, step.get("name"))
        for job, step in _all_steps(PULUMI_JOBS)
        if "CLOUDFLARE_R2_" in yaml.safe_dump(step)
    }
    assert holders == SECRET_STEPS
    assert "CLOUDFLARE" not in yaml.safe_dump(PULUMI.get("env", {}))
    for name, job in PULUMI_JOBS.items():
        assert "CLOUDFLARE" not in yaml.safe_dump(job.get("env", {})), name
        assert "CLOUDFLARE" not in yaml.safe_dump(job.get("outputs", {})), name
    for name in set(PULUMI_JOBS) - CREDENTIALED_JOBS:
        assert "CLOUDFLARE" not in yaml.safe_dump(PULUMI_JOBS[name]), name
    assert PULUMI_TEXT.count("CLOUDFLARE_R2_READ_TOKEN") == 2
    assert PULUMI_TEXT.count("CLOUDFLARE_R2_ADMIN_TOKEN") == 1


def test_pulumi_credential_free_jobs_never_reference_a_secret() -> None:
    """H3: preview-check and apply-guard hold no credential anywhere."""
    for job in CREDENTIAL_FREE_JOBS:
        assert not any(_uses_secrets(step) for step in _steps(PULUMI_JOBS, job))
        assert "secrets." not in yaml.safe_dump(PULUMI_JOBS[job])


def test_pulumi_permissions_are_least_privilege() -> None:
    """The workflow grants nothing; jobs grant read or comment scopes only."""
    assert PULUMI["permissions"] == {}
    assert PULUMI_JOBS["verify"]["permissions"] == {
        "contents": "read",
        "pull-requests": "read",
    }
    assert PULUMI_JOBS["preview-run"]["permissions"] == {"contents": "read"}
    assert PULUMI_JOBS["preview-check"]["permissions"] == {
        "contents": "read",
        "actions": "read",
    }
    assert PULUMI_JOBS["apply-plan"]["permissions"] == {
        "actions": "read",
        "contents": "read",
        "issues": "write",
        "pull-requests": "write",
    }
    assert PULUMI_JOBS["apply-guard"]["permissions"] == {
        "contents": "read",
        "actions": "read",
    }
    assert PULUMI_JOBS["apply-run"]["permissions"] == {
        "contents": "read",
        "actions": "read",
        "pull-requests": "read",
    }
    assert PULUMI_JOBS["report"]["permissions"] == {
        "actions": "read",
        "issues": "write",
        "pull-requests": "write",
    }
    assert PULUMI_JOBS["apply-report"]["permissions"] == {
        "issues": "write",
        "pull-requests": "write",
    }
    for name in ("report", "apply-report"):
        assert "contents" not in PULUMI_JOBS[name]["permissions"]
        assert not any(_uses_secrets(step) for step in _steps(PULUMI_JOBS, name))
        assert not any("uses" in step for step in _steps(PULUMI_JOBS, name))


def test_pulumi_project_directory_comes_from_one_env_var() -> None:
    """PROJECT_DIR is the only spelling of the Pulumi project directory."""
    assert PULUMI["env"]["PROJECT_DIR"] == stack.PROJECT_DIR
    standalone = rf"(?<![\w/.-]){re.escape(stack.PROJECT_DIR)}(?![\w.-])"
    assert len(re.findall(standalone, PULUMI_TEXT)) == 1
    assert PULUMI["env"]["RECORD_PATH"] == stack.RECORD_PATH
    assert PULUMI_TEXT.count(stack.RECORD_PATH) == 1


def test_pulumi_every_job_has_exactly_one_checkout_pinned_to_github_sha() -> None:
    """fix-brief-4: one ref for guards and the Pulumi program, no PR-head checkout."""
    checkout_jobs = [
        "verify",
        "preview-run",
        "preview-check",
        "apply-plan",
        "apply-guard",
        "apply-run",
    ]
    for job in checkout_jobs:
        checkouts = [
            s for s in _steps(PULUMI_JOBS, job) if "checkout" in s.get("uses", "")
        ]
        assert len(checkouts) == 1, job
        assert checkouts[0]["with"]["ref"] == "${{ github.sha }}"
        assert checkouts[0]["with"]["persist-credentials"] is False
    assert "trusted" not in PULUMI_TEXT
    assert "needs.intake" not in PULUMI_TEXT
    calls = re.findall(r"(\S*)scripts/contabo_\w+\.py", PULUMI_TEXT)
    assert calls
    assert set(calls) == {""}


def test_pulumi_preview_is_split_into_a_credentialed_and_a_credential_free_job() -> (
    None
):
    """H3: preview-run runs the program; preview-check holds no credential."""
    assert PULUMI_JOBS["preview-run"]["needs"] == "verify"
    assert PULUMI_JOBS["preview-check"]["needs"] == [
        "dispatch-guard",
        "verify",
        "preview-run",
    ]
    assert "always()" in PULUMI_JOBS["preview-check"]["if"]
    assert "needs.preview-run.result != 'skipped'" in PULUMI_JOBS["preview-check"]["if"]
    run_step = next(
        s for s in _steps(PULUMI_JOBS, "preview-run") if s.get("id") == "preview"
    )
    for command in ("discover", "preview", "check"):
        assert command in run_step["run"]
    assert "digest" not in run_step["run"]
    assert "summarize" not in run_step["run"]
    check_steps = _steps(PULUMI_JOBS, "preview-check")
    download = next(s for s in check_steps if "gh run download" in s.get("run", ""))
    analyse = next(s for s in check_steps if s.get("id") == "analyse")
    assert check_steps.index(download) < check_steps.index(analyse)
    assert "sha256sum -c" in download["run"]
    for command in ("check", "digest", "summarize"):
        assert command in analyse["run"]
    assert "--skip-product" in analyse["run"]
    assert "--instances" not in analyse["run"]


def test_pulumi_apply_is_split_into_plan_guard_and_run() -> None:
    """H3: plan (credentialed) -> guard (credential-free) -> run (credentialed)."""
    assert PULUMI_JOBS["apply-plan"]["needs"] == [
        "verify",
        "preview-run",
        "preview-check",
    ]
    assert PULUMI_JOBS["apply-guard"]["needs"] == [
        "verify",
        "preview-check",
        "apply-plan",
    ]
    assert PULUMI_JOBS["apply-run"]["needs"] == ["verify", "apply-plan", "apply-guard"]
    assert "needs.apply-plan.result == 'success'" in PULUMI_JOBS["apply-guard"]["if"]
    assert "needs.apply-guard.result == 'success'" in PULUMI_JOBS["apply-run"]["if"]
    plan_step = next(
        s
        for s in _steps(PULUMI_JOBS, "apply-plan")
        if s.get("name")
        == "Log in, re-preview, check and save the plan with credentials"
    )
    assert "--save-plan" in plan_step["run"]
    assert "plan.json.gpg.sha256" in plan_step["run"]
    guard_steps = _steps(PULUMI_JOBS, "apply-guard")
    verify = next(s for s in guard_steps if s.get("id") == "verify")
    assert "sha256sum -c" in verify["run"]
    assert "plan_sha256" in verify["run"]
    guard_run = next(
        s for s in guard_steps if "contabo_preapply_guard.py" in s.get("run", "")
    )["run"]
    for command in (" pin ", " nodes", " firewall ", " preview ", " unset "):
        assert command in guard_run
    assert "--skip-product" in guard_run
    assert guard_run.count("--operation up") == 2  # unset and check, both apply-only
    assert PULUMI_JOBS["apply-guard"]["env"]["PREVIEW_DIGEST"] == (
        "${{ needs.preview-check.outputs.digest }}"
    )
    assert '-z "${PREVIEW_DIGEST}"' in guard_run
    assert '"${digest}" != "${PREVIEW_DIGEST}"' in guard_run
    digest_check = guard_run.index('[ -z "${PREVIEW_DIGEST}" ]')
    exit_after_digest = guard_run.index("exit 1", digest_check)
    assert exit_after_digest > digest_check
    run_steps = _steps(PULUMI_JOBS, "apply-run")
    reverify = next(
        s for s in run_steps if "re-verify its SHA-256" in s.get("name", "")
    )
    assert "PLAN_SHA256" not in reverify.get("env", {})
    assert '"${actual}" != "${PLAN_SHA256}"' in reverify["run"]
    apply_step = next(
        s for s in run_steps if s.get("name") == "Apply only the re-verified saved plan"
    )
    assert '--plan "${out}/plan.json"' in apply_step["run"]
    for command in ("discover", "check"):
        assert command in apply_step["run"]
    assert "--instances" in apply_step["run"]
    assert apply_step["run"].count("--operation up") == 1
    assert apply_step["run"].index("scripts/contabo_stack.py check") < apply_step[
        "run"
    ].index("--non-interactive up")
    for forbidden in ("--target-dependents", "destroy", "--skip-preview", "--target"):
        assert forbidden not in PULUMI_TEXT
    up_lines = [
        line
        for line in PULUMI_TEXT.splitlines()
        if re.search(r"--non-interactive up\b", line)
    ]
    assert len(up_lines) == 1
    assert run_steps.index(reverify) < run_steps.index(apply_step)


def test_pulumi_apply_run_logs_in_with_apply_plans_backend_url() -> None:
    """apply-run's BACKEND_URL is apply-plan's own output, and login uses it."""
    assert PULUMI_JOBS["apply-run"]["env"]["BACKEND_URL"] == (
        "${{ needs.apply-plan.outputs.backend_url }}"
    )
    apply_step = next(
        s
        for s in _steps(PULUMI_JOBS, "apply-run")
        if s.get("name") == "Apply only the re-verified saved plan"
    )
    assert 'pulumi login "${BACKEND_URL}"' in apply_step["run"]


def test_pulumi_apply_plan_posts_the_repreview_summary_before_apply_run_waits() -> None:
    """fix-brief-5 item 4: the approver sees the re-preview summary and digest
    before apply-run's environment-approval gate ever starts waiting.

    apply-run needs apply-guard, which needs apply-plan to finish, so
    apply-plan's own comment step always completes before apply-run's job is
    even queued.
    """
    steps = _steps(PULUMI_JOBS, "apply-plan")
    plan_step_name = "Log in, re-preview, check and save the plan with credentials"
    plan_index = next(i for i, s in enumerate(steps) if s.get("name") == plan_step_name)
    summary = next(s for s in steps if s.get("id") == "summary")
    comment = next(s for s in steps if "gh pr comment" in s.get("run", ""))
    assert plan_index < steps.index(summary) < steps.index(comment)
    assert "summarize" in summary["run"]
    assert "digest" not in comment["run"]  # the digest is embedded in the summary file
    assert "--body-file" in comment["run"]
    assert "secrets." not in yaml.safe_dump(summary)
    assert "secrets." not in yaml.safe_dump(comment)
    assert comment["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert comment["env"]["PR_NUMBER"] == "${{ inputs.pr }}"


def _uploads() -> list[dict[str, Any]]:
    """Return every upload-artifact step."""
    return [
        step
        for _job, step in _all_steps(PULUMI_JOBS)
        if "upload-artifact" in step.get("uses", "")
    ]


def _upload_files(upload: dict[str, Any]) -> set[str]:
    """Return the normalized full paths an upload step lists.

    Comparing full paths (not just base names) catches a checksum file (or
    any other path) written to, or read back from, the wrong directory.
    """
    paths = str(upload["with"]["path"]).splitlines()
    return {path.strip() for path in paths if path.strip()}


def _secret_step(job: str) -> dict[str, Any]:
    """Return the one secret-bearing step of a credentialed job."""
    name = next(name for owner, name in SECRET_STEPS if owner == job)
    return next(s for s in _steps(PULUMI_JOBS, job) if s.get("name") == name)


def test_pulumi_artifacts_carry_only_redacted_preview_and_encrypted_plan() -> None:
    """Fix 2/H3: never the raw preview, never plan.json in clear, never discover."""
    uploads = _uploads()
    assert len(uploads) == 3
    names = {upload["with"]["name"] for upload in uploads}
    assert names == {
        "contabo-preview-${{ github.run_id }}-${{ github.run_attempt }}",
        "contabo-apply-plan-${{ github.run_id }}-${{ github.run_attempt }}",
        "contabo-summary-${{ github.run_id }}-${{ github.run_attempt }}",
    }
    files = {upload["with"]["name"]: _upload_files(upload) for upload in uploads}
    temp = "${{ runner.temp }}/contabo"
    assert files == {
        "contabo-preview-${{ github.run_id }}-${{ github.run_attempt }}": {
            f"{temp}/preview.redacted.json",
            f"{temp}/preview.redacted.json.sha256",
            f"{temp}/backend.txt",
        },
        "contabo-apply-plan-${{ github.run_id }}-${{ github.run_attempt }}": {
            f"{temp}/preview.redacted.json",
            f"{temp}/preview.redacted.json.sha256",
            f"{temp}/plan.json.gpg",
            f"{temp}/plan.json.gpg.sha256",
            f"{temp}/encryptionsalt.yaml",
        },
        "contabo-summary-${{ github.run_id }}-${{ github.run_attempt }}": {
            f"{temp}/summary/summary.md"
        },
    }
    assert PULUMI_TEXT.count("instances.json") == 6  # written and read, never uploaded


@pytest.mark.parametrize("job", ["preview-run", "apply-plan"])
def test_pulumi_credentialed_jobs_hash_only_the_trusted_redacted_preview(
    job: str,
) -> None:
    """Fix 2: the trusted redact-preview runs before hashing; the raw is shredded."""
    run = _secret_step(job)["run"]
    redact = run.index("scripts/contabo_stack.py redact-preview")
    hashed = run.index('sha256sum "${out}/preview.redacted.json"')
    assert redact < hashed
    assert '--input "${out}/preview.raw.json"' in run
    assert '--output "${out}/preview.redacted.json"' in run
    assert 'shred -u "${out}/preview.raw.json"' in run
    assert 'sha256sum "${out}/preview.raw.json"' not in run
    assert '"${out}/preview.json"' not in run


def test_pulumi_saved_plan_is_encrypted_before_upload_and_decrypted_in_apply_run() -> (
    None
):
    """Fix 2: gpg AES256 through fd 3 (backup pattern); only the .gpg is hashed."""
    plan_run = _secret_step("apply-plan")["run"]
    encrypt = (
        "gpg --batch --yes --symmetric --cipher-algo AES256 --passphrase-fd 3 \\\n"
        '  --output "${out}/plan.json.gpg" "${out}/plan.json" \\\n'
        '  3<<< "${PULUMI_CONFIG_PASSPHRASE}"'
    )
    assert encrypt in plan_run
    assert plan_run.index(encrypt) < plan_run.index('shred -u "${out}/plan.json"')
    assert 'sha256sum "${out}/plan.json.gpg"' in plan_run
    assert 'sha256sum "${out}/plan.json"' not in plan_run
    apply_run = _secret_step("apply-run")["run"]
    decrypt = apply_run.index("gpg --batch --yes --decrypt --passphrase-fd 3")
    assert decrypt < apply_run.index("--non-interactive up")
    assert '3<<< "${PULUMI_CONFIG_PASSPHRASE}"' in apply_run
    assert 'shred -u "${out}/plan.json"' in apply_run
    for _job, step in _all_steps(PULUMI_JOBS):
        run = step.get("run", "")
        assert "--passphrase " not in run
        assert "--passphrase=" not in run
    verify = next(
        s for s in _steps(PULUMI_JOBS, "apply-guard") if s.get("id") == "verify"
    )["run"]
    assert '"${out}/plan.json.gpg")' in verify
    assert 'plan_sha256=$(cat "${out}/plan.json.gpg.sha256")' in verify


def _logical_commands(run: str) -> list[str]:
    """Join backslash-continued shell lines into single logical commands."""
    return [
        " ".join(line.split())
        for line in run.replace("\\\n", " ").splitlines()
        if line.strip()
    ]


PULUMI_RUN = re.compile(r"^pulumi\b.*\s(preview|up)(\s|$)")
CONFIG_FILE_FLAG = (
    '--config-file "${GITHUB_WORKSPACE}/${PROJECT_DIR}/Pulumi.${STACK}.yaml"'
)


def test_pulumi_every_preview_and_up_selects_the_same_config_file() -> None:
    """Fix 1: each preview/up carries the identical --config-file form."""
    found: list[tuple[str, str]] = []
    for job, step in _all_steps(PULUMI_JOBS):
        for command in _logical_commands(step.get("run", "")):
            match = PULUMI_RUN.match(command)
            if match:
                found.append((job, match.group(1)))
                assert command.count("--config-file") == 1, (job, command)
                assert CONFIG_FILE_FLAG in command, (job, command)
    assert sorted(found) == [
        ("apply-plan", "preview"),
        ("apply-run", "up"),
        ("preview-run", "preview"),
    ]


def test_pulumi_apply_run_maps_the_github_token_only_on_credential_free_steps() -> None:
    """Fix 1 (fix-brief-6 extends it): the Pulumi program in apply-run never
    sees GH_TOKEN; it is scoped only to the credential-free steps that call
    `gh` (the environment-protection check, the PR re-check and the plan
    download), never the credentialed apply step.
    """
    job = PULUMI_JOBS["apply-run"]
    assert "GH_TOKEN" not in job.get("env", {})
    with_token = [s for s in job["steps"] if "GH_TOKEN" in s.get("env", {})]
    names = {s["name"] for s in with_token}
    assert names == {
        "Verify environment protection without secrets",
        "Re-verify the PR is still open, same-repo and at the dispatched head "
        "(no credentials)",
        "Download the encrypted plan and re-verify its SHA-256 before up",
    }
    for step in with_token:
        assert "secrets." not in yaml.safe_dump(step)
    assert "GH_TOKEN" not in _secret_step("apply-run")["env"]
    for name in ("preview-run", "apply-plan"):
        assert "GH_TOKEN" not in PULUMI_JOBS[name].get("env", {})
        assert "GH_TOKEN" not in _secret_step(name)["env"]


def test_pulumi_discover_output_is_never_uploaded_as_an_artifact() -> None:
    """L4: discover's --output file stays local to the credentialed job."""
    for job in CREDENTIALED_JOBS:
        for step in _steps(PULUMI_JOBS, job):
            if "discover" in step.get("run", ""):
                assert "instances.json" in step["run"]
        uploads = [
            s
            for s in _steps(PULUMI_JOBS, job)
            if "upload-artifact" in s.get("uses", "")
        ]
        for upload in uploads:
            assert "instances.json" not in upload["with"]["path"]


def test_pulumi_artifact_names_flow_through_job_outputs_not_recomputed() -> None:
    """Every artifact name a producer uploads is also its own job output, and
    every consumer downloads ``needs.<producer>.outputs.<name>`` rather than
    recomputing ``github.run_id``/``github.run_attempt`` itself, so "re-run
    failed jobs" (a new attempt number for the rerun jobs, unchanged for the
    jobs that already succeeded) still finds the right artifact.
    """
    assert PULUMI_JOBS["preview-run"]["outputs"]["preview_artifact"] == (
        "contabo-preview-${{ github.run_id }}-${{ github.run_attempt }}"
    )
    assert PULUMI_JOBS["preview-check"]["outputs"]["summary_artifact"] == (
        "contabo-summary-${{ github.run_id }}-${{ github.run_attempt }}"
    )
    assert PULUMI_JOBS["apply-plan"]["outputs"]["plan_artifact"] == (
        "contabo-apply-plan-${{ github.run_id }}-${{ github.run_attempt }}"
    )
    assert PULUMI_JOBS["preview-check"]["env"]["PREVIEW_ARTIFACT"] == (
        "${{ needs.preview-run.outputs.preview_artifact }}"
    )
    assert PULUMI_JOBS["apply-guard"]["env"]["PLAN_ARTIFACT"] == (
        "${{ needs.apply-plan.outputs.plan_artifact }}"
    )
    assert PULUMI_JOBS["apply-run"]["env"]["PLAN_ARTIFACT"] == (
        "${{ needs.apply-plan.outputs.plan_artifact }}"
    )
    report = next(
        s
        for s in _steps(PULUMI_JOBS, "report")
        if s.get("name") == "Post the redacted summary and digest"
    )
    assert report["env"]["ARTIFACT"] == (
        "${{ needs.preview-check.outputs.summary_artifact }}"
    )
    for job in ("preview-check", "apply-guard", "apply-run"):
        for step in _steps(PULUMI_JOBS, job):
            run = step.get("run", "")
            if "gh run download" in run:
                assert '--name "contabo-' not in run
                assert "GITHUB_RUN_ATTEMPT" not in run


def test_pulumi_backend_url_is_built_once_and_output_by_preview() -> None:
    """G1: both jobs call the same backend-url command; preview-run outputs it."""
    assert PULUMI_JOBS["preview-run"]["outputs"]["backend_url"] == (
        "${{ steps.preview.outputs.backend_url }}"
    )
    assert PULUMI_JOBS["apply-plan"]["outputs"]["backend_url"] == (
        "${{ steps.backend.outputs.backend_url }}"
    )
    calls = re.findall(r"contabo_stack\.py \\\s*\n\s*backend-url", PULUMI_TEXT)
    assert len(calls) == 3  # preview-run, apply-plan and the apply-run recheck
    assert "vars.PULUMI_BACKEND_URL" not in PULUMI_TEXT
    assert (
        PULUMI_JOBS["preview-run"]["env"]["R2_ACCOUNT_ID"]
        == "${{ vars.R2_ACCOUNT_ID }}"
    )
    assert (
        PULUMI_JOBS["apply-plan"]["env"]["R2_ACCOUNT_ID"] == "${{ vars.R2_ACCOUNT_ID }}"
    )
    assert (
        PULUMI_JOBS["apply-run"]["env"]["R2_ACCOUNT_ID"] == "${{ vars.R2_ACCOUNT_ID }}"
    )
    assert PULUMI_TEXT.count("${{ vars.R2_ACCOUNT_ID }}") == 3


def test_pulumi_apply_plan_fails_unless_its_backend_url_matches_preview() -> None:
    """G1: a changed vars.R2_ACCOUNT_ID between preview and apply fails closed."""
    step = next(
        s
        for s in _steps(PULUMI_JOBS, "apply-plan")
        if s.get("name")
        == "Refuse up unless the backend URL still matches the reviewed preview"
    )
    assert PULUMI_JOBS["apply-plan"]["env"]["PREVIEW_BACKEND_URL"] == (
        "${{ needs.preview-run.outputs.backend_url }}"
    )
    assert '"${backend_url}" != "${PREVIEW_BACKEND_URL}"' in step["run"]
    assert step["id"] == "backend"
    index = _steps(PULUMI_JOBS, "apply-plan").index(step)
    first_secret = _index(PULUMI_JOBS, "apply-plan", _uses_secrets)
    assert index < first_secret


def test_pulumi_up_fails_closed_without_the_r2_account_id() -> None:
    """An unset vars.R2_ACCOUNT_ID stops up before any credential, in both jobs."""
    preview_step = next(
        s
        for s in _steps(PULUMI_JOBS, "preview-run")
        if s.get("name") == "Refuse up without the durable R2 backend"
    )
    assert '[ "${ACTION}" = "up" ]' in preview_step["run"]
    assert '-z "${R2_ACCOUNT_ID}"' in preview_step["run"]
    index = _steps(PULUMI_JOBS, "preview-run").index(preview_step)
    assert index < _index(PULUMI_JOBS, "preview-run", _uses_secrets)
    plan_step = next(
        s
        for s in _steps(PULUMI_JOBS, "apply-plan")
        if s.get("name")
        == "Refuse up unless the backend URL still matches the reviewed preview"
    )
    assert '-z "${R2_ACCOUNT_ID}"' in plan_step["run"]


def test_pulumi_apply_run_re_verifies_the_plan_hash_before_up() -> None:
    """H3/G1: apply-run re-checks the plan's SHA-256 right before `up --plan`."""
    steps = _steps(PULUMI_JOBS, "apply-run")
    reverify = next(s for s in steps if "re-verify its SHA-256" in s.get("name", ""))
    apply_step = next(
        s for s in steps if s.get("name") == "Apply only the re-verified saved plan"
    )
    assert steps.index(reverify) < steps.index(apply_step)
    assert PULUMI_JOBS["apply-run"]["env"]["PLAN_SHA256"] == (
        "${{ needs.apply-guard.outputs.plan_sha256 }}"
    )


def test_pulumi_apply_run_re_verifies_the_pr_before_any_secret_and_before_up() -> None:
    """apply-run re-checks the PR is still open/same-repo/at-head, credential-
    free, before its first secret step; it then re-runs discover and the
    live check (product, duplicate-server, inventory cap) right before
    `up`, against the hash-verified redacted preview of apply-plan.
    """
    run_steps = _steps(PULUMI_JOBS, "apply-run")
    recheck = next(s for s in run_steps if "verify-dispatch" in s.get("run", ""))
    assert "secrets." not in yaml.safe_dump(recheck)
    first_secret = _index(PULUMI_JOBS, "apply-run", _uses_secrets)
    assert run_steps.index(recheck) < first_secret
    assert recheck["env"]["PR_NUMBER"] == "${{ inputs.pr }}"
    assert recheck["env"]["COMMAND"] == "${{ inputs.command }}"
    assert recheck["env"]["STACK_INPUT"] == "${{ inputs.stack }}"
    assert recheck["env"]["DISPATCH_SHA"] == "${{ inputs.sha }}"
    assert recheck["env"]["EVENT_SHA"] == "${{ github.sha }}"
    assert "grep -qx 'authorized=true'" in recheck["run"]
    assert "exit 1" in recheck["run"]
    download = next(
        s
        for s in run_steps
        if s.get("name")
        == "Download the encrypted plan and re-verify its SHA-256 before up"
    )
    assert download["run"].count("sha256sum -c") == 1
    assert "preview.redacted.json.sha256" in download["run"]
    apply_step = next(
        s for s in run_steps if s.get("name") == "Apply only the re-verified saved plan"
    )
    check_index = apply_step["run"].index("scripts/contabo_stack.py check")
    up_index = apply_step["run"].index("--non-interactive up")
    assert (
        run_steps.index(recheck)
        < run_steps.index(download)
        < run_steps.index(apply_step)
    )
    assert check_index < up_index
    assert "preview.redacted.json" in apply_step["run"]


def test_pulumi_apply_run_is_gated_by_environment_and_protection_check() -> None:
    """D1a: apply-run holds the environment gate; apply-plan holds none.

    The protection check is the first apply-run step, runs with a step-level
    GH_TOKEN and precedes every secret-bearing step.
    """
    apply_plan = PULUMI_JOBS["apply-plan"]
    assert "environment" not in apply_plan
    assert "needs.verify.outputs.action == 'up'" in apply_plan["if"]
    assert "needs.preview-run.result == 'success'" in apply_plan["if"]
    assert "needs.preview-check.result == 'success'" in apply_plan["if"]
    assert PULUMI_JOBS["apply-run"]["environment"] == (
        "contabo-${{ needs.verify.outputs.environment }}"
    )
    for job in set(PULUMI_JOBS) - {"apply-run"}:
        assert "environment" not in PULUMI_JOBS[job], job
    for job in ("apply-plan", "preview-run"):
        assert not any(
            s.get("name") == "Verify environment protection without secrets"
            for s in _steps(PULUMI_JOBS, job)
        )
    protection = _index(
        PULUMI_JOBS,
        "apply-run",
        lambda s: s.get("name") == "Verify environment protection without secrets",
    )
    first_secret = _index(PULUMI_JOBS, "apply-run", _uses_secrets)
    assert protection == 0
    assert protection < first_secret
    step = _steps(PULUMI_JOBS, "apply-run")[protection]
    assert step["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert "secrets." not in yaml.safe_dump(step)
    run = step["run"]
    assert (
        "repos/${GITHUB_REPOSITORY}/environments/contabo-${TARGET_ENVIRONMENT}" in run
    )
    assert 'all(. == "Kravalg" or . == "dmytrocraft")' in run
    assert "length > 0" in run
    guard_index = run.index("if ! jq -e")
    exit_index = run.index("exit 1")
    assert guard_index < exit_index
    assert exit_index < run.index("fi", exit_index)
    assert "before the apply approval" not in PULUMI_TEXT


def test_pulumi_apply_plan_refuses_a_stale_head_and_uploads_only_preview_and_plan() -> (
    None
):
    """The head SHA is rechecked before any secret in apply-plan."""
    stale = _index(
        PULUMI_JOBS, "apply-plan", lambda s: s.get("name") == "Refuse a stale PR head"
    )
    assert stale < _index(PULUMI_JOBS, "apply-plan", _uses_secrets)
    assert '"open false ${HEAD_SHA}"' in _steps(PULUMI_JOBS, "apply-plan")[stale]["run"]


@pytest.mark.parametrize("job", sorted(PULUMI_JOBS))
def test_pulumi_every_job_has_a_timeout_and_no_inherited_secrets(job: str) -> None:
    """Each non-guard job sets a timeout and never inherits all secrets."""
    if job == "dispatch-guard":
        assert PULUMI_JOBS[job].get("secrets") is None
        return
    assert isinstance(PULUMI_JOBS[job]["timeout-minutes"], int)
    assert PULUMI_JOBS[job].get("secrets") is None


@pytest.mark.parametrize("job", sorted(INTAKE_JOBS))
def test_intake_every_job_has_a_timeout_and_no_inherited_secrets(job: str) -> None:
    """Each intake job sets a timeout and never inherits all secrets."""
    assert isinstance(INTAKE_JOBS[job]["timeout-minutes"], int)
    assert INTAKE_JOBS[job].get("secrets") is None


def test_pulumi_apply_run_rechecks_the_planned_backend_is_still_authorized() -> None:
    """Withdrawing or changing vars.R2_ACCOUNT_ID stops an already-planned apply."""
    step = next(
        s
        for s in PULUMI_JOBS["apply-run"]["steps"]
        if 'pulumi login "${BACKEND_URL}"' in s.get("run", "")
    )
    run = step["run"]
    assert run.index("vars.R2_ACCOUNT_ID is no longer set") < run.index("pulumi login")
    assert run.index('"${current_url}" != "${BACKEND_URL}"') < run.index("pulumi login")
    assert run.index("planned backend is no longer authorized") < run.index(
        "pulumi login"
    )


def test_apply_reuses_the_salt_the_saved_plan_was_encrypted_with() -> None:
    """The plan's secrets use the plan job's salt; the apply job must reuse it."""
    assert "no encryptionsalt was recorded for the saved plan" in PULUMI_TEXT
    assert '> "${out}/encryptionsalt.yaml"' in PULUMI_TEXT
    record = PULUMI_TEXT.index("no encryptionsalt was recorded")
    reuse = PULUMI_TEXT.index("grep -E '^encryptionsalt: v1:")
    apply = PULUMI_TEXT.index('--yes --plan "${out}/plan.json"')
    assert record < reuse < apply
