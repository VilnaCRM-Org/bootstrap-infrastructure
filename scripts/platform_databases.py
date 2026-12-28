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
from collections.abc import Iterable, Iterator, Mapping, Sequence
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
# Render tests of an upgrade from 18; nothing in them runs.
RENDER_TESTS = ADDON / "tests"
# Tools and dependencies.
SKIPPED_FOLDERS = frozenset(
    {
        *(".artifacts", ".cache", ".git", ".pulumi-backend", ".terraform", ".venv"),
        *("__pycache__", "node_modules", "target", "vendor"),
    }
)
_NAME = r"(?:postgres(?:ql)?(?:-repmgr)?|postgis|pgvector|timescaledb(?:-ha)?)"
# A registry and a path, also from variables. A colon there is a port, never a scheme.
_IMAGE = rf"(?:(?:\$\{{[^}}\n]*\}}|[\w.$-]|:[0-9]+(?=/))+/)*{_NAME}"
# With the variables of a shell, of Compose and of a GitHub workflow.
_TAG = r"(?:\$\{\{.*?\}\}|\$\{[^{}\n]*\}|\$\w+|[\w.-])+"
# `name:tag` anywhere, but not in a connection string (`postgres://a:b@c`), nor the
# address of a host (`postgres:10.0.0.1`).
_REFERENCE = re.compile(
    rf"(?:(?<![\w.-])|(?<=:-)){_NAME}:(?!(?:[0-9]+\.){{3}})(?P<tag>{_TAG})"
    r"(?![\w.-]|@(?!sha256:))"
)
# The places that hold nothing but an image. If one names PostgreSQL in any form that is
# not understood, the check fails instead of passing it by.
_PLACE = re.compile(
    r"^[ \t-]*(?:image(?:Name)?:|container:|uses:[ \t]*[\"']?docker:|FROM[ \t])"
    r"(?P<image>.*)",
    re.I,
)
_STAGE = re.compile(r"[ \t]AS[ \t].*$", re.I)
# An image that a Dockerfile builds on, and the name it gives to this stage.
_FROM = re.compile(
    r"^[ \t]*FROM[ \t]+(?:--\S+[ \t]+)*(?P<image>\S+)(?:[ \t]+AS[ \t]+(?P<stage>\S+))?",
    re.I,
)
_MENTION = re.compile(rf"(?<![\w.-]){_NAME}(?![\w/-])|(?<=:-){_NAME}(?![\w/-])")
# The name and the tag as two values, as in the values of a chart.
_PART = re.compile(
    r"^[ \t]*(?:-[ \t]+)?(?P<key>repository|name|tag):[ \t]*"
    r"[\"']?(?P<value>[^\"'#\s]*)"
)
_COMMENT = re.compile(r"(?:^|(?<=[ \t]))#.*$", re.M)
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


@dataclass(frozen=True)
class Login:
    """One login of a service, as the helper ``databases.logins`` renders it."""

    name: str
    database: str
    # The namespace of the service, and the Secret in ``databases`` with the password.
    space: str
    secret: str
    runtime: bool = False


def logins(values: Mapping[str, Any]) -> list[Login]:
    """The logins of every service; the owner of a database comes first."""
    found = []
    for name, entry in values["databases"].items():
        space = entry["namespace"]
        owner = entry.get("owner") or name
        found.append(Login(owner, name, space, f"{name}-login"))
        if runtime := entry.get("runtime"):
            secret = f"{name}-runtime-login"
            found.append(Login(runtime["login"], name, space, secret, True))
    return found


def login_limit(database: Mapping[str, Any], pooler: Mapping[str, Any]) -> int:
    """The connection limit of an owner, as templates/_helpers.tpl renders it."""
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
    limits = {}
    for login in logins(values):
        database = values["databases"][login.database]
        limits[login.name] = (
            int(database["runtime"]["direct"])
            if login.runtime
            else login_limit(database, values["pooler"])
        )
    limit = mebibytes(cluster["resources"]["limits"]["memory"])
    return Sizing(env, limits, connections, needed, limit)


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
    # 0 is no version, but the group in `chown postgres:0`.
    return int(found[1]) or None if found else None


def _column(line: str) -> tuple[int, bool]:
    """Where the first key of a line of YAML starts, and whether it starts an item."""
    plain = line.lstrip()
    item = plain.startswith("- ")
    return len(line) - len(plain[2:].lstrip() if item else plain), item


def _beside(lines: Iterable[str], column: int, down: bool) -> Iterator[str]:
    """The lines with a key in ``column``, until the mapping ends."""
    for line in filter(str.strip, lines):
        where, item = _column(line)
        if where < column or (where == column and item and down):
            return
        if where == column:
            yield line
            if item:
                return


def _tag_beside(lines: Sequence[str], start: int) -> str | None:
    """The value of ``tag`` in the same mapping as the line ``start``."""
    column, item = _column(lines[start])
    found = list(_beside(lines[start + 1 :], column, True))
    if not item:
        found += _beside(reversed(lines[:start]), column, False)
    for part in filter(None, map(_PART.match, found)):
        if part["key"] == "tag":
            return part["value"]
    return None


def _pair(lines: Sequence[str], start: int) -> tuple[str, int | None] | None:
    """The image whose name is on the line ``start`` and whose tag stands beside it."""
    name = _PART.match(lines[start])
    if not name or name["key"] == "tag" or not re.fullmatch(_IMAGE, name["value"]):
        return None
    tag = _tag_beside(lines, start)
    # A container or a job may be called postgres; a repository is always an image.
    if tag is None and name["key"] == "name":
        return None
    return f"{name['value']} with the tag {tag or 'missing'}", major(tag)


def _line_images(lines: Sequence[str], index: int) -> Iterator[tuple[str, int | None]]:
    line = lines[index]
    place = _PLACE.match(line)
    image = _STAGE.sub("", place["image"]).strip() if place else ""
    known = [(ref[0], major(ref["tag"])) for ref in _REFERENCE.finditer(line)]
    known = [(ref, version) for ref, version in known if version is not None]
    yield from known
    if not known and _MENTION.search(image):
        yield image, None
    pair = _pair(lines, index)
    if pair:
        yield pair


def images(text: str) -> Iterator[tuple[int, str, int | None]]:
    """Every image of PostgreSQL in a file: its line, its text and its major version."""
    lines = _COMMENT.sub("", text).split("\n")
    stages: set[str] = set()
    for index, line in enumerate(lines):
        base = _FROM.match(line)
        # An earlier stage of the same file, whose own image is checked where it starts.
        reused = base is not None and base["image"].lower() in stages
        if base and base["stage"]:
            stages.add(base["stage"].lower())
        if reused:
            continue
        for image, version in _line_images(lines, index):
            yield index + 1, image, version


def _names_images(name: str) -> bool:
    """Whether a file can name an image; one called `.env` may hold secrets."""
    plain = name.lower()
    return not plain.startswith(".env") and (
        plain.endswith((".yml", ".yaml", ".dockerfile"))
        or plain.startswith(("dockerfile", "containerfile"))
        or plain == "tiltfile"
    )


def image_files(root: Path) -> Iterator[Path]:
    """The files of a checkout that can name an image, relative to it."""
    for folder, below, names in os.walk(root):
        here = Path(folder).relative_to(root)
        below[:] = sorted(
            name
            for name in below
            if name not in SKIPPED_FOLDERS and here / name != RENDER_TESTS
        )
        yield from (here / name for name in sorted(names) if _names_images(name))


def version_problems(root: Path) -> tuple[int, list[str]]:
    """The number of images of PostgreSQL in a checkout, and what is too old."""
    count, found = 0, []
    for file in image_files(root):
        for line, image, version in images((root / file).read_text(encoding="utf-8")):
            count += 1
            where = f"{file}:{line}: {image}"
            if version is None:
                found.append(f"{where} does not say its major version of PostgreSQL")
            elif version < MIN_MAJOR:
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
    except (OSError, UnicodeDecodeError, pt.UsageError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
