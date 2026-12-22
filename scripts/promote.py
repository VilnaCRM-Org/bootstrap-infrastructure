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
import json
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from _canary_gate import CHART_FILES, analysis_gap
from _release_http import GitHub, HttpError, Opener, default_opener
from _release_origin import Origin, OriginError
from _release_signatures import SignatureError, Verifier
from _release_signatures import run as run_command
from _site_probe import SITES, StateError, observe
from _soak import SoakError, Stretch, advance, dump, load, soaked
from release_pr import IMAGE_PREFIX, RefusedError, descends, main_commit
from release_record import ORG, RELEASE_PATH, RecordError, ReleaseRecord, parse

REPOSITORY = f"{ORG}/bootstrap-infrastructure"
WORKFLOW = ".github/workflows/promote.yml"
PROD_BRANCH = "deploy/prod"
HOLD_LABEL = "hold-prod"
SOAK = 2 * 60 * 60
DEPTH = 30
ARTIFACT_PAGES = 30
CHART_DIR = "deploy/chart"

EXPECTED_ERRORS = (RefusedError, RecordError, SignatureError, OriginError, HttpError)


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

    Any workflow on any branch may upload an artifact with the same name. However many
    there are, they never hide the trusted one: a run that finds none starts empty, so
    the search ends only after the last page, and too many pages are an error.
    """
    main = main_commit(github, REPOSITORY)
    for page in range(1, ARTIFACT_PAGES + 1):
        # GitHub lists the newest artifacts first.
        found = github.call(
            "GET",
            f"repos/{REPOSITORY}/actions/artifacts"
            f"?name=promotion-state-{service}&per_page=100&page={page}",
        )["artifacts"]
        usable = [
            item for item in found if not item["expired"] and _own(item["workflow_run"])
        ]
        usable.sort(key=lambda item: item["created_at"], reverse=True)
        for item in usable:
            number = int(item["workflow_run"]["id"])
            run = github.call("GET", f"repos/{REPOSITORY}/actions/runs/{number}")
            if _trusted(github, run, main):
                return number
        if len(found) < 100:
            return None
    raise RefusedError(
        f"too many foreign artifacts are called promotion-state-{service}; delete them"
    )


# ------------------------------------------------------------------ the gates


@dataclass(frozen=True)
class Seen:
    """What one run found: ``main`` of the service, its releases and the test site."""

    main: str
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
    def repo(self) -> str:
        """Return the repository of the service."""
        return f"{ORG}/{self.service}"

    def record(self, commit: str) -> ReleaseRecord | None:
        """Return the release that ``release.yaml`` names at ``commit``."""
        found = self.github.file(self.repo, RELEASE_PATH, commit)
        return parse(found[0], self.service) if found else None

    def history(self, head: str, *, strict: bool) -> list[ReleaseRecord]:
        """Return the releases up to ``head``, newest first.

        An unreadable record is an error when ``strict``, and is skipped otherwise.
        """
        listed = self.github.call(
            "GET",
            f"repos/{self.repo}/commits"
            f"?sha={head}&path={RELEASE_PATH}&per_page={DEPTH}",
        )
        records: list[ReleaseRecord] = []
        for item in listed:
            try:
                record = self.record(item["sha"])
            except RecordError:
                if strict:
                    raise
                continue
            if record is not None and record not in records:
                records.append(record)
        return records

    def deployed(self) -> list[str]:
        """Return the commits that were ever deployed to prod; empty at first."""
        head = self.github.branch(self.repo, PROD_BRANCH)
        if head is None:
            return []
        records = self.history(head, strict=True)
        if not records:
            raise RefusedError(f"{PROD_BRANCH} holds no release record")
        return list(dict.fromkeys(item.source_sha for item in records))

    def holds(self) -> list[int]:
        """Return the numbers of the open issues that stop every promotion."""
        issues = self.github.call(
            "GET", f"repos/{self.repo}/issues?state=open&labels={HOLD_LABEL}"
        )
        return [item["number"] for item in issues]

    def _order_gap(self, sha: str, main: str) -> str:
        """Return why the commit is not the next one for prod, or ``""``."""
        if not descends(self.github, self.repo, sha, main):
            return "it is not on main"
        # A commit that was rolled back stays in the history of the branch, so it and
        # everything before it never pass this gate again.
        for other in self.deployed():
            if not descends(self.github, self.repo, other, sha):
                return f"not newer than {other}, which was deployed to prod"
        return ""

    def _canary_gap(self, sha: str) -> str:
        files = self._chart(sha)
        return analysis_gap(files, "test") or analysis_gap(files, "prod")

    def _chart(self, sha: str) -> dict[str, str]:
        files = {}
        for name in CHART_FILES:
            found = self.github.file(self.repo, f"{CHART_DIR}/{name}", sha)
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
        holds = self.holds()
        if holds:
            return f"open {HOLD_LABEL} issues: {holds}"
        return (
            self._order_gap(sha, seen.main)
            or soaked(seen.stretches, sha, SOAK, seen.now)
            or self._canary_gap(sha)
        )

    def prove(self, record: ReleaseRecord) -> None:
        """Repeat the checks of the release, because ``release.yaml`` may be forged."""
        Origin(self.github, self.repo).check(record.source_sha)
        self.verifier.verify(
            self.service,
            record.source_sha,
            f"{IMAGE_PREFIX}/{self.service}",
            record.image_digest,
            f"{IMAGE_PREFIX}/charts/{self.service}@{record.chart_digest}",
        )


# ------------------------------------------------------------------- one run


@dataclass(frozen=True)
class World:
    """Everything outside this process."""

    env: Mapping[str, str]
    opener: Opener
    runner: Callable[[Sequence[str]], str]
    now: Callable[[], float]


def _stored(args: argparse.Namespace, now: int) -> list[Stretch]:
    """Return the stored observations; only a run that has none starts empty.

    An empty start costs more than a new soak: nothing would say any more which commit
    test served before, and the current release could never be promoted.
    """
    if not args.state_run:
        print("no earlier observation; the soak starts now")
        return []
    try:
        text = args.state_in.read_text(encoding="utf-8")
        return load(text, args.service, now)
    except (SoakError, OSError, UnicodeDecodeError) as error:
        raise RefusedError(
            f"the observations of run {args.state_run} cannot be used"
            f" ({type(error).__name__}: {error}); start the run again, and delete the"
            f" artifact promotion-state-{args.service} of that run if this stays"
        ) from None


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
    main = main_commit(github, selector.repo)
    release = selector.record(main)
    commits = [item.source_sha for item in selector.history(main, strict=False)]
    commit = _observed(world, args.service, commits)
    now = int(world.now())
    stretches = advance(_stored(args, now), commit, now)
    # Stored before any gate, so that a refusal does not cost the soak.
    args.state_out.write_text(dump(args.service, stretches), encoding="utf-8")
    gap = selector.gap(Seen(main, release, commits, stretches, now))
    if release is None or gap:
        print(f"nothing to promote: {gap}")
        _output(args.github_output, "promote", "false")
        return
    selector.prove(release)
    print(f"{release.source_sha} passes every gate")
    args.plan.write_text(json.dumps(asdict(release)), encoding="utf-8")
    _output(args.github_output, "promote", "true")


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
    select.add_argument("--state-run", required=True)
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
