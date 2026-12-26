#!/usr/bin/env python3
"""Write the rules of the add-on observability as a file for vmalert-tool (S9.2).

``vmalert-tool unittest`` reads plain rule files, while the chart renders
PrometheusRule objects. ``rules`` renders one environment with ``enabled: true`` and
writes the groups of every PrometheusRule, so the tests run on what is deployed.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path

import platform_tree as pt


def rule_groups(rendered: str) -> list[object]:
    """Return the rule groups of every PrometheusRule of one render."""
    return [
        group
        for doc in pt._objects(pt._yaml().safe_load_all(rendered))
        if doc.get("kind") == "PrometheusRule"
        for group in pt._dig(doc, "spec", "groups") or []
    ]


def main(argv: Sequence[str] | None = None, deps: pt.Deps | None = None) -> int:
    """Run the CLI; the command runner is injectable for tests."""
    parser = argparse.ArgumentParser(prog="platform_observability")
    parser.add_argument("command", choices=("rules",))
    parser.add_argument("--helm", required=True)
    parser.add_argument("--env", choices=pt.ENVIRONMENTS, default="test")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--values", type=Path, help="more values, for the tests")
    parser.add_argument("--tests", type=Path, help="copied next to --out")
    parser.add_argument("--root", type=Path, default=pt.DEFAULT_ROOT)
    args = parser.parse_args(argv)
    runner = (deps or pt.Deps()).runner
    try:
        rendered = pt.render_enabled_addon(
            args.root,
            pt.OBSERVABILITY_ADDON,
            args.env,
            args.helm,
            runner,
            [args.values] if args.values else (),
        )
    except pt.ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    groups = rule_groups(rendered)
    if not groups:
        print("error: the render has no PrometheusRule group", file=sys.stderr)
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    text = pt._yaml().safe_dump({"groups": groups}, sort_keys=False)
    args.out.write_text(text, encoding="utf-8")
    if args.tests:
        shutil.copyfile(args.tests, args.out.parent / args.tests.name)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
