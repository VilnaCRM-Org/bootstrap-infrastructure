#!/usr/bin/env python3
"""Checks of the edge add-on ``platform/addons/edge`` (S3.1, S4.10).

``check`` renders the add-on with ``enabled: true`` for test and prod, whatever the
committed values say, and reports rules ED001 to ED013. It renders each
environment several times: plain, with the entry point of the synthetic load, and with
each part that is off so far, such as the HTTPS listeners and the firewall. ``e2e`` is a
phase of ``platform_tree.py e2e``. It enables the add-ons as docs/edge.md does: a
commit to the repository that Argo CD follows turns on the namespaces, a second one
the edge and the holding page. Both must become Synced and Healthy. Then it requests
the public hosts through the Gateway. A third commit turns on the HTTPS listeners with a
certificate that cert-manager issues and the replicator copies. At the end it tries the
pods that the hostPort policy must refuse or admit. The cluster is deleted afterwards,
so it cleans nothing up.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import platform_tenancy as tpt
import platform_tree as pt
import yaml

ADDON = "edge"
CHART = f"{pt.ADDONS_DIR}/{ADDON}"
PROJECT = f"{pt.PROJECTS_DIR}/addon-{ADDON}.yaml"
TRAEFIK = "traefik"
WEB_PORT = 8000
LOAD_PORT = 8001
TLS_PORT = 8443
TLS_VALUES = f"{CHART}/tests/values/origin-tls.yaml"
# The host of the gateway in prod, for the check with every part on.
API_VALUES = f"{CHART}/tests/values/api-host.yaml"
SHADOW_VALUES = f"{CHART}/tests/values/shadow.yaml"
GUARD = "shadow-guard"
WAF_VALUES = f"{CHART}/tests/values/waf.yaml"
WAF = "edge-waf"
WAF_PORT = 8080
WAF_CHAIN = ["waf-share@file", "waf-room@file", "waf@file"]
ARGUMENTS = "additionalArguments"
# The project gets the kind together with the guard (docs/shadow-canary.md).
GUARD_KINDS = {("bitnami.com", "SealedSecret")}
TLS_SECRET = "origin-tls"  # nosec B105 - the name of a Secret
TLS_FLOOR = {"minVersion": "VersionTLS12", "alpnProtocols": ["h2", "http/1.1"]}
LOAD = "load"
LOAD_SERVICE = f"{TRAEFIK}-{LOAD}"
LOAD_GATEWAY = f"{ADDON}-{LOAD}"
LOAD_PODS = {"vilna.io/egress-synthetic-load": "true"}
# The pod of the e2e that stands for them.
LOAD_CLIENT = {"app": "e2e-load"}
# The gateway believes this header (S16.5), so only the tunnel may bring it.
ADDRESS_HEADER = "CF-Connecting-IP"
DROP_ADDRESS = "drop-client-address"
METRICS_PORT = 9100
METRICS_PORT_NAME = "metrics"
CHECKED_ENVIRONMENTS = ("test", "prod")
HOSTNAME_KEY = "kubernetes.io/hostname"
SYNC_WAVE_KEY = "argocd.argoproj.io/sync-wave"
CONNECTOR = {"app.kubernetes.io/name": "cloudflared"}
CONNECTOR_NAMESPACE = "cloudflared"
SCRAPER = {"app.kubernetes.io/name": "vmagent"}
# The labels that the network policies of the add-on select its collector by.
SCRAPER_POD = {
    **SCRAPER,
    "app.kubernetes.io/instance": "metrics",
    "managed-by": "vm-operator",
}
SCRAPER_NAMESPACE = "observability"
CRD_KIND = "CustomResourceDefinition"
READ_VERBS = {"list", "watch"}
API_PORT = 6443
HOLDING = "holding-page"
# May answer one exact path on the apex (docs/release-report.md); off until a service
# without a public page goes to prod.
REPORT = "release-report"
GATEWAYS = {"test": "api-gateway-test", "prod": "api-gateway"}
ROUTE_NAMESPACES = {
    HOLDING,
    REPORT,
    "crm",
    "crm-test",
    "website",
    "website-test",
    *GATEWAYS.values(),
}
SECRETS = {
    ("", "Secret"),
    ("bitnami.com", "SealedSecret"),
    ("cert-manager.io", "Certificate"),
}
ZONES = {"test": "vilnacrmtest.com", "prod": "vilnacrm.com"}
WEBSITES = {"test": "website-test", "prod": "website"}
CRMS = {"test": "crm-test", "prod": "crm"}
CLUSTER_KINDS = pt.ADDON_CLUSTER_KINDS[ADDON]

Docs = Sequence[dict[str, Any]]


def _dig(node: Any, *keys: str) -> Any:
    return pt._dig(node, *keys)


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _group_kind(doc: Mapping[str, Any]) -> tuple[str, str]:
    version = str(doc.get("apiVersion"))
    return (version.rpartition("/")[0], str(doc.get("kind")))


def render(
    helm: str,
    root: Path,
    env: str,
    addon: str,
    runner: pt.Runner,
    more: Mapping[str, Any] | None = None,
) -> Docs:
    """Render an add-on as its Application does, with ``enabled: true`` on top."""
    chart = root / pt.ADDONS_DIR / addon
    with tempfile.TemporaryDirectory(prefix="platform-edge-") as home:
        extra = Path(home) / "values.json"
        values = {"enabled": True, **(more or {})}
        extra.write_text(json.dumps(values), encoding="utf-8")
        argv = [helm, "template", addon, str(chart), "--namespace", addon]
        for item in (chart / "values.yaml", chart / f"values-{env}.yaml", extra):
            argv += ["--values", str(item)]
        stdio = pt.Stdio(env=pt._helm_env(Path(home)))
        result = pt._call(runner, argv, timeout=pt.HELM_TIMEOUT_SECONDS, stdio=stdio)
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    docs = yaml.load_all(result.stdout, Loader=loader)
    return [doc for doc in docs if isinstance(doc, dict)]


# --------------------------------------------------------------------- check


def _find(docs: Docs, kind: str, name: str = TRAEFIK) -> dict[str, Any]:
    """The object ``kind``/``name`` of the render, or an empty mapping."""
    for doc in docs:
        if doc.get("kind") == kind and _dig(doc, "metadata", "name") == name:
            return doc
    return {}


def _selects(selector: Any, labels: Any) -> bool:
    """Whether a non-empty ``matchLabels`` mapping selects a pod with ``labels``."""
    if not (isinstance(selector, dict) and selector and isinstance(labels, dict)):
        return False
    return all(labels.get(key) == value for key, value in selector.items())


def _pod_labels(docs: Docs) -> Any:
    deployment = _find(docs, "Deployment")
    return _dig(deployment, "spec", "template", "metadata", "labels")


def _pod_spec(docs: Docs) -> Any:
    return _dig(_find(docs, "Deployment"), "spec", "template", "spec")


def _service_problems(docs: Docs, tls: bool) -> Iterator[str]:
    """ED002: a ClusterIP Service on port 80 that selects the Traefik pods.

    With the HTTPS listeners it has port 443 as well.
    """
    service = _dig(_find(docs, "Service"), "spec")
    ports = [
        (port.get("port"), port.get("targetPort"))
        for port in _list(_dig(service, "ports"))
    ]
    want = [(80, "web"), (443, "websecure")] if tls else [(80, "web")]
    if _dig(service, "type") != "ClusterIP" or sorted(ports, key=str) != sorted(
        want, key=str
    ):
        yield f"Service traefik must be ClusterIP with only the ports {want}"
    if not _selects(_dig(service, "selector"), _pod_labels(docs)):
        yield "the selector of Service traefik does not match the Traefik pods"


def _pod_ports(docs: Docs) -> list[Any]:
    containers = _list(_dig(_pod_spec(docs), "containers"))
    return [port for item in containers for port in _list(item.get("ports"))]


def _entry_points(docs: Docs) -> list[tuple[Any, Any]]:
    """The number and the name of every container port of the Traefik pods."""
    return [(p.get("containerPort"), p.get("name")) for p in _pod_ports(docs)]


# Traefik then drops every header whose name has more than letters, digits and "-".
DROP_ALIASES = "--entryPoints.web.http.aliasHeadersStrategy=delete"


def _pod_problems(docs: Docs) -> Iterator[str]:
    """ED002: the pods listen on the web port and use no port of the node."""
    host_ports = any(port.get("hostPort") for port in _pod_ports(docs))
    if _dig(_pod_spec(docs), "hostNetwork") or host_ports:
        yield "the Traefik pods must not use the node network or a hostPort"
    if (WEB_PORT, "web") not in _entry_points(docs):
        yield f"the web entry point must listen on {WEB_PORT}, as cloudflared expects"
    if DROP_ALIASES not in _arguments(docs):
        yield f"the web entry point must drop header aliases with {DROP_ALIASES}"


def _tls_problems(docs: Docs, tls: bool) -> Iterator[str]:
    """ED002: HTTPS has the TLS floor and the header rules of HTTP, or is absent."""
    if ((TLS_PORT, "websecure") in _entry_points(docs)) is not tls:
        state = "need" if tls else "must not have"
        yield f"the Traefik pods {state} the entry point websecure on {TLS_PORT}"
    if not tls:
        return
    alias = DROP_ALIASES.replace(".web.", ".websecure.")
    if alias not in _arguments(docs):
        yield f"the websecure entry point must drop header aliases with {alias}"
    data = _dig(_find(docs, "ConfigMap", f"{TRAEFIK}-file-provider"), "data")
    files = data.values() if isinstance(data, dict) else ()
    floors = [_dig(yaml.safe_load(text), "tls", "options", "default") for text in files]
    if floors != [TLS_FLOOR]:
        yield f"the default TLS options must be exactly {TLS_FLOOR}"


def _arguments(docs: Docs) -> set[str]:
    """Every argument of the Traefik containers."""
    return {
        argument
        for item in _list(_dig(_pod_spec(docs), "containers"))
        for argument in _list(item.get("args"))
    }


def _gateway_problems(docs: Docs) -> Iterator[str]:
    """ED010: Traefik serves the public Gateway and the one of the load only."""
    option = re.compile(r"--providers\.kubernetesgateway\.gateways\[\d+\]\.name=(.*)")
    names = sorted(m[1] for m in map(option.fullmatch, _arguments(docs)) if m)
    if names != [ADDON, LOAD_GATEWAY]:
        yield f"Traefik must serve the Gateways {ADDON} and {LOAD_GATEWAY}, got {names}"


def _load_problems(docs: Docs, load: bool) -> Iterator[str]:
    """ED010: the load has a ClusterIP Service of its own, or nothing at all."""
    if ((LOAD_PORT, LOAD) in _entry_points(docs)) is not load:
        state = "needs" if load else "must not have"
        yield f"the Traefik pods {state} the entry point {LOAD} on {LOAD_PORT}"
    service = _dig(_find(docs, "Service", LOAD_SERVICE), "spec")
    ports = [
        (port.get("port"), port.get("targetPort"))
        for port in _list(_dig(service, "ports"))
    ]
    if not load:
        if service:
            yield f"Service {LOAD_SERVICE} exists although the load is off"
    elif _dig(service, "type") != "ClusterIP" or ports != [(LOAD_PORT, LOAD)]:
        yield f"Service {LOAD_SERVICE} must be ClusterIP with only port {LOAD_PORT}"
    elif not _selects(_dig(service, "selector"), _pod_labels(docs)):
        yield f"the selector of Service {LOAD_SERVICE} does not match the Traefik pods"


def _drops_address(docs: Docs, name: str) -> bool:
    """Whether every request of this entry point loses the client address."""
    option = f"--entryPoints.{name}.http.middlewares="
    used = [item for item in _arguments(docs) if item.startswith(option)]
    chains = [item.removeprefix(option).split(",") for item in used]
    return [f"{DROP_ADDRESS}@file" in chain for chain in chains] == [True]


def _address_problems(docs: Docs) -> Iterator[str]:
    """ED012: with the host of the gateway, only the tunnel may name the client.

    The network policy admits only the connector to the entry point of the tunnel
    (ED004). Every other entry point for requests must drop the header.
    """
    if "edge/api" not in _listeners(docs):
        return
    data = _dig(_find(docs, "ConfigMap", f"{TRAEFIK}-file-provider"), "data")
    files = data.values() if isinstance(data, dict) else ()
    path = ("http", "middlewares", DROP_ADDRESS)
    drops = [_dig(yaml.safe_load(text), *path) for text in files]
    if drops != [{"headers": {"customRequestHeaders": {ADDRESS_HEADER: ""}}}]:
        yield f"the middleware {DROP_ADDRESS} must drop exactly {ADDRESS_HEADER}"
    names = {name for _port, name in _entry_points(docs)}
    for name in sorted(names & {"web", "websecure", LOAD}):
        if _drops_address(docs, name) is not (name == LOAD):
            word = "drop" if name == LOAD else "keep"
            yield f"the entry point {name} must {word} {ADDRESS_HEADER}"
        alias = DROP_ALIASES.replace(".web.", f".{name}.")
        if alias not in _arguments(docs):
            yield f"the entry point {name} must drop header aliases with {alias}"


def _budget_ok(budget: Any, replicas: int) -> bool:
    """Whether the budget keeps one pod and still lets one be evicted."""
    minimum, maximum = _dig(budget, "minAvailable"), _dig(budget, "maxUnavailable")
    if minimum is not None:
        return isinstance(minimum, int) and 1 <= minimum < replicas
    return isinstance(maximum, int) and 1 <= maximum < replicas


def _spread_ok(docs: Docs) -> bool:
    rules = _dig(
        _pod_spec(docs),
        "affinity",
        "podAntiAffinity",
        "requiredDuringSchedulingIgnoredDuringExecution",
    )
    return any(
        rule.get("topologyKey") == HOSTNAME_KEY
        and _selects(_dig(rule, "labelSelector", "matchLabels"), _pod_labels(docs))
        for rule in _list(rules)
    )


def _availability_problems(docs: Docs) -> Iterator[str]:
    """ED003: prod runs two pods on different nodes behind a disruption budget."""
    replicas = _dig(_find(docs, "Deployment"), "spec", "replicas")
    count = replicas if isinstance(replicas, int) else 0
    if count < 2:
        yield f"prod needs at least 2 replicas, got {replicas}"
    if not _spread_ok(docs):
        yield "prod needs a required hostname anti-affinity that selects its own pods"
    budget = _dig(_find(docs, "PodDisruptionBudget"), "spec")
    if not _selects(_dig(budget, "selector", "matchLabels"), _pod_labels(docs)):
        yield "prod needs a PodDisruptionBudget that selects the Traefik pods"
    elif not _budget_ok(budget, count):
        yield "the PodDisruptionBudget must keep one pod and allow one eviction"


def _with_crm(docs: Docs, env: str, owner: str) -> list[str]:
    """``owner``, and the CRM after the listener of the app admits it.

    The CRM may own only the host of the app. From then on it needs the load entry point
    too, or its canary has no requests (docs/crm-launch.md).
    """
    admitted = _admitted(_listeners(docs).get("edge/app", {}))
    return sorted([owner, *({CRMS[env]} & set(admitted))])


def _load_owners(docs: Docs, env: str) -> list[str]:
    """The website, and the CRM and the gateway as soon as each owns its host."""
    owners = _with_crm(docs, env, WEBSITES[env])
    api = _admitted(_listeners(docs).get("edge/api", {}))
    return sorted([*owners, *({GATEWAYS[env]} & set(api))])


def _load_ingress(docs: Docs, env: str, load: bool) -> list[dict[str, Any]]:
    """The ingress rule of the load: only its labelled pods of the services."""
    if not load:
        return []
    owners = _load_owners(docs, env)
    listener = _listeners(docs).get(f"{LOAD_GATEWAY}/{LOAD}", {})
    # The chart writes the peers in the order of the listener.
    listed = _admitted(listener)
    names = listed if sorted(listed) == owners else owners
    peers = [_namespace_peer(name) for name in names]
    for peer in peers:
        peer["podSelector"] = {"matchLabels": LOAD_PODS}
    return [{"from": peers, "ports": _tcp(LOAD_PORT)}]


def _network_problems(docs: Docs, env: str, load: bool, tls: bool) -> Iterator[str]:
    """ED004: only the connector, the metrics scraper and the load reach Traefik."""
    spec = _dig(_find(docs, "NetworkPolicy"), "spec")
    if not _selects(_dig(spec, "podSelector", "matchLabels"), _pod_labels(docs)):
        yield "the NetworkPolicy does not select the Traefik pods"
    if sorted(_list(_dig(spec, "policyTypes"))) != ["Egress", "Ingress"]:
        yield "the NetworkPolicy must cover Ingress and Egress"
    peer = _namespace_peer(CONNECTOR_NAMESPACE)
    peer["podSelector"] = {"matchLabels": CONNECTOR}
    scraper = _namespace_peer(SCRAPER_NAMESPACE)
    scraper["podSelector"] = {"matchLabels": SCRAPER}
    web = [*_tcp(WEB_PORT), *(_tcp(TLS_PORT) if tls else [])]
    if _dig(spec, "ingress") != [
        {"from": [peer], "ports": web},
        {"from": [scraper], "ports": _tcp(METRICS_PORT)},
        *_load_ingress(docs, env, load),
    ]:
        yield (
            f"ingress must be only TCP {WEB_PORT} (with HTTPS also {TLS_PORT}) from "
            "the cloudflared pods, "
            f"TCP {METRICS_PORT} from vmagent and, with the load, TCP {LOAD_PORT} "
            f"from the load pods of {_load_owners(docs, env)}"
        )


def _namespace_peer(name: str) -> dict[str, Any]:
    labels = {"kubernetes.io/metadata.name": name}
    return {"namespaceSelector": {"matchLabels": labels}}


def _tcp(port: int) -> list[dict[str, Any]]:
    return [{"protocol": "TCP", "port": port}]


def _admitted(listener: Mapping[str, Any]) -> list[str]:
    """The namespaces whose routes a listener admits."""
    selector = _dig(listener, "allowedRoutes", "namespaces", "selector")
    rules = _list(_dig(selector, "matchExpressions"))
    return [str(name) for rule in rules for name in _list(rule.get("values"))]


def _listeners(docs: Docs) -> dict[str, Any]:
    """Every listener by ``<gateway>/<listener>``."""
    return {
        f"{_dig(doc, 'metadata', 'name')}/{item.get('name')}": item
        for doc in docs
        if doc.get("kind") == "Gateway"
        for item in _list(_dig(doc, "spec", "listeners"))
    }


def _single_servers(rule: Mapping[str, Any]) -> bool:
    """Whether an egress rule allows only single API server addresses."""
    cidrs = [str(_dig(item, "ipBlock", "cidr")) for item in _list(rule.get("to"))]
    single = bool(cidrs) and all(cidr.endswith("/32") for cidr in cidrs)
    return single and rule.get("ports") == _tcp(API_PORT)


def _metrics_problems(docs: Docs) -> Iterator[str]:
    """ED002: metrics by route and Service on their own ClusterIP Service."""
    arguments = _arguments(docs)
    for name in ("Routers", "Services"):
        if f"--metrics.prometheus.add{name}Labels=true" not in arguments:
            yield f"the metrics must carry the labels of {name.lower()}"
    spec = _dig(_find(docs, "Service", f"{TRAEFIK}-metrics"), "spec")
    ports = [port.get("port") for port in _list(_dig(spec, "ports"))]
    if _dig(spec, "type") != "ClusterIP" or ports != [METRICS_PORT]:
        yield f"Service traefik-metrics must be ClusterIP with only {METRICS_PORT}"


def _helper_ways(docs: Docs) -> list[dict[str, Any]]:
    """The egress to the programs beside Traefik that are on."""
    return [
        {
            "to": [{"podSelector": {"matchLabels": {"app.kubernetes.io/name": name}}}],
            "ports": _tcp(port),
        }
        for name, port in ((GUARD, WEB_PORT), (WAF, WAF_PORT))
        if _find(docs, "Deployment", name)
    ]


def _egress_problems(docs: Docs) -> Iterator[str]:
    """ED004: egress is DNS, the API servers, the route namespaces and two helpers."""
    egress = _list(_dig(_find(docs, "NetworkPolicy"), "spec", "egress"))
    if egress[3:] != _helper_ways(docs):
        yield f"after the third egress rule only {GUARD} and {WAF} may follow, if on"
    if len(egress) < 3:
        yield f"egress must have at least 3 rules, got {len(egress)}"
        return
    peer = _namespace_peer("kube-system")
    peer["podSelector"] = {"matchLabels": {"k8s-app": "kube-dns"}}
    ports = [{"protocol": "UDP", "port": 53}, *_tcp(53)]
    if egress[0] != {"to": [peer], "ports": ports}:
        yield "the first egress rule must be DNS to kube-dns"
    if not _single_servers(egress[1]):
        yield f"the second egress rule must be TCP {API_PORT} to /32 addresses"
    names = sorted(
        {name for item in _listeners(docs).values() for name in _admitted(item)}
    )
    want = {"to": [_namespace_peer(name) for name in names], "ports": _tcp(8080)}
    if egress[2] != want:
        yield f"the third egress rule must be TCP 8080 to {names}"


def _guarded(docs: Docs) -> bool:
    return bool(_find(docs, "Deployment", GUARD))


def _guard_problems(docs: Docs) -> Iterator[str]:
    """ED011: the token guard is on with the CRD provider only, and is closed."""
    on = _guarded(docs)
    provider = "--providers.kubernetescrd"
    if any(str(item).startswith(provider) for item in _arguments(docs)) != on:
        yield "the CRD provider of Traefik must be on exactly while the guard is"
    if on:
        yield from _closed_guard_problems(docs)


def _closed_guard_problems(docs: Docs) -> Iterator[str]:
    """ED011: the guard is the pinned Traefik, and only Traefik can reach it."""
    guard = _dig(_find(docs, "Deployment", GUARD), "spec", "template", "spec")
    if _images(guard) != _images(_pod_spec(docs)):
        yield "the guard must run the pinned image of Traefik"
    if _dig(_find(docs, "Service", GUARD), "spec", "type") != "ClusterIP":
        yield "the Service of the guard must be ClusterIP"
    policy = _dig(_find(docs, "NetworkPolicy", GUARD), "spec")
    traefik = {"podSelector": {"matchLabels": _pod_selector(docs)}}
    rules = (_dig(policy, "ingress"), _dig(policy, "egress"))
    if rules != ([{"from": [traefik], "ports": _tcp(WEB_PORT)}], []):
        yield f"only Traefik may reach the guard, on TCP {WEB_PORT}, and it nobody"


def _images(spec: Any) -> list[Any]:
    return [item.get("image") for item in _list(_dig(spec, "containers"))]


def _options(docs: Docs, option: str) -> list[str]:
    """The values of one option of Traefik."""
    arguments = [str(item).partition("=") for item in _arguments(docs)]
    return [value for name, _equals, value in arguments if name == option]


def _waf_problems(docs: Docs) -> Iterator[str]:
    """ED013: the firewall sees every request, and only Traefik can reach it."""
    on = bool(_find(docs, "Deployment", WAF))
    served = {name for _port, name in _entry_points(docs)}
    for name in sorted(served & {"web", "websecure", LOAD}):
        chains = _options(docs, f"--entryPoints.{name}.http.middlewares")
        asked = ",".join(WAF_CHAIN) in ",".join(chains)
        if asked is not on:
            yield f"the entry point {name} must ask {WAF} exactly while it is on"
    # Whoever reaches this entry point could write lines into the log of the firewall.
    addresses = _options(docs, "--entryPoints.waf.address")
    if addresses != ["127.0.0.1:8002/tcp"] * on:
        yield "the entry point waf must exist only with the firewall, on 127.0.0.1"
    if on:
        yield from _closed_waf_problems(docs)


def _closed_waf_problems(docs: Docs) -> Iterator[str]:
    """ED013: the firewall has no way out, and only Traefik has a way in."""
    if _dig(_find(docs, "Service", WAF), "spec", "type") != "ClusterIP":
        yield f"the Service {WAF} must be ClusterIP"
    policy = _dig(_find(docs, "NetworkPolicy", WAF), "spec")
    traefik = {"podSelector": {"matchLabels": _pod_selector(docs)}}
    rules = (_dig(policy, "ingress"), _dig(policy, "egress"))
    if rules != ([{"from": [traefik], "ports": _tcp(WAF_PORT)}], []):
        yield f"only Traefik may reach {WAF}, on TCP {WAF_PORT}, and it nobody"


def _guard_project(guarded: bool, project: Any) -> list[pt.Finding]:
    """ED011: the project allows the kind of the tokens only while a guard is on."""
    allowed = pt._kinds(_dig(project, "spec", "namespaceResourceWhitelist"))
    if bool(allowed & GUARD_KINDS) == guarded:
        return []
    message = f"must allow SealedSecret exactly while {GUARD} is on in an environment"
    return [pt.Finding("ED011", PROJECT, "namespaceResourceWhitelist", message)]


def _addon_values(root: Path, addon: str, env: str) -> Any:
    folder = root / pt.ADDONS_DIR / addon
    files = (folder / "values.yaml", folder / f"values-{env}.yaml")
    return pt._merge(*map(pt._load_yaml_file, files))


def _unsealed(root: Path) -> Iterator[pt.Finding]:
    """ED011: without Sealed Secrets in this namespace the guard gets no tokens."""
    for env in CHECKED_ENVIRONMENTS:
        if not _dig(_addon_values(root, ADDON, env), "shadow", "enabled"):
            continue
        sealed = _addon_values(root, "sealed-secrets", env)
        watched = _dig(sealed, "sealed-secrets", "additionalNamespaces")
        if not _dig(sealed, "enabled") or ADDON not in _list(watched):
            file = f"{pt.ADDONS_DIR}/sealed-secrets/values-{env}.yaml"
            message = f"must be on and watch {ADDON} while {GUARD} is on"
            yield pt.Finding("ED011", file, "additionalNamespaces", message)


def _token_dates(root: Path) -> Iterator[pt.Finding]:
    """ED011: the age of every token in use is watched, and of no other."""
    for env in CHECKED_ENVIRONMENTS:
        shadow = _dig(_addon_values(root, ADDON, env), "shadow")
        dates = _dig(_addon_values(root, "observability", env), "rules", "shadowTokens")
        tokens = _dig(shadow, "tokens") if _dig(shadow, "enabled") else {}
        used = {name for name, item in tokens.items() if _dig(item, "current")}
        if used != set(dates):
            file = f"{pt.ADDONS_DIR}/observability/values-{env}.yaml"
            message = f"must have the date of exactly these tokens: {sorted(used)}"
            yield pt.Finding("ED011", file, "rules.shadowTokens", message)


def _pod_selector(docs: Docs) -> Any:
    return _dig(_find(docs, "NetworkPolicy"), "spec", "podSelector", "matchLabels")


def _role_problems(role: Mapping[str, Any], cluster_wide: bool) -> Iterator[str]:
    name = _dig(role, "metadata", "name")
    for rule in _list(role.get("rules")):
        resources = set(_list(rule.get("resources")))
        if cluster_wide and {"secrets", "*"} & resources:
            yield f"{name} reads Secrets cluster-wide"
        status = all(str(item).endswith("/status") for item in resources)
        if set(_list(rule.get("verbs"))) - ({"update"} if status else READ_VERBS):
            yield f"{name} may do more than read and update status"


def _access_problems(docs: Docs) -> Iterator[str]:
    """ED005: no cluster-wide Secret access, and no writes except to status."""
    bound = {
        _dig(doc, "roleRef", "name")
        for doc in docs
        if doc.get("kind") == "ClusterRoleBinding"
    }
    for doc in docs:
        if doc.get("kind") == "ClusterRole":
            yield from _role_problems(doc, _dig(doc, "metadata", "name") in bound)


def _want_listeners(
    docs: Docs, env: str, load: bool, tls: bool
) -> dict[str, tuple[str, int, str | None, list[str]]]:
    """Protocol, port, host and owners of every listener that may exist."""
    zone, website = ZONES[env], WEBSITES[env]
    report = {REPORT} & set(_admitted(_listeners(docs).get("edge/apex", {})))
    hosts: dict[str, tuple[str, list[str]]] = {
        "edge/apex": (zone, ["holding-page", *report, website]),
        "edge/app": (f"app.{zone}", _with_crm(docs, env, HOLDING)),
        "edge/www": (f"www.{zone}", ["holding-page", website]),
    }
    # Optional until the launch of the gateway; only the gateway may ever own it.
    if "edge/api" in _listeners(docs):
        hosts["edge/api"] = (f"api.{zone}", [GATEWAYS[env]])
    want: dict[str, tuple[str, int, str | None, list[str]]] = {
        name: ("HTTP", WEB_PORT, *rest) for name, rest in hosts.items()
    }
    if tls:
        want |= {
            f"{name}-tls": ("HTTPS", TLS_PORT, *rest) for name, rest in hosts.items()
        }
    if load:
        # Never on the public Gateway: a visitor route without sectionName would attach.
        want[f"{LOAD_GATEWAY}/{LOAD}"] = (
            "HTTP",
            LOAD_PORT,
            None,
            _load_owners(docs, env),
        )
    return want


def _owner_problems(docs: Docs, env: str, load: bool, tls: bool) -> Iterator[str]:
    """ED008: each listener has its host, its port and its owners only."""
    want = _want_listeners(docs, env, load, tls)
    termination = {
        "mode": "Terminate",
        "certificateRefs": [{"group": "", "kind": "Secret", "name": TLS_SECRET}],
    }
    got = _listeners(docs)
    if got.keys() != want.keys():
        yield f"the listeners must be {sorted(want)}, got {sorted(got)}"
    for name in sorted(got.keys() & want.keys()):
        item, (protocol, port, host, owners) = got[name], want[name]
        entry = (item.get("protocol"), item.get("port"), item.get("hostname"))
        if entry != (protocol, port, host):
            yield f"listener {name} must be {protocol} {port} for {host}, got {entry}"
        if item.get("tls") != (termination if protocol == "HTTPS" else None):
            yield f"listener {name} must use only the certificate {TLS_SECRET} of HTTPS"
        if sorted(_admitted(item)) != sorted(owners):
            yield f"listener {name} must admit only {owners}, got {_admitted(item)}"


def _bundle_problems(docs: Docs) -> Iterator[str]:
    """ED006: the Gateway API CRDs come first and are never pruned or deleted."""
    crds = [doc for doc in docs if doc.get("kind") == CRD_KIND]
    if not crds:
        yield "the render has no Gateway API CRDs"
    for doc in crds:
        notes = _dig(doc, "metadata", "annotations") or {}
        options = notes.get(pt.SYNC_OPTIONS_KEY)
        wave = str(notes.get(SYNC_WAVE_KEY))
        if options != "Prune=false,Delete=false" or not wave.startswith("-"):
            yield f"{_dig(doc, 'metadata', 'name')} is unprotected or not applied first"


def _project_problems(docs: Docs, project: Any) -> Iterator[str]:
    """ED007: the AppProject allows exactly the kinds of the render.

    The kind of the guard is the matter of ED011: test may have the guard before prod.
    """
    kinds = {_group_kind(doc) for doc in docs} - GUARD_KINDS
    spec = _dig(project, "spec")
    for key, want in (
        ("clusterResourceWhitelist", kinds & CLUSTER_KINDS),
        ("namespaceResourceWhitelist", kinds - CLUSTER_KINDS),
    ):
        got = pt._kinds(_dig(spec, key)) - GUARD_KINDS
        if got != want:
            extra, missing = sorted(got - want), sorted(want - got)
            yield f"{key}: not in the render {extra}, missing {missing}"


def _image_problems(docs: Docs, pin: Any) -> Iterator[str]:
    """ED001: the Traefik image is the pinned one."""
    pinned = {
        f"{item.get('name')}:{item.get('tag')}@{item.get('digest')}"
        for item in _list(_dig(pin, "images"))
    }
    images = {item.get("image") for item in _list(_dig(_pod_spec(docs), "containers"))}
    if not images or images - pinned:
        yield f"images {sorted(map(str, images))} must be the pinned ones"


def findings(
    env: str,
    docs: Docs,
    pin: Any,
    project: Any,
    load: bool = False,
    tls: bool = False,
) -> list[pt.Finding]:
    """All findings of one environment's enabled render."""
    rules = [
        ("ED001", _image_problems(docs, pin)),
        ("ED002", _service_problems(docs, tls)),
        ("ED002", _tls_problems(docs, tls)),
        ("ED002", _pod_problems(docs)),
        ("ED002", _metrics_problems(docs)),
        ("ED004", _network_problems(docs, env, load, tls)),
        ("ED004", _egress_problems(docs)),
        ("ED005", _access_problems(docs)),
        ("ED006", _bundle_problems(docs)),
        ("ED008", _owner_problems(docs, env, load, tls)),
        ("ED010", _gateway_problems(docs)),
        ("ED010", _load_problems(docs, load)),
        ("ED011", _guard_problems(docs)),
        ("ED012", _address_problems(docs)),
        ("ED013", _waf_problems(docs)),
    ]
    if env == "prod":
        # Prod holds every kind; test has no PodDisruptionBudget.
        rules += [
            ("ED003", _availability_problems(docs)),
            ("ED007", _project_problems(docs, project)),
        ]
    return [
        pt.Finding(rule, CHART, f"render[{env}]", message)
        for rule, messages in sorted(rules, key=lambda item: item[0])
        for message in messages
    ]


def _secret_problem(spec: Any) -> str:
    """Why an AppProject may write a kind that is, or creates, a Secret."""
    allowed = pt._kinds(_dig(spec, "namespaceResourceWhitelist"))
    if not allowed or any("*" in f"{group}{kind}" for group, kind in allowed):
        return "must list each kind that it may write in namespaceResourceWhitelist"
    names = ", ".join(kind for _group, kind in sorted(allowed & SECRETS))
    return f"must not allow {names}" if names else ""


def secret_findings(root: Path) -> list[pt.Finding]:
    """ED009: no project may write a Secret where Traefik can read it.

    The owner accepted Traefik's Secret access only while the route namespaces hold
    no Secret (ADR-52). Many kinds create one, so each project needs an allowlist.
    """
    found = []
    for path in sorted((root / pt.PROJECTS_DIR).glob("*.yaml")):
        spec = _dig(pt._load_yaml_file(path), "spec")
        targets = {item.get("namespace") for item in _list(_dig(spec, "destinations"))}
        problem = _secret_problem(spec)
        if targets & ROUTE_NAMESPACES and problem:
            where = f"{pt.PROJECTS_DIR}/{path.name}"
            message = f"{problem} (reaches {sorted(targets & ROUTE_NAMESPACES)})"
            found.append(pt.Finding("ED009", where, "spec", message))
    return found


def _load_values(load: bool) -> dict[str, Any]:
    """Turn the load on or off, whatever the values of the environment say."""
    switch = {LOAD: {"enabled": load}}
    return {TRAEFIK: {"ports": switch, "service": {"additionalServices": switch}}}


def _plain_values(load: bool) -> dict[str, Any]:
    """The same without the HTTPS listeners, also after an environment has them."""
    off = {"enabled": False}
    http = {"gateway": {"tls": off}, TRAEFIK: {"ports": {"websecure": off}}}
    return pt._merge(http, _load_values(load))


def _tls_values(root: Path) -> dict[str, Any]:
    """The values that turn on the HTTPS listeners; the load stays off."""
    return pt._merge(_load_values(False), pt._load_yaml_file(root / TLS_VALUES))


def _shadow_values(root: Path, env: str) -> dict[str, Any]:
    """The values that turn on the token guard for the website; the load stays off."""
    spaces = {"namespaces": [WEBSITES[env]]}
    providers = {"providers": {"kubernetesCRD": spaces}}
    own = {"shadow": spaces, TRAEFIK: providers}
    values = pt._merge(pt._load_yaml_file(root / SHADOW_VALUES), own)
    return pt._merge(_plain_values(False), values)


def _waf_values(root: Path) -> dict[str, Any]:
    """The values that turn on the firewall, with the entry point of the load."""
    return pt._merge(_plain_values(True), pt._load_yaml_file(root / WAF_VALUES))


def _beside_waf(root: Path, env: str, values: dict[str, Any]) -> dict[str, Any]:
    """Add the firewall to the lists of ``values`` where the environment has it on.

    Helm replaces a list as a whole, so a file for one part would take it out again.
    """
    if not _dig(_addon_values(root, ADDON, env), "waf", "enabled"):
        return values
    more = pt._load_yaml_file(root / WAF_VALUES)[TRAEFIK]
    traefik = values[TRAEFIK]
    if ARGUMENTS in traefik:
        both = [*dict.fromkeys([*traefik[ARGUMENTS], *more[ARGUMENTS]])]
        values = pt._merge(values, {TRAEFIK: {ARGUMENTS: both}})
    for name in traefik["ports"]:
        used = _list(_dig(traefik, "ports", name, "http", "middlewares"))
        if used and WAF_CHAIN[-1] not in used:
            chain = {"middlewares": [used[0], *WAF_CHAIN, *used[1:]]}
            values = pt._merge(values, {TRAEFIK: {"ports": {name: {"http": chain}}}})
    return values


def _report_values(root: Path, env: str) -> dict[str, Any]:
    """Return the values that let the release report answer on the apex."""
    values = _addon_values(root, ADDON, env)
    apex = values["gateway"]["listeners"]["apex"]
    names = sorted({*apex["namespaces"], REPORT})
    provider = values[TRAEFIK]["providers"]["kubernetesGateway"]
    more = {
        "gateway": {"listeners": {"apex": {"namespaces": names}}},
        TRAEFIK: {
            "providers": {
                "kubernetesGateway": {
                    "namespaces": sorted({*provider["namespaces"], REPORT})
                }
            }
        },
    }
    return pt._merge(_plain_values(True), more)


def run_check(root: Path, helm: str, runner: pt.Runner) -> list[pt.Finding]:
    """Render test and prod with ``enabled: true`` and check the result."""
    pin = _dig(pt._load_yaml_file(root / pt.PINS_PATH), "addons", ADDON)
    project = pt._load_yaml_file(root / PROJECT)
    found = []
    guarded = False
    for env in CHECKED_ENVIRONMENTS:
        variants: list[tuple[dict[str, Any], dict[str, bool]]] = [
            (_plain_values(False), {}),
            (_plain_values(True), {"load": True}),
            (_shadow_values(root, env), {}),
            (_waf_values(root), {"load": True}),
            (_tls_values(root), {"tls": True}),
            (_report_values(root, env), {"load": True}),
        ]
        if env == "prod":
            api = pt._merge(_plain_values(True), pt._load_yaml_file(root / API_VALUES))
            variants.append((api, {"load": True}))
        for number, (values, switches) in enumerate(variants):
            more = _beside_waf(root, env, values)
            docs = render(helm, root, env, ADDON, runner, more)
            found += findings(env, docs, pin, project, **switches)
            # Only the first two show what the environment itself has.
            guarded = guarded or (number < 2 and _guarded(docs))
        for addon in (HOLDING, REPORT):
            page = render(helm, root, env, addon, runner)
            found += [
                pt.Finding("ED009", addon, f"render[{env}]", f"{kind} is not allowed")
                for _group, kind in sorted({_group_kind(doc) for doc in page} & SECRETS)
            ]
    found += [*_guard_project(guarded, project)]
    found += [*_token_dates(root), *_unsealed(root)]
    return found + secret_findings(root)


# ----------------------------------------------------------------------- e2e

CLIENT_ADDRESS = "203.0.113.7"
FORGED_ADDRESS = "198.51.100.66"
FORGED_HEADERS = (
    "X-Forwarded-For",
    "X-Real-IP",
    "X.Real.IP",
    "X_Real_IP",
    "X_Forwarded_For",
    "Forwarded",
)
CERT_MANAGER = "cert-manager"
REPLICATOR = "replicator"
TLS_CLIENT = "tls-client"
TLS_SCRIPT = "tests/fixtures/platform/edge/tls_client.py"
# Names with more than letters, digits and "-"; the last two are no HTTP names at all.
BAD_HEADERS = ("X_Probe", "X.Probe", "X~Probe", "X@Probe", "X Probe")
BAD_VALUE = "must-not-pass"
HOLDING_TEXT = "VilnaCRM is being prepared"
NAMESPACES = pt.NAMESPACES_ADDON
REFRESH = f"{pt.ARGOPROJ}/refresh=hard"
PSA_ENFORCE = "pod-security.kubernetes.io/enforce"
ECHO_PATH = "/edge-echo"
EXEMPTION = {"namespace": "default", "daemonSet": "edge-agent", "ports": [9100]}
ECHO_MANIFEST = "tests/fixtures/platform/edge/header-echo.yaml"
EDGE_HOST = f"{TRAEFIK}.{ADDON}.svc.cluster.local"
DENIED = "hostPort is allowed only for TCP 80 and 443"
DAEMON_SET_CONTROLLER = "system:serviceaccount:kube-system:daemon-set-controller"
POLL_SECONDS = 2.0


@dataclass(frozen=True)
class Session:
    """One e2e phase on an existing disposable cluster."""

    kube: pt.Kube
    root: Path
    repo: Path
    cluster: str
    image: str

    def deadline(self) -> float:
        """The end of one wait."""
        return self.kube.monotonic() + self.kube.timeout


def _note(line: str) -> None:
    print(f"edge: {line}", flush=True)


def _apply(session: Session, objects: Sequence[Mapping[str, Any]]) -> None:
    session.kube.run(*pt.APPLY, "-f", "-", input_text=tpt._items(*objects))


def _enable(session: Session, addon: str, **extra: Any) -> None:
    """Turn an add-on on in the local values of the served repository."""
    path = session.root / pt.ADDONS_DIR / addon / "values-local.yaml"
    values = {**pt._load_yaml_file(path), "enabled": True, **extra}
    path.write_text(yaml.safe_dump(values, sort_keys=False), encoding="utf-8")


def _enable_namespaces(
    session: Session, names: Sequence[str] = (ADDON, HOLDING)
) -> None:
    path = session.root / pt.ADDONS_DIR / NAMESPACES / "values-local.yaml"
    values = pt._load_yaml_file(path)
    for name in names:
        values["namespaces"][name] = {"enabled": True}
    path.write_text(yaml.safe_dump(values, sort_keys=False), encoding="utf-8")


def _sync(session: Session, message: str, names: Sequence[str]) -> None:
    """Commit the change and wait until Argo CD has it Synced and Healthy."""
    _wait_synced(session, message, names, _commit(session, message, names))


def _commit(session: Session, message: str, names: Sequence[str]) -> str:
    """Commit the change, tell Argo CD about it and return the commit."""
    sha = pt.commit_served(session.root, session.kube.runner, message)
    space = ("--namespace", pt.ARGOCD_NAMESPACE)
    apps = [f"application/{name}" for name in names]
    session.kube.run(*space, "annotate", *apps, f"argocd.{REFRESH}", "--overwrite")
    return sha


def _wait_synced(
    session: Session, message: str, names: Sequence[str], sha: str
) -> None:
    """Wait until Argo CD has the commit Synced and Healthy."""
    # Two waits' worth: a failed first sync is retried after up to 155 seconds.
    end = session.deadline() + session.kube.timeout
    while True:
        found = pt._applications(session.kube)
        late = [name for name in names if not _at(found.get(name), sha)]
        if not late:
            break
        if session.kube.monotonic() >= end:
            detail = "; ".join(pt._app_status(name, found.get(name)) for name in late)
            raise pt.E2EError(f"not Synced and Healthy at {sha}: {detail}")
        session.kube.sleep(POLL_SECONDS)
    _note(f"{message}: {', '.join(names)} Synced and Healthy")


def _at(app: Any, sha: str) -> bool:
    return pt._ready(app) and _dig(app, "status", "sync", "revision") == sha


def _install(session: Session) -> None:
    """Enable the add-ons in the order of docs/edge.md, through Argo CD."""
    labels = {PSA_ENFORCE: "restricted"}
    spaces = [
        {
            "apiVersion": "v1",
            "kind": "Namespace",
            "metadata": {"name": name, "labels": labels},
        }
        for name in (CONNECTOR_NAMESPACE, SCRAPER_NAMESPACE)
    ]
    _apply(session, spaces)
    _enable_namespaces(session)
    _sync(session, "turn on the namespaces", [NAMESPACES])
    for name in (ADDON, HOLDING):
        found = session.kube.json("get", "namespace", name)
        if _dig(found, "metadata", "labels", PSA_ENFORCE) != "restricted":
            raise pt.E2EError(f"namespace {name} does not enforce restricted")
    cidrs = _api_server(session)
    exempt = {"enabled": True, "exemptions": [EXEMPTION]}
    _enable(session, ADDON, apiServer={"cidrs": cidrs}, hostPortPolicy=exempt)
    _enable(session, HOLDING)
    target = {"namespace": ADDON, "ports": [METRICS_PORT]}
    _enable(session, SCRAPER_NAMESPACE, targets=[*_scraped(session), target])
    names = [ADDON, HOLDING, SCRAPER_NAMESPACE]
    _sync(session, "turn on the edge, its metrics and the holding page", names)
    ready = ("wait", "--for=condition=Programmed", "gateway/edge")
    end = session.deadline()
    session.kube.retry("--namespace", ADDON, *ready, deadline=end)
    _note("Gateway edge/edge is Programmed")


def _scraped(session: Session) -> list[Any]:
    """The scrape targets that the local values already have."""
    path = session.root / pt.ADDONS_DIR / SCRAPER_NAMESPACE / "values-local.yaml"
    return _list(pt._load_yaml_file(path).get("targets"))


def _api_server(session: Session) -> list[str]:
    """The API server addresses behind the Service, which differ per cluster."""
    data = session.kube.json("--namespace", "default", "get", "endpoints", "kubernetes")
    subset = _list(data.get("subsets"))[0]
    return [f"{item['ip']}/32" for item in subset["addresses"]]


def _pod(
    session: Session, namespace: str, name: str, labels: Mapping[str, str]
) -> dict[str, Any]:
    spec = tpt._pod_spec(session.image, "exec sleep 3600", "Never")
    meta = {"name": name, "namespace": namespace, "labels": dict(labels)}
    return {"apiVersion": "v1", "kind": "Pod", "metadata": meta, "spec": spec}


def _start(session: Session) -> None:
    """Start the header echo of docs/edge.md, the connector and an intruder."""
    text = (session.repo / ECHO_MANIFEST).read_text(encoding="utf-8")
    objects = list(yaml.safe_load_all(text))
    pods = [
        next(item for item in objects if item["kind"] == "Pod"),
        _pod(session, CONNECTOR_NAMESPACE, "connector", CONNECTOR),
        _pod(session, CONNECTOR_NAMESPACE, "intruder", {"app": "intruder"}),
        _pod(session, SCRAPER_NAMESPACE, "vmagent", SCRAPER_POD),
    ]
    _apply(session, [*objects, *pods[1:]])
    end = session.deadline()
    for pod in pods:
        meta = pod["metadata"]
        target = ("--namespace", meta["namespace"], f"pod/{meta['name']}")
        session.kube.retry("wait", "--for=condition=Ready", *target, deadline=end)


def _exec(
    session: Session, pod: str, script: str, namespace: str = CONNECTOR_NAMESPACE
) -> str:
    space = ("--namespace", namespace)
    return session.kube.run(*space, "exec", pod, "--", "sh", "-c", script)


def _request(session: Session, host: str, path: str = "/") -> str:
    """Send one request with forged address headers from the connector pod."""
    script = _script(host, path, f"{EDGE_HOST} 80")
    return _exec(session, "connector", script)


def _script(host: str, path: str, target: str) -> str:
    """The shell line that sends one request with every address header."""
    lines = [
        f"GET {path} HTTP/1.1",
        f"Host: {host}",
        f"CF-Connecting-IP: {CLIENT_ADDRESS}",
    ]
    lines += [f"{name}: {FORGED_ADDRESS}" for name in FORGED_HEADERS[:-1]]
    lines += [f"Forwarded: for={FORGED_ADDRESS}", "Connection: close", "", ""]
    text = "\\r\\n".join(lines)
    # The sleep keeps the client side open: Traefik drops a half-closed request.
    return f"(printf '{text}'; sleep 2) | nc -w 5 {target} || true"


def _answer(session: Session, host: str, path: str = "/") -> str:
    """The first 200 answer for a host; a route needs a moment to load."""
    end = session.deadline()
    answer = _request(session, host, path)
    while " 200 " not in answer.partition("\n")[0]:
        if session.kube.monotonic() >= end:
            raise pt.E2EError(f"no 200 for {host}{path} through the edge: {answer!r}")
        session.kube.sleep(POLL_SECONDS)
        answer = _request(session, host, path)
    return answer


def _check_holding_page(session: Session, hosts: Sequence[str]) -> None:
    """Every public host serves the real holding page through Traefik."""
    for host in hosts:
        answer = _answer(session, host)
        if HOLDING_TEXT not in answer:
            raise pt.E2EError(f"{host} does not serve the holding page: {answer!r}")
        _note(f"{host} serves the holding page")


def _check_headers(session: Session, host: str) -> None:
    """Forged addresses are gone, and an unknown host gets 404."""
    answer = _answer(session, host, ECHO_PATH)
    if CLIENT_ADDRESS not in answer:
        raise pt.E2EError(f"CF-Connecting-IP did not reach the backend: {answer!r}")
    if FORGED_ADDRESS in answer:
        raise pt.E2EError(f"a forged client address reached the backend: {answer!r}")
    _note("CF-Connecting-IP kept, forged address headers dropped")
    unknown = _request(session, "unknown.example")
    if " 404 " not in unknown.partition("\n")[0]:
        raise pt.E2EError(f"an unknown host was not answered with 404: {unknown!r}")
    _note("an unknown host gets 404")


def _metrics_targets(session: Session) -> list[tuple[str, int]]:
    """Address and port of each pod behind the metrics Service.

    The collector finds its targets through these slices, so a wrong selector or
    port name of the Service leaves none.
    """
    label = f"kubernetes.io/service-name={TRAEFIK}-metrics"
    data = session.kube.json("--namespace", ADDON, "get", "endpointslices", "-l", label)
    return [
        (str(address), int(port["port"]))
        for item in _list(data.get("items"))
        for port in _list(item.get("ports"))
        if port.get("name") == METRICS_PORT_NAME
        for endpoint in _list(item.get("endpoints"))
        for address in _list(endpoint.get("addresses"))
    ]


def _request_counts(session: Session) -> list[str]:
    """The request counters of every Traefik pod, read as the collector does."""
    script = "; ".join(
        f"wget -q -T 5 -O - http://{address}:{port}/metrics || true"
        for address, port in _metrics_targets(session)
    )
    text = _exec(session, "vmagent", script or "true", SCRAPER_NAMESPACE)
    return [
        line
        for line in text.splitlines()
        if line.startswith("traefik_service_requests_total{")
    ]


def _check_metrics(session: Session) -> None:
    """The scraper reads the requests of the holding page by backend Service."""
    end = session.deadline()
    lines = _request_counts(session)
    # A network policy needs a moment before it knows a new pod.
    while not any(f"-svc-{HOLDING}-{HOLDING}-" in line for line in lines):
        if session.kube.monotonic() >= end:
            raise pt.E2EError(f"no request count for the holding page: {lines[:5]}")
        session.kube.sleep(POLL_SECONDS)
        lines = _request_counts(session)
    _note("the metrics count the requests of the holding page by Service")


def _check_intruder(session: Session) -> None:
    """Other pods reach neither port, nor the connector the metrics (k3d only)."""
    if session.cluster != "k3d":
        _note("NetworkPolicy probe skipped on kind")
        return
    # Addresses that the collector has just read, so "blocked" is not a broken name.
    metrics = [f"{address} {port}" for address, port in _metrics_targets(session)]
    for pod, target in (
        ("intruder", f"{EDGE_HOST} 80"),
        *((pod, target) for pod in ("intruder", "connector") for target in metrics),
    ):
        script = f"nc -z -w 3 {target} && echo open || echo blocked"
        got = _exec(session, pod, script).strip()
        if got != "blocked":
            raise pt.E2EError(f"pod {pod} reached {target}: {got}")
        _note(f"pod {pod} is blocked from {target}")


@dataclass(frozen=True)
class PolicyCase:
    """One pod for the hostPort policy and whether it is admitted."""

    name: str
    admitted: bool
    namespace: str
    host_port: int = 0
    host_network: bool = False
    service: str = ""
    daemon_set: str = ""
    controller: bool = False


SVCLB = "svclb-traefik-00000000"
POLICY_CASES = (
    PolicyCase("hostPort 80 outside edge", False, "default", 80),
    PolicyCase("hostNetwork port outside edge", False, "default", 0, True),
    PolicyCase("no hostPort", True, "default"),
    PolicyCase("hostPort 443 in edge", True, ADDON, 443),
    PolicyCase("hostPort 8080 in edge", False, ADDON, 8080),
    PolicyCase(
        "ServiceLB labels alone",
        False,
        "kube-system",
        80,
        service=ADDON,
        daemon_set=SVCLB,
    ),
    PolicyCase(
        "ServiceLB of the edge",
        True,
        "kube-system",
        80,
        service=ADDON,
        daemon_set=SVCLB,
        controller=True,
    ),
    PolicyCase(
        "ServiceLB of another Service",
        False,
        "kube-system",
        80,
        service="website",
        daemon_set=SVCLB,
        controller=True,
    ),
    PolicyCase(
        "exempt DaemonSet",
        True,
        "default",
        9100,
        daemon_set="edge-agent",
        controller=True,
    ),
    PolicyCase(
        "exempt DaemonSet on another port",
        False,
        "default",
        9101,
        daemon_set="edge-agent",
        controller=True,
    ),
    PolicyCase(
        "owner name of an exempt DaemonSet alone",
        False,
        "default",
        9100,
        daemon_set="edge-agent",
    ),
)


def policy_pod(case: PolicyCase, image: str) -> dict[str, Any]:
    """The pod of one case, with the ServiceLB labels and the owner it claims."""
    port: dict[str, Any] = {"containerPort": 80}
    if case.host_port:
        port["hostPort"] = case.host_port
    spec = tpt._pod_spec(image, "exec sleep 1", "Never")
    spec["containers"][0]["ports"] = [port]
    if case.host_network:
        spec["hostNetwork"] = True
    meta: dict[str, Any] = {"name": "edge-policy", "namespace": case.namespace}
    if case.service:
        prefix = "svccontroller.k3s.cattle.io"
        meta["labels"] = {
            f"{prefix}/svcname": TRAEFIK,
            f"{prefix}/svcnamespace": case.service,
        }
    if case.daemon_set:
        meta["ownerReferences"] = [
            {
                "apiVersion": "apps/v1",
                "kind": "DaemonSet",
                "name": case.daemon_set,
                "uid": "00000000-0000-0000-0000-000000000000",
                "controller": True,
            }
        ]
    return {"apiVersion": "v1", "kind": "Pod", "metadata": meta, "spec": spec}


def _refusal(session: Session, case: PolicyCase) -> str:
    """The API error for the pod of ``case`` in a server dry-run, or ``""``."""
    argv = ["create", "--dry-run=server", "-f", "-"]
    if case.controller:
        argv += ["--as", DAEMON_SET_CONTROLLER]
    text = json.dumps(policy_pod(case, session.image))
    try:
        session.kube.run(*argv, input_text=text)
    except pt.ToolError as exc:
        return str(exc)
    return ""


def _merge_local(session: Session, addon: str, more: Mapping[str, Any]) -> None:
    """Merge values into the local values of the served repository."""
    path = session.root / pt.ADDONS_DIR / addon / "values-local.yaml"
    values = pt._merge(pt._load_yaml_file(path), more)
    path.write_text(yaml.safe_dump(values, sort_keys=False), encoding="utf-8")


def _install_tls(session: Session, hosts: Sequence[str]) -> None:
    """Turn on the HTTPS listeners in the order of docs/edge.md.

    The private CA of cert-manager stands for Let's Encrypt, which needs the token of
    the zone. No step handles the key of the certificate.
    """
    _enable_namespaces(session, (REPLICATOR,))
    _sync(session, "turn on the namespace of the replicator", [NAMESPACES])
    certificate = {"enabled": True, "issuer": "private-ca", "dnsNames": list(hosts)}
    _merge_local(session, CERT_MANAGER, {"originCertificate": certificate})
    secrets = {"replicationEnabled": {"secrets": True, "configMaps": False}}
    switch = {
        "enabled": True,
        "apiServer": {"cidrs": _api_server(session)},
        "kubernetes-replicator": secrets,
    }
    _merge_local(session, REPLICATOR, switch)
    names = [CERT_MANAGER, REPLICATOR]
    _sync(session, "turn on the origin certificate and its copy", names)
    _merge_local(session, ADDON, pt._load_yaml_file(session.repo / TLS_VALUES))
    _sync(session, "turn on the HTTPS listeners", [ADDON])
    ready = ("wait", "--for=condition=Programmed", "gateway/edge")
    end = session.deadline()
    session.kube.retry("--namespace", ADDON, *ready, deadline=end)
    pod = _pod(session, CONNECTOR_NAMESPACE, TLS_CLIENT, CONNECTOR)
    pod["spec"]["containers"][0]["image"] = _python_image(session.repo)
    pod["spec"]["containers"][0]["imagePullPolicy"] = "IfNotPresent"
    _apply(session, [pod])
    target = ("--namespace", CONNECTOR_NAMESPACE, f"pod/{TLS_CLIENT}")
    end = session.deadline()
    session.kube.retry("wait", "--for=condition=Ready", *target, deadline=end)


def _python_image(repo: Path) -> str:
    """The pinned Python image of the status page, which has a TLS client."""
    pins = pt._load_yaml_file(repo / pt.PINS_PATH)
    for item in _list(_dig(pins, "addons", "status-page", "images")):
        if str(item.get("name")).endswith("/python"):
            return f"{item['name']}:{item['tag']}@{item['digest']}"
    raise pt.UsageError("the pins of status-page have no Python image")


def _tls_probe(session: Session, host: str, *arguments: str) -> dict[str, Any]:
    """Run the TLS client of tests/fixtures/platform/edge in the connector's place."""
    script = (session.repo / TLS_SCRIPT).read_text(encoding="utf-8")
    space = ("--namespace", CONNECTOR_NAMESPACE)
    argv = ("python3", "-c", script, EDGE_HOST, host, *arguments)
    text = session.kube.run(*space, "exec", TLS_CLIENT, "--", *argv)
    try:
        return dict(json.loads(text))
    except ValueError as exc:
        raise pt.E2EError(f"the TLS client did not answer: {text!r}") from exc


def _tls_ready(session: Session, host: str) -> dict[str, Any]:
    """The first TLS 1.2 handshake with the issued certificate and a 200 answer."""
    end = session.deadline()
    while True:
        got = _tls_probe(session, host, "1.2", "http/1.1", ECHO_PATH)
        if host in got.get("names", []) and " 200 " in got.get("answer", ""):
            return got
        if session.kube.monotonic() >= end:
            raise pt.E2EError(f"no HTTPS answer for {host}: {got}")
        session.kube.sleep(POLL_SECONDS)


def _check_tls(session: Session, host: str) -> None:
    """TLS 1.2 is the floor, ALPN works, and forged headers are dropped (S3.2)."""
    answer = _tls_ready(session, host)["answer"]
    if CLIENT_ADDRESS not in answer or FORGED_ADDRESS in answer:
        raise pt.E2EError(f"HTTPS treats the headers in another way: {answer!r}")
    _note("HTTPS serves the certificate of cert-manager and drops forged headers")
    for version, protocol in (("1.2", "h2"), ("1.2", "http/1.1"), ("1.3", "h2")):
        got = _tls_probe(session, host, version, protocol)
        if (got.get("version"), got.get("alpn")) != (f"TLSv{version}", protocol):
            raise pt.E2EError(f"TLS {version} with ALPN {protocol} got {got}")
        _note(f"TLS {version} negotiates {protocol}")
    got = _tls_probe(session, host, "floor")
    # Alert 70 is protocol_version. The same message for TLS 1.2 must be accepted.
    if got != {"1.2": "handshake", "1.1": "alert 70"}:
        raise pt.E2EError(f"TLS 1.1 was not refused by the edge: {got}")
    _note("TLS 1.1 is refused")


def _check_header_names(session: Session, host: str) -> None:
    """No header with an odd name reaches the backend over HTTPS (S3.2)."""
    for name in BAD_HEADERS:
        got = _tls_probe(session, host, "1.2", "http/1.1", ECHO_PATH, name)
        answer = got.get("answer", "")
        first = answer.partition("\n")[0]
        if BAD_VALUE in answer or not (" 200 " in first or " 400 " in first):
            raise pt.E2EError(f"header {name!r} was not dropped or refused: {got}")
        _note(f"header {name!r} is {'dropped' if ' 200 ' in first else 'refused'}")


def _load_policy() -> dict[str, Any]:
    """Let one pod beside the connector reach the entry point of the load.

    In the namespace of a service only a Job with the fixed k6 script may have the label
    of the load, and k6 is not what sends the forged headers.
    """
    space = {"matchLabels": {"kubernetes.io/metadata.name": CONNECTOR_NAMESPACE}}
    source = {"namespaceSelector": space, "podSelector": {"matchLabels": LOAD_CLIENT}}
    ports = [{"protocol": "TCP", "port": LOAD_PORT}]
    return {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {"name": "e2e-load", "namespace": ADDON},
        "spec": {
            "podSelector": {"matchLabels": {"app.kubernetes.io/name": TRAEFIK}},
            "policyTypes": ["Ingress"],
            "ingress": [{"from": [source], "ports": ports}],
        },
    }


def _install_load(session: Session, host: str) -> None:
    """Turn on the host of the gateway and the load, with the values of test.

    The website stands for the gateway behind the load, because its tenant has the way
    there and the header echo runs in its namespace.
    """
    chart = session.repo / CHART
    values = pt._load_yaml_file(chart / "values-test.yaml")
    local = pt._load_yaml_file(chart / "values-local.yaml")
    listener, wanted = values["gateway"]["listeners"]["api"], values[TRAEFIK]
    watched = local[TRAEFIK]["providers"]["kubernetesGateway"]["namespaces"]
    spaces = {"namespaces": sorted([*watched, *listener["namespaces"]])}
    files = wanted["providers"]["file"]
    more = {
        "gateway": {"listeners": {"api": listener}},
        TRAEFIK: {
            "ports": wanted["ports"],
            "service": wanted["service"],
            "providers": {"kubernetesGateway": spaces, "file": files},
        },
    }
    _merge_local(session, ADDON, more)
    _sync(session, "turn on the host api and the synthetic load", [ADDON])
    text = (session.repo / ECHO_MANIFEST).read_text(encoding="utf-8")
    route = next(d for d in yaml.safe_load_all(text) if d["kind"] == "HTTPRoute")
    route["metadata"]["name"] = f"{route['metadata']['name']}-{LOAD}"
    route["spec"]["parentRefs"] = [{"name": LOAD_GATEWAY, "namespace": ADDON}]
    route["spec"]["hostnames"] = [host]
    pod = _pod(session, CONNECTOR_NAMESPACE, LOAD, LOAD_CLIENT)
    _apply(session, [route, _load_policy(), pod])
    target = ("--namespace", CONNECTOR_NAMESPACE, f"pod/{LOAD}")
    end = session.deadline()
    session.kube.retry("wait", "--for=condition=Ready", *target, deadline=end)


def _check_load_address(session: Session, host: str) -> None:
    """A pod of the cluster cannot name a client address; the tunnel still can."""
    target = f"{LOAD_SERVICE}.{ADDON}.svc.cluster.local {LOAD_PORT}"
    script, end = _script(host, ECHO_PATH, target), session.deadline()
    answer = _exec(session, LOAD, script)
    while " 200 " not in answer.partition("\n")[0]:
        if session.kube.monotonic() >= end:
            raise pt.E2EError(f"no 200 for the load of {host}: {answer!r}")
        session.kube.sleep(POLL_SECONDS)
        answer = _exec(session, LOAD, script)
    if CLIENT_ADDRESS in answer or FORGED_ADDRESS in answer:
        raise pt.E2EError(f"the load names a client address: {answer!r}")
    _note(f"{ADDRESS_HEADER} of a pod in the cluster is dropped")
    _check_headers(session, host)


def _open_edge_namespace(session: Session) -> None:
    """Let the policy decide alone in ``edge``.

    The namespace enforces ``restricted``, which refuses every hostPort before the
    policy is asked. Argo CD would restore the label, so its controller stops first.
    """
    controller = "argocd-application-controller"
    space = ("--namespace", pt.ARGOCD_NAMESPACE)
    session.kube.run(*space, "scale", f"statefulset/{controller}", "--replicas=0")
    gone = ("wait", "--for=delete", f"pod/{controller}-0")
    session.kube.retry(*space, *gone, deadline=session.deadline())
    label = f"{PSA_ENFORCE}=privileged"
    session.kube.run("label", "namespace", ADDON, label, "--overwrite")


def _check_policy(session: Session) -> None:
    """Try every case once the policy is active, which takes a few seconds."""
    end = session.deadline()
    while DENIED not in _refusal(session, POLICY_CASES[0]):
        if session.kube.monotonic() >= end:
            raise pt.E2EError("the hostPort policy did not become active")
        session.kube.sleep(POLL_SECONDS)
    for case in POLICY_CASES:
        message = _refusal(session, case)
        if case.admitted and message:
            raise pt.E2EError(f"policy case {case.name!r} was refused: {message}")
        if not case.admitted and DENIED not in message:
            raise pt.E2EError(f"policy case {case.name!r} was not refused: {message!r}")
        _note(f"policy: {case.name} {'admitted' if case.admitted else 'refused'}")


def _diagnose(session: Session) -> None:
    """Print what explains a failure; a broken cluster must not hide the cause."""
    space = ("--namespace", ADDON)
    for argv in (
        (*space, "get", "pods,events", "-o", "wide"),
        ("--namespace", HOLDING, "get", "pods,events", "-o", "wide"),
        ("--namespace", pt.ARGOCD_NAMESPACE, "get", "applications", "-o", "yaml"),
        (*space, "logs", "deployment/traefik", "--tail=50"),
        ("--namespace", CERT_MANAGER, "get", "pods,events,certificates", "-o", "wide"),
        ("get", "gateways,httproutes", "--all-namespaces", "-o", "yaml"),
    ):
        try:
            print(session.kube.run(*argv), flush=True)
        except pt.ToolError as exc:
            _note(f"no diagnostics: {exc}")


def run_e2e(session: Session) -> None:
    """Enable the edge on the disposable cluster and probe it."""
    chart = session.root / pt.ADDONS_DIR / HOLDING
    hosts = pt._load_yaml_file(chart / "values-local.yaml")["hostnames"]
    www = next(host for host in hosts if host.startswith("www."))
    try:
        _install(session)
        _start(session)
        _check_holding_page(session, hosts)
        _check_headers(session, www)
        _check_metrics(session)
        _check_intruder(session)
        _install_tls(session, hosts)
        _check_tls(session, www)
        _check_header_names(session, www)
        _install_load(session, www)
        _check_load_address(session, www)
        _open_edge_namespace(session)
        _check_policy(session)
    except (pt.E2EError, pt.ToolError):
        _diagnose(session)
        raise
    _note(f"passed on {session.cluster}")


# ----------------------------------------------------------------------- CLI


@dataclass(frozen=True)
class Deps:
    """Injectable side effects."""

    runner: pt.Runner = pt._run
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic


def _cmd_check(args: argparse.Namespace, deps: Deps) -> int:
    found = run_check(Path(args.root), args.helm, deps.runner)
    for item in found:
        print(item.render(), file=sys.stderr)
    return 1 if found else 0


def _cmd_e2e(args: argparse.Namespace, deps: Deps) -> int:
    timeout = pt._positive(args.timeout, "--timeout")
    kube = pt.Kube(
        args.kubectl,
        args.kubeconfig,
        deps.runner,
        timeout,
        deps.sleep,
        deps.monotonic,
    )
    repo = Path(args.repo)
    image = tpt._probe_image(repo)
    run_e2e(Session(kube, Path(args.root), repo, args.cluster, image))
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="platform_edge")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check")
    check.add_argument("--helm", required=True)
    check.add_argument("--root", default=str(pt.DEFAULT_ROOT))
    e2e = sub.add_parser("e2e")
    e2e.add_argument("--cluster", choices=("k3d", "kind"), required=True)
    for flag in ("kubectl", "kubeconfig", "repo", "root"):
        e2e.add_argument(f"--{flag}", required=True)
    e2e.add_argument("--timeout", type=int, default=pt.DEFAULT_TIMEOUT_SECONDS)
    return parser


def main(argv: Sequence[str] | None = None, deps: Deps | None = None) -> int:
    """Run the CLI; side effects are injectable for tests."""
    args = _build_parser().parse_args(argv)
    command = {"check": _cmd_check, "e2e": _cmd_e2e}[args.command]
    try:
        return command(args, deps or Deps())
    except pt.E2EError as exc:
        print(f"edge e2e failed: {exc}", file=sys.stderr)
        return 1
    except (pt.UsageError, tpt.UsageError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except pt.ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
