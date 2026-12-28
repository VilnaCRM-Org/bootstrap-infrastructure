"""Selection of the release for prod (S8.5, issue 461)."""

from __future__ import annotations

import itertools
import json
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _dark_gate as dg  # noqa: E402
import _release_origin as ro  # noqa: E402
import _release_signatures as sig  # noqa: E402
import _site_probe as probe  # noqa: E402
import _soak as st  # noqa: E402
import _verification as vf  # noqa: E402
import promote as pm  # noqa: E402
import release_record as rr  # noqa: E402
from _release_http import HttpError, NotTextError  # noqa: E402

SERVICE = "website"
REPO = "VilnaCRM-Org/website"
C1, C2, C3, C4 = ("1" * 40, "2" * 40, "3" * 40, "4" * 40)
ORDER = [C1, C2, C3, C4]
OWN = "e" * 40
OLDER = "d" * 40
NOW = 1_000_000
CHART = """
dependencies:
  - {name: other, version: 9.9.9}
  - {name: vilna-service, version: 0.6.0}
"""
VALUES = """
vilna-service:
  analysis: {enabled: false, minRequestRate: 0.5}
  canary: {trafficRouting: {enabled: true}, steps: [{setWeight: 60}]}
"""
ON = "vilna-service: {analysis: {enabled: true}}"
FILES = {
    "Chart.yaml": CHART,
    "values.yaml": VALUES,
    "values-test.yaml": ON,
    "values-prod.yaml": ON,
}


def record(sha: str, image: str = "b") -> rr.ReleaseRecord:
    digest = "sha256:" + "c" * 64
    return rr.ReleaseRecord(SERVICE, sha, "sha256:" + image * 64, "1.2.3", digest)


class FakeGitHub:
    """The website repository and the runs of this one.

    Everything is read by commit; only ``branch`` accepts a name.
    """

    def __init__(self) -> None:
        # The contents of release.yaml on each branch, newest first.
        self.history: dict[str, list[str | None]] = {
            "main": [record(C3).render(), record(C2).render(), record(C1).render()]
        }
        self.source = [*ORDER]
        self.chart: dict[str, str] = dict(FILES)
        # The availability record at the release and on main.
        self.signed: dict[str, str] = {}
        self.issues: list[dict[str, int]] = []
        self.events: list[dict[str, Any]] = []
        self.merged = "1970-01-12T13:46:40Z"  # NOW
        self.artifacts: list[dict[str, Any]] = []
        self.runs: dict[int, dict[str, Any]] = {}
        self.own = [OLDER, OWN]
        # Commits of deploy/prod with the verdict "healthy". The protected tag is there
        # without the branch too, so only a test that empties this is a first promotion.
        self.healthy = [self.commit("deploy/prod", 0)]

    @staticmethod
    def commit(branch: str, index: int) -> str:
        return ("a" if branch == "main" else "b") + f"{index:039x}"

    def branch(self, repo: str, name: str) -> str | None:
        if repo == pm.REPOSITORY:
            assert name == "main"
            return OWN
        return self.commit(name, 0) if name in self.history else None

    def file(self, repo: str, path: str, commit: str) -> tuple[str, str] | None:
        assert repo == REPO
        if path == dg.RECORD_PATH:
            place = "main" if commit == self.commit("main", 0) else "release"
            return (self.signed[place], "blob") if place in self.signed else None
        if path == rr.RELEASE_PATH:
            branch = "main" if commit[0] == "a" else "deploy/prod"
            text = self.history[branch][int(commit[1:], 16)]
        else:
            assert commit in ORDER
            text = self.chart.get(path.removeprefix("deploy/chart/"))
        return None if text is None else (text, "blob")

    def call(self, method: str, path: str, payload: Any = None) -> Any:
        assert method == "GET" and payload is None
        if path.startswith(f"repos/{pm.REPOSITORY}/"):
            return self._own(path.removeprefix(f"repos/{pm.REPOSITORY}/"))
        tail = path.removeprefix(f"repos/{REPO}/")
        if tail == "issues?state=all&labels=hold-prod&per_page=100&page=1":
            return self.issues
        if tail.startswith("issues/"):
            assert tail.endswith("/events?per_page=100&page=1")
            return self.events
        if tail == f"commits/{self.commit('main', 0)}":
            return {"commit": {"committer": {"date": self.merged}}}
        if tail.startswith("compare/"):
            line = [*self.source, self.commit("main", 0)]
            return self._compare(line, tail)
        if tail.startswith("git/matching-refs/tags/prod/?"):
            name = "refs/tags/prod/healthy-"
            return [
                {"ref": f"{name}{sha}", "object": {"sha": sha}} for sha in self.healthy
            ]
        head = tail.removeprefix("commits?sha=").partition("&")[0]
        assert tail == f"commits?sha={head}&path={rr.RELEASE_PATH}&per_page=30"
        branch = "main" if head == self.commit("main", 0) else "deploy/prod"
        count = range(len(self.history[branch]))
        return [{"sha": self.commit(branch, n)} for n in count]

    @staticmethod
    def _compare(line: list[str], tail: str) -> dict[str, str]:
        base, head = tail.removeprefix("compare/").split("...")
        if base not in line or head not in line:
            return {"status": "diverged"}
        order = line.index(head) - line.index(base)
        return {"status": "ahead" if order > 0 else "identical or behind"}

    def _own(self, tail: str) -> Any:
        if tail.startswith("actions/artifacts?"):
            query = f"?name=promotion-state-{SERVICE}&per_page=100&page="
            page = int(tail.removeprefix(f"actions/artifacts{query}"))
            return {"artifacts": self.artifacts[(page - 1) * 100 : page * 100]}
        if tail.startswith("compare/"):
            return self._compare(self.own, tail)
        return self.runs[int(tail.removeprefix("actions/runs/"))]

    def add_run(self, number: int, **overrides: Any) -> None:
        source = {"id": number, "head_branch": "main"}
        source |= {"head_repository_id": 1, "repository_id": 1}
        item = {"expired": False, "created_at": f"2026-12-22T00:00:{number:02d}Z"}
        run = {"path": pm.WORKFLOW, "event": "schedule", "head_sha": OWN}
        for target in (source, item, run):
            target |= {k: v for k, v in overrides.items() if k in target}
        self.runs[number] = run
        self.artifacts.append({**item, "workflow_run": source})


class FakeVerifier:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.error: Exception | None = None

    def verify(self, *args: str) -> None:
        self.calls.append(args)
        if self.error:
            raise self.error


@pytest.fixture(autouse=True)
def origins(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []

    def check(self: ro.Origin, head: str) -> int:
        assert self.repo == REPO
        seen.append(head)
        return 1

    monkeypatch.setattr(ro.Origin, "check", check)
    return seen


TENANT = "tenant:\n  name: website\n  deploy:\n    test: {}\n    prod: false\n"


class World:
    """Runs of the command, one every 15 minutes, with a faked site and GitHub."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any):
        self.github: Any = FakeGitHub()
        self.verifier = FakeVerifier()
        self.serves: str | None = C3
        self.now = NOW
        self.root = root
        self.token = "test"
        self.gates: dict[str, str] = {}
        self.deploy("false")
        # What ``locate`` found; None follows from the file.
        self.state_run: str | None = None
        self.capsys = capsys
        self.text = ""
        self.pauses = 0
        self.during: Any = None
        monkeypatch.setattr(pm, "Verifier", lambda *_args: self.verifier)
        monkeypatch.setattr(pm, "GitHub", self._client)
        monkeypatch.setattr(pm, "observe", self._observe)

    def deploy(self, test: str) -> None:
        """Write the tenant catalog."""
        catalog = self.root / f"platform/tenancy/tenants/{SERVICE}.yaml"
        catalog.parent.mkdir(parents=True, exist_ok=True)
        catalog.write_text(
            TENANT.format(test).replace("website", SERVICE), encoding="utf-8"
        )

    def _client(self, token: str, _opener: Any) -> Any:
        self.github.token = token
        return self.github

    def _observe(self, _opener: Any, hosts: Any) -> str:
        assert hosts == probe.SITES["website"]["test"]
        if self.serves is None:
            raise probe.StateError("no answer")
        return self.serves

    def _sleep(self, seconds: float) -> None:
        """Let the time pass; ``during`` may change the world in every pause."""
        self.now += int(seconds)
        self.pauses += 1
        if self.during:
            self.during(self.pauses)

    def run(self, command: str = "select") -> int:
        (self.root / "output").unlink(missing_ok=True)
        (self.root / "plan.json").unlink(missing_ok=True)
        argv = ["--root", str(self.root), command, "--service", SERVICE]
        argv += ["--github-output", str(self.root / "output")]
        if command == "select":
            state = str(self.root / "state.json")
            before = self.state_run
            if before is None:
                before = "7" if Path(state).exists() else ""
            argv += ["--state-run", before, "--state-in", state, "--state-out", state]
            argv += ["--plan", str(self.root / "plan.json")]
        env = {"GH_TOKEN": self.token, **self.gates}
        env |= {"GITHUB_RUN_ID": "77", "GITHUB_RUN_ATTEMPT": "1"}
        world = pm.World(env, None, str, lambda: self.now + 0.5, self._sleep)  # type: ignore[arg-type]
        code = pm.main(argv, world)
        captured = self.capsys.readouterr()
        self.text = captured.out + captured.err
        return code

    def serve(self, commit: str | None, runs: int = 1) -> str | None:
        """Let the site serve ``commit`` for some runs; return what may go to prod."""
        self.serves = commit
        for _ in range(runs):
            self.now += 900
            assert self.run() == 0
        return self.chosen()

    def chosen(self) -> str | None:
        promote = (self.root / "output").read_text(encoding="utf-8")
        plan = self.root / "plan.json"
        assert promote == f"promote={json.dumps(plan.exists())}\n"
        if not plan.exists():
            assert "nothing to promote: " in self.text
            return None
        return json.loads(plan.read_text(encoding="utf-8"))["plan"]["record"][
            "source_sha"
        ]

    def release(self, *commits: str) -> None:
        """Let ``main`` name one release after another."""
        self.github.history["main"][:0] = [
            record(item).render() for item in reversed(commits)
        ]


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> World:
    return World(tmp_path, monkeypatch, capsys)


# Which release


def test_the_release_of_main_is_chosen_after_the_whole_soak(
    world: World, origins: list[str]
) -> None:
    assert world.serve(C2) is None
    assert "test does not serve it now" in world.text
    assert world.serve(C3, runs=8) is None
    assert "healthy for 105 of 120 minutes" in world.text
    assert origins == [] and world.verifier.calls == []
    assert world.serve(C3) == C3
    plan = json.loads((world.root / "plan.json").read_text(encoding="utf-8"))
    want = {"record": asdict(record(C3)), "prod": None}
    assert plan == {"run": "77.1", "made": world.now, "plan": want}
    assert origins == [C3]
    assert world.verifier.calls == [
        (
            "website",
            C3,
            "ghcr.io/vilnacrm-org/website",
            "sha256:" + "b" * 64,
            "ghcr.io/vilnacrm-org/charts/website@sha256:" + "c" * 64,
        )
    ]


def test_a_withdrawn_release_is_never_chosen(world: World) -> None:
    world.serve(C2)
    assert world.serve(C3, runs=9) == C3
    # main returns to the older record; the site still serves the withdrawn one.
    world.release(C2)
    assert world.serve(C3) is None
    assert "test does not serve it now" in world.text
    assert world.serve(C2) is None
    assert "healthy for 0 of 120 minutes" in world.text
    # The older release needs a whole soak of its own.
    assert world.serve(C2, runs=8) == C2


def test_a_newer_release_replaces_one_that_has_soaked(world: World) -> None:
    world.serve(C2)
    world.serve(C3, runs=9)
    world.release(C4)
    assert world.serve(C3) is None
    assert world.serve(C4, runs=9) == C4


def test_a_release_merged_during_the_soak_starts_it_again(
    deployed_to_test: World,
) -> None:
    world = deployed_to_test

    def during(pause: int) -> None:
        # C3 soaks for an hour. Then the App merges C4, and its canary ends later.
        if pause == 5:
            world.release(C4)
            merged = datetime.fromtimestamp(world.now, tz=timezone.utc)
            world.github.merged = merged.isoformat()
        world.serves = C3 if pause < 6 else C4 if pause > 6 else None

    world.during, world.serves = during, C2
    assert world.run() == 0
    # One run has no time for a second whole soak, so prod gets neither of the two.
    assert world.pauses == pm.WAIT // pm.PAUSE
    assert "healthy for 105 of 120 minutes" in world.text
    assert world.chosen() is None
    assert world.serve(C4) == C4


@pytest.mark.parametrize("bad", [None, C4, C2])
def test_an_unhealthy_answer_after_the_soak_asks_for_a_new_one(
    world: World, bad: str | None
) -> None:
    world.serve(C2)
    assert world.serve(C3, runs=9) == C3
    assert world.serve(bad) is None
    assert "test does not serve it now" in world.text
    assert world.serve(C3, runs=8) is None
    assert "healthy for 105 of 120 minutes" in world.text
    assert world.serve(C3) == C3


def test_a_canary_that_is_paused_in_test_does_not_soak(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.serve(C2)
    # One of 20 fresh answers still comes from the old version, in every run.
    answers = itertools.cycle([C3] * 19 + [C2])
    with monkeypatch.context() as patch:
        patch.setattr(probe, "_sample", lambda _opener, _host: next(answers))
        patch.setattr(pm, "observe", probe.observe)
        assert world.serve(C3, runs=20) is None
        assert "several commits answer" in world.text
    # The soak starts only when the canary has finished.
    assert world.serve(C3, runs=8) is None
    assert world.serve(C3) == C3


def test_a_gap_after_the_soak_asks_for_a_new_one(world: World) -> None:
    world.serve(C2)
    world.serve(C3, runs=9)
    world.now += st.MAX_GAP
    assert world.serve(C3) is None
    assert "healthy for 0 of 120 minutes" in world.text


def test_the_first_release_in_test_has_no_canary(world: World) -> None:
    assert world.serve(C3, runs=20) is None
    assert "its canary compared nothing" in world.text


@pytest.mark.parametrize("text", [rr.placeholder("website"), None])
def test_main_without_a_release_has_no_candidate(
    world: World, text: str | None
) -> None:
    world.serve(C2)
    world.serve(C3, runs=9)
    world.github.history["main"].insert(0, text)
    assert world.serve(C3) is None
    assert "main names no release" in world.text


def test_an_edited_release_file_stops_the_run_only_while_main_has_it(
    world: World,
) -> None:
    world.github.history["main"].insert(0, record(C3).render() + "extra: 1\n")
    assert world.run() == 1
    assert "not in a canonical form" in world.text
    world.release(C3)
    world.serve(C2)
    assert world.serve(C3, runs=9) == C3


def test_two_artifacts_of_one_commit_are_unclear(world: World) -> None:
    world.github.history["main"].insert(0, record(C3, image="d").render())
    world.serve(C2)
    assert world.serve(C3, runs=9) is None
    assert "main names several artifacts for it" in world.text


# A service without a public page

DARK = """
rollout:
  enabled: true
  canary:
    steps:
      - setWeight: 50
      - analysis: canary-smoke
      - analysis: canary-health
      - setWeight: 100
analysis:
  enabled: true
  smoke: {provider: prometheus}
  prometheus: {address: "http://metrics:8428"}
gate: {enabled: true, lanes: {smoke: {enabled: true}}}
"""
SIGNED = "signed: true\nsigned_by: Kravalg\nsigned_at: 1970-01-02\n"


@pytest.fixture
def dark(world: World, monkeypatch: pytest.MonkeyPatch) -> World:
    """user-service, which the report shows and no page."""
    monkeypatch.setitem(globals(), "SERVICE", "user-service")
    monkeypatch.setitem(globals(), "REPO", "VilnaCRM-Org/user-service")
    world.deploy("false")
    github = world.github
    lines = github.history["main"]
    lines[:] = [record(item).render() for item in (C3, C2, C1)]
    github.chart = {**dict.fromkeys(FILES, "{}"), "values.yaml": DARK}
    github.signed = {"main": SIGNED, "release": SIGNED}

    def running(_opener: Any, service: str, env: str, records: Any, now: Any) -> Any:
        assert (service, env, now()) == ("user-service", "test", world.now + 0.5)
        assert {item.source_sha for item in records} <= {*ORDER, C4}
        if world.serves is None:
            raise probe.StateError("no report")
        return set(world.serves.split())

    def check_route(root: Path, service: str, env: str) -> None:
        assert (root, service, env) == (world.root, "user-service", "test")

    monkeypatch.setattr(pm, "running", running)
    monkeypatch.setattr(pm, "check_route", check_route)
    monkeypatch.setattr(pm, "observe", None)
    return world


def test_a_service_without_a_page_soaks_by_its_report(dark: World) -> None:
    assert dark.serve(C2) is None
    assert dark.serve(None) is None
    assert "test is not healthy: no report" in dark.text
    # A canary is two versions at once and does not count.
    assert dark.serve(f"{C2} {C3}") is None
    assert "several commits answer" in dark.text
    assert dark.serve(C3, runs=8) is None
    assert "healthy for 105 of 120 minutes" in dark.text
    assert dark.serve(C3) == C3
    (call,) = dark.verifier.calls
    assert call[:3] == ("user-service", C3, "ghcr.io/vilnacrm-org/user-service")


@pytest.mark.parametrize("place", ["main", "release"])
@pytest.mark.parametrize(
    ("text", "reason"),
    [(None, "is missing at"), ("signed: false", "is not signed at")],
)
def test_without_a_signed_availability_record_nothing_is_promoted(
    dark: World, place: str, text: str | None, reason: str
) -> None:
    del dark.github.signed[place]
    if text is not None:
        dark.github.signed[place] = text
    assert soaked(dark) is None
    commit = C3 if place == "release" else dark.github.commit("main", 0)
    want = f"the availability record {dg.RECORD_PATH} {reason} {commit}"
    assert want in dark.text and dark.verifier.calls == []
    # The time in test still counts once the record is signed.
    dark.github.signed[place] = SIGNED
    assert dark.serve(C3) == C3


def test_the_chart_of_a_service_without_a_page_must_run_its_checks(
    dark: World,
) -> None:
    dark.github.chart["values-prod.yaml"] = "analysis: {enabled: false}"
    assert soaked(dark) is None
    assert "the canary analysis is off in prod" in dark.text


def test_one_bad_look_is_no_alarm_when_the_release_was_in_prod(dark: World) -> None:
    dark.github.merged = "1970-01-01T00:00:00Z"
    assert dark.serve(C3) is None
    dark.deploy("true")
    # Merged long ago, and the last good look was hours ago.
    dark.now += 8 * 60 * 60
    dark.serves = None
    assert dark.run() == 1
    assert f"test does not serve {C3}" in dark.text
    dark.github.history["deploy/prod"] = [record(C2).render()]
    assert dark.run() == 1
    dark.github.history["deploy/prod"] = [record(item).render() for item in (C3, C2)]
    assert dark.run() == 0
    assert dark.chosen() is None and dark.pauses == 0
    assert "which was deployed to prod" in dark.text
    # A test that never comes back is an alarm all the same.
    dark.now += pm.QUIET
    assert dark.run() == 1


def test_a_site_that_is_down_fails_the_run_whatever_prod_had(world: World) -> None:
    world.deploy("true")
    world.github.merged = "1970-01-01T00:00:00Z"
    world.github.history["deploy/prod"] = [record(C3).render()]
    world.serves = None
    assert world.run() == 1
    assert f"test does not serve {C3}" in world.text


def test_every_service_has_the_gate_of_its_own_chart(
    dark: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert set(dg.GAPS) == set(pm.REPORTED)
    assert dg.GAPS == {
        "user-service": dg.dark_gap,
        "api-gateway-service": dg.library_gap,
    }
    # The same chart, read by the gate of the gateway, does not pass.
    monkeypatch.setitem(dg.GAPS, "user-service", dg.library_gap)
    assert soaked(dark) is None
    assert "the chart does not pin vilna-service" in dark.text


def test_a_site_needs_no_availability_record(world: World) -> None:
    assert world.github.signed == {}
    assert soaked(world) == C3


# The other gates


def soaked(world: World) -> str | None:
    world.serve(C2)
    return world.serve(C3, runs=9)


def test_an_open_hold_stops_everything(world: World) -> None:
    world.github.issues = [{"number": 7}]
    assert soaked(world) is None
    assert "hold-prod issues that the owner has not lifted: [7]" in world.text


def test_a_commit_that_left_main_is_not_chosen(world: World) -> None:
    world.github.source.remove(C3)
    assert soaked(world) is None
    assert "it is not on main" in world.text


@pytest.mark.parametrize("deployed", [[C1, C3, C1], [C4], [C1, C3]])
def test_nothing_that_was_deployed_or_is_older_is_chosen_again(
    world: World, deployed: list[str]
) -> None:
    records = [record(item).render() for item in deployed]
    world.github.history["deploy/prod"] = records
    assert soaked(world) is None
    assert "which was deployed to prod" in world.text


def test_a_newer_release_follows_a_rollback(world: World) -> None:
    records = [record(item).render() for item in (C1, C2, C1)]
    world.github.history["deploy/prod"] = records
    assert soaked(world) == C3


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        (rr.placeholder("website"), "deploy/prod holds no release record"),
        ("edited", "not in a canonical form"),
    ],
)
def test_an_unreadable_prod_branch_stops_the_run(
    world: World, text: str, reason: str
) -> None:
    world.github.history["deploy/prod"] = [text]
    assert world.run() == 1
    assert reason in world.text


def test_a_refused_signature_fails_the_run_and_keeps_the_soak(world: World) -> None:
    soaked(world)
    world.verifier.error = sig.SignatureError("cosign verify failed")
    world.now += 900
    assert world.run() == 1
    assert "::error::cosign verify failed" in world.text
    assert not (world.root / "output").exists()
    world.verifier.error = None
    assert world.serve(C3) == C3


def test_a_refused_origin_fails_the_run_before_the_signatures(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def check(_self: ro.Origin, head: str) -> int:
        raise ro.OriginError(f"commit {head} has no merged pull request")

    monkeypatch.setattr(ro.Origin, "check", check)
    world.serve(C2)
    world.serve(C3, runs=8)
    world.now += 900
    assert world.run() == 1
    assert "has no merged pull request" in world.text
    assert world.verifier.calls == []


def test_a_release_without_chart_files_is_refused(world: World) -> None:
    # Known at the first look, not only after the soak.
    del world.github.chart["values-prod.yaml"]
    assert world.run() == 1
    assert "has no deploy/chart/values-prod.yaml" in world.text


@pytest.mark.parametrize(("env", "name"), [("test", "test"), ("prod", "prod")])
def test_both_environments_must_analyse_the_canary(
    world: World, env: str, name: str
) -> None:
    world.github.chart[f"values-{name}.yaml"] = "{}"
    assert soaked(world) is None
    assert f"the canary analysis is off in {env}" in world.text


def test_nothing_replaces_a_deployment_without_a_verdict(world: World) -> None:
    # The watch was cancelled, crashed or still runs: time alone changes nothing.
    world.github.history["deploy/prod"] = [record(C1).render()]
    world.github.healthy = []
    world.serve(C2)
    assert world.serve(C3, runs=100) is None
    assert "on deploy/prod has no verdict; the job `watch` looks at prod" in world.text
    assert "start `service-rollback.yml`" in world.text
    world.github.healthy = [world.github.commit("deploy/prod", 0)]
    assert world.serve(C3) == C3


def test_a_rollback_needs_a_verdict_too(world: World) -> None:
    texts = [record(item).render() for item in (C1, C2, C1)]
    world.github.history["deploy/prod"] = texts
    world.github.healthy = []
    world.serve(C2)
    assert world.serve(C3, runs=9) is None
    assert "has no verdict" in world.text
    world.github.healthy = [world.github.commit("deploy/prod", 0)]
    assert world.serve(C3) == C3


def test_a_stranger_cannot_make_a_hold_disappear(world: World) -> None:
    world.serve(C2)
    world.github.issues = [{"number": 7}]
    assert world.serve(C3, runs=9) is None
    # Somebody removes the label, so GitHub does not list the issue any more.
    world.github.issues = []
    stranger = {
        "event": "unlabeled",
        "actor": {"id": 1},
        "label": {"name": "hold-prod"},
    }
    world.github.events = [stranger]
    assert world.serve(C3) is None
    assert "has not lifted: [7]" in world.text
    world.github.events = [stranger, {**stranger, "actor": {"id": 9444106}}]
    assert world.serve(C3) == C3
    # Now it is forgotten.
    world.github.events = []
    assert world.serve(C3) == C3


@pytest.fixture
def deployed_to_test(world: World) -> World:
    world.deploy("true")
    return world


def test_a_rollout_in_test_that_does_not_end_fails_the_run(
    deployed_to_test: World,
) -> None:
    world = deployed_to_test
    world.github.merged = "1970-01-12T13:46:40Z"  # NOW
    # The old release still answers, or both: at first that is a normal canary.
    world.serves = C2
    assert world.run() == 1
    assert world.pauses == 6
    assert f"test does not serve {C3} 90 minutes after its merge" in world.text
    assert "AnalysisRun" in world.text
    # The observation counts all the same.
    text = (world.root / "state.json").read_text(encoding="utf-8")
    assert st.load(text, "website", world.now + 1)[0][-1].seen == world.now


def test_an_outage_of_test_during_the_soak_fails_the_run_only_when_it_lasts(
    deployed_to_test: World,
) -> None:
    world = deployed_to_test

    def during(pause: int) -> None:
        world.serves = C3 if pause < 3 else None

    world.during, world.serves = during, C2
    assert world.run() == 1
    # Served last in the second look, and expected again for 75 minutes.
    assert world.pauses == 8
    assert "after its merge" in world.text


# One run looks until the release passes


def test_one_run_is_enough_for_the_rollout_and_the_whole_soak(
    deployed_to_test: World,
) -> None:
    world = deployed_to_test

    def during(pause: int) -> None:
        # The canary ends after half an hour.
        world.serves = {1: None}.get(pause, C3)

    world.during, world.serves = during, C2
    assert world.run() == 0
    assert world.pauses == 10
    assert "not yet: test does not serve it now" in world.text
    assert "not yet: healthy for 105 of 120 minutes" in world.text
    plan = json.loads((world.root / "plan.json").read_text(encoding="utf-8"))
    # The plan is as young as the last look, so the next job accepts it.
    assert plan["made"] == world.now
    assert (world.root / "output").read_text() == "promote=true\n"


@pytest.mark.parametrize("change", ["hold", "rollback", "withdrawn", "canary off"])
def test_a_run_that_waits_ends_when_waiting_is_useless(
    deployed_to_test: World, change: str
) -> None:
    world = deployed_to_test

    def during(pause: int) -> None:
        world.serves = C3
        if pause < 4:
            return
        if change == "hold":
            world.github.issues = [{"number": 7}]
        elif change == "rollback":
            # The same run watches the new head of deploy/prod, so it must not wait.
            world.github.history["deploy/prod"] = [record(C1).render()]
            world.github.healthy = []
        elif change == "withdrawn":
            world.github.history["main"].insert(0, None)
        else:
            world.github.chart["values-prod.yaml"] = "{}"

    world.during, world.serves = during, C2
    assert world.run() == 0
    assert world.pauses == 4
    assert (world.root / "output").read_text() == "promote=false\n"
    text = (world.root / "state.json").read_text(encoding="utf-8")
    assert st.load(text, "website", world.now + 1)[0][-1].seen == world.now


def test_a_run_does_not_wait_for_a_soak_that_can_never_count(
    deployed_to_test: World,
) -> None:
    world = deployed_to_test
    assert world.run() == 0
    assert "its canary compared nothing" in world.text and world.pauses == 0


def test_a_run_does_not_wait_for_ever(deployed_to_test: World) -> None:
    world = deployed_to_test

    def during(pause: int) -> None:
        # One bad answer an hour starts the soak again and again.
        world.serves = None if pause % 4 == 0 else C3

    world.during, world.serves = during, C2
    assert world.run() == 0
    assert world.pauses == pm.WAIT // pm.PAUSE
    assert (world.root / "output").read_text() == "promote=false\n"


@pytest.mark.parametrize(("failures", "code"), [(2, 0), (3, 1)])
def test_a_short_outage_of_github_does_not_cost_the_soak(
    deployed_to_test: World, monkeypatch: pytest.MonkeyPatch, failures: int, code: int
) -> None:
    world = deployed_to_test
    real, broken = world.github.branch, range(4, 4 + failures)

    def branch(repo: str, name: str) -> str | None:
        if world.pauses in broken:
            raise HttpError(503, "GET /repos")
        return real(repo, name)

    monkeypatch.setattr(world.github, "branch", branch)
    world.during, world.serves = lambda _pause: setattr(world, "serves", C3), C2
    assert world.run() == code
    assert world.text.count("looking again") == 2
    assert (world.root / "plan.json").exists() is (code == 0)
    # Three looks are missing, which is not a gap yet.
    assert world.pauses == (9 if code == 0 else 6)


def test_an_unhealthy_answer_counts_although_the_look_failed_after_it(
    deployed_to_test: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = deployed_to_test
    real = pm.active_holds

    def active_holds(*args: Any) -> list[int]:
        if world.pauses == 4:
            raise HttpError(503, "GET /issues")
        return real(*args)

    def during(pause: int) -> None:
        world.serves = None if pause == 4 else C3

    monkeypatch.setattr(pm, "active_holds", active_holds)
    world.during, world.serves = during, C2
    assert world.run() == 0
    # C3 answers from the first pause on; the soak starts again after the fourth.
    assert world.pauses == 13
    assert (world.root / "plan.json").exists()


def test_a_file_that_is_no_text_is_not_looked_at_again(
    deployed_to_test: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = deployed_to_test

    def active_holds(*_args: Any) -> list[int]:
        raise NotTextError("deploy/chart/release.yaml of o/r")

    monkeypatch.setattr(pm, "active_holds", active_holds)
    assert world.run() == 1
    assert world.pauses == 0 and "looking again" not in world.text
    assert not (world.root / "plan.json").exists()


def test_an_outage_before_the_first_observation_loses_nothing(
    deployed_to_test: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = deployed_to_test
    real = world.github.branch

    def branch(repo: str, name: str) -> str | None:
        if world.pauses == 0:
            raise HttpError(503, "GET /repos")
        return real(repo, name)

    def during(pause: int) -> None:
        world.serves = C2 if pause == 1 else C3

    monkeypatch.setattr(world.github, "branch", branch)
    world.during = during
    assert world.run() == 0
    assert world.pauses == 10
    assert (world.root / "plan.json").exists()


def test_an_outage_while_the_release_is_proven_does_not_cost_the_soak(
    deployed_to_test: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = deployed_to_test
    real, calls = pm.prove, []

    def prove(*args: Any) -> None:
        calls.append(world.pauses)
        if len(calls) == 1:
            raise HttpError(503, "GET /repos")
        real(*args)

    def during(pause: int) -> None:
        world.serves = C3

    monkeypatch.setattr(pm, "prove", prove)
    world.during, world.serves = during, C2
    assert world.run() == 0
    assert calls == [9, 10]
    assert (world.root / "plan.json").exists()


def test_an_outage_at_the_end_of_the_time_is_an_error(
    deployed_to_test: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = deployed_to_test
    last = pm.WAIT // pm.PAUSE
    real = world.github.branch

    def branch(repo: str, name: str) -> str | None:
        if world.pauses == last:
            raise HttpError(503, "GET /repos")
        return real(repo, name)

    def during(pause: int) -> None:
        world.serves = None if pause % 4 == 0 else C3

    monkeypatch.setattr(world.github, "branch", branch)
    world.during, world.serves = during, C2
    assert world.run() == 1
    assert world.pauses == last


def test_nothing_is_expected_in_test_before_the_service_is_deployed(
    deployed_to_test: World,
) -> None:
    world = deployed_to_test
    world.deploy("false")
    assert world.serve(None, runs=20) is None
    world.deploy("true")
    world.github.history["main"] = [None]
    assert world.serve(None, runs=20) is None


# The first promotion


def test_the_two_soaks_are_fixed_numbers() -> None:
    assert (pm.SOAK, pm.FIRST_SOAK) == (2 * 60 * 60, 30 * 60)
    source = (ROOT / "scripts/promote.py").read_text(encoding="utf-8")
    assert source.count("FIRST_SOAK") == 2


@pytest.fixture
def first(world: World) -> World:
    """Prod has neither the branch nor a tag."""
    world.github.healthy = []
    return world


def _after(world: World, seconds: int) -> str | None:
    """Return what is chosen ``seconds`` after test began to serve C3 alone."""
    world.serve(C2)
    world.serve(C3)
    world.now += seconds - 900
    return world.serve(C3)


def test_the_first_promotion_needs_half_an_hour(first: World) -> None:
    assert _after(first, 29 * 60) is None
    assert "healthy for 29 of 30 minutes" in first.text
    first.now += 60 - 900
    assert first.serve(C3) == C3


def test_the_first_soak_begins_when_the_canary_has_ended(first: World) -> None:
    first.serve(C2)
    first.serve(None, runs=3)
    assert first.serve(C3, runs=2) is None
    assert "healthy for 15 of 30 minutes" in first.text
    assert first.serve(None) is None
    assert first.serve(C3, runs=2) is None
    assert first.serve(C3) == C3


def test_the_first_promotion_keeps_the_other_gates(first: World) -> None:
    assert first.serve(C3, runs=5) is None
    assert "no other commit was seen before it" in first.text
    first.github.issues = [{"number": 7}]
    assert _after(first, 30 * 60) is None
    assert "has not lifted: [7]" in first.text


@pytest.mark.parametrize("left", ["branch and tag", "branch", "tag"])
def test_every_later_promotion_needs_two_hours(world: World, left: str) -> None:
    if "branch" in left:
        world.github.history["deploy/prod"] = [record(C1).render()]
    if "tag" not in left:
        # The verdict is read from the tag, so without it nothing may follow at all.
        world.github.healthy = []
    assert _after(world, 30 * 60) is None
    reason = "has no verdict" if left == "branch" else "healthy for 30 of 120 minutes"
    assert reason in world.text
    chosen = world.serve(C3, runs=6)
    assert chosen == (None if left == "branch" else C3)


def test_a_branch_that_appears_while_a_run_waits_asks_for_two_hours(
    first: World,
) -> None:
    first.deploy("true")

    def during(pause: int) -> None:
        first.serves = C3
        if pause == 2:
            first.github.history["deploy/prod"] = [record(C1).render()]
            first.github.healthy = [first.github.commit("deploy/prod", 0)]

    first.during, first.serves = during, C2
    assert first.run() == 0
    assert "healthy for 30 of 120 minutes" in first.text
    # The first look after the canary is the second one, so eight more follow.
    assert first.pauses == 9 and first.chosen() == C3


# The services behind the API

HOSTS = (
    "config: {{'contabo-clusters:zeroTrust': {{publicHosts: {{hosts: {}}}}}}}".format
)


def _hosts(root: Path, text: str | None) -> None:
    path = root / pm.PROD_HOSTS
    path.parent.mkdir(parents=True, exist_ok=True)
    if text is not None:
        path.write_text(text, encoding="utf-8")


def test_a_service_behind_the_closed_api_needs_half_an_hour(dark: World) -> None:
    _hosts(dark.root, HOSTS("[apex, www, app]"))
    dark.serve(C2)
    assert dark.serve(C3, runs=2) is None
    assert "healthy for 15 of 30 minutes" in dark.text
    assert dark.serve(C3) == C3
    dark.github.issues = [{"number": 7}]
    assert dark.serve(C3) is None
    assert "has not lifted: [7]" in dark.text


@pytest.mark.parametrize(
    "text",
    [
        HOSTS("[apex, www, app, api]"),
        HOSTS("[apex, www, app, shadow-api]"),
        HOSTS("[apex, API]"),
        HOSTS("[apex, api.vilnacrm.com]"),
        HOSTS("[apex, [api]]"),
        HOSTS("[apex, 2026-13-45]"),
        HOSTS("{apex: 1}"),
        HOSTS("null"),
        HOSTS("[]"),
        HOSTS("apex"),
        "config: {}",
        "config: [",
        "",
        None,
    ],
)
def test_with_an_open_api_or_without_proof_it_needs_two_hours(
    dark: World, text: str | None
) -> None:
    _hosts(dark.root, text)
    dark.serve(C2)
    assert dark.serve(C3, runs=3) is None
    assert "healthy for 30 of 120 minutes" in dark.text


def test_the_closed_api_shortens_no_other_soak(world: World) -> None:
    _hosts(world.root, HOSTS("[apex, www, app]"))
    assert _after(world, 30 * 60) is None
    assert "healthy for 30 of 120 minutes" in world.text


def test_the_rule_knows_the_real_stack_file() -> None:
    text = (ROOT / pm.PROD_HOSTS).read_text(encoding="utf-8")
    names = yaml.safe_load(text)["config"]["contabo-clusters:zeroTrust"]["publicHosts"]
    assert "apex" in names["hosts"]
    assert pm.api_is_closed(ROOT) is (set(names["hosts"]) <= set(pm.OTHER_HOSTS))
    assert pm.BEHIND_API == {"api-gateway-service", "user-service"}


@pytest.mark.parametrize("status", [0, 401, 403, 500, 502])
@pytest.mark.parametrize("broken", ["branch", "tags"])
def test_an_unreadable_prod_is_never_a_first_promotion(
    first: World, monkeypatch: pytest.MonkeyPatch, broken: str, status: int
) -> None:
    first.serve(C2)
    first.serve(C3, runs=2)
    branch, call = first.github.branch, first.github.call

    def no_branch(repo: str, name: str) -> str | None:
        if name == "deploy/prod":
            raise HttpError(status, name)
        return branch(repo, name)

    def no_tags(method: str, path: str, payload: Any = None) -> Any:
        if "matching-refs" in path:
            raise HttpError(status, path)
        return call(method, path, payload)

    if broken == "branch":
        monkeypatch.setattr(first.github, "branch", no_branch)
    else:
        monkeypatch.setattr(first.github, "call", no_tags)
    first.now += 900
    assert first.run() == 1
    assert not (first.root / "plan.json").exists()
    assert not (first.root / "output").exists()


# The stored state


@pytest.mark.parametrize("text", [b"{", b"\xff", b"", None])
def test_a_lost_state_fails_the_run_and_stores_nothing(
    world: World, text: bytes | None
) -> None:
    state = world.root / "state.json"
    if text is not None:
        state.write_bytes(text)
    world.state_run = "7"
    assert world.run() == 1
    assert "the observations of run 7 cannot be used" in world.text
    assert (state.read_bytes() if state.exists() else None) == text
    assert not (world.root / "output").exists()


def test_a_release_survives_a_failed_download_and_many_interruptions(
    world: World,
) -> None:
    world.serve(C2)
    world.serve(C3, runs=2)
    kept = (world.root / "state.json").read_bytes()
    (world.root / "state.json").unlink()
    world.state_run = "7"
    assert world.run() == 1
    # The next run downloads the same observations again.
    (world.root / "state.json").write_bytes(kept)
    world.state_run = None
    for _ in range(st.KEEP + 5):
        world.serve(C3)
        world.serve(None)
    assert world.serve(C3, runs=8) is None
    assert world.serve(C3) == C3


@pytest.mark.parametrize(
    "overrides",
    [
        {"expired": True},
        {"head_branch": "feat/x"},
        {"head_repository_id": 2},
        {"path": ".github/workflows/other.yml"},
        {"event": "push"},
        # A tag called main: the name fits, but the commit is not on the branch.
        {"head_branch": "main", "head_sha": "f" * 40},
    ],
)
def test_a_state_from_anywhere_else_is_ignored(
    world: World, overrides: dict[str, Any]
) -> None:
    world.github.add_run(3, **overrides)
    assert world.run("locate") == 0
    assert (world.root / "output").read_text() == "run-id=\n"
    path = f"{pm.WORKFLOW}@refs/heads/main"
    world.github.add_run(1, event="workflow_dispatch", path=path)
    world.github.add_run(2, head_sha=OLDER)
    assert world.run("locate") == 0
    assert (world.root / "output").read_text() == "run-id=2\n"
    # The end of a run of `release-pr.yml` starts one too.
    world.github.add_run(4, event="workflow_run")
    assert world.run("locate") == 0
    assert (world.root / "output").read_text() == "run-id=4\n"


def test_many_foreign_artifacts_never_hide_the_trusted_one(world: World) -> None:
    for number in range(1, 251):
        world.github.add_run(number, head_repository_id=2)
    assert world.run("locate") == 0
    assert (world.root / "output").read_text() == "run-id=\n"
    world.github.add_run(251)
    assert world.run("locate") == 0
    assert (world.root / "output").read_text() == "run-id=251\n"
    # Too many to look at all of them: that is no answer, and so no empty start.
    world.github.artifacts = world.github.artifacts[:100] * pm.ARTIFACT_PAGES
    assert world.run("locate") == 1
    assert "too many foreign artifacts" in world.text
    assert not (world.root / "output").exists()


def test_a_token_is_required(world: World) -> None:
    world.token = ""
    assert world.run() == 1
    assert "GH_TOKEN is not set" in world.text


def test_a_run_killed_during_a_store_leaves_the_state_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = tmp_path / "state.json"
    pm._store(state, "first")
    pm._store(state, "second")
    assert [item.name for item in tmp_path.iterdir()] == ["state.json"]
    real = Path.write_text

    def killed(path: Path, text: str, **options: Any) -> int:
        real(path, text[:2], **options)
        raise KeyboardInterrupt

    monkeypatch.setattr(Path, "write_text", killed)
    with pytest.raises(KeyboardInterrupt):
        pm._store(state, "third")
    assert state.read_text(encoding="utf-8") == "second"


# The suites on GitHub (S36.2, S36.3)

VERIFY = {"DEPLOYED_VERIFY_REQUIRED": "website"}
E2E = {"CROSS_SERVICE_E2E_REQUIRED": "crm,website"}


@pytest.fixture
def verdicts(world: World, monkeypatch: pytest.MonkeyPatch) -> dict[str, vf.Verdict]:
    """Return the verdict of each suite, which a test may change."""
    good = vf.Verdict("success", "passed")
    found = {"verify": good, "e2e": good}

    def deployed(_github: Any, repo: str, commit: str, now: int) -> vf.Verdict:
        # The commit that names the release, not the released one.
        head = world.github.commit("main", 0)
        assert (repo, commit, now) == (REPO, head, world.now)
        return found["verify"]

    def cross_service(_github: Any, since: int, now: int) -> vf.Verdict:
        assert (since, now) == (world.now - 8 * 900, world.now)
        return found["e2e"]

    monkeypatch.setattr(pm, "deployed", deployed)
    monkeypatch.setattr(pm, "cross_service", cross_service)
    return found


def test_the_suites_are_not_asked_while_the_gates_are_off(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(*_args: Any) -> None:
        raise AssertionError

    monkeypatch.setattr(pm, "deployed", never)
    monkeypatch.setattr(pm, "cross_service", never)
    world.gates = {
        "DEPLOYED_VERIFY_REQUIRED": "",
        "CROSS_SERVICE_E2E_REQUIRED": "crm",
    }
    assert soaked(world) == C3


@pytest.mark.parametrize("gates", [VERIFY, E2E, VERIFY | E2E])
def test_green_suites_open_their_gate(
    world: World, verdicts: dict[str, vf.Verdict], gates: dict[str, str]
) -> None:
    world.gates = gates
    assert set(verdicts) == {"verify", "e2e"}
    assert soaked(world) == C3


@pytest.mark.parametrize(("name", "gates"), [("verify", VERIFY), ("e2e", E2E)])
@pytest.mark.parametrize("state", ["failure", "pending"])
def test_a_suite_that_is_not_green_stops_the_promotion(
    world: World,
    verdicts: dict[str, vf.Verdict],
    name: str,
    gates: dict[str, str],
    state: str,
) -> None:
    verdicts[name] = vf.Verdict(state, "not green")
    world.gates = gates
    assert soaked(world) is None
    assert "nothing to promote: not green" in world.text
    # The other gate alone does not see it.
    world.gates = E2E if name == "verify" else VERIFY
    world.now -= 900
    assert world.serve(C3) == C3


def test_one_run_waits_for_a_suite_that_still_runs(
    deployed_to_test: World, verdicts: dict[str, vf.Verdict]
) -> None:
    world = deployed_to_test
    verdicts["verify"] = vf.Verdict("pending", "has not ended")
    world.gates = VERIFY
    world.serves = C2

    def during(pause: int) -> None:
        world.serves = C3
        if pause == 11:
            verdicts["verify"] = vf.Verdict("success", "")

    world.during = during
    assert world.run() == 0
    assert world.chosen() == C3
    assert world.pauses == 11
    assert "not yet: has not ended" in world.text


def test_a_mistyped_gate_stops_the_run(world: World) -> None:
    world.gates = {"DEPLOYED_VERIFY_REQUIRED": "webiste"}
    assert world.run() == 1
    assert "names no known service: ['webiste']" in world.text
