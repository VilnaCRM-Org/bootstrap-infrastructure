"""What a platform workload lacks (GR006, GR007 of ``platform_guardrails``).

``workload_risks`` reads the rendered objects of one add-on and names, by object, every
property that a container or its pod does not have. A custom resource whose operator
creates the pods is read as such a pod; what the operator always sets is not asked for.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from math import ceil
from typing import Any

import service_render_rules as rules

Object = Mapping[Any, Any]
TOKEN_PATH = "/var/run/secrets/kubernetes.io/serviceaccount"  # nosec B105
HOSTNAME = "kubernetes.io/hostname"
PROBES = frozenset({"liveness", "readiness"})
ALL = PROBES | {"root", "token"}
# A quantity such as `0`, `0m` or `0.0Gi`: for Kubernetes the same as none.
NOTHING = re.compile(r"0+(\.0*)?[A-Za-z]*")
# Pods that end by themselves: no probes and no second copy.
ONE_OFF = frozenset({"Job", "CronJob", "Pod"})
# What GR007 asks for; every other risk is one of GR006.
DISRUPTION = frozenset({"bad-budget", "no-budget", "no-spread", "single-replica"})
# Kinds of the VictoriaMetrics operator, and what it sets by itself. Only VMSingle gets
# no liveness probe, and three have the sidecar that reloads the configuration.
VICTORIA = {
    "VMAgent": PROBES | {"root"},
    "VMAlert": PROBES | {"root"},
    "VMAlertmanager": PROBES | {"root"},
    "VMSingle": frozenset({"readiness", "root"}),
}
# The other kinds of these operators that make no pod. A kind in neither list is a
# finding until somebody has looked at what its operator makes of it.
NO_PODS = {
    "operator.victoriametrics.com": frozenset(
        {
            "VMAlertmanagerConfig",
            "VMNodeScrape",
            "VMPodScrape",
            "VMProbe",
            "VMRule",
            "VMScrapeConfig",
            "VMServiceScrape",
            "VMStaticScrape",
            "VMUser",
        }
    ),
    "postgresql.cnpg.io": frozenset(
        {
            "ClusterImageCatalog",
            "Database",
            "DatabaseRole",
            "ImageCatalog",
            "Publication",
            "ScheduledBackup",
            "Subscription",
        }
    ),
    "barmancloud.cnpg.io": frozenset(),
}
# A pod of these always exists, also when the manifest names no container.
BUILT_IN = frozenset(
    {
        ("apps/v1", "DaemonSet"),
        ("apps/v1", "Deployment"),
        ("apps/v1", "ReplicaSet"),
        ("apps/v1", "StatefulSet"),
        ("batch/v1", "CronJob"),
        ("batch/v1", "Job"),
        ("v1", "Pod"),
        ("v1", "ReplicationController"),
    }
)


@dataclass(frozen=True)
class Workload:
    """One pod template, and how many pods it gets."""

    pod: Object
    labels: Object = field(default_factory=dict)
    # None: the number is not ours to choose, as for a DaemonSet or a Job.
    replicas: int | None = None
    # What the operator sets, or what has no meaning for the kind.
    settled: frozenset[str] = frozenset()
    # The operator makes the PodDisruptionBudget.
    own_budget: bool = False
    # The containers that `settled` is about. None: all of them.
    made: frozenset[str] | None = None


def _dig(item: Any, *keys: str) -> Any:
    for key in keys:
        item = item.get(key) if isinstance(item, Mapping) else None
    return item


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _count(value: Any) -> int:
    return 1 if value is None else int(value)


def _with_own(made: Sequence[Object], own: Any) -> list[Object]:
    """Add the containers of the manifest to those that the operator makes.

    One with the name of a made container changes that one, as the operators do it.
    """
    patches = {item.get("name"): item for item in _list(own)}
    names = {item["name"] for item in made}
    changed = [{**item, **patches.get(item["name"], {})} for item in made]
    return changed + [item for name, item in patches.items() if name not in names]


def _victoria(doc: Object) -> Workload:
    kind, spec = str(doc["kind"]), doc.get("spec") or {}
    made: list[Object] = [{**spec, "name": kind.lower()}]
    if kind != "VMSingle":
        sidecar = {"name": "config-reloader"}
        made.append(sidecar | {"resources": spec.get("configReloaderResources")})
    containers = _with_own(made, spec.get("containers"))
    automount = not spec.get("disableAutomountServiceAccountToken")
    return Workload(
        {**spec, "containers": containers, "automountServiceAccountToken": automount},
        {
            "app.kubernetes.io/name": kind.lower(),
            "app.kubernetes.io/instance": _dig(doc, "metadata", "name"),
            "managed-by": "vm-operator",
        },
        _count(spec.get("replicaCount")),
        VICTORIA[kind],
        made=frozenset(str(item["name"]) for item in made),
    )


def _operated(doc: Object) -> Workload | None:
    """Read a custom resource whose operator creates the pods."""
    kind = doc.get("kind")
    group = str(doc.get("apiVersion")).rpartition("/")[0]
    spec = doc.get("spec") or {}
    if group == "operator.victoriametrics.com" and kind in VICTORIA:
        return _victoria(doc)
    if (group, kind) == ("postgresql.cnpg.io", "Cluster"):
        pod = {**spec, "containers": [{**spec, "name": "postgres"}]}
        labels = {
            "cnpg.io/cluster": _dig(doc, "metadata", "name"),
            "cnpg.io/podRole": "instance",
        }
        budget = spec.get("enablePDB") is not False
        return Workload(pod, labels, _count(spec.get("instances")), ALL, budget)
    if (group, kind) == ("postgresql.cnpg.io", "Pooler"):
        labels = {"cnpg.io/poolerName": _dig(doc, "metadata", "name")}
        pod = _dig(spec, "template", "spec") or {}
        made = [{"name": "pgbouncer"}]
        # The pods have no token, and the operator sets the readiness probe.
        return Workload(
            {**pod, "containers": _with_own(made, pod.get("containers"))},
            labels,
            _count(spec.get("instances")),
            frozenset({"readiness", "token"}),
            made=frozenset({"pgbouncer"}),
        )
    if (group, kind) == ("barmancloud.cnpg.io", "ObjectStore"):
        sidecar = {
            "name": "barman-cloud",
            **(spec.get("instanceSidecarConfiguration") or {}),
        }
        return Workload({"containers": [sidecar]}, settled=ALL)
    return None


def is_unknown(doc: Object) -> bool:
    """Whether an operator may make pods of the object that nobody has looked at."""
    known = NO_PODS.get(str(doc.get("apiVersion")).rpartition("/")[0])
    return known is not None and doc.get("kind") not in known and not _operated(doc)


def _template(doc: Object) -> Any:
    """Return the pod template of a kind that Kubernetes or an operator runs."""
    spec = doc.get("spec") or {}
    if doc.get("kind") == "CronJob":
        return _dig(spec, "jobTemplate", "spec", "template")
    return {"spec": spec} if doc.get("kind") == "Pod" else spec.get("template")


def read(doc: Object) -> Workload | None:
    """Read a kind with a pod template. An unknown one is judged like a Deployment."""
    operated = _operated(doc)
    if operated:
        return operated
    kind, template = doc.get("kind"), _template(doc)
    pod = _dig(template, "spec")
    if (doc.get("apiVersion"), kind) in BUILT_IN:
        pod = pod or {}
    elif not isinstance(pod, Mapping) or "containers" not in pod:
        return None
    if kind in ONE_OFF:
        return Workload(pod, settled=PROBES)
    labels = _dig(template, "metadata", "labels") or {}
    replicas = None if kind == "DaemonSet" else _count(_dig(doc, "spec", "replicas"))
    return Workload(pod, labels, replicas)


# ------------------------------------------------------------------------- GR006


def _is_set(value: Any) -> bool:
    return value is not None and not NOTHING.fullmatch(str(value))


def _resource_risks(container: Object) -> Iterator[str]:
    limits = _dig(container, "resources", "limits") or {}
    # Kubernetes takes the limit for a request that is missing.
    wanted = {**limits, **(_dig(container, "resources", "requests") or {})}
    for name in ("cpu", "memory"):
        if not _is_set(wanted.get(name)):
            yield f"{name}-request"
        if not _is_set(limits.get(name)):
            yield f"{name}-limit"


def _may_be_root(pod: Object, container: Object) -> bool:
    """Whether the kubelet would start the container as root."""

    def effective(key: str) -> Any:
        own = _dig(container, "securityContext", key)
        return _dig(pod, "securityContext", key) if own is None else own

    return effective("runAsNonRoot") is not True or effective("runAsUser") == 0


def _has_token(pod: Object, accounts: Mapping[str, Any]) -> bool:
    """Whether Kubernetes mounts the token of the account by itself.

    The pod decides, then the account, and nothing said means yes. A container with a
    volume of its own at the path gets no second one.
    """
    value = pod.get("automountServiceAccountToken")
    if value is None:
        value = accounts.get(str(pod.get("serviceAccountName") or "default"))
    containers = [*_list(pod.get("initContainers")), *_list(pod.get("containers"))]
    by_hand = all(
        TOKEN_PATH
        in [mount.get("mountPath") for mount in _list(item.get("volumeMounts"))]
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
    for item in _list(pod.get("initContainers")):
        # An init container that restarts always is a sidecar.
        yield item, item.get("restartPolicy") != "Always"
    for item in _list(pod.get("containers")):
        yield item, False


def _host_paths(pod: Object) -> set[str]:
    volumes = [item for item in _list(pod.get("volumes")) if "hostPath" in item]
    return {f"host-path:{_dig(item, 'hostPath', 'path')}" for item in volumes}


def _pod_risks(workload: Workload, accounts: Mapping[str, Any]) -> set[str]:
    pod, settled, made = workload.pod, workload.settled, workload.made
    risks = _host_paths(pod)
    if not _list(pod.get("containers")):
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
    expressions = _list(selector.get("matchExpressions"))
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
        for item in _list(workload.pod.get("topologySpreadConstraints"))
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
        if _selects(_dig(item, "spec", "selector"), workload.labels)
    ]
    risks = _copy_risks(workload, own, replicas) if many else set()
    return risks | {"bad-budget"} if _bad_budget(workload, own, replicas) else risks


def _place(doc: Object, namespace: str) -> Any:
    return _dig(doc, "metadata", "namespace") or namespace


def _risks(workload: Workload, near: Sequence[Object], *, many: bool) -> set[str]:
    """Judge one workload by itself and by the objects of its namespace."""
    accounts = {
        str(_dig(item, "metadata", "name")): item.get("automountServiceAccountToken")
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
