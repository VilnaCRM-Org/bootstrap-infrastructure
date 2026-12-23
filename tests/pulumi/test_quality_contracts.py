"""Structural tests for the broader CI quality-gate system."""

from __future__ import annotations

import re
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - exercised on Python 3.10 only.
    import tomli as tomllib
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
    assert "tomli>=2.0,<3" in data["project"]["dependencies"]
    assert "tomli>=2.0,<3" not in dev_dependencies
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
        "_github_environment_controls",
        "_github_evidence_environment",
        "_github_repository_controls",
        "_pulumi_command_support",
        "_pulumi_stack_config",
        "_cluster_secrets_contract",
        "_cluster_secrets_errors",
        "_cluster_secrets_github",
        "_cluster_secrets_keys",
        "_cluster_secrets_store",
        "cloud_sdk_gate",
        "cluster_secrets",
        "deployment_account_barrier",
        "deployment_contract_io",
        "contabo_cloud_init",
        "contabo_drift",
        "contabo_network_check",
        "edge_tls_probe",
        "contabo_preapply_guard",
        "contabo_reinstall",
        "contabo_stack",
        "contabo_state_backend",
        "deployment_controller",
        "deployment_controller_runtime",
        "deployment_input_validation",
        "deployment_promotion_proof",
        "deployment_promotion_emitter",
        "deployment_promotion_publication",
        "deployment_promotion_scope",
        "deployment_receipt_runtime",
        "deployment_schedule",
        "deployment_scopes",
        "deployment_worker_receipt",
        "deployment_worker_recheck",
        "deployment_worker_runtime",
        "governance_paths",
        "k3s_first_boot",
        "library_chart_publish",
        "offline_signatures",
        "operator_aws_read",
        "operator_enrollment_runtime",
        "operator_execution_runtime",
        "operator_execution_transport",
        "operator_plan_envelope",
        "operator_plan_validation",
        "operator_seed_installation",
        "operator_seed_observation",
        "platform_admission",
        "platform_bundle",
        "platform_canary_e2e",
        "platform_chart_admission",
        "platform_chart_admission_cases",
        "platform_chart_smoke",
        "platform_edge",
        "platform_library_chart",
        "platform_library_chart_crd",
        "platform_observability",
        "platform_portability",
        "platform_rolling_restart",
        "platform_rollouts_smoke",
        "platform_secrets_e2e",
        "platform_services",
        "platform_tenancy",
        "platform_tree",
        "platform_versions",
        "template_sync_rules",
        "pulumi_command_preflight",
        "pulumi_ci_guardrails",
        "pulumi_pr_comment",
        "r2_backup_rules",
        "_bundle_images",
        "_canary_gate",
        "_deploy_switch",
        "_holds",
        "_release_change",
        "_release_history",
        "_release_http",
        "_release_origin",
        "_release_signatures",
        "_run_plan",
        "_site_probe",
        "_site_timeline",
        "_soak",
        "measure_site",
        "prod_branch",
        "prod_watch",
        "promote",
        "release_pr",
        "release_record",
        "release_shape",
        "reviewed_source_admission",
        "_script_support",
        "_well_architected_alert_route_observation",
        "_well_architected_aws_alert_route",
        "_well_architected_aws_cloudtrail",
        "_well_architected_aws_cost_evidence",
        "_well_architected_aws_iam_access",
        "_well_architected_aws_metadata",
        "_well_architected_dependabot_evidence",
        "_well_architected_env",
        "_well_architected_evidence_common",
        "_well_architected_github_environment",
        "_well_architected_github_local_state",
        "_well_architected_github_pr_checks",
        "_well_architected_github_repository_evidence",
        "_well_architected_github_review_threads",
        "_well_architected_github_rollup",
        "_well_architected_markdown",
        "_well_architected_publisher",
        "_well_architected_publisher_app",
        "_well_architected_publisher_artifacts",
        "_well_architected_recording",
        "_well_architected_repository_fanout_evidence",
        "_well_architected_restore_evidence",
        "_well_architected_scoring",
        "_well_architected_security_account_evidence",
        "_well_architected_structured_evidence",
        "_well_architected_trusted_evidence",
        "app",
        "infra",
        "policy",
        "reviewed_iam",
        "seed",
        "validate_ci_environment",
        "validate_repository_catalogs",
    ]
    assert deptry["known_first_party"] == expected_first_party  # nosec B101
    assert deptry["package_module_name_map"]["pyyaml"] == ["yaml"]
    assert deptry["package_module_name_map"]["pulumi-policy"] == ["pulumi_policy"]
    assert deptry["per_rule_ignores"]["DEP002"] == ["pulumi-aws"]
    assert importlinter["root_packages"] == ["app", "policy", "infra"]
    assert importlinter["include_external_packages"] is True
    contracts = {contract["name"]: contract for contract in importlinter["contracts"]}
    assert set(contracts) == {
        "Governance component stays isolated from the policy pack and Pulumi app layer",
        "Pulumi runtime does not depend on the policy pack",
        "Policy pack stays isolated from Pulumi runtime modules",
        "Runtime guardrails stay behind the environment component",
        "Pulumi app layering remains one-way",
        "Policy pack stays behind the policy entrypoint",
        "Policy guardrails stay behind the pack surface",
        "Policy config stays behind the pack and guardrails",
        "Policy layering remains one-way",
        "Runtime guardrails stay free of Pulumi SDK bindings",
        "Policy helpers stay free of Pulumi runtime bindings",
    }
    assert contracts["Pulumi runtime does not depend on the policy pack"][
        "source_modules"
    ] == ["app", "infra"]
    assert contracts["Policy pack stays isolated from Pulumi runtime modules"][
        "forbidden_modules"
    ] == ["app", "infra"]
    assert contracts["Runtime guardrails stay behind the environment component"][
        "protected_modules"
    ] == ["app.guardrails"]
    assert contracts["Runtime guardrails stay behind the environment component"][
        "allowed_importers"
    ] == ["app.environment"]
    assert contracts["Pulumi app layering remains one-way"]["containers"] == ["app"]
    assert contracts["Pulumi app layering remains one-way"]["layers"] == [
        "environment",
        "guardrails",
    ]
    assert contracts["Policy pack stays behind the policy entrypoint"][
        "protected_modules"
    ] == ["policy.pack"]
    assert contracts["Policy pack stays behind the policy entrypoint"][
        "allowed_importers"
    ] == ["policy.__main__"]
    assert contracts["Policy guardrails stay behind the pack surface"][
        "protected_modules"
    ] == ["policy.guardrails"]
    assert contracts["Policy guardrails stay behind the pack surface"][
        "allowed_importers"
    ] == ["policy.pack"]
    assert contracts["Policy config stays behind the pack and guardrails"][
        "protected_modules"
    ] == ["policy.config"]
    assert contracts["Policy config stays behind the pack and guardrails"][
        "allowed_importers"
    ] == ["policy.pack", "policy.guardrails"]
    assert contracts["Policy layering remains one-way"]["containers"] == ["policy"]
    assert contracts["Policy layering remains one-way"]["layers"] == [
        "pack",
        "guardrails",
        "reviewed_iam",
        "config",
    ]
    assert data["tool"]["vulture"]["min_confidence"] == 80
    assert "pulumi/app" in data["tool"]["vulture"]["paths"]
    assert "pulumi/infra" in data["tool"]["vulture"]["paths"]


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

    assert "bandit" in jobs
    assert "dependency_review" in jobs
    assert "yamllint" in jobs
    assert "hadolint" in jobs
    assert jobs["bandit"]["timeout-minutes"] == 10
    assert (
        jobs["dependency_review"]["if"] == "${{ github.event_name == 'pull_request' }}"
    )
    assert jobs["yamllint"]["timeout-minutes"] == 10
    assert jobs["hadolint"]["timeout-minutes"] == 10
    assert any(
        step.get("run") == "make test-bandit" for step in jobs["bandit"]["steps"]
    )
    assert any(
        step.get("run") == "make test-yaml" for step in jobs["yamllint"]["steps"]
    )
    assert any(
        step.get("run") == "make test-dockerfile" for step in jobs["hadolint"]["steps"]
    )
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
    assert "`stacks.<stack>`" in content
    assert "`components.<domain>`" in content
    assert "`shared`" in content
    assert "`pulumi`, `policy`, and `scripts`" in testing_doc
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
        r'split_values\(os\.environ\.get\("MUTATION_PATHS", "pulumi/app"\)\)',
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
    assert "--cov=pulumi/app" not in script
