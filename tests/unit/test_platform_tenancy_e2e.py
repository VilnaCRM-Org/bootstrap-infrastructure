"""stage and e2e of scripts/platform_tenancy.py with a fake cluster (T24, T29, T31)."""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import signal
import subprocess  # nosec B404
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_platform_tree_support import (
    FIXTURES,
    ROOT,
    add_tenancy,
    make_tree,
    pt,
    tps,
    tpt,
)

RUN = "ptree-test"
URL = "git://172.18.0.1:9418/platform.git"
SHA = "f" * 40
LISTENER_IP = "198.51.100.10"
NETWORK = f"{RUN}-ext"
OVERLAP = "Pool overlaps with other one on this address space"
IMAGE = f"alpine:3.22.8@sha256:{'a' * 64}"
FIXTURE_TENANTS = FIXTURES / "tenants"
PSA_LABEL = "pod-security.kubernetes.io/enforce"


def expected_classes() -> list[Any]:
    text = (ROOT / pt.PRIORITY_FILE).read_text(encoding="utf-8")
    return [doc for doc in yaml.safe_load_all(text) if doc]


def done(stdout: str = "", code: int = 0, stderr: str = "") -> Any:
    return subprocess.CompletedProcess([], code, stdout, stderr)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def pod_ip(key: str) -> str:
    return f"10.42.0.{list(tpt.PODS).index(key) + 2}"


def reply(rc: int = 0, out: str = "", err: str = "") -> Any:
    return done(out, rc, err)


class Lab:
    """A scripted kubectl and docker that answers like the k3d e2e cluster."""

    def __init__(self, root: Path, repo: Path) -> None:
        self.root, self.repo = root, repo
        self.calls: list[list[str]] = []
        self.inputs: list[Any] = []
        self.envs: list[Any] = []
        self.existing_namespaces: set[str] = set()
        self.existing: set[str] = set()
        self.overlaps = 0
        self.fail: dict[str, Any] = {}
        self.flip: set[tuple[str, str, int]] = set()
        self.closed_open: set[tuple[str, str, int]] = set()
        self.synced: set[str] = set()
        self.rejected: set[str] = set()
        self.leaks: list[str] = []
        self.revision = SHA
        self.source = URL
        self.identity: dict[str, list[str]] = {}
        self.defaults: Any = {
            "requests": {"cpu": "50m", "memory": "64Mi", "ephemeral-storage": "64Mi"},
            "limits": {"memory": "256Mi", "ephemeral-storage": "256Mi"},
        }
        self.classes: list[Any] | None = None
        self.prod_reads = 0
        self.prod_replaced = False
        self.prod_phase = "Running"
        self.prod_deleting = False
        self.admit_override: dict[str, Any] = {}
        self.garbage = False
        self.partial = False
        self.signal_on: str | None = None
        self.job_fails = False
        self.listener = LISTENER_IP
        self.psa_level = "restricted"
        self.resources: dict[str, Any] = {}
        self.dirty = False
        self.relabel_state = "Rejected"
        self.shared_uids: list[str] = []
        self.shared_state = "Refused"
        self.relabel_labels: dict[str, str] = {}
        self.live_edit: Any = None
        self.app_project = tpt.TENANCY_PROJECT
        self.extra_apps: list[Any] = []
        self.set_errors = [tps.REJECTED]
        self.discovered = list(tps.FIXTURE_APPS)
        self.discovered_edit: Any = None

    # -- runner ------------------------------------------------------------
    def __call__(self, argv: list[str], **kwargs: Any) -> Any:
        self.calls.append(list(argv))
        self.inputs.append(kwargs.get("input"))
        self.envs.append(kwargs.get("env"))
        joined = " ".join(argv)
        if self.signal_on and self.signal_on in joined:
            self.signal_on = None
            os.kill(os.getpid(), signal.SIGTERM)
        for needle, result in self.fail.items():
            if needle in joined:
                if isinstance(result, BaseException):
                    raise result
                return result
        if argv[0] == "docker":
            return self.docker(argv)
        if argv[0] == "git":
            return reply(0, "a" * 40 + "\n" if "rev-parse" in argv else self.status())
        return self.kubectl(argv, kwargs.get("input"))

    def ran(self, needle: str) -> int:
        return sum(needle in " ".join(call) for call in self.calls)

    def position(self, needle: str) -> int:
        return next(i for i, c in enumerate(self.calls) if needle in " ".join(c))

    def status(self) -> str:
        return " M scripts/x.py\n" if self.dirty else ""

    # -- docker ------------------------------------------------------------
    def docker(self, argv: list[str]) -> Any:
        if argv[1:3] == ["network", "create"] and self.overlaps > 0:
            self.overlaps -= 1
            return reply(1, "", OVERLAP)
        if "--ip" in argv:
            self.listener = argv[argv.index("--ip") + 1]
        return reply(0, "id\n")

    # -- kubectl -----------------------------------------------------------
    def kubectl(self, argv: list[str], text: str | None) -> Any:
        args = argv[3:]
        joined = " ".join(args)
        if "exec" in args:
            return self.exec(args)
        for needle, handler in (
            ("get applicationsets.argoproj.io", self.fixture_set),
            ("get applications.argoproj.io", self.applications),
            ("get namespaces -l", self.namespaces),
            ("get namespaces probe-svc-test", self.psa),
            ("get namespaces,networkpolicies", self.live),
            ("get namespace ", self.namespace),
            ("get crd ", self.crd),
            ("get priorityclasses", self.priority),
            ("get pod np-t13-prod-ok", self.prod_pod),
            ("get configmaps,", self.escapes),
            ("get configmap provision-fixture-t24", self.shared_object),
            ("get pods --all-namespaces", self.pods),
            ("get pod np-t13-ok", self.t13_pod),
            ("create -f -", lambda _j: self.create(text)),
            ("wait --for=condition=complete", self.job_wait),
        ):
            if needle in joined:
                return handler(joined)
        return reply(0, "ok\n")

    def applications(self, _joined: str) -> Any:
        names = [
            f"tenancy-{p.stem}" for p in (self.root / pt.TENANTS_DIR).glob("*.yaml")
        ]
        items = [self.app(name, self.source, self.revision) for name in names]
        for item in items:
            item["spec"]["project"] = self.app_project
        items += self.extra_apps
        for item in items[: len(names)]:
            stem = item["metadata"]["name"].removeprefix("tenancy-")
            item["status"]["resources"] = self.resources.get(stem, self.managed(stem))
        for case in tpt.TENANT_PROJECT_CASES:
            items.append(self.rejection(*case))
        items.append(self.relabel())
        items.append(self.shared_app())
        for _rel, name in tpt.POSITIVE_APPS:
            status = "Synced" if name in self.synced or not self.synced else "OutOfSync"
            items.append(
                {"metadata": {"name": name}, "status": {"sync": {"status": status}}}
            )
        if self.garbage:
            items.append("not-an-app")
        items += [self.discovered_app(name) for name in self.discovered]
        return reply(0, json.dumps({"items": items}))

    def fixture_set(self, _joined: str) -> Any:
        conditions = [
            {"type": "ParametersGenerated", "status": "True", "message": "ok"},
            *(
                {"type": "ErrorOccurred", "status": "True", "message": text}
                for text in self.set_errors
            ),
        ]
        return reply(0, json.dumps({"status": {"conditions": conditions}}))

    def discovered_app(self, name: str) -> Any:
        """What Argo CD v3.6.3 makes of the fixture release of ``name``."""
        service = name.removesuffix("-test")
        base = self.repo / tpt.FIXTURE_REL / "src/services/releases"
        record = yaml.safe_load((base / service / "release.yaml").read_text())
        spec = {
            "project": name,
            "source": tps.expected_source(service, "test", record),
            "destination": {"server": pt.IN_CLUSTER, "namespace": name},
            "ignoreDifferences": [tps.ROUTE_WEIGHTS, tps.SERVICE_SELECTOR],
        }
        notes = {"other": "x", **tps.expected_annotations(record)}
        if self.discovered_edit:
            self.discovered_edit(spec, notes)
        meta = {"name": name, "annotations": notes}
        return {"metadata": meta, "spec": spec, "status": {}}

    def managed(self, stem: str) -> list[Any]:
        return [
            {"group": group, "kind": kind, "namespace": namespace, "name": name}
            for group, kind, namespace, name in sorted(
                tpt._expected_resources(self.root, stem)
            )
        ]

    def shared_object(self, _joined: str) -> Any:
        """The ConfigMap of T24; its uid changes when T34 replaced it."""
        uid = self.shared_uids.pop(0) if self.shared_uids else "uid-t24"
        return reply(0, json.dumps({"metadata": {"uid": uid}}))

    def shared_app(self) -> Any:
        message = (
            "Shared resource found: ConfigMap/provision-fixture-t24 is part of "
            "applications argocd/fixture-t34-test-kafka and fixture-t24-test-kafka"
        )
        status = {"sync": {"status": "OutOfSync"}, "operationState": {}}
        status["operationState"] = {"phase": "Running", "message": message}
        if self.shared_state != "Refused":
            status = {"sync": {"status": self.shared_state}}
        return {"metadata": {"name": "fixture-t34-test-kafka"}, "status": status}

    def relabel(self) -> Any:
        status: dict[str, Any] = {"sync": {"status": self.relabel_state}}
        if self.relabel_state == "Failed":
            status = {
                "sync": {"status": "OutOfSync"},
                "operationState": {"phase": "Failed"},
            }
        if self.relabel_state == "Rejected":
            message = (
                "tasks are not valid: resource :Namespace is not permitted "
                "in project 'probe-svc-test'. Retrying"
            )
            status = {
                "sync": {"status": "OutOfSync"},
                "operationState": {"phase": "Running", "message": message},
            }
        if self.relabel_state == "Condition":
            condition = {"type": "ComparisonError", "message": "transient"}
            status = {"sync": {"status": "OutOfSync"}, "conditions": [condition]}
        if self.relabel_state == "Running":
            status = {"sync": {"status": "OutOfSync"}}
        return {"metadata": {"name": "fixture-t33"}, "status": status}

    def psa(self, _joined: str) -> Any:
        tenant = tpt._load_tenant(self.root, tpt.RELABEL_TENANT)
        labels = dict(tpt._namespace_object(tenant, "test")["metadata"]["labels"])
        labels["kubernetes.io/metadata.name"] = "probe-svc-test"
        labels.update(self.relabel_labels)
        return reply(0, json.dumps({"metadata": {"labels": labels}}))

    def live(self, _joined: str) -> Any:
        items = []
        for path in sorted((self.root / pt.TENANTS_DIR).glob("*.yaml")):
            for key, obj in tpt._tenant_objects(self.root, path.stem).items():
                item = copy.deepcopy(obj)
                if item["kind"] == "Namespace":
                    item["metadata"]["labels"]["kubernetes.io/metadata.name"] = key[2]
                if self.live_edit and self.live_edit(key, item) is False:
                    continue
                items.append(item)
        return reply(0, json.dumps({"items": items}))

    @staticmethod
    def app(name: str, source: str, revision: str) -> Any:
        return {
            "metadata": {"name": name},
            "spec": {"project": tpt.TENANCY_PROJECT, "source": {"repoURL": source}},
            "status": {
                "reconciledAt": "2026-12-20T10:00:00Z",
                "sync": {"status": "Synced", "revision": revision},
                "health": {"status": "Healthy"},
            },
        }

    def rejection(self, _rel: str, name: str, project: str, needle: str) -> Any:
        if name in self.rejected:
            return {
                "metadata": {"name": name},
                "status": {"sync": {"status": "Synced"}},
            }
        text = needle.replace("<p>", project).replace("\\", "")
        text = text.replace("in project (?:'", "in project '").replace(
            "'|" + project + ")(?![w-])", "'"
        )
        text = re.sub(r"\(\?!.*?\)", "", text)
        message = text.replace("(?:'" + project + "'|" + project + ")", f"'{project}'")
        condition = {"type": "InvalidSpecError", "message": message}
        return {"metadata": {"name": name}, "status": {"conditions": [condition]}}

    def namespaces(self, joined: str) -> Any:
        selector = joined.split("get namespaces -l ")[1].split()[0]
        if selector in self.identity:
            return reply(0, "\n".join(self.identity[selector]))
        match = re.fullmatch(
            r"vilna.io/service=(.+),vilna.io/env=(prod|test)", selector
        )
        assert match
        name = match[1] if match[2] == "prod" else f"{match[1]}-test"
        return reply(0, f"namespace/{name}\n")

    def namespace(self, joined: str) -> Any:
        name = joined.split("get namespace ")[1].split()[0]
        return reply(
            0, f"namespace/{name}\n" if name in self.existing_namespaces else ""
        )

    def crd(self, _joined: str) -> Any:
        return reply(
            0, "customresourcedefinition/x\n" if "crd" in self.existing else ""
        )

    def priority(self, _joined: str) -> Any:
        if self.classes is not None:
            return reply(0, json.dumps({"items": self.classes}))
        items = [copy.deepcopy(d) for d in expected_classes()]
        for item in items:
            item.pop("description")
            item.pop("globalDefault")
        return reply(0, json.dumps({"items": items}))

    def prod_pod(self, _joined: str) -> Any:
        self.prod_reads += 1
        replaced = self.prod_replaced and self.prod_reads > 1
        meta: dict[str, Any] = {"uid": "uid-2" if replaced else "uid-1"}
        if self.prod_deleting and self.prod_reads > 1:
            meta["deletionTimestamp"] = "2026-12-21T01:00:00Z"
        pod = {"metadata": meta, "status": {"phase": self.prod_phase}}
        return reply(0, json.dumps(pod))

    def escapes(self, _joined: str) -> Any:
        items = [
            {"kind": "ConfigMap", "metadata": {"name": name}} for name in self.leaks
        ]
        items.append({"kind": "ConfigMap", "metadata": {"name": "kube-root-ca.crt"}})
        return reply(0, json.dumps({"items": items}))

    def pods(self, _joined: str) -> Any:
        items = []
        for key, pod in tpt.PODS.items():
            ip = "" if self.partial and key == "web" else pod_ip(key)
            meta = {"namespace": pod.ns, "name": pod.name}
            items.append({"metadata": meta, "status": {"podIP": ip}})
        return reply(0, json.dumps({"items": items}))

    def t13_pod(self, _joined: str) -> Any:
        pod = {"spec": {"containers": [{"resources": self.defaults}]}}
        return reply(0, json.dumps(pod))

    def create(self, text: str | None) -> Any:
        obj = json.loads(text or "{}")
        name = obj.get("metadata", {}).get("name", "")
        if name in self.admit_override:
            return self.admit_override[name]
        rejected = {
            "fixture-escape-kafka": "denied by vilna-kafka-tenant",
            "np-t13-priv": "forbidden: violates PodSecurity restricted:latest",
            "np-t13-nodeports": "exceeded quota: tenancy, services.nodeports=1",
            "np-t13-loadbalancers": "exceeded quota: tenancy, services.loadbalancers=1",
            "np-t13-high": "exceeded quota: deny-other-priority, requested: pods=1",
            "np-t13-none": "exceeded quota: deny-other-priority, requested: pods=1",
            "np-t13-plat": "exceeded quota: deny-platform-priority, requested: pods=1",
            "np-t13-over": "exceeded quota: tenancy, requested: requests.cpu=2",
        }
        if name in rejected:
            return reply(1, "", rejected[name])
        return reply(0, "created\n")

    def job_wait(self, joined: str) -> Any:
        failing = "np-backup-job" in joined and self.job_fails
        return reply(1, "", "timed out waiting") if failing else reply(0, "ok\n")

    def exec(self, args: list[str]) -> Any:
        pod = args[args.index("exec") + 1]
        key = next(
            k
            for k, p in tpt.PODS.items()
            if p.name == pod and p.ns == args[args.index("--namespace") + 1]
        )
        script = args[-1]
        if self.garbage:
            return reply(0, "garbage")
        out = []
        for index, command in re.findall(r"\(([^&]*?) && echo (\d+):open", script)[:0]:
            out.append(index)
        lines = re.findall(
            r"\((.*?) && echo (\d+):open \|\| echo \d+:blocked\) &", script
        )
        for command, index in lines:
            out.append(f"{index}:{self.state(key, command)}")
        if self.partial and "web" == key:
            out = out[:-1]
        return reply(0, "\n".join(out) + "\n")

    def state(self, key: str, command: str) -> str:
        if command.startswith("nslookup"):
            probe = next(p for p in tpt.MATRIX if p.src == key and p.dst == tpt.DNS_KEY)
        else:
            ip, port = re.search(r"-w 3 (\S+) (\d+)", command).groups()  # type: ignore[union-attr]
            dst = self.target(ip)
            probe = next(
                p for p in tpt.MATRIX if (p.src, p.dst, p.port) == (key, dst, int(port))
            )
        got = probe.expect
        triple = (probe.src, probe.dst, probe.port)
        if triple in self.flip:
            got = tpt.BLOCKED if got == tpt.OPEN else tpt.OPEN
        if triple in self.closed_open:
            got = tpt.BLOCKED
        return got

    def target(self, ip: str) -> str:
        if ip == self.listener:
            return tpt.EXTERNAL_KEY
        if ip == tpt.LINK_LOCAL_IP:
            return tpt.LINK_LOCAL_KEY
        return next(k for k in tpt.PODS if pod_ip(k) == ip)


class Env:
    def __init__(self, tmp: Path) -> None:
        self.repo = make_tree(tmp / "repo")
        shutil.copytree(
            ROOT / "tests/fixtures/platform",
            self.repo / "tests/fixtures/platform",
            dirs_exist_ok=True,
        )
        add_tenancy(self.repo, "api-gateway", "probe-svc")
        pins = self.repo / "platform/versions.yaml"
        data = pt._yaml().safe_load(pins.read_text(encoding="utf-8"))
        data["build_images"] = {
            "netpol-probe": {
                "image": "alpine",
                "tag": "3.22.8",
                "digest": f"sha256:{'a' * 64}",
            }
        }
        pins.write_text(json.dumps(data), encoding="utf-8")
        self.root = self.repo
        self.lab = Lab(self.root, self.repo)
        self.clock = Clock()
        self.artifacts = tmp / "artifacts"

    def argv(self, cluster: str = "k3d", *extra: str) -> list[str]:
        return [
            "e2e",
            "--cluster",
            cluster,
            "--kubectl",
            "kubectl",
            "--kubeconfig",
            "kc",
            "--run-name",
            RUN,
            "--git-url",
            URL,
            "--sha",
            SHA,
            "--root",
            str(self.root),
            "--repo",
            str(self.repo),
            "--artifacts",
            str(self.artifacts),
            "--timeout",
            "30",
            *extra,
        ]

    def deps(self) -> Any:
        return tpt.Deps(
            runner=self.lab, sleep=self.clock.sleep, monotonic=self.clock.monotonic
        )

    def run(self, cluster: str = "k3d", *extra: str) -> int:
        return tpt.main(self.argv(cluster, *extra), self.deps())


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


@pytest.fixture(autouse=True)
def restore_signals() -> Any:
    before = {
        sig: signal.getsignal(sig)
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
    }
    yield
    for sig, handler in before.items():
        assert signal.getsignal(sig) == handler


def lines(out: str) -> list[str]:
    return [
        line
        for line in out.splitlines()
        if line.startswith("e2e: netpol ") and " -> " in line
    ]


def pairs(line: str) -> tuple[str, str]:
    return (
        re.search(r"expected=(\w+)", line).group(1),
        re.search(r"got=(\w+)", line).group(1),
    )  # type: ignore[union-attr]


# --------------------------------------------------------------------- the matrix


def test_matrix_is_well_formed() -> None:
    assert tpt.unpaired(tpt.MATRIX) == []
    keys = set(tpt.PODS) | {tpt.EXTERNAL_KEY, tpt.LINK_LOCAL_KEY, tpt.DNS_KEY}
    assert {p.src for p in tpt.MATRIX} <= set(tpt.PODS)
    assert {p.dst for p in tpt.MATRIX} <= keys
    refs = [pod.ref for pod in tpt.PODS.values()]
    assert len(refs) == len(set(refs))
    cases = {case for p in tpt.MATRIX for case in p.case.split(",")}
    assert cases == {f"T{n}" for n in range(2, 12)}


def test_unpaired_finds_a_negative_without_control() -> None:
    bad = tpt.Probe("T3", "ext", "ll", 80, tpt.BLOCKED)
    only_source = [tpt.Probe("T1", "ext", "obs", 1, tpt.OPEN), bad]
    only_target = [tpt.Probe("T1", "open", "ll", 80, tpt.OPEN), bad]
    assert tpt.unpaired(only_source) == [bad]
    assert tpt.unpaired(only_target) == [bad]


def test_multi_pod_carries_every_in_cluster_class_label() -> None:
    assert set(tpt.PODS["multi"].labels) == {
        f"vilna.io/egress-{name}"
        for name in (
            "observability",
            "flags",
            "kafka",
            "valkey",
            "valkey-history",
            "databases",
            "mail",
            "logs",
        )
    }
    assert tpt.PODS["ext"].labels == {"vilna.io/egress": "external"}
    assert tpt.PODS["route"].labels == {"vilna.io/egress-gateway-control": "true"}


def test_pod_and_job_objects_are_psa_restricted() -> None:
    pod = tpt.pod_object(tpt.PODS["multi"], IMAGE, RUN)
    spec = pod["spec"]
    assert spec["securityContext"]["runAsUser"] == 65534
    assert spec["securityContext"]["runAsNonRoot"] is True
    assert spec["securityContext"]["seccompProfile"] == {"type": "RuntimeDefault"}
    container = spec["containers"][0]
    assert container["image"] == IMAGE
    assert container["securityContext"]["capabilities"] == {"drop": ["ALL"]}
    assert container["resources"]["limits"] == {"memory": "32Mi"}
    assert pod["metadata"]["labels"][tpt.RUN_LABEL] == RUN
    assert "nc -lk -p $p" in container["command"][2]
    job = tpt.job_object(tpt.JOBS[0], IMAGE, RUN, "10.42.0.9")
    assert job["spec"]["backoffLimit"] == 0
    template = job["spec"]["template"]
    assert template["metadata"]["labels"]["vilna.io/egress-gateway-control"] == "true"
    assert (
        "nc -z -w 3 10.42.0.9 8081" in template["spec"]["containers"][0]["command"][2]
    )


# ------------------------------------------------------------------ e2e passes


def test_k3d_e2e_proves_every_probe_and_cleans_up(env: Env, capsys: Any) -> None:
    assert env.run() == 0
    out = capsys.readouterr().out
    found = lines(out)
    assert len(found) == len(tpt.MATRIX) + len(tpt.JOBS)
    assert all(a == b for a, b in map(pairs, found))
    assert {
        c for line in found for c in re.search(r"case=(\S+)", line).group(1).split(",")
    } == {  # type: ignore[union-attr]
        f"T{n}" for n in range(2, 12)
    }
    assert (
        "e2e: netpol probe-svc-test/np-none -> dns:53 expected=open got=open case=T2"
        in out
    )
    assert (
        "e2e: netpol probe-svc-test/job/np-backup-job -> ext:443 "
        "expected=open got=open case=T9" in out
    )
    assert f"e2e: netpol matrix passed ({len(found)} probes)" in out
    assert (
        "e2e: namespace identity labels select one namespace per tenant and env" in out
    )
    assert "fixture-t18 rejected" in out and "fixture-t24-test-kafka synced" in out
    assert "e2e: admission privileged pod rejected" in out
    assert "e2e: admission foreign name in kafka-test rejected" in out
    artifact = (env.artifacts / "netpol.txt").read_text(encoding="utf-8").splitlines()
    assert artifact[0] == (
        f"e2e: source HEAD {'a' * 40} (clean); snapshot {SHA}; cluster k3d"
    )
    assert artifact[1:] == found
    assert (
        "e2e: fixture-t33 was rejected and left the labels of probe-svc-test intact"
        in out
    )
    assert "e2e: tenancy Application resources equal the contract" in out
    lab = env.lab
    assert (
        lab.ran(
            "docker network create --subnet 198.51.100.0/28 "
            f"--label {tpt.RUN_LABEL}={RUN} {NETWORK}"
        )
        == 1
    )
    assert lab.ran(f"--network {NETWORK} --ip {LISTENER_IP}") == 1
    assert lab.ran(f"docker network connect {NETWORK} k3d-{RUN}-server-0") == 1
    assert lab.ran(f"--network container:k3d-{RUN}-server-0 --cap-add NET_ADMIN") == 1
    assert lab.ran("ip addr add 169.254.169.254/32 dev lo") == 1
    for needle in (
        f"docker rm -f {RUN}-ext-listener",
        f"docker rm -f {RUN}-linklocal",
        f"docker network disconnect --force {NETWORK} k3d-{RUN}-server-0",
        f"docker network rm {NETWORK}",
        "delete pods,jobs,services,networkpolicies --all-namespaces "
        f"-l {tpt.RUN_LABEL}={RUN}",
        "delete applications.argoproj.io --namespace argocd fixture-t18",
        "delete namespace tenancy-open edge observability",
        "delete crd sealedsecrets.bitnami.com",
    ):
        assert lab.ran(needle) == 1, needle
    assert lab.position("docker network create") < lab.position("exec")
    assert lab.position("exec") < lab.position("docker rm -f")
    assert lab.position("delete pods,jobs") < lab.position("delete namespace")
    assert not any(re.search(r"\bsecrets?\b", " ".join(c).lower()) for c in lab.calls)


def test_probe_commands_never_touch_dns_names_or_the_host(env: Env) -> None:
    assert env.run() == 0
    scripts = [c[-1] for c in env.lab.calls if "exec" in c]
    dns = "nslookup kubernetes.default.svc.cluster.local "
    assert all("nc -z -w 3 " in s or dns in s for s in scripts)
    assert not any(re.search(r"nc -z -w 3 [a-z]", s) for s in scripts)
    docker = [c for c in env.lab.calls if c[0] == "docker"]
    assert not any("--privileged" in c or "host" in " ".join(c) for c in docker)


def test_positive_probes_converge_after_a_delay(env: Env, capsys: Any) -> None:
    original = env.lab.state
    seen = {"n": 0}

    def late(key: str, command: str) -> str:
        state = original(key, command)
        if key == "multi" and "nslookup" not in command and seen["n"] < 6:
            seen["n"] += 1
            return tpt.BLOCKED
        return state

    env.lab.state = late  # type: ignore[method-assign]
    assert env.run() == 0
    assert tpt.PROBE_RETRY_SECONDS in env.clock.sleeps
    assert all(a == b for a, b in map(pairs, lines(capsys.readouterr().out)))


def test_negative_probes_run_three_rounds_after_the_positives(env: Env) -> None:
    assert env.run() == 0
    execs = [c for c in env.lab.calls if "exec" in c and "np-none" in c]
    # round 1 of the positives, then three rounds of the negatives
    assert len(execs) >= 1 + tpt.NEGATIVE_ROUNDS
    blocked = [c[-1] for c in execs[1:]]
    assert len(set(blocked)) == 1
    assert execs.index(execs[0]) == 0


def test_a_probe_that_never_connects_fails_with_the_matrix_printed(
    env: Env, capsys: Any
) -> None:
    env.lab.closed_open.add(("ext", "ext", 587))
    assert env.run() == 1
    out, err = capsys.readouterr()
    assert (
        "e2e: netpol probe-svc-test/np-ext -> ext:587 expected=open got=blocked case=T9"
        in out
    )
    assert "1 probe(s) differ from the expectation" in err
    assert env.lab.ran("docker network rm") == 1
    assert (env.artifacts / "netpol.txt").is_file()
    assert sum(1 for s in env.clock.sleeps if s == tpt.PROBE_RETRY_SECONDS) >= 25


def test_a_negative_probe_that_connects_fails(env: Env, capsys: Any) -> None:
    env.lab.flip.add(("ext", "ll", 80))
    assert env.run() == 1
    out, err = capsys.readouterr()
    assert "probe-svc-test/np-ext -> ll:80 expected=blocked got=open case=T3" in out
    assert "differ from the expectation" in err
    assert env.lab.ran(f"docker rm -f {RUN}-linklocal") == 1


def test_a_failed_job_is_reported(env: Env, capsys: Any) -> None:
    env.lab.job_fails = True
    assert env.run() == 1
    out = capsys.readouterr().out
    assert "job/np-backup-job -> ext:443 expected=open got=blocked case=T9" in out


def test_unexpected_exec_output_is_an_error(env: Env, capsys: Any) -> None:
    env.lab.garbage = True
    assert env.run() == 1
    assert "unexpected probe output" in capsys.readouterr().err


def test_the_monitoring_standin_is_open_only_for_its_own_pod() -> None:
    policy = tpt._monitoring_standin_policy(RUN)
    pod = tpt.pod_object(tpt.PODS["obs"], "image", RUN)
    selector = policy["spec"]["podSelector"]["matchLabels"]
    assert policy["metadata"]["namespace"] == pod["metadata"]["namespace"]
    assert selector == {tpt.RUN_LABEL: RUN}
    assert selector.items() <= pod["metadata"]["labels"].items()
    assert policy["spec"]["policyTypes"] == ["Ingress"]
    assert policy["spec"]["ingress"] == [{}]
    # The cleanup deletes network policies by the same label.
    assert policy["metadata"]["labels"] == {tpt.RUN_LABEL: RUN}


def test_probe_pods_need_an_ip(env: Env, capsys: Any) -> None:
    env.lab.partial = True
    assert env.run() == 1
    assert "probe pods without an IP: web" in capsys.readouterr().err


def test_a_matrix_with_an_uncontrolled_negative_is_refused(
    env: Env, capsys: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = tpt.Probe("T3", "ext", "ll", 99, tpt.BLOCKED)
    monkeypatch.setattr(tpt, "MATRIX", (*tpt.MATRIX, bad))
    assert env.run() == 1
    assert "negative probes without a positive control" in capsys.readouterr().err
    assert env.lab.ran("docker network rm") == 1


# --------------------------------------------------------------------------- kind


def test_kind_prints_the_skip_line_and_runs_no_probes(env: Env, capsys: Any) -> None:
    assert env.run("kind") == 0
    out = capsys.readouterr().out
    assert tpt.SKIP_LINE in out
    assert "enforcement proof runs on k3d with kube-router" in out
    assert lines(out) == []
    assert not any(c[0] == "docker" for c in env.lab.calls)
    assert env.lab.ran("exec") == 0
    assert "e2e: admission LimitRange defaults applied" in out
    assert "fixture-t23 rejected" in out
    skipped = (env.artifacts / "netpol.txt").read_text(encoding="utf-8").splitlines()
    assert skipped[1:] == [tpt.SKIP_LINE]
    assert skipped[0].startswith("e2e: source HEAD ")


# ---------------------------------------------------------- stand-ins that pre-exist


def test_existing_namespaces_and_crd_are_kept(env: Env, capsys: Any) -> None:
    env.lab.existing_namespaces = set(tpt.STANDIN_NAMESPACES)
    env.lab.existing = {"crd"}
    assert env.run() == 0
    assert "using the real SealedSecret CRD" in capsys.readouterr().out
    assert env.lab.ran("create namespace") == 0
    assert env.lab.ran("delete namespace tenancy-open") == 0
    assert env.lab.ran("delete crd") == 0
    assert env.lab.ran("condition=Established") == 0


def test_fixture_crd_is_installed_then_removed_and_no_class_is_made(
    env: Env, capsys: Any
) -> None:
    assert env.run() == 0
    assert "installed the fixture SealedSecret CRD" in capsys.readouterr().out
    crd = next(
        i
        for c, i in zip(env.lab.calls, env.lab.inputs)
        if "kind: CustomResourceDefinition" in (i or "")
    )
    assert yaml.safe_load(crd)["metadata"]["name"] == "sealedsecrets.bitnami.com"
    assert not any("PriorityClass" in (i or "") for i in env.lab.inputs)
    assert env.lab.ran("get priorityclasses") == 1
    assert env.lab.ran("delete priorityclass") == 0


# ------------------------------------------------------------------- network pool


def test_network_retries_the_next_28_when_the_subnet_overlaps(env: Env) -> None:
    env.lab.overlaps = 2
    assert env.run() == 0
    assert env.lab.ran("--subnet 198.51.100.32/28") == 1
    assert env.lab.ran(f"--ip 198.51.100.{32 + tpt.LISTENER_HOST}") == 1


def test_no_free_network_fails_and_cleans_up(env: Env, capsys: Any) -> None:
    env.lab.overlaps = 99
    assert env.run() == 1
    assert "no free /28 in 198.51.100.0/24" in capsys.readouterr().err
    assert env.lab.ran("docker network rm") == 0
    assert env.lab.ran("delete pods,jobs") == 1


# ------------------------------------------------------------- tenancy apps (T27, T28)


def test_tenancy_applications_must_sync_the_snapshot(env: Env, capsys: Any) -> None:
    env.lab.revision = "0" * 40
    assert env.run() == 1
    assert "tenancy-api-gateway synced" in capsys.readouterr().err
    env.lab.calls.clear()


def test_a_tenancy_application_that_never_syncs_times_out(
    env: Env, capsys: Any
) -> None:
    env.lab.source = "https://example.invalid/other.git"
    assert env.run() == 1
    assert "synced https://example.invalid/other.git" in capsys.readouterr().err


def test_identity_labels_must_select_exactly_one_namespace(
    env: Env, capsys: Any
) -> None:
    env.lab.identity["vilna.io/service=website,vilna.io/env=test"] = [
        "namespace/website-test",
        "namespace/other",
    ]
    assert env.run() == 1
    assert (
        "namespaces for vilna.io/service=website,vilna.io/env=test"
        in capsys.readouterr().err
    )


# ------------------------------------------------------------------ project cases


def test_a_project_case_that_syncs_fails(env: Env, capsys: Any) -> None:
    env.lab.rejected.add("fixture-t19b")
    assert env.run() == 1
    assert (
        "fixture-t19b synced although project probe-svc-test forbids it"
        in capsys.readouterr().err
    )
    assert (
        env.lab.ran("delete applications.argoproj.io --namespace argocd fixture-t18")
        == 1
    )


def test_a_positive_control_that_never_syncs_fails(env: Env, capsys: Any) -> None:
    env.lab.synced = {"fixture-t24-ns"}
    assert env.run() == 1
    assert "fixture-t24-test-kafka did not sync" in capsys.readouterr().err


def test_service_discovery_is_checked_and_removed(env: Env, capsys: Any) -> None:
    assert env.run("kind") == 0
    out = capsys.readouterr().out
    assert f"e2e: svc-a-test discovered at sha256:{'a' * 63}2" in out
    assert "e2e: svc-e-test discovered at sha256:\n" in out
    assert "e2e: svc-b-prod rejected without its AppProject" in out
    applied = next(
        json.loads(text) for text in env.lab.inputs if text and "fixture-serv" in text
    )
    kinds = [(item["kind"], item["metadata"]["name"]) for item in applied["items"]]
    assert kinds == [
        ("AppProject", "svc-a-test"),
        ("AppProject", "svc-b-test"),
        ("AppProject", "svc-e-test"),
        ("ApplicationSet", "fixture-services-test"),
        ("ApplicationSet", "fixture-services-prod"),
    ]
    # The sets go first, or they would create the Applications again.
    order = [
        env.lab.position(f"delete {kind}.argoproj.io {name}")
        for kind, name in (
            ("applicationsets", "fixture-services-test"),
            ("applications", "svc-a-test"),
            ("appprojects", "svc-a-test"),
        )
    ]
    assert order == sorted(order)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            {"discovered": ["svc-a-test"]},
            "expected ['svc-a-test', 'svc-b-test', 'svc-e-test']",
        ),
        (
            {"discovered": ["svc-a-test", "svc-b-test", "svc-d-test"]},
            "got ['svc-a-test', 'svc-b-test', 'svc-d-test']",
        ),
        ({"set_errors": []}, "no error"),
        ({"set_errors": ["something else"]}, "something else"),
        (
            {
                "discovered_edit": lambda s, _: s["source"].update(
                    targetRevision="1.2.3"
                )
            },
            "svc-a-test: expected",
        ),
        (
            {"discovered_edit": lambda s, _: s.update(project="x")},
            "svc-a-test: expected",
        ),
        (
            {
                "discovered_edit": lambda _, notes: notes.update(
                    {"vilna.io/source-sha": "b" * 40}
                )
            },
            "svc-a-test: expected",
        ),
    ],
)
def test_wrong_service_discovery_fails_and_is_removed(
    env: Env, capsys: Any, change: dict[str, Any], message: str
) -> None:
    for name, value in change.items():
        setattr(env.lab, name, value)
    assert env.run("kind") != 0
    assert message in capsys.readouterr().err
    assert env.lab.ran("delete applicationsets.argoproj.io") == 1


def test_leaked_escape_objects_fail(env: Env, capsys: Any) -> None:
    env.lab.leaks = ["fixture-escape-np"]
    assert env.run() == 1
    assert (
        "escape objects exist despite rejection: ConfigMap/fixture-escape-np"
        in capsys.readouterr().err
    )


def test_non_application_items_are_ignored(env: Env) -> None:
    env.lab.garbage = False
    assert env.run() == 0


def test_t34_proves_that_the_shared_object_stays(env: Env, capsys: Any) -> None:
    assert env.run() == 0
    out = capsys.readouterr().out
    assert "fixture-t34-test-kafka rejected: Shared resource found" in out


def test_t34_a_replaced_object_fails(env: Env, capsys: Any) -> None:
    env.lab.shared_uids = ["uid-t24", "uid-t34"]
    assert env.run() == 1
    err = capsys.readouterr().err
    assert "fixture-t34-test-kafka replaced provision-fixture-t24" in err


@pytest.mark.parametrize(
    ("state", "want"),
    [("Synced", "synced over an object"), ("OutOfSync", "did not stop")],
)
def test_t34_any_other_end_fails(env: Env, capsys: Any, state: str, want: str) -> None:
    env.lab.shared_state = state
    assert env.run() == 1
    assert f"fixture-t34-test-kafka {want}" in capsys.readouterr().err


def test_every_project_case_has_a_fixture_application(env: Env) -> None:
    apps = {
        path.stem
        for path in (ROOT / "tests/fixtures/platform/tenancy/apps").glob("*.yaml")
    }
    cases = {rel.removesuffix(".yaml") for rel, *_rest in tpt.TENANT_PROJECT_CASES}
    cases |= {rel.removesuffix(".yaml") for rel, _name in tpt.POSITIVE_APPS}
    cases.add(tpt.RELABEL_APP[0].removesuffix(".yaml"))
    cases.add(tpt.SHARED_APP[0].removesuffix(".yaml"))
    assert apps == cases
    for case in apps:
        doc = pt._yaml().safe_load(
            (ROOT / f"tests/fixtures/platform/tenancy/apps/{case}.yaml").read_text()
        )
        assert doc["spec"]["source"]["path"] == f"fixtures/tenancy/{case}"
        src = ROOT / "tests/fixtures/platform/tenancy/src" / case
        assert src.is_dir() != (case in tpt.GENERATED_FIXTURES)


def test_project_cases_cover_the_planned_rejections() -> None:
    by_name = {
        name: (project, needle)
        for _rel, name, project, needle in tpt.TENANT_PROJECT_CASES
    }
    assert by_name["fixture-t18"][0] == "probe-svc-test"
    assert by_name["fixture-t21a"][0] == "probe-svc-test-kafka"
    assert by_name["fixture-t22a"][0] == "platform-tenancy"
    for _name, (project, needle) in by_name.items():
        assert pt.IN_PROJECT in needle
        assert (
            pt._rejection(
                {
                    "status": {
                        "conditions": [
                            {
                                "type": "InvalidSpecError",
                                "message": f"x in project '{project}'",
                            }
                        ]
                    }
                },
                project,
                "",
            )
            is not None
        )


# ----------------------------------------------------------------------- admission


@pytest.mark.parametrize(
    ("name", "result", "message"),
    [
        (
            "np-t13-ok",
            reply(1, "", "denied"),
            "restricted pod without resources (positive control) was rejected",
        ),
        (
            "np-t13-priv",
            reply(0, "created"),
            "privileged pod: expected a rejection containing",
        ),
        (
            "np-t13-ip",
            reply(1, "", "denied"),
            "ClusterIP service (positive control) was rejected",
        ),
        (
            "np-t13-nodeports",
            reply(1, "", "other error"),
            "NodePort service: expected a rejection",
        ),
        (
            "np-t13-loadbalancers",
            reply(0, "created"),
            "LoadBalancer service: expected a rejection",
        ),
        (
            "np-t13-high",
            reply(0, "created"),
            "test pod with priority vilna-prod: expected a rejection",
        ),
        (
            "np-t13-none",
            reply(1, "", "exceeded quota: deny-prod-priority"),
            "unclassed test pod: expected a rejection containing",
        ),
        (
            "np-t13-plat",
            reply(0, "created"),
            "prod pod with vilna-platform: expected a rejection",
        ),
        (
            "np-t13-prod-ok",
            reply(1, "", "denied"),
            "prod pod without a priority class (positive control) was rejected",
        ),
        (
            "np-t13-over",
            reply(0, "created"),
            "over-quota test pod: expected a rejection",
        ),
    ],
)
def test_admission_failures(
    env: Env, capsys: Any, name: str, result: Any, message: str
) -> None:
    env.lab.admit_override[name] = result
    assert env.run("kind") == 1
    assert message in capsys.readouterr().err
    assert env.lab.ran("delete pods,jobs") == 1


def create_inputs(env: Env) -> dict[str, Any]:
    found = {}
    for call, text in zip(env.lab.calls, env.lab.inputs):
        if "create" in call and text:
            obj = json.loads(text)
            found[obj["metadata"]["name"]] = obj
    return found


def test_admission_pairs_each_priority_rejection_with_a_control(env: Env) -> None:
    assert env.run() == 0
    made = create_inputs(env)
    priority = {
        n: o["spec"].get("priorityClassName") for n, o in made.items() if "spec" in o
    }
    namespace = {n: o["metadata"]["namespace"] for n, o in made.items()}
    assert priority["np-t13-ok"] == "vilna-test"
    assert priority["np-t13-high"] == "vilna-prod"
    assert "np-t13-none" in priority and priority["np-t13-none"] is None
    assert priority["np-t13-plat"] == "vilna-platform"
    assert namespace["np-t13-plat"] == "website" == namespace["np-t13-prod-ok"]
    assert priority["np-t13-prod-ok"] is None
    assert namespace["np-t13-over"] == "website-test"
    cpu = made["np-t13-over"]["spec"]["containers"][0]["resources"]["requests"]["cpu"]
    assert cpu == "2"
    over = next(i for i, t in enumerate(env.lab.inputs) if '"np-t13-over"' in (t or ""))
    assert env.lab.position("get pod np-t13-prod-ok") < over
    assert env.lab.ran("get pod np-t13-prod-ok") == 2
    assert env.lab.ran("wait --for=condition=Ready pod np-t13-prod-ok") == 1


@pytest.mark.parametrize(
    "change",
    [
        lambda lab: setattr(lab, "prod_replaced", True),
        lambda lab: setattr(lab, "prod_phase", "Failed"),
        lambda lab: setattr(lab, "prod_deleting", True),
    ],
)
def test_admission_only_control_must_leave_the_prod_pod_untouched(
    env: Env, capsys: Any, change: Any
) -> None:
    change(env.lab)
    assert env.run("kind") == 1
    assert (
        "admission-only control: the prod pod was replaced or stopped"
        in capsys.readouterr().err
    )


def test_probe_pods_and_jobs_carry_the_test_priority_only_in_tenant_test_ns(
    env: Env,
) -> None:
    assert env.run() == 0
    made = create_inputs(env)
    expected = {
        pod.name: ("vilna-test" if pod.ns.endswith("-test") else None)
        for pod in tpt.PODS.values()
        if pod.ns not in tpt.STANDIN_NAMESPACES
    }
    assert expected["np-none"] == "vilna-test" and expected["np-prod-a"] is None
    applied = [
        item
        for call, text in zip(env.lab.calls, env.lab.inputs)
        if "apply" in call and text and '"kind": "List"' in text
        for item in json.loads(text)["items"]
    ]
    classes = {}
    for item in applied:
        key = (item["metadata"]["namespace"], item["metadata"]["name"])
        classes[key] = item["spec"].get("priorityClassName")
    for pod in tpt.PODS.values():
        want = "vilna-test" if tpt._tenant_test_namespace(pod.ns) else None
        assert classes[(pod.ns, pod.name)] == want, pod.ref
    assert not tpt._tenant_test_namespace("flags-test")
    assert tpt._tenant_test_namespace("probe-svc-test")
    assert not tpt._tenant_test_namespace("probe-svc")
    assert made["np-t13-ok"]["spec"]["priorityClassName"] == "vilna-test"
    jobs = [
        item["spec"]["template"]["spec"] for item in applied if item["kind"] == "Job"
    ]
    assert jobs and all(j["priorityClassName"] == "vilna-test" for j in jobs)


def test_live_priority_classes_must_equal_the_addon_template(
    env: Env, capsys: Any
) -> None:
    live = copy.deepcopy(expected_classes())
    live.pop(0)
    env.lab.classes = live
    assert env.run("kind") == 1
    assert "vilna-platform is missing" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("key", "value", "needle"),
    [
        ("value", 5, "vilna-test.value: 5"),
        ("preemptionPolicy", "PreemptLowerPriority", "preemptionPolicy"),
        ("globalDefault", True, "globalDefault: True"),
    ],
)
def test_live_priority_class_fields_are_compared(
    env: Env, capsys: Any, key: str, value: Any, needle: str
) -> None:
    live = copy.deepcopy(expected_classes())
    live[3][key] = value
    live.append("not-a-class")
    env.lab.classes = live
    assert env.run("kind") == 1
    err = capsys.readouterr().err
    assert "live PriorityClasses differ from the chart" in err and needle in err


def test_live_priority_classes_without_global_default_pass(env: Env) -> None:
    live = copy.deepcopy(expected_classes())
    for item in live:
        item.pop("globalDefault")
    env.lab.classes = live
    assert env.run() == 0


def test_the_class_template_is_the_single_source_and_must_be_valid(
    env: Env, capsys: Any
) -> None:
    path = env.root / pt.PRIORITY_FILE
    path.write_text(path.read_text(encoding="utf-8").replace("-10000", "5"))
    assert env.run("kind") == 1
    assert "strictly descending" in capsys.readouterr().err


def test_limit_range_defaults_are_checked(env: Env, capsys: Any) -> None:
    env.lab.defaults = {}
    assert env.run("kind") == 1
    assert "LimitRange defaults:" in capsys.readouterr().err


# --------------------------------------------------------------- cleanup, T29


def test_cleanup_after_a_forced_failure_removes_the_stand_ins(
    env: Env, capsys: Any
) -> None:
    env.lab.fail["exec"] = reply(1, "", "pod gone")
    assert env.run() == 3
    assert "pod gone" in capsys.readouterr().err
    for needle in (
        f"docker rm -f {RUN}-ext-listener",
        f"docker rm -f {RUN}-linklocal",
        f"docker network rm {NETWORK}",
    ):
        assert env.lab.ran(needle) == 1


def test_cleanup_after_sigterm_and_signal_handlers_are_restored(env: Env) -> None:
    env.lab.signal_on = "exec"
    with pytest.raises(SystemExit) as exc:
        env.run()
    assert exc.value.code == 128 + signal.SIGTERM
    for needle in (
        f"docker rm -f {RUN}-ext-listener",
        f"docker network rm {NETWORK}",
        "delete pods,jobs",
    ):
        assert env.lab.ran(needle) == 1


def test_cleanup_failures_are_reported(env: Env, capsys: Any) -> None:
    env.lab.fail["docker network rm"] = reply(1, "", "network busy")
    env.lab.fail["delete namespace"] = OSError("no kubectl")
    assert env.run() == 3
    err = capsys.readouterr().err
    assert "docker network rm: " in err and "network busy" in err
    assert "delete namespace: " in err


def test_signals_are_ignored_during_cleanup(env: Env) -> None:
    seen: list[Any] = []
    original = env.lab.docker

    def spy(argv: list[str]) -> Any:
        seen.append(signal.getsignal(signal.SIGTERM))
        return original(argv)

    env.lab.docker = spy  # type: ignore[method-assign]
    assert env.run() == 0
    assert seen[-1] == signal.SIG_IGN


def test_kubectl_gets_the_kubeconfig_and_the_adapted_environment(env: Env) -> None:
    assert env.run("kind") == 0
    first = env.lab.calls[0]
    assert first[:3] == ["kubectl", "--kubeconfig", "kc"]
    assert env.lab.envs[0] is None


# ----------------------------------------------------------------------------- CLI


def test_e2e_rejects_a_bad_timeout(env: Env, capsys: Any) -> None:
    assert env.run("k3d", "--timeout", "0") == 2
    assert "--timeout must be positive" in capsys.readouterr().err


def test_incomplete_probe_pin_is_a_usage_error(env: Env, capsys: Any) -> None:
    pins = env.repo / "platform/versions.yaml"
    data = json.loads(pins.read_text(encoding="utf-8"))
    del data["build_images"]["netpol-probe"]["digest"]
    pins.write_text(json.dumps(data), encoding="utf-8")
    assert env.run() == 2
    assert "build_images.netpol-probe is incomplete" in capsys.readouterr().err


def test_probe_image_is_the_pinned_digest_reference() -> None:
    image = tpt._probe_image(ROOT)
    pin = pt._dig(
        pt._load_yaml_file(ROOT / pt.PINS_PATH), "build_images", "netpol-probe"
    )
    assert image == f"alpine:{pin['tag']}@{pin['digest']}"
    assert re.fullmatch(r"alpine:3\.22\.\d+@sha256:[0-9a-f]{64}", image)


def test_adapt_translates_the_runner_signature() -> None:
    seen: list[Any] = []

    def runner(argv: list[str], **kwargs: Any) -> Any:
        seen.append((argv, kwargs))
        return done("ok")

    run = tpt._adapt(runner)
    run(["x"], timeout=5, input_text="in", env={"A": "1"})
    run(("y",), timeout=6)
    assert seen[0] == (
        ["x"],
        {
            "capture_output": True,
            "text": True,
            "check": False,
            "timeout": 5,
            "input": "in",
            "env": {"A": "1"},
        },
    )
    assert seen[1][1]["env"] is None and seen[1][1]["input"] is None


def test_e2e_error_and_tool_error_exit_codes(env: Env, capsys: Any) -> None:
    env.lab.fail["get applications"] = OSError("kubectl missing")
    assert env.run() == 3
    assert "kubectl missing" in capsys.readouterr().err


# --------------------------------------------------------------------------- stage


class Stager:
    """A snapshot tree for the stage tests, with a fake helm and tree check."""

    def __init__(self, tmp: Path) -> None:
        self.root = tmp / "srv"
        shutil.copytree(ROOT / "platform", self.root / "platform")
        self.state = tmp / "state.json"
        self.helm = tmp / "helm"
        self.helm.write_text("#!/bin/sh\n", encoding="utf-8")
        self.calls: list[list[str]] = []
        self.tree_code = 0

    def runner(self, argv: list[str], **kwargs: Any) -> Any:
        self.calls.append(argv)
        if "platform_tree.py" in " ".join(argv):
            return done("", self.tree_code, "PT007 boom\n")
        raise AssertionError(argv)  # the helm render is patched out

    def argv(self, *extra: str) -> list[str]:
        base = [
            "stage",
            "--root",
            str(self.root),
            "--fixtures",
            str(FIXTURE_TENANTS),
            "--state",
            str(self.state),
        ]
        return [*base, *extra]


@pytest.fixture
def stager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Stager:
    stage = Stager(tmp_path)
    monkeypatch.setattr(
        tpt, "helm_render", lambda helm, runner, home, kube: lambda *a: ""
    )

    def check(root: Path, render: Any, extras: Any = ()) -> list:
        return []

    monkeypatch.setattr(tpt, "run_check", check)
    return stage


def stage_run(stager: Stager, *extra: str) -> int:
    return tpt.main(stager.argv(*extra), tpt.Deps(runner=stager.runner))


def test_stage_steps_one_to_three(stager: Stager, capsys: Any) -> None:
    assert stage_run(stager, "--helm", str(stager.helm)) == 0
    out = capsys.readouterr().out
    assert "stage: tenant probe-svc: using the fixture" in out
    tenants = sorted(p.name for p in (stager.root / tpt.TENANTS_DIR).glob("*.yaml"))
    real = {p.name for p in (ROOT / tpt.TENANTS_DIR).glob("*.yaml")}
    assert tenants == sorted({"probe-svc.yaml", *real})
    projects = {p.name for p in (stager.root / tpt.PROJECTS_DIR).glob("*.yaml")}
    assert {
        "probe-svc-test-kafka.yaml",
        "api-gateway-test.yaml",
        "platform-tenancy.yaml",
    } <= projects
    tree = stager.calls[0]
    assert tree[0] == pt.sys.executable and tree[2:] == [
        "check",
        "--root",
        str(stager.root),
    ]
    state = json.loads(stager.state.read_text(encoding="utf-8"))
    assert "platform/projects/probe-svc.yaml" in state


def test_stage_generates_the_t19b_resourcequota_source(
    stager: Stager, capsys: Any
) -> None:
    assert not (ROOT / "tests/fixtures/platform/tenancy/src/t19b").exists()
    assert stage_run(stager, "--helm", str(stager.helm)) == 0
    assert "stage: fixture source t19b/resourcequota.yaml: generated" in (
        capsys.readouterr().out
    )
    quota = yaml.safe_load(
        (stager.root / "fixtures/tenancy/t19b/resourcequota.yaml").read_text("utf-8")
    )
    assert quota == {
        "apiVersion": "v1",
        "kind": "ResourceQuota",
        "metadata": {"name": "fixture-escape-quota"},
        "spec": {"hard": {"pods": "1"}},
    }
    assert quota["metadata"]["name"].startswith(tpt.ESCAPE_PREFIX)


def test_stage_prefers_the_real_catalog_file(stager: Stager, capsys: Any) -> None:
    real = stager.root / tpt.TENANTS_DIR / "probe-svc.yaml"
    real.write_text(
        (FIXTURE_TENANTS / "probe-svc.yaml")
        .read_text(encoding="utf-8")
        .replace("size: small", "size: small  # real")
        .replace("kafka: true", "kafka: false"),
        encoding="utf-8",
    )
    assert stage_run(stager, "--helm", str(stager.helm)) == 0
    assert (
        "stage: tenant probe-svc: using the real catalog file"
        in capsys.readouterr().out
    )
    assert "# real" in real.read_text(encoding="utf-8")
    # The projects of a real tenant are not those of a fixture.
    assert tpt._fixture_projects(stager.root, FIXTURE_TENANTS) == []


def test_stage_needs_helm(stager: Stager, capsys: Any) -> None:
    assert stage_run(stager) == 2
    assert "stage steps 1-3 need --helm" in capsys.readouterr().err
    assert stage_run(stager, "--helm", str(stager.helm) + "x") == 2


def test_stage_fails_when_the_tree_check_fails(stager: Stager, capsys: Any) -> None:
    stager.tree_code = 1
    assert stage_run(stager, "--helm", str(stager.helm)) == 1
    assert (
        "platform_tree.py check failed on the staged snapshot: PT007 boom"
        in capsys.readouterr().err
    )
    assert not stager.state.exists()


def test_stage_fails_when_the_tenancy_check_finds_something(
    stager: Stager, capsys: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    finding = tpt.Finding("TN003", "f.yaml", "p", "bad")
    monkeypatch.setattr(tpt, "run_check", lambda *a, **k: [finding])
    assert stage_run(stager, "--helm", str(stager.helm)) == 1
    assert (
        "platform_tenancy.py check failed on the staged snapshot: TN003 f.yaml p: bad"
        in capsys.readouterr().err
    )


def staged(stager: Stager) -> None:
    assert stage_run(stager, "--helm", str(stager.helm)) == 0
    for path in sorted((stager.root).rglob("*.yaml")):
        text = path.read_text(encoding="utf-8")
        if tpt.CANONICAL_REPO in text:
            path.write_text(text.replace(tpt.CANONICAL_REPO, URL), encoding="utf-8")


def test_append_source_changes_only_fixture_source_repos(
    stager: Stager, capsys: Any
) -> None:
    staged(stager)
    before = {
        p: p.read_bytes() for p in (stager.root / "platform").rglob("*") if p.is_file()
    }
    assert stage_run(stager, "--append-source", URL) == 0
    changed = sorted(p.name for p, data in before.items() if p.read_bytes() != data)
    assert changed == sorted(
        f"{n}.yaml"
        for n in (
            "probe-svc",
            "probe-svc-test",
            "probe-svc-kafka",
            "probe-svc-test-kafka",
        )
    )
    doc = pt._yaml().safe_load(
        (stager.root / "platform/projects/probe-svc-test-kafka.yaml").read_text()
    )
    assert doc["spec"]["sourceRepos"] == [
        "oci://ghcr.io/vilnacrm-org/charts/probe-svc",
        URL,
    ]
    text = (stager.root / "platform/projects/probe-svc-test.yaml").read_text()
    assert text.startswith("# Service project of tenant probe-svc")
    website = pt._yaml().safe_load(
        (stager.root / "platform/projects/website.yaml").read_text()
    )
    assert URL not in website["spec"]["sourceRepos"]
    tenancy = (stager.root / "platform/projects/platform-tenancy.yaml").read_text()
    assert URL in tenancy
    assert "wrote" not in capsys.readouterr().out.split("sourceRepos")[-1]


def test_append_source_fails_when_anything_else_changed(
    stager: Stager, capsys: Any
) -> None:
    staged(stager)
    (stager.root / "platform/projects/website.yaml").write_text(
        "# edited\n", encoding="utf-8"
    )
    assert stage_run(stager, "--append-source", URL) == 1
    assert (
        "snapshot changed since stage step 3: platform/projects/website.yaml"
        in capsys.readouterr().err
    )
    probe = pt._yaml().safe_load(
        (stager.root / "platform/projects/probe-svc.yaml").read_text()
    )
    assert URL not in probe["spec"]["sourceRepos"]


def test_append_source_fails_for_an_added_file(stager: Stager, capsys: Any) -> None:
    staged(stager)
    (stager.root / "platform/extra.yaml").write_text("a: 1\n", encoding="utf-8")
    assert stage_run(stager, "--append-source", URL) == 1
    assert "platform/extra.yaml" in capsys.readouterr().err


def test_append_source_needs_the_state_file(stager: Stager, capsys: Any) -> None:
    assert stage_run(stager, "--append-source", URL) == 1
    assert "is unreadable" in capsys.readouterr().err
    stager.state.write_text("{", encoding="utf-8")
    assert stage_run(stager, "--append-source", URL) == 1


def test_real_stage_runs_helm_and_both_checks_on_the_repository_tree(
    tmp_path: Path,
) -> None:
    helm = shutil.which("helm")
    if not helm:
        pytest.skip("helm is not installed")
    root = tmp_path / "srv"
    shutil.copytree(ROOT / "platform", root / "platform")
    argv = [
        "stage",
        "--root",
        str(root),
        "--fixtures",
        str(FIXTURE_TENANTS),
        "--state",
        str(tmp_path / "s.json"),
        "--helm",
        helm,
    ]
    assert tpt.main(argv) == 0
    assert (root / "platform/projects/probe-svc-test.yaml").is_file()


def test_script_entrypoint_runs_the_cli() -> None:
    result = subprocess.run(  # nosec B603
        [pt.sys.executable, str(ROOT / "scripts/platform_tenancy.py"), "e2e"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 2
    assert "--cluster" in result.stderr


# ------------------------------------------------ review round 1: resources, T33


def test_tenancy_resources_must_equal_the_contract(env: Env, capsys: Any) -> None:
    env.lab.resources["website"] = [
        {"group": "", "kind": "Namespace", "namespace": "", "name": "website"},
        {"group": "", "kind": "Secret", "namespace": "website", "name": "extra"},
    ]
    assert env.run() == 1
    err = capsys.readouterr().err
    assert "tenancy-website resources differ from the contract" in err
    assert "unexpected [('', 'Secret', 'website', 'extra')]" in err


def test_missing_status_resources_fail(env: Env, capsys: Any) -> None:
    env.lab.resources["website"] = "none"
    assert env.run() == 1
    assert "tenancy-website resources differ" in capsys.readouterr().err


def test_a_group_mismatch_in_status_resources_fails(env: Env, capsys: Any) -> None:
    items = env.lab.managed("website")
    for item in items:
        if item["kind"] == "NetworkPolicy":
            item["group"] = "extensions"
    env.lab.resources["website"] = items
    assert env.run() == 1
    err = capsys.readouterr().err
    assert "tenancy-website resources differ" in err and "'extensions'" in err


def test_an_extra_platform_tenancy_application_fails(env: Env, capsys: Any) -> None:
    extra = env.lab.app("rogue", URL, SHA)
    env.lab.extra_apps.append(extra)
    assert env.run() == 1
    assert (
        "Applications in project platform-tenancy differ from the catalog: "
        "missing [], unexpected ['rogue']" in capsys.readouterr().err
    )


def test_a_missing_platform_tenancy_application_project_fails(
    env: Env, capsys: Any
) -> None:
    env.lab.app_project = "default"
    assert env.run() == 1
    assert "missing ['tenancy-" in capsys.readouterr().err


def edit_live(env: Env, kind: str, name: str, change: Any) -> None:
    def edit(key: tuple[str, str, str], item: Any) -> Any:
        if key[0] == kind and key[2] == name:
            return change(item)
        return None

    env.lab.live_edit = edit


@pytest.mark.parametrize(
    ("kind", "name", "change", "message"),
    [
        (
            "NetworkPolicy",
            "default-deny",
            lambda i: i["spec"].update(policyTypes=["Ingress"]),
            "NetworkPolicy/website/default-deny differs at .spec.policyTypes",
        ),
        (
            "NetworkPolicy",
            "default-deny",
            lambda i: i["spec"]["policyTypes"].append("Other"),
            "NetworkPolicy/website/default-deny differs at .spec.policyTypes",
        ),
        (
            "NetworkPolicy",
            "default-deny",
            lambda i: i.pop("spec"),
            "NetworkPolicy/website/default-deny differs at .spec",
        ),
        (
            "NetworkPolicy",
            "default-deny",
            lambda i: i["spec"].update(ingress=[{}]),
            "NetworkPolicy/website/default-deny differs at .spec.ingress",
        ),
        (
            "NetworkPolicy",
            "allow-same-namespace",
            lambda i: i["spec"]["ingress"][0]["from"][0].update(namespaceSelector={}),
            "differs at .spec.ingress[0].from[0].namespaceSelector",
        ),
        (
            "LimitRange",
            "tenancy",
            lambda i: i["spec"]["limits"][0].update(min={"memory": "1Mi"}),
            "LimitRange/website/tenancy differs at .spec.limits[0].min",
        ),
        (
            "ResourceQuota",
            "tenancy",
            lambda i: i["spec"]["hard"].update(pods="999"),
            "ResourceQuota/website/tenancy differs at .spec.hard.pods",
        ),
        (
            "ResourceQuota",
            "tenancy",
            lambda i: i["spec"]["hard"].update(secrets="9"),
            "ResourceQuota/website/tenancy differs at .spec.hard",
        ),
        (
            "ResourceQuota",
            "deny-other-priority",
            lambda i: i["spec"]["scopeSelector"]["matchExpressions"][0].update(
                operator="In"
            ),
            "differs at .spec.scopeSelector.matchExpressions[0].operator",
        ),
        (
            "LimitRange",
            "tenancy",
            lambda i: i["spec"]["limits"][0]["max"].update(memory="1Ti"),
            "differs at .spec.limits[0].max.memory",
        ),
        (
            "Namespace",
            "website",
            lambda i: i["metadata"]["labels"].update(
                {"pod-security.kubernetes.io/audit": "privileged"}
            ),
            "Namespace/website labels differ",
        ),
        (
            "Namespace",
            "website",
            lambda i: i["metadata"]["labels"].update(extra="x"),
            "Namespace/website labels differ",
        ),
        (
            "RoleBinding",
            "edge-traefik",
            lambda i: i["subjects"].append({"kind": "Group", "name": "x"}),
            "RoleBinding/website/edge-traefik role, subjects or data differ",
        ),
        ("Namespace", "website", lambda i: False, "Namespace/website is missing"),
    ],
)
def test_live_objects_must_match_the_contract_spec(
    env: Env, capsys: Any, kind: str, name: str, change: Any, message: str
) -> None:
    edit_live(env, kind, name, change)
    assert env.run() == 1
    err = capsys.readouterr().err
    assert "live tenancy objects differ from the contract" in err and message in err


def test_live_quantity_spelling_and_server_defaults_are_tolerated(
    env: Env, capsys: Any
) -> None:
    def change(item: Any) -> None:
        item["spec"]["hard"]["pods"] += ".0"
        item["spec"]["serverDefault"] = "x"

    edit_live(env, "ResourceQuota", "tenancy", change)
    assert env.run() == 0
    assert "live tenancy objects equal the contract" in capsys.readouterr().out


def test_live_netpol_ignores_null_keys_and_policy_type_order(
    env: Env, capsys: Any
) -> None:
    def change(item: Any) -> None:
        item["spec"]["policyTypes"].reverse()
        item["spec"]["egress"] = None

    edit_live(env, "NetworkPolicy", "default-deny", change)
    assert env.run() == 0
    assert "live tenancy objects equal the contract" in capsys.readouterr().out


def test_exact_mismatch_reports_extra_keys_only_when_exact() -> None:
    assert tpt._mismatch({"a": 1}, {"a": 1, "b": 2}, ".s", True) == ".s.b"
    assert tpt._mismatch({"a": 1}, {"a": 1, "b": None}, ".s", True) == ""
    assert tpt._mismatch({"a": 1}, {"a": 1, "b": 2}, ".s") == ""
    assert tpt._canonical({"policyTypes": ["b", "a"]}) == {"policyTypes": ["a", "b"]}
    assert tpt._canonical(None) is None


def test_a_non_mapping_live_spec_is_a_mismatch() -> None:
    assert tpt._mismatch({"a": 1}, "x", ".spec") == ".spec"
    assert tpt._mismatch({"a": 1}, "x") == "."
    assert tpt._mismatch([1, 2], [1, 2]) == ""
    assert tpt._mismatch([1, 2], [1, 3], ".l") == ".l[1]"
    assert tpt._mismatch([1], "x", ".l") == ".l"


def test_a_relabelled_namespace_fails(env: Env, capsys: Any) -> None:
    env.lab.relabel_labels = {PSA_LABEL: "privileged"}
    assert env.run() == 1
    assert (
        "fixture-t33 (rejected) changed labels of probe-svc-test: "
        "['pod-security.kubernetes.io/enforce']" in capsys.readouterr().err
    )


def test_an_audit_only_relabel_fails(env: Env, capsys: Any) -> None:
    env.lab.relabel_labels = {"pod-security.kubernetes.io/audit": "privileged"}
    assert env.run() == 1
    assert "changed labels of probe-svc-test: ['pod-security.kubernetes.io/audit']" in (
        capsys.readouterr().err
    )


def test_a_synced_relabel_application_is_an_escalation(env: Env, capsys: Any) -> None:
    env.lab.relabel_state = "Synced"
    assert env.run() == 1
    err = capsys.readouterr().err
    assert "fixture-t33 synced although project probe-svc-test forbids Namespace" in err
    assert "managedNamespaceMetadata can escalate" in err


@pytest.mark.parametrize("state", ["Failed", "Running", "Condition"])
def test_other_relabel_states_keep_waiting_until_the_timeout(
    env: Env, capsys: Any, state: str
) -> None:
    env.lab.relabel_state = state
    assert env.run() == 1
    assert "fixture-t33 did not settle" in capsys.readouterr().err
    assert env.clock.now >= 30


def test_t33_applies_its_fixture_application(env: Env) -> None:
    assert env.run("kind") == 0
    applied = [text for text in env.lab.inputs if text and "fixture-t" in text]
    joined = "\n".join(applied)
    assert "name: fixture-t33" in joined and "CreateNamespace=true" in joined
    assert "pod-security.kubernetes.io/enforce: privileged" in joined


def test_artifact_header_names_the_cluster(env: Env) -> None:
    assert env.run("kind") == 0
    first = (env.artifacts / "netpol.txt").read_text(encoding="utf-8").splitlines()[0]
    assert first.endswith("; cluster kind")


def test_source_state_reports_dirty_and_unknown(env: Env) -> None:
    env.lab.dirty = True
    assert env.run() == 0
    first = (env.artifacts / "netpol.txt").read_text(encoding="utf-8").splitlines()[0]
    assert "(dirty)" in first
    env.lab.fail["rev-parse"] = reply(1, "", "not a repo")
    assert env.run() == 0
    second = (env.artifacts / "netpol.txt").read_text(encoding="utf-8").splitlines()[0]
    assert second.startswith("e2e: source HEAD unknown (")


def test_stage_fails_when_the_staged_catalog_is_invalid(
    stager: Stager, capsys: Any
) -> None:
    (stager.root / tpt.TENANTS_DIR / "notes.txt").write_text("x", encoding="utf-8")
    assert stage_run(stager, "--helm", str(stager.helm)) == 1
    err = capsys.readouterr().err
    assert "TN001 platform/tenancy/tenants/notes.txt" in err
    assert "the staged catalog is invalid" in err


def test_a_namespace_rejected_by_the_service_project_is_a_pass(
    env: Env, capsys: Any
) -> None:
    env.lab.relabel_state = "Rejected"
    assert env.run() == 0
    out = capsys.readouterr().out
    assert "fixture-t33 was rejected and left the labels" in out


def test_a_k3d_run_that_fails_early_does_not_claim_a_skip(env: Env) -> None:
    env.lab.revision = "0" * 40
    assert env.run() == 1
    lines_ = (env.artifacts / "netpol.txt").read_text(encoding="utf-8").splitlines()
    assert lines_[1:] == [tpt.NOT_RUN_LINE]


def test_every_pod_of_the_library_chart_knows_the_same_egress_classes() -> None:
    lists: list[list[str]] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            classes = node.get("classes")
            if isinstance(classes, dict) and "items" in classes:
                lists.append(classes["items"]["enum"])
                assert classes["maxItems"] == len(classes["items"]["enum"])
            for value in node.values():
                walk(value)

    path = ROOT / "charts/vilna-service/values.schema.json"
    walk(json.loads(path.read_text("utf-8")))
    assert len(lists) == 3  # The service, a migration and a worker.
    assert lists[1:] == [lists[0], lists[0]]
