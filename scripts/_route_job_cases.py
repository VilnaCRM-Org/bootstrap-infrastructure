"""The cases of the route registration for ``platform_admission.py e2e`` (S7.7).

On the disposable clusters the list of client images has one entry, so that
``vilna-tenancy-route-jobs`` exists there. In test and prod the list is empty, and
``vilna-tenancy-load-jobs`` refuses the Job.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import platform_tree as pt

# The Job that the library chart renders; a unit test keeps the two equal.
ROUTE_JOB = Path(__file__).parents[1] / "tests/fixtures/platform/admission"
ROUTE_JOB /= "route-job.yaml"
ROUTE_POLICY = "vilna-tenancy-route-jobs"
COMPONENT = "app.kubernetes.io/component"
# The most that the library chart allows for activeDeadlineSeconds.
MAX_ROUTE_SECONDS = 1800

Named = tuple[str, dict[str, Any]]


def route_job(
    container: Mapping[str, Any] | None = None,
    labels: Mapping[str, str] | None = None,
    spec: Mapping[str, Any] | None = None,
    **changes: Any,
) -> dict[str, Any]:
    """Return the Job with changes of its container, labels, spec and pod."""
    job: dict[str, Any] = copy.deepcopy(pt._load_yaml_file(ROUTE_JOB))
    template = job["spec"]["template"]
    template["metadata"]["labels"].update(labels or {})
    template["spec"]["containers"][0].update(container or {})
    template["spec"].update(changes)
    job["spec"].update(spec or {})
    return job


def _pod() -> dict[str, Any]:
    pod: dict[str, Any] = route_job()["spec"]["template"]["spec"]
    return pod


def route_pod(**changes: Any) -> dict[str, Any]:
    """Return the pod of the Job, as the Job controller creates it.

    The ServiceAccount of the service does not exist in every phase of the e2e.
    """
    job = route_job(**changes)
    template = job["spec"]["template"]
    meta = {**job["metadata"], "labels": template["metadata"]["labels"]}
    del template["spec"]["serviceAccountName"]
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": meta,
        "spec": template["spec"],
    }


def admitted() -> Iterator[Named]:
    """Yield the Jobs that Argo Rollouts may create."""
    yield "the route registration", route_job()
    run = {"analysisrun.argoproj.io/uid": "admission-probe"}
    yield "the route registration with the label of its run", route_job(labels=run)
    longest = {"activeDeadlineSeconds": MAX_ROUTE_SECONDS}
    yield "the longest route registration", route_job(spec=longest)


def prod_job(**changes: Any) -> dict[str, Any]:
    """Return the Job in the namespace of prod."""
    job = route_job(**{"priorityClassName": "vilna-prod", **changes})
    job["metadata"]["namespace"] = "website"
    for item in job["spec"]["template"]["spec"]["containers"][0]["env"]:
        item["value"] = item["value"].replace("api-gateway-test", "api-gateway")
    return job


def prod_refused() -> Iterator[Named]:
    """Yield the Jobs that belong to test."""
    yield "the priority of test", prod_job(priorityClassName="vilna-test")
    job = prod_job()
    env = route_job()["spec"]["template"]["spec"]["containers"][0]["env"]
    job["spec"]["template"]["spec"]["containers"][0]["env"] = env
    yield "the gateway of test", job


def _containers(own_image: str) -> Iterator[Named]:
    base = _pod()["containers"][0]
    run = {"exec": {"command": ["sh"]}}
    for what, change in (
        ("the image of the service", {"image": own_image}),
        ("another digest", {"image": base["image"][:-1] + "c"}),
        ("another command", {"command": ["sh"]}),
        ("arguments", {"args": ["-c", "id"]}),
        ("a hook", {"lifecycle": {"postStart": run}}),
        ("a liveness probe", {"livenessProbe": run}),
        ("a readiness probe", {"readinessProbe": run}),
        ("a startup probe", {"startupProbe": run}),
        (
            "a mount over a program",
            {"volumeMounts": [{"name": "routes", "mountPath": "/usr/bin"}]},
        ),
    ):
        yield what, route_job(change)
    yield "no command", route_job({"command": None})
    second = {**base, "name": "second"}
    yield "a second container", route_job(containers=[base, second])
    yield "an init container", route_job(initContainers=[{**base, "name": "init"}])


def _volumes() -> Iterator[Named]:
    def token(**changes: Any) -> dict[str, Any]:
        source = {"path": "token", "audience": "api-gateway", "expirationSeconds": 600}
        merged = {k: v for k, v in {**source, **changes}.items() if v is not None}
        return {"projected": {"sources": [{"serviceAccountToken": merged}]}}

    secret = {"secret": {"name": "admission-probe"}}
    for what, source in (
        ("a Secret volume", {"secret": {"secretName": "admission-probe"}}),
        ("a projected Secret", {"projected": {"sources": [secret]}}),
        ("a token for the cluster", token(audience=None)),
        ("a token for another audience", token(audience="vault")),
        ("a token for an hour", token(expirationSeconds=3600)),
        ("another ConfigMap", {"configMap": {"name": "kube-root-ca.crt"}}),
        ("a hostPath", {"hostPath": {"path": "/etc"}}),
    ):
        yield what, route_job(volumes=[*_pod()["volumes"], {"name": "extra", **source}])


def _environments() -> Iterator[Named]:
    env = {item["name"]: item["value"] for item in _pod()["containers"][0]["env"]}
    url = "ROUTE_GATEWAY_URL"

    def changed(**values: str) -> dict[str, Any]:
        items = {**env, **values}.items()
        return {"env": [{"name": name, "value": value} for name, value in items]}

    ref = {"name": "admission-probe"}
    key = {"name": url, "valueFrom": {"secretKeyRef": {**ref, "key": "a"}}}
    for what, change in (
        ("the name of another service", changed(ROUTE_SERVICE="crm")),
        ("another file", changed(ROUTE_FILE="/tmp/routes.json")),  # nosec B108
        ("another token", changed(ROUTE_TOKEN_FILE="/tmp/token")),  # nosec B106 B108
        ("an unknown variable", changed(HTTP_PROXY="http://example.invalid")),
        ("the gateway of prod", changed(**{url: env[url].replace("-test", "")})),
        ("an address outside", changed(**{url: "http://example.invalid:8081"})),
        ("another port", changed(**{url: env[url].replace("8081", "8080")})),
        ("a variable from a Secret", {"env": [key]}),
        ("every variable of a Secret", {"envFrom": [{"secretRef": ref}]}),
    ):
        yield what, route_job(change)


def _pods() -> Iterator[Named]:
    """The other fields of the pod, its labels and the bounds of the Job."""
    unlabelled = route_job()
    del unlabelled["spec"]["template"]["metadata"]["labels"][
        "vilna.io/egress-gateway-control"
    ]
    exists = {"matchExpressions": [{"key": "node", "operator": "Exists"}]}
    node = {
        "requiredDuringSchedulingIgnoredDuringExecution": {
            "nodeSelectorTerms": [exists]
        }
    }
    alias = {"ip": "192.0.2.1", "hostnames": ["example.invalid"]}
    resolver = {"nameservers": ["192.0.2.1"]}
    renamed = {"app.kubernetes.io/name": "website"}
    for what, item in (
        ("a mounted token", route_job(automountServiceAccountToken=True)),
        ("the default account", route_job(serviceAccountName="default")),
        ("a pull Secret", route_job(imagePullSecrets=[{"name": "admission-probe"}])),
        ("a toleration", route_job(tolerations=[{"operator": "Exists"}])),
        ("a node selector", route_job(nodeSelector={"kubernetes.io/os": "linux"})),
        ("the name of a node", route_job(nodeName="node")),
        ("an affinity", route_job(affinity={"nodeAffinity": node})),
        ("a host alias", route_job(hostAliases=[alias])),
        ("another resolver", route_job(dnsPolicy="None", dnsConfig=resolver)),
        ("a search domain", route_job(dnsConfig={"searches": ["example.invalid"]})),
        ("the resolver of the node", route_job(dnsPolicy="Default")),
        ("a runtime class", route_job(runtimeClassName="crun")),
        ("the priority of prod", route_job(priorityClassName="vilna-prod")),
        ("no priority class", route_job(priorityClassName=None)),
        ("the name of the service on its pods", route_job(labels=renamed)),
        ("an unknown label on its pods", route_job(labels={"app": "probe"})),
        ("external egress", route_job(labels={"vilna.io/egress": "external"})),
        ("no label of the gateway", unlabelled),
        ("two pods at once", route_job(spec={"parallelism": 2})),
        ("two pods in a row", route_job(spec={"completions": 2})),
        ("many retries", route_job(spec={"backoffLimit": 3})),
        (
            "a longer deadline",
            route_job(spec={"activeDeadlineSeconds": MAX_ROUTE_SECONDS + 1}),
        ),
        ("no deadline", route_job(spec={"activeDeadlineSeconds": None})),
    ):
        yield what, item


def refused(own_image: str) -> Iterator[Named]:
    """Yield the near misses that the policy refuses."""
    yield from _containers(own_image)
    yield from _volumes()
    yield from _environments()
    yield from _pods()
