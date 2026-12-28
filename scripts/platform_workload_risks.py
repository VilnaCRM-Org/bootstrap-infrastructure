"""What a platform workload lacks (GR006, GR007 of ``platform_guardrails``).

``workload_risks`` names every property that a container or its pod does not have, for
each object that ``platform_workloads`` reads as pods.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from math import ceil
from typing import Any

import service_render_rules as rules
from platform_workloads import PROBES, Object, Workload, dig, entries, is_unknown, read

TOKEN_PATH = "/var/run/secrets/kubernetes.io/serviceaccount"  # nosec B105
HOSTNAME = "kubernetes.io/hostname"
# A quantity such as `0`, `0m` or `0.0Gi`: for Kubernetes the same as none.
NOTHING = re.compile(r"0+(\.0*)?[A-Za-z]*")
# What GR007 asks for; every other risk is one of GR006.
DISRUPTION = frozenset({"bad-budget", "no-budget", "no-spread", "single-replica"})


# ------------------------------------------------------------------------- GR006


def _is_set(value: Any) -> bool:
    return value is not None and not NOTHING.fullmatch(str(value))


def _resource_risks(container: Object) -> Iterator[str]:
    limits = dig(container, "resources", "limits") or {}
    # Kubernetes takes the limit for a request that is missing.
    wanted = {**limits, **(dig(container, "resources", "requests") or {})}
    for name in ("cpu", "memory"):
        if not _is_set(wanted.get(name)):
            yield f"{name}-request"
        if not _is_set(limits.get(name)):
            yield f"{name}-limit"


def _may_be_root(pod: Object, container: Object) -> bool:
    """Whether the kubelet would start the container as root."""

    def effective(key: str) -> Any:
        own = dig(container, "securityContext", key)
        return dig(pod, "securityContext", key) if own is None else own

    return effective("runAsNonRoot") is not True or effective("runAsUser") == 0


def _has_token(pod: Object, accounts: Mapping[str, Any]) -> bool:
    """Whether Kubernetes mounts the token of the account by itself.

    The pod decides, then the account, and nothing said means yes. A container with a
    volume of its own at the path gets no second one.
    """
    value = pod.get("automountServiceAccountToken")
    if value is None:
        value = accounts.get(str(pod.get("serviceAccountName") or "default"))
    containers = [*entries(pod.get("initContainers")), *entries(pod.get("containers"))]
    by_hand = all(
        TOKEN_PATH
        in [mount.get("mountPath") for mount in entries(item.get("volumeMounts"))]
        for item in containers
    )
    return value is not False and not by_hand


def _container_risks(pod: Object, container: Object, *, ends: bool) -> set[str]:
    found = {*_resource_risks(container)}
    if not ends:
        found |= {name for name in PROBES if not container.get(f"{name}Probe")}
    if _may_be_root(pod, container):
        found.add("root")
    return found


def _containers(pod: Object) -> Iterator[tuple[Object, bool]]:
    """Yield each container, and whether it ends before the pod is ready."""
    for item in entries(pod.get("initContainers")):
        # An init container that restarts always is a sidecar.
        yield item, item.get("restartPolicy") != "Always"
    for item in entries(pod.get("containers")):
        yield item, False


def _host_paths(pod: Object) -> set[str]:
    volumes = [item for item in entries(pod.get("volumes")) if "hostPath" in item]
    return {f"host-path:{dig(item, 'hostPath', 'path')}" for item in volumes}


def _pod_risks(workload: Workload, accounts: Mapping[str, Any]) -> set[str]:
    pod, settled, made = workload.pod, workload.settled, workload.made
    risks = _host_paths(pod)
    if not entries(pod.get("containers")):
        risks.add("no-containers")
    for item, ends in _containers(pod):
        name = item.get("name")
        by_operator = settled if made is None or name in made else frozenset()
        found = _container_risks(pod, item, ends=ends) - by_operator
        risks |= {f"{risk}:{name}" for risk in found}
    if "token" not in settled and _has_token(pod, accounts):
        risks.add("token")
    return risks


# ------------------------------------------------------------------------- GR007


def _allowed(budget: Object, replicas: int) -> int:
    """Return how many of the pods may leave at the same time when all are ready."""

    def number(value: Any) -> int:
        text = str(value)
        if text.endswith("%"):
            return ceil(int(text[:-1]) * replicas / 100)
        return int(text)

    spec = budget.get("spec") or {}
    if spec.get("maxUnavailable") is not None:
        return number(spec["maxUnavailable"])
    return replicas - number(spec.get("minAvailable") or 0)


def _selects(selector: Any, labels: Object) -> bool:
    """Whether a selector finds the pod. One that names nothing does not count."""
    selector = selector or {}
    wanted = selector.get("matchLabels") or {}
    expressions = entries(selector.get("matchExpressions"))
    return (
        bool(wanted or expressions)
        and all(labels.get(key) == value for key, value in wanted.items())
        and all(rules.expression_holds(item, labels) for item in expressions)
    )


def _spreads(workload: Workload) -> bool:
    """Whether a constraint spreads just these pods over the nodes."""
    return any(
        item.get("topologyKey") == HOSTNAME
        and _selects(item.get("labelSelector"), workload.labels)
        for item in entries(workload.pod.get("topologySpreadConstraints"))
    )


def _bad_budget(workload: Workload, own: Sequence[Object], replicas: int) -> bool:
    """Whether a drain waits for ever, or a budget protects a single pod."""
    # The eviction of a pod with two budgets always fails.
    if len(own) + workload.own_budget > 1:
        return True
    return any(replicas < 2 or _allowed(item, replicas) < 1 for item in own)


def _copy_risks(workload: Workload, own: Sequence[Object], replicas: int) -> set[str]:
    if replicas < 2:
        return {"single-replica"}
    risks = set() if own or workload.own_budget else {"no-budget"}
    return risks if _spreads(workload) else risks | {"no-spread"}


def _disruption_risks(
    workload: Workload, budgets: Sequence[Object], *, many: bool
) -> set[str]:
    """Return what makes the loss of one node an outage, or blocks a drain.

    ``many`` is false on a cluster of one node, where a second copy protects nothing.
    """
    replicas = workload.replicas
    if replicas is None:
        return set()
    own = [
        item
        for item in budgets
        if _selects(dig(item, "spec", "selector"), workload.labels)
    ]
    risks = _copy_risks(workload, own, replicas) if many else set()
    return risks | {"bad-budget"} if _bad_budget(workload, own, replicas) else risks


def _place(doc: Object, namespace: str) -> Any:
    return dig(doc, "metadata", "namespace") or namespace


def _risks(workload: Workload, near: Sequence[Object], *, many: bool) -> set[str]:
    """Judge one workload by itself and by the objects of its namespace."""
    accounts = {
        str(dig(item, "metadata", "name")): item.get("automountServiceAccountToken")
        for item in near
        if item.get("kind") == "ServiceAccount"
    }
    budgets = [item for item in near if item.get("kind") == "PodDisruptionBudget"]
    return _pod_risks(workload, accounts) | _disruption_risks(
        workload, budgets, many=many
    )


def workload_risks(
    docs: Sequence[Object], namespace: str, *, many: bool
) -> Iterator[tuple[Object, set[str]]]:
    """Yield each workload that lacks something, with what that is.

    ``namespace`` is the one of an object that names none.
    """
    for doc in docs:
        workload = read(doc)
        risks = {"unknown-kind"} if is_unknown(doc) else set()
        if workload:
            where = _place(doc, namespace)
            near = [item for item in docs if _place(item, namespace) == where]
            risks |= _risks(workload, near, many=many)
        if risks:
            yield doc, risks
