#!/usr/bin/env python3
"""Refuse a service that depends on the SDK of AWS (S23.5, NFR-24).

A service must run on any cluster. It reaches object storage through the S3 protocol
with a neutral client. The gate reads the dependency and lock files that git tracks.
"""

from __future__ import annotations

import argparse
import re
import subprocess  # nosec B404
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path, PurePosixPath

FILES = frozenset(
    {
        "bun.lock",
        "Cargo.lock",
        "Cargo.toml",
        "composer.json",
        "composer.lock",
        "go.mod",
        "go.sum",
        "package-lock.json",
        "package.json",
        "pnpm-lock.yaml",
        "poetry.lock",
        "pyproject.toml",
        "uv.lock",
        "yarn.lock",
    }
)
REQUIREMENTS = re.compile(r"requirements[\w.-]*\.txt")
SDK = re.compile(
    r"@aws-sdk/|@smithy/|\baws-sdk\b|\baws-(?:config|sdk-[a-z0-9]+)\b|aws/aws-sdk-php"
    r"|async-aws/|github\.com/aws/aws-sdk-go|\b(?:aio)?boto(?:3|core)\b|\brusoto_"
)


def tracked(root: Path) -> list[str]:
    """Return the dependency files that git tracks."""
    done = subprocess.run(  # nosec B603 B607
        ["git", "-C", str(root), "ls-files", "-z"],
        check=True,
        capture_output=True,
        text=True,
    )
    names = [name for name in done.stdout.split("\0") if name]
    return [name for name in names if _is_list(PurePosixPath(name).name)]


def _is_list(name: str) -> bool:
    return name in FILES or REQUIREMENTS.fullmatch(name) is not None


def findings(root: Path, names: Sequence[str]) -> Iterator[str]:
    """Yield one line for each file and package found."""
    for name in names:
        text = (root / name).read_text(encoding="utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), start=1):
            if match := SDK.search(line):
                yield f"{name}:{number}: {match[0]} belongs to the SDK of AWS"


def main(argv: Sequence[str] | None = None) -> int:
    """Check one repository; return 1 for a finding or without a file to check."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("."))
    root = parser.parse_args(argv).root
    try:
        names = tracked(root)
    except subprocess.CalledProcessError as error:
        print(f"error: git ls-files failed: {error.stderr.strip()}", file=sys.stderr)
        return 1
    if not names:
        print("error: no dependency file found, so the gate checked nothing")
        return 1
    found = list(findings(root, names))
    for line in found:
        print(f"error: {line}")
    print(f"{len(names)} files checked, {len(found)} findings")
    return 1 if found else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
