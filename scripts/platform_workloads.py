"""Which pods the rendered objects of an add-on make.

``read`` returns the pod template of an object. A custom resource whose operator creates
the pods is read as such a pod, with what the operator always sets; that is knowledge
about a version of the operator. ``platform_workload_risks`` judges the result.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

Object = Mapping[Any, Any]
APPS_V1 = "apps/v1"
VM_GROUP = "operator.victoriametrics.com"
CNPG_GROUP = "postgresql.cnpg.io"
BARMAN_GROUP = "barmancloud.cnpg.io"
PROBES = frozenset({"liveness", "readiness"})
ALL = PROBES | {"root", "token"}
# Pods that end by themselves: no probes and no second copy.
ONE_OFF = frozenset({"Job", "CronJob", "Pod"})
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
    VM_GROUP: frozenset(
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
    CNPG_GROUP: frozenset(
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
    BARMAN_GROUP: frozenset(),
}
# A pod of these always exists, also when the manifest names no container.
BUILT_IN = frozenset(
    {
        (APPS_V1, "DaemonSet"),
        (APPS_V1, "Deployment"),
        (APPS_V1, "ReplicaSet"),
        (APPS_V1, "StatefulSet"),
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


def dig(item: Any, *keys: str) -> Any:
    """Return the value under the keys, or nothing."""
    for key in keys:
        item = item.get(key) if isinstance(item, Mapping) else None
    return item


def entries(value: Any) -> list[Any]:
    """Return a list as it is, and nothing for any other value."""
    return value if isinstance(value, list) else []


def _count(value: Any) -> int:
    return 1 if value is None else int(value)


def _with_own(made: Sequence[Object], own: Any) -> list[Object]:
    """Add the containers of the manifest to those that the operator makes.

    One with the name of a made container changes that one, as the operators do it.
    """
    patches = {item.get("name"): item for item in entries(own)}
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
            "app.kubernetes.io/instance": dig(doc, "metadata", "name"),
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
    if group == VM_GROUP and kind in VICTORIA:
        return _victoria(doc)
    if (group, kind) == (CNPG_GROUP, "Cluster"):
        pod = {**spec, "containers": [{**spec, "name": "postgres"}]}
        labels = {
            "cnpg.io/cluster": dig(doc, "metadata", "name"),
            "cnpg.io/podRole": "instance",
        }
        budget = spec.get("enablePDB") is not False
        return Workload(pod, labels, _count(spec.get("instances")), ALL, budget)
    if (group, kind) == (CNPG_GROUP, "Pooler"):
        labels = {"cnpg.io/poolerName": dig(doc, "metadata", "name")}
        pod = dig(spec, "template", "spec") or {}
        made = [{"name": "pgbouncer"}]
        # The pods have no token, and the operator sets the readiness probe.
        return Workload(
            {**pod, "containers": _with_own(made, pod.get("containers"))},
            labels,
            _count(spec.get("instances")),
            frozenset({"readiness", "token"}),
            made=frozenset({"pgbouncer"}),
        )
    if (group, kind) == (BARMAN_GROUP, "ObjectStore"):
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
        return dig(spec, "jobTemplate", "spec", "template")
    return {"spec": spec} if doc.get("kind") == "Pod" else spec.get("template")


def read(doc: Object) -> Workload | None:
    """Read a kind with a pod template. An unknown one is judged like a Deployment."""
    operated = _operated(doc)
    if operated:
        return operated
    kind, template = doc.get("kind"), _template(doc)
    pod = dig(template, "spec")
    if (doc.get("apiVersion"), kind) in BUILT_IN:
        pod = pod or {}
    elif not isinstance(pod, Mapping) or "containers" not in pod:
        return None
    if kind in ONE_OFF:
        return Workload(pod, settled=PROBES)
    labels = dig(template, "metadata", "labels") or {}
    replicas = None if kind == "DaemonSet" else _count(dig(doc, "spec", "replicas"))
    return Workload(pod, labels, replicas)
