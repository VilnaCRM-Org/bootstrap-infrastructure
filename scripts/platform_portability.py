#!/usr/bin/env python3
"""Install the client bundle on a disposable cluster as the guide says (S23.1, S23.2).

``denial`` proves that the network plugin enforces NetworkPolicy: a request that works
must fail after a policy denies it. ``install`` follows docs/client-install.md with the
packaged chart and the example values, one component after the other, and waits until
each one runs.

The kubeconfig must be named: the commands create and delete objects, so there is no
default that could point at a real cluster.
"""

from __future__ import annotations

import argparse
import json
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
    "admission-policies",
    "policy-controller",
)
# It checks its own policies, so it must run before Helm can create them.
TWICE = ("policy-controller",)
ADVICE = (
    "the network plugin of this cluster does not enforce NetworkPolicy: every pod can "
    "reach every other pod. Install Calico or Cilium before the platform"
)
SERVER = "exec nc -lk -p 8080 -e echo reached"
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


def _pod(name: str, image: str, command: str) -> dict[str, Any]:
    context = {
        "allowPrivilegeEscalation": False,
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
    }
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": name, "namespace": NAMESPACE, "labels": {"app": name}},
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


def sealing_key(cluster: Cluster, work: Path) -> None:
    """Make a throwaway sealing key and bring it in as the runbook says."""
    key, cert = str(work / "sealing.key"), str(work / "sealing.crt")
    done = cluster.runner(
        ["openssl", "req", "-x509", "-newkey", "rsa:4096", "-nodes", "-days", "1"]
        + ["-subj", "/CN=sealed-secret", "-keyout", key, "-out", cert],
        capture_output=True,
        text=True,
        check=False,
        timeout=TIMEOUT,
    )
    if done.returncode != 0:
        raise PortabilityError("openssl could not make the sealing key")
    system = (cluster.kubectl, "-n", "kube-system")
    files = (f"--cert={cert}", f"--key={key}")
    cluster.must(*system, "create", "secret", "tls", KEY_NAME, *files)
    cluster.must(*system, "label", "secret", KEY_NAME, KEY_LABEL)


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


def install(
    cluster: Cluster, chart: Path, values: Sequence[Path], components: Sequence[str]
) -> None:
    """Install the components in the order of the guide."""
    flags = [flag for file in values for flag in ("-f", str(file))]
    refuses_two(cluster, chart, flags)
    # The namespace of the service of the example values.
    website = {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": "website"}}
    cluster.apply(website)
    for name in ORDER:
        if name not in components:
            print(f"SKIPPED: {name}")
            continue
        if name == "sealed-secrets":
            with tempfile.TemporaryDirectory() as work:
                sealing_key(cluster, Path(work))
        _install(cluster, chart, name, flags)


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
            install(cluster, args.chart, args.values, args.only.split(","))
    except PortabilityError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
