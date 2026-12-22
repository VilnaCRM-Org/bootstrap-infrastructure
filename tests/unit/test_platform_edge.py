"""Checks and e2e phase of scripts/platform_edge.py with a fake helm and cluster."""

from __future__ import annotations

import copy
import hashlib
import importlib
import json
import subprocess  # nosec B404
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_platform_tree_support import ROOT, pt

pe = importlib.import_module("platform_edge")

LABELS = {
    "app.kubernetes.io/name": "traefik",
    "app.kubernetes.io/instance": "edge-edge",
}
PIN = pt._load_yaml_file(ROOT / pt.PINS_PATH)["addons"]["edge"]
IMAGE = "{name}:{tag}@{digest}".format(**PIN["images"][0])
PROJECT = pt._load_yaml_file(ROOT / pe.PROJECT)


def obj(api: str, kind: str, name: str = "traefik", **fields: Any) -> dict[str, Any]:
    return {"apiVersion": api, "kind": kind, "metadata": {"name": name}, **fields}


def pod_template() -> dict[str, Any]:
    term = {
        "topologyKey": "kubernetes.io/hostname",
        "labelSelector": {"matchLabels": dict(LABELS)},
    }
    rules = {"requiredDuringSchedulingIgnoredDuringExecution": [term]}
    container = {"image": IMAGE, "ports": [{"name": "web", "containerPort": 8000}]}
    spec = {"affinity": {"podAntiAffinity": rules}, "containers": [container]}
    return {"metadata": {"labels": {**LABELS, "x": "y"}}, "spec": spec}


def rule(resource: str, *verbs: str) -> dict[str, Any]:
    return {"resources": [resource], "verbs": list(verbs or ("list", "watch"))}


def listener(name: str, *namespaces: str) -> dict[str, Any]:
    expression = {"key": "k", "operator": "In", "values": list(namespaces)}
    selector = {"matchExpressions": [expression]}
    return {"name": name, "allowedRoutes": {"namespaces": {"selector": selector}}}


def documents() -> list[dict[str, Any]]:
    """A minimal prod render without findings."""
    rbac = "rbac.authorization.k8s.io/v1"
    admission = "admissionregistration.k8s.io/v1"
    crd = obj("apiextensions.k8s.io/v1", pe.CRD_KIND, "gateways.example")
    crd["metadata"]["annotations"] = {
        pt.SYNC_OPTIONS_KEY: "Prune=false,Delete=false",
        pe.SYNC_WAVE_KEY: "-3",
    }
    connector = {
        "namespaceSelector": {
            "matchLabels": {"kubernetes.io/metadata.name": "cloudflared"}
        },
        "podSelector": {"matchLabels": {"app.kubernetes.io/name": "cloudflared"}},
    }
    policy = {
        "podSelector": {"matchLabels": dict(LABELS)},
        "policyTypes": ["Ingress", "Egress"],
        "ingress": [
            {"from": [connector], "ports": [{"protocol": "TCP", "port": 8000}]}
        ],
    }
    listeners = [
        listener("apex", "holding-page", "website"),
        listener("app", "holding-page"),
        listener("www", "holding-page", "website"),
    ]
    service = {
        "type": "ClusterIP",
        "selector": dict(LABELS),
        "ports": [{"port": 80, "targetPort": "web"}],
    }
    budget = {"minAvailable": 1, "selector": {"matchLabels": dict(LABELS)}}
    return [
        crd,
        obj("v1", "ConfigMap"),
        obj("v1", "ServiceAccount"),
        obj("v1", "Service", spec=service),
        obj("apps/v1", "Deployment", spec={"replicas": 2, "template": pod_template()}),
        obj("policy/v1", "PodDisruptionBudget", spec=budget),
        obj("networking.k8s.io/v1", "NetworkPolicy", spec=policy),
        obj(rbac, "ClusterRole", "cluster", rules=[rule("namespaces")]),
        obj(
            rbac,
            "ClusterRole",
            "per-namespace",
            rules=[rule("secrets"), rule("gateways/status", "update")],
        ),
        obj(rbac, "ClusterRoleBinding", "cluster", roleRef={"name": "cluster"}),
        obj(rbac, "RoleBinding", "edge", roleRef={"name": "per-namespace"}),
        obj("gateway.networking.k8s.io/v1", "GatewayClass"),
        obj(
            "gateway.networking.k8s.io/v1",
            "Gateway",
            "edge",
            spec={"listeners": listeners},
        ),
        obj(admission, "ValidatingAdmissionPolicy", "hostports"),
        obj(admission, "ValidatingAdmissionPolicyBinding", "hostports"),
    ]


def spec(docs: Any, kind: str) -> Any:
    return next(doc for doc in docs if doc["kind"] == kind)["spec"]


def pod(docs: Any) -> Any:
    return spec(docs, "Deployment")["template"]["spec"]


def rules_of(docs: Any, env: str = "prod", project: Any = PROJECT) -> set[str]:
    return {item.rule for item in pe.findings(env, docs, PIN, project)}


def test_a_complete_render_has_no_findings() -> None:
    assert rules_of(documents()) == set()
    assert rules_of(documents(), "test") == set()


def selector_term(docs: Any) -> Any:
    rules = pod(docs)["affinity"]["podAntiAffinity"]
    return rules["requiredDuringSchedulingIgnoredDuringExecution"][0]


def drop(kind: str) -> Callable[[Any], None]:
    def change(docs: Any) -> None:
        docs[:] = [doc for doc in docs if doc["kind"] != kind]

    return change


def role(docs: Any, name: str) -> Any:
    found = (d for d in docs if d["kind"] == "ClusterRole")
    return next(d for d in found if d["metadata"]["name"] == name)


def budget(**fields: Any) -> Callable[[Any], None]:
    def change(docs: Any) -> None:
        item = spec(docs, "PodDisruptionBudget")
        item.pop("minAvailable")
        item.update(fields)

    return change


CHANGES: dict[str, tuple[str, Callable[[Any], None]]] = {
    "other image": (
        "ED001",
        lambda d: pod(d)["containers"][0].update(image="traefik:latest"),
    ),
    "load balancer": (
        "ED002",
        lambda d: spec(d, "Service").update(type="LoadBalancer"),
    ),
    "second service port": (
        "ED002",
        lambda d: spec(d, "Service")["ports"].append({"port": 443}),
    ),
    "service selector": (
        "ED002",
        lambda d: spec(d, "Service").update(selector={"app": "edge"}),
    ),
    "empty service selector": (
        "ED002",
        lambda d: spec(d, "Service").update(selector={}),
    ),
    "host network": ("ED002", lambda d: pod(d).update(hostNetwork=True)),
    "host port": (
        "ED002",
        lambda d: pod(d)["containers"][0]["ports"][0].update(hostPort=80),
    ),
    "other web port": (
        "ED002",
        lambda d: pod(d)["containers"][0]["ports"][0].update(containerPort=8080),
    ),
    "one replica": ("ED003", lambda d: spec(d, "Deployment").update(replicas=1)),
    "no replica count": ("ED003", lambda d: spec(d, "Deployment").pop("replicas")),
    "no anti-affinity": ("ED003", lambda d: pod(d).pop("affinity")),
    "zone anti-affinity": (
        "ED003",
        lambda d: selector_term(d).update(topologyKey="topology.kubernetes.io/zone"),
    ),
    "anti-affinity of other pods": (
        "ED003",
        lambda d: selector_term(d)["labelSelector"].update(matchLabels={"app": "x"}),
    ),
    "no budget": ("ED003", drop("PodDisruptionBudget")),
    "budget of other pods": (
        "ED003",
        lambda d: spec(d, "PodDisruptionBudget").update(
            selector={"matchLabels": {"app": "x"}}
        ),
    ),
    "budget that allows no eviction": ("ED003", budget(minAvailable=2)),
    "budget that keeps no pod": ("ED003", budget(maxUnavailable=2)),
    "budget without a limit": ("ED003", budget()),
    "policy of other pods": (
        "ED004",
        lambda d: spec(d, "NetworkPolicy")["podSelector"].update(
            matchLabels={"a": "b"}
        ),
    ),
    "policy without egress": (
        "ED004",
        lambda d: spec(d, "NetworkPolicy").update(policyTypes=["Ingress"]),
    ),
    "open ingress": (
        "ED004",
        lambda d: spec(d, "NetworkPolicy")["ingress"][0].pop("from"),
    ),
    "cluster-wide Secret access": (
        "ED005",
        lambda d: role(d, "cluster").update(rules=[rule("secrets")]),
    ),
    "write access": (
        "ED005",
        lambda d: role(d, "per-namespace").update(rules=[rule("services", "patch")]),
    ),
    "missing listener": ("ED008", lambda d: spec(d, "Gateway")["listeners"].pop()),
    "website on the app host": (
        "ED008",
        lambda d: spec(d, "Gateway")["listeners"].__setitem__(
            1, listener("app", "holding-page", "website")
        ),
    ),
    "listener for every namespace": (
        "ED008",
        lambda d: spec(d, "Gateway")["listeners"].__setitem__(0, listener("apex")),
    ),
    "listener for another namespace": (
        "ED008",
        lambda d: spec(d, "Gateway")["listeners"].__setitem__(
            0, listener("apex", "holding-page", "crm")
        ),
    ),
    "no CRDs": ("ED006", drop(pe.CRD_KIND)),
    "CRD that may be pruned": ("ED006", lambda d: d[0]["metadata"].pop("annotations")),
    "CRD after Traefik": (
        "ED006",
        lambda d: d[0]["metadata"]["annotations"].update({pe.SYNC_WAVE_KEY: "0"}),
    ),
    "kind that the project does not allow": (
        "ED007",
        lambda d: d.append(obj("v1", "Secret")),
    ),
    "kind that the project allows for nothing": ("ED007", drop("GatewayClass")),
}


@pytest.mark.parametrize("name", CHANGES)
def test_each_defect_is_reported_by_its_rule(name: str) -> None:
    rule, change = CHANGES[name]
    docs = documents()
    change(docs)
    assert rule in rules_of(docs)


def test_a_budget_with_max_unavailable_one_passes() -> None:
    docs = documents()
    budget(maxUnavailable=1)(docs)
    assert rules_of(docs) == set()


def test_one_replica_without_a_budget_is_fine_in_test() -> None:
    docs = documents()
    drop("PodDisruptionBudget")(docs)
    spec(docs, "Deployment")["replicas"] = 1
    pod(docs).pop("affinity")
    assert rules_of(docs, "test") == set()


@pytest.mark.parametrize(("env", "stack"), [("test", "rehearsal"), ("prod", "main")])
def test_the_api_server_egress_names_every_k3s_server(env: str, stack: str) -> None:
    config = pt._load_yaml_file(ROOT / f"pulumi/clusters/Pulumi.{stack}.yaml")
    nodes = config["config"]["contabo-clusters:nodes"]
    values = pt._load_yaml_file(ROOT / pe.CHART / f"values-{env}.yaml")
    assert values["apiServer"]["cidrs"] == [f"{n['wireguardIp']}/32" for n in nodes]


def test_the_gateway_api_bundle_is_the_pinned_release_asset() -> None:
    bundle = pt._load_yaml_file(ROOT / pe.CHART / "values.yaml")["gatewayApi"]
    data = (ROOT / pe.CHART / bundle["file"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == bundle["sha256"]
    version = (
        f"gateway.networking.k8s.io/bundle-version: {bundle['source'].split('/')[-2]}"
    )
    assert version in data.decode("utf-8")


# ----------------------------------------------------------- a scripted cluster

HOST = "www.vilnacrmtest.com"
ENDPOINTS = {
    "subsets": [{"addresses": [{"ip": "10.0.0.9"}], "ports": [{"port": 6443}]}]
}
BINDING = {
    "apiVersion": "rbac.authorization.k8s.io/v1",
    "kind": "RoleBinding",
    "metadata": {"name": "edge-traefik", "uid": "1"},
    "roleRef": {"name": "edge-traefik-test"},
    "subjects": [{"name": "traefik"}],
}
OK = f"HTTP/1.1 200 OK\r\n\r\nCf-Connecting-Ip: {pe.CLIENT_ADDRESS}|"


def done(stdout: str = "", code: int = 0, stderr: str = "") -> Any:
    return subprocess.CompletedProcess([], code, stdout, stderr)


class Cluster:
    """A scripted helm and kubectl; time moves only in ``sleep``."""

    def __init__(self) -> None:
        self.now = 0.0
        self.docs: Any = documents()
        self.calls: list[list[str]] = []
        self.values: Any = None
        self.applied: list[Any] = []
        self.namespaces = {"website-test", "cloudflared"}
        self.answers = ["", OK]
        self.unknown = "HTTP/1.1 404 Not Found\r\n\r\n"
        self.intruder = "blocked\n"
        self.policy_delay = 1
        self.refuse: Callable[[Any, bool], bool] = self.expected
        self.no_logs = False

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    @staticmethod
    def expected(pod: Any, controller: bool) -> bool:
        image = pod["spec"]["containers"][0]["image"]
        matches = [
            item
            for item in pe.POLICY_CASES
            if pe.policy_pod(item, image) == pod and item.controller == controller
        ]
        assert len(matches) == 1
        return not matches[0].admitted

    def __call__(self, argv: Any, *, timeout: float, input_text: Any, env: Any) -> Any:
        self.calls.append(list(argv))
        if argv[0] == "helm":
            self.values = json.loads(Path(argv[-1]).read_text(encoding="utf-8"))
            return done(
                "".join(f"---\n{yaml.safe_dump(d)}" for d in self.docs) + "---\n"
            )
        return self.kubectl(list(argv[3:]), input_text)

    def kubectl(self, args: list[str], text: Any) -> Any:
        if args[:2] == ["get", "namespace"]:
            return done(f"namespace/{args[2]}\n" if args[2] in self.namespaces else "")
        if args[:2] == ["create", "namespace"]:
            self.namespaces.add(args[2])
        if "rolebinding" in args:
            return done(json.dumps(BINDING))
        if "endpoints" in args:
            return done(json.dumps(ENDPOINTS))
        if args[0] == "apply":
            self.applied.append(json.loads(text)["items"])
        if "exec" in args:
            return done(self.answer(args[-1]))
        if "--dry-run=server" in args:
            return self.dry_run(json.loads(text), "--as" in args)
        if "logs" in args and self.no_logs:
            return done("", 1, "no pods")
        return done()

    def answer(self, script: str) -> str:
        if "nc -z" in script:
            return self.intruder
        if "unknown.example" in script:
            return self.unknown
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    def dry_run(self, pod: Any, controller: bool) -> Any:
        if self.policy_delay:
            self.policy_delay -= 1
            return done()
        if self.refuse(pod, controller):
            return done("", 1, f"denied: {pe.DENIED} in namespace edge")
        return done()

    def run(self, cluster: str = "k3d", *extra: str) -> int:
        argv = ["e2e", "--cluster", cluster, "--helm", "helm", "--kubectl", "kubectl"]
        argv += ["--kubeconfig", "kc", "--repo", str(ROOT), "--timeout", "10", *extra]
        return pe.main(argv, pe.Deps(self, self.sleep, self.monotonic))


@pytest.fixture
def cluster() -> Cluster:
    return Cluster()


def test_e2e_passes_and_tries_every_policy_case(cluster: Cluster, capsys: Any) -> None:
    assert cluster.run() == 0
    out = capsys.readouterr().out
    assert "edge: passed on k3d" in out
    assert "a pod that is not the connector is blocked" in out
    for case in pe.POLICY_CASES:
        assert (
            f"policy: {case.name} {'admitted' if case.admitted else 'refused'}" in out
        )
    assert {"edge", "cloudflared", "holding-page"} <= cluster.namespaces


def test_e2e_installs_the_enabled_test_render_with_crds_first(cluster: Cluster) -> None:
    assert cluster.run() == 0
    assert cluster.values == {
        "enabled": True,
        "apiServer": {"cidrs": ["10.0.0.9/32"]},
        "hostPortPolicy": {"exemptions": [pe.EXEMPTION]},
    }
    binding, first, second, probes = cluster.applied
    assert binding[0]["metadata"] == {
        "name": "edge-traefik",
        "namespace": "holding-page",
    }
    assert binding[0]["roleRef"] == BINDING["roleRef"]
    assert {doc["kind"] for doc in first} == {pe.CRD_KIND}
    assert pe.CRD_KIND not in {doc["kind"] for doc in second}
    route = next(doc for doc in probes if doc["kind"] == "HTTPRoute")
    assert route["spec"]["hostnames"] == [HOST]
    assert route["metadata"]["namespace"] == "website-test"


def test_e2e_request_carries_every_forged_header(cluster: Cluster) -> None:
    assert cluster.run() == 0
    script = next(c[-1] for c in cluster.calls if "exec" in c and HOST in c[-1])
    for name in pe.FORGED_HEADERS:
        assert f"\\r\\n{name}: " in script
    assert script.count(pe.FORGED_ADDRESS) == len(pe.FORGED_HEADERS)
    assert f"CF-Connecting-IP: {pe.CLIENT_ADDRESS}" in script


def test_e2e_skips_the_network_probe_on_kind(cluster: Cluster, capsys: Any) -> None:
    cluster.intruder = "open\n"
    assert cluster.run("kind") == 0
    assert "NetworkPolicy probe skipped on kind" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"answers": [""]}, "no 200 for www.vilnacrmtest.com"),
        ({"answers": ["HTTP/1.1 200 OK\r\n\r\n"]}, "CF-Connecting-IP did not reach"),
        ({"answers": [f"{OK}{pe.FORGED_ADDRESS}"]}, "a forged client address"),
        ({"unknown": OK}, "an unknown host was not answered with 404"),
        ({"intruder": "open\n"}, "a pod that is not the connector reached the edge"),
        ({"policy_delay": 1000}, "the hostPort policy did not become active"),
        ({"refuse": lambda *_: True}, "policy case 'no hostPort' was refused"),
    ],
)
def test_e2e_failures(
    cluster: Cluster, capsys: Any, change: dict[str, Any], message: str
) -> None:
    for key, value in change.items():
        setattr(cluster, key, value)
    assert cluster.run() == 1
    assert message in capsys.readouterr().err


def test_e2e_reports_a_case_that_is_not_refused(cluster: Cluster, capsys: Any) -> None:
    def refuse(pod: Any, controller: bool) -> bool:
        in_edge = pod["metadata"]["namespace"] == "edge"
        return not in_edge and cluster.expected(pod, controller)

    cluster.refuse = refuse
    assert cluster.run() == 1
    assert "'hostPort 8080 in edge' was not refused" in capsys.readouterr().err


def test_e2e_diagnostics_never_hide_the_failure(cluster: Cluster, capsys: Any) -> None:
    cluster.answers, cluster.no_logs = [""], True
    assert cluster.run() == 1
    captured = capsys.readouterr()
    assert "edge: no diagnostics: " in captured.out
    assert "no 200 for" in captured.err


# ----------------------------------------------------------------------- CLI


def test_check_renders_both_environments_enabled(cluster: Cluster) -> None:
    argv = ["check", "--helm", "helm", "--root", str(ROOT)]
    assert pe.main(argv, pe.Deps(cluster)) == 0
    assert cluster.values == {"enabled": True}
    files = [Path(c[-3]).name for c in cluster.calls]
    assert files == ["values-test.yaml", "values-prod.yaml"]


def test_check_prints_findings_and_fails(cluster: Cluster, capsys: Any) -> None:
    cluster.docs = copy.deepcopy(cluster.docs)
    drop("PodDisruptionBudget")(cluster.docs)
    argv = ["check", "--helm", "helm", "--root", str(ROOT)]
    assert pe.main(argv, pe.Deps(cluster)) == 1
    err = capsys.readouterr().err
    assert "ED003 platform/addons/edge render[prod]: prod needs a PodDis" in err
    assert "render[test]" not in err


def test_check_maps_a_failed_render_to_exit_3(capsys: Any) -> None:
    def broken(*_: Any, **__: Any) -> Any:
        return done("", 1, "edge.mode must be tunnel")

    argv = ["check", "--helm", "helm", "--root", str(ROOT)]
    assert pe.main(argv, pe.Deps(broken)) == 3
    assert "edge.mode must be tunnel" in capsys.readouterr().err


def test_a_bad_timeout_is_a_usage_error(cluster: Cluster, capsys: Any) -> None:
    assert cluster.run("k3d", "--timeout", "0") == 2
    assert "--timeout must be positive" in capsys.readouterr().err
