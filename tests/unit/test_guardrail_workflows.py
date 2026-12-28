"""Contracts of the workflows that run the guardrails of epic E36."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"


def load(name: str) -> dict[Any, Any]:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def script(job: dict[str, Any]) -> str:
    return "\n".join(step.get("run", "") for step in job["steps"])


def assert_comment_job(job: dict[str, Any], artifact: str) -> None:
    """The only job that may write runs nothing of the pull request."""
    assert job["permissions"] == {"pull-requests": "write"}
    assert "head.repo.full_name == github.repository" in job["if"]
    uses = [step["uses"] for step in job["steps"] if "uses" in step]
    assert len(uses) == 1 and uses[0].startswith("actions/download-artifact@")
    assert job["steps"][0]["with"]["name"] == artifact
    text = script(job)
    assert "[0:60000]" in text and "startswith($marker)" in text
    assert "python" not in text and "${{" not in text


def test_the_guardrails_run_in_the_platform_job_after_the_renders() -> None:
    steps = load("pr-checks.yml")["jobs"]["platform"]["steps"]
    runs = [step.get("run", "") for step in steps]
    gate = runs.index("make test-platform-guardrails")
    assert runs.index("make test-platform-versions") < gate
    label = steps[gate - 1]
    assert label["id"] == "approval" and "approved-config-change" in label["run"]
    # Only the step that reads the labels gets the token, and no code runs there.
    holders = [step for step in steps if "GH_TOKEN" in step.get("env", {})]
    assert holders == [label] and "make" not in label["run"]


def test_the_cost_job_has_no_write_right_and_no_docker() -> None:
    jobs = load("pr-checks.yml")["jobs"]
    job = jobs["cost"]
    assert "permissions" not in job and job["timeout-minutes"] == 5
    assert "make" not in script(job)
    assert "guardrail_registers.py check" in script(job)
    assert "guardrail_registers.py compare --base-root" in script(job)
    assert job["steps"][0]["with"] == {"fetch-depth": 2, "persist-credentials": False}
    assert jobs["cost_comment"]["needs"] == "cost"
    assert_comment_job(jobs["cost_comment"], "cost-delta")


def test_the_service_diff_is_reusable_and_read_only() -> None:
    workflow = load("service-diff.yml")
    assert workflow[True] == {"workflow_call": None}
    assert workflow["permissions"] == {}
    render = workflow["jobs"]["render"]
    assert render["permissions"] == {"contents": "read"}
    assert "secrets." not in (WORKFLOWS / "service-diff.yml").read_text()
    for step in render["steps"]:
        assert "${{" not in step.get("run", "")
        if "checkout" in step.get("uses", ""):
            assert step["with"]["persist-credentials"] is False
    assert_comment_job(workflow["jobs"]["comment"], "service-manifest-diff")


def test_the_service_diff_uses_the_pinned_helm() -> None:
    pins = yaml.safe_load((ROOT / "platform/versions.yaml").read_text())
    helm, env = pins["tools"]["helm"], load("service-diff.yml")["jobs"]["render"]["env"]
    assert env["HELM_VERSION"] == helm["version"]
    assert env["HELM_SHA256"] == helm["sha256"]["linux-amd64"]


def test_the_registers_run_on_a_schedule_and_alert() -> None:
    workflow = load("platform-registers.yml")
    weekly, monthly = (item["cron"] for item in workflow[True]["schedule"])
    assert (weekly.split()[4], monthly.split()[2]) == ("1", "1")
    jobs = workflow["jobs"]
    # Each job skips the schedule of the other one.
    assert f"github.event.schedule != '{monthly}'" in jobs["expiry"]["if"]
    assert f"github.event.schedule != '{weekly}'" in jobs["evidence"]["if"]
    assert "guardrail_registers.py expiry" in script(jobs["expiry"])
    assert jobs["evidence"]["permissions"] == {"actions": "read", "contents": "read"}
    alert = load("nightly-failure-alert.yml")
    assert workflow["name"] in alert[True]["workflow_run"]["workflows"]


def test_a_pull_request_gets_only_the_check_of_old_names_and_ids() -> None:
    workflow = load("platform-registers.yml")
    assert workflow[True]["pull_request"] is None
    assert workflow["permissions"] == {"contents": "read"}
    jobs = workflow["jobs"]
    for name in ("expiry", "evidence"):
        assert "github.event_name != 'pull_request'" in jobs[name]["if"]
    job = jobs["old-names"]
    # No condition may leave a pull request out, and the open file has a limit there.
    assert "pull_request" not in job["if"] and "permissions" not in job
    assert "close_out.py references --limits" in script(job)
    # With one commit there would be no older register to compare with.
    assert job["steps"][0]["with"]["fetch-depth"] == 2
    assert "superseded_ids.py check --base" in script(job)
    assert "secrets." not in (WORKFLOWS / "platform-registers.yml").read_text()
    # A failed pull request opens no issue.
    alert = load("nightly-failure-alert.yml")["jobs"]["alert"]
    assert "github.event.workflow_run.event == 'schedule'" in alert["if"]


def test_the_template_has_the_add_on_checklist() -> None:
    text = (ROOT / ".github/pull_request_template.md").read_text(encoding="utf-8")
    checklist = text.split("## New add-on or cluster component")[1]
    for name in ("owners.json", "reasons.yaml", "secret-rotation.json"):
        assert name in checklist
