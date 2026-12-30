"""Rules TN001-TN014 and the projects generator of scripts/platform_tenancy.py."""

from __future__ import annotations

import base64
import copy
import re
import shutil
import subprocess  # nosec B404
import sys
import tempfile
import textwrap
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_platform_tree_support import (
    ENFORCED,
    FIXTURES,
    ROOT,
    add_tenancy,
    binding,
    load,
    make_tree,
    policy,
    pt,
    tpt,
    write,
)

RENDER_PASS = FIXTURES / "render/pass"
RENDER_FAIL = FIXTURES / "render/fail"
CATALOG_FAIL = FIXTURES / "catalog/fail"
TENANT_FILES = FIXTURES / "tenants"
TN012_MISSING = (
    "TN012 platform/projects platform-tenancy: AppProject platform-tenancy is missing"
)


def recorded_render(path: Path) -> str:
    """The recorded render of a pass fixture as multi-document helm text."""
    envelope = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert set(envelope) == {"tenant", "objects"} and envelope["tenant"] == path.stem
    return yaml.safe_dump_all(envelope["objects"])


PASS = {item.stem: recorded_render(item) for item in RENDER_PASS.glob("*.yaml")}
# TN016 renders this add-on, because the website is deployed in test. user-service has
# `kafka: true`, so it also needs the policy of the Kafka namespaces.
KAFKA = [policy(tpt.KAFKA_POLICY), binding(tpt.KAFKA_POLICY, "Deny")]
POLICIES = {"admission-policies": yaml.safe_dump_all([*ENFORCED, *KAFKA])}
PINNED_HELM = ROOT / ".artifacts/platform-tenancy/tools/bin/helm"
HELM = str(PINNED_HELM) if PINNED_HELM.is_file() else shutil.which("helm")
KUBE = tpt.kube_version(ROOT)


def runner_for(texts: dict[str, str], calls: list[Any] | None = None) -> Any:
    """A fake ``helm template`` that returns the recorded render per release."""

    def run(argv: list[str], **kwargs: Any) -> Any:
        if calls is not None:
            calls.append((argv, kwargs))
        name = argv[2].removeprefix("tenancy-")
        return subprocess.CompletedProcess(argv, 0, {**POLICIES, **texts}[name], "")

    return run


def render_for(texts: dict[str, str]) -> Any:
    def render(name: str, chart: Path, tenant_file: Path) -> str:
        return {**POLICIES, **texts}[name]

    return render


def cli(
    args: list[str], runner: Any, capsys: pytest.CaptureFixture[str]
) -> tuple[int, str]:
    code = tpt.main(args, tpt.Deps(runner=runner))
    return code, capsys.readouterr().err


def check_args(root: Path = ROOT, *extras: Path) -> list[str]:
    args = ["check", "--helm", sys.executable, "--root", str(root)]
    for extra in extras:
        args += ["--catalog-extra", str(extra)]
    return args


def codes(err: str) -> set[str]:
    return set(re.findall(r"^(TN\d{3}) ", err, re.MULTILINE))


def run_rules(root: Path, texts: dict[str, str] | None = None) -> list[str]:
    render = render_for(texts or PASS)
    return [item.render() for item in tpt.run_check(root, render)]


@pytest.fixture
def tenancy(tmp_path: Path) -> Path:
    """A synthetic tree with the real chart and website plus both fixtures."""
    return add_tenancy(make_tree(tmp_path / "repo"), "api-gateway", "probe-svc")


@pytest.fixture
def site(tmp_path: Path) -> Path:
    """A synthetic tree with the real chart and website only."""
    return add_tenancy(make_tree(tmp_path / "repo"))


def edit(root: Path, rel: str, change: Any) -> None:
    data = load(root, rel)
    change(data)
    write(root, rel, data)


# ---------------------------------------------------------------- T1, parity


def test_constants_match_platform_tree() -> None:
    pairs = {
        "CANONICAL_REPO": "CANONICAL_REPO",
        "REVISION": "REVISION",
        "IN_CLUSTER": "IN_CLUSTER",
        "ARGOCD_NAMESPACE": "ARGOCD_NAMESPACE",
        "TENANCY_DIR": "TENANCY_DIR",
        "TENANTS_DIR": "TENANTS_DIR",
        "PROJECTS_DIR": "PROJECTS_DIR",
        "APPSETS_DIR": "APPSETS_DIR",
        "ADDONS_DIR": "ADDONS_DIR",
        "ROOT_PROJECT": "ROOT_PROJECT",
        "ADDON_PREFIX": "ADDON_PROJECT_PREFIX",
        "TENANCY_PROJECT": "TENANCY_PROJECT",
        "TENANCY_APPSET": "TENANCY_APPSET_NAME",
    }
    for mine, theirs in pairs.items():
        assert getattr(tpt, mine) == getattr(pt, theirs), mine


def test_t1_repository_passes_with_recorded_renders() -> None:
    assert run_rules(ROOT) == []
    extras = [TENANT_FILES]
    assert tpt.run_check(ROOT, render_for(PASS), extras) == []


def test_cli_check_passes_and_runs_helm_per_tenant(
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[Any] = []
    code, err = cli(check_args(ROOT, TENANT_FILES), runner_for(PASS, calls), capsys)
    assert (code, err) == (0, "")
    names = [argv[2] for argv, _kwargs in calls]
    # TN016 renders the policies of both environments: the website is deployed in both.
    assert sorted(names) == [
        f"tenancy-{name}"
        for name in (
            *["admission-policies"] * 2,
            "api-gateway",
            "core-service",
            "crm",
            "notification-service",
            "probe-svc",
            "user-service",
            "website",
        )
        for _ in "ab"
    ]
    assert sum("--api-versions" in argv for argv, _kwargs in calls) == 9
    argv, kwargs = calls[0]
    assert argv[0] == sys.executable and argv[1] == "template"
    assert argv[3] == str(ROOT / "platform/tenancy")
    assert argv[4:8] == ["--namespace", argv[2].removeprefix("tenancy-"), *argv[6:8]]
    assert argv[6:8] == ["--kube-version", "1.34.13"]
    assert argv[8] == "-f"
    assert kwargs["env"]["HELM_CACHE_HOME"] == kwargs["env"]["HOME"]
    assert kwargs["check"] is False and kwargs["timeout"] == 120


@pytest.mark.skipif(HELM is None, reason="helm is not installed")
def test_recorded_pass_renders_match_real_helm(tmp_path: Path) -> None:
    render = tpt.helm_render(str(HELM), subprocess.run, str(tmp_path), KUBE)
    chart = ROOT / "platform/tenancy"
    files = {
        **{path.stem: path for path in (chart / "tenants").glob("*.yaml")},
        "probe-svc": TENANT_FILES / "probe-svc.yaml",
    }
    assert files.keys() == PASS.keys()
    for name, tenant_file in files.items():
        want = [doc for doc in yaml.safe_load_all(PASS[name]) if doc]
        got = [
            doc for doc in yaml.safe_load_all(render(name, chart, tenant_file)) if doc
        ]
        assert got == want, name


@pytest.mark.skipif(HELM is None, reason="helm is not installed")
def test_real_helm_passes_the_repository(tmp_path: Path) -> None:
    render = tpt.helm_render(str(HELM), subprocess.run, str(tmp_path), KUBE)
    assert tpt.run_check(ROOT, render, [TENANT_FILES]) == []


# ----------------------------------------------------- render fixtures T12-T17


def selected(doc: dict[str, Any], op: dict[str, Any]) -> bool:
    meta = doc.get("metadata") or {}
    return (
        doc.get("kind") == op["kind"]
        and meta.get("namespace", "") == op.get("namespace", "")
        and meta.get("name") == op["name"]
    )


def apply_op(docs: list[dict[str, Any]], op: dict[str, Any]) -> list[dict[str, Any]]:
    """Apply one compact patch operation (add, delete or set) to the render."""
    if op["op"] == "add":
        return [*docs, copy.deepcopy(op["value"])]
    if "path" not in op:
        assert op["op"] == "delete"
        return [doc for doc in docs if not selected(doc, op)]
    target = next(doc for doc in docs if selected(doc, op))
    *parents, last = op["path"]
    node: Any = target
    for key in parents:
        node = node[key]
    if op["op"] == "delete":
        del node[last]
    else:
        node[last] = copy.deepcopy(op["value"])
    return docs


def patched_render(fixture: Path) -> tuple[str, str]:
    """Return ``(tenant, render text)`` of a compact fail fixture."""
    case = yaml.safe_load(fixture.read_text(encoding="utf-8"))
    if "raw" in case:
        return case["base"], case["raw"]
    docs = [doc for doc in yaml.safe_load_all(PASS[case["base"]]) if doc]
    for op in case["patch"]:
        docs = apply_op(docs, op)
    return case["base"], yaml.safe_dump_all(docs)


def test_every_render_rule_has_a_fail_fixture() -> None:
    found = {item.name.split("-")[0] for item in RENDER_FAIL.glob("*.yaml")}
    assert found == {f"TN{n:03d}" for n in (2, 3, 4, 5, 6, 7, 8, 9, 10, 14)}


def test_fail_fixtures_are_compact_patches() -> None:
    for fixture in RENDER_FAIL.glob("*.yaml"):
        case = yaml.safe_load(fixture.read_text(encoding="utf-8"))
        assert set(case) in ({"base", "patch"}, {"base", "raw"}), fixture.name
        assert len(fixture.read_text(encoding="utf-8").splitlines()) < 60, fixture.name


@pytest.mark.parametrize(
    "fixture", sorted(RENDER_FAIL.glob("*.yaml")), ids=lambda path: path.stem
)
def test_render_fail_fixture_yields_exactly_its_rule(
    fixture: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tenant, text = patched_render(fixture)
    extras = []
    if not (ROOT / f"platform/tenancy/tenants/{tenant}.yaml").is_file():
        extras = [tmp_path / "extra"]
        extras[0].mkdir()
        shutil.copy(TENANT_FILES / f"{tenant}.yaml", extras[0])
    runner = runner_for({**PASS, tenant: text})
    code, err = cli(check_args(ROOT, *extras), runner, capsys)
    assert code == 1, err
    assert codes(err) == {fixture.name.split("-")[0]}, err


def test_pass_fixtures_are_valid_for_every_tenant() -> None:
    for name, text in PASS.items():
        tenant = {
            "probe-svc": TENANT_FILES / "probe-svc.yaml",
        }.get(name, ROOT / f"platform/tenancy/tenants/{name}.yaml")
        data = yaml.safe_load(tenant.read_text(encoding="utf-8"))["tenant"]
        ck = tpt.Collector(ROOT)
        objects = [doc for doc in yaml.safe_load_all(text) if doc]
        tpt.check_render(
            ck,
            tpt.Tenant(name, str(tenant), data),
            objects,
            yaml.safe_load((ROOT / tpt.VALUES_FILE).read_text(encoding="utf-8")),
        )
        assert ck.findings == [], name


def test_unknown_network_policy_metadata_egress_yields_tn005_and_tn008() -> None:
    tenant_file = ROOT / "platform/tenancy/tenants/website.yaml"
    data = yaml.safe_load(tenant_file.read_text(encoding="utf-8"))["tenant"]
    objects = [doc for doc in yaml.safe_load_all(PASS["website"]) if doc]
    namespace = next(d for d in objects if d["kind"] == "NetworkPolicy")["metadata"][
        "namespace"
    ]
    objects.append(
        {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "NetworkPolicy",
            "metadata": {"name": "egress-metadata", "namespace": namespace},
            "spec": {
                "podSelector": {},
                "policyTypes": ["Egress"],
                "egress": [
                    {
                        "to": [{"ipBlock": {"cidr": "169.254.169.254/32"}}],
                        "ports": [{"protocol": "TCP", "port": 80}],
                    }
                ],
            },
        }
    )
    ck = tpt.Collector(ROOT)
    tpt.check_render(
        ck,
        tpt.Tenant("website", str(tenant_file), data),
        objects,
        yaml.safe_load((ROOT / tpt.VALUES_FILE).read_text(encoding="utf-8")),
    )
    assert {f.rule for f in ck.findings} == {"TN005", "TN008"}


def test_t12_gateway_render_has_only_the_expected_rules() -> None:
    objects = [doc for doc in yaml.safe_load_all(PASS["api-gateway"]) if doc]
    policies = {
        doc["metadata"]["name"]: doc["spec"]["ingress"]
        for doc in objects
        if doc["kind"] == "NetworkPolicy"
        and doc["metadata"]["namespace"] == "api-gateway"
        and "ingress" in doc["spec"]
        and doc["metadata"]["name"].startswith("ingress-")
    }
    assert policies["ingress-edge"] == [
        {
            "from": [
                {
                    "namespaceSelector": {
                        "matchLabels": {"kubernetes.io/metadata.name": "edge"}
                    }
                }
            ],
            "ports": [{"protocol": "TCP", "port": 8080}],
        }
    ]
    assert "ipBlock" not in yaml.safe_dump(policies["ingress-edge"])
    with_8081 = [name for name, rules in policies.items() if "8081" in str(rules)]
    assert with_8081 == ["ingress-observability", "ingress-gateway-control"]
    # Besides the services only the namespace of the metrics store gets there.
    (scrape,) = policies["ingress-observability"]
    assert [item["port"] for item in scrape["ports"]] == [9092, 8081]
    space = {"kubernetes.io/metadata.name": "observability"}
    assert scrape["from"] == [{"namespaceSelector": {"matchLabels": space}}]
    services = {
        doc["metadata"]["namespace"]: doc["spec"]["egress"]
        for doc in objects
        if doc["metadata"]["name"] == "egress-services"
    }
    assert services == {
        f"api-gateway{end}": [
            {
                "to": [
                    {
                        "namespaceSelector": {
                            "matchLabels": {
                                "vilna.io/tier": "service",
                                "vilna.io/env": env,
                            }
                        }
                    }
                ],
                "ports": [{"protocol": "TCP", "port": 8080}],
            }
        ]
        for end, env in (("", "prod"), ("-test", "test"))
    }


def test_only_the_gateway_of_test_admits_the_check() -> None:
    found = [
        doc
        for name in PASS
        for doc in yaml.safe_load_all(PASS[name])
        if doc["metadata"]["name"] == tpt.GATEWAY_CHECK
    ]
    (policy,) = found
    assert policy["metadata"]["namespace"] == "api-gateway-test"
    (rule,) = policy["spec"]["ingress"]
    assert [item["port"] for item in rule["ports"]] == [8080]
    (peer,) = rule["from"]
    assert peer["podSelector"]["matchLabels"] == {
        "vilna.io/egress-gateway-check": "true"
    }
    assert peer["namespaceSelector"]["matchLabels"]["vilna.io/env"] == "test"


def admits(rule: dict[str, Any], port: int) -> bool:
    """Whether an ingress rule can open the TCP port; a named port counts as open."""
    ports = [
        item
        for item in rule.get("ports") or [{}]
        if item.get("protocol", "TCP") == "TCP"
    ]
    return any(
        not isinstance(first := item.get("port", port), int)
        or first <= port <= item.get("endPort", first)
        for item in ports
    )


def test_admits_sees_every_rule_that_opens_the_port() -> None:
    opens = [
        {},
        {"ports": []},
        {"ports": [{"protocol": "TCP"}]},
        {"ports": [{"port": 8080}]},
        {"ports": [{"port": "http"}]},
        {"ports": [{"port": 8000, "endPort": 9000}]},
    ]
    closed = [
        {"ports": [{"port": 8081}]},
        {"ports": [{"port": 8000, "endPort": 8079}]},
        {"ports": [{"port": 8080, "protocol": "UDP"}]},
    ]
    assert all(admits(rule, 8080) for rule in opens)
    assert not any(admits(rule, 8080) for rule in closed)


def test_the_classes_of_the_check_open_nothing_in_prod() -> None:
    folder = ROOT / "platform/tenancy/tenants"
    tenants = [yaml.safe_load(path.read_text())["tenant"] for path in folder.iterdir()]
    names = {item["name"] for item in tenants if "gateway-check" in item["egress"]}
    assert names == {"api-gateway", "user-service"}
    prod = [
        doc
        for name in names
        for doc in yaml.safe_load_all(PASS[name])
        if doc["kind"] == "NetworkPolicy"
        and doc["metadata"]["namespace"] in names  # In test they end in -test.
    ]
    targets = {}
    for doc in prod:
        kind = doc["metadata"]["name"]
        if kind in ("egress-gateway-check", "egress-mail"):
            # Only pods with the label; the check renders none in prod (VS65).
            assert doc["spec"]["podSelector"] == {
                "matchLabels": {f"vilna.io/{kind}": "true"}
            }
            ((peer,),) = [rule["to"] for rule in doc["spec"]["egress"]]
            space = peer["namespaceSelector"]["matchLabels"]
            targets[doc["metadata"]["namespace"], kind] = space
    gateway = {"kubernetes.io/metadata.name": "api-gateway"}
    # This namespace does not exist: PT017 refuses the mail catcher in prod.
    mail = {"kubernetes.io/metadata.name": "mail"}
    assert targets == {
        ("api-gateway", "egress-gateway-check"): gateway,
        ("api-gateway", "egress-mail"): mail,
        ("user-service", "egress-gateway-check"): gateway,
        ("user-service", "egress-mail"): mail,
    }
    # The other end: 8080 of the gateway of prod is open to its own namespace, as in
    # every namespace of a tenant, and from outside to the edge alone.
    sources = [
        peer
        for doc in prod
        if doc["metadata"]["namespace"] == "api-gateway"
        for rule in doc["spec"].get("ingress", [])
        if admits(rule, 8080)
        for peer in rule.get("from") or ["every source"]
    ]
    edge = {"kubernetes.io/metadata.name": "edge"}
    assert sources == [
        {"podSelector": {}},
        {"namespaceSelector": {"matchLabels": edge}},
    ]


def test_tn002_duplicate_object_and_quota_kinds(site: Path) -> None:
    objects = [doc for doc in yaml.safe_load_all(PASS["website"]) if doc]
    duplicate = copy.deepcopy(objects[2])
    ck = tpt.Collector(site)
    tenant = tpt.Tenant("website", "w.yaml", {})
    index = tpt._index_render(ck, tenant, [*objects, duplicate])
    assert [item.message for item in ck.findings] == ["duplicate object"]
    assert len(index) == len(objects)


def test_tn003_identity_pair_shared_by_two_tenants() -> None:
    first = {
        "kind": "Namespace",
        "metadata": {
            "name": "a",
            "labels": {"vilna.io/service": "svc", "vilna.io/env": "prod"},
        },
    }
    second = copy.deepcopy(first)
    second["metadata"]["name"] = "b"
    other = {"kind": "ConfigMap", "metadata": {"name": "ignored"}}
    ck = tpt.Collector(ROOT)
    one, two = tpt.Tenant("a", "a.yaml", {}), tpt.Tenant("b", "b.yaml", {})
    tpt._namespace_pairs(ck, [(one, [first, other]), (two, [second])])
    assert [item.render() for item in ck.findings] == [
        "TN003 b.yaml Namespace/b: labels ('svc', 'prod') also select namespace a"
    ]


def gateway(**changed: Any) -> dict[str, Any]:
    tenant = load(ROOT, "platform/tenancy/tenants/api-gateway.yaml")["tenant"]
    return {**tenant, **changed}


def test_only_the_gateway_may_open_8081_and_only_to_its_metrics() -> None:
    reserved = "port 8081 is reserved for the control rule"
    assert tpt._control_port_problems(gateway(scrapePorts=[9092, 8081])) == []
    opened = {"from": "edge", "ports": [8080, 8081]}
    assert tpt._control_port_problems(gateway(ingress=opened)) == [
        ("tenant.ingress.ports", reserved)
    ]
    other = gateway(scrapePorts=[8081], gateway=False)
    assert tpt._control_port_problems(other) == [("tenant.scrapePorts", reserved)]
    policies = tpt._ingress_policies(gateway(scrapePorts=[9092, 8081]), "test")
    for item in policies:
        assert tpt._ingress_rule_problems(item["metadata"]["name"], item) == []
        problems = tpt._ingress_rule_problems("ingress-edge", item)
        assert bool(problems) is ("8081" in str(item))


def test_the_load_pods_of_the_gateway_do_not_reach_the_services() -> None:
    tenant = gateway(syntheticLoad={"test": True, "prod": False})
    selected = {
        env: next(
            item["spec"]["podSelector"]
            for item in tpt._ingress_policies(tenant, env)
            if item["metadata"]["name"] == tpt.GATEWAY_SERVICES
        )
        for env in tpt.ENVS
    }
    assert selected == {"prod": {}, "test": tpt.NOT_LOAD}


def test_only_the_gateway_may_also_write_jobs_and_its_metrics() -> None:
    for name in ("api-gateway", "api-gateway-test"):
        project = load(ROOT, f"platform/projects/{name}.yaml")
        kinds = project["spec"]["namespaceResourceWhitelist"]
        assert kinds == [*tpt.EDGE_WHITELIST, *tpt.GATEWAY_KINDS]
        names = {item["kind"] for item in kinds}
        assert not names & {"Secret", "SealedSecret", "Role", "RoleBinding"}


# --------------------------------------------------------------- TN001, T14

CATALOG_MESSAGES = {
    "stem-mismatch": "must equal the file stem",
    "foo-test": "may not end in -test or -kafka",
    "foo-kafka": "may not end in -test or -kafka",
    "kafka": "is a reserved name",
    "a" * 46: "at most 45 characters",
    "gateway-on-other-name": "is true only for api-gateway",
    "api-gateway": "must use ingress.from edge",
    "port-8081": "port 8081 is reserved",
    "scrape-8081": "port 8081 is reserved",
    "unknown-class": "unknown classes ['bogus']",
    "unknown-key": "keys must be exactly",
    "load-one-env": "must have prod and test, and optionally continuousTest",
    "load-continuous-prod": "must have prod and test, and optionally continuousTest",
    "load-continuous-without-test": "syntheticLoad.continuousTest: needs test: true",
    "load-continuous-not-boolean": "every value must be a boolean",
    "load-not-boolean": "every value must be a boolean",
    "load-without-edge": "needs ingress.from edge",
    "shadow-one-env": "tenant.shadow: must have prod and test",
    "shadow-not-boolean": "tenant.shadow: every value must be a boolean",
    "shadow-without-edge": "tenant.shadow: needs ingress.from edge",
    "unknown-size": "must be one of ['small']",
    "top-level-classes": "exactly one top-level key tenant",
    "platform-root": "may not start with addon- or platform-",
    "platform-tenancy": "may not start with addon- or platform-",
    "addon-x": "may not start with addon- or platform-",
    "argocd": "is a reserved name",
    "cloudflared": "is a reserved name",
    "databases-test": "is a reserved name",
    "tenancy-open": "is a reserved name",
    "local-path-storage": "is a reserved name",
    "kube-public": "is a reserved name",
    "kube-node-lease": "is a reserved name",
    "default": "is a reserved name",
}


def test_every_catalog_fail_fixture_has_an_expectation() -> None:
    assert {item.stem for item in CATALOG_FAIL.glob("*.yaml")} == set(CATALOG_MESSAGES)


@pytest.mark.parametrize("stem", sorted(CATALOG_MESSAGES))
def test_t14_catalog_fail_fixture_yields_tn001(
    stem: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    extra = tmp_path / "extra"
    extra.mkdir()
    shutil.copy(CATALOG_FAIL / f"{stem}.yaml", extra)
    code, err = cli(check_args(ROOT, extra), runner_for(PASS), capsys)
    assert code == 1
    assert codes(err) == {"TN001"}, err
    assert CATALOG_MESSAGES[stem] in err


def test_tn001_duplicate_name_across_catalogs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    extra = tmp_path / "extra"
    extra.mkdir()
    shutil.copy(ROOT / "platform/tenancy/tenants/website.yaml", extra)
    code, err = cli(check_args(ROOT, extra), runner_for(PASS), capsys)
    assert code == 1
    assert "duplicate tenant name, also in platform/tenancy/tenants/website.yaml" in err


def test_tn001_add_on_directory_names_are_reserved(site: Path) -> None:
    tenant = load(site, "platform/tenancy/tenants/website.yaml")
    tenant["tenant"]["name"] = "somechart"
    write(site, "platform/tenancy/tenants/somechart.yaml", tenant)
    ck = tpt.Collector(site)
    assert [item.name for item in tpt._load_catalog(ck, None, [])] == [
        "somechart",
        "website",
    ]
    (site / "platform/addons/somechart").mkdir()
    ck = tpt.Collector(site)
    assert [item.name for item in tpt._load_catalog(ck, None, [])] == ["website"]
    assert [(f.rule, f.message) for f in ck.findings] == [
        ("TN001", "is a reserved name")
    ]


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda t: t.update(team="Bad_Team"), "tenant.team"),
        (lambda t: t.update(team=5), "tenant.team"),
        (lambda t: t.update(name=5), "tenant.name: must be a string"),
        (lambda t: t.update(ingress="edge"), "tenant.ingress: must have exactly"),
        (lambda t: t["ingress"].update(**{"from": "ghost"}), "tenant.ingress.from"),
        (lambda t: t["ingress"].update(ports="8080"), "must be a list of ports"),
        (lambda t: t["ingress"].update(ports=[]), "needs 1-4 ports"),
        (lambda t: t["ingress"].update(ports=[1, 2, 3, 4, 5]), "needs 1-4 ports"),
        (lambda t: t["ingress"].update(ports=[True]), "every port must be 1-65535"),
        (lambda t: t["ingress"].update(ports=[0]), "every port must be 1-65535"),
        (lambda t: t["ingress"].update(ports=[80, 80]), "ports must be unique"),
        (lambda t: t.update(egress="none"), "tenant.egress: must be a list"),
        (lambda t: t.update(egress=["kafka", "kafka"]), "classes must be unique"),
        (lambda t: t.update(kafka="yes"), "tenant.kafka: must be a boolean"),
        (lambda t: t.update(gateway=1), "tenant.gateway: must be a boolean"),
        (lambda t: t.update(size=None), "tenant.size"),
    ],
)
def test_tn001_field_rules(change: Any, message: str) -> None:
    tenant = yaml.safe_load(
        (ROOT / "platform/tenancy/tenants/website.yaml").read_text(encoding="utf-8")
    )["tenant"]
    change(tenant)
    problems = tpt.tenant_problems(
        "website", tenant, tpt.RESERVED_NAMES, frozenset({"small"})
    )
    assert any(message in f"{path}: {text}" for path, text in problems), problems


def test_tn001_tenant_must_be_a_mapping_and_sizes_may_be_unknown() -> None:
    assert tpt.tenant_problems("x", "text", frozenset(), None) == [
        ("tenant", "must be a mapping")
    ]
    tenant = yaml.safe_load(
        (ROOT / "platform/tenancy/tenants/website.yaml").read_text(encoding="utf-8")
    )["tenant"]
    tenant["size"] = "anything"
    assert tpt.tenant_problems("website", tenant, frozenset(), None) == []


def test_catalog_reports_unreadable_files_and_skips_missing_dirs(
    tmp_path: Path,
) -> None:
    root = make_tree(tmp_path / "repo")
    write(root, "platform/tenancy/tenants/broken.yaml", "tenant: [unclosed\n")
    write(root, "platform/tenancy/tenants/binary.yaml", b"\xff\xfe\x00")
    ck = tpt.Collector(root)
    assert tpt._load_catalog(ck, None, [tmp_path / "absent"]) == []
    assert sorted((f.rule, f.file) for f in ck.findings) == [
        ("TN014", "platform/tenancy/tenants/binary.yaml"),
        ("TN014", "platform/tenancy/tenants/broken.yaml"),
    ]
    assert tpt._reserved(tmp_path / "nowhere") == tpt.RESERVED_NAMES


# --------------------------------------------------- chart and values, TN002/7/8/10


def test_chart_and_values_problems(site: Path) -> None:
    assert run_rules(site) == []
    edit(site, "platform/tenancy/Chart.yaml", lambda d: d.update(name="other"))
    edit(
        site,
        "platform/tenancy/Chart.yaml",
        lambda d: d.update(dependencies=[{"name": "x"}], type="library"),
    )
    found = run_rules(site)
    assert [f for f in found if "must be" in f or "dependencies" in f] == [
        "TN002 platform/tenancy/Chart.yaml : name must be vilna-tenancy",
        "TN002 platform/tenancy/Chart.yaml : type must be application",
        "TN002 platform/tenancy/Chart.yaml : dependencies must be empty",
    ]


def test_missing_chart_and_values_files(site: Path) -> None:
    (site / "platform/tenancy/Chart.yaml").unlink()
    (site / "platform/tenancy/values.yaml").unlink()
    found = run_rules(site)
    assert "TN002 platform/tenancy/Chart.yaml : file is missing" in found
    assert "TN002 platform/tenancy/values.yaml : file is missing" in found
    assert not any(item.startswith(("TN007", "TN010")) for item in found)


def test_values_must_be_a_mapping(site: Path) -> None:
    write(site, "platform/tenancy/values.yaml", "- a\n")
    assert "TN002 platform/tenancy/values.yaml : values.yaml must be a mapping" in (
        run_rules(site)
    )


def test_unreadable_chart_is_tn014(site: Path) -> None:
    write(site, "platform/tenancy/Chart.yaml", "a: [unclosed\n")
    found = run_rules(site)
    assert any(item.startswith("TN014 platform/tenancy/Chart.yaml") for item in found)


def test_tn007_classes_must_equal_the_reviewed_table(site: Path) -> None:
    edit(
        site,
        "platform/tenancy/values.yaml",
        lambda d: d["classes"]["kafka"].update(ports=[9094]),
    )
    found = run_rules(site)
    assert len([f for f in found if f.startswith("TN007")]) == 1
    assert "kafka.ports[0]: expected 9093, got 9094" in found[0]


@pytest.mark.parametrize(
    "value, message",
    [
        ("10.0.0.0/8", "is not an IPv4 /32"),
        ("not-an-ip", "is not an IPv4 /32"),
        ("2001:db8::1/128", "is not an IPv4 /32"),
        ("203.0.113.7", "valid"),
        ("203.0.113.7/32", "valid"),
    ],
)
def test_tn008_node_cidrs_are_ipv4_hosts(site: Path, value: str, message: str) -> None:
    edit(
        site,
        "platform/tenancy/values.yaml",
        lambda d: d["cluster"].update(nodeCidrs=[value]),
    )
    found = [f for f in run_rules(site) if f.startswith("TN008")]
    if message == "valid":
        assert found == []
    else:
        assert len(found) == 1 and message in found[0]


def test_tn008_node_cidrs_must_be_a_list(site: Path) -> None:
    edit(
        site,
        "platform/tenancy/values.yaml",
        lambda d: d["cluster"].update(nodeCidrs="x"),
    )
    found = [f for f in run_rules(site) if f.startswith("TN008")]
    assert found == [
        "TN008 platform/tenancy/values.yaml cluster.nodeCidrs: "
        "cluster.nodeCidrs must be a list of IPv4 /32 addresses"
    ]


def test_node_cidrs_are_excluded_from_the_external_class(tenancy: Path) -> None:
    node = "203.0.113.7/32"
    edit(
        tenancy,
        "platform/tenancy/values.yaml",
        lambda d: d["cluster"].update(nodeCidrs=[node]),
    )
    probe = PASS["probe-svc"]
    stale = [f for f in run_rules(tenancy, {**PASS}) if "egress-external" in f]
    assert stale and all(f.startswith("TN008") for f in stale)
    text = re.sub(
        r"^( +)- 100\.64\.0\.0/10\n(?: +- \d+\.\d+\.\d+\.\d+/32\n)*",
        rf"\1- 100.64.0.0/10\n\1- {node}\n",
        probe,
        flags=re.MULTILINE,
    )
    assert text != probe and node in text
    assert [
        f for f in run_rules(tenancy, {**PASS, "probe-svc": text}) if "TN" in f
    ] == []


@pytest.mark.parametrize(
    "sizes",
    [None, {}, {"small": {"test": {}, "prod": {}}}, {"small": {"prod": "x"}}],
)
def test_tn010_sizes_must_be_complete(site: Path, sizes: Any) -> None:
    edit(site, "platform/tenancy/values.yaml", lambda d: d.update(sizes=sizes))
    found = [f for f in run_rules(site) if f.startswith("TN010")]
    assert found
    assert not any(f.startswith("TN014") for f in run_rules(site))


CLASSES_REL = "platform/addons/argocd/templates/priorityclasses.yaml"


def put_class_docs(root: Path, change: Any) -> None:
    path = root / CLASSES_REL
    docs = list(yaml.safe_load_all(path.read_text(encoding="utf-8")))
    change(docs)
    path.write_text(yaml.safe_dump_all(docs, sort_keys=False), encoding="utf-8")


def test_tn010_a_class_above_prod_must_be_in_the_prod_deny_list(site: Path) -> None:
    assert [f for f in run_rules(site) if "priorityclasses" in f] == []
    extra = {
        "kind": "PriorityClass",
        "metadata": {"name": "vilna-ops"},
        "value": 500,
    }
    put_class_docs(site, lambda docs: docs.append(extra))
    found = [f for f in run_rules(site) if "priorityclasses" in f]
    assert len(found) == 1 and found[0].startswith(f"TN010 {CLASSES_REL} vilna-ops")
    assert "deny-platform-priority" in found[0]


def test_tn010_a_denied_or_lower_class_is_accepted(site: Path) -> None:
    def change(docs: list[Any]) -> None:
        docs.append({"metadata": {"name": "system-cluster-critical"}, "value": 5})
        docs.append({"metadata": {"name": "unvalued"}, "value": None})
        docs.append("not a mapping")

    put_class_docs(site, change)
    assert [f for f in run_rules(site) if "priorityclasses" in f] == []


def test_tn010_the_class_file_must_exist(site: Path) -> None:
    (site / CLASSES_REL).unlink()
    found = [f for f in run_rules(site) if "priorityclasses" in f]
    assert found == [f"TN010 {CLASSES_REL} : file is missing"]


def test_tn010_a_class_file_without_prod_class_is_left_to_pt013(site: Path) -> None:
    put_class_docs(site, lambda docs: docs.__setitem__(1, {"metadata": {"name": "x"}}))
    assert [f for f in run_rules(site) if "priorityclasses" in f] == []


def test_tn014_an_unreadable_class_file_is_reported(site: Path) -> None:
    (site / CLASSES_REL).write_text("a: [unclosed\n", encoding="utf-8")
    found = [f for f in run_rules(site) if "priorityclasses" in f]
    assert len(found) == 1 and found[0].startswith(f"TN014 {CLASSES_REL} : ")


# -------------------------------------------------------- helm runner, TN014


def test_helm_render_runs_the_runner_and_reports_failures(tmp_path: Path) -> None:
    ok = tpt.helm_render(
        "helm",
        lambda argv, **kw: subprocess.CompletedProcess(argv, 0, "out", ""),
        "h",
        KUBE,
    )
    assert ok("web", tmp_path, tmp_path / "t.yaml") == "out"
    failing = tpt.helm_render(
        "helm",
        lambda argv, **kw: subprocess.CompletedProcess(
            argv, 1, "", "\n".join(f"line {n}" for n in range(9))
        ),
        "h",
        KUBE,
    )
    with pytest.raises(tpt.RenderError) as raised:
        failing("web", tmp_path, tmp_path / "t.yaml")
    assert str(raised.value) == "line 4\nline 5\nline 6\nline 7\nline 8"


@pytest.mark.parametrize(
    "error", [FileNotFoundError("no helm"), subprocess.TimeoutExpired("helm", 1)]
)
def test_helm_render_tool_errors(tmp_path: Path, error: Exception) -> None:
    def broken(argv: list[str], **kwargs: Any) -> Any:
        raise error

    render = tpt.helm_render("helm", broken, "h", KUBE)
    with pytest.raises(tpt.ToolError, match="cannot run helm"):
        render("web", tmp_path, tmp_path / "t.yaml")


def test_helm_failure_is_tn014_and_tool_error_is_exit_3(
    capsys: pytest.CaptureFixture[str],
) -> None:
    def failing(argv: list[str], **kwargs: Any) -> Any:
        return subprocess.CompletedProcess(argv, 1, "", "template: boom\n")

    code, err = cli(check_args(), failing, capsys)
    assert code == 1
    tenants = sorted((ROOT / "platform/tenancy/tenants").glob("*.yaml"))
    assert err.strip() == (
        "".join(
            f"TN014 platform/tenancy/tenants/{item.name} : helm template failed: "
            "template: boom\n"
            for item in tenants
        )
        + "TN016 platform/addons : cannot render an admission policy add-on: "
        "template: boom"
    )

    def missing(argv: list[str], **kwargs: Any) -> Any:
        raise FileNotFoundError("nope")

    code, err = cli(check_args(), missing, capsys)
    assert code == 3 and "cannot run" in err


def test_cli_check_usage_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, err = cli(
        ["check", "--helm", str(tmp_path / "nope")], runner_for(PASS), capsys
    )
    assert code == 2 and "is not a file" in err
    args = check_args(ROOT, tmp_path / "absent")
    code, err = cli(args, runner_for(PASS), capsys)
    assert code == 2 and "is not a directory" in err


def test_cli_requires_a_command() -> None:
    with pytest.raises(SystemExit):
        tpt.main([])


def test_finding_render() -> None:
    assert tpt.Finding("TN001", "a", "b", "c").render() == "TN001 a b: c"


def test_diff_covers_every_shape() -> None:
    assert tpt._diff({"a": [1, 2]}, {"a": [1, 3], "b": 1}) == [
        "a[1]: expected 2, got 3",
        "b: expected None, got 1",
    ]
    assert tpt._diff([1], [1, 2]) == [
        ". : expected [1], got [1, 2]".replace(". :", ".:")
    ]
    assert tpt._diff("a", "a") == []
    assert tpt._differs({"a": 1}, {"a": 1}) == ""


# ------------------------------------------------- detectors on odd render shapes


def odd(name: str, spec: Any) -> dict[str, Any]:
    return {"kind": "NetworkPolicy", "metadata": {"name": name}, "spec": spec}


def test_detectors_ignore_malformed_shapes_and_leave_them_to_the_family_rule() -> None:
    weird = [
        odd("p", None),
        odd("p", {"egress": "x", "ingress": [None, {"from": [1]}]}),
        odd("p", {"egress": [{"to": [{"ipBlock": "x", "podSelector": {}}]}]}),
        odd(
            "p",
            {"egress": [{"to": [{"ipBlock": {"cidr": "10.0.0.0/8", "except": 5}}]}]},
        ),
        odd("p", {"ingress": [{"from": [{"namespaceSelector": "x"}], "ports": "x"}]}),
        odd("p", {"egress": [{"to": [{"namespaceSelector": {"matchLabels": "x"}}]}]}),
    ]
    for item in weird:
        found = tpt._policy_findings("allow-x", item, {}, "prod", [])
        assert [rule for rule, _message in found] == ["TN004"]


def test_family_rules_and_missing_rules() -> None:
    assert tpt._family_rule("default-deny") == "TN004"
    assert tpt._family_rule("allow-dns") == "TN004"
    assert tpt._family_rule("ingress-edge") == "TN006"
    assert tpt._family_rule("egress-kafka") == "TN007"
    assert tpt._family_rule("surprise") == "TN005"
    assert tpt._missing_rule(("Namespace", "", "x")) == "TN003"
    assert tpt._missing_rule(("NetworkPolicy", "x", "ingress-edge")) == "TN006"
    assert tpt._missing_rule(("LimitRange", "x", "tenancy")) == "TN010"


def test_external_class_rules_on_an_unusual_rule() -> None:
    policy = odd(
        "egress-external",
        {"egress": [{"to": [{"ipBlock": {"cidr": "0.0.0.0/0", "except": ["x"]}}]}]},
    )
    found = tpt._external_problems(policy, [])
    assert len(found) == 2 and "only TCP 443 and 587" in found[0]
    peerless = odd("egress-external", {"egress": [{"to": "x", "ports": []}]})
    assert tpt._external_problems(peerless, []) == [
        "external egress must allow only TCP 443 and 587"
    ]
    mixed = odd("egress-external", {"egress": [{"to": [1, {"podSelector": {}}]}]})
    assert list(tpt._blocks(mixed["spec"]["egress"][0])) == []


def test_ipblock_rules() -> None:
    assert tpt._ipblock_problems({"cidr": "nonsense"}) == [
        "ipBlock cidr is not a network"
    ]
    assert tpt._ipblock_problems({"cidr": "::/0"}) == ["an IPv6 ipBlock is not allowed"]
    assert tpt._ipblock_problems({"cidr": "169.254.169.254/32"}) == [
        "ipBlock 169.254.169.254/32 allows 169.254.0.0/16 without excepting it"
    ]
    broad = {"cidr": "0.0.0.0/0", "except": ["::/0", "bogus", "169.254.0.0/16"]}
    assert tpt._ipblock_problems(broad) == []
    assert tpt._ipblock_problems({"cidr": "10.0.0.0/8"}) == []


def test_selectors_are_found_anywhere() -> None:
    doc = {
        "a": [{"namespaceSelector": {"matchLabels": {}}}, {"namespaceSelector": 3}],
        "b": {"c": {"namespaceSelector": {"x": 1}}},
    }
    assert list(tpt._selectors(doc)) == [{"matchLabels": {}}, {"x": 1}]


# ------------------------------------------- projects, ApplicationSet, T25, T26, T30


def test_synthetic_tenancy_tree_passes_both_validators(tenancy: Path) -> None:
    texts = {**PASS}
    assert run_rules(tenancy, texts) == []
    assert pt.run_check(tenancy) == []


def test_t30_projects_write_is_idempotent_and_passes_the_rules(
    site: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    shutil.copy(TENANT_FILES / "probe-svc.yaml", site / "platform/tenancy/tenants")
    capsys.readouterr()
    write = ["projects", "--write", "--root", str(site)]
    assert tpt.main(write) == 0
    first = capsys.readouterr().out
    assert "wrote platform/projects/probe-svc-test-kafka.yaml" in first
    snapshot = {
        path.name: path.read_bytes() for path in (site / "platform/projects").iterdir()
    }
    assert tpt.main(write) == 0
    assert capsys.readouterr().out == ""
    assert snapshot == {
        path.name: path.read_bytes() for path in (site / "platform/projects").iterdir()
    }
    assert run_rules(site) == []
    assert pt.run_check(site) == []
    resources = load(site, "platform/projects/kustomization.yaml")["resources"]
    assert resources[:3] == [
        "platform-root.yaml",
        "addon-argocd.yaml",
        "platform-tenancy.yaml",
    ]
    assert resources[3:] == [
        "probe-svc.yaml",
        "probe-svc-test.yaml",
        "probe-svc-kafka.yaml",
        "probe-svc-test-kafka.yaml",
        "website.yaml",
        "website-test.yaml",
    ]


def test_repository_projects_are_what_the_generator_writes(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert tpt.main(["projects", "--root", str(ROOT)]) == 0
    out = capsys.readouterr().out
    assert out.count("# --- platform/projects/") == 18
    assert (ROOT / "platform/projects/website.yaml").read_text(encoding="utf-8") in out
    kustomization = load(ROOT, "platform/projects/kustomization.yaml")
    assert kustomization["resources"][:2] == ["platform-root.yaml", "addon-argocd.yaml"]
    catalog = sorted((ROOT / "platform/tenancy/tenants").glob("*.yaml"))
    names = [item.stem for item in catalog]
    assert tpt.generated_files(
        ROOT,
        [
            tpt.Tenant(
                name,
                "x",
                load(ROOT, f"platform/tenancy/tenants/{name}.yaml")["tenant"],
            )
            for name in names
        ],
    ) == {
        rel: (ROOT / rel).read_text(encoding="utf-8")
        for rel in (
            *(
                f"platform/projects/{name}{end}.yaml"
                for name in names
                for end in ("", "-test")
            ),
            "platform/projects/api-gateway-kafka.yaml",
            "platform/projects/api-gateway-test-kafka.yaml",
            "platform/projects/user-service-kafka.yaml",
            "platform/projects/user-service-test-kafka.yaml",
            "platform/projects/platform-tenancy.yaml",
            "platform/projects/kustomization.yaml",
        )
    }


def test_projects_refuses_an_invalid_catalog_and_missing_values(
    site: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    shutil.copy(CATALOG_FAIL / "kafka.yaml", site / "platform/tenancy/tenants")
    before = (site / "platform/projects/website.yaml").read_bytes()
    assert tpt.main(["projects", "--write", "--root", str(site)]) == 1
    assert "TN001 platform/tenancy/tenants/kafka.yaml" in capsys.readouterr().err
    assert (site / "platform/projects/website.yaml").read_bytes() == before
    (site / "platform/tenancy/values.yaml").unlink()
    assert tpt.main(["projects", "--root", str(site)]) == 1
    assert "values.yaml : file is missing" in capsys.readouterr().err


def test_projects_handles_a_kustomization_without_resources(
    site: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(site, "platform/projects/kustomization.yaml", {"resources": "x"})
    assert tpt.main(["projects", "--write", "--root", str(site)]) == 0
    resources = load(site, "platform/projects/kustomization.yaml")["resources"]
    assert resources[0] == "platform-tenancy.yaml"


def cronjob_cases() -> list[tuple[str, Any, str, str]]:
    """The CronJob belongs in the test project of the website and nowhere else."""

    def added(doc: Any) -> None:
        doc["spec"]["namespaceResourceWhitelist"].append(tpt.CRONJOB)

    def removed(doc: Any) -> None:
        doc["spec"]["namespaceResourceWhitelist"].remove(tpt.CRONJOB)

    return [
        ("cronjob-in-prod", added, "website", "TN011"),
        ("no-cronjob-in-test", removed, "website-test", "TN011"),
    ]


def project_cases() -> list[tuple[str, Any, str, str]]:
    """Mutations of tenant projects: (id, change, project file, expected rule)."""

    def extra_destination(doc: Any) -> None:
        doc["spec"]["destinations"].append(
            {"server": "https://kubernetes.default.svc", "namespace": "kube-system"}
        )

    def cluster_kind(doc: Any) -> None:
        doc["spec"]["clusterResourceWhitelist"] = [
            {"group": "rbac.authorization.k8s.io", "kind": "ClusterRole"}
        ]

    def namespace_kind(doc: Any) -> None:
        doc["spec"]["clusterResourceWhitelist"] = [{"group": "", "kind": "Namespace"}]

    def drop_blacklist(doc: Any) -> None:
        doc["spec"]["namespaceResourceBlacklist"].pop()

    def wildcard(doc: Any) -> None:
        doc["spec"]["destinations"][0]["namespace"] = "*"

    def fourth_kind(doc: Any) -> None:
        doc["spec"]["namespaceResourceWhitelist"].append(
            {"group": "apps", "kind": "Deployment"}
        )

    def other_source(doc: Any) -> None:
        doc["spec"]["sourceRepos"] = ["oci://ghcr.io/other/charts/website"]

    def description(doc: Any) -> None:
        doc["spec"]["description"] = "changed"

    return [
        ("extra-destination", extra_destination, "website-test", "TN011"),
        ("cluster-kind", cluster_kind, "website", "TN011"),
        ("namespace-kind", namespace_kind, "website", "TN011"),
        ("blacklist", drop_blacklist, "probe-svc", "TN011"),
        ("edge-other-kind", fourth_kind, "website", "TN011"),
        ("wildcard", wildcard, "website", "TN011"),
        ("kafka-fourth-kind", fourth_kind, "probe-svc-test-kafka", "TN011"),
        ("source", other_source, "probe-svc", "TN011"),
        ("description", description, "probe-svc-kafka", "TN011"),
    ]


@pytest.mark.parametrize(
    "case", [*project_cases(), *cronjob_cases()], ids=lambda case: case[0]
)
def test_t25_tenant_project_mutations(tenancy: Path, case: Any) -> None:
    _name, change, project, rule = case
    edit(tenancy, f"platform/projects/{project}.yaml", change)
    found = run_rules(tenancy)
    assert found and {item.split()[0] for item in found} == {rule}, found
    assert all(f"platform/projects/{project}.yaml" in item for item in found)
    assert {item.rule for item in pt.run_check(tenancy)} == (
        {"PT008"} if _name in {"namespace-kind", "wildcard"} else set()
    )


def test_t25_platform_tenancy_mutations(tenancy: Path) -> None:
    edit(
        tenancy,
        "platform/projects/platform-tenancy.yaml",
        lambda d: d["spec"]["namespaceResourceWhitelist"].append(
            {"group": "apps", "kind": "Deployment"}
        ),
    )
    found = run_rules(tenancy)
    assert [item.split()[0] for item in found] == ["TN012"]
    assert "spec.namespaceResourceWhitelist: expected [" in found[0]
    assert found[0].endswith("...")
    edit(
        tenancy,
        "platform/projects/platform-tenancy.yaml",
        lambda d: d["spec"].update(destinations=d["spec"]["destinations"][:-1]),
    )
    assert [item.split()[0] for item in run_rules(tenancy)] == ["TN012"]


def test_tn012_missing_project_and_tn011_missing_and_extra(tenancy: Path) -> None:
    (tenancy / "platform/projects/platform-tenancy.yaml").unlink()
    (tenancy / "platform/projects/probe-svc.yaml").unlink()
    extra = load(tenancy, "platform/projects/website.yaml")
    extra["metadata"]["name"] = "website-kafka"
    write(tenancy, "platform/projects/website-kafka.yaml", extra)
    write(tenancy, "platform/projects/notes.yaml", "- not a project\n")
    write(tenancy, "platform/projects/broken.yaml", "a: [unclosed\n")
    found = run_rules(tenancy)
    assert TN012_MISSING in found
    assert (
        "TN011 platform/projects probe-svc: tenant project probe-svc is missing"
        in found
    )
    assert (
        "TN011 platform/projects/website-kafka.yaml metadata.name: "
        "website-kafka is not a catalog tenant project"
    ) in found
    assert any(item.startswith("TN014 platform/projects/broken.yaml") for item in found)


def test_tn011_unlisted_file_and_missing_kustomization(tenancy: Path) -> None:
    edit(
        tenancy,
        "platform/projects/kustomization.yaml",
        lambda d: d["resources"].remove("website.yaml"),
    )
    assert run_rules(tenancy) == [
        "TN011 platform/projects/website.yaml : "
        "project file is not listed in the kustomization"
    ]
    (tenancy / "platform/projects/kustomization.yaml").unlink()
    assert sum(item.startswith("TN011") for item in run_rules(tenancy)) == 10
    write(tenancy, "platform/projects/kustomization.yaml", {"resources": "x"})
    assert sum(item.startswith("TN011") for item in run_rules(tenancy)) == 10


def test_tn011_and_tn012_without_any_project_directory(tmp_path: Path) -> None:
    root = tmp_path / "bare"
    root.mkdir()
    found = [item.render() for item in tpt.run_check(root, render_for(PASS))]
    assert TN012_MISSING in found
    assert (
        "TN013 platform/applicationsets tenancy: ApplicationSet tenancy is missing"
        in found
    )
    wanted = {"TN002", "TN012", "TN013", "TN015"}
    assert {item.split()[0] for item in found} == wanted


def appset_cases() -> list[tuple[str, Any]]:
    return [
        (
            "path",
            lambda d: d["spec"]["template"]["spec"]["source"].update(path="platform"),
        ),
        (
            "value-file",
            lambda d: d["spec"]["template"]["spec"]["source"]["helm"][
                "valueFiles"
            ].append("extra.yaml"),
        ),
        ("template-patch", lambda d: d["spec"].update(templatePatch="spec: {}")),
        ("project", lambda d: d["spec"]["template"]["spec"].update(project="default")),
        (
            "generator-revision",
            lambda d: d["spec"]["generators"][0]["git"].update(revision="dev"),
        ),
        (
            "preserve",
            lambda d: d["spec"]["syncPolicy"].update(preserveResourcesOnDeletion=False),
        ),
        (
            "generator-template",
            lambda d: d["spec"]["generators"][0]["git"].update(template={}),
        ),
    ]


@pytest.mark.parametrize("case", appset_cases(), ids=lambda case: case[0])
def test_t26_appset_mutations_are_tn013(tenancy: Path, case: Any) -> None:
    edit(tenancy, "platform/applicationsets/tenancy.yaml", case[1])
    found = run_rules(tenancy)
    assert [item.split()[0] for item in found] == ["TN013"], found
    tree_rules = [item.rule for item in pt.run_check(tenancy)]
    assert tree_rules == (["PT007"] if case[0] == "generator-revision" else [])


def test_tn013_other_applicationset_named_differently_is_missing(tenancy: Path) -> None:
    edit(
        tenancy,
        "platform/applicationsets/tenancy.yaml",
        lambda d: d["metadata"].update(name="renamed"),
    )
    assert run_rules(tenancy) == [
        "TN013 platform/applicationsets tenancy: ApplicationSet tenancy is missing"
    ]


def test_expected_appset_equals_the_repository_file() -> None:
    assert load(ROOT, "platform/applicationsets/tenancy.yaml") == tpt.expected_appset()


def test_tenant_header_variants() -> None:
    assert "Kafka provisioning" in tpt._tenant_header("web", "web-kafka", True)
    assert "Service project" in tpt._tenant_header("web", "web", False)
    assert tpt._header("website") == ""


def test_write_files_only_touches_changed_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "a.txt").write_text("same", encoding="utf-8")
    assert tpt._write_files(tmp_path, {"a.txt": "same", "b.txt": "new"}) == 1
    assert capsys.readouterr().out == "wrote b.txt\n"
    assert (tmp_path / "b.txt").read_text(encoding="utf-8") == "new"


# ------------------------------------------------ review round 1: SEC-1, 2, 4, 5


def test_external_class_excepts_the_cgnat_range() -> None:
    assert tpt.CLASSES["external"]["except"][-1] == "100.64.0.0/10"
    values = load(ROOT, tpt.VALUES_FILE)
    assert values["classes"] == tpt.CLASSES
    assert "100.64.0.0/10" in PASS["probe-svc"]


def test_external_policy_without_the_cgnat_except_is_tn008(
    tenancy: Path,
) -> None:
    text = PASS["probe-svc"]
    stale = re.sub(r"^ +- 100\.64\.0\.0/10\n", "", text, flags=re.MULTILINE)
    assert stale != text
    found = run_rules(tenancy, {**PASS, "probe-svc": stale})
    assert found and {item.split()[0] for item in found} == {"TN008"}


def test_kafka_true_is_allowed_and_two_services_have_it(site: Path) -> None:
    shutil.copy(TENANT_FILES / "probe-svc.yaml", site / "platform/tenancy/tenants")
    ck = tpt.Collector(site)
    assert "probe-svc" in [item.name for item in tpt._load_catalog(ck, None, [])]
    assert ck.findings == []
    assert sorted(
        path.stem
        for path in (ROOT / "platform/tenancy/tenants").glob("*.yaml")
        if load(ROOT, f"platform/tenancy/tenants/{path.name}")["tenant"]["kafka"]
    ) == ["api-gateway", "user-service"]


def test_tn001_rejects_irregular_catalog_entries(site: Path) -> None:
    tenants = site / "platform/tenancy/tenants"
    (tenants / "subdir.yaml").mkdir()
    (tenants / "nested").mkdir()
    (tenants / "other.yml").write_text("tenant: {}\n", encoding="utf-8")
    (tenants / "notes.txt").write_text("x", encoding="utf-8")
    (tenants / "link.yaml").symlink_to(tenants / "website.yaml")
    ck = tpt.Collector(site)
    loaded = tpt._load_catalog(ck, None, [])
    assert [t.name for t in loaded] == ["website"]
    flagged = sorted(f.file.rsplit("/", 1)[1] for f in ck.findings)
    assert flagged == ["link.yaml", "nested", "notes.txt", "other.yml", "subdir.yaml"]
    assert {f.rule for f in ck.findings} == {"TN001"}


def test_tn001_regular_catalog_has_no_irregular_findings(site: Path) -> None:
    ck = tpt.Collector(site)
    tpt._irregular(ck, site / tpt.TENANTS_DIR)
    tpt._irregular(ck, site / "platform/missing")
    assert ck.findings == []


# ------------------------------------------------- TN002 template constructs


def template_tree(site: Path, name: str, text: str) -> list[str]:
    if "define" in text and name == "extra.yaml":
        name = "_extra.tpl"
    write(site, f"platform/tenancy/templates/{name}", text)
    return [
        f
        for f in run_rules(site)
        if f.startswith("TN") and "not a reviewed template file" not in f
    ]


@pytest.mark.parametrize(
    ("action", "construct"),
    [
        ('{{- if ne .Release.Namespace "default" }}x{{- end }}', ".Release.Namespace"),
        ("{{ .Release.IsInstall }}", ".Release.IsInstall"),
        ("{{ .Release.IsUpgrade }}", ".Release.IsUpgrade"),
        ("{{ .Release.Revision }}", ".Release.Revision"),
        ("{{ .Capabilities.KubeVersion }}", ".Capabilities.KubeVersion"),
        ('{{ .Files.Get "x" }}', ".Files.Get"),
        ("{{ .Template.Name }}", ".Template.Name"),
        ("{{ .Chart.Name }}", ".Chart.Name"),
        ("{{ .Release }}", ".Release"),
        ('{{ lookup "v1" "Namespace" "" "x" }}', "lookup"),
        ("{{ now | date }}", "now"),
        ("{{ randAlphaNum 8 }}", "randAlphaNum"),
        ("{{ uuidv4 }}", "uuidv4"),
        ('{{ getHostByName "x" }}', "getHostByName"),
        ("{{ genCA }}", "genCA"),
        ('{{ index $ "Capabilities" }}', "$"),
        (
            '{{- if (index $ "Capabilities").APIVersions.Has "argoproj.io/v1alpha1" '
            "}}x{{- end }}",
            "$",
        ),
        ('{{ index . "Capabilities" }}', "."),
        ("{{ $r := . }}", "."),
        ('{{ include "x" . }}', "."),
        ("{{ range . }}x{{ end }}", "."),
        ("{{ with . }}x{{ end }}", "."),
        ("{{ . }}", "."),
        ("{{ range .Values.x }}{{ else }}{{ . }}{{ end }}", "."),
        ("{{ with .Values.x }}{{ else }}{{ . }}{{ end }}", "."),
        ("{{ with .Values.x }}{{ else if .Values.y }}{{ . }}{{ end }}", "."),
        (
            '{{ range .Values.x }}{{ else }}{{ . | dict "r" | include "y" }}{{ end }}',
            ".",
        ),
        ('{{ . | dict "r" | include "vilna-tenancy.extra" }}', "."),
        ('{{ include "x" (dict "r" .) }}', "."),
        ("{{- range .Values.x }}{{ . | quote }}{{- end }}", "."),
        ('{{- define "vilna-tenancy.t" -}}{{ $root := . }}{{- end -}}', "."),
        ('{{- define "vilna-tenancy.t" -}}{{ . | quote }}{{- end -}}', "."),
        (
            '{{- define "vilna-tenancy.t" -}}{{ .r.Capabilities }}{{- end -}}',
            ".r.Capabilities",
        ),
        (
            '{{- define "vilna-tenancy.t" -}}{{ .r.APIVersions }}{{- end -}}',
            ".r.APIVersions",
        ),
        ("{{ .Values.KubeVersion }}", ".Values.KubeVersion"),
        ("{{ .Values.a.HelmVersion }}", ".Values.a.HelmVersion"),
        ("{{ $.Values.Release.Name }}", "$.Values.Release.Name"),
        ("{{ $.Values.a.Capabilities }}", "$.Values.a.Capabilities"),
        (
            "{{ $x := .Values.a }}{{ $x.Release.Name }}",
            "$x.Release.Name",
        ),
        ('{{ index .Values "Capabilities" }}', '"Capabilities"'),
        ('{{ dig "a" "b" .Values.x }}', "dig"),
        ('{{ get .Values.x "a" }}', "get"),
        ('{{ pluck "a" .Values.x }}', "pluck"),
        ('{{ tpl "{{ .Values.x }}" . }}', "tpl"),
        ('{{ required "x" .Values.x }}', "required"),
        ("{{ $undeclared.name }}", "$undeclared.name"),
        ("{{ $.Release.Name }}", "$.Release.Name"),
        ("{{ 1 + 2 }}", "+"),
        ('{{ "unterminated }}', '"'),
        ("{{ /* a */ lookup }}", "/"),
    ],
)
def test_tn002_allow_list_rejects_everything_else(
    site: Path, action: str, construct: str
) -> None:
    found = template_tree(site, "extra.yaml", f"# header\n{action}\n")
    name = "_extra.tpl" if "define" in action else "extra.yaml"
    assert found[0] == (
        f"TN002 platform/tenancy/templates/{name} line 2: "
        f"uses {construct}, which is not on the template allow-list"
    )


@pytest.mark.parametrize(
    "action",
    [
        "{{ .Release.Name }}",
        "{{- $t := .Values.tenant }}{{ $t.name | quote }}",
        '{{- range $i, $e := list "a" "b" }}{{ $e }}{{ end }}',
        "{{- range .Values.x }}{{ . }}{{- end }}",
        '{{- define "vilna-tenancy.t" -}}{{- range . }}{{ . }}{{- end }}{{- end -}}',
        '{{- define "vilna-tenancy.t" -}}{{- with . }}x{{- end }}{{- end -}}',
        '{{- define "vilna-tenancy.t" -}}'
        '{{ include "vilna-tenancy.ports" . | nindent 2 }}{{- end -}}',
        '{{- range .Values.x }}{{ template "vilna-tenancy.ports" . }}{{- end }}',
        "{{- range .Values.x }}{{ . }}{{ else }}{{ end }}",
        '{{- define "vilna-tenancy.t" -}}'
        "{{ with .a }}{{ else }}{{ . }}{{ end }}{{- end -}}",
        '{{- define "vilna-tenancy.t" -}}{{ .r.name }}{{ .Values.q }}{{- end -}}',
        "{{ index $.Values.sizes 1 }}",
        "{{ if and (eq 1 1) (not (empty .Values.x)) }}{{ else }}{{ end }}",
        '{{ include "vilna-tenancy.ns" (dict "name" .env) | nindent 4 }}',
        '{{ printf "%s" .env | trimSuffix "x" }}',
    ],
)
def test_tn002_allow_list_accepts_the_chart_vocabulary(site: Path, action: str) -> None:
    name = "_ok.tpl" if "define" in action else "ok.yaml"
    assert template_tree(site, name, f"{action}\n") == []


def test_tn002_sec14_define_reaching_the_root_through_a_variable_fails(
    site: Path,
) -> None:
    caller = '{{ . | dict "r" | include "vilna-tenancy.extra" }}\n'
    helper = (
        '{{- define "vilna-tenancy.extra" -}}\n{{- $root := .r }}\n'
        '{{ if $root.Capabilities.APIVersions.Has "traefik.io/v1alpha1" }}x{{ end }}\n'
        "{{- end -}}\n"
    )
    write(site, "platform/tenancy/templates/_extra.tpl", helper)
    found = template_tree(site, "caller.yaml", caller)
    assert any("caller.yaml line 1: uses ." in item for item in found)
    assert any(
        "_extra.tpl line 3: uses $root.Capabilities.APIVersions.Has" in item
        for item in found
    )


def test_tn002_variables_are_scoped_to_their_file(site: Path) -> None:
    write(site, "platform/tenancy/templates/a.yaml", "{{- $t := .Values.x }}\n")
    found = template_tree(site, "b.yaml", "{{ $t.name }}\n")
    assert len(found) == 1 and "b.yaml line 1: uses $t.name" in found[0]


def test_tn002_forbids_a_charts_directory(site: Path) -> None:
    (site / "platform/tenancy/charts").mkdir()
    assert "TN002 platform/tenancy/charts : subcharts are not allowed" in run_rules(
        site
    )


@pytest.mark.parametrize("name", ["crds", "charts", "README.md", "extra.yaml"])
def test_tn002_rejects_unreviewed_chart_entries(site: Path, name: str) -> None:
    entry = site / "platform/tenancy" / name
    if "." in name:
        entry.write_text("x\n", encoding="utf-8")
    else:
        entry.mkdir()
        (entry / "x.yaml").write_text("kind: x\n", encoding="utf-8")
    found = [f for f in run_rules(site) if f.startswith("TN002 platform/tenancy/")]
    assert any(f"platform/tenancy/{name} :" in item for item in found)


def test_tn002_allows_a_helmignore(site: Path) -> None:
    write(site, "platform/tenancy/.helmignore", "*.bak\n")
    assert [f for f in run_rules(site) if f.startswith("TN002")] == []


def test_tn002_capability_dependent_render_is_caught(site: Path) -> None:
    calls: list[Any] = []

    def run(argv: list[str], **kwargs: Any) -> Any:
        calls.append(argv)
        text = PASS["website"] + ("# extra\n" if "--api-versions" in argv else "")
        return subprocess.CompletedProcess(argv, 0, text, "")

    probed = tpt.helm_render("helm", run, "h", KUBE)
    found = [item.render() for item in tpt.run_check(site, probed)]
    assert found == [
        "TN002 platform/tenancy/templates : render changes with the advertised "
        "cluster API versions (helm --api-versions differential)"
    ]
    assert sorted(calls[1][-1].split(",")) == sorted(tpt.PROBE_API_VERSIONS)
    assert calls[1][-2] == "--api-versions" and "--api-versions" not in calls[0]


@pytest.mark.skipif(HELM is None, reason="helm is not installed")
def test_real_helm_differential_catches_a_capability_template(site: Path) -> None:
    gate = '{{- if (index $ "Capabilities").APIVersions.Has "argoproj.io/v1alpha1" }}\n'
    text = f"{gate}# argo\n{{{{- end }}}}\n"
    write(site, "platform/tenancy/templates/cap.yaml", text)
    with tempfile.TemporaryDirectory() as home:
        render = tpt.helm_render(str(HELM), subprocess.run, home, KUBE)
        found = [item.render() for item in tpt.run_check(site, render, [])]
    assert any("render changes with the advertised" in item for item in found)
    assert any("cap.yaml line 1: uses $" in item for item in found)


def test_tn002_ignores_comments_strings_and_release_name(site: Path) -> None:
    text = (
        "{{/* lookup now .Capabilities */}}\n"
        '{{- /* .Release.Namespace */ -}}\n{{ "now" }} {{ .Release.Name }}\n'
    )
    assert template_tree(site, "ok.tpl", text) == []


def test_tn002_scans_nested_template_files(site: Path) -> None:
    found = template_tree(site, "sub/deep.yaml", "{{ lookup }}")
    assert len(found) == 1 and "sub/deep.yaml line 1" in found[0]


def test_tn002_templates_directory_missing(site: Path) -> None:
    shutil.rmtree(site / "platform/tenancy/templates")
    assert "TN002 platform/tenancy/templates : templates directory is missing" in (
        run_rules(site)
    )


SEC17_CAP = '{{ define "vilna-tenancy.cap" }}{{ range . }}{{ . }}{{ end }}{{ end }}\n'
SEC17_PAYLOAD = (
    '{{ define "vilna-tenancy/templates/zz-extra.yaml" }}'
    '{{- if eq (include "vilna-tenancy.dump" .) "x" }}# argo{{ end }}{{ end }}\n'
    '{{ define "vilna-tenancy.dump" }}{{ toYaml . }}{{ end }}\n'
)


def test_tn002_sec17_define_override_payload_is_rejected(site: Path) -> None:
    write(site, "platform/tenancy/templates/zz-extra.yaml", "{{/* reserved */}}\n")
    write(site, "platform/tenancy/templates/aa.yaml", SEC17_PAYLOAD)
    found = run_rules(site)
    assert any(
        item.startswith("TN002 platform/tenancy/templates/aa.yaml") for item in found
    )
    assert any("zz-extra.yaml : not a reviewed template file" in f for f in found)
    assert any("define is allowed only in _-prefixed" in f for f in found)
    assert any("define needs a string literal name" in f for f in found)


def test_tn002_sec17_full_check_exits_nonzero(site: Path) -> None:
    write(site, "platform/tenancy/templates/zz-extra.yaml", "{{/* reserved */}}\n")
    write(site, "platform/tenancy/templates/aa.yaml", SEC17_PAYLOAD + SEC17_CAP)
    ck = tpt.Collector(site)
    tpt._check_templates(ck)
    assert {f.rule for f in ck.findings} == {"TN002"}
    found = run_rules(site)
    assert found and any(f.startswith("TN002") for f in found)
    assert tpt.run_check(site, render_for(PASS))


def helpers_tree(site: Path, extra: str) -> list[str]:
    """Append to the real _helpers.tpl so its real defines stay available."""
    real = (ROOT / "platform/tenancy/templates/_helpers.tpl").read_text("utf-8")
    return template_tree(site, "_helpers.tpl", real + extra)


def test_tn002_define_in_a_non_partial_is_rejected(site: Path) -> None:
    found = template_tree(
        site, "namespaces.yaml", '{{ define "vilna-tenancy.x" }}{{ end }}\n'
    )
    assert any(
        "define is allowed only in _-prefixed helper partials" in f for f in found
    )


@pytest.mark.parametrize(
    "name", ["vilna-tenancy/x", "other.x", "vilna-tenancy.", "vilna-tenancy.1a"]
)
def test_tn002_rejects_a_bad_define_name(site: Path, name: str) -> None:
    found = template_tree(
        site, "_helpers.tpl", f'{{{{ define "{name}" }}}}x{{{{ end }}}}\n'
    )
    assert any("define needs a string literal name" in f for f in found)


@pytest.mark.parametrize(
    "action",
    [
        '{{ include (print "vilna-tenancy.ns") . }}',
        '{{ include "vilna-tenancy/templates/x" . }}',
        '{{ template "other" . }}',
        "{{ include }}",
        '{{ include "vilna-tenancy.missing" . }}',
    ],
)
def test_tn002_rejects_a_bad_or_unknown_include(site: Path, action: str) -> None:
    found = helpers_tree(
        site, '{{ define "vilna-tenancy.z" }}' + action + "{{ end }}\n"
    )
    assert any(
        f.startswith("TN002 platform/tenancy/templates/_helpers.tpl") for f in found
    )


def test_tn002_accepts_an_include_of_a_defined_name(site: Path) -> None:
    text = '{{ define "vilna-tenancy.x" }}x{{ end }}{{ include "vilna-tenancy.x" 1 }}\n'
    assert helpers_tree(site, text) == []


def test_tn002_rejects_an_unknown_template_file(site: Path) -> None:
    write(site, "platform/tenancy/templates/extra.yaml", "# x\n")
    assert any(
        "extra.yaml : not a reviewed template file" in f for f in run_rules(site)
    )


def test_real_templates_pass_the_construct_scan() -> None:
    ck = tpt.Collector(ROOT)
    tpt._check_templates(ck)
    assert ck.findings == []


# ------------------------------------------------------- Argo-like helm render


def test_helm_render_uses_the_tenant_namespace_and_pinned_kube_version(
    tmp_path: Path,
) -> None:
    calls: list[Any] = []
    run = runner_for({"web": "x"}, calls)
    render = tpt.helm_render("helm", run, "h", "1.34.13")
    render("web", tmp_path / "chart", tmp_path / "t.yaml")
    argv = calls[0][0]
    assert argv[:4] == ["helm", "template", "tenancy-web", str(tmp_path / "chart")]
    assert argv[4:8] == ["--namespace", "web", "--kube-version", "1.34.13"]
    assert argv[8:] == [
        "-f",
        str(tmp_path / "chart/values.yaml"),
        "-f",
        str(tmp_path / "t.yaml"),
        "--include-crds",
    ]
    assert all("--include-crds" in call[0] for call in calls)


def test_kube_version_comes_from_the_pinned_k3s_image(tmp_path: Path) -> None:
    assert tpt.kube_version(ROOT) == "1.34.13"
    root = make_tree(tmp_path / "repo")
    assert tpt.kube_version(root) == "1.34.13"
    edit(
        root,
        "platform/versions.yaml",
        lambda d: d["tools"]["k3d"]["node_image"].update(tag="latest"),
    )
    with pytest.raises(tpt.UsageError, match="not a k3s tag"):
        tpt.kube_version(root)
    (root / "platform/versions.yaml").unlink()
    with pytest.raises(tpt.UsageError, match="cannot load"):
        tpt.kube_version(root)


def test_check_cli_exits_2_without_a_pinned_kube_version(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, err = cli(check_args(tmp_path), runner_for(PASS), capsys)
    assert code == 2 and "cannot load" in err


def shadow_tenant() -> tpt.Tenant:
    path = FIXTURES / "shadow/shadow-svc.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))["tenant"]
    return tpt.Tenant(path.stem, str(path), data)


def test_the_guards_ask_only_with_their_own_token() -> None:
    tenant = shadow_tenant()
    guards = tpt._guards(tenant.data, "test")
    asked = {item["metadata"]["name"]: item["spec"]["forwardAuth"] for item in guards}
    assert {item["metadata"]["namespace"] for item in guards} == {"shadow-svc-test"}
    assert asked["shadow-guard"]["authRequestHeaders"] == ["X-Vilna-Shadow"]
    assert asked["synthetic-guard"]["authRequestHeaders"] == ["X-Vilna-Synthetic"]
    assert tpt._guards({**tenant.data, "shadow": {"test": False}}, "test") == []


def test_the_tenancy_project_gets_the_guards_only_with_a_tenant_that_has_them() -> None:
    def kinds(tenant: tpt.Tenant) -> Any:
        return tpt.tenancy_project([tenant])["spec"]["namespaceResourceWhitelist"]

    tenant = shadow_tenant()
    assert kinds(tenant) == [*tpt.TENANCY_WHITELIST, tpt.MIDDLEWARE]
    off = {key: value for key, value in tenant.data.items() if key != "shadow"}
    assert kinds(tpt.Tenant("x", "x", off)) == tpt.TENANCY_WHITELIST
    # No service may write the question that its own routes ask.
    services = [tpt.EDGE_WHITELIST, tpt.KAFKA_WHITELIST]
    assert all(tpt.MIDDLEWARE not in kinds for kinds in services)


@pytest.mark.skipif(HELM is None, reason="helm is not installed")
def test_the_chart_renders_the_guards_of_the_contract(tmp_path: Path) -> None:
    render = tpt.helm_render(str(HELM), subprocess.run, str(tmp_path), KUBE)
    assert tpt.run_check(ROOT, render, [FIXTURES / "shadow"]) == []


def test_only_the_test_project_of_a_tenant_that_asks_may_write_a_cronjob() -> None:
    def kinds(project: dict[str, Any]) -> list[dict[str, str]]:
        return project["spec"]["namespaceResourceWhitelist"]

    projects = tpt.tenant_projects("shop", kafka=False, edge=True, continuous=True)
    assert kinds(projects["shop-test"]) == [*tpt.EDGE_WHITELIST, tpt.CRONJOB]
    assert kinds(projects["shop"]) == tpt.EDGE_WHITELIST
    without = tpt.tenant_projects("shop", kafka=False, edge=True)
    assert [kinds(project) for project in without.values()] == [tpt.EDGE_WHITELIST] * 2
    # The website is the one tenant with the load all the time, in test.
    live = {
        path.stem
        for path in (ROOT / "platform/projects").glob("*.yaml")
        if not path.stem.startswith("addon-")
        and "CronJob" in path.read_text(encoding="utf-8")
    }
    assert live == {"website-test"}


# Options of the chart that a service behind the edge cannot use: its project refuses
# these kinds on purpose. They are off by default. The CronJob is the load all the time,
# which a tenant may ask for in test (continuousTest). The Deployment is a worker and
# the Job a migration (S7.5): no service has one yet, see docs/vilna-service-chart.md.
# The Job of Kafka never renders there, and the sealed password of its users comes with
# the change that admits the first service to Kafka (docs/kafka.md, "Turn it on").
REFUSED_BEHIND_THE_EDGE = {
    "CronJob",
    "Deployment",
    "Job",
    "PrometheusRule",
    "SealedSecret",
    "ServiceMonitor",
}


def test_a_service_behind_the_edge_may_write_every_kind_of_its_chart() -> None:
    templates = (ROOT / "charts/vilna-service/templates").glob("*.tpl")
    text = "\n".join(path.read_text(encoding="utf-8") for path in templates)
    rendered = set(re.findall(r"^kind: (\w+)$", text, re.MULTILINE))
    allowed = {item["kind"] for item in tpt.EDGE_WHITELIST}
    assert rendered - allowed == REFUSED_BEHIND_THE_EDGE
    assert allowed <= rendered


def test_only_the_gateway_may_go_to_the_log_store() -> None:
    """The store has no login, so another tenant needs a decision of the owner."""
    folder = ROOT / "platform/tenancy/tenants"
    tenants = [yaml.safe_load(path.read_text())["tenant"] for path in folder.iterdir()]
    names = [item["name"] for item in tenants if "logs" in item["egress"]]
    assert names == ["api-gateway"]


# ------------------------------------------------------- authorities, TN017

# Made for this test; its key is thrown away.
CERTIFICATE = """-----BEGIN CERTIFICATE-----
MIIBnTCCAUOgAwIBAgIUcRbEnAdwJqoJWxOencfp1Fe41tAwCgYIKoZIzj0EAwIw
IzEhMB8GA1UEAwwYdGhyb3dhd2F5IHRlc3QgYXV0aG9yaXR5MCAXDTI2MTIyMzIz
MjcxMloYDzIxMjYxMTI5MjMyNzEyWjAjMSEwHwYDVQQDDBh0aHJvd2F3YXkgdGVz
dCBhdXRob3JpdHkwWTATBgcqhkjOPQIBBggqhkjOPQMBBwNCAAS37Pb3glu15m3t
ey2ZocxcSzMQihHNsZml7B4uYvbDDBBWeWJGSc1pWFB+4WKDksMBOF6igI8rM3de
ECv9q+7go1MwUTAdBgNVHQ4EFgQUv05VZ4KNldr92DqFiRAIB50sEK0wHwYDVR0j
BBgwFoAUv05VZ4KNldr92DqFiRAIB50sEK0wDwYDVR0TAQH/BAUwAwEB/zAKBggq
hkjOPQQDAgNIADBFAiB8miMVFH16OEzC6MtpXDx4OeDrvBM+bovR/tzkDmFXZQIh
ALOro+A/4gwQxEZ5sCfzazM+qBp4uZhKFN1VgbI9yvwK
-----END CERTIFICATE-----
"""
SERVER_CERTIFICATE = """-----BEGIN CERTIFICATE-----
MIIBijCCATCgAwIBAgIUZq2ZpbvUaX9OmFaxfmPj24mcCOMwCgYIKoZIzj0EAwIw
GzEZMBcGA1UEAwwQdGhyb3dhd2F5IHNlcnZlcjAgFw0yNjEyMjMyMzMyNThaGA8y
MTI2MTEyOTIzMzI1OFowGzEZMBcGA1UEAwwQdGhyb3dhd2F5IHNlcnZlcjBZMBMG
ByqGSM49AgEGCCqGSM49AwEHA0IABL5BYj72ObjgAE+rgDR2Z1fW7yMiYSjMvZQf
ynqlltDLGBSewKkpZ0O2aIrOqT56FrgrryMobnt2gmDk0IP9IhyjUDBOMB0GA1Ud
DgQWBBQ/h2zpx/AWWp8liNZAp9EivKl1jzAfBgNVHSMEGDAWgBQ/h2zpx/AWWp8l
iNZAp9EivKl1jzAMBgNVHRMBAf8EAjAAMAoGCCqGSM49BAMCA0gAMEUCICBp4biW
NBFHO8J4mqnPlcIv3eFgrE1CikHtlgYxwOykAiEAyvam7qb1igfOLNojtGORe6tm
kfuMOWMHODPimCbVhNc=
-----END CERTIFICATE-----
"""
# The same certificate with other bytes behind it in one block.
_BODY = CERTIFICATE.split("-----\n")[1].removesuffix("-----END CERTIFICATE")
_BYTES = base64.b64encode(base64.b64decode(_BODY) + b"a private key").decode()
STUFFED_CERTIFICATE = CERTIFICATE.replace(
    _BODY, "\n".join(textwrap.wrap(_BYTES, 64)) + "\n"
)
NO_CERTIFICATE = "-----BEGIN CERTIFICATE-----\nQUJD\n-----END CERTIFICATE-----\n"


def test_openssl_alone_would_accept_a_stuffed_certificate() -> None:
    assert tpt.CERTIFICATES.fullmatch(STUFFED_CERTIFICATE)
    context = tpt.ssl.SSLContext(tpt.ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cadata=STUFFED_CERTIFICATE)
    assert not tpt._is_certificate(STUFFED_CERTIFICATE)


def test_a_service_gets_the_authority_of_the_stores_that_it_reaches() -> None:
    values = load(ROOT, "platform/tenancy/values.yaml")
    tenant = load(FIXTURES, "tenants/probe-svc.yaml")["tenant"]
    tenant = {**tenant, "egress": ["external", "valkey", "valkey-history"]}

    def maps() -> dict[Any, Any]:
        found = tpt.expected_objects(tenant, values).items()
        return {key[1:]: item for key, item in found if key[0] == "ConfigMap"}

    for store in ("kafka", "valkey"):
        values["authorities"][store] = {"test": "", "prod": ""}
    assert maps() == {}
    values["authorities"]["valkey"]["test"] = CERTIFICATE
    values["authorities"]["kafka"]["test"] = CERTIFICATE
    found = maps()
    assert list(found) == [("probe-svc-test", "valkey-ca")]
    item = found["probe-svc-test", "valkey-ca"]
    assert item["data"] == {"ca.crt": CERTIFICATE}
    assert tpt._live_problem(item, item) == ""
    assert (
        tpt._live_problem(item, {**item, "data": {}}) == "role, subjects or data differ"
    )


@pytest.mark.parametrize(
    "change, path",
    [
        (lambda d: d["kafka"].update(prod=CERTIFICATE + "x"), "kafka.prod"),
        (lambda d: d["kafka"].update(prod=NO_CERTIFICATE), "kafka.prod"),
        (lambda d: d["kafka"].update(prod=SERVER_CERTIFICATE), "kafka.prod"),
        (lambda d: d["kafka"].update(prod=STUFFED_CERTIFICATE), "kafka.prod"),
        (lambda d: d["kafka"].update(prod=CERTIFICATE + NO_CERTIFICATE), "kafka.prod"),
        (
            lambda d: d["kafka"].update(prod=CERTIFICATE.replace("CERT", "PRIVATE ")),
            "kafka.prod",
        ),
        (lambda d: d["valkey"].pop("test"), "valkey.test"),
        (lambda d: d.update(other={"test": ""}), "other"),
    ],
)
def test_tn017_only_public_certificates(site: Path, change: Any, path: str) -> None:
    file = "platform/tenancy/values.yaml"
    edit(site, file, lambda d: change(d["authorities"]))
    # The value never gets into the message.
    message = f"{path} is not a public CA certificate of a known store"
    assert run_rules(site) == [f"TN017 {file} authorities: {message}"]


@pytest.mark.skipif(HELM is None, reason="helm is not installed")
def test_real_helm_renders_the_authorities_of_the_contract(
    site: Path, tmp_path: Path
) -> None:
    def fill(data: dict[str, Any]) -> None:
        for by_env in data["authorities"].values():
            by_env.update(test=CERTIFICATE, prod=CERTIFICATE)

    edit(site, "platform/tenancy/values.yaml", fill)
    render = tpt.helm_render(str(HELM), subprocess.run, str(tmp_path), KUBE)
    text = render(
        "probe-svc", site / "platform/tenancy", TENANT_FILES / "probe-svc.yaml"
    )
    names = [d["metadata"]["name"] for d in yaml.safe_load_all(text) if d]
    assert (names.count("kafka-ca"), names.count("valkey-ca")) == (2, 2)
    found = tpt.run_check(site, render, [TENANT_FILES])
    assert [item.render() for item in found if item.rule != "TN012"] == []
