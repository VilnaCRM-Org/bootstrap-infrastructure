"""Keep the required evidence authority separate from the workflows of this repo."""

from __future__ import annotations

import ast
from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_advisory_retirement_preserves_required_app_evidence_contract() -> None:
    """No workflow here can remove or emit the required context."""
    tree = ast.parse(
        (PROJECT_ROOT / "scripts/_github_repository_controls.py").read_text()
    )
    assignments = {
        target.id: node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    defaults = assignments["REQUIRED_STATUS_CHECKS"]
    assert isinstance(defaults, ast.Tuple)
    assert isinstance(defaults.elts[0], ast.Name)
    assert defaults.elts[0].id == "GOVERNANCE_PROMOTION_CONTEXT"
    contexts = [ast.literal_eval(value) for value in defaults.elts[1:]]
    assert len(contexts) == len(set(contexts)) == 24
    assert "Test Account Evidence" in contexts
    for path in (PROJECT_ROOT / ".github/workflows").glob("*.yml"):
        jobs = yaml.safe_load(path.read_text())["jobs"]
        assert "Test Account Evidence" not in {job.get("name") for job in jobs.values()}
