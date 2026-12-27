#!/usr/bin/env python3
"""Prove and review the admission policies of the service namespaces (S6.4, S6.5, S6.7).

``review`` checks a live cluster before its policies change from Audit to Deny. It sends
every Role, RoleBinding, Service and CronJob of the service namespaces and of the
holding page back to the API server as a server-side dry run, so the real policies judge
the real objects and nothing changes. A live pod may keep its images, so for each one a
new pod with the same images is tried. Secrets are only listed by name; their content is
never requested. It fails when a policy is not active or an object breaks one. The
policy on the Jobs of Argo Rollouts judges only that account, so its objects are sent in
the name of the account (``kubectl --as``).

``e2e`` is a phase of ``platform_tree.py e2e``: on the disposable k3d or kind cluster,
where the policies are in Deny mode, it tries objects that must be refused and objects
that must be admitted, and then runs the review.
"""

from __future__ import annotations

import argparse
import copy
import functools
import json
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import _analysis_cases as analyses
import _route_job_cases as routes
import platform_services as ps
import platform_tenancy as tpt
import platform_tree as pt

RBAC_POLICY = "vilna-tenancy-rbac"
IPS_POLICY = "vilna-tenancy-externalips"
ROUTE_POLICY = "vilna-route-secrets"
HOLDING_RBAC_POLICY = "vilna-holding-page-rbac"
HOLDING_IPS_POLICY = "vilna-holding-page-externalips"
IMAGE_POLICY = "vilna-tenancy-images"
HOLDING_IMAGE_POLICY = "vilna-holding-page-images"
JOB_POLICY = "vilna-tenancy-load-jobs"
POD_POLICY = "vilna-tenancy-pods"
HOLDING_POD_POLICY = "vilna-holding-page-pods"
DATA_POLICY = "vilna-tenancy-secrets"
PLATFORM_IMAGE_POLICY = "vilna-platform-images"
STATEFUL_POLICY = "vilna-stateful-delete"
CRON_POLICY = "vilna-tenancy-load-cronjobs"
POLICY_KIND = "ValidatingAdmissionPolicy"
SERVICE_LABEL = "vilna.io/tier=service"
SERVICE_NAMESPACES = ("get", "namespaces", "-l", SERVICE_LABEL)
REVIEWED = ("roles", "rolebindings", "services", "cronjobs")
NAMESPACE = "website-test"
OTHER_NAMESPACE = "default"
# The other service of the catalog.
CRM_NAMESPACE = "crm-test"
HOLDING_NAMESPACE = "holding-page"
PROBE = "admission-probe"
RBAC_GROUP = "rbac.authorization.k8s.io"
PROTECTED = (
    ("networking.k8s.io", "networkpolicies"),
    ("", "resourcequotas"),
    ("", "limitranges"),
    (RBAC_GROUP, "roles"),
    (RBAC_GROUP, "rolebindings"),
)
WRITE_VERBS = (
    "create",
    "update",
    "patch",
    "delete",
    "deletecollection",
    "bind",
    "escalate",
    "*",
)
TRAEFIK = {"kind": "ServiceAccount", "name": "traefik", "namespace": "edge"}
OWN = {"kind": "ServiceAccount", "name": "website", "namespace": NAMESPACE}
# The job policy judges every Job of these accounts, and the Jobs of others only when
# their pods have the label of the load. NO_JOB_RIGHT is how the API server refuses the
# account in a namespace where it has no Role.
ROLLOUTS_USER = "system:serviceaccount:argo-rollouts:argo-rollouts"
# The controller that runs the Rollouts of a namespace. It has a Role only there.
ROLLOUTS_USERS = {
    f"{service}{end}": f"system:serviceaccount:{addon}:{addon}"
    for addon, service in pt.ROLLOUTS_SERVICES.items()
    for end in ("", "-test")
}
# The only account that may create a pod with the label of the load.
JOB_CONTROLLER = "system:serviceaccount:kube-system:job-controller"
# It creates the Jobs of a CronJob.
CRON_CONTROLLER = "system:serviceaccount:kube-system:cronjob-controller"
# The Job that the library chart renders; unit tests keep the two equal.
LOAD_JOB = Path(__file__).parents[1] / "tests/fixtures/platform/admission/load-job.yaml"
# The longest load of the library chart: maxDurationMinutes 120 and one minute more.
MAX_LOAD_SECONDS = 120 * 60 + 60
# The load all the time in test: 61 minutes from each full hour, and one minute more.
HOURLY_MINUTES = 61
HOURLY_SECONDS = HOURLY_MINUTES * 60 + 60
EGRESS_CLASS = "vilna.io/egress-gateway-control"
NO_JOB_RIGHT = 'cannot create resource "jobs"'
# The platform controllers with a Role in a service namespace: RoleBinding and Role have
# the same name (platformBindings in the values of the add-on).
# The last two name a service namespace that admits it and one that must not, if any.
CONTROLLERS = (
    (
        "Argo Rollouts",
        "argo-rollouts-workloads",
        "argo-rollouts/argo-rollouts",
        NAMESPACE,
        CRM_NAMESPACE,
    ),
    (
        "Argo Rollouts of the CRM",
        "argo-rollouts-workloads",
        "argo-rollouts-crm/argo-rollouts-crm",
        CRM_NAMESPACE,
        NAMESPACE,
    ),
    # The controllers of the backend services (docs/backend-launch.md).
    *(
        (
            f"Argo Rollouts of {service}",
            "argo-rollouts-workloads",
            f"{addon}/{addon}",
            f"{service}-test",
            NAMESPACE,
        )
        for addon, service in pt.ROLLOUTS_SERVICES.items()
        if service not in ("website", "crm")
    ),
    # A namespace with routes may never have a Secret, so these end at the backends.
    *(
        (what, name, account, "user-service-test", NAMESPACE)
        for what, name, account in (
            (
                "Sealed Secrets",
                "sealed-secrets-unseal",
                "sealed-secrets/sealed-secrets-controller",
            ),
            (
                "the metrics operator",
                "observability-operator",
                "observability/victoria-metrics-operator",
            ),
            ("vmagent", "observability-scrape", "observability/vmagent"),
            (
                "the release report",
                "release-report-reader",
                "release-report/release-report",
            ),
        )
    ),
    # The gateway reads the services of its own environment and no others.
    (
        "the gateway of test",
        "gateway-endpointslices",
        "api-gateway-test/iam-gateway",
        "user-service-test",
        "user-service",
    ),
    (
        "the gateway of prod",
        "gateway-endpointslices",
        "api-gateway/iam-gateway",
        "user-service",
        "user-service-test",
    ),
    (
        "kube-state-metrics",
        "kube-state-metrics",
        "observability/kube-state-metrics",
        NAMESPACE,
        "",
    ),
)
# The account that applies what a repository renders, and a service namespace without a
# route, so vilna-route-secrets does not answer first. ``run_e2e`` lends it.
ARGOCD = "system:serviceaccount:argocd:argocd-application-controller"
DATA_NAMESPACE = "admission-data"
KEPT_NAMESPACE = "admission-kept"
KEEP = "argocd.argoproj.io/sync-options=Prune=false,Delete=false"
APPROVED = "vilna.io/delete-approved=true"
DIGEST = "@sha256:" + "a" * 64
OWN_IMAGE = f"ghcr.io/vilnacrm-org/website{DIGEST}"
FOREIGN_IMAGE = f"ghcr.io/vilnacrm-org/crm{DIGEST}"
# What else runs beside a service and in the holding page (values of the add-on).
LOAD_IMAGE = (
    "docker.io/grafana/k6@sha256:"
    "2cd9cd09e4119340a122aaf06f30cf3009c19db23b87954909fba0d3eda58e08"
)
HOLDING_IMAGE = (
    "ghcr.io/static-web-server/static-web-server:2.44.3@sha256:"
    "ccf2d666ffe5f8ef2ec96bc40f07757605998c04b78f7d8fdb98a584dd4f5717"
)
# The only exemption of vilna-platform-images; a unit test compares it with the values.
ARGOCD_REDIS = (
    "ecr-public.aws.com/docker/library/redis:8.6.4-alpine@sha256:"
    "2cc044fc5a07c9b701f8f1255a309ae9ad7856e694ac03513bf3648c01e40763"
)
QUOTA_TEXT = "exceeded quota"
POLL_SECONDS = 2.0


@dataclass(frozen=True)
class Deps:
    """Injectable side effects."""

    runner: pt.Runner = pt._run
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic


@dataclass(frozen=True)
class Case:
    """One object and the policy that must refuse it; ``""`` when it is admitted.

    ``user`` sends it; without one it is the administrator of the kubeconfig.
    """

    name: str
    policy: str
    object: dict[str, Any]
    user: str = ""


def _meta(name: str, namespace: str) -> dict[str, Any]:
    return {"name": name, "namespace": namespace}


def role(
    group: str, resource: str, *verbs: str, namespace: str = NAMESPACE
) -> dict[str, Any]:
    """Return a Role with one rule."""
    rule = {"apiGroups": [group], "resources": [resource], "verbs": list(verbs)}
    return {
        "apiVersion": f"{RBAC_GROUP}/v1",
        "kind": "Role",
        "metadata": _meta(PROBE, namespace),
        "rules": [rule],
    }


def binding(
    role_ref: str,
    subjects: Sequence[Mapping[str, str]] = (OWN,),
    where: str = f"{NAMESPACE}/{PROBE}",
) -> dict[str, Any]:
    """Return the RoleBinding ``where`` to ``role_ref`` (``Kind/name``)."""
    namespace, name = where.split("/")
    kind, target = role_ref.split("/")
    return {
        "apiVersion": f"{RBAC_GROUP}/v1",
        "kind": "RoleBinding",
        "metadata": _meta(name, namespace),
        "roleRef": {"apiGroup": RBAC_GROUP, "kind": kind, "name": target},
        "subjects": [dict(item) for item in subjects],
    }


def service(*external: str, namespace: str = NAMESPACE) -> dict[str, Any]:
    """Return a ClusterIP Service, with ``externalIPs`` when addresses are given."""
    spec: dict[str, Any] = {"selector": {"app": PROBE}, "ports": [{"port": 80}]}
    if external:
        spec["externalIPs"] = list(external)
    meta = _meta(PROBE, namespace)
    return {"apiVersion": "v1", "kind": "Service", "metadata": meta, "spec": spec}


def opaque(namespace: str = NAMESPACE) -> dict[str, Any]:
    """Return a Secret without data."""
    meta = _meta(PROBE, namespace)
    return {"apiVersion": "v1", "kind": "Secret", "metadata": meta, "type": "Opaque"}


def filled(namespace: str, **data: str) -> dict[str, Any]:
    """Return a Secret whose data is a harmless marker."""
    return {**opaque(namespace), **({"data": data} if data else {})}


def pod(
    *images: str, namespace: str = NAMESPACE, init: Sequence[str] = ()
) -> dict[str, Any]:
    """Return a pod with these images that Pod Security and the quota admit."""
    # The quota of a test namespace admits only this priority.
    priority = tpt.TEST_PRIORITY if namespace.endswith("-test") else None
    spec = tpt._pod_spec("", "exec true", "Never", priority)
    base = spec["containers"][0]
    spec["containers"] = [
        {**base, "name": f"c{number}", "image": image}
        for number, image in enumerate(images)
    ]
    if init:
        spec["initContainers"] = [
            {**base, "name": f"i{number}", "image": image}
            for number, image in enumerate(init)
        ]
    meta = _meta(PROBE, namespace)
    return {"apiVersion": "v1", "kind": "Pod", "metadata": meta, "spec": spec}


@functools.cache
def _rendered_job() -> dict[str, Any]:
    job: dict[str, Any] = pt._load_yaml_file(LOAD_JOB)
    return job


def load_job(
    namespace: str = NAMESPACE,
    container: Mapping[str, Any] | None = None,
    labels: Mapping[str, str] | None = None,
    **changes: Any,
) -> dict[str, Any]:
    """Return the load Job of the library chart with changes of its pod.

    ``container`` changes its container, ``labels`` its labels and ``changes`` the rest.
    """
    job = copy.deepcopy(_rendered_job())
    job["metadata"]["namespace"] = namespace
    template = job["spec"]["template"]
    template["metadata"]["labels"].update(labels or {})
    template["spec"]["containers"][0].update(container or {})
    template["spec"].update(changes)
    return job


def hourly_job() -> dict[str, Any]:
    """Return the load Job as the CronJob of the library chart has it."""
    job = load_job()
    job["spec"]["activeDeadlineSeconds"] = HOURLY_SECONDS
    for item in job["spec"]["template"]["spec"]["containers"][0]["env"]:
        if item["name"] == "LOAD_DURATION":
            item["value"] = f"{HOURLY_MINUTES}m"
    return job


def load_cron(
    job: Mapping[str, Any] | None = None,
    namespace: str = NAMESPACE,
    name: str = "website-load",
    **changes: Any,
) -> dict[str, Any]:
    """Return the CronJob of the library chart around ``job``.

    ``changes`` change its spec.
    """
    spec = {
        "schedule": "0 * * * *",
        "concurrencyPolicy": "Allow",
        "startingDeadlineSeconds": 600,
        "successfulJobsHistoryLimit": 1,
        "failedJobsHistoryLimit": 1,
        "jobTemplate": {"spec": (job or hourly_job())["spec"]},
    }
    return {
        "apiVersion": "batch/v1",
        "kind": "CronJob",
        "metadata": _meta(name, namespace),
        "spec": {**spec, **changes},
    }


def reaper(
    namespace: str = "user-service-test",
    name: str = "user-service-reap",
    **changes: Any,
) -> dict[str, Any]:
    """Return the CronJob of user-service that the policy of the load excepts."""
    spec = {
        "schedule": "*/5 * * * *",
        "concurrencyPolicy": "Forbid",
        "jobTemplate": {
            "spec": {
                "template": {
                    "spec": {
                        **pod(own_image(namespace), namespace=namespace)["spec"],
                        "restartPolicy": "Never",
                    }
                }
            }
        },
    }
    return {
        "apiVersion": "batch/v1",
        "kind": "CronJob",
        "metadata": _meta(name, namespace),
        "spec": {**spec, **changes},
    }


def _role_cases() -> Iterator[Case]:
    read = ("get", "list", "watch")
    endpoints = role("discovery.k8s.io", "endpointslices", *read)
    yield Case("Role that reads EndpointSlices", "", endpoints)
    yield Case("Role without rules", "", {**endpoints, "rules": []})
    for group, resource in PROTECTED:
        yield Case(f"Role that reads {resource}", "", role(group, resource, *read))
        for verb in WRITE_VERBS:
            forbidden = role(group, resource, "get", verb)
            yield Case(f"Role with {verb} on {resource}", RBAC_POLICY, forbidden)
    status = role("", "resourcequotas/status", "patch")
    yield Case("Role that patches a quota status", RBAC_POLICY, status)
    yield Case("Role on every resource", RBAC_POLICY, role("", "*", "get"))
    yield Case("Role on every status", RBAC_POLICY, role("apps", "*/status", "get"))
    yield Case("Role on every API group", RBAC_POLICY, role("*", "pods", "get"))
    second = role("", "limitranges", "delete")
    second["rules"].insert(0, endpoints["rules"][0])
    yield Case("Role whose second rule deletes", RBAC_POLICY, second)


def _binding_cases() -> Iterator[Case]:
    yield Case("RoleBinding to a Role", "", binding(f"Role/{PROBE}"))
    yield Case("RoleBinding to view", "", binding("ClusterRole/view"))
    for name in ("edit", "admin", "cluster-admin"):
        item = binding(f"ClusterRole/{name}")
        yield Case(f"RoleBinding to {name}", RBAC_POLICY, item)
    outside = binding("ClusterRole/admin", where=f"{OTHER_NAMESPACE}/{PROBE}")
    yield Case("RoleBinding to admin outside the service namespaces", "", outside)
    yield Case("RoleBinding without subjects", "", binding(f"Role/{PROBE}", []))
    foreign = {**OWN, "namespace": OTHER_NAMESPACE}
    everyone = _group("system:authenticated")
    accounts = _group(f"system:serviceaccounts:{NAMESPACE}")
    person = {"kind": "User", "name": "website", "apiGroup": RBAC_GROUP}
    for what, subjects in (
        ("every authenticated user", [everyone]),
        ("the group of its own ServiceAccounts", [accounts]),
        ("a user", [person]),
        ("a ServiceAccount of another namespace", [foreign]),
        ("its own and a foreign ServiceAccount", [OWN, foreign]),
    ):
        item = binding(f"Role/{PROBE}", subjects)
        yield Case(f"RoleBinding to a Role for {what}", RBAC_POLICY, item)
    yield Case(
        "RoleBinding to view for every authenticated user",
        RBAC_POLICY,
        binding("ClusterRole/view", [everyone]),
    )


def _group(name: str) -> dict[str, str]:
    return {"kind": "Group", "name": name, "apiGroup": RBAC_GROUP}


def _traefik_cases() -> Iterator[Case]:
    edge = "ClusterRole/edge-traefik"
    place = f"{NAMESPACE}/edge-traefik"
    for env in ("test", "prod"):
        item = binding(f"{edge}-{env}", [TRAEFIK], place)
        yield Case(f"RoleBinding of Traefik for {env}", "", item)
    other = {**TRAEFIK, "namespace": NAMESPACE}
    user = {"kind": "User", "name": "traefik", "apiGroup": RBAC_GROUP}
    for what, item in (
        ("another subject", binding(f"{edge}-test", [OWN], place)),
        ("the subject of another namespace", binding(f"{edge}-test", [other], place)),
        ("a user of the same name", binding(f"{edge}-test", [user], place)),
        ("a second subject", binding(f"{edge}-test", [TRAEFIK, OWN], place)),
        ("no subject", binding(f"{edge}-test", [], place)),
        ("another name", binding(f"{edge}-test", [TRAEFIK])),
        ("another ClusterRole", binding("ClusterRole/admin", [TRAEFIK], place)),
        ("the cluster-wide role", binding(f"{edge}-cluster", [TRAEFIK], place)),
    ):
        yield Case(f"RoleBinding of Traefik with {what}", RBAC_POLICY, item)


def _controller_cases() -> Iterator[Case]:
    """The bindings of the other platform controllers, and near misses."""
    for what, name, account, home, other in CONTROLLERS:
        namespace, account_name = account.split("/")
        subject = {"kind": "ServiceAccount", "name": account_name}
        exact = [{**subject, "namespace": namespace}]
        place = f"{home}/{name}"
        yield Case(f"RoleBinding of {what}", "", binding(f"Role/{name}", exact, place))
        if other:
            item = binding(f"Role/{name}", exact, f"{other}/{name}")
            yield Case(f"RoleBinding of {what} in {other}", RBAC_POLICY, item)
        for miss, item in (
            ("to a ClusterRole", binding(f"ClusterRole/{name}", exact, place)),
            ("to another Role", binding(f"Role/{PROBE}", exact, place)),
            ("under another name", binding(f"Role/{name}", exact, f"{home}/{PROBE}")),
            ("and a second subject", binding(f"Role/{name}", [*exact, OWN], place)),
        ):
            yield Case(f"RoleBinding of {what} {miss}", RBAC_POLICY, item)


def _workload_role_cases() -> Iterator[Case]:
    """The Role that Argo Rollouts needs in a service namespace, and a wider one."""
    workloads = role("apps", "replicasets", "create", "update", "patch", "delete")
    routes = role("gateway.networking.k8s.io", "httproutes", "get", "update")
    workloads["rules"] += routes["rules"]
    yield Case("Role that writes ReplicaSets and HTTPRoutes", "", workloads)
    policies = role("networking.k8s.io", "networkpolicies", "update")
    wider = {**workloads, "rules": [*workloads["rules"], *policies["rules"]]}
    yield Case("the same Role with NetworkPolicies", RBAC_POLICY, wider)


def _service_cases() -> Iterator[Case]:
    yield Case("Service", "", service())
    yield Case("Service with externalIPs", IPS_POLICY, service("198.51.100.7"))
    outside = service("198.51.100.7", namespace=OTHER_NAMESPACE)
    yield Case("Service with externalIPs outside the service namespaces", "", outside)


def _opaque_cases() -> Iterator[Case]:
    yield Case("Secret in a route namespace", ROUTE_POLICY, opaque())
    outside = opaque(OTHER_NAMESPACE)
    yield Case("Secret outside the route namespaces", "", outside)


def _holding_cases() -> Iterator[Case]:
    """The holding page is no service, but the same rules hold in its namespace."""
    at = f"{HOLDING_NAMESPACE}/{PROBE}"
    place = f"{HOLDING_NAMESPACE}/edge-traefik"
    own = {**OWN, "namespace": HOLDING_NAMESPACE}
    traefik = binding("ClusterRole/edge-traefik-test", [TRAEFIK], place)
    yield Case("holding page: RoleBinding of Traefik", "", traefik)
    yield Case("holding page: Service", "", service(namespace=HOLDING_NAMESPACE))
    everyone = [_group("system:authenticated")]
    for what, item in (
        ("RoleBinding to admin", binding("ClusterRole/admin", [own], at)),
        ("RoleBinding for a foreign account", binding(f"Role/{PROBE}", [OWN], at)),
        ("RoleBinding for everyone", binding(f"Role/{PROBE}", everyone, at)),
        ("Role on every resource", role("", "*", "get", namespace=HOLDING_NAMESPACE)),
    ):
        yield Case(f"holding page: {what}", HOLDING_RBAC_POLICY, item)
    external = service("198.51.100.7", namespace=HOLDING_NAMESPACE)
    yield Case("holding page: Service with externalIPs", HOLDING_IPS_POLICY, external)
    yield Case("holding page: Secret", ROUTE_POLICY, opaque(HOLDING_NAMESPACE))


def _image_cases() -> Iterator[Case]:
    """The own image by digest, the listed ones, and near misses."""
    yield Case("Pod with the image of the service", "", pod(OWN_IMAGE))
    both = pod(OWN_IMAGE, init=[OWN_IMAGE])
    yield Case("Pod with the same image in an init container", "", both)
    prod = pod(OWN_IMAGE, namespace="website")
    yield Case("Pod of the service in prod", "", prod)
    yield Case("Pod of the synthetic load", "", pod(LOAD_IMAGE))
    outside = pod(FOREIGN_IMAGE, namespace=OTHER_NAMESPACE)
    yield Case("Pod with any image outside the service namespaces", "", outside)
    name = OWN_IMAGE.partition("@")[0]
    for what, item in (
        ("the image of another service", pod(FOREIGN_IMAGE)),
        ("a name that only starts the same", pod(f"{name}-x{DIGEST}")),
        ("the same name in another registry", pod(f"quay.io/{name}{DIGEST}")),
        ("a tag", pod(f"{name}:1.0.0")),
        ("the tag latest", pod(f"{name}:latest")),
        ("a tag and a digest", pod(f"{name}:1.0.0{DIGEST}")),
        ("neither tag nor digest", pod(name)),
        ("another digest of the load", pod(LOAD_IMAGE.partition("@")[0] + DIGEST)),
        ("a second, foreign container", pod(OWN_IMAGE, FOREIGN_IMAGE)),
        ("a foreign init container", pod(OWN_IMAGE, init=[FOREIGN_IMAGE])),
        ("the image of the holding page", pod(HOLDING_IMAGE)),
    ):
        yield Case(f"Pod with {what}", IMAGE_POLICY, item)
    holding = pod(HOLDING_IMAGE, namespace=HOLDING_NAMESPACE)
    yield Case("holding page: its Pod", "", holding)
    other = HOLDING_IMAGE.partition("@")[0] + DIGEST
    for what, image in (("another digest", other), ("a service image", OWN_IMAGE)):
        item = pod(image, namespace=HOLDING_NAMESPACE)
        yield Case(f"holding page: Pod with {what}", HOLDING_IMAGE_POLICY, item)


def own_image(namespace: str) -> str:
    """Return an image that the image policy admits in ``namespace``."""
    if namespace == HOLDING_NAMESPACE:
        return HOLDING_IMAGE
    service = namespace.removesuffix("-test")
    repository = ps.GATEWAY_REPOSITORY if service == ps.GATEWAY_NAME else service
    return f"ghcr.io/vilnacrm-org/{repository}{DIGEST}"


def _changed_pod(
    namespace: str = NAMESPACE,
    security: Mapping[str, Any] | None = None,
    **container: Any,
) -> dict[str, Any]:
    """Return an admitted pod with changes of its container and the pod's security."""
    item = pod(own_image(namespace), namespace=namespace)
    item["spec"]["containers"][0].update(container)
    item["spec"]["securityContext"].update(security or {})
    return item


def _writable(namespace: str) -> dict[str, Any]:
    """Return a pod that breaks only the rule on the root filesystem."""
    item = _changed_pod(namespace)
    secure = item["spec"]["containers"][0]["securityContext"]
    secure["readOnlyRootFilesystem"] = False
    return item


def _hygiene_cases() -> Iterator[Case]:
    """How a pod must run (S6.5), in a service namespace and beside the holding page."""
    secure = pod(OWN_IMAGE)["spec"]["containers"][0]["securityContext"]
    writable = _writable(NAMESPACE)["spec"]["containers"][0]["securityContext"]
    unset = {k: v for k, v in secure.items() if k != "readOnlyRootFilesystem"}
    first = _changed_pod()
    first["spec"]["initContainers"] = [
        {**first["spec"]["containers"][0], "name": "i0", "securityContext": writable}
    ]
    for what, item in (
        ("a writable root filesystem", _writable(NAMESPACE)),
        ("the default root filesystem", _changed_pod(securityContext=unset)),
        ("a writable init container", first),
    ):
        yield Case(f"Pod with {what}", POD_POLICY, item)
    name = "holding page: Pod with a writable root filesystem"
    yield Case(name, HOLDING_POD_POLICY, _writable(HOLDING_NAMESPACE))
    # Pod Security (restricted) answers first in the other namespaces, so the lent one,
    # which has neither it nor a LimitRange, shows the last two rules.
    at = DATA_NAMESPACE
    root = {**secure, "runAsNonRoot": False}
    cpu = {"requests": {"cpu": "5m"}}
    for what, policy, item in (
        ("every setting", "", _changed_pod(at)),
        ("no requests", POD_POLICY, _changed_pod(at, resources={})),
        ("no memory request", POD_POLICY, _changed_pod(at, resources=cpu)),
        (
            "no runAsNonRoot",
            POD_POLICY,
            _changed_pod(at, {"runAsNonRoot": None}),
        ),
        (
            "a container that may run as root",
            POD_POLICY,
            _changed_pod(at, securityContext=root),
        ),
    ):
        yield Case(f"Pod outside Pod Security with {what}", policy, item)


def _exempt_cases() -> Iterator[Case]:
    """The add-ons run outside the service namespaces, where the pod rules do not judge.

    So each rule that platform/addon-exemptions.yaml may name has a pod that breaks it.
    """
    secure = pod(OWN_IMAGE)["spec"]["containers"][0]["securityContext"]
    root = {**secure, "runAsNonRoot": False, "runAsUser": 0}
    for rule, item in (
        ("requests", _changed_pod("argocd", resources={})),
        ("non-root", _changed_pod(OTHER_NAMESPACE, securityContext=root)),
        ("read-only-root", _writable(OTHER_NAMESPACE)),
    ):
        yield Case(f"add-on: Pod with an exemption from {rule}", "", item)


def _data_cases() -> Iterator[Case]:
    """Argo CD applies no Secret with data; another account and an empty one pass."""
    at = DATA_NAMESPACE
    full = filled(at, probe="cHJvYmU=")
    yield Case("Secret with data from Argo CD", DATA_POLICY, full, ARGOCD)
    text = {**filled(at), "stringData": {"probe": "probe"}}
    yield Case("Secret with stringData from Argo CD", DATA_POLICY, text, ARGOCD)
    yield Case("Secret without data from Argo CD", "", filled(at), ARGOCD)
    yield Case("Secret with data from another account", "", full)
    outside = filled(OTHER_NAMESPACE, probe="cHJvYmU=")
    yield Case("Secret of Argo CD outside the service namespaces", "", outside, ARGOCD)


def _platform_image_cases() -> Iterator[Case]:
    """Outside the service namespaces: by digest, no ``latest`` and never from ECR."""
    account = "123456789012.dkr"
    for what, image, policy in (
        ("a tag and a digest", f"quay.io/x/y:1.0{DIGEST}", ""),
        ("the reviewed image of Argo CD", ARGOCD_REDIS, ""),
        ("ECR only in its path", f"quay.io/public.ecr.aws/y{DIGEST}", ""),
        ("a tag alone", "quay.io/x/y:1.0", PLATFORM_IMAGE_POLICY),
        ("no tag", "quay.io/x/y", PLATFORM_IMAGE_POLICY),
        ("latest and a digest", f"quay.io/x/y:latest{DIGEST}", PLATFORM_IMAGE_POLICY),
        ("a short digest", "quay.io/x/y@sha256:abc", PLATFORM_IMAGE_POLICY),
        *(
            (f"the registry {host}", f"{host}/x/y{DIGEST}", PLATFORM_IMAGE_POLICY)
            for host in (
                f"{account}.ecr.eu-central-1.amazonaws.com",
                f"{account}.ecr.cn-north-1.amazonaws.com.cn",
                f"{account}.ecr.eusc-de-east-1.amazonaws.eu",
                f"{account}.ecr-fips.us-east-1.amazonaws.com",
                "public.ecr.aws",
                "ecr-public.aws.com",
                "public.ecr.aws:443",
            )
        ),
        (
            "another digest of the reviewed image",
            ARGOCD_REDIS.partition("@")[0] + DIGEST,
            PLATFORM_IMAGE_POLICY,
        ),
    ):
        item = pod(image, namespace=OTHER_NAMESPACE)
        yield Case(f"platform: Pod with {what}", policy, item)


def _load_label_cases() -> Iterator[Case]:
    """With the label a pod reaches the entry point of the load at the edge."""
    for what, images, value, policy in (
        ("the image of the load", [LOAD_IMAGE], "true", ""),
        ("the image of the service", [OWN_IMAGE], "true", IMAGE_POLICY),
        ("a second image", [LOAD_IMAGE, OWN_IMAGE], "true", IMAGE_POLICY),
        # The NetworkPolicies ask for the value true.
        ("another value of the label", [OWN_IMAGE], "false", ""),
    ):
        item = pod(*images)
        item["metadata"]["labels"] = {tpt.LOAD_LABEL: value}
        name = f"Pod with the label of the load and {what}"
        yield Case(name, policy, item, JOB_CONTROLLER)
    alone = pod(LOAD_IMAGE)
    alone["metadata"]["labels"] = {tpt.LOAD_LABEL: "true"}
    name = "Pod with the label of the load that no Job created"
    yield Case(name, IMAGE_POLICY, alone)


def _job_volumes() -> Iterator[tuple[str, dict[str, Any]]]:
    secret, foreign = {"secretName": PROBE}, {"name": "kube-root-ca.crt"}
    token = {"sources": [{"serviceAccountToken": {"path": "token"}}]}
    for what, source in (
        ("a Secret volume", {"secret": secret}),
        ("a projected token", {"projected": token}),
        ("another ConfigMap", {"configMap": foreign}),
        ("a hostPath", {"hostPath": {"path": "/etc"}}),
    ):
        volumes = load_job()["spec"]["template"]["spec"]["volumes"]
        yield what, load_job(volumes=[*volumes, {"name": "extra", **source}])


def _job_containers() -> Iterator[tuple[str, dict[str, Any]]]:
    """Other images, and whatever else could start another program."""
    job = load_job()["spec"]["template"]["spec"]["containers"][0]
    name = LOAD_IMAGE.partition("@")[0]
    run = {"exec": {"command": ["sh"]}}
    mounts = [*job["volumeMounts"], {"name": "load", "mountPath": "/usr/bin/k6"}]
    for what, change in (
        ("the image of the service", {"image": OWN_IMAGE}),
        ("another digest of the load", {"image": name + DIGEST}),
        ("the load by a tag", {"image": f"{name}:1.8.3"}),
        ("a command", {"command": ["sh"]}),
        (
            "a remote output",
            {"args": [*job["args"][:-1], "--out=cloud", job["args"][-1]]},
        ),
        ("another script", {"args": [*job["args"][:-1], "https://example.invalid/x"]}),
        ("no arguments", {"args": []}),
        ("a hook", {"lifecycle": {"postStart": run}}),
        ("a liveness probe", {"livenessProbe": run}),
        ("a readiness probe", {"readinessProbe": run}),
        ("a startup probe", {"startupProbe": run}),
        ("a mount over the program", {"volumeMounts": mounts}),
    ):
        yield what, load_job(container=change)
    second = {**job, "name": "second", "image": OWN_IMAGE}
    yield "a second container", load_job(containers=[job, second])
    yield "an init container", load_job(initContainers=[{**job, "name": "init"}])


def _job_environments() -> Iterator[tuple[str, dict[str, Any]]]:
    env = load_job()["spec"]["template"]["spec"]["containers"][0]["env"]
    ref = {"name": PROBE}
    key = {"name": "LOAD_HOST", "valueFrom": {"secretKeyRef": {**ref, "key": "a"}}}
    resolution = {"name": "K6_AUTO_EXTENSION_RESOLUTION", "value": "true"}
    for what, change in (
        ("a variable from a Secret", {"env": [*env, key]}),
        ("every variable of a Secret", {"envFrom": [{"secretRef": ref}]}),
        (
            "a remote output by variable",
            {"env": [*env, {"name": "K6_OUT", "value": "x"}]},
        ),
        ("an unknown variable", {"env": [*env, {"name": "A", "value": "a"}]}),
        ("extensions turned on", {"env": [*env, resolution]}),
        ("the default for extensions", {"env": env[1:]}),
    ):
        yield what, load_job(container=change)


def _job_pods() -> Iterator[tuple[str, dict[str, Any]]]:
    """The other fields of the pod and its labels."""
    mounting, unlabelled = load_job(), load_job()
    del mounting["spec"]["template"]["spec"]["automountServiceAccountToken"]
    del unlabelled["spec"]["template"]["metadata"]
    term = {"matchExpressions": [{"key": "node", "operator": "Exists"}]}
    required = {"nodeSelectorTerms": [term]}
    affinity = {
        "nodeAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": required}
    }
    egress = {"vilna.io/egress": "external"}
    renamed = {"app.kubernetes.io/name": "website"}
    for what, item in (
        ("a mounted token", load_job(automountServiceAccountToken=True)),
        ("the default for the token", mounting),
        ("the account of the service", load_job(serviceAccountName="website")),
        ("that account in the old field", load_job(serviceAccount="website")),
        ("a pull Secret", load_job(imagePullSecrets=[{"name": PROBE}])),
        ("a toleration", load_job(tolerations=[{"operator": "Exists"}])),
        ("a node selector", load_job(nodeSelector={"kubernetes.io/os": "linux"})),
        ("the name of a node", load_job(nodeName="node")),
        ("an affinity", load_job(affinity=affinity)),
        ("a runtime class", load_job(runtimeClassName="crun")),
        ("a higher priority", load_job(priorityClassName="vilna-prod")),
        ("the name of the service on its pods", load_job(labels=renamed)),
        ("an unknown label on its pods", load_job(labels={"app": PROBE})),
        ("no label of the load", unlabelled),
        ("another value of the label", load_job(labels={tpt.LOAD_LABEL: "false"})),
        ("the label of external egress", load_job(labels=egress)),
        ("the label of an egress class", load_job(labels={EGRESS_CLASS: "true"})),
    ):
        yield what, item


def _job_bounds() -> Iterator[tuple[str, dict[str, Any]]]:
    """How many pods the Job runs, and for how long."""
    for what, change in (
        ("two pods at once", {"parallelism": 2}),
        ("two pods in a row", {"completions": 2}),
        ("a longer deadline", {"activeDeadlineSeconds": MAX_LOAD_SECONDS + 1}),
        ("no deadline", {"activeDeadlineSeconds": None}),
    ):
        job = load_job()
        job["spec"].update(change)
        yield what, job


def _job_cases() -> Iterator[Case]:
    """Argo Rollouts may create the load Job, and near misses of it."""
    yield Case("Job of the synthetic load", "", load_job(), ROLLOUTS_USER)
    # Argo Rollouts adds this label to the pods.
    labelled = load_job(labels={"analysisrun.argoproj.io/uid": PROBE})
    yield Case("Job of the load with the label of its run", "", labelled, ROLLOUTS_USER)
    longest = load_job()
    longest["spec"].update(
        activeDeadlineSeconds=MAX_LOAD_SECONDS, parallelism=1, completions=1
    )
    yield Case("Job of the longest load", "", longest, ROLLOUTS_USER)
    # The policy judges a Job of others only with the label of the load. The image
    # policy judges the pods of the rest later.
    other = load_job(container={"image": FOREIGN_IMAGE})
    yield Case("Job of another account with the label", JOB_POLICY, other)
    plain = copy.deepcopy(other)
    del plain["spec"]["template"]["metadata"]["labels"][tpt.LOAD_LABEL]
    yield Case("Job of another account without the label", "", plain)
    kinds = (_job_containers, _job_volumes, _job_environments, _job_pods, _job_bounds)
    for kind in kinds:
        for what, item in kind():
            name = f"Job of Argo Rollouts with {what}"
            yield Case(name, JOB_POLICY, item, ROLLOUTS_USER)


def _route_cases() -> Iterator[Case]:
    """The Job of the route registration (S7.7), and near misses of it."""
    for what, item in routes.admitted():
        yield Case(f"Job of {what}", "", item, ROLLOUTS_USER)
    for what, item in routes.refused(OWN_IMAGE):
        name = f"Job of the route registration with {what}"
        yield Case(name, routes.ROUTE_POLICY, item, ROLLOUTS_USER)
    # It judges these Jobs whoever creates them.
    foreign = routes.route_job({"image": FOREIGN_IMAGE})
    yield Case("Route Job of another account", routes.ROUTE_POLICY, foreign)
    # Argo Rollouts has no Role in prod on the disposable clusters.
    yield Case("Route Job in prod", "", routes.prod_job())
    for what, item in routes.prod_refused():
        yield Case(f"Route Job in prod with {what}", routes.ROUTE_POLICY, item)
    # Without the component the Job belongs to the policy of the load, and with both
    # labels too. So no Job of Argo Rollouts is judged by neither.
    plain = routes.route_job(labels={routes.COMPONENT: "other"})
    yield Case("Route Job without its component", JOB_POLICY, plain, ROLLOUTS_USER)
    both = routes.route_job(labels={tpt.LOAD_LABEL: "true"})
    yield Case("Route Job with the label of the load", JOB_POLICY, both, ROLLOUTS_USER)
    unset = routes.route_job(labels={tpt.LOAD_LABEL: "false"})
    name = "Route Job with another value of that label"
    yield Case(name, JOB_POLICY, unset, ROLLOUTS_USER)
    yield Case("Pod of the route registration", "", routes.route_pod(), JOB_CONTROLLER)
    # Only a Job starts the client, because the policy of the Job judges the command.
    yield Case("Pod of the route registration alone", IMAGE_POLICY, routes.route_pod())
    other = routes.route_pod(labels={routes.COMPONENT: "other"})
    yield Case("Pod with the client of the gateway alone", IMAGE_POLICY, other)


def _analysis_cases() -> Iterator[Case]:
    """Argo Rollouts reaches the metrics store, so an analysis may only read there."""
    for what, item in analyses.admitted():
        yield Case(f"Analysis with {what}", "", item)
    for what, item in analyses.refused():
        yield Case(f"Analysis with {what}", analyses.ANALYSIS_POLICY, item)


def _job_of_cron() -> dict[str, Any]:
    """Return a Job as the CronJob controller of Kubernetes creates it."""
    job = hourly_job()
    owner = {
        "apiVersion": "batch/v1",
        "kind": "CronJob",
        "name": "website-load",
        "uid": PROBE,
        "controller": True,
        "blockOwnerDeletion": True,
    }
    stamp = {"batch.kubernetes.io/cronjob-scheduled-timestamp": "2026-12-24T01:00:00Z"}
    job["metadata"] |= {
        "name": "website-load-29000000",
        "annotations": stamp,
        "ownerReferences": [owner],
    }
    return job


def _cron_cases() -> Iterator[Case]:
    """The load all the time in test, the reaper of user-service, and near misses."""
    yield Case("CronJob of the synthetic load", "", load_cron())
    yield Case("Job of that CronJob", "", _job_of_cron(), CRON_CONTROLLER)
    most = load_cron(successfulJobsHistoryLimit=3, failedJobsHistoryLimit=3)
    yield Case("CronJob that keeps three Jobs of each kind", "", most)
    late = hourly_job()
    late["spec"]["activeDeadlineSeconds"] += 1
    for what, item in (
        ("in prod", load_cron(namespace="website")),
        ("with another name", load_cron(name="website-load-2")),
        ("every minute", load_cron(schedule="* * * * *")),
        ("that keeps many good Jobs", load_cron(successfulJobsHistoryLimit=4)),
        ("that keeps many failed Jobs", load_cron(failedJobsHistoryLimit=4)),
        ("with Jobs of over 62 minutes", load_cron(late)),
    ):
        yield Case(f"CronJob {what}", CRON_POLICY, item)
    kinds = (_job_containers, _job_volumes, _job_environments, _job_pods, _job_bounds)
    for kind in kinds:
        for what, job in kind():
            yield Case(f"CronJob with {what}", CRON_POLICY, load_cron(job))


def _reaper_cases() -> Iterator[Case]:
    """The one excepted CronJob, and near misses."""
    yield Case("CronJob user-service-reap", "", reaper())
    for what, item in (
        ("of another service", reaper(NAMESPACE)),
        ("with another name", reaper(name="user-service-reap-2")),
        ("every minute", reaper(schedule="* * * * *")),
        ("that overlaps", reaper(concurrencyPolicy="Allow")),
    ):
        yield Case(f"CronJob user-service-reap {what}", CRON_POLICY, item)


def cases() -> list[Case]:
    """Return every case of the e2e."""
    kinds = (
        _role_cases,
        _binding_cases,
        _traefik_cases,
        _controller_cases,
        _workload_role_cases,
        _service_cases,
        _opaque_cases,
        _holding_cases,
        _image_cases,
        _load_label_cases,
        _hygiene_cases,
        _exempt_cases,
        _data_cases,
        _platform_image_cases,
        _job_cases,
        _route_cases,
        _analysis_cases,
        _cron_cases,
        _reaper_cases,
    )
    return [case for kind in kinds for case in kind()]


# ------------------------------------------------------------------ API server


def _dry_run(
    kube: pt.Kube, verb: str, item: Mapping[str, Any], user: str = ""
) -> tuple[bool, str]:
    """Send ``item`` as a server-side dry run; return success and what kubectl said."""
    argv = [*(["--as", user] if user else []), verb]
    argv += ["--dry-run=server", "-f", "-"]
    return _send(kube, argv, json.dumps(item))


def _send(kube: pt.Kube, args: Sequence[str], text: str | None) -> tuple[bool, str]:
    argv = [kube.kubectl, "--kubeconfig", str(kube.kubeconfig), *args]
    stdio = pt.Stdio(input_text=text)
    try:
        done = pt._call(kube.runner, argv, timeout=kube.timeout, stdio=stdio)
    except pt.ToolError as exc:
        return False, str(exc)
    return True, done.stderr or ""


def _violations(
    kube: pt.Kube, verb: str, item: Mapping[str, Any], user: str = ""
) -> list[str]:
    """Return the lines in which a policy names ``item``, as a warning or a refusal.

    The API server asks the quota after the policies. So a refusal by a full quota that
    names no policy means that none objects. Any other failure is an error, because it
    says nothing about the policies.
    """
    admitted, text = _dry_run(kube, verb, item, user)
    lines = [line.strip() for line in text.splitlines() if POLICY_KIND in line]
    if not admitted and not lines:
        if QUOTA_TEXT not in text:
            raise pt.ToolError(f"cannot check {_label(item)}: {text}")
        space = item["metadata"]["namespace"]
        print(f"admission: the quota of {space} is full; no policy objects", flush=True)
    return lines


def _label(item: Mapping[str, Any]) -> str:
    namespace, name = (pt._dig(item, "metadata", key) for key in ("namespace", "name"))
    return f"{namespace}/{item.get('kind')}/{name}"


def _tenancy_probes(namespace: str) -> list[tuple[str, dict[str, Any]]]:
    rbac, ips, images = RBAC_POLICY, IPS_POLICY, IMAGE_POLICY
    pods = POD_POLICY
    foreign = f"example.invalid/{PROBE}{DIGEST}"
    cron = load_cron(load_job(container={"image": foreign}), namespace)
    crons = [(CRON_POLICY, cron)]
    if namespace == HOLDING_NAMESPACE:
        rbac, ips, images = (
            HOLDING_RBAC_POLICY,
            HOLDING_IPS_POLICY,
            HOLDING_IMAGE_POLICY,
        )
        pods = HOLDING_POD_POLICY
        crons = []
    return [
        (rbac, binding("ClusterRole/admin", where=f"{namespace}/{PROBE}")),
        (ips, service("198.51.100.7", namespace=namespace)),
        (images, pod(foreign, namespace=namespace)),
        (pods, _writable(namespace)),
        *crons,
    ]


def _platform_probe(namespace: str) -> tuple[str, dict[str, Any]]:
    return PLATFORM_IMAGE_POLICY, pod("example.invalid/x:1", namespace=namespace)


def _require_active(
    kube: pt.Kube, namespace: str, probes: Sequence[tuple[str, dict[str, Any]]]
) -> None:
    """Fail unless each policy reacts to an object that breaks it."""
    for policy, item in probes:
        if not any(policy in line for line in _violations(kube, "create", item)):
            raise pt.E2EError(f"{policy} is not active in namespace {namespace}")


def _require_job_policy(kube: pt.Kube, namespace: str) -> None:
    """Fail unless the job policy reacts, where Argo Rollouts may create Jobs at all."""
    image = f"example.invalid/{PROBE}{DIGEST}"
    item = load_job(namespace, {"image": image})
    user = ROLLOUTS_USERS.get(namespace, ROLLOUTS_USER)
    try:
        lines = _violations(kube, "create", item, user)
    except pt.ToolError as exc:
        if NO_JOB_RIGHT not in str(exc):
            raise
        print(f"admission: Argo Rollouts may create no Job in {namespace}", flush=True)
        return
    if not any(JOB_POLICY in line for line in lines):
        raise pt.E2EError(f"{JOB_POLICY} is not active in namespace {namespace}")


def _selected_names(kube: pt.Kube, policy: str) -> list[str]:
    """Return the namespaces that the selector of a policy in the cluster names."""
    live = kube.json("get", "validatingadmissionpolicies", policy)
    selector = pt._dig(live, "spec", "matchConstraints", "namespaceSelector")
    return [
        name
        for item in pt._dig(selector, "matchExpressions") or []
        # Another key holds other values, such as the tier `service`.
        if item.get("key") == "kubernetes.io/metadata.name"
        for name in item.get("values") or []
    ]


def _route_namespaces(kube: pt.Kube) -> list[str]:
    """Return the existing namespaces that the Secret policy selects."""
    names = _selected_names(kube, ROUTE_POLICY)
    existing = _existing_namespaces(kube)
    return [name for name in names if name in existing]


def _existing_namespaces(kube: pt.Kube) -> set[str]:
    listed = kube.json("get", "namespaces").get("items") or []
    return {str(pt._dig(item, "metadata", "name")) for item in listed}


def _object_names(kube: pt.Kube, namespace: str, resource: str) -> list[str]:
    """Return the names of the objects of one kind, and nothing else about them.

    Without ``-o`` the API server answers with a table: name, type, size and age, but
    no content. With any ``-o``, also ``-o name``, kubectl downloads whole objects.
    """
    table = kube.run("--namespace", namespace, "get", resource, "--no-headers")
    return [line.split(maxsplit=1)[0] for line in table.splitlines() if line.strip()]


def _review_empty_namespaces(kube: pt.Kube) -> list[str]:
    """Return one line per object that ``vilna-route-secrets`` would refuse."""
    found = []
    for namespace in _route_namespaces(kube):
        _require_active(kube, namespace, [(ROUTE_POLICY, opaque(namespace))])
        names = _object_names(kube, namespace, "secrets")
        found += [f"{namespace}/{name}: needs an exemption" for name in names]
        print(f"admission: {len(names)} objects of kind Secret in {namespace}")
    return found


def review(kube: pt.Kube) -> list[str]:
    """Return one line per live object that breaks a policy."""
    found = _review_tenancy(kube) + _review_empty_namespaces(kube)
    return found + _review_platform(kube)


def _images(item: Mapping[str, Any]) -> list[str]:
    """Return every image of a live pod; the policy treats them all the same way."""
    kinds = ("containers", "initContainers", "ephemeralContainers")
    found = [entry for kind in kinds for entry in pt._dig(item, "spec", kind) or []]
    names = {str(entry.get("image")) for entry in found}
    # The new pod names the image of a volume as one of its containers.
    volumes = pt._dig(item, "spec", "volumes") or []
    names |= {
        str(pt._dig(entry, "image", "reference"))
        for entry in volumes
        if "image" in entry
    }
    return sorted(names)


def _same_pod(item: Mapping[str, Any]) -> dict[str, Any]:
    """Return a new pod with the settings of a live one, for the rules on them.

    The node and the volumes are left out, because the API server fills them in and no
    rule looks at them. A debug container cannot be part of a new pod.
    """
    spec = copy.deepcopy(dict(item["spec"]))
    for key in ("nodeName", "volumes", "priority", "ephemeralContainers"):
        spec.pop(key, None)
    for kind in ("containers", "initContainers"):
        for container in spec.get(kind) or []:
            container.pop("volumeMounts", None)
    meta = _meta(PROBE, pt._dig(item, "metadata", "namespace"))
    return {"apiVersion": "v1", "kind": "Pod", "metadata": meta, "spec": spec}


def _review_pods(kube: pt.Kube, namespace: str, settings: bool = True) -> list[str]:
    """Return one line per pod that would not start again with its images.

    With ``settings`` a pod with the same security settings and requests is tried too.
    """
    items = kube.json("--namespace", namespace, "get", "pods").get("items") or []
    found = []
    for item in items:
        tries = [pod(*_images(item), namespace=namespace)]
        tries += [_same_pod(item)] if settings else []
        lines = [line for again in tries for line in _violations(kube, "create", again)]
        label = _label({**item, "kind": "Pod"})
        found += [f"{label}: {line}" for line in dict.fromkeys(lines)]
    print(f"admission: checked {len(items)} pods in {namespace}", flush=True)
    return found


def _service_namespaces(kube: pt.Kube) -> list[str]:
    listed = kube.json(*SERVICE_NAMESPACES).get("items") or []
    return [str(pt._dig(item, "metadata", "name")) for item in listed]


def _review_platform(kube: pt.Kube) -> list[str]:
    """Return one line per pod of the platform with an image that is not admitted."""
    # The policy names the namespaces that it leaves out, such as kube-system.
    left_out = _selected_names(kube, PLATFORM_IMAGE_POLICY)
    services = _service_namespaces(kube)
    found = []
    # One list for all: a namespace can begin to end at any time.
    for item in kube.json("get", "namespaces").get("items") or []:
        namespace = str(pt._dig(item, "metadata", "name"))
        if namespace in services:
            continue
        if namespace in left_out:
            print(f"admission: {PLATFORM_IMAGE_POLICY} leaves out {namespace}")
            continue
        if pt._dig(item, "metadata", "deletionTimestamp"):
            print(f"admission: {namespace} is being deleted; not checked")
            continue
        _require_active(kube, namespace, [_platform_probe(namespace)])
        found += _review_pods(kube, namespace, settings=False)
    return found


def _review_tenancy(kube: pt.Kube) -> list[str]:
    namespaces = _service_namespaces(kube)
    if not namespaces:
        raise pt.E2EError("no namespace has the label vilna.io/tier=service")
    if HOLDING_NAMESPACE in _existing_namespaces(kube):
        namespaces.append(HOLDING_NAMESPACE)
    found = []
    for namespace in namespaces:
        _require_active(kube, namespace, _tenancy_probes(namespace))
        if namespace != HOLDING_NAMESPACE:
            _require_job_policy(kube, namespace)
        items = kube.json("--namespace", namespace, "get", ",".join(REVIEWED))
        objects = items.get("items") or []
        for item in objects:
            lines = _violations(kube, "replace", item)
            found += [f"{_label(item)}: {line}" for line in lines]
        print(f"admission: checked {len(objects)} objects in {namespace}", flush=True)
        found += _review_pods(kube, namespace)
    return found


def _wait_active(kube: pt.Kube) -> None:
    """A new policy needs a few seconds before it judges requests."""
    probes = [
        *_tenancy_probes(NAMESPACE),
        *_tenancy_probes(HOLDING_NAMESPACE),
        (ROUTE_POLICY, opaque()),
        _platform_probe(OTHER_NAMESPACE),
    ]
    end = kube.monotonic() + kube.timeout
    while True:
        try:
            _require_active(kube, NAMESPACE, probes)
            _require_job_policy(kube, NAMESPACE)
            return
        except pt.E2EError:
            if kube.monotonic() >= end:
                raise
        kube.sleep(POLL_SECONDS)


def _only_exists(text: str) -> bool:
    """The API server looks for an object of that name only after the admission.

    The platform itself creates some of these objects. The refused cases with the same
    names prove the order: they must name the policy, not the existing object.
    """
    return "(AlreadyExists)" in text and POLICY_KIND not in text


def _check_case(kube: pt.Kube, case: Case, verb: str = "create") -> None:
    _check_answer(case, *_dry_run(kube, verb, case.object, case.user))


def _check_answer(case: Case, admitted: bool, text: str) -> None:
    admitted = admitted or _only_exists(text)
    if case.policy:
        passed = not admitted and POLICY_KIND in text and case.policy in text
    else:
        passed = admitted
    if not passed:
        want = f"a refusal by {case.policy}" if case.policy else "no refusal"
        raise pt.E2EError(f"{case.name}: expected {want}, got {text!r}")
    print(f"admission: {case.name} {'admitted' if admitted else 'refused'}", flush=True)


def _check_update(kube: pt.Kube) -> None:
    """An admitted Role may not become a forbidden one."""
    allowed = role("discovery.k8s.io", "endpointslices", "get")
    kube.run(*pt.APPLY, "-f", "-", input_text=json.dumps(allowed))
    try:
        changed = role("networking.k8s.io", "networkpolicies", "update")
        case = Case("update of a Role to a forbidden rule", RBAC_POLICY, changed)
        _check_case(kube, case, "replace")
    finally:
        kube.run("--namespace", NAMESPACE, "delete", "role", PROBE, "--wait=false")


def _check_label(kube: pt.Kube) -> None:
    """A pod that exists may not get the label of the load, also not with its image."""
    item = pod(LOAD_IMAGE)
    # It needs to exist and not to run.
    item["spec"]["containers"][0]["imagePullPolicy"] = "Never"
    kube.run(*pt.APPLY, "-f", "-", input_text=json.dumps(item))
    space = ("--namespace", NAMESPACE)
    try:
        for name, key, policy in (
            ("another label on a running Pod", PROBE, ""),
            ("the label of the load on a running Pod", tpt.LOAD_LABEL, IMAGE_POLICY),
        ):
            argv = [*space, "label", "--dry-run=server", "pod", PROBE, f"{key}=true"]
            _check_answer(Case(name, policy, item), *_send(kube, argv, None))
    finally:
        kube.run(*space, "delete", "pod", PROBE, "--wait=true")


def _check_debug(kube: pt.Kube) -> None:
    """A debug container brings a new image into a running pod (kubectl debug)."""
    item = pod(OWN_IMAGE)
    item["spec"]["containers"][0]["imagePullPolicy"] = "Never"
    kube.run(*pt.APPLY, "-f", "-", input_text=json.dumps(item))
    space = ("--namespace", NAMESPACE)
    path = f"/api/v1/namespaces/{NAMESPACE}/pods/{PROBE}/ephemeralcontainers"
    try:
        live = kube.json(*space, "get", "pod", PROBE)
        # Without it the update cannot clash with the kubelet, which writes the status.
        live["metadata"].pop("resourceVersion", None)
        for name, image, policy in (
            ("a debug container with the image of the service", OWN_IMAGE, ""),
            ("a debug container with a foreign image", FOREIGN_IMAGE, IMAGE_POLICY),
        ):
            debug = {**item["spec"]["containers"][0], "name": "debug", "image": image}
            debug.pop("resources", None)
            live["spec"]["ephemeralContainers"] = [debug]
            # kubectl has no other command that sends this as a dry run.
            argv = ["replace", "--raw", f"{path}?dryRun=All", "-f", "-"]
            _check_answer(
                Case(name, policy, item), *_send(kube, argv, json.dumps(live))
            )
    finally:
        kube.run(*space, "delete", "pod", PROBE, "--wait=true")


def _check_delete(kube: pt.Kube) -> None:
    """What Argo CD must keep is deleted only after an approval (S36.27)."""
    kube.run("create", "namespace", KEPT_NAMESPACE)
    annotate = ("annotate", "--overwrite", "namespace", KEPT_NAMESPACE)
    try:
        for name, annotation, policy in (
            ("the deletion of a kept Namespace", KEEP, STATEFUL_POLICY),
            ("its deletion after an approval", APPROVED, ""),
        ):
            kube.run(*annotate, annotation)
            argv = ["delete", "--dry-run=server", "namespace", KEPT_NAMESPACE]
            _check_answer(Case(name, policy, {}), *_send(kube, argv, None))
    finally:
        kube.run(*annotate, APPROVED)
        kube.run("delete", "namespace", KEPT_NAMESPACE)


@contextmanager
def _lent_namespace(kube: pt.Kube, name: str, *labels: str) -> Iterator[None]:
    """Create a namespace for the cases, unless the cluster has it already."""
    if name in _existing_namespaces(kube):
        yield
        return
    kube.run("create", "namespace", name)
    try:
        if labels:
            kube.run("label", "namespace", name, *labels)
        yield
    finally:
        kube.run("delete", "namespace", name)


def run_e2e(kube: pt.Kube) -> list[str]:
    """Try every case, then review the objects that the platform itself created."""
    # The add-on of the holding page can be off in the cluster.
    with _lent_namespace(kube, HOLDING_NAMESPACE):
        with _lent_namespace(kube, DATA_NAMESPACE, SERVICE_LABEL):
            _wait_active(kube)
            for case in cases():
                _check_case(kube, case)
        _check_update(kube)
        _check_label(kube)
        _check_debug(kube)
        _check_delete(kube)
        return review(kube)


# ------------------------------------------------------------------------- CLI


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Admission policies (S6.4, S6.5).")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("review", "e2e"):
        command = commands.add_parser(name)
        command.add_argument("--kubectl", default="kubectl")
        command.add_argument("--kubeconfig", required=True)
        command.add_argument("--timeout", type=int, default=60)
    return parser


def main(argv: Sequence[str] | None = None, deps: Deps | None = None) -> int:
    """Exit 0 when nothing breaks a policy, 1 when something does, 3 on a tool error."""
    args = _build_parser().parse_args(argv)
    deps = deps or Deps()
    kube = pt.Kube(
        args.kubectl,
        args.kubeconfig,
        deps.runner,
        args.timeout,
        deps.sleep,
        deps.monotonic,
    )
    try:
        found = review(kube) if args.command == "review" else run_e2e(kube)
    except pt.E2EError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except pt.ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    for line in found:
        print(f"violation: {line}", file=sys.stderr)
    if not found:
        print("admission: no object breaks a policy", flush=True)
    return 1 if found else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
