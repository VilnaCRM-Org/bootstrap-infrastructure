#!/usr/bin/env python3
"""Size the connections of the add-on databases, and gate the version of PostgreSQL.

``size`` reads the values of one environment, or of all, and prints per login how many
connections it may open, their sum against ``max_connections`` and the memory that this
costs. It fails when the sum or the memory is over the limit and names the service with
the largest share. The cost of a connection was measured (docs/databases.md, S25.4).

``versions`` reads every YAML file, Dockerfile and Tiltfile of a checkout and fails on
an image of PostgreSQL that is older than 19 or does not say its version (S25.5).
``--root`` may be the checkout of a service. In this repository it also checks the
operator.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import platform_tree as pt
from _canary_gate import _merged

ADDON = Path("platform/addons/databases")
# The 3 of superuser_reserved_connections, the Pooler, the exporter and the operator.
RESERVED_CONNECTIONS = 10
# 2.5 MB per connection, measured with 100 clients that read; rounded up.
CONNECTION_MIB = 3
# The postmaster, the background processes and the instance manager.
BASE_MIB = 64
# Each may use `work_mem` once at the same time; more do not run on these nodes.
ACTIVE_QUERIES = 16
# The oldest PostgreSQL and operator that a service or a cluster may use (S25.5).
MIN_MAJOR = 19
MIN_OPERATOR = (1, 31)
# Prod may start on 18 while 19 has no second release (docs/databases.md). Then its
# values name 18, and the pin of it stays for a restore.
FALLBACK_MAJOR = 18
FALLBACK_FILES = frozenset({ADDON / "values-prod.yaml", Path("platform/versions.yaml")})
# Render tests of the fallback; nothing in them runs.
RENDER_TESTS = ADDON / "tests"
SKIPPED_FOLDERS = frozenset({"node_modules", "vendor", "target", "__pycache__"})
_HOST = r"(?:[\w.-]+(?::[0-9]+)?/)*"
_IMAGE = _HOST + r"(?:postgres(?:ql)?|postgis|pgvector|timescaledb(?:-ha)?)"
_TAG = r"(?:\$\{[^}\n]*\}|[\w.-])+"
# `image:tag` and `image@digest`, but no connection string (`postgres://a:b@c`).
_REFERENCE = re.compile(
    rf"(?:(?<![\w./@:$-])|(?<=docker://)){_IMAGE}"
    rf"(?::(?P<tag>{_TAG})(?![\w.-]|@(?!sha256:))|(?=@sha256:))"
)
# An image without a tag, which means `latest`.
_BARE = re.compile(
    rf"^[ \t-]*(?:image:|FROM)[ \t]+[\"']?{_IMAGE}[\"']?[ \t]*(?:$|AS\b)", re.M | re.I
)
# The name and the tag as two values, as in the values of a chart.
_PAIR = re.compile(
    rf"^[ \t-]*(?:repository|name):[ \t]*[\"']?{_IMAGE}[\"']?[ \t]*\n\s*tag:"
    rf"[ \t]*[\"']?(?P<tag>{_TAG})",
    re.M,
)
_COMMENT = re.compile(r"^[ \t]*#.*$", re.M)
_MAJOR = re.compile(r"([0-9]+)(?![0-9])")
_DEFAULT = re.compile(r"\$\{\w+:?-([^}]*)\}")
_UNITS = {
    "KB": 1 / 1024,
    "MB": 1.0,
    "GB": 1024.0,
    "KI": 1 / 1024,
    "MI": 1.0,
    "GI": 1024.0,
}
_SIZE = re.compile(r"([0-9]+)(kB|MB|GB|Ki|Mi|Gi)")


def mebibytes(text: object) -> float:
    """A memory size of PostgreSQL or Kubernetes in MiB; both count in 1024."""
    found = _SIZE.fullmatch(str(text))
    if not found:
        raise pt.UsageError(f"{text!r} is not a memory size with a unit")
    return int(found[1]) * _UNITS[found[2].upper()]


def login_limit(database: Mapping[str, Any], pooler: Mapping[str, Any]) -> int:
    """The connection limit of one login, as templates/_helpers.tpl renders it."""
    sizes = pooler["parameters"]
    per_pod = int(sizes["default_pool_size"]) + int(sizes["reserve_pool_size"])
    pooled = int(pooler["instances"]) * per_pod if database["pooled"] else 0
    return int(database["direct"]) + pooled


@dataclass(frozen=True)
class Sizing:
    """The connections and the memory of one environment."""

    env: str
    logins: Mapping[str, int]
    max_connections: int
    needed_mib: float
    limit_mib: float

    @property
    def problems(self) -> list[str]:
        """What is over a limit, with the service to shrink."""
        largest = max(self.logins, key=lambda name: self.logins[name])
        shrink = f"shrink {largest} ({self.logins[largest]} connections)"
        found = []
        total = sum(self.logins.values()) + RESERVED_CONNECTIONS
        if total > self.max_connections:
            over = f"{total} connections with the reserve, max_connections is"
            found.append(f"{over} {self.max_connections}; {shrink}")
        if self.needed_mib > self.limit_mib:
            over = f"{self.needed_mib:.0f} MiB needed, the limit is"
            found.append(
                f"{over} {self.limit_mib:.0f} MiB; {shrink} and max_connections"
            )
        return found


def size(values: Mapping[str, Any], env: str) -> Sizing:
    """Size one environment from its merged values."""
    cluster = values["cluster"]
    settings = cluster["parameters"]
    connections = int(settings["max_connections"])
    needed = (
        BASE_MIB
        + mebibytes(settings["shared_buffers"])
        + connections * CONNECTION_MIB
        + mebibytes(settings["work_mem"]) * ACTIVE_QUERIES
        + mebibytes(settings["maintenance_work_mem"])
        * int(settings["autovacuum_max_workers"])
    )
    logins = {
        name: login_limit(database, values["pooler"])
        for name, database in values["databases"].items()
    }
    limit = mebibytes(cluster["resources"]["limits"]["memory"])
    return Sizing(env, logins, connections, needed, limit)


def load(root: Path, env: str) -> dict[str, Any]:
    """The values of the add-on with the overlay of one environment."""
    files = ("values.yaml", f"values-{env}.yaml")
    base, overlay = (
        pt._yaml().safe_load((root / ADDON / name).read_text(encoding="utf-8"))
        for name in files
    )
    merged: dict[str, Any] = _merged(base, overlay)
    return merged


def major(tag: str | None) -> int | None:
    """The major version that a tag names, or None when it names none."""
    plain = _DEFAULT.sub(r"\1", tag or "")
    # `2.21.3-pg19` names the version of an extension first.
    found = re.search(r"pg([0-9]+)", plain) or _MAJOR.match(plain)
    return int(found[1]) if found else None


def images(text: str) -> Iterator[tuple[int, str, int | None]]:
    """Every image of PostgreSQL in a file: its line, its text and its major version."""
    text = _COMMENT.sub("", text)
    for pattern in (_REFERENCE, _BARE, _PAIR):
        for found in pattern.finditer(text):
            tag = found.groupdict().get("tag")
            line = text.count("\n", 0, found.start()) + 1
            yield line, " ".join(found[0].split()), major(tag)


def _names_images(name: str) -> bool:
    return (
        name.endswith((".yml", ".yaml", ".Dockerfile"))
        or name.startswith(("Dockerfile", "Containerfile"))
        or name == "Tiltfile"
    )


def image_files(root: Path) -> Iterator[Path]:
    """The files of a checkout that can name an image, relative to it."""
    for folder, below, names in os.walk(root):
        here = Path(folder).relative_to(root)
        below[:] = sorted(
            name
            for name in below
            if name not in SKIPPED_FOLDERS
            and (name == ".github" or not name.startswith("."))
            and here / name != RENDER_TESTS
        )
        yield from (here / name for name in sorted(names) if _names_images(name))


def version_problems(root: Path) -> tuple[int, list[str]]:
    """The number of images of PostgreSQL in a checkout, and what is too old."""
    count, found = 0, []
    for file in image_files(root):
        allowed = {FALLBACK_MAJOR} if file in FALLBACK_FILES else set()
        for line, image, version in images((root / file).read_text(encoding="utf-8")):
            count += 1
            where = f"{file}:{line}: {image}"
            if version is None:
                found.append(f"{where} does not say its major version of PostgreSQL")
            elif version < MIN_MAJOR and version not in allowed:
                found.append(f"{where} is older than PostgreSQL {MIN_MAJOR}")
    return count, found


def operator_problems(root: Path) -> list[str]:
    """Whether the operator of the add-on is older than the plan asks for."""
    if not (root / ADDON).is_dir():
        return []
    found = []
    for env in pt.ENVIRONMENTS:
        tag = str(load(root, env)["cloudnative-pg"]["image"]["tag"])
        version = re.match(r"v?([0-9]+)\.([0-9]+)\.", tag)
        if not version or (int(version[1]), int(version[2])) < MIN_OPERATOR:
            wanted = ".".join(map(str, MIN_OPERATOR))
            found.append(f"{env}: CloudNativePG {tag} is older than {wanted}")
    return found


def check_versions(root: Path) -> int:
    """Print the images and problems of a checkout and return the exit code."""
    if not root.is_dir():
        raise pt.UsageError(f"{root} is not a folder")
    count, problems = version_problems(root)
    problems += operator_problems(root)
    print(f"{count} images of PostgreSQL, {len(problems)} problems")
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    return int(bool(problems))


def check_sizes(root: Path, envs: Sequence[str]) -> int:
    """Print the sizing of every environment and return the exit code."""
    failed = False
    for env in envs:
        sizing = size(load(root, env), env)
        logins = ", ".join(f"{name} {n}" for name, n in sizing.logins.items())
        print(
            f"{env}: {logins}; {sum(sizing.logins.values())} of"
            f" {sizing.max_connections} connections;"
            f" {sizing.needed_mib:.0f} of {sizing.limit_mib:.0f} MiB"
        )
        for problem in sizing.problems:
            print(f"error: {env}: {problem}", file=sys.stderr)
            failed = True
    return int(failed)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI."""
    parser = argparse.ArgumentParser(prog="platform_databases")
    parser.add_argument("command", choices=("size", "versions"))
    parser.add_argument("--env", choices=pt.ENVIRONMENTS, action="append")
    parser.add_argument("--root", type=Path, default=pt.DEFAULT_ROOT)
    args = parser.parse_args(argv)
    try:
        if args.command == "versions":
            return check_versions(args.root)
        return check_sizes(args.root, args.env or pt.ENVIRONMENTS)
    except (OSError, pt.UsageError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
