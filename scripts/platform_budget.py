#!/usr/bin/env python3
"""Check the memory and CPU requests of the platform against its budget (S4.9).

``check`` renders every add-on with the committed values of test and prod and sums
what its pods request. It fails, and names the add-on, when one requests more than its
share of the plan, and when everything together does not fit on the nodes that are left
with one node down. A cluster of one node has no spare, so it is judged as it is.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import platform_tree as pt

MIB = 1024 * 1024
# Nodes of each cluster and what one of them has (pulumi/clusters, product V167).
NODES = {"test": 1, "prod": 3}
NODE_MEMORY = 24_000_000_000
NODE_CPU = 8.0
# NFR-19: the share of the nodes that requests may take with one node down.
MEMORY_SHARE = 0.60
CPU_SHARE = 0.70
# Memory of k3s and the system on one node. Prod: the 3.1 GB for three servers of
# architecture.md. Test: the 2.35 GB for its one server of docs/observability.md. Both
# are estimates until they are measured on the clusters.
SYSTEM_MEMORY = {"test": 2_350_000_000, "prod": 1_034_000_000}
# The share of each add-on in MB, from the memory plan in migration-strategy.md, 10.2.
# Argo CD (plan 450) requests in test what it was measured to use. Prod requests nothing
# yet, so there this whole share counts: what it will request with two pods of its
# repo-server and ApplicationSet controller. The plan of 800 for observability has grown
# by the proxy of the cluster view, by the second pods of it, vmagent and vmalert, and
# by the exporter on each node that measures the links.
# These request more than the plan, and nobody has measured yet that less is enough:
# Argo Rollouts 268 (plan 70), cloudflared 134 (100), edge 210 (200) and Sealed
# Secrets (40). The plan does not know
# holding-page, status-page, uptime-page, cluster-view, mail-test and the controllers
# argo-rollouts-crm, argo-rollouts-user-service and argo-rollouts-api-gateway, which
# get what the first one has.
# In prod three brokers request 3557 with the Job that copies the certificate and with
# their metrics, which are off (plan 2400), the pods of Valkey 671 with their metrics,
# which are off (638), and the databases 2215 with the sidecars, and 604 more for the
# copy of a restore. The scratch cluster of restore-drill needs the same 604 for some
# minutes: every hour in test for now, else once a week.
SHARES = {
    "argocd": 950,
    "backup-copy": 70,
    "argo-rollouts": 270,
    "argo-rollouts-crm": 270,
    "argo-rollouts-api-gateway": 270,
    "argo-rollouts-user-service": 270,
    "cert-manager": 270,
    "cloudflared": 135,
    "databases": 2825,
    "edge": 210,
    "kafka": 3560,
    "logs": 390,
    "mail-test": 35,
    "observability": 1025,
    "release-report": 105,
    "replicator": 30,
    "restore-drill": 35,
    "sealed-secrets": 70,
    "holding-page": 70,
    "status-page": 140,
    "uptime-page": 45,
    "cluster-view": 105,
    "valkey": 680,
}
# Add-ons that may set no request at all. Then their share counts for them.
WITHOUT_REQUESTS = frozenset({"argocd"})
# Add-ons with a one-time Job: the first Secret of Argo CD, the check of a restore.
ONE_TIME_JOBS = frozenset({"argocd", "databases"})
# Kinds of the VictoriaMetrics operator, and whether their pods have the reload sidecar.
OPERATOR_KINDS = {
    "VMAgent": True,
    "VMAlert": True,
    "VMAlertmanager": True,
    "VMSingle": False,
}
_QUANTITY = re.compile(r"([0-9.]+)(m|k|M|G|Ki|Mi|Gi)?")
_UNITS = {
    "m": 0.001,
    "k": 1e3,
    "M": 1e6,
    "G": 1e9,
    "Ki": 1024,
    "Mi": MIB,
    "Gi": 1024 * MIB,
}


@dataclass(frozen=True)
class Demand:
    """What some pods request, and the memory they may use at most."""

    memory: float = 0.0
    cpu: float = 0.0
    limit: float = 0.0

    def __add__(self, other: Demand) -> Demand:
        return Demand(
            self.memory + other.memory, self.cpu + other.cpu, self.limit + other.limit
        )

    def times(self, count: int) -> Demand:
        """The same for ``count`` pods."""
        return Demand(self.memory * count, self.cpu * count, self.limit * count)


def quantity(value: Any) -> float:
    """Return a Kubernetes quantity as a number; nothing is 0."""
    if value is None:
        return 0.0
    match = _QUANTITY.fullmatch(str(value))
    if match is None:
        raise pt.UsageError(f"unknown quantity {value!r}")
    return float(match[1]) * _UNITS.get(match[2], 1.0)


def _demand(resources: Any) -> Demand:
    # Kubernetes takes the limit for a request that is missing.
    limits = pt._dig(resources, "limits") or {}
    wanted = {**limits, **(pt._dig(resources, "requests") or {})}
    return Demand(
        quantity(wanted.get("memory")),
        quantity(wanted.get("cpu")),
        quantity(pt._dig(resources, "limits", "memory")),
    )


def _has_pods(doc: Mapping[Any, Any]) -> bool:
    """Tell a pod template from others, such as the one of a SealedSecret."""
    spec = doc.get("spec") or {}
    pod = pt._dig(spec, "template", "spec", "containers")
    return doc.get("kind") == "Pod" or bool(pod) or "jobTemplate" in spec


def _containers(pod: Any) -> list[Any]:
    """Return the resources of what runs all the time, sidecars included.

    An init container runs before the others, next to the sidecars that started earlier.
    When these need more than the pod later does, the sum would be too small, so it is
    refused.
    """
    init = pt._dig(pod, "initContainers") or []
    always = [item for item in init if item.get("restartPolicy") == "Always"]
    running = [
        item.get("resources") for item in (pt._dig(pod, "containers") or []) + always
    ]
    total = sum(map(_demand, running), Demand())
    started = Demand()
    for item in init:
        now = started + _demand(item.get("resources"))
        if item in always:
            started = now
        elif now.memory > total.memory or now.cpu > total.cpu + 1e-6:
            raise pt.UsageError("an init container requests more than its pod")
    return running


def _cronjob(spec: Mapping[str, Any]) -> tuple[int, list[Any]]:
    """Count the pods of one run: they do not run all the time, but they need room."""
    job = pt._dig(spec, "jobTemplate", "spec")
    pod = pt._dig(job, "template", "spec")
    if not pt._dig(pod, "containers"):
        raise pt.UsageError("cannot count the pods of the kind CronJob")
    return int(pt._dig(job, "parallelism") or 1), _containers(pod)


def _workload(
    doc: Mapping[Any, Any], nodes: int, backup: Sequence[Any] = ()
) -> tuple[int, list[Any]] | None:
    """Return the number of pods and the resources of each container of one object.

    ``backup`` has those of the sidecar in each instance of a PostgreSQL Cluster.
    """
    kind, spec = doc.get("kind"), doc.get("spec") or {}
    if kind == "CronJob":
        return _cronjob(spec)
    if kind in ("Deployment", "StatefulSet", "DaemonSet", "Pooler"):
        count = spec.get("instances" if kind == "Pooler" else "replicas", 1)
        pods = nodes if kind == "DaemonSet" else int(count)
        return pods, _containers(pt._dig(spec, "template", "spec"))
    if kind == "Cluster":
        return int(spec.get("instances", 1)), [spec.get("resources"), *backup]
    if kind in OPERATOR_KINDS:
        sidecar = [spec.get("configReloaderResources")] if OPERATOR_KINDS[kind] else []
        return int(spec.get("replicaCount", 1)), [spec.get("resources"), *sidecar]
    if _has_pods(doc):
        raise pt.UsageError(f"cannot count the pods of the kind {kind}")
    return None


def _workloads(
    name: str, docs: Sequence[Mapping[Any, Any]], nodes: int
) -> list[tuple[int, list[Any]]]:
    """Return the pods of one add-on, without a Job that runs once."""
    if name in ONE_TIME_JOBS:
        docs = [doc for doc in docs if doc.get("kind") != "Job"]
    backup = [
        pt._dig(doc, "spec", "instanceSidecarConfiguration", "resources")
        for doc in docs
        if doc.get("kind") == "ObjectStore"
    ]
    # One sidecar per instance: a drill has a second store, with the same resources.
    found = (_workload(doc, nodes, backup[:1]) for doc in docs)
    return [item for item in found if item]


def addon_demand(name: str, docs: Sequence[Mapping[Any, Any]], nodes: int) -> Demand:
    """Sum the pods of one add-on; every container needs a memory request."""
    total = Demand()
    found = [
        (pods, _demand(resources))
        for pods, containers in _workloads(name, docs, nodes)
        for resources in containers
    ]
    if name in WITHOUT_REQUESTS and found and not any(one.memory for _, one in found):
        share = SHARES[name] * 1e6
        return Demand(share, 0.0, share)
    for pods, one in found:
        if not one.memory:
            raise pt.UsageError(f"{name}: a container sets no memory request")
        total += one.times(pods)
    return total


def tenant_demand(root: Path, env: str) -> Demand:
    """Sum the quotas of the tenants that this cluster runs."""
    sizes = pt._load_yaml_file(root / "platform/tenancy/values.yaml")["sizes"]
    total = Demand()
    for path in sorted((root / "platform/tenancy/tenants").glob("*.yaml")):
        tenant = pt._load_yaml_file(path)["tenant"]
        if pt._dig(tenant, "deploy", env):
            size = sizes[tenant["size"]][env]
            keys = ("memory", "cpu", "memoryLimit")
            total += Demand(*(quantity(size[key]) for key in keys))
    return total


def _render(root: Path, name: str, env: str, helm: str, runner: pt.Runner) -> Any:
    """Render one add-on exactly as it is committed for the environment."""
    chart = root / pt.ADDONS_DIR / name
    argv = [helm, "template", name, str(chart), "--namespace", name]
    for file in ("values.yaml", f"values-{env}.yaml"):
        argv += ["--values", str(chart / file)]
    rendered = pt._helm_template(argv, runner)
    return list(pt._objects(pt._yaml().safe_load_all(rendered)))


def problems(env: str, demands: Mapping[str, Demand], tenants: Demand) -> Iterator[str]:
    """Yield why the requests of one cluster break the budget."""
    for name, demand in demands.items():
        share = SHARES.get(name)
        if share is None:
            yield f"{env}: {name} has pods but no share of the memory plan"
        elif demand.memory > share * 1e6:
            asked = demand.memory / 1e6
            yield f"{env}: {name} requests {asked:.0f} MB, its share is {share} MB"
    total = sum(demands.values(), tenants)
    up = _nodes_up(env)
    memory = total.memory + SYSTEM_MEMORY[env] * up
    largest = max(demands, key=lambda name: demands[name].memory, default="none")
    if memory > MEMORY_SHARE * NODE_MEMORY * up:
        yield (
            f"{env}: {memory / 1e9:.1f} GB of memory is over {MEMORY_SHARE:.0%} of"
            f" {up} node(s); the largest add-on is {largest}"
        )
    if total.cpu > CPU_SHARE * NODE_CPU * up:
        largest = max(demands, key=lambda name: demands[name].cpu, default="none")
        yield (
            f"{env}: {total.cpu:.1f} CPUs are over {CPU_SHARE:.0%} of {up} node(s);"
            f" the largest add-on is {largest}"
        )


def _nodes_up(env: str) -> int:
    return max(NODES[env] - 1, 1)


def table(env: str, demands: Mapping[str, Demand], tenants: Demand) -> str:
    """Return the sums of one cluster as a Markdown table."""
    up = _nodes_up(env)
    system = Demand(SYSTEM_MEMORY[env] * up, 0.0, SYSTEM_MEMORY[env] * up)
    rows = [*demands.items(), ("tenants (quota)", tenants), ("k3s and system", system)]
    total = sum((demand for _, demand in rows), Demand())
    share = total.memory / (NODE_MEMORY * up)
    cpu = total.cpu / (NODE_CPU * up)
    lines = [
        f"{env}: {NODES[env]} node(s), judged with {up}",
        "| Part | Memory request, MB | Memory limit, MB | CPU request |",
        "| --- | --- | --- | --- |",
    ]
    for name, item in [*rows, ("Total", total)]:
        lines.append(
            f"| {name} | {item.memory / 1e6:.0f} | {item.limit / 1e6:.0f}"
            f" | {item.cpu:.2f} |"
        )
    lines.append(f"Requests: {share:.0%} of the memory and {cpu:.0%} of the CPUs.")
    return "\n".join(lines)


def _cmd_check(args: argparse.Namespace, runner: pt.Runner) -> int:
    found: list[str] = []
    addons = sorted(p.name for p in (args.root / pt.ADDONS_DIR).iterdir() if p.is_dir())
    for env in NODES:
        demands = {}
        for name in addons:
            docs = _render(args.root, name, env, args.helm, runner)
            demand = addon_demand(name, docs, _nodes_up(env))
            if demand != Demand():
                demands[name] = demand
        tenants = tenant_demand(args.root, env)
        print(f"{table(env, demands, tenants)}\n")
        found += problems(env, demands, tenants)
    for item in found:
        print(f"error: {item}", file=sys.stderr)
    return 1 if found else 0


def main(argv: Sequence[str] | None = None, deps: pt.Deps | None = None) -> int:
    """Run the CLI; the command runner is injectable for tests."""
    parser = argparse.ArgumentParser(prog="platform_budget")
    parser.add_argument("command", choices=("check",))
    parser.add_argument("--helm", required=True)
    parser.add_argument("--root", type=Path, default=pt.DEFAULT_ROOT)
    args = parser.parse_args(argv)
    try:
        return _cmd_check(args, (deps or pt.Deps()).runner)
    except (pt.ToolError, pt.UsageError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
