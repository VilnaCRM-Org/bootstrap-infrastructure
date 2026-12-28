"""Service discovery: the ApplicationSets of the services and their rules (S8.1).

One Application ``<service>-<env>`` per tenant of the catalog whose ``deploy.<env>``
is true and whose repository holds a release record. The catalog is the allow-list;
the service repository decides nothing but the released version. A tenant with
``kafka: true`` gets a second one, ``<service>-kafka`` or ``<service>-test-kafka``, from
the set ``services-kafka``: the same chart in the namespace of Kafka (S5.3).
``platform_tenancy.py check`` runs TN015 (the ApplicationSets) and TN016 (the deploy
switch); its e2e runs ``discovery_case`` on a disposable cluster.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

import platform_tree as pt

APPSETS = (pt.SERVICES_APPSET_NAME, pt.SERVICES_KAFKA_APPSET_NAME)
APPSET_FILE = f"{pt.APPSETS_DIR}/{pt.SERVICES_APPSET_NAME}.yaml"
# A service, its namespace and its repository have one name. Only the gateway differs:
# the plan, vilna-service and the network rules call its namespace `api-gateway`.
GATEWAY_NAME = "api-gateway"
GATEWAY_REPOSITORY = "api-gateway-service"
# toString: the text "false" of a parameter would count as true.
REPOSITORY = (
    '{{ .tenant.name }}{{ if eq (toString .tenant.gateway) "true" }}-service{{ end }}'
)
SERVICE_REPO = f"https://github.com/VilnaCRM-Org/{REPOSITORY}.git"
RELEASE_FILE = "deploy/chart/release.yaml"
CHART_REPO = f"oci://ghcr.io/vilnacrm-org/charts/{REPOSITORY}"
IMAGE_REPO = f"ghcr.io/vilnacrm-org/{REPOSITORY}"
NAMESPACE = '{{ .tenant.name }}{{ if ne .values.env "prod" }}-test{{ end }}'
# Argo CD does not validate release.yaml, so the template does. Only 64 hex characters
# get through; anything else leaves the bare prefix, which no registry and no chart
# accepts. The error then stays in the Application of that service, while a failing
# template function would stop the whole ApplicationSet.
# Without this check a digest could add Helm values: Argo CD v3.6.3 passes parameters
# with --set and escapes no comma that follows a backslash (cleanSetParameters in
# util/helm/cmd.go), so two backslashes and a comma end the value.
PINNED = (
    'sha256:{{ .%s.digest | toString | trimPrefix "sha256:" '
    '| regexFind "^[0-9a-f]{64}$" }}'
)
CHART_VERSION = '{{ .chart.version | toString | regexFind "^[0-9A-Za-z.-]{1,80}$" }}'
SOURCE_SHA = '{{ index . "source-sha" | toString | regexFind "^[0-9a-f]{40}$" }}'
# What the Application deploys, from the deployed release record and never from the
# head of a branch (S8.2). The state page of S8.4 shows the same values.
ANNOTATIONS = {
    "vilna.io/source-sha": SOURCE_SHA,
    "vilna.io/artifact-digest": PINNED % "image",
    "vilna.io/chart-version": CHART_VERSION,
}
# A placeholder has none of these keys. A missing key would also stop the set.
RELEASE_KEYS = ("source-sha", "image.digest", "chart.digest", "chart.version")
DEPLOY_ENVS = ("test", "prod")
# Seconds between two looks at the release files; the matrix takes the smallest of its
# generators. With the revision cache of the repo-server (30 s, platform/addons/argocd)
# a rollback is seen after 90 s at most. The Application needs no interval of its own:
# Argo CD compares it at once when its source changes.
REQUEUE = 60
# Admission policies of S6.4 and S6.5 that must be enforced before the first service is
# deployed. The last three have a switch of their own (`images.mode`) next to `mode`.
REQUIRED_POLICIES = (
    "vilna-tenancy-rbac",
    "vilna-tenancy-externalips",
    "vilna-route-secrets",
    "vilna-tenancy-metrics",
    "vilna-tenancy-analysis",
    "vilna-tenancy-images",
    "vilna-tenancy-load-jobs",
    "vilna-tenancy-load-cronjobs",
)

# Argo Rollouts changes the weights of a route during a canary. Argo CD must neither see
# that as drift nor write the weights back when it deploys something else.
# ApplyOutOfSyncOnly does the second part, and not RespectIgnoreDifferences: that option
# copies the live value into the applied object. The rules of an HTTPRoute are an atomic
# list, so Argo CD v3.6.3 would copy the whole list (normalizeTargetResources in
# controller/sync.go), and no change of a path or a header filter would ever arrive.
ROUTE_WEIGHTS = {
    "group": "gateway.networking.k8s.io",
    "kind": "HTTPRoute",
    "jqPathExpressions": [".spec.rules[].backendRefs[].weight"],
}
# Argo Rollouts adds the pod hash to the selector of the stable and canary Service. A
# selector is an atomic map, so with server-side apply Argo CD would see the added key
# as drift and remove it, and both Services would select the pods of both versions.
# Without "group": it is the core group, and Argo CD leaves the empty string out.
SERVICE_SELECTOR = {
    "kind": "Service",
    "jqPathExpressions": ['.spec.selector["rollouts-pod-template-hash"]'],
}
SYNC_OPTIONS = ("ServerSideApply=true", "ApplyOutOfSyncOnly=true")
TEST_SUFFIX = '{{ if ne .values.env "prod" }}-test{{ end }}'
# The policy vilna-kafka-tenant reads the service from this name, and the library chart
# names its objects after the repository.
KAFKA_APPLICATION = f"{REPOSITORY}{TEST_SUFFIX}-kafka"
KAFKA_NAMESPACE = f"kafka{TEST_SUFFIX}"
# FailOnSharedResource: a hook with the name of a foreign object would make Argo CD
# delete that object before it creates the hook. No admission policy sees a deletion.
KAFKA_SYNC_OPTIONS = ("ServerSideApply=true", "FailOnSharedResource=true")
# Needed as well before a service with `kafka: true` is deployed.
KAFKA_POLICY = "vilna-kafka-tenant"
KNOWN_POLICIES = (*REQUIRED_POLICIES, KAFKA_POLICY)

Add = Callable[[str, str, str, str], None]
Render = Callable[[str, Path, Path], str]


def repository(service: str) -> str:
    """Return the name of the repository, the chart and the image of ``service``."""
    return GATEWAY_REPOSITORY if service == GATEWAY_NAME else service


def expected_appset() -> dict[str, Any]:
    """Return the committed ApplicationSet; the overlays fill in the environment."""
    catalog = {
        "git": {
            "repoURL": pt.CANONICAL_REPO,
            "revision": pt.REVISION,
            "files": [{"path": f"{pt.TENANTS_DIR}/*.yaml"}],
            "values": {"env": "ENV", "revision": "ENV"},
        },
        "selector": {
            "matchExpressions": [
                {"key": "tenant.deploy.ENV", "operator": "In", "values": ["true"]}
            ]
        },
    }
    release = {
        "git": {
            "repoURL": SERVICE_REPO,
            "revision": "{{ .values.revision }}",
            "files": [{"path": RELEASE_FILE}],
            "requeueAfterSeconds": REQUEUE,
        },
        "selector": {
            "matchExpressions": [
                {"key": key, "operator": "Exists"} for key in RELEASE_KEYS
            ]
        },
    }
    parameters = [
        {"name": "vilna-service.image.repository", "value": IMAGE_REPO},
        {"name": "vilna-service.image.digest", "value": PINNED % "image"},
    ]
    source = {
        "repoURL": CHART_REPO,
        "targetRevision": PINNED % "chart",
        "path": ".",
        "helm": {
            "releaseName": "{{ .tenant.name }}",
            "valueFiles": ["values.yaml", "values-{{ .values.env }}.yaml"],
            "parameters": parameters,
        },
    }
    return {
        "apiVersion": f"{pt.ARGOPROJ}/v1alpha1",
        "kind": "ApplicationSet",
        "metadata": {
            "name": pt.SERVICES_APPSET_NAME,
            "namespace": pt.ARGOCD_NAMESPACE,
        },
        "spec": {
            "goTemplate": True,
            "goTemplateOptions": ["missingkey=error"],
            "generators": [{"matrix": {"generators": [catalog, release]}}],
            "syncPolicy": {
                "applicationsSync": "create-update",
                "preserveResourcesOnDeletion": True,
            },
            "template": {
                "metadata": {
                    "name": "{{ .tenant.name }}-{{ .values.env }}",
                    "namespace": pt.ARGOCD_NAMESPACE,
                    "annotations": ANNOTATIONS,
                },
                "spec": {
                    "project": NAMESPACE,
                    "source": source,
                    "destination": {"server": pt.IN_CLUSTER, "namespace": NAMESPACE},
                    "ignoreDifferences": [ROUTE_WEIGHTS, SERVICE_SELECTOR],
                    "syncPolicy": {
                        "automated": {"prune": True, "selfHeal": True},
                        "syncOptions": list(SYNC_OPTIONS),
                    },
                },
            },
        },
    }


# ---------------------------------------------------------------------- rules


def expected_kafka_appset() -> dict[str, Any]:
    """Return ``services-kafka``: the same releases in the namespace of Kafka."""
    doc = expected_appset()
    doc["metadata"]["name"] = pt.SERVICES_KAFKA_APPSET_NAME
    catalog = doc["spec"]["generators"][0]["matrix"]["generators"][0]
    catalog["selector"]["matchExpressions"].append(
        {"key": "tenant.kafka", "operator": "In", "values": ["true"]}
    )
    template = doc["spec"]["template"]
    template["metadata"]["name"] = KAFKA_APPLICATION
    spec = template["spec"]
    spec["project"] = f"{NAMESPACE}-kafka"
    spec["destination"]["namespace"] = KAFKA_NAMESPACE
    # Nothing of a canary is rendered there.
    del spec["ignoreDifferences"]
    spec["syncPolicy"]["syncOptions"] = list(KAFKA_SYNC_OPTIONS)
    return doc


def check_appset(documents: Sequence[tuple[str, Mapping[str, Any]]], add: Add) -> None:
    """TN015: both ApplicationSets of the services equal the expected ones."""
    _check_one(documents, add, pt.SERVICES_APPSET_NAME, expected_appset())
    _check_one(documents, add, pt.SERVICES_KAFKA_APPSET_NAME, expected_kafka_appset())


def _check_one(
    documents: Sequence[tuple[str, Mapping[str, Any]]],
    add: Add,
    name: str,
    expected: Mapping[str, Any],
) -> None:
    wanted = f"{pt.APPSETS_DIR}/{name}.yaml"
    found = [
        (file, doc)
        for file, doc in documents
        if pt._dig(doc, "metadata", "name") == name
    ]
    if [file for file, _doc in found] != [wanted]:
        message = f"ApplicationSet {name} must exist once, in {wanted}"
        add("TN015", pt.APPSETS_DIR, name, message)
    elif found[0][1] != expected:
        message = "differs from the one that scripts/platform_services.py expects"
        add("TN015", wanted, "", message)


def deploy_problems(tenant: Mapping[str, Any]) -> list[tuple[str, str]]:
    """TN001: the optional switch ``deploy`` has one boolean per environment."""
    if "deploy" not in tenant:
        return []
    deploy = tenant["deploy"]
    if not (
        isinstance(deploy, dict)
        and set(deploy) == set(DEPLOY_ENVS)
        and all(isinstance(value, bool) for value in deploy.values())
    ):
        return [("tenant.deploy", "must have exactly the booleans test and prod")]
    if deploy["prod"] and not deploy["test"]:
        return [("tenant.deploy.prod", "needs deploy.test: prod gets what test ran")]
    return []


def _enforced(docs: Sequence[Any]) -> set[str]:
    """Return the policies of a render that are bound with Deny and fail closed."""
    closed = {
        pt._dig(doc, "metadata", "name")
        for doc in docs
        if pt._dig(doc, "kind") == "ValidatingAdmissionPolicy"
        and pt._dig(doc, "spec", "failurePolicy") in (None, "Fail")
    }
    bound = {
        pt._dig(doc, "spec", "policyName")
        for doc in docs
        if pt._dig(doc, "kind") == "ValidatingAdmissionPolicyBinding"
        and "Deny" in (pt._dig(doc, "spec", "validationActions") or [])
    }
    return closed & bound


def _policy_addons(root: Path) -> Iterator[Path]:
    """Yield the add-on charts whose templates name a required policy."""
    base = root / pt.ADDONS_DIR
    for chart in sorted(base.iterdir()) if base.is_dir() else []:
        texts = [
            path.read_text(encoding="utf-8", errors="replace")
            for path in sorted((chart / "templates").rglob("*"))
            if path.is_file()
        ]
        if any(name in text for text in texts for name in REQUIRED_POLICIES):
            yield chart


def enforced_policies(root: Path, env: str, render: Render) -> set[str]:
    """Return the known policies that the add-ons enforce in ``env``."""
    found: set[str] = set()
    for chart in _policy_addons(root):
        text = render(chart.name, chart, chart / f"values-{env}.yaml")
        found |= _enforced(list(pt._yaml().safe_load_all(text)))
    return found & set(KNOWN_POLICIES)


def check_deploy(
    root: Path,
    tenants: Sequence[tuple[str, Mapping[str, Any]]],
    render: Render,
    add: Add,
) -> None:
    """TN016: a service may be deployed only where its policies are enforced."""
    for env in DEPLOY_ENVS:
        users = [
            (file, data)
            for file, data in tenants
            if pt._dig(data, "deploy", env) is True
        ]
        enforced = enforced_policies(root, env, render) if users else set()
        for file, data in users:
            needed = KNOWN_POLICIES if data.get("kafka") else REQUIRED_POLICIES
            missing = sorted(set(needed) - enforced)
            if not missing:
                continue
            message = (
                f"needs the admission policies {missing} with Deny in {env}"
                " (docs/admission-policies.md)"
            )
            add("TN016", file, f"tenant.deploy.{env}", message)


# ------------------------------------------------------------------------ e2e

FIXTURES = "fixtures/tenancy/services"
FIXTURE_SET = "fixture-services"
FIXTURE_PREFIX = "svc-"
# Project ``svc-b`` is missing on purpose, so ``svc-b-prod`` must be rejected.
FIXTURE_PROJECTS = ("svc-a-test", "svc-b-test", "svc-e-test")
FIXTURE_APPS = FIXTURE_PROJECTS
REJECTED = "application references project svc-b which does not exist"


class Session(Protocol):
    """The parts of the tenancy e2e session that the case uses."""

    args: Any
    deps: Any
    kube: Any


def fixture_objects(url: str) -> list[dict[str, Any]]:
    """Return one ApplicationSet per environment over the fixture catalog.

    Only the names and the places of the inputs differ from the committed object, so
    the generators, selectors and the template are the ones that run in the clusters.
    """
    found = []
    for env in DEPLOY_ENVS:
        doc = expected_appset()
        doc["metadata"]["name"] = f"{FIXTURE_SET}-{env}"
        catalog, release = doc["spec"]["generators"][0]["matrix"]["generators"]
        for op in pt.services_overlay_ops(env):
            assert op["op"] == "replace"  # nosec B101
            pt.replace_at(doc, op["path"], op["value"])
        catalog["git"]["repoURL"] = release["git"]["repoURL"] = url
        # The snapshot repository has only main.
        catalog["git"]["values"] = {"env": env, "revision": pt.REVISION}
        catalog["git"]["files"] = [{"path": f"{FIXTURES}/tenants/*.yaml"}]
        path = f"{FIXTURES}/releases/{{{{ .tenant.name }}}}/release.yaml"
        release["git"]["files"] = [{"path": path}]
        found.append(doc)
    return found


def fixture_project(name: str) -> dict[str, Any]:
    """Return a project that admits the fixture chart and nothing in the cluster."""
    return {
        "apiVersion": f"{pt.ARGOPROJ}/v1alpha1",
        "kind": "AppProject",
        "metadata": {"name": name, "namespace": pt.ARGOCD_NAMESPACE},
        "spec": {
            "sourceRepos": [f"oci://ghcr.io/vilnacrm-org/charts/{name[:5]}"],
            "destinations": [{"server": pt.IN_CLUSTER, "namespace": name}],
        },
    }


def pinned(digest: Any) -> str:
    """Return what ``PINNED`` makes of a value from a release record."""
    found = re.fullmatch("[0-9a-f]{64}", str(digest).removeprefix("sha256:"))
    return f"sha256:{found[0] if found else ''}"


def expected_annotations(record: Mapping[str, Any]) -> dict[str, str]:
    """Return the annotations that the template makes of a release record."""
    sha = re.fullmatch("[0-9a-f]{40}", str(record["source-sha"]))
    version = re.fullmatch("[0-9A-Za-z.-]{1,80}", str(record["chart"]["version"]))
    return {
        "vilna.io/source-sha": sha[0] if sha else "",
        "vilna.io/artifact-digest": pinned(record["image"]["digest"]),
        "vilna.io/chart-version": version[0] if version else "",
    }


def expected_source(service: str, env: str, record: Mapping[str, Any]) -> Any:
    """Return the source of one generated fixture Application."""
    return {
        "repoURL": f"oci://ghcr.io/vilnacrm-org/charts/{service}",
        "targetRevision": pinned(record["chart"]["digest"]),
        "path": ".",
        "helm": {
            "releaseName": service,
            "valueFiles": ["values.yaml", f"values-{env}.yaml"],
            "parameters": [
                {
                    "name": "vilna-service.image.repository",
                    "value": f"ghcr.io/vilnacrm-org/{service}",
                },
                {
                    "name": "vilna-service.image.digest",
                    "value": pinned(record["image"]["digest"]),
                },
            ],
        },
    }


def _set_errors(session: Session) -> str:
    """Return the error condition of the prod fixture set, or ``""``."""
    doc = session.kube.json(
        "--namespace",
        pt.ARGOCD_NAMESPACE,
        "get",
        "applicationsets.argoproj.io",
        f"{FIXTURE_SET}-prod",
    )
    return "; ".join(
        str(item.get("message"))
        for item in pt._dig(doc, "status", "conditions") or []
        if item.get("type") == "ErrorOccurred" and item.get("status") == "True"
    )


def _discovered(session: Session) -> dict[str, Any]:
    apps = pt._applications(session.kube)
    return {k: v for k, v in apps.items() if k.startswith(FIXTURE_PREFIX)}


def _wait(session: Session) -> dict[str, Any]:
    deadline = session.deps.monotonic() + session.args.timeout
    while True:
        apps, errors = _discovered(session), _set_errors(session)
        if sorted(apps) == sorted(FIXTURE_APPS) and REJECTED in errors:
            return apps
        if session.deps.monotonic() >= deadline:
            raise pt.E2EError(
                f"service discovery: expected {sorted(FIXTURE_APPS)} and the rejection "
                f"of svc-b-prod, got {sorted(apps)} and {errors or 'no error'}"
            )
        session.deps.sleep(pt.POLL_SECONDS)


def _check_discovered(name: str, app: Any, record: Mapping[str, Any]) -> None:
    source = expected_source(name.removesuffix("-test"), "test", record)
    want: dict[str, Any] = {
        "project": name,
        "source": source,
        "destination": {"server": pt.IN_CLUSTER, "namespace": name},
        "ignoreDifferences": [ROUTE_WEIGHTS, SERVICE_SELECTOR],
    }
    got = {key: pt._dig(app, "spec", key) for key in want}
    want["annotations"] = expected_annotations(record)
    live = pt._dig(app, "metadata", "annotations") or {}
    got["annotations"] = {key: live.get(key) for key in ANNOTATIONS}
    if got != want:
        raise pt.E2EError(f"{name}: expected {want}, got {got}")
    print(f"e2e: {name} discovered at {source['targetRevision']}")


def discovery_case(session: Session, records: Mapping[str, Any]) -> None:
    """The fixture catalog gives exactly the expected Applications.

    ``svc-a`` deploys to test only, ``svc-b`` to both, ``svc-c`` has a placeholder
    release, ``svc-d`` has no switch and ``svc-e`` has hostile values. No fixture
    chart exists, so nothing is ever deployed; the case checks what the ApplicationSet
    asks Argo CD to deploy.
    """
    objects = [fixture_project(name) for name in FIXTURE_PROJECTS]
    objects += fixture_objects(session.args.url)
    text = json.dumps({"apiVersion": "v1", "kind": "List", "items": objects})
    try:
        session.kube.run(*pt.APPLY, "-f", "-", input_text=text)
        for name, app in _wait(session).items():
            _check_discovered(name, app, records[name.removesuffix("-test")])
        print("e2e: svc-b-prod rejected without its AppProject", flush=True)
    finally:
        cleanup(session)


def cleanup(session: Session) -> None:
    """Remove the fixture sets first, so that they create nothing again."""
    prefix = ["--namespace", pt.ARGOCD_NAMESPACE, "delete"]
    options = ["--ignore-not-found", "--timeout=60s"]
    for kind, names in (
        ("applicationsets.argoproj.io", [f"{FIXTURE_SET}-{e}" for e in DEPLOY_ENVS]),
        ("applications.argoproj.io", list(FIXTURE_APPS)),
        ("appprojects.argoproj.io", list(FIXTURE_PROJECTS)),
    ):
        session.kube.run(*prefix, kind, *names, *options)
