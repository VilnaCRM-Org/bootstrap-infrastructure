#!/usr/bin/env python3
"""The local development cluster and the throwaway cluster of service pull requests.

``up`` starts k3d with a local registry, serves a snapshot of ``platform/`` to Argo CD,
bootstraps the environment ``local`` like the end-to-end test (``platform_tree.py``),
generates the development Secrets and deploys the services of ``local/services.yaml``.
``deploy`` does the last step for one service; the ``Tiltfile`` calls it on a change.
``install`` runs all of it for one checkout on a cluster of its own and deletes that
cluster at the end (S36.32).

Every command ends with one line of JSON: ``command``, ``status`` and ``services``. Exit
codes: 0 done, 1 failed, 2 something is missing on this computer, 3 a tool failed or a
time limit passed. No cloud account and no AWS variable is used. docs/local-cluster.md.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import http.client
import json
import os
import platform
import re
import secrets
import shutil
import signal
import socket
import string
import subprocess  # nosec B404
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import platform_local_config as lc
import platform_local_data as ld
import platform_services as ps
import platform_tree as pt
import yaml

ROOT = Path(__file__).resolve().parents[1]
STATE_DIR = ".artifacts/local-cluster"
REPOSITORY = "platform.git"
GIT_URL = f"git://git.vilna-local.svc.cluster.local/{REPOSITORY}"
LOOPBACK = "127.0.0.1"
TOOLS = ("helm", "kubectl", "k3d")
SERVICES_DIR = "services"
GENERATED_VALUES = "values-generated.yaml"
RELEASE_MARK = ".deployed"
REFRESH = "argocd.argoproj.io/refresh=hard"
REFRESH_SETS = "argocd.argoproj.io/application-set-refresh"
ROLLOUTS = "argo-rollouts"
SELECTION = "selection.json"
PORTS = "ports.json"
NEXT = "next"
HTTP_PORT = 80
REGISTRY_PORT = 5111
SEALED_VALUES = "sealed-values.json"
DEMO_SECRET = "demo-user"  # nosec B105
DEMO_EMAIL = "demo@vilnacrm.localhost"
BUILD_SECONDS = 1800
ASK_AGAIN_SECONDS = 15
CHART_REPOSITORY = f"oci://{lc.IMAGE_PREFIX}/"
DEPENDENCY_KEYS = frozenset(
    "name version repository alias condition tags enabled import-values".split()
)
# S10.4: over this limit the start is the open question OQ-3 of the plan.
LIMIT_SECONDS = 15 * 60
# `kubectl logs` takes no empty selector; no pod has this label.
EVERY_POD = "!vilna.io/none"
# The logs of so many pods, the newest ones, are shown after a failure.
SHOWN_PODS = 10
API_MARK = '"service": "local-api"'
CONTROLLER = "system:serviceaccount:argocd:argocd-application-controller"
_PUSHED = re.compile(r"digest: (sha256:[0-9a-f]{64}) size: \d+")
_CLUSTER_NAME = re.compile(r"[a-z]([-a-z0-9]{0,24}[a-z0-9])?")
_AWS_VARIABLE = re.compile(r"AWS_.*")


def note(line: str) -> None:
    """Progress goes to stderr; stdout holds only what a caller reads."""
    print(f"local: {line}", file=sys.stderr, flush=True)


def _password() -> str:
    """Letters and digits only; Kafka and Valkey refuse everything else."""
    letters = string.ascii_letters + string.digits
    return "".join(secrets.choice(letters) for _ in range(32))


def _http(host: str, port: int, path: str = "/") -> tuple[int, str]:
    """GET ``path`` of a local host name through the published port."""
    connection = http.client.HTTPConnection(LOOPBACK, port, timeout=10)
    try:
        connection.request("GET", path, headers={"Host": host})
        answer = connection.getresponse()
        return answer.status, answer.read(1 << 20).decode("utf-8", "replace")
    finally:
        connection.close()


def _port_free(port: int) -> bool:
    """Whether Docker could bind ``port``; a low port only needs an unused one."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1)
        return sock.connect_ex((LOOPBACK, port)) != 0


def _clean_run(
    argv: Sequence[str],
    *,
    timeout: float,
    input_text: str | None = None,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a command without any AWS variable of the developer (S10.5).

    An image has no attestation, which holds the time of its build: the same files then
    give the same digest, and a deployment of them restarts no pod.
    """
    given = os.environ if env is None else env
    kept = {key: val for key, val in given.items() if not _AWS_VARIABLE.match(key)}
    kept["BUILDX_NO_DEFAULT_ATTESTATIONS"] = "1"
    return pt._run(argv, timeout=timeout, input_text=input_text, env=kept)


@dataclass(frozen=True)
class Deps:
    """Injectable side effects."""

    runner: pt.Runner = _clean_run
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    which: Callable[[str], str | None] = shutil.which
    http: Callable[..., tuple[int, str]] = _http
    port_free: Callable[[int], bool] = _port_free
    password: Callable[[], str] = _password
    machine: Callable[[], str] = platform.system
    execute: Callable[..., Any] = os.execve


@dataclass(frozen=True)
class Config:
    """One cluster: its name, its ports, its files and its time limit."""

    root: Path
    services_file: Path
    name: str = lc.CLUSTER_NAME
    http_port: int = HTTP_PORT
    registry_port: int = REGISTRY_PORT
    timeout: int = 600
    checkouts: Mapping[str, Path] = field(default_factory=dict)
    addons: tuple[str, ...] = ()

    @property
    def state(self) -> Path:
        """Snapshot, kubeconfig and records of this cluster; ignored by git."""
        return self.root / STATE_DIR / self.name

    @property
    def served(self) -> Path:
        """The directory that the git server of the cluster serves."""
        return self.state / "srv"

    @property
    def tree(self) -> Path:
        """The snapshot repository."""
        return self.served / REPOSITORY

    @property
    def kubeconfig(self) -> Path:
        """Kubeconfig of this cluster only; ~/.kube/config stays as it is."""
        return self.state / "kubeconfig"

    @property
    def suffix(self) -> str:
        """What a URL needs after the host."""
        return "" if self.http_port == 80 else f":{self.http_port}"

    def checkout(self, service: lc.Service) -> Path:
        """The directory of the checkout of ``service``."""
        given = self.checkouts.get(service.name, self.root / service.path)
        return given.resolve()


@dataclass
class Local:
    """A command on one cluster."""

    cfg: Config
    deps: Deps
    tools: dict[str, str] = field(default_factory=dict)
    seconds: dict[str, float] = field(default_factory=dict)
    services: tuple[str, ...] = ()

    @property
    def kube(self) -> pt.Kube:
        """kubectl for this cluster."""
        deps = self.deps
        return pt.Kube(
            self.tools["kubectl"],
            str(self.cfg.kubeconfig),
            deps.runner,
            self.cfg.timeout,
            deps.sleep,
            deps.monotonic,
        )

    def call(self, argv: Sequence[str], timeout: float = 120) -> str:
        """Run a command; return its output and its progress lines."""
        result = pt._call(self.deps.runner, argv, timeout=timeout)
        return result.stdout

    @contextlib.contextmanager
    def phase(self, name: str) -> Iterator[None]:
        """Measure one phase of the start."""
        started = self.deps.monotonic()
        note(f"{name} ...")
        yield
        spent = round(self.deps.monotonic() - started, 1)
        self.seconds[name] = spent
        note(f"{name}: {spent}s")


# ------------------------------------------------------------- prerequisites


def missing_programs(deps: Deps) -> list[str]:
    """What this computer lacks, each with the way to get it."""
    found = []
    needed = {"git": "https://git-scm.com", "docker": "https://docs.docker.com/engine"}
    if deps.machine() != "Linux":
        pages = {"helm": "https://helm.sh", "k3d": "https://k3d.io"}
        needed |= {**pages, "kubectl": "https://kubernetes.io/docs/tasks/tools"}
    for name, page in needed.items():
        if deps.which(name) is None:
            found.append(f"{name} is not installed, see {page}")
    if not found:
        try:
            version = ["docker", "version", "--format", "{{.Server.Version}}"]
            pt._call(deps.runner, version, timeout=60)
        except pt.ToolError:
            found.append("Docker is installed but its engine does not answer; start it")
    return found


def _pinned_tools(cfg: Config, deps: Deps, names: Sequence[str]) -> dict[str, str]:
    """The pinned tools of ``platform/versions.yaml``, downloaded once per version."""
    pins = (cfg.root / pt.PINS_PATH).read_bytes()
    key = hashlib.sha256(pins).hexdigest()[:12]
    home = cfg.root / STATE_DIR / f"tools-{key}"
    paths = {name: home / "bin" / name for name in names}
    absent = [name for name, path in paths.items() if not path.is_file()]
    if absent:
        note(f"download {', '.join(absent)}")
        script = str(cfg.root / "scripts" / "platform_versions.py")
        argv = [sys.executable, script, "install-tools"]
        argv += ["--pins", str(cfg.root / pt.PINS_PATH)]
        argv += ["--dest", str(home), "--only", ",".join(absent)]
        pt._call(deps.runner, argv, timeout=900)
    return {name: str(path) for name, path in paths.items()}


def prepare(cfg: Config, deps: Deps, extra: Sequence[str] = ()) -> Local:
    """Stop with a name when a program is missing; else return the tools."""
    missing = missing_programs(deps)
    names = (*TOOLS, *extra)
    if deps.machine() != "Linux":
        missing += [
            f"{name} is not installed" for name in extra if not deps.which(name)
        ]
    if missing:
        raise pt.UsageError("; ".join(missing))
    if deps.machine() == "Linux":
        return Local(cfg, deps, _pinned_tools(cfg, deps, names))
    return Local(cfg, deps, {name: str(deps.which(name)) for name in names})


# ------------------------------------------------------------------- cluster


def cluster_state(run: Local) -> str:
    """``absent``, ``stopped`` or ``running``."""
    text = run.call([run.tools["k3d"], "cluster", "list", "-o", "json"])
    for item in json.loads(text or "[]"):
        if item["name"] == run.cfg.name:
            return "running" if item["serversRunning"] else "stopped"
    return "absent"


def _free_ports(cfg: Config, deps: Deps) -> None:
    ports = {"HTTP_PORT": cfg.http_port, "REGISTRY_PORT": cfg.registry_port}
    busy = [
        f"port {port} is in use; choose another one with {name}=<port>"
        for name, port in ports.items()
        if not deps.port_free(port)
    ]
    if busy:
        raise pt.UsageError("; ".join(busy))


def _recorded_ports(state: Path) -> dict[str, int]:
    """The ports with which the cluster was created; empty without a cluster."""
    path = state / PORTS
    return json.loads(path.read_text("utf-8")) if path.is_file() else {}


def _same_ports(cfg: Config) -> None:
    """k3d cannot move the ports of a cluster, and the pages hold them in their URLs."""
    ports = {"http": cfg.http_port, "registry": cfg.registry_port}
    recorded = _recorded_ports(cfg.state) or ports
    if recorded != ports:
        raise pt.UsageError(
            f"cluster {cfg.name} uses HTTP_PORT={recorded['http']} and "
            f"REGISTRY_PORT={recorded['registry']}; leave them out, or delete it with "
            "`make stack-down` first"
        )


def _create(run: Local) -> None:
    cfg = run.cfg
    _free_ports(cfg, run.deps)
    shutil.rmtree(cfg.state, ignore_errors=True)
    cfg.served.mkdir(parents=True)
    cfg.state.chmod(0o700)
    values = {
        **lc.images(cfg.root),
        "NAME": cfg.name,
        "HTTP_PORT": str(cfg.http_port),
        "REGISTRY_PORT": str(cfg.registry_port),
        "SERVED": str(cfg.served),
    }
    template = (cfg.root / lc.CLUSTER_FILE).read_text(encoding="utf-8")
    config = cfg.state / "k3d.yaml"
    config.write_text(lc.fill(template, values), encoding="utf-8")
    ports = {"http": cfg.http_port, "registry": cfg.registry_port}
    (cfg.state / PORTS).write_text(json.dumps(ports), encoding="utf-8")
    try:
        run.call([run.tools["k3d"], "cluster", "create", "--config", str(config)], 600)
    except BaseException:
        # k3d leaves its registry behind, and the next start would refuse the name.
        with contextlib.suppress(pt.ToolError):
            _k3d_delete(run)
        raise


def start_cluster(run: Local) -> None:
    """Create the cluster, or start the stopped one with its data."""
    state = cluster_state(run)
    if state == "absent":
        _create(run)
    elif not run.cfg.tree.is_dir():
        raise pt.UsageError(
            f"cluster {run.cfg.name} has no files in {run.cfg.state}; delete it with "
            "`make stack-down` and start again"
        )
    else:
        _same_ports(run.cfg)
    if state == "stopped":
        run.call([run.tools["k3d"], "cluster", "start", run.cfg.name], 600)
    argv = [run.tools["k3d"], "kubeconfig", "write", run.cfg.name]
    run.call([*argv, "--output", str(run.cfg.kubeconfig)])
    run.cfg.kubeconfig.chmod(0o600)


def _k3d_delete(run: Local) -> None:
    run.call([run.tools["k3d"], "cluster", "delete", run.cfg.name], 300)


def delete_cluster(run: Local) -> None:
    """Delete the cluster, its registry and its files; twice is no error.

    ``k3d cluster list`` hides a cluster of which only the registry was created, so
    this does not ask first.
    """
    _k3d_delete(run)
    shutil.rmtree(run.cfg.state, ignore_errors=True)


# ------------------------------------------------------------------ snapshot


@contextlib.contextmanager
def _locked(cfg: Config) -> Iterator[None]:
    """One writer at a time: Tilt deploys several services at once."""
    with (cfg.state / "lock").open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _stage_tenants(run: Local) -> None:
    """Add the tenants beside another services file, as the end-to-end test does."""
    cfg = run.cfg
    tenants = cfg.services_file.parent / "tenants"
    if not tenants.is_dir():
        return
    script = str(cfg.root / "scripts" / "platform_tenancy.py")
    argv = [sys.executable, script, "stage", "--root", str(cfg.tree)]
    argv += ["--fixtures", str(tenants), "--state", str(cfg.state / "stage.json")]
    run.call([*argv, "--helm", run.tools["helm"]], cfg.timeout)


def write_snapshot(run: Local) -> tuple[list[lc.Service], list[str]]:
    """Write ``platform/`` with the local overlays into the served repository.

    It is built beside the repository and moved there when it is complete. A service
    that cannot start then changes nothing, neither the cluster nor the selection.
    """
    cfg = run.cfg
    with _locked(cfg):
        services, addons, selection = _selection(run)
        draft = replace(run, cfg=replace(cfg, name=f"{cfg.name}/{NEXT}"))
        shutil.rmtree(draft.cfg.state, ignore_errors=True)
        tree = draft.cfg.tree
        shutil.copytree(cfg.root / "platform", tree / "platform")
        _stage_tenants(draft)
        served = pt.E2EConfig(
            cfg.root, "k3d", cfg.name, draft.cfg.state, True, cfg.timeout
        )
        pt._rewrite_urls(served, GIT_URL)
        for service in services:
            lc.allow_source(tree, service, GIT_URL)
        generated = {"namespaces": ld.namespaces_overlay(addons)}
        if ld.DATABASES in addons:
            generated |= ld.database_values(tree, _sealed_values(run, tree))
        lc.apply_overlays(cfg.root, tree, services, addons, generated)
        lc.allow_controllers(tree, lc.uncontrolled(tree, services))
        if ld.FLAGS in addons:
            lc.share_class(tree, ld.FLAGS)
        if not (cfg.tree / ".git").is_dir():
            init = ["git", "init", "--quiet", "--initial-branch=main", str(cfg.tree)]
            run.call(init)
        target = cfg.tree / "platform"
        shutil.rmtree(target, ignore_errors=True)
        (tree / "platform").rename(target)
        shutil.rmtree(draft.cfg.state)
        _commit(run, "platform snapshot")
        (cfg.state / SELECTION).write_text(json.dumps(selection), encoding="utf-8")
    return services, addons


def _selection(run: Local) -> tuple[list[lc.Service], list[str], dict[str, list[str]]]:
    """What the cluster holds: this start and the earlier ones on the same cluster.

    Without the memory a start of one service would turn off the host of the others and
    the add-ons that they use.
    """
    path = run.cfg.state / SELECTION
    known = lc.load_services(run.cfg.services_file)
    saved = json.loads(path.read_text("utf-8")) if path.is_file() else {}
    names = {*saved.get("services", []), *run.services}
    chosen = [item for item in known.values() if item.name in names]
    wanted = {*saved.get("addons", []), *run.cfg.addons}
    wanted |= {need for item in chosen for need in item.needs}
    addons, absent = ld.expand(run.cfg.root, wanted)
    for name in absent:
        note(f"add-on {name} is not in this checkout yet; skipped")
    return chosen, addons, {"services": sorted(names), "addons": sorted(wanted)}


def _sealed_values(run: Local, tree: Path) -> dict[str, Any]:
    """The sealed passwords of the databases; the first call makes the key of them."""
    path = run.cfg.state / SEALED_VALUES
    if not path.is_file():
        key, values = ld.sealed_databases(tree, run.deps.password)
        _apply(run, json.dumps(key))
        path.write_text(json.dumps(values), encoding="utf-8")
    return json.loads(path.read_text(encoding="utf-8"))


def _commit(run: Local, message: str) -> str:
    """Commit the served repository when something changed; return its HEAD."""
    git = pt._git_argv(run.cfg.tree)
    if run.call([*git, "status", "--porcelain"]).strip():
        return pt.commit_served(run.cfg.tree, run.deps.runner, message)
    return pt._commit_sha(run.deps.runner, git, "snapshot")


# ------------------------------------------------------------------ platform


def _manifest(run: Local, path: str, **more: str) -> str:
    text = (run.cfg.root / path).read_text(encoding="utf-8")
    return lc.fill(text, {**lc.images(run.cfg.root), **more})


def _apply(run: Local, text: str) -> None:
    run.kube.run(*pt.APPLY, "--force-conflicts", "-f", "-", input_text=text)


def start_platform(run: Local, services: Sequence[lc.Service]) -> None:
    """Git server, Argo CD and every add-on of the environment ``local``."""
    run.services = tuple(item.name for item in services)
    chosen, addons = write_snapshot(run)
    _apply(run, _manifest(run, "local/cluster/base.yaml"))
    kube = run.kube
    since = run.deps.now()
    # Its image is the one of Argo CD, so this wait holds the first large download.
    wait = ("--namespace", "vilna-local", "rollout", "status", "deployment/git")
    kube.retry(*wait, deadline=run.deps.monotonic() + run.cfg.timeout)
    # The root Application is the last step of the bootstrap. From then on Argo CD owns
    # its own objects, and a second bootstrap would conflict with it.
    if not _bootstrapped(run):
        with (
            contextlib.redirect_stdout(sys.stderr),
            explained(run, pt.ARGOCD_NAMESPACE),
        ):
            pt.bootstrap(run.cfg.tree, "local", run.tools["helm"], kube)
    names = ["root", *pt._addon_dirs(run.cfg.tree), *pt._tenancy_apps(run.cfg.tree)]
    _refresh(run, "--all")
    for name in addons:
        if name in ld.GENERATED:
            _data_secrets(run, name)
    wait_applications(run, names, since)
    for service in lc.uncontrolled(run.cfg.tree, chosen):
        _rollouts_controller(run, service)


def _data_secrets(run: Local, addon: str) -> None:
    """Generate the Secrets of a store once, as soon as Argo CD made its namespace."""
    made = ld.secrets(addon, run.cfg.tree, run.deps.password)
    deadline = run.deps.monotonic() + run.cfg.timeout
    for space in dict.fromkeys(item["metadata"]["namespace"] for item in made):
        run.kube.retry("wait", "--for=create", f"namespace/{space}", deadline=deadline)
    mark, space = ld.MARKS.get(addon), ld.namespace(addon)
    if mark and _has(run, "secret", mark, "--namespace", space):
        return
    for item in made:
        _apply(run, json.dumps(item))


def _rollouts_controller(run: Local, service: lc.Service) -> None:
    """Run the controller of a service that has no add-on for it yet.

    One controller works in one namespace, so test and prod have one add-on per service.
    This is the same chart for another namespace, applied without Argo CD.
    """
    name = lc.controller_namespace(service)
    chart = run.cfg.tree / pt.ADDONS_DIR / lc.ROLLOUTS_CHART
    controller = {"extraArgs": ["--namespaced", f"--namespace={service.namespace}"]}
    values = {
        "enabled": True,
        "serviceNamespace": service.namespace,
        ROLLOUTS: {"controller": controller},
    }
    file = run.cfg.state / f"{name}.yaml"
    file.write_text(yaml.safe_dump(values), encoding="utf-8")
    argv = [run.tools["helm"], "template", lc.ROLLOUTS_CHART, str(chart)]
    argv += ["--namespace", name]
    argv += ["--values", str(chart / "values-local.yaml"), "--values", str(file)]
    text = pt._helm_template(argv, run.deps.runner)
    space = {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": name}}
    objects = list(pt._objects(pt._yaml().safe_load_all(text)))
    for item in objects:
        # The chart has no cluster-scoped object; its Role is in the service namespace.
        item["metadata"].setdefault("namespace", name)
    _apply(run, yaml.safe_dump_all([space, *objects]))


def _bootstrapped(run: Local) -> bool:
    crd = "crd/applications.argoproj.io"
    root = ("applications.argoproj.io/root", "--namespace", pt.ARGOCD_NAMESPACE)
    return _has(run, crd) and _has(run, *root)


def _refresh(run: Local, *selected: str) -> None:
    """Ask Argo CD to read the snapshot now instead of within three minutes.

    It records the time in whole seconds. A refresh in the second in which the wait
    began would look older than the wait, so this one comes a second later.
    """
    run.deps.sleep(1)
    space = ("--namespace", pt.ARGOCD_NAMESPACE)
    annotate = ("annotate", "--overwrite")
    # After an error the request stays, and only another value wakes the controller.
    request = f"{REFRESH_SETS}={run.deps.now().timestamp():.0f}"
    sets = ("applicationsets.argoproj.io", "--all", request)
    run.kube.run(*space, *annotate, *sets)
    applications = ("applications.argoproj.io", *selected, REFRESH)
    run.kube.run(*space, *annotate, *applications)


def failed_operation(app: Any, since: datetime) -> str | None:
    """Why a sync that began after ``since`` failed, for example a hook Job.

    An older one may still end after ``since``; it says nothing about this deployment.
    """
    operation = pt._dig(app, "status", "operationState")
    if pt._dig(operation, "phase") not in ("Failed", "Error"):
        return None
    if datetime.fromisoformat(operation["startedAt"]) < since.replace(microsecond=0):
        return None
    results = pt._dig(operation, "syncResult", "resources")
    broken = [
        f"{item.get('kind')}/{item.get('name')}: {item.get('message')}"
        for item in (results if isinstance(results, list) else [])
        if item.get("hookPhase") in ("Failed", "Error")
        or item.get("status") == "SyncFailed"
    ]
    return "; ".join([str(pt._dig(operation, "message")), *broken])


def _refused(app: Any) -> str | None:
    """A render or a project that refuses, or a repository server that is not up yet."""
    conditions = pt._dig(app, "status", "conditions")
    for item in conditions if isinstance(conditions, list) else []:
        if str(item.get("type")) in ("ComparisonError", "InvalidSpecError"):
            return f"{item['type']}: {item.get('message')}"
    return None


def _holds(run: Local, revision: Any, commit: str) -> bool:
    """Whether ``revision`` is ``commit`` or a later one of the served repository."""
    if not re.fullmatch(r"[0-9a-f]{40}", str(revision)):
        return False
    git = pt._git_argv(run.cfg.tree)
    argv = [*git, "merge-base", "--is-ancestor", commit, str(revision)]
    return run.deps.runner(argv, timeout=60).returncode == 0


def _hooks_done(run: Local, name: str, operation: Any) -> bool:
    """Whether no hook Job of a sync that Argo CD calls successful failed or still runs.

    Its cache may still hold the Job of an earlier sync under the same name, and then it
    takes the result of that one (issue 923). This finds the fault only while the Job is
    there, so for a chart that keeps its Jobs under a fixed name. With HookSucceeded, as
    in the library chart, Argo CD has deleted the Job, and a Job that is gone counts as
    done. There a new release is safe because its Job has a new name.
    """
    results = pt._dig(operation, "syncResult", "resources")
    for item in results if isinstance(results, list) else []:
        if item.get("kind") != "Job" or not item.get("hookType"):
            continue
        job = f"jobs.batch/{item['name']}"
        found = ("get", job, "--ignore-not-found", "-o", "json")
        text = run.kube.run("--namespace", str(item["namespace"]), *found)
        if not text.strip():
            continue
        status = json.loads(text).get("status", {})
        conditions = {
            condition["type"]: condition
            for condition in status.get("conditions", [])
            if condition["status"] == "True"
        }
        if "Failed" in conditions:
            reason = conditions["Failed"].get("message")
            raise pt.E2EError(
                f"Argo CD could not install {name}: Job/{item['name']}: {reason}"
            )
        if "Complete" not in conditions:
            return False
    return True


def _settled(run: Local, name: str, app: Any, commit: str, since: datetime) -> bool:
    """Whether the sync of this deployment, with every hook Job, succeeded.

    A PostSync hook runs when the Application is already Synced and Healthy. A change of
    a hook alone starts no sync, so this deployment then starts one itself.
    """
    reason = failed_operation(app, since)
    if reason:
        raise pt.E2EError(f"Argo CD could not install {name}: {reason}")
    if not pt._ready(app, since):
        return False
    if not _holds(run, pt._dig(app, "status", "sync", "revision"), commit):
        return False
    operation = pt._dig(app, "status", "operationState")
    phase = pt._dig(operation, "phase")
    if phase in ("Running", "Terminating"):
        return False
    if _holds(run, pt._dig(operation, "syncResult", "revision"), commit):
        return phase == "Succeeded" and _hooks_done(run, name, operation)
    _sync(run, name)
    return False


def _sync(run: Local, name: str) -> None:
    """Start a sync. Argo CD starts none itself when only a hook changed."""
    options = ps.expected_appset()["spec"]["template"]["spec"]["syncPolicy"]
    sync = {"syncOptions": options.get("syncOptions", []), "prune": True}
    operation = {"initiatedBy": {"username": "platform-local"}, "sync": sync}
    patch = json.dumps({"operation": {**operation, "retry": {"limit": 1}}})
    space = ("--namespace", pt.ARGOCD_NAMESPACE)
    argv = ("patch", f"applications.argoproj.io/{name}", "--type=merge", "-p", patch)
    run.kube.run(*space, *argv)


def _ask_again(
    run: Local, apps: Mapping[str, Any], pending: Sequence[str], asked: float
) -> float:
    """Refresh what looks broken, at most every 15 seconds; the time of the last one.

    After a restart Argo CD may ask its repository server too early. It keeps the error
    for three minutes unless somebody asks again; the root Application is Degraded while
    an ApplicationSet has such an error.
    """
    broken = [
        name
        for name in pending
        if _refused(apps.get(name))
        or pt._dig(apps.get(name), "status", "health", "status") == "Degraded"
    ]
    if not broken or run.deps.monotonic() - asked < ASK_AGAIN_SECONDS:
        return asked
    _refresh(run, *broken)
    return run.deps.monotonic()


def _late(apps: Mapping[str, Any], pending: Sequence[str]) -> str:
    detail = "; ".join(pt._app_status(name, apps.get(name)) for name in pending)
    reasons = " ".join(_refused(apps.get(name)) or "" for name in pending)
    return f"not Synced and Healthy: {detail} {reasons}"


def wait_applications(
    run: Local, names: Sequence[str], since: datetime, commit: str = ""
) -> None:
    """Wait until Argo CD has synced the named Applications after ``since``.

    With the ``commit`` of a service its own sync must succeed, and a failed one ends
    the wait at once.
    """

    def done(name: str, app: Any) -> bool:
        if commit:
            return _settled(run, name, app, commit, since)
        return pt._ready(app, since)

    asked = run.deps.monotonic()
    deadline = asked + run.cfg.timeout
    while True:
        apps = pt._applications(run.kube)
        pending = [name for name in names if not done(name, apps.get(name))]
        if not pending:
            return
        if run.deps.monotonic() >= deadline:
            raise pt.E2EError(_late(apps, pending))
        asked = _ask_again(run, apps, pending, asked)
        run.deps.sleep(pt.POLL_SECONDS)


# --------------------------------------------------------- development secrets


def _has(run: Local, *args: str) -> bool:
    return bool(run.kube.run("get", *args, "--ignore-not-found", "-o", "name").strip())


def ensure_secret(
    run: Local, namespace: str, name: str, make: Callable[[], dict[str, str]]
) -> None:
    """Create a generated Secret once; its value goes only into the cluster."""
    if not _has(run, "secret", name, "--namespace", namespace):
        text = json.dumps(ld.dev_secret(namespace, name, make()))
        run.kube.run("create", "-f", "-", input_text=text)


def start_api(run: Local) -> None:
    """The stand-in for the gateway, with the seed data and the demo user."""
    kube, folder = run.kube, run.cfg.root / "local/api"
    files = {
        name: (folder / name).read_text("utf-8") for name in ("server.py", "seed.json")
    }
    checksum = hashlib.sha256(json.dumps(files).encode()).hexdigest()
    text = _manifest(run, "local/api/api.yaml", CHECKSUM=checksum)
    config = {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": "api", "namespace": lc.API_NAMESPACE},
        "data": files,
    }
    ensure_secret(
        run,
        lc.API_NAMESPACE,
        DEMO_SECRET,
        lambda: {"email": DEMO_EMAIL, "password": run.deps.password()},
    )
    _apply(run, json.dumps(config))
    _apply(run, text)
    wait = ("--namespace", lc.API_NAMESPACE, "rollout", "status", "deployment/api")
    kube.retry(*wait, deadline=run.deps.monotonic() + run.cfg.timeout)


# ------------------------------------------------------------------ services


@dataclass(frozen=True)
class Source:
    """Where a service comes from: a checkout, or its released chart and image."""

    service: lc.Service
    checkout: Path | None


def resolve(cfg: Config, service: lc.Service) -> Source:
    """The checkout when there is one, else the release, else a clear refusal."""
    path = cfg.checkout(service)
    if (path / service.build.dockerfile).is_file():
        return Source(service, path)
    if service.released and service.name not in cfg.checkouts:
        note(f"{service.name}: no checkout of {service.repository} at {path}; released")
        return Source(service, None)
    raise pt.UsageError(
        f"{service.name}: no checkout of {service.repository} at {path}; run "
        f"`{service.clone_hint}` in {cfg.root}"
    )


def choose(cfg: Config, names: Sequence[str]) -> tuple[list[Source], list[str]]:
    """The sources to start; without names a missing checkout is only reported."""
    sources, skipped = [], []
    for service in lc.select(lc.load_services(cfg.services_file), names):
        try:
            sources.append(resolve(cfg, service))
        except pt.UsageError as exc:
            if names:
                raise
            note(f"skipped {exc}")
            skipped.append(service.name)
    if not sources:
        raise pt.UsageError("no service to start; clone one of them first")
    return sources, skipped


def _build(run: Local, service: lc.Service, checkout: Path) -> str:
    """Build the checkout and push the image to the local registry; its digest."""
    build = service.build
    name = lc.published_name(service)
    tag = f"{LOOPBACK}:{run.cfg.registry_port}/vilnacrm-org/{name}:local"
    argv = ["docker", "build", "--tag", tag]
    argv += ["--file", str(checkout / build.dockerfile)]
    argv += ["--target", build.target] if build.target else []
    run.call([*argv, str(checkout)], BUILD_SECONDS)
    pushed = _PUSHED.search(run.call(["docker", "push", tag], BUILD_SECONDS))
    if pushed is None:
        raise pt.ToolError(f"docker push {tag} printed no digest")
    return pushed[1]


def _refuse_symlinks(checkout: Path, chart: Path) -> None:
    """A copy follows a link, so a checkout could put any file of this computer in."""
    above = [path for path in chart.parents if path.is_relative_to(checkout)]
    for path in (*above[:-1], chart, *sorted(chart.rglob("*"))):
        if path.is_symlink():
            raise pt.UsageError(f"{path} is a symlink; a chart may hold none")


def _known_dependency(entry: Any) -> bool:
    return (
        isinstance(entry, dict)
        and set(entry) <= DEPENDENCY_KEYS
        and str(entry.get("repository", "")).startswith(CHART_REPOSITORY)
    )


def _check_dependencies(chart: Path) -> None:
    """Helm packs a ``file://`` directory with what its links point to.

    Helm reads keys without regard to case, so any other spelling is refused, and the
    file is written again as it was understood here.
    """
    for name in ("Chart.yaml", "Chart.lock", "requirements.yaml", "requirements.lock"):
        file = chart / name
        if not file.is_file():
            continue
        data = pt._load_yaml_file(file)
        spelled = {str(key) for key in data if str(key).casefold() == "dependencies"}
        entries = data.get("dependencies") or []
        known = isinstance(entries, list) and all(map(_known_dependency, entries))
        if spelled - {"dependencies"} or not known:
            raise pt.UsageError(
                f"{file}: a dependency needs a repository that starts with "
                f"{CHART_REPOSITORY}"
            )
        # JSON is YAML too, and Helm reads the date of a lock file only in this form.
        text = json.dumps(data, indent=2, default=lambda date: date.isoformat())
        file.write_text(text, encoding="utf-8")


def _copy_chart(run: Local, service: lc.Service, checkout: Path, target: Path) -> None:
    """The chart of the checkout, with the library that it names."""
    chart = checkout / service.chart
    if not (chart / "Chart.yaml").is_file():
        raise pt.UsageError(f"{service.name}: {chart} has no Chart.yaml")
    _refuse_symlinks(checkout, chart)
    ignore = shutil.ignore_patterns("charts", "tests")
    shutil.copytree(chart, target, ignore=ignore)
    _check_dependencies(target)
    run.call([run.tools["helm"], "dependency", "build", str(target)], 300)


def _pull_chart(run: Local, service: lc.Service, target: Path) -> None:
    """Unpack the released chart, by digest."""
    work = run.cfg.state / "pull" / service.name
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    name = lc.published_name(service)
    url = f"oci://{lc.IMAGE_PREFIX}/charts/{name}@{service.released['chart']}"
    argv = [run.tools["helm"], "pull", url, "--untar", "--untardir", str(work)]
    run.call(argv, 300)
    shutil.move(work / name, target)


def _application(service: lc.Service, values: Sequence[str]) -> dict[str, Any]:
    """The Application that the ApplicationSet ``services`` makes, on the snapshot."""
    spec = ps.expected_appset()["spec"]["template"]["spec"]
    helm = {"releaseName": service.name, "valueFiles": list(values)}
    source = {"repoURL": GIT_URL, "targetRevision": pt.REVISION}
    # One more try instead of the five of Argo CD: a developer waits for the result, and
    # a corrected deployment waits until the failed one ends.
    policy = {**spec["syncPolicy"], "retry": {"limit": 1}}
    return {
        "apiVersion": "argoproj.io/v1alpha1",
        "kind": "Application",
        "metadata": {
            "name": application_name(service),
            "namespace": pt.ARGOCD_NAMESPACE,
            "labels": {"vilna.io/local-service": service.name},
            "finalizers": ["resources-finalizer.argocd.argoproj.io"],
        },
        "spec": {
            **spec,
            "syncPolicy": policy,
            "project": service.namespace,
            "source": {
                **source,
                "path": f"{SERVICES_DIR}/{service.name}",
                "helm": helm,
            },
            "destination": {**spec["destination"], "namespace": service.namespace},
        },
    }


def application_name(service: lc.Service) -> str:
    """The name that the ApplicationSet would give it."""
    return f"{service.name}-local"


def _render(
    run: Local, service: lc.Service, chart: Path, values: Sequence[str]
) -> None:
    """Render the chart here first; a fault of it shows at once and by name."""
    argv = [run.tools["helm"], "template", service.name, str(chart)]
    argv += ["--namespace", service.namespace]
    argv += [part for name in values for part in ("--values", str(chart / name))]
    try:
        run.call(argv)
    except pt.ToolError as exc:
        raise pt.E2EError(
            f"the chart of {service.name} does not render: {exc}"
        ) from exc


def deploy(run: Local, source: Source) -> None:
    """Build, commit chart and values to the snapshot, and let Argo CD install them."""
    service, cfg = source.service, run.cfg
    staged = cfg.state / "staged" / service.name
    shutil.rmtree(staged, ignore_errors=True)
    staged.parent.mkdir(exist_ok=True)
    if source.checkout:
        digest = _build(run, service, source.checkout)
        _copy_chart(run, service, source.checkout, staged)
    else:
        digest = service.released["image"]
        _pull_chart(run, service, staged)
    lc.allow_host(staged, service.host)
    values = lc.service_values(service, digest, cfg.suffix)
    text = yaml.safe_dump(values, sort_keys=False)
    (staged / GENERATED_VALUES).write_text(text, encoding="utf-8")
    # Argo CD does not repeat a failed sync of the same commit, so each one is new.
    mark = run.deps.now().isoformat()
    (staged / RELEASE_MARK).write_text(mark, encoding="utf-8")
    files = ["values.yaml", "values-test.yaml", "values-local.yaml", GENERATED_VALUES]
    present = [name for name in files if (staged / name).is_file()]
    _render(run, service, staged, present)
    with _locked(cfg):
        target = cfg.tree / SERVICES_DIR / service.name
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(staged, target)
        commit = _commit(run, f"deploy {service.name}")
    since = run.deps.now()
    _apply(run, json.dumps(_application(service, present)))
    _refresh(run, application_name(service))
    wait_applications(run, [application_name(service)], since, commit)


def remove(run: Local, service: lc.Service) -> None:
    """Delete one service and everything that Argo CD made for it."""
    space = ("--namespace", pt.ARGOCD_NAMESPACE)
    name = f"applications.argoproj.io/{application_name(service)}"
    run.kube.run(*space, "delete", name, "--ignore-not-found", "--wait=true")


def show_failure(run: Local, namespace: str) -> None:
    """Pods, events and the end of the log of each pod, the newest pod last.

    The library chart keeps the failed hook Jobs of a day. So each log is cut on its
    own, or the Jobs of older releases would push out the one that failed now.
    """

    def show(limit: int, *args: str) -> str:
        try:
            text = run.kube.run("--namespace", namespace, *args)
        except pt.ToolError as exc:
            text = f"no diagnostics: {exc}"
        note(text[-limit:])
        return text

    show(6000, "get", "pods,jobs", "-o", "wide")
    show(6000, "get", "events", "--sort-by=.lastTimestamp")
    newest = "--sort-by=.metadata.creationTimestamp"
    names = show(6000, "get", "pods", newest, "-o", "name").split()
    pods = [name for name in names if name.startswith("pod/")]
    for pod in pods[-SHOWN_PODS:]:
        show(4000, "logs", pod, "--all-containers", "--prefix", "--tail=40")


@contextlib.contextmanager
def explained(run: Local, namespace: str) -> Iterator[None]:
    """Show the state of ``namespace`` when what runs inside fails there.

    A wait that runs out of time is a ToolError, a failed check is an E2EError.
    """
    try:
        yield
    except (pt.E2EError, pt.ToolError):
        show_failure(run, namespace)
        raise


# ------------------------------------------------------------------- results


def hosts(services: Sequence[lc.Service]) -> dict[str, str]:
    """The hosts that must answer; for the API also what it says."""
    return {
        **{item.host: "<html" for item in services if item.host},
        lc.API_HOSTS["api"]: API_MARK,
    }


def check_hosts(run: Local, services: Sequence[lc.Service]) -> None:
    """Every host answers with 200 and its own page."""
    deadline = run.deps.monotonic() + run.cfg.timeout
    for host, mark in hosts(services).items():
        while True:
            try:
                status, body = run.deps.http(host, run.cfg.http_port)
            except (OSError, http.client.HTTPException) as exc:
                status, body = 0, str(exc)
            if status == 200 and mark in body.lower():
                note(f"http://{host}{run.cfg.suffix} answers")
                break
            if run.deps.monotonic() >= deadline:
                raise pt.E2EError(f"http://{host}{run.cfg.suffix} answers {status}")
            run.deps.sleep(2)


def check_policies(run: Local) -> None:
    """S10.2: Argo CD may not write a Secret with data; a plain ConfigMap passes."""
    name = "vilna-local-probe"
    namespace = {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {"name": name, "labels": {"vilna.io/tier": "service"}},
    }
    _apply(run, json.dumps(namespace))
    secret = json.dumps(ld.dev_secret(name, "from-a-repository", {"key": "value"}))
    empty = json.dumps(ld.dev_secret(name, "without-data", {}))
    argv = ("create", "--dry-run=server", "--as", CONTROLLER, "-f", "-")
    try:
        run.kube.run(*argv, input_text=empty)
        run.kube.run(*argv, input_text=secret)
    except pt.ToolError as exc:
        if "vilna-tenancy-secrets" not in str(exc) or "without-data" in str(exc):
            raise
        note("a Secret with data from a service repository is refused")
        return
    raise pt.E2EError("a Secret with data from a service repository was admitted")


def check_dev_secrets(run: Local) -> None:
    """FR-55: every Secret that this script made for an add-on has the label."""
    saved = json.loads((run.cfg.state / SELECTION).read_text("utf-8"))
    addons, _absent = ld.expand(run.cfg.root, saved["addons"])
    for addon in [name for name in addons if name in ld.GENERATED]:
        for item in ld.secrets(addon, run.cfg.tree, run.deps.password):
            name, space = (item["metadata"][key] for key in ("name", "namespace"))
            label = 'go-template={{index .metadata.labels "vilna.io/dev-secret"}}'
            argv = ("--namespace", space, "get", "secret", name, "-o", label)
            if run.kube.run(*argv).strip() != "true":
                raise pt.E2EError(f"Secret {space}/{name} lacks vilna.io/dev-secret")
        note(f"the Secrets of {addon} have the label vilna.io/dev-secret")


def memory(run: Local) -> dict[str, str]:
    """The memory that each container of the cluster uses now."""
    argv = ["docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.MemUsage}}"]
    rows = [line.split("\t") for line in run.call(argv).splitlines() if "\t" in line]
    ours = re.compile(rf"(k3d-)?{re.escape(run.cfg.name)}-(server|serverlb|registry).*")
    return {name: used.split(" / ")[0] for name, used in rows if ours.fullmatch(name)}


def _last_line(command: str, status: str, services: Sequence[str], **more: Any) -> None:
    line = {"command": command, "status": status, "services": list(services), **more}
    print(json.dumps(line), flush=True)


# ------------------------------------------------------------------ commands


def _start(run: Local, sources: Sequence[Source]) -> None:
    services = [item.service for item in sources]
    with run.phase("cluster"):
        start_cluster(run)
    with run.phase("platform"):
        start_platform(run, services)
    with run.phase("api"):
        start_api(run)
    for source in sources:
        with run.phase(source.service.name):
            with explained(run, source.service.namespace):
                deploy(run, source)
    with run.phase("hosts"):
        check_hosts(run, services)


def _names(args: argparse.Namespace) -> list[str]:
    return [name for name in args.services.split(",") if name]


def _all_services(cfg: Config) -> dict[str, lc.Service]:
    return lc.load_services(cfg.services_file)


def cmd_up(args: argparse.Namespace, cfg: Config, deps: Deps) -> dict[str, Any]:
    """Start everything and measure it."""
    sources, skipped = choose(cfg, _names(args))
    run = prepare(cfg, deps)
    started = deps.monotonic()
    _start(run, sources)
    total = round(deps.monotonic() - started, 1)
    names = [item.service.name for item in sources]
    report: dict[str, Any] = {
        "seconds": {**run.seconds, "total": total},
        "memory": memory(run),
    }
    if total > LIMIT_SECONDS:
        report["openQuestion"] = "OQ-3"
        note("the start took more than 15 minutes; please report it as OQ-3 (S10.4)")
    text = json.dumps({"services": names, **report}, indent=2)
    (cfg.state / "measurements.json").write_text(text, encoding="utf-8")
    return {"services": names, "skipped": skipped, **report}


def _deployed(run: Local) -> list[lc.Service]:
    """The services that this cluster runs now."""
    apps = pt._applications(run.kube)
    return [
        item
        for item in _all_services(run.cfg).values()
        if application_name(item) in apps
    ]


def _running(cfg: Config, deps: Deps, extra: Sequence[str] = ()) -> Local:
    run = prepare(cfg, deps, extra)
    if cluster_state(run) != "running":
        raise pt.UsageError(
            f"cluster {cfg.name} does not run; `make stack-up` starts it"
        )
    _same_ports(cfg)
    return run


def cmd_test(_args: argparse.Namespace, cfg: Config, deps: Deps) -> dict[str, Any]:
    """Check a running cluster: hosts, seed data and the rule for Secrets."""
    run = _running(cfg, deps)
    services = _deployed(run)
    check_hosts(run, services)
    status, body = deps.http(lc.API_HOSTS["api"], cfg.http_port, "/api/users")
    if status != 200 or DEMO_EMAIL not in body:
        raise pt.E2EError(f"the API has no seed data (status {status})")
    check_policies(run)
    check_dev_secrets(run)
    return {"services": [item.name for item in services]}


def cmd_deploy(args: argparse.Namespace, cfg: Config, deps: Deps) -> dict[str, Any]:
    """Build and deploy one service; for Tilt print the object that it follows."""
    services = _all_services(cfg)
    source = resolve(cfg, lc.select(services, [args.service])[0])
    run = _running(cfg, deps)
    project = cfg.tree / pt.PROJECTS_DIR / f"{source.service.namespace}.yaml"
    if not project.is_file() or GIT_URL not in project.read_text(encoding="utf-8"):
        raise pt.UsageError(f"start it first: make stack-up SERVICES={args.service}")
    with explained(run, source.service.namespace):
        deploy(run, source)
    if args.print_object:
        space = ("--namespace", source.service.namespace)
        print(run.kube.run(*space, "get", "rollouts", args.service, "-o", "yaml"))
    return {"services": [args.service]}


def cmd_remove(args: argparse.Namespace, cfg: Config, deps: Deps) -> dict[str, Any]:
    """Remove one service."""
    service = lc.select(_all_services(cfg), [args.service])[0]
    remove(_running(cfg, deps), service)
    return {"services": [args.service]}


def cmd_logs(args: argparse.Namespace, cfg: Config, deps: Deps) -> dict[str, Any]:
    """Print the logs of one service, or of the stand-in ``api``."""
    if args.service == "api":
        namespace = lc.API_NAMESPACE
    else:
        namespace = lc.select(_all_services(cfg), [args.service])[0].namespace
    argv = (
        "logs",
        "--selector",
        EVERY_POD,
        "--all-containers",
        "--prefix",
        "--tail=200",
    )
    print(_running(cfg, deps).kube.run("--namespace", namespace, *argv))
    return {"services": [args.service]}


def cmd_password(_args: argparse.Namespace, cfg: Config, deps: Deps) -> dict[str, Any]:
    """Show the generated sign-in of the demo user of this computer."""
    name = ("--namespace", lc.API_NAMESPACE, "get", "secret", DEMO_SECRET)
    template = "go-template={{.data.password | base64decode}}"
    text = _running(cfg, deps).kube.run(*name, "-o", template)
    print(f"{DEMO_EMAIL} {text}")
    return {"services": ["api"]}


def cmd_stop(_args: argparse.Namespace, cfg: Config, deps: Deps) -> dict[str, Any]:
    """Stop the containers and keep images and data for the next start."""
    run = prepare(cfg, deps)
    if cluster_state(run) == "running":
        run.call([run.tools["k3d"], "cluster", "stop", cfg.name], 300)
    return {"services": []}


def cmd_down(_args: argparse.Namespace, cfg: Config, deps: Deps) -> dict[str, Any]:
    """Delete the cluster."""
    delete_cluster(prepare(cfg, deps))
    return {"services": []}


def cmd_check(_args: argparse.Namespace, cfg: Config, _deps: Deps) -> dict[str, Any]:
    """Check the committed files offline (S10.5)."""
    found = lc.check(cfg.root)
    if found:
        raise pt.E2EError("\n".join(["the local files are not valid", *found]))
    return {"services": list(_all_services(cfg))}


def cmd_tilt(args: argparse.Namespace, cfg: Config, deps: Deps) -> dict[str, Any]:
    """Start the cluster when needed, then Tilt with the kubeconfig of the cluster."""
    sources, _skipped = choose(cfg, _names(args))
    run = prepare(cfg, deps, ("tilt",))
    services = [item.service for item in sources]
    start_cluster(run)
    start_platform(run, services)
    start_api(run)
    chosen = _names(args) or [item.name for item in lc.select(_all_services(cfg), [])]
    environment = {
        **{key: val for key, val in os.environ.items() if not _AWS_VARIABLE.match(key)},
        "KUBECONFIG": str(cfg.kubeconfig),
        "VILNA_LOCAL_SERVICES": ",".join(chosen),
        "VILNA_LOCAL_PYTHON": sys.executable,
        "VILNA_LOCAL_ARGS": json.dumps(_common_arguments(cfg)),
        "DO_NOT_TRACK": "1",
    }
    argv = [run.tools["tilt"], args.mode, "--file", str(cfg.root / "Tiltfile")]
    deps.execute(argv[0], argv, environment)
    return {"services": chosen}


def _common_arguments(cfg: Config) -> list[str]:
    """The arguments with which Tilt calls this script for the same cluster."""
    argv = ["--name", cfg.name, "--http-port", str(cfg.http_port)]
    argv += ["--registry-port", str(cfg.registry_port), "--timeout", str(cfg.timeout)]
    argv += ["--services-file", str(cfg.services_file)]
    for name, path in cfg.checkouts.items():
        argv += ["--checkout", f"{name}={path}"]
    return argv


def _interrupt(signum: int, _frame: Any) -> None:
    raise SystemExit(128 + signum)


def cmd_install(args: argparse.Namespace, cfg: Config, deps: Deps) -> dict[str, Any]:
    """Install one checkout on a cluster of its own; always delete that cluster."""
    source = resolve(cfg, lc.select(_all_services(cfg), [args.service])[0])
    if source.checkout is None:
        raise pt.UsageError("install needs --checkout SERVICE=DIRECTORY")
    run = prepare(cfg, deps)
    if cluster_state(run) != "absent":
        raise pt.UsageError(f"cluster {cfg.name} exists; install makes a new one")
    previous = {item: signal.signal(item, _interrupt) for item in pt._TEARDOWN_SIGNALS}
    try:
        _start(run, [source])
        check_policies(run)
        return {"services": [args.service], "seconds": run.seconds}
    finally:
        # A cancelled job on GitHub gets a second signal; it must not stop the cleanup.
        for item in previous:
            signal.signal(item, signal.SIG_IGN)
        delete_cluster(run)
        for item, handler in previous.items():
            signal.signal(item, handler)


# ----------------------------------------------------------------------- CLI

COMMANDS: dict[str, Callable[[argparse.Namespace, Config, Deps], dict[str, Any]]] = {
    "up": cmd_up,
    "test": cmd_test,
    "deploy": cmd_deploy,
    "remove": cmd_remove,
    "logs": cmd_logs,
    "password": cmd_password,
    "stop": cmd_stop,
    "down": cmd_down,
    "check": cmd_check,
    "tilt": cmd_tilt,
    "install": cmd_install,
}


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--name", default=lc.CLUSTER_NAME)
    common.add_argument("--http-port", type=int)
    common.add_argument("--registry-port", type=int)
    common.add_argument("--timeout", type=int, default=600)
    common.add_argument("--services-file", type=Path, default=ROOT / lc.SERVICES_FILE)
    common.add_argument("--checkout", action="append", default=[])
    common.add_argument("--with", dest="addons", default="")
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, command in COMMANDS.items():
        line = (command.__doc__ or "").splitlines()[0]
        item = sub.add_parser(name, help=line, parents=[common])
        if name in ("up", "tilt"):
            item.add_argument("--services", default="")
        if name in ("deploy", "remove", "logs", "install"):
            item.add_argument("service")
        if name == "deploy":
            item.add_argument("--print-object", action="store_true")
        if name == "tilt":
            item.add_argument("--mode", choices=("up", "ci"), default="up")
    return parser


def _checkouts(args: argparse.Namespace) -> dict[str, Path]:
    checkouts = {}
    for item in args.checkout:
        name, separator, path = item.partition("=")
        if not (name and separator and path):
            raise pt.UsageError("--checkout needs SERVICE=DIRECTORY")
        checkouts[name] = Path(path).absolute()
    if checkouts:
        # A name with a typo would otherwise start the default checkout.
        lc.select(lc.load_services(args.services_file.absolute()), list(checkouts))
    return checkouts


def _config(args: argparse.Namespace) -> Config:
    if not _CLUSTER_NAME.fullmatch(args.name):
        raise pt.UsageError(f"--name {args.name!r} is malformed")
    checkouts = _checkouts(args)
    addons = tuple(name for name in args.addons.split(",") if name)
    # An unknown name stops here, before a cluster exists.
    ld.expand(ROOT, addons)
    recorded = _recorded_ports(ROOT / STATE_DIR / args.name)
    return Config(
        root=ROOT,
        services_file=args.services_file.absolute(),
        name=args.name,
        http_port=args.http_port or recorded.get("http", HTTP_PORT),
        registry_port=args.registry_port or recorded.get("registry", REGISTRY_PORT),
        timeout=args.timeout,
        checkouts=checkouts,
        addons=addons,
    )


def main(argv: Sequence[str] | None = None, deps: Deps | None = None) -> int:
    """Run one command; the last line of the output is its result as JSON."""
    args = _parser().parse_args(argv)
    code, problem = 0, ""
    result: dict[str, Any] = {"services": []}
    # Another user reads the served repository inside the cluster. What is private is in
    # a directory of mode 0700.
    previous = os.umask(0o022)
    try:
        result = COMMANDS[args.command](args, _config(args), deps or Deps())
    except pt.E2EError as exc:
        code, problem = 1, str(exc)
    except pt.UsageError as exc:
        code, problem = 2, str(exc)
    except pt.ToolError as exc:
        code, problem = 3, str(exc)
    finally:
        os.umask(previous)
    if problem:
        print(f"error: {problem}", file=sys.stderr, flush=True)
    if not (code == 0 and getattr(args, "print_object", False)):
        _last_line(args.command, "failed" if code else "ok", **result)
    return code


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
