"""Selection of the release for prod (S8.5, issue 461)."""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _release_http as web  # noqa: E402
import _release_origin as ro  # noqa: E402
import _release_signatures as sig  # noqa: E402
import _site_state as st  # noqa: E402
import promote as pm  # noqa: E402
import release_record as rr  # noqa: E402

REPO = "VilnaCRM-Org/website"
C1, C2, C3, C4 = ("1" * 40, "2" * 40, "3" * 40, "4" * 40)
ORDER = [C1, C2, C3, C4]
NOW = 1_000_000
CHART = """
dependencies:
  - {name: other, version: 9.9.9}
  - {name: vilna-service, version: 0.6.0}
"""
VALUES = """
vilna-service:
  analysis: {enabled: false, minRequestRate: 0.5}
  canary: {trafficRouting: {enabled: true}}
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
    return rr.ReleaseRecord("website", sha, "sha256:" + image * 64, "1.2.3", digest)


class FakeGitHub:
    """The website repository and the runs of this one."""

    def __init__(self) -> None:
        # Newest first, like the API; a branch maps to the contents of release.yaml.
        self.history: dict[str, list[str | None]] = {
            "main": [record(C3).render(), record(C2).render(), record(C1).render()]
        }
        self.chart: dict[str, str] = dict(FILES)
        self.issues: list[dict[str, int]] = []
        self.artifacts: list[dict[str, Any]] = []
        self.runs: dict[int, dict[str, Any]] = {}
        self.error: tuple[str, int] | None = None

    def file(self, repo: str, path: str, ref: str) -> tuple[str, str] | None:
        assert repo == REPO
        if path == rr.RELEASE_PATH:
            branch, index = ref.split("#")
            text = self.history[branch][int(index)]
        else:
            assert ref in ORDER
            text = self.chart.get(path.removeprefix("deploy/chart/"))
        return None if text is None else (text, "blob")

    def call(self, method: str, path: str, payload: Any = None) -> Any:
        assert method == "GET" and payload is None
        if self.error and self.error[0] in path:
            raise web.HttpError(self.error[1], path)
        if path.startswith(f"repos/{pm.REPOSITORY}/"):
            return self._own(path.removeprefix(f"repos/{pm.REPOSITORY}/"))
        tail = path.removeprefix(f"repos/{REPO}/")
        if tail == "git/ref/heads/deploy/prod":
            if "deploy/prod" not in self.history:
                raise web.HttpError(404, path)
            return {}
        if tail == "issues?state=open&labels=hold-prod":
            return self.issues
        if tail.startswith("compare/"):
            base, head = tail.removeprefix("compare/").split("...")
            order = ORDER.index(head) - ORDER.index(base)
            return {"status": "ahead" if order > 0 else "behind"}
        branch = tail.removeprefix("commits?sha=").partition("&")[0]
        assert tail.endswith(f"&path={rr.RELEASE_PATH}&per_page=30")
        return [{"sha": f"{branch}#{n}"} for n in range(len(self.history[branch]))]

    def _own(self, tail: str) -> Any:
        if tail.startswith("actions/artifacts?"):
            assert tail.endswith("?name=promotion-state-website&per_page=100")
            return {"artifacts": self.artifacts}
        if tail.startswith("compare/main..."):
            return {"status": tail.removeprefix("compare/main...")}
        return self.runs[int(tail.removeprefix("actions/runs/"))]

    def add_run(self, number: int, **overrides: Any) -> None:
        source = {"id": number, "head_branch": "main"}
        source |= {"head_repository_id": 1, "repository_id": 1}
        item = {"expired": False, "created_at": f"2026-12-22T00:00:{number:02d}Z"}
        self.runs[number] = {
            "path": pm.WORKFLOW,
            "event": "schedule",
            "head_sha": "identical",
            **{
                k: v for k, v in overrides.items() if k in {"path", "event", "head_sha"}
            },
        }
        source |= {k: v for k, v in overrides.items() if k in source}
        item |= {k: v for k, v in overrides.items() if k in item}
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


def soak(*commits: str, seconds: int = pm.SOAK) -> list[st.Stretch]:
    """Return one whole soak per commit, oldest first."""
    return [
        st.Stretch(item, n * 10_000, n * 10_000 + seconds, open=False)
        for n, item in enumerate(commits)
    ]


def select(
    github: FakeGitHub, stretches: Sequence[st.Stretch], verifier: Any = None
) -> tuple[str | None, str]:
    selector = pm.Selector(github, verifier or FakeVerifier(), "website")  # type: ignore[arg-type]
    found, notes = selector.select(selector.releases("main"), stretches)
    return found and found.source_sha, "\n".join(notes)


def test_the_newest_soaked_release_is_verified_and_chosen(origins: list[str]) -> None:
    verifier = FakeVerifier()
    chosen, notes = select(FakeGitHub(), soak(C1, C2, C3), verifier)
    assert (chosen, notes) == (C3, f"{C3}: passes every gate")
    assert origins == [C3]
    assert verifier.calls == [
        (
            "website",
            C3,
            "ghcr.io/vilnacrm-org/website",
            "sha256:" + "b" * 64,
            "ghcr.io/vilnacrm-org/charts/website@sha256:" + "c" * 64,
        )
    ]


def test_an_older_release_is_chosen_while_the_newest_still_soaks() -> None:
    fresh = st.Stretch(C3, 90_000, 90_000 + 1800)
    chosen, notes = select(FakeGitHub(), [*soak(C1, C2), fresh])
    assert chosen == C2
    assert f"{C3}: test: healthy for 30 of 120 minutes" in notes


def test_nothing_is_chosen_without_an_observation_or_a_release() -> None:
    github = FakeGitHub()
    chosen, notes = select(github, [])
    assert chosen is None and notes.count("never seen healthy") == 3
    github.history["main"] = [rr.placeholder("website"), None]
    assert select(github, []) == (None, "there is no release yet")


def test_an_open_hold_stops_everything() -> None:
    github = FakeGitHub()
    github.issues = [{"number": 7}]
    assert select(github, soak(C1, C3)) == (None, "open hold-prod issues: [7]")


def test_nothing_that_was_deployed_or_is_older_is_chosen_again() -> None:
    github = FakeGitHub()
    # C2 was deployed and then rolled back to C1.
    records = [record(C1), record(C2), record(C1)]
    github.history["deploy/prod"] = [item.render() for item in records]
    chosen, notes = select(github, soak(C1, C2))
    assert chosen is None
    assert f"{C2}: not newer than {C2}, which was deployed to prod" in notes
    assert f"{C1}: not newer than {C1}, which was deployed to prod" in notes
    assert select(github, soak(C1, C2, C3))[0] == C3


def test_a_prod_branch_without_a_record_or_an_answer_stops_the_run() -> None:
    github = FakeGitHub()
    github.history["deploy/prod"] = [rr.placeholder("website")]
    with pytest.raises(pm.RefusedError, match="deploy/prod holds no release record"):
        select(github, soak(C1, C3))
    github.error = ("git/ref/heads/deploy/prod", 500)
    with pytest.raises(web.HttpError):
        select(github, soak(C1, C3))


def test_two_artifacts_of_one_commit_are_unclear() -> None:
    github = FakeGitHub()
    github.history["main"].insert(0, record(C3, image="d").render())
    chosen, notes = select(github, soak(C1, C3))
    assert chosen is None
    assert notes.count("several artifacts") == 2


def test_the_same_record_twice_in_the_history_is_one_release() -> None:
    github = FakeGitHub()
    github.history["main"].insert(0, record(C3).render())
    assert select(github, soak(C1, C3))[0] == C3


def test_a_refused_signature_or_origin_does_not_fall_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    verifier = FakeVerifier()
    verifier.error = sig.SignatureError("cosign verify failed")
    with pytest.raises(sig.SignatureError):
        select(FakeGitHub(), soak(C1, C2, C3), verifier)

    def check(_self: ro.Origin, head: str) -> int:
        raise ro.OriginError(f"commit {head} has no merged pull request")

    monkeypatch.setattr(ro.Origin, "check", check)
    verifier = FakeVerifier()
    with pytest.raises(ro.OriginError):
        select(FakeGitHub(), soak(C1, C2, C3), verifier)
    assert verifier.calls == []


def service(text: str) -> str:
    return f"vilna-service: {{{text}}}"


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"values-test.yaml": "{}"}, "the canary analysis is off in test"),
        ({"values-prod.yaml": ""}, "the canary analysis is off in prod"),
        ({"values-prod.yaml": service("analysis: null")}, "is off in prod"),
        (
            {"values-prod.yaml": service('analysis: {enabled: "true"}')},
            "is off in prod",
        ),
        (
            {
                "values-prod.yaml": service(
                    "analysis: {enabled: true}, "
                    "canary: {trafficRouting: {enabled: false}}"
                )
            },
            "no measured share of the traffic in prod",
        ),
        (
            {
                "values-test.yaml": service(
                    "analysis: {enabled: true, minRequestRate: 0}"
                )
            },
            "no minRequestRate in test",
        ),
        (
            {
                "values-prod.yaml": service(
                    "analysis: {enabled: true, minRequestRate: true}"
                )
            },
            "no minRequestRate in prod",
        ),
        (
            {
                "values-prod.yaml": service(
                    "analysis: {enabled: true, minRequestRate: x}"
                )
            },
            "no minRequestRate in prod",
        ),
        ({"Chart.yaml": CHART.replace("0.6.0", "0.5.9")}, "pin vilna-service 0.6.0"),
        ({"Chart.yaml": CHART.replace("0.6.0", "^0.6.0")}, "pin vilna-service 0.6.0"),
        ({"Chart.yaml": "dependencies: x"}, "pin vilna-service 0.6.0"),
        ({"Chart.yaml": "- x"}, "pin vilna-service 0.6.0"),
        (
            {"Chart.yaml": CHART.replace("version: 0.6.0", "version: 0.6.0, alias: x")},
            "pin vilna-service 0.6.0",
        ),
        (
            {"Chart.yaml": CHART + "  - {name: vilna-service, version: 0.6.0}\n"},
            "pin vilna-service 0.6.0",
        ),
        ({"values.yaml": "a: [\n"}, "not valid YAML"),
    ],
)
def test_a_release_without_canary_analysis_is_never_chosen(
    changes: dict[str, str], reason: str
) -> None:
    github = FakeGitHub()
    github.chart.update(changes)
    chosen, notes = select(github, soak(C1, C3))
    assert chosen is None
    assert reason in notes


def test_a_newer_library_and_a_whole_number_count() -> None:
    files = {**FILES, "Chart.yaml": CHART.replace("0.6.0", "1.0.0")}
    files["values-prod.yaml"] = service("analysis: {enabled: true, minRequestRate: 2}")
    assert pm.analysis_gap(files, "test") == pm.analysis_gap(files, "prod") == ""


def test_a_release_without_chart_files_is_refused() -> None:
    github = FakeGitHub()
    del github.chart["values-prod.yaml"]
    with pytest.raises(pm.RefusedError, match="has no deploy/chart/values-prod.yaml"):
        select(github, soak(C1, C3))


@pytest.mark.parametrize(
    "overrides",
    [
        {"expired": True},
        {"head_branch": "feat/x"},
        {"head_repository_id": 2},
        {"path": ".github/workflows/other.yml"},
        {"event": "push"},
        # A tag called main, with a workflow file that is not on main.
        {"head_sha": "diverged"},
        {"head_sha": "ahead"},
    ],
)
def test_a_state_from_anywhere_else_is_ignored(overrides: dict[str, Any]) -> None:
    github: Any = FakeGitHub()
    github.add_run(3, **overrides)
    assert pm.trusted_run(github, "website") is None
    github.add_run(1, event="workflow_dispatch", path=f"{pm.WORKFLOW}@refs/heads/main")
    github.add_run(2, head_sha="behind")
    assert pm.trusted_run(github, "website") == 2


class World:
    """One run of the command with a faked site and GitHub."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.github = FakeGitHub()
        self.verifier = FakeVerifier()
        self.site: Any = lambda _opener, _hosts: C3
        self.root = tmp_path
        self.token = "test"
        monkeypatch.setattr(pm, "Verifier", lambda *_args: self.verifier)
        monkeypatch.setattr(pm, "observe", lambda *args: self.site(*args))

        def client(token: str, _opener: Any) -> Any:
            self.github.token = token  # type: ignore[attr-defined]
            return self.github

        monkeypatch.setattr(pm, "GitHub", client)

    def store(self, stretches: Sequence[st.Stretch]) -> None:
        text = st.dump("website", stretches)
        (self.root / "before.json").write_text(text, encoding="utf-8")

    def run(self, command: str = "select") -> int:
        argv = [command, "--service", "website"]
        argv += ["--github-output", str(self.root / "output")]
        if command == "select":
            for flag, name in (
                ("--state-in", "before"),
                ("--state-out", "after"),
                ("--plan", "plan"),
            ):
                argv += [flag, str(self.root / f"{name}.json")]
        world = pm.World({"GH_TOKEN": self.token}, None, str, lambda: NOW + 0.5)  # type: ignore[arg-type]
        return pm.main(argv, world)

    def after(self) -> list[st.Stretch]:
        text = (self.root / "after.json").read_text(encoding="utf-8")
        return st.load(text, "website", NOW)

    def output(self) -> str:
        return (self.root / "output").read_text(encoding="utf-8")


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return World(tmp_path, monkeypatch)


BEFORE = [st.Stretch(C2, 0, 10), st.Stretch(C3, NOW - pm.SOAK, NOW - 900)]


def test_a_run_completes_the_soak_and_writes_the_plan(world: World) -> None:
    world.store(BEFORE)
    assert world.run() == 0
    assert world.after()[-1] == st.Stretch(C3, NOW - pm.SOAK, NOW)
    assert world.output() == "promote=true\n"
    plan = json.loads((world.root / "plan.json").read_text(encoding="utf-8"))
    assert plan == asdict(record(C3))


def test_the_first_run_only_starts_the_soak(world: World, capsys: Any) -> None:
    assert world.run() == 0
    assert world.after() == [st.Stretch(C3, NOW, NOW)]
    assert world.output() == "promote=false\n"
    assert not (world.root / "plan.json").exists()
    assert "the soak starts now" in capsys.readouterr().out


@pytest.mark.parametrize("text", [b"{", b"\xff"])
def test_an_unusable_state_starts_the_soak_again(
    world: World, capsys: Any, text: bytes
) -> None:
    (world.root / "before.json").write_bytes(text)
    assert world.run() == 0
    assert world.after() == [st.Stretch(C3, NOW, NOW)]
    assert "::warning::" in capsys.readouterr().out


def test_an_unhealthy_site_and_an_unknown_commit_end_the_soak(
    world: World, capsys: Any
) -> None:
    world.store(BEFORE)

    def broken(*_args: Any) -> str:
        raise st.StateError("no answer")

    for site, reason in (
        (broken, "no answer"),
        (lambda *_args: C4, "is not a release on main"),
    ):
        world.site = site
        assert world.run() == 0
        assert world.after()[-1].open is False
        assert reason in capsys.readouterr().out
    assert world.output() == "promote=false\n" * 2


def test_a_refusal_fails_the_run_and_keeps_the_soak(world: World, capsys: Any) -> None:
    world.store(BEFORE)
    world.verifier.error = sig.SignatureError("cosign verify failed")
    assert world.run() == 1
    assert "::error::cosign verify failed" in capsys.readouterr().err
    assert world.after()[-1].seen == NOW
    assert not (world.root / "output").exists()


def test_locate_names_the_run_or_nothing(world: World) -> None:
    assert world.run("locate") == 0
    world.github.add_run(5)
    assert world.run("locate") == 0
    assert world.output() == "run-id=\nrun-id=5\n"


def test_a_token_is_required(world: World, capsys: Any) -> None:
    world.token = ""
    assert world.run() == 1
    assert "GH_TOKEN is not set" in capsys.readouterr().err


def test_the_soak_is_never_shorter_than_an_hour() -> None:
    assert pm.SOAK == 7200 and pm.SOAK >= 3600
