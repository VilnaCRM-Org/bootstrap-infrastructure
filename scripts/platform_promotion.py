#!/usr/bin/env python3
"""Decide whether a platform change may go from test to prod (S4.6, S8.10, FR-28).

**Nothing calls this yet.** Argo CD of test and of prod both follow ``main``. The
owner decides whether prod gets a branch of its own; docs/platform-promotion.md has
the steps.

``check-record`` checks the soak record that a request to move ``deploy/prod`` must
have. ``decide`` answers whether the platform may go now: 24 hours in test, every
service there healthy, no other promotion before it. ``render`` prints what would
change in platform/root/prod if prod followed ``deploy/prod``. Every command only
reads.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

REPO = "https://github.com/VilnaCRM-Org/bootstrap-infrastructure.git"
TEST_REVISION = "refs/heads/main"
PROD_REVISION = "refs/heads/deploy/prod"
ROOT_APP = "platform/root/prod.yaml"
APPSETS = "platform/applicationsets"
TENANTS = "platform/tenancy/tenants"
SOAK = timedelta(hours=24)
# How old the last look at test may be. The soak must reach up to the decision.
MAX_GAP = timedelta(hours=1)
SHA = re.compile(r"[0-9a-f]{40}")
PLATFORM = "platform"
RECORD_KEYS = {"commit", "since", "seen", "consumers"}
CONSUMER_KEYS = {"rollout", "phase", "seen"}
PROMOTION_KEYS = {"name", "requested"}
HEALTHY = "Healthy"


class PromotionError(Exception):
    """An input has another shape; the message says where."""


@dataclass(frozen=True)
class Record:
    """What somebody saw in test while the platform commit ran there."""

    commit: str
    since: datetime
    seen: datetime
    consumers: Mapping[str, tuple[str, datetime]]


@dataclass(frozen=True)
class Promotion:
    """One promotion that runs or waits: of a service, or of the platform."""

    name: str
    requested: datetime


def _shape(node: Any, keys: set[str], where: str) -> Mapping[str, Any]:
    if not isinstance(node, Mapping) or set(node) != keys:
        raise PromotionError(f"{where} must have exactly the keys {sorted(keys)}")
    return node


def _time(node: Mapping[str, Any], key: str, where: str) -> datetime:
    value = node[key]
    if not isinstance(value, datetime):
        raise PromotionError(
            f"{where}.{key} must be a time such as 2027-01-10T08:00:00Z"
        )
    # PyYAML gives a time without a zone back as it is; the record is always UTC.
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _text(node: Mapping[str, Any], key: str, where: str) -> str:
    value = node[key]
    if not isinstance(value, str) or not value:
        raise PromotionError(f"{where}.{key} must be a text")
    return value


def _list(value: Any, where: str) -> list[Any]:
    if not isinstance(value, list):
        raise PromotionError(f"{where} must be a list")
    return value


def parse_record(data: Any) -> Record:
    """Read a soak record; raise ``PromotionError`` when it is not one."""
    node = _shape(data, RECORD_KEYS, "record")
    commit = _text(node, "commit", "record")
    if not SHA.fullmatch(commit):
        raise PromotionError("record.commit must be a full commit SHA")
    consumers: dict[str, tuple[str, datetime]] = {}
    for number, item in enumerate(_list(node["consumers"], "record.consumers")):
        where = f"record.consumers[{number}]"
        entry = _shape(item, CONSUMER_KEYS, where)
        name = _text(entry, "rollout", where)
        if name in consumers:
            raise PromotionError(f"{where} repeats {name}")
        consumers[name] = (_text(entry, "phase", where), _time(entry, "seen", where))
    since, seen = _time(node, "since", "record"), _time(node, "seen", "record")
    return Record(commit, since, seen, consumers)


def parse_promotions(data: Any) -> list[Promotion]:
    """Read the list of promotions that run or wait."""
    found = []
    for number, item in enumerate(_list(data, "promotions")):
        where = f"promotions[{number}]"
        entry = _shape(item, PROMOTION_KEYS, where)
        found.append(
            Promotion(_text(entry, "name", where), _time(entry, "requested", where))
        )
    return found


def expected_consumers(root: Path) -> list[str]:
    """Return ``<namespace>/<service>`` of every service that runs in test."""
    found = []
    for path in sorted((root / TENANTS).glob("*.yaml")):
        tenant = yaml.safe_load(path.read_text(encoding="utf-8"))["tenant"]
        if (tenant.get("deploy") or {}).get("test") is True:
            found.append(f"{tenant['name']}-test/{tenant['name']}")
    return found


def record_problems(
    record: Record, commit: str, consumers: Sequence[str], now: datetime
) -> list[str]:
    """Return why this record does not prove a soak of ``commit``."""
    found = []
    if record.commit != commit:
        found.append(f"the record is about {record.commit}, not about {commit}")
    if not record.since <= record.seen <= now:
        found.append("the times of the record are not in order")
    if now - record.seen > MAX_GAP:
        found.append("the last look at test is more than an hour old")
    healthy = record.seen - record.since
    if healthy < SOAK:
        hours = healthy.total_seconds() / 3600
        found.append(f"it soaked for {hours:.1f} of 24 hours")
    if not consumers:
        found.append("no service runs in test, so nothing used this platform")
    for name in consumers:
        phase, seen = record.consumers.get(name, ("missing", record.since))
        if phase != HEALTHY:
            found.append(f"{name} is {phase} in test")
        elif not timedelta() <= now - seen <= MAX_GAP:
            found.append(f"{name} was not looked at within the last hour")
    return found


def _request_time(mine: str, promotions: Sequence[Promotion]) -> datetime:
    """Return the one time at which ``mine`` was requested."""
    own = [item.requested for item in promotions if item.name == mine]
    if len(own) != 1:
        raise PromotionError(f"promotions must have one entry for {mine}")
    return own[0]


def before(mine: str, promotions: Sequence[Promotion]) -> list[str]:
    """Return the promotions that ``mine`` must wait for: the later one waits.

    Promotions of two services never wait for each other here. At the same second the
    platform waits, because the service is the smaller change.
    """
    own = _request_time(mine, promotions)
    if mine == PLATFORM:
        return sorted(
            i.name for i in promotions if i.name != mine and i.requested <= own
        )
    return [i.name for i in promotions if i.name == PLATFORM and i.requested < own]


def decide(
    record: Record,
    commit: str,
    consumers: Sequence[str],
    promotions: Sequence[Promotion],
    now: datetime,
) -> list[str]:
    """Return why the platform may not go to prod now; empty means it may."""
    waits = [
        f"the promotion of {name} came first" for name in before(PLATFORM, promotions)
    ]
    return [*record_problems(record, commit, consumers, now), *waits]


def _revisions(node: Any, path: str) -> Iterator[str]:
    """Yield the path of every field that takes this repository at ``main``."""
    if isinstance(node, Mapping):
        if node.get("repoURL") == REPO:
            for key in ("revision", "targetRevision"):
                if node.get(key) == TEST_REVISION:
                    yield f"{path}/{key}"
        for key, value in node.items():
            yield from _revisions(value, f"{path}/{key}")
    elif isinstance(node, list):
        for number, value in enumerate(node):
            yield from _revisions(value, f"{path}/{number}")


def proposal(root: Path) -> dict[str, Any]:
    """Return the new revision of the root and the patches of its ApplicationSets."""
    app = yaml.safe_load((root / ROOT_APP).read_text(encoding="utf-8"))
    patches = []
    for path in sorted((root / APPSETS).glob("*.yaml")):
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        if document["kind"] != "ApplicationSet":
            continue
        operations = [
            {"op": "replace", "path": item, "value": PROD_REVISION}
            for item in _revisions(document["spec"], "/spec")
        ]
        target = {
            "group": "argoproj.io",
            "kind": "ApplicationSet",
            "name": document["metadata"]["name"],
        }
        patch = yaml.safe_dump(operations, sort_keys=False)
        patches.append({"target": target, "patch": patch})
    app["spec"]["source"]["targetRevision"] = PROD_REVISION
    return {ROOT_APP: app, "platform/root/prod/kustomization.yaml": patches}


def _load(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Promotion of the platform (off).")
    parser.add_argument("--root", type=Path, default=Path(__file__).parents[1])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("check-record", "decide"):
        command = commands.add_parser(name)
        command.add_argument("--record", type=Path, required=True)
        command.add_argument("--commit", required=True)
        if name == "decide":
            command.add_argument("--promotions", type=Path, required=True)
    commands.add_parser("render")
    return parser


def _reasons(args: argparse.Namespace, now: datetime) -> list[str]:
    record = parse_record(_load(args.record))
    consumers = expected_consumers(args.root)
    if args.command == "check-record":
        return record_problems(record, args.commit, consumers, now)
    promotions = parse_promotions(_load(args.promotions))
    return decide(record, args.commit, consumers, promotions, now)


def main(argv: Sequence[str] | None = None, now: datetime | None = None) -> int:
    """Run one command; exit 1 when the platform must wait."""
    args = _parser().parse_args(argv)
    try:
        if args.command == "render":
            print(yaml.safe_dump(proposal(args.root), sort_keys=False), end="")
            return 0
        reasons = _reasons(args, now or datetime.now(UTC))
    except (PromotionError, OSError, yaml.YAMLError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    for reason in reasons:
        print(f"wait: {reason}")
    if not reasons:
        print("ready")
    return 1 if reasons else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
