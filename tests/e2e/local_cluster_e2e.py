#!/usr/bin/env python3
"""End-to-end tests of the local cluster with real Docker and k3d (E10, S36.32).

    uv run python tests/e2e/local_cluster_e2e.py start|tilt|faults|backends|hooks

``start`` is the way of a developer on a clean computer: a missing program is named,
one command starts the cluster, the hosts answer, and a second start works. ``tilt``
runs Tilt with a test service. ``faults`` proves that a broken hook Job and a Secret
with data stop an install. ``backends`` turns on the services that wait for their
images, each with a stand-in, together with the website, the CRM and the data tier.
``hooks`` proves that Argo CD judges a new release by the hook Job of the library chart
that belongs to it, and never by an older one (issue 923). Every scenario deletes its
cluster.
"""

from __future__ import annotations

import itertools
import json
import os
import random
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = str(ROOT / "scripts" / "platform_local.py")
FIXTURES = ROOT / "tests" / "fixtures" / "local"
STATE = ROOT / ".artifacts" / "local-cluster"
# One cluster per scenario, so that they can run side by side.
SCENARIO = sys.argv[1] if len(sys.argv) > 1 else "start"
NAME = f"e2e-{SCENARIO}"
OFFSET = {"start": 0, "tilt": 1, "faults": 2, "backends": 3, "hooks": 4}.get(
    SCENARIO, 0
)
PORTS = ("--http-port", str(8180 + OFFSET), "--registry-port", str(5180 + OFFSET))
BACKENDS = ("user-service", "api-gateway", "notification-service", "core-service")
# The address of each store and the class of the network rules. A service reaches one
# only with the class in its own chart and in its tenant.
STORES = {
    "databases": ("pg-rw.databases.svc", 5432, "databases"),
    "kafka": ("kafka.kafka-test.svc", 9093, "kafka"),
    "valkey": ("valkey-0.valkey-test.svc", 6379, "valkey"),
    "flags": ("flags.flags.svc", 1031, "flags"),
}
HISTORY = ("valkey-history.valkey-test.svc", 6379, "valkey-history")
CONNECT = (
    "import socket, sys; socket.create_connection((sys.argv[1], int(sys.argv[2])), 10)"
)
HOOKS = "hooks"
HOOK_SECONDS = 90
# The phases of the hooks of the library chart: the migration and the Job for Kafka.
PHASES = {"presync": "PreSync", "sync": "Sync"}


def run(
    command: str, *args: str, env: Mapping[str, str] | None = None
) -> tuple[int, str, dict[str, Any]]:
    """Run one command; return its exit code, all of its output and its last line."""
    argv = [sys.executable, SCRIPT, command, *args, "--name", NAME, *PORTS]
    print(f"+ {command} {' '.join(args)}", flush=True)
    result = subprocess.run(
        argv, cwd=ROOT, text=True, env=env, capture_output=True, check=False
    )
    output = f"{result.stdout}\n{result.stderr}"
    print(output[-12000:], flush=True)
    lines = result.stdout.strip().splitlines()
    last = lines[-1] if lines else ""
    return result.returncode, output, json.loads(last) if last.startswith("{") else {}


def expect(condition: bool, message: str) -> None:
    """Stop the scenario when a condition does not hold."""
    if not condition:
        raise SystemExit(f"FAILED: {message}")
    print(f"ok: {message}", flush=True)


def file(name: str) -> tuple[str, str]:
    """The arguments for one services file of the fixtures."""
    return "--services-file", str(FIXTURES / f"{name}.yaml")


def start(services: Sequence[str]) -> None:
    """S10.1, S10.4, S10.5: the developer's way, with the services that were given."""
    empty = STATE / "empty-path"
    empty.mkdir(parents=True, exist_ok=True)
    code, output, _ = run("up", env={**os.environ, "PATH": str(empty)})
    expect(code == 2 and "docker is not installed" in output, "Docker is named")
    chosen = ("--services", ",".join(services))
    code, _, last = run("up", *chosen)
    expect(code == 0 and last["services"] == list(services), "one command starts it")
    if "openQuestion" in last:
        print("::warning::the start took more than 15 minutes (OQ-3)")
    expect(run("test")[0] == 0, "hosts, seed data and the rule for Secrets")
    code, output, _ = run("logs", "api")
    expect(code == 0 and "GET / HTTP" in output, "the logs of the API are shown")
    expect(run("stop")[0] == 0 and run("up", *chosen)[0] == 0, "it starts again")
    measured = (STATE / NAME / "measurements.json").read_text(encoding="utf-8")
    print(f"warm start: {measured}\ncold start: {json.dumps(last)}", flush=True)
    expect(run("down")[0] == 0 and not (STATE / NAME).exists(), "nothing stays")


def tilt(_services: Sequence[str]) -> None:
    """S10.3: a service builds and runs; a missing checkout is named."""
    code, output, _ = run("tilt", "--mode", "ci", *file("services"))
    expect(code == 0, "Tilt builds and starts the service")
    expect("the fragment of probe-svc ran" in output, "its own Tiltfile is included")
    # Only the hook differs, and Argo CD starts no sync for that itself.
    code, output, _ = run("up", *file("broken-hook-after"))
    expect(code == 1 and "probe-svc-migrate" in output, "a changed hook runs")
    code, output, _ = run("tilt", "--mode", "ci", *file("missing"))
    named = "git clone https://github.com/VilnaCRM-Org/absent-svc.git" in output
    expect(code != 0 and named, "Tilt names the repository of a missing checkout")


def faults(_services: Sequence[str]) -> None:
    """S36.32 and S10.2: what must stop a service pull request."""
    for name, reason in (
        ("broken-hook", "probe-svc-migrate"),
        ("broken-hook-after", "probe-svc-migrate"),
        ("secret", "vilna-tenancy-secrets"),
    ):
        code, output, _ = run("install", "probe-svc", *file(name))
        errors = [line for line in output.splitlines() if line.startswith("error: ")]
        expect(code == 1 and any(reason in line for line in errors), f"{name} fails")
        expect(not (STATE / NAME).exists(), "its cluster is deleted")


def stores(name: str, needs: Sequence[str]) -> list[tuple[str, int, str]]:
    """The stores of a service that this checkout has already."""
    found = {**STORES}
    if name == "notification-service":
        found["valkey"] = HISTORY
    return [found[item] for item in needs if (ROOT / "platform/addons" / item).is_dir()]


def stand_ins(folder: Path) -> tuple[Path, dict[str, list[tuple[str, int, str]]]]:
    """``local/services.yaml`` with every switch on and a stand-in as each checkout."""
    document = yaml.safe_load((ROOT / "local/services.yaml").read_text("utf-8"))
    reach = {}
    for name, entry in document["services"].items():
        entry["path"] = str(folder / "no-checkout")
        if name not in BACKENDS:
            continue
        expect(entry["enabled"] is False, f"{name} is off")
        reach[name] = stores(name, entry["needs"])
        classes = [item[2] for item in reach[name]]
        library = {"name": name, "egress": {"classes": classes}}
        # A service behind the edge may have no Job (docs/platform-tenancy.md).
        hook = {"enabled": name != "api-gateway"}
        entry |= {"enabled": True, "path": str(FIXTURES / "probe")}
        entry["values"] = {"vilna-service": library, "hook": hook}
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(FIXTURES / "backends/tenants", folder / "tenants")
    target = folder / "services.yaml"
    target.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    return target, reach


def kubectl(namespace: str, *args: str) -> list[str]:
    """A command of the pinned kubectl for the cluster of this scenario."""
    program = next(STATE.glob("tools-*/bin/kubectl"))
    argv = [str(program), "--kubeconfig", str(STATE / NAME / "kubeconfig")]
    return [*argv, "--namespace", namespace, *args]


def connect(name: str, host: str, port: int) -> bool:
    """Whether a pod of the service opens a connection to a store."""
    argv = kubectl(f"{name}-test")
    pods = subprocess.run(
        [*argv, "get", "pods", "--field-selector=status.phase=Running", "-o", "name"],
        text=True,
        capture_output=True,
        check=True,
    ).stdout.split()
    command = ["--", "python3", "-c", CONNECT, host, str(port)]
    result = subprocess.run(
        [*argv, "exec", pods[0], *command], text=True, capture_output=True, check=False
    )
    print(result.stderr[-500:], flush=True)
    return result.returncode == 0


def backends(_services: Sequence[str]) -> None:
    """FR-55, S10.2, S10.4: the whole product, stand-ins for the missing images."""
    services, reach = stand_ins(STATE / "stand-ins")
    code, _, last = run("up", "--services-file", str(services), "--with", "flags")
    expect(code == 0, "every service starts from its switch")
    expect(set(last["services"]) == {"website", "crm", *BACKENDS}, "none is skipped")
    expect("openQuestion" not in last, "the whole product starts within 15 minutes")
    print(f"whole product: {json.dumps(last)}", flush=True)
    code, _, _ = run("test", "--services-file", str(services))
    expect(code == 0, "hosts, seed data and the labels of the Secrets")
    for name, addresses in reach.items():
        for host, port, _ in addresses:
            expect(connect(name, host, port), f"{name} reaches {host}:{port}")


def hook_applications(names: Sequence[str]) -> None:
    """Serve the migration Job of the real library chart to one Application per name."""
    folder = STATE / NAME / "srv" / HOOKS
    shutil.copytree(ROOT / "tests/charts/vilna-service-consumer", folder)
    shutil.copytree(ROOT / "charts/vilna-service", folder / "charts/vilna-service")
    shutil.copy(FIXTURES / "hooks/templates/all.yaml", folder / "templates")
    git = "git -c user.name=e2e -c user.email=e2e@invalid -c commit.gpgsign=false"
    for step in ("init -q -b main", "add --all", "commit -q -m chart"):
        subprocess.run([*git.split(), *step.split()], cwd=folder, check=True)
    # The image of Argo CD is on the node already.
    path = "jsonpath={.spec.template.spec.containers[0].image}"
    argv = kubectl("vilna-local", "get", "deployment/git", "-o", path)
    image, _, digest = subprocess.check_output(argv, text=True).partition("@")
    objects = list(yaml.safe_load_all((FIXTURES / "hooks/objects.yaml").read_text()))
    template = objects.pop()
    for name in names:
        kind, phase, _number = name.split("-")
        library = {
            "name": name,
            "image": {"repository": image.rpartition(":")[0], "digest": digest},
            "migration": {"enabled": True, "command": ["true"]},
        }
        shape = {"fixed": kind == "fixed", "phase": PHASES[phase]}
        app = json.loads(json.dumps(template))
        app["metadata"]["name"] = name
        helm = {"valuesObject": {"vilna-service": library, **shape}}
        app["spec"]["source"]["helm"] = helm
        objects.append(app)
    argv = kubectl("argocd", "apply", "-f", "-")
    subprocess.run(argv, input=yaml.safe_dump_all(objects), text=True, check=True)
    ready = yaml.safe_load((FIXTURES / "hooks/ready.yaml").read_text())
    ready["spec"]["template"]["spec"]["containers"][0]["image"] = f"{image}@{digest}"
    argv = kubectl(HOOKS, "apply", "-f", "-")
    subprocess.run(argv, input=yaml.safe_dump(ready), text=True, check=True)


def slow_cache() -> None:
    """Let Argo CD see a change up to 10 s late instead of 0.1 s, by its own setting.

    A slow watch does the same. Without it the fault of issue 923 is there too, but not
    in every run. Argo CD manages this ConfigMap and would set it back, so its
    controller restarts at once.
    """
    setting = {"controller.cluster.cache.events.processing.interval": "10s"}
    patch = ("patch", "configmap/argocd-cmd-params-cm", "--type=merge", "-p")
    pod = "pod/argocd-application-controller-0"
    for args in (
        (*patch, json.dumps({"data": setting})),
        ("delete", pod),
        ("wait", "--for=create", pod, "--timeout=60s"),
        ("wait", "--for=condition=Ready", pod, "--timeout=120s"),
    ):
        subprocess.run(kubectl("argocd", *args), check=True)


def follow(namespace: str, kind: str, *fields: str) -> subprocess.Popen[str]:
    """Write one line with these fields to a file at every change of an object."""
    line = " ".join(f"{{{field}}}" for field in fields)
    argv = kubectl(namespace, "get", kind, "--watch", "-o", f"jsonpath={line}\n")
    with (STATE / NAME / f"{kind}.txt").open("w") as target:
        return subprocess.Popen(argv, stdout=target, text=True)


def seen(kind: str) -> list[list[str]]:
    """The lines that ``follow`` wrote so far."""
    text = (STATE / NAME / f"{kind}.txt").read_text(encoding="utf-8")
    return [line.split() for line in text.splitlines()]


def wait_for_watches(**expected: set[str]) -> None:
    """Wait until each watch has listed what exists; then it misses no later event."""
    until = time.monotonic() + 60
    for kind, names in expected.items():
        while not names <= {word for row in seen(kind) for word in row}:
            if time.monotonic() > until:
                raise SystemExit(f"FAILED: the watch of the {kind} is not ready")
            time.sleep(0.2)


def verdicts() -> dict[tuple[str, str], str]:
    """How Argo CD judged each release of each Application."""
    rows = [row for row in seen("applications") if len(row) == 3]
    final = ("Succeeded", "Failed", "Error")
    return {(name, release): phase for name, release, phase in rows if phase in final}


def release_in_turn(name: str, until: float) -> None:
    """Sync one release after the other; the hook of every second one ends with 3."""
    for release in itertools.count():
        migration = {"command": ["sh", "-c", f"exit {release % 2 * 3}"]}
        library = {"config": {"RELEASE": str(release)}, "migration": migration}
        source = {"helm": {"valuesObject": {"vilna-service": library}}}
        info = [{"name": "release", "value": str(release)}]
        operation = {"info": info, "sync": {"prune": True}}
        patch = json.dumps({"spec": {"source": source}, "operation": operation})
        argv = ("patch", f"applications/{name}", "--type=merge", "-p", patch)
        subprocess.run(kubectl("argocd", *argv), check=True, capture_output=True)
        while (name, str(release)) not in verdicts():
            if time.monotonic() > until + 120:
                raise SystemExit(f"FAILED: release {release} of {name} did not end")
            time.sleep(0.2)
        if time.monotonic() > until:
            return
        # Without chance the syncs would follow the ticks of the cache.
        time.sleep(random.uniform(0, 5))


def failed_jobs() -> set[tuple[str, str]]:
    """The Application and the release of each Job that the watch saw fail."""
    rows = seen("jobs")
    return {(name, release) for _, name, release, *ends in rows if "Failed" in ends}


def wrong_verdicts(kind: str) -> list[str]:
    """Syncs that ended otherwise than their own Job, known by its UID in the watch."""
    jobs: dict[tuple[str, str], dict[str, list[str]]] = {}
    for uid, name, release, *conditions in seen("jobs"):
        jobs.setdefault((name, release), {})[uid] = conditions
    found = []
    for (name, release), phase in verdicts().items():
        own = list(jobs.get((name, release), {}).values())
        result = "Complete" if phase == "Succeeded" else "Failed"
        if name.startswith(kind) and not any(result in item for item in own):
            found.append(f"{phase}: release {release} of {name}, its Job: {own}")
    return found


def hooks(_services: Sequence[str]) -> None:
    """Issue 923: a new release is judged by its own hook Job, never by an older one."""
    expect(run("up", *file("services"))[0] == 0, "the cluster starts")
    names = [
        f"{kind}-{phase}-{number}"
        for kind in ("fixed", "library")
        for phase in PHASES
        for number in range(3)
    ]
    hook_applications(names)
    slow_cache()
    state = ".status.operationState"
    app = r".metadata.labels.app\.kubernetes\.io/instance"
    release = ".spec.template.spec.containers[0].env[0].value"
    syncs = (".metadata.name", f"{state}.operation.info[0].value", f"{state}.phase")
    jobs = (".metadata.uid", app, release, ".status.conditions[*].type")
    watches = [follow("argocd", "applications", *syncs), follow(HOOKS, "jobs", *jobs)]
    wait_for_watches(applications=set(names), jobs={"ready"})
    until = time.monotonic() + HOOK_SECONDS
    with ThreadPoolExecutor(len(names)) as pool:
        list(pool.map(release_in_turn, names, itertools.repeat(until)))
    # A Job that Argo CD did not wait for still runs.
    time.sleep(10)
    for watch in watches:
        watch.terminate()
    broken = [name for name, number in verdicts() if int(number) % 2]
    wrong = {kind: wrong_verdicts(kind) for kind in ("fixed", "library")}
    for kind, lines in wrong.items():
        tries = sum(name.startswith(kind) for name in broken)
        print("\n  ".join([f"{kind}: {tries} releases with a broken hook", *lines]))
    # Without a broken release of each Application the last check would prove nothing.
    expect(set(broken) == set(names), "every Application had a release that must fail")
    failed = failed_jobs()
    unseen = set(names) - {name for name, _ in failed}
    expect(
        not unseen,
        f"every Application had a Job that failed; without one: {len(unseen)}",
    )
    ended = verdicts().items()
    refused = {key[0] for key, end in ended if end != "Succeeded" and key in failed}
    library = {name for name in names if name.startswith("library")}
    expect(
        library <= refused, "each Application with the library chart had a failed sync"
    )
    missed = [line for line in wrong["fixed"] if line.startswith("Succeeded")]
    text = f"with a fixed name {len(missed)} syncs Succeeded, but their Job did not"
    expect(bool(missed), text)
    expect(not wrong["library"], "with the library chart each Job decides its own sync")


SCENARIOS: dict[str, Callable[[Sequence[str]], None]] = {
    "start": start,
    "tilt": tilt,
    "faults": faults,
    "backends": backends,
    "hooks": hooks,
}


def main() -> None:
    """Run one scenario and delete its cluster, whatever happens."""
    services = sys.argv[2:]
    try:
        SCENARIOS[SCENARIO](services or ["website"])
    finally:
        run("down")


if __name__ == "__main__":
    main()
