#!/usr/bin/env python3
"""Prove that Argo CD deploys a chart by digest and by nothing else (S8.2).

A phase of ``platform_tree.py e2e``. A pinned registry container joins the Docker
network of the disposable cluster and gets two charts with the same version, so the
version tag moves from the first to the second. Three Applications then show that

1. a digest deploys the first chart although its tag names the second;
2. the tag deploys the second chart, which proves that the tag did move;
3. a digest that the registry does not hold deploys nothing.

The ApplicationSet of S8.1 always writes a digest, so a chart whose digest differs from
``release.yaml`` cannot be deployed and no PreSync check is needed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import platform_tree as pt

CHART = "digest-probe"
VERSION = "1.0.0"
NAMESPACE = CHART
PORT = 5000
PINNED, TAGGED, UNKNOWN = "digest-pinned", "digest-tagged", "digest-unknown"
NOWHERE = "sha256:" + "0" * 64
DIGEST_LINE = re.compile(r"^Digest: (sha256:[0-9a-f]{64})$", re.MULTILINE)
TEMPLATE = """apiVersion: v1
kind: ConfigMap
metadata:
  name: {{ .Release.Name }}
data:
  content: CONTENT
"""


@dataclass(frozen=True)
class Deps:
    """Injectable side effects."""

    runner: pt.Runner = pt._run
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic


@dataclass(frozen=True)
class Session:
    """One run on an existing disposable cluster."""

    kube: pt.Kube
    helm: str
    cluster: str
    run: str
    repo: Path

    def call(self, *argv: str) -> str:
        """Run one tool; return its stdout and stderr, because helm uses both."""
        done = pt._call(self.kube.runner, argv, timeout=self.kube.timeout + 60)
        return f"{done.stdout}\n{done.stderr or ''}"

    @property
    def registry(self) -> str:
        """Return the name of the registry container of this run."""
        return f"{self.run}-registry"


def registry_image(repo: Path) -> str:
    """Return the pinned registry image."""
    pin = pt._dig(pt._load_yaml_file(repo / pt.PINS_PATH), "build_images", "registry")
    return f"{pin['image']}:{pin['tag']}@{pin['digest']}"


def _start_registry(session: Session) -> tuple[str, str]:
    """Return the registry address on this host and the one inside the cluster."""
    name = session.registry
    network = f"k3d-{session.run}" if session.cluster == "k3d" else "kind"
    argv = ["docker", "run", "-d", "--name", name, "--network", network]
    argv += ["--label", f"{pt.E2E_LABEL}={session.run}"]
    argv += ["--publish", f"127.0.0.1::{PORT}", registry_image(session.repo)]
    session.call(*argv)
    host = session.call("docker", "port", name, f"{PORT}/tcp").strip()
    field = f'{{{{(index .NetworkSettings.Networks "{network}").IPAddress}}}}'
    address = session.call("docker", "inspect", "--format", field, name).strip()
    if not (
        re.fullmatch(r"127\.0\.0\.1:\d+", host) and re.fullmatch(r"[\d.]+", address)
    ):
        raise pt.ToolError(f"unexpected registry address {host!r} or {address!r}")
    return host, f"{address}:{PORT}"


def _publish(session: Session, host: str, work: Path, content: str) -> str:
    """Push the probe chart with ``content`` and return its digest."""
    chart = work / content
    (chart / "templates").mkdir(parents=True)
    head = f"apiVersion: v2\nname: {CHART}\nversion: {VERSION}\n"
    (chart / "Chart.yaml").write_text(head, encoding="utf-8")
    template = TEMPLATE.replace("CONTENT", content)
    (chart / "templates/configmap.yaml").write_text(template, encoding="utf-8")
    out = work / f"{content}-package"
    session.call(session.helm, "package", str(chart), "--destination", str(out))
    package = str(out / f"{CHART}-{VERSION}.tgz")
    deadline = session.kube.monotonic() + session.kube.timeout
    while True:  # the registry needs a moment after its start
        try:
            log = session.call(
                session.helm, "push", package, f"oci://{host}/charts", "--plain-http"
            )
            break
        except pt.ToolError:
            if session.kube.monotonic() >= deadline:
                raise
            session.kube.sleep(1.0)
    found = DIGEST_LINE.findall(log)
    if len(found) != 1:
        raise pt.ToolError("helm push reported no digest")
    return str(found[0])


def _object(kind: str, name: str, spec: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "apiVersion": f"{pt.ARGOPROJ}/v1alpha1",
        "kind": kind,
        "metadata": {"name": name, "namespace": pt.ARGOCD_NAMESPACE},
        "spec": dict(spec),
    }


def objects(url: str, revisions: Mapping[str, str]) -> list[dict[str, Any]]:
    """Return the repository entry, the project and one Application per revision."""
    destination = {"server": pt.IN_CLUSTER, "namespace": NAMESPACE}
    entry = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {
            "name": CHART,
            "namespace": pt.ARGOCD_NAMESPACE,
            "labels": {"argocd.argoproj.io/secret-type": "repository"},
        },
        "stringData": {"type": "oci", "url": url, "insecureOCIForceHttp": "true"},
    }
    found = [
        {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": NAMESPACE}},
        entry,
        _object(
            "AppProject", CHART, {"sourceRepos": [url], "destinations": [destination]}
        ),
    ]
    for name, revision in revisions.items():
        spec = {
            "project": CHART,
            "source": {"repoURL": url, "targetRevision": revision, "path": "."},
            "destination": destination,
            "syncPolicy": {"automated": {"prune": True, "selfHeal": True}},
        }
        found.append(_object("Application", name, spec))
    return found


def _errors(app: Any) -> list[str]:
    conditions = pt._dig(app, "status", "conditions") or []
    return [str(pt._dig(item, "message")) for item in conditions]


def _state(session: Session) -> dict[str, Any]:
    """Return what each Application deployed, at which revision, and its errors."""
    apps = pt._applications(session.kube)
    maps = session.kube.json("--namespace", NAMESPACE, "get", "configmaps")
    contents = {
        pt._dig(item, "metadata", "name"): pt._dig(item, "data", "content")
        for item in maps.get("items") or []
    }
    return {
        name: {
            "sync": pt._dig(apps.get(name), "status", "sync", "status"),
            "revision": pt._dig(apps.get(name), "status", "sync", "revision"),
            "content": contents.get(name),
            "errors": _errors(apps.get(name)),
        }
        for name in (PINNED, TAGGED, UNKNOWN)
    }


def problems(state: Mapping[str, Any], first: str, second: str) -> list[str]:
    """Return why the three Applications do not prove the digest pin yet."""
    found = []
    for name, digest, content in ((PINNED, first, "first"), (TAGGED, second, "second")):
        got = state[name]
        if (got["sync"], got["revision"], got["content"]) != (
            "Synced",
            digest,
            content,
        ):
            found.append(f"{name} should run {content} at {digest}, got {got}")
    unknown = state[UNKNOWN]
    if unknown["sync"] == "Synced" or unknown["content"] is not None:
        raise pt.E2EError(f"a digest that does not exist was deployed: {unknown}")
    if not any(NOWHERE in message for message in unknown["errors"]):
        found.append(f"{UNKNOWN} should report the missing digest, got {unknown}")
    return found


def run_e2e(session: Session) -> None:
    """Prove the pin, then remove the registry, whatever the outcome.

    The parent also removes every container with the label of the run, for the case
    that this process is killed.
    """
    try:
        _prove(session)
    finally:
        session.call("docker", "rm", "--force", "--volumes", session.registry)


def _prove(session: Session) -> None:
    """Publish both charts and wait for the three outcomes."""
    host, address = _start_registry(session)
    with tempfile.TemporaryDirectory(prefix="digest-probe-") as work:
        first = _publish(session, host, Path(work), "first")
        second = _publish(session, host, Path(work), "second")
    if first == second:
        raise pt.E2EError("both charts have the same digest")
    url = f"oci://{address}/charts/{CHART}"
    items = objects(url, {PINNED: first, TAGGED: VERSION, UNKNOWN: NOWHERE})
    text = json.dumps({"apiVersion": "v1", "kind": "List", "items": items})
    session.kube.run(*pt.APPLY, "-f", "-", input_text=text)
    deadline = session.kube.monotonic() + session.kube.timeout
    while True:
        left = problems(_state(session), first, second)
        if not left:
            break
        if session.kube.monotonic() >= deadline:
            raise pt.E2EError("; ".join(left))
        session.kube.sleep(pt.POLL_SECONDS)
    # They would only report errors after the registry is gone.
    names = [f"applications.argoproj.io/{name}" for name in (PINNED, TAGGED, UNKNOWN)]
    session.kube.run("--namespace", pt.ARGOCD_NAMESPACE, "delete", *names)
    print(f"digest: {first} deployed the first chart after its tag had moved")
    print(f"digest: tag {VERSION} deploys the second chart at {second}")
    print("digest: an unknown digest deploys nothing", flush=True)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Charts are deployed by digest (S8.2)."
    )
    parser.add_argument("command", choices=["e2e"])
    parser.add_argument("--cluster", choices=["k3d", "kind"], required=True)
    for flag in ("helm", "kubectl", "kubeconfig", "run-name"):
        parser.add_argument(f"--{flag}", required=True)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=300)
    return parser


def main(argv: Sequence[str] | None = None, deps: Deps | None = None) -> int:
    """Exit 0 when the pin holds, 1 when it does not, 3 on a tool error."""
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
        run_e2e(Session(kube, args.helm, args.cluster, args.run_name, args.repo))
    except pt.E2EError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except pt.ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
