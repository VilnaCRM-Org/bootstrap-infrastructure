#!/usr/bin/env python3
"""Prove on a disposable cluster that the Argo Rollouts Roles are enough (S4.3).

``platform_tree.py e2e`` runs ``e2e`` in a child process after the tenancy phase.
A controller without enough rights still looks Healthy to Argo CD, because it only
logs the refusals. In the namespace that the controller watches, the smoke

1. runs a Rollout to Healthy (ReplicaSet, status and Lease writes);
2. changes it, so that the canary step starts an AnalysisRun with the Prometheus
   provider. Its address answers nothing, so the run must end in Error and the
   controller must abort the canary (Service patches, AnalysisRun writes);
3. asks the API server with SubjectAccessReviews that the controller may do what a
   canary needs and nothing else, such as reading Secrets or creating Jobs.

HTTPRoute weights need the Gateway API CRDs and an edge; they are out of scope.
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

import platform_tenancy as tpt
import platform_tree as pt

NAMESPACE = "website-test"
CONTROLLER_NAMESPACE = "argo-rollouts"
CONTROLLER = f"system:serviceaccount:{CONTROLLER_NAMESPACE}:argo-rollouts"
NAME = "rollouts-smoke"
API_VERSION = f"{pt.ARGOPROJ}/v1alpha1"
ROLLOUTS = f"rollouts.{pt.ARGOPROJ}"
RUNS = f"analysisruns.{pt.ARGOPROJ}"
POLL_SECONDS = 2.0
SMOKE_UID = 65534
# (allowed, verb, group, resource, namespace)
ACCESS = (
    (True, "create", "apps", "replicasets", NAMESPACE),
    (True, "update", "gateway.networking.k8s.io", "httproutes", NAMESPACE),
    (False, "get", "", "secrets", NAMESPACE),
    (False, "list", "", "secrets", CONTROLLER_NAMESPACE),
    (False, "list", "", "secrets", "kube-system"),
    (False, "create", "", "pods", NAMESPACE),
    (False, "create", "batch", "jobs", NAMESPACE),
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
    """Two Services, an AnalysisTemplate that cannot succeed and the Rollout."""
    labels = {"app.kubernetes.io/name": NAME}
    services = [
        _object("v1", "Service", name, {"selector": labels, "ports": [{"port": 80}]})
        for name in (f"{NAME}-stable", f"{NAME}-canary")
    ]
    provider = {"prometheus": {"address": "http://127.0.0.1:1", "query": "vector(1)"}}
    metric = {
        "name": "unreachable",
        "count": 1,
        "consecutiveErrorLimit": 0,
        "provider": provider,
    }
    canary = {
        "stableService": f"{NAME}-stable",
        "canaryService": f"{NAME}-canary",
        "maxSurge": 1,
        "maxUnavailable": 0,
        "steps": [
            {"setWeight": 50},
            {"analysis": {"templates": [{"templateName": NAME}]}},
        ],
    }
    rollout = {
        "replicas": 1,
        "selector": {"matchLabels": labels},
        "strategy": {"canary": canary},
        "template": {"metadata": {"labels": labels}, "spec": _pod_spec(image)},
    }
    return [
        *services,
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


def _healthy(rollout: Any) -> bool:
    status = pt._dig(rollout, "status")
    return pt._dig(status, "phase") == "Healthy" and bool(pt._dig(status, "stableRS"))


def _aborted(rollout: Any) -> bool:
    return pt._dig(rollout, "status", "abort") is True


def _failed_canary(kube: pt.Kube) -> None:
    change = {"template": {"metadata": {"annotations": {"smoke": "canary"}}}}
    patch = json.dumps({"spec": change})
    kube.run(
        "--namespace", NAMESPACE, "patch", ROLLOUTS, NAME, "--type=merge", "-p", patch
    )
    _wait(kube, "the canary was aborted by its analysis", _aborted)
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


def run_smoke(kube: pt.Kube, image: str) -> None:
    """Run the smoke and delete its objects on every exit path."""
    listing = {"apiVersion": "v1", "kind": "List", "items": manifests(image)}
    text = json.dumps(listing)
    check_access(kube)
    try:
        kube.run("create", "-f", "-", input_text=text)
        _wait(kube, "the first revision is Healthy", _healthy)
        _failed_canary(kube)
    finally:
        kube.run("delete", "--ignore-not-found", "-f", "-", input_text=text)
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
        run_smoke(kube, tpt._probe_image(Path(args.repo)))
    except pt.E2EError as exc:
        print(f"rollouts smoke failed: {exc}", file=sys.stderr)
        return 1
    except (pt.ToolError, pt.UsageError, tpt.UsageError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
