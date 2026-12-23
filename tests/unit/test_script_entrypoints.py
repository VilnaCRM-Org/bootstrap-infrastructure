"""Unit tests for repo-local Python script entrypoints."""

from __future__ import annotations

import hashlib
import importlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = PROJECT_ROOT / "scripts"


def load_script_module(monkeypatch: pytest.MonkeyPatch, module_name: str):
    """Import a script module from the repo-local scripts directory."""
    monkeypatch.syspath_prepend(str(SCRIPTS_DIR))
    importlib.invalidate_caches()
    sys.modules.pop(module_name, None)
    return importlib.import_module(module_name)


def test_script_support_helpers_cover_local_script_utilities(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Exercise the shared helper functions used by the new Python scripts."""
    module = load_script_module(monkeypatch, "_script_support")
    pulumi_dir = tmp_path / "pulumi"
    pulumi_dir.mkdir()
    (pulumi_dir / "Pulumi.dev.yaml").write_text("", encoding="utf-8")
    (pulumi_dir / "Pulumi.example.yaml").write_text("", encoding="utf-8")
    (pulumi_dir / "Pulumi.yaml").write_text("name: template\n", encoding="utf-8")

    command_result = module.run(
        [sys.executable, "-c", "print('ok')"],
        capture_output=True,
    )

    backend_dir = (tmp_path / "backend").resolve()
    module.ensure_file_backend_directory(backend_dir.as_uri())
    module.ensure_file_backend_directory("https://example.com/backend")

    assert module.repo_root("/tmp/repo/scripts/tool.py") == Path("/tmp/repo")
    assert module.split_values(None) == []
    assert module.split_values('dev, "qa env"') == ["dev", "qa env"]
    assert module.discover_stacks(pulumi_dir, None) == ["dev"]  # nosec B101
    assert module.discover_stacks(pulumi_dir, "prod staging") == ["prod", "staging"]
    assert backend_dir.is_dir()
    assert command_result.stdout == "ok\n"
    assert "import policy.pack" in "".join(module.policy_import_probe(tmp_path))


def test_find_uv_binary_prefers_env_and_supports_fallbacks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Find uv from env, PATH, fallback, and surface a helpful error when absent."""
    module = load_script_module(monkeypatch, "_script_support")
    env_uv = tmp_path / "uv-env"
    env_uv.write_text("", encoding="utf-8")
    os.chmod(env_uv, 0o755)
    path_uv = tmp_path / "uv-path"
    path_uv.write_text("", encoding="utf-8")
    os.chmod(path_uv, 0o755)

    monkeypatch.setenv("UV_BIN", str(env_uv))
    assert module.find_uv_binary() == str(env_uv)

    missing_env_uv = tmp_path / "missing-uv"
    monkeypatch.setenv("UV_BIN", str(missing_env_uv))
    monkeypatch.setattr(module.shutil, "which", lambda name: str(path_uv))
    assert module.find_uv_binary() == str(path_uv)

    monkeypatch.delenv("UV_BIN", raising=False)
    monkeypatch.setattr(module.shutil, "which", lambda name: str(path_uv))
    assert module.find_uv_binary() == str(path_uv)

    monkeypatch.setattr(module.shutil, "which", lambda name: None)
    monkeypatch.setattr(
        module.Path, "is_file", lambda self: str(self) == "/usr/local/bin/uv"
    )
    monkeypatch.setattr(
        module.os, "access", lambda path, mode: str(path) == "/usr/local/bin/uv"
    )
    assert module.find_uv_binary() == "/usr/local/bin/uv"

    monkeypatch.setattr(module.Path, "is_file", lambda self: False)
    monkeypatch.setattr(module.os, "access", lambda path, mode: False)
    with pytest.raises(SystemExit, match="127"):
        module.find_uv_binary()
    assert "uv executable not found" in capsys.readouterr().err


def test_doctor_main_reports_missing_and_ready_states(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Cover prerequisite detection for the repo doctor command."""
    module = load_script_module(monkeypatch, "doctor")
    assert module._version([sys.executable, "-c", "print('version')"]) == "version"

    monkeypatch.setattr(module.shutil, "which", lambda name: None)
    assert module.main() == 1
    assert "docker: missing" in capsys.readouterr().err

    monkeypatch.setattr(module.shutil, "which", lambda name: "/usr/bin/docker")
    monkeypatch.setattr(
        module,
        "_version",
        lambda command: (_ for _ in ()).throw(
            subprocess.CalledProcessError(1, command)
        ),
    )
    assert module.main() == 1
    assert "docker: missing or not installed" in capsys.readouterr().err

    env_file = tmp_path / ".env"
    env_file.write_text("KEY=value\n", encoding="utf-8")
    monkeypatch.setenv("COMPOSE_ENV_FILE", str(env_file))
    monkeypatch.setenv("COMPOSE_SERVICE", "pulumi")
    monkeypatch.setenv("PULUMI_DIR", str(tmp_path / "missing"))
    monkeypatch.setattr(
        module,
        "_version",
        lambda command: (
            (_ for _ in ()).throw(subprocess.CalledProcessError(1, command))
            if "--short" in command
            else "Docker version 1.0.0"
        ),
    )
    assert module.main() == 1
    assert "docker compose: missing" in capsys.readouterr().err

    monkeypatch.setattr(
        module,
        "_version",
        lambda command: "2.0.0" if "--short" in command else "Docker version 1.0.0",
    )
    assert module.main() == 1
    assert "pulumi directory missing" in capsys.readouterr().err

    pulumi_dir = tmp_path / "pulumi"
    pulumi_dir.mkdir()
    monkeypatch.setenv("PULUMI_DIR", str(pulumi_dir))
    assert module.main() == 0
    output = capsys.readouterr().out
    assert "effective env file:" in output
    assert "env file present: yes" in output

    monkeypatch.setenv("COMPOSE_ENV_FILE", str(tmp_path / "absent.env"))
    assert module.main() == 1
    assert "env file present: no" in capsys.readouterr().err


def test_configure_github_repository_controls_payloads(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Build the GitHub admin-control payloads without applying them."""
    module = load_script_module(monkeypatch, "configure_github_repository_controls")
    existing_pull_request_rule = {
        "type": "pull_request",
        "parameters": {"required_approving_review_count": 2},
    }
    existing_code_quality_rule = {
        "type": "code_quality",
        "parameters": {"severity": "errors"},
    }
    existing_code_scanning_rule = {
        "type": "code_scanning",
        "parameters": {
            "code_scanning_tools": [
                {
                    "alerts_threshold": "errors",
                    "security_alerts_threshold": "high_or_higher",
                    "tool": "CodeQL",
                }
            ]
        },
    }

    payload = module.ruleset_payload(
        [
            existing_pull_request_rule,
            existing_code_quality_rule,
            existing_code_scanning_rule,
            {"type": "ignored_rule"},
        ],
        promotion_app_id=12345,
    )
    rules = {rule["type"]: rule for rule in payload["rules"]}
    contexts = [
        check["context"]
        for check in rules["required_status_checks"]["parameters"][
            "required_status_checks"
        ]
    ]

    assert contexts == list(module.REQUIRED_STATUS_CHECKS)  # nosec B101
    review_parameters = rules["pull_request"]["parameters"]
    assert review_parameters["required_approving_review_count"] == 2
    assert review_parameters["dismiss_stale_reviews_on_push"] is True
    assert review_parameters["require_code_owner_review"] is True
    assert review_parameters["require_last_push_approval"] is True
    assert rules["code_quality"] == existing_code_quality_rule  # nosec B101
    assert rules["code_scanning"] == existing_code_scanning_rule  # nosec B101
    assert module.prod_environment_payload(9444106) == {  # nosec B101
        "wait_timer": 0,
        "prevent_self_review": True,
        "reviewers": [{"type": "User", "id": 9444106}],
        "deployment_branch_policy": {
            "protected_branches": False,
            "custom_branch_policies": True,
        },
        "can_admins_bypass": False,
    }
    assert module.operations_alert_reconcile_environment_payload(  # nosec B101
        9444106
    ) == module.prod_environment_payload(9444106)

    monkeypatch.setattr(module, "_main_ruleset", lambda _repo: None)
    monkeypatch.setattr(module, "_github_user_id", lambda _reviewer: 9444106)
    assert (  # nosec B101
        module.main(
            [
                "--promotion-app-id",
                "4840884",
                "--repo",
                "VilnaCRM-Org/bootstrap-infrastructure",
            ]
        )
        == 0
    )
    rendered = json.loads(capsys.readouterr().out)
    assert rendered["prodEnvironment"]["reviewers"][0]["id"] == 9444106  # nosec B101
    assert rendered["operationsAlertReconcileEnvironment"]["reviewers"][0]["id"] == (  # nosec B101
        9444106
    )
    assert rendered["prodEnvironmentReviewerLogin"] == "Kravalg"  # nosec B101
    assert rendered["operationsAlertReconcileEnvironmentReviewerLogin"] == (  # nosec B101
        "Kravalg"
    )

    assert (  # nosec B101
        module.main(
            [
                "--promotion-app-id",
                "4840884",
                "--repo",
                "VilnaCRM-Org/bootstrap-infrastructure",
                "--dry-run",
            ]
        )
        == 0
    )
    dry_run_rendered = json.loads(capsys.readouterr().out)
    assert (  # nosec B101
        dry_run_rendered["prodEnvironment"]["reviewers"][0]["id"] == 9444106
    )
    assert (  # nosec B101
        dry_run_rendered["operationsAlertReconcileEnvironment"]["reviewers"][0]["id"]
        == 9444106
    )
    assert dry_run_rendered["prodEnvironmentReviewerLogin"] == "Kravalg"  # nosec B101
    assert dry_run_rendered["operationsAlertReconcileEnvironmentReviewerLogin"] == (  # nosec B101
        "Kravalg"
    )

    with pytest.raises(SystemExit):
        module.main(
            [
                "--promotion-app-id",
                "12345",
                "--repo",
                "example/repo",
                "--apply",
                "--dry-run",
            ]
        )
    with pytest.raises(SystemExit):
        module.main(
            [
                "--promotion-app-id",
                "12345",
                "--repo",
                "example/repo",
                "--apply",
                "--verify-only",
            ]
        )
    with pytest.raises(SystemExit):
        module.main(
            [
                "--promotion-app-id",
                "12345",
                "--repo",
                "example/repo",
                "--dry-run",
                "--verify-only",
            ]
        )
    with pytest.raises(SystemExit) as help_exit:
        module.main(["--promotion-app-id", "12345", "--help"])
    assert help_exit.value.code == 0  # nosec B101
    help_text = capsys.readouterr().out
    assert "protected environment payloads" in help_text  # nosec B101
    assert "protected environment controls" in help_text  # nosec B101


def test_configure_github_repository_controls_verification_helpers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify applied GitHub controls before reporting admin success."""
    module = load_script_module(monkeypatch, "configure_github_repository_controls")
    ruleset = module.ruleset_payload(promotion_app_id=12345)
    monkeypatch.setattr(module, "_evidence_environment_blockers", lambda repo: [])
    environment = {
        "prevent_self_review": True,
        "deployment_branch_policy": {
            "protected_branches": False,
            "custom_branch_policies": True,
        },
        "can_admins_bypass": False,
        "deployment_branch_policies": [{"name": "main", "type": "branch"}],
        "protection_rules": [
            {
                "type": "required_reviewers",
                "reviewers": [
                    {
                        "type": "User",
                        "reviewer": {"type": "User", "id": 9444106, "login": "Kravalg"},
                    }
                ],
            }
        ],
    }

    assert module._ruleset_verification_blockers(ruleset, promotion_app_id=12345) == []  # noqa: SLF001  # nosec B101
    assert (
        module._prod_environment_verification_blockers(  # noqa: SLF001  # nosec B101
            environment, 9444106
        )
        == []
    )
    assert (  # noqa: SLF001  # nosec B101
        module._operations_alert_reconcile_environment_verification_blockers(
            environment, 9444106
        )
        == []
    )
    missing_self_review_environment = {
        "deployment_branch_policy": {
            "protected_branches": False,
            "custom_branch_policies": True,
        },
        "can_admins_bypass": False,
        "deployment_branch_policies": [{"name": "main", "type": "branch"}],
        "reviewers": [{"type": "User", "id": 9444106}],
    }
    assert module._prod_environment_verification_blockers(  # noqa: SLF001
        missing_self_review_environment, 9444106
    ) == ["Production environment does not prevent self-review."]  # nosec B101
    nested_self_review_environment = {
        "deployment_branch_policy": {
            "protected_branches": False,
            "custom_branch_policies": True,
        },
        "can_admins_bypass": False,
        "deployment_branch_policies": [{"name": "main", "type": "branch"}],
        "protection_rules": [
            {
                "type": "required_reviewers",
                "prevent_self_review": True,
                "reviewers": [
                    {
                        "type": "User",
                        "reviewer": {"type": "User", "id": 9444106, "login": "Kravalg"},
                    }
                ],
            },
            {"type": "branch_policy"},
        ],
    }
    assert (
        module._prod_environment_verification_blockers(  # noqa: SLF001  # nosec B101
            nested_self_review_environment, 9444106
        )
        == []
    )
    assert module._environment_reviewer_ids(  # noqa: SLF001  # nosec B101
        {"reviewers": [{"type": "User", "id": 9444106}]}
    ) == {9444106}
    assert (
        module._environment_reviewer_ids(  # noqa: SLF001  # nosec B101
            {
                "reviewers": ["invalid", {"type": "Team", "id": 1}],
                "protection_rules": [
                    "invalid",
                    {"reviewers": "invalid"},
                    {"reviewers": [{"type": "User", "reviewer": {"login": "missing"}}]},
                ],
            }
        )
        == set()
    )
    assert module._required_status_contexts({"rules": "invalid"}) == set()  # noqa: SLF001  # nosec B101
    assert module._required_status_contexts(  # noqa: SLF001  # nosec B101
        {
            "rules": [
                "invalid",
                {"type": "required_status_checks", "parameters": "invalid"},
                {
                    "type": "required_status_checks",
                    "parameters": {"required_status_checks": "invalid"},
                },
                {
                    "type": "required_status_checks",
                    "parameters": {
                        "required_status_checks": ["invalid", {}, {"name": "Unit"}]
                    },
                },
            ]
        }
    ) == {"Unit"}
    assert not module._ruleset_has_pull_request_reviews(  # noqa: SLF001  # nosec B101
        {"rules": "invalid"}
    )
    assert not module._ruleset_has_pull_request_reviews(  # noqa: SLF001  # nosec B101
        {"rules": [{"type": "pull_request", "parameters": "invalid"}]}
    )

    bad_ruleset = {"rules": [{"type": "deletion"}]}
    ruleset_blockers = module._ruleset_verification_blockers(  # noqa: SLF001
        bad_ruleset, promotion_app_id=12345
    )
    assert "missing required status checks" in ruleset_blockers[0]  # nosec B101
    assert "pull request reviews" in " ".join(ruleset_blockers)  # nosec B101
    environment_blockers = module._prod_environment_verification_blockers(  # noqa: SLF001
        {
            "prevent_self_review": False,
            "deployment_branch_policy": {
                "protected_branches": False,
                "custom_branch_policies": True,
            },
            "protection_rules": [],
        },
        9444106,
    )
    assert "prevent self-review" in environment_blockers[0]  # nosec B101
    assert "main branch" in environment_blockers[1]  # nosec B101
    assert "configured reviewer" in " ".join(environment_blockers)  # nosec B101
    missing_policy_blockers = module._prod_environment_verification_blockers(  # noqa: SLF001
        {"prevent_self_review": True, "protection_rules": []},
        9444106,
    )
    assert "main branch" in missing_policy_blockers[0]  # nosec B101
    assert module._ruleset_verification_blockers(None, promotion_app_id=12345) == [  # noqa: SLF001  # nosec B101
        "Active main branch ruleset was not found after apply."
    ]
    assert module._prod_environment_verification_blockers(  # noqa: SLF001  # nosec B101
        None, 9444106
    ) == ["Production environment was not readable after apply."]
    assert module._operations_alert_reconcile_environment_verification_blockers(  # noqa: SLF001  # nosec B101
        None, 9444106
    ) == ["Operations alert reconcile environment was not readable after apply."]

    monkeypatch.setattr(module, "_main_ruleset", lambda _repo: ruleset)
    monkeypatch.setattr(
        module,
        "_run_gh_api",
        lambda _args, **_kwargs: (
            {"total_count": 1, "branch_policies": [{"name": "main", "type": "branch"}]}
            if _args[0].endswith("/deployment-branch-policies")
            else environment
        ),
    )
    assert module._verify_applied_controls(  # noqa: SLF001  # nosec B101
        "example/repo", 9444106, promotion_app_id=12345
    ) == {
        "requiredStatusChecks": sorted(module.REQUIRED_STATUS_CHECKS),
        "prodReviewerId": 9444106,
        "prodEnvironment": "prod",
        "operationsAlertReconcileReviewerId": 9444106,
        "operationsAlertReconcileEnvironment": "operations-alert-reconcile",
        "governanceReviewerId": 9444106,
        "governanceEnvironment": "governance",
    }

    monkeypatch.setattr(module, "_main_ruleset", lambda _repo: bad_ruleset)
    with pytest.raises(RuntimeError, match="missing required status checks"):
        module._verify_applied_controls("example/repo", 9444106, promotion_app_id=12345)  # noqa: SLF001

    def fail_environment_read(_args, **_kwargs):
        raise RuntimeError("gh: Not Found")

    monkeypatch.setattr(module, "_run_gh_api", fail_environment_read)
    with pytest.raises(RuntimeError) as exc_info:
        module._verify_applied_controls("example/repo", 9444106, promotion_app_id=12345)  # noqa: SLF001
    combined_error = str(exc_info.value)
    assert "missing required status checks" in combined_error  # nosec B101
    assert "prod environment was not readable" in combined_error  # nosec B101
    assert (  # nosec B101
        "operations-alert-reconcile environment was not readable" in combined_error
    )
    assert "gh: Not Found" in combined_error  # nosec B101

    monkeypatch.setattr(module, "_main_ruleset", lambda _repo: ruleset)
    monkeypatch.setattr(module, "_run_gh_api", lambda _args, **_kwargs: [])
    with pytest.raises(RuntimeError, match="not readable"):
        module._verify_applied_controls("example/repo", 9444106, promotion_app_id=12345)  # noqa: SLF001


def test_configure_github_repository_controls_verify_only(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify existing GitHub controls without applying writes or requiring admin."""
    module = load_script_module(monkeypatch, "configure_github_repository_controls")
    verifications: list[tuple[str, int]] = []

    monkeypatch.setattr(module, "_github_user_id", lambda _reviewer: 9444106)
    monkeypatch.setattr(
        module,
        "_repo_admin_allowed",
        lambda _repo: (_ for _ in ()).throw(AssertionError("admin checked")),
    )
    monkeypatch.setattr(
        module,
        "_main_ruleset",
        lambda _repo: (_ for _ in ()).throw(AssertionError("ruleset read")),
    )
    monkeypatch.setattr(
        module,
        "_verify_applied_controls",
        lambda repo, reviewer_id, **kwargs: (
            verifications.append((repo, reviewer_id))
            or {
                "prodEnvironment": "prod",
                "prodReviewerId": reviewer_id,
                "operationsAlertReconcileEnvironment": "operations-alert-reconcile",
                "operationsAlertReconcileReviewerId": reviewer_id,
            }
        ),
    )

    module.configure(
        "example/repo", "Kravalg", apply=False, verify_only=True, promotion_app_id=12345
    )
    rendered = json.loads(capsys.readouterr().out)
    assert rendered == {  # nosec B101
        "verification": {
            "prodEnvironment": "prod",
            "prodReviewerId": 9444106,
            "operationsAlertReconcileEnvironment": "operations-alert-reconcile",
            "operationsAlertReconcileReviewerId": 9444106,
        }
    }

    assert (  # nosec B101
        module.main(
            ["--promotion-app-id", "12345", "--repo", "example/repo", "--verify-only"]
        )
        == 0
    )
    rendered = json.loads(capsys.readouterr().out)
    assert rendered["verification"]["prodReviewerId"] == 9444106  # nosec B101
    assert verifications == [  # nosec B101
        ("example/repo", 9444106),
        ("example/repo", 9444106),
    ]


def test_required_status_check_contract_matches_docs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep the branch-protection helper and docs in sync."""
    controls_module = load_script_module(
        monkeypatch, "configure_github_repository_controls"
    )
    guardrails_doc = (PROJECT_ROOT / "docs/ci-guardrails.md").read_text(
        encoding="utf-8"
    )
    quality_gates_doc = (PROJECT_ROOT / "docs/ci-quality-gates.md").read_text(
        encoding="utf-8"
    )
    operating_evidence_doc = (
        PROJECT_ROOT / "docs/well-architected-operating-evidence.md"
    ).read_text(encoding="utf-8")
    implementation_readiness_report = (
        PROJECT_ROOT
        / "specs"
        / "issue-17-well-architected-5-of-5"
        / "implementation-readiness-report.md"
    ).read_text(encoding="utf-8")
    external_control_path = (
        PROJECT_ROOT
        / "specs"
        / "issue-17-well-architected-5-of-5"
        / "external-control-evidence-2026-05-17.json"
    )
    external_control_evidence = json.loads(
        external_control_path.read_text(encoding="utf-8")
    )
    required_checks_section = guardrails_doc.split("## Required PR checks", 1)[1].split(
        "### Same-repo privileged check contract", 1
    )[0]
    documented_checks = [
        line.split("`", 2)[1]
        for line in required_checks_section.splitlines()
        if line.startswith("| `")
    ]
    quality_required_checks_section = quality_gates_doc.split(
        "## PR-blocking checks", 1
    )[1].split("## Scheduled quality monitoring", 1)[0]
    quality_documented_checks = [
        line.split("`", 2)[1]
        for line in quality_required_checks_section.splitlines()
        if line.startswith("| `")
    ]

    required_checks = controls_module.REQUIRED_STATUS_CHECKS
    assert documented_checks == list(required_checks)  # nosec B101
    assert quality_documented_checks == list(required_checks)  # nosec B101
    # Archived May evidence records the checks enforced at that time.
    historical_checks = tuple(
        context for context in required_checks if context != "Governance Promotion"
    )
    required_check_text = (
        ", ".join(historical_checks[:-1]) + f", and {historical_checks[-1]}"
    )
    branch_protection_control = next(
        control
        for control in external_control_evidence["controls"]
        if control["id"] == "branch_protection"
    )
    production_approval_control = next(
        control
        for control in external_control_evidence["controls"]
        if control["id"] == "production_approval"
    )
    assert external_control_evidence["unresolvedControlIds"] == []  # nosec B101
    assert branch_protection_control["status"] == "passed"  # nosec B101
    assert production_approval_control["status"] == "passed"  # nosec B101
    for control in (branch_protection_control, production_approval_control):
        evidence_text = " ".join(control["evidence"])
        assert "--verify-only" in evidence_text  # nosec B101
    assert required_check_text in " ".join(  # nosec B101
        branch_protection_control["evidence"]
    )
    assert (  # nosec B101
        f"Active `main` ruleset requires {required_check_text}."
        in operating_evidence_doc
    )
    normalized_readiness_report = " ".join(implementation_readiness_report.split())
    assert (  # nosec B101
        f"active `main` ruleset requires {required_check_text}."
        in normalized_readiness_report
    )


def test_configure_github_repository_controls_api_helpers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover gh api parsing, ruleset lookup, and reviewer resolution paths."""
    module = load_script_module(monkeypatch, "configure_github_repository_controls")
    calls: list[tuple[list[str], str | None]] = []
    responses = [
        '{"ok": true}',
        "",
        '"scalar"',
        '[{"name":"other"},{"name":"main","target":"branch","id":123}]',
        '{"id":123,"rules":[{"type":"deletion"}]}',
        '{"not":"a-list"}',
        '["invalid", {"name":"main","target":"branch","id":"not-int"}]',
        '{"id":9444106}',
        "{}",
        "[]",
        '{"permissions":{"admin":true}}',
        '{"permissions":{"admin":false}}',
        '{"permissions":{}}',
    ]

    def fake_run(command, input=None, check=None, capture_output=None, text=None):
        calls.append((command, input))
        return subprocess.CompletedProcess(command, 0, stdout=responses.pop(0))

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    assert module._run_gh_api(["repos/example/repo"]) == {"ok": True}  # nosec B101
    assert (  # nosec B101
        module._run_gh_api(["repos/example/repo"], input_payload={"x": 1}) == {}
    )
    assert module._run_gh_api(["repos/example/repo"]) == {}  # nosec B101
    assert module._main_ruleset("example/repo") == {  # nosec B101
        "id": 123,
        "rules": [{"type": "deletion"}],
    }
    assert module._main_ruleset("example/repo") is None  # nosec B101
    assert module._main_ruleset("example/repo") is None  # nosec B101
    assert module._github_user_id("Kravalg") == 9444106  # nosec B101
    with pytest.raises(ValueError, match="Could not resolve"):
        module._github_user_id("missing")
    assert module._repo_admin_allowed("example/repo") is False  # nosec B101  # noqa: SLF001
    assert module._repo_admin_allowed("example/repo") is True  # nosec B101  # noqa: SLF001
    assert module._repo_admin_allowed("example/repo") is False  # nosec B101  # noqa: SLF001
    assert module._repo_admin_allowed("example/repo") is False  # nosec B101  # noqa: SLF001
    assert calls[1][1] == '{"x": 1}'  # nosec B101

    def failing_run(command, input=None, check=None, capture_output=None, text=None):
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="denied")

    monkeypatch.setattr(module.subprocess, "run", failing_run)
    with pytest.raises(RuntimeError, match="denied"):
        module._run_gh_api(["repos/example/repo"])


def test_configure_github_repository_controls_apply_paths(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Apply existing and new ruleset paths through gh api wrappers."""
    module = load_script_module(monkeypatch, "configure_github_repository_controls")
    calls: list[tuple[list[str], dict]] = []
    verifications: list[tuple[str, int]] = []
    existing = {"id": 123, "rules": "invalid"}

    monkeypatch.setattr(module, "_repo_admin_allowed", lambda _repo: True)
    monkeypatch.setattr(module, "_github_user_id", lambda _reviewer: 9444106)
    monkeypatch.setattr(
        module,
        "_verify_applied_controls",
        lambda repo, reviewer_id, **kwargs: (
            verifications.append((repo, reviewer_id)) or {"verified": True}
        ),
    )
    monkeypatch.setattr(
        module,
        "prod_environment_payload",
        lambda reviewer_id: {"environment": "prod", "reviewerId": reviewer_id},
    )
    monkeypatch.setattr(
        module,
        "operations_alert_reconcile_environment_payload",
        lambda reviewer_id: {
            "environment": "operations-alert-reconcile",
            "reviewerId": reviewer_id,
        },
    )

    def fake_run_gh_api(args, *, input_payload=None):
        calls.append((list(args), dict(input_payload or {})))
        return {"total_count": 0, "branch_policies": []} if len(args) == 1 else {}

    monkeypatch.setattr(module, "_run_gh_api", fake_run_gh_api)
    monkeypatch.setattr(module, "_main_ruleset", lambda _repo: existing)

    module.configure("example/repo", "Kravalg", apply=True, promotion_app_id=12345)
    assert calls[0][0] == [  # nosec B101
        "repos/example/repo/rulesets/123",
        "--method",
        "PUT",
    ]
    assert calls[1][0] == [  # nosec B101
        "repos/example/repo/environments/prod",
        "--method",
        "PUT",
    ]
    assert calls[2][0] == [  # nosec B101
        "repos/example/repo/environments/operations-alert-reconcile",
        "--method",
        "PUT",
    ]
    assert calls[1][1] == {"environment": "prod", "reviewerId": 9444106}  # nosec B101
    assert calls[2][1] == {  # nosec B101
        "environment": "operations-alert-reconcile",
        "reviewerId": 9444106,
    }
    rendered = json.loads(capsys.readouterr().out)
    assert rendered["prodEnvironment"]["environment"] == "prod"  # nosec B101
    assert rendered["operationsAlertReconcileEnvironment"]["environment"] == (  # nosec B101
        "operations-alert-reconcile"
    )
    assert rendered["verification"] == {"verified": True}  # nosec B101
    assert verifications == [("example/repo", 9444106)]  # nosec B101

    calls.clear()
    verifications.clear()
    monkeypatch.setattr(module, "_main_ruleset", lambda _repo: None)
    module.configure("example/repo", "Kravalg", apply=True, promotion_app_id=12345)
    assert calls[0][0] == ["repos/example/repo/rulesets", "--method", "POST"]  # nosec B101
    assert calls[1][0] == [  # nosec B101
        "repos/example/repo/environments/prod",
        "--method",
        "PUT",
    ]
    assert calls[2][0] == [  # nosec B101
        "repos/example/repo/environments/operations-alert-reconcile",
        "--method",
        "PUT",
    ]
    assert calls[1][1] == {"environment": "prod", "reviewerId": 9444106}  # nosec B101
    assert calls[2][1] == {  # nosec B101
        "environment": "operations-alert-reconcile",
        "reviewerId": 9444106,
    }
    assert verifications == [("example/repo", 9444106)]  # nosec B101


def test_configure_github_repository_controls_apply_requires_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fail before mutating repository controls when the token is not an admin."""
    module = load_script_module(monkeypatch, "configure_github_repository_controls")
    calls: list[list[str]] = []

    monkeypatch.setattr(module, "_repo_admin_allowed", lambda _repo: False)
    monkeypatch.setattr(
        module,
        "_main_ruleset",
        lambda _repo: (_ for _ in ()).throw(AssertionError("ruleset read")),
    )
    monkeypatch.setattr(
        module,
        "_github_user_id",
        lambda _reviewer: (_ for _ in ()).throw(AssertionError("reviewer read")),
    )

    def fake_run_gh_api(args, *, input_payload=None):
        calls.append(list(args))
        return {}

    monkeypatch.setattr(module, "_run_gh_api", fake_run_gh_api)

    with pytest.raises(RuntimeError, match="repository admin rights"):
        module.configure("example/repo", "Kravalg", apply=True, promotion_app_id=12345)
    assert calls == []  # nosec B101


def test_configure_github_repository_controls_main_reports_errors(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Return a non-zero exit when GitHub rejects the admin update."""
    module = load_script_module(monkeypatch, "configure_github_repository_controls")

    def fail_configure(*_args, **_kwargs):
        raise RuntimeError("admin required")

    monkeypatch.setattr(module, "configure", fail_configure)

    assert (
        module.main(
            ["--promotion-app-id", "12345", "--repo", "example/repo", "--apply"]
        )
        == 1
    )  # nosec B101
    assert "error:" in capsys.readouterr().err  # nosec B101


def test_prepare_docker_context_main_bootstraps_and_rejects_invalid_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Create the local Docker context safely and reject invalid .env paths."""
    module = load_script_module(monkeypatch, "prepare_docker_context")
    home_dir = tmp_path / "home"
    repo_dir = tmp_path / "repo"
    home_dir.mkdir()
    repo_dir.mkdir()
    monkeypatch.setenv("HOME", str(home_dir))
    monkeypatch.chdir(repo_dir)

    aws_marker = home_dir / ".aws"
    aws_target = tmp_path / "aws-target"
    aws_target.mkdir()
    aws_marker.symlink_to(aws_target, target_is_directory=True)
    assert module.main() == 1
    assert "~/.aws must be a regular directory" in capsys.readouterr().err
    aws_marker.unlink()

    aws_marker.write_text("not-a-directory\n", encoding="utf-8")
    assert module.main() == 1
    assert "~/.aws must be a regular directory" in capsys.readouterr().err
    aws_marker.unlink()

    assert module.main() == 1
    assert ".env.empty not found" in capsys.readouterr().err

    (repo_dir / ".env.empty").write_text("KEY=value\n", encoding="utf-8")
    target_env = tmp_path / "target.env"
    target_env.write_text("TARGET=value\n", encoding="utf-8")
    (repo_dir / ".env").symlink_to(target_env)
    assert module.main() == 1
    assert ".env must be a regular file" in capsys.readouterr().err
    (repo_dir / ".env").unlink()

    missing_env_target = tmp_path / "missing.env"
    (repo_dir / ".env").symlink_to(missing_env_target)
    assert module.main() == 1
    assert ".env must be a regular file" in capsys.readouterr().err
    (repo_dir / ".env").unlink()

    backend_target = tmp_path / "backend-target"
    backend_target.mkdir()
    (repo_dir / ".pulumi-backend").symlink_to(backend_target, target_is_directory=True)
    assert module.main() == 1
    assert ".pulumi-backend must be a regular directory" in capsys.readouterr().err
    (repo_dir / ".pulumi-backend").unlink()

    assert module.main() == 0
    assert (home_dir / ".aws").is_dir()
    assert (repo_dir / ".env").read_text(encoding="utf-8") == "KEY=value\n"
    assert (repo_dir / ".pulumi-backend").is_dir()
    (repo_dir / ".env").write_text("LOCAL=value\n", encoding="utf-8")
    assert module.main() == 0
    assert (repo_dir / ".env").read_text(encoding="utf-8") == "LOCAL=value\n"


def test_prepare_docker_context_helpers_reject_non_directories(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Exercise helper guards that reject symlinks and non-directory paths."""
    module = load_script_module(monkeypatch, "prepare_docker_context")
    regular_dir = tmp_path / "regular-dir"
    regular_dir.mkdir()
    symlink_dir = tmp_path / "symlink-dir"
    symlink_dir.symlink_to(regular_dir, target_is_directory=True)
    plain_file = tmp_path / "plain-file"
    plain_file.write_text("x\n", encoding="utf-8")

    assert module._is_regular_directory_path(regular_dir, "regular-dir") is True
    assert module._is_regular_directory_path(symlink_dir, "symlink-dir") is False

    with pytest.raises(NotADirectoryError):
        module._ensure_dir(symlink_dir, 0o700)
    with pytest.raises(NotADirectoryError):
        module._ensure_dir(plain_file, 0o700)


def test_prepare_policy_pack_helpers_and_main_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Cover policy-pack bootstrap success and failure paths."""
    module = load_script_module(monkeypatch, "prepare_policy_pack")
    policy_dir = tmp_path / "policy"
    policy_dir.mkdir()
    policy_link = policy_dir / ".venv"
    policy_link.mkdir()
    with pytest.raises(SystemExit, match="1"):
        module._link_policy_venv(tmp_path / "shared-venv", policy_link)
    assert "must be a symlink" in capsys.readouterr().err
    policy_link.rmdir()

    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0),
    )
    assert module._imports_available(tmp_path / "python", tmp_path) is True
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 1),
    )
    assert module._imports_available(tmp_path / "python", tmp_path) is False

    repo_dir = tmp_path / "repo"
    repo_policy_dir = repo_dir / "policy"
    repo_policy_dir.mkdir(parents=True)
    policy_venv = tmp_path / "policy-venv"
    policy_python = policy_venv / "bin" / "python"
    policy_python.parent.mkdir(parents=True)
    policy_python.write_text("#!/usr/bin/env python3\n", encoding="utf-8")
    os.chmod(policy_python, 0o755)
    monkeypatch.setattr(module, "repo_root", lambda _: repo_dir)
    monkeypatch.setenv("POLICY_VENV", str(policy_venv))

    assert module.main() == 1
    assert "policy requirements file not found" in capsys.readouterr().err

    requirements_file = repo_policy_dir / "requirements.txt"
    requirements_file.write_text("pulumi-policy\n", encoding="utf-8")
    policy_python.unlink()
    assert module.main() == 1
    assert "policy interpreter not found" in capsys.readouterr().err

    policy_python.write_text("#!/usr/bin/env python3\n", encoding="utf-8")
    os.chmod(policy_python, 0o755)
    run_calls: list[list[str]] = []
    availability = iter([False, True])
    monkeypatch.setattr(module, "_imports_available", lambda *args: next(availability))
    monkeypatch.setattr(
        module,
        "run",
        lambda command, **kwargs: (
            run_calls.append(command) or subprocess.CompletedProcess(command, 0)
        ),
    )
    assert module.main() == 0
    assert run_calls == [["uv", "sync", "--frozen", "--all-groups"]]
    assert (repo_policy_dir / ".venv").is_symlink()

    run_calls.clear()
    monkeypatch.setattr(module, "_imports_available", lambda *args: True)
    assert module.main() == 0
    assert run_calls == []

    monkeypatch.setattr(module, "_imports_available", lambda *args: False)
    assert module.main() == 1
    assert "shared policy interpreter is missing" in capsys.readouterr().err


def test_validate_repository_catalogs_main_validates_default_catalogs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Validate committed repository catalog files against schema and loader rules."""
    module = load_script_module(monkeypatch, "validate_repository_catalogs")
    repo_dir = tmp_path / "repo"
    pulumi_dir = repo_dir / "pulumi"
    pulumi_dir.mkdir(parents=True)
    schema_path = pulumi_dir / "repositories.schema.json"
    schema_path.write_text(
        (PROJECT_ROOT / "pulumi" / "repositories.schema.json").read_text(
            encoding="utf-8"
        ),
        encoding="utf-8",
    )
    catalog_path = pulumi_dir / "repositories.example.json"
    catalog_path.write_text(
        json.dumps(
            {
                "$schema": "./repositories.schema.json",
                "repositories": [
                    {
                        "name": "user-service-infrastructure",
                        "defaultBranch": "main",
                        "project": "user-service",
                        "owner": "team-user-service",
                        "lifecycleState": "active",
                        "lastReviewed": "2026-04-27",
                        "expectedEnvironments": 2,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(module, "ROOT_DIR", repo_dir)

    assert module.repository_catalog_paths(repo_dir) == [catalog_path]  # nosec B101
    assert module.validate_catalogs(  # nosec B101
        [catalog_path], schema_path
    ) == [catalog_path]
    assert module.catalog_fanout_report(catalog_path, schema_path) == {  # nosec B101
        "backupPlans": 1,
        "backupSelections": 2,
        "backupVaults": 1,
        "budgets": 1,
        "cloudTrailTrails": 1,
        "configDeliveryChannels": 1,
        "configRecorders": 1,
        "costAllocationTags": 0,
        "costAnomalyMonitors": 1,
        "costAnomalySubscriptions": 1,
        "ecrRepositories": 1,
        "environmentInstances": 2,
        "eventRules": 4,
        "guardDutyDetectors": 1,
        "iamRoles": 7,
        "kmsKeys": 3,
        "oidcProviders": 1,
        "repositories": 1,
        "s3Buckets": 8,
        "securityHubAccounts": 1,
        "snsSubscriptions": 1,
        "snsTopics": 1,
        "sqsQueues": 1,
    }
    assert module._fanout_threshold_report(  # nosec B101
        {"s3Buckets": 6, "kmsKeys": 3},
        {"s3Buckets": 10, "kmsKeys": 2},
    ) == {
        "kmsKeys": {
            "current": 3,
            "max": 2,
            "overBy": 1,
            "remaining": 0,
            "status": "exceeded",
        },
        "s3Buckets": {
            "current": 6,
            "max": 10,
            "overBy": 0,
            "remaining": 4,
            "status": "ok",
        },
    }
    assert module.main([]) == 0  # nosec B101
    assert module.main(["--fanout-report"]) == 0  # nosec B101
    assert module.main(["--fanout-report", "--max-s3-buckets", "1"]) == 1  # nosec B101
    assert module.main(["--fanout-report", "--max-budgets", "0"]) == 1  # nosec B101

    captured = capsys.readouterr()
    output = captured.out
    assert f"validated repository catalog: {catalog_path}" in output  # nosec B101
    assert "repository fanout estimate" in output  # nosec B101
    assert "repository fanout thresholds" in output  # nosec B101
    assert '"current": 8' in output  # nosec B101
    assert '"remaining": 192' in output  # nosec B101
    assert "s3Buckets fanout" in captured.err  # nosec B101
    assert "budgets fanout" in captured.err  # nosec B101
    assert "cloudTrailTrails" in output  # nosec B101
    assert "guardDutyDetectors" in output  # nosec B101


def test_validate_repository_catalogs_reports_schema_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Schema failures should identify the invalid catalog path."""
    module = load_script_module(monkeypatch, "validate_repository_catalogs")
    catalog_path = tmp_path / "repositories.json"
    catalog_path.write_text(
        json.dumps({"repositories": [{"name": 123}]}),
        encoding="utf-8",
    )
    schema_path = PROJECT_ROOT / "pulumi" / "repositories.schema.json"

    assert module._json_pointer(["repositories", 0, "name"]) == (  # nosec B101
        "$.repositories[0].name"
    )
    assert module.main(["--schema", str(schema_path), str(catalog_path)]) == 1  # nosec B101

    error_output = capsys.readouterr().err
    assert str(catalog_path) in error_output  # nosec B101
    assert "$.repositories[0]" in error_output  # nosec B101


def test_validate_repository_catalogs_reports_semantic_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Loader-level checks should still catch schema-valid duplicate names."""
    module = load_script_module(monkeypatch, "validate_repository_catalogs")
    catalog_path = tmp_path / "repositories.json"
    catalog_path.write_text(
        json.dumps({"repositories": ["Repo", "repo"]}),
        encoding="utf-8",
    )
    schema_path = PROJECT_ROOT / "pulumi" / "repositories.schema.json"

    with pytest.raises(ValueError, match="must be unique"):
        module.validate_catalog(catalog_path, schema_path)

    catalog_path.write_text(
        json.dumps(
            {
                "repositories": [
                    {
                        "name": "repo",
                        "lifecycleState": "unknown",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="lifecycleState"):
        module.validate_catalog(catalog_path, schema_path)


def test_validate_repository_catalogs_semantic_helpers_reject_bad_inputs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Cover semantic guardrails that usually sit behind schema validation."""
    module = load_script_module(monkeypatch, "validate_repository_catalogs")

    assert module._repository_name({"name": " repo "}) == "repo"  # nosec B101
    module._validate_repository_mapping({"name": "repo"})

    with pytest.raises(ValueError, match="blank value"):
        module._required_non_blank_string(" ", "blank value")
    with pytest.raises(ValueError, match="string or an object"):
        module._repository_name(123)
    with pytest.raises(ValueError, match="must be a list"):
        module._validate_loader_semantics({"repositories": "repo"})
    with pytest.raises(ValueError, match="lastReviewed"):
        module._validate_repository_mapping(
            {"name": "repo", "lastReviewed": "27-04-2026"}
        )
    with pytest.raises(ValueError, match="lastReviewed"):
        module._validate_repository_mapping(
            {"name": "repo", "lastReviewed": "20260427"}
        )
    with pytest.raises(ValueError, match="lastReviewed"):
        module._validate_repository_mapping(
            {"name": "repo", "lastReviewed": "2026-02-30"}
        )
    with pytest.raises(ValueError, match="lifecycleState"):
        module._validate_repository_mapping(
            {"name": "repo", "lifecycleState": "unknown"}
        )
    with pytest.raises(ValueError, match="expectedEnvironments"):
        module._validate_repository_mapping({"name": "repo", "expectedEnvironments": 0})
    with pytest.raises(ValueError, match="expectedEnvironments"):
        module._validate_repository_mapping(
            {"name": "repo", "expectedEnvironments": True}
        )
    with pytest.raises(ValueError, match="must be a list"):
        module.estimate_fanout({"repositories": "repo"})
    assert (  # nosec B101
        module.estimate_fanout({"repositories": ["repo"]})["environmentInstances"] == 2
    )
    assert (  # nosec B101
        module.estimate_fanout(
            {"repositories": [{"name": "repo", "expectedEnvironments": "2"}]}
        )["environmentInstances"]
        == 2
    )

    # _validate_unique_projects skips non-Mapping items and items whose
    # ``project`` is missing/blank/non-str without raising (defensive branches
    # that normally sit behind schema validation).
    module._validate_unique_projects(
        [
            "not-a-mapping",
            {"name": "no-project"},
            {"name": "blank-project", "project": "   "},
            {"name": "non-str-project", "project": 123},
            {"name": "ok", "project": "ok"},
        ]
    )

    # estimate_governance_fanout rejects a non-list ``repositories`` payload.
    with pytest.raises(ValueError, match="must be a list"):
        module.estimate_governance_fanout({"repositories": "repo"})

    # The public governance_quota_report alias delegates to the private impl.
    sample_report = {"iamRoles": 8, "managedPolicies": 7, "managedPoliciesPerRole": 7}
    assert module.governance_quota_report(sample_report) == (  # nosec B101
        module._governance_quota_report(sample_report)
    )

    monkeypatch.setattr(module, "validate_catalog", lambda *_args: None)
    monkeypatch.setattr(module, "_load_json", lambda _path: [])
    with pytest.raises(ValueError, match="must be an object"):
        module.catalog_fanout_report(
            tmp_path / "repositories.json",
            tmp_path / "schema.json",
        )


def test_validate_repository_catalogs_handles_empty_and_invalid_inputs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The CLI should fail clearly when no catalogs or malformed JSON are present."""
    module = load_script_module(monkeypatch, "validate_repository_catalogs")
    repo_dir = tmp_path / "repo"
    (repo_dir / "pulumi").mkdir(parents=True)
    monkeypatch.setattr(module, "ROOT_DIR", repo_dir)

    assert module.main([]) == 1  # nosec B101
    assert "no repository catalog JSON files found" in capsys.readouterr().err  # nosec B101

    schema_path = PROJECT_ROOT / "pulumi" / "repositories.schema.json"
    bad_catalog = tmp_path / "repositories.bad.json"
    bad_catalog.write_text("{not-json", encoding="utf-8")

    assert module.main(["--schema", str(schema_path), str(bad_catalog)]) == 1  # nosec B101
    assert "Expecting property name" in capsys.readouterr().err  # nosec B101

    invalid_schema = tmp_path / "repositories.schema.json"
    invalid_schema.write_text(json.dumps({"type": 123}), encoding="utf-8")
    valid_catalog = tmp_path / "repositories.json"
    valid_catalog.write_text(
        json.dumps({"repositories": ["user-service-infrastructure"]}),
        encoding="utf-8",
    )

    assert module.main(["--schema", str(invalid_schema), str(valid_catalog)]) == 1  # nosec B101
    error_output = capsys.readouterr().err
    assert str(invalid_schema) in error_output  # nosec B101
    assert "invalid repository catalog schema" in error_output  # nosec B101


def _write_governance_catalog(
    pulumi_dir: Path,
    repositories: list[dict[str, object]],
) -> Path:
    """Write a governance-kind catalog and its schema into ``pulumi_dir``."""
    pulumi_dir.mkdir(parents=True, exist_ok=True)
    schema_path = pulumi_dir / "repositories.schema.json"
    schema_path.write_text(
        (PROJECT_ROOT / "pulumi" / "repositories.schema.json").read_text(
            encoding="utf-8"
        ),
        encoding="utf-8",
    )
    catalog_path = pulumi_dir / "repositories.governance.json"
    catalog_path.write_text(
        json.dumps(
            {"$schema": "./repositories.schema.json", "repositories": repositories}
        ),
        encoding="utf-8",
    )
    return catalog_path


def test_validate_repository_catalogs_governance_fanout_within_thresholds(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Governance catalogs use governance-specific fanout, not the central one."""
    module = load_script_module(monkeypatch, "validate_repository_catalogs")
    pulumi_dir = tmp_path / "repo" / "pulumi"
    catalog_path = _write_governance_catalog(
        pulumi_dir,
        [
            {
                "name": "user-service-infrastructure",
                "project": "user-service-infrastructure",
                "expectedEnvironments": 2,
            }
        ],
    )
    schema_path = pulumi_dir / "repositories.schema.json"

    assert module._catalog_kind(catalog_path) == "governance"  # nosec B101
    assert (
        module._catalog_kind(  # nosec B101
            pulumi_dir / "repositories.bootstrap.json"
        )
        == "deployment"
    )

    report = module.catalog_fanout_report(catalog_path, schema_path)
    # No central-stack resources leak into the governance fanout.
    assert "budgets" not in report  # nosec B101
    assert "guardDutyDetectors" not in report  # nosec B101
    assert "oidcProviders" not in report  # nosec B101
    assert report["repositories"] == 1  # nosec B101
    # iamRoles = 3 (trio) + 2 (config-read suffixes) + 1 (replication) per repo.
    assert report["iamRoles"] == 6  # nosec B101
    assert report["managedPolicies"] == 2  # nosec B101
    assert report["secrets"] == 2  # nosec B101

    quota = module._governance_quota_report(report)
    assert quota["iamRoles"]["limit"] == 1000  # nosec B101
    assert quota["managedPolicies"]["limit"] == 1500  # nosec B101
    assert quota["managedPoliciesPerRole"]["current"] == 2  # nosec B101
    assert quota["managedPoliciesPerRole"]["limit"] == 10  # nosec B101
    assert quota["managedPoliciesPerRole"]["status"] == "ok"  # nosec B101

    assert module.main(["--fanout-report", str(catalog_path)]) == 0  # nosec B101
    output = capsys.readouterr().out
    assert "governance fanout estimate" in output  # nosec B101
    assert "governance quota headroom" in output  # nosec B101
    assert '"managedPoliciesPerRole"' in output  # nosec B101


@pytest.mark.parametrize("limit, expected_exit", [(1, 1), (2, 0)])
def test_validate_repository_catalogs_governance_configuration_quota_cli(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    limit: int,
    expected_exit: int,
) -> None:
    """Keep the public secret-object quota flag and its exact boundary behavior."""
    module = load_script_module(monkeypatch, "validate_repository_catalogs")
    catalog_path = _write_governance_catalog(
        tmp_path / "pulumi",
        [{"name": "alpha-infrastructure", "project": "alpha-infrastructure"}],
    )
    assert (
        module.main(
            [
                "--fanout-report",
                "--max-governance-secrets",
                str(limit),
                str(catalog_path),
            ]
        )
        == expected_exit
    )
    output = capsys.readouterr()
    prefix = f"governance fanout thresholds for {catalog_path}: "
    report = json.loads(
        next(
            line.removeprefix(prefix)
            for line in output.out.splitlines()
            if line.startswith(prefix)
        )
    )
    assert report["secrets"] == {
        "current": 2,
        "max": limit,
        "overBy": max(2 - limit, 0),
        "remaining": max(limit - 2, 0),
        "status": "exceeded" if expected_exit else "ok",
    }
    assert output.err == (
        f"error: {catalog_path}: secrets fanout 2 exceeds {limit}\n"
        if expected_exit
        else ""
    )


def test_validate_repository_catalogs_governance_single_repo_scales_linearly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A one-repo governance catalog still validates and scales linearly."""
    module = load_script_module(monkeypatch, "validate_repository_catalogs")
    pulumi_dir = tmp_path / "repo" / "pulumi"
    one = _write_governance_catalog(
        pulumi_dir,
        [{"name": "alpha-infrastructure", "project": "alpha-infrastructure"}],
    )
    schema_path = pulumi_dir / "repositories.schema.json"
    one_report = module.catalog_fanout_report(one, schema_path)
    assert one_report["iamRoles"] == 6  # nosec B101
    assert one_report["managedPolicies"] == 2  # nosec B101
    assert one_report["secrets"] == 2  # nosec B101

    two = _write_governance_catalog(
        pulumi_dir,
        [
            {"name": "alpha-infrastructure", "project": "alpha-infrastructure"},
            {"name": "beta-infrastructure", "project": "beta-infrastructure"},
        ],
    )
    two_report = module.catalog_fanout_report(two, schema_path)
    assert two_report["iamRoles"] == 12  # nosec B101
    assert two_report["managedPolicies"] == 4  # nosec B101
    assert two_report["secrets"] == 4  # nosec B101


def test_validate_repository_catalogs_rejects_duplicate_project(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Two repository names with the same canonical token must fail validation."""
    module = load_script_module(monkeypatch, "validate_repository_catalogs")
    pulumi_dir = tmp_path / "repo" / "pulumi"
    catalog_path = _write_governance_catalog(
        pulumi_dir,
        [
            {"name": "alpha.infrastructure", "project": "first"},
            {"name": "alpha-infrastructure", "project": "second"},
        ],
    )
    schema_path = pulumi_dir / "repositories.schema.json"
    with pytest.raises(ValueError, match="project values must be unique"):
        module.validate_catalog(catalog_path, schema_path)


def test_validate_repository_catalogs_rejects_overlong_config_read_role(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A repo whose LONGEST rendered role exceeds 64 chars fails validation (F4).

    The longest rendered role is the config-read role
    ``GitHubCiConfigRead-{project}-prod-preview`` = 19 (prefix) + len(project) +
    13 (``-prod-preview``) = 32 + len(project). The 64-char limit therefore caps
    ``project`` at 32, not the 51 the old ``{project}-prod-preview`` guard allowed.
    """
    module = load_script_module(monkeypatch, "validate_repository_catalogs")
    pulumi_dir = tmp_path / "repo" / "pulumi"
    schema_path = pulumi_dir / "repositories.schema.json"

    # 33 chars -> config-read role 32 + 33 = 65 > 64 -> rejected.
    overlong = "a" * 33
    catalog_path = _write_governance_catalog(
        pulumi_dir,
        [{"name": overlong, "project": overlong}],
    )
    with pytest.raises(ValueError, match="GitHubCiConfigRead"):
        module.validate_catalog(catalog_path, schema_path)

    # The boundary repo (32 chars -> 32 + 32 = 64) is exactly at the limit and
    # passes.
    edge = "b" * 32
    ok_catalog = _write_governance_catalog(
        pulumi_dir,
        [{"name": edge, "project": edge}],
    )
    module.validate_catalog(ok_catalog, schema_path)


def test_validate_repository_catalogs_rejects_name_old_guard_missed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A name the OLD ``{project}-prod-preview`` guard accepted is now rejected (F4).

    A 40-char name passed the old guard (40 + 13 = 53 <= 64) yet produces the
    config-read role ``GitHubCiConfigRead-<40>-prod-preview`` = 72 chars, which
    fails at apply. The corrected guard rejects it at catalog time.
    """
    module = load_script_module(monkeypatch, "validate_repository_catalogs")
    pulumi_dir = tmp_path / "repo" / "pulumi"
    schema_path = pulumi_dir / "repositories.schema.json"

    name = "a" * 40
    # The old guard would have accepted this name (project-prod-preview <= 64).
    assert len(f"{name}-prod-preview") <= 64  # nosec B101
    # But the actual config-read role overshoots.
    longest = module._longest_governance_role_name(name)
    assert longest == f"GitHubCiConfigRead-{name}-prod-preview"  # nosec B101
    assert len(longest) == 72  # nosec B101

    catalog_path = _write_governance_catalog(
        pulumi_dir,
        [{"name": name, "project": name}],
    )
    with pytest.raises(ValueError, match="GitHubCiConfigRead"):
        module.validate_catalog(catalog_path, schema_path)


def test_validate_repository_catalogs_governance_role_name_helpers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The sanitize + role-name helpers mirror the component derivation."""
    module = load_script_module(monkeypatch, "validate_repository_catalogs")
    assert (  # nosec B101
        module._sanitize_project_component("User.Service-Infra") == "user-service-infra"
    )
    # The rendered role names cover the deploy trio per stack and every
    # config-read suffix; the longest is the config-read prod-preview role.
    rendered = module._rendered_governance_role_names("repo")
    assert "GitHubCiPreview-repo-test" in rendered  # nosec B101
    assert "GitHubCiApply-repo-prod" in rendered  # nosec B101
    assert "GitHubCiDrift-repo-test" in rendered  # nosec B101
    assert "GitHubCiConfigRead-repo-test-pr" in rendered  # nosec B101
    assert "GitHubCiConfigRead-repo-prod-preview" in rendered  # nosec B101
    assert (  # nosec B101
        module._longest_governance_role_name("repo")
        == "GitHubCiConfigRead-repo-prod-preview"
    )
    # Config-read prod-preview = 19 + len(project) + 13 -> project capped at 32.
    assert len(module._longest_governance_role_name("c" * 32)) == 64  # nosec B101
    assert len(module._longest_governance_role_name("c" * 33)) == 65  # nosec B101


def test_validate_repository_catalogs_deployment_fanout_unchanged(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The governance addition must not loosen the deployment-catalog guard."""
    module = load_script_module(monkeypatch, "validate_repository_catalogs")
    pulumi_dir = tmp_path / "repo" / "pulumi"
    pulumi_dir.mkdir(parents=True)
    schema_path = pulumi_dir / "repositories.schema.json"
    schema_path.write_text(
        (PROJECT_ROOT / "pulumi" / "repositories.schema.json").read_text(
            encoding="utf-8"
        ),
        encoding="utf-8",
    )
    catalog_path = pulumi_dir / "repositories.bootstrap.json"
    catalog_path.write_text(
        json.dumps(
            {
                "$schema": "./repositories.schema.json",
                "repositories": [
                    {
                        "name": "bootstrap-infrastructure",
                        "project": "platform-bootstrap",
                        "expectedEnvironments": 2,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    report = module.catalog_fanout_report(catalog_path, schema_path)
    # Central-stack fanout is unchanged: iamRoles = 3 + 2*2, kmsKeys 1 + 1*2.
    assert report["iamRoles"] == 7  # nosec B101
    assert report["kmsKeys"] == 3  # nosec B101
    assert report["budgets"] == 1  # nosec B101
    assert "managedPolicies" not in report  # nosec B101
    assert "secrets" not in report  # nosec B101
    # Default per-environment fanout constant is untouched.
    assert module.PER_ENVIRONMENT_FANOUT == {  # nosec B101
        "s3Buckets": 2,
        "kmsKeys": 1,
        "iamRoles": 2,
        "backupSelections": 1,
    }


def test_publish_pulumi_preview_summary_main_handles_backend_and_summary_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Run the preview summary wrapper across its guarded execution paths."""
    module = load_script_module(monkeypatch, "publish_pulumi_preview_summary")
    repo_dir = tmp_path / "repo"
    preview_dir = repo_dir / ".artifacts" / "pulumi-preview"
    preview_dir.mkdir(parents=True)
    monkeypatch.setattr(module, "repo_root", lambda _: repo_dir)

    monkeypatch.setenv("PULUMI_REQUIRE_SHARED_BACKEND", "true")
    monkeypatch.delenv("PULUMI_BACKEND_URL", raising=False)
    assert module.main() == 1
    assert "privileged previews require a non-file" in capsys.readouterr().err

    run_calls: list[tuple[list[str], Path | None, dict[str, str]]] = []

    def fake_run(command, **kwargs):
        run_calls.append((command, kwargs.get("cwd"), kwargs["env"]))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(module, "run", fake_run)
    monkeypatch.setenv("PULUMI_REQUIRE_SHARED_BACKEND", "false")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert module.main() == 0
    assert run_calls[-1][0] == ["make", "test-preview"]
    assert run_calls[-1][1] == repo_dir
    assert run_calls[-1][2]["PULUMI_BACKEND_URL"] == "file:///workspace/.pulumi-backend"

    monkeypatch.setenv("PULUMI_BACKEND_URL", "")
    assert module.main() == 0
    assert run_calls[-1][2]["PULUMI_BACKEND_URL"] == "file:///workspace/.pulumi-backend"

    monkeypatch.setenv("PULUMI_BACKEND_URL", "s3://configured-backend")
    assert module.main() == 0
    assert run_calls[-1][2]["PULUMI_BACKEND_URL"] == "s3://configured-backend"

    monkeypatch.setenv("PULUMI_REQUIRE_SHARED_BACKEND", "true")
    monkeypatch.setenv("PULUMI_BACKEND_URL", "s3://shared-backend")
    monkeypatch.delenv("PULUMI_SECRETS_PROVIDER", raising=False)
    assert module.main() == 1  # nosec B101
    assert "privileged previews require an awskms://" in capsys.readouterr().err  # nosec B101

    monkeypatch.setenv(
        "PULUMI_SECRETS_PROVIDER",
        "awskms://alias/bootstrap-preview?region=eu-central-1",
    )
    assert module.main() == 0
    assert run_calls[-1][2]["PULUMI_BACKEND_URL"] == "s3://shared-backend"

    preview_summary = preview_dir / "summary.md"
    preview_summary.write_text("preview summary\n", encoding="utf-8")
    github_summary = tmp_path / "github-summary.md"
    github_summary.write_text("existing\n", encoding="utf-8")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(github_summary))
    assert module.main() == 0
    assert github_summary.read_text(encoding="utf-8") == "existing\npreview summary\n"

    preview_summary.unlink()
    assert module.main() == 0
    assert "without a rendered summary artifact" in github_summary.read_text(
        encoding="utf-8"
    )


def test_report_maintainability_trends_main_handles_git_and_wily_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Cover skipped and successful maintainability-report generation."""
    module = load_script_module(monkeypatch, "report_maintainability_trends")
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    monkeypatch.setattr(module, "repo_root", lambda _: repo_dir)
    monkeypatch.setenv("ROOT_DIR", str(repo_dir))
    monkeypatch.setenv("QUALITY_ARTIFACT_DIR", "reports")
    monkeypatch.setenv("WILY_TARGETS", "pulumi,policy")

    skip_calls: list[list[str]] = []

    def fake_skip_run(command, **kwargs):
        skip_calls.append(command)
        if command[:2] == ["git", "rev-parse"]:
            return subprocess.CompletedProcess(command, 1)
        if command[:4] == ["uv", "run", "radon", "mi"]:
            return subprocess.CompletedProcess(
                command, 0, stdout="pulumi/app.py - A (100.00)\n"
            )
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(module, "run", fake_skip_run)
    assert module.main() == 0
    skip_report = repo_dir / "reports" / "wily-rank.txt"
    skip_report_text = skip_report.read_text(encoding="utf-8")
    assert "Wily maintainability report skipped" in skip_report_text
    assert "Current maintainability snapshot from radon" in skip_report_text
    assert "pulumi/app.py - A (100.00)" in skip_report_text
    assert any(command[:4] == ["uv", "run", "radon", "mi"] for command in skip_calls)

    calls: list[list[str]] = []
    rank_stdout = "ranked output\n"
    cache_dir = repo_dir / "reports" / "wily-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "stale.txt").write_text("stale\n", encoding="utf-8")

    def fake_run(command, **kwargs):
        calls.append(command)
        if command[:3] == ["git", "rev-parse", "--is-inside-work-tree"]:
            return subprocess.CompletedProcess(command, 0)
        if command[:3] == ["git", "rev-parse", "--verify"]:
            return subprocess.CompletedProcess(command, 0)
        if "rank" in command:
            return subprocess.CompletedProcess(command, 0, stdout=rank_stdout)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(module, "run", fake_run)
    assert module.main() == 0
    monkeypatch.setenv("QUALITY_ARTIFACT_DIR", str(tmp_path / "absolute-reports"))
    assert module.main() == 0
    assert not cache_dir.joinpath("stale.txt").exists()
    assert (repo_dir / "reports" / "wily-rank.txt").read_text(
        encoding="utf-8"
    ) == rank_stdout
    assert any(
        command[:3] == ["uv", "run", "wily"] and "build" in command for command in calls
    )
    assert any(
        command[:3] == ["uv", "run", "wily"] and "rank" in command for command in calls
    )

    symlink_reports_dir = repo_dir / "symlink-reports"
    symlink_reports_dir.mkdir(parents=True, exist_ok=True)
    symlink_cache_target = tmp_path / "symlink-target"
    symlink_cache_target.write_text("stale\n", encoding="utf-8")
    symlink_cache_dir = symlink_reports_dir / "wily-cache"
    symlink_cache_dir.symlink_to(symlink_cache_target)
    monkeypatch.setenv("QUALITY_ARTIFACT_DIR", str(symlink_reports_dir))
    calls.clear()
    assert module.main() == 0
    assert not symlink_cache_dir.exists()


def test_report_maintainability_trends_snapshot_fallback_records_radon_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Keep fallback maintainability evidence useful when radon cannot run."""
    module = load_script_module(monkeypatch, "report_maintainability_trends")
    report_path = tmp_path / "wily-rank.txt"

    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(
            command,
            1,
            stdout="partial output\n",
            stderr="radon failed\n",
        )

    monkeypatch.setattr(module, "run", fake_run)
    module._write_current_snapshot_report(
        root_dir=tmp_path,
        wily_report=report_path,
        wily_targets=["pulumi"],
        reason="history unavailable",
    )

    report_text = report_path.read_text(encoding="utf-8")
    assert "Radon current snapshot unavailable" in report_text
    assert "partial output" in report_text
    assert "radon failed" in report_text

    def fake_empty_failure(command, **kwargs):
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="")

    empty_report_path = tmp_path / "empty-wily-rank.txt"
    monkeypatch.setattr(module, "run", fake_empty_failure)
    module._write_current_snapshot_report(
        root_dir=tmp_path,
        wily_report=empty_report_path,
        wily_targets=["pulumi"],
        reason="history unavailable",
    )

    empty_report_text = empty_report_path.read_text(encoding="utf-8")
    assert "Radon current snapshot unavailable" in empty_report_text
    assert "stdout:" not in empty_report_text
    assert "stderr:" not in empty_report_text


def test_run_mutation_tests_main_uses_configurable_paths_and_runner(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Build the coverage and mutmut commands from the configured environment."""
    module = load_script_module(monkeypatch, "run_mutation_tests")
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    coverage_file = repo_dir / ".coverage.old"
    coverage_file.write_text("stale\n", encoding="utf-8")
    coverage_config = repo_dir / ".coveragerc"
    coverage_config.write_text("[run]\nbranch = True\n", encoding="utf-8")
    (repo_dir / ".coverage-dir").mkdir()
    monkeypatch.setattr(module, "repo_root", lambda _: repo_dir)
    monkeypatch.setattr(module, "find_uv_binary", lambda: "uv")
    monkeypatch.setenv("MUTATION_PATHS", "pulumi/app,scripts")
    monkeypatch.setenv(
        "MUTATION_TEST_TARGETS",
        "tests/unit/test_environment_component.py tests/unit/test_guardrails.py",
    )
    monkeypatch.setenv("MUTATION_TESTS_DIR", "tests/unit")
    monkeypatch.setenv("MUTATION_COVERAGE_TARGETS", "tests/unit/test_guardrails.py")
    monkeypatch.setenv("MUTATION_TEST_TIME_MULTIPLIER", "4")
    monkeypatch.setenv(
        "MUTATION_RUNNER", "uv run pytest -q tests/unit/test_guardrails.py"
    )

    calls: list[list[str]] = []
    monkeypatch.setattr(
        module,
        "run",
        lambda command, **kwargs: (
            calls.append(command) or subprocess.CompletedProcess(command, 0)
        ),
    )

    assert module.main() == 0
    assert not coverage_file.exists()
    assert coverage_config.exists()
    assert calls[0] == [
        "uv",
        "run",
        "pytest",
        "-q",
        "--cov=pulumi/app",
        "--cov=scripts",
        "--cov-branch",
        "--cov-report=",
        "tests/unit/test_guardrails.py",
    ]
    assert calls[1] == [
        "uv",
        "run",
        "mutmut",
        "run",
        "--paths-to-mutate",
        "pulumi/app scripts",
        "--runner",
        "uv run pytest -q tests/unit/test_guardrails.py",
        "--tests-dir",
        "tests/unit",
        "--test-time-multiplier",
        "4",
        "--use-coverage",
    ]


def test_run_pulumi_drift_check_main_handles_skip_and_success_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Validate shared-backend drift orchestration without touching real cloud state."""
    module = load_script_module(monkeypatch, "run_pulumi_drift_check")
    repo_dir = tmp_path / "repo"
    monkeypatch.setattr(module, "repo_root", lambda _: repo_dir)

    assert module.main() == 1
    assert "does not exist" in capsys.readouterr().err

    pulumi_dir = repo_dir / "pulumi"
    pulumi_dir.mkdir(parents=True)
    policy_dir = repo_dir / "policy"
    policy_dir.mkdir()
    monkeypatch.setenv("PULUMI_BACKEND_URL", "file:///workspace/.pulumi-backend")
    assert module.main() == 0
    assert "Skipping drift detection" in capsys.readouterr().out

    calls: list[list[str]] = []
    monkeypatch.setattr(
        module,
        "run",
        lambda command, **kwargs: (
            calls.append(command) or subprocess.CompletedProcess(command, 0)
        ),
    )
    monkeypatch.setenv("PULUMI_BACKEND_URL", "s3://shared-backend")
    monkeypatch.setattr(module, "discover_stacks", lambda *args: [])
    assert module.main() == 1
    assert "no Pulumi stacks configured for drift detection" in capsys.readouterr().err
    assert calls == []

    calls.clear()
    monkeypatch.setattr(module, "discover_stacks", lambda *args: ["dev"])
    assert module.main() == 0  # nosec B101
    assert calls[0][0] == sys.executable  # nosec B101
    expected_login_command = [
        "pulumi",
        "-C",
        str(pulumi_dir),
        "login",
        "--non-interactive",
    ]
    assert calls[1][:5] == expected_login_command  # nosec B101
    assert calls[2][3:6] == ["stack", "select", "dev"]  # nosec B101
    assert "--expect-no-changes" in calls[3]  # nosec B101

    calls.clear()
    relative_repo_dir = repo_dir / "nested"
    relative_repo_dir.mkdir()
    monkeypatch.setattr(module, "repo_root", lambda _: relative_repo_dir)
    (relative_repo_dir / "relative-pulumi").mkdir()
    (relative_repo_dir / "relative-policy").mkdir()
    monkeypatch.setenv("PULUMI_DIR", "relative-pulumi")
    monkeypatch.setenv("POLICY_PACK_DIR", "relative-policy")
    assert module.main() == 0  # nosec B101
    relative_login_command = [
        "pulumi",
        "-C",
        str((relative_repo_dir / "relative-pulumi").resolve()),
        "login",
        "--non-interactive",
    ]
    assert calls[1][:5] == relative_login_command  # nosec B101
    assert calls[3][-1] == str((relative_repo_dir / "relative-policy").resolve())  # nosec B101


def test_run_pulumi_preview_main_handles_empty_and_successful_runs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Validate preview orchestration and summary generation for file backends."""
    module = load_script_module(monkeypatch, "run_pulumi_preview")
    repo_dir = tmp_path / "repo"
    pulumi_dir = repo_dir / "pulumi"
    policy_dir = repo_dir / "policy"
    preview_dir = repo_dir / ".artifacts" / "pulumi-preview"
    preview_dir.mkdir(parents=True)
    pulumi_dir.mkdir()
    policy_dir.mkdir()
    (preview_dir / "stale.json").write_text("{}", encoding="utf-8")
    (preview_dir / "summary.md").write_text("old summary\n", encoding="utf-8")
    monkeypatch.setattr(module, "repo_root", lambda _: repo_dir)
    monkeypatch.delenv("PULUMI_BACKEND_URL", raising=False)
    monkeypatch.setenv(
        "PULUMI_SECRETS_PROVIDER",
        "awskms://alias/bootstrap-preview?region=eu-central-1",
    )

    precheck_calls: list[list[str]] = []
    monkeypatch.setattr(
        module,
        "run",
        lambda command, **kwargs: (
            precheck_calls.append(command)
            or subprocess.CompletedProcess(command, 0, stdout="")
        ),
    )
    monkeypatch.setattr(module, "discover_stacks", lambda *args: [])
    assert module.main() == 1
    assert "no Pulumi stack configs found" in capsys.readouterr().err

    run_calls: list[tuple[list[str], dict[str, str], object | None]] = []

    def fake_run(command, **kwargs):
        env = kwargs.get("env", {})
        stdout = kwargs.get("stdout")
        run_calls.append((command, env, stdout))
        if command[0] == "pulumi" and command[3:6] == ["stack", "select", "dev"]:
            return subprocess.CompletedProcess(command, 1, stderr="missing stack\n")
        if command[0] == "pulumi" and command[3:6] == ["stack", "select", "qa/staging"]:
            return subprocess.CompletedProcess(command, 1, stderr="missing stack\n")
        if command[0] == "pulumi" and "preview" in command and stdout is not None:
            stdout.write('{"changeSummary": {"create": 1}, "steps": []}')
            stdout.flush()
            return subprocess.CompletedProcess(command, 0)
        if command[:3] == ["uv", "--project", str(repo_dir)]:
            preview_path = Path(command[-1])
            return subprocess.CompletedProcess(
                command,
                0,
                stdout=f"### Pulumi Preview: {preview_path.stem}\n\n",
            )
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(module, "discover_stacks", lambda *args: ["dev", "qa/staging"])
    monkeypatch.setattr(module, "run", fake_run)
    assert module.main() == 0

    dev_stem = module._safe_preview_artifact_stem("dev")
    staging_stem = module._safe_preview_artifact_stem("qa/staging")
    output = capsys.readouterr().out
    assert f"Pulumi Preview: {dev_stem}" in output
    assert f"Pulumi Preview: {staging_stem}" in output
    assert not (preview_dir / "stale.json").exists()
    assert (preview_dir / f"{dev_stem}.json").is_file()
    assert (preview_dir / f"{staging_stem}.json").is_file()
    assert (repo_dir / ".pulumi-backend").is_dir()
    backend_url = (repo_dir / ".pulumi-backend").resolve().as_uri()
    assert any(
        env.get("PULUMI_BACKEND_URL") == backend_url
        and env.get("PULUMI_SECRETS_PROVIDER")
        == "awskms://alias/bootstrap-preview?region=eu-central-1"
        for _, env, _ in run_calls
    )
    assert any(
        len(command) > 1 and "prepare_policy_pack.py" in str(command[1])
        for command, _, _ in run_calls
    )
    login_called = any(
        command[:5] == ["pulumi", "-C", str(pulumi_dir), "login", "--non-interactive"]
        for command, _, _ in run_calls
    )
    assert login_called  # nosec B101
    initialized_dev = any(
        command[3:10]
        == [
            "stack",
            "init",
            "dev",
            "--non-interactive",
            "--secrets-provider",
            "awskms://alias/bootstrap-preview?region=eu-central-1",
        ]
        for command, _, _ in run_calls
    )
    assert initialized_dev  # nosec B101


def test_run_pulumi_preview_artifact_stems_add_a_hash_to_avoid_collisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Different raw stack names must not collapse into the same artifact stem."""
    module = load_script_module(monkeypatch, "run_pulumi_preview")

    slash_stack = module._safe_preview_artifact_stem("org/prod")
    underscore_stack = module._safe_preview_artifact_stem("org_prod")

    assert slash_stack.startswith("org_prod-")
    assert underscore_stack.startswith("org_prod-")
    assert slash_stack != underscore_stack


def test_run_pulumi_command_builds_expected_pulumi_invocations(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Keep the generic Pulumi command helper explicit and argument-safe."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    pulumi_dir = tmp_path / "pulumi"
    policy_dir = tmp_path / "policy"
    plan_path = tmp_path / "plan"
    context = module.CommandContext(
        root_dir=tmp_path,
        env={},
        pulumi_dir=pulumi_dir,
        policy_pack_dir=policy_dir,
        plan_dir=tmp_path / "plans",
        preview_artifact_dir=tmp_path / "previews",
        backend_url="file:///tmp/backend",
        secrets_provider="awskms://alias/example?region=eu-central-1",
    )

    configured_stacks = module._configured_stack_names(
        "preview", pulumi_dir, {"PULUMI_STACK": "test"}
    )
    assert configured_stacks == ["test"]  # nosec B101
    drift_stacks = module._configured_stack_names(
        "drift", pulumi_dir, {"PULUMI_DRIFT_STACKS": "prod"}
    )
    assert drift_stacks == ["prod"]  # nosec B101
    assert module._validate_secrets_provider("not-kms") == 1  # nosec B101
    assert module._validate_secrets_provider("") == 1  # nosec B101
    assert (  # nosec B101
        module._validate_secrets_provider("awskms://alias/example") is None
    )
    assert module._uses_file_backend("file:///tmp/backend") is True  # nosec B101
    assert module._uses_file_backend("s3://bucket/state") is False  # nosec B101

    expected_preview_command = [
        "pulumi",
        "-C",
        str(pulumi_dir),
        "preview",
        "--stack",
        "test",
        "--non-interactive",
        "--policy-pack",
        str(policy_dir),
    ]
    preview_command = module._pulumi_command(
        context, module.StackCommand("preview", "test")
    )
    assert preview_command == expected_preview_command  # nosec B101
    assert "--save-plan" in module._pulumi_command(  # nosec B101
        context, module.StackCommand("plan", "test", plan_path=plan_path)
    )
    assert "--plan" in module._pulumi_command(  # nosec B101
        context, module.StackCommand("up-plan", "test", plan_path=plan_path)
    )
    drift_command = module._pulumi_command(
        context, module.StackCommand("drift", "test")
    )
    up_command = module._pulumi_command(context, module.StackCommand("up", "test"))
    up_without_policy_command = module._pulumi_command(
        context, module.StackCommand("up", "test", include_policy_pack=False)
    )
    refresh_command = module._pulumi_command(
        context, module.StackCommand("refresh", "test")
    )
    destroy_command = module._pulumi_command(
        context, module.StackCommand("destroy", "test")
    )
    assert "--yes" in up_command  # nosec B101
    assert "--policy-pack" in up_command  # nosec B101
    assert "--policy-pack" not in up_without_policy_command  # nosec B101
    assert "--yes" in refresh_command  # nosec B101
    assert "--expect-no-changes" in drift_command  # nosec B101
    assert "--yes" in destroy_command  # nosec B101

    with pytest.raises(ValueError, match="plan command requires"):
        module._pulumi_command(context, module.StackCommand("plan", "test"))
    with pytest.raises(ValueError, match="up-plan command requires"):
        module._pulumi_command(context, module.StackCommand("up-plan", "test"))
    with pytest.raises(ValueError, match="unsupported"):
        module._pulumi_command(context, module.StackCommand("unknown", "test"))


def test_run_pulumi_command_prefers_configured_stack_lists(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Multi-stack commands should not be masked by Make's default PULUMI_STACK."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    pulumi_dir = tmp_path / "pulumi"
    pulumi_dir.mkdir()

    preview_stacks = module._configured_stack_names(
        "preview",
        pulumi_dir,
        {"PULUMI_STACK": "default", "PULUMI_PREVIEW_STACKS": "test prod/eu"},
    )
    drift_stacks = module._configured_stack_names(
        "drift",
        pulumi_dir,
        {"PULUMI_STACK": "default", "PULUMI_DRIFT_STACKS": "prod"},
    )
    up_plan_stacks = module._configured_stack_names(
        "up-plan",
        pulumi_dir,
        {"PULUMI_STACK": "default", "PULUMI_PREVIEW_STACKS": "test prod/eu"},
    )

    assert preview_stacks == ["test", "prod/eu"]  # nosec B101
    assert drift_stacks == ["prod"]  # nosec B101
    assert up_plan_stacks == ["test", "prod/eu"]  # nosec B101


def test_run_pulumi_command_safe_artifact_stem_handles_empty_sanitized_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Artifact names should still be stable when no stack characters are safe."""
    module = load_script_module(monkeypatch, "run_pulumi_command")

    stem = module._safe_artifact_stem("")

    assert stem.startswith("stack-")  # nosec B101
    assert len(stem) == len("stack-") + 8  # nosec B101


def test_run_pulumi_command_branch_helpers_return_select_failures(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Cover helper branches that short-circuit before invoking Pulumi."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    repo_dir = tmp_path / "repo"
    pulumi_dir = repo_dir / "pulumi"
    policy_dir = repo_dir / "policy"
    plan_dir = repo_dir / ".artifacts" / "pulumi-plan"
    preview_dir = repo_dir / ".artifacts" / "pulumi-preview"
    pulumi_dir.mkdir(parents=True)
    policy_dir.mkdir()
    plan_dir.mkdir(parents=True)
    preview_dir.mkdir(parents=True)
    context = module.CommandContext(
        root_dir=repo_dir,
        env={},
        pulumi_dir=pulumi_dir,
        policy_pack_dir=policy_dir,
        plan_dir=plan_dir,
        preview_artifact_dir=preview_dir,
        backend_url="file:///tmp/backend",
        secrets_provider="awskms://alias/example?region=eu-central-1",
    )

    default_plan = module._selected_plan_path(context, None, "test")
    assert default_plan == module._plan_file(plan_dir, "test")  # nosec B101

    monkeypatch.setattr(module, "_select_or_init_stack", lambda *args: 7)
    assert module._run_plan_command(context, ["test"]) == 7  # nosec B101

    select_calls = []

    def fake_up_plan_select(*args):
        select_calls.append(args)
        return 9

    monkeypatch.setattr(module, "_select_or_init_stack", fake_up_plan_select)
    assert module._run_up_plan_command(context, ["test"]) == 1  # nosec B101
    assert select_calls == []  # nosec B101


def test_run_pulumi_command_validates_plan_manifest_error_paths(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Reject saved plans with stale or mismatched manifest evidence."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    repo_dir = tmp_path / "repo"
    pulumi_dir = repo_dir / "pulumi"
    policy_dir = repo_dir / "policy"
    plan_dir = repo_dir / ".artifacts" / "pulumi-plan"
    preview_dir = repo_dir / ".artifacts" / "pulumi-preview"
    pulumi_dir.mkdir(parents=True)
    policy_dir.mkdir()
    plan_dir.mkdir(parents=True)
    preview_dir.mkdir(parents=True)
    plan_file = plan_dir / "test.plan"
    other_plan = plan_dir / "other.plan"
    plan_file.write_text("plan", encoding="utf-8")
    other_plan.write_text("other", encoding="utf-8")
    context = module.CommandContext(
        root_dir=repo_dir,
        env={"PULUMI_PLAN_NOW_EPOCH": "1000", "PULUMI_EXPECTED_SHA": "sha-a"},
        pulumi_dir=pulumi_dir,
        policy_pack_dir=policy_dir,
        plan_dir=plan_dir,
        preview_artifact_dir=preview_dir,
        backend_url="file:///tmp/backend",
        secrets_provider="awskms://alias/example?region=eu-central-1",
    )

    assert module._load_plan_manifest(context) is None  # nosec B101
    assert "manifest not found" in capsys.readouterr().err  # nosec B101

    valid_entry = {
        "stack": "test",
        "planFile": ".artifacts/pulumi-plan/test.plan",
        "planSha256": hashlib.sha256(b"plan").hexdigest(),
    }
    valid_manifest = {
        "schemaVersion": 1,
        "createdAtEpoch": 1000,
        "commitSha": "sha-a",
        "backendUrl": "file:///tmp/backend",
        "pulumiDir": "pulumi",
        "policyPackDir": "policy",
        "stacks": [
            {"stack": "skip", "planFile": "unused", "planSha256": "unused"},
            valid_entry,
        ],
    }
    assert (  # nosec B101
        module._validate_plan_manifest(context, valid_manifest, "test", plan_file)
        is None
    )

    bad_schema = {**valid_manifest, "schemaVersion": 2}
    assert module._validate_plan_manifest(context, bad_schema, "test", plan_file) == 1
    context.env["PULUMI_PLAN_MAX_AGE_SECONDS"] = "10"
    stale = {**valid_manifest, "createdAtEpoch": 0}
    assert module._validate_plan_manifest(context, stale, "test", plan_file) == 1
    context.env.pop("PULUMI_PLAN_MAX_AGE_SECONDS")
    wrong_sha = {**valid_manifest, "commitSha": "sha-b"}
    assert module._validate_plan_manifest(context, wrong_sha, "test", plan_file) == 1
    context.env["PULUMI_COMMIT_SHA"] = "sha-b"
    assert module._validate_plan_manifest(context, wrong_sha, "test", plan_file) == 1
    context.env.pop("PULUMI_COMMIT_SHA")
    for absent_sha in (None, "", 123):
        assert (
            module._validate_plan_manifest(
                context, {**valid_manifest, "commitSha": absent_sha}, "test", plan_file
            )
            == 1
        )
    for field in ("pulumiDir", "policyPackDir"):
        for path in (None, "", "other-project", "../outside", "/absolute"):
            assert (
                module._validate_plan_manifest(
                    context, {**valid_manifest, field: path}, "test", plan_file
                )
                == 1
            )
    context.env["PULUMI_EXPECTED_SHA"] = ""
    monkeypatch.setattr(module, "_commit_sha", lambda _context: "")
    assert (
        module._validate_plan_manifest(context, valid_manifest, "test", plan_file) == 1
    )
    monkeypatch.setattr(module, "_commit_sha", lambda _context: "sha-a")
    wrong_backend = {**valid_manifest, "backendUrl": "s3://other"}
    assert (  # nosec B101
        module._validate_plan_manifest(context, wrong_backend, "test", plan_file) == 1
    )
    missing_stack = {**valid_manifest, "stacks": []}
    assert (  # nosec B101
        module._validate_plan_manifest(context, missing_stack, "test", plan_file) == 1
    )
    wrong_plan_path = {
        **valid_manifest,
        "stacks": [{**valid_entry, "planFile": ".artifacts/pulumi-plan/other.plan"}],
    }
    assert (  # nosec B101
        module._validate_plan_manifest(context, wrong_plan_path, "test", plan_file) == 1
    )
    wrong_hash = {
        **valid_manifest,
        "stacks": [{**valid_entry, "planSha256": hashlib.sha256(b"bad").hexdigest()}],
    }
    assert module._validate_plan_manifest(context, wrong_hash, "test", plan_file) == 1
    assert "hash does not match" in capsys.readouterr().err  # nosec B101


def test_run_pulumi_command_rejects_malformed_plan_manifest(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Fail closed when a saved-plan artifact manifest is malformed."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    repo_dir = tmp_path / "repo"
    pulumi_dir = repo_dir / "pulumi"
    policy_dir = repo_dir / "policy"
    plan_dir = repo_dir / ".artifacts" / "pulumi-plan"
    preview_dir = repo_dir / ".artifacts" / "pulumi-preview"
    pulumi_dir.mkdir(parents=True)
    policy_dir.mkdir()
    plan_dir.mkdir(parents=True)
    preview_dir.mkdir(parents=True)
    plan_file = plan_dir / "test.plan"
    plan_file.write_text("plan", encoding="utf-8")
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    (repo_dir / "outside-link").symlink_to(outside_dir, target_is_directory=True)
    manifest_file = plan_dir / "manifest.json"
    context = module.CommandContext(
        root_dir=repo_dir,
        env={"PULUMI_PLAN_NOW_EPOCH": "1000", "PULUMI_EXPECTED_SHA": "sha-a"},
        pulumi_dir=pulumi_dir,
        policy_pack_dir=policy_dir,
        plan_dir=plan_dir,
        preview_artifact_dir=preview_dir,
        backend_url="file:///tmp/backend",
        secrets_provider="awskms://alias/example?region=eu-central-1",
    )
    valid_entry = {
        "stack": "test",
        "planFile": ".artifacts/pulumi-plan/test.plan",
        "planSha256": hashlib.sha256(b"plan").hexdigest(),
    }
    valid_manifest = {
        "schemaVersion": 1,
        "createdAtEpoch": 1000,
        "commitSha": "sha-a",
        "backendUrl": "file:///tmp/backend",
        "pulumiDir": "pulumi",
        "policyPackDir": "policy",
        "stacks": [valid_entry],
    }

    manifest_file.write_text("{", encoding="utf-8")
    assert module._load_plan_manifest(context) is None  # nosec B101
    manifest_file.write_text("[]", encoding="utf-8")
    assert module._load_plan_manifest(context) is None  # nosec B101

    malformed_manifests = [
        {**valid_manifest, "createdAtEpoch": "not-an-int"},
        {**valid_manifest, "createdAtEpoch": 1001},
        {**valid_manifest, "stacks": {"stack": "test"}},
        {**valid_manifest, "stacks": ["test"]},
        {**valid_manifest, "stacks": [{**valid_entry, "planFile": None}]},
        {**valid_manifest, "stacks": [{**valid_entry, "planFile": 123}]},
        {**valid_manifest, "stacks": [{**valid_entry, "planFile": ""}]},
        {**valid_manifest, "stacks": [{**valid_entry, "planFile": str(plan_file)}]},
        {
            **valid_manifest,
            "stacks": [
                {
                    **valid_entry,
                    "planFile": "../repo/.artifacts/pulumi-plan/test.plan",
                }
            ],
        },
        {**valid_manifest, "stacks": [{**valid_entry, "planFile": "outside-link/x"}]},
        {**valid_manifest, "stacks": [{**valid_entry, "planSha256": None}]},
        {**valid_manifest, "stacks": [{**valid_entry, "planSha256": ""}]},
    ]
    for manifest in malformed_manifests:
        assert (  # nosec B101
            module._validate_plan_manifest(context, manifest, "test", plan_file) == 1
        )

    context.env["PULUMI_PLAN_MAX_AGE_SECONDS"] = "not-an-int"
    assert (  # nosec B101
        module._validate_plan_manifest(context, valid_manifest, "test", plan_file) == 1
    )
    assert "Pulumi plan manifest" in capsys.readouterr().err  # nosec B101


def test_run_pulumi_command_requires_manifest_before_saved_plan_apply(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A saved plan cannot be applied without its manifest."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    repo_dir = tmp_path / "repo"
    plan_dir = repo_dir / ".artifacts" / "pulumi-plan"
    plan_dir.mkdir(parents=True)
    plan_file = plan_dir / f"{module._safe_artifact_stem('test')}.plan"
    plan_file.write_text("plan", encoding="utf-8")
    context = module.CommandContext(
        root_dir=repo_dir,
        env={},
        pulumi_dir=repo_dir / "pulumi",
        policy_pack_dir=repo_dir / "policy",
        plan_dir=plan_dir,
        preview_artifact_dir=repo_dir / ".artifacts" / "pulumi-preview",
        backend_url="file:///tmp/backend",
        secrets_provider="awskms://alias/example?region=eu-central-1",
        runner=lambda command, **kwargs: subprocess.CompletedProcess(command, 0),
    )

    assert module._run_up_plan_command(context, ["test"]) == 1  # nosec B101
    assert "manifest not found" in capsys.readouterr().err  # nosec B101

    (plan_dir / "manifest.json").write_text(
        json.dumps({"schemaVersion": 2, "stacks": []}),
        encoding="utf-8",
    )
    assert module._run_up_plan_command(context, ["test"]) == 1  # nosec B101
    assert "unsupported" in capsys.readouterr().err  # nosec B101


def test_run_pulumi_command_reuses_manifest_for_multiple_plan_applications(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Multi-stack apply should load one manifest and validate every plan."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    repo_dir = tmp_path / "repo"
    plan_dir = repo_dir / ".artifacts" / "pulumi-plan"
    plan_dir.mkdir(parents=True)
    context = module.CommandContext(
        root_dir=repo_dir,
        env={"PULUMI_PLAN_NOW_EPOCH": "1000", "PULUMI_EXPECTED_SHA": "sha-a"},
        pulumi_dir=repo_dir / "pulumi",
        policy_pack_dir=repo_dir / "policy",
        plan_dir=plan_dir,
        preview_artifact_dir=repo_dir / ".artifacts" / "pulumi-preview",
        backend_url="file:///tmp/backend",
        secrets_provider="awskms://alias/example?region=eu-central-1",
        runner=lambda command, **kwargs: subprocess.CompletedProcess(command, 0),
    )
    stacks = ["test", "prod"]
    entries = []
    for stack in stacks:
        plan_file = module._plan_file(plan_dir, stack)
        plan_file.write_text(f"plan-{stack}", encoding="utf-8")
        entries.append(
            {
                "stack": stack,
                "planFile": f".artifacts/pulumi-plan/{plan_file.name}",
                "planSha256": hashlib.sha256(f"plan-{stack}".encode()).hexdigest(),
            }
        )
    (plan_dir / "manifest.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "createdAtEpoch": 1000,
                "commitSha": "sha-a",
                "backendUrl": "file:///tmp/backend",
                "pulumiDir": "pulumi",
                "policyPackDir": "policy",
                "stacks": entries,
            }
        ),
        encoding="utf-8",
    )

    assert module._run_up_plan_command(context, stacks) == 0  # nosec B101


def test_run_pulumi_command_plan_fails_when_saved_plan_is_missing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The plan command must not publish a manifest without a real saved plan."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    repo_dir = tmp_path / "repo"
    pulumi_dir = repo_dir / "pulumi"
    policy_dir = repo_dir / "policy"
    pulumi_dir.mkdir(parents=True)
    policy_dir.mkdir()
    context = module.CommandContext(
        root_dir=repo_dir,
        env={},
        pulumi_dir=pulumi_dir,
        policy_pack_dir=policy_dir,
        plan_dir=repo_dir / ".artifacts" / "pulumi-plan",
        preview_artifact_dir=repo_dir / ".artifacts" / "pulumi-preview",
        backend_url="file:///tmp/backend",
        secrets_provider="awskms://alias/example?region=eu-central-1",
        runner=lambda command, **kwargs: subprocess.CompletedProcess(command, 0),
    )

    assert module._run_plan_command(context, ["test"]) == 1  # nosec B101
    assert "plan file not created" in capsys.readouterr().err  # nosec B101


def test_select_or_init_stack_requires_file_backend_secrets_provider(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """File-backed stack initialization should fail before init without a provider."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    repo_dir = tmp_path / "repo"
    pulumi_dir = repo_dir / "pulumi"
    pulumi_dir.mkdir(parents=True)

    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(command, 1, stderr="missing stack\n")

    context = module.CommandContext(
        root_dir=repo_dir,
        env={},
        pulumi_dir=pulumi_dir,
        policy_pack_dir=repo_dir / "policy",
        plan_dir=repo_dir / ".artifacts" / "pulumi-plan",
        preview_artifact_dir=repo_dir / ".artifacts" / "pulumi-preview",
        backend_url="file:///tmp/backend",
        secrets_provider="",
        runner=fake_run,
    )

    assert module._select_or_init_stack(context, "test") == 1  # nosec B101
    assert "set PULUMI_SECRETS_PROVIDER" in capsys.readouterr().err  # nosec B101


def test_run_pulumi_command_plan_handles_multiple_configured_stacks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A configured stack list should create one saved plan per stack."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    repo_dir = tmp_path / "repo"
    pulumi_dir = repo_dir / "pulumi"
    policy_dir = repo_dir / "policy"
    output_file = repo_dir / "github-output.txt"
    preview_dir = repo_dir / ".artifacts" / "pulumi-preview"
    pulumi_dir.mkdir(parents=True)
    policy_dir.mkdir()
    preview_dir.mkdir(parents=True)
    (preview_dir / "stale.json").write_text("{}", encoding="utf-8")
    (preview_dir / "summary.md").write_text("old summary\n", encoding="utf-8")
    monkeypatch.setattr(module, "repo_root", lambda _: repo_dir)
    monkeypatch.setenv("PULUMI_STACK", "default")
    monkeypatch.setenv("PULUMI_PREVIEW_STACKS", "test prod/eu")
    monkeypatch.setenv(
        "PULUMI_SECRETS_PROVIDER",
        "awskms://alias/bootstrap-preview?region=eu-central-1",
    )
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))

    calls: list[list[str]] = []

    def preview_response(
        command: list[str], stdout: object
    ) -> subprocess.CompletedProcess:
        if stdout is not None:
            stdout.write('{"changeSummary": {"create": 1}, "steps": []}')
        if "--save-plan" in command:
            plan_path = Path(command[command.index("--save-plan") + 1])
            plan_path.write_text(
                f"plan for {command[command.index('--stack') + 1]}",
                encoding="utf-8",
            )
        return subprocess.CompletedProcess(command, 0)

    def fake_run(command, **kwargs):
        calls.append(command)
        missing_stack_errors = {"test": "missing test\n", "prod/eu": "missing prod\n"}
        selected_stack = (
            command[5]
            if command[0] == "pulumi"
            and command[3:5]
            == [
                "stack",
                "select",
            ]
            else ""
        )
        if selected_stack in missing_stack_errors:
            return subprocess.CompletedProcess(
                command, 1, stderr=missing_stack_errors[selected_stack]
            )
        if command[0] == "pulumi" and command[3] == "preview":
            return preview_response(command, kwargs.get("stdout"))
        if command[:3] == ["uv", "--project", str(repo_dir)]:
            return subprocess.CompletedProcess(
                command, 0, stdout=f"summary for {Path(command[-1]).stem}\n"
            )
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.setattr(module, "run", fake_run)
    assert module.main(["plan"]) == 0  # nosec B101

    test_stem = module._safe_artifact_stem("test")
    prod_stem = module._safe_artifact_stem("prod/eu")
    output = capsys.readouterr().out
    output_values = output_file.read_text(encoding="utf-8")
    assert f"summary for {test_stem}" in output  # nosec B101
    assert f"summary for {prod_stem}" in output  # nosec B101
    assert f"{test_stem}.plan" in output_values  # nosec B101
    assert f"{prod_stem}.plan" in output_values  # nosec B101
    assert "plan_manifest=" in output_values  # nosec B101
    assert "old summary" not in output  # nosec B101
    assert not (preview_dir / "stale.json").exists()  # nosec B101
    manifest = json.loads(
        (repo_dir / ".artifacts/pulumi-plan/manifest.json").read_text()
    )
    assert manifest["schemaVersion"] == 1  # nosec B101
    assert manifest["backendUrl"].startswith("file://")  # nosec B101
    assert [entry["stack"] for entry in manifest["stacks"]] == [  # nosec B101
        "test",
        "prod/eu",
    ]
    initialized_prod = any(
        command[3:10]
        == [
            "stack",
            "init",
            "prod/eu",
            "--non-interactive",
            "--secrets-provider",
            "awskms://alias/bootstrap-preview?region=eu-central-1",
        ]
        for command in calls
    )
    assert initialized_prod  # nosec B101


def test_run_pulumi_command_plan_does_not_preemptively_cancel_stack_lock(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """CI plan commands should not cancel a possibly active update."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    repo_dir = tmp_path / "repo"
    pulumi_dir = repo_dir / "pulumi"
    policy_dir = repo_dir / "policy"
    pulumi_dir.mkdir(parents=True)
    policy_dir.mkdir()
    monkeypatch.setattr(module, "repo_root", lambda _: repo_dir)
    monkeypatch.setenv("PULUMI_STACK", "prod")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("PULUMI_COMMIT_SHA", "d" * 40)
    monkeypatch.setenv(
        "PULUMI_SECRETS_PROVIDER",
        "awskms://alias/bootstrap-preview?region=eu-central-1",
    )

    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        calls.append(command)
        if command[0] == "pulumi" and command[3] == "cancel":
            return subprocess.CompletedProcess(command, 0, stdout="")
        if command[0] == "pulumi" and command[3] == "preview":
            if stdout := kwargs.get("stdout"):
                stdout.write('{"changeSummary": {"same": 1}, "steps": []}')
            plan_path = Path(command[command.index("--save-plan") + 1])
            plan_path.write_text("plan", encoding="utf-8")
            return subprocess.CompletedProcess(command, 0, stdout="")
        if command[:3] == ["uv", "--project", str(repo_dir)]:
            return subprocess.CompletedProcess(command, 0, stdout="summary\n")
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.setattr(module, "run", fake_run)
    assert module.main(["plan"]) == 0  # nosec B101
    assert not any(  # nosec B101
        len(command) > 3 and command[3] == "cancel" for command in calls
    )
    assert any(  # nosec B101
        len(command) > 3 and command[3] == "preview" for command in calls
    )


def test_run_pulumi_command_handles_error_paths_and_plan_application(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Cover stack-safety failures and saved-plan application."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    repo_dir = tmp_path / "repo"
    pulumi_dir = repo_dir / "pulumi"
    policy_dir = repo_dir / "policy"
    plan_dir = repo_dir / ".artifacts" / "pulumi-plan"
    pulumi_dir.mkdir(parents=True)
    policy_dir.mkdir()
    plan_dir.mkdir(parents=True)
    monkeypatch.setattr(module, "repo_root", lambda _: repo_dir)

    monkeypatch.setenv("PULUMI_SECRETS_PROVIDER", "local")
    assert module.main(["preview"]) == 1  # nosec B101
    assert "awskms://" in capsys.readouterr().err  # nosec B101

    monkeypatch.setenv(
        "PULUMI_SECRETS_PROVIDER", "awskms://alias/example?region=eu-central-1"
    )
    monkeypatch.setattr(module, "discover_stacks", lambda *args: [])
    assert module.main(["preview"]) == 1  # nosec B101
    assert "set PULUMI_STACK" in capsys.readouterr().err  # nosec B101

    def shared_run(command, **kwargs):
        if command[0] == "pulumi" and command[3:6] == ["stack", "select", "test"]:
            return subprocess.CompletedProcess(command, 255, stderr="missing\n")
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.setattr(module, "discover_stacks", lambda *args: ["test"])
    monkeypatch.setattr(module, "run", shared_run)
    monkeypatch.setenv("PULUMI_BACKEND_URL", "s3://shared-state")
    assert module.main(["refresh"]) == 255  # nosec B101
    assert "shared backend stack test does not exist" in capsys.readouterr().err  # nosec B101

    def missing_provider_run(command, **kwargs):
        if command[0] == "pulumi" and command[3:6] == ["stack", "select", "test"]:
            return subprocess.CompletedProcess(command, 1, stderr="")
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.setattr(module, "run", missing_provider_run)
    monkeypatch.setenv("PULUMI_BACKEND_URL", "file:///tmp/backend")
    monkeypatch.delenv("PULUMI_SECRETS_PROVIDER", raising=False)
    module._emit_stderr("")
    assert module.main(["refresh"]) == 1  # nosec B101
    assert "PULUMI_SECRETS_PROVIDER must be set" in capsys.readouterr().err  # nosec B101

    def init_failure_run(command, **kwargs):
        if command[0] == "pulumi" and command[3:6] == ["stack", "select", "test"]:
            return subprocess.CompletedProcess(command, 1, stderr="")
        if command[0] == "pulumi" and command[3:6] == ["stack", "init", "test"]:
            return subprocess.CompletedProcess(command, 42, stderr="kms denied\n")
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.setattr(module, "run", init_failure_run)
    monkeypatch.setenv(
        "PULUMI_SECRETS_PROVIDER", "awskms://alias/example?region=eu-central-1"
    )
    assert module.main(["refresh"]) == 42  # nosec B101
    assert "kms denied" in capsys.readouterr().err  # nosec B101

    def ok_run(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.setattr(module, "run", ok_run)
    monkeypatch.setenv("PULUMI_BACKEND_URL", "file:///tmp/backend")
    monkeypatch.setenv("PULUMI_PLAN_FILE", str(plan_dir / "single.plan"))
    monkeypatch.setattr(module, "discover_stacks", lambda *args: ["test", "prod"])
    assert module.main(["up-plan"]) == 1  # nosec B101
    assert "single selected stack" in capsys.readouterr().err  # nosec B101

    monkeypatch.setattr(module, "discover_stacks", lambda *args: ["test"])
    assert module.main(["up-plan"]) == 1  # nosec B101
    assert "Pulumi plan file not found" in capsys.readouterr().err  # nosec B101

    selected_plan = plan_dir / "single.plan"
    selected_plan.write_text("plan", encoding="utf-8")
    monkeypatch.setenv("PULUMI_EXPECTED_SHA", "sha-a")
    monkeypatch.setenv("PULUMI_PLAN_NOW_EPOCH", "1000")
    (plan_dir / "manifest.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "createdAtEpoch": 1000,
                "commitSha": "sha-a",
                "backendUrl": "file:///tmp/backend",
                "pulumiDir": "pulumi",
                "policyPackDir": "policy",
                "stacks": [
                    {
                        "stack": "test",
                        "planFile": ".artifacts/pulumi-plan/single.plan",
                        "planSha256": hashlib.sha256(b"plan").hexdigest(),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    applied: list[list[str]] = []

    def apply_run(command, **kwargs):
        applied.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.setattr(module, "run", apply_run)
    assert module.main(["up-plan"]) == 0  # nosec B101
    applied_selected_plan = any(
        "--plan" in command and str(selected_plan) in command for command in applied
    )
    assert applied_selected_plan  # nosec B101

    single_output = repo_dir / "single-output.txt"
    module._write_plan_outputs(
        str(single_output), [selected_plan], plan_dir, plan_dir / "manifest.json"
    )
    assert f"plan_file={selected_plan}" in single_output.read_text(encoding="utf-8")  # nosec B101


def test_run_up_plan_stack_uses_saved_prod_plan_by_default_in_ci(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Production CI applies should remain constrained to the saved plan."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    context_dir = tmp_path / "repo"
    applied: list[list[str]] = []

    def fake_runner(command, **kwargs):
        applied.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="")

    context = module.CommandContext(
        root_dir=context_dir,
        env={"GITHUB_ACTIONS": "true", "PULUMI_EXPECTED_SHA": "a" * 40},
        pulumi_dir=context_dir / "pulumi",
        policy_pack_dir=context_dir / "policy",
        plan_dir=context_dir / ".artifacts" / "pulumi-plan",
        preview_artifact_dir=context_dir / ".artifacts" / "pulumi-preview",
        backend_url="file:///tmp/backend",
        secrets_provider="awskms://alias/example?region=eu-central-1",
        runner=fake_runner,
    )

    assert module._run_up_plan_stack(context, "prod", tmp_path / "prod.plan") is None
    assert capsys.readouterr().err == ""  # nosec B101
    assert any(  # nosec B101
        len(command) > 3 and command[3] == "up" and "--plan" in command
        for command in applied
    )
    assert not any(  # nosec B101
        len(command) > 3 and command[3] == "up" and "--plan" not in command
        for command in applied
    )


@pytest.mark.parametrize("stack", ["test", "prod", "service/test"])
@pytest.mark.parametrize(
    "error,code",
    [
        ("decrypting secret value: cipher: message authentication failed", 255),
        ("the stack is currently locked", 42),
        ("provider denied", 17),
    ],
)
def test_run_up_plan_stack_fails_closed_without_apply_or_lock_recovery(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    stack: str,
    error: str,
    code: int,
) -> None:
    """No saved-plan failure authorizes direct apply or lock cancellation."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    applied: list[list[str]] = []

    def fake_runner(command, **kwargs):
        applied.append(command)
        return subprocess.CompletedProcess(command, code, stdout="", stderr=error)

    context = module.CommandContext(
        root_dir=tmp_path,
        env={"GITHUB_ACTIONS": "true", "PULUMI_EXPECTED_SHA": "a" * 40},
        pulumi_dir=tmp_path / "pulumi",
        policy_pack_dir=tmp_path / "policy",
        plan_dir=tmp_path / ".artifacts" / "pulumi-plan",
        preview_artifact_dir=tmp_path / ".artifacts" / "pulumi-preview",
        backend_url="file:///tmp/backend",
        secrets_provider="awskms://alias/example?region=eu-central-1",
        runner=fake_runner,
    )
    plan = tmp_path / "reviewed.plan"
    assert module._run_up_plan_stack(context, stack, plan) == code
    assert error in capsys.readouterr().err
    assert len(applied) == 1
    assert applied[0][3] == "up"
    assert applied[0][applied[0].index("--plan") + 1] == str(plan)
    assert "cancel" not in applied[0]


def test_run_up_stack_does_not_retry_after_lock(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Direct applies should not auto-cancel stack locks and retry."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    context_dir = tmp_path / "repo"
    applied: list[list[str]] = []
    up_attempts = 0

    def fake_runner(command, **kwargs):
        nonlocal up_attempts
        applied.append(command)
        if len(command) > 3 and command[3] == "up":
            up_attempts += 1
            if up_attempts == 1:
                return subprocess.CompletedProcess(
                    command,
                    255,
                    stdout="",
                    stderr=module.STACK_LOCK_ERROR,
                )
        return subprocess.CompletedProcess(command, 0, stdout="")

    context = module.CommandContext(
        root_dir=context_dir,
        env={},
        pulumi_dir=context_dir / "pulumi",
        policy_pack_dir=context_dir / "policy",
        plan_dir=context_dir / ".artifacts" / "pulumi-plan",
        preview_artifact_dir=context_dir / ".artifacts" / "pulumi-preview",
        backend_url="file:///tmp/backend",
        secrets_provider="awskms://alias/example?region=eu-central-1",
        runner=fake_runner,
    )

    assert module._run_up_stack(context, "test") == 255
    assert not any(  # nosec B101
        len(command) > 3 and command[3] == "cancel" for command in applied
    )
    assert up_attempts == 1  # nosec B101


def test_run_up_stack_rejects_direct_apply_in_github_actions(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """GitHub applies must use a reviewed saved plan."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    context_dir = tmp_path / "repo"
    calls: list[list[str]] = []

    def fake_runner(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="")

    context = module.CommandContext(
        root_dir=context_dir,
        env={"GITHUB_ACTIONS": "true", "PULUMI_EXPECTED_SHA": "b" * 40},
        pulumi_dir=context_dir / "pulumi",
        policy_pack_dir=context_dir / "policy",
        plan_dir=context_dir / ".artifacts" / "pulumi-plan",
        preview_artifact_dir=context_dir / ".artifacts" / "pulumi-preview",
        backend_url="file:///tmp/backend",
        secrets_provider="awskms://alias/example?region=eu-central-1",
        runner=fake_runner,
    )

    monkeypatch.setattr(module, "_context_from_environment", lambda: context)

    def forbidden_preparation(*args, **kwargs):
        raise AssertionError("Direct CI up must fail before any metadata preparation")

    for name in (
        "_validate_secrets_provider",
        "_configured_stack_names",
        "_dispatch_command",
    ):
        monkeypatch.setattr(module, name, forbidden_preparation)
    assert module.main(["up"]) == 1
    assert "pulumi-up-plan" in capsys.readouterr().err
    assert module.main(["destroy"]) == 1
    destroy_message = capsys.readouterr().err
    assert "separately authorized local operation" in destroy_message
    assert "pulumi-up-plan" not in destroy_message
    assert module._run_up_stack(context, "test") == 1  # nosec B101
    assert "direct Pulumi up is disabled in GitHub Actions" in (  # nosec B101
        capsys.readouterr().err
    )
    assert calls == []  # nosec B101


def test_run_pulumi_command_observable_output_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Observable command execution should stream and capture subprocess output."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    context_dir = tmp_path / "repo"

    def fake_runner(command, **kwargs):
        return subprocess.CompletedProcess(
            command,
            7,
            stdout="captured stdout\n",
            stderr="captured stderr\n",
        )

    fake_context = module.CommandContext(
        root_dir=context_dir,
        env={},
        pulumi_dir=context_dir / "pulumi",
        policy_pack_dir=context_dir / "policy",
        plan_dir=context_dir / ".artifacts" / "pulumi-plan",
        preview_artifact_dir=context_dir / ".artifacts" / "pulumi-preview",
        backend_url="file:///tmp/backend",
        secrets_provider="",
        runner=fake_runner,
    )
    result = module._run_with_observable_output(fake_context, ["pulumi", "version"])
    captured = capsys.readouterr()
    assert result.returncode == 7  # nosec B101
    assert "captured stdout" in captured.out  # nosec B101
    assert "captured stderr" in captured.err  # nosec B101

    popen_calls: list[list[str]] = []

    class FakeProcess:
        stdout = io.StringIO("line one\nline two\n")

        def wait(self) -> int:
            return 3

    def fake_popen(command, **kwargs):
        popen_calls.append(command)
        return FakeProcess()

    monkeypatch.setattr(module.subprocess, "Popen", fake_popen)
    default_context = module.CommandContext(
        root_dir=context_dir,
        env={"EXAMPLE": "1"},
        pulumi_dir=context_dir / "pulumi",
        policy_pack_dir=context_dir / "policy",
        plan_dir=context_dir / ".artifacts" / "pulumi-plan",
        preview_artifact_dir=context_dir / ".artifacts" / "pulumi-preview",
        backend_url="file:///tmp/backend",
        secrets_provider="",
        runner=module.DEFAULT_RUNNER,
    )
    streamed = module._run_with_observable_output(default_context, ["pulumi", "about"])
    assert streamed.returncode == 3  # nosec B101
    assert streamed.stdout == "line one\nline two\n"  # nosec B101
    assert popen_calls == [["pulumi", "about"]]  # nosec B101
    assert "line one" in capsys.readouterr().out  # nosec B101

    class FakeProcessWithoutStdout:
        stdout = None

        def wait(self) -> int:
            return 0

    monkeypatch.setattr(
        module.subprocess,
        "Popen",
        lambda command, **kwargs: FakeProcessWithoutStdout(),
    )
    no_stdout = module._run_with_observable_output(
        default_context, ["pulumi", "whoami"]
    )
    assert no_stdout.returncode == 0  # nosec B101
    assert no_stdout.stdout == ""  # nosec B101


def test_run_pulumi_command_unhandled_apply_failures_return_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Unhandled Pulumi apply failures should propagate their return codes."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    context_dir = tmp_path / "repo"

    def plan_failure_runner(command, **kwargs):
        if len(command) > 3 and command[3] == "up" and "--plan" in command:
            return subprocess.CompletedProcess(command, 42, stdout="", stderr="boom")
        return subprocess.CompletedProcess(command, 0, stdout="")

    prod_context = module.CommandContext(
        root_dir=context_dir,
        env={
            "GITHUB_ACTIONS": "true",
            "PULUMI_EXPECTED_SHA": "e" * 40,
        },
        pulumi_dir=context_dir / "pulumi",
        policy_pack_dir=context_dir / "policy",
        plan_dir=context_dir / ".artifacts" / "pulumi-plan",
        preview_artifact_dir=context_dir / ".artifacts" / "pulumi-preview",
        backend_url="file:///tmp/backend",
        secrets_provider="awskms://alias/example?region=eu-central-1",
        runner=plan_failure_runner,
    )
    assert (  # nosec B101
        module._run_up_plan_stack(prod_context, "prod", tmp_path / "prod.plan") == 42
    )

    direct_calls: list[list[str]] = []

    def direct_runner(command, **kwargs):
        direct_calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="")

    direct_context = module.CommandContext(
        root_dir=context_dir,
        env={},
        pulumi_dir=context_dir / "pulumi",
        policy_pack_dir=context_dir / "policy",
        plan_dir=context_dir / ".artifacts" / "pulumi-plan",
        preview_artifact_dir=context_dir / ".artifacts" / "pulumi-preview",
        backend_url="file:///tmp/backend",
        secrets_provider="",
        runner=direct_runner,
    )
    assert module._run_up_stack(direct_context, "test") is None
    assert any(  # nosec B101
        len(command) > 3 and command[3] == "up" for command in direct_calls
    )

    ci_success_calls: list[list[str]] = []

    def ci_success_runner(command, **kwargs):
        ci_success_calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="")

    ci_success_context = module.CommandContext(
        root_dir=context_dir,
        env={"GITHUB_ACTIONS": "true", "PULUMI_EXPECTED_SHA": "g" * 40},
        pulumi_dir=context_dir / "pulumi",
        policy_pack_dir=context_dir / "policy",
        plan_dir=context_dir / ".artifacts" / "pulumi-plan",
        preview_artifact_dir=context_dir / ".artifacts" / "pulumi-preview",
        backend_url="file:///tmp/backend",
        secrets_provider="awskms://alias/example?region=eu-central-1",
        runner=ci_success_runner,
    )
    assert module._run_up_stack(ci_success_context, "test") == 1  # nosec B101
    assert ci_success_calls == []  # nosec B101

    def direct_failure_runner(command, **kwargs):
        return subprocess.CompletedProcess(command, 17, stdout="", stderr="boom")

    failed_context = module.CommandContext(
        root_dir=context_dir,
        env={},
        pulumi_dir=context_dir / "pulumi",
        policy_pack_dir=context_dir / "policy",
        plan_dir=context_dir / ".artifacts" / "pulumi-plan",
        preview_artifact_dir=context_dir / ".artifacts" / "pulumi-preview",
        backend_url="file:///tmp/backend",
        secrets_provider="awskms://alias/example?region=eu-central-1",
        runner=direct_failure_runner,
    )
    assert module._run_up_stack(failed_context, "test") == 17  # nosec B101


def test_run_pulumi_command_dispatch_propagates_apply_failures(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Command dispatch should return failed up-plan and up statuses."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    context_dir = tmp_path / "repo"
    plan_dir = context_dir / ".artifacts" / "pulumi-plan"
    plan_dir.mkdir(parents=True)
    plan_file = plan_dir / f"{module._safe_artifact_stem('test')}.plan"
    plan_file.write_text("plan", encoding="utf-8")
    (plan_dir / "manifest.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "createdAtEpoch": 1000,
                "commitSha": "sha-a",
                "backendUrl": "file:///tmp/backend",
                "pulumiDir": "pulumi",
                "policyPackDir": "policy",
                "stacks": [
                    {
                        "stack": "test",
                        "planFile": f".artifacts/pulumi-plan/{plan_file.name}",
                        "planSha256": hashlib.sha256(b"plan").hexdigest(),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    context = module.CommandContext(
        root_dir=context_dir,
        env={"PULUMI_PLAN_NOW_EPOCH": "1000", "PULUMI_EXPECTED_SHA": "sha-a"},
        pulumi_dir=context_dir / "pulumi",
        policy_pack_dir=context_dir / "policy",
        plan_dir=plan_dir,
        preview_artifact_dir=context_dir / ".artifacts" / "pulumi-preview",
        backend_url="file:///tmp/backend",
        secrets_provider="",
        runner=lambda command, **kwargs: subprocess.CompletedProcess(command, 0),
    )

    monkeypatch.setattr(module, "_select_or_init_stack", lambda *args: None)
    monkeypatch.setattr(module, "_run_up_plan_stack", lambda *args: 13)
    assert module._run_up_plan_command(context, ["test"]) == 13  # nosec B101

    seen_up_stacks: list[str] = []

    def fake_up_stack(_context, stack):
        seen_up_stacks.append(stack)
        return None if stack == "first" else 11

    monkeypatch.setattr(module, "_run_up_stack", fake_up_stack)
    assert module._run_regular_command("up", context, ["first", "second"]) == 11
    assert seen_up_stacks == ["first", "second"]  # nosec B101


def test_run_plan_command_does_not_cancel_before_preview(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Plan creation should not cancel a possibly active update before preview."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    context_dir = tmp_path / "repo"
    plan_dir = context_dir / ".artifacts" / "pulumi-plan"
    preview_dir = context_dir / ".artifacts" / "pulumi-preview"
    calls: list[list[str]] = []

    def fake_runner(command, **kwargs):
        calls.append(command)
        if len(command) > 3 and command[3] == "preview":
            plan_path = Path(command[command.index("--save-plan") + 1])
            plan_path.parent.mkdir(parents=True, exist_ok=True)
            plan_path.write_text("plan", encoding="utf-8")
            stdout = kwargs.get("stdout")
            if stdout is not None:
                stdout.write("{}")
        return subprocess.CompletedProcess(command, 0, stdout="")

    context = module.CommandContext(
        root_dir=context_dir,
        env={"GITHUB_ACTIONS": "true", "PULUMI_COMMIT_SHA": "a" * 40},
        pulumi_dir=context_dir / "pulumi",
        policy_pack_dir=context_dir / "policy",
        plan_dir=plan_dir,
        preview_artifact_dir=preview_dir,
        backend_url="file:///tmp/backend",
        secrets_provider="",
        runner=fake_runner,
    )

    def fake_write_preview_summary(_root_dir, _preview_file, summary_file, **_kwargs):
        summary_file.write_text("summary\n", encoding="utf-8")

    monkeypatch.setattr(module, "_select_or_init_stack", lambda *args: None)
    monkeypatch.setattr(module, "_write_preview_summary", fake_write_preview_summary)
    assert module._run_plan_command(context, ["test"]) == 0  # nosec B101
    assert not any(  # nosec B101
        len(command) > 3 and command[3] == "cancel" for command in calls
    )


def test_run_pulumi_command_runs_generic_and_plan_without_github_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Cover non-plan command dispatch and plan summaries without GitHub outputs."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    repo_dir = tmp_path / "repo"
    pulumi_dir = repo_dir / "pulumi"
    policy_dir = repo_dir / "policy"
    pulumi_dir.mkdir(parents=True)
    policy_dir.mkdir()
    monkeypatch.setattr(module, "repo_root", lambda _: repo_dir)
    monkeypatch.setenv("PULUMI_STACK", "test")
    monkeypatch.setenv(
        "PULUMI_SECRETS_PROVIDER", "awskms://alias/example?region=eu-central-1"
    )
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)

    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        calls.append(command)
        if command[0] == "pulumi" and command[3] == "preview":
            stdout = kwargs.get("stdout")
            if stdout is not None:
                stdout.write('{"changeSummary": {}, "steps": []}')
            if "--save-plan" in command:
                plan_path = Path(command[command.index("--save-plan") + 1])
                plan_path.write_text("plan", encoding="utf-8")
            return subprocess.CompletedProcess(command, 0)
        if command[:3] == ["uv", "--project", str(repo_dir)]:
            return subprocess.CompletedProcess(command, 0, stdout="summary\n")
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.setattr(module, "run", fake_run)
    assert module.main(["preview"]) == 0  # nosec B101
    preview_called = any(
        len(command) > 3 and command[3] == "preview" for command in calls
    )
    assert preview_called  # nosec B101

    calls.clear()
    assert module.main(["plan"]) == 0  # nosec B101
    assert "summary" in capsys.readouterr().out  # nosec B101
    assert all("plan_files<<EOF" not in str(command) for command in calls)  # nosec B101


def test_select_stack_for_preview_returns_none_for_existing_stack(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Existing stacks should bypass the create-with-provider flow entirely."""
    module = load_script_module(monkeypatch, "run_pulumi_preview")
    pulumi_dir = tmp_path / "pulumi"
    pulumi_dir.mkdir()
    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.setattr(module, "run", fake_run)
    result = module._select_stack_for_preview(
        pulumi_dir,
        "dev",
        env={"PULUMI_BACKEND_URL": "file:///tmp/backend"},
        uses_file_backend=True,
        secrets_provider="awskms://alias/example?region=eu-central-1",
    )

    assert result is None, (  # nosec B101
        f"expected existing stack select to return None, got {result}"
    )
    expected_calls = [
        [
            "pulumi",
            "-C",
            str(pulumi_dir),
            "stack",
            "select",
            "dev",
            "--non-interactive",
        ]
    ]
    assert calls == expected_calls, f"unexpected stack select calls: {calls!r}"  # nosec B101


def test_run_pulumi_preview_main_keeps_shared_backends_read_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Fail fast instead of creating typo stacks in shared preview backends."""
    module = load_script_module(monkeypatch, "run_pulumi_preview")
    repo_dir = tmp_path / "repo"
    pulumi_dir = repo_dir / "pulumi"
    policy_dir = repo_dir / "policy"
    preview_dir = repo_dir / ".artifacts" / "pulumi-preview"
    preview_dir.mkdir(parents=True)
    pulumi_dir.mkdir()
    policy_dir.mkdir()
    monkeypatch.setattr(module, "repo_root", lambda _: repo_dir)
    monkeypatch.setenv("PULUMI_BACKEND_URL", "s3://shared-backend")
    monkeypatch.setattr(module, "discover_stacks", lambda *args: ["missing-stack"])

    run_calls: list[tuple[list[str], dict[str, str]]] = []

    def fake_run(command, **kwargs):
        env = kwargs.get("env", {})
        run_calls.append((command, env))
        if command[0] == "pulumi" and command[3:6] == [
            "stack",
            "select",
            "missing-stack",
        ]:
            return subprocess.CompletedProcess(
                command,
                255,
                stderr="error: no stack named missing-stack found\n",
            )
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.setattr(module, "run", fake_run)
    assert module.main() == 255  # nosec B101

    error_output = capsys.readouterr().err
    assert "shared-backend previews will not create missing stacks" in error_output  # nosec B101
    assert "no stack named missing-stack found" in error_output  # nosec B101
    selected_missing_stack = any(
        command[3:7] == ["stack", "select", "missing-stack", "--non-interactive"]
        for command, _ in run_calls
    )
    created_stack = any("--create" in command for command, _ in run_calls)
    assert selected_missing_stack  # nosec B101
    assert not created_stack  # nosec B101


def test_run_pulumi_preview_main_returns_file_backend_select_failures(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Require an explicit KMS secrets provider before creating file-backed stacks."""
    module = load_script_module(monkeypatch, "run_pulumi_preview")
    repo_dir = tmp_path / "repo"
    pulumi_dir = repo_dir / "pulumi"
    policy_dir = repo_dir / "policy"
    preview_dir = repo_dir / ".artifacts" / "pulumi-preview"
    preview_dir.mkdir(parents=True)
    pulumi_dir.mkdir()
    policy_dir.mkdir()
    monkeypatch.setattr(module, "repo_root", lambda _: repo_dir)
    monkeypatch.delenv("PULUMI_BACKEND_URL", raising=False)
    monkeypatch.delenv("PULUMI_SECRETS_PROVIDER", raising=False)
    monkeypatch.setattr(module, "discover_stacks", lambda *args: ["dev"])

    run_calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        run_calls.append(command)
        if command[0] == "pulumi" and command[3:6] == ["stack", "select", "dev"]:
            return subprocess.CompletedProcess(
                command,
                1,
                stderr="error: no stack named dev found\n",
            )
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.setattr(module, "run", fake_run)
    assert module.main() == 1  # nosec B101

    error_output = capsys.readouterr().err
    assert "file-backed previews require PULUMI_SECRETS_PROVIDER" in error_output  # nosec B101
    assert "shared-backend previews will not create missing stacks" not in error_output  # nosec B101
    selected_dev_stack = any(
        command[3:7] == ["stack", "select", "dev", "--non-interactive"]
        for command in run_calls
    )
    assert selected_dev_stack  # nosec B101


def test_select_stack_for_preview_surfaces_stack_init_failures(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Propagate init failures after a missing file-backed stack selection."""
    module = load_script_module(monkeypatch, "run_pulumi_preview")
    pulumi_dir = tmp_path / "pulumi"
    pulumi_dir.mkdir()

    def fake_run(command, **kwargs):
        if command[0] == "pulumi" and command[3:6] == ["stack", "select", "dev"]:
            return subprocess.CompletedProcess(
                command,
                1,
                stderr="error: no stack named dev found\n",
            )
        if command[0] == "pulumi" and command[3:6] == ["stack", "init", "dev"]:
            return subprocess.CompletedProcess(
                command,
                255,
                stderr="error: access denied to KMS key\n",
            )
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.setattr(module, "run", fake_run)
    result = module._select_stack_for_preview(
        pulumi_dir,
        "dev",
        env={"PULUMI_BACKEND_URL": "file:///tmp/backend"},
        uses_file_backend=True,
        secrets_provider="awskms://alias/example?region=eu-central-1",
    )

    assert result == 255
    assert "access denied to KMS key" in capsys.readouterr().err


def test_select_stack_for_preview_handles_empty_stderr_error_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Cover the stderr-free branches for shared, missing-provider, and init errors."""
    module = load_script_module(monkeypatch, "run_pulumi_preview")
    pulumi_dir = tmp_path / "pulumi"
    pulumi_dir.mkdir()

    def shared_run(command, **kwargs):
        if command[0] == "pulumi" and command[3:6] == ["stack", "select", "dev"]:
            return subprocess.CompletedProcess(command, 1, stderr="")
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.setattr(module, "run", shared_run)
    assert (
        module._select_stack_for_preview(
            pulumi_dir,
            "dev",
            env={"PULUMI_BACKEND_URL": "s3://shared-backend"},
            uses_file_backend=False,
            secrets_provider="awskms://alias/example?region=eu-central-1",
        )
        == 1
    )

    def missing_provider_run(command, **kwargs):
        if command[0] == "pulumi" and command[3:6] == ["stack", "select", "dev"]:
            return subprocess.CompletedProcess(command, 1, stderr="")
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.setattr(module, "run", missing_provider_run)
    assert (
        module._select_stack_for_preview(
            pulumi_dir,
            "dev",
            env={"PULUMI_BACKEND_URL": "file:///tmp/backend"},
            uses_file_backend=True,
            secrets_provider="",
        )
        == 1
    )

    def init_failure_run(command, **kwargs):
        if command[0] == "pulumi" and command[3:6] == ["stack", "select", "dev"]:
            return subprocess.CompletedProcess(command, 1, stderr="")
        if command[0] == "pulumi" and command[3:6] == ["stack", "init", "dev"]:
            return subprocess.CompletedProcess(command, 1, stderr="")
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.setattr(module, "run", init_failure_run)
    assert (
        module._select_stack_for_preview(
            pulumi_dir,
            "dev",
            env={"PULUMI_BACKEND_URL": "file:///tmp/backend"},
            uses_file_backend=True,
            secrets_provider="awskms://alias/example?region=eu-central-1",
        )
        == 1
    )


@pytest.mark.parametrize(
    "command_name, action, plan_flag",
    [
        ("plan", "preview", "--save-plan"),
        ("up-plan", "up", "--plan"),
    ],
)
def test_saved_plan_commands_refresh_cloud_state_without_separate_refresh(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, command_name, action, plan_flag
):
    """Both plan phases reconcile drift; preview never writes a checkpoint."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    calls = []
    context = module.CommandContext(
        root_dir=tmp_path,
        env={},
        pulumi_dir=tmp_path / "pulumi",
        policy_pack_dir=tmp_path / "policy",
        plan_dir=tmp_path / "plans",
        preview_artifact_dir=tmp_path / "preview",
        backend_url="s3://state/test",
        secrets_provider="awskms://alias/test",
        runner=lambda command, **kwargs: calls.append(command),
    )
    plan = tmp_path / "plans/reviewed.plan"
    module._run_stack_command(
        context,
        module.StackCommand(command_name, "test", plan_path=plan),
    )
    assert len(calls) == 1
    command = calls[0]
    assert command[3] == action
    assert command.count("--refresh") == 1
    assert command[command.index(plan_flag) + 1] == str(plan)
    assert command[command.index("--policy-pack") + 1] == str(tmp_path / "policy")
    assert not {"--target", "--replace", "--force"}.intersection(command)


def test_saved_plan_replay_prepares_mandatory_policy_pack(monkeypatch, tmp_path):
    """Gated replay validates policy even when the preview pack ran elsewhere."""
    module = load_script_module(monkeypatch, "run_pulumi_command")
    prepared = []
    monkeypatch.setattr(module, "run", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        module, "_prepare_policy_pack", lambda root, env: prepared.append(root)
    )
    context = module.CommandContext(
        root_dir=tmp_path,
        env={},
        pulumi_dir=tmp_path / "pulumi",
        policy_pack_dir=tmp_path / "policy",
        plan_dir=tmp_path / "plans",
        preview_artifact_dir=tmp_path / "preview",
        backend_url="s3://state/test",
        secrets_provider="awskms://alias/test",
        runner=lambda *args, **kwargs: None,
    )
    module._login_and_prepare("up-plan", context)
    assert prepared == [tmp_path]
