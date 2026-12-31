"""What the cluster UI and the AI agents may read (issue 375, docs/kube-access.md).

``platform/rbac/cluster-view.yaml`` pins the rights, and PT015 compares it with the
render. This file says what may never be added to them, whatever tool uses the account.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
import yaml
from test_platform_tree_support import ROOT, pt

# isort: split
# The import above puts `scripts` on the path.
import contabo_preapply_guard as guard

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
    # Without it the view reports the budget of the database primary as a problem.
    ("postgresql.cnpg.io", "clusters"),
}

# The committed switches: the tool with its rights, the way through the connector, and
# the login at Cloudflare. To close the view, change its row here together with the
# switch (docs/kube-access.md, "Close the view"). The route, `serve`, is pinned in
# test_contabo_preapply_guard.py.
SWITCHES = {
    "local": {"tool": False, "way": False, "login": False},
    "test": {"tool": True, "way": True, "login": True},
    "prod": {"tool": True, "way": True, "login": True},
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
    assert allowed == {"Deployment", "NetworkPolicy", "Service", "ServiceAccount"}


@pytest.mark.parametrize(("env", "stack"), [("test", "rehearsal"), ("prod", "main")])
def test_the_add_on_and_the_tunnel_agree(env: str, stack: str) -> None:
    """The host, the Service and the switch of the connector belong together."""
    addon = f"platform/addons/{NAME}"
    values = pt._merge(load(f"{addon}/values.yaml"), load(f"{addon}/values-{env}.yaml"))
    path = ROOT / f"pulumi/clusters/Pulumi.{stack}.yaml"
    config = guard.load_stack_config(path)
    assert values["host"] == f"{guard.ZT_VIEW_LABEL}.{config.zone_name}"
    service = f"http://{NAME}.{NAME}.svc.cluster.local:80"
    assert service == guard.ZT_VIEW_SERVICE
    connector = pt._merge(
        load("platform/addons/cloudflared/values.yaml"),
        load(f"platform/addons/cloudflared/values-{env}.yaml"),
    )
    assert {
        "tool": values["enabled"],
        "way": connector["clusterView"]["enabled"],
        "login": config.view_access_team is not None,
    } == SWITCHES[env]
    assert config.view_access_team or not config.view_serve


@pytest.mark.parametrize("env", ["test", "prod"])
def test_the_view_and_the_proxy_of_the_metrics_agree(env: str) -> None:
    """The view may not ask the DNS, so both add-ons hold the same address."""

    def merged(addon: str) -> Any:
        base = load(f"platform/addons/{addon}/values.yaml")
        return pt._merge(base, load(f"platform/addons/{addon}/values-{env}.yaml"))

    proxy = merged("observability")["view"]
    assert merged(NAME)["metrics"]["address"] == proxy["address"]
    assert proxy["enabled"] is SWITCHES[env]["tool"]


def test_the_tool_has_the_fixes_of_both_critical_advisories() -> None:
    """GHSA-w7q8-74xp-j784 (1.17.0) and GHSA-h4q4-5hfg-qpqc (1.21.5)."""
    (image,) = load("platform/versions.yaml")["addons"][NAME]["images"]
    assert image["name"].endswith("/radar")
    assert tuple(int(part) for part in image["tag"].split(".")) >= (1, 21, 5)


@pytest.mark.parametrize("env", pt.ENVIRONMENTS)
def test_the_committed_switches_and_the_namespace(env: str) -> None:
    def merged(addon: str) -> Any:
        base = load(f"platform/addons/{addon}/values.yaml")
        return pt._merge(base, load(f"platform/addons/{addon}/values-{env}.yaml"))

    assert merged(NAME)["enabled"] is SWITCHES[env]["tool"]
    assert merged("cloudflared")["clusterView"]["enabled"] is SWITCHES[env]["way"]
    assert merged("namespaces")["namespaces"][NAME]["enabled"] is True


def test_the_closed_network_has_no_switch() -> None:
    """Argo CD prunes no last object, so something must stay when the rights go."""
    path = ROOT / f"platform/addons/{NAME}/templates/networkpolicy.yaml"
    assert "{{" not in path.read_text(encoding="utf-8")
    base = load("platform/addons/namespaces/values.yaml")
    for env in pt.ENVIRONMENTS:
        overlay = load(f"platform/addons/namespaces/values-{env}.yaml")
        assert pt._merge(base, overlay)["namespaces"][NAME] == {"enabled": True}


def test_k3s_masks_every_secret_of_its_configuration_on_the_node() -> None:
    """The annotation ``k3s.io/node-args`` repeats the k3s configuration.

    ``isSecret`` in ``pkg/nodeconfig/nodeconfig.go`` of k3s v1.34.13+k3s1 replaces the
    values of exactly these keys, also when they come from a file. Another version or
    another secret key must be checked there before the account may read nodes.
    """
    masked = {
        "agent-token",
        "datastore-endpoint",
        "etcd-s3-access-key",
        "etcd-s3-secret-key",
        "token",
        "vpn-auth",
    }
    # The file from which the nodes install k3s.
    assert load("pulumi/clusters/k3s-pin.json")["version"] == "v1.34.13+k3s1"
    source = (ROOT / "scripts/k3s_first_boot.py").read_text(encoding="utf-8")
    step = source.partition("def step_secrets(")[2].partition("write_file(")[0]
    written = set(re.findall(r'"([a-z0-9-]+): ', step))
    assert written == {"etcd-s3-access-key", "etcd-s3-secret-key", "token"}
    assert written <= masked
