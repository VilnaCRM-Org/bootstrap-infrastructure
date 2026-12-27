#!/usr/bin/env python3
"""End-to-end tests of the local cluster with real Docker and k3d (E10, S36.32).

    uv run python tests/e2e/local_cluster_e2e.py start|tilt|faults|backends

``start`` is the way of a developer on a clean computer: a missing program is named,
one command starts the cluster, the hosts answer, and a second start works. ``tilt``
runs Tilt with a test service. ``faults`` proves that a broken hook Job and a Secret
with data stop an install. ``backends`` turns on the services that wait for their
images, each with a stand-in, together with the website, the CRM and the data tier.
Every scenario deletes its cluster.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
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
OFFSET = {"start": 0, "tilt": 1, "faults": 2, "backends": 3}.get(SCENARIO, 0)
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


def connect(name: str, host: str, port: int) -> bool:
    """Whether a pod of the service opens a connection to a store."""
    kubectl = next(STATE.glob("tools-*/bin/kubectl"))
    argv = [str(kubectl), "--kubeconfig", str(STATE / NAME / "kubeconfig")]
    argv += ["--namespace", f"{name}-test"]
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


SCENARIOS: dict[str, Callable[[Sequence[str]], None]] = {
    "start": start,
    "tilt": tilt,
    "faults": faults,
    "backends": backends,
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
