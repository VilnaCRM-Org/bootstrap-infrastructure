"""Unit tests for the release pull request helper (S6.3, issue 438).

GitHub and the registry are in-memory fakes behind the real clients' methods.
"""

from __future__ import annotations

import base64
import json
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _release_http as web  # noqa: E402
import _release_origin as ro  # noqa: E402
import _release_signatures as sig  # noqa: E402
import platform_services as ps  # noqa: E402
import release_pr as rp  # noqa: E402
import release_record as rr  # noqa: E402
from _run_plan import seal, unseal  # noqa: E402

RUN = {"GITHUB_RUN_ID": "77", "GITHUB_RUN_ATTEMPT": "1"}
BOT = "release-app[bot]"
REPO = "VilnaCRM-Org/website"
# Commits of the service main, oldest first: C1 is released, C4 is the head.
C1, C2, C3, C4 = ("1" * 40, "2" * 40, "3" * 40, "4" * 40)
ELSEWHERE = "9" * 40
IMAGE = "sha256:" + "b" * 64
CHART = "sha256:" + "c" * 64


def record(sha: str = C1, **overrides: str) -> rr.ReleaseRecord:
    values = {
        "service": "website",
        "source_sha": sha,
        "image_digest": IMAGE,
        "chart_version": "1.2.3",
        "chart_digest": CHART,
        **overrides,
    }
    return rr.ReleaseRecord(**values)


def rules() -> dict[str, list[Any]]:
    """Return the rules of docs/automatic-releases.md, by branch."""
    check = {"context": "release / Release shape", "integration_id": 15368}
    reviewer = {
        "file_patterns": [*sorted(rp.ALL_FILES), "!deploy/chart/release.yaml"],
        "minimum_approvals": 1,
    }
    return {
        "main": [
            {"type": "deletion", "ruleset_id": 1},
            {"type": "non_fast_forward", "ruleset_id": 1},
            {"type": "pull_request", "ruleset_id": 2, "parameters": {}},
            {
                "type": "pull_request",
                "ruleset_id": 3,
                "parameters": {"required_reviewers": [reviewer]},
            },
            {
                "type": "required_status_checks",
                "ruleset_id": 2,
                "parameters": {"required_status_checks": [check]},
            },
        ],
        "release/*": [{"type": name} for name in ("creation", "update", "deletion")],
        "deploy/prod": [
            {"type": name}
            for name in ("creation", "update", "deletion", "non_fast_forward")
        ],
    }


class FakeGitHub:
    """The parts of the GitHub API that the helper uses, for one repository."""

    def __init__(self, release: str | None) -> None:
        self.history = [C1, C2, C3, C4]
        self.files: dict[str, dict[str, str]] = {"main": {}}
        if release is not None:
            self.files["main"][rr.RELEASE_PATH] = release
        self.pulls: list[dict[str, Any]] = []
        self.heads: dict[str, str] = {}
        self.writes: list[str] = []
        self.comments: list[tuple[int, str]] = []
        self.extra_file: str | None = None
        self.mode = ""
        self.commits = 1
        self.reads = 0
        self.push_after = 0
        self.refusal = 0
        self.behind = False
        self.changed = ["src/index.ts", rr.RELEASE_PATH]
        self.error: tuple[str, int] | None = None
        self.runs: list[dict[str, Any]] = [{}]
        self.more_runs = 0
        self.rules = rules()
        self.bypass: dict[str, dict[str, str]] = {}
        self.lists = {
            "git/trees/": self._tree_at,
            "rules/branches/": self._rules,
            "rulesets/": self._ruleset,
            "actions/workflows/": self._publish_runs,
        }

    def file(self, repo: str, path: str, ref: str) -> tuple[str, str] | None:
        assert repo == REPO and path == rr.RELEASE_PATH
        name = self.heads.get(ref, "main" if ref == self.history[-1] else "")
        text = self.files.get(name, {}).get(path)
        return None if text is None else (text, f"blob-{name}")

    def branch(self, repo: str, name: str) -> str | None:
        assert repo == REPO and name == "main"
        return self.history[-1] if self.history else None

    def add_pull(self, sha: str, **overrides: Any) -> int:
        branch = overrides.pop("branch", f"release/{sha}")
        number = len(self.pulls) + 1
        head = f"{number:040x}"
        self.heads[head] = branch
        pull = {
            "number": number,
            "state": "open",
            "user": {"login": BOT},
            "head": {"ref": branch, "repo": {"full_name": REPO}, "sha": head},
            "merged": False,
            **overrides,
        }
        self.pulls.append(pull)
        self.files[branch] = {rr.RELEASE_PATH: record(sha).render()}
        return number

    def call(self, method: str, path: str, payload: Any = None) -> Any:
        if self.error and self.error[0] in f"{method} {path}":
            raise web.HttpError(self.error[1], path)
        if method != "GET":
            self.writes.append(f"{method} {path}")
        tail = path.removeprefix(f"repos/{REPO}/")
        return getattr(self, f"_{method.lower()}")(tail, payload)

    def _get(self, path: str, _payload: Any) -> Any:
        if path.startswith("compare/"):
            return self._compare(*path.removeprefix("compare/").split("..."))
        for begin, answer in self.lists.items():
            if path.startswith(begin):
                return answer(path)
        if path.startswith("commits?"):
            assert path.startswith(f"commits?sha={self.history[-1]}&per_page=")
            return [{"sha": item} for item in reversed(self.history)]
        if path.startswith("pulls?"):
            query = path.removeprefix("pulls?").split("&")
            assert "base=main" in query and "per_page=100" in query
            pulls = self.pulls
            if "state=open" in query:
                pulls = [item for item in pulls if item["state"] == "open"]
            for part in query:
                if part.startswith("head="):
                    branch = part.removeprefix("head=VilnaCRM-Org:")
                    pulls = [item for item in pulls if item["head"]["ref"] == branch]
            return pulls
        number = int(path.split("/")[1])
        pull = self.pulls[number - 1]
        found = {**pull, "head": dict(pull["head"])}
        self.reads += 1
        if self.reads == self.push_after:
            # Somebody pushes after this read.
            pull["head"]["sha"] = "f" * 40
            self.heads["f" * 40] = pull["head"]["ref"]
        return found

    def _ruleset(self, path: str) -> dict[str, str]:
        return self.bypass.get(path, {"current_user_can_bypass": "never"})

    def _rules(self, path: str) -> list[Any]:
        branch, _, query = path.removeprefix("rules/branches/").partition("?")
        assert query == "per_page=100"
        return self.rules["release/*" if branch.startswith("release/") else branch]

    def _publish_runs(self, path: str) -> dict[str, Any]:
        """Return ``runs``; what a run does not name is that of a good one."""
        begin = "actions/workflows/publish.yml/runs?head_sha="
        assert path.startswith(begin) and path.endswith("&per_page=100")
        good = {
            "path": rp.PUBLISH_PATH,
            "event": "push",
            "head_branch": "main",
            "head_sha": path.removeprefix(begin).partition("&")[0],
            "head_repository": {"id": 1},
            "repository": {"id": 1},
            "conclusion": "success",
        }
        runs = [{**good, **run} for run in self.runs]
        return {"total_count": len(runs) + self.more_runs, "workflow_runs": runs}

    def _tree_at(self, path: str) -> dict[str, Any]:
        return self._tree(path.split("/")[2].removesuffix("?recursive=1"))

    def _tree(self, commit: str) -> dict[str, Any]:
        branch = self.heads.get(commit, "main")
        names = {"src/a.ts": "a", **self.files[branch]}
        if branch != "main" and self.extra_file:
            names[self.extra_file] = "x"
        tree = [
            {"path": name, "mode": "100644", "sha": text, "type": "blob"}
            for name, text in names.items()
        ]
        if branch != "main" and self.mode:
            tree = [{**item, "mode": self.mode} for item in tree]
        return {"tree": tree, "truncated": False}

    def _compare(self, base: str, head: str) -> dict[str, Any]:
        if head in self.heads:
            assert base == self.history[-1]
            commits = [{"sha": head, "parents": [{"sha": base}]}] * self.commits
            return {
                "status": "diverged" if self.behind else "ahead",
                "merge_base_commit": {"sha": base},
                "commits": commits,
            }
        if base not in self.history or head not in self.history:
            raise web.HttpError(404, "compare")
        order = self.history.index(head) - self.history.index(base)
        names = {0: "identical", 1: "ahead", -1: "behind"}
        files = [{"filename": name} for name in self.changed]
        return {"status": names[(order > 0) - (order < 0)], "files": files}

    def _post(self, path: str, payload: Any) -> Any:
        if path == "git/refs":
            branch = payload["ref"].removeprefix("refs/heads/")
            assert payload["sha"] == self.history[-1] and branch not in self.files
            self.files[branch] = dict(self.files["main"])
            return None
        if path == "pulls":
            assert payload["maintainer_can_modify"] is False
            sha = payload["head"].removeprefix("release/")
            text = self.files[payload["head"]]
            number = self.add_pull(sha)
            self.files[payload["head"]] = text
            return {"number": number}
        number = int(path.split("/")[1])
        self.comments.append((number, payload["body"]))
        return None

    def _put(self, path: str, payload: Any) -> None:
        if path.endswith("/merge"):
            pull = self.pulls[int(path.split("/")[1]) - 1]
            assert payload["merge_method"] == "squash"
            if payload["sha"] != pull["head"]["sha"]:
                raise web.HttpError(409, path)
            if self.refusal:
                raise web.HttpError(self.refusal, path)
            pull["state"] = "closed"
            return
        assert path == f"contents/{rr.RELEASE_PATH}"
        assert payload["sha"] == "blob-main"
        text = base64.b64decode(payload["content"]).decode()
        self.files[payload["branch"]][rr.RELEASE_PATH] = text

    def _patch(self, path: str, payload: Any) -> None:
        self.pulls[int(path.split("/")[1]) - 1].update(payload)

    def _delete(self, path: str, _payload: Any) -> None:
        branch = path.removeprefix("git/refs/heads/")
        if branch not in self.files:
            raise web.HttpError(422, path)
        del self.files[branch]


class FakeRegistry:
    """Tags of the image and the chart package."""

    def __init__(self, *published: str) -> None:
        self.image = {f"source-{sha}" for sha in published}
        self.chart = set(self.image)
        self.notes: dict[str, str] | None = {
            rp.TITLE_ANNOTATION: "website",
            rp.VERSION_ANNOTATION: "1.2.3",
        }
        self.private: set[str] = set()

    def token(self, repository: str) -> str | None:
        return None if repository in self.private else f"token:{repository}"

    def manifest(self, repository: str, tag: str, token: str) -> web.Manifest | None:
        assert token == f"token:{repository}"
        if repository == "vilnacrm-org/website":
            return web.Manifest(IMAGE, {}) if tag in self.image else None
        assert repository == "vilnacrm-org/charts/website"
        document = {} if self.notes is None else {"annotations": self.notes}
        return web.Manifest(CHART, document) if tag in self.chart else None


class FakeVerifier:
    """Records what was verified; refuses when told to."""

    def __init__(self, error: str = "", *built_on: str | None) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.error = error
        self.built_on = frozenset(built_on or {IMAGE})

    def verify(self, *args: str) -> frozenset[str | None]:
        self.calls.append(args)
        if self.error:
            raise sig.SignatureError(self.error)
        return self.built_on


@pytest.fixture(autouse=True)
def checked(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The commits whose origin was checked; test_release_origin.py has the rules."""
    seen: list[str] = []

    def check(self: ro.Origin, head: str) -> int:
        assert self.repo == REPO
        seen.append(head)
        return 1

    monkeypatch.setattr(ro.Origin, "check", check)
    return seen


def planner(
    github: FakeGitHub, registry: FakeRegistry, verifier: FakeVerifier | None = None
) -> rp.Planner:
    return rp.Planner(github, registry, verifier or FakeVerifier())  # type: ignore[arg-type]


def released(sha: str = C1) -> FakeGitHub:
    return FakeGitHub(record(sha).render())


# Plan


def test_the_newest_finished_publish_is_verified_and_planned(
    checked: list[str],
) -> None:
    registry = FakeRegistry(C2, C3, C4)
    registry.chart.discard(f"source-{C4}")  # still publishing
    verifier = FakeVerifier()
    plan = planner(released(), registry, verifier).plan("website")
    assert plan == rp.Plan("website", "open", "verified", C1, asdict(record(C3)))
    assert checked == [C3]
    assert verifier.calls == [
        (
            "website",
            C3,
            "ghcr.io/vilnacrm-org/website",
            IMAGE,
            f"ghcr.io/vilnacrm-org/charts/website@{CHART}",
        )
    ]


def test_the_first_release_replaces_the_placeholder() -> None:
    github = FakeGitHub(rr.placeholder("website"))
    verifier = FakeVerifier("", None)
    plan = planner(github, FakeRegistry(C1), verifier).plan("website")
    assert plan.action == "open" and plan.current is None and not plan.stale
    assert plan.record is not None and plan.record["source_sha"] == C1


@pytest.mark.parametrize(
    ("github", "registry", "reason"),
    [
        (FakeGitHub(None), FakeRegistry(C4), "does not exist"),
        (released(), FakeRegistry(), "no newer published commit"),
        (released(C4), FakeRegistry(C1, C2, C3, C4), "no newer published commit"),
        (released(C3), FakeRegistry(C1, C2, C3), "no newer published commit"),
    ],
)
def test_nothing_is_planned_without_a_newer_publish(
    github: FakeGitHub, registry: FakeRegistry, reason: str
) -> None:
    verifier = FakeVerifier()
    plan = planner(github, registry, verifier).plan("website")
    assert plan.action == "none" and reason in plan.reason
    assert verifier.calls == []


@pytest.mark.parametrize("name", ["website", "charts/website"])
def test_an_unreadable_package_is_named_and_not_released(name: str) -> None:
    registry = FakeRegistry(C4)
    registry.private = {f"vilnacrm-org/{name}"}
    plan = planner(released(), registry).plan("website")
    assert plan.action == "none" and "not public" in plan.reason


def test_the_merge_of_a_release_does_not_cause_the_next_one() -> None:
    github = released()
    github.changed = [rr.RELEASE_PATH]
    plan = planner(github, FakeRegistry(C2)).plan("website")
    assert (plan.action, plan.reason) == ("none", "only the release file changed")
    assert plan.current == C1


OTHER = "sha256:" + "d" * 64


@pytest.mark.parametrize("built_on", [(OTHER,), (None,), (IMAGE, None), (IMAGE, OTHER)])
def test_an_image_without_the_files_of_the_last_release_waits(
    built_on: tuple[str | None, ...],
) -> None:
    """Two pushes in a row: the first is released after the second was built."""
    verifier = FakeVerifier("", *built_on)
    planned = planner(released(), FakeRegistry(C2), verifier)
    plan = planned.plan("website")
    assert (plan.action, plan.current, plan.record) == ("stale", C1, None)
    assert f"the image of {C2} was not built on the released image" in plan.reason
    assert "the next push to main builds a fitting image" in plan.reason
    # The same for a commit that a maintainer names, unless they ask for it.
    assert planned.plan("website", C2).action == "stale"
    urgent = planned.plan("website", None, True)
    assert (urgent.action, urgent.stale, urgent.forced) == ("open", True, False)
    assert urgent.record == asdict(record(C2))


def test_the_first_release_has_no_predecessor() -> None:
    github = FakeGitHub(rr.placeholder("website"))
    plan = planner(github, FakeRegistry(C1)).plan("website")
    assert plan.action == "stale" and "there is none" in plan.reason


def test_an_urgent_release_of_a_fitting_image_is_an_ordinary_one() -> None:
    plan = planner(released(), FakeRegistry(C2)).plan("website", None, True)
    assert plan == rp.Plan("website", "open", "verified", C1, asdict(record(C2)))


def test_an_urgent_release_must_be_proven_too() -> None:
    verifier = FakeVerifier("not proven")
    with pytest.raises(sig.SignatureError, match="not proven"):
        planner(released(), FakeRegistry(C4), verifier).plan("website", None, True)


def test_other_services_need_no_predecessor(monkeypatch: pytest.MonkeyPatch) -> None:
    assert rp.PREDECESSOR_SERVICES == {"crm", "website"}
    monkeypatch.setattr(rp, "PREDECESSOR_SERVICES", frozenset({"crm"}))
    verifier = FakeVerifier("", None)
    assert planner(released(), FakeRegistry(C2), verifier).plan("website").reason == (
        "verified"
    )


def test_an_artifact_that_is_not_proven_is_refused() -> None:
    # Cross-service, wrong signer, missing attestation: all of them end here.
    with pytest.raises(sig.SignatureError, match="not proven"):
        verifier = FakeVerifier("not proven")
        planner(released(), FakeRegistry(C4), verifier).plan("website")


def test_a_commit_of_an_untrusted_origin_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def check(_self: ro.Origin, head: str) -> int:
        raise ro.OriginError(f"commit {head} has no merged pull request")

    monkeypatch.setattr(ro.Origin, "check", check)
    verifier = FakeVerifier()
    with pytest.raises(ro.OriginError, match="has no merged pull request"):
        planner(released(), FakeRegistry(C4), verifier).plan("website")
    assert verifier.calls == []


def test_a_release_that_does_not_descend_from_the_current_one_is_refused() -> None:
    for github in (released(C4), released(ELSEWHERE)):
        verifier = FakeVerifier()
        with pytest.raises(rp.RefusedError, match="does not descend"):
            planner(github, FakeRegistry(C2), verifier).plan("website", C2)
        assert verifier.calls == []


def test_a_rewritten_main_is_refused() -> None:
    # The released commit is no longer in the history of main.
    with pytest.raises(rp.RefusedError, match="does not descend"):
        planner(released(ELSEWHERE), FakeRegistry(C4)).plan("website")


def test_other_compare_errors_are_not_taken_for_an_answer() -> None:
    github = released()
    github.error = ("GET repos/VilnaCRM-Org/website/compare", 502)
    with pytest.raises(web.HttpError):
        planner(github, FakeRegistry(C4)).plan("website")


def test_a_maintainer_may_name_an_older_commit_of_main() -> None:
    plan = planner(released(), FakeRegistry(C2, C4)).plan("website", C2)
    assert plan.forced and plan.record is not None
    assert plan.record["source_sha"] == C2
    head = planner(released(), FakeRegistry(C4)).plan("website", C4)
    assert head.record is not None and head.record["source_sha"] == C4


@pytest.mark.parametrize(
    ("sha", "reason"),
    [
        (ELSEWHERE, "is not a commit of main"),
        ("main", "must be a full lowercase SHA"),
        (C2[:12], "must be a full lowercase SHA"),
        (C2 + "?x", "must be a full lowercase SHA"),
    ],
)
def test_a_named_commit_must_be_on_main(sha: str, reason: str) -> None:
    with pytest.raises(rp.RefusedError, match=reason):
        planner(released(), FakeRegistry(sha)).plan("website", sha)


@pytest.mark.parametrize(
    ("notes", "reason"),
    [
        (None, "not named like the service"),
        (
            {rp.TITLE_ANNOTATION: "crm", rp.VERSION_ANNOTATION: "1.2.3"},
            "not named like the service",
        ),
        ({rp.TITLE_ANNOTATION: "website"}, "invalid chart version"),
        (
            {rp.TITLE_ANNOTATION: "website", rp.VERSION_ANNOTATION: "latest"},
            "invalid chart version",
        ),
    ],
)
def test_the_chart_must_name_the_service_and_a_version(
    notes: dict[str, str] | None, reason: str
) -> None:
    registry = FakeRegistry(C4)
    registry.notes = notes
    with pytest.raises((rp.RefusedError, rr.RecordError), match=reason):
        planner(released(), registry).plan("website")


def test_a_repository_without_main_is_refused() -> None:
    github = released()
    github.history = []
    with pytest.raises(rp.RefusedError, match="has no branch main"):
        planner(github, FakeRegistry(C4)).plan("website")


def test_an_edited_release_file_stops_the_service() -> None:
    github = FakeGitHub(record().render() + "extra: 1\n")
    with pytest.raises(rr.RecordError, match="not in a canonical form"):
        planner(github, FakeRegistry(C4)).plan("website")


# Open


def open_plan(sha: str = C3, **overrides: Any) -> rp.Plan:
    plan = rp.Plan("website", "open", "verified", C1, asdict(record(sha)))
    return replace(plan, **overrides)


def publish(github: FakeGitHub, plan: rp.Plan) -> str:
    return rp.Publisher(github, BOT).open(plan)  # type: ignore[arg-type]


def strict(github: FakeGitHub, policy: bool | None) -> None:
    """Let the ruleset of ``main`` ask for an up-to-date branch, or not."""
    parameters = github.rules["main"][-1]["parameters"]
    if policy is not None:
        parameters["strict_required_status_checks_policy"] = policy


class Waiting:
    """A publisher whose time passes only in its pauses."""

    def __init__(self, github: FakeGitHub, auto_merge: bool = True) -> None:
        self.now = 0.0
        self.pauses = 0
        self.during: Callable[[int], object] = lambda _pause: None
        self.publisher = rp.Publisher(
            github,  # type: ignore[arg-type]
            BOT,
            auto_merge,
            lambda: self.now,
            self._sleep,
        )

    def _sleep(self, seconds: float) -> None:
        self.now += seconds
        self.pauses += 1
        self.during(self.pauses)

    def open(self) -> str:
        return self.publisher.open(open_plan())


def test_a_release_without_the_last_files_is_never_merged_by_the_app() -> None:
    github = released()
    publisher = rp.Publisher(github, BOT, True)  # type: ignore[arg-type]
    assert publisher.open(open_plan(stale=True)) == "release pull request #1 is open"
    assert not [item for item in github.writes if item.endswith("/merge")]
    assert publisher.open(open_plan()) == "release pull request #1 is merged"


@pytest.mark.parametrize("stale", [False, True])
def test_the_pull_request_says_when_files_are_missing(
    monkeypatch: pytest.MonkeyPatch, stale: bool
) -> None:
    github, bodies = released(), []
    real = github._post

    def post(path: str, payload: Any) -> Any:
        if path == "pulls":
            bodies.append(payload["body"])
        return real(path, payload)

    monkeypatch.setattr(github, "_post", post)
    publish(github, open_plan(stale=stale))
    (body,) = bodies
    assert ("the files of the last release are missing" in body) is stale


def test_the_pull_request_changes_only_the_release_file() -> None:
    github = released()
    assert publish(github, open_plan()) == "release pull request #1 is open"
    pull = github.pulls[0]
    assert pull["state"] == "open" and pull["head"]["ref"] == f"release/{C3}"
    assert github.files[f"release/{C3}"] == {rr.RELEASE_PATH: record(C3).render()}
    assert github.writes == [
        f"DELETE repos/{REPO}/git/refs/heads/release/{C3}",
        f"POST repos/{REPO}/git/refs",
        f"PUT repos/{REPO}/contents/{rr.RELEASE_PATH}",
        f"POST repos/{REPO}/pulls",
    ]


def test_a_second_run_changes_nothing() -> None:
    github = released()
    publish(github, open_plan())
    github.writes.clear()
    assert "is open" in publish(github, open_plan())
    assert github.writes == []


def test_older_release_pull_requests_are_superseded_and_others_are_left() -> None:
    github = released()
    old = github.add_pull(C2)
    newer = github.add_pull(C4)
    human = github.add_pull(C2, user={"login": "someone"})
    fork = github.add_pull(C2, head={"ref": f"release/{C2}", "repo": None})
    other = github.add_pull(C2, branch="feature")
    publish(github, open_plan(C3))
    states = {item["number"]: item["state"] for item in github.pulls}
    assert states.pop(old) == "closed"
    assert states.pop(6) == "open"
    assert states == {number: "open" for number in (newer, human, fork, other)}
    assert github.comments == [(old, "Superseded by #6.")]
    assert f"release/{C2}" not in github.files


def test_a_closed_release_is_reopened_only_for_a_maintainer() -> None:
    github = released()
    github.add_pull(C3, state="closed")
    assert "nothing to do" in publish(github, open_plan())
    assert github.writes == [] and len(github.pulls) == 1
    assert "#2 is open" in publish(github, open_plan(forced=True))


def test_a_pull_request_with_anything_else_is_closed() -> None:
    def more_files(github: FakeGitHub) -> None:
        github.extra_file = "src/index.ts"

    def more_commits(github: FakeGitHub) -> None:
        github.commits = 2

    def a_link(github: FakeGitHub) -> None:
        github.mode = "120000"

    def other_content(github: FakeGitHub) -> None:
        github.files[f"release/{C3}"] = {rr.RELEASE_PATH: record(C4).render()}

    def no_file(github: FakeGitHub) -> None:
        github.files[f"release/{C3}"] = {}

    for change in (more_files, more_commits, a_link, other_content, no_file):
        github = released()
        github.add_pull(C3)
        change(github)
        with pytest.raises(rp.RefusedError, match="not exactly the release"):
            publish(github, open_plan())
        assert github.pulls[0]["state"] == "closed"
        assert f"release/{C3}" not in github.files


@pytest.mark.parametrize("current", [None, rr.placeholder("website"), "C2"])
def test_a_release_that_happened_meanwhile_stops_the_run(current: str | None) -> None:
    github = FakeGitHub(record(C2).render() if current == "C2" else current)
    with pytest.raises(rp.RefusedError, match="changed after the plan"):
        publish(github, open_plan())
    assert github.writes == []


def test_a_release_that_another_run_made_already_is_no_error() -> None:
    github = FakeGitHub(record(C3).render())
    assert publish(github, open_plan()).endswith("is released already; nothing to do")
    assert github.writes == []


def test_the_app_merges_only_what_it_verified_and_the_rules_allow() -> None:
    def merge(github: FakeGitHub) -> str:
        return Waiting(github).open()

    github = released()
    for status in (405, 409):
        github.refusal = status
        with pytest.raises(rp.RefusedError, match="#1 could not be merged for 30 min"):
            merge(github)
        assert github.pulls[0]["state"] == "open"
    github.refusal = 500
    with pytest.raises(web.HttpError):
        merge(github)
    github.refusal = 0
    github.writes.clear()
    assert merge(github) == "release pull request #1 is merged"
    assert github.writes == [f"PUT repos/{REPO}/pulls/1/merge"]
    github = released()
    github.add_pull(C3)
    github.extra_file = "src/index.ts"
    with pytest.raises(rp.RefusedError, match="not exactly the release"):
        merge(github)
    assert not any(item.endswith("/merge") for item in github.writes)


def test_a_push_during_the_check_stops_the_merge() -> None:
    github = released()
    github.add_pull(C3)
    github.push_after = 1
    publisher = rp.Publisher(github, BOT, auto_merge=True)  # type: ignore[arg-type]
    with pytest.raises(rp.RefusedError, match="changed while it was checked"):
        publisher.open(open_plan())
    assert github.writes == []
    # After the last read, GitHub compares the commit of the merge call itself.
    github = released()
    github.add_pull(C3)
    seen: list[Any] = []
    real = github.call

    def call(method: str, path: str, payload: Any = None) -> Any:
        if path.endswith("/merge"):
            seen.append(payload["sha"])
            raise web.HttpError(409, path)
        return real(method, path, payload)

    github.push_after = 2
    github.call = call  # type: ignore[method-assign]
    publisher = rp.Publisher(github, BOT, auto_merge=True)  # type: ignore[arg-type]
    with pytest.raises(rp.RefusedError, match="changed after it was checked"):
        publisher.open(open_plan())
    assert seen == [f"{1:040x}"]


@pytest.mark.parametrize("pauses", [0, 1, 3, 59, 60])
def test_one_run_waits_for_the_check_and_merges(pauses: int) -> None:
    github = released()
    github.refusal = 405 if pauses else 0
    waiting = Waiting(github)

    def during(pause: int) -> None:
        github.refusal = 0 if pause == pauses else 405

    waiting.during = during
    assert waiting.open() == "release pull request #1 is merged"
    assert waiting.pauses == pauses


def test_the_wait_for_the_check_is_bounded() -> None:
    github = released()
    github.refusal = 405
    waiting = Waiting(github)
    with pytest.raises(rp.RefusedError, match="A check failed or is missing"):
        waiting.open()
    assert waiting.pauses * rp.MERGE_PAUSE == rp.MERGE_WAIT == 1800
    # The pull request stays, so the next run or a person can merge it.
    assert github.pulls[0]["state"] == "open"


@pytest.mark.parametrize(
    ("change", "state"),
    [({"state": "closed"}, "closed"), ({"state": "closed", "merged": True}, "merged")],
)
def test_a_person_ends_the_wait(change: dict[str, Any], state: str) -> None:
    github = released()
    github.refusal = 405
    waiting = Waiting(github)
    waiting.during = lambda pause: github.pulls[0].update(change if pause == 2 else {})
    assert waiting.open() == f"release pull request #1 is {state}"
    assert waiting.pauses == 2


def test_a_branch_behind_main_does_not_hold_up_the_next_release() -> None:
    github = released()
    github.refusal = 405
    waiting = Waiting(github)
    strict(github, True)
    waiting.during = lambda pause: setattr(github, "behind", pause == 2)
    with pytest.raises(rp.RefusedError, match="#1 is behind main"):
        waiting.open()
    assert waiting.pauses == 2
    assert github.pulls[0]["state"] == "open"


@pytest.mark.parametrize("policy", [None, False])
def test_a_branch_behind_main_is_merged_where_no_rule_forbids_it(
    policy: bool | None,
) -> None:
    github = released()
    github.refusal, github.behind = 405, True
    strict(github, policy)
    waiting = Waiting(github)
    waiting.during = lambda pause: setattr(github, "refusal", 405 * (pause < 3))
    assert waiting.open() == "release pull request #1 is merged"
    assert waiting.pauses == 3


@pytest.mark.parametrize(
    ("change", "state"),
    [({"merged": True, "state": "closed"}, "merged"), ({"state": "closed"}, "closed")],
)
def test_a_person_who_ends_it_between_two_reads_is_no_failure(
    monkeypatch: pytest.MonkeyPatch, change: dict[str, Any], state: str
) -> None:
    github = released()
    github.refusal, github.behind = 405, True
    strict(github, True)
    read = rp.main_commit

    def merged_meanwhile(client: Any, repo: str) -> str:
        if github.writes and github.writes[-1].endswith("/merge"):
            github.pulls[0].update(change)
        return read(client, repo)

    monkeypatch.setattr(rp, "main_commit", merged_meanwhile)
    assert Waiting(github).open() == f"release pull request #1 is {state}"


def test_a_short_outage_does_not_end_the_wait() -> None:
    github = released()
    github.refusal = 405
    waiting = Waiting(github)
    outages = iter([500, 500, 405, 500, 503])

    waiting.during = lambda _pause: setattr(github, "refusal", next(outages, 0))
    assert waiting.open() == "release pull request #1 is merged"
    assert waiting.pauses == 6


@pytest.mark.parametrize("path", ["/merge", "GET repos/VilnaCRM-Org/website/pulls/1"])
def test_a_lasting_error_ends_the_wait(path: str) -> None:
    github = released()
    github.refusal = 405
    waiting = Waiting(github)
    waiting.during = lambda _pause: setattr(github, "error", (path, 403))
    with pytest.raises(web.HttpError, match="HTTP 403"):
        waiting.open()
    assert waiting.pauses == rp.MAX_FAILURES


def test_a_lost_answer_of_the_merge_counts_as_merged() -> None:
    github = released()
    real = github._put

    def put(path: str, payload: Any) -> None:
        real(path, payload)
        if path.endswith("/merge"):
            github.pulls[0]["merged"] = True
            raise web.HttpError(0, path)

    github._put = put  # type: ignore[method-assign]
    waiting = Waiting(github)
    assert waiting.open() == "release pull request #1 is merged"
    assert waiting.pauses == 0


def test_a_push_during_the_wait_ends_it() -> None:
    github = released()
    github.refusal = 405
    waiting = Waiting(github)
    waiting.during = lambda _pause: github.pulls[0]["head"].update(sha="f" * 40)
    with pytest.raises(rp.RefusedError, match="changed after it was checked"):
        waiting.open()
    assert waiting.pauses == 1


def _without(branch: str, kind: str) -> Callable[[dict[str, list[Any]]], None]:
    def change(found: dict[str, list[Any]]) -> None:
        found[branch] = [item for item in found[branch] if item["type"] != kind]

    return change


def _reviewer(**values: Any) -> Callable[[dict[str, list[Any]]], None]:
    return lambda found: found["main"][3]["parameters"]["required_reviewers"][0].update(
        values
    )


def _check(**values: Any) -> Callable[[dict[str, list[Any]]], None]:
    return lambda found: found["main"][4]["parameters"]["required_status_checks"][
        0
    ].update(values)


@pytest.mark.parametrize(
    ("change", "missing"),
    [
        (_without("main", "deletion"), "the rules of main"),
        (_without("main", "non_fast_forward"), "the rules of main"),
        (_without("main", "required_status_checks"), "the required check"),
        (_check(integration_id=None), "the required check"),
        (_check(context="another check"), "the required check"),
        (_reviewer(minimum_approvals=0), "the review of code"),
        (_reviewer(file_patterns=["*.md", "!deploy/chart/release.yaml"]), "the review"),
        (_reviewer(file_patterns=[*rp.ALL_FILES]), "the review of code"),
        (
            _reviewer(file_patterns=["**", "!deploy/chart/release.yaml"]),
            "the review of code",
        ),
        (
            _reviewer(
                file_patterns=[*rp.ALL_FILES, "!src/**", "!deploy/chart/release.yaml"]
            ),
            "the review of code",
        ),
        (_without("release/*", "creation"), r"the rules of release/\*"),
        (_without("release/*", "update"), r"the rules of release/\*"),
        (_without("deploy/prod", "update"), "the rules of deploy/prod"),
        (lambda found: [item.clear() for item in found.values()], "main, the required"),
    ],
)
def test_the_app_never_merges_where_a_rule_is_missing(
    change: Callable[[dict[str, list[Any]]], object], missing: str
) -> None:
    github = released()
    change(github.rules)
    waiting = Waiting(github)
    with pytest.raises(rp.RefusedError, match=f"waits for a person: .*{missing}"):
        waiting.open()
    # The pull request stays open for a person.
    assert github.pulls[0]["state"] == "open"
    assert not any(item.endswith("/merge") for item in github.writes)


def test_flag_files_may_be_excepted_only_where_flags_lint_is_required() -> None:
    excepted = ["!deploy/chart/release.yaml", "!deploy/flags/prod.yaml"]
    excepted = [*rp.ALL_FILES, *excepted, "!deploy/flags/test.yaml"]
    github = released()
    _reviewer(file_patterns=excepted)(github.rules)
    with pytest.raises(rp.RefusedError, match="waits for a person: .*the review"):
        Waiting(github).open()
    github = released()
    _reviewer(file_patterns=excepted)(github.rules)
    checks = github.rules["main"][4]["parameters"]["required_status_checks"]
    checks.append({"context": "flags / Flags lint", "integration_id": 15368})
    assert Waiting(github).open() == "release pull request #1 is merged"


@pytest.mark.parametrize("number", ["1", "2", "3"])
@pytest.mark.parametrize(
    "answer",
    [
        {"current_user_can_bypass": "always"},
        {"current_user_can_bypass": "pull_requests_only"},
        {},
    ],
)
def test_the_app_never_merges_where_it_may_bypass_a_rule_of_main(
    number: str, answer: dict[str, str]
) -> None:
    github = released()
    github.bypass[f"rulesets/{number}"] = answer
    with pytest.raises(rp.RefusedError, match="lacks rules of main that bind the App"):
        Waiting(github).open()
    assert not any(item.endswith("/merge") for item in github.writes)


def test_the_documented_rule_holds_the_patterns_that_the_app_demands() -> None:
    text = (ROOT / "docs/automatic-releases.md").read_text()
    block = text.partition("file_patterns: [")[2].partition("]")[0]
    patterns = [item.strip().strip('"') for item in block.split(",")]
    assert patterns[-1] == f"!{rr.RELEASE_PATH}"
    assert set(patterns[:-1]) == rp.ALL_FILES


@pytest.mark.parametrize("path", ["rules/branches/", "rulesets/"])
def test_the_app_does_not_merge_when_the_rules_cannot_be_read(path: str) -> None:
    github = released()
    github.error = (path, 403)
    with pytest.raises(web.HttpError, match="HTTP 403"):
        Waiting(github).open()
    assert not any(item.endswith("/merge") for item in github.writes)


def test_a_person_merges_while_the_switch_is_off() -> None:
    github = released()
    waiting = Waiting(github, auto_merge=False)
    assert waiting.open() == "release pull request #1 is open"
    assert waiting.pauses == 0
    assert not any(item.endswith("/merge") for item in github.writes)


def test_a_plan_without_a_release_opens_nothing() -> None:
    for plan in (open_plan(action="none"), open_plan(record=None)):
        with pytest.raises(rp.RefusedError, match="no release"):
            publish(released(), plan)


def test_a_failed_branch_deletion_stops_the_run() -> None:
    github = released()
    github.error = ("DELETE", 403)
    with pytest.raises(web.HttpError):
        publish(github, open_plan())


# Command line


def catalog(root: Path, *names: str) -> Path:
    directory = root / rp.TENANTS_DIR
    directory.mkdir(parents=True)
    for name in names:
        (directory / f"{name}.yaml").write_text("tenant: {}\n", encoding="utf-8")
    return root


def test_the_catalog_of_this_repository_is_the_allow_list(tmp_path: Path) -> None:
    assert rp.catalog_services(ROOT) == [
        "api-gateway-service",
        "core-service",
        "crm",
        "notification-service",
        "user-service",
        "website",
    ]
    # One name of the gateway for the release and for the ApplicationSet.
    assert rp.REPOSITORIES == {ps.GATEWAY_NAME: ps.GATEWAY_REPOSITORY}
    assert ps.repository("api-gateway") == "api-gateway-service"
    assert ps.repository("crm") == "crm"
    with pytest.raises(rp.RefusedError, match="is empty or holds an invalid name"):
        rp.catalog_services(tmp_path)
    with pytest.raises(rp.RefusedError, match="is empty or holds an invalid name"):
        rp.catalog_services(catalog(tmp_path, "Bad_Name"))


def run_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *argv: str
) -> tuple[int, dict[str, Any]]:
    outcomes: dict[str, Any] = {
        "crm": rp.RefusedError("no"),
        "website": rp.Plan("website", "open", "verified", C1, asdict(record(C3))),
        "zeta": rp.Plan("zeta", "none", "no newer published commit"),
        "stale": rp.Plan("stale", "stale", "waits"),
    }

    def plan(
        self: rp.Planner, service: str, source_sha: str | None, allow_stale: bool
    ) -> rp.Plan:
        assert self.github.token == "read-token"
        assert allow_stale is ("true" in argv and "--wait" not in argv)
        assert source_sha == (C3 if "--source-sha" in argv else None)
        outcome = outcomes[service]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(rp.Planner, "plan", plan)
    output = tmp_path / "github-output"
    code = rp.main(
        [
            "--root",
            str(catalog(tmp_path / "root", *outcomes)),
            "plan",
            "--output-dir",
            str(tmp_path / "plans"),
            "--github-output",
            str(output),
            *argv,
        ],
        env={"GH_TOKEN": "read-token", **RUN},
    )
    lines = output.read_text().splitlines() if output.exists() else []
    return code, {k: json.loads(v) for k, v in (line.split("=", 1) for line in lines)}


@pytest.mark.parametrize(
    ("runs", "state"),
    [
        ([{"conclusion": "failure"}], "failure"),
        ([{"conclusion": "cancelled"}], "cancelled"),
        ([{"conclusion": "skipped"}], "skipped"),
        ([{"conclusion": None}], "not finished"),
        ([], "none found"),
        ([{}, {"conclusion": "failure"}], "failure, success"),
        ([{"event": "workflow_dispatch"}], "of another kind"),
        ([{"head_branch": "feat/x"}], "of another kind"),
        ([{"head_sha": C1}], "of another kind"),
        ([{"head_repository": {"id": 2}}], "of another kind"),
        ([{"path": ".github/workflows/other.yml"}], "of another kind"),
    ],
)
@pytest.mark.parametrize("wanted", [None, C3])
def test_a_build_whose_publish_run_is_no_success_is_not_released(
    runs: list[dict[str, Any]], state: str, wanted: str | None
) -> None:
    # Both tags exist and the signatures are fine: only the smoke test failed.
    github = released()
    github.runs = runs
    verifier = FakeVerifier()
    plan = planner(github, FakeRegistry(C3), verifier).plan("website", wanted, True)
    reason = f"the publish run of {C3} is no success: {state}"
    assert plan == rp.Plan("website", "unfinished", reason, C1)
    assert verifier.calls == []


def test_a_list_of_publish_runs_that_is_not_complete_is_no_success() -> None:
    github = released()
    github.more_runs = 1
    assert planner(github, FakeRegistry(C3)).plan("website").action == "unfinished"


def test_a_publish_run_that_cannot_be_read_opens_nothing() -> None:
    github = released()
    github.error = ("publish.yml/runs", 403)
    with pytest.raises(web.HttpError):
        planner(github, FakeRegistry(C3)).plan("website")


def test_several_good_publish_runs_are_fine() -> None:
    github = released()
    github.runs = [{}, {"path": f"{rp.PUBLISH_PATH}@refs/heads/main"}]
    assert planner(github, FakeRegistry(C3)).plan("website").action == "open"


def test_plan_reports_open_and_refused_services(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, outputs = run_plan(tmp_path, monkeypatch)
    assert code == 0 and outputs == {"open": ["website"], "refused": ["crm"]}
    out = capsys.readouterr().out.splitlines()
    assert "::error::crm: no" in out
    # Reported once, and the run stays green.
    assert [item for item in out if "waits" in item] == [
        "::notice::stale: stale (waits)"
    ]
    assert "zeta: none (no newer published commit)" in out
    assert [item.name for item in (tmp_path / "plans").iterdir()] == ["website.json"]
    text = (tmp_path / "plans/website.json").read_text(encoding="utf-8")
    assert rp.Plan(**unseal(text, RUN, time.time())) == open_plan()


class Looks:
    """Answers of the planner, one per look, with a clock that only sleeping moves."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.now = 0.0
        self.seen = 0

    def plan(self, service: str, _source_sha: str | None, _stale: bool) -> rp.Plan:
        answer = self.answers[min(self.seen, len(self.answers) - 1)]
        self.seen += 1
        if isinstance(answer, Exception):
            raise answer
        return answer

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def run(self, wait: bool = True) -> rp.Outcome:
        planner: Any = self
        return rp._look_until(
            lambda: rp._look(planner, ["website"], "", False),
            wait,
            lambda: self.now,
            self.sleep,
        )


NOTHING = rp.Plan("website", "none", "no newer published commit")
OUTAGE = web.HttpError(503, "x")


@pytest.mark.parametrize(
    ("answers", "looks"),
    [
        ((open_plan(),), 1),
        ((NOTHING, NOTHING, open_plan()), 3),
        ((rp.Plan("website", "stale", "waits"), open_plan()), 2),
        ((rp.Plan("website", "unfinished", "smoke"), open_plan()), 2),
        ((OUTAGE, OUTAGE, NOTHING, OUTAGE, OUTAGE, open_plan()), 6),
    ],
)
def test_a_scheduled_run_looks_until_there_is_a_release(
    answers: tuple[Any, ...], looks: int
) -> None:
    world = Looks(*answers)
    outcome = world.run()
    assert outcome == rp.Outcome((open_plan(),), (), False)
    assert (world.seen, world.now) == (looks, (looks - 1) * rp.LOOK_PAUSE)


def test_the_look_for_a_release_is_bounded() -> None:
    world = Looks(NOTHING)
    assert world.run() == rp.Outcome((), (), False)
    assert world.now == rp.LOOK_WAIT


@pytest.mark.parametrize(
    ("answer", "looks"),
    [
        (rp.RefusedError("no"), 1),
        (OUTAGE, rp.MAX_FAILURES),
        (rp.SignatureError("cosign verify failed"), rp.MAX_FAILURES),
    ],
)
def test_a_refused_build_and_a_lasting_outage_end_the_look(
    answer: Exception, looks: int
) -> None:
    world = Looks(answer)
    assert world.run().refused == ("website",)
    assert world.seen == looks


def test_a_refused_build_beside_an_outage_ends_the_look() -> None:
    planner: Any = Looks(OUTAGE, rp.RefusedError("no"))
    outcome = rp._look(planner, ["crm", "website"], "", False)
    assert outcome == rp.Outcome((), ("crm", "website"), False)


@pytest.mark.parametrize("answer", [NOTHING, OUTAGE, open_plan()])
def test_a_run_by_hand_looks_once(answer: Any) -> None:
    world = Looks(answer)
    world.run(wait=False)
    assert (world.seen, world.now) == (1, 0)


@pytest.mark.parametrize(("value", "waits"), [("true", True), ("false", False)])
def test_only_true_makes_the_plan_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str, waits: bool
) -> None:
    seen: list[bool] = []

    def look_until(look: Any, wait: bool, *_clock: Any) -> rp.Outcome:
        seen.append(wait)
        return look()

    monkeypatch.setattr(rp, "_look_until", look_until)
    code, outputs = run_plan(tmp_path, monkeypatch, "--wait", value)
    assert code == 0 and outputs == {"open": ["website"], "refused": ["crm"]}
    assert seen == [waits]


def test_a_plan_is_sealed_when_the_long_look_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [1000.0]
    monkeypatch.setattr(rp.time, "time", lambda: now[0])

    def look_until(look: Any, *_rest: Any) -> rp.Outcome:
        now[0] += rp.LOOK_WAIT
        return look()

    monkeypatch.setattr(rp, "_look_until", look_until)
    run_plan(tmp_path, monkeypatch, "--wait", "true")
    text = (tmp_path / "plans/website.json").read_text()
    assert json.loads(text)["made"] == 1000 + rp.LOOK_WAIT


def test_plan_can_be_limited_to_one_service_and_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    code, outputs = run_plan(
        tmp_path, monkeypatch, "--service", "website", "--source-sha", C3
    )
    assert code == 0 and outputs == {"open": ["website"], "refused": []}


@pytest.mark.parametrize("value", ["true", "false", "", "True"])
def test_only_true_allows_a_stale_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    argv = ("--service", "website", "--allow-stale-predecessor", value)
    code, outputs = run_plan(tmp_path, monkeypatch, *argv)
    assert code == 0 and outputs["open"] == ["website"]


@pytest.mark.parametrize(
    ("argv", "reason"),
    [
        (("--allow-stale-predecessor", "true"), "needs a service"),
        (("--service", "unknown"), "not in the tenant catalog"),
        (("--service", "../x"), "not in the tenant catalog"),
        (("--source-sha", C3), "a source commit needs a service"),
    ],
)
def test_plan_refuses_a_selection_outside_the_catalog(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: tuple[str, ...],
    reason: str,
) -> None:
    assert run_plan(tmp_path, monkeypatch, *argv) == (1, {})
    assert reason in capsys.readouterr().err


@pytest.mark.parametrize("value", ["", "True", "true"])
def test_the_pull_request_links_the_checks_only_when_switched_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    github, bodies = released(), []
    real = github._post

    def post(path: str, payload: Any) -> Any:
        if path == "pulls":
            bodies.append(payload["body"])
        return real(path, payload)

    monkeypatch.setattr(github, "_post", post)
    monkeypatch.setattr(rp, "GitHub", lambda _token, _opener: github)
    path = tmp_path / "plan.json"
    path.write_text(seal(asdict(open_plan()), RUN, time.time()), encoding="utf-8")
    argv = ["open", "--plan", str(path), "--bot", BOT, "--link-checks", value]
    monkeypatch.setattr(github, "token", "app-token", raising=False)
    assert rp.main(argv, env={"GH_TOKEN": "app-token", **RUN}) == 0
    page = f"https://github.com/VilnaCRM-Org/website/commit/{C3}/checks"
    old = rp._body(record(C3), False)
    want = f"{old}\nThe quality target and the publish of the commit: {page}\n"
    assert bodies == [want if value == "true" else old]


def test_open_reads_the_plan_and_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "plan.json"
    path.write_text(seal(asdict(open_plan()), RUN, time.time()), encoding="utf-8")
    seen: list[Any] = []

    def fake_open(self: rp.Publisher, plan: rp.Plan) -> str:
        seen.append((self.bot, self.github.token, self.auto_merge, plan))
        return "done"

    monkeypatch.setattr(rp.Publisher, "open", fake_open)
    argv: Sequence[str] = ["open", "--plan", str(path), "--bot", BOT]
    assert rp.main(argv, env={"GH_TOKEN": "app-token", **RUN}) == 0
    assert capsys.readouterr().out == "done\n"
    for value in ("", "false", "True", "true"):
        call = [*argv, "--auto-merge", value]
        assert rp.main(call, env={"GH_TOKEN": "app-token", **RUN}) == 0
    assert seen == [
        (BOT, "app-token", merge, open_plan())
        for merge in (False, False, False, False, True)
    ]
    capsys.readouterr()
    assert rp.main(argv, env={}) == 1
    assert "GH_TOKEN is not set" in capsys.readouterr().err
    seen.clear()
    again = {"GH_TOKEN": "app-token", **RUN, "GITHUB_RUN_ATTEMPT": "2"}
    assert rp.main(argv, env=again) == 1
    assert "this is run 77.2" in capsys.readouterr().err
    path.write_text(seal(asdict(open_plan()), RUN, time.time() - 3600))
    assert rp.main(argv, env={"GH_TOKEN": "app-token", **RUN}) == 1
    assert "too old" in capsys.readouterr().err and seen == []
