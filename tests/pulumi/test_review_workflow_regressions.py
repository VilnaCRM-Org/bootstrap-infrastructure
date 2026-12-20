"""Exercise reviewed workflow boundaries without GitHub or AWS credentials."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def workflow(name: str, *, service: bool = False) -> dict:
    """Load a workflow from the platform or governed service template."""
    base = ROOT / "pulumi/user-service-infrastructure" if service else ROOT
    return yaml.safe_load((base / ".github/workflows" / name).read_text())


def test_advisory_evidence_executes_without_privileged_loader() -> None:
    """No PR-controlled local collector runs after a cloud credential request."""
    jobs = workflow("well-architected-evidence.yml")["jobs"]
    assert set(jobs) == {"changes", "dispatch-guard", "evidence_data"}
    job = jobs["evidence_data"]
    assert job["permissions"] == {"contents": "read"}
    assert not any(step.get("id") == "ci_config" for step in job["steps"])
    assert not any(
        "configure-aws-credentials" in step.get("uses", "") for step in job["steps"]
    )
