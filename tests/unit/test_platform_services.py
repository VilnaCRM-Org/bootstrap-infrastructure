"""TN015, TN016 and the deploy switch of scripts/platform_services.py (S8.1)."""

from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess  # nosec B404
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_platform_tenancy import HELM, PASS, edit, render_for
from test_platform_tree_support import (
    ENFORCED,
    ROOT,
    add_tenancy,
    binding,
    load,
    make_tree,
    policy,
    pt,
    tps,
    tpt,
)

WEBSITE = "platform/tenancy/tenants/website.yaml"
APPSET = "platform/applicationsets/services.yaml"
KAFKA_APPSET = "platform/applicationsets/services-kafka.yaml"
ON = {"test": True, "prod": False}
BOTH = {"test": True, "prod": True}


@pytest.fixture
def site(tmp_path: Path) -> Path:
    return add_tenancy(make_tree(tmp_path / "repo"))


def deploy(root: Path, value: Any) -> None:
    edit(root, WEBSITE, lambda data: data["tenant"].update(deploy=value))


def add_policy_addon(root: Path) -> None:
    templates = root / "platform/addons/admission/templates"
    templates.mkdir(parents=True)
    text = "\n".join(f"# {name}" for name in tps.REQUIRED_POLICIES)
    (templates / "policies.yaml").write_text(text, encoding="utf-8")


def findings(root: Path, docs: dict[str, list[Any]] | None = None) -> list[str]:
    """Run the check; ``docs`` is the render of the policy add-on per environment."""

    def render(name: str, chart: Path, values: Path) -> str:
        if name in PASS:
            return render_for(PASS)(name, chart, values)
        assert name == "admission" and chart == root / "platform/addons/admission"
        return yaml.safe_dump_all((docs or {})[values.stem.removeprefix("values-")])

    return [item.render() for item in tpt.run_check(root, render)]


# The ApplicationSet


def test_the_committed_objects_are_the_expected_ones() -> None:
    assert load(ROOT, APPSET) == tps.expected_appset()
    assert load(ROOT, KAFKA_APPSET) == tps.expected_kafka_appset()
    assert load(ROOT, WEBSITE)["tenant"]["deploy"] == {"test": True, "prod": True}
    crm = load(ROOT, "platform/tenancy/tenants/crm.yaml")["tenant"]["deploy"]
    assert crm == {"test": True, "prod": True}


def test_the_crm_is_deployed_only_where_its_controller_runs() -> None:
    deploy = load(ROOT, "platform/tenancy/tenants/crm.yaml")["tenant"]["deploy"]
    for env in ("test", "prod"):
        controller = load(ROOT, f"platform/addons/argo-rollouts-crm/values-{env}.yaml")
        assert controller["enabled"] or not deploy[env], env


def test_every_cluster_creates_only_its_own_environment() -> None:
    seen = {}
    for env in pt.ENVIRONMENTS:
        doc = tps.expected_appset()
        for op in pt.services_overlay_ops(env):
            pt.replace_at(doc, op["path"], op["value"])
        catalog = doc["spec"]["generators"][0]["matrix"]["generators"][0]
        key = catalog["selector"]["matchExpressions"][0]["key"]
        seen[env] = (key, catalog["git"]["values"])
        assert "ENV" not in str(doc)
    assert seen == {
        "local": (
            "tenant.deploy.local",
            {"env": "local", "revision": "refs/heads/main"},
        ),
        "test": ("tenant.deploy.test", {"env": "test", "revision": "refs/heads/main"}),
        "prod": (
            "tenant.deploy.prod",
            {"env": "prod", "revision": "refs/heads/deploy/prod"},
        ),
    }


def test_the_release_file_decides_only_versions() -> None:
    template = tps.expected_appset()["spec"]["template"]
    spec = template["spec"]
    fixed = [spec["project"], spec["destination"], spec["source"]["repoURL"]]
    assert "chart" not in str(fixed).replace("/charts/", "") and "image" not in str(
        fixed
    )
    # A tag, a range or an empty value cannot become the revision.
    assert spec["source"]["targetRevision"].startswith("sha256:{{ .chart.digest")
    image = spec["source"]["helm"]["parameters"][1]
    assert image["name"] == "vilna-service.image.digest"
    assert image["value"].startswith("sha256:{{ .image.digest")


HEX = "ab" * 32
HOSTILE = [
    f"sha256:{HEX}\\\\,vilna-service.replicas=9",
    f"sha256:{HEX},vilna-service.replicas=9",
    f"sha256:{HEX}\n",
    f"\nsha256:{HEX}",
    f"sha256:{HEX}0",
    f"sha256:{HEX.upper()}",
    f"sha256:sha256:{HEX}",
    "{" + HEX + "}",
    "$ARGOCD_APP_NAME",
    "latest",
    ">=0.0.0",
    "",
    "null",
    "12",
]


def argo_set(name: str, value: str) -> list[str]:
    """How Argo CD v3.6.3 passes a Helm parameter (cleanSetParameters)."""
    if not (value.startswith("{") and value.endswith("}")):
        value = re.sub(r"(?<!\\),", r"\\,", value)
    return ["--set", f"{name}={value}"]


def test_only_a_digest_gets_through_the_model_of_the_template() -> None:
    assert tps.pinned(f"sha256:{HEX}") == tps.pinned(HEX) == f"sha256:{HEX}"
    for value in [*HOSTILE, None, 7, ["x"], {"a": 1}]:
        assert tps.pinned(value) == "sha256:", value


@pytest.fixture
def probe_chart(tmp_path: Path) -> Path:
    """A chart that evaluates the committed template expressions with real Helm."""
    chart = tmp_path / "probe"
    (chart / "templates").mkdir(parents=True)
    (chart / "Chart.yaml").write_text("apiVersion: v2\nname: probe\nversion: 0.0.1\n")
    parameters = tps.expected_appset()["spec"]["template"]["spec"]["source"]["helm"]
    digest = parameters["parameters"][1]["value"]
    (chart / "templates/out.yaml").write_text(
        'result: {{ tpl .Values.expression (merge (dict "Template" .Template) '
        ".Values.record) | toJson }}\nreplicas: {{ .Values.replicas }}\n"
    )
    (chart / "values.yaml").write_text(
        yaml.safe_dump({"expression": digest, "replicas": 1})
    )
    return chart


def helm_result(chart: Path, *argv: str) -> dict[str, Any]:
    done = subprocess.run(  # nosec B603
        [str(HELM), "template", "x", str(chart), *argv],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return yaml.safe_load(done.stdout)


@pytest.mark.skipif(HELM is None, reason="helm is not installed")
def test_the_template_functions_drop_every_hostile_value(
    probe_chart: Path, tmp_path: Path
) -> None:
    record = tmp_path / "record.yaml"
    for value in [f"sha256:{HEX}", HEX, *HOSTILE, None, 7]:
        data = {"record": {"image": {"digest": value}}}
        record.write_text(yaml.safe_dump(data), encoding="utf-8")
        got = helm_result(probe_chart, "-f", str(record))
        assert got["result"] == tps.pinned(value), value


@pytest.mark.skipif(HELM is None, reason="helm is not installed")
@pytest.mark.parametrize(
    ("sha", "version"),
    [
        ("c" * 40, "1.2.3-rc.1"),
        ("C" * 40, "1.2.3\nx: y"),
        ("c\nx: y", ""),
        ("c" * 41, "9" * 81),
        (7, "1 2"),
    ],
)
def test_the_annotations_state_the_deployed_record(
    probe_chart: Path, tmp_path: Path, sha: Any, version: str
) -> None:
    chart = {"version": version, "digest": f"sha256:{'cd' * 32}"}
    image = {"digest": f"sha256:{HEX}"}
    release = {"source-sha": sha, "image": image, "chart": chart}
    want = tps.expected_annotations(release)
    assert want["vilna.io/source-sha"] in ("", sha)
    assert want["vilna.io/artifact-digest"] == f"sha256:{HEX}"
    assert want["vilna.io/chart-version"] in ("", version)
    values = tmp_path / "annotations.yaml"
    for name, expression in tps.ANNOTATIONS.items():
        values.write_text(yaml.safe_dump({"expression": expression, "record": release}))
        assert helm_result(probe_chart, "-f", str(values))["result"] == want[name]


@pytest.mark.skipif(HELM is None, reason="helm is not installed")
def test_an_unchecked_value_would_add_a_helm_value(probe_chart: Path) -> None:
    # The reason for the check: the backslash pair ends the escape, the comma splits.
    unchecked = f"sha256:{HEX}\\\\,replicas=9"
    argv = ["--set", "record.image.digest=x", *argo_set("other", unchecked)]
    assert helm_result(probe_chart, *argv)["replicas"] == 9
    checked = argo_set("other", tps.pinned(unchecked))
    argv = ["--set", "record.image.digest=x", *checked]
    assert helm_result(probe_chart, *argv)["replicas"] == 1


def test_replace_at_changes_only_existing_places() -> None:
    document = {"a": [{"b": 1}]}
    pt.replace_at(document, "/a/0/b", 2)
    assert document == {"a": [{"b": 2}]}
    with pytest.raises(KeyError):
        pt.replace_at(document, "/a/0/c", 2)


def test_a_rollback_is_seen_in_time() -> None:
    generators = tps.expected_appset()["spec"]["generators"][0]["matrix"]["generators"]
    requeue = generators[1]["git"]["requeueAfterSeconds"]
    values = load(ROOT, "platform/addons/argocd/values.yaml")["argo-cd"]
    (argument,) = values["repoServer"]["extraArgs"]
    found = re.fullmatch(r"--revision-cache-expiration=(\d+)s", argument)
    # S8.8 allows 180 seconds; half of it stays for the sync.
    assert found and requeue + int(found[1]) <= 90
    for env in ("local", "test", "prod"):
        other = load(ROOT, f"platform/addons/argocd/values-{env}.yaml") or {}
        assert "repoServer" not in (other.get("argo-cd") or {}) or (
            "extraArgs" not in other["argo-cd"]["repoServer"]
        )


def route(path: str = "/", weights: tuple[int, int] = (100, 0)) -> dict[str, Any]:
    """The route of a service whose chart has canary.trafficRouting."""
    names = ("website", "website-canary")
    backends = [
        {"name": name, "port": 80, "weight": weight}
        for name, weight in zip(names, weights, strict=True)
    ]
    match = {"path": {"type": "PathPrefix", "value": path}}
    return {
        "spec": {
            "hostnames": ["vilnacrm.com"],
            "rules": [{"matches": [match], "backendRefs": backends}],
        }
    }


def without_ignored(document: dict[str, Any], index: int = 0) -> Any:
    """Drop the ignored fields with ``del()``, as Argo CD does before it compares."""
    rules = tps.expected_appset()["spec"]["template"]["spec"]["ignoreDifferences"]
    assert [(item.get("group", ""), item["kind"]) for item in rules] == [
        ("gateway.networking.k8s.io", "HTTPRoute"),
        ("", "Service"),
    ]
    (path,) = rules[index]["jqPathExpressions"]
    jq = shutil.which("jq")
    assert jq
    done = subprocess.run(  # noqa: S603
        [jq, f"del({path})"],
        input=json.dumps(document),
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(done.stdout)


def test_only_the_weights_of_a_route_are_no_drift() -> None:
    git = without_ignored(route())
    assert without_ignored(route(weights=(40, 60))) == git
    # Everything else still differs, so it is deployed.
    assert without_ignored(route(path="/new")) != git
    other = route()
    other["spec"]["hostnames"].append("www.vilnacrm.com")
    assert without_ignored(other) != git
    port = route()
    port["spec"]["rules"][0]["backendRefs"][1]["port"] = 81
    assert without_ignored(port) != git


def test_only_the_pod_hash_of_a_selector_is_no_drift() -> None:
    def service(**selector: str) -> dict[str, Any]:
        return {"spec": {"selector": {"app": "website", **selector}}}

    git = without_ignored(service(), 1)
    assert without_ignored(service(**{"rollouts-pod-template-hash": "x"}), 1) == git
    assert without_ignored(service(other="x"), 1) != git


def test_a_change_of_the_rules_from_git_is_applied() -> None:
    """RespectIgnoreDifferences would keep the live rules: the list is atomic."""
    file = "tests/charts/vendor/gateway-api-v1.7.0/httproute-crd.yaml"
    for version in load(ROOT, file)["spec"]["versions"]:
        spec = version["schema"]["openAPIV3Schema"]["properties"]["spec"]
        assert spec["properties"]["rules"]["x-kubernetes-list-type"] == "atomic"
    policy = tps.expected_appset()["spec"]["template"]["spec"]["syncPolicy"]
    assert policy["syncOptions"] == ["ServerSideApply=true", "ApplyOutOfSyncOnly=true"]


def test_tn015_pins_the_whole_object(site: Path) -> None:
    assert findings(site) == []
    original = load(site, APPSET)

    def template(data: Any) -> Any:
        return data["spec"]["template"]["spec"]

    changes = (
        lambda d: d["spec"].update(templatePatch="x"),
        lambda d: template(d).update(project="default"),
        lambda d: template(d)["source"].update(targetRevision="{{ .chart.version }}"),
        lambda d: d["spec"]["generators"][0]["matrix"]["generators"][0].pop("selector"),
        lambda d: d["metadata"].update(labels={"a": "b"}),
        lambda d: template(d).pop("ignoreDifferences"),
        lambda d: template(d)["ignoreDifferences"][0].update(
            jqPathExpressions=[".spec"]
        ),
        lambda d: template(d)["syncPolicy"]["syncOptions"].append(
            "RespectIgnoreDifferences=true"
        ),
    )
    for change in changes:
        (site / APPSET).write_text(yaml.safe_dump(copy.deepcopy(original)))
        edit(site, APPSET, change)
        found = findings(site)
        assert len(found) == 1 and found[0].startswith(f"TN015 {APPSET} : differs")


def test_tn015_the_set_exists_once_and_in_its_file(site: Path) -> None:
    text = (site / APPSET).read_text()
    (site / APPSET).unlink()
    missing = f"ApplicationSet services must exist once, in {APPSET}"
    want = [f"TN015 platform/applicationsets services: {missing}"]
    assert findings(site) == want
    (site / "platform/applicationsets/other.yaml").write_text(text)
    assert findings(site) == want
    (site / APPSET).write_text(text)
    assert findings(site) == want
    (site / "platform/applicationsets/other.yaml").unlink()
    (site / KAFKA_APPSET).unlink()
    assert findings(site) == [
        "TN015 platform/applicationsets services-kafka: ApplicationSet services-kafka "
        f"must exist once, in {KAFKA_APPSET}"
    ]


# The deploy switch


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        {},
        {"test": True},
        {"test": "true", "prod": False},
        {**ON, "x": True},
    ],
)
def test_tn001_the_switch_is_two_booleans(site: Path, value: Any) -> None:
    deploy(site, value)
    found = [item for item in findings(site) if item.startswith("TN001")]
    assert found == [
        f"TN001 {WEBSITE} tenant.deploy: must have exactly the booleans test and prod"
    ]


def test_tn001_the_switch_is_optional_and_other_keys_are_not(site: Path) -> None:
    edit(site, WEBSITE, lambda data: data["tenant"].pop("deploy"))
    assert findings(site) == []
    edit(site, WEBSITE, lambda data: data["tenant"].update(extra=1))
    assert any("and optionally deploy" in item for item in findings(site))


def test_tn001_prod_needs_test() -> None:
    problems = tps.deploy_problems({"deploy": {"test": False, "prod": True}})
    assert [path for path, _message in problems] == ["tenant.deploy.prod"]
    assert tps.deploy_problems({"deploy": BOTH, "kafka": True}) == []


def test_tn016_a_service_with_kafka_also_needs_its_policy(site: Path) -> None:
    deploy(site, ON)
    add_policy_addon(site)
    assert findings(site, {"test": ENFORCED}) == []
    edit(site, WEBSITE, lambda data: data["tenant"].update(kafka=True))
    found = [item for item in findings(site, {"test": ENFORCED}) if "TN016" in item]
    assert len(found) == 1 and "['vilna-kafka-tenant'] with Deny in test" in found[0]
    closed = [policy(tps.KAFKA_POLICY), binding(tps.KAFKA_POLICY, "Deny")]
    render = {"test": [*ENFORCED, *closed]}
    assert not [item for item in findings(site, render) if "TN016" in item]


def test_the_application_of_kafka_differs_only_where_it_must() -> None:
    """S5.3: the policy and the chart read the names, the option protects the rest."""
    services, kafka = tps.expected_appset(), tps.expected_kafka_appset()
    spec, other = (doc["spec"]["template"]["spec"] for doc in (services, kafka))
    assert other["source"] == spec["source"]
    assert "ignoreDifferences" not in other
    assert other["syncPolicy"]["automated"] == {"prune": True, "selfHeal": True}
    assert "FailOnSharedResource=true" in other["syncPolicy"]["syncOptions"]
    keys = [
        item["key"]
        for item in kafka["spec"]["generators"][0]["matrix"]["generators"][0][
            "selector"
        ]["matchExpressions"]
    ]
    assert keys == ["tenant.deploy.ENV", "tenant.kafka"]
    drill = load(ROOT, "tests/fixtures/platform/tenancy/apps/t34.yaml")["spec"]
    assert drill["syncPolicy"] == other["syncPolicy"]


@pytest.mark.parametrize(
    ("tenant", "gateway", "env", "want"),
    [
        ("user-service", False, "test", "user-service-test-kafka"),
        ("user-service", False, "prod", "user-service-kafka"),
        ("api-gateway", True, "test", "api-gateway-service-test-kafka"),
        ("api-gateway", True, "prod", "api-gateway-service-kafka"),
    ],
)
def test_the_name_of_the_application_of_kafka(
    tenant: str, gateway: bool, env: str, want: str
) -> None:
    def fill(text: str) -> str:
        """The three constructs that the names use; Argo CD runs them in the e2e."""
        text = text.replace("{{ .tenant.name }}", tenant)
        text = text.replace(
            '{{ if eq (toString .tenant.gateway) "true" }}-service{{ end }}',
            "-service" if gateway else "",
        )
        return text.replace(tps.TEST_SUFFIX, "" if env == "prod" else "-test")

    assert fill(tps.KAFKA_APPLICATION) == want
    assert fill(tps.KAFKA_NAMESPACE) == ("kafka" if env == "prod" else "kafka-test")
    projects = tpt.tenant_projects(tenant, True)
    project = tps.expected_kafka_appset()["spec"]["template"]["spec"]["project"]
    assert fill(project) in projects


def test_tn016_no_service_is_deployed_without_the_policies(site: Path) -> None:
    deploy(site, BOTH)
    names = sorted(tps.REQUIRED_POLICIES)
    want = [
        f"TN016 {WEBSITE} tenant.deploy.{env}: needs the admission policies {names} "
        f"with Deny in {env} (docs/admission-policies.md)"
        for env in ("test", "prod")
    ]
    assert findings(site) == want
    add_policy_addon(site)
    assert findings(site, {"test": ENFORCED, "prod": ENFORCED}) == []
    # An add-on that is switched off in prod renders nothing there.
    assert findings(site, {"test": ENFORCED, "prod": []}) == want[1:]


@pytest.mark.parametrize(
    "docs",
    [
        [policy("vilna-tenancy-rbac"), binding("vilna-tenancy-rbac", "Warn", "Audit")],
        [policy("vilna-tenancy-rbac")],
        [binding("vilna-tenancy-rbac", "Deny")],
        [
            policy("vilna-tenancy-rbac", failurePolicy="Ignore"),
            binding("vilna-tenancy-rbac", "Deny"),
        ],
        [None, {"kind": "ConfigMap"}, binding("vilna-tenancy-rbac")],
    ],
)
def test_tn016_only_a_closed_policy_bound_with_deny_counts(
    site: Path, docs: list[Any]
) -> None:
    deploy(site, ON)
    add_policy_addon(site)
    other = ENFORCED[2:]
    found = findings(site, {"test": [*docs, *other]})
    assert len(found) == 1 and "['vilna-tenancy-rbac'] with Deny in test" in found[0]


@pytest.mark.skipif(HELM is None, reason="helm is not installed")
def test_tn016_the_real_addon_passes_only_with_deny() -> None:
    def render(mode: str, images: str) -> Any:
        def run(name: str, chart: Path, values: Path) -> str:
            assert name == "admission-policies"
            argv = [str(HELM), "template", name, str(chart), "-f", str(values)]
            done = subprocess.run(  # nosec B603
                [*argv, "--set", f"mode={mode},images.mode={images}"],
                capture_output=True,
                text=True,
                check=True,
            )
            return done.stdout

        return run

    for env in tps.DEPLOY_ENVS:
        always = {tps.KAFKA_POLICY}
        assert tps.enforced_policies(ROOT, env, render("Audit", "Audit")) == always
        found = tps.enforced_policies(ROOT, env, render("Deny", "Deny"))
        assert found == set(tps.KNOWN_POLICIES)
        # Each switch alone leaves the other policies open, so it is not enough.
        load = {"vilna-tenancy-load-jobs", "vilna-tenancy-load-cronjobs"}
        images = {"vilna-tenancy-images", *load}
        found = tps.enforced_policies(ROOT, env, render("Audit", "Deny"))
        assert found == images | always
        found = tps.enforced_policies(ROOT, env, render("Deny", "Audit"))
        assert found == set(tps.KNOWN_POLICIES) - images


def test_tn016_a_failed_render_is_a_finding(site: Path) -> None:
    deploy(site, ON)
    add_policy_addon(site)

    def render(name: str, chart: Path, values: Path) -> str:
        if name in PASS:
            return PASS[name]
        raise tpt.RenderError("boom")

    found = [item.render() for item in tpt.run_check(site, render)]
    message = "cannot render an admission policy add-on: boom"
    assert found == [f"TN016 platform/addons : {message}"]


def test_a_tree_without_addons_enforces_nothing(tmp_path: Path) -> None:
    assert tps.enforced_policies(tmp_path, "test", render_for({})) == set()


# The fixture objects of the e2e


def test_fixture_sets_differ_only_in_names_and_inputs() -> None:
    sets = dict(zip(tps.DEPLOY_ENVS, tps.fixture_objects("git://x/y.git"), strict=True))
    for env, doc in sets.items():
        assert doc["metadata"]["name"] == f"fixture-services-{env}"
        assert doc["spec"]["template"] == tps.expected_appset()["spec"]["template"]
        catalog, release = doc["spec"]["generators"][0]["matrix"]["generators"]
        assert (
            catalog["selector"]["matchExpressions"][0]["key"] == f"tenant.deploy.{env}"
        )
        assert catalog["git"]["values"] == {"env": env, "revision": "refs/heads/main"}
        assert release["git"]["repoURL"] == "git://x/y.git"
        want = tps.expected_appset()["spec"]["generators"][0]["matrix"]["generators"][1]
        assert release["selector"] == want["selector"]


def test_the_fixture_catalog_covers_every_kind_of_tenant() -> None:
    base = ROOT / tpt.FIXTURE_REL / "src/services"
    switches = {
        path.stem: yaml.safe_load(path.read_text())["tenant"].get("deploy")
        for path in (base / "tenants").glob("*.yaml")
    }
    want = {"svc-a": ON, "svc-b": BOTH, "svc-c": ON, "svc-d": None, "svc-e": ON}
    assert switches == want
    released = {
        path.parent.name: "chart" in yaml.safe_load(path.read_text())
        for path in base.glob("releases/*/release.yaml")
    }
    assert released == {name: name != "svc-c" for name in want}
