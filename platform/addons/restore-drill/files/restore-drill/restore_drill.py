"""Restore drill of the PostgreSQL archive (issues 603 and 604).

``restore`` makes the scratch cluster from the archive and ``verdict`` compares it with
the source and deletes it; both run in the Job
(docs/runbooks/postgres-restore-drill.md).
``check`` compares two clusters that are reachable from here, for a drill by hand.

What is compared comes from collect.sh. A table that did not change while the drill ran
must be the same in the restored cluster, row for row. Of a table that did change, only
the existence is checked. At least one table must have been compared.

Exit codes: 0 every database passed, 1 not, 2 usage. Only the standard library is used,
and neither a password nor a row is printed.

With ``--report`` the verdict also goes to alert-bridge, which writes it into a public
issue (docs/alert-bridge.md). So the report names each database and whether it passed;
how many rows it has, and what is wrong, stays in the log of the Job. The same lines and
the seconds of the restore become the last message of the pod, because the cluster view
shows that and no log (docs/kube-access.md).
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import ssl
import subprocess  # nosec B404 - one fixed script, no shell string
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

TOKEN_DIR = Path("/var/run/secrets/restore-drill")
CLUSTERS = "/apis/postgresql.cnpg.io/v1/namespaces/{}/clusters"
OWNER_LABEL = ("app.kubernetes.io/name", "restore-drill")
# The restore may miss the open WAL segment, which nothing has archived yet.
SEGMENT = 16 * 1024 * 1024
POLL_SECONDS = 5
API_ATTEMPTS = 6
DELETE_SECONDS = 600
SOURCE, RESTORED, SOURCE_AFTER = "source", "restored", "source-after"

Api = Callable[[str, str, Any], tuple[int, dict[str, Any]]]


class DrillError(Exception):
    """A failed drill, with a one-line reason."""


# ---------------------------------------------------------------------- comparison


@dataclass
class State:
    """What collect.sh read from one database."""

    done: bool = False
    smoke: bool = False
    lsn: int = 0
    tables: dict[str, tuple[int, int]] = field(default_factory=dict)
    writes: dict[str, int] = field(default_factory=dict)
    unreadable: list[str] = field(default_factory=list)


def read_state(path: Path) -> State:
    """Parse one file of collect.sh; a missing or cut file is not ``done``."""
    state = State()
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    for line in text.splitlines():
        kind, *rest = line.split("\t")
        if kind == "lsn":
            state.lsn = int(rest[0])
        elif kind == "smoke":
            state.smoke = rest == ["t"]
        elif kind == "table":
            state.tables[rest[0]] = (int(rest[1]), int(rest[2]))
            state.writes[rest[0]] = int(rest[3])
        elif kind == "unreadable":
            state.unreadable.append(rest[0])
    state.done = text.endswith("\ndone\n")
    return state


def restored_problems(state: State) -> list[str]:
    """Return what is wrong with a restored database on its own."""
    if not state.done:
        return ["the restored database cannot be read"]
    problems = [f"no right to read {name}" for name in state.unreadable]
    if not state.smoke:
        problems.append("the smoke query did not give t")
    return problems


def compare_tables(
    before: State, restored: State, after: State
) -> tuple[list[str], int]:
    """Compare each table that has a fixed value, as `compare` returns it."""
    problems = []
    equal = 0
    for name, wanted in before.tables.items():
        found = restored.tables.get(name)
        if found is None and name in after.tables:
            problems.append(f"{name} is missing")
        elif lost_rows(name, before, restored, after):
            problems.append(f"{name} lost more rows than were written meanwhile")
        elif after.tables.get(name) != wanted:
            continue  # it changed during the drill, so there is no fixed value
        elif found == wanted:
            equal += 1
        elif found != (0, 0) and after.writes[name] != before.writes[name]:
            continue  # a row came and went; no reason for an empty copy
        else:
            problems.append(
                f"{name} differs: {found[0] if found else 0} rows, "
                f"the source has {wanted[0]}"
            )
    return problems, equal


def lost_rows(name: str, before: State, restored: State, after: State) -> bool:
    """Return whether a table in use lost rows that no write can explain."""
    nothing = (0, 0)
    kept = min(before.tables[name][0], after.tables.get(name, nothing)[0])
    writes = after.writes.get(name, 0) - before.writes[name]
    return 0 < writes < kept - restored.tables.get(name, nothing)[0]


def compare(before: State, restored: State, after: State) -> tuple[list[str], int]:
    """Return the problems of one database and the number of tables that were equal."""
    problems = restored_problems(restored)
    if not (before.done and after.done):
        problems.append("the source database cannot be read")
    if not (before.done and after.done and restored.done):
        return problems, 0
    behind = before.lsn - restored.lsn
    if behind > SEGMENT:
        problems.append(f"the restored state is {behind} bytes of WAL behind")
    different, equal = compare_tables(before, restored, after)
    problems += different
    emptied = came_back_empty(before, restored, after)
    if equal:  # a queue can be empty for a moment
        for problem in emptied:
            print(f"  note: {problem}; look if that can be right")
        return problems, equal
    return problems + emptied, equal


def came_back_empty(before: State, restored: State, after: State) -> list[str]:
    """Name the tables that changed, had rows all the time and are empty now."""
    return [
        f"{name} came back empty"
        for name, (rows, _) in before.tables.items()
        if rows
        and restored.tables.get(name) == (0, 0)
        and after.tables.get(name, (0, 0)) not in {(0, 0), before.tables[name]}
    ]


def judge(
    work: Path, databases: Sequence[str], alone: bool, lines: list[str] | None = None
) -> bool:
    """Print one line per database, and one per problem; return whether all passed.

    ``lines`` gets what a public report may say.
    """
    lines = [] if lines is None else lines
    passed, checked = True, 0
    for name in databases:
        restored = read_state(work / RESTORED / f"{name}.tsv")
        if alone:
            problems, equal = restored_problems(restored), len(restored.tables)
        else:
            before = read_state(work / SOURCE / f"{name}.tsv")
            after = read_state(work / SOURCE_AFTER / f"{name}.tsv")
            problems, equal = compare(before, restored, after)
        rows = sum(count for count, _ in restored.tables.values())
        lines.append(f"{'FAIL' if problems else 'PASS'} {name}")
        print(
            f"{'FAIL' if problems else 'PASS'} {name}: {len(restored.tables)} tables, "
            f"{rows} rows, {equal} {'read' if alone else 'equal to the source'}"
        )
        for problem in problems:
            print(f"  {problem}")
        if restored.tables and not equal:
            print("  note: every table changed meanwhile, so no content was compared")
        passed, checked = passed and not problems, checked + equal
    if checked == 0:
        print("FAIL no table was checked, so the drill proves nothing")
        lines.append("FAIL no table was checked")
    return passed and checked > 0


# -------------------------------------------------------------------- the cluster


def cluster_api() -> Api:
    """Return a client of the Kubernetes API with the token of the pod."""
    context = ssl.create_default_context(cafile=str(TOKEN_DIR / "ca.crt"))
    server = f"https://{os.environ['KUBERNETES_SERVICE_HOST']}"

    def call(method: str, path: str, body: Any) -> tuple[int, dict[str, Any]]:
        token = (TOKEN_DIR / "token").read_text(encoding="utf-8")
        request = urllib.request.Request(  # noqa: S310  # nosec B310 - https only
            server + path,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
        )
        for _ in range(API_ATTEMPTS):
            try:
                with urllib.request.urlopen(  # noqa: S310  # nosec B310
                    request, timeout=30, context=context
                ) as response:
                    return response.status, json.load(response)
            except urllib.error.HTTPError as error:
                return error.code, {}
            except (OSError, ValueError, http.client.HTTPException):
                # The network policy opens for a new pod only after some seconds.
                time.sleep(POLL_SECONDS)
        return 0, {}

    return call


@dataclass(frozen=True)
class Drill:
    """The effects of a drill in the cluster; the tests inject fakes."""

    api: Api
    now: Callable[[], float]
    sleep: Callable[[float], None]


def remove(drill: Drill, path: str) -> None:
    """Delete the scratch cluster and wait until its volume is gone too."""
    status, found = drill.api("GET", path, None)
    if status == 404:
        return
    labels = found.get("metadata", {}).get("labels", {})
    if labels.get(OWNER_LABEL[0]) != OWNER_LABEL[1]:
        raise DrillError(f"cannot remove {path}: status {status}, or not of the drill")
    deadline = drill.now() + DELETE_SECONDS
    body = {"propagationPolicy": "Foreground"}
    drill.api("DELETE", path, body)
    while drill.api("GET", path, None)[0] != 404:
        if drill.now() >= deadline:
            raise DrillError("the scratch cluster is still there; delete it by hand")
        drill.sleep(POLL_SECONDS)


def restore(drill: Drill, cluster: dict[str, Any], args: argparse.Namespace) -> int:
    """Create the scratch cluster; return the seconds until it is ready."""
    metadata = cluster["metadata"]
    base = CLUSTERS.format(metadata["namespace"])
    path = f"{base}/{metadata['name']}"
    remove(drill, path)
    if args.age_hours:
        moment = datetime.fromtimestamp(drill.now(), UTC)
        target = moment - timedelta(hours=args.age_hours)
        cluster["spec"]["bootstrap"]["recovery"]["recoveryTarget"] = {
            "targetTime": target.strftime("%Y-%m-%d %H:%M:%S+00")
        }
    else:
        drill.sleep(args.settle_seconds)
    # The scratch cluster goes with this pod: at once when the Job runs out of time, and
    # for a pod that was evicted or crashed when the Job itself is deleted a day later.
    metadata["ownerReferences"] = [
        {
            "apiVersion": "v1",
            "kind": "Pod",
            "name": os.environ["POD_NAME"],
            "uid": os.environ["POD_UID"],
        }
    ]
    started = drill.now()
    status, _ = drill.api("POST", base, cluster)
    if status != 201:
        raise DrillError(f"the scratch cluster was refused (status {status})")
    phase = ""
    while drill.now() < started + args.minutes * 60:
        state = drill.api("GET", path, None)[1].get("status", {})
        phase = state.get("phase", phase)
        ready = [c for c in state.get("conditions", []) if c.get("type") == "Ready"]
        if ready and ready[0].get("status") == "True":
            return round(drill.now() - started)
        drill.sleep(POLL_SECONDS)
    raise DrillError(f"no restored cluster after {args.minutes} minutes: {phase}")


def run_restore(drill: Drill, args: argparse.Namespace) -> bool:
    """Restore, and leave the result for ``verdict``, which must always run."""
    cluster = json.loads(args.cluster.read_text(encoding="utf-8"))
    try:
        result = {"seconds": restore(drill, cluster, args)}
    except DrillError as error:
        result = {"error": str(error)}
    except Exception as error:  # noqa: BLE001 - else nothing deletes the scratch cluster
        result = {"error": f"the restore step broke ({type(error).__name__})"}
    (args.work / "restore.json").write_text(json.dumps(result), encoding="utf-8")
    print(f"restore: {result}")
    return True


def send(drill: Drill, address: str, report: dict[str, Any]) -> None:
    """Send the report to alert-bridge. A lost one never changes the verdict.

    The alert RestoreDrillMissing tells about a report that did not arrive.
    """
    request = urllib.request.Request(  # noqa: S310  # nosec B310 - from the chart
        address, data=json.dumps(report).encode(), method="POST"
    )
    for _ in range(API_ATTEMPTS):
        try:
            with urllib.request.urlopen(request, timeout=90):  # noqa: S310  # nosec B310
                print("the report was sent")
                return
        except OSError as error:
            reason = type(error).__name__
            drill.sleep(POLL_SECONDS)
    print(f"note: the report was not sent ({reason})")


def leave(path: Path, text: str) -> None:
    """Write the last message of the container. Without it the verdict still counts."""
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as error:
        print(f"note: the message was not written ({type(error).__name__})")


def run_verdict(drill: Drill, args: argparse.Namespace) -> bool:
    """Judge the drill, delete the scratch cluster and return whether it passed."""
    result = json.loads((args.work / "restore.json").read_text(encoding="utf-8"))
    lines: list[str] = []
    if "error" in result:
        print(f"FAIL {result['error']}")
        lines.append("FAIL the restore")
        passed = False
    else:
        print(f"restored in {result['seconds']} seconds")
        passed = judge(args.work, args.databases, args.alone, lines)
    metadata = json.loads(args.cluster.read_text(encoding="utf-8"))["metadata"]
    try:
        remove(drill, f"{CLUSTERS.format(metadata['namespace'])}/{metadata['name']}")
    except DrillError as error:
        print(f"FAIL {error}")
        lines.append("FAIL the removal of the scratch cluster")
        passed = False
    if args.report:
        report = {"drill": args.drill, "passed": passed, "lines": lines}
        if "seconds" in result:
            report["seconds"] = result["seconds"]
        send(drill, args.report, report)
    end = "restore drill passed" if passed else "restore drill FAILED"
    if args.message:
        first = result.get("error") or f"restored in {result['seconds']} seconds"
        leave(args.message, "\n".join([first, *lines, end]))
    print(end)
    return passed


def run_check(args: argparse.Namespace) -> bool:
    """Read both clusters with collect.sh and compare them."""
    script = Path(__file__).with_name("collect.sh")
    with tempfile.TemporaryDirectory() as work:
        for label, server in (
            (SOURCE, args.source),
            (RESTORED, args.restored),
            (SOURCE_AFTER, args.source),
        ):
            subprocess.run(  # noqa: S603  # nosec B603 B607 - fixed script
                ["/bin/sh", str(script), label, server, *args.databases],
                env={**os.environ, "WORK": work, "LOGINS": str(args.logins)},
                check=False,
            )
        return judge(Path(work), args.databases, alone=False)


def build_parser() -> argparse.ArgumentParser:
    """Return the command line."""
    parser = argparse.ArgumentParser(prog="restore_drill.py")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("restore", "verdict"):
        item = commands.add_parser(name, help="used by the Job")
        item.add_argument("--work", type=Path, required=True)
        item.add_argument("--cluster", type=Path, required=True)
    item.add_argument("--alone", action="store_true", help="there is no source")
    item.add_argument("--report", default="", help="address of alert-bridge")
    item.add_argument("--message", type=Path, help="file of the last message")
    item.add_argument("--drill", default="", help="the name in the report")
    item.add_argument("databases", nargs="+")
    item = commands.choices["restore"]
    item.add_argument("--age-hours", type=int, default=0)
    item.add_argument("--settle-seconds", type=int, required=True)
    item.add_argument("--minutes", type=int, required=True)
    item = commands.add_parser("check", help="compare two clusters by hand")
    item.add_argument("--source", required=True, help="host:port")
    item.add_argument("--restored", required=True, help="host:port")
    item.add_argument("--logins", type=Path, required=True)
    item.add_argument("databases", nargs="+")
    return parser


def main(argv: Sequence[str] | None = None, drill: Drill | None = None) -> int:
    """Run the command line."""
    args = build_parser().parse_args(argv)
    if args.command == "check":
        return 0 if run_check(args) else 1
    drill = drill or Drill(cluster_api(), time.time, time.sleep)
    run = run_restore if args.command == "restore" else run_verdict
    return 0 if run(drill, args) else 1


if __name__ == "__main__":
    sys.exit(main())
