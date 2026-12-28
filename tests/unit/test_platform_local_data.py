"""Data tier of the local cluster: add-ons and generated Secrets (S10.2)."""

from __future__ import annotations

import base64
import hashlib
import importlib
import sys
from itertools import count
from pathlib import Path
from typing import Any

import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
keys = importlib.import_module("_cluster_secrets_keys")
ld = importlib.import_module("platform_local_data")
pt = importlib.import_module("platform_tree")


CORE = {"namespace": "core-service"}
USERS = {
    "namespace": "user-service",
    "copy": {"secret": "pg-role-users", "encryptedPassword": ""},
}


GATEWAY = {
    "namespace": "api-gateway",
    "owner": "iam_owner",
    "runtime": {"login": "iam_runtime", "direct": 40, "encryptedPassword": ""},
}


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """The parts of the open add-ons that the module reads."""
    files: dict[str, Any] = {
        "databases": {"databases": {"core": CORE, "users": USERS}},
        "valkey": {"users": {"cache": [{"name": "a"}], "history": [{"name": "b"}]}},
        "kafka": {},
    }
    for name, values in files.items():
        folder = tmp_path / pt.ADDONS_DIR / name
        folder.mkdir(parents=True)
        (folder / "values.yaml").write_text(yaml.safe_dump(values), encoding="utf-8")
    return tmp_path


def passwords() -> ld.Password:
    numbers = count()
    return lambda: f"password-{next(numbers)}"


def test_expand_skips_what_the_checkout_does_not_have(tree: Path) -> None:
    assert ld.expand(tree, ["valkey", "flags"]) == (["valkey"], ["flags"])
    there, absent = ld.expand(tree, ["databases", "databases"])
    assert (there, absent) == (["databases", "sealed-secrets"], [])
    with pytest.raises(pt.UsageError, match="unknown add-on redis; known: databases"):
        ld.expand(tree, ["redis"])


def test_every_add_on_has_an_overlay() -> None:
    folder = ROOT / "local/platform/optional"
    assert {path.stem for path in folder.glob("*.yaml")} == {*ld.ADDONS, ld.SEALED}
    for name, space in ld.NAMESPACES.items():
        overlay = yaml.safe_load((folder / f"{name}.yaml").read_text("utf-8"))
        assert overlay["namespace"] == space


def test_namespaces_overlay() -> None:
    names = ld.namespaces_overlay(["kafka", "flags"])["namespaces"]
    assert names == {"kafka-test": {"enabled": True}, "flags": {"enabled": True}}


def test_the_passwords_of_the_databases_are_sealed(tree: Path) -> None:
    secret, values = ld.sealed_databases(tree, passwords())
    assert set(values["databases"]) == {"core", "users"}
    sealed = values["databases"]["core"]["encryptedPassword"]
    assert b"password" not in base64.b64decode(sealed)
    assert "copy" not in values["databases"]["core"]
    assert len(values["databases"]["users"]["copy"]["encryptedPassword"]) > 100
    assert secret["metadata"]["namespace"] == "kube-system"
    assert secret["metadata"]["labels"]["vilna.io/dev-secret"] == "true"


def test_both_logins_of_the_gateway_get_a_password(tree: Path) -> None:
    file = tree / pt.ADDONS_DIR / "databases/values.yaml"
    file.write_text(yaml.safe_dump({"databases": {"gateway": GATEWAY}}), "utf-8")
    file.with_name("values-local.yaml").write_text("{}\n", encoding="utf-8")
    _, values = ld.sealed_databases(tree, passwords())
    entry = values["databases"]["gateway"]
    assert len(entry["encryptedPassword"]) > 100
    assert len(entry["runtime"]["encryptedPassword"]) > 100
    names = {
        item["metadata"]["name"]: item["stringData"]["username"]
        for item in ld.secrets("databases", tree, passwords())
    }
    assert names == {
        "gateway-login": "iam_owner",
        "gateway-runtime-login": "iam_runtime",
    }


def write_projects(tree: Path, **destinations: list[str]) -> None:
    folder = tree / pt.PROJECTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    for name, spaces in destinations.items():
        found = [{"namespace": space} for space in spaces]
        text = yaml.safe_dump({"spec": {"destinations": found}})
        (folder / f"{name.replace('_', '-')}.yaml").write_text(text, "utf-8")


def test_a_password_is_copied_only_where_the_add_ons_may_write(tree: Path) -> None:
    _, sealed = ld.sealed_databases(tree, passwords())
    space = "user-service-test"

    def copied() -> tuple[bool, list[str]]:
        found = ld.database_values(tree, sealed)
        spaces = found["sealed-secrets"]["sealed-secrets"]["additionalNamespaces"]
        return "copy" in found["databases"]["databases"]["users"], spaces

    assert copied() == (False, ["databases"])
    write_projects(tree, user_service_test=[space])
    write_projects(tree, addon_databases=[space], addon_sealed_secrets=[])
    assert copied() == (False, ["databases"])
    write_projects(tree, addon_sealed_secrets=[space])
    assert copied() == (True, ["databases", space])
    assert "copy" in sealed["databases"]["users"]


def test_the_logins_keep_their_label(tree: Path) -> None:
    file = tree / pt.ADDONS_DIR / "databases/values-local.yaml"
    file.write_text("enabled: true\n", encoding="utf-8")
    names = [
        (item["metadata"]["namespace"], item["metadata"]["name"], item["stringData"])
        for item in ld.secrets("databases", tree, passwords())
    ]
    assert names == [
        ("databases", "core-login", {"username": "core"}),
        ("databases", "users-login", {"username": "users"}),
    ]
    given = {"namespace": "user-service-test", "copy": {"encryptedPassword": "x"}}
    file.write_text(yaml.safe_dump({"databases": {"users": given}}), "utf-8")
    last = ld.secrets("databases", tree, passwords())[-1]
    assert last["metadata"]["namespace"] == "user-service-test"
    assert last["metadata"]["name"] == "pg-role-users"
    assert last["type"] == "kubernetes.io/basic-auth"
    assert last["metadata"]["labels"] == {"vilna.io/dev-secret": "true"}
    assert set(last["metadata"]["annotations"].values()) == {"true"}


def test_kafka_gets_a_certificate_of_its_own_authority(tree: Path) -> None:
    tls, admin = ld.secrets("kafka", tree, passwords())
    assert admin["stringData"] == {"password": "password-0"}
    data = tls["stringData"]
    leaf = x509.load_pem_x509_certificate(data["tls.crt"].encode())
    authority = x509.load_pem_x509_certificate(data["ca.crt"].encode())
    leaf.verify_directly_issued_by(authority)
    assert [item.value for item in leaf.subject] == ["kafka"]
    assert leaf.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    names = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    hosts = names.get_values_for_type(x509.DNSName)
    assert "kafka.kafka-test.svc" in hosts
    assert "*.kafka-headless.kafka-test.svc.cluster.local" in hosts
    assert data["tls.key"].startswith("-----BEGIN PRIVATE KEY-----")
    assert isinstance(leaf.public_key(), ec.EllipticCurvePublicKey)
    assert keys.fingerprint(leaf) != keys.fingerprint(authority)


def test_valkey_stores_only_hashes_of_the_users(tree: Path) -> None:
    _, plain, acl = ld.secrets("valkey", tree, passwords())
    given = plain["stringData"]
    assert set(given) == {"a", "b", "platform"}
    for name in ("a", "b"):
        digest = hashlib.sha256(given[name].encode()).hexdigest()
        assert acl["stringData"][name] == digest
    assert acl["stringData"]["platform"] == given["platform"]


@pytest.mark.parametrize("addon", sorted(ld.MARKS))
def test_the_mark_is_the_last_secret_and_all_have_the_label(
    tree: Path, addon: str
) -> None:
    made = ld.secrets(addon, tree, passwords())
    assert made[-1]["metadata"]["name"] == ld.MARKS[addon]
    for item in made:
        assert item["metadata"]["labels"] == {"vilna.io/dev-secret": "true"}
        assert item["metadata"]["namespace"] == ld.namespace(addon)
