"""Give every deployment to prod a verdict (S8.8, issue 464).

``watch`` needs no key. When the head of ``deploy/prod`` has no known state, it asks the
prod site which commit it serves (for a service without a public page the report about
its image, ``_release_report.py``), whoever made the deployment and whatever happened to
that run. So a watch that was cancelled or crashed is simply started by the next run.
The cluster aborts a bad canary by itself, and then only the old commit answers.

* ``healthy``: only the new commit answered for five minutes;
* ``failed``: the new commit answered and is gone, or it never came in an hour;
* ``unfinished``: old and new commit still answer in turn after an hour. A canary whose
  analysis gets no metrics or no load pauses for ever, and nothing else would tell.

A look is 10 answers of every host. While the new commit and another one answer
together, a canary is in progress, and the watch waits longer between looks, so that its
own requests stay far below what the analysis judges. A verdict needs as many looks.
``watch`` also notes when the new commit answered and was gone, for the issue that
``settle`` writes.

``settle`` acts on the verdict with the App token. ``healthy`` is recorded, and the next
promotion is possible. The others write a ``hold-prod`` issue, put the release before
back, and fail the run, so that somebody sees them. A rollback gets a verdict too, but
nothing is put back after it: a person has to look.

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

from _deploy_switch import TENANTS, is_deployed
from _holds import HOLD_LABEL, active_holds
from _release_http import GitHub, HttpError, Opener, default_opener
from _release_origin import OWNER_LOGIN
from _release_report import REPORTED, SERVICES, check_route, running
from _site_probe import SITES, StateError, answers
from prod_branch import (
    FAILED,
    HEALTHY,
    PROD_BRANCH,
    NothingOlderError,
    ProdBranch,
)
from release_pr import RefusedError
from release_record import RecordError

UNFINISHED = "unfinished"
PAUSE = 30
# While the new commit and another one answer in the same look, a canary is visibly in
# progress, and the cluster counts our own requests as visitors. A look at the website
# is 20 answers, so 180 s between looks is about 0.11 requests/s for both versions
# together. The analysis judges visitors when each version gets 0.5/s. After every other
# look the pause stays short.
CANARY_PAUSE = 180
# The planned time of a rollout: sync, canary steps and analysis take about 20 minutes.
# The rest is the margin.
LIMIT = 60 * 60
# A canary with 5 % of the traffic hides from 200 answers once in 28000 times.
WINDOW = 10
# The slow pause ends this long before the end of the watch. A canary that ends later
# still gets its full window of looks, which can take twice their pauses.
SLOW_UNTIL = CANARY_PAUSE + 2 * WINDOW * PAUSE
TEXTS = {
    FAILED: "Prod does not serve the new version, or not without errors.",
    UNFINISHED: "The canary did not finish in an hour: prod serves the old and the new"
    " version in turn. Its analysis probably got no metrics or no load.",
}
AFTER = {
    False: "The release before it is put back, if there is one.",
    True: "It is a rollback itself, so nothing is put back: prod needs a person now.",
}
CHECKS = """What to check:

- the Rollout and its AnalysisRun in the prod cluster. `Inconclusive` means that metrics
  or load were missing;
- the scrape targets and recording rules of the add-on `observability`;
- the Job of the synthetic load, if the service uses one;
- `/version.json` on every host of prod, or the release report of a service without a
  public page (docs/release-report.md).
"""
# Argo Rollouts v1.10.2 names a run `<rollout>-<pod hash>-<revision>[-<step index>]`
# (rollout/analysis.go, newAnalysisRunFromRollout). The Rollout has the service name.
FAILED_CHECKS = """
Which AnalysisRun to open, when you can read the prod cluster:

- Namespace `{service}`, kind AnalysisRun. Take the run of this deployment whose
  phase is `Failed` or `Error`. Runs of older releases stay too, so compare
  `creationTimestamp` with the time of this deployment. The name is
  `{service}-<pod hash>-<revision>-<step number>`; the canary steps count from 0. The
  run without a step number is only the synthetic load.
- `status.message` of the run names the metric. Find that metric in
  `status.metricResults`. If it is `Failed`, compare the `value` of its last
  measurement with its `failureCondition` in `spec.metrics`. If it is `Error`, read
  its `message`.
- The metrics `error-rate`, `stable-errors`, `visitor-errors` and `restarts` are
  measured every minute, from minute 5 to 10 of an analysis step. The metrics
  `latency-p95`, `stable-latency` and `visitor-latency` are measured once, at
  minute 10.
- No such run of this deployment: look whether the canary pod was ready. Without a ready
  canary pod, Argo Rollouts gives all requests to the old version too, so it looks
  the same from outside.
- Argo Rollouts keeps only the five newest unsuccessful runs, and only while their
  ReplicaSet exists.
"""
# The chart of a service without a public page names its Rollout and analyses itself.
REPORTED_CHECKS = """
Which object to open, when you can read the prod cluster, all in the namespace
`{tenant}`:

- The Application `{tenant}-prod` in `argocd`. Its last operation says whether the sync
  has ended, and its health names what is not ready. The release report says healthy
  only after a whole sync that ended well.
- The AnalysisRun of the Rollout `{rollout}` whose phase is `Failed` or `Error`.
  `status.message` names the metric; compare its last `value` with its
  `successCondition` or `failureCondition`.
- No such run of this deployment: look whether every new pod was ready, also those
  without an analysis (`iam-control` of the gateway), and at the Job that migrates the
  database, which runs before the pods.
"""
# The Rollout of a service whose chart does not call it `<service>-web`.
ROLLOUTS = {"api-gateway-service": "iam-gateway"}
MAX_DIGITS = 10


@dataclass(frozen=True)
class Clock:
    """Time, replaced in tests."""

    now: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    wall: Callable[[], float] = time.time


@dataclass(frozen=True)
class Times:
    """Unix seconds at which the new commit answered first and last, and was gone."""

    first: int | None = None
    last: int | None = None
    gone: int | None = None


@dataclass(frozen=True)
class Watched:
    """What a watch found out: the verdict and the times."""

    verdict: str
    times: Times = Times()


@dataclass
class _Trace:
    """Remember the answering commits and when the new one came and went."""

    commit: str
    shown: frozenset[str] | None = None
    first: int | None = None
    last: int | None = None
    gone: int | None = None

    def note(self, seen: set[str], moment: int) -> None:
        """Record one finished look; print a line when the answering set changed."""
        if self.shown != seen:
            names = [("new " if c == self.commit else "other ") + c[:7] for c in seen]
            print(f"answering now: {', '.join(sorted(names)) or 'nothing'}")
            self.shown = frozenset(seen)
        if self.commit in seen:
            self.first = moment if self.first is None else self.first
            self.last, self.gone = moment, None
        elif seen and self.last is not None and self.gone is None:
            # An unclear look is no proof that the new version is gone.
            self.gone = moment

    def times(self) -> Times:
        """Return what was seen so far."""
        return Times(self.first, self.last, self.gone)


def _pause(seen: set[str], commit: str, remaining: float) -> float:
    """Return how long to wait after a look; never past the end of the watch."""
    canary = commit in seen and len(seen) > 1
    slow = canary and remaining >= SLOW_UNTIL
    return max(0.0, min(CANARY_PAUSE if slow else PAUSE, remaining))


def _verdict(
    window: Sequence[set[str]], commit: str, appeared: bool, indirect: bool
) -> str:
    """Judge a full window of answers; an unhealthy site is an empty set.

    Before the new commit has answered once, Argo CD may not have deployed it yet, and
    the site may not exist at all. Then only the end of the time decides. A report that
    does not answer (``indirect``) says nothing about the service, unlike a dead site.
    """
    if all(seen == {commit} for seen in window):
        return HEALTHY
    gone = not any(commit in seen or (indirect and not seen) for seen in window)
    return FAILED if gone and appeared else ""


def watch(
    ask: Callable[[], set[str]], commit: str, clock: Clock, indirect: bool = False
) -> Watched:
    """Return the verdict about the rollout of ``commit`` and when it answered.

    ``ask`` returns the commits that answer now, or raises ``StateError``. It asks the
    service itself, or a report about it (``indirect``).
    """
    window: deque[set[str]] = deque(maxlen=WINDOW)
    trace = _Trace(commit)
    end = clock.now() + LIMIT
    while clock.now() < end:
        try:
            window.append(ask())
        except StateError as error:
            print(f"prod is not healthy: {error}")
            window.append(set())
        trace.note(window[-1], int(clock.wall()))
        appeared = trace.first is not None
        full = len(window) == WINDOW
        verdict = _verdict(window, commit, appeared, indirect) if full else ""
        if verdict:
            return Watched(verdict, trace.times())
        clock.sleep(_pause(window[-1], commit, end - clock.now()))
    verdict = UNFINISHED if any(commit in seen for seen in window) else FAILED
    return Watched(verdict, trace.times())


def _utc(moment: int) -> str:
    return time.strftime("%H:%M", time.gmtime(moment))


def _notes(verdict: str, service: str, times: Times) -> tuple[str, str]:
    """Return the line about the times and the hint which object to open."""
    if verdict != FAILED:
        return "", ""
    checks = REPORTED_CHECKS if service in REPORTED else FAILED_CHECKS
    # The namespace and the Application have the name of the tenant.
    hint = checks.format(
        service=service,
        tenant=TENANTS.get(service, service),
        rollout=ROLLOUTS.get(service, f"{service}-web"),
    )
    if times.first is None or times.last is None:
        return "", hint
    line = (
        f"The new version answered from {_utc(times.first)} to {_utc(times.last)} UTC"
    )
    line += "." if times.gone is None else f" and was gone at {_utc(times.gone)}."
    return f"{line}\n\n", hint


def _hold(
    branch: ProdBranch,
    commit: str,
    verdict: str,
    run: str,
    rollback: bool,
    times: Times,
) -> str:
    """Write the issue that stops every promotion; an active one gets a comment."""
    github, repo = branch.github, branch.releases.repo
    record = branch.releases.record(commit)
    if record is None:
        raise RefusedError(f"{commit} holds no release")
    when, hint = _notes(verdict, branch.service, times)
    body = (
        f"@{OWNER_LOGIN} {TEXTS[verdict]} {AFTER[rollback]}\n\n"
        f"- Version: {record.source_sha}, image {record.image_digest}\n"
        f"- Commit of `{PROD_BRANCH}`: {commit}\n"
        f"- Run: {run}\n\n{when}{CHECKS}{hint}\n"
        f"Nothing is promoted until @{OWNER_LOGIN} closes this issue. Close it when"
        " prod is healthy. A release that was replaced never returns; the next newer"
        " one can.\n"
    )
    holds = active_holds(github, repo)
    if holds:
        github.call("POST", f"repos/{repo}/issues/{holds[-1]}/comments", {"body": body})
        return f"updated #{holds[-1]}"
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


def _go_back(
    branch: ProdBranch, commit: str, day: str, held: bool, rollback: bool
) -> str:
    """Put the release before back, or record that nothing can be put back."""
    try:
        if rollback:
            raise NothingOlderError("a rollback is never rolled back")
        return branch.rollback("", day, commit)
    except NothingOlderError as error:
        # Only the owner, who closes the hold, may let the next release replace it.
        if not held:
            raise
        return f"{branch.mark(commit, FAILED)}: {error}"


def settle(
    branch: ProdBranch,
    commit: str,
    verdict: str,
    day: str,
    run: str,
    times: Times = Times(),
) -> bool:
    """Act on a verdict; return whether prod is healthy and everything worked."""
    if branch.head() != commit:
        print(f"{PROD_BRANCH} moved on; the verdict about {commit} does not matter")
        return True
    if verdict == HEALTHY:
        return _tried(lambda: branch.mark(commit, HEALTHY))
    print(f"::error::the deployment {commit} is {verdict}", file=sys.stderr)
    rollback = branch.is_rollback(commit)
    held = _tried(lambda: _hold(branch, commit, verdict, run, rollback, times))
    _tried(lambda: _go_back(branch, commit, day, held, rollback))
    return False


def _unwatched(branch: ProdBranch, root: Path) -> tuple[str, str]:
    """Return the head that needs a watch, or ``""`` and why there is none."""
    head = branch.head()
    if head is None:
        return "", f"{PROD_BRANCH} does not exist yet"
    state = branch.state(head)
    if state:
        return "", f"{head} is {state}"
    if not is_deployed(root, branch.service, "prod"):
        return "", "no cluster follows: the tenant catalog has no `deploy.prod: true`"
    return head, ""


def _asker(
    branch: ProdBranch, root: Path, opener: Opener, head: str, clock: Clock
) -> Callable[[], set[str]]:
    """Return how to ask prod what it serves: its pages, or the report of its image."""
    service = branch.service
    if service in REPORTED:
        named = branch.releases.history(head, strict=False)
        records = [record for _commit, record in named]

        def ask() -> set[str]:
            check_route(root, service, "prod")
            return running(opener, service, "prod", records, clock.wall)

        return ask
    return lambda: answers(opener, SITES[service]["prod"])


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
    ask = _asker(branch, args.root, opener, head, clock)
    found = watch(ask, record.source_sha, clock, branch.service in REPORTED)
    print(f"{record.source_sha}: {found.verdict}")
    seen = found.times
    first, last, gone = (
        "" if value is None else str(value)
        for value in (seen.first, seen.last, seen.gone)
    )
    with args.github_output.open("a", encoding="utf-8") as handle:
        handle.write(f"commit={head}\nverdict={found.verdict}\n")
        handle.write(f"first={first}\nlast={last}\ngone={gone}\n")


def _seconds(text: str) -> int | None:
    """Parse a Unix time; only plain digits count, the text goes into an issue."""
    if text == "":
        return None
    if not re.fullmatch(f"[0-9]{{1,{MAX_DIGITS}}}", text):
        raise argparse.ArgumentTypeError(f"not a non-negative integer: {text[:20]!r}")
    return int(text)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Give a prod deployment a verdict.")
    parser.add_argument("--root", type=Path, default=Path(__file__).parents[1])
    commands = parser.add_subparsers(dest="command", required=True)
    look, act = commands.add_parser("watch"), commands.add_parser("settle")
    look.add_argument("--github-output", type=Path, required=True)
    act.add_argument("--commit", required=True)
    act.add_argument("--verdict", choices=(HEALTHY, FAILED, UNFINISHED), required=True)
    for name in ("first", "last", "gone"):
        act.add_argument(f"--{name}", type=_seconds, default=None)
    for command in (look, act):
        command.add_argument("--service", choices=sorted(SERVICES), required=True)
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
            times = Times(args.first, args.last, args.gone)
            done = settle(branch, args.commit, args.verdict, day, run, times)
    except (RefusedError, RecordError, HttpError) as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    return 0 if done else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
