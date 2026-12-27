"""Workflow, Renovate and Makefile contracts for platform pins (C-50, C-51, B-52)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/pr-checks.yml"
HEAVY_WORKFLOW = ROOT / ".github/workflows/pr-heavy.yml"
DEV_IMAGE_ACTION = "./.github/actions/dev-image"
RESTORE_STEP = {
    "name": "Restore cached dev image",
    "uses": DEV_IMAGE_ACTION,
    "with": {"mode": "restore"},
}
PLATFORM_VERSIONS_JOBS = ("platform", "comment")
RENOVATE = ROOT / ".github/renovate.json"
MAKEFILE = ROOT / "Makefile"
FULL_SHA = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")
EXPRESSION = re.compile(r"\$\{\{.*?\}\}", re.DOTALL)
# Read-only: actions: read lets the dev image restore check the PR cache scope.
PR_WORKFLOW_PERMISSIONS = {"contents": "read", "actions": "read"}
CANCEL_PULL_REQUESTS = "${{ github.event_name == 'pull_request' }}"


def load_pr_checks() -> dict[Any, Any]:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def load_workflow() -> dict[Any, Any]:
    """Return PR Checks restricted to the platform-versions jobs."""
    workflow = load_pr_checks()
    jobs = {key: workflow["jobs"][key] for key in PLATFORM_VERSIONS_JOBS}
    return {**workflow, "jobs": jobs}


def steps(job: dict[str, Any]) -> list[dict[str, Any]]:
    return job["steps"]


def test_c50_triggers_are_pull_request_only() -> None:
    triggers = load_workflow()[True]
    assert set(triggers) == {"pull_request"}
    assert triggers["pull_request"] is None
    assert "pull_request_target" not in WORKFLOW.read_text(encoding="utf-8")


def test_c50_top_level_permissions_are_read_only() -> None:
    workflow = load_workflow()
    assert workflow["permissions"] == PR_WORKFLOW_PERMISSIONS
    assert workflow["defaults"] == {"run": {"shell": "bash"}}
    concurrency = workflow["concurrency"]
    assert concurrency["cancel-in-progress"] == CANCEL_PULL_REQUESTS
    assert "github.workflow" in concurrency["group"]


def test_c50_validate_job_is_unprivileged_and_bounded() -> None:
    job = load_workflow()["jobs"]["platform"]
    assert "permissions" not in job
    assert job["timeout-minutes"] == 40
    first = steps(job)[0]
    assert first["uses"].startswith("actions/checkout@")
    assert first["with"] == {"persist-credentials": False}
    base = next(step for step in steps(job) if "base.sha" in json.dumps(step))
    assert base["if"] == "github.event_name == 'pull_request'"
    assert base["with"]["path"] == ".artifacts/platform-base"
    assert base["with"]["persist-credentials"] is False
    runs = [step.get("run") for step in steps(job)]
    assert "make start" in runs and "make test-platform-versions" in runs
    start = runs.index("make start")
    assert steps(job)[start - 1] == RESTORE_STEP
    gate = next(s for s in steps(job) if s.get("run") == "make test-platform-versions")
    assert (
        gate["env"]["PLATFORM_VERSIONS_BASE_ROOT"].count(".artifacts/platform-base")
        == 1
    )
    summary = next(step for step in steps(job) if step.get("id") == "summary")
    assert summary["if"] == "always()"
    upload = next(
        s
        for s in steps(job)
        if s.get("uses", "").startswith("actions/upload-artifact@")
    )
    assert upload["if"] == "always()"
    assert upload["with"]["name"] == "platform-versions-diff"
    assert upload["with"]["retention-days"] == 7


def test_c50_comment_job_contract() -> None:
    job = load_workflow()["jobs"]["comment"]
    assert job["permissions"] == {"pull-requests": "write"}
    assert job["needs"] == "platform"
    assert job["timeout-minutes"] == 5
    condition = " ".join(job["if"].split())
    for needle in (
        "github.event_name == 'pull_request'",
        "github.event.pull_request.head.repo.full_name == github.repository",
        "needs.platform.outputs.diff_ready == 'true'",
    ):
        assert needle in condition
    assert job["env"]["GH_REPO"] == "${{ github.repository }}"
    assert job["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert job["env"]["PR_NUMBER"] == "${{ github.event.pull_request.number }}"
    assert job["env"]["HEAD_SHA"] == "${{ github.event.pull_request.head.sha }}"
    uses = [step["uses"] for step in steps(job) if "uses" in step]
    assert len(uses) == 1 and uses[0].startswith("actions/download-artifact@")
    assert not any("checkout" in use for use in uses)
    script = next(step["run"] for step in steps(job) if "run" in step)
    assert "gh api --paginate" in script
    assert "[0:60000]" in script
    assert "--rawfile" in script and "--input comment.json" in script
    assert "Head:" not in script
    assert 'merge result of head `" + $sha + "` onto base' in script
    assert "github-actions[bot]" in script and "startswith($marker)" in script
    assert (
        "^[1-9][0-9]*$" in script
        and "^[0-9a-f]{40}$" in script
        and "^[0-9]+$" in script
    )


def test_c50_validate_exposes_diff_ready_to_the_comment_job() -> None:
    job = load_workflow()["jobs"]["platform"]
    assert job["outputs"] == {"diff_ready": "${{ steps.summary.outputs.diff_ready }}"}


def test_c50_every_action_is_pinned_to_a_full_commit_sha() -> None:
    uses = [
        step["uses"]
        for job in load_workflow()["jobs"].values()
        for step in job["steps"]
        if "uses" in step and step["uses"] != DEV_IMAGE_ACTION
    ]
    assert uses
    assert all(FULL_SHA.match(value) for value in uses), uses


def test_c50_run_blocks_never_interpolate_expressions() -> None:
    for name, job in load_workflow()["jobs"].items():
        for step in job["steps"]:
            assert not EXPRESSION.search(step.get("run", "")), (name, step)


def test_c50_pr_controlled_values_only_reach_env_not_scripts() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    for expression in EXPRESSION.findall(text):
        assert "head_ref" not in expression and "title" not in expression
        assert "github.event.pull_request.body" not in expression


def test_c51_renovate_contract() -> None:
    config = json.loads(RENOVATE.read_text(encoding="utf-8"))
    assert config["enabledManagers"] == ["custom.regex"]
    assert config["minimumReleaseAge"] == "14 days"
    assert config["internalChecksFilter"] == "strict"
    assert config["automerge"] is False
    for rule in config["packageRules"]:
        assert rule.get("automerge", False) is False
    managers = config["customManagers"]
    assert len(managers) == 2
    for manager in managers:
        assert manager["customType"] == "regex"
        assert manager["managerFilePatterns"] == ["/^platform/versions\\.yaml$/"]
    assert {manager["versioningTemplate"] for manager in managers} == {
        "helm",
        "semver-coerced",
    }


def test_c51_a_tag_with_a_build_time_is_compared_by_it() -> None:
    # semver-coerced reads 19.0-202612070809-minimal-trixie as 19.0.0.
    config = json.loads(RENOVATE.read_text(encoding="utf-8"))
    rules = {
        name: rule["versioning"].removeprefix("regex:").replace("(?<", "(?P<")
        for rule in config["packageRules"]
        if "versioning" in rule
        for name in rule["matchPackageNames"]
    }
    pins = yaml.safe_load((ROOT / "platform/versions.yaml").read_text(encoding="utf-8"))
    tags = {
        image["name"]: image["tag"]
        for addon in pins["addons"].values()
        for image in addon["images"]
        if re.search(r"-\d{12}-", image["tag"])
    }
    assert rules.keys() == tags.keys()
    for name, tag in tags.items():
        match = re.fullmatch(rules[name], tag)
        assert match and f"-{match['build']}-" in tag
        assert not re.fullmatch(rules[name], re.sub(r"-\d{12}", "", tag))


def test_c51_renovate_files_do_not_diverge() -> None:
    assert not (ROOT / "renovate.json").exists()


def makefile_block(target: str) -> str:
    text = MAKEFILE.read_text(encoding="utf-8")
    start = text.index(f"\n{target}:") + 1
    lines = [text[start:].split("\n", 1)[0]]
    for line in text[start:].split("\n")[1:]:
        if line.startswith("\t") or not line.strip():
            if not line.strip():
                break
            lines.append(line)
        else:
            break
    return "\n".join(lines)


def test_b52_target_is_phony_and_documented() -> None:
    text = MAKEFILE.read_text(encoding="utf-8")
    assert ".PHONY: test-platform-versions\n" in text
    assert re.search(r"^test-platform-versions: ## \S", text, re.MULTILINE)
    assert len(re.findall(r"^test-platform-versions:", text, re.MULTILINE)) == 1


def test_b52_recipe_runs_ci_and_passes_base_root_only_when_set() -> None:
    block = makefile_block("test-platform-versions")
    assert "uv run python ./scripts/platform_versions.py ci" in block
    assert "--repo-root ." in block
    assert "--output-dir .artifacts/platform-versions" in block
    assert (
        "$(if $(strip $(PLATFORM_VERSIONS_BASE_ROOT)),"
        '--base-root "$(PLATFORM_VERSIONS_BASE_ROOT)")'
    ) in block
    assert block.count("--base-root") == 2
    assert "uv run python ./scripts/platform_event_envelope.py \\\n\t\t$(if " in block
    assert "$(COMPOSE) run --rm $(COMPOSE_SERVICE)" in block


# --- Platform CI (S4.2, FR-11)

PLATFORM_CI = HEAVY_WORKFLOW


def load_platform_ci() -> dict[Any, Any]:
    """Return the heavy workflow restricted to the Argo CD e2e cluster job."""
    workflow = yaml.safe_load(PLATFORM_CI.read_text(encoding="utf-8"))
    return {**workflow, "jobs": {"cluster": workflow["jobs"]["cluster"]}}


def load_static_job() -> dict[str, Any]:
    return load_pr_checks()["jobs"]["platform"]


def test_fr11_platform_ci_triggers_permissions_and_concurrency() -> None:
    workflow = yaml.safe_load(PLATFORM_CI.read_text(encoding="utf-8"))
    triggers = workflow[True]
    assert set(triggers) == {"pull_request"}
    assert triggers["pull_request"] == {
        "types": ["opened", "synchronize", "reopened", "ready_for_review"]
    }
    assert workflow["permissions"] == PR_WORKFLOW_PERMISSIONS
    assert workflow["defaults"] == {"run": {"shell": "bash"}}
    assert workflow["concurrency"] == load_workflow()["concurrency"]
    text = PLATFORM_CI.read_text(encoding="utf-8")
    assert "pull_request_target" not in text
    assert "secrets." not in text and "github.token" not in text


def test_fr11_static_job_runs_the_tree_check_in_compose() -> None:
    job = load_static_job()
    assert "permissions" not in job
    assert job["timeout-minutes"] == 40
    first = steps(job)[0]
    assert first["uses"].startswith("actions/checkout@")
    assert first["with"] == {"persist-credentials": False}
    runs = [step.get("run") for step in steps(job)]
    start = runs.index("make start")
    assert steps(job)[start - 1] == RESTORE_STEP
    assert runs[start + 1 : start + 3] == [
        "make test-platform-tree",
        "make test-platform-tenancy",
    ]


def test_fr11_cluster_job_matrix_and_failure_artifact() -> None:
    job = load_platform_ci()["jobs"]["cluster"]
    assert "permissions" not in job
    assert job["if"] == (
        "${{ !cancelled() && !github.event.pull_request.draft"
        " && (needs.changes.result != 'success'"
        " || needs.changes.outputs.cluster == 'true') }}"
    )
    assert job["timeout-minutes"] == 25
    matrix = {"cluster": ["k3d"]}
    assert job["strategy"] == {"fail-fast": False, "matrix": matrix}
    assert steps(job)[0]["with"] == {"persist-credentials": False}
    gate = next(s for s in steps(job) if s.get("run") == "make test-platform-cluster")
    assert gate["env"] == {"CLUSTER": "${{ matrix.cluster }}"}
    install = next(s for s in steps(job) if "ARG UV_SHA256_AMD64" in s.get("run", ""))
    assert "sha256sum -c -" in install["run"]
    assert "--proto '=https'" in install["run"]
    uploads = [
        s
        for s in steps(job)
        if s.get("uses", "").startswith("actions/upload-artifact@")
    ]
    upload, evidence, smoke = uploads
    # A stuck upload must not hide the result of the e2e until the job limit.
    assert [s.get("timeout-minutes") for s in uploads] == [3, 3, 3]
    assert upload["if"] == "failure()"
    assert upload["with"]["path"] == ".artifacts/platform-tree/"
    assert upload["with"]["retention-days"] == 7
    assert evidence["if"] == "always()"
    assert evidence["uses"] == upload["uses"]
    assert evidence["with"]["path"] == ".artifacts/platform-tree/**/netpol.txt"
    assert evidence["with"]["name"] == "platform-tenancy-netpol-${{ matrix.cluster }}"
    assert evidence["with"]["retention-days"] == 7
    assert smoke["if"] == "always()"
    assert smoke["uses"] == upload["uses"]
    assert smoke["with"]["path"] == ".artifacts/platform-tree/**/chart-smoke.txt"
    assert smoke["with"]["name"] == "platform-chart-smoke-${{ matrix.cluster }}"
    assert smoke["with"]["retention-days"] == 7


def test_canary_workflow_runs_nightly_or_by_hand_without_credentials() -> None:
    path = PLATFORM_CI.with_name("canary-e2e.yml")
    text = path.read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    # Pull requests are excluded: one analysis takes 10 minutes and there are several.
    assert set(workflow[True]) == {"schedule", "workflow_dispatch"}
    assert re.fullmatch(r"\d+ \d+ \* \* \*", workflow[True]["schedule"][0]["cron"])
    assert workflow["permissions"] == {"contents": "read"}
    jobs = workflow["jobs"]
    assert list(jobs) == ["dispatch-guard", "canary_e2e"]
    assert jobs["dispatch-guard"]["uses"] == "./.github/workflows/dispatch-guard.yml"
    job = jobs["canary_e2e"]
    assert job["needs"] == "dispatch-guard"
    assert "github.triggering_actor == github.actor" in job["if"]
    assert "permissions" not in job and "environment" not in job
    assert job["timeout-minutes"] == 100
    assert steps(job)[0]["with"] == {"persist-credentials": False}
    cluster = steps(load_platform_ci()["jobs"]["cluster"])
    assert steps(job)[1] == cluster[1], "both install uv in the same way"
    runs = [step["run"] for step in steps(job) if "run" in step]
    assert runs[-1] == "make test-platform-cluster CLUSTER=canary"
    assert not any(EXPRESSION.search(run) for run in runs)
    assert all(FULL_SHA.match(s["uses"]) for s in steps(job) if "uses" in s)
    for word in ("secrets.", "vars.", "AWS_", "id-token", "github.token"):
        assert word not in text, word


def test_messaging_drills_run_for_their_paths_without_credentials() -> None:
    text = PLATFORM_CI.with_name("messaging-e2e.yml").read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    assert set(workflow[True]) == {"pull_request", "workflow_dispatch"}
    for pattern in workflow[True]["pull_request"]["paths"]:
        assert (ROOT / pattern.removesuffix("/**")).exists(), pattern
    assert workflow["permissions"] == {"contents": "read"}
    job = workflow["jobs"]["messaging_e2e"]
    assert job["needs"] == "dispatch-guard"
    assert "github.triggering_actor == github.actor" in job["if"]
    cluster = steps(load_platform_ci()["jobs"]["cluster"])
    assert steps(job)[1] == cluster[1], "both install uv in the same way"
    runs = [step["run"] for step in steps(job) if "run" in step]
    assert runs[-1] == "make test-platform-messaging"
    assert all(FULL_SHA.match(s["uses"]) for s in steps(job) if "uses" in s)
    for word in ("secrets.", "vars.", "AWS_", "id-token", "github.token"):
        assert word not in text, word


def test_fr11_platform_ci_actions_pinned_and_runs_free_of_expressions() -> None:
    jobs = {**load_platform_ci()["jobs"], "platform": load_static_job()}
    uses = [
        step["uses"]
        for job in jobs.values()
        for step in job["steps"]
        if "uses" in step and step["uses"] != DEV_IMAGE_ACTION
    ]
    assert uses and all(FULL_SHA.match(value) for value in uses), uses
    for name, job in jobs.items():
        for step in job["steps"]:
            assert not EXPRESSION.search(step.get("run", "")), (name, step)


def test_fr11_platform_tree_targets_are_phony_and_documented() -> None:
    text = MAKEFILE.read_text(encoding="utf-8")
    phony = ".PHONY: test-platform-tree test-platform-tenancy test-platform-cluster\n"
    assert phony in text
    for target in (
        "test-platform-tree",
        "test-platform-tenancy",
        "test-platform-cluster",
    ):
        assert re.search(rf"^{target}: ## \S", text, re.MULTILINE)
        assert len(re.findall(rf"^{target}:", text, re.MULTILINE)) == 1
    assert re.search(r"^CLUSTER \?= k3d$", text, re.MULTILINE)


def test_fr11_tree_target_checks_and_enforces_coverage_in_compose() -> None:
    block = makefile_block("test-platform-tree")
    assert "uv run python ./scripts/platform_tree.py check" in block
    assert "uv run pytest -q -rs $(PLATFORM_TREE_TESTS)" in block
    assert "scripts/platform_tenancy.py" in block
    include = (
        "--include='scripts/platform_tree.py,scripts/platform_tenancy.py,"
        "scripts/platform_services.py,scripts/platform_digest_e2e.py,"
        "scripts/platform_chart_smoke.py,scripts/platform_rollouts_smoke.py,"
        "scripts/platform_secrets_e2e.py,"
        "scripts/platform_edge.py,scripts/platform_canary_e2e.py,"
        "scripts/platform_admission.py,"
        "scripts/platform_observability.py,"
        "scripts/platform_local.py,scripts/platform_local_config.py,"
        "scripts/platform_local_data.py,scripts/platform_budget.py,"
        "scripts/platform_databases.py,"
        "scripts/platform_event_envelope.py,scripts/platform_messaging_e2e.py'"
    )
    assert f"{include} --fail-under=100" in block
    assert "uv run python ./scripts/platform_databases.py size" in block
    assert block.count("$(COMPOSE) run --rm") == 4
    text = MAKEFILE.read_text(encoding="utf-8")
    tests = re.search(r"^PLATFORM_TREE_TESTS \?= (.+)$", text, re.MULTILINE)
    assert tests and "tests/unit/test_platform_tenancy.py" in tests.group(1).split()
    assert "tests/unit/test_platform_tenancy_e2e.py" in tests.group(1).split()
    assert "tests/unit/test_platform_services.py" in tests.group(1).split()
    assert "tests/unit/test_platform_digest_e2e.py" in tests.group(1).split()
    assert "tests/unit/test_platform_admission.py" in tests.group(1).split()
    assert "tests/unit/test_platform_chart_smoke.py" in tests.group(1).split()
    assert "tests/unit/test_platform_edge.py" in tests.group(1).split()
    assert "tests/unit/test_platform_edge_tls_client.py" in tests.group(1).split()
    assert "tests/unit/test_platform_secrets_e2e.py" in tests.group(1).split()
    assert "tests/unit/test_platform_canary_e2e.py" in tests.group(1).split()
    assert "tests/unit/test_platform_databases.py" in tests.group(1).split()


def test_fr11_tenancy_target_installs_pinned_helm_and_checks_both_catalogs() -> None:
    block = makefile_block("test-platform-tenancy")
    assert block.count("$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python") == 16
    assert block.count("docker run --rm --network none -v ") == 9
    assert "$(UPTIME_PROXY_IMAGE) /test/proxy_test.sh" in block
    assert "$(VMALERT_TOOL_IMAGE) \\\n\t\tunittest --files=" in block
    assert "unittest $(OBSERVABILITY_TESTS:%=--files=/rules/%)" in block
    assert "unittest $(OBSERVABILITY_OPTIONS_TESTS:%=--files=/rules/%)" in block
    assert "charts/alert-bridge" in block
    assert "platform_observability.py lint \\\n\t\t--helm" in block
    assert "platform_budget.py check \\\n\t\t--helm" in block
    assert "scripts/platform_versions.py install-tools" in block
    tree = "platform_tree.py check \\\n\t\t--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm"
    assert block.count(tree) == 1
    assert "platform_edge.py check \\\n\t\t--helm $(PLATFORM_TENANCY_TOOLS)" in block
    install = (
        "--pins platform/versions.yaml --dest $(PLATFORM_TENANCY_TOOLS) --only helm"
    )
    assert install in block
    assert block.count("platform_tenancy.py check") == 2
    helm = "--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm"
    assert all(helm in item for item in block.split("platform_tenancy.py check")[1:])
    assert block.count("--catalog-extra tests/fixtures/platform/tenancy/tenants") == 1
    assert block.count("--catalog-extra tests/fixtures/platform/tenancy/shadow") == 1
    assert "http" not in block and "AWS" not in block


def test_fr11_cluster_target_runs_e2e_on_the_host() -> None:
    block = makefile_block("test-platform-cluster")
    assert "uv run python ./scripts/platform_tree.py e2e --cluster $(if " in block
    # `canary` is the measured canary on k3d; every other value is the cluster itself.
    assert "$(if $(filter canary,$(CLUSTER)),k3d --canary,$(CLUSTER))" in block
    assert "$(COMPOSE)" not in block


LIBRARY_WORKFLOW = WORKFLOW


def load_library_workflow() -> dict[Any, Any]:
    """Return PR Checks restricted to the library chart job."""
    workflow = yaml.safe_load(LIBRARY_WORKFLOW.read_text(encoding="utf-8"))
    return {**workflow, "jobs": {"lint-and-test": workflow["jobs"]["lint-and-test"]}}


def test_library_chart_triggers_are_pull_request_only() -> None:
    workflow = load_library_workflow()
    assert workflow["name"] == "PR Checks"
    triggers = workflow[True]
    assert set(triggers) == {"pull_request"}
    assert triggers["pull_request"] is None
    text = LIBRARY_WORKFLOW.read_text(encoding="utf-8")
    assert "pull_request_target" not in text
    assert "workflow_dispatch" not in text
    assert "secrets." not in text


def test_library_chart_permissions_shell_and_concurrency() -> None:
    workflow = load_library_workflow()
    assert workflow["permissions"] == PR_WORKFLOW_PERMISSIONS
    assert workflow["defaults"] == {"run": {"shell": "bash"}}
    assert workflow["concurrency"] == {
        "group": (
            "${{ github.workflow }}-"
            "${{ github.event.pull_request.number || github.sha }}"
        ),
        "cancel-in-progress": CANCEL_PULL_REQUESTS,
    }


def test_library_chart_job_is_unprivileged_bounded_and_runs_the_make_target() -> None:
    jobs = load_pr_checks()["jobs"]
    assert jobs["changes"]["name"] == "Detect changes"
    job = jobs["lint-and-test"]
    assert job["needs"] == "changes"
    assert job["if"] == (
        "${{ !cancelled() && (needs.changes.result != 'success' "
        "|| needs.changes.outputs.platform == 'true' "
        "|| needs.changes.outputs.components == 'true') }}"
    )
    assert job["name"] == "Lint and test library chart"
    assert job["runs-on"] == "ubuntu-latest"
    assert job["timeout-minutes"] == 20
    assert "permissions" not in job and "env" not in job
    first = steps(job)[0]
    assert first["uses"].startswith("actions/checkout@")
    assert first["with"] == {"persist-credentials": False}
    runs = [step.get("run") for step in steps(job)]
    # No cached image: the charts build reuses the BuildKit cache from make start.
    assert RESTORE_STEP not in steps(job)
    assert runs[1:3] == ["make start", "make test-library-chart"]
    upload = steps(job)[-1]
    assert upload["uses"].startswith("actions/upload-artifact@")
    assert upload["if"] == "always()"
    assert upload["with"]["path"] == ".artifacts/platform-library-chart/report.json"
    assert upload["with"]["if-no-files-found"] == "ignore"
    assert upload["with"]["retention-days"] == 7


def test_library_chart_actions_are_pinned_to_the_platform_versions_shas() -> None:
    reference = {
        step["uses"]
        for job in load_workflow()["jobs"].values()
        for step in job["steps"]
        if step.get("uses", "").startswith(("actions/checkout@", "actions/upload-art"))
    }
    uses = {
        step["uses"]
        for job in load_library_workflow()["jobs"].values()
        for step in job["steps"]
        if "uses" in step and step["uses"] != DEV_IMAGE_ACTION
    }
    assert uses and uses <= reference
    assert all(FULL_SHA.match(value) for value in uses), uses


def test_library_chart_run_blocks_never_interpolate_expressions() -> None:
    for name, job in load_library_workflow()["jobs"].items():
        for step in job["steps"]:
            assert not EXPRESSION.search(step.get("run", "")), (name, step)


def test_library_chart_make_target_is_phony_documented_and_not_in_battery() -> None:
    text = MAKEFILE.read_text(encoding="utf-8")
    assert ".PHONY: test-library-chart\n" in text
    assert len(re.findall(r"^test-library-chart:", text, re.MULTILINE)) == 1
    help_lines = re.findall(r"^test-library-chart: ## (\S.*)$", text, re.MULTILINE)
    assert len(help_lines) == 1
    assert len(re.findall(r"^[^\t\n].*## ", makefile_block("test-library-chart"))) == 1
    block = makefile_block("test-library-chart")
    assert "$(COMPOSE) run --rm $(CHARTS_COMPOSE_SERVICE)" in block
    assert "$(COMPOSE_SERVICE)" not in block
    assert "CHARTS_COMPOSE_SERVICE ?= charts\n" in text
    assert "\tmkdir -p .artifacts/platform-library-chart\n" in block
    assert "uv run python ./scripts/platform_library_chart.py ci" in block
    assert "--repo-root ." in block
    assert "--output-dir .artifacts/platform-library-chart" in block
    battery = makefile_block("test-battery")
    assert "test-library-chart" not in battery
