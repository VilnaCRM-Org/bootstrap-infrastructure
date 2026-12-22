"""Argo Rollouts RBAC smoke of scripts/platform_rollouts_smoke.py (S4.3)."""

from __future__ import annotations

import importlib
import json
import subprocess  # nosec B404
from typing import Any

import pytest
from test_platform_tree_support import ROOT, load, pt, tpt

rs = importlib.import_module("platform_rollouts_smoke")
ARGV = ["e2e", "--kubectl", "kubectl", "--kubeconfig", "kc", "--repo", str(ROOT)]
OWNED = {"metadata": {"ownerReferences": [{"name": rs.NAME}]}}
OTHER = {"metadata": {}, "status": {"phase": "Successful"}}


class Cluster:
    """A fake kubectl: the Rollout walks through ``phases``, one per read."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.statuses: list[Any] = [
            {},
            {"phase": "Healthy", "stableRS": "abc"},
            {"phase": "Progressing"},
            {"phase": "Degraded", "abort": True},
        ]
        self.runs: list[Any] = [{**OWNED, "status": {"phase": "Error"}}, OTHER]
        self.allowed = {item[1:]: item[0] for item in rs.ACCESS}
        self.now = 0.0

    def runner(self, argv: list[str], **kwargs: Any) -> Any:
        text = kwargs["input_text"]
        joined = " ".join(argv)
        self.calls.append((joined, text or ""))
        return subprocess.CompletedProcess(argv, 0, self.answer(joined, text), "")

    def answer(self, joined: str, text: Any) -> str:
        if "SubjectAccessReview" in (text or ""):
            ask = json.loads(text)["spec"]["resourceAttributes"]
            key = (ask["verb"], ask["group"], ask["resource"], ask["namespace"])
            return json.dumps({"status": {"allowed": self.allowed[key]}})
        if f"get {rs.RUNS}" in joined:
            return json.dumps({"items": self.runs})
        if f"get {rs.ROLLOUTS}" in joined:
            status = self.statuses.pop(0) if len(self.statuses) > 1 else None
            return json.dumps({"status": status or self.statuses[0]})
        return "controller log line"

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def main(self) -> int:
        deps = rs.Deps(self.runner, self.sleep, lambda: self.now)
        return int(rs.main([*ARGV, "--timeout", "10"], deps))

    def has(self, needle: str) -> bool:
        return any(needle in call for call, _text in self.calls)


@pytest.fixture
def cluster() -> Cluster:
    return Cluster()


def test_smoke_passes_and_cleans_up(cluster: Cluster, capsys: Any) -> None:
    assert cluster.main() == 0
    out = capsys.readouterr().out
    assert "the first revision is Healthy" in out
    assert "the canary was aborted by its analysis" in out
    assert out.count("rollouts-smoke: access ") == len(rs.ACCESS)
    assert "delete --ignore-not-found" in cluster.calls[-1][0]


def test_manifests_fit_the_restricted_test_namespace() -> None:
    image = tpt._probe_image(ROOT)
    items = rs.manifests(image)
    assert {item["metadata"]["namespace"] for item in items} == {rs.NAMESPACE}
    rollout = items[-1]
    pod = rollout["spec"]["template"]["spec"]
    assert pod["containers"][0]["image"] == image
    assert pod["priorityClassName"] == "vilna-test"
    services = {item["metadata"]["name"] for item in items if item["kind"] == "Service"}
    canary = rollout["spec"]["strategy"]["canary"]
    assert services == {canary["stableService"], canary["canaryService"]}


def test_smoke_uses_the_namespace_of_the_local_controller() -> None:
    values = load(ROOT, "platform/addons/argo-rollouts/values-local.yaml")
    assert values["enabled"] is True
    assert values["serviceNamespace"] == rs.NAMESPACE


def test_an_unhealthy_rollout_fails_with_the_controller_log(
    cluster: Cluster, capsys: Any
) -> None:
    cluster.statuses = [{"phase": "Progressing", "message": "forbidden"}]
    assert cluster.main() == 1
    err = capsys.readouterr().err
    assert "controller log line" in err
    assert "phase=Progressing forbidden" in err
    assert cluster.has("delete --ignore-not-found")


@pytest.mark.parametrize("phases", [[], ["Successful"], ["Error", "Error"]])
def test_the_analysis_run_must_end_in_error(
    cluster: Cluster, phases: list[str], capsys: Any
) -> None:
    cluster.runs = [{**OWNED, "status": {"phase": phase}} for phase in phases]
    assert cluster.main() == 1
    assert "expected one AnalysisRun in phase Error" in capsys.readouterr().err


@pytest.mark.parametrize("key", [item[1:] for item in rs.ACCESS])
def test_any_other_access_fails_before_the_rollout(
    cluster: Cluster, key: tuple[str, ...], capsys: Any
) -> None:
    cluster.allowed[key] = not cluster.allowed[key]
    assert cluster.main() == 1
    assert f"may {key[0]} {key[2]} in {key[3]}" in capsys.readouterr().err
    assert not cluster.has("patch")


def test_tool_errors_exit_3(cluster: Cluster, capsys: Any) -> None:
    def broken(argv: list[str], **_kwargs: Any) -> Any:
        raise pt.ToolError("kubectl is missing")

    assert rs.main(ARGV, rs.Deps(broken)) == 3
    assert "kubectl is missing" in capsys.readouterr().err
