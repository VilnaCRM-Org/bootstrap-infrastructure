"""Checks and e2e phase of scripts/platform_edge.py with a fake helm and cluster."""

from __future__ import annotations

import copy
import hashlib
import importlib
import json
import shutil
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
    labels = [
        f"--metrics.prometheus.add{n}Labels=true" for n in ("Routers", "Services")
    ]
    ports = [{"name": "web", "containerPort": 8000}]
    option = "--providers.kubernetesgateway.gateways"
    gateways = [f"{option}[0].name=edge", f"{option}[1].name=edge-load"]
    container = {"image": IMAGE, "args": [pe.DROP_ALIASES, *gateways, *labels]}
    container["ports"] = ports
    spec = {"affinity": {"podAntiAffinity": rules}, "containers": [container]}
    return {"metadata": {"labels": {**LABELS, "x": "y"}}, "spec": spec}


def rule(resource: str, *verbs: str) -> dict[str, Any]:
    return {"resources": [resource], "verbs": list(verbs or ("list", "watch"))}


def listener(name: str, *namespaces: str, env: str = "prod") -> dict[str, Any]:
    zone = pe.ZONES[env]
    expression = {"key": "k", "operator": "In", "values": list(namespaces)}
    selector = {"matchExpressions": [expression]}
    return {
        "name": name,
        "protocol": "HTTP",
        "port": 8000,
        "hostname": zone if name == "apex" else f"{name}.{zone}",
        "allowedRoutes": {"namespaces": {"selector": selector}},
    }


def namespace_peer(name: str) -> dict[str, Any]:
    labels = {"kubernetes.io/metadata.name": name}
    return {"namespaceSelector": {"matchLabels": labels}}


def tcp(port: int) -> dict[str, Any]:
    return {"protocol": "TCP", "port": port}


def egress(website: str) -> list[dict[str, Any]]:
    dns = {
        **namespace_peer("kube-system"),
        "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}},
    }
    backends = [namespace_peer("holding-page"), namespace_peer(website)]
    return [
        {"to": [dns], "ports": [{"protocol": "UDP", "port": 53}, tcp(53)]},
        {"to": [{"ipBlock": {"cidr": "10.89.0.1/32"}}], "ports": [tcp(6443)]},
        {"to": backends, "ports": [tcp(8080)]},
    ]


def documents(env: str = "prod") -> list[dict[str, Any]]:
    """A minimal render without findings."""
    website = pe.WEBSITES[env]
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
    scraper = {
        **namespace_peer("observability"),
        "podSelector": {"matchLabels": {"app.kubernetes.io/name": "vmagent"}},
    }
    metrics = {"type": "ClusterIP", "ports": [{"port": 9100}]}
    policy = {
        "podSelector": {"matchLabels": dict(LABELS)},
        "policyTypes": ["Ingress", "Egress"],
        "ingress": [
            {"from": [connector], "ports": [tcp(8000)]},
            {"from": [scraper], "ports": [tcp(9100)]},
        ],
        "egress": egress(website),
    }
    listeners = [
        listener("apex", "holding-page", website, env=env),
        listener("app", "holding-page", env=env),
        listener("www", "holding-page", website, env=env),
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
        obj("v1", "Service", "traefik-metrics", spec=metrics),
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


def load_documents(env: str = "prod") -> list[dict[str, Any]]:
    """The same render with the entry point of the synthetic load."""
    docs = documents(env)
    website = pe.WEBSITES[env]
    pod(docs)["containers"][0]["ports"].append({"name": "load", "containerPort": 8001})
    pods = {"matchLabels": {"vilna.io/egress-synthetic-load": "true"}}
    peer = {**namespace_peer(website), "podSelector": pods}
    spec(docs, "NetworkPolicy")["ingress"].append(
        {"from": [peer], "ports": [tcp(8001)]}
    )
    entry = {**listener("load", website, env=env), "port": 8001}
    del entry["hostname"]
    api = "gateway.networking.k8s.io/v1"
    docs.append(obj(api, "Gateway", "edge-load", spec={"listeners": [entry]}))
    service = {
        "type": "ClusterIP",
        "selector": dict(LABELS),
        "ports": [{"port": 8001, "targetPort": "load"}],
    }
    return [*docs, obj("v1", "Service", "traefik-load", spec=service)]


def tls_documents(env: str = "prod") -> list[dict[str, Any]]:
    """The same render with the HTTPS listeners."""
    docs = documents(env)
    container = pod(docs)["containers"][0]
    container["ports"].append({"name": "websecure", "containerPort": 8443})
    container["args"].append(pe.DROP_ALIASES.replace(".web.", ".websecure."))
    spec(docs, "Service")["ports"].append({"port": 443, "targetPort": "websecure"})
    spec(docs, "NetworkPolicy")["ingress"][0]["ports"].append(tcp(8443))
    listeners = spec(docs, "Gateway")["listeners"]
    reference = {"group": "", "kind": "Secret", "name": "origin-tls"}
    tls = {"mode": "Terminate", "certificateRefs": [reference]}
    listeners += [
        {
            **item,
            "name": f"{item['name']}-tls",
            "protocol": "HTTPS",
            "port": 8443,
            "tls": tls,
        }
        for item in listeners
    ]
    data = {"traefik.yml": yaml.safe_dump({"tls": {"options": {"default": FLOOR}}})}
    docs.append(obj("v1", "ConfigMap", "traefik-file-provider", data=data))
    return docs


def guard_documents(env: str = "prod") -> list[dict[str, Any]]:
    """The same render with the token guard of the shadow canary."""
    docs = documents(env)
    container = pod(docs)["containers"][0]
    container["args"].append("--providers.kubernetescrd.namespaces=website")
    way = {"podSelector": {"matchLabels": {"app.kubernetes.io/name": "shadow-guard"}}}
    spec(docs, "NetworkPolicy")["egress"].append({"to": [way], "ports": [tcp(8000)]})
    traefik = {"podSelector": {"matchLabels": dict(LABELS)}}
    policy = {"ingress": [{"from": [traefik], "ports": [tcp(8000)]}], "egress": []}
    template = {"spec": {"containers": [{"image": container["image"]}]}}
    name = "shadow-guard"
    return [
        *docs,
        obj("bitnami.com/v1alpha1", "SealedSecret", name),
        obj("v1", "Service", name, spec={"type": "ClusterIP"}),
        obj("apps/v1", "Deployment", name, spec={"template": template}),
        obj("networking.k8s.io/v1", "NetworkPolicy", name, spec=policy),
    ]


def guard_spec(docs: Any, kind: str) -> Any:
    return pe._find(docs, kind, "shadow-guard")["spec"]


@pytest.mark.parametrize("env", ["test", "prod"])
def test_the_guard_is_reachable_for_traefik_only(env: str) -> None:
    assert rules_of(guard_documents(env), env) == set()


GUARD_CHANGES: dict[str, tuple[str, Callable[[Any], None]]] = {
    "no provider": ("ED011", lambda d: pod(d)["containers"][0]["args"].pop()),
    "provider without the guard": (
        "ED011",
        lambda d: d.remove(pe._find(d, "Deployment", "shadow-guard")),
    ),
    "other image": (
        "ED011",
        lambda d: guard_spec(d, "Deployment")["template"]["spec"].update(containers=[]),
    ),
    "public guard": (
        "ED011",
        lambda d: guard_spec(d, "Service").update(type="NodePort"),
    ),
    "guard for everybody": (
        "ED011",
        lambda d: guard_spec(d, "NetworkPolicy")["ingress"][0].pop("from"),
    ),
    "guard that calls out": (
        "ED011",
        lambda d: guard_spec(d, "NetworkPolicy").pop("egress"),
    ),
    "no way to the guard": (
        "ED004",
        lambda d: spec(d, "NetworkPolicy")["egress"].pop(),
    ),
}


@pytest.mark.parametrize("name", GUARD_CHANGES)
def test_each_defect_of_the_guard_is_reported(name: str) -> None:
    rule, change = GUARD_CHANGES[name]
    docs = guard_documents()
    change(docs)
    assert rule in rules_of(docs)


def waf_documents(env: str = "prod") -> list[dict[str, Any]]:
    """The render with the entry point of the load and the firewall."""
    docs = load_documents(env)
    pod(docs)["containers"][0]["args"] += [
        "--entryPoints.waf.address=127.0.0.1:8002/tcp",
        "--entryPoints.web.http.middlewares=drop-forwarded@file,"
        + ",".join(pe.WAF_CHAIN),
        "--entryPoints.load.http.middlewares=drop-forwarded@file,"
        + ",".join(pe.WAF_CHAIN),
    ]
    name = "edge-waf"
    way = {"podSelector": {"matchLabels": {"app.kubernetes.io/name": name}}}
    spec(docs, "NetworkPolicy")["egress"].append({"to": [way], "ports": [tcp(8080)]})
    traefik = {"podSelector": {"matchLabels": dict(LABELS)}}
    policy = {"ingress": [{"from": [traefik], "ports": [tcp(8080)]}], "egress": []}
    return [
        *docs,
        obj("v1", "Service", name, spec={"type": "ClusterIP"}),
        obj("apps/v1", "Deployment", name, spec={}),
        obj("networking.k8s.io/v1", "NetworkPolicy", name, spec=policy),
    ]


def waf_spec(docs: Any, kind: str) -> Any:
    return pe._find(docs, kind, "edge-waf")["spec"]


def argument(docs: Any, old: str, new: str) -> None:
    args = pod(docs)["containers"][0]["args"]
    args[:] = [item.replace(old, new) for item in args]


@pytest.mark.parametrize("env", ["test", "prod"])
def test_the_firewall_sees_every_request_and_only_traefik_reaches_it(env: str) -> None:
    assert rules_of(waf_documents(env), env, load=True) == set()


WAF_CHANGES: dict[str, tuple[str, Callable[[Any], None]]] = {
    "the load is not inspected": (
        "ED013",
        lambda d: argument(d, "load.http.middlewares=drop-forwarded@file", ""),
    ),
    "the bodies have no limit": (
        "ED013",
        lambda d: argument(d, "waf-room@file,", ""),
    ),
    "an address may take all places": (
        "ED013",
        lambda d: argument(d, "waf-share@file,", ""),
    ),
    "asked but gone": (
        "ED013",
        lambda d: d.remove(pe._find(d, "Deployment", "edge-waf")),
    ),
    "entry point for other pods": (
        "ED013",
        lambda d: argument(d, "127.0.0.1:8002", ":8002"),
    ),
    "public firewall": (
        "ED013",
        lambda d: waf_spec(d, "Service").update(type="NodePort"),
    ),
    "firewall for everybody": (
        "ED013",
        lambda d: waf_spec(d, "NetworkPolicy")["ingress"][0].pop("from"),
    ),
    "firewall that calls out": (
        "ED013",
        lambda d: waf_spec(d, "NetworkPolicy").pop("egress"),
    ),
    "no way to the firewall": (
        "ED004",
        lambda d: spec(d, "NetworkPolicy")["egress"].pop(),
    ),
}


@pytest.mark.parametrize("name", WAF_CHANGES)
def test_each_defect_of_the_firewall_is_reported(name: str) -> None:
    rule, change = WAF_CHANGES[name]
    docs = waf_documents()
    change(docs)
    assert rule in rules_of(docs, load=True)


def test_the_project_allows_the_tokens_only_while_a_guard_is_on() -> None:
    kind = {"group": "bitnami.com", "kind": "SealedSecret"}
    listed = PROJECT["spec"]["namespaceResourceWhitelist"]
    kinds = [item for item in listed if item != kind]
    closed, wider = (
        {"spec": {**PROJECT["spec"], "namespaceResourceWhitelist": found}}
        for found in (kinds, [*kinds, kind])
    )
    assert pe._guard_project(False, closed) == pe._guard_project(True, wider) == []
    for guarded, project in ((True, closed), (False, wider)):
        (found,) = pe._guard_project(guarded, project)
        assert found.rule == "ED011"
        assert rules_of(documents(), project=project) == set()


def set_values(root: Path, addon: str, name: str, values: Any) -> None:
    path = root / pt.ADDONS_DIR / addon / f"{name}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(values), encoding="utf-8")


def guard_off(root: Path) -> None:
    """Write the values of a repository in which no environment has the guard."""
    base = {"edge": {"shadow": {"enabled": False, "tokens": {}}}}
    base["observability"] = {"rules": {"shadowTokens": {}}}
    base["sealed-secrets"] = {"enabled": False}
    for addon, values in base.items():
        set_values(root, addon, "values", values)
        for env in ("test", "prod"):
            set_values(root, addon, f"values-{env}", {})


def test_the_guard_needs_sealed_secrets_in_its_namespace(tmp_path: Path) -> None:
    guard_off(tmp_path)
    assert list(pe._unsealed(tmp_path)) == []
    set_values(tmp_path, "edge", "values-test", {"shadow": {"enabled": True}})
    watch = {"sealed-secrets": {"additionalNamespaces": ["edge"]}}
    for values in ({}, {"enabled": True}, watch):
        set_values(tmp_path, "sealed-secrets", "values-test", values)
        (found,) = pe._unsealed(tmp_path)
        assert found.rule == "ED011" and found.file.endswith("/values-test.yaml")
    set_values(tmp_path, "sealed-secrets", "values-test", {"enabled": True, **watch})
    assert list(pe._unsealed(tmp_path)) == []


def test_the_age_of_every_token_in_use_is_watched(tmp_path: Path) -> None:
    guard_off(tmp_path)
    assert list(pe._token_dates(tmp_path)) == []
    shadow = {"enabled": True, "tokens": {"verify-shadow": {"current": "AgA"}}}
    set_values(tmp_path, "edge", "values-test", {"shadow": shadow})
    (found,) = pe._token_dates(tmp_path)
    assert found.rule == "ED011" and found.file.endswith("values-test.yaml")
    assert "['verify-shadow']" in found.message


FLOOR = {"minVersion": "VersionTLS12", "alpnProtocols": ["h2", "http/1.1"]}


def spec(docs: Any, kind: str) -> Any:
    return next(doc for doc in docs if doc["kind"] == kind)["spec"]


def pod(docs: Any) -> Any:
    return spec(docs, "Deployment")["template"]["spec"]


def rules_of(
    docs: Any, env: str = "prod", project: Any = PROJECT, **switches: bool
) -> set[str]:
    return {item.rule for item in pe.findings(env, docs, PIN, project, **switches)}


def test_a_complete_render_has_no_findings() -> None:
    assert rules_of(documents()) == set()
    assert rules_of(documents("test"), "test") == set()


@pytest.mark.parametrize("env", ["test", "prod"])
def test_the_entry_point_of_the_load_exists_only_while_it_is_on(env: str) -> None:
    assert rules_of(load_documents(env), env, load=True) == set()
    # Left over while the load is off: the pods, the Service, the policy, the listener.
    assert rules_of(load_documents(env), env) == {"ED004", "ED008", "ED010"}
    assert rules_of(documents(env), env, load=True) == {"ED004", "ED008", "ED010"}


def admit(docs: Any, name: str, *namespaces: str) -> None:
    """Let the listeners ``name`` admit exactly these namespaces."""
    for item in pe._listeners(docs).values():
        if item["name"] in (name, f"{name}-tls"):
            selector = item["allowedRoutes"]["namespaces"]["selector"]
            selector["matchExpressions"][0]["values"] = list(namespaces)


def with_crm(docs: Any, env: str) -> Any:
    """The render after the handover of the host of the app (docs/crm-launch.md)."""
    crm = pe.CRMS[env]
    admit(docs, "app", "holding-page", crm)
    spec(docs, "NetworkPolicy")["egress"][2]["to"] = [
        namespace_peer(name) for name in sorted(["holding-page", crm, pe.WEBSITES[env]])
    ]
    return docs


@pytest.mark.parametrize("env", ["test", "prod"])
def test_the_release_report_may_answer_on_the_apex_only(env: str) -> None:
    def problems(name: str, *owners: str) -> str:
        docs = documents(env)
        admit(docs, name, *owners)
        return "".join(pe._owner_problems(docs, env, False, False))

    website = pe.WEBSITES[env]
    # Off, as today, or on; never in place of the website and on no other host.
    assert problems("apex", pe.HOLDING, website) == ""
    assert problems("apex", pe.HOLDING, pe.REPORT, website) == ""
    assert "edge/apex must admit only" in problems("apex", pe.HOLDING, pe.REPORT)
    assert "edge/www must admit only" in problems("www", pe.REPORT, website)


@pytest.mark.parametrize("env", ["test", "prod"])
def test_only_the_gateway_may_own_the_host_of_the_api(env: str) -> None:
    host, owner = f"api.{pe.ZONES[env]}", pe.GATEWAYS[env]
    # Without the listener the host has no rule, as today.
    assert "edge/api" not in pe._want_listeners(documents(env), env, False, False)

    def with_api(name: str, *owners: str) -> Any:
        docs = documents(env)
        listeners = spec(docs, "Gateway")["listeners"]
        listeners.append(copy.deepcopy(listeners[0]))
        listeners[-1] |= {"name": "api", "hostname": name}
        admit(docs, "api", *owners)
        return "".join(pe._owner_problems(docs, env, False, False))

    assert with_api(host, owner) == ""
    assert "listener edge/api must admit only" in with_api(host, pe.WEBSITES[env])
    assert "listener edge/api must admit only" in with_api(host, owner, pe.HOLDING)
    assert "listener edge/api must be HTTP" in with_api("api.example.com", owner)


@pytest.mark.parametrize("env", ["test", "prod"])
def test_the_crm_may_own_the_host_of_the_app(env: str) -> None:
    assert rules_of(with_crm(documents(env), env), env) == set()
    assert rules_of(with_crm(tls_documents(env), env), env, tls=True) == set()
    # Both namespaces are never mixed up.
    docs = with_crm(documents(env), env)
    admit(docs, "app", "holding-page", pe.CRMS["prod" if env == "test" else "test"])
    assert "ED008" in rules_of(docs, env)


@pytest.mark.parametrize("env", ["test", "prod"])
def test_the_crm_may_use_the_load_only_after_the_handover(env: str) -> None:
    website, crm = pe.WEBSITES[env], pe.CRMS[env]

    def load_for_both(docs: Any, first: str = website, second: str = crm) -> Any:
        admit(docs, "load", first, second)
        rule = spec(docs, "NetworkPolicy")["ingress"][-1]
        pods = rule["from"][0]
        rule["from"] = [{**pods, **namespace_peer(name)} for name in (first, second)]
        return docs

    docs = load_for_both(with_crm(load_documents(env), env))
    assert rules_of(docs, env, load=True) == set()
    docs = load_for_both(with_crm(load_documents(env), env), crm, website)
    assert rules_of(docs, env, load=True) == set()
    # Without the load a canary of the CRM could never be judged.
    docs = with_crm(load_documents(env), env)
    assert rules_of(docs, env, load=True) == {"ED004", "ED008"}
    docs = load_for_both(load_documents(env))
    assert {"ED004", "ED008"} <= rules_of(docs, env, load=True)


LOAD_ALIASES = pe.DROP_ALIASES.replace(".web.", ".load.")


def address_documents(env: str = "prod") -> list[dict[str, Any]]:
    """The render with the load and the host of the gateway."""
    docs = load_documents(env)
    owner, website = pe.GATEWAYS[env], pe.WEBSITES[env]
    entry = listener("api", owner, env=env)
    spec(docs, "Gateway")["listeners"].append(entry)
    names = sorted([owner, website])
    load = next(d for d in docs if d["metadata"]["name"] == "edge-load")
    load["spec"]["listeners"] = [{**listener("load", *names, env=env), "port": 8001}]
    del load["spec"]["listeners"][0]["hostname"]
    policy = spec(docs, "NetworkPolicy")
    pods = {"matchLabels": dict(pe.LOAD_PODS)}
    policy["ingress"][2]["from"] = [
        {**namespace_peer(name), "podSelector": pods} for name in names
    ]
    policy["egress"][2]["to"].insert(0, namespace_peer(owner))
    pod(docs)["containers"][0]["args"] += [
        "--entryPoints.load.http.middlewares=x@file,drop-client-address@file",
        "--entryPoints.web.http.middlewares=x@file",
        LOAD_ALIASES,
    ]
    drop_it = {"headers": {"customRequestHeaders": {"CF-Connecting-IP": ""}}}
    content = {"http": {"middlewares": {"drop-client-address": drop_it}}}
    data = {"traefik.yml": yaml.safe_dump(content)}
    docs.append(obj("v1", "ConfigMap", "traefik-file-provider", data=data))
    return docs


@pytest.mark.parametrize("env", ["test", "prod"])
def test_only_the_tunnel_names_the_client_with_the_host_of_the_gateway(
    env: str,
) -> None:
    assert rules_of(address_documents(env), env, load=True) == set()


def swap_argument(old: str, new: str) -> Callable[[Any], None]:
    def change(docs: Any) -> None:
        args = pod(docs)["containers"][0]["args"]
        assert old in args
        args[args.index(old)] = new

    return change


LOAD_OPTION = "--entryPoints.load.http.middlewares="
ADDRESS_DEFECTS: dict[str, Callable[[Any], None]] = {
    "the load keeps the header": swap_argument(
        f"{LOAD_OPTION}x@file,drop-client-address@file", f"{LOAD_OPTION}x@file"
    ),
    "the tunnel loses the header": swap_argument(
        "--entryPoints.web.http.middlewares=x@file",
        "--entryPoints.web.http.middlewares=drop-client-address@file",
    ),
    "the load keeps aliases": swap_argument(LOAD_ALIASES, "--x"),
    "no middleware": lambda docs: docs.pop(),
    "another header": lambda docs: docs[-1].update(
        data={
            "traefik.yml": yaml.safe_dump(
                {"http": {"middlewares": {"drop-client-address": {"headers": {}}}}}
            )
        }
    ),
}


@pytest.mark.parametrize("name", ADDRESS_DEFECTS)
def test_each_defect_of_the_client_address_is_reported(name: str) -> None:
    docs = address_documents()
    ADDRESS_DEFECTS[name](docs)
    assert rules_of(docs, load=True) == {"ED012"}


@pytest.mark.parametrize("env", ["test", "prod"])
def test_the_gateway_gets_the_load_together_with_its_host(env: str) -> None:
    owner, website = pe.GATEWAYS[env], pe.WEBSITES[env]
    docs = documents(env)
    assert pe._load_owners(docs, env) == [website]
    listeners = spec(docs, "Gateway")["listeners"]
    listeners.append(copy.deepcopy(listeners[0]))
    listeners[-1] |= {"name": "api", "hostname": f"api.{pe.ZONES[env]}"}
    admit(docs, "api", owner)
    assert pe._load_owners(docs, env) == sorted([website, owner])


@pytest.mark.parametrize("name", ["apex", "www"])
def test_the_crm_may_not_own_a_host_of_the_website(name: str) -> None:
    docs = with_crm(documents(), "prod")
    admit(docs, name, "holding-page", "website", "crm")
    assert rules_of(docs) == {"ED008"}


@pytest.mark.parametrize("env", ["test", "prod"])
def test_the_https_listeners_exist_only_while_they_are_on(env: str) -> None:
    assert rules_of(tls_documents(env), env, tls=True) == set()
    assert rules_of(tls_documents(env), env) == {"ED002", "ED004", "ED008"}
    assert rules_of(documents(env), env, tls=True) == {"ED002", "ED004", "ED008"}


def floor(**changed: Any) -> Callable[[Any], None]:
    def change(docs: Any) -> None:
        options = {"tls": {"options": {"default": {**FLOOR, **changed}}}}
        docs[-1]["data"] = {"traefik.yml": yaml.safe_dump(options)}

    return change


TLS_CHANGES: dict[str, tuple[str, Callable[[Any], None]]] = {
    "TLS 1.1": ("ED002", floor(minVersion="VersionTLS11")),
    "another ALPN protocol": ("ED002", floor(alpnProtocols=["h2", "acme-tls/1"])),
    "no TLS options": ("ED002", lambda d: d.pop()),
    "header aliases": ("ED002", lambda d: pod(d)["containers"][0]["args"].pop()),
    "certificate of another namespace": (
        "ED008",
        lambda d: spec(d, "Gateway")["listeners"][-1]["tls"]["certificateRefs"][
            0
        ].update(namespace="cert-manager"),
    ),
    "HTTPS open to everybody": (
        "ED004",
        lambda d: spec(d, "NetworkPolicy")["ingress"].append({"ports": [tcp(8443)]}),
    ),
}


@pytest.mark.parametrize("name", TLS_CHANGES)
def test_each_defect_of_the_https_listeners_is_reported(name: str) -> None:
    rule, change = TLS_CHANGES[name]
    docs = tls_documents()
    change(docs)
    assert rules_of(docs, tls=True) == {rule}


def load_service(docs: Any) -> Any:
    return docs[-1]["spec"]


LOAD_CHANGES: dict[str, tuple[str, Callable[[Any], None]]] = {
    "Gateway that Traefik ignores": (
        "ED010",
        lambda d: pod(d)["containers"][0]["args"].pop(1),
    ),
    "public Service": ("ED010", lambda d: load_service(d).update(type="LoadBalancer")),
    "other Service port": (
        "ED010",
        lambda d: load_service(d)["ports"].append({"port": 80, "targetPort": "web"}),
    ),
    "Service of other pods": (
        "ED010",
        lambda d: load_service(d).update(selector={"app": "x"}),
    ),
    "on the Service of the tunnel": (
        "ED002",
        lambda d: spec(d, "Service")["ports"].append(
            {"port": 8001, "targetPort": "load"}
        ),
    ),
    "hostPort": (
        "ED002",
        lambda d: pod(d)["containers"][0]["ports"][1].update(hostPort=8001),
    ),
    "open to the connector": (
        "ED004",
        lambda d: spec(d, "NetworkPolicy")["ingress"][2]["from"].append(
            namespace_peer("cloudflared")
        ),
    ),
    "open to every pod of the website": (
        "ED004",
        lambda d: spec(d, "NetworkPolicy")["ingress"][2]["from"][0].pop("podSelector"),
    ),
    "routes of another namespace": (
        "ED008",
        lambda d: d[-2]["spec"].update(
            listeners=[{**listener("load", "holding-page", "website"), "port": 8001}]
        ),
    ),
    "on the public Gateway": (
        "ED008",
        lambda d: spec(d, "Gateway")["listeners"].extend(d[-2]["spec"]["listeners"]),
    ),
}


@pytest.mark.parametrize("name", LOAD_CHANGES)
def test_each_defect_of_the_load_is_reported(name: str) -> None:
    rule, change = LOAD_CHANGES[name]
    docs = load_documents()
    change(docs)
    assert rule in rules_of(docs, load=True)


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
    "header aliases": ("ED002", lambda d: pod(d)["containers"][0]["args"].pop(0)),
    "no Service labels": ("ED002", lambda d: pod(d)["containers"][0]["args"].pop()),
    "no metrics Service": (
        "ED002",
        lambda d: d.remove(
            next(x for x in d if x["metadata"]["name"] == "traefik-metrics")
        ),
    ),
    "metrics for everybody": (
        "ED004",
        lambda d: spec(d, "NetworkPolicy")["ingress"][1].pop("from"),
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
    "no egress rules": ("ED004", lambda d: spec(d, "NetworkPolicy").pop("egress")),
    "DNS to every pod": (
        "ED004",
        lambda d: spec(d, "NetworkPolicy")["egress"][0]["to"][0].pop("podSelector"),
    ),
    "wide API server range": (
        "ED004",
        lambda d: spec(d, "NetworkPolicy")["egress"][1].update(
            to=[{"ipBlock": {"cidr": "10.89.0.0/16"}}]
        ),
    ),
    "no API server address": (
        "ED004",
        lambda d: spec(d, "NetworkPolicy")["egress"][1].update(to=[]),
    ),
    "other API server port": (
        "ED004",
        lambda d: spec(d, "NetworkPolicy")["egress"][1].update(ports=[tcp(443)]),
    ),
    "egress to another namespace": (
        "ED004",
        lambda d: spec(d, "NetworkPolicy")["egress"][2]["to"].append(
            namespace_peer("argocd")
        ),
    ),
    "wrong host": (
        "ED008",
        lambda d: spec(d, "Gateway")["listeners"][0].update(hostname="x.example"),
    ),
    "wrong listener port": (
        "ED008",
        lambda d: spec(d, "Gateway")["listeners"][0].update(port=80),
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
    docs = documents("test")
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

HOSTS = ["vilnacrmtest.com", "www.vilnacrmtest.com", "app.vilnacrmtest.com"]
WWW = HOSTS[1]
SHA = "a" * 40
ENDPOINTS = {
    "subsets": [{"addresses": [{"ip": "10.0.0.9"}], "ports": [{"port": 6443}]}]
}
OK = "HTTP/1.1 200 OK\r\n\r\n"
PAGE = f"{OK}<p>{pe.HOLDING_TEXT} and will be available here soon.</p>"
ECHOED = f"{OK}Cf-Connecting-Ip: {pe.CLIENT_ADDRESS}|"
METRICS = (
    "# HELP x y\n"
    'traefik_service_requests_total{service="a-svc-holding-page-holding-page-0"} 3\n'
)
VALUES = (
    "cert-manager",
    "edge",
    "holding-page",
    "namespaces",
    "observability",
    "replicator",
)
SLICES = {
    "items": [
        {
            "ports": [{"name": "metrics", "port": 9100}, {"name": "other", "port": 1}],
            "endpoints": [{"addresses": ["10.42.0.7"]}],
        }
    ]
}


def done(stdout: str = "", code: int = 0, stderr: str = "") -> Any:
    return subprocess.CompletedProcess([], code, stdout, stderr)


def requested(script: str) -> tuple[str, str]:
    """The Host header and the path of the request that a probe script sends."""
    lines = script.partition("'")[2].partition("'")[0].split("\\r\\n")
    headers = dict(line.split(": ", 1) for line in lines[1:] if line)
    return headers["Host"], lines[0].split(" ")[1]


class Cluster:
    """A scripted git, helm and kubectl; time moves only in ``sleep``."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.now = 0.0
        self.docs = {env: documents(env) for env in ("test", "prod")}
        self.load_docs = {env: load_documents(env) for env in ("test", "prod")}
        self.tls_docs = {env: tls_documents(env) for env in ("test", "prod")}
        self.issued = 1
        self.floor = {"1.2": "handshake", "1.1": "alert 70"}
        self.alpn: dict[str, str] = {}
        self.tls_echo = ECHOED
        self.bad_header = OK
        self.client = ""
        self.holding = [obj("v1", "ConfigMap", "holding-page")]
        self.calls: list[list[str]] = []
        self.switches: list[Any] = []
        self.commits: list[dict[str, Any]] = []
        self.applied: list[Any] = []
        self.late = 1
        self.enforce = "restricted"
        self.starting = 1
        self.page = PAGE
        self.echo = ECHOED
        self.load = [OK]
        self.unknown = "HTTP/1.1 404 Not Found\r\n\r\n"
        self.intruder = "blocked\n"
        self.metrics = METRICS
        self.metrics_delay = 1
        self.slices: Any = SLICES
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

    def __call__(self, argv: Any, *, timeout: float, **stdio: Any) -> Any:
        self.calls.append(list(argv))
        if argv[0] == "helm":
            env = Path(argv[-3]).stem.removeprefix("values-")
            values = load(Path(argv[-1]))
            traefik = values.get("traefik")
            self.switches.append(traefik)
            loaded = traefik and traefik["ports"]["load"]["enabled"]
            edge = (self.load_docs if loaded else self.docs)[env]
            if values.get("gateway", {}).get("tls", {}).get("enabled"):
                edge = self.tls_docs[env]
            docs = edge if argv[2] == "edge" else self.holding
            return done("".join(f"---\n{yaml.safe_dump(d)}" for d in docs) + "---\n")
        if argv[0] == "git":
            return self.git(list(argv))
        return self.kubectl(list(argv[3:]), stdio.get("input_text"))

    def git(self, argv: list[str]) -> Any:
        if "commit" in argv:
            files = {
                name: load(self.root / pt.ADDONS_DIR / name / "values-local.yaml")
                for name in VALUES
            }
            self.commits.append(files)
        return done(f"{SHA}\n" if "rev-parse" in argv else "")

    def kubectl(self, args: list[str], text: Any) -> Any:
        if args[:2] == ["get", "namespace"]:
            labels = {pe.PSA_ENFORCE: self.enforce}
            return done(json.dumps({"metadata": {"labels": labels}}))
        if args[2:4] == ["get", f"applications.{pt.ARGOPROJ}"]:
            return done(json.dumps({"items": self.applications()}))
        if "endpoints" in args:
            return done(json.dumps(ENDPOINTS))
        if "endpointslices" in args:
            return done(json.dumps(self.slices))
        if args[0] == "apply":
            self.applied.append(json.loads(text)["items"])
        if "tls-client" in args:
            return done(self.client or json.dumps(self.handshake(*args[9:])))
        if "exec" in args:
            return done(self.answer(args[-1]))
        if "--dry-run=server" in args:
            return self.dry_run(json.loads(text), "--as" in args)
        if "logs" in args and self.no_logs:
            return done("", 1, "no pods")
        return done()

    def applications(self) -> list[Any]:
        sync = "OutOfSync" if self.late else "Synced"
        self.late = max(0, self.late - 1)
        status = {"sync": {"status": sync, "revision": SHA}}
        status["health"] = {"status": "Healthy"}
        return [{"metadata": {"name": name}, "status": status} for name in VALUES]

    def answer(self, script: str) -> str:
        if "nc -z" in script:
            return self.intruder
        if script == "true":
            return ""
        if "wget" in script:
            self.metrics_delay -= 1
            return "" if self.metrics_delay >= 0 else self.metrics
        host, path = requested(script)
        if "traefik-load.edge.svc.cluster.local 8001" in script:
            return self.load.pop(0) if len(self.load) > 1 else self.load[0]
        if host not in HOSTS:
            return self.unknown
        if self.starting:
            self.starting -= 1
            return "HTTP/1.1 503 Service Unavailable\r\n\r\n"
        return self.echo if path == pe.ECHO_PATH else self.page

    def handshake(
        self, host: str, version: str, alpn: str = "", path: str = "", *extra: str
    ) -> dict[str, Any]:
        if version == "floor":
            return self.floor
        found: dict[str, Any] = {"version": f"TLSv{version}", "names": HOSTS}
        found["alpn"] = self.alpn.get(alpn, alpn)
        if path:
            found["answer"] = self.bad_header if extra else self.tls_echo
        if self.issued:
            self.issued -= 1
            return {"error": "ConnectionRefusedError"}
        return found

    def dry_run(self, pod: Any, controller: bool) -> Any:
        if self.policy_delay:
            self.policy_delay -= 1
            return done()
        if self.refuse(pod, controller):
            return done("", 1, f"denied: {pe.DENIED} in namespace edge")
        return done()

    def run(self, cluster: str = "k3d", *extra: str) -> int:
        argv = ["e2e", "--cluster", cluster, "--kubectl", "kubectl", "--kubeconfig"]
        argv += ["kc", "--repo", str(ROOT), "--root", str(self.root)]
        argv += ["--timeout", "10", *extra]
        return pe.main(argv, pe.Deps(self, self.sleep, self.monotonic))


def load(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@pytest.fixture
def cluster(tmp_path: Path) -> Cluster:
    for name in VALUES:
        rel = f"{pt.ADDONS_DIR}/{name}/values-local.yaml"
        (tmp_path / rel).parent.mkdir(parents=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    return Cluster(tmp_path)


def test_e2e_passes_and_tries_every_policy_case(cluster: Cluster, capsys: Any) -> None:
    assert cluster.run() == 0
    out = capsys.readouterr().out
    assert "edge: passed on k3d" in out
    assert out.count("is blocked from ") == 3
    assert "count the requests of the holding page by Service" in out
    for host in HOSTS:
        assert f"edge: {host} serves the holding page" in out
    for line in (
        "TLS 1.2 negotiates h2",
        "TLS 1.2 negotiates http/1.1",
        "TLS 1.3 negotiates h2",
        "TLS 1.1 is refused",
        "header 'X_Probe' is dropped",
    ):
        assert f"edge: {line}\n" in out
    for case in pe.POLICY_CASES:
        assert (
            f"policy: {case.name} {'admitted' if case.admitted else 'refused'}" in out
        )


def test_e2e_turns_on_https_in_the_order_of_the_docs(
    cluster: Cluster, capsys: Any
) -> None:
    cluster.bad_header = "HTTP/1.1 400 Bad Request\r\n\r\n"
    assert cluster.run() == 0
    assert "header 'X Probe' is refused" in capsys.readouterr().out
    spaces, copy, listeners = cluster.commits[2:5]
    assert spaces["namespaces"]["namespaces"]["replicator"] == {"enabled": True}
    assert spaces["replicator"]["enabled"] is copy["edge"].get("tls", False) is False
    certificate = {"enabled": True, "issuer": "private-ca", "dnsNames": HOSTS}
    assert copy["cert-manager"]["originCertificate"] == certificate
    assert copy["cert-manager"]["issuers"] == spaces["cert-manager"]["issuers"]
    values = copy["replicator"]
    only_secrets = {"secrets": True, "configMaps": False}
    assert values["kubernetes-replicator"]["replicationEnabled"] == only_secrets
    assert "tls" not in copy["edge"]["gateway"]
    gateway = listeners["edge"]["gateway"]
    assert gateway["tls"] == {"enabled": True}
    assert gateway["listeners"] == copy["edge"]["gateway"]["listeners"]
    client = cluster.applied[2][0]["spec"]["containers"][0]
    assert client["image"].startswith("docker.io/library/python:")
    # Nothing in the test may touch the key of the certificate.
    assert not [c for c in cluster.calls if "secret" in " ".join(c[3:9]).lower()]


def test_a_missing_python_pin_is_a_usage_error(tmp_path: Path) -> None:
    pins = {"addons": {"status-page": {"images": [{"name": "x/server"}]}}}
    path = tmp_path / pt.PINS_PATH
    path.parent.mkdir(parents=True)
    path.write_text(yaml.safe_dump(pins), encoding="utf-8")
    with pytest.raises(pt.UsageError, match="no Python image"):
        pe._python_image(tmp_path)


def test_e2e_enables_the_add_ons_in_two_commits(cluster: Cluster) -> None:
    assert cluster.run() == 0
    first, second = cluster.commits[:2]
    before = load(ROOT / pt.ADDONS_DIR / "namespaces/values-local.yaml")["namespaces"]
    for name, entry in first["namespaces"]["namespaces"].items():
        on = name in ("edge", "holding-page")
        assert entry == ({"enabled": True} if on else before[name])
    assert first["edge"]["enabled"] is first["holding-page"]["enabled"] is False
    assert second["edge"]["enabled"] is second["holding-page"]["enabled"] is True
    assert second["edge"]["apiServer"] == {"cidrs": ["10.0.0.9/32"]}
    assert second["edge"]["hostPortPolicy"]["exemptions"] == [pe.EXEMPTION]
    assert second["edge"]["gateway"] == first["edge"]["gateway"]
    refreshed = [c[6:-2] for c in cluster.calls if "annotate" in c]
    assert refreshed == [
        ["application/namespaces"],
        ["application/edge", "application/holding-page", "application/observability"],
        ["application/namespaces"],
        ["application/cert-manager", "application/replicator"],
        ["application/edge"],
        ["application/edge"],
    ]
    before = [
        {"namespace": "argocd", "ports": [8082]},
        {"namespace": "argo-rollouts", "ports": [8090]},
        {"namespace": "cert-manager", "ports": [9402]},
        {"namespace": "databases", "ports": [9187]},
    ]
    assert first["observability"]["targets"] == before
    target = {"namespace": "edge", "ports": [9100]}
    assert second["observability"]["targets"] == [*before, target]


def test_e2e_scrapes_the_pods_as_the_collector_does(cluster: Cluster) -> None:
    assert cluster.run() == 0
    lookup = next(c for c in cluster.calls if "endpointslices" in c)
    assert "kubernetes.io/service-name=traefik-metrics" in lookup
    probes = [c[-1] for c in cluster.calls if "nc -z" in c[-1]]
    assert [item.split(" && ")[0] for item in probes[1:]] == [
        "nc -z -w 3 10.42.0.7 9100"
    ] * 2
    scripts = [c[-1] for c in cluster.calls if "wget" in c[-1]]
    url = "http://10.42.0.7:9100/metrics"
    assert scripts == [f"wget -q -T 5 -O - {url} || true"] * 2
    pods = {doc["metadata"]["name"]: doc for doc in cluster.applied[1]}
    # The network policy `agent` of the add-on selects these labels.
    policies = (
        ROOT / pt.ADDONS_DIR / "observability/templates/_helpers.tpl"
    ).read_text(encoding="utf-8")
    for name, value in pods["vmagent"]["metadata"]["labels"].items():
        want = "{{ . }}" if value == "vmagent" else value
        assert f"{name}: {want}\n" in policies


def test_e2e_routes_only_the_echo_path_away_from_the_page(cluster: Cluster) -> None:
    assert cluster.run() == 0
    namespace, probes = cluster.applied[:2]
    names = [item["metadata"]["name"] for item in namespace]
    assert names == ["cloudflared", "observability"]
    echo = next(doc for doc in probes if doc["metadata"]["name"] == "edge-echo")
    assert echo["spec"]["containers"][0]["image"] == pe.tpt._probe_image(ROOT)
    route = next(doc for doc in probes if doc["kind"] == "HTTPRoute")
    assert route["spec"]["hostnames"] == [WWW]
    match = route["spec"]["rules"][0]["matches"][0]["path"]
    assert match == {"type": "PathPrefix", "value": pe.ECHO_PATH}


def test_e2e_stops_argo_cd_before_it_opens_the_namespace(cluster: Cluster) -> None:
    assert cluster.run() == 0
    joined = [" ".join(call) for call in cluster.calls]
    scale = next(i for i, c in enumerate(joined) if "scale statefulset/argocd" in c)
    label = next(i for i, c in enumerate(joined) if "enforce=privileged" in c)
    first_case = next(i for i, c in enumerate(joined) if "--dry-run=server" in c)
    assert scale < label < first_case


def test_e2e_request_carries_every_forged_header(cluster: Cluster) -> None:
    assert cluster.run() == 0
    scripts = [c[-1] for c in cluster.calls if "exec" in c and "GET " in c[-1]]
    assert {requested(item)[0] for item in scripts} == {*HOSTS, "unknown.example"}
    script = next(item for item in scripts if requested(item) == (WWW, "/"))
    for name in pe.FORGED_HEADERS:
        assert f"\\r\\n{name}: " in script
    assert script.count(pe.FORGED_ADDRESS) == len(pe.FORGED_HEADERS)
    assert f"CF-Connecting-IP: {pe.CLIENT_ADDRESS}" in script


def test_e2e_proves_that_the_load_cannot_name_a_client(
    cluster: Cluster, capsys: Any
) -> None:
    cluster.load = ["", OK]
    assert cluster.run() == 0
    out = capsys.readouterr().out
    assert "edge: CF-Connecting-IP of a pod in the cluster is dropped\n" in out
    # The tunnel still brings the address after the change.
    assert out.count("CF-Connecting-IP kept, forged address headers dropped") == 2
    route, policy, load_pod = cluster.applied[3]
    gateway = {"name": "edge-load", "namespace": "edge"}
    assert route["spec"]["parentRefs"] == [gateway]
    assert route["spec"]["hostnames"] == [WWW]
    # Only a Job may have the label of the load, so the pod has another one.
    assert load_pod["metadata"]["labels"] == pe.LOAD_CLIENT
    assert load_pod["metadata"]["namespace"] == "cloudflared"
    assert policy["metadata"]["namespace"] == "edge"
    (rule,) = policy["spec"]["ingress"]
    assert rule["ports"] == [{"protocol": "TCP", "port": 8001}]
    (source,) = rule["from"]
    assert source["podSelector"] == {"matchLabels": pe.LOAD_CLIENT}
    edge = cluster.commits[5]["edge"]
    test = load(ROOT / pe.CHART / "values-test.yaml")
    api = test["gateway"]["listeners"]["api"]
    assert edge["gateway"]["listeners"]["api"] == api
    assert edge["gateway"]["loadNamespaces"] == ["website-test"]
    assert (
        edge["traefik"]["providers"]["file"]["content"]["http"]
        == (test["traefik"]["providers"]["file"]["content"]["http"])
    )
    spaces = edge["traefik"]["providers"]["kubernetesGateway"]["namespaces"]
    assert spaces == ["api-gateway-test", "edge", "holding-page", "website-test"]
    script = next(c[-1] for c in cluster.calls if "traefik-load.edge" in c[-1])
    assert f"CF-Connecting-IP: {pe.CLIENT_ADDRESS}" in script


def test_e2e_skips_the_network_probe_on_kind(cluster: Cluster, capsys: Any) -> None:
    cluster.intruder = "open\n"
    assert cluster.run("kind") == 0
    assert "NetworkPolicy probe skipped on kind" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            {"late": 1000},
            f"not Synced and Healthy at {SHA}: namespaces: sync=OutOfSync",
        ),
        ({"enforce": "privileged"}, "namespace edge does not enforce restricted"),
        ({"starting": 1000}, "no 200 for vilnacrmtest.com/"),
        ({"page": OK}, "vilnacrmtest.com does not serve the holding page"),
        ({"echo": OK}, "CF-Connecting-IP did not reach"),
        ({"echo": f"{ECHOED}{pe.FORGED_ADDRESS}"}, "a forged client address"),
        ({"unknown": OK}, "an unknown host was not answered with 404"),
        ({"intruder": "open\n"}, "pod intruder reached traefik.edge"),
        ({"metrics": "x 1\n"}, "no request count for the holding page"),
        ({"slices": {"items": []}}, "no request count"),
        ({"issued": 1000}, f"no HTTPS answer for {WWW}: {{'error': 'Conn"),
        ({"client": "Killed"}, "the TLS client did not answer: 'Killed'"),
        ({"tls_echo": OK}, "HTTPS treats the headers in another way"),
        ({"alpn": {"h2": "http/1.1"}}, "TLS 1.2 with ALPN h2 got"),
        (
            {"floor": {"1.2": "handshake", "1.1": "handshake"}},
            "TLS 1.1 was not refused by the edge",
        ),
        (
            {"floor": {"1.2": "alert 70", "1.1": "alert 70"}},
            "TLS 1.1 was not refused by the edge",
        ),
        ({"bad_header": f"{OK}{pe.BAD_VALUE}"}, "'X_Probe' was not dropped or"),
        ({"bad_header": "HTTP/1.1 502 x"}, "'X_Probe' was not dropped or refused"),
        ({"load": [""]}, f"no 200 for the load of {WWW}"),
        ({"load": [ECHOED]}, "the load names a client address"),
        ({"load": [f"{OK}{pe.FORGED_ADDRESS}"]}, "the load names a client address"),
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
    cluster.starting, cluster.no_logs = 1000, True
    assert cluster.run() == 1
    captured = capsys.readouterr()
    assert "edge: no diagnostics: " in captured.out
    assert "no 200 for" in captured.err


# ----------------------------------------------------------------------- CLI


def test_check_renders_both_environments_enabled(cluster: Cluster) -> None:
    argv = ["check", "--helm", "helm", "--root", str(ROOT)]
    assert pe.main(argv, pe.Deps(cluster)) == 0
    files = [(c[2], Path(c[-3]).name) for c in cluster.calls]
    assert files == [
        *[("edge", "values-test.yaml")] * 6,
        ("holding-page", "values-test.yaml"),
        ("release-report", "values-test.yaml"),
        *[("edge", "values-prod.yaml")] * 7,
        ("holding-page", "values-prod.yaml"),
        ("release-report", "values-prod.yaml"),
    ]
    switches = [{"load": {"enabled": on}} for on in (False, True)]
    values = [
        {
            "ports": {"websecure": {"enabled": False}, **item},
            "service": {"additionalServices": item},
        }
        for item in switches
    ]
    # Test has the load on, so the render without it must turn it off.
    plain = [item for item in cluster.switches if item and "providers" not in item]
    assert plain == values * 2
    guard = cluster.switches[2]["providers"]["kubernetesCRD"]
    assert guard["namespaces"] == [pe.WEBSITES["test"]]
    assert (
        "waf" in cluster.switches[3]["providers"]["file"]["content"]["http"]["routers"]
    )
    # Both environments have the host of the gateway, and prod is checked once more
    # with its file.
    edges = [item for item in cluster.switches if item]
    prepared = [
        edges[at]["providers"]["kubernetesGateway"]["namespaces"] for at in (5, 11, 12)
    ]
    assert "api-gateway-test" in prepared[0]
    for prod in prepared[1:]:
        assert "api-gateway" in prod and pe.REPORT in prod
    https = cluster.switches[4]
    assert https["ports"]["load"] == {"enabled": False}
    assert https["ports"]["websecure"]["enabled"] is True


def test_every_part_is_also_checked_beside_the_firewall(tmp_path: Path) -> None:
    waf = pt._load_yaml_file(ROOT / pe.WAF_VALUES)
    target = tmp_path / pe.WAF_VALUES
    target.parent.mkdir(parents=True)
    target.write_text(yaml.safe_dump(waf), encoding="utf-8")
    set_values(tmp_path, "edge", "values", {"waf": {"enabled": False}})
    set_values(tmp_path, "edge", "values-prod", {})
    set_values(tmp_path, "edge", "values-test", {"waf": {"enabled": True}})
    part = {
        "traefik": {
            "additionalArguments": ["--first"],
            "ports": {
                "load": {"enabled": False},
                "web": {"http": {"middlewares": ["drop@file", "waf@file"]}},
                "websecure": {"http": {"middlewares": ["drop@file", "last@file"]}},
            },
        }
    }
    before = copy.deepcopy(part)
    assert pe._beside_waf(tmp_path, "prod", part) == before
    got = pe._beside_waf(tmp_path, "test", part)["traefik"]
    assert part == before
    more = waf["traefik"]["additionalArguments"]
    assert got["additionalArguments"] == ["--first", *more]
    assert got["ports"] == {
        "load": {"enabled": False},
        "web": {"http": {"middlewares": ["drop@file", "waf@file"]}},
        "websecure": {
            "http": {"middlewares": ["drop@file", *pe.WAF_CHAIN, "last@file"]}
        },
    }
    # The values of the firewall itself stay as they are.
    assert pe._beside_waf(tmp_path, "test", waf) == waf
    plain = {"traefik": {"ports": {}}}
    assert pe._beside_waf(tmp_path, "test", plain) == plain


def test_a_secret_in_the_holding_page_render_is_reported(
    cluster: Cluster, capsys: Any
) -> None:
    cluster.holding.append(obj("bitnami.com/v1alpha1", "SealedSecret", "x"))
    argv = ["check", "--helm", "helm", "--root", str(ROOT)]
    assert pe.main(argv, pe.Deps(cluster)) == 1
    err = capsys.readouterr().err
    assert "ED009 holding-page render[test]: SealedSecret is not allowed" in err


@pytest.mark.parametrize(
    ("project", "change", "expected"),
    [
        (
            "website",
            lambda s: s["namespaceResourceWhitelist"].append(
                {"group": "*", "kind": "*"}
            ),
            "must list each kind",
        ),
        (
            "website-test",
            lambda s: s.pop("namespaceResourceWhitelist"),
            "must list each kind",
        ),
        (
            "addon-holding-page",
            lambda s: s["namespaceResourceWhitelist"].extend(
                [
                    {"group": "", "kind": "Secret"},
                    {"group": "bitnami.com", "kind": "SealedSecret"},
                ]
            ),
            "must not allow Secret, SealedSecret (reaches",
        ),
        (
            "addon-argo-rollouts",
            lambda s: s["namespaceResourceWhitelist"].clear(),
            "must list each kind",
        ),
        ("addon-argocd", lambda s: s.pop("namespaceResourceBlacklist"), ""),
    ],
)
def test_no_project_may_store_a_secret_in_a_route_namespace(
    tmp_path: Path, project: str, change: Any, expected: str
) -> None:
    shutil.copytree(ROOT / pt.PROJECTS_DIR, tmp_path / pt.PROJECTS_DIR)
    assert pe.secret_findings(tmp_path) == []
    path = tmp_path / pt.PROJECTS_DIR / f"{project}.yaml"
    doc = load(path)
    change(doc["spec"])
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    messages = [item.message for item in pe.secret_findings(tmp_path)]
    if expected:
        assert len(messages) == 1
        assert messages[0].startswith(expected)
    else:
        assert messages == []


def test_the_echo_backend_exists_only_for_the_test_environment() -> None:
    docs = list(yaml.safe_load_all((ROOT / pe.ECHO_MANIFEST).read_text("utf-8")))
    assert {doc["metadata"]["namespace"] for doc in docs} == {"website-test"}
    hosts = [host for doc in docs for host in doc["spec"].get("hostnames", [])]
    assert hosts == [f"www.{pe.ZONES['test']}"]
    assert docs[0]["spec"]["activeDeadlineSeconds"] <= 1800


def test_check_prints_findings_and_fails(cluster: Cluster, capsys: Any) -> None:
    drop("PodDisruptionBudget")(cluster.docs["prod"])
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


def test_the_report_may_already_be_admitted(monkeypatch: Any) -> None:
    before = pe._report_values(ROOT, "test")
    merged = pt._merge(pe._addon_values(ROOT, pe.ADDON, "test"), before)
    monkeypatch.setattr(pe, "_addon_values", lambda *_args: merged)
    assert pe._report_values(ROOT, "test") == before
