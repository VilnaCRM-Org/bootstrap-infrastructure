"""Drift and idempotence helpers for the Contabo cluster stacks (issues 707, 770).

Pure file-in, file-out logic for ``contabo-drift.yml`` and the idempotence job
of ``contabo-pulumi.yml``. Nothing here reads a credential, calls Contabo or
Pulumi, or prints a property value: reports hold resource identifiers and
property *names* only.

Subcommands (exit 0 clean, 1 findings, 2 refused input):

* ``matrix`` prints the nightly job matrix built from
  ``contabo_stack.ENVIRONMENT_STACKS``, the one environment-to-stack map.
* ``analyse`` turns ``pulumi preview --refresh --json`` output into a report.
  Any step other than ``same`` is a change; a ``refresh`` step counts only
  when its old and new state differ.
* ``issue-body`` renders a report (or a gap finding) as escaped Markdown.
* ``gap`` checks the previous scheduled run of the nightly workflow.
* ``prod-block`` refuses a prod ``up`` while a test-drift issue is open.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, cast

import contabo_preapply_guard as guard
import contabo_stack as stack

EXIT_OK = stack.EXIT_OK
EXIT_FINDINGS = stack.EXIT_FINDINGS
EXIT_REFUSED = stack.EXIT_REFUSED

DESCRIPTION = "Drift and idempotence helpers for the Contabo cluster stacks."

STATUS_CLEAN = "clean"
STATUS_DRIFT = "drift"
STATUS_FAILED = "failed"
STATUSES = (STATUS_CLEAN, STATUS_DRIFT, STATUS_FAILED)

OP_SAME = "same"
OP_REFRESH = "refresh"
UNKNOWN_OP = "unknown"
UNKNOWN_TYPE = "<unknown type>"

# Label that blocks a prod ``up`` (FR-5); the nightly workflow applies it.
TEST_DRIFT_LABEL = "contabo-drift-test"
# Scheduled-run conclusions that mean the check did not really run (FR-7).
# ``timed_out`` and ``failure`` are left out on purpose: the drift issue
# already covers a run that started and failed.
GAP_CONCLUSIONS = frozenset({"cancelled", "skipped", "startup_failure", "stale"})
DEFAULT_MAX_GAP_HOURS = 26.0
SECONDS_PER_HOUR = 3600
MAX_TABLE_ROWS = 200

_ABSENT = object()


class DriftError(ValueError):
    """Raised when an input is missing or malformed."""


# ------------------------------------------------------------------------ matrix


def build_matrix() -> dict[str, list[dict[str, str]]]:
    """Return the job matrix of the scope map, one leg per environment."""
    return {
        "include": [
            {"environment": environment, "stack": stack_name}
            for environment, stack_name in stack.ENVIRONMENT_STACKS.items()
        ]
    }


# ----------------------------------------------------------------------- analyse


def _section(state: object, name: str) -> Mapping[str, Any]:
    """Return the ``inputs`` or ``outputs`` mapping of a state, or empty."""
    if isinstance(state, Mapping):
        value = cast("Mapping[str, Any]", state).get(name)
        if isinstance(value, Mapping):
            return cast("Mapping[str, Any]", value)
    return {}


def refresh_properties(step: Mapping[str, Any]) -> list[str]:
    """Return the top-level names whose old and new inputs or outputs differ.

    A resource that appears or vanishes during the refresh is a change even
    when it carries no property, so a missing side is reported by its names.
    """
    old = step.get("oldState")
    new = step.get("newState")
    names: set[str] = set()
    for section in ("inputs", "outputs"):
        before = _section(old, section)
        after = _section(new, section)
        for key in before.keys() | after.keys():
            if before.get(key, _ABSENT) != after.get(key, _ABSENT):
                names.add(str(key))
    return sorted(names)


def _step_op(step: Mapping[str, Any]) -> str:
    """Return the operation of a preview step as text."""
    op = step.get("op")
    return op if isinstance(op, str) and op else UNKNOWN_OP


def step_change(step: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return the change record of one preview step, or None for no change."""
    op = _step_op(step)
    if op == OP_SAME:
        return None
    if op == OP_REFRESH:
        properties = refresh_properties(step)
        old_present = isinstance(step.get("oldState"), Mapping)
        new_present = isinstance(step.get("newState"), Mapping)
        if not properties and old_present == new_present:
            return None
    else:
        properties = sorted(guard.changed_properties(step))
    return {
        "urn": guard.step_urn(step),
        "type": str(guard.step_state(step).get("type") or UNKNOWN_TYPE),
        "op": op,
        "properties": properties,
    }


def collect_changes(document: object) -> list[dict[str, Any]]:
    """Return the sorted change records of a ``pulumi preview --json`` document."""
    changes = [
        change
        for change in (step_change(step) for step in guard.preview_steps(document))
        if change is not None
    ]
    return sorted(changes, key=lambda item: (item["urn"], item["op"], item["type"]))


def build_report(
    environment: str,
    document: object | None,
    pulumi_status: int,
) -> dict[str, Any]:
    """Build the report; ``document`` is None when the preview was unreadable.

    ``failed`` means the check could not prove the stack matches its code:
    the preview is unreadable, or Pulumi exited non-zero with no change that
    explains it.
    """
    changes = [] if document is None else collect_changes(document)
    if changes:
        status = STATUS_DRIFT
    elif document is None or pulumi_status != 0:
        status = STATUS_FAILED
    else:
        status = STATUS_CLEAN
    return {
        "environment": environment,
        "stack": stack.ENVIRONMENT_STACKS[environment],
        "status": status,
        "changes": changes,
        "pulumi_status": pulumi_status,
    }


def _write_json(path: Path, document: object) -> None:
    """Write a deterministic JSON document with a trailing newline."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def _change_line(change: Mapping[str, Any]) -> str:
    """Return one log line for a change; the indent keeps it off ``::`` commands."""
    names = ", ".join(stack.escape_markdown(name) for name in change["properties"])
    return (
        f"  - {stack.escape_markdown(change['urn'])} "
        f"({stack.escape_markdown(change['type'])}) "
        f"{stack.escape_markdown(change['op'])}" + (f": {names}" if names else "")
    )


def _run_analyse(args: argparse.Namespace) -> int:
    """Write the report of one preview and name every change in the log."""
    document: object | None
    try:
        document = guard.read_json(args.preview)
        guard.preview_steps(document)
    except ValueError as error:
        print(f"contabo drift: the preview is not readable: {error}")
        document = None
    report = build_report(args.environment, document, args.pulumi_status)
    _write_json(args.output, report)
    print(f"contabo drift: {args.environment} is {report['status']}")
    for change in report["changes"]:
        print(_change_line(change))
    return EXIT_OK if report["status"] == STATUS_CLEAN else EXIT_FINDINGS


# --------------------------------------------------------------------- issue body


def _require_mapping(value: object, label: str) -> Mapping[str, Any]:
    """Return a JSON object or raise a refusal."""
    if not isinstance(value, Mapping):
        raise DriftError(f"{label} must be a JSON object")
    return cast("Mapping[str, Any]", value)


def _read_object(path: Path, label: str) -> Mapping[str, Any]:
    """Read a JSON object file or raise a refusal."""
    return _require_mapping(guard.read_json(path), label)


def _change_row(value: object) -> str:
    """Render one change record as an escaped table row."""
    change = _require_mapping(value, "a report change")
    properties = change.get("properties")
    if not isinstance(properties, list):
        raise DriftError("a report change must list its properties")
    names = ", ".join(stack.escape_markdown(name) for name in properties)
    cells = [
        stack.escape_markdown(change.get("urn", "")),
        stack.escape_markdown(change.get("type", "")),
        stack.escape_markdown(change.get("op", "")),
        names or "-",
    ]
    return "| " + " | ".join(cells) + " |"


def _check_run_url(run_url: str) -> str:
    """Return the escaped run URL; only an https URL is accepted."""
    if not run_url.startswith("https://"):
        raise DriftError("the run URL must start with https://")
    return stack.escape_markdown(run_url)


def drift_body(report: Mapping[str, Any], run_url: str) -> str:
    """Render the issue body of a drift report; every value is escaped."""
    status = report.get("status")
    environment = report.get("environment")
    changes = report.get("changes")
    if status not in STATUSES or environment not in stack.ENVIRONMENT_STACKS:
        raise DriftError("the report has no valid status and environment")
    if not isinstance(changes, list):
        raise DriftError("the report must list its changes")
    lines = [
        f"Contabo drift check of stack {stack.escape_markdown(environment)}: "
        f"{stack.escape_markdown(status)}.",
        "",
        f"Run: {_check_run_url(run_url)}",
        f"Pulumi exit status: {stack.escape_markdown(report.get('pulumi_status'))}",
        "",
    ]
    if status == STATUS_FAILED:
        lines += [
            "The check could not prove the stack matches its code: the preview "
            "was missing or unreadable, or Pulumi failed with no change to "
            "explain it. See the run log.",
            "",
        ]
    if status == STATUS_CLEAN:
        lines.append("No drift.")
    if changes:
        lines += [
            "| Resource | Type | Operation | Changed properties |",
            "| --- | --- | --- | --- |",
        ]
        lines += [_change_row(change) for change in changes[:MAX_TABLE_ROWS]]
        if len(changes) > MAX_TABLE_ROWS:
            lines += ["", f"{len(changes) - MAX_TABLE_ROWS} more changes not shown."]
        lines += ["", "Property names only; values are never printed."]
    return "\n".join(lines) + "\n"


def gap_body(gap: Mapping[str, Any], run_url: str) -> str:
    """Render the issue body of a schedule-gap finding; every value is escaped."""
    reasons = gap.get("reasons")
    if not isinstance(reasons, list):
        raise DriftError("the gap finding must list its reasons")
    lines = [
        "The nightly Contabo drift check did not run as scheduled.",
        "",
        f"Run: {_check_run_url(run_url)}",
        "",
    ]
    lines += [f"- {stack.escape_markdown(reason)}" for reason in reasons]
    lines += [
        "",
        f"Previous scheduled run: {stack.escape_markdown(gap.get('previous_run_id'))}",
        f"Created at: {stack.escape_markdown(gap.get('previous_created_at'))}",
        f"Conclusion: {stack.escape_markdown(gap.get('previous_conclusion'))}",
    ]
    return "\n".join(lines) + "\n"


def _run_issue_body(args: argparse.Namespace) -> int:
    """Print the escaped issue body of a report or of a gap finding."""
    document = _read_object(args.report, "the report")
    render = gap_body if args.kind == "gap" else drift_body
    sys.stdout.write(render(document, args.run_url))
    return EXIT_OK


# --------------------------------------------------------------------------- gap


def parse_timestamp(value: object, label: str) -> datetime:
    """Parse a timezone-aware ISO 8601 timestamp or raise a refusal."""
    if not isinstance(value, str):
        raise DriftError(f"{label} must be an ISO 8601 timestamp")
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as error:
        raise DriftError(f"{label} is not an ISO 8601 timestamp") from error
    if moment.tzinfo is None:
        raise DriftError(f"{label} must carry a timezone")
    return moment


def _workflow_runs(document: object) -> list[Mapping[str, Any]]:
    """Return the run objects of the workflow-runs API response."""
    runs = document
    if isinstance(document, Mapping):
        runs = cast("Mapping[str, Any]", document).get("workflow_runs")
    if not isinstance(runs, list) or not all(isinstance(r, Mapping) for r in runs):
        raise DriftError("the runs input must be a workflow runs list")
    return cast("list[Mapping[str, Any]]", runs)


def find_gap(
    document: object, current_run_id: str, now: datetime, max_gap_hours: float
) -> dict[str, Any]:
    """Return the gap finding for the latest scheduled run before this one.

    The first scheduled run ever (no earlier one) is not a gap.
    """
    earlier = [
        (parse_timestamp(run.get("created_at"), "a run created_at"), run)
        for run in _workflow_runs(document)
        if str(run.get("id")) != current_run_id
    ]
    finding: dict[str, Any] = {
        "gap": False,
        "reasons": [],
        "previous_run_id": None,
        "previous_created_at": None,
        "previous_conclusion": None,
        "max_gap_hours": max_gap_hours,
    }
    if not earlier:
        return finding
    created, latest = max(earlier, key=lambda item: item[0])
    conclusion = latest.get("conclusion")
    age_hours = (now - created).total_seconds() / SECONDS_PER_HOUR
    finding["previous_run_id"] = latest.get("id")
    finding["previous_created_at"] = latest.get("created_at")
    finding["previous_conclusion"] = conclusion
    if conclusion in GAP_CONCLUSIONS:
        finding["reasons"].append(f"the previous scheduled run concluded {conclusion}")
    if age_hours > max_gap_hours:
        finding["reasons"].append(
            f"the previous scheduled run is {age_hours:.1f} hours old, "
            f"over the {max_gap_hours:g} hour limit"
        )
    finding["gap"] = bool(finding["reasons"])
    return finding


def _run_gap(args: argparse.Namespace) -> int:
    """Print the gap finding as JSON; exit 1 on a gap."""
    now = parse_timestamp(args.now, "--now")
    finding = find_gap(
        guard.read_json(args.runs), str(args.current_run_id), now, args.max_gap_hours
    )
    print(json.dumps(finding, sort_keys=True))
    return EXIT_FINDINGS if finding["gap"] else EXIT_OK


# --------------------------------------------------------------------- prod block


def _label_names(issue: Mapping[str, Any]) -> set[str]:
    """Return the label names of one ``gh issue list --json labels`` entry."""
    labels = issue.get("labels")
    if not isinstance(labels, list):
        raise DriftError("an issue must list its labels")
    names: set[str] = set()
    for label in labels:
        name = label.get("name") if isinstance(label, Mapping) else label
        if not isinstance(name, str):
            raise DriftError("an issue label must be a name")
        names.add(name)
    return names


def blocking_issues(document: object) -> list[int]:
    """Return the numbers of open issues that carry the test-drift label."""
    if not isinstance(document, list):
        raise DriftError("the issues input must be a JSON list")
    numbers: list[int] = []
    for value in document:
        issue = _require_mapping(value, "an issue")
        number = issue.get("number")
        state = issue.get("state")
        if not isinstance(number, int) or isinstance(number, bool):
            raise DriftError("an issue must have a number")
        if not isinstance(state, str):
            raise DriftError("an issue must have a state")
        if state.lower() == "open" and TEST_DRIFT_LABEL in _label_names(issue):
            numbers.append(number)
    return sorted(numbers)


def _run_prod_block(args: argparse.Namespace) -> int:
    """Refuse (exit 1) while any open test-drift issue exists."""
    numbers = blocking_issues(guard.read_json(args.issues))
    if not numbers:
        print(f"no open {TEST_DRIFT_LABEL} issue; prod up may continue")
        return EXIT_OK
    listed = ", ".join(f"#{number}" for number in numbers)
    print(
        f"refusing prod up: open {TEST_DRIFT_LABEL} issue(s) {listed}; fix the "
        "test drift, then a clean nightly or manual drift run closes them"
    )
    return EXIT_FINDINGS


# --------------------------------------------------------------------------- CLI


def _run_matrix(_args: argparse.Namespace) -> int:
    """Print the nightly matrix as one JSON line."""
    print(json.dumps(build_matrix()))
    return EXIT_OK


def _positive_hours(text: str) -> float:
    """Parse a positive number of hours for argparse."""
    try:
        value = float(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number") from error
    if not value > 0:
        raise argparse.ArgumentTypeError("the limit must be greater than zero")
    return value


def _build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser; every subcommand is file in, file out."""
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("matrix", help="print the nightly job matrix")
    analyse = commands.add_parser("analyse", help="report drift in a preview")
    analyse.add_argument("--preview", type=Path, required=True)
    analyse.add_argument(
        "--environment", choices=sorted(stack.ENVIRONMENT_STACKS), required=True
    )
    analyse.add_argument("--pulumi-status", type=int, default=0)
    analyse.add_argument("--output", type=Path, required=True)
    body = commands.add_parser("issue-body", help="render a report as Markdown")
    body.add_argument("--report", type=Path, required=True)
    body.add_argument("--run-url", required=True)
    body.add_argument("--kind", choices=("drift", "gap"), default="drift")
    gap = commands.add_parser("gap", help="check the previous scheduled run")
    gap.add_argument("--runs", type=Path, required=True)
    gap.add_argument("--current-run-id", required=True)
    gap.add_argument("--now", required=True)
    gap.add_argument(
        "--max-gap-hours", type=_positive_hours, default=DEFAULT_MAX_GAP_HOURS
    )
    block = commands.add_parser("prod-block", help="refuse prod up on test drift")
    block.add_argument("--issues", type=Path, required=True)
    return parser


COMMANDS: dict[str, Callable[[argparse.Namespace], int]] = {
    "matrix": _run_matrix,
    "analyse": _run_analyse,
    "issue-body": _run_issue_body,
    "gap": _run_gap,
    "prod-block": _run_prod_block,
}


def main(argv: Sequence[str] | None = None) -> int:
    """Run one subcommand; malformed input is a refusal (exit 2)."""
    args = _build_parser().parse_args(argv)
    try:
        return COMMANDS[args.command](args)
    except (OSError, ValueError) as error:
        print(f"contabo drift refused: {error}", file=sys.stderr)
        return EXIT_REFUSED


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
