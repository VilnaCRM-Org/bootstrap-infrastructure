#!/usr/bin/env python3
"""Find base images without a build for arm64 (S24.1, FR-39, NFR-25).

Every folder of tests/fixtures/arm64 has a Dockerfile: our base image, the native
extension that a service needs, and a stage ``smoke`` that starts it. ``check`` reads
the image names from them and asks the registry which platforms each one has. The
workflow arm64-images.yml then builds the stage ``smoke`` on an arm64 runner.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess  # nosec B404
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

FIXTURES = "tests/fixtures/arm64"
PLATFORMS = ("linux/amd64", "linux/arm64")
TIMEOUT = 120
FROM = re.compile(
    r"^\s*FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?\s*$", re.IGNORECASE | re.MULTILINE
)
PINNED = re.compile(r"[^\s@]+@sha256:[0-9a-f]{64}")

Runner = Callable[..., Any]


class ImageError(Exception):
    """An image cannot be checked; the message names it."""


def external(dockerfile: str) -> list[str]:
    """Return every image that a Dockerfile takes from a registry."""
    found: list[str] = []
    stages: set[str] = set()
    for image, stage in FROM.findall(dockerfile):
        if image not in stages and image != "scratch":
            found.append(image)
        stages.add(stage)
    return found


def platforms(image: str, runner: Runner) -> set[str]:
    """Ask the registry for the platforms of one image."""
    argv = ["docker", "buildx", "imagetools", "inspect", "--raw", image]
    try:
        done = runner(
            argv, capture_output=True, text=True, check=False, timeout=TIMEOUT
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ImageError(f"{image}: {type(error).__name__}") from error
    if done.returncode != 0:
        raise ImageError(f"{image}: {done.stderr.strip()[-300:]}")
    try:
        entries = json.loads(done.stdout).get("manifests", [])
        # An image without a list has one platform only, and nothing here says which.
        return {
            f"{item['platform']['os']}/{item['platform']['architecture']}"
            for item in entries
        }
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise ImageError(f"{image}: the manifest cannot be read") from error


def check(root: Path, runner: Runner = subprocess.run) -> list[str]:
    """Return one line per image that is not pinned or lacks a platform."""
    files = sorted((root / FIXTURES).glob("*/Dockerfile"))
    if not files:
        return [f"{FIXTURES} has no Dockerfile"]
    images = {
        image: path.parent.name
        for path in files
        for image in external(path.read_text(encoding="utf-8"))
    }
    found = []
    for image, folder in sorted(images.items()):
        if not PINNED.fullmatch(image):
            found.append(f"{folder}: {image} has no digest")
            continue
        try:
            missing = [
                name for name in PLATFORMS if name not in platforms(image, runner)
            ]
        except ImageError as error:
            found.append(f"{folder}: {error}")
            continue
        if missing:
            found.append(f"{folder}: {image} has no build for {' and '.join(missing)}")
    return found


def main(argv: Sequence[str] | None = None, runner: Runner = subprocess.run) -> int:
    """Exit 1 when an image fails."""
    parser = argparse.ArgumentParser(description="Check the base images for arm64.")
    parser.add_argument("--root", type=Path, default=Path(__file__).parents[1])
    lines = check(parser.parse_args(argv).root, runner)
    for line in lines:
        print(line, file=sys.stderr)
    print(f"{len(lines)} problems")
    return 1 if lines else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
