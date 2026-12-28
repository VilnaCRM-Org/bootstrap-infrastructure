"""bootstrap and e2e of scripts/platform_tree.py with fakes (T9-T11, cleanup)."""

from __future__ import annotations

import copy
import dataclasses
import json
import os
import shutil
import signal
import socket
import subprocess  # nosec B404
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from test_platform_tree_support import (
    ARGOCD_IMAGE,
    K3D_NODE,
    KIND_NODE,
    REDIS_IMAGE,
    ROOT,
    add_tenancy,
    make_tree,
    pt,
    tpt,
)

SHA = "f" * 40
APPLICATIONS = "applications" + ".argoproj.io"
PORT = 9418
GIT_VERSION = "v1.34.13+k3s1"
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
        self.source_sha = "a" * 40
        self.bootstraps = 0
        self.stale = False
        self.refreshes = True
        self.reads = 0
        self.bumped: str | None = None
        self.dirty = ""
        self.events: list[str] = []
        self.srv: Path | None = None
        self.stage_code = 0
        self.tenancy_code = 0
        self.containers = "c1\nc2\n"
        self.networks = "n1\n"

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
        self.bootstraps += "platform_tree.py bootstrap" in joined
        for needle, result in self.fail.items():
            if needle in joined:
                if isinstance(result, BaseException):
                    raise result
                return result
        return self.respond(argv, joined)

    def respond(self, argv: list[str], joined: str) -> Any:
        if "platform_tenancy.py" in joined:
            return self.respond_tenancy(argv, joined)
        if argv[0] == "docker" and argv[1] != "network" or "network ls" in joined:
            return self.respond_docker(joined)
        if "kubeconfig write" in joined:
            touch(argv, "--output")
        elif argv[1:3] == ["create", "cluster"]:
            touch(argv, "--kubeconfig")
        elif argv[0] == "git" or "network inspect" in joined:
            return self.respond_git(argv, joined)
        else:
            return self.respond_kubectl(joined)
        return done("ok\n")

    def respond_docker(self, joined: str) -> Any:
        if "ps -aq" in joined:
            return done(self.containers)
        return done(self.networks if "network ls" in joined else "")

    def respond_tenancy(self, argv: list[str], joined: str) -> Any:
        srv = Path(argv[argv.index("--root") + 1])
        self.srv = srv
        root = (srv / "platform/root/local.yaml").read_text(encoding="utf-8")
        if "e2e" in argv[:3]:
            self.events.append("e2e")
            return done("e2e: tenancy ok\n", self.tenancy_code, "tenancy boom")
        append = "--append-source" in argv
        cases = sorted(p.name for p in (srv / "fixtures/tenancy").iterdir())
        step = "append" if append else "stage"
        rewritten = "git://" in root
        self.events.append(f"{step} rewritten={rewritten} cases={cases}")
        return done("stage ok\n", self.stage_code, "stage boom")

    def respond_git(self, argv: list[str], joined: str) -> Any:
        if argv[:2] == ["git", "ls-remote"]:
            return done(f"{self.served}\tHEAD\n" if self.served else "")
        if "network inspect" in joined:
            return done(json.dumps(self.gateways))
        if "add" in argv:
            root = Path(argv[2]) / "platform/root/local.yaml"
            self.snapshot_text = root.read_text(encoding="utf-8")
            self.events.append("add")
        elif "commit" in argv:
            self.events.append("commit")
        elif "status" in argv:
            return done(self.dirty)
        elif "rev-parse" in argv:
            return done((self.sha if "-c" in argv else self.source_sha) + "\n")
        return done("ok\n")

    def respond_kubectl(self, joined: str) -> Any:
        items = {
            "get deployments,statefulsets,appprojects": self.objects,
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

    def objects(self) -> list[Any]:
        """What bootstrap re-applies: workloads, AppProjects and ``root``."""
        projects = [
            {
                "kind": "AppProject",
                "metadata": {"name": "platform-root"},
                "spec": {"a": 1},
            }
        ]
        root = {**self.synced("root"), "kind": "Application"}
        items = [*self.workloads, *projects, root, {"kind": "Application"}]
        items = [copy.deepcopy(item) for item in items]
        for item in items:
            if isinstance(item, dict):
                meta = item.setdefault("metadata", {"name": "other"})
                bump = self.bootstraps > 1 and meta.get("name") == self.bumped
                meta["generation"] = 1 + bump
        return items

    def synced(self, name: str) -> Any:
        stamp = min(self.bootstraps + self.reads, 1 if self.stale else 9)
        return {
            "metadata": {"name": name},
            "spec": {"source": {"repoURL": self.url}},
            "status": {
                "reconciledAt": f"2026-12-18T10:0{stamp}:00Z",
                "sync": {"status": "Synced", "revision": self.sha},
                "health": {"status": "Healthy"},
                "resources": [{"group": "apps", "kind": "Deployment", "name": "x"}],
            },
        }

    def applications(self) -> list[Any]:
        self.reads += self.refreshes and self.bootstraps > 1
        apps = {
            "root": self.synced("root"),
            "argocd": self.synced("argocd"),
            "tenancy-website": self.synced("tenancy-website"),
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

    def signal_group(self, pid: int, signum: int) -> None:
        assert pid == self.pid
        if signum == signal.SIGTERM:
            self.terminated = True
        else:
            assert signum == signal.SIGKILL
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
        for fixtures in ("argocd", "tenancy"):
            rel = f"tests/fixtures/platform/{fixtures}"
            shutil.copytree(ROOT / rel, self.repo / rel)
        add_tenancy(self.repo)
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
            signal_group=self.process.signal_group,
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
    assert "fixture-escape-root rejected" in out
    source = fake.source_sha
    assert f"e2e: source HEAD {source} (clean)" in out
    assert f"k3d passed at snapshot {SHA} (source HEAD {source}, clean)" in out
    assert out.index("e2e: source HEAD") < out.index("e2e: bootstrap run 1")
    status = next(call for call in fake.calls if "status" in call)
    assert status == ["git", "-C", str(k3d.repo), "status", "--porcelain"]


def test_e2e_proves_the_second_run_changes_nothing(k3d: Harness, capsys: Any) -> None:
    assert k3d.run() == 0
    out = capsys.readouterr().out
    assert "e2e: bootstrap run 2 changed nothing (7 objects compared)" in out
    assert f"e2e: app root sync=Synced health=Healthy revision={SHA}" in out
    assert f"e2e: app argocd sync=Synced health=Healthy revision={SHA}" in out
    line = "e2e: workload StatefulSet/argocd-application-controller replicas=1 images="
    assert f"{line}{ARGOCD_REF},{ARGOCD_REF}" in out
    assert out.index("changed nothing") < out.index("e2e: app root")


@pytest.mark.parametrize("name", ["argocd-repo-server", "platform-root"])
def test_e2e_generation_bump_in_run_two_fails(
    k3d: Harness, capsys: Any, name: str
) -> None:
    k3d.fake.bumped = name
    assert k3d.run() == 1
    err = capsys.readouterr().err
    assert "e2e failed: bootstrap run 2 changed " in err and name in err
    assert "1 -> 2" not in err or "(2," in err
    assert_cleaned(k3d)


def test_e2e_spec_change_in_run_two_fails(k3d: Harness, capsys: Any) -> None:
    plain = k3d.fake.objects

    def objects() -> list[Any]:
        items = plain()
        if k3d.fake.bootstraps > 1:
            items[0]["spec"]["replicas"] = 2
        return items

    k3d.fake.objects = objects  # type: ignore[method-assign]
    assert k3d.run() == 1
    assert "bootstrap run 2 changed Deployment/argocd-applicationset-controller" in (
        capsys.readouterr().err
    )


def test_e2e_stale_reconciled_at_keeps_waiting_then_fails(
    k3d: Harness, capsys: Any
) -> None:
    k3d.fake.stale = True
    assert k3d.run() == 1
    err = capsys.readouterr().err
    assert (
        "Applications not Synced and Healthy (reconciled after 2026-12-18T10:01" in err
    )
    assert "reconciledAt=2026-12-18T10:01:00Z" in err
    assert k3d.clock.now >= 20


def test_e2e_requires_reconciled_at_after_run_two(k3d: Harness, capsys: Any) -> None:
    k3d.fake.overrides["root"] = {"status": {"reconciledAt": None}}
    k3d.fake.overrides["argocd"] = {"status": {"reconciledAt": "garbage"}}
    k3d.fake.overrides["tenancy-website"] = {"status": {"reconciledAt": None}}
    assert k3d.run() == 1
    assert "no Application reported status.reconciledAt" in capsys.readouterr().err
    assert k3d.fake.ran("platform_tree.py bootstrap") == 2


def test_e2e_reconcile_before_the_run_two_boundary_does_not_count(
    k3d: Harness, capsys: Any
) -> None:
    k3d.fake.refreshes = False
    assert k3d.run() == 1
    err = capsys.readouterr().err
    boundary = "Applications not Synced and Healthy (reconciled after 2026-12-18T10:02"
    assert boundary in err
    assert k3d.fake.ran("platform_tree.py bootstrap") == 2


def test_reconciled_parsing() -> None:
    assert pt._reconciled({"status": {"reconciledAt": 5}}) is None
    naive = pt._reconciled({"status": {"reconciledAt": "2026-12-18T10:00:00"}})
    assert naive is not None and naive.tzinfo is not None
    assert not pt._ready({"status": {}}, naive)


def test_e2e_records_a_dirty_source_checkout(k3d: Harness, capsys: Any) -> None:
    k3d.fake.dirty = " M platform/versions.yaml\n"
    assert k3d.run() == 0
    out = capsys.readouterr().out
    assert f"e2e: source HEAD {k3d.fake.source_sha} (dirty)" in out
    assert f"(source HEAD {k3d.fake.source_sha}, dirty)" in out


def test_e2e_source_head_must_be_a_commit(k3d: Harness, capsys: Any) -> None:
    k3d.fake.source_sha = "nope"
    assert k3d.run() == 3
    assert "source HEAD is not a commit SHA" in capsys.readouterr().err
    assert k3d.spawned == []
    assert k3d.fake.ran("cluster delete ptree-test") == 1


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


def test_k3d_asks_the_mirrors_before_aws(k3d: Harness) -> None:
    assert k3d.run("--keep") == 0
    create = next(c for c in k3d.fake.calls if c[1:3] == ["cluster", "create"])
    config = Path(create[create.index("--registry-config") + 1])
    assert json.loads(config.read_text(encoding="utf-8")) == {
        "mirrors": {
            "ecr-public.aws.com": {
                "endpoint": ["https://mirror.gcr.io", "https://registry-1.docker.io"],
                "rewrite": {"^docker/library/": "library/"},
            }
        }
    }
    assert k3d.fake.ran("docker exec") == 0


@pytest.mark.parametrize("broken", [0, 1, 2])
def test_kind_copies_redis_from_the_first_mirror_that_answers(
    kind: Harness, capsys: Any, broken: int
) -> None:
    mirrors = ["mirror.gcr.io", "registry-1.docker.io"]
    for mirror in mirrors[:broken]:
        kind.fake.fail[f"pull {mirror}"] = done(code=1, stderr=f"{mirror} is down")
    assert kind.run() == 0
    node = "docker exec ptree-test-control-plane"
    digest = REDIS_IMAGE["digest"]
    copies = [f"{mirror}/library/redis@{digest}" for mirror in mirrors[: broken + 1]]
    expected = [f"{node} crictl pull {copy}" for copy in copies]
    if broken < len(mirrors):
        name = f"{REDIS_IMAGE['name']}@{digest}"
        tag = f"ctr --namespace k8s.io images tag {copies[-1]} {name}"
        expected.append(f"{node} {tag}")
    calls = [" ".join(call) for call in kind.fake.calls]
    assert [call for call in calls if "docker exec" in call] == expected
    bootstrap = next(i for i, call in enumerate(calls) if "tree.py bootstrap" in call)
    assert calls.index(expected[-1]) < bootstrap
    assert capsys.readouterr().out.count("is down") == broken


def test_kind_tries_the_next_mirror_when_the_copy_gets_no_name(
    kind: Harness, capsys: Any
) -> None:
    kind.fake.fail["tag mirror.gcr.io"] = done(code=1, stderr="no space left")
    assert kind.run() == 0
    calls = [" ".join(call) for call in kind.fake.calls]
    copies = [call for call in calls if "docker exec" in call]
    digest = REDIS_IMAGE["digest"]
    assert len(copies) == 4
    assert copies[2].endswith(
        f"crictl pull registry-1.docker.io/library/redis@{digest}"
    )
    assert "images tag registry-1.docker.io/library/redis@" in copies[3]
    assert "no space left" in capsys.readouterr().out


def test_every_image_of_the_mirrored_registry_fits_the_rewrite() -> None:
    refs = [ref for ref in pt._pinned_refs(ROOT) if ref.startswith(pt.AWS_REGISTRY)]
    assert refs
    for ref in refs:
        assert ref.startswith(f"{pt.AWS_REGISTRY}/docker/library/")
        assert "@sha256:" in ref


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
    # The daemon was reaped by poll(): its pid may be reused, so it is not signalled.
    assert not k3d.process.terminated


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
    assert k3d.fake.ran("cluster delete ptree-test") == 1
    assert not k3d.process.terminated and not k3d.work.exists()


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
    def broken(pid: int, signum: int) -> None:
        raise OSError("gone")

    k3d.process.signal_group = broken  # type: ignore[method-assign]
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


def bootstrap_fake(
    workloads: str = "deployment.apps/a\nstatefulset.apps/b\n",
    crds: tuple[str, ...] = pt.ARGOCD_CRDS,
    prefix: str = "crd/",
    namespace: bool = True,
) -> Any:
    fake = FakeCluster(K3D_URL)

    def respond(argv: list[str], joined: str) -> Any:
        if argv[1:2] == ["template"]:
            return done("rendered: yes\n")
        if "version -o json" in joined:
            return done(json.dumps({"serverVersion": {"gitVersion": GIT_VERSION}}))
        if joined.endswith("api-versions"):
            return done("v1\napps/v1\nargoproj.io/v1alpha1\n")
        if "get --ignore-not-found" in joined:
            return done(
                "".join(f"{prefix}{name}\n" for name in crds)
                + ("namespace/argocd\n" if namespace else "")
            )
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
    kc = ["--kubeconfig", str(kubeconfig(root))]
    assert fake.calls[0][1:] == [
        *kc,
        "config",
        "view",
        "--minify",
        "-o",
        "jsonpath={.clusters[0].cluster.server}",
    ]
    assert fake.calls[1][1:] == [*kc, "version", "-o", "json"]
    assert fake.calls[2][1:] == [*kc, "api-versions"]
    calls = [call[1:] for call in fake.calls[3:15]]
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
        "--kube-version",
        GIT_VERSION,
        "--api-versions",
        "v1",
        "--api-versions",
        "apps/v1",
        "--api-versions",
        "argoproj.io/v1alpha1",
    ]
    crds = [f"crd/{name}" for name in pt.ARGOCD_CRDS]
    names = [*crds, "namespace/argocd"]
    assert calls[1] == [*kc, "get", "--ignore-not-found", "-o", "name", *names]
    apply = [*kc, *pt.APPLY]
    dry = [*apply, "--dry-run=server"]
    assert calls[2] == [*dry, "-k", str(root / "platform/projects")]
    assert calls[3] == [*dry, "-f", str(root / "platform/root/test.yaml")]
    assert calls[4] == [*apply, "-f", "-"]
    assert calls[5] == [*apply, "--force-conflicts", "--namespace", "argocd", "-f", "-"]
    assert calls[6][2:4] == ["wait", "--for=condition=Established"]
    assert calls[6][4:] == [*crds, "--timeout=30s"]
    assert calls[6][-1] == "--timeout=30s"
    assert calls[8][-4:] == ["rollout", "status", "deployment.apps/a", "--timeout=30s"]
    assert calls[9][-2:] == ["statefulset.apps/b", "--timeout=30s"]
    assert calls[10] == [*apply, "-k", str(root / "platform/projects")]
    assert calls[11] == [*apply, "-f", str(root / "platform/root/test.yaml")]
    assert fake.inputs[7] == pt.NAMESPACE_MANIFEST
    assert fake.inputs[8] == "rendered: yes\n"
    assert fake.envs[3]["HELM_CACHE_HOME"].endswith("/cache")
    assert all("--field-manager" in c for c in fake.calls if "apply" in c)


def test_bootstrap_dry_runs_run_before_any_change(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "repo")
    fake = bootstrap_fake()
    assert pt.main(bootstrap_argv(root), pt.Deps(runner=fake)) == 0
    joined = [" ".join(call) for call in fake.calls]
    first_change = next(i for i, c in enumerate(joined) if "-f -" in c)
    dry = [i for i, c in enumerate(joined) if "--dry-run=server" in c]
    assert len(dry) == 2 and max(dry) < first_change


@pytest.mark.parametrize("target", ["-k", "-f"])
def test_bootstrap_conflict_aborts_before_touching_argocd(
    tmp_path: Path, capsys: Any, target: str
) -> None:
    root = make_tree(tmp_path / "repo")
    fake = bootstrap_fake()
    needle = f"--dry-run=server {target} "
    fake.fail[needle] = done(code=1, stderr="conflict with argocd-controller")
    assert pt.main(bootstrap_argv(root), pt.Deps(runner=fake)) == 3
    assert "conflict with argocd-controller" in capsys.readouterr().err
    assert fake.ran("-f -") == 0
    assert fake.ran("wait --for") == 0


APPPROJECTS = "appprojects" + ".argoproj.io"


@pytest.mark.parametrize(
    ("crds", "dry_runs"),
    [
        ((), []),
        (("applicationsets.argoproj.io",), []),
        ((APPLICATIONS,), ["-f"]),
        ((APPPROJECTS,), ["-k"]),
        ((APPLICATIONS, APPPROJECTS), ["-k", "-f"]),
        (pt.ARGOCD_CRDS, ["-k", "-f"]),
    ],
)
def test_bootstrap_dry_runs_follow_the_installed_crds(
    tmp_path: Path, capsys: Any, crds: tuple[str, ...], dry_runs: list[str]
) -> None:
    root = make_tree(tmp_path / "repo")
    fake = bootstrap_fake(crds=crds)
    assert pt.main(bootstrap_argv(root), pt.Deps(runner=fake)) == 0
    dry = [
        call[call.index("--dry-run=server") + 1]
        for call in fake.calls
        if "--dry-run=server" in call
    ]
    assert dry == dry_runs
    assert ("skip the conflict dry-run" in capsys.readouterr().out) == (not dry_runs)
    assert fake.ran("apply") == 4 + len(dry_runs)


def test_bootstrap_skips_the_dry_run_without_the_argocd_namespace(
    tmp_path: Path, capsys: Any
) -> None:
    root = make_tree(tmp_path / "repo")
    fake = bootstrap_fake(namespace=False)
    assert pt.main(bootstrap_argv(root), pt.Deps(runner=fake)) == 0
    assert fake.ran("--dry-run=server") == 0
    assert "no argocd namespace yet" in capsys.readouterr().out
    assert fake.ran("apply") == 4


def test_bootstrap_reads_full_crd_resource_names(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "repo")
    prefix = "customresourcedefinition.apiextensions.k8s.io/"
    fake = bootstrap_fake(crds=(APPPROJECTS,), prefix=prefix)
    assert pt.main(bootstrap_argv(root), pt.Deps(runner=fake)) == 0
    assert fake.ran("--dry-run=server -k") == 1
    assert fake.ran("--dry-run=server -f") == 0


def test_bootstrap_needs_a_server_version(tmp_path: Path, capsys: Any) -> None:
    root = make_tree(tmp_path / "repo")
    fake = bootstrap_fake()
    fake.fail["version -o json"] = done(json.dumps({"serverVersion": {}}))
    assert pt.main(bootstrap_argv(root), pt.Deps(runner=fake)) == 3
    assert "no server gitVersion" in capsys.readouterr().err
    assert fake.ran("template") == 0


def test_bootstrap_needs_api_versions(tmp_path: Path, capsys: Any) -> None:
    root = make_tree(tmp_path / "repo")
    fake = bootstrap_fake()
    fake.fail["api-versions"] = done("\n")
    assert pt.main(bootstrap_argv(root), pt.Deps(runner=fake)) == 3
    assert "listed no API versions" in capsys.readouterr().err
    assert fake.ran("template") == 0


def test_render_argocd_without_cluster_info_passes_no_cluster_flags(
    tmp_path: Path,
) -> None:
    root = make_tree(tmp_path / "repo")
    seen: list[list[str]] = []

    def runner(argv: list[str], **kwargs: Any) -> Any:
        seen.append(argv)
        return done("out")

    assert pt.render_argocd(root, "test", "helm", runner) == "out"
    assert "--kube-version" not in seen[0] and "--api-versions" not in seen[0]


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
        if "wait --for" in joined and not attempts:
            attempts.append(1)
            return done(code=1, stderr=ACCESSOR)
        return plain(argv, joined)

    fake.respond = respond  # type: ignore[method-assign]
    clock = Clock()
    deps = pt.Deps(runner=fake, sleep=clock.sleep, monotonic=clock.monotonic)
    assert pt.main(bootstrap_argv(root, "--timeout", "30"), deps) == 0
    waits = [c[-1] for c in fake.calls if "wait" in c]
    assert waits == ["--timeout=30s", "--timeout=28s"]
    assert clock.now == pt.RETRY_SECONDS


def test_bootstrap_crd_wait_fails_at_the_deadline(tmp_path: Path, capsys: Any) -> None:
    root = make_tree(tmp_path / "repo")
    fake = bootstrap_fake()
    fake.fail["wait --for=condition=Established"] = done(code=1, stderr=ACCESSOR)
    clock = Clock()
    argv = bootstrap_argv(root, "--timeout", "10")
    deps = pt.Deps(runner=fake, sleep=clock.sleep, monotonic=clock.monotonic)
    assert pt.main(argv, deps) == 3
    err = capsys.readouterr().err
    assert "bootstrap did not finish within 10s" in err and "accessor error" in err
    assert fake.ran("wait --for=condition=Established") == 6
    assert clock.now == 10
    assert fake.ran(" -k ") == 1  # only the dry-run
    waits = [c[-1] for c in fake.calls if "wait" in c]
    assert waits == [f"--timeout={n}s" for n in (10, 8, 6, 4, 2, 1)]


def test_bootstrap_deadline_is_shared_by_the_crd_wait_and_rollouts(
    tmp_path: Path, capsys: Any
) -> None:
    root = make_tree(tmp_path / "repo")
    fake = bootstrap_fake()
    clock = Clock()
    plain = fake.respond

    def respond(argv: list[str], joined: str) -> Any:
        if "wait --for" in joined:
            clock.now += 4
        if "rollout status" in joined:
            clock.now += 4
            return done(code=1, stderr="timed out waiting")
        return plain(argv, joined)

    fake.respond = respond  # type: ignore[method-assign]
    argv = bootstrap_argv(root, "--timeout", "10")
    deps = pt.Deps(runner=fake, sleep=clock.sleep, monotonic=clock.monotonic)
    assert pt.main(argv, deps) == 3
    assert "bootstrap did not finish within 10s" in capsys.readouterr().err
    rollouts = [c[-1] for c in fake.calls if "rollout" in c]
    assert rollouts == ["--timeout=6s", "--timeout=1s"]
    assert fake.ran(" -k ") == 1  # only the dry-run
    assert clock.now == 14


def test_bootstrap_attempt_timeout_never_exceeds_the_budget(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "repo")
    seen: list[float] = []
    fake = bootstrap_fake()

    def runner(argv: list[str], **kwargs: Any) -> Any:
        if "rollout" in argv or "wait" in argv:
            seen.append(kwargs["timeout"])
        return fake(argv, **kwargs)

    assert pt.main(bootstrap_argv(root, "--timeout", "30"), pt.Deps(runner=runner)) == 0
    assert seen == [90, 90, 90]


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


def test_stop_kills_a_hanging_process_group() -> None:
    process = FakeProcess(hang=True)
    pt._stop(process, process.signal_group)
    assert process.terminated and process.killed


def test_stop_tolerates_a_vanished_process_group() -> None:
    process = FakeProcess()
    seen: list[int] = []

    def gone(pid: int, signum: int) -> None:
        seen.append(signum)
        raise ProcessLookupError

    pt._stop(process, gone)
    assert seen == [signal.SIGTERM]


def test_stop_skips_a_reaped_daemon() -> None:
    process = FakeProcess(poll_result=1)
    seen: list[int] = []
    pt._stop(process, lambda pid, signum: seen.append(signum))
    assert seen == []


def alive(pid: int) -> bool:
    """True unless the process is gone or an unreaped zombie (no init reaps it)."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


def test_signal_group_reaches_forked_children(tmp_path: Path) -> None:
    code = (
        "import subprocess,sys,time;"
        "c=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
        "print(c.pid,flush=True);time.sleep(60)"
    )
    log = tmp_path / "log"
    with log.open("wb") as handle:
        parent = subprocess.Popen(  # nosec B603
            [sys.executable, "-c", code], stdout=handle, start_new_session=True
        )
    try:
        deadline = time.monotonic() + 30
        while not log.read_text(encoding="utf-8").strip():
            assert time.monotonic() < deadline
            time.sleep(0.05)
        child = int(log.read_text(encoding="utf-8").split()[0])
        pt._stop(parent, pt._signal_group)
        assert parent.poll() is not None
        for _ in range(100):
            if not alive(child):
                break
            time.sleep(0.05)
        else:  # pragma: no cover
            os.kill(child, signal.SIGKILL)
            raise AssertionError("the forked child survived")
    finally:
        if parent.poll() is None:  # pragma: no cover
            parent.kill()


# ----------------------------------------------------------------- signals


def scrape(*values: str) -> str:
    series = [{"metric": {}, "value": [1, value]} for value in values]
    return json.dumps({"status": "success", "data": {"result": series}})


@pytest.mark.parametrize("answer", [scrape(), scrape("1", "0"), "refused", "{}"])
def test_scrape_check_never_accepts_a_missing_or_down_target(answer: str) -> None:
    clock = Clock()
    deps = pt.Deps(sleep=clock.sleep, monotonic=clock.monotonic)
    calls: list[list[str]] = []

    def runner(argv: list[str], **_kwargs: Any) -> Any:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=answer, stderr="")

    kube = pt.Kube("kubectl", None, runner, 5)
    with pytest.raises(pt.E2EError, match="no scraped target or no evaluated rule"):
        pt._wait_scrape(kube, deps, ["observability"], 12)
    assert len(calls) > 1 and calls[0][1:3] == ["--namespace", "observability"]


def test_scrape_check_retries_until_the_target_is_up(capsys: Any) -> None:
    clock = Clock()
    deps = pt.Deps(sleep=clock.sleep, monotonic=clock.monotonic)
    answers = [(1, ""), (0, scrape("0")), (0, scrape("1"))]

    def runner(argv: list[str], **_kwargs: Any) -> Any:
        code, text = answers.pop(0)
        return subprocess.CompletedProcess(argv, code, stdout=text, stderr="down")

    kube = pt.Kube("kubectl", None, runner, 5)
    pt._wait_scrape(kube, deps, ["observability"], 60)
    assert answers == [] and "vmalert evaluates" in capsys.readouterr().out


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


# ------------------------------------------------- tenancy wiring (T31, S4.4)


def fixture_cases() -> list[str]:
    src = ROOT / "tests/fixtures/platform/tenancy/src"
    return sorted(path.name for path in src.iterdir() if path.is_dir())


def test_t31_snapshot_order_and_tenancy_fixture_sources(k3d: Harness) -> None:
    assert k3d.run() == 0
    cases = fixture_cases()
    apps = (ROOT / "tests/fixtures/platform/tenancy/apps").glob("*.yaml")
    # "services" is the input of the discovery case, which builds its own objects.
    assert sorted([*cases, *tpt.GENERATED_FIXTURES]) == sorted(
        ["services", *(path.stem for path in apps)]
    )
    assert k3d.fake.events == [
        f"stage rewritten=False cases={cases}",
        f"append rewritten=True cases={cases}",
        "add",
        "commit",
        "e2e",
    ]
    stage = next(c for c in k3d.fake.calls if "stage" in c and "--helm" in c)
    assert stage[0] == sys.executable
    assert stage[1] == str(k3d.repo / "scripts/platform_tenancy.py")
    assert stage[stage.index("--helm") + 1].endswith("/tools/bin/helm")
    assert stage[stage.index("--fixtures") + 1] == str(
        k3d.repo / "tests/fixtures/platform/tenancy/tenants"
    )
    assert stage[stage.index("--state") + 1] == str(k3d.work / "stage-state.json")
    append = next(c for c in k3d.fake.calls if "--append-source" in c)
    assert append[append.index("--append-source") + 1] == K3D_URL
    assert "--helm" not in append


def test_tenancy_fixture_sources_exist_for_every_fixture_application() -> None:
    apps = ROOT / "tests/fixtures/platform/tenancy/apps"
    for path in apps.glob("*.yaml"):
        src = ROOT / "tests/fixtures/platform/tenancy/src" / path.stem
        generated = path.stem in tpt.GENERATED_FIXTURES
        assert generated != any(src.glob("*.yaml")), path.stem
        text = path.read_text(encoding="utf-8")
        assert f"path: fixtures/tenancy/{path.stem}" in text


def test_tenancy_applications_join_the_waits_and_source_checks(k3d: Harness) -> None:
    k3d.fake.overrides["tenancy-website"] = {
        "spec": {"source": {"repoURL": pt.CANONICAL_REPO}}
    }
    assert k3d.run() == 1
    assert k3d.fake.events[-1] != "e2e"


def test_tenancy_applications_wait_for_sync(k3d: Harness, capsys: Any) -> None:
    k3d.fake.overrides["tenancy-website"] = {
        "status": {"health": {"status": "Degraded"}}
    }
    assert k3d.run() == 1
    assert "tenancy-website: sync=Synced health=Degraded" in capsys.readouterr().err


def test_tenancy_apps_of_a_tree_without_a_catalog(tmp_path: Path) -> None:
    assert pt._tenancy_apps(tmp_path) == []


def test_stage_failure_stops_before_the_commit(k3d: Harness, capsys: Any) -> None:
    k3d.fake.stage_code = 1
    assert k3d.run() == 3
    assert "stage boom" in capsys.readouterr().err
    assert "commit" not in k3d.fake.events
    assert k3d.fake.ran("cluster delete ptree-test") == 1
    assert not k3d.work.exists()


def test_tenancy_e2e_failure_prints_its_output_and_cleans_up(
    k3d: Harness, capsys: Any
) -> None:
    k3d.fake.tenancy_code = 1
    assert k3d.run() == 1
    out, err = capsys.readouterr()
    assert "e2e: tenancy ok" in out
    assert "tenancy e2e exited 1: tenancy boom" in err
    assert_cleaned(k3d)


def test_tenancy_e2e_arguments(k3d: Harness) -> None:
    assert k3d.run() == 0
    argv = next(
        c
        for c in k3d.fake.calls
        if "platform_tenancy.py" in " ".join(c) and "e2e" in c[:3]
    )
    assert argv[:3] == [
        sys.executable,
        str(k3d.repo / "scripts/platform_tenancy.py"),
        "e2e",
    ]
    flags = {argv[i]: argv[i + 1] for i in range(3, len(argv), 2)}
    assert flags["--cluster"] == "k3d"
    assert flags["--run-name"] == "ptree-test"
    assert flags["--git-url"] == K3D_URL
    assert flags["--sha"] == SHA
    assert flags["--root"] == str(k3d.work / "srv/platform.git")
    assert flags["--repo"] == str(k3d.repo)
    assert flags["--artifacts"] == str(k3d.artifacts)
    assert flags["--kubectl"].endswith("/tools/bin/kubectl")
    assert flags["--timeout"] == "10"


def test_chart_smoke_runs_after_tenancy_with_its_arguments(k3d: Harness) -> None:
    assert k3d.run() == 0
    joined = [" ".join(c) for c in k3d.fake.calls]
    tenancy = next(i for i, c in enumerate(joined) if "platform_tenancy.py e2e" in c)
    smoke = next(i for i, c in enumerate(joined) if "platform_chart_smoke.py" in c)
    assert tenancy < smoke
    argv = k3d.fake.calls[smoke]
    assert argv[:3] == [
        sys.executable,
        str(k3d.repo / "scripts/platform_chart_smoke.py"),
        "e2e",
    ]
    flags = {argv[i]: argv[i + 1] for i in range(3, len(argv), 2)}
    assert flags["--helm"].endswith("/tools/bin/helm")
    assert flags["--kubectl"].endswith("/tools/bin/kubectl")
    assert flags["--run-name"] == "ptree-test"
    assert flags["--repo"] == str(k3d.repo)
    assert flags["--artifacts"] == str(k3d.artifacts)
    assert flags["--timeout"] == "10"


def test_chart_smoke_failure_fails_the_e2e(k3d: Harness, capsys: Any) -> None:
    k3d.fake.fail["platform_chart_smoke.py e2e"] = done("", 1, "smoke boom")
    assert k3d.run() == 1
    assert "chart smoke exited 1: smoke boom" in capsys.readouterr().err
    assert_cleaned(k3d)


def test_rollouts_smoke_runs_after_tenancy(k3d: Harness, capsys: Any) -> None:
    assert k3d.run() == 0
    joined = [" ".join(c) for c in k3d.fake.calls]
    tenancy = next(i for i, c in enumerate(joined) if "platform_tenancy.py e2e" in c)
    smoke = next(i for i, c in enumerate(joined) if "platform_rollouts_smoke.py" in c)
    assert tenancy < smoke
    argv = k3d.fake.calls[smoke]
    assert argv[2] == "e2e"
    flags = {argv[i]: argv[i + 1] for i in range(3, len(argv), 2)}
    assert flags["--kubectl"].endswith("/tools/bin/kubectl")
    assert flags["--repo"] == str(k3d.repo)
    assert flags["--timeout"] == "10"


def test_admission_e2e_runs_between_tenancy_and_rollouts(
    k3d: Harness, capsys: Any
) -> None:
    assert k3d.run() == 0
    joined = [" ".join(c) for c in k3d.fake.calls]
    order = [
        next(i for i, call in enumerate(joined) if f"{name}.py e2e" in call)
        for name in (
            "platform_tenancy",
            "platform_admission",
            "platform_rollouts_smoke",
        )
    ]
    assert order == sorted(order)
    argv = k3d.fake.calls[order[1]]
    flags = {argv[i]: argv[i + 1] for i in range(3, len(argv), 2)}
    assert flags["--kubectl"].endswith("/tools/bin/kubectl")
    assert flags["--timeout"] == "10" and "--kubeconfig" in flags


def test_admission_e2e_failure_fails_the_e2e(k3d: Harness, capsys: Any) -> None:
    k3d.fake.fail["platform_admission.py e2e"] = done("", 1, "policy boom")
    assert k3d.run() == 1
    assert "admission e2e exited 1: policy boom" in capsys.readouterr().err
    assert_cleaned(k3d)


def test_digest_e2e_runs_after_tenancy(k3d: Harness, capsys: Any) -> None:
    assert k3d.run() == 0
    joined = [" ".join(c) for c in k3d.fake.calls]
    tenancy = next(i for i, c in enumerate(joined) if "platform_tenancy.py e2e" in c)
    digest = next(i for i, c in enumerate(joined) if "platform_digest_e2e.py" in c)
    assert tenancy < digest
    argv = k3d.fake.calls[digest]
    flags = {argv[i]: argv[i + 1] for i in range(3, len(argv), 2)}
    assert flags["--cluster"] == "k3d" and flags["--repo"] == str(k3d.repo)
    assert flags["--helm"].endswith("/tools/bin/helm")
    assert flags["--run-name"].startswith("ptree-")


def test_digest_e2e_failure_fails_the_e2e(k3d: Harness, capsys: Any) -> None:
    k3d.fake.fail["platform_digest_e2e.py e2e"] = done("", 1, "digest boom")
    assert k3d.run() == 1
    assert "digest e2e exited 1: digest boom" in capsys.readouterr().err
    assert_cleaned(k3d)


def test_rollouts_smoke_failure_fails_the_e2e(k3d: Harness, capsys: Any) -> None:
    k3d.fake.fail["platform_rollouts_smoke.py e2e"] = done("", 1, "rbac boom")
    assert k3d.run() == 1
    assert "rollouts smoke exited 1: rbac boom" in capsys.readouterr().err
    assert_cleaned(k3d)


def test_secrets_e2e_runs_between_the_chart_smoke_and_the_edge(k3d: Harness) -> None:
    assert k3d.run() == 0
    joined = [" ".join(c) for c in k3d.fake.calls]
    order = [
        next(i for i, call in enumerate(joined) if f"{name}.py e2e" in call)
        for name in ("platform_chart_smoke", "platform_secrets_e2e", "platform_edge")
    ]
    assert order == sorted(order)
    argv = k3d.fake.calls[order[1]]
    flags = {argv[i]: argv[i + 1] for i in range(3, len(argv), 2)}
    assert flags["--cluster"] == "k3d"
    assert flags["--root"] == str(k3d.work / "srv/platform.git")
    assert flags["--kubectl"].endswith("/tools/bin/kubectl")
    assert flags["--repo"] == str(k3d.repo)
    assert flags["--timeout"] == "10"


def test_secrets_e2e_failure_fails_the_e2e(k3d: Harness, capsys: Any) -> None:
    k3d.fake.fail["platform_secrets_e2e.py e2e"] = done("", 1, "key boom")
    assert k3d.run() == 1
    assert "secrets e2e exited 1: key boom" in capsys.readouterr().err
    assert_cleaned(k3d)


def test_edge_e2e_runs_last_with_its_arguments(k3d: Harness) -> None:
    assert k3d.run() == 0
    joined = [" ".join(c) for c in k3d.fake.calls]
    smoke = next(i for i, c in enumerate(joined) if "platform_chart_smoke.py" in c)
    edge = next(i for i, c in enumerate(joined) if "platform_edge.py" in c)
    assert smoke < edge
    argv = k3d.fake.calls[edge]
    script = str(k3d.repo / "scripts/platform_edge.py")
    assert argv[:3] == [sys.executable, script, "e2e"]
    flags = {argv[i]: argv[i + 1] for i in range(3, len(argv), 2)}
    assert flags["--cluster"] == "k3d"
    assert flags["--root"] == str(k3d.work / "srv/platform.git")
    assert flags["--kubectl"].endswith("/tools/bin/kubectl")
    assert flags["--repo"] == str(k3d.repo)
    assert flags["--timeout"] == "10"


def test_edge_e2e_failure_fails_the_e2e(k3d: Harness, capsys: Any) -> None:
    k3d.fake.fail["platform_edge.py e2e"] = done("", 1, "edge boom")
    assert k3d.run() == 1
    assert "edge e2e exited 1: edge boom" in capsys.readouterr().err
    assert_cleaned(k3d)


def test_the_canary_run_has_only_the_canary_phase(k3d: Harness) -> None:
    assert k3d.run("--canary") == 0
    joined = [" ".join(call) for call in k3d.fake.calls]
    phases = [c for c in joined if ".py e2e " in c]
    assert len(phases) == 1 and "platform_canary_e2e.py e2e" in phases[0]
    argv = next(c for c in k3d.fake.calls if "platform_canary_e2e.py" in " ".join(c))
    flags = {argv[i]: argv[i + 1] for i in range(3, len(argv), 2)}
    assert flags["--helm"].endswith("/tools/bin/helm")
    assert flags["--kubectl"].endswith("/tools/bin/kubectl")
    assert flags["--repo"] == str(k3d.repo)
    assert flags["--root"] == str(k3d.work / "srv/platform.git")
    assert flags["--timeout"] == "10" and "--kubeconfig" in flags


def test_the_other_runs_have_no_canary_phase(k3d: Harness) -> None:
    assert k3d.run() == 0
    assert k3d.fake.ran("platform_canary_e2e.py") == 0


def test_a_phase_that_takes_too_long_shows_its_output(
    k3d: Harness, capsys: Any
) -> None:
    late = subprocess.TimeoutExpired(["x"], 1, output="canary: v1 is stable")
    k3d.fake.fail["platform_canary_e2e.py e2e"] = late
    assert k3d.run("--canary") == 3
    captured = capsys.readouterr()
    assert "canary: v1 is stable" in captured.out
    assert "canary e2e failed" in captured.err


def test_tenancy_e2e_runner_errors_are_tool_errors(k3d: Harness, capsys: Any) -> None:
    k3d.fake.fail["platform_tenancy.py e2e"] = subprocess.TimeoutExpired(["x"], 1)
    assert k3d.run() == 3
    assert "tenancy e2e failed" in capsys.readouterr().err
    assert_cleaned(k3d)


def test_teardown_removes_labelled_containers_before_and_networks_after(
    k3d: Harness,
) -> None:
    assert k3d.run() == 0
    joined = [" ".join(call) for call in k3d.fake.calls]
    label = "label=vilna.io/e2e-run=ptree-test"

    def index(needle: str) -> int:
        return next(i for i, call in enumerate(joined) if needle in call)

    ps = index(f"docker ps -aq --filter {label}")
    rm = index("docker rm -f c1 c2")
    delete = index("cluster delete ptree-test")
    ls = index(f"docker network ls -q --filter {label}")
    net = index("docker network rm n1")
    assert ps < rm < delete < ls < net


def test_teardown_skips_removal_when_nothing_is_labelled(k3d: Harness) -> None:
    k3d.fake.containers = ""
    k3d.fake.networks = ""
    assert k3d.run() == 0
    assert k3d.fake.ran("docker rm -f") == 0
    assert k3d.fake.ran("docker network rm") == 0


def test_teardown_reports_docker_failures(k3d: Harness, capsys: Any) -> None:
    k3d.fake.fail["docker ps -aq"] = done("", 1, "docker down")
    k3d.fake.fail["docker network ls"] = done("", 1, "docker down")
    assert k3d.run() == 3
    err = capsys.readouterr().err
    assert "docker ps -aq" in err and "docker network ls" in err
    assert k3d.fake.ran("cluster delete ptree-test") == 1


def test_keep_skips_the_label_cleanup(k3d: Harness) -> None:
    assert k3d.run("--keep") == 0
    assert k3d.fake.ran("docker ps -aq") == 0
