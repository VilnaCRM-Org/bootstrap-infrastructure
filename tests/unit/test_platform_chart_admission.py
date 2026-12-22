"""Rules AD001-AD008 of the offline chart admission checker (S7.11)."""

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
FIXTURES = ROOT / "tests/fixtures/chart-admission"
DIGEST = "sha256:" + "b" * 64


def base() -> dict[str, Any]:
    return yaml.safe_load((FIXTURES / "pass/plain-deployment.yaml").read_text())


def pod(doc: dict[str, Any]) -> dict[str, Any]:
    return doc["spec"]["template"]["spec"]


def rules(*docs: dict[str, Any], tenancy: bool = False) -> list[str]:
    found = adm.check_documents(docs, namespace="default", allow_tenancy_kinds=tenancy)
    return sorted({item.rule for item in found})


def test_the_pass_fixture_is_admitted() -> None:
    assert rules(base()) == []


def test_every_fail_fixture_is_denied_by_its_expected_rule() -> None:
    assert adm.check_fail_fixtures(FIXTURES / "fail", namespace="default") == []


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
    pod(doc)["containers"][0]["image"] = image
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
    pod(doc)["containers"][0]["image"] = image
    assert rules(doc) == []


def test_init_containers_are_checked_too() -> None:
    doc = base()
    init = copy.deepcopy(pod(doc)["containers"][0])
    init["image"] = "x:latest"
    pod(doc)["initContainers"] = [init]
    found = adm.check_documents([doc], namespace="default")
    assert [item.rule for item in found] == ["AD001"]
    assert "container website" in found[0].target


def test_container_level_settings_replace_the_pod_level_ones() -> None:
    doc = base()
    context = pod(doc)["containers"][0]["securityContext"]
    context["runAsNonRoot"] = True
    context["seccompProfile"] = {"type": "Localhost"}
    del pod(doc)["securityContext"]
    assert rules(doc) == []


def test_cronjob_and_pod_workloads_are_found() -> None:
    deployment = base()
    cron = {
        "apiVersion": "batch/v1",
        "kind": "CronJob",
        "metadata": {"name": "c"},
        "spec": {"jobTemplate": {"spec": {"template": deployment["spec"]["template"]}}},
    }
    single = {"kind": "Pod", "metadata": {"name": "p"}, "spec": pod(deployment)}
    assert rules(cron, single) == []
    pod(deployment)["containers"][0]["image"] = "x"
    cron["spec"]["jobTemplate"]["spec"]["template"] = deployment["spec"]["template"]
    single["spec"] = pod(deployment)
    assert rules(cron) == ["AD001"] and rules(single) == ["AD001"]


@pytest.mark.parametrize(
    "spec",
    [None, {}, {"template": "x"}, {"template": {}}],
)
def test_documents_without_a_pod_spec_have_no_workload_findings(
    spec: dict[str, Any] | None,
) -> None:
    doc = {"kind": "Service", "metadata": {"name": "s"}, "spec": spec}
    assert rules(doc) == []


def test_documents_without_metadata_are_labelled_with_question_marks() -> None:
    found = adm.check_documents([{"kind": "ClusterRole"}], namespace="default")
    assert found[0].render() == "AD005 ClusterRole/?: kind ClusterRole is not admitted"
    assert adm.check_documents([{}], namespace="default") == []


def test_volume_without_a_name_is_still_checked() -> None:
    doc = base()
    pod(doc)["volumes"] = [{"hostPath": {"path": "/"}}]
    found = adm.check_documents([doc], namespace="default")
    assert "volume ? uses hostPath" in found[0].message


def test_tenancy_kinds_follow_the_switch_and_ignore_the_namespace() -> None:
    quota = {"kind": "ResourceQuota", "metadata": {"name": "q", "namespace": "x"}}
    assert rules(quota) == ["AD005"]
    assert rules(quota, tenancy=True) == []


def test_other_namespaces_are_denied_for_namespaced_kinds() -> None:
    service = {"kind": "Service", "metadata": {"name": "s", "namespace": "other"}}
    assert rules(service) == ["AD006"]
    service["metadata"]["namespace"] = "default"
    assert rules(service) == []


def test_read_only_endpointslice_role_is_admitted() -> None:
    role = {
        "kind": "Role",
        "metadata": {"name": "r", "namespace": "default"},
        "rules": [
            {
                "apiGroups": ["discovery.k8s.io"],
                "resources": ["endpointslices"],
                "verbs": ["get", "list", "watch"],
            }
        ],
    }
    assert rules(role) == []
    del role["rules"]
    assert rules(role) == []


@pytest.mark.parametrize(
    ("rule", "message"),
    [
        ({"apiGroups": [""], "resources": ["pods"], "verbs": ["*"]}, "wildcard"),
        ({"resources": ["rolebindings"], "verbs": ["create"]}, "rolebindings"),
    ],
)
def test_wildcard_and_protected_rbac_rules_are_denied(
    rule: dict[str, Any], message: str
) -> None:
    role = {"kind": "Role", "metadata": {"name": "r"}, "rules": [rule]}
    found = adm.check_documents([role], namespace="default")
    assert [item.rule for item in found] == ["AD007"]
    assert message in found[0].message


def test_service_priority_classes_are_admitted() -> None:
    doc = base()
    pod(doc)["priorityClassName"] = "vilna-test"
    assert rules(doc) == []


def test_load_documents_skips_empty_documents_and_rejects_non_mappings() -> None:
    assert adm.load_documents("---\n---\nkind: A\n---\n") == [{"kind": "A"}]
    with pytest.raises(ValueError, match="mapping"):
        adm.load_documents("- a\n")


def test_fail_fixture_header_and_expectation_are_enforced(tmp_path: Path) -> None:
    (tmp_path / "a.yaml").write_text("kind: A\n", encoding="utf-8")
    (tmp_path / "b.yaml").write_text("", encoding="utf-8")
    (tmp_path / "c.yaml").write_text(
        "# expect-deny: AD005\nkind: A\n", encoding="utf-8"
    )
    found = adm.check_fail_fixtures(tmp_path, namespace="default")
    assert [(item.rule, item.target) for item in found] == [
        ("AD000", "a.yaml"),
        ("AD000", "b.yaml"),
        ("AD000", "c.yaml"),
    ]
    assert "line 1 must be" in found[0].message
    assert "got no denial" in found[2].message


def test_cli_checks_a_file_stdin_and_fixtures(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    good = FIXTURES / "pass/plain-deployment.yaml"
    assert adm.main(["check", str(good), "--namespace", "default"]) == 0
    bad = FIXTURES / "fail/latest-tag.yaml"
    assert adm.main(["check", str(bad), "--namespace", "default"]) == 1
    assert "AD001 Deployment/website container website" in capsys.readouterr().err
    monkeypatch.setattr(sys, "stdin", io.StringIO(good.read_text()))
    assert adm.main(["check", "-", "--namespace", "default"]) == 0
    quota = tmp_path / "q.yaml"
    quota.write_text("kind: ResourceQuota\nmetadata:\n  name: q\n", encoding="utf-8")
    flags = ["check", str(quota), "--namespace", "default"]
    assert adm.main(flags) == 1
    assert adm.main([*flags, "--allow-tenancy-kinds"]) == 0
    assert adm.main(["fixtures", str(FIXTURES / "fail")]) == 0


def test_cli_reports_unreadable_input_with_exit_two(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert adm.main(["check", str(tmp_path / "none.yaml"), "--namespace", "d"]) == 2
    assert capsys.readouterr().err.startswith("error: ")
    broken = tmp_path / "broken.yaml"
    broken.write_text("a: [unclosed\n", encoding="utf-8")
    assert adm.main(["check", str(broken), "--namespace", "d"]) == 2
