#!/usr/bin/env python3
"""Releases the real website chart with the shadow canary in a test cluster (S37.7).

It installs the charts of this repository with the switches of docs/shadow-canary.md on:
the edge with its guard, the namespaces of the tenants with their NetworkPolicies, and
the chart of the website from a checkout. README.md has the preparation. Two differences
from a real environment: a rendered Secret replaces the SealedSecret, and without
--github the analysis has no metric `github-verify`, which needs the plugin. With
--self-heal Argo CD delivers every version from Git, set up like our Applications.
"""

from __future__ import annotations

import argparse
import functools
import json
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import prove
import yaml
from prove import apply, ask, get, kubectl, phase, record, run, status_patch, until

ROOT = Path(__file__).resolve().parents[3]
PLATFORM = ROOT / "platform"
NS = "website-test"
HOST = "vilnacrmtest.com"
CONFIG = "/layout/runtime-config.js"
TOKENS = {
    "verify-shadow-current": "a" * 64,
    "verify-shadow-previous": "b" * 64,
    "qa-agents-shadow-current": "c" * 64,
    "qa-agents-synthetic-current": "d" * 64,
}
SHADOW = "X-Vilna-Shadow: "
SYNTHETIC = "X-Vilna-Synthetic: "


def helm(
    name: str, chart: Path, namespace: str, *values: Path, **extra: Any
) -> list[Any]:
    """Render a chart; ``extra`` are values on top of the files."""
    with tempfile.NamedTemporaryFile("w", suffix=".yaml") as last:
        yaml.safe_dump(extra, last)
        last.flush()
        files = [part for path in (*values, last.name) for part in ("-f", str(path))]
        text = run(
            [
                "helm",
                "template",
                name,
                str(chart),
                "-n",
                namespace,
                "--include-crds",
                *files,
            ]
        )
    items = [item for item in yaml.safe_load_all(text) if item]
    for item in items:
        if item["kind"] not in cluster_kinds():
            item["metadata"].setdefault("namespace", namespace)
    return items


@functools.cache
def cluster_kinds() -> set[str]:
    """Kinds without a namespace."""
    text = kubectl("api-resources", "--namespaced=false", "--no-headers")
    return {line.split()[-1] for line in text.splitlines()} | {
        "CustomResourceDefinition"
    }


def unseal(item: dict[str, Any], tokens: dict[str, str]) -> dict[str, Any]:
    """The Secret that the Sealed Secrets controller makes of the SealedSecret."""
    text = item["spec"]["template"]["data"]["guard.yaml"]
    # In front of the rules is only the definition of `token`, which checks the form.
    text = text[text.index("http:") :]
    text = re.sub(
        r'\{\{ template "token" \(index \. "([^"]+)"\) \}\}',
        lambda m: tokens[m[1]],
        text,
    )
    if "{{" in text:
        sys.exit("the template of the SealedSecret changed; adapt unseal()")
    return {"apiVersion": "v1", "kind": "Secret", "metadata": item["metadata"],
            "stringData": {"guard.yaml": text}}  # fmt: skip


def edge(args: argparse.Namespace, tokens: dict[str, str]) -> list[Any]:
    chart = PLATFORM / "addons/edge"
    address = kubectl(
        "get",
        "nodes",
        "-o",
        'jsonpath={.items[0].status.addresses[?(@.type=="InternalIP")].address}',
    )
    spaces = {"namespaces": [NS]}
    sealed = {
        name: {"current": "AgA"} for name in ("qa-agents-shadow", "qa-agents-synthetic")
    }
    if "verify-shadow-previous" in tokens:
        sealed["verify-shadow"] = {"current": "AgA", "previous": "AgA"}
    items = helm(
        "edge", chart, "edge",
        chart / "values-test.yaml", chart / "tests/values/shadow.yaml",
        apiServer={"cidrs": [f"{address}/32"]},
        shadow={**spaces, "replicas": 1, "tokens": sealed},
        traefik={"providers": {"kubernetesCRD": spaces}, "deployment": {"replicas": 1}},
    )  # fmt: skip
    items = [unseal(i, tokens) if i["kind"] == "SealedSecret" else i for i in items]
    for item in items:
        if item["kind"] == "Deployment":
            item["spec"]["template"]["spec"]["containers"][0]["image"] = (
                args.traefik_image
            )
    return items


def website(
    args: argparse.Namespace, version: str, smoke: str = "VilnaCRM"
) -> list[Any]:
    """The chart of the website for test, with the library chart of this checkout."""
    source = args.website / "deploy/chart"
    released = yaml.safe_load((source / "release.yaml").read_text("utf-8"))["image"][
        "digest"
    ]
    with tempfile.TemporaryDirectory() as folder:
        chart = Path(folder) / "website"
        shutil.copytree(source, chart)
        (chart / "Chart.lock").unlink(missing_ok=True)
        meta = yaml.safe_load((chart / "Chart.yaml").read_text("utf-8"))
        library = ROOT / "charts/vilna-service"
        pin = yaml.safe_load((library / "Chart.yaml").read_text("utf-8"))["version"]
        meta["dependencies"][0]["version"] = pin
        (chart / "Chart.yaml").write_text(yaml.safe_dump(meta), "utf-8")
        shutil.copytree(library, chart / "charts/vilna-service")
        shadow = {
            "enabled": True,
            "route": "static",
            "verify": {"repository": "VilnaCRM-Org/website"},
            "smoke": {
                "content": smoke,
                "headers": {"Content-Type": "text/html; charset=utf-8"},
            },
        }
        values = {
            "image": {"digest": released},
            # The store of the metrics is not here.
            "analysis": {"enabled": False},
            "syntheticLoad": {"enabled": False, "continuous": False},
            "canary": {
                "shadow": shadow,
                "steps": [{"pause": {}}, {"setWeight": 50}, {"pause": {}}],
            },
        }
        items = helm(
            "website", chart, NS, chart / "values-test.yaml",
            **{"vilna-service": values, "runtimeConfig": {"graphqlApiUrl": f"https://{version}.vilnacrmtest.com/graphql"}},
        )  # fmt: skip
    for item in items:
        if item["metadata"]["name"] == "shadow-verify" and not args.github:
            item["spec"]["metrics"] = [
                m for m in item["spec"]["metrics"] if m["name"] == "smoke"
            ]
    return items


def answer(path: str = CONFIG, *headers: str) -> str:
    """Status and version of an answer of the public host."""
    status, text = ask(HOST, path, *headers)
    found = re.search(r"https://(v[0-9]+)\.vilnacrmtest", text)
    return f"{status} {found[1] if found else '-'}"


def runs() -> list[str]:
    """The phases of the AnalysisRuns, oldest first."""
    order = "--sort-by=.metadata.creationTimestamp"
    text = kubectl("get", "analysisruns", "-n", NS, order, "-o", "json")
    return [
        item.get("status", {}).get("phase", "") for item in json.loads(text)["items"]
    ]


def step() -> int:
    return int(get("rollout", "website", NS)["status"].get("currentStepIndex", -1))


def expect(
    key: str, what: str, wanted: dict[tuple[str, ...], str], path: str = CONFIG
) -> None:
    """Record whether every combination of headers gets the wanted answer."""
    until(lambda: all(answer(path, *h) == w for h, w in wanted.items()), 20)
    seen = {headers: answer(path, *headers) for headers in wanted}
    record(
        key,
        what,
        seen == wanted,
        json.dumps([f"{' + '.join(k)[:40]} -> {v}" for k, v in seen.items()]),
    )


def deliver(args: argparse.Namespace, version: str, **options: str) -> None:
    """Bring a version into the cluster: by hand, or by a commit that Argo CD syncs."""
    items = website(args, version, **options)
    if not args.self_heal:
        apply(items)
        return
    commit = (
        "cat > app.yaml && git add -A && git commit -qm release && git rev-parse HEAD"
    )
    pod = (
        "exec",
        "-i",
        "-n",
        "argocd",
        "git",
        "--",
        "sh",
        "-ec",
        f"cd /tmp/git/site; {commit}",
    )
    revision = kubectl(*pod, stdin=yaml.safe_dump_all(items)).split()[-1]
    note = "argocd.argoproj.io/refresh=normal"
    kubectl("annotate", "application", "website", "-n", "argocd", "--overwrite", note)

    def synced() -> bool:
        status = get("application", "website", "argocd").get("status", {})
        return (
            status.get("operationState", {}).get("syncResult", {}).get("revision")
            == revision
        )

    if not until(synced, 180):
        sys.exit("Argo CD does not sync the version")


def argocd() -> None:
    """Argo CD with a small Git server beside it, and the Application of the website."""
    kubectl("create", "namespace", "argocd", check=False)
    chart = PLATFORM / "addons/argocd"
    items = helm("argocd", chart, "argocd", chart / "values-local.yaml")
    items = [i for i in items if i["kind"] != "NetworkPolicy"]
    # The images are imported by their tag.
    items = yaml.safe_load(
        re.sub(r"(image: \S+)@sha256:[0-9a-f]{64}", r"\1", yaml.safe_dump(items))
    )
    apply([i for i in items if i["kind"] == "CustomResourceDefinition"])
    kubectl("wait", "--for=condition=Established", "crd", "--all", "--timeout=60s")
    apply(items)
    image = next(
        i["spec"]["template"]["spec"]["containers"][0]["image"]
        for i in items
        if i["kind"] == "StatefulSet"
    )
    serve = (
        "export HOME=/tmp; git config --global user.name lab; "
        "git config --global user.email lab@example.test; "
        "git init -qb main /tmp/git/site; "
        "exec git daemon --base-path=/tmp/git --export-all --reuseaddr"
    )
    labels = {"app": "git"}
    meta = {"name": "git", "namespace": "argocd"}
    pod = {
        "apiVersion": "v1", "kind": "Pod", "metadata": {**meta, "labels": labels},
        "spec": {"containers": [{
            "name": "git", "image": image, "command": ["sh", "-c", serve],
            "env": [{"name": "HOME", "value": "/tmp"}],
        }]},
    }  # fmt: skip
    service = {
        "apiVersion": "v1", "kind": "Service", "metadata": meta,
        "spec": {"selector": labels, "ports": [{"port": 9418}]},
    }  # fmt: skip
    apply([pod, service])
    kubectl(
        "wait", "--for=condition=Ready", "pod/git", "-n", "argocd", "--timeout=120s"
    )
    for part in ("deploy/argocd-repo-server", "sts/argocd-application-controller"):
        kubectl("rollout", "status", part, "-n", "argocd", "--timeout=120s")
    # The settings that our Applications have.
    text = (PLATFORM / "applicationsets/services.yaml").read_text("utf-8")
    ours = yaml.safe_load(text)["spec"]["template"]["spec"]
    # Without its web server Argo CD makes no project `default`.
    project = {
        "apiVersion": "argoproj.io/v1alpha1", "kind": "AppProject",
        "metadata": {"name": "lab", "namespace": "argocd"},
        "spec": {
            "sourceRepos": ["*"],
            "destinations": [{"server": "*", "namespace": NS}],
        },
    }  # fmt: skip
    apply([project])
    apply([{
        "apiVersion": "argoproj.io/v1alpha1", "kind": "Application",
        "metadata": {"name": "website", "namespace": "argocd"},
        "spec": {
            "project": "lab",
            "source": {
                "repoURL": "git://git.argocd.svc/site",
                "targetRevision": "main", "path": ".",
            },
            "destination": {"server": ours["destination"]["server"], "namespace": NS},
            "ignoreDifferences": ours["ignoreDifferences"],
            "syncPolicy": ours["syncPolicy"],
        },
    }])  # fmt: skip


def check_self_heal(releases: int) -> None:
    """Argo CD synced each version once and has undone nothing of Argo Rollouts."""
    status = get("application", "website", "argocd")["status"]
    seen = (status["sync"]["status"], len(status["history"]))
    record(
        "R14",
        "Argo CD with self-heal on has undone nothing of the canary",
        seen == ("Synced", releases),
        f"{seen[0]}, {seen[1]} syncs for {releases} versions",
    )


def install(args: argparse.Namespace) -> None:
    crds = [i for path in sorted(args.traefik_crds.glob("traefik.io_*.yaml"))
            for i in yaml.safe_load_all(path.read_text("utf-8")) if i]  # fmt: skip
    apply(crds)
    for name in ("edge", "holding-page"):
        kubectl("create", "namespace", name, check=False)
    page = PLATFORM / "addons/holding-page"
    page_items = helm("holding-page", page, "holding-page", page / "values-test.yaml")
    # Traefik serves nothing until it may read every namespace that it watches.
    apply([i for i in page_items if i["kind"] == "RoleBinding"])
    classes = helm("argocd", PLATFORM / "addons/argocd", "argocd")
    apply([i for i in classes if i["kind"] == "PriorityClass"])
    policies = PLATFORM / "addons/admission-policies"
    images = {"smokeNamespaces": [NS]}
    reaper = {
        "name": "inconclusive-reaper",
        "role": "Role/inconclusive-reaper",
        "account": "argo-rollouts/inconclusive-reaper",
        "namespaces": [NS],
    }
    values = policies / "values-test.yaml"
    extra = {"images": images, "environmentBindings": [reaper]}
    apply(helm("admission-policies", policies, "default", values, **extra))
    for tenant in ("website", "crm"):
        file = PLATFORM / f"tenancy/tenants/{tenant}.yaml"
        on = {"shadow": {"test": tenant == "website", "prod": False}}
        apply(helm(f"tenancy-{tenant}", PLATFORM / "tenancy", tenant, file, tenant=on))
    kubectl("create", "namespace", "argo-rollouts", check=False)
    rollouts = prove.edit_add_on("argo-rollouts", args.rollouts_set, True)
    if args.github:
        # The controller with the plugin is there already; only the access is missing.
        rollouts = [
            i
            for i in rollouts
            if i["kind"] != "Deployment" and i["kind"] != "ConfigMap"
        ]
    # Its policy names the address of the API server of the local cluster.
    items = edge(args, TOKENS) + [i for i in rollouts if i["kind"] != "NetworkPolicy"]
    apply([i for i in items if i["kind"] == "CustomResourceDefinition"])
    kubectl("wait", "--for=condition=Established", "crd", "--all", "--timeout=60s")
    apply([i for i in items if i["kind"] != "CustomResourceDefinition"])
    # Outside the policies of the namespace of the service, like the tunnel.
    labels = {"app.kubernetes.io/name": "cloudflared"}
    image = "mirror.gcr.io/library/busybox:1.37"
    probe = {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": "probe", "namespace": "cloudflared", "labels": labels},
        "spec": {
            "containers": [
                {"name": "probe", "image": image, "command": ["sleep", "100000"]}
            ]
        },
    }
    kubectl("create", "namespace", "cloudflared", check=False)
    apply([probe])
    if args.self_heal:
        argocd()
    deliver(args, "v1")
    kubectl("rollout", "status", "deploy", "-n", "edge", "--timeout=90s")
    if not until(lambda: phase("website") == "Healthy", 90):
        sys.exit(f"the first version is not healthy: {phase('website')}")


def check_admission(args: argparse.Namespace) -> None:
    """The admission policies admit the smoke Job of the chart, and nothing near it."""
    found = [i for i in website(args, "v1") if i["metadata"]["name"] == "shadow-verify"]
    metric = next(m for m in found[0]["spec"]["metrics"] if m["name"] == "smoke")
    good = metric["provider"]["job"]["spec"]
    pod = good["template"]["spec"]
    first = pod["containers"][0]
    labels = good["template"]["metadata"]["labels"]
    env = [e for e in first["env"] if e["name"] != "SMOKE_TARGET"]
    other = {"name": "SMOKE_TARGET", "value": "http://crm-canary.crm-test:80"}
    twice = [first, {**first, "name": "b"}]
    volumes = [
        {"name": "smoke", "secret": {"secretName": "a"}},
        {"name": "tmp", "emptyDir": {}},
    ]

    def container(**change: Any) -> dict[str, Any]:
        return {"spec": {**pod, "containers": [{**first, **change}]}}

    def label(**change: str) -> dict[str, Any]:
        found = {k.replace("_", "/"): v for k, v in change.items()}
        return {"metadata": {"labels": {**labels, **found}}}

    changes: dict[str, Any] = {
        "as rendered": {},
        "arguments": container(args=["version"]),
        "command": container(command=["sh"]),
        "target": container(env=[*env, other]),
        "second target": container(env=[*first["env"], other]),
        "two containers": {"spec": {**pod, "containers": twice}},
        "token": {"spec": {**pod, "automountServiceAccountToken": True}},
        "secret": {"spec": {**pod, "volumes": volumes}},
        "class": {"spec": {**pod, "priorityClassName": "vilna-prod"}},
        "egress label": label(**{"vilna.io_egress-external": "true"}),
        "load label": label(**{"vilna.io_egress-synthetic-load": "true"}),
        "service name": label(**{"app.kubernetes.io_name": "website"}),
    }  # fmt: skip
    seen = {}
    for name, change in changes.items():
        job = {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {"name": "probe", "namespace": NS},
            "spec": {**good, "template": {**good["template"], **change}},
        }
        user = "system:serviceaccount:argo-rollouts:argo-rollouts"
        text = kubectl(
            "create", "--dry-run=server", "--as", user, "-f", "-",
            stdin=json.dumps(job), check=False,
        )  # fmt: skip
        denied = "ValidatingAdmissionPolicy" in text and "denied request" in text
        seen[name] = "denied" if denied else "created" if "created" in text else text
    wanted = {n: "created" if n == "as rendered" else "denied" for n in changes}
    record("R12", "only the smoke Job is admitted", seen == wanted, json.dumps(seen))


def check(args: argparse.Namespace) -> None:
    current, previous = (
        SHADOW + TOKENS[f"verify-shadow-{name}"] for name in ("current", "previous")
    )
    qa, synthetic = SHADOW + "c" * 64, SYNTHETIC + "d" * 64
    # A kubelet needs up to 90 seconds for a changed Secret of an earlier run.
    until(lambda: answer(CONFIG, previous).startswith("200"), 120)
    expect("R1", "outside a canary every valid request gets stable", {
        (): "200 v1", (current,): "200 v1", (synthetic,): "200 v1",
        (SHADOW + "e" * 64,): "403 -"})  # fmt: skip

    deliver(args, "v2")
    waiting = until(lambda: step() == 3, 120)
    record(
        "R2",
        "the smoke passes and the canary waits at weight 0",
        waiting,
        f"step {step()}, {phase('website')}",
    )
    if not waiting:
        return
    expect("R3", "only a valid shadow token reaches the canary", {
        (): "200 v1", (current,): "200 v2", (previous,): "200 v2", (qa,): "200 v2",
        (synthetic,): "200 v1", (qa, synthetic): "200 v2",
        (SHADOW + "e" * 64,): "403 -", (SYNTHETIC + "e" * 64,): "403 -",
        # A token of one class is none of the other.
        (SHADOW + "d" * 64,): "403 -", (SYNTHETIC + "c" * 64,): "403 -"})  # fmt: skip
    _, text = ask(HOST, "/", current)
    # wget hides the headers of an error, so this request is written by hand.
    request = f"GET / HTTP/1.1\\r\\nHost: {HOST}\\r\\n{SHADOW}{'e' * 64}\\r\\n"
    refused = kubectl(
        "exec", "-n", prove.PROBE_NS, "probe", "--", "sh", "-c",
        f"(printf '{request}Connection: close\\r\\n\\r\\n'; sleep 2) | "
        "nc -w 3 traefik.edge.svc.cluster.local 80",
        check=False,
    )  # fmt: skip
    kept = "content-security-policy" in text.lower()
    kept = kept and "no-store" in text and " 403 " in refused
    kept = kept and "no-store" in refused
    record(
        "R4",
        "no shadow answer or refusal is cached, the service headers stay",
        kept,
        "",
    )

    rotated = {k: v for k, v in TOKENS.items() if k.startswith("verify")}
    rotated |= {"verify-shadow-current": "f" * 64, "verify-shadow-previous": "a" * 64}
    rotated |= {
        "qa-agents-shadow-current": "c" * 64,
        "qa-agents-synthetic-current": "d" * 64,
    }
    restarts = kubectl(
        "get", "pods", "-n", "edge", "-o", "jsonpath={.items[*].metadata.uid}"
    )
    apply([i for i in edge(args, rotated) if i["kind"] == "Secret"])
    until(lambda: answer(CONFIG, SHADOW + "f" * 64) == "200 v2", 150)
    expect("R5", "a rotation arrives, the oldest token ends, the others stay", {
        (SHADOW + "f" * 64,): "200 v2", (current,): "200 v2", (previous,): "403 -",
        (qa,): "200 v2"})  # fmt: skip
    same = (
        kubectl("get", "pods", "-n", "edge", "-o", "jsonpath={.items[*].metadata.uid}")
        == restarts
    )
    record("R6", "the rotation restarted no pod of the edge", same, "")

    status_patch("website", {"pauseConditions": None})
    until(lambda: step() == 6, 60)
    weights = [
        ref.get("weight")
        for ref in get("httproute", "website", NS)["spec"]["rules"][0]["backendRefs"]
    ]
    record(
        "R7",
        "after the verification the visitors get their share",
        weights == [50, 50],
        str(weights),
    )
    if args.self_heal:
        # Longer than the wait of the self-heal, and with a comparison in between.
        time.sleep(30)
        rules = get("httproute", "website", NS)["spec"]["rules"]
        kept = [ref.get("weight") for ref in rules[0]["backendRefs"]]
        record(
            "R7", "and Argo CD leaves these weights alone", kept == [50, 50], str(kept)
        )
    for name in ("website-shadow", "website-qa"):
        refs = get("httproute", name, NS)["spec"]["rules"][0]["backendRefs"]
        record(
            "R8",
            f"Argo Rollouts leaves {name} alone",
            len(refs) == 1,
            str([r["name"] for r in refs]),
        )
    status_patch("website", {"abort": True})
    until(lambda: phase("website") == "Degraded", 60)
    expect(
        "R9",
        "after an abort nobody reaches the canary",
        {(): "200 v1", (current,): "200 v1"},
    )

    deliver(args, "v3", smoke="a text that the site does not have")
    until(lambda: len(runs()) == 2 and runs()[1] not in ("", "Pending", "Running"), 120)
    failed = until(lambda: phase("website") == "Degraded", 30)
    passed = failed and runs()[1:] == ["Failed"]
    record("R10", "a failing smoke aborts before any visitor", passed, str(runs()))
    expect("R11", "and stable answers everybody", {(): "200 v1", (current,): "200 v1"})
    if args.self_heal:
        check_self_heal(3)


def main() -> int:
    """Run the release."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context", required=True, help="must be the current context")
    parser.add_argument(
        "--website", type=Path, required=True, help="a checkout of the website"
    )
    parser.add_argument("--traefik-crds", type=Path, required=True)
    parser.add_argument("--traefik-image", default="docker.io/traefik:v3.8.3")
    parser.add_argument(
        "--github", action="store_true", help="keep the metric of the plugin"
    )
    parser.add_argument("--self-heal", action="store_true", help="deliver by Argo CD")
    parser.add_argument("--rollouts-set", nargs="*", default=[])
    parser.add_argument("--admission-only", action="store_true")
    parser.add_argument("--skip-install", action="store_true")
    args = parser.parse_args()
    prove.guard_context(args.context)
    prove.NS, prove.PROBE_NS = NS, "cloudflared"
    if not args.skip_install:
        install(args)
    check_admission(args)
    if not args.admission_only:
        check(args)
    return prove.summary()


if __name__ == "__main__":
    raise SystemExit(main())
