"""Only the release App changes ``release.yaml``, and nothing else (S8.3, issue 459).

``service-ci.yml`` runs this for every pull request to ``main`` of a service. It reads
the pull request through the API and runs none of its code. A pull request passes when

* it does not touch ``deploy/chart/release.yaml`` and is not from the release App;
* it adds the file as the placeholder of a service that was never released;
* it is from the release App and is exactly one release: one signed commit of the App,
  one ordinary file, one new record whose commit is the name of the branch.

Standard library only: the job installs nothing.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from _release_http import GitHub, HttpError, default_opener
from release_record import (
    ORG,
    RELEASE_PATH,
    SHA_RE,
    RecordError,
    ReleaseRecord,
    parse,
    placeholder,
)

RELEASE_BOT = "vilna-release[bot]"
# GitHub commits as this account when an App writes through the API, and signs it.
API_COMMITTER = "web-flow"
REPO_RE = re.compile(rf"{ORG}/([a-z0-9][a-z0-9-]*)")
PAGE = 100
MAX_FILES = 3000  # GitHub lists no more


class ShapeError(Exception):
    """The pull request must not be merged; the message says why."""


@dataclass(frozen=True)
class Shape:
    """Checks the pull requests of one service."""

    github: GitHub
    service: str

    @property
    def repo(self) -> str:
        """Return the repository of the service."""
        return f"{ORG}/{self.service}"

    def _get(self, path: str) -> Any:
        return self.github.call("GET", f"repos/{self.repo}/{path}")

    def check(self, number: int, head: str) -> str:
        """Return why the pull request at ``head`` is allowed; raise when it is not."""
        pull = self._get(f"pulls/{number}")
        if pull["head"]["sha"] != head or not SHA_RE.fullmatch(head):
            raise ShapeError("the pull request has a newer commit; its run decides")
        files = self._files(number, pull["changed_files"])
        ours = pull["user"]["login"] == RELEASE_BOT
        names = {item["filename"] for item in files}
        names |= {item.get("previous_filename") for item in files}
        if ours:
            return self._release(pull, files)
        if RELEASE_PATH not in names:
            return f"does not touch {RELEASE_PATH}"
        return self._placeholder(pull, files)

    def _files(self, number: int, count: int) -> list[dict[str, Any]]:
        """Return every changed file; an incomplete list proves nothing."""
        if count > MAX_FILES:
            raise ShapeError(f"more than {MAX_FILES} files changed")
        files: list[dict[str, Any]] = []
        for page in range(1, count // PAGE + 2):
            query = f"per_page={PAGE}&page={page}"
            files += self._get(f"pulls/{number}/files?{query}")
        if len(files) != count:
            raise ShapeError("the list of changed files is incomplete")
        return files

    def _text(self, commit: str) -> str | None:
        """Return ``release.yaml`` at a commit; it must be an ordinary file."""
        found = self.github.file(self.repo, RELEASE_PATH, commit)
        if found is None:
            return None
        folder = RELEASE_PATH.rpartition("/")[0]
        tree = self._get(f"git/trees/{commit}:{folder}")["tree"]
        name = RELEASE_PATH.rpartition("/")[2]
        if [item["mode"] for item in tree if item["path"] == name] != ["100644"]:
            raise ShapeError(f"{RELEASE_PATH} is not an ordinary file")
        return found[0]

    def _placeholder(self, pull: Mapping[str, Any], files: list[dict[str, Any]]) -> str:
        """Allow the first ``release.yaml`` of a service, which releases nothing."""
        added = [
            item["filename"]
            for item in files
            if item["status"] == "added" and item["filename"] == RELEASE_PATH
        ]
        if added and self._text(pull["head"]["sha"]) == placeholder(self.service):
            return "adds the placeholder of a service without a release"
        raise ShapeError(f"only {RELEASE_BOT} may change {RELEASE_PATH}")

    def _release(self, pull: Mapping[str, Any], files: list[dict[str, Any]]) -> str:
        changed = [(item["filename"], item["status"]) for item in files]
        if changed != [(RELEASE_PATH, "modified")]:
            raise ShapeError(f"a release changes only {RELEASE_PATH}")
        base, head = pull["base"], pull["head"]
        source = (head["repo"] or {}).get("full_name")
        if (base["ref"], source) != ("main", self.repo):
            raise ShapeError("a release goes from this repository to main")
        self._one_app_commit(pull)
        record = self._record(self._text(head["sha"]))
        if head["ref"] != f"release/{record.source_sha}":
            raise ShapeError("the branch is not named like the released commit")
        if self._text(base["sha"]) == record.render():
            raise ShapeError("the release is already on main")
        return f"releases {record.source_sha}"

    def _record(self, text: str | None) -> ReleaseRecord:
        record = parse(text or "", self.service)
        if record is None:
            raise ShapeError("a release may not be the placeholder")
        return record

    def _one_app_commit(self, pull: Mapping[str, Any]) -> None:
        """Refuse a commit that somebody else pushed to the branch of the App."""
        commits = self._get(f"pulls/{pull['number']}/commits?per_page={PAGE}")
        found = [
            (
                item["sha"],
                (item["author"] or {}).get("login"),
                (item["committer"] or {}).get("login"),
                item["commit"]["verification"]["verified"],
            )
            for item in commits
        ]
        if found != [(pull["head"]["sha"], RELEASE_BOT, API_COMMITTER, True)]:
            raise ShapeError("a release is one commit, made and signed by the App")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Check one service pull request.")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--number", type=int, required=True)
    parser.add_argument("--head", required=True)
    return parser


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] = os.environ,
    opener: Any = None,
) -> int:
    """Exit 0 when the pull request may be merged, 1 when not."""
    args = _parser().parse_args(argv)
    github = GitHub(env.get("GH_TOKEN", ""), opener or default_opener())
    match = REPO_RE.fullmatch(args.repo)
    try:
        if match is None or not github.token:
            raise ShapeError(f"needs a repository of {ORG} and GH_TOKEN")
        reason = Shape(github, match.group(1)).check(args.number, args.head)
    except (ShapeError, RecordError, HttpError) as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    print(reason)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
