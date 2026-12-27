#!/usr/bin/env python3
"""Offline admission rules for a rendered service chart (S7.11).

The rules mirror what the cluster admits for a tenant namespace: images pinned
by digest, a memory limit per container, only the kinds a service chart needs,
objects in the release namespace, read-only EndpointSlice RBAC, ClusterIP
Services and HTTPRoutes that attach to the edge Gateway only. A consumer chart
is checked with

    helm template NAME CHART --namespace NS > render.yaml
    python3 platform_chart_admission.py check render.yaml --namespace NS

Pod Security coverage. The checker is an allowlist, stricter than the
``restricted`` profile: it admits only the pod, container, securityContext and
volume keys that the library renders, and it requires the restricted values for
privilege escalation, capabilities, runAsNonRoot, runAsUser, seccomp, AppArmor
and procMount. Host namespaces, hostPort, host-path and similar volumes,
sysctls, seLinuxOptions and windowsOptions are refused outright. It does not
model every field of the profile (for example the Windows-only rules), and
Pod Security admission on the cluster stays the enforcing control.

Anything the checker cannot parse or does not recognise is a denial, and
duplicate YAML keys are refused so that no other parser reads a document
differently. The script needs only Python and PyYAML and is one file a consumer
repository can copy.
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
        ("bitnami.com/v1alpha1", "SealedSecret"),
    }
)
RBAC_GROUP = "rbac.authorization.k8s.io"
# The only (apiGroup, resource, verb) tuples a Role may grant: peerDiscovery.
ALLOWED_RULES = frozenset(
    ("discovery.k8s.io", "endpointslices", verb) for verb in ("get", "list", "watch")
)
RULE_KEYS = ("apiGroups", "resources", "verbs")
# --- Rule tables: the evaluator below only compares objects with these. ---
HOST_FIELDS = ("hostNetwork", "hostPID", "hostIPC", "hostUsers")
POD_LISTS = ("initContainers", "containers", "ephemeralContainers")
POD_KEYS = frozenset(
    {
        *HOST_FIELDS,
        *POD_LISTS,
        "serviceAccountName",
        "automountServiceAccountToken",
        "enableServiceLinks",
        "terminationGracePeriodSeconds",
        "activeDeadlineSeconds",
        "securityContext",
        "topologySpreadConstraints",
        "priorityClassName",
        "volumes",
        "affinity",
        "tolerations",
        "nodeSelector",
        "restartPolicy",
        "imagePullSecrets",
        "hostname",
        "subdomain",
    }
)
POD_CONTEXT_KEYS = frozenset(
    {
        "runAsNonRoot",
        "runAsUser",
        "runAsGroup",
        "fsGroup",
        "fsGroupChangePolicy",
        "supplementalGroups",
        "seccompProfile",
        "appArmorProfile",
    }
)
CONTAINER_FIELDS = frozenset(
    {
        "name",
        "image",
        "imagePullPolicy",
        "command",
        "args",
        "env",
        "envFrom",
        "ports",
        "resources",
        "resizePolicy",
        "restartPolicy",
        "securityContext",
        "volumeMounts",
        "startupProbe",
        "readinessProbe",
        "livenessProbe",
        "lifecycle",
        "workingDir",
        "terminationMessagePath",
        "terminationMessagePolicy",
        "targetContainerName",
    }
)
CONTAINER_CONTEXT_KEYS = (POD_CONTEXT_KEYS - {"fsGroup", "fsGroupChangePolicy"}) | {
    "supplementalGroups",
    "allowPrivilegeEscalation",
    "capabilities",
    "privileged",
    "readOnlyRootFilesystem",
    "procMount",
}
VOLUME_KEYS = frozenset(
    {
        "name",
        "configMap",
        "downwardAPI",
        "emptyDir",
        "persistentVolumeClaim",
        "projected",
        "secret",
    }
)
PROJECTED_SOURCES = frozenset({"configMap", "downwardAPI", "secret"})
SECCOMP_TYPES = frozenset({"RuntimeDefault", "Localhost"})
APPARMOR_TYPES = frozenset({"RuntimeDefault", "Localhost"})
APPARMOR_ANNOTATION = "container.apparmor.security.beta.kubernetes.io/"
SERVICE_KEYS = frozenset(
    {
        "type",
        "selector",
        "ports",
        "clusterIP",
        "sessionAffinity",
        "internalTrafficPolicy",
        "ipFamilies",
        "ipFamilyPolicy",
        "publishNotReadyAddresses",
    }
)
SERVICE_PORT_KEYS = frozenset({"name", "port", "targetPort", "protocol", "appProtocol"})
# (name, namespace) of the platform Gateways: the visitors, and the synthetic load.
GATEWAYS = (("edge", "edge"), ("edge-load", "edge"))
GATEWAY_GROUP = "gateway.networking.k8s.io"
ROUTE_KEYS = frozenset({"parentRefs", "hostnames", "rules"})
PARENT_KEYS = frozenset({"group", "kind", "name", "namespace", "sectionName"})
ROUTE_RULE_KEYS = frozenset({"matches", "filters", "backendRefs"})
# The Middlewares of platform/tenancy/templates/shadow.yaml. They only check a token.
GUARD_MIDDLEWARES = frozenset({"shadow-guard", "synthetic-guard"})
FILTER_KEYS = {
    "RequestHeaderModifier": "requestHeaderModifier",
    "ResponseHeaderModifier": "responseHeaderModifier",
}
BACKEND_KEYS = frozenset({"group", "kind", "name", "namespace", "port", "weight"})
RULES = {
    "AD001": "image pinned by sha256 digest, never a tag or latest",
    "AD002": "Pod Security restricted fields: key allowlists and effective values",
    "AD003": "no host namespaces, host ports or volume types outside the allowlist",
    "AD004": "memory limit on every container",
    "AD005": "only allowlisted kinds; no cluster-scoped or tenancy-owned kind",
    "AD006": "namespaced objects live in the release namespace",
    "AD007": "RBAC allowlist: read endpointslices, bound to ServiceAccounts here",
    "AD008": "priorityClassName is one of the service classes",
    "AD009": "malformed or unrecognised structure, duplicate YAML keys",
    "AD010": "Services are ClusterIP; HTTPRoutes use explicit hosts, one edge Gateway "
    "and Services of the release namespace",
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


def _reject_duplicate_keys(text: str) -> None:
    """Raise ValueError for a mapping that repeats a scalar key."""
    seen: set[int] = set()
    pending: list[yaml.Node] = list(yaml.compose_all(text, Loader=yaml.SafeLoader))
    while pending:
        node = pending.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        if isinstance(node, yaml.SequenceNode):
            pending.extend(node.value)
        elif isinstance(node, yaml.MappingNode):
            _check_mapping_keys(node)
            pending.extend(child for pair in node.value for child in pair)


def _check_mapping_keys(node: yaml.MappingNode) -> None:
    keys: set[tuple[str, str]] = set()
    for key, _ in node.value:
        if not isinstance(key, yaml.ScalarNode) or key.tag.endswith(":merge"):
            continue
        if (key.tag, key.value) in keys:
            line = key.start_mark.line + 1
            raise ValueError(f"duplicate key {key.value!r} at line {line}")
        keys.add((key.tag, key.value))


def load_documents(text: str) -> list[dict[str, Any]]:
    """Parse a multi-document YAML stream into its mapping documents."""
    _reject_duplicate_keys(text)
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


def _pod_paths(kind: Any) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return the paths of the pod spec and of the pod metadata of a workload."""
    if kind == "Pod":
        return ("spec",), ("metadata",)
    base = ("spec", "jobTemplate", "spec") if kind == "CronJob" else ("spec",)
    return (*base, "template", "spec"), (*base, "template", "metadata")


def _unknown_keys(
    target: str, what: str, mapping: dict[Any, Any], allowed: frozenset[str], rule: str
) -> list[Finding]:
    extra = sorted(str(key) for key in set(mapping) - allowed)
    return [
        Finding(rule, target, f"{what} key {key!r} is not admitted") for key in extra
    ]


def _one_of(value: Any, allowed: frozenset[str]) -> bool:
    return isinstance(value, str) and value in allowed


def _items(value: Any, target: str, name: str, found: list[Finding]) -> list[Any]:
    """Return a list field; a present non-list is a denial."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    found.append(Finding("AD009", target, f"{name} must be a list"))
    return []


def _capability_problems(
    context: dict[str, Any], name: str, found: list[Finding]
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
    return problems


def _identity_problems(
    context: dict[str, Any], pod_context: dict[str, Any]
) -> list[str]:
    problems = []
    # The effective value is the container's when it sets one, else the pod's.
    effective = context if "runAsNonRoot" in context else pod_context
    if effective.get("runAsNonRoot") is not True:
        problems.append("the effective runAsNonRoot must be exactly true")
    if _is_root_uid(context.get("runAsUser")):
        problems.append("runAsUser must not be 0")
    effective = context if "seccompProfile" in context else pod_context
    if not _one_of(_map(effective.get("seccompProfile")).get("type"), SECCOMP_TYPES):
        problems.append(
            "the effective seccompProfile must be RuntimeDefault or Localhost"
        )
    return problems


def _security_problems(
    context: dict[str, Any],
    pod_context: dict[str, Any],
    name: str,
    found: list[Finding],
) -> list[str]:
    return [
        *_capability_problems(context, name, found),
        *_identity_problems(context, pod_context),
        *_context_value_problems(context),
    ]


def _context_value_problems(context: dict[str, Any]) -> list[str]:
    """Values of keys that a securityContext may carry but must not weaken."""
    problems = []
    if context.get("procMount", "Default") != "Default":
        problems.append("procMount must be Default")
    profile = context.get("appArmorProfile")
    if profile is not None and not _one_of(_map(profile).get("type"), APPARMOR_TYPES):
        problems.append("appArmorProfile must be RuntimeDefault or Localhost")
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
    found.extend(_unknown_keys(name, "container", container, CONTAINER_FIELDS, "AD002"))
    found.extend(
        _unknown_keys(name, "securityContext", context, CONTAINER_CONTEXT_KEYS, "AD002")
    )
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


def _projected_findings(target: str, volume: dict[str, Any]) -> list[Finding]:
    found: list[Finding] = []
    projected = _section(volume.get("projected"), target, "projected", found)
    for source in _items(projected.get("sources"), target, "projected.sources", found):
        if not isinstance(source, dict):
            found.append(Finding("AD009", target, "projected sources must be mappings"))
            continue
        found.extend(
            _unknown_keys(
                target, "projected source", source, PROJECTED_SOURCES, "AD003"
            )
        )
    return found


def _volume_findings(target: str, pod: dict[str, Any]) -> list[Finding]:
    volumes = pod.get("volumes")
    if volumes is None:
        return []
    if not _list_of_mappings(volumes):
        return [Finding("AD009", target, "volumes must be a list of mappings")]
    found = []
    for volume in volumes:
        what = f"volume {volume.get('name', '?')}"
        found.extend(_unknown_keys(target, what, volume, VOLUME_KEYS, "AD003"))
        if "projected" in volume:
            found.extend(_projected_findings(target, volume))
    return found


def _container_list_findings(
    target: str, pod: dict[str, Any], context: dict[str, Any]
) -> list[Finding]:
    found: list[Finding] = []
    for key in POD_LISTS:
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


def _annotation_findings(target: str, meta: dict[str, Any]) -> list[Finding]:
    found: list[Finding] = []
    annotations = _section(meta.get("annotations"), target, "annotations", found)
    for key, value in annotations.items():
        local = isinstance(value, str) and value.startswith("localhost/")
        if str(key).startswith(APPARMOR_ANNOTATION) and not (
            value == "runtime/default" or local
        ):
            message = f"annotation {key!r} must be runtime/default or localhost/..."
            found.append(Finding("AD002", target, message))
    return found


def _pod_findings(
    target: str, pod: dict[str, Any], meta: dict[str, Any]
) -> list[Finding]:
    found = [
        Finding("AD003", target, f"{field} must not be true")
        for field in HOST_FIELDS
        if pod.get(field)
    ]
    found.extend(_unknown_keys(target, "pod spec", pod, POD_KEYS, "AD002"))
    found.extend(_annotation_findings(target, meta))
    context = _section(pod.get("securityContext"), target, "securityContext", found)
    found.extend(
        _unknown_keys(target, "pod securityContext", context, POD_CONTEXT_KEYS, "AD002")
    )
    found.extend(
        Finding("AD002", target, f"pod {problem}")
        for problem in _context_value_problems(context)
    )
    if _is_root_uid(context.get("runAsUser")):
        found.append(Finding("AD002", target, "pod runAsUser must not be 0"))
    found.extend(_volume_findings(target, pod))
    priority = pod.get("priorityClassName")
    if priority is not None and not _one_of(priority, PRIORITY_CLASSES):
        message = (
            f"priorityClassName {priority!r} must be one of {sorted(PRIORITY_CLASSES)}"
        )
        found.append(Finding("AD008", target, message))
    found.extend(_container_list_findings(target, pod, context))
    return found


def _rule_shape_findings(target: str, rule: dict[Any, Any]) -> list[Finding]:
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
    return found


def _rule_findings(target: str, rule: Any) -> list[Finding]:
    if not isinstance(rule, dict):
        return [Finding("AD009", target, "every rule must be a mapping")]
    found = _rule_shape_findings(target, rule)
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


def _service_findings(target: str, doc: dict[str, Any]) -> list[Finding]:
    found: list[Finding] = []
    spec = _section(doc.get("spec"), target, "spec", found)
    found.extend(_unknown_keys(target, "Service spec", spec, SERVICE_KEYS, "AD010"))
    if spec.get("type", "ClusterIP") != "ClusterIP":
        message = f"Service type {spec['type']!r} must be ClusterIP"
        found.append(Finding("AD010", target, message))
    if spec.get("clusterIP", "None") != "None":
        found.append(Finding("AD010", target, "clusterIP may only be None"))
    for port in _items(spec.get("ports"), target, "ports", found):
        if isinstance(port, dict):
            found.extend(
                _unknown_keys(target, "Service port", port, SERVICE_PORT_KEYS, "AD010")
            )
        else:
            found.append(Finding("AD009", target, "Service ports must be mappings"))
    return found


def _parent_findings(target: str, refs: list[Any]) -> list[Finding]:
    found: list[Finding] = []
    if not refs:
        found.append(Finding("AD010", target, "parentRefs must name the edge Gateway"))
    if len({str(_map(ref).get("name")) for ref in refs}) > 1:
        # Visitors on the Gateway of the load would count as synthetic traffic.
        found.append(Finding("AD010", target, "parentRefs must name one Gateway only"))
    for ref in refs:
        item = _map(ref)
        found.extend(_unknown_keys(target, "parentRef", item, PARENT_KEYS, "AD010"))
        gateway = item.get("group", GATEWAY_GROUP) == GATEWAY_GROUP
        gateway = gateway and item.get("kind", "Gateway") == "Gateway"
        if (item.get("name"), item.get("namespace")) not in GATEWAYS or not gateway:
            message = "parentRefs may only name Gateway edge/edge or edge/edge-load"
            found.append(Finding("AD010", target, message))
    return found


def _hostname_findings(target: str, hosts: list[Any]) -> list[Finding]:
    if not hosts:
        return [Finding("AD010", target, "hostnames must list explicit hosts")]
    return [
        Finding("AD010", target, f"hostname {host!r} must be explicit, without *")
        for host in hosts
        if not isinstance(host, str) or not host or "*" in host
    ]


def _backend_findings(target: str, refs: list[Any], namespace: str) -> list[Finding]:
    found: list[Finding] = []
    if not refs:
        found.append(Finding("AD010", target, "every rule needs backendRefs"))
    for ref in refs:
        item = _map(ref)
        found.extend(_unknown_keys(target, "backendRef", item, BACKEND_KEYS, "AD010"))
        local = item.get("namespace", namespace) == namespace
        service = item.get("kind", "Service") == "Service"
        if not (local and service and item.get("group", "") == ""):
            message = f"backendRefs may only name Services of namespace {namespace!r}"
            found.append(Finding("AD010", target, message))
    return found


def _is_guard(item: Any) -> bool:
    """Return whether a filter is a guard of the shadow canary (S37.7, S37.8)."""
    ref = _map(_map(item).get("extensionRef"))
    kind = {key: ref.get(key) for key in ("group", "kind")}
    return (
        set(_map(item)) == {"type", "extensionRef"}
        and item["type"] == "ExtensionRef"
        and set(ref) == {"group", "kind", "name"}
        and kind == {"group": "traefik.io", "kind": "Middleware"}
        and _one_of(ref["name"], GUARD_MIDDLEWARES)
    )


def _filter_findings(target: str, filters: list[Any]) -> list[Finding]:
    found = []
    for item in filters:
        if _is_guard(item):
            continue
        kind = _map(item).get("type")
        allowed = {"type", FILTER_KEYS.get(kind, "") if isinstance(kind, str) else ""}
        if not _one_of(kind, frozenset(FILTER_KEYS)) or set(item) - allowed:
            message = f"filter {kind!r} must be a header modifier without other fields"
            found.append(Finding("AD010", target, message))
    return found


def _route_findings(target: str, doc: dict[str, Any], namespace: str) -> list[Finding]:
    found: list[Finding] = []
    spec = _section(doc.get("spec"), target, "spec", found)
    found.extend(_unknown_keys(target, "HTTPRoute spec", spec, ROUTE_KEYS, "AD010"))
    found.extend(
        _parent_findings(
            target, _items(spec.get("parentRefs"), target, "parentRefs", found)
        )
    )
    found.extend(
        _hostname_findings(
            target, _items(spec.get("hostnames"), target, "hostnames", found)
        )
    )
    for rule in _items(spec.get("rules"), target, "rules", found):
        item = _map(rule)
        found.extend(
            _unknown_keys(target, "route rule", item, ROUTE_RULE_KEYS, "AD010")
        )
        refs = _items(item.get("backendRefs"), target, "backendRefs", found)
        found.extend(_backend_findings(target, refs, namespace))
        filters = _items(item.get("filters"), target, "filters", found)
        found.extend(_filter_findings(target, filters))
    return found


def _namespace_findings(
    target: str, kind: Any, meta: dict[str, Any], namespace: str
) -> list[Finding]:
    if kind == "Namespace":
        if meta.get("name") != namespace:
            message = f"Namespace must be the release namespace {namespace!r}"
            return [Finding("AD006", target, message)]
    elif meta.get("namespace") not in (None, namespace):
        message = f"namespace {meta['namespace']!r} must be {namespace!r}"
        return [Finding("AD006", target, message)]
    return []


def _identity(doc: dict[str, Any]) -> tuple[Any, Any]:
    return doc.get("apiVersion"), doc.get("kind")


def _kind_findings(
    target: str, doc: dict[str, Any], namespace: str, roles: set[str]
) -> list[Finding]:
    kind = doc.get("kind")
    if kind == "Role":
        return _role_findings(target, doc)
    if kind == "RoleBinding":
        return _binding_findings(target, doc, namespace, roles)
    if kind == "Service":
        return _service_findings(target, doc)
    if kind == "HTTPRoute":
        return _route_findings(target, doc, namespace)
    return []


def _workload_findings(target: str, doc: dict[str, Any]) -> list[Finding]:
    spec_path, meta_path = _pod_paths(doc.get("kind"))
    pod = _dig(doc, *spec_path)
    if pod is None:
        return [Finding("AD009", target, "no pod spec found")]
    return _pod_findings(target, pod, _dig(doc, *meta_path) or {})


def _document_findings(
    doc: dict[str, Any], namespace: str, allow_tenancy_kinds: bool, roles: set[str]
) -> list[Finding]:
    target = _label(doc)
    identity = _identity(doc)
    if not _both_strings(identity) or not (
        identity in ALLOWED_KINDS or (allow_tenancy_kinds and identity in TENANCY_KINDS)
    ):
        message = f"{doc.get('apiVersion')} {doc.get('kind')} is not an admitted kind"
        return [Finding("AD005", target, message)]
    found: list[Finding] = []
    meta = _section(doc.get("metadata"), target, "metadata", found)
    found.extend(_namespace_findings(target, doc.get("kind"), meta, namespace))
    found.extend(_kind_findings(target, doc, namespace, roles))
    if identity in WORKLOAD_KINDS:
        found.extend(_workload_findings(target, doc))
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
