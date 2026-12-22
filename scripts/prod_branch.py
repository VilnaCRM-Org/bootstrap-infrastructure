"""Move ``deploy/prod`` of a service (S8.7, issue 463).

The branch holds only ``deploy/chart/release.yaml``, and Argo CD of the prod cluster
reads only that file. Every deployment is one new commit on it with a protected tag
``prod/<YYYYMMDD>.<n>``. The branch never moves back: GitHub refuses a commit that does
not follow the current one, so two runs cannot overwrite each other. A rollback is a new
commit too; it repeats the record of an earlier tag.

An open ``hold-prod`` issue stops every promotion, up to the moment before the write. It
never stops a rollback.

Every commit of the branch has one state, which can be read from the branch and its
protected tags alone (S8.8). Only a head with a known state may be replaced by a
promotion; a rollback may replace any.

* ``healthy``: the tag ``prod/healthy-<commit>`` exists;
* ``failed``: the tag ``prod/failed-<commit>`` exists. There was nothing to go back to;
* ``rolled back``: the commit repeats an earlier record;
* unknown: anything else. ``prod_watch.py`` watches such a head until it has a verdict.

Standard library only: the job that holds the App token installs nothing.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from _release_history import Releases
from _release_http import GitHub, HttpError, default_opener
from _run_plan import PlanError, unseal
from release_pr import RefusedError, descends, main_commit
from release_record import RELEASE_PATH, SERVICE_RE, RecordError, ReleaseRecord

PROD_BRANCH = "deploy/prod"
HOLD_LABEL = "hold-prod"
TAG_RE = re.compile(r"refs/tags/prod/([0-9]{8})\.([1-9][0-9]*)")
PAGE = 100
HEALTHY, FAILED, ROLLED_BACK = "healthy", "failed", "rolled back"


class NothingOlderError(RefusedError):
    """There is no release that a rollback could take."""


def open_holds(github: GitHub, repo: str) -> list[int]:
    """Return the open issues that stop promotions; refuse an unclear answer."""
    issues = github.call(
        "GET", f"repos/{repo}/issues?state=open&labels={HOLD_LABEL}&per_page={PAGE}"
    )
    if not isinstance(issues, list):
        raise RefusedError(f"it is unclear whether a {HOLD_LABEL} issue is open")
    return [item["number"] for item in issues]


@dataclass(frozen=True)
class Promotion:
    """A verified release, and the commit of ``deploy/prod`` it was verified for."""

    record: ReleaseRecord
    prod: str | None


def load_promotion(plan: Mapping[str, Any]) -> Promotion:
    """Read a plan that an earlier job of the same run made."""
    return Promotion(ReleaseRecord(**plan["record"]), plan["prod"])


@dataclass(frozen=True)
class ProdBranch:
    """Writes the record branch of one service."""

    github: GitHub
    service: str

    @property
    def releases(self) -> Releases:
        """Return the reader of the same service."""
        return Releases(self.github, self.service)

    def _call(self, method: str, path: str, payload: Any = None) -> Any:
        repo = self.releases.repo
        return self.github.call(method, f"repos/{repo}/git/{path}", payload)

    def head(self) -> str | None:
        """Return the commit of the branch, or ``None`` before the first promotion."""
        return self.github.branch(self.releases.repo, PROD_BRANCH)

    def _refs(self) -> dict[str, str]:
        """Return every tag ``prod/*`` and the commit that it names."""
        found: dict[str, str] = {}
        page = 1
        while True:
            query = f"per_page={PAGE}&page={page}"
            listed = self._call("GET", f"matching-refs/tags/prod/?{query}")
            new = {item["ref"]: item["object"]["sha"] for item in listed}
            if new.keys() <= found.keys():
                return found
            found |= new
            page += 1

    def tags(self) -> dict[str, str]:
        """Return the tags of the deployments and the commits that they name."""
        refs = self._refs()
        return {name: sha for name, sha in refs.items() if TAG_RE.fullmatch(name)}

    def state(self, commit: str) -> str:
        """Return the state of a commit of the branch, ``""`` when it is unknown."""
        refs = self._refs()
        for state in (HEALTHY, FAILED):
            if refs.get(f"refs/tags/prod/{state}-{commit}") == commit:
                return state
        records = [item for _sha, item in self.releases.history(commit, strict=True)]
        return ROLLED_BACK if records and records[0] in records[1:] else ""

    def mark(self, commit: str, state: str) -> str:
        """Record the verdict about a commit for good."""
        name = f"refs/tags/prod/{state}-{commit}"
        try:
            self._call("POST", "refs", {"ref": name, "sha": commit})
        except HttpError:
            # An earlier answer may have been lost.
            if self._refs().get(name) != commit:
                raise
        return f"{commit} is {state}"

    def tag(self, commit: str, day: str) -> str:
        """Tag a commit of the branch, unless it has a tag already; return the name."""
        tags = self.tags()
        for name, tagged in tags.items():
            if tagged == commit:
                return name
        matches = [TAG_RE.fullmatch(name) for name in tags]
        used = [int(item[2]) for item in matches if item and item[1] == day]
        name = f"refs/tags/prod/{day}.{max(used, default=0) + 1}"
        self._call("POST", "refs", {"ref": name, "sha": commit})
        return name

    def _prepare(self, parent: str | None, record: ReleaseRecord) -> str:
        """Create a commit that holds only ``record``; nothing refers to it yet."""
        entry = {"path": RELEASE_PATH, "mode": "100644", "type": "blob"}
        entry["content"] = record.render()
        commit = {
            "message": f"chore: deploy {record.source_sha}",
            "tree": self._call("POST", "trees", {"tree": [entry]})["sha"],
            "parents": [parent] if parent else [],
        }
        return str(self._call("POST", "commits", commit)["sha"])

    def _move(self, parent: str | None, commit: str, day: str) -> str:
        """Make ``commit`` the head, if ``parent`` still is; return its tag.

        The answer of GitHub may be lost although the branch has moved. So after an
        error the branch itself says what happened.
        """
        print(f"{PROD_BRANCH}: {parent} is replaced by {commit}", flush=True)
        try:
            if parent is None:
                ref = f"refs/heads/{PROD_BRANCH}"
                self._call("POST", "refs", {"ref": ref, "sha": commit})
            else:
                update = {"sha": commit, "force": False}
                self._call("PATCH", f"refs/heads/{PROD_BRANCH}", update)
        except HttpError:
            if self.head() != commit:
                raise
        try:
            return self.tag(commit, day)
        except HttpError as error:
            # The deployment counts, with or without its tag.
            print(f"::warning::{error}; the next deployment adds the tag")
            return "a commit without a tag"

    def promote(self, plan: Promotion, day: str) -> str:
        """Deploy the planned release to prod; return what was done."""
        if plan.record.service != self.service:
            raise RefusedError("the plan is for another service")
        head = self.head()
        if head != plan.prod:
            raise RefusedError(f"{PROD_BRANCH} moved after the plan was made")
        main = main_commit(self.github, self.releases.repo)
        if self.releases.record(main) != plan.record:
            raise RefusedError("main names another release than the plan")
        if head is not None:
            # A run that stopped after the commit left it without a tag.
            self.tag(head, day)
        commit = self._prepare(head, plan.record)
        # The last question before the write: an owner may have stopped it meanwhile.
        holds = open_holds(self.github, self.releases.repo)
        if holds:
            raise RefusedError(f"open {HOLD_LABEL} issues: {holds}")
        tag = self._move(head, commit, day)
        return f"{plan.record.source_sha} goes to prod as {tag}"

    def rollback(self, name: str, day: str, only: str | None = None) -> str:
        """Deploy the release of an earlier tag again; return what was done.

        Without a name it is the newest release that is older than the current one.
        Neither a hold nor the state of the current commit matters here. With ``only``
        it replaces no other commit.
        """
        head = self.head()
        if only is not None and head != only:
            raise RefusedError(f"{PROD_BRANCH} moved on, so it stays as it is")
        current = self.releases.record(head) if head else None
        if head is None or current is None:
            raise RefusedError(f"{PROD_BRANCH} holds no release")
        self.tag(head, day)
        found = self._tagged(name, head) if name else self._previous(head, current)
        if found is None or found == current:
            raise NothingOlderError("there is no other tagged release to go back to")
        tag = self._move(head, self._prepare(head, found), day)
        return f"{current.source_sha} is replaced by {found.source_sha} as {tag}"

    def _tagged(self, name: str, head: str) -> ReleaseRecord | None:
        """Return the record of a ``prod/*`` tag on the branch."""
        commit = self.tags().get(f"refs/tags/{name}")
        repo = self.releases.repo
        if commit is None or not (
            commit == head or descends(self.github, repo, commit, head)
        ):
            raise RefusedError(f"{PROD_BRANCH} has no such tag prod/<date>.<number>")
        return self.releases.record(commit)

    def _previous(self, head: str, current: ReleaseRecord) -> ReleaseRecord | None:
        """Return the newest tagged release that is older than ``current``.

        A release that an earlier rollback removed is newer, so it does not return.
        """
        tagged = set(self.tags().values())
        repo, sha = self.releases.repo, current.source_sha
        for commit, record in self.releases.history(head, strict=True):
            if commit in tagged and descends(self.github, repo, record.source_sha, sha):
                return record
        return None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Move deploy/prod of a service.")
    commands = parser.add_subparsers(dest="command", required=True)
    promote = commands.add_parser("promote")
    promote.add_argument("--plan", type=Path, required=True)
    rollback = commands.add_parser("rollback")
    rollback.add_argument("--tag", default="")
    for command in (promote, rollback):
        command.add_argument("--service", required=True)
    return parser


def _run(
    args: argparse.Namespace, github: GitHub, env: Mapping[str, str], now: float
) -> str:
    if not github.token:
        raise RefusedError("GH_TOKEN is not set")
    if not SERVICE_RE.fullmatch(args.service):
        raise RefusedError("invalid service")
    branch = ProdBranch(github, args.service)
    day = time.strftime("%Y%m%d", time.gmtime(now))
    if args.command == "rollback":
        return branch.rollback(args.tag, day)
    text = args.plan.read_text(encoding="utf-8")
    plan = load_promotion(unseal(text, env, now))
    return branch.promote(plan, day)


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] = os.environ,
    opener: Any = None,
    now: float | None = None,
) -> int:
    """Run one subcommand; a refusal prints one error line and returns 1."""
    args = _parser().parse_args(argv)
    github = GitHub(env.get("GH_TOKEN", ""), opener or default_opener())
    try:
        print(_run(args, github, env, time.time() if now is None else now))
    except (RefusedError, PlanError, RecordError, HttpError) as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
