"""What the cluster UI and the AI agents may read (issue 375, docs/kube-access.md).

``platform/rbac/cluster-view.yaml`` pins the rights, and PT015 compares it with the
render. This file says what may never be added to them, whatever tool uses the account.
"""

from __future__ import annotations

from typing import Any

import pytest
import yaml
from test_platform_tree_support import ROOT, pt

NAME = "cluster-view"
READ = {"get", "list", "watch"}
# Kinds that hold a credential, give one, or can carry one that git does not show.
CLOSED = {
    "certificatesigningrequests",
    "challenges",
    "clusterrolebindings",
    "clusterroles",
    "configmaps",
    "controllerrevisions",
    "groups",
    "helmchartconfigs",
    "helmcharts",
    "leases",
    "rolebindings",
    "roles",
    "sealedsecrets",
    "secrets",
    "selfsubjectaccessreviews",
    "serviceaccounts",
    "subjectaccessreviews",
    "tokenreviews",
    "users",
    "vmalertmanagerconfigs",
    "vmalertmanagers",
}
# What the owner asked for by name: Argo CD, the Rollouts and the routes.
WANTED = {
    ("argoproj.io", "analysisruns"),
    ("argoproj.io", "applications"),
    ("argoproj.io", "rollouts"),
    ("gateway.networking.k8s.io", "httproutes"),
    ("", "events"),
    ("", "nodes"),
    ("", "pods"),
    ("", "services"),
    ("apps", "deployments"),
}


def load(path: str) -> Any:
    return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))


@pytest.mark.parametrize("env", pt.ENVIRONMENTS)
def test_the_account_only_reads_and_only_named_kinds(env: str) -> None:
    role, binding = load(f"platform/rbac/{NAME}.yaml")[env]
    assert (role["kind"], binding["kind"]) == ("ClusterRole", "ClusterRoleBinding")
    assert set(role) == {"apiVersion", "kind", "metadata", "rules"}
    granted = set()
    for rule in role["rules"]:
        assert set(rule) == {"apiGroups", "resources", "verbs"}
        assert set(rule["verbs"]) <= READ
        assert not CLOSED & set(rule["resources"])
        for name in (*rule["apiGroups"], *rule["resources"]):
            # A slash is a subresource: log, exec, attach, portforward, proxy, token.
            assert "*" not in name and "/" not in name
        granted |= {(g, name) for g in rule["apiGroups"] for name in rule["resources"]}
    assert granted >= WANTED


@pytest.mark.parametrize("env", pt.ENVIRONMENTS)
def test_the_rights_belong_to_one_account_alone(env: str) -> None:
    role, binding = load(f"platform/rbac/{NAME}.yaml")[env]
    assert binding["roleRef"]["name"] == role["metadata"]["name"] == NAME
    account = {"kind": "ServiceAccount", "name": NAME, "namespace": NAME}
    assert binding["subjects"] == [account]


def test_the_add_on_is_pinned_and_writes_no_secret_or_other_namespace() -> None:
    assert NAME in pt.RBAC_PINNED
    assert NAME not in pt.ADDON_EXTRA_NAMESPACES
    kinds = {pt.CLUSTER_KIND_ROLE, pt.CLUSTER_KIND_BINDING}
    assert pt.ADDON_CLUSTER_KINDS[NAME] == kinds
    project = load(f"platform/projects/addon-{NAME}.yaml")["spec"]
    allowed = {item["kind"] for item in project["namespaceResourceWhitelist"]}
    assert allowed == {"NetworkPolicy", "ServiceAccount"}


@pytest.mark.parametrize(
    ("env", "rights", "namespace"),
    [("local", False, False), ("test", True, True), ("prod", False, True)],
)
def test_test_goes_first(env: str, rights: bool, namespace: bool) -> None:
    def merged(addon: str) -> Any:
        base = load(f"platform/addons/{addon}/values.yaml")
        return pt._merge(base, load(f"platform/addons/{addon}/values-{env}.yaml"))

    assert merged(NAME)["enabled"] is rights
    assert merged("namespaces")["namespaces"][NAME]["enabled"] is namespace
