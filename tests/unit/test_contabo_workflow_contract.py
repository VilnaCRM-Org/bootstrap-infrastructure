"""Contract tests for the Contabo PR-comment workflow (issue 749, S4, H3, G1).

The workflow is inert until merged (issue_comment runs from the default
branch), so its acceptance is static: these tests parse the YAML and assert
the trigger, pins, permissions, intake, ordering, the credentialed/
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
    """Every concurrency block keeps cancel-in-progress false; apply-run is serial."""
    blocks = [WORKFLOW.get("concurrency")] + [
        job.get("concurrency") for job in JOBS.values()
    ]
    present = [block for block in blocks if block is not None]
    assert present
    for block in present:
        assert block["cancel-in-progress"] is False
    assert JOBS["apply-run"]["concurrency"] == {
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
    """Secrets are mapped on the three named credentialed steps and nowhere else."""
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
        assert set(step) <= {"name", "id", "env", "run"}
        for key, value in {**CONTABO_SECRETS, **R2_SECRETS}.items():
            assert step["env"][key] == value


def test_credential_free_jobs_never_reference_a_secret() -> None:
    """H3: preview-check and apply-guard hold no credential anywhere."""
    for job in CREDENTIAL_FREE_JOBS:
        assert not any(_uses_secrets(step) for step in _steps(job))
        assert "secrets." not in yaml.safe_dump(JOBS[job])


def test_permissions_are_least_privilege() -> None:
    """The workflow grants nothing; jobs grant read or comment scopes only."""
    assert WORKFLOW["permissions"] == {}
    allowed = {"contents": "read", "pull-requests": "read"}
    assert JOBS["intake"]["permissions"] == allowed
    assert JOBS["preview-run"]["permissions"] == {"contents": "read"}
    assert JOBS["preview-check"]["permissions"] == {
        "contents": "read",
        "actions": "read",
    }
    assert JOBS["apply-plan"]["permissions"] == allowed
    assert JOBS["apply-guard"]["permissions"] == {
        "contents": "read",
        "actions": "read",
    }
    assert JOBS["apply-run"]["permissions"] == {"contents": "read", "actions": "read"}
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
    for name in ("preview-run", "apply-plan"):
        assert "github.triggering_actor == github.actor" in JOBS[name]["if"]
    assert "needs.intake.outputs.authorized == 'true'" in JOBS["preview-run"]["if"]


def test_double_checkout_keeps_guards_on_the_trusted_tree() -> None:
    """Trusted github.sha supplies every guard; the PR head is only the program."""
    checkout_jobs = [
        "preview-run",
        "preview-check",
        "apply-plan",
        "apply-guard",
        "apply-run",
    ]
    for job in checkout_jobs:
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


def test_preview_is_split_into_a_credentialed_and_a_credential_free_job() -> None:
    """H3: preview-run runs the program; preview-check holds no credential."""
    assert JOBS["preview-run"]["needs"] == "intake"
    assert JOBS["preview-check"]["needs"] == ["intake", "preview-run"]
    assert "always()" in JOBS["preview-check"]["if"]
    assert "needs.preview-run.result != 'skipped'" in JOBS["preview-check"]["if"]
    run_step = next(s for s in _steps("preview-run") if s.get("id") == "preview")
    for command in ("discover", "preview", "check"):
        assert command in run_step["run"]
    assert "digest" not in run_step["run"]
    assert "summarize" not in run_step["run"]
    check_steps = _steps("preview-check")
    download = next(s for s in check_steps if "gh run download" in s.get("run", ""))
    analyse = next(s for s in check_steps if s.get("id") == "analyse")
    assert check_steps.index(download) < check_steps.index(analyse)
    assert "sha256sum -c" in download["run"]
    for command in ("check", "digest", "summarize"):
        assert command in analyse["run"]
    assert "--skip-product" in analyse["run"]
    assert "--instances" not in analyse["run"]


def test_apply_is_split_into_plan_guard_and_run() -> None:
    """H3: plan (credentialed) -> guard (credential-free) -> run (credentialed)."""
    assert JOBS["apply-plan"]["needs"] == ["intake", "preview-run", "preview-check"]
    assert JOBS["apply-guard"]["needs"] == ["intake", "preview-check", "apply-plan"]
    assert JOBS["apply-run"]["needs"] == ["intake", "apply-plan", "apply-guard"]
    assert JOBS["apply-guard"]["if"] == "needs.apply-plan.result == 'success'"
    assert JOBS["apply-run"]["if"] == "needs.apply-guard.result == 'success'"
    plan_step = next(
        s
        for s in _steps("apply-plan")
        if s.get("name")
        == "Log in, re-preview, check and save the plan with credentials"
    )
    assert "--save-plan" in plan_step["run"]
    assert "plan.json.gpg.sha256" in plan_step["run"]
    guard_steps = _steps("apply-guard")
    verify = next(s for s in guard_steps if s.get("id") == "verify")
    assert "sha256sum -c" in verify["run"]
    assert "plan_sha256" in verify["run"]
    guard_run = next(
        s for s in guard_steps if "contabo_preapply_guard.py" in s.get("run", "")
    )["run"]
    for command in (" pin ", " nodes", " firewall ", " preview ", " unset "):
        assert command in guard_run
    assert "--skip-product" in guard_run
    assert '"${digest}" != "${PREVIEW_DIGEST}"' in guard_run
    run_steps = _steps("apply-run")
    reverify = next(
        s for s in run_steps if "re-verify its SHA-256" in s.get("name", "")
    )
    assert "PLAN_SHA256" not in reverify.get("env", {})
    assert '"${actual}" != "${PLAN_SHA256}"' in reverify["run"]
    apply_step = next(
        s for s in run_steps if s.get("name") == "Apply only the re-verified saved plan"
    )
    assert '--plan "${RUNNER_TEMP}/contabo/plan.json"' in apply_step["run"]
    for forbidden in ("--target-dependents", "destroy", "--skip-preview", "--target"):
        assert forbidden not in WORKFLOW_TEXT
    up_lines = [
        line
        for line in WORKFLOW_TEXT.splitlines()
        if re.search(r"--non-interactive up\b", line)
    ]
    assert len(up_lines) == 1
    assert run_steps.index(reverify) < run_steps.index(apply_step)


def _uploads() -> list[dict[str, Any]]:
    """Return every upload-artifact step."""
    return [
        step for _job, step in _all_steps() if "upload-artifact" in step.get("uses", "")
    ]


def _upload_files(upload: dict[str, Any]) -> set[str]:
    """Return the base names of the files an upload step lists."""
    paths = str(upload["with"]["path"]).splitlines()
    return {path.strip().rsplit("/", 1)[-1] for path in paths if path.strip()}


def _secret_step(job: str) -> dict[str, Any]:
    """Return the one secret-bearing step of a credentialed job."""
    name = next(name for owner, name in SECRET_STEPS if owner == job)
    return next(s for s in _steps(job) if s.get("name") == name)


def test_artifacts_carry_only_redacted_preview_and_encrypted_plan() -> None:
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
    assert files == {
        "contabo-preview-${{ github.run_id }}-${{ github.run_attempt }}": {
            "preview.redacted.json",
            "preview.redacted.json.sha256",
            "backend.txt",
        },
        "contabo-apply-plan-${{ github.run_id }}-${{ github.run_attempt }}": {
            "preview.redacted.json",
            "preview.redacted.json.sha256",
            "plan.json.gpg",
            "plan.json.gpg.sha256",
        },
        "contabo-summary-${{ github.run_id }}-${{ github.run_attempt }}": {
            "summary.md"
        },
    }
    assert (
        WORKFLOW_TEXT.count("instances.json") == 4
    )  # written and read, never uploaded


@pytest.mark.parametrize("job", ["preview-run", "apply-plan"])
def test_credentialed_jobs_hash_only_the_trusted_redacted_preview(job: str) -> None:
    """Fix 2: the trusted redact-preview runs before hashing; the raw is shredded."""
    run = _secret_step(job)["run"]
    redact = run.index("trusted/scripts/contabo_stack.py redact-preview")
    hashed = run.index('sha256sum "${out}/preview.redacted.json"')
    assert redact < hashed
    assert '--input "${out}/preview.raw.json"' in run
    assert '--output "${out}/preview.redacted.json"' in run
    assert 'shred -u "${out}/preview.raw.json"' in run
    assert 'sha256sum "${out}/preview.raw.json"' not in run
    assert '"${out}/preview.json"' not in run


def test_saved_plan_is_encrypted_before_upload_and_decrypted_only_in_apply_run() -> (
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
    assert 'shred -u "${RUNNER_TEMP}/contabo/plan.json"' in apply_run
    for _job, step in _all_steps():
        run = step.get("run", "")
        assert "--passphrase " not in run
        assert "--passphrase=" not in run
    verify = next(s for s in _steps("apply-guard") if s.get("id") == "verify")["run"]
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
    '--config-file "${GITHUB_WORKSPACE}/head/${PROJECT_DIR}/Pulumi.${STACK}.yaml"'
)


def test_every_pulumi_preview_and_up_selects_the_same_config_file() -> None:
    """Fix 1: each preview/up carries the identical --config-file form."""
    found: list[tuple[str, str]] = []
    for job, step in _all_steps():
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


def test_apply_run_maps_the_github_token_on_the_download_step_only() -> None:
    """Fix 1: the PR-head program in apply-run never sees GH_TOKEN."""
    job = JOBS["apply-run"]
    assert "GH_TOKEN" not in job.get("env", {})
    with_token = [s for s in job["steps"] if "GH_TOKEN" in s.get("env", {})]
    assert len(with_token) == 1
    assert "gh run download" in with_token[0]["run"]
    assert "re-verify its SHA-256" in with_token[0]["name"]
    assert "GH_TOKEN" not in _secret_step("apply-run")["env"]
    for name in ("preview-run", "apply-plan"):
        assert "GH_TOKEN" not in JOBS[name].get("env", {})
        assert "GH_TOKEN" not in _secret_step(name)["env"]


def test_discover_output_is_never_uploaded_as_an_artifact() -> None:
    """L4: discover's --output file stays local to the credentialed job."""
    for job in CREDENTIALED_JOBS:
        for step in _steps(job):
            if "discover" in step.get("run", ""):
                assert "instances.json" in step["run"]
        uploads = [s for s in _steps(job) if "upload-artifact" in s.get("uses", "")]
        for upload in uploads:
            assert "instances.json" not in upload["with"]["path"]


def test_backend_url_is_built_once_and_output_by_preview(tmp_path: Path) -> None:
    """G1: both jobs call the same backend-url command; preview-run outputs it."""
    assert JOBS["preview-run"]["outputs"]["backend_url"] == (
        "${{ steps.preview.outputs.backend_url }}"
    )
    assert JOBS["apply-plan"]["outputs"]["backend_url"] == (
        "${{ steps.backend.outputs.backend_url }}"
    )
    calls = re.findall(r"contabo_stack\.py \\\s*\n\s*backend-url", WORKFLOW_TEXT)
    assert len(calls) == 2
    assert "vars.PULUMI_BACKEND_URL" not in WORKFLOW_TEXT
    assert JOBS["preview-run"]["env"]["R2_ACCOUNT_ID"] == "${{ vars.R2_ACCOUNT_ID }}"
    assert JOBS["apply-plan"]["env"]["R2_ACCOUNT_ID"] == "${{ vars.R2_ACCOUNT_ID }}"
    assert WORKFLOW_TEXT.count("${{ vars.R2_ACCOUNT_ID }}") == 2


def test_apply_plan_fails_unless_its_backend_url_matches_preview() -> None:
    """G1: a changed vars.R2_ACCOUNT_ID between preview and apply fails closed."""
    step = next(
        s
        for s in _steps("apply-plan")
        if s.get("name")
        == "Refuse up unless the backend URL still matches the reviewed preview"
    )
    assert JOBS["apply-plan"]["env"]["PREVIEW_BACKEND_URL"] == (
        "${{ needs.preview-run.outputs.backend_url }}"
    )
    assert '"${backend_url}" != "${PREVIEW_BACKEND_URL}"' in step["run"]
    assert step["id"] == "backend"
    index = _steps("apply-plan").index(step)
    first_secret = _index("apply-plan", _uses_secrets)
    assert index < first_secret


def test_up_fails_closed_without_the_r2_account_id() -> None:
    """An unset vars.R2_ACCOUNT_ID stops up before any credential, in both jobs."""
    preview_step = next(
        s
        for s in _steps("preview-run")
        if s.get("name") == "Refuse up without the durable R2 backend"
    )
    assert '[ "${ACTION}" = "up" ]' in preview_step["run"]
    assert '-z "${R2_ACCOUNT_ID}"' in preview_step["run"]
    index = _steps("preview-run").index(preview_step)
    assert index < _index("preview-run", _uses_secrets)
    plan_step = next(
        s
        for s in _steps("apply-plan")
        if s.get("name")
        == "Refuse up unless the backend URL still matches the reviewed preview"
    )
    assert '-z "${R2_ACCOUNT_ID}"' in plan_step["run"]


def test_apply_run_re_verifies_the_plan_hash_before_up() -> None:
    """H3/G1: apply-run re-checks the plan's SHA-256 right before `up --plan`."""
    steps = _steps("apply-run")
    reverify = next(s for s in steps if "re-verify its SHA-256" in s.get("name", ""))
    apply_step = next(
        s for s in steps if s.get("name") == "Apply only the re-verified saved plan"
    )
    assert steps.index(reverify) < steps.index(apply_step)
    assert JOBS["apply-run"]["env"]["PLAN_SHA256"] == (
        "${{ needs.apply-guard.outputs.plan_sha256 }}"
    )


def test_apply_run_is_gated_by_environment_and_protection_check() -> None:
    """apply-plan needs preview; apply-run runs in the environment after the guard."""
    apply_plan = JOBS["apply-plan"]
    assert apply_plan["environment"] == "${{ needs.intake.outputs.environment }}"
    assert "needs.intake.outputs.action == 'up'" in apply_plan["if"]
    assert "needs.preview-run.result == 'success'" in apply_plan["if"]
    assert "needs.preview-check.result == 'success'" in apply_plan["if"]
    assert JOBS["apply-run"]["environment"] == "${{ needs.intake.outputs.environment }}"
    protection = _index(
        "apply-plan",
        lambda s: s.get("name") == "Verify environment protection without secrets",
    )
    first_secret = _index("apply-plan", _uses_secrets)
    assert protection == 0
    assert protection < first_secret
    run = _steps("apply-plan")[protection]["run"]
    assert "repos/${GITHUB_REPOSITORY}/environments/${TARGET_ENVIRONMENT}" in run
    assert '== ["Kravalg"]' in run
    assert "prevent_self_review" in run
    assert ".can_admins_bypass == false" in run
    assert "exit 1" in run


def test_apply_plan_refuses_a_stale_head_and_uploads_only_preview_and_plan() -> None:
    """The head SHA is rechecked before any secret in apply-plan."""
    stale = _index("apply-plan", lambda s: s.get("name") == "Refuse a stale PR head")
    assert stale < _index("apply-plan", _uses_secrets)
    assert '"open false ${HEAD_SHA}"' in _steps("apply-plan")[stale]["run"]


@pytest.mark.parametrize("job", sorted(JOBS))
def test_every_job_has_a_timeout_and_no_inherited_secrets(job: str) -> None:
    """Each job sets a timeout and never inherits all secrets."""
    assert isinstance(JOBS[job]["timeout-minutes"], int)
    assert JOBS[job].get("secrets") is None
