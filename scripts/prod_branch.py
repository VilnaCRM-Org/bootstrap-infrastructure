"""Move ``deploy/prod`` of a service (S8.7, issue 463).

The branch holds only ``deploy/chart/release.yaml``, and Argo CD of the prod cluster
reads only that file. Every deployment is one new commit on it with a protected tag
``prod/<YYYYMMDD>.<n>``. The branch never moves back: GitHub refuses a commit that does
not follow the current one, so two runs cannot overwrite each other. A rollback is a new
commit too; it repeats the record of an earlier tag.

A ``hold-prod`` issue stops every promotion, up to the moment before the write. It
never stops a rollback.

Every commit of the branch has one state, which can be read from the branch and its
protected tags alone (S8.8). Only a head with a known state may be replaced by a
promotion; a rollback may replace any.

* ``healthy``: the tag ``prod/healthy-<commit>`` exists;
* ``failed``: the tag ``prod/failed-<commit>`` exists. Nothing was put back, because
  there was nothing older or because the commit was a rollback itself;
* unknown: anything else, a rollback too. ``prod_watch.py`` watches such a head until it
  has a verdict.

A release that failed, or that a rollback has replaced, never comes back.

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

from _holds import HOLD_LABEL, active_holds
from _release_history import Releases
from _release_http import GitHub, HttpError, default_opener
from _release_origin import PROD_BRANCH
from _run_plan import PlanError, unseal
from release_pr import RefusedError, descends, main_commit
from release_record import RELEASE_PATH, SERVICE_RE, RecordError, ReleaseRecord

TAG_RE = re.compile(r"refs/tags/prod/([0-9]{8})\.([1-9][0-9]*)")
PAGE = 100
HEALTHY, FAILED = "healthy", "failed"


# Commits of the branch and their releases, newest first.
Line = Sequence[tuple[str, ReleaseRecord]]


class NothingOlderError(RefusedError):
    """There is no release that a rollback could take."""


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

    def tagged(self) -> bool:
        """Return whether any deployment or verdict was ever tagged."""
        return bool(self._refs())

    def state(self, commit: str) -> str:
        """Return the state of a commit of the branch, ``""`` when it is unknown."""
        refs = self._refs()
        for state in (HEALTHY, FAILED):
            if refs.get(f"refs/tags/prod/{state}-{commit}") == commit:
                return state
        return ""

    def is_rollback(self, commit: str) -> bool:
        """Return whether a commit repeats the record of an earlier deployment."""
        records = [item for _sha, item in self.releases.history(commit, strict=True)]
        return records[:1] != [] and records[0] in records[1:]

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
        holds = active_holds(self.github, self.releases.repo)
        if holds:
            raise RefusedError(f"{HOLD_LABEL} issues: {holds}")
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
        found = self._target(name, head, current)
        if found is None or found == current:
            raise NothingOlderError("there is no other tagged release to go back to")
        tag = self._move(head, self._prepare(head, found), day)
        return f"{current.source_sha} is replaced by {found.source_sha} as {tag}"

    def _target(
        self, name: str, head: str, current: ReleaseRecord
    ) -> ReleaseRecord | None:
        """Return the release of the tag ``name``, or without it the one before."""
        line = self.releases.history(head, strict=True)
        withdrawn = self._withdrawn(line)
        if not name:
            usable = [item for item in line if item[1] not in withdrawn]
            return self._previous(usable, current)
        found = self._tagged(name, line)
        if found in withdrawn:
            raise RefusedError(f"{name} failed in prod or was rolled back")
        return found

    def withdrawn(self, head: str) -> list[ReleaseRecord]:
        """Return the releases that failed or were rolled back, the oldest first."""
        return self._withdrawn(self.releases.history(head, strict=True))

    def _withdrawn(self, line: Line) -> list[ReleaseRecord]:
        """Return the releases that failed or that a rollback has replaced.

        A rollback that failed says nothing about its release, which was healthy before.
        """
        refs = self._refs()
        seen: list[ReleaseRecord] = []
        found = []
        for commit, record in reversed(line):
            if record in seen:
                found.append(seen[-1])
            elif refs.get(f"refs/tags/prod/{FAILED}-{commit}") == commit:
                found.append(record)
            seen.append(record)
        return found

    def _tagged(self, name: str, line: Line) -> ReleaseRecord:
        """Return the record of a ``prod/*`` tag on the branch."""
        commit = self.tags().get(f"refs/tags/{name}")
        for sha, record in line:
            if sha == commit:
                return record
        raise RefusedError(f"{PROD_BRANCH} has no such tag prod/<date>.<number>")

    def _previous(self, line: Line, current: ReleaseRecord) -> ReleaseRecord | None:
        """Return the newest tagged release that is older than ``current``."""
        tagged = set(self.tags().values())
        repo, sha = self.releases.repo, current.source_sha
        for commit, record in line:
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
