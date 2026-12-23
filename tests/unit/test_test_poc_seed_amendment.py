"""TEST PoC seed amendment remains exact, offline and unactivated."""

import json
from pathlib import Path

import pytest
from infra.governance import (
    _test_poc_capability_statements,
    _TestPocTarget,
)
from seed import policy_registry as registry
from seed import test_poc_prerequisite_amendment as capability
from test_governance_test_poc_capability import arguments


def test_catalog_proposes_only_four_test_policy_updates():
    old = registry.load_catalog("test")
    prod = registry.load_catalog("prod")
    candidate = capability.build_catalog()
    assert registry.document_hash(candidate) == capability.RESULT_CATALOG_SHA256
    assert registry.document_hash(old) == registry.CATALOG_HASHES["test"]
    assert registry.document_hash(prod) == registry.CATALOG_HASHES["prod"]
    assert set(candidate["policies"]) == set(old["policies"])
    assert candidate["principals"] == old["principals"]
    assert {
        arn
        for arn in old["policies"]
        if old["policies"][arn] != candidate["policies"][arn]
    } == capability.TARGETS
    assert (
        candidate["provenance"]["test_poc_prerequisites_amendment"][
            "activation_authorized"
        ]
        is False
    )
    for arn in capability.TARGETS:
        doc = capability._document(candidate, arn)
        assert (
            registry.document_hash(doc) == candidate["policies"][arn]["template_sha256"]
        )
        assert len(registry.canonical_json(doc)) <= 6144


def test_proposed_boundary_equals_staged_service_capability(monkeypatch):
    read_text = Path.read_text

    def staged(path, *args, **kwargs):
        value = read_text(path, *args, **kwargs)
        if path.name == "test-poc-identity.json":
            identity = json.loads(value)
            identity["enabled"] = True
            return json.dumps(identity)
        return value

    monkeypatch.setattr(Path, "read_text", staged)
    args = arguments()
    proposed = _test_poc_capability_statements(
        _TestPocTarget(
            args.account_id,
            args.partition,
            capability.REPOSITORY,
            args.region,
            capability.REPOSITORY,
        ),
        args.settings,
        write=True,
    )
    assert (
        proposed
        == json.loads(
            Path(capability.__file__)
            .with_name("test_poc_prerequisites.json")
            .read_text()
        )["statements"]
    )
    candidate = capability.build_catalog()
    boundary = capability._document(candidate, capability.BOUNDARY)
    assert boundary["Statement"][-6:] == proposed


def test_amendment_rejects_changed_manifest_and_baseline(monkeypatch):
    read_text = Path.read_text

    def changed_manifest(path, *args, **kwargs):
        value = read_text(path, *args, **kwargs)
        if path.name == "test_poc_prerequisites.json":
            return value.replace("test-poc-prerequisites/v1", "unreviewed/v1")
        return value

    monkeypatch.setattr(Path, "read_text", changed_manifest)
    with pytest.raises(ValueError, match="manifest"):
        capability.build_catalog()
    monkeypatch.setattr(Path, "read_text", read_text)
    monkeypatch.setattr(capability, "BASELINE_POLICY_HASHES", {})
    with pytest.raises(ValueError, match="baseline"):
        capability.build_catalog()


@pytest.mark.parametrize(
    "values",
    [None, [], [capability.BOUNDARY, capability.POLICY_ARN]],
)
def test_amendment_rejects_invalid_policy_resource_list(values):
    with pytest.raises(ValueError):
        capability._add_to_exact_list(
            {"Resource": values}, "Resource", capability.BOUNDARY
        )
