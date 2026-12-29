"""Choose the release that may go to prod (S8.5, issue 461).

* ``locate`` names the last trusted run of ``promote.yml`` that stored what the test
  site served.
* ``select`` adds one observation of the test site, and then checks every gate for the
  release that ``main`` names now. It writes nothing outside its run. While the release
  only has to be served for longer, the same run looks again every 15 minutes: GitHub
  starts a scheduled run hours late or never, and a pause of an hour ends the soak.

Only that one release is a candidate. A release that ``main`` has replaced or withdrawn
is never promoted, however long it was healthy.

The gates: no ``hold-prod`` issue that the owner has not lifted; the commit is on
``main`` and newer than everything that was ever deployed to prod; the deployment in
prod has a verdict; the test site serves the commit now and has done so for the whole
soak, after another commit; its canary analysis is on in test and prod; every commit up
to it was merged by a trusted person; its artifacts carry the signatures of the trusted
build. Only the soak of the very first promotion is shorter, and that of the services
behind the API until ``api`` is a public name of prod.

A service without a public page is judged by the digest of its running image
(``_release_report.py``) and by the smoke test of its deployment. Its chart must run the
checks of ``_dark_gate.py``, and its availability record must be signed.

Two more gates are off until the owner names a service in a repository variable: the
suites of the release against the test site have passed (``DEPLOYED_VERIFY_REQUIRED``),
and so has the cross-service suite (``CROSS_SERVICE_E2E_REQUIRED``).

A branch is resolved to its commit once, because GitHub accepts a tag of the same name.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from _canary_gate import CHART_FILES, analysis_gap
from _dark_gate import GAPS, RECORD_PATH, record_gap
from _deploy_switch import is_deployed
from _holds import HOLD_LABEL, active_holds
from _release_change import ChangeError
from _release_history import Releases
from _release_http import GitHub, HttpError, NotTextError, Opener, default_opener
from _release_report import REPORTED, SERVICES, check_route, running
from _release_signatures import SignatureError, Verifier
from _release_signatures import run as run_command
from _run_plan import PlanError, seal
from _site_probe import SITES, StateError, observe, only
from _soak import SoakError, Stretch, advance, dump, load, soaked
from _verification import (
    PENDING,
    SUCCESS,
    Verdict,
    cross_service,
    deployed,
    required,
)
from prod_branch import (
    PROD_BRANCH,
    ProdBranch,
    Promotion,
)
from release_pr import RefusedError, descends, main_commit, prove
from release_record import ORG, RecordError, ReleaseRecord

REPOSITORY = f"{ORG}/bootstrap-infrastructure"
WORKFLOW = ".github/workflows/promote.yml"
STARTS = frozenset({"schedule", "workflow_dispatch", "workflow_run"})
SOAK = 2 * 60 * 60
# Nobody visits prod before the first promotion, so the owner accepted a shorter soak.
FIRST_SOAK = 30 * 60
# Their only way from outside is the public name `api` of prod. Until this file opens
# it, nobody visits them, so the owner accepted the shorter soak (2026-12-29).
BEHIND_API = frozenset({"api-gateway-service", "user-service"})
PROD_HOSTS = "pulumi/clusters/Pulumi.main.yaml"
# None of these public names leads to one of them.
OTHER_HOSTS = ("apex", "www", "app")
# A rollout has an hour, like in prod, and Argo CD some minutes before it.
LATE = 75 * 60
# The scheduled runs can be 8 hours apart, so three of them may have a bad look.
QUIET = 24 * 60 * 60
PAUSE = 15 * 60
# Enough for a release that was merged just now: rollout, soak and one look more.
WAIT = LATE + SOAK + PAUSE
# Three failed looks in a row are an error, but not yet a gap (_soak.py).
MAX_FAILURES = 3
ARTIFACT_PAGES = 30
CHART_DIR = "deploy/chart"

EXPECTED_ERRORS = (
    RefusedError,
    PlanError,
    RecordError,
    SignatureError,
    ChangeError,
    HttpError,
)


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
    if path != WORKFLOW or run["event"] not in STARTS:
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


def api_is_closed(root: Path) -> bool:
    """Return whether the prod stack surely opens no public name of the API.

    A file that is missing or has another shape is no proof, so the long soak applies.
    """
    try:
        data = yaml.safe_load((root / PROD_HOSTS).read_text(encoding="utf-8"))
        hosts = data["config"]["contabo-clusters:zeroTrust"]["publicHosts"]["hosts"]
    except (OSError, ValueError, yaml.YAMLError, KeyError, TypeError):
        return False
    if not isinstance(hosts, list) or "apex" not in hosts:
        return False
    return all(host in OTHER_HOSTS for host in hosts)


@dataclass(frozen=True)
class Seen:
    """What one run found: both branches, the releases and the test site."""

    main: str
    prod: str | None
    release: ReleaseRecord | None
    commits: Sequence[str]
    stretches: Sequence[Stretch]
    holds: Sequence[int]
    now: int


@dataclass(frozen=True)
class Selector:
    """Applies the gates to the releases of one service."""

    github: GitHub
    verifier: Verifier
    service: str
    # The gates that the owner has switched on for this service.
    verify: bool = False
    e2e: bool = False
    # Whether nobody can reach the service in prod yet.
    unvisited: bool = False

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

    def _state_gap(self, prod: str | None) -> str:
        """Return why the deployed commit may not be replaced yet, or ``""``."""
        if prod is None or ProdBranch(self.github, self.service).state(prod):
            return ""
        return (
            f"{prod} on {PROD_BRANCH} has no verdict; the job `watch` looks at prod in"
            " every run. If it never ends, start `service-rollback.yml`"
        )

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

    def _soak(self, prod: str | None) -> int:
        """Return how long test must have served the release, in seconds.

        For a service that nobody can visit in prod it is the short one. For the others
        only the branch and its tags decide, both read in this look. An error of either
        ends the look. The tags outlive the branch, so an absent branch alone is no
        proof that nothing was ever deployed.
        """
        if self.unvisited or (
            prod is None and not ProdBranch(self.github, self.service).tagged()
        ):
            return FIRST_SOAK
        return SOAK

    def _canary_gap(self, sha: str) -> str:
        files = self._chart(sha)
        gap = GAPS.get(self.service, analysis_gap)
        return gap(files, "test") or gap(files, "prod")

    def _record_gap(self, seen: Seen, sha: str) -> str:
        """Return why the availability record stops the service, or ``""``."""
        if self.service not in REPORTED:
            return ""

        def read(commit: str) -> str | None:
            found = self.github.file(self.releases.repo, RECORD_PATH, commit)
            return found[0] if found else None

        return record_gap(read, [sha, seen.main], seen.now)

    def _chart(self, sha: str) -> dict[str, str]:
        files = {}
        for name in CHART_FILES:
            found = self.github.file(self.releases.repo, f"{CHART_DIR}/{name}", sha)
            if found is None:
                raise RefusedError(f"{sha} has no {CHART_DIR}/{name}")
            files[name] = found[0]
        return files

    def _fixed_gap(self, seen: Seen) -> str:
        """Return the first gate that waiting does not open, or ``""``."""
        if seen.release is None:
            return "main names no release"
        sha = seen.release.source_sha
        if seen.commits.count(sha) > 1:
            return "main names several artifacts for it, so it is unclear which soaked"
        if seen.holds:
            return f"{HOLD_LABEL} issues that the owner has not lifted: {seen.holds}"
        return (
            self._order_gap(sha, seen.main, seen.prod)
            or self._record_gap(seen, sha)
            or self._state_gap(seen.prod)
        )

    def gap(self, seen: Seen, in_test: bool) -> tuple[str, bool]:
        """Return the first gate that the current release does not pass, or ``""``.

        The flag says whether time alone may open it. ``in_test`` says whether the test
        cluster follows the releases at all.
        """
        gap, may_pass = self._gap(seen)
        if gap and seen.release is not None and in_test:
            if not self._was_in_prod(seen, seen.release):
                self.check_test(seen, seen.release)
        return gap, may_pass and in_test

    def _was_in_prod(self, seen: Seen, release: ReleaseRecord) -> bool:
        """Return whether a service with a report has nothing new for prod.

        Its rollout in test ended long ago, and a run looks once and ends. One failed
        run of a CronJob or a restart of the reporter makes that one look unhealthy,
        which is no rollout that hangs. After ``QUIET`` without a good look the run
        fails again. The gate stays shut either way.
        """
        sha = release.source_sha
        return (
            self.service in REPORTED
            and any(
                item.commit == sha and seen.now - item.seen <= QUIET
                for item in seen.stretches
            )
            and sha in self.deployed(seen.prod)
        )

    def _gap(self, seen: Seen) -> tuple[str, bool]:
        fixed = self._fixed_gap(seen)
        if fixed or seen.release is None:
            return fixed, False
        sha = seen.release.source_sha
        canary = self._canary_gap(sha)
        young = soaked(seen.stretches, sha, self._soak(seen.prod), seen.now)
        if young or canary:
            compared = any(item.commit != sha for item in seen.stretches)
            return young or canary, bool(young) and compared and not canary
        suites = self._suites(seen)
        return suites.gap, suites.state == PENDING

    def _suites(self, seen: Seen) -> Verdict:
        """Judge the suites that the owner requires; asked only after the soak."""
        verdict = Verdict(SUCCESS, "")
        if self.verify:
            commit = self._release_commit(seen)
            verdict = deployed(self.github, self.releases.repo, commit, seen.now)
        if self.e2e and not verdict.gap:
            since = seen.stretches[-1].since
            verdict = cross_service(self.github, since, seen.now)
        return verdict

    def _release_commit(self, seen: Seen) -> str:
        """Return the commit of ``main`` that names the current release."""
        return self.releases.history(seen.main, strict=False)[0][0]

    def check_test(self, seen: Seen, release: ReleaseRecord) -> None:
        """Fail the run when the rollout of the current release in test does not end.

        The gates only wait, so a canary that was aborted or is paused in test would
        otherwise stay unnoticed. Prod has ``prod_watch.py`` for this.
        """
        sha = release.source_sha
        if any(
            item.commit == sha and seen.now - item.seen <= LATE
            for item in seen.stretches
        ):
            return
        commit = self._release_commit(seen)
        found = self.github.call("GET", f"repos/{self.releases.repo}/commits/{commit}")
        merged = datetime.fromisoformat(found["commit"]["committer"]["date"])
        minutes = (seen.now - int(merged.timestamp())) // 60
        if minutes * 60 > LATE:
            raise RefusedError(
                f"test does not serve {sha} {minutes} minutes after its merge. Look at"
                " the Rollout and its AnalysisRun in the test cluster, and at the"
                " metrics and the load that the analysis needs"
            )


# ------------------------------------------------------------------- one run


@dataclass(frozen=True)
class World:
    """Everything outside this process."""

    env: Mapping[str, str]
    opener: Opener
    runner: Callable[[Sequence[str]], str]
    now: Callable[[], float]
    sleep: Callable[[float], None] = time.sleep


def _stored(args: argparse.Namespace, now: int) -> tuple[list[Stretch], list[int]]:
    """Return the stored observations and holds; only the first run starts empty.

    An empty start costs more than a new soak: nothing would say any more which commit
    test served before, and the current release could never be promoted.
    """
    if not args.state_run:
        print("no earlier observation; the soak starts now")
        return [], []
    try:
        text = args.state_in.read_text(encoding="utf-8")
        return load(text, args.service, now)
    except (SoakError, OSError, UnicodeDecodeError) as error:
        raise RefusedError(
            f"the observations of run {args.state_run} cannot be used"
            f" ({type(error).__name__}: {error}); start the run again, and delete the"
            f" artifact promotion-state-{args.service} of that run if this stays"
        ) from None


def _observed(
    world: World, root: Path, service: str, named: Sequence[ReleaseRecord]
) -> str | None:
    """Return the released commit that test serves, or ``None``."""
    known = {item.source_sha for item in named}
    try:
        if service in REPORTED:
            check_route(root, service, "test")
            commit = only(running(world.opener, service, "test", named, world.now))
        else:
            commit = observe(world.opener, SITES[service]["test"])
        if commit not in known:
            raise StateError(f"{commit} is not a release on main")
    except StateError as error:
        print(f"test is not healthy: {error}")
        return None
    print(f"test serves {commit}")
    return commit


def _store(path: Path, text: str) -> None:
    """Replace the state file in one step, so that a killed run leaves no half file."""
    draft = path.with_name(f"{path.name}.new")
    draft.write_text(text, encoding="utf-8")
    os.replace(draft, path)


def _output(path: Path, key: str, value: str) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{key}={value}\n")


def _look(
    args: argparse.Namespace,
    world: World,
    selector: Selector,
    known: tuple[Sequence[Stretch], Sequence[int]],
) -> Seen:
    """Read everything once and store the observation."""
    github, releases = selector.github, selector.releases
    main = main_commit(github, releases.repo)
    prod = ProdBranch(github, args.service).head()
    release = releases.record(main)
    named = [item for _commit, item in releases.history(main, strict=False)]
    commits = [item.source_sha for item in dict.fromkeys(named)]
    commit = _observed(world, args.root, args.service, named)
    now = int(world.now())
    before, holds = known
    stretches = advance(before, commit, now)
    # Stored before any gate, so that a refusal does not cost the soak.
    _store(args.state_out, dump(args.service, stretches, holds))
    holds = active_holds(github, releases.repo, holds)
    _store(args.state_out, dump(args.service, stretches, holds))
    return Seen(main, prod, release, commits, stretches, holds, now)


def _kept(
    args: argparse.Namespace,
    known: tuple[Sequence[Stretch], Sequence[int]],
    now: int,
) -> tuple[Sequence[Stretch], Sequence[int]]:
    """Return what a failed look has stored, so that an unhealthy answer counts."""
    if not args.state_out.exists():
        return known
    return load(args.state_out.read_text(encoding="utf-8"), args.service, now)


def _is_final(error: HttpError, failures: int) -> bool:
    """Return whether another look cannot help; a file that is no text is no outage."""
    return isinstance(error, NotTextError) or failures == MAX_FAILURES


def _wait_for(
    args: argparse.Namespace, world: World, selector: Selector
) -> tuple[Seen, str]:
    """Look until time alone changes nothing; return the last look and its gap."""
    now = int(world.now())
    end = now + WAIT
    known: tuple[Sequence[Stretch], Sequence[int]] = _stored(args, now)
    in_test = is_deployed(args.root, args.service, "test")
    failures = 0
    while True:
        try:
            seen = _look(args, world, selector, known)
            gap, may_pass = selector.gap(seen, in_test)
            if seen.release is not None and not gap:
                # ``release.yaml`` may be forged, so the checks of the release are
                # repeated. Here, because an outage must not cost the soak.
                prove(selector.github, selector.verifier, seen.release)
        except HttpError as error:
            failures += 1
            if _is_final(error, failures) or world.now() + PAUSE > end:
                raise
            known = _kept(args, known, int(world.now()))
            print(f"::warning::{error}; looking again")
        else:
            failures, known = 0, (seen.stretches, seen.holds)
            if not may_pass or seen.now + PAUSE > end:
                return seen, gap
            print(f"not yet: {gap}")
        print(f"the next look is in {PAUSE // 60} minutes", flush=True)
        world.sleep(PAUSE)


def _select(args: argparse.Namespace, world: World, github: GitHub) -> None:
    verify, e2e = (
        required(world.env.get(name, ""), args.service, SERVICES)
        for name in ("DEPLOYED_VERIFY_REQUIRED", "CROSS_SERVICE_E2E_REQUIRED")
    )
    verifier = Verifier(args.root, world.runner)
    unvisited = args.service in BEHIND_API and api_is_closed(args.root)
    selector = Selector(github, verifier, args.service, verify, e2e, unvisited)
    seen, gap = _wait_for(args, world, selector)
    release = seen.release
    if release is None or gap:
        print(f"nothing to promote: {gap}")
        _output(args.github_output, "promote", "false")
        return
    print(f"{release.source_sha} passes every gate")
    plan = asdict(Promotion(release, seen.prod))
    args.plan.write_text(seal(plan, world.env, seen.now), encoding="utf-8")
    _output(args.github_output, "promote", "true")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Choose the release for prod.")
    parser.add_argument("--root", type=Path, default=Path(__file__).parents[1])
    commands = parser.add_subparsers(dest="command", required=True)
    locate, select = commands.add_parser("locate"), commands.add_parser("select")
    for command in (locate, select):
        command.add_argument("--service", choices=sorted(SERVICES), required=True)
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
