#!/usr/bin/env python3
"""Prove and review the admission policies of the service namespaces (S6.5).

``review`` checks a live cluster before its policies change from Audit to Deny. It
sends every Role, RoleBinding and Service of the service namespaces back to the API
server as a server-side dry run, so the real policies judge the real objects and
nothing changes. Secrets are only listed by name; their content is never requested.
It fails when a policy is not active or an object breaks one.

``e2e`` is a phase of ``platform_tree.py e2e``: on the disposable k3d or kind cluster,
where the policies are in Deny mode, it tries objects that must be refused and objects
that must be admitted, and then runs the review.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import platform_tree as pt

RBAC_POLICY = "vilna-tenancy-rbac"
IPS_POLICY = "vilna-tenancy-externalips"
SECRETS_POLICY = "vilna-route-secrets"
POLICY_KIND = "ValidatingAdmissionPolicy"
SERVICE_NAMESPACES = ("get", "namespaces", "-l", "vilna.io/tier=service")
REVIEWED = ("roles", "rolebindings", "services")
NAMESPACE = "website-test"
OTHER_NAMESPACE = "default"
PROBE = "admission-probe"
RBAC_GROUP = "rbac.authorization.k8s.io"
PROTECTED = (
    ("networking.k8s.io", "networkpolicies"),
    ("", "resourcequotas"),
    ("", "limitranges"),
    (RBAC_GROUP, "roles"),
    (RBAC_GROUP, "rolebindings"),
)
WRITE_VERBS = (
    "create",
    "update",
    "patch",
    "delete",
    "deletecollection",
    "bind",
    "escalate",
    "*",
)
TRAEFIK = {"kind": "ServiceAccount", "name": "traefik", "namespace": "edge"}
OWN = {"kind": "ServiceAccount", "name": "website", "namespace": NAMESPACE}
POLL_SECONDS = 2.0


@dataclass(frozen=True)
class Deps:
    """Injectable side effects."""

    runner: pt.Runner = pt._run
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic


@dataclass(frozen=True)
class Case:
    """One object and the policy that must refuse it; ``""`` when it is admitted."""

    name: str
    policy: str
    object: dict[str, Any]


def _meta(name: str, namespace: str) -> dict[str, Any]:
    return {"name": name, "namespace": namespace}


def role(group: str, resource: str, *verbs: str) -> dict[str, Any]:
    """Return a Role with one rule."""
    rule = {"apiGroups": [group], "resources": [resource], "verbs": list(verbs)}
    return {
        "apiVersion": f"{RBAC_GROUP}/v1",
        "kind": "Role",
        "metadata": _meta(PROBE, NAMESPACE),
        "rules": [rule],
    }


def binding(
    kind: str,
    target: str,
    subjects: Sequence[Mapping[str, str]] = (OWN,),
    *,
    name: str = PROBE,
    namespace: str = NAMESPACE,
) -> dict[str, Any]:
    """Return a RoleBinding to one Role or ClusterRole."""
    return {
        "apiVersion": f"{RBAC_GROUP}/v1",
        "kind": "RoleBinding",
        "metadata": _meta(name, namespace),
        "roleRef": {"apiGroup": RBAC_GROUP, "kind": kind, "name": target},
        "subjects": [dict(item) for item in subjects],
    }


def service(*external: str, namespace: str = NAMESPACE) -> dict[str, Any]:
    """Return a ClusterIP Service, with ``externalIPs`` when addresses are given."""
    spec: dict[str, Any] = {"selector": {"app": PROBE}, "ports": [{"port": 80}]}
    if external:
        spec["externalIPs"] = list(external)
    meta = _meta(PROBE, namespace)
    return {"apiVersion": "v1", "kind": "Service", "metadata": meta, "spec": spec}


def secret(namespace: str = NAMESPACE) -> dict[str, Any]:
    """Return a Secret without data."""
    meta = _meta(PROBE, namespace)
    return {"apiVersion": "v1", "kind": "Secret", "metadata": meta, "type": "Opaque"}


def _role_cases() -> Iterator[Case]:
    read = ("get", "list", "watch")
    endpoints = role("discovery.k8s.io", "endpointslices", *read)
    yield Case("Role that reads EndpointSlices", "", endpoints)
    yield Case("Role without rules", "", {**endpoints, "rules": []})
    for group, resource in PROTECTED:
        yield Case(f"Role that reads {resource}", "", role(group, resource, *read))
        for verb in WRITE_VERBS:
            forbidden = role(group, resource, "get", verb)
            yield Case(f"Role with {verb} on {resource}", RBAC_POLICY, forbidden)
    status = role("", "resourcequotas/status", "patch")
    yield Case("Role that patches a quota status", RBAC_POLICY, status)
    yield Case("Role on every resource", RBAC_POLICY, role("", "*", "get"))
    yield Case("Role on every status", RBAC_POLICY, role("apps", "*/status", "get"))
    yield Case("Role on every API group", RBAC_POLICY, role("*", "pods", "get"))
    second = role("", "limitranges", "delete")
    second["rules"].insert(0, endpoints["rules"][0])
    yield Case("Role whose second rule deletes", RBAC_POLICY, second)


def _binding_cases() -> Iterator[Case]:
    yield Case("RoleBinding to a Role", "", binding("Role", PROBE))
    yield Case("RoleBinding to view", "", binding("ClusterRole", "view"))
    for name in ("edit", "admin", "cluster-admin"):
        item = binding("ClusterRole", name)
        yield Case(f"RoleBinding to {name}", RBAC_POLICY, item)
    outside = binding("ClusterRole", "admin", namespace=OTHER_NAMESPACE)
    yield Case("RoleBinding to admin outside the service namespaces", "", outside)
    edge = "edge-traefik"
    for env in ("test", "prod"):
        item = binding("ClusterRole", f"{edge}-{env}", [TRAEFIK], name=edge)
        yield Case(f"RoleBinding of Traefik to {edge}-{env}", "", item)
    for what, subjects, name, target in (
        ("another subject", [OWN], edge, f"{edge}-test"),
        ("a second subject", [TRAEFIK, OWN], edge, f"{edge}-test"),
        ("no subject", [], edge, f"{edge}-test"),
        ("another name", [TRAEFIK], PROBE, f"{edge}-test"),
        ("another ClusterRole", [TRAEFIK], edge, "admin"),
    ):
        item = binding("ClusterRole", target, subjects, name=name)
        yield Case(f"RoleBinding of Traefik with {what}", RBAC_POLICY, item)


def _service_cases() -> Iterator[Case]:
    yield Case("Service", "", service())
    yield Case("Service with externalIPs", IPS_POLICY, service("198.51.100.7"))
    outside = service("198.51.100.7", namespace=OTHER_NAMESPACE)
    yield Case("Service with externalIPs outside the service namespaces", "", outside)


def _secret_cases() -> Iterator[Case]:
    yield Case("Secret in a route namespace", SECRETS_POLICY, secret())
    outside = secret(OTHER_NAMESPACE)
    yield Case("Secret outside the route namespaces", "", outside)


def cases() -> list[Case]:
    """Return every case of the e2e."""
    kinds = (_role_cases, _binding_cases, _service_cases, _secret_cases)
    return [case for kind in kinds for case in kind()]


# ------------------------------------------------------------------ API server


def _dry_run(kube: pt.Kube, verb: str, item: Mapping[str, Any]) -> tuple[bool, str]:
    """Send ``item`` as a server-side dry run; return success and what kubectl said."""
    argv = [kube.kubectl, "--kubeconfig", str(kube.kubeconfig)]
    argv += [verb, "--dry-run=server", "-f", "-"]
    stdio = pt.Stdio(input_text=json.dumps(item))
    try:
        done = pt._call(kube.runner, argv, timeout=kube.timeout, stdio=stdio)
    except pt.ToolError as exc:
        return False, str(exc)
    return True, done.stderr or ""


def _violations(kube: pt.Kube, verb: str, item: Mapping[str, Any]) -> list[str]:
    """Return the lines in which a policy names ``item``, as a warning or a refusal.

    Any other failure is an error, because it says nothing about the policies.
    """
    admitted, text = _dry_run(kube, verb, item)
    lines = [line.strip() for line in text.splitlines() if POLICY_KIND in line]
    if not admitted and not lines:
        raise pt.ToolError(f"cannot check {_label(item)}: {text}")
    return lines


def _label(item: Mapping[str, Any]) -> str:
    namespace, name = (pt._dig(item, "metadata", key) for key in ("namespace", "name"))
    return f"{namespace}/{item.get('kind')}/{name}"


def _tenancy_probes(namespace: str) -> list[tuple[str, dict[str, Any]]]:
    return [
        (RBAC_POLICY, binding("ClusterRole", "admin", namespace=namespace)),
        (IPS_POLICY, service("198.51.100.7", namespace=namespace)),
    ]


def _require_active(
    kube: pt.Kube, namespace: str, probes: Sequence[tuple[str, dict[str, Any]]]
) -> None:
    """Fail unless each policy reacts to an object that breaks it."""
    for policy, item in probes:
        if not any(policy in line for line in _violations(kube, "create", item)):
            raise pt.E2EError(f"{policy} is not active in namespace {namespace}")


def _route_namespaces(kube: pt.Kube) -> list[str]:
    """Return the existing namespaces that the Secret policy selects."""
    policy = kube.json("get", "validatingadmissionpolicies", SECRETS_POLICY)
    selector = pt._dig(policy, "spec", "matchConstraints", "namespaceSelector")
    names = [
        name
        for item in pt._dig(selector, "matchExpressions") or []
        for name in item.get("values") or []
    ]
    listed = kube.json("get", "namespaces").get("items") or []
    existing = {pt._dig(item, "metadata", "name") for item in listed}
    return [name for name in names if name in existing]


def _review_secrets(kube: pt.Kube) -> list[str]:
    """Return one line per Secret in a route namespace.

    ``get`` without ``-o`` asks the API server for a table, which holds names, types
    and sizes but no data.
    """
    found = []
    for namespace in _route_namespaces(kube):
        _require_active(kube, namespace, [(SECRETS_POLICY, secret(namespace))])
        table = kube.run("--namespace", namespace, "get", "secrets", "--no-headers")
        names = [line.split()[0] for line in table.splitlines() if line.strip()]
        found += [
            f"{namespace}/Secret/{name}: {SECRETS_POLICY} allows it only with an "
            "exemption"
            for name in names
        ]
        print(f"admission: {len(names)} Secrets in {namespace}", flush=True)
    return found


def review(kube: pt.Kube) -> list[str]:
    """Return one line per live object that breaks a policy."""
    return _review_tenancy(kube) + _review_secrets(kube)


def _review_tenancy(kube: pt.Kube) -> list[str]:
    listed = kube.json(*SERVICE_NAMESPACES).get("items") or []
    namespaces = [str(pt._dig(item, "metadata", "name")) for item in listed]
    if not namespaces:
        raise pt.E2EError("no namespace has the label vilna.io/tier=service")
    found = []
    for namespace in namespaces:
        _require_active(kube, namespace, _tenancy_probes(namespace))
        items = kube.json("--namespace", namespace, "get", ",".join(REVIEWED))
        objects = items.get("items") or []
        for item in objects:
            lines = _violations(kube, "replace", item)
            found += [f"{_label(item)}: {line}" for line in lines]
        print(f"admission: checked {len(objects)} objects in {namespace}", flush=True)
    return found


def _wait_active(kube: pt.Kube) -> None:
    """A new policy needs a few seconds before it judges requests."""
    probes = [*_tenancy_probes(NAMESPACE), (SECRETS_POLICY, secret())]
    end = kube.monotonic() + kube.timeout
    while True:
        try:
            _require_active(kube, NAMESPACE, probes)
            return
        except pt.E2EError:
            if kube.monotonic() >= end:
                raise
        kube.sleep(POLL_SECONDS)


def _check_case(kube: pt.Kube, case: Case, verb: str = "create") -> None:
    admitted, text = _dry_run(kube, verb, case.object)
    if case.policy:
        passed = not admitted and POLICY_KIND in text and case.policy in text
    else:
        passed = admitted
    if not passed:
        want = f"a refusal by {case.policy}" if case.policy else "no refusal"
        raise pt.E2EError(f"{case.name}: expected {want}, got {text!r}")
    print(f"admission: {case.name} {'admitted' if admitted else 'refused'}", flush=True)


def _check_update(kube: pt.Kube) -> None:
    """An admitted Role may not become a forbidden one."""
    allowed = role("discovery.k8s.io", "endpointslices", "get")
    kube.run(*pt.APPLY, "-f", "-", input_text=json.dumps(allowed))
    try:
        changed = role("networking.k8s.io", "networkpolicies", "update")
        case = Case("update of a Role to a forbidden rule", RBAC_POLICY, changed)
        _check_case(kube, case, "replace")
    finally:
        kube.run("--namespace", NAMESPACE, "delete", "role", PROBE, "--wait=false")


def run_e2e(kube: pt.Kube) -> list[str]:
    """Try every case, then review the objects that the platform itself created."""
    _wait_active(kube)
    for case in cases():
        _check_case(kube, case)
    _check_update(kube)
    return review(kube)


# ------------------------------------------------------------------------- CLI


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Admission policies (S6.5).")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("review", "e2e"):
        command = commands.add_parser(name)
        command.add_argument("--kubectl", default="kubectl")
        command.add_argument("--kubeconfig", required=True)
        command.add_argument("--timeout", type=int, default=60)
    return parser


def main(argv: Sequence[str] | None = None, deps: Deps | None = None) -> int:
    """Exit 0 when nothing breaks a policy, 1 when something does, 3 on a tool error."""
    args = _build_parser().parse_args(argv)
    deps = deps or Deps()
    kube = pt.Kube(
        args.kubectl,
        args.kubeconfig,
        deps.runner,
        args.timeout,
        deps.sleep,
        deps.monotonic,
    )
    try:
        found = review(kube) if args.command == "review" else run_e2e(kube)
    except pt.E2EError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except pt.ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    for line in found:
        print(f"violation: {line}", file=sys.stderr)
    if not found:
        print("admission: no object breaks a policy", flush=True)
    return 1 if found else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
