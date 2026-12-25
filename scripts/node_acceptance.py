"""Commands and verdict of the first-week acceptance tests (issue 758, S38.10).

``commands`` prints the fixed commands that measure one server; it runs nothing.
``check`` reads the files that these commands wrote, compares them with ``LIMITS`` and
writes the record as Markdown. A result that is missing or cannot be read counts as a
failed test. The runbook is docs/runbooks/first-week-acceptance.md.

Exit codes: 0 every test passed, 1 a test failed or is missing, 2 usage.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# The shell image of docs/runbooks/k3s-upgrade.md. fio comes from the signed Alpine
# package, because no maintained image of the fio project exists.
SHELL_IMAGE = (
    "docker.io/library/python:3.14.10-alpine3.24"
    "@sha256:5862d971d1f0ae26b258cefa4e893556b1d3aba81bd2ff30888704ad378bab67"
)
FIO_PACKAGE = "fio=3.41-r0"
# The PostgreSQL image of the databases add-on (pull request 905).
POSTGRES_IMAGE = (
    "ghcr.io/cloudnative-pg/postgresql:19.0-202612070809-minimal-trixie"
    "@sha256:e0e62f175db53e4aa6b019b83c3999bb3db6ff04feb9325b7e311b59873c0c23"
)
PG_TEST_FSYNC = "/usr/lib/postgresql/19/bin/pg_test_fsync"
# /var/tmp of the server is on the same disk as etcd and the volumes.
WORK = "/host/var/tmp"
FIO = (
    f"apk add -q --no-cache {FIO_PACKAGE} >&2 && timeout 60 fio --name=vilna "
    f"--filename={WORK}/vilna-fio.tmp --rw=write --bs=8k --size=256m --fdatasync=1 "
    f"--ioengine=sync --runtime=30 --output-format=json; rm -f {WORK}/vilna-fio.tmp"
)
STEAL_QUERY = (
    'avg by (node) (rate(node_cpu_seconds_total{namespace="observability",'
    'mode="steal"}[5m]))'
)

STEP_SECONDS = 300
SUSTAINED = 3  # samples in a row: 15 minutes, as in the alert NodeCpuSteal
STEAL_DAYS = 3
STEAL_COVERAGE = 0.9
STEAL_MAX = 0.05  # strategy 10.6, test 2
# Proposals: 10.6 leaves the numbers of test 1 to a spike that was never run. These are
# the recommendation of etcd (fsync p99 below 10 ms, 500 sequential IOPS under load).
FSYNC_P99_MS = 10.0
SYNC_IOPS = 500.0
NODE_LOSS_SECONDS = 300  # NFR-39
K6_PROFILES = ("smoke", "average", "stress")  # strategy 10.6, test 3
NODE = re.compile(r"[a-z][a-z0-9-]{0,39}")
FDATASYNC = re.compile(r"(?m)^\s+fdatasync\s+([0-9.]+) ops/sec")


class ResultError(ValueError):
    """A result that is missing or not readable; the message is fixed text."""


@dataclass(frozen=True)
class Row:
    """One line of the record."""

    test: str
    subject: str
    measured: str
    limit: str
    passed: bool


def commands(node: str) -> str:
    """Return the commands that measure one server, ready to paste."""
    debug = f"kubectl debug node/{node} --profile=sysadmin --quiet -i --image="
    return "\n".join(
        [
            f"# Disk of {node}, up to 60 seconds, writes at most 256 MiB",
            f"{debug}{SHELL_IMAGE} -- sh -c '{FIO}' > fio-{node}.json",
            f"# Disk of {node} for PostgreSQL, about 40 seconds, one 16 MiB file",
            f"{debug}{POSTGRES_IMAGE} -- timeout 120 {PG_TEST_FSYNC} -s 2 "
            f"-f {WORK}/vilna-fsync.tmp > fsync-{node}.txt",
            "",
        ]
    )


def steal_command(cluster: str) -> str:
    """Return the command that saves the steal samples of one cluster."""
    return (
        f"# CPU steal of all servers of {cluster}, last {STEAL_DAYS} days, reads only\n"
        "curl -fsS http://127.0.0.1:8428/api/v1/query_range "
        f"--data-urlencode 'query={STEAL_QUERY}' "
        f"-d start=-{STEAL_DAYS}d -d step={STEP_SECONDS} > steal-{cluster}.json\n"
    )


def _load(path: Path) -> Any:
    """Return the JSON of a result file."""
    return json.loads(path.read_text(encoding="utf-8"))


def _number(value: Any) -> float:
    """Return a finite, positive or zero number; ``ResultError`` for the rest."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ResultError("not a number")
    if not math.isfinite(value) or value < 0:
        raise ResultError("not a usable number")
    return float(value)


def fio_rows(directory: Path, node: str) -> Iterator[Row]:
    """Judge the sync latency and the sync IOPS that fio measured on one server."""
    (job,) = _load(directory / f"fio-{node}.json")["jobs"]
    if job["error"] != 0:
        raise ResultError("fio reports an error")
    latency = _number(job["sync"]["lat_ns"]["percentile"]["99.000000"]) / 1e6
    iops = _number(job["write"]["iops"])
    if not (latency and iops):
        raise ResultError("fio measured nothing")
    yield Row(
        "fio, sync latency p99",
        node,
        f"{latency:.2f} ms",
        f"below {FSYNC_P99_MS:g} ms (proposal)",
        latency < FSYNC_P99_MS,
    )
    yield Row(
        "fio, sync writes",
        node,
        f"{iops:.0f} a second",
        f"at least {SYNC_IOPS:g} (proposal)",
        iops >= SYNC_IOPS,
    )


def fsync_rows(directory: Path, node: str) -> Iterator[Row]:
    """Judge ``fdatasync`` of one 8 kB write, the default of PostgreSQL on Linux."""
    text = (directory / f"fsync-{node}.txt").read_text(encoding="utf-8")
    found = FDATASYNC.search(text)
    if found is None:
        raise ResultError("no fdatasync line")
    rate = float(found.group(1))
    yield Row(
        "pg_test_fsync, fdatasync",
        node,
        f"{rate:.0f} a second",
        f"at least {SYNC_IOPS:g} (proposal)",
        rate >= SYNC_IOPS,
    )


def steal_series(directory: Path) -> dict[str, list[tuple[float, float]]]:
    """Return the steal samples of every server in every steal file."""
    series: dict[str, list[tuple[float, float]]] = {}
    for path in sorted(directory.glob("steal-*.json")):
        document = _load(path)
        if document["status"] != "success" or document.get("isPartial") is True:
            raise ResultError(f"{path.name} is no complete answer")
        for item in document["data"]["result"]:
            samples = [(float(at), float(value)) for at, value in item["values"]]
            series.setdefault(item["metric"]["node"], []).extend(samples)
    return series


def longest_run(samples: Sequence[tuple[float, float]]) -> int:
    """Return the most samples in a row, without a gap, that reach the limit."""
    longest = run = 0
    before = -math.inf
    for at, value in samples:
        if not value < STEAL_MAX:  # NaN counts as over the limit
            run = run + 1 if at - before <= STEP_SECONDS else 1
        else:
            run = 0
        longest, before = max(longest, run), at
    return longest


def steal_rows(directory: Path, node: str) -> Iterator[Row]:
    """Judge three days of CPU steal of one server."""
    samples = dict(steal_series(directory).get(node, []))
    wanted = STEAL_DAYS * 86400 / STEP_SECONDS
    if len(samples) < wanted * STEAL_COVERAGE:
        raise ResultError(f"{len(samples)} of {wanted:.0f} samples of three days")
    run = longest_run(sorted(samples.items()))
    minutes = run * STEP_SECONDS // 60
    yield Row(
        "CPU steal, 3 days",
        node,
        f"highest {max(samples.values()):.1%}, {minutes} minutes over the limit",
        f"not {STEAL_MAX:.0%} or more for {SUSTAINED * STEP_SECONDS // 60} minutes",
        run < SUSTAINED,
    )


def _threshold_passed(value: Any) -> bool:
    """Return the verdict of one k6 threshold in either summary format.

    ``--summary-export`` writes ``true`` for a threshold that was crossed;
    ``handleSummary`` writes ``{"ok": true}`` for one that held.
    """
    if isinstance(value, dict):
        return value["ok"] is True
    return value is False


def k6_rows(directory: Path, profile: str) -> Iterator[Row]:
    """Judge one k6 profile by the thresholds that its service set."""
    metrics = _load(directory / f"k6-{profile}.json")["metrics"]
    verdicts = {
        f"{name} {rule}": _threshold_passed(value)
        for name, metric in metrics.items()
        for rule, value in metric.get("thresholds", {}).items()
    }
    if not any(name.startswith("http_req_duration") for name in verdicts):
        raise ResultError("no threshold for the latency")
    crossed = [name for name, held in verdicts.items() if not held]
    yield Row(
        f"k6, {profile}",
        "test",
        ", ".join(crossed) or f"{len(verdicts)} thresholds held",
        "every threshold of the service",
        not crossed,
    )


def node_loss_rows(directory: Path, node: str) -> Iterator[Row]:
    """Judge the drill in which one prod server was stopped."""
    drill = _load(directory / "drills.json")["nodeLoss"][node]
    seconds, lost = _number(drill["seconds"]), _number(drill["lostWrites"])
    yield Row(
        "Node loss",
        node,
        f"{seconds:.0f} s, {lost:.0f} lost writes",
        f"at most {NODE_LOSS_SECONDS} s and no lost write (NFR-39)",
        seconds <= NODE_LOSS_SECONDS and lost == 0,
    )


def restore_rows(directory: Path, subject: str) -> Iterator[Row]:
    """Judge the full restore onto the test server; its time is only recorded."""
    drill = _load(directory / "drills.json")["restore"]
    minutes = _number(drill["seconds"]) / 60
    equal = drill["checksumsEqual"] is True
    yield Row(
        "Full restore from R2",
        subject,
        f"{minutes:.0f} minutes, checksums {'equal' if equal else 'NOT equal'}",
        "checksums equal, time recorded",
        equal and minutes > 0,
    )


Judge = Callable[[Path, str], Iterator[Row]]


def _judged(name: str, judge: Judge, directory: Path, subject: str) -> list[Row]:
    """Run one judge; a result it cannot read becomes a failed row."""
    try:
        return list(judge(directory, subject))
    except FileNotFoundError as error:
        reason = f"not run: no {Path(error.filename).name}"
    except (OSError, LookupError, TypeError, AttributeError, ValueError) as error:
        fixed = str(error) if isinstance(error, ResultError) else type(error).__name__
        reason = f"not readable: {fixed}"
    return [Row(name, subject, reason, "a result", False)]


def evaluate(directory: Path, prod: Sequence[str], test: str) -> list[Row]:
    """Return the rows of all five tests of strategy 10.6."""
    rows: list[Row] = []
    for node in (*prod, test):
        rows += _judged("fio", fio_rows, directory, node)
        rows += _judged("pg_test_fsync", fsync_rows, directory, node)
        rows += _judged("CPU steal", steal_rows, directory, node)
    for profile in K6_PROFILES:
        rows += _judged(f"k6, {profile}", k6_rows, directory, profile)
    for node in prod:
        rows += _judged("Node loss", node_loss_rows, directory, node)
    return rows + _judged("Full restore from R2", restore_rows, directory, test)


def record(rows: Sequence[Row], day: str) -> str:
    """Return the record as Markdown."""
    failed = sum(not row.passed for row in rows)
    verdict = (
        f"**{failed} of {len(rows)} checks failed: stay on the monthly term** and open "
        "a plan change (a bigger plan, another region or another provider)."
        if failed
        else "**All checks passed.** The owner may sign the 12-month term."
    )
    lines = [f"# First-week acceptance, {day}", "", verdict, ""]
    lines += ["| Test | Where | Measured | Limit | Result |"]
    lines += ["| --- | --- | --- | --- | --- |"]
    for row in rows:
        cells = (row.test, row.subject, row.measured, row.limit)
        shown = " | ".join(cell.replace("|", "\\|") for cell in cells)
        lines.append(f"| {shown} | {'passed' if row.passed else '**failed**'} |")
    return "\n".join([*lines, ""])


def _node(value: str) -> str:
    """Return a server name that is safe in a command and in a file name."""
    if not NODE.fullmatch(value):
        raise argparse.ArgumentTypeError(f"{value!r} is no server name")
    return value


def parse(argv: Sequence[str] | None) -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    show = sub.add_parser("commands", help="print the commands, run nothing")
    target = show.add_mutually_exclusive_group(required=True)
    target.add_argument("--node", type=_node, help="disk commands of one server")
    target.add_argument("--steal", choices=("test", "prod"), help="steal samples")
    check = sub.add_parser("check", help="judge the results and write the record")
    check.add_argument("directory", type=Path)
    check.add_argument(
        "--prod", type=_node, nargs="+", default=["main-1", "main-2", "main-3"]
    )
    check.add_argument("--test", type=_node, default="rehearsal-1")
    check.add_argument("--output", type=Path, help="also write the record here")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Command line entry point."""
    args = parse(argv)
    if args.command == "commands":
        text = commands(args.node) if args.node else steal_command(args.steal)
        print(text, end="")
        return 0
    if not args.directory.is_dir():
        print(f"{args.directory} is no directory", file=sys.stderr)
        return 2
    rows = evaluate(args.directory, args.prod, args.test)
    text = record(rows, datetime.now(UTC).strftime("%Y-%m-%d"))
    print(text, end="")
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    return 0 if all(row.passed for row in rows) else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
