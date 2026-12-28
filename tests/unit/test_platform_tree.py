"""Offline rules, vendor and CLI of scripts/platform_tree.py (T1-T3, T12, T13)."""

from __future__ import annotations

import datetime
import hashlib
import http.client
import importlib
import io
import os
import re
import shutil
import subprocess  # nosec B404
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_platform_tree_support import (
    CHART_BYTES,
    PINS,
    ROOT,
    add_tenancy,
    load,
    make_tree,
    pt,
    rules,
    write,
)

ADDON = "platform/addons/argocd"
ADDON_PROJECT_FILE = "platform/projects/addon-argocd.yaml"
REPO_URL = "https://argoproj.github.io/argo-helm"


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    return make_tree(tmp_path / "repo")


def edit(root: Path, rel: str, change: Any) -> None:
    data = load(root, rel)
    change(data)
    write(root, rel, data)


def findings(root: Path, rule: str) -> list[str]:
    return [item.render() for item in pt.run_check(root) if item.rule == rule]


# ------------------------------------------------------------------ T1, base


def test_t1_repository_tree_passes() -> None:
    assert pt.run_check(ROOT) == []


def test_synthetic_tree_passes(tree: Path) -> None:
    assert rules(tree) == []


def test_finding_render() -> None:
    item = pt.Finding("PT001", "a.yaml", "x.y", "broken")
    assert item.render() == "PT001 a.yaml x.y: broken"


def test_module_import_is_stdlib_only() -> None:
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); import platform_tree; "
        "assert 'yaml' not in sys.modules"
    )
    script_dir = str(ROOT / "scripts")
    result = subprocess.run(  # nosec B603
        [sys.executable, "-I", "-S", "-c", code, script_dir],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


# ------------------------------------------------------------- PT001, PT002


def test_t3_addon_dir_with_values_but_no_pin(tree: Path) -> None:
    for env in ("", "-local", "-test", "-prod"):
        write(tree, f"platform/addons/extra/values{env}.yaml", "{}\n")
    found = findings(tree, "PT001")
    assert any("platform/addons/extra : add-on dir has no pin" in f for f in found)
    assert any("has no AppProject addon-extra" in f for f in found)


def test_pt001_pin_path_outside_repo(tree: Path) -> None:
    def change(data: Any) -> None:
        data["addons"]["argocd"]["chart"]["path"] = "../outside/argocd"

    edit(tree, "platform/versions.yaml", change)
    assert findings(tree, "PT001") == [
        "PT001 platform/versions.yaml addons.argocd.chart.path: "
        "pin path must be platform/addons/argocd"
    ]


def test_pt001_missing_pin_skips_chart_and_values_rules(tree: Path) -> None:
    edit(tree, "platform/versions.yaml", lambda data: data["addons"].clear())
    assert rules(tree) == ["PT001"]


def test_pt001_project_without_dir_and_unlisted_project(tree: Path) -> None:
    ghost = load(tree, "platform/projects/addon-argocd.yaml")
    ghost["metadata"]["name"] = "addon-ghost"
    ghost["spec"]["destinations"] = [{"server": "x", "namespace": "ghost"}]
    write(tree, "platform/projects/addon-ghost.yaml", ghost)
    edit(
        tree,
        "platform/projects/kustomization.yaml",
        lambda data: data["resources"].append("addon-ghost.yaml"),
    )
    assert findings(tree, "PT001") == [
        "PT001 platform/projects/addon-ghost.yaml metadata.name: "
        "project addon-ghost has no add-on dir"
    ]
    edit(
        tree,
        "platform/projects/kustomization.yaml",
        lambda data: data.update(resources=["platform-root.yaml"]),
    )
    assert any("has no AppProject addon-argocd" in f for f in findings(tree, "PT001"))


def test_pt002_pin_without_dir(tree: Path) -> None:
    edit(
        tree,
        "platform/versions.yaml",
        lambda data: data["addons"].update(ghost={"chart": {}}),
    )
    assert findings(tree, "PT002") == [
        "PT002 platform/versions.yaml addons.ghost: "
        "pin has no add-on dir platform/addons/ghost"
    ]


def test_no_addons_dir_reports_pins_only(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "repo")
    for path in sorted((root / ADDON).rglob("*"), reverse=True):
        path.rmdir() if path.is_dir() else path.unlink()
    (root / ADDON).rmdir()
    (root / "platform/addons").rmdir()
    assert "PT002" in rules(root)


# ---------------------------------------------------------- PT003, PT004, T12


def test_pt003_dependency_differs_from_pin(tree: Path) -> None:
    edit(
        tree,
        f"{ADDON}/Chart.yaml",
        lambda data: data["dependencies"][0].update(version="10.20.1"),
    )
    assert findings(tree, "PT003") == [
        f"PT003 {ADDON}/Chart.yaml dependencies[0]: "
        "dependency argo-cd 10.20.1 differs from pin argo-cd 10.20.2"
    ]


@pytest.mark.parametrize("deps", [None, [], ["argo-cd"], [{}, {}]])
def test_pt003_dependency_shape(tree: Path, deps: Any) -> None:
    edit(tree, f"{ADDON}/Chart.yaml", lambda data: data.update(dependencies=deps))
    assert findings(tree, "PT003") == [
        f"PT003 {ADDON}/Chart.yaml dependencies: expected exactly one dependency"
    ]


def test_pt003_repository_must_be_https(tree: Path) -> None:
    edit(
        tree,
        f"{ADDON}/Chart.yaml",
        lambda data: data["dependencies"][0].update(repository="http://x"),
    )
    assert findings(tree, "PT003") == [
        f"PT003 {ADDON}/Chart.yaml dependencies[0].repository: "
        "repository must be an https chart repository"
    ]


def test_pt004_missing_and_extra_tgz(tree: Path) -> None:
    (tree / ADDON / "charts/argo-cd-10.20.2.tgz").rename(
        tree / ADDON / "charts/argo-cd-10.20.1.tgz"
    )
    assert findings(tree, "PT004") == [
        f"PT004 {ADDON}/charts/argo-cd-10.20.1.tgz : "
        "unexpected file; only argo-cd-10.20.2.tgz",
        f"PT004 {ADDON}/charts/argo-cd-10.20.2.tgz : vendored chart is missing",
    ]


def test_pt004_no_charts_dir(tree: Path) -> None:
    (tree / ADDON / "charts/argo-cd-10.20.2.tgz").unlink()
    (tree / ADDON / "charts").rmdir()
    assert findings(tree, "PT004") == [
        f"PT004 {ADDON}/charts/argo-cd-10.20.2.tgz : vendored chart is missing"
    ]


@pytest.mark.parametrize("annotation", [None, "ABC", 7])
def test_pt004_annotation_malformed(tree: Path, annotation: Any) -> None:
    def change(data: Any) -> None:
        data["annotations"] = {"vilnacrm.io/upstream-sha256": annotation}

    edit(tree, f"{ADDON}/Chart.yaml", change)
    assert [f.split(":")[0] for f in findings(tree, "PT004")] == [
        f"PT004 {ADDON}/Chart.yaml annotations.vilnacrm.io/upstream-sha256"
    ]


def test_t3_empty_tgz(tree: Path) -> None:
    write(tree, f"{ADDON}/charts/argo-cd-10.20.2.tgz", b"")
    assert findings(tree, "PT004") == [
        f"PT004 {ADDON}/charts/argo-cd-10.20.2.tgz : vendored chart is empty"
    ]


def test_pt004_sha_mismatch(tree: Path) -> None:
    write(tree, f"{ADDON}/charts/argo-cd-10.20.2.tgz", b"tampered")
    found = findings(tree, "PT004")
    assert len(found) == 1 and "differs from the annotation" in found[0]


# ------------------------------------------------------------------- PT005


def test_pt005_missing_values_file(tree: Path) -> None:
    (tree / ADDON / "values-prod.yaml").unlink()
    assert findings(tree, "PT005") == [
        f"PT005 {ADDON}/values-prod.yaml : values file is missing"
    ]


def test_pt005_missing_base_values_skips_pt009(tree: Path) -> None:
    (tree / ADDON / "values.yaml").unlink()
    assert set(rules(tree)) == {"PT005", "PT010"}


def test_empty_values_file_is_allowed(tree: Path) -> None:
    write(tree, f"{ADDON}/values-local.yaml", "# nothing to override\n")
    assert rules(tree) == []


# ------------------------------------------------------------------- PT006


def test_pt006_missing_root_application_and_overlay(tree: Path) -> None:
    (tree / "platform/root/test.yaml").unlink()
    (tree / "platform/root/prod/kustomization.yaml").unlink()
    assert findings(tree, "PT006") == [
        "PT006 platform/root/test.yaml : root Application for test is missing",
        "PT006 platform/root/prod/kustomization.yaml : root overlay for prod "
        "is missing",
    ]


def test_pt006_root_application_fields(tree: Path) -> None:
    def change(data: Any) -> None:
        data["spec"]["project"] = "addon-argocd"
        data["spec"]["source"]["path"] = "platform/root/prod"
        data["spec"]["syncPolicy"] = {"automated": {"prune": True}}

    edit(tree, "platform/root/test.yaml", change)
    assert findings(tree, "PT006") == [
        "PT006 platform/root/test.yaml spec.project: must be platform-root",
        "PT006 platform/root/test.yaml spec.source.path: must be platform/root/test",
        "PT006 platform/root/test.yaml spec.syncPolicy.automated: "
        "automated sync must prune and self-heal",
    ]


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d["spec"]["source"].update(
            kustomize={"patches": [{"patch": "x", "target": {"kind": "AppProject"}}]}
        ),
        lambda d: d["spec"]["source"].update(kustomize={"components": ["../x"]}),
        lambda d: d["spec"].update(sources=[d["spec"]["source"]]),
        lambda d: d["spec"].pop("source"),
        lambda d: d["spec"]["destination"].update(server="https://evil:6443"),
        lambda d: d["spec"]["destination"].update(name="other"),
        lambda d: d["spec"]["source"].update(directory={"recurse": True}),
        lambda d: d["spec"]["source"].update(repoURL="https://example.com/x.git"),
        lambda d: d["spec"]["source"].update(targetRevision="dev"),
        lambda d: d["metadata"].update(labels={"a": "b"}),
        lambda d: d["metadata"].update(annotations={"a": "b"}),
        lambda d: d.update(status={}),
        lambda d: d.update(apiVersion="argoproj.io/v1"),
        lambda d: d["spec"]["syncPolicy"].update(syncOptions=["Replace=true"]),
        lambda d: d["spec"]["syncPolicy"].pop("syncOptions"),
        lambda d: d["spec"]["syncPolicy"].update(retry={"limit": 1}),
        lambda d: d["spec"].update(ignoreDifferences=[]),
    ],
)
def test_pt006_root_application_shape_is_pinned(tree: Path, change: Any) -> None:
    edit(tree, "platform/root/test.yaml", change)
    assert findings(tree, "PT006")


def test_pt006_invalid_root_application_is_pt010(tree: Path) -> None:
    write(tree, "platform/root/local.yaml", "kind: [unclosed\n")
    assert set(rules(tree)) == {"PT010"}


def test_pt006_overlay_resources(tree: Path) -> None:
    edit(
        tree,
        "platform/root/local/kustomization.yaml",
        lambda data: data.update(resources=None),
    )
    assert len(findings(tree, "PT006")) == 2


def overlay_patch_cases() -> list[Any]:
    good = {"group": "argoproj.io", "kind": "ApplicationSet", "name": "addons"}
    other_env = [
        {
            "op": "replace",
            "path": "/spec/template/spec/source/helm/valueFiles/1",
            "value": "values-prod.yaml",
        }
    ]
    return [
        "text",
        {"target": {"kind": "Application"}, "patch": "[]"},
        {"target": good, "patch": "- op: [unclosed"},
        {"target": good, "patch": "- {op: add, path: /x}"},
        {"target": good, "patch": yaml.safe_dump(other_env)},
        {"target": good},
    ]


@pytest.mark.parametrize("patch", overlay_patch_cases())
def test_pt006_overlay_patch(tree: Path, patch: Any) -> None:
    rel = "platform/root/local/kustomization.yaml"
    others = load(tree, rel)["patches"][1:]
    edit(tree, rel, lambda data: data.update(patches=[patch, *others]))
    found = findings(tree, "PT006")
    assert len(found) == 1
    assert found[0].startswith(
        f"PT006 {rel} patches[0]: must patch ApplicationSet addons for local with "
    )


@pytest.mark.parametrize("patches", [None, [], ["one"], ["a", "b", "c", "d"]])
def test_pt006_overlay_needs_every_patch(tree: Path, patches: Any) -> None:
    rel = "platform/root/local/kustomization.yaml"
    edit(tree, rel, lambda data: data.update(patches=patches))
    assert findings(tree, "PT006") == [
        f"PT006 {rel} patches: must patch exactly the ApplicationSets addons, "
        "services and services-kafka"
    ]


@pytest.mark.parametrize("index", [1, 2])
@pytest.mark.parametrize("env", ["test", "prod"])
def test_pt006_services_must_follow_their_own_environment(
    tree: Path, env: str, index: int
) -> None:
    rel = f"platform/root/{env}/kustomization.yaml"
    other = "prod" if env == "test" else "test"
    swapped = yaml.safe_dump(pt.services_overlay_ops(other))
    edit(tree, rel, lambda data: data["patches"][index].update(patch=swapped))
    found = findings(tree, "PT006")
    assert len(found) == 1 and f"patches[{index}]" in found[0]
    revision = pt.services_overlay_ops(env)[1]["value"]["revision"]
    branch = {"test": "main", "prod": "deploy/prod"}[env]
    assert revision == f"refs/heads/{branch}"


def test_a_short_name_that_a_tag_may_share_is_refused(tree: Path) -> None:
    assert pt.REVISION == "refs/heads/main"
    for rel in ("platform/root/prod.yaml", "platform/applicationsets/services.yaml"):
        path = tree / rel
        text = path.read_text(encoding="utf-8")
        assert text.count("refs/heads/main") == 1
        path.write_text(text.replace("refs/heads/main", "main"), encoding="utf-8")
    found = " ".join(findings(tree, "PT007") + findings(tree, "PT011"))
    assert "platform/root/prod.yaml spec.source.targetRevision" in found


def test_pt006_invalid_overlay_is_pt010(tree: Path) -> None:
    write(tree, "platform/root/prod/kustomization.yaml", "- a list\n")
    assert set(rules(tree)) == {"PT010"}


# ------------------------------------------------------------------- PT007


def test_pt007_repo_url_revision_and_source_repos(tree: Path) -> None:
    def change(data: Any) -> None:
        data["spec"]["source"]["repoURL"] = "https://example.com/fork.git"
        data["spec"]["source"]["targetRevision"] = "feature"

    edit(tree, "platform/root/prod.yaml", change)
    edit(
        tree,
        "platform/projects/platform-root.yaml",
        lambda data: data["spec"].update(sourceRepos=["https://example.com/x.git"]),
    )
    assert findings(tree, "PT007") == [
        "PT007 platform/projects/platform-root.yaml spec.sourceRepos: "
        f"sourceRepos must be [{pt.CANONICAL_REPO}]",
        f"PT007 platform/root/prod.yaml spec.source.repoURL: repoURL must be "
        f"{pt.CANONICAL_REPO}",
        "PT007 platform/root/prod.yaml spec.source.targetRevision: "
        "revision must be refs/heads/main",
    ]


def test_pt007_generator_revision(tree: Path) -> None:
    edit(
        tree,
        "platform/applicationsets/addons.yaml",
        lambda data: data["spec"]["generators"][0]["git"].update(revision="dev"),
    )
    assert len(findings(tree, "PT007")) == 1


def test_manifest_files_skip_absent_dirs(tree: Path) -> None:
    for path in (tree / "platform/applicationsets").iterdir():
        path.unlink()
    (tree / "platform/applicationsets").rmdir()
    assert "platform/applicationsets/addons.yaml" not in pt._manifest_files(tree)


# -------------------------------------------------------------- PT008, T13


def test_pt008_wildcards(tree: Path) -> None:
    edit(
        tree,
        "platform/projects/addon-argocd.yaml",
        lambda data: data["spec"].update(
            destinations=[{"server": "*", "namespace": "argocd"}]
        ),
    )
    assert findings(tree, "PT008")[0] == (
        "PT008 platform/projects/addon-argocd.yaml spec.destinations[0].server: "
        "wildcards are not allowed"
    )


def test_t13_addon_project_without_argoproj_blacklist(tree: Path) -> None:
    edit(
        tree,
        "platform/projects/addon-argocd.yaml",
        lambda data: data["spec"].update(
            namespaceResourceBlacklist=[
                {"group": "argoproj.io", "kind": "Application"},
                "not-a-mapping",
            ]
        ),
    )
    assert findings(tree, "PT008") == [
        "PT008 platform/projects/addon-argocd.yaml spec.namespaceResourceBlacklist: "
        "must blacklist argoproj.io AppProject, ApplicationSet"
    ]


def test_pt008_other_addon_project_may_not_target_argocd(tree: Path) -> None:
    for env in ("", "-local", "-test", "-prod"):
        write(tree, f"platform/addons/other/values{env}.yaml", "{}\n")
    edit(
        tree,
        "platform/versions.yaml",
        lambda data: data["addons"].update(
            other={"chart": {"path": "platform/addons/other"}}
        ),
    )
    other = load(tree, "platform/projects/addon-argocd.yaml")
    other["metadata"]["name"] = "addon-other"
    other["spec"]["destinations"] = [{"namespace": "argocd"}, "bad"]
    other["spec"]["clusterResourceWhitelist"] = []
    write(tree, "platform/projects/addon-other.yaml", other)
    edit(
        tree,
        "platform/projects/kustomization.yaml",
        lambda data: data["resources"].append("addon-other.yaml"),
    )
    assert findings(tree, "PT008") == [
        "PT008 platform/projects/addon-other.yaml spec.destinations: destinations "
        "must be exactly [{'server': 'https://kubernetes.default.svc', "
        "'namespace': 'other'}]"
    ]


def test_pt008_addon_project_without_destinations(tree: Path) -> None:
    edit(
        tree,
        "platform/projects/addon-argocd.yaml",
        lambda data: data["spec"].pop("destinations"),
    )
    assert len(findings(tree, "PT008")) == 1


@pytest.mark.parametrize(
    "destination",
    [
        {"server": "https://kubernetes.default.svc", "namespace": "kube-system"},
        {"server": "https://kubernetes.default.svc", "namespace": "argoc?"},
        {"server": "https://evil:6443", "namespace": "argocd"},
        {
            "server": "https://kubernetes.default.svc",
            "namespace": "argocd",
            "name": "x",
        },
    ],
)
def test_pt008_addon_destinations_are_exact(tree: Path, destination: Any) -> None:
    edit(
        tree,
        "platform/projects/addon-argocd.yaml",
        lambda data: data["spec"].update(destinations=[destination]),
    )
    assert any("destinations must be exactly" in f for f in findings(tree, "PT008"))


def test_pt008_extra_destination_namespace_needs_the_constant(tree: Path) -> None:
    extra = {"server": pt.IN_CLUSTER, "namespace": "more"}
    edit(
        tree,
        "platform/projects/addon-argocd.yaml",
        lambda data: data["spec"]["destinations"].append(extra),
    )
    assert len(findings(tree, "PT008")) == 1
    pt.ADDON_EXTRA_NAMESPACES["argocd"] = ("more",)
    try:
        assert findings(tree, "PT008") == []
    finally:
        del pt.ADDON_EXTRA_NAMESPACES["argocd"]


@pytest.mark.parametrize("char", list("*?[]{}!"))
def test_pt008_glob_characters_are_rejected_everywhere(tree: Path, char: str) -> None:
    edit(
        tree,
        "platform/projects/addon-argocd.yaml",
        lambda data: data["spec"].update(
            sourceNamespaces=[f"a{char}b"], description=f"fine {char}"
        ),
    )
    assert [f.split()[2].rstrip(":") for f in findings(tree, "PT008")] == [
        "spec.sourceNamespaces[0]"
    ]


def test_pt008_missing_group_means_the_core_group(tree: Path) -> None:
    edit(
        tree,
        "platform/projects/addon-argocd.yaml",
        lambda data: data["spec"].update(
            namespaceResourceWhitelist=[{"kind": "Namespace"}]
        ),
    )
    assert any("Namespace is not allowed" in f for f in findings(tree, "PT008"))


def test_pt008_root_project_limits(tree: Path) -> None:
    def change(data: Any) -> None:
        data["spec"]["clusterResourceWhitelist"] = [{"group": "", "kind": "Namespace"}]
        data["spec"]["namespaceResourceWhitelist"].append(
            {"group": "", "kind": "ConfigMap"}
        )

    edit(tree, "platform/projects/platform-root.yaml", change)
    assert len(findings(tree, "PT008")) == 3


def test_pt008_root_project_whitelist_missing(tree: Path) -> None:
    edit(
        tree,
        "platform/projects/platform-root.yaml",
        lambda data: data["spec"].pop("namespaceResourceWhitelist"),
    )
    assert len(findings(tree, "PT008")) == 1


def test_pt008_root_project_missing_and_unknown_project_name(tree: Path) -> None:
    edit(
        tree,
        "platform/projects/platform-root.yaml",
        lambda data: data["metadata"].update(name="default"),
    )
    assert findings(tree, "PT008") == [
        "PT008 platform/projects/platform-root.yaml metadata.name: "
        "project default must be platform-root, addon-<dir>, platform-tenancy or "
        "a catalog tenant project",
        "PT008 platform/projects : AppProject platform-root is missing",
    ]


def add_other_project(tree: Path, change: Any) -> None:
    for env in ("", "-local", "-test", "-prod"):
        write(tree, f"platform/addons/other/values{env}.yaml", "{}\n")
    edit(
        tree,
        "platform/versions.yaml",
        lambda data: data["addons"].update(
            other={"chart": {"path": "platform/addons/other"}}
        ),
    )
    other = load(tree, "platform/projects/addon-argocd.yaml")
    other["metadata"]["name"] = "addon-other"
    other["spec"]["clusterResourceWhitelist"] = []
    other["spec"]["destinations"] = [{**pt.ROOT_DESTINATIONS[0], "namespace": "other"}]
    change(other)
    write(tree, "platform/projects/addon-other.yaml", other)
    edit(
        tree,
        "platform/projects/kustomization.yaml",
        lambda data: data["resources"].append("addon-other.yaml"),
    )


def test_pt008_cluster_kinds_follow_the_per_addon_allowlist(tree: Path) -> None:
    role = {"group": "rbac.authorization.k8s.io", "kind": "ClusterRole"}
    add_other_project(
        tree, lambda data: data["spec"].update(clusterResourceWhitelist=[role, "bad"])
    )
    assert findings(tree, "PT008") == [
        "PT008 platform/projects/addon-other.yaml spec.clusterResourceWhitelist: "
        "cluster-scoped kinds rbac.authorization.k8s.io/ClusterRole are not in "
        "the addon-other allowlist"
    ]
    pt.ADDON_CLUSTER_KINDS["other"] = frozenset({tuple(role.values())})
    try:
        assert findings(tree, "PT008") == []
    finally:
        del pt.ADDON_CLUSTER_KINDS["other"]


def test_pt008_argocd_project_may_not_widen_beyond_its_allowlist(tree: Path) -> None:
    edit(
        tree,
        "platform/projects/addon-argocd.yaml",
        lambda data: data["spec"]["clusterResourceWhitelist"].append(
            {
                "group": "admissionregistration.k8s.io",
                "kind": "MutatingWebhookConfiguration",
            }
        ),
    )
    assert len(findings(tree, "PT008")) == 1


@pytest.mark.parametrize(
    "key", ["clusterResourceWhitelist", "namespaceResourceWhitelist"]
)
def test_pt008_namespace_kind_is_never_allowed(tree: Path, key: str) -> None:
    edit(
        tree,
        "platform/projects/addon-argocd.yaml",
        lambda data: data["spec"].update({key: [{"group": "", "kind": "Namespace"}]}),
    )
    assert any("Namespace is not allowed" in item for item in findings(tree, "PT008"))
    assert all(
        kind != ("", "Namespace")
        for kinds in pt.ADDON_CLUSTER_KINDS.values()
        for kind in kinds
    )


def test_pt008_root_destinations_are_exact(tree: Path) -> None:
    other = {"server": "https://kubernetes.default.svc", "namespace": "kube-system"}
    for destinations in ([other], [pt.ROOT_DESTINATIONS[0], other], None):

        def change(data: Any, value: Any = destinations) -> None:
            data["spec"].update(destinations=value)

        edit(tree, "platform/projects/platform-root.yaml", change)
        assert len(findings(tree, "PT008")) == 1, destinations


def test_pt008_duplicate_project_names(tree: Path) -> None:
    write(tree, "platform/projects/dup.yaml", load(tree, ADDON_PROJECT_FILE))
    edit(
        tree,
        "platform/projects/kustomization.yaml",
        lambda d: d["resources"].append("dup.yaml"),
    )
    assert findings(tree, "PT008") == [
        "PT008 platform/projects/dup.yaml metadata.name: "
        "duplicate AppProject addon-argocd"
    ]


# ------------------------------------------------------------------- PT011


def edit_appset(tree: Path, change: Any) -> None:
    edit(tree, "platform/applicationsets/addons.yaml", change)


def test_pt011_valid_appset_passes(tree: Path) -> None:
    assert findings(tree, "PT011") == []


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d["spec"]["template"]["spec"].update(project="default"),
        lambda d: d["spec"]["template"]["spec"].pop("project"),
        lambda d: d["spec"].pop("syncPolicy"),
        lambda d: d["spec"]["syncPolicy"].update(preserveResourcesOnDeletion=False),
        lambda d: d["spec"].update(templatePatch="spec: {project: default}"),
        lambda d: d["spec"].update(generators=[]),
        lambda d: d["spec"].update(generators=d["spec"]["generators"] * 2),
        lambda d: d["spec"].update(generators=[{"list": {"elements": []}}]),
        lambda d: d["spec"].update(generators=[{"git": {}, "list": {}}]),
        lambda d: d["spec"]["generators"][0]["git"].update(
            directories=[{"path": "platform/*"}]
        ),
        lambda d: d["spec"]["generators"][0]["git"].update(
            directories=[{"path": "platform/addons/*"}, {"path": "x"}]
        ),
        lambda d: d["spec"]["generators"][0]["git"].update(files=[{"path": "x"}]),
        lambda d: d["spec"]["generators"][0]["git"].update(
            template={"spec": {"project": "default"}}
        ),
        lambda d: d["spec"]["generators"][0].update(git="bad"),
        lambda d: d["metadata"].update(name="other"),
        lambda d: d["spec"]["template"]["spec"].pop("destination"),
        lambda d: d["spec"]["template"]["spec"]["destination"].update(
            namespace="kube-system"
        ),
        lambda d: d["spec"]["template"]["spec"]["destination"].update(
            server="https://evil:6443"
        ),
        lambda d: d["spec"]["template"]["spec"]["source"].update(path="platform"),
        lambda d: d["spec"]["template"]["spec"]["source"].pop("repoURL"),
        lambda d: d["spec"]["template"]["spec"].update(sources=[]),
        lambda d: d["spec"]["template"]["spec"]["source"]["helm"]["valueFiles"].append(
            "evil.yaml"
        ),
        lambda d: d["spec"]["template"]["spec"]["source"]["helm"].update(values="x: 1"),
        lambda d: d["spec"]["template"]["spec"]["source"]["helm"].update(
            valuesObject={"x": 1}
        ),
        lambda d: d["spec"]["template"]["spec"]["source"]["helm"].update(
            parameters=[{"name": "x", "value": "1"}]
        ),
        lambda d: d["spec"]["template"]["spec"]["source"]["helm"].update(
            fileParameters=[{"name": "x", "path": "y"}]
        ),
        lambda d: d["spec"]["template"]["spec"]["source"]["helm"].update(
            releaseName="x"
        ),
        lambda d: d["spec"]["template"]["spec"]["source"].update(targetRevision="dev"),
        lambda d: d["spec"]["template"]["spec"]["source"].update(
            kustomize={"patches": []}
        ),
        lambda d: d["spec"]["template"]["metadata"].update(name="root"),
        lambda d: d["spec"]["template"]["metadata"].update(namespace="kube-system"),
        lambda d: d["spec"]["template"]["metadata"].update(labels={"a": "b"}),
        lambda d: d["spec"]["template"]["spec"]["syncPolicy"].update(
            syncOptions=["Replace=true"]
        ),
        lambda d: d["spec"]["template"]["spec"]["syncPolicy"].update(retry={}),
        lambda d: d["spec"]["template"]["spec"].pop("syncPolicy"),
        lambda d: d["spec"]["template"]["spec"].update(ignoreDifferences=[]),
        lambda d: d["spec"]["template"].update(extra={}),
        lambda d: d["spec"].update(goTemplate=False),
        lambda d: d["spec"].update(goTemplateOptions=[]),
        lambda d: d["spec"].update(strategy={"type": "RollingSync"}),
        lambda d: d["spec"]["syncPolicy"].update(applicationsSync="sync"),
    ],
)
def test_pt011_appset_shape(tree: Path, change: Any) -> None:
    edit_appset(tree, change)
    assert findings(tree, "PT011")


@pytest.mark.parametrize("key", ["repoURL", "revision"])
def test_pt011_generator_needs_every_git_key(tree: Path, key: str) -> None:
    edit_appset(tree, lambda d: d["spec"]["generators"][0]["git"].pop(key))
    assert (
        "PT011 platform/applicationsets/addons.yaml spec.generators[0].git: "
        "must have exactly repoURL, revision, directories"
    ) in findings(tree, "PT011")


def test_pt011_exactly_one_appset(tree: Path) -> None:
    edit(tree, "platform/applicationsets/kustomization.yaml", lambda d: None)
    extra = load(tree, "platform/applicationsets/addons.yaml")
    extra["metadata"]["name"] = "second"
    write(tree, "platform/applicationsets/second.yaml", extra)
    assert findings(tree, "PT011") == [
        "PT011 platform/applicationsets : expected exactly the ApplicationSets "
        "addons, services, services-kafka, tenancy, "
        "got ['addons', 'second', 'services', 'services-kafka', 'tenancy']"
    ]
    (tree / "platform/applicationsets/second.yaml").unlink()
    (tree / "platform/applicationsets/addons.yaml").unlink()
    assert len(findings(tree, "PT011")) == 1


# ------------------------------------------------------------------- PT012


def pt012(tree: Path) -> list[str]:
    return findings(tree, "PT012")


@pytest.mark.parametrize(
    "rel",
    [
        "platform/projects/kustomization.yaml",
        "platform/applicationsets/kustomization.yaml",
        "platform/root/test/kustomization.yaml",
    ],
)
@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("namePrefix", "x-"),
        ("components", ["../c"]),
        ("replacements", [{"source": {}}]),
        ("transformers", ["t.yaml"]),
        ("configMapGenerator", [{"name": "x"}]),
    ],
)
def test_pt012_kustomization_keys_are_allowlisted(
    tree: Path, rel: str, key: str, value: Any
) -> None:
    edit(tree, rel, lambda data: data.update({key: value}))
    assert pt012(tree) == [
        f"PT012 {rel} {key}: key is not allowed in a platform kustomization"
    ]


@pytest.mark.parametrize(
    ("rel", "resources"),
    [
        ("platform/projects/kustomization.yaml", ["platform-root.yaml"]),
        (
            "platform/projects/kustomization.yaml",
            ["platform-root.yaml", "addon-argocd.yaml", "https://evil/x.yaml"],
        ),
        (
            "platform/projects/kustomization.yaml",
            ["platform-root.yaml", "addon-argocd.yaml", "../x"],
        ),
        (
            "platform/projects/kustomization.yaml",
            ["platform-root.yaml", "platform-root.yaml", "addon-argocd.yaml"],
        ),
        ("platform/applicationsets/kustomization.yaml", ["addons.yaml", "extra.yaml"]),
        ("platform/applicationsets/kustomization.yaml", "addons.yaml"),
        ("platform/root/test/kustomization.yaml", ["../../projects"]),
        (
            "platform/root/test/kustomization.yaml",
            ["../../projects", "../../applicationsets", "github.com/x/y"],
        ),
    ],
)
def test_pt012_resources_are_exact(tree: Path, rel: str, resources: Any) -> None:
    edit(tree, rel, lambda data: data.update(resources=resources))
    assert [f.split()[2].rstrip(":") for f in pt012(tree)] == ["resources"]


@pytest.mark.parametrize(
    "patches",
    [
        [{"target": {}, "patch": "x", "path": "p.yaml"}],
        ["bad"],
        [],
    ],
)
def test_pt012_overlay_patch_shape(tree: Path, patches: Any) -> None:
    edit(
        tree,
        "platform/root/test/kustomization.yaml",
        lambda data: data.update(patches=patches),
    )
    assert [f.split()[2].rstrip(":") for f in pt012(tree)] == ["patches"]


def test_pt012_overlay_without_patches_key(tree: Path) -> None:
    edit(tree, "platform/root/test/kustomization.yaml", lambda d: d.pop("patches"))
    assert [f.split()[2].rstrip(":") for f in pt012(tree)] == ["patches"]


def test_pt012_stray_appproject_in_applicationsets(tree: Path) -> None:
    write(tree, "platform/applicationsets/evil.yaml", copy_of_project(tree))
    assert pt012(tree) == [
        "PT012 platform/applicationsets/evil.yaml kind: every document must be "
        "a ApplicationSet",
        "PT012 platform/applicationsets/kustomization.yaml resources: must list "
        "exactly the local files ['addons.yaml', 'evil.yaml', "
        "'services-kafka.yaml', 'services.yaml', 'tenancy.yaml']",
    ]


def copy_of_project(tree: Path) -> Any:
    return load(tree, "platform/projects/addon-argocd.yaml")


def test_pt012_unlisted_project_file(tree: Path) -> None:
    write(tree, "platform/projects/extra.yml", copy_of_project(tree))
    assert [f.split()[2].rstrip(":") for f in pt012(tree)] == ["resources"]


def test_pt012_nested_file_in_projects(tree: Path) -> None:
    write(tree, "platform/projects/sub/x.yaml", copy_of_project(tree))
    assert any("nested files" in f for f in pt012(tree))


def test_pt012_other_kind_in_projects_dir(tree: Path) -> None:
    write(tree, "platform/projects/cm.yaml", {"kind": "ConfigMap", "apiVersion": "v1"})
    assert any("must be a AppProject" in f or "AppProject" in f for f in pt012(tree))


def test_pt012_extra_file_under_root(tree: Path) -> None:
    write(tree, "platform/root/test/extra.yaml", {"kind": "ConfigMap"})
    assert pt012(tree) == [
        "PT012 platform/root/test/extra.yaml : unexpected file under platform/root"
    ]


@pytest.mark.parametrize(
    "rel",
    [
        "platform/addons/argocd/extra.yaml",
        "platform/misc/app.yml",
        "platform/addons/argocd/values-local-extra.yaml",
    ],
)
@pytest.mark.parametrize(
    "doc",
    [
        {"apiVersion": "argoproj.io/v1alpha1", "kind": "Whatever"},
        {"apiVersion": "v1", "kind": "Application"},
        {"apiVersion": "argoproj.io/v1alpha1", "kind": "AppProject"},
    ],
)
def test_pt012_argoproj_objects_elsewhere(tree: Path, rel: str, doc: Any) -> None:
    write(tree, rel, doc)
    assert pt012(tree) == [f"PT012 {rel} : argoproj.io objects are not allowed here"]


def test_pt012_vendored_charts_are_exempt(tree: Path) -> None:
    write(tree, "platform/addons/argocd/charts/x/app.yaml", {"kind": "Application"})
    assert pt012(tree) == []


@pytest.mark.parametrize("sub", ["templates/app.yaml", "templates/sub/app.yaml"])
def test_pt012_addon_templates_are_not_exempt(tree: Path, sub: str) -> None:
    rel = f"platform/addons/argocd/{sub}"
    write(tree, rel, {"apiVersion": "argoproj.io/v1alpha1", "kind": "Application"})
    assert pt012(tree) == [f"PT012 {rel} : argoproj.io objects are not allowed here"]


@pytest.mark.parametrize(
    "rel",
    [
        "platform/misc/templates/app.yaml",
        "platform/misc/charts/app.yaml",
        "platform/addons/templates/app.yaml",
        "platform/addons/argocd/sub/templates/app.yaml",
        "platform/addons/argocd/x-templates/app.yaml",
        "platform/addons/argocd/templates.yaml",
    ],
)
def test_pt012_chart_exemption_is_limited_to_addon_dirs(tree: Path, rel: str) -> None:
    write(tree, rel, {"apiVersion": "argoproj.io/v1alpha1", "kind": "Application"})
    assert pt012(tree) == [f"PT012 {rel} : argoproj.io objects are not allowed here"]


def test_pt012_without_a_platform_dir(tmp_path: Path) -> None:
    assert [f for f in findings(tmp_path, "PT012")] == []


# ------------------------------------------------------------------- PT009


def set_value(tree: Path, rel: str, path: tuple[str, ...], value: Any) -> None:
    data = load(tree, rel) or {}
    node = data.setdefault("argo-cd", {})
    for key in path[:-1]:
        node = node.setdefault(key, {})
    node[path[-1]] = value
    write(tree, rel, data)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("server", "enabled"), True),
        (("controller", "replicas"), True),
        (("controller", "replicas"), 2),
        (("repoServer", "replicas"), 1),
        (("applicationSet", "replicas"), 3),
        (("crds", "keep"), False),
        (("global", "networkPolicy", "create"), False),
        (("configs", "cm", "admin.enabled"), "true"),
        (("redis-ha", "enabled"), "false"),
    ],
)
def test_pt009_core_mode_values(tree: Path, path: tuple[str, ...], value: Any) -> None:
    set_value(tree, f"{ADDON}/values-prod.yaml", path, value)
    found = findings(tree, "PT009")
    assert [f.split()[1] for f in found] == [f"{ADDON}/values-prod.yaml"]


def test_pt009_base_violation_reported_per_env(tree: Path) -> None:
    set_value(tree, f"{ADDON}/values.yaml", ("dex", "enabled"), True)
    assert len(findings(tree, "PT009")) == 3


def test_pt009_application_namespaces(tree: Path) -> None:
    set_value(
        tree,
        f"{ADDON}/values-test.yaml",
        ("configs", "params", "application.namespaces"),
        "*",
    )
    found = findings(tree, "PT009")
    assert found == [
        f"PT009 {ADDON}/values-test.yaml "
        "argo-cd.configs.params.application.namespaces: "
        "Applications must live only in argocd"
    ]


def test_pt009_image_must_equal_pin(tree: Path) -> None:
    set_value(tree, f"{ADDON}/values-local.yaml", ("global", "image", "tag"), "v3.6.3")
    found = findings(tree, "PT009")
    assert [f.split()[2].startswith("argo-cd.global.image") for f in found] == [True]


@pytest.mark.parametrize("section", ["global", "redis"])
@pytest.mark.parametrize("field", [None, "repository", "tag"])
def test_pt009_missing_image_is_reported(
    tree: Path, section: str, field: str | None
) -> None:
    def drop(data: Any) -> None:
        node = data["argo-cd"][section]
        if field is None:
            node.pop("image")
        else:
            node["image"].pop(field)

    edit(tree, f"{ADDON}/values.yaml", drop)
    expected = [
        f"PT009 {ADDON}/values-{env}.yaml argo-cd.{section}.image: "
        "image must set a pinned repository and a tag"
        for env in ("local", "test", "prod")
    ]
    assert sorted(findings(tree, "PT009")) == sorted(expected)


def test_pt009_pin_images_not_a_list(tree: Path) -> None:
    edit(
        tree,
        "platform/versions.yaml",
        lambda data: data["addons"]["argocd"].update(images=["bad"]),
    )
    assert len(findings(tree, "PT009")) == 6
    edit(
        tree,
        "platform/versions.yaml",
        lambda data: data["addons"]["argocd"].update(images=None),
    )
    assert len(findings(tree, "PT009")) == 6


def test_pt009_values_not_a_mapping(tree: Path) -> None:
    write(tree, f"{ADDON}/values-prod.yaml", {"argo-cd": ["x"]})
    assert findings(tree, "PT009") == [
        f"PT009 {ADDON}/values-prod.yaml argo-cd: argo-cd values must be a mapping"
    ]


def test_pt009_missing_env_values_uses_base(tree: Path) -> None:
    (tree / ADDON / "values-test.yaml").unlink()
    assert rules(tree) == ["PT005"]


# ------------------------------------------------------------------- PT010


@pytest.mark.parametrize(
    ("rel", "text"),
    [
        ("platform/versions.yaml", "addons: [unclosed\n"),
        ("platform/versions.yaml", "addons: []\n"),
        ("platform/projects/kustomization.yaml", "resources: x\n"),
        ("platform/projects/kustomization.yaml", "resources: [../x.yaml]\n"),
        (f"{ADDON}/values-test.yaml", "a: 1\n---\nb: 2\n"),
        (f"{ADDON}/values-test.yaml", "- 1\n"),
        (f"{ADDON}/Chart.yaml", "- 1\n"),
    ],
)
def test_pt010_parse_and_schema(tree: Path, rel: str, text: str) -> None:
    write(tree, rel, text)
    assert "PT010" in rules(tree)


def test_pt010_missing_pin_file_and_invalid_utf8(tree: Path) -> None:
    (tree / "platform/versions.yaml").unlink()
    write(tree, f"{ADDON}/values-prod.yaml", b"\xff\xfe")
    found = findings(tree, "PT010")
    assert "PT010 platform/versions.yaml : file is missing" in found
    prefix = f"PT010 {ADDON}/values-prod.yaml : cannot parse"
    assert any(item.startswith(prefix) for item in found)


def test_pt010_projects_kustomization_missing(tree: Path) -> None:
    (tree / "platform/projects/kustomization.yaml").unlink()
    write(tree, "platform/addons/README.md", "not an add-on dir\n")
    assert set(rules(tree)) == {"PT001", "PT008", "PT010"}


def test_pt010_listed_project_file_missing(tree: Path) -> None:
    (tree / "platform/projects/addon-argocd.yaml").unlink()
    found = findings(tree, "PT010")
    assert found == ["PT010 platform/projects/addon-argocd.yaml : file is missing"]


def test_projects_dir_holds_only_appprojects(tree: Path) -> None:
    text = (tree / "platform/projects/addon-argocd.yaml").read_text(encoding="utf-8")
    extra = "---\napiVersion: v1\nkind: ConfigMap\nmetadata: {name: x}\n"
    write(tree, "platform/projects/addon-argocd.yaml", text + extra)
    assert rules(tree) == ["PT012"]


def test_findings_are_unique(tree: Path) -> None:
    write(tree, "platform/root/local/kustomization.yaml", ": [\n")
    result = pt.run_check(tree)
    assert len(result) == len(set(result))


# ----------------------------------------------------------------- helpers


def test_walk_merge_and_dig() -> None:
    assert list(pt._walk([{"a": [1, {"b": 2}]}])) == [
        ("[0].a", "a", [1, {"b": 2}]),
        ("[0].a[1].b", "b", 2),
    ]
    assert list(pt._walk("scalar")) == []
    assert pt._merge({"a": {"b": 1}, "c": 1}, {"a": {"d": 2}, "e": 3}) == {
        "a": {"b": 1, "d": 2},
        "c": 1,
        "e": 3,
    }
    assert pt._merge({"a": 1}, 2) == 2
    assert pt._dig({"a": 1}, "a", "b") is None


def test_tree_digest_matches_platform_versions(tree: Path) -> None:
    pv = importlib.import_module("platform_versions")
    assert pt.tree_digest(tree / ADDON) == pv._tree_digest(tree / ADDON)


@pytest.mark.parametrize("name", ["__pycache__/x.cpython-314.pyc", ".DS_Store"])
def test_tree_digest_refuses_what_tools_leave(tree: Path, name: str) -> None:
    write(tree, f"{ADDON}/templates/nested/{name}", b"x")
    with pytest.raises(pt.UsageError, match="must not be in a pinned chart"):
        pt.tree_digest(tree / ADDON)


def test_tree_digest_rejects_symlinks(tree: Path) -> None:
    os.symlink(tree / ADDON / "values.yaml", tree / ADDON / "link.yaml")
    with pytest.raises(pt.UsageError, match="symlinks"):
        pt.tree_digest(tree / ADDON)


# ------------------------------------------------------------------ vendor


NEW_BYTES = b"argo-cd 10.20.3 archive"
NEW_SHA = hashlib.sha256(NEW_BYTES).hexdigest()
NEW_IMAGE = {
    "name": "quay.io/argoproj/argocd",
    "tag": "v3.6.4",
    "digest": "sha256:" + "f" * 64,
}


def index_yaml(digest: str = NEW_SHA, url: Any = "argo-cd-10.20.3.tgz") -> bytes:
    entries = {
        "argo-cd": [
            "junk",
            {"version": "10.20.2", "digest": "0" * 64, "urls": ["old.tgz"]},
            {"version": "10.20.3", "digest": digest, "urls": [url]},
        ]
    }
    return yaml.safe_dump({"apiVersion": "v1", "entries": entries}).encode()


class Opener:
    def __init__(self, responses: dict[str, bytes]) -> None:
        self.responses = responses
        self.urls: list[str] = []

    def __call__(self, url: str, timeout: int) -> bytes:
        self.urls.append(url)
        return self.responses[url]


def bump_pin(tree: Path, version: str = "10.20.3") -> None:
    def change(data: Any) -> None:
        data["addons"]["argocd"]["chart"]["version"] = version
        data["addons"]["argocd"]["images"][0] = dict(NEW_IMAGE)

    edit(tree, "platform/versions.yaml", change)


def pv_digest_findings(tree: Path) -> list[str]:
    """PV008 findings of ``platform_versions check`` for the synthetic tree."""
    pv = importlib.import_module("platform_versions")
    deps = pv.Deps(
        lambda: datetime.date(2026, 12, 18),
        lambda *a, **k: None,
        lambda *a, **k: None,
    )
    found = pv.run_check(tree / "platform/versions.yaml", root=tree, deps=deps)
    return [item.rule for item in found if item.rule == "PV008"]


def set_pin_digest(tree: Path, digest: str) -> None:
    def change(data: Any) -> None:
        data["addons"]["argocd"]["chart"]["digest"] = digest

    edit(tree, "platform/versions.yaml", change)


def test_t12_pin_only_bump_fails_until_vendored(tree: Path, capsys: Any) -> None:
    set_pin_digest(tree, pt.tree_digest(tree / ADDON))
    assert pv_digest_findings(tree) == []
    bump_pin(tree)
    assert {"PT003", "PT004", "PT009"} <= set(rules(tree))
    opener = Opener(
        {
            f"{REPO_URL}/index.yaml": index_yaml(),
            f"{REPO_URL}/argo-cd-10.20.3.tgz": NEW_BYTES,
        }
    )
    deps = pt.Deps(opener=opener)
    code = pt.main(["vendor", "--addon", "argocd", "--root", str(tree)], deps)
    assert code == 0
    digest = pt.tree_digest(tree / ADDON)
    assert capsys.readouterr().out == f"addons.argocd.chart.digest: {digest}\n"
    assert rules(tree) == []
    assert pv_digest_findings(tree) == ["PV008"]
    set_pin_digest(tree, digest)
    assert pv_digest_findings(tree) == []
    assert rules(tree) == []
    chart = load(tree, f"{ADDON}/Chart.yaml")
    assert chart["version"] == "10.20.3"
    assert chart["dependencies"][0]["version"] == "10.20.3"
    assert chart["annotations"]["vilnacrm.io/upstream-sha256"] == NEW_SHA
    assert sorted(p.name for p in (tree / ADDON / "charts").iterdir()) == [
        "argo-cd-10.20.3.tgz"
    ]
    text = (tree / ADDON / "values.yaml").read_text(encoding="utf-8")
    assert text.startswith("# Argo CD core\n")
    assert f"tag: v3.6.4@{NEW_IMAGE['digest']}" in text


def test_vendor_absolute_url_no_annotations_and_non_mapping_image(tree: Path) -> None:
    bump_pin(tree)
    edit(
        tree,
        "platform/versions.yaml",
        lambda data: data["addons"]["argocd"]["images"].append("junk"),
    )
    edit(tree, f"{ADDON}/Chart.yaml", lambda data: data.pop("annotations"))
    url = "https://github.com/argoproj/argo-helm/releases/argo-cd-10.20.3.tgz"
    opener = Opener({f"{REPO_URL}/index.yaml": index_yaml(url=url), url: NEW_BYTES})
    pt.vendor(tree, "argocd", opener)
    assert opener.urls[-1] == url
    assert load(tree, f"{ADDON}/Chart.yaml")["annotations"] == {
        "vilnacrm.io/upstream-sha256": NEW_SHA
    }


def test_vendor_unrewritten_image_fails_and_changes_nothing(
    tree: Path, capsys: Any
) -> None:
    bump_pin(tree)
    edit(
        tree,
        "platform/versions.yaml",
        lambda data: data["addons"]["argocd"]["images"].append(
            {"name": "x/y", "tag": "1", "digest": "sha256:" + "1" * 64}
        ),
    )
    before = pt.tree_digest(tree / ADDON)
    opener = Opener(
        {
            f"{REPO_URL}/index.yaml": index_yaml(),
            f"{REPO_URL}/argo-cd-10.20.3.tgz": NEW_BYTES,
        }
    )
    code = pt.main(
        ["vendor", "--addon", "argocd", "--root", str(tree)], pt.Deps(opener=opener)
    )
    assert code == 3
    assert "sets no tag for pinned image x/y" in capsys.readouterr().err
    assert pt.tree_digest(tree / ADDON) == before


def test_vendor_rewrites_a_split_registry_and_repository(tmp_path: Path) -> None:
    values = tmp_path / "values.yaml"
    head = "image:\n  registry: docker.io\n  repository: traefik\n  tag: "
    values.write_text(f"{head}v1.0.0@sha256:old\nother:\n  tag: keep\n")
    image = {"name": "docker.io/traefik", "tag": "v1.0.1", "digest": "sha256:new"}
    text = pt._rewrite_image_tags(values, [image])
    assert text == f"{head}v1.0.1@sha256:new\nother:\n  tag: keep\n"


def test_vendor_creates_charts_dir(tree: Path) -> None:
    bump_pin(tree)
    (tree / ADDON / "charts/argo-cd-10.20.2.tgz").unlink()
    (tree / ADDON / "charts").rmdir()
    opener = Opener(
        {
            f"{REPO_URL}/index.yaml": index_yaml(),
            f"{REPO_URL}/argo-cd-10.20.3.tgz": NEW_BYTES,
        }
    )
    pt.vendor(tree, "argocd", opener)
    assert (tree / ADDON / "charts/argo-cd-10.20.3.tgz").read_bytes() == NEW_BYTES


def test_vendor_sha_mismatch_changes_nothing(tree: Path) -> None:
    bump_pin(tree)
    opener = Opener(
        {
            f"{REPO_URL}/index.yaml": index_yaml(),
            f"{REPO_URL}/argo-cd-10.20.3.tgz": b"tampered",
        }
    )
    with pytest.raises(pt.ToolError, match="differs from the index"):
        pt.vendor(tree, "argocd", opener)
    assert (tree / ADDON / "charts/argo-cd-10.20.2.tgz").read_bytes() == CHART_BYTES


@pytest.mark.parametrize(
    ("index", "message"),
    [
        (b"entries: [unclosed", "invalid YAML"),
        (b"entries: {}", "is not listed"),
        (b"entries: {argo-cd: x}", "is not listed"),
        (index_yaml(digest="nope"), "no sha256 digest"),
        (index_yaml(url=None), "no download URL"),
    ],
)
def test_vendor_index_errors(tree: Path, index: bytes, message: str) -> None:
    bump_pin(tree)
    opener = Opener({f"{REPO_URL}/index.yaml": index})
    with pytest.raises(pt.ToolError, match=message):
        pt.vendor(tree, "argocd", opener)


def test_vendor_index_without_urls_list(tree: Path) -> None:
    bump_pin(tree)
    entries = {"argo-cd": [{"version": "10.20.3", "digest": NEW_SHA, "urls": []}]}
    opener = Opener(
        {f"{REPO_URL}/index.yaml": yaml.safe_dump({"entries": entries}).encode()}
    )
    with pytest.raises(pt.ToolError, match="no download URL"):
        pt.vendor(tree, "argocd", opener)


def pin_change(name: str) -> Any:
    def change(data: Any) -> None:
        pin = data["addons"]["argocd"]
        if name == "missing":
            data["addons"].pop("argocd")
        elif name == "remote":
            pin["chart"]["source"] = "helm"
        elif name == "path":
            pin["chart"]["path"] = "platform/addons/other"
        elif name == "version":
            pin["chart"]["version"] = 10
        else:
            pin["images"] = "none"

    return change


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("missing", "has no pin addons.argocd"),
        ("remote", "must be a local chart"),
        ("path", "must be a local chart"),
        ("version", "string name and version"),
    ],
)
def test_vendor_pin_errors(tree: Path, name: str, message: str) -> None:
    edit(tree, "platform/versions.yaml", pin_change(name))
    with pytest.raises(pt.UsageError, match=message):
        pt.vendor(tree, "argocd", Opener({}))


def test_vendor_pin_without_images_list(tree: Path) -> None:
    edit(tree, "platform/versions.yaml", pin_change("images"))
    assert pt._vendor_pin(tree, "argocd")[2] == []


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda data: data.update(dependencies=[]), "exactly one dependency"),
        (
            lambda data: data["dependencies"][0].update(repository="oci://x"),
            "must be https",
        ),
    ],
)
def test_vendor_chart_errors(tree: Path, change: Any, message: str) -> None:
    edit(tree, f"{ADDON}/Chart.yaml", change)
    with pytest.raises(pt.UsageError, match=message):
        pt.vendor(tree, "argocd", Opener({}))


def test_load_yaml_file_errors(tmp_path: Path) -> None:
    with pytest.raises(pt.UsageError, match="cannot load"):
        pt._load_yaml_file(tmp_path / "absent.yaml")
    write(tmp_path, "list.yaml", "- 1\n")
    with pytest.raises(pt.UsageError, match="must be a YAML mapping"):
        pt._load_yaml_file(tmp_path / "list.yaml")


def test_dump_chart_indents_lists() -> None:
    text = pt._dump_chart({"dependencies": [{"name": "a"}]})
    assert text == "dependencies:\n  - name: a\n"


# ------------------------------------------------------------- https open


class FakeResponse(io.BytesIO):
    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


class FakeOpener:
    def __init__(self, result: Any) -> None:
        self.result = result

    def open(self, url: str, timeout: int) -> Any:
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


def test_https_open(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(pt.ToolError, match="non-https"):
        pt._https_open("http://x", 1)

    def use(result: Any) -> None:
        monkeypatch.setattr(
            pt.urllib.request, "build_opener", lambda *handlers: FakeOpener(result)
        )

    use(FakeResponse(b"ok"))
    assert pt._https_open("https://x", 1) == b"ok"
    monkeypatch.setattr(pt, "MAX_DOWNLOAD_BYTES", 1)
    use(FakeResponse(b"ok"))
    with pytest.raises(pt.ToolError, match="exceeds"):
        pt._https_open("https://x", 1)
    use(http.client.HTTPException("boom"))
    with pytest.raises(pt.ToolError, match="download failed"):
        pt._https_open("https://x", 1)


def test_https_open_installs_the_https_only_redirect_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    def build(*handlers: Any) -> FakeOpener:
        seen.extend(handlers)
        return FakeOpener(FakeResponse(b"ok"))

    monkeypatch.setattr(pt.urllib.request, "build_opener", build)
    pt._https_open("https://x", 1)
    assert seen == [pt._HttpsOnlyRedirect]


def test_redirects_may_not_leave_https() -> None:
    handler = pt._HttpsOnlyRedirect()
    request = pt.urllib.request.Request("https://a/x")
    for target in ("http://evil/x", "ftp://evil/x", "file:///etc/passwd"):
        with pytest.raises(pt.urllib.error.URLError, match="leaves https"):
            handler.redirect_request(request, io.BytesIO(), 302, "Found", {}, target)
    follow = handler.redirect_request(
        request, io.BytesIO(), 302, "Found", {}, "https://b/y"
    )
    assert follow.full_url == "https://b/y"


# --------------------------------------------------------------------- CLI


def test_cli_check(tree: Path, capsys: Any) -> None:
    assert pt.main(["check", "--root", str(tree)]) == 0
    (tree / ADDON / "values-prod.yaml").unlink()
    assert pt.main(["check", "--root", str(tree)]) == 1
    assert "PT005" in capsys.readouterr().err


def test_cli_vendor_usage_and_tool_errors(tree: Path, capsys: Any) -> None:
    deps = pt.Deps(opener=Opener({}))
    assert pt.main(["vendor", "--addon", "nope", "--root", str(tree)], deps) == 2
    bump_pin(tree)

    def broken(url: str, timeout: int) -> bytes:
        raise pt.ToolError("offline")

    code = pt.main(
        ["vendor", "--addon", "argocd", "--root", str(tree)], pt.Deps(opener=broken)
    )
    assert code == 3
    assert "error: offline" in capsys.readouterr().err


def test_cli_requires_a_command() -> None:
    with pytest.raises(SystemExit):
        pt.main([])


def test_pins_fixture_is_valid_input() -> None:
    assert PINS["addons"]["argocd"]["chart"]["version"] == "10.20.2"


# ------------------------------------------------- tenancy tree (R12, T25, T26)


@pytest.fixture
def tenancy(tmp_path: Path) -> Path:
    """A synthetic tree with the real chart, website, and fixture tenants."""
    return add_tenancy(make_tree(tmp_path / "repo"), "api-gateway", "probe-svc")


def test_tenancy_tree_passes_every_rule(tenancy: Path) -> None:
    assert pt.run_check(tenancy) == []
    names = {item.name for item in (tenancy / "platform/projects").iterdir()}
    assert {"probe-svc-test-kafka.yaml", "api-gateway-kafka.yaml"} <= names


def test_tenant_projects_are_listed_by_stem_and_kafka_flag(tenancy: Path) -> None:
    write(tenancy, "platform/tenancy/tenants/broken.yaml", "tenant: [unclosed\n")
    write(tenancy, "platform/tenancy/tenants/scalar.yaml", "just text\n")
    write(tenancy, "platform/tenancy/tenants/binary.yaml", b"\xff\xfe\x00")
    assert pt._tenant_projects(tenancy) == {
        "website",
        "website-test",
        "api-gateway",
        "api-gateway-test",
        "api-gateway-kafka",
        "api-gateway-test-kafka",
        "probe-svc",
        "probe-svc-test",
        "probe-svc-kafka",
        "probe-svc-test-kafka",
        "broken",
        "broken-test",
        "scalar",
        "scalar-test",
        "binary",
        "binary-test",
    }


def test_tenant_projects_without_a_catalog(tree: Path) -> None:
    assert pt._tenant_projects(tree) == frozenset()


def test_pt007_oci_sources_only_in_tenant_projects(tenancy: Path) -> None:
    assert findings(tenancy, "PT007") == []
    edit(
        tenancy,
        "platform/projects/website.yaml",
        lambda d: d["spec"].update(sourceRepos=["https://example.com/anything"]),
    )
    assert findings(tenancy, "PT007") == []
    oci = ["oci://ghcr.io/vilnacrm-org/charts/website"]
    for rel in (
        "platform/projects/platform-tenancy.yaml",
        "platform/projects/addon-argocd.yaml",
        "platform/projects/platform-root.yaml",
    ):
        edit(tenancy, rel, lambda d: d["spec"].update(sourceRepos=oci))
    assert [f.split()[1] for f in findings(tenancy, "PT007")] == [
        "platform/projects/addon-argocd.yaml",
        "platform/projects/platform-root.yaml",
        "platform/projects/platform-tenancy.yaml",
    ]


def test_pt007_other_fields_of_tenant_projects_keep_the_rule(tenancy: Path) -> None:
    edit(
        tenancy,
        "platform/projects/website.yaml",
        lambda d: d.update(revision="dev"),
    )
    assert len(findings(tenancy, "PT007")) == 1


def test_pt008_tenant_and_tenancy_projects_are_allowed(tenancy: Path) -> None:
    assert findings(tenancy, "PT008") == []


def test_pt008_namespace_only_in_platform_tenancy(tenancy: Path) -> None:
    namespace = {"group": "", "kind": "Namespace"}
    for rel in (
        "platform/projects/website.yaml",
        "platform/projects/addon-argocd.yaml",
        "platform/projects/platform-root.yaml",
    ):
        edit(
            tenancy,
            rel,
            lambda d: d["spec"].update(clusterResourceWhitelist=[namespace]),
        )
    edit(
        tenancy,
        "platform/projects/probe-svc-kafka.yaml",
        lambda d: d["spec"].update(namespaceResourceWhitelist=[namespace]),
    )
    assert sorted({f.split()[1] for f in findings(tenancy, "PT008")}) == [
        "platform/projects/addon-argocd.yaml",
        "platform/projects/platform-root.yaml",
        "platform/projects/probe-svc-kafka.yaml",
        "platform/projects/website.yaml",
    ]
    assert "PT008 platform/projects/platform-tenancy.yaml" not in "\n".join(
        findings(tenancy, "PT008")
    )


def test_pt008_unknown_and_wildcard_tenant_projects(tenancy: Path) -> None:
    edit(
        tenancy,
        "platform/projects/website.yaml",
        lambda d: d["spec"]["destinations"][0].update(namespace="web*"),
    )
    other = load(tenancy, "platform/projects/website-test.yaml")
    other["metadata"]["name"] = "evil"
    write(tenancy, "platform/projects/evil.yaml", other)
    edit(
        tenancy,
        "platform/projects/kustomization.yaml",
        lambda d: d["resources"].append("evil.yaml"),
    )
    found = findings(tenancy, "PT008")
    assert any("wildcards are not allowed" in f for f in found)
    assert any("project evil must be platform-root" in f for f in found)


def test_t25_tenant_stem_equal_to_addon_project_keeps_addon_rules(
    tenancy: Path,
) -> None:
    write(
        tenancy,
        "platform/tenancy/tenants/addon-argocd.yaml",
        load(tenancy, "platform/tenancy/tenants/website.yaml"),
    )
    shadow = load(tenancy, "platform/projects/website-test.yaml")
    shadow["metadata"]["name"] = "addon-argocd-test"
    shadow["spec"]["clusterResourceWhitelist"] = [
        {"group": "rbac.authorization.k8s.io", "kind": "ClusterRole"}
    ]
    write(tenancy, "platform/projects/addon-argocd-test.yaml", shadow)
    edit(
        tenancy,
        "platform/projects/kustomization.yaml",
        lambda d: d["resources"].append("addon-argocd-test.yaml"),
    )
    found = findings(tenancy, "PT008")
    assert any(
        "addon-argocd-test.yaml spec.destinations: destinations must be exactly" in f
        for f in found
    )
    assert any("not in the addon-argocd-test allowlist" in f for f in found)
    assert any(
        "PT007 platform/projects/addon-argocd-test.yaml" in f
        for f in findings(tenancy, "PT007")
    )


def test_pt011_third_applicationset_and_missing_tenancy(tenancy: Path) -> None:
    third = load(tenancy, "platform/applicationsets/tenancy.yaml")
    third["metadata"]["name"] = "third"
    write(tenancy, "platform/applicationsets/third.yaml", third)
    edit(
        tenancy,
        "platform/applicationsets/kustomization.yaml",
        lambda d: d["resources"].append("third.yaml"),
    )
    assert findings(tenancy, "PT011") == [
        "PT011 platform/applicationsets : expected exactly the ApplicationSets "
        "addons, services, services-kafka, tenancy, "
        "got ['addons', 'services', 'services-kafka', 'tenancy', 'third']"
    ]
    (tenancy / "platform/applicationsets/third.yaml").unlink()
    (tenancy / "platform/applicationsets/tenancy.yaml").unlink()
    assert len(findings(tenancy, "PT011")) == 1


def test_pt011_leaves_the_tenancy_shape_to_tn013(tenancy: Path) -> None:
    edit(
        tenancy,
        "platform/applicationsets/tenancy.yaml",
        lambda d: d["spec"].update(templatePatch="x"),
    )
    assert findings(tenancy, "PT011") == []


def test_pt012_chart_templates_are_not_parsed(tenancy: Path) -> None:
    write(tenancy, "platform/tenancy/templates/broken.yaml", "a: {{ .Values.x }}\n")
    write(
        tenancy,
        "platform/tenancy/templates/sub/app.yaml",
        {"apiVersion": "argoproj.io/v1alpha1", "kind": "Application"},
    )
    assert rules(tenancy) == []


@pytest.mark.parametrize(
    "rel",
    ["platform/tenancy/app.yaml", "platform/tenancy/tenants/app.yaml"],
)
def test_pt012_other_tenancy_files_are_still_checked(tenancy: Path, rel: str) -> None:
    write(tenancy, rel, {"apiVersion": "argoproj.io/v1alpha1", "kind": "Application"})
    assert pt012(tenancy) == [f"PT012 {rel} : argoproj.io objects are not allowed here"]


def test_pt010_unparsable_catalog_file(tenancy: Path) -> None:
    write(tenancy, "platform/tenancy/tenants/bad.yaml", "tenant: [unclosed\n")
    assert findings(tenancy, "PT010") == [
        item
        for item in findings(tenancy, "PT010")
        if item.startswith("PT010 platform/tenancy/tenants/bad.yaml")
    ]
    assert findings(tenancy, "PT010")


# ------------------------------------------- local chart without an upstream

LOCAL = "platform/addons/local"
ARGO_MSG = "argoproj.io objects are not allowed here"
LOCAL_IMAGE = {
    "name": "docker.io/example/local",
    "tag": "1.2.3",
    "digest": "sha256:" + "f" * 64,
}


def add_local_addon(tree: Path) -> None:
    """Add a valid add-on ``local`` whose chart has no upstream (upstream: false)."""
    edit(
        tree,
        "platform/versions.yaml",
        lambda data: data["addons"].update(
            local={
                "chart": {
                    "name": "local",
                    "source": "local",
                    "path": LOCAL,
                    "upstream": False,
                    "version": "0.1.0",
                },
                "images": [dict(LOCAL_IMAGE)],
            }
        ),
    )
    write(
        tree,
        f"{LOCAL}/Chart.yaml",
        {"apiVersion": "v2", "name": "local", "version": "0.1.0"},
    )
    values = {
        "enabled": False,
        "image": {
            "repository": LOCAL_IMAGE["name"],
            "tag": LOCAL_IMAGE["tag"],
            "digest": LOCAL_IMAGE["digest"],
        },
    }
    write(tree, f"{LOCAL}/values.yaml", values)
    for env in ("local", "test", "prod"):
        write(tree, f"{LOCAL}/values-{env}.yaml", {"enabled": False})
    write(tree, f"{LOCAL}/templates/deployment.yaml", "kind: Deployment\n{{ x }}\n")
    other = load(tree, "platform/projects/addon-argocd.yaml")
    other["metadata"]["name"] = "addon-local"
    other["spec"]["clusterResourceWhitelist"] = []
    other["spec"]["destinations"] = [{**pt.ROOT_DESTINATIONS[0], "namespace": "local"}]
    write(tree, "platform/projects/addon-local.yaml", other)
    edit(
        tree,
        "platform/projects/kustomization.yaml",
        lambda data: data["resources"].append("addon-local.yaml"),
    )


def local_rules(tree: Path) -> list[str]:
    return [item.render() for item in pt.run_check(tree)]


def test_local_chart_without_upstream_passes(tree: Path) -> None:
    add_local_addon(tree)
    assert local_rules(tree) == []


@pytest.mark.parametrize(("key", "value"), [("name", "other"), ("version", "0.2.0")])
def test_pt003_local_chart_name_and_version_equal_the_pin(
    tree: Path, key: str, value: str
) -> None:
    add_local_addon(tree)
    edit(tree, f"{LOCAL}/Chart.yaml", lambda data: data.update({key: value}))
    assert local_rules(tree) == [
        f"PT003 {LOCAL}/Chart.yaml {key}: {key} {value!r} differs from pin "
        f"{'local' if key == 'name' else '0.1.0'!r}"
    ]


def test_pt003_local_chart_has_no_dependencies(tree: Path) -> None:
    add_local_addon(tree)
    dep = [{"name": "x", "version": "1.0.0", "repository": "https://x"}]
    edit(tree, f"{LOCAL}/Chart.yaml", lambda data: data.update(dependencies=dep))
    assert local_rules(tree) == [
        f"PT003 {LOCAL}/Chart.yaml dependencies: "
        "a local chart without upstream has no dependencies"
    ]


def test_pt003_the_argocd_addon_cannot_opt_out_of_its_upstream(tree: Path) -> None:
    edit(
        tree,
        "platform/versions.yaml",
        lambda data: data["addons"]["argocd"]["chart"].update(upstream=False),
    )
    assert (
        "PT003 platform/versions.yaml addons.argocd.chart.upstream: not allowed here"
        in findings(tree, "PT003")
    )


def test_pt004_local_chart_has_no_upstream_annotation_or_charts_dir(
    tree: Path,
) -> None:
    add_local_addon(tree)
    annotation = {pt.UPSTREAM_ANNOTATION: "a" * 64}
    edit(tree, f"{LOCAL}/Chart.yaml", lambda data: data.update(annotations=annotation))
    write(tree, f"{LOCAL}/charts/x.tgz", b"x")
    assert findings(tree, "PT004") == [
        f"PT004 {LOCAL}/Chart.yaml annotations.{pt.UPSTREAM_ANNOTATION}: "
        "a local chart without upstream has no upstream annotation",
        f"PT004 {LOCAL}/charts : a local chart without upstream vendors nothing",
    ]


@pytest.mark.parametrize(
    "change",
    [
        lambda image: image.update(tag="9.9.9"),
        lambda image: image.update(digest="sha256:" + "0" * 64),
        lambda image: image.update(repository="docker.io/example/other"),
        lambda image: image.clear(),
    ],
)
def test_pt009_local_chart_values_equal_the_pinned_image(
    tree: Path, change: Any
) -> None:
    add_local_addon(tree)
    edit(tree, f"{LOCAL}/values.yaml", lambda data: change(data["image"]))
    assert findings(tree, "PT009") == [
        f"PT009 {LOCAL}/{name}.yaml image: "
        "image repository, tag and digest must equal a pinned image"
        for name in ("values", *(f"values-{env}" for env in pt.ENVIRONMENTS))
    ]


def test_pt009_local_chart_base_image_checked_even_when_overlays_mask_it(
    tree: Path,
) -> None:
    add_local_addon(tree)
    good = load(tree, f"{LOCAL}/values.yaml")["image"]
    edit(tree, f"{LOCAL}/values.yaml", lambda data: data["image"].update(tag="9.9.9"))
    for env in pt.ENVIRONMENTS:
        write(tree, f"{LOCAL}/values-{env}.yaml", {"image": good})
    assert findings(tree, "PT009") == [
        f"PT009 {LOCAL}/values.yaml image: "
        "image repository, tag and digest must equal a pinned image"
    ]


def test_pt009_local_chart_environment_values_cannot_drift(tree: Path) -> None:
    add_local_addon(tree)
    write(tree, f"{LOCAL}/values-prod.yaml", {"image": {"tag": "9.9.9"}})
    assert findings(tree, "PT009") == [
        f"PT009 {LOCAL}/values-prod.yaml image: "
        "image repository, tag and digest must equal a pinned image"
    ]


def test_pt009_local_chart_without_base_values_skips_the_image_check(
    tree: Path,
) -> None:
    add_local_addon(tree)
    (tree / LOCAL / "values.yaml").unlink()
    assert local_rules(tree) == [
        f"PT005 {LOCAL}/values.yaml : values file is missing",
        f"PT010 {LOCAL}/values.yaml : file is missing",
    ]


def test_pt009_local_chart_without_a_pinned_image_list(tree: Path) -> None:
    add_local_addon(tree)
    edit(
        tree,
        "platform/versions.yaml",
        lambda data: data["addons"]["local"].update(images="bad"),
    )
    assert len(findings(tree, "PT009")) == 4


def test_pt012_local_templates_are_not_parsed_as_yaml(tree: Path) -> None:
    add_local_addon(tree)
    write(tree, f"{LOCAL}/templates/sub/x.yaml", "{{- if .Values.enabled }}\n")
    assert pt012(tree) == []


@pytest.mark.parametrize(
    "text",
    [
        "apiVersion: argoproj.io/v1alpha1\n",
        "kind: Application\n",
        "kind: AppProject\n",
        "{{- /* ApplicationSet */ -}}\n",
    ],
)
def test_pt012_local_templates_refuse_argo_cd_objects(tree: Path, text: str) -> None:
    add_local_addon(tree)
    write(tree, f"{LOCAL}/templates/sub/app.yaml", text)
    assert pt012(tree) == [f"PT012 {LOCAL}/templates/sub/app.yaml : {ARGO_MSG}"]


def test_pt012_local_template_helpers_are_scanned_too(tree: Path) -> None:
    add_local_addon(tree)
    write(tree, f"{LOCAL}/templates/_helpers.tpl", "argoproj.io\n")
    assert pt012(tree) == [f"PT012 {LOCAL}/templates/_helpers.tpl : {ARGO_MSG}"]


def test_pt012_unreadable_local_template(tree: Path) -> None:
    add_local_addon(tree)
    write(tree, f"{LOCAL}/templates/bin.tpl", b"\xff\xfe")
    assert pt012(tree) == [
        f"PT012 {LOCAL}/templates/bin.tpl : template is not readable text"
    ]


def test_pt012_a_directory_in_templates_is_skipped(tree: Path) -> None:
    add_local_addon(tree)
    (tree / LOCAL / "templates/empty").mkdir()
    assert pt012(tree) == []


def test_pt012_the_argocd_templates_are_not_text_scanned_but_parsed(
    tree: Path,
) -> None:
    write(tree, "platform/addons/argocd/templates/x.tpl", "argoproj.io\n")
    assert pt012(tree) == []


def test_pt012_an_addon_without_templates_is_skipped(tree: Path) -> None:
    add_local_addon(tree)
    shutil.rmtree(tree / LOCAL / "templates")
    assert pt012(tree) == []


# ---------------------------------------- PT014, the add-on that owns namespaces

NAMESPACES = "platform/addons/namespaces"
NAMESPACES_FILE = "platform/projects/addon-namespaces.yaml"


def add_namespaces_addon(tree: Path, *names: str) -> None:
    """Add a valid add-on ``namespaces`` that creates ``names``."""
    chart = {"name": "namespaces", "version": "0.1.0"}
    edit(
        tree,
        "platform/versions.yaml",
        lambda data: data["addons"].update(
            namespaces={
                "chart": {**chart, "path": NAMESPACES, "upstream": False},
                "images": [],
            }
        ),
    )
    write(tree, f"{NAMESPACES}/Chart.yaml", {"apiVersion": "v2", **chart})
    values = {
        "namespaces": {name: {"enabled": False} for name in names},
        "annotations": dict(pt.KEEP_ANNOTATIONS),
    }
    write(tree, f"{NAMESPACES}/values.yaml", values)
    for env in pt.ENVIRONMENTS:
        write(tree, f"{NAMESPACES}/values-{env}.yaml", "{}\n")
    project = load(tree, ADDON_PROJECT_FILE)
    project["metadata"]["name"] = "addon-namespaces"
    project["spec"]["destinations"] = [
        {**pt.ROOT_DESTINATIONS[0], "namespace": "namespaces"}
    ]
    project["spec"]["clusterResourceWhitelist"] = [
        {"group": "", "kind": "Namespace", "name": name} for name in names
    ]
    write(tree, NAMESPACES_FILE, project)
    edit(
        tree,
        "platform/projects/kustomization.yaml",
        lambda data: data["resources"].append("addon-namespaces.yaml"),
    )


@pytest.fixture
def owner(tree: Path) -> Path:
    add_local_addon(tree)
    add_namespaces_addon(tree, "local")
    return tree


def test_pt014_named_namespaces_of_other_addons_pass(owner: Path) -> None:
    assert local_rules(owner) == []
    write(
        owner,
        f"{NAMESPACES}/values-test.yaml",
        {"namespaces": {"local": {"enabled": True}}},
    )
    assert local_rules(owner) == []


@pytest.mark.parametrize("name", ["argocd", "kube-system", "namespaces", "ghost", 7])
def test_pt014_only_reviewed_unprotected_namespaces(tree: Path, name: Any) -> None:
    add_namespaces_addon(tree, name)
    assert findings(tree, "PT014") == [
        f"PT014 {NAMESPACES}/values.yaml namespaces.{name}: "
        "must be the namespace of another add-on, not protected or a tenant"
    ]


def test_pt014_extra_addon_namespace_is_reviewed_too(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(pt.ADDON_EXTRA_NAMESPACES, "local", ("more", "kube-system"))
    add_namespaces_addon(tree, "more")
    assert findings(tree, "PT014") == []
    write(tree, "platform/tenancy/tenants/more.yaml", {"tenant": {"name": "more"}})
    assert len(findings(tree, "PT014")) == 1


@pytest.mark.parametrize(
    "kinds",
    [
        None,
        [{"group": "", "kind": "Namespace"}],
        [{"group": "", "kind": "Namespace", "name": "other"}],
        [
            {"group": "", "kind": "Namespace", "name": "local"},
            {"group": "rbac.authorization.k8s.io", "kind": "ClusterRole"},
        ],
    ],
)
def test_pt014_project_names_exactly_the_namespaces(owner: Path, kinds: Any) -> None:
    edit(
        owner,
        NAMESPACES_FILE,
        lambda data: data["spec"].update(clusterResourceWhitelist=kinds),
    )
    found = findings(owner, "PT014")
    assert len(found) == 1 and "spec.clusterResourceWhitelist: must be" in found[0]


def test_pt008_named_namespaces_stay_out_of_every_other_place(owner: Path) -> None:
    named = [{"group": "", "kind": "Namespace", "name": "local"}]
    edit(
        owner,
        NAMESPACES_FILE,
        lambda data: data["spec"].update(namespaceResourceWhitelist=named),
    )
    edit(
        owner,
        "platform/projects/addon-local.yaml",
        lambda data: data["spec"].update(clusterResourceWhitelist=named),
    )
    assert sum("Namespace is not allowed" in f for f in findings(owner, "PT008")) == 2


@pytest.mark.parametrize(
    "overlay",
    [
        {"namespaces": {"extra": {"enabled": True}}},
        {"namespaces": {"local": {"enabled": "true"}}},
        {"namespaces": {"local": {"podSecurity": "privileged"}}},
        {"namespaces": {"local": True}},
        {"namespaces": ["local"]},
    ],
)
def test_pt014_an_environment_only_switches_known_namespaces(
    owner: Path, overlay: Any
) -> None:
    write(owner, f"{NAMESPACES}/values-prod.yaml", overlay)
    assert findings(owner, "PT014") == [
        f"PT014 {NAMESPACES}/values-prod.yaml namespaces: "
        "must hold exactly ['local'], each with only enabled: true|false"
    ]


@pytest.mark.parametrize(
    ("entry", "allowed"),
    [
        ({"enabled": True, "podSecurity": "privileged"}, True),
        ({"enabled": True}, False),
        ({"enabled": True, "podSecurity": "baseline"}, False),
        ({"enabled": True, "podSecurity": "privileged", "more": 1}, False),
    ],
)
def test_pt014_only_the_reviewed_namespace_is_privileged(
    entry: dict[str, Any], allowed: bool
) -> None:
    assert pt.PRIVILEGED_NAMESPACES == {"logs"}
    assert pt._namespace_entries_ok({"logs": entry}, ["logs"]) is allowed


def test_pt014_namespaces_are_never_pruned(owner: Path) -> None:
    overlay = {"annotations": {pt.SYNC_OPTIONS_KEY: "Prune=true"}}
    file = f"{NAMESPACES}/values-prod.yaml"
    write(owner, file, overlay)
    assert findings(owner, "PT014") == [
        f"PT014 {file} annotations: must be {pt.KEEP_ANNOTATIONS}"
    ]


def test_pt014_missing_or_malformed_values(owner: Path) -> None:
    write(owner, f"{NAMESPACES}/values.yaml", {"namespaces": 7})
    assert len(findings(owner, "PT014")) == 7
    (owner / NAMESPACES / "values.yaml").unlink()
    assert len(findings(owner, "PT014")) == 7


def test_pt009_only_the_namespaces_addon_may_have_no_image(owner: Path) -> None:
    edit(
        owner,
        "platform/versions.yaml",
        lambda data: data["addons"]["local"].update(images=[]),
    )
    edit(owner, f"{LOCAL}/values.yaml", lambda data: data.pop("image"))
    assert len(findings(owner, "PT009")) == 4
    edit(
        owner,
        f"{NAMESPACES}/values.yaml",
        lambda data: data.update(image={"repository": "x"}),
    )
    assert len(findings(owner, "PT009")) == 8


# ------------------------------------- API server egress of the add-ons (issue 421)

ENV_STACKS = {"test": "rehearsal", "prod": "main"}


def server_cidrs(stack: str) -> list[str]:
    """The k3s advertise-address of every server of a stack, as /32 ranges."""
    config = load(ROOT, f"pulumi/clusters/Pulumi.{stack}.yaml")["config"]
    return [f"{n['wireguardIp']}/32" for n in config["contabo-clusters:nodes"]]


def api_server_addons() -> list[str]:
    """Add-ons whose own templates mention the API server port or the helper."""
    texts = {
        path.parts[-3]: path.read_text(encoding="utf-8")
        for path in sorted(
            (ROOT / "platform/addons").glob("*/templates/_apiserver.tpl")
        )
    }
    assert len(set(texts.values())) == 1, "every _apiserver.tpl must be the same"
    return list(texts)


def test_api_server_egress_names_the_committed_servers() -> None:
    addons = api_server_addons()
    assert "argo-rollouts" in addons
    for env, stack in ENV_STACKS.items():
        for name in addons:
            values = load(ROOT, f"platform/addons/{name}/values-{env}.yaml")
            assert values["apiServer"] == {"cidrs": server_cidrs(stack)}, (name, env)


def test_api_server_endpoints_cover_every_tenancy_node() -> None:
    nodes = load(ROOT, "platform/tenancy/values.yaml")["cluster"]["nodeCidrs"]
    servers = [cidr for stack in ENV_STACKS.values() for cidr in server_cidrs(stack)]
    assert len(set(servers)) == len(servers) == len(nodes)


def test_api_server_port_is_opened_only_by_the_shared_template() -> None:
    for path in sorted((ROOT / "platform/addons").glob("*/templates/**/*")):
        if path.is_file() and path.name != "_apiserver.tpl":
            assert "6443" not in path.read_text(encoding="utf-8"), path


# ------------------------------------------------------------------- PT013

CLASS_FILE = f"{ADDON}/templates/priorityclasses.yaml"


def class_docs(root: Path = ROOT) -> list[Any]:
    return list(yaml.safe_load_all((root / CLASS_FILE).read_text(encoding="utf-8")))


def put_classes(tree: Path, docs: list[Any]) -> None:
    write(tree, CLASS_FILE, yaml.safe_dump_all(docs, sort_keys=False))


def test_pt013_repository_classes_are_valid() -> None:
    assert pt.priority_problems(class_docs()) == []
    assert [d["metadata"]["name"] for d in class_docs()] == list(pt.PRIORITY_ORDER)
    assert pt.ADDON_CLUSTER_KINDS["argocd"] >= {("scheduling.k8s.io", "PriorityClass")}


def test_pt013_class_file_missing_is_pt010(tree: Path) -> None:
    (tree / CLASS_FILE).unlink()
    assert rules(tree) == ["PT010"]


@pytest.mark.parametrize(
    ("change", "needle"),
    [
        (lambda docs: docs.pop(), "classes must be exactly"),
        (lambda docs: docs.append(dict(docs[0])), "classes must be exactly"),
        (lambda docs: docs[1].update(value=2000000), "strictly descending"),
        (lambda docs: docs[2].update(value=0), "strictly descending"),
        (lambda docs: docs[3].update(value="-10000"), "strictly descending"),
        (lambda docs: docs[1].update(value=100), "vilna-prod: value must be"),
        (lambda docs: docs[0].update(value=2000000), "vilna-platform: value must"),
        (lambda docs: docs[2].update(value=-500), "vilna-batch: value must be"),
        (lambda docs: docs[3].update(value=-20000), "vilna-test: value must be"),
        (lambda docs: docs[3].update(preemptionPolicy="PreemptLowerPriority"), "Never"),
        (lambda docs: docs[2].pop("preemptionPolicy"), "preemptionPolicy"),
        (lambda docs: docs[0].update(preemptionPolicy="Never"), "preemptionPolicy"),
        (lambda docs: docs[1].update(globalDefault=True), "globalDefault"),
        (lambda docs: docs[1].pop("globalDefault"), "globalDefault"),
        (lambda docs: docs[0]["metadata"].pop("annotations"), "Delete=false"),
        (lambda docs: docs[0].update(kind="Role"), "kind"),
        (lambda docs: docs[0].update(apiVersion="v1"), "apiVersion"),
        (lambda docs: docs[0].pop("description"), "description is required"),
        (lambda docs: docs[0].update(description="  "), "description is required"),
    ],
)
def test_pt013_class_policy(tree: Path, change: Any, needle: str) -> None:
    docs = class_docs()
    change(docs)
    put_classes(tree, docs)
    found = findings(tree, "PT013")
    assert found
    assert all(item.startswith(f"PT013 {CLASS_FILE} : ") for item in found)
    assert any(needle in item for item in found)


def test_pt008_only_the_argocd_project_may_write_priority_class(tree: Path) -> None:
    edit(
        tree,
        "platform/projects/addon-argocd.yaml",
        lambda data: data["spec"]["clusterResourceWhitelist"].append(
            {"group": "scheduling.k8s.io", "kind": "PriorityClass"}
        ),
    )
    assert findings(tree, "PT008") == []
    add_other_project(
        tree,
        lambda data: data["spec"].update(
            clusterResourceWhitelist=[
                {"group": "scheduling.k8s.io", "kind": "PriorityClass"}
            ]
        ),
    )
    assert len(findings(tree, "PT008")) == 1


def fake_helm(text: str) -> Any:
    seen: list[list[str]] = []

    def runner(argv: list[str], **kwargs: Any) -> Any:
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=text, stderr="")

    runner.seen = seen  # type: ignore[attr-defined]
    return runner


def class_render(*extra: Any, drop: str | None = None) -> str:
    docs = [d for d in class_docs() if d["metadata"]["name"] != drop]
    return yaml.safe_dump_all([*docs, *extra], sort_keys=False)


def test_rendered_classes_accept_the_reviewed_four() -> None:
    other = {"kind": "ConfigMap", "metadata": {"name": "ignored"}}
    text = class_render(other)
    assert pt.rendered_priority_problems(text, class_docs()) == []
    stripped = [
        {k: v for k, v in d.items() if k != "globalDefault"} for d in class_docs()
    ]
    text = yaml.safe_dump_all(stripped, sort_keys=False)
    assert pt.rendered_priority_problems(text, class_docs()) == []


def test_rendered_classes_reject_an_extra_class() -> None:
    extra = {"kind": "PriorityClass", "metadata": {"name": "vilna-extra"}, "value": 5}
    assert pt.rendered_priority_problems(class_render(extra), class_docs()) == [
        "vilna-extra: PriorityClass is not one of the reviewed four"
    ]


def test_rendered_classes_reject_a_missing_class() -> None:
    assert pt.rendered_priority_problems(
        class_render(drop="vilna-test"), class_docs()
    ) == ["vilna-test: reviewed PriorityClass is missing from the render"]


def test_rendered_classes_reject_changed_or_repeated_classes() -> None:
    changed = dict(class_docs()[1], value=7, globalDefault=True)
    text = class_render(changed)
    problems = pt.rendered_priority_problems(text, class_docs())
    assert len(problems) == 1 and problems[0].startswith("vilna-prod: ")
    assert "7" in problems[0] and "True" in problems[0]


def test_cli_check_helm_renders_every_environment(
    tree: Path, tmp_path: Path, capsys: Any
) -> None:
    helm = write(tmp_path, "helm", "#!/bin/sh\n")
    runner = fake_helm(class_render())
    argv = ["check", "--root", str(tree), "--helm", str(helm)]
    assert pt.main(argv, pt.Deps(runner=runner)) == 0
    # Every environment for PT013, then test and prod of the one add-on for PT016.
    assert len(runner.seen) == len(pt.ENVIRONMENTS) + 2
    extra = {"kind": "PriorityClass", "metadata": {"name": "vilna-extra"}, "value": 5}
    bad = fake_helm(class_render(extra))
    assert pt.main(argv, pt.Deps(runner=bad)) == 1
    err = capsys.readouterr().err
    assert f"PT013 {ADDON} render[prod]: vilna-extra: PriorityClass" in err


def crd(plural: str, group: str = pt.MONITORING_GROUP) -> dict[str, Any]:
    spec = {"group": group, "names": {"plural": plural}}
    return {"kind": "CustomResourceDefinition", "spec": spec}


def test_pt016_only_the_two_reviewed_crds_of_one_addon() -> None:
    both = [crd(plural) for plural in pt.MONITORING_PLURALS]
    other = crd("vmagents", "operator.victoriametrics.com")

    def problem(addon: str, *docs: Any) -> str | None:
        return pt.monitoring_crd_problem(addon, yaml.safe_dump_all([None, *docs]))

    assert problem("monitoring-crds", *both, other) is None
    assert problem("observability", other) is None
    for docs in (both[:1], [*both, crd("prometheuses")], [*both, both[0]], []):
        assert "must be exactly" in str(problem("monitoring-crds", *docs))
    assert "got ['prometheusrules', 'servicemonitors']" in str(problem("edge", *both))
    wrapped = {"kind": "List", "items": [crd("probes")]}
    assert "got ['probes']" in str(problem("edge", wrapped))


def test_pt016_an_operator_crd_in_any_enabled_addon_fails_the_check(
    tree: Path, tmp_path: Path, capsys: Any
) -> None:
    helm = write(tmp_path, "helm", "#!/bin/sh\n")
    runner = fake_helm(class_render(crd("prometheuses")))
    argv = ["check", "--root", str(tree), "--helm", str(helm)]
    assert pt.main(argv, pt.Deps(runner=runner)) == 1
    err = capsys.readouterr().err
    for env in ("test", "prod"):
        assert f"PT016 {ADDON} render[{env}]: monitoring.coreos.com CRDs" in err
    assert runner.seen[-1][-2:] == ["--set", "enabled=true"]
    assert "--include-crds" in runner.seen[-1]


@pytest.mark.parametrize(
    ("line", "found"),
    [
        ("        image: registry.k8s.io/autoscaling/cluster-autoscaler:v1.34.2", True),
        ('      - image: "public.ecr.aws/karpenter/controller:1.8.1"', True),
        ("apiVersion: karpenter.sh/v1", True),
        ("apiVersion: autoscaling.k8s.io/v1", True),
        ("apiVersion: autoscaling/v2", False),
        ("  # image: cluster-autoscaler", False),
        ("  name: cluster-autoscaler-dashboard", False),
    ],
)
def test_pt018_no_addon_brings_a_node_autoscaler(
    tree: Path, tmp_path: Path, capsys: Any, line: str, found: bool
) -> None:
    helm = write(tmp_path, "helm", "#!/bin/sh\n")
    # The other rules see an object that they do not know.
    doc = line if line.startswith("apiVersion") else f"spec:\n{line}"
    runner = fake_helm(class_render())

    def render(argv: Any, *args: Any, **kwargs: Any) -> Any:
        result = runner(argv, *args, **kwargs)
        if "enabled=true" in argv:
            result.stdout += f"\n---\n{doc}\n"
        return result

    argv = ["check", "--root", str(tree), "--helm", str(helm)]
    assert pt.main(argv, pt.Deps(runner=render)) == int(found)
    err = capsys.readouterr().err
    for env in ("test", "prod"):
        assert (f"PT018 {ADDON} render[{env}]: node autoscaler" in err) is found


def test_cli_check_helm_must_be_a_file(tree: Path, capsys: Any) -> None:
    argv = ["check", "--root", str(tree), "--helm", str(tree / "nope")]
    assert pt.main(argv) == 2
    assert "is not a file" in capsys.readouterr().err


@pytest.mark.parametrize("broken", ["missing", "malformed"])
def test_cli_check_helm_keeps_pt010_when_the_class_file_cannot_load(
    tree: Path, tmp_path: Path, capsys: Any, broken: str
) -> None:
    helm = write(tmp_path, "helm", "#!/bin/sh\n")
    if broken == "missing":
        (tree / CLASS_FILE).unlink()
    else:
        (tree / CLASS_FILE).write_text("a: [\n", encoding="utf-8")
    runner = fake_helm(class_render())
    argv = ["check", "--root", str(tree), "--helm", str(helm)]
    assert pt.main(argv, pt.Deps(runner=runner)) == 1
    assert len(runner.seen) == 2
    assert "PT010" in capsys.readouterr().err


# ---------------------------------------- PT017, the parts that prod never has


@pytest.fixture
def switches(tmp_path: Path) -> Path:
    for name, _path in pt.TEST_ONLY_SWITCHES:
        for file in ("values.yaml", "values-prod.yaml"):
            target = tmp_path / "platform/addons" / name / file
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / "platform/addons" / name / file, target)
    return tmp_path


def pt017(root: Path) -> list[str]:
    checker = pt.Checker(root)
    pt._check_test_only(checker)
    return [item.render() for item in checker.findings]


@pytest.mark.parametrize("file", ["values.yaml", "values-prod.yaml"])
@pytest.mark.parametrize("value", [True, "true", 1, 0, None, "false"])
@pytest.mark.parametrize(("name", "path"), pt.TEST_ONLY_SWITCHES)
def test_pt017_refuses_every_part_in_prod(
    switches: Path, name: str, path: tuple[str, ...], value: Any, file: str
) -> None:
    assert pt017(switches) == []
    if file == "values.yaml":
        prod = switches / "platform/addons" / name / "values-prod.yaml"
        prod.write_text("{}\n", encoding="utf-8")
    target = switches / "platform/addons" / name / file
    data = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    node = data
    for key in path[:-1]:
        node = node.setdefault(key, {})
    node[path[-1]] = value
    target.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert pt017(switches) == [
        f"PT017 platform/addons/{name}/values-prod.yaml {'.'.join(path)}: must stay "
        "false: this part is only for the test cluster"
    ]


def test_pt017_is_part_of_the_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pt, "TEST_ONLY_SWITCHES", (("cloudflared", ("enabled",)),))
    assert "PT017" in {item.rule for item in pt.run_check(ROOT)}


# ------------------------------------------------------------ PT015, pinned RBAC

ROLLOUTS = "platform/addons/argo-rollouts"
RBAC_FILE = "platform/rbac/argo-rollouts.yaml"


def role(verbs: list[str], namespace: str | None = "website") -> dict[str, Any]:
    meta = {"name": "controller", "labels": {"ignored": "yes"}}
    if namespace:
        meta["namespace"] = namespace
    return {
        "apiVersion": "rbac.authorization.k8s.io/v1",
        "kind": "Role",
        "metadata": meta,
        "rules": [{"apiGroups": [""], "resources": ["pods"], "verbs": verbs}],
    }


def rbac_messages(tree: Path, *docs: Any) -> list[str]:
    runner = fake_helm(yaml.safe_dump_all([None, {"kind": "Service"}, *docs]))
    found = pt._rbac_findings(tree, "helm", runner)
    assert all("enabled=true" in argv for argv in runner.seen)
    return [item.render() for item in found]


@pytest.fixture
def pinned(tree: Path) -> Path:
    (tree / ROLLOUTS).mkdir(parents=True)
    write(tree, RBAC_FILE, {env: [role(["list"])] for env in pt.ENVIRONMENTS})
    return tree


def test_pt015_reviewed_rbac_passes(pinned: Path) -> None:
    assert rbac_messages(pinned, role(["list"])) == []


def test_pt015_an_absent_addon_is_skipped(tree: Path) -> None:
    assert rbac_messages(tree, role(["list"])) == []


def test_pt015_needs_the_pin_file(pinned: Path) -> None:
    (pinned / RBAC_FILE).unlink()
    with pytest.raises(pt.UsageError):
        rbac_messages(pinned, role(["list"]))


@pytest.mark.parametrize(
    ("docs", "name"),
    [
        ([role(["list", "get"])], "Role/website/controller"),
        ([role(["list"]), role(["*"])], "Role/website/controller"),
        ([role(["list"]), role(["list"], "other")], "Role/other/controller"),
        ([role(["list"]), role(["list"], None)], "Role/argo-rollouts/controller"),
        (
            [role(["list"]), {**role(["list"], None), "kind": "ClusterRole"}],
            "ClusterRole/controller",
        ),
        ([], "Role/website/controller"),
    ],
)
def test_pt015_any_other_rbac_fails(pinned: Path, docs: list[Any], name: str) -> None:
    assert rbac_messages(pinned, *docs) == [
        f"PT015 {RBAC_FILE} {env}: {name} differs from the render"
        for env in pt.ENVIRONMENTS
    ]


def test_pt015_an_environment_without_pins_allows_no_rbac(pinned: Path) -> None:
    edit(pinned, RBAC_FILE, lambda data: data.pop("prod"))
    assert len(rbac_messages(pinned, role(["list"]))) == 1


def test_pt012_only_reviewed_rbac_files_may_name_the_api_group(tree: Path) -> None:
    rule = "rules:\n  - apiGroups: [argoproj.io]\n    resources: [rollouts]\n"
    for addon in pt.ROLLOUTS_SERVICES:
        write(tree, f"platform/addons/{addon}/templates/rbac.yaml", rule)
    write(tree, pt.STATUS_RBAC_FILE, rule)
    write(tree, pt.VIEW_RBAC_FILE, rule)
    write(tree, f"{ROLLOUTS}/templates/other.yaml", rule)
    assert pt012(tree) == [f"PT012 {ROLLOUTS}/templates/other.yaml : {ARGO_MSG}"]


@pytest.mark.parametrize(
    "path", [pt.LOAD_JOBS_FILE, pt.SMOKE_JOBS_FILE, pt.ROUTE_JOBS_FILE]
)
def test_pt012_a_job_policy_may_name_only_the_label_of_a_run(
    tree: Path, path: str
) -> None:
    write(tree, path, "k in ['analysisrun.argoproj.io/uid', 'x']\n")
    assert pt012(tree) == []
    write(tree, path, "group: argoproj.io\n")
    assert pt012(tree) == [f"PT012 {path} : {ARGO_MSG}"]


@pytest.mark.parametrize(
    "text",
    [
        "apiVersion: argoproj.io/v1alpha1\n",
        "      - apiGroups: [argoproj.io]\n",
        "      - apiGroups: [argoproj.io]\n        resources: [applications]\n",
        "expression: object.apiVersion == 'argoproj.io/v1alpha1'\n",
        "kind: Application\n",
    ],
)
def test_pt012_the_analysis_policy_may_name_the_group_only_in_its_rule(
    tree: Path, text: str
) -> None:
    policy = (ROOT / pt.ANALYSIS_FILE).read_text(encoding="utf-8")
    write(tree, pt.ANALYSIS_FILE, policy)
    assert pt012(tree) == []
    write(tree, pt.ANALYSIS_FILE, policy + text)
    assert pt012(tree) == [f"PT012 {pt.ANALYSIS_FILE} : {ARGO_MSG}"]


def test_pt012_the_delete_policy_may_name_only_the_sync_options(tree: Path) -> None:
    write(tree, pt.STATEFUL_FILE, "'argocd.argoproj.io/sync-options' in annotations\n")
    assert pt012(tree) == []
    write(tree, pt.STATEFUL_FILE, "'argocd.argoproj.io/other' in annotations\n")
    assert pt012(tree) == [f"PT012 {pt.STATEFUL_FILE} : {ARGO_MSG}"]


@pytest.mark.parametrize(
    "text",
    [
        "apiVersion: argoproj.io/v1alpha1\n",
        "  - apiGroups: [argoproj.io, apps]\n",
        "  - apiGroups: [argoproj.io] # AppProject\n",
        "  - apiGroups: [argoproj.io]\nkind: Application\n",
    ],
)
def test_pt012_the_rollouts_rbac_exemption_is_one_exact_line(
    tree: Path, text: str
) -> None:
    file = f"{ROLLOUTS}/templates/rbac.yaml"
    write(tree, file, text)
    assert pt012(tree) == [f"PT012 {file} : {ARGO_MSG}"]


def test_the_rollouts_project_cannot_grant_cluster_wide_rights() -> None:
    spec = load(ROOT, "platform/projects/addon-argo-rollouts.yaml")["spec"]
    assert [item["kind"] for item in spec["clusterResourceWhitelist"]] == [
        "CustomResourceDefinition"
    ]
    for docs in load(ROOT, RBAC_FILE).values():
        assert {doc["kind"] for doc in docs} == {"Role", "RoleBinding"}
        assert {doc["roleRef"]["kind"] for doc in docs if "roleRef" in doc} == {"Role"}


# What one controller may do and the others may not: {add-on: rule}.
EXTRA_RULES = {
    "argo-rollouts-api-gateway": {
        "apiGroups": [""],
        "resources": ["pods/eviction"],
        "verbs": ["create"],
    }
}
COPIES = [item for item in pt.ROLLOUTS_SERVICES.items() if item[1] != "website"]


def renamed(node: Any, service: str) -> Any:
    """What the add-on of the website would be for ``service``."""
    text = yaml.safe_dump(node, sort_keys=True).replace("website", service)
    return yaml.safe_load(text)


@pytest.mark.parametrize(("addon", "service"), COPIES)
def test_the_controller_of_a_service_is_a_copy_of_the_first(
    addon: str, service: str
) -> None:
    copy = f"platform/addons/{addon}"
    for env in pt.ENVIRONMENTS:
        want = renamed(load(ROOT, f"{ROLLOUTS}/values-{env}.yaml"), service)
        got = load(ROOT, f"{copy}/values-{env}.yaml")
        # The CRM is on in both live environments (docs/crm-launch.md, steps 6 and 10),
        # user-service and the gateway too. Another service is off until its launch
        # (docs/backend-launch.md).
        on = (service, env) in {
            ("crm", "test"),
            ("crm", "prod"),
            ("user-service", "test"),
            ("user-service", "prod"),
            ("api-gateway", "test"),
            ("api-gateway", "prod"),
        }
        assert got == {**want, "enabled": on}, env
        spaces = load(ROOT, f"platform/addons/namespaces/values-{env}.yaml")
        # The namespace may come first, never the add-on.
        space = spaces["namespaces"].get(addon, {"enabled": False})
        assert space["enabled"] or not got["enabled"], env
    want, got = (load(ROOT, f"{item}/values.yaml") for item in (ROLLOUTS, copy))
    # The first add-on owns the CRDs.
    del want["argo-rollouts"]["crdAnnotations"]
    assert got["argo-rollouts"].pop("installCRDs") is False
    # Each controller has an account of its own, with the name of its release.
    for item, name in ((want, "argo-rollouts"), (got, addon)):
        assert item["argo-rollouts"]["serviceAccount"].pop("name") == name
    assert got == want
    archive = "charts/argo-rollouts-2.43.12.tgz"
    for name in (archive, "templates/_verify.tpl", "templates/verify.yaml"):
        first, second = ((ROOT / item / name).read_bytes() for item in (ROLLOUTS, copy))
        assert first == second, name


@pytest.mark.parametrize("addon", ["argo-rollouts", *(item[0] for item in COPIES)])
def test_the_example_of_verify_keeps_what_the_controller_has(addon: str) -> None:
    chart = f"platform/addons/{addon}"
    values = load(ROOT, f"{chart}/values.yaml")
    example = load(ROOT, f"{chart}/tests/values/verify.yaml")
    assert values["verify"]["enabled"] is False
    assert example["verify"].keys() == values["verify"].keys()
    now, then = (item["argo-rollouts"]["controller"] for item in (values, example))
    assert then.keys() - now.keys() == {"metricProviderPlugins"}
    # Helm replaces a list as a whole, so the example must repeat what is there.
    for name in ("initContainers", "volumes", "volumeMounts"):
        assert then[name][: len(now[name])] == now[name], name


@pytest.mark.parametrize("addon", [item[0] for item in COPIES])
def test_the_templates_of_the_copies_differ_only_in_the_name(addon: str) -> None:
    for item in sorted(
        (ROOT / "platform/addons/argo-rollouts-crm/templates").iterdir()
    ):
        text = (ROOT / f"platform/addons/{addon}/templates/{item.name}").read_text()
        if addon in EXTRA_RULES and item.name == "rbac.yaml":
            text, count = re.subn(
                r"  # Only the gateway: .*\n(?:  #.*\n)*"
                r"  - apiGroups: \[\"\"\]\n    resources: \[pods/eviction\]\n"
                r"    verbs: \[create\]\n",
                "",
                text,
            )
            assert count == 1
        assert text.replace(addon, "argo-rollouts-crm") == item.read_text(), item.name


@pytest.mark.parametrize(("addon", "service"), COPIES)
def test_the_controller_of_a_service_has_the_same_rights_in_its_own_namespaces(
    addon: str, service: str
) -> None:
    first = load(ROOT, RBAC_FILE)
    second = load(ROOT, f"platform/rbac/{addon}.yaml")
    assert first.keys() == second.keys()
    for env, docs in second.items():
        spaces = {doc["metadata"]["namespace"] for doc in docs}
        target = service if env == "prod" else f"{service}-test"
        assert spaces == {addon, target}
        for want, got in zip(first[env], docs, strict=True):
            assert got["metadata"]["name"] == want["metadata"]["name"]
            rules = want.get("rules")
            if got["kind"] == "Role" and want["metadata"]["name"].endswith("workloads"):
                rules = [*rules, *filter(None, [EXTRA_RULES.get(addon)])]
            assert got.get("rules") == rules
            assert got.get("roleRef") == want.get("roleRef")
            subject = {"kind": "ServiceAccount", "name": addon, "namespace": addon}
            assert got.get("subjects", [subject]) == [subject]
    spec = load(ROOT, f"platform/projects/addon-{addon}.yaml")["spec"]
    assert spec["clusterResourceWhitelist"] == []
    targets = {item["namespace"] for item in spec["destinations"]}
    assert targets == {addon, service, f"{service}-test"}


# ------------------------------------------------ objects wrapped in a List


def wrap(*items: Any, kind: str = "List") -> dict[str, Any]:
    return {"apiVersion": "v1", "kind": kind, "items": list(items)}


@pytest.mark.parametrize("kind", ["List", "RoleList", "Anything"])
def test_pt015_a_wrapped_reviewed_role_is_seen(pinned: Path, kind: str) -> None:
    assert rbac_messages(pinned, wrap(role(["list"]), kind=kind)) == []


@pytest.mark.parametrize(
    ("extra", "name"),
    [
        (role(["*"], "other"), "Role/other/controller"),
        (
            {**role(["*"], None), "kind": "ClusterRoleBinding"},
            "ClusterRoleBinding/controller",
        ),
        (
            {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": "extra"}},
            "Namespace/extra",
        ),
    ],
)
@pytest.mark.parametrize("depth", [0, 1, 2])
def test_pt015_wrapped_objects_do_not_escape(
    pinned: Path, extra: dict[str, Any], name: str, depth: int
) -> None:
    doc = extra
    for _ in range(depth):
        doc = wrap(None, "text", doc)
    assert rbac_messages(pinned, role(["list"]), doc) == [
        f"PT015 {RBAC_FILE} {env}: {name} differs from the render"
        for env in pt.ENVIRONMENTS
    ]


def test_pt013_a_wrapped_priority_class_does_not_escape() -> None:
    extra = {"kind": "PriorityClass", "metadata": {"name": "vilna-extra"}, "value": 5}
    problems = pt.rendered_priority_problems(class_render(wrap(extra)), class_docs())
    assert problems == ["vilna-extra: PriorityClass is not one of the reviewed four"]


def test_pt012_a_wrapped_argo_object_does_not_escape(tree: Path) -> None:
    project = load(tree, ADDON_PROJECT_FILE)
    write(tree, f"{ADDON}/templates/extra.yaml", wrap(wrap(project)))
    assert pt012(tree) == [f"PT012 {ADDON}/templates/extra.yaml : {ARGO_MSG}"]


def test_pt012_a_list_cannot_hide_a_project_that_allows_namespaces(tree: Path) -> None:
    project = load(tree, ADDON_PROJECT_FILE)
    project["metadata"]["name"] = "hidden"
    kinds = [{"group": "", "kind": "Namespace"}]
    project["spec"]["clusterResourceWhitelist"] = kinds
    write(tree, "platform/projects/hidden.yaml", wrap(project))
    write(tree, "platform/applicationsets/hidden.yaml", wrap(project))
    for rel in ("projects", "applicationsets"):
        edit(
            tree,
            f"platform/{rel}/kustomization.yaml",
            lambda data: data["resources"].append("hidden.yaml"),
        )
    assert pt012(tree) == [
        "PT012 platform/projects/hidden.yaml kind: every document must be a AppProject",
        "PT012 platform/applicationsets/hidden.yaml kind: "
        "every document must be a ApplicationSet",
    ]


# --------------------------- PT015, nothing but the pinned RBAC in other namespaces


def foreign(kind: str, namespace: str | None) -> dict[str, Any]:
    meta = {"name": "extra", **({"namespace": namespace} if namespace else {})}
    return {"apiVersion": "v1", "kind": kind, "metadata": meta}


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize(
    "kind",
    [
        "Deployment",
        "NetworkPolicy",
        "ConfigMap",
        "ServiceAccount",
        "PodDisruptionBudget",
    ],
)
@pytest.mark.parametrize("namespace", ["website", "website-test", "kube-system"])
def test_pt015_only_pinned_rbac_in_another_namespace(
    pinned: Path, namespace: str, kind: str, wrapped: bool
) -> None:
    extra = foreign(kind, namespace)
    doc = wrap(wrap(extra)) if wrapped else extra
    assert rbac_messages(pinned, role(["list"]), doc) == [
        f"PT015 {RBAC_FILE} {env}: {kind}/{namespace}/extra is not allowed outside "
        "the namespace argo-rollouts"
        for env in pt.ENVIRONMENTS
    ]


def test_pt015_a_reviewed_object_may_go_into_another_namespace(
    monkeypatch: pytest.MonkeyPatch, pinned: Path
) -> None:
    allowed = {"argo-rollouts": frozenset({"ConfigMap/website/extra"})}
    monkeypatch.setattr(pt, "ADDON_FOREIGN_OBJECTS", allowed)
    extra = foreign("ConfigMap", "website")
    assert rbac_messages(pinned, role(["list"]), extra) == []
    other = foreign("ConfigMap", "website-test")
    assert len(rbac_messages(pinned, role(["list"]), other)) == len(pt.ENVIRONMENTS)


# ------------------------------------------- PT019, passwords sealed for a service


def sealed(namespace: str, **template: Any) -> dict[str, Any]:
    doc = foreign("SealedSecret", namespace)
    return {**doc, "spec": {"template": {"type": pt.SEALED_COPY_TYPE, **template}}}


@pytest.fixture
def copies(pinned: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    allowed = {"argo-rollouts": frozenset({"SealedSecret/website/extra"})}
    monkeypatch.setattr(pt, "ADDON_FOREIGN_OBJECTS", allowed)
    write(pinned, pt.ROUTES_FILE, {"routeSecrets": {"namespaces": ["crm"]}})
    return pinned


def copy_problems(tree: Path, doc: Any) -> list[str]:
    messages = rbac_messages(tree, role(["list"]), doc)
    return [item for item in messages if item.startswith("PT019")]


def test_pt019_a_namespace_with_routes_gets_no_sealed_secret(copies: Path) -> None:
    assert rbac_messages(copies, role(["list"])) == []
    write(copies, pt.ROUTES_FILE, {"routeSecrets": {"namespaces": ["website"]}})
    assert rbac_messages(copies, role(["list"])) == [
        "PT019 platform/addons/argo-rollouts SealedSecret/website/extra: "
        "its namespace has routes, so Traefik could read the Secret"
    ]


@pytest.mark.parametrize("routes", [{}, {"namespaces": []}, {"namespaces": "crm"}])
def test_pt019_needs_the_list_of_the_namespaces_with_routes(
    copies: Path, routes: Any
) -> None:
    write(copies, pt.ROUTES_FILE, {"routeSecrets": routes})
    with pytest.raises(pt.UsageError, match="must list routeSecrets.namespaces"):
        rbac_messages(copies, role(["list"]))


@pytest.mark.parametrize(
    ("namespace", "env"), [("website", "test"), ("website-test", "prod")]
)
def test_pt019_a_password_stays_in_its_environment(
    copies: Path, namespace: str, env: str
) -> None:
    assert copy_problems(copies, sealed(namespace)) == [
        f"PT019 platform/addons/argo-rollouts {env}: SealedSecret/{namespace}/extra: "
        f"belongs to the other environment, not to {env}"
    ]


@pytest.mark.parametrize("scope", pt.SEALED_SCOPES)
def test_pt019_a_password_keeps_its_type_and_scope(copies: Path, scope: str) -> None:
    def ends(doc: dict[str, Any]) -> set[str]:
        found = [i for i in copy_problems(copies, doc) if " test: " not in i]
        assert len(found) in (0, 2), "local and prod"
        return {item.rsplit(": ", 1)[1] for item in found}

    assert ends(sealed("website")) == set()
    assert ends(foreign("SealedSecret", "website")) == {
        "must become a Secret of the type kubernetes.io/basic-auth"
    }
    wide = {f"sealedsecrets.bitnami.com/{scope}": "true"}
    strict = {"must keep the strict scope of its sealed value"}
    assert ends(sealed("website", metadata={"annotations": wide})) == strict
    doc = sealed("website")
    doc["metadata"]["annotations"] = wide
    assert ends(doc) == strict


PLAIN = "must hold nothing but the username in plain text"
EXTRAS = "must hold the sealed key url, a name and a namespace, and nothing else"


def address() -> dict[str, Any]:
    meta = {"name": "alertmanager-slack", "namespace": "observability"}
    spec = {
        "encryptedData": {"url": "AgA"},
        "template": {"metadata": dict(meta), "type": "Opaque"},
    }
    return {"kind": "SealedSecret", "metadata": dict(meta), "spec": spec}


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        ("spec.template.type", "x", "must become a Secret of the type Opaque"),
        ("spec.template.data", {"url": "plain"}, PLAIN),
        ("spec.template.data", {"username": "x"}, EXTRAS),
        ("spec.encryptedData.other", "AgA", EXTRAS),
        ("spec.encryptedData", None, EXTRAS),
        ("spec.data", "AgA", EXTRAS),
        ("spec.template.immutable", True, EXTRAS),
        ("spec.template.metadata.annotations", {"replicate-to": "website"}, EXTRAS),
        (
            "metadata.annotations",
            {"sealedsecrets.bitnami.com/cluster-wide": "true"},
            "must keep the strict scope of its sealed value",
        ),
    ],
)
def test_pt019_the_address_of_the_receiver_holds_one_sealed_key(
    copies: Path, path: str, value: Any, message: str
) -> None:
    """One name is excepted from the rule for passwords, in every environment."""
    assert copy_problems(copies, address()) == []
    doc = address()
    *parents, last = path.split(".")
    place: Any = doc
    for key in parents:
        place = place[key]
    place[last] = value
    problems = copy_problems(copies, doc)
    assert len(problems) == len(pt.ENVIRONMENTS)
    assert all(item.endswith(f": {message}") for item in problems)


def test_pt019_another_name_is_no_exception(copies: Path) -> None:
    other = address()
    other["metadata"]["name"] = "extra"
    assert len(copy_problems(copies, other)) == len(pt.ENVIRONMENTS)


def test_pt019_a_password_is_never_plain_text(copies: Path) -> None:
    problems = copy_problems(copies, sealed("website", data={"password": "plain"}))
    assert [item for item in problems if " test: " not in item and PLAIN in item]
    named = copy_problems(copies, sealed("website", data={"username": "x"}))
    assert not [item for item in named if " test: " not in item]


@pytest.mark.parametrize("env", pt.ENVIRONMENTS)
def test_the_receiver_is_on_only_with_its_address(env: str) -> None:
    """Else Argo CD shows an empty Application as Healthy, and no Secret exists."""
    base = load(ROOT, "platform/addons/alert-receiver/values.yaml")
    own = load(ROOT, f"platform/addons/alert-receiver/values-{env}.yaml")
    assert set(own) <= set(base)
    assert set(own.get("slack", {})) <= set(base["slack"])
    assert not own["enabled"] or own["slack"]["encryptedUrl"]


def test_the_receiver_seals_exactly_what_alertmanager_reads() -> None:
    (item,) = pt.ADDON_FOREIGN_OBJECTS["alert-receiver"]
    assert item in pt.SEALED_OPAQUE
    kind, namespace, name = item.split("/")
    values = load(ROOT, "platform/addons/observability/values.yaml")["alertmanager"]
    assert (kind, namespace) == ("SealedSecret", "observability")
    assert name == values["slack"]["secretName"]
    spec = load(ROOT, "platform/projects/addon-alert-receiver.yaml")["spec"]
    assert spec["clusterResourceWhitelist"] == []
    assert spec["namespaceResourceWhitelist"] == [
        {"group": "bitnami.com", "kind": "SealedSecret"}
    ]


def test_pt019_the_real_tree_seals_nothing_for_a_namespace_with_routes() -> None:
    assert pt._route_findings(ROOT) == []


@pytest.mark.parametrize("namespace", [None, "argo-rollouts"])
def test_pt015_other_kinds_stay_free_in_the_own_namespace(
    pinned: Path, namespace: str | None
) -> None:
    extra = foreign("NetworkPolicy", namespace)
    assert rbac_messages(pinned, role(["list"]), extra) == []


def test_pt015_pins_the_rules_of_an_allowed_network_policy(
    monkeypatch: pytest.MonkeyPatch, pinned: Path
) -> None:
    allowed = {"argo-rollouts": frozenset({"NetworkPolicy/website/extra"})}
    monkeypatch.setattr(pt, "ADDON_FOREIGN_OBJECTS", allowed)
    reviewed = {
        **foreign("NetworkPolicy", "website"),
        "spec": {"podSelector": {"a": 1}},
    }
    pins = {env: [role(["list"]), reviewed] for env in pt.ENVIRONMENTS}
    write(pinned, RBAC_FILE, pins)
    assert rbac_messages(pinned, role(["list"]), reviewed) == []
    wider = {**reviewed, "spec": {"podSelector": {}}}
    for rendered in ([wider], [reviewed, wider], []):
        found = rbac_messages(pinned, role(["list"]), *rendered)
        assert len(found) == len(pt.ENVIRONMENTS)
        assert "NetworkPolicy/website/extra differs from the render" in found[0]


def test_pt015_a_pin_cannot_allow_another_kind(pinned: Path) -> None:
    extra = foreign("NetworkPolicy", "website")
    pins = {env: [role(["list"]), extra] for env in pt.ENVIRONMENTS}
    write(pinned, RBAC_FILE, pins)
    assert len(rbac_messages(pinned, role(["list"]), extra)) == len(pt.ENVIRONMENTS)


def test_pt015_covers_every_addon_with_an_extra_namespace(
    pinned: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(pt.ADDON_EXTRA_NAMESPACES, "other", ("website",))
    (pinned / "platform/addons/other").mkdir()
    write(pinned, "platform/rbac/other.yaml", {"test": []})
    found = rbac_messages(pinned, role(["list"]))
    assert found == [
        f"PT015 platform/rbac/other.yaml {env}: "
        "Role/website/controller differs from the render"
        for env in pt.ENVIRONMENTS
    ]


def test_an_addon_renders_with_more_values_files() -> None:
    calls: list[list[str]] = []

    def runner(argv: Any, **_options: Any) -> Any:
        calls.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, "kind: X\n", "")

    extra = [Path("more.yaml"), Path("last.yaml")]
    text = pt.render_enabled_addon(ROOT, "kafka", "test", "helm", runner, extra)
    assert text == "kind: X\n"
    tail = ["--values", "more.yaml", "--values", "last.yaml", "--set", "enabled=true"]
    assert calls[0][-6:] == tail
