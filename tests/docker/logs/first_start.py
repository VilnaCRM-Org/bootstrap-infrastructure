"""First start of the add-on logs on nodes that are full of old container logs.

Three collectors read their whole backlog and send it to one empty store at the same
time, as on the three nodes of prod. The kernel must kill neither, every line must
arrive, and the store must stay clear of its memory limit. With ``--helm`` it writes the
images, arguments, variables and limits of the chart to a file. Without, it runs them
and needs only Docker and the standard library.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import random
import shutil
import subprocess  # nosec B404 - docker and helm with fixed arguments
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
CHART = ROOT / "platform/addons/logs"
NAME = "logs-first-start"
NODES = 3
PODS = 20
LINES = 24_000  # of each pod: about 90 MiB on each node
SECONDS = 180
PEAK_SHARE = 0.85  # of the memory limit; 0.77 was the most in six runs


def render(helm: str, out: Path) -> None:
    """Write what the two workloads of prod run with."""
    import yaml  # not on the machine that runs the containers

    argv = [helm, "template", "logs", str(CHART), "--namespace", "logs"]
    argv += ["--values", str(CHART / "values-prod.yaml"), "--set", "enabled=true"]
    argv += ["--set", "proxy.enabled=false"]
    text = subprocess.run(argv, check=True, capture_output=True, text=True).stdout  # nosec B603
    found: dict[str, Any] = {}
    for doc in filter(None, yaml.safe_load_all(text)):
        name = doc["metadata"]["name"]
        if doc["kind"] in {"DaemonSet", "StatefulSet"}:
            (container,) = doc["spec"]["template"]["spec"]["containers"]
            found[name] = {
                "image": container["image"],
                "args": container["args"],
                "env": {
                    item["name"]: item["value"]
                    for item in container.get("env", [])
                    if "value" in item
                },
                "memory": container["resources"]["limits"]["memory"],
            }
        elif doc["kind"] == "ConfigMap" and name == "vector":
            found["config"] = doc["data"]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(found), encoding="utf-8")


def docker(*argv: str) -> str:
    """Run one docker command and return what it prints."""
    return subprocess.run(  # nosec B603 B607
        ["docker", *argv], check=True, capture_output=True, text=True
    ).stdout.strip()


def write_logs(folder: Path) -> None:
    """The old lines of one node, in the form of the container runtime."""
    rng = random.Random(1)  # nosec B311 - made-up lines
    now = dt.datetime.now(dt.timezone.utc)
    for pod in range(PODS):
        target = folder / f"ns{pod}_app-{pod}_{pod:08d}-0000" / "app"
        target.mkdir(parents=True)
        with (target / "0.log").open("w", encoding="utf-8") as file:
            for number in range(LINES):
                age = dt.timedelta(seconds=rng.random() * 86_400)
                stamp = (now - age).isoformat().replace("+00:00", "Z")
                line = {
                    "level": "INFO",
                    "trace_id": f"{rng.getrandbits(128):032x}",
                    "msg": "request done",
                    "n": number,
                    "ms": rng.random() * 100,
                }
                file.write(f"{stamp} stdout F {json.dumps(line)}\n")


def start(name: str, part: dict[str, Any], *extra: str) -> None:
    """Start one container with the memory limit and the variables of the chart."""
    memory = part["memory"].removesuffix("Mi") + "m"
    argv = ["run", "--detach", "--name", name, "--network", NAME, "--restart", "always"]
    argv += ["--memory", memory, "--memory-swap", memory, "--read-only"]
    for key, value in part["env"].items():
        argv += ["--env", f"{key}={value}"]
    docker(*argv, *extra, part["image"], *part["args"])


def stored(port: str) -> int:
    """How many lines the store finds, 0 while it does not answer."""
    url = f"http://127.0.0.1:{port}/select/logsql/query?query=*%20%7C%20count()%20n"
    try:
        with urllib.request.urlopen(url, timeout=20) as answer:  # nosec B310
            return int(json.loads(answer.read() or b'{"n":0}')["n"])
    except OSError:
        return 0


def peak(port: str) -> float:
    """The most memory that the store has held, in MiB, by its own count."""
    url = f"http://127.0.0.1:{port}/metrics"
    with urllib.request.urlopen(url, timeout=20) as answer:  # nosec B310
        lines = answer.read().decode().splitlines()
    name = "process_resident_memory_peak_bytes "
    (value,) = (line for line in lines if line.startswith(name))
    return float(value.split()[1]) / 2**20


def clean(names: list[str]) -> None:
    """Remove the containers with their volumes, and the network."""
    for argv in (["rm", "--force", "--volumes", *names], ["network", "rm", NAME]):
        with contextlib.suppress(subprocess.CalledProcessError):
            docker(*argv)


def run(rendered: Path) -> int:
    """Start everything, wait for the lines, and count the restarts."""
    parts = json.loads(rendered.read_text(encoding="utf-8"))
    store, nodes = f"{NAME}-store", [f"{NAME}-{n}" for n in range(NODES)]
    want = NODES * PODS * LINES
    clean([store, *nodes])
    folder = Path(tempfile.mkdtemp(prefix=NAME))
    try:
        folder.chmod(0o755)
        write_logs(folder / "pods")
        (folder / "config").mkdir()
        for key, text in parts["config"].items():
            (folder / "config" / key).write_text(text, encoding="utf-8")
        docker("network", "create", NAME)
        # Root only here: it may write to the new volume without a second container.
        flags = ["--user", "0", "--volume", "/data", "--publish", "127.0.0.1::9428"]
        flags += ["--network-alias", "victoria-logs"]
        start(store, parts["victoria-logs"], *flags)
        for name in nodes:
            flags = ["--volume", f"{folder}/pods:/var/log/pods:ro"]
            flags += ["--volume", f"{folder}/config:/etc/vector:ro"]
            flags += [
                "--volume",
                "/vector-data-dir",
                "--env",
                f"VECTOR_NODE_NAME={name}",
            ]
            start(name, parts["vector"], *flags)
        began, count, restarts = time.monotonic(), 0, {}
        while time.monotonic() - began < SECONDS:
            time.sleep(3)
            restarts = {
                name: int(docker("inspect", "--format", "{{.RestartCount}}", name))
                for name in [store, *nodes]
            }
            if any(restarts.values()):
                break
            # A new port after each restart, so it is read each time.
            count = stored(docker("port", store, "9428").rsplit(":", 1)[-1])
            if count >= want:
                break
        took = time.monotonic() - began
        print(f"{count} of {want} lines after {took:.0f} s, restarts {restarts}")
        if count < want or any(restarts.values()):
            print("FAIL: a program was killed or lines are missing")
            return 1
        # Whether the kernel kills depends on chance and on the CPUs of the machine, the
        # peak much less.
        most = PEAK_SHARE * int(parts["victoria-logs"]["memory"].removesuffix("Mi"))
        held = peak(docker("port", store, "9428").rsplit(":", 1)[-1])
        print(f"the store held {held:.0f} MiB, allowed are {most:.0f}")
        print("PASS" if held <= most else "FAIL: the store is too close to its limit")
        return 0 if held <= most else 1
    finally:
        clean([store, *nodes])
        shutil.rmtree(folder, ignore_errors=True)


def main() -> int:
    """Run one of the two steps."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rendered", type=Path, required=True)
    parser.add_argument("--helm", help="render the chart with this helm, and stop")
    args = parser.parse_args()
    if args.helm:
        render(args.helm, args.rendered)
        return 0
    return run(args.rendered)


if __name__ == "__main__":
    sys.exit(main())
