#!/usr/bin/env python3
"""Detect which CI check groups a pull request touches.

Heavy PR jobs gate on these outputs at job level (never workflow-level
``paths``), so a skipped job still reports and satisfies required checks.
Only ``pull_request`` events with a resolvable diff may skip; everything else
enables every group. The module is stdlib-only so workflows need no install.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess  # nosec B404 - fixed git argv, no shell
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from fnmatch import fnmatchcase

# fnmatch semantics: ``*`` also matches ``/``, so ``a/**`` and ``*.py`` match
# at any depth; ``pulumi/*.yaml`` also covers nested stack files.
# Keep every group's inputs in this one table.
GROUPS: dict[str, tuple[str, ...]] = {
    "python": (
        "pulumi/**",
        "scripts/**",
        "policy/**",
        "tests/**",
        "specs/**",
        "docs/**",
        "platform/**",
        "charts/**",
        "README.md",
        "AGENTS.md",
        "*.py",
        "conftest.py",
        ".coveragerc",
        ".importlinter",
        "ruff.toml",
        "mypy.ini",
        "ty.toml",
        "requirements*.txt",
        "setup.cfg",
        "outputs/**",
        ".gitignore",
        ".env.dist",
        ".qlty/**",
    ),
    "platform": (
        "platform/**",
        "charts/**",
        "scripts/platform_*.py",
        "scripts/_render_diff.py",
        "scripts/_script_support.py",
        "tests/charts/**",
        "tests/fixtures/platform/**",
        "tests/k3d/**",
        "tests/**/test_platform*",
        "tests/fixtures/platform/**",
        "tests/conftest.py",
        "tests/unit/fixtures/**",
        ".coveragerc",
    ),
    # Inputs of ``make test-platform-cluster`` (scripts/platform_tree.py e2e on
    # the runner host with uv). Narrower than ``platform`` on the run-all side:
    # see CLUSTER_RUN_ALL_PATTERNS.
    "cluster": (
        "platform/**",
        "charts/**",
        "scripts/platform_*.py",
        "scripts/_script_support.py",
        "scripts/_cluster_secrets_*.py",
        "tests/charts/**",
        "tests/fixtures/platform/**",
    ),
    "bats": (
        "tests/bats/**",
        "*.bats",
        "scripts/**",
    ),
    "docker": (
        "Dockerfile*",
        "**/Dockerfile*",
        "docker-compose*.yml",
        ".hadolint*",
    ),
    # Mirrors YAML_LINT_PATHS in the Makefile (.github is a run-all path).
    "yaml": (
        "pulumi/*.yml",
        "pulumi/*.yaml",
        "policy/*.yml",
        "policy/*.yaml",
        ".yamllint*",
        ".hadolint*",
    ),
    "service_publish": ("tests/fixtures/service-publish/**",),
    # Inputs of tests/unit/test_well_architected_evidence_data.py.
    "evidence": (
        "specs/**",
        "outputs/**",
        "scripts/_*.py",
        "tests/unit/test_well_architected_evidence_data.py",
        "tests/conftest.py",
    ),
}

# Any of these changing means every group runs.
RUN_ALL_PATTERNS: tuple[str, ...] = (
    ".github/**",
    "Makefile",
    "docker-compose*.yml",
    "Dockerfile*",
    "pyproject.toml",
    "uv.lock",
    "scripts/ci_changes.py",
    ".dockerignore",
    ".env.empty",
)

# The disposable-cluster e2e runs on the runner host, not in the dev image. A
# change to an unrelated workflow, the dev image inputs or the Docker Compose
# files cannot change its result, so besides its own inputs only its own job
# definition, the Make target, the uv environment and the Dockerfile that pins
# uv enable it.
CLUSTER_RUN_ALL_PATTERNS: tuple[str, ...] = (
    ".github/workflows/pr-heavy.yml",
    "Makefile",
    "Dockerfile*",
    "pyproject.toml",
    "uv.lock",
    "scripts/ci_changes.py",
)

_SHA = re.compile(r"[0-9a-f]{40}")

Runner = Callable[..., "subprocess.CompletedProcess[bytes]"]


def _matches(path: str, patterns: Iterable[str]) -> bool:
    return any(fnmatchcase(path, pattern) for pattern in patterns)


def all_groups(value: bool) -> dict[str, bool]:
    """Return every group set to ``value``."""
    return {name: value for name in GROUPS}


def classify(paths: Iterable[str]) -> dict[str, bool]:
    """Map changed paths to boolean groups."""
    changed = list(paths)
    if any(_matches(path, RUN_ALL_PATTERNS) for path in changed):
        return {
            name: name != "cluster"
            or any(_matches(path, CLUSTER_RUN_ALL_PATTERNS) for path in changed)
            or any(_matches(path, GROUPS["cluster"]) for path in changed)
            for name in GROUPS
        }
    return {
        name: any(_matches(path, patterns) for path in changed)
        for name, patterns in GROUPS.items()
    }


def changed_paths(
    base: str, head: str, run: Runner = subprocess.run
) -> list[str] | None:
    """Return paths changed between merge-base(base, head) and head, or None."""
    try:
        result = run(  # nosec B603 B607 - SHAs validated, fixed argv
            ["git", "diff", "--name-only", "--no-renames", "-z", f"{base}...{head}"],
            check=True,
            capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return [item.decode() for item in result.stdout.split(b"\0") if item]


def resolve_groups(
    event: str,
    base: str,
    head: str,
    run: Runner = subprocess.run,
) -> dict[str, bool]:
    """Compute groups; any non-PR event or unresolvable diff enables all."""
    if event != "pull_request":
        return all_groups(True)
    if not (_SHA.fullmatch(base) and _SHA.fullmatch(head)):
        return all_groups(True)
    paths = changed_paths(base, head, run)
    if not paths:
        return all_groups(True)
    return classify(paths)


def render(groups: Mapping[str, bool]) -> list[str]:
    """Render ``name=true|false`` lines."""
    return [f"{name}={str(value).lower()}" for name, value in groups.items()]


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    run: Runner = subprocess.run,
) -> int:
    """CLI entrypoint."""
    environ = os.environ if env is None else env
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--event", default=environ.get("GITHUB_EVENT_NAME", ""))
    parser.add_argument("--base", default=environ.get("BASE_SHA", ""))
    parser.add_argument("--head", default=environ.get("HEAD_SHA", ""))
    args = parser.parse_args(argv)

    lines = render(resolve_groups(args.event, args.base, args.head, run))
    print(f"ci-changes event={args.event or 'unknown'}: " + " ".join(lines))
    output = environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
