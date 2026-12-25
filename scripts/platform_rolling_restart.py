#!/usr/bin/env python3
"""Restart a service under load and count the lost requests (S7.12, NFR-5).

The harness sends a steady load with k6, first without and then with a rolling restart.
It fails when

* RR001 the workload may take a pod away before its replacement is ready;
* RR002 an accepted request got no answer, or the edge had no pod for it (502, 504);
* RR003 the error ratio is above max(0.5 percent, 2 times the ratio without a restart);
* RR004 the load did not run as asked, so the numbers would prove nothing.

It restarts a running service. The kubeconfig and the workload must be named, and it
refuses a namespace outside of test without ``--allow-namespace``.
See docs/rolling-restart.md.
"""

from __future__ import annotations

import argparse
import json
import subprocess  # nosec B404
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

VERSIONS = "platform/versions.yaml"
NAMESPACE = "restart-load"
SAMPLES = "restart-samples-test"
FLOOR = 0.005
MARK = "RESULT "
# The restart begins when the load has run this long.
WARM_UP = 5
KINDS = {"deployment": "deployments.apps", "rollout": "rollouts.argoproj.io"}
# k6 error codes of a request that no server had accepted: name lookup (11xx),
# connecting (1210 to 1212) and TLS (13xx). They count as errors, but not as lost.
LOAD = """
import http from 'k6/http';
import { Counter } from 'k6/metrics';
const failed = new Counter('failed_requests');
const lost = new Counter('lost_requests');
const never = (c) => (c >= 1100 && c < 1200) || (c >= 1210 && c <= 1212)
  || (c >= 1300 && c < 1400);
export const options = {
  scenarios: { steady: {
    executor: 'constant-arrival-rate', rate: Number(__ENV.RATE), timeUnit: '1s',
    duration: `${__ENV.SECONDS}s`, preAllocatedVUs: 20, maxVUs: 100,
  } },
};
export default function () {
  const answer = http.get(__ENV.URL, { timeout: '10s', redirects: 0 });
  const gone = answer.status === 0 ? !never(answer.error_code)
    : answer.status === 502 || answer.status === 504;
  failed.add(answer.status === 0 || answer.status >= 400 ? 1 : 0);
  lost.add(gone ? 1 : 0);
}
export function handleSummary(data) {
  const count = (name) => (data.metrics[name] ? data.metrics[name].values.count : 0);
  return { stdout: '\\nRESULT ' + JSON.stringify({
    requests: count('http_reqs'), failed: count('failed_requests'),
    lost: count('lost_requests'), dropped: count('dropped_iterations'),
  }) + '\\n' };
}
"""

Runner = Callable[..., Any]


class RestartError(Exception):
    """The harness could not measure."""


@dataclass(frozen=True)
class Load:
    """What one run of k6 counted."""

    requests: int
    failed: int
    lost: int
    dropped: int

    @property
    def ratio(self) -> float:
        """Return the share of the failed requests."""
        return self.failed / self.requests if self.requests else 1.0


@dataclass(frozen=True)
class Plan:
    """One measurement."""

    kubeconfig: Path
    namespace: str
    kind: str
    name: str
    url: str
    image: str
    rate: int = 20
    seconds: int = 40
    kubectl: str = "kubectl"
    runner: Runner = subprocess.run
    sleep: Callable[[float], None] = time.sleep

    def call(self, *argv: str, stdin: str | None = None) -> str:
        """Run kubectl and return its output."""
        full = [self.kubectl, "--kubeconfig", str(self.kubeconfig), *argv]
        limit = self.seconds + 180
        try:
            done = self.runner(
                full,
                input=stdin,
                capture_output=True,
                text=True,
                check=False,
                timeout=limit,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RestartError(f"cannot run kubectl {argv[0]}: {error}") from error
        if done.returncode != 0:
            words = (done.stderr or "no output").strip()[-400:]
            raise RestartError(f"kubectl {' '.join(argv[:4])} failed: {words}")
        return str(done.stdout)

    def workload(self) -> dict[str, Any]:
        """Return the workload as the API server has it."""
        target = (KINDS[self.kind], self.name, "-o", "json")
        return json.loads(self.call("-n", self.namespace, "get", *target))


def limits(workload: Mapping[str, Any]) -> list[str]:
    """RR001: a pod may go only after its replacement is ready."""
    spec = workload["spec"]
    strategy = spec.get("strategy") or {}
    if strategy.get("type") == "Recreate":
        return ["RR001 the strategy Recreate stops every pod first"]
    rules = strategy.get("rollingUpdate") or strategy.get("canary") or {}
    problems = []
    # Without a value, Kubernetes and Argo Rollouts take 25 percent.
    value = rules.get("maxUnavailable", "25%")
    if str(value).rstrip("%") != "0":
        problems.append(f"RR001 maxUnavailable is {value}, it must be 0")
    return problems


def verdict(baseline: Load, restart: Load, expected: int) -> list[str]:
    """RR002 to RR004: compare the load with and without the restart."""
    problems = []
    for name, load in (("baseline", baseline), ("restart", restart)):
        if load.requests < expected * 0.9 or load.dropped > expected * 0.1:
            problems.append(
                f"RR004 {name}: only {load.requests} of {expected} requests were sent"
            )
    if restart.lost:
        problems.append(f"RR002 {restart.lost} accepted requests were lost")
    limit = max(FLOOR, 2 * baseline.ratio)
    if restart.ratio >= limit:
        problems.append(
            f"RR003 the error ratio {restart.ratio:.4f} is not under {limit:.4f}"
        )
    return problems


def _load_objects(plan: Plan, name: str) -> list[dict[str, Any]]:
    env = {"URL": plan.url, "RATE": str(plan.rate), "SECONDS": str(plan.seconds)}
    container = {
        "name": "k6",
        "image": plan.image,
        "args": ["run", "--no-usage-report", "--quiet", "/load/load.js"],
        "env": [{"name": key, "value": value} for key, value in env.items()],
        "resources": {
            "requests": {"cpu": "50m", "memory": "64Mi"},
            "limits": {"memory": "256Mi"},
        },
        "securityContext": {
            "allowPrivilegeEscalation": False,
            "capabilities": {"drop": ["ALL"]},
            "runAsNonRoot": True,
            "seccompProfile": {"type": "RuntimeDefault"},
        },
        "volumeMounts": [{"name": "load", "mountPath": "/load"}],
    }
    meta = {"namespace": NAMESPACE}
    level = {"pod-security.kubernetes.io/enforce": "restricted"}
    return [
        {
            "apiVersion": "v1",
            "kind": "Namespace",
            "metadata": {"name": NAMESPACE, "labels": level},
        },
        {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {**meta, "name": "load"},
            "data": {"load.js": LOAD},
        },
        {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {**meta, "name": name},
            "spec": {
                "restartPolicy": "Never",
                "automountServiceAccountToken": False,
                "containers": [container],
                "volumes": [{"name": "load", "configMap": {"name": "load"}}],
            },
        },
    ]


def parse(log: str) -> Load:
    """Read the counts from the log of k6."""
    for line in reversed(log.splitlines()):
        if line.startswith(MARK):
            return Load(**json.loads(line.removeprefix(MARK)))
    raise RestartError(f"k6 printed no result: {log.strip()[-300:]}")


def _start(plan: Plan, name: str) -> None:
    items = _load_objects(plan, name)
    text = json.dumps({"apiVersion": "v1", "kind": "List", "items": items})
    plan.call("apply", "-f", "-", stdin=text)
    ready = "--for=jsonpath={.status.phase}=Running"
    plan.call("-n", NAMESPACE, "wait", ready, "--timeout=120s", f"pod/{name}")


def _finish(plan: Plan, name: str) -> Load:
    done = "--for=jsonpath={.status.phase}=Succeeded"
    wait = f"--timeout={plan.seconds + 90}s"
    plan.call("-n", NAMESPACE, "wait", done, wait, f"pod/{name}")
    return parse(plan.call("-n", NAMESPACE, "logs", name))


def restart(plan: Plan) -> None:
    """Restart every pod of the workload and wait until it is done."""
    target = f"{KINDS[plan.kind]}/{plan.name}"
    if plan.kind == "deployment":
        plan.call("-n", plan.namespace, "rollout", "restart", target)
        status = ("rollout", "status", target, f"--timeout={plan.seconds + 120}s")
        plan.call("-n", plan.namespace, *status)
        return
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    patch = json.dumps({"spec": {"restartAt": now}})
    change = ("patch", target, "--type=merge", "-p", patch)
    plan.call("-n", plan.namespace, *change)
    for _ in range(plan.seconds + 120):
        status = plan.workload().get("status") or {}
        if status.get("restartedAt") == now and status.get("phase") == "Healthy":
            return
        plan.sleep(1)
    raise RestartError(f"the restart of {plan.name} did not end")


def measure(plan: Plan) -> list[str]:
    """Check the workload, measure twice and return every problem."""
    problems = limits(plan.workload())
    if problems:
        return problems
    try:
        _start(plan, "baseline")
        baseline = _finish(plan, "baseline")
        _start(plan, "restart")
        plan.sleep(WARM_UP)
        begin = time.monotonic()
        restart(plan)
        took = time.monotonic() - begin
        result = _finish(plan, "restart")
    finally:
        plan.call("delete", "namespace", NAMESPACE, "--ignore-not-found")
    print(f"baseline: {baseline}\nrestart:  {result} in {took:.0f} s")
    if took + WARM_UP > plan.seconds:
        problems.append("RR004 the restart took longer than the load; raise --seconds")
    return problems + verdict(baseline, result, plan.rate * plan.seconds)


def pinned_image(root: Path, name: str) -> str:
    """Return a pinned image of an add-on."""
    addons = yaml.safe_load((root / VERSIONS).read_text(encoding="utf-8"))["addons"]
    for addon in addons.values():
        for image in addon["images"]:
            if image["name"] == name:
                return f"{name}:{image['tag']}@{image['digest']}"
    raise RestartError(f"{VERSIONS} has no image {name}")


def _sample(
    name: str, image: str, unavailable: int, pod: Mapping[str, Any]
) -> list[Any]:
    meta = {"name": name, "namespace": SAMPLES}
    labels = {"app": name}
    rolling = {"maxUnavailable": unavailable, "maxSurge": 1}
    container = {"name": "web", "image": image, **pod}
    deployment = {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": meta,
        "spec": {
            "replicas": 1,
            "selector": {"matchLabels": labels},
            "strategy": {"type": "RollingUpdate", "rollingUpdate": rolling},
            "template": {
                "metadata": {"labels": labels},
                "spec": {"containers": [container]},
            },
        },
    }
    ports = [{"port": 80, "targetPort": 8080}]
    service = {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": meta,
        "spec": {"selector": labels, "ports": ports},
    }
    return [deployment, service]


def self_test(plan: Plan, image: str) -> list[str]:
    """Measure one good and two bad services; return what the harness missed."""
    server = "traefik --ping --ping.entrypoint=web --entrypoints.web.address=:8080"
    probe = {"httpGet": {"path": "/ping", "port": 8080}, "periodSeconds": 1}
    good = {
        "command": ["sh", "-c", f"exec {server}"],
        "readinessProbe": probe,
        "lifecycle": {"preStop": {"sleep": {"seconds": 5}}},
    }
    # Ready at once for Kubernetes, but it answers only after four seconds.
    early = {"command": ["sh", "-c", f"sleep 4; exec {server}"]}
    cases = {
        "good": (0, good, ()),
        "unavailable": (1, good, ("RR001",)),
        "early": (0, early, ("RR003",)),
    }
    items: list[Any] = [
        {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": SAMPLES}}
    ]
    for name, (unavailable, pod, _) in cases.items():
        items += _sample(name, image, unavailable, pod)
    text = json.dumps({"apiVersion": "v1", "kind": "List", "items": items})
    missed = []
    try:
        plan.call("apply", "-f", "-", stdin=text)
        ready = ("--for=condition=Available", "--timeout=120s", "deployment", "--all")
        plan.call("-n", SAMPLES, "wait", *ready)
        # `early` counts as available before it listens.
        plan.sleep(WARM_UP)
        for name, (_, _, rules) in cases.items():
            url = f"http://{name}.{SAMPLES}.svc.cluster.local/ping"
            print(f"case {name}")
            problems = measure(replace(plan, name=name, url=url))
            print("\n".join(problems) or "no problem")
            found = {problem.partition(" ")[0] for problem in problems}
            if not set(rules) <= found or (problems and not rules):
                missed.append(f"{name}: expected {rules or 'no problem'}, got {found}")
    finally:
        plan.call("delete", "namespace", SAMPLES, "--ignore-not-found")
    return missed


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--kubeconfig", type=Path, required=True)
    parser.add_argument("--image", default="", help="default: the pinned k6 image")
    parser.add_argument("--rate", type=int, default=20)
    parser.add_argument("--seconds", type=int, default=40)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("self-test", help="prove the harness on a disposable cluster")
    service = commands.add_parser("measure", help="restart one service under load")
    service.add_argument("--namespace", required=True)
    service.add_argument("--kind", choices=sorted(KINDS), default="rollout")
    service.add_argument("--name", required=True)
    service.add_argument("--url", required=True)
    service.add_argument("--allow-namespace", action="store_true")
    return parser


def _execute(args: argparse.Namespace, runner: Runner) -> list[str]:
    testing = args.command == "self-test"
    plan = Plan(
        kubeconfig=args.kubeconfig,
        namespace=SAMPLES if testing else args.namespace,
        kind="deployment" if testing else args.kind,
        name="" if testing else args.name,
        url="" if testing else args.url,
        image=args.image or pinned_image(args.root, "docker.io/grafana/k6"),
        rate=args.rate,
        seconds=args.seconds,
        runner=runner,
    )
    if testing:
        return self_test(plan, pinned_image(args.root, "docker.io/traefik"))
    return measure(plan)


def main(argv: Sequence[str] | None = None, runner: Runner = subprocess.run) -> int:
    """Run one command; return 1 when a request was lost or nothing was measured."""
    args = _parser().parse_args(argv)
    if args.command == "measure":
        if not args.namespace.endswith("-test") and not args.allow_namespace:
            print("error: the namespace is not one of test; see --allow-namespace")
            return 1
    try:
        problems = _execute(args, runner)
    except RestartError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    for problem in problems:
        print(problem)
    print("failed" if problems else "ok")
    return 1 if problems else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
