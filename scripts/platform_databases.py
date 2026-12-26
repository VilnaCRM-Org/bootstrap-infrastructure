#!/usr/bin/env python3
"""Size the connections of the add-on databases for its memory limit (S25.4).

``size`` reads the values of one environment, or of all, and prints per login how many
connections it may open, their sum against ``max_connections`` and the memory that this
costs. It fails when the sum or the memory is over the limit and names the service with
the largest share. The cost of a connection was measured (docs/databases.md).
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Mapping, Sequence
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


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI."""
    parser = argparse.ArgumentParser(prog="platform_databases")
    parser.add_argument("command", choices=("size",))
    parser.add_argument("--env", choices=pt.ENVIRONMENTS, action="append")
    parser.add_argument("--root", type=Path, default=pt.DEFAULT_ROOT)
    args = parser.parse_args(argv)
    failed = False
    try:
        for env in args.env or pt.ENVIRONMENTS:
            sizing = size(load(args.root, env), env)
            logins = ", ".join(f"{name} {n}" for name, n in sizing.logins.items())
            print(
                f"{env}: {logins}; {sum(sizing.logins.values())} of"
                f" {sizing.max_connections} connections;"
                f" {sizing.needed_mib:.0f} of {sizing.limit_mib:.0f} MiB"
            )
            for problem in sizing.problems:
                print(f"error: {env}: {problem}", file=sys.stderr)
                failed = True
    except (OSError, pt.UsageError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    return int(failed)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
