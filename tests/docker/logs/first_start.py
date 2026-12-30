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
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
CHART = ROOT / "platform/addons/logs"
NAME = "logs-first-start"
NODES = 3
PODS = 20
# A line of these gives a second record, the safe one. Two pods of each.
SERVICES = ("api-gateway", "crm", "user-service", "website")
LINES = 24_000  # of each pod: about 90 MiB on each node
SECONDS = 180
# Of the memory limit. Nine runs with the values of the chart held 162 to 169 MiB of
# 256, so up to 0.66; a machine of GitHub took about 15 MiB more than that one. Without
# the two variables of the store the kernel killed it, or it held 260 MiB.
PEAK_SHARE = 0.85
UNITS = {"Ki": 2**10, "Mi": 2**20, "Gi": 2**30, "k": 10**3, "M": 10**6, "G": 10**9}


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


def size(quantity: str) -> int:
    """A memory quantity of Kubernetes in bytes, which Docker takes too."""
    for unit, factor in UNITS.items():
        if quantity.endswith(unit):
            return int(float(quantity.removesuffix(unit)) * factor)
    return int(quantity)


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
        space = (*SERVICES, *SERVICES)[pod] if pod < 2 * len(SERVICES) else f"ns{pod}"
        target = folder / f"{space}_app-{pod}_{pod:08d}-0000" / "app"
        target.mkdir(parents=True)
        with (target / "0.log").open("w", encoding="utf-8") as file:
            # The collector withholds the first line and stores a marker. Vector knows a
            # file by this line, so it must differ, as the times of the runtime do.
            stamp = now.isoformat().replace("+00:00", "Z")
            file.write(f"{stamp} stdout F start of app-{pod}\n")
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
    memory = str(size(part["memory"]))
    argv = ["run", "--detach", "--name", name, "--network", NAME, "--restart"]
    # Counts a kill, and does not come back after a reboot as `always` does.
    argv += [
        "on-failure:20",
        "--memory",
        memory,
        "--memory-swap",
        memory,
        "--read-only",
    ]
    for key, value in part["env"].items():
        argv += ["--env", f"{key}={value}"]
    docker(*argv, *extra, part["image"], *part["args"])


def ask(port: str, query: str) -> list[dict[str, str]]:
    """The answer of the store to one query."""
    text = urllib.parse.urlencode({"query": query})
    url = f"http://127.0.0.1:{port}/select/logsql/query?{text}"
    with urllib.request.urlopen(url, timeout=60) as answer:  # nosec B310
        return [json.loads(line) for line in answer.read().splitlines()]


def stored(port: str) -> int:
    """How many lines the store finds, 0 while it does not answer."""
    try:
        return int(ask(port, "* | count() n")[0]["n"])
    except (OSError, IndexError):
        return 0


def complete(port: str) -> bool:
    """Whether each pod of each node has each of its numbers once.

    As many lines as numbers, and as many different numbers, leave no room for a missing
    line. One pod at a time, so that the small store holds few numbers at once.
    """
    right = {"n": str(LINES), "u": str(LINES), "low": "0", "high": str(LINES - 1)}
    for pod in range(PODS):
        query = f"""pod:="app-{pod}" | extract '"n": <number>,' | filter number:*"""
        query += " | stats by (node) count() n, count_uniq(number) u"
        query += ", min(number) low, max(number) high"
        found = {row.pop("node"): row for row in ask(port, query)}
        if len(found) != NODES or any(row != right for row in found.values()):
            print(f"lines of app-{pod}: {found}")
            return False
    return True


def killed(names: list[str]) -> list[str]:
    """The containers that were restarted or do not run."""
    form = "{{.RestartCount}} {{.State.Running}}"
    return [
        name for name in names if docker("inspect", "--format", form, name) != "0 true"
    ]


def peak(port: str) -> float:
    """The most memory that the store has held, in MiB, by its own count."""
    url = f"http://127.0.0.1:{port}/metrics"
    with urllib.request.urlopen(url, timeout=20) as answer:  # nosec B310
        lines = answer.read().decode().splitlines()
    name = "process_resident_memory_peak_bytes "
    (value,) = (line for line in lines if line.startswith(name))
    return float(value.split()[1]) / 2**20


def host_port(name: str) -> str:
    """The port of the store on this machine, none while it restarts."""
    try:
        return docker("port", name, "9428").rsplit(":", 1)[-1]
    except subprocess.CalledProcessError:
        return "9"


def clean(names: list[str]) -> None:
    """Remove the containers with their volumes, and the network."""
    for argv in (["rm", "--force", "--volumes", *names], ["network", "rm", NAME]):
        with contextlib.suppress(subprocess.CalledProcessError):
            docker(*argv)


def run(rendered: Path) -> int:
    """Start everything, wait for the lines, and count the restarts."""
    parts = json.loads(rendered.read_text(encoding="utf-8"))
    store, nodes = f"{NAME}-store", [f"{NAME}-{n}" for n in range(NODES)]
    want = NODES * (PODS + 2 * len(SERVICES)) * (LINES + 1)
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
        began, count, bad = time.monotonic(), 0, []
        while count < want and not bad and time.monotonic() - began < SECONDS:
            time.sleep(3)
            # A new port after each restart, so it is read each time.
            count = stored(host_port(store))
            bad = killed([store, *nodes])
        took = time.monotonic() - began
        print(
            f"{count} of {want} records after {took:.0f} s, {count / took:.0f} a second"
        )
        if bad or count < want:
            print(f"FAIL: lines are missing, or these were killed: {bad}")
            return 1
        # Whether the kernel kills depends on chance and on the CPUs of the machine, the
        # peak much less. It is read before the larger query below.
        most = PEAK_SHARE * size(parts["victoria-logs"]["memory"]) / 2**20
        held = peak(host_port(store))
        print(f"the store held {held:.0f} MiB, allowed are {most:.0f}")
        whole = complete(host_port(store))
        bad = killed([store, *nodes])
        if held > most or not whole or bad:
            print(f"FAIL: each line once: {whole}, killed: {bad}, or too much memory")
            return 1
        print("PASS")
        return 0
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
