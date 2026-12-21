"""Web-profile smoke of scripts/platform_chart_smoke.py with a fake cluster (S7.8)."""

from __future__ import annotations

import copy
import importlib
import json
import signal
import subprocess  # nosec B404
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_platform_tree_support import ROOT, pt, tpt

cs = importlib.import_module("platform_chart_smoke")

RUN = "ptree-test"
NAMESPACE = f"chart-smoke-{RUN}"
MOUNT = "/srv/runtime-config"
INIT_LOG = (
    f"chart-smoke: init wrote {MOUNT}/runtime-config.json\n"
    "chart-smoke: init-root write denied (read-only)\n"
)
MAIN_LOG = (
    f"chart-smoke: main read {MOUNT}/runtime-config.json\n"
    "chart-smoke: main-mount write denied (read-only)\n"
    "chart-smoke: main-root write denied (read-only)\n"
)
DUPLICATE = (
    'HTTPRoute "website-duplicate-parents" is invalid: spec.parentRefs: '
    'Invalid value: "array": sectionName must be unique'
)
SECURE = {
    "allowPrivilegeEscalation": False,
    "readOnlyRootFilesystem": True,
    "runAsNonRoot": True,
    "capabilities": {"drop": ["ALL"]},
}
MOUNTS = [
    {"name": "tmp", "mountPath": "/tmp"},
    {"name": "runtime-config", "mountPath": MOUNT, "readOnly": True},
]
VOLUMES = [
    {"name": "tmp", "emptyDir": {"sizeLimit": "64Mi"}},
    {"name": "runtime-config", "emptyDir": {"sizeLimit": "64Mi"}},
]
POD_SECURITY = {"runAsNonRoot": True, "seccompProfile": {"type": "RuntimeDefault"}}
INIT_ENV = [{"name": "RUNTIME_CONFIG_TARGET_DIR", "value": MOUNT}]
ROLLOUT: dict[str, Any] = {
    "apiVersion": "argoproj.io/v1alpha1",
    "kind": "Rollout",
    "metadata": {"name": "website", "namespace": NAMESPACE},
    "spec": {
        "template": {
            "metadata": {"labels": {"app.kubernetes.io/name": "website"}},
            "spec": {
                "serviceAccountName": "website",
                "securityContext": POD_SECURITY,
                "initContainers": [
                    {
                        "name": "runtime-config",
                        "image": "ghcr.io/x@sha256:" + "a" * 64,
                        "command": ["node", "render.mjs"],
                        "args": ["unused"],
                        "env": INIT_ENV,
                        "securityContext": SECURE,
                        "volumeMounts": [
                            {"name": "runtime-config", "mountPath": MOUNT},
                            {"name": "tmp", "mountPath": "/tmp"},
                        ],
                    }
                ],
                "containers": [
                    {
                        "name": "website",
                        "image": "ghcr.io/x@sha256:" + "a" * 64,
                        "securityContext": SECURE,
                        "volumeMounts": MOUNTS,
                    }
                ],
                "volumes": VOLUMES,
            },
        }
    },
}
ROBOTS = {"set": [{"name": "X-Robots-Tag", "value": "noindex, nofollow"}]}
ROUTE: dict[str, Any] = {
    "apiVersion": "gateway.networking.k8s.io/v1",
    "kind": "HTTPRoute",
    "metadata": {"name": "website", "namespace": NAMESPACE},
    "spec": {
        "parentRefs": [{"name": "edge", "namespace": "edge", "sectionName": "http"}],
        "hostnames": ["vilnacrmtest.com"],
        "rules": [
            {
                "backendRefs": [{"name": "website", "port": 8080}],
                "filters": [
                    {
                        "type": "ResponseHeaderModifier",
                        "responseHeaderModifier": ROBOTS,
                    }
                ],
            }
        ],
    },
}


def done(stdout: str = "", code: int = 0, stderr: str = "") -> Any:
    return subprocess.CompletedProcess([], code, stdout, stderr)


def render(*docs: Any) -> str:
    body = "".join(f"---\n{yaml.safe_dump(doc)}" for doc in docs)
    return body + "--- not-a-mapping\n"


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class Cluster:
    """A scripted helm and kubectl for the smoke."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.inputs: list[Any] = []
        self.render = render(ROLLOUT, ROUTE)
        self.crd_exists = False
        self.dup_error: str | None = DUPLICATE
        self.phases = ["Pending", "Succeeded"]
        self.codes: tuple[int, int] = (0, 0)
        self.no_statuses = False
        self.logs = {"runtime-config": INIT_LOG, "website": MAIN_LOG}
        self.fail: dict[str, Any] = {}

    def __call__(
        self,
        argv: list[str],
        *,
        timeout: float,
        input_text: Any = None,
        env: Any = None,
    ) -> Any:
        self.calls.append(list(argv))
        self.inputs.append(input_text)
        joined = " ".join(argv)
        for needle, result in self.fail.items():
            if needle in joined:
                return result
        if argv[1] == "template":
            return done(self.render)
        if "--dry-run=server" in argv:
            return self.dry_run(json.loads(input_text))
        if "get crd" in joined:
            return done("customresourcedefinition/x\n" if self.crd_exists else "")
        if "get pod " in joined:
            return done(json.dumps(self.pod()))
        if "logs" in argv:
            return done(self.logs[argv[argv.index("-c") + 1]])
        return done("ok\n")

    def dry_run(self, obj: Any) -> Any:
        refs = obj["spec"]["parentRefs"]
        if len(refs) == 2 and refs[0] == refs[1] and self.dup_error is not None:
            return done("", 1, self.dup_error)
        admitted = copy.deepcopy(obj)
        for ref in admitted["spec"]["parentRefs"]:
            ref.setdefault("group", "gateway.networking.k8s.io")
            ref.setdefault("kind", "Gateway")
        return done(json.dumps(admitted))

    def pod(self) -> Any:
        phase = self.phases.pop(0) if len(self.phases) > 1 else self.phases[0]
        status: dict[str, Any] = {"phase": phase}
        if self.no_statuses:
            return {"status": status}
        if phase == "Pending":
            waiting = {"waiting": {"reason": "PodInitializing"}}
            status["initContainerStatuses"] = [
                {"name": "runtime-config", "state": waiting}
            ]
            status["containerStatuses"] = [
                {"name": "website", "state": {"running": {}}}
            ]
        else:
            init, main = self.codes
            status["initContainerStatuses"] = [
                {
                    "name": "runtime-config",
                    "state": {"terminated": {"exitCode": init}},
                }
            ]
            status["containerStatuses"] = [
                {"name": "website", "state": {"terminated": {"exitCode": main}}}
            ]
        return {"status": status}


def argv(tmp_path: Path, timeout: str = "60") -> list[str]:
    return [
        "e2e",
        "--helm",
        "helm",
        "--kubectl",
        "kubectl",
        "--kubeconfig",
        str(tmp_path / "kubeconfig"),
        "--run-name",
        RUN,
        "--repo",
        str(ROOT),
        "--artifacts",
        str(tmp_path / "artifacts"),
        "--timeout",
        timeout,
    ]


def run(tmp_path: Path, cluster: Cluster, timeout: str = "60") -> int:
    clock = Clock()
    deps = cs.Deps(cluster, clock.sleep, clock.monotonic)
    return cs.main(argv(tmp_path, timeout), deps)


def evidence(tmp_path: Path) -> str:
    return (tmp_path / "artifacts" / cs.EVIDENCE).read_text(encoding="utf-8")


def created(cluster: Cluster, kind: str) -> Any:
    for call, text in zip(cluster.calls, cluster.inputs, strict=True):
        if "create" not in call or not text or not text.startswith("{"):
            continue
        if json.loads(text).get("kind") == kind:
            return json.loads(text)
    raise AssertionError(f"no {kind} was created")


def deleted(cluster: Cluster, kind: str) -> bool:
    return any(call[3:5] == ["delete", kind] for call in cluster.calls)


def make_smoke(tmp_path: Path, cluster: Cluster) -> Any:
    clock = Clock()
    args = cs.Args("helm", "kubectl", "kc", RUN, ROOT, tmp_path / "a", 60)
    deps = cs.Deps(cluster, clock.sleep, clock.monotonic)
    kube = pt.Kube("kubectl", "kc", cluster, 60, clock.sleep, clock.monotonic)
    return cs.Smoke(args, deps, kube, "img")


def test_smoke_passes_and_keeps_the_template(tmp_path: Path) -> None:
    cluster = Cluster()
    before = signal.getsignal(signal.SIGTERM)
    assert run(tmp_path, cluster) == 0
    assert signal.getsignal(signal.SIGTERM) == before
    helm = cluster.calls[0]
    assert helm[:3] == ["helm", "template", cs.plc.RELEASE]
    assert helm[4:6] == ["--namespace", NAMESPACE]
    assert helm[-1].endswith("values/valid/web.yaml")
    pod = created(cluster, "Pod")
    spec = pod["spec"]
    init, main = spec["initContainers"][0], spec["containers"][0]
    image = tpt._probe_image(ROOT)
    assert init["image"] == main["image"] == image
    assert init["command"][:4] == ["sh", "-c", cs.INIT_SCRIPT, "init"]
    assert main["command"][:5] == ["sh", "-c", cs.MAIN_SCRIPT, "main", MOUNT]
    assert "args" not in init
    assert init["securityContext"] == main["securityContext"] == SECURE
    assert init["env"] == INIT_ENV
    assert main["volumeMounts"] == MOUNTS
    assert spec["volumes"] == VOLUMES
    assert spec["securityContext"] == {**POD_SECURITY, "runAsUser": 65534}
    assert spec["restartPolicy"] == "Never"
    assert "serviceAccountName" not in spec
    assert pod["metadata"]["labels"][pt.E2E_LABEL] == RUN
    joined = [" ".join(call) for call in cluster.calls]
    sa_wait = next(
        i for i, c in enumerate(joined) if "--for=create serviceaccount/default" in c
    )
    pod_create = next(
        i
        for i, (c, text) in enumerate(zip(joined, cluster.inputs, strict=True))
        if "create -f -" in c and text and '"kind": "Pod"' in text
    )
    assert f"--namespace {NAMESPACE}" in joined[sa_wait]
    assert sa_wait < pod_create
    namespace = created(cluster, "Namespace")
    labels = namespace["metadata"]["labels"]
    assert labels["pod-security.kubernetes.io/enforce"] == "restricted"
    crd_text = (ROOT / cs.HTTPROUTE_CRD).read_text(encoding="utf-8")
    crd_calls = [
        call
        for call, text in zip(cluster.calls, cluster.inputs, strict=True)
        if text == crd_text
    ]
    assert [call[3:6] for call in crd_calls] == [["create", "-f", "-"]]
    assert not any(
        "apply" in call and "--dry-run=server" not in call for call in cluster.calls
    )
    assert deleted(cluster, "namespace") and deleted(cluster, "crd")
    text = evidence(tmp_path)
    for needle in (
        image,
        "HTTPRoute website admitted",
        "duplicate parentRefs rejected",
        "init-root write denied",
        "main-root write denied",
        "Established",
        "chart-smoke: passed",
        "delete namespace",
    ):
        assert needle in text


def test_timeout_must_be_positive(tmp_path: Path) -> None:
    assert run(tmp_path, Cluster(), "0") == 2


def test_incomplete_probe_image_is_a_usage_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_repo: Path) -> str:
        raise tpt.UsageError("incomplete")

    monkeypatch.setattr(cs.tpt, "_probe_image", broken)
    assert run(tmp_path, Cluster()) == 2


def test_render_failure_creates_nothing(tmp_path: Path) -> None:
    cluster = Cluster()
    cluster.fail["helm template"] = done("", 1, "boom")
    assert run(tmp_path, cluster) == 3
    assert "chart-smoke: failed:" in evidence(tmp_path)
    assert not deleted(cluster, "namespace")


def test_render_must_be_yaml(tmp_path: Path) -> None:
    cluster = Cluster()
    cluster.render = "a: ["
    assert run(tmp_path, cluster) == 3


def test_stage_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(cs.shutil, "copytree", broken)
    with pytest.raises(pt.ToolError, match="cannot stage"):
        cs._stage(ROOT, tmp_path)


def test_render_needs_one_rollout(tmp_path: Path) -> None:
    cluster = Cluster()
    cluster.render = render(ROUTE)
    assert run(tmp_path, cluster) == 1
    assert "has 0 Rollout objects" in evidence(tmp_path)


def test_crd_needs_a_pin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cs.plc, "CRD_SOURCES", ())
    cluster = Cluster()
    assert run(tmp_path, cluster) == 2
    assert deleted(cluster, "namespace") and not deleted(cluster, "crd")


def test_crd_digest_must_match(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cs.plc, "CRD_SOURCES", ((cs.HTTPROUTE_CRD, "0" * 64),))
    assert run(tmp_path, Cluster()) == 3


def test_existing_crd_is_left_alone(tmp_path: Path) -> None:
    cluster = Cluster()
    cluster.crd_exists = True
    assert run(tmp_path, cluster) == 1
    assert not deleted(cluster, "crd")


def test_dry_run_output_must_be_json(tmp_path: Path) -> None:
    cluster = Cluster()
    cluster.fail["--dry-run=server"] = done("not json")
    assert run(tmp_path, cluster) == 3


def test_dry_run_must_keep_rendered_fields(tmp_path: Path) -> None:
    cluster = Cluster()
    cluster.fail["--dry-run=server"] = done("[]")
    assert run(tmp_path, cluster) == 1
    assert "drops rendered fields" in evidence(tmp_path)


def test_contains() -> None:
    assert cs._contains({"a": [1]}, {"a": [1], "b": 2})
    assert not cs._contains({"a": 1}, {})
    assert not cs._contains({"a": 1}, [])
    assert not cs._contains([1], [1, 2])
    assert not cs._contains([1], {})
    assert not cs._contains(1, 2)


def test_duplicate_parents_must_be_rejected(tmp_path: Path) -> None:
    cluster = Cluster()
    cluster.dup_error = None
    assert run(tmp_path, cluster) == 1
    assert "two identical parentRefs was admitted" in evidence(tmp_path)


def test_duplicate_parents_rejected_for_another_reason(tmp_path: Path) -> None:
    cluster = Cluster()
    cluster.dup_error = "forbidden: quota"
    assert run(tmp_path, cluster) == 1
    assert "another reason" in evidence(tmp_path)


def test_route_needs_parent_refs(tmp_path: Path) -> None:
    route = copy.deepcopy(ROUTE)
    del route["spec"]["parentRefs"]
    with pytest.raises(pt.E2EError, match="no parentRefs"):
        cs.check_duplicate_parents(make_smoke(tmp_path, Cluster()), route)


def test_runtime_mount_rules() -> None:
    writable = {"volumeMounts": ["x", {"name": "runtime-config", "mountPath": MOUNT}]}
    with pytest.raises(pt.E2EError, match="writable"):
        cs._runtime_mount(writable)
    with pytest.raises(pt.E2EError, match="does not mount"):
        cs._runtime_mount({"volumeMounts": [{"name": "tmp"}]})


def test_smoke_pod_needs_one_init_and_one_main() -> None:
    rollout = copy.deepcopy(ROLLOUT)
    del rollout["spec"]["template"]["spec"]["initContainers"]
    with pytest.raises(pt.E2EError, match="exactly one"):
        cs.smoke_pod(rollout, NAMESPACE, "img", RUN)
    rollout = copy.deepcopy(ROLLOUT)
    rollout["spec"]["template"]["spec"]["containers"] = ["x"]
    with pytest.raises(pt.E2EError, match="exactly one"):
        cs.smoke_pod(rollout, NAMESPACE, "img", RUN)


def test_smoke_pod_keeps_a_template_user() -> None:
    rollout = copy.deepcopy(ROLLOUT)
    rollout["spec"]["template"]["spec"]["securityContext"]["runAsUser"] = 1000
    pod = cs.smoke_pod(rollout, NAMESPACE, "img", RUN)
    assert pod["spec"]["securityContext"]["runAsUser"] == 1000
    del rollout["spec"]["template"]["spec"]["securityContext"]
    pod = cs.smoke_pod(rollout, NAMESPACE, "img", RUN)
    assert pod["spec"]["securityContext"] == {"runAsUser": 65534}


def test_pod_must_finish(tmp_path: Path) -> None:
    cluster = Cluster()
    cluster.phases = ["Pending"]
    assert run(tmp_path, cluster) == 1
    assert "runtime-config=PodInitializing" in evidence(tmp_path)


def test_pod_exit_codes_are_reported(tmp_path: Path) -> None:
    cluster = Cluster()
    cluster.phases, cluster.codes = ["Failed"], (0, 4)
    assert run(tmp_path, cluster) == 1
    assert "main exit=4" in evidence(tmp_path)


def test_pod_without_statuses(tmp_path: Path) -> None:
    cluster = Cluster()
    cluster.phases, cluster.no_statuses = ["Failed"], True
    assert run(tmp_path, cluster) == 1
    assert "init exit=None" in evidence(tmp_path)


def test_missing_logs_fail_the_smoke(tmp_path: Path) -> None:
    cluster = Cluster()
    cluster.fail["logs web-smoke"] = done("", 1, "not started")
    assert run(tmp_path, cluster) == 1
    text = evidence(tmp_path)
    assert "logs unavailable" in text and "logs lack" in text


def test_cleanup_problem_is_a_tool_error(tmp_path: Path) -> None:
    cluster = Cluster()
    cluster.fail["delete namespace"] = done("", 1, "stuck")
    assert run(tmp_path, cluster) == 3
    assert "cleanup problem: delete namespace" in evidence(tmp_path)


@pytest.mark.parametrize("script", [cs.INIT_SCRIPT, cs.MAIN_SCRIPT])
def test_scripts_are_valid_sh(script: str) -> None:
    subprocess.run(["sh", "-n", "-c", script], check=True)  # nosec B603 B607


def test_failed_namespace_create_does_not_authorize_its_deletion(
    tmp_path: Path,
) -> None:
    """A pre-existing namespace (reused run name) is never deleted."""
    cluster = Cluster()
    cluster.fail["create -f -"] = done("", 1, "namespaces already exists")
    assert run(tmp_path, cluster) == 3
    assert not deleted(cluster, "namespace") and not deleted(cluster, "crd")


def test_lost_crd_race_does_not_authorize_its_deletion(tmp_path: Path) -> None:
    """Only the run whose CRD create succeeded deletes the CRD."""
    cluster = Cluster()
    crd_text = (ROOT / cs.HTTPROUTE_CRD).read_text(encoding="utf-8")
    original = cluster.__call__

    def racing(argv: list[str], **kwargs: Any) -> Any:
        if kwargs.get("input_text") == crd_text:
            cluster.calls.append(list(argv))
            cluster.inputs.append(crd_text)
            return done("", 1, "customresourcedefinitions already exists")
        return original(argv, **kwargs)

    clock = Clock()
    deps = cs.Deps(racing, clock.sleep, clock.monotonic)
    assert cs.main(argv(tmp_path), deps) == 3
    assert deleted(cluster, "namespace") and not deleted(cluster, "crd")
