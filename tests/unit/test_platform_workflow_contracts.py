"""Workflow, Renovate and Makefile contracts for platform pins (C-50, C-51, B-52)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/platform-versions.yml"
RENOVATE = ROOT / ".github/renovate.json"
MAKEFILE = ROOT / "Makefile"
FULL_SHA = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")
EXPRESSION = re.compile(r"\$\{\{.*?\}\}", re.DOTALL)


def load_workflow() -> dict[Any, Any]:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def steps(job: dict[str, Any]) -> list[dict[str, Any]]:
    return job["steps"]


def test_c50_triggers_are_pull_request_and_push_main_only() -> None:
    triggers = load_workflow()[True]
    assert set(triggers) == {"pull_request", "push"}
    assert triggers["push"] == {"branches": ["main"]}
    assert triggers["pull_request"] is None
    assert "pull_request_target" not in WORKFLOW.read_text(encoding="utf-8")


def test_c50_top_level_permissions_are_read_only() -> None:
    workflow = load_workflow()
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["defaults"] == {"run": {"shell": "bash"}}
    concurrency = workflow["concurrency"]
    assert concurrency["cancel-in-progress"] is True
    assert "github.workflow" in concurrency["group"]


def test_c50_validate_job_is_unprivileged_and_bounded() -> None:
    job = load_workflow()["jobs"]["validate"]
    assert "permissions" not in job
    assert job["timeout-minutes"] == 20
    first = steps(job)[0]
    assert first["uses"].startswith("actions/checkout@")
    assert first["with"] == {"persist-credentials": False}
    base = next(step for step in steps(job) if "base.sha" in json.dumps(step))
    assert base["if"] == "github.event_name == 'pull_request'"
    assert base["with"]["path"] == ".artifacts/platform-base"
    assert base["with"]["persist-credentials"] is False
    runs = [step.get("run") for step in steps(job)]
    assert "make start" in runs and "make test-platform-versions" in runs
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
    assert job["needs"] == "validate"
    assert job["timeout-minutes"] == 5
    condition = " ".join(job["if"].split())
    for needle in (
        "github.event_name == 'pull_request'",
        "github.event.pull_request.head.repo.full_name == github.repository",
        "needs.validate.outputs.diff_ready == 'true'",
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
    job = load_workflow()["jobs"]["validate"]
    assert job["outputs"] == {"diff_ready": "${{ steps.summary.outputs.diff_ready }}"}


def test_c50_every_action_is_pinned_to_a_full_commit_sha() -> None:
    uses = [
        step["uses"]
        for job in load_workflow()["jobs"].values()
        for step in job["steps"]
        if "uses" in step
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
    assert block.count("--base-root") == 1
    assert "$(COMPOSE) run --rm $(COMPOSE_SERVICE)" in block
