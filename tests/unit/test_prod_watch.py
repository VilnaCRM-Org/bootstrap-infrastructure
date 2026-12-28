"""Watching prod after a promotion, and what follows a failure (S8.8, issue 464)."""

from __future__ import annotations

import calendar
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
# The wall clock of the tests: Unix seconds of 19:00 UTC, plus the time that passed.
T0 = calendar.timegm((2026, 12, 24, 19, 0, 0))


class Site:
    """Prod as one set of answers per look; the last one stays."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.time = 0.0
        self.looks: list[set[str]] = [{OLD}]
        self.seen = 0
        self.sleeps: list[float] = []
        self.found = pw.Watched("")
        monkeypatch.setattr(pw, "answers", self._answers)
        self.clock = pw.Clock(lambda: self.time, self._sleep, lambda: T0 + self.time)

    def _sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.time += seconds

    def _answers(self, _opener: Any, hosts: Any) -> set[str]:
        assert hosts == probe.SITES["website"]["prod"]
        look = self.looks[min(self.seen, len(self.looks) - 1)]
        self.seen += 1
        if not look:
            raise probe.StateError("vilnacrm.com: HTTPError")
        return look

    def watch(self, *looks: set[str]) -> str:
        self.looks, self.seen, self.time, self.sleeps = list(looks), 0, 0.0, []
        hosts = probe.SITES["website"]["prod"]
        self.found = pw.watch(lambda: pw.answers(None, hosts), NEW, self.clock)  # type: ignore[arg-type]
        return self.found.verdict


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


def test_the_pause_depends_on_what_the_look_found(site: Site) -> None:
    other = "3" * 40
    # Old only, both, new only, an unclear look, two others without the new commit.
    site.watch({OLD}, BOTH, {NEW}, DOWN, {OLD, other}, BOTH)
    short, long = pw.PAUSE, pw.CANARY_PAUSE
    assert site.sleeps[:6] == [short, long, short, short, short, long]
    # The new commit with a third one is a canary too.
    site.watch({OLD, other, NEW})
    assert site.sleeps[0] == long


def test_the_own_requests_stay_far_below_what_the_analysis_judges() -> None:
    hosts = probe.SITES["website"]["prod"]
    answers_per_look = probe.SAMPLES_PER_HOST * len(hosts)
    assert answers_per_look / pw.CANARY_PAUSE <= 0.12
    # At 50 % each version gets half of them; the analysis wants 0.5/s for each.
    assert answers_per_look / pw.CANARY_PAUSE / 2 <= 0.06 < 0.5


def test_a_canary_of_thirty_minutes_costs_few_requests(site: Site) -> None:
    hosts = probe.SITES["website"]["prod"]
    per_look = probe.SAMPLES_PER_HOST * len(hosts)
    looks = 1800 // pw.CANARY_PAUSE
    assert site.watch(*[BOTH] * looks, {NEW}) == "healthy"
    assert site.sleeps[:looks] == [pw.CANARY_PAUSE] * looks
    assert looks * per_look / 1800 <= 0.12


@pytest.mark.parametrize("start", range(0, 240, 40))
@pytest.mark.parametrize(("after", "verdict"), [(NEW, "healthy"), (OLD, "failed")])
def test_a_late_end_of_a_canary_gets_the_verdict_of_the_short_pause(
    site: Site, monkeypatch: pytest.MonkeyPatch, start: int, after: str, verdict: str
) -> None:
    def answers(_opener: Any, _hosts: Any) -> set[str]:
        # A real look takes seconds; ten of them need more than the pauses between.
        site.time += 10
        if site.time <= start:
            return {OLD}
        return BOTH if site.time < end else {after}

    monkeypatch.setattr(pw, "answers", answers)
    # With 30 seconds between all looks, 3200 is the last end that gets a verdict.
    for end in range(300, 3201, 10):
        assert site.watch() == verdict, end


def test_a_visible_canary_gets_the_same_window_but_a_slower_end(site: Site) -> None:
    # Healthy: the same 10 full looks of the new commit alone, as before.
    assert site.watch(BOTH, BOTH, {NEW}) == "healthy"
    assert site.seen == 2 + pw.WINDOW
    assert site.sleeps == [pw.CANARY_PAUSE] * 2 + [pw.PAUSE] * (pw.WINDOW - 1)
    # Failed: the abort is seen once ten looks lack the new commit.
    assert site.watch(BOTH, {OLD}) == "failed"
    assert site.seen == 1 + pw.WINDOW
    assert site.time == pw.CANARY_PAUSE + (pw.WINDOW - 1) * pw.PAUSE
    # Unfinished: both versions for the whole hour, and short pauses near its end.
    assert site.watch(BOTH) == "unfinished"
    assert set(site.sleeps[:16]) == {pw.CANARY_PAUSE}
    assert set(site.sleeps[16:]) == {pw.PAUSE} and site.time == pw.LIMIT


def test_an_unclear_look_in_the_middle_of_a_canary_is_looked_at_soon(
    site: Site,
) -> None:
    site.watch(BOTH, BOTH, DOWN, BOTH)
    assert site.sleeps[:4] == [pw.CANARY_PAUSE] * 2 + [pw.PAUSE, pw.CANARY_PAUSE]


def test_the_pause_never_goes_past_the_end_of_the_hour(site: Site) -> None:
    assert site.watch(*[{OLD}] * (ALL - 3), BOTH) == "unfinished"
    assert site.seen == ALL and site.time == pw.LIMIT
    assert pw._pause(BOTH, NEW, pw.SLOW_UNTIL) == pw.CANARY_PAUSE
    assert pw._pause(BOTH, NEW, pw.SLOW_UNTIL - 1) == pw.PAUSE
    # The wait is cut, and a look that took longer than the rest waits for nothing.
    assert pw._pause(BOTH, NEW, 10) == 10
    assert pw._pause(BOTH, NEW, -5) == 0


def test_the_times_of_the_new_commit_are_noted(site: Site, capsys: Any) -> None:
    assert site.watch({OLD}, BOTH, BOTH, {OLD}, BOTH, {OLD}) == "failed"
    # Looks end at 0, 30, 210, 390, 420 and 600 s: the reappearance resets the end.
    assert site.found.times == pw.Times(T0 + 30, T0 + 420, T0 + 600)
    lines = capsys.readouterr().out.splitlines()
    assert lines == [
        f"answering now: other {OLD[:7]}",
        f"answering now: new {NEW[:7]}, other {OLD[:7]}",
        f"answering now: other {OLD[:7]}",
        f"answering now: new {NEW[:7]}, other {OLD[:7]}",
        f"answering now: other {OLD[:7]}",
    ]


def test_an_unclear_look_is_not_a_proof_that_the_new_version_is_gone(
    site: Site, capsys: Any
) -> None:
    assert site.watch(BOTH, DOWN) == "failed"
    assert site.found.times == pw.Times(T0, T0, None)
    assert "answering now: nothing" in capsys.readouterr().out
    # Nothing answered with the new commit at all: no times.
    assert site.watch({OLD}) == "failed"
    assert site.found.times == pw.Times()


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
    first, last = T0, T0 + pw.WINDOW * pw.PAUSE - pw.PAUSE
    assert (tmp_path / OUTPUT).read_text() == (
        f"commit={HEAD}\nverdict=healthy\nfirst={first}\nlast={last}\ngone=\n"
    )
    out = capsys.readouterr().out
    assert out == f"answering now: new {NEW[:7]}\n{NEW}: healthy\n"


def test_a_service_without_a_page_is_watched_by_its_report(
    site: Site, github: GitHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    item = rr.ReleaseRecord(
        "user-service", NEW, "sha256:" + "b" * 64, "1.2.3", "sha256:" + "c" * 64
    )
    monkeypatch.setattr(github, "text", item.render())
    monkeypatch.setitem(globals(), "REPO", "VilnaCRM-Org/user-service")
    asked: list[Any] = []

    def running(_opener: Any, *args: Any) -> set[str]:
        asked.append(args)
        return {NEW}

    monkeypatch.setattr(pw, "running", running)
    routes: list[Any] = []
    monkeypatch.setattr(pw, "check_route", lambda *args: routes.append(args))
    catalog = tmp_path / "platform/tenancy/tenants/user-service.yaml"
    catalog.parent.mkdir(parents=True)
    text = TENANT.format("true").replace("website", "user-service")
    catalog.write_text(text, encoding="utf-8")
    argv = ["--root", str(tmp_path), "watch", "--service", "user-service"]
    argv += ["--github-output", str(tmp_path / OUTPUT)]
    assert pw.main(argv, {"GH_TOKEN": "test"}, clock=site.clock) == 0
    assert "verdict=healthy" in (tmp_path / OUTPUT).read_text()
    # The records of the branch name the commits, and the clock is the one of the wall.
    assert asked == [("user-service", "prod", [item], site.clock.wall)] * pw.WINDOW
    assert routes == [(tmp_path, "user-service", "prod")] * pw.WINDOW
    assert site.seen == 0


def test_a_report_that_does_not_answer_is_no_failed_service() -> None:
    def verdict(*looks: set[str] | None) -> str:
        left = list(looks)

        def ask() -> set[str]:
            seen = left.pop(0) if len(left) > 1 else left[0]
            if seen is None:
                raise pw.StateError("no report")
            return seen

        now = [0.0]
        clock = pw.Clock(
            lambda: now[0], lambda s: now.__setitem__(0, now[0] + s), lambda: now[0]
        )
        return pw.watch(ask, NEW, clock, True).verdict

    # A page that is down for five minutes after the new version came is a failure.
    assert verdict({OLD}, {NEW}, *[None] * 30, {NEW}) == "healthy"
    assert verdict({OLD}, {NEW}, {OLD}) == "failed"
    assert verdict({OLD}, {NEW}, None) == "failed"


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


def test_the_real_catalog_deploys_to_prod() -> None:
    assert pw.is_deployed(ROOT, "website", "prod")


def test_a_repository_is_found_under_the_name_of_its_tenant(tmp_path: Path) -> None:
    tenants = tmp_path / "platform/tenancy/tenants"
    tenants.mkdir(parents=True)
    text = "tenant:\n  name: api-gateway\n  deploy:\n    test: true\n    prod: false\n"
    (tenants / "api-gateway.yaml").write_text(text, encoding="utf-8")
    assert pw.is_deployed(tmp_path, "api-gateway-service", "test")
    assert not pw.is_deployed(tmp_path, "api-gateway-service", "prod")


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


def settle(verdict: str, token: str = "test", *times: str) -> int:
    argv = ["settle", "--service", "website", "--commit", HEAD, "--verdict", verdict]
    argv += list(times)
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


TIMES = (
    "--first",
    str(calendar.timegm((2026, 12, 24, 19, 31, 5))),
    "--last",
    str(calendar.timegm((2026, 12, 24, 19, 50, 59))),
    "--gone",
    str(calendar.timegm((2026, 12, 24, 19, 53, 0))),
)
SAID = "The new version answered from 19:31 to 19:50 UTC and was gone at 19:53."


def test_a_failed_deployment_says_when_and_where_to_look(
    github: GitHub, rollbacks: list[Any]
) -> None:
    assert settle("failed", "test", *TIMES) == 1
    (issue,) = github.issues
    body = issue["body"]
    assert SAID in body and body.index(SAID) < body.index("What to check")
    for part in (
        "when you can read the prod cluster",
        "Namespace `website`, kind AnalysisRun",
        "`Failed` or `Error`",
        "`website-<pod hash>-<revision>-<step number>`",
        "synthetic load",
        "`status.metricResults`",
        "`failureCondition`",
        "`restarts` are\n  measured every minute, from minute 5 to 10",
        "`visitor-latency` are measured once, at\n  minute 10",
        "canary pod was ready",
        "`creationTimestamp`",
        "`status.message` of the run names the metric",
        "five newest unsuccessful runs",
    ):
        assert part in body, part
    assert "{service}" not in body and "<service>" not in body


@pytest.mark.parametrize(
    ("service", "namespace", "rollout"),
    [
        ("user-service", "user-service", "user-service-web"),
        ("api-gateway-service", "api-gateway", "iam-gateway"),
    ],
)
def test_the_hint_names_the_objects_of_the_tenant(
    service: str, namespace: str, rollout: str
) -> None:
    _line, hint = pw._notes(pw.FAILED, service, pw.Times())
    assert f"namespace\n`{namespace}`:" in hint
    assert f"The Application `{namespace}-prod` in `argocd`" in hint
    assert f"the Rollout `{rollout}` whose" in hint
    assert ("api-gateway-service" in hint) is False and "{" not in hint


def test_the_hint_is_there_without_times_and_the_line_needs_both_ends(
    github: GitHub, rollbacks: list[Any]
) -> None:
    assert settle("failed") == 1
    assert settle("failed", "test", *TIMES[:4]) == 1
    assert settle("failed", "test", *TIMES[:2]) == 1
    assert settle("failed", "test", "--first", "", "--last", "", "--gone", "") == 1
    assert settle("failed", "test", *TIMES[2:]) == 1
    bodies = [item["body"] for item in github.issues]
    assert len(bodies) == 5
    assert all("when you can read the prod cluster" in body for body in bodies)
    assert all("The new version answered" not in b for b in (bodies[0], *bodies[2:]))
    assert "answered from 19:31 to 19:50 UTC.\n" in bodies[1]
    assert "was gone" not in bodies[1]


def test_other_verdicts_keep_their_text(github: GitHub, rollbacks: list[Any]) -> None:
    assert settle("unfinished", "test", *TIMES) == 1
    (issue,) = github.issues
    for part in (
        "The new version answered",
        "Namespace `website`",
        "when you can read",
    ):
        assert part not in issue["body"]
    assert issue["body"].count("What to check") == 1
    assert settle("healthy", "test", *TIMES) == 0


@pytest.mark.parametrize(
    "value",
    [
        "-1",
        "+5",
        " 5",
        "5 ",
        "5.0",
        "1e3",
        "0x10",
        "\u0663",
        "12345678901",
        "abc",
        "5\n",
    ],
)
def test_only_plain_non_negative_integers_are_times(
    github: GitHub, capsys: Any, value: str
) -> None:
    for name in ("--first", "--last", "--gone"):
        with pytest.raises(SystemExit):
            settle("failed", "test", name, value)
        assert "not a non-negative integer" in capsys.readouterr().err
    assert github.issues == []


@pytest.mark.parametrize("value", ["", "0", "1766606400", "9999999999"])
def test_a_time_may_be_missing_or_a_plain_integer(
    github: GitHub, rollbacks: list[Any], value: str
) -> None:
    assert settle("failed", "test", "--first", value, "--last", value) == 1
    assert len(github.issues) == 1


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
