"""Choose the release that may go to prod (S8.5, issue 461).

* ``locate`` names the last trusted run of ``promote.yml`` that stored what the test
  site served.
* ``select`` adds one observation of the test site, and then checks every gate for the
  release that ``main`` names now. It writes nothing outside its run.

Only that one release is a candidate. A release that ``main`` has replaced or withdrawn
is never promoted, however long it was healthy.

The gates: no open ``hold-prod`` issue; the commit is on ``main`` and newer than
everything that was ever deployed to prod; the test site serves it now and has done so
for the whole soak, after another commit; its canary analysis is on in test and prod;
every commit up to it was merged by a trusted person; its artifacts carry the signatures
of the trusted build.

A branch is resolved to its commit once, because GitHub accepts a tag of the same name.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from _canary_gate import CHART_FILES, analysis_gap
from _release_change import ChangeError
from _release_history import Releases
from _release_http import GitHub, HttpError, Opener, default_opener
from _release_signatures import SignatureError, Verifier
from _release_signatures import run as run_command
from _site_probe import SITES, StateError, observe
from _soak import SoakError, Stretch, advance, dump, load, soaked
from prod_branch import (
    HOLD_LABEL,
    PROD_BRANCH,
    ProdBranch,
    Promotion,
    open_holds,
    run_name,
)
from release_pr import (
    TENANTS_DIR,
    RefusedError,
    descends,
    main_commit,
    prove,
)
from release_record import ORG, RecordError, ReleaseRecord

REPOSITORY = f"{ORG}/bootstrap-infrastructure"
WORKFLOW = ".github/workflows/promote.yml"
SOAK = 2 * 60 * 60
# Longer than the jobs `watch` and `settle` can take together.
WATCHED = 90 * 60
CHART_DIR = "deploy/chart"

EXPECTED_ERRORS = (RefusedError, RecordError, SignatureError, ChangeError, HttpError)


# --------------------------------------------------------------- stored state


def _own(source: Mapping[str, Any]) -> bool:
    """Return whether a run used the code of ``main`` of this repository."""
    return (
        source["head_branch"] == "main"
        and source["head_repository_id"] == source["repository_id"]
    )


def _trusted(github: GitHub, run: Mapping[str, Any], main: str) -> bool:
    """Return whether a run executed the ``promote.yml`` of a commit of ``main``.

    The commit is checked too, because a tag may be called ``main`` and hold another
    workflow file.
    """
    path = run["path"].partition("@")[0]
    if path != WORKFLOW or run["event"] not in {"schedule", "workflow_dispatch"}:
        return False
    ran = run["head_sha"]
    return ran == main or descends(github, REPOSITORY, ran, main)


def trusted_run(github: GitHub, service: str) -> int | None:
    """Return the newest trusted run that stored a state.

    Any workflow on any branch may upload an artifact with the same name.
    """
    found = github.call(
        "GET",
        f"repos/{REPOSITORY}/actions/artifacts"
        f"?name=promotion-state-{service}&per_page=100",
    )
    usable = [
        item
        for item in found["artifacts"]
        if not item["expired"] and _own(item["workflow_run"])
    ]
    usable.sort(key=lambda item: item["created_at"], reverse=True)
    main = main_commit(github, REPOSITORY)
    for item in usable:
        number = int(item["workflow_run"]["id"])
        run = github.call("GET", f"repos/{REPOSITORY}/actions/runs/{number}")
        if _trusted(github, run, main):
            return number
    return None


# ------------------------------------------------------------------ the gates


@dataclass(frozen=True)
class Seen:
    """What one run found: both branches, the releases and the test site."""

    main: str
    prod: str | None
    release: ReleaseRecord | None
    commits: Sequence[str]
    stretches: Sequence[Stretch]
    now: int


@dataclass(frozen=True)
class Selector:
    """Applies the gates to the releases of one service."""

    github: GitHub
    verifier: Verifier
    service: str

    @property
    def releases(self) -> Releases:
        """Return the reader of the releases of the service."""
        return Releases(self.github, self.service)

    def deployed(self, prod: str | None) -> list[str]:
        """Return the commits that were ever deployed to prod; empty at first."""
        if prod is None:
            return []
        found = self.releases.history(prod, strict=True)
        if not found:
            raise RefusedError(f"{PROD_BRANCH} holds no release record")
        return list(dict.fromkeys(record.source_sha for _commit, record in found))

    def _watch_gap(self, seen: Seen) -> str:
        """Return whether the last deployment may still be watched, or ``""``."""
        if seen.prod is None:
            return ""
        path = f"repos/{self.releases.repo}/commits/{seen.prod}"
        date = self.github.call("GET", path)["commit"]["committer"]["date"]
        age = seen.now - datetime.fromisoformat(date).timestamp()
        return "" if age >= WATCHED else "the last deployment is still being watched"

    def _order_gap(self, sha: str, main: str, prod: str | None) -> str:
        """Return why the commit is not the next one for prod, or ``""``."""
        if not descends(self.github, self.releases.repo, sha, main):
            return "it is not on main"
        # A commit that was rolled back stays in the history of the branch, so it and
        # everything before it never pass this gate again.
        for other in self.deployed(prod):
            if not descends(self.github, self.releases.repo, other, sha):
                return f"not newer than {other}, which was deployed to prod"
        return ""

    def _canary_gap(self, sha: str) -> str:
        files = self._chart(sha)
        return analysis_gap(files, "test") or analysis_gap(files, "prod")

    def _chart(self, sha: str) -> dict[str, str]:
        files = {}
        for name in CHART_FILES:
            found = self.github.file(self.releases.repo, f"{CHART_DIR}/{name}", sha)
            if found is None:
                raise RefusedError(f"{sha} has no {CHART_DIR}/{name}")
            files[name] = found[0]
        return files

    def gap(self, seen: Seen) -> str:
        """Return the first gate that the current release does not pass, or ``""``."""
        if seen.release is None:
            return "main names no release"
        sha = seen.release.source_sha
        if seen.commits.count(sha) > 1:
            return "main names several artifacts for it, so it is unclear which soaked"
        holds = open_holds(self.github, self.releases.repo)
        if holds:
            return f"open {HOLD_LABEL} issues: {holds}"
        return (
            self._order_gap(sha, seen.main, seen.prod)
            or self._watch_gap(seen)
            or soaked(seen.stretches, sha, SOAK, seen.now)
            or self._canary_gap(sha)
        )


# ------------------------------------------------------------------- one run


@dataclass(frozen=True)
class World:
    """Everything outside this process."""

    env: Mapping[str, str]
    opener: Opener
    runner: Callable[[Sequence[str]], str]
    now: Callable[[], float]


def _is_deployed(root: Path, service: str) -> bool:
    """Return whether the reviewed catalog deploys the service to prod."""
    text = (root / TENANTS_DIR / f"{service}.yaml").read_text(encoding="utf-8")
    return (yaml.safe_load(text)["tenant"].get("deploy") or {}).get("prod") is True


def _stored(path: Path, service: str, now: int) -> list[Stretch]:
    """Return the stored observations; start again when they cannot be used."""
    if not path.is_file():
        print("no earlier observation; the soak starts now")
        return []
    try:
        return load(path.read_text(encoding="utf-8"), service, now)
    except (SoakError, UnicodeDecodeError) as error:
        print(f"::warning::{type(error).__name__}: {error}; the soak starts again")
        return []


def _observed(world: World, service: str, known: Sequence[str]) -> str | None:
    """Return the released commit that the test site serves, or ``None``."""
    try:
        commit = observe(world.opener, SITES[service]["test"])
        if commit not in known:
            raise StateError(f"{commit} is not a release on main")
    except StateError as error:
        print(f"test is not healthy: {error}")
        return None
    print(f"test serves {commit}")
    return commit


def _output(path: Path, key: str, value: str) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{key}={value}\n")


def _select(args: argparse.Namespace, world: World, github: GitHub) -> None:
    selector = Selector(github, Verifier(args.root, world.runner), args.service)
    releases = selector.releases
    main = main_commit(github, releases.repo)
    prod = ProdBranch(github, args.service).head()
    release = releases.record(main)
    named = [item for _commit, item in releases.history(main, strict=False)]
    commits = [item.source_sha for item in dict.fromkeys(named)]
    commit = _observed(world, args.service, commits)
    now = int(world.now())
    stretches = advance(_stored(args.state_in, args.service, now), commit, now)
    # Stored before any gate, so that a refusal does not cost the soak.
    args.state_out.write_text(dump(args.service, stretches), encoding="utf-8")
    gap = selector.gap(Seen(main, prod, release, commits, stretches, now))
    if release is None or gap:
        print(f"nothing to promote: {gap}")
        _output(args.github_output, "promote", "false")
        return
    # ``release.yaml`` may be forged, so the checks of the release are repeated.
    prove(github, selector.verifier, release)
    print(f"{release.source_sha} passes every gate")
    plan = Promotion(release, prod, run_name(world.env), now)
    args.plan.write_text(plan.dump(), encoding="utf-8")
    _output(args.github_output, "promote", "true")
    # Before that, no cluster follows the branch, and prod serves nothing new.
    watched = _is_deployed(args.root, args.service)
    _output(args.github_output, "watch", "true" if watched else "false")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Choose the release for prod.")
    parser.add_argument("--root", type=Path, default=Path(__file__).parents[1])
    commands = parser.add_subparsers(dest="command", required=True)
    locate, select = commands.add_parser("locate"), commands.add_parser("select")
    for command in (locate, select):
        command.add_argument("--service", choices=sorted(SITES), required=True)
        command.add_argument("--github-output", type=Path, required=True)
    for flag in ("--state-in", "--state-out", "--plan"):
        select.add_argument(flag, type=Path, required=True)
    return parser


def main(argv: Sequence[str] | None = None, world: World | None = None) -> int:
    """Run one subcommand; a refusal prints one error line and returns 1."""
    args = _parser().parse_args(argv)
    world = world or World(os.environ, default_opener(), run_command, time.time)
    github = GitHub(world.env.get("GH_TOKEN", ""), world.opener)
    try:
        if not github.token:
            raise RefusedError("GH_TOKEN is not set")
        if args.command == "locate":
            run = trusted_run(github, args.service)
            _output(args.github_output, "run-id", str(run or ""))
        else:
            _select(args, world, github)
    except EXPECTED_ERRORS as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
