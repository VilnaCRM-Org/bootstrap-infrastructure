#!/usr/bin/env python3
"""Rules for the rendered chart of a service that no admission policy can check (S8.3).

A workload that may have two or more pods needs a PodDisruptionBudget that selects
them and still lets a node be drained (FR-37). The API server judges one object at a
time, so it cannot know whether the budget exists. The library chart renders one; this
finds a service that adds a workload of its own without it.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml

WORKLOADS = frozenset({"Deployment", "StatefulSet", "Rollout"})
Objects = Sequence[Mapping[str, Any]]


def _dig(node: Any, *keys: str) -> Any:
    for key in keys:
        node = node.get(key) if isinstance(node, Mapping) else None
    return node


def _id(item: Mapping[str, Any]) -> tuple[Any, Any]:
    return item.get("kind"), _dig(item, "metadata", "name")


def _most_pods(workload: Mapping[str, Any], objects: Objects) -> int:
    """Return how many pods the workload can have; an HPA may give it more."""
    counts = [_dig(workload, "spec", "replicas")]
    for item in objects:
        target = _dig(item, "spec", "scaleTargetRef")
        if item.get("kind") == "HorizontalPodAutoscaler" and isinstance(target, dict):
            if (target.get("kind"), target.get("name")) == _id(workload):
                counts.append(_dig(item, "spec", "maxReplicas"))
    # Kubernetes starts one pod when nothing says how many.
    return max([1, *(count for count in counts if isinstance(count, int))])


def _expression_holds(expression: Mapping[str, Any], labels: Mapping[str, Any]) -> bool:
    key, values = expression.get("key"), expression.get("values") or []
    return {
        "In": labels.get(key) in values,
        "NotIn": labels.get(key) not in values,
        "Exists": key in labels,
        "DoesNotExist": key not in labels,
    }.get(str(expression.get("operator")), False)


def _selects(budget: Mapping[str, Any], workload: Mapping[str, Any]) -> bool:
    if _dig(budget, "metadata", "namespace") != _dig(workload, "metadata", "namespace"):
        return False
    selector = _dig(budget, "spec", "selector")
    if not isinstance(selector, Mapping):
        return False
    labels = _dig(workload, "spec", "template", "metadata", "labels") or {}
    wanted = selector.get("matchLabels") or {}
    return all(labels.get(key) == value for key, value in wanted.items()) and all(
        _expression_holds(item, labels)
        for item in selector.get("matchExpressions") or []
    )


def _allows_drain(budget: Mapping[str, Any]) -> bool:
    """Tell whether one pod may leave. Only maxUnavailable says so for any number."""
    return _dig(budget, "spec", "maxUnavailable") not in (None, 0, "0", "0%")


def _budget_problem(own: Objects) -> str:
    """Return what is wrong with the budgets of one workload, or ``""``."""
    if not own:
        return " can have 2 pods and no PodDisruptionBudget"
    if len(own) > 1:
        # The eviction of a pod with two budgets always fails.
        return f" has {len(own)} PodDisruptionBudgets; keep one"
    if not _allows_drain(own[0]):
        return (
            ": its PodDisruptionBudget needs maxUnavailable of 1 or more, or no node"
            " can be drained"
        )
    return ""


def budget_problems(objects: Objects) -> list[str]:
    """Return one line per workload with two or more pods and no usable budget."""
    budgets = [item for item in objects if item.get("kind") == "PodDisruptionBudget"]
    found = []
    for item in objects:
        if item.get("kind") in WORKLOADS and _most_pods(item, objects) > 1:
            problem = _budget_problem([i for i in budgets if _selects(i, item)])
            if problem:
                kind, name = _id(item)
                found.append(f"{kind}/{name}{problem}")
    return found


def problems_of_file(path: Path) -> list[str]:
    """Check one file with the output of ``helm template``."""
    try:
        documents = list(yaml.safe_load_all(path.read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
        return [f"cannot be read: {type(error).__name__}"]
    return budget_problems([item for item in documents if isinstance(item, Mapping)])


def main(argv: Sequence[str] | None = None) -> int:
    """Exit 1 when a file breaks a rule."""
    parser = argparse.ArgumentParser(
        description="Check the rendered chart of a service."
    )
    parser.add_argument("rendered", type=Path, nargs="+")
    lines = [
        f"{path}: {problem}"
        for path in parser.parse_args(argv).rendered
        for problem in problems_of_file(path)
    ]
    for line in lines:
        print(line, file=sys.stderr)
    print(f"{len(lines)} problems")
    return 1 if lines else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
