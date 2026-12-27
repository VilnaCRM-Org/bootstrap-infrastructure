"""Every package file of the repository has a tool that updates it (S6.7)."""

from __future__ import annotations

import re
import subprocess  # nosec B404
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
# File name -> Dependabot ecosystem.
MANIFESTS = (
    (r"\.github/workflows/[^/]+\.ya?ml", "github-actions"),
    (r"(.*/)?action\.ya?ml", "github-actions"),
    (r"(.*/)?Dockerfile[^/]*", "docker"),
    (r"(.*/)?uv\.lock", "uv"),
    (r"(.*/)?requirements[^/]*\.txt", "pip"),
    (r"(.*/)?Cargo\.toml", "cargo"),
    (r"(.*/)?composer\.json", "composer"),
    (r"(.*/)?bun\.lockb?", "bun"),
)
# Fixtures pin old or made-up packages on purpose.
SKIPPED = ("tests/fixtures/",)
MIN_AGE_DAYS = 14


def entries() -> list[dict[str, Any]]:
    path = ROOT / ".github/dependabot.yml"
    found: list[dict[str, Any]] = yaml.safe_load(path.read_text())["updates"]
    return found


def tracked() -> list[str]:
    argv = ["git", "-c", f"safe.directory={ROOT}", "ls-files"]
    done = subprocess.run(  # nosec B603 B607
        argv, cwd=ROOT, capture_output=True, text=True, check=True, timeout=30
    )
    return done.stdout.splitlines()


def needed(paths: list[str]) -> set[tuple[str, str]]:
    found = set()
    for path in paths:
        for pattern, ecosystem in MANIFESTS:
            if path.startswith(SKIPPED) or not re.fullmatch(pattern, path):
                continue
            folder = path.rpartition("/")[0]
            root = ecosystem == "github-actions" and folder == ".github/workflows"
            found.add((ecosystem, "/" if root else f"/{folder}"))
    return found


def test_every_package_file_is_covered() -> None:
    covered = [
        (item["package-ecosystem"], pattern)
        for item in entries()
        for pattern in item.get("directories") or [item["directory"]]
    ]
    missing = {
        (ecosystem, folder)
        for ecosystem, folder in needed(tracked())
        if not any(
            ecosystem == name and fnmatchcase(folder, pattern)
            for name, pattern in covered
        )
    }
    assert not missing, f"add to .github/dependabot.yml: {sorted(missing)}"


def test_the_ecosystems_of_the_services_are_known() -> None:
    paths = ["Cargo.toml", "app/composer.json", "bun.lock", "a/requirements-dev.txt"]
    assert needed([*paths, "tests/fixtures/x/Dockerfile"]) == {
        ("cargo", "/"),
        ("composer", "/app"),
        ("bun", "/"),
        ("pip", "/a"),
    }


def test_new_versions_wait_as_long_as_the_platform_pins() -> None:
    assert all(
        item["cooldown"]["default-days"] >= MIN_AGE_DAYS
        and item["schedule"]["interval"] == "weekly"
        for item in entries()
    )
