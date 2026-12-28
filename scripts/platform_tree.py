#!/usr/bin/env python3
"""Check, bootstrap, vendor and end-to-end test the Argo CD platform tree.

``bootstrap`` imports only the standard library, so the first-boot script can
run it with ``python3 -I`` from a checkout of the current ``main``. ``check``,
``vendor`` and ``e2e`` import PyYAML lazily.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import math
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess  # nosec B404
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

CANONICAL_REPO = "https://github.com/VilnaCRM-Org/bootstrap-infrastructure.git"
# Full names: a tag may share a short name, and Argo CD then takes either of them.
REVISION = "refs/heads/main"
PROD_REVISION = "refs/heads/deploy/prod"
ENVIRONMENTS = ("local", "test", "prod")
ARGOCD_NAMESPACE = "argocd"
FIELD_MANAGER = "argocd-bootstrap"
PINS_PATH = "platform/versions.yaml"
ADDONS_DIR = "platform/addons"
PROJECTS_DIR = "platform/projects"
APPSETS_DIR = "platform/applicationsets"
ROOT_DIR = "platform/root"
FIXTURE_DIR = "tests/fixtures/platform/argocd"
TENANCY_FIXTURE_DIR = "tests/fixtures/platform/tenancy"
E2E_LABEL = "vilna.io/e2e-run"
STAGE_STATE = "stage-state.json"
ARTIFACT_DIR = ".artifacts/platform-tree"
UPSTREAM_ANNOTATION = "vilnacrm.io/upstream-sha256"
ROOT_PROJECT = "platform-root"
ADDON_PROJECT_PREFIX = "addon-"
TENANCY_DIR = "platform/tenancy"
TENANTS_DIR = f"{TENANCY_DIR}/tenants"
TENANCY_PROJECT = "platform-tenancy"
SELF_ADDON = "argocd"
MAX_DOWNLOAD_BYTES = 128 * 1024 * 1024
DOWNLOAD_TIMEOUT_SECONDS = 60
HELM_TIMEOUT_SECONDS = 120
DEFAULT_TIMEOUT_SECONDS = 300
POLL_SECONDS = 5.0
RETRY_SECONDS = 2.0
DAEMON_START_SECONDS = 30.0
DEFAULT_ROOT = Path(__file__).resolve().parents[1]

LOOPBACK = "127.0.0.1"
# The public registry of AWS, where Argo CD gets Redis, often refuses a shared address
# such as a GitHub runner (429). An e2e node first asks two others for the same digest.
# The entry of k3d covers the whole registry, so each image of it must be under
# docker/library/ and pinned by digest. A unit test checks that.
AWS_REGISTRY = "ecr-public.aws.com"
MIRRORS = ("mirror.gcr.io", "registry-1.docker.io")
K3D_REGISTRIES = {
    "mirrors": {
        AWS_REGISTRY: {
            "endpoint": [f"https://{mirror}" for mirror in MIRRORS],
            "rewrite": {"^docker/library/": "library/"},
        }
    }
}
ARGOPROJ = "argoproj.io"
ARGOPROJ_KINDS = frozenset(
    {
        (ARGOPROJ, "AppProject"),
        (ARGOPROJ, "Application"),
        (ARGOPROJ, "ApplicationSet"),
    }
)
ROOT_PROJECT_KINDS = frozenset({(ARGOPROJ, "AppProject"), (ARGOPROJ, "ApplicationSet")})
IN_CLUSTER = "https://kubernetes.default.svc"
ROOT_DESTINATIONS = [{"server": IN_CLUSTER, "namespace": ARGOCD_NAMESPACE}]
CLUSTER_KIND_CRD = ("apiextensions.k8s.io", "CustomResourceDefinition")
CLUSTER_KIND_ROLE = ("rbac.authorization.k8s.io", "ClusterRole")
CLUSTER_KIND_BINDING = ("rbac.authorization.k8s.io", "ClusterRoleBinding")
CLUSTER_KIND_PRIORITY = ("scheduling.k8s.io", "PriorityClass")
CLUSTER_KIND_GATEWAY_CLASS = ("gateway.networking.k8s.io", "GatewayClass")
CLUSTER_KIND_POLICY = ("admissionregistration.k8s.io", "ValidatingAdmissionPolicy")
CLUSTER_KIND_POLICY_BINDING = (
    "admissionregistration.k8s.io",
    "ValidatingAdmissionPolicyBinding",
)
# The reviewed policy of cluster-scoped kinds per add-on dir. An add-on story
# appends its own entry in a reviewed pull request (CODEOWNERS gates platform/).
# A kind outside the entry fails PT008; Namespace and wildcards never pass.
ADDON_CLUSTER_KINDS: dict[str, frozenset[tuple[str, str]]] = {
    SELF_ADDON: frozenset(
        {
            CLUSTER_KIND_CRD,
            CLUSTER_KIND_ROLE,
            CLUSTER_KIND_BINDING,
            CLUSTER_KIND_PRIORITY,
        }
    ),
    "edge": frozenset(
        {
            CLUSTER_KIND_CRD,
            CLUSTER_KIND_ROLE,
            CLUSTER_KIND_BINDING,
            CLUSTER_KIND_GATEWAY_CLASS,
            CLUSTER_KIND_POLICY,
            CLUSTER_KIND_POLICY_BINDING,
        }
    ),
    "argo-rollouts": frozenset({CLUSTER_KIND_CRD}),
    "cert-manager": frozenset(
        {
            CLUSTER_KIND_CRD,
            CLUSTER_KIND_ROLE,
            CLUSTER_KIND_BINDING,
            ("admissionregistration.k8s.io", "MutatingWebhookConfiguration"),
            ("admissionregistration.k8s.io", "ValidatingWebhookConfiguration"),
        }
    ),
    "databases": frozenset(
        {
            CLUSTER_KIND_CRD,
            CLUSTER_KIND_ROLE,
            CLUSTER_KIND_BINDING,
            ("admissionregistration.k8s.io", "MutatingWebhookConfiguration"),
            ("admissionregistration.k8s.io", "ValidatingWebhookConfiguration"),
        }
    ),
    "sealed-secrets": frozenset({CLUSTER_KIND_CRD}),
    # Only to ask whose token a service has sent (tokenreviews).
    "api-gateway-access": frozenset({CLUSTER_KIND_ROLE, CLUSTER_KIND_BINDING}),
    "policy-controller": frozenset(
        {
            CLUSTER_KIND_CRD,
            CLUSTER_KIND_ROLE,
            CLUSTER_KIND_BINDING,
            ("admissionregistration.k8s.io", "MutatingWebhookConfiguration"),
            ("admissionregistration.k8s.io", "ValidatingWebhookConfiguration"),
            ("policy.sigstore.dev", "ClusterImagePolicy"),
        }
    ),
    "replicator": frozenset({CLUSTER_KIND_ROLE, CLUSTER_KIND_BINDING}),
    "cluster-view": frozenset({CLUSTER_KIND_ROLE, CLUSTER_KIND_BINDING}),
    "restore-drill": frozenset({CLUSTER_KIND_POLICY, CLUSTER_KIND_POLICY_BINDING}),
    "monitoring-crds": frozenset({CLUSTER_KIND_CRD}),
    "observability": frozenset({CLUSTER_KIND_CRD}),
    "admission-policies": frozenset(
        {
            ("admissionregistration.k8s.io", "ValidatingAdmissionPolicy"),
            ("admissionregistration.k8s.io", "ValidatingAdmissionPolicyBinding"),
        }
    ),
}
# The add-ons with an Argo Rollouts controller, and the one service whose Rollouts each
# runs: v1.10.2 watches one namespace or all of them.
ROLLOUTS_SERVICES: dict[str, str] = {
    "argo-rollouts": "website",
    "argo-rollouts-api-gateway": "api-gateway",
    "argo-rollouts-core-service": "core-service",
    "argo-rollouts-crm": "crm",
    "argo-rollouts-notification-service": "notification-service",
    "argo-rollouts-user-service": "user-service",
}
# Services that need a Secret and that the edge does not serve. The gateway is missing
# on purpose: Traefik reads every Secret of its namespaces (ADR-52).
SEALED_SERVICES = ("core-service", "notification-service", "user-service")
# Local add-ons that run no pod, so their pin has no image (PT009).
ADDONS_WITHOUT_IMAGE = frozenset(
    {
        "namespaces",
        "admission-policies",
        "alert-receiver",
        "api-gateway-access",
        "api-gateway-secrets",
        "cluster-dns",
    }
)
# Extra destination namespaces per add-on dir (reviewed policy). Each controller of
# ROLLOUTS_SERVICES writes one Role and RoleBinding in the namespace whose Rollouts it
# runs.
# `observability` writes Roles in the namespaces that it scrapes, `status-page` in
# those that it reports on (their Roles in `argocd` are part of the add-on `argocd`),
# and so does `release-report`.
# `alert-receiver` puts one sealed address into that of Alertmanager
# (ADDON_FOREIGN_OBJECTS).
# `api-gateway-access` writes the rights of the gateway in its own namespaces and in
# those of the services behind it.
# `databases` puts one sealed password into those of core-service and user-service
# (ADDON_FOREIGN_OBJECTS).
# `restore-drill` works in the namespace of the database operator, and `cluster-dns`
# keeps the second pod of the CoreDNS of k3s (ADDON_FOREIGN_OBJECTS).
# `sealed-secrets` reads its key in `kube-system` and unseals in the others, and
# `replicator` writes its copies in `edge`. `kafka` and `valkey` use the second
# namespace only in test (TEST_NAMESPACE_ADDONS).
ADDON_EXTRA_NAMESPACES: dict[str, tuple[str, ...]] = {
    **{
        addon: (service, f"{service}-test")
        for addon, service in ROLLOUTS_SERVICES.items()
    },
    "alert-receiver": ("observability",),
    "api-gateway-access": (
        "api-gateway",
        "api-gateway-test",
        *(
            f"{service}{suffix}"
            for service in SEALED_SERVICES
            for suffix in ("", "-test")
        ),
    ),
    "cluster-dns": ("kube-system",),
    "databases": (
        "core-service",
        "core-service-test",
        "user-service",
        "user-service-test",
    ),
    "observability": (
        "api-gateway",
        "api-gateway-test",
        "argo-rollouts",
        "argo-rollouts-api-gateway",
        "argo-rollouts-crm",
        "argo-rollouts-user-service",
        "cert-manager",
        "cloudflared",
        "crm",
        "crm-test",
        "databases",
        "edge",
        "kafka",
        "kafka-test",
        "logs",
        "user-service",
        "user-service-test",
        "valkey",
        "valkey-test",
        "website",
        "website-test",
    ),
    "kafka": ("kafka-test",),
    "release-report": (
        "api-gateway",
        "api-gateway-test",
        "user-service",
        "user-service-test",
    ),
    "replicator": ("edge",),
    "restore-drill": ("databases",),
    "sealed-secrets": (
        "kube-system",
        "api-gateway-secrets",
        "backup-copy",
        "cert-manager",
        "databases",
        "kafka",
        "kafka-test",
        "logs",
        "observability",
        "valkey",
        "valkey-test",
        *(
            f"{service}{suffix}"
            for service in SEALED_SERVICES
            for suffix in ("", "-test")
        ),
    ),
    "status-page": (
        "api-gateway-test",
        "crm-test",
        "edge",
        "holding-page",
        "user-service-test",
        "website-test",
    ),
    "valkey": ("valkey-test",),
}
# The only objects besides RBAC that an add-on may write outside its own namespace
# (PT015). platform/rbac/<dir>.yaml pins the spec of a NetworkPolicy.
ADDON_FOREIGN_OBJECTS: dict[str, frozenset[str]] = {
    "alert-receiver": frozenset({"SealedSecret/observability/alertmanager-slack"}),
    # The way of the gateway to the API server.
    "api-gateway-access": frozenset(
        {
            "NetworkPolicy/api-gateway/egress-api-server",
            "NetworkPolicy/api-gateway-test/egress-api-server",
        }
    ),
    "cluster-dns": frozenset(
        {
            "HorizontalPodAutoscaler/kube-system/coredns",
            "PodDisruptionBudget/kube-system/coredns",
        }
    ),
    "databases": frozenset(
        {
            "SealedSecret/core-service/pg-role-core",
            "SealedSecret/core-service-test/pg-role-core",
            "SealedSecret/user-service/pg-role-users",
            "SealedSecret/user-service-test/pg-role-users",
        }
    ),
    "restore-drill": frozenset(
        {
            "ConfigMap/databases/restore-drill",
            "ConfigMap/databases/restore-drill-smoke",
            "ServiceAccount/databases/restore-drill",
            "CronJob/databases/restore-drill-latest",
            "NetworkPolicy/databases/restore-drill",
            "NetworkPolicy/databases/restore-drill-cluster",
            "NetworkPolicy/databases/restore-drill-operator",
            "NetworkPolicy/databases/restore-drill-source",
        }
    ),
}
# Add-ons that write into `<dir>-test` in test, because platform/tenancy sends the pods
# of `<service>-test` there. In every other environment they write into `<dir>`.
TEST_NAMESPACE_ADDONS = frozenset({"kafka", "valkey"})
# PT019: the file that lists the namespaces with routes, and the only type that a
# password has that an add-on seals for the namespace of a service.
ROUTES_FILE = f"{ADDONS_DIR}/admission-policies/values.yaml"
SEALED_COPY_TYPE = "kubernetes.io/basic-auth"
# The reviewed exceptions, which hold no password: the add-on that reads each one has
# the same namespace in every cluster and reads another key.
SEALED_OPAQUE = frozenset({"SealedSecret/observability/alertmanager-slack"})
SEALED_SCOPES = ("cluster-wide", "namespace-wide", "patch", "managed")
# Add-ons whose rendered RBAC must equal platform/rbac/<dir>.yaml (PT015).
RBAC_DIR = "platform/rbac"
RBAC_PINNED = (
    *ROLLOUTS_SERVICES,
    "api-gateway-access",
    "api-gateway-secrets",
    "cert-manager",
    "cluster-view",
    "databases",
    "edge",
    "observability",
    "policy-controller",
    "release-report",
    "replicator",
    "restore-drill",
    "sealed-secrets",
    "status-page",
)
RBAC_GROUP = "rbac.authorization.k8s.io"
RBAC_FIELDS = ("rules", "aggregationRule", "roleRef", "subjects")
# PT017: only the test cluster may have the status page, the uptime page and the mail
# catcher. Each entry is an add-on and the switch in its values that must stay off in
# prod.
TEST_ONLY_SWITCHES = (
    ("argocd", ("argo-cd", "statusPageReader", "enabled")),
    ("cloudflared", ("statusPage", "enabled")),
    ("cloudflared", ("uptimePage", "enabled")),
    ("logs", ("gateway", "enabled")),
    ("mail-test", ("enabled",)),
    ("namespaces", ("namespaces", "mail-test", "enabled")),
    ("namespaces", ("namespaces", "status-page", "enabled")),
    ("namespaces", ("namespaces", "uptime-page", "enabled")),
    ("status-page", ("enabled",)),
    ("uptime-page", ("enabled",)),
)
# FR-50: the only CRDs of the Prometheus operator, and the one add-on with them.
MONITORING_CRDS_ADDON = "monitoring-crds"
# A HorizontalPodAutoscaler (autoscaling/v2) adds pods, not nodes, and is allowed.
NODE_AUTOSCALER = re.compile(
    r"(?im)^(?:[^#\n]*\bimage:|apiVersion:)\s*[\"']?"
    r"(\S*(?:autoscaler|karpenter|autoscaling\.k8s\.io)[^\s\"']*)"
)
MONITORING_GROUP = "monitoring.coreos.com"
MONITORING_PLURALS = ("prometheusrules", "servicemonitors")
OBSERVABILITY_ADDON = "observability"
# Is 1 when a target of a ServiceMonitor is up and vmalert has written an alert. It is
# asked from inside the pod of the store, because the NetworkPolicy admits only
# vmagent, vmalert and the analysis of Argo Rollouts.
SCRAPE_EXPRESSION = (
    'count(up{job="victoria-metrics-operator"} == 1)'
    ' and count(up{job="kube-state-metrics"} == 1)'
    ' and count(up{job="argo-rollouts-metrics"} == 1)'
    ' and count(up{job="argocd-application-controller-metrics"} == 1)'
    ' and count(argocd_app_info{namespace="observability"})'
    ' and count(up{job="node-exporter"} == 1)'
    ' and count(ALERTS{alertname="AlertsReachNobody"} == 1)'
)
SCRAPE_QUERY = (
    *("--namespace", OBSERVABILITY_ADDON, "exec", "deploy/vmsingle-metrics", "--"),
    *("wget", "-qO-"),
    f"http://127.0.0.1:8428/api/v1/query?query={urllib.parse.quote(SCRAPE_EXPRESSION)}",
)
# The add-on that creates the namespaces of other add-ons. Its project may hold
# the kind Namespace only with exact names (PT014). Argo CD 3.6 checks the name,
# and it refuses CreateNamespace=true in a project without the kind.
NAMESPACES_ADDON = "namespaces"
NAMESPACES_PROJECT = f"{ADDON_PROJECT_PREFIX}{NAMESPACES_ADDON}"
# The only namespaces of ours with the Pod Security level `privileged`, by exact name:
# the log collector mounts directories of the node (docs/edge-and-logs.md).
PRIVILEGED_NAMESPACES = frozenset({"logs"})
PROTECTED_NAMESPACES = frozenset(
    {ARGOCD_NAMESPACE, "default", "kube-node-lease", "kube-public", "kube-system"}
)
GLOB_CHARS = re.compile(r"[*?\[\]{}!]")
KUSTOMIZATION_KEYS = frozenset({"apiVersion", "kind", "resources"})
OVERLAY_KEYS = KUSTOMIZATION_KEYS | {"patches"}
OVERLAY_RESOURCES = ["../../projects", "../../applicationsets"]
ARGO_KINDS = frozenset({"AppProject", "Application", "ApplicationSet"})
FORBIDDEN_PROJECT_KINDS = frozenset({("", "Namespace")})
APPSET_NAME = "addons"
TENANCY_APPSET_NAME = "tenancy"
SERVICES_APPSET_NAME = "services"
SERVICES_KAFKA_APPSET_NAME = "services-kafka"
APPSET_NAMESPACE = "{{ .path.basename }}"
APPSET_SOURCE_PATH = "{{ .path.path }}"
APPSET_PROJECT = f"{ADDON_PROJECT_PREFIX}{{{{ .path.basename }}}}"
APPSET_DIRECTORIES = [{"path": f"{ADDONS_DIR}/*"}]
APPSET_GIT_KEYS = frozenset({"repoURL", "revision", "directories"})
ROOT_API_VERSION = f"{ARGOPROJ}/v1alpha1"
SYNC_POLICY = {
    "automated": {"prune": True, "selfHeal": True},
    "syncOptions": ["ServerSideApply=true"],
}
# Exact key set of every mapping of a root Application (path "" is the document).
ROOT_SHAPE: dict[tuple[str, ...], frozenset[str]] = {
    (): frozenset({"apiVersion", "kind", "metadata", "spec"}),
    ("metadata",): frozenset({"name", "namespace"}),
    ("spec",): frozenset({"project", "source", "destination", "syncPolicy"}),
    ("spec", "source"): frozenset({"repoURL", "targetRevision", "path"}),
    ("spec", "destination"): frozenset({"server", "namespace"}),
}
APPSET_SHAPE: dict[tuple[str, ...], frozenset[str]] = {
    ("spec",): frozenset(
        {"goTemplate", "goTemplateOptions", "generators", "syncPolicy", "template"}
    ),
    ("spec", "syncPolicy"): frozenset({"preserveResourcesOnDeletion"}),
    ("spec", "template"): frozenset({"metadata", "spec"}),
    ("spec", "template", "metadata"): frozenset({"name", "namespace"}),
    ("spec", "template", "spec"): frozenset(
        {"project", "source", "destination", "syncPolicy"}
    ),
    ("spec", "template", "spec", "source"): frozenset(
        {"repoURL", "targetRevision", "path", "helm"}
    ),
    ("spec", "template", "spec", "source", "helm"): frozenset(
        {"releaseName", "valueFiles"}
    ),
    ("spec", "template", "spec", "destination"): frozenset({"server", "namespace"}),
}
APPSET_VALUES: dict[tuple[str, ...], object] = {
    ("spec", "goTemplate"): True,
    ("spec", "goTemplateOptions"): ["missingkey=error"],
    ("spec", "template", "metadata", "name"): "{{ .path.basename }}",
    ("spec", "template", "metadata", "namespace"): ARGOCD_NAMESPACE,
    ("spec", "template", "spec", "source", "targetRevision"): REVISION,
    ("spec", "template", "spec", "source", "helm", "releaseName"): (
        "{{ .path.basename }}"
    ),
    ("spec", "template", "spec", "source", "helm", "valueFiles"): [
        "values.yaml",
        "values-ENV.yaml",
    ],
    ("spec", "template", "spec", "syncPolicy"): SYNC_POLICY,
}
ARGOCD_CRDS = (
    "applications.argoproj.io",
    "applicationsets.argoproj.io",
    "appprojects.argoproj.io",
)
ARGOCD_VALUES: dict[tuple[str, ...], object] = {
    ("server", "enabled"): False,
    ("dex", "enabled"): False,
    ("notifications", "enabled"): True,
    ("commitServer", "enabled"): False,
    ("redis", "enabled"): True,
    ("redis-ha", "enabled"): False,
    ("controller", "replicas"): 1,
    ("global", "networkPolicy", "create"): True,
    ("configs", "cm", "admin.enabled"): "false",
    ("crds", "install"): True,
    ("crds", "keep"): True,
    ("crds", "annotations", "argocd.argoproj.io/sync-options"): (
        "Prune=false,Delete=false"
    ),
}
# Two pods only where there are nodes for them; the controller would become a shard.
ARGOCD_COPIES = (("repoServer", "replicas"), ("applicationSet", "replicas"))
PRIORITY_FILE = f"{ADDONS_DIR}/{SELF_ADDON}/templates/priorityclasses.yaml"
PLATFORM_PRIORITY = "vilna-platform"
# Strictly descending priority; the last two never preempt (R1 of issue 753).
PRIORITY_ORDER = (PLATFORM_PRIORITY, "vilna-prod", "vilna-batch", "vilna-test")
PRIORITY_NEVER = frozenset({"vilna-batch", "vilna-test"})
# The reviewed values (D1 of issue 753). vilna-prod equals an unclassed pod (0),
# so a prod service never preempts an unclassed platform pod; values are pinned,
# not only ordered, because that safety argument depends on the exact numbers.
PRIORITY_VALUES = {
    PLATFORM_PRIORITY: 1000000,
    "vilna-prod": 0,
    "vilna-batch": -1000,
    "vilna-test": -10000,
}
SYNC_OPTIONS_KEY = "argocd.argoproj.io/sync-options"
ARGOCD_IMAGE_VALUES = (("global", "image"), ("redis", "image"))
CORE_WORKLOADS = frozenset(
    {
        ("Deployment", "argocd-applicationset-controller"),
        ("Deployment", "argocd-notifications-controller"),
        ("Deployment", "argocd-redis"),
        ("Deployment", "argocd-repo-server"),
        ("StatefulSet", "argocd-application-controller"),
    }
)
# (fixture, Application, project, regex of the real Argo CD message); "<p>" is the
# project, quoted with balanced quotes or bare in the message.
IN_PROJECT = "in project (?:'<p>'|<p>)(?![\\w-])"
NEGATIVE_CASES = (
    (
        "escape.yaml",
        "fixture-escape-tenant",
        "fixture-tenant",
        f"do not match any of the allowed destinations {IN_PROJECT}",
    ),
    (
        "escape-platform.yaml",
        "fixture-escape-addon",
        "addon-argocd",
        f"do not match any of the allowed destinations {IN_PROJECT}",
    ),
    (
        "escape-root.yaml",
        "fixture-escape-root",
        ROOT_PROJECT,
        f"resource :ConfigMap is not permitted {IN_PROJECT}",
    ),
    (
        "escape-appproject.yaml",
        "fixture-escape-appproject",
        "addon-argocd",
        f"resource argoproj\\.io:AppProject is not permitted {IN_PROJECT}",
    ),
)
ESCAPE_CONFIGMAP = "fixture-escape"
ESCAPE_APPPROJECT = "fixture-injected"
NAMESPACE_MANIFEST = json.dumps(
    {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": ARGOCD_NAMESPACE}}
)
APPLY = ("apply", "--server-side", "--field-manager", FIELD_MANAGER)
DIAGNOSTICS = (
    (
        "applications.yaml",
        (
            "--namespace",
            ARGOCD_NAMESPACE,
            "get",
            "applications.argoproj.io,applicationsets.argoproj.io,"
            "appprojects.argoproj.io",
            "-o",
            "yaml",
        ),
    ),
    ("events.txt", ("get", "events", "--all-namespaces", "--sort-by=.lastTimestamp")),
    ("pods.txt", ("--namespace", ARGOCD_NAMESPACE, "get", "pods", "-o", "wide")),
)

# Every namespace of the add-on carries it: a removed entry never deletes one.
KEEP_ANNOTATIONS = {SYNC_OPTIONS_KEY: "Prune=false,Delete=false"}

_EXIT_SIGNALS = (signal.SIGTERM, signal.SIGHUP)
_TEARDOWN_SIGNALS = (*_EXIT_SIGNALS, signal.SIGINT)
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")
# Any mention of Argo CD in a local add-on template (not parsed as YAML: PT012).
_ARGO_TEXT = re.compile(r"argoproj\.io|\b(?:AppProject|ApplicationSet|Application)\b")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
# PT012 lets the files with the Roles of the controllers and of the two readers name the
# API group of the Rollouts CRDs, and only as the apiGroups of a rule; PT015 pins the
# resources and verbs of these rules. The three Job policies may name the label that
# Argo Rollouts sets on the pods of an analysis Job, the policy of the
# data the annotation with the sync options, and the policy of Kafka the annotation by
# which it tells who writes into its namespaces. The policy on the analyses of the
# services judges objects of that group, so it may have its one resource rule.
STATUS_RBAC_FILE = f"{ADDONS_DIR}/status-page/templates/rbac.yaml"
VIEW_RBAC_FILE = f"{ADDONS_DIR}/cluster-view/templates/rbac.yaml"
LOAD_JOBS_FILE = f"{ADDONS_DIR}/admission-policies/templates/load-jobs.yaml"
SMOKE_JOBS_FILE = f"{ADDONS_DIR}/admission-policies/templates/smoke-jobs.yaml"
ROUTE_JOBS_FILE = f"{ADDONS_DIR}/admission-policies/templates/route-jobs.yaml"
ANALYSIS_FILE = f"{ADDONS_DIR}/admission-policies/templates/tenancy-analysis.yaml"
_ARGO_RUN_LABEL = re.compile(r"'analysisrun\.argoproj\.io/uid'")
STATEFUL_FILE = f"{ADDONS_DIR}/admission-policies/templates/stateful-delete.yaml"
KAFKA_TENANT_FILE = f"{ADDONS_DIR}/admission-policies/templates/kafka-tenant.yaml"
_ARGO_RBAC_GROUP = re.compile(r"^ *- apiGroups: \[argoproj\.io\]$", re.MULTILINE)
# The whole resource rule, so a Role with that group does not pass there: PT015 pins no
# RBAC of this add-on.
_ANALYSIS_RULE = re.compile(
    r"^ {6}- apiGroups: \[argoproj\.io\]\n"
    r' {8}apiVersions: \["\*"\]\n'
    r" {8}operations: \[CREATE, UPDATE\]\n"
    r" {8}resources: \[analysistemplates, analysisruns\]$",
    re.MULTILINE,
)
_ARGO_EXEMPT = {
    **{
        f"{ADDONS_DIR}/{addon}/templates/rbac.yaml": _ARGO_RBAC_GROUP
        for addon in ROLLOUTS_SERVICES
    },
    STATUS_RBAC_FILE: _ARGO_RBAC_GROUP,
    VIEW_RBAC_FILE: _ARGO_RBAC_GROUP,
    ANALYSIS_FILE: _ANALYSIS_RULE,
    LOAD_JOBS_FILE: _ARGO_RUN_LABEL,
    SMOKE_JOBS_FILE: _ARGO_RUN_LABEL,
    ROUTE_JOBS_FILE: _ARGO_RUN_LABEL,
    STATEFUL_FILE: re.compile(r"'argocd\.argoproj\.io/sync-options'"),
    KAFKA_TENANT_FILE: re.compile(r"'argocd\.argoproj\.io/tracking-id'"),
}

Runner = Callable[..., "subprocess.CompletedProcess[str]"]
Opener = Callable[[str, int], bytes]


class UsageError(Exception):
    """Usage or input error (exit code 2)."""


class ToolError(Exception):
    """Tool, download, integrity or cluster error (exit code 3)."""


class E2EError(Exception):
    """An end-to-end assertion failed (exit code 1)."""


@dataclass(frozen=True)
class Finding:
    """One offline finding, printed as ``PTnnn <file> <path>: <message>``."""

    rule: str
    file: str
    path: str
    message: str

    def render(self) -> str:
        """Return the stderr line for this finding."""
        return f"{self.rule} {self.file} {self.path}: {self.message}"


def _yaml() -> Any:
    """Import PyYAML on demand; ``bootstrap`` must stay standard-library only."""
    import yaml

    return yaml


def _dig(node: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    return node


def _walk(node: Any, path: str = "") -> Iterator[tuple[str, Any, Any]]:
    """Yield ``(path, key, value)`` for every mapping entry below ``node``."""
    if isinstance(node, dict):
        for key, value in node.items():
            child = f"{path}.{key}" if path else str(key)
            yield child, key, value
            yield from _walk(value, child)
    elif isinstance(node, list):
        for index, item in enumerate(node):
            if isinstance(item, str):
                yield f"{path}[{index}]", index, item
            yield from _walk(item, f"{path}[{index}]")


def _objects(docs: Iterable[Any]) -> Iterator[dict[Any, Any]]:
    """Yield every object of ``docs``, with the items of a List instead of the List.

    Argo CD and kubectl apply the ``items`` of any object that has them, whatever
    its kind, so a check that reads only the top level would miss a wrapped object.
    """
    for doc in docs:
        items = _dig(doc, "items")
        if isinstance(items, list):
            yield from _objects(items)
        elif isinstance(doc, dict):
            yield doc


def _merge(base: Any, overlay: Any) -> Any:
    if not (isinstance(base, dict) and isinstance(overlay, dict)):
        return overlay
    merged = dict(base)
    for key, value in overlay.items():
        merged[key] = _merge(base.get(key), value) if key in base else value
    return merged


def tree_digest(chart_dir: Path) -> str:
    """Return the chart tree digest; identical to ``platform_versions`` PV008."""
    entries = []
    for item in chart_dir.rglob("*"):
        if item.is_symlink():
            raise UsageError(f"{item}: symlinks are not allowed in a pinned chart")
        # Tools leave these behind, so CI would get another digest. They may not be left
        # out of the digest either, because Helm renders any file below templates/.
        if item.name in ("__pycache__", ".DS_Store"):
            raise UsageError(f"{item}: delete it, it must not be in a pinned chart")
        if item.is_file():
            entries.append((item.relative_to(chart_dir).as_posix(), item))
    manifest = "".join(
        f"{rel}\0{hashlib.sha256(item.read_bytes()).hexdigest()}\n"
        for rel, item in sorted(entries)
    )
    return "sha256:" + hashlib.sha256(manifest.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------- check


@dataclass
class Checker:
    """Offline rule state: the tree root, a document cache and findings."""

    root: Path
    findings: list[Finding] = field(default_factory=list)
    cache: dict[str, list[dict[Any, Any]] | None] = field(default_factory=dict)

    def add(self, rule: str, file: str, path: str, message: str) -> None:
        """Record one finding."""
        self.findings.append(Finding(rule, file, path, message))

    def docs(self, rel: str) -> list[dict[Any, Any]] | None:
        """Return the YAML documents of ``rel``; PT010 when missing or invalid."""
        if rel not in self.cache:
            self.cache[rel] = self._load(rel)
        return self.cache[rel]

    def doc(self, rel: str) -> dict[Any, Any] | None:
        """Return the single YAML document of ``rel``."""
        docs = self.docs(rel)
        if docs is None:
            return None
        if not docs:
            return {}
        if len(docs) != 1:
            self.add("PT010", rel, "", "expected exactly one YAML document")
            self.cache[rel] = None
            return None
        return docs[0]

    def _load(self, rel: str) -> list[dict[Any, Any]] | None:
        yaml = _yaml()
        path = self.root / rel
        if not path.is_file():
            self.add("PT010", rel, "", "file is missing")
            return None
        try:
            loaded = list(yaml.safe_load_all(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, yaml.YAMLError) as exc:
            self.add("PT010", rel, "", f"cannot parse YAML: {exc}")
            return None
        docs = [item for item in loaded if item is not None]
        if not all(isinstance(item, dict) for item in docs):
            self.add("PT010", rel, "", "every YAML document must be a mapping")
            return None
        return docs


def _addon_dirs(root: Path) -> list[str]:
    base = root / ADDONS_DIR
    if not base.is_dir():
        return []
    return sorted(item.name for item in base.iterdir() if item.is_dir())


def _pins(ck: Checker) -> dict[Any, Any]:
    data = ck.doc(PINS_PATH)
    if data is None:
        return {}
    addons = data.get("addons")
    if not isinstance(addons, dict):
        ck.add("PT010", PINS_PATH, "addons", "addons must be a mapping")
        return {}
    return addons


def _project_docs(ck: Checker, rel: str, resources: Any) -> Iterator[tuple[str, Any]]:
    """Yield ``(file, AppProject)`` for each local file listed in ``resources``."""
    for item in resources if isinstance(resources, list) else []:
        if not isinstance(item, str) or "/" in item:
            ck.add("PT010", rel, "resources", f"{item!r} is not a file in this dir")
            continue
        file = f"{PROJECTS_DIR}/{item}"
        for doc in ck.docs(file) or []:
            if doc.get("kind") == "AppProject":
                yield file, doc


def _projects(ck: Checker) -> dict[str, tuple[str, dict[Any, Any]]]:
    """Return the AppProjects listed in ``platform/projects/kustomization.yaml``."""
    rel = f"{PROJECTS_DIR}/kustomization.yaml"
    kustomization = ck.doc(rel)
    resources = _dig(kustomization, "resources")
    if kustomization is not None and not isinstance(resources, list):
        ck.add("PT010", rel, "resources", "resources must be a list")
    projects: dict[str, tuple[str, dict[Any, Any]]] = {}
    for file, doc in _project_docs(ck, rel, resources):
        name = str(_dig(doc, "metadata", "name"))
        if name in projects:
            message = f"duplicate AppProject {name}"
            ck.add("PT008", file, "metadata.name", message)
        projects[name] = (file, doc)
    return projects


def _check_addon_pins(
    ck: Checker,
    dirs: Sequence[str],
    pins: Mapping[Any, Any],
    projects: Mapping[str, tuple[str, dict[Any, Any]]],
) -> None:
    """PT001 and PT002: dirs, pins and per-add-on projects correspond 1:1."""
    for name in dirs:
        rel = f"{ADDONS_DIR}/{name}"
        pin = pins.get(name)
        if not isinstance(pin, dict):
            ck.add("PT001", rel, "", f"add-on dir has no pin addons.{name}")
        elif _dig(pin, "chart", "path") != rel:
            path = f"addons.{name}.chart.path"
            ck.add("PT001", PINS_PATH, path, f"pin path must be {rel}")
        if f"{ADDON_PROJECT_PREFIX}{name}" not in projects:
            message = f"add-on dir {rel} has no AppProject addon-{name}"
            ck.add("PT001", PROJECTS_DIR, "", message)
    for key in pins:
        if key not in dirs:
            message = f"pin has no add-on dir {ADDONS_DIR}/{key}"
            ck.add("PT002", PINS_PATH, f"addons.{key}", message)
    for project, (file, _doc) in sorted(projects.items()):
        prefixed = project.startswith(ADDON_PROJECT_PREFIX)
        if prefixed and project[len(ADDON_PROJECT_PREFIX) :] not in dirs:
            message = f"project {project} has no add-on dir"
            ck.add("PT001", file, "metadata.name", message)


def _check_values_files(ck: Checker, name: str) -> None:
    """PT005: values.yaml and one values file per environment."""
    for env in ("", *ENVIRONMENTS):
        rel = f"{ADDONS_DIR}/{name}/values{'-' + env if env else ''}.yaml"
        if not (ck.root / rel).is_file():
            ck.add("PT005", rel, "", "values file is missing")
        else:
            ck.doc(rel)


def _check_chart(ck: Checker, name: str, pin: Mapping[Any, Any]) -> None:
    """PT003: the umbrella dependency equals the pin; then PT004."""
    rel = f"{ADDONS_DIR}/{name}/Chart.yaml"
    chart = ck.doc(rel)
    if chart is None:
        return
    if _dig(pin, "chart", "upstream") is False:
        _check_local_only_chart(ck, name, pin, chart)
        return
    deps = chart.get("dependencies")
    if not (isinstance(deps, list) and len(deps) == 1 and isinstance(deps[0], dict)):
        ck.add("PT003", rel, "dependencies", "expected exactly one dependency")
        return
    dep = deps[0]
    want = (_dig(pin, "chart", "name"), str(_dig(pin, "chart", "version")))
    got = (dep.get("name"), str(dep.get("version")))
    if got != want:
        message = f"dependency {got[0]} {got[1]} differs from pin {want[0]} {want[1]}"
        ck.add("PT003", rel, "dependencies[0]", message)
    repository = dep.get("repository")
    if not (isinstance(repository, str) and repository.startswith("https://")):
        message = "repository must be an https chart repository"
        ck.add("PT003", rel, "dependencies[0].repository", message)
    annotation = _dig(chart, "annotations", UPSTREAM_ANNOTATION)
    _check_vendored(ck, name, f"{want[0]}-{want[1]}.tgz", annotation)


def _check_local_only_chart(
    ck: Checker, name: str, pin: Mapping[Any, Any], chart: Mapping[Any, Any]
) -> None:
    """PT003 and PT004 for a local chart without upstream (``chart.upstream: false``).

    The chart is the add-on: its name and version equal the pin, it has no
    dependencies, no upstream annotation and no vendored ``charts/`` directory.
    The argocd add-on is an umbrella over a vendored chart and cannot opt in.
    """
    rel = f"{ADDONS_DIR}/{name}/Chart.yaml"
    if name == SELF_ADDON:
        ck.add("PT003", PINS_PATH, f"addons.{name}.chart.upstream", "not allowed here")
    want = (_dig(pin, "chart", "name"), str(_dig(pin, "chart", "version")))
    for key, value in zip(("name", "version"), want):
        if str(chart.get(key)) != str(value):
            message = f"{key} {chart.get(key)!r} differs from pin {value!r}"
            ck.add("PT003", rel, key, message)
    if chart.get("dependencies"):
        message = "a local chart without upstream has no dependencies"
        ck.add("PT003", rel, "dependencies", message)
    if UPSTREAM_ANNOTATION in (_dig(chart, "annotations") or {}):
        message = "a local chart without upstream has no upstream annotation"
        ck.add("PT004", rel, f"annotations.{UPSTREAM_ANNOTATION}", message)
    if (ck.root / ADDONS_DIR / name / "charts").exists():
        message = "a local chart without upstream vendors nothing"
        ck.add("PT004", f"{ADDONS_DIR}/{name}/charts", "", message)


def _local_image_problem(image: Any, images: Sequence[Any]) -> str | None:
    """Why a values ``image`` is not one pinned image (repository, tag, digest)."""
    got = (_dig(image, "repository"), _dig(image, "tag"), _dig(image, "digest"))
    pinned = {
        (item.get("name"), str(item.get("tag")), item.get("digest"))
        for item in images
        if isinstance(item, dict)
    }
    if (got[0], str(got[1]), got[2]) not in pinned:
        return "image repository, tag and digest must equal a pinned image"
    return None


def _has_no_image(name: str, base: Mapping[Any, Any], pin: Mapping[Any, Any]) -> bool:
    """Whether this is a reviewed add-on without an image, in its pin and values."""
    reviewed = name in ADDONS_WITHOUT_IMAGE
    return reviewed and not pin.get("images") and "image" not in base


def _check_local_values(ck: Checker, name: str, pin: Mapping[Any, Any]) -> None:
    """PT009: a local chart's values keep its image equal to the pin in every env."""
    base = ck.doc(f"{ADDONS_DIR}/{name}/values.yaml")
    if base is None or _has_no_image(name, base, pin):
        return
    images = pin.get("images")
    images = images if isinstance(images, list) else []
    message = _local_image_problem(_dig(base, "image"), images)
    if message:
        ck.add("PT009", f"{ADDONS_DIR}/{name}/values.yaml", "image", message)
    for env in ENVIRONMENTS:
        rel = f"{ADDONS_DIR}/{name}/values-{env}.yaml"
        overlay = ck.doc(rel) if (ck.root / rel).is_file() else None
        merged = _merge(base, overlay or {})
        message = _local_image_problem(_dig(merged, "image"), images)
        if message:
            ck.add("PT009", rel, "image", message)


def _check_vendored(ck: Checker, name: str, expected: str, annotation: Any) -> None:
    """PT004: exactly the pinned .tgz is vendored and matches the annotation."""
    rel = f"{ADDONS_DIR}/{name}/charts"
    charts = ck.root / rel
    present = sorted(item.name for item in charts.iterdir()) if charts.is_dir() else []
    for extra in present:
        if extra != expected:
            ck.add("PT004", f"{rel}/{extra}", "", f"unexpected file; only {expected}")
    target = charts / expected
    if not target.is_file():
        ck.add("PT004", f"{rel}/{expected}", "", "vendored chart is missing")
        return
    chart_rel = f"{ADDONS_DIR}/{name}/Chart.yaml"
    if not (isinstance(annotation, str) and _SHA256_HEX.fullmatch(annotation)):
        message = "annotation must be 64 lowercase hex characters"
        ck.add("PT004", chart_rel, f"annotations.{UPSTREAM_ANNOTATION}", message)
        return
    data = target.read_bytes()
    if not data:
        ck.add("PT004", f"{rel}/{expected}", "", "vendored chart is empty")
        return
    actual = hashlib.sha256(data).hexdigest()
    if actual != annotation:
        message = f"sha256 {actual} differs from the annotation {annotation}"
        ck.add("PT004", f"{rel}/{expected}", "", message)


def _root_expectations(env: str) -> dict[tuple[str, ...], object]:
    return {
        ("apiVersion",): ROOT_API_VERSION,
        ("kind",): "Application",
        ("metadata", "name"): "root",
        ("metadata", "namespace"): ARGOCD_NAMESPACE,
        ("spec", "project"): ROOT_PROJECT,
        ("spec", "source", "repoURL"): CANONICAL_REPO,
        ("spec", "source", "targetRevision"): REVISION,
        ("spec", "source", "path"): f"{ROOT_DIR}/{env}",
        ("spec", "destination", "server"): IN_CLUSTER,
        ("spec", "destination", "namespace"): ARGOCD_NAMESPACE,
    }


def _shape_problems(
    doc: Any, shape: Mapping[tuple[str, ...], frozenset[str]]
) -> list[tuple[str, str]]:
    """Mappings whose key set differs from the pinned one (extra or missing)."""
    problems = []
    for keys, allowed in shape.items():
        node = doc if not keys else _dig(doc, *keys)
        if isinstance(node, dict) and set(node) == allowed:
            continue
        problems.append((".".join(keys), f"keys must be exactly {sorted(allowed)}"))
    return problems


def _check_root_application(ck: Checker, env: str) -> None:
    """PT006: the root Application of one environment has exactly the pinned shape."""
    rel = f"{ROOT_DIR}/{env}.yaml"
    if not (ck.root / rel).is_file():
        ck.add("PT006", rel, "", f"root Application for {env} is missing")
        return
    app = ck.doc(rel)
    if app is None:
        return
    for path, message in _shape_problems(app, ROOT_SHAPE):
        ck.add("PT006", rel, path, message)
    for keys, want in _root_expectations(env).items():
        if _dig(app, *keys) != want:
            ck.add("PT006", rel, ".".join(keys), f"must be {want}")
    automated = _dig(app, "spec", "syncPolicy", "automated")
    if _dig(automated, "prune") is not True or _dig(automated, "selfHeal") is not True:
        message = "automated sync must prune and self-heal"
        ck.add("PT006", rel, "spec.syncPolicy.automated", message)
    elif _dig(app, "spec", "syncPolicy") != SYNC_POLICY:
        ck.add("PT006", rel, "spec.syncPolicy", f"must be {SYNC_POLICY}")


def services_overlay_ops(env: str) -> list[dict[str, Any]]:
    """Return the patch that points ``services`` and ``services-kafka`` at ``env``.

    The local cluster follows ``main`` like test does; the catalog has no switch
    ``deploy.local``, so it never deploys a service.
    """
    base = "/spec/generators/0/matrix/generators/0"
    revision = PROD_REVISION if env == "prod" else REVISION
    return [
        {
            "op": "replace",
            "path": f"{base}/selector/matchExpressions/0/key",
            "value": f"tenant.deploy.{env}",
        },
        {
            "op": "replace",
            "path": f"{base}/git/values",
            "value": {"env": env, "revision": revision},
        },
    ]


def replace_at(document: Any, path: str, value: Any) -> None:
    """Apply one JSON patch ``replace`` operation."""
    *parents, last = path.strip("/").split("/")
    node = document
    for key in parents:
        node = node[int(key) if isinstance(node, list) else key]
    if last not in node:
        raise KeyError(path)
    node[last] = value


def _expected_patches(env: str) -> list[tuple[str, list[dict[str, Any]]]]:
    addons = {
        "op": "replace",
        "path": "/spec/template/spec/source/helm/valueFiles/1",
        "value": f"values-{env}.yaml",
    }
    services = services_overlay_ops(env)
    return [
        (APPSET_NAME, [addons]),
        (SERVICES_APPSET_NAME, services),
        (SERVICES_KAFKA_APPSET_NAME, services),
    ]


def _overlay_patch(patch: Any, name: str) -> Any:
    """Return the operations of one patch when it targets ApplicationSet ``name``."""
    yaml = _yaml()
    patch = patch if isinstance(patch, dict) else {}
    target = {"group": ARGOPROJ, "kind": "ApplicationSet", "name": name}
    if set(patch) != {"target", "patch"} or patch["target"] != target:
        return None
    try:
        return yaml.safe_load(str(patch["patch"]))
    except yaml.YAMLError:
        return None


def _check_overlay(ck: Checker, env: str) -> None:
    """PT006: the overlay includes projects and ApplicationSets and sets env."""
    rel = f"{ROOT_DIR}/{env}/kustomization.yaml"
    if not (ck.root / rel).is_file():
        ck.add("PT006", rel, "", f"root overlay for {env} is missing")
        return
    overlay = ck.doc(rel)
    if overlay is None:
        return
    resources = overlay.get("resources")
    resources = resources if isinstance(resources, list) else []
    for needed in ("../../projects", "../../applicationsets"):
        if needed not in resources:
            ck.add("PT006", rel, "resources", f"must include {needed}")
    patches = overlay.get("patches")
    expected = _expected_patches(env)
    if not (isinstance(patches, list) and len(patches) == len(expected)):
        message = (
            "must patch exactly the ApplicationSets addons, services and services-kafka"
        )
        ck.add("PT006", rel, "patches", message)
        return
    for index, (name, ops) in enumerate(expected):
        if _overlay_patch(patches[index], name) != ops:
            message = f"must patch ApplicationSet {name} for {env} with {ops}"
            ck.add("PT006", rel, f"patches[{index}]", message)


def _manifest_files(root: Path) -> list[str]:
    files: list[str] = []
    for rel in (PROJECTS_DIR, APPSETS_DIR, ROOT_DIR):
        base = root / rel
        if base.is_dir():
            files.extend(
                item.relative_to(root).as_posix()
                for item in base.rglob("*")
                if item.is_file() and item.suffix in (".yaml", ".yml")
            )
    return sorted(files)


def _tenant_projects(root: Path) -> frozenset[str]:
    """Expected tenant project names, from the catalog file stems and kafka flags.

    Only stems and the ``kafka`` flag are read (an unreadable file counts as
    ``kafka: false``); TN001 owns the catalog schema in ``platform_tenancy``.
    """
    base = root / TENANTS_DIR
    names: set[str] = set()
    for item in sorted(base.glob("*.yaml")) if base.is_dir() else []:
        try:
            data = _yaml().safe_load(item.read_text(encoding="utf-8"))
        except (OSError, ValueError, _yaml().YAMLError):
            data = None
        kafka = _dig(data, "tenant", "kafka") is True
        names.update(_tenant_project_names(item.stem, kafka))
    return frozenset(names)


def _tenant_project_names(name: str, kafka: bool) -> list[str]:
    names = [name, f"{name}-test"]
    return names + [f"{name}-kafka", f"{name}-test-kafka"] if kafka else names


def _tenant_project(name: str, tenants: frozenset[str]) -> bool:
    """Whether ``name`` gets the tenant exemption; root and add-on rules go first."""
    if name == ROOT_PROJECT or name.startswith(ADDON_PROJECT_PREFIX):
        return False
    return name in tenants


def _source_problem(key: Any, value: Any) -> str:
    """Return the PT007 message for one manifest entry, or ``""``."""
    if key == "repoURL" and value != CANONICAL_REPO:
        return f"repoURL must be {CANONICAL_REPO}"
    if key == "sourceRepos" and value != [CANONICAL_REPO]:
        return f"sourceRepos must be [{CANONICAL_REPO}]"
    if key in ("targetRevision", "revision") and value != REVISION:
        return f"revision must be {REVISION}"
    return ""


def _source_entries(
    doc: dict[Any, Any], tenants: frozenset[str]
) -> Iterator[tuple[str, Any, Any]]:
    """Yield the entries of one manifest that PT007 checks.

    The ``sourceRepos`` of a tenant project are left out: they are the OCI chart
    repository, which TN011 checks exactly. The ApplicationSets ``services`` and
    ``services-kafka`` read the service repositories; TN015 pins both objects.
    """
    kind, name = doc.get("kind"), str(_dig(doc, "metadata", "name"))
    pinned = (SERVICES_APPSET_NAME, SERVICES_KAFKA_APPSET_NAME)
    if kind == "ApplicationSet" and name in pinned:
        return
    exempt = kind == "AppProject" and _tenant_project(name, tenants)
    for path, key, value in _walk(doc):
        if not (exempt and key == "sourceRepos"):
            yield path, key, value


def _check_sources(ck: Checker) -> None:
    """PT007: only the canonical repository URL and the ``main`` revision."""
    tenants = _tenant_projects(ck.root)
    for rel in _manifest_files(ck.root):
        for doc in ck.docs(rel) or []:
            for path, key, value in _source_entries(doc, tenants):
                message = _source_problem(key, value)
                if message:
                    ck.add("PT007", rel, path, message)


def _kinds(items: Any) -> set[tuple[Any, Any]]:
    if not isinstance(items, list):
        return set()
    return {
        (item.get("group") or "", item.get("kind"))
        for item in items
        if isinstance(item, dict)
    }


def _check_cluster_kinds(ck: Checker, name: str, file: str, spec: Any) -> None:
    """PT008: cluster-scoped kinds stay inside the reviewed per-add-on policy."""
    allowed = ADDON_CLUSTER_KINDS.get(name[len(ADDON_PROJECT_PREFIX) :], frozenset())
    extra = _kinds(_dig(spec, "clusterResourceWhitelist")) - allowed
    if extra:
        kinds = ", ".join(sorted(f"{group}/{kind}" for group, kind in extra))
        message = f"cluster-scoped kinds {kinds} are not in the {name} allowlist"
        ck.add("PT008", file, "spec.clusterResourceWhitelist", message)


def _values(ck: Checker, name: str, env: str = "") -> dict[Any, Any]:
    """Return one values file of an add-on; empty when missing (PT005) or invalid."""
    rel = f"{ADDONS_DIR}/{name}/values{'-' + env if env else ''}.yaml"
    return (ck.doc(rel) or {}) if (ck.root / rel).is_file() else {}


def _check_test_only(ck: Checker) -> None:
    """PT017: prod keeps every part of a test-only add-on off, with a literal false."""
    for name, path in TEST_ONLY_SWITCHES:
        merged = _merge(_values(ck, name), _values(ck, name, "prod"))
        parent = _dig(merged, *path[:-1])
        switches = parent if isinstance(parent, dict) else {}
        # A missing switch is off in the chart; a null or a 0 is no reviewed "off".
        if switches.get(path[-1], False) is not False:
            file = f"{ADDONS_DIR}/{name}/values-prod.yaml"
            message = "must stay false: this part is only for the test cluster"
            ck.add("PT017", file, ".".join(path), message)


def _namespace_names(ck: Checker) -> list[Any]:
    entries = _values(ck, NAMESPACES_ADDON).get("namespaces")
    return list(entries) if isinstance(entries, dict) else []


def _namespace_shape(name: Any) -> dict[str, str]:
    """What an entry holds besides its switch; PRIVILEGED_NAMESPACES is reviewed."""
    return {"podSecurity": "privileged"} if name in PRIVILEGED_NAMESPACES else {}


def _namespace_entries_ok(entries: Any, names: Sequence[Any]) -> bool:
    """Whether ``entries`` holds exactly ``names``, each only with a bool switch."""
    return (
        isinstance(entries, dict)
        and list(entries) == list(names)
        and all(
            isinstance(item, dict)
            and type(item.get("enabled")) is bool
            and item == {"enabled": item["enabled"], **_namespace_shape(name)}
            for name, item in entries.items()
        )
    )


def _check_namespaces_values(ck: Checker) -> None:
    """PT014: reviewed names, one switch per name, namespaces that are never pruned."""
    rel = f"{ADDONS_DIR}/{NAMESPACES_ADDON}/values.yaml"
    base = _values(ck, NAMESPACES_ADDON)
    names = _namespace_names(ck)
    known = {*_addon_dirs(ck.root), *sum(ADDON_EXTRA_NAMESPACES.values(), ())}
    known -= PROTECTED_NAMESPACES | {NAMESPACES_ADDON} | _tenant_projects(ck.root)
    for name in names:
        if name not in known:
            message = (
                "must be the namespace of another add-on, not protected or a tenant"
            )
            ck.add("PT014", rel, f"namespaces.{name}", message)
    for env in ENVIRONMENTS:
        file = f"{ADDONS_DIR}/{NAMESPACES_ADDON}/values-{env}.yaml"
        merged = _merge(base, _values(ck, NAMESPACES_ADDON, env))
        if not _namespace_entries_ok(merged.get("namespaces"), names):
            message = f"must hold exactly {names}, each with only enabled: true|false"
            ck.add("PT014", file, "namespaces", message)
        if merged.get("annotations") != KEEP_ANNOTATIONS:
            ck.add("PT014", file, "annotations", f"must be {KEEP_ANNOTATIONS}")


def _check_namespaces_project(ck: Checker, file: str, spec: Any) -> None:
    """PT014: the project may create exactly the namespaces of the values, by name."""
    names = _namespace_names(ck)
    expected = [{"group": "", "kind": "Namespace", "name": name} for name in names]
    if (_dig(spec, "clusterResourceWhitelist") or []) != expected:
        message = f"must be exactly {expected}"
        ck.add("PT014", file, "spec.clusterResourceWhitelist", message)


def _check_addon_project(ck: Checker, name: str, file: str, spec: Any) -> None:
    if name == NAMESPACES_PROJECT:
        _check_namespaces_project(ck, file, spec)
    else:
        _check_cluster_kinds(ck, name, file, spec)
    missing = ARGOPROJ_KINDS - _kinds(_dig(spec, "namespaceResourceBlacklist"))
    if missing:
        kinds = ", ".join(sorted(kind for _group, kind in missing))
        message = f"must blacklist argoproj.io {kinds}"
        ck.add("PT008", file, "spec.namespaceResourceBlacklist", message)
    directory = name[len(ADDON_PROJECT_PREFIX) :]
    namespaces = (directory, *ADDON_EXTRA_NAMESPACES.get(directory, ()))
    expected = [{"server": IN_CLUSTER, "namespace": item} for item in namespaces]
    if _dig(spec, "destinations") != expected:
        message = f"destinations must be exactly {expected}"
        ck.add("PT008", file, "spec.destinations", message)


def _check_root_project(ck: Checker, file: str, spec: Any) -> None:
    if _dig(spec, "destinations") != ROOT_DESTINATIONS:
        message = f"destinations must be exactly {ROOT_DESTINATIONS}"
        ck.add("PT008", file, "spec.destinations", message)
    if _dig(spec, "clusterResourceWhitelist"):
        message = "the root project may not manage cluster-scoped kinds"
        ck.add("PT008", file, "spec.clusterResourceWhitelist", message)
    allowed = _kinds(_dig(spec, "namespaceResourceWhitelist"))
    if not allowed or allowed - ROOT_PROJECT_KINDS:
        message = "must allow only argoproj.io AppProject and ApplicationSet"
        ck.add("PT008", file, "spec.namespaceResourceWhitelist", message)


def _check_project_name(
    ck: Checker, name: str, file: str, tenants: frozenset[str]
) -> None:
    """PT008: root and add-on rules go first; then ``platform-tenancy``, tenants."""
    known = name in (ROOT_PROJECT, TENANCY_PROJECT)
    known = known or name.startswith(ADDON_PROJECT_PREFIX)
    if not (known or _tenant_project(name, tenants)):
        message = (
            f"project {name} must be {ROOT_PROJECT}, {ADDON_PROJECT_PREFIX}<dir>, "
            f"{TENANCY_PROJECT} or a catalog tenant project"
        )
        ck.add("PT008", file, "metadata.name", message)


def _check_project_common(
    ck: Checker, name: str, file: str, spec: Any, tenants: frozenset[str]
) -> None:
    """PT008 rules shared by every project: name, wildcards, Namespace.

    ``Namespace`` is allowed only in ``platform-tenancy`` and, as a cluster-scoped
    kind with exact names (PT014), in ``addon-namespaces``.
    """
    for path, _key, value in _walk(spec, "spec"):
        if path == "spec.description":
            continue
        if isinstance(value, str) and GLOB_CHARS.search(value):
            ck.add("PT008", file, path, "wildcards are not allowed")
    for key in ("clusterResourceWhitelist", "namespaceResourceWhitelist"):
        forbidden = _kinds(_dig(spec, key)) & FORBIDDEN_PROJECT_KINDS
        named = name == NAMESPACES_PROJECT and key == "clusterResourceWhitelist"
        if forbidden and name != TENANCY_PROJECT and not named:
            ck.add("PT008", file, f"spec.{key}", "Namespace is not allowed")
    _check_project_name(ck, name, file, tenants)


def _check_projects(
    ck: Checker, projects: Mapping[str, tuple[str, dict[Any, Any]]]
) -> None:
    """PT008: project names, no wildcards or Namespace; per-project limits."""
    tenants = _tenant_projects(ck.root)
    for name, (file, doc) in sorted(projects.items()):
        spec = doc.get("spec")
        _check_project_common(ck, name, file, spec, tenants)
        if name.startswith(ADDON_PROJECT_PREFIX):
            _check_addon_project(ck, name, file, spec)
        elif name == ROOT_PROJECT:
            _check_root_project(ck, file, spec)
    if ROOT_PROJECT not in projects:
        ck.add("PT008", PROJECTS_DIR, "", f"AppProject {ROOT_PROJECT} is missing")


def _appset_target_problems(spec: Any) -> list[tuple[str, str]]:
    """PT011: the template destination and source are pinned."""
    wanted = {
        "spec.template.spec.destination": (
            {"server": IN_CLUSTER, "namespace": APPSET_NAMESPACE},
            _dig(spec, "template", "spec", "destination"),
        ),
        "spec.template.spec.source.path": (
            APPSET_SOURCE_PATH,
            _dig(spec, "template", "spec", "source", "path"),
        ),
        "spec.template.spec.source.repoURL": (
            CANONICAL_REPO,
            _dig(spec, "template", "spec", "source", "repoURL"),
        ),
    }
    return [
        (path, f"must be {want}") for path, (want, got) in wanted.items() if got != want
    ]


def _appset_template_problems(spec: Any) -> list[tuple[str, str]]:
    problems = _appset_target_problems(spec)
    if _dig(spec, "template", "spec", "project") != APPSET_PROJECT:
        problems.append(("spec.template.spec.project", f"must be {APPSET_PROJECT}"))
    if _dig(spec, "syncPolicy", "preserveResourcesOnDeletion") is not True:
        problems.append(("spec.syncPolicy.preserveResourcesOnDeletion", "must be true"))
    if isinstance(spec, dict) and "templatePatch" in spec:
        problems.append(("spec.templatePatch", "may not override the project"))
    return problems


def _appset_pin_problems(doc: Any) -> list[tuple[str, str]]:
    """PT011: every key set and fixed value of the ApplicationSet is pinned."""
    problems = _shape_problems(doc, APPSET_SHAPE)
    for keys, want in APPSET_VALUES.items():
        if _dig(doc, *keys) != want:
            problems.append((".".join(keys), f"must be {want}"))
    return problems


def _appset_generator_problems(spec: Any) -> list[tuple[str, str]]:
    generators = _dig(spec, "generators")
    if not (isinstance(generators, list) and len(generators) == 1):
        return [("spec.generators", "expected exactly one generator")]
    git = _dig(generators[0], "git")
    if not (isinstance(generators[0], dict) and list(generators[0]) == ["git"]):
        return [("spec.generators[0]", "must be a single git generator")]
    problems = []
    if not isinstance(git, dict) or set(git) != APPSET_GIT_KEYS:
        message = "must have exactly repoURL, revision, directories"
        problems.append(("spec.generators[0].git", message))
    if _dig(git, "directories") != APPSET_DIRECTORIES:
        message = f"directories must be exactly {APPSET_DIRECTORIES}"
        problems.append(("spec.generators[0].git.directories", message))
    return problems


def _applicationsets(ck: Checker) -> list[tuple[str, dict[Any, Any]]]:
    found = []
    for rel in _manifest_files(ck.root):
        if not rel.startswith(f"{APPSETS_DIR}/") or rel.endswith("/kustomization.yaml"):
            continue
        found += [
            (rel, doc)
            for doc in ck.docs(rel) or []
            if doc.get("kind") == "ApplicationSet"
        ]
    return found


def _check_applicationsets(ck: Checker) -> None:
    """PT011: exactly ``addons`` (fixed shape), the two of the services and ``tenancy``.

    TN013 and TN015 (``platform_tenancy.py check``) own the shapes of the others.
    """
    found = _applicationsets(ck)
    names = sorted(str(_dig(doc, "metadata", "name")) for _rel, doc in found)
    wanted = [
        APPSET_NAME,
        SERVICES_APPSET_NAME,
        SERVICES_KAFKA_APPSET_NAME,
        TENANCY_APPSET_NAME,
    ]
    if names != wanted:
        message = (
            f"expected exactly the ApplicationSets {', '.join(wanted)}, got {names}"
        )
        ck.add("PT011", APPSETS_DIR, "", message)
        return
    rel, doc = next(
        item for item in found if _dig(item[1], "metadata", "name") == APPSET_NAME
    )
    spec = doc.get("spec")
    problems = _appset_generator_problems(spec) + _appset_template_problems(spec)
    for path, message in problems + _appset_pin_problems(doc):
        ck.add("PT011", rel, path, message)


def _dir_files(ck: Checker, directory: str) -> list[str]:
    prefix = f"{directory}/"
    return [rel for rel in _manifest_files(ck.root) if rel.startswith(prefix)]


def _check_manifest_kinds(
    ck: Checker, directory: str, files: list[str], kind: str
) -> None:
    for item in files:
        if "/" in item[len(directory) + 1 :]:
            ck.add("PT012", item, "", "nested files are not allowed")
        for doc in ck.docs(item) or []:
            if doc.get("kind") != kind:
                ck.add("PT012", item, "kind", f"every document must be a {kind}")


def _check_dir_manifests(ck: Checker, directory: str, kind: str) -> None:
    """PT012: a kustomization lists exactly the local ``kind`` files of its dir."""
    rel = f"{directory}/kustomization.yaml"
    files = [item for item in _dir_files(ck, directory) if item != rel]
    _check_manifest_kinds(ck, directory, files, kind)
    kustomization = ck.doc(rel)
    if kustomization is None:
        return
    for key in sorted(set(kustomization) - KUSTOMIZATION_KEYS):
        ck.add("PT012", rel, key, "key is not allowed in a platform kustomization")
    wanted = sorted(item[len(directory) + 1 :] for item in files)
    resources = kustomization.get("resources")
    if not isinstance(resources, list) or sorted(map(str, resources)) != wanted:
        ck.add("PT012", rel, "resources", f"must list exactly the local files {wanted}")


def _check_overlay_shape(ck: Checker, env: str) -> None:
    """PT012: a root overlay has only its resources and well-formed patches."""
    rel = f"{ROOT_DIR}/{env}/kustomization.yaml"
    overlay = ck.doc(rel) if (ck.root / rel).is_file() else None
    if overlay is None:
        return
    for key in sorted(set(overlay) - OVERLAY_KEYS):
        ck.add("PT012", rel, key, "key is not allowed in a platform kustomization")
    if overlay.get("resources") != OVERLAY_RESOURCES:
        ck.add("PT012", rel, "resources", f"must be exactly {OVERLAY_RESOURCES}")
    patches = overlay.get("patches")
    patches = patches if isinstance(patches, list) and patches else [None]
    if any(
        not isinstance(patch, dict) or set(patch) != {"target", "patch"}
        for patch in patches
    ):
        ck.add("PT012", rel, "patches", "a patch has only target and patch")


def _check_root_files(ck: Checker) -> None:
    """PT012: platform/root holds only the root Applications and overlays."""
    allowed = {f"{ROOT_DIR}/{env}.yaml" for env in ENVIRONMENTS}
    allowed |= {f"{ROOT_DIR}/{env}/kustomization.yaml" for env in ENVIRONMENTS}
    for rel in _dir_files(ck, ROOT_DIR):
        if rel not in allowed:
            ck.add("PT012", rel, "", "unexpected file under platform/root")


def _argo_object(doc: dict[Any, Any]) -> bool:
    api = doc.get("apiVersion")
    api_match = isinstance(api, str) and api.startswith(f"{ARGOPROJ}/")
    return api_match or doc.get("kind") in ARGO_KINDS


def _stray_candidates(ck: Checker) -> list[str]:
    """YAML files under platform/ outside the dirs that may hold Argo CD objects."""
    base = ck.root / "platform"
    owned = tuple(f"{path}/" for path in (PROJECTS_DIR, APPSETS_DIR, ROOT_DIR))
    found = []
    for item in sorted(base.rglob("*")) if base.is_dir() else []:
        rel = item.relative_to(ck.root).as_posix()
        if rel.startswith(owned) or not item.is_file():
            continue
        if item.suffix in (".yaml", ".yml") and not _chart_internal(rel):
            found.append(rel)
    return found


def _chart_internal(rel: str) -> bool:
    """Whether ``rel`` is chart-internal and not parsed as a manifest.

    Chart-internal are ``platform/addons/<dir>/charts/`` (vendored subcharts),
    ``platform/tenancy/templates/`` (Helm templates; TN002 checks their render) and
    ``platform/addons/<dir>/templates/`` for every add-on but argocd (Helm
    templates; ``_check_local_templates`` scans them as text). The argocd
    ``templates/`` is not exempt: bootstrap applies the argocd render directly.
    """
    parts = rel.split("/")
    base = ADDONS_DIR.split("/")
    below = len(parts) > len(base) + 2 and parts[: len(base)] == base
    vendored = below and parts[len(base) + 1] == "charts"
    templates = below and parts[len(base) + 1] == "templates"
    templates = templates and parts[len(base)] != SELF_ADDON
    return vendored or templates or rel.startswith(f"{TENANCY_DIR}/templates/")


def _names_argo_objects(rel: str, text: str) -> bool:
    """Whether a template names Argo CD objects, apart from its exemption."""
    if rel in _ARGO_EXEMPT:
        text = _ARGO_EXEMPT[rel].sub("", text)
    return bool(_ARGO_TEXT.search(text))


def _check_local_templates(ck: Checker, dirs: Sequence[str]) -> None:
    """PT012: add-on templates (not argocd) never mention Argo CD objects.

    These templates are Helm text, so they are scanned as text instead of parsed.
    """
    for name in dirs:
        base = ck.root / ADDONS_DIR / name / "templates"
        if name == SELF_ADDON or not base.is_dir():
            continue
        for item in sorted(base.rglob("*")):
            if not item.is_file():
                continue
            rel = item.relative_to(ck.root).as_posix()
            try:
                text = item.read_text(encoding="utf-8")
            except (OSError, ValueError):
                ck.add("PT012", rel, "", "template is not readable text")
                continue
            if _names_argo_objects(rel, text):
                ck.add("PT012", rel, "", "argoproj.io objects are not allowed here")


def _check_stray_argo_objects(ck: Checker) -> None:
    """PT012: argoproj.io objects live only in projects, applicationsets, root."""
    for rel in _stray_candidates(ck):
        if any(_argo_object(doc) for doc in _objects(ck.docs(rel) or [])):
            ck.add("PT012", rel, "", "argoproj.io objects are not allowed here")


def _check_structure(ck: Checker) -> None:
    _check_dir_manifests(ck, PROJECTS_DIR, "AppProject")
    _check_dir_manifests(ck, APPSETS_DIR, "ApplicationSet")
    for env in ENVIRONMENTS:
        _check_overlay_shape(ck, env)
    _check_root_files(ck)
    _check_stray_argo_objects(ck)


def _argocd_wanted(env: str) -> dict[tuple[str, ...], object]:
    copies = 2 if env == "prod" else 1
    return {**ARGOCD_VALUES, **dict.fromkeys(ARGOCD_COPIES, copies)}


def _check_argocd_env(
    ck: Checker, env: str, merged: Any, images: Sequence[Any]
) -> None:
    rel = f"{ADDONS_DIR}/{SELF_ADDON}/values-{env}.yaml"
    values = _dig(merged, "argo-cd")
    if not isinstance(values, dict):
        ck.add("PT009", rel, "argo-cd", "argo-cd values must be a mapping")
        return
    for keys, want in _argocd_wanted(env).items():
        got = _dig(values, *keys)
        if got != want or type(got) is not type(want):
            path = "argo-cd." + ".".join(keys)
            ck.add("PT009", rel, path, f"must be {want!r}, got {got!r}")
    if _dig(values, "configs", "params", "application.namespaces") is not None:
        path = "argo-cd.configs.params.application.namespaces"
        ck.add("PT009", rel, path, "Applications must live only in argocd")
    pinned = {
        item.get("name"): f"{item.get('tag')}@{item.get('digest')}"
        for item in images
        if isinstance(item, dict)
    }
    for keys in ARGOCD_IMAGE_VALUES:
        image = _dig(values, *keys)
        message = _image_problem(image, pinned)
        if message:
            ck.add("PT009", rel, "argo-cd." + ".".join(keys), message)


def _image_problem(image: Any, pinned: Mapping[Any, str]) -> str | None:
    """Why an image value is not a pinned repository with its tag@digest."""
    repository, tag = _dig(image, "repository"), _dig(image, "tag")
    valid = isinstance(repository, str) and isinstance(tag, str)
    if not (valid and repository and tag and repository in pinned):
        return "image must set a pinned repository and a tag"
    if pinned[repository] != tag:
        return f"image {repository}:{tag} must equal a pinned tag@digest"
    return None


def _check_argocd_values(ck: Checker, pin: Mapping[Any, Any]) -> None:
    """PT009: the merged values of every environment keep strategy 3.3."""
    base = ck.doc(f"{ADDONS_DIR}/{SELF_ADDON}/values.yaml")
    if base is None:
        return
    images = pin.get("images")
    images = images if isinstance(images, list) else []
    for env in ENVIRONMENTS:
        rel = f"{ADDONS_DIR}/{SELF_ADDON}/values-{env}.yaml"
        overlay = ck.doc(rel) if (ck.root / rel).is_file() else None
        _check_argocd_env(ck, env, _merge(base, overlay or {}), images)


def priority_problems(docs: Sequence[Mapping[Any, Any]]) -> list[str]:
    """Why the PriorityClass documents break the reviewed ordering and policy."""
    names = sorted(str(_dig(doc, "metadata", "name")) for doc in docs)
    if names != sorted(PRIORITY_ORDER):
        return [f"classes must be exactly {list(PRIORITY_ORDER)}, got {names}"]
    by_name = {str(_dig(doc, "metadata", "name")): doc for doc in docs}
    problems = _priority_value_problems(by_name)
    for name, doc in by_name.items():
        problems += _priority_doc_problems(name, doc)
    return problems


def _priority_value_problems(by_name: Mapping[str, Mapping[Any, Any]]) -> list[str]:
    """PT013: strictly descending integer values equal to the reviewed pins."""
    problems = []
    values = [by_name[name].get("value") for name in PRIORITY_ORDER]
    if any(type(value) is not int for value in values) or any(
        high <= low for high, low in zip(values, values[1:])
    ):
        problems.append(f"values must be integers, strictly descending: {values}")
    for name, want in PRIORITY_VALUES.items():
        got = by_name[name].get("value")
        if got != want or type(got) is not int:
            problems.append(f"{name}: value must be the reviewed {want}, got {got!r}")
    return problems


def _priority_doc_problems(name: str, doc: Mapping[Any, Any]) -> list[str]:
    """PT013: kind, preemption policy, no global default, annotation, description."""
    want = "Never" if name in PRIORITY_NEVER else "PreemptLowerPriority"
    checks = (
        (doc.get("apiVersion"), "scheduling.k8s.io/v1", "apiVersion"),
        (doc.get("kind"), "PriorityClass", "kind"),
        (doc.get("preemptionPolicy"), want, "preemptionPolicy"),
        (doc.get("globalDefault"), False, "globalDefault"),
        (
            _dig(doc, "metadata", "annotations", SYNC_OPTIONS_KEY),
            "Prune=false,Delete=false",
            "Prune=false,Delete=false annotation",
        ),
    )
    problems = [
        f"{name}: {label} must be {expected!r}, got {got!r}"
        for got, expected, label in checks
        if got != expected or type(got) is not type(expected)
    ]
    description = doc.get("description")
    if not (isinstance(description, str) and description.strip()):
        problems.append(f"{name}: description is required")
    return problems


def _check_priority_classes(ck: Checker) -> None:
    """PT013: the add-on ships exactly the four reviewed PriorityClasses."""
    docs = ck.docs(PRIORITY_FILE)
    for message in priority_problems(docs) if docs is not None else []:
        ck.add("PT013", PRIORITY_FILE, "", message)


PRIORITY_FIELDS = ("value", "preemptionPolicy", "globalDefault")


def _priority_summary(doc: Mapping[Any, Any]) -> tuple[Any, ...]:
    return tuple(
        doc.get(key, False if key == "globalDefault" else None)
        for key in PRIORITY_FIELDS
    )


def rendered_priority_problems(
    rendered: str, reviewed: Sequence[Mapping[Any, Any]]
) -> list[str]:
    """Why the PriorityClasses of the rendered chart differ from the reviewed four."""
    got: dict[str, list[tuple[Any, ...]]] = {}
    for doc in _objects(_yaml().safe_load_all(rendered)):
        if doc.get("kind") == "PriorityClass":
            name = str(_dig(doc, "metadata", "name"))
            got.setdefault(name, []).append(_priority_summary(doc))
    want = {
        str(_dig(doc, "metadata", "name")): _priority_summary(doc) for doc in reviewed
    }
    problems = []
    for name in sorted(got.keys() - want.keys()):
        problems.append(f"{name}: PriorityClass is not one of the reviewed four")
    for name in sorted(want.keys() - got.keys()):
        problems.append(f"{name}: reviewed PriorityClass is missing from the render")
    for name in sorted(got.keys() & want.keys()):
        if got[name] != [want[name]]:
            problems.append(
                f"{name}: {list(PRIORITY_FIELDS)} must be {list(want[name])}, "
                f"got {[list(item) for item in got[name]]}"
            )
    return problems


def monitoring_crd_problem(addon: str, rendered: str) -> str | None:
    """Why the Prometheus operator CRDs of one render are not the reviewed set."""
    got = sorted(
        str(_dig(doc, "spec", "names", "plural"))
        for doc in _objects(_yaml().safe_load_all(rendered))
        if doc.get("kind") == "CustomResourceDefinition"
        and _dig(doc, "spec", "group") == MONITORING_GROUP
    )
    want = list(MONITORING_PLURALS) if addon == MONITORING_CRDS_ADDON else []
    if got == want:
        return None
    return f"{MONITORING_GROUP} CRDs must be exactly {want}, got {got}"


def node_autoscaler_problem(rendered: str) -> str | None:
    """Why one render brings a node autoscaler: a grown cluster is a stack change."""
    found = NODE_AUTOSCALER.search(rendered)
    if not found:
        return None
    return f"node autoscaler {found[1]}: docs/runbooks/grow-rule.md is the only way"


def _check_root(ck: Checker) -> None:
    for env in ENVIRONMENTS:
        _check_root_application(ck, env)
        _check_overlay(ck, env)


def run_check(root: Path) -> list[Finding]:
    """Run offline rules PT001-PT014 and PT017, and return unique findings."""
    ck = Checker(root)
    pins = _pins(ck)
    dirs = _addon_dirs(root)
    projects = _projects(ck)
    _check_addon_pins(ck, dirs, pins, projects)
    for name in dirs:
        _check_values_files(ck, name)
        pin = pins.get(name)
        if isinstance(pin, dict):
            _check_chart(ck, name, pin)
            if _dig(pin, "chart", "upstream") is False:
                _check_local_values(ck, name, pin)
    _check_test_only(ck)
    if NAMESPACES_ADDON in dirs:
        _check_namespaces_values(ck)
    if SELF_ADDON in dirs and isinstance(pins.get(SELF_ADDON), dict):
        _check_argocd_values(ck, pins[SELF_ADDON])
    if SELF_ADDON in dirs:
        _check_priority_classes(ck)
    _check_root(ck)
    _check_sources(ck)
    _check_projects(ck, projects)
    _check_applicationsets(ck)
    _check_structure(ck)
    _check_local_templates(ck, dirs)
    return list(dict.fromkeys(ck.findings))


# -------------------------------------------------------------------- vendor


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse a redirect whose target leaves https."""

    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> Any:
        if not newurl.startswith("https://"):
            raise urllib.error.URLError(f"redirect leaves https: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _https_open(url: str, timeout: int) -> bytes:
    """Download an https URL with a timeout, a size cap and https-only redirects."""
    if not url.startswith("https://"):
        raise ToolError(f"refusing non-https URL: {url}")
    opener = urllib.request.build_opener(_HttpsOnlyRedirect)
    try:
        with opener.open(url, timeout=timeout) as response:  # nosec B310
            data = response.read(MAX_DOWNLOAD_BYTES + 1)
    except (OSError, http.client.HTTPException) as exc:
        raise ToolError(f"download failed for {url}: {exc}") from exc
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise ToolError(f"download exceeds {MAX_DOWNLOAD_BYTES} bytes: {url}")
    return data


def _load_yaml_file(path: Path) -> dict[Any, Any]:
    yaml = _yaml()
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise UsageError(f"cannot load {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise UsageError(f"{path} must be a YAML mapping")
    return data


def _vendor_pin(root: Path, key: str) -> tuple[str, str, list[Any]]:
    pin = _dig(_load_yaml_file(root / PINS_PATH), "addons", key)
    if not isinstance(pin, dict):
        raise UsageError(f"{PINS_PATH} has no pin addons.{key}")
    chart = pin.get("chart")
    local = _dig(chart, "source") == "local"
    if not local or _dig(chart, "path") != f"{ADDONS_DIR}/{key}":
        raise UsageError(f"addons.{key} must be a local chart at {ADDONS_DIR}/{key}")
    name, version = _dig(chart, "name"), _dig(chart, "version")
    if not (isinstance(name, str) and isinstance(version, str)):
        raise UsageError(f"addons.{key}.chart needs a string name and version")
    images = pin.get("images")
    return name, version, images if isinstance(images, list) else []


def _load_index(opener: Opener, index_url: str) -> Any:
    yaml = _yaml()
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    raw = opener(index_url, DOWNLOAD_TIMEOUT_SECONDS)
    try:
        return yaml.load(raw, Loader=loader)  # nosec B506 - a SafeLoader
    except yaml.YAMLError as exc:
        raise ToolError(f"{index_url}: invalid YAML: {exc}") from exc


def _entry_fields(entry: Mapping[Any, Any], label: str) -> tuple[str, str]:
    """Return ``(sha256, first url)`` of an index entry or raise ToolError."""
    digest, urls = entry.get("digest"), entry.get("urls")
    if not (isinstance(digest, str) and _SHA256_HEX.fullmatch(digest)):
        raise ToolError(f"{label} has no sha256 digest")
    if not (isinstance(urls, list) and urls and isinstance(urls[0], str)):
        raise ToolError(f"{label} has no download URL")
    return digest, urls[0]


def _index_entry(
    opener: Opener, repository: str, name: str, version: str
) -> tuple[str, str]:
    """Return ``(sha256, url)`` of one chart version from the repository index."""
    base = repository.rstrip("/")
    index_url = f"{base}/index.yaml"
    entries = _dig(_load_index(opener, index_url), "entries", name)
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and str(entry.get("version")) == version:
            label = f"{index_url}: {name} {version}"
            digest, url = _entry_fields(entry, label)
            return digest, urllib.parse.urljoin(f"{base}/", url)
    raise ToolError(f"{index_url}: {name} {version} is not listed")


def _dump_chart(chart: Mapping[Any, Any]) -> str:
    yaml = _yaml()

    class _IndentDumper(yaml.SafeDumper):
        def increase_indent(self, flow: bool = False, indentless: bool = False) -> Any:
            return super().increase_indent(flow, False)

    return yaml.dump(
        dict(chart),
        Dumper=_IndentDumper,
        sort_keys=False,
        default_flow_style=False,
        width=1000,
    )


def _rewrite_image_tags(values: Path, images: Sequence[Any]) -> str:
    """Return values.yaml with ``tag: <tag>@<digest>`` set for each pinned image.

    The tag follows either ``repository: <name>`` or, for charts that split the
    name, ``registry: <host>`` and ``repository: <rest>``.
    """
    text = values.read_text(encoding="utf-8")
    for image in images:
        if not isinstance(image, dict):
            continue
        name = str(image.get("name"))
        ref = f"{image.get('tag')}@{image.get('digest')}"
        host, _, rest = name.partition("/")
        split = rf"registry:[ \t]*{re.escape(host)}[ \t]*\n[ \t]*repository:[ \t]*"
        pattern = re.compile(
            rf"(^[ \t]*(?:repository:[ \t]*{re.escape(name)}|{split}{re.escape(rest)})"
            r"[ \t]*\n[ \t]*tag:[ \t]*)\S+",
            re.MULTILINE,
        )
        text, count = pattern.subn(lambda match, ref=ref: match.group(1) + ref, text)
        if not count:
            raise ToolError(f"{values.name} sets no tag for pinned image {name}")
    return text


def vendor(root: Path, key: str, opener: Opener) -> str:
    """Bring the vendored chart, Chart.yaml and values.yaml in line with the pin."""
    name, version, images = _vendor_pin(root, key)
    chart_dir = root / ADDONS_DIR / key
    chart_file = chart_dir / "Chart.yaml"
    chart = _load_yaml_file(chart_file)
    deps = chart.get("dependencies")
    if not (isinstance(deps, list) and len(deps) == 1 and isinstance(deps[0], dict)):
        raise UsageError(f"{chart_file} must have exactly one dependency")
    repository = deps[0].get("repository")
    if not (isinstance(repository, str) and repository.startswith("https://")):
        raise UsageError(f"{chart_file}: dependency repository must be https")
    digest, url = _index_entry(opener, repository, name, version)
    archive = opener(url, DOWNLOAD_TIMEOUT_SECONDS)
    actual = hashlib.sha256(archive).hexdigest()
    if actual != digest:
        raise ToolError(f"{url}: sha256 {actual} differs from the index {digest}")
    values_text = _rewrite_image_tags(chart_dir / "values.yaml", images)
    charts = chart_dir / "charts"
    charts.mkdir(exist_ok=True)
    for old in charts.glob("*.tgz"):
        old.unlink()
    (charts / f"{name}-{version}.tgz").write_bytes(archive)
    deps[0]["version"] = version
    chart["version"] = version
    annotations = chart.get("annotations")
    chart["annotations"] = {
        **(annotations if isinstance(annotations, dict) else {}),
        UPSTREAM_ANNOTATION: digest,
    }
    chart_file.write_text(_dump_chart(chart), encoding="utf-8")
    (chart_dir / "values.yaml").write_text(values_text, encoding="utf-8")
    return tree_digest(chart_dir)


# ----------------------------------------------------------------- bootstrap


def _run(
    argv: Sequence[str],
    *,
    timeout: float,
    input_text: str | None = None,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a command in text mode with captured output and a hard timeout."""
    return subprocess.run(  # nosec B603
        list(argv),
        input=input_text,
        env=dict(env) if env is not None else None,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _show(argv: Sequence[str]) -> str:
    return " ".join([Path(argv[0]).name, *argv[1:]])


@dataclass(frozen=True)
class Stdio:
    """Optional stdin text and environment of one command."""

    input_text: str | None = None
    env: Mapping[str, str] | None = None


def _call(
    runner: Runner, argv: Sequence[str], *, timeout: float, stdio: Stdio = Stdio()
) -> subprocess.CompletedProcess[str]:
    try:
        result = runner(
            list(argv), timeout=timeout, input_text=stdio.input_text, env=stdio.env
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolError(f"{_show(argv)} failed: {exc}") from exc
    if result.returncode != 0:
        tail = (result.stderr or "").strip()[-2000:]
        raise ToolError(f"{_show(argv)} exited {result.returncode}: {tail}")
    return result


@dataclass(frozen=True)
class Kube:
    """kubectl bound to one kubeconfig and one wait timeout."""

    kubectl: str
    kubeconfig: str | None
    runner: Runner
    timeout: int
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic

    def retry(self, *args: str, deadline: float) -> str:
        """Run a kubectl wait until it succeeds or ``deadline`` passes.

        A CRD has no status right after the apply, so a failed wait is retried.
        Each attempt's ``--timeout`` is the remaining budget, at least 1s.
        """
        while True:
            now = self.monotonic()
            left = max(1, math.ceil(deadline - now))
            try:
                return self.run(*args, f"--timeout={left}s", wait=left)
            except ToolError as exc:
                if self.monotonic() >= deadline:
                    raise ToolError(
                        f"bootstrap did not finish within {self.timeout}s: {exc}"
                    ) from exc
                self.sleep(min(RETRY_SECONDS, max(0.0, deadline - self.monotonic())))

    def run(
        self, *args: str, input_text: str | None = None, wait: float | None = None
    ) -> str:
        """Run kubectl and return stdout; ToolError on failure."""
        argv = [self.kubectl]
        if self.kubeconfig:
            argv += ["--kubeconfig", self.kubeconfig]
        argv += list(args)
        stdio = Stdio(input_text=input_text)
        limit = (self.timeout if wait is None else wait) + 60
        return _call(self.runner, argv, timeout=limit, stdio=stdio).stdout

    def json(self, *args: str) -> dict[Any, Any]:
        """Run ``kubectl ... -o json`` and parse it."""
        text = self.run(*args, "-o", "json")
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ToolError(f"kubectl {' '.join(args)}: invalid JSON") from exc
        if not isinstance(data, dict):
            raise ToolError(f"kubectl {' '.join(args)}: expected a JSON object")
        return data


def _helm_env(home: Path) -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home),
        "HELM_CACHE_HOME": str(home / "cache"),
        "HELM_CONFIG_HOME": str(home / "config"),
        "HELM_DATA_HOME": str(home / "data"),
    }


@dataclass(frozen=True)
class ClusterInfo:
    """What Argo CD's repo-server tells helm: the server version and API list."""

    kube_version: str
    api_versions: tuple[str, ...]


def render_argocd(
    root: Path,
    env: str,
    helm: str,
    runner: Runner,
    cluster: ClusterInfo | None = None,
) -> str:
    """Render the argocd add-on exactly as the Application ``argocd`` does.

    With ``cluster`` the render also gets ``--kube-version`` and one
    ``--api-versions`` per API group version, as Argo CD passes them.
    """
    chart = root / ADDONS_DIR / SELF_ADDON
    values = [chart / "values.yaml", chart / f"values-{env}.yaml"]
    for item in values:
        if not item.is_file():
            raise UsageError(f"{item} is missing")
    argv = [helm, "template", SELF_ADDON, str(chart), "--namespace", ARGOCD_NAMESPACE]
    for item in values:
        argv += ["--values", str(item)]
    if cluster is not None:
        argv += ["--kube-version", cluster.kube_version]
        for version in cluster.api_versions:
            argv += ["--api-versions", version]
    return _helm_template(argv, runner)


def _helm_template(argv: list[str], runner: Runner) -> str:
    """Run one ``helm template`` with an empty helm home and return its output."""
    with tempfile.TemporaryDirectory(prefix="platform-tree-helm-") as home:
        env_vars = _helm_env(Path(home))
        stdio = Stdio(env=env_vars)
        result = _call(runner, argv, timeout=HELM_TIMEOUT_SECONDS, stdio=stdio)
    return result.stdout


def render_enabled_addon(
    root: Path,
    name: str,
    env: str,
    helm: str,
    runner: Runner,
    extra: Sequence[Path] = (),
) -> str:
    """Render one add-on with ``enabled: true`` and its CRDs, whatever is committed.

    ``extra`` are more values files, for tests of what no environment uses yet.
    """
    chart = root / ADDONS_DIR / name
    argv = [helm, "template", name, str(chart), "--namespace", name]
    argv += ["--include-crds"]
    for file in (chart / "values.yaml", chart / f"values-{env}.yaml", *extra):
        argv += ["--values", str(file)]
    argv += ["--set", "enabled=true"]
    return _helm_template(argv, runner)


def _cluster_info(kube: Kube) -> ClusterInfo:
    """Read the server's gitVersion and API versions through kubectl."""
    version = _dig(kube.json("version"), "serverVersion", "gitVersion")
    if not isinstance(version, str) or not version:
        raise ToolError("kubectl version reported no server gitVersion")
    apis = tuple(kube.run("api-versions").split())
    if not apis:
        raise ToolError("kubectl api-versions listed no API versions")
    return ClusterInfo(version, apis)


def _preflight(kube: Kube, root: Path, root_app: Path) -> None:
    """Dry-run the AppProject and root applies so a conflict aborts before changes.

    Each dry-run needs its own CRD: the AppProjects need appprojects.argoproj.io
    and the root Application needs applications.argoproj.io. A dry-run whose CRD
    is absent is skipped, since nothing of that kind can conflict yet; on first
    boot, with neither CRD, both are skipped. Both objects live in namespace
    ``argocd``, so without it nothing can conflict either (CRDs kept after the
    namespace was deleted) and both are skipped.
    """
    crds = [f"crd/{name}" for name in ARGOCD_CRDS]
    names = (*crds, f"namespace/{ARGOCD_NAMESPACE}")
    listed = kube.run("get", "--ignore-not-found", "-o", "name", *names).split()
    found = {item.rsplit("/", 1)[-1] for item in listed}
    if ARGOCD_NAMESPACE not in found:
        print(
            "bootstrap: no argocd namespace yet, skip the conflict dry-run", flush=True
        )
        return
    projects = f"appprojects.{ARGOPROJ}" in found
    apps = f"applications.{ARGOPROJ}" in found
    if not (projects or apps):
        print("bootstrap: no Argo CD CRDs yet, skip the conflict dry-run", flush=True)
        return
    dry = (*APPLY, "--dry-run=server")
    if projects:
        print("bootstrap: dry-run the AppProjects", flush=True)
        kube.run(*dry, "-k", str(root / PROJECTS_DIR))
    if apps:
        print("bootstrap: dry-run the root Application", flush=True)
        kube.run(*dry, "-f", str(root_app))


def bootstrap(root: Path, env: str, helm: str, kube: Kube) -> None:
    """Install Argo CD core, the AppProjects and the root Application."""
    root_app = root / ROOT_DIR / f"{env}.yaml"
    if not root_app.is_file():
        raise UsageError(f"{root_app} is missing")
    server = kube.run(
        "config", "view", "--minify", "-o", "jsonpath={.clusters[0].cluster.server}"
    ).strip()
    if not server:
        raise ToolError("the kubeconfig has no cluster API server")
    print(f"bootstrap: target API server {server}", flush=True)
    cluster = _cluster_info(kube)
    print(
        f"bootstrap: render {SELF_ADDON} for {env} on {cluster.kube_version}",
        flush=True,
    )
    rendered = render_argocd(root, env, helm, kube.runner, cluster)
    _preflight(kube, root, root_app)
    print("bootstrap: apply Argo CD (server-side)", flush=True)
    kube.run(*APPLY, "-f", "-", input_text=NAMESPACE_MANIFEST)
    kube.run(
        *APPLY,
        "--force-conflicts",
        "--namespace",
        ARGOCD_NAMESPACE,
        "-f",
        "-",
        input_text=rendered,
    )
    deadline = kube.monotonic() + kube.timeout
    crds = [f"crd/{name}" for name in ARGOCD_CRDS]
    kube.retry("wait", "--for=condition=Established", *crds, deadline=deadline)
    kinds = "deployments,statefulsets"
    workloads = kube.run(
        "--namespace", ARGOCD_NAMESPACE, "get", kinds, "-o", "name"
    ).split()
    if not workloads:
        raise ToolError("no Argo CD Deployments or StatefulSets were found")
    for workload in workloads:
        print(f"bootstrap: wait for {workload}", flush=True)
        args = ("--namespace", ARGOCD_NAMESPACE, "rollout", "status", workload)
        kube.retry(*args, deadline=deadline)
    print("bootstrap: apply AppProjects and the root Application", flush=True)
    kube.run(*APPLY, "-k", str(root / PROJECTS_DIR))
    kube.run(*APPLY, "-f", str(root_app))
    print("bootstrap: done", flush=True)


# ----------------------------------------------------------------------- e2e


def _spawn(argv: Sequence[str], log: Path) -> subprocess.Popen[bytes]:
    with log.open("wb") as handle:
        return subprocess.Popen(  # nosec B603
            list(argv), stdout=handle, stderr=subprocess.STDOUT, start_new_session=True
        )


def _free_port(host: str) -> int:
    """Return a free TCP port on ``host`` only."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def _signal_group(pid: int, signum: int) -> None:
    """Signal the process group led by ``pid`` (the daemon forks per connection).

    The daemon starts a new session, so its group id is its own pid; the pid is
    used directly instead of looking up the group of a pid that may be reused.
    """
    os.killpg(pid, signum)


def _run_name() -> str:
    return f"ptree-{os.getpid()}-{secrets.token_hex(2)}"


def _workdir(name: str) -> Path:
    return Path(tempfile.mkdtemp(prefix=f"platform-tree-{name}-"))


@dataclass(frozen=True)
class Deps:
    """Injectable side effects."""

    runner: Runner = _run
    opener: Opener = _https_open
    spawner: Callable[[Sequence[str], Path], Any] = _spawn
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic
    free_port: Callable[[str], int] = _free_port
    port_open: Callable[[str, int], bool] = _port_open
    signal_group: Callable[[int, int], None] = _signal_group
    run_name: Callable[[], str] = _run_name
    workdir: Callable[[str], Path] = _workdir


@dataclass(frozen=True)
class E2EConfig:
    """One e2e run: repository, cluster tool, unique name and work dir."""

    repo: Path
    cluster: str
    name: str
    work: Path
    keep: bool
    timeout: int
    canary: bool = False

    @property
    def kubeconfig(self) -> Path:
        """Kubeconfig of the disposable cluster, kept in the 0700 work dir."""
        return self.work / "kubeconfig"

    @property
    def srv(self) -> Path:
        """The snapshot repository served by git daemon."""
        return self.work / "srv" / "platform.git"


@dataclass
class E2EState:
    """Resources that teardown must release."""

    tools: dict[str, str] = field(default_factory=dict)
    cluster_started: bool = False
    daemon: Any = None
    kube: Kube | None = None


def _install_tools(cfg: E2EConfig, deps: Deps) -> dict[str, str]:
    dest = cfg.work / "tools"
    names = ("helm", "kubectl", cfg.cluster)
    argv = [
        sys.executable,
        str(cfg.repo / "scripts" / "platform_versions.py"),
        "install-tools",
        "--pins",
        str(cfg.repo / PINS_PATH),
        "--dest",
        str(dest),
        "--only",
        ",".join(names),
    ]
    _call(deps.runner, argv, timeout=900)
    return {name: str(dest / "bin" / name) for name in names}


def _node_image(repo: Path, cluster: str) -> str:
    image = _dig(_load_yaml_file(repo / PINS_PATH), "tools", cluster, "node_image")
    parts = [_dig(image, key) for key in ("name", "tag", "digest")]
    if not all(isinstance(part, str) and part for part in parts):
        raise UsageError(f"{PINS_PATH}: tools.{cluster}.node_image is incomplete")
    if not _DIGEST.fullmatch(parts[2]):
        raise UsageError(f"{PINS_PATH}: tools.{cluster}.node_image.digest is malformed")
    return f"{parts[0]}:{parts[1]}@{parts[2]}"


def _pinned_refs(repo: Path) -> set[str]:
    images = _dig(_load_yaml_file(repo / PINS_PATH), "addons", SELF_ADDON, "images")
    return {
        f"{item.get('name')}:{item.get('tag')}@{item.get('digest')}"
        for item in (images if isinstance(images, list) else [])
        if isinstance(item, dict)
    }


def _mirror_on_kind(cfg: E2EConfig, deps: Deps) -> None:
    """Pull the images of ``AWS_REGISTRY`` from a mirror and give them their own name.

    The containerd of kind cannot rewrite the path of an image, so a mirror entry like
    the one of k3d would not work. Without a copy the node asks ``AWS_REGISTRY``.
    """
    node = ["docker", "exec", f"{cfg.name}-control-plane"]
    prefix = f"{AWS_REGISTRY}/docker/"
    for ref in sorted(_pinned_refs(cfg.repo)):
        if not ref.startswith(prefix):
            continue
        # The node looks for the name with the digest and without the tag.
        name = re.sub(r":[^:/@]+@", "@", ref)
        for mirror in MIRRORS:
            copy = f"{mirror}/{name.removeprefix(prefix)}"
            tag = ["ctr", "--namespace", "k8s.io", "images", "tag", copy, name]
            try:
                _call(deps.runner, [*node, "crictl", "pull", copy], timeout=120)
                _call(deps.runner, [*node, *tag], timeout=60)
                break
            except ToolError as exc:
                print(f"e2e: {exc}", flush=True)


def _create_cluster(cfg: E2EConfig, deps: Deps, state: E2EState, image: str) -> None:
    """Create the cluster; k3d publishes its API on 127.0.0.1 only."""
    tool = state.tools[cfg.cluster]
    state.cluster_started = True
    wait = f"{cfg.timeout}s"
    if cfg.cluster == "k3d":
        registries = cfg.work / "registries.yaml"
        registries.write_text(json.dumps(K3D_REGISTRIES), encoding="utf-8")
        _call(
            deps.runner,
            [
                tool,
                "cluster",
                "create",
                cfg.name,
                "--image",
                image,
                "--k3s-arg=--disable=traefik@server:0",
                "--registry-config",
                str(registries),
                "--kubeconfig-update-default=false",
                "--kubeconfig-switch-context=false",
                "--api-port",
                f"{LOOPBACK}:{deps.free_port(LOOPBACK)}",
                "--wait",
                "--timeout",
                wait,
            ],
            timeout=cfg.timeout + 120,
        )
        argv = [tool, "kubeconfig", "write", cfg.name, "--output", str(cfg.kubeconfig)]
        _call(deps.runner, argv, timeout=60)
    else:
        argv = [tool, "create", "cluster", "--name", cfg.name, "--image", image]
        argv += ["--kubeconfig", str(cfg.kubeconfig), "--wait", wait]
        _call(deps.runner, argv, timeout=cfg.timeout + 120)
        _mirror_on_kind(cfg, deps)
    cfg.kubeconfig.chmod(0o600)


def _gateway(cfg: E2EConfig, deps: Deps) -> str:
    """Return the IPv4 gateway of the cluster's Docker network.

    Pods reach the host there, and the git daemon listens on that address only.
    """
    network = f"k3d-{cfg.name}" if cfg.cluster == "k3d" else "kind"
    argv = ["docker", "network", "inspect", network]
    argv += ["--format", "{{json .IPAM.Config}}"]
    output = _call(deps.runner, argv, timeout=60).stdout
    try:
        config = json.loads(output)
    except ValueError as exc:
        raise ToolError(f"docker network inspect {network}: invalid JSON") from exc
    for item in config if isinstance(config, list) else []:
        gateway = _dig(item, "Gateway")
        if isinstance(gateway, str) and "." in gateway:
            return gateway
    raise ToolError(f"docker network {network} has no IPv4 gateway")


def _commit_sha(runner: Runner, git: Sequence[str], what: str) -> str:
    sha = _call(runner, [*git, "rev-parse", "HEAD"], timeout=60).stdout.strip()
    if not re.fullmatch(r"[\da-f]{40}", sha):
        raise ToolError(f"{what} HEAD is not a commit SHA: {sha!r}")
    return sha


def _source_state(cfg: E2EConfig, deps: Deps) -> tuple[str, str]:
    """Record the tested checkout: its HEAD and ``clean`` or ``dirty``."""
    git = ["git", "-C", str(cfg.repo)]
    sha = _commit_sha(deps.runner, git, "source")
    status = _call(deps.runner, [*git, "status", "--porcelain"], timeout=60)
    return sha, "dirty" if status.stdout.strip() else "clean"


def _copy_sources(cfg: E2EConfig) -> None:
    """Snapshot step 1: platform/, the S4.2 fixture sources and the tenancy ones."""
    srv = cfg.srv
    shutil.copytree(cfg.repo / "platform", srv / "platform")
    shutil.copytree(cfg.repo / FIXTURE_DIR / "src", srv / "fixtures")
    tenancy = cfg.repo / TENANCY_FIXTURE_DIR / "src"
    shutil.copytree(tenancy, srv / "fixtures" / "tenancy")


def _stage_argv(cfg: E2EConfig, *extra: str) -> list[str]:
    stage = cfg.repo / "scripts" / "platform_tenancy.py"
    fixtures = cfg.repo / TENANCY_FIXTURE_DIR / "tenants"
    argv = [sys.executable, str(stage), "stage", "--root", str(cfg.srv)]
    argv += ["--fixtures", str(fixtures), "--state", str(cfg.work / STAGE_STATE)]
    return argv + list(extra)


def _stage(cfg: E2EConfig, deps: Deps, helm: str) -> None:
    """Snapshot step 2: fixture tenants, generated projects and both checks."""
    argv = _stage_argv(cfg, "--helm", helm)
    print(_call(deps.runner, argv, timeout=cfg.timeout * 4).stdout, end="", flush=True)


def _rewrite_urls(cfg: E2EConfig, url: str) -> None:
    """Snapshot step 3: point every canonical repository URL at the daemon."""
    for path in sorted(cfg.srv.rglob("*.yaml")):
        text = path.read_text(encoding="utf-8")
        if CANONICAL_REPO in text:
            path.write_text(text.replace(CANONICAL_REPO, url), encoding="utf-8")


def _append_source(cfg: E2EConfig, deps: Deps, url: str) -> None:
    """Snapshot step 4: the git URL joins the fixture tenant projects only."""
    argv = _stage_argv(cfg, "--append-source", url)
    print(_call(deps.runner, argv, timeout=cfg.timeout).stdout, end="", flush=True)


def _git_argv(srv: Path) -> list[str]:
    git = ["git", "-C", str(srv), "-c", "user.name=platform-tree"]
    git += ["-c", "user.email=platform-tree@invalid", "-c", "commit.gpgsign=false"]
    return git + ["-c", f"core.excludesFile={os.devnull}", "-c", "core.autocrlf=false"]


def commit_served(srv: Path, runner: Runner, message: str) -> str:
    """Commit every change of the repository that the daemon serves; return HEAD."""
    git = _git_argv(srv)
    _call(runner, [*git, "add", "--all"], timeout=60)
    commit = [*git, "commit", "--quiet", "--no-verify", "-m", message]
    _call(runner, commit, timeout=60)
    return _commit_sha(runner, git, "snapshot")


def _commit_snapshot(cfg: E2EConfig, deps: Deps) -> str:
    init = ["git", "init", "--quiet", "--initial-branch=main", str(cfg.srv)]
    _call(deps.runner, init, timeout=60)
    return commit_served(cfg.srv, deps.runner, "platform snapshot")


def _snapshot(cfg: E2EConfig, deps: Deps, url: str, helm: str) -> str:
    """Build the served git repo in the fixed order; return its HEAD."""
    _copy_sources(cfg)
    _stage(cfg, deps, helm)
    _rewrite_urls(cfg, url)
    _append_source(cfg, deps, url)
    return _commit_snapshot(cfg, deps)


def _start_daemon(
    cfg: E2EConfig, deps: Deps, state: E2EState, endpoint: tuple[str, int], sha: str
) -> None:
    """Serve the snapshot on the gateway address and prove it is our daemon."""
    host, port = endpoint
    base = str(cfg.srv.parent)
    argv = ["git", "daemon", "--reuseaddr", "--export-all", "--informative-errors"]
    argv += [f"--listen={host}", f"--port={port}", f"--base-path={base}", base]
    state.daemon = deps.spawner(argv, cfg.work / "git-daemon.log")
    deadline = deps.monotonic() + DAEMON_START_SECONDS
    while not deps.port_open(host, port):
        if state.daemon.poll() is not None:
            raise ToolError("git daemon exited during start-up")
        if deps.monotonic() >= deadline:
            raise ToolError(f"git daemon did not listen on {host}:{port}")
        deps.sleep(0.5)
    if state.daemon.poll() is not None:
        raise ToolError("git daemon exited; another process owns the port")
    url = f"git://{host}:{port}/platform.git"
    listed = _call(deps.runner, ["git", "ls-remote", url, "HEAD"], timeout=60)
    served = listed.stdout.split()[:1]
    if served != [sha]:
        raise ToolError(f"{url} serves {served}, expected the snapshot {sha}")


def _run_bootstrap(cfg: E2EConfig, deps: Deps, state: E2EState) -> None:
    argv = [
        sys.executable,
        "-I",
        "-S",
        str(cfg.repo / "scripts" / "platform_tree.py"),
        "bootstrap",
        "--env",
        "local",
        "--root",
        str(cfg.srv),
        "--helm",
        state.tools["helm"],
        "--kubectl",
        state.tools["kubectl"],
        "--kubeconfig",
        str(cfg.kubeconfig),
        "--timeout",
        str(cfg.timeout),
    ]
    print(_call(deps.runner, argv, timeout=cfg.timeout * 8).stdout, end="", flush=True)


def _applications(kube: Kube) -> dict[str, dict[Any, Any]]:
    items = kube.json(
        "--namespace", ARGOCD_NAMESPACE, "get", "applications.argoproj.io"
    )
    return {
        str(_dig(item, "metadata", "name")): item
        for item in (items.get("items") or [])
        if isinstance(item, dict)
    }


def _reconciled(app: Any) -> datetime | None:
    """Parse ``status.reconciledAt`` (RFC 3339); None when absent or malformed."""
    value = _dig(app, "status", "reconciledAt")
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _ready(app: Any, after: datetime | None = None) -> bool:
    """Synced and Healthy, and reconciled strictly after ``after`` when given."""
    settled = (
        _dig(app, "status", "sync", "status") == "Synced"
        and _dig(app, "status", "health", "status") == "Healthy"
    )
    if not settled or after is None:
        return settled
    reconciled = _reconciled(app)
    return reconciled is not None and reconciled > after


def _app_status(name: str, app: Any) -> str:
    if app is None:
        return f"{name}: missing"
    conditions = _dig(app, "status", "conditions")
    notes = [
        f"{_dig(item, 'type')}={_dig(item, 'message')}"
        for item in (conditions if isinstance(conditions, list) else [])
    ]
    return (
        f"{name}: sync={_dig(app, 'status', 'sync', 'status')} "
        f"health={_dig(app, 'status', 'health', 'status')} "
        f"operation={_dig(app, 'status', 'operationState', 'phase')} "
        f"message={_dig(app, 'status', 'operationState', 'message')} "
        f"conditions={notes} reconciledAt={_dig(app, 'status', 'reconciledAt')}"
    )


def _wait_applications(
    kube: Kube,
    deps: Deps,
    names: Sequence[str],
    timeout: float,
    after: datetime | None = None,
) -> dict[str, dict[Any, Any]]:
    deadline = deps.monotonic() + timeout
    while True:
        apps = _applications(kube)
        pending = [name for name in names if not _ready(apps.get(name), after)]
        if not pending:
            return apps
        if deps.monotonic() >= deadline:
            detail = "; ".join(_app_status(name, apps.get(name)) for name in pending)
            since = f" (reconciled after {after.isoformat()})" if after else ""
            raise E2EError(f"Applications not Synced and Healthy{since}: {detail}")
        deps.sleep(POLL_SECONDS)


def _latest_reconciled(apps: Mapping[str, Any], names: Sequence[str]) -> datetime:
    """The newest ``reconciledAt`` of the named Applications."""
    times = [_reconciled(apps.get(name)) for name in names]
    seen = [item for item in times if item is not None]
    if not seen:
        raise E2EError("no Application reported status.reconciledAt after run 2")
    return max(seen)


Fingerprints = dict[str, tuple[Any, str]]


def _fingerprints(kube: Kube) -> Fingerprints:
    """Generation and spec sha256 of the objects bootstrap re-applies.

    The Application CRD has no status subresource, so a status write bumps
    its generation: only the spec digest of ``root`` is compared.
    """
    kinds = f"deployments,statefulsets,appprojects.{ARGOPROJ},applications.{ARGOPROJ}"
    data = kube.json("--namespace", ARGOCD_NAMESPACE, "get", kinds)
    found: Fingerprints = {}
    for item in data.get("items") or []:
        kind, name = _dig(item, "kind"), _dig(item, "metadata", "name")
        if kind == "Application" and name != "root":
            continue
        spec = json.dumps(_dig(item, "spec"), sort_keys=True)
        generation = (
            None if kind == "Application" else _dig(item, "metadata", "generation")
        )
        found[f"{kind}/{name}"] = (
            generation,
            hashlib.sha256(spec.encode()).hexdigest(),
        )
    return found


def _assert_unchanged(before: Fingerprints, after: Fingerprints) -> None:
    """FR-9: a second bootstrap run changes no generation and no spec."""
    for key in sorted(before.keys() | after.keys()):
        if before.get(key) != after.get(key):
            was, now = before.get(key), after.get(key)
            raise E2EError(f"bootstrap run 2 changed {key}: {was} -> {now}")
    print(
        f"e2e: bootstrap run 2 changed nothing ({len(before)} objects compared)",
        flush=True,
    )


def _bootstrap_twice(
    cfg: E2EConfig, deps: Deps, state: E2EState, run: tuple[Kube, Sequence[str]]
) -> dict[str, dict[Any, Any]]:
    """Run bootstrap twice; run 2 changes nothing and is reconciled after it ends."""
    kube, names = run
    print("e2e: bootstrap run 1", flush=True)
    _run_bootstrap(cfg, deps, state)
    _wait_applications(kube, deps, names, cfg.timeout * 2)
    before = _fingerprints(kube)
    print("e2e: bootstrap run 2", flush=True)
    _run_bootstrap(cfg, deps, state)
    newer = _latest_reconciled(_applications(kube), names)
    apps = _wait_applications(kube, deps, names, cfg.timeout * 2, after=newer)
    _assert_unchanged(before, _fingerprints(kube))
    return apps


def _assert_sources(
    apps: Mapping[str, Any], names: Sequence[str], url: str, sha: str
) -> None:
    """Fail unless every Application synced the snapshot, not GitHub main."""
    for name in names:
        repo = _dig(apps[name], "spec", "source", "repoURL")
        revision = _dig(apps[name], "status", "sync", "revision")
        if repo != url or revision != sha:
            message = f"{name} synced {repo}@{revision}, expected {url}@{sha}"
            raise E2EError(message)


def _container_images(item: Any) -> list[str]:
    spec = _dig(item, "spec", "template", "spec")
    images = []
    for key in ("initContainers", "containers"):
        containers = _dig(spec, key)
        for container in containers if isinstance(containers, list) else []:
            images.append(str(_dig(container, "image")))
    return images


def _assert_workload(item: Mapping[Any, Any], pinned: set[str]) -> None:
    name = _dig(item, "metadata", "name")
    if _dig(item, "spec", "replicas") != 1:
        raise E2EError(f"{name} must run exactly 1 replica")
    stray = [image for image in _container_images(item) if image not in pinned]
    if stray:
        raise E2EError(f"{name} runs unpinned images {stray}")


def _assert_core_workloads(kube: Kube, pinned: set[str]) -> list[dict[Any, Any]]:
    """Live strategy 3.3 check: workload names, replicas and pinned images."""
    data = kube.json("--namespace", ARGOCD_NAMESPACE, "get", "deployments,statefulsets")
    items = [item for item in data.get("items") or [] if isinstance(item, dict)]
    found = {(item.get("kind"), _dig(item, "metadata", "name")) for item in items}
    if found != CORE_WORKLOADS:
        expected = sorted(CORE_WORKLOADS)
        raise E2EError(f"Argo CD workloads {sorted(found)} != {expected}")
    for item in items:
        _assert_workload(item, pinned)
    return items


def _print_evidence(
    apps: Mapping[str, Any], names: Sequence[str], items: Sequence[Mapping[Any, Any]]
) -> None:
    """One line per Application and per core workload for the run log."""
    for name in names:
        app = apps[name]
        sync = _dig(app, "status", "sync", "status")
        health = _dig(app, "status", "health", "status")
        revision = _dig(app, "status", "sync", "revision")
        print(f"e2e: app {name} sync={sync} health={health} revision={revision}")
    for item in items:
        who = f"{item.get('kind')}/{_dig(item, 'metadata', 'name')}"
        images = ",".join(_container_images(item))
        replicas = _dig(item, "spec", "replicas")
        print(f"e2e: workload {who} replicas={replicas} images={images}", flush=True)


def _assert_no_argo_objects(apps: Mapping[str, Any], addons: Sequence[str]) -> None:
    for name in addons:
        resources = _dig(apps[name], "status", "resources")
        for item in resources if isinstance(resources, list) else []:
            if _dig(item, "group") == ARGOPROJ:
                kind, obj = _dig(item, "kind"), _dig(item, "name")
                raise E2EError(f"add-on {name} owns argoproj.io {kind}/{obj}")


def _condition_messages(app: Any) -> list[str]:
    """Messages of conditions that are an InvalidSpecError or say not permitted."""
    conditions = _dig(app, "status", "conditions")
    found = []
    for item in conditions if isinstance(conditions, list) else []:
        message = str(_dig(item, "message"))
        if _dig(item, "type") == "InvalidSpecError" or "not permitted" in message:
            found.append(message)
    return found


def _operation_messages(app: Any) -> list[str]:
    """Operation and per-resource sync messages that say not permitted."""
    results = _dig(app, "status", "operationState", "syncResult", "resources")
    messages = [_dig(app, "status", "operationState", "message")]
    messages += [
        _dig(item, "message") for item in (results if isinstance(results, list) else [])
    ]
    return [m for m in messages if isinstance(m, str) and "not permitted" in m]


def _rejection(app: Any, project: str, needle: str = "") -> str | None:
    """Return a message of ``app`` that matches ``needle`` for ``project``, else None.

    Without a ``needle`` the message only has to name the project.
    """
    pattern = (needle or "<p>").replace("<p>", re.escape(project))
    for message in [*_condition_messages(app), *_operation_messages(app)]:
        if re.search(pattern, message):
            return message
    return None


def _wait_rejected(
    kube: Kube, deps: Deps, name: str, case: tuple[str, str], timeout: float
) -> str:
    project, needle = case
    deadline = deps.monotonic() + timeout
    while True:
        app = _applications(kube).get(name)
        reason = _rejection(app, project, needle)
        if reason:
            return reason
        if _dig(app, "status", "sync", "status") == "Synced":
            raise E2EError(f"{name} synced although project {project} forbids it")
        if deps.monotonic() >= deadline:
            raise E2EError(f"{name} was not rejected: {_app_status(name, app)}")
        deps.sleep(POLL_SECONDS)


def _scrape_ok(text: str) -> bool:
    """Whether a query answer holds at least one series and every value is 1."""
    try:
        series = _dig(json.loads(text), "data", "result")
    except ValueError:
        return False
    return bool(series) and all(_dig(item, "value")[1] == "1" for item in series)


def _wait_scrape(kube: Kube, deps: Deps, addons: Sequence[str], timeout: float) -> None:
    """Require that metrics are scraped and rules evaluated (S9.1, S9.2).

    Only for a tree that has the add-on ``observability``.
    """
    if OBSERVABILITY_ADDON not in addons:
        return
    deadline = deps.monotonic() + timeout
    text = ""
    while True:
        try:
            text = kube.run(*SCRAPE_QUERY)
        except ToolError as exc:
            text = str(exc)
        if _scrape_ok(text):
            print(
                "e2e: ServiceMonitor targets are up and vmalert evaluates", flush=True
            )
            return
        if deps.monotonic() >= deadline:
            raise E2EError(f"no scraped target or no evaluated rule: {text[-300:]}")
        deps.sleep(POLL_SECONDS)


def _negative_cases(cfg: E2EConfig, deps: Deps, kube: Kube, url: str) -> None:
    """Apply the escape fixtures and require each to be rejected."""
    for file, _name, _project, _needle in NEGATIVE_CASES:
        text = (cfg.repo / FIXTURE_DIR / file).read_text(encoding="utf-8")
        kube.run(*APPLY, "-f", "-", input_text=text.replace(CANONICAL_REPO, url))
    for _file, name, project, needle in NEGATIVE_CASES:
        reason = _wait_rejected(kube, deps, name, (project, needle), cfg.timeout)
        print(f"e2e: {name} rejected: {reason}", flush=True)
    leftovers = kube.json(
        "get",
        "configmaps",
        "--all-namespaces",
        f"--field-selector=metadata.name={ESCAPE_CONFIGMAP}",
    ).get("items")
    if leftovers:
        raise E2EError(f"ConfigMap {ESCAPE_CONFIGMAP} was created despite rejection")
    injected = kube.json(
        "--namespace",
        ARGOCD_NAMESPACE,
        "get",
        "appprojects.argoproj.io",
        f"--field-selector=metadata.name={ESCAPE_APPPROJECT}",
    ).get("items")
    if injected:
        raise E2EError(f"AppProject {ESCAPE_APPPROJECT} was created despite rejection")


def _tenancy_apps(root: Path) -> list[str]:
    """Names of the ``tenancy-<name>`` Applications the ApplicationSet creates."""
    base = root / TENANTS_DIR
    stems = sorted(item.stem for item in base.glob("*.yaml")) if base.is_dir() else []
    return [f"tenancy-{stem}" for stem in stems]


def _phase(deps: Deps, label: str, argv: list[str], timeout: float) -> None:
    """Run one e2e phase in a child process and print its output."""
    try:
        result = deps.runner(argv, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(getattr(exc, "stdout", None) or "", flush=True)
        raise ToolError(f"{label} failed: {exc}") from exc
    print(result.stdout, end="", flush=True)
    if result.returncode != 0:
        tail = (result.stderr or "").strip()[-2000:]
        raise E2EError(f"{label} exited {result.returncode}: {tail}")


def _tenancy_e2e(
    cfg: E2EConfig, deps: Deps, state: E2EState, snapshot: tuple[str, str]
) -> None:
    """Run the tenancy phase in a child process and print its output."""
    url, sha = snapshot
    script = cfg.repo / "scripts" / "platform_tenancy.py"
    argv = [sys.executable, str(script), "e2e", "--cluster", cfg.cluster]
    argv += ["--kubectl", state.tools["kubectl"], "--kubeconfig", str(cfg.kubeconfig)]
    argv += ["--run-name", cfg.name, "--git-url", url, "--sha", sha]
    argv += ["--root", str(cfg.srv), "--repo", str(cfg.repo)]
    argv += ["--artifacts", str(cfg.repo / ARTIFACT_DIR / cfg.name)]
    argv += ["--timeout", str(cfg.timeout)]
    _phase(deps, "tenancy e2e", argv, cfg.timeout * 8)


def _admission_e2e(cfg: E2EConfig, deps: Deps, state: E2EState) -> None:
    """Prove the admission policies of the service namespaces (S6.5)."""
    script = cfg.repo / "scripts" / "platform_admission.py"
    argv = [sys.executable, str(script), "e2e", "--kubectl", state.tools["kubectl"]]
    argv += ["--kubeconfig", str(cfg.kubeconfig), "--timeout", str(cfg.timeout)]
    _phase(deps, "admission e2e", argv, cfg.timeout * 4)


def _digest_e2e(cfg: E2EConfig, deps: Deps, state: E2EState) -> None:
    """Prove that Argo CD deploys a chart by its digest (S8.2)."""
    script = cfg.repo / "scripts" / "platform_digest_e2e.py"
    argv = [sys.executable, str(script), "e2e", "--cluster", cfg.cluster]
    argv += ["--helm", state.tools["helm"], "--kubectl", state.tools["kubectl"]]
    argv += ["--kubeconfig", str(cfg.kubeconfig), "--run-name", cfg.name]
    argv += ["--repo", str(cfg.repo), "--timeout", str(cfg.timeout)]
    _phase(deps, "digest e2e", argv, cfg.timeout * 4)


def _rollouts_smoke(cfg: E2EConfig, deps: Deps, state: E2EState) -> None:
    """Prove the Roles of the argo-rollouts add-on on the same cluster (S4.3)."""
    script = cfg.repo / "scripts" / "platform_rollouts_smoke.py"
    argv = [sys.executable, str(script), "e2e", "--kubectl", state.tools["kubectl"]]
    argv += ["--kubeconfig", str(cfg.kubeconfig), "--repo", str(cfg.repo)]
    argv += ["--timeout", str(cfg.timeout)]
    _phase(deps, "rollouts smoke", argv, cfg.timeout * 6)


def _chart_smoke(cfg: E2EConfig, deps: Deps, state: E2EState) -> None:
    """Run the vilna-service web-profile smoke (S7.8) on the same cluster."""
    script = cfg.repo / "scripts" / "platform_chart_smoke.py"
    argv = [sys.executable, str(script), "e2e", "--helm", state.tools["helm"]]
    argv += ["--kubectl", state.tools["kubectl"], "--kubeconfig", str(cfg.kubeconfig)]
    argv += ["--run-name", cfg.name, "--repo", str(cfg.repo)]
    argv += ["--artifacts", str(cfg.repo / ARTIFACT_DIR / cfg.name)]
    argv += ["--timeout", str(cfg.timeout)]
    _phase(deps, "chart smoke", argv, cfg.timeout * 4)


def _secrets_e2e(cfg: E2EConfig, deps: Deps, state: E2EState) -> None:
    """Prove Sealed Secrets and the RBAC of cert-manager (S4.3, S4.11)."""
    script = cfg.repo / "scripts" / "platform_secrets_e2e.py"
    argv = [sys.executable, str(script), "e2e", "--cluster", cfg.cluster]
    argv += ["--kubectl", state.tools["kubectl"]]
    argv += ["--kubeconfig", str(cfg.kubeconfig), "--repo", str(cfg.repo)]
    argv += ["--root", str(cfg.srv), "--timeout", str(cfg.timeout)]
    _phase(deps, "secrets e2e", argv, cfg.timeout * 8)


def _edge_e2e(cfg: E2EConfig, deps: Deps, state: E2EState) -> None:
    """Turn on the edge and the holding page through Argo CD and probe them.

    It runs last: it leaves the Gateway API CRDs behind, which the smoke refuses,
    and it stops Argo CD at its end.
    """
    script = cfg.repo / "scripts" / "platform_edge.py"
    argv = [sys.executable, str(script), "e2e", "--cluster", cfg.cluster]
    argv += ["--kubectl", state.tools["kubectl"]]
    argv += ["--kubeconfig", str(cfg.kubeconfig), "--repo", str(cfg.repo)]
    argv += ["--root", str(cfg.srv), "--timeout", str(cfg.timeout)]
    _phase(deps, "edge e2e", argv, cfg.timeout * 12)


def _canary_e2e(cfg: E2EConfig, deps: Deps, state: E2EState) -> None:
    """Prove the metrics-gated canary of the website (S9.9); about an hour."""
    script = cfg.repo / "scripts" / "platform_canary_e2e.py"
    argv = [sys.executable, str(script), "e2e", "--helm", state.tools["helm"]]
    argv += ["--kubectl", state.tools["kubectl"], "--kubeconfig", str(cfg.kubeconfig)]
    argv += ["--repo", str(cfg.repo), "--root", str(cfg.srv)]
    argv += ["--timeout", str(cfg.timeout)]
    _phase(deps, "canary e2e", argv, cfg.timeout * 15)


def _e2e_body(cfg: E2EConfig, deps: Deps, state: E2EState) -> None:
    state.tools = _install_tools(cfg, deps)
    _create_cluster(cfg, deps, state, _node_image(cfg.repo, cfg.cluster))
    host = _gateway(cfg, deps)
    port = deps.free_port(host)
    url = f"git://{host}:{port}/platform.git"
    source, flag = _source_state(cfg, deps)
    print(f"e2e: source HEAD {source} ({flag})", flush=True)
    sha = _snapshot(cfg, deps, url, state.tools["helm"])
    _start_daemon(cfg, deps, state, (host, port), sha)
    kube = Kube(state.tools["kubectl"], str(cfg.kubeconfig), deps.runner, cfg.timeout)
    state.kube = kube
    addons = _addon_dirs(cfg.srv)
    names = ["root", *addons, *_tenancy_apps(cfg.srv)]
    apps = _bootstrap_twice(cfg, deps, state, (kube, names))
    _assert_sources(apps, names, url, sha)
    workloads = _assert_core_workloads(kube, _pinned_refs(cfg.srv))
    _assert_no_argo_objects(apps, addons)
    _print_evidence(apps, names, workloads)
    _wait_scrape(kube, deps, addons, cfg.timeout)
    if cfg.canary:
        _canary_e2e(cfg, deps, state)
    else:
        _negative_cases(cfg, deps, kube, url)
        _tenancy_e2e(cfg, deps, state, (url, sha))
        _admission_e2e(cfg, deps, state)
        _digest_e2e(cfg, deps, state)
        _rollouts_smoke(cfg, deps, state)
        _chart_smoke(cfg, deps, state)
        _secrets_e2e(cfg, deps, state)
        _edge_e2e(cfg, deps, state)
    print(
        f"e2e: {cfg.cluster} passed at snapshot {sha} (source HEAD {source}, {flag})",
        flush=True,
    )


def _dump_diagnostics(cfg: E2EConfig, state: E2EState) -> None:
    """Write Application, event and pod-log evidence; never Secrets."""
    out = cfg.repo / ARTIFACT_DIR / cfg.name
    out.mkdir(parents=True, exist_ok=True)
    log = cfg.work / "git-daemon.log"
    if log.is_file():
        shutil.copyfile(log, out / "git-daemon.log")
    kube = state.kube
    if kube is None:
        return
    jobs = list(DIAGNOSTICS)
    try:
        pods = kube.run("--namespace", ARGOCD_NAMESPACE, "get", "pods", "-o", "name")
    except ToolError as exc:
        pods = ""
        (out / "pods-error.txt").write_text(str(exc), encoding="utf-8")
    for pod in pods.split():
        args = ("--namespace", ARGOCD_NAMESPACE, "logs", pod, "--all-containers")
        jobs.append((f"logs-{pod.rsplit('/', 1)[-1]}.txt", (*args, "--tail=500")))
    for file, args in jobs:
        try:
            text = kube.run(*args)
        except ToolError as exc:
            text = f"error: {exc}\n"
        (out / file).write_text(text, encoding="utf-8")
    print(f"e2e: diagnostics written to {out}", file=sys.stderr)


def _stop(process: Any, signal_group: Callable[[int, int], None]) -> None:
    """Terminate the daemon's whole process group, then kill it after 10 seconds.

    A daemon that already exited (and was reaped by ``poll``) is not signalled:
    its pid may belong to another process by now.
    """
    if process.poll() is not None:
        return

    def send(signum: int) -> None:
        try:
            signal_group(process.pid, signum)
        except ProcessLookupError:
            pass

    send(signal.SIGTERM)
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        send(signal.SIGKILL)
        process.wait(timeout=10)


def _delete_argv(cfg: E2EConfig, tool: str) -> list[str]:
    if cfg.cluster == "k3d":
        return [tool, "cluster", "delete", cfg.name]
    argv = [tool, "delete", "cluster", "--name", cfg.name]
    return [*argv, "--kubeconfig", str(cfg.kubeconfig)]


def _remove_labelled(cfg: E2EConfig, deps: Deps, kind: str) -> list[str]:
    """Remove the Docker containers or networks labelled with this run."""
    label = f"label={E2E_LABEL}={cfg.name}"
    if kind == "container":
        listing = ["docker", "ps", "-aq", "--filter", label]
        remove = ["docker", "rm", "-f"]
    else:
        listing = ["docker", "network", "ls", "-q", "--filter", label]
        remove = ["docker", "network", "rm"]
    try:
        ids = _call(deps.runner, listing, timeout=60).stdout.split()
        if ids:
            _call(deps.runner, [*remove, *ids], timeout=120)
    except ToolError as exc:
        return [str(exc)]
    return []


def _teardown(cfg: E2EConfig, deps: Deps, state: E2EState) -> list[str]:
    """Delete the cluster, stop the daemon and remove the work dir."""
    if cfg.keep:
        pid = getattr(state.daemon, "pid", None)
        print(
            f"e2e: kept cluster {cfg.name}, kubeconfig {cfg.kubeconfig}, "
            f"git daemon pid {pid}, work dir {cfg.work}",
            file=sys.stderr,
        )
        return []
    problems: list[str] = []
    if state.cluster_started:
        problems += _remove_labelled(cfg, deps, "container")
        argv = _delete_argv(cfg, state.tools[cfg.cluster])
        try:
            _call(deps.runner, argv, timeout=300)
        except ToolError as exc:
            problems.append(str(exc))
        problems += _remove_labelled(cfg, deps, "network")
    if state.daemon is not None:
        try:
            _stop(state.daemon, deps.signal_group)
        except (OSError, subprocess.TimeoutExpired) as exc:
            problems.append(f"git daemon: {exc}")
    shutil.rmtree(cfg.work, ignore_errors=True)
    for problem in problems:
        print(f"error: teardown: {problem}", file=sys.stderr)
    return problems


def _on_signal(signum: int, _frame: Any) -> None:
    """Turn SIGTERM/SIGHUP into an exit so the ``finally`` teardown runs."""
    raise SystemExit(128 + signum)


def run_e2e(cfg: E2EConfig, deps: Deps) -> None:
    """Run the disposable-cluster test; teardown runs on every exit path."""
    state = E2EState()
    problems: list[str] = []
    previous = {sig: signal.signal(sig, _on_signal) for sig in _EXIT_SIGNALS}
    try:
        _e2e_body(cfg, deps, state)
    except Exception:
        _dump_diagnostics(cfg, state)
        raise
    finally:
        ignored = {sig: signal.signal(sig, signal.SIG_IGN) for sig in _TEARDOWN_SIGNALS}
        try:
            problems = _teardown(cfg, deps, state)
        finally:
            for sig, handler in ignored.items():
                signal.signal(sig, previous.get(sig, handler))
    if problems:
        raise ToolError("teardown failed: " + "; ".join(problems))


# ----------------------------------------------------------------------- CLI


def _render_findings(root: Path, helm: str, runner: Runner) -> list[Finding]:
    """PT013: every environment render holds exactly the reviewed four classes.

    Skipped when the class file cannot be loaded: ``run_check`` has already
    reported it (PT010), and the render comparison needs the reviewed classes.
    """
    yaml = _yaml()
    try:
        text = (root / PRIORITY_FILE).read_text(encoding="utf-8")
        docs = list(yaml.safe_load_all(text))
    except (OSError, ValueError, yaml.YAMLError):
        return []
    reviewed = [doc for doc in docs if isinstance(doc, dict)]
    findings = []
    for env in ENVIRONMENTS:
        rendered = render_argocd(root, env, helm, runner)
        for message in rendered_priority_problems(rendered, reviewed):
            where = f"render[{env}]"
            findings.append(
                Finding("PT013", f"{ADDONS_DIR}/{SELF_ADDON}", where, message)
            )
    return findings


def _addon_findings(root: Path, helm: str, runner: Runner) -> list[Finding]:
    """PT016 and PT018 on every add-on, rendered as test and prod.

    PT016: only ``monitoring-crds`` ships Prometheus operator CRDs, and only two.
    PT018: no add-on brings a node autoscaler.
    """
    findings = []
    for name in _addon_dirs(root):
        for env in ("test", "prod"):
            rendered = render_enabled_addon(root, name, env, helm, runner)
            problems = {
                "PT016": monitoring_crd_problem(name, rendered),
                "PT018": node_autoscaler_problem(rendered),
            }
            where = f"render[{env}]"
            findings += [
                Finding(rule, f"{ADDONS_DIR}/{name}", where, message)
                for rule, message in problems.items()
                if message
            ]
    return findings


def _rbac_objects(docs: Iterable[Any], namespace: str) -> dict[tuple[str, ...], Any]:
    """Return the RBAC fields of each object by kind, namespace and name.

    A Namespace counts too: it decides which pods its namespace admits.
    """
    found: dict[tuple[str, ...], list[Any]] = {}
    for doc in _objects(docs):
        rbac = str(doc.get("apiVersion")).startswith(f"{RBAC_GROUP}/")
        if not (rbac or doc.get("kind") == "Namespace"):
            continue
        cluster = not rbac or str(doc.get("kind")).startswith("Cluster")
        where = "" if cluster else _dig(doc, "metadata", "namespace") or namespace
        key = (str(doc.get("kind")), str(where), str(_dig(doc, "metadata", "name")))
        fields = {name: doc[name] for name in RBAC_FIELDS if name in doc}
        found.setdefault(key, []).append(fields)
    return found


def _rendered_objects(
    root: Path, name: str, env: str, helm: str, runner: Runner
) -> list[dict[Any, Any]]:
    """Return the objects of one add-on, rendered with ``enabled=true``."""
    rendered = render_enabled_addon(root, name, env, helm, runner)
    return list(_objects(_yaml().safe_load_all(rendered)))


def _foreign_objects(docs: Iterable[Any], namespace: str, home: str) -> list[str]:
    """Return the objects outside ``home`` that are not RBAC.

    Argo CD writes an object without a namespace into ``namespace``.
    """
    found = []
    for doc in docs:
        where = _dig(doc, "metadata", "namespace") or namespace
        rbac = str(doc.get("apiVersion")).startswith(f"{RBAC_GROUP}/")
        if where != home and not rbac:
            found.append(f"{doc.get('kind')}/{where}/{_dig(doc, 'metadata', 'name')}")
    return sorted(found)


def _foreign_policies(
    docs: Iterable[Any], allowed: Collection[str]
) -> dict[tuple[str, ...], Any]:
    """Return the specs of the allowed NetworkPolicies, which are pinned like RBAC."""
    found: dict[tuple[str, ...], list[Any]] = {}
    for doc in _objects(docs):
        meta = doc.get("metadata") or {}
        key = (str(doc.get("kind")), str(meta.get("namespace")), str(meta.get("name")))
        if doc.get("kind") == "NetworkPolicy" and "/".join(key) in allowed:
            found.setdefault(key, []).append(doc.get("spec"))
    return found


def _pinned_problems(
    docs: Sequence[Any], reviewed: Any, name: str, home: str
) -> list[str]:
    """Why the rendered objects of an add-on break its pins (PT015).

    ``home`` is the only namespace that may hold objects that are not RBAC, except for
    those of ``ADDON_FOREIGN_OBJECTS``.
    """
    allowed = ADDON_FOREIGN_OBJECTS.get(name, frozenset())
    got, want = (
        _rbac_objects(items, name) | _foreign_policies(items, allowed)
        for items in (docs, reviewed or [])
    )
    keys = got.keys() | want.keys()
    changed = {key for key in keys if got.get(key) != want.get(key)}
    problems = [
        f"{'/'.join(filter(None, key))} differs from the render"
        for key in sorted(changed)
    ]
    for item in (i for i in _foreign_objects(docs, name, home) if i not in allowed):
        problems.append(f"{item} is not allowed outside the namespace {home}")
    return problems


def _route_findings(root: Path) -> list[Finding]:
    """PT019: Traefik reads every Secret of a namespace with routes (ADR-52).

    So no add-on may have a SealedSecret of ``ADDON_FOREIGN_OBJECTS`` in one, also
    while it is off and renders nothing.
    """
    sealed = [
        (name, item)
        for name, items in sorted(ADDON_FOREIGN_OBJECTS.items())
        for item in sorted(items)
        if item.startswith("SealedSecret/") and (root / ADDONS_DIR / name).is_dir()
    ]
    if not sealed:
        return []
    routes = _dig(_load_yaml_file(root / ROUTES_FILE), "routeSecrets", "namespaces")
    if not isinstance(routes, list) or not routes:
        raise UsageError(f"{ROUTES_FILE} must list routeSecrets.namespaces")
    return [
        Finding(
            "PT019",
            f"{ADDONS_DIR}/{name}",
            item,
            "its namespace has routes, so Traefik could read the Secret",
        )
        for name, item in sealed
        if item.split("/")[1] in routes
    ]


def _other_environment(namespace: str, env: str) -> bool:
    return env != "local" and namespace.endswith("-test") != (env == "test")


def _bare_address(doc: Mapping[Any, Any]) -> bool:
    """Whether an exception of ``SEALED_OPAQUE`` holds its one key and no extras."""
    spec = doc["spec"]
    template = spec["template"]
    return (
        spec.keys() == {"encryptedData", "template"}
        and (spec["encryptedData"] or {}).keys() == {"url"}
        and template.keys() == {"metadata", "type"}
        and (template["metadata"] or {}).keys() == {"name", "namespace"}
    )


def _sealed_copy_problem(doc: Mapping[Any, Any], env: str) -> str | None:
    """Why a password that is sealed for a service is wrong (PT019)."""
    meta = doc["metadata"]
    template = _dig(doc, "spec", "template") or {}
    opaque = f"SealedSecret/{meta['namespace']}/{meta.get('name')}" in SEALED_OPAQUE
    if not opaque and _other_environment(str(meta["namespace"]), env):
        return f"belongs to the other environment, not to {env}"
    want = "Opaque" if opaque else SEALED_COPY_TYPE
    if template.get("type") != want:
        return f"must become a Secret of the type {want}"
    return _sealed_content_problem(doc, opaque)


def _sealed_content_problem(doc: Mapping[Any, Any], opaque: bool) -> str | None:
    template = doc["spec"]["template"]
    if not (template.get("data") or {}).keys() <= {"username"}:
        return "must hold nothing but the username in plain text"
    if opaque and not _bare_address(doc):
        return "must hold the sealed key url, a name and a namespace, and nothing else"
    notes = {**(doc["metadata"].get("annotations") or {})}
    notes.update(_dig(template, "metadata", "annotations") or {})
    if any(f"sealedsecrets.bitnami.com/{scope}" in notes for scope in SEALED_SCOPES):
        return "must keep the strict scope of its sealed value"
    return None


def _sealed_copy_findings(
    docs: Iterable[Any], name: str, home: str, env: str
) -> list[Finding]:
    """PT019: check each SealedSecret that an add-on renders outside ``home``."""
    findings = []
    for doc in docs:
        where = _dig(doc, "metadata", "namespace") or home
        if doc.get("kind") != "SealedSecret" or where == home:
            continue
        if problem := _sealed_copy_problem(doc, env):
            item = f"{env}: SealedSecret/{where}/{_dig(doc, 'metadata', 'name')}"
            findings.append(Finding("PT019", f"{ADDONS_DIR}/{name}", item, problem))
    return findings


def _rbac_findings(root: Path, helm: str, runner: Runner) -> list[Finding]:
    """PT015: reviewed RBAC only, and nothing else outside the own namespace.

    It covers every add-on in ``RBAC_PINNED`` or ``ADDON_EXTRA_NAMESPACES``: the
    kinds of an AppProject apply in all its destinations, so the project alone would
    also let the add-on write, for example, a NetworkPolicy in a service namespace.
    Every environment is rendered with ``enabled=true``, so prod is checked while
    the add-on is still off there. The same render shows the passwords that an add-on
    seals for a service (PT019).
    """
    findings = _route_findings(root)
    names = sorted({*RBAC_PINNED, *ADDON_EXTRA_NAMESPACES})
    for name in (item for item in names if (root / ADDONS_DIR / item).is_dir()):
        rel = f"{RBAC_DIR}/{name}.yaml"
        reviewed = _load_yaml_file(root / rel)
        for env in ENVIRONMENTS:
            docs = _rendered_objects(root, name, env, helm, runner)
            test = env == "test" and name in TEST_NAMESPACE_ADDONS
            home = f"{name}-test" if test else name
            for message in _pinned_problems(docs, reviewed.get(env), name, home):
                findings.append(Finding("PT015", rel, env, message))
            findings += _sealed_copy_findings(docs, name, home, env)
    return findings


def _cmd_check(args: argparse.Namespace, deps: Deps) -> int:
    findings = run_check(Path(args.root))
    if args.helm:
        if not Path(args.helm).is_file():
            raise UsageError(f"--helm {args.helm} is not a file")
        findings += _render_findings(Path(args.root), args.helm, deps.runner)
        findings += _rbac_findings(Path(args.root), args.helm, deps.runner)
        findings += _addon_findings(Path(args.root), args.helm, deps.runner)
    for item in findings:
        print(item.render(), file=sys.stderr)
    return 1 if findings else 0


def _positive(value: int, flag: str) -> int:
    if value <= 0:
        raise UsageError(f"{flag} must be positive")
    return value


def _cmd_bootstrap(args: argparse.Namespace, deps: Deps) -> int:
    for flag, path in (("--helm", args.helm), ("--kubectl", args.kubectl)):
        if not Path(path).is_file():
            raise UsageError(f"{flag} {path} is not a file")
    if not Path(args.kubeconfig).is_file():
        raise UsageError(f"--kubeconfig {args.kubeconfig!r} is not a file")
    timeout = _positive(args.timeout, "--timeout")
    kube = Kube(args.kubectl, args.kubeconfig, deps.runner, timeout)
    kube = replace(kube, sleep=deps.sleep, monotonic=deps.monotonic)
    bootstrap(Path(args.root), args.env, args.helm, kube)
    return 0


def _cmd_vendor(args: argparse.Namespace, deps: Deps) -> int:
    digest = vendor(Path(args.root), args.addon, deps.opener)
    print(f"addons.{args.addon}.chart.digest: {digest}")
    return 0


def _cmd_e2e(args: argparse.Namespace, deps: Deps) -> int:
    timeout = _positive(args.timeout, "--timeout")
    name = deps.run_name()
    repo = Path(args.root).resolve()
    work = deps.workdir(name)
    cfg = E2EConfig(repo, args.cluster, name, work, args.keep, timeout, args.canary)
    run_e2e(cfg, deps)
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="platform_tree")
    sub = parser.add_subparsers(dest="command", required=True)
    root = ("--root", {"default": str(DEFAULT_ROOT)})
    timeout = ("--timeout", {"type": int, "default": DEFAULT_TIMEOUT_SECONDS})
    specs: dict[str, tuple[tuple[str, dict[str, Any]], ...]] = {
        "check": (root, ("--helm", {"default": None})),
        "bootstrap": (
            ("--env", {"choices": ENVIRONMENTS, "required": True}),
            ("--helm", {"required": True}),
            ("--kubectl", {"required": True}),
            ("--kubeconfig", {"required": True}),
            root,
            timeout,
        ),
        "vendor": (("--addon", {"required": True}), root),
        "e2e": (
            ("--cluster", {"choices": ("k3d", "kind"), "required": True}),
            ("--keep", {"action": "store_true"}),
            ("--canary", {"action": "store_true"}),
            root,
            timeout,
        ),
    }
    for name, flags in specs.items():
        item = sub.add_parser(name)
        for flag, options in flags:
            item.add_argument(flag, **options)
    return parser


_COMMANDS: dict[str, Callable[[argparse.Namespace, Deps], int]] = {
    "check": _cmd_check,
    "bootstrap": _cmd_bootstrap,
    "vendor": _cmd_vendor,
    "e2e": _cmd_e2e,
}


def main(argv: Sequence[str] | None = None, deps: Deps | None = None) -> int:
    """Run the CLI; side effects are injectable for tests."""
    args = _build_parser().parse_args(argv)
    try:
        return _COMMANDS[args.command](args, deps or Deps())
    except E2EError as exc:
        print(f"e2e failed: {exc}", file=sys.stderr)
        return 1
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
