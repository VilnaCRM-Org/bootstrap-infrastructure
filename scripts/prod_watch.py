"""Watch a deployment to prod; after a failure stop promotions and go back (S8.8).

``watch`` needs no key. It asks the prod site which commit it serves, like the soak in
test does. The cluster aborts a bad canary by itself, and then only the old commit
answers. The verdict is one of

* ``healthy``: only the new commit answered for five minutes;
* ``failed``: the new commit answered and is gone, never came, or the site is down;
* ``waiting``: both still answer after an hour. The canary had too little traffic for
  its analysis and is paused; a person decides.

``settle`` runs with the App token for every verdict but ``healthy``, also for a missing
one. It opens a ``hold-prod`` issue; after ``failed`` it puts the old release back.

Standard library only: the job that holds the App token installs nothing.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from _release_history import Releases
from _release_http import GitHub, HttpError, Opener, default_opener
from _site_probe import SITES, StateError, answers
from prod_branch import HOLD_LABEL, ProdBranch, open_holds
from release_pr import RefusedError
from release_record import RecordError

HEALTHY, FAILED, WAITING = "healthy", "failed", "waiting"
PAUSE = 30
LIMIT = 60 * 60
# A canary with 5 % of the traffic hides from 200 answers once in 28000 times.
WINDOW = 10
TEXTS = {
    FAILED: "The rollout failed. The release before it is put back, if there is one.",
    WAITING: "The canary is still paused after an hour, so its analysis had too little"
    " traffic. Nothing was changed. Promote or abort the Rollout, or start"
    " `service-rollback.yml`.",
}
UNKNOWN = "The watch ended without a verdict. Nothing was changed. Look at the site."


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
    return WAITING if any(commit in seen for seen in window) else FAILED


def _hold(github: GitHub, repo: str, commit: str, verdict: str) -> str:
    """Open the issue that stops every promotion, unless one is open."""
    holds = open_holds(github, repo)
    if holds:
        return f"open {HOLD_LABEL} issues: {holds}"
    body = (
        f"{TEXTS.get(verdict, UNKNOWN)}\n\n"
        f"Commit of `deploy/prod`: {commit}\n\n"
        "Nothing is promoted while this issue is open. Close it when prod is healthy."
        " A release that was put back never returns; the next newer one can.\n"
    )
    title = f"Prod deployment: {verdict or 'no verdict'}"
    payload = {"title": title, "body": body, "labels": [HOLD_LABEL]}
    issue = github.call("POST", f"repos/{repo}/issues", payload)
    if HOLD_LABEL not in [item["name"] for item in issue["labels"]]:
        raise RefusedError(f"#{issue['number']} has no label {HOLD_LABEL}")
    return f"opened #{issue['number']}"


def settle(github: GitHub, service: str, commit: str, verdict: str, day: str) -> bool:
    """Hold promotions and, after a failure, go back; return whether all worked."""
    branch = ProdBranch(github, service)
    steps = [lambda: _hold(github, branch.releases.repo, commit, verdict)]
    if verdict == FAILED:
        steps.append(lambda: branch.rollback("", day, commit))
    done = True
    # A failed step does not stop the other one.
    for step in steps:
        try:
            print(step())
        except (RefusedError, RecordError, HttpError) as error:
            print(f"::error::{error}", file=sys.stderr)
            done = False
    return done


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Watch a deployment to prod.")
    commands = parser.add_subparsers(dest="command", required=True)
    look, act = commands.add_parser("watch"), commands.add_parser("settle")
    look.add_argument("--github-output", type=Path, required=True)
    act.add_argument("--verdict", required=True)
    for command in (look, act):
        command.add_argument("--service", choices=sorted(SITES), required=True)
        command.add_argument("--commit", required=True)
    return parser


def _watch(
    args: argparse.Namespace, github: GitHub, opener: Opener, clock: Clock
) -> bool:
    record = Releases(github, args.service).record(args.commit)
    if record is None:
        raise RefusedError(f"{args.commit} holds no release")
    hosts = SITES[args.service]["prod"]
    verdict = watch(opener, hosts, record.source_sha, clock)
    print(f"{record.source_sha}: {verdict}")
    with args.github_output.open("a", encoding="utf-8") as handle:
        handle.write(f"verdict={verdict}\n")
    return True


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] = os.environ,
    opener: Any = None,
    clock: Clock | None = None,
) -> int:
    """Run one subcommand; return 1 when a step was refused or failed."""
    args = _parser().parse_args(argv)
    opener = opener or default_opener()
    github = GitHub(env.get("GH_TOKEN", ""), opener)
    try:
        if not github.token:
            raise RefusedError("GH_TOKEN is not set")
        if args.command == "watch":
            done = _watch(args, github, opener, clock or Clock())
        else:
            day = time.strftime("%Y%m%d", time.gmtime())
            done = settle(github, args.service, args.commit, args.verdict, day)
    except (RefusedError, RecordError, HttpError) as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    return 0 if done else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
