"""Tests of the rules for a rendered service chart (S8.3, FR-37)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import service_render_rules as rules  # noqa: E402

LABELS = {"app": "web"}


def workload(replicas: Any = 2, kind: str = "Rollout") -> dict[str, Any]:
    spec: dict[str, Any] = {"template": {"metadata": {"labels": LABELS}}}
    if replicas is not None:
        spec["replicas"] = replicas
    return {"kind": kind, "metadata": {"name": "web", "namespace": "n"}, "spec": spec}


def budget(namespace: str = "n", **spec: Any) -> dict[str, Any]:
    spec = {"maxUnavailable": 1, "selector": {"matchLabels": LABELS}, **spec}
    metadata = {"name": "web", "namespace": namespace}
    return {"kind": "PodDisruptionBudget", "metadata": metadata, "spec": spec}


def scaler(most: int, name: str = "web") -> dict[str, Any]:
    target = {"kind": "Rollout", "name": name}
    spec = {"scaleTargetRef": target, "maxReplicas": most}
    return {"kind": "HorizontalPodAutoscaler", "metadata": {}, "spec": spec}


@pytest.mark.parametrize("kind", sorted(rules.WORKLOADS))
def test_two_pods_need_a_budget(kind: str) -> None:
    assert rules.budget_problems([workload(kind=kind)]) == [
        f"{kind}/web can have 2 pods and no PodDisruptionBudget"
    ]
    assert rules.budget_problems([workload(kind=kind), budget()]) == []


def test_one_pod_needs_none_until_an_hpa_may_add_one() -> None:
    for replicas in (None, 0, 1):
        assert rules.budget_problems([workload(replicas)]) == []
    assert rules.budget_problems([workload(None), scaler(1)]) == []
    assert rules.budget_problems([workload(None), scaler(4, "other")]) == []
    assert len(rules.budget_problems([workload(None), scaler(4)])) == 1


@pytest.mark.parametrize(
    "other",
    [
        budget(namespace="other"),
        budget(selector={"matchLabels": {"app": "other"}}),
        budget(selector=None),
        budget(selector={"matchExpressions": [{"key": "app", "operator": "Odd"}]}),
        budget(
            selector={"matchExpressions": [{"key": "app", "operator": "DoesNotExist"}]}
        ),
        budget(
            selector={
                "matchExpressions": [
                    {"key": "app", "operator": "NotIn", "values": ["web"]}
                ]
            }
        ),
    ],
)
def test_a_budget_of_something_else_does_not_count(other: dict[str, Any]) -> None:
    assert "no PodDisruptionBudget" in rules.budget_problems([workload(), other])[0]


def test_a_budget_may_select_by_expressions() -> None:
    expressions = [
        {"key": "app", "operator": "In", "values": ["web"]},
        {"key": "app", "operator": "Exists"},
    ]
    own = budget(selector={"matchExpressions": expressions})
    assert rules.budget_problems([workload(), own]) == []


@pytest.mark.parametrize(
    "spec", [{"maxUnavailable": 0}, {"maxUnavailable": "0%"}, {"maxUnavailable": None}]
)
def test_a_budget_that_blocks_a_drain_is_refused(spec: dict[str, Any]) -> None:
    found = rules.budget_problems([workload(), budget(**spec)])
    assert "no node can be drained" in found[0]


def test_two_budgets_for_one_pod_are_refused() -> None:
    found = rules.budget_problems([workload(), budget(), budget()])
    assert found == ["Rollout/web has 2 PodDisruptionBudgets; keep one"]


def test_the_command_names_the_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    good, bad = tmp_path / "good.yaml", tmp_path / "bad.yaml"
    good.write_text(yaml.safe_dump_all([workload(), budget(), None]), encoding="utf-8")
    bad.write_text(yaml.safe_dump(workload()), encoding="utf-8")
    assert rules.main([str(good)]) == 0
    assert rules.main([str(good), str(bad)]) == 1
    assert f"{bad}: Rollout/web can have 2 pods" in capsys.readouterr().err


def test_a_file_that_cannot_be_read_is_a_problem(tmp_path: Path) -> None:
    broken = tmp_path / "broken.yaml"
    broken.write_text("a: [", encoding="utf-8")
    assert rules.main([str(broken)]) == 1
    assert rules.main([str(tmp_path / "missing.yaml")]) == 1
