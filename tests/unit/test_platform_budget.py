"""The memory budget of the add-ons (S4.9)."""

from __future__ import annotations

import importlib
import shutil
import subprocess  # nosec B404
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_platform_tree_support import ROOT, pt

pb = importlib.import_module("platform_budget")
MIB = 1024 * 1024


def resources(memory: str = "100Mi", cpu: str = "50m") -> dict[str, Any]:
    requests = {"memory": memory, "cpu": cpu}
    return {"requests": requests, "limits": {"memory": "200Mi"}}


def workload(kind: str, *containers: Any, **spec: Any) -> dict[str, Any]:
    items = [{"resources": item} for item in containers]
    template = {"spec": {"containers": items}}
    return {"kind": kind, "spec": {**spec, "template": template}}


@pytest.mark.parametrize(
    ("text", "value"),
    [(None, 0), ("50m", 0.05), ("1Gi", 1024 * MIB), ("2", 2), (1.5, 1.5), ("3M", 3e6)],
)
def test_quantities(text: Any, value: float) -> None:
    assert pb.quantity(text) == pytest.approx(value)


def test_an_unknown_quantity_is_refused() -> None:
    with pytest.raises(pt.UsageError, match="unknown quantity"):
        pb.quantity("1Pi")


def test_pods_and_containers_are_summed() -> None:
    docs = [
        {"kind": "Service"},
        workload("Deployment", resources(), resources("20Mi"), replicas=2),
        workload("StatefulSet", resources()),
        workload("DaemonSet", resources("10Mi")),
    ]
    demand = pb.addon_demand("edge", docs, nodes=3)
    assert demand.memory == (240 + 100 + 30) * MIB
    assert demand.cpu == pytest.approx(0.05 * 8)
    assert demand.limit == 200 * MIB * 8


@pytest.mark.parametrize(("more", "pods"), [({}, 1), ({"parallelism": 2}, 2)])
def test_a_cronjob_counts_with_its_pods(more: Any, pods: int) -> None:
    job = workload("Job", resources("32Mi"), **more)["spec"]
    docs = [{"kind": "CronJob", "spec": {"jobTemplate": {"spec": job}}}]
    assert pb.addon_demand("kafka", docs, nodes=3).memory == 32 * MIB * pods


@pytest.mark.skipif(shutil.which("helm") is None, reason="helm is not installed")
@pytest.mark.parametrize(
    ("name", "env", "more"),
    [
        ("kafka", "test", "enabled=true"),
        ("valkey", "test", "enabled=true"),
        ("kafka", "test", "exporter.enabled=true"),
        ("kafka", "prod", "exporter.enabled=true"),
        ("databases", "prod", "restore.enabled=true"),
    ],
)
def test_the_stores_fit_their_share_when_all_is_on(
    name: str, env: str, more: str
) -> None:
    """They are off, so the check of the committed values does not see them."""
    chart = ROOT / "platform/addons" / name
    argv = ["helm", "template", name, str(chart), "--set", f"enabled=true,{more}"]
    argv += ["-f", str(chart / f"values-{env}.yaml")]
    text = subprocess.run(argv, capture_output=True, text=True, check=True)  # nosec
    docs = [doc for doc in yaml.safe_load_all(text.stdout) if doc]
    assert "CronJob" in [doc["kind"] for doc in docs]
    demand = pb.addon_demand(name, docs, nodes=1 if env == "test" else 3)
    assert 0 < demand.memory <= pb.SHARES[name] * 1e6


def test_the_template_of_a_sealed_secret_brings_no_pod() -> None:
    template = {"metadata": {"name": "token"}, "type": "Opaque"}
    docs = [{"kind": "SealedSecret", "spec": {"template": template}}]
    assert pb.addon_demand("cert-manager", docs, nodes=1) == pb.Demand()


SIDECAR = {"resources": resources("30Mi"), "restartPolicy": "Always"}


@pytest.mark.parametrize(
    ("init", "memory"),
    [
        ([{"resources": resources("100Mi")}], 100),
        ([SIDECAR], 130),
        ([SIDECAR, {"resources": resources("100Mi")}], 130),
        ([SIDECAR, {"resources": resources("101Mi")}], None),
        ([{"resources": resources("130Mi")}, SIDECAR], 130),
        ([{"resources": resources("101Mi")}], None),
        ([{"resources": resources("1Mi", "51m")}], None),
        ([{"resources": {"limits": {"memory": "101Mi"}}}], None),
    ],
)
def test_init_containers(init: Any, memory: int | None) -> None:
    doc = workload("Deployment", resources())
    doc["spec"]["template"]["spec"]["initContainers"] = init
    if memory is None:
        with pytest.raises(pt.UsageError, match="an init container requests more"):
            pb.addon_demand("edge", [doc], nodes=1)
    else:
        assert pb.addon_demand("edge", [doc], nodes=1).memory == memory * MIB


def test_equal_cpu_is_not_refused_for_its_rounding() -> None:
    parts = [resources("1Mi", "10m"), resources("1Mi", "60m")]
    doc = workload("Deployment", *parts)
    init = {"resources": resources("1Mi", "70m")}
    doc["spec"]["template"]["spec"]["initContainers"] = [init]
    assert pb.addon_demand("edge", [doc], nodes=1).cpu == pytest.approx(0.07)


def test_custom_resources_of_the_operator_count_with_their_sidecar() -> None:
    sidecar = resources("25Mi")
    agent = {"resources": resources(), "configReloaderResources": sidecar}
    docs = [
        {"kind": "VMAgent", "spec": {**agent, "replicaCount": 2}},
        {"kind": "VMSingle", "spec": agent},
    ]
    demand = pb.addon_demand("observability", docs, nodes=1)
    assert demand.memory == (250 + 100) * MIB


def test_postgresql_counts_with_its_backup_sidecar_and_pooler() -> None:
    sidecar = {"instanceSidecarConfiguration": {"resources": resources("64Mi")}}
    docs = [
        {"kind": "Cluster", "spec": {"instances": 3, "resources": resources("512Mi")}},
        {"kind": "ObjectStore", "spec": sidecar},
        {"kind": "ObjectStore", "spec": sidecar},
        workload("Pooler", resources("32Mi"), instances=2),
        workload("Job", resources("32Mi")),
    ]
    demand = pb.addon_demand("databases", docs, nodes=2)
    assert demand.memory == (3 * (512 + 64) + 2 * 32) * MIB
    assert demand.cpu == pytest.approx(0.05 * 8)


def test_a_container_without_a_request_is_refused() -> None:
    bare = workload("Deployment", {})
    mixed = [bare, workload("Deployment", resources("32Mi"))]
    for name, docs in (("argocd", mixed), ("edge", [bare])):
        with pytest.raises(pt.UsageError, match=f"{name}: a container sets no memory"):
            pb.addon_demand(name, docs, nodes=1)


def test_the_share_counts_for_an_argo_cd_that_requests_nothing() -> None:
    counted = pb.addon_demand("argocd", [workload("Deployment", {})], nodes=1)
    share = pb.SHARES["argocd"] * 1e6
    assert counted == pb.Demand(share, 0.0, share)


def test_a_job_that_runs_once_is_not_counted() -> None:
    docs = [workload("Deployment", resources("32Mi"))]
    counted = pb.addon_demand("argocd", docs, nodes=1)
    assert counted.memory == 32 * MIB
    assert pb.addon_demand("argocd", [workload("Job"), *docs], nodes=1) == counted
    assert pb.addon_demand("argocd", [], nodes=1) == pb.Demand()


@pytest.mark.parametrize(
    "doc",
    [
        workload("Job", resources()),
        {"kind": "CronJob", "spec": {"jobTemplate": {}}},
        {"kind": "Pod", "spec": {"containers": []}},
    ],
)
def test_pods_that_cannot_be_counted_are_refused(doc: Any) -> None:
    with pytest.raises(pt.UsageError, match=f"the pods of the kind {doc['kind']}"):
        pb.addon_demand("edge", [doc], nodes=1)


def test_problems_name_the_add_on() -> None:
    def found(tenants: Any = pb.Demand(), **demands: Any) -> list[str]:
        return list(pb.problems("test", demands, tenants))

    assert found() == []
    assert found(edge=pb.Demand(210e6, 1.0)) == []
    over = found(edge=pb.Demand(211e6))
    assert over == ["test: edge requests 211 MB, its share is 210 MB"]
    assert "new has pods but no share" in found(new=pb.Demand(1.0))[0]
    memory = found(pb.Demand(13e9), edge=pb.Demand(1e6))
    assert len(memory) == 1 and memory[0].endswith("the largest add-on is edge")
    assert "over 60%" in memory[0]
    cpu = found(edge=pb.Demand(1e6, 6.0))
    assert len(cpu) == 1 and "over 70%" in cpu[0] and cpu[0].endswith("is edge")
    assert found(pb.Demand(13e9))[0].endswith("the largest add-on is none")


def test_prod_is_judged_with_one_node_down() -> None:
    fits = pb.Demand(26e9)
    assert list(pb.problems("prod", {}, fits)) == []
    assert list(pb.problems("prod", {}, pb.Demand(27e9)))


def test_tenants_count_with_the_quota_of_the_cluster() -> None:
    test, prod = (pb.tenant_demand(ROOT, env) for env in ("test", "prod"))
    assert 0 < test.memory < prod.memory
    assert test.limit > test.memory


def test_a_tenant_that_is_not_deployed_does_not_count(tmp_path: Path) -> None:
    folder = tmp_path / "platform/tenancy/tenants"
    folder.mkdir(parents=True)
    (tmp_path / "platform/tenancy/values.yaml").write_text("sizes: {}\n")
    tenant = {"tenant": {"name": "a", "size": "small", "deploy": {"test": False}}}
    (folder / "a.yaml").write_text(yaml.safe_dump(tenant))
    assert pb.tenant_demand(tmp_path, "test") == pb.Demand()


@pytest.mark.parametrize(("memory", "code"), [("10Mi", 0), ("9Gi", 1), ("x", 3)])
def test_check_renders_the_committed_values(
    capsys: Any, memory: str, code: int
) -> None:
    def runner(argv: list[str], **_kwargs: Any) -> Any:
        assert "enabled=true" not in argv
        docs = [workload("Deployment", resources(memory))] if argv[2] == "edge" else []
        text = yaml.safe_dump_all(docs)
        return subprocess.CompletedProcess(argv, 0, stdout=text, stderr="")

    assert pb.main(["check", "--helm", "helm"], pt.Deps(runner=runner)) == code
    output = capsys.readouterr()
    assert ("error: " in output.err) is bool(code)
    if code != 3:
        assert "prod: 3 node(s), judged with 2" in output.out
        assert "| Total |" in output.out
