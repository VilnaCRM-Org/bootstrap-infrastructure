#!/usr/bin/env python3
"""Capability check S37.1: the shadow canary on the pinned versions (see README.md)."""

from __future__ import annotations

import argparse
import json
import re
import subprocess  # nosec B404 - fixed argument lists, no shell
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
ADDONS = HERE.parents[2] / "platform" / "addons"
NS = "website-test"
PROBE_NS = NS
PLUGIN = "argoproj-labs/gatewayAPI"
TOKEN = "X-Vilna-Shadow"
GUARD = {
    "type": "ExtensionRef",
    "extensionRef": {
        "group": "traefik.io",
        "kind": "Middleware",
        "name": "shadow-guard",
    },
}
STRIP = {"type": "RequestHeaderModifier", "requestHeaderModifier": {"remove": [TOKEN]}}
CRD_KINDS = (
    "ingressroutes ingressroutetcps ingressrouteudps middlewares middlewaretcps "
    "serverstransports serverstransporttcps tlsoptions tlsstores traefikservices"
).split()
RESULTS: list[tuple[str, str, bool, str]] = []


def run(args: list[str], stdin: str = "", check: bool = True) -> str:
    """Run one command and return its output; stop on an error unless told not to."""
    done = subprocess.run(  # nosec B603
        args, input=stdin, text=True, capture_output=True, check=False
    )
    if check and done.returncode:
        sys.exit(f"{' '.join(args[:6])}: {done.stderr.strip()[:600]}")
    return done.stdout + done.stderr


def kubectl(*args: str, stdin: str = "", check: bool = True) -> str:
    """Run kubectl against the cluster of KUBECONFIG."""
    return run(["kubectl", *args], stdin, check)


def get(kind: str, name: str, namespace: str = NS) -> dict[str, Any]:
    """Return one object."""
    return dict(json.loads(kubectl("get", kind, name, "-n", namespace, "-o", "json")))


def until(test: Callable[[], bool], seconds: int = 45) -> bool:
    """Wait until the test holds."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(1)
    return False


def record(key: str, what: str, passed: bool, seen: str) -> None:
    """Print and keep one result."""
    RESULTS.append((key, what, passed, seen))
    print(f"{'PASS' if passed else 'FAIL'} {key:4} {what}: {seen}", flush=True)


def ask(host: str, path: str = "/", *headers: str) -> tuple[int, str]:
    """Request through the edge; return the status and the headers and body."""
    extra = [part for header in headers for part in ("--header", header)]
    text = kubectl(
        "exec", "-n", PROBE_NS, "probe", "--", "wget", "-S", "-O-", "-T5",
        "--header", f"Host: {host}", *extra,
        f"http://traefik.edge.svc.cluster.local{path}", check=False,
    )  # fmt: skip
    status = re.search(r"HTTP/1\.1 (\d+)", text)
    return (int(status[1]) if status else 0), text


def revision(text: str) -> str:
    """Return the revision that answered."""
    found = re.search(r"^Name: (\S+)", text, re.M)
    return found[1] if found else "none"


def route(name: str, host: str, rules: list[dict[str, Any]]) -> dict[str, Any]:
    """Build an HTTPRoute at the edge."""
    return {
        "apiVersion": "gateway.networking.k8s.io/v1",
        "kind": "HTTPRoute",
        "metadata": {"name": name, "namespace": NS},
        "spec": {
            "parentRefs": [{"name": "edge", "namespace": "edge"}],
            "hostnames": [host],
            "rules": rules,
        },
    }


def service(
    name: str,
    host: str,
    steps: list[Any],
    whoami: str,
    filters: list[Any],
    managed: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Build one service: two Services, a Rollout and the route of its visitors."""
    labels = {"app": name}
    routing: dict[str, Any] = {
        "plugins": {PLUGIN: {"namespace": NS, "httpRoute": name}}
    }
    if managed:
        routing["managedRoutes"] = [{"name": item} for item in managed]
    probe = {"httpGet": {"path": "/health", "port": 8080}, "periodSeconds": 1}
    container = {
        "name": "app",
        "image": whoami,
        "args": ["--port=8080", "--name=v1"],
        "ports": [{"containerPort": 8080}],
        "readinessProbe": probe,
    }
    rollout = {
        "apiVersion": "argoproj.io/v1alpha1",
        "kind": "Rollout",
        "metadata": {"name": name, "namespace": NS},
        "spec": {
            "replicas": 2,
            "selector": {"matchLabels": labels},
            "template": {
                "metadata": {"labels": labels},
                "spec": {"terminationGracePeriodSeconds": 1, "containers": [container]},
            },
            "strategy": {
                "canary": {
                    "maxSurge": 1,
                    "maxUnavailable": 0,
                    "stableService": name,
                    "canaryService": f"{name}-canary",
                    "trafficRouting": routing,
                    "steps": steps,
                }
            },
        },
    }
    services = [
        {
            "apiVersion": "v1",
            "kind": "Service",
            "metadata": {"name": item, "namespace": NS},
            "spec": {"selector": labels, "ports": [{"name": "http", "port": 8080}]},
        }
        for item in (name, f"{name}-canary")
    ]
    backends = [
        {"name": name, "port": 8080, "weight": 100},
        {"name": f"{name}-canary", "port": 8080, "weight": 0},
    ]
    rules = [
        {
            "matches": [{"path": {"type": kind, "value": path}}],
            "filters": filters,
            "backendRefs": backends,
        }
        for kind, path in (("PathPrefix", "/"), ("Exact", "/exact"))
    ]
    return [*services, route(name, host, rules), rollout]


def edit_add_on(name: str, extra: list[str], tags_only: bool) -> list[dict[str, Any]]:
    """Render an add-on of this repository with its local values."""
    chart = ADDONS / name
    text = run(["helm", "template", name, str(chart), "-n", name, "--include-crds",
                "-f", str(chart / "values-local.yaml"), *extra])  # fmt: skip
    if tags_only:
        text = re.sub(r"(image: .*?)@sha256:[0-9a-f]{64}", r"\1", text)
    return [item for item in yaml.safe_load_all(text) if item]


def apply(items: list[dict[str, Any]]) -> None:
    """Apply objects, definitions first."""
    kubectl("apply", "--server-side", "--force-conflicts", "-f", "-",
            stdin=yaml.safe_dump_all(items))  # fmt: skip


def install(args: argparse.Namespace) -> None:
    """Install the edge and Argo Rollouts, with the CRD provider of Traefik on."""
    for name in ("edge", NS, "holding-page", "argo-rollouts"):
        kubectl("create", "namespace", name, check=False)
    edge = edit_add_on("edge", ["--set", "enabled=true"], args.tags_only)
    rollouts = edit_add_on("argo-rollouts", args.rollouts_set, args.tags_only)
    items = [i for i in edge + rollouts if i["kind"] != "NetworkPolicy"]
    for item in items:
        if (
            item["kind"] == "ClusterRole"
            and item["metadata"]["name"] == "edge-traefik-test"
        ):
            item["rules"].append(
                {
                    "apiGroups": ["traefik.io"],
                    "resources": CRD_KINDS,
                    "verbs": ["list", "watch"],
                }
            )
        if item["kind"] == "Deployment" and item["metadata"]["name"] == "traefik":
            item["spec"]["template"]["spec"]["containers"][0]["args"] += [
                "--providers.kubernetescrd",
                f"--providers.kubernetescrd.namespaces={NS}",
                "--providers.kubernetescrd.disableClusterScopeResources=true",
            ]
    for name in (NS, "holding-page"):
        items.append(
            {
                "apiVersion": "rbac.authorization.k8s.io/v1",
                "kind": "RoleBinding",
                "metadata": {"name": "edge-traefik", "namespace": name},
                "roleRef": {
                    "apiGroup": "rbac.authorization.k8s.io",
                    "kind": "ClusterRole",
                    "name": "edge-traefik-test",
                },
                "subjects": [
                    {"kind": "ServiceAccount", "name": "traefik", "namespace": "edge"}
                ],
            }
        )
    definitions = [i for i in items if i["kind"] == "CustomResourceDefinition"]
    for path in sorted(args.traefik_crds.glob("traefik.io_*.yaml")):
        definitions += [i for i in yaml.safe_load_all(path.read_text("utf-8")) if i]
    apply(definitions)
    kubectl("wait", "--for=condition=Established", "crd", "--all", "--timeout=60s")
    apply([i for i in items if i["kind"] != "CustomResourceDefinition"])


def scene(args: argparse.Namespace) -> None:
    """Install the guard and the services."""
    text = (HERE / "scene.yaml").read_text("utf-8")
    text = text.replace("TRAEFIK_IMAGE", args.traefik_image).replace(
        "WHOAMI_IMAGE", args.whoami
    )
    items = [i for i in yaml.safe_load_all(text) if i]
    header = {
        "setHeaderRoute": {
            "name": "shadow",
            "match": [{"headerName": TOKEN, "headerValue": {"regex": ".+"}}],
        }
    }
    mirror = {
        "setMirrorRoute": {
            "name": "mirror",
            "percentage": 100,
            "match": [{"path": {"prefix": "/"}}],
        }
    }
    one = {"setCanaryScale": {"replicas": 1}}
    grow = {"setCanaryScale": {"matchTrafficWeight": True}}
    undecided = {"analysis": {"templates": [{"templateName": "undecided"}]}}
    hold: dict[str, Any] = {"pause": {}}
    static = [one, hold, grow, {"setWeight": 50}, hold]
    items += service("static", "vilnacrmtest.com", static, args.whoami, [STRIP])
    match = [{"type": "RegularExpression", "name": TOKEN, "value": ".+"}]
    cookie = [
        {"type": "RegularExpression", "name": "Cookie", "value": "(^|; )qa=1(;|$)"}
    ]
    paths = ({"type": "PathPrefix", "value": "/"}, {"type": "Exact", "value": "/exact"})
    canary = [{"name": "static-canary", "port": 8080}]
    items.append(
        route(
            "static-shadow",
            "vilnacrmtest.com",
            [
                {
                    "matches": [{"path": path, "headers": match} for path in paths],
                    "filters": [GUARD, STRIP],
                    "backendRefs": canary,
                },
                {
                    "matches": [
                        {
                            "path": {"type": "Exact", "value": "/cookie"},
                            "headers": cookie,
                        }
                    ],
                    "backendRefs": canary,
                },
            ],
        )
    )
    www = "www.vilnacrmtest.com"
    items += service(
        "plugin", www, [one, header, hold], args.whoami, [GUARD, STRIP], ["shadow"]
    )
    items += service(
        "mirror", "mirror.invalid", [one, mirror, hold], args.whoami, [], ["mirror"]
    )
    items += service(
        "undecided", "undecided.invalid", [one, undecided, hold], args.whoami, []
    )
    apply(items)
    for name in ("static", "plugin", "mirror", "undecided"):
        if not until(lambda name=name: phase(name) == "Healthy", 90):  # type: ignore[misc]
            sys.exit(f"the first revision of {name} is not healthy: {phase(name)}")
    kubectl("wait", "--for=condition=Ready", "pod", "--all", "-n", NS, "--timeout=60s")


def phase(name: str) -> str:
    """Return the phase of a Rollout."""
    return str(get("rollout", name).get("status", {}).get("phase", ""))


def at(name: str, step: int) -> bool:
    """Whether a Rollout is paused at a step."""
    status = get("rollout", name)["status"]
    return status.get("phase") == "Paused" and status.get("currentStepIndex") == step


def release(name: str, version: str) -> None:
    """Start a new revision."""
    path = "/spec/template/spec/containers/0/args"
    change = [
        {"op": "replace", "path": path, "value": ["--port=8080", f"--name={version}"]}
    ]
    kubectl("patch", "rollout", name, "-n", NS, "--type=json", "-p", json.dumps(change))


def status_patch(name: str, status: dict[str, Any]) -> None:
    """Change the status, as `kubectl argo rollouts abort` and `promote` do."""
    kubectl("patch", "rollout", name, "-n", NS, "--subresource=status", "--type=merge",
            "-p", json.dumps({"status": status}))  # fmt: skip


def selector(name: str) -> str:
    """Return the revision that a Service selects."""
    return str(
        get("service", name)["spec"]["selector"].get("rollouts-pod-template-hash")
    )


def pods(name: str, revision_hash: str) -> int:
    """Count the pods of one revision."""
    label = f"app={name},rollouts-pod-template-hash={revision_hash}"
    listing = json.loads(kubectl("get", "pods", "-n", NS, "-l", label, "-o", "json"))
    return sum("deletionTimestamp" not in item["metadata"] for item in listing["items"])


def check_static() -> None:
    """The static route of the chart (S37.7)."""
    host = "vilnacrmtest.com"
    good = f"{TOKEN}: lab-current"
    release("static", "v2")
    record(
        "C1",
        "setCanaryScale holds at weight 0",
        until(lambda: at("static", 1)),
        "paused at 1",
    )
    until(lambda: revision(ask(host, "/", good)[1]) == "v2", 15)
    status = get("rollout", "static")["status"]
    count = pods("static", status["currentPodHash"])
    record("C1b", "one canary pod takes no visitors", count == 1, f"{count} canary pod")
    seen = {revision(ask(host)[1]) for _ in range(8)}
    record("C2", "visitors stay on stable", seen == {"v1"}, str(sorted(seen)))
    for token in ("lab-current", "lab-previous"):
        code, text = ask(host, "/", f"{TOKEN}: {token}")
        clean = TOKEN.lower() not in text.lower()
        passed = code == 200 and revision(text) == "v2" and clean
        seen_ = f"{code} {revision(text)}, token {'removed' if clean else 'LEAKED'}"
        record("C3", f"a valid token ({token}) reaches the canary", passed, seen_)
    code, text = ask(host, "/exact", good)
    record(
        "C4",
        "an exact path does not win over the shadow",
        revision(text) == "v2",
        str(code),
    )
    code, text = ask(host, "/", f"{TOKEN}: wrong")
    record("C5", "a wrong token gets 403", code == 403, str(code))
    code, text = ask(host, "/cookie", "Cookie: a=b; qa=1")
    other = revision(ask(host, "/cookie", "Cookie: qa=10")[1])
    passed = (revision(text), other) == ("v2", "v1")
    record(
        "C6",
        "a cookie can be matched",
        passed,
        f"{revision(text)}, other value {other}",
    )
    kubectl("scale", "deploy/shadow-guard", "-n", "edge", "--replicas=0")
    until(lambda: ask(host, "/", good)[0] >= 500, 20)
    code, _ = ask(host, "/", good)
    visitors = ask(host)[0]
    passed = code >= 500 and visitors == 200
    record(
        "C7",
        "without the guard only the shadow fails",
        passed,
        f"{code}, visitors {visitors}",
    )
    kubectl("scale", "deploy/shadow-guard", "-n", "edge", "--replicas=1")
    status_patch("static", {"pauseConditions": None})
    reached = until(lambda: at("static", 4))
    weights = [
        ref["weight"]
        for ref in get("httproute", "static")["spec"]["rules"][0]["backendRefs"]
    ]
    record(
        "C8",
        "matchTrafficWeight returns to the weights",
        reached and weights == [50, 50],
        str(weights),
    )
    stable = get("rollout", "static")["status"]["stableRS"]
    status_patch("static", {"abort": True})
    back = until(lambda: selector("static-canary") == stable)
    record(
        "C9",
        "after an abort the canary Service selects stable",
        back,
        f"selects {stable}",
    )
    until(lambda: revision(ask(host, "/", good)[1]) == "v1", 20)
    code, text = ask(host, "/", good)
    record(
        "C10",
        "after an abort the static route answers",
        code == 200,
        f"{code} {revision(text)}",
    )


def check_plugin() -> None:
    """The header route of the plugin (S37.6)."""
    host = "www.vilnacrmtest.com"
    release("plugin", "v2")
    reached = until(lambda: at("plugin", 2))
    rules = get("httproute", "plugin")["spec"]["rules"]
    added = [rule for rule in rules if rule["matches"][0].get("headers")]
    record(
        "P1",
        "setHeaderRoute adds rules",
        reached and bool(added),
        f"{len(added)} of {len(rules)}",
    )
    until(lambda: revision(ask(host, "/", f"{TOKEN}: lab-current")[1]) == "v2", 15)
    text = ask(host, "/", f"{TOKEN}: lab-current")[1]
    record(
        "P2",
        "the header route reaches the canary",
        revision(text) == "v2",
        revision(text),
    )
    copied = bool(added) and all(
        rule.get("filters") == [GUARD, STRIP] for rule in added
    )
    record(
        "P3", "it only copies the filters of the visitors", copied, f"copied: {copied}"
    )
    code = ask(host)[0]
    record(
        "P4",
        "so the guard on it also refuses visitors",
        code == 403,
        f"visitor gets {code}",
    )
    status_patch("plugin", {"abort": True})
    gone = until(
        lambda: (
            len(get("httproute", "plugin")["spec"]["rules"]) == len(rules) - len(added)
        )
    )
    record(
        "P5",
        "an abort removes the header route",
        gone,
        "removed" if gone else "left over",
    )


def check_mirror() -> None:
    """Mirroring (S37.9)."""
    before = get("httproute", "mirror")["spec"]
    release("mirror", "v2")
    reached = until(lambda: at("mirror", 2))
    same = get("httproute", "mirror")["spec"] == before
    seen = "step passes, route unchanged" if reached and same else "changed or stuck"
    record("M1", "the plugin ignores setMirrorRoute silently", reached and same, seen)
    path = {"type": "Exact", "value": "/mirrored"}
    target = {"backendRef": {"name": "mirror-target", "port": 8080}}
    rule = {
        "matches": [{"path": path}],
        "filters": [{"type": "RequestMirror", "requestMirror": target}],
        "backendRefs": [{"name": "static", "port": 8080}],
    }
    apply([route("native-mirror", "vilnacrmtest.com", [rule])])

    def mirrored() -> bool:
        ask("vilnacrmtest.com", "/mirrored")
        return "/mirrored" in kubectl("logs", "mirror-target", "-n", NS)

    passed = until(mirrored, 20)
    record(
        "M2",
        "the edge itself honours RequestMirror",
        passed,
        "copy received" if passed else "no copy",
    )
    kubectl("delete", "httproute", "native-mirror", "-n", NS)


def check_analysis() -> None:
    """An inconclusive analysis pauses (S37.4)."""
    release("undecided", "v2")
    paused = until(lambda: phase("undecided") == "Paused")
    status = get("rollout", "undecided")["status"]
    reasons = [item["reason"] for item in status.get("pauseConditions") or []]
    passed = (
        paused and reasons == ["InconclusiveAnalysisRun"] and not status.get("abort")
    )
    record("A1", "an inconclusive analysis pauses, no abort", passed, str(reasons))


def check_listener() -> None:
    """Validation before the route is chosen (GEP-5224)."""
    gateway = get("gateway", "edge", "edge")
    gateway["spec"]["listeners"][0]["filters"] = {"requests": [GUARD]}
    gateway["metadata"].pop("managedFields", None)
    text = kubectl("replace", "--dry-run=server", "--validate=strict", "-f", "-",
                   stdin=json.dumps(gateway), check=False)  # fmt: skip
    refused = "unknown field" in text
    record(
        "L1",
        "listener filters are not in the pinned channel",
        refused,
        "unknown field" if refused else text[:200],
    )


def guard_context(wanted: str) -> None:
    """Refuse every cluster that is not a throwaway one."""
    current = kubectl("config", "current-context").strip()
    if current != wanted or not re.search(r"lab|k3d|spike", current):
        sys.exit(
            f"refusing: the current context is {current!r}; use a throwaway cluster"
        )


def summary() -> int:
    """Print the count and return the exit code."""
    failed = sum(not row[2] for row in RESULTS)
    print(f"{len(RESULTS) - failed} of {len(RESULTS)} checks passed")
    return 1 if failed else 0


def main() -> int:
    """Install, run every check and write the report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context", required=True, help="must be the current context")
    parser.add_argument("--traefik-crds", type=Path, required=True)
    parser.add_argument("--traefik-image", default="docker.io/traefik:v3.8.3")
    parser.add_argument("--whoami", default="ghcr.io/traefik/whoami:v1.11.0")
    parser.add_argument("--tags-only", action="store_true", help="drop image digests")
    parser.add_argument("--rollouts-set", nargs="*", default=[])
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    guard_context(args.context)
    install(args)
    scene(args)
    for check in (
        check_static,
        check_plugin,
        check_mirror,
        check_analysis,
        check_listener,
    ):
        check()
    if args.report:
        rows = [
            dict(zip(("id", "what", "passed", "seen"), row, strict=True))
            for row in RESULTS
        ]
        args.report.write_text(json.dumps(rows, indent=2) + "\n", "utf-8")
    return summary()


if __name__ == "__main__":
    raise SystemExit(main())
