#!/usr/bin/env python3
"""Offline admission rules for a rendered service chart (S7.11).

The rules mirror what the cluster admits for a tenant namespace: images pinned
by digest, Pod Security ``restricted`` fields, a memory limit per container, no
cluster-scoped or tenancy-owned kinds and namespaced objects in the release
namespace. A consumer chart is checked with

    helm template NAME CHART --namespace NS > render.yaml
    python3 platform_chart_admission.py check render.yaml --namespace NS

Anything the checker cannot parse or does not recognise is a denial: only the
kinds in ALLOWED_KINDS pass, Lists are expanded, and RBAC is an allowlist.

The script needs only Python and PyYAML.
"""

from __future__ import annotations

import argparse
import itertools
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

IMAGE_DIGEST = re.compile(
    r"[a-z0-9][a-z0-9._-]*(:\d+)?(/[a-z0-9][a-z0-9._-]*)*@sha256:[0-9a-f]{64}",
    re.ASCII,  # \d must not match non-ASCII digits
)
PRIORITY_CLASSES = frozenset({"vilna-prod", "vilna-batch", "vilna-test"})
# (apiVersion, kind) pairs that pass. Anything else, including every
# cluster-scoped kind such as RuntimeClass, is denied.
APPS = "apps/v1"
NETWORKING = "networking.k8s.io/v1"
TENANCY_KINDS = frozenset(
    {
        ("v1", "Namespace"),
        ("v1", "ResourceQuota"),
        ("v1", "LimitRange"),
        (NETWORKING, "NetworkPolicy"),
    }
)
WORKLOAD_KINDS = frozenset(
    {
        ("v1", "Pod"),
        (APPS, "Deployment"),
        (APPS, "StatefulSet"),
        (APPS, "DaemonSet"),
        ("batch/v1", "Job"),
        ("batch/v1", "CronJob"),
        ("argoproj.io/v1alpha1", "Rollout"),
    }
)
ALLOWED_KINDS = WORKLOAD_KINDS | frozenset(
    {
        ("v1", "ServiceAccount"),
        ("v1", "ConfigMap"),
        ("v1", "Service"),
        ("gateway.networking.k8s.io/v1", "HTTPRoute"),
        ("autoscaling/v2", "HorizontalPodAutoscaler"),
        ("policy/v1", "PodDisruptionBudget"),
        ("monitoring.coreos.com/v1", "ServiceMonitor"),
        ("monitoring.coreos.com/v1", "PrometheusRule"),
        ("argoproj.io/v1alpha1", "AnalysisTemplate"),
        ("rbac.authorization.k8s.io/v1", "Role"),
        ("rbac.authorization.k8s.io/v1", "RoleBinding"),
    }
)
RBAC_GROUP = "rbac.authorization.k8s.io"
# The only (apiGroup, resource, verb) tuples a Role may grant: peerDiscovery.
ALLOWED_RULES = frozenset(
    ("discovery.k8s.io", "endpointslices", verb) for verb in ("get", "list", "watch")
)
RULE_KEYS = ("apiGroups", "resources", "verbs")
ALLOWED_VOLUMES = frozenset(
    {
        "name",
        "configMap",
        "csi",
        "downwardAPI",
        "emptyDir",
        "ephemeral",
        "persistentVolumeClaim",
        "projected",
        "secret",
    }
)
HOST_FIELDS = ("hostNetwork", "hostPID", "hostIPC")
CONTAINER_KEYS = ("initContainers", "containers", "ephemeralContainers")
SECCOMP_TYPES = frozenset({"RuntimeDefault", "Localhost"})
RULES = {
    "AD001": "image pinned by sha256 digest, never a tag or latest",
    "AD002": "Pod Security restricted container and pod fields, effective values",
    "AD003": "no host namespaces, host ports or non-restricted volume types",
    "AD004": "memory limit on every container",
    "AD005": "only allowlisted kinds; no cluster-scoped or tenancy-owned kind",
    "AD006": "namespaced objects live in the release namespace",
    "AD007": "RBAC allowlist: read endpointslices, bound to ServiceAccounts here",
    "AD008": "priorityClassName is one of the service classes",
    "AD009": "malformed or unrecognised structure",
}


@dataclass(frozen=True)
class Finding:
    """One denial, printed as ``AD0nn <object>: <message>``."""

    rule: str
    target: str
    message: str

    def render(self) -> str:
        """Return the stderr line for this finding."""
        return f"{self.rule} {self.target}: {self.message}"


def load_documents(text: str) -> list[dict[str, Any]]:
    """Parse a multi-document YAML stream into its mapping documents."""
    documents = [item for item in yaml.safe_load_all(text) if item is not None]
    for item in documents:
        if not isinstance(item, dict):
            raise ValueError("every YAML document must be a mapping")
    return documents


def _map(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _label(doc: dict[str, Any]) -> str:
    return f"{doc.get('kind', '?')}/{_map(doc.get('metadata')).get('name', '?')}"


def _expand_item(item: Any, found: list[Finding]) -> list[Any]:
    if not isinstance(item, dict):
        found.append(Finding("AD009", "document", "every item must be a mapping"))
        return []
    kind = item.get("kind")
    if not (isinstance(kind, str) and kind.endswith("List") and "items" in item):
        return [item]
    if not isinstance(item["items"], list):
        found.append(Finding("AD009", _label(item), "items must be a list"))
        return []
    return _expand(item["items"], found)


def _expand(items: Iterable[Any], found: list[Finding]) -> list[Any]:
    """Flatten ``*List`` documents recursively; a non-mapping item is a denial."""
    return [doc for item in items for doc in _expand_item(item, found)]


def _section(
    value: Any, target: str, name: str, found: list[Finding]
) -> dict[str, Any]:
    """Return an optional mapping field; a present non-mapping is a denial."""
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    found.append(Finding("AD009", target, f"{name} must be a mapping"))
    return {}


def _dig(doc: dict[str, Any], *path: str) -> dict[str, Any] | None:
    node: Any = doc
    for key in path:
        node = node.get(key) if isinstance(node, dict) else None
    return node if isinstance(node, dict) else None


def _pod_spec(doc: dict[str, Any]) -> dict[str, Any] | None:
    """Return the pod spec of a workload document, or None."""
    kind = doc.get("kind")
    if kind == "Pod":
        return _dig(doc, "spec")
    if kind == "CronJob":
        return _dig(doc, "spec", "jobTemplate", "spec", "template", "spec")
    return _dig(doc, "spec", "template", "spec")


def _security_problems(
    context: dict[str, Any],
    pod_context: dict[str, Any],
    name: str,
    found: list[Finding],
) -> list[str]:
    problems = []
    if context.get("allowPrivilegeEscalation") is not False:
        problems.append("allowPrivilegeEscalation must be false")
    if context.get("privileged"):
        problems.append("privileged must not be set")
    capabilities = _section(context.get("capabilities"), name, "capabilities", found)
    drop = capabilities.get("drop")
    if not (isinstance(drop, list) and "ALL" in drop):
        problems.append("capabilities.drop must contain ALL")
    if capabilities.get("add"):
        problems.append("capabilities.add must be empty")
    # The effective value is the container's when it sets one, else the pod's.
    effective = context if "runAsNonRoot" in context else pod_context
    if effective.get("runAsNonRoot") is not True:
        problems.append("the effective runAsNonRoot must be exactly true")
    if _is_root_uid(context.get("runAsUser")):
        problems.append("runAsUser must not be 0")
    effective = context if "seccompProfile" in context else pod_context
    seccomp_type = _map(effective.get("seccompProfile")).get("type")
    if not (isinstance(seccomp_type, str) and seccomp_type in SECCOMP_TYPES):
        problems.append(
            "the effective seccompProfile must be RuntimeDefault or Localhost"
        )
    return problems


def _container_findings(
    target: str, container: dict[str, Any], pod_context: dict[str, Any]
) -> list[Finding]:
    name = f"{target} container {container.get('name', '?')}"
    found: list[Finding] = []
    context = _section(container.get("securityContext"), name, "securityContext", found)
    image = str(container.get("image", ""))
    if not IMAGE_DIGEST.fullmatch(image):
        message = f"image {image!r} must be repository@sha256:<64 hex>"
        found.append(Finding("AD001", name, message))
    problems = _security_problems(context, pod_context, name, found)
    found.extend(Finding("AD002", name, problem) for problem in problems)
    ports = container.get("ports")
    if isinstance(ports, list) and any(_map(port).get("hostPort") for port in ports):
        found.append(Finding("AD003", name, "hostPort must not be set"))
    resources = _section(container.get("resources"), name, "resources", found)
    limits = _section(resources.get("limits"), name, "resources.limits", found)
    if "memory" not in limits:
        found.append(Finding("AD004", name, "resources.limits.memory is required"))
    return found


def _is_root_uid(value: Any) -> bool:
    return type(value) is int and value == 0


def _volume_findings(target: str, pod: dict[str, Any]) -> list[Finding]:
    volumes = pod.get("volumes")
    if volumes is None:
        return []
    if not _list_of_mappings(volumes):
        return [Finding("AD009", target, "volumes must be a list of mappings")]
    found = []
    for volume in volumes:
        extra = sorted(str(key) for key in set(volume) - ALLOWED_VOLUMES)
        if extra:
            message = f"volume {volume.get('name', '?')} uses {extra[0]}; not allowed"
            found.append(Finding("AD003", target, message))
    return found


def _container_list_findings(
    target: str, pod: dict[str, Any], context: dict[str, Any]
) -> list[Finding]:
    found: list[Finding] = []
    for key in CONTAINER_KEYS:
        containers = pod.get(key)
        if containers is None:
            continue
        if not _list_of_mappings(containers):
            found.append(Finding("AD009", target, f"{key} must be a list of mappings"))
            continue
        for container in containers:
            found.extend(_container_findings(target, container, context))
    return found


def _list_of_mappings(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, dict) for item in value)


def _pod_findings(target: str, pod: dict[str, Any]) -> list[Finding]:
    found = [
        Finding("AD003", target, f"{field} must not be true")
        for field in HOST_FIELDS
        if pod.get(field)
    ]
    context = _section(pod.get("securityContext"), target, "securityContext", found)
    if _is_root_uid(context.get("runAsUser")):
        found.append(Finding("AD002", target, "pod runAsUser must not be 0"))
    found.extend(_volume_findings(target, pod))
    priority = pod.get("priorityClassName")
    if priority is not None and not (
        isinstance(priority, str) and priority in PRIORITY_CLASSES
    ):
        message = (
            f"priorityClassName {priority!r} must be one of {sorted(PRIORITY_CLASSES)}"
        )
        found.append(Finding("AD008", target, message))
    found.extend(_container_list_findings(target, pod, context))
    return found


def _rule_findings(target: str, rule: Any) -> list[Finding]:
    if not isinstance(rule, dict):
        return [Finding("AD009", target, "every rule must be a mapping")]
    found = [
        Finding("AD007", target, f"rule key {key!r} is not admitted")
        for key in sorted(str(item) for item in set(rule) - set(RULE_KEYS))
    ]
    for key in RULE_KEYS:
        values = rule.get(key)
        if not (
            isinstance(values, list)
            and values
            and all(isinstance(item, str) for item in values)
        ):
            message = f"rule {key} must be a non-empty list of strings"
            found.append(Finding("AD007", target, message))
    if found:
        return found
    for group, resource, verb in itertools.product(*(rule[key] for key in RULE_KEYS)):
        if (group, resource, verb) not in ALLOWED_RULES:
            message = (
                f"grants {verb} on {group or 'core'}/{resource}; only read access "
                "to discovery.k8s.io/endpointslices is admitted"
            )
            found.append(Finding("AD007", target, message))
    return found


def _role_findings(target: str, doc: dict[str, Any]) -> list[Finding]:
    rules = doc.get("rules")
    if rules is None:
        return []
    if not isinstance(rules, list):
        return [Finding("AD009", target, "rules must be a list")]
    return [item for rule in rules for item in _rule_findings(target, rule)]


def _binding_findings(
    target: str, doc: dict[str, Any], namespace: str, roles: set[Any]
) -> list[Finding]:
    found: list[Finding] = []
    ref = _section(doc.get("roleRef"), target, "roleRef", found)
    if ref.get("kind") != "Role" or ref.get("apiGroup") != RBAC_GROUP:
        found.append(Finding("AD007", target, "roleRef must be a rbac Role"))
    elif not (isinstance(ref.get("name"), str) and ref["name"] in roles):
        name = ref.get("name")
        message = f"Role {name!r} is not in this render, so its rules are unchecked"
        found.append(Finding("AD007", target, message))
    subjects = doc.get("subjects")
    if not isinstance(subjects, list) or not subjects:
        found.append(Finding("AD007", target, "subjects must be a non-empty list"))
        return found
    for subject in subjects:
        item = _map(subject)
        if item.get("kind") != "ServiceAccount" or item.get("namespace") != namespace:
            message = f"subject must be a ServiceAccount in namespace {namespace!r}"
            found.append(Finding("AD007", target, message))
    return found


def _identity(doc: dict[str, Any]) -> tuple[Any, Any]:
    return doc.get("apiVersion"), doc.get("kind")


def _document_findings(
    doc: dict[str, Any], namespace: str, allow_tenancy_kinds: bool, roles: set[str]
) -> list[Finding]:
    target = _label(doc)
    kind = doc.get("kind")
    identity = _identity(doc)
    if not _both_strings(identity) or not (
        identity in ALLOWED_KINDS or (allow_tenancy_kinds and identity in TENANCY_KINDS)
    ):
        message = f"{doc.get('apiVersion')} {kind} is not an admitted kind"
        return [Finding("AD005", target, message)]
    found: list[Finding] = []
    meta = _section(doc.get("metadata"), target, "metadata", found)
    if kind == "Namespace":
        if meta.get("name") != namespace:
            message = f"Namespace must be the release namespace {namespace!r}"
            found.append(Finding("AD006", target, message))
    elif meta.get("namespace") not in (None, namespace):
        message = f"namespace {meta['namespace']!r} must be {namespace!r}"
        found.append(Finding("AD006", target, message))
    if kind == "Role":
        found.extend(_role_findings(target, doc))
    if kind == "RoleBinding":
        found.extend(_binding_findings(target, doc, namespace, roles))
    if identity in WORKLOAD_KINDS:
        pod = _pod_spec(doc)
        if pod is None:
            found.append(Finding("AD009", target, "no pod spec found"))
        else:
            found.extend(_pod_findings(target, pod))
    return found


def _both_strings(value: Any) -> bool:
    return all(isinstance(item, str) for item in value)


def check_documents(
    documents: Iterable[Any],
    *,
    namespace: str,
    allow_tenancy_kinds: bool = False,
) -> list[Finding]:
    """Return every denial for the rendered documents.

    ``allow_tenancy_kinds`` admits Namespace, ResourceQuota, LimitRange and
    NetworkPolicy, as a client cluster without platform/tenancy renders them.
    """
    found: list[Finding] = []
    expanded = _expand(documents, found)
    roles = {
        name
        for doc in expanded
        if doc.get("kind") == "Role"
        for name in [_map(doc.get("metadata")).get("name")]
        if isinstance(name, str)
    }
    for doc in expanded:
        found.extend(_document_findings(doc, namespace, allow_tenancy_kinds, roles))
    return found


def _read(source: str) -> str:
    if source == "-":
        return sys.stdin.read()
    return Path(source).read_text(encoding="utf-8")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="platform_chart_admission")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="check rendered YAML; '-' reads stdin")
    check.add_argument("source")
    check.add_argument("--namespace", required=True)
    check.add_argument("--allow-tenancy-kinds", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI; return 1 on a denial, 2 on unreadable input."""
    args = _build_parser().parse_args(argv)
    try:
        found = check_documents(
            load_documents(_read(args.source)),
            namespace=args.namespace,
            allow_tenancy_kinds=args.allow_tenancy_kinds,
        )
    except (OSError, ValueError, yaml.YAMLError, TypeError, AttributeError) as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    for item in found:
        print(item.render(), file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
