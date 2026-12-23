"""Structural tests for the AI-safe CI/CD guardrail layer.

These checks intentionally mirror the workflow structure closely. Update them
alongside the guarded workflows when job names, step
ordering, or `if` expressions change.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS_DIR = PROJECT_ROOT / ".github" / "workflows"
ACTIONLINT_CONFIG = PROJECT_ROOT / ".github" / "actionlint.yaml"
GUARDRAILS_DOC = PROJECT_ROOT / "docs" / "ci-guardrails.md"
PREVIEW_SCRIPT = PROJECT_ROOT / "scripts" / "run_pulumi_preview.py"
PREVIEW_SUMMARY_SCRIPT = PROJECT_ROOT / "scripts" / "publish_pulumi_preview_summary.py"
DRIFT_SCRIPT = PROJECT_ROOT / "scripts" / "run_pulumi_drift_check.py"
GITLEAKS_CONFIG = PROJECT_ROOT / ".gitleaks.toml"
ACTION_SHA_REF = re.compile(r"^[^@]+@[0-9a-f]{40}$")


def _workflow(name: str) -> dict:
    """Load a workflow YAML file from disk."""
    return yaml.safe_load((WORKFLOWS_DIR / name).read_text(encoding="utf-8"))


def _triggers(workflow: dict) -> dict:
    """Normalize the GitHub Actions `on` key when YAML parses it as a boolean."""
    return workflow.get("on", workflow.get(True, {}))


def test_security_scan_workflow_runs_repo_make_targets() -> None:
    """Keep the security-scan workflow easy to reproduce locally."""
    workflow = _workflow("pr-checks.yml")
    jobs = workflow["jobs"]

    assert jobs["secrets"]["timeout-minutes"] == 10
    assert jobs["dependency_audit"]["timeout-minutes"] == 15
    assert jobs["actionlint"]["timeout-minutes"] == 10
    secrets_steps = jobs["secrets"]["steps"]
    checkout = next(
        step for step in secrets_steps if "actions/checkout@" in step.get("uses", "")
    )
    assert checkout["with"]["persist-credentials"] is False
    assert checkout["with"]["fetch-depth"] == 0
    assert checkout["with"]["ref"] == (
        "${{ github.event.pull_request.head.sha || github.sha }}"
    )
    scan = next(
        step for step in secrets_steps if step.get("run") == "make test-secrets"
    )
    assert scan["env"]["GITLEAKS_LOG_OPTS"] == (
        "${{ github.event_name == 'pull_request' && "
        "format('--diff-merges=separate {0}..{1}', "
        "github.event.pull_request.base.sha, "
        "github.event.pull_request.head.sha) || '-1' }}"
    )
    assert any(
        step.get("run") == "make test-deps-security"
        for step in jobs["dependency_audit"]["steps"]
    )
    assert any(
        step.get("run") == "make test-actionlint"
        for step in jobs["actionlint"]["steps"]
    )


def test_codeql_workflow_covers_python_and_github_actions() -> None:
    """Require GitHub-native code scanning for both Python and workflow code."""
    workflow = _workflow("codeql.yml")
    matrix_languages = workflow["jobs"]["analyze"]["strategy"]["matrix"]["language"]
    uses_steps = [
        step.get("uses")
        for step in workflow["jobs"]["analyze"]["steps"]
        if step.get("uses")
    ]

    assert workflow["permissions"] == {
        "actions": "read",
        "contents": "read",
        "security-events": "write",
    }
    assert workflow["concurrency"] == {
        "group": (
            "${{ github.workflow }}-"
            "${{ github.event.pull_request.number || github.ref }}"
        ),
        "cancel-in-progress": True,
    }
    assert "concurrency" not in workflow["jobs"]["analyze"]
    assert matrix_languages == ["python", "actions"]
    assert any("github/codeql-action/init@" in uses for uses in uses_steps)
    assert any("github/codeql-action/analyze@" in uses for uses in uses_steps)


def test_well_architected_data_workflow_is_unprivileged_and_advisory() -> None:
    """PR data checks cannot impersonate the protected App evidence result."""
    workflow = _workflow("well-architected-evidence.yml")
    triggers = _triggers(workflow)
    assert set(triggers) == {"pull_request", "push", "schedule", "workflow_dispatch"}
    assert triggers["push"]["branches"] == ["main"]
    assert set(workflow["jobs"]) == {"changes", "dispatch-guard", "evidence_data"}
    assert workflow["permissions"] == {"contents": "read"}
    changes = workflow["jobs"]["changes"]
    assert changes["name"] == "Detect changes"
    assert changes["permissions"] == {"contents": "read"}
    assert workflow["jobs"]["evidence_data"]["if"] == (
        "!cancelled()"
        " && needs.dispatch-guard.result == 'success'"
        " && (github.event_name != 'workflow_dispatch'"
        " || github.triggering_actor == github.actor)"
        " && (needs.changes.result != 'success'"
        " || needs.changes.outputs.evidence == 'true')"
    )
    job = workflow["jobs"]["evidence_data"]
    assert job["name"] == "Well-Architected Data Validation (Advisory)"
    assert job["permissions"] == {"contents": "read"}
    assert "environment" not in job
    steps = job["steps"]
    checkout = next(
        step for step in steps if step.get("uses", "").startswith("actions/checkout@")
    )
    assert checkout["with"]["persist-credentials"] is False
    commands = "\n".join(step.get("run", "") for step in steps)
    assert 'env -i HOME="$HOME" PATH="$PATH"' in commands
    assert "tests/unit/test_well_architected_evidence_data.py" in commands
    assert "--no-cov" in commands
    assert "does not grant Well-Architected acceptance" in commands
    assert "env" not in workflow and "env" not in job
    for step in steps:
        assert "env" not in step
        assert not step.get("uses", "").startswith(
            ("aws-actions/", "./", "VilnaCRM-Org/")
        )
    text = str(workflow)
    for credential in (
        "secrets.",
        "github.token",
        "id-token",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "AWS_",
    ):
        assert credential not in text
    assert "Test Account Evidence" not in {
        item["name"] for item in workflow["jobs"].values()
    }
    config = yaml.safe_load(ACTIONLINT_CONFIG.read_text())
    assert ".github/workflows/well-architected-evidence.yml" not in config.get(
        "paths", {}
    )


def test_new_guardrail_scripts_and_configs_are_present() -> None:
    """Keep the repo-local building blocks for CI guardrails discoverable."""
    preview_text = PREVIEW_SCRIPT.read_text(encoding="utf-8")
    preview_summary_text = PREVIEW_SUMMARY_SCRIPT.read_text(encoding="utf-8")
    drift_text = DRIFT_SCRIPT.read_text(encoding="utf-8")
    dockerfile_text = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert GITLEAKS_CONFIG.exists()  # nosec B101
    assert PREVIEW_SUMMARY_SCRIPT.exists()  # nosec B101
    assert "gh auth token" not in preview_text  # nosec B101
    assert '"pulumi"' in preview_text  # nosec B101
    assert '"-C"' in preview_text  # nosec B101
    assert '"login"' in preview_text  # nosec B101
    assert '"--non-interactive"' in preview_text  # nosec B101
    assert "PULUMI_REQUIRE_SHARED_BACKEND" in preview_summary_text  # nosec B101
    assert '"make", "test-preview"' in preview_summary_text  # nosec B101
    assert "GITHUB_STEP_SUMMARY" in preview_summary_text  # nosec B101
    assert '"preview"' in preview_text  # nosec B101
    assert '"--stack"' in preview_text  # nosec B101
    assert '"summarize"' in preview_text  # nosec B101
    assert '"login"' in drift_text  # nosec B101
    assert "PULUMI_DIR '" in drift_text  # nosec B101
    assert "does not exist" in drift_text  # nosec B101
    assert "Checking drift for stack" in drift_text  # nosec B101
    assert "expect-no-changes" in drift_text  # nosec B101
    assert "ARG TARGETARCH=amd64" not in dockerfile_text  # nosec B101
    assert "actionlint" in dockerfile_text  # nosec B101
    assert "gitleaks" in dockerfile_text  # nosec B101


def test_guardrail_docs_are_indexed_from_root_docs() -> None:
    """Require operator docs for the new CI safety layer."""
    docs_index = (PROJECT_ROOT / "docs" / "README.md").read_text(encoding="utf-8")
    root_readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    content = GUARDRAILS_DOC.read_text(encoding="utf-8")

    assert GUARDRAILS_DOC.exists()  # nosec B101
    assert "ci-guardrails.md" in docs_index  # nosec B101
    assert "docs/ci-guardrails.md" in root_readme  # nosec B101
    assert "AWS_PREVIEW_ROLE_ARN" in content  # nosec B101
    assert "prod-preview" in content  # nosec B101
    assert "required reviewers" in content  # nosec B101
    assert "label cannot authorize an override" in content  # nosec B101
    assert "CodeQL" in content  # nosec B101
    assert "Gitleaks" in content  # nosec B101


def test_new_workflows_keep_actions_pinned_to_full_shas() -> None:
    """Avoid drifting back to mutable action tags in the new workflows."""
    for workflow_name in (
        "pr-checks.yml",
        "pr-heavy.yml",
        "codeql.yml",
        "scorecard.yml",
        "well-architected-evidence.yml",
    ):
        workflow = _workflow(workflow_name)
        for job in workflow["jobs"].values():
            for step in job.get("steps", []):
                uses = step.get("uses")
                if uses is None:
                    continue
                if uses.startswith("./"):
                    continue
                assert ACTION_SHA_REF.match(uses), (
                    f"{workflow_name} must pin `{uses}` to a full commit SHA"
                )


def test_scorecard_workflow_is_scheduled_and_guarded() -> None:
    """Keep the OpenSSF Scorecard workflow scheduled and dispatch-guarded."""
    workflow = _workflow("scorecard.yml")
    jobs = workflow["jobs"]
    triggers = _triggers(workflow)
    scorecard_uses = [
        step.get("uses") for step in jobs["scorecard"]["steps"] if step.get("uses")
    ]

    assert "schedule" in triggers  # nosec B101
    assert "workflow_dispatch" in triggers  # nosec B101
    assert workflow["concurrency"]["cancel-in-progress"] is False  # nosec B101
    assert "dispatch-guard" in jobs["scorecard"]["needs"]  # nosec B101
    assert any("ossf/scorecard-action@" in uses for uses in scorecard_uses)  # nosec B101
    # v2.4.0 pulls its image from a registry that no longer serves it.
    assert (  # nosec B101
        "ossf/scorecard-action@62b2cac7ed8198b15735ed49ab1e5cf35480ba46"
        not in scorecard_uses
    )
    # The OpenSSF API refuses published results of a workflow that breaks these rules.
    for scope in (workflow, jobs["scorecard"]):
        assert not {"env", "defaults"} & set(scope)  # nosec B101
    assert all("run" not in step for step in jobs["scorecard"]["steps"])  # nosec B101
    assert workflow["permissions"] == {"contents": "read"}  # nosec B101
    assert any("upload-sarif@" in uses for uses in scorecard_uses)  # nosec B101
