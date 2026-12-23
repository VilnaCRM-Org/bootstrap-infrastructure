"""Find scheduled checks that stopped without a failed run (S37.2 and S39.6).

A disabled workflow starts no run, so it cannot report itself. This check runs from
another workflow. It reads two answers of the GitHub API: the workflow list, and the
newest successful runs of the state backup on ``main``.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

MAX_BACKUP_AGE = timedelta(hours=30)


def disabled(answer: Mapping[str, Any]) -> list[str]:
    """Return one line per workflow file that GitHub does not run.

    A deleted file is a reviewed change, so it does not count.
    """
    workflows = answer["workflows"]
    if answer["total_count"] > len(workflows):
        return ["the workflow list is longer than one page; not every one was checked"]
    return [
        f"{item['path']} is {item['state']}"
        for item in workflows
        if item["path"].startswith(".github/workflows/")
        and item["state"] not in ("active", "deleted")
    ]


def stale_backup(answer: Mapping[str, Any], now: datetime) -> list[str]:
    """Return a line when the newest good state backup is too old or missing."""
    times = [
        datetime.fromisoformat(run["created_at"])
        for run in answer["workflow_runs"]
        if run["conclusion"] == "success"
    ]
    if times and now - max(times) <= MAX_BACKUP_AGE:
        return []
    newest = max(times).isoformat() if times else "none found"
    hours = MAX_BACKUP_AGE // timedelta(hours=1)
    return [f"no good state backup in the last {hours} hours; newest: {newest}"]


def main(argv: Sequence[str] | None = None, now: datetime | None = None) -> int:
    """Print the problems; exit 1 when there is one or an answer is unreadable."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--workflows", type=Path, required=True)
    parser.add_argument("--backups", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        problems = disabled(json.loads(args.workflows.read_text("utf-8")))
        problems += stale_backup(
            json.loads(args.backups.read_text("utf-8")), now or datetime.now(UTC)
        )
    except (OSError, ValueError, KeyError, TypeError):
        problems = ["the answer of the GitHub API is not readable"]
    for problem in problems:
        print(f"- {problem}")
    if not problems:
        print("Every workflow is active and the state backup is fresh.")
    return 1 if problems else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
