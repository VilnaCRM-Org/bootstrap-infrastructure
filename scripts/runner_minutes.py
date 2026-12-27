"""Report the minutes of the GitHub-hosted runners of one month (S37.20, issue 746).

Information only: the report has no cap and stops no run. GitHub sums no minutes for a
public repository, so they are an estimate: the number of runs of a workflow, times the
mean minutes of a few of its runs. A repository without data is ``unmeasured``.

A repository that is not public any more pays for its minutes, so it gets an issue.
"""

from __future__ import annotations

import argparse
import calendar
import math
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from _release_http import GitHub, HttpError, default_opener
from qa_finding import issues_by
from release_record import ORG

REPOSITORIES = (
    "bootstrap-infrastructure",
    "qa-hooks",
    "website",
    "crm",
    "user-service",
    "core-service",
    "api-gateway-service",
    "notification-service",
    "rust-service-template",
    "php-service-template",
)
PAGE = 100
# Every run costs a request, and GITHUB_TOKEN has 1000 an hour for the whole repository.
SAMPLE = 3
MONTH_RE = re.compile(r"20[0-9]{2}-(?:0[1-9]|1[0-2])")
ALERT_BOT = "github-actions[bot]"
NOTES = """\
Decision of the owner, 2026-12-12: the minutes cost $0 on public repositories. So there
is no cap and no line in the cost ledger, and this report stops no run.

The minutes are an estimate from up to {sample} runs of each workflow."""


@dataclass(frozen=True)
class Usage:
    """The runs of one workflow in the month and their estimated minutes."""

    workflow: str
    runs: int
    minutes: int


@dataclass(frozen=True)
class Reading:
    """What is known about one repository.

    ``public`` is ``None`` when GitHub did not say it, ``usage`` when nothing was
    measured. An unknown value is never shown as zero.
    """

    repository: str
    public: bool | None
    usage: tuple[Usage, ...] | None
    reason: str = ""


def month_days(month: str) -> str:
    """Return the first and the last day of ``YYYY-MM`` for the GitHub filter."""
    if not MONTH_RE.fullmatch(month):
        raise ValueError("the month has the form YYYY-MM")
    last = calendar.monthrange(int(month[:4]), int(month[5:]))[1]
    return f"{month}-01..{month}-{last}"


def job_minutes(jobs: Sequence[Mapping[str, Any]]) -> int:
    """Return the minutes of the hosted jobs; GitHub rounds up each job."""
    total = 0
    for job in jobs:
        if job["conclusion"] == "skipped" or not job["completed_at"]:
            continue
        if "self-hosted" in job["labels"]:
            continue
        start, end = (
            datetime.fromisoformat(job[key].replace("Z", "+00:00"))
            for key in ("started_at", "completed_at")
        )
        # A cancelled job can end before its start.
        total += max(0, math.ceil((end - start).total_seconds() / 60))
    return total


def workflow_usage(
    github: GitHub, repo: str, workflow: Mapping[str, Any], days: str
) -> Usage | None:
    """Return the estimate for one workflow, ``None`` when it did not run."""
    answer = github.call(
        "GET",
        f"repos/{repo}/actions/workflows/{workflow['id']}/runs"
        f"?created={days}&status=completed&per_page={PAGE}",
    )
    runs = answer["workflow_runs"]
    if not runs:
        return None
    sample = runs[:: math.ceil(len(runs) / SAMPLE)]
    minutes = sum(
        job_minutes(
            github.call(
                "GET",
                f"repos/{repo}/actions/runs/{run['id']}/jobs"
                f"?filter=all&per_page={PAGE}",
            )["jobs"]
        )
        for run in sample
    )
    count = answer["total_count"]
    return Usage(workflow["name"], count, round(minutes / len(sample) * count))


def read(github: GitHub, repository: str, days: str) -> Reading:
    """Measure one repository; a refused request makes it unmeasured."""
    repo, public = f"{ORG}/{repository}", None
    try:
        public = not github.call("GET", f"repos/{repo}")["private"]
        listed = github.call("GET", f"repos/{repo}/actions/workflows?per_page={PAGE}")
        if listed["total_count"] > PAGE:
            return Reading(repository, public, None, f"more than {PAGE} workflows")
        found = [
            workflow_usage(github, repo, item, days) for item in listed["workflows"]
        ]
    except HttpError as error:
        # The token of this workflow sees no private repository, so it gets a 404.
        gone = public is None and error.status == 404
        return Reading(repository, False if gone else public, None, str(error))
    usage = tuple(item for item in found if item is not None)
    return Reading(repository, public, usage or None, "" if usage else "no run")


def _name(text: str) -> str:
    """Return a workflow name that cannot leave its table cell."""
    return "`" + re.sub(r"[^\w .,()/:#-]", " ", text)[:80] + "`"


def _rows(reading: Reading) -> list[str]:
    """Return the table rows of one repository."""
    cost = {True: "$0", False: "not free", None: "unknown"}[reading.public]
    head = f"| {reading.repository} |"
    if reading.usage is None:
        return [f"{head} all | unmeasured | unmeasured ({reading.reason}) | {cost} |"]
    usage = sorted(reading.usage, key=lambda item: -item.minutes)
    runs, minutes = (sum(x) for x in zip(*((u.runs, u.minutes) for u in usage)))
    return [f"{head} all | {runs} | {minutes} | {cost} |"] + [
        f"{head} {_name(item.workflow)} | {item.runs} | {item.minutes} | {cost} |"
        for item in usage
    ]


def render(month: str, readings: Sequence[Reading], level: int = 1) -> str:
    """Return the report as Markdown, with ``level`` 2 as a section of another one."""
    lines = [
        f"{'#' * level} Runner minutes of {month}",
        "",
        NOTES.format(sample=SAMPLE),
        "",
        "| Repository | Workflow | Runs | Minutes, estimated | Cost |",
        "| --- | --- | --- | --- | --- |",
    ]
    for reading in readings:
        lines += _rows(reading)
    return "\n".join(lines)


def alert(github: GitHub, repo: str, readings: Sequence[Reading]) -> list[str]:
    """Open one issue per repository that is not public; return the new titles."""
    titles = {
        f"Runner minutes: {ORG}/{item.repository} is not public": item.repository
        for item in readings
        if item.public is False
    }
    if titles:
        for issue in issues_by(github, repo, ALERT_BOT, "open"):
            titles.pop(issue["title"], None)
    for title, name in titles.items():
        body = (
            f"GitHub does not show `{ORG}/{name}` as a public repository. The free "
            "minutes of the hosted runners do not apply to a private one. Make it "
            "public again, accept the cost, or take it from the list in "
            "`scripts/runner_minutes.py` when it was renamed or deleted. Nothing is "
            "blocked."
        )
        github.call("POST", f"repos/{repo}/issues", {"title": title, "body": body})
    return list(titles)


def main(argv: Sequence[str] | None = None, now: datetime | None = None) -> int:
    """Print the report of a month, the last full one without ``--month``."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--month", default="")
    parser.add_argument("--alert-repo", default="", help="owner/name for the issues")
    parser.add_argument(
        "--section", action="store_true", help="for the cost report of S36.39"
    )
    args = parser.parse_args(argv)
    last = (now or datetime.now(UTC)).replace(day=1) - timedelta(days=1)
    month = args.month or f"{last:%Y-%m}"
    try:
        days = month_days(month)
        github = GitHub(os.environ["GH_TOKEN"], default_opener())
        readings = [read(github, name, days) for name in REPOSITORIES]
        print(render(month, readings, 2 if args.section else 1))
        if args.alert_repo:
            for title in alert(github, args.alert_repo, readings):
                print(f"\nNew issue: {title}")
    except (HttpError, ValueError) as error:
        print(f"::error::{error}")
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
