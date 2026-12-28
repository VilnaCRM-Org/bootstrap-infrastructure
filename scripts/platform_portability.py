#!/usr/bin/env python3
"""Install the client bundle on a disposable cluster as the guide says (S23.1, S23.2).

``denial`` proves that the network plugin enforces NetworkPolicy: a request that works
must fail after a policy denies it. ``install`` follows docs/client-install.md with the
packaged chart and the example values, one component after the other, and waits until
each one runs. Then a request must reach a service through the edge, a pod of a service
must get the value of a flag from the relay, a second run of ``kafka-provision`` must
change nothing, and with the switch ``admission-policies=Deny`` a foreign image must be
refused.

The kubeconfig must be named: the commands create and delete objects, so there is no
default that could point at a real cluster.
"""

from __future__ import annotations

import argparse
import json
import re
import secrets
import shutil
import subprocess  # nosec B404
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

VERSIONS = "platform/versions.yaml"
NAMESPACE = "netpol-test"
KEY_NAME = "sealed-secrets-key"
KEY_LABEL = "sealedsecrets.bitnami.com/sealed-secrets-key=active"
# The order of docs/client-install.md. `cloudflared` is left out: without the token of a
# real tunnel it never gets ready.
ORDER = (
    "namespaces",
    "monitoring-crds",
    "sealed-secrets",
    "cert-manager",
    "edge",
    "replicator",
    "observability",
    "argo-rollouts",
    "flags",
    "kafka",
    "admission-policies",
    "policy-controller",
)
# It checks its own policies, so it must run before Helm can create them.
TWICE = ("policy-controller",)
ADVICE = (
    "the network plugin of this cluster does not enforce NetworkPolicy: every pod can "
    "reach every other pod. Install Calico or Cilium before the platform"
)
SERVICE = "website"
TUNNEL = "cloudflared"
HOST = "client.example"
# It reads the request before it answers; otherwise the edge sees a reset connection.
ANSWER = r"HTTP/1.1 200 OK\r\nContent-Length: 7\r\nConnection: close\r\n\r\nreached"
WEB = f"exec nc -lk -p 8080 -e sh -c \"read -r line; printf '{ANSWER}'\""
SERVER = "exec nc -lk -p 8080 -e echo reached"
# The flag of charts/vilna-platform/example-values.yaml. Its value is off.
FLAG = "website.example"
ASKER = "flag-probe"
FLAG_BODY = '{"context":{"targetingKey":"probe"}}'
BROKER = "kafka"
# What a service declares, and the chart that turns it into the Job `kafka-provision`.
PRODUCER = "user-service"
DECLARATION = f"tests/fixtures/platform/messaging/{PRODUCER}.yaml"
CONSUMER = "tests/charts/vilna-service-consumer"
LIBRARY = "charts/vilna-service"
PRIORITIES = "priority-classes.yaml"
CHANGES = re.compile(r"^changes: (\d+)$", re.MULTILINE)
ATTEMPTS = 15
TIMEOUT = 420

Runner = Callable[..., Any]
Sleep = Callable[[float], None]


class PortabilityError(Exception):
    """The platform does not install or run as the guide says."""


@dataclass(frozen=True)
class Cluster:
    """The tools and the kubeconfig of one disposable cluster."""

    kubeconfig: Path
    helm: str = "helm"
    kubectl: str = "kubectl"
    runner: Runner = subprocess.run
    sleep: Sleep = time.sleep

    def call(self, *argv: str, stdin: str | None = None) -> Any:
        """Run one tool against the named cluster."""
        full = [argv[0], "--kubeconfig", str(self.kubeconfig), *argv[1:]]
        try:
            return self.runner(
                full,
                input=stdin,
                capture_output=True,
                text=True,
                check=False,
                timeout=TIMEOUT,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise PortabilityError(
                f"cannot run {argv[0]} {argv[1]}: {error}"
            ) from error

    def must(self, *argv: str, stdin: str | None = None) -> str:
        """Run one tool and raise with its last words when it fails."""
        done = self.call(*argv, stdin=stdin)
        if done.returncode != 0:
            words = (done.stderr or done.stdout or "no output").strip()[-600:]
            raise PortabilityError(f"{Path(argv[0]).name} {argv[1]} failed: {words}")
        return str(done.stdout)

    def apply(self, *objects: Mapping[str, Any]) -> None:
        """Apply objects."""
        items = {"apiVersion": "v1", "kind": "List", "items": list(objects)}
        self.must(self.kubectl, "apply", "-f", "-", stdin=json.dumps(items))


def probe_image(root: Path) -> str:
    """Return the pinned image of the test pods."""
    versions = yaml.safe_load((root / VERSIONS).read_text(encoding="utf-8"))
    pin = versions["build_images"]["netpol-probe"]
    return f"docker.io/library/{pin['image']}:{pin['tag']}@{pin['digest']}"


def node_image(root: Path, cluster: str) -> str:
    """Return the pinned node image of kind or k3d."""
    versions = yaml.safe_load((root / VERSIONS).read_text(encoding="utf-8"))
    pin = versions["tools"][cluster]["node_image"]
    return f"docker.io/{pin['name']}:{pin['tag']}@{pin['digest']}"


def _pod(
    name: str, image: str, command: str, namespace: str = NAMESPACE, label: str = "app"
) -> dict[str, Any]:
    size = {"cpu": "10m", "memory": "16Mi"}
    context = {
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": True,
        "capabilities": {"drop": ["ALL"]},
        "runAsNonRoot": True,
        "runAsUser": 65534,
        "seccompProfile": {"type": "RuntimeDefault"},
    }
    container = {
        "name": "main",
        "image": image,
        "command": ["sh", "-c", command],
        "securityContext": context,
        "resources": {"requests": size, "limits": {"memory": "32Mi"}},
    }
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": name, "namespace": namespace, "labels": {label: name}},
        "spec": {"containers": [container], "automountServiceAccountToken": False},
    }


def _policy(ingress: list[Any]) -> dict[str, Any]:
    return {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {"name": "server", "namespace": NAMESPACE},
        "spec": {
            "podSelector": {"matchLabels": {"app": "server"}},
            "policyTypes": ["Ingress"],
            "ingress": ingress,
        },
    }


def _reaches(cluster: Cluster, address: str) -> bool:
    done = cluster.call(
        *(cluster.kubectl, "-n", NAMESPACE, "exec", "client", "--"),
        *("nc", "-w", "3", address, "8080"),
    )
    return done.returncode == 0 and "reached" in done.stdout


def _becomes(cluster: Cluster, address: str, *, reachable: bool) -> bool:
    for _ in range(ATTEMPTS):
        if _reaches(cluster, address) is reachable:
            return True
        cluster.sleep(2)
    return False


def denial(cluster: Cluster, image: str) -> None:
    """Raise unless a denied request fails and an allowed one works, in this order.

    The last step matters: a server that died would also look like a working policy.
    """
    namespace = {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {"name": NAMESPACE},
    }
    server = _pod("server", image, SERVER)
    cluster.apply(namespace, server, _pod("client", image, "exec sleep 3600"))
    ready = ("wait", "--for=condition=Ready", "--timeout=180s", "pod", "--all")
    cluster.must(cluster.kubectl, "-n", NAMESPACE, *ready)
    where = ("get", "pod", "server", "-o", "jsonpath={.status.podIP}")
    address = cluster.must(cluster.kubectl, "-n", NAMESPACE, *where).strip()
    if not _becomes(cluster, address, reachable=True):
        raise PortabilityError("two pods cannot talk to each other at all")
    cluster.apply(_policy([]))
    if not _becomes(cluster, address, reachable=False):
        raise PortabilityError(ADVICE)
    client = {"podSelector": {"matchLabels": {"app": "client"}}}
    cluster.apply(_policy([{"from": [client]}]))
    if not _becomes(cluster, address, reachable=True):
        raise PortabilityError("the network plugin also blocks what a policy allows")
    cluster.must(cluster.kubectl, "delete", "namespace", NAMESPACE, "--wait=false")
    print("ok: a denied connection fails and an allowed one works")


def _self_signed(cluster: Cluster, name: str, *flags: str) -> None:
    """Make a throwaway key with its own certificate."""
    done = cluster.runner(
        ["openssl", "req", "-x509", "-newkey", "rsa:4096", "-nodes", "-days", "1"]
        + ["-subj", f"/CN={name}", *flags],
        capture_output=True,
        text=True,
        check=False,
        timeout=TIMEOUT,
    )
    if done.returncode != 0:
        raise PortabilityError(f"openssl could not make the key of {name}")


def sealing_key(cluster: Cluster, work: Path) -> None:
    """Make a throwaway sealing key and bring it in as the runbook says."""
    key, cert = str(work / "sealing.key"), str(work / "sealing.crt")
    _self_signed(cluster, "sealed-secret", "-keyout", key, "-out", cert)
    system = (cluster.kubectl, "-n", "kube-system")
    files = (f"--cert={cert}", f"--key={key}")
    cluster.must(*system, "create", "secret", "tls", KEY_NAME, *files)
    cluster.must(*system, "label", "secret", KEY_NAME, KEY_LABEL)


def kafka_secrets(cluster: Cluster, chart: Path, work: Path) -> None:
    """Bring in what Kafka needs before its first start, as the guide says."""
    cluster.must(cluster.kubectl, "apply", "-f", str(chart.parent / PRIORITIES))
    key, cert = work / "tls.key", work / "tls.crt"
    names = f"{BROKER}.{BROKER}.svc,DNS:{BROKER}.{BROKER}.svc.cluster.local"
    names += f",DNS:*.{BROKER}-headless.{BROKER}.svc.cluster.local"
    extra = ("-addext", f"subjectAltName=DNS:{names}")
    _self_signed(cluster, BROKER, *extra, "-keyout", str(key), "-out", str(cert))
    pair = {"tls.key": key, "tls.crt": cert, "ca.crt": cert}
    users = {PRODUCER: secrets.token_hex(20)}
    cluster.apply(
        _secret("kafka-tls", {name: file.read_text() for name, file in pair.items()}),
        _secret("kafka-admin", {"password": secrets.token_hex(20)}),
        # In a real cluster the SealedSecret of the service becomes this one.
        _secret(f"kafka-user-{PRODUCER}", users),
    )


def _secret(name: str, data: Mapping[str, str]) -> dict[str, Any]:
    meta = {"name": name, "namespace": BROKER}
    return {"apiVersion": "v1", "kind": "Secret", "metadata": meta, "stringData": data}


def _define(cluster: Cluster, file: Path) -> None:
    if not file.is_file():
        return
    apply = ("apply", "--server-side", "-f", str(file))
    cluster.must(cluster.kubectl, *apply)
    ready = ("wait", "--for=condition=Established", "--timeout=60s", "-f", str(file))
    cluster.must(cluster.kubectl, *ready)


def _install(cluster: Cluster, chart: Path, name: str, flags: Sequence[str]) -> None:
    _define(cluster, chart.parent / "definitions" / f"{name}.yaml")
    argv = (
        *(cluster.helm, "upgrade", "--install", name, str(chart), "-n", name),
        *("--create-namespace", *flags, "--set", f"{name}.enabled=true"),
        *("--wait", "--timeout", "5m"),
    )
    if name in TWICE and cluster.call(*argv).returncode != 0:
        ready = ("rollout", "status", "deployment", name, "--timeout=180s")
        cluster.must(cluster.kubectl, "-n", name, *ready)
    cluster.must(*argv)
    print(f"ok: {name} is installed and ready")


def refuses_two(cluster: Cluster, chart: Path, flags: Sequence[str]) -> None:
    """Raise unless the chart refuses a release with two components."""
    done = cluster.call(
        *(cluster.helm, "upgrade", "--install", "edge", str(chart), "-n", "edge"),
        *("--dry-run=server", *flags),
        *("--set", "edge.enabled=true,replicator.enabled=true"),
    )
    if done.returncode == 0 or "exactly one component" not in done.stderr:
        raise PortabilityError(
            "the chart does not refuse two components in one release"
        )
    print("ok: two components in one release are refused")


def _route_objects(image: str) -> list[dict[str, Any]]:
    """Return a service with a route, and the client that may talk to the edge."""
    route = {
        "apiVersion": "gateway.networking.k8s.io/v1",
        "kind": "HTTPRoute",
        "metadata": {"name": "probe", "namespace": SERVICE},
        "spec": {
            "parentRefs": [{"name": "edge", "namespace": "edge"}],
            "hostnames": [HOST],
            "rules": [{"backendRefs": [{"name": "probe", "port": 8080}]}],
        },
    }
    service = {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {"name": "probe", "namespace": SERVICE},
        "spec": {"selector": {"app": "probe"}, "ports": [{"port": 8080}]},
    }
    # In the mode `tunnel` the edge accepts only the connector.
    tunnel = {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": TUNNEL}}
    label = "app.kubernetes.io/name"
    client = _pod(TUNNEL, image, "exec sleep 3600", TUNNEL, label)
    return [tunnel, client, _pod("probe", image, WEB, SERVICE), service, route]


def route(cluster: Cluster, image: str) -> None:
    """Raise unless a request reaches a service through the edge."""
    objects = _route_objects(image)
    cluster.apply(*objects)
    for name, namespace in ((TUNNEL, TUNNEL), ("probe", SERVICE)):
        ready = ("wait", "--for=condition=Ready", "--timeout=180s", f"pod/{name}")
        cluster.must(cluster.kubectl, "-n", namespace, *ready)
    # The pause keeps the connection open: the edge drops a client that closes its side.
    request = rf"GET / HTTP/1.1\r\nHost: {HOST}\r\nConnection: close\r\n\r\n"
    ask = f"(printf '{request}'; sleep 2) | nc -w 5 traefik.edge 80"
    pod = (cluster.kubectl, "-n", TUNNEL, "exec", TUNNEL, "--", "sh", "-c", ask)
    for _ in range(ATTEMPTS):
        if "reached" in cluster.call(*pod).stdout:
            break
        cluster.sleep(2)
    else:
        raise PortabilityError("no request reaches a service through the edge")
    for item in reversed(objects):
        meta = item["metadata"]
        space = ("-n", meta.get("namespace", "default"))
        what = (item["kind"].lower(), meta["name"], "--wait=true", "--timeout=120s")
        cluster.must(cluster.kubectl, *space, "delete", *what)
    print("ok: a request reaches a service through the edge")


def evaluates(cluster: Cluster, image: str) -> None:
    """Raise unless a pod of a service gets the value of a flag from the relay."""
    pod = _pod(ASKER, image, "exec sleep 3600", SERVICE)
    # The relay asks for no key: its network policy admits only pods with this label.
    pod["metadata"]["labels"]["vilna.io/egress-flags"] = "true"
    cluster.apply(pod)
    space = (cluster.kubectl, "-n", SERVICE)
    ready = ("wait", "--for=condition=Ready", "--timeout=180s", f"pod/{ASKER}")
    cluster.must(*space, *ready)
    lines = (
        f"POST /ofrep/v1/evaluate/flags/{FLAG} HTTP/1.1",
        "Host: flags",
        "Content-Type: application/json",
        f"Content-Length: {len(FLAG_BODY)}",
        "Connection: close",
        "",
        FLAG_BODY,
    )
    request = r"\r\n".join(lines)
    ask = f"(printf '{request}'; sleep 2) | nc -w 5 flags.flags 1031"
    for _ in range(ATTEMPTS):
        answer = cluster.call(*space, "exec", ASKER, "--", "sh", "-c", ask).stdout
        if f'"key":"{FLAG}","value":false' in answer:
            break
        cluster.sleep(2)
    else:
        raise PortabilityError("a pod of a service gets no flag from the relay")
    cluster.must(*space, "delete", "pod", ASKER, "--wait=true", "--timeout=120s")
    print("ok: a pod of a service gets the value of a flag from the relay")


def _provision_objects(cluster: Cluster, root: Path) -> list[dict[str, Any]]:
    """Render what a service brings to Kafka, without its sealed passwords."""
    with tempfile.TemporaryDirectory() as work:
        chart = Path(work) / "consumer"
        shutil.copytree(root / CONSUMER, chart)
        library = chart / "charts/vilna-service"
        shutil.copytree(root / LIBRARY, library, dirs_exist_ok=True)
        text = cluster.must(
            *(cluster.helm, "template", PRODUCER, str(chart), "-n", BROKER),
            *("-f", str(root / DECLARATION)),
        )
    docs = [doc for doc in yaml.safe_load_all(text) if doc]
    return [doc for doc in docs if doc["kind"] != "SealedSecret"]


def provisions(cluster: Cluster, root: Path) -> None:
    """Raise unless ``kafka-provision`` works and its second run changes nothing."""
    objects = _provision_objects(cluster, root)
    # Its name ends in a hash of the declaration, so both runs have the same one.
    (name,) = [doc["metadata"]["name"] for doc in objects if doc["kind"] == "Job"]
    job = f"job/{name}"
    space = (cluster.kubectl, "-n", BROKER)
    counts = []
    for _ in range(2):
        cluster.must(*space, "delete", job, "--ignore-not-found", "--wait=true")
        cluster.apply(*objects)
        done = cluster.call(
            *(*space, "wait", "--for=condition=Complete", "--timeout=300s", job)
        )
        log = cluster.must(*space, "logs", job, "--tail=50")
        found = CHANGES.search(log)
        if done.returncode != 0 or found is None:
            raise PortabilityError(f"kafka-provision failed: {log.strip()[-600:]}")
        counts.append(int(found[1]))
    if counts[0] == 0 or counts[1] != 0:
        raise PortabilityError(
            f"kafka-provision made {counts[0]} changes and then {counts[1]}; the "
            "first run must change something and the second nothing"
        )
    print(f"ok: kafka-provision made {counts[0]} changes, its second run none")


def refuses_foreign(cluster: Cluster, image: str) -> None:
    """Raise unless only the own image may run beside a service.

    The same pod with the image of the service must pass, so only the image can be
    the reason of a refusal. A dry run asks the policies and starts nothing.
    """
    create = (cluster.kubectl, "create", "--dry-run=server", "-f", "-")
    pod = json.dumps(_pod("foreign", image, "true", SERVICE))
    done = cluster.call(*create, stdin=pod)
    for _ in range(ATTEMPTS):
        if done.returncode != 0 and "vilna-tenancy-images" in done.stderr:
            break
        cluster.sleep(2)
        done = cluster.call(*create, stdin=pod)
    else:
        words = done.stderr.strip()[-300:] or "it is accepted"
        raise PortabilityError(f"a foreign image is not refused as such: {words}")
    own = f"ghcr.io/vilnacrm-org/{SERVICE}@sha256:{'0' * 64}"
    cluster.must(*create, stdin=json.dumps(_pod("own", own, "true", SERVICE)))
    print("ok: a foreign image is refused beside a service, its own is not")


def _merge(old: Any, new: Any) -> Any:
    if not isinstance(old, Mapping) or not isinstance(new, Mapping):
        return new
    return {**old, **{key: _merge(old.get(key), new[key]) for key in new}}


def switch_values(file: Path, wanted: Sequence[str]) -> dict[str, Any]:
    """Return the values of the choices, such as ``exposure=hostPort``."""
    switches = yaml.safe_load(file.read_text(encoding="utf-8"))["switches"]
    result: dict[str, Any] = {}
    for item in wanted:
        name, _, choice = item.partition("=")
        setting = switches[name]["choices"][choice]
        more = {setting["component"]: setting["values"], **setting.get("with", {})}
        result = _merge(result, more)
    return result


def install(
    cluster: Cluster,
    chart: Path,
    values: Sequence[Path],
    components: Sequence[str],
    check: Callable[[str], None] = lambda _: None,
) -> None:
    """Install the components in the order of the guide; ``check`` runs after each."""
    flags = [flag for file in values for flag in ("-f", str(file))]
    refuses_two(cluster, chart, flags)
    service = str(chart.parent / "service-namespace.yaml")
    cluster.must(cluster.kubectl, "apply", "-f", service)
    for name in ORDER:
        if name not in components:
            print(f"SKIPPED: {name}")
            continue
        if name == "sealed-secrets":
            with tempfile.TemporaryDirectory() as work:
                sealing_key(cluster, Path(work))
        if name == BROKER:
            with tempfile.TemporaryDirectory() as work:
                kafka_secrets(cluster, chart, Path(work))
        _install(cluster, chart, name, flags)
        check(name)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--kubeconfig", type=Path)
    parser.add_argument("--kubectl", default="kubectl")
    parser.add_argument("--helm", default="helm")
    parser.add_argument("--root", type=Path, default=Path("."))
    commands = parser.add_subparsers(dest="command", required=True)
    node = commands.add_parser("node-image", help="print the pinned node image")
    node.add_argument("--cluster", choices=("kind", "k3d"), required=True)
    network = commands.add_parser("denial")
    network.add_argument("--image", default="", help="default: the pinned probe image")
    network.add_argument(
        "--expect-unenforced",
        action="store_true",
        help="succeed only when the test finds a plugin that enforces nothing",
    )
    setup = commands.add_parser("install")
    setup.add_argument("--chart", type=Path, required=True)
    setup.add_argument("--values", type=Path, action="append", required=True)
    setup.add_argument("--only", default=",".join(ORDER))
    setup.add_argument("--switch", action="append", default=[], metavar="NAME=CHOICE")
    return parser


def _denial(cluster: Cluster, args: argparse.Namespace) -> None:
    image = args.image or probe_image(args.root)
    if not args.expect_unenforced:
        denial(cluster, image)
        return
    try:
        denial(cluster, image)
    except PortabilityError as error:
        if str(error) != ADVICE:
            raise
        print(f"ok: the test failed as it must: {error}")
        return
    raise PortabilityError("the test did not notice that no policy is enforced")


def _setup(cluster: Cluster, args: argparse.Namespace) -> None:
    image = probe_image(args.root)

    def check(name: str) -> None:
        if name == "edge":
            route(cluster, image)
        if name == "flags":
            evaluates(cluster, image)
        if name == BROKER:
            provisions(cluster, args.root)
        if name == "admission-policies" and f"{name}=Deny" in args.switch:
            refuses_foreign(cluster, image)

    with tempfile.TemporaryDirectory() as work:
        chosen = Path(work) / "switches.yaml"
        extra = switch_values(args.chart.parent / "switches.yaml", args.switch)
        chosen.write_text(yaml.safe_dump(extra), encoding="utf-8")
        values = [*args.values, chosen]
        install(cluster, args.chart, values, args.only.split(","), check)


def main(argv: Sequence[str] | None = None, runner: Runner = subprocess.run) -> int:
    """Run one command; every problem ends with a message and exit code 1."""
    args = _parser().parse_args(argv)
    if args.command == "node-image":
        print(node_image(args.root, args.cluster))
        return 0
    if args.kubeconfig is None:
        print("error: name the --kubeconfig of a disposable cluster", file=sys.stderr)
        return 1
    cluster = Cluster(args.kubeconfig, args.helm, args.kubectl, runner)
    try:
        if args.command == "denial":
            _denial(cluster, args)
        else:
            _setup(cluster, args)
    except PortabilityError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
