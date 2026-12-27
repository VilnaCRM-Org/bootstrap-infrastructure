#!/usr/bin/env python3
"""Check ``deploy/flags/<env>.yaml`` of a service (S9.6, S9.10, S37.10).

* ``files`` checks a file on disk, with ``--base`` also the change from another one.
* ``pull`` is the required check ``Flags lint`` of a service (flags-lint.yml). It reads
  the files of a pull request over the GitHub API and runs none of its code. A pull
  request of the release App may only be the exact kill that flag_kill.py writes.

The rules are in docs/experiments.md.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess  # nosec B404
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import _flag_rules as rules
import _json_schema
from _flag_change import FLAG_PATHS, one_flag_file
from _flag_file import FlagFile, FlagFileError, read, same
from _flag_kill_shape import is_kill, kill_text
from _release_change import Change, ChangeError
from _release_http import GitHub, HttpError, default_opener
from release_pr import RefusedError, main_commit
from release_record import ORG
from release_shape import RELEASE_BOT, REPO_RE

# flag-kill.yml and components/ab-analysis accept no longer key.
MAX_NAME = 100
FLAG_NAME_RE = re.compile(r"([a-z0-9][a-z0-9-]*)\.[a-z0-9][a-z0-9-]*")
# Words around a name that belong to a longer one: `a.new` is not in `a.new-page`.
WORD = "A-Za-z0-9_-"
NOT_CODE = (":(exclude)deploy/flags", ":(exclude)*.md")
EXPECTED_ERRORS = (FlagFileError, RefusedError, ChangeError, HttpError)

Search = Callable[[str], list[str]]


def no_code(name: str) -> list[str]:
    """Refuse to say that a removed flag is unused when there is no code to look at."""
    raise RefusedError(f"{name} was removed; name the code with --code")


def search_in(repository: Path, revision: str) -> Search:
    """Return a search for a flag in the files of one commit; it checks nothing out."""

    def search(name: str) -> list[str]:
        key = name.replace(".", "[.]")
        pattern = f"(^|[^.{WORD}]){key}($|[^{WORD}])"
        command = ["git", "-C", str(repository), "grep", "-lE", "-e", pattern]
        done = subprocess.run(  # nosec B603
            [*command, revision, "--", ".", *NOT_CODE],
            capture_output=True,
            text=True,
            check=False,
        )
        # 1 means that nothing was found.
        if done.returncode not in {0, 1}:
            raise RefusedError(f"cannot search the code: {done.stderr.strip()}")
        return [line.partition(":")[2] for line in done.stdout.splitlines()]

    return search


@dataclass(frozen=True)
class Linter:
    """The rules for one file of one service."""

    service: str
    place: rules.Place
    search: Search = no_code

    def check(self, head: FlagFile, base: FlagFile | None = None) -> list[str]:
        """Return every problem of the file, each with the name of the flag."""
        old = base.flags if base else {}
        changed = _changed(old, head.flags)
        # A kill must not wait for the repair of another flag.
        if changed and all(self._killed(old, head.flags, name) for name in changed):
            return []
        found = [
            f"{name}: {problem}"
            for name, flag in head.flags.items()
            for problem in self._flag(name, flag, old)
        ]
        # Without a file to compare with, nobody knows which steps are new.
        if base is not None:
            found += self._fresh(head.flags, old)
        removed = [name for name in changed if name not in head.flags]
        return [*found, *self._still_used(removed)]

    def _still_used(self, removed: Sequence[str]) -> Iterator[str]:
        for name in removed:
            for file in self.search(name):
                yield f"{name}: is removed, but {file} still uses it"

    def _killed(
        self, old: Mapping[str, Any], new: Mapping[str, Any], name: str
    ) -> bool:
        """Return whether a well-formed flag is now in the kill shape."""
        flags = old.get(name), new.get(name)
        if None in flags or any(rules.structure(name, flag) for flag in flags):
            return False
        return is_kill(*flags, name, self.place.env)

    def _flag(self, name: str, flag: Any, old: Mapping[str, Any]) -> list[str]:
        match = FLAG_NAME_RE.fullmatch(name)
        if match is None or match.group(1) != self.service or len(name) > MAX_NAME:
            form = f"{self.service}.<flag> in small letters"
            return [f"the name must be {form}, at most {MAX_NAME} characters"]
        found = rules.structure(name, flag)
        if found or self._killed(old, {name: flag}, name):
            return found
        if "experiment" in flag:
            found = rules.experiment(name, flag, self.place)
        before = old.get(name)
        if before is not None and not self._malformed(name, before) and not found:
            at_rest = is_kill(before, before, name, self.place.env)
            found = rules.transition(before, flag, at_rest, self.place)
        return found + rules.exposure(name, flag, self.place)

    def _fresh(self, new: Mapping[str, Any], old: Mapping[str, Any]) -> Iterator[str]:
        """Check the steps of the flags that ``transition`` could not compare."""
        for name, flag in new.items():
            before = old.get(name)
            compared = before is not None and not self._malformed(name, before)
            if not compared and not rules.structure(name, flag):
                for problem in rules.new_steps(before, flag, self.place):
                    yield f"{name}: {problem}"

    def _malformed(self, name: str, flag: Any) -> bool:
        """Return whether a flag of the base cannot be compared."""
        return bool(rules.structure(name, flag)) or (
            "experiment" in flag
            and bool(_json_schema.problems(flag["experiment"], rules.EXPERIMENT_SCHEMA))
        )


def _changed(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[str]:
    """Return the names of the flags that were added, removed or changed."""
    # No flag is `False`, so it stands for one that is not there.
    return [
        name
        for name in {**old, **new}
        if not same(old.get(name, False), new.get(name, False))
    ]


def only_kill(base: FlagFile, head: FlagFile, env: str) -> list[str]:
    """Return a problem unless the change is exactly one kill of flag_kill.py."""
    for name, flag in base.flags.items():
        if rules.structure(name, flag) or same(flag, head.flags.get(name)):
            continue
        if kill_text(base, name, env) == head.text:
            return []
    return ["the release App may only write the exact kill of one flag"]


def signed(path: Path | None, service: str) -> bool:
    """Return whether the availability record covers the service (S36.44)."""
    if path is None:
        return False
    document = read(path.read_text(encoding="utf-8")).flags
    found = _json_schema.problems(document, _json_schema.load("availability-record"))
    if found:
        raise RefusedError(f"the availability record is not valid: {'; '.join(found)}")
    return service in document["services"]


@dataclass(frozen=True)
class Pull:
    """Checks the flag files of one pull request."""

    github: GitHub
    service: str
    record: Path | None
    search: Search
    now: datetime

    def check(self, number: int, head: str) -> list[str]:
        """Return the problems of the pull request at exactly this commit."""
        repo = f"{ORG}/{self.service}"
        pull: Any = self.github.call("GET", f"repos/{repo}/pulls/{number}")
        if pull["head"]["sha"] != head or pull["base"]["ref"] != "main":
            raise RefusedError("the pull request has another commit or target")
        change = Change(self.github, repo, main_commit(self.github, repo), head)
        touched = [env for env, path in FLAG_PATHS.items() if path in change.names]
        ours = pull["user"]["login"] == RELEASE_BOT
        if ours and touched:
            one_flag_file(change)
        return [
            f"{FLAG_PATHS[env]}: {problem}"
            for env in touched
            for problem in self._file(change, env, ours)
        ]

    def _file(self, change: Change, env: str, ours: bool) -> list[str]:
        path = FLAG_PATHS[env]
        texts = [
            (self.github.file(change.repo, path, commit) or ("",))[0]
            for commit in (change.base, change.head)
        ]
        if change.after.get(path, ("100644",))[0] != "100644":
            return ["must be an ordinary file"]
        base, head = _readable(texts[0]), read(texts[1])
        if ours:
            return only_kill(base or FlagFile(), head, env)
        place = rules.Place(env, self.now, signed(self.record, self.service))
        return Linter(self.service, place, self.search).check(head, base)


def _readable(text: str) -> FlagFile | None:
    """Return the file, or ``None``: a broken file on main must be repairable."""
    try:
        return read(text)
    except FlagFileError:
        return None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Check the flag files of a service.")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--availability-record",
        type=Path,
        help="signed record of S36.44; without it more than 5 percent fails",
    )
    common.add_argument("--code", type=Path, help="git repository with the code")
    common.add_argument("--code-revision", default="HEAD")
    commands = parser.add_subparsers(dest="command", required=True)
    files = commands.add_parser("files", parents=[common])
    files.add_argument("--service", required=True)
    files.add_argument("--environment", choices=list(FLAG_PATHS), required=True)
    files.add_argument("--base", type=Path, help="the file before the change")
    files.add_argument("file", type=Path)
    pull = commands.add_parser("pull", parents=[common])
    pull.add_argument("--repo", required=True)
    pull.add_argument("--number", type=int, required=True)
    pull.add_argument("--head", required=True)
    return parser


def _run(args: argparse.Namespace, github: GitHub, now: datetime) -> list[str]:
    search = search_in(args.code, args.code_revision) if args.code else no_code
    record = args.availability_record
    if args.command == "files":
        place = rules.Place(args.environment, now, signed(record, args.service))
        base = read(args.base.read_text(encoding="utf-8")) if args.base else None
        head = read(args.file.read_text(encoding="utf-8"))
        return Linter(args.service, place, search).check(head, base)
    match = REPO_RE.fullmatch(args.repo)
    if match is None or not github.token:
        raise RefusedError(f"needs a repository of {ORG} and GH_TOKEN")
    pull = Pull(github, match.group(1), record, search, now)
    return pull.check(args.number, args.head)


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] = os.environ,
    opener: Any = None,
    now: datetime | None = None,
) -> int:
    """Exit 0 when every rule holds, 1 when not."""
    args = _parser().parse_args(argv)
    github = GitHub(env.get("GH_TOKEN", ""), opener or default_opener())
    try:
        found = _run(args, github, now or datetime.now(timezone.utc))
    except EXPECTED_ERRORS as error:
        found = [str(error)]
    for problem in found:
        print(f"::error::{problem}", file=sys.stderr)
    if not found:
        print("the flag files are valid")
    return 1 if found else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
