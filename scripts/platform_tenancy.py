#!/usr/bin/env python3
"""Check and generate the namespace and tenancy templates under platform/tenancy.

``check`` validates the tenant catalog, the rendered chart, the tenant AppProjects
and the ``tenancy`` ApplicationSet (rules TN001-TN017). ``projects`` prints or
writes the AppProjects and kustomization entries derived from the catalog.
Helm is called through an injected runner; PyYAML is imported lazily.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import ipaddress
import json
import os
import re
import shutil
import signal
import ssl
import subprocess  # nosec B404
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

import platform_services as ps
import platform_tree as pt

CANONICAL_REPO = "https://github.com/VilnaCRM-Org/bootstrap-infrastructure.git"
REVISION = pt.REVISION
IN_CLUSTER = "https://kubernetes.default.svc"
ARGOCD_NAMESPACE = "argocd"
TENANCY_DIR = "platform/tenancy"
TENANTS_DIR = f"{TENANCY_DIR}/tenants"
TEMPLATES_DIR = f"{TENANCY_DIR}/templates"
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
CHECK_SECONDS = 300
RUN_LABEL = pt.E2E_LABEL
ADMISSION_NAMESPACE = "website-test"
MAX_NAME = 45
MAX_PORTS = 4
CONTROL_PORT = 8081
# Where the gateway reaches the services; each admits it with its own ingress policy.
SERVICE_PORT = 8080
GATEWAY_NAME = ps.GATEWAY_NAME
GATEWAY_CONTROL = "ingress-gateway-control"
GATEWAY_CHECK = "ingress-gateway-check"
GATEWAY_SERVICES = "egress-services"
# The policies that may open CONTROL_PORT; the second one only for the metrics.
CONTROL_POLICIES = (GATEWAY_CONTROL, "ingress-observability")
ARGO_API = "argoproj.io/v1alpha1"
POLICY_API = "networking.k8s.io/v1"
RBAC_GROUP = "rbac.authorization.k8s.io"
EDGE_BINDING = "edge-traefik"
NAME_LABEL = "kubernetes.io/metadata.name"
SYNC_OPTIONS = "argocd.argoproj.io/sync-options"
SYNC_VALUE = "Prune=false,Delete=false"
CHART_NAME = "vilna-tenancy"
KINDS = (
    "Namespace",
    "NetworkPolicy",
    "ResourceQuota",
    "LimitRange",
    "RoleBinding",
    "Middleware",
    "ConfigMap",
)
# The stores whose public certificate a service gets as the ConfigMap `<store>-ca`.
AUTHORITIES = ("databases", "kafka", "valkey")
CERTIFICATES = re.compile(
    r"(-----BEGIN CERTIFICATE-----\n([A-Za-z0-9+/=]{1,64}\n)+"
    r"-----END CERTIFICATE-----\n)+"
)
ENVS = ("prod", "test")
INGRESS_FROM = ("edge", GATEWAY_NAME)
# `logs` holds the one log store of a cluster (owner decision of 2026-12-26).
SHARED_NAMESPACES = frozenset(
    {"databases", "edge", "observability", "logs", "kube-system"}
)
PEER_KEYS = frozenset({"podSelector", "namespaceSelector", "ipBlock"})
TENANT_KEYS = frozenset(
    {"name", "team", "ingress", "scrapePorts", "egress", "kafka", "gateway", "size"}
)
# Optional: which environments have the synthetic load of a canary (S9.9).
LOAD_KEY = "syntheticLoad"
# Optional in it: the same load all the time, by a CronJob. Only test may have it, so
# there is no such key for prod.
CONTINUOUS_KEY = "continuousTest"
LOAD_LABEL = "vilna.io/egress-synthetic-load"
# Optional: which environments have the routes of the shadow canary (S37.7).
SHADOW_KEY = "shadow"
GUARD_ADDRESS = "http://shadow-guard.edge.svc.cluster.local:8000"
GUARD_HEADERS = {"shadow": "X-Vilna-Shadow", "synthetic": "X-Vilna-Synthetic"}
LOAD_PORT = 8001
# Every pod except those of the synthetic load.
NOT_LOAD = {"matchExpressions": [{"key": LOAD_LABEL, "operator": "DoesNotExist"}]}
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
        "storage",
        "pvcs",
        "ephemeral",
        "ephemeralLimit",
        "configmaps",
        "secrets",
        "services",
        "jobs",
        "defaultEphemeral",
        "defaultEphemeralLimit",
        "maxEphemeral",
    }
)
RESERVED_NAMES = frozenset(
    {
        "argocd",
        *pt.ROLLOUTS_SERVICES,
        "cosign-system",
        "cert-manager",
        "sealed-secrets",
        "policy-controller",
        "replicator",
        "system-upgrade",
        "kube-system",
        "kube-public",
        "kube-node-lease",
        "default",
        "local-path-storage",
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
        "mail",
        "mail-test",
        "logs",
        "tenancy-open",
    }
)
LINK_LOCAL = ipaddress.ip_network("169.254.0.0/16")
# TN002 allow-list: the only words, root-context keys and variables a template
# action may use. Anything else (index on the root, dig, get, pluck, tpl, lookup,
# required, date, now, rand*, .Capabilities, .Files, .Template ...) is rejected.
ALLOWED_TEMPLATE_WORDS = frozenset(
    {
        "define", "if", "else", "end", "range", "with", "template", "include",
        "toYaml", "nindent", "indent", "quote", "default", "eq", "ne", "and",
        "or", "not", "printf", "list", "dict", "hasKey", "empty", "trimSuffix",
        "index", "true", "false", "nil",
    }
)  # fmt: skip
ROOT_CONTEXT_KEYS = frozenset(
    {
        "APIVersions", "KubeVersion", "HelmVersion", "Capabilities", "Files",
        "Template", "Release", "Chart", "Subcharts",
    }
)  # fmt: skip
# The only entries platform/tenancy may hold; crds/, charts/ and the rest would be
# rendered or vendored by Argo CD without going through the template allow-list.
CHART_ENTRIES = frozenset(
    {"Chart.yaml", "values.yaml", "templates", "tenants", ".helmignore"}
)
# The only files templates/ may hold. Helm parses every template into one set and
# renders each file by its template name, so a define named like another file would
# replace it. Adding a file means changing this reviewed constant.
TEMPLATE_FILES = frozenset(
    {
        "_helpers.tpl", "namespaces.yaml", "networkpolicies.yaml",
        "resourcequotas.yaml", "edge-access.yaml", "limitranges.yaml",
        "shadow.yaml",
        "authorities.yaml",
    }
)  # fmt: skip
TEMPLATE_NAME = re.compile(r"vilna-tenancy\.[A-Za-z][A-Za-z0-9.-]*")
PROBE_API_VERSIONS = (
    "argoproj.io/v1alpha1",
    "bitnami.com/v1alpha1",
    "monitoring.coreos.com/v1",
    "kafka.strimzi.io/v1beta2",
    "cert-manager.io/v1",
    "gateway.networking.k8s.io/v1",
    "policy/v1",
)
KUBE_TAG = r"v(\d+\.\d+\.\d+)-k3s\d+"
ACTION = re.compile(r"\{\{.*?\}\}", re.DOTALL)
ACTION_EDGE = re.compile(r"^\{\{-?\s*|\s*-?\}\}$")
ACTION_COMMENT = re.compile(r"/\*.*\*/", re.DOTALL)
ACTION_TOKEN = re.compile(
    r"""(?P<str>"(?:\\.|[^"\\])*"|`[^`]*`)
    |(?P<var>\$[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)
    |(?P<root>\$(?:\.[A-Za-z_]\w*)*)
    |(?P<field>\.[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)
    |(?P<dot>\.)
    |(?P<num>\d+)
    |(?P<ident>[A-Za-z_]\w*)
    |(?P<punct>[()|,]|:?=)
    |(?P<space>\s+)
    |(?P<bad>.)""",
    re.VERBOSE | re.DOTALL,
)
# The reviewed egress class table; values.yaml `classes` must equal it (TN007).
CLASSES: dict[str, dict[str, Any]] = {
    "observability": {
        "namespace": "observability",
        "shared": True,
        "ports": [8428, 9428],
    },
    "flags": {"namespace": "flags", "ports": [1031]},
    "kafka": {"namespace": "kafka", "ports": [9093]},
    "valkey": {"namespace": "valkey", "ports": [6379, 26379]},
    "valkey-history": {"namespace": "valkey", "ports": [6379, 16379]},
    "databases": {"namespace": "databases", "shared": True, "ports": [5432]},
    "mail": {"namespace": "mail", "ports": [1025, 8025]},
    "logs": {"namespace": "logs", "shared": True, "ports": [9428]},
    "gateway-control": {"namespace": GATEWAY_NAME, "ports": [CONTROL_PORT]},
    "gateway-check": {"namespace": GATEWAY_NAME, "ports": [SERVICE_PORT]},
    "external": {
        "ports": [443, 587],
        "except": [
            "10.0.0.0/8",
            "172.16.0.0/12",
            "192.168.0.0/16",
            "169.254.0.0/16",
            "100.64.0.0/10",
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
# Traefik can read every Secret of a namespace that the edge serves, so none may be
# stored there (ADR-52, owner decision of 2026-12-22). Many kinds create a Secret, so
# these projects list what they may write: the kinds of the chart vilna-service, and
# the AnalysisTemplates of its Rollout.
EDGE_WHITELIST = [
    {"group": "", "kind": "ConfigMap"},
    {"group": "", "kind": "Service"},
    {"group": "", "kind": "ServiceAccount"},
    {"group": "argoproj.io", "kind": "AnalysisTemplate"},
    {"group": "argoproj.io", "kind": "Rollout"},
    {"group": "autoscaling", "kind": "HorizontalPodAutoscaler"},
    {"group": "gateway.networking.k8s.io", "kind": "HTTPRoute"},
    {"group": "policy", "kind": "PodDisruptionBudget"},
]
# Only the test project of a tenant with ``continuousTest`` gets it. The admission
# policy vilna-tenancy-load-cronjobs admits the synthetic load and one of user-service.
CRONJOB = {"group": "batch", "kind": "CronJob"}
# More kinds for the gateway: the Jobs of its migration and bootstrap, and its metrics
# and alerts. None of them creates a Secret (ED009). Its Roles belong to the platform
# (platform/addons/api-gateway-access).
GATEWAY_KINDS = [
    {"group": "batch", "kind": "Job"},
    {"group": "monitoring.coreos.com", "kind": "PrometheusRule"},
    {"group": "monitoring.coreos.com", "kind": "ServiceMonitor"},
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
    {"group": RBAC_GROUP, "kind": "RoleBinding"},
    {"group": "", "kind": "ConfigMap"},
]
# Only while a tenant has ``shadow``. No service project may write it: Traefik reads it.
MIDDLEWARE = {"group": "traefik.io", "kind": "Middleware"}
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
    "RoleBinding": "TN006",
    "Middleware": "TN006",
    "ConfigMap": "TN017",
}


class UsageError(Exception):
    """Usage or input error (exit code 2)."""


class ToolError(Exception):
    """Helm could not be run (exit code 3)."""


E2EError = pt.E2EError


class CapabilityRenderError(Exception):
    """The helm render changes with the advertised cluster API versions."""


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
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic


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
        for index, (left, right) in enumerate(zip(want, got, strict=True)):
            out += _diff(left, right, f"{path}[{index}]")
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
    )
    return [(path, message) for bad, message in checks if bad]


def _control_port_problems(tenant: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Only the gateway may open 8081, and only for its metrics (`iam-control`)."""
    out = []
    checks = (
        ("tenant.ingress.ports", _dig(tenant, "ingress", "ports"), False),
        ("tenant.scrapePorts", tenant.get("scrapePorts"), tenant.get("gateway")),
    )
    for path, ports, allowed in checks:
        if isinstance(ports, list) and CONTROL_PORT in ports and allowed is not True:
            message = f"port {CONTROL_PORT} is reserved for the control rule"
            out.append((path, message))
    return out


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


def _load_problems(tenant: Mapping[str, Any]) -> list[tuple[str, str]]:
    load = tenant.get(LOAD_KEY, dict.fromkeys(ENVS, False))
    if not (isinstance(load, dict) and set(load) - {CONTINUOUS_KEY} == set(ENVS)):
        message = f"must have prod and test, and optionally {CONTINUOUS_KEY}"
        return [(f"tenant.{LOAD_KEY}", message)]
    if not all(isinstance(value, bool) for value in load.values()):
        return [(f"tenant.{LOAD_KEY}", "every value must be a boolean")]
    if any(load.values()) and _dig(tenant, "ingress", "from") != "edge":
        return [(f"tenant.{LOAD_KEY}", "needs ingress.from edge")]
    if load.get(CONTINUOUS_KEY) and not load["test"]:
        return [(f"tenant.{LOAD_KEY}.{CONTINUOUS_KEY}", "needs test: true")]
    return []


def _shadow_problems(tenant: Mapping[str, Any]) -> list[tuple[str, str]]:
    shadow = tenant.get(SHADOW_KEY, dict.fromkeys(ENVS, False))
    if not (isinstance(shadow, dict) and set(shadow) == set(ENVS)):
        return [(f"tenant.{SHADOW_KEY}", "must have prod and test")]
    if not all(isinstance(value, bool) for value in shadow.values()):
        return [(f"tenant.{SHADOW_KEY}", "every value must be a boolean")]
    if any(shadow.values()) and _dig(tenant, "ingress", "from") != "edge":
        return [(f"tenant.{SHADOW_KEY}", "needs ingress.from edge")]
    return []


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
    if set(tenant) - {LOAD_KEY, SHADOW_KEY, "deploy"} != TENANT_KEYS:
        optional = f"deploy, {LOAD_KEY} and {SHADOW_KEY}"
        keys = f"{sorted(TENANT_KEYS)}, and optionally {optional}"
        out.append(("tenant", f"keys must be exactly {keys}"))
    out += _name_problems(stem, tenant.get("name"), reserved)
    out += _team_problems(tenant.get("team"))
    out += _ingress_problems(tenant)
    out += _port_problems("tenant.scrapePorts", tenant.get("scrapePorts"), 0)
    out += _control_port_problems(tenant)
    out += _egress_problems(tenant.get("egress"))
    out += _load_problems(tenant) + _shadow_problems(tenant)
    return out + _flag_problems(tenant, sizes) + ps.deploy_problems(tenant)


def _reserved(root: Path) -> frozenset[str]:
    base = root / ADDONS_DIR
    dirs = (
        {item.name for item in base.iterdir() if item.is_dir()}
        if base.is_dir()
        else set()
    )
    return RESERVED_NAMES | dirs


def _regular(path: Path) -> bool:
    return path.is_file() and not path.is_symlink()


def _catalog_files(directory: Path) -> list[Path]:
    """Regular top-level ``*.yaml`` files of a catalog directory."""
    found = directory.glob("*.yaml") if directory.is_dir() else ()
    return sorted(item for item in found if _regular(item))


def _irregular(ck: Collector, directory: Path) -> None:
    """TN001: every entry of the real catalog is a regular top-level ``*.yaml``."""
    entries = sorted(directory.iterdir()) if directory.is_dir() else []
    for item in entries:
        if not (_regular(item) and item.suffix == ".yaml"):
            display = str(item.relative_to(ck.root))
            message = "catalog entries must be regular top-level *.yaml files"
            ck.add("TN001", display, "", message)


def _catalog_entry(
    ck: Collector,
    path: Path,
    display: str,
    reserved: frozenset[str],
    sizes: Any,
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
    ck: Collector,
    sizes: frozenset[str] | None,
    extras: Sequence[Path],
) -> list[Tenant]:
    """Read the real catalog and the extra fixture catalogs; TN001."""
    reserved = _reserved(ck.root)
    _irregular(ck, ck.root / TENANTS_DIR)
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


def _has_load(tenant: Mapping[str, Any], env: str) -> bool:
    return bool(_dig(tenant, LOAD_KEY, env))


def _base_policies(namespace: str, load: bool) -> list[dict[str, Any]]:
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
                NOT_LOAD if load else {},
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
    """Who may come in, and for the gateway also its way to the services."""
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
        if env == "test":
            labels = {"matchLabels": {"vilna.io/egress-gateway-check": "true"}}
            peer = {"namespaceSelector": selector, "podSelector": labels}
            out.append(_ingress_policy(GATEWAY_CHECK, namespace, peer, [SERVICE_PORT]))
        to_services = {
            "to": [{"namespaceSelector": selector}],
            "ports": _ports([SERVICE_PORT]),
        }
        # The load pods reach only DNS and Traefik, as with allow-same-namespace.
        pods = NOT_LOAD if _has_load(tenant, env) else {}
        spec = _spec(pods, ["Egress"], egress=[to_services])
        out.append(_policy(GATEWAY_SERVICES, namespace, spec))
    return out


def _edge_bindings(tenant: Mapping[str, Any], env: str) -> list[dict[str, Any]]:
    """The read access of the edge's Traefik in a namespace that the edge serves.

    The edge add-on creates the ClusterRole only for its own environment, so the
    binding of the other environment grants nothing in that cluster.
    """
    if tenant["ingress"]["from"] != "edge":
        return []
    namespace = _env_ns(tenant["name"], env)
    role = {
        "apiGroup": RBAC_GROUP,
        "kind": "ClusterRole",
        "name": f"{EDGE_BINDING}-{env}",
    }
    subject = {"kind": "ServiceAccount", "name": "traefik", "namespace": "edge"}
    return [
        {
            "apiVersion": f"{RBAC_GROUP}/v1",
            "kind": "RoleBinding",
            "metadata": {"name": EDGE_BINDING, "namespace": namespace},
            "roleRef": role,
            "subjects": [subject],
        }
    ]


def _authority_objects(
    tenant: Mapping[str, Any], values: Mapping[str, Any], env: str
) -> list[dict[str, Any]]:
    """The public certificates of the stores that the egress of the tenant reaches."""
    stores = {CLASSES[name].get("namespace") for name in tenant["egress"]}
    namespace = _env_ns(tenant["name"], env)
    return [
        {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {"name": f"{store}-ca", "namespace": namespace},
            "data": {"ca.crt": certificate},
        }
        for store in AUTHORITIES
        if store in stores and (certificate := _dig(values, "authorities", store, env))
    ]


def _authority_problem(values: Mapping[str, Any]) -> str:
    """TN017: only public certificates, for the known stores and environments."""
    want = {store: dict.fromkeys(sorted(ENVS), "") for store in AUTHORITIES}
    problem = _differs(want, _pem_removed(values.get("authorities")))
    # Never print a value: it could be a private key that somebody put here.
    where = problem.split(":")[0]
    return f"{where} is not a public CA certificate of a known store" if problem else ""


def _pem_removed(node: Any) -> Any:
    """Return ``node`` with an empty text in place of public certificates."""
    if isinstance(node, dict):
        return {key: _pem_removed(value) for key, value in node.items()}
    return "" if isinstance(node, str) and _is_certificate(node) else node


def _is_certificate(text: str) -> bool:
    """Every block is an authority: no key and no server certificate."""
    if not CERTIFICATES.fullmatch(text):
        return False
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    try:
        context.load_verify_locations(cadata=text)
    except ssl.SSLError:
        return False
    # Compare the bytes: OpenSSL ignores what follows a certificate inside its block.
    blocks = re.findall(r"CERTIFICATE-----\n([^-]+)", text)
    given = sorted(base64.b64decode(block) for block in blocks)
    return given == sorted(context.get_ca_certs(binary_form=True))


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


def _load_policies(tenant: Mapping[str, Any], env: str) -> list[dict[str, Any]]:
    """The way of the load pods to their own entry point of the edge (S9.9)."""
    if not _has_load(tenant, env):
        return []
    traefik = {"matchLabels": {"app.kubernetes.io/name": "traefik"}}
    rule = {
        "to": [{**_peer("edge"), "podSelector": traefik}],
        "ports": _ports([LOAD_PORT]),
    }
    spec = _spec({"matchLabels": {LOAD_LABEL: "true"}}, ["Egress"], egress=[rule])
    return [_policy("egress-synthetic-load", _env_ns(tenant["name"], env), spec)]


def _guards(tenant: Mapping[str, Any], env: str) -> list[dict[str, Any]]:
    """The question to the token guard of the edge, one per class of token (S37.5)."""
    if not _dig(tenant, SHADOW_KEY, env):
        return []
    return [
        {
            "apiVersion": "traefik.io/v1alpha1",
            "kind": "Middleware",
            "metadata": {
                "name": f"{name}-guard",
                "namespace": _env_ns(tenant["name"], env),
            },
            "spec": {
                "forwardAuth": {
                    "address": f"{GUARD_ADDRESS}/{name}",
                    "authRequestHeaders": [header],
                    "trustForwardHeader": False,
                    "maxResponseBodySize": 1024,
                }
            },
        }
        for name, header in GUARD_HEADERS.items()
    ]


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


# D3 of issue 753: a test namespace admits only vilna-test pods; a prod namespace
# refuses the platform and system classes. An unclassed pod has PriorityClass "".
# The prod list is a deny-list: TN010 (_check_priority_deny) keeps it complete for
# the classes of the argocd add-on file only. A class shipped by another add-on
# must be added here in the same reviewed change.
DENY_PRIORITY: dict[str, tuple[str, str, list[str]]] = {
    "test": ("deny-other-priority", "NotIn", ["vilna-test"]),
    "prod": (
        "deny-platform-priority",
        "In",
        ["vilna-platform", "system-cluster-critical", "system-node-critical"],
    ),
}


def _quota_objects(namespace: str, size: Mapping[str, Any], env: str) -> list[Any]:
    hard = {
        "requests.cpu": str(size["cpu"]),
        "requests.memory": str(size["memory"]),
        "limits.memory": str(size["memoryLimit"]),
        "requests.storage": str(size["storage"]),
        "persistentvolumeclaims": str(size["pvcs"]),
        "requests.ephemeral-storage": str(size["ephemeral"]),
        "limits.ephemeral-storage": str(size["ephemeralLimit"]),
        "count/configmaps": str(size["configmaps"]),
        "count/secrets": str(size["secrets"]),
        "count/services": str(size["services"]),
        "count/jobs.batch": str(size["jobs"]),
        "pods": str(size["pods"]),
        "services.loadbalancers": "0",
        "services.nodeports": "0",
    }
    meta = {"namespace": namespace}
    out = [_object("ResourceQuota", "tenancy", meta, {"hard": hard})]
    name, operator, values = DENY_PRIORITY[env]
    scope = {"scopeName": "PriorityClass", "operator": operator, "values": values}
    spec = {"hard": {"pods": "0"}, "scopeSelector": {"matchExpressions": [scope]}}
    out.append(_object("ResourceQuota", name, meta, spec))
    return out


def _limit_object(namespace: str, size: Mapping[str, Any]) -> dict[str, Any]:
    limit = {
        "type": "Container",
        "defaultRequest": {
            "cpu": str(size["defaultCpu"]),
            "memory": str(size["defaultMemory"]),
            "ephemeral-storage": str(size["defaultEphemeral"]),
        },
        "default": {
            "memory": str(size["defaultMemoryLimit"]),
            "ephemeral-storage": str(size["defaultEphemeralLimit"]),
        },
        "max": {
            "memory": str(size["maxMemory"]),
            "ephemeral-storage": str(size["maxEphemeral"]),
        },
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
        found += _base_policies(namespace, _has_load(tenant, env))
        found += _ingress_policies(tenant, env) + _load_policies(tenant, env)
        found += _edge_bindings(tenant, env) + _guards(tenant, env)
        found += _authority_objects(tenant, values, env)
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
    if not (isinstance(peer, dict) and PEER_KEYS.intersection(peer)):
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
        if name not in CONTROL_POLICIES and CONTROL_PORT in ports:
            out.append(
                f"port {CONTROL_PORT} is only for {' and '.join(CONTROL_POLICIES)}"
            )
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
        if key[0] == "NetworkPolicy":
            for problem in _destination_problems(actual[key]):
                ck.add("TN008", tenant.file, _where(key), problem)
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
    except CapabilityRenderError as exc:
        ck.add("TN002", TEMPLATES_DIR, "", str(exc))
        return None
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


def _priority_values(ck: Collector) -> dict[str, Any] | None:
    """Name to value of every PriorityClass of the add-on; TN010 when it is absent."""
    path = ck.root / pt.PRIORITY_FILE
    if not path.is_file():
        ck.add("TN010", pt.PRIORITY_FILE, "", "file is missing")
        return None
    yaml = _yaml()
    try:
        docs = list(yaml.safe_load_all(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        ck.add("TN014", pt.PRIORITY_FILE, "", f"cannot read YAML: {exc}")
        return None
    return {
        str(pt._dig(doc, "metadata", "name")): doc.get("value")
        for doc in docs
        if isinstance(doc, dict)
    }


def _check_priority_deny(ck: Collector) -> None:
    """TN010: no class above ``vilna-prod`` may escape the prod deny-list."""
    values = _priority_values(ck) or {}
    prod = values.get("vilna-prod")
    if not isinstance(prod, int):
        return
    denied = DENY_PRIORITY["prod"][2]
    for name, value in values.items():
        if isinstance(value, int) and value > prod and name not in denied:
            message = (
                f"PriorityClass {name} (value {value}) is above vilna-prod "
                f"({prod}) but not in the prod quota {DENY_PRIORITY['prod'][0]}"
            )
            ck.add("TN010", pt.PRIORITY_FILE, name, message)


def _check_values(ck: Collector, values: Mapping[str, Any]) -> bool:
    """TN007, TN008 and TN010 on values.yaml; True when the render is checkable."""
    if values.get("classes") != CLASSES:
        problem = _differs(CLASSES, values.get("classes"))
        message = f"classes differ from the reviewed table: {problem}"
        ck.add("TN007", VALUES_FILE, "classes", message)
    for message in _cidr_problems(values):
        ck.add("TN008", VALUES_FILE, "cluster.nodeCidrs", message)
    if shape := _authority_problem(values):
        ck.add("TN017", VALUES_FILE, "authorities", shape)
    problems = _size_problems(values)
    for message in problems:
        ck.add("TN010", VALUES_FILE, "sizes", message)
    _check_priority_deny(ck)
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


def _path_ok(parts: list[str]) -> bool:
    """No segment of a field or variable path may name a root-context key."""
    return not ROOT_CONTEXT_KEYS.intersection(parts)


def _field_ok(text: str) -> bool:
    parts = text.split(".")[1:]
    values = parts[:1] == ["Values"]
    return text == ".Release.Name" or _path_ok(parts[1:] if values else parts)


def _word_ok(kind: str, text: str, declared: set[str]) -> bool:
    """Whether one token is inside the TN002 allow-list."""
    parts = text.split(".")
    checks = {
        "str": lambda: text[1:-1] not in ROOT_CONTEXT_KEYS,
        "ident": lambda: text in ALLOWED_TEMPLATE_WORDS,
        "var": lambda: parts[0] in declared and _path_ok(parts[1:]),
        "root": lambda: parts[1:2] == ["Values"] and _path_ok(parts[2:]),
        "field": lambda: _field_ok(text),
        "bad": lambda: False,
    }
    return checks.get(kind, lambda: True)()


def _dot_allowed(tokens: list[tuple[str, str]], index: int, safe: bool) -> bool:
    """A bare ``.`` is never the file-level root.

    It is allowed only where ``.`` is not the render root (``safe``: a define body or
    a range/with block) and only as ``{{ . }}``, the ``range``/``with`` operand or the
    context argument of ``include``/``template``; ``. |`` pipelines never pass.
    """
    words = [text for _, text in tokens]
    ranged = words[:1] in (["range"], ["with"]) and words[1:] == ["."]
    emitted = words == ["."] or ranged
    named = index >= 2 and tokens[index - 1][0] == "str"
    argument = named and words[index - 2] in ("include", "template")
    return safe and (emitted or argument)


def _action_tokens(action: str) -> list[tuple[str, str]]:
    """Return the ``(kind, text)`` tokens of an action; ``[]`` for a comment."""
    body = ACTION_EDGE.sub("", action)
    if ACTION_COMMENT.fullmatch(body):
        return []
    return [
        (match.lastgroup or "", match.group())
        for match in ACTION_TOKEN.finditer(body)
        if match.lastgroup != "space"
    ]


def _action_problem(action: str, declared: set[str], safe: bool = False) -> str:
    """Return the first word outside the TN002 allow-list in one action, or ``""``.

    ``declared`` holds the template variables declared so far in the file; ``safe``
    says whether ``.`` is something other than the render root here.
    """
    tokens = _action_tokens(action)
    words = [text for _, text in tokens]
    assign = next((i for i, text in enumerate(words) if text in (":=", "=")), 0)
    for index, (kind, text) in enumerate(tokens):
        if kind == "var" and index < assign:
            declared.add(text.split(".")[0])
        elif kind == "dot":
            if not _dot_allowed(tokens, index, safe):
                return text
        elif not _word_ok(kind, text, declared):
            return text
    return ""


def _check_chart_layout(ck: Collector) -> None:
    """TN002: only the reviewed chart entries; no subcharts, no crds/."""
    base = ck.root / TENANCY_DIR
    for entry in sorted(base.iterdir() if base.is_dir() else [], key=lambda p: p.name):
        if entry.name == "charts":
            ck.add("TN002", f"{TENANCY_DIR}/charts", "", "subcharts are not allowed")
        elif entry.name not in CHART_ENTRIES:
            message = f"{entry.name} is not allowed (only {sorted(CHART_ENTRIES)})"
            ck.add("TN002", f"{TENANCY_DIR}/{entry.name}", "", message)


def _next_frames(frames: list[tuple[bool, bool]], action: str) -> None:
    """Track whether ``.`` is non-root: define bodies and range/with blocks.

    A frame is ``(safe, else_safe)``: the ``else`` branch of a range/with sees the
    enclosing dot again, so it takes the enclosing frame's value.
    """
    words = [text for _, text in _action_tokens(action)]
    head, outer = (words[:1] or [""])[0], frames[-1][0]
    if head == "end" and len(frames) > 1:
        frames.pop()
    elif head == "else":
        frames[-1] = (frames[-1][1], frames[-1][1])
    elif head == "define":
        frames.append((True, True))
    elif head in ("range", "with"):
        frames.append((outer if "." in words else True, outer))
    elif head == "if":
        frames.append((outer, outer))


def _name_refs(tokens: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Return ``(word, argument)`` for define/include/template; argument may be bad."""
    refs = []
    for index, (kind, text) in enumerate(tokens):
        if kind == "ident" and text in ("define", "include", "template"):
            nxt = tokens[index + 1] if index + 1 < len(tokens) else ("", "")
            literal = nxt[1][1:-1] if nxt[0] == "str" else ""
            refs.append((text, literal if TEMPLATE_NAME.fullmatch(literal) else ""))
    return refs


def _define_problem(path: Path, word: str, name: str) -> str:
    """TN002 text for one define/include/template reference, or ``""``."""
    if not name:
        return f"{word} needs a string literal name matching {TEMPLATE_NAME.pattern}"
    if word == "define" and not path.name.startswith("_"):
        return "define is allowed only in _-prefixed helper partials"
    return ""


def _scan_template(
    ck: Collector, path: Path, defined: set[str], used: list[tuple[str, str, str]]
) -> None:
    """TN002 on one template file; collect define names and include references."""
    display = path.relative_to(ck.root).as_posix()
    text = path.read_text(encoding="utf-8")
    declared: set[str] = set()
    frames = [(False, False)]
    for match in ACTION.finditer(text):
        line = f"line {text.count(chr(10), 0, match.start()) + 1}"
        found = _action_problem(match.group(0), declared, frames[-1][0])
        _next_frames(frames, match.group(0))
        if found:
            message = f"uses {found}, which is not on the template allow-list"
            ck.add("TN002", display, line, message)
        for word, name in _name_refs(_action_tokens(match.group(0))):
            problem = _define_problem(path, word, name)
            if problem:
                ck.add("TN002", display, line, problem)
            elif word == "define":
                defined.add(name)
            else:
                used.append((display, line, name))


def _check_templates(ck: Collector) -> None:
    """TN002: templates only use the reviewed allow-list of actions and values."""
    base = ck.root / TEMPLATES_DIR
    if not base.is_dir():
        ck.add("TN002", TEMPLATES_DIR, "", "templates directory is missing")
        return
    defined: set[str] = set()
    used: list[tuple[str, str, str]] = []
    for path in sorted(item for item in base.rglob("*") if item.is_file()):
        if path.relative_to(base).as_posix() not in TEMPLATE_FILES:
            display = path.relative_to(ck.root).as_posix()
            message = f"not a reviewed template file (only {sorted(TEMPLATE_FILES)})"
            ck.add("TN002", display, "", message)
        _scan_template(ck, path, defined, used)
    for display, line, name in used:
        if name not in defined:
            ck.add("TN002", display, line, f"{name} is not defined in the chart")


def _size_names(values: Mapping[str, Any] | None) -> frozenset[str] | None:
    sizes = _dig(values, "sizes")
    return frozenset(str(key) for key in sizes) if isinstance(sizes, dict) else None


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


def _service_project(
    name: str, namespace: str, edge: bool, cronjob: bool
) -> dict[str, Any]:
    listed = [*EDGE_WHITELIST, CRONJOB] if cronjob else EDGE_WHITELIST
    if name == GATEWAY_NAME:
        listed = [*listed, *GATEWAY_KINDS]
    kinds = (
        {"namespaceResourceWhitelist": listed}
        if edge
        else {"namespaceResourceBlacklist": BLACKLIST}
    )
    spec = {
        "sourceRepos": [TENANT_SOURCE.format(name=ps.repository(name))],
        "destinations": [_destination(namespace)],
        "clusterResourceWhitelist": [],
        **kinds,
    }
    text = f"Workloads of service {name} in namespace {namespace}"
    return _project(namespace, text, spec)


def _kafka_project(name: str, project: str, namespace: str) -> dict[str, Any]:
    spec = {
        "sourceRepos": [TENANT_SOURCE.format(name=ps.repository(name))],
        "destinations": [_destination(namespace)],
        "clusterResourceWhitelist": [],
        "namespaceResourceWhitelist": KAFKA_WHITELIST,
    }
    text = f"Kafka provisioning objects of service {name} in namespace {namespace}"
    return _project(project, text, spec)


def tenant_projects(
    name: str, kafka: bool, edge: bool = False, continuous: bool = False
) -> dict[str, dict[str, Any]]:
    """Return the R9 AppProjects of one tenant keyed by project name.

    ``continuous`` admits the CronJob of the synthetic load, in test only.
    """
    found = {}
    for env in ENVS:
        namespace = _env_ns(name, env)
        cronjob = continuous and env == "test"
        found[namespace] = _service_project(name, namespace, edge, cronjob)
    for env in ENVS if kafka else ():
        project = f"{_env_ns(name, env)}-kafka"
        namespace = "kafka" if env == "prod" else "kafka-test"
        found[project] = _kafka_project(name, project, namespace)
    return found


def _catalog_projects(tenant: Tenant) -> dict[str, dict[str, Any]]:
    edge = tenant.data["ingress"]["from"] == "edge"
    continuous = bool(_dig(tenant.data, LOAD_KEY, CONTINUOUS_KEY))
    return tenant_projects(tenant.name, tenant.data["kafka"], edge, continuous)


def tenancy_project(tenants: Sequence[Tenant]) -> dict[str, Any]:
    """Return the R10 AppProject ``platform-tenancy``."""
    namespaces = sorted(_env_ns(item.name, env) for item in tenants for env in ENVS)
    guarded = any(_guards(item.data, env) for item in tenants for env in ENVS)
    spec = {
        "sourceRepos": [CANONICAL_REPO],
        "destinations": [_destination(item) for item in namespaces],
        "clusterResourceWhitelist": [{"group": "", "kind": "Namespace"}],
        "namespaceResourceWhitelist": [
            *TENANCY_WHITELIST,
            *([MIDDLEWARE] if guarded else []),
        ],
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
        wanted.update(_catalog_projects(tenant))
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


def _check_deploy(ck: Collector, tenants: Sequence[Tenant], render: Render) -> None:
    """TN016, with a failed add-on render as a finding of its own."""
    users = [(item.file, item.data) for item in tenants]
    try:
        ps.check_deploy(ck.root, users, render, ck.add)
    except (CapabilityRenderError, RenderError, _yaml().YAMLError) as exc:
        message = f"cannot render an admission policy add-on: {exc}"
        ck.add("TN016", ADDONS_DIR, "", message)


def run_check(
    root: Path,
    render: Render,
    extras: Sequence[Path] = (),
) -> list[Finding]:
    """Run TN001-TN017 for the tree at ``root`` and the extra catalogs."""
    ck = Collector(root)
    values = _load_values(ck)
    _check_chart_layout(ck)
    _check_templates(ck)
    tenants = _load_catalog(ck, _size_names(values), extras)
    _namespace_pairs(ck, _render_all(ck, tenants, values, render))
    real = [item for item in tenants if not item.extra]
    _check_projects(ck, real)
    _check_tenancy_project(ck, real)
    _check_appset(ck)
    ps.check_appset(_documents(ck, APPSETS_DIR), ck.add)
    _check_deploy(ck, real, render)
    return list(dict.fromkeys(ck.findings))


def kube_version(root: Path) -> str:
    """Return the pinned k3s Kubernetes version (``1.34.13``) of ``root``."""
    try:
        pins = pt._load_yaml_file(root / pt.PINS_PATH)
    except pt.UsageError as exc:
        raise UsageError(str(exc)) from exc
    tag = pt._dig(pins, "tools", "k3d", "node_image", "tag")
    found = re.fullmatch(KUBE_TAG, tag) if isinstance(tag, str) else None
    if not found:
        raise UsageError(f"{pt.PINS_PATH}: tools.k3d.node_image.tag is not a k3s tag")
    return found.group(1)


def helm_render(helm: str, runner: Runner, home: str, kube: str) -> Render:
    """Return a render function that runs ``helm template`` through ``runner``.

    The render mirrors Argo CD: the release namespace is the tenant name (the
    ApplicationSet destination) and the Kubernetes version is the pinned k3s one.
    """
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": home,
        "HELM_CACHE_HOME": home,
        "HELM_CONFIG_HOME": home,
        "HELM_DATA_HOME": home,
    }

    def run(argv: list[str]) -> str:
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

    def render(name: str, chart: Path, tenant_file: Path) -> str:
        argv = [helm, "template", f"tenancy-{name}", str(chart)]
        argv += ["--namespace", name, "--kube-version", kube]
        argv += ["-f", str(chart / "values.yaml"), "-f", str(tenant_file)]
        argv += ["--include-crds"]
        plain = run(argv)
        probed = run([*argv, "--api-versions", ",".join(PROBE_API_VERSIONS)])
        if plain != probed:
            raise CapabilityRenderError(
                "render changes with the advertised cluster API versions "
                "(helm --api-versions differential)"
            )
        return plain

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
            "# Namespace (cluster-scoped), NetworkPolicy, ResourceQuota, LimitRange, "
            "the\n"
            "# RoleBinding of the edge and the ConfigMaps with the public certificates "
            "of the\n"
            "# stores, and only in the namespaces of catalog tenants "
            "(platform/tenancy/tenants).\n"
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
        for name, doc in _catalog_projects(tenant).items():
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


# ----------------------------------------------------------------------- stage


def _file_hashes(root: Path, url: str | None = None) -> dict[str, str]:
    """Return sha256 of every file under platform/, with ``url`` mapped back."""
    found = {}
    for path in sorted((root / "platform").rglob("*")):
        if path.is_file():
            data = path.read_bytes()
            if url:
                data = data.replace(url.encode(), CANONICAL_REPO.encode())
            found[path.relative_to(root).as_posix()] = hashlib.sha256(data).hexdigest()
    return found


def _stage_fixtures(root: Path, fixtures: Path) -> list[str]:
    """Step 1: copy fixture tenants the real catalog lacks; print which was used."""
    dest = root / TENANTS_DIR
    dest.mkdir(parents=True, exist_ok=True)
    staged = []
    for source in _catalog_files(fixtures):
        if (dest / source.name).exists():
            print(f"stage: tenant {source.stem}: using the real catalog file")
            continue
        shutil.copyfile(source, dest / source.name)
        print(f"stage: tenant {source.stem}: using the fixture")
        staged.append(source.stem)
    return staged


def _stage_generated(root: Path) -> None:
    """Step 1b: write the fixture sources that are not committed as manifests."""
    for case, files in GENERATED_FIXTURES.items():
        target = root / "fixtures/tenancy" / case
        target.mkdir(parents=True, exist_ok=True)
        for name, text in files.items():
            (target / name).write_text(text, encoding="utf-8")
            print(f"stage: fixture source {case}/{name}: generated")


def _stage_checks(root: Path, helm: str, deps: Deps) -> None:
    """Step 3: both checks pass on the staged snapshot (canonical URLs)."""
    tree = Path(__file__).resolve().with_name("platform_tree.py")
    argv = [sys.executable, str(tree), "check", "--root", str(root)]
    result = deps.runner(
        argv, capture_output=True, text=True, check=False, timeout=CHECK_SECONDS
    )
    if result.returncode != 0:
        tail = (result.stderr or "").strip()[-2000:]
        raise E2EError(f"platform_tree.py check failed on the staged snapshot: {tail}")
    with tempfile.TemporaryDirectory(prefix="platform-tenancy-") as home:
        render = helm_render(helm, deps.runner, home, kube_version(root))
        findings = run_check(root, render)
    if findings:
        lines = "; ".join(item.render() for item in findings[:5])
        raise E2EError(
            f"platform_tenancy.py check failed on the staged snapshot: {lines}"
        )


def _cmd_stage(args: argparse.Namespace, deps: Deps) -> int:
    root, fixtures = Path(args.root), Path(args.fixtures)
    state = Path(args.state)
    if args.append_source:
        append_source(root, fixtures, args.append_source, state)
        return 0
    if not args.helm or not Path(args.helm).is_file():
        raise UsageError("stage steps 1-3 need --helm PATH to an existing file")
    _stage_fixtures(root, fixtures)
    _stage_generated(root)
    projects = argparse.Namespace(root=str(root), write=True)
    if _cmd_projects(projects, deps) != 0:
        raise E2EError("the staged catalog is invalid (see the TN findings above)")
    _stage_checks(root, args.helm, deps)
    state.write_text(json.dumps(_file_hashes(root), sort_keys=True), encoding="utf-8")
    return 0


def _fixture_projects(root: Path, fixtures: Path) -> list[str]:
    """Project files of the fixture tenants that stage step 1 copied."""
    files = []
    for source in _catalog_files(fixtures):
        staged = root / TENANTS_DIR / source.name
        if staged.is_file() and staged.read_bytes() == source.read_bytes():
            kafka = _dig(
                _yaml().safe_load(staged.read_text("utf-8")), "tenant", "kafka"
            )
            for name in tenant_projects(source.stem, kafka is True):
                files.append(f"{PROJECTS_DIR}/{name}.yaml")
    return files


def append_source(root: Path, fixtures: Path, url: str, state: Path) -> None:
    """Step 4: add ``url`` to the ``sourceRepos`` of the fixture tenant projects only.

    Fails when anything else under platform/ differs from the state recorded at
    step 3 (after mapping ``url`` back to the canonical repository).
    """
    try:
        before = json.loads(state.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise E2EError(f"stage state {state} is unreadable: {exc}") from exc
    now = _file_hashes(root, url)
    changed = sorted(
        rel for rel in before.keys() | now.keys() if before.get(rel) != now.get(rel)
    )
    if changed:
        raise E2EError(f"snapshot changed since stage step 3: {', '.join(changed[:5])}")
    for rel in _fixture_projects(root, fixtures):
        path = root / rel
        text = path.read_text(encoding="utf-8")
        doc = _yaml().safe_load(text)
        doc["spec"]["sourceRepos"].append(url)
        head = "".join(
            line + "\n" for line in text.splitlines() if line.startswith("#")
        )
        path.write_text(head + _dump(doc), encoding="utf-8")
        print(f"stage: {rel}: sourceRepos += {url}")


# ------------------------------------------------------------------------- e2e


@dataclass(frozen=True)
class Pod:
    """One probe or listener pod of the NetworkPolicy matrix."""

    ns: str
    name: str
    labels: Mapping[str, str]
    ports: tuple[int, ...]

    @property
    def ref(self) -> str:
        """Display name ``<namespace>/<pod>``."""
        return f"{self.ns}/{self.name}"


def _classes(*names: str) -> dict[str, str]:
    return {f"vilna.io/egress-{name}": "true" for name in names}


GATEWAY_CONTROL_LABEL = _classes("gateway-control")
GATEWAY_CHECK_LABEL = _classes("gateway-check")
NOT_IN_MULTI = ("external", "gateway-control", "gateway-check")
PODS: dict[str, Pod] = {
    key: Pod(ns, f"np-{name}", labels, ports)
    for key, ns, name, labels, ports in (
        ("open", "tenancy-open", "open", {}, (8080,)),
        ("open-l", "tenancy-open", "open-l", {}, (443,)),
        ("edge", "edge", "edge", {}, (8080,)),
        ("obs", "observability", "obs", {}, (8428, 9428, 9999)),
        ("flags", "flags-test", "flags", {}, (1031,)),
        ("kafka-t", "kafka-test", "kafka", {}, (9093,)),
        ("kafka-p", "kafka", "kafka", {}, (9093,)),
        ("valkey", "valkey-test", "valkey", {}, (6379, 16379, 26379)),
        ("db", "databases", "db", {}, (5432,)),
        ("mail", "mail-test", "mail", {}, (1025, 8025)),
        ("logs", "logs", "logs", {}, (9428,)),
        ("gw-t", "api-gateway-test", "gw", {}, (8080, 8081)),
        ("gw-p", "api-gateway", "gw", {}, (8080, 8081)),
        ("none", "probe-svc-test", "none", {}, (8080,)),
        (
            "multi",
            "probe-svc-test",
            "multi",
            _classes(*(n for n in CLASSES if n not in NOT_IN_MULTI)),
            (8080,),
        ),
        ("ext", "probe-svc-test", "ext", {"vilna.io/egress": "external"}, (8080,)),
        ("route", "probe-svc-test", "route", GATEWAY_CONTROL_LABEL, (8080,)),
        ("check", "probe-svc-test", "check", GATEWAY_CHECK_LABEL, (8080,)),
        ("check-p", "probe-svc", "check", GATEWAY_CHECK_LABEL, (8080,)),
        ("prod-a", "probe-svc", "prod-a", {}, (8080,)),
        ("prod-b", "probe-svc", "prod-b", {}, (8080,)),
        ("route-p", "probe-svc", "route", GATEWAY_CONTROL_LABEL, (8080,)),
        ("web", "website-test", "web", {}, (8080,)),
    )
}
STANDIN_NAMESPACES = (
    "tenancy-open",
    "edge",
    "observability",
    "flags-test",
    "kafka-test",
    "kafka",
    "valkey-test",
    "databases",
    "mail-test",
    "logs",
)
EXTERNAL_KEY = "ext"
LINK_LOCAL_KEY = "ll"
DNS_KEY = "dns"
LINK_LOCAL_IP = "169.254.169.254"
EXTERNAL_PORTS = (80, 443, 587)
LINK_LOCAL_PORTS = (80, 443)
NETWORK_PREFIX = "198.51.100."
LISTENER_HOST = 10
NODE_FORMAT = "k3d-{run}-server-0"
SKIP_LINE = (
    "e2e: netpol probes skipped on kind "
    "(enforcement proof runs on k3d with kube-router)"
)
NOT_RUN_LINE = "e2e: netpol matrix did not complete"
OPEN, BLOCKED = "open", "blocked"
CONVERGE_SECONDS = 60.0
PROBE_RETRY_SECONDS = 2.0
NEGATIVE_ROUNDS = 3
JOB_WAIT_SECONDS = 180
DESTINATION_MISMATCH = f"do not match any of the allowed destinations {pt.IN_PROJECT}"
NOT_PERMITTED = "resource {kind} is not permitted " + pt.IN_PROJECT
ESCAPE_PREFIX = "fixture-escape"
FIXTURE_REL = "tests/fixtures/platform/tenancy"
CRD_NAME = "sealedsecrets.bitnami.com"
TEST_PRIORITY = "vilna-test"
PROD_ADMISSION_NAMESPACE = "website"
TENANT_PROJECT_CASES = (
    ("t18.yaml", "fixture-t18", "probe-svc-test", DESTINATION_MISMATCH),
    (
        "t19a.yaml",
        "fixture-t19a",
        "probe-svc-test",
        NOT_PERMITTED.format(kind="networking\\.k8s\\.io:NetworkPolicy"),
    ),
    (
        "t19b.yaml",
        "fixture-t19b",
        "probe-svc-test",
        NOT_PERMITTED.format(kind=":ResourceQuota"),
    ),
    (
        "t20.yaml",
        "fixture-t20",
        "probe-svc-test",
        NOT_PERMITTED.format(kind="rbac\\.authorization\\.k8s\\.io:ClusterRole"),
    ),
    (
        "t21a.yaml",
        "fixture-t21a",
        "probe-svc-test-kafka",
        NOT_PERMITTED.format(kind="apps:Deployment"),
    ),
    ("t21b.yaml", "fixture-t21b", "probe-svc-test-kafka", DESTINATION_MISMATCH),
    (
        "t22a.yaml",
        "fixture-t22a",
        TENANCY_PROJECT,
        NOT_PERMITTED.format(kind="apps:Deployment"),
    ),
    ("t22b.yaml", "fixture-t22b", TENANCY_PROJECT, DESTINATION_MISMATCH),
    (
        "t23.yaml",
        "fixture-t23",
        "probe-svc-test",
        NOT_PERMITTED.format(kind="argoproj\\.io:AppProject"),
    ),
)
# T19b writes a ResourceQuota: trivy flags every manifest scanned next to a committed
# quota or limit range, so the source is generated into the snapshot at stage time.
GENERATED_FIXTURES = {
    "t19b": {
        "resourcequota.yaml": (
            "apiVersion: v1\nkind: ResourceQuota\n"
            "metadata:\n  name: fixture-escape-quota\n"
            'spec:\n  hard:\n    pods: "1"\n'
        )
    }
}
RELABEL_APP = ("t33.yaml", "fixture-t33", "probe-svc-test")
RELABEL_TENANT = "probe-svc"
LIVE_KINDS = (
    "namespaces,networkpolicies.networking.k8s.io,resourcequotas,limitranges,"
    "rolebindings.rbac.authorization.k8s.io,configmaps"
)
POSITIVE_APPS = (
    ("t24-ns.yaml", "fixture-t24-ns"),
    ("t24-kafka.yaml", "fixture-t24-test-kafka"),
)
# T24 refused: the release that may write into kafka-test, but with another name.
KAFKA_POLICY = "vilna-kafka-tenant"
KAFKA_ESCAPE = {
    "apiVersion": "v1",
    "kind": "ConfigMap",
    "metadata": {
        "name": f"{ESCAPE_PREFIX}-kafka",
        "namespace": "kafka-test",
        "annotations": {
            "argocd.argoproj.io/tracking-id": "fixture-t24-test-kafka:"
            f"/ConfigMap:kafka-test/{ESCAPE_PREFIX}-kafka"
        },
    },
}
# T34: a hook with the name of an object of T24 may not make Argo CD delete that object.
SHARED_APP = ("t34.yaml", "fixture-t34-test-kafka")
SHARED_OBJECT = ("configmap", "provision-fixture-t24")
SHARED_MESSAGE = "Shared resource found: ConfigMap/provision-fixture-t24"
ESCAPE_KINDS = (
    "configmaps,networkpolicies,resourcequotas,deployments.apps,clusterroles,"
    "appprojects.argoproj.io"
)


@dataclass(frozen=True)
class Probe:
    """One TCP (or DNS) probe from a source pod to a target."""

    case: str
    src: str
    dst: str
    port: int
    expect: str

    @property
    def target(self) -> str:
        """Display target ``<dst>:<port>``."""
        return f"{self.dst}:{self.port}"


# (case, source pod, target, port, expectation); every blocked row has an open row
# for the same source pod (it is up and programmed) and one for the same target
# and port (the target listens), checked by ``unpaired`` at run time.
MATRIX = tuple(
    Probe(*row)
    for row in (
        ("T2", "none", DNS_KEY, 53, OPEN),
        ("T11", "web", DNS_KEY, 53, OPEN),
        ("T2", "multi", "none", 8080, OPEN),
        ("T6", "none", "multi", 8080, OPEN),
        ("T6", "prod-a", "prod-b", 8080, OPEN),
        ("T6", "prod-b", "prod-a", 8080, OPEN),
        ("T2", "open", "obs", 8428, OPEN),
        ("T2", "open", "flags", 1031, OPEN),
        ("T2", "open", "kafka-t", 9093, OPEN),
        ("T2", "open", "valkey", 6379, OPEN),
        ("T2", "open", "db", 5432, OPEN),
        ("T2,T4", "open", EXTERNAL_KEY, 443, OPEN),
        ("T4", "open", EXTERNAL_KEY, 587, OPEN),
        ("T3", "open", LINK_LOCAL_KEY, 80, OPEN),
        ("T3", "open", LINK_LOCAL_KEY, 443, OPEN),
        ("T5", "open", EXTERNAL_KEY, 80, OPEN),
        ("T5", "open", "open-l", 443, OPEN),
        ("T7", "open", "kafka-p", 9093, OPEN),
        ("T8", "open", "obs", 9999, OPEN),
        ("T7", "route-p", "gw-p", 8081, OPEN),
        ("T7", "edge", "gw-p", 8080, OPEN),
        ("T9", "check-p", "prod-a", 8080, OPEN),
        ("T10", "edge", "gw-t", 8080, OPEN),
        ("T10", "edge", "web", 8080, OPEN),
        ("T10", "gw-t", "multi", 8080, OPEN),
        ("T8", "multi", "obs", 8428, OPEN),
        ("T8", "multi", "obs", 9428, OPEN),
        ("T7", "multi", "kafka-t", 9093, OPEN),
        ("T9", "multi", "flags", 1031, OPEN),
        ("T9", "multi", "valkey", 6379, OPEN),
        ("T9", "multi", "valkey", 16379, OPEN),
        ("T9", "multi", "valkey", 26379, OPEN),
        ("T9", "multi", "db", 5432, OPEN),
        ("T9", "multi", "mail", 1025, OPEN),
        ("T9", "multi", "mail", 8025, OPEN),
        ("T9", "multi", "logs", 9428, OPEN),
        ("T9", "ext", EXTERNAL_KEY, 587, OPEN),
        ("T9", "ext", EXTERNAL_KEY, 443, OPEN),
        ("T9", "route", "gw-t", 8081, OPEN),
        ("T9", "check", "gw-t", 8080, OPEN),
        ("T2", "none", "obs", 8428, BLOCKED),
        ("T2", "none", "flags", 1031, BLOCKED),
        ("T2", "none", "kafka-t", 9093, BLOCKED),
        ("T2", "none", "valkey", 6379, BLOCKED),
        ("T2", "none", "db", 5432, BLOCKED),
        ("T2", "none", "mail", 8025, BLOCKED),
        ("T2", "none", "logs", 9428, BLOCKED),
        ("T2", "none", "gw-t", 8081, BLOCKED),
        ("T2,T4", "none", EXTERNAL_KEY, 443, BLOCKED),
        ("T4", "none", EXTERNAL_KEY, 587, BLOCKED),
        ("T3", "ext", LINK_LOCAL_KEY, 80, BLOCKED),
        ("T3", "ext", LINK_LOCAL_KEY, 443, BLOCKED),
        ("T5", "ext", EXTERNAL_KEY, 80, BLOCKED),
        ("T5", "ext", "open-l", 443, BLOCKED),
        ("T6", "none", "prod-a", 8080, BLOCKED),
        ("T6", "prod-a", "none", 8080, BLOCKED),
        ("T7", "multi", "kafka-p", 9093, BLOCKED),
        ("T7", "route", "gw-p", 8081, BLOCKED),
        ("T7", "check", "gw-p", 8080, BLOCKED),
        ("T9", "check-p", "gw-p", 8080, BLOCKED),
        ("T11", "check", "gw-t", 8081, BLOCKED),
        ("T11", "route", "gw-t", 8080, BLOCKED),
        ("T8", "multi", "obs", 9999, BLOCKED),
        ("T11", "open", "gw-t", 8080, BLOCKED),
        ("T11", "none", "gw-t", 8080, BLOCKED),
        ("T11", "web", "gw-t", 8080, BLOCKED),
        ("T11", "open", "web", 8080, BLOCKED),
        ("T11", "edge", "gw-t", 8081, BLOCKED),
    )
)
JOBS = (
    ("T9", "np-route-job", "gw-t", 8081, GATEWAY_CONTROL_LABEL),
    ("T9", "np-backup-job", EXTERNAL_KEY, 443, {"vilna.io/egress": "external"}),
)
JOB_NAMESPACE = "probe-svc-test"


def unpaired(probes: Sequence[Probe]) -> list[Probe]:
    """Blocked probes lacking an open probe from their pod or to their target."""
    targets = {(p.dst, p.port) for p in probes if p.expect == OPEN}
    sources = {p.src for p in probes if p.expect == OPEN}
    return [
        p
        for p in probes
        if p.expect == BLOCKED and not ((p.dst, p.port) in targets and p.src in sources)
    ]


@dataclass(frozen=True)
class E2EArgs:
    """Arguments of one tenancy e2e run."""

    cluster: str
    kubectl: str
    kubeconfig: str
    run: str
    url: str
    sha: str
    root: Path
    repo: Path
    artifacts: Path
    timeout: int


@dataclass
class Standins:
    """Everything the e2e created and must remove."""

    namespaces: list[str] = field(default_factory=list)
    crd: bool = False
    containers: list[str] = field(default_factory=list)
    network: str | None = None
    node: str | None = None
    applications: list[str] = field(default_factory=list)
    listener_ip: str = ""
    lines: list[str] = field(default_factory=list)


@dataclass
class Session:
    """One run: arguments, kubectl, injected side effects and created stand-ins."""

    args: E2EArgs
    deps: Deps
    kube: pt.Kube
    image: str
    made: Standins = field(default_factory=Standins)

    def docker(self, *argv: str, timeout: float = 120) -> str:
        """Run docker through the injected runner; ToolError on failure."""
        return str(
            pt._call(
                _adapt(self.deps.runner), ["docker", *argv], timeout=timeout
            ).stdout
        )

    def label(self) -> str:
        """The docker label that marks everything of this run."""
        return f"{RUN_LABEL}={self.args.run}"


def _adapt(runner: Runner) -> Callable[..., Any]:
    """Wrap a ``subprocess.run`` style runner into the platform_tree runner shape."""

    def run(
        argv: Sequence[str],
        *,
        timeout: float,
        input_text: str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> Any:
        return runner(
            list(argv),
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
            input=input_text,
            env=dict(env) if env is not None else None,
        )

    return run


def _probe_image(repo: Path) -> str:
    entry = pt._dig(
        pt._load_yaml_file(repo / pt.PINS_PATH), "build_images", "netpol-probe"
    )
    parts = [pt._dig(entry, key) for key in ("image", "tag", "digest")]
    if not all(isinstance(part, str) and part for part in parts):
        raise UsageError(f"{pt.PINS_PATH}: build_images.netpol-probe is incomplete")
    return f"{parts[0]}:{parts[1]}@{parts[2]}"


def _items(*objects: Mapping[str, Any]) -> str:
    return json.dumps({"apiVersion": "v1", "kind": "List", "items": list(objects)})


def _container(image: str, script: str) -> dict[str, Any]:
    return {
        "name": "probe",
        "image": image,
        "command": ["sh", "-c", script],
        "securityContext": {
            "allowPrivilegeEscalation": False,
            "readOnlyRootFilesystem": True,
            "capabilities": {"drop": ["ALL"]},
        },
        "resources": {
            "requests": {"cpu": "5m", "memory": "8Mi"},
            "limits": {"memory": "32Mi"},
        },
    }


def _pod_spec(
    image: str, script: str, restart: str, priority: str | None = None
) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "restartPolicy": restart,
        "securityContext": {
            "runAsNonRoot": True,
            "runAsUser": 65534,
            "seccompProfile": {"type": "RuntimeDefault"},
        },
        "containers": [_container(image, script)],
    }
    if priority:
        spec["priorityClassName"] = priority
    return spec


def _tenant_test_namespace(namespace: str) -> bool:
    """True for a ``<tenant>-test`` namespace; stand-in data tiers are excluded."""
    return namespace.endswith("-test") and namespace not in STANDIN_NAMESPACES


def listen_script(ports: Sequence[int]) -> str:
    """A busybox script that accepts and closes connections on each port."""
    numbers = " ".join(str(port) for port in ports)
    return f"for p in {numbers}; do nc -lk -p $p -e /bin/true & done; wait"


def pod_object(pod: Pod, image: str, run: str) -> dict[str, Any]:
    """The restricted-PSA listener pod for ``pod``."""
    meta = {
        "name": pod.name,
        "namespace": pod.ns,
        "labels": {**pod.labels, RUN_LABEL: run},
    }
    priority = TEST_PRIORITY if _tenant_test_namespace(pod.ns) else None
    spec = _pod_spec(image, listen_script(pod.ports), "Never", priority)
    return {"apiVersion": "v1", "kind": "Pod", "metadata": meta, "spec": spec}


def job_object(case: tuple[str, ...], image: str, run: str, ip: str) -> dict[str, Any]:
    """A Job that retries one TCP probe and succeeds when it connects."""
    name, port, labels = case[1], case[3], case[4]
    probe = f"nc -z -w 3 {ip} {port}"
    script = f"for i in $(seq 30); do {probe} && exit 0; sleep 2; done; exit 1"
    pod_labels = {**labels, RUN_LABEL: run}
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "name": name,
            "namespace": JOB_NAMESPACE,
            "labels": {RUN_LABEL: run},
        },
        "spec": {
            "backoffLimit": 0,
            "template": {
                "metadata": {"labels": pod_labels},
                "spec": _pod_spec(image, script, "Never", TEST_PRIORITY),
            },
        },
    }


# ------------------------------------------------------- applications and projects


def _tenant_names(root: Path) -> list[str]:
    return [item.stem for item in _catalog_files(root / TENANTS_DIR)]


def _wait_tenancy(session: Session) -> list[str]:
    """T28: every ``tenancy-<name>`` Application is Synced and Healthy."""
    args = session.args
    names = [f"tenancy-{name}" for name in _tenant_names(args.root)]
    apps = pt._wait_applications(session.kube, session.deps, names, args.timeout * 2)
    pt._assert_sources(apps, names, args.url, args.sha)
    print(
        f"e2e: tenancy Applications ready at {args.sha}: {', '.join(names)}", flush=True
    )
    _assert_applications(session, apps)
    _assert_resources(session, apps)
    _assert_live(session)
    return names


def _load_tenant(root: Path, name: str) -> dict[str, Any]:
    file = root / TENANTS_DIR / f"{name}.yaml"
    return dict(_yaml().safe_load(file.read_text(encoding="utf-8"))["tenant"])


def _tenant_objects(
    root: Path, name: str
) -> dict[tuple[str, str, str], dict[str, Any]]:
    """The objects the chart must render for tenant ``name``, keyed (kind, ns, name)."""
    yaml = _yaml()
    values = yaml.safe_load((root / VALUES_FILE).read_text(encoding="utf-8"))
    return expected_objects(_load_tenant(root, name), values)


def _group(item: Mapping[str, Any]) -> str:
    """The API group of an object ('' for the core group)."""
    group, _, version = str(item["apiVersion"]).rpartition("/")
    return group if version else ""


def _expected_resources(root: Path, name: str) -> set[tuple[str, str, str, str]]:
    """The (group, kind, namespace, name) set the chart manages for tenant ``name``."""
    return {(_group(item), *key) for key, item in _tenant_objects(root, name).items()}


def _managed_resources(app: Any) -> set[tuple[str, str, str, str]]:
    items = pt._dig(app, "status", "resources")
    found = set()
    for item in items if isinstance(items, list) else []:
        found.add(
            (
                str(pt._dig(item, "group") or ""),
                str(pt._dig(item, "kind")),
                str(pt._dig(item, "namespace") or ""),
                str(pt._dig(item, "name")),
            )
        )
    return found


def _assert_resources(session: Session, apps: Mapping[str, Any]) -> None:
    """Each tenancy Application manages exactly the objects the chart contract names."""
    for name in _tenant_names(session.args.root):
        want = _expected_resources(session.args.root, name)
        got = _managed_resources(apps[f"tenancy-{name}"])
        if got != want:
            missing = sorted(want - got)[:3]
            extra = sorted(got - want)[:3]
            raise E2EError(
                f"tenancy-{name} resources differ from the contract: "
                f"missing {missing}, unexpected {extra}"
            )
    print("e2e: tenancy Application resources equal the contract", flush=True)


def _assert_applications(session: Session, apps: Mapping[str, Any]) -> None:
    """Exactly the catalog ``tenancy-<name>`` Applications use the tenancy project."""
    want = {f"tenancy-{name}" for name in _tenant_names(session.args.root)}
    got = {
        name
        for name, app in apps.items()
        if pt._dig(app, "spec", "project") == TENANCY_PROJECT
    }
    if got != want:
        raise E2EError(
            f"Applications in project {TENANCY_PROJECT} differ from the catalog: "
            f"missing {sorted(want - got)}, unexpected {sorted(got - want)}"
        )


# Live comparison. NetworkPolicy and LimitRange specs are compared exactly: an
# extra key anywhere (``ingress: [{}]``, an extra selector key in a peer) is a
# difference. The only server normalisations ignored are keys the API server
# reports as null and the order of ``policyTypes``. ResourceQuota compares only
# the fields the chart sets (spec.hard must carry exactly the contracted
# resources), and quantity spelling (1000m versus 1) is ignored everywhere. Lists
# must match in length and order, and the namespace label map must be equal apart
# from the server label kubernetes.io/metadata.name.
QUANTITY = re.compile(r"(\d+(?:\.\d+)?)(m|Ki|Mi|Gi|Ti|k|M|G|T)?")
QUANTITY_SCALE = {
    "": Fraction(1),
    "m": Fraction(1, 1000),
    "k": Fraction(1000),
    "M": Fraction(1000**2),
    "G": Fraction(1000**3),
    "T": Fraction(1000**4),
    "Ki": Fraction(1024),
    "Mi": Fraction(1024**2),
    "Gi": Fraction(1024**3),
    "Ti": Fraction(1024**4),
}
SERVER_LABEL = "kubernetes.io/metadata.name"
MISSING = object()


def _normal(value: Any) -> Any:
    text = str(value)
    found = QUANTITY.fullmatch(text)
    return Fraction(found[1]) * QUANTITY_SCALE[found[2] or ""] if found else text


def _first(found: Iterator[str]) -> str:
    return next((item for item in found if item), "")


def _mismatch_map(want: dict[Any, Any], live: Any, path: str, exact: bool) -> str:
    if not isinstance(live, dict):
        return path or "."
    extra = [k for k, v in live.items() if exact and v is not None and k not in want]
    if extra:
        return f"{path}.{extra[0]}"
    items = want.items()
    return _first(
        _mismatch(v, live.get(k, MISSING), f"{path}.{k}", exact) for k, v in items
    )


def _mismatch(want: Any, live: Any, path: str = "", exact: bool = False) -> str:
    """Return the path of the first difference between ``want`` and ``live``.

    With ``exact`` a non-null key of ``live`` that ``want`` lacks is a difference.
    """
    if isinstance(want, dict):
        return _mismatch_map(want, live, path, exact)
    if isinstance(want, list):
        if not isinstance(live, list) or len(live) != len(want):
            return path
        pairs = enumerate(zip(want, live))
        return _first(_mismatch(w, v, f"{path}[{i}]", exact) for i, (w, v) in pairs)
    return "" if _normal(want) == _normal(live) else path


def _labels(item: Any) -> dict[str, Any]:
    labels = pt._dig(item, "metadata", "labels")
    labels = labels if isinstance(labels, dict) else {}
    return {key: value for key, value in labels.items() if key != SERVER_LABEL}


def _canonical(spec: Any) -> Any:
    """Sort ``policyTypes``, whose order the API server does not preserve."""
    types = spec.get("policyTypes") if isinstance(spec, dict) else None
    if isinstance(types, list):
        return {**spec, "policyTypes": sorted(types, key=str)}
    return spec


def _binding_problem(want: Mapping[str, Any], live: Any) -> str:
    keys = ("roleRef", "subjects", "data")
    same = all(live.get(key) == want.get(key) for key in keys)
    return "" if same else "role, subjects or data differ"


def _live_problem(want: Mapping[str, Any], live: Any) -> str:
    """Describe how the live object differs from the contracted one, or ``""``."""
    if want["kind"] == "Namespace":
        return "" if _labels(want) == _labels(live) else "labels differ"
    if want["kind"] in ("RoleBinding", "ConfigMap"):
        return _binding_problem(want, live)
    exact = want["kind"] in ("NetworkPolicy", "LimitRange")
    wanted, found = _canonical(want["spec"]), _canonical(pt._dig(live, "spec"))
    path = _mismatch(wanted, found, ".spec", exact)
    hard = pt._dig(live, "spec", "hard") or {}
    quota = want["kind"] == "ResourceQuota"
    if not path and quota and set(hard) != set(want["spec"]["hard"]):
        path = ".spec.hard"
    return f"differs at {path}" if path else ""


def _assert_live(session: Session) -> None:
    """Every contracted object exists live with the contracted spec or labels."""
    data = session.kube.json("get", LIVE_KINDS, "--all-namespaces")
    live = {
        _key(item): item for item in data.get("items") or [] if isinstance(item, dict)
    }
    problems = []
    for name in _tenant_names(session.args.root):
        for key, want in _tenant_objects(session.args.root, name).items():
            found = live.get(key)
            problem = "is missing" if found is None else _live_problem(want, found)
            if problem:
                problems.append(f"{_where(key)} {problem}")
    if problems:
        raise E2EError(
            "live tenancy objects differ from the contract: " + "; ".join(problems[:5])
        )
    print("e2e: live tenancy objects equal the contract", flush=True)


def _check_identity(session: Session) -> None:
    """T27: a service and env label pair selects exactly one namespace."""
    for name in _tenant_names(session.args.root):
        for env in ENVS:
            selector = f"vilna.io/service={name},vilna.io/env={env}"
            found = session.kube.run(
                "get", "namespaces", "-l", selector, "-o", "name"
            ).split()
            if found != [f"namespace/{_env_ns(name, env)}"]:
                raise E2EError(f"namespaces for {selector}: {found}")
    print(
        "e2e: namespace identity labels select one namespace per tenant and env",
        flush=True,
    )


def _apply_text(session: Session, rel: str) -> str:
    text = (session.args.repo / FIXTURE_REL / rel).read_text(encoding="utf-8")
    return text.replace(CANONICAL_REPO, session.args.url)


def _ensure_sealedsecret_crd(session: Session) -> None:
    kube = session.kube
    if kube.run("get", "crd", CRD_NAME, "--ignore-not-found", "-o", "name").strip():
        print("e2e: using the real SealedSecret CRD", flush=True)
        return
    kube.run(
        *pt.APPLY, "-f", "-", input_text=_apply_text(session, "crds/sealedsecrets.yaml")
    )
    session.made.crd = True
    kube.run("wait", "--for=condition=Established", f"crd/{CRD_NAME}", "--timeout=60s")
    print("e2e: installed the fixture SealedSecret CRD", flush=True)


def _apply_apps(session: Session, files: Sequence[str]) -> None:
    for rel in files:
        session.kube.run(
            *pt.APPLY, "-f", "-", input_text=_apply_text(session, f"apps/{rel}")
        )


def _wait_synced(session: Session, name: str) -> None:
    deadline = session.deps.monotonic() + session.args.timeout
    while True:
        app = pt._applications(session.kube).get(name)
        if pt._dig(app, "status", "sync", "status") == "Synced":
            return
        if session.deps.monotonic() >= deadline:
            raise E2EError(f"{name} did not sync: {pt._app_status(name, app)}")
        session.deps.sleep(pt.POLL_SECONDS)


def _escapes(session: Session) -> list[str]:
    data = session.kube.json("get", ESCAPE_KINDS, "--all-namespaces")
    return [
        f"{item.get('kind')}/{pt._dig(item, 'metadata', 'name')}"
        for item in data.get("items") or []
        if str(pt._dig(item, "metadata", "name")).startswith(ESCAPE_PREFIX)
    ]


def _project_cases(session: Session) -> None:
    """T18-T24, T34: Argo CD rejects every escape and syncs the controls."""
    _ensure_sealedsecret_crd(session)
    rejected = [
        (rel, name, project, needle)
        for rel, name, project, needle in TENANT_PROJECT_CASES
    ]
    positives = [(rel, name) for rel, name in POSITIVE_APPS]
    session.made.applications += [name for _rel, name, _p, _n in rejected]
    session.made.applications += [name for _rel, name in positives]
    _apply_apps(
        session, [rel for rel, *_rest in rejected] + [rel for rel, _name in positives]
    )
    for _rel, name, project, needle in rejected:
        reason = pt._wait_rejected(
            session.kube, session.deps, name, (project, needle), session.args.timeout
        )
        print(f"e2e: {name} rejected: {reason}", flush=True)
    for _rel, name in positives:
        _wait_synced(session, name)
        print(f"e2e: {name} synced (positive control)", flush=True)
    _expect_rejected(session, KAFKA_ESCAPE, KAFKA_POLICY, "foreign name in kafka-test")
    _shared_case(session)
    _relabel_case(session)
    leaked = _escapes(session)
    if leaked:
        raise E2EError(f"escape objects exist despite rejection: {', '.join(leaked)}")


def _shared_uid(session: Session) -> str:
    argv = ("--namespace", "kafka-test", "get", *SHARED_OBJECT)
    return str(pt._dig(session.kube.json(*argv), "metadata", "uid"))


def _wait_shared(session: Session, name: str) -> str:
    """Wait until the sync of ``name`` stops at the shared object."""
    deadline = session.deps.monotonic() + session.args.timeout
    while True:
        app = pt._applications(session.kube).get(name)
        message = str(pt._dig(app, "status", "operationState", "message"))
        if message.startswith(SHARED_MESSAGE):
            return message
        if pt._dig(app, "status", "sync", "status") == "Synced":
            raise E2EError(f"{name} synced over an object of another release")
        if session.deps.monotonic() >= deadline:
            raise E2EError(f"{name} did not stop: {pt._app_status(name, app)}")
        session.deps.sleep(pt.POLL_SECONDS)


def _shared_case(session: Session) -> None:
    """T34: ``FailOnSharedResource`` protects an object that a foreign hook names."""
    rel, name = SHARED_APP
    session.made.applications.append(name)
    before = _shared_uid(session)
    _apply_apps(session, [rel])
    reason = _wait_shared(session, name)
    if _shared_uid(session) != before:
        raise E2EError(f"{name} replaced {SHARED_OBJECT[1]} of another release")
    print(f"e2e: {name} rejected: {reason}", flush=True)


def _settled(app: Any, project: str) -> str:
    """Describe a terminal T33 state, or ``""`` while the Application keeps trying.

    Only the project rejection of ``:Namespace`` ends the wait on conditions;
    any other condition or operation failure keeps waiting until the timeout.
    """
    if pt._rejection(app, project, NOT_PERMITTED.format(kind=":Namespace")):
        return "rejected"
    return "synced" if pt._dig(app, "status", "sync", "status") == "Synced" else ""


def _relabel_case(session: Session) -> None:
    """T33: managedNamespaceMetadata is rejected and leaves every label untouched."""
    rel, name, namespace = RELABEL_APP
    project = namespace
    session.made.applications.append(name)
    _apply_apps(session, [rel])
    deadline = session.deps.monotonic() + session.args.timeout
    while True:
        app = pt._applications(session.kube).get(name)
        state = _settled(app, project)
        if state:
            break
        if session.deps.monotonic() >= deadline:
            raise E2EError(f"{name} did not settle: {pt._app_status(name, app)}")
        session.deps.sleep(pt.POLL_SECONDS)
    if state == "synced":
        raise E2EError(
            f"{name} synced although project {project} forbids Namespace: "
            f"managedNamespaceMetadata can escalate the labels of {namespace}"
        )
    want = _labels(
        _namespace_object(_load_tenant(session.args.root, RELABEL_TENANT), "test")
    )
    live = _labels(session.kube.json("get", "namespaces", namespace))
    if live != want:
        changed = sorted(
            key for key in want.keys() | live.keys() if want.get(key) != live.get(key)
        )
        raise E2EError(f"{name} ({state}) changed labels of {namespace}: {changed}")
    print(
        f"e2e: {name} was rejected and left the labels of {namespace} intact",
        flush=True,
    )


# --------------------------------------------------------------- admission (T13)


def _admit(session: Session, obj: Mapping[str, Any]) -> str:
    """Create ``obj``; return the API error text ('' when it was admitted)."""
    try:
        session.kube.run("create", "-f", "-", input_text=json.dumps(obj))
    except pt.ToolError as exc:
        return str(exc)
    return ""


def _admission_pod(
    session: Session,
    name: str,
    namespace: str = ADMISSION_NAMESPACE,
    priority: str | None = TEST_PRIORITY,
    **extra: Any,
) -> dict[str, Any]:
    meta = {
        "name": name,
        "namespace": namespace,
        "labels": {RUN_LABEL: session.args.run},
    }
    container = {"name": "c", "image": session.image, "command": ["sleep", "600"]}
    secure = {
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": True,
        "capabilities": {"drop": ["ALL"]},
    }
    spec: dict[str, Any] = {
        "securityContext": {
            "runAsNonRoot": True,
            "runAsUser": 65534,
            "seccompProfile": {"type": "RuntimeDefault"},
        },
        "containers": [{**container, "securityContext": secure}],
    }
    if priority:
        spec["priorityClassName"] = priority
    spec.update(extra)
    return {"apiVersion": "v1", "kind": "Pod", "metadata": meta, "spec": spec}


def _service(session: Session, name: str, kind: str) -> dict[str, Any]:
    meta = {
        "name": name,
        "namespace": ADMISSION_NAMESPACE,
        "labels": {RUN_LABEL: session.args.run},
    }
    spec = {"type": kind, "selector": {"x": "y"}, "ports": [{"port": 80}]}
    return {"apiVersion": "v1", "kind": "Service", "metadata": meta, "spec": spec}


def _expect_rejected(
    session: Session, obj: Mapping[str, Any], needle: str, what: str
) -> None:
    message = _admit(session, obj)
    if needle not in message:
        raise E2EError(
            f"{what}: expected a rejection containing {needle!r}, got {message!r}"
        )
    print(f"e2e: admission {what} rejected", flush=True)


def _expect_admitted(session: Session, obj: Mapping[str, Any], what: str) -> None:
    message = _admit(session, obj)
    if message:
        raise E2EError(f"{what} (positive control) was rejected: {message}")
    print(f"e2e: admission {what} admitted", flush=True)


def _check_defaults(session: Session) -> None:
    pod = session.kube.json(
        "--namespace", ADMISSION_NAMESPACE, "get", "pod", "np-t13-ok"
    )
    resources = pt._dig(pod, "spec", "containers")[0].get("resources") or {}
    wanted = {
        "requests": {"cpu": "50m", "memory": "64Mi", "ephemeral-storage": "64Mi"},
        "limits": {"memory": "256Mi", "ephemeral-storage": "256Mi"},
    }
    if resources != wanted:
        raise E2EError(f"LimitRange defaults: {resources} != {wanted}")
    print("e2e: admission LimitRange defaults applied", flush=True)


def _expected_priority_classes(root: Path) -> dict[str, Mapping[Any, Any]]:
    """The four classes of the add-on template, the single source of the values."""
    text = (root / pt.PRIORITY_FILE).read_text(encoding="utf-8")
    docs = [d for d in pt._yaml().safe_load_all(text) if isinstance(d, dict)]
    problems = pt.priority_problems(docs)
    if problems:
        raise E2EError(f"{pt.PRIORITY_FILE}: " + "; ".join(problems))
    return {str(pt._dig(doc, "metadata", "name")): doc for doc in docs}


def _assert_priority_classes(session: Session) -> None:
    """E3: the live classes equal the add-on template; none is the default."""
    wanted = _expected_priority_classes(session.args.root)
    data = session.kube.json("get", "priorityclasses")
    live = {
        str(pt._dig(item, "metadata", "name")): item
        for item in data.get("items") or []
        if isinstance(item, dict)
    }
    problems = []
    for name, want in wanted.items():
        found = live.get(name)
        if found is None:
            problems.append(f"{name} is missing")
            continue
        for key, default in (
            ("value", None),
            ("preemptionPolicy", None),
            ("globalDefault", False),
        ):
            if found.get(key, default) != want.get(key):
                problems.append(f"{name}.{key}: {found.get(key, default)!r}")
    if problems:
        raise E2EError(
            "live PriorityClasses differ from the chart: " + "; ".join(problems)
        )
    print("e2e: live PriorityClasses equal the add-on template", flush=True)


def _prod_control_admission_only(session: Session) -> None:
    """AC1, admission only: an over-quota test pod is rejected at admission.

    The rejected pod never reaches the scheduler, so this cannot prove that
    nothing is preempted. Preemption safety comes from ``vilna-test`` having
    ``preemptionPolicy: Never`` and from the class order. The control only
    shows that the rejection leaves an existing prod pod untouched.
    """
    namespace = PROD_ADMISSION_NAMESPACE
    prod = _admission_pod(session, "np-t13-prod-ok", namespace, None)
    _expect_admitted(session, prod, "prod pod without a priority class")
    wait = ["--namespace", namespace, "wait", "--for=condition=Ready", "pod"]
    session.kube.run(
        *wait,
        "np-t13-prod-ok",
        f"--timeout={session.args.timeout}s",
        wait=session.args.timeout,
    )
    before = session.kube.json("--namespace", namespace, "get", "pod", "np-t13-prod-ok")
    over = _admission_pod(session, "np-t13-over")
    resources = {
        "requests": {"cpu": "2", "memory": "64Mi"},
        "limits": {"memory": "128Mi"},
    }
    over["spec"]["containers"][0]["resources"] = resources
    _expect_rejected(session, over, "exceeded quota: tenancy", "over-quota test pod")
    after = session.kube.json("--namespace", namespace, "get", "pod", "np-t13-prod-ok")
    same = pt._dig(before, "metadata", "uid") == pt._dig(after, "metadata", "uid")
    running = pt._dig(after, "status", "phase") == "Running"
    if not (same and running and not pt._dig(after, "metadata", "deletionTimestamp")):
        raise E2EError("admission-only control: the prod pod was replaced or stopped")
    print(
        "e2e: admission-only control: the prod pod kept its UID and Running", flush=True
    )


def _priority_admission(session: Session) -> None:
    """T13: the priority quotas, each rejection paired with an admitted control."""
    high = _admission_pod(session, "np-t13-high", priority="vilna-prod")
    _expect_rejected(
        session, high, "deny-other-priority", "test pod with priority vilna-prod"
    )
    none = _admission_pod(session, "np-t13-none", priority=None)
    _expect_rejected(session, none, "deny-other-priority", "unclassed test pod")
    platform = _admission_pod(
        session, "np-t13-plat", PROD_ADMISSION_NAMESPACE, "vilna-platform"
    )
    _expect_rejected(
        session, platform, "deny-platform-priority", "prod pod with vilna-platform"
    )
    _prod_control_admission_only(session)


def _admission(session: Session) -> None:
    """T13: PSA, quota and priority rejections, each with an admitted control."""
    ok = _admission_pod(session, "np-t13-ok")
    ok["spec"]["containers"][0].pop("resources", None)
    _expect_admitted(session, ok, "restricted pod without resources")
    _check_defaults(session)
    bad = _admission_pod(session, "np-t13-priv")
    bad["spec"]["containers"][0]["securityContext"] = {"privileged": True}
    _expect_rejected(session, bad, "violates PodSecurity", "privileged pod")
    _expect_admitted(
        session, _service(session, "np-t13-ip", "ClusterIP"), "ClusterIP service"
    )
    for kind, key in (("NodePort", "nodeports"), ("LoadBalancer", "loadbalancers")):
        service = _service(session, f"np-t13-{key}", kind)
        _expect_rejected(session, service, f"services.{key}", f"{kind} service")
    _priority_admission(session)


# ------------------------------------------------------------ stand-ins (docker)


def _create_network(session: Session) -> str:
    """Create the TEST-NET-2 network on the first free /28; return its base address."""
    last = "no candidate"
    for start in range(0, 256, 16):
        argv = ["network", "create", "--subnet", f"{NETWORK_PREFIX}{start}/28"]
        argv += ["--label", session.label(), f"{session.args.run}-ext"]
        try:
            session.docker(*argv)
        except pt.ToolError as exc:
            last = str(exc)
            continue
        session.made.network = f"{session.args.run}-ext"
        return f"{NETWORK_PREFIX}{start + LISTENER_HOST}"
    raise E2EError(f"no free /28 in {NETWORK_PREFIX}0/24: {last}")


def _external_standin(session: Session) -> None:
    """A TEST-NET-2 listener on 80, 443 and 587 that the k3d node can reach."""
    run, made = session.args.run, session.made
    made.listener_ip = _create_network(session)
    name = f"{run}-ext-listener"
    argv = [
        "run",
        "-d",
        "--name",
        name,
        "--network",
        f"{run}-ext",
        "--ip",
        made.listener_ip,
    ]
    session.docker(
        *argv,
        "--label",
        session.label(),
        session.image,
        "sh",
        "-c",
        listen_script(EXTERNAL_PORTS),
    )
    made.containers.append(name)
    made.node = NODE_FORMAT.format(run=run)
    session.docker("network", "connect", f"{run}-ext", made.node)


def _link_local_standin(session: Session) -> None:
    """169.254.169.254 on the node loopback, inside the node network namespace."""
    name = f"{session.args.run}-linklocal"
    script = f"ip addr add {LINK_LOCAL_IP}/32 dev lo; {listen_script(LINK_LOCAL_PORTS)}"
    argv = ["run", "-d", "--name", name, "--network", f"container:{session.made.node}"]
    argv += ["--cap-add", "NET_ADMIN", "--label", session.label(), session.image]
    session.docker(*argv, "sh", "-c", script)
    session.made.containers.append(name)


def _ensure_namespaces(session: Session) -> None:
    for name in STANDIN_NAMESPACES:
        if session.kube.run(
            "get", "namespace", name, "--ignore-not-found", "-o", "name"
        ).strip():
            continue
        session.kube.run("create", "namespace", name)
        session.made.namespaces.append(name)


def _pod_ips(session: Session) -> dict[str, str]:
    selector = f"{RUN_LABEL}={session.args.run},!job-name"
    data = session.kube.json("get", "pods", "--all-namespaces", "-l", selector)
    found = {}
    for item in data.get("items") or []:
        meta = pt._dig(item, "metadata")
        found[f"{meta.get('namespace')}/{meta.get('name')}"] = pt._dig(
            item, "status", "podIP"
        )
    return {key: found.get(pod.ref) or "" for key, pod in PODS.items()}


def _monitoring_standin_policy(run: str) -> dict[str, Any]:
    """Open the monitoring stand-in, and only it, to every source.

    The monitoring add-on denies all traffic in its namespace. Without this rule
    every probe of the stand-in is blocked there, and the matrix could not show
    whether the policy of the tenant blocks it.
    """
    return {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {
            "name": PODS["obs"].name,
            "namespace": PODS["obs"].ns,
            "labels": {RUN_LABEL: run},
        },
        "spec": {
            "podSelector": {"matchLabels": {RUN_LABEL: run}},
            "policyTypes": ["Ingress"],
            "ingress": [{}],
        },
    }


def _start_pods(session: Session) -> dict[str, str]:
    objects = [
        pod_object(pod, session.image, session.args.run) for pod in PODS.values()
    ]
    objects.append(_monitoring_standin_policy(session.args.run))
    session.kube.run(*pt.APPLY, "-f", "-", input_text=_items(*objects))
    selector = f"{RUN_LABEL}={session.args.run},!job-name"
    wait = ["wait", "--for=condition=Ready", "pod", "--all-namespaces", "-l", selector]
    session.kube.run(
        *wait, f"--timeout={session.args.timeout}s", wait=session.args.timeout
    )
    ips = _pod_ips(session)
    missing = [key for key, ip in ips.items() if not ip]
    if missing:
        raise E2EError(f"probe pods without an IP: {', '.join(missing)}")
    return ips


# ------------------------------------------------------------------ probe matrix


def _address(session: Session, ips: Mapping[str, str], key: str) -> str:
    if key == EXTERNAL_KEY:
        return session.made.listener_ip
    return LINK_LOCAL_IP if key == LINK_LOCAL_KEY else ips[key]


def _command(session: Session, ips: Mapping[str, str], probe: Probe) -> str:
    if probe.dst == DNS_KEY:
        return "nslookup kubernetes.default.svc.cluster.local >/dev/null 2>&1"
    return (
        f"nc -z -w 3 {_address(session, ips, probe.dst)} {probe.port} >/dev/null 2>&1"
    )


def _exec_batch(session: Session, pod: Pod, commands: Sequence[str]) -> list[str]:
    """Run commands in parallel in one exec; return open or blocked for each."""
    parts = [
        f"({cmd} && echo {i}:{OPEN} || echo {i}:{BLOCKED}) &"
        for i, cmd in enumerate(commands)
    ]
    out = session.kube.run(
        "--namespace",
        pod.ns,
        "exec",
        pod.name,
        "--",
        "sh",
        "-c",
        " ".join(parts) + " wait",
    )
    states = dict(line.split(":", 1) for line in out.split() if ":" in line)
    if sorted(states) != sorted(str(i) for i in range(len(commands))):
        raise E2EError(f"{pod.ref}: unexpected probe output {out!r}")
    return [states[str(i)] for i in range(len(commands))]


def _by_source(probes: Sequence[Probe], wanted: Sequence[int]) -> dict[str, list[int]]:
    groups: dict[str, list[int]] = {}
    for index in wanted:
        groups.setdefault(probes[index].src, []).append(index)
    return groups


def _round(
    session: Session,
    ips: Mapping[str, str],
    probes: Sequence[Probe],
    wanted: Sequence[int],
) -> dict[int, str]:
    got = {}
    for src, indexes in _by_source(probes, wanted).items():
        commands = [_command(session, ips, probes[i]) for i in indexes]
        got.update(zip(indexes, _exec_batch(session, PODS[src], commands)))
    return got


def _converge(
    session: Session, ips: Mapping[str, str], probes: Sequence[Probe]
) -> dict[int, str]:
    """Retry the open probes every 2 s for up to 60 s until each connects."""
    deps = session.deps
    deadline = deps.monotonic() + CONVERGE_SECONDS
    pending = [i for i, probe in enumerate(probes) if probe.expect == OPEN]
    got: dict[int, str] = {}
    while True:
        got.update(_round(session, ips, probes, pending))
        pending = [i for i in pending if got[i] != OPEN]
        if not pending or deps.monotonic() >= deadline:
            return got
        deps.sleep(PROBE_RETRY_SECONDS)


def _negatives(
    session: Session, ips: Mapping[str, str], probes: Sequence[Probe]
) -> dict[int, str]:
    """Run each blocked probe three times; one connect marks it open."""
    wanted = [i for i, probe in enumerate(probes) if probe.expect == BLOCKED]
    got = {i: BLOCKED for i in wanted}
    for _ in range(NEGATIVE_ROUNDS):
        for index, state in _round(session, ips, probes, wanted).items():
            if state == OPEN:
                got[index] = OPEN
    return got


Result = tuple[str, str, str]


def _result(case: str, ref: str, target: str, expect: str, got: str) -> Result:
    """One matrix line: ``(expected, got, text)``."""
    text = f"e2e: netpol {ref} -> {target} expected={expect} got={got} case={case}"
    return expect, got, text


def _job_results(session: Session, ips: Mapping[str, str]) -> list[Result]:
    """Run the route and backup Jobs; each must complete (positive cases of T9)."""
    objects = [
        job_object(
            case, session.image, session.args.run, _address(session, ips, case[2])
        )
        for case in JOBS
    ]
    session.kube.run(*pt.APPLY, "-f", "-", input_text=_items(*objects))
    results = []
    for case, name, dst, port, _labels in JOBS:
        wait = ["--namespace", JOB_NAMESPACE, "wait", "--for=condition=complete"]
        try:
            session.kube.run(
                *wait,
                f"job/{name}",
                f"--timeout={JOB_WAIT_SECONDS}s",
                wait=JOB_WAIT_SECONDS,
            )
            got = OPEN
        except pt.ToolError:
            got = BLOCKED
        ref = f"{JOB_NAMESPACE}/job/{name}"
        results.append(_result(case, ref, f"{dst}:{port}", OPEN, got))
    return results


def _matrix(session: Session) -> None:
    """T2-T11: probe convergence, three-fold negatives and Jobs, with controls."""
    problems = unpaired(MATRIX)
    if problems:
        raise E2EError(f"negative probes without a positive control: {problems}")
    ips = _start_pods(session)
    got = {**_converge(session, ips, MATRIX), **_negatives(session, ips, MATRIX)}
    results = [
        _result(p.case, PODS[p.src].ref, p.target, p.expect, got[i])
        for i, p in enumerate(MATRIX)
    ]
    results += _job_results(session, ips)
    session.made.lines = [text for _expect, _got, text in results]
    for line in session.made.lines:
        print(line, flush=True)
    bad = [text for expect, state, text in results if expect != state]
    if bad:
        raise E2EError(f"{len(bad)} probe(s) differ from the expectation: {bad[0]}")
    print(f"e2e: netpol matrix passed ({len(results)} probes)", flush=True)


# ------------------------------------------------------------------- run and cleanup


def _delete(session: Session, kind: str, names: Sequence[str]) -> str:
    argv = ["delete", kind, *names, "--ignore-not-found", "--wait=false"]
    return str(session.kube.run(*argv))


def _cleanup_steps(session: Session) -> list[tuple[str, Callable[[], Any]]]:
    made, run = session.made, session.args.run
    steps: list[tuple[str, Callable[[], Any]]] = []
    for name in made.containers:
        steps.append(
            (f"docker rm {name}", lambda n=name: session.docker("rm", "-f", n))
        )
    if made.network:
        net = made.network
        steps.append(
            (
                "docker network disconnect",
                lambda: session.docker(
                    "network", "disconnect", "--force", net, made.node or ""
                ),
            )
        )
        steps.append(
            ("docker network rm", lambda: session.docker("network", "rm", net))
        )
    steps.append(
        (
            "delete probes",
            lambda: session.kube.run(
                *[
                    "delete",
                    "pods,jobs,services,networkpolicies",
                    "--all-namespaces",
                    "-l",
                ],
                f"{RUN_LABEL}={run}",
                "--ignore-not-found",
                "--wait=false",
            ),
        )
    )
    return steps


def _cleanup_objects(session: Session) -> list[tuple[str, Callable[[], Any]]]:
    made, steps = session.made, []
    if made.applications:
        apps = ["--namespace", pt.ARGOCD_NAMESPACE, *made.applications]
        steps.append(
            (
                "delete Applications",
                lambda: _delete(session, "applications.argoproj.io", apps),
            )
        )
    for kind, names in (
        ("namespace", made.namespaces),
        ("crd", [CRD_NAME] if made.crd else []),
    ):
        if names:
            steps.append(
                (f"delete {kind}", lambda k=kind, n=names: _delete(session, k, n))
            )
    return steps


def _cleanup(session: Session) -> list[str]:
    """Remove everything the run created; return the problems (never raises)."""
    problems = []
    for what, step in _cleanup_steps(session) + _cleanup_objects(session):
        try:
            step()
        except (pt.ToolError, OSError) as exc:
            problems.append(f"{what}: {exc}")
    return problems


def _source_state(session: Session) -> str:
    """The tested checkout: ``source HEAD <sha> (clean|dirty)``; never raises."""
    git = ["git", "-C", str(session.args.repo)]
    runner = _adapt(session.deps.runner)
    try:
        sha = pt._call(runner, [*git, "rev-parse", "HEAD"], timeout=60).stdout.strip()
        status = pt._call(runner, [*git, "status", "--porcelain"], timeout=60).stdout
    except (pt.ToolError, OSError) as exc:
        return f"source HEAD unknown ({exc})"
    return f"source HEAD {sha} ({'dirty' if status.strip() else 'clean'})"


def _write_artifacts(session: Session) -> None:
    out = session.args.artifacts
    out.mkdir(parents=True, exist_ok=True)
    skipped = [SKIP_LINE] if session.args.cluster != "k3d" else [NOT_RUN_LINE]
    body = session.made.lines or skipped
    head = (
        f"e2e: {_source_state(session)}; snapshot {session.args.sha}; "
        f"cluster {session.args.cluster}"
    )
    (out / "netpol.txt").write_text("\n".join([head, *body]) + "\n", encoding="utf-8")


def _discovery_case(session: Session) -> None:
    """S8.1: the ApplicationSet turns the fixture catalog into Applications."""
    base = session.args.repo / FIXTURE_REL / "src/services/releases"
    records = {
        path.parent.name: _yaml().safe_load(path.read_text(encoding="utf-8"))
        for path in sorted(base.glob("*/release.yaml"))
    }
    ps.discovery_case(session, records)


def _body(session: Session) -> None:
    _wait_tenancy(session)
    _check_identity(session)
    _ensure_namespaces(session)
    _project_cases(session)
    _discovery_case(session)
    _assert_priority_classes(session)
    _admission(session)
    if session.args.cluster != "k3d":
        print(SKIP_LINE, flush=True)
        return
    _external_standin(session)
    _link_local_standin(session)
    _matrix(session)


def run_e2e(args: E2EArgs, deps: Deps) -> None:
    """Run the tenancy phase; every stand-in is removed on every exit path."""
    kube = pt.Kube(
        args.kubectl,
        args.kubeconfig,
        _adapt(deps.runner),
        args.timeout,
        deps.sleep,
        deps.monotonic,
    )
    session = Session(args, deps, kube, _probe_image(args.repo))
    previous = {sig: signal.signal(sig, pt._on_signal) for sig in pt._EXIT_SIGNALS}
    problems: list[str] = []
    try:
        _body(session)
    finally:
        ignored = {
            sig: signal.signal(sig, signal.SIG_IGN) for sig in pt._TEARDOWN_SIGNALS
        }
        try:
            _write_artifacts(session)
            problems = _cleanup(session)
        finally:
            for sig, handler in ignored.items():
                signal.signal(sig, previous.get(sig, handler))
    if problems:
        raise ToolError("tenancy e2e cleanup failed: " + "; ".join(problems))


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
        root = Path(args.root)
        render = helm_render(args.helm, deps.runner, home, kube_version(root))
        return _emit(run_check(root, render, extras))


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


def _cmd_e2e(args: argparse.Namespace, deps: Deps) -> int:
    if args.timeout <= 0:
        raise UsageError("--timeout must be positive")
    run_e2e(
        E2EArgs(
            args.cluster,
            args.kubectl,
            args.kubeconfig,
            args.run_name,
            args.git_url,
            args.sha,
            Path(args.root),
            Path(args.repo),
            Path(args.artifacts),
            args.timeout,
        ),
        deps,
    )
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
    stage = sub.add_parser("stage")
    stage.add_argument("--root", required=True)
    stage.add_argument("--fixtures", required=True)
    stage.add_argument("--state", required=True)
    stage.add_argument("--helm")
    stage.add_argument("--append-source")
    e2e = sub.add_parser("e2e")
    for flag in ("kubectl", "kubeconfig", "run-name", "git-url", "sha", "root", "repo"):
        e2e.add_argument(f"--{flag}", required=True)
    e2e.add_argument("--artifacts", required=True)
    e2e.add_argument("--cluster", choices=("k3d", "kind"), required=True)
    e2e.add_argument("--timeout", type=int, default=pt.DEFAULT_TIMEOUT_SECONDS)
    return parser


_COMMANDS: dict[str, Callable[[argparse.Namespace, Deps], int]] = {
    "check": _cmd_check,
    "projects": _cmd_projects,
    "stage": _cmd_stage,
    "e2e": _cmd_e2e,
}


def main(argv: Sequence[str] | None = None, deps: Deps | None = None) -> int:
    """Run the CLI; side effects are injectable for tests."""
    args = _build_parser().parse_args(argv)
    try:
        return _COMMANDS[args.command](args, deps or Deps())
    except E2EError as exc:
        print(f"e2e failed: {exc}", file=sys.stderr)
        return 1
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (ToolError, pt.ToolError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
