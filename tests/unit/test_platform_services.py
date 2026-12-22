"""TN015, TN016 and the deploy switch of scripts/platform_services.py (S8.1)."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_platform_tenancy import PASS, edit, render_for
from test_platform_tree_support import ROOT, add_tenancy, load, make_tree, pt, tps, tpt

WEBSITE = "platform/tenancy/tenants/website.yaml"
APPSET = "platform/applicationsets/services.yaml"
ON = {"test": True, "prod": False}
BOTH = {"test": True, "prod": True}


def policy(name: str, **spec: Any) -> dict[str, Any]:
    return {
        "kind": "ValidatingAdmissionPolicy",
        "metadata": {"name": name},
        "spec": {"failurePolicy": "Fail", **spec},
    }


def binding(name: str, *actions: str) -> dict[str, Any]:
    return {
        "kind": "ValidatingAdmissionPolicyBinding",
        "metadata": {"name": f"{name}-binding"},
        "spec": {"policyName": name, "validationActions": list(actions)},
    }


ENFORCED = [
    item
    for name in tps.REQUIRED_POLICIES
    for item in (policy(name), binding(name, "Deny"))
]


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
    assert load(ROOT, WEBSITE)["tenant"]["deploy"] == {"test": False, "prod": False}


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
        "local": ("tenant.deploy.local", {"env": "local", "revision": "main"}),
        "test": ("tenant.deploy.test", {"env": "test", "revision": "main"}),
        "prod": ("tenant.deploy.prod", {"env": "prod", "revision": "deploy/prod"}),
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


def test_replace_at_changes_only_existing_places() -> None:
    document = {"a": [{"b": 1}]}
    pt.replace_at(document, "/a/0/b", 2)
    assert document == {"a": [{"b": 2}]}
    with pytest.raises(KeyError):
        pt.replace_at(document, "/a/0/c", 2)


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


def test_tn001_prod_needs_test_and_kafka_needs_its_own_application() -> None:
    problems = tps.deploy_problems({"deploy": {"test": False, "prod": True}})
    assert [path for path, _message in problems] == ["tenant.deploy.prod"]
    problems = tps.deploy_problems({"deploy": ON, "kafka": True})
    assert "S5.3" in problems[0][1]
    assert tps.deploy_problems({"deploy": BOTH, "kafka": False}) == []


def test_tn016_no_service_is_deployed_without_the_policies(site: Path) -> None:
    deploy(site, BOTH)
    names = sorted(tps.REQUIRED_POLICIES)
    want = [
        f"TN016 {WEBSITE} tenant.deploy.{env}: needs the admission policies {names} "
        f"with Deny in {env} (S6.5)"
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
    other = [
        policy("vilna-tenancy-externalips"),
        binding("vilna-tenancy-externalips", "Deny"),
    ]
    found = findings(site, {"test": [*docs, *other]})
    assert len(found) == 1 and "['vilna-tenancy-rbac'] with Deny in test" in found[0]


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
        assert catalog["git"]["values"] == {"env": env, "revision": "main"}
        assert release["git"]["repoURL"] == "git://x/y.git"
        want = tps.expected_appset()["spec"]["generators"][0]["matrix"]["generators"][1]
        assert release["selector"] == want["selector"]


def test_the_fixture_catalog_covers_every_kind_of_tenant() -> None:
    base = ROOT / tpt.FIXTURE_REL / "src/services"
    switches = {
        path.stem: yaml.safe_load(path.read_text())["tenant"].get("deploy")
        for path in (base / "tenants").glob("*.yaml")
    }
    assert switches == {"svc-a": ON, "svc-b": BOTH, "svc-c": ON, "svc-d": None}
    released = {
        path.parent.name: "chart" in yaml.safe_load(path.read_text())
        for path in base.glob("releases/*/release.yaml")
    }
    assert released == {"svc-a": True, "svc-b": True, "svc-c": False, "svc-d": True}
