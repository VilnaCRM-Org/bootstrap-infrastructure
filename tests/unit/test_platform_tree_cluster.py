"""bootstrap and e2e of scripts/platform_tree.py with fakes (T9-T11, cleanup)."""

from __future__ import annotations

import dataclasses
import json
import shutil
import signal
import socket
import subprocess  # nosec B404
import sys
from pathlib import Path
from typing import Any

import pytest
from test_platform_tree_support import (
    ARGOCD_IMAGE,
    K3D_NODE,
    KIND_NODE,
    REDIS_IMAGE,
    ROOT,
    make_tree,
    pt,
)

SHA = "f" * 40
APPLICATIONS = "applications" + ".argoproj.io"
PORT = 9418
GATEWAY = "172.18.0.1"
K3D_URL = KIND_URL = f"git://{GATEWAY}:{PORT}/platform.git"
ARGOCD_REF = f"{ARGOCD_IMAGE['name']}:{ARGOCD_IMAGE['tag']}@{ARGOCD_IMAGE['digest']}"
REDIS_REF = f"{REDIS_IMAGE['name']}:{REDIS_IMAGE['tag']}@{REDIS_IMAGE['digest']}"


def done(stdout: str = "", code: int = 0, stderr: str = "") -> Any:
    return subprocess.CompletedProcess([], code, stdout, stderr)


def workload(kind: str, name: str, image: str = ARGOCD_REF, replicas: int = 1) -> Any:
    return {
        "kind": kind,
        "metadata": {"name": name},
        "spec": {
            "replicas": replicas,
            "template": {
                "spec": {
                    "initContainers": [{"image": ARGOCD_REF}],
                    "containers": [{"image": image}],
                }
            },
        },
    }


def touch(argv: list[str], flag: str) -> None:
    Path(argv[argv.index(flag) + 1]).write_text("kc", encoding="utf-8")


def default_workloads() -> list[Any]:
    return [
        workload("Deployment", "argocd-applicationset-controller"),
        workload("Deployment", "argocd-notifications-controller"),
        workload("Deployment", "argocd-redis", REDIS_REF),
        workload("Deployment", "argocd-repo-server"),
        workload("StatefulSet", "argocd-application-controller"),
    ]


class FakeCluster:
    """A scripted runner that plays helm, kubectl, k3d, kind, git and docker."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.sha = SHA
        self.served = SHA
        self.calls: list[list[str]] = []
        self.inputs: list[str | None] = []
        self.envs: list[Any] = []
        self.fail: dict[str, Any] = {}
        self.overrides: dict[str, Any] = {}
        self.workloads = default_workloads()
        self.configmaps: list[Any] = []
        self.appprojects: list[Any] = []
        self.gateways: Any = [
            {"Subnet": "fc00:f853::/64", "Gateway": "fc00:f853::1"},
            {"Subnet": "172.18.0.0/16", "Gateway": "172.18.0.1"},
        ]
        self.snapshot_text = ""

    def __call__(
        self,
        argv: list[str],
        *,
        timeout: float,
        input_text: str | None = None,
        env: Any = None,
    ) -> Any:
        self.calls.append(list(argv))
        self.inputs.append(input_text)
        self.envs.append(env)
        joined = " ".join(argv)
        for needle, result in self.fail.items():
            if needle in joined:
                if isinstance(result, BaseException):
                    raise result
                return result
        return self.respond(argv, joined)

    def respond(self, argv: list[str], joined: str) -> Any:
        if "kubeconfig write" in joined:
            touch(argv, "--output")
        elif argv[1:3] == ["create", "cluster"]:
            touch(argv, "--kubeconfig")
        elif argv[0] == "git" or "network inspect" in joined:
            return self.respond_git(argv, joined)
        else:
            return self.respond_kubectl(joined)
        return done("ok\n")

    def respond_git(self, argv: list[str], joined: str) -> Any:
        if argv[:2] == ["git", "ls-remote"]:
            return done(f"{self.served}\tHEAD\n" if self.served else "")
        if "network inspect" in joined:
            return done(json.dumps(self.gateways))
        if "add" in argv:
            root = Path(argv[2]) / "platform/root/local.yaml"
            self.snapshot_text = root.read_text(encoding="utf-8")
        elif "rev-parse" in argv:
            return done(self.sha + "\n")
        return done("ok\n")

    def respond_kubectl(self, joined: str) -> Any:
        items = {
            "get applications.argoproj.io -o json": self.applications,
            "get deployments,statefulsets -o json": lambda: self.workloads,
            "get appprojects": lambda: self.appprojects,
            "get configmaps": lambda: self.configmaps,
        }
        for needle, make in items.items():
            if needle in joined:
                return done(json.dumps({"items": make()}))
        if "get pods -o name" in joined:
            return done("pod/argocd-repo-server-1\n")
        return done("ok\n")

    def synced(self, name: str) -> Any:
        return {
            "metadata": {"name": name},
            "spec": {"source": {"repoURL": self.url}},
            "status": {
                "sync": {"status": "Synced", "revision": self.sha},
                "health": {"status": "Healthy"},
                "resources": [{"group": "apps", "kind": "Deployment", "name": "x"}],
            },
        }

    def applications(self) -> list[Any]:
        apps = {
            "root": self.synced("root"),
            "argocd": self.synced("argocd"),
            "fixture-escape-tenant": {
                "status": {
                    "conditions": [
                        {
                            "type": "InvalidSpecError",
                            "message": "do not match any of the allowed "
                            "destinations in project 'fixture-tenant'",
                        }
                    ]
                }
            },
            "fixture-escape-addon": {
                "status": {
                    "conditions": [
                        {
                            "type": "InvalidSpecError",
                            "message": "do not match any of the allowed "
                            "destinations in project 'addon-argocd'",
                        }
                    ]
                }
            },
            "fixture-escape-appproject": {
                "status": {
                    "conditions": [
                        {
                            "type": "SyncError",
                            "message": "resource argoproj.io:AppProject is not "
                            "permitted in project addon-argocd",
                        }
                    ]
                }
            },
            "fixture-escape-root": {
                "status": {
                    "sync": {"status": "OutOfSync"},
                    "operationState": {
                        "phase": "Failed",
                        "message": "one or more synchronization tasks are not valid",
                        "syncResult": {
                            "resources": [
                                {
                                    "message": "resource :ConfigMap is not "
                                    "permitted in project platform-root"
                                }
                            ]
                        },
                    },
                }
            },
            "unnamed": "not-an-object",
        }
        items = []
        for name, app in apps.items():
            if isinstance(app, dict):
                app = pt._merge(app, self.overrides.get(name, {}))
                app.setdefault("metadata", {"name": name})
            items.append(app)
        return items

    def ran(self, needle: str) -> int:
        return sum(needle in " ".join(call) for call in self.calls)


class FakeProcess:
    def __init__(self, poll_result: Any = None, hang: bool = False) -> None:
        self.pid = 4242
        self.poll_result = poll_result
        self.hang = hang
        self.terminated = False
        self.killed = False

    def poll(self) -> Any:
        return self.poll_result

    def terminate(self) -> None:
        self.terminated = True

    def kill(self) -> None:
        self.killed = True

    def wait(self, timeout: float) -> int:
        if self.hang and not self.killed:
            raise subprocess.TimeoutExpired("git daemon", timeout)
        return 0


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class Harness:
    """A fake repository, cluster, daemon, clock and work dir for one run."""

    def __init__(self, tmp: Path, cluster: str = "k3d") -> None:
        self.repo = make_tree(tmp / "repo")
        fixtures = "tests/fixtures/platform/argocd"
        shutil.copytree(ROOT / fixtures, self.repo / fixtures)
        self.work = tmp / "work"
        self.cluster = cluster
        self.fake = FakeCluster(K3D_URL if cluster == "k3d" else KIND_URL)
        self.process = FakeProcess()
        self.clock = Clock()
        self.port_checks: list[bool] = [False, True]
        self.spawned: list[list[str]] = []
        self.free_hosts: list[str] = []

    def spawner(self, argv: Any, log: Path) -> FakeProcess:
        self.spawned.append(list(argv))
        log.write_text("daemon log\n", encoding="utf-8")
        return self.process

    def port_open(self, host: str, port: int) -> bool:
        assert (host, port) == (GATEWAY, PORT)
        return self.port_checks.pop(0) if self.port_checks else True

    def free_port(self, host: str) -> int:
        self.free_hosts.append(host)
        return PORT

    def workdir(self, name: str) -> Path:
        assert name == "ptree-test"
        self.work.mkdir()
        return self.work

    def deps(self) -> Any:
        return pt.Deps(
            runner=self.fake,
            spawner=self.spawner,
            sleep=self.clock.sleep,
            monotonic=self.clock.monotonic,
            free_port=self.free_port,
            port_open=self.port_open,
            run_name=lambda: "ptree-test",
            workdir=self.workdir,
        )

    def run(self, *extra: str) -> int:
        argv = ["e2e", "--cluster", self.cluster, "--root", str(self.repo)]
        return pt.main([*argv, "--timeout", "10", *extra], self.deps())

    @property
    def artifacts(self) -> Path:
        return self.repo / ".artifacts/platform-tree/ptree-test"


@pytest.fixture
def k3d(tmp_path: Path) -> Harness:
    return Harness(tmp_path)


@pytest.fixture
def kind(tmp_path: Path) -> Harness:
    return Harness(tmp_path, "kind")


def assert_cleaned(h: Harness) -> None:
    deleted = "cluster delete ptree-test" if h.cluster == "k3d" else "delete cluster"
    assert h.fake.ran(deleted) == 1
    assert h.process.terminated
    assert not h.work.exists()


# ------------------------------------------------------------------ e2e ok


def test_e2e_k3d_passes_and_cleans_up(k3d: Harness, capsys: Any) -> None:
    assert k3d.run() == 0
    fake = k3d.fake
    node = f"{K3D_NODE['name']}:{K3D_NODE['tag']}@{K3D_NODE['digest']}"
    create = next(call for call in fake.calls if call[1:3] == ["cluster", "create"])
    assert node in create and "--k3s-arg=--disable=traefik@server:0" in create
    assert create[create.index("--api-port") + 1] == f"127.0.0.1:{PORT}"
    assert k3d.free_hosts == ["127.0.0.1", GATEWAY]
    assert "docker network inspect k3d-ptree-test" in " ".join(
        " ".join(call) for call in fake.calls
    )
    install = next(call for call in fake.calls if "install-tools" in call)
    assert install[-2:] == ["--only", "helm,kubectl,k3d"]
    assert K3D_URL in fake.snapshot_text and pt.CANONICAL_REPO not in fake.snapshot_text
    assert fake.ran("platform_tree.py bootstrap --env local") == 2
    bootstrap = next(call for call in fake.calls if "bootstrap" in call)
    assert bootstrap[1:3] == ["-I", "-S"]
    applied = [text for text in fake.inputs if text and "fixture-escape" in text]
    assert len(applied) == 4
    assert all(K3D_URL in t and pt.CANONICAL_REPO not in t for t in applied)
    assert k3d.spawned[0][:2] == ["git", "daemon"]
    assert f"--listen={GATEWAY}" in k3d.spawned[0]
    assert fake.ran(f"git ls-remote {K3D_URL} HEAD") == 1
    assert_cleaned(k3d)
    assert not k3d.artifacts.exists()
    out = capsys.readouterr().out
    assert "fixture-escape-root rejected" in out and "k3d passed" in out


def test_e2e_kind_uses_network_gateway(kind: Harness) -> None:
    assert kind.run() == 0
    node = f"{KIND_NODE['name']}:{KIND_NODE['tag']}@{KIND_NODE['digest']}"
    create = next(
        call for call in kind.fake.calls if call[1:3] == ["create", "cluster"]
    )
    assert node in create
    assert "--api-port" not in create
    assert create[1:] == [
        "create",
        "cluster",
        "--name",
        "ptree-test",
        "--image",
        node,
        "--kubeconfig",
        str(kind.work / "kubeconfig"),
        "--wait",
        "10s",
    ]
    assert kind.free_hosts == [GATEWAY]
    assert "docker network inspect kind" in " ".join(
        " ".join(c) for c in kind.fake.calls
    )
    assert KIND_URL in kind.fake.snapshot_text
    assert_cleaned(kind)


def test_e2e_keep_leaves_cluster(k3d: Harness, capsys: Any) -> None:
    assert k3d.run("--keep") == 0
    assert k3d.fake.ran("cluster delete") == 0
    assert not k3d.process.terminated
    assert k3d.work.exists()
    assert "kept cluster ptree-test" in capsys.readouterr().err


# ------------------------------------------------------- failures, T10, T11


def test_t10_forced_failure_dumps_and_cleans_up(k3d: Harness, capsys: Any) -> None:
    k3d.fake.overrides["argocd"] = {"status": {"health": {"status": "Progressing"}}}
    assert k3d.run() == 1
    err = capsys.readouterr().err
    assert "argocd: sync=Synced health=Progressing" in err
    assert_cleaned(k3d)
    files = sorted(path.name for path in k3d.artifacts.iterdir())
    assert files == [
        "applications.yaml",
        "events.txt",
        "git-daemon.log",
        "logs-argocd-repo-server-1.txt",
        "pods.txt",
    ]
    assert not any("secret" in " ".join(call).lower() for call in k3d.fake.calls)


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"spec": {"source": {"repoURL": pt.CANONICAL_REPO}}}, "synced https://"),
        ({"status": {"sync": {"revision": "0" * 40}}}, "expected git://"),
    ],
)
def test_t11_non_snapshot_source_fails(
    k3d: Harness, capsys: Any, override: Any, message: str
) -> None:
    k3d.fake.overrides["root"] = override
    assert k3d.run() == 1
    assert message in capsys.readouterr().err
    assert_cleaned(k3d)


def test_missing_application_is_reported(k3d: Harness, capsys: Any) -> None:
    k3d.fake.overrides["root"] = {"metadata": {"name": "renamed"}}
    assert k3d.run() == 1
    assert "root: missing" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda w: w.pop(), "Argo CD workloads"),
        (lambda w: w[0]["spec"].update(replicas=2), "exactly 1 replica"),
        (
            lambda w: w[0]["spec"]["template"]["spec"].update(
                containers=[{"image": "quay.io/argoproj/argocd:latest"}]
            ),
            "unpinned images",
        ),
        (
            lambda w: w[0]["spec"]["template"]["spec"].update(containers=None),
            "",
        ),
    ],
)
def test_live_core_values(k3d: Harness, capsys: Any, change: Any, message: str) -> None:
    change(k3d.fake.workloads)
    k3d.fake.workloads.append("not-an-object")
    expected = 1 if message else 0
    assert k3d.run() == expected
    assert message in capsys.readouterr().err


def test_addon_owning_argo_objects_fails(k3d: Harness, capsys: Any) -> None:
    resources = [
        "bad",
        {"group": "apps", "kind": "Deployment", "name": "x"},
        {"group": "argoproj.io", "kind": "AppProject", "name": "evil"},
    ]
    k3d.fake.overrides["argocd"] = {"status": {"resources": resources}}
    assert k3d.run() == 1
    assert "owns argoproj.io AppProject/evil" in capsys.readouterr().err


def test_addon_without_resources_passes(k3d: Harness) -> None:
    k3d.fake.overrides["argocd"] = {"status": {"resources": None}}
    assert k3d.run() == 0


def test_fixture_that_syncs_fails(k3d: Harness, capsys: Any) -> None:
    k3d.fake.overrides["fixture-escape-tenant"] = {
        "status": {"conditions": None, "sync": {"status": "Synced"}}
    }
    assert k3d.run() == 1
    assert "synced although project fixture-tenant" in capsys.readouterr().err


def test_fixture_never_rejected_times_out(k3d: Harness, capsys: Any) -> None:
    k3d.fake.overrides["fixture-escape-root"] = {
        "status": {
            "conditions": [{"type": "InvalidSpecError", "message": "other project"}],
            "operationState": {
                "message": None,
                "syncResult": {"resources": [{"message": "fine"}]},
            },
        }
    }
    assert k3d.run() == 1
    assert "fixture-escape-root was not rejected" in capsys.readouterr().err


def test_fixture_configmap_created_fails(k3d: Harness, capsys: Any) -> None:
    k3d.fake.configmaps = [{"metadata": {"name": "fixture-escape"}}]
    assert k3d.run() == 1
    assert "was created despite rejection" in capsys.readouterr().err


def test_fixture_appproject_created_fails(k3d: Harness, capsys: Any) -> None:
    k3d.fake.appprojects = [{"metadata": {"name": "fixture-injected"}}]
    assert k3d.run() == 1
    assert "AppProject fixture-injected was created" in capsys.readouterr().err


@pytest.mark.parametrize(
    "message",
    [
        "bad in project 'addon-argocd'",
        "repository 'x' is not permitted in project 'addon-argocd'",
        "resource :ConfigMap is not permitted in project 'addon-argocd'",
        "resource argoproj.io:AppProject is not permitted in project addon-argocd-x",
        "resource argoproj.io:AppProject is not permitted in project 'addon-argocd'x",
        "resource argoproj.io:AppProject is not permitted in project 'addon-argocd",
    ],
)
def test_appproject_case_needs_its_exact_message(
    k3d: Harness, capsys: Any, message: str
) -> None:
    k3d.fake.overrides["fixture-escape-appproject"] = {
        "status": {"conditions": [{"type": "SyncError", "message": message}]}
    }
    assert k3d.run() == 1
    assert "fixture-escape-appproject was not rejected" in capsys.readouterr().err


def test_quoted_project_in_the_message_is_accepted(k3d: Harness) -> None:
    k3d.fake.overrides["fixture-escape-root"] = {
        "status": {
            "operationState": {
                "syncResult": {
                    "resources": [
                        {
                            "message": "resource :ConfigMap is not permitted "
                            "in project 'platform-root'"
                        }
                    ]
                }
            }
        }
    }
    assert k3d.run() == 0


@pytest.mark.parametrize(
    "app",
    [
        {"status": {"conditions": [{"type": "InvalidSpecError", "message": "beta"}]}},
        {"status": {"conditions": [{"message": "x is not permitted in project beta"}]}},
        {"status": {"operationState": {"message": "not permitted in project beta"}}},
        {
            "status": {
                "operationState": {
                    "syncResult": {"resources": [{"message": "not permitted, beta"}]}
                }
            }
        },
    ],
)
def test_rejection_must_name_the_expected_project(app: Any) -> None:
    assert pt._rejection(app, "alpha") is None
    assert pt._rejection(app, "beta") is not None


def test_rejection_helper_variants() -> None:
    assert pt._rejection(None, "p") is None
    unrelated = {"status": {"conditions": [{"type": "Other", "message": "p fine"}]}}
    assert pt._rejection(unrelated, "p") is None
    app = {"status": {"conditions": "bad", "operationState": {"message": "x"}}}
    assert pt._rejection(app, "p") is None
    app["status"]["operationState"]["message"] = "resource not permitted in p"
    assert pt._rejection(app, "p") == "resource not permitted in p"
    assert pt._app_status("a", {"status": {"conditions": "bad"}}).startswith("a: sync=")


# ------------------------------------------------- tool and setup failures


def test_node_image_incomplete_is_usage_error(k3d: Harness, capsys: Any) -> None:
    text = (k3d.repo / "platform/versions.yaml").read_text(encoding="utf-8")
    text = text.replace(K3D_NODE["tag"], "''")
    (k3d.repo / "platform/versions.yaml").write_text(text, encoding="utf-8")
    assert k3d.run() == 2
    assert "node_image is incomplete" in capsys.readouterr().err
    assert k3d.fake.ran("cluster delete") == 0
    assert not k3d.work.exists()


def test_node_image_bad_digest(k3d: Harness, capsys: Any) -> None:
    text = (k3d.repo / "platform/versions.yaml").read_text(encoding="utf-8")
    text = text.replace(K3D_NODE["digest"], "sha256:short")
    (k3d.repo / "platform/versions.yaml").write_text(text, encoding="utf-8")
    assert k3d.run() == 2
    assert "digest is malformed" in capsys.readouterr().err


def test_cluster_create_failure_still_deletes(k3d: Harness, capsys: Any) -> None:
    k3d.fake.fail["cluster create"] = done(code=1, stderr="docker down")
    assert k3d.run() == 3
    err = capsys.readouterr().err
    assert "exited 1: docker down" in err
    assert k3d.fake.ran("cluster delete ptree-test") == 1
    assert not k3d.process.terminated
    assert sorted(p.name for p in k3d.artifacts.iterdir()) == []


def test_install_tools_timeout(k3d: Harness, capsys: Any) -> None:
    k3d.fake.fail["install-tools"] = subprocess.TimeoutExpired("x", 1)
    assert k3d.run() == 3
    assert "install-tools" in capsys.readouterr().err
    assert k3d.fake.ran("cluster delete") == 0


@pytest.mark.parametrize(
    ("gateways", "message"),
    [("not json", "invalid JSON"), ([{"Gateway": "fc00::1"}, "x"], "no IPv4")],
)
def test_kind_gateway_errors(
    kind: Harness, capsys: Any, gateways: Any, message: str
) -> None:
    kind.fake.gateways = gateways
    if gateways == "not json":
        kind.fake.fail["network inspect"] = done("not json")
    assert kind.run() == 3
    assert message in capsys.readouterr().err
    assert kind.fake.ran("delete cluster --name ptree-test") == 1


def test_snapshot_sha_must_be_a_commit(k3d: Harness, capsys: Any) -> None:
    k3d.fake.sha = "not-a-sha"
    assert k3d.run() == 3
    assert "not a commit SHA" in capsys.readouterr().err


def test_daemon_exits_during_start(k3d: Harness, capsys: Any) -> None:
    k3d.process.poll_result = 1
    assert k3d.run() == 3
    assert "git daemon exited" in capsys.readouterr().err
    assert k3d.process.terminated


def test_daemon_never_listens(k3d: Harness, capsys: Any) -> None:
    k3d.port_checks = [False] * 1000
    assert k3d.run() == 3
    assert f"did not listen on {GATEWAY}:{PORT}" in capsys.readouterr().err


def test_daemon_dead_after_port_opens(k3d: Harness, capsys: Any) -> None:
    """Another process owns the port while our daemon already exited."""
    k3d.port_checks = [True]
    k3d.process.poll_result = 1
    assert k3d.run() == 3
    assert "another process owns the port" in capsys.readouterr().err
    assert k3d.fake.ran("git ls-remote") == 0
    assert_cleaned(k3d)


def test_daemon_serves_a_different_snapshot(k3d: Harness, capsys: Any) -> None:
    k3d.fake.served = "0" * 40
    assert k3d.run() == 3
    assert "expected the snapshot" in capsys.readouterr().err
    assert k3d.fake.ran("platform_tree.py bootstrap") == 0
    assert_cleaned(k3d)


def test_daemon_serves_nothing(k3d: Harness, capsys: Any) -> None:
    k3d.fake.served = ""
    assert k3d.run() == 3
    assert "serves []" in capsys.readouterr().err


def test_diagnostics_survive_kubectl_failures(k3d: Harness) -> None:
    k3d.fake.overrides["argocd"] = {"status": {"sync": {"status": "OutOfSync"}}}
    k3d.fake.fail["get pods -o name"] = done(code=1, stderr="unreachable")
    k3d.fake.fail["get events"] = done(code=1, stderr="unreachable")
    assert k3d.run() == 1
    assert (k3d.artifacts / "pods-error.txt").read_text(encoding="utf-8")
    events = (k3d.artifacts / "events.txt").read_text(encoding="utf-8")
    assert events.startswith("error: ")


def test_teardown_failure_after_success(k3d: Harness, capsys: Any) -> None:
    k3d.fake.fail["cluster delete"] = done(code=1, stderr="busy")
    k3d.process.hang = True
    assert k3d.run() == 3
    err = capsys.readouterr().err
    assert "teardown failed" in err and "busy" in err
    assert k3d.process.killed


def test_teardown_daemon_error_is_reported(k3d: Harness, capsys: Any) -> None:
    def broken() -> None:
        raise OSError("gone")

    k3d.process.terminate = broken  # type: ignore[method-assign]
    assert k3d.run() == 3
    assert "git daemon: gone" in capsys.readouterr().err


def test_invalid_timeout_is_usage_error(k3d: Harness) -> None:
    argv = ["e2e", "--cluster", "k3d", "--root", str(k3d.repo), "--timeout", "0"]
    assert pt.main(argv, k3d.deps()) == 2


def test_dump_without_cluster_and_daemon_log(tmp_path: Path) -> None:
    cfg = pt.E2EConfig(tmp_path, "k3d", "n", tmp_path / "work", False, 1)
    pt._dump_diagnostics(cfg, pt.E2EState())
    assert list((tmp_path / ".artifacts/platform-tree/n").iterdir()) == []


# --------------------------------------------------------------- bootstrap


def bootstrap_fake(workloads: str = "deployment.apps/a\nstatefulset.apps/b\n") -> Any:
    fake = FakeCluster(K3D_URL)

    def respond(argv: list[str], joined: str) -> Any:
        if argv[1:2] == ["template"]:
            return done("rendered: yes\n")
        if "-o name" in joined:
            return done(workloads)
        return done("ok\n")

    fake.respond = respond  # type: ignore[method-assign]
    return fake


def kubeconfig(root: Path) -> Path:
    path = root / "kubeconfig"
    path.write_text("", encoding="utf-8")
    return path


def bootstrap_argv(root: Path, *extra: str) -> list[str]:
    helm = root / "helm"
    kubectl = root / "kubectl"
    helm.write_text("", encoding="utf-8")
    kubectl.write_text("", encoding="utf-8")
    argv = ["bootstrap", "--env", "test", "--root", str(root)]
    argv += ["--helm", str(helm), "--kubectl", str(kubectl)]
    return [*argv, "--kubeconfig", str(kubeconfig(root)), *extra]


def test_t9_bootstrap_sequence_is_server_side(tmp_path: Path, capsys: Any) -> None:
    root = make_tree(tmp_path / "repo")
    fake = bootstrap_fake()
    argv = bootstrap_argv(root, "--timeout", "30")
    assert pt.main(argv, pt.Deps(runner=fake)) == 0
    assert pt.main(argv, pt.Deps(runner=fake)) == 0
    assert "bootstrap: target API server ok" in capsys.readouterr().out
    calls = [call[1:] for call in fake.calls[1:10]]
    server = ["--kubeconfig", str(kubeconfig(root)), "config", "view", "--minify"]
    assert fake.calls[0][1:] == [
        *server,
        "-o",
        "jsonpath={.clusters[0].cluster.server}",
    ]
    chart = str(root / "platform/addons/argocd")
    assert calls[0] == [
        "template",
        "argocd",
        chart,
        "--namespace",
        "argocd",
        "--values",
        f"{chart}/values.yaml",
        "--values",
        f"{chart}/values-test.yaml",
    ]
    apply = ["--kubeconfig", str(kubeconfig(root)), *pt.APPLY]
    assert calls[1] == [*apply, "-f", "-"]
    assert calls[2] == [*apply, "--force-conflicts", "--namespace", "argocd", "-f", "-"]
    assert calls[3][2:5] == ["wait", "--for=condition=Established", "--timeout=30s"]
    assert calls[5][-3:] == ["status", "deployment.apps/a", "--timeout=30s"]
    assert calls[6][-2:] == ["statefulset.apps/b", "--timeout=30s"]
    assert calls[7] == [*apply, "-k", str(root / "platform/projects")]
    assert calls[8] == [*apply, "-f", str(root / "platform/root/test.yaml")]
    assert fake.inputs[2] == pt.NAMESPACE_MANIFEST
    assert fake.inputs[3] == "rendered: yes\n"
    assert fake.envs[1]["HELM_CACHE_HOME"].endswith("/cache")
    assert all("--field-manager" in c for c in fake.calls if "apply" in c)


def test_bootstrap_requires_a_kubeconfig(tmp_path: Path, capsys: Any) -> None:
    root = make_tree(tmp_path / "repo")
    fake = bootstrap_fake()
    with pytest.raises(SystemExit) as raised:
        pt.main(bootstrap_argv(root)[:-2], pt.Deps(runner=fake))
    assert raised.value.code == 2
    assert "--kubeconfig" in capsys.readouterr().err
    assert fake.calls == []


@pytest.mark.parametrize("path", ["", "/nonexistent/kubeconfig"])
def test_bootstrap_requires_an_existing_kubeconfig_file(
    tmp_path: Path, capsys: Any, path: str
) -> None:
    root = make_tree(tmp_path / "repo")
    fake = bootstrap_fake()
    argv = bootstrap_argv(root)[:-2] + ["--kubeconfig", path]
    assert pt.main(argv, pt.Deps(runner=fake)) == 2
    assert "is not a file" in capsys.readouterr().err
    assert fake.calls == []


def test_bootstrap_without_api_server_fails(tmp_path: Path, capsys: Any) -> None:
    root = make_tree(tmp_path / "repo")
    fake = bootstrap_fake()
    fake.fail["config view"] = done("\n")
    assert pt.main(bootstrap_argv(root), pt.Deps(runner=fake)) == 3
    assert "no cluster API server" in capsys.readouterr().err
    assert fake.ran("apply") == 0


ACCESSOR = "error: .status.conditions accessor error: <nil> is of the type <nil>"


def test_bootstrap_retries_the_crd_wait(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "repo")
    fake = bootstrap_fake()
    plain = fake.respond
    attempts: list[int] = []

    def respond(argv: list[str], joined: str) -> Any:
        if argv[3:4] == ["wait"] and not attempts:
            attempts.append(1)
            return done(code=1, stderr=ACCESSOR)
        return plain(argv, joined)

    fake.respond = respond  # type: ignore[method-assign]
    clock = Clock()
    deps = pt.Deps(runner=fake, sleep=clock.sleep, monotonic=clock.monotonic)
    assert pt.main(bootstrap_argv(root), deps) == 0
    assert fake.ran("wait --for=condition=Established") == 2
    assert clock.now == pt.RETRY_SECONDS


def test_bootstrap_crd_wait_fails_at_the_deadline(tmp_path: Path, capsys: Any) -> None:
    root = make_tree(tmp_path / "repo")
    fake = bootstrap_fake()
    fake.fail["wait --for=condition=Established"] = done(code=1, stderr=ACCESSOR)
    clock = Clock()
    argv = bootstrap_argv(root, "--timeout", "10")
    deps = pt.Deps(runner=fake, sleep=clock.sleep, monotonic=clock.monotonic)
    assert pt.main(argv, deps) == 3
    assert "accessor error" in capsys.readouterr().err
    assert fake.ran("wait --for=condition=Established") == 6
    assert clock.now == 10
    assert fake.ran("apply -k") == 0


def test_bootstrap_without_workloads_fails(tmp_path: Path, capsys: Any) -> None:
    root = make_tree(tmp_path / "repo")
    code = pt.main(bootstrap_argv(root), pt.Deps(runner=bootstrap_fake("")))
    assert code == 3
    assert "no Argo CD Deployments" in capsys.readouterr().err


@pytest.mark.parametrize(
    "missing", ["platform/root/test.yaml", "platform/addons/argocd/values-test.yaml"]
)
def test_bootstrap_missing_inputs(tmp_path: Path, missing: str) -> None:
    root = make_tree(tmp_path / "repo")
    (root / missing).unlink()
    assert pt.main(bootstrap_argv(root), pt.Deps(runner=bootstrap_fake())) == 2


def test_bootstrap_rejects_bad_flags(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "repo")
    argv = bootstrap_argv(root, "--timeout", "-1")
    assert pt.main(argv, pt.Deps(runner=bootstrap_fake())) == 2
    argv[argv.index("--helm") + 1] = str(root / "absent")
    assert pt.main(argv, pt.Deps(runner=bootstrap_fake())) == 2


# ----------------------------------------------------------------- helpers


def test_call_and_kube_json_errors() -> None:
    def oserror(argv: list[str], **kwargs: Any) -> Any:
        raise OSError("no such file")

    with pytest.raises(pt.ToolError, match="kubectl x failed: no such file"):
        pt._call(oserror, ["/bin/kubectl", "x"], timeout=1)
    kube = pt.Kube("kubectl", None, lambda argv, **kwargs: done("[]"), 1)
    with pytest.raises(pt.ToolError, match="expected a JSON object"):
        kube.json("get", "x")
    kube = pt.Kube("kubectl", None, lambda argv, **kwargs: done("{"), 1)
    with pytest.raises(pt.ToolError, match="invalid JSON"):
        kube.json("get", "x")


def test_real_runner_and_process_helpers(tmp_path: Path) -> None:
    argv = [sys.executable, "-c", "print(input())"]
    result = pt._run(argv, timeout=30, input_text="hi")
    assert result.stdout == "hi\n"
    result = pt._run(
        [sys.executable, "-c", "import os; print(os.environ['X'])"],
        timeout=30,
        env={"X": "1", "PATH": ""},
    )
    assert result.stdout == "1\n"
    process = pt._spawn([sys.executable, "-c", "print('up')"], tmp_path / "log")
    assert process.wait(timeout=30) == 0
    assert (tmp_path / "log").read_text(encoding="utf-8") == "up\n"


def test_port_helpers() -> None:
    port = pt._free_port("127.0.0.1")
    assert 0 < port < 65536
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        assert pt._port_open("127.0.0.1", server.getsockname()[1])
    assert not pt._port_open("127.0.0.1", port)


def test_run_name_and_workdir() -> None:
    name = pt._run_name()
    assert name.startswith("ptree-") and len(name) <= 24
    work = pt._workdir(name)
    try:
        assert work.is_dir() and name in work.name
    finally:
        work.rmdir()


def test_stop_kills_a_hanging_process() -> None:
    process = FakeProcess(hang=True)
    pt._stop(process)
    assert process.terminated and process.killed


# ----------------------------------------------------------------- signals


def test_signal_handler_raises_system_exit() -> None:
    with pytest.raises(SystemExit) as raised:
        pt._on_signal(signal.SIGTERM, None)
    assert raised.value.code == 128 + signal.SIGTERM


def test_signals_trigger_teardown_and_handlers_are_restored(k3d: Harness) -> None:
    before = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGHUP)}
    seen: list[Any] = []
    inner = k3d.fake

    def runner(argv: list[str], **kwargs: Any) -> Any:
        seen.append(signal.getsignal(signal.SIGTERM))
        if argv.count("get") == 1 and argv.count(APPLICATIONS) == 1:
            signal.raise_signal(signal.SIGTERM)
        return inner(argv, **kwargs)

    deps = dataclasses.replace(k3d.deps(), runner=runner)
    argv = ["e2e", "--cluster", "k3d", "--root", str(k3d.repo), "--timeout", "10"]
    with pytest.raises(SystemExit) as raised:
        pt.main(argv, deps)
    assert raised.value.code == 128 + signal.SIGTERM
    assert seen[0] is pt._on_signal
    assert_cleaned(k3d)
    assert {sig: signal.getsignal(sig) for sig in before} == before


def test_teardown_ignores_signals_and_restores_them(k3d: Harness) -> None:
    names = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
    seen: list[Any] = []
    inner = k3d.fake

    def runner(argv: list[str], **kwargs: Any) -> Any:
        if "delete" in argv:
            seen.append([signal.getsignal(sig) for sig in names])
        return inner(argv, **kwargs)

    before = [signal.getsignal(sig) for sig in names]
    deps = dataclasses.replace(k3d.deps(), runner=runner)
    argv = ["e2e", "--cluster", "k3d", "--root", str(k3d.repo), "--timeout", "10"]
    assert pt.main(argv, deps) == 0
    assert seen == [[signal.SIG_IGN] * 3]
    assert [signal.getsignal(sig) for sig in names] == before
