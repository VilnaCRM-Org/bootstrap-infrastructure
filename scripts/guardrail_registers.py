"""Check the registers under ``docs/registers`` (epic E36, S36.35, S36.36, S36.39).

- ``owners.json``: who answers for each layer, add-on and tenant team;
- ``secret-rotation.json``: the cadence and the next date of each secret, never a value;
- ``security-controls.json``: each security control with the check that proves it.

``check`` runs on every pull request, ``compare`` refuses a control that a pull request
deletes, and ``expiry`` fails at least 30 days before a date. Standard library only.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

REGISTERS = "docs/registers"
OWNERS = f"{REGISTERS}/owners.json"
SECRETS = f"{REGISTERS}/secret-rotation.json"
CONTROLS = f"{REGISTERS}/security-controls.json"
CLUSTER_SECRETS = "pulumi/clusters/cluster-secrets.json"
LAYERS = frozenset({"k3s", "edge", "databases", "kafka"})
# The check runs weekly, so the first alert comes 31 to 37 days before the date.
NOTICE_DAYS = 37
WEEK = 7
# GitHub makes this token for each job and it ends with the job.
JOB_TOKEN = "GITHUB_TOKEN"  # nosec B105 - a name, not a value
SECRET_KEYS = {"name", "class", "owner", "lastRotated", "rotateBy"}
_SECRET = re.compile(r"secrets(?:\.|\[')([A-Za-z_][A-Za-z0-9_]*)")
_TEAM = re.compile(r"^  team: *[\"']?([a-z0-9-]+)", re.MULTILINE)
_ADR = re.compile(r"(?P<file>[\w./-]+\.md)#(?P<adr>ADR-\d+)")


def _load(root: Path, name: str) -> dict[str, Any]:
    return json.loads((root / name).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------- owners


def _unowned(kind: str, wanted: set[str], have: Mapping[str, str]) -> Iterator[str]:
    for name in sorted(wanted - set(have)):
        yield f"{OWNERS}: {kind} {name} has no owner"
    for name in sorted(set(have) - wanted):
        yield f"{OWNERS}: {kind} {name} does not exist"


def layer_owners(owners: Mapping[str, Any]) -> dict[str, str]:
    """Return the owner of each layer that has one."""
    layers = owners["layers"].items()
    return {name: item["owner"] for name, item in layers if item.get("owner")}


def owner_problems(root: Path) -> Iterator[str]:
    """Yield each layer, add-on or team without an owner, and each unknown one."""
    data = _load(root, OWNERS)
    addons = {path.name for path in (root / "platform/addons").iterdir()}
    teams = {
        team
        for path in (root / "platform/tenancy/tenants").glob("*.yaml")
        for team in _TEAM.findall(path.read_text(encoding="utf-8"))
    }
    layers = layer_owners(data)
    yield from _unowned("layer", set(LAYERS), layers)
    yield from _unowned("add-on", addons, data["addons"])
    known = data["owners"]
    for name in sorted({*layers.values(), *data["addons"].values(), *teams}):
        if not known.get(name, {}).get("github"):
            yield f"{OWNERS}: {name} is no owner with a GitHub account"
    for name, layer in sorted(data["layers"].items()):
        if bool(layer.get("workflows")) == bool(layer.get("notLive")):
            yield f"{OWNERS}: layer {name} needs either workflows or notLive"
        for workflow in layer.get("workflows", []):
            if not (root / ".github/workflows" / workflow).is_file():
                yield f"{OWNERS}: layer {name}: {workflow} does not exist"


# --------------------------------------------------------------------- secrets


def used_secrets(root: Path) -> set[str]:
    """Return the names that a workflow, a local action or the clusters use.

    ``clusterOnly`` of the register names what exists only in a cluster or in
    ``qa-hooks``.
    """
    names = {item["name"] for item in _load(root, CLUSTER_SECRETS)["secrets"]}
    names |= set(_load(root, SECRETS).get("clusterOnly", []))
    for pattern in ("*.yml", "*.yaml"):
        for path in (root / ".github").rglob(pattern):
            names |= set(_SECRET.findall(path.read_text(encoding="utf-8")))
    return names - {JOB_TOKEN}


def _date(value: Any) -> dt.date | None:
    try:
        return dt.date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _entry_problem(
    entry: Mapping[str, Any], data: Mapping[str, Any], today: dt.date
) -> str | None:
    """Why the dates of one secret are wrong."""
    kind = data["classes"].get(entry["class"])
    if kind is None:
        return f"unknown class {entry['class']}"
    cadence, due = kind["cadenceDays"], _date(entry["rotateBy"])
    if cadence is None:
        return None if entry["rotateBy"] is None else "this class has no rotateBy"
    if due is None:
        return "no recorded expiry: rotateBy needs a date"
    start = dt.date.fromisoformat(data["startedOn"])
    if entry["lastRotated"] is not None:
        last = _date(entry["lastRotated"])
        if last is None or last > today:
            return "lastRotated is not a date up to today"
        start = last
    if due > start + dt.timedelta(days=cadence):
        return f"rotateBy is later than {cadence} days after {start}"
    return None


def _notice(kind: Mapping[str, Any]) -> int:
    return kind.get("noticeDays", NOTICE_DAYS)


def _class_problems(classes: Mapping[str, Mapping[str, Any]]) -> Iterator[str]:
    """Yield each class whose secrets would always, or never in time, be due."""
    for name, kind in classes.items():
        cadence = kind["cadenceDays"]
        if cadence is not None and not WEEK <= _notice(kind) < cadence:
            wanted = f"from {WEEK} to {cadence - 1}"
            yield f"{SECRETS}: class {name}: noticeDays is not {wanted}"


def rotation_problems(root: Path, today: dt.date) -> Iterator[str]:
    """Yield each secret without an entry or without a valid date."""
    data = _load(root, SECRETS)
    yield from _class_problems(data["classes"])
    names = [entry.get("name") for entry in data["rotations"]]
    for name in sorted(used_secrets(root) - set(names)):
        yield f"{SECRETS}: {name} is used and has no entry"
    for name in sorted(set(names) - used_secrets(root)):
        yield f"{SECRETS}: {name} is used nowhere"
    if len(names) != len(set(names)):
        yield f"{SECRETS}: a name is listed twice"
    owners = _load(root, OWNERS)["owners"]
    for entry in data["rotations"]:
        # Exact keys: there is no field in which a value could be recorded.
        if set(entry) != SECRET_KEYS:
            yield f"{SECRETS}: {entry.get('name')} needs exactly {sorted(SECRET_KEYS)}"
            continue
        problem = _entry_problem(entry, data, today)
        if entry["owner"] not in owners:
            problem = f"unknown owner {entry['owner']}"
        if problem:
            yield f"{SECRETS}: {entry['name']}: {problem}"


def due_rotations(root: Path, today: dt.date) -> list[str]:
    """Return a line for each secret that is due within the notice period."""
    data, lines = _load(root, SECRETS), []
    for entry in data["rotations"]:
        due = _date(entry["rotateBy"])
        notice = dt.timedelta(days=_notice(data["classes"][entry["class"]]))
        if due is not None and due <= today + notice:
            state = "is overdue since" if due < today else "is due on"
            lines.append(f"{entry['name']} ({entry['owner']}) {state} {due}")
    return sorted(lines)


# -------------------------------------------------------------------- controls


def _evidence_problems(root: Path, control: Mapping[str, Any]) -> Iterator[str]:
    if not control.get("evidence"):
        yield "has no evidence"
    for item in control.get("evidence", []):
        path = root / item["file"]
        if not item["contains"].strip():
            yield f"{item['file']}: contains is empty"
        if not path.is_file():
            yield f"{item['file']} does not exist"
        elif item["contains"] not in path.read_text(encoding="utf-8"):
            yield f"{item['file']} no longer contains {item['contains']!r}"


def _retired_problems(root: Path, control: Mapping[str, Any]) -> Iterator[str]:
    match = _ADR.fullmatch(str(control.get("adr", "")))
    path = root / match["file"] if match else None
    if match is None or path is None or not path.is_file():
        yield "a retired control needs an ADR link such as docs/adr.md#ADR-1"
    elif not re.search(rf"\b{match['adr']}\b", path.read_text(encoding="utf-8")):
        yield f"{match['file']} has no {match['adr']}"


def control_problems(root: Path) -> Iterator[str]:
    """Yield each control whose evidence is gone, or that was retired without an ADR."""
    controls = _load(root, CONTROLS)["controls"]
    wanted = [f"SB-{number:03d}" for number in range(1, len(controls) + 1)]
    if [control["id"] for control in controls] != wanted:
        yield f"{CONTROLS}: the ids must run from SB-001 without a gap"
    checks = {"active": _evidence_problems, "retired": _retired_problems}
    for control in controls:
        find = checks.get(control["status"])
        found = find(root, control) if find else ["status is active or retired"]
        for problem in found:
            yield f"{CONTROLS}: {control['id']}: {problem}"


def removed_controls(root: Path, base: Path) -> list[str]:
    """Return the controls of the base that the pull request deletes or reuses."""
    if not (base / CONTROLS).is_file():
        return []
    head = {item["id"]: item["title"] for item in _load(root, CONTROLS)["controls"]}
    hint = 'keep the entry, set "retired" and link the ADR'
    return [
        f"{CONTROLS}: {item['id']} ({item['title']}) is gone: {hint}"
        for item in _load(base, CONTROLS)["controls"]
        if head.get(item["id"]) != item["title"]
    ]


# ------------------------------------------------------------------------- CLI


def problems(root: Path, today: dt.date) -> list[str]:
    """Return every problem of the three registers."""
    rotations = rotation_problems(root, today)
    return [*owner_problems(root), *rotations, *control_problems(root)]


def main(argv: Sequence[str] | None = None, *, today: dt.date | None = None) -> int:
    """Run the CLI; 1 when something was found."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("command", choices=("check", "compare", "expiry"))
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--base-root", type=Path)
    args = parser.parse_args(argv)
    today = today or dt.datetime.now(dt.timezone.utc).date()
    if args.command == "check":
        found = problems(args.root, today)
    elif args.command == "expiry":
        found = due_rotations(args.root, today)
    elif args.base_root is None:
        parser.error("compare needs --base-root")
    else:
        found = removed_controls(args.root, args.base_root)
    for line in found:
        print(line)
    return 1 if found else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
