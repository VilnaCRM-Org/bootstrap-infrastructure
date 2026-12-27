"""The workflows around the test gates of a release (E36, S37.3)."""

from __future__ import annotations

import json
import os
import re
import subprocess  # nosec B404
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _verification as vf  # noqa: E402
import cross_service_e2e as e2e  # noqa: E402
import deployed_verify as dv  # noqa: E402
from _site_probe import SITES  # noqa: E402

WORKFLOWS = ROOT / ".github/workflows"
CALLER_TEXT = (ROOT / "docs/examples/deployed-verify.yml").read_text(encoding="utf-8")
PIN = re.compile(r"[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)+@[0-9a-f]{40}")


def load(name: str) -> dict[Any, Any]:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def steps(job: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item.get("name", item.get("uses")): item for item in job["steps"]}


def bash(run: str, cwd: Path, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # nosec B603
        ["/bin/bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", run],
        cwd=cwd,
        env={"PATH": os.environ["PATH"], "HOME": str(cwd), **env},
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


# The quality target (S36.1)

QUALITY = load("service-publish.yml")["jobs"]["quality"]
PUBLISH = load("service-publish.yml")["jobs"]["publish"]


def test_nothing_is_built_unless_the_target_passed() -> None:
    """A job without a condition runs only after a success of the one it needs."""
    assert PUBLISH["needs"] == "quality"
    assert "if" not in PUBLISH
    # A skipped job would also skip the jobs of the caller after the publish.
    assert "if" not in QUALITY
    for name in ("Check out the exact commit", "Run the target"):
        assert steps(QUALITY)[name]["if"] == "inputs.quality-target != ''"


def test_the_target_runs_on_the_exact_commit_without_any_secret() -> None:
    assert QUALITY["permissions"] == {"contents": "read"}
    assert "environment" not in QUALITY and "secrets." not in str(QUALITY)
    checkout = steps(QUALITY)["Check out the exact commit"]
    assert PIN.fullmatch(checkout["uses"])
    assert checkout["with"] == {
        "ref": "${{ github.sha }}",
        "persist-credentials": False,
    }


@pytest.mark.parametrize(
    ("target", "required", "text"),
    [
        ("", "", ""),
        ("", "true", "must set the input quality-target"),
        ("-f x", "", "must be one make target"),
        ("a=b", "", "must be one make target"),
        ("a b", "true", "must be one make target"),
        ("good", "true", ""),
    ],
)
def test_a_missing_target_is_named(
    tmp_path: Path, target: str, required: str, text: str
) -> None:
    item = steps(QUALITY)["Check the declared target"]
    assert item["env"]["REQUIRED"] == "${{ vars.QUALITY_TARGET_REQUIRED }}"
    found = bash(item["run"], tmp_path, TARGET=target, REQUIRED=required)
    assert (found.returncode != 0) is bool(text)
    assert text in found.stdout


def test_a_passing_and_a_failing_repository(tmp_path: Path) -> None:
    (tmp_path / "Makefile").write_text("good:\n\t@echo ran\nbad:\n\t@exit 3\n")
    run = steps(QUALITY)["Run the target"]["run"]
    assert bash(run, tmp_path, TARGET="good").stdout == "ran\n"
    assert bash(run, tmp_path, TARGET="bad").returncode != 0


# The reusable workflow (S37.3)

VERIFY = load("deployed-verify.yml")


def test_no_job_gets_more_than_it_needs() -> None:
    assert VERIFY["permissions"] == {}
    assert set(VERIFY[True]) == {"workflow_call"}
    for job in VERIFY["jobs"].values():
        assert job["permissions"] == {"contents": "read"}
        for item in job["steps"]:
            assert "${{" not in item.get("run", "")
            if "uses" in item and not item["uses"].startswith("./"):
                assert PIN.fullmatch(item["uses"])
            if item.get("uses", "").startswith("actions/checkout@"):
                assert item["with"]["persist-credentials"] is False


def test_only_these_steps_can_see_the_token_and_only_on_demand() -> None:
    users = []
    for key, job in VERIFY["jobs"].items():
        if key == "refusal":
            continue
        # Test and prod have different tokens, so each has an environment of its own.
        assert job["environment"] == (
            "${{ inputs.shadow && (inputs.profile == 'prod' && 'deployed-verify-prod'"
            " || 'deployed-verify') || '' }}"
        )
        for name, item in steps(job).items():
            if "secrets." in str(item):
                users.append(name)
                assert item["env"]["SHADOW_TOKEN"] == (
                    "${{ inputs.shadow && secrets.VERIFY_SHADOW_TOKEN || '' }}"
                )
    assert users == [
        "Check the suites, the digest and the site",
        "Run the suite",
        "Refuse a report with a token or a leaked header",
        "Ask the site again and conclude",
    ]


def test_the_refusal_test_runs_only_for_a_service_with_a_tenant(tmp_path: Path) -> None:
    job = VERIFY["jobs"]["refusal"]
    assert job["if"] == "needs.plan.outputs.refusal != ''"
    assert job["environment"] == (
        "${{ inputs.profile == 'prod' && 'deployed-verify-prod' || 'deployed-verify' }}"
    )
    item = steps(job)["Send the delete that the gateway must refuse"]
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/gateway_conformance.py").write_text(
        "import os, pathlib, sys\n"
        "files = [pathlib.Path(sys.argv[n]) for n in (7, 9)]\n"
        "print(*sys.argv[1:6], *(f.read_text() for f in files))\n"
        "print(*(oct(f.stat().st_mode & 0o77) for f in files))\n"
    )
    env = {
        "PROFILE": "prod",
        "REFUSAL": "/api/users/{id}",
        "RUNNER_TEMP": str(tmp_path),
        "SYNTHETIC_TOKEN": "one",
        "ACCOUNT_TOKEN": "two",
    }
    assert set(item["env"]) | {"PROFILE", "RUNNER_TEMP"} == set(env)
    found = bash(item["run"], tmp_path, **env)
    assert found.stdout.splitlines() == [
        "tenant --environment prod --path /api/users/{id} one two",
        "0o0 0o0",
    ]
    for name in ("SYNTHETIC_TOKEN", "ACCOUNT_TOKEN"):
        found = bash(item["run"], tmp_path, **{**env, name: ""})
        assert found.returncode == 1 and "holds no VERIFY_" in found.stdout


def test_a_report_is_published_only_after_the_scan() -> None:
    suite = steps(VERIFY["jobs"]["suite"])
    names = list(suite)
    scan = "Refuse a report with a token or a leaked header"
    assert names.index("Run the suite") < names.index(scan)
    assert names.index(scan) < names.index("Publish the report") == len(names) - 1
    assert "steps.scan.outcome == 'success'" in suite["Publish the report"]["if"]
    assert suite["Publish the report"]["with"]["path"] == "${{ inputs.reports }}"
    assert suite[scan]["env"]["REPORTS"] == "${{ inputs.reports }}"
    assert "continue-on-error" not in str(VERIFY)


def test_each_failure_alone_makes_the_run_red() -> None:
    suite = VERIFY["jobs"]["suite"]
    assert suite["strategy"]["fail-fast"] is False
    assert suite["strategy"]["matrix"] == {
        "target": "${{ fromJSON(needs.plan.outputs.suites) }}"
    }
    assert suite["needs"] == "plan"
    assert VERIFY["jobs"]["result"]["needs"] == ["plan", "refusal", "suite"]
    assert VERIFY["jobs"]["result"]["if"] == "always()"


def conclude(tmp_path: Path, site: int, **needs: str) -> tuple[int, str]:
    """Run the last step; ``site`` is the exit code of the second question."""
    (tmp_path / "scripts").mkdir()
    fake = f"raise SystemExit({site})\n"
    (tmp_path / "scripts/deployed_verify.py").write_text(fake)
    output = tmp_path / "output"
    item = steps(VERIFY["jobs"]["result"])["Ask the site again and conclude"]
    env = {
        "PLAN": "success",
        "SUITES": '["a"]',
        "UNTESTED": "",
        "REFUSAL": "",
        "REFUSED": "skipped",
        "COMMIT": "a" * 40,
        "SERVICE": "website",
        "PROFILE": "test",
        "RUN_URL": "https://run",
        "GITHUB_OUTPUT": str(output),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        **needs,
    }
    assert set(item["env"]) - {"SHADOW_TOKEN"} <= set(env)
    return bash(item["run"], tmp_path, **env).returncode, output.read_text()


@pytest.mark.parametrize(
    ("plan", "suites", "suite", "site", "want"),
    [
        ("success", '["a"]', "success", 0, "success"),
        ("success", '["a"]', "failure", 0, "failure"),
        ("success", '["a"]', "cancelled", 0, "failure"),
        ("success", '["a"]', "skipped", 0, "failure"),
        ("success", '["a"]', "success", 1, "failure"),
        ("failure", "", "skipped", 0, "failure"),
        ("success", "[]", "skipped", 1, "none"),
    ],
)
def test_the_conclusion(
    tmp_path: Path, plan: str, suites: str, suite: str, site: int, want: str
) -> None:
    code, text = conclude(tmp_path, site, PLAN=plan, SUITES=suites, SUITE=suite)
    assert (code != 0) is (want == "failure")
    assert text == f"conclusion={want}\nrun-url=https://run\n"


@pytest.mark.parametrize(
    ("untested", "refusal", "refused", "suite", "want"),
    [
        ("true", "", "skipped", "success", "untested"),
        ("true", "", "skipped", "failure", "failure"),
        ("", "/a/{id}", "success", "success", "success"),
        ("", "/a/{id}", "failure", "success", "failure"),
        ("", "/a/{id}", "skipped", "success", "failure"),
        ("", "/a/{id}", "cancelled", "success", "failure"),
    ],
)
def test_untested_and_not_refused_are_never_a_pass(
    tmp_path: Path, untested: str, refusal: str, refused: str, suite: str, want: str
) -> None:
    more = {"UNTESTED": untested, "REFUSAL": refusal, "REFUSED": refused}
    code, text = conclude(tmp_path, 0, SUITE=suite, **more)
    assert (code == 0) is (want == "success")
    assert text == f"conclusion={want}\nrun-url=https://run\n"


def test_a_service_without_a_site_is_untested_and_red(tmp_path: Path) -> None:
    more = {"SUITES": "[]", "SUITE": "skipped", "UNTESTED": "true"}
    code, text = conclude(tmp_path, 0, **more)
    assert code == 1 and text.startswith("conclusion=untested\n")


def test_a_suite_without_its_token_does_not_start(tmp_path: Path) -> None:
    (tmp_path / "Makefile").write_text("a:\n\t@echo ran\n")
    run = steps(VERIFY["jobs"]["suite"])["Run the suite"]["run"]
    env = {"TARGET": "a", "SHADOW_TOKEN": ""}
    assert bash(run, tmp_path, SHADOW_REQUIRED="true", **env).returncode == 1
    assert bash(run, tmp_path, SHADOW_REQUIRED="false", **env).stdout == "ran\n"
    ask = steps(VERIFY["jobs"]["plan"])["Check the suites, the digest and the site"]
    found = bash(ask["run"], tmp_path, SHADOW_REQUIRED="true", SHADOW_TOKEN="")
    assert found.returncode == 1 and "holds no VERIFY_SHADOW_TOKEN" in found.stdout


# The caller of a service repository


def caller() -> dict[Any, Any]:
    return yaml.safe_load(CALLER_TEXT.replace("<COMMIT>", "a" * 40))


def test_the_caller_fits_the_reusable_workflow() -> None:
    document = caller()
    job = document["jobs"]["verify"]
    assert vf.PINNED.fullmatch(job["uses"])
    assert set(job["with"]) <= set(VERIFY[True]["workflow_call"]["inputs"])
    assert dv.suites(job["with"]["suites"], "test")
    # The website writes into no tenant, so no run of it is untested.
    assert "api-suites" not in job["with"] and "website" in dv.WITHOUT_TENANTS
    assert job["permissions"] == {"contents": "read"}
    assert job["secrets"] == {
        "VERIFY_SHADOW_TOKEN": "${{ secrets.VERIFY_SHADOW_TOKEN }}"
    }
    assert document["permissions"] == {}
    push = document[True]["push"]
    assert push == {"branches": ["main"], "paths": ["deploy/chart/release.yaml"]}
    assert "schedule" in document[True]
    # Every reference is the placeholder, so nobody copies a branch by mistake.
    assert set(re.findall(r"bootstrap-infrastructure/\S+@(\S+)", CALLER_TEXT)) == {
        "<COMMIT>"
    }


def test_the_caller_takes_what_the_plugin_of_the_canary_sends() -> None:
    contract = "components/github-verify/internal/contract/contract.go"
    names = re.findall(r'Input\w+\s+= "([\w-]+)"', (ROOT / contract).read_text())
    inputs = caller()[True]["workflow_dispatch"]["inputs"]
    assert len(names) == 4 and set(names) == set(inputs)
    job = caller()["jobs"]
    # The plugin names its Rollout, and then the run must test the canary of it.
    assert job["verify"]["with"]["shadow"] == "${{ inputs.rollout != '' }}"
    assert "vilna-dispatch[bot]" in job["guard"]["with"]["allowlist"].split(",")


def test_the_caller_is_off_by_default_and_found_by_its_correlation_id() -> None:
    document = caller()
    assert document["jobs"]["guard"]["if"] == "vars.DEPLOYED_VERIFY_ENABLED == 'true'"
    assert document["jobs"]["verify"]["needs"] == "guard"
    assert "github.ref == 'refs/heads/main'" in document["jobs"]["verify"]["if"]
    assert document["run-name"].startswith("${{ inputs.correlation-id ||")
    group = document["concurrency"]["group"]
    # Two runs by hand never share a group, so neither stops the other.
    assert "github.event_name == 'push' && 'push' || github.run_id" in group


@pytest.mark.parametrize("known", [True, False])
def test_the_next_failure_uses_the_open_issue(tmp_path: Path, known: bool) -> None:
    job = caller()["jobs"]["alert"]
    assert job["if"].startswith("failure() && needs.guard.result == 'success' &&")
    assert "&& github.event_name != 'workflow_dispatch' &&" in job["if"]
    assert job["permissions"] == {"issues": "write"}
    title = "The suites against test failed"
    listed = [{"number": 5, "title": "other"}, {"number": 9, "title": title}]
    (tmp_path / "issues").write_text(json.dumps(listed if known else listed[:1]))
    log = tmp_path / "log"
    stub = tmp_path / "bin/gh"
    stub.parent.mkdir()
    stub.write_text(
        '#!/bin/bash\nif [[ "$2" == list ]]; then cat issues; exit; fi\n'
        'echo "$2 $3" >> log\n'
    )
    stub.chmod(0o755)
    run = steps(job)["Open or update one issue"]["run"]
    path = f"{stub.parent}:{os.environ['PATH']}"
    found = bash(run, tmp_path, PATH=path, RUN_URL="https://run")
    assert found.returncode == 0, found.stderr
    assert log.read_text() == ("comment 9\n" if known else "create --title\n")


# The cross-service suite and the statuses


@pytest.mark.parametrize(
    ("name", "switch", "job"),
    [
        ("cross-service-e2e.yml", "CROSS_SERVICE_E2E_ENABLED", "suite"),
        ("deploy-status.yml", "DEPLOY_STATUS_ENABLED", "write"),
    ],
)
def test_a_workflow_that_is_off_uses_no_runner(
    name: str, switch: str, job: str
) -> None:
    document = load(name)
    assert document["permissions"] == {}
    guard = document["jobs"]["dispatch-guard"]
    assert guard["if"] == f"vars.{switch} == 'true'"
    assert set(document["jobs"]) == {"dispatch-guard", job}
    real = document["jobs"][job]
    # Without always() a skipped guard skips this job too.
    assert real["needs"] == "dispatch-guard" and "always()" not in real["if"]
    assert "github.ref == 'refs/heads/main'" in real["if"]
    assert set(real["permissions"].values()) == {"read"}
    assert set(real["permissions"]) <= {"actions", "contents"}


def test_a_refused_run_replaces_no_other() -> None:
    suite = load("cross-service-e2e.yml")
    assert "concurrency" not in suite
    assert suite["jobs"]["suite"]["concurrency"]["cancel-in-progress"] is False
    status = load("deploy-status.yml")["concurrency"]
    by_hand = "github.event_name == 'workflow_dispatch' && github.run_id"
    assert by_hand in status["group"]


def test_the_suite_gets_exactly_its_settings() -> None:
    job = load("cross-service-e2e.yml")["jobs"]["suite"]
    assert job["environment"] == "cross-service-e2e"
    assert set(steps(job)["Run the steps"]["env"]) == set(e2e.SETTINGS)
    assert job["name"] == vf.E2E_JOB
    assert VERIFY["jobs"]["result"]["name"] == vf.VERIFY_JOB
    assert vf.E2E_PATH == ".github/workflows/cross-service-e2e.yml"


def test_the_status_token_can_do_nothing_else() -> None:
    job = load("deploy-status.yml")["jobs"]["write"]
    mint = steps(job)["Mint a token that only writes statuses of this repository"]
    given = {k: v for k, v in mint["with"].items() if k.startswith("permission-")}
    assert given == {"permission-statuses": "write"}
    assert job["strategy"]["matrix"]["service"] == list(SITES)


def test_every_switch_is_documented() -> None:
    text = (ROOT / "docs/test-gates.md").read_text(encoding="utf-8")
    for name in (
        "QUALITY_TARGET_REQUIRED",
        "RELEASE_LINK_CHECKS",
        "DEPLOYED_VERIFY_ENABLED",
        "DEPLOYED_VERIFY_REQUIRED",
        "CROSS_SERVICE_E2E_ENABLED",
        "CROSS_SERVICE_E2E_REQUIRED",
        "DEPLOY_STATUS_ENABLED",
    ):
        assert f"`{name}`" in text
