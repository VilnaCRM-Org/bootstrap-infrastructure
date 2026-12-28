#!/usr/bin/env python3
"""Check that every service that is on in prod has the branch ``deploy/prod``.

Argo CD of prod reads this branch of every tenant with ``deploy.prod: true``. When it is
missing in one repository, no service gets updates any more, the website included. Only
the first promotion creates it, so nothing in this repository can show that it exists.
"""

from __future__ import annotations

import subprocess  # nosec B404
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

from platform_services import repository  # noqa: E402

TENANTS = Path("platform/tenancy/tenants")
REFERENCE = "refs/heads/deploy/prod"
ATTEMPTS = 3
MISSING = 2  # The answer of `git ls-remote --exit-code` when no reference matches.

Runner = Callable[..., Any]


def services_in_prod(tenants: Path) -> list[str]:
    """Return the tenants that Argo CD of prod deploys."""
    found = (
        yaml.safe_load(path.read_text("utf-8"))["tenant"]
        for path in sorted(tenants.glob("*.yaml"))
    )
    return [item["name"] for item in found if item.get("deploy", {}).get("prod")]


def problem(service: str, run: Runner) -> str:
    """Return what is wrong with the branch of ``service``, or nothing."""
    url = f"https://github.com/VilnaCRM-Org/{repository(service)}"
    argv = ["git", "ls-remote", "--exit-code", url, REFERENCE]
    text = ""
    for _ in range(ATTEMPTS):
        try:
            done = run(argv, capture_output=True, text=True, check=False, timeout=30)
        except subprocess.TimeoutExpired:
            text = "no answer in 30 seconds"
            continue
        if done.returncode == 0:
            return ""
        if done.returncode == MISSING:
            return (
                f"{service} has deploy.prod: true, but {url} has no branch "
                "deploy/prod: promote its first release before"
            )
        text = done.stderr.strip()
    return f"cannot read the branches of {url}: {text}"


def main(run: Runner = subprocess.run, tenants: Path = TENANTS) -> int:
    """Check every service of prod."""
    services = services_in_prod(tenants)
    problems = [text for name in services if (text := problem(name, run))]
    for text in problems:
        print(f"error: {text}", file=sys.stderr)
    if not problems:
        print(f"deploy/prod exists for: {', '.join(services)}")
    return 1 if problems else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
