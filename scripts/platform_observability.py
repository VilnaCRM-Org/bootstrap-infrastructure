#!/usr/bin/env python3
"""Offline checks of the alert rules and dashboards (S9.2, S36.18).

``rules`` writes the rules of an add-on, observability by default, for vmalert-tool:
``vmalert-tool unittest`` reads plain rule files, while the chart renders
PrometheusRule objects. The tests so run on what is deployed.

``lint`` renders every environment and fails when an alert or a dashboard asks for a
metric that nothing collects: vmagent drops every series outside the keep lists of the
ServiceMonitors, and a query on a dropped series is silent for ever. It also fails when
a service that Argo CD deploys has no dashboard (S36.19).
"""

from __future__ import annotations

import argparse
import itertools
import re
import shutil
import sys
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import platform_services as ps
import platform_tree as pt

# Services are scraped by the ServiceMonitor of their own chart, which no render here
# shows. Only names of `docs/metrics.md` of the service may stand here.
SERVICE_METRICS = frozenset({"user_service_rate_limit_store_failures_total"})

# The monitoring itself is scraped without a keep list. Only names that its own binaries
# export may stand here (docs/observability.md, "A new metric").
OWN_METRICS = frozenset(
    {
        "ALERTS",
        "alertmanager_notifications_failed_total",
        "process_resident_memory_anon_bytes",
        "up",
        "vm_available_memory_bytes",
        "vm_data_size_bytes",
        "vm_free_disk_space_bytes",
        "vm_persistentqueue_bytes_dropped_total",
        "vm_total_disk_space_bytes",
        "vmagent_remotewrite_packets_dropped_total",
        "vmalert_alerts_send_errors_total",
        "vmalert_execution_errors_total",
        "vmalert_remotewrite_dropped_rows_total",
    }
)
# One file per service; `deploy` names the environments where Argo CD deploys it.
TENANTS = "platform/tenancy/tenants"
_ALLOWLIST = "--metric-allowlist="
_STRING = re.compile(r'"(?:\\.|[^"\\])*"')
# What may hold a word that is no metric: labels, windows, the lists of by() and on().
_NO_METRIC = re.compile(
    r"\{[^}]*\}|\[[^\]]*\]"
    r"|\b(?:by|without|on|ignoring|group_left|group_right)\s*\([^)]*\)"
)
_BARE = re.compile(r"(?<![\w:.])([a-zA-Z_:][\w:]*)(?![\w:]*\s*[({])")
_KEYWORDS = frozenset(
    {"and", "or", "unless", "bool", "offset", "group_left", "group_right"}
)
_SELECTOR = re.compile(r"([a-zA-Z_:][\w:]*)\s*\{")


def objects(rendered: str) -> list[dict[Any, Any]]:
    """Return every object of one render."""
    return list(pt._objects(pt._yaml().safe_load_all(rendered)))


def rule_groups(rendered: str) -> list[Any]:
    """Return the rule groups of every PrometheusRule of one render."""
    return [
        group
        for doc in objects(rendered)
        if doc.get("kind") == "PrometheusRule"
        for group in pt._dig(doc, "spec", "groups") or []
    ]


def metric_names(expression: str) -> set[str]:
    """Return the metrics of a query; the add-on writes each with a selector."""
    return set(_SELECTOR.findall(_STRING.sub('""', expression)))


def bare_metrics(expression: str) -> set[str]:
    """Return the metrics without a selector, which ``metric_names`` cannot see."""
    text = _STRING.sub('""', expression)
    text = _NO_METRIC.sub(lambda match: "{}" if match[0][0] == "{" else "", text)
    return set(_BARE.findall(text)) - _KEYWORDS


def _kept(docs: Sequence[Mapping[Any, Any]]) -> Iterator[str]:
    """Yield the patterns of the series that vmagent keeps."""
    for doc in docs:
        endpoints = pt._dig(doc, "spec", "endpoints") or []
        for item in _entries(endpoints, "metricRelabelings"):
            if item.get("action") == "keep":
                yield item["regex"]
        containers = pt._dig(doc, "spec", "template", "spec", "containers") or []
        for arg in map(str, _entries(containers, "args")):
            if arg.startswith(_ALLOWLIST):
                yield arg.removeprefix(_ALLOWLIST).replace(",", "|")


def _entries(items: Sequence[Mapping[str, Any]], key: str) -> list[Any]:
    """Return the entries of the list ``key`` of all items; the list may be absent."""
    return [entry for item in items for entry in item.get(key) or []]


def _boards(docs: Sequence[Mapping[Any, Any]]) -> Iterator[Mapping[Any, Any]]:
    """Yield every dashboard that a ConfigMap holds as text."""
    maps = (doc.get("data") or {} for doc in docs if doc.get("kind") == "ConfigMap")
    for text in itertools.chain.from_iterable(data.values() for data in maps):
        found = pt._objects(pt._yaml().safe_load_all(text))
        yield from (board for board in found if board.get("kind") == "Dashboard")


def _dashboard_queries(docs: Sequence[Mapping[Any, Any]]) -> Iterator[tuple[str, str]]:
    """Yield the place and the text of every query of the dashboards."""
    for board in _boards(docs):
        name = pt._dig(board, "metadata", "name")
        for panel in pt._dig(board, "spec", "panels").values():
            title = pt._dig(panel, "spec", "display", "name")
            for query in pt._dig(panel, "spec", "queries"):
                spec = pt._dig(query, "spec", "plugin", "spec")
                yield f"dashboard {name}, {title}", spec["query"]


def _queries(rendered: str) -> Iterator[tuple[str, str]]:
    """Yield the place and the text of every query of the rules and dashboards."""
    for group in rule_groups(rendered):
        for rule in group["rules"]:
            yield f"rule {rule.get('record') or rule['alert']}", rule["expr"]
    yield from _dashboard_queries(objects(rendered))


def _recorded(renders: Iterable[str]) -> set[str]:
    """Return the names of the series that the rules write."""
    rules = [rule for text in renders for rule in _entries(rule_groups(text), "rules")]
    return {rule["record"] for rule in rules if "record" in rule}


def lint(renders: Mapping[str, str]) -> list[str]:
    """Return why a rule or a dashboard can never show anything.

    ``renders`` holds one render per environment. The keep lists of all of them count,
    because the local cluster has the rules of the edge without its ServiceMonitor.
    """
    recorded = _recorded(renders.values())
    patterns = [item for text in renders.values() for item in _kept(objects(text))]
    kept = re.compile("|".join(f"(?:{item})" for item in patterns) or "(?!)")
    problems: dict[str, None] = {}
    for env, text in renders.items():
        for where, expression in _queries(text):
            for name in sorted(bare_metrics(expression)):
                problems[f"{env}: {where}: {name} needs a selector in braces"] = None
            names = metric_names(expression)
            wanted = sorted(names - OWN_METRICS - SERVICE_METRICS - recorded)
            for name in itertools.filterfalse(kept.fullmatch, wanted):
                problems[f"{env}: {where}: nothing collects {name}"] = None
    return list(problems)


def _tenants(root: Path) -> Iterator[Mapping[str, Any]]:
    for file in sorted((root / TENANTS).glob("*.yaml")):
        yield pt._yaml().safe_load(file.read_text(encoding="utf-8"))["tenant"]


def _board(tenant: Mapping[str, Any]) -> str:
    """The dashboard of a service. That of the gateway has the name of its Rollout."""
    name = tenant["name"]
    return f"service-{'iam-gateway' if name == ps.GATEWAY_NAME else name}"


def undrawn(root: Path, renders: Mapping[str, str]) -> list[str]:
    """Return the deployed services without a dashboard."""
    boards = {
        env: {pt._dig(board, "metadata", "name") for board in _boards(objects(text))}
        for env, text in renders.items()
    }
    return [
        f"{env}: the service {tenant['name']} has no dashboard: "
        "add it to `services`, or its namespace to `workloads`"
        for tenant in _tenants(root)
        for env, on in (tenant.get("deploy") or {}).items()
        if on and _board(tenant) not in boards[env]
    ]


def _render(args: argparse.Namespace, addon: str, env: str, runner: pt.Runner) -> str:
    return pt.render_enabled_addon(
        args.root, addon, env, args.helm, runner, args.values
    )


def _cmd_rules(args: argparse.Namespace, runner: pt.Runner) -> int:
    groups = rule_groups(_render(args, args.addon, args.env, runner))
    if not groups:
        print("error: the render has no PrometheusRule group", file=sys.stderr)
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    text = pt._yaml().safe_dump({"groups": groups}, sort_keys=False)
    args.out.write_text(text, encoding="utf-8")
    for tests in args.tests or []:
        shutil.copyfile(tests, args.out.parent / tests.name)
    return 0


def _cmd_lint(args: argparse.Namespace, runner: pt.Runner) -> int:
    addon = pt.OBSERVABILITY_ADDON
    renders = {env: _render(args, addon, env, runner) for env in pt.ENVIRONMENTS}
    problems = [*lint(renders), *undrawn(args.root, renders)]
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    if not problems:
        print("observability: every metric of the rules and dashboards is collected")
    return 1 if problems else 0


def main(argv: Sequence[str] | None = None, deps: pt.Deps | None = None) -> int:
    """Run the CLI; the command runner is injectable for tests."""
    parser = argparse.ArgumentParser(prog="platform_observability")
    commands = parser.add_subparsers(dest="command", required=True)
    rules = commands.add_parser("rules")
    rules.add_argument("--addon", default=pt.OBSERVABILITY_ADDON)
    rules.add_argument("--env", choices=pt.ENVIRONMENTS, default="test")
    rules.add_argument("--out", type=Path, required=True)
    rules.add_argument("--tests", type=Path, nargs="*", help="copied next to --out")
    rules.set_defaults(run=_cmd_rules)
    commands.add_parser("lint").set_defaults(run=_cmd_lint)
    for command in commands.choices.values():
        command.add_argument("--helm", required=True)
        command.add_argument(
            "--values", type=Path, action="append", default=[], help="for the tests"
        )
        command.add_argument("--root", type=Path, default=pt.DEFAULT_ROOT)
    args = parser.parse_args(argv)
    try:
        return int(args.run(args, (deps or pt.Deps()).runner))
    except pt.ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
