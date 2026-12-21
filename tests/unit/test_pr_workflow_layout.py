"""Contracts for the consolidated PR workflows and the cached dev image (#257)."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"
ACTION = ROOT / ".github/actions/dev-image/action.yml"
CACHE_SHA = "55cc8345863c7cc4c66a329aec7e433d2d1c52a9"
FULL_SHA = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")

REQUIRED_CONTEXTS = (
    "Structural",
    "Integration",
    "Mutation",
    "Run Bats Tests",
    "Unit",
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
    "Well-Architected Data Validation (Advisory)",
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
            # Bats rebuilds the test target; Local Battery's make ci-pr runs
            # make build and the library chart builds the charts image: both
            # need the BuildKit cache that only a real make start build warms.
            if key in ("bats_tests", "local_battery", "lint-and-test"):
                assert restore.get("uses") != "./.github/actions/dev-image"
                continue
            assert restore == {
                "name": "Restore cached dev image",
                "uses": "./.github/actions/dev-image",
                "with": {"mode": "restore"},
            }, (name, key)
            assert checkout < index - 1, (name, key)
    assert seen >= 20


def test_draft_stubs_stay_first_and_checkout_second() -> None:
    jobs = _load(WORKFLOWS / "pr-heavy.yml")["jobs"]
    for key in ("mutation", "integration", "local_battery"):
        steps = jobs[key]["steps"]
        assert steps[0]["if"] == "${{ github.event.pull_request.draft }}", key
        assert steps[1]["uses"].startswith("actions/checkout@"), key


def test_dev_image_job_primes_the_cache_and_nothing_needs_it() -> None:
    jobs = _load(WORKFLOWS / "pr-checks.yml")["jobs"]
    job = jobs["dev_image"]
    assert job["name"] == "Prime dev image cache"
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
        "'uv.lock', 'docker-compose.yml')",
        "ARG BASE_IMAGE=",
        "date -u +%G-W%V",
        "COMPOSE_TARGET:-dev",
        "dev-image-v1-${RUNNER_OS}-${RUNNER_ARCH}-${target}-${digest}-${week}-"
        "${FILES_HASH}",
    ):
        assert needle in text, needle


def test_dev_image_save_is_guarded_against_forks_and_other_events() -> None:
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
    assert '"${EVENT_NAME}" = "pull_request"' in script
    assert '"${HEAD_REPO}" = "${REPO}"' in script
    assert script.index("make build") > script.index('"${trusted}" != "true"')
    # Restore mode never reaches a save step.
    assert "inputs.mode == 'restore'" not in save["if"]
    assert steps["Restore dev image cache"]["if"] == "${{ inputs.mode == 'restore' }}"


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
