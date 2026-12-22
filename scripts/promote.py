"""Choose the release that may go to prod (S8.5, issue 461).

* ``locate`` names the last trusted run of ``promote.yml`` that stored what the test
  site served.
* ``select`` adds one observation of the test site, and then looks for the newest
  release on ``main`` that passes every gate. It writes nothing outside its run.

The gates: no open ``hold-prod`` issue; the commit is newer than everything that was
ever deployed to prod; the test site served it for the whole soak, after another commit;
its canary analysis is on in test and prod; every commit up to it was merged by a
trusted person; its artifacts carry the signatures of the trusted build.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml
from _release_http import GitHub, HttpError, Opener, default_opener
from _release_origin import Origin, OriginError
from _release_signatures import SignatureError, Verifier
from _release_signatures import run as run_command
from _site_state import (
    SITES,
    StateError,
    Stretch,
    advance,
    dump,
    load,
    observe,
    soaked,
)
from release_pr import IMAGE_PREFIX, RefusedError, descends
from release_record import ORG, RELEASE_PATH, RecordError, ReleaseRecord, parse

REPOSITORY = f"{ORG}/bootstrap-infrastructure"
WORKFLOW = ".github/workflows/promote.yml"
PROD_BRANCH = "deploy/prod"
HOLD_LABEL = "hold-prod"
SOAK = 2 * 60 * 60
DEPTH = 30
LIBRARY = "vilna-service"
# The first library chart with AnalysisTemplates. Its rule VS26 refuses a chart whose
# last weight is not followed by an analysis step with all three templates.
LIBRARY_FLOOR = (0, 6, 0)
CHART_DIR = "deploy/chart"
CHART_FILES = ("Chart.yaml", "values.yaml", "values-test.yaml", "values-prod.yaml")

EXPECTED_ERRORS = (RefusedError, RecordError, SignatureError, OriginError, HttpError)


# --------------------------------------------------------------- stored state


def _own(source: Mapping[str, Any]) -> bool:
    """Return whether a run used the code of ``main`` of this repository."""
    return (
        source["head_branch"] == "main"
        and source["head_repository_id"] == source["repository_id"]
    )


def _trusted(github: GitHub, run: Mapping[str, Any]) -> bool:
    """Return whether a run executed the ``promote.yml`` of a commit of ``main``.

    The commit is checked too, because a tag may be called ``main`` and hold another
    workflow file.
    """
    path = run["path"].partition("@")[0]
    if path != WORKFLOW or run["event"] not in {"schedule", "workflow_dispatch"}:
        return False
    compared = github.call(
        "GET", f"repos/{REPOSITORY}/compare/main...{run['head_sha']}"
    )
    return compared["status"] in {"identical", "behind"}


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
    for item in usable:
        number = int(item["workflow_run"]["id"])
        run = github.call("GET", f"repos/{REPOSITORY}/actions/runs/{number}")
        if _trusted(github, run):
            return number
    return None


# ------------------------------------------------------------------ the gates


def _merged(base: Any, override: Any) -> Any:
    """Merge two values files like Helm: maps deeply, everything else replaced."""
    if not isinstance(base, dict) or not isinstance(override, dict):
        return override
    changed = {key: _merged(base.get(key), value) for key, value in override.items()}
    return {**base, **changed}


def _at(document: Any, *path: str) -> Any:
    for key in path:
        document = document.get(key) if isinstance(document, dict) else None
    return document


def _library(chart: Any) -> tuple[int, ...] | None:
    """Return the pinned version of the library chart, if there is exactly one."""
    items = _at(chart, "dependencies")
    versions = [
        re.fullmatch(r"([0-9]+)\.([0-9]+)\.([0-9]+)", str(_at(item, "version")))
        for item in (items if isinstance(items, list) else [])
        if _at(item, "name") == LIBRARY and _at(item, "alias") is None
    ]
    pin = versions[0] if len(versions) == 1 else None
    return tuple(int(part) for part in pin.groups()) if pin else None


def analysis_gap(files: Mapping[str, str], env: str) -> str:
    """Return why the canary analysis is not on in ``env``, or ``""``.

    ``files`` are the reviewed files of the chart at the released commit.
    """
    try:
        documents = {name: yaml.safe_load(text) for name, text in files.items()}
    except yaml.YAMLError:
        return "a file of the chart is not valid YAML"
    if (_library(documents["Chart.yaml"]) or (0,)) < LIBRARY_FLOOR:
        floor = ".".join(str(part) for part in LIBRARY_FLOOR)
        return f"the chart does not pin {LIBRARY} {floor} or newer"
    values = _merged(documents["values.yaml"], documents[f"values-{env}.yaml"])
    service = _at(values, LIBRARY)
    if _at(service, "analysis", "enabled") is not True:
        return f"the canary analysis is off in {env}"
    if _at(service, "canary", "trafficRouting", "enabled") is not True:
        return f"the canary gets no measured share of the traffic in {env}"
    rate = _at(service, "analysis", "minRequestRate")
    if type(rate) not in {int, float} or not rate > 0:
        return f"the canary analysis has no minRequestRate in {env}"
    return ""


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

    def releases(self, ref: str) -> list[ReleaseRecord]:
        """Return the release records in the history of ``ref``, newest first."""
        listed = self.github.call(
            "GET",
            f"repos/{self.repo}/commits?sha={ref}&path={RELEASE_PATH}&per_page={DEPTH}",
        )
        records: list[ReleaseRecord] = []
        for item in listed:
            found = self.github.file(self.repo, RELEASE_PATH, item["sha"])
            record = parse(found[0], self.service) if found else None
            if record is not None and record not in records:
                records.append(record)
        return records

    def deployed(self) -> list[str]:
        """Return the commits that were ever deployed to prod; empty at first."""
        try:
            self.github.call("GET", f"repos/{self.repo}/git/ref/heads/{PROD_BRANCH}")
        except HttpError as error:
            if error.status == 404:
                return []
            raise
        records = self.releases(PROD_BRANCH)
        if not records:
            raise RefusedError(f"{PROD_BRANCH} holds no release record")
        return list(dict.fromkeys(item.source_sha for item in records))

    def holds(self) -> list[int]:
        """Return the numbers of the open issues that stop every promotion."""
        issues = self.github.call(
            "GET", f"repos/{self.repo}/issues?state=open&labels={HOLD_LABEL}"
        )
        return [item["number"] for item in issues]

    def _gap(
        self, sha: str, stretches: Sequence[Stretch], deployed: Sequence[str]
    ) -> str:
        """Return the first gate that a commit does not pass, or ``""``."""
        # A commit that was rolled back stays in the history of the branch, so it and
        # everything before it never pass this gate again.
        for other in deployed:
            if not descends(self.github, self.repo, other, sha):
                return f"not newer than {other}, which was deployed to prod"
        waiting = soaked(stretches, sha, SOAK)
        if waiting:
            return f"test: {waiting}"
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

    def select(
        self, records: Sequence[ReleaseRecord], stretches: Sequence[Stretch]
    ) -> tuple[ReleaseRecord | None, list[str]]:
        """Return the release to promote, if any, and one line per decision."""
        holds = self.holds()
        if holds:
            return None, [f"open {HOLD_LABEL} issues: {holds}"]
        deployed = self.deployed()
        notes: list[str] = []
        commits = [item.source_sha for item in records]
        for record in records:
            gap = self._gap(record.source_sha, stretches, deployed)
            if commits.count(record.source_sha) > 1:
                gap = (
                    "main names several artifacts for it, so it is unclear which soaked"
                )
            if not gap:
                self._prove(record)
                return record, [*notes, f"{record.source_sha}: passes every gate"]
            notes.append(f"{record.source_sha}: {gap}")
        return None, notes or ["there is no release yet"]

    def _prove(self, record: ReleaseRecord) -> None:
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


def _stored(path: Path, service: str, now: int) -> list[Stretch]:
    """Return the stored observations; start again when they cannot be used."""
    if not path.is_file():
        print("no earlier observation; the soak starts now")
        return []
    try:
        return load(path.read_text(encoding="utf-8"), service, now)
    except (StateError, UnicodeDecodeError) as error:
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
    records = selector.releases("main")
    commit = _observed(world, args.service, [item.source_sha for item in records])
    now = int(world.now())
    stretches = advance(_stored(args.state_in, args.service, now), commit, now)
    # Stored before any gate, so that a refusal does not cost the soak.
    args.state_out.write_text(dump(args.service, stretches), encoding="utf-8")
    record, notes = selector.select(records, stretches)
    print("\n".join(notes))
    if record is not None:
        args.plan.write_text(json.dumps(asdict(record)), encoding="utf-8")
    _output(args.github_output, "promote", json.dumps(record is not None))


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
