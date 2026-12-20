"""Orchestration and CLI of the k3d edge harness (H-3, H1, H8)."""

from __future__ import annotations

import json
import os
import runpy
import signal
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import _k8s_edge_spike_cluster as cluster_module  # noqa: E402
import _k8s_edge_spike_run as run_module  # noqa: E402
import k8s_edge_spike  # noqa: E402
from _k8s_edge_spike_pins import RUNTIME_REDACTED  # noqa: E402
from _k8s_edge_spike_report import CriterionResult  # noqa: E402
from _k8s_edge_spike_runner import (  # noqa: E402
    RunInterrupted,
    SignalGuard,
    SubprocessRunner,
    validate_argv,
)
from _k8s_edge_spike_verdicts import FAIL, INCONCLUSIVE, PASS  # noqa: E402
from edge_spike_fakes import (  # noqa: E402
    K3D_BINARY,
    NODE_IP,
    TRAEFIK_IMAGE_ID,
    Clock,
    ClusterSim,
    FakeRunner,
    fake_fetch,
    fake_pins,
    has,
    http,
    ok,
    shared_certs,
)


def harness_root(tmp_path: Path) -> Path:
    """A harness tree whose versions.json matches the fake downloads."""
    source = k8s_edge_spike.HARNESS_ROOT
    root = tmp_path / "edge-spike"
    (root / "manifests").mkdir(parents=True)
    (root / "values").mkdir(parents=True)
    for subdir in ("manifests", "values"):
        for path in source.joinpath(subdir).rglob("*.yaml"):
            target = root / path.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    (root / "versions.json").write_text(json.dumps(fake_pins()), encoding="utf-8")
    return root


class NoSignals:
    """Signal control that installs nothing (most tests)."""

    def __init__(self) -> None:
        self.ignored = False

    def __enter__(self) -> NoSignals:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def ignore(self) -> None:
        self.ignored = True


class World:
    """Fake dependencies around one ClusterSim."""

    def __init__(self, tmp_path: Path, *, existing: bool = False, signals=None) -> None:
        self.sim = ClusterSim(shared_certs(), existing=existing)
        self.runners: list[FakeRunner] = []
        binary = tmp_path / "k3d"
        binary.write_bytes(K3D_BINARY)
        clock = Clock()
        self.deps = run_module.Dependencies(
            make_runner=self.make_runner,
            fetch=fake_fetch(fake_pins()),
            which=lambda name: str(binary),
            sleep=clock.sleep,
            clock=clock,
            signals=signals or NoSignals,
            certs=shared_certs,
        )

    def make_runner(self, target):
        assert target.kubeconfig.name == "kubeconfig"
        self.target = target
        runner = FakeRunner(self.sim)
        self.runners.append(runner)
        return runner

    def k3d_calls(self) -> list[list[str]]:
        return [argv[1:3] for argv in self.runners[0].argvs() if argv[0] == "k3d"]


def options(tmp_path: Path, **changes) -> run_module.RunOptions:
    values = {
        "root": harness_root(tmp_path),
        "report_dir": tmp_path / "report",
        "replace": False,
        "keep_cluster": False,
        "metadata": {"commit_sha": "abc"},
    }
    values.update(changes)
    return run_module.RunOptions(**values)


def statuses(document) -> dict[str, str]:
    return {row["id"]: row["status"] for row in document["criteria"]}


def test_full_run_passes_writes_report_and_deletes_cluster(tmp_path):
    world = World(tmp_path)
    document, code = run_module.execute(options(tmp_path), world.deps)
    assert code == 0 and document["edge_verdict"] == "pass"
    result = statuses(document)
    assert result["H1"] == PASS and result["H8"] == PASS and result["H5b"] == "FINDING"
    assert world.k3d_calls()[-1] == ["cluster", "delete"]
    assert (tmp_path / "report" / "report.json").is_file()
    markdown = (tmp_path / "report" / "report.md").read_text(encoding="utf-8")
    assert (
        "**Edge verdict: pass**" in markdown and "cloudflared is emulated" in markdown
    )
    assert document["image_digests"] == {
        "docker.io/traefik/whoami:v1.12.0": "sha256:abc",
        TRAEFIK_IMAGE_ID: TRAEFIK_IMAGE_ID,
    }
    assert document["metadata"]["commit_sha"] == "abc"
    assert "PRIVATE KEY" not in json.dumps(document) + markdown
    h1 = document["criteria"][0]
    assert h1["findings"] == [] and "kubectl: v1.32.13" in h1["evidence"]
    assert any(line.startswith("https: ") for line in h1["evidence"])


def test_every_argv_of_a_full_run_passes_the_runner_allowlist(tmp_path):
    world = World(tmp_path)
    world.sim.overrides.append(
        (lambda argv: argv.count("--values") > 1, (1, "", "invalid"))
    )
    run_module.execute(options(tmp_path, replace=True), world.deps)
    (tmp_path / "second").mkdir()
    full = World(tmp_path / "second", existing=True)
    run_module.execute(options(tmp_path / "second", replace=True), full.deps)
    for each in (world, full):
        for argv in each.runners[0].argvs():
            validate_argv(argv, each.target)


def test_existing_cluster_without_replace_fails_and_is_not_deleted(tmp_path):
    world = World(tmp_path, existing=True)
    document, code = run_module.execute(options(tmp_path), world.deps)
    assert code == 1 and statuses(document)["H1"] == FAIL
    assert ["cluster", "delete"] not in world.k3d_calls()
    assert world.sim.existing
    evidence = " ".join(document["criteria"][0]["evidence"])
    assert "ClusterExists" in evidence and "nothing deleted" in evidence
    assert document["edge_verdict"] == "inconclusive"


def test_existing_cluster_with_replace_is_recreated(tmp_path):
    world = World(tmp_path, existing=True)
    _document, code = run_module.execute(options(tmp_path, replace=True), world.deps)
    assert code == 0
    assert world.k3d_calls()[2:4] == [["cluster", "delete"], ["cluster", "create"]]


def test_install_failure_still_deletes_the_cluster(tmp_path):
    world = World(tmp_path)
    world.sim.overrides.append((has("upgrade"), (1, "", "chart failed")))
    document, code = run_module.execute(options(tmp_path), world.deps)
    assert code == 1 and statuses(document)["H1"] == FAIL
    assert world.k3d_calls()[-1] == ["cluster", "delete"]
    assert statuses(document)["H2"] == INCONCLUSIVE


def test_image_digest_mismatch_fails_h1_with_a_named_finding(tmp_path):
    world = World(tmp_path)
    pods = {
        "items": [
            {
                "metadata": {"uid": "u1"},
                "spec": {"containers": [{"name": "traefik", "ports": []}]},
                "status": {
                    "phase": "Running",
                    "containerStatuses": [
                        {"restartCount": 0, "imageID": "docker.io/traefik:v3.8.3"}
                    ],
                },
            }
        ]
    }
    world.sim.overrides.insert(
        0,
        (has("pods", "-l", cluster_module.EDGE_SELECTOR), (0, json.dumps(pods), "")),
    )
    document, code = run_module.execute(options(tmp_path), world.deps)
    assert code == 1 and statuses(document)["H1"] == FAIL
    assert "image digest differs from pin" in " ".join(
        document["criteria"][0]["evidence"]
    )


def test_keep_cluster_and_failed_delete(tmp_path):
    world = World(tmp_path)
    document, code = run_module.execute(
        options(tmp_path, keep_cluster=True), world.deps
    )
    assert code == 0 and ["cluster", "delete"] not in world.k3d_calls()
    assert "kept by --keep-cluster" in " ".join(document["criteria"][0]["evidence"])
    (tmp_path / "second").mkdir()
    failing = World(tmp_path / "second")
    failing.sim.delete_ok = False
    document, code = run_module.execute(options(tmp_path / "second"), failing.deps)
    assert code == 1 and "cluster delete FAILED" in " ".join(
        document["criteria"][0]["evidence"]
    )


def test_sigterm_during_a_phase_cleans_up_and_reports(tmp_path):
    world = World(tmp_path, signals=SignalGuard)

    def terminate(_argv, _input):
        os.kill(os.getpid(), signal.SIGTERM)
        return 0, "", ""

    world.sim.overrides.append((has("50-networkpolicy.yaml"), terminate))
    world.sim.overrides.append(
        (lambda argv: "exec" in argv and "other" in argv, terminate)
    )
    previous = signal.getsignal(signal.SIGTERM)
    document, code = run_module.execute(options(tmp_path), world.deps)
    assert code == 128 + signal.SIGTERM
    assert world.k3d_calls()[-1] == ["cluster", "delete"]
    assert statuses(document)["H1"] == FAIL and statuses(document)["H6"] == PASS
    assert "interrupted by signal" in " ".join(document["criteria"][0]["evidence"])
    assert signal.getsignal(signal.SIGTERM) == previous


def test_interrupt_during_create_still_deletes_the_half_created_cluster(tmp_path):
    world = World(tmp_path, signals=SignalGuard)

    def interrupted_create(_argv, _input):
        os.kill(os.getpid(), signal.SIGINT)  # Ctrl-C while k3d creates
        return 0, "", ""

    world.sim.overrides.append((has("create"), interrupted_create))
    document, code = run_module.execute(options(tmp_path), world.deps)
    assert code == 128 + signal.SIGINT
    assert world.k3d_calls()[-2:] == [["cluster", "create"], ["cluster", "delete"]]
    assert "cleanup: cluster deleted" in document["criteria"][0]["evidence"]


def test_failed_create_is_cleaned_up_or_reported_as_absent(tmp_path):
    world = World(tmp_path)
    world.sim.overrides.append((has("create"), (1, "", "port in use")))
    world.sim.delete_ok = False
    document, code = run_module.execute(options(tmp_path), world.deps)
    assert code == 1 and world.k3d_calls()[-2] == ["cluster", "delete"]
    evidence = " ".join(document["criteria"][0]["evidence"])
    assert "cleanup: no cluster left (delete found none)" in evidence


def test_second_signal_during_teardown_is_ignored(tmp_path):
    world = World(tmp_path, signals=SignalGuard)
    deletes = []

    def terminate(_argv, _input):
        os.kill(os.getpid(), signal.SIGTERM)
        return 0, "", ""

    def delete_with_signal(_argv, _input):
        os.kill(os.getpid(), signal.SIGTERM)  # second signal mid-teardown
        os.kill(os.getpid(), signal.SIGINT)
        deletes.append(True)
        world.sim.existing = False
        return 0, "", ""

    world.sim.overrides.append((has("50-networkpolicy.yaml"), terminate))
    world.sim.overrides.append(
        (lambda argv: "exec" in argv and "other" in argv, terminate)
    )
    world.sim.overrides.append((has("delete", "edge-spike"), delete_with_signal))
    previous = signal.getsignal(signal.SIGTERM)
    document, code = run_module.execute(options(tmp_path), world.deps)
    assert code == 128 + signal.SIGTERM and deletes == [True]
    assert "cleanup: cluster deleted" in document["criteria"][0]["evidence"]
    assert (tmp_path / "report" / "report.json").is_file()
    assert signal.getsignal(signal.SIGTERM) == previous


class LateSignals(NoSignals):
    """A signal lands while the first ignore() call is still switching."""

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def ignore(self) -> None:
        self.calls += 1
        if self.calls == 1:
            raise RunInterrupted(signal.SIGTERM)
        self.ignored = True


@pytest.mark.parametrize("fail_install", [False, True])
def test_signal_before_ignore_takes_effect_still_tears_down_and_reports(
    tmp_path, fail_install
):
    world = World(tmp_path, signals=LateSignals)
    if fail_install:
        world.sim.overrides.append((has("upgrade"), (1, "", "chart failed")))
    document, code = run_module.execute(options(tmp_path), world.deps)
    assert code == 128 + signal.SIGTERM
    assert world.k3d_calls()[-1] == ["cluster", "delete"]
    evidence = document["criteria"][0]["evidence"]
    assert "cleanup: cluster deleted" in evidence
    assert "interrupted by signal 15" in " ".join(evidence)
    assert (tmp_path / "report" / "report.json").is_file()


def test_record_interrupt_keeps_the_first_signal():
    state = run_module.RunState()
    run_module.record_interrupt(state, RunInterrupted(signal.SIGINT))
    run_module.record_interrupt(state, RunInterrupted(signal.SIGTERM))
    assert state.interrupted is not None and state.interrupted.signum == signal.SIGINT
    assert len(state.errors) == 2


def test_teardown_and_report_run_with_signals_ignored(tmp_path):
    world = World(tmp_path)
    guards = []

    def make_guard():
        guards.append(NoSignals())
        return guards[-1]

    deps = run_module.Dependencies(**{**world.deps.__dict__, "signals": make_guard})
    run_module.execute(options(tmp_path), deps)
    assert len(guards) == 1 and guards[0].ignored


def test_client_version_mismatch_is_a_finding_locally(tmp_path):
    world = World(tmp_path)
    world.sim.overrides.append(
        (
            has("version", "--client"),
            (0, '{"clientVersion": {"gitVersion": "v1.37.3"}}', ""),
        )
    )
    document, code = run_module.execute(options(tmp_path), world.deps)
    h1 = document["criteria"][0]
    assert code == 0 and h1["status"] == PASS
    assert h1["findings"] == [
        "client tool version differs from pin: kubectl v1.37.3 (pin v1.32.13)"
    ]


def test_strict_tools_mismatch_stops_before_cluster_creation(tmp_path):
    world = World(tmp_path)
    world.sim.overrides.append((has("version", "--short"), (0, "v4.3.2+gabc\n", "")))
    document, code = run_module.execute(
        options(tmp_path, strict_tools=True), world.deps
    )
    assert code == 2
    assert all(call[:2] != ["cluster", "create"] for call in world.k3d_calls())
    assert ["cluster", "delete"] not in world.k3d_calls()
    evidence = " ".join(document["criteria"][0]["evidence"])
    assert "ToolPinMismatch: client tool version differs from pin: helm" in evidence
    assert document["criteria"][0]["status"] == FAIL


def test_interrupt_after_phase_headers_folds_h4_inconclusive_not_pass(tmp_path):
    """The H4 completeness check runs after execute_cluster, on every path.

    An interrupted run that measured only H4 cases 1 to 3 (phase_headers)
    must not show H4 PASS: the missing case 4 and case 5 names fold
    INCONCLUSIVE in, even though every measured case was PASS.
    """
    world = World(tmp_path, signals=SignalGuard)

    def terminate(_argv, _input):
        os.kill(os.getpid(), signal.SIGTERM)
        return 0, "", ""

    def at_phase_netpol_start(argv):
        return (
            "exec" in argv and "other" in argv and "apps-stable" not in " ".join(argv)
        )

    world.sim.overrides.append((at_phase_netpol_start, terminate))
    document, code = run_module.execute(options(tmp_path), world.deps)
    assert code == 128 + signal.SIGTERM
    h4 = next(row for row in document["criteria"] if row["id"] == "H4")
    assert h4["status"] == INCONCLUSIVE
    evidence = " ".join(h4["evidence"])
    assert "forged with CF-Connecting-IP: PASS" in evidence
    assert "forged without CF-Connecting-IP: PASS" in evidence
    assert "forged alias headers: PASS" in evidence
    assert "missing case: forged CF-Connecting-IP from other" in evidence
    assert "missing case: forged after canary" in evidence


def test_a_failing_phase_is_inconclusive_and_the_run_continues(tmp_path):
    world = World(tmp_path)
    world.sim.overrides.append(
        (has("serverstransports.traefik.io"), (1, "", "forbidden"))
    )
    document, code = run_module.execute(options(tmp_path), world.deps)
    result = statuses(document)
    assert code == 0 and result["H7a"] == INCONCLUSIVE and result["H7b"] == INCONCLUSIVE
    assert result["H9"] == PASS


def test_h10_failure_does_not_erase_an_already_computed_h9_fail(tmp_path):
    world = World(tmp_path)
    world.sim.overrides.append(
        (
            lambda argv: any(f"{NODE_IP}:80" in item for item in argv),
            http("unexpected answer", 200),
        )
    )
    calls = {"n": 0}

    def fail_sixth_upgrade(argv, _input_text):
        calls["n"] += 1
        # 1: install, 2-3: H7a overlay then its revert, 4-5: H9 (base,
        # loadbalancer), 6: H10's first reset to base.
        if calls["n"] == 6:
            raise RuntimeError("apiserver unreachable")
        return world.sim.helm(list(argv[5:]))

    world.sim.overrides.append((has("upgrade"), fail_sixth_upgrade))
    document, code = run_module.execute(options(tmp_path), world.deps)
    result = statuses(document)
    assert code == 0
    assert result["H9"] == FAIL
    assert result["H10"] == INCONCLUSIVE
    h10_row = next(row for row in document["criteria"] if row["id"] == "H10")
    evidence = h10_row["evidence"]
    assert any("phase error: apiserver unreachable" in item for item in evidence)


def test_listener_errors_when_every_required_listener_is_accepted():
    conditions = [
        {"listener": "http", "type": "Accepted", "status": "True"},
        {"listener": "https", "type": "Accepted", "status": "True"},
        {"listener": "tls-passthrough", "type": "Accepted", "status": "True"},
        {"listener": "https", "type": "Programmed", "status": "True"},
    ]
    assert run_module.listener_errors(conditions) == []


def test_listener_errors_names_a_listener_that_is_not_accepted():
    conditions = [
        {"listener": "http", "type": "Accepted", "status": "True"},
        {"listener": "https", "type": "Accepted", "status": "False"},
        {"listener": "tls-passthrough", "type": "Accepted", "status": "True"},
    ]
    assert run_module.listener_errors(conditions) == ["listener https not Accepted"]


def test_listener_errors_names_a_listener_missing_entirely():
    conditions = [
        {"listener": "http", "type": "Accepted", "status": "True"},
        {"listener": "https", "type": "Accepted", "status": "True"},
    ]
    assert run_module.listener_errors(conditions) == [
        "listener tls-passthrough not Accepted"
    ]


def test_h1_fails_when_a_listener_is_not_accepted(tmp_path):
    world = World(tmp_path)
    gateway = {
        "status": {
            "listeners": [
                {
                    "name": "http",
                    "conditions": [{"type": "Accepted", "status": "True"}],
                },
                {
                    "name": "https",
                    "conditions": [{"type": "Accepted", "status": "False"}],
                },
                {
                    "name": "tls-passthrough",
                    "conditions": [{"type": "Accepted", "status": "True"}],
                },
            ]
        }
    }
    world.sim.overrides.append((has("gateway/edge"), ok(json.dumps(gateway))))
    document, code = run_module.execute(options(tmp_path), world.deps)
    assert code == 1 and statuses(document)["H1"] == FAIL
    assert document["edge_verdict"] == "inconclusive"
    assert "listener https not Accepted" in " ".join(
        document["criteria"][0]["evidence"]
    )


def test_describe_gateway_conditions_handles_a_missing_reason():
    lines = run_module.describe_gateway_conditions(
        [
            {"type": "Accepted", "status": "True", "reason": "Accepted"},
            {"type": "Programmed", "status": "True", "listener": "https"},
        ]
    )
    assert lines == ["gateway: Accepted=True (Accepted)", "https: Programmed=True"]


def test_run_phase_reraises_interrupts_and_merge_folds():
    results = {"H6": CriterionResult(PASS, ["a"], ["f"])}

    def interrupted(_h, _state):
        raise RunInterrupted(2)

    with pytest.raises(RunInterrupted):
        run_module.run_phase(None, None, results, ("H6",), interrupted)
    run_module.merge(results, {"H6": CriterionResult(INCONCLUSIVE, ["b"], ["f", "g"])})
    assert results["H6"] == CriterionResult(INCONCLUSIVE, ["a", "b"], ["f", "g"])


def test_exit_code_and_default_dependencies(tmp_path):
    state = run_module.RunState()
    state.results["H1"] = CriterionResult(PASS)
    assert run_module.exit_code(state) == 0
    state.interrupted = RunInterrupted(2)
    assert run_module.exit_code(state) == 130
    state.interrupted = None
    state.pin_mismatch = True
    assert run_module.exit_code(state) == 2
    deps = run_module.default_dependencies({"AWS_PROFILE": "x"})
    runner = deps.make_runner(run_module.KubeTarget(tmp_path / "kubeconfig"))
    assert isinstance(runner, SubprocessRunner)
    assert deps.signals is SignalGuard


# CLI


def test_cli_render_prints_and_writes(tmp_path, capsys):
    assert k8s_edge_spike.main(["render"], environ={}) == 0
    out = capsys.readouterr().out
    assert "60-rollout.yaml: 2 documents" in out
    assert "values/traefik-base.yaml: rendered" in out
    assert "values/overlays/loadbalancer.yaml: rendered" in out
    assert k8s_edge_spike.main(["render", "--output-dir", str(tmp_path / "out")]) == 0
    assert (tmp_path / "out" / "10-gateway.yaml").is_file()
    assert (tmp_path / "out" / "values" / "traefik-base.yaml").is_file()
    overlay_path = tmp_path / "out" / "values" / "overlays" / "proxy-protocol.yaml"
    assert RUNTIME_REDACTED in overlay_path.read_text(encoding="utf-8")


def test_cli_render_names_a_missing_pin(tmp_path, capsys):
    root = harness_root(tmp_path)
    pins = fake_pins()
    del pins["gatewayapi_plugin"]["sha256"]
    (root / "versions.json").write_text(json.dumps(pins), encoding="utf-8")
    assert k8s_edge_spike.main(["--root", str(root), "render"], environ={}) == 2
    assert "missing pin: gatewayapi_plugin.sha256" in capsys.readouterr().err


def test_cli_render_names_a_missing_traefik_pin(tmp_path, capsys):
    root = harness_root(tmp_path)
    pins = fake_pins()
    del pins["traefik"]["gateway_class"]
    (root / "versions.json").write_text(json.dumps(pins), encoding="utf-8")
    assert k8s_edge_spike.main(["--root", str(root), "render"], environ={}) == 2
    assert "missing pin: traefik.gateway_class" in capsys.readouterr().err


def test_cli_run_and_report(tmp_path, capsys):
    world = World(tmp_path)
    environ = {
        "GITHUB_SHA": "deadbeef",
        "GITHUB_SERVER_URL": "https://github.com",
        "GITHUB_REPOSITORY": "org/repo",
        "GITHUB_RUN_ID": "7",
    }
    root = harness_root(tmp_path)
    report = tmp_path / "report"
    argv = ["--root", str(root), "run", "--report-dir", str(report)]
    assert k8s_edge_spike.main(argv, environ=environ, deps=world.deps) == 0
    assert "edge verdict: pass" in capsys.readouterr().out
    saved = json.loads((report / "report.json").read_text(encoding="utf-8"))
    assert saved["metadata"]["commit_sha"] == "deadbeef"
    assert saved["metadata"]["run_url"] == "https://github.com/org/repo/actions/runs/7"
    assert k8s_edge_spike.main(["report", "--report-dir", str(report)], environ={}) == 0
    assert "edge verdict: pass" in capsys.readouterr().out
    assert (
        k8s_edge_spike.main(
            ["report", "--report-dir", str(tmp_path / "none")], environ={}
        )
        == 2
    )


def test_cli_report_refuses_while_the_marker_exists(tmp_path, capsys):
    world = World(tmp_path)
    root = harness_root(tmp_path)
    report = tmp_path / "report"
    argv = ["--root", str(root), "run", "--report-dir", str(report)]
    assert k8s_edge_spike.main(argv, environ={}, deps=world.deps) == 0
    capsys.readouterr()
    (report / "report.incomplete").touch()
    assert k8s_edge_spike.main(["report", "--report-dir", str(report)], environ={}) == 2
    assert "report.incomplete" in capsys.readouterr().err


def fake_git(head, status):
    def git(args):
        if args[0] == "status":
            assert args == k8s_edge_spike.DIRTY_STATUS
        return head if args[0] == "rev-parse" else status

    return git


def test_run_metadata_commit_sha_and_dirty_flag():
    clean = fake_git("abc123\n", "")
    assert k8s_edge_spike.run_metadata({}, None, clean) == {
        "commit_sha": "abc123",
        "dirty": False,
    }
    dirty = fake_git("abc123\n", " M Makefile\n")
    assert k8s_edge_spike.run_metadata({"GITHUB_SHA": "x"}, "y", dirty) == {
        "commit_sha": "y",
        "dirty": True,
    }
    assert (
        k8s_edge_spike.run_metadata({"GITHUB_SHA": "x"}, None, dirty)["commit_sha"]
        == "x"
    )
    no_git = fake_git(None, None)
    assert k8s_edge_spike.run_metadata({}, None, no_git) == {
        "commit_sha": "unknown",
        "dirty": None,
    }


def test_run_git_runs_only_git_without_a_shell(monkeypatch):
    seen = {}

    def fake_run(argv, **kwargs):
        seen.update(kwargs, argv=argv)
        return subprocess.CompletedProcess(argv, 0, " M x\n", "")

    monkeypatch.setattr(k8s_edge_spike.subprocess, "run", fake_run)
    environ = {"PATH": "/bin", "HOME": "/h", "GIT_DIR": "/x", "AWS_PROFILE": "p"}
    assert k8s_edge_spike.run_git(["status", "--porcelain"], environ) == " M x\n"
    assert seen["argv"] == ["git", "--no-optional-locks", "status", "--porcelain"]
    assert seen["shell"] is False and seen["cwd"] == k8s_edge_spike.REPO_ROOT
    assert seen["env"] == {"PATH": "/bin", "HOME": "/h"}
    monkeypatch.setenv("GIT_INDEX_FILE", "/tmp/other-index")
    k8s_edge_spike.run_git(["rev-parse", "HEAD"])
    assert "GIT_INDEX_FILE" not in seen["env"] and "PATH" in seen["env"]

    def failing(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 128, "", "not a repo")

    monkeypatch.setattr(k8s_edge_spike.subprocess, "run", failing)
    assert k8s_edge_spike.run_git(["rev-parse", "HEAD"]) is None

    def missing(argv, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(k8s_edge_spike.subprocess, "run", missing)
    assert k8s_edge_spike.run_git(["rev-parse", "HEAD"]) is None


def test_real_git_reports_the_checkout_head():
    head = k8s_edge_spike.run_git(["rev-parse", "HEAD"])
    assert head is not None and len(head.strip()) == 40
    assert k8s_edge_spike.run_git(list(k8s_edge_spike.DIRTY_STATUS)) is not None


def test_dirty_status_ignores_untracked_files_and_non_harness_paths():
    status = k8s_edge_spike.DIRTY_STATUS
    assert status[:3] == ["status", "--porcelain", "--untracked-files=all"]
    paths = status[status.index("--") + 1 :]
    assert "scripts" in paths and "tests/k3d" in paths and "uv.lock" in paths
    assert ".github/workflows/k8s-edge-spike.yml" in paths and "." not in paths


def test_cli_uses_default_dependencies_when_none_are_given(tmp_path, monkeypatch):
    captured = {}

    def fake_execute(run_options, deps):
        captured["deps"] = deps
        return {"edge_verdict": "inconclusive"}, 1

    monkeypatch.setattr(k8s_edge_spike, "execute", fake_execute)
    assert k8s_edge_spike.main(["run", "--report-dir", str(tmp_path)], environ={}) == 1
    assert isinstance(captured["deps"], run_module.Dependencies)


def test_cli_reads_strict_tools_from_the_environment(tmp_path, monkeypatch):
    seen = []

    def fake_execute(run_options, deps):
        seen.append(run_options.strict_tools)
        return {"edge_verdict": "inconclusive"}, 2

    monkeypatch.setattr(k8s_edge_spike, "execute", fake_execute)
    argv = ["run", "--report-dir", str(tmp_path)]
    assert k8s_edge_spike.main(argv, environ={"EDGE_SPIKE_STRICT_TOOLS": "1"}) == 2
    assert k8s_edge_spike.main(argv, environ={"EDGE_SPIKE_STRICT_TOOLS": "0"}) == 2
    assert seen == [True, False]


def test_module_entrypoint(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["k8s_edge_spike.py", "render"])
    with pytest.raises(SystemExit) as raised:
        runpy.run_path(str(SCRIPTS / "k8s_edge_spike.py"), run_name="__main__")
    assert raised.value.code == 0
    assert "documents" in capsys.readouterr().out
