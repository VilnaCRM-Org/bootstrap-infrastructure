"""The names that a safe log record may hold (docs/kube-access.md, "Logs").

A collector cannot tell the name of a module from a secret by its form. So it writes
only names of ``platform/addons/logs/files/names.csv``. This script makes that list from
the source of the services: every file below ``crates/``, its module, and every crate
that a service is built with. It reads git and runs nothing of the services.

``make platform-log-names`` fetches the public repositories and writes the list.
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import subprocess  # nosec B404 - git with fixed arguments
import sys
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

import tomllib

ROOT = Path(__file__).resolve().parents[1]
LIST = ROOT / "platform/addons/logs/files/names.csv"
# The server of website and crm. It comes as an image, so no Cargo.lock names it.
EXTRA_CRATES = ("static_web_server",)
FILE = re.compile(r"crates/(?:[a-z0-9_-]+/)+[a-z0-9_]+\.rs")
CRATE = re.compile(r"[a-z][a-z0-9_]*")

Row = tuple[str, str]


def git(repository: Path, *argv: str) -> str:
    """What one git command prints."""
    return subprocess.run(  # nosec B603 B607
        ["git", "-C", str(repository), *argv],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def module_of(crate: str, inside: PurePosixPath) -> str:
    """The module that a file below ``src`` holds, as tracing writes it."""
    parts = list(inside.with_suffix("").parts)
    if parts[-1] in {"lib", "main", "mod"}:
        parts.pop()
    return "::".join([crate, *parts])


def source_files(paths: Iterable[str]) -> list[str]:
    """The files of the running program, without the tests."""
    return [
        path
        for path in paths
        if FILE.fullmatch(path)
        and "/src/" in path
        and not {"tests", "tests.rs", "fixtures"} & set(PurePosixPath(path).parts)
    ]


def names_of(repository: Path, ref: str) -> set[Row]:
    """The rows of one service at one commit."""
    paths = git(repository, "ls-tree", "-r", "--name-only", ref).splitlines()
    crates: dict[str, str] = {}
    rows: set[Row] = set()
    for path in source_files(paths):
        folder, inside = path.split("/src/", 1)
        if folder not in crates:
            manifest = tomllib.loads(
                git(repository, "show", f"{ref}:{folder}/Cargo.toml")
            )
            crates[folder] = manifest["package"]["name"].replace("-", "_")
        rows |= {
            ("file", path),
            ("module", module_of(crates[folder], PurePosixPath(inside))),
        }
    lock = tomllib.loads(git(repository, "show", f"{ref}:Cargo.lock"))
    found = {package["name"].replace("-", "_") for package in lock["package"]}
    return rows | {("crate", name) for name in found if CRATE.fullmatch(name)}


def render(repositories: dict[str, Path], ref: str) -> str:
    """The list as CSV: where it comes from first, then the names in order."""
    rows: set[Row] = {("crate", name) for name in EXTRA_CRATES}
    sources = []
    for name, folder in sorted(repositories.items()):
        commit = git(folder, "rev-parse", ref).strip()
        sources.append(("source", f"{name}@{commit}"))
        rows |= names_of(folder, commit)
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerows([("kind", "name"), *sources, *sorted(rows)])
    return text.getvalue()


def main(argv: list[str] | None = None) -> int:
    """Write the list from the given checkouts."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default="HEAD")
    parser.add_argument("--out", type=Path, default=LIST)
    parser.add_argument("checkouts", nargs="+", type=Path, metavar="checkout")
    args = parser.parse_args(argv)
    text = render({path.name: path for path in args.checkouts}, args.ref)
    args.out.write_text(text, encoding="utf-8")
    print(f"{text.count(chr(10)) - 1} rows in {args.out}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
