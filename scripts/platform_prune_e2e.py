#!/usr/bin/env python3
"""Prove that Argo CD never deletes what holds data (S36.27, issue 709).

A disposable k3d cluster gets our Argo CD and one Application. Its git repository holds
the real stateful objects of every add-on that carry ``Prune=false,Delete=false``, two
controls without the options and one with only ``Prune=false``. Then

1. all of them disappear from git. Argo CD prunes both controls and keeps the rest: the
   objects have the same uid and are not being deleted;
2. the Application itself is deleted with all its resources. The control with only
   ``Prune=false`` goes, although it is not in git either, and the kept objects stay.

The control ``StatefulSet`` differs from the kept ones only in the options, so without
them the test could not pass. No operator runs here: a custom resource is only stored.
It needs Docker and deletes the cluster at the end, except with ``--keep``.
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import platform_guardrails as pg
import platform_tree as pt

APP = "prune-drill"
FOLDER = "drill"
ENV = "prod"
# No environment has the cluster `pg` yet, so its values are those of the chart tests.
DATABASES = "databases"
DATABASES_ON = (
    "platform/addons/databases/tests/on.yaml",
    "tests/fixtures/platform/prune/databases.yaml",
)
WAVE = "argocd.argoproj.io/sync-wave"
FINALIZER = "resources-finalizer.argocd.argoproj.io"
REFRESH = "argocd.argoproj.io/refresh=normal"
CONTROLS = (("StatefulSet", APP, "control"), ("ConfigMap", APP, "control"))
STATUS = json.dumps({"status": {"phase": "No operator runs here"}})
UNPRUNED = ("ConfigMap", APP, "unpruned")
MARKER = ("ConfigMap", APP, "marker")

# Kind, namespace (empty for a cluster-wide object) and name.
Key = tuple[str, str, str]


@dataclass
class Drill:
    """The running cluster and the repository that Argo CD reads."""

    cfg: pt.E2EConfig
    deps: pt.Deps
    kube: pt.Kube
    url: str

    def wait(self, what: str, check: Callable[[], bool]) -> None:
        """Wait until ``check`` holds."""
        deadline = self.deps.monotonic() + self.cfg.timeout
        while not check():
            if self.deps.monotonic() >= deadline:
                raise pt.E2EError(f"{what} did not happen in {self.cfg.timeout}s")
            self.deps.sleep(pt.POLL_SECONDS)


def key(doc: Mapping[Any, Any]) -> Key:
    """Return the identity of an object."""
    meta = doc["metadata"]
    return str(doc["kind"]), str(meta.get("namespace") or ""), str(meta["name"])


def render(repo: Path, helm: str, runner: pt.Runner) -> dict[str, list[Any]]:
    """Render every add-on as in prod and switched on, the database cluster too."""
    found = {}
    for name in pt._addon_dirs(repo):
        extra = [repo / file for file in DATABASES_ON if name == DATABASES]
        text = pt.render_enabled_addon(repo, name, ENV, helm, runner, extra)
        found[name] = pg.objects(text)
    return found


def _portable(doc: Mapping[str, Any], addon: str) -> dict[str, Any]:
    """Copy one kept object, with its namespace and without its sync wave.

    Argo CD waits for the health of each wave, and nothing gets healthy without the
    operators.
    """
    item: dict[str, Any] = json.loads(json.dumps(doc))
    if item["kind"] not in pg.CLUSTER_SCOPED:
        item["metadata"].setdefault("namespace", addon)
    item["metadata"]["annotations"].pop(WAVE, None)
    return item


def needed(docs: Sequence[Any], kept: Sequence[Mapping[str, Any]]) -> list[Any]:
    """Return the definitions of the custom kinds among the kept objects."""
    kinds = {(str(i["apiVersion"]).rpartition("/")[0], i["kind"]) for i in kept}
    found = {
        (doc["spec"]["group"], doc["spec"]["names"]["kind"]): doc
        for doc in docs
        if doc["kind"] == pg.CRD
    }
    return [doc for name, doc in found.items() if name in kinds]


def kept_objects(
    renders: Mapping[str, Sequence[Any]],
) -> tuple[list[dict[str, Any]], list[Any]]:
    """Return the kept stateful objects of all add-ons and the definitions they need."""
    items = [
        _portable(doc, addon)
        for addon, docs in renders.items()
        for doc in docs
        if pg.is_stateful(doc) and pg.is_kept(doc)
    ]
    kept = list({key(item): item for item in items}.values())
    return kept, needed([doc for docs in renders.values() for doc in docs], kept)


def controls() -> Iterator[dict[str, Any]]:
    """Yield the controls, and one object that stays in git."""
    labels = {"app": "control"}
    claim = {
        "metadata": {"name": "data"},
        "spec": {
            "accessModes": ["ReadWriteOnce"],
            "resources": {"requests": {"storage": "1Mi"}},
        },
    }
    spec = {
        "serviceName": "control",
        "replicas": 0,
        "selector": {"matchLabels": labels},
        "template": {
            "metadata": {"labels": labels},
            "spec": {"containers": [{"name": "main", "image": "control"}]},
        },
        "volumeClaimTemplates": [claim],
    }
    for kind, namespace, name in (*CONTROLS, UNPRUNED, MARKER):
        meta: dict[str, Any] = {"name": name, "namespace": namespace}
        item: dict[str, Any] = {
            "apiVersion": "apps/v1" if kind == "StatefulSet" else "v1",
            "kind": kind,
            "metadata": meta,
        }
        if name == UNPRUNED[2]:
            meta["annotations"] = {pg.SYNC_OPTIONS: "Prune=false"}
        yield {**item, "spec": spec} if kind == "StatefulSet" else item


def _list(items: Sequence[Mapping[str, Any]]) -> str:
    return json.dumps({"apiVersion": "v1", "kind": "List", "items": list(items)})


def commit(drill: Drill, items: Sequence[Mapping[str, Any]], message: str) -> str:
    """Make ``items`` the whole content of git and return the commit."""
    folder = drill.cfg.srv / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "objects.json").write_text(_list(items), encoding="utf-8")
    return pt.commit_served(drill.cfg.srv, drill.deps.runner, message)


def application(url: str) -> list[dict[str, Any]]:
    """Return the project and the Application, which prunes by itself."""
    everything = [{"group": "*", "kind": "*"}]
    where = {"namespace": pt.ARGOCD_NAMESPACE}
    project = {
        "apiVersion": f"{pt.ARGOPROJ}/v1alpha1",
        "kind": "AppProject",
        "metadata": {"name": APP, **where},
        "spec": {
            "sourceRepos": [url],
            "destinations": [{"server": pt.IN_CLUSTER, "namespace": "*"}],
            "clusterResourceWhitelist": everything,
        },
    }
    source = {"repoURL": url, "targetRevision": "main", "path": FOLDER}
    app = {
        "apiVersion": f"{pt.ARGOPROJ}/v1alpha1",
        "kind": "Application",
        "metadata": {"name": APP, **where, "finalizers": [FINALIZER]},
        "spec": {
            "project": APP,
            "source": source,
            "destination": {"server": pt.IN_CLUSTER, "namespace": APP},
            "syncPolicy": {
                "automated": {"prune": True, "selfHeal": True},
                # As for the add-ons: the large definitions need it.
                "syncOptions": ["ServerSideApply=true"],
            },
        },
    }
    return [project, app]


def live(drill: Drill, wanted: Key) -> str:
    """Return the uid of an object, or an empty text when it is gone or going."""
    kind, namespace, name = wanted
    where = ("--namespace", namespace) if namespace else ()
    found = drill.kube.run(
        *(*where, "get", kind_argument(kind), name, "--ignore-not-found"),
        *("-o", "jsonpath={.metadata.uid} {.metadata.deletionTimestamp}"),
    ).split()
    return found[0] if len(found) == 1 else ""


def kind_argument(kind: str) -> str:
    """Return the kind as kubectl finds it: two groups could know a ``Cluster``."""
    groups = {name: group for group, name in pg.STATEFUL_KINDS if group.count(".") > 1}
    return f"{kind}.{groups[kind]}".lower() if kind in groups else kind


def synced(drill: Drill, sha: str) -> bool:
    """Tell whether the last sync used this commit and succeeded."""
    app = pt._applications(drill.kube).get(APP)
    state = pt._dig(app, "status", "operationState")
    if pt._dig(state, "phase") in ("Failed", "Error"):
        print(f"prune: sync: {str(pt._dig(state, 'message'))[:600]}", flush=True)
    return (pt._dig(state, "phase"), pt._dig(state, "syncResult", "revision")) == (
        "Succeeded",
        sha,
    )


def lost(drill: Drill, before: Mapping[Key, str]) -> list[str]:
    """Return the kept objects that are gone, going or new."""
    return [
        "/".join(filter(None, item))
        for item, uid in before.items()
        if live(drill, item) != uid
    ]


def pretend(drill: Drill, kept: Sequence[Mapping[str, Any]]) -> None:
    """Give each database cluster a status, as its operator does at once.

    Argo CD 3 cannot tell the health of a ``Cluster`` without one and stops the sync.
    """
    for item in map(key, kept):
        if item[0] == "Cluster":
            drill.wait(
                f"the creation of {item}", lambda item=item: bool(live(drill, item))
            )
            drill.kube.run(
                *("--namespace", item[1], "patch", kind_argument(item[0]), item[2]),
                *("--subresource=status", "--type=merge", "-p", STATUS),
            )


def _settle(drill: Drill, sha: str) -> None:
    app = f"application.{pt.ARGOPROJ}/{APP}"
    space = ("--namespace", pt.ARGOCD_NAMESPACE)
    drill.kube.run(*space, "annotate", app, REFRESH, "--overwrite")
    drill.wait(f"the sync of {sha}", lambda: synced(drill, sha))


def created(drill: Drill, kept: Sequence[dict[str, Any]]) -> dict[Key, str]:
    """Let Argo CD create everything; return the uid of each kept object."""
    sha = commit(drill, [*kept, *controls()], "everything")
    drill.kube.run(*pt.APPLY, "-f", "-", input_text=_list(application(drill.url)))
    pretend(drill, kept)
    _settle(drill, sha)
    before = {key(item): live(drill, key(item)) for item in kept}
    others = {item: live(drill, item) for item in (*CONTROLS, UNPRUNED, MARKER)}
    if absent := [item for item, uid in {**before, **others}.items() if not uid]:
        raise pt.E2EError(f"Argo CD did not create {absent}")
    print(f"prune: {len(kept)} kept objects and 3 controls are live", flush=True)
    return before


def _same(drill: Drill, before: Mapping[Key, str], who: str) -> None:
    if gone := lost(drill, before):
        raise pt.E2EError(f"{who} {', '.join(gone)}")


def prove(drill: Drill, kept: Sequence[dict[str, Any]]) -> None:
    """Take everything out of git, then delete the Application."""
    before = created(drill, kept)
    marker = [item for item in controls() if key(item) == MARKER]
    _settle(drill, commit(drill, marker, "all but the marker is gone"))
    drill.wait(
        "the pruning of both controls",
        lambda: not any(live(drill, item) for item in CONTROLS),
    )
    _same(drill, before, "Argo CD pruned")
    if not live(drill, UNPRUNED):
        raise pt.E2EError("Argo CD pruned an object with Prune=false")
    print("prune: gone from git, both controls are pruned, the others stay", flush=True)

    space = ("--namespace", pt.ARGOCD_NAMESPACE)
    app = f"application.{pt.ARGOPROJ}/{APP}"
    drill.kube.run(*space, "delete", app, f"--timeout={drill.cfg.timeout}s")
    if live(drill, MARKER) or live(drill, UNPRUNED):
        raise pt.E2EError("the deleted Application left an object without Delete=false")
    _same(drill, before, "the deleted Application took")
    print("prune: the Application is deleted, the others stay", flush=True)
    for kind, namespace, name in sorted(before):
        print(f"prune: kept {kind} {f'{namespace}/' if namespace else ''}{name}")


def prepare(drill: Drill, helm: str, definitions: Sequence[Any]) -> None:
    """Install our Argo CD, the definitions and the namespaces."""
    kube = drill.kube
    text = pt.render_argocd(
        drill.cfg.repo, "local", helm, kube.runner, pt._cluster_info(kube)
    )
    kube.run(*pt.APPLY, "-f", "-", input_text=pt.NAMESPACE_MANIFEST)
    space = ("--namespace", pt.ARGOCD_NAMESPACE)
    kube.run(*pt.APPLY, "--force-conflicts", *space, "-f", "-", input_text=text)
    kube.run(*pt.APPLY, "-f", "-", input_text=_list(definitions))
    deadline = kube.monotonic() + kube.timeout
    names: list[str] = [f"crd/{name}" for name in pt.ARGOCD_CRDS]
    names += [f"crd/{item['metadata']['name']}" for item in definitions]
    kube.retry("wait", "--for=condition=Established", *names, deadline=deadline)
    found = kube.run(*space, "get", "deployments,statefulsets", "-o", "name").split()
    for workload in found:
        kube.retry(*space, "rollout", "status", workload, deadline=deadline)


def namespaces(kept: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Return the namespaces that the kept objects need and do not bring."""
    brought = {name for kind, _space, name in map(key, kept) if kind == "Namespace"}
    needed = {APP, *(space for _kind, space, _name in map(key, kept) if space)}
    return [
        {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": name}}
        for name in sorted(needed - brought)
    ]


def execute(cfg: pt.E2EConfig, deps: pt.Deps, state: pt.E2EState) -> None:
    """Create the cluster and run the drill."""
    state.tools = pt._install_tools(cfg, deps)
    helm = state.tools["helm"]
    kept, definitions = kept_objects(render(cfg.repo, helm, deps.runner))
    if not {"StatefulSet", "Namespace", "Cluster"} <= {item["kind"] for item in kept}:
        raise pt.E2EError("the add-ons render too few kept objects to prove anything")
    pt._create_cluster(cfg, deps, state, pt._node_image(cfg.repo, cfg.cluster))
    host = pt._gateway(cfg, deps)
    port = deps.free_port(host)
    kube = pt.Kube(
        state.tools["kubectl"],
        str(cfg.kubeconfig),
        deps.runner,
        cfg.timeout,
        deps.sleep,
        deps.monotonic,
    )
    state.kube = kube
    drill = Drill(cfg, deps, kube, f"git://{host}:{port}/platform.git")
    init = ["git", "init", "--quiet", "--initial-branch=main", str(cfg.srv)]
    pt._call(deps.runner, init, timeout=60)
    sha = commit(drill, [], "empty")
    pt._start_daemon(cfg, deps, state, (host, port), sha)
    prepare(drill, helm, definitions)
    kube.run(*pt.APPLY, "-f", "-", input_text=_list(namespaces(kept)))
    prove(drill, kept)


def run(cfg: pt.E2EConfig, deps: pt.Deps) -> None:
    """Run the drill; every exit path deletes the cluster."""
    state = pt.E2EState()
    problems: list[str] = []
    previous = {sig: signal.signal(sig, pt._on_signal) for sig in pt._EXIT_SIGNALS}
    try:
        execute(cfg, deps, state)
    except Exception:
        pt._dump_diagnostics(cfg, state)
        raise
    finally:
        signals = pt._TEARDOWN_SIGNALS
        ignored = {sig: signal.signal(sig, signal.SIG_IGN) for sig in signals}
        try:
            problems = pt._teardown(cfg, deps, state)
        finally:
            for sig, handler in ignored.items():
                signal.signal(sig, previous.get(sig, handler))
    if problems:
        raise pt.ToolError(f"teardown failed: {'; '.join(problems)}")


def main(argv: Sequence[str] | None = None, deps: pt.Deps | None = None) -> int:
    """Exit 0 when every kept object stays, 1 when not."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=pt.DEFAULT_ROOT)
    parser.add_argument("--keep", action="store_true", help="keep the cluster")
    parser.add_argument("--timeout", type=int, default=420)
    args = parser.parse_args(argv)
    deps = deps or pt.Deps()
    name = deps.run_name().replace("ptree", "prune")
    cfg = pt.E2EConfig(
        Path(args.root).resolve(),
        "k3d",
        name,
        deps.workdir(name),
        args.keep,
        args.timeout,
    )
    try:
        run(cfg, deps)
    except (pt.E2EError, pt.ToolError, pt.UsageError) as exc:
        print(f"prune e2e failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
