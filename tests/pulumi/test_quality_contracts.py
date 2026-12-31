"""Structural tests for the broader CI quality-gate system."""

from __future__ import annotations

import re
from pathlib import Path

import tomllib
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS_DIR = PROJECT_ROOT / ".github" / "workflows"
PYPROJECT = PROJECT_ROOT / "pyproject.toml"
DOCS_INDEX = PROJECT_ROOT / "docs" / "README.md"
ROOT_README = PROJECT_ROOT / "README.md"
QUALITY_DOC = PROJECT_ROOT / "docs" / "ci-quality-gates.md"
MUTATION_SCRIPT = PROJECT_ROOT / "scripts" / "run_mutation_tests.py"
ACTION_SHA_REF = re.compile(r"^[^@]+@[0-9a-f]{40}$")


def _workflow(name: str) -> dict:
    """Load a workflow YAML document from disk."""
    return yaml.safe_load((WORKFLOWS_DIR / name).read_text(encoding="utf-8"))


def _triggers(workflow: dict) -> dict:
    """Normalize the GitHub Actions `on` key when YAML parses it as a boolean."""
    return workflow.get("on", workflow.get(True, {}))


def test_pyproject_declares_quality_tooling_contracts() -> None:
    """Keep the repo-local analyzer configuration explicit and discoverable."""
    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    dev_dependencies = set(data["dependency-groups"]["dev"])
    ruff = data["tool"]["ruff"]["lint"]
    deptry = data["tool"]["deptry"]
    importlinter = data["tool"]["importlinter"]

    expected_tools = {
        "bandit[toml]>=1.8,<2",
        "cyclonedx-bom>=5,<6",
        "deptry>=0.23,<0.24",
        "docstr-coverage>=2.3,<3",
        "import-linter>=2.4,<3",
        "radon>=5.1,<6",
        "vulture>=2.11,<3",
        "wily>=1.25,<2",
        "xenon>=0.9,<1",
        "yamllint>=1.35,<2",
    }

    assert expected_tools.issubset(dev_dependencies)
    assert "tomli>=2.0,<3" not in data["project"]["dependencies"]
    assert "C90" in ruff["select"]
    assert data["tool"]["ruff"]["lint"]["mccabe"]["max-complexity"] == 10
    expected_first_party = [
        "_k8s_edge_spike_cluster",
        "_k8s_edge_spike_phases",
        "_k8s_edge_spike_pins",
        "_k8s_edge_spike_probes",
        "_k8s_edge_spike_report",
        "_k8s_edge_spike_run",
        "_k8s_edge_spike_runner",
        "_k8s_edge_spike_tls",
        "_k8s_edge_spike_verdicts",
        "_cluster_secrets_contract",
        "_cluster_secrets_errors",
        "_cluster_secrets_github",
        "_cluster_secrets_keys",
        "_cluster_secrets_store",
        "_sigv4",
        "_stories",
        "cloud_sdk_gate",
        "cluster_secrets",
        "contabo_cloud_init",
        "contabo_cost_ledger",
        "contabo_drift",
        "contabo_guard_battery",
        "contabo_network_check",
        "edge_tls_probe",
        "contabo_preapply_guard",
        "contabo_reinstall",
        "contabo_stack",
        "contabo_state_backend",
        "contabo_state_scan",
        "guardrail_registers",
        "k3s_first_boot",
        "library_chart_publish",
        "offline_signatures",
        "platform_admission",
        "platform_budget",
        "platform_bundle",
        "platform_canary_e2e",
        "platform_chart_admission",
        "platform_chart_admission_cases",
        "platform_chart_smoke",
        "platform_databases",
        "platform_databases_e2e",
        "platform_edge",
        "platform_evidence",
        "platform_guardrails",
        "platform_library_chart",
        "platform_library_chart_crd",
        "platform_local",
        "platform_local_config",
        "platform_local_data",
        "platform_log_own",
        "platform_event_envelope",
        "platform_messaging_e2e",
        "platform_observability",
        "platform_portability",
        "platform_prune_e2e",
        "platform_rolling_restart",
        "platform_rollouts_smoke",
        "platform_secrets_e2e",
        "platform_services",
        "platform_tenancy",
        "platform_tree",
        "platform_versions",
        "platform_workload_risks",
        "platform_workloads",
        "r2_backup_inventory",
        "r2_objects",
        "template_sync_rules",
        "r2_backup_rules",
        "canary_simulation",
        "cloudflare_audit",
        "_bundle_images",
        "_canary_gate",
        "_dark_gate",
        "_deploy_switch",
        "_flag_change",
        "_flag_file",
        "_flag_kill_shape",
        "_flag_rules",
        "_gateway_probe",
        "_json_schema",
        "_holds",
        "_release_change",
        "_release_history",
        "_release_http",
        "_release_origin",
        "_release_report",
        "_release_signatures",
        "_run_plan",
        "_site_probe",
        "_site_timeline",
        "_soak",
        "_verification",
        "cross_service_e2e",
        "deploy_status",
        "deployed_verify",
        "experiments_publish",
        "experiments_registry",
        "flag_kill",
        "flag_kill_drill",
        "flag_kill_pr",
        "flags_lint",
        "measure_site",
        "prod_branch",
        "prod_watch",
        "promote",
        "qa_finding",
        "release_pr",
        "release_record",
        "release_shape",
        "service_kafka",
        "runner_minutes",
        "_component_languages",
        "_analysis_cases",
        "_route_job_cases",
        "addon_exemptions",
        "arm64_images",
        "k3s_upgrades",
        "platform_deploy_branches",
        "platform_promotion",
        "service_render_rules",
        "service_manifest_diff",
        "workflow_pins",
        "_script_support",
    ]
    assert deptry["known_first_party"] == expected_first_party  # nosec B101
    assert deptry["package_module_name_map"]["pyyaml"] == ["yaml"]
    # A contract that names a deleted module would check nothing.
    assert importlinter["root_packages"] == ["scripts"]
    assert importlinter["include_external_packages"] is True
    contracts = {contract["name"]: contract for contract in importlinter["contracts"]}
    assert set(contracts) == {
        "The pre-apply guard reads local files only",
        "Jobs that hold the release App token need no installed package",
        "Change detection runs before anything is installed",
        "Release code does not reach into hosting or platform code",
        "Platform checks do not reach into hosting or release code",
    }
    scripts = {path.stem for path in (PROJECT_ROOT / "scripts").glob("*.py")}
    outside = {"cryptography", "http", "socket", "subprocess", "urllib", "yaml"}
    for name, contract in contracts.items():
        assert contract["type"] == "forbidden", name
        sources = {
            module.removeprefix("scripts.") for module in contract["source_modules"]
        }
        assert sources <= scripts, name
        assert set(contract["forbidden_modules"]) <= scripts | outside, name
    platform = contracts["Platform checks do not reach into hosting or release code"]
    checks = {name for name in scripts if name.startswith("platform_")}
    checks |= {"_bundle_images", "_component_languages", "addon_exemptions"}
    checks |= {"arm64_images", "k3s_upgrades", "service_render_rules"}
    assert {f"scripts.{name}" for name in checks} == set(platform["source_modules"])
    assert data["tool"]["vulture"]["min_confidence"] == 80
    assert data["tool"]["vulture"]["paths"] == ["pulumi", "scripts"]


def test_security_scan_workflow_covers_repo_hygiene_and_dependency_review() -> None:
    """Keep the blocking security workflow aligned with the new safety gates."""
    workflow = _workflow("pr-checks.yml")
    jobs = workflow["jobs"]
    dependency_review_steps = jobs["dependency_review"]["steps"]
    checkout_index = next(
        (
            index
            for index, step in enumerate(dependency_review_steps)
            if step.get("uses", "").startswith("actions/checkout@")
        ),
        None,
    )
    dependency_review_index = next(
        (
            index
            for index, step in enumerate(dependency_review_steps)
            if step.get("uses", "").startswith("actions/dependency-review-action@")
        ),
        None,
    )
    assert checkout_index is not None, "actions/checkout step not found"
    assert dependency_review_index is not None, (
        "actions/dependency-review-action step not found"
    )

    assert "dependency_review" in jobs
    assert (
        jobs["dependency_review"]["if"] == "${{ github.event_name == 'pull_request' }}"
    )
    for key, command in (
        ("security", "make test-bandit"),
        ("file_lint", "make test-yaml"),
        ("file_lint", "make test-dockerfile"),
    ):
        assert any(step.get("run") == command for step in jobs[key]["steps"]), command
    assert checkout_index < dependency_review_index
    assert any(
        step.get("uses", "").startswith("actions/dependency-review-action@")
        for step in dependency_review_steps
    )


def test_nightly_quality_workflow_generates_reports_and_attestation() -> None:
    """Keep scheduled quality monitoring and SBOM provenance wired into CI."""
    workflow = _workflow("nightly-quality.yml")
    jobs = workflow["jobs"]
    triggers = _triggers(workflow)
    sbom_uses = [step.get("uses") for step in jobs["sbom"]["steps"] if step.get("uses")]
    upload_steps = [
        step
        for job in jobs.values()
        for step in job.get("steps", [])
        if step.get("uses", "").startswith("actions/upload-artifact@")
    ]
    maintainability_checkout = next(
        (
            step
            for step in jobs["maintainability_trends"].get("steps", [])
            if step.get("uses", "").startswith("actions/checkout@")
        ),
        None,
    )
    attest_step = next(
        (
            step
            for step in jobs["sbom"].get("steps", [])
            if step.get("uses", "").startswith("actions/attest-build-provenance@")
        ),
        None,
    )

    assert "schedule" in triggers
    assert "workflow_dispatch" in triggers
    assert jobs["maintainability_trends"]["timeout-minutes"] == 20
    assert jobs["dead_code"]["timeout-minutes"] == 15
    assert jobs["docstrings"]["timeout-minutes"] == 15
    assert jobs["sbom"]["timeout-minutes"] == 15
    assert jobs["docstrings"]["name"] == "Docstring Coverage"
    assert maintainability_checkout is not None, "actions/checkout step not found"
    assert maintainability_checkout["with"]["fetch-depth"] == 0
    assert jobs["sbom"]["permissions"] == {
        "attestations": "write",
        "contents": "read",
        "id-token": "write",
    }
    assert upload_steps
    assert all(
        step.get("with", {}).get("if-no-files-found") == "error"
        for step in upload_steps
    )
    assert any(
        step.get("run") == "make report-maintainability-trends"
        for step in jobs["maintainability_trends"]["steps"]
    )
    assert any(
        step.get("run") == "make report-dead-code"
        for step in jobs["dead_code"]["steps"]
    )
    assert any(
        step.get("run") == "make report-docstrings"
        for step in jobs["docstrings"]["steps"]
    )
    assert any(
        step.get("with", {}).get("path") == ".artifacts/quality/docstr-coverage.txt"
        for step in jobs["docstrings"]["steps"]
    )
    assert attest_step is not None, "attest-build-provenance step not found"
    assert any(step.get("run") == "make report-sbom" for step in jobs["sbom"]["steps"])
    assert any("actions/upload-artifact@" in uses for uses in sbom_uses)
    assert (
        attest_step["uses"]
        == "actions/attest-build-provenance@a2bbfa25375fe432b6a289bc6b6cd05ecd0c4c32"
    )


def test_quality_docs_and_configs_are_present_and_indexed() -> None:
    """Require operator-facing docs and linter configs for the quality system."""
    docs_index = DOCS_INDEX.read_text(encoding="utf-8")
    root_readme = ROOT_README.read_text(encoding="utf-8")
    content = QUALITY_DOC.read_text(encoding="utf-8")
    testing_doc = (PROJECT_ROOT / "docs" / "testing.md").read_text(encoding="utf-8")
    yamllint_config = yaml.safe_load(
        (PROJECT_ROOT / ".yamllint.yml").read_text(encoding="utf-8")
    )
    hadolint_config = (PROJECT_ROOT / ".hadolint.yaml").read_text(encoding="utf-8")
    makefile = (PROJECT_ROOT / "Makefile").read_text(encoding="utf-8")
    dockerfile = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert QUALITY_DOC.exists()
    assert (PROJECT_ROOT / ".yamllint.yml").exists()
    assert (PROJECT_ROOT / ".hadolint.yaml").exists()
    assert "ci-quality-gates.md" in docs_index
    assert "docs/ci-quality-gates.md" in root_readme
    assert "branch coverage" in content
    assert "Import Linter" in content
    assert "Deptry" in content
    assert "Dependency Review" in content
    assert "Bandit" in content
    assert "Wily" in content
    assert "SBOM" in content
    assert "artifact attestation" in content
    assert "`pulumi` and `scripts`" in testing_doc
    assert ".github/workflows/" not in yamllint_config["ignore"]
    assert yamllint_config["rules"]["truthy"]["check-keys"] is False
    assert ".github/workflows" in makefile
    assert "DL3008" not in hadolint_config
    assert dockerfile.count("# hadolint ignore=DL3008") >= 2


def test_quality_related_actions_are_pinned_to_full_shas() -> None:
    """Avoid mutable action references in the new quality workflows."""
    workflow_names = (
        "pr-checks.yml",
        "pr-heavy.yml",
        "nightly-quality.yml",
    )
    for workflow_name in workflow_names:
        workflow = _workflow(workflow_name)
        for job in workflow["jobs"].values():
            for step in job.get("steps", []):
                uses = step.get("uses")
                if uses is None:
                    continue
                if uses.startswith("./"):
                    assert uses == "./.github/actions/dev-image", workflow_name
                    continue
                assert ACTION_SHA_REF.match(uses), (
                    f"{workflow_name} must pin `{uses}` to a full commit SHA"
                )


def test_mutation_script_derives_coverage_flags_from_mutation_paths() -> None:
    """Keep mutation coverage aligned with the configured mutation target paths."""
    script = re.sub(r"\s+", " ", MUTATION_SCRIPT.read_text(encoding="utf-8"))

    assert re.search(
        r'split_values\(os\.environ\.get\("MUTATION_PATHS", DEFAULT_PATHS\)\)',
        script,
    )
    assert re.search(
        r'coverage_flags = \[f"--cov=\{mutation_path\}" '
        r"for mutation_path in mutation_paths\]",
        script,
    )
    assert re.search(
        r'os\.environ\.get\("MUTATION_TEST_TIME_MULTIPLIER", "3"\)',
        script,
    )
    assert '"--cov-branch"' in script
    assert '"mutmut"' in script
    assert '"--test-time-multiplier"' in script
    paths = re.search(r'DEFAULT_PATHS = "([^"]+)"', script)
    assert paths is not None
    for path in paths[1].split():
        assert (PROJECT_ROOT / path).is_file(), path
