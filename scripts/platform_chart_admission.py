#!/usr/bin/env python3
"""Offline admission rules for a rendered service chart (S7.11).

The rules mirror what the cluster admits for a tenant namespace: images pinned
by digest, Pod Security ``restricted`` fields, a memory limit per container, no
cluster-scoped or tenancy-owned kinds and namespaced objects in the release
namespace. A consumer chart is checked with

    helm template NAME CHART --namespace NS \
        | python3 platform_chart_admission.py check - --namespace NS

The script needs only Python and PyYAML.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

IMAGE_DIGEST = re.compile(
    r"[a-z0-9][a-z0-9._-]*(:[0-9]+)?(/[a-z0-9][a-z0-9._-]*)*@sha256:[0-9a-f]{64}"
)
EXPECT_DENY = re.compile(r"# expect-deny: (AD\d{3})")
PRIORITY_CLASSES = frozenset({"vilna-prod", "vilna-batch", "vilna-test"})
TENANCY_KINDS = frozenset({"Namespace", "ResourceQuota", "LimitRange", "NetworkPolicy"})
DENIED_KINDS = frozenset(
    {
        "ClusterRole",
        "ClusterRoleBinding",
        "CustomResourceDefinition",
        "AppProject",
        "Application",
        "ApplicationSet",
        "PersistentVolume",
        "StorageClass",
        "PriorityClass",
        "IngressClass",
        "ValidatingAdmissionPolicy",
        "ValidatingAdmissionPolicyBinding",
        "ValidatingWebhookConfiguration",
        "MutatingWebhookConfiguration",
    }
)
RBAC_KINDS = frozenset({"Role", "RoleBinding"})
PROTECTED_RESOURCES = frozenset(
    {
        "networkpolicies",
        "resourcequotas",
        "limitranges",
        "roles",
        "rolebindings",
        "clusterroles",
        "clusterrolebindings",
    }
)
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
SECCOMP_TYPES = frozenset({"RuntimeDefault", "Localhost"})
RULES = {
    "AD001": "image pinned by sha256 digest, never a tag or latest",
    "AD002": "Pod Security restricted container and pod fields",
    "AD003": "no host namespaces, host ports or non-restricted volume types",
    "AD004": "memory limit on every container",
    "AD005": "no cluster-scoped kind and no tenancy-owned kind",
    "AD006": "namespaced objects live in the release namespace",
    "AD007": "no wildcard or protected-resource RBAC rule",
    "AD008": "priorityClassName is one of the service classes",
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


def _label(doc: dict[str, Any]) -> str:
    meta = doc.get("metadata") or {}
    return f"{doc.get('kind', '?')}/{meta.get('name', '?')}"


def _pod_spec(doc: dict[str, Any]) -> dict[str, Any] | None:
    """Return the pod spec of a workload document, or None."""
    spec = doc.get("spec") or {}
    kind = doc.get("kind")
    if kind == "Pod":
        return spec
    if kind == "CronJob":
        spec = (spec.get("jobTemplate") or {}).get("spec") or {}
    template = spec.get("template")
    if isinstance(template, dict) and isinstance(template.get("spec"), dict):
        return template["spec"]
    return None


def _containers(pod: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for key in ("initContainers", "containers"):
        found.extend(pod.get(key) or [])
    return found


def _container_findings(
    target: str, container: dict[str, Any], pod: dict[str, Any]
) -> list[Finding]:
    name = f"{target} container {container.get('name', '?')}"
    context = container.get("securityContext") or {}
    pod_context = pod.get("securityContext") or {}
    image = str(container.get("image", ""))
    findings = []
    if not IMAGE_DIGEST.fullmatch(image):
        findings.append(
            Finding(
                "AD001", name, f"image {image!r} must be repository@sha256:<64 hex>"
            )
        )
    problems = []
    if context.get("allowPrivilegeEscalation") is not False:
        problems.append("allowPrivilegeEscalation must be false")
    if context.get("privileged"):
        problems.append("privileged must not be set")
    capabilities = context.get("capabilities") or {}
    if "ALL" not in (capabilities.get("drop") or []):
        problems.append("capabilities.drop must contain ALL")
    if capabilities.get("add"):
        problems.append("capabilities.add must be empty")
    if not (context.get("runAsNonRoot") or pod_context.get("runAsNonRoot")):
        problems.append("runAsNonRoot must be true")
    seccomp = (context.get("seccompProfile") or pod_context.get("seccompProfile")) or {}
    if seccomp.get("type") not in SECCOMP_TYPES:
        problems.append("seccompProfile must be RuntimeDefault or Localhost")
    findings.extend(Finding("AD002", name, problem) for problem in problems)
    if any(port.get("hostPort") for port in container.get("ports") or []):
        findings.append(Finding("AD003", name, "hostPort must not be set"))
    limits = (container.get("resources") or {}).get("limits") or {}
    if "memory" not in limits:
        findings.append(Finding("AD004", name, "resources.limits.memory is required"))
    return findings


def _pod_findings(target: str, pod: dict[str, Any]) -> list[Finding]:
    findings = [
        Finding("AD003", target, f"{field} must not be true")
        for field in HOST_FIELDS
        if pod.get(field)
    ]
    for volume in pod.get("volumes") or []:
        extra = sorted(set(volume) - ALLOWED_VOLUMES)
        if extra:
            message = f"volume {volume.get('name', '?')} uses {extra[0]}; not allowed"
            findings.append(Finding("AD003", target, message))
    priority = pod.get("priorityClassName")
    if priority is not None and priority not in PRIORITY_CLASSES:
        message = (
            f"priorityClassName {priority!r} must be one of {sorted(PRIORITY_CLASSES)}"
        )
        findings.append(Finding("AD008", target, message))
    for container in _containers(pod):
        findings.extend(_container_findings(target, container, pod))
    return findings


def _rbac_findings(target: str, doc: dict[str, Any]) -> list[Finding]:
    findings = []
    for rule in doc.get("rules") or []:
        used = [
            value
            for key in ("apiGroups", "resources", "verbs")
            for value in rule.get(key) or []
        ]
        if "*" in used:
            findings.append(Finding("AD007", target, "a rule must not use a wildcard"))
        protected = sorted(PROTECTED_RESOURCES & set(rule.get("resources") or []))
        if protected:
            message = f"a rule must not grant {protected[0]}"
            findings.append(Finding("AD007", target, message))
    return findings


def _document_findings(
    doc: dict[str, Any], namespace: str, allow_tenancy_kinds: bool
) -> list[Finding]:
    target = _label(doc)
    kind = doc.get("kind")
    findings = []
    if kind in DENIED_KINDS or (kind in TENANCY_KINDS and not allow_tenancy_kinds):
        findings.append(Finding("AD005", target, f"kind {kind} is not admitted"))
    found = (doc.get("metadata") or {}).get("namespace")
    if kind not in TENANCY_KINDS and found not in (None, namespace):
        message = f"namespace {found!r} must be the release namespace {namespace!r}"
        findings.append(Finding("AD006", target, message))
    if kind in RBAC_KINDS:
        findings.extend(_rbac_findings(target, doc))
    pod = _pod_spec(doc)
    if pod is not None:
        findings.extend(_pod_findings(target, pod))
    return findings


def check_documents(
    documents: Iterable[dict[str, Any]],
    *,
    namespace: str,
    allow_tenancy_kinds: bool = False,
) -> list[Finding]:
    """Return every denial for the rendered documents.

    ``allow_tenancy_kinds`` admits Namespace, ResourceQuota, LimitRange and
    NetworkPolicy, as a client cluster without platform/tenancy renders them.
    """
    return [
        finding
        for doc in documents
        for finding in _document_findings(doc, namespace, allow_tenancy_kinds)
    ]


def check_fail_fixtures(directory: Path, *, namespace: str) -> list[Finding]:
    """Check that each fixture under ``directory`` is denied by its expected rule."""
    findings = []
    for path in sorted(directory.glob("*.yaml")):
        text = path.read_text(encoding="utf-8")
        header = EXPECT_DENY.match(text.splitlines()[0] if text else "")
        if header is None:
            findings.append(
                Finding("AD000", path.name, "line 1 must be '# expect-deny: ADnnn'")
            )
            continue
        denied = {
            item.rule
            for item in check_documents(load_documents(text), namespace=namespace)
        }
        if header.group(1) not in denied:
            message = f"expected {header.group(1)}, got {sorted(denied) or 'no denial'}"
            findings.append(Finding("AD000", path.name, message))
    return findings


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
    fixtures = sub.add_parser("fixtures", help="check the expect-deny fixtures")
    fixtures.add_argument("directory")
    fixtures.add_argument("--namespace", default="default")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI; return 1 on a denial, 2 on unreadable input."""
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "check":
            documents = load_documents(_read(args.source))
            found = check_documents(
                documents,
                namespace=args.namespace,
                allow_tenancy_kinds=args.allow_tenancy_kinds,
            )
        else:
            found = check_fail_fixtures(Path(args.directory), namespace=args.namespace)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for item in found:
        print(item.render(), file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
