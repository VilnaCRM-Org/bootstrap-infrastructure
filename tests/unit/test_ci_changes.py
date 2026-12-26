"""Contract tests for the PR change-detection helper."""

from __future__ import annotations

import re
import runpy
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import ci_changes  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
BASE = "a" * 40
HEAD = "b" * 40


def _only(groups, *true_names):
    return {name for name, value in groups.items() if value} == set(true_names)


def _runner(stdout=b"", error=None):
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        if error is not None:
            raise error
        return subprocess.CompletedProcess(argv, 0, stdout=stdout)

    run.calls = calls
    return run


def test_docs_change_runs_python_contract_tests_only():
    # The unit suite reads docs/, so a docs change still runs the python jobs.
    assert _only(ci_changes.classify(["docs/ci-architecture.md"]), "python")
    assert _only(ci_changes.classify(["CHANGELOG.md"]))


@pytest.mark.parametrize(
    "path", ["ruff.toml", ".ruff.toml", "ty.toml", "CONTRIBUTING.md"]
)
def test_root_files_that_a_python_job_reads_run_it(path):
    assert ci_changes.classify([path])["python"]


def test_empty_path_list_classifies_nothing():
    assert _only(ci_changes.classify([]))


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/x.yml",
        "Makefile",
        "docker-compose.yml",
        "docker-compose.ci.yml",
        "Dockerfile",
        "Dockerfile.dev",
        "pyproject.toml",
        "uv.lock",
        "scripts/ci_changes.py",
        ".dockerignore",
        ".env.empty",
    ],
)
def test_run_all_paths_enable_every_group(path):
    groups = ci_changes.classify(["docs/a.md", path])
    expected = ci_changes.all_groups(True)
    # The cluster e2e has its own, narrower run-all list.
    expected["cluster"] = ci_changes._matches(path, ci_changes.CLUSTER_RUN_ALL_PATTERNS)
    # The Rust programs run for their own files only.
    expected["components"] = False
    assert groups == expected


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/pr-heavy.yml",
        "Makefile",
        "Dockerfile",
        "pyproject.toml",
        "uv.lock",
        "scripts/ci_changes.py",
        "platform/addons/argocd/values.yaml",
        "charts/vilna-service/Chart.yaml",
        "scripts/platform_tree.py",
        "scripts/_script_support.py",
        "scripts/_cluster_secrets_keys.py",
        "scripts/_cluster_secrets_errors.py",
        "tests/fixtures/platform/tenancy/tenants/a.yaml",
        "tests/fixtures/platform/argocd/x.yaml",
        "tests/charts/vilna-service-consumer/values/valid/web.yaml",
        "tests/charts/vendor/gateway-api-v1.7.0/httproute-crd.yaml",
    ],
)
def test_cluster_group_runs_for_its_inputs(path):
    assert ci_changes.classify(["docs/a.md", path])["cluster"]


def test_cluster_group_covers_every_test_path_that_the_platform_scripts_read():
    scripts = sorted((ROOT / "scripts").glob("platform_*.py"))
    named = {
        path
        for script in scripts
        for path in re.findall(
            # Only paths from the root: `platform/addons/x/tests/` is in the group by
            # its first directory.
            r"(?<!/)tests/(?!unit/|pulumi/)[\w./-]+",
            script.read_text(encoding="utf-8"),
        )
    }
    assert any(path.startswith("tests/charts/") for path in named)
    missed = [
        path
        for path in sorted(named)
        if not ci_changes.classify([f"{path.rstrip('/')}/x"])["cluster"]
    ]
    assert missed == []


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/nightly-quality.yml",
        ".github/workflows/k8s-edge-spike.yml",
        ".github/workflows/pr-checks.yml",
        ".github/actions/dev-image/action.yml",
        "docker-compose.yml",
        ".dockerignore",
        ".env.empty",
        "docs/ci-architecture.md",
        "pulumi/clusters/x.py",
        "tests/unit/test_x.py",
        "scripts/contabo_preapply_guard.py",
    ],
)
def test_cluster_group_skips_unrelated_paths(path):
    groups = ci_changes.classify(["docs/a.md", path])
    assert not groups["cluster"]
    # Run-all paths still enable every other group.
    if ci_changes._matches(path, ci_changes.RUN_ALL_PATTERNS):
        narrow = ci_changes.NARROW_RUN_ALL
        assert all(value for name, value in groups.items() if name not in narrow)


def test_components_run_for_their_own_files_only():
    assert _only(ci_changes.classify(["components/a/src/lib.rs"]), "components")
    # A run-all path next to them does not switch them off.
    assert ci_changes.classify(["Makefile", "components/a/Cargo.toml"])["components"]
    assert _only(
        ci_changes.classify(["components/a/Dockerfile"]), "components", "docker"
    )
    # The cases that the status page and the alert bridge share.
    assert ci_changes.classify(["tests/fixtures/redaction/cases.json"])["components"]


def test_platform_change_also_runs_python_contract_tests():
    groups = ci_changes.classify(["platform/apps/argocd/values.yaml"])
    assert _only(groups, "platform", "cluster", "python")
    groups = ci_changes.classify(["scripts/platform_tree.py"])
    assert groups["platform"] and groups["python"] and groups["bats"]


def test_python_sources_enable_python_only():
    assert _only(ci_changes.classify(["pulumi/clusters/x.py"]), "python")
    assert _only(ci_changes.classify(["tests/unit/test_x.py"]), "python")
    for path in (".gitignore", ".env.dist", ".qlty/qlty.toml"):
        assert _only(ci_changes.classify([path]), "python")


def test_nested_stack_yaml_runs_yamllint():
    groups = ci_changes.classify(["pulumi/clusters/Pulumi.main.yaml"])
    assert _only(groups, "python", "yaml")


def test_bats_docker_yaml_and_specs_groups():
    assert _only(ci_changes.classify(["scripts/doctor.py"]), "python", "bats")
    assert _only(
        ci_changes.classify(["tests/unit/make_targets.bats"]), "python", "bats"
    )
    assert _only(ci_changes.classify(["tools/Dockerfile.x"]), "docker")
    assert _only(ci_changes.classify([".hadolint.yaml"]), "docker", "yaml")
    assert _only(ci_changes.classify([".yamllint.yml"]), "yaml")
    assert _only(
        ci_changes.classify(["specs/retired-aws-platform/q.json"]),
        "python",
    )


def test_changed_paths_parses_nul_separated_output():
    run = _runner(b"a.md\0docs/b.md\0")
    assert ci_changes.changed_paths(BASE, HEAD, run) == ["a.md", "docs/b.md"]
    argv, kwargs = run.calls[0]
    assert argv == [
        "git",
        "diff",
        "--name-only",
        "--no-renames",
        "-z",
        f"{BASE}...{HEAD}",
    ]
    assert kwargs["check"] is True


@pytest.mark.parametrize(
    "error",
    [OSError("no git"), subprocess.CalledProcessError(128, "git")],
)
def test_changed_paths_returns_none_on_failure(error):
    assert ci_changes.changed_paths(BASE, HEAD, _runner(error=error)) is None


def test_push_event_enables_everything_without_running_git():
    run = _runner(b"docs/a.md\0")
    groups = ci_changes.resolve_groups("push", BASE, HEAD, run)
    assert groups == ci_changes.all_groups(True)
    assert not run.calls


@pytest.mark.parametrize("event", ["merge_group", "schedule", "workflow_dispatch", ""])
def test_non_pr_events_enable_everything(event):
    assert ci_changes.resolve_groups(
        event, BASE, HEAD, _runner()
    ) == ci_changes.all_groups(True)


@pytest.mark.parametrize(
    ("base", "head"),
    [("", HEAD), (BASE, ""), ("--output=x", HEAD), (BASE, "main")],
)
def test_unresolvable_shas_enable_everything(base, head):
    run = _runner(b"docs/a.md\0")
    groups = ci_changes.resolve_groups("pull_request", base, head, run)
    assert groups == ci_changes.all_groups(True)
    assert not run.calls


def test_failed_or_empty_diff_enables_everything():
    failed = _runner(error=OSError("x"))
    assert ci_changes.resolve_groups(
        "pull_request", BASE, HEAD, failed
    ) == ci_changes.all_groups(True)
    empty = _runner(b"")
    assert ci_changes.resolve_groups(
        "pull_request", BASE, HEAD, empty
    ) == ci_changes.all_groups(True)


def test_pull_request_diff_is_classified():
    run = _runner(b"CHANGELOG.md\0")
    assert _only(ci_changes.resolve_groups("pull_request", BASE, HEAD, run))


def test_render_lowercases_booleans():
    assert ci_changes.render({"python": True, "bats": False}) == [
        "python=true",
        "bats=false",
    ]


def test_main_writes_github_output_and_summary(tmp_path, capsys):
    out = tmp_path / "out"
    env = {
        "GITHUB_EVENT_NAME": "pull_request",
        "BASE_SHA": BASE,
        "HEAD_SHA": HEAD,
        "GITHUB_OUTPUT": str(out),
    }
    assert ci_changes.main([], env, _runner(b"platform/a.yaml\0")) == 0
    lines = out.read_text().splitlines()
    assert lines == [
        "python=true",
        "platform=true",
        "cluster=true",
        "bats=false",
        "docker=false",
        "yaml=false",
        "service_publish=false",
        "components=false",
    ]
    assert "ci-changes event=pull_request:" in capsys.readouterr().out


def test_main_without_output_file_and_args_override(capsys):
    argv = ["--event", "push", "--base", BASE, "--head", HEAD]
    assert ci_changes.main(argv, {}, _runner()) == 0
    assert "python=true" in capsys.readouterr().out
    assert ci_changes.main([], {}, _runner()) == 0
    assert "event=unknown" in capsys.readouterr().out


def test_main_defaults_to_process_environment(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    assert ci_changes.main([]) == 0
    assert "event=schedule" in capsys.readouterr().out


def test_script_entrypoint_exits_zero(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    monkeypatch.setattr(sys, "argv", ["ci_changes.py"])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(ci_changes.__file__, run_name="__main__")
    assert exit_info.value.code == 0
    assert "python=true" in capsys.readouterr().out


WORKFLOWS = sorted(
    (Path(__file__).resolve().parents[2] / ".github/workflows").glob("*.yml")
)


def _with_changes_job():
    loaded = {path.name: yaml.safe_load(path.read_text()) for path in WORKFLOWS}
    return {name: wf for name, wf in loaded.items() if "changes" in wf["jobs"]}


def test_changes_job_is_unprivileged_and_pinned_everywhere():
    workflows = _with_changes_job()
    assert len(workflows) >= 3
    assert {"pr-checks.yml", "pr-heavy.yml"} <= set(workflows)
    for name, workflow in workflows.items():
        job = workflow["jobs"]["changes"]
        assert job["name"] == "Detect changes", name
        assert job["permissions"] == {"contents": "read"}, name
        checkout, detect = job["steps"]
        assert checkout["uses"].startswith("actions/checkout@"), name
        assert checkout["with"] == {"fetch-depth": 0, "persist-credentials": False}
        assert detect["run"] == "python3 scripts/ci_changes.py", name
        assert set(detect["env"]) == {"BASE_SHA", "HEAD_SHA"}, name
        # Each of these groups gates a job of one workflow only.
        expected = set(ci_changes.GROUPS)
        if name != "pr-heavy.yml":
            expected -= {"cluster"}
        if name != "pr-checks.yml":
            expected -= {"components"}
        assert set(job["outputs"]) == expected, name


def test_gated_jobs_skip_by_job_condition_never_by_workflow_paths():
    for name, workflow in _with_changes_job().items():
        triggers = workflow.get("on", workflow.get(True))
        for trigger in triggers.values() if isinstance(triggers, dict) else ():
            assert not (isinstance(trigger, dict) and "paths" in trigger), name
        for key, job in workflow["jobs"].items():
            if key == "changes" or "needs.changes.outputs" not in str(
                job.get("if", "")
            ):
                continue
            needs = job["needs"]
            assert "changes" in ([needs] if isinstance(needs, str) else needs), (
                name,
                key,
            )


def test_components_job_runs_only_for_a_pull_request_that_changes_them():
    job = _workflow("pr-checks.yml")["jobs"]["components"]
    assert job["if"] == (
        "${{ !cancelled() && github.event_name == 'pull_request' && "
        "(needs.changes.result != 'success' || "
        "needs.changes.outputs.components == 'true') }}"
    )
    runs = [step["run"] for step in job["steps"] if "run" in step]
    assert runs == ["make test-alert-bridge"]


def test_service_publish_fixture_group():
    assert _only(
        ci_changes.classify(["tests/fixtures/service-publish/ok/x.txt"]),
        "python",
        "service_publish",
    )


def test_never_skipped_security_jobs_are_not_gated():
    security = yaml.safe_load((WORKFLOWS[0].parent / "pr-checks.yml").read_text())
    for key in ("secrets", "dependency_review"):
        assert "needs.changes" not in str(security["jobs"][key].get("if", ""))
        assert "changes" not in security["jobs"][key].get("needs", [])
    codeql = yaml.safe_load((WORKFLOWS[0].parent / "codeql.yml").read_text())
    assert "changes" not in codeql["jobs"]


PR_TYPES = ["opened", "synchronize", "reopened", "ready_for_review"]
DRAFT_GUARD = "!github.event.pull_request.draft"
# Required checks: on drafts they must fail, never skip (issue #257).
REQUIRED_DEFERRED = {
    "local_battery": "Local Battery",
}
# Informational jobs: drafts may skip them.
OPTIONAL_DEFERRED = {
    "pr-heavy.yml": "cluster",
}
HEAVY = "pr-heavy.yml"
CHECKS = "pr-checks.yml"


def _workflow(name):
    return yaml.safe_load((WORKFLOWS[0].parent / name).read_text())


def _pr_types(workflow):
    return workflow.get("on", workflow.get(True))["pull_request"]["types"]


def test_required_heavy_checks_fail_on_drafts_and_run_when_ready():
    """A draft can never leave a passing required heavy check behind."""
    workflow = _workflow(HEAVY)
    assert _pr_types(workflow) == PR_TYPES
    changes_if = workflow["jobs"]["changes"]["if"]
    assert changes_if == "${{ " + DRAFT_GUARD + " }}"
    for key, check in REQUIRED_DEFERRED.items():
        job = workflow["jobs"][key]
        assert job["name"] == check
        # No draft guard on the job: a skipped job would report as passing.
        assert "draft" not in job["if"], key
        assert job["if"].startswith("${{ !cancelled() && (needs.changes.result"), key
        stub = job["steps"][0]
        assert stub["if"] == "${{ github.event.pull_request.draft }}", key
        assert stub["run"].rstrip().endswith("exit 1"), key
        assert job["steps"][1]["uses"].startswith("actions/checkout@"), key


def test_informational_heavy_jobs_skip_on_drafts():
    for name, key in OPTIONAL_DEFERRED.items():
        workflow = _workflow(name)
        assert _pr_types(workflow) == PR_TYPES, name
        assert DRAFT_GUARD in workflow["jobs"][key]["if"], name
    checks = _workflow(CHECKS)["jobs"]
    assert "if" not in checks["changes"]
    assert DRAFT_GUARD not in checks["static"]["if"]


def test_fast_checks_still_run_on_every_draft_push():
    workflow = _workflow(CHECKS)
    triggers = workflow.get("on", workflow.get(True))
    assert triggers["pull_request"] is None
    jobs = workflow["jobs"]
    assert {"unit", "ruff", "actionlint", "static", "structural"} <= set(jobs)
    # Platform CI makes clusters, so it waits for ready_for_review like the heavy one.
    deferred = {HEAVY, "platform-ci.yml"}
    per_push = []
    for path in WORKFLOWS:
        loaded = yaml.safe_load(path.read_text())
        on = loaded.get("on", loaded.get(True))
        if isinstance(on, dict) and "pull_request" in on and path.name not in deferred:
            per_push.append(path.name)
    assert {CHECKS, "codeql.yml"} <= set(per_push)
    for name in per_push:
        text = (WORKFLOWS[0].parent / name).read_text()
        assert "pull_request.draft" not in text, name
        assert "ready_for_review" not in text, name
    # The fast jobs must never move into the draft-aware heavy workflow.
    heavy_keys = set(_workflow(HEAVY)["jobs"])
    assert heavy_keys == {"changes", "local_battery", "cluster"}


def test_mutation_edge_spike_and_canary_never_run_on_pull_requests():
    text = "".join(path.read_text() for path in WORKFLOWS)
    assert "make test-mutation" not in text
    for name in ("k8s-edge-spike.yml", "canary-e2e.yml"):
        workflow = _workflow(name)
        triggers = workflow.get("on", workflow.get(True))
        assert set(triggers) == {"schedule", "workflow_dispatch"}, name


def test_coverage_combines_the_data_of_unit_and_policy():
    checks = _workflow(CHECKS)["jobs"]
    assert set(checks["coverage"]["needs"]) == {"changes", "unit", "policy"}
    runs = [s.get("run", "") for s in checks["coverage"]["steps"]]
    assert "make test-coverage" in runs
    for forbidden in ("make test-unit", "make test-policy"):
        assert not any(forbidden in run for run in runs)
    for job, name in (
        ("unit", "coverage-unit"),
        ("policy", "coverage-policy"),
    ):
        uploads = [
            s
            for s in checks[job]["steps"]
            if s.get("uses", "").startswith("actions/upload-artifact@")
        ]
        assert [u["with"]["name"] for u in uploads] == [name], job
        assert uploads[0]["with"]["include-hidden-files"] is True
        assert uploads[0]["with"]["if-no-files-found"] == "error"
    download = next(
        s
        for s in checks["coverage"]["steps"]
        if s.get("uses", "").startswith("actions/download-artifact@")
    )
    assert download["with"] == {
        "pattern": "coverage-*",
        "merge-multiple": True,
        "path": ".",
    }


def test_local_battery_runs_only_what_no_other_job_runs():
    steps = _workflow(HEAVY)["jobs"]["local_battery"]["steps"]
    runs = "\n".join(s.get("run", "") for s in steps)
    assert "make ci-guardrails" in runs.splitlines()
    assert "make ci-pr" not in runs
    assert "make test-unit" not in runs
    checks = _workflow(CHECKS)["jobs"]
    covered = " ".join(
        s.get("run", "") for job in checks.values() for s in job.get("steps", [])
    )
    # Everything `make ci-pr` runs besides the guardrails has its own job.
    for target in (
        "test-pulumi",
        "test-dispatch-guards",
        "test-policy",
        "test-ruff",
        "test-ty",
        "test-maintainability",
        "test-architecture",
        "test-dependency-hygiene",
        "test-actionlint",
        "test-yaml",
        "test-dockerfile",
        "test-unit",
        "test-coverage",
        "test-cli",
        "test-secrets",
        "test-deps-security",
        "test-bandit",
    ):
        assert f"make {target}" in covered, target
