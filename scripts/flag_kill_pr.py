#!/usr/bin/env python3
"""Open and merge a planned kill, or report that it is pending (S37.13, FR-98).

* ``open`` holds the token of the release App for one repository. It opens a pull
  request that changes only ``deploy/flags/<env>.yaml``, and merges it when the rules
  of ``main`` let the App do that. It never skips a check: GitHub decides each time.
* ``notify`` holds only the token of this repository. It opens or updates one issue for
  a kill that is not merged.

Standard library only: the job that holds the App token installs nothing.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import _json_schema
from _flag_change import (
    FLAG_PATHS,
    FLAGS_CHECK,
    kill_branch,
    one_flag_file,
    requires_flags_lint,
    requires_newest_main,
)
from _release_change import Change, ChangeError
from _release_http import Call, GitHub, HttpError, default_opener, request
from _run_plan import PlanError, unseal
from release_pr import (
    BRANCH_RULES,
    MAIN_RULES,
    RELEASE_CHECK,
    Publisher,
    RefusedError,
    main_commit,
    requires_check,
    requires_person,
)
from release_record import ORG

ISSUE = 739
HERE = f"{ORG}/bootstrap-infrastructure"
MAINTAINERS = "@Kravalg @dmytrocraft"
NOTICE_BOT = "github-actions[bot]"
SLACK = "https://hooks.slack.com/services/"
# IR-24: a kill is merged at most 10 minutes after the alert. The jobs before need some.
MERGE_WAIT = 7 * 60
MERGE_PAUSE = 5
INPUTS = ("repository", "experiment", "environment", "reason")
EXPECTED_ERRORS = (RefusedError, PlanError, ChangeError, HttpError)


@dataclass(frozen=True)
class KillPlan:
    """One kill: the inputs of the workflow, and the file before and after."""

    repository: str
    experiment: str
    environment: str
    reason: str
    blob: str
    text: str

    @property
    def path(self) -> str:
        """Return the flag file."""
        return FLAG_PATHS[self.environment]

    @property
    def branch(self) -> str:
        """Return the branch of the pull request."""
        return kill_branch(self.environment, self.experiment)


def kill_inputs(env: Mapping[str, str]) -> dict[str, str]:
    """Return the inputs of the workflow; refuse them when the schema does."""
    inputs = {name: env.get(name.upper(), "") for name in INPUTS}
    found = _json_schema.problems(inputs, _json_schema.load("flag-kill-inputs"))
    if found:
        raise RefusedError(f"the inputs are not valid: {'; '.join(found)}")
    return inputs


@dataclass(frozen=True)
class KillPublisher(Publisher):
    """Opens the pull request of a kill and merges it where the rules allow it."""

    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep

    def merged_before(self, repo: str, branch: str) -> bool:
        """Return whether a pull request of the App from this branch was merged."""
        pulls = self._pulls(repo, f"state=all&head={ORG}:{branch}")
        return any(item["merged_at"] for item in pulls)

    def kill(self, plan: KillPlan) -> str:
        """Do what is left to do for this kill; return what was done."""
        repo = f"{ORG}/{plan.repository}"
        base = main_commit(self.github, repo)
        found = self.github.file(repo, plan.path, base)
        if found is not None and found[0] == plan.text:
            return f"{plan.experiment} is killed already; nothing to do"
        if found is None or found[1] != plan.blob:
            raise RefusedError(f"{plan.path} has changed meanwhile; dispatch it again")
        number, state = self._existing(repo, plan.branch)
        head = self._fits(repo, number, base, plan) if state == "open" else None
        if head is not None:
            return self._again(repo, number, head, plan.branch)
        if state == "open":
            self._close(repo, number, plan.branch, "Replaced: main has moved on.")
        number = self._open_kill(repo, base, plan)
        head = self._fits(repo, number, base, plan)
        if head is None:
            self._close(repo, number, plan.branch, "It changes more than the kill.")
            raise RefusedError(f"#{number} is not exactly the kill; closed")
        missing = self._missing(repo, plan.branch)
        if missing:
            raise RefusedError(
                f"{_link(repo, number)} waits for a person: {repo} lacks"
                f" {', '.join(missing)} (docs/experiments.md)"
            )
        return f"{_link(repo, number)} is {self._merge_kill(repo, number, head)}"

    def _again(self, repo: str, number: int, head: str, branch: str) -> str:
        """Try once to merge the open kill of an earlier run."""
        missing = self._missing(repo, branch)
        state = "open" if missing else self._try_merge(repo, number, head)
        return f"{_link(repo, number)} of an earlier run is {state}"

    def _fits(self, repo: str, number: int, base: str, plan: KillPlan) -> str | None:
        """Return the head when it is exactly this kill on this commit of main."""
        head = self._head(repo, number)
        change = Change(self.github, repo, base, head)
        try:
            path = one_flag_file(change)
        except ChangeError:
            return None
        found = self.github.file(repo, path, head)
        right = (path, found and found[0], change.base) == (plan.path, plan.text, base)
        if self._head(repo, number) != head:
            raise RefusedError(f"#{number} changed while it was checked")
        return head if right else None

    def _open_kill(self, repo: str, base: str, plan: KillPlan) -> int:
        """Create the branch, its only commit and the pull request."""
        # A branch without an open pull request is left over from an earlier kill.
        self._delete_branch(repo, plan.branch)
        self.github.call(
            "POST",
            f"repos/{repo}/git/refs",
            {"ref": f"refs/heads/{plan.branch}", "sha": base},
        )
        title = f"fix(#{ISSUE}): kill {plan.experiment} in {plan.environment}"
        self.github.call(
            "PUT",
            f"repos/{repo}/contents/{plan.path}",
            {
                "message": title,
                "content": base64.b64encode(plan.text.encode()).decode(),
                "sha": plan.blob,
                "branch": plan.branch,
            },
        )
        created = self.github.call(
            "POST",
            f"repos/{repo}/pulls",
            {
                "title": title,
                "head": plan.branch,
                "base": "main",
                "body": _body(plan),
                "maintainer_can_modify": False,
            },
        )
        return int(created["number"])

    def _missing(self, repo: str, branch: str) -> list[str]:
        """Name the rules without which the App must not merge."""
        main = self._rules(repo, "main")
        checks = (
            ("the rules of main", MAIN_RULES <= {item["type"] for item in main}),
            (f"the required check {RELEASE_CHECK[0]}", requires_check(main)),
            (f"the required check {FLAGS_CHECK[0]}", requires_flags_lint(main)),
            ("up-to-date branches (strict)", requires_newest_main(main)),
            ("a review by a person with these files excepted", _excepted(main)),
            ("rules of main that bind the App", self._binds_app(repo, main)),
            ("the rules of release/*", self._has(repo, branch, BRANCH_RULES)),
        )
        return [text for text, there in checks if not there]

    def _merge_kill(self, repo: str, number: int, head: str) -> str:
        """Merge the checked commit as soon as GitHub lets the App do it."""
        end = self.clock() + MERGE_WAIT
        while True:
            try:
                state = self._try_merge(repo, number, head)
            except HttpError as error:
                # A short outage must not end a kill; the time limit does.
                print(f"::warning::{error}")
                state = "open"
            if state != "open":
                return state
            if self.clock() + MERGE_PAUSE > end:
                raise RefusedError(
                    f"{_link(repo, number)} could not be merged for"
                    f" {MERGE_WAIT // 60} minutes: a check failed or is missing, main"
                    " has moved, or the rules ask the App for an approval"
                )
            self.sleep(MERGE_PAUSE)


def _excepted(rules: Sequence[Any]) -> bool:
    """Return whether a person must approve every file but releases and flags."""
    return requires_person(rules, flags=True)


def _link(repo: str, number: int) -> str:
    return f"https://github.com/{repo}/pull/{number}"


def _reason(text: str) -> str:
    """Return the reason as code, so that it can neither format nor mention."""
    return f"`{text.replace('`', chr(39)).strip()}`"


def _body(plan: KillPlan) -> str:
    return (
        f"Kills `{plan.experiment}` in {plan.environment}.\n\n"
        f"Reason: {_reason(plan.reason)}\n\n"
        "After the merge everybody gets the control variant; a ladder flag is disabled."
        " `flag-kill.yml` of bootstrap-infrastructure wrote this change, and"
        " `flags / Flags lint` checks that it is nothing else.\n"
    )


@dataclass(frozen=True)
class Notice:
    """Opens or updates the issue of a pending kill in this repository."""

    github: GitHub
    run_url: str

    def send(self, inputs: Mapping[str, str]) -> str:
        """Return what was done."""
        service, key, env = (inputs[name] for name in INPUTS[:3])
        title = f"Flag kill pending: {key} ({env})"
        query = f"q=is%3Apr+head%3A{kill_branch(env, key)}"
        body = (
            f"{MAINTAINERS}: the kill of `{key}` in {env} is **not merged**. The flag"
            " still serves its variants.\n\n"
            f"- Reason of the kill: {_reason(inputs['reason'])}\n"
            f"- Run: {self.run_url}\n"
            f"- Pull request: https://github.com/{ORG}/{service}/pulls?{query}\n\n"
            "Read why the run failed, then merge the pull request by hand or dispatch"
            " the kill again (docs/experiments.md). Close this issue when the flag"
            " serves control.\n"
        )
        number = self._open_issue(title)
        if number is not None:
            path = f"repos/{HERE}/issues/{number}/comments"
            self.github.call("POST", path, {"body": body})
            return f"commented on #{number}"
        created = self.github.call(
            "POST", f"repos/{HERE}/issues", {"title": title, "body": body}
        )
        return f"opened #{created['number']}"

    def _open_issue(self, title: str) -> int | None:
        """Return our open issue with this title; one of anybody else does not count."""
        creator = NOTICE_BOT.replace("[", "%5B").replace("]", "%5D")
        items = self.github.call(
            "GET", f"repos/{HERE}/issues?state=open&creator={creator}&per_page=100"
        )
        numbers = [
            item["number"]
            for item in items
            if item["title"] == title and item["user"]["login"] == NOTICE_BOT
        ]
        return max(numbers, default=None)


def slack(opener: Any, webhook: str, inputs: Mapping[str, str], run_url: str) -> None:
    """Tell the maintainers in Slack; no error repeats the address, it is a secret."""
    service, key, env = (inputs[name] for name in INPUTS[:3])
    # The reason stays out: in Slack it could notify a whole channel or hide a link.
    text = f"The kill of {key} ({service}, {env}) is not merged: {run_url}"
    call = Call(
        webhook,
        "POST",
        {"Content-Type": "application/json"},
        json.dumps({"text": text}).encode(),
    )
    try:
        if not webhook.startswith(SLACK):
            raise ValueError
        request(opener, call)
    except (HttpError, ValueError):
        raise RefusedError(
            "Slack did not take the notice (FLAG_KILL_SLACK_WEBHOOK_URL)"
        ) from None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Open, merge or report a kill.")
    commands = parser.add_subparsers(dest="command", required=True)
    opening = commands.add_parser("open")
    opening.add_argument("--plan", type=Path, required=True)
    opening.add_argument("--bot", required=True)
    notify = commands.add_parser("notify")
    notify.add_argument("--run-url", required=True)
    return parser


def _run(args: argparse.Namespace, env: Mapping[str, str], opener: Any) -> str:
    github = GitHub(env.get("GH_TOKEN", ""), opener)
    if not github.token:
        raise RefusedError("GH_TOKEN is not set")
    if args.command == "notify":
        inputs = kill_inputs(env)
        # The issue comes first, because it is the notice that always exists.
        done = Notice(github, args.run_url).send(inputs)
        if webhook := env.get("SLACK_WEBHOOK_URL", ""):
            print(done)
            slack(opener, webhook, inputs, args.run_url)
            return "told Slack"
        return done
    plan = KillPlan(**unseal(args.plan.read_text(encoding="utf-8"), env, time.time()))
    return KillPublisher(github, args.bot).kill(plan)


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] = os.environ,
    opener: Any = None,
) -> int:
    """Run one command; a kill that is not merged prints one error and returns 1."""
    args = _parser().parse_args(argv)
    try:
        print(_run(args, env, opener or default_opener()))
    except EXPECTED_ERRORS as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
