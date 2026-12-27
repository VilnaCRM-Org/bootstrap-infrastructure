"""What the suites on GitHub say about a release (S36.2, S36.3)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _verification as vf  # noqa: E402
from _release_http import HttpError  # noqa: E402
from release_pr import RefusedError  # noqa: E402

REPO = "VilnaCRM-Org/website"
COMMIT, MAIN, OLD, FORK = ("a" * 40, "b" * 40, "c" * 40, "d" * 40)
NOW = 1_800_000_000
STARTED = "2027-01-15T07:00:00Z"  # an hour before NOW


def job(name: str, conclusion: Any = "success", attempt: int = 1) -> dict[str, Any]:
    return {
        "name": name,
        "conclusion": conclusion,
        "run_attempt": attempt,
        "started_at": STARTED,
    }


class FakeGitHub:
    """Runs of one workflow, and a main where OLD is before MAIN."""

    def __init__(self, *runs: dict[str, Any], status: int = 0) -> None:
        self.runs, self.status = list(runs), status
        self.paths: list[str] = []
        self.jobs = [
            job(f"verify / {vf.VERIFY_JOB}"),
            job(vf.E2E_JOB),
        ]
        # The jobs of a single run, by its number.
        self.special: dict[str, list[dict[str, Any]]] = {}

    def branch(self, repo: str, name: str) -> str:
        assert (repo, name) == (vf.REPOSITORY, "main")
        return MAIN

    def call(self, method: str, path: str, payload: Any = None) -> Any:
        assert method == "GET" and payload is None
        self.paths.append(path)
        if "/compare/" in path:
            known = path.endswith(f"/compare/{OLD}...{MAIN}")
            return {"status": "ahead" if known else "diverged"}
        if "/jobs?" in path:
            number = path.split("/")[5]
            return {"jobs": self.special.get(number, self.jobs)}
        if self.status:
            raise HttpError(self.status, path)
        return {"workflow_runs": self.runs}


def run(path: str = vf.VERIFY_PATH, **changes: Any) -> dict[str, Any]:
    pin = f"{vf.REPOSITORY}/{vf.VERIFY_PATH}@{OLD}"
    base = {
        "id": 1,
        "path": path,
        "event": "push",
        "head_branch": "main",
        "head_sha": COMMIT,
        "head_repository": {"id": 7},
        "repository": {"id": 7},
        "status": "completed",
        "conclusion": "success",
        "run_started_at": STARTED,
        "html_url": "https://github.com/run/1",
        "referenced_workflows": [{"path": pin, "sha": OLD}],
    }
    return base | changes


def deployed(*runs: dict[str, Any], status: int = 0) -> vf.Verdict:
    github: Any = FakeGitHub(*runs, status=status)
    return vf.deployed(github, REPO, COMMIT, NOW)


def test_a_green_run_of_the_release_opens_the_gate() -> None:
    github: Any = FakeGitHub(run())
    verdict = vf.deployed(github, REPO, COMMIT, NOW)
    assert (verdict.state, verdict.gap) == ("success", "")
    assert verdict.url == "https://github.com/run/1"
    assert github.paths[0] == (
        f"repos/{REPO}/actions/workflows/deployed-verify.yml/runs"
        f"?head_sha={COMMIT}&event=push&per_page=100"
    )


@pytest.mark.parametrize(
    "conclusion", ["failure", "cancelled", "skipped", "timed_out", "neutral", None]
)
def test_every_other_end_is_a_failure(conclusion: str | None) -> None:
    verdict = deployed(run(conclusion=conclusion))
    assert verdict.state == "failure"
    assert verdict.gap == f"deployed-verify.yml ended as {conclusion}"


def test_a_running_suite_is_waited_for_until_its_deadline() -> None:
    state = {"status": "in_progress", "conclusion": None}
    assert deployed(run(**state)).state == "pending"
    late = "2027-01-15T03:59:59Z"
    verdict = deployed(run(**state, run_started_at=late))
    assert verdict.state == "failure" and "missed its deadline" in verdict.text


@pytest.mark.parametrize(
    "changes",
    [
        {"path": ".github/workflows/other.yml"},
        {"event": "workflow_dispatch"},
        {"event": "schedule"},
        {"head_branch": "topic"},
        {"head_sha": OLD},
        {"head_repository": {"id": 8}},
        {"head_repository": None},
    ],
)
def test_a_run_of_anything_else_does_not_count(changes: dict[str, Any]) -> None:
    verdict = deployed(run(**changes))
    assert verdict.state == "failure"
    assert "no deployed-verify.yml run" in verdict.text


def test_a_service_without_the_workflow_never_passes() -> None:
    assert deployed(status=404).state == "failure"
    with pytest.raises(HttpError):
        deployed(status=500)


def test_only_the_newest_run_counts() -> None:
    assert deployed(run(), run(id=2, conclusion="failure")).state == "failure"
    assert deployed(run(id=2), run(conclusion="failure")).state == "success"


@pytest.mark.parametrize(
    ("ref", "state"),
    [(MAIN, "success"), (OLD, "success"), (FORK, "failure"), ("main", "failure")],
)
def test_the_reusable_workflow_must_be_pinned_to_our_main(ref: str, state: str) -> None:
    path = f"vilnacrm-org/bootstrap-infrastructure/{vf.VERIFY_PATH}@{ref}"
    verdict = deployed(run(referenced_workflows=[{"path": path}]))
    assert verdict.state == state


def test_a_run_without_the_reusable_workflow_is_a_failure() -> None:
    other = {"path": f"{vf.REPOSITORY}/.github/workflows/dispatch-guard.yml@{MAIN}"}
    for used in ([], [other]):
        assert "does not use" in deployed(run(referenced_workflows=used)).text


# The cross-service suite

SINCE = NOW - 2 * 60 * 60


def e2e(**changes: Any) -> dict[str, Any]:
    values = {"event": "schedule", "head_sha": MAIN, "referenced_workflows": []}
    return run(vf.E2E_PATH, **{**values, **changes})


def cross(*runs: dict[str, Any], since: int = SINCE) -> vf.Verdict:
    github: Any = FakeGitHub(*runs)
    return vf.cross_service(github, since, NOW)


def test_the_newest_cross_service_run_decides() -> None:
    assert cross(e2e()).state == "success"
    assert cross(e2e(event="workflow_dispatch", head_sha=OLD)).state == "success"
    github: Any = FakeGitHub(e2e(), e2e(id=2, conclusion="failure"))
    github.special["2"] = [job(vf.E2E_JOB, "failure")]
    verdict = vf.cross_service(github, SINCE, NOW)
    assert verdict.gap == "cross-service-e2e.yml ended as failure"
    assert cross(e2e(status="queued", conclusion=None)).state == "pending"


def test_a_run_from_before_the_release_is_too_old() -> None:
    verdict = cross(e2e(), since=NOW)
    assert verdict.state == "pending" and "since test serves" in verdict.gap


def test_no_run_or_a_skipped_one_never_passes() -> None:
    assert cross().state == "pending"
    assert cross(e2e(conclusion="skipped"), e2e(event="push")).state == "pending"
    # A skipped run does not hide the older real one.
    assert cross(e2e(), e2e(id=2, conclusion="skipped")).state == "success"


def test_a_tag_called_main_with_other_code_does_not_count() -> None:
    fork = e2e(id=2, head_sha=FORK)
    running = fork | {"status": "queued", "conclusion": None}
    assert cross(fork).state == cross(running).state == "pending"
    assert cross(e2e(), fork).state == cross(e2e(), running).state == "success"


def test_a_refused_run_says_nothing_about_test() -> None:
    """The guard refused the person, so the suite did not start."""
    for jobs in ([], [job(vf.E2E_JOB, "skipped")]):
        github: Any = FakeGitHub(e2e(id=5, conclusion="failure"))
        github.special["5"] = jobs
        assert vf.cross_service(github, SINCE, NOW).state == "pending"
        assert github.paths[-1] == (
            f"repos/{vf.REPOSITORY}/actions/runs/5/jobs?filter=all&per_page=100"
        )
        github.runs.append(e2e(id=4))
        assert vf.cross_service(github, SINCE, NOW).state == "success"


def test_a_repeated_attempt_that_skips_the_suite_hides_no_red_one() -> None:
    """Somebody else re-ran a red run: the guard passed and the suite was skipped."""
    github: Any = FakeGitHub(e2e(id=5), e2e(id=4))
    red = job(vf.E2E_JOB, "failure")
    github.special["5"] = [red, job(vf.E2E_JOB, "skipped", 2)]
    assert vf.cross_service(github, SINCE, NOW).state == "failure"
    github.special["5"].append(job(vf.E2E_JOB, "success", 3))
    assert vf.cross_service(github, SINCE, NOW).state == "success"


def test_the_suite_itself_must_have_started_after_the_release() -> None:
    """The start of a run moves with every attempt, also with one that skips."""
    github: Any = FakeGitHub(e2e(run_started_at="2027-01-15T07:59:00Z"))
    since = vf.seconds(STARTED) + 1
    assert vf.cross_service(github, since, NOW).state == "pending"


@pytest.mark.parametrize("conclusion", ["skipped", "failure", None])
def test_a_green_run_that_skipped_the_suites_is_a_failure(conclusion: Any) -> None:
    github: Any = FakeGitHub(run())
    github.jobs[0]["conclusion"] = conclusion
    assert vf.deployed(github, REPO, COMMIT, NOW).gap.endswith("skipped its suites")
    github.jobs = []
    assert vf.deployed(github, REPO, COMMIT, NOW).state == "failure"


# The publish


def test_the_publish_of_a_commit() -> None:
    path = vf.PUBLISH_PATH
    for found, want in (
        ([run(path)], "success"),
        ([run(path, conclusion="failure")], "failure"),
        ([run(path, status="queued", conclusion=None)], "pending"),
    ):
        github: Any = FakeGitHub(*found)
        verdict = vf.published(github, REPO, COMMIT, NOW)
        assert verdict is not None and verdict.state == want
    empty: Any = FakeGitHub(run(path, event="schedule"))
    assert vf.published(empty, REPO, COMMIT, NOW) is None


# The switch


def test_a_variable_names_the_services() -> None:
    services = ("website", "crm")
    assert not vf.required("", "website", services)
    assert not vf.required("crm", "website", services)
    assert vf.required(" crm , website,", "website", services)
    with pytest.raises(RefusedError, match="webiste"):
        vf.required("webiste", "crm", services)
