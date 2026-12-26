#!/usr/bin/env python3
"""Compare how the add-ons run with the register of exemptions (S4.8, FR-37, NFR-11).

Every container of a rendered add-on must run as non-root, with a read-only root
filesystem and with CPU and memory requests: the rules of the policy
``vilna-tenancy-pods``. A container that cannot needs an entry with a reason in
platform/addon-exemptions.yaml.

Pods that an operator creates later are not in a render, so they are not seen here.
"""

from __future__ import annotations

import argparse
import subprocess  # nosec B404
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

REGISTER = "platform/addon-exemptions.yaml"
ADDONS = "platform/addons"
ENVIRONMENTS = ("local", "test", "prod")
KEYS = {"addon", "container", "rules", "reason"}
RULES = ("non-root", "read-only-root", "requests")
TIMEOUT = 120

Runner = Callable[..., Any]
Key = tuple[str, str, str]


class ExemptionError(Exception):
    """An add-on cannot be rendered, or the register has another shape."""


@dataclass(frozen=True)
class Gap:
    """One rule that one container of one workload does not follow."""

    addon: str
    container: str
    rule: str
    where: str


def _map(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _pod_specs(node: Any) -> Iterator[Mapping[str, Any]]:
    """Yield every pod spec: a map with a list of containers, wherever it stands."""
    if isinstance(node, list):
        for item in node:
            yield from _pod_specs(item)
    elif isinstance(node, Mapping):
        if isinstance(node.get("containers"), list):
            yield node
        for value in node.values():
            yield from _pod_specs(value)


def broken_rules(pod: Mapping[str, Any], container: Mapping[str, Any]) -> list[str]:
    """Return the rules that one container does not follow."""
    own = _map(container.get("securityContext"))
    shared = _map(pod.get("securityContext"))
    requests = _map(_map(container.get("resources")).get("requests"))
    # The field of the container wins over the one of the pod.
    root = own.get("runAsNonRoot", shared.get("runAsNonRoot")) is not True
    user = own.get("runAsUser", shared.get("runAsUser"))
    followed = {
        "non-root": not root and user != 0,
        "read-only-root": own.get("readOnlyRootFilesystem") is True,
        "requests": {"cpu", "memory"} <= set(requests),
    }
    return [rule for rule in RULES if not followed[rule]]


def gaps(addon: str, documents: Sequence[Any], env: str) -> list[Gap]:
    """Return every gap of one rendered add-on."""
    found = []
    for document in documents:
        item = _map(document)
        if item.get("kind") == "CustomResourceDefinition":
            continue
        name = _map(item.get("metadata")).get("name")
        for pod in _pod_specs(item.get("spec")):
            containers = [*(pod.get("initContainers") or []), *pod["containers"]]
            for container in map(_map, containers):
                found += [
                    Gap(
                        addon,
                        str(container.get("name")),
                        rule,
                        f"{item['kind']}/{name} ({env})",
                    )
                    for rule in broken_rules(pod, container)
                ]
    return found


def _entry(entry: Any, where: str) -> list[Key]:
    """Return the exempted rules of one entry."""
    node = _map(entry)
    rules = node.get("rules")
    if set(node) != KEYS or not isinstance(rules, list):
        raise ExemptionError(f"{where} must have the keys {sorted(KEYS)}")
    if not rules or not set(rules) <= set(RULES):
        raise ExemptionError(f"{where}.rules may only name {', '.join(RULES)}")
    if not isinstance(node["reason"], str) or len(node["reason"].strip()) < 10:
        raise ExemptionError(f"{where}.reason must say why")
    return [(str(node["addon"]), str(node["container"]), rule) for rule in rules]


def register(root: Path) -> dict[Key, str]:
    """Return the reason of each exempted rule."""
    text = (root / REGISTER).read_text(encoding="utf-8")
    data = _map(yaml.safe_load(text))
    entries = data.get("exemptions")
    if set(data) != {"exemptions"} or not isinstance(entries, list):
        raise ExemptionError(f"{REGISTER} must hold the list exemptions")
    found: dict[Key, str] = {}
    for number, entry in enumerate(entries):
        where = f"exemptions[{number}]"
        for key in _entry(entry, where):
            if key in found:
                raise ExemptionError(f"{where} repeats {' '.join(key)}")
            found[key] = str(_map(entry)["reason"])
    return found


def compare(found: Sequence[Gap], allowed: Mapping[Key, str]) -> list[str]:
    """Return the gaps without an entry and the entries without a gap."""
    lines = {
        f"{gap.addon} {gap.where}: container {gap.container} breaks {gap.rule};"
        f" change it or add a reason to {REGISTER}"
        for gap in found
        if (gap.addon, gap.container, gap.rule) not in allowed
    }
    used = {(gap.addon, gap.container, gap.rule) for gap in found}
    stale = {
        f"{REGISTER}: nothing needs {' '.join(key)} any more; remove it"
        for key in set(allowed) - used
    }
    return sorted(lines) + sorted(stale)


def render(root: Path, addon: str, env: str, helm: str, runner: Runner) -> list[Any]:
    """Render one add-on for one environment."""
    chart = root / ADDONS / addon
    argv = [helm, "template", addon, str(chart), "--namespace", addon]
    argv += ["-f", str(chart / f"values-{env}.yaml")]
    try:
        done = runner(
            argv, capture_output=True, text=True, check=False, timeout=TIMEOUT
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ExemptionError(f"cannot run {helm}: {error}") from error
    if done.returncode != 0:
        raise ExemptionError(f"{addon} for {env}: {done.stderr.strip()[-400:]}")
    return list(yaml.safe_load_all(done.stdout))


def check(root: Path, helm: str, runner: Runner = subprocess.run) -> list[str]:
    """Render every add-on and compare it with the register."""
    allowed = register(root)
    addons = sorted(path.parent.name for path in (root / ADDONS).glob("*/Chart.yaml"))
    if not addons:
        raise ExemptionError(f"{ADDONS} has no add-on")
    found = [
        gap
        for addon in addons
        for env in ENVIRONMENTS
        for gap in gaps(addon, render(root, addon, env, helm, runner), env)
    ]
    return compare(found, allowed)


def main(argv: Sequence[str] | None = None, runner: Runner = subprocess.run) -> int:
    """Exit 1 on a problem."""
    parser = argparse.ArgumentParser(description="Check the exemptions of the add-ons.")
    parser.add_argument("--root", type=Path, default=Path(__file__).parents[1])
    parser.add_argument("--helm", default="helm")
    args = parser.parse_args(argv)
    try:
        lines = check(args.root, args.helm, runner)
    except (ExemptionError, OSError, yaml.YAMLError) as error:
        lines = [f"error: {error}"]
    for line in lines:
        print(line, file=sys.stderr)
    print(f"{len(lines)} problems")
    return 1 if lines else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
