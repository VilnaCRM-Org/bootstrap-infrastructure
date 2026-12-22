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
REPO = "VilnaCRM-Org/website"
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


def test_a_first_deployment_has_the_whole_hour_to_appear(site: Site) -> None:
    # Prod has no site at all until Argo CD has deployed the first release.
    assert site.watch(*[DOWN] * (ALL - pw.WINDOW), {NEW}) == "healthy"
    assert site.watch(DOWN) == "failed"
    assert site.seen == ALL


def test_a_site_that_the_new_version_breaks_failed_after_five_minutes(
    site: Site,
) -> None:
    assert site.watch({OLD}, BOTH, DOWN) == "failed"
    assert site.seen == 2 + pw.WINDOW


def test_a_release_that_never_arrives_failed_after_an_hour(site: Site) -> None:
    assert site.watch({OLD}) == "failed"
    assert site.seen == ALL
    # An unclear answer now and then does not end the watch early.
    assert site.watch(DOWN, {OLD}) == "failed"
    assert site.seen == ALL


def test_a_canary_that_never_finishes_is_not_healthy(site: Site) -> None:
    # Missing metrics or load pause it for ever; the new version is only partly there.
    assert site.watch({OLD}, BOTH) == "unfinished"
    assert site.time >= pw.LIMIT
    # The new version alone in most looks is not enough while the old one still answers.
    assert site.watch(*([{NEW}] * 9 + [BOTH]) * ALL) == "unfinished"
    assert site.watch(*[{OLD}] * (ALL - 3), {NEW}) == "unfinished"


def record(sha: str) -> rr.ReleaseRecord:
    digests = ("sha256:" + "b" * 64, "1.2.3", "sha256:" + "c" * 64)
    return rr.ReleaseRecord("website", sha, *digests)


class GitHub:
    """Answers for ``deploy/prod``, its tags and the issues."""

    def __init__(self) -> None:
        self.token = "test"
        self.head: str | None = HEAD
        self.text = record(NEW).render()
        self.tags: dict[str, str] = {}
        self.open: Any = []
        self.labels = [{"name": "hold-prod"}]
        self.error = ""
        self.lost = False
        # Older deployments, newest first, and what release.yaml says at a commit.
        self.line: list[str] = []
        self.texts: dict[str, str] = {}
        self.events: list[dict[str, Any]] = []
        self.issues: list[dict[str, Any]] = []
        self.comments: list[str] = []

    def branch(self, repo: str, name: str) -> str | None:
        assert (repo, name) == (REPO, "deploy/prod")
        return self.head

    def file(self, repo: str, path: str, commit: str) -> tuple[str, str]:
        assert path == rr.RELEASE_PATH
        return self.text if commit == HEAD else self.texts[commit], "blob"

    def call(self, method: str, path: str, payload: Any = None) -> Any:
        tail = path.removeprefix(f"repos/{REPO}/")
        if self.error and self.error in f"{method} {tail}":
            raise web.HttpError(500, tail)
        if method == "GET":
            return self._get(tail)
        assert method == "POST"
        if tail == "git/refs":
            self.tags[payload["ref"]] = payload["sha"]
            if self.lost:
                raise web.HttpError(0, "the answer was lost")
            return None
        if tail == "issues/5/comments":
            self.comments.append(payload["body"])
            return None
        assert tail == "issues"
        self.issues.append(payload)
        return {"number": 9, "labels": self.labels}

    def _get(self, tail: str) -> Any:
        if tail == "issues?state=all&labels=hold-prod&per_page=100&page=1":
            return self.open
        if tail.startswith("issues/"):
            assert tail.endswith("/events?per_page=100&page=1")
            return self.events
        if tail.startswith("commits?"):
            return [{"sha": sha} for sha in (HEAD, *self.line)]
        assert tail.startswith("git/matching-refs/tags/prod/?per_page=100&page=")
        return [
            {"ref": name, "object": {"sha": sha}} for name, sha in self.tags.items()
        ]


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


# Which deployment is watched

TENANT = "tenant:\n  name: website\n  deploy:\n    test: true\n    prod: {}\n"
OUTPUT = "output"


def look(site: Site, root: Path, deployed: str = "true") -> int:
    catalog = root / "platform/tenancy/tenants/website.yaml"
    catalog.parent.mkdir(parents=True, exist_ok=True)
    catalog.write_text(TENANT.format(deployed), encoding="utf-8")
    argv = ["--root", str(root), "watch", "--service", "website"]
    argv += ["--github-output", str(root / OUTPUT)]
    return pw.main(argv, {"GH_TOKEN": "test"}, clock=site.clock)


def test_the_head_of_the_branch_gets_a_verdict(
    site: Site, github: GitHub, tmp_path: Path, capsys: Any
) -> None:
    # Nothing tells the watch which run deployed it, or how that run ended.
    site.looks = [{NEW}]
    assert look(site, tmp_path) == 0
    assert (tmp_path / OUTPUT).read_text() == f"commit={HEAD}\nverdict=healthy\n"
    assert capsys.readouterr().out == f"{NEW}: healthy\n"


def test_a_watch_that_never_ended_is_started_again(
    site: Site, github: GitHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def cancelled(*_args: Any) -> str:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(pw, "watch", cancelled)
        with pytest.raises(KeyboardInterrupt):
            look(site, tmp_path)
    assert not (tmp_path / OUTPUT).exists() and github.tags == {}
    site.looks = [{NEW}]
    assert look(site, tmp_path) == 0
    assert "verdict=healthy" in (tmp_path / OUTPUT).read_text()


@pytest.mark.parametrize("state", ["healthy", "failed"])
def test_a_deployment_with_a_verdict_is_not_watched_again(
    site: Site, github: GitHub, tmp_path: Path, capsys: Any, state: str
) -> None:
    github.tags = {f"refs/tags/prod/{state}-{HEAD}": HEAD}
    assert look(site, tmp_path) == 0
    assert capsys.readouterr().out == f"nothing to watch: {HEAD} is {state}\n"
    assert site.seen == 0 and not (tmp_path / OUTPUT).exists()


@pytest.mark.parametrize("value", ["false", '"true"', "true2", ""])
def test_nothing_is_watched_before_a_cluster_follows_the_branch(
    site: Site, github: GitHub, tmp_path: Path, capsys: Any, value: str
) -> None:
    assert look(site, tmp_path, value) == 0
    assert "no cluster follows" in capsys.readouterr().out
    assert site.seen == 0 and not (tmp_path / OUTPUT).exists()
    github.head = None
    assert look(site, tmp_path) == 0
    assert "deploy/prod does not exist yet" in capsys.readouterr().out


def test_the_real_catalog_does_not_deploy_to_prod_yet() -> None:
    assert not pw.is_deployed(ROOT, "website", "prod")


def test_an_unreadable_deployment_gets_no_verdict(
    site: Site, github: GitHub, tmp_path: Path, capsys: Any
) -> None:
    github.text = rr.placeholder("website")
    assert look(site, tmp_path) == 1
    assert "holds no release" in capsys.readouterr().err
    github.error = "GET git/matching-refs"
    assert look(site, tmp_path) == 1
    assert site.seen == 0 and not (tmp_path / OUTPUT).exists()


# What follows a verdict


def settle(verdict: str, token: str = "test") -> int:
    argv = ["settle", "--service", "website", "--commit", HEAD, "--verdict", verdict]
    env = {"GITHUB_REPOSITORY": "VilnaCRM-Org/x", "GITHUB_RUN_ID": "77"}
    return pw.main(argv, {"GH_TOKEN": token, **env})


def test_a_healthy_verdict_is_recorded_for_that_commit(
    github: GitHub, rollbacks: list[Any]
) -> None:
    for lost in (False, True):
        github.tags, github.lost = {}, lost
        assert settle("healthy") == 0
        assert github.tags == {f"refs/tags/prod/healthy-{HEAD}": HEAD}
    assert github.issues == [] and rollbacks == []
    github.tags, github.error = {}, "POST git/refs"
    assert settle("healthy") == 1 and github.tags == {}


@pytest.mark.parametrize(
    ("verdict", "text"),
    [("failed", "does not serve the new version"), ("unfinished", "did not finish")],
)
def test_an_unhealthy_deployment_is_reported_and_replaced(
    github: GitHub, rollbacks: list[Any], capsys: Any, verdict: str, text: str
) -> None:
    # The run fails although every step worked, so that somebody sees it.
    assert settle(verdict) == 1
    got = capsys.readouterr()
    assert got.out == "opened #9\nreplaced\n"
    assert got.err == f"::error::the deployment {HEAD} is {verdict}\n"
    (issue,) = github.issues
    assert issue["labels"] == ["hold-prod"]
    assert issue["title"] == f"Prod deployment: {verdict}"
    run = "https://github.com/VilnaCRM-Org/x/actions/runs/77"
    image = record(NEW).image_digest
    # The owner gets a mail from GitHub.
    owner = "@Kravalg "
    for part in (owner, text, HEAD, NEW, image, run, "What to check", "is put back"):
        assert part in issue["body"]
    assert rollbacks == [("", HEAD)] and github.tags == {}


def test_a_verdict_about_an_older_deployment_does_not_matter(
    github: GitHub, rollbacks: list[Any], capsys: Any
) -> None:
    github.head = "e" * 40
    for verdict in ("healthy", "failed", "unfinished"):
        assert settle(verdict) == 0
        assert "deploy/prod moved on" in capsys.readouterr().out
    assert github.issues == [] and rollbacks == [] and github.tags == {}


def test_an_open_hold_is_updated(github: GitHub, rollbacks: list[Any]) -> None:
    github.open = [{"number": 5}, {"number": 4}]
    assert settle("unfinished") == 1
    (comment,) = github.comments
    assert HEAD in comment and NEW in comment
    assert github.issues == [] and rollbacks == [("", HEAD)]


def test_a_hold_that_cannot_be_opened_does_not_stop_the_rollback(
    github: GitHub, rollbacks: list[Any], capsys: Any
) -> None:
    for count, change in enumerate(
        (
            {"error": "GET issues"},
            {"error": "POST issues"},
            {"error": "", "labels": []},
        ),
        start=1,
    ):
        vars(github).update(change)
        assert settle("failed") == 1
        assert "::error::" in capsys.readouterr().err
        assert len(rollbacks) == count


def test_a_first_release_that_failed_waits_for_a_person(
    github: GitHub, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    def refuse(*_args: Any) -> str:
        raise pb.NothingOlderError("there is no other tagged release to go back to")

    monkeypatch.setattr(pb.ProdBranch, "rollback", refuse)
    # Without the hold the next release would follow by itself, so nothing is recorded.
    github.error = "POST issues"
    assert settle("failed") == 1
    assert "no other tagged release" in capsys.readouterr().err and github.tags == {}
    github.error = ""
    assert settle("failed") == 1
    assert "there is no other tagged release" in capsys.readouterr().out
    assert github.tags == {f"refs/tags/prod/failed-{HEAD}": HEAD}
    assert len(github.issues) == 1


def test_an_unreadable_release_still_goes_back(
    github: GitHub, rollbacks: list[Any], capsys: Any
) -> None:
    github.text = rr.placeholder("website")
    assert settle("failed") == 1
    assert "holds no release" in capsys.readouterr().err
    assert github.issues == [] and rollbacks == [("", HEAD)]


def test_a_rollback_is_watched_but_never_rolled_back(
    site: Site, github: GitHub, tmp_path: Path, rollbacks: list[Any], capsys: Any
) -> None:
    github.line = ["c" * 40, "b" * 40]
    github.texts = {"c" * 40: record(OLD).render(), "b" * 40: github.text}
    site.looks = [{OLD}]
    assert look(site, tmp_path) == 0
    assert "verdict=failed" in (tmp_path / OUTPUT).read_text()
    capsys.readouterr()
    # Without the hold nothing is recorded, so the next run watches it once more.
    github.error = "POST issues"
    assert settle("failed") == 1 and github.tags == {}
    github.error = ""
    assert settle("failed") == 1
    assert "a rollback is never rolled back" in capsys.readouterr().out
    assert "prod needs a person now" in github.issues[0]["body"]
    assert rollbacks == [] and github.tags == {f"refs/tags/prod/failed-{HEAD}": HEAD}
    # A rollback that is served in time is an ordinary healthy deployment.
    github.tags = {}
    assert settle("healthy") == 0
    assert github.tags == {f"refs/tags/prod/healthy-{HEAD}": HEAD}


def test_a_hold_that_the_owner_lifted_is_followed_by_a_new_one(
    github: GitHub, rollbacks: list[Any]
) -> None:
    github.open = [{"number": 5}]
    github.events = [{"event": "closed", "actor": {"id": 1}}]
    assert settle("failed") == 1
    assert len(github.comments) == 1 and github.issues == []
    github.events = [{"event": "closed", "actor": {"id": 9444106}}]
    assert settle("failed") == 1
    assert len(github.comments) == 1 and len(github.issues) == 1


def test_a_failed_rollback_is_tried_again_by_the_next_run(
    github: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: Any) -> str:
        raise web.HttpError(502, "git/refs")

    monkeypatch.setattr(pb.ProdBranch, "rollback", fail)
    assert settle("failed") == 1
    assert len(github.issues) == 1 and github.tags == {}


def test_a_token_and_a_known_verdict_are_required(github: GitHub, capsys: Any) -> None:
    assert settle("failed", token="") == 1
    assert "GH_TOKEN is not set" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        settle("")
    assert github.issues == []
