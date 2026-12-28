"""Each rule of GR006 and GR007 passes a good example and fails a bad one."""

from __future__ import annotations

import copy
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import platform_workload_risks as pw  # noqa: E402

LABELS = {"app": "demo"}
PROBE = {"httpGet": {"path": "/health", "port": 8080}}
FULL = {"cpu": "1", "memory": "64Mi"}
CNPG = "postgresql.cnpg.io/v1"
VM = "operator.victoriametrics.com/v1beta1"


def spread(labels: dict[str, str], key: str = pw.HOSTNAME) -> list[dict[str, Any]]:
    return [{"topologyKey": key, "labelSelector": {"matchLabels": labels}}]


SPREAD = spread(LABELS)


def container(name: str = "app", **more: Any) -> dict[str, Any]:
    good = {
        "name": name,
        "resources": {"requests": FULL, "limits": FULL},
        "livenessProbe": PROBE,
        "readinessProbe": PROBE,
        "securityContext": {"runAsNonRoot": True},
    }
    return good | more


def pod(**more: Any) -> dict[str, Any]:
    good = {
        "automountServiceAccountToken": False,
        "containers": [container()],
        "topologySpreadConstraints": SPREAD,
    }
    return good | more


def obj(kind: str, spec: Any = None, api: str = "apps/v1", **meta: Any) -> Any:
    meta = {"name": "demo", **meta}
    return {"apiVersion": api, "kind": kind, "metadata": meta, "spec": spec}


def deployment(spec: dict[str, Any], replicas: int | None = 2) -> Any:
    template = {"metadata": {"labels": LABELS}, "spec": spec}
    return obj("Deployment", {"replicas": replicas, "template": template})


def budget(**spec: Any) -> Any:
    spec = {"selector": {"matchLabels": LABELS}, "maxUnavailable": 1} | spec
    return obj("PodDisruptionBudget", spec, "policy/v1")


def risks(*docs: Any, many: bool = True) -> set[str]:
    return {
        risk
        for _, found in pw.workload_risks(docs, "demo", many=many)
        for risk in found
    }


def test_a_complete_workload_has_no_finding() -> None:
    assert (
        list(pw.workload_risks([deployment(pod()), budget()], "demo", many=True)) == []
    )
    # One node: one pod, without a budget and a spread.
    alone = pod()
    del alone["topologySpreadConstraints"]
    assert risks(deployment(alone, None), many=False) == set()


@pytest.mark.parametrize(
    ("change", "found"),
    [
        (
            {"resources": {}},
            {"cpu-request", "cpu-limit", "memory-request", "memory-limit"},
        ),
        ({"resources": {"requests": FULL}}, {"cpu-limit", "memory-limit"}),
        # Kubernetes takes the limit for the request.
        ({"resources": {"limits": FULL}}, set()),
        # Zero is no limit and no request.
        (
            {"resources": {"requests": FULL, "limits": {"cpu": "0", "memory": 0}}},
            {"cpu-limit", "memory-limit"},
        ),
        (
            {"resources": {"requests": {"cpu": "0m", "memory": "0.0Gi"}}},
            {"cpu-request", "cpu-limit", "memory-request", "memory-limit"},
        ),
        ({"resources": {"limits": {"cpu": "0.5", "memory": "100Mi"}}}, set()),
        ({"livenessProbe": None}, {"liveness"}),
        ({"readinessProbe": {}}, {"readiness"}),
        ({"securityContext": None}, {"root"}),
        ({"securityContext": {"runAsNonRoot": False}}, {"root"}),
        ({"securityContext": {"runAsNonRoot": True, "runAsUser": 0}}, {"root"}),
        ({"securityContext": {"runAsNonRoot": True, "runAsUser": 5}}, set()),
    ],
)
def test_every_property_of_a_container_is_asked_for(
    change: dict[str, Any], found: set[str]
) -> None:
    docs = [
        deployment(pod(containers=[container("ok"), container(**change)])),
        budget(),
    ]
    assert risks(*docs) == {f"{name}:app" for name in found}


def test_the_user_of_the_pod_counts_when_the_container_names_none() -> None:
    plain = container(securityContext={"readOnlyRootFilesystem": True})
    for context, found in (
        ({"runAsNonRoot": True}, set()),
        ({"runAsNonRoot": True, "runAsUser": 0}, {"root:app"}),
        ({}, {"root:app"}),
    ):
        spec = pod(containers=[plain], securityContext=context)
        assert risks(deployment(spec), budget()) == found


def test_an_init_container_needs_no_probe_but_a_sidecar_does() -> None:
    bare = {"name": "init", "securityContext": {"runAsNonRoot": True}}
    bare["resources"] = {"limits": FULL}
    ending = pod(initContainers=[bare])
    assert risks(deployment(ending), budget()) == set()
    sidecar = pod(initContainers=[bare | {"restartPolicy": "Always"}])
    assert risks(deployment(sidecar), budget()) == {"liveness:init", "readiness:init"}


@pytest.mark.parametrize(
    ("of_pod", "of_account", "found"),
    [
        (None, None, True),
        (None, True, True),
        (None, False, False),
        (True, False, True),
        (False, True, False),
    ],
)
def test_the_pod_decides_about_the_token_and_then_the_account(
    of_pod: bool | None, of_account: bool | None, found: bool
) -> None:
    account = obj("ServiceAccount", api="v1", name="own", namespace="demo")
    account["automountServiceAccountToken"] = of_account
    # The account of the same name in another namespace says nothing.
    other = obj("ServiceAccount", api="v1", name="own", namespace="other")
    other["automountServiceAccountToken"] = not of_account
    spec = pod(automountServiceAccountToken=of_pod, serviceAccountName="own")
    docs = [other, account, deployment(spec), budget()]
    assert risks(*docs) == ({"token"} if found else set())


def test_a_token_that_every_container_mounts_by_hand_is_no_finding() -> None:
    mount = {"volumeMounts": [{"name": "t", "mountPath": pw.TOKEN_PATH}]}
    spec = pod(automountServiceAccountToken=None, containers=[container(**mount)])
    assert risks(deployment(spec), budget()) == set()
    # Kubernetes gives the other container one.
    spec["containers"].append(container("second"))
    assert risks(deployment(spec), budget()) == {"token"}


def test_a_folder_of_the_node_is_a_finding() -> None:
    volumes = [{"name": "a", "emptyDir": {}}, {"name": "b", "hostPath": {"path": "/x"}}]
    assert risks(deployment(pod(volumes=volumes)), budget()) == {"host-path:/x"}


@pytest.mark.parametrize(
    ("replicas", "budgets", "found"),
    [
        (2, [], {"no-budget"}),
        (2, [budget(selector={"matchLabels": {"app": "else"}})], {"no-budget"}),
        # An empty selector would name every pod; no add-on needs that.
        (2, [budget(selector={})], {"no-budget"}),
        (2, [budget(), budget()], {"bad-budget"}),
        (2, [budget(maxUnavailable=0)], {"bad-budget"}),
        (2, [budget(maxUnavailable="0%")], {"bad-budget"}),
        (2, [budget(maxUnavailable="50%")], set()),
        (2, [budget(maxUnavailable=None, minAvailable=2)], {"bad-budget"}),
        (3, [budget(maxUnavailable=None, minAvailable="51%")], set()),
        (2, [budget(maxUnavailable=None)], set()),
        (1, [], {"single-replica"}),
        (1, [budget()], {"single-replica", "bad-budget"}),
        (None, [], {"single-replica"}),
    ],
)
def test_two_pods_need_one_budget_that_allows_a_drain(
    replicas: int | None, budgets: list[Any], found: set[str]
) -> None:
    assert risks(deployment(pod(), replicas), *budgets) == found


def test_a_budget_can_select_by_expression() -> None:
    wanted = {"key": "app", "operator": "In", "values": ["demo"]}
    for operator, found in (("In", set()), ("NotIn", {"no-budget"})):
        chosen = {"matchExpressions": [wanted | {"operator": operator}]}
        assert risks(deployment(pod()), budget(selector=chosen)) == found


def test_a_budget_of_another_namespace_does_not_count() -> None:
    far = budget()
    far["metadata"]["namespace"] = "other"
    assert risks(deployment(pod()), far) == {"no-budget"}
    # No namespace is the one of the add-on.
    far["metadata"]["namespace"] = "demo"
    assert risks(deployment(pod()), far) == set()


@pytest.mark.parametrize(
    "constraints",
    [
        spread(LABELS, "topology.kubernetes.io/zone"),
        spread({"app": "other"}),
        # Without a selector Kubernetes counts no pod at all.
        [{"topologyKey": pw.HOSTNAME}],
    ],
)
def test_a_spread_counts_only_over_nodes_and_for_its_own_pods(
    constraints: list[dict[str, Any]],
) -> None:
    spec = pod(topologySpreadConstraints=constraints)
    assert risks(deployment(spec), budget()) == {"no-spread"}


def test_a_budget_that_blocks_a_drain_is_a_finding_on_one_node_too() -> None:
    docs = [deployment(pod(), 1), budget(maxUnavailable=None, minAvailable=1)]
    assert risks(*docs, many=False) == {"bad-budget"}


BARE: dict[str, Any] = {"containers": [{"name": "app"}]}
ENDING = {"cpu-request:app", "cpu-limit:app", "memory-request:app", "memory-limit:app"}
ENDING |= {"root:app", "token"}


@pytest.mark.parametrize(
    ("doc", "found"),
    [
        (obj("Job", {"template": {"spec": BARE}}, "batch/v1"), ENDING),
        (
            obj("CronJob", {"jobTemplate": {"spec": {"template": {"spec": BARE}}}}),
            ENDING,
        ),
        (obj("Pod", BARE, "v1"), ENDING),
        # A node has one pod of a DaemonSet.
        (
            obj("DaemonSet", {"template": {"spec": BARE}}),
            ENDING | {"liveness:app", "readiness:app"},
        ),
        # Nobody has told this rule about the kind, and it is judged all the same.
        (
            obj("Unheard", {"template": {"spec": BARE}}, "example.com/v1"),
            ENDING | {"liveness:app", "readiness:app", "single-replica"},
        ),
        (obj("ConfigMap", None, "v1"), set()),
        (obj("Certificate", {"template": {"spec": {}}}, "example.com/v1"), set()),
    ],
)
def test_each_kind_is_judged_by_what_it_can_have(doc: Any, found: set[str]) -> None:
    assert risks(doc) == found


def test_the_pods_of_a_postgres_cluster() -> None:
    api = CNPG
    spec = {"instances": 3, "resources": {"limits": FULL}}
    labels = {"cnpg.io/cluster": "demo", "cnpg.io/podRole": "instance"}
    spec["topologySpreadConstraints"] = spread(labels)
    assert risks(obj("Cluster", spec, api)) == set()
    # The operator makes a budget, and with a second one no pod can be evicted.
    second = budget(selector={"matchLabels": labels})
    assert risks(obj("Cluster", spec, api), second) == {"bad-budget"}
    assert risks(obj("Cluster", {**spec, "enablePDB": False}, api)) == {"no-budget"}
    del spec["resources"]
    assert "cpu-limit:postgres" in risks(obj("Cluster", spec, api))
    # Another operator has a kind of this name.
    assert risks(obj("Cluster", spec, "example.com/v1")) == set()


def test_the_pods_of_a_pooler() -> None:
    api = CNPG
    pods = pod(
        containers=[container("pgbouncer", readinessProbe=None)],
        topologySpreadConstraints=spread({"cnpg.io/poolerName": "demo"}),
    )
    spec = {"instances": 2, "template": {"spec": pods}}
    chosen = {"matchLabels": {"cnpg.io/poolerName": "demo"}}
    good = budget(selector=chosen)
    assert risks(obj("Pooler", spec, api), good) == set()
    # Without the container in the template the operator writes its own.
    for template in (None, {}, {"spec": {}}, {"spec": {"containers": []}}):
        bare = {"instances": 2, "template": template}
        found = risks(obj("Pooler", bare, api), good)
        assert {"cpu-limit:pgbouncer", "liveness:pgbouncer"} <= found
        assert "readiness:pgbouncer" not in found
    # What the operator sets, it sets for its own container only.
    pods["containers"].append(container("extra", readinessProbe=None))
    assert risks(obj("Pooler", spec, api), good) == {"readiness:extra"}


def test_the_sidecar_of_the_backup_needs_resources() -> None:
    api = "barmancloud.cnpg.io/v1"
    good = {"instanceSidecarConfiguration": {"resources": {"limits": FULL}}}
    assert risks(obj("ObjectStore", good, api)) == set()
    assert risks(obj("ObjectStore", {}, api)) == {
        f"{name}:barman-cloud"
        for name in ("cpu-request", "cpu-limit", "memory-request", "memory-limit")
    }


def test_the_pods_of_the_victoriametrics_operator() -> None:
    resources = {"limits": FULL}
    labels = {
        "app.kubernetes.io/name": "vmalert",
        "app.kubernetes.io/instance": "demo",
        "managed-by": "vm-operator",
    }
    spec = {
        "replicaCount": 2,
        "disableAutomountServiceAccountToken": True,
        "topologySpreadConstraints": spread(labels),
        "resources": resources,
        "configReloaderResources": resources,
    }
    good = budget(selector={"matchLabels": labels})
    assert risks(obj("VMAlert", spec, VM), good) == set()
    bare = copy.deepcopy(spec)
    del bare["configReloaderResources"], bare["disableAutomountServiceAccountToken"]
    assert {"token", "cpu-limit:config-reloader"} <= risks(
        obj("VMAlert", bare, VM), good
    )
    # The store has no such sidecar, and the operator sets no liveness probe for it.
    store = {**spec, "replicaCount": 1}
    del store["configReloaderResources"]
    assert risks(obj("VMSingle", store, VM)) == {"liveness:vmsingle", "single-replica"}
    assert risks(obj("VMRule", {"groups": []}, VM)) == set()


def test_a_container_that_is_added_to_the_pods_of_an_operator() -> None:
    resources = {"limits": FULL}
    spec = {
        "replicaCount": 1,
        "disableAutomountServiceAccountToken": True,
        "resources": resources,
        "configReloaderResources": resources,
    }
    extra = {"name": "extra", "securityContext": {"runAsNonRoot": True}}
    patch = {"name": "vmagent", "resources": {"requests": FULL}}
    doc = obj("VMAgent", spec | {"containers": [extra]}, VM)
    bare = {"cpu-request", "cpu-limit", "memory-request", "memory-limit"}
    bare |= {"liveness", "readiness"}
    assert risks(doc, many=False) == {f"{name}:extra" for name in bare}
    # The same name changes the container of the operator.
    doc = obj("VMAgent", spec | {"containers": [patch]}, VM)
    assert risks(doc, many=False) == {"cpu-limit:vmagent", "memory-limit:vmagent"}


@pytest.mark.parametrize(
    ("api", "kind"),
    [
        (VM, "VMAuth"),
        (VM, "VLSingle"),
        (CNPG, "Unheard"),
        ("barmancloud.cnpg.io/v1", "Unheard"),
    ],
)
def test_an_unknown_kind_of_an_operator_is_a_finding(api: str, kind: str) -> None:
    assert risks(obj(kind, {"replicaCount": 2}, api)) == {"unknown-kind"}
    # Of another group it is only a kind without pods.
    assert risks(obj(kind, {"replicaCount": 2}, "example.com/v1")) == set()


@pytest.mark.parametrize("pods", [{"containers": []}, {"containers": None}, {}, None])
def test_a_workload_without_a_container_is_a_finding(pods: Any) -> None:
    doc = obj("Deployment", {"replicas": 1, "template": {"spec": pods}})
    assert "no-containers" in risks(doc, many=False)
    assert "no-containers" in risks(obj("Pod", pods, "v1"), many=False)


def test_an_empty_list_of_containers_is_a_finding_for_any_kind() -> None:
    spec = {"template": {"spec": {"containers": []}}}
    assert "no-containers" in risks(obj("Unheard", spec, "example.com/v1"))
