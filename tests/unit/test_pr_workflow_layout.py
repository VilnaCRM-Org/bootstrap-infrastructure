"""Contracts for the consolidated PR workflows and the cached dev image (#257)."""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"
ACTION = ROOT / ".github/actions/dev-image/action.yml"
CACHE_SHA = "55cc8345863c7cc4c66a329aec7e433d2d1c52a9"
FULL_SHA = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")

# The contexts of the `main` ruleset, as docs/ci-architecture.md lists them. A name
# that no job reports would block every pull request.
REQUIRED_CONTEXTS = (
    "Run Bats Tests",
    "CodeQL (actions)",
    "CodeQL (python)",
    "Dependency Review",
    "Local Battery",
    "Unit, policy and coverage",
    "Python static checks",
    "Security scans",
    "Workflow and file lint",
)
# Every security check that was required before the jobs were joined (#951),
# with the required job and the command that runs it now.
FORMER_SECURITY_CHECKS = {
    "Secrets Scan": ("Security scans", "make test-secrets"),
    "Dependency Audit": ("Security scans", "make test-deps-security"),
    "Bandit": ("Security scans", "make test-bandit"),
    "Actionlint": ("Workflow and file lint", "make test-actionlint"),
}
# Joined job -> (job name, change groups of the job, [(command, group), ...]).
JOINED_JOBS: dict[str, tuple[str, tuple[str, ...], list[tuple[str, str | None]]]] = {
    "python_tests": (
        "Unit, policy and coverage",
        ("python",),
        [
            ("make test-unit", "python"),
            ("make test-policy", "python"),
            ("make test-coverage", "python"),
        ],
    ),
    "python_static": (
        "Python static checks",
        ("python",),
        [
            ("make test-pulumi", "python"),
            ("make test-dispatch-guards", "python"),
            ("make test-ruff", "python"),
            ("make test-ty", "python"),
            ("make test-maintainability", "python"),
            ("make test-architecture", "python"),
            ("make test-dependency-hygiene", "python"),
        ],
    ),
    "security": (
        "Security scans",
        (),
        [
            ("make test-secrets", None),
            ("make test-deps-security", "python"),
            ("make test-bandit", "python"),
        ],
    ),
    "file_lint": (
        "Workflow and file lint",
        ("yaml", "docker"),
        [
            ("make test-actionlint", "yaml"),
            ("make test-yaml", "yaml"),
            ("make test-dockerfile", "docker"),
        ],
    ),
    "platform": (
        "Platform checks",
        ("platform",),
        [
            ("make test-platform-tree", "platform"),
            ("make test-platform-tenancy", "platform"),
            ("make test-platform-versions", "platform"),
            ("make test-platform-guardrails", "platform"),
            ("make test-platform-upkeep", "platform"),
        ],
    ),
}
AFTER_START = "!cancelled() && steps.start.outcome == 'success'"


def _load(path: Path) -> dict[Any, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _job_names() -> Counter[str]:
    names: Counter[str] = Counter()
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for key, job in _load(path)["jobs"].items():
            names[str(job.get("name", key))] += 1
    return names


def test_every_required_context_is_defined_exactly_once() -> None:
    names = _job_names()
    for context in REQUIRED_CONTEXTS:
        # CodeQL names are matrix expansions of one job name template.
        if context.startswith("CodeQL ("):
            continue
        assert names[context] == 1, context
    codeql = _load(WORKFLOWS / "codeql.yml")["jobs"]
    assert any("CodeQL" in str(job.get("name", "")) for job in codeql.values())


def test_required_checks_run_on_pull_requests_and_are_documented() -> None:
    reported: set[str] = set()
    for path in WORKFLOWS.glob("*.yml"):
        workflow = _load(path)
        if "pull_request" in workflow.get("on", workflow.get(True)):
            reported |= {str(job.get("name")) for job in workflow["jobs"].values()}
    codeql = {name for name in REQUIRED_CONTEXTS if name.startswith("CodeQL (")}
    assert set(REQUIRED_CONTEXTS) - codeql <= reported
    assert any(name.startswith("CodeQL (${{") for name in reported)
    document = (ROOT / "docs/ci-architecture.md").read_text(encoding="utf-8")
    listed = document.split("### Required checks", 1)[1].split("\n#", 1)[0]
    assert re.findall(r"^- `([^`]+)`", listed, re.M) == sorted(REQUIRED_CONTEXTS)


def test_each_pr_workflow_has_exactly_one_detect_changes_job() -> None:
    for name in ("pr-checks.yml", "pr-heavy.yml"):
        jobs = _load(WORKFLOWS / name)["jobs"]
        detect = [
            key for key, job in jobs.items() if job.get("name") == "Detect changes"
        ]
        assert detect == ["changes"], name


def _start_jobs(workflow: dict[Any, Any]) -> dict[str, list[dict[str, Any]]]:
    return {
        key: job["steps"]
        for key, job in workflow["jobs"].items()
        if any(step.get("run") == "make start" for step in job.get("steps", []))
    }


def test_make_start_jobs_restore_the_cached_image_right_before_start() -> None:
    seen = 0
    for name in ("pr-checks.yml", "pr-heavy.yml"):
        for key, steps in _start_jobs(_load(WORKFLOWS / name)).items():
            seen += 1
            index = next(i for i, s in enumerate(steps) if s.get("run") == "make start")
            checkout = next(
                i
                for i, s in enumerate(steps)
                if s.get("uses", "").startswith("actions/checkout@")
            )
            restore = steps[index - 1]
            # Bats rebuilds the test target and the library chart builds the
            # charts image: both need the BuildKit cache that only a real
            # make start build warms.
            if key in ("bats_tests", "lint-and-test"):
                assert restore.get("uses") != "./.github/actions/dev-image"
                continue
            assert restore == {
                "name": "Restore cached dev image",
                "uses": "./.github/actions/dev-image",
                "with": {"mode": "restore"},
            }, (name, key)
            assert checkout < index - 1, (name, key)
    assert seen == 8


def test_draft_stubs_stay_first_and_checkout_second() -> None:
    jobs = _load(WORKFLOWS / "pr-heavy.yml")["jobs"]
    for key in ("local_battery",):
        steps = jobs[key]["steps"]
        assert steps[0]["if"] == "${{ github.event.pull_request.draft }}", key
        assert steps[1]["uses"].startswith("actions/checkout@"), key


def test_dev_image_job_primes_the_cache() -> None:
    workflow = _load(WORKFLOWS / "dev-image-cache.yml")
    assert workflow[True] == {"push": {"branches": ["main"]}}
    assert workflow["concurrency"] == {
        "group": "${{ github.workflow }}-${{ github.sha }}",
        "cancel-in-progress": False,
    }
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["name"] == "Main Push"
    assert list(workflow["jobs"]) == ["dev_image", "secrets"]
    job = workflow["jobs"]["dev_image"]
    assert job["name"] == "Prime dev image cache"
    assert job["timeout-minutes"] == 20
    assert job["permissions"] == {"contents": "read"}
    assert "needs" not in job and "if" not in job
    assert job["steps"][0]["with"] == {"persist-credentials": False}
    assert job["steps"][-1]["with"] == {"mode": "prime"}
    primes = [
        path.name
        for path in WORKFLOWS.glob("*.yml")
        for other in _load(path)["jobs"].values()
        for step in other.get("steps", [])
        if step.get("with") == {"mode": "prime"}
    ]
    assert primes == ["dev-image-cache.yml"]


def test_every_push_to_main_is_still_scanned_for_secrets() -> None:
    job = _load(WORKFLOWS / "dev-image-cache.yml")["jobs"]["secrets"]
    assert job["name"] == "Main secrets scan"
    assert job["needs"] == "dev_image"
    assert job["if"] == "${{ !cancelled() }}"
    assert job["permissions"] == {"contents": "read"}
    assert job["steps"][0]["with"] == {
        "persist-credentials": False,
        "fetch-depth": 0,
    }
    assert job["steps"][1]["with"] == {"mode": "restore"}
    scan = job["steps"][-1]
    assert scan["run"] == "make test-secrets"
    assert scan["env"] == {
        "GITLEAKS_LOG_OPTS": (
            "${{ github.event.before != '0000000000000000000000000000000000000000'"
            " && format('--diff-merges=separate {0}..{1}', github.event.before,"
            " github.sha) || '' }}"
        )
    }
    assert all("if" not in step for step in job["steps"])


@pytest.mark.parametrize("name", ["pr-checks.yml", "pr-heavy.yml"])
def test_pull_request_checks_do_not_repeat_on_a_push_to_main(name: str) -> None:
    assert "push" not in _load(WORKFLOWS / name)[True]


def test_dependabot_opens_one_grouped_pull_request_per_ecosystem() -> None:
    config = _load(ROOT / ".github/dependabot.yml")
    ecosystems = [update["package-ecosystem"] for update in config["updates"]]
    assert sorted(ecosystems) == sorted(set(ecosystems))
    for update in config["updates"]:
        eco = update["package-ecosystem"]
        assert update["groups"] == {eco: {"patterns": ["*"]}}, eco
        assert update["schedule"] == {"interval": "weekly"}, eco


def test_dev_image_action_pins_caches_and_never_uses_restore_keys() -> None:
    text = ACTION.read_text(encoding="utf-8")
    action = _load(ACTION)
    assert "restore-keys" not in text
    uses = [s["uses"] for s in action["runs"]["steps"] if "uses" in s]
    assert {u.split("@")[0] for u in uses} == {
        "actions/cache/restore",
        "actions/cache/save",
    }
    for value in uses:
        assert FULL_SHA.match(value) and value.endswith(f"@{CACHE_SHA}"), value
    assert action["runs"]["using"] == "composite"
    for step in action["runs"]["steps"]:
        assert "${{" not in step.get("run", ""), step.get("name")


def test_dev_image_key_covers_inputs_digest_and_week() -> None:
    text = ACTION.read_text(encoding="utf-8")
    for needle in (
        "hashFiles('Dockerfile', '.dockerignore', 'pyproject.toml', "
        "'uv.lock', 'docker-compose*.yml', '.env.empty', "
        "'scripts/prepare_docker_context.py')",
        "ARG BASE_IMAGE=",
        "date -u +%G-W%V",
        "COMPOSE_TARGET:-dev",
        "dev-image-v2-${RUNNER_OS}-${RUNNER_ARCH}-${target}-u$(id -u)-g$(id -g)-"
        "${digest}-${week}-${FILES_HASH}",
    ):
        assert needle in text, needle


def test_dev_image_save_runs_only_for_pushes_to_main() -> None:
    steps = {s.get("name"): s for s in _load(ACTION)["runs"]["steps"]}
    save = steps["Save dev image cache"]
    assert save["uses"].startswith("actions/cache/save@")
    assert (
        save["if"]
        == "${{ inputs.mode == 'prime' && steps.build.outputs.save == 'true' }}"
    )
    build = steps["Build and archive dev image"]
    assert "steps.lookup.outputs.cache-hit != 'true'" in build["if"]
    script = build["run"]
    assert '"${EVENT_NAME}" = "push"' in script
    assert '"${REF}" = "refs/heads/main"' in script
    # Pull requests, same-repository ones included, never write the cache.
    assert "pull_request" not in script
    assert "HEAD_REPO" not in script
    assert script.index("make build") > script.index('"${trusted}" != "true"')
    # Restore mode never reaches a save step.
    assert "inputs.mode == 'restore'" not in save["if"]


def test_dev_image_restore_refuses_a_pull_request_scoped_entry() -> None:
    """An earlier commit of a PR can save a tampered image in the PR scope.

    Security review F1 (#257): after the download and before any load, the
    restore asks the cache API whether the PR scope holds an entry for the key
    and loads nothing when it does or when the API cannot be read. One call per
    cache hit keeps the shared GITHUB_TOKEN budget for the deploy workflows.
    """
    steps = {s.get("name"): s for s in _load(ACTION)["runs"]["steps"]}
    assert "Check pull request cache scope" not in steps
    load = steps["Load cached dev image"]
    assert load["env"]["GH_TOKEN"] == "${{ github.token }}"
    query = (
        'gh api -X GET "repos/${REPO}/actions/caches" -f key="${KEY}" '
        '-f ref="refs/pull/${PR_NUMBER}/merge"'
    )
    script = load["run"]
    assert script.count("gh api") == 1
    assert script.index(query) < script.index("docker load")
    assert '[ "${count}" != "0" ]' in script
    assert "trusted=false" in script
    # Only a main base scope is trusted (security re-review R2).
    assert '[ "${BASE_REF}" != "main" ]' in script
    assert script.index('"${BASE_REF}" != "main"') < script.index("gh api")
    assert '[ "${trusted}" = "true" ] && zstd -dc' in script
    assert steps["Restore dev image cache"]["if"] == "${{ inputs.mode == 'restore' }}"
    for name in ("pr-checks.yml", "pr-heavy.yml"):
        assert _load(WORKFLOWS / name)["permissions"] == {
            "contents": "read",
            "actions": "read",
        }, name


def test_mutation_is_not_a_github_job() -> None:
    assert _job_names()["Mutation"] == 0
    for path in WORKFLOWS.glob("*.yml"):
        assert "test-mutation" not in path.read_text(encoding="utf-8"), path.name


def _group(*names: str) -> str:
    outputs = " || ".join(f"needs.changes.outputs.{n} == 'true'" for n in names)
    return f"needs.changes.result != 'success' || {outputs}"


@pytest.mark.parametrize("key", sorted(JOINED_JOBS))
def test_joined_job_runs_every_check_as_its_own_step(key: str) -> None:
    name, groups, checks = JOINED_JOBS[key]
    job = _load(WORKFLOWS / "pr-checks.yml")["jobs"][key]
    assert job["name"] == name
    assert _job_names()[name] == 1
    assert job["needs"] == "changes"
    expected = f"!cancelled() && ({_group(*groups)})" if groups else "!cancelled()"
    assert job["if"] == f"${{{{ {expected} }}}}"
    assert "continue-on-error" not in str(job)
    steps = job["steps"]
    start = next(i for i, s in enumerate(steps) if s.get("run") == "make start")
    assert steps[start]["id"] == "start" and "if" not in steps[start]
    by_command = {
        step["run"]: step
        for step in steps[start + 1 :]
        if step.get("run", "").startswith("make ")
    }
    assert list(by_command) == [command for command, _ in checks]
    for command, group in checks:
        condition = AFTER_START + (f" && ({_group(group)})" if group else "")
        assert by_command[command]["if"] == f"${{{{ {condition} }}}}", command


def test_every_former_security_check_is_a_step_of_a_required_job() -> None:
    jobs = _load(WORKFLOWS / "pr-checks.yml")["jobs"]
    by_name = {job.get("name"): job for job in jobs.values()}
    for old, (name, command) in FORMER_SECURITY_CHECKS.items():
        assert name in REQUIRED_CONTEXTS, old
        assert command in [s.get("run") for s in by_name[name]["steps"]], old


def test_python_tests_job_measures_coverage_without_any_artifact() -> None:
    """The combined gate reads the data the two suites of the same job wrote."""
    job = _load(WORKFLOWS / "pr-checks.yml")["jobs"]["python_tests"]
    assert job["timeout-minutes"] == 60
    assert job["env"]["PULUMI_BACKEND_URL"] == "file:///workspace/.pulumi-backend"
    assert "artifact" not in str(job["steps"])
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    for suite in ("unit", "policy"):
        recipe = makefile.split(f"\ntest-{suite}:", 1)[1].split("\n\n", 1)[0]
        # A committed data file never reaches the combined gate.
        assert f"rm -f .coverage.{suite} .coverage.{suite}.*" in recipe


@pytest.mark.parametrize(
    "name",
    [
        "pr-checks.yml",
        "pr-heavy.yml",
        "platform-ci.yml",
        "codeql.yml",
        "service-publish-selftest.yml",
    ],
)
def test_only_a_replaced_pull_request_run_is_cancelled(name: str) -> None:
    concurrency = _load(WORKFLOWS / name)["concurrency"]
    assert (
        concurrency["cancel-in-progress"]
        == "${{ github.event_name == 'pull_request' }}"
    )
    assert "github.event.pull_request.number || github.sha" in concurrency["group"]


NIGHTLY = "nightly-clusters.yml"
# Nightly job -> the pull request job whose steps it repeats.
NIGHTLY_TWINS = {
    "cluster": "pr-heavy.yml",
    "bundle": "platform-ci.yml",
    "install": "platform-ci.yml",
    "local": "local-cluster.yml",
}


@pytest.mark.parametrize(
    ("name", "job", "clusters"),
    [
        ("pr-heavy.yml", "cluster", ["k3d"]),
        ("platform-ci.yml", "install", ["k3d", "k3d-unenforced"]),
        (NIGHTLY, "cluster", ["kind"]),
        (NIGHTLY, "install", ["kind"]),
    ],
)
def test_kind_runs_at_night_and_k3d_on_pull_requests(
    name: str, job: str, clusters: list[str]
) -> None:
    strategy = _load(WORKFLOWS / name)["jobs"][job]["strategy"]
    assert strategy["matrix"] == {"cluster": clusters}


@pytest.mark.parametrize("key", sorted(NIGHTLY_TWINS))
def test_nightly_jobs_repeat_the_steps_of_the_pull_request_jobs(key: str) -> None:
    """The steps read the cluster from the matrix, so they must be identical."""
    nightly = _load(WORKFLOWS / NIGHTLY)["jobs"][key]
    twin = _load(WORKFLOWS / NIGHTLY_TWINS[key])["jobs"]
    source = twin["scenario" if key == "local" else key]
    assert nightly["steps"] == source["steps"]
    for field in ("runs-on", "timeout-minutes", "env"):
        assert nightly.get(field) == source.get(field), field
    assert nightly["permissions"] == {"contents": "read"}


@pytest.mark.parametrize(
    "name", ["pr-checks.yml", "pr-heavy.yml", "platform-ci.yml", "codeql.yml"]
)
def test_no_dispatch_can_leave_a_skipped_required_check(name: str) -> None:
    """A skipped required check counts as passed, so none may be skipped by hand."""
    workflow = _load(WORKFLOWS / name)
    assert "workflow_dispatch" not in workflow[True]
    if name != "codeql.yml":
        assert "schedule" not in workflow[True]


def _check_names(path: Path) -> set[str]:
    """Job names as GitHub reports them, with the cluster matrix filled in."""
    names: set[str] = set()
    for key, job in _load(path)["jobs"].items():
        name = str(job.get("name", key))
        matrix = job.get("strategy", {}).get("matrix", {})
        values = [v for values in matrix.values() for v in values]
        names |= {name}
        names |= {re.sub(r"\$\{\{ matrix\.\w+ \}\}", str(v), name) for v in values}
    return names


def test_no_nightly_job_shares_a_name_with_a_pull_request_job() -> None:
    """A dispatched nightly run must not report under the name of a PR check."""
    nightly = _check_names(WORKFLOWS / NIGHTLY)
    assert {"Nightly client bundle", "Nightly install on kind"} <= nightly
    assert "Nightly Argo CD e2e (kind)" in nightly
    for path in sorted(WORKFLOWS.glob("*.yml")):
        triggers = _load(path)[True]
        if "pull_request" in triggers:
            assert not nightly & _check_names(path), path.name


def test_nightly_workflow_cannot_satisfy_a_pull_request_check() -> None:
    workflow = _load(WORKFLOWS / NIGHTLY)
    assert set(workflow[True]) == {"schedule", "workflow_dispatch"}
    assert workflow[True]["schedule"] == [{"cron": "50 0 * * *"}]
    assert workflow["permissions"] == {}
    assert workflow["concurrency"]["cancel-in-progress"] is False
    names = {job.get("name") for job in workflow["jobs"].values()}
    assert not names & set(REQUIRED_CONTEXTS)
    jobs = workflow["jobs"]
    assert list(jobs) == ["dispatch-guard", "nightly_gate", *NIGHTLY_TWINS]
    for key in ("cluster", "bundle", "local"):
        assert jobs[key]["needs"] == ["dispatch-guard", "nightly_gate"]
        assert "needs.nightly_gate.outputs.run == 'true'" in jobs[key]["if"]
    assert jobs["install"]["needs"] == ["dispatch-guard", "bundle"]


def test_nightly_gate_is_read_only_and_guarded() -> None:
    job = _load(WORKFLOWS / NIGHTLY)["jobs"]["nightly_gate"]
    assert job["needs"] == "dispatch-guard"
    assert job["permissions"] == {"actions": "read"}
    assert job["if"].startswith(
        "(github.event_name == 'schedule' || github.event_name == 'workflow_dispatch')"
    )
    assert job["timeout-minutes"] == 5
    assert job["outputs"] == {"run": "${{ steps.gate.outputs.run }}"}
    (step,) = job["steps"]
    assert "${{" not in step["run"]
    assert (
        f"actions/workflows/{NIGHTLY}/runs?event=schedule&status=success" in step["run"]
    )


@pytest.mark.parametrize(
    ("event", "gh", "expected"),
    [
        ("schedule", "echo aaaa", "false"),
        ("schedule", "echo bbbb", "true"),
        ("schedule", "echo", "true"),
        # A failed API call must not silence the nightly run.
        ("schedule", "echo aaaa; exit 1", "true"),
        ("workflow_dispatch", "echo aaaa", "true"),
    ],
)
def test_nightly_gate_runs_only_when_main_changed(
    tmp_path: Path, event: str, gh: str, expected: str
) -> None:
    fake = tmp_path / "gh"
    fake.write_text(f"#!/bin/sh\n{gh}\n", encoding="utf-8")
    fake.chmod(0o755)
    output = tmp_path / "output"
    step = _load(WORKFLOWS / NIGHTLY)["jobs"]["nightly_gate"]["steps"][0]
    subprocess.run(
        ["bash", "-c", step["run"]],
        env={
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "REPO": "owner/repo",
            "EVENT_NAME": event,
            "GITHUB_SHA": "aaaa",
            "GITHUB_OUTPUT": str(output),
        },
        check=True,
        capture_output=True,
    )
    assert output.read_text(encoding="utf-8") == f"run={expected}\n"


def test_a_green_run_closes_the_failure_issue() -> None:
    alert = _load(WORKFLOWS / "nightly-failure-alert.yml")
    watched = alert[True]["workflow_run"]["workflows"]
    assert _load(WORKFLOWS / NIGHTLY)["name"] in watched
    jobs = alert["jobs"]
    job = jobs["resolve"]
    assert job["permissions"] == {"issues": "write"}
    assert job["timeout-minutes"] == 5
    run = "github.event.workflow_run"
    condition = " ".join(job["if"].split())
    head = f"{run}.conclusion == 'success' && {run}.event == 'schedule' && "
    assert condition.startswith(head)
    listed = re.fullmatch(
        r"contains\(fromJSON\('(\[.*\])'\), github\.event\.workflow_run\.path\)",
        condition.removeprefix(head),
    )
    assert listed
    daily = {Path(path).name for path in json.loads(listed.group(1))}
    assert daily == {
        "k8s-edge-spike.yml",
        "canary-e2e.yml",
        "r2-backup-inventory.yml",
        NIGHTLY,
    }
    # A green release run starts no job: they end hundreds of times a day.
    for name in daily:
        workflow = _load(WORKFLOWS / name)
        assert workflow["name"] in watched, name
        assert "schedule" in workflow[True], name
    script = job["steps"][0]["run"]
    assert "${{" not in script
    assert 'title="Nightly failed: ${WORKFLOW_NAME}"' in script
    assert '--author "app/github-actions"' in script
    assert 'select(.title == \\"${title}\\")' in script
    assert '[[ "${existing}" =~ ^[0-9]+$ ]]' in script
    assert 'gh issue close "${existing}" --comment' in script
    assert "${RUN_URL}" in script


def test_dev_image_restore_failure_is_soft() -> None:
    steps = {s.get("name"): s for s in _load(ACTION)["runs"]["steps"]}
    load = steps["Load cached dev image"]["run"]
    assert "docker image inspect" in load
    assert "docker image rm -f" in load
    assert "::warning::" in load
    assert "exit 1" not in load


def test_deploy_workflows_do_not_use_the_pr_workflows_or_image_cache() -> None:
    for path in sorted(WORKFLOWS.glob("contabo-*.yml")):
        text = path.read_text(encoding="utf-8")
        for needle in ("pr-checks", "pr-heavy", "dev-image"):
            assert needle not in text, (path.name, needle)
