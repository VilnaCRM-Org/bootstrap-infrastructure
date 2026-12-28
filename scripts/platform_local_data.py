#!/usr/bin/env python3
"""Data tier of the local cluster: its add-ons and generated Secrets (S10.2).

PostgreSQL, Kafka, Valkey and the flag relay are the charts of ``platform/addons`` with
their pins. Every key and password is made here, on the developer's computer, and goes
into the cluster only. docs/local-cluster.md, "Databases, Kafka, Valkey and flags".
"""

from __future__ import annotations

import datetime
import hashlib
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import _cluster_secrets_keys as keys
import platform_databases as pd
import platform_secrets_e2e as sealing
import platform_tree as pt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

DATABASES = "databases"
KAFKA = "kafka"
VALKEY = "valkey"
SEALED = "sealed-secrets"
FLAGS = "flags"
ADDONS = (DATABASES, KAFKA, VALKEY, FLAGS)
# An add-on of the environment test writes into this namespace.
NAMESPACES = {KAFKA: "kafka-test", VALKEY: "valkey-test"}
DEV_LABELS = {"vilna.io/dev-secret": "true"}
KEEP = {
    "sealedsecrets.bitnami.com/managed": "true",
    "sealedsecrets.bitnami.com/patch": "true",
}
CERTIFICATE_DAYS = 825

Password = Callable[[], str]


def expand(root: Path, wanted: Iterable[str]) -> tuple[list[str], list[str]]:
    """The add-ons to turn on, and those that this checkout does not have yet."""
    names = sorted(set(wanted))
    unknown = [name for name in names if name not in ADDONS]
    if unknown:
        known = ", ".join(ADDONS)
        raise pt.UsageError(f"unknown add-on {', '.join(unknown)}; known: {known}")
    there = [name for name in names if (root / pt.ADDONS_DIR / name).is_dir()]
    absent = [name for name in names if name not in there]
    if DATABASES in there:
        there.append(SEALED)
    return there, absent


def namespace(addon: str) -> str:
    """The namespace in which the pods of an add-on run."""
    return NAMESPACES.get(addon, addon)


def namespaces_overlay(addons: Sequence[str]) -> dict[str, Any]:
    """Turn on the namespaces of the add-ons."""
    return {"namespaces": {namespace(name): {"enabled": True} for name in addons}}


def dev_secret(space: str, name: str, data: Mapping[str, str]) -> dict[str, Any]:
    """A Secret of the local cluster, with the label that marks it as one."""
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": name, "namespace": space, "labels": dict(DEV_LABELS)},
        "stringData": dict(data),
    }


def sealed_databases(
    tree: Path, password: Password
) -> tuple[dict[str, Any], dict[str, Any]]:
    """A new sealing key as a Secret, and values with one sealed password per login."""
    key, certificate = keys.new_sealing()
    values = pt._load_yaml_file(tree / pt.ADDONS_DIR / DATABASES / "values.yaml")
    sealed: dict[str, Any] = {}
    for name, entry in values["databases"].items():
        plain, client = password().encode(), f"{entry['namespace']}-test"
        login = sealing.seal(certificate, DATABASES, f"{name}-login", plain)
        sealed[name] = {"namespace": client, "encryptedPassword": login}
        if entry.get("runtime"):
            plain_too, where = password().encode(), f"{name}-runtime-login"
            own = sealing.seal(certificate, DATABASES, where, plain_too)
            sealed[name]["runtime"] = {"encryptedPassword": own}
        if entry.get("copy"):
            copied = sealing.seal(certificate, client, entry["copy"]["secret"], plain)
            sealed[name]["copy"] = {"encryptedPassword": copied}
    secret = sealing._key_object(key, certificate)
    secret["metadata"]["labels"] |= DEV_LABELS
    return secret, {"databases": sealed}


def _writes_into(tree: Path, addon: str, space: str) -> bool:
    """Whether the project of an add-on may write into a namespace that exists."""
    projects = tree / pt.PROJECTS_DIR
    if not (projects / f"{space}.yaml").is_file():
        return False
    project = pt._load_yaml_file(projects / f"addon-{addon}.yaml")
    return any(item["namespace"] == space for item in project["spec"]["destinations"])


def database_values(tree: Path, sealed: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The values of the databases and of Sealed Secrets for this snapshot.

    A service may need its password before its chart is installed, so the add-on copies
    it into the namespace of the service. Without that namespace, or without the right
    to write there, no copy is made and the databases start all the same.
    """
    databases, spaces = {}, [DATABASES]
    for name, given in sealed["databases"].items():
        entry, space = dict(given), given["namespace"]
        if "copy" in entry:
            if all(_writes_into(tree, addon, space) for addon in (DATABASES, SEALED)):
                spaces.append(space)
            else:
                del entry["copy"]
        databases[name] = entry
    controller = {"sealed-secrets": {"additionalNamespaces": spaces}}
    return {DATABASES: {"databases": databases}, SEALED: controller}


def _logins(tree: Path, _password: Password) -> list[dict[str, Any]]:
    """The Secrets of the logins, with the label and without the password.

    The controller of Sealed Secrets adds the password. The two annotations tell it to
    keep what is there already, so the label stays.
    """
    folder = tree / pt.ADDONS_DIR / DATABASES
    base = pt._load_yaml_file(folder / "values.yaml")
    values = pt._merge(base, pt._load_yaml_file(folder / "values-local.yaml"))
    made = []
    for login in pd.logins(values):
        places = [(DATABASES, login.secret)]
        copy = values["databases"][login.database].get("copy") or {}
        if copy.get("encryptedPassword"):
            places.append((login.space, copy["secret"]))
        for space, title in places:
            item = dev_secret(space, title, {"username": login.name})
            item["metadata"]["annotations"] = dict(KEEP)
            made.append({**item, "type": "kubernetes.io/basic-auth"})
    return made


def certificate(common_name: str, hosts: Sequence[str]) -> dict[str, str]:
    """A throwaway CA with one server certificate, as the files of a TLS Secret."""
    now = datetime.datetime.now(datetime.timezone.utc)

    def issue(
        subject: str, issuer: str, public: Any, signer: Any, *more: Any
    ) -> x509.Certificate:
        def name(text: str) -> x509.Name:
            return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])

        builder = (
            x509.CertificateBuilder()
            .subject_name(name(subject))
            .issuer_name(name(issuer))
            .public_key(public)
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(hours=1))
            .not_valid_after(now + datetime.timedelta(days=CERTIFICATE_DAYS))
        )
        for extension, critical in more:
            builder = builder.add_extension(extension, critical)
        return builder.sign(signer, hashes.SHA256())

    ca_key = ec.generate_private_key(ec.SECP256R1())
    key = ec.generate_private_key(ec.SECP256R1())
    authority = "vilna-local-ca"
    is_ca = (x509.BasicConstraints(ca=True, path_length=0), True)
    ca = issue(authority, authority, ca_key.public_key(), ca_key, is_ca)
    names = (x509.SubjectAlternativeName([x509.DNSName(item) for item in hosts]), False)
    leaf = issue(common_name, authority, key.public_key(), ca_key, names)
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return {
        "tls.key": private.decode(),
        "tls.crt": keys.cert_pem(leaf),
        "ca.crt": keys.cert_pem(ca),
    }


def _hosts(space: str, *services: str) -> list[str]:
    ends = ("svc", "svc.cluster.local")
    return [f"{service}.{space}.{end}" for service in services for end in ends]


def _kafka(_tree: Path, password: Password) -> list[dict[str, Any]]:
    space = NAMESPACES[KAFKA]
    # The broker accepts only the subject CN=kafka.
    tls = certificate(KAFKA, _hosts(space, KAFKA, "*.kafka-headless"))
    return [
        dev_secret(space, "kafka-tls", tls),
        dev_secret(space, "kafka-admin", {"password": password()}),
    ]


def _valkey(tree: Path, password: Password) -> list[dict[str, Any]]:
    space = NAMESPACES[VALKEY]
    values = pt._load_yaml_file(tree / pt.ADDONS_DIR / VALKEY / "values.yaml")
    users = [item["name"] for store in values["users"].values() for item in store]
    plain = {name: password() for name in (*users, "platform")}
    acl = {name: hashlib.sha256(plain[name].encode()).hexdigest() for name in users}
    return [
        dev_secret(space, "valkey-tls", certificate(VALKEY, _hosts(space, "*"))),
        # The passwords for a developer; the store itself reads only the hashes.
        dev_secret(space, "valkey-passwords", plain),
        dev_secret(space, "valkey-acl", {**acl, "platform": plain["platform"]}),
    ]


_MAKERS: dict[str, Callable[[Path, Password], list[dict[str, Any]]]] = {
    DATABASES: _logins,
    KAFKA: _kafka,
    VALKEY: _valkey,
}
# The last Secret of each add-on; when it exists, all of them do.
MARKS = {KAFKA: "kafka-admin", VALKEY: "valkey-acl"}
GENERATED = tuple(_MAKERS)


def secrets(addon: str, tree: Path, password: Password) -> list[dict[str, Any]]:
    """The Secrets that a person creates in test and prod (docs/kafka.md).

    Those of the databases have no mark: they hold no password, so each start may
    apply them again.
    """
    return _MAKERS[addon](tree, password)
