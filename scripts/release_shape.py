"""Only the release App changes ``release.yaml``, and nothing else (S8.3, issue 459).

``service-ci.yml`` runs this for every pull request to ``main`` of a service. It runs
none of its code. A pull request passes when

* it does not touch ``deploy/chart/release.yaml`` and is not from the release App;
* it adds the file as the placeholder of a service that was never released;
* it is from the release App and is one release: one commit, one ordinary file, one
  record that is newer than the one on ``main``. With ``--artifacts`` the image and the
  chart must also be the signed artifacts of the commit that the record names.

With ``--flag-kill`` the App may also open a pull request that only kills flags in one
file of ``deploy/flags`` (_flag_kill.py). ``service-ci.yml`` does not pass it yet: no
service has flags, and nothing opens such a pull request.

Everything is read at the commit of the run, and the pull request once more at the end.

Standard library only: the job installs nothing but cosign. ``--flag-kill`` needs
PyYAML.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from _release_change import Change, ChangeError
from _release_http import GitHub, HttpError, default_opener
from _release_signatures import SignatureError, Verifier
from _release_signatures import run as run_command
from release_pr import RefusedError, descends, main_commit, prove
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
REPO_RE = re.compile(rf"{ORG}/([a-z0-9][a-z0-9-]*)")
EXPECTED_ERRORS = (
    RefusedError,
    ChangeError,
    RecordError,
    SignatureError,
    HttpError,
)


@dataclass(frozen=True)
class Shape:
    """Checks the pull requests of one service."""

    github: GitHub
    service: str
    flag_kill: bool = False

    @property
    def repo(self) -> str:
        """Return the repository of the service."""
        return f"{ORG}/{self.service}"

    def _opener(self, number: int, head: str) -> str:
        """Return who opened the pull request; refuse when it has another commit."""
        pull: Any = self.github.call("GET", f"repos/{self.repo}/pulls/{number}")
        if pull["head"]["sha"] != head or not SHA_RE.fullmatch(head):
            raise RefusedError("the pull request has another commit; its run decides")
        if pull["base"]["ref"] != "main":
            raise RefusedError("the pull request is not for main")
        return str(pull["user"]["login"])

    def check(self, number: int, head: str) -> ReleaseRecord | None:
        """Return the release that the commit makes, if any; raise when not allowed."""
        ours = self._opener(number, head) == RELEASE_BOT
        main = main_commit(self.github, self.repo)
        change = Change(self.github, self.repo, main, head)
        record = None
        if ours and self.flag_kill and RELEASE_PATH not in change.names:
            self._kill(change, main)
        elif ours:
            record = self._release(change, main)
        elif RELEASE_PATH in change.names:
            self._placeholder(change)
        self._opener(number, head)
        return record

    def _placeholder(self, change: Change) -> None:
        """Allow the first ``release.yaml`` of a service, which releases nothing."""
        new = RELEASE_PATH not in change.before
        if not new or change.release_text() != placeholder(self.service):
            raise RefusedError(f"only {RELEASE_BOT} may change {RELEASE_PATH}")

    def _kill(self, change: Change, main: str) -> None:
        """Allow one commit that only switches flags off."""
        from _flag_kill import KillError, check  # Needs PyYAML, a release does not.

        if change.commits != [(change.head, [change.base])] or len(change.names) != 1:
            raise RefusedError("a kill is one commit that changes one file")
        (path,) = change.names
        texts = []
        for commit, files in (
            (change.base, change.before),
            (change.head, change.after),
        ):
            found = self.github.file(self.repo, path, commit)
            if found is None or files.get(path, ("", ""))[0] != "100644":
                raise RefusedError(f"{path} is not an ordinary file")
            texts.append(found[0])
        # An old base may name another control variation than main does.
        current = self.github.file(self.repo, path, main)
        if current is None or current[0] != texts[0]:
            raise RefusedError(f"{path} changed on main; make the kill again")
        try:
            print(f"kills {', '.join(check(path, *texts))}")
        except KillError as error:
            raise RefusedError(str(error)) from error

    def _release(self, change: Change, main: str) -> ReleaseRecord:
        record = parse(change.one_release(), self.service)
        if record is None:
            raise RefusedError("a release may not be the placeholder")
        found = self.github.file(self.repo, RELEASE_PATH, main)
        current = parse(found[0], self.service) if found else None
        if current is not None and not descends(
            self.github, self.repo, current.source_sha, record.source_sha
        ):
            raise RefusedError("the release is not newer than the one on main")
        return record


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Check one service pull request.")
    parser.add_argument("--root", type=Path, default=Path(__file__).parents[1])
    parser.add_argument("--repo", required=True)
    parser.add_argument("--number", type=int, required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--artifacts", action="store_true")
    parser.add_argument("--flag-kill", action="store_true")
    parser.add_argument("--github-output", type=Path, required=True)
    return parser


def _run(
    args: argparse.Namespace, github: GitHub, runner: Callable[[Sequence[str]], str]
) -> ReleaseRecord | None:
    match = REPO_RE.fullmatch(args.repo)
    if match is None or not github.token:
        raise RefusedError(f"needs a repository of {ORG} and GH_TOKEN")
    record = Shape(github, match.group(1), args.flag_kill).check(args.number, args.head)
    if record is not None and args.artifacts:
        prove(github, Verifier(args.root, runner), record)
    return record


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] = os.environ,
    opener: Any = None,
    runner: Callable[[Sequence[str]], str] = run_command,
) -> int:
    """Exit 0 when the pull request may be merged, 1 when not."""
    args = _parser().parse_args(argv)
    github = GitHub(env.get("GH_TOKEN", ""), opener or default_opener())
    try:
        record = _run(args, github, runner)
    except EXPECTED_ERRORS as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    print(f"releases {record.source_sha}" if record else "releases nothing")
    with args.github_output.open("a", encoding="utf-8") as handle:
        handle.write(f"release={'true' if record else 'false'}\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
