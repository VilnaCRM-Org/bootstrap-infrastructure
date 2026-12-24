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


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """The parts of the open add-ons that the module reads."""
    files: dict[str, Any] = {
        "databases": {"databases": {"core": {}, "users": {}}},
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
    assert secret["metadata"]["namespace"] == "kube-system"
    assert secret["metadata"]["labels"]["vilna.io/dev-secret"] == "true"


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
