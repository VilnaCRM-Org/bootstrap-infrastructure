#!/usr/bin/env python3
"""Check the event envelope in contracts/event-envelope (S5.2, docs/kafka.md).

The schema must accept every example under ``examples/valid`` and refuse every one
under ``examples/invalid``. With ``--base-root``, a checkout of the base revision, only
additive changes pass: a new optional member, a wider ``maxLength`` or another
description. A consumer that knows the old schema must be able to read every new event,
and an old event must stay valid. A breaking change needs a new file
``v<n>.schema.json`` and new topics.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = Path("contracts/event-envelope")
# Members that only explain; they may change at any time.
PROSE = frozenset({"title", "description", "$comment", "examples"})


def example_problems(folder: Path, schema: Mapping[str, Any]) -> Iterator[str]:
    """Return the examples on which the schema gives the wrong answer."""
    validator = Draft202012Validator(schema)
    for expected in ("valid", "invalid"):
        files = sorted((folder / "examples" / expected).glob("*.json"))
        if not files:
            yield f"examples/{expected} is empty"
        for path in files:
            event = json.loads(path.read_text(encoding="utf-8"))
            errors = [error.message for error in validator.iter_errors(event)]
            if expected == "valid" and errors:
                yield f"examples/valid/{path.name} is refused: {errors[0]}"
            if expected == "invalid" and not errors:
                yield f"examples/invalid/{path.name} is accepted"


def _wider(key: str, old: Any, new: Any) -> bool:
    """Whether a changed keyword accepts at least what it accepted before."""
    if key == "maxLength":
        return isinstance(new, int) and new >= old
    return False


def _keywords(schema: Mapping[str, Any]) -> dict[str, Any]:
    """Return what a schema demands, without its members."""
    skipped = PROSE | {"properties"}
    return {key: value for key, value in schema.items() if key not in skipped}


def _narrowed(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[str]:
    """Return the keywords that may now refuse or mean something else."""
    before, after = _keywords(old), _keywords(new)
    return [
        key
        for key in sorted(before.keys() | after.keys())
        if before.get(key) != after.get(key)
        and not (key in before and _wider(key, before[key], after.get(key)))
    ]


def breaking_changes(old: Any, new: Any, where: str = "") -> Iterator[str]:
    """Return the changes between two schemas that are not additive."""
    for key in _narrowed(old, new):
        yield f"{where or 'the envelope'}: {key} changed"
    known, members = old.get("properties", {}), new.get("properties", {})
    for name in sorted(known.keys() | members.keys()):
        path = f"{where}.{name}" if where else name
        if name not in members:
            yield f"{path}: the member is gone"
        elif name in known:
            yield from breaking_changes(known[name], members[name], path)


def check(root: Path, base: Path | None) -> list[str]:
    """Return every problem of the contract."""
    problems = []
    files = sorted((root / CONTRACT).glob("v*.schema.json"))
    if not files:
        return [f"{CONTRACT} has no v<n>.schema.json"]
    for path in files:
        schema = json.loads(path.read_text(encoding="utf-8"))
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as exc:
            problems.append(f"{path.name}: not a JSON schema: {exc.message}")
            continue
        found = list(example_problems(root / CONTRACT, schema))
        problems += [f"{path.name}: {item}" for item in found]
    released = (base / CONTRACT).glob("v*.schema.json") if base else ()
    for path in sorted(released):
        current = root / CONTRACT / path.name
        if not current.is_file():
            problems.append(f"{path.name}: a released schema is gone")
            continue
        old, new = (json.loads(item.read_text("utf-8")) for item in (path, current))
        found = list(breaking_changes(old, new))
        problems += [f"{path.name}: breaking change: {item}" for item in found]
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI."""
    parser = argparse.ArgumentParser(prog="platform_event_envelope")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--base-root", type=Path)
    args = parser.parse_args(argv)
    problems = check(args.root, args.base_root)
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
