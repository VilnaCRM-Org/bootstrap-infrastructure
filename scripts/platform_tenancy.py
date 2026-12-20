#!/usr/bin/env python3
"""Check and generate the namespace and tenancy templates under platform/tenancy.

``check`` validates the tenant catalog, the rendered chart, the tenant AppProjects
and the ``tenancy`` ApplicationSet (rules TN001-TN014). ``projects`` prints or
writes the AppProjects and kustomization entries derived from the catalog.
Helm is called through an injected runner; PyYAML is imported lazily.
"""

from __future__ import annotations

import argparse
import ipaddress
import os
import re
import subprocess  # nosec B404
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CANONICAL_REPO = "https://github.com/VilnaCRM-Org/bootstrap-infrastructure.git"
REVISION = "main"
IN_CLUSTER = "https://kubernetes.default.svc"
ARGOCD_NAMESPACE = "argocd"
TENANCY_DIR = "platform/tenancy"
TENANTS_DIR = f"{TENANCY_DIR}/tenants"
CHART_FILE = f"{TENANCY_DIR}/Chart.yaml"
VALUES_FILE = f"{TENANCY_DIR}/values.yaml"
PROJECTS_DIR = "platform/projects"
APPSETS_DIR = "platform/applicationsets"
ADDONS_DIR = "platform/addons"
ROOT_PROJECT = "platform-root"
ADDON_PREFIX = "addon-"
TENANCY_PROJECT = "platform-tenancy"
TENANCY_APPSET = "tenancy"
TENANT_SOURCE = "oci://ghcr.io/vilnacrm-org/charts/{name}"
DEFAULT_ROOT = Path(__file__).resolve().parents[1]
HELM_TIMEOUT_SECONDS = 120
MAX_NAME = 45
MAX_PORTS = 4
CONTROL_PORT = 8081
GATEWAY_NAME = "api-gateway"
GATEWAY_CONTROL = "ingress-gateway-control"
ARGO_API = "argoproj.io/v1alpha1"
POLICY_API = "networking.k8s.io/v1"
NAME_LABEL = "kubernetes.io/metadata.name"
SYNC_OPTIONS = "argocd.argoproj.io/sync-options"
SYNC_VALUE = "Prune=false,Delete=false"
CHART_NAME = "vilna-tenancy"
KINDS = ("Namespace", "NetworkPolicy", "ResourceQuota", "LimitRange")
ENVS = ("prod", "test")
INGRESS_FROM = ("edge", GATEWAY_NAME)
SHARED_NAMESPACES = frozenset({"edge", "observability", "kube-system"})
PEER_KEYS = frozenset({"podSelector", "namespaceSelector", "ipBlock"})
TENANT_KEYS = frozenset(
    {"name", "team", "ingress", "scrapePorts", "egress", "kafka", "gateway", "size"}
)
SIZE_KEYS = frozenset(
    {
        "cpu",
        "memory",
        "memoryLimit",
        "pods",
        "defaultCpu",
        "defaultMemory",
        "defaultMemoryLimit",
        "maxMemory",
    }
)
RESERVED_NAMES = frozenset(
    {
        "argocd",
        "argo-rollouts",
        "cosign-system",
        "cert-manager",
        "sealed-secrets",
        "replicator",
        "system-upgrade",
        "kube-system",
        "kube-public",
        "kube-node-lease",
        "default",
        "edge",
        "cloudflared",
        "observability",
        "flags",
        "kafka",
        "valkey",
        "databases",
        "flags-test",
        "kafka-test",
        "valkey-test",
        "databases-test",
        "tenancy-open",
    }
)
LINK_LOCAL = ipaddress.ip_network("169.254.0.0/16")
# The reviewed egress class table; values.yaml `classes` must equal it (TN007).
CLASSES: dict[str, dict[str, Any]] = {
    "observability": {
        "namespace": "observability",
        "shared": True,
        "ports": [8428, 9428],
    },
    "flags": {"namespace": "flags", "ports": [1031]},
    "kafka": {"namespace": "kafka", "ports": [9093]},
    "valkey": {"namespace": "valkey", "ports": [6379]},
    "valkey-history": {"namespace": "valkey", "ports": [6379, 16379]},
    "databases": {"namespace": "databases", "ports": [5432]},
    "gateway-control": {"namespace": GATEWAY_NAME, "ports": [CONTROL_PORT]},
    "external": {
        "ports": [443, 587],
        "except": [
            "10.0.0.0/8",
            "172.16.0.0/12",
            "192.168.0.0/16",
            "169.254.0.0/16",
        ],
    },
}
EXTERNAL = "external"
DNS_LABEL = re.compile(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?")
BLACKLIST = [
    {"group": "argoproj.io", "kind": "AppProject"},
    {"group": "argoproj.io", "kind": "Application"},
    {"group": "argoproj.io", "kind": "ApplicationSet"},
    {"group": "networking.k8s.io", "kind": "NetworkPolicy"},
    {"group": "", "kind": "ResourceQuota"},
    {"group": "", "kind": "LimitRange"},
]
KAFKA_WHITELIST = [
    {"group": "batch", "kind": "Job"},
    {"group": "", "kind": "ConfigMap"},
    {"group": "bitnami.com", "kind": "SealedSecret"},
]
TENANCY_WHITELIST = [
    {"group": "networking.k8s.io", "kind": "NetworkPolicy"},
    {"group": "", "kind": "ResourceQuota"},
    {"group": "", "kind": "LimitRange"},
]
FAMILY_RULES = (
    ("default-deny", "TN004"),
    ("allow-", "TN004"),
    ("ingress-", "TN006"),
    ("egress-", "TN007"),
)
KIND_RULES = {
    "Namespace": "TN003",
    "NetworkPolicy": "TN005",
    "ResourceQuota": "TN010",
    "LimitRange": "TN010",
}


class UsageError(Exception):
    """Usage or input error (exit code 2)."""


class ToolError(Exception):
    """Helm could not be run (exit code 3)."""


class RenderError(Exception):
    """``helm template`` failed for one tenant (finding TN014)."""


@dataclass(frozen=True)
class Finding:
    """One finding, printed as ``TNnnn <file> <path>: <message>``."""

    rule: str
    file: str
    path: str
    message: str

    def render(self) -> str:
        """Return the stderr line for this finding."""
        return f"{self.rule} {self.file} {self.path}: {self.message}"


@dataclass(frozen=True)
class Tenant:
    """A catalog tenant that passed TN001."""

    name: str
    file: str
    data: dict[str, Any]
    extra: bool = False


@dataclass
class Collector:
    """Findings of one run for a tree root."""

    root: Path
    findings: list[Finding] = field(default_factory=list)

    def add(self, rule: str, file: str, path: str, message: str) -> None:
        """Record one finding."""
        self.findings.append(Finding(rule, file, path, message))

    def read(self, path: Path, display: str) -> Any:
        """Load one YAML document; TN014 and ``None`` when unreadable."""
        yaml = _yaml()
        try:
            return yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, yaml.YAMLError) as exc:
            self.add("TN014", display, "", f"cannot read YAML: {exc}")
            return None


Render = Callable[[str, Path, Path], str]
Runner = Callable[..., "subprocess.CompletedProcess[str]"]


@dataclass(frozen=True)
class Deps:
    """Injectable side effects of the CLI."""

    runner: Runner = subprocess.run


def _yaml() -> Any:
    """Import PyYAML on demand."""
    import yaml

    return yaml


def _dig(node: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    return node


def _diff(want: Any, got: Any, path: str = "") -> list[str]:
    """Return ``path: expected X, got Y`` lines for the first differences."""
    if isinstance(want, dict) and isinstance(got, dict):
        keys = sorted(set(want) | set(got), key=str)
        out: list[str] = []
        for key in keys:
            out += _diff(want.get(key), got.get(key), f"{path}.{key}".lstrip("."))
        return out
    if isinstance(want, list) and isinstance(got, list) and len(want) == len(got):
        out = []
        for index, pair in enumerate(zip(want, got, strict=True)):
            out += _diff(*pair, f"{path}[{index}]")
        return out
    if want == got:
        return []
    return [f"{path or '.'}: expected {_short(want)}, got {_short(got)}"]


def _short(value: Any) -> str:
    text = repr(value)
    return text if len(text) <= 80 else f"{text[:77]}..."


def _differs(want: Any, got: Any) -> str:
    """Return a one-line description of the differences, or ``""``."""
    return "; ".join(_diff(want, got)[:3])


# ------------------------------------------------------------------- TN001


def _is_port(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value < 65536


def _port_problems(path: str, ports: Any, minimum: int) -> list[tuple[str, str]]:
    if not isinstance(ports, list):
        return [(path, "must be a list of ports")]
    checks = (
        (not minimum <= len(ports) <= MAX_PORTS, f"needs {minimum}-{MAX_PORTS} ports"),
        (not all(_is_port(item) for item in ports), "every port must be 1-65535"),
        (len({repr(item) for item in ports}) != len(ports), "ports must be unique"),
        (
            CONTROL_PORT in ports,
            f"port {CONTROL_PORT} is reserved for the control rule",
        ),
    )
    return [(path, message) for bad, message in checks if bad]


def _name_problems(
    stem: str, name: Any, reserved: frozenset[str]
) -> list[tuple[str, str]]:
    if not isinstance(name, str):
        return [("tenant.name", "must be a string")]
    checks = (
        (name != stem, f"must equal the file stem {stem}"),
        (not DNS_LABEL.fullmatch(name), "must be a DNS label"),
        (len(name) > MAX_NAME, f"must have at most {MAX_NAME} characters"),
        (name.endswith(("-test", "-kafka")), "may not end in -test or -kafka"),
        (
            name.startswith((ADDON_PREFIX, "platform-")),
            "may not start with addon- or platform-",
        ),
        (name in reserved or name.startswith("kube-"), "is a reserved name"),
    )
    return [("tenant.name", message) for bad, message in checks if bad]


def _team_problems(team: Any) -> list[tuple[str, str]]:
    valid = isinstance(team, str) and DNS_LABEL.fullmatch(team) and len(team) <= 63
    return [] if valid else [("tenant.team", "must be a DNS label")]


def _ingress_problems(tenant: Mapping[str, Any]) -> list[tuple[str, str]]:
    ingress = tenant.get("ingress")
    if not (isinstance(ingress, dict) and set(ingress) == {"from", "ports"}):
        return [("tenant.ingress", "must have exactly from and ports")]
    out = _port_problems("tenant.ingress.ports", ingress["ports"], 1)
    if ingress["from"] not in INGRESS_FROM:
        out.append(("tenant.ingress.from", f"must be one of {list(INGRESS_FROM)}"))
    return out


def _egress_problems(egress: Any) -> list[tuple[str, str]]:
    if not isinstance(egress, list):
        return [("tenant.egress", "must be a list of class names")]
    unknown = [item for item in egress if item not in CLASSES]
    out = [("tenant.egress", f"unknown classes {unknown}")] if unknown else []
    if len({repr(item) for item in egress}) != len(egress):
        out.append(("tenant.egress", "classes must be unique"))
    return out


def _flag_problems(
    tenant: Mapping[str, Any], sizes: frozenset[str] | None
) -> list[tuple[str, str]]:
    out = []
    if not isinstance(tenant.get("kafka"), bool):
        out.append(("tenant.kafka", "must be a boolean"))
    gateway = tenant.get("gateway")
    if not isinstance(gateway, bool):
        out.append(("tenant.gateway", "must be a boolean"))
    elif gateway and tenant.get("name") != GATEWAY_NAME:
        out.append(("tenant.gateway", f"is true only for {GATEWAY_NAME}"))
    elif gateway and _dig(tenant, "ingress", "from") != "edge":
        out.append(("tenant.gateway", "the gateway must use ingress.from edge"))
    if sizes is not None and tenant.get("size") not in sizes:
        out.append(("tenant.size", f"must be one of {sorted(sizes)}"))
    return out


def tenant_problems(
    stem: str,
    tenant: Any,
    reserved: frozenset[str],
    sizes: frozenset[str] | None,
) -> list[tuple[str, str]]:
    """Return ``(path, message)`` for every violation of the R1 schema."""
    if not isinstance(tenant, dict):
        return [("tenant", "must be a mapping")]
    out: list[tuple[str, str]] = []
    if set(tenant) != TENANT_KEYS:
        out.append(("tenant", f"keys must be exactly {sorted(TENANT_KEYS)}"))
    out += _name_problems(stem, tenant.get("name"), reserved)
    out += _team_problems(tenant.get("team"))
    out += _ingress_problems(tenant)
    out += _port_problems("tenant.scrapePorts", tenant.get("scrapePorts"), 0)
    out += _egress_problems(tenant.get("egress"))
    return out + _flag_problems(tenant, sizes)


def _reserved(root: Path) -> frozenset[str]:
    base = root / ADDONS_DIR
    dirs = (
        {item.name for item in base.iterdir() if item.is_dir()}
        if base.is_dir()
        else set()
    )
    return RESERVED_NAMES | dirs


def _catalog_files(directory: Path) -> list[Path]:
    return sorted(directory.glob("*.yaml")) if directory.is_dir() else []


def _catalog_entry(
    ck: Collector, path: Path, display: str, reserved: frozenset[str], sizes: Any
) -> dict[str, Any] | None:
    """Validate one catalog file; return the tenant mapping when it is valid."""
    doc = ck.read(path, display)
    if doc is None:
        return None
    if not (isinstance(doc, dict) and set(doc) == {"tenant"}):
        ck.add("TN001", display, "", "must hold exactly one top-level key tenant")
        return None
    problems = tenant_problems(path.stem, doc["tenant"], reserved, sizes)
    for where, message in problems:
        ck.add("TN001", display, where, message)
    return None if problems else doc["tenant"]


def _load_catalog(
    ck: Collector, sizes: frozenset[str] | None, extras: Sequence[Path]
) -> list[Tenant]:
    """Read the real catalog and the extra fixture catalogs; TN001."""
    reserved = _reserved(ck.root)
    sources = [(ck.root / TENANTS_DIR, False), *((Path(item), True) for item in extras)]
    seen: dict[str, str] = {}
    tenants = []
    for directory, extra in sources:
        for path in _catalog_files(directory):
            display = str(path.relative_to(ck.root)) if not extra else str(path)
            data = _catalog_entry(ck, path, display, reserved, sizes)
            if data is None:
                continue
            if data["name"] in seen:
                message = f"duplicate tenant name, also in {seen[data['name']]}"
                ck.add("TN001", display, "tenant.name", message)
                continue
            seen[data["name"]] = display
            tenants.append(Tenant(data["name"], display, data, extra))
    return tenants


# ------------------------------------------------------- expected objects


def _env_ns(name: str, env: str) -> str:
    return name if env == "prod" else f"{name}-test"


def _class_ns(item: Mapping[str, Any], env: str) -> str:
    shared = item.get("shared") or env == "prod"
    return item["namespace"] if shared else f"{item['namespace']}-test"


def _ports(ports: Sequence[int], protocol: str = "TCP") -> list[dict[str, Any]]:
    return [{"protocol": protocol, "port": port} for port in ports]


def _peer(namespace: str) -> dict[str, Any]:
    return {"namespaceSelector": {"matchLabels": {NAME_LABEL: namespace}}}


def _policy(name: str, namespace: str, spec: dict[str, Any]) -> dict[str, Any]:
    meta = {"name": name, "namespace": namespace}
    return {
        "apiVersion": POLICY_API,
        "kind": "NetworkPolicy",
        "metadata": meta,
        "spec": spec,
    }


def _spec(selector: dict[str, Any], types: list[str], **rules: Any) -> dict[str, Any]:
    return {"podSelector": selector, "policyTypes": types, **rules}


def _base_policies(namespace: str) -> list[dict[str, Any]]:
    dns_peer = {
        **_peer("kube-system"),
        "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}},
    }
    same = [{"podSelector": {}}]
    return [
        _policy("default-deny", namespace, _spec({}, ["Ingress", "Egress"])),
        _policy(
            "allow-dns",
            namespace,
            _spec(
                {},
                ["Egress"],
                egress=[
                    {"to": [dns_peer], "ports": [*_ports([53], "UDP"), *_ports([53])]}
                ],
            ),
        ),
        _policy(
            "allow-same-namespace",
            namespace,
            _spec(
                {},
                ["Ingress", "Egress"],
                ingress=[{"from": same}],
                egress=[{"to": same}],
            ),
        ),
    ]


def _ingress_policy(
    name: str, namespace: str, source: Any, ports: Sequence[int]
) -> Any:
    rule = {"from": [source], "ports": _ports(ports)}
    return _policy(name, namespace, _spec({}, ["Ingress"], ingress=[rule]))


def _ingress_policies(tenant: Mapping[str, Any], env: str) -> list[dict[str, Any]]:
    namespace = _env_ns(tenant["name"], env)
    origin = tenant["ingress"]["from"]
    source = "edge" if origin == "edge" else _env_ns(GATEWAY_NAME, env)
    out = [
        _ingress_policy(
            f"ingress-{origin}", namespace, _peer(source), tenant["ingress"]["ports"]
        )
    ]
    if tenant["scrapePorts"]:
        peer = _peer("observability")
        out.append(
            _ingress_policy(
                "ingress-observability", namespace, peer, tenant["scrapePorts"]
            )
        )
    if tenant["gateway"]:
        selector = {"matchLabels": {"vilna.io/tier": "service", "vilna.io/env": env}}
        labels = {"matchLabels": {"vilna.io/egress-gateway-control": "true"}}
        peer = {"namespaceSelector": selector, "podSelector": labels}
        out.append(_ingress_policy(GATEWAY_CONTROL, namespace, peer, [CONTROL_PORT]))
    return out


def _egress_policy(
    cls: str, namespace: str, env: str, node_cidrs: Sequence[str]
) -> dict[str, Any]:
    item = CLASSES[cls]
    if cls == EXTERNAL:
        selector = {"matchLabels": {"vilna.io/egress": "external"}}
        block = {"cidr": "0.0.0.0/0", "except": [*item["except"], *node_cidrs]}
        peer = {"ipBlock": block}
    else:
        selector = {"matchLabels": {f"vilna.io/egress-{cls}": "true"}}
        peer = _peer(_class_ns(item, env))
    rule = {"to": [peer], "ports": _ports(item["ports"])}
    return _policy(
        f"egress-{cls}", namespace, _spec(selector, ["Egress"], egress=[rule])
    )


def _namespace_object(tenant: Mapping[str, Any], env: str) -> dict[str, Any]:
    labels = {
        "vilna.io/service": tenant["name"],
        "vilna.io/env": env,
        "vilna.io/team": tenant["team"],
        "vilna.io/tier": "service",
        "policy.sigstore.dev/include": "true",
        "pod-security.kubernetes.io/enforce": "restricted",
        "pod-security.kubernetes.io/audit": "restricted",
        "pod-security.kubernetes.io/warn": "restricted",
    }
    meta = {
        "name": _env_ns(tenant["name"], env),
        "labels": labels,
        "annotations": {SYNC_OPTIONS: SYNC_VALUE},
    }
    return {"apiVersion": "v1", "kind": "Namespace", "metadata": meta}


def _quota_objects(namespace: str, size: Mapping[str, Any], env: str) -> list[Any]:
    hard = {
        "requests.cpu": str(size["cpu"]),
        "requests.memory": str(size["memory"]),
        "limits.memory": str(size["memoryLimit"]),
        "pods": str(size["pods"]),
        "services.loadbalancers": "0",
        "services.nodeports": "0",
    }
    meta = {"namespace": namespace}
    out = [_object("ResourceQuota", "tenancy", meta, {"hard": hard})]
    if env == "test":
        scope = {
            "scopeName": "PriorityClass",
            "operator": "In",
            "values": ["vilna-prod"],
        }
        spec = {"hard": {"pods": "0"}, "scopeSelector": {"matchExpressions": [scope]}}
        out.append(_object("ResourceQuota", "deny-prod-priority", meta, spec))
    return out


def _limit_object(namespace: str, size: Mapping[str, Any]) -> dict[str, Any]:
    limit = {
        "type": "Container",
        "defaultRequest": {
            "cpu": str(size["defaultCpu"]),
            "memory": str(size["defaultMemory"]),
        },
        "default": {"memory": str(size["defaultMemoryLimit"])},
        "max": {"memory": str(size["maxMemory"])},
    }
    return _object(
        "LimitRange", "tenancy", {"namespace": namespace}, {"limits": [limit]}
    )


def _object(kind: str, name: str, meta: Mapping[str, Any], spec: dict[str, Any]) -> Any:
    return {
        "apiVersion": "v1",
        "kind": kind,
        "metadata": {"name": name, **meta},
        "spec": spec,
    }


def expected_objects(
    tenant: Mapping[str, Any], values: Mapping[str, Any]
) -> dict[tuple[str, str, str], dict[str, Any]]:
    """Return the exact objects the chart must render, keyed (kind, ns, name)."""
    node_cidrs = _cidrs(values)
    found: list[dict[str, Any]] = []
    for env in ENVS:
        namespace = _env_ns(tenant["name"], env)
        size = values["sizes"][tenant["size"]][env]
        found.append(_namespace_object(tenant, env))
        found += _base_policies(namespace) + _ingress_policies(tenant, env)
        found += [
            _egress_policy(c, namespace, env, node_cidrs) for c in tenant["egress"]
        ]
        found += _quota_objects(namespace, size, env) + [_limit_object(namespace, size)]
    return {_key(item): item for item in found}


def _key(item: Mapping[str, Any]) -> tuple[str, str, str]:
    meta = item.get("metadata")
    meta = meta if isinstance(meta, dict) else {}
    return (
        str(item.get("kind")),
        str(meta.get("namespace", "")),
        str(meta.get("name")),
    )


# ------------------------------------------------------------ render checks


def _where(key: tuple[str, str, str]) -> str:
    return "/".join(part for part in key if part)


def _family_rule(name: str) -> str:
    return next(
        (rule for prefix, rule in FAMILY_RULES if name.startswith(prefix)), "TN005"
    )


def _rules(policy: Mapping[str, Any], direction: str) -> list[dict[str, Any]]:
    rules = _dig(policy, "spec", direction)
    return (
        [rule for rule in rules if isinstance(rule, dict)]
        if isinstance(rules, list)
        else []
    )


def _nets(items: Any) -> list[Any]:
    nets = []
    for item in items if isinstance(items, list) else []:
        try:
            nets.append(ipaddress.ip_network(str(item), strict=False))
        except ValueError:
            continue
    return nets


def _ipblock_problems(block: Mapping[str, Any]) -> list[str]:
    try:
        net = ipaddress.ip_network(str(block.get("cidr")), strict=False)
    except ValueError:
        return ["ipBlock cidr is not a network"]
    if net.version != 4:
        return ["an IPv6 ipBlock is not allowed"]
    excepted = any(
        n.version == 4 and n.supernet_of(LINK_LOCAL) for n in _nets(block.get("except"))
    )
    if net.overlaps(LINK_LOCAL) and not excepted:
        return [f"ipBlock {net} allows 169.254.0.0/16 without excepting it"]
    return []


def _peer_problems(peer: Any) -> list[str]:
    if not (isinstance(peer, dict) and PEER_KEYS & set(peer)):
        return ["an egress peer without selector or ipBlock allows every destination"]
    block = peer.get("ipBlock")
    return _ipblock_problems(block) if isinstance(block, dict) else []


def _destination_problems(policy: Mapping[str, Any]) -> list[str]:
    """TN008: every egress rule names destinations; no link-local, no IPv6."""
    out: list[str] = []
    for rule in _rules(policy, "egress"):
        peers = rule.get("to")
        if not (isinstance(peers, list) and peers):
            out.append("an egress rule without a non-empty to allows every destination")
            continue
        for peer in peers:
            out += _peer_problems(peer)
    return out


def _port_pairs(rule: Mapping[str, Any]) -> set[tuple[Any, Any]]:
    ports = rule.get("ports")
    items = ports if isinstance(ports, list) else []
    return {(p.get("protocol"), p.get("port")) for p in items if isinstance(p, dict)}


def _blocks(rule: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    peers = rule.get("to")
    for peer in peers if isinstance(peers, list) else []:
        block = peer.get("ipBlock") if isinstance(peer, dict) else None
        if isinstance(block, dict):
            yield block


def _external_problems(
    policy: Mapping[str, Any], node_cidrs: Sequence[str]
) -> list[str]:
    """TN008: the external class is 0.0.0.0/0 minus the reserved ranges, 443/587."""
    want = {*CLASSES[EXTERNAL]["except"], *node_cidrs}
    out: list[str] = []
    for rule in _rules(policy, "egress"):
        if _port_pairs(rule) != {("TCP", 443), ("TCP", 587)}:
            out.append("external egress must allow only TCP 443 and 587")
        for block in _blocks(rule):
            if block.get("cidr") != "0.0.0.0/0":
                out.append("external egress must use cidr 0.0.0.0/0")
            if {str(item) for item in block.get("except") or []} != want:
                out.append(f"external egress except must be exactly {sorted(want)}")
    return out


def _ingress_rule_problems(name: str, policy: Mapping[str, Any]) -> list[str]:
    """TN006: no ipBlock in an ingress rule; port 8081 only in the control rule."""
    out: list[str] = []
    for rule in _rules(policy, "ingress"):
        peers = rule.get("from")
        if any(isinstance(p, dict) and "ipBlock" in p for p in peers or []):
            out.append("an ingress rule may not use ipBlock")
        ports = {pair[1] for pair in _port_pairs(rule)}
        if name != GATEWAY_CONTROL and CONTROL_PORT in ports:
            out.append(f"port {CONTROL_PORT} is only for {GATEWAY_CONTROL}")
    return out


def _selectors(node: Any) -> Iterator[Mapping[str, Any]]:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "namespaceSelector" and isinstance(value, dict):
                yield value
            else:
                yield from _selectors(value)
    elif isinstance(node, list):
        for item in node:
            yield from _selectors(item)


def _name_env(name: str) -> str:
    return "test" if name.endswith("-test") else "prod"


def _env_problems(policy: Mapping[str, Any], env: str) -> list[str]:
    """TN009: selectors never cross between prod and test namespaces."""
    out: list[str] = []
    for selector in _selectors(policy.get("spec")):
        labels = selector.get("matchLabels")
        labels = labels if isinstance(labels, dict) else {}
        name = labels.get(NAME_LABEL)
        if (
            isinstance(name, str)
            and name not in SHARED_NAMESPACES
            and _name_env(name) != env
        ):
            out.append(f"{env} policy selects namespace {name} of the other env")
        label = labels.get("vilna.io/env")
        if label is not None and label != env:
            out.append(f"{env} policy selects vilna.io/env={label}")
    return out


def _policy_findings(
    name: str, actual: Any, want: Any, env: str, node_cidrs: Sequence[str]
) -> list[tuple[str, str]]:
    """Detectors first; the exact family shape only when none fired."""
    found = [("TN006", m) for m in _ingress_rule_problems(name, actual)]
    found += [("TN008", m) for m in _destination_problems(actual)]
    if name == f"egress-{EXTERNAL}":
        found += [("TN008", m) for m in _external_problems(actual, node_cidrs)]
    found += [("TN009", m) for m in _env_problems(actual, env)]
    if found or actual == want:
        return found
    return [
        (
            _family_rule(name),
            f"differs from the tenancy contract: {_differs(want, actual)}",
        )
    ]


def _object_findings(
    key: tuple[str, str, str],
    actual: Any,
    want: Any,
    env: str,
    node_cidrs: Sequence[str],
) -> list[tuple[str, str]]:
    kind, _namespace, name = key
    if kind == "NetworkPolicy":
        return _policy_findings(name, actual, want, env, node_cidrs)
    if actual == want:
        return []
    rule = KIND_RULES[kind]
    return [(rule, f"differs from the tenancy contract: {_differs(want, actual)}")]


def _missing_rule(key: tuple[str, str, str]) -> str:
    kind, _namespace, name = key
    return _family_rule(name) if kind == "NetworkPolicy" else KIND_RULES[kind]


def _index_render(
    ck: Collector, tenant: Tenant, objects: Sequence[Mapping[str, Any]]
) -> dict[tuple[str, str, str], dict[str, Any]]:
    """TN002: kinds, explicit namespaces and uniqueness of the rendered objects."""
    namespaces = {_env_ns(tenant.name, env) for env in ENVS}
    index: dict[tuple[str, str, str], dict[str, Any]] = {}
    for item in objects:
        key = _key(item)
        problem = ""
        if key[0] not in KINDS:
            problem = f"kind {key[0]} is not rendered by the tenancy chart"
        elif key[0] != "Namespace" and key[1] not in namespaces:
            problem = "namespaced object without an explicit tenant namespace"
        elif key in index:
            problem = "duplicate object"
        if problem:
            ck.add("TN002", tenant.file, _where(key), problem)
        else:
            index[key] = dict(item)
    return index


def check_render(
    ck: Collector,
    tenant: Tenant,
    objects: Sequence[Mapping[str, Any]],
    values: Mapping[str, Any],
) -> None:
    """Apply TN002-TN010 to the rendered objects of one tenant."""
    actual = _index_render(ck, tenant, objects)
    want = expected_objects(tenant.data, values)
    node_cidrs = _cidrs(values)
    for key in sorted(set(want) - set(actual)):
        ck.add(_missing_rule(key), tenant.file, _where(key), "is missing")
    for key in sorted(set(actual) - set(want)):
        message = "is not part of the tenancy contract"
        ck.add(KIND_RULES[key[0]], tenant.file, _where(key), message)
    for key in sorted(set(actual) & set(want)):
        env = "test" if (key[1] or key[2]) == f"{tenant.name}-test" else "prod"
        for rule, message in _object_findings(
            key, actual[key], want[key], env, node_cidrs
        ):
            ck.add(rule, tenant.file, _where(key), message)


def _namespace_pairs(
    ck: Collector, rendered: Sequence[tuple[Tenant, Sequence[Mapping[str, Any]]]]
) -> None:
    """TN003 (R8): no two namespaces share the (service, env) label pair."""
    seen: dict[tuple[Any, Any], str] = {}
    for tenant, objects in rendered:
        for item in objects:
            if item.get("kind") != "Namespace":
                continue
            labels = _dig(item, "metadata", "labels") or {}
            pair = (labels.get("vilna.io/service"), labels.get("vilna.io/env"))
            name = str(_dig(item, "metadata", "name"))
            if pair in seen:
                message = f"labels {pair} also select namespace {seen[pair]}"
                ck.add("TN003", tenant.file, f"Namespace/{name}", message)
            seen[pair] = name


def _parse_render(
    ck: Collector, tenant: Tenant, text: str
) -> list[dict[str, Any]] | None:
    yaml = _yaml()
    try:
        loaded = [item for item in yaml.safe_load_all(text) if item is not None]
    except yaml.YAMLError as exc:
        ck.add("TN014", tenant.file, "", f"cannot parse the render: {exc}")
        return None
    if not all(isinstance(item, dict) for item in loaded):
        ck.add("TN014", tenant.file, "", "every rendered document must be a mapping")
        return None
    return loaded


def _tenant_file(ck: Collector, tenant: Tenant) -> Path:
    return Path(tenant.file) if tenant.extra else ck.root / tenant.file


def _render_tenant(
    ck: Collector, tenant: Tenant, render: Render
) -> list[dict[str, Any]] | None:
    try:
        text = render(tenant.name, ck.root / TENANCY_DIR, _tenant_file(ck, tenant))
    except RenderError as exc:
        ck.add("TN014", tenant.file, "", f"helm template failed: {exc}")
        return None
    return _parse_render(ck, tenant, text)


# ------------------------------------------------------- chart and values


def _cidrs(values: Mapping[str, Any]) -> list[str]:
    """Return the ``cluster.nodeCidrs`` entries as strings (``[]`` when malformed)."""
    items = _dig(values, "cluster", "nodeCidrs")
    return [str(item) for item in items] if isinstance(items, list) else []


def _cidr_problems(values: Mapping[str, Any]) -> list[str]:
    items = _dig(values, "cluster", "nodeCidrs")
    if not isinstance(items, list):
        return ["cluster.nodeCidrs must be a list of IPv4 /32 addresses"]
    bad = [item for item in items if not _is_host_cidr(item)]
    return [f"nodeCidrs entry {item!r} is not an IPv4 /32" for item in bad]


def _is_host_cidr(item: Any) -> bool:
    try:
        net = ipaddress.ip_network(str(item), strict=True)
    except ValueError:
        return False
    return isinstance(item, str) and net.version == 4 and net.prefixlen == 32


def _chart_problems(chart: Any) -> list[str]:
    wanted = {"apiVersion": "v2", "name": CHART_NAME, "type": "application"}
    out = [
        f"{key} must be {want}"
        for key, want in wanted.items()
        if _dig(chart, key) != want
    ]
    if _dig(chart, "dependencies"):
        out.append("dependencies must be empty")
    return out


def _size_problems(values: Mapping[str, Any]) -> list[str]:
    sizes = values.get("sizes")
    if not isinstance(sizes, dict) or not sizes:
        return ["sizes must be a non-empty mapping"]
    out = []
    for name, size in sizes.items():
        for env in ENVS:
            if not (isinstance(_dig(size, env), dict) and set(size[env]) == SIZE_KEYS):
                out.append(f"sizes.{name}.{env} must have exactly {sorted(SIZE_KEYS)}")
    return out


def _check_values(ck: Collector, values: Mapping[str, Any]) -> bool:
    """TN007, TN008 and TN010 on values.yaml; True when the render is checkable."""
    if values.get("classes") != CLASSES:
        problem = _differs(CLASSES, values.get("classes"))
        message = f"classes differ from the reviewed table: {problem}"
        ck.add("TN007", VALUES_FILE, "classes", message)
    for message in _cidr_problems(values):
        ck.add("TN008", VALUES_FILE, "cluster.nodeCidrs", message)
    problems = _size_problems(values)
    for message in problems:
        ck.add("TN010", VALUES_FILE, "sizes", message)
    return not problems


def _read_file(ck: Collector, rel: str) -> Any:
    """Read a tenancy YAML file; TN002 when it is missing."""
    path = ck.root / rel
    if not path.is_file():
        ck.add("TN002", rel, "", "file is missing")
        return None
    return ck.read(path, rel)


def _load_values(ck: Collector) -> Mapping[str, Any] | None:
    """TN002 for Chart.yaml and values.yaml; return the values mapping."""
    chart = _read_file(ck, CHART_FILE)
    for message in _chart_problems(chart) if chart is not None else []:
        ck.add("TN002", CHART_FILE, "", message)
    values = _read_file(ck, VALUES_FILE)
    if values is not None and not isinstance(values, dict):
        ck.add("TN002", VALUES_FILE, "", "values.yaml must be a mapping")
        return None
    return values


def _size_names(values: Mapping[str, Any] | None) -> frozenset[str] | None:
    sizes = _dig(values, "sizes")
    return frozenset(sizes) if isinstance(sizes, dict) else None


# -------------------------------------------------- projects and ApplicationSet


def _project(name: str, description: str, spec: dict[str, Any]) -> dict[str, Any]:
    return {
        "apiVersion": ARGO_API,
        "kind": "AppProject",
        "metadata": {"name": name, "namespace": ARGOCD_NAMESPACE},
        "spec": {"description": description, **spec},
    }


def _destination(namespace: str) -> dict[str, str]:
    return {"server": IN_CLUSTER, "namespace": namespace}


def _service_project(name: str, namespace: str) -> dict[str, Any]:
    spec = {
        "sourceRepos": [TENANT_SOURCE.format(name=name)],
        "destinations": [_destination(namespace)],
        "clusterResourceWhitelist": [],
        "namespaceResourceBlacklist": BLACKLIST,
    }
    text = f"Workloads of service {name} in namespace {namespace}"
    return _project(namespace, text, spec)


def _kafka_project(name: str, project: str, namespace: str) -> dict[str, Any]:
    spec = {
        "sourceRepos": [TENANT_SOURCE.format(name=name)],
        "destinations": [_destination(namespace)],
        "clusterResourceWhitelist": [],
        "namespaceResourceWhitelist": KAFKA_WHITELIST,
    }
    text = f"Kafka provisioning objects of service {name} in namespace {namespace}"
    return _project(project, text, spec)


def tenant_projects(name: str, kafka: bool) -> dict[str, dict[str, Any]]:
    """Return the R9 AppProjects of one tenant keyed by project name."""
    found = {
        _env_ns(name, env): _service_project(name, _env_ns(name, env)) for env in ENVS
    }
    for env in ENVS if kafka else ():
        project = f"{_env_ns(name, env)}-kafka"
        namespace = "kafka" if env == "prod" else "kafka-test"
        found[project] = _kafka_project(name, project, namespace)
    return found


def tenancy_project(tenants: Sequence[Tenant]) -> dict[str, Any]:
    """Return the R10 AppProject ``platform-tenancy``."""
    namespaces = sorted(_env_ns(item.name, env) for item in tenants for env in ENVS)
    spec = {
        "sourceRepos": [CANONICAL_REPO],
        "destinations": [_destination(item) for item in namespaces],
        "clusterResourceWhitelist": [{"group": "", "kind": "Namespace"}],
        "namespaceResourceWhitelist": TENANCY_WHITELIST,
    }
    text = "Tenancy objects of catalog tenants (platform/tenancy)"
    return _project(TENANCY_PROJECT, text, spec)


def expected_appset() -> dict[str, Any]:
    """Return the R11 ApplicationSet ``tenancy``."""
    helm = {
        "releaseName": "tenancy-{{ .tenant.name }}",
        "valueFiles": ["values.yaml", "tenants/{{ .path.filename }}"],
    }
    source = {
        "repoURL": CANONICAL_REPO,
        "targetRevision": REVISION,
        "path": TENANCY_DIR,
        "helm": helm,
    }
    sync = {
        "automated": {"prune": True, "selfHeal": True},
        "syncOptions": ["ServerSideApply=true"],
    }
    template = {
        "metadata": {
            "name": "tenancy-{{ .tenant.name }}",
            "namespace": ARGOCD_NAMESPACE,
        },
        "spec": {
            "project": TENANCY_PROJECT,
            "source": source,
            "destination": _destination("{{ .tenant.name }}"),
            "syncPolicy": sync,
        },
    }
    git = {
        "repoURL": CANONICAL_REPO,
        "revision": REVISION,
        "files": [{"path": f"{TENANTS_DIR}/*.yaml"}],
    }
    return {
        "apiVersion": ARGO_API,
        "kind": "ApplicationSet",
        "metadata": {"name": TENANCY_APPSET, "namespace": ARGOCD_NAMESPACE},
        "spec": {
            "goTemplate": True,
            "goTemplateOptions": ["missingkey=error"],
            "generators": [{"git": git}],
            "syncPolicy": {"preserveResourcesOnDeletion": True},
            "template": template,
        },
    }


def _documents(ck: Collector, directory: str) -> list[tuple[str, dict[str, Any]]]:
    """Return ``(file, document)`` of every YAML document in ``directory``."""
    base = ck.root / directory
    found = []
    for path in sorted(base.glob("*.yaml")) if base.is_dir() else []:
        if path.name == "kustomization.yaml":
            continue
        display = f"{directory}/{path.name}"
        try:
            docs = list(_yaml().safe_load_all(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, _yaml().YAMLError) as exc:
            ck.add("TN014", display, "", f"cannot read YAML: {exc}")
            continue
        found += [(display, doc) for doc in docs if isinstance(doc, dict)]
    return found


def _listed(ck: Collector) -> list[Any]:
    rel = f"{PROJECTS_DIR}/kustomization.yaml"
    path = ck.root / rel
    resources = _dig(ck.read(path, rel), "resources") if path.is_file() else None
    return resources if isinstance(resources, list) else []


def _is_tenant_name(name: str) -> bool:
    return not (
        name in (ROOT_PROJECT, TENANCY_PROJECT) or name.startswith(ADDON_PREFIX)
    )


def _check_project(
    ck: Collector,
    name: str,
    doc: dict[str, Any],
    found: Mapping[str, Any],
    listed: list[Any],
) -> None:
    if name not in found:
        ck.add("TN011", PROJECTS_DIR, name, f"tenant project {name} is missing")
        return
    file, actual = found[name]
    if file.rsplit("/", 1)[-1] not in listed:
        ck.add("TN011", file, "", "project file is not listed in the kustomization")
    if actual != doc:
        ck.add("TN011", file, "", f"differs from R9: {_differs(doc, actual)}")


def _check_projects(ck: Collector, tenants: Sequence[Tenant]) -> None:
    """TN011: the tenant AppProjects equal the catalog expectation."""
    found = {
        str(_dig(doc, "metadata", "name")): (file, doc)
        for file, doc in _documents(ck, PROJECTS_DIR)
        if doc.get("kind") == "AppProject"
    }
    wanted: dict[str, dict[str, Any]] = {}
    for tenant in tenants:
        wanted.update(tenant_projects(tenant.name, tenant.data["kafka"]))
    listed = _listed(ck)
    for name, doc in sorted(wanted.items()):
        _check_project(ck, name, doc, found, listed)
    for name, (file, _doc) in sorted(found.items()):
        if _is_tenant_name(name) and name not in wanted:
            ck.add(
                "TN011",
                file,
                "metadata.name",
                f"{name} is not a catalog tenant project",
            )


def _check_tenancy_project(ck: Collector, tenants: Sequence[Tenant]) -> None:
    """TN012: ``platform-tenancy`` equals the R10 expectation."""
    docs = [doc for _file, doc in _documents(ck, PROJECTS_DIR)]
    names = [_dig(doc, "metadata", "name") for doc in docs]
    file = f"{PROJECTS_DIR}/{TENANCY_PROJECT}.yaml"
    if TENANCY_PROJECT not in names:
        ck.add(
            "TN012",
            PROJECTS_DIR,
            TENANCY_PROJECT,
            "AppProject platform-tenancy is missing",
        )
        return
    actual = docs[names.index(TENANCY_PROJECT)]
    problem = _differs(tenancy_project(tenants), actual)
    if problem:
        ck.add("TN012", file, "", f"differs from R10: {problem}")


def _check_appset(ck: Collector) -> None:
    """TN013: ApplicationSet ``tenancy`` equals the R11 shape."""
    found = [
        (file, doc)
        for file, doc in _documents(ck, APPSETS_DIR)
        if doc.get("kind") == "ApplicationSet"
        and _dig(doc, "metadata", "name") == TENANCY_APPSET
    ]
    if not found:
        ck.add(
            "TN013", APPSETS_DIR, TENANCY_APPSET, "ApplicationSet tenancy is missing"
        )
        return
    file, doc = found[0]
    problem = _differs(expected_appset(), doc)
    if problem:
        ck.add("TN013", file, "", f"differs from R11: {problem}")


# ----------------------------------------------------------------------- check


def _render_all(
    ck: Collector,
    tenants: Sequence[Tenant],
    values: Mapping[str, Any] | None,
    render: Render,
) -> list[tuple[Tenant, list[dict[str, Any]]]]:
    """Render and check every tenant when values.yaml is usable."""
    if values is None or not _check_values(ck, values):
        return []
    rendered = []
    for tenant in tenants:
        objects = _render_tenant(ck, tenant, render)
        if objects is not None:
            check_render(ck, tenant, objects, values)
            rendered.append((tenant, objects))
    return rendered


def run_check(root: Path, render: Render, extras: Sequence[Path] = ()) -> list[Finding]:
    """Run TN001-TN014 for the tree at ``root`` and the extra catalogs."""
    ck = Collector(root)
    values = _load_values(ck)
    tenants = _load_catalog(ck, _size_names(values), extras)
    _namespace_pairs(ck, _render_all(ck, tenants, values, render))
    real = [item for item in tenants if not item.extra]
    _check_projects(ck, real)
    _check_tenancy_project(ck, real)
    _check_appset(ck)
    return list(dict.fromkeys(ck.findings))


def helm_render(helm: str, runner: Runner, home: str) -> Render:
    """Return a render function that runs ``helm template`` through ``runner``."""
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": home,
        "HELM_CACHE_HOME": home,
        "HELM_CONFIG_HOME": home,
        "HELM_DATA_HOME": home,
    }

    def render(name: str, chart: Path, tenant_file: Path) -> str:
        argv = [helm, "template", f"tenancy-{name}", str(chart)]
        argv += ["-f", str(chart / "values.yaml"), "-f", str(tenant_file)]
        try:
            result = runner(
                argv,
                capture_output=True,
                text=True,
                check=False,
                timeout=HELM_TIMEOUT_SECONDS,
                env=env,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ToolError(f"cannot run {helm}: {exc}") from exc
        if result.returncode != 0:
            tail = "\n".join(result.stderr.strip().splitlines()[-5:])
            raise RenderError(tail)
        return str(result.stdout)

    return render


# -------------------------------------------------------------------- projects


def _dump(data: Mapping[Any, Any]) -> str:
    yaml = _yaml()

    class _IndentDumper(yaml.SafeDumper):
        def increase_indent(self, flow: bool = False, indentless: bool = False) -> Any:
            return super().increase_indent(flow, False)

    return str(
        yaml.dump(
            dict(data),
            Dumper=_IndentDumper,
            sort_keys=False,
            default_flow_style=False,
            width=1000,
        )
    )


def _header(name: str) -> str:
    if name == TENANCY_PROJECT:
        return (
            "# Project of the tenancy Applications (ApplicationSet tenancy). It writes "
            "only\n"
            "# Namespace (cluster-scoped), NetworkPolicy, ResourceQuota and "
            "LimitRange, and\n"
            "# only in the namespaces of catalog tenants (platform/tenancy/tenants).\n"
        )
    return ""


def _tenant_header(tenant: str, project: str, kafka: bool) -> str:
    if kafka:
        return (
            f"# Kafka provisioning project of tenant {tenant} ({project}). It writes "
            "only Job,\n"
            "# ConfigMap and SealedSecret objects in its Kafka namespace; nothing "
            "else.\n"
        )
    return (
        f"# Service project of tenant {tenant} ({project}). Workloads only: the "
        "project cannot\n"
        "# write Argo CD objects, NetworkPolicy, ResourceQuota or LimitRange, or "
        "any\n"
        "# cluster-scoped kind.\n"
    )


def generated_files(root: Path, tenants: Sequence[Tenant]) -> dict[str, str]:
    """Return the project files and kustomization derived from the catalog."""
    files = {
        f"{PROJECTS_DIR}/{TENANCY_PROJECT}.yaml": _header(TENANCY_PROJECT)
        + _dump(tenancy_project(tenants))
    }
    listed = [f"{TENANCY_PROJECT}.yaml"]
    for tenant in sorted(tenants, key=lambda item: item.name):
        for name, doc in tenant_projects(tenant.name, tenant.data["kafka"]).items():
            header = _tenant_header(tenant.name, name, name.endswith("-kafka"))
            files[f"{PROJECTS_DIR}/{name}.yaml"] = header + _dump(doc)
            listed.append(f"{name}.yaml")
    rel = f"{PROJECTS_DIR}/kustomization.yaml"
    existing = _dig(
        _yaml().safe_load((root / rel).read_text(encoding="utf-8")), "resources"
    )
    existing = existing if isinstance(existing, list) else []
    kept = [
        item
        for item in existing
        if item == "platform-root.yaml" or str(item).startswith(ADDON_PREFIX)
    ]
    kustomization = {
        "apiVersion": "kustomize.config.k8s.io/v1beta1",
        "kind": "Kustomization",
        "resources": [*kept, *listed],
    }
    files[rel] = _dump(kustomization)
    return files


def _write_files(root: Path, files: Mapping[str, str]) -> int:
    """Write changed files; return how many changed."""
    changed = 0
    for rel, text in sorted(files.items()):
        path = root / rel
        if path.is_file() and path.read_text(encoding="utf-8") == text:
            continue
        path.write_text(text, encoding="utf-8")
        print(f"wrote {rel}", flush=True)
        changed += 1
    return changed


# ----------------------------------------------------------------------- CLI


def _emit(findings: Sequence[Finding]) -> int:
    for item in findings:
        print(item.render(), file=sys.stderr)
    return 1 if findings else 0


def _cmd_check(args: argparse.Namespace, deps: Deps) -> int:
    if not Path(args.helm).is_file():
        raise UsageError(f"--helm {args.helm} is not a file")
    extras = [Path(item) for item in args.catalog_extra]
    for extra in extras:
        if not extra.is_dir():
            raise UsageError(f"--catalog-extra {extra} is not a directory")
    with tempfile.TemporaryDirectory(prefix="platform-tenancy-") as home:
        render = helm_render(args.helm, deps.runner, home)
        return _emit(run_check(Path(args.root), render, extras))


def _cmd_projects(args: argparse.Namespace, deps: Deps) -> int:
    root = Path(args.root)
    ck = Collector(root)
    values = _load_values(ck)
    if values is None:
        return _emit(ck.findings)
    tenants = _load_catalog(ck, _size_names(values), ())
    if ck.findings:
        return _emit(list(dict.fromkeys(ck.findings)))
    files = generated_files(root, tenants)
    if args.write:
        _write_files(root, files)
        return 0
    for rel, text in sorted(files.items()):
        print(f"# --- {rel}\n{text}", end="")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="platform_tenancy")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check")
    check.add_argument("--helm", required=True)
    check.add_argument("--root", default=str(DEFAULT_ROOT))
    check.add_argument("--catalog-extra", action="append", default=[])
    projects = sub.add_parser("projects")
    projects.add_argument("--write", action="store_true")
    projects.add_argument("--root", default=str(DEFAULT_ROOT))
    return parser


_COMMANDS: dict[str, Callable[[argparse.Namespace, Deps], int]] = {
    "check": _cmd_check,
    "projects": _cmd_projects,
}


def main(argv: Sequence[str] | None = None, deps: Deps | None = None) -> int:
    """Run the CLI; side effects are injectable for tests."""
    args = _build_parser().parse_args(argv)
    try:
        return _COMMANDS[args.command](args, deps or Deps())
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
