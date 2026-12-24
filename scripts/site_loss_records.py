"""Compare two exports of a Cloudflare zone around a switch of the public records.

docs/runbooks/site-loss.md (issues 645 and 757) moves the public records of the lost
site to another tunnel and back. This proves that no other record was lost or changed.
The input is the BIND file that the dashboard exports. The output names records but
never prints a value.

Exit codes: 0 only the expected records changed, 1 anything else, 2 usage.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from pathlib import Path

RECORD = re.compile(r"(\S+)\s+\d+\s+IN\s+([A-Z0-9]+)\s+(\S.*)")
# The serial number of the SOA record changes with every export.
IGNORED_TYPES = frozenset({"SOA"})
Records = dict[tuple[str, str], Counter[str]]


class RecordsError(Exception):
    """An export that cannot be read."""


def parse(text: str, label: str) -> Records:
    """Return the values of each record name and type."""
    records: Records = {}
    for line in text.splitlines():
        if not line.strip() or line.startswith((";", "$")):
            continue
        match = RECORD.fullmatch(line.strip())
        if not match:
            raise RecordsError(f"{label} is not an exported zone file")
        name, kind, value = match.groups()
        if kind not in IGNORED_TYPES:
            key = (name.rstrip(".").lower(), kind)
            records.setdefault(key, Counter())[value] += 1
    if not records:
        raise RecordsError(f"{label} has no record")
    return records


def compare(before: Records, after: Records, switched: Iterable[str]) -> list[str]:
    """Return what is different from the plan: only the switched CNAMEs may change."""
    expected = {(name, "CNAME") for name in switched}
    findings = []
    for key in sorted(before.keys() | after.keys() | expected):
        old, new = before.get(key), after.get(key)
        if key in expected:
            ok = bool(old and new and old != new)
            message = "was not switched"
        else:
            ok = old == new
            message = "changed" if old and new else "is lost" if old else "is new"
        if not ok:
            findings.append(f"{key[0]} {key[1]} {message}")
    return findings


def main(argv: Sequence[str] | None = None) -> int:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--switched", nargs="+", default=[], metavar="NAME")
    args = parser.parse_args(argv)
    try:
        before, after = (
            parse(path.read_text(encoding="utf-8"), str(path))
            for path in (args.before, args.after)
        )
    except (OSError, ValueError, RecordsError) as exc:
        print(f"site-loss-records: {exc}", file=sys.stderr)
        return 1
    findings = compare(before, after, args.switched)
    for finding in findings:
        print(finding)
    total = sum(sum(values.values()) for values in after.values())
    print(f"{total} records, {len(args.switched)} to switch, {len(findings)} problems")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
