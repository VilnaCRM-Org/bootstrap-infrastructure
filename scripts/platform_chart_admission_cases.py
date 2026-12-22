"""Admission cases for platform_chart_admission: one valid base, one change each.

Every denied case starts from the valid Deployment below and changes the one
field named by the case, so a case shows exactly what it breaks. The cases are
data, not manifest files, so no manifest scanner reads insecure samples.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

import platform_chart_admission as admission

DIGEST = "sha256:" + "a" * 64
RBAC_API = "rbac.authorization.k8s.io/v1"
NETWORKING = "networking.k8s.io/v1"
RBAC_GROUP = "rbac.authorization.k8s.io"
Docs = list[Any]
Change = Callable[[dict[str, Any]], Docs | None]


def base() -> dict[str, Any]:
    """Return a fresh, admitted Deployment."""
    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": "website", "namespace": "default"},
        "spec": {
            "replicas": 1,
            "selector": {"matchLabels": {"app": "website"}},
            "template": {
                "metadata": {"labels": {"app": "website"}},
                "spec": {
                    "automountServiceAccountToken": False,
                    "securityContext": {
                        "runAsNonRoot": True,
                        "seccompProfile": {"type": "RuntimeDefault"},
                    },
                    "containers": [
                        {
                            "name": "website",
                            "image": f"ghcr.io/vilnacrm-org/website@{DIGEST}",
                            "securityContext": {
                                "allowPrivilegeEscalation": False,
                                "readOnlyRootFilesystem": True,
                                "capabilities": {"drop": ["ALL"]},
                            },
                            "resources": {
                                "requests": {"cpu": "50m", "memory": "64Mi"},
                                "limits": {"memory": "128Mi"},
                            },
                        }
                    ],
                    "volumes": [{"name": "tmp", "emptyDir": {}}],
                },
            },
        },
    }


def base_service() -> dict[str, Any]:
    """Return a fresh, admitted ClusterIP Service."""
    return {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {"name": "website", "namespace": "default"},
        "spec": {
            "type": "ClusterIP",
            "selector": {"app": "website"},
            "ports": [{"name": "http", "port": 8080, "targetPort": "http"}],
        },
    }


def base_route() -> dict[str, Any]:
    """Return a fresh, admitted HTTPRoute to the edge Gateway."""
    return {
        "apiVersion": "gateway.networking.k8s.io/v1",
        "kind": "HTTPRoute",
        "metadata": {"name": "website", "namespace": "default"},
        "spec": {
            "parentRefs": [
                {
                    "group": "gateway.networking.k8s.io",
                    "kind": "Gateway",
                    "name": "edge",
                    "namespace": "edge",
                }
            ],
            "hostnames": ["example.com"],
            "rules": [
                {
                    "matches": [{"path": {"type": "PathPrefix", "value": "/"}}],
                    "backendRefs": [
                        {
                            "group": "",
                            "kind": "Service",
                            "name": "website",
                            "port": 8080,
                        }
                    ],
                }
            ],
        },
    }


def pod(doc: dict[str, Any]) -> dict[str, Any]:
    """Return the pod spec of the base Deployment."""
    return doc["spec"]["template"]["spec"]


def first(doc: dict[str, Any]) -> dict[str, Any]:
    """Return the first container of the base Deployment."""
    return pod(doc)["containers"][0]


def role(rules: Docs, name: str = "r") -> dict[str, Any]:
    """Return a Role in the release namespace."""
    return {
        "apiVersion": RBAC_API,
        "kind": "Role",
        "metadata": {"name": name, "namespace": "default"},
        "rules": rules,
    }


READ = {
    "apiGroups": ["discovery.k8s.io"],
    "resources": ["endpointslices"],
    "verbs": ["get", "list", "watch"],
}


def binding(ref: Any = None, subjects: Any = None) -> dict[str, Any]:
    """Return a RoleBinding; the defaults bind Role r to a local ServiceAccount."""
    default_ref = {"apiGroup": RBAC_GROUP, "kind": "Role", "name": "r"}
    default_subject = [{"kind": "ServiceAccount", "name": "w", "namespace": "default"}]
    return {
        "apiVersion": RBAC_API,
        "kind": "RoleBinding",
        "metadata": {"name": "b", "namespace": "default"},
        "roleRef": default_ref if ref is None else ref,
        "subjects": default_subject if subjects is None else subjects,
    }


def _edit(factory: Callable[[], dict[str, Any]], *path: Any, value: Any) -> Change:
    """Return a change that replaces ``docs`` with one edited fresh document."""

    def change(doc: dict[str, Any]) -> Docs:
        node = fresh = factory()
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value
        return [fresh]

    return change


def _service(*path: Any, value: Any) -> Change:
    return _edit(base_service, *path, value=value)


def _route(*path: Any, value: Any) -> Change:
    return _edit(base_route, *path, value=value)


def _set(path: tuple[str, ...], value: Any, target: str = "container") -> Change:
    def change(doc: dict[str, Any]) -> None:
        node = first(doc) if target == "container" else pod(doc)
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value

    return change


def _extra_container(key: str, **fields: Any) -> Change:
    def change(doc: dict[str, Any]) -> None:
        extra = copy.deepcopy(first(doc))
        extra.update(fields)
        pod(doc)[key] = [extra]

    return change


def _init_root(doc: dict[str, Any]) -> None:
    extra = copy.deepcopy(first(doc))
    extra["securityContext"]["runAsNonRoot"] = False
    pod(doc)["initContainers"] = [extra]


def _no_seccomp(doc: dict[str, Any]) -> None:
    del pod(doc)["securityContext"]["seccompProfile"]


def _wrapped_pod(doc: dict[str, Any]) -> Docs:
    spec: dict[str, Any] = {**pod(doc), "hostNetwork": True}
    hidden = {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": "p", "namespace": "kube-system"},
        "spec": spec,
    }
    spec["containers"][0]["securityContext"]["privileged"] = True
    return [{"apiVersion": "v1", "kind": "List", "items": [hidden]}]


def _manifest(api: str, kind: str, **fields: Any) -> Change:
    def change(doc: dict[str, Any]) -> Docs:
        meta = {"name": "x", "namespace": "default"}
        return [{"apiVersion": api, "kind": kind, "metadata": meta, **fields}]

    return change


def _docs(*items: Any) -> Change:
    return lambda doc: list(items)


def _rule(**fields: Any) -> Change:
    return _docs(role([{**READ, **fields}]))


# name -> (expected rule, change). A change returns replacement documents, or
# None to check the changed base Deployment.
DENIED: dict[str, tuple[str, Change]] = {
    "latest-tag": ("AD001", _set(("image",), "ghcr.io/vilnacrm-org/website:latest")),
    "tag-and-digest": (
        "AD001",
        _set(("image",), f"ghcr.io/vilnacrm-org/website:1.0.0@{DIGEST}"),
    ),
    "no-tag-no-digest": ("AD001", _set(("image",), "ghcr.io/vilnacrm-org/website")),
    "ephemeral-container-latest": (
        "AD001",
        _extra_container("ephemeralContainers", image="x:latest"),
    ),
    "init-container-latest": (
        "AD001",
        _extra_container("initContainers", image="x:latest"),
    ),
    "privilege-escalation": (
        "AD002",
        _set(("securityContext", "allowPrivilegeEscalation"), True),
    ),
    "privileged": ("AD002", _set(("securityContext", "privileged"), True)),
    "capabilities-added": (
        "AD002",
        _set(("securityContext", "capabilities", "add"), ["NET_ADMIN"]),
    ),
    "run-as-root-pod": (
        "AD002",
        _set(("securityContext", "runAsNonRoot"), False, "pod"),
    ),
    "run-as-non-root-container-false": (
        "AD002",
        _set(("securityContext", "runAsNonRoot"), False),
    ),
    "run-as-user-zero-container": (
        "AD002",
        _set(("securityContext", "runAsUser"), 0),
    ),
    "run-as-user-zero-pod": (
        "AD002",
        _set(("securityContext", "runAsUser"), 0, "pod"),
    ),
    "no-seccomp": ("AD002", _no_seccomp),
    "seccomp-unconfined-container": (
        "AD002",
        _set(("securityContext", "seccompProfile"), {"type": "Unconfined"}),
    ),
    "init-container-root": ("AD002", _init_root),
    "host-network": ("AD003", _set(("hostNetwork",), True, "pod")),
    "host-port": (
        "AD003",
        _set(("ports",), [{"containerPort": 8080, "hostPort": 80}]),
    ),
    "host-path": (
        "AD003",
        _set(("volumes",), [{"name": "h", "hostPath": {"path": "/"}}], "pod"),
    ),
    "no-memory-limit": ("AD004", _set(("resources",), {"requests": {"cpu": "50m"}})),
    "network-policy": (
        "AD005",
        _manifest(NETWORKING, "NetworkPolicy", spec={"podSelector": {}}),
    ),
    "cluster-role": ("AD005", _manifest(RBAC_API, "ClusterRole", rules=[])),
    "runtime-class": (
        "AD005",
        _manifest("node.k8s.io/v1", "RuntimeClass", handler="runsc"),
    ),
    "unknown-kind": ("AD005", _manifest(NETWORKING, "Ingress", spec={})),
    "wrong-api-version": ("AD005", _manifest("v1", "Deployment", spec={})),
    "list-wrapped-network-policy": (
        "AD005",
        _docs(
            {
                "apiVersion": "v1",
                "kind": "List",
                "items": [
                    {
                        "apiVersion": NETWORKING,
                        "kind": "NetworkPolicy",
                        "metadata": {"name": "open", "namespace": "default"},
                    }
                ],
            }
        ),
    ),
    "list-hides-privileged-host-pod-in-other-namespace": ("AD003", _wrapped_pod),
    "other-namespace": (
        "AD006",
        lambda doc: doc["metadata"].__setitem__("namespace", "kube-system"),
    ),
    "wildcard-role": ("AD007", _rule(apiGroups=["*"])),
    "role-wildcard-resource": ("AD007", _rule(resources=["*"])),
    "role-reads-secrets": ("AD007", _rule(apiGroups=[""], resources=["secrets"])),
    "role-writes-endpointslices": ("AD007", _rule(verbs=["get", "delete"])),
    "role-escalate-verb": (
        "AD007",
        _rule(apiGroups=[RBAC_GROUP], resources=["roles"], verbs=["escalate"]),
    ),
    "role-bind-verb": (
        "AD007",
        _rule(apiGroups=[RBAC_GROUP], resources=["clusterroles"], verbs=["bind"]),
    ),
    "role-non-resource-url": (
        "AD007",
        _docs(role([{"nonResourceURLs": ["/metrics"], "verbs": ["get"]}])),
    ),
    "role-resource-names": ("AD007", _rule(resourceNames=["x"])),
    "rolebinding-cluster-admin": (
        "AD007",
        _docs(
            binding({"apiGroup": RBAC_GROUP, "kind": "ClusterRole", "name": "admin"})
        ),
    ),
    "rolebinding-role-not-in-render": ("AD007", _docs(binding())),
    "rolebinding-user-subject": (
        "AD007",
        _docs(role([READ]), binding(subjects=[{"kind": "User", "name": "x"}])),
    ),
    "rolebinding-foreign-namespace-subject": (
        "AD007",
        _docs(
            role([READ]),
            binding(
                subjects=[
                    {"kind": "ServiceAccount", "name": "x", "namespace": "kube-system"}
                ]
            ),
        ),
    ),
    "platform-priority": (
        "AD008",
        _set(("priorityClassName",), "vilna-platform", "pod"),
    ),
    "pod-sysctls": (
        "AD002",
        _set(
            ("securityContext", "sysctls"),
            [{"name": "net.core.somaxconn", "value": "1"}],
            "pod",
        ),
    ),
    "pod-se-linux-options": (
        "AD002",
        _set(("securityContext", "seLinuxOptions"), {"type": "spc_t"}, "pod"),
    ),
    "pod-windows-options": (
        "AD002",
        _set(("securityContext", "windowsOptions"), {"hostProcess": True}, "pod"),
    ),
    "pod-app-armor-unconfined": (
        "AD002",
        _set(("securityContext", "appArmorProfile"), {"type": "Unconfined"}, "pod"),
    ),
    "container-app-armor-unconfined": (
        "AD002",
        _set(("securityContext", "appArmorProfile"), {"type": "Unconfined"}),
    ),
    "app-armor-annotation-unconfined": (
        "AD002",
        lambda doc: doc["spec"]["template"].__setitem__(
            "metadata",
            {"annotations": {admission.APPARMOR_ANNOTATION + "website": "unconfined"}},
        ),
    ),
    "proc-mount-unmasked": (
        "AD002",
        _set(("securityContext", "procMount"), "Unmasked"),
    ),
    "container-se-linux-options": (
        "AD002",
        _set(("securityContext", "seLinuxOptions"), {"type": "spc_t"}),
    ),
    "container-windows-host-process": (
        "AD002",
        _set(("securityContext", "windowsOptions"), {"hostProcess": True}),
    ),
    "runtime-class-name": ("AD002", _set(("runtimeClassName",), "gvisor", "pod")),
    "share-process-namespace": ("AD002", _set(("shareProcessNamespace",), True, "pod")),
    "unknown-container-key": (
        "AD002",
        _set(
            ("volumeDevices",),
            [],
        ),
    ),
    "host-users": ("AD003", _set(("hostUsers",), True, "pod")),
    "csi-volume": (
        "AD003",
        _set(("volumes",), [{"name": "c", "csi": {"driver": "x"}}], "pod"),
    ),
    "projected-service-account-token": (
        "AD003",
        _set(
            ("volumes",),
            [
                {
                    "name": "v",
                    "projected": {"sources": [{"serviceAccountToken": {"path": "t"}}]},
                }
            ],
            "pod",
        ),
    ),
    "service-load-balancer": ("AD010", _service("spec", "type", value="LoadBalancer")),
    "service-node-port-type": ("AD010", _service("spec", "type", value="NodePort")),
    "service-external-ips": (
        "AD010",
        _service("spec", "externalIPs", value=["1.2.3.4"]),
    ),
    "service-node-port": (
        "AD010",
        _service("spec", "ports", value=[{"port": 80, "nodePort": 30000}]),
    ),
    "service-external-name": (
        "AD010",
        _service("spec", "externalName", value="x.example"),
    ),
    "service-load-balancer-ip": (
        "AD010",
        _service("spec", "loadBalancerIP", value="1.2.3.4"),
    ),
    "service-cluster-ip-fixed": (
        "AD010",
        _service("spec", "clusterIP", value="10.0.0.5"),
    ),
    "route-wildcard-host": (
        "AD010",
        _route("spec", "hostnames", value=["*.example.com"]),
    ),
    "route-no-hosts": ("AD010", _route("spec", "hostnames", value=[])),
    "route-foreign-backend": (
        "AD010",
        _route(
            "spec",
            "rules",
            0,
            "backendRefs",
            value=[{"name": "argocd-server", "namespace": "argocd", "port": 80}],
        ),
    ),
    "route-no-backends": ("AD010", _route("spec", "rules", 0, "backendRefs", value=[])),
    "route-other-gateway": (
        "AD010",
        _route("spec", "parentRefs", value=[{"name": "other", "namespace": "edge"}]),
    ),
    "route-both-gateways": (
        "AD010",
        _route(
            "spec",
            "parentRefs",
            value=[
                {"name": "edge", "namespace": "edge"},
                {"name": "edge-load", "namespace": "edge"},
            ],
        ),
    ),
    "route-gateway-in-own-namespace": (
        "AD010",
        _route("spec", "parentRefs", value=[{"name": "edge"}]),
    ),
    "route-no-parents": ("AD010", _route("spec", "parentRefs", value=[])),
    "route-request-mirror": (
        "AD010",
        _route(
            "spec",
            "rules",
            0,
            "filters",
            value=[
                {
                    "type": "RequestMirror",
                    "requestMirror": {"backendRef": {"name": "x", "port": 1}},
                }
            ],
        ),
    ),
    "route-extension-ref": (
        "AD010",
        _route(
            "spec",
            "rules",
            0,
            "filters",
            value=[
                {
                    "type": "ExtensionRef",
                    "extensionRef": {"group": "g", "kind": "k", "name": "n"},
                }
            ],
        ),
    ),
    "route-backend-filters": (
        "AD010",
        _route(
            "spec",
            "rules",
            0,
            "backendRefs",
            value=[{"name": "website", "port": 8080, "filters": []}],
        ),
    ),
    "route-unknown-key": ("AD010", _route("spec", "rules", 0, "timeouts", value={})),
    "list-items-not-a-list": (
        "AD009",
        _docs({"apiVersion": "v1", "kind": "List", "items": "x"}),
    ),
    "list-nested-bad-items": (
        "AD009",
        _docs(
            {
                "apiVersion": "v1",
                "kind": "List",
                "items": [{"apiVersion": "v1", "kind": "List", "items": ["x"]}],
            }
        ),
    ),
    "containers-not-a-list": ("AD009", _set(("containers",), "x", "pod")),
    "workload-without-pod-spec": (
        "AD009",
        _docs({"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {}}),
    ),
}


def denied_documents(name: str) -> Docs:
    """Return the documents of one denied case."""
    _, change = DENIED[name]
    doc = base()
    replaced = change(doc)
    return [doc] if replaced is None else replaced


def check_cases(namespace: str = "default") -> list[admission.Finding]:
    """Check the valid base and that each denied case hits its expected rule."""
    valid = [base(), base_service(), base_route()]
    found = admission.check_documents(valid, namespace=namespace)
    for name, (rule, _) in DENIED.items():
        got = {
            item.rule
            for item in admission.check_documents(
                denied_documents(name), namespace=namespace
            )
        }
        if rule not in got:
            message = f"expected {rule}, got {sorted(got) or 'no denial'}"
            found.append(admission.Finding("AD000", name, message))
    return found
