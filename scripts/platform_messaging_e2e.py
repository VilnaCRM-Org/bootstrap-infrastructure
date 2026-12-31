#!/usr/bin/env python3
"""Drills of the add-ons kafka and valkey on a disposable k3d cluster (E5, E27).

It creates a cluster with three nodes, makes throwaway keys, installs both charts with
the values of prod, applies the declarations of three services through the real
kafka-provision Jobs and the real admission policy, and then breaks things: it stops
brokers, deletes volumes, kills the primary of the cache and rolls new limits out. Every
drill measures what a client sees. The results go to
``.artifacts/platform-messaging/evidence.json`` and, after a review, into docs/kafka.md
and docs/valkey.md.

It needs Docker and about 6 GB of memory. The cluster is always deleted, except with
``--keep``. No key or password is printed, and none outlives the work directory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import secrets
import shutil
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import platform_tree as pt

ARTIFACT_DIR = ".artifacts/platform-messaging"
FIXTURES = "tests/fixtures/platform/messaging"
EXPORTER_ON = "tests/fixtures/platform/kafka-exporter.yaml"
CONSUMER = "tests/charts/vilna-service-consumer"
LIBRARY = "charts/vilna-service"
SERVICES = ("user-service", "api-gateway-service", "notification-service")
KAFKA_USERS = {
    "user-service": ("user-service",),
    "api-gateway-service": (
        "iam-control",
        "iam-gateway",
        "iam-gateway-bootstrap",
        "iam-control-probe",
    ),
    "notification-service": ("notification-service",),
}
VALKEY_USERS = (*SERVICES, "core-service")
KAFKA = "kafka"
BROKERS = "statefulset/kafka"
KAFKA_TEST = "kafka-test"
VALKEY = "valkey"
EXPORTER = "kafka-exporter"
EXPORTER_USER = "kafka-exporter-user"
VALKEY_EXPORTER = "valkey-exporter"
VALKEY_EXPORTER_ON = "tests/fixtures/platform/valkey-exporter.yaml"
KAFKA_CLIENT = "kafka-client"
VALKEY_CLIENT = "valkey-client"
OBSERVABILITY = "observability"
SCRAPER = "vmagent"
VALKEY_LABELS = {
    "vilna.io/egress-valkey": "true",
    "vilna.io/egress-valkey-history": "true",
}
TRACKING = "argocd.argoproj.io/tracking-id"
POLICY = "vilna-kafka-tenant"
STREAM = "user.events.v1"
BIN = "/opt/kafka/bin"
KAFKA_ADDRESS = "kafka.kafka.svc:9093"
MESSAGES = 6000
RATE = 200
CA_ARGS = ("-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes")
ALWAYS_REFUSED = "SaslAuthenticationException"
DENIED = "AuthorizationException"
# A client without a login gets no reason: the broker closes the connection.
DROPPED = r"Bootstrap broker .* disconnected"
# A producer can hang while the brokers are gone. That is neither a yes nor a no.
NO_ANSWER = "the producer ended with code"
RESTRICTED = {
    "allowPrivilegeEscalation": False,
    "readOnlyRootFilesystem": True,
    "capabilities": {"drop": ["ALL"]},
}


# The API server got no answer from the kubelet. Such a command has not run: its streams
# start only after that answer (client-go, transport/spdy, Negotiate). So the error says
# nothing about a store, and the command may be sent again. This is the end of the
# address in it: a long command pushes the start out of the message that is kept.
# Tried on 2026-12-29 by cutting this connection: none of nine such commands had run.
NOT_SENT = re.compile(r'&output=1": \S')
SENDS = 3


@dataclass
class Run:
    """The disposable cluster, its keys and the collected evidence."""

    cfg: pt.E2EConfig
    deps: pt.Deps
    kube: pt.Kube
    helm: str
    # Random, so a fast hash is enough for the ACL of Valkey, which wants SHA-256.
    tokens: dict[str, str] = field(default_factory=dict)
    evidence: list[dict[str, Any]] = field(default_factory=list)

    def record(self, drill: str, **facts: Any) -> None:
        """Keep and print the result of one drill."""
        self.evidence.append({"drill": drill, **facts})
        print(f"{drill}: {json.dumps(facts, sort_keys=True)}", flush=True)

    def now(self) -> float:
        """Return the monotonic clock."""
        return self.deps.monotonic()

    def apply(self, *objects: Mapping[str, Any]) -> None:
        """Apply objects as the administrator."""
        for chunk in objects:
            self.kube.run("apply", "-f", "-", input_text=json.dumps(chunk))

    def attempt(self, *args: str, input_text: str | None = None) -> tuple[bool, str]:
        """Run kubectl and return whether it worked, with its output or error.

        An ``exec`` that never reached its container is sent again and noted. It is not
        an answer, so after the last one the drill fails and nothing counts as refused.
        """
        for number in range(1, SENDS + 1):
            try:
                return True, self.kube.run(*args, input_text=input_text)
            except pt.ToolError as exc:
                text = str(exc)
            if not NOT_SENT.search(text):
                return False, text
            self.record("command not sent", target=list(args[:4]), number=number)
            self.deps.sleep(2.0)
        raise pt.E2EError(f"the kubelet took no command in {SENDS} tries: {text}")

    def shell(self, namespace: str, pod: str, script: str) -> tuple[bool, str]:
        """Run a script in a client pod; stderr counts as output."""
        inner = f"exec 2>&1; {script}"
        return self.attempt("exec", "-n", namespace, pod, "--", "sh", "-c", inner)


def expect(condition: bool, message: str) -> None:
    """Fail the drill when a condition does not hold."""
    if not condition:
        raise pt.E2EError(message)


def wait_for(run: Run, what: str, check: Callable[[], bool], limit: float) -> float:
    """Wait until ``check`` holds and return the seconds that it took."""
    start = run.now()
    while not check():
        if run.now() - start > limit:
            raise pt.E2EError(f"{what} did not happen within {limit:.0f} seconds")
        run.deps.sleep(1.0)
    return round(run.now() - start, 1)


# ------------------------------------------------------------------------- setup


def create_cluster(
    cfg: pt.E2EConfig, deps: pt.Deps, state: pt.E2EState, network: str
) -> None:
    """Create three nodes, so that no two brokers share one."""
    tool = state.tools["k3d"]
    state.cluster_started = True
    argv = [tool, "cluster", "create", cfg.name, "--servers", "1", "--agents", "2"]
    argv += ["--image", pt._node_image(cfg.repo, "k3d"), "--no-lb"]
    argv += ["--k3s-arg=--disable=traefik@server:0"]
    argv += ["--k3s-arg=--disable=metrics-server@server:0"]
    argv += ["--kubeconfig-update-default=false", "--kubeconfig-switch-context=false"]
    argv += ["--api-port", f"{pt.LOOPBACK}:{deps.free_port(pt.LOOPBACK)}"]
    argv += ["--wait", "--timeout", f"{cfg.timeout}s"]
    argv += ["--network", network] if network else []
    pt._call(deps.runner, argv, timeout=cfg.timeout + 120)
    argv = [tool, "kubeconfig", "write", cfg.name, "--output", str(cfg.kubeconfig)]
    pt._call(deps.runner, argv, timeout=60)
    cfg.kubeconfig.chmod(0o600)


def make_certificates(run: Run) -> dict[str, dict[str, str]]:
    """Return a throwaway CA and one certificate for Kafka and one for Valkey."""
    work = run.cfg.work / "keys"
    work.mkdir(mode=0o700)

    def openssl(*args: str) -> None:
        pt._call(run.deps.runner, ["openssl", *args], timeout=60)

    ca_key, ca_crt = str(work / "ca.key"), str(work / "ca.crt")
    openssl(
        *("req", "-x509", *CA_ARGS, "-keyout", ca_key, "-out", ca_crt),
        *("-subj", "/CN=drill-ca", "-days", "2"),
    )
    found = {}
    for name in (KAFKA, VALKEY):
        key, csr, crt = (str(work / f"{name}.{end}") for end in ("key", "csr", "crt"))
        openssl("req", *CA_ARGS, "-keyout", key, "-out", csr, "-subj", f"/CN={name}")
        extensions = work / f"{name}.ext"
        extensions.write_text(f"subjectAltName={','.join(dns_names(name))}\n", "utf-8")
        openssl(
            *("x509", "-req", "-in", csr, "-CA", ca_crt, "-CAkey", ca_key),
            *("-CAcreateserial", "-out", crt, "-days", "2"),
            *("-extfile", str(extensions)),
        )
        found[name] = {
            "tls.key": Path(key).read_text("utf-8"),
            "tls.crt": Path(crt).read_text("utf-8"),
            "ca.crt": Path(ca_crt).read_text("utf-8"),
        }
    return found


def dns_names(name: str) -> list[str]:
    """Return the names that docs/kafka.md and docs/valkey.md ask for."""
    if name == KAFKA:
        hosts = ["kafka.kafka.svc", "kafka.kafka.svc.cluster.local"]
        hosts.append("*.kafka-headless.kafka.svc.cluster.local")
    else:
        hosts = ["*.valkey.svc", "*.valkey.svc.cluster.local"]
    return [f"DNS:{host}" for host in hosts]


def namespace(name: str, labels: Mapping[str, str]) -> dict[str, Any]:
    """Return a Namespace with the Pod Security profile restricted."""
    enforce = {"pod-security.kubernetes.io/enforce": "restricted"}
    meta = {"name": name, "labels": {**enforce, **labels}}
    return {"apiVersion": "v1", "kind": "Namespace", "metadata": meta}


def secret(space: str, name: str, data: Mapping[str, str]) -> dict[str, Any]:
    """Return a Secret with text values."""
    meta = {"name": name, "namespace": space}
    return {"apiVersion": "v1", "kind": "Secret", "metadata": meta, "stringData": data}


def client_properties(user: str, password: str) -> str:
    """Return the settings of one Kafka client."""
    module = "org.apache.kafka.common.security.scram.ScramLoginModule"
    return (
        "security.protocol=SASL_SSL\nsasl.mechanism=SCRAM-SHA-512\n"
        "ssl.truststore.type=PEM\nssl.truststore.location=/client/ca.crt\n"
        f'sasl.jaas.config={module} required username="{user}" password="{password}";\n'
    )


def client_pod(
    space: str, name: str, image: str, labels: Mapping[str, str]
) -> dict[str, Any]:
    """Return a pod that waits for commands and has the Secret ``drill-client``."""
    context: dict[str, Any] = {"runAsNonRoot": True, "runAsUser": 1000}
    context["runAsGroup"] = 1000
    context["seccompProfile"] = {"type": "RuntimeDefault"}
    mounts = [{"name": "client", "mountPath": "/client"}]
    mounts.append({"name": "tmp", "mountPath": "/tmp"})  # nosec B108
    container = {
        "name": "client",
        "image": image,
        "command": ["sleep", "86400"],
        "env": [{"name": "KAFKA_HEAP_OPTS", "value": "-Xmx192m"}],
        "securityContext": RESTRICTED,
        "volumeMounts": mounts,
    }
    volumes = [{"name": "client", "secret": {"secretName": "drill-client"}}]
    volumes.append({"name": "tmp", "emptyDir": {}})
    spec = {
        "automountServiceAccountToken": False,
        "terminationGracePeriodSeconds": 0,
        "securityContext": context,
        "containers": [container],
        "volumes": volumes,
    }
    meta = {"name": name, "namespace": space, "labels": dict(labels)}
    return {"apiVersion": "v1", "kind": "Pod", "metadata": meta, "spec": spec}


def pinned_image(repo: Path, addon: str) -> str:
    """Return the image of an add-on from its values."""
    path = repo / pt.ADDONS_DIR / addon / "values.yaml"
    image = pt._load_yaml_file(path)["image"]
    return f"{image['repository']}@{image['digest']}"


def install_secrets(run: Run) -> None:
    """Create the namespaces, the throwaway Secrets and the client pods."""
    names = {name for users in KAFKA_USERS.values() for name in users}
    platform = ("admin", EXPORTER, "platform", VALKEY_EXPORTER)
    for name in (*platform, *sorted(names), *VALKEY_USERS):
        run.tokens.setdefault(name, secrets.token_hex(20))
    tls = make_certificates(run)
    run.apply(namespace(KAFKA, {}), namespace(VALKEY, {}))
    acl = {
        name: hashlib.sha256(run.tokens[name].encode()).hexdigest()
        for name in VALKEY_USERS
    }
    run.apply(
        secret(KAFKA, "kafka-tls", tls[KAFKA]),
        secret(KAFKA, "kafka-admin", {"password": run.tokens["admin"]}),
        secret(KAFKA, EXPORTER, {"password": run.tokens[EXPORTER]}),
        secret(VALKEY, "valkey-tls", tls[VALKEY]),
        secret(VALKEY, "valkey-acl", {**acl, "platform": run.tokens["platform"]}),
        secret(VALKEY, VALKEY_EXPORTER, {"password": run.tokens[VALKEY_EXPORTER]}),
    )
    for service, users in KAFKA_USERS.items():
        keys = {user: run.tokens[user] for user in users}
        run.apply(secret(KAFKA, f"kafka-user-{service}", keys))
        run.apply(service_namespace(service))
        install_clients(run, service, (*users,), tls[KAFKA]["ca.crt"])
    image = pinned_image(run.cfg.repo, VALKEY)
    for service in sorted(set(VALKEY_USERS) - set(SERVICES)):
        data = {"valkey": run.tokens[service], "ca.crt": tls[VALKEY]["ca.crt"]}
        run.apply(service_namespace(service), secret(service, "drill-client", data))
        run.apply(client_pod(service, VALKEY_CLIENT, image, VALKEY_LABELS))
    install_clients(run, KAFKA, ("admin",), tls[KAFKA]["ca.crt"])
    # Stands for vmagent, the only pod that the exporter lets in.
    data = {"ca.crt": tls[VALKEY]["ca.crt"]}
    labels = {"app.kubernetes.io/name": SCRAPER}
    run.apply(namespace(OBSERVABILITY, {}), secret(OBSERVABILITY, "drill-client", data))
    run.apply(client_pod(OBSERVABILITY, SCRAPER, image, labels))


def service_namespace(service: str) -> dict[str, Any]:
    """Return the namespace of a service in prod."""
    labels = {"vilna.io/tier": "service", "vilna.io/env": "prod"}
    return namespace(service, {**labels, "vilna.io/service": service})


def install_clients(run: Run, space: str, users: Sequence[str], ca: str) -> None:
    """Create the client pods of one namespace with the passwords of its users."""
    data = {f"{user}.properties": "" for user in users}
    for user in users:
        data[f"{user}.properties"] = client_properties(user, run.tokens[user])
    data["wrong.properties"] = client_properties(users[0], "0" * 40)
    data["anonymous.properties"] = (
        "security.protocol=SSL\nssl.truststore.type=PEM\n"
        "ssl.truststore.location=/client/ca.crt\n"
    )
    data["ca.crt"] = ca
    if space == KAFKA:
        labels = {"app.kubernetes.io/name": "kafka-provision"}
    else:
        data["valkey"] = run.tokens[space]
        labels = {"vilna.io/egress-kafka": "true"}
        image = pinned_image(run.cfg.repo, VALKEY)
        run.apply(secret(space, "drill-client", data))
        run.apply(client_pod(space, VALKEY_CLIENT, image, VALKEY_LABELS))
    image = pinned_image(run.cfg.repo, KAFKA)
    run.apply(secret(space, "drill-client", data))
    run.apply(client_pod(space, KAFKA_CLIENT, image, labels))
    run.apply(client_pod(space, "no-label", image, {"drill": "no-label"}))


def install_addons(run: Run) -> None:
    """Install the priority classes, the admission policies and both charts."""
    classes = run.cfg.repo / pt.PRIORITY_FILE
    run.kube.run("apply", "-f", str(classes))
    text = render_addon(run, "admission-policies", "prod")
    # Only this policy: the others would refuse the client pods of the drills.
    run.apply(
        *(
            item
            for item in pt._objects(pt._yaml().safe_load_all(text))
            if item["metadata"]["name"] == POLICY
        )
    )
    for name in (KAFKA, VALKEY):
        apply_store(run, name)
    start = run.now()
    for space, name in workloads():
        wait_rollout(run, space, name)
    run.record("start", seconds=round(run.now() - start, 1))


def render_addon(run: Run, name: str, env: str) -> str:
    """Render one add-on, switched on."""
    runner, repo = run.deps.runner, run.cfg.repo
    # No environment has the exporter on until the owner seals its password.
    on = {KAFKA: EXPORTER_ON, VALKEY: VALKEY_EXPORTER_ON}
    extra = [repo / on[name]] if name in on else []
    return pt.render_enabled_addon(repo, name, env, run.helm, runner, extra)


def apply_store(run: Run, name: str, unlimited: bool = False) -> None:
    """Apply Kafka or Valkey as in prod, without its SealedSecrets.

    This cluster has neither their controller nor its key. ``install_secrets`` made
    throwaway Secrets with the same names. ``unlimited`` takes the limit of the CPU and
    the spread away, as the stores ran before those came.
    """
    text = render_addon(run, name, "prod")
    items = list(pt._objects(pt._yaml().safe_load_all(text)))
    for item in items if unlimited else ():
        if item["kind"] == "StatefulSet":
            take_limits(item["spec"]["template"]["spec"])
    kept = [json.dumps(item) for item in items if item["kind"] != "SealedSecret"]
    run.kube.run("apply", "-f", "-", input_text="\n---\n".join(kept))


def take_limits(pod: dict[str, Any]) -> None:
    """Take the limit of the CPU and the spread out of a pod template."""
    del pod["topologySpreadConstraints"]
    for container in pod["containers"]:
        del container["resources"]["limits"]["cpu"]


def workloads() -> tuple[tuple[str, str], ...]:
    """Return every StatefulSet of both add-ons."""
    stores = ("valkey", "valkey-history", "valkey-sentinel")
    return ((KAFKA, "kafka"), *((VALKEY, name) for name in stores))


def wait_rollout(run: Run, space: str, name: str) -> None:
    """Wait until every pod of a StatefulSet is ready."""
    limit = f"--timeout={run.kube.timeout}s"
    run.kube.run("rollout", "status", "-n", space, f"statefulset/{name}", limit)


# ------------------------------------------------------------------ kafka-provision


def stage_consumer(run: Run) -> Path:
    """Copy the test consumer with the library, so that it renders a service."""
    target = run.cfg.work / "consumer"
    shutil.copytree(run.cfg.repo / CONSUMER, target)
    shutil.copytree(run.cfg.repo / LIBRARY, target / "charts" / "vilna-service")
    return target


def tenant_objects(
    run: Run, chart: Path, service: str, change: Callable[[dict[str, Any]], None]
) -> list[dict[str, Any]]:
    """Render what the second Application of a service brings to Kafka.

    ``change`` may edit the declaration first. The SealedSecret is left out, because the
    plain Secret is already there.
    """
    values = pt._load_yaml_file(run.cfg.repo / FIXTURES / f"{service}.yaml")
    change(values["vilna-service"]["kafka"])
    file = run.cfg.work / f"{service}-values.json"
    file.write_text(json.dumps(values), encoding="utf-8")
    argv = [run.helm, "template", service, str(chart), "--namespace", KAFKA]
    text = pt._helm_template([*argv, "--values", str(file)], run.deps.runner)
    found = []
    for item in pt._objects(pt._yaml().safe_load_all(text)):
        if item["kind"] != "SealedSecret":
            found.append(tracked(item, service))
    return found


def tracked(item: Mapping[str, Any], service: str) -> dict[str, Any]:
    """Return the object with the tracking id that Argo CD would write."""
    group = item["apiVersion"].rpartition("/")[0]
    meta = dict(item["metadata"])
    where = f"{group}/{item['kind']}:{KAFKA}/{meta['name']}"
    marks = {**meta.get("annotations", {}), TRACKING: f"{service}-kafka:{where}"}
    return {**item, "metadata": {**meta, "annotations": marks}}


def unchanged(_declaration: dict[str, Any]) -> None:
    """Leave the declaration as it is."""


def job_end(run: Run, job: str) -> tuple[bool, str]:
    """Wait for the end of a Job of kafka; return whether it succeeded, with its log."""

    def finished() -> bool:
        status = run.kube.json("get", "job", "-n", KAFKA, job).get("status", {})
        return bool(status.get("succeeded") or status.get("failed"))

    wait_for(run, f"the end of {job}", finished, 300)
    status = run.kube.json("get", "job", "-n", KAFKA, job)["status"]
    log = run.kube.run("logs", "-n", KAFKA, f"job/{job}")
    return bool(status.get("succeeded")), log


def provision(
    run: Run,
    chart: Path,
    service: str,
    change: Callable[[dict[str, Any]], None] = unchanged,
) -> tuple[bool, str]:
    """Run the Job of a service and return whether it succeeded, with its log."""
    config, item = tenant_objects(run, chart, service, change)
    # One attempt is enough to see a refusal.
    item["spec"]["backoffLimit"] = 0
    job = item["metadata"]["name"]
    # The same declaration gives the same name.
    run.kube.run("delete", "job", "-n", KAFKA, job, "--ignore-not-found")
    run.apply(config, item)
    return job_end(run, job)


def changes(log: str) -> int:
    """Return the number of changes that the Job reports."""
    found = re.search(r"^changes: (\d+)$", log, re.MULTILINE)
    return int(found.group(1)) if found else -1


def provision_drill(run: Run, chart: Path) -> None:
    """S27.3: the second run changes nothing, and losses and strangers are refused."""
    for service in SERVICES:
        counts = []
        for _attempt in range(2):
            done, log = provision(run, chart, service)
            expect(done, f"the declaration of {service} failed: {log}")
            counts.append(changes(log))
        expect(counts[0] > 0 and counts[1] == 0, f"{service}: changes {counts}")
        run.record("provision", service=service, first=counts[0], second=counts[1])
    refused = {
        "fewer partitions": lambda item: item["topics"][0].update(partitions=1),
        "a topic is gone": lambda item: item["topics"].pop(1),
        "foreign topic": lambda item: item["acls"].append(foreign_acl()),
    }
    for name, change in refused.items():
        done, log = provision(run, chart, "user-service", change)
        expect(not done and "nothing was changed" in log, f"{name}: not refused: {log}")
        reasons = [line for line in log.splitlines() if line.startswith("refused:")]
        run.record("provision refused", case=name, reasons=reasons)
    counts = []
    # A setting that is gone from the declaration goes back to that of the brokers.
    for change in (without_message_limit, unchanged, unchanged):
        done, log = provision(run, chart, "user-service", change)
        expect(done, f"a changed setting failed: {log}")
        counts.append(changes(log))
    expect(counts == [1, 1, 0], f"a setting removed and set again: changes {counts}")
    run.record("provision setting", changes=counts)


def without_message_limit(declaration: dict[str, Any]) -> None:
    """Take the size limit off the topic of the notifications."""
    del declaration["topics"][3]["config"]["max.message.bytes"]


def foreign_acl() -> dict[str, Any]:
    """Return an ACL on a topic of another service that no grant allows."""
    acl = {"user": "user-service", "type": "topic", "name": "iam.events.v1"}
    return {**acl, "pattern": "literal", "operations": ["Read"]}


def policy_drill(run: Run, chart: Path) -> None:
    """S5.3: the API server refuses every other object and every other Job."""
    config, job = tenant_objects(run, chart, "user-service", unchanged)
    name = job["metadata"]["name"]
    # Library charts before 0.14.0 name the Job without the hash.
    older = {**job, "metadata": {**job["metadata"], "name": name[:-11]}}
    unseal = unseal_objects()
    run.apply(namespace(KAFKA_TEST, {}))

    def pod(item: dict[str, Any]) -> dict[str, Any]:
        return item["spec"]["template"]["spec"]

    def container(item: dict[str, Any]) -> dict[str, Any]:
        return pod(item)["containers"][0]

    def named(item: dict[str, Any], name: str) -> None:
        item["metadata"]["name"] = name

    def tracked(item: dict[str, Any]) -> None:
        notes = item["metadata"]["annotations"]
        _, _, rest = notes[TRACKING].partition(":")
        notes[TRACKING] = f"user-service-kafka:{rest}"

    edits: dict[str, tuple[dict[str, Any], Callable[[dict[str, Any]], Any]]] = {
        "the grants": (config, lambda item: named(item, "kafka-grants")),
        "another service": (config, lambda item: named(item, "provision-crm")),
        "a hash after the declaration": (config, lambda item: named(item, name)),
        "shorter hash": (job, lambda item: named(item, name[:-1])),
        "longer hash": (job, lambda item: named(item, f"{name}a")),
        "hash that is not hex": (job, lambda item: named(item, f"{name[:-1]}g")),
        "Job of another service": (
            job,
            lambda item: named(item, f"provision-crm{name[-11:]}"),
        ),
        "older Job of another service": (
            job,
            lambda item: named(item, "provision-crm"),
        ),
        "command": (job, lambda item: container(item).update(command=["sh"])),
        "variable": (job, lambda item: container(item)["env"][0].update(value="crm")),
        "image": (job, lambda item: container(item).update(image="alpine:3")),
        "Secret": (
            job,
            lambda item: pod(item)["volumes"][3]["secret"].update(secretName="x"),
        ),
        "private key": (
            job,
            lambda item: pod(item)["volumes"][5]["secret"].pop("items"),
        ),
        "account": (job, lambda item: pod(item).update(serviceAccountName="kafka")),
        "volume on disk": (
            job,
            lambda item: pod(item)["volumes"][6].update(emptyDir={}),
        ),
        "log file": (
            job,
            lambda item: container(item).update(terminationMessagePath="/provision/x"),
        ),
        "another role": (platform_objects()[0], lambda item: named(item, "admin")),
        "role of a service": (platform_objects()[0], tracked),
        "unsealing by another account": (
            unseal[1],
            lambda item: item["subjects"].append(
                {**item["subjects"][0], "namespace": KAFKA}
            ),
        ),
        "unsealing with another role": (
            unseal[1],
            lambda item: item["roleRef"].update(name="admin"),
        ),
        "unsealing under another name": (unseal[0], lambda item: named(item, "x")),
        "unsealing by a service": (unseal[0], tracked),
        "unsealing in the namespace of test": (
            unseal[0],
            lambda item: item["metadata"].update(namespace=KAFKA_TEST),
        ),
        "unsealing with every right": (
            unseal[0],
            lambda item: item["rules"][0].update(verbs=["*"]),
        ),
        "unsealing of more kinds": (
            unseal[0],
            lambda item: item["rules"][0].update(resources=["secrets", "pods"]),
        ),
    }
    argv = ("apply", "--dry-run=server", "-f", "-")
    jobs = (name, older["metadata"]["name"])
    run.kube.run("delete", "job", "-n", KAFKA, *jobs, "--ignore-not-found")
    admitted = (config, job, older, *platform_objects(), *unseal)
    for item in admitted:
        run.kube.run(*argv, input_text=json.dumps(item))
    for case, (source, edit) in edits.items():
        item = json.loads(json.dumps(source))
        edit(item)
        done, text = run.attempt(*argv, input_text=json.dumps(item))
        expect(not done and POLICY in text, f"the policy admits: {case}: {text}")
    run.record("admission", admitted=len(admitted), refused=sorted(edits))


def platform_objects() -> tuple[dict[str, Any], ...]:
    """Return what Argo CD writes for other add-ons and what the policy must let pass.

    The Roles and their bindings are those of the metrics of Kafka. The others have no
    namespace: a rule for all resources would refuse them for the whole cluster.
    """
    group = "rbac.authorization.k8s.io"

    def item(app: str, kind: str, api: str, name: str, **more: Any) -> dict[str, Any]:
        tracking = f"{app}:{api.rpartition('/')[0]}/{kind}:{KAFKA}/{name}"
        meta = {"name": name, "annotations": {TRACKING: tracking}}
        return {"apiVersion": api, "kind": kind, "metadata": meta, **more}

    def reader(name: str) -> tuple[dict[str, Any], dict[str, Any]]:
        reference = {"apiGroup": group, "kind": "Role", "name": name}
        api = f"{group}/v1"
        role = item("observability", "Role", api, name, rules=[])
        binding = item("observability", "RoleBinding", api, name, roleRef=reference)
        for entry in (role, binding):
            entry["metadata"]["namespace"] = KAFKA
        return role, binding

    return (
        *reader("kube-state-metrics"),
        *reader("observability-scrape"),
        item("argocd", "ClusterRole", f"{group}/v1", "drill", rules=[]),
        item("argocd", "PriorityClass", "scheduling.k8s.io/v1", "drill", value=1),
        item("namespaces", "Namespace", "v1", KAFKA_TEST),
    )


def unseal_objects() -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the Role and the RoleBinding of Sealed Secrets in ``kafka``."""
    group = "rbac.authorization.k8s.io"
    name = "sealed-secrets-unseal"
    rules = [
        {"apiGroups": [api], "resources": [resource], "verbs": verbs}
        for api, resource, verbs in (
            ("", "secrets", ["create", "get", "update"]),
            ("bitnami.com", "sealedsecrets", ["get", "list", "watch"]),
            ("bitnami.com", "sealedsecrets/status", ["update"]),
            ("", "events", ["create", "patch"]),
            ("", "namespaces", ["get"]),
        )
    ]
    account = {"name": "sealed-secrets-controller", "namespace": "sealed-secrets"}

    def item(kind: str, **more: Any) -> dict[str, Any]:
        tracking = f"sealed-secrets:{group}/{kind}:{KAFKA}/{name}"
        meta: dict[str, Any] = {"name": name, "namespace": KAFKA}
        meta["annotations"] = {TRACKING: tracking}
        return {"apiVersion": f"{group}/v1", "kind": kind, "metadata": meta, **more}

    return (
        item("Role", rules=rules),
        item(
            "RoleBinding",
            roleRef={"apiGroup": group, "kind": "Role", "name": name},
            subjects=[{"kind": "ServiceAccount", **account}],
        ),
    )


# --------------------------------------------------------------------- kafka clients


def produce(topic: str, user: str, value: str) -> str:
    """Return a command that writes one message and waits for every replica in sync."""
    return (
        f"echo '{value}' | timeout -k 10 120 {BIN}/kafka-console-producer.sh"
        f" --bootstrap-server {KAFKA_ADDRESS} --topic {topic}"
        f" --command-config /client/{user}.properties --command-property acks=all"
        " --command-property delivery.timeout.ms=20000"
        " --command-property request.timeout.ms=10000"
        " --command-property max.block.ms=20000"
        f" || echo {NO_ANSWER} $?"
    )


def written(text: str) -> bool:
    """Whether a producer took every message, by its output."""
    return "Exception" not in text and NO_ANSWER not in text


def consume(topic: str, user: str, group: str, limit: int = 15000) -> str:
    """Return a command that reads a topic from its beginning until nothing is left."""
    return (
        f"{BIN}/kafka-console-consumer.sh --bootstrap-server {KAFKA_ADDRESS}"
        f" --command-config /client/{user}.properties --topic {topic}"
        f" --group {group} --from-beginning --timeout-ms {limit}"
    )


def isolation_drill(run: Run) -> None:
    """S27.2, S27.4 and S5.6: a user reaches its own and granted topics, no others."""
    cases = (
        ("own topic", "user-service", produce(STREAM, "user-service", "own"), ""),
        (
            "granted read",
            "api-gateway-service",
            consume(STREAM, "iam-control", "iam-control-user-events"),
            "",
        ),
        (
            "write to a granted topic",
            "api-gateway-service",
            produce(STREAM, "iam-control", "x"),
            DENIED,
        ),
        (
            "write to a foreign topic",
            "user-service",
            produce("iam.events.v1", "user-service", "x"),
            DENIED,
        ),
        (
            "read a foreign topic",
            "user-service",
            consume("iam.events.v1", "user-service", "user-service"),
            DENIED,
        ),
        (
            "a foreign group",
            "user-service",
            consume(STREAM, "user-service", "notification-history"),
            DENIED,
        ),
        (
            "a user without an ACL",
            "api-gateway-service",
            produce("iam.events.v1", "iam-control-probe", "x"),
            DENIED,
        ),
        (
            "a wrong password",
            "user-service",
            produce(STREAM, "wrong", "x"),
            ALWAYS_REFUSED,
        ),
        ("no login", "user-service", produce(STREAM, "anonymous", "x"), DROPPED),
    )
    for name, space, command, refusal in cases:
        _done, text = run.shell(space, KAFKA_CLIENT, command)
        if refusal:
            found = re.search(refusal, text) is not None
            expect(found, f"{name} was not refused: {text[-1500:]}")
        elif "consumer" in command:
            # It ends with a TimeoutException, because nothing more comes.
            found = "own" in text.splitlines()
            expect(found, f"{name} shows no message: {text[-1500:]}")
        else:
            expect(written(text), f"{name} failed: {text[-1500:]}")
    run.record("kafka isolation", passed=[case[0] for case in cases])
    network = (
        ("no label", "no-label", "kafka.kafka.svc 9093"),
        ("controller port", KAFKA_CLIENT, controller_address()),
    )
    done, text = run.shell(
        "user-service", KAFKA_CLIENT, "nc -z -w 3 kafka.kafka.svc 9093"
    )
    expect(done, f"the port of the clients is closed: {text}")
    for name, pod, address in network:
        done, _text = run.shell("user-service", pod, f"nc -z -w 3 {address}")
        expect(not done, f"the network lets a pod through: {name}")
    run.record("kafka network", refused=[item[0] for item in network])


def controller_address() -> str:
    """Return the address of a port that only the brokers may reach."""
    return "kafka-0.kafka-headless.kafka.svc.cluster.local 9095"


def admin(tool: str, arguments: str) -> str:
    """Return an administrator command."""
    return (
        f"{BIN}/{tool} --bootstrap-server {KAFKA_ADDRESS}"
        f" --command-config /client/admin.properties {arguments}"
    )


# Finds the longest time between two lines that begin with a time, in their order.
PAUSE = (
    "awk 'NR > 1 && $1 - p > g { g = $1 - p; a = p } { p = $1 }"
    ' END { print "lines", NR, "pause", g + 0, "at", a == "" ? 0 : a }\''
)
# Every change of a leader, from the log in which the controllers write it down. It is
# read after the rollout, so it costs the brokers nothing while a service writes.
LEADERS = (
    "KAFKA_HEAP_OPTS=-Xmx128m"
    f" {BIN}/kafka-dump-log.sh --cluster-metadata-decoder --files"
    ' "$(ls /data/kafka/__cluster_metadata-0/*.log | paste -sd , -)"'
    " | grep 'LeaderChange\\|TOPIC_RECORD\\|\"leader\":'"
)
# How long before and after a pause a change of a leader is worth a look.
AROUND = 10.0


# The verifiable producer never repeats a write unless its settings say so. These are
# the defaults of a normal producer, so of a service.
REPEATS = "retries=2147483647\\nenable.idempotence=true\\n"


def start_producer(
    run: Run, name: str, count: int = MESSAGES, settings: str = ""
) -> None:
    """Write numbered messages in the background and keep what was acknowledged.

    With a ``count`` of -1 it writes until ``stop_producer``.
    """
    script = (
        f"cp /client/user-service.properties /tmp/{name}.properties;"
        f" printf 'delivery.timeout.ms=180000\\n{settings}' >> /tmp/{name}.properties;"
        f" (nohup {BIN}/kafka-verifiable-producer.sh --bootstrap-server {KAFKA_ADDRESS}"
        f" --topic {STREAM} --max-messages {count} --throughput {RATE} --acks -1"
        f" --value-prefix {value_prefix(name)}"
        f" --command-config /tmp/{name}.properties > /tmp/{name}.log 2>&1 &"
        f" echo $! > /tmp/{name}.pid; wait; touch /tmp/{name}.done) > /dev/null 2>&1 &"
    )
    done, text = run.shell("user-service", KAFKA_CLIENT, script)
    expect(done, f"the producer did not start: {text}")


def stop_producer(run: Run, name: str) -> None:
    """Let a producer end; it still waits for the answers to what it has sent."""
    script = f"test ! -e /tmp/{name}.done && kill $(cat /tmp/{name}.pid)"
    done, text = run.shell("user-service", KAFKA_CLIENT, script)
    expect(done, f"the producer ended too early: {text}")


def longest_pause(run: Run, name: str) -> tuple[float, int]:
    """Return the longest time in seconds between two messages, and when it began."""
    script = (
        f"grep producer_send_success /tmp/{name}.log"
        " | sed 's/.*\"timestamp\":\\([0-9]*\\).*/\\1/' | sort -n"
        f" | {PAUSE}"
    )
    text = run.shell("user-service", KAFKA_CLIENT, script)[1]
    found = re.search(r"pause (\d+) at (\d+)", text)
    if not found:
        raise pt.E2EError(f"no pause: {text[-1500:]}")
    return int(found[1]) / 1000, int(found[2])


def leader_changes(run: Run, start: int, pause: float) -> list[str]:
    """Return who became a leader around a pause, in seconds after its start."""
    done, text = run.shell(KAFKA, "kafka-0", LEADERS)
    expect(done, f"cannot read the changes of the leaders: {text[-1500:]}")
    topics, found = {}, []
    lines = re.findall(r"CreateTime: (\d+) .*? (LeaderChange|payload): (\{.*\})", text)
    for time, kind, content in lines:
        seconds = round((int(time) - start) / 1000, 3)
        record = json.loads(content)
        data = record.get("data", record)
        if "name" in data:
            topics[data["topicId"]] = data["name"]
        elif not -AROUND <= seconds <= pause + AROUND:
            continue
        elif kind == "LeaderChange":
            found.append(f"{seconds} controller: {data['leaderId']}")
        elif topics.get(data["topicId"]) == STREAM:
            found.append(f"{seconds} partition {data['partitionId']}: {data['leader']}")
    return found


def value_prefix(name: str) -> int:
    """Return the number that marks the messages of one drill."""
    return sum(name.encode())


def acknowledged(run: Run, name: str) -> dict[str, Any]:
    """Wait for the producer, read the topic and compare; no message may be lost."""

    def finished() -> bool:
        return run.shell("user-service", KAFKA_CLIENT, f"test -f /tmp/{name}.done")[0]

    wait_for(run, "the end of the producer", finished, 420)
    prefix = value_prefix(name)
    script = (
        f'sed -n \'s/.*producer_send_success.*"value":"\\([0-9.]*\\)".*/\\1/p\''
        f" /tmp/{name}.log | sort -u > /tmp/{name}.acked;"
        f" {consume(STREAM, 'user-service', f'user-service-{name}')} 2>/dev/null"
        f" | grep '^{prefix}\\.' | sort > /tmp/{name}.read;"
        f" sort -u /tmp/{name}.read > /tmp/{name}.once;"
        f" echo counts $(wc -l < /tmp/{name}.acked)"
        f" $(comm -23 /tmp/{name}.acked /tmp/{name}.once | wc -l)"
        f" $(uniq -d /tmp/{name}.read | wc -l)"
        f" $(grep -c producer_send_error /tmp/{name}.log)"
    )
    _done, text = run.shell("user-service", KAFKA_CLIENT, script)
    found = re.search(r"counts (\d+) (\d+) (\d+) (\d+)", text)
    expect(found is not None, f"no counts: {text[-1500:]}")
    names = ("acknowledged", "lost", "duplicates", "failed")
    values = found.groups() if found else ()
    counts: dict[str, Any] = dict(zip(names, map(int, values)))
    expect(counts["acknowledged"] > 0, f"nothing was written: {counts}")
    expect(counts["lost"] == 0, f"acknowledged messages are lost: {counts}")
    return counts


def replicated(run: Run) -> bool:
    """Whether every partition of every topic has all its replicas in sync."""
    command = admin("kafka-topics.sh", "--describe --under-replicated-partitions")
    done, text = run.shell(KAFKA, KAFKA_CLIENT, command)
    return done and "Topic:" not in text


def pod_ready(run: Run, space: str, pod: str) -> bool:
    """Whether a pod exists, is not being deleted and is ready."""
    done, text = run.attempt("get", "pod", "-n", space, pod, "-o", "json")
    item = json.loads(text) if done else {}
    if not item or "deletionTimestamp" in item["metadata"]:
        return False
    conditions = item.get("status", {}).get("conditions", [])
    return any(c["type"] == "Ready" and c["status"] == "True" for c in conditions)


def kill(run: Run, space: str, *pods: str) -> None:
    """Kill pods at once, as a crash of their nodes would."""
    flags = ("--grace-period=0", "--force", "--wait=false")
    run.kube.run("delete", "pod", "-n", space, *pods, *flags)


def broker_drill(run: Run) -> None:
    """S27.5 and S5.4: one broker crashes while a producer writes with acks=all."""
    start_producer(run, "crash")
    run.deps.sleep(10.0)
    kill(run, KAFKA, "kafka-1")
    run.deps.sleep(2.0)
    ready = wait_for(run, "kafka-1", lambda: pod_ready(run, KAFKA, "kafka-1"), 300)
    synced = wait_for(run, "the replicas in sync", lambda: replicated(run), 300)
    counts = acknowledged(run, "crash")
    run.record(
        "one broker crashes",
        **counts,
        ready_seconds=ready,
        in_sync_after_ready_seconds=synced,
    )


def roll(run: Run, name: str, unlimited: bool = False) -> float:
    """Apply a store, wait until all its pods are new and return the seconds."""
    start = run.now()
    apply_store(run, name, unlimited)
    for space, workload in workloads():
        if space == name:
            wait_rollout(run, space, workload)
    return round(run.now() - start, 1)


def kafka_rollout_drill(run: Run) -> None:
    """New limits restart the brokers one by one, and a service does not notice."""
    roll(run, KAFKA, unlimited=True)
    wait_for(run, "the replicas in sync", lambda: replicated(run), 300)
    start_producer(run, "rollout", -1, REPEATS)
    run.deps.sleep(10.0)
    seconds = roll(run, KAFKA)
    wait_for(run, "the replicas in sync", lambda: replicated(run), 300)
    stop_producer(run, "rollout")
    counts = acknowledged(run, "rollout")
    pause, start = longest_pause(run, "rollout")
    leaders = leader_changes(run, start, pause)
    facts = {"longest_pause": pause, "leaders_around_it": leaders}
    run.record("kafka rollout", **counts, seconds=seconds, **facts)
    expect(counts["failed"] == 0, f"messages failed during the rollout: {counts}")


def refused_write(run: Run) -> str:
    """Return the error of a write with one broker."""
    # With a producer id the client would wait for ever: a broker that has none left
    # gets new ones only from the controllers, and they have no majority now.
    command = produce(STREAM, "user-service", "must-fail").replace(
        "acks=all", "acks=all --command-property enable.idempotence=false"
    )
    text = run.shell("user-service", KAFKA_CLIENT, command)[1]
    # A refused login or a wrong option also ends in an exception, but proves nothing.
    failed = re.search(r"((?:NotEnoughReplicas\w*|Timeout)Exception)", text)
    if failed:
        return failed.group(1)
    outcome = "succeeded" if written(text) else "failed for another reason"
    raise pt.E2EError(f"a write with one broker {outcome}: {text[-1500:]}")


def quorum_drill(run: Run) -> None:
    """S27.5: with two of three brokers gone a write with acks=all fails."""

    def alone() -> bool:
        pods = (("get", "pod", "-n", KAFKA, f"kafka-{i}") for i in (1, 2))
        return not any(run.attempt(*argv)[0] for argv in pods)

    try:
        run.kube.run("scale", "-n", KAFKA, BROKERS, "--replicas=1")
        wait_for(run, "the stop of two brokers", alone, 200)
        error = refused_write(run)
    finally:
        # The next drills need all three brokers, also after a failure here.
        start = run.now()
        run.kube.run("scale", "-n", KAFKA, BROKERS, "--replicas=3")

    def writes() -> bool:
        command = produce(STREAM, "user-service", "back")
        text = run.shell("user-service", KAFKA_CLIENT, command)[1]
        # The brokers had to keep the users too: a new pod must find its volume.
        expect(ALWAYS_REFUSED not in text, f"the users are gone: {text[-1500:]}")
        return written(text)

    wait_for(run, "the next write", writes, 300)
    back = round(run.now() - start, 1)
    wait_for(run, "the replicas in sync", lambda: replicated(run), 300)
    run.record("two brokers stopped", error=error, writes_again_seconds=back)


def volume_drill(run: Run) -> None:
    """One broker loses its volume and gets everything back from the others."""
    start = run.now()
    lose_volumes(run, KAFKA, "kafka", 2)
    run.deps.sleep(2.0)
    wait_for(run, "kafka-2", lambda: pod_ready(run, KAFKA, "kafka-2"), 300)
    wait_for(run, "the replicas in sync", lambda: replicated(run), 300)
    run.record("one volume lost", in_sync_seconds=round(run.now() - start, 1))


def lose_volumes(run: Run, space: str, name: str, *numbers: int) -> None:
    """Delete the volumes of pods and kill the pods."""
    claims = [f"data-{name}-{number}" for number in numbers]
    run.kube.run("delete", "pvc", "-n", space, *claims, "--wait=false")
    kill(run, space, *(f"{name}-{number}" for number in numbers))


def restore_drill(run: Run, chart: Path) -> None:
    """S5.4: every broker and volume is gone; topics, users and data come back."""
    count = f"wc -l < {outbox_file()}"
    script = f"{consume(STREAM, 'user-service', 'user-service-outbox')} 2>/dev/null"
    run.shell("user-service", KAFKA_CLIENT, f"{script} > {outbox_file()}")
    before = int(run.shell("user-service", KAFKA_CLIENT, count)[1].split()[-1])
    start = run.now()
    approval = "vilna.io/delete-approved=true"
    run.kube.run("annotate", "statefulset", "-n", KAFKA, "kafka", approval)
    run.kube.run("delete", "statefulset", "-n", KAFKA, "kafka")
    claims = [f"data-kafka-{number}" for number in range(3)]
    run.kube.run("delete", "pvc", "-n", KAFKA, *claims)
    apply_store(run, KAFKA)
    wait_rollout(run, KAFKA, "kafka")
    counts = {}
    for service in SERVICES:
        done, log = provision(run, chart, service)
        expect(done, f"the declaration of {service} failed after the loss: {log}")
        counts[service] = changes(log)
    declared = round(run.now() - start, 1)
    replay = produce(STREAM, "user-service", "x").replace(
        "echo 'x' |", f"cat {outbox_file()} |"
    )
    _done, text = run.shell("user-service", KAFKA_CLIENT, replay)
    expect(written(text), f"the replay failed: {text[-1500:]}")
    script = f"{consume(STREAM, 'user-service', 'user-service-check')} 2>/dev/null"
    after = int(run.shell("user-service", KAFKA_CLIENT, f"{script} | wc -l")[1])
    expect(before == after > 0, f"{before} messages before, {after} after the replay")
    run.record(
        "everything lost",
        changes=counts,
        declared_seconds=declared,
        replayed=after,
        total_seconds=round(run.now() - start, 1),
    )


def outbox_file() -> str:
    """Return the file that stands in for the outbox of the producer."""
    return "/tmp/outbox"  # nosec B108


# -------------------------------------------------------------------------- valkey


def valkey(host: str, command: str, user: str, port: int = 6379) -> str:
    """Return a valkey-cli command of one service user.

    The Service of the history leads to either pod, and the replica answers with the
    address of the primary (``MOVED``). A cluster client follows it, so ``-c`` does too.
    The name of one pod stays without it: then the answer must be of this pod.
    """
    login = "REDISCLI_AUTH=$(cat /client/valkey)"
    options = "--tls --cacert /client/ca.crt --no-auth-warning"
    if host == "valkey-history":
        options += " -c"
    return (
        f"{login} timeout 5 valkey-cli -h {host}.valkey.svc.cluster.local"
        f" -p {port} {options} --user {user} {command}"
    )


def ask(run: Run, service: str, host: str, command: str, port: int = 6379) -> str:
    """Run one Valkey command as a service and return the answer."""
    script = valkey(host, command, service, port)
    return run.shell(service, VALKEY_CLIENT, script)[1].strip()


def primary(run: Run) -> str:
    """Return the primary of the cache as a client finds it, or nothing."""
    command = "sentinel get-master-addr-by-name valkey"
    text = ask(run, "user-service", "valkey-sentinel", command, 26379)
    found = re.search(r"valkey-\d", text)
    return found.group(0) if found else ""


def valkey_prefixes(repo: Path) -> list[tuple[str, str, str]]:
    """Return the store, the user and the beginning of the keys of every entry."""
    path = repo / pt.ADDONS_DIR / VALKEY / "values.yaml"
    return [
        (store, user["name"], key.removesuffix("*"))
        for store, users in pt._load_yaml_file(path)["users"].items()
        for user in users
        for key in user["keys"]
    ]


def every_user_drill(run: Run, hosts: Mapping[str, str]) -> None:
    """Every user writes its own keys and reads those of no other, in both stores."""
    entries = valkey_prefixes(run.cfg.repo)
    refused = 0
    for store, user, prefix in entries:
        text = ask(run, user, hosts[store], f"set {prefix}own 1")
        expect(text == "OK", f"{user} cannot write its own key {prefix}own: {text}")
        for other, owner, foreign in entries:
            if owner == user:
                continue
            text = ask(run, user, hosts[other], f"get {foreign}own")
            denied = "NOPERM" in text or "WRONGPASS" in text
            expect(denied, f"{user} reads {foreign}own of {owner}: {text}")
            refused += 1
    run.record("valkey users", users=len(entries), foreign_reads_refused=refused)


def valkey_isolation_drill(run: Run) -> None:
    """S5.1 and S5.6: a user reaches only its own keys and no command shows others."""
    cache, history = primary(run), "valkey-history-0"
    every_user_drill(run, {"cache": cache, "history": history})
    allowed = (
        ("user-service", cache, "set us:drill 1", "OK"),
        ("user-service", cache, "incr us:lockout", "1"),
        ("api-gateway-service", cache, "set rl:drill 1", "OK"),
        ("api-gateway-service", cache, "eval 'return 1' 1 rl:drill", "1"),
        ("notification-service", history, "zadd nh:{drill}:z 1 a", "1"),
    )
    refused = (
        ("user-service", cache, "get rl:drill"),
        ("user-service", cache, "set cs:drill 1"),
        ("api-gateway-service", cache, "get us:drill"),
        ("api-gateway-service", cache, "eval 'return 1' 1 us:drill"),
        ("user-service", cache, "scan 0"),
        ("user-service", cache, "keys '*'"),
        ("user-service", cache, "flushall"),
        ("user-service", cache, "config get '*'"),
        ("user-service", cache, "acl list"),
        ("user-service", cache, "client tracking on bcast"),
        ("notification-service", cache, "get us:drill"),
        ("user-service", history, "get nh:drill"),
    )
    for service, host, command, answer in allowed:
        text = ask(run, service, host, command)
        expect(text == answer, f"{service}: {command}: {text}")
    for service, host, command in refused:
        text = ask(run, service, host, command)
        denied = "NOPERM" in text or "WRONGPASS" in text
        expect(denied, f"{service}: {command} was not refused: {text}")
    plain = f"timeout 5 valkey-cli -h {cache}.valkey.svc.cluster.local ping"
    _done, text = run.shell("user-service", VALKEY_CLIENT, plain)
    expect("PONG" not in text, "a connection without TLS works")
    anonymous = f"timeout 5 valkey-cli -h {cache}.valkey.svc.cluster.local --tls"
    _done, text = run.shell(
        "user-service", VALKEY_CLIENT, f"{anonymous} --cacert /client/ca.crt get x"
    )
    expect("NOAUTH" in text, f"a connection without a login works: {text}")
    names = [f"{item[0]}: {item[2]}" for item in refused]
    run.record("valkey isolation", allowed=len(allowed), refused=names)


def store_metrics(run: Run, pod: str) -> str:
    """Return what the exporter tells vmagent about one pod of a store.

    Not through the API server: the network policy lets it in only when the exporter
    runs on its node.
    """
    page = f"http://{VALKEY_EXPORTER}.{VALKEY}.svc.cluster.local:9121/scrape"
    target = f"rediss://{pod}.valkey.svc.cluster.local:6379"
    # A failed command would lose what wget says.
    script = f"timeout 15 wget -qO- '{page}?target={target}' || true"
    return run.shell(OBSERVABILITY, SCRAPER, script)[1]


def run_cronjob(run: Run, name: str, number: int) -> str:
    """Start a CronJob of Valkey at once and return the log of its Job."""
    job = f"{name}-{number}"
    run.kube.run("create", "job", "-n", VALKEY, job, f"--from=cronjob/{name}")
    done = ("--for=condition=Complete", "--timeout=430s")
    run.kube.run("wait", "-n", VALKEY, f"job/{job}", *done)
    return run.kube.run("logs", "-n", VALKEY, f"job/{job}")


def pause_cronjob(run: Run, name: str, paused: bool) -> None:
    """Stop or resume the schedule of a CronJob of Valkey; a Job that runs may end."""
    patch = json.dumps({"spec": {"suspend": paused}})
    run.kube.run("patch", "cronjob", "-n", VALKEY, name, "-p", patch)
    active = ("get", "cronjob", "-n", VALKEY, name, "-o", "jsonpath={.status.active}")
    wait_for(run, f"the end of {name}", lambda: not run.kube.run(*active).strip(), 430)


def valkey_login_drill(run: Run) -> None:
    """A Job gives the running cache and its Sentinels the login of the gateway."""
    sentinels = [f"valkey-sentinel-{i}" for i in (0, 1, 2)]
    ports = {"valkey-0": 6379, "valkey-1": 6379, **dict.fromkeys(sentinels, 26379)}
    fields = "jsonpath={.items[*].metadata.uid}"
    uids = ("get", "pods", "-n", VALKEY, *ports, "-o", fields)
    before = run.kube.run(*uids)
    # Sealed Secrets would write this mark together with a new login.
    items = pt._objects(pt._yaml().safe_load_all(render_addon(run, VALKEY, "prod")))
    marks = [pt._dig(item, "spec", "template", "data") for item in items]
    mark = next(item["_sealed"] for item in marks if item and "_sealed" in item)
    patch = json.dumps({"stringData": {"_sealed": mark}})
    run.kube.run("patch", "secret", "-n", VALKEY, "valkey-acl", "-p", patch)
    service = "api-gateway-service"
    # A scheduled run would give the login back before the first run of the drill.
    pause_cronjob(run, "gateway-login-sync", True)
    for pod, port in ports.items():
        script = (
            'REDISCLI_AUTH="$(cat /run/valkey/password)" valkey-cli --tls --cacert '
            f"/etc/valkey/tls/ca.crt -p {port} --user platform acl deluser {service}"
        )
        run.kube.run("exec", "-n", VALKEY, pod, "--", "sh", "-c", script)
        text = ask(run, service, pod, "ping", port)
        expect("WRONGPASS" in text, f"{pod}: the login is still there: {text}")
    first, second = (
        run_cronjob(run, "gateway-login-sync", number) for number in (1, 2)
    )
    expect(first.count(": changed") == len(ports), f"the first run: {first}")
    expect(second.count(": no change") == len(ports), f"the second run: {second}")
    pause_cronjob(run, "gateway-login-sync", False)
    for pod, port in ports.items():
        text = ask(run, service, pod, "ping", port)
        expect(text == "PONG", f"{pod}: the login does not work: {text}")
    expect(run.kube.run(*uids) == before, "a pod of a store was replaced")
    run.record("valkey login", pods=len(ports), restarted=0)


def valkey_metrics_drill(run: Run) -> None:
    """The Job gives running stores the user of the metrics; nothing restarts."""
    pods = [f"{name}-{i}" for name in ("valkey", "valkey-history") for i in (0, 1)]
    argv = (
        "get",
        "pods",
        "-n",
        VALKEY,
        *pods,
        "-o",
        "jsonpath={.items[*].metadata.uid}",
    )
    before = run.kube.run(*argv)
    for number in (1, 2):
        text = run_cronjob(run, "exporter-user", number)
    expect(text.count(": no change") == len(pods), f"the second run changed: {text}")
    for pod in pods:
        text = store_metrics(run, pod)
        for metric in ("redis_up 1", "redis_memory_max_bytes 1"):
            said = [line for line in text.splitlines() if "error" in line.lower()]
            said = said[-3:] or [text[-300:]]
            expect(f"\n{metric}" in text, f"{pod}: {metric} is missing: {said}")
    expect(run.kube.run(*argv) == before, "a pod of a store was replaced")
    page = (
        f"timeout 5 wget -qO- http://{VALKEY_EXPORTER}.valkey.svc.cluster.local:9121/"
    )
    done, _text = run.shell("user-service", VALKEY_CLIENT, page)
    expect(not done, "a service reads the metrics")
    run.record("valkey metrics", pods=len(pods), restarted=0)


def failover_drill(run: Run) -> None:
    """The primary of the cache dies; Sentinel promotes the replica with the data."""
    old = primary(run)
    expect(ask(run, "user-service", old, "set us:kept 1") == "OK", "cannot write")

    def copied() -> bool:
        return "state=online" in ask(run, "user-service", old, "info replication")

    wait_for(run, "the replica of the cache", copied, 60)
    run.deps.sleep(2.0)
    start = run.now()
    kill(run, VALKEY, old)
    writers: list[str] = []

    def writes() -> bool:
        new = primary(run)
        if new in ("", old):
            return False
        writers.append(new)
        return ask(run, "user-service", new, "set us:after 1") == "OK"

    wait_for(run, "the next write to the cache", writes, 120)
    away = round(run.now() - start, 1)
    # Not from a second question to Sentinel: one of the three can still name the old
    # pod, which is back by then, empty.
    new = writers[-1]
    kept = ask(run, "user-service", new, "get us:kept")
    if kept != "1":
        state = ask(run, "user-service", new, "info replication")
        raise pt.E2EError(f"the key is gone after the failover: {new}: {kept}: {state}")
    wait_for(run, old, lambda: pod_ready(run, VALKEY, old), 180)

    def follows() -> bool:
        return "role:slave" in ask(run, "user-service", old, "info replication")

    wait_for(run, "the old primary as a replica", follows, 60)
    run.record("cache primary killed", no_writes_seconds=away, key_kept=True)


# Per store of Valkey: the user, the beginning of its keys and where it writes.
WRITERS = {
    "cache": ("user-service", "us:rollout:", "$host"),
    "history": ("notification-service", "nh:{drill}:rollout:", "valkey-history"),
}


def start_writer(run: Run, store: str) -> None:
    """Write numbered keys in the background and note what the store took."""
    user, prefix, host = WRITERS[store]
    find = valkey(
        "valkey-sentinel", "sentinel get-master-addr-by-name valkey", user, 26379
    )
    look = f"host=$({find} | head -n 1 | cut -d . -f 1);" if store == "cache" else ""
    script = (
        "rm -f /tmp/rollout.*; (n=0; while [ ! -e /tmp/rollout.stop ]; do"
        f" n=$((n + 1)); {look}"
        f' if [ "$({valkey(host, f"set {prefix}$n 1", user)})" = OK ];'
        ' then echo "$(date +%s) $n" >> /tmp/rollout.log; fi; sleep 0.2; done;'
        " echo $n > /tmp/rollout.done) > /dev/null 2>&1 &"
    )
    done, text = run.shell(user, VALKEY_CLIENT, script)
    expect(done, f"the writer of the {store} did not start: {text}")


def written_keys(run: Run, store: str) -> dict[str, Any]:
    """Stop the writer of a store and compare its notes with the keys that are there."""
    user, prefix, _host = WRITERS[store]

    def ended() -> bool:
        return run.shell(user, VALKEY_CLIENT, "test -f /tmp/rollout.done")[0]

    run.shell(user, VALKEY_CLIENT, "touch /tmp/rollout.stop")
    wait_for(run, f"the end of the writer of the {store}", ended, 60)
    host = primary(run) if store == "cache" else "valkey-history"
    exists = valkey(host, 'exists "$@"', user)
    script = (
        f"echo tried $(cat /tmp/rollout.done); {PAUSE} /tmp/rollout.log;"
        f" echo kept $(cut -d ' ' -f 2 /tmp/rollout.log | sed 's/^/{prefix}/'"
        f" | xargs -n 500 sh -c '{exists}' x)"
    )
    text = run.shell(user, VALKEY_CLIENT, script)[1]
    found = re.search(
        r"tried (\d+)\s+lines (\d+) pause (\d+) at \d+\s+kept ([\d ]+)", text
    )
    if not found:
        raise pt.E2EError(f"the writer of the {store} has no result: {text[-1500:]}")
    tried, wrote, pause = map(int, found.groups()[:3])
    kept = sum(map(int, found.group(4).split()))
    facts = {"acknowledged": wrote, "failed": tried - wrote, "lost": wrote - kept}
    return {**facts, "longest_pause": pause}


def valkey_rollout_drill(run: Run) -> None:
    """New limits restart both stores and Sentinel at once while services write."""
    roll(run, VALKEY, unlimited=True)
    wait_history(run)
    for store in WRITERS:
        start_writer(run, store)
    run.deps.sleep(10.0)
    seconds = roll(run, VALKEY)
    wait_history(run)
    found = {store: written_keys(run, store) for store in WRITERS}
    run.record("valkey rollout", seconds=seconds, **found)
    for store, facts in found.items():
        expect(facts["acknowledged"] > 0, f"the {store} took no key: {facts}")
        expect(facts["lost"] == 0, f"the {store} lost keys in the rollout: {facts}")


# The command of docs/valkey.md, "Fill the history again". It logs in with the
# certificate of the broker, so nobody needs a password.
REPLAY_HISTORY = (
    "KAFKA_HEAP_OPTS=-Xmx128m KAFKA_LOG4J_OPTS= /opt/kafka/bin/kafka-consumer-groups.sh"
    ' --bootstrap-server "$POD_NAME.$HEADLESS_DOMAIN:9094" --command-config'
    ' <(printf "%s\\n" security.protocol=SSL ssl.truststore.type=PEM'
    " ssl.truststore.location=/run/kafka/truststore.pem ssl.keystore.type=PEM"
    " ssl.keystore.location=/run/kafka/keystore.pem) --group notification-history"
    " --all-topics --reset-offsets --to-earliest --execute"
)


def replay_history(run: Run) -> None:
    """Let the group of the history read its topics from the beginning again."""
    pod = ("exec", "-n", KAFKA, "kafka-0", "--")
    text = run.kube.run(*pod, "bash", "-c", REPLAY_HISTORY)
    done = re.search(r"^notification-history +iam\.events\.v1 ", text, re.MULTILINE)
    expect(done is not None, f"the offsets were not reset: {text[-1500:]}")


def rebuild_history(run: Run) -> int:
    """Stand in for the history consumer: read Kafka and write the history."""
    read = consume("iam.events.v1", "notification-service", "notification-history")
    _done, text = run.shell(
        "notification-service", KAFKA_CLIENT, f"{read} 2>/dev/null | grep '^event-'"
    )
    events = [line for line in text.splitlines() if line.startswith("event-")]
    for number, event in enumerate(events):
        command = f"zadd nh:{{drill}}:z {number} {event}"
        ask(run, "notification-service", "valkey-history", command)
    kept = ask(run, "notification-service", "valkey-history", "zcard nh:{drill}:z")
    expect(kept == str(len(events)), f"{kept} of {len(events)} events are kept")
    return len(events)


def history_drill(run: Run) -> None:
    """S5.5: an empty history comes back from Kafka, the read marks do not."""
    lines = "\\n".join(f"event-{number}" for number in range(10))
    write = produce("iam.events.v1", "iam-control", "x")
    write = write.replace("echo 'x' |", f"printf '{lines}\\n' |")
    _done, text = run.shell("api-gateway-service", KAFKA_CLIENT, write)
    expect(written(text), f"cannot write the events: {text[-1500:]}")
    service, host = "notification-service", "valkey-history"
    ask(run, service, host, "del nh:{drill}:z")
    before = rebuild_history(run)
    text = ask(run, service, host, "set nh:{drill}:w 5")
    expect(text == "OK", f"cannot write the read mark: {text}")
    run.deps.sleep(2.0)
    kill(run, VALKEY, "valkey-history-0", "valkey-history-1")
    run.deps.sleep(2.0)
    wait_history(run)
    kept = ask(run, service, "valkey-history-0", "zcard nh:{drill}:z")
    expect(kept == str(before), f"a restart lost the history: {kept}")
    start = run.now()
    lose_volumes(run, VALKEY, "valkey-history", 0, 1)
    run.deps.sleep(2.0)
    wait_history(run)
    empty = ask(run, service, host, "exists nh:{drill}:z nh:{drill}:w")
    expect(empty == "0", f"the history is not empty: {empty}")
    # The group has read these events already, so it must first go back.
    replay_history(run)
    after = rebuild_history(run)
    marks = ask(run, service, host, "exists nh:{drill}:w")
    expect(before == after == 10, f"{before} events before, {after} after the loss")
    expect(marks == "0", "the read mark came back")
    run.record(
        "history lost",
        rebuilt=after,
        read_marks="reset (accepted)",
        kept_by_a_restart=True,
        seconds=round(run.now() - start, 1),
    )


def wait_history(run: Run) -> None:
    """Wait until both pods of the history are ready, agree and hold the same data."""
    for number in range(2):
        name = f"valkey-history-{number}"
        wait_for(run, name, lambda pod=name: pod_ready(run, VALKEY, pod), 180)

    def paired() -> bool:
        text = ask(run, "notification-service", "valkey-history-0", "cluster nodes")
        if "slave" not in text or "fail" in text or len(text.splitlines()) != 2:
            return False
        # A new replica is listed some seconds before it has copied the data.
        owner = next((line for line in text.splitlines() if "0-16383" in line), "")
        primary_pod = f"valkey-history-{0 if 'valkey-history-0' in owner else 1}"
        text = ask(run, "notification-service", primary_pod, "info replication")
        return "state=online" in text

    wait_for(run, "the replica of the history", paired, 120)


def promotion_drill(run: Run) -> None:
    """The node of the history primary is gone; a person promotes the replica."""
    service = "notification-service"
    text = ask(run, service, "valkey-history", "set nh:{drill}:kept 1")
    expect(text == "OK", f"cannot write to the history: {text}")
    text = ask(run, service, "valkey-history-0", "cluster nodes")
    owner = next(line for line in text.splitlines() if "0-16383" in line)
    old = 0 if "valkey-history-0" in owner else 1
    new = f"valkey-history-{1 - old}"
    run.deps.sleep(2.0)
    lose_volumes(run, VALKEY, "valkey-history", old)
    start = run.now()
    promote = (
        'export REDISCLI_AUTH="$(cat /run/valkey/password)";'
        " valkey-cli --tls --cacert /etc/valkey/tls/ca.crt --user platform"
        " --no-auth-warning cluster failover takeover"
    )
    argv = ("exec", "-n", VALKEY, new, "--", "sh", "-c", promote)
    text = run.kube.run(*argv)
    expect("OK" in text, f"the promotion failed: {text}")

    def writes() -> bool:
        return ask(run, service, new, "set nh:{drill}:after 1") == "OK"

    wait_for(run, "the next write to the history", writes, 60)
    away = round(run.now() - start, 1)
    kept = ask(run, service, new, "get nh:{drill}:kept")
    expect(kept == "1", f"the promoted replica has lost a key: {kept}")
    wait_history(run)
    run.record("history promoted", key_kept=True, writes_after_command_seconds=away)


# ------------------------------------------------------------------------- memory


def under_replicated(run: Run) -> int:
    """Return how many partitions the exporter reports, or -1 when it names no topic."""
    script = "wget -qO- http://127.0.0.1:9308/metrics"
    argv = ("exec", "-n", KAFKA, f"deployment/{EXPORTER}", "--", "sh", "-c", script)
    done, text = run.attempt(*argv)
    metric = r"^kafka_topic_partition_under_replicated_partition\{.*\} (\d+)$"
    values = re.findall(metric, text, re.MULTILINE)
    return sum(map(int, values)) if done and values else -1


def metrics_drill(run: Run) -> None:
    """S29.7: the exporter shows a missing replica, and that it is back."""

    def scale(count: int) -> None:
        size = f"--replicas={count}"
        run.kube.run("scale", "-n", KAFKA, BROKERS, size)

    # The exporter ends while no broker answers, and each restart waits longer.
    wait_for(run, "the metrics", lambda: under_replicated(run) == 0, 400)
    try:
        scale(2)
        seen = wait_for(run, "missing replicas", lambda: under_replicated(run) > 0, 200)
    finally:
        # The next drills need all three brokers, also after a failure here.
        scale(3)
    back = wait_for(run, "no missing one", lambda: under_replicated(run) == 0, 300)
    run.record("metrics of the replicas", seen_seconds=seen, cleared_seconds=back)


def memory(run: Run) -> None:
    """Record the working set of every pod, for the memory budget."""
    found = {}
    for space, name in workloads():
        pods = run.kube.json("get", "pods", "-n", space)["items"]
        for pod in (item["metadata"]["name"] for item in pods):
            if re.fullmatch(rf"{name}-\d+", pod):
                script = "cat /sys/fs/cgroup/memory.current"
                argv = ("exec", "-n", space, pod, "--", "sh", "-c", script)
                found[pod] = round(int(run.kube.run(*argv)) / 1024**2)
    run.record("memory", mebibytes=found)


DRILLS: tuple[tuple[str, Callable[[Run, Path], None]], ...] = (
    ("provision", provision_drill),
    ("policy", policy_drill),
    ("isolation", lambda run, _chart: isolation_drill(run)),
    ("valkey-isolation", lambda run, _chart: valkey_isolation_drill(run)),
    ("valkey-metrics", lambda run, _chart: valkey_metrics_drill(run)),
    ("valkey-login", lambda run, _chart: valkey_login_drill(run)),
    ("broker", lambda run, _chart: broker_drill(run)),
    ("quorum", lambda run, _chart: quorum_drill(run)),
    ("volume", lambda run, _chart: volume_drill(run)),
    ("metrics", lambda run, _chart: metrics_drill(run)),
    ("failover", lambda run, _chart: failover_drill(run)),
    ("history", lambda run, _chart: history_drill(run)),
    ("promotion", lambda run, _chart: promotion_drill(run)),
    ("memory", lambda run, _chart: memory(run)),
    ("kafka-rollout", lambda run, _chart: kafka_rollout_drill(run)),
    ("valkey-rollout", lambda run, _chart: valkey_rollout_drill(run)),
    ("restore", restore_drill),
)

NO_JOBS = "!batch.kubernetes.io/job-name"
WITHOUT_TOPICS = {
    *("policy", "valkey-isolation", "valkey-metrics", "valkey-login"),
    *("failover", "promotion", "memory", "valkey-rollout"),
}


def make_exporter_user(run: Run) -> None:
    """Start the CronJob at once: the brokers run without the user of the exporter.

    The exporter is not Ready before that, and each of its restarts waits longer.
    """
    limit = f"--timeout={run.kube.timeout}s"
    run.kube.run("rollout", "status", "-n", KAFKA, BROKERS, limit)
    source = f"--from=cronjob/{EXPORTER_USER}"
    run.kube.run("create", "job", "-n", KAFKA, EXPORTER_USER, source)
    done, log = job_end(run, EXPORTER_USER)
    expect(done, f"the user of the exporter was not made: {log}")


def run_drills(run: Run, only: Iterable[str] = ()) -> None:
    """Install everything and run the drills in their order."""
    install_secrets(run)
    install_addons(run)
    chart = stage_consumer(run)
    make_exporter_user(run)
    for service in (KAFKA, OBSERVABILITY, *VALKEY_USERS):
        # Without the pods of Jobs: tls-copy runs every ten minutes, and a pod that has
        # ended is never Ready again.
        pods = ("pod", "-l", NO_JOBS, "-n", service, "--for=condition=Ready")
        run.kube.run("wait", *pods, f"--timeout={run.kube.timeout}s")
    chosen = set(only)
    if chosen - WITHOUT_TOPICS:
        # Every other drill needs the topics, the users and their rights.
        chosen.add("provision")
    problems = []
    for name, drill in DRILLS:
        if chosen and name not in chosen:
            continue
        try:
            drill(run, chart)
        except (pt.E2EError, pt.ToolError) as error:
            # One run shows every fault, but without the topics the rest means nothing.
            problems.append(f"{name}: {error}")
            if name == "provision":
                break
    expect(not problems, "; ".join(problems))


def write_evidence(run: Run, passed: bool) -> None:
    """Write the measured results; they hold no key and no password."""
    folder = run.cfg.repo / ARTIFACT_DIR
    folder.mkdir(parents=True, exist_ok=True)
    data = {"passed": passed, "results": run.evidence}
    text = json.dumps(data, indent=2, sort_keys=True) + "\n"
    (folder / "evidence.json").write_text(text, encoding="utf-8")


def diagnose(run: Run) -> None:
    """Print the state of the pods after a failure."""
    for space in (KAFKA, VALKEY):
        print(run.attempt("get", "pods", "-n", space, "-o", "wide")[1])
    for space, name in (*workloads(), (KAFKA, EXPORTER)):
        argv = ("logs", "-n", space, "--tail=25", "--prefix", "-l")
        print(run.attempt(*argv, f"app.kubernetes.io/name={name}")[1])


def execute(
    cfg: pt.E2EConfig, deps: pt.Deps, only: Sequence[str], network: str = ""
) -> None:
    """Create the cluster, run the drills and delete the cluster again."""
    state = pt.E2EState()
    try:
        state.tools = pt._install_tools(cfg, deps)
        create_cluster(cfg, deps, state, network)
        kubeconfig = str(cfg.kubeconfig)
        kube = pt.Kube(state.tools["kubectl"], kubeconfig, deps.runner, cfg.timeout)
        kube = replace(kube, sleep=deps.sleep, monotonic=deps.monotonic)
        run = Run(cfg, deps, kube, state.tools["helm"])
        try:
            run_drills(run, only)
        except Exception:
            diagnose(run)
            write_evidence(run, False)
            raise
        write_evidence(run, True)
    finally:
        if not cfg.keep:
            if state.cluster_started:
                argv = [state.tools["k3d"], "cluster", "delete", cfg.name]
                pt._call(deps.runner, argv, timeout=180)
            shutil.rmtree(cfg.work, ignore_errors=True)


def main(argv: Sequence[str] | None = None, deps: pt.Deps | None = None) -> int:
    """Run the CLI; side effects are injectable for tests."""
    parser = argparse.ArgumentParser(prog="platform_messaging_e2e")
    parser.add_argument("--root", default=str(pt.DEFAULT_ROOT))
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument(
        "--network", default="", help="use this Docker network, not a new one"
    )
    names = [name for name, _drill in DRILLS]
    parser.add_argument("--only", action="append", choices=names, default=[])
    args = parser.parse_args(argv)
    deps = deps or pt.Deps()
    name = deps.run_name().replace("ptree", "msg")
    work = deps.workdir(name)
    repo = Path(args.root).resolve()
    cfg = pt.E2EConfig(repo, "k3d", name, work, args.keep, args.timeout)
    try:
        execute(cfg, deps, args.only, args.network)
    except (pt.E2EError, pt.ToolError, pt.UsageError) as exc:
        print(f"messaging e2e failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
