import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_pulumi_holds_only_the_two_live_projects() -> None:
    """The AWS projects are gone (issue 768) and must not come back by a merge."""
    tracked = subprocess.run(
        ["git", "ls-files", "pulumi", "policy", "outputs"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    roots = {"/".join(path.split("/")[:2]) for path in tracked}
    assert roots == {"pulumi/clusters", "pulumi/state-backend"}  # nosec B101
    for project in roots:
        manifest = yaml.safe_load((ROOT / project / "Pulumi.yaml").read_text())
        assert manifest["runtime"]["name"] == "python"  # nosec B101


def test_no_aws_sdk_or_cli_is_installed() -> None:
    """R2 speaks S3, so only the packages and the image are checked, not names."""
    for name in ("pyproject.toml", "uv.lock"):
        text = (ROOT / name).read_text()
        for package in ("pulumi-aws", "pulumi-policy", '"boto3"', '"awscli"'):
            assert package not in text, (name, package)  # nosec B101
    for name in ("Dockerfile", "docker-compose.yml", ".env.dist"):
        assert "aws" not in (ROOT / name).read_text().lower(), name  # nosec B101


def test_documentation_links_point_to_files() -> None:
    """A deleted page must not leave a dead link behind."""
    pages = [ROOT / "README.md", ROOT / "CONTRIBUTING.md", *ROOT.glob("docs/*.md")]
    dead = [
        f"{page.relative_to(ROOT)}: {target}"
        for page in pages
        for target in re.findall(
            r"\]\(([^)#\s]+)[^)]*\)", re.sub(r"`[^`\n]*`", "", page.read_text())
        )
        if "://" not in target
        and not target.startswith("mailto:")
        and not (page.parent / target).exists()
    ]
    assert dead == []  # nosec B101


def test_makefile_exposes_current_ci_targets() -> None:
    makefile = (ROOT / "Makefile").read_text()
    for target in (
        "test-pulumi",
        "test-policy",
        "test-quality",
        "test-repo-hygiene",
        "test-security",
        "test-guardrails",
        "test-unit",
        "test-coverage",
        "test-mutation",
        "test-cli",
        "ci-pr",
        "ci",
        "nightly-quality",
    ):
        assert target in makefile  # nosec B101


def test_repository_uses_current_python_tooling_contract() -> None:
    pyproject = (ROOT / "pyproject.toml").read_text()
    assert "[project]" in pyproject  # nosec B101
    assert "[dependency-groups]" in pyproject  # nosec B101
    assert "[tool.ruff]" in pyproject  # nosec B101
    assert (ROOT / "uv.lock").exists()  # nosec B101
    assert not (ROOT / "poetry.lock").exists()  # nosec B101


def test_quality_workflows_cover_current_local_targets() -> None:
    quality = (ROOT / ".github" / "workflows" / "pr-checks.yml").read_text()

    for target in (
        "make test-ruff",
        "make test-ty",
        "make test-maintainability",
        "make test-architecture",
        "make test-dependency-hygiene",
        "make test-coverage",
    ):
        assert target in quality  # nosec B101


def test_security_workflows_cover_current_local_targets() -> None:
    security = (ROOT / ".github" / "workflows" / "pr-checks.yml").read_text()

    for target in (
        "make test-secrets",
        "make test-deps-security",
        "make test-bandit",
        "make test-actionlint",
        "make test-yaml",
        "make test-dockerfile",
    ):
        assert target in security  # nosec B101


def test_pulumi_workflows_cover_current_local_targets() -> None:
    structural = (ROOT / ".github" / "workflows" / "pr-checks.yml").read_text()
    unit = (ROOT / ".github" / "workflows" / "pr-checks.yml").read_text()
    bats = (ROOT / ".github" / "workflows" / "pr-checks.yml").read_text()
    policy = (ROOT / ".github" / "workflows" / "pr-checks.yml").read_text()
    local_battery = (ROOT / ".github" / "workflows" / "pr-heavy.yml").read_text()

    assert "make test-pulumi" in structural  # nosec B101
    assert "make test-unit" in unit  # nosec B101
    assert "make test-cli" in bats  # nosec B101
    assert "make test-policy" in policy  # nosec B101
    assert "make ci-guardrails" in local_battery  # nosec B101


def test_nightly_workflows_cover_current_local_targets() -> None:
    nightly_quality = (
        ROOT / ".github" / "workflows" / "nightly-quality.yml"
    ).read_text()
    scorecard = (ROOT / ".github" / "workflows" / "scorecard.yml").read_text()
    codeql = (ROOT / ".github" / "workflows" / "codeql.yml").read_text()

    assert "make report-maintainability-trends" in nightly_quality  # nosec B101
    assert "make report-dead-code" in nightly_quality  # nosec B101
    assert "make report-docstrings" in nightly_quality  # nosec B101
    assert "make report-sbom" in nightly_quality  # nosec B101
    assert "scorecard-action" in scorecard  # nosec B101
    assert "name: CodeQL" in codeql  # nosec B101
    assert "pull_request:" in codeql  # nosec B101


def test_completion_audit_avoids_self_stale_exact_head_metadata() -> None:
    """Keep the tracked audit from invalidating itself on every commit."""
    audit_doc = (
        ROOT
        / "specs"
        / "issue-17-well-architected-5-of-5"
        / "completion-audit-2026-05-10.md"
    ).read_text()

    assert "Current collector state" in audit_doc  # nosec B101
    assert "Latest audited collector head" not in audit_doc  # nosec B101
    assert "Latest audited collector timestamp" not in audit_doc  # nosec B101
    assert re.search(r"\b[0-9a-f]{40}\b", audit_doc) is None  # nosec B101


def test_repository_tracks_current_guardrail_support_files() -> None:
    scripts_dir = ROOT / "scripts"

    assert (ROOT / ".gitleaks.toml").exists()  # nosec B101
    assert (ROOT / ".yamllint.yml").exists()  # nosec B101
    assert (ROOT / ".hadolint.yaml").exists()  # nosec B101
    assert (scripts_dir / "_script_support.py").exists()  # nosec B101
    assert (scripts_dir / "prepare_docker_context.py").exists()  # nosec B101
    assert (scripts_dir / "contabo_preapply_guard.py").exists()  # nosec B101
    assert (scripts_dir / "contabo_guard_battery.py").exists()  # nosec B101


def test_bmad_bmalph_planning_uses_specs_directory() -> None:
    specs_dir = ROOT / "specs"
    agent_instructions = (ROOT / "AGENTS.md").read_text()
    gitignore = (ROOT / ".gitignore").read_text()
    planning_doc_names = {
        "architecture.md",
        "epics.md",
        "implementation-readiness-report.md",
        "prd.md",
        "well-architected-review.md",
    }

    assert specs_dir.is_dir()  # nosec B101
    assert planning_doc_names <= {path.name for path in specs_dir.rglob("*.md")}  # nosec B101

    for phrase in (
        "Keep BMAD and BMALPH planning artifacts under `specs/`.",
        "specs/<issue-or-feature-slug>/",
        "output_folder: specs",
        "planning_artifacts: specs",
        "Do not commit generated BMAD/BMALPH/Ralph framework or state files",
        "Do not commit alternate planning roots",
    ):
        assert phrase in agent_instructions  # nosec B101

    for ignored_path in (
        "_bmad/",
        "_bmad-output/",
        "bmalph/",
        ".ralph/",
        ".bmad/",
        ".bmad-core/",
        ".agents/skills/bmad-*/",
    ):
        assert ignored_path in gitignore  # nosec B101

    for forbidden_root in (
        "_bmad",
        "_bmad-output",
        "bmalph",
        ".ralph",
        "docs/planning",
        "planning",
        ".bmad",
        ".bmad-core",
    ):
        assert not (ROOT / forbidden_root).exists()  # nosec B101

    bmad_skill_dirs = list((ROOT / ".agents" / "skills").glob("bmad-*"))
    assert bmad_skill_dirs == []  # nosec B101


def test_removed_legacy_scaffold_paths_stay_absent() -> None:
    assert not (ROOT / ".importlinter").exists()  # nosec B101
    assert not (ROOT / "policy_pack").exists()  # nosec B101
    assert not (ROOT / ".github" / "workflows" / "devsecops-guardrails.yml").exists()  # nosec B101
    assert not (ROOT / ".github" / "workflows" / "pulumi-preview.yml").exists()  # nosec B101
    assert not (ROOT / ".github" / "workflows" / "pulumi.yml").exists()  # nosec B101


def test_qlty_cloud_uses_committed_repository_config() -> None:
    assert (ROOT / ".qlty" / "qlty.toml").is_file()  # nosec B101
    assert (ROOT / ".qlty" / ".gitignore").is_file()  # nosec B101


def test_issue20_closeout_evidence_tracks_external_manual_steps() -> None:
    """Keep current issue 20 closeout evidence explicit and secret-safe."""
    closeout = (
        ROOT
        / "specs"
        / "issue-20-pulumi-esc-ci-config"
        / "current-closeout-evidence-2026-05-25.md"
    ).read_text()

    for phrase in (
        "AWS Secrets Manager remains the source of truth",
        "Pulumi Cloud and Pulumi ESC are not used",
        "AWS-only setup removes that Pulumi Cloud token exchange path",
        "1470d28",
        "`pulumi up` is disabled whenever `GITHUB_ACTIONS=true`",
        "removes the silent pull-request fallback",
        "PR config-read role variable is missing",
        "invalid organization vilnacrm-org",
        "access_key: env",
        "config-role-arn must be an AWS IAM role ARN",
        "Not authorized to perform sts:AssumeRoleWithWebIdentity",
        "No test-account profile is configured locally yet",
        "ResourceNotFoundException",
        "NoSuchEntityException",
        "canonical fingerprinted issue",
        "SRE confirms",
        "sre_confirmation_reference",
        "Manual secure setup required",
        "Generated BMAD/BMALPH/Ralph framework state remains intentionally uncommitted",
    ):
        assert phrase in closeout  # nosec B101

    for issue in ("#20", "#49", "#50", "#52", "#53", "#54", "#55", "#56", "#58"):
        assert issue in closeout  # nosec B101

    assert "No secret values" in closeout  # nosec B101
    assert "SecretAccessKey" not in closeout  # nosec B101


def test_dependabot_watches_the_pulumi_projects() -> None:
    """Both live projects pin their packages below ``pulumi/``, not in ``uv.lock``."""
    updates = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text())
    watched = {
        folder
        for update in updates["updates"]
        if update["package-ecosystem"] == "pip"
        for folder in update["directories"]
    }
    for project in ("clusters", "state-backend"):
        assert f"/pulumi/{project}" in watched  # nosec B101
        assert (ROOT / "pulumi" / project / "requirements.txt").is_file()  # nosec B101
