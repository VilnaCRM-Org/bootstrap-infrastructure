#!/usr/bin/env python3
"""Prove the metrics-gated canary of the website on a disposable cluster (S9.9).

``platform_tree.py e2e --canary`` runs ``e2e`` in a child process after the bootstrap.
Everything goes through Argo CD from the served repository: the edge with the entry
point of the synthetic load, the metrics of Traefik and of Argo Rollouts, and the
render of the library chart as the service ``website`` in ``website-test``. The render
gets only ``runAsUser`` and ``args`` on top, because the stand-in web server is the
pinned Traefik image. A good release answers 200 and a bad one 502, both are ready.

1. A good release is promoted by the measured load. The weights survive the sync of
   another object, and the recorded series carry the namespace that the analysis
   asks for.
2. A bad release is aborted by the metrics; the visitors stay on the stable one.
3. Without the metrics of Traefik the canary pauses and is never promoted. The alert
   for a waiting canary starts, and a person promotes the bad release.
4. The aborted release is applied again and must be measured again.
5. The commit that restores the good release brings it to all requests at once, with
   ``fastRollbackMinutes`` above 0.
6. A release that was left without an abort must be measured again as well, after
   another one was promoted. In between, a changed path, header and host of the
   route arrive during and after a canary.
7. With ``fastRollbackMinutes`` at 0, as the website has it, the old release comes back
   as a full, measured canary.

Cases 1, 2 and 7 have the values of the website, the others a fast rollback. The run
prints the seconds from the commit to the end of each case.

The Application has the ``ignoreDifferences`` and the ``syncPolicy`` of the
ApplicationSet ``services``, so these cases prove them, too.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import platform_chart_smoke as cs
import platform_edge as pe
import platform_library_chart as plc
import platform_rollouts_smoke as rs
import platform_services as ps
import platform_tenancy as tpt
import platform_tree as pt
import yaml

NAME = "website"
NAMESPACE = "website-test"
ROUTES = (NAME, f"{NAME}-synthetic")
APP = "canary-e2e"
MANIFESTS = "canary-e2e"
PROJECT_SOURCE = f"{pt.PROJECTS_DIR}/website-test.yaml"
HOST = "vilnacrmtest.com"
MOVED = "/moved"
NOTE = "canary-e2e"
TEMPLATES = ("error-rate", "latency-p95", "restarts")
OBSERVABILITY = pt.OBSERVABILITY_ADDON
ROLLOUTS_TARGET = {"namespace": "argo-rollouts", "ports": [8090]}
EDGE_TARGET = {"namespace": pe.ADDON, "ports": [pe.METRICS_PORT]}
LOAD_HOST = f"{pe.LOAD_SERVICE}.{pe.ADDON}.svc.cluster.local"
WEB_HOST = f"{NAME}.{NAMESPACE}.svc.cluster.local"
LOAD_POD, WEB_POD = "load-probe", "web-probe"
FAST_ROLLBACK_MINUTES = 30
# The analysis takes 10 minutes; a failure shows after 5.
VERDICT_SECONDS = 16 * 60
HALF, ALL = (50, 50), (100, 0)
HASH = "rollouts-pod-template-hash"
CHECKSUM = "checksum/config"
RATES = (
    "service:http_requests:rate5m",
    "service:http_error_ratio:rate5m",
    "service:http_server_request_duration_seconds:p95_5m",
)
TRAEFIK_UP = 'up{job="traefik-metrics"}'
# Six minutes measured without a gap, and no error of the load in them. Without the
# count of the samples, a store without data yet would look like one without errors.
NO_ERRORS = (
    "(sum(increase(traefik_service_requests_total{exported_service=~"
    f'"httproute-{NAMESPACE}-{NAME}-synthetic-.*",code=~"5.."}}[6m])) == 0)'
    f" and on() (count_over_time({TRAEFIK_UP}[6m]) >= 11)"
)
STATIC_CONFIG = {
    "global": {"checkNewVersion": False, "sendAnonymousUsage": False},
    "entryPoints": {"web": {"address": ":8080"}},
    "ping": {"manualRouting": True},
    "providers": {"file": {"filename": "/config/dynamic.yml", "watch": False}},
}
# (pod, its namespace, target, reachable)
PROBES = (
    (LOAD_POD, NAMESPACE, f"{LOAD_HOST} {pe.LOAD_PORT}", True),
    (WEB_POD, NAMESPACE, f"{WEB_HOST} 8080", True),
    (LOAD_POD, NAMESPACE, f"{pe.EDGE_HOST} 80", False),
    (LOAD_POD, NAMESPACE, f"{WEB_HOST} 8080", False),
    (LOAD_POD, NAMESPACE, "kubernetes.default.svc.cluster.local 443", False),
    (WEB_POD, NAMESPACE, f"{LOAD_HOST} {pe.LOAD_PORT}", False),
    ("connector", pe.CONNECTOR_NAMESPACE, f"{LOAD_HOST} {pe.LOAD_PORT}", False),
)


@dataclass(frozen=True)
class Release:
    """One release of the stand-in website; a bad one answers 502.

    ``moved`` changes its route only: another rule with a header, and one host less.
    ``fast_rollback`` is ``canary.fastRollbackMinutes``.
    """

    name: str
    good: bool
    moved: bool = False
    fast_rollback: int = 0


V1 = Release("v1", True)
V2 = Release("v2", True)
V3 = Release("v3-bad", False)
V4 = Release("v4-bad", False, fast_rollback=FAST_ROLLBACK_MINUTES)
V5 = Release("v5-bad", False, fast_rollback=FAST_ROLLBACK_MINUTES)
V6 = Release("v6", True, fast_rollback=FAST_ROLLBACK_MINUTES)
V2_FAST = replace(V2, fast_rollback=FAST_ROLLBACK_MINUTES)
V3_FAST = replace(V3, fast_rollback=FAST_ROLLBACK_MINUTES)


@dataclass(frozen=True)
class Run:
    """The cluster session, the helm binary and the image of the web server."""

    session: pe.Session
    helm: str
    web_image: str

    @property
    def kube(self) -> pt.Kube:
        """kubectl of the session."""
        return self.session.kube


def _note(line: str) -> None:
    print(f"canary: {line}", flush=True)


def _dig(node: Any, *keys: str) -> Any:
    return pt._dig(node, *keys)


# --------------------------------------------------------------- the release


def _dynamic_config(release: Release) -> dict[str, Any]:
    dead = {"loadBalancer": {"servers": [{"url": "http://127.0.0.1:9"}]}}
    header = {"headers": {"customResponseHeaders": {"X-Release": release.name}}}
    site = {
        "rule": "PathPrefix(`/`)",
        "service": "ping@internal" if release.good else "dead",
        "middlewares": ["release"],
    }
    health = {"rule": "PathPrefix(`/healthz`)", "service": "ping@internal"}
    return {
        "http": {
            "middlewares": {"release": header},
            "routers": {"health": health, "site": site},
            "services": {"dead": dead},
        }
    }


def chart_values(image: str, release: Release) -> dict[str, Any]:
    """The values of the website for test, with the stand-in image."""
    repository, _, digest = image.partition("@")
    hosts = [HOST] if release.moved else [HOST, f"www.{HOST}"]
    rules: list[dict[str, Any]] = [{"port": "http"}]
    if release.moved:
        path = {"path": {"type": "PathPrefix", "value": MOVED}}
        header = {"set": [{"name": "X-Moved", "value": "yes"}]}
        rules.append({"port": "http", "matches": [path], "responseHeaders": header})
    judge = {"templates": [{"templateName": name} for name in TEMPLATES]}
    config = {
        "STATIC_YML": yaml.safe_dump(STATIC_CONFIG, sort_keys=False),
        "DYNAMIC_YML": yaml.safe_dump(_dynamic_config(release), sort_keys=False),
    }
    mounts = [
        {"key": "STATIC_YML", "mountPath": "/config/traefik.yml"},
        {"key": "DYNAMIC_YML", "mountPath": "/config/dynamic.yml"},
    ]
    values = {
        "name": NAME,
        "image": {"repository": repository, "digest": digest},
        "replicas": 1,
        "priorityClassName": tpt.TEST_PRIORITY,
        "metrics": {"enabled": False},
        "resources": {
            "requests": {"cpu": "20m", "memory": "48Mi"},
            "limits": {"memory": "128Mi"},
        },
        "config": config,
        "configFiles": mounts,
        "httpRoute": {
            "enabled": True,
            "parentRefs": [{"name": pe.ADDON, "namespace": pe.ADDON}],
            "hostnames": hosts,
            "rules": rules,
        },
        "canary": {
            "fastRollbackMinutes": release.fast_rollback,
            "trafficRouting": {"enabled": True},
            "steps": [{"setWeight": 50}, {"analysis": judge}],
        },
        "analysis": {"enabled": True, "minRequestRate": 0.5},
        "syntheticLoad": {"enabled": True},
    }
    return {"vilna-service": values}


def web_image(repo: Path) -> str:
    """The Traefik image of the add-on ``edge`` as ``repository@digest``."""
    pin = _dig(pt._load_yaml_file(repo / pt.PINS_PATH), "addons", pe.ADDON, "images")
    digest = pe._list(pin)[0]["digest"]
    return f"docker.io/library/{pe.TRAEFIK}@{digest}"


def render(run: Run, release: Release) -> list[dict[str, Any]]:
    """Render the library chart as the website; add what the Traefik image needs."""
    with tempfile.TemporaryDirectory(prefix="platform-canary-") as name:
        work = Path(name)
        staged = cs._stage(run.session.repo, work)
        values = work / "values.yaml"
        text = yaml.safe_dump(chart_values(run.web_image, release))
        values.write_text(text, encoding="utf-8")
        argv = [run.helm, "template", plc.RELEASE, str(staged)]
        argv += ["--namespace", NAMESPACE, "-f", str(values)]
        stdio = pt.Stdio(env=pt._helm_env(work / "helm-home"))
        timeout = pt.HELM_TIMEOUT_SECONDS
        result = pt._call(run.kube.runner, argv, timeout=timeout, stdio=stdio)
    docs = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
    pod = cs._one(docs, "Rollout")["spec"]["template"]["spec"]
    pod["securityContext"]["runAsUser"] = cs.SMOKE_UID
    pod["containers"][0]["args"] = ["--configfile=/config/traefik.yml"]
    return docs


def _write(run: Run, release: Release, note: str = "") -> str:
    """Put the release into the served repository; return its config checksum.

    ``note`` changes an object that has nothing to do with the canary.
    """
    docs = render(run, release)
    if note:
        cs._one(docs, "PodDisruptionBudget")["metadata"]["annotations"] = {NOTE: note}
    target = run.session.root / MANIFESTS
    target.mkdir(exist_ok=True)
    text = yaml.safe_dump_all(docs, sort_keys=False)
    (target / "website.yaml").write_text(text, encoding="utf-8")
    template = cs._one(docs, "Rollout")["spec"]["template"]
    return str(template["metadata"]["annotations"][CHECKSUM])


def _refresh(run: Run) -> None:
    space = ("--namespace", pt.ARGOCD_NAMESPACE)
    note = f"argocd.{pe.REFRESH}"
    run.kube.run(*space, "annotate", f"application/{APP}", note, "--overwrite")


def _release(run: Run, release: Release) -> str:
    """Commit the release as the release workflow does, and tell Argo CD."""
    checksum = _write(run, release)
    pt.commit_served(run.session.root, run.kube.runner, f"release {release.name}")
    _refresh(run)
    _note(f"committed {release.name}")
    return checksum


# ---------------------------------------------------------------- the state


def _rollout(run: Run) -> dict[Any, Any]:
    return run.kube.json("--namespace", NAMESPACE, "get", rs.ROLLOUTS, NAME)


def _observed(rollout: Any, checksum: str) -> bool:
    """Whether the controller works on the release with this checksum."""
    template = _dig(rollout, "spec", "template", "metadata", "annotations", CHECKSUM)
    generation = str(_dig(rollout, "metadata", "generation"))
    seen = str(_dig(rollout, "status", "observedGeneration"))
    return bool(template == checksum and generation == seen)


def _hashes(rollout: Any) -> tuple[Any, Any]:
    """The pod hash of the stable and of the applied release."""
    status = _dig(rollout, "status")
    return _dig(status, "stableRS"), _dig(status, "currentPodHash")


def _stable(rollout: Any, checksum: str) -> bool:
    stable, current = _hashes(rollout)
    healthy = _dig(rollout, "status", "phase") == "Healthy"
    done = bool(stable) and stable == current
    return healthy and done and _observed(rollout, checksum)


def _weights(run: Run) -> set[tuple[Any, ...]]:
    """The weights of stable and canary in every rule of both routes."""
    found: set[tuple[Any, ...]] = set()
    for name in ROUTES:
        route = run.kube.json("--namespace", NAMESPACE, "get", rs.ROUTES, name)
        for rule in pe._list(_dig(route, "spec", "rules")):
            refs = {ref["name"]: ref.get("weight") for ref in rule["backendRefs"]}
            found.add((refs.get(NAME), refs.get(f"{NAME}-canary")))
    return found


def _wait(
    run: Run, what: str, ready: Callable[[Any], bool], seconds: float | None = None
) -> Any:
    """Poll the Rollout until ``ready``; return it."""
    deadline = run.kube.monotonic() + (seconds or run.kube.timeout)
    while True:
        rollout = _rollout(run)
        if ready(rollout):
            _note(what)
            return rollout
        if run.kube.monotonic() >= deadline:
            break
        run.kube.sleep(pe.POLL_SECONDS)
    status = _dig(rollout, "status")
    phase, message = _dig(status, "phase"), _dig(status, "message")
    raise pt.E2EError(f"never reached: {what} (phase={phase} {message})")


def _step_run(run: Run, pod_hash: str) -> tuple[Any, dict[str, Any]]:
    """The phase of the analysis step of one release, and of each of its metrics."""
    labels = f"rollout-type=Step,{HASH}={pod_hash}"
    space = ("--namespace", NAMESPACE)
    items = run.kube.json(*space, "get", rs.RUNS, "-l", labels).get("items") or []
    if len(items) != 1:
        raise pt.E2EError(f"{len(items)} analysis steps of {pod_hash}, expected one")
    results = pe._list(_dig(items[0], "status", "metricResults"))
    phases = {item["name"]: item["phase"] for item in results}
    return _dig(items[0], "status", "phase"), phases


def _visit(run: Run) -> tuple[str, str]:
    """Status code and release of one answer to a visitor through the tunnel's port."""
    answer = pe._request(run.session, HOST)
    lines = [line.strip() for line in answer.splitlines()]
    code = (lines[0].split() + ["", ""])[1] if lines else ""
    releases = [
        line.partition(":")[2].strip()
        for line in lines
        if line.lower().startswith("x-release:")
    ]
    return code, (releases + [""])[0]


def _expect_visitor(run: Run, release: Release) -> None:
    """A visitor gets this release; a changed route needs a moment."""
    want = ("200" if release.good else "502", release.name)
    deadline = run.session.deadline()
    while (got := _visit(run)) != want:
        if run.kube.monotonic() >= deadline:
            raise pt.E2EError(f"a visitor got {got}, expected {want}")
        run.kube.sleep(pe.POLL_SECONDS)
    _note(f"a visitor gets {want[0]} from {want[1]}")


# -------------------------------------------------------------- the metrics


def _store(run: Run, path: str, **params: str) -> list[Any]:
    """Ask the metrics store from inside its own pod; nobody else may."""
    url = f"http://127.0.0.1:8428/api/v1/{path}?{urllib.parse.urlencode(params)}"
    pod = ("--namespace", OBSERVABILITY, "exec", "deploy/vmsingle-metrics", "--")
    text = run.kube.run(*pod, "wget", "-qO-", url)
    try:
        data = _dig(json.loads(text), "data")
    except ValueError as exc:
        raise pt.ToolError(f"the metrics store sent no JSON: {text[-200:]}") from exc
    return pe._list(data if path == "series" else _dig(data, "result"))


def _wait_query(run: Run, query: str, present: bool, what: str) -> None:
    deadline = run.kube.monotonic() + run.kube.timeout * 2
    while bool(_store(run, "query", query=query)) is not present:
        if run.kube.monotonic() >= deadline:
            raise pt.E2EError(f"never reached: {what}")
        run.kube.sleep(pe.POLL_SECONDS)
    _note(what)


def _check_series(run: Run) -> None:
    """The recorded series of real Traefik traffic are those that the analysis reads.

    Only ``enforcedNamespaceLabel`` of the VMAlert adds the label ``namespace``.
    """
    matcher = '{__name__=~"service:.+"}'
    found = _store(run, "series", **{"match[]": matcher, "start": "-40m"})
    foreign = [item for item in found if item.get("namespace") != OBSERVABILITY]
    if foreign:
        raise pt.E2EError(f"recorded series of another namespace: {foreign[:3]}")
    names = {
        (item["__name__"], item.get("revision"), item.get("source"))
        for item in found
        if item.get("service") == NAME
    }
    want: set[tuple[str, str | None, str | None]] = {
        (rate, revision, "synthetic")
        for rate in RATES
        for revision in ("stable", "canary")
    }
    want.add(("service:http_errors:increase15m", "canary", "visitors"))
    want.add(("service:container_restarts:increase15m", None, None))
    if want - names:
        missing = sorted(map(str, want - names))
        raise pt.E2EError(f"series that the analysis reads are missing: {missing}")
    _note(f'{len(found)} recorded series, all with namespace="{OBSERVABILITY}"')


# ---------------------------------------------------------------- the setup


def _overlay(run: Run, file: str, change: Mapping[str, Any]) -> None:
    """Merge a change into one values file of the served repository."""
    path = run.session.root / file
    values = pt._merge(pt._load_yaml_file(path), change)
    path.write_text(yaml.safe_dump(values, sort_keys=False), encoding="utf-8")


def _targets(run: Run, *targets: Mapping[str, Any]) -> None:
    file = f"{pt.ADDONS_DIR}/{OBSERVABILITY}/values-local.yaml"
    _overlay(run, file, {"targets": list(targets)})


def _install(run: Run) -> None:
    """Turn on the edge with the load, the holding page and the scrape targets."""
    session = run.session
    labels = {pe.PSA_ENFORCE: "restricted"}
    meta = {"name": pe.CONNECTOR_NAMESPACE, "labels": labels}
    pe._apply(session, [{"apiVersion": "v1", "kind": "Namespace", "metadata": meta}])
    pe._enable_namespaces(session)
    pe._sync(session, "turn on the namespaces", [pe.NAMESPACES])
    on = {"enabled": True}
    edge = {
        **on,
        "apiServer": {"cidrs": pe._api_server(session)},
        "traefik": {
            "ports": {pe.LOAD: on},
            "service": {"additionalServices": {pe.LOAD: on}},
        },
    }
    _overlay(run, f"{pt.ADDONS_DIR}/{pe.ADDON}/values-local.yaml", edge)
    # Traefik needs the access to this namespace, but the website owns its hosts.
    holding = {**on, "hostnames": [f"app.{HOST}"]}
    _overlay(run, f"{pt.ADDONS_DIR}/{pe.HOLDING}/values-local.yaml", holding)
    load = {"tenant": {tpt.LOAD_KEY: {"prod": False, "test": True}}}
    _overlay(run, f"{pt.TENANTS_DIR}/{NAME}.yaml", load)
    _targets(run, ROLLOUTS_TARGET, EDGE_TARGET)
    names = [pe.ADDON, pe.HOLDING, OBSERVABILITY, f"tenancy-{NAME}"]
    pe._sync(session, "turn on the edge and the metrics", names)
    gateways = ("gateway/edge", f"gateway/{pe.LOAD_GATEWAY}")
    ready = ("wait", "--for=condition=Programmed", *gateways)
    run.kube.retry("--namespace", pe.ADDON, *ready, deadline=session.deadline())


def application(source: Mapping[str, Any]) -> dict[str, Any]:
    """The Application of the website as the ApplicationSet of the services has it."""
    template = ps.expected_appset()["spec"]["template"]["spec"]
    return {
        "apiVersion": f"{pt.ARGOPROJ}/v1alpha1",
        "kind": "Application",
        "metadata": {"name": APP, "namespace": pt.ARGOCD_NAMESPACE},
        "spec": {
            "project": APP,
            "source": {
                "repoURL": source["repoURL"],
                "targetRevision": source["targetRevision"],
                "path": MANIFESTS,
            },
            "destination": {"server": pt.IN_CLUSTER, "namespace": NAMESPACE},
            "ignoreDifferences": template["ignoreDifferences"],
            "syncPolicy": template["syncPolicy"],
        },
    }


def _deploy(run: Run) -> None:
    """Create the Application with the rights of the real website project."""
    apps = pt._applications(run.kube)
    source = _dig(apps.get(pe.ADDON), "spec", "source")
    project = pt._load_yaml_file(run.session.repo / PROJECT_SOURCE)
    project["metadata"]["name"] = APP
    project["spec"]["sourceRepos"] = [source["repoURL"]]
    checksum = _write(run, V1)
    pt.commit_served(run.session.root, run.kube.runner, "release v1")
    pe._apply(run.session, [project, application(source)])
    exists = ("wait", "--for=create", f"{rs.ROLLOUTS}/{NAME}")
    end = run.session.deadline()
    run.kube.retry("--namespace", NAMESPACE, *exists, deadline=end)
    _wait(run, "v1 is stable", lambda ro: _stable(ro, checksum), run.kube.timeout * 2)
    if _weights(run) != {ALL}:
        raise pt.E2EError(f"the first sync made the weights {_weights(run)}")
    _note("the first sync created the routes with the weights 100 and 0")


def _start_probes(run: Run) -> None:
    session = run.session
    pods = [pe._pod(session, pe.CONNECTOR_NAMESPACE, "connector", pe.CONNECTOR)]
    for name, labels in ((LOAD_POD, pe.LOAD_PODS), (WEB_POD, {"app": WEB_POD})):
        pod = pe._pod(session, NAMESPACE, name, labels)
        pod["spec"]["priorityClassName"] = tpt.TEST_PRIORITY
        pods.append(pod)
    pe._apply(session, pods)
    end = session.deadline()
    for pod in pods:
        meta = pod["metadata"]
        target = ("--namespace", meta["namespace"], f"pod/{meta['name']}")
        run.kube.retry("wait", "--for=condition=Ready", *target, deadline=end)


def _check_network(run: Run) -> None:
    """Only the load pods reach the entry point of the load, and nothing else."""
    for pod, namespace, target, reachable in PROBES:
        want = "open" if reachable else "blocked"
        script = f"nc -z -w 3 {target} && echo open || echo blocked"
        deadline = run.session.deadline()
        while pe._exec(run.session, pod, script, namespace).strip() != want:
            if run.kube.monotonic() >= deadline:
                raise pt.E2EError(f"{pod} to {target} is not {want}")
            run.kube.sleep(pe.POLL_SECONDS)
        _note(f"{pod} to {target}: {want}")


# ---------------------------------------------------------------- the cases


def _took(run: Run, start: float, what: str) -> None:
    _note(f"{what}: {run.kube.monotonic() - start:.0f} s after the commit")


def _sync(run: Run, message: str) -> None:
    """Commit and wait until Argo CD has synced exactly this commit."""
    sha = pt.commit_served(run.session.root, run.kube.runner, message)
    _refresh(run)
    space = ("--namespace", pt.ARGOCD_NAMESPACE)
    deadline = run.session.deadline()
    while True:
        app = run.kube.json(*space, "get", f"application/{APP}")
        state = _dig(app, "status", "operationState")
        compared = _dig(app, "status", "sync")
        in_sync = _dig(compared, "status") == "Synced"
        applied = _dig(state, "syncResult", "revision")
        succeeded = _dig(state, "phase") == "Succeeded"
        if in_sync and succeeded and {_dig(compared, "revision"), applied} == {sha}:
            return
        if run.kube.monotonic() >= deadline:
            raise pt.E2EError(f"{message} was not synced: {_dig(state, 'message')}")
        run.kube.sleep(pe.POLL_SECONDS)


def _sync_other(run: Run) -> None:
    """Sync another object in the middle of a canary; the traffic must stay."""
    _write(run, V2, note="changed")
    _sync(run, "change the PodDisruptionBudget")
    service = run.kube.json("--namespace", NAMESPACE, "get", "service", NAME)
    if _weights(run) != {HALF} or not _dig(service, "spec", "selector", HASH):
        raise pt.E2EError(f"a sync changed the traffic: {_weights(run)}")
    _note("Argo CD synced another object in the canary and left the traffic alone")


def _move(run: Run, moved: bool, weights: tuple[int, int]) -> None:
    """Change the path, the header and the hosts of the route in Git only."""
    start = run.kube.monotonic()
    _write(run, replace(V6, moved=moved))
    _sync(run, "change the route")
    route = run.kube.json("--namespace", NAMESPACE, "get", rs.ROUTES, NAME)
    text = json.dumps(_dig(route, "spec"))
    found = (MOVED in text, "X-Moved" in text, f"www.{HOST}" not in text)
    if set(found) != {moved}:
        raise pt.E2EError(f"the change of the route did not arrive: {text}")
    _took(run, start, "the changed route is in the cluster")
    what = f"the changed route has the weights {weights} again"
    _wait(run, what, lambda _ro: _weights(run) == {weights}, VERDICT_SECONDS)
    _took(run, start, f"the weights {weights} after a changed route")


def _halfway(run: Run, release: Release) -> str:
    """Release and wait until half of the requests go to the canary, measured."""
    checksum = _release(run, release)

    def measured(rollout: Any) -> bool:
        if not _observed(rollout, checksum):
            return False
        stable, current = _hashes(rollout)
        if stable == current:
            raise pt.E2EError(f"{release.name} became stable without an analysis")
        step = _dig(rollout, "status", "canary", "currentStepAnalysisRunStatus")
        return _dig(step, "status") == "Running" and _weights(run) == {HALF}

    _wait(run, f"{release.name} has half of the requests and is measured", measured)
    return checksum


def _promoted(run: Run, checksum: str, start: float, what: str) -> Any:
    """Wait until the metrics promote v2; return the Rollout."""

    def promoted(rollout: Any) -> bool:
        return _stable(rollout, checksum) and _weights(run) == {ALL}

    done = _wait(run, "v2 was promoted by the metrics", promoted, VERDICT_SECONDS)
    _took(run, start, what)
    return done


def _good(run: Run) -> str:
    """Case 1: the metrics promote a good release; return its pod hash."""
    start = run.kube.monotonic()
    checksum = _halfway(run, V2)
    _sync_other(run)
    done = _promoted(run, checksum, start, "promotion")
    pod_hash = str(_hashes(done)[0])
    phase, metrics = _step_run(run, pod_hash)
    if phase != "Successful" or set(metrics.values()) != {"Successful"}:
        raise pt.E2EError(f"v2 was promoted with the analysis {phase}: {metrics}")
    _note(f"every metric was measured: {', '.join(sorted(metrics))}")
    _check_series(run)
    _expect_visitor(run, V2)
    return pod_hash


def _bad(run: Run, good: str) -> None:
    """Case 2: the metrics abort a bad release."""
    start = run.kube.monotonic()
    _halfway(run, V3)

    def aborted(rollout: Any) -> bool:
        abort = _dig(rollout, "status", "abort") is True
        return abort and _weights(run) == {ALL}

    done = _wait(run, "v3-bad was aborted by the metrics", aborted, VERDICT_SECONDS)
    _took(run, start, "abort of a bad release")
    stable, current = _hashes(done)
    phase, metrics = _step_run(run, str(current))
    if stable != good or phase != "Failed" or metrics.get("error-rate") != "Failed":
        raise pt.E2EError(f"wrong end of v3-bad: {stable} {phase} {metrics}")
    _expect_visitor(run, V2)


def _unmeasured(run: Run, good: str) -> None:
    """Case 3: without metrics nobody is promoted, and a person can decide."""
    _targets(run, ROLLOUTS_TARGET)
    pe._sync(run.session, "remove the metrics of Traefik", [OBSERVABILITY])
    _wait_query(run, TRAEFIK_UP, False, "the metrics of Traefik are gone")
    start = run.kube.monotonic()
    checksum = _halfway(run, V4)

    def paused(rollout: Any) -> bool:
        return _dig(rollout, "status", "phase") == "Paused"

    done = _wait(run, "v4-bad waits for a person", paused, VERDICT_SECONDS)
    _took(run, start, "pause without metrics")
    stable, current = _hashes(done)
    phase, metrics = _step_run(run, str(current))
    if stable != good or phase != "Inconclusive":
        raise pt.E2EError(f"wrong end of v4-bad: {stable} {phase} {metrics}")
    alert = f'ALERTS{{alertname="CanaryNeedsAttention",service="{NAME}"}}'
    _wait_query(run, alert, True, "the alert for a waiting canary has started")
    _promote(run, V4, checksum)
    _expect_visitor(run, V4)


def _promote(run: Run, release: Release, checksum: str) -> None:
    """What ``kubectl argo rollouts promote --full`` sends."""
    patch = json.dumps({"status": {"promoteFull": True}})
    argv = ("--namespace", NAMESPACE, "patch", rs.ROLLOUTS, NAME, "--type=merge")
    run.kube.run(*argv, "--subresource=status", "-p", patch)
    what = f"a person promoted {release.name}"
    _wait(run, what, lambda ro: _stable(ro, checksum))


def _restore(run: Run, good: str) -> None:
    """Case 5: the commit of the old release brings it back; measure the time."""
    start = run.kube.monotonic()
    checksum = _release(run, V2_FAST)

    def back(rollout: Any) -> bool:
        ready = _stable(rollout, checksum) and _weights(run) == {ALL}
        return ready and _visit(run) == ("200", V2.name)

    done = _wait(run, "v2 has all requests again", back)
    if _hashes(done)[0] != good:
        raise pt.E2EError("the old release came back with new pods")
    _took(run, start, "fast rollback")


def _left(run: Run) -> None:
    """Case 6: a release that nobody aborted is measured again, too."""
    _halfway(run, V5)
    checksum = _release(run, V2_FAST)

    def back(rollout: Any) -> bool:
        return _stable(rollout, checksum) and _weights(run) == {ALL}

    _wait(run, "v5-bad was left without an abort", back)
    checksum = _halfway(run, V6)
    _move(run, True, HALF)
    _promote(run, V6, checksum)
    _move(run, False, ALL)
    _halfway(run, V5)
    _note("v5-bad did not skip the analysis after v6 was promoted")


def _measured_rollback(run: Run) -> None:
    """Case 7: with the values of the website a rollback is a full canary."""
    _targets(run, ROLLOUTS_TARGET, EDGE_TARGET)
    pe._sync(run.session, "bring back the metrics of Traefik", [OBSERVABILITY])
    _wait_query(run, TRAEFIK_UP, True, "the metrics of Traefik are back")
    # Traefik counts by Service, not by version: a canary that starts right after a bad
    # one still has its errors in the window and is aborted for them.
    checksum = _release(run, V6)
    _wait(run, "v5-bad was left as well", lambda ro: _stable(ro, checksum))
    _wait_query(run, NO_ERRORS, True, "the errors of v5-bad left the window")
    start = run.kube.monotonic()
    checksum = _halfway(run, V2)
    _promoted(run, checksum, start, "rollback with fastRollbackMinutes 0")
    _expect_visitor(run, V2)


def _diagnose(run: Run) -> None:
    """Print what explains a failure; a broken cluster must not hide the cause."""
    space = ("--namespace", NAMESPACE)
    argo = ("--namespace", pt.ARGOCD_NAMESPACE)
    for argv in (
        (*space, "get", "replicasets,pods,jobs,events", "-o", "wide"),
        (*space, "get", rs.ROLLOUTS, "-o", "yaml"),
        (*space, "get", rs.RUNS, "-o", "yaml"),
        (*space, "get", f"{rs.ROUTES},services", "-o", "yaml"),
        (*argo, "get", f"application/{APP}", "-o", "yaml"),
        (*space, "logs", f"rollout/{NAME}", "--tail=30"),
        ("--namespace", pe.ADDON, "logs", "deployment/traefik", "--tail=50"),
        ("--namespace", "argo-rollouts", "logs", "deploy/argo-rollouts", "--tail=150"),
    ):
        try:
            print(run.kube.run(*argv)[-40000:], flush=True)
        except pt.ToolError as exc:
            _note(f"no diagnostics: {exc}")


def run_e2e(run: Run) -> None:
    """Run every case on the disposable cluster."""
    try:
        _install(run)
        _deploy(run)
        _start_probes(run)
        _expect_visitor(run, V1)
        _check_network(run)
        good = _good(run)
        _bad(run, good)
        _unmeasured(run, good)
        # Case 4: v3-bad is older than the stable v4-bad now.
        _halfway(run, V3_FAST)
        _note("v3-bad did not skip the analysis after v4-bad was promoted")
        _restore(run, good)
        _left(run)
        _measured_rollback(run)
    except (pt.E2EError, pt.ToolError):
        _diagnose(run)
        raise
    _note("passed")


# ----------------------------------------------------------------------- CLI


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="platform_canary_e2e")
    e2e = parser.add_subparsers(dest="command", required=True).add_parser("e2e")
    for flag in ("helm", "kubectl", "kubeconfig", "repo", "root"):
        e2e.add_argument(f"--{flag}", required=True)
    e2e.add_argument("--timeout", type=int, default=pt.DEFAULT_TIMEOUT_SECONDS)
    return parser


def _session(args: argparse.Namespace, deps: rs.Deps) -> pe.Session:
    kube = pt.Kube(
        args.kubectl,
        args.kubeconfig,
        deps.runner,
        pt._positive(args.timeout, "--timeout"),
        deps.sleep,
        deps.monotonic,
    )
    repo = Path(args.repo)
    return pe.Session(kube, Path(args.root), repo, "k3d", tpt._probe_image(repo))


def main(argv: Sequence[str] | None = None, deps: rs.Deps | None = None) -> int:
    """Run the CLI; side effects are injectable for tests."""
    args = _build_parser().parse_args(argv)
    try:
        session = _session(args, deps or rs.Deps())
        run_e2e(Run(session, args.helm, web_image(session.repo)))
    except pt.E2EError as exc:
        print(f"canary e2e failed: {exc}", file=sys.stderr)
        return 1
    except (pt.ToolError, pt.UsageError, tpt.UsageError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
