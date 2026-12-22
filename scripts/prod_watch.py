"""Give every deployment to prod a verdict (S8.8, issue 464).

``watch`` needs no key. When the head of ``deploy/prod`` has no known state, it asks the
prod site which commit it serves, whoever made the deployment and whatever happened to
that run. So a watch that was cancelled or crashed is simply started by the next run.
The cluster aborts a bad canary by itself, and then only the old commit answers.

* ``healthy``: only the new commit answered for five minutes;
* ``failed``: the new commit answered and is gone, never came, or the site is down;
* ``unfinished``: old and new commit still answer in turn after an hour. A canary whose
  analysis gets no metrics or no load pauses for ever, and nothing else would tell.

``settle`` acts on the verdict with the App token. ``healthy`` is recorded, and the next
promotion is possible. The others write a ``hold-prod`` issue, put the release before
back, and fail the run, so that somebody sees them.

Standard library only: the job that holds the App token installs nothing.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from _release_http import GitHub, HttpError, Opener, default_opener
from _site_probe import SITES, StateError, answers
from prod_branch import (
    FAILED,
    HEALTHY,
    HOLD_LABEL,
    PROD_BRANCH,
    NothingOlderError,
    ProdBranch,
    open_holds,
)
from release_pr import TENANTS_DIR, RefusedError
from release_record import RecordError

UNFINISHED = "unfinished"
PAUSE = 30
# The planned time of a rollout: sync, canary steps and analysis take about 20 minutes.
# The rest is the margin.
LIMIT = 60 * 60
# A canary with 5 % of the traffic hides from 200 answers once in 28000 times.
WINDOW = 10
DEPLOYED_RE = re.compile(r"^ {2}deploy:\n(?: {4}.*\n)*? {4}prod: true *$", re.MULTILINE)
TEXTS = {
    FAILED: "Prod does not serve the new version, or not without errors.",
    UNFINISHED: "The canary did not finish in an hour: prod serves the old and the new"
    " version in turn. Its analysis probably got no metrics or no load.",
}
CHECKS = """What to check:

- the Rollout and its AnalysisRun in the prod cluster. `Inconclusive` means that metrics
  or load were missing;
- the scrape targets and recording rules of the add-on `observability`;
- the Job of the synthetic load, if the service uses one;
- `/version.json` on every host of prod.
"""


@dataclass(frozen=True)
class Clock:
    """Time, replaced in tests."""

    now: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep


def _verdict(window: Sequence[set[str]], commit: str, appeared: bool) -> str:
    """Judge a full window of answers; an unhealthy site is an empty set."""
    if all(seen == {commit} for seen in window):
        return HEALTHY
    gone = not any(commit in seen for seen in window)
    if gone and (appeared or not any(window)):
        return FAILED
    return ""


def watch(opener: Opener, hosts: Sequence[str], commit: str, clock: Clock) -> str:
    """Return the verdict about the rollout of ``commit``."""
    window: deque[set[str]] = deque(maxlen=WINDOW)
    appeared = False
    end = clock.now() + LIMIT
    while clock.now() < end:
        try:
            window.append(answers(opener, hosts))
        except StateError as error:
            print(f"prod is not healthy: {error}")
            window.append(set())
        appeared = appeared or commit in window[-1]
        verdict = _verdict(window, commit, appeared) if len(window) == WINDOW else ""
        if verdict:
            return verdict
        clock.sleep(PAUSE)
    return UNFINISHED if any(commit in seen for seen in window) else FAILED


def _hold(branch: ProdBranch, commit: str, verdict: str, run: str) -> str:
    """Write the issue that stops every promotion; an open one gets a comment."""
    github, repo = branch.github, branch.releases.repo
    record = branch.releases.record(commit)
    if record is None:
        raise RefusedError(f"{commit} holds no release")
    body = (
        f"{TEXTS[verdict]} The release before it is put back, if there is one.\n\n"
        f"- Version: {record.source_sha}, image {record.image_digest}\n"
        f"- Commit of `{PROD_BRANCH}`: {commit}\n"
        f"- Run: {run}\n\n{CHECKS}\n"
        "Nothing is promoted while this issue is open. Close it when prod is healthy."
        " A release that was put back never returns; the next newer one can.\n"
    )
    holds = open_holds(github, repo)
    if holds:
        github.call("POST", f"repos/{repo}/issues/{holds[0]}/comments", {"body": body})
        return f"updated #{holds[0]}"
    title = f"Prod deployment: {verdict}"
    payload = {"title": title, "body": body, "labels": [HOLD_LABEL]}
    issue = github.call("POST", f"repos/{repo}/issues", payload)
    if HOLD_LABEL not in [item["name"] for item in issue["labels"]]:
        raise RefusedError(f"#{issue['number']} has no label {HOLD_LABEL}")
    return f"opened #{issue['number']}"


def _tried(step: Callable[[], str]) -> bool:
    """Run one step and report it; an error does not stop the steps after it."""
    try:
        print(step())
    except (RefusedError, RecordError, HttpError) as error:
        print(f"::error::{error}", file=sys.stderr)
        return False
    return True


def _go_back(branch: ProdBranch, commit: str, day: str, held: bool) -> str:
    """Put the release before back, or record that there is none."""
    try:
        return branch.rollback("", day, commit)
    except NothingOlderError:
        # Only a person who closes the hold may let the next release replace it.
        if not held:
            raise
        return f"{branch.mark(commit, FAILED)}, and there is no older release"


def settle(branch: ProdBranch, commit: str, verdict: str, day: str, run: str) -> bool:
    """Act on a verdict; return whether prod is healthy and everything worked."""
    if branch.head() != commit:
        print(f"{PROD_BRANCH} moved on; the verdict about {commit} does not matter")
        return True
    if verdict == HEALTHY:
        return _tried(lambda: branch.mark(commit, HEALTHY))
    print(f"::error::the deployment {commit} is {verdict}", file=sys.stderr)
    held = _tried(lambda: _hold(branch, commit, verdict, run))
    _tried(lambda: _go_back(branch, commit, day, held))
    return False


def _unwatched(branch: ProdBranch, root: Path) -> tuple[str, str]:
    """Return the head that needs a watch, or ``""`` and why there is none."""
    head = branch.head()
    if head is None:
        return "", f"{PROD_BRANCH} does not exist yet"
    state = branch.state(head)
    if state:
        return "", f"{head} is {state}"
    catalog = root / TENANTS_DIR / f"{branch.service}.yaml"
    if not DEPLOYED_RE.search(catalog.read_text(encoding="utf-8")):
        return (
            "",
            "the tenant catalog has no `deploy.prod: true`, so no cluster follows",
        )
    return head, ""


def _watch(
    args: argparse.Namespace, branch: ProdBranch, opener: Opener, clock: Clock
) -> None:
    head, reason = _unwatched(branch, args.root)
    if not head:
        print(f"nothing to watch: {reason}")
        return
    record = branch.releases.record(head)
    if record is None:
        raise RefusedError(f"{head} holds no release")
    hosts = SITES[branch.service]["prod"]
    verdict = watch(opener, hosts, record.source_sha, clock)
    print(f"{record.source_sha}: {verdict}")
    with args.github_output.open("a", encoding="utf-8") as handle:
        handle.write(f"commit={head}\nverdict={verdict}\n")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Give a prod deployment a verdict.")
    parser.add_argument("--root", type=Path, default=Path(__file__).parents[1])
    commands = parser.add_subparsers(dest="command", required=True)
    look, act = commands.add_parser("watch"), commands.add_parser("settle")
    look.add_argument("--github-output", type=Path, required=True)
    act.add_argument("--commit", required=True)
    act.add_argument("--verdict", choices=(HEALTHY, FAILED, UNFINISHED), required=True)
    for command in (look, act):
        command.add_argument("--service", choices=sorted(SITES), required=True)
    return parser


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] = os.environ,
    opener: Any = None,
    clock: Clock | None = None,
) -> int:
    """Run one subcommand; return 1 after an error or an unhealthy deployment."""
    args = _parser().parse_args(argv)
    opener = opener or default_opener()
    branch = ProdBranch(GitHub(env.get("GH_TOKEN", ""), opener), args.service)
    done = True
    try:
        if not branch.github.token:
            raise RefusedError("GH_TOKEN is not set")
        if args.command == "watch":
            _watch(args, branch, opener, clock or Clock())
        else:
            day = time.strftime("%Y%m%d", time.gmtime())
            run = (
                f"https://github.com/{env.get('GITHUB_REPOSITORY', '')}"
                f"/actions/runs/{env.get('GITHUB_RUN_ID', '')}"
            )
            done = settle(branch, args.commit, args.verdict, day, run)
    except (RefusedError, RecordError, HttpError) as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    return 0 if done else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
