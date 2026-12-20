"""Scripted fake runner and an in-memory cluster simulator for edge-spike tests.

No test in this suite runs k3d, kubectl, helm or Docker: every command goes to
``FakeRunner``, which records the argv and answers from rules or from
``ClusterSim``, a small model of the harness cluster that behaves like the
header contract, the Rollout plugin and the NetworkPolicies are meant to. It
also models behaviour seen in the first live run: ServiceLB pods that linger
after a switch, hostPort pods that stay Pending next to ServiceLB, busybox
``nc`` that returns nothing when stdin closes at once, a listener condition
that appears late, a listener that drops an invalid certificate, a Rollout
whose data plane answers a stale weight for a few reads after the HTTPRoute
object already reports the new one, and a website backend that answers 503
for a few reads before its endpoints are ready.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from _k8s_edge_spike_cluster import Harness  # noqa: E402
from _k8s_edge_spike_phases import Certs, make_certs  # noqa: E402
from _k8s_edge_spike_pins import HARNESS_ROOT, load_pins  # noqa: E402
from _k8s_edge_spike_probes import SEPARATOR, STATUS_MARK  # noqa: E402
from _k8s_edge_spike_runner import Completed, KubeTarget  # noqa: E402

EDGE_IP = "10.43.0.10"
NODE_IP = "172.18.0.2"
FETCHED = {"gateway": b"kind: List\n", "argo": b"kind: List\n"}
CHARTS = {"traefik_chart": b"traefik-chart"}
K3D_BINARY = b"k3d-binary"
KUBECTL_VERSION = "v1.32.13"
HELM_VERSION = "v4.3.3+g0123456"
WHOAMI_IMAGE = "docker.io/traefik/whoami:v1.12.0"
TRAEFIK_IMAGE_ID = (
    "docker.io/traefik:v3.8.3"
    "@sha256:06107e29a84b949f5c194b49407c5d09370ebc7e43d4fb1ae2b4652231cf7fb7"
)
PEER_IPS = {"cloudflared": "10.42.0.7", "other": "10.42.0.9"}
Response = tuple[int, str, str]
Handler = Callable[[list[str], str | None], Response]
Rule = tuple[Callable[[list[str]], bool], Response | Handler]

_CERTS: list[Certs] = []


def shared_certs() -> Certs:
    """Generate certificates once per test session (keys are slow-ish)."""
    if not _CERTS:
        _CERTS.append(make_certs())
    return _CERTS[0]


def sha(data: bytes) -> str:
    """Hex sha256."""
    return hashlib.sha256(data).hexdigest()


def fake_pins() -> dict[str, Any]:
    """The committed pins with digests replaced to match the fake downloads."""
    pins = copy.deepcopy(load_pins(HARNESS_ROOT / "versions.json"))
    pins["gateway_api"]["sha256"] = sha(FETCHED["gateway"])
    pins["gateway_api"]["experimental_sha256"] = sha(FETCHED["gateway"])
    pins["argo_rollouts"]["sha256"] = sha(FETCHED["argo"])
    pins["traefik"]["chart"]["sha256"] = sha(CHARTS["traefik_chart"])
    pins["tools"]["k3d"]["sha256"] = sha(K3D_BINARY)
    return pins


def fake_fetch(pins: dict[str, Any]) -> Callable[[str], bytes]:
    """Serve the pinned URLs from memory."""
    table = {
        pins["gateway_api"]["url"]: FETCHED["gateway"],
        pins["gateway_api"]["experimental_url"]: FETCHED["gateway"],
        pins["argo_rollouts"]["url"]: FETCHED["argo"],
    }
    return lambda url: table[url]


class FakeRunner:
    """Records every argv and answers through a handler."""

    def __init__(self, handler: Handler) -> None:
        self.handler = handler
        self.calls: list[tuple[list[str], str | None]] = []

    def run(
        self,
        argv: Sequence[str],
        *,
        input_text: str | None = None,
        timeout: float = 300.0,
    ) -> Completed:
        command = list(argv)
        self.calls.append((command, input_text))
        code, out, err = self.handler(command, input_text)
        return Completed(tuple(command), code, out, err)

    def argvs(self) -> list[list[str]]:
        """Recorded argv lists."""
        return [argv for argv, _input in self.calls]


def scripted(rules: Sequence[Rule], default: Response | None = None) -> Handler:
    """First matching rule answers; unknown commands fail the test."""

    def handler(argv: list[str], input_text: str | None) -> Response:
        for matches, response in rules:
            if matches(argv):
                if callable(response):
                    return response(argv, input_text)
                return response
        if default is None:
            raise AssertionError(f"unexpected command: {argv}")
        return default

    return handler


def has(*parts: str) -> Callable[[list[str]], bool]:
    """Matcher: every part occurs in the argv."""
    return lambda argv: all(part in argv for part in parts)


class Clock:
    """Deterministic monotonic clock advanced by the fake sleep."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def make_harness(
    runner: FakeRunner, tmp_path: Path, pins: dict[str, Any] | None = None
) -> Harness:
    """Harness around a fake runner with an instant clock."""
    clock = Clock()
    pins = fake_pins() if pins is None else pins
    return Harness(
        runner,
        KubeTarget(tmp_path / "kubeconfig"),
        pins,
        HARNESS_ROOT,
        tmp_path,
        fake_fetch(pins),
        clock.sleep,
        clock,
    )


@dataclass
class RolloutState:
    """Minimal Argo Rollout model: steps 25/50/100 with indefinite pauses.

    ``lag_reads`` models the live run's data-plane lag: set it before a
    transition to 0 or 100 percent and that many subsequent ``serving()``
    reads (settle warm-up probes and the real sample alike) still see the
    weight and canary label from just before the transition, exactly like
    Traefik's data plane answering stale for a moment after the HTTPRoute
    object already reports the new weight.
    """

    stable: str = "v1"
    canary: str | None = None
    step: int | None = None
    weight: int = 0
    phase: str = "Healthy"
    lag_reads: int = 0
    _stale: tuple[str | None, int] | None = None

    def trigger(self, version: str) -> None:
        self.canary, self.step, self.weight, self.phase = version, 1, 25, "Paused"

    def promote(self) -> None:
        previous = (self.canary, self.weight)
        if self.step == 1:
            self.step, self.weight = 3, 50
        elif self.step == 3:
            self.step, self.weight = 5, 100
            self._arm(previous)
        elif self.step == 5 and self.canary is not None:
            self.stable, self.canary, self.step = self.canary, None, None
            self.weight, self.phase = 0, "Healthy"

    def abort(self) -> None:
        previous = (self.canary, self.weight)
        self.canary, self.weight, self.phase = None, 0, "Degraded"
        self._arm(previous)

    def _arm(self, previous: tuple[str | None, int]) -> None:
        if self.lag_reads > 0:
            self._stale = previous

    def serving(self) -> tuple[str | None, int]:
        """(canary label, weight) one data-plane read should use.

        Counts down ``lag_reads``; the read that brings it to zero is the
        last stale one, and every read after that sees the live state.
        """
        if self._stale is None or self.lag_reads <= 0:
            return self.canary, self.weight
        self.lag_reads -= 1
        served = self._stale
        if self.lag_reads == 0:
            self._stale = None
        return served


def ok(out: str = "") -> Response:
    """Exit 0 with stdout."""
    return 0, out, ""


def http(body: str, status: int = 200) -> Response:
    """curl output with the harness status marker."""
    return 0, f"{body}\n@@status@@{status}", ""


def echo_json(name: str, headers: dict[str, list[str]] | None = None) -> str:
    """whoami /api JSON."""
    return json.dumps(
        {"name": name, "remoteAddr": "10.42.0.7:1", "headers": headers or {}}
    )


def website_html(version: str) -> str:
    """Website stand-in page."""
    return f"<p>edge-spike website version={version}</p>"


def loop_frame(body: str, *, http_code: int = 200, curl_exit: int = 0) -> str:
    """One curl-loop iteration frame, matching the real probe script's output."""
    return f"{body}\n{STATUS_MARK} {http_code} {curl_exit}\n{SEPARATOR}\n"


def request_headers(argv: list[str]) -> dict[str, str]:
    """-H values of a curl argv, keyed by lower-case name (last wins)."""
    headers: dict[str, str] = {}
    for index, item in enumerate(argv[:-1]):
        if item == "-H":
            name, _sep, value = argv[index + 1].partition(": ")
            headers[name.lower()] = value
    return headers


def pem_output(pem: bytes) -> str:
    """curl %{certs}-like output."""
    return "Subject: CN=x\nCert:" + pem.decode("ascii")


class ClusterSim:
    """Answers harness commands like a well-behaved edge-spike cluster."""

    def __init__(self, certs: Certs, *, existing: bool = False) -> None:
        self.certs = certs
        self.existing = existing
        self.delete_ok = True
        self.rollouts = {"apps": RolloutState(), "website": RolloutState()}
        self.edge_cert = certs.edge_v1[0]
        self.malformed = False
        self.netpol = False
        self.backend_netpol = False
        self.exposure_type = "ClusterIP"
        self.exposure_policy: str | None = None
        self.host_ports = False
        self.proxy_trusted_ips: list[str] = []
        self.exposure_history: list[str] = []
        self.overrides: list[Rule] = []
        # live behaviours
        self.svclb_linger = 0  # svclb reads that still see pods after a switch
        self.svclb_left = 0
        self.condition_lag = 0  # gateway reads before ResolvedRefs=False shows
        self.condition_reads = 0
        self.malformed_drops = False  # listener drops the old certificate
        self.nc_needs_open_stdin = True
        self.website_not_ready_reads = 0  # website host reads that still see 503

    # dispatch ---------------------------------------------------------------

    def __call__(self, argv: list[str], input_text: str | None) -> Response:
        for matches, response in self.overrides:
            if matches(argv):
                return response(argv, input_text) if callable(response) else response
        if argv[0] == "k3d":
            return self.k3d(argv[1:])
        if argv[0] == "helm":
            return self.helm(argv[5:])
        return self.kubectl(argv[5:], input_text)

    def k3d(self, args: list[str]) -> Response:
        if args[0] == "version":
            return ok("k3d version v5.9.0\nk3s version v1.32.5-k3s1 (default)\n")
        if args[:2] == ["cluster", "list"]:
            names = [{"name": "edge-spike"}] if self.existing else [{"name": "other"}]
            return ok(json.dumps(names))
        if args[:2] == ["kubeconfig", "get"]:
            return ok("apiVersion: v1\nkind: Config\n")
        if args[:2] == ["cluster", "delete"]:
            if not self.delete_ok:
                return 1, "", "delete failed"
            self.existing = False
            return ok()
        self.existing = True
        return ok()

    def helm(self, args: list[str]) -> Response:
        if args[0] == "pull":
            destination = Path(args[args.index("--destination") + 1])
            (destination / "traefik.tgz").write_bytes(CHARTS["traefik_chart"])
            return ok()
        if args[0] == "version":
            return ok(f"{HELM_VERSION}\n")
        if args[0] == "upgrade":
            return self.helm_upgrade(args)
        return ok()

    def helm_upgrade(self, args: list[str]) -> Response:
        """Simulate the Helm release state from the rendered values files.

        Reads the real values files at the paths Helm was given (base plus
        at most one overlay) rather than trusting an overlay "name", exactly
        like the real chart would.
        """
        values_paths = [
            args[i + 1] for i, item in enumerate(args) if item == "--values"
        ]
        overlay: dict[str, Any] = {}
        if len(values_paths) > 1:
            overlay = yaml.safe_load(Path(values_paths[1]).read_text()) or {}
        was_loadbalancer = self.exposure_type == "LoadBalancer"
        service = (overlay.get("service") or {}).get("spec") or {}
        self.exposure_type = service.get("type", "ClusterIP")
        policy = service.get("externalTrafficPolicy")
        if policy is None and self.exposure_type == "LoadBalancer":
            policy = "Cluster"  # the Kubernetes API default when unset
        self.exposure_policy = policy
        ports = overlay.get("ports") or {}
        self.host_ports = any("hostPort" in port for port in ports.values())
        web_ports = ports.get("web") or {}
        proxy_protocol = web_ports.get("proxyProtocol") or {}
        self.proxy_trusted_ips = list(proxy_protocol.get("trustedIPs") or [])
        if was_loadbalancer and self.exposure_type != "LoadBalancer":
            self.svclb_left = self.svclb_linger
        self.exposure_history.append(self._exposure_label())
        return ok()

    def _exposure_label(self) -> str:
        """A short name for the current exposure state (test evidence only)."""
        if self.host_ports:
            return "hostport"
        if self.exposure_type == "LoadBalancer":
            return "lb-local" if self.exposure_policy == "Local" else "loadbalancer"
        return "base"

    def kubectl(self, args: list[str], input_text: str | None) -> Response:
        namespace = None
        rest = list(args)
        if "-n" in rest:
            index = rest.index("-n")
            namespace = rest[index + 1]
            del rest[index : index + 2]
        verb = rest[0]
        if verb == "version":
            return ok(json.dumps({"clientVersion": {"gitVersion": KUBECTL_VERSION}}))
        if verb == "apply":
            return self.apply(input_text or "")
        if verb == "delete":
            return self.delete(input_text or "")
        if verb == "patch":
            return self.patch(namespace or "", rest)
        if verb == "exec":
            return self.exec(namespace or "", rest[rest.index("--") + 1 :])
        if verb == "get":
            return ok(json.dumps(self.get(namespace, rest[1:])))
        return ok()

    # state changes ------------------------------------------------------------

    def apply(self, text: str) -> Response:
        if "edge-ingress-from-cloudflared" in text:
            self.netpol = True
        if "backend-ingress-from-edge" in text:
            self.backend_netpol = True
        for document in yaml.safe_load_all(text):
            self._apply_secret(document)
        return ok()

    def _apply_secret(self, document: Any) -> None:
        if not isinstance(document, dict) or document.get("kind") != "Secret":
            return
        if document["metadata"]["name"] != "edge-tls":
            return
        pem = base64.b64decode(document["data"]["tls.crt"])
        if pem.startswith(b"-----BEGIN CERTIFICATE-----\nbm90"):
            self.malformed = True
        else:
            self.edge_cert, self.malformed = pem, False

    def delete(self, text: str) -> Response:
        if "edge-ingress-from-cloudflared" in text:
            self.netpol = False
        return ok()

    def patch(self, namespace: str, rest: list[str]) -> Response:
        payload = json.loads(rest[rest.index("-p") + 1])
        state = self.rollouts[namespace]
        if isinstance(payload, list):
            state.trigger(str(payload[0]["value"]).removeprefix("website-"))
        elif payload.get("status", {}).get("abort"):
            state.abort()
        elif "status" in payload:
            state.promote()
        return ok()

    # reads ---------------------------------------------------------------------

    def get(self, namespace: str | None, rest: list[str]) -> Any:
        resource = rest[0]
        if resource.startswith("rollout/"):
            state = self.rollouts[resource.split("/")[1]]
            return {"status": {"phase": state.phase, "currentStepIndex": state.step}}
        if resource == "httproute/website-hijack":
            return {
                "status": {
                    "parents": [
                        {"conditions": [{"type": "Accepted", "status": "False"}]}
                    ]
                }
            }
        if resource.startswith("httproute/"):
            name = resource.split("/")[1]
            weight = self.rollouts[name].weight
            refs = [
                {"name": f"{name}-stable", "weight": 100 - weight},
                {"name": f"{name}-canary", "weight": weight},
            ]
            return {"spec": {"rules": [{"backendRefs": refs}]}}
        return self.get_other(namespace, resource, rest)

    def svclb_present(self) -> bool:
        return self.exposure_type == "LoadBalancer" or self.svclb_left > 0

    def svclb_pods(self) -> Any:
        present = self.svclb_present()
        if self.exposure_type != "LoadBalancer" and self.svclb_left > 0:
            self.svclb_left -= 1
        ready = {"conditions": [{"type": "Ready", "status": "True"}]}
        return {"items": [{"status": ready}] if present else []}

    def hostport_pending(self) -> bool:
        return self.host_ports and self.svclb_present()

    def service(self) -> Any:
        spec: dict[str, Any] = {"clusterIP": EDGE_IP, "type": self.exposure_type}
        if self.exposure_policy is not None:
            spec["externalTrafficPolicy"] = self.exposure_policy
        return {"items": [{"metadata": {"name": "traefik"}, "spec": spec}]}

    def edge_pods(self) -> Any:
        phase = "Pending" if self.hostport_pending() else "Running"
        ports: list[dict[str, int]] = [{"containerPort": 80}, {"containerPort": 443}]
        if self.host_ports:
            ports = [{**port, "hostPort": port["containerPort"]} for port in ports]
        pod = {
            "metadata": {"uid": "u1"},
            "spec": {"containers": [{"name": "traefik", "ports": ports}]},
            "status": {
                "phase": phase,
                "containerStatuses": [{"restartCount": 0, "imageID": TRAEFIK_IMAGE_ID}],
            },
        }
        return {"items": [pod]}

    def get_other(self, namespace: str | None, resource: str, rest: list[str]) -> Any:
        if resource == "svc":
            return self.service()
        if resource == "pods" and namespace == "kube-system":
            return self.svclb_pods()
        if resource == "nodes":
            address = {"type": "InternalIP", "address": NODE_IP}
            node = {"metadata": {"annotations": {}}, "status": {"addresses": [address]}}
            return {"items": [node]}
        if resource == "pods" and "-A" in rest:
            return all_pods()
        if resource == "pods":
            return self.edge_pods()
        if resource == "deployment":
            return {
                "items": [{"metadata": {"name": "traefik"}, "spec": {"replicas": 2}}]
            }
        if resource == "pdb":
            return {"items": [{"spec": {"minAvailable": 1}}]}
        if resource == "gateway/edge":
            return self.gateway()
        if resource == "pod/probe":
            return {"status": {"podIP": PEER_IPS.get(namespace or "", "10.42.0.9")}}
        return crd_document({"tunnel": {"properties": {"mode": {}}}})

    def gateway(self) -> Any:
        self.condition_reads += 1
        shown = self.malformed and self.condition_reads > self.condition_lag
        refs = (
            {
                "type": "ResolvedRefs",
                "status": "False",
                "reason": "InvalidCertificateRef",
            }
            if shown
            else {"type": "ResolvedRefs", "status": "True", "reason": "ResolvedRefs"}
        )
        conditions = [
            {"type": "Accepted", "status": "True", "reason": "Accepted"},
            {"type": "Conflicted", "status": "False", "reason": "NoConflicts"},
            refs,
            {"type": "Programmed", "status": "True", "reason": "Programmed"},
        ]
        accepted = [{"type": "Accepted", "status": "True", "reason": "Accepted"}]
        listeners = [
            {"name": "http", "conditions": accepted},
            {"name": "https", "conditions": conditions},
            {"name": "tls-passthrough", "conditions": accepted},
        ]
        return {"status": {"listeners": listeners}}

    # probes ----------------------------------------------------------------------

    def exec(self, namespace: str, command: list[str]) -> Response:
        if command[0] == "sh":
            script = command[2]
            if "nc -w" in script:
                return self.proxy_raw(namespace, script)
            return self.loop(script)
        if "%{certs}" in command:
            return self.cert(command)
        return self.http(namespace, command)

    def proxy_raw(self, namespace: str, script: str) -> Response:
        """Simulate Traefik's PROXY v2 policy: USE when trusted, IGNORE otherwise.

        A trusted source's claimed address flows into X-Real-Ip; an untrusted
        source's PROXY bytes are parsed as a malformed HTTP request (400).
        """
        if self.nc_needs_open_stdin and "sleep" not in script:
            return ok("")  # busybox nc closed the connection with stdin
        peer = PEER_IPS.get(namespace, "10.42.0.9")
        if f"{peer}/32" not in self.proxy_trusted_ips:
            return ok("HTTP/1.1 400 Bad Request\r\n\r\n")
        body = echo_json("v1", {"X-Real-Ip": ["203.0.113.77:40000"]})
        return ok("HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n\r\n" + body)

    def loop(self, script: str) -> Response:
        requests = int(re.search(r"-lt (\d+)", script).group(1))  # type: ignore[union-attr]
        host = re.search(r'Host: ([^"]+)"', script).group(1)  # type: ignore[union-attr]
        state = self.rollouts["apps" if host.startswith("apps.") else "website"]
        canary_name, weight = state.serving()
        canary = requests * weight // 100 if canary_name else 0
        versions = [canary_name or ""] * canary + [state.stable] * (requests - canary)
        render = echo_json if host.startswith("apps.") else website_html
        chunks = [render(version) for version in versions]
        return ok("".join(loop_frame(chunk) for chunk in chunks))

    def cert(self, command: list[str]) -> Response:
        host, port, address = command[command.index("--resolve") + 1].split(":")
        if address == NODE_IP:
            return self.node_answer(ok(pem_output(self.edge_cert)))
        if port == "443" and self.malformed and self.malformed_drops:
            return 35, "", "handshake failure"
        if port == "8444":
            if host == "tls.edge-spike.test":
                return ok(pem_output(self.certs.backend[0]))
            return 35, "", "handshake failure"
        return ok(pem_output(self.edge_cert))

    def node_answer(self, answer: Response) -> Response:
        hostport = self.host_ports and not self.hostport_pending()
        if self.svclb_present() or hostport:
            return answer
        return 7, "", "refused"

    def http(self, namespace: str, command: list[str]) -> Response:
        url = command[-1]
        headers = request_headers(command)
        if url.startswith(f"http://{NODE_IP}"):
            return self.node_answer(http("not found", 404))
        if "control.other.svc" in url:
            return http(echo_json("other-control"))
        if "apps-stable.apps.svc" in url:
            blocked = self.backend_netpol and namespace == "other"
            if blocked:
                return 28, "", "timeout"
            echoed = {
                name: [value] for name, value in headers.items() if name != "host"
            }
            return http(echo_json("v1", echoed))
        if namespace == "other" and self.netpol:
            return 28, "", "timeout"
        return self.edge_http(namespace, url, headers, "-I" in command)

    def apps_echo_headers(
        self, namespace: str, headers: dict[str, str]
    ) -> dict[str, list[str]]:
        """What the backend sees through the edge.

        CF-Connecting-IP passes through unchanged; X-Real-IP and
        X-Forwarded-For are replaced with the peer (never the client-sent
        value); aliases and Forwarded are stripped entirely.
        """
        peer = PEER_IPS.get(namespace, "10.42.0.9")
        echoed: dict[str, list[str]] = {"X-Real-Ip": [peer], "X-Forwarded-For": [peer]}
        source = headers.get("cf-connecting-ip")
        if source is not None:
            echoed["Cf-Connecting-Ip"] = [source]
        return echoed

    def edge_http(
        self, namespace: str, url: str, headers: dict[str, str], head: bool
    ) -> Response:
        host = headers.get("host", "").split(":")[0]
        if host == "apps.edge-spike.test":
            stable = self.rollouts["apps"].stable
            return http(echo_json(stable, self.apps_echo_headers(namespace, headers)))
        if host not in {"edge-spike.test", "www.edge-spike.test"}:
            return http("no route", 404)
        if self.website_not_ready_reads > 0:
            self.website_not_ready_reads -= 1
            return http("", 503)
        path = url.split(EDGE_IP, 1)[1]
        if head:
            return http("HTTP/1.1 200 OK")
        if path == "/":
            return http(website_html(self.rollouts["website"].stable))
        if path.startswith("/assets/app."):
            return http("console.log(1)")
        return http("missing", 404)


def all_pods() -> dict[str, Any]:
    """``kubectl get pods -A``: containerd may report a bare image ID as image."""
    whoami_spec = {"containers": [{"name": "whoami", "image": WHOAMI_IMAGE}]}
    whoami_status = {"name": "whoami", "image": "sha256:0123", "imageID": "sha256:abc"}
    whoami_pod = {
        "spec": whoami_spec,
        "status": {"containerStatuses": [whoami_status]},
    }
    traefik_spec = {"containers": [{"name": "traefik", "image": TRAEFIK_IMAGE_ID}]}
    traefik_status = {
        "name": "traefik",
        "image": "sha256:4567",
        "imageID": TRAEFIK_IMAGE_ID,
    }
    traefik_pod = {
        "spec": traefik_spec,
        "status": {"containerStatuses": [traefik_status]},
    }
    return {"items": [whoami_pod, traefik_pod, {"status": {}}]}


def crd_document(spec_properties: dict[str, Any]) -> dict[str, Any]:
    """ServersTransport-style CRD skeleton with the given top-level spec properties."""
    spec = {"properties": spec_properties}
    schema = {"openAPIV3Schema": {"properties": {"spec": spec}}}
    return {"spec": {"versions": [{"schema": schema}]}}
