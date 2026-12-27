"""Contract tests for the informational k3d edge harness workflow (issue #623)."""

import re
from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = PROJECT_ROOT / ".github" / "workflows" / "k8s-edge-spike.yml"
MAKEFILE = PROJECT_ROOT / "Makefile"
DOCS_DIR = PROJECT_ROOT / "docs"
ACTION_SHA_REF = re.compile(r"^[^@]+@[0-9a-f]{40}$")
BATTERY_TARGETS = ("test", "test-battery", "ci", "ci-pr")
ALERT_PATH = PROJECT_ROOT / ".github" / "workflows" / "nightly-failure-alert.yml"


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))


def _steps() -> list[dict]:
    return _workflow()["jobs"]["k8s_edge_spike"]["steps"]


def _step(prefix: str) -> dict:
    return next(step for step in _steps() if step.get("uses", "").startswith(prefix))


def _run_text() -> str:
    return "\n".join(step.get("run", "") for step in _steps())


def _recipe(target: str) -> str:
    """Return the recipe lines of one Makefile target."""
    makefile = MAKEFILE.read_text(encoding="utf-8")
    match = re.search(
        rf"^{re.escape(target)}:[^\n]*\n((?:\t[^\n]*\n)*)", makefile, re.MULTILINE
    )
    assert match is not None, f"Makefile target {target} not found"
    return match.group(1)


def test_edge_spike_workflow_runs_nightly_and_on_demand_only() -> None:
    triggers = _workflow().get("on", _workflow().get(True))

    assert set(triggers) == {"schedule", "workflow_dispatch"}
    assert len(triggers["schedule"]) == 1
    assert re.fullmatch(r"\d+ \d+ \* \* \*", triggers["schedule"][0]["cron"])


def test_edge_spike_dispatch_is_guarded_like_the_other_dispatch_workflows() -> None:
    jobs = _workflow()["jobs"]
    guard = jobs["dispatch-guard"]

    assert guard["uses"] == "./.github/workflows/dispatch-guard.yml"
    assert guard["permissions"] == {}
    assert jobs["k8s_edge_spike"]["needs"] == "dispatch-guard"
    assert "github.triggering_actor == github.actor" in jobs["k8s_edge_spike"]["if"]


def test_failed_scheduled_edge_spike_runs_open_an_issue() -> None:
    alert = yaml.safe_load(ALERT_PATH.read_text(encoding="utf-8"))
    triggers = alert.get("on", alert.get(True))
    job = alert["jobs"]["alert"]

    assert triggers["workflow_run"]["workflows"] == [
        "Edge Spike (k3d)",
        "Canary E2E (k3d)",
        "R2 Backup Inventory",
        "Cloudflare Audit",
        "Platform Registers",
        "Release PR",
        "Promote",
        "Cross-service E2E",
        "Deploy Status",
        "Runner Minutes",
        "Experiments Registry",
        "Shadow Token Rotation",
        "Nightly Clusters",
    ]
    assert alert["permissions"] == {}
    assert job["permissions"] == {"issues": "write"}
    run = "github.event.workflow_run"
    release = ".github/workflows/release-pr.yml"
    promote = ".github/workflows/promote.yml"
    # A run-name replaces the name of a run, so the condition uses the path.
    # A newer waiting run cancels an older one of the release workflows every day.
    assert " ".join(job["if"].split()) == (
        f"""(contains(fromJSON('["failure", "timed_out"]'), {run}.conclusion) """
        f"|| ({run}.conclusion == 'cancelled' "
        f"""&& !contains(fromJSON('["{release}", "{promote}"]'), {run}.path))) """
        f"&& ({run}.event == 'schedule' "
        f"|| ({run}.event == 'workflow_run' && {run}.path == '{promote}'))"
    )
    for path in ("release-pr.yml", "promote.yml"):
        watched = yaml.safe_load((ALERT_PATH.parent / path).read_text(encoding="utf-8"))
        assert watched["name"] in triggers["workflow_run"]["workflows"]
    text = ALERT_PATH.read_text(encoding="utf-8")
    assert "actions/checkout" not in text
    assert "gh issue create" in text and "gh issue comment" in text
    # An issue that somebody else opened with the same title is never reused.
    assert '--author "app/github-actions"' in text
    assert _workflow()["name"] == "Edge Spike (k3d)"


def test_edge_spike_workflow_keeps_the_hardened_workflow_contract() -> None:
    workflow = _workflow()
    job = workflow["jobs"]["k8s_edge_spike"]

    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["defaults"]["run"]["shell"] == "bash"
    assert workflow["concurrency"]["cancel-in-progress"] is True
    assert "${{ github.workflow }}" in workflow["concurrency"]["group"]
    assert list(workflow["jobs"]) == ["dispatch-guard", "k8s_edge_spike"]
    assert job["timeout-minutes"] == 45
    assert "permissions" not in job
    assert "environment" not in job
    checkout = _step("actions/checkout@")["with"]
    assert checkout["persist-credentials"] is False
    # the default checkout is github.sha, the SHA the report records
    assert "ref" not in checkout
    assert job["env"]["EDGE_SPIKE_COMMIT_SHA"] == "${{ github.sha }}"
    for step in _steps():
        if "uses" in step:
            assert ACTION_SHA_REF.match(step["uses"]), step["uses"]


def test_edge_spike_workflow_uses_no_cloud_credentials_or_secrets() -> None:
    text = WORKFLOW_PATH.read_text(encoding="utf-8")

    for forbidden in (
        "secrets.",
        "vars.",
        "AWS_",
        "aws-actions/",
        "load-aws-ci-env",
        "id-token",
        "GITHUB_TOKEN",
        "github.token",
    ):
        assert forbidden not in text, forbidden


def test_edge_spike_workflow_installs_verified_k3d_and_uploads_report() -> None:
    run_text = _run_text()
    upload = _step("actions/upload-artifact@")

    assert "tests/k3d/edge-spike/versions.json" in run_text
    assert 'tools["k3d"]' in run_text
    assert "sha256sum --check --strict" in run_text
    assert "https://github.com/k3d-io/k3d/releases/download/" in run_text
    assert "--proto-redir '=https'" in run_text
    assert "kubectl version --client" in run_text
    assert "helm version" in run_text
    assert "make test-edge-spike" in run_text
    assert "make start" not in run_text
    assert upload["if"] == "always()"
    assert upload["with"]["path"] == ".artifacts/edge-spike"
    assert upload["with"]["retention-days"] == 30


def test_edge_spike_workflow_installs_pinned_kubectl_and_helm_strictly() -> None:
    run_text = _run_text()
    env = _workflow()["jobs"]["k8s_edge_spike"]["env"]

    assert '["tools"]' in run_text and 'tools["kubectl"]' in run_text
    assert 'tools["helm"]' in run_text
    assert run_text.count("| sha256sum --check --strict -") == 3
    for name in ("kubectl", "helm.tar.gz"):
        assert f'"${{RUNNER_TEMP}}/{name}"' in run_text
    assert 'install -m 0755 "${RUNNER_TEMP}/linux-amd64/helm"' in run_text
    assert "preinstalled" not in WORKFLOW_PATH.read_text(encoding="utf-8")
    assert env["EDGE_SPIKE_STRICT_TOOLS"] == "1"
    assert env["EDGE_SPIKE_COMMIT_SHA"] == "${{ github.sha }}"


def test_edge_spike_make_target_passes_a_commit_sha() -> None:
    recipe = _recipe("test-edge-spike")

    assert '--commit-sha "$${EDGE_SPIKE_COMMIT_SHA:-$$(git rev-parse HEAD)}"' in recipe


def test_edge_spike_make_target_runs_on_host_outside_batteries() -> None:
    recipe = _recipe("test-edge-spike")

    assert "uv run python scripts/k8s_edge_spike.py run" in recipe
    assert "--report-dir $(EDGE_SPIKE_REPORT_DIR)" in recipe
    assert "$(COMPOSE)" not in recipe
    for target in BATTERY_TARGETS:
        assert "edge-spike" not in _recipe(target), target
    for name in ("pr-heavy.yml", "pr-checks.yml"):
        workflow = PROJECT_ROOT / ".github" / "workflows" / name
        assert "edge-spike" not in workflow.read_text(encoding="utf-8"), name


def test_edge_spike_docs_are_present_and_indexed() -> None:
    guide = (DOCS_DIR / "edge-spike.md").read_text(encoding="utf-8")

    assert "edge-spike.md" in (DOCS_DIR / "README.md").read_text(encoding="utf-8")
    assert "edge-spike.md" in (DOCS_DIR / "testing.md").read_text(encoding="utf-8")
    for phrase in (
        "make test-edge-spike",
        "not a required check",
        "cloudflared",
        "report.json",
        "report.md",
        "one k3d",
    ):
        assert phrase in guide, phrase
    for criterion in range(1, 14):
        assert f"H{criterion}" in guide
