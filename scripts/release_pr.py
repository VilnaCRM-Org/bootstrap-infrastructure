"""Find, verify and propose new releases of the services (S6.3, issue 438).

* ``plan`` looks for the newest published commit of every service of the tenant
  catalog, checks who merged its history, verifies its signatures and attestations and
  writes one plan per service. It needs no write token. A refused service does not
  stop the others. A build that lacks the files of the last release is only reported.
  With ``--wait true`` it looks again for some hours until there is a release.
* ``open`` opens the release pull request of a plan with the App token and closes
  the older ones. The pull request changes only ``deploy/chart/release.yaml``. With
  ``--auto-merge true`` it also waits for the required check and merges.

A release needs a publish run of its commit that has ended well. The tags appear before
the last jobs of that run, for example the smoke test of ``website``.

The workflow is pull based: no service repository can start it, and nothing that a
service repository says is trusted. The registry tags ``source-<sha>`` are only
hints where to look; the digests behind them count only after verification.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from _flag_change import FLAG_PATHS, requires_flags_lint
from _release_change import Change, ChangeError
from _release_http import GitHub, HttpError, Manifest, Registry, default_opener
from _release_origin import PROD_BRANCH, PROTECTED, Origin
from _release_signatures import SignatureError, Verifier
from _release_signatures import run as run_command
from _run_plan import PlanError, seal, unseal
from release_record import (
    ORG,
    RELEASE_PATH,
    SERVICE_RE,
    SHA_RE,
    RecordError,
    ReleaseRecord,
    parse,
)

TENANTS_DIR = "platform/tenancy/tenants"
# A tenant whose repository has another name, as in platform_services.py.
REPOSITORIES = {"api-gateway": "api-gateway-service"}
IMAGE_PREFIX = "ghcr.io/vilnacrm-org"
SEARCH_DEPTH = 50
BRANCH_PREFIX = "release/"
BRANCH_RE = re.compile(rf"{BRANCH_PREFIX}({SHA_RE.pattern})")
VERSION_ANNOTATION = "org.opencontainers.image.version"
TITLE_ANNOTATION = "org.opencontainers.image.title"
ISSUE = 438
# Services whose image keeps the files of the released image, so that open pages still
# find their scripts. Each image must be built on the released one (S19.7, issue 556).
PREDECESSOR_SERVICES = frozenset({"crm", "website"})
MAX_PULLS = 100
# The required check of the website takes about 90 seconds, the 17 of user-service about
# 11.5 minutes. The rest is for a queue of runners. The next scheduled run is hours
# away, so this run waits; the job has some minutes more (release-pr.yml).
MERGE_WAIT = 30 * 60
MERGE_PAUSE = 30
# The caller of service-publish.yml in every service.
PUBLISH_PATH = ".github/workflows/publish.yml"
# The required check of service-ci.yml and the App "GitHub Actions" that reports it.
RELEASE_CHECK = ("release / Release shape", 15368)
MAIN_RULES = {"pull_request", "deletion", "non_fast_forward"}
BRANCH_RULES = {"creation", "update", "deletion"}
# Every file, whichever way GitHub reads the patterns (docs/automatic-releases.md).
ALL_FILES = frozenset(
    (
        "* .* ** **/* **/.* .*/** .*/**/* .*/.*"
        " **/.*/** **/.*/**/* **/.*/.* **/.*/**/.*"
    ).split()
)
# The third failed try in a row ends the wait; a short outage of GitHub does not.
MAX_FAILURES = 3
# A scheduled run looks for new builds this long, because GitHub starts most of the
# scheduled runs hours late or never. GitHub ends every job after 6 hours.
LOOK_WAIT = 5 * 60 * 60
# A look can cost about 80 requests, and one that finds nothing about 7. All runs of the
# repository share 1000 an hour, so the looks of three services fit only because most of
# them find nothing.
LOOK_PAUSE = 10 * 60


class RefusedError(Exception):
    """The run stops without a release; the message says why."""


EXPECTED_ERRORS = (
    RefusedError,
    PlanError,
    RecordError,
    SignatureError,
    ChangeError,
    HttpError,
)


@dataclass(frozen=True)
class Plan:
    """Outcome of ``plan``; ``record`` is set only for the action ``open``.

    The action ``unfinished`` says that the publish run is no success.
    ``stale`` marks a release that a maintainer wants although it lacks the files of the
    last release.
    """

    service: str
    action: str
    reason: str
    current: str | None = None
    record: dict[str, str] | None = None
    forced: bool = False
    stale: bool = False


def catalog_services(root: Path) -> list[str]:
    """Return the services that may be released: the repositories of the tenants."""
    tenants = (item.stem for item in (root / TENANTS_DIR).glob("*.yaml"))
    names = sorted(REPOSITORIES.get(name, name) for name in tenants)
    if not names or not all(SERVICE_RE.fullmatch(name) for name in names):
        raise RefusedError("the tenant catalog is empty or holds an invalid name")
    return names


def main_commit(github: GitHub, repo: str) -> str:
    """Return the commit of the branch ``main``."""
    head = github.branch(repo, "main")
    if head is None:
        raise RefusedError(f"{repo} has no branch main")
    return head


def descends(github: GitHub, repo: str, base: str, head: str) -> bool:
    """Return whether ``head`` is a strict descendant of ``base``."""
    try:
        comparison = github.call("GET", f"repos/{repo}/compare/{base}...{head}")
    except HttpError as error:
        if error.status == 404:
            return False
        raise
    return comparison["status"] == "ahead"


def prove(
    github: GitHub, verifier: Verifier, record: ReleaseRecord
) -> frozenset[str | None]:
    """Refuse a record whose commit or artifacts are not trusted.

    Return the predecessors that the verified provenance of the image names.

    The certificate of each signature names the source commit, so the digests of another
    commit do not pass.
    """
    Origin(github, f"{ORG}/{record.service}").check(record.source_sha)
    return verifier.verify(
        record.service,
        record.source_sha,
        f"{IMAGE_PREFIX}/{record.service}",
        record.image_digest,
        f"{IMAGE_PREFIX}/charts/{record.service}@{record.chart_digest}",
    )


@dataclass(frozen=True)
class Planner:
    """Read-only half: finds and verifies the candidate of one service."""

    github: GitHub
    registry: Registry
    verifier: Verifier

    def plan(
        self, service: str, source_sha: str | None = None, allow_stale: bool = False
    ) -> Plan:
        """Return the plan of ``service``; raise when a candidate is refused."""
        repo = f"{ORG}/{service}"
        head = main_commit(self.github, repo)
        found = self.github.file(repo, RELEASE_PATH, head)
        if found is None:
            return Plan(service, "none", f"{RELEASE_PATH} does not exist on main")
        current = parse(found[0], service)
        sha = current.source_sha if current else None
        commits = self._commits(repo, head, sha, source_sha)
        tokens = self._tokens(service)
        if tokens is None:
            reason = "a package is not published yet or is not public"
            return Plan(service, "none", reason, sha)
        record = self._candidate(service, commits, tokens)
        if record is None:
            return Plan(service, "none", "no newer published commit", sha)
        if sha is not None and not self._new_code(repo, sha, record.source_sha):
            return Plan(service, "none", "only the release file changed", sha)
        return self._judge(current, record, source_sha is not None, allow_stale)

    def _judge(
        self,
        current: ReleaseRecord | None,
        record: ReleaseRecord,
        forced: bool,
        allow_stale: bool,
    ) -> Plan:
        """Return the plan for a found build: its publish run, then its signatures."""
        service = record.service
        sha = current.source_sha if current else None
        problem = self._publish_problem(f"{ORG}/{service}", record.source_sha)
        if problem:
            return Plan(service, "unfinished", problem, sha)
        gap = self._stale(current, record)
        if gap and not allow_stale:
            return Plan(service, "stale", gap, sha)
        return Plan(
            service,
            "open",
            gap or "verified",
            sha,
            asdict(record),
            forced=forced,
            stale=bool(gap),
        )

    def _publish_problem(self, repo: str, source_sha: str) -> str:
        """Say why the publish of the commit has not ended well, or return ``""``.

        Every publish run of the commit counts, in its last attempt. No run is a problem
        too, and so is a list that does not fit on one page.
        """
        name = PUBLISH_PATH.rpartition("/")[2]
        found = self.github.call(
            "GET",
            f"repos/{repo}/actions/workflows/{name}/runs"
            f"?head_sha={source_sha}&per_page=100",
        )
        runs = found["workflow_runs"]
        ended = {
            run["conclusion"] if _publishes(run, source_sha) else "of another kind"
            for run in runs
        }
        if ended == {"success"} and found["total_count"] == len(runs):
            return ""
        states = ", ".join(sorted(str(item or "not finished") for item in ended))
        return (
            f"the publish run of {source_sha} is no success: {states or 'none found'}"
        )

    def _stale(self, current: ReleaseRecord | None, record: ReleaseRecord) -> str:
        """Verify the build; say why it lacks the files of the last release, or ``""``.

        It happens in normal operation: a release is merged after the next build has
        started. Publishing the same commit again does not help.
        """
        built_on = prove(self.github, self.verifier, record)
        released = current.image_digest if current else None
        if record.service not in PREDECESSOR_SERVICES or built_on == {released}:
            return ""
        return (
            f"the image of {record.source_sha} was not built on the released image"
            f" ({released or 'there is none'}), so files of the last release may be"
            " missing; the next push to main builds a fitting image"
        )

    def _new_code(self, repo: str, base: str, head: str) -> bool:
        """Return whether more than the release file changed; refuse a downgrade.

        The merge of a release is a commit of ``main`` too, and it is published like any
        other. Without this check each release would cause the next one.
        """
        if not descends(self.github, repo, base, head):
            raise RefusedError(f"{head} does not descend from the released {base}")
        compared = self.github.call("GET", f"repos/{repo}/compare/{base}...{head}")
        return [item["filename"] for item in compared["files"]] != [RELEASE_PATH]

    def _commits(
        self, repo: str, head: str, current: str | None, wanted: str | None
    ) -> list[str]:
        """Return the wanted commit alone, or every commit after the released one."""
        if wanted is None:
            return self._newer_commits(repo, head, current)
        self._require_on_main(repo, head, wanted)
        return [wanted]

    def _require_on_main(self, repo: str, head: str, source_sha: str) -> None:
        if not SHA_RE.fullmatch(source_sha):
            raise RefusedError("the source commit must be a full lowercase SHA")
        if head != source_sha and not descends(self.github, repo, source_sha, head):
            raise RefusedError(f"{source_sha} is not a commit of main")

    def _newer_commits(self, repo: str, head: str, current: str | None) -> list[str]:
        """Return the commits of ``main``, newest first, down to the released one."""
        listed = self.github.call(
            "GET", f"repos/{repo}/commits?sha={head}&per_page={SEARCH_DEPTH}"
        )
        commits = [item["sha"] for item in listed]
        return commits[: commits.index(current)] if current in commits else commits

    def _tokens(self, service: str) -> tuple[str, str] | None:
        image = self.registry.token(f"vilnacrm-org/{service}")
        chart = self.registry.token(f"vilnacrm-org/charts/{service}")
        return (image, chart) if image and chart else None

    def _candidate(
        self, service: str, commits: Sequence[str], tokens: tuple[str, str]
    ) -> ReleaseRecord | None:
        """Return the newest commit that has both tags."""
        for sha in commits:
            image, chart = self._artifacts(service, sha, tokens)
            if image and chart:
                return _record(service, sha, image, chart)
        return None

    def _artifacts(
        self, service: str, sha: str, tokens: tuple[str, str]
    ) -> tuple[Manifest | None, Manifest | None]:
        """Return the image and the chart that the tags of ``sha`` point at."""
        tag = f"source-{sha}"
        image = self.registry.manifest(f"vilnacrm-org/{service}", tag, tokens[0])
        if image is None:
            return None, None
        chart = f"vilnacrm-org/charts/{service}"
        return image, self.registry.manifest(chart, tag, tokens[1])


def _publishes(run: Mapping[str, Any], source_sha: str) -> bool:
    """Return whether a push of this commit to ``main`` started the publish run."""
    return (
        run["path"].partition("@")[0] == PUBLISH_PATH
        and (run["event"], run["head_branch"]) == ("push", "main")
        and run["head_sha"] == source_sha
        and run["head_repository"]["id"] == run["repository"]["id"]
    )


def _record(service: str, sha: str, image: Manifest, chart: Manifest) -> ReleaseRecord:
    notes = chart.document.get("annotations") or {}
    if notes.get(TITLE_ANNOTATION) != service:
        raise RefusedError("the chart is not named like the service")
    return ReleaseRecord(
        service=service,
        source_sha=sha,
        image_digest=image.digest,
        chart_version=notes.get(VERSION_ANNOTATION, ""),
        chart_digest=chart.digest,
    )


@dataclass(frozen=True)
class Publisher:
    """Writing half: opens the pull request of a verified plan."""

    github: GitHub
    bot: str
    auto_merge: bool = False
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    # Name the checks of the released commit in the pull request (S36.1).
    link_checks: bool = False

    def open(self, plan: Plan) -> str:
        """Open the release pull request; return what was done."""
        if plan.action != "open" or plan.record is None:
            raise RefusedError("the plan holds no release")
        record = ReleaseRecord(**plan.record)
        repo = f"{ORG}/{record.service}"
        base = main_commit(self.github, repo)
        found = self.github.file(repo, RELEASE_PATH, base)
        if found is not None and found[0] == record.render():
            # Another run has found the same build and was faster.
            return f"{record.source_sha} is released already; nothing to do"
        blob = self._unchanged(found, plan)
        branch = f"{BRANCH_PREFIX}{record.source_sha}"
        number, state = self._existing(repo, branch)
        if state == "closed" and not plan.forced:
            return f"pull request #{number} for this commit was closed; nothing to do"
        if state != "open":
            number = self._create(repo, base, record, blob, plan.stale)
        head = self._verify(repo, number, base, record)
        self._supersede(repo, number, record.source_sha)
        # A person reads the warning about the missing files before the merge.
        if not self.auto_merge or plan.stale:
            return f"release pull request #{number} is open"
        self._require_rules(repo, number, branch)
        return f"release pull request #{number} is {self._merge(repo, number, head)}"

    def _unchanged(self, found: tuple[str, str] | None, plan: Plan) -> str:
        """Return the blob of ``release.yaml``; refuse when a release came between."""
        current = parse(found[0], plan.service) if found else None
        if found is None or (current.source_sha if current else None) != plan.current:
            raise RefusedError("the released commit changed after the plan was made")
        return found[1]

    def _require_rules(self, repo: str, number: int, branch: str) -> None:
        """Leave the merge to a person when the service lacks a rule that protects it.

        GitHub says for each ruleset whether the caller, here the App, may bypass it.
        On ``release/*`` and ``deploy/prod`` the App needs that, on ``main`` never.
        """
        main = self._rules(repo, "main")
        missing = [
            text
            for text, there in (
                ("the rules of main", MAIN_RULES <= {item["type"] for item in main}),
                (f"the required check {RELEASE_CHECK[0]}", requires_check(main)),
                ("the review of code by a person", requires_person(main)),
                ("rules of main that bind the App", self._binds_app(repo, main)),
                ("the rules of release/*", self._has(repo, branch, BRANCH_RULES)),
                (
                    f"the rules of {PROD_BRANCH}",
                    self._has(repo, PROD_BRANCH, PROTECTED),
                ),
            )
            if not there
        ]
        if missing:
            raise RefusedError(
                f"#{number} is open and waits for a person: {repo} lacks"
                f" {', '.join(missing)} (docs/automatic-releases.md)"
            )

    def _has(self, repo: str, branch: str, wanted: set[str]) -> bool:
        return wanted <= {item["type"] for item in self._rules(repo, branch)}

    def _binds_app(self, repo: str, rules: Sequence[Any]) -> bool:
        """Return whether the App may bypass none of the rulesets behind ``rules``."""
        answers = [
            self.github.call("GET", f"repos/{repo}/rulesets/{number}")
            for number in sorted({item["ruleset_id"] for item in rules})
        ]
        return all(item.get("current_user_can_bypass") == "never" for item in answers)

    def _rules(self, repo: str, branch: str) -> list[Any]:
        """Return the active rules of a branch, which need not exist yet."""
        path = f"repos/{repo}/rules/branches/{branch}?per_page=100"
        return list(self.github.call("GET", path))

    def _merge(self, repo: str, number: int, head: str) -> str:
        """Merge the verified commit as soon as the rules allow it; return the state.

        GitHub itself decides about the checks and the approvals in every try.
        """
        end = self.clock() + MERGE_WAIT
        failures = 0
        while True:
            try:
                state = self._try_merge(repo, number, head)
                if state == "open" and self._is_behind(repo, head):
                    state = self._end_behind(repo, number)
                failures = 0
            except HttpError as error:
                state, failures = "open", failures + 1
                if failures == MAX_FAILURES:
                    raise
                print(f"::warning::{error}")
            if state != "open":
                return state
            if self.clock() + MERGE_PAUSE > end:
                raise RefusedError(
                    f"#{number} could not be merged for {MERGE_WAIT // 60} minutes. A"
                    " check failed or is missing, a conversation is open, there is a"
                    " conflict, or the rules still ask the App for an approval"
                )
            print(f"#{number} cannot be merged yet; trying again", flush=True)
            self.sleep(MERGE_PAUSE)

    def _try_merge(self, repo: str, number: int, head: str) -> str:
        """Ask for the merge once; return the state of the pull request after it."""
        try:
            self.github.call(
                "PUT",
                f"repos/{repo}/pulls/{number}/merge",
                {"sha": head, "merge_method": "squash"},
            )
        except HttpError as error:
            refused = error
        else:
            return "merged"
        pull = self.github.call("GET", f"repos/{repo}/pulls/{number}")
        if pull["head"]["sha"] != head:
            raise RefusedError(f"#{number} changed after it was checked")
        # The answer was lost, or a person has merged it or closed it to stop it.
        if pull["merged"] or pull["state"] != "open":
            return "merged" if pull["merged"] else "closed"
        if refused.status not in {405, 409}:
            raise refused
        return "open"

    def _is_behind(self, repo: str, head: str) -> bool:
        """Return whether ``main`` has moved and its rulesets ask for its last commit.

        Then waiting does not help. The run also has to end soon: the plan for the next
        build waits for it and gets too old.
        """
        return not descends(
            self.github, repo, main_commit(self.github, repo), head
        ) and requires_current(self._rules(repo, "main"))

    def _end_behind(self, repo: str, number: int) -> str:
        """Return the state of a pull request that a person has ended; else refuse."""
        # Its own merge moves ``main`` too, so the state is read again.
        pull = self.github.call("GET", f"repos/{repo}/pulls/{number}")
        if pull["merged"] or pull["state"] != "open":
            return "merged" if pull["merged"] else "closed"
        raise RefusedError(
            f"#{number} is behind main, which has moved. The next published commit"
            " replaces it; or close it and start Release PR with `source-sha`"
        )

    def _pulls(self, repo: str, query: str) -> list[dict[str, Any]]:
        """Return the App's own pull requests; those of anyone else do not count."""
        pulls = self.github.call(
            "GET", f"repos/{repo}/pulls?{query}&base=main&per_page={MAX_PULLS}"
        )
        return [
            item
            for item in pulls
            if item["user"]["login"] == self.bot
            and (item["head"]["repo"] or {}).get("full_name") == repo
        ]

    def _existing(self, repo: str, branch: str) -> tuple[int, str]:
        """Return number and state of the newest pull request of ``branch``."""
        pulls = self._pulls(repo, f"state=all&head={ORG}:{branch}")
        newest = max(pulls, key=lambda item: item["number"], default=None)
        return (newest["number"], newest["state"]) if newest else (0, "missing")

    def _delete_branch(self, repo: str, branch: str) -> None:
        try:
            self.github.call("DELETE", f"repos/{repo}/git/refs/heads/{branch}")
        except HttpError as error:
            if error.status not in {404, 422}:
                raise

    def _create(
        self, repo: str, base: str, record: ReleaseRecord, blob: str, stale: bool
    ) -> int:
        branch = f"{BRANCH_PREFIX}{record.source_sha}"
        # A branch without an open pull request is left over from a stopped run.
        self._delete_branch(repo, branch)
        self.github.call(
            "POST",
            f"repos/{repo}/git/refs",
            {"ref": f"refs/heads/{branch}", "sha": base},
        )
        title = f"chore(#{ISSUE}): release {record.source_sha[:12]}"
        self.github.call(
            "PUT",
            f"repos/{repo}/contents/{RELEASE_PATH}",
            {
                "message": title,
                "content": _b64(record.render()),
                "sha": blob,
                "branch": branch,
            },
        )
        created = self.github.call(
            "POST",
            f"repos/{repo}/pulls",
            {
                "title": title,
                "head": branch,
                "base": "main",
                "body": _body(record, stale) + self._checks(repo, record),
                "maintainer_can_modify": False,
            },
        )
        return int(created["number"])

    def _checks(self, repo: str, record: ReleaseRecord) -> str:
        """Return the link to the quality target and the publish of the commit."""
        if not self.link_checks:
            return ""
        page = f"https://github.com/{repo}/commit/{record.source_sha}/checks"
        return f"\nThe quality target and the publish of the commit: {page}\n"

    def _verify(self, repo: str, number: int, base: str, record: ReleaseRecord) -> str:
        """Return the head; close the pull request unless it is exactly the release.

        Everything is read at one commit, and the merge names the same commit.
        """
        head = self._head(repo, number)
        try:
            valid = Change(self.github, repo, base, head).one_release()
        except ChangeError:
            valid = ""
        if self._head(repo, number) != head:
            raise RefusedError(f"#{number} changed while it was checked")
        if valid != record.render():
            branch = f"{BRANCH_PREFIX}{record.source_sha}"
            self._close(repo, number, branch, "It changes more than the release.")
            raise RefusedError(f"#{number} is not exactly the release; closed")
        return head

    def _head(self, repo: str, number: int) -> str:
        pull = self.github.call("GET", f"repos/{repo}/pulls/{number}")
        return str(pull["head"]["sha"])

    def _close(self, repo: str, number: int, branch: str, reason: str) -> None:
        self.github.call(
            "POST", f"repos/{repo}/issues/{number}/comments", {"body": reason}
        )
        self.github.call("PATCH", f"repos/{repo}/pulls/{number}", {"state": "closed"})
        self._delete_branch(repo, branch)

    def _supersede(self, repo: str, number: int, source_sha: str) -> None:
        """Close the App's open release pull requests of older commits."""
        for item in self._pulls(repo, "state=open"):
            match = BRANCH_RE.fullmatch(item["head"]["ref"])
            if item["number"] == number or match is None:
                continue
            if descends(self.github, repo, match.group(1), source_sha):
                reason = f"Superseded by #{number}."
                self._close(repo, item["number"], item["head"]["ref"], reason)


def requires_check(rules: Sequence[Any]) -> bool:
    """Return whether a merge needs the release check, as GitHub Actions reports it."""
    return RELEASE_CHECK in {
        (check["context"], check.get("integration_id"))
        for item in rules
        if item["type"] == "required_status_checks"
        for check in item["parameters"]["required_status_checks"]
    }


def requires_current(rules: Sequence[Any]) -> bool:
    """Return whether a merge needs a branch that holds the last commit of ``main``.

    The App cannot read the classic protection, so only the rulesets count.
    """
    return any(
        item["type"] == "required_status_checks"
        and item["parameters"].get("strict_required_status_checks_policy") is True
        for item in rules
    )


def requires_person(rules: Sequence[Any], flags: bool = False) -> bool:
    """Return whether a person must approve every file but ``release.yaml``.

    Where ``flags-lint`` is required, the flag files may be excepted too: it lets the
    App write nothing but a kill (S37.13). With ``flags`` they must be excepted.
    """
    allowed = [] if flags else [[RELEASE_PATH]]
    if requires_flags_lint(rules):
        allowed.append([RELEASE_PATH, *FLAG_PATHS.values()])
    excepted = [sorted(f"!{path}" for path in paths) for paths in allowed]
    return any(
        _covers(reviewer, excepted)
        for rule in rules
        if rule["type"] == "pull_request"
        for reviewer in rule["parameters"].get("required_reviewers") or []
    )


def _covers(reviewer: Mapping[str, Any], excepted: Sequence[Sequence[str]]) -> bool:
    """Return whether an approval is needed for all files but one list of exceptions."""
    patterns = reviewer["file_patterns"]
    return (
        reviewer["minimum_approvals"] > 0
        and ALL_FILES <= set(patterns)
        and sorted(item for item in patterns if item.startswith("!")) in excepted
    )


def _b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


STALE_TEXT = (
    "\n**Warning: the files of the last release are missing.** This image was not "
    "built on the released image, and a maintainer asked for the release nevertheless. "
    "A page that a visitor has open can fail to load its scripts until it is "
    "reloaded.\n"
)


def _body(record: ReleaseRecord, stale: bool) -> str:
    return (
        f"Releases commit {record.source_sha} of this repository to test.\n\n"
        "| Artifact | Digest |\n| --- | --- |\n"
        f"| Image | `{record.image_digest}` |\n"
        f"| Chart {record.chart_version} | `{record.chart_digest}` |\n\n"
        "`release-pr.yml` of bootstrap-infrastructure verified the key and keyless "
        "signatures of both artifacts and the SBOM and provenance attestations of the "
        "image. Merging deploys to test only. A newer release closes this pull "
        "request.\n"
    ) + (STALE_TEXT if stale else "")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Propose verified service releases.")
    parser.add_argument("--root", type=Path, default=Path(__file__).parents[1])
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan")
    plan.add_argument("--service", default="")
    plan.add_argument("--source-sha", default="")
    plan.add_argument("--allow-stale-predecessor", default="")
    plan.add_argument("--wait", default="")
    plan.add_argument("--output-dir", type=Path, required=True)
    plan.add_argument("--github-output", type=Path, required=True)
    opening = commands.add_parser("open")
    opening.add_argument("--plan", type=Path, required=True)
    opening.add_argument("--bot", required=True)
    opening.add_argument("--auto-merge", default="")
    opening.add_argument("--link-checks", default="")
    return parser


def _select(root: Path, only: str, source_sha: str, allow_stale: bool) -> list[str]:
    names = catalog_services(root)
    if allow_stale and not only:
        raise RefusedError(
            "a release without the files of the last one needs a service"
        )
    if source_sha and not only:
        raise RefusedError("a source commit needs a service")
    if only and only not in names:
        raise RefusedError("the service is not in the tenant catalog")
    return [only] if only else names


@dataclass(frozen=True)
class Outcome:
    """What one look has found; ``outage`` when another look may go better.

    That is an error of GitHub or the registry, and one of cosign, which does not tell a
    bad signature from a server that did not answer. Neither opens a release.
    """

    plans: tuple[Plan, ...]
    refused: tuple[str, ...]
    outage: bool


def _look(
    planner: Planner, services: Sequence[str], source_sha: str, allow_stale: bool
) -> Outcome:
    """Plan every service once and print what was found."""
    plans, failed = [], {}
    for service in services:
        try:
            plan = planner.plan(service, source_sha or None, allow_stale)
        except EXPECTED_ERRORS as error:
            print(f"::error::{service}: {error}")
            failed[service] = isinstance(error, (HttpError, SignatureError))
            continue
        # Such a build waits for the next push or for its publish run. That is no error
        # here; the service reports its failed publish itself.
        prefix = "::notice::" if plan.action in {"stale", "unfinished"} else ""
        print(f"{prefix}{service}: {plan.action} ({plan.reason})")
        if plan.action == "open":
            plans.append(plan)
    return Outcome(tuple(plans), tuple(failed), bool(failed) and all(failed.values()))


def _look_until(
    look: Callable[[], Outcome],
    wait: bool,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> Outcome:
    """Look until there is something to do; without ``wait`` look once.

    A refused build ends the wait, so that the run reports it. An outage has
    ``MAX_FAILURES`` tries.
    """
    end = clock() + LOOK_WAIT
    failures = 0
    while True:
        outcome = look()
        failures = failures + 1 if outcome.outage else 0
        done = outcome.plans or (outcome.refused and not outcome.outage)
        if not wait or done or failures == MAX_FAILURES or clock() + LOOK_PAUSE > end:
            return outcome
        print(f"the next look is in {LOOK_PAUSE // 60} minutes", flush=True)
        sleep(LOOK_PAUSE)


def _plan_all(
    args: argparse.Namespace, planner: Planner, env: Mapping[str, str]
) -> None:
    """Plan every selected service; list the open and the refused ones as outputs."""
    args.output_dir.mkdir(parents=True, exist_ok=True)
    allow_stale = args.allow_stale_predecessor == "true"
    services = _select(args.root, args.service, args.source_sha, allow_stale)
    outcome = _look_until(
        lambda: _look(planner, services, args.source_sha, allow_stale),
        args.wait == "true",
        time.monotonic,
        time.sleep,
    )
    for plan in outcome.plans:
        path = args.output_dir / f"{plan.service}.json"
        path.write_text(seal(asdict(plan), env, time.time()), encoding="utf-8")
    names = {"open": [plan.service for plan in outcome.plans]}
    names["refused"] = list(outcome.refused)
    with args.github_output.open("a", encoding="utf-8") as handle:
        handle.writelines(f"{key}={json.dumps(names[key])}\n" for key in names)


def _dispatch(
    args: argparse.Namespace, env: Mapping[str, str], opener: Any, runner: Any
) -> None:
    github = GitHub(env.get("GH_TOKEN", ""), opener)
    if not github.token:
        raise RefusedError("GH_TOKEN is not set")
    if args.command == "open":
        publisher = Publisher(
            github,
            args.bot,
            args.auto_merge == "true",
            link_checks=args.link_checks == "true",
        )
        text = args.plan.read_text(encoding="utf-8")
        print(publisher.open(Plan(**unseal(text, env, time.time()))))
        return
    verifier = Verifier(args.root, runner)
    _plan_all(args, Planner(github, Registry(opener), verifier), env)


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] = os.environ,
    opener: Any = None,
    runner: Callable[[Sequence[str]], str] = run_command,
) -> int:
    """Run one subcommand; a refusal prints one error line and returns 1."""
    args = _parser().parse_args(argv)
    try:
        _dispatch(args, env, opener or default_opener(), runner)
    except EXPECTED_ERRORS as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
