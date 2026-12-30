"""Commands of the local cluster against scripted tools (E10, S36.32).

Git is real, so the snapshot that Argo CD reads is checked too; docker, k3d, helm and
kubectl are scripted.
"""

from __future__ import annotations

import http.server
import importlib
import json
import os
import re
import signal
import subprocess
import threading
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_platform_tree_support import ROOT, pt

pl = importlib.import_module("platform_local")
lc = importlib.import_module("platform_local_config")
START = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
DIGEST = "sha256:" + "d" * 64
NAME = "vilna-local"
PAGES = {
    "website.localhost": "<html>",
    "crm.localhost": "<HTML>",
    "api.localhost": '{"service": "local-api"}',
}
REFUSAL = "ValidatingAdmissionPolicy 'vilna-tenancy-secrets' denied the request"
CONTROLLER_YAML = (
    "kind: Deployment\nmetadata: {name: controller}\napiVersion: apps/v1\n"
)
Answer = str | Exception | Callable[[list[str], str | None], str]


def application(name: str, **status: Any) -> dict[str, Any]:
    """An Application that Argo CD synced a minute after the start of the test."""
    ready = {
        "sync": {"status": "Synced"},
        "health": {"status": "Healthy"},
        "reconciledAt": (START + timedelta(hours=1)).isoformat(),
    }
    return {"metadata": {"name": name}, "status": {**ready, **status}}


class World:
    """The tools, the clock and the answers of one test."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.calls: list[tuple[list[str], str | None]] = []
        self.answers: dict[str, Answer] = {}
        self.time = 0.0
        self.state = "absent"
        self.apps: dict[str, dict[str, Any]] = {}
        self.pages: dict[str, tuple[int, str]] = {
            host: (200, body) for host, body in PAGES.items()
        }
        self.programs = {"git", "docker"}
        self.busy: set[int] = set()
        self.executed: list[Any] = []
        self.system = "Linux"

    def run(
        self,
        argv: list[str],
        *,
        timeout: float,
        input_text: str | None = None,
        env: Any = None,
    ) -> subprocess.CompletedProcess[str]:
        assert timeout > 0
        if argv[0] == "git":
            return subprocess.run(
                argv, text=True, capture_output=True, check=False, env=env
            )
        self.calls.append((list(argv), input_text))
        line = " ".join(argv)
        for text, answer in self.answers.items():
            if text in line:
                if isinstance(answer, Exception):
                    return subprocess.CompletedProcess(argv, 1, "", str(answer))
                out = answer if isinstance(answer, str) else answer(argv, input_text)
                return subprocess.CompletedProcess(argv, 0, out, "")
        return subprocess.CompletedProcess(argv, 0, self.default(argv, line), "")

    def default(self, argv: list[str], line: str) -> str:
        """What the tools answer when everything works."""
        if "k3d cluster" in line:
            return self.cluster(argv)
        if "k3d kubeconfig write" in line:
            Path(argv[argv.index("--output") + 1]).touch()
        if argv[:2] == ["docker", "push"]:
            return f"local: digest: {DIGEST} size: 1234\n"
        if argv[:2] == ["docker", "stats"]:
            rows = (f"k3d-{NAME}-server-0", f"{NAME}-registry", "other")
            return "".join(f"{row}\t1GiB / 15GiB\n" for row in rows)
        if "helm pull" in line:
            folder = Path(argv[argv.index("--untardir") + 1])
            folder /= argv[argv.index("pull") + 1].split("@")[0].split("/")[-1]
            folder.mkdir()
            (folder / "values.yaml").write_text("{}\n", encoding="utf-8")
        if "get applications.argoproj.io -o json" in line:
            return json.dumps({"items": self.applications()})
        return ""

    def cluster(self, argv: list[str]) -> str:
        """The part of k3d."""
        action = argv[2]
        if action == "list":
            running = int(self.state == "running")
            mine = [{"name": NAME, "serversRunning": running}]
            other = [{"name": "other", "serversRunning": 1}]
            return json.dumps(other + (mine if self.state != "absent" else []))
        states = {"create": "running", "start": "running", "stop": "stopped"}
        self.state = states.get(action, "absent")
        return ""

    def applications(self) -> list[dict[str, Any]]:
        """Every Application of the snapshot, ready unless a test says otherwise."""
        tree = self.root / pl.STATE_DIR / NAME / "srv" / pl.REPOSITORY
        names = {"root", *pt._addon_dirs(tree), *pt._tenancy_apps(tree)}
        names |= {f"{path.name}-local" for path in (tree / "services").glob("*")}
        found = [self.apps.get(name, application(name)) for name in sorted(names)]
        return [self.synced(item) for item in found]

    def synced(self, app: dict[str, Any]) -> dict[str, Any]:
        """The application at the newest commit, unless a test names another one."""
        git = pt._git_argv(self.tree)
        head = {"revision": pt._commit_sha(self.run, git, "test")}
        status = app["status"]
        operation = {"phase": "Succeeded", **status.get("operationState", {})}
        operation["syncResult"] = {**head, **operation.get("syncResult", {})}
        sync = {**head, **status["sync"]}
        return {**app, "status": {**status, "sync": sync, "operationState": operation}}

    def http(self, host: str, _port: int, path: str = "/") -> tuple[int, str]:
        if path == "/api/users":
            return self.pages.get(path, (200, pl.DEMO_EMAIL))
        status, body = self.pages[host]
        if status == 0:
            raise OSError(body)
        return status, body

    def tick(self, seconds: float) -> None:
        self.time += seconds

    def which(self, name: str) -> str | None:
        return f"/usr/bin/{name}" if name in self.programs else None

    def deps(self) -> Any:
        return pl.Deps(
            runner=self.run,
            sleep=self.tick,
            monotonic=lambda: self.time,
            now=lambda: START + timedelta(seconds=self.time),
            which=self.which,
            http=self.http,
            port_free=lambda port: port not in self.busy,
            password=lambda: "generated-password",
            machine=lambda: self.system,
            execute=lambda *args: self.executed.append(args),
        )

    def lines(self) -> list[str]:
        """The commands without the paths of the tools."""
        return [" ".join([Path(argv[0]).name, *argv[1:]]) for argv, _ in self.calls]

    def sent(self, text: str) -> list[str]:
        """The input of every call whose input contains ``text``."""
        return [given for _, given in self.calls if given and text in given]

    @property
    def tree(self) -> Path:
        return self.root / pl.STATE_DIR / NAME / "srv" / pl.REPOSITORY


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """A copy of the repository by links, with both checkouts beside it."""
    root = tmp_path / "bootstrap"
    root.mkdir()
    for name in ("platform", "local", "charts", "scripts", "Dockerfile", "tests"):
        (root / name).symlink_to(ROOT / name)
    (tmp_path / "crm").mkdir()
    (tmp_path / "crm/Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    crm_chart(tmp_path)
    monkeypatch.setattr(pl, "ROOT", root)
    monkeypatch.setattr(pt, "bootstrap", lambda *_args: print("bootstrap"))
    found = World(root)
    pins = pl.hashlib.sha256((ROOT / pt.PINS_PATH).read_bytes()).hexdigest()[:12]
    home = root / pl.STATE_DIR / f"tools-{pins}" / "bin"
    home.mkdir(parents=True)
    for name in (*pl.TOOLS, "tilt"):
        (home / name).touch()
    return found


def main(
    world: World, capsys: pytest.CaptureFixture[str], *argv: str
) -> tuple[int, dict[str, Any], str]:
    """Run one command; return its exit code, its last line and its messages."""
    code = pl.main(list(argv), world.deps())
    out, err = capsys.readouterr()
    lines = out.strip().splitlines()
    return code, json.loads(lines[-1]) if lines else {}, err


# ------------------------------------------------------------- prerequisites


def test_a_missing_program_is_named_and_nothing_starts(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.programs = {"git"}
    code, last, err = main(world, capsys, "up")
    assert (code, last["status"]) == (2, "failed")
    assert "docker is not installed, see https://" in err
    assert world.calls == []


def test_an_engine_that_does_not_run_is_named(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.answers["docker version"] = OSError("no socket")
    code, _, err = main(world, capsys, "up")
    assert code == 2 and "its engine does not answer" in err


def test_other_systems_bring_their_own_tools(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.system = "Darwin"
    code, _, err = main(world, capsys, "tilt")
    assert code == 2
    assert all(f"{name} is not installed" in err for name in ("helm", "k3d", "tilt"))
    world.programs |= {"helm", "k3d", "kubectl"}
    assert main(world, capsys, "stop")[0] == 0
    assert world.lines()[-1].startswith("k3d cluster list")


def test_linux_downloads_the_pinned_tools_once(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = next((world.root / pl.STATE_DIR).glob("tools-*/bin"))
    (folder / "k3d").unlink()
    assert main(world, capsys, "stop")[0] == 0
    line = next(item for item in world.lines() if "install-tools" in item)
    assert line.endswith("--only k3d")


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (("stop", "--name", "Bad_Name"), "malformed"),
        (("stop", "--checkout", "crm"), "SERVICE=DIRECTORY"),
        (("up", "--services", "nope"), "unknown service nope"),
        (("up", "--with", "redis"), "unknown add-on redis"),
    ],
)
def test_wrong_arguments(
    world: World,
    capsys: pytest.CaptureFixture[str],
    argv: tuple[str, ...],
    message: str,
) -> None:
    code, _, err = main(world, capsys, *argv)
    assert code == 2 and message in err


# ---------------------------------------------------------------------- start


def test_up_starts_everything_and_measures_it(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    code, last, err = main(world, capsys, "up", "--http-port", "8080")
    assert code == 0, err
    assert last["services"] == ["website", "crm"] and last["skipped"] == []
    assert last["memory"] == {
        f"k3d-{NAME}-server-0": "1GiB",
        f"{NAME}-registry": "1GiB",
    }
    phases = {"cluster", "platform", "api", "website", "crm", "hosts", "total"}
    assert set(last["seconds"]) == phases
    state = world.tree.parents[1]
    saved = json.loads((state / "measurements.json").read_text("utf-8"))
    assert saved["services"] == ["website", "crm"]
    config = yaml.safe_load((state / "k3d.yaml").read_text("utf-8"))
    assert config["ports"][0]["port"].startswith("127.0.0.1:8080:")
    website = yaml.safe_load(
        (world.tree / "services/website/values-generated.yaml").read_text("utf-8")
    )
    url = website["runtimeConfig"]["graphqlApiUrl"]
    assert url == "http://localhost:8080/graphql"
    assert "released" in err


def test_a_checkout_is_built_and_uses_its_own_chart(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(world, capsys, "up", "--services", "crm")[0] == 0
    [build] = [item for item in world.lines() if item.startswith("docker build")]
    assert "--target serving" in build and "/vilnacrm-org/crm:local" in build
    assert any("helm dependency build" in item for item in world.lines())
    chart = world.tree / "services/crm"
    text = (chart / "Chart.yaml").read_text("utf-8")
    assert yaml.safe_load(text) == {"name": "crm"}
    values = yaml.safe_load((chart / "values-generated.yaml").read_text("utf-8"))
    assert values["vilna-service"]["image"]["digest"] == DIGEST
    assert values["runtimeConfig"]["apiBaseUrl"] == "http://api.localhost"
    [text] = world.sent('"kind": "Application"')
    spec = json.loads(text)["spec"]
    assert spec["project"] == spec["destination"]["namespace"] == "crm-test"
    assert spec["source"]["repoURL"] == pl.GIT_URL
    assert spec["source"]["helm"]["valueFiles"][-1] == "values-generated.yaml"


def test_a_checkout_without_a_chart_is_refused(
    world: World, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    (tmp_path / "website").mkdir()
    (tmp_path / "website/Dockerfile").touch()
    code, _, err = main(world, capsys, "up", "--services", "website")
    assert code == 2 and "has no Chart.yaml" in err


def test_a_push_without_a_digest_fails(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.answers["docker push"] = "nothing"
    code, _, err = main(world, capsys, "up", "--services", "crm")
    assert code == 3 and "printed no digest" in err


def test_a_missing_checkout_is_reported_with_its_repository(
    world: World, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    services = yaml.safe_load((ROOT / "local/services.yaml").read_text("utf-8"))
    del services["services"]["crm"]["released"]
    file = tmp_path / "services.yaml"
    file.write_text(yaml.safe_dump(services, sort_keys=False), encoding="utf-8")
    (tmp_path / "crm/Dockerfile").unlink()
    argv = ("up", "--services-file", str(file))
    code, last, err = main(world, capsys, *argv)
    assert code == 0 and last["skipped"] == ["crm"]
    assert "git clone https://github.com/VilnaCRM-Org/crm.git ../crm" in err
    code, _, err = main(world, capsys, *argv, "--services", "crm")
    assert code == 2 and "no checkout of VilnaCRM-Org/crm" in err


def test_without_any_service_nothing_starts(
    world: World, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    file = str(ROOT / "tests/fixtures/local/missing.yaml")
    services = yaml.safe_load(Path(file).read_text("utf-8"))
    del services["services"]["probe-svc"]
    only = tmp_path / "only.yaml"
    only.write_text(yaml.safe_dump(services), encoding="utf-8")
    code, _, err = main(world, capsys, "up", "--services-file", str(only))
    assert code == 2 and "no service to start" in err


def test_busy_ports_are_named(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.busy = {80, 5111}
    code, _, err = main(world, capsys, "up")
    assert code == 2
    assert "port 80 is in use; choose another one with HTTP_PORT=" in err
    assert "REGISTRY_PORT=" in err


def test_a_second_start_keeps_the_cluster_and_the_other_service(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(world, capsys, "up", "--services", "crm")[0] == 0
    assert main(world, capsys, "stop")[0] == 0
    world.answers["get crd/applications.argoproj.io"] = "crd"
    world.answers["get applications.argoproj.io/root"] = "root"
    world.answers[f"get secret {pl.DEMO_SECRET}"] = "secret"
    world.calls.clear()
    code, _, err = main(world, capsys, "up", "--services", "website")
    assert code == 0 and "bootstrap" not in err
    assert "k3d cluster start vilna-local" in world.lines()
    assert not world.sent("generated-password")
    edge = world.tree / pt.ADDONS_DIR / "edge/values-local.yaml"
    listeners = yaml.safe_load(edge.read_text("utf-8"))["gateway"]["listeners"]
    assert {"crm", "website"} <= set(listeners)


def test_a_cluster_without_its_files_is_refused(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.state = "running"
    code, _, err = main(world, capsys, "up")
    assert code == 2 and "make stack-down" in err


def test_an_application_that_never_gets_ready(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    refusal = [{"type": "OtherWarning"}, {"type": "ComparisonError", "message": "bad"}]
    world.apps["edge"] = application(
        "edge", health={"status": "Degraded"}, conditions=refusal
    )
    code, _, err = main(world, capsys, "up", "--timeout", "30")
    assert code == 1 and "not Synced and Healthy: " in err
    assert "ComparisonError: bad" in err
    # Argo CD keeps such a result for minutes; it is asked again after 15 seconds.
    again = [line for line in world.lines() if "annotate" in line and " edge " in line]
    assert len(again) == 1
    world.apps["edge"] = application("edge", health={"status": "Degraded"})
    assert main(world, capsys, "up", "--timeout", "30")[0] == 1


@pytest.mark.parametrize(
    ("page", "message"),
    [((503, "busy"), "answers 503"), ((0, "refused"), "answers 0")],
)
def test_a_host_that_does_not_answer(
    world: World,
    capsys: pytest.CaptureFixture[str],
    page: tuple[int, str],
    message: str,
) -> None:
    world.pages["crm.localhost"] = page
    code, _, err = main(world, capsys, "up", "--timeout", "10")
    assert code == 1 and f"http://crm.localhost {message}" in err


# ------------------------------------------------------------------ data tier


def with_data_add_ons(world: World) -> None:
    """Give the checkout the add-ons of the open pull requests."""
    (world.root / "platform").unlink()
    pl.shutil.copytree(ROOT / "platform", world.root / "platform")
    values = {
        "kafka": {},
        "databases": {"databases": {"core": {"namespace": "core-service"}}},
        "valkey": {"users": {"cache": [{"name": "a"}]}},
        "flags": {},
    }
    for name, content in values.items():
        folder = world.root / pt.ADDONS_DIR / name
        if not folder.is_dir():
            folder.mkdir()
            (folder / "values.yaml").write_text(yaml.safe_dump(content), "utf-8")
            (folder / "values-local.yaml").write_text("enabled: false\n", "utf-8")


def test_add_ons_that_are_not_there_yet_are_skipped(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pl.ld, "expand", lambda _root, wanted: ([], sorted(wanted)))
    code, _, err = main(world, capsys, "up", "--services", "website", "--with", "kafka")
    assert code == 0 and "add-on kafka is not in this checkout yet; skipped" in err


def test_the_data_tier_gets_generated_secrets_once(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    with_data_add_ons(world)
    argv = ("up", "--services", "website", "--with", "kafka,databases,valkey")
    code, _, err = main(world, capsys, *argv)
    assert code == 0, err
    folder = world.tree / pt.ADDONS_DIR
    databases = yaml.safe_load((folder / "databases/values-local.yaml").read_text())
    sealed = databases["databases"]["core"]["encryptedPassword"]
    assert databases["cluster"]["enabled"] is True and len(sealed) > 100
    assert len(world.sent("kafka-admin")) == len(world.sent("valkey-acl")) == 1
    assert len(world.sent("sealing-key-bootstrap")) == 1
    assert len(world.sent("core-login")) == 1
    # Nothing that was generated is in the repository that the cluster serves.
    grep = ["git", "-C", str(world.tree), "grep", "-q", "generated-password"]
    assert subprocess.run(grep, check=False).returncode == 1
    world.answers["get secret kafka-admin"] = "secret"
    world.answers["get secret valkey-acl"] = "secret"
    world.calls.clear()
    # The second start does not name the add-ons and still keeps them.
    assert main(world, capsys, "up", "--services", "website")[0] == 0
    assert not world.sent("kafka-admin") and not world.sent("sealing-key-bootstrap")
    again = yaml.safe_load((folder / "databases/values-local.yaml").read_text())
    assert again == databases


def test_the_services_reach_the_one_namespace_of_the_flags(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    with_data_add_ons(world)
    file = world.tree / "platform/tenancy/values.yaml"
    before = yaml.safe_load((ROOT / "platform/tenancy/values.yaml").read_text("utf-8"))
    assert main(world, capsys, "up", "--services", "website")[0] == 0
    assert yaml.safe_load(file.read_text("utf-8")) == before
    argv = ("up", "--services", "website", "--with", "flags")
    assert main(world, capsys, *argv)[0] == 0
    before["classes"]["flags"]["shared"] = True
    assert yaml.safe_load(file.read_text("utf-8")) == before


def test_test_checks_the_label_of_the_generated_secrets(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    with_data_add_ons(world)
    argv = ("up", "--services", "website", "--with", "kafka,databases")
    assert main(world, capsys, *argv)[0] == 0
    monkeypatch.setattr(pl, "check_policies", lambda _run: None)
    world.answers["get secret"] = "true"
    code, _, err = main(world, capsys, "test")
    assert code == 0 and "the Secrets of databases have the label" in err
    world.answers["get secret core-login"] = "<no value>"
    world.answers = dict(reversed(world.answers.items()))
    code, _, err = main(world, capsys, "test")
    assert code == 1 and "Secret databases/core-login lacks" in err


# -------------------------------------------------------------- other commands


def running(
    world: World, capsys: pytest.CaptureFixture[str], services: str = "website,crm"
) -> None:
    code, _, err = main(world, capsys, "up", "--services", services)
    assert code == 0, err
    world.calls.clear()


def refuse_secrets(argv: list[str], text: str | None) -> str:
    """The admission policy: a Secret with data does not pass."""
    assert argv[argv.index("--as") + 1] == pl.CONTROLLER
    return "" if json.loads(text or "{}")["stringData"] == {} else "admitted"


def test_test_checks_hosts_seed_and_policy(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    code, _, err = main(world, capsys, "test")
    assert code == 2 and "make stack-up" in err
    running(world, capsys)
    world.answers["create --dry-run=server"] = refuse_secrets
    code, _, err = main(world, capsys, "test")
    assert code == 1 and "was admitted" in err
    refused = pt.ToolError(f"from-a-repository: {REFUSAL}")
    results: list[Any] = ["", refused]
    original = pt.Kube.run

    def answer(kube: Any, *args: str, **more: Any) -> str:
        if "--dry-run=server" not in args:
            return original(kube, *args, **more)
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(pt.Kube, "run", answer)
    code, last, _ = main(world, capsys, "test")
    assert code == 0 and last["services"] == ["website", "crm"]
    results = [pt.ToolError("the API server is gone")]
    assert main(world, capsys, "test")[0] == 3
    results = [pt.ToolError(f"without-data: {REFUSAL}")]
    assert main(world, capsys, "test")[0] == 3
    world.pages["/api/users"] = (200, "[]")
    code, _, err = main(world, capsys, "test")
    assert code == 1 and "no seed data" in err


def test_deploy_prints_the_object_that_tilt_follows(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    running(world, capsys, "website")
    code, _, err = main(world, capsys, "deploy", "crm")
    assert code == 2 and "make stack-up SERVICES=crm" in err
    world.answers["get rollouts website -o yaml"] = "kind: Rollout"
    assert pl.main(["deploy", "website", "--print-object"], world.deps()) == 0
    assert capsys.readouterr().out == "kind: Rollout\n"
    assert main(world, capsys, "deploy", "website")[1]["status"] == "ok"


def test_a_platform_that_does_not_start_shows_its_pods(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def bootstrap(_tree: Path, _env: str, _helm: str, kube: Any) -> None:
        """The wait of the real one, which runs out of time."""
        kube.retry("rollout", "status", "deployment.apps/argocd-redis", deadline=0)

    monkeypatch.setattr(pt, "bootstrap", bootstrap)
    world.answers["rollout status deployment.apps/argocd-redis"] = OSError("late")
    world.answers["get events"] = "Failed to pull image: 429"
    code, _, err = main(world, capsys, "up", "--services", "website")
    assert code == 3 and "did not finish" in err and "pull image: 429" in err
    pods = [argv for argv, _ in world.calls if "pods,jobs" in argv]
    assert len(pods) == 1 and pt.ARGOCD_NAMESPACE in pods[0]


def failed(started: str) -> dict[str, Any]:
    results = [
        {"kind": "Job", "name": "migrate", "hookPhase": "Failed", "message": "exit 3"},
        {"kind": "Secret", "name": "s", "status": "SyncFailed", "message": "denied"},
        {"kind": "Service", "name": "ok", "status": "Synced"},
    ]
    operation = {"phase": "Failed", "message": "one or more tasks failed"}
    sync = {"syncResult": {"resources": results}, "startedAt": started}
    return {"operationState": {**operation, **sync}, "sync": {"status": "OutOfSync"}}


def test_a_failed_hook_fails_at_once_with_its_name(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    running(world, capsys, "website")
    later = (START + timedelta(minutes=1)).isoformat()
    world.apps["website-local"] = application("website-local", **failed(later))
    world.answers["get pods --sort-by"] = OSError("no answer")
    before = world.time
    code, _, err = main(world, capsys, "deploy", "website")
    # Only the second before the refresh, which Argo CD needs to look newer.
    assert code == 1 and world.time == before + 1
    assert "Job/migrate: exit 3" in err and "Secret/s: denied" in err
    assert "Service/ok" not in err and "no diagnostics" in err
    code, _, err = main(world, capsys, "up", "--services", "website")
    assert code == 1 and "could not install website-local" in err


def test_the_log_of_the_newest_failed_hook_comes_last_and_whole(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    """The failed Jobs of older releases stay for a day, also with long logs."""
    running(world, capsys, "website")
    later = (START + timedelta(minutes=1)).isoformat()
    world.apps["website-local"] = application("website-local", **failed(later))
    names = [f"pod/migrate-{number}" for number in range(pl.SHOWN_PODS + 2)]
    world.answers["get pods --sort-by=.metadata.creationTimestamp"] = "\n".join(names)
    for name in names:
        lines = [f"{name} line {number} {'x' * 60}" for number in range(40)]
        world.answers[f"logs {name} "] = "\n".join(lines)
    world.answers[f"logs {names[-2]} "] = OSError("container is creating")
    code, _, err = main(world, capsys, "deploy", "website")
    assert code == 1 and "no diagnostics: " in err
    assert all(f"{names[-1]} line {number} " in err for number in range(40))
    # The list of the pods stands before the logs, so only a line of a log counts.
    assert err.index(f"{names[-3]} line 0 ") < err.index(f"{names[-1]} line 0 ")
    # The oldest pods are left out.
    assert f"{names[1]} " not in err and f"{names[2]} " in err


def test_a_service_may_need_a_moment(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    running(world, capsys, "website")
    slow = [application("website-local", health={"status": "Progressing"})]
    listed = world.applications

    def once() -> list[dict[str, Any]]:
        return slow and [slow.pop()] or listed()

    world.applications = once  # type: ignore[method-assign]
    before = world.time
    assert main(world, capsys, "deploy", "website")[0] == 0
    assert world.time == before + 1 + pt.POLL_SECONDS


def test_an_older_failure_does_not_count() -> None:
    old = application("x", **failed((START - timedelta(hours=1)).isoformat()))
    assert pl.failed_operation(old, START) is None
    bare = application("x", **failed(START.isoformat()))
    del bare["status"]["operationState"]["syncResult"]
    assert pl.failed_operation(bare, START) == "one or more tasks failed"
    bare["status"]["operationState"]["phase"] = "Running"
    assert pl.failed_operation(bare, START) is None
    assert pl.failed_operation(application("x"), START) is None


def test_a_chart_that_does_not_render(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    running(world, capsys, "website")
    world.answers["helm template website"] = ValueError("schema")
    code, _, err = main(world, capsys, "deploy", "website")
    assert code == 1 and "chart of website does not render" in err


def test_remove_logs_and_password(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    running(world, capsys, "website")
    assert main(world, capsys, "remove", "website")[0] == 0
    assert any(
        "delete applications.argoproj.io/website-local" in item
        for item in world.lines()
    )
    for service, space in (("website", "website-test"), ("api", "local-api")):
        assert main(world, capsys, "logs", service)[0] == 0
        # kubectl refuses an empty selector.
        assert f"--namespace {space} logs --selector !vilna" in world.lines()[-1]
    world.answers["go-template"] = "generated-password"
    assert pl.main(["password"], world.deps()) == 0
    first = capsys.readouterr().out.splitlines()[0]
    assert first == f"{pl.DEMO_EMAIL} generated-password"


def test_passwords_are_what_the_stores_accept() -> None:
    made = {pl.Deps().password() for _ in range(200)}
    assert len(made) == 200
    assert all(re.fullmatch("[A-Za-z0-9]{32}", item) for item in made)


def test_a_hook_after_the_installation_counts(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    """A PostSync Job runs when the Application is already Synced and Healthy."""
    running(world, capsys, "website")
    later = (START + timedelta(minutes=1)).isoformat()
    state = {**failed(later), "sync": {"status": "Synced"}}
    world.apps["website-local"] = application("website-local", **state)
    code, _, err = main(world, capsys, "deploy", "website")
    assert code == 1 and "Job/migrate: exit 3" in err
    state["operationState"]["phase"] = "Running"
    code, _, err = main(world, capsys, "deploy", "website", "--timeout", "10")
    assert code == 1 and "not Synced and Healthy" in err


def job(*conditions: dict[str, str]) -> str:
    """A Job as kubectl prints it."""
    return json.dumps({"status": {"conditions": list(conditions)}})


def test_a_hook_that_argo_cd_wrongly_calls_successful(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    """Its cache may hold the Job of an earlier sync with the same, fixed name."""
    running(world, capsys, "website")
    hook = {"kind": "Job", "name": "migrate", "namespace": "website-test"}
    results = [{**hook, "hookType": "PostSync"}, {**hook, "name": "plain"}]
    operation = {"syncResult": {"resources": [{"kind": "Service"}, *results]}}
    world.apps["website-local"] = application("website-local", operationState=operation)
    ask = "--namespace website-test get jobs.batch/migrate"
    broken = {"type": "Failed", "status": "True", "message": "exit 3"}
    world.answers[ask] = job(broken)
    code, _, err = main(world, capsys, "deploy", "website")
    assert code == 1 and "Job/migrate: exit 3" in err
    world.answers[ask] = job({**broken, "status": "False"})
    code, _, err = main(world, capsys, "deploy", "website", "--timeout", "10")
    assert code == 1 and "not Synced and Healthy" in err
    world.answers[ask] = job({"type": "Complete", "status": "True"})
    assert main(world, capsys, "deploy", "website")[0] == 0
    assert not any("jobs.batch/plain" in line for line in world.lines())


def test_a_hook_job_that_is_gone_counts_as_done(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    """HookSucceeded of the library chart deletes it, so nothing is left to check."""
    running(world, capsys, "website")
    hook = {"kind": "Job", "name": "website-migrate-0123456789", "hookType": "PreSync"}
    results = [{**hook, "namespace": "website-test"}]
    operation = {"syncResult": {"resources": results}}
    world.apps["website-local"] = application("website-local", operationState=operation)
    ask = "--namespace website-test get jobs.batch/website-migrate-0123456789"
    world.answers[ask] = ""
    assert main(world, capsys, "deploy", "website")[0] == 0
    assert any(ask in line for line in world.lines())


@pytest.mark.parametrize("phase", ["Failed", "Succeeded"])
def test_a_change_of_a_hook_alone_starts_a_sync(
    world: World, capsys: pytest.CaptureFixture[str], phase: str
) -> None:
    """Argo CD does not compare hooks, so its last operation is of an older commit."""
    running(world, capsys, "website")
    git = pt._git_argv(world.tree)
    old = {"revision": pt._commit_sha(world.run, git, "test")}
    state = failed((START - timedelta(hours=1)).isoformat())["operationState"]
    operation = {**state, "phase": phase, "syncResult": old}
    world.apps["website-local"] = application("website-local", operationState=operation)

    def works(_argv: list[str], _text: str | None) -> str:
        world.apps.clear()
        return ""

    world.answers["patch applications.argoproj.io/website-local"] = works
    assert main(world, capsys, "deploy", "website")[0] == 0
    [line] = [item for item in world.lines() if " patch " in item]
    assert '"operation"' in line and '"prune": true' in line


@pytest.mark.parametrize("revision", ["old", ""])
def test_the_version_before_does_not_count(
    world: World, capsys: pytest.CaptureFixture[str], revision: str
) -> None:
    """Argo CD may look at the old commit once more after this deployment began."""
    running(world, capsys, "website")
    if revision:
        revision = pt._commit_sha(world.run, pt._git_argv(world.tree), "test")
    sync = {"status": "Synced", "revision": revision}
    world.apps["website-local"] = application("website-local", sync=sync)
    code, _, err = main(world, capsys, "deploy", "website", "--timeout", "10")
    assert code == 1 and "not Synced and Healthy" in err
    assert not any(" patch " in line for line in world.lines())


def test_a_refused_service_changes_nothing(
    world: World, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    (world.root / "platform").unlink()
    pl.shutil.copytree(ROOT / "platform", world.root / "platform")
    (world.root / pt.PROJECTS_DIR / "user-service-test.yaml").unlink()
    running(world, capsys, "website")
    edge = world.tree / "platform/addons/edge/values-local.yaml"
    before = edge.read_text("utf-8")
    (tmp_path / "user-service").mkdir()
    (tmp_path / "user-service/Dockerfile").write_text("FROM scratch\n", "utf-8")
    code, _, err = main(world, capsys, "up", "--services", "user-service")
    assert code == 2 and "platform/tenancy/tenants" in err
    assert edge.read_text("utf-8") == before
    running(world, capsys, "website")


def test_a_failed_create_leaves_nothing(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    """k3d lists no cluster of which only the registry exists."""
    world.answers["k3d cluster create"] = OSError("no space left")
    assert main(world, capsys, "up")[0] == 3
    assert f"k3d cluster delete {NAME}" in world.lines()[-1]
    world.answers["k3d cluster delete"] = OSError("no engine")
    code, _, err = main(world, capsys, "up")
    assert code == 3 and "no space left" in err


def test_the_ports_belong_to_the_cluster(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    website = ("--services", "website")
    assert main(world, capsys, "up", *website, "--http-port", "8080")[0] == 0
    _, _, err = main(world, capsys, "up", *website)
    assert "http://website.localhost:8080 answers" in err
    for command in (("up", *website), ("test",)):
        code, _, err = main(world, capsys, *command, "--http-port", "81")
        assert code == 2 and "uses HTTP_PORT=8080 and REGISTRY_PORT=5111" in err


def test_another_user_can_read_the_served_repository(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    """The git server in the cluster runs as its own user."""
    previous = os.umask(0o077)
    try:
        running(world, capsys, "website")
        assert os.umask(0o077) == 0o077
    finally:
        os.umask(previous)
    served = world.tree.parent
    for path in (served, world.tree, world.tree / ".git"):
        assert path.stat().st_mode & 0o005 == 0o005
    assert (world.tree / ".git/HEAD").stat().st_mode & 0o004
    assert served.parent.stat().st_mode & 0o777 == 0o700


def crm_chart(tmp_path: Path, text: str = "name: crm\n") -> Path:
    chart = tmp_path / "crm/deploy/chart"
    (chart / "files").mkdir(parents=True, exist_ok=True)
    (chart / "Chart.yaml").write_text(text, "utf-8")
    return chart


def test_a_chart_with_a_link_is_refused(
    world: World, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    link = crm_chart(tmp_path) / "files/x"
    link.symlink_to(tmp_path / "private")
    code, _, err = main(world, capsys, "up", "--services", "crm")
    assert code == 2 and "files/x is a symlink" in err
    link.unlink()
    (tmp_path / "crm/deploy").rename(tmp_path / "elsewhere")
    (tmp_path / "crm/deploy").symlink_to(tmp_path / "elsewhere")
    code, _, err = main(world, capsys, "up", "--services", "crm")
    assert code == 2 and "crm/deploy is a symlink" in err


ORG = "oci://ghcr.io/vilnacrm-org/charts"


@pytest.mark.parametrize("name", ["Chart.yaml", "Chart.lock", "requirements.yaml"])
@pytest.mark.parametrize(
    "text",
    [
        "dependencies: [{name: a, repository: 'file://../../lib'}]",
        "dependencies: [{name: a}]",
        "dependencies: [text]",
        "dependencies: text",
        f"dependencies: [{{name: a, repository: '{ORG}', Repository: 'file://../x'}}]",
        "Dependencies: [{name: a, repository: 'file://../../lib'}]",
        "dependencie\u017f: [{name: a, repository: 'file://../../lib'}]",
    ],
)
def test_a_dependency_from_elsewhere_is_refused(
    world: World,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    name: str,
    text: str,
) -> None:
    (crm_chart(tmp_path) / name).write_text(text, "utf-8")
    code, _, err = main(world, capsys, "up", "--services", "crm")
    assert code == 2 and "a dependency needs a repository" in err
    assert not any("helm dependency" in line for line in world.lines())


def test_a_dependency_of_the_organisation_is_built(
    world: World, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    text = f"name: crm\ndependencies: [{{name: a, repository: '{ORG}'}}]\n"
    lock = crm_chart(tmp_path, text) / "Chart.lock"
    lock.write_text("generated: 2026-12-24T01:02:03Z\n", "utf-8")
    assert main(world, capsys, "up", "--services", "crm")[0] == 0
    copy = (world.tree / "services/crm/Chart.lock").read_text("utf-8")
    assert '"2026-12-24T01:02:03+00:00"' in copy
    assert any("helm dependency build" in line for line in world.lines())


def test_a_checkout_of_an_unknown_service_is_refused(
    world: World, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    code, _, err = main(world, capsys, "up", "--checkout", f"webiste={tmp_path}")
    assert code == 2 and "unknown service webiste" in err and world.calls == []


def test_a_slow_start_is_the_open_question(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    def slow(_argv: list[str], _text: str | None) -> str:
        world.time += pl.LIMIT_SECONDS + 1
        return world.cluster(["k3d", "cluster", "create"])

    world.answers["k3d cluster create"] = slow
    code, last, err = main(world, capsys, "up", "--services", "website")
    assert code == 0 and last["openQuestion"] == "OQ-3" and "OQ-3" in err


def test_tilt_waits_as_long_as_the_script_and_includes_fragments() -> None:
    text = (ROOT / "Tiltfile").read_text("utf-8")
    [limit] = re.findall(r"k8s_upsert_timeout_secs=(\d+)", text)
    assert int(limit) > pl.BUILD_SECONDS + pl.Config.timeout
    assert "include(fragment)" in text and "max_parallel_updates=1" in text


def test_down_twice(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    running(world, capsys, "website")
    assert main(world, capsys, "down")[0] == 0
    assert world.state == "absent" and not world.tree.exists()
    assert main(world, capsys, "down")[0] == 0


def test_check(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (world.root / "Tiltfile").symlink_to(ROOT / "Tiltfile")
    assert main(world, capsys, "check")[0] == 0 and world.calls == []
    monkeypatch.setattr(lc, "check", lambda _root: ["local/x.yaml:1: names AWS"])
    code, _, err = main(world, capsys, "check")
    assert code == 1 and "local/x.yaml:1: names AWS" in err


def test_tilt_gets_the_cluster_and_no_aws_variable(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AWS_PROFILE", "someone")
    argv = ("tilt", "--mode", "ci", "--checkout", f"crm={world.root.parent / 'crm'}")
    assert main(world, capsys, *argv)[0] == 0
    [(program, command, env)] = world.executed
    assert Path(program).name == "tilt" and command[1] == "ci"
    assert env["VILNA_LOCAL_SERVICES"] == "website,crm" and "AWS_PROFILE" not in env
    assert env["KUBECONFIG"].endswith(f"{NAME}/kubeconfig")
    assert "--checkout" in json.loads(env["VILNA_LOCAL_ARGS"])


# --------------------------------------------------- service pull requests


def probe(name: str = "services") -> tuple[str, ...]:
    file = ROOT / f"tests/fixtures/local/{name}.yaml"
    return ("--services-file", str(file))


def stage() -> Answer:
    """What ``platform_tenancy.py stage`` leaves behind for the test tenant."""

    def write(argv: list[str], _text: str | None) -> str:
        folder = Path(argv[argv.index("--root") + 1]) / pt.PROJECTS_DIR
        website = (folder / "website-test.yaml").read_text("utf-8")
        text = website.replace("website", "probe-svc")
        (folder / "probe-svc-test.yaml").write_text(text, "utf-8")
        return ""

    return write


def test_install_deletes_its_cluster(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    world.answers["platform_tenancy.py stage"] = stage()
    monkeypatch.setattr(pl, "check_policies", lambda _run: None)
    before = signal.getsignal(signal.SIGTERM)
    world.answers["helm template argo-rollouts-crm"] = CONTROLLER_YAML
    code, last, err = main(world, capsys, "install", "probe-svc", *probe())
    assert code == 0, err
    assert last["services"] == ["probe-svc"] and world.state == "absent"
    assert signal.getsignal(signal.SIGTERM) is before
    # No add-on runs Rollouts in its namespace, so the script starts a controller.
    [line] = [item for item in world.lines() if "template argo-rollouts-" in item]
    assert "--namespace argo-rollouts-probe-svc" in line
    [text] = world.sent("name: controller")
    assert "namespace: argo-rollouts-probe-svc" in text


def test_a_broken_install_fails_and_deletes_its_cluster(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.answers["platform_tenancy.py stage"] = stage()
    world.answers["helm template argo-rollouts-crm"] = CONTROLLER_YAML
    later = (START + timedelta(minutes=1)).isoformat()
    world.apps["probe-svc-local"] = application("probe-svc-local", **failed(later))
    code, _, err = main(world, capsys, "install", "probe-svc", *probe("broken-hook"))
    assert code == 1 and "Job/migrate: exit 3" in err
    assert world.state == "absent" and not world.tree.exists()


def test_a_second_signal_does_not_stop_the_cleanup(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def cancel(_run: Any, _sources: Any) -> None:
        signal.raise_signal(signal.SIGINT)

    delete = pl.delete_cluster

    def cancelled_again(run: Any) -> None:
        signal.raise_signal(signal.SIGTERM)
        world.state = "running"
        delete(run)

    monkeypatch.setattr(pl, "_start", cancel)
    monkeypatch.setattr(pl, "delete_cluster", cancelled_again)
    with pytest.raises(SystemExit):
        main(world, capsys, "install", "probe-svc", *probe())
    assert world.state == "absent"


def test_install_needs_a_checkout_and_a_new_cluster(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = main(world, capsys, "install", "website")
    assert code == 2 and "--checkout SERVICE=DIRECTORY" in err
    world.state = "running"
    code, _, err = main(world, capsys, "install", "crm")
    assert code == 2 and "exists" in err and world.state == "running"


def test_a_signal_ends_the_install() -> None:
    with pytest.raises(SystemExit) as caught:
        pl._interrupt(signal.SIGTERM, None)
    assert caught.value.code == 128 + signal.SIGTERM


# --------------------------------------------------------------- real effects


def test_children_get_no_aws_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "x")
    script = "import os; print([k for k in os.environ if k.startswith('AWS_')])"
    argv = [pl.sys.executable, "-c", script]
    assert pl._clean_run(argv, timeout=30).stdout == "[]\n"
    given = {**os.environ, "AWS_PROFILE": "y"}
    assert pl._clean_run(argv, timeout=30, env=given).stdout == "[]\n"
    script = "import os; print(os.environ['BUILDX_NO_DEFAULT_ATTESTATIONS'])"
    assert pl._clean_run([*argv[:-1], script], timeout=30).stdout == "1\n"


def test_http_and_port_of_this_computer() -> None:
    class Echo(http.server.BaseHTTPRequestHandler):
        """Answers with the name of the host that was asked."""

        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(self.headers["Host"].encode())

        def log_message(self, format: str, *args: Any) -> None:
            """Stay silent."""

    server = http.server.HTTPServer(("127.0.0.1", 0), Echo)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_port
    assert pl._port_free(port) is False
    assert pl._http("crm.localhost", port) == (200, "crm.localhost")
    server.shutdown()
    server.server_close()
    assert pl._port_free(port) is True
    assert len(pl.Deps().password()) >= 20
