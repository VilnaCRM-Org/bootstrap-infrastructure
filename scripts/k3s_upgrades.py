#!/usr/bin/env python3
"""Keep k3s near the current Kubernetes, and its upgrades in order (S4.5, FR-9).

``check`` reads the pinned k3s and platform/k3s-upgrades.yaml and reports

* KU001 a file that is not what this script expects;
* KU002 a Kubernetes minor that has been out for more than 90 days and is newer than
  the pin;
* KU003 a list of minors that nobody has compared with upstream for 90 days;
* KU004 an upgrade that skips a minor, goes back, or stands in the wrong order;
* KU005 an upgrade of prod less than two weeks after test, without the etcd snapshot,
  or finished before it started.

``may-start`` answers one question before a prod server is touched: has this version
run in test for two weeks, and is the snapshot written down?

``running`` tells the reinstall plan (RI016) which version a server of prod has: the one
of its last boot report, or a newer one that the record says every server got.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

PIN = "pulumi/clusters/k3s-pin.json"
RECORD = "platform/k3s-upgrades.yaml"
MAX_AGE = timedelta(days=90)
WAIT = timedelta(days=14)
VERSION = re.compile(r"v1\.(\d+)\.(\d+)\+k3s(\d+)")
MINOR = re.compile(r"1\.(\d+)")
SNAPSHOT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{5,200}")

Version = tuple[int, ...]


class RecordError(Exception):
    """A file does not have the expected shape; the message says where."""


@dataclass(frozen=True)
class Upgrade:
    """One version of k3s and the days on which the clusters got it."""

    version: Version
    text: str
    test: date | None
    prod: date | None
    snapshot: str
    done: date | None


@dataclass(frozen=True)
class State:
    """Both files of one checkout."""

    pin: Version
    start: Upgrade
    checked: date
    minors: Mapping[int, date]
    upgrades: Sequence[Upgrade]


def parse_version(value: Any) -> Version:
    """Return minor, patch and k3s number of a version such as v1.34.13+k3s1."""
    match = VERSION.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise RecordError(f"{value!r} is not a version such as v1.35.3+k3s1")
    return tuple(int(part) for part in match.groups())


def _day(node: Mapping[str, Any], key: str, where: str) -> date:
    value = node.get(key)
    if type(value) is not date:
        raise RecordError(f"{where}.{key} must be a date such as 2027-01-10")
    return value


def _part(node: Any, keys: set[str], where: str) -> Mapping[str, Any]:
    if not isinstance(node, Mapping) or not set(node) <= keys:
        raise RecordError(f"{where} may only have the keys {sorted(keys)}")
    return node


def _upgrade(node: Any, where: str) -> Upgrade:
    entry = _part(node, {"version", "test", "prod"}, where)
    test = _part(entry.get("test") or {}, {"done"}, f"{where}.test")
    prod = _part(
        entry.get("prod") or {}, {"start", "snapshot", "done"}, f"{where}.prod"
    )
    snapshot = prod.get("snapshot", "")
    if not isinstance(snapshot, str):
        raise RecordError(f"{where}.prod.snapshot must be the name of the snapshot")
    return Upgrade(
        parse_version(entry.get("version")),
        str(entry.get("version")),
        _day(test, "done", f"{where}.test") if test else None,
        _day(prod, "start", f"{where}.prod") if prod else None,
        snapshot,
        _day(prod, "done", f"{where}.prod") if "done" in prod else None,
    )


def _minor(key: Any) -> int:
    match = MINOR.fullmatch(key) if isinstance(key, str) else None
    if match is None:
        raise RecordError(f'minors: {key!r} must be a text such as "1.35"')
    return int(match[1])


def load(root: Path) -> State:
    """Read both files; raise ``RecordError`` when one has another shape."""
    try:
        pin = json.loads((root / PIN).read_text(encoding="utf-8"))
        record = yaml.safe_load((root / RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError) as error:
        raise RecordError(f"{type(error).__name__}: {error}") from error
    pin = _part(pin, {"version", "url", "sha256"}, PIN)
    record = _part(record, {"start", "checked", "minors", "upgrades"}, RECORD)
    minors = record.get("minors")
    upgrades = record.get("upgrades")
    if not isinstance(minors, Mapping) or not minors or not isinstance(upgrades, list):
        raise RecordError("minors must name a version, and upgrades must be a list")
    return State(
        parse_version(pin.get("version")),
        _upgrade({"version": record.get("start")}, "start"),
        _day(record, "checked", RECORD),
        {_minor(key): _day(minors, key, "minors") for key in minors},
        [_upgrade(item, f"upgrades[{i}]") for i, item in enumerate(upgrades)],
    )


def age_problems(state: State, today: date) -> list[str]:
    """Return why the pin is too old, or why nobody can tell."""
    found = []
    due = [minor for minor, out in state.minors.items() if today - out > MAX_AGE]
    wanted = max(due, default=0)
    if wanted > state.pin[0]:
        days = (today - state.minors[wanted]).days
        steps = wanted - state.pin[0]
        found.append(
            f"KU002 Kubernetes 1.{wanted} has been out for {days} days and the pin is"
            f" 1.{state.pin[0]}: {steps} upgrade(s), one minor at a time"
        )
    if state.pin[0] not in state.minors:
        found.append(f"KU003 minors does not name the pinned 1.{state.pin[0]}")
    if state.checked > today:
        found.append("KU003 checked is in the future")
    elif today - state.checked > MAX_AGE:
        found.append(
            f"KU003 the list of minors was last checked on {state.checked}; compare it"
            " with https://kubernetes.io/releases/ and change `checked`"
        )
    return found


def _prod_gap(upgrade: Upgrade, day: date) -> str:
    """Return why prod may not start this version on ``day``, or ``""``."""
    if upgrade.test is None:
        return "test has not run it yet"
    if day - upgrade.test < WAIT:
        first = upgrade.test + WAIT
        return f"test runs it since {upgrade.test}, so prod may start on {first}"
    if not SNAPSHOT.fullmatch(upgrade.snapshot):
        return "prod.snapshot must name the etcd snapshot from before the upgrade"
    return ""


def _step_problem(previous: Upgrade, item: Upgrade) -> str:
    """Return why ``item`` may not follow ``previous``, or ``""``."""
    if item.version <= previous.version:
        return f"must be newer than {previous.text}"
    if item.version[0] - previous.version[0] > 1:
        return f"skips a minor after {previous.text}"
    return ""


def _prod_step(before: Upgrade, item: Upgrade, day: date) -> str:
    """Return why prod may not go from ``before`` to ``item``, or ``""``."""
    if before.prod and day < before.prod:
        return f"prod would get it before {before.text}"
    step = _step_problem(before, item)
    if step:
        return f"prod {step}"
    if before.prod and (before.done is None or day < before.done):
        return f"prod must first be done with {before.text}"
    return ""


def _own_problems(item: Upgrade, today: date) -> list[str]:
    """Return what is wrong with one entry, whatever stands before it."""
    found = []
    if any(day and day > today for day in (item.test, item.prod, item.done)):
        found.append(f"KU004 {item.text} has a day in the future")
    gap = _prod_gap(item, item.prod) if item.prod else ""
    if gap:
        found.append(f"KU005 {item.text}: {gap}")
    if item.prod and item.done and item.done < item.prod:
        found.append(f"KU005 {item.text}: prod.done is before prod.start")
    return found


def order_problems(state: State, today: date) -> list[str]:
    """Return every recorded upgrade that broke the order."""
    found = []
    previous = on_prod = state.start
    for item in state.upgrades:
        steps = [_step_problem(previous, item)]
        if item.prod:
            steps.append(_prod_step(on_prod, item, item.prod))
            on_prod = item
        found += [f"KU004 {item.text} {step}" for step in steps if step]
        found += _own_problems(item, today)
        previous = item
    if state.pin not in {item.version for item in (state.start, *state.upgrades)}:
        found.append(f"KU004 {RECORD} has no entry for the pinned version")
    return found


def check(root: Path, today: date) -> list[str]:
    """Return every problem of both files."""
    try:
        state = load(root)
    except RecordError as error:
        return [f"KU001 {error}"]
    return [*age_problems(state, today), *order_problems(state, today)]


def may_start(root: Path, version: str, today: date) -> str:
    """Return why prod may not get ``version`` today, or ``""``."""
    try:
        state = load(root)
        wanted = parse_version(version)
    except RecordError as error:
        return str(error)
    on_prod = state.start
    for item in state.upgrades:
        if item.version == wanted:
            broken = order_problems(state, today)
            step = _prod_step(on_prod, item, today)
            if item.done:
                return "the record says that prod is done with it: take prod.done out"
            return broken[0] if broken else step or _prod_gap(item, today)
        on_prod = item if item.prod else on_prod
    return f"{RECORD} has no entry for {version}"


def running(root: Path, reported: str, today: date) -> str:
    """Return the version of a prod server whose last boot report says ``reported``.

    An upgrade writes no boot report. So a newer version counts when the record says
    that prod is done with it. A record with a broken order counts for nothing.
    """
    try:
        state = load(root)
        newest, text = parse_version(reported), reported
    except RecordError:
        return reported
    if order_problems(state, today):
        return reported
    for item in state.upgrades:
        if item.done and item.version > newest:
            newest, text = item.version, item.text
    return text


def _report(problems: Sequence[str], warn: bool) -> int:
    """Print the problems; with ``warn`` only the order and the shape may fail."""
    for line in problems:
        print(f"::warning::{line}" if warn else line, file=sys.stderr)
    print(f"{len(problems)} problems")
    # An old version is a decision of the owner, a broken file or order is not.
    hard = [line for line in problems if not line.startswith(("KU002", "KU003"))]
    return 1 if (hard if warn else problems) else 0


def main(argv: Sequence[str] | None = None, today: date | None = None) -> int:
    """Run one command. ``check --warn`` prints the problems and exits with 0."""
    parser = argparse.ArgumentParser(description="Check the upgrades of k3s.")
    parser.add_argument("--root", type=Path, default=Path(__file__).parents[1])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check").add_argument("--warn", action="store_true")
    commands.add_parser("may-start").add_argument("--version", required=True)
    args = parser.parse_args(argv)
    day = today or datetime.now(UTC).date()
    if args.command == "may-start":
        gap = may_start(args.root, args.version, day)
        print(f"prod must wait: {gap}" if gap else f"prod may start {args.version}")
        return 1 if gap else 0
    return _report(check(args.root, day), args.warn)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
