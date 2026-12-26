"""Rules AD001-AD009 of the offline chart admission checker (S7.11)."""

from __future__ import annotations

import copy
import importlib
import io
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
adm = importlib.import_module("platform_chart_admission")
cases = importlib.import_module("platform_chart_admission_cases")
DIGEST = "sha256:" + "b" * 64
RBAC = "rbac.authorization.k8s.io/v1"


def base() -> dict[str, Any]:
    return cases.base()


def write(path: Path, *docs: Any) -> Path:
    path.write_text(yaml.safe_dump_all(docs), encoding="utf-8")
    return path


def pod(doc: dict[str, Any]) -> dict[str, Any]:
    return doc["spec"]["template"]["spec"]


def container(doc: dict[str, Any]) -> dict[str, Any]:
    return pod(doc)["containers"][0]


def rules(*docs: Any, tenancy: bool = False) -> list[str]:
    found = adm.check_documents(docs, namespace="default", allow_tenancy_kinds=tenancy)
    return sorted({item.rule for item in found})


def test_a_sealed_secret_passes_only_in_the_release_namespace() -> None:
    sealed = {"apiVersion": "bitnami.com/v1alpha1", "kind": "SealedSecret"}
    assert rules({**sealed, "metadata": {"name": "a"}}) == []
    assert rules({**sealed, "metadata": {"name": "a", "namespace": "b"}}) == ["AD006"]
    # Nothing of a plain Secret may be in a chart: its values would be public.
    assert rules({"apiVersion": "v1", "kind": "Secret", "metadata": {}}) == ["AD005"]


def role(*rule: dict[str, Any], name: str = "r") -> dict[str, Any]:
    return {
        "apiVersion": RBAC,
        "kind": "Role",
        "metadata": {"name": name, "namespace": "default"},
        "rules": list(rule),
    }


READ = {
    "apiGroups": ["discovery.k8s.io"],
    "resources": ["endpointslices"],
    "verbs": ["get", "list", "watch"],
}


def binding(**changes: Any) -> dict[str, Any]:
    doc = {
        "apiVersion": RBAC,
        "kind": "RoleBinding",
        "metadata": {"name": "b", "namespace": "default"},
        "roleRef": {
            "apiGroup": "rbac.authorization.k8s.io",
            "kind": "Role",
            "name": "r",
        },
        "subjects": [{"kind": "ServiceAccount", "name": "w", "namespace": "default"}],
    }
    doc.update(changes)
    return doc


def test_the_pass_fixture_is_admitted() -> None:
    assert rules(base()) == []


def test_the_case_table_is_consistent() -> None:
    assert cases.check_cases() == []


@pytest.mark.parametrize("name", sorted(cases.DENIED))
def test_every_denied_case_hits_its_expected_rule(name: str) -> None:
    rule = cases.DENIED[name][0]
    found = adm.check_documents(cases.denied_documents(name), namespace="default")
    assert rule in {item.rule for item in found}


def test_a_denied_case_that_passes_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cases, "DENIED", {"fine": ("AD004", lambda doc: None)})
    found = cases.check_cases()
    assert [(item.rule, item.target) for item in found] == [("AD000", "fine")]
    assert "expected AD004, got no denial" in found[0].message
    monkeypatch.setattr(cases, "DENIED", {"fine": ("AD004", lambda doc: [{}])})
    assert "got ['AD005']" in cases.check_cases()[0].message


@pytest.mark.parametrize(
    "image",
    [
        "ghcr.io/vilnacrm-org/website:latest",
        "ghcr.io/vilnacrm-org/website",
        f"ghcr.io/vilnacrm-org/website:1.0@{DIGEST}",
        "ghcr.io/vilnacrm-org/website@sha256:abc",
        "",
    ],
)
def test_images_without_a_pure_digest_are_denied(image: str) -> None:
    doc = base()
    container(doc)["image"] = image
    assert rules(doc) == ["AD001"]


@pytest.mark.parametrize(
    "image",
    [
        f"ghcr.io/vilnacrm-org/website@{DIGEST}",
        f"localhost:5000/vilnacrm-org/website@{DIGEST}",
        f"busybox@{DIGEST}",
    ],
)
def test_digest_pinned_images_are_admitted(image: str) -> None:
    doc = base()
    container(doc)["image"] = image
    assert rules(doc) == []


@pytest.mark.parametrize("key", ["initContainers", "ephemeralContainers"])
def test_init_and_ephemeral_containers_are_checked_too(key: str) -> None:
    doc = base()
    extra = copy.deepcopy(container(doc))
    extra["image"] = "x:latest"
    pod(doc)[key] = [extra]
    found = adm.check_documents([doc], namespace="default")
    assert [item.rule for item in found] == ["AD001"]
    assert "container website" in found[0].target


def test_a_container_runas_non_root_false_beats_a_pod_true() -> None:
    doc = base()
    container(doc)["securityContext"]["runAsNonRoot"] = False
    assert rules(doc) == ["AD002"]


def test_runas_non_root_must_be_exactly_true_in_the_effective_place() -> None:
    doc = base()
    container(doc)["securityContext"]["runAsNonRoot"] = "true"
    assert rules(doc) == ["AD002"]
    container(doc)["securityContext"]["runAsNonRoot"] = True
    pod(doc)["securityContext"]["runAsNonRoot"] = False
    assert rules(doc) == []
    del container(doc)["securityContext"]["runAsNonRoot"]
    assert rules(doc) == ["AD002"]
    del pod(doc)["securityContext"]["runAsNonRoot"]
    assert rules(doc) == ["AD002"]


@pytest.mark.parametrize("level", ["pod", "container"])
def test_runas_user_zero_is_denied_at_both_levels(level: str) -> None:
    doc = base()
    context = pod(doc)["securityContext"] if level == "pod" else None
    context = context or container(doc)["securityContext"]
    context["runAsUser"] = 0
    assert rules(doc) == ["AD002"]
    context["runAsUser"] = False
    assert rules(doc) == []
    context["runAsUser"] = 10001
    assert rules(doc) == []


def test_the_effective_seccomp_profile_is_the_containers_when_set() -> None:
    doc = base()
    container(doc)["securityContext"]["seccompProfile"] = {"type": "Unconfined"}
    assert rules(doc) == ["AD002"]
    container(doc)["securityContext"]["seccompProfile"] = {"type": "Localhost"}
    pod(doc)["securityContext"]["seccompProfile"] = {"type": "Unconfined"}
    assert rules(doc) == []
    del container(doc)["securityContext"]["seccompProfile"]
    assert rules(doc) == ["AD002"]
    pod(doc)["securityContext"]["seccompProfile"] = {"type": ["RuntimeDefault"]}
    assert rules(doc) == ["AD002"]
    del pod(doc)["securityContext"]["seccompProfile"]
    assert rules(doc) == ["AD002"]


def test_container_level_settings_replace_the_pod_level_ones() -> None:
    doc = base()
    context = container(doc)["securityContext"]
    context["runAsNonRoot"] = True
    context["seccompProfile"] = {"type": "Localhost"}
    del pod(doc)["securityContext"]
    assert rules(doc) == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("privileged", True),
        ("allowPrivilegeEscalation", True),
        ("allowPrivilegeEscalation", None),
    ],
)
def test_privilege_fields_are_denied(field: str, value: Any) -> None:
    doc = base()
    container(doc)["securityContext"][field] = value
    assert rules(doc) == ["AD002"]


def test_capabilities_must_drop_all_as_a_list_and_add_nothing() -> None:
    doc = base()
    capabilities = container(doc)["securityContext"]["capabilities"]
    capabilities["drop"] = "ALL"
    assert rules(doc) == ["AD002"]
    capabilities["drop"] = ["ALL"]
    capabilities["add"] = ["NET_ADMIN"]
    assert rules(doc) == ["AD002"]
    container(doc)["securityContext"]["capabilities"] = "x"
    assert rules(doc) == ["AD002", "AD009"]


def test_cronjob_and_pod_workloads_are_found() -> None:
    deployment = base()
    cron = {
        "apiVersion": "batch/v1",
        "kind": "CronJob",
        "metadata": {"name": "c"},
        "spec": {"jobTemplate": {"spec": {"template": deployment["spec"]["template"]}}},
    }
    single = {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": "p"},
        "spec": pod(deployment),
    }
    assert rules(cron, single) == []
    container(deployment)["image"] = "x"
    cron["spec"]["jobTemplate"]["spec"]["template"] = deployment["spec"]["template"]
    single["spec"] = pod(deployment)
    assert rules(cron) == ["AD001"] and rules(single) == ["AD001"]


@pytest.mark.parametrize("spec", [None, {}, {"template": "x"}, {"template": {}}])
def test_a_workload_without_a_pod_spec_is_denied(spec: Any) -> None:
    doc = {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {}, "spec": spec}
    assert rules(doc) == ["AD009"]


@pytest.mark.parametrize(
    ("api", "kind", "allowed"),
    [
        ("node.k8s.io/v1", "RuntimeClass", False),
        ("v1", "Deployment", False),
        ("apps/v1", "Service", False),
        ("v1", ["x"], False),
        (["v1"], "Service", False),
        (None, None, False),
        ("v1", "Service", True),
        ("v1", "Namespace", False),
        ("rbac.authorization.k8s.io/v1", "ClusterRole", False),
    ],
)
def test_only_allowlisted_api_version_and_kind_pairs_pass(
    api: Any, kind: Any, allowed: bool
) -> None:
    doc = {"apiVersion": api, "kind": kind, "metadata": {"name": "x"}}
    assert (rules(doc) == []) is allowed


def test_documents_without_metadata_are_labelled_with_question_marks() -> None:
    found = adm.check_documents([{"kind": "ClusterRole"}], namespace="default")
    assert (
        found[0].render()
        == "AD005 ClusterRole/?: None ClusterRole is not an admitted kind"
    )


def test_metadata_must_be_a_mapping() -> None:
    doc = {"apiVersion": "v1", "kind": "Service", "metadata": "x"}
    assert rules(doc) == ["AD009"]


def test_volumes_are_checked_for_shape_and_type() -> None:
    doc = base()
    pod(doc)["volumes"] = [{"hostPath": {"path": "/"}, 5: 1}]
    found = adm.check_documents([doc], namespace="default")
    assert [item.rule for item in found] == ["AD003", "AD003"]
    assert "volume ? key '5' is not admitted" in found[0].message
    for bad in ("x", ["x"]):
        pod(doc)["volumes"] = bad
        assert rules(doc) == ["AD009"]
    del pod(doc)["volumes"]
    assert rules(doc) == []


def test_projected_volumes_admit_only_data_sources() -> None:
    doc = base()
    good = {"configMap": {"name": "c"}}
    pod(doc)["volumes"] = [{"name": "p", "projected": {"sources": [good]}}]
    assert rules(doc) == []
    pod(doc)["volumes"] = [{"name": "p", "projected": {}}]
    assert rules(doc) == []
    for bad, expected in (
        ({"projected": {"sources": [{"serviceAccountToken": {}}]}}, "AD003"),
        ({"projected": {"sources": ["x"]}}, "AD009"),
        ({"projected": {"sources": "x"}}, "AD009"),
        ({"projected": "x"}, "AD009"),
    ):
        pod(doc)["volumes"] = [{"name": "p", **bad}]
        assert rules(doc) == [expected]


def test_apparmor_annotations_must_be_runtime_default_or_localhost() -> None:
    doc = base()
    key = adm.APPARMOR_ANNOTATION + "website"
    template = doc["spec"]["template"]
    for value in ("runtime/default", "localhost/profile"):
        template["metadata"] = {"annotations": {key: value, "other": "x"}}
        assert rules(doc) == []
    for value in ("unconfined", 5):
        template["metadata"] = {"annotations": {key: value}}
        assert rules(doc) == ["AD002"]
    template["metadata"] = {"annotations": "x"}
    assert rules(doc) == ["AD009"]


def test_services_admit_cluster_ip_and_headless_only() -> None:
    service = cases.base_service()
    assert rules(service) == []
    service["spec"]["clusterIP"] = "None"
    del service["spec"]["type"]
    assert rules(service) == []
    service["spec"]["ports"] = ["x"]
    assert rules(service) == ["AD009"]
    service["spec"]["ports"] = "x"
    assert rules(service) == ["AD009"]
    service["spec"] = "x"
    assert rules(service) == ["AD009"]


def test_routes_admit_header_filters_and_the_edge_gateway_only() -> None:
    route = cases.base_route()
    rule = route["spec"]["rules"][0]
    rule["filters"] = [
        {"type": "RequestHeaderModifier", "requestHeaderModifier": {"set": []}},
        {"type": "ResponseHeaderModifier", "responseHeaderModifier": {"set": []}},
    ]
    route["spec"]["parentRefs"][0].update(sectionName="http")
    assert rules(route) == []
    route["spec"]["parentRefs"] = [{"name": "edge", "namespace": "edge", "kind": "X"}]
    assert rules(route) == ["AD010"]
    route["spec"]["parentRefs"] = [
        {"name": "edge", "namespace": "edge", "group": "other"}
    ]
    assert rules(route) == ["AD010"]
    rule["filters"] = ["x"]
    route["spec"]["parentRefs"] = cases.base_route()["spec"]["parentRefs"]
    assert rules(route) == ["AD010"]
    rule["filters"] = [{"type": "RequestHeaderModifier", "responseHeaderModifier": {}}]
    assert rules(route) == ["AD010"]
    route["spec"]["hostnames"] = ["", 5]
    assert rules(route) == ["AD010"]
    route["spec"]["rules"] = "x"
    assert "AD009" in rules(route)


def test_backend_refs_stay_in_the_release_namespace() -> None:
    route = cases.base_route()
    ref = route["spec"]["rules"][0]["backendRefs"][0]
    ref["namespace"] = "default"
    assert rules(route) == []
    for change in ({"namespace": "other"}, {"kind": "ServiceImport"}, {"group": "g"}):
        route = cases.base_route()
        route["spec"]["rules"][0]["backendRefs"][0].update(change)
        assert rules(route) == ["AD010"]


def test_pod_context_values_are_checked_at_the_pod_level() -> None:
    doc = base()
    pod(doc)["securityContext"]["appArmorProfile"] = {"type": "Localhost"}
    assert rules(doc) == []
    pod(doc)["securityContext"]["appArmorProfile"] = {"type": "Unconfined"}
    assert rules(doc) == ["AD002"]
    pod(doc)["securityContext"]["appArmorProfile"] = "x"
    assert rules(doc) == ["AD002"]


def test_container_proc_mount_default_is_admitted() -> None:
    doc = base()
    container(doc)["securityContext"]["procMount"] = "Default"
    assert rules(doc) == []


def test_host_ports_and_host_namespaces_are_denied() -> None:
    doc = base()
    container(doc)["ports"] = [{"containerPort": 8080}, "x"]
    assert rules(doc) == []
    container(doc)["ports"] = [{"containerPort": 8080, "hostPort": 80}]
    assert rules(doc) == ["AD003"]
    container(doc)["ports"] = "x"
    assert rules(doc) == []
    pod(doc)["hostPID"] = True
    assert rules(doc) == ["AD003"]


def test_memory_limits_and_nested_mappings_are_required() -> None:
    doc = base()
    container(doc)["resources"] = {"limits": {"cpu": "1"}}
    assert rules(doc) == ["AD004"]
    container(doc)["resources"] = {"limits": "x"}
    assert rules(doc) == ["AD004", "AD009"]
    container(doc)["resources"] = "x"
    assert rules(doc) == ["AD004", "AD009"]


@pytest.mark.parametrize("value", [["a"], "x"])
def test_container_lists_must_hold_mappings(value: Any) -> None:
    doc = base()
    pod(doc)["containers"] = value
    assert rules(doc) == ["AD009"]


def test_security_context_must_be_a_mapping() -> None:
    doc = base()
    pod(doc)["securityContext"] = "x"
    assert rules(doc) == ["AD002", "AD009"]
    pod(doc)["securityContext"] = None
    container(doc)["securityContext"] = None
    assert rules(doc) == ["AD002"]


def test_tenancy_kinds_follow_the_switch_and_need_the_release_namespace() -> None:
    quota = {"apiVersion": "v1", "kind": "ResourceQuota", "metadata": {"name": "q"}}
    assert rules(quota) == ["AD005"]
    assert rules(quota, tenancy=True) == []
    quota["metadata"]["namespace"] = "x"
    assert rules(quota, tenancy=True) == ["AD006"]
    space = {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": "default"}}
    assert rules(space, tenancy=True) == []
    space["metadata"]["name"] = "kube-system"
    assert rules(space, tenancy=True) == ["AD006"]


def test_other_namespaces_are_denied_for_every_namespaced_kind() -> None:
    service = {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {"name": "s", "namespace": "other"},
    }
    assert rules(service) == ["AD006"]
    service["metadata"]["namespace"] = "default"
    assert rules(service) == []


def test_lists_are_expanded_recursively() -> None:
    quota = {"apiVersion": "v1", "kind": "ResourceQuota", "metadata": {"name": "q"}}
    inner = {"apiVersion": "v1", "kind": "List", "items": [quota]}
    outer = {"apiVersion": "v1", "kind": "ServiceList", "items": [inner]}
    assert rules(outer) == ["AD005"]
    assert rules(outer, tenancy=True) == []


@pytest.mark.parametrize(
    "document",
    [
        {"kind": "List", "items": ["x"]},
        {"kind": "List", "items": "x"},
        {"kind": "List", "items": [{"kind": "List", "items": [1]}]},
    ],
)
def test_malformed_lists_are_denied(document: dict[str, Any]) -> None:
    assert rules(document) == ["AD009"]


def test_a_list_without_items_is_an_unknown_kind() -> None:
    assert rules({"apiVersion": "v1", "kind": "List"}) == ["AD005"]


def test_non_mapping_top_level_items_are_denied() -> None:
    assert rules("x", None) == ["AD009"]


def test_the_read_only_endpointslice_role_and_its_binding_are_admitted() -> None:
    assert rules(role(READ), binding()) == []
    assert rules(role()) == []
    no_rules = role()
    del no_rules["rules"]
    assert rules(no_rules) == []


@pytest.mark.parametrize(
    ("rule", "message"),
    [
        ({**READ, "verbs": ["get", "delete"]}, "grants delete on discovery.k8s.io"),
        ({**READ, "verbs": ["*"]}, "grants * on"),
        ({**READ, "resources": ["*"]}, "grants get on discovery.k8s.io/*"),
        ({**READ, "apiGroups": [""]}, "grants get on core/endpointslices"),
        ({**READ, "resourceNames": ["x"]}, "rule key 'resourceNames'"),
        ({"nonResourceURLs": ["/x"], "verbs": ["get"]}, "rule key 'nonResourceURLs'"),
        ({**READ, "verbs": "get"}, "rule verbs must be a non-empty list"),
        ({**READ, "verbs": []}, "rule verbs must be a non-empty list"),
        ({**READ, "verbs": [1]}, "rule verbs must be a non-empty list"),
        ({**READ, 7: 1}, "rule key '7'"),
    ],
)
def test_role_rules_are_an_allowlist(rule: dict[str, Any], message: str) -> None:
    found = adm.check_documents([role(rule)], namespace="default")
    assert {item.rule for item in found} == {"AD007"}
    assert any(message in item.message for item in found)


def test_malformed_roles_are_denied() -> None:
    assert rules(role("x")) == ["AD009"]
    bad = role()
    bad["rules"] = "x"
    assert rules(bad) == ["AD009"]


@pytest.mark.parametrize(
    "changes",
    [
        {"roleRef": {"apiGroup": RBAC[:-3], "kind": "ClusterRole", "name": "admin"}},
        {"roleRef": {"apiGroup": "x", "kind": "Role", "name": "r"}},
        {"roleRef": {"apiGroup": RBAC[:-3], "kind": "Role", "name": "ghost"}},
        {"roleRef": {"apiGroup": RBAC[:-3], "kind": "Role", "name": ["r"]}},
        {"roleRef": "x"},
        {"subjects": []},
        {"subjects": "x"},
        {"subjects": ["x"]},
        {"subjects": [{"kind": "User", "name": "x"}]},
        {
            "subjects": [
                {"kind": "ServiceAccount", "name": "x", "namespace": "kube-system"}
            ]
        },
    ],
)
def test_role_bindings_are_bound_to_a_role_in_the_render_and_local_accounts(
    changes: dict[str, Any],
) -> None:
    found = rules(role(READ), binding(**changes))
    assert "AD007" in found


def test_a_role_with_an_unhashable_name_does_not_crash() -> None:
    odd = role(READ)
    odd["metadata"]["name"] = ["r"]
    assert rules(odd, binding()) == ["AD007"]


def test_service_priority_classes_are_admitted_and_others_denied() -> None:
    doc = base()
    pod(doc)["priorityClassName"] = "vilna-test"
    assert rules(doc) == []
    for bad in ("vilna-platform", ["vilna-test"]):
        pod(doc)["priorityClassName"] = bad
        assert rules(doc) == ["AD008"]


def test_load_documents_skips_empty_documents_and_rejects_non_mappings() -> None:
    assert adm.load_documents("---\n---\nkind: A\n---\n") == [{"kind": "A"}]
    with pytest.raises(ValueError, match="mapping"):
        adm.load_documents("- a\n")


WEIRD = [None, [], {}, "x", 7, True, [1], {"a": 1}]


def paths(node: Any, prefix: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    found = [prefix] if prefix else []
    if isinstance(node, dict):
        for key, value in node.items():
            found += paths(value, (*prefix, key))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found += paths(value, (*prefix, index))
    return found


def set_path(doc: Any, path: tuple[Any, ...], value: Any) -> None:
    for key in path[:-1]:
        doc = doc[key]
    doc[path[-1]] = value


def corpus() -> list[dict[str, Any]]:
    docs = [base(), role(READ), binding(), cases.base_service(), cases.base_route()]
    docs += [
        yaml.safe_load(text)
        for text in (
            "apiVersion: v1\nkind: List\nitems: []\n",
            "apiVersion: v1\nkind: Service\nmetadata: {name: s}\nspec: {}\n",
        )
    ]
    return docs


def test_badly_typed_fields_never_raise() -> None:
    for original in corpus():
        for path in paths(original):
            for value in WEIRD:
                doc = copy.deepcopy(original)
                set_path(doc, path, value)
                adm.check_documents(
                    [doc], namespace="default", allow_tenancy_kinds=True
                )


def test_cli_checks_a_file_and_stdin(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    good = write(tmp_path / "good.yaml", base())
    assert adm.main(["check", str(good), "--namespace", "default"]) == 0
    broken = base()
    cases.first(broken)["image"] = "x:latest"
    bad = write(tmp_path / "bad.yaml", broken)
    assert adm.main(["check", str(bad), "--namespace", "default"]) == 1
    assert "AD001 Deployment/website container website" in capsys.readouterr().err
    monkeypatch.setattr(sys, "stdin", io.StringIO(good.read_text()))
    assert adm.main(["check", "-", "--namespace", "default"]) == 0
    quota = {"apiVersion": "v1", "kind": "ResourceQuota", "metadata": {"name": "q"}}
    flags = ["check", str(write(tmp_path / "q.yaml", quota)), "--namespace", "default"]
    assert adm.main(flags) == 1
    assert adm.main([*flags, "--allow-tenancy-kinds"]) == 0


def test_cli_reports_unreadable_input_and_internal_errors_with_exit_two(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert adm.main(["check", str(tmp_path / "none.yaml"), "--namespace", "d"]) == 2
    assert capsys.readouterr().err.startswith("error: ")
    broken = tmp_path / "broken.yaml"
    broken.write_text("a: [unclosed\n", encoding="utf-8")
    assert adm.main(["check", str(broken), "--namespace", "d"]) == 2
    good = write(tmp_path / "good.yaml", base())

    def boom(*args: Any, **kwargs: Any) -> None:
        raise TypeError("unexpected shape")

    monkeypatch.setattr(adm, "check_documents", boom)
    assert adm.main(["check", str(good), "--namespace", "d"]) == 2
    assert "TypeError: unexpected shape" in capsys.readouterr().err


DUPLICATE = (
    "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: a}\nmetadata: {name: b}\n"
)
MERGED = (
    "base: &b {a: 1}\n"
    "one: {<<: *b, a: 2}\n"
    "two: *b\n"
    "three: *b\n"
    "? [1, 2]\n: x\n"
    "? [3]\n: y\n"
)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (DUPLICATE, "duplicate key 'metadata' at line 4"),
        ("a: 1\nb: {c: 1, c: 2}\n", "duplicate key 'c'"),
        ("- {x: 1, x: 2}\n", "duplicate key 'x'"),
        ("a: 1\n---\na: 1\n---\n- a\n", "every YAML document must be a mapping"),
    ],
)
def test_duplicate_keys_and_non_mappings_are_refused(text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        adm.load_documents(text)


def test_anchors_merge_keys_and_complex_keys_are_not_duplicates() -> None:
    adm._reject_duplicate_keys(MERGED)  # complex keys are skipped, not refused
    assert adm.load_documents(MERGED.split("? [1")[0])[0]["two"] == {"a": 1}
    assert adm.load_documents("1: a\n'1': b\n") == [{1: "a", "1": "b"}]


def _probe(text: str) -> set[str]:
    found = adm.check_documents(adm.load_documents(text), namespace="ns")
    return {item.rule for item in found}


def test_the_reviewer_probes_are_denied() -> None:
    head = "apiVersion: v1\nkind: Pod\nmetadata: {name: a, namespace: ns}\n"
    shared = (
        "spec:\n  securityContext: {runAsNonRoot: true, seccompProfile: "
        "{type: RuntimeDefault}}\n  containers:\n  - &c {name: c, image: r/x@"
        + DIGEST
        + ", resources: {limits: {memory: 1Mi}}, securityContext: "
        "{allowPrivilegeEscalation: false, capabilities: {drop: [ALL]}}}\n"
    )
    assert _probe(head + shared) == set()
    merged = (
        shared + "  - <<: *c\n    name: d\n    securityContext: {privileged: true}\n"
    )
    assert _probe(head + merged) == {"AD002"}
    rbac = "apiVersion: rbac.authorization.k8s.io/v1\n"
    role = rbac + "kind: Role\nmetadata: {name: r}\nrules: [{apiGroups: "
    role += "[discovery.k8s.io], resources: [endpointslices], verbs: [get]}]\n"
    binding = rbac + "kind: RoleBinding\nmetadata: {name: b}\nroleRef: "
    binding += "{apiGroup: rbac.authorization.k8s.io, kind: Role, name: r}\n"
    binding += "subjects: [{kind: Group, name: system:authenticated}]\n"
    assert _probe(role + "---\n" + binding) == {"AD007"}
    assert _probe("apiVersion: v1\nkind: Pod\nmetadata: x\nspec: 5\n") == {"AD009"}


def test_a_read_only_subpath_config_map_mount_is_admitted() -> None:
    doc = base()
    pod(doc)["volumes"].append(
        {
            "name": "config-files",
            "configMap": {
                "name": "website",
                "defaultMode": 292,
                "items": [{"key": "K", "path": "K"}],
            },
        }
    )
    container(doc)["volumeMounts"] = [
        {"name": "tmp", "mountPath": "/tmp"},
        {
            "name": "config-files",
            "mountPath": "/srv/website/site/layout/runtime-config.js",
            "subPath": "K",
            "readOnly": True,
        },
    ]
    assert rules(doc) == []


@pytest.mark.parametrize(
    ("volume", "rule"),
    [
        ({"name": "config-files", "hostPath": {"path": "/etc"}}, "AD003"),
        (
            {
                "name": "config-files",
                "projected": {"sources": [{"serviceAccountToken": {"path": "t"}}]},
            },
            "AD003",
        ),
        ({"name": "config-files", "csi": {"driver": "x"}}, "AD003"),
    ],
)
def test_the_same_mount_of_another_volume_type_is_still_refused(
    volume: dict[str, Any], rule: str
) -> None:
    doc = base()
    pod(doc)["volumes"].append(volume)
    container(doc)["volumeMounts"] = [
        {
            "name": "config-files",
            "mountPath": "/srv/x",
            "subPath": "K",
            "readOnly": True,
        }
    ]
    assert rules(doc) == [rule]


def test_a_privileged_pod_with_the_config_mount_is_still_refused() -> None:
    doc = base()
    pod(doc)["volumes"].append(
        {"name": "config-files", "configMap": {"name": "website"}}
    )
    container(doc)["volumeMounts"] = [
        {"name": "config-files", "mountPath": "/srv/x", "subPath": "K"}
    ]
    container(doc)["securityContext"]["privileged"] = True
    assert rules(doc) == ["AD002"]


GUARD = {"group": "traefik.io", "kind": "Middleware", "name": "shadow-guard"}


@pytest.mark.parametrize("name", ["shadow-guard", "synthetic-guard"])
def test_the_guards_of_the_shadow_canary_are_admitted(name: str) -> None:
    doc = cases.base_route()
    guard = {"type": "ExtensionRef", "extensionRef": {**GUARD, "name": name}}
    doc["spec"]["rules"][0]["filters"] = [guard]
    assert rules(doc) == []


@pytest.mark.parametrize(
    "item",
    [
        {"type": "ExtensionRef", "extensionRef": {**GUARD, "name": "other"}},
        {"type": "ExtensionRef", "extensionRef": {**GUARD, "name": ["a"]}},
        {"type": "ExtensionRef", "extensionRef": {**GUARD, "kind": "IngressRoute"}},
        {"type": "ExtensionRef", "extensionRef": {**GUARD, "group": "x.io"}},
        {"type": "ExtensionRef", "extensionRef": {**GUARD, "namespace": "edge"}},
        {"type": "ExtensionRef", "extensionRef": GUARD, "x": 1},
        {"type": "RequestMirror", "extensionRef": GUARD},
    ],
)
def test_no_other_extension_of_a_route_is_admitted(item: dict[str, Any]) -> None:
    doc = cases.base_route()
    doc["spec"]["rules"][0]["filters"] = [item]
    assert rules(doc) == ["AD010"]
