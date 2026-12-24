"""Contracts for the consolidated PR workflows and the cached dev image (#257)."""

from __future__ import annotations

import os
import re
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"
ACTION = ROOT / ".github/actions/dev-image/action.yml"
CACHE_SHA = "55cc8345863c7cc4c66a329aec7e433d2d1c52a9"
FULL_SHA = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")

# The contexts of the `main` ruleset, as docs/ci-architecture.md lists them. A name
# that no job reports would block every pull request.
REQUIRED_CONTEXTS = (
    "Structural",
    "Run Bats Tests",
    "Policy",
    "CodeQL (actions)",
    "CodeQL (python)",
    "Dependency Hygiene",
    "Architecture",
    "Ty",
    "Ruff",
    "Maintainability",
    "Coverage",
    "Actionlint",
    "Yamllint",
    "Dependency Review",
    "Hadolint",
    "Secrets Scan",
    "Bandit",
    "Dependency Audit",
    "Local Battery",
)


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
    assert seen >= 19


def test_draft_stubs_stay_first_and_checkout_second() -> None:
    jobs = _load(WORKFLOWS / "pr-heavy.yml")["jobs"]
    for key in ("local_battery",):
        steps = jobs[key]["steps"]
        assert steps[0]["if"] == "${{ github.event.pull_request.draft }}", key
        assert steps[1]["uses"].startswith("actions/checkout@"), key


def test_dev_image_job_primes_the_cache_and_nothing_needs_it() -> None:
    jobs = _load(WORKFLOWS / "pr-checks.yml")["jobs"]
    job = jobs["dev_image"]
    assert job["name"] == "Prime dev image cache"
    assert job["if"] == "${{ github.event_name == 'push' }}"
    assert job["timeout-minutes"] == 20
    assert job["permissions"] == {"contents": "read"}
    assert "needs" not in job
    assert job["steps"][0]["with"] == {"persist-credentials": False}
    assert job["steps"][-1]["with"] == {"mode": "prime"}
    for key, other in jobs.items():
        needs = other.get("needs", [])
        assert "dev_image" not in ([needs] if isinstance(needs, str) else needs), key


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


def _run_coverage_gate(script: str, **results: str) -> int:
    return subprocess.run(
        ["bash", "-c", script],
        env={"PATH": os.environ["PATH"], **results},
        capture_output=True,
        check=False,
    ).returncode


def test_coverage_fails_unless_every_measured_suite_passed() -> None:
    job = _load(WORKFLOWS / "pr-checks.yml")["jobs"]["coverage"]
    gate = job["steps"][0]
    assert gate["env"] == {
        "UNIT_RESULT": "${{ needs.unit.result }}",
        "POLICY_RESULT": "${{ needs.policy.result }}",
    }
    assert "if" not in gate and "continue-on-error" not in gate
    passed = dict.fromkeys(gate["env"], "success")
    assert _run_coverage_gate(gate["run"], **passed) == 0
    for name in passed:
        for result in ("failure", "cancelled", "skipped", ""):
            assert _run_coverage_gate(gate["run"], **{**passed, name: result}) != 0


def test_coverage_uses_only_data_uploaded_by_the_run() -> None:
    steps = _load(WORKFLOWS / "pr-checks.yml")["jobs"]["coverage"]["steps"]
    names = [step.get("name") for step in steps]
    clean = names.index("Remove coverage data from the checkout")
    assert steps[clean]["run"] == "rm -f .coverage .coverage.*"
    assert names[clean + 1 :] == ["Download coverage data", "Enforce combined coverage"]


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
