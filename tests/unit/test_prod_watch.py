"""Watching prod after a promotion, and what follows a failure (S8.8, issue 464)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _release_http as web  # noqa: E402
import _site_probe as probe  # noqa: E402
import prod_branch as pb  # noqa: E402
import prod_watch as pw  # noqa: E402
import release_record as rr  # noqa: E402

NEW, OLD = ("2" * 40, "1" * 40)
HEAD = "d" * 40
DOWN: set[str] = set()


class Site:
    """Prod as one set of answers per look; the last one stays."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.time = 0.0
        self.looks: list[set[str]] = [{OLD}]
        self.seen = 0
        monkeypatch.setattr(pw, "answers", self._answers)
        self.clock = pw.Clock(lambda: self.time, self._sleep)

    def _sleep(self, seconds: float) -> None:
        self.time += seconds

    def _answers(self, _opener: Any, hosts: Any) -> set[str]:
        assert hosts == probe.SITES["website"]["prod"]
        look = self.looks[min(self.seen, len(self.looks) - 1)]
        self.seen += 1
        if not look:
            raise probe.StateError("vilnacrm.com: HTTPError")
        return look

    def watch(self, *looks: set[str]) -> str:
        self.looks, self.seen, self.time = list(looks), 0, 0.0
        hosts = probe.SITES["website"]["prod"]
        return pw.watch(None, hosts, NEW, self.clock)  # type: ignore[arg-type]


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Site:
    return Site(monkeypatch)


BOTH = {OLD, NEW}
ALL = pw.LIMIT // pw.PAUSE


def test_a_rollout_that_ends_with_the_new_commit_is_healthy(site: Site) -> None:
    assert site.watch({OLD}, {OLD}, BOTH, BOTH, {NEW}) == "healthy"
    assert site.seen == 4 + pw.WINDOW
    # One bad answer near the end only delays the verdict.
    assert site.watch(*[{NEW}] * 9, DOWN, {NEW}) == "healthy"
    assert site.seen == 10 + pw.WINDOW


def test_an_aborted_canary_failed_as_soon_as_the_new_commit_is_gone(
    site: Site,
) -> None:
    assert site.watch({OLD}, BOTH, BOTH, {OLD}) == "failed"
    assert site.seen == 3 + pw.WINDOW


def test_a_site_that_is_down_failed_after_five_minutes(site: Site) -> None:
    assert site.watch(DOWN) == "failed"
    assert site.seen == pw.WINDOW and site.time <= 5 * 60


def test_a_release_that_never_arrives_failed_after_an_hour(site: Site) -> None:
    assert site.watch({OLD}) == "failed"
    assert site.seen == ALL
    # An unclear answer now and then does not end the watch early.
    assert site.watch(DOWN, {OLD}) == "failed"
    assert site.seen == ALL


def test_a_paused_canary_waits_for_a_person(site: Site) -> None:
    assert site.watch({OLD}, BOTH) == "waiting"
    assert site.watch(*[{OLD}] * (ALL - 3), {NEW}) == "waiting"


def record(sha: str) -> rr.ReleaseRecord:
    digests = ("sha256:" + "b" * 64, "1.2.3", "sha256:" + "c" * 64)
    return rr.ReleaseRecord("website", sha, *digests)


class GitHub:
    """Answers for the issues and for ``release.yaml`` at the watched commit."""

    def __init__(self) -> None:
        self.token = "test"
        self.text = record(NEW).render()
        self.open: Any = []
        self.labels = [{"name": "hold-prod"}]
        self.error = ""
        self.issues: list[dict[str, Any]] = []

    def file(self, repo: str, path: str, commit: str) -> tuple[str, str]:
        assert (path, commit) == (rr.RELEASE_PATH, HEAD)
        return self.text, "blob"

    def call(self, method: str, path: str, payload: Any = None) -> Any:
        if method == self.error:
            raise web.HttpError(500, "issues")
        if method == "GET":
            assert path.endswith("issues?state=open&labels=hold-prod&per_page=100")
            return self.open
        assert (method, path) == ("POST", "repos/VilnaCRM-Org/website/issues")
        self.issues.append(payload)
        return {"number": 9, "labels": self.labels}


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> GitHub:
    fake = GitHub()

    def client(token: str, _opener: Any) -> GitHub:
        fake.token = token
        return fake

    monkeypatch.setattr(pw, "GitHub", client)
    return fake


@pytest.fixture
def rollbacks(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """What was put back; test_prod_branch.py has the rules."""
    seen: list[Any] = []

    def rollback(self: pb.ProdBranch, name: str, day: str, only: str) -> str:
        assert self.service == "website" and len(day) == 8
        seen.append((name, only))
        return "replaced"

    monkeypatch.setattr(pb.ProdBranch, "rollback", rollback)
    return seen


def settle(verdict: str, token: str = "test") -> int:
    argv = ["settle", "--service", "website", "--commit", HEAD, "--verdict", verdict]
    return pw.main(argv, {"GH_TOKEN": token})


def test_the_watch_reports_a_verdict_about_the_deployed_release(
    site: Site, github: GitHub, tmp_path: Path, capsys: Any
) -> None:
    output = tmp_path / "output"
    argv = ["watch", "--service", "website", "--commit", HEAD]
    argv += ["--github-output", str(output)]
    env = {"GH_TOKEN": "test"}
    site.looks = [{NEW}]
    assert pw.main(argv, env, clock=site.clock) == 0
    assert output.read_text() == "verdict=healthy\n"
    assert capsys.readouterr().out == f"{NEW}: healthy\n"
    github.text = rr.placeholder("website")
    assert pw.main(argv, env, clock=site.clock) == 1
    assert "holds no release" in capsys.readouterr().err
    assert output.read_text() == "verdict=healthy\n"


def test_a_failure_opens_the_hold_and_puts_the_old_release_back(
    github: GitHub, rollbacks: list[Any], capsys: Any
) -> None:
    assert settle("failed") == 0
    assert capsys.readouterr().out == "opened #9\nreplaced\n"
    (issue,) = github.issues
    assert issue["labels"] == ["hold-prod"] and issue["title"].endswith(": failed")
    assert HEAD in issue["body"] and "The rollout failed" in issue["body"]
    assert rollbacks == [("", HEAD)]


@pytest.mark.parametrize(
    ("verdict", "text"),
    [("waiting", "still paused"), ("", "without a verdict"), ("x", "without a")],
)
def test_without_a_clear_failure_only_the_hold_opens(
    github: GitHub, rollbacks: list[Any], verdict: str, text: str
) -> None:
    assert settle(verdict) == 0
    assert text in github.issues[0]["body"] and rollbacks == []


def test_one_hold_is_enough(github: GitHub, rollbacks: list[Any]) -> None:
    github.open = [{"number": 5}]
    assert settle("failed") == 0
    assert github.issues == [] and rollbacks == [("", HEAD)]


def test_a_hold_that_cannot_be_opened_does_not_stop_the_rollback(
    github: GitHub, rollbacks: list[Any], capsys: Any
) -> None:
    for count, change in enumerate(
        ({"error": "GET"}, {"error": "POST"}, {"error": "", "labels": []}), start=1
    ):
        vars(github).update(change)
        assert settle("failed") == 1
        assert "::error::" in capsys.readouterr().err
        assert len(rollbacks) == count


def test_a_refused_rollback_keeps_the_hold(
    github: GitHub, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    def refuse(*_args: Any) -> str:
        raise pb.RefusedError("there is no other tagged release to go back to")

    monkeypatch.setattr(pb.ProdBranch, "rollback", refuse)
    assert settle("failed") == 1
    assert "no other tagged release" in capsys.readouterr().err
    assert len(github.issues) == 1


def test_a_token_is_required(github: GitHub, capsys: Any) -> None:
    assert settle("failed", token="") == 1
    assert "GH_TOKEN is not set" in capsys.readouterr().err
    assert github.issues == []
