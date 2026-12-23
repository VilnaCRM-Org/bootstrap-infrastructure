#!/usr/bin/env python3
"""Prove the secret add-ons of S4.3 and S4.11 on a disposable cluster.

``platform_tree.py e2e`` runs ``e2e`` in a child process before the edge phase. The key
is made here for this one cluster and never leaves it. The phase

1. waits for metrics-server, which k3s ships (k3d only);
2. asks with SubjectAccessReviews what the controllers may do with Secrets, and that
   cert-manager was refused nothing while it issued the private CA;
3. turns Sealed Secrets on without a sealing key: the controller must stop and not make
   one;
4. adds a key where first boot puts it: a SealedSecret must unseal in its own namespace
   and a copy of it must not unseal in another one (strict scope);
5. replaces the controller, as after a rebuild of the cluster: the same SealedSecret
   must unseal again, and the key must be the same single object as before.
"""

from __future__ import annotations

import argparse
import base64
import json
import secrets
import struct
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import _cluster_secrets_keys as keys
import platform_edge as pe
import platform_tree as pt
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ADDON = "sealed-secrets"
CONTROLLER = "sealed-secrets-controller"
KEY_NAMESPACE = "kube-system"
# Name, label and type as in scripts/k3s_first_boot.py.
KEY_NAME = "sealing-key-bootstrap"
KEY_LABEL = "sealedsecrets.bitnami.com/sealed-secrets-key"
HOME, OTHER = "cert-manager", "observability"
PROBE = "sealed-probe"
FIELD = "value"
CERT_MANAGER_PODS = ("cert-manager", "cert-manager-cainjector", "cert-manager-webhook")
SEALER = f"{ADDON}:{CONTROLLER}"
ISSUER = "cert-manager:cert-manager"
# (allowed, account, verb, resource, namespace); an empty namespace means all of them.
ACCESS = (
    (True, SEALER, "list", "secrets", KEY_NAMESPACE),
    (False, SEALER, "create", "secrets", KEY_NAMESPACE),
    (False, SEALER, "update", "secrets", KEY_NAMESPACE),
    (False, SEALER, "delete", "secrets", KEY_NAMESPACE),
    (True, SEALER, "create", "secrets", HOME),
    (True, SEALER, "create", "secrets", OTHER),
    (False, SEALER, "list", "secrets", HOME),
    (False, SEALER, "create", "secrets", "website-test"),
    (False, SEALER, "list", "secrets", pt.ARGOCD_NAMESPACE),
    (True, ISSUER, "create", "secrets", HOME),
    (False, ISSUER, "list", "secrets", ""),
    (False, ISSUER, "get", "secrets", KEY_NAMESPACE),
    (False, ISSUER, "create", "secrets", "website-test"),
    (False, ISSUER, "create", "pods", HOME),
    (False, "cert-manager:cert-manager-cainjector", "list", "secrets", ""),
)


def _note(line: str) -> None:
    print(f"secrets: {line}", flush=True)


def seal(cert: x509.Certificate, namespace: str, name: str, value: bytes) -> str:
    """Encrypt ``value`` as ``kubeseal`` does with strict scope.

    A fresh AES key encrypts the value, so the zero nonce is used once per key. The RSA
    label binds that key to one name in one namespace.
    """
    public = cert.public_key()
    if not isinstance(public, rsa.RSAPublicKey):
        raise pt.UsageError("the sealing certificate needs an RSA key")
    session = AESGCM.generate_key(bit_length=256)
    oaep = padding.OAEP(
        mgf=padding.MGF1(hashes.SHA256()),
        algorithm=hashes.SHA256(),
        label=f"{namespace}/{name}".encode(),
    )
    wrapped = public.encrypt(session, oaep)
    body = AESGCM(session).encrypt(bytes(12), value, None)
    return base64.b64encode(struct.pack(">H", len(wrapped)) + wrapped + body).decode()


def sealed_secret(namespace: str, sealed: str) -> dict[str, Any]:
    """The SealedSecret of the probe with one encrypted value."""
    return {
        "apiVersion": "bitnami.com/v1alpha1",
        "kind": "SealedSecret",
        "metadata": {"name": PROBE, "namespace": namespace},
        "spec": {"encryptedData": {FIELD: sealed}},
    }


def _key_object(key: rsa.RSAPrivateKey, cert: x509.Certificate) -> dict[str, Any]:
    data = {"tls.crt": keys.cert_pem(cert), "tls.key": keys.key_pem(key)}
    labels = {KEY_LABEL: "active"}
    meta = {"name": KEY_NAME, "namespace": KEY_NAMESPACE, "labels": labels}
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "type": "kubernetes.io/tls",
        "metadata": meta,
        "stringData": data,
    }


def _key_identities(session: pe.Session) -> list[str]:
    """Name, uid and version of every sealing key, never its content."""
    fields = ("name", "uid", "resourceVersion")
    text = "/".join(f"{{.metadata.{field}}}" for field in fields)
    path = f'{{range .items[*]}}{text}{{"\\n"}}{{end}}'
    space = ("--namespace", KEY_NAMESPACE)
    argv = (*space, "get", "secrets", "-l", KEY_LABEL, "-o", f"jsonpath={path}")
    return session.kube.run(*argv).split()


def _until(session: pe.Session, want: str, probe: Any) -> Any:
    """Repeat ``probe`` until it returns something, or fail with ``want``."""
    end = session.deadline()
    while not (found := probe()):
        if session.kube.monotonic() >= end:
            raise pt.E2EError(f"timed out: {want}")
        session.kube.sleep(pe.POLL_SECONDS)
    return found


# ------------------------------------------------------------------------- steps


def _check_metrics_server(session: pe.Session) -> None:
    if session.cluster != "k3d":
        _note("metrics-server skipped: kind does not ship it")
        return
    ready = ("wait", "--for=condition=Available", "apiservice/v1beta1.metrics.k8s.io")
    session.kube.retry(*ready, deadline=session.deadline())
    _until(session, "metrics-server measures a node", lambda: _node_metrics(session))
    _note("metrics-server of k3s measures the node")


def _node_metrics(session: pe.Session) -> list[Any]:
    text = session.kube.run("get", "--raw", "/apis/metrics.k8s.io/v1beta1/nodes")
    return pe._list(json.loads(text).get("items"))


def _check_access(session: pe.Session) -> None:
    for want, account, verb, resource, namespace in ACCESS:
        space, _, name = account.partition(":")
        attributes = {"verb": verb, "resource": resource, "namespace": namespace}
        review = {
            "apiVersion": "authorization.k8s.io/v1",
            "kind": "SubjectAccessReview",
            "spec": {
                "user": f"system:serviceaccount:{account}",
                "groups": [
                    "system:serviceaccounts",
                    f"system:serviceaccounts:{space}",
                    "system:authenticated",
                ],
                "resourceAttributes": attributes,
            },
        }
        argv = ("create", "-f", "-", "-o", "json")
        text = session.kube.run(*argv, input_text=json.dumps(review))
        got = pt._dig(json.loads(text), "status", "allowed") is True
        label = f"{name} {verb} {resource} in {namespace or 'all namespaces'}"
        if got is not want:
            raise pt.E2EError(f"access {label}: {got}, expected {want}")
        _note(f"access {label}: {got}")


def _check_refusals(session: pe.Session, namespace: str, names: Sequence[str]) -> None:
    """A controller with too few rights looks Healthy and only logs the refusals."""
    for name in names:
        argv = ("--namespace", namespace, "logs", f"deployment/{name}", "--tail=-1")
        lines = [
            line
            for line in session.kube.run(*argv).splitlines()
            if "forbidden" in line.lower()
        ]
        if lines:
            raise pt.E2EError(f"{name} was refused something: {lines[0]}")
    _note(f"nothing was refused to {', '.join(names)}")


def _stopped(session: pe.Session) -> bool:
    """Whether a container of the controller has ended at least once."""
    pods = session.kube.json("--namespace", ADDON, "get", "pods")
    return any(
        status.get("restartCount") or pt._dig(status, "state", "terminated")
        for pod in pe._list(pods.get("items"))
        for status in pe._list(pt._dig(pod, "status", "containerStatuses"))
    )


def _start_without_key(session: pe.Session) -> str:
    """Turn the add-on on and expect that it stops; return the served commit."""
    pe._enable_namespaces(session, (ADDON,))
    pe._sync(session, "turn on the namespace of Sealed Secrets", [pe.NAMESPACES])
    pe._enable(session, ADDON, apiServer={"cidrs": pe._api_server(session)})
    sha = pe._commit(session, "turn on Sealed Secrets", [ADDON])
    _until(session, "the controller stops without a key", lambda: _stopped(session))
    if _key_identities(session):
        raise pt.E2EError("the controller made a sealing key of its own")
    _note("without a sealing key the controller stops and makes none")
    return sha


def _replace_pod(session: pe.Session) -> None:
    space = ("--namespace", ADDON)
    session.kube.run(*space, "delete", "pods", "--all", "--wait=true")
    ready = ("rollout", "status", f"deployment/{CONTROLLER}")
    session.kube.retry(*space, *ready, deadline=session.deadline())


def _unsealed(session: pe.Session, namespace: str) -> str:
    """The value of the probe Secret in one namespace, or an empty text."""
    argv = ("--namespace", namespace, "get", "secret", PROBE, "--ignore-not-found")
    text = session.kube.run(*argv, "-o", "json")
    data = pt._dig(json.loads(text), "data", FIELD) if text.strip() else None
    return base64.b64decode(data or "").decode()


def _refused(session: pe.Session, namespace: str) -> bool:
    """Whether the controller says that it cannot decrypt the probe there."""
    argv = ("--namespace", namespace, "get", "sealedsecret", PROBE)
    conditions = pt._dig(session.kube.json(*argv), "status", "conditions")
    return any(
        item.get("type") == "Synced" and item.get("status") == "False"
        for item in pe._list(conditions)
    )


def _wait_unsealed(session: pe.Session, value: str) -> None:
    want = f"the SealedSecret unseals in {HOME}"
    found = _until(session, want, lambda: _unsealed(session, HOME))
    if found != value:
        raise pt.E2EError("the Secret holds another value than the sealed one")


def _check_unseal(session: pe.Session, sha: str) -> None:
    key, cert = keys.new_sealing()
    pe._apply(session, [_key_object(key, cert)])
    _replace_pod(session)
    pe._wait_synced(session, "Sealed Secrets with its key", [ADDON], sha)
    before = _key_identities(session)
    value = secrets.token_hex(16)
    sealed = seal(cert, HOME, PROBE, value.encode())
    pe._apply(session, [sealed_secret(HOME, sealed), sealed_secret(OTHER, sealed)])
    _wait_unsealed(session, value)
    _note(f"a SealedSecret unseals in {HOME}")
    _until(session, f"the copy fails in {OTHER}", lambda: _refused(session, OTHER))
    if _unsealed(session, OTHER):
        raise pt.E2EError(f"a SealedSecret of {HOME} unsealed in {OTHER}")
    _note(f"its copy does not unseal in {OTHER}")
    # A rebuilt cluster has the SealedSecret and the key, but no Secret.
    session.kube.run("--namespace", HOME, "delete", "secret", PROBE)
    _replace_pod(session)
    _wait_unsealed(session, value)
    _note("a new controller unseals the SealedSecret that exists already")
    after = _key_identities(session)
    if len(after) != 1 or after != before:
        raise pt.E2EError(f"the sealing key changed: {before} became {after}")
    _note("the sealing key is the same single object as before")


def _diagnose(session: pe.Session) -> None:
    """Print states and logs; the controllers never log a value or a key."""
    for argv in (
        ("--namespace", ADDON, "get", "pods,events", "-o", "wide"),
        ("--namespace", ADDON, "logs", f"deployment/{CONTROLLER}", "--tail=50"),
        ("--namespace", HOME, "get", "pods,events,certificates", "-o", "wide"),
        ("--namespace", HOME, "logs", "deployment/cert-manager", "--tail=50"),
        ("get", "sealedsecrets", "--all-namespaces"),
        ("--namespace", pt.ARGOCD_NAMESPACE, "get", "applications", "-o", "wide"),
    ):
        try:
            print(session.kube.run(*argv), flush=True)
        except pt.ToolError as exc:
            _note(f"no diagnostics: {exc}")


def run_e2e(session: pe.Session) -> None:
    """Run every step on the disposable cluster, which is deleted afterwards."""
    try:
        _check_metrics_server(session)
        _check_refusals(session, HOME, CERT_MANAGER_PODS)
        sha = _start_without_key(session)
        _check_access(session)
        _check_unseal(session, sha)
        _check_refusals(session, ADDON, (CONTROLLER,))
    except (pt.E2EError, pt.ToolError):
        _diagnose(session)
        raise
    _note(f"passed on {session.cluster}")


# --------------------------------------------------------------------------- CLI


def _values(argv: Sequence[str] | None) -> Mapping[str, Any]:
    parser = argparse.ArgumentParser(prog="platform_secrets_e2e")
    parser.add_argument("command", choices=("e2e",))
    parser.add_argument("--cluster", choices=("k3d", "kind"), required=True)
    for flag in ("kubectl", "kubeconfig", "repo", "root"):
        parser.add_argument(f"--{flag}", required=True)
    parser.add_argument("--timeout", type=int, default=pt.DEFAULT_TIMEOUT_SECONDS)
    return vars(parser.parse_args(argv))


def main(argv: Sequence[str] | None = None, deps: pe.Deps | None = None) -> int:
    """Run the CLI; side effects are injectable for tests."""
    args = _values(argv)
    deps = deps or pe.Deps()
    kube = pt.Kube(
        args["kubectl"],
        args["kubeconfig"],
        deps.runner,
        args["timeout"],
        deps.sleep,
        deps.monotonic,
    )
    # This phase starts no pod of its own, so the session needs no image.
    session = pe.Session(
        kube, Path(args["root"]), Path(args["repo"]), args["cluster"], ""
    )
    try:
        run_e2e(session)
    except pt.E2EError as exc:
        print(f"secrets e2e failed: {exc}", file=sys.stderr)
        return 1
    except pt.ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
