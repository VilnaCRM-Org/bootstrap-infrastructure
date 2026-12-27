"""What the suites on GitHub say about a release (S36.2 and S36.3, issues 684, 685).

``promote.py`` asks before it promotes, and ``deploy_status.py`` shows the same answer
as a commit status. Nothing reports to this repository: both read the runs of GitHub.
So a service repository needs no key, and nobody can write a green status past the gate.

Only a run that ended well counts. A run that is missing, was skipped, takes too long or
used another workflow file is a failure, never a success.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from _release_http import GitHub, HttpError
from release_pr import PUBLISH_PATH, RefusedError, descends, main_commit
from release_record import ORG

REPOSITORY = f"{ORG}/bootstrap-infrastructure"
VERIFY_PATH = ".github/workflows/deployed-verify.yml"
E2E_PATH = ".github/workflows/cross-service-e2e.yml"
E2E_EVENTS = frozenset({"schedule", "workflow_dispatch"})
# The jobs that did the work. A run whose job was skipped behind its guard is green too.
VERIFY_JOB = "Result of the suites"
E2E_JOB = "Run the cross-service suite against test"
# The caller in a service repository names the reusable workflow at a commit.
PINNED = re.compile(re.escape(f"{REPOSITORY}/{VERIFY_PATH}@") + r"([0-9a-f]{40})", re.I)
# The wait for the rollout and the longest suite, and time for a queue.
DEADLINE = 4 * 60 * 60

SUCCESS, PENDING, FAILURE = ("success", "pending", "failure")


@dataclass(frozen=True)
class Verdict:
    """The state of one check, in the words of a commit status."""

    state: str
    text: str
    url: str = ""

    @property
    def gap(self) -> str:
        """Return why nothing may be promoted, or ``""``."""
        return "" if self.state == SUCCESS else self.text


def required(names: str, service: str, services: Collection[str]) -> bool:
    """Return whether a repository variable names the service.

    A name that no service has is an error: a typing mistake must not switch a gate off.
    """
    listed = {item.strip() for item in names.split(",") if item.strip()}
    unknown = sorted(listed - set(services))
    if unknown:
        raise RefusedError(f"a repository variable names no known service: {unknown}")
    return service in listed


def seconds(stamp: str) -> int:
    """Return a time of GitHub as Unix seconds."""
    return int(datetime.fromisoformat(stamp).timestamp())


def _own(run: Mapping[str, Any], path: str) -> bool:
    """Return whether the workflow file on ``main`` of the repository itself ran."""
    return (
        run["path"].partition("@")[0] == path
        and run["head_branch"] == "main"
        and (run["head_repository"] or {}).get("id") == run["repository"]["id"]
    )


def _runs(github: GitHub, repo: str, path: str, query: str) -> list[Mapping[str, Any]]:
    """Return the runs of a workflow, newest first; none when it does not exist."""
    name = path.rpartition("/")[2]
    try:
        found = github.call(
            "GET", f"repos/{repo}/actions/workflows/{name}/runs?{query}&per_page=100"
        )
    except HttpError as error:
        if error.status == 404:
            return []
        raise
    own = [run for run in found["workflow_runs"] if _own(run, path)]
    return sorted(own, key=lambda run: run["id"], reverse=True)


def _judge(run: Mapping[str, Any], name: str, now: int) -> Verdict:
    """Judge the last attempt of one run."""
    url = run["html_url"]
    if run["status"] == "completed":
        if run["conclusion"] == SUCCESS:
            return Verdict(SUCCESS, f"{name} passed", url)
        return Verdict(FAILURE, f"{name} ended as {run['conclusion']}", url)
    if now - seconds(run["run_started_at"]) > DEADLINE:
        return Verdict(FAILURE, f"{name} missed its deadline", url)
    return Verdict(PENDING, f"{name} has not ended", url)


def _last(
    github: GitHub, repo: str, run: Mapping[str, Any], job: str
) -> Mapping[str, Any] | None:
    """Return the newest attempt of a run in which this job was not skipped.

    GitHub writes a job of a reusable workflow as ``<job of the caller> / <job>``.
    """
    path = f"repos/{repo}/actions/runs/{run['id']}/jobs?filter=all&per_page=100"
    ran = [
        item
        for item in github.call("GET", path)["jobs"]
        if item["name"].rpartition(" / ")[2] == job
        and item["conclusion"] not in {None, "skipped"}
    ]
    return max(ran, key=lambda item: item["run_attempt"], default=None)


def _pinned(github: GitHub, run: Mapping[str, Any]) -> bool:
    """Return whether the run used our workflow, at a commit of our ``main``.

    A commit of a fork can be named through this repository too, so its form alone
    proves nothing.
    """
    used = [PINNED.fullmatch(item["path"]) for item in run["referenced_workflows"]]
    commits = {match.group(1) for match in used if match}
    main = main_commit(github, REPOSITORY) if commits else ""
    return bool(commits) and all(
        sha == main or descends(github, REPOSITORY, sha, main) for sha in commits
    )


def deployed(github: GitHub, repo: str, commit: str, now: int) -> Verdict:
    """Judge the suites that the push of the release ``commit`` started.

    A run by hand or by the schedule does not count, but a repeated attempt does.
    """
    name = "deployed-verify.yml"
    runs = _runs(github, repo, VERIFY_PATH, f"head_sha={commit}&event=push")
    runs = [run for run in runs if (run["event"], run["head_sha"]) == ("push", commit)]
    if not runs:
        return Verdict(FAILURE, f"no {name} run of {commit} in {repo}")
    verdict = _judge(runs[0], name, now)
    if verdict.state == SUCCESS and not _pinned(github, runs[0]):
        text = f"{name} of {repo} does not use {REPOSITORY} at a commit of its main"
        return Verdict(FAILURE, text, verdict.url)
    if verdict.state == SUCCESS:
        job = _last(github, repo, runs[0], VERIFY_JOB)
        if job is None or job["conclusion"] != SUCCESS:
            return Verdict(FAILURE, f"{name} skipped its suites", verdict.url)
    return verdict


def published(github: GitHub, repo: str, commit: str, now: int) -> Verdict | None:
    """Judge the quality target and the publish of a commit, ``None`` without a run."""
    runs = _runs(github, repo, PUBLISH_PATH, f"head_sha={commit}&event=push")
    runs = [run for run in runs if (run["event"], run["head_sha"]) == ("push", commit)]
    return _judge(runs[0], "publish.yml", now) if runs else None


def _suite(
    github: GitHub, run: Mapping[str, Any], since: int, now: int
) -> Verdict | None:
    """Judge one cross-service run, ``None`` when its suite did not start in time.

    The guard refuses a run of a person who may not start it, and a repeated attempt of
    another person skips the suite. Neither says anything about test.
    """
    name = "cross-service-e2e.yml"
    main, sha, url = main_commit(github, REPOSITORY), run["head_sha"], run["html_url"]
    if sha != main and not descends(github, REPOSITORY, sha, main):
        # A tag may be called main too, and hold another suite.
        return None
    if run["status"] != "completed":
        return _judge(run, name, now)
    job = _last(github, REPOSITORY, run, E2E_JOB)
    if job is None or seconds(job["started_at"]) < since:
        return None
    if job["conclusion"] == SUCCESS:
        return Verdict(SUCCESS, f"{name} passed", url)
    return Verdict(FAILURE, f"{name} ended as {job['conclusion']}", url)


def cross_service(github: GitHub, since: int, now: int) -> Verdict:
    """Judge the newest cross-service suite that started after ``since``."""
    for run in _runs(github, REPOSITORY, E2E_PATH, "branch=main"):
        # A skipped run says that the suite is switched off, so it does not count.
        ran = run["conclusion"] != "skipped" and run["event"] in E2E_EVENTS
        if ran and seconds(run["run_started_at"]) >= since:
            verdict = _suite(github, run, since, now)
            if verdict:
                return verdict
    text = "no cross-service-e2e.yml run since test serves the release"
    return Verdict(PENDING, text)
