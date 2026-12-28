"""Shared builders for the platform_tree unit tests (a synthetic valid tree)."""

from __future__ import annotations

import copy
import hashlib
import importlib
import shutil
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
pt = importlib.import_module("platform_tree")
tps = importlib.import_module("platform_services")
tpt = importlib.import_module("platform_tenancy")
FIXTURES = ROOT / "tests/fixtures/platform/tenancy"

CANONICAL = pt.CANONICAL_REPO
CHART_BYTES = b"fake argo-cd chart archive"
CHART_SHA = hashlib.sha256(CHART_BYTES).hexdigest()
ARGOCD_IMAGE = {
    "name": "quay.io/argoproj/argocd",
    "tag": "v3.6.3",
    "digest": "sha256:" + "a" * 64,
}
REDIS_IMAGE = {
    "name": "ecr-public.aws.com/docker/library/redis",
    "tag": "8.6.4-alpine",
    "digest": "sha256:" + "b" * 64,
}
K3D_NODE = {
    "name": "rancher/k3s",
    "tag": "v1.34.13-k3s1",
    "digest": "sha256:" + "c" * 64,
}
KIND_NODE = {"name": "kindest/node", "tag": "v1.34.11", "digest": "sha256:" + "d" * 64}

PINS: dict[str, Any] = {
    "schema_version": 1,
    "tools": {
        "k3d": {"version": "5.9.0", "node_image": K3D_NODE},
        "kind": {"version": "0.33.0", "node_image": KIND_NODE},
    },
    "addons": {
        "argocd": {
            "chart": {
                "name": "argo-cd",
                "source": "local",
                "path": "platform/addons/argocd",
                "version": "10.20.2",
                "digest": "sha256:" + "e" * 64,
            },
            "images": [ARGOCD_IMAGE, REDIS_IMAGE],
        }
    },
}
CHART: dict[str, Any] = {
    "apiVersion": "v2",
    "name": "argocd",
    "version": "10.20.2",
    "annotations": {"vilnacrm.io/upstream-sha256": CHART_SHA},
    "dependencies": [
        {
            "name": "argo-cd",
            "version": "10.20.2",
            "repository": "https://argoproj.github.io/argo-helm",
        }
    ],
}
VALUES_TEXT = f"""# Argo CD core
argo-cd:
  crds:
    install: true
    keep: true
    annotations:
      argocd.argoproj.io/sync-options: Prune=false,Delete=false
  global:
    networkPolicy:
      create: true
    image:
      repository: {ARGOCD_IMAGE["name"]}
      tag: {ARGOCD_IMAGE["tag"]}@{ARGOCD_IMAGE["digest"]}
  configs:
    cm:
      admin.enabled: "false"
  server:
    enabled: false
  dex:
    enabled: false
  commitServer:
    enabled: false
  redis-ha:
    enabled: false
  redis:
    enabled: true
    image:
      repository: {REDIS_IMAGE["name"]}
      tag: {REDIS_IMAGE["tag"]}@{REDIS_IMAGE["digest"]}
  controller:
    replicas: 1
  repoServer:
    replicas: 1
  applicationSet:
    replicas: 1
  notifications:
    enabled: true
"""
DESTINATION = {"server": "https://kubernetes.default.svc", "namespace": "argocd"}
BLACKLIST = [
    {"group": "argoproj.io", "kind": "AppProject"},
    {"group": "argoproj.io", "kind": "Application"},
    {"group": "argoproj.io", "kind": "ApplicationSet"},
]
ROOT_PROJECT: dict[str, Any] = {
    "apiVersion": "argoproj.io/v1alpha1",
    "kind": "AppProject",
    "metadata": {"name": "platform-root", "namespace": "argocd"},
    "spec": {
        "sourceRepos": [CANONICAL],
        "destinations": [DESTINATION],
        "clusterResourceWhitelist": [],
        "namespaceResourceWhitelist": [
            {"group": "argoproj.io", "kind": "AppProject"},
            {"group": "argoproj.io", "kind": "ApplicationSet"},
        ],
    },
}
ADDON_PROJECT: dict[str, Any] = {
    "apiVersion": "argoproj.io/v1alpha1",
    "kind": "AppProject",
    "metadata": {"name": "addon-argocd", "namespace": "argocd"},
    "spec": {
        "sourceRepos": [CANONICAL],
        "destinations": [DESTINATION],
        "clusterResourceWhitelist": [
            {"group": "apiextensions.k8s.io", "kind": "CustomResourceDefinition"},
            {"group": "scheduling.k8s.io", "kind": "PriorityClass"},
        ],
        "namespaceResourceBlacklist": BLACKLIST,
    },
}
APPSET: dict[str, Any] = {
    "apiVersion": "argoproj.io/v1alpha1",
    "kind": "ApplicationSet",
    "metadata": {"name": "addons", "namespace": "argocd"},
    "spec": {
        "goTemplate": True,
        "goTemplateOptions": ["missingkey=error"],
        "syncPolicy": {"preserveResourcesOnDeletion": True},
        "generators": [
            {
                "git": {
                    "repoURL": CANONICAL,
                    "revision": "refs/heads/main",
                    "directories": [{"path": "platform/addons/*"}],
                }
            }
        ],
        "template": {
            "metadata": {"name": "{{ .path.basename }}", "namespace": "argocd"},
            "spec": {
                "syncPolicy": {
                    "automated": {"prune": True, "selfHeal": True},
                    "syncOptions": ["ServerSideApply=true"],
                },
                "project": "addon-{{ .path.basename }}",
                "destination": {
                    "server": "https://kubernetes.default.svc",
                    "namespace": "{{ .path.basename }}",
                },
                "source": {
                    "repoURL": CANONICAL,
                    "targetRevision": "refs/heads/main",
                    "path": "{{ .path.path }}",
                    "helm": {
                        "releaseName": "{{ .path.basename }}",
                        "valueFiles": ["values.yaml", "values-ENV.yaml"],
                    },
                },
            },
        },
    },
}


def root_app(env: str) -> dict[str, Any]:
    """Return a valid root Application for one environment."""
    return {
        "apiVersion": "argoproj.io/v1alpha1",
        "kind": "Application",
        "metadata": {"name": "root", "namespace": "argocd"},
        "spec": {
            "project": "platform-root",
            "source": {
                "repoURL": CANONICAL,
                "targetRevision": "refs/heads/main",
                "path": f"platform/root/{env}",
            },
            "destination": {
                "server": "https://kubernetes.default.svc",
                "namespace": "argocd",
            },
            "syncPolicy": {
                "automated": {"prune": True, "selfHeal": True},
                "syncOptions": ["ServerSideApply=true"],
            },
        },
    }


def overlay(env: str) -> dict[str, Any]:
    """Return a valid root overlay kustomization for one environment."""
    patch = (
        "- op: replace\n"
        "  path: /spec/template/spec/source/helm/valueFiles/1\n"
        f"  value: values-{env}.yaml\n"
    )
    return {
        "apiVersion": "kustomize.config.k8s.io/v1beta1",
        "kind": "Kustomization",
        "resources": ["../../projects", "../../applicationsets"],
        "patches": [
            {
                "target": {
                    "group": "argoproj.io",
                    "kind": "ApplicationSet",
                    "name": "addons",
                },
                "patch": patch,
            },
            *(
                {
                    "target": {
                        "group": "argoproj.io",
                        "kind": "ApplicationSet",
                        "name": name,
                    },
                    "patch": yaml.safe_dump(pt.services_overlay_ops(env)),
                }
                for name in ("services", "services-kafka")
            ),
        ],
    }


def write(root: Path, rel: str, data: Any) -> Path:
    """Write YAML (or raw text/bytes) under the tree root."""
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    elif isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def make_tree(root: Path) -> Path:
    """Build a synthetic platform tree that passes every PT rule."""
    addon = "platform/addons/argocd"
    write(root, "platform/versions.yaml", copy.deepcopy(PINS))
    write(root, f"{addon}/Chart.yaml", copy.deepcopy(CHART))
    write(root, f"{addon}/charts/argo-cd-10.20.2.tgz", CHART_BYTES)
    write(root, f"{addon}/values.yaml", VALUES_TEXT)
    classes = ROOT / addon / "templates/priorityclasses.yaml"
    write(root, f"{addon}/templates/priorityclasses.yaml", classes.read_bytes())
    copies = {"repoServer": {"replicas": 2}, "applicationSet": {"replicas": 2}}
    for env, values in (("local", {}), ("test", {}), ("prod", copies)):
        write(root, f"{addon}/values-{env}.yaml", {"argo-cd": values})
        write(root, f"platform/root/{env}.yaml", root_app(env))
        write(root, f"platform/root/{env}/kustomization.yaml", overlay(env))
    write(
        root,
        "platform/projects/kustomization.yaml",
        {"resources": ["platform-root.yaml", "addon-argocd.yaml"]},
    )
    write(root, "platform/projects/platform-root.yaml", copy.deepcopy(ROOT_PROJECT))
    write(root, "platform/projects/addon-argocd.yaml", copy.deepcopy(ADDON_PROJECT))
    names = ("addons", "services", "services-kafka", "tenancy")
    appsets = {"resources": [f"{name}.yaml" for name in names]}
    write(root, "platform/applicationsets/kustomization.yaml", appsets)
    write(root, "platform/applicationsets/addons.yaml", copy.deepcopy(APPSET))
    write(root, "platform/applicationsets/services.yaml", tps.expected_appset())
    kafka = tps.expected_kafka_appset()
    write(root, "platform/applicationsets/services-kafka.yaml", kafka)
    write(root, "platform/applicationsets/tenancy.yaml", tpt.expected_appset())
    return root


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


def add_tenancy(root: Path, *extra: str) -> Path:
    """Add the real chart and catalog plus fixture tenants and generated projects.

    The tree has no admission policies, so no service is deployed (TN016).
    """
    shutil.copytree(ROOT / "platform/tenancy", root / "platform/tenancy")
    website = load(root, f"{TENANTS}/website.yaml")
    website["tenant"]["deploy"] = {"test": False, "prod": False}
    write(root, f"{TENANTS}/website.yaml", website)
    # The synthetic tree is the website-only tree: other real tenants stay out.
    for other in (ROOT / "platform/tenancy/tenants").glob("*.yaml"):
        if other.stem != "website":
            (root / TENANTS / other.name).unlink()
    for name in extra:
        fixture = FIXTURES / f"tenants/{name}.yaml"
        source = fixture if fixture.is_file() else ROOT / TENANTS / f"{name}.yaml"
        tenant = yaml.safe_load(source.read_text(encoding="utf-8"))
        # The synthetic tree shows how Kafka looks, whatever the real tenant has.
        tenant["tenant"]["kafka"] = True
        tenant["tenant"]["deploy"] = {"test": False, "prod": False}
        write(root, f"{TENANTS}/{name}.yaml", tenant)
    code = tpt.main(["projects", "--write", "--root", str(root)])
    assert code == 0
    return root


TENANTS = "platform/tenancy/tenants"


def load(root: Path, rel: str) -> Any:
    """Load one YAML file of the tree."""
    return yaml.safe_load((root / rel).read_text(encoding="utf-8"))


def rules(root: Path) -> list[str]:
    """Return the rule ids reported for the tree."""
    return [item.rule for item in pt.run_check(root)]
