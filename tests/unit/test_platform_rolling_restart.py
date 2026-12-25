"""Tests of the rolling restart harness (S7.12)."""

from __future__ import annotations

import importlib
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_platform_tree_support import ROOT

rr = importlib.import_module("platform_rolling_restart")

GOOD = {"rollingUpdate": {"maxUnavailable": 0}}
CLEAN = {"requests": 800, "failed": 0, "lost": 0, "dropped": 0}


def result(code: int = 0, out: str = "", err: str = "") -> SimpleNamespace:
    return SimpleNamespace(returncode=code, stdout=out, stderr=err)


class World:
    """A cluster with one workload; k6 counts what the test says."""

    def __init__(self, *loads: dict[str, int], strategy: Any = None) -> None:
        self.loads = list(loads)
        self.strategy = GOOD if strategy is None else strategy
        self.status: dict[str, Any] = {}
        self.stuck = False
        self.calls: list[str] = []

    def __call__(self, argv: list[str], **_: Any) -> SimpleNamespace:
        line = " ".join(argv[3:])
        self.calls.append(line)
        if " get " in line:
            spec = {"strategy": self.strategy}
            return result(out=json.dumps({"spec": spec, "status": self.status}))
        if " patch " in line and not self.stuck:
            at = json.loads(argv[-1])["spec"]["restartAt"]
            self.status = {"restartedAt": at, "phase": "Healthy"}
        if " logs " in line:
            return result(out=f"noise\n{rr.MARK}{json.dumps(self.loads.pop(0))}\n")
        return result()


def plan(world: Any, kind: str = "deployment") -> Any:
    return rr.Plan(
        Path("kc"), "a-test", kind, "a", "http://a", "k6", runner=world, sleep=skip
    )


def skip(_: float) -> None:
    return None


@pytest.mark.parametrize("kind", ["deployment", "rollout"])
def test_a_clean_restart_passes(kind: str) -> None:
    world = World(CLEAN, CLEAN)
    assert rr.measure(plan(world, kind)) == []
    assert world.calls[-1].startswith("delete namespace restart-load")


@pytest.mark.parametrize(
    ("strategy", "words"),
    [
        ({"rollingUpdate": {"maxUnavailable": 1}}, "maxUnavailable is 1"),
        ({"rollingUpdate": {"maxUnavailable": "10%"}}, "maxUnavailable is 10%"),
        ({"canary": {"maxUnavailable": 2}}, "maxUnavailable is 2"),
        ({"canary": {"maxSurge": 1}}, "maxUnavailable is 25%"),
        ({"type": "Recreate"}, "Recreate"),
    ],
)
def test_a_pod_must_not_go_before_its_replacement(strategy: Any, words: str) -> None:
    world = World(strategy=strategy)
    (problem,) = rr.measure(plan(world))
    assert problem.startswith("RR001")
    assert words in problem
    assert not any("restart" in call for call in world.calls)


@pytest.mark.parametrize("value", [0, "0", "0%"])
def test_zero_is_zero(value: Any) -> None:
    assert (
        rr.limits({"spec": {"strategy": {"canary": {"maxUnavailable": value}}}}) == []
    )


@pytest.mark.parametrize(
    ("before", "after", "rules"),
    [
        ({}, {"failed": 3}, []),
        ({}, {"failed": 4}, ["RR003"]),
        ({"failed": 8}, {"failed": 15}, []),
        ({"failed": 8}, {"failed": 16}, ["RR003"]),
        ({}, {"failed": 1, "lost": 1}, ["RR002"]),
        ({"requests": 100}, {}, ["RR004"]),
        ({}, {"dropped": 200}, ["RR004"]),
        ({}, {"requests": 0}, ["RR004", "RR003"]),
    ],
)
def test_the_verdict(
    before: dict[str, int], after: dict[str, int], rules: list[str]
) -> None:
    baseline, restart = rr.Load(**CLEAN | before), rr.Load(**CLEAN | after)
    found = rr.verdict(baseline, restart, 800)
    assert [problem[:5] for problem in found] == rules


def test_a_restart_longer_than_the_load_proves_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = iter([0.0, 100.0])
    monkeypatch.setattr(rr.time, "monotonic", lambda: next(clock))
    (problem,) = rr.measure(plan(World(CLEAN, CLEAN)))
    assert "raise --seconds" in problem


def test_a_rollout_that_never_ends_is_an_error() -> None:
    world = World(CLEAN)
    world.stuck = True
    with pytest.raises(rr.RestartError, match="did not end"):
        rr.restart(plan(world, "rollout"))


def test_errors_of_the_tools() -> None:
    with pytest.raises(rr.RestartError, match="no result"):
        rr.parse("nothing")
    with pytest.raises(rr.RestartError, match="get failed: gone"):
        plan(lambda *_, **__: result(1, err="gone")).call("get")

    def missing(*_: Any, **__: Any) -> None:
        raise subprocess.TimeoutExpired("kubectl", 1)

    with pytest.raises(rr.RestartError, match="cannot run kubectl"):
        plan(missing).call("get")
    with pytest.raises(rr.RestartError, match="has no image"):
        rr.pinned_image(ROOT, "docker.io/none/such")


MEASURE = ["--root", str(ROOT), "--kubeconfig", "kc", "measure", "--name", "a"]


@pytest.mark.parametrize(
    ("extra", "loads", "code"),
    [
        (["--namespace", "a"], [], 1),
        (["--namespace", "a", "--allow-namespace"], [CLEAN, CLEAN], 0),
        (["--namespace", "a-test"], [CLEAN, CLEAN | {"lost": 1}], 1),
    ],
)
def test_main_measures_one_service(
    monkeypatch: pytest.MonkeyPatch, extra: list[str], loads: list[Any], code: int
) -> None:
    monkeypatch.setattr(rr.time, "sleep", skip)
    monkeypatch.setattr(rr.Plan, "sleep", staticmethod(skip), raising=False)
    monkeypatch.setattr(rr, "WARM_UP", 0)
    world = World(*loads)
    assert rr.main([*MEASURE, "--url", "http://a", *extra], world) == code
    assert bool(world.calls) is bool(loads)


def test_main_reports_a_failed_tool(capsys: pytest.CaptureFixture[str]) -> None:
    argv = [*MEASURE, "--url", "http://a", "--namespace", "a-test"]
    assert rr.main(argv, lambda *_, **__: result(1, err="gone")) == 1
    assert "gone" in capsys.readouterr().err


@pytest.mark.parametrize(("early", "code"), [(CLEAN | {"failed": 90}, 0), (CLEAN, 1)])
def test_the_self_test_wants_every_bad_service_found(
    monkeypatch: pytest.MonkeyPatch, early: dict[str, int], code: int
) -> None:
    monkeypatch.setattr(rr, "WARM_UP", 0)
    strategies = [GOOD, {"rollingUpdate": {"maxUnavailable": 1}}, GOOD]
    world = World(CLEAN, CLEAN, CLEAN, early)

    def cluster(argv: list[str], **options: Any) -> SimpleNamespace:
        if "get" in argv:
            world.strategy = strategies.pop(0)
        return world(argv, **options)

    argv = ["--root", str(ROOT), "--kubeconfig", "kc", "self-test"]
    assert rr.main(argv, cluster) == code
    assert "delete namespace restart-samples-test" in world.calls[-1]
