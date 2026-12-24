"""The one pin rule fails on bad examples (S36.31)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import workflow_pins  # noqa: E402

SHA = "a" * 40


@pytest.mark.parametrize(
    ("uses", "pinned"),
    [
        (f"actions/checkout@{SHA}", True),
        (f"Org/repo/.github/workflows/ci.yml@{SHA}", True),
        ("./.github/workflows/dispatch-guard.yml", True),
        (f"docker://alpine@sha256:{'a' * 64}", True),
        ("Org/repo/.github/workflows/ci.yml@main", False),
        ("actions/checkout@v6", False),
        (f"actions/checkout@{SHA[:7]}", False),
        ("actions/checkout", False),
        ("docker://alpine:3", False),
        (f"actions/checkout@{SHA}-main", False),
    ],
)
def test_the_rule(uses: str, pinned: bool) -> None:
    assert workflow_pins.is_pinned(uses) is pinned


def test_a_branch_fails_in_a_job_a_step_and_a_local_action(tmp_path: Path) -> None:
    workflows, action = tmp_path / ".github/workflows", tmp_path / ".github/actions/a"
    workflows.mkdir(parents=True)
    action.mkdir(parents=True)
    (workflows / "a.yml").write_text(
        f"jobs:\n  a:\n    uses: o/r/x.yml@main\n  b:\n    uses: o/r/x.yml@{SHA}\n"
    )
    (workflows / "b.yaml").write_text(
        "jobs:\n  a:\n    steps:\n      - uses: o/r@v1\n        name: x\n"
    )
    (action / "action.yml").write_text("runs:\n  steps:\n    - uses: o/r@main\n")
    assert workflow_pins.unpinned(tmp_path) == [
        ".github/actions/a/action.yml: o/r@main",
        ".github/workflows/a.yml: o/r/x.yml@main",
        ".github/workflows/b.yaml: o/r@v1",
    ]
