"""Contract tests for the Contabo drift workflow and idempotence gate.

Issues 707 and 770. Static YAML assertions only: the nightly schedule, the
dispatch guard, the credential split (one credentialed read-only job, an
issue-writing job with no secret), the commands the drift workflow must never
run, and the two additive gates in ``contabo-pulumi.yml`` (the prod block in
``apply-plan`` and the ``idempotence`` job).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import contabo_drift as drift  # noqa: E402
import workflow_dispatch_inventory as inventory  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DRIFT_TEXT = (ROOT / ".github" / "workflows" / "contabo-drift.yml").read_text(
    encoding="utf-8"
)
PULUMI_TEXT = (ROOT / ".github" / "workflows" / "contabo-pulumi.yml").read_text(
    encoding="utf-8"
)
DRIFT: dict[Any, Any] = yaml.safe_load(DRIFT_TEXT)
PULUMI: dict[Any, Any] = yaml.safe_load(PULUMI_TEXT)
DRIFT_JOBS: dict[str, dict[str, Any]] = DRIFT["jobs"]
PULUMI_JOBS: dict[str, dict[str, Any]] = PULUMI["jobs"]
RERUN = (
    "(github.event_name != 'workflow_dispatch' || "
    "github.triggering_actor == github.actor)"
)
READ_TOKEN = "${{ secrets.CLOUDFLARE_R2_READ_TOKEN }}"
EDGE_TOKEN = "${{ secrets.CLOUDFLARE_EDGE_READ_TOKEN }}"
CREDENTIALED_ENV = {
    "CNTB_OAUTH2_CLIENT_ID": "${{ secrets.CONTABO_CLIENT_ID }}",
    "CNTB_OAUTH2_CLIENT_SECRET": "${{ secrets.CONTABO_CLIENT_SECRET }}",
    "CNTB_OAUTH2_USER": "${{ secrets.CONTABO_API_USER }}",
    "CNTB_OAUTH2_PASS": "${{ secrets.CONTABO_API_PASSWORD }}",
    "AWS_ACCESS_KEY_ID": "${{ secrets.R2_ACCESS_KEY_ID }}",
    "AWS_SECRET_ACCESS_KEY": "${{ secrets.R2_SECRET_ACCESS_KEY }}",
    "PULUMI_CONFIG_PASSPHRASE": "${{ secrets.PULUMI_CONFIG_PASSPHRASE }}",
    "CLOUDFLARE_API_TOKEN": READ_TOKEN,
}
DRIFT_STEP_ENV = {**CREDENTIALED_ENV, "CLOUDFLARE_EDGE_READ_TOKEN": EDGE_TOKEN}
DRIFT_STEP = "Log in, preview with refresh and analyse with credentials"
ENVIRONMENT_CHECK = "Verify the drift environment admits only the default branch"
IDEMPOTENCE_STEP = (
    "Preview again after the apply and require no changes with credentials"
)
PINNED_ACTIONS = {
    "actions/checkout@34e114876b0b11c390a56381ad16ebd13914f8d5",
    "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02",
    "actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065",
}


def _triggers() -> dict[str, Any]:
    """Return the ``on:`` mapping (PyYAML reads the bare key as True)."""
    return DRIFT.get("on", DRIFT.get(True))


def _steps(jobs: dict[str, dict[str, Any]], job: str) -> list[dict[str, Any]]:
    """Return the steps of one job."""
    return jobs[job]["steps"]


def _step(jobs: dict[str, dict[str, Any]], job: str, name: str) -> dict[str, Any]:
    """Return the one step of a job with the given name."""
    matches = [s for s in _steps(jobs, job) if s.get("name") == name]
    assert len(matches) == 1, name
    return matches[0]


def _uses_secrets(step: dict[str, Any]) -> bool:
    """Return True when a step references a repository secret."""
    return "secrets." in yaml.safe_dump(step)


# ------------------------------------------------------------- drift workflow


def test_drift_runs_nightly_and_behind_the_dispatch_guard() -> None:
    """A nightly schedule plus a guarded dispatch; every job needs the guard."""
    triggers = _triggers()
    assert set(triggers) == {"schedule", "workflow_dispatch"}
    assert re.fullmatch(r"\d+ \d+ \* \* \*", triggers["schedule"][0]["cron"])
    guard = DRIFT_JOBS["dispatch-guard"]
    assert guard["uses"] == inventory.GUARD_USES
    assert guard["with"]["allowlist"] == "Kravalg,dmytrocraft"
    assert "needs" not in guard
    assert inventory.guard_problems(DRIFT_JOBS) == []
    for name, job in DRIFT_JOBS.items():
        if name != "dispatch-guard":
            assert RERUN in job["if"], name


def test_drift_status_function_job_requires_the_guard_to_succeed() -> None:
    """An always() job must not run past a failed dispatch guard."""
    always_jobs = [n for n, j in DRIFT_JOBS.items() if "always()" in j.get("if", "")]
    assert always_jobs == ["report"]
    report = DRIFT_JOBS["report"]
    assert "dispatch-guard" in report["needs"]
    assert "needs.dispatch-guard.result == 'success'" in report["if"]


def test_drift_workflow_permissions_and_concurrency() -> None:
    """Nothing is granted at the top; the group never cancels a running check."""
    assert DRIFT["permissions"] == {}
    assert DRIFT["concurrency"]["cancel-in-progress"] is False
    assert DRIFT["concurrency"]["group"] == "contabo-drift"
    for name, job in DRIFT_JOBS.items():
        assert "concurrency" not in job, name
    assert "concurrency" not in PULUMI_JOBS["idempotence"]
    assert "contabo-apply" not in yaml.safe_dump(PULUMI_JOBS["idempotence"])
    for name, job in DRIFT_JOBS.items():
        assert isinstance(job.get("timeout-minutes", 1), int), name
        assert job.get("secrets") is None, name


def test_drift_uses_only_its_own_default_branch_environment() -> None:
    """NFR-1 as amended by issue 751: only the drift job, only contabo-<env>-drift.

    `contabo-test`/`contabo-prod` are never used (their approval would hold
    every nightly). The plain string form is the one actionlint accepts.
    """
    for name, job in DRIFT_JOBS.items():
        if name != "drift":
            assert "environment" not in job, name
    assert DRIFT_JOBS["drift"]["environment"] == (
        "contabo-${{ matrix.environment }}-drift"
    )
    assert len(re.findall(r"^\s*environment:", DRIFT_TEXT, re.M)) == 1
    code = "\n".join(
        line for line in DRIFT_TEXT.splitlines() if not line.lstrip().startswith("#")
    )
    assert not re.search(r"contabo-(test|prod)\b(?!-drift)", code)


def test_drift_verifies_the_environment_branch_policy_before_any_secret() -> None:
    """The leg fails unless its environment admits only the default branch."""
    steps = _steps(DRIFT_JOBS, "drift")
    check = _step(DRIFT_JOBS, "drift", ENVIRONMENT_CHECK)
    assert check["env"] == {
        "GH_TOKEN": "${{ github.token }}",
        "DEFAULT_BRANCH": "${{ github.event.repository.default_branch }}",
    }
    assert not _uses_secrets(check)
    run = check["run"]
    for fragment in (
        'name="contabo-${TARGET_ENVIRONMENT}-drift"',
        'environments/${name}"',
        "environments/${name}/deployment-branch-policies",
        '"protected_branches": false, "custom_branch_policies": true',
        ".can_admins_bypass == false",
        '[{name: $branch, type: "branch"}]',
        "::error::",
        "exit 1",
    ):
        assert fragment in run, fragment
    secret_index = next(i for i, s in enumerate(steps) if _uses_secrets(s))
    assert steps.index(check) < secret_index


def test_drift_job_is_read_only_and_matrix_comes_from_the_scope_job() -> None:
    """The credentialed job holds contents: read and the scope map matrix."""
    job = DRIFT_JOBS["drift"]
    assert job["permissions"] == {"actions": "read", "contents": "read"}
    assert job["strategy"]["fail-fast"] is False
    assert job["strategy"]["matrix"] == "${{ fromJSON(needs.scope.outputs.matrix) }}"
    assert DRIFT_JOBS["scope"]["outputs"]["matrix"] == (
        "${{ steps.matrix.outputs.matrix }}"
    )
    scope_run = "\n".join(s.get("run", "") for s in _steps(DRIFT_JOBS, "scope"))
    assert "scripts/contabo_drift.py matrix" in scope_run
    assert set(job["needs"]) == {"dispatch-guard", "scope"}
    assert drift.build_matrix()["include"]


def test_drift_secrets_are_on_one_step_and_the_cloudflare_token_is_the_read_one() -> (
    None
):
    """Only the one credentialed step maps secrets: the R2 read and edge read tokens."""
    owners = [
        (job, step.get("name"))
        for job, steps in ((n, j.get("steps", [])) for n, j in DRIFT_JOBS.items())
        for step in steps
        if _uses_secrets(step)
    ]
    assert owners == [("drift", DRIFT_STEP)]
    step = _step(DRIFT_JOBS, "drift", DRIFT_STEP)
    assert step["env"] == DRIFT_STEP_ENV
    assert set(step) <= {"name", "id", "env", "run"}
    assert DRIFT_TEXT.count("CLOUDFLARE_R2_READ_TOKEN") == 1
    assert DRIFT_TEXT.count("secrets.CLOUDFLARE_EDGE_READ_TOKEN") == 1
    assert "CLOUDFLARE_R2_ADMIN_TOKEN" not in DRIFT_TEXT
    assert "CLOUDFLARE_CLUSTERS_ADMIN_TOKEN" not in DRIFT_TEXT
    for job in DRIFT_JOBS.values():
        assert "secrets." not in yaml.safe_dump(job.get("env", {}))
        assert "secrets." not in yaml.safe_dump(job.get("outputs", {}))


def test_drift_never_writes_state_or_infrastructure() -> None:
    """No up, writing refresh, import, stack init, destroy or reinstall."""
    forbidden = [
        r"--non-interactive up\b",
        r"\bpulumi\b[^\n]*\bup\b",
        r"refresh --yes",
        r"\bpulumi\b[^\n]*\brefresh\b",
        r"stack init",
        r"\bimport\b",
        r"\bdestroy\b",
        r"--yes\b",
        r"contabo_reinstall",
        r"--save-plan",
        r"\bgpg\b",
    ]
    runs = "\n".join(
        step.get("run", "")
        for job in DRIFT_JOBS.values()
        for step in job.get("steps", [])
    )
    for pattern in forbidden:
        assert not re.search(pattern, runs), pattern
    assert "stack select" in runs
    assert re.search(r"preview .*--refresh --expect-no-changes --json", runs, re.S)
    assert "--show-sames" in runs
    assert "pulumi -C" in runs
    assert "shred -u" in runs
    run = _step(DRIFT_JOBS, "drift", DRIFT_STEP)["run"]
    assert "--config-file" in run
    assert 'Pulumi.${STACK}.yaml"' in run
    assert run.index("stack select") < run.index("preview")
    assert run.index("preview") < run.index("contabo_drift.py analyse")
    assert run.index("contabo_drift.py analyse") < run.index("shred -u")


def test_drift_refuses_an_unset_backend_before_any_secret() -> None:
    """An unset vars.R2_ACCOUNT_ID fails loudly and early."""
    steps = _steps(DRIFT_JOBS, "drift")
    refuse = _step(
        DRIFT_JOBS, "drift", "Refuse the drift check without the durable R2 backend"
    )
    assert "::error::" in refuse["run"]
    assert '-z "${R2_ACCOUNT_ID}"' in refuse["run"]
    secret_index = next(i for i, s in enumerate(steps) if _uses_secrets(s))
    assert steps.index(refuse) < secret_index
    assert DRIFT_JOBS["drift"]["env"]["R2_ACCOUNT_ID"] == "${{ vars.R2_ACCOUNT_ID }}"
    pulumi_install = _step(
        DRIFT_JOBS, "drift", "Generate the bridged contabo SDK from the exact pin"
    )
    assert "pulumi -C" in pulumi_install["run"]
    assert "install" in pulumi_install["run"]


def test_drift_checks_out_only_the_default_branch_without_credentials() -> None:
    """NFR-2: every job checks out the default branch, never the dispatched ref."""
    for name in ("scope", "gap", "drift", "report"):
        checkouts = [
            s for s in _steps(DRIFT_JOBS, name) if "checkout" in s.get("uses", "")
        ]
        assert len(checkouts) == 1, name
        assert checkouts[0]["with"]["ref"] == (
            "${{ github.event.repository.default_branch }}"
        )
        assert checkouts[0]["with"]["persist-credentials"] is False


def test_drift_actions_are_pinned_and_scripts_take_no_expressions() -> None:
    """Reviewed SHAs only; untrusted values reach shells only through env."""
    uses = {
        step["uses"]
        for job in DRIFT_JOBS.values()
        for step in job.get("steps", [])
        if "uses" in step
    }
    assert uses == PINNED_ACTIONS
    for job in DRIFT_JOBS.values():
        for step in job.get("steps", []):
            assert "${{" not in step.get("run", ""), step.get("name")
    assert DRIFT_JOBS["drift"]["steps"][-1]["with"]["name"].startswith(
        "contabo-drift-report-"
    )


def test_report_and_gap_jobs_hold_no_secret_and_the_right_scopes() -> None:
    """Issue writes happen without any secret; the gap job only reads."""
    report = DRIFT_JOBS["report"]
    assert report["permissions"] == {
        "actions": "read",
        "contents": "read",
        "issues": "write",
    }
    assert "secrets." not in yaml.safe_dump(report)
    assert DRIFT_JOBS["gap"]["permissions"] == {"actions": "read", "contents": "read"}
    assert "secrets." not in yaml.safe_dump(DRIFT_JOBS["gap"])
    assert DRIFT_JOBS["scope"]["permissions"] == {"contents": "read"}
    for name in ("scope", "gap"):
        assert "issues" not in DRIFT_JOBS[name]["permissions"]
    assert "issues" not in DRIFT_JOBS["drift"]["permissions"]


def test_report_job_manages_the_labelled_issues() -> None:
    """One issue per environment and one for a gap, with fixed labels."""
    run = _step(
        DRIFT_JOBS,
        "report",
        "Open, update or close one issue per environment and for a gap",
    )["run"]
    for fragment in (
        "gh label create",
        "--force",
        "Contabo drift: stack ${environment}",
        'label="contabo-drift-${environment}"',
        "--label contabo-drift",
        "contabo-drift-gap",
        "gh issue comment",
        "gh issue create",
        "gh issue close",
        "--body-file",
        "scripts/contabo_drift.py",
        "issue-body",
        "${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID}",
        'exit "${bad}"',
    ):
        assert fragment in run, fragment
    assert " analyse " in run  # a missing report becomes a failed report
    assert "DRIFT_RESULT: ${{ needs.drift.result }}" in DRIFT_TEXT


def test_gap_job_uses_the_helper_and_fails_on_refusal() -> None:
    """FR-7: the previous scheduled run is read with the workflow token."""
    step = _step(
        DRIFT_JOBS,
        "gap",
        "Look for a missing, late, cancelled or skipped previous run",
    )
    assert step["env"] == {"GH_TOKEN": "${{ github.token }}"}
    run = step["run"]
    assert "event=schedule" in run
    assert "contabo_drift.py gap" in run
    assert '--current-run-id "${GITHUB_RUN_ID}"' in run
    assert "--max-gap-hours" in run


# ----------------------------------------------------- contabo-pulumi additions


def test_apply_plan_blocks_prod_on_a_test_drift_issue_before_any_secret() -> None:
    """FR-5: the check is credential-free and precedes every secret step."""
    steps = _steps(PULUMI_JOBS, "apply-plan")
    block = _step(
        PULUMI_JOBS, "apply-plan", "Refuse a prod up while a test drift issue is open"
    )
    run = block["run"]
    assert '"${TARGET_ENVIRONMENT}" = "prod"' in run
    assert "--label contabo-drift-test" in run
    assert "--json number,labels,state" in run
    assert "contabo_drift.py prod-block" in run
    assert "secrets." not in yaml.safe_dump(block)
    first_secret = next(i for i, s in enumerate(steps) if _uses_secrets(s))
    sync = next(i for i, s in enumerate(steps) if "uv sync" in s.get("run", ""))
    stale = next(
        i for i, s in enumerate(steps) if s.get("name") == "Refuse a stale PR head"
    )
    assert stale < sync < steps.index(block) < first_secret
    assert PULUMI_JOBS["apply-plan"]["permissions"]["issues"] == "write"
    assert drift.TEST_DRIFT_LABEL == "contabo-drift-test"


def test_idempotence_job_is_read_only_ungated_and_after_reinstall_run() -> None:
    """FR-6: read token, no environment, after apply-run and the reinstall."""
    job = PULUMI_JOBS["idempotence"]
    assert "environment" not in job
    assert job["permissions"] == {"contents": "read"}
    assert job["needs"] == [
        "dispatch-guard",
        "verify",
        "apply-plan",
        "apply-run",
        "reinstall-run",
    ]
    assert "always()" in job["if"]
    assert "needs.dispatch-guard.result == 'success'" in job["if"]
    assert "needs.apply-run.result == 'success'" in job["if"]
    assert "needs.reinstall-run.result == 'success'" in job["if"]
    assert "needs.reinstall-run.result == 'skipped'" in job["if"]
    assert RERUN in job["if"]
    assert isinstance(job["timeout-minutes"], int)
    keys = list(PULUMI_JOBS)
    assert keys.index("reinstall-run") < keys.index("idempotence")
    step = _step(PULUMI_JOBS, "idempotence", IDEMPOTENCE_STEP)
    assert step["env"] == CREDENTIALED_ENV
    assert set(step) <= {"name", "id", "env", "run"}
    assert "CLOUDFLARE_R2_ADMIN_TOKEN" not in yaml.safe_dump(job)
    owners = [s["name"] for s in job["steps"] if _uses_secrets(s)]
    assert owners == [IDEMPOTENCE_STEP]


def test_idempotence_previews_the_planned_backend_and_requires_no_changes() -> None:
    """Same backend as the plan, no refresh, no exclude, expect-no-changes."""
    job = PULUMI_JOBS["idempotence"]
    assert job["env"]["BACKEND_URL"] == "${{ needs.apply-plan.outputs.backend_url }}"
    refuse = _step(
        PULUMI_JOBS,
        "idempotence",
        "Refuse unless the planned backend is still authorized",
    )
    assert '-z "${R2_ACCOUNT_ID}"' in refuse["run"]
    assert '"${current_url}" != "${BACKEND_URL}"' in refuse["run"]
    steps = job["steps"]
    secret_index = next(i for i, s in enumerate(steps) if _uses_secrets(s))
    assert steps.index(refuse) < secret_index
    run = _step(PULUMI_JOBS, "idempotence", IDEMPOTENCE_STEP)["run"]
    assert 'pulumi login "${BACKEND_URL}"' in run
    assert "stack init" not in run
    assert "--expect-no-changes --json --show-sames" in run
    assert "--refresh" not in run
    assert "--exclude" not in run
    assert (
        '--config-file "${GITHUB_WORKSPACE}/${PROJECT_DIR}/Pulumi.${STACK}.yaml"' in run
    )
    assert run.index("stack select") < run.index("preview")
    assert run.index("preview") < run.index("contabo_drift.py analyse")
    assert run.index("contabo_drift.py analyse") < run.index("shred -u")
    assert 'exit "${analyse_status}"' in run
    commands = [line for line in run.splitlines() if "::error::" not in line]
    for forbidden in (" up ", "--yes", "--save-plan", "reinstall"):
        assert forbidden not in "\n".join(commands)
    assert "another PR ran an up" in run
    upload = job["steps"][-1]
    assert upload["if"] == "always()"
    assert upload["with"]["path"].endswith(".report.json")


def test_apply_report_includes_the_idempotence_result() -> None:
    """The apply comment names the idempotence result."""
    job = PULUMI_JOBS["apply-report"]
    assert "idempotence" in job["needs"]
    step = _steps(PULUMI_JOBS, "apply-report")[0]
    assert step["env"]["IDEMPOTENCE_RESULT"] == "${{ needs.idempotence.result }}"
    assert "idempotence=${IDEMPOTENCE_RESULT}" in step["run"]


def test_drift_leg_writes_a_failed_placeholder_before_anything_else() -> None:
    """A leg that dies early reports failed; the upload must find a file."""
    steps = _steps(DRIFT_JOBS, "drift")
    placeholder = steps[0]
    assert placeholder["name"] == "Write a failed placeholder report"
    assert "secrets." not in yaml.safe_dump(placeholder)
    run = placeholder["run"]
    assert '"${RUNNER_TEMP}/contabo-drift/${TARGET_ENVIRONMENT}.report.json"' in run
    assert 'status: "failed"' in run
    assert "pulumi_status: null" in run
    checkout = next(i for i, s in enumerate(steps) if "checkout" in s.get("uses", ""))
    secret = next(i for i, s in enumerate(steps) if _uses_secrets(s))
    assert 0 < checkout < secret
    upload = steps[-1]
    assert upload["with"]["if-no-files-found"] == "error"
    assert upload["with"]["name"].endswith("-${{ github.run_attempt }}")


def test_report_downloads_only_the_current_attempts_artifact_and_calls_matrix() -> None:
    """No stale attempt is read, and a failed scope job still raises issues."""
    run = _step(
        DRIFT_JOBS,
        "report",
        "Open, update or close one issue per environment and for a gap",
    )["run"]
    assert '--name "contabo-drift-report-${environment}-${GITHUB_RUN_ATTEMPT}"' in run
    assert "--pattern" not in run
    assert "sort -V" not in run
    assert '"${helper[@]}" matrix' in run
    assert "needs.scope.outputs.matrix" not in DRIFT_TEXT.split("report:", 1)[1]
    assert "contabo-drift-pending" in run
    assert "Contabo state differs from main: stack ${environment}" in run
    scope = "\n".join(s.get("run", "") for s in _steps(DRIFT_JOBS, "scope"))
    assert 'matrix="$(.venv/bin/python scripts/contabo_drift.py matrix)"' in scope
    assert DRIFT_JOBS["report"]["needs"] == [
        "dispatch-guard",
        "scope",
        "gap",
        "drift",
    ]


def test_report_job_keeps_going_after_one_failed_environment() -> None:
    """A transient gh failure sets bad=1 and the loop and gap handling continue."""
    run = _step(
        DRIFT_JOBS,
        "report",
        "Open, update or close one issue per environment and for a gap",
    )["run"]
    assert "handle_environment()" in run
    assert "handle_gap()" in run
    assert 'if handle_environment "${environment}"; then :; else' in run
    assert "if handle_gap; then :; else" in run
    assert run.count("|| return 1") >= 10
    assert run.rstrip().endswith('exit "${bad}"')
    assert run.index("handle_gap;") > run.index("done 3<<<")


def test_drift_preview_excludes_unreadable_cloudflare_types() -> None:
    """The nightly refresh passes the helper's exclude patterns."""
    run = _step(DRIFT_JOBS, "drift", DRIFT_STEP)["run"]
    assert "scripts/contabo_drift.py refresh-excludes" in run
    assert '--show-sames "${excludes[@]}"' in run
    assert 'if [ "${#excludes[@]}" -eq 0 ] || [ "${#targets[@]}" -eq 0 ]; then' in run
    assert run.index("refresh-excludes") < run.index("--refresh")


def test_drift_edge_pass_targets_the_edge_types_with_only_the_edge_token() -> None:
    """Issue 751: the edge pass refreshes and plans only the edge types.

    Each Pulumi process sees one Cloudflare token: the edge token is unset
    from the exported environment before any Pulumi command and passed only
    to the edge pass and the scrubbing analysis. A missing token fails closed.
    """
    run = _step(DRIFT_JOBS, "drift", DRIFT_STEP)["run"]
    assert "scripts/contabo_drift.py edge-targets" in run
    assert 'targets+=(--target "${pattern}")' in run
    missing = run.index('if [ -z "${CLOUDFLARE_EDGE_READ_TOKEN:-}" ]; then')
    unset = run.index("unset CLOUDFLARE_EDGE_READ_TOKEN")
    login = run.index("pulumi login")
    assert missing < unset < login
    r2_pass = run.index('--show-sames "${excludes[@]}"')
    edge_pass = run.index('--show-sames "${targets[@]}"')
    analyse = run.index("contabo_drift.py analyse")
    assert r2_pass < edge_pass < analyse
    edge_block = run[run.index('CLOUDFLARE_API_TOKEN="${edge_token}"') : analyse]
    assert "--refresh --expect-no-changes --json" in edge_block
    assert (
        '> "${out}/edge.raw.json" 2> "${out}/edge.stderr" || edge_status=$?'
        in edge_block
    )
    assert "--exclude" not in run[edge_pass - 200 : edge_pass + 40]
    assert run.count('CLOUDFLARE_API_TOKEN="${edge_token}"') == 1
    assert run.count('CLOUDFLARE_EDGE_READ_TOKEN="${edge_token}"') == 1
    assert '--preview "${out}/preview.raw.json" --pulumi-status "${r2_status}"' in run
    assert '--preview "${out}/edge.raw.json" --pulumi-status "${edge_status}"' in run
    assert (
        'shred -u "${out}/preview.raw.json" "${out}/edge.raw.json" \\\n'
        '  "${out}/preview.stderr" "${out}/edge.stderr"'
    ) in run


def test_only_the_nightly_passes_the_equivalence_flag_and_stderr() -> None:
    """The nightly proves its exits from stderr; idempotence stays strict."""
    run = _step(DRIFT_JOBS, "drift", DRIFT_STEP)["run"]
    assert "contabo_drift.py analyse --nightly-equivalence" in run
    assert run.count("--nightly-equivalence") == 1
    assert '> "${out}/preview.raw.json" 2> "${out}/preview.stderr"' in run
    assert '--pulumi-stderr "${out}/preview.stderr"' in run
    assert '--pulumi-stderr "${out}/edge.stderr"' in run
    assert (
        run.index('--pulumi-status "${r2_status}"')
        < run.index('--pulumi-stderr "${out}/preview.stderr"')
        < run.index('--pulumi-status "${edge_status}"')
    )
    assert 'cat "${out}/preview.stderr" >&2' in run
    assert 'cat "${out}/edge.stderr" >&2' in run
    idempotence = _step(PULUMI_JOBS, "idempotence", IDEMPOTENCE_STEP)["run"]
    assert "contabo_drift.py analyse" in idempotence
    assert "--nightly-equivalence" not in idempotence
    assert "--nightly-equivalence" not in yaml.safe_dump(PULUMI_JOBS)
