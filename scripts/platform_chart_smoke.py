#!/usr/bin/env python3
"""Disposable-cluster smoke of the vilna-service library chart web profile (S7.8).

``platform_tree.py e2e`` runs ``e2e`` in a child process after the tenancy
phase, on the same k3d or kind cluster. The smoke

1. renders ``tests/charts/vilna-service-consumer`` with ``values/valid/web.yaml``
   through the pinned helm, staged as ``platform_library_chart`` stages it;
2. creates the vendored Gateway API HTTPRoute CRD after a sha256 check, waits
   until it is Established and server-dry-runs the rendered HTTPRoute, plus a
   copy with two identical parentRefs that the API server must reject;
3. runs the rendered Rollout pod template as a Pod in a Pod Security
   ``restricted`` namespace. Only images and commands change (the pinned
   netpol-probe image); the init container writes ``runtime-config.json``, the
   main container reads it and proves its runtime-config mount and ``/`` are
   read-only.

Out of scope: the response-header check (``X-Robots-Tag``) through a real
Gateway such as Traefik. ``platform/`` has no Gateway API controller or Gateway
yet, so the HTTPRoute is admitted by the API server but never attached or routed.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import shutil
import signal
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import platform_library_chart as plc
import platform_tenancy as tpt
import platform_tree as pt
import yaml

WEB_VALUES = "values/valid/web.yaml"
HTTPROUTE_CRD = "tests/charts/vendor/gateway-api-v1.7.0/httproute-crd.yaml"
HTTPROUTE_CRD_NAME = "httproutes.gateway.networking.k8s.io"
FIELD_MANAGER = "platform-chart-smoke"
APPLY = ("apply", "--server-side", "--field-manager", FIELD_MANAGER)
DRY_RUN = (*APPLY, "--dry-run=server", "-o", "json", "-f", "-")
NAMESPACE_PREFIX = "chart-smoke"
POD_NAME = "web-smoke"
EVIDENCE = "chart-smoke.txt"
RUNTIME_VOLUME = "runtime-config"
POLL_SECONDS = 2.0
# The pinned probe image (alpine) defaults to root, which the chart's
# runAsNonRoot refuses, so the smoke Pod adds this numeric non-root user.
SMOKE_UID = 65534
PSA_LABELS = {"pod-security.kubernetes.io/enforce": "restricted"}
CONFIG_TEXT = '{"smoke":"runtime-config"}'
DENIED = "write denied (read-only)"
# deny <path> <label>: the write must fail with EROFS, not merely EACCES.
_DENY = (
    "deny() {\n"
    '  if out=$(touch "$1" 2>&1); then\n'
    '    echo "chart-smoke: $2 write succeeded"; exit 3\n'
    "  fi\n"
    '  case "$out" in\n'
    f'    *"Read-only file system"*) echo "chart-smoke: $2 {DENIED}" ;;\n'
    '    *) echo "chart-smoke: $2 write failed otherwise: $out"; exit 4 ;;\n'
    "  esac\n"
    "}\n"
)
# sh -c INIT_SCRIPT init <content>
INIT_SCRIPT = (
    "set -eu\n" + _DENY + 'target="$RUNTIME_CONFIG_TARGET_DIR/runtime-config.json"\n'
    'printf \'%s\\n\' "$1" > "$target"\n'
    'echo "chart-smoke: init wrote $target"\n'
    "deny /write-probe init-root\n"
)
# sh -c MAIN_SCRIPT main <mount path> <content>
MAIN_SCRIPT = (
    "set -eu\n" + _DENY + 'file="$1/runtime-config.json"\n'
    'grep -qxF "$2" "$file" ||'
    ' { echo "chart-smoke: main cannot read $file"; exit 2; }\n'
    'echo "chart-smoke: main read $file"\n'
    'deny "$1/write-probe" main-mount\n'
    "deny /write-probe main-root\n"
)
INIT_MARKS = ("chart-smoke: init wrote ", f"chart-smoke: init-root {DENIED}")
MAIN_MARKS = (
    "chart-smoke: main read ",
    f"chart-smoke: main-mount {DENIED}",
    f"chart-smoke: main-root {DENIED}",
)


@dataclass(frozen=True)
class Args:
    """One smoke run on an existing disposable cluster."""

    helm: str
    kubectl: str
    kubeconfig: str
    run: str
    repo: Path
    artifacts: Path
    timeout: int

    @property
    def namespace(self) -> str:
        """The run's test namespace."""
        return f"{NAMESPACE_PREFIX}-{self.run}"[:63].rstrip("-")


@dataclass(frozen=True)
class Deps:
    """Injectable side effects."""

    runner: pt.Runner = pt._run
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic


@dataclass
class Smoke:
    """One smoke run: arguments, kubectl, the probe image and the evidence."""

    args: Args
    deps: Deps
    kube: pt.Kube
    image: str
    lines: list[str] = field(default_factory=list)
    made_namespace: bool = False
    made_crd: bool = False

    def note(self, line: str) -> None:
        """Print one evidence line and keep it for the artifact."""
        self.lines.append(line)
        print(line, flush=True)


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _items(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _stage(repo: Path, work: Path) -> Path:
    """Copy the consumer and unpack the library into its charts/ dir."""
    staged = work / "consumer"
    try:
        shutil.copytree(repo / plc.CONSUMER, staged, symlinks=True)
        shutil.copytree(
            repo / plc.LIBRARY,
            staged / "charts" / "vilna-service",
            symlinks=True,
            ignore=shutil.ignore_patterns("ci"),
        )
    except OSError as exc:
        raise pt.ToolError(f"cannot stage the consumer chart: {exc}") from exc
    return staged


def render_web(smoke: Smoke, work: Path) -> list[dict[str, Any]]:
    """Render the consumer with the web values into the test namespace."""
    staged = _stage(smoke.args.repo, work)
    values = smoke.args.repo / plc.CONSUMER / WEB_VALUES
    argv = [smoke.args.helm, "template", plc.RELEASE, str(staged)]
    argv += ["--namespace", smoke.args.namespace, "-f", str(values)]
    stdio = pt.Stdio(env=pt._helm_env(work / "helm-home"))
    result = pt._call(
        smoke.deps.runner, argv, timeout=pt.HELM_TIMEOUT_SECONDS, stdio=stdio
    )
    try:
        docs = list(yaml.safe_load_all(result.stdout))
    except yaml.YAMLError as exc:
        raise pt.ToolError(f"helm template output is not YAML: {exc}") from exc
    smoke.note(f"chart-smoke: rendered {plc.CONSUMER} with {WEB_VALUES}")
    return [doc for doc in docs if isinstance(doc, dict)]


def _one(docs: Sequence[dict[str, Any]], kind: str) -> dict[str, Any]:
    found = [doc for doc in docs if doc.get("kind") == kind]
    if len(found) != 1:
        raise pt.E2EError(f"the web render has {len(found)} {kind} objects, expected 1")
    return found[0]


def create_namespace(smoke: Smoke) -> None:
    """Create the run namespace with Pod Security ``restricted`` enforced."""
    labels = {pt.E2E_LABEL: smoke.args.run, **PSA_LABELS}
    meta = {"name": smoke.args.namespace, "labels": labels}
    obj = {"apiVersion": "v1", "kind": "Namespace", "metadata": meta}
    smoke.kube.run("create", "-f", "-", input_text=json.dumps(obj))
    smoke.made_namespace = True
    smoke.note(f"chart-smoke: namespace {smoke.args.namespace} enforces restricted")


def crd_text(repo: Path) -> tuple[str, str]:
    """Return the vendored HTTPRoute CRD and its pin after the sha256 check."""
    pin = dict(plc.CRD_SOURCES).get(HTTPROUTE_CRD)
    if pin is None:
        raise pt.UsageError(f"{HTTPROUTE_CRD} has no pin in CRD_SOURCES")
    data = (repo / HTTPROUTE_CRD).read_bytes()
    actual = hashlib.sha256(data).hexdigest()
    if actual != pin:
        raise pt.ToolError(f"{HTTPROUTE_CRD}: sha256 {actual} differs from {pin}")
    return data.decode("utf-8"), pin


def install_crd(smoke: Smoke) -> None:
    """Create the pinned CRD and wait until it is Established."""
    text, pin = crd_text(smoke.args.repo)
    kube = smoke.kube
    found = kube.run(
        "get", "crd", HTTPROUTE_CRD_NAME, "--ignore-not-found", "-o", "name"
    )
    if found.strip():
        raise pt.E2EError(
            f"{HTTPROUTE_CRD_NAME} already exists; the smoke needs the vendored CRD"
        )
    # create, not apply: it fails if another run created the CRD meanwhile,
    # so only the run whose create succeeded owns (and deletes) the CRD.
    kube.run("create", "-f", "-", input_text=text)
    smoke.made_crd = True
    deadline = smoke.deps.monotonic() + smoke.args.timeout
    target = f"crd/{HTTPROUTE_CRD_NAME}"
    kube.retry("wait", "--for=condition=Established", target, deadline=deadline)
    smoke.note(
        f"chart-smoke: {HTTPROUTE_CRD_NAME} {plc.GATEWAY_API_TAG} Established "
        f"(sha256 {pin})"
    )


def _dry_run(smoke: Smoke, obj: dict[str, Any]) -> dict[str, Any]:
    text = smoke.kube.run(*DRY_RUN, input_text=json.dumps(obj))
    try:
        return _mapping(json.loads(text))
    except ValueError as exc:
        raise pt.ToolError("the server dry-run returned invalid JSON") from exc


def _contains(want: Any, got: Any) -> bool:
    """Whether ``got`` keeps every rendered field; the server may add defaults."""
    if isinstance(want, dict):
        return isinstance(got, dict) and all(
            key in got and _contains(value, got[key]) for key, value in want.items()
        )
    if isinstance(want, list):
        return (
            isinstance(got, list)
            and len(got) == len(want)
            and all(_contains(w, g) for w, g in zip(want, got, strict=True))
        )
    return bool(want == got)


def check_route(smoke: Smoke, route: dict[str, Any]) -> None:
    """The API server's OpenAPI and CEL rules admit the rendered HTTPRoute."""
    name = _mapping(route.get("metadata")).get("name")
    admitted = _dry_run(smoke, route)
    if not _contains(route.get("spec"), admitted.get("spec")):
        raise pt.E2EError(f"HTTPRoute {name}: the admitted spec drops rendered fields")
    smoke.note(
        f"chart-smoke: HTTPRoute {name} admitted by server dry-run "
        f"in {smoke.args.namespace} with every rendered field"
    )
    check_duplicate_parents(smoke, route)


def check_duplicate_parents(smoke: Smoke, route: dict[str, Any]) -> None:
    """Negative control: two identical parentRefs fail the CRD's CEL rule."""
    bad = copy.deepcopy(route)
    refs = _items(_mapping(bad.get("spec")).get("parentRefs"))
    if not refs:
        raise pt.E2EError("the rendered HTTPRoute has no parentRefs")
    meta = bad.setdefault("metadata", {})
    meta["name"] = f"{meta.get('name')}-duplicate-parents"
    bad["spec"]["parentRefs"] = [refs[0], copy.deepcopy(refs[0])]
    try:
        smoke.kube.run(*DRY_RUN, input_text=json.dumps(bad))
    except pt.ToolError as exc:
        message = str(exc)
    else:
        raise pt.E2EError("an HTTPRoute with two identical parentRefs was admitted")
    if "parentRefs" not in message:
        raise pt.E2EError(
            f"duplicate parentRefs rejected for another reason: {message[-300:]}"
        )
    reason = message.strip().splitlines()[-1][-300:]
    smoke.note(f"chart-smoke: duplicate parentRefs rejected: {reason}")


def _runtime_mount(container: dict[str, Any]) -> str:
    for mount in _items(container.get("volumeMounts")):
        if _mapping(mount).get("name") != RUNTIME_VOLUME:
            continue
        if mount.get("readOnly") is not True:
            raise pt.E2EError(f"the main container mounts {RUNTIME_VOLUME} writable")
        return str(mount.get("mountPath"))
    raise pt.E2EError(f"the main container does not mount {RUNTIME_VOLUME}")


def smoke_pod(
    rollout: dict[str, Any], namespace: str, image: str, run: str
) -> dict[str, Any]:
    """The Rollout pod template as a Pod; only images and commands change.

    Also: no serviceAccountName (the chart's ServiceAccount is not applied),
    ``restartPolicy: Never`` so the main container may exit 0, and
    ``runAsUser`` only when the template sets none (the probe image is root).
    """
    template = copy.deepcopy(_mapping(_mapping(rollout.get("spec")).get("template")))
    spec = _mapping(template.get("spec"))
    inits, mains = _items(spec.get("initContainers")), _items(spec.get("containers"))
    dicts = all(isinstance(item, dict) for item in [*inits, *mains])
    if len(inits) != 1 or len(mains) != 1 or not dicts:
        raise pt.E2EError("the web Rollout needs exactly one init and one container")
    init, main = inits[0], mains[0]
    mount = _runtime_mount(main)
    init.update(image=image, command=["sh", "-c", INIT_SCRIPT, "init", CONFIG_TEXT])
    main.update(
        image=image, command=["sh", "-c", MAIN_SCRIPT, "main", mount, CONFIG_TEXT]
    )
    for container in (init, main):
        container.pop("args", None)
    spec.pop("serviceAccountName", None)
    spec["restartPolicy"] = "Never"
    security = _mapping(spec.get("securityContext"))
    security.setdefault("runAsUser", SMOKE_UID)
    spec["securityContext"] = security
    labels = _mapping(_mapping(template.get("metadata")).get("labels"))
    meta = {
        "name": POD_NAME,
        "namespace": namespace,
        "labels": {**labels, pt.E2E_LABEL: run},
    }
    return {"apiVersion": "v1", "kind": "Pod", "metadata": meta, "spec": spec}


def _statuses(pod: Any) -> list[dict[str, Any]]:
    status = _mapping(_mapping(pod).get("status"))
    keys = ("initContainerStatuses", "containerStatuses")
    return [_mapping(item) for key in keys for item in _items(status.get(key))]


def _waiting(pod: Any) -> str:
    found = [
        f"{item.get('name')}={pt._dig(item, 'state', 'waiting', 'reason')}"
        for item in _statuses(pod)
        if pt._dig(item, "state", "waiting")
    ]
    return ", ".join(found) or "no waiting containers"


def _exit_code(pod: Any, key: str) -> Any:
    items = _items(pt._dig(pod, "status", key))
    return pt._dig(items[0] if items else None, "state", "terminated", "exitCode")


def _wait_pod(smoke: Smoke) -> dict[str, Any]:
    ns = smoke.args.namespace
    deadline = smoke.deps.monotonic() + smoke.args.timeout
    while True:
        pod = smoke.kube.json("--namespace", ns, "get", "pod", POD_NAME)
        phase = pt._dig(pod, "status", "phase")
        if phase in ("Succeeded", "Failed"):
            return pod
        if smoke.deps.monotonic() >= deadline:
            raise pt.E2EError(
                f"pod {POD_NAME} did not finish: phase={phase} {_waiting(pod)}"
            )
        smoke.deps.sleep(POLL_SECONDS)


def _assert_pod(smoke: Smoke, pod: dict[str, Any], names: tuple[str, str]) -> None:
    logs: dict[str, str] = {}
    for name in names:
        try:
            logs[name] = smoke.kube.run(
                "--namespace", smoke.args.namespace, "logs", POD_NAME, "-c", name
            )
        except pt.ToolError as exc:
            logs[name] = f"(logs unavailable: {exc})"
        for line in logs[name].splitlines():
            smoke.note(f"chart-smoke: log {name}: {line}")
    phase = pt._dig(pod, "status", "phase")
    init_code = _exit_code(pod, "initContainerStatuses")
    main_code = _exit_code(pod, "containerStatuses")
    if phase != "Succeeded" or (init_code, main_code) != (0, 0):
        raise pt.E2EError(
            f"pod {POD_NAME}: phase={phase} init exit={init_code} main exit={main_code}"
        )
    expected = zip(names, (INIT_MARKS, MAIN_MARKS), strict=True)
    missing = [
        mark for name, want in expected for mark in want if mark not in logs[name]
    ]
    if missing:
        raise pt.E2EError(f"pod {POD_NAME} logs lack {missing}")
    smoke.note(
        "chart-smoke: init exited 0, main read runtime-config.json, "
        "the runtime-config mount and / are read-only"
    )


def run_pod(smoke: Smoke, pod: dict[str, Any]) -> None:
    """Create the smoke Pod and assert its result.

    The namespace's ``default`` ServiceAccount appears asynchronously, and the
    Pod (which has no serviceAccountName) is refused until it exists.
    """
    deadline = smoke.deps.monotonic() + smoke.args.timeout
    smoke.kube.retry(
        "wait",
        "--for=create",
        "serviceaccount/default",
        "--namespace",
        smoke.args.namespace,
        deadline=deadline,
    )
    smoke.kube.run("create", "-f", "-", input_text=json.dumps(pod))
    spec = pod["spec"]
    names = (
        str(spec["initContainers"][0]["name"]),
        str(spec["containers"][0]["name"]),
    )
    uid = spec["securityContext"]["runAsUser"]
    smoke.note(f"chart-smoke: pod {POD_NAME} runs {smoke.image} as uid {uid}")
    _assert_pod(smoke, _wait_pod(smoke), names)


def cleanup(smoke: Smoke) -> list[str]:
    """Delete what the run created; return the problems (never raises)."""
    steps: list[tuple[str, tuple[str, ...]]] = []
    if smoke.made_namespace:
        steps.append(
            (
                "delete namespace",
                (
                    "delete",
                    "namespace",
                    smoke.args.namespace,
                    "--ignore-not-found",
                    "--wait=true",
                    "--timeout=120s",
                ),
            )
        )
    if smoke.made_crd:
        steps.append(
            (
                "delete crd",
                (
                    "delete",
                    "crd",
                    HTTPROUTE_CRD_NAME,
                    "--ignore-not-found",
                    "--wait=true",
                    "--timeout=60s",
                ),
            )
        )
    problems = []
    for what, argv in steps:
        try:
            smoke.kube.run(*argv)
        except pt.ToolError as exc:
            problems.append(f"{what}: {exc}")
        else:
            smoke.note(f"chart-smoke: {what} {argv[2]} done")
    return problems


def write_evidence(smoke: Smoke, problems: Sequence[str]) -> None:
    """Write chart-smoke.txt next to the tenancy netpol.txt."""
    out = smoke.args.artifacts
    out.mkdir(parents=True, exist_ok=True)
    head = (
        f"chart-smoke: run {smoke.args.run}; image {smoke.image}; "
        f"namespace {smoke.args.namespace}"
    )
    tail = [f"chart-smoke: cleanup problem: {item}" for item in problems]
    text = "\n".join([head, *smoke.lines, *tail]) + "\n"
    (out / EVIDENCE).write_text(text, encoding="utf-8")


def _body(smoke: Smoke) -> None:
    with tempfile.TemporaryDirectory(prefix="platform-chart-smoke-") as work:
        docs = render_web(smoke, Path(work))
    args = smoke.args
    pod = smoke_pod(_one(docs, "Rollout"), args.namespace, smoke.image, args.run)
    route = _one(docs, "HTTPRoute")
    create_namespace(smoke)
    install_crd(smoke)
    check_route(smoke, route)
    run_pod(smoke, pod)
    smoke.note(f"chart-smoke: passed in namespace {args.namespace}")


def run_smoke(args: Args, deps: Deps) -> None:
    """Run the smoke; cleanup and evidence run on every exit path."""
    kube = pt.Kube(
        args.kubectl,
        args.kubeconfig,
        deps.runner,
        args.timeout,
        deps.sleep,
        deps.monotonic,
    )
    smoke = Smoke(args, deps, kube, tpt._probe_image(args.repo))
    previous = {sig: signal.signal(sig, pt._on_signal) for sig in pt._EXIT_SIGNALS}
    problems: list[str] = []
    try:
        _body(smoke)
    except Exception as exc:
        smoke.note(f"chart-smoke: failed: {exc}")
        raise
    finally:
        ignored = {
            sig: signal.signal(sig, signal.SIG_IGN) for sig in pt._TEARDOWN_SIGNALS
        }
        try:
            problems = cleanup(smoke)
            write_evidence(smoke, problems)
        finally:
            for sig, handler in ignored.items():
                signal.signal(sig, previous.get(sig, handler))
    if problems:
        raise pt.ToolError("chart smoke cleanup failed: " + "; ".join(problems))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="platform_chart_smoke")
    sub = parser.add_subparsers(dest="command", required=True)
    e2e = sub.add_parser("e2e")
    for flag in ("helm", "kubectl", "kubeconfig", "run-name", "repo", "artifacts"):
        e2e.add_argument(f"--{flag}", required=True)
    e2e.add_argument("--timeout", type=int, default=pt.DEFAULT_TIMEOUT_SECONDS)
    return parser


def main(argv: Sequence[str] | None = None, deps: Deps | None = None) -> int:
    """Run the CLI; side effects are injectable for tests."""
    args = _build_parser().parse_args(argv)
    try:
        if args.timeout <= 0:
            raise pt.UsageError("--timeout must be positive")
        smoke_args = Args(
            args.helm,
            args.kubectl,
            args.kubeconfig,
            args.run_name,
            Path(args.repo),
            Path(args.artifacts),
            args.timeout,
        )
        run_smoke(smoke_args, deps or Deps())
    except pt.E2EError as exc:
        print(f"chart smoke failed: {exc}", file=sys.stderr)
        return 1
    except (pt.UsageError, tpt.UsageError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except pt.ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
