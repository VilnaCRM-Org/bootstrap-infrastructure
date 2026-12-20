"""Cluster lifecycle and installs for the k3d edge harness (H1).

All commands go through the injected ``Runner``. Downloaded manifests and
charts are verified against the sha256 pins before use (HTTPS only, also on
redirects); the k3d binary is checked by version and checksum and the kubectl
and helm clients by version. Only a cluster this run created is deleted.
"""

from __future__ import annotations

import hashlib
import json
import os
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from _k8s_edge_spike_pins import manifest_path, pin_text, render_file, render_values
from _k8s_edge_spike_runner import (
    CLUSTER_NAME,
    K3D_API_PORT,
    K3D_CREATE_FLAGS,
    CommandFailed,
    Completed,
    KubeTarget,
    Runner,
    helm_argv,
    kubectl_argv,
)

EDGE_SELECTOR = "app.kubernetes.io/name=traefik,app.kubernetes.io/instance=traefik-edge"
EDGE_NAMESPACE = "edge"
BASE_MANIFESTS = (
    "90-tls-fixtures.yaml",
    "20-backends.yaml",
    "10-gateway.yaml",
    "25-probe-pods.yaml",
    "30-routes.yaml",
    "60-rollout.yaml",
)
TLS_FIXTURES = "90-tls-fixtures.yaml"
WAIT_TIMEOUT = "--timeout=180s"
FINDING_CLIENT_VERSION = "client tool version differs from pin"
SVCLB_NAMESPACE = "kube-system"
SVCLB_LABEL = f"svccontroller.k3s.cattle.io/svcnamespace={EDGE_NAMESPACE}"


class ClusterExists(RuntimeError):
    """A cluster named edge-spike exists and --replace was not given."""


class IntegrityError(RuntimeError):
    """A download or binary does not match its pinned sha256."""


class WaitTimeout(RuntimeError):
    """A polled condition did not become true in time."""


@dataclass
class Harness:
    """Runner plus pins, paths and clocks shared by every phase."""

    runner: Runner
    target: KubeTarget
    pins: Mapping[str, Any]
    root: Path
    workdir: Path
    fetch: Callable[[str], bytes]
    sleep: Callable[[float], None]
    clock: Callable[[], float]

    def _checked(self, completed: Completed, check: bool) -> Completed:
        if check and not completed.ok:
            raise CommandFailed(completed)
        return completed

    def kubectl(
        self,
        *args: str,
        input_text: str | None = None,
        timeout: float = 300.0,
        check: bool = True,
    ) -> Completed:
        """Run kubectl against the pinned kubeconfig and context."""
        argv = kubectl_argv(self.target, *args)
        completed = self.runner.run(argv, input_text=input_text, timeout=timeout)
        return self._checked(completed, check)

    def helm(self, *args: str, timeout: float = 600.0, check: bool = True) -> Completed:
        """Run helm against the pinned kubeconfig and context."""
        completed = self.runner.run(helm_argv(self.target, *args), timeout=timeout)
        return self._checked(completed, check)

    def k3d(self, *args: str, check: bool = True, timeout: float = 600.0) -> Completed:
        """Run k3d (restricted to the edge-spike cluster by the runner)."""
        completed = self.runner.run(["k3d", *args], timeout=timeout)
        return self._checked(completed, check)

    def get_json(self, *args: str) -> Any:
        """kubectl get ... -o json, parsed."""
        return json.loads(self.kubectl("get", *args, "-o", "json").stdout)

    def poll(
        self,
        predicate: Callable[[], bool],
        description: str,
        timeout: float = 300.0,
        interval: float = 2.0,
    ) -> None:
        """Wait until ``predicate`` is true or raise ``WaitTimeout``."""
        deadline = self.clock() + timeout
        while not predicate():
            if self.clock() >= deadline:
                raise WaitTimeout(f"timed out waiting for {description}")
            self.sleep(interval)


def sha256_hex(data: bytes) -> str:
    """Hex SHA-256 of bytes."""
    return hashlib.sha256(data).hexdigest()


def verify_digest(data: bytes, pins: Mapping[str, Any], key: str) -> str:
    """Compare bytes with a sha256 pin; fail closed on mismatch or null pin."""
    expected = pin_text(pins, key)
    actual = sha256_hex(data)
    if actual != expected:
        raise IntegrityError(f"{key}: expected sha256 {expected}, got {actual}")
    return actual


class HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to HTTPS URLs."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        """Refuse a redirect that leaves HTTPS."""
        if not newurl.startswith("https://"):
            raise IntegrityError(f"refusing redirect to non-HTTPS URL: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def https_opener() -> Callable[..., Any]:
    """urllib opener whose redirects must stay on HTTPS."""
    return urllib.request.build_opener(HttpsOnlyRedirect()).open


def fetch_https(url: str, opener: Callable[..., Any] | None = None) -> bytes:
    """Download text manifests over HTTPS only (redirects included)."""
    if not url.startswith("https://"):
        raise IntegrityError(f"refusing non-HTTPS download: {url}")
    with (opener or https_opener())(url, timeout=60) as response:  # nosec B310
        return response.read()


def check_k3d(h: Harness, which: Callable[[str], str | None]) -> dict[str, str]:
    """Verify the k3d binary by version and checksum (N1)."""
    expected = pin_text(h.pins, "tools.k3d.version")
    output = h.k3d("version").stdout
    if f"k3d version {expected}" not in output:
        raise IntegrityError(
            f"tools.k3d.version: expected {expected}, got {output.strip()!r}"
        )
    path = which("k3d")
    if path is None:
        raise IntegrityError("k3d not found on PATH")
    digest = verify_digest(Path(path).read_bytes(), h.pins, "tools.k3d.sha256")
    return {"k3d": expected, "k3d_sha256": digest}


def client_versions(h: Harness) -> dict[str, str]:
    """Record kubectl and helm client versions (no cluster needed)."""
    kubectl = json.loads(h.kubectl("version", "--client", "-o", "json").stdout)
    helm = h.helm("version", "--short").stdout.strip()
    return {"kubectl": str(kubectl["clientVersion"]["gitVersion"]), "helm": helm}


def client_mismatches(h: Harness, versions: Mapping[str, str]) -> list[str]:
    """Findings for kubectl/helm clients whose version differs from the pin."""
    mismatches = []
    for tool in ("kubectl", "helm"):
        expected = pin_text(h.pins, f"tools.{tool}.version")
        actual = versions[tool].split("+", 1)[0]
        if actual != expected:
            mismatches.append(
                f"{FINDING_CLIENT_VERSION}: {tool} {versions[tool]} (pin {expected})"
            )
    return mismatches


def cluster_exists(h: Harness) -> bool:
    """True when a k3d cluster named edge-spike exists."""
    listed = json.loads(h.k3d("cluster", "list", "-o", "json").stdout or "[]")
    return any(item.get("name") == CLUSTER_NAME for item in listed)


def write_private(path: Path, text: str) -> None:
    """Write a private file (mode 0600)."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)


def write_kubeconfig(h: Harness) -> None:
    """Write the cluster kubeconfig to the private temp file (mode 0600)."""
    write_private(h.target.kubeconfig, h.k3d("kubeconfig", "get", CLUSTER_NAME).stdout)


def k3s_image(pins: Mapping[str, Any]) -> str:
    """The k3s image pinned by tag and index digest."""
    digest = pin_text(pins, "cluster.k3s_image_index_digest")
    if not digest.startswith("sha256:"):
        raise IntegrityError("cluster.k3s_image_index_digest must start with sha256:")
    return f"{pin_text(pins, 'cluster.k3s_image')}@{digest}"


def prepare_cluster(h: Harness, *, replace: bool) -> None:
    """Fail on an existing edge-spike unless ``replace``, then delete it."""
    if cluster_exists(h):
        if not replace:
            raise ClusterExists(
                f"k3d cluster {CLUSTER_NAME} already exists; rerun with --replace"
            )
        h.k3d("cluster", "delete", CLUSTER_NAME)


def create_cluster(h: Harness) -> None:
    """Create edge-spike with the API bound to localhost on a free port."""
    h.k3d(
        "cluster",
        "create",
        CLUSTER_NAME,
        "--image",
        k3s_image(h.pins),
        "--api-port",
        K3D_API_PORT,
        "--servers",
        "1",
        "--agents",
        "0",
        "--no-lb",
        "--k3s-arg",
        "--disable=traefik@server:0",
        *K3D_CREATE_FLAGS,
        "--wait",
        "--timeout",
        "300s",
    )
    write_kubeconfig(h)


def delete_cluster(h: Harness) -> bool:
    """Delete edge-spike; returns False instead of raising."""
    return h.k3d("cluster", "delete", CLUSTER_NAME, check=False).ok


def cluster_absent(h: Harness) -> bool:
    """True only when k3d positively lists no edge-spike cluster."""
    try:
        return not cluster_exists(h)
    except (CommandFailed, ValueError):
        return False


def apply_text(h: Harness, text: str, *, check: bool = True) -> Completed:
    """Server-side apply YAML from stdin (no temp files with key material)."""
    return h.kubectl(
        "apply",
        "--server-side",
        "--force-conflicts",
        "-f",
        "-",
        input_text=text,
        check=check,
    )


def apply_manifest(
    h: Harness,
    name: str,
    runtime: Mapping[str, str] | None = None,
    *,
    check: bool = True,
) -> Completed:
    """Render and apply one manifest (or a switches/ file)."""
    rendered = render_file(manifest_path(h.root, h.pins, name), h.pins, runtime)
    return apply_text(h, rendered.text, check=check)


def delete_manifest(h: Harness, name: str) -> Completed:
    """Delete the objects of one manifest; missing objects are ignored."""
    rendered = render_file(manifest_path(h.root, h.pins, name), h.pins, None)
    return h.kubectl(
        "delete",
        "--ignore-not-found",
        "--wait=true",
        "-f",
        "-",
        input_text=rendered.text,
    )


def install_gateway_api(h: Harness) -> None:
    """Install the pinned Gateway API CRDs (standard unless pinned otherwise)."""
    channel = pin_text(h.pins, "gateway_api.channel")
    if channel not in {"standard", "experimental"}:
        raise IntegrityError(f"gateway_api.channel: unknown channel {channel}")
    prefix = "gateway_api." if channel == "standard" else "gateway_api.experimental_"
    data = h.fetch(pin_text(h.pins, prefix + "url"))
    verify_digest(data, h.pins, prefix + "sha256")
    apply_text(h, data.decode("utf-8"))
    h.kubectl("wait", "--for=condition=Established", "crd", "--all", WAIT_TIMEOUT)


def pull_chart(h: Harness, key: str) -> Path:
    """helm pull a chart from its classic Helm repository, sha256 verified.

    No ``helm repo add`` is used: ``--repo`` fetches straight from the
    repository index, so the user's Helm config is never written.
    """
    destination = h.workdir / "charts" / key.rsplit(".", 1)[-1]
    destination.mkdir(parents=True, exist_ok=True)
    h.helm(
        "pull",
        pin_text(h.pins, f"{key}.name"),
        "--repo",
        pin_text(h.pins, f"{key}.repo"),
        "--version",
        pin_text(h.pins, f"{key}.version"),
        "--destination",
        str(destination),
    )
    archives = sorted(destination.glob("*.tgz"))
    if len(archives) != 1:
        raise IntegrityError(
            f"{key}: expected one chart archive, found {len(archives)}"
        )
    verify_digest(archives[0].read_bytes(), h.pins, f"{key}.sha256")
    return archives[0]


def helm_edge(
    h: Harness, overlay: str | None, runtime: Mapping[str, str] | None = None
) -> bool:
    """One Helm upgrade: base values plus at most one overlay, ``--reset-values``.

    Used for the initial install and for every exposure switch (H9, H10), so
    every state is base plus exactly one overlay and is reproducible. The
    chart archive is pulled and sha256-verified fresh each time, so this
    needs no state carried over from a previous call. Returns False instead
    of raising when Helm refuses the values.
    """
    chart = pull_chart(h, "traefik.chart")
    values_dir = h.workdir / "values"
    values_dir.mkdir(parents=True, exist_ok=True)
    base_values = values_dir / "traefik-base.yaml"
    base_values.write_text(
        render_values(h.root, h.pins, "traefik-base.yaml", runtime), encoding="utf-8"
    )
    args = [
        "upgrade",
        "--install",
        pin_text(h.pins, "traefik.release"),
        str(chart),
        "--namespace",
        pin_text(h.pins, "traefik.namespace"),
        "--values",
        str(base_values),
    ]
    if overlay is not None:
        overlay_values = values_dir / "overlay.yaml"
        overlay_values.write_text(
            render_values(h.root, h.pins, f"overlays/{overlay}.yaml", runtime),
            encoding="utf-8",
        )
        args += ["--values", str(overlay_values)]
    args += ["--reset-values", "--wait", "--timeout", "5m"]
    return h.helm(*args, check=False).ok


def install_traefik(h: Harness) -> None:
    """Install the pinned Traefik chart with the rendered base values."""
    if not helm_edge(h, None):
        raise IntegrityError("traefik: base install refused by Helm")
    gateway_class = pin_text(h.pins, "traefik.gateway_class")
    h.kubectl(
        "wait",
        "--for=condition=Accepted",
        f"gatewayclass/{gateway_class}",
        WAIT_TIMEOUT,
    )


def install_rollouts(h: Harness) -> None:
    """Install Argo Rollouts, its HTTPRoute RBAC and the checksum-pinned plugin."""
    data = h.fetch(pin_text(h.pins, "argo_rollouts.url"))
    verify_digest(data, h.pins, "argo_rollouts.sha256")
    apply_manifest(h, "00-namespaces.yaml")
    h.kubectl(
        "apply",
        "--server-side",
        "--force-conflicts",
        "-n",
        "argo-rollouts",
        "-f",
        "-",
        input_text=data.decode("utf-8"),
    )
    apply_manifest(h, "70-rollouts-rbac.yaml")
    h.kubectl("-n", "argo-rollouts", "rollout", "restart", "deployment/argo-rollouts")
    h.kubectl(
        "-n",
        "argo-rollouts",
        "rollout",
        "status",
        "deployment/argo-rollouts",
        "--timeout=300s",
    )


def rollout_status(h: Harness, namespace: str, name: str) -> dict[str, Any]:
    """The status block of an Argo Rollout."""
    return h.get_json("-n", namespace, f"rollout/{name}").get("status", {})


def wait_rollout_phase(
    h: Harness, namespace: str, name: str, phase: str, step: int | None = None
) -> None:
    """Wait for a Rollout phase (and step index when given)."""

    def ready() -> bool:
        status = rollout_status(h, namespace, name)
        at_step = step is None or status.get("currentStepIndex") == step
        return status.get("phase") == phase and at_step

    h.poll(ready, f"rollout {namespace}/{name} {phase} at step {step}")


def deploy_base(h: Harness, tls_runtime: Mapping[str, str]) -> None:
    """Apply the base manifests and wait until the edge serves."""
    for name in BASE_MANIFESTS:
        runtime = tls_runtime if name == TLS_FIXTURES else None
        apply_manifest(h, name, runtime)
    h.kubectl(
        "-n",
        EDGE_NAMESPACE,
        "wait",
        "--for=condition=Accepted",
        "gateway/edge",
        "--timeout=300s",
    )
    h.kubectl(
        "-n",
        EDGE_NAMESPACE,
        "rollout",
        "status",
        f"deployment/{pin_text(h.pins, 'traefik.release')}",
        "--timeout=300s",
    )
    for namespace in ("cloudflared", "other"):
        h.kubectl(
            "-n",
            namespace,
            "wait",
            "--for=condition=Ready",
            "pod/probe",
            WAIT_TIMEOUT,
        )
    h.kubectl("-n", "other", "rollout", "status", "deployment/control", WAIT_TIMEOUT)
    h.kubectl("-n", "apps", "rollout", "status", "deployment/tls-backend", WAIT_TIMEOUT)
    wait_rollout_phase(h, "apps", "apps", "Healthy")
    wait_rollout_phase(h, "website", "website", "Healthy")


def _pinned_release(
    h: Harness, items: list[dict[str, Any]], kind: str
) -> dict[str, Any]:
    """The selector match whose name is the pinned Traefik release.

    The selector alone can match objects left over from another release
    sharing the same chart labels; only the one named by ``traefik.release``
    is the edge Gateway's own.
    """
    release = pin_text(h.pins, "traefik.release")
    for item in items:
        if item.get("metadata", {}).get("name") == release:
            return item
    raise WaitTimeout(f"no {kind} generated for gateway edge")


def edge_service(h: Harness) -> dict[str, Any]:
    """The Service of the Traefik release serving the edge Gateway."""
    items = h.get_json("-n", EDGE_NAMESPACE, "svc", "-l", EDGE_SELECTOR)["items"]
    return _pinned_release(h, items, "Service")


def edge_deployment(h: Harness) -> dict[str, Any]:
    """The Traefik Deployment serving the edge Gateway."""
    items = h.get_json("-n", EDGE_NAMESPACE, "deployment", "-l", EDGE_SELECTOR)["items"]
    return _pinned_release(h, items, "Deployment")


def pod_ip(h: Harness, namespace: str, name: str) -> str:
    """``status.podIP`` of one pod; raises a clear error when it is missing."""
    pod = h.get_json("-n", namespace, f"pod/{name}")
    address = pod.get("status", {}).get("podIP")
    if not address:
        raise WaitTimeout(f"pod {namespace}/{name} has no podIP")
    return str(address)


def edge_image_ids(h: Harness) -> list[str]:
    """``imageID`` of every running Traefik proxy container."""
    ids = []
    for pod in edge_pods(h):
        for status in pod.get("status", {}).get("containerStatuses", []):
            image_id = status.get("imageID")
            if image_id:
                ids.append(str(image_id))
    return ids


def gateway_conditions(h: Harness) -> list[dict[str, Any]]:
    """Gateway and per-listener conditions of ``gateway/edge`` (Programmed included)."""
    gateway = h.get_json("-n", EDGE_NAMESPACE, "gateway/edge")
    status = gateway.get("status", {})
    conditions = list(status.get("conditions", []))
    for listener in status.get("listeners", []):
        for condition in listener.get("conditions", []):
            conditions.append({**condition, "listener": listener.get("name")})
    return conditions


def svclb_pods(h: Harness) -> tuple[int, int]:
    """(ready, total) ServiceLB pods that serve the edge namespace."""
    pods = h.get_json("-n", SVCLB_NAMESPACE, "pods", "-l", SVCLB_LABEL)["items"]
    ready = sum(1 for pod in pods if pod_ready(pod))
    return ready, len(pods)


def pod_ready(pod: Mapping[str, Any]) -> bool:
    """True when the pod reports Ready=True."""
    return any(
        condition.get("type") == "Ready" and condition.get("status") == "True"
        for condition in pod.get("status", {}).get("conditions", [])
    )


def edge_pods(h: Harness) -> list[dict[str, Any]]:
    """The Traefik proxy pods serving the edge Gateway."""
    return list(h.get_json("-n", EDGE_NAMESPACE, "pods", "-l", EDGE_SELECTOR)["items"])


def pending_edge_pods(h: Harness) -> int:
    """Number of edge proxy pods in phase Pending."""
    pods = edge_pods(h)
    return sum(1 for pod in pods if pod.get("status", {}).get("phase") == "Pending")


def edge_host_ports(h: Harness) -> tuple[int, ...]:
    """Sorted hostPorts declared by the edge proxy pod containers."""
    ports = {
        int(port["hostPort"])
        for pod in edge_pods(h)
        for container in pod.get("spec", {}).get("containers", [])
        for port in container.get("ports", [])
        if port.get("hostPort")
    }
    return tuple(sorted(ports))


def edge_address(h: Harness) -> str:
    """ClusterIP of the generated edge Service."""
    return str(edge_service(h)["spec"]["clusterIP"])


def node_address(h: Harness) -> str:
    """InternalIP of the single k3d node."""
    node = h.get_json("nodes")["items"][0]
    for address in node["status"]["addresses"]:
        if address["type"] == "InternalIP":
            return str(address["address"])
    raise WaitTimeout("node has no InternalIP")


def netpol_controller_state(h: Harness) -> str:
    """Record whether k3s runs its embedded NetworkPolicy controller."""
    node = h.get_json("nodes")["items"][0]
    args = node["metadata"].get("annotations", {}).get("k3s.io/node-args", "")
    if "--disable-network-policy" in args:
        return "k3s embedded NetworkPolicy controller disabled"
    return "k3s embedded NetworkPolicy controller enabled (no --disable-network-policy)"


def image_digests(h: Harness) -> dict[str, str]:
    """Resolved image IDs keyed by the pinned reference from the pod spec.

    ``status.containerStatuses[].image`` may be a bare ``sha256:`` image ID,
    so the key is ``spec.containers[].image`` matched by container name.
    """
    digests: dict[str, str] = {}
    for pod in h.get_json("pods", "-A")["items"]:
        pinned = {
            str(container.get("name")): str(container["image"])
            for container in pod.get("spec", {}).get("containers", [])
        }
        for status in pod.get("status", {}).get("containerStatuses", []):
            image = pinned.get(str(status.get("name")))
            if image is not None:
                digests[image] = str(status.get("imageID", ""))
    return digests
