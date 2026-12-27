#!/usr/bin/env python3
"""Keep the values, release and Secrets of a service out of a template sync (S7.13).

``rules`` checks that ``.templatesyncignore`` protects the files. ``pull-request`` fails
when a sync changed one of them. The paths come from git, so nothing of the pull request
is run. See docs/template-sync.md.
"""

from __future__ import annotations

import argparse
import subprocess  # nosec B404
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path, PurePosixPath

RULES_FILE = ".templatesyncignore"
RULES = (
    ":(glob)**/values-*.yaml",
    ":(glob)**/release.yaml",
    ":(glob)**/sealed/**",
)


def is_protected(path: str) -> bool:
    """Tell whether a path belongs to the service and not to the template."""
    parts = PurePosixPath(path)
    name = parts.name
    return (
        name == "release.yaml"
        or (name.startswith("values-") and name.endswith(".yaml"))
        or "sealed" in parts.parts[:-1]
    )


def missing_rules(text: str) -> list[str]:
    """Return the rules that the file lacks."""
    lines = {line.partition("#")[0].strip() for line in text.splitlines()}
    return [rule for rule in RULES if rule not in lines]


def changed_paths(root: Path, base: str, head: str) -> list[str]:
    """Return what the pull request changes; a rename counts with both names."""
    argv = ["git", "-C", str(root), "diff", "--name-only", "--no-renames", "-z"]
    argv += [f"{base}...{head}", "--"]
    done = subprocess.run(argv, check=True, capture_output=True, text=True)  # nosec B603
    return [path for path in done.stdout.split("\0") if path]


def broken(paths: Iterable[str]) -> list[str]:
    """Return the changed paths that a sync must not touch."""
    return sorted(path for path in paths if is_protected(path) or path == RULES_FILE)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("."))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("rules")
    change = commands.add_parser("pull-request")
    change.add_argument("--base", required=True)
    change.add_argument("--head", required=True)
    return parser


def _check_rules(root: Path) -> list[str]:
    # The action prefers the file below .github and then ignores this one.
    if (root / ".github" / RULES_FILE).exists():
        return [f".github/{RULES_FILE} would replace {RULES_FILE}"]
    file = root / RULES_FILE
    text = file.read_text(encoding="utf-8") if file.is_file() else ""
    return [f"{RULES_FILE} lacks {rule}" for rule in missing_rules(text)]


def main(argv: Sequence[str] | None = None) -> int:
    """Run one command; print every problem and return 1 when there is one."""
    args = _parser().parse_args(argv)
    problems = _check_rules(args.root)
    if args.command == "pull-request":
        try:
            paths = changed_paths(args.root, args.base, args.head)
        except subprocess.CalledProcessError as error:
            print(f"error: git diff failed: {error.stderr.strip()}", file=sys.stderr)
            return 1
        problems += [f"the sync must not change {path}" for path in broken(paths)]
    for problem in problems:
        print(f"error: {problem}")
    if not problems:
        print("ok: the sync leaves the files of the service alone")
    return 1 if problems else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
