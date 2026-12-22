"""Move ``deploy/prod`` of a service (S8.7, issue 463).

The branch holds only ``deploy/chart/release.yaml``, and Argo CD of the prod cluster
reads only that file. Every deployment is one new commit on it with a protected tag
``prod/<YYYYMMDD>.<n>``. The branch never moves back: GitHub refuses a commit that does
not follow the current one, so two runs cannot overwrite each other.

The branch has no history of ``main`` and no workflow file, so nothing on it can run.

Standard library only: the job that holds the App token installs nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from _release_history import Releases
from _release_http import GitHub, HttpError, default_opener
from release_pr import RefusedError, main_commit
from release_record import RELEASE_PATH, SERVICE_RE, RecordError, ReleaseRecord

PROD_BRANCH = "deploy/prod"
TAG_RE = re.compile(r"refs/tags/prod/([0-9]{8})\.([1-9][0-9]*)")
PAGE = 100


@dataclass(frozen=True)
class Promotion:
    """A verified release, and the commit of ``deploy/prod`` it was verified for."""

    record: ReleaseRecord
    prod: str | None

    def dump(self) -> str:
        """Return the plan file."""
        return json.dumps(asdict(self))


def load_promotion(text: str) -> Promotion:
    """Read a plan that an earlier job of the same run wrote."""
    document = json.loads(text)
    return Promotion(ReleaseRecord(**document["record"]), document["prod"])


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

    def tags(self) -> dict[str, str]:
        """Return every ``prod/*`` tag and the commit that it names."""
        found: dict[str, str] = {}
        page = 1
        while True:
            query = f"per_page={PAGE}&page={page}"
            listed = self._call("GET", f"matching-refs/tags/prod/?{query}")
            new = {
                item["ref"]: item["object"]["sha"]
                for item in listed
                if TAG_RE.fullmatch(item["ref"]) and item["ref"] not in found
            }
            if not new:
                return found
            found |= new
            page += 1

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

    def advance(self, parent: str | None, record: ReleaseRecord, message: str) -> str:
        """Add one commit that holds only ``record``; return it."""
        entry = {"path": RELEASE_PATH, "mode": "100644", "type": "blob"}
        entry["content"] = record.render()
        tree = self._call("POST", "trees", {"tree": [entry]})["sha"]
        commit = {
            "message": message,
            "tree": tree,
            "parents": [parent] if parent else [],
        }
        sha = str(self._call("POST", "commits", commit)["sha"])
        if parent is None:
            ref = f"refs/heads/{PROD_BRANCH}"
            self._call("POST", "refs", {"ref": ref, "sha": sha})
        else:
            update = {"sha": sha, "force": False}
            self._call("PATCH", f"refs/heads/{PROD_BRANCH}", update)
        return sha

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
        source = plan.record.source_sha
        commit = self.advance(head, plan.record, f"chore(#463): deploy {source}")
        return f"{source} goes to prod as {self.tag(commit, day)}"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Move deploy/prod of a service.")
    commands = parser.add_subparsers(dest="command", required=True)
    promote = commands.add_parser("promote")
    promote.add_argument("--service", required=True)
    promote.add_argument("--plan", type=Path, required=True)
    return parser


def _run(args: argparse.Namespace, github: GitHub, day: str) -> str:
    if not github.token:
        raise RefusedError("GH_TOKEN is not set")
    if not SERVICE_RE.fullmatch(args.service):
        raise RefusedError("invalid service")
    plan = load_promotion(args.plan.read_text(encoding="utf-8"))
    return ProdBranch(github, args.service).promote(plan, day)


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] = os.environ,
    opener: Any = None,
    now: float | None = None,
) -> int:
    """Run one subcommand; a refusal prints one error line and returns 1."""
    args = _parser().parse_args(argv)
    github = GitHub(env.get("GH_TOKEN", ""), opener or default_opener())
    day = time.strftime("%Y%m%d", time.gmtime(now))
    try:
        print(_run(args, github, day))
    except (RefusedError, RecordError, HttpError) as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
