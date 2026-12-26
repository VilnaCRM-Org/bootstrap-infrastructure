#!/usr/bin/env python3
"""Prove the add-on flags in a throwaway k3s cluster (S28.1, S28.4). See README.md.

``prove.py setup`` installs the scene and the chart; every other name runs one check and
exits with 1 when it does not hold. It refuses a cluster that has Argo CD.
"""

from __future__ import annotations

import json
import subprocess  # nosec B404
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CHART = ROOT / "platform/addons/flags"
IMAGES = {
    "python": "docker.io/library/python:3.14.10-alpine3.24"
    "@sha256:5862d971d1f0ae26b258cefa4e893556b1d3aba81bd2ff30888704ad378bab67",
    "kafka": "docker.io/apache/kafka:4.1.1"
    "@sha256:0bc1bb2478f45b6cea78864df86acdc11e8df2c5172477819a4d12942cbe5d40",
    "vector": "docker.io/timberio/vector:0.51.1-distroless-static"
    "@sha256:c7d98459352019bbc41904e5a16b1d938bf5c631ac3c0fe6d44c9d9788c8753b",
}
TOPIC = "flags.evaluations.v1"
BROKER = ("--bootstrap-server", "localhost:9092")
PATH = "deploy/flags/prod.yaml"
RELAY = "deploy/flags"
FILES = {
    name: f"/repos/VilnaCRM-Org/{name}/contents/{PATH}" for name in ("website", "crm")
}
TENANT = {
    "name": "probe",
    "team": "platform",
    "ingress": {"from": "edge", "ports": [8080]},
    "scrapePorts": [],
    "egress": ["flags"],
    "kafka": False,
    "gateway": False,
    "size": "small",
}


def run(*argv: str, text: str | None = None, check: bool = True) -> str:
    done = subprocess.run(  # nosec B603
        argv, input=text, capture_output=True, text=True, check=False, timeout=180
    )
    if check and done.returncode:
        raise SystemExit(f"{' '.join(argv[:6])}: {done.stderr.strip()[-800:]}")
    return done.stdout


def kubectl(*argv: str, text: str | None = None, check: bool = True) -> str:
    return run("kubectl", *argv, text=text, check=check)


def show(name: str, good: bool, **facts: object) -> None:
    print("PASS" if good else "FAIL", name, json.dumps(facts))
    if not good:
        raise SystemExit(1)


def wait(what: str, seconds: float, test: Any) -> float:
    """Return after how many seconds ``test`` was true."""
    start = time.time()
    while not test():
        if time.time() - start > seconds:
            raise SystemExit(f"FAIL {what}: not within {seconds} seconds")
        time.sleep(0.5)
    return round(time.time() - start, 1)


# ------------------------------------------------------------------------- the scene


def flag(rule: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {"variations": {"on": True, "off": False}, "defaultRule": rule, **more}


def split(percent: float) -> dict[str, Any]:
    return {"percentage": {"on": percent, "off": 100 - percent}}


def put(path: str, body: str) -> None:
    """Change the fake GitHub: "merge" a file, or start and end an outage."""
    code = (
        "import sys,urllib.request as u;"
        "u.urlopen(u.Request('http://127.0.0.1:8080'+sys.argv[1],"
        "sys.stdin.buffer.read(),method='PUT'))"
    )
    argv = ("-n", "scratch", "exec", "-i", "github", "--", "python3", "-c", code, path)
    kubectl(*argv, text=body)


def merge(service: str, flags: dict[str, Any]) -> None:
    put(FILES[service], yaml.safe_dump(flags))


def client(*argv: str, namespace: str = "probe", pod: str = "client") -> dict[str, Any]:
    code = (HERE / "client.py").read_text(encoding="utf-8")
    command = ("-n", namespace, "exec", "-i", pod, "--", "python3", "-", *argv)
    # The last line; a load prints "started" before it.
    answer: dict[str, Any] = json.loads(kubectl(*command, text=code).splitlines()[-1])
    return answer


def is_on(name: str) -> bool:
    return bool(client("share", name, "1")["share"] == 100)


def is_off(name: str) -> bool:
    """The relay answers "off"; no answer is not enough."""
    answer = client("share", name, "1")
    return bool(answer["share"] == answer["failed"] == 0)


def share(name: str, users: int) -> dict[str, Any]:
    answer = client("share", name, str(users))
    if answer["failed"]:
        raise SystemExit(f"FAIL {name}: {answer['failed']} users got no value")
    return answer


@contextmanager
def running_load(*argv: str) -> Iterator[subprocess.Popen[str]]:
    """A load in the pod of the service, from the moment when all connections work."""
    command = ("kubectl", "-n", "probe", "exec", "-i", "client", "--", "python3", "-")
    pipe = subprocess.PIPE
    with subprocess.Popen(  # nosec B603
        (*command, "load", *argv), stdin=pipe, stdout=pipe, text=True
    ) as load:
        assert load.stdin and load.stdout  # nosec B101
        load.stdin.write((HERE / "client.py").read_text(encoding="utf-8"))
        load.stdin.close()
        if load.stdout.readline() != "started\n":
            raise SystemExit("FAIL the load did not start")
        yield load


def result(load: subprocess.Popen[str]) -> dict[str, Any]:
    assert load.stdout  # nosec B101
    answer: dict[str, Any] = json.loads(load.stdout.read())
    return answer


def relay(path: str, port: int = 1032) -> str:
    """Read the relay through its own pod, the way the kubelet does."""
    code = (
        "import sys,urllib.request as u;"
        "print(u.urlopen(f'http://127.0.0.1:{sys.argv[1]}',timeout=3).read().decode())"
    )
    argv = ("exec", RELAY, "-c", "refresh", "--", "python3", "-c", code)
    return kubectl("-n", "flags", *argv, f"{port}{path}")


def metric(name: str, port: int = 1032) -> float:
    for line in relay("/metrics", port).splitlines():
        if line.startswith(name + " "):
            return float(line.split()[1])
    raise SystemExit(f"FAIL no metric {name}")


def one_pod() -> None:
    """A pod of an earlier rollout that still stops could answer for the new one."""
    pods = ("-n", "flags", "get", "pods", "-o", "name")
    wait("one pod", 60, lambda: len(kubectl(*pods).split()) == 1)


def install(exporters: list[dict[str, Any]] | None = None, log: bool = False) -> None:
    """Apply the chart as in prod, except for the address of GitHub."""
    sources = [
        {"repository": f"VilnaCRM-Org/{name}", "branch": "main", "path": PATH}
        for name in FILES
    ]
    values = {
        "enabled": True,
        "retriever": {"tokenSecret": "flags-github", "sources": sources},
        "evaluationLog": {"enabled": log},
        "monitoring": {"enabled": False},
    }
    argv = ("template", "flags", str(CHART), "-n", "flags")
    files = ("-f", str(CHART / "values-prod.yaml"), "-f", "-")
    rendered = run("helm", *argv, *files, text=yaml.safe_dump(values))
    docs = [doc for doc in yaml.safe_load_all(rendered) if doc]
    for doc in docs:
        if doc["kind"] == "ConfigMap":
            config = yaml.safe_load(doc["data"]["goff-proxy.yaml"])
            for item in config["retrievers"]:
                item["baseUrl"] = "http://github.scratch.svc.cluster.local:443"
            if exporters is not None:
                config["exporters"] = exporters
            text = doc["data"]["goff-proxy.yaml"] = yaml.safe_dump(config)
    for doc in docs:
        if doc["kind"] == "Deployment":
            doc["spec"]["template"]["metadata"]["annotations"]["proof/config"] = text
    kubectl("apply", "-n", "flags", "-f", "-", text=yaml.safe_dump_all(docs))
    kubectl("-n", "flags", "rollout", "status", RELAY, "--timeout=90s")
    one_pod()


def client_pod(name: str, labels: dict[str, str]) -> dict[str, Any]:
    safe = {
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": True,
        "capabilities": {"drop": ["ALL"]},
    }
    container = {
        "name": "client",
        "image": IMAGES["python"],
        "command": ["sleep", "infinity"],
        "securityContext": safe,
    }
    user = {
        "runAsNonRoot": True,
        "runAsUser": 65532,
        "seccompProfile": {"type": "RuntimeDefault"},
    }
    spec = {"securityContext": user, "containers": [container]}
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": name, "labels": labels},
        "spec": {**spec, "terminationGracePeriodSeconds": 0},
    }


def setup() -> None:
    script = (HERE / "fake_github.py").read_text(encoding="utf-8")
    data = {"fake_github.py": script}
    meta = {"name": "fake-github", "namespace": "scratch"}
    app = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta, "data": data}
    restricted = {"pod-security.kubernetes.io/enforce": "restricted"}
    space = {"apiVersion": "v1", "kind": "Namespace"}
    space["metadata"] = {"name": "flags", "labels": restricted}  # type: ignore[assignment]
    # A dummy: the fake GitHub only counts that some token came.
    secret = {"apiVersion": "v1", "kind": "Secret", "stringData": {"token": "dummy"}}
    secret["metadata"] = {"name": "flags-github", "namespace": "flags"}
    tenancy = run(
        "helm",
        *("template", "probe", str(ROOT / "platform/tenancy"), "-f", "-"),
        text=yaml.safe_dump({"tenant": TENANT}),
    )
    kubectl("apply", "-f", "-", text=yaml.safe_dump(space))
    kubectl("create", "namespace", "scratch", check=False)
    kubectl("apply", "-f", "-", text=yaml.safe_dump_all([app, secret]))
    scene = (HERE / "scene.yaml").read_text(encoding="utf-8")
    for name, image in IMAGES.items():
        scene = scene.replace(f"@{{images.{name}}}", image)
    kubectl("apply", "-f", "-", text=scene)
    kubectl("apply", "-f", "-", text=tenancy)
    label = {"vilna.io/egress-flags": "true"}
    for namespace in ("probe", "probe-test"):
        pods = [client_pod("client", label), client_pod("stranger", {})]
        for pod in pods:
            if namespace == "probe-test":
                pod["spec"]["priorityClassName"] = "vilna-test"
            text = yaml.safe_dump(pod)
            kubectl("-n", namespace, "apply", "-f", "-", text=text)
        kubectl("-n", namespace, "wait", "--for=condition=Ready", "pod", "--all")
    kubectl("-n", "scratch", "wait", "--for=condition=Ready", "pod/github")
    merge("website", {"website.banner": flag({"variation": "off"})})
    merge("crm", {"crm.search": flag({"variation": "on"})})
    install()
    print("ready")


# ------------------------------------------------------------------------- the checks


def change() -> None:
    """S28.1: a merged change of a flag file is served within about 60 seconds."""
    merge("website", {"website.banner": flag({"variation": "off"})})
    wait("off", 60, lambda: is_off("website.banner"))
    merge("website", {"website.banner": flag({"variation": "on"})})
    seconds = wait("on", 60, lambda: is_on("website.banner"))
    seen = json.loads(client_free("/seen"))
    good = seen["with_token"] > 0 and seen["without_token"] == 0
    show("change", good, seconds=seconds, reads=seen["with_token"])


def client_free(path: str) -> str:
    code = (
        "import sys,urllib.request as u;"
        "print(u.urlopen('http://127.0.0.1:8080'+sys.argv[1]).read().decode())"
    )
    return kubectl("-n", "scratch", "exec", "github", "--", "python3", "-c", code, path)


def outage() -> None:
    """S28.1: without GitHub the last flags stay; without a relay the code default."""
    merge("website", {"website.banner": flag({"variation": "on"})})
    wait("on", 60, lambda: is_on("website.banner"))
    put("/down", "1")
    try:
        date = "flags_last_refresh_timestamp_seconds"
        before = metric(date, 9102)
        time.sleep(35)
        held = is_on("website.banner") and metric(date, 9102) - before < 30
        # A new pod must not replace the one that still has flags.
        kubectl("-n", "flags", "rollout", "restart", RELAY)
        time.sleep(20)
        kept = is_on("website.banner")
        kubectl("-n", "flags", "delete", "pods", "--all", "--wait=true")
        time.sleep(8)
        # No value at all: this is when a service uses the default in its code.
        default = client("share", "website.banner", "1")["failed"] == 1
    finally:
        put("/down", "0")
    seconds = wait("recovery", 170, lambda: is_on("website.banner"))
    kubectl("-n", "flags", "rollout", "status", RELAY, "--timeout=90s")
    good = held and kept and default
    facts = {"last_flags": held, "old_pod_kept": kept, "code_default": default}
    show("outage", good, **facts, recovery_seconds=seconds)


def broken() -> None:
    """One broken file stops the updates of every service; the old flags stay."""
    merge("crm", {"crm.search": flag({"variation": "on"})})
    merge("website", {"website.banner": flag({"variation": "on"})})
    wait("on", 60, lambda: is_on("website.banner") and is_on("crm.search"))
    put(FILES["website"], "website.banner: [")
    merge("crm", {"crm.search": flag({"variation": "off"})})
    time.sleep(35)
    held = is_on("website.banner") and is_on("crm.search")
    merge("website", {"website.banner": flag({"variation": "on"})})
    seconds = wait("repair", 60, lambda: is_off("crm.search"))
    show("broken", held, all_kept=held, repair_seconds=seconds)


def steps() -> None:
    """S28.4: the steps 1, 5 and 25 per cent move the share, and nobody drops out."""
    start = datetime.now(timezone.utc) + timedelta(seconds=40)
    plan = [(start + timedelta(seconds=20 * n), p) for n, p in enumerate((1, 5, 25))]
    rollout = [
        {"date": date.isoformat(), "defaultRule": split(part)} for date, part in plan
    ]
    merge("website", {"website.step": flag(split(0), scheduledRollout=rollout)})
    wait("loaded", 38, lambda: '"website.step"' in relay("/metrics"))
    shares, before, sticky = (
        {0: share("website.step", 3000)["share"]},
        set(),
        True,
    )
    for date, part in plan:
        time.sleep(max(0.0, (date - datetime.now(timezone.utc)).total_seconds()) + 4)
        answer = share("website.step", 3000)
        shares[part] = answer["share"]
        sticky = sticky and before <= set(answer["on"])
        before = set(answer["on"])
    near = all(
        abs(seen - part) <= max(0.7, part * 0.12) for part, seen in shares.items()
    )
    show("steps", near and sticky, shares=shares, users_stay_in=sticky)


def ramp() -> None:
    """S28.4: a progressive rollout moves the share with the clock."""
    start = datetime.now(timezone.utc) + timedelta(seconds=35)
    end = start + timedelta(seconds=40)
    rollout = {
        "initial": {"variation": "off", "percentage": 0, "date": start.isoformat()},
        "end": {"variation": "on", "percentage": 100, "date": end.isoformat()},
    }
    merge("website", {"website.ramp": flag({"progressiveRollout": rollout})})
    wait("loaded", 33, lambda: '"website.ramp"' in relay("/metrics"))
    shares = []
    for second in (-2, 10, 20, 30, 42):
        at = start + timedelta(seconds=second)
        time.sleep(max(0.0, (at - datetime.now(timezone.utc)).total_seconds()))
        shares.append(share("website.ramp", 1000)["share"])
    good = shares == sorted(shares) and shares[0] == 0 and shares[-1] == 100
    show("ramp", good and 10 < shares[1] < 50 < shares[3], shares=shares)


def policy() -> None:
    """Who reaches the relay, on which port, and what the relay itself serves."""
    host = "http://flags.flags.svc.cluster.local"
    flags = f"{host}:1031/ofrep/v1/configuration"
    admin = f"{host}:1031/admin/v1/retriever/refresh"
    facts = {
        "service": client("get", flags)["status"] != 0,
        "without_label": client("get", flags, pod="stranger")["status"] == 0,
        "other_environment": client("get", flags, namespace="probe-test")["status"]
        == 0,
        "metrics_port": client("get", f"{host}:1032/metrics")["status"] == 0,
        "refresh_port": client("get", f"{host}:9102/metrics")["status"] == 0,
        "admin_without_key": client("post", admin)["status"] == 401,
        "admin_with_wrong_key": client("post", admin, "made-up")["status"] == 401,
        "no_profiler": client("get", f"{host}:1031/debug/pprof/")["status"] == 404,
    }
    show("policy", all(facts.values()), **facts)


def kafka(on: bool) -> None:
    kubectl("-n", "scratch", "scale", "deploy/kafka", f"--replicas={int(on)}")
    if on:
        kubectl("-n", "scratch", "rollout", "status", "deploy/kafka", "--timeout=90s")
        topic = "--create --if-not-exists --topic".split()
        command = ("/opt/kafka/bin/kafka-topics.sh", *BROKER, *topic, TOPIC)
        kubectl("-n", "scratch", "exec", "deploy/kafka", "--", *command)
    else:
        pods = ("-n", "scratch", "get", "pods", "-l", "app=kafka", "-o", "name")
        wait("Kafka is gone", 60, lambda: not kubectl(*pods).strip())


def events() -> list[dict[str, Any]]:
    """Every event in the topic."""
    script = (
        f"/opt/kafka/bin/kafka-console-consumer.sh {' '.join(BROKER)} "
        f"--topic {TOPIC} --from-beginning --timeout-ms 6000 2>/dev/null"
    )
    text = kubectl("-n", "scratch", "exec", "deploy/kafka", "--", "sh", "-c", script)
    return [json.loads(line) for line in text.splitlines() if line.startswith("{")]


def usage() -> dict[str, float]:
    rss = metric("process_resident_memory_bytes") / 1048576
    return {"goroutines": metric("go_goroutines"), "rss_mib": round(rss)}


@contextmanager
def log_to_vector() -> Iterator[None]:
    """Stream the log of the relay from its first line to the pod vector."""
    logs = ("kubectl", "-n", "flags", "logs", "-f", RELAY, "-c", "relay")
    attach = ("kubectl", "-n", "scratch", "attach", "-i", "vector")
    quiet = subprocess.DEVNULL
    with (
        subprocess.Popen(logs, stdout=subprocess.PIPE) as source,  # nosec B603
        subprocess.Popen(  # nosec B603
            attach, stdin=source.stdout, stdout=quiet, stderr=quiet
        ) as sink,
    ):
        try:
            yield
        finally:
            source.terminate()
            sink.terminate()


def rollout() -> None:
    """A rollout refuses no new connection; each open one may lose one request."""
    merge("website", {"website.banner": flag({"variation": "on"})})
    one_pod()
    wait("on", 60, lambda: is_on("website.banner"))
    banner = ("website.banner", "60")
    with running_load(*banner, "new") as new, running_load(*banner) as kept:
        kubectl("-n", "flags", "rollout", "restart", RELAY)
        kubectl("-n", "flags", "rollout", "status", RELAY, "--timeout=90s")
        one_pod()
        if new.poll() is not None or kept.poll() is not None:
            raise SystemExit("FAIL rollout: the load ended before the old pod was gone")
        facts = {"new_connections": result(new), "open_connections": result(kept)}
    good = all(load["answers"] > 0 == load["off"] for load in facts.values())
    good = good and facts["new_connections"]["errors"] == 0
    show("rollout", good and facts["open_connections"]["errors"] <= 10, **facts)


def shipped() -> None:
    """S28.4: log to Vector to Kafka, the way of the add-on, across a Kafka outage."""
    merge("website", {"website.banner": flag({"variation": "on"})})
    kafka(True)
    kafka(False)
    install(log=True)
    wait("on", 60, lambda: is_on("website.banner"))
    found: set[str] = set()

    def arrived() -> bool:
        keys = {event["userKey"] for event in events()}
        found.update(key for key in keys if key.startswith(load["run"]))
        return len(found) >= load["answers"]

    with log_to_vector():
        before = usage()
        load = client("load", "website.banner", "20")
        after = usage()
        kafka(True)
        seconds = wait("events in Kafka", 90, arrived)
    good = (
        load["errors"] == load["off"] == 0
        and after["goroutines"] < before["goroutines"] + 20
    )
    facts = {"load": load, "before": before, "after": after, "in_kafka": len(found)}
    show("shipped", good, **facts, seconds_after_kafka_is_back=seconds)


def direct() -> None:
    """The exporter ``kafka`` of the relay, which the add-on does not offer: why not."""
    merge("website", {"website.banner": flag({"variation": "on"})})
    address = "kafka.scratch.svc.cluster.local:9092"
    kind = {"kind": "kafka", "kafka": {"topic": TOPIC, "addresses": [address]}}
    kafka(True)
    install(exporters=[kind])
    wait("on", 60, lambda: is_on("website.banner"))
    first = client("load", "website.banner", "1")
    arrived = wait(
        "events",
        60,
        lambda: (
            sum(e["userKey"].startswith(first["run"]) for e in events())
            >= first["answers"]
        ),
    )
    kafka(False)
    before = usage()
    load = client("load", "website.banner", "20")
    after = usage()
    install()
    facts = {"events_while_up_seconds": arrived, "load_while_down": load}
    leaks = after["goroutines"] > before["goroutines"] + load["answers"] / 2
    show("direct", leaks, **facts, before=before, after=after, leak=leaks)


CHECKS = {
    check.__name__: check
    for check in (
        *(setup, change, outage, broken, steps),
        *(ramp, rollout, policy, shipped, direct),
    )
}


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in CHECKS:
        raise SystemExit(f"usage: prove.py {'|'.join(CHECKS)}")
    if "argocd" in kubectl("get", "namespaces", "-o", "name"):
        raise SystemExit("this cluster has Argo CD; use a throwaway cluster")
    CHECKS[sys.argv[1]]()


if __name__ == "__main__":
    main()
