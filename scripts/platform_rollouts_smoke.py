#!/usr/bin/env python3
"""Prove the Argo Rollouts Roles and the Gateway API plugin on a test cluster (S4.3).

``platform_tree.py e2e`` runs ``e2e`` in a child process after the tenancy phase.
A controller without enough rights still looks Healthy to Argo CD, because it only
logs the refusals. In the namespace that the controller watches, the smoke

1. asks the API server with SubjectAccessReviews that the controller may do what a
   canary needs and nothing else, such as reading Secrets or creating Pods;
2. creates the vendored HTTPRoute CRD and runs a Rollout to Healthy that shifts
   traffic with the Gateway API plugin;
3. promotes a canary: the plugin must set the HTTPRoute weights to 75/25, and back
   to 100/0 when the new revision is stable;
4. starts a canary with an AnalysisRun (Prometheus provider) that asks the metrics
   store an invalid question: the run must end in Error with or without a store, the
   canary must abort and the weights return.

No Gateway serves the HTTPRoute, so the smoke proves its weights, not real traffic.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import _analysis_cases as analyses
import platform_chart_smoke as cs
import platform_tenancy as tpt
import platform_tree as pt

NAMESPACE = "website-test"
CONTROLLER_NAMESPACE = "argo-rollouts"
CONTROLLER = f"system:serviceaccount:{CONTROLLER_NAMESPACE}:argo-rollouts"
NAME = "rollouts-smoke"
API_VERSION = f"{pt.ARGOPROJ}/v1alpha1"
ROLLOUTS = f"rollouts.{pt.ARGOPROJ}"
RUNS = f"analysisruns.{pt.ARGOPROJ}"
GATEWAY_API = "gateway.networking.k8s.io"
ROUTES = f"httproutes.{GATEWAY_API}"
PLUGIN = "argoproj-labs/gatewayAPI"
STABLE, CANARY = f"{NAME}-stable", f"{NAME}-canary"
PROMOTED_STEPS = [{"setWeight": 25}, {"pause": {}}, {"setWeight": 75}]
FAILED_STEPS = [
    {"setWeight": 50},
    {"analysis": {"templates": [{"templateName": NAME}]}},
]
POLL_SECONDS = 2.0
SMOKE_UID = 65534
# (allowed, verb, group, resource, namespace)
ACCESS = (
    (True, "create", "apps", "replicasets", NAMESPACE),
    (True, "update", GATEWAY_API, "httproutes", NAMESPACE),
    (False, "patch", GATEWAY_API, "httproutes", NAMESPACE),
    (False, "update", GATEWAY_API, "httproutes", "website"),
    (False, "get", "", "secrets", NAMESPACE),
    (False, "list", "", "secrets", CONTROLLER_NAMESPACE),
    (False, "list", "", "secrets", "kube-system"),
    (False, "create", "", "pods", NAMESPACE),
    (True, "create", "batch", "jobs", NAMESPACE),
    (True, "delete", "batch", "jobs", NAMESPACE),
    (False, "update", "batch", "jobs", NAMESPACE),
    (False, "create", "batch", "cronjobs", NAMESPACE),
    (False, "create", "batch", "jobs", "website"),
    (False, "update", "apps", "deployments", NAMESPACE),
    (False, "create", "apps", "replicasets", "website"),
    (False, "create", "apps", "replicasets", "kube-system"),
    (False, "update", pt.ARGOPROJ, "applications", pt.ARGOCD_NAMESPACE),
)


@dataclass(frozen=True)
class Deps:
    """Injectable side effects."""

    runner: pt.Runner = pt._run
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic


def _object(api: str, kind: str, name: str, spec: dict[str, Any]) -> dict[str, Any]:
    meta = {"name": name, "namespace": NAMESPACE}
    return {"apiVersion": api, "kind": kind, "metadata": meta, "spec": spec}


def _pod_spec(image: str) -> dict[str, Any]:
    return {
        "priorityClassName": tpt.TEST_PRIORITY,
        "automountServiceAccountToken": False,
        "terminationGracePeriodSeconds": 1,
        "securityContext": {
            "runAsNonRoot": True,
            "runAsUser": SMOKE_UID,
            "seccompProfile": {"type": "RuntimeDefault"},
        },
        "containers": [
            {
                "name": "sleep",
                "image": image,
                "command": ["sleep", "3600"],
                "resources": {
                    "requests": {"cpu": "10m", "memory": "16Mi"},
                    "limits": {"memory": "32Mi"},
                },
                "securityContext": {
                    "allowPrivilegeEscalation": False,
                    "readOnlyRootFilesystem": True,
                    "capabilities": {"drop": ["ALL"]},
                },
            }
        ],
    }


def manifests(image: str) -> list[dict[str, Any]]:
    """Services, HTTPRoute, an AnalysisTemplate that cannot succeed, the Rollout."""
    labels = {"app.kubernetes.io/name": NAME}
    services = [
        _object("v1", "Service", name, {"selector": labels, "ports": [{"port": 80}]})
        for name in (STABLE, CANARY)
    ]
    backends = [
        {"name": name, "port": 80, "weight": weight}
        for name, weight in ((STABLE, 100), (CANARY, 0))
    ]
    route = {
        "parentRefs": [{"name": f"{NAME}-absent"}],
        "rules": [{"backendRefs": backends}],
    }
    # The policy vilna-tenancy-analysis allows no other address than the metrics store.
    provider = {"prometheus": {"address": analyses.STORE, "query": "vector("}}
    metric = {
        "name": "invalid",
        "count": 1,
        "consecutiveErrorLimit": 0,
        "provider": provider,
    }
    canary = {
        "stableService": STABLE,
        "canaryService": CANARY,
        "scaleDownDelaySeconds": 1,
        "trafficRouting": {
            "plugins": {PLUGIN: {"httpRoute": NAME, "namespace": NAMESPACE}}
        },
        "maxSurge": 1,
        "maxUnavailable": 0,
        "steps": PROMOTED_STEPS,
    }
    rollout = {
        "replicas": 1,
        "selector": {"matchLabels": labels},
        "strategy": {"canary": canary},
        "template": {"metadata": {"labels": labels}, "spec": _pod_spec(image)},
    }
    return [
        *services,
        _object(f"{GATEWAY_API}/v1", "HTTPRoute", NAME, route),
        _object(API_VERSION, "AnalysisTemplate", NAME, {"metrics": [metric]}),
        _object(API_VERSION, "Rollout", NAME, rollout),
    ]


def _wait(kube: pt.Kube, what: str, ready: Callable[[Any], bool]) -> None:
    """Poll the Rollout until ``ready``; the failure has the controller's log."""
    deadline = kube.monotonic() + kube.timeout
    while True:
        rollout = kube.json("--namespace", NAMESPACE, "get", ROLLOUTS, NAME)
        if ready(rollout):
            print(f"rollouts-smoke: {what}", flush=True)
            return
        if kube.monotonic() >= deadline:
            break
        kube.sleep(POLL_SECONDS)
    log = ("--namespace", CONTROLLER_NAMESPACE, "logs", "deployment/argo-rollouts")
    print(kube.run(*log, "--tail=60"), file=sys.stderr, flush=True)
    status = pt._dig(rollout, "status")
    phase, message = pt._dig(status, "phase"), pt._dig(status, "message")
    raise pt.E2EError(f"Rollout never reached: {what} (phase={phase} {message})")


def _weights(kube: pt.Kube) -> list[Any]:
    """Return the stable and canary weights of the HTTPRoute."""
    route = kube.json("--namespace", NAMESPACE, "get", ROUTES, NAME)
    rules = pt._dig(route, "spec", "rules") or [{}]
    refs = {ref["name"]: ref.get("weight") for ref in rules[0].get("backendRefs", [])}
    return [refs.get(STABLE), refs.get(CANARY)]


def _patch(kube: pt.Kube, change: dict[str, Any], *extra: str) -> None:
    argv = ("--namespace", NAMESPACE, "patch", ROLLOUTS, NAME, "--type=merge")
    kube.run(*argv, *extra, "-p", json.dumps(change))


def _revision(name: str, steps: list[Any]) -> dict[str, Any]:
    """A merge patch that starts a new revision with these canary steps."""
    template = {"metadata": {"annotations": {"smoke": name}}}
    return {"spec": {"template": template, "strategy": {"canary": {"steps": steps}}}}


def _stable(rollout: Any) -> Any:
    """Return the hash of the stable ReplicaSet of a Healthy Rollout, or None."""
    status = pt._dig(rollout, "status")
    healthy = pt._dig(status, "phase") == "Healthy"
    return (pt._dig(status, "stableRS") or None) if healthy else None


def _promoted_canary(kube: pt.Kube) -> None:
    first = _stable(kube.json("--namespace", NAMESPACE, "get", ROLLOUTS, NAME))

    def shifted(rollout: Any) -> bool:
        paused = pt._dig(rollout, "status", "phase") == "Paused"
        return paused and _weights(kube) == [75, 25]

    def promoted(rollout: Any) -> bool:
        return _stable(rollout) not in (None, first) and _weights(kube) == [100, 0]

    _patch(kube, _revision("promote", PROMOTED_STEPS))
    _wait(kube, "the plugin shifted the HTTPRoute to 75/25", shifted)
    # What `kubectl argo rollouts promote` sends to leave a pause step.
    _patch(kube, {"status": {"pauseConditions": None}}, "--subresource=status")
    _wait(kube, "the canary was promoted and the HTTPRoute is at 100/0", promoted)


def _failed_canary(kube: pt.Kube) -> None:
    def aborted(rollout: Any) -> bool:
        abort = pt._dig(rollout, "status", "abort") is True
        return abort and _weights(kube) == [100, 0]

    _patch(kube, _revision("abort", FAILED_STEPS))
    _wait(kube, "the canary was aborted and the HTTPRoute is at 100/0", aborted)
    runs = kube.json("--namespace", NAMESPACE, "get", RUNS).get("items") or []
    phases = [
        pt._dig(run, "status", "phase")
        for run in runs
        if any(
            owner.get("name") == NAME
            for owner in pt._dig(run, "metadata", "ownerReferences") or []
        )
    ]
    if phases != ["Error"]:
        raise pt.E2EError(f"expected one AnalysisRun in phase Error, got {phases}")
    print("rollouts-smoke: one AnalysisRun ended in phase Error", flush=True)


def check_access(kube: pt.Kube) -> None:
    """Ask the API server what the controller's ServiceAccount may do."""
    for want, verb, group, resource, namespace in ACCESS:
        attributes = {
            "verb": verb,
            "group": group,
            "resource": resource,
            "namespace": namespace,
        }
        groups = ["system:serviceaccounts", "system:authenticated"]
        groups.append(f"system:serviceaccounts:{CONTROLLER_NAMESPACE}")
        review = {
            "apiVersion": "authorization.k8s.io/v1",
            "kind": "SubjectAccessReview",
            "spec": {
                "user": CONTROLLER,
                "groups": groups,
                "resourceAttributes": attributes,
            },
        }
        text = kube.run(
            "create", "-f", "-", "-o", "json", input_text=json.dumps(review)
        )
        got = pt._dig(json.loads(text), "status", "allowed") is True
        label = f"{verb} {resource} in {namespace}"
        if got is not want:
            raise pt.E2EError(f"the controller may {label}: {got}, expected {want}")
        print(f"rollouts-smoke: access {label} allowed={got}", flush=True)


def _create_route_crd(kube: pt.Kube, repo: Path) -> str:
    """Create the pinned HTTPRoute CRD; it must not exist yet."""
    text, pin = cs.crd_text(repo)
    kube.run("create", "-f", "-", input_text=text)
    print(f"rollouts-smoke: created {ROUTES} (sha256 {pin})", flush=True)
    return text


def _canaries(kube: pt.Kube, image: str) -> None:
    listing = {"apiVersion": "v1", "kind": "List", "items": manifests(image)}
    text = json.dumps(listing)
    deadline = kube.monotonic() + kube.timeout
    established = "--for=condition=Established"
    kube.retry("wait", established, f"crd/{ROUTES}", deadline=deadline)
    try:
        kube.run("create", "-f", "-", input_text=text)
        _wait(kube, "the first revision is Healthy", lambda ro: bool(_stable(ro)))
        _promoted_canary(kube)
        _failed_canary(kube)
    finally:
        kube.run("delete", "--ignore-not-found", "-f", "-", input_text=text)


def run_smoke(kube: pt.Kube, repo: Path) -> None:
    """Run the smoke; its objects and the CRD go on every exit path."""
    check_access(kube)
    crd = _create_route_crd(kube, repo)
    try:
        _canaries(kube, tpt._probe_image(repo))
    finally:
        kube.run("delete", "--ignore-not-found", "-f", "-", input_text=crd)
    print("rollouts-smoke: passed", flush=True)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="platform_rollouts_smoke")
    e2e = parser.add_subparsers(dest="command", required=True).add_parser("e2e")
    for flag in ("kubectl", "kubeconfig", "repo"):
        e2e.add_argument(f"--{flag}", required=True)
    e2e.add_argument("--timeout", type=int, default=pt.DEFAULT_TIMEOUT_SECONDS)
    return parser


def main(argv: Sequence[str] | None = None, deps: Deps | None = None) -> int:
    """Run the CLI; side effects are injectable for tests."""
    args = _build_parser().parse_args(argv)
    side = deps or Deps()
    kube = pt.Kube(
        args.kubectl,
        args.kubeconfig,
        side.runner,
        args.timeout,
        side.sleep,
        side.monotonic,
    )
    try:
        run_smoke(kube, Path(args.repo))
    except pt.E2EError as exc:
        print(f"rollouts smoke failed: {exc}", file=sys.stderr)
        return 1
    except (pt.ToolError, pt.UsageError, tpt.UsageError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
