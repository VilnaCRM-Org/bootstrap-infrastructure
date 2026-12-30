"""Unit tests for the Contabo pre-apply guards (issue 749)."""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import importlib.util
import json
import sys
import types
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import contabo_preapply_guard as guard  # noqa: E402
import contabo_stack as stack  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


def _cluster_network() -> Any:
    """Load the pure network module of the clusters program."""
    path = ROOT / "pulumi" / "clusters" / "cluster_network.py"
    spec = importlib.util.spec_from_file_location("cluster_network_guard", path)
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


PULUMI_YAML = """name: contabo-clusters
runtime: python
packages:
  contabo:
    source: terraform-provider
    parameters:
      - contabo/contabo
      - 0.1.44
"""
BODY = "\n# Record\n\nBody text.\n"
INSTANCE_TYPE = "contabo:index/instance:Instance"
FIREWALL_TYPE = "contabo:index/firewall:Firewall"
URN_PREFIX = "urn:pulumi:main::contabo-clusters::"
INSTANCE_URN = f"{URN_PREFIX}{INSTANCE_TYPE}::main-1"
FIREWALL_URN = f"{URN_PREFIX}{FIREWALL_TYPE}::cluster-fw"
FOUR = ["userData", "imageId", "rootPassword", "sshKeys"]
IGNORED = [*FOUR, "region"]


def _record(
    version: str = "0.1.44",
    by: str = "Kravalg",
    on: str = "2026-12-17",
    sha: str | None = None,
    body: str = BODY,
) -> str:
    """Build a record text with the given front-matter values."""
    digest = guard.content_sha256(version, body) if sha is None else sha
    return (
        "---\n"
        "title: Contabo stack\n"
        f'provider_version: "{version}"\n'
        f'reviewed_by: "{by}"\n'
        f'reviewed_on: "{on}"\n'
        f'content_sha256: "{digest}"\n'
        f"---\n{body}"
    )


def _instance_step(name: str = "main-1", **overrides: Any) -> dict[str, Any]:
    """Return a protected Contabo instance preview step."""
    step: dict[str, Any] = {
        "op": "same",
        "urn": f"{URN_PREFIX}{INSTANCE_TYPE}::{name}",
        "newState": {
            "type": INSTANCE_TYPE,
            "protect": True,
            "retainOnDelete": True,
            "ignoreChanges": list(IGNORED),
        },
    }
    step.update(overrides)
    return step


def _firewall_step(**overrides: Any) -> dict[str, Any]:
    """Return a protected Contabo firewall preview step."""
    step: dict[str, Any] = {
        "op": "same",
        "urn": FIREWALL_URN,
        "newState": {"type": FIREWALL_TYPE, "protect": True, "retainOnDelete": True},
    }
    step.update(overrides)
    return step


def _stack_yaml(
    nodes: object,
    product: str = "V91",
    region: str = "EU",
    attach: object = False,
    **extra: object,
) -> str:
    """Return a stack config file text with the given values."""
    config = {
        "contabo-clusters:region": region,
        "contabo-clusters:productId": product,
        "contabo-clusters:nodes": nodes,
        **extra,
    }
    if attach is not None:
        config["contabo-clusters:firewallAttach"] = attach
    return json.dumps({"config": config})


def _config(stack_name: str, nodes: list[dict[str, Any]], **kwargs: Any) -> Any:
    """Parse a stack config built from the given nodes."""
    return guard.parse_stack_config(_stack_yaml(nodes, **kwargs), stack_name)


MAIN_NODES = [
    {"name": "main-1", "importId": "100200300"},
    {"name": "main-2"},
    {"name": "main-3"},
]


# --------------------------------------------------------------------------- pin


def test_read_pinned_version_accepts_exact_pin() -> None:
    """An exact x.y.z terraform-provider pin is returned."""
    assert guard.read_pinned_version(PULUMI_YAML) == "0.1.44"


@pytest.mark.parametrize(
    "text",
    [
        "name: x\n",
        "- not a mapping\n",
        "packages: []\n",
        "packages:\n  contabo: 1\n",
        "packages:\n  contabo:\n    source: other\n",
        "packages:\n  contabo:\n    source: terraform-provider\n    parameters: x\n",
        "packages:\n  contabo:\n    source: terraform-provider\n"
        "    parameters: [contabo/contabo]\n",
        "packages:\n  contabo:\n    source: terraform-provider\n"
        "    parameters: [other/contabo, 0.1.44]\n",
        "packages:\n  contabo:\n    source: terraform-provider\n"
        "    parameters: [contabo/contabo, '>=0.1.44']\n",
        "packages:\n  contabo:\n    source: terraform-provider\n"
        "    parameters: [contabo/contabo, '^0.1.44']\n",
        "packages:\n  contabo:\n    source: terraform-provider\n"
        "    parameters: [contabo/contabo, '~0.1']\n",
        "packages:\n  contabo:\n    source: terraform-provider\n"
        "    parameters: [contabo/contabo, 1]\n",
        "packages: [unclosed\n",
    ],
)
def test_read_pinned_version_rejects_ranges_and_missing_pins(text: str) -> None:
    """Missing packages, wrong source, ranges and invalid YAML raise."""
    with pytest.raises(guard.GuardInputError):
        guard.read_pinned_version(text)


def test_check_pin_passes_for_signed_matching_record() -> None:
    """A signed record with the pinned version and current body passes."""
    result = guard.check_pin(PULUMI_YAML, _record())
    assert result.ok
    assert result.as_dict() == {"check": "pin", "ok": True, "findings": []}


def test_check_pin_fails_on_version_bump() -> None:
    """A bumped pin needs the record to be re-read and signed."""
    result = guard.check_pin(PULUMI_YAML, _record(version="0.1.43"))
    assert any("signed for 0.1.43" in item for item in result.findings)


def test_check_pin_accepts_unsigned_record() -> None:
    """The review signature is optional; a matching version passes."""
    text = (
        "---\nprovider_version: 0.1.44\nreviewed_by:\nreviewed_on:\n"
        f"content_sha256:\n---\n{BODY}"
    )
    assert guard.check_pin(PULUMI_YAML, text).ok


def test_check_pin_reports_missing_version_as_none() -> None:
    """A record without provider_version reports <none>."""
    text = f"---\nreviewed_by: a\nreviewed_on: 2026-12-17\n---\n{BODY}"
    findings = guard.check_pin(PULUMI_YAML, text).findings
    assert any("signed for <none>" in item for item in findings)


def test_check_pin_ignores_body_change() -> None:
    """Editing the body after signing no longer blocks the pin check."""
    assert guard.check_pin(PULUMI_YAML, _record() + "extra\n").ok


def test_content_sha256_covers_provider_version() -> None:
    """The signed digest is SHA-256 of provider_version, a newline and the body."""
    expected = hashlib.sha256(f"0.1.44\n{BODY}".encode()).hexdigest()
    assert guard.content_sha256("0.1.44", BODY) == expected
    assert guard.content_sha256("0.1.45", BODY) != expected


def test_check_pin_accepts_matching_version_bump() -> None:
    """Bumping the pin and the recorded version together passes."""
    bumped_record = _record().replace(
        'provider_version: "0.1.44"', 'provider_version: "0.1.45"'
    )
    bumped_yaml = PULUMI_YAML.replace("- 0.1.44\n", "- 0.1.45\n")
    assert guard.check_pin(bumped_yaml, bumped_record).ok


def test_check_pin_reports_bad_pulumi_yaml_as_finding() -> None:
    """A broken pin is a finding, and no version comparison is made."""
    findings = guard.check_pin("name: x\n", _record()).findings
    assert findings == ("Pulumi.yaml has no packages.contabo entry",)


def test_check_pin_raises_on_yaml_syntax_error() -> None:
    """A YAML syntax error in Pulumi.yaml is a hard input error, not a finding."""
    with pytest.raises(guard.GuardYamlSyntaxError):
        guard.check_pin("packages: [\n", _record())


@pytest.mark.parametrize(
    "text",
    [
        "no front matter",
        "---\nprovider_version: 1\n",
        "---\n---\nbody",
        "---\n- a list\n---\nbody",
        "---\nkey: [unclosed\n---\nbody",
    ],
)
def test_split_record_rejects_malformed_front_matter(text: str) -> None:
    """Records need a closed YAML mapping as front matter."""
    with pytest.raises(guard.GuardInputError):
        guard.split_record(text)


def test_split_record_renders_dates_and_missing_keys() -> None:
    """Unquoted YAML dates render as ISO text; missing keys are empty."""
    _front, values, body = guard.split_record("---\nreviewed_on: 2026-12-17\n---\nB")
    assert values["reviewed_on"] == "2026-12-17"
    assert values["reviewed_by"] == ""
    assert body == "B"


def test_sign_record_rewrites_signed_keys_and_keeps_others() -> None:
    """Signing sets all four keys, keeps other lines and passes the pin guard."""
    unsigned = (
        "---\ntitle: Contabo spike\nprovider_version: 0.1.40\n"
        "reviewed_by: ''\nmeta:\n  reviewed_on: nested\n---\n" + BODY
    )
    signed = guard.sign_record(unsigned, "0.1.44", "Kravalg", "2026-12-17")
    assert "title: Contabo spike" in signed
    assert "  reviewed_on: nested" in signed
    assert 'reviewed_on: "2026-12-17"' in signed
    assert f'content_sha256: "{guard.content_sha256("0.1.44", BODY)}"' in signed
    assert signed.endswith(BODY)
    assert guard.check_pin(PULUMI_YAML, signed).ok


def test_sign_record_requires_a_new_review() -> None:
    """Re-signing with the same reviewer and date is refused."""
    with pytest.raises(guard.GuardInputError, match="new reviewed_by"):
        guard.sign_record(_record(), "0.1.44", "Kravalg", "2026-12-17")


@pytest.mark.parametrize(
    ("by", "on"),
    [
        ("", "2026-12-17"),
        ("a\nb", "2026-12-17"),
        ("a\rb", "2026-12-17"),
        ("Kravalg", "17.12.2026"),
        ("Kravalg", "20261217"),
    ],
)
def test_sign_record_validates_review_fields(by: str, on: str) -> None:
    """Reviewer must be one line and the date must be ISO YYYY-MM-DD."""
    with pytest.raises(guard.GuardInputError):
        guard.sign_record(_record(), "0.1.44", by, on)


# ---------------------------------------------------------------------- firewall


def _rule(**overrides: Any) -> dict[str, Any]:
    """Return one valid S1.3 inbound rule (UDP 51820 from one /32 host)."""
    rule: dict[str, Any] = {
        "protocol": "udp",
        "dest_ports": ["51820"],
        "src_cidrs": [{"ipv4s": ["8.8.8.8/32"]}],
    }
    rule.update(overrides)
    return rule


def _firewall(rule: object, rules_key: str = "inbounds") -> dict[str, Any]:
    """Return a firewall spec in the block-list shape with one inbound rule."""
    return {"rules": [{rules_key: [rule]}]}


def test_allowed_ports_match_the_cluster_network_module() -> None:
    """The guard's port set is the one the Pulumi program emits."""
    network = _cluster_network()
    assert guard.ALLOWED_PORTS == {"udp": frozenset({network.WIREGUARD_UDP_PORT})}
    emitted = network.firewall_rules(["8.8.8.8", "1.1.1.1"])
    assert guard.check_firewall({"rules": emitted}).ok


@pytest.mark.parametrize(
    "rule",
    [
        _rule(),
        _rule(protocol="UDP", dest_ports=[51820]),
        _rule(destPorts=["51820"], dest_ports=None),
        _rule(srcCidrs=[{"ipv4s": ["1.1.1.1", "8.8.8.8/32"]}], src_cidrs=None),
        _rule(src_cidrs=[{"ipv4s": ["8.8.8.8/32"]}, {"ipv4s": ["1.1.1.1/32"]}]),
    ],
)
def test_check_firewall_accepts_valid_rules(rule: dict[str, Any]) -> None:
    """A UDP 51820 rule from single hosts passes in either spelling."""
    assert guard.check_firewall(_firewall(rule)).ok
    assert guard.check_firewall(_firewall(rule, "inbounds")).ok


@pytest.mark.parametrize(
    ("rule", "fragment"),
    [
        (_rule(src_cidrs=None), "has no src_cidr"),
        (_rule(src_cidrs={}), "malformed src_cidr"),
        (_rule(src_cidrs="unknown-sentinel"), "malformed src_cidr"),
        (_rule(src_cidrs=[]), "has an empty src_cidr"),
        (_rule(src_cidrs=[{"ipv4s": []}, {"ipv6s": []}]), "has an empty src_cidr"),
        (_rule(src_cidrs=[{"ipv4s": [""]}]), "empty ipv4 source"),
        (_rule(src_cidrs=[{"ipv4s": [None]}]), "empty ipv4 source"),
        (_rule(src_cidrs=[{"ipv4s": ["300.1.1.1/8"]}]), "invalid ipv4 source"),
        (_rule(src_cidrs=[{"ipv6s": ["10.0.0.0/8"]}]), "under ipv6"),
        (_rule(src_cidrs=[{"ipv4s": ["0.0.0.0/0"]}]), "to the internet"),
        (_rule(src_cidrs=[{"ipv6s": ["::/0"]}]), "to the internet"),
        (_rule(src_cidrs=[{"ipv4s": ["8.8.8.0/24"]}]), "not a single IPv4 /32"),
        (_rule(src_cidrs=[{"ipv4s": "8.8.8.8/32"}]), "malformed src_cidr"),
        (_rule(src_cidrs=[{"ipv6s": ["2001:db8::1/128"]}]), "not a single IPv4 /32"),
        (_rule(src_cidrs=["not-a-block"]), "malformed src_cidr"),
        (_rule(protocol="tcp", dest_ports=["6443"]), "is not allowed"),
        (_rule(protocol="icmp"), "is not allowed"),
        (_rule(protocol=None), "is not allowed"),
        (_rule(dest_ports=None), "has no dest_ports list"),
        (_rule(dest_ports=[]), "has no dest_ports list"),
        (_rule(dest_ports="unknown-sentinel"), "has no dest_ports list"),
        (_rule(dest_ports=["22"]), "outside the peer set"),
        (_rule(dest_ports=["51820", "443"]), "outside the peer set"),
        (_rule(dest_ports=["1-65535"]), "outside the peer set"),
        (_rule(dest_ports=[True]), "outside the peer set"),
        (_rule(dest_ports=[None]), "outside the peer set"),
        ("not-a-rule", "is not an object"),
    ],
)
def test_check_firewall_rejects_bad_rules(rule: object, fragment: str) -> None:
    """Missing, empty, unknown, open and out-of-set values are findings."""
    findings = guard.check_firewall(_firewall(rule)).findings
    assert len(findings) == 1
    assert fragment in findings[0]


def test_check_firewall_reports_port_and_source_findings_together() -> None:
    """A rule with a bad port and no source reports both problems."""
    findings = guard.check_firewall(_firewall(_rule(dest_ports=["22"], src_cidrs=None)))
    assert len(findings.findings) == 2
    both = guard.check_firewall(
        _firewall(_rule(dest_ports=["22"], src_cidrs=[{"ipv4s": []}]))
    )
    assert len(both.findings) == 2
    bad = guard.check_firewall(_firewall(_rule(dest_ports=["22"], src_cidrs=["x"])))
    assert len(bad.findings) == 2


@pytest.mark.parametrize(
    ("inputs", "fragment"),
    [
        ({"rules": "unknown-sentinel"}, "rules are not a list"),
        ({"rules": {"inbounds": []}}, "rules are not a list"),
        ({"rules": ["junk"]}, "rules block is not an object"),
        ({"rules": [{"inbounds": "unknown-sentinel"}]}, "inbounds is not a list"),
        ({"rules": [{"inbounds": {"x": 1}}]}, "inbounds is not a list"),
    ],
)
def test_check_firewall_fails_closed_on_unknown_shapes(
    inputs: dict[str, Any], fragment: str
) -> None:
    """Non-list rules or inbound values (preview sentinels) are findings."""
    step = {"op": "create", "newState": {"type": FIREWALL_TYPE, "inputs": inputs}}
    findings = guard.check_firewall({"steps": [step]}).findings
    assert len(findings) == 1
    assert fragment in findings[0]


@pytest.mark.parametrize(
    "inputs",
    [
        {},
        {"rules": None},
        {"rules": []},
        {"rules": [{}]},
        {"rules": [{"inbounds": None}]},
    ],
)
def test_check_firewall_accepts_no_inbound_rule(inputs: dict[str, Any]) -> None:
    """A firewall without inbound rules (the rehearsal stack) passes."""
    step = {"op": "create", "newState": {"type": FIREWALL_TYPE, "inputs": inputs}}
    assert guard.check_firewall({"steps": [step]}).ok


def test_check_firewall_reads_preview_steps() -> None:
    """Firewall steps are checked; deletes, non-firewalls and junk are skipped."""
    bad = {"rules": [{"inbounds": [_rule(dest_ports=["22"])]}]}
    document = {
        "steps": [
            "junk",
            {"op": "delete", "oldState": {"type": FIREWALL_TYPE, "inputs": bad}},
            {"op": "create", "newState": {"type": INSTANCE_TYPE, "inputs": {}}},
            {"op": "create", "newState": {"type": FIREWALL_TYPE, "inputs": "x"}},
            {"op": "create", "newState": {"type": FIREWALL_TYPE, "inputs": bad}},
            {"op": "create", "newState": {"type": FIREWALL_TYPE, "inputs": {}}},
            {"op": "create"},
        ]
    }
    findings = guard.check_firewall(document).findings
    assert len(findings) == 1
    assert "firewall 0 inbound rule 0 accepts udp port '22'" in findings[0]


def test_check_firewall_refuses_a_document_without_steps_or_rules() -> None:
    """Not a preview and not a firewall spec: an input error, never a pass."""
    with pytest.raises(guard.GuardInputError, match="neither steps nor rules"):
        guard.check_firewall({})
    with pytest.raises(guard.GuardInputError, match="neither steps nor rules"):
        guard.check_firewall({"inputs": {}})
    assert guard.check_firewall({"rules": []}).ok


@pytest.mark.parametrize(
    ("spec", "fragment"),
    [
        (
            {"rules": [{"inbounds": [_rule()], "outbound": []}]},
            "rules block has unknown",
        ),
        ({"rules": [{"srcCidrs": []}]}, "rules block has unknown"),
        ({"rules": [{"inbounds": [_rule(extra="x")]}]}, "has unknown keys ['extra']"),
        ({"rules": [{"inbounds": [_rule(mystery=1)]}]}, "has unknown keys ['mystery']"),
        (
            {
                "rules": [
                    {"inbounds": [_rule(src_cidrs=[{"ipv4s": ["8.8.8.8"], "x": 1}])]}
                ]
            },
            "has unknown keys ['x']",
        ),
    ],
)
def test_check_firewall_refuses_unknown_keys(
    spec: dict[str, Any], fragment: str
) -> None:
    """Unknown keys in a rules block, a rule or a source block are findings."""
    findings = guard.check_firewall(spec).findings
    assert len(findings) == 1
    assert fragment in findings[0]


@pytest.mark.parametrize("document", [[], {"steps": "x"}])
def test_check_firewall_rejects_malformed_documents(document: object) -> None:
    """Non-object input and non-list steps raise input errors."""
    with pytest.raises(guard.GuardInputError):
        guard.check_firewall(document)


def test_step_state_prefers_new_state_then_old_state() -> None:
    """Deletes fall back to oldState; empty steps return an empty mapping."""
    assert guard.step_state({"oldState": {"type": "a"}}) == {"type": "a"}
    assert guard.step_state({"newState": "x"}) == {}


def test_is_contabo_type() -> None:
    """Only contabo:*:<Kind> tokens match."""
    assert guard.is_contabo_type(INSTANCE_TYPE, "Instance")
    assert not guard.is_contabo_type("aws:ec2/instance:Instance", "Instance")
    assert not guard.is_contabo_type(None, "Instance")


# ------------------------------------------------------------- allowlist (fix 5)


def test_check_preview_refuses_resource_types_outside_the_allowlist() -> None:
    """fix-brief-5: an unapproved Contabo resource type is refused outright."""
    object_storage = {
        "op": "create",
        "urn": f"{URN_PREFIX}contabo:index/objectStorage:ObjectStorage::os-1",
        "newState": {"type": "contabo:index/objectStorage:ObjectStorage"},
    }
    private_network = {
        "op": "create",
        "urn": f"{URN_PREFIX}contabo:index/privateNetwork:PrivateNetwork::pn-1",
        "newState": {"type": "contabo:index/privateNetwork:PrivateNetwork"},
    }
    findings = guard.check_preview(
        {"steps": [object_storage, private_network]}
    ).findings
    assert len(findings) == 2
    assert "contabo:index/objectStorage:ObjectStorage" in findings[0]
    assert "contabo:index/privateNetwork:PrivateNetwork" in findings[1]


def test_check_preview_allowlist_accepts_instance_firewall_stack_and_provider() -> None:
    """Allowed types: Instance, Firewall, the Pulumi stack and any provider."""
    stack_step = {"op": "create", "newState": {"type": "pulumi:pulumi:Stack"}}
    provider_step = {"op": "create", "newState": {"type": "pulumi:providers:contabo"}}
    steps = [
        _instance_step(op="import"),
        _firewall_step(op="create"),
        stack_step,
        provider_step,
    ]
    assert guard.check_preview({"steps": steps}).ok


def test_check_preview_allowlist_exempts_same_and_read() -> None:
    """A same/read step of any type never fails the allowlist check."""
    steps = [{"op": "same", "newState": {"type": "anything:Weird"}}, {"op": "read"}]
    assert guard.check_preview({"steps": steps}).ok


def test_is_allowlisted_type() -> None:
    """The pure allowlist predicate matches exactly the documented set."""
    assert guard.is_allowlisted_type(INSTANCE_TYPE)
    assert guard.is_allowlisted_type(FIREWALL_TYPE)
    assert guard.is_allowlisted_type("pulumi:pulumi:Stack")
    assert guard.is_allowlisted_type("pulumi:providers:contabo")
    assert not guard.is_allowlisted_type("contabo:index/objectStorage:ObjectStorage")
    assert not guard.is_allowlisted_type(None)


# ------------------------------------------------------- existingInstanceId (fix 5)


def test_check_preview_refuses_existing_instance_id_input() -> None:
    """fix-brief-5: existingInstanceId must never appear on an Instance input."""
    step = _instance_step()
    step["newState"]["inputs"] = {"existingInstanceId": "100200300"}
    findings = guard.check_preview({"steps": [step]}).findings
    assert any("existingInstanceId" in finding for finding in findings)
    assert any("committed importId" in finding for finding in findings)


@pytest.mark.parametrize(
    "key", ["existinginstanceid", "Existing_Instance_Id", "EXISTINGINSTANCEID"]
)
def test_check_preview_refuses_existing_instance_id_case_insensitively(
    key: str,
) -> None:
    """The key is matched loosely: any case, any separator."""
    step = _instance_step()
    step["newState"]["inputs"] = {key: "100200300"}
    assert not guard.check_preview({"steps": [step]}).ok


def test_check_preview_allows_empty_existing_instance_id() -> None:
    """A present but empty/None value is not a live adoption attempt."""
    step = _instance_step()
    step["newState"]["inputs"] = {"existingInstanceId": ""}
    assert guard.check_preview({"steps": [step]}).ok
    step["newState"]["inputs"] = {"existingInstanceId": None}
    assert guard.check_preview({"steps": [step]}).ok


def test_check_preview_refuses_existing_instance_id_changed_property() -> None:
    """A changed existingInstanceId property (even snake_case) is refused."""
    step = _instance_step(op="update", diffReasons=["existing_instance_id"])
    findings = guard.check_preview({"steps": [step]}).findings
    assert any("existingInstanceId" in finding for finding in findings)
    step = _instance_step(op="update", diffReasons=["existingInstanceId"])
    findings = guard.check_preview({"steps": [step]}).findings
    assert any("existingInstanceId" in finding for finding in findings)


def test_check_preview_existing_instance_id_never_applies_to_firewalls() -> None:
    """The check is Instance-only; a firewall input with the key is untouched."""
    step = _firewall_step()
    step["newState"]["inputs"] = {"existingInstanceId": "1"}
    assert guard.check_preview({"steps": [step]}).ok


# ----------------------------------------------------------------------- product


def test_check_product_matches_and_mismatches() -> None:
    """A mismatch fails with the silent-ignore explanation."""
    assert guard.check_product("V91", "V91").ok
    finding = guard.check_product("V92", "V91", "123").findings[0]
    assert "for instance 123" in finding
    assert "silently ignores product_id changes" in finding
    assert "for instance" not in guard.check_product("V92", "V91").findings[0]


def test_desired_product_id_accepts_both_spellings() -> None:
    """productId and product_id are accepted."""
    assert guard.desired_product_id({"productId": "V91"}) == "V91"
    assert guard.desired_product_id({"product_id": "V92"}) == "V92"


@pytest.mark.parametrize("document", [[], {}, {"productId": ""}, {"productId": 1}])
def test_desired_product_id_rejects_bad_input(document: object) -> None:
    """The desired input needs a non-empty string productId."""
    with pytest.raises(guard.GuardInputError):
        guard.desired_product_id(document)


def test_live_product_id_reads_single_or_selected_instance() -> None:
    """A bare record or a data list filtered by instance id is accepted."""
    assert guard.live_product_id({"instanceId": 1, "productId": "V91"}) == "V91"
    listing = {
        "data": [
            {"instanceId": 1, "productId": "V91"},
            {"instanceId": 2, "productId": "V92"},
            "junk",
        ]
    }
    assert guard.live_product_id(listing, "2") == "V92"


@pytest.mark.parametrize(
    ("document", "instance_id"),
    [
        ([], None),
        ({"data": "x"}, None),
        ({"data": [{"productId": "a"}, {"productId": "b"}]}, None),
        ({"data": [{"instanceId": 1, "productId": "a"}]}, "9"),
        ({"data": [{"instanceId": 1}]}, None),
        ({"data": [{"instanceId": 1, "productId": ""}]}, None),
    ],
)
def test_live_product_id_rejects_bad_input(
    document: object, instance_id: str | None
) -> None:
    """Ambiguous, missing or malformed live data raises."""
    with pytest.raises(guard.GuardInputError):
        guard.live_product_id(document, instance_id)


# ------------------------------------------------------------------ stack config


def test_parse_stack_config_reads_nodes_and_values() -> None:
    """A valid stack file yields typed nodes, product, region and sources."""
    nodes = [
        {"name": "main-1", "importId": 100200300, "displayName": "vmi-bench"},
        {"name": "main-2", "importId": "REPLACE_WITH_BENCHMARK_INSTANCE_ID"},
        {"name": "main-3"},
    ]
    config = _config("main", nodes)
    assert config.stack == "main"
    assert config.product_id == "V91"
    assert config.region == "EU"
    assert config.firewall_attach is False
    assert not config.legacy_source_key
    first, second, third = config.nodes
    assert (first.import_id, first.display_name, first.imports) == (
        "100200300",
        "vmi-bench",
        True,
    )
    assert second.import_unset and not second.imports
    assert not third.import_unset and not third.imports


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("- a list\n", "no config mapping"),
        ("config: 1\n", "no config mapping"),
        ("config: [unclosed\n", "not valid YAML"),
        (_stack_yaml([]), "non-empty contabo-clusters:nodes"),
        (_stack_yaml("x"), "non-empty contabo-clusters:nodes"),
        (_stack_yaml(["x"]), "must be a mapping"),
        (_stack_yaml([{"name": "a", "size": 1}]), "unsupported keys"),
        (_stack_yaml([{"name": "A_1"}]), "name must match"),
        (_stack_yaml([{"name": 3}]), "name must match"),
        (_stack_yaml([{"name": "a"}, {"name": "a"}]), "duplicate node names"),
        (_stack_yaml([{"name": "a", "importId": "abc"}]), "importId must be"),
        (_stack_yaml([{"name": "a", "importId": True}]), "importId must be"),
        (_stack_yaml([{"name": "a", "importId": 1.5}]), "importId must be"),
        (_stack_yaml([{"name": "a", "displayName": " "}]), "displayName"),
        (_stack_yaml([{"name": "a", "displayName": 1}]), "displayName"),
        (_stack_yaml([{"name": "a"}], product=""), "productId"),
        (_stack_yaml([{"name": "a"}], region=""), "region"),
    ],
)
def test_parse_stack_config_rejects_malformed_config(text: str, fragment: str) -> None:
    """Malformed stack files raise input errors that name the problem."""
    with pytest.raises(guard.GuardInputError, match=fragment):
        guard.parse_stack_config(text, "main")


@pytest.mark.parametrize(
    "secure",
    [
        {"contabo-clusters:token": {"secure": "v1:AAAA"}},
        {"contabo-clusters:list": [{"nested": {"secure": "v1:AAAA"}}]},
    ],
)
def test_parse_stack_config_refuses_secure_values(secure: dict[str, Any]) -> None:
    """Committed stack config must not carry encrypted secure values."""
    document = json.loads(_stack_yaml([{"name": "a"}]))
    document["config"].update(secure)
    with pytest.raises(guard.GuardInputError, match="secure value"):
        guard.parse_stack_config(json.dumps(document), "main")


def test_stack_name_and_load(tmp_path: Path) -> None:
    """Stack names come from Pulumi.<stack>.yaml; other names are refused."""
    path = tmp_path / "Pulumi.rehearsal.yaml"
    path.write_text(_stack_yaml([{"name": "rehearsal-1"}]), encoding="utf-8")
    assert guard.stack_name(path) == "rehearsal"
    assert guard.load_stack_config(path).nodes[0].name == "rehearsal-1"
    with pytest.raises(guard.GuardInputError, match="Pulumi.<stack>.yaml"):
        guard.stack_name(tmp_path / "Pulumi.yaml")


# Provider schema names pinned from the generated SDK (pulumi_contabo
# _inputs.py: FirewallRuleArgsDict.inbounds; FirewallRuleInboundArgsDict
# .protocol/.dest_ports/.src_cidrs/.action/.status; FirewallRuleInboundSrcCidrArgsDict
# .ipv4s/.ipv6s). The singular spellings are ignored silently by the bridge.
SDK_SHAPE = {
    "rules": [
        {
            "inbounds": [
                {
                    "protocol": "udp",
                    "dest_ports": ["51820"],
                    "src_cidrs": [{"ipv4s": ["8.8.8.8/32"]}],
                    "action": "accept",
                    "status": "active",
                }
            ]
        }
    ]
}


def test_program_rules_use_the_provider_schema_names() -> None:
    """The emitted rules equal the SDK-named shape and pass the guard."""
    emitted = _cluster_network().firewall_rules(["8.8.8.8", "1.1.1.1"])
    assert (
        emitted[0]["inbounds"][0].keys() == SDK_SHAPE["rules"][0]["inbounds"][0].keys()
    )
    assert emitted[0].keys() == SDK_SHAPE["rules"][0].keys()
    assert emitted[0]["inbounds"][0]["src_cidrs"][0].keys() == {"ipv4s"}
    assert guard.check_firewall(SDK_SHAPE).ok
    camel = json.loads(
        json.dumps(SDK_SHAPE)
        .replace("dest_ports", "destPorts")
        .replace("src_cidrs", "srcCidrs")
    )
    assert guard.check_firewall(camel).ok


@pytest.mark.parametrize(
    "spec",
    [
        {"rules": [{"inbound": [_rule()]}]},
        {
            "rules": [
                {
                    "inbounds": [
                        _rule(src_cidr=[{"ipv4s": ["8.8.8.8/32"]}], src_cidrs=None)
                    ]
                }
            ]
        },
        {
            "rules": [
                {
                    "inbounds": [
                        _rule(srcCidr=[{"ipv4s": ["8.8.8.8/32"]}], src_cidrs=None)
                    ]
                }
            ]
        },
        {"rules": [{"inbounds": [_rule(src_cidrs=[{"ipv4": ["8.8.8.8/32"]}])]}]},
        {"rules": [{"inbounds": [_rule(src_cidrs=[{"ipv6": ["::1/128"]}])]}]},
    ],
)
def test_check_firewall_refuses_singular_keys_the_provider_ignores(
    spec: dict[str, Any],
) -> None:
    """A rule written with singular keys is silently dropped; it never passes."""
    findings = guard.check_firewall(spec).findings
    assert findings
    assert any("ignores silently" in finding for finding in findings)


@pytest.mark.parametrize("attach", [None, True, False, "true", "false"])
def test_stack_firewall_check_accepts_absent_or_boolean_attach(
    attach: object,
) -> None:
    """firewallAttach may be absent, a boolean or the strings pulumi parses."""
    config = _config("main", MAIN_NODES, attach=attach)
    assert guard.check_stack_firewall(config).ok


@pytest.mark.parametrize("attach", ["False", "TRUE", " true", 0, 1, [], "yes", ""])
def test_stack_firewall_check_rejects_a_non_boolean_attach(attach: object) -> None:
    """Negative: a string or number is not a boolean."""
    findings = guard.check_stack_firewall(
        _config("main", MAIN_NODES, attach=attach)
    ).findings
    assert len(findings) == 1
    assert "must be a boolean" in findings[0]


def test_stack_firewall_check_refuses_the_legacy_source_key() -> None:
    """The retired firewallSourceIpv4 key is a finding, whatever its value."""
    legacy = {"contabo-clusters:firewallSourceIpv4": ["8.8.8.8/32"]}
    findings = guard.check_stack_firewall(
        _config("main", MAIN_NODES, **legacy)
    ).findings
    assert len(findings) == 1
    assert "firewallSourceIpv4" in findings[0]


# -------------------------------------------------------------------- node cap


def test_check_nodes_accepts_three_main_and_one_rehearsal() -> None:
    """The approved shape passes."""
    configs = [_config("main", MAIN_NODES), _config("rehearsal", [{"name": "r-1"}])]
    assert guard.check_nodes(configs).ok


def test_check_nodes_rejects_more_than_four_in_total() -> None:
    """Negative: five nodes across both stacks exceed the cap of four."""
    configs = [
        _config("main", MAIN_NODES),
        _config("rehearsal", [{"name": "r-1"}, {"name": "r-2"}]),
    ]
    findings = guard.check_nodes(configs).findings
    assert "stack rehearsal declares 2 nodes; at most 1 are approved" in findings
    assert any("declare 5 nodes; at most 4" in item for item in findings)


def test_check_nodes_rejects_per_stack_overflow() -> None:
    """Negative: four main nodes exceed the main stack's limit of three."""
    nodes = [*MAIN_NODES, {"name": "main-4"}]
    configs = [_config("main", nodes), _config("rehearsal", [{"name": "r-1"}])]
    findings = guard.check_nodes(configs).findings
    assert findings[0] == "stack main declares 4 nodes; at most 3 are approved"
    assert any("declare 5 nodes" in item for item in findings)


def test_check_nodes_requires_each_committed_stack_once() -> None:
    """Negative: a missing, repeated or unknown stack file is a finding."""
    main = _config("main", MAIN_NODES)
    findings = guard.check_nodes([main, main]).findings
    assert "stack main must be given exactly once" in findings
    assert "stack rehearsal must be given exactly once" in findings
    other = _config("staging", [{"name": "s-1"}])
    findings = guard.check_nodes([main, other]).findings
    assert "stack staging is not a committed stack" in findings


def test_check_nodes_rejects_one_server_imported_twice() -> None:
    """Negative: two nodes adopting the same instance id are refused."""
    rehearsal = _config("rehearsal", [{"name": "r-1", "importId": "100200300"}])
    findings = guard.check_nodes([_config("main", MAIN_NODES), rehearsal]).findings
    assert findings == (
        "rehearsal/r-1 imports instance 100200300 already imported by main/main-1",
    )


def test_committed_stack_files_respect_the_node_cap() -> None:
    """FR-1: the committed stack files declare at most four nodes in total."""
    configs = stack.load_stack_configs(ROOT)
    assert [len(config.nodes) for config in configs.values()] == [3, 1]
    assert guard.check_nodes(list(configs.values())).ok
    for config in configs.values():
        assert guard.check_stack_firewall(config).ok
    # Issue 792: both stacks attach; main only after its joins (RI019).
    assert configs["main"].firewall_attach is True
    assert configs["rehearsal"].firewall_attach is True


# ---------------------------------------------------------------- placeholders


def test_unset_import_fires_only_for_up() -> None:
    """Negative: the import placeholder blocks up, never a preview."""
    nodes = [{"name": "main-1", "importId": "REPLACE_WITH_BENCHMARK_INSTANCE_ID"}]
    config = _config("main", nodes)
    assert guard.check_unset_import(config, "preview").ok
    findings = guard.check_unset_import(config, "up").findings
    assert findings == (
        "stack main node main-1 importId is still "
        "REPLACE_WITH_BENCHMARK_INSTANCE_ID; set the instance id found by discover",
    )
    assert guard.check_unset_import(_config("main", MAIN_NODES), "up").ok


def test_unset_product_fires_only_for_up() -> None:
    """Negative: the product placeholder blocks up, never a preview."""
    config = _config("main", MAIN_NODES, product="REPLACE_WITH_PRODUCT")
    assert guard.check_unset_product(config, "preview").ok
    assert "productId is still" in guard.check_unset_product(config, "up").findings[0]
    assert guard.check_unset_product(_config("main", MAIN_NODES), "up").ok


def test_committed_stacks_refuse_up_until_import_is_set() -> None:
    """The committed main and rehearsal stacks' named import node is either
    still the initial ``REPLACE_WITH_`` placeholder (``up`` refused) or has
    since been set to the real numeric id found by ``discover`` (``up``
    accepted); both are valid states of the committed files, so the guard
    result is asserted against whichever one is actually committed, not a
    hardcoded placeholder string.
    """
    configs = stack.load_stack_configs(ROOT)
    for stack_name, node_name in (("main", "main-1"), ("rehearsal", "rehearsal-1")):
        config = configs[stack_name]
        node = next(node for node in config.nodes if node.name == node_name)
        assert guard.check_unset_import(config, "preview").ok
        result = guard.check_unset_import(config, "up")
        if guard.is_placeholder(node.import_id):
            assert not result.ok
        else:
            assert node.import_id.isdigit()
            assert result.ok


# ----------------------------------------------------------------------- preview


def test_check_preview_passes_for_protected_resources() -> None:
    """Guarded instance and firewall steps pass; reads are skipped."""
    other = {"op": "delete", "oldState": {"type": "pulumi:pulumi:Stack"}}
    steps = [_instance_step(), _firewall_step(), other, {"op": "read"}]
    assert guard.check_preview({"steps": steps}).ok


DESTRUCTIVE = sorted(guard.DESTRUCTIVE_OPS)


@pytest.mark.parametrize("op", DESTRUCTIVE)
@pytest.mark.parametrize("factory", [_instance_step, _firewall_step])
def test_check_preview_refuses_destructive_ops(op: str, factory: Any) -> None:
    """Negative: delete, replace and their variants are refused, no override."""
    findings = guard.check_preview({"steps": [factory(op=op)]}).findings
    assert len(findings) == 1
    assert f"plans {op}; deleting, replacing or forgetting" in findings[0]


def test_check_preview_uses_old_state_for_deletes() -> None:
    """A delete step without newState is still identified and refused."""
    step = {"op": "delete", "oldState": {"type": INSTANCE_TYPE, "urn": "urn:old"}}
    findings = guard.check_preview({"steps": [step]}).findings
    assert findings == (
        "urn:old plans delete; deleting, replacing or forgetting a Contabo "
        "Instance is refused (destroy can return HTTP 422 and a cancellation "
        "cannot be undone)",
    )


@pytest.mark.parametrize("prop", FOUR)
@pytest.mark.parametrize("key", ["diffReasons", "replaceReasons", "diffs"])
def test_check_preview_refuses_reinstall_properties_on_update(
    prop: str, key: str
) -> None:
    """Negative (S2a): every reinstall property is refused on a plain update."""
    step = _instance_step(op="update")
    step[key] = [prop]
    findings = guard.check_preview({"steps": [step]}).findings
    assert findings == (
        f"{INSTANCE_URN} update changes {prop}; Contabo reinstalls the server "
        "and wipes its disk",
    )


def test_check_preview_refuses_non_allowlisted_instance_update() -> None:
    """M1: an Instance update changing defaultUser is refused."""
    step = _instance_step(op="update", diffReasons=["defaultUser"])
    findings = guard.check_preview({"steps": [step]}).findings
    assert findings == (
        f"{INSTANCE_URN} update changes defaultUser; only ['displayName'] "
        "may be updated",
    )


def test_check_preview_refuses_instance_update_with_empty_diff() -> None:
    """Fix 4: an Instance update with no changed property is refused.

    An empty changed-property set cannot prove the update only touches
    displayName, so it must not pass the allow-list vacuously.
    """
    step = _instance_step(op="update")
    findings = guard.check_preview({"steps": [step]}).findings
    assert findings == (
        f"{INSTANCE_URN} update reports no changed properties; an empty diff "
        "cannot prove the update only touches ['displayName']",
    )
    firewall = _firewall_step(op="update")
    assert guard.check_preview({"steps": [firewall]}).ok


def test_check_preview_allows_display_name_update() -> None:
    """M1: a displayName-only Instance update passes the allow-list."""
    step = _instance_step(op="update", diffReasons=["displayName"])
    assert guard.check_preview({"steps": [step]}).ok


def test_check_preview_update_allow_list_does_not_duplicate_reinstall_finding() -> None:
    """M1 and FR-3 together: a reinstall-property update reports once, not twice."""
    step = _instance_step(op="update", diffReasons=["userData"])
    findings = guard.check_preview({"steps": [step]}).findings
    assert findings == (
        f"{INSTANCE_URN} update changes userData; Contabo reinstalls the "
        "server and wipes its disk",
    )


def test_check_preview_reads_detailed_diff_and_snake_case() -> None:
    """Nested and snake_case paths map to their top-level property."""
    step = _instance_step(
        op="update",
        urn=None,
        diffReasons=["user_data", "unrelated"],
        replaceReasons="not-a-list",
        detailedDiff={"sshKeys[0]": {}, "root_password.value": {}},
    )
    step["newState"]["urn"] = "urn:state"
    findings = guard.check_preview({"steps": [step]}).findings
    assert findings == (
        "urn:state update changes userData, rootPassword, sshKeys; Contabo "
        "reinstalls the server and wipes its disk",
        "urn:state update changes unrelated; only ['displayName'] may be updated",
    )


@pytest.mark.parametrize("option", ["protect", "retainOnDelete"])
@pytest.mark.parametrize("factory", [_instance_step, _firewall_step])
def test_check_preview_requires_protect_and_retain(option: str, factory: Any) -> None:
    """Negative: a protected type without protect or retainOnDelete fails."""
    step = factory()
    step["newState"][option] = False
    findings = guard.check_preview({"steps": [step]}).findings
    assert findings == (f"{step['urn']} lacks {option}=True",)


@pytest.mark.parametrize(
    "ignored",
    [
        None,
        "userData",
        ["userData", "imageId"],
        [*IGNORED, "displayName"],
        list(FOUR),
        ["userData[0]", "imageId", "rootPassword", "sshKeys"],
        ["user_data", "imageId", "rootPassword", "sshKeys"],
    ],
)
def test_check_preview_requires_exact_ignore_changes(ignored: object) -> None:
    """Negative: ignoreChanges must be exactly the four reinstall names and region."""
    step = _instance_step()
    step["newState"]["ignoreChanges"] = ignored
    findings = guard.check_preview({"steps": [step]}).findings
    assert len(findings) == 1
    assert "ignoreChanges is" in findings[0]
    assert "it must be exactly" in findings[0]


def test_check_preview_accepts_ignore_changes_in_any_order() -> None:
    """Order does not matter for the exact comparison."""
    step = _instance_step()
    step["newState"]["ignoreChanges"] = list(reversed(IGNORED))
    assert guard.check_preview({"steps": [step]}).ok


def test_check_preview_requires_new_state_for_kept_resources() -> None:
    """Negative: options cannot be verified without newState."""
    step = {"op": "read", "urn": "urn:r", "oldState": {"type": FIREWALL_TYPE}}
    findings = guard.check_preview({"steps": [step]}).findings
    assert findings == (
        "urn:r has no newState; its resource options cannot be verified",
    )


def test_check_preview_reports_unknown_urn() -> None:
    """A step without any urn is reported with a placeholder."""
    step = _instance_step(op="replace", urn=None)
    findings = guard.check_preview({"steps": [step]}).findings
    assert findings[0].startswith("<unknown urn> plans replace")


@pytest.mark.parametrize("document", [[], {}, {"steps": {}}])
def test_check_preview_rejects_non_preview_input(document: object) -> None:
    """The preview guard needs pulumi preview --json output."""
    with pytest.raises(guard.GuardInputError):
        guard.check_preview(document)


def test_changed_properties_ignores_non_mapping_detailed_diff() -> None:
    """detailedDiff that is not an object contributes nothing."""
    assert guard.changed_properties({"detailedDiff": ["imageId"]}) == set()


# ------------------------------------------------------------------- create cap


def test_check_creates_allows_declared_creates_and_imports() -> None:
    """Creates for non-imported nodes and an import for the imported node pass."""
    steps = [
        _instance_step("main-1", op="import"),
        _instance_step("main-2", op="create"),
        _instance_step("main-3", op="create"),
        _firewall_step(op="create"),
    ]
    assert guard.check_creates({"steps": steps}, _config("main", MAIN_NODES)).ok


def test_check_creates_refuses_create_in_place_of_import() -> None:
    """Negative (FR-4): ordering a server for a node that imports is refused."""
    steps = [_instance_step("main-1", op="create")]
    findings = guard.check_creates({"steps": steps}, _config("main", MAIN_NODES))
    assert findings.findings == (
        f"{INSTANCE_URN} would order a new server instead of importing "
        "instance 100200300",
    )


def test_check_creates_caps_creates_at_declared_nodes() -> None:
    """Negative: more creates than declared non-imported nodes are refused."""
    steps = [
        _instance_step("main-2", op="create"),
        _instance_step("main-3", op="create"),
        _instance_step("main-9", op="create"),
    ]
    findings = guard.check_creates({"steps": steps}, _config("main", MAIN_NODES))
    assert findings.findings == (
        f"{URN_PREFIX}{INSTANCE_TYPE}::main-9 is not a declared node of stack main",
        "the preview creates 3 instances but stack main may create at most 2 "
        "(declared nodes without an import, capped at 2)",
    )


def test_check_creates_counts_placeholder_imports_as_creates() -> None:
    """A placeholder import is not an import: its preview create is allowed."""
    nodes = [{"name": "main-1", "importId": "REPLACE_WITH_BENCHMARK_INSTANCE_ID"}]
    steps = [_instance_step("main-1", op="create")]
    assert guard.check_creates({"steps": steps}, _config("main", nodes)).ok


def test_check_creates_refuses_any_create_for_rehearsal() -> None:
    """H1: the rehearsal stack has a fixed create cap of zero."""
    config = _config("rehearsal", [{"name": "rehearsal-1"}])
    steps = [_instance_step("rehearsal-1", op="create")]
    findings = guard.check_creates({"steps": steps}, config)
    assert findings.findings == (
        "the preview creates 1 instances but stack rehearsal may create at "
        "most 0 (declared nodes without an import, capped at 0)",
    )


# --------------------------------------------------------------------------- CLI


def _write(tmp_path: Path, name: str, content: object) -> Path:
    """Write a text or JSON fixture and return its path."""
    path = tmp_path / name
    text = content if isinstance(content, str) else json.dumps(content)
    path.write_text(text, encoding="utf-8")
    return path


def test_main_pin_ok_and_findings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """pin exits 0 when signed and 1 with findings."""
    pulumi_yaml = _write(tmp_path, "Pulumi.yaml", PULUMI_YAML)
    record = _write(tmp_path, "record.md", _record())
    argv = ["pin", "--pulumi-yaml", str(pulumi_yaml), "--record", str(record)]
    assert guard.main(argv) == guard.EXIT_OK
    assert json.loads(capsys.readouterr().out)[0]["ok"] is True
    record.write_text(_record(version="0.1.43"), encoding="utf-8")
    assert guard.main(argv) == guard.EXIT_FINDINGS


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("# comment\n\npulumi==3.223.0\npulumi-cloudflare==6.15.0\n", True),
        ("pulumi>=3.223.0\n", False),
        ("pulumi==3.*\n", False),
        ("pulumi\n", False),
        ("-r other.txt\n", False),
        ("pulumi==3.223.0 ; python_version > '3'\n", False),
        ("", False),
    ],
)
def test_main_pin_requires_exact_python_requirements(
    tmp_path: Path, text: str, ok: bool
) -> None:
    """S1.1: every provider package of the project is an exact pin."""
    argv = ["pin", "--pulumi-yaml", str(_write(tmp_path, "Pulumi.yaml", PULUMI_YAML))]
    argv += ["--record", str(_write(tmp_path, "record.md", _record()))]
    argv += ["--requirements", str(_write(tmp_path, "requirements.txt", text))]
    assert guard.main(argv) == (guard.EXIT_OK if ok else guard.EXIT_FINDINGS)


def test_committed_python_requirements_are_exact_pins() -> None:
    """The committed file passes the check that the apply runs."""
    path = Path(__file__).resolve().parents[2] / "pulumi/clusters/requirements.txt"
    assert guard.check_requirements(path.read_text("utf-8")).ok


def test_main_pin_distinguishes_syntax_errors_from_findings(tmp_path: Path) -> None:
    """A YAML syntax error and an unreadable file exit 3; a bad pin exits 1."""
    record = _write(tmp_path, "record.md", _record())
    broken_yaml = _write(tmp_path, "Pulumi.yaml", "packages: [\n")
    argv = ["pin", "--pulumi-yaml", str(broken_yaml), "--record", str(record)]
    assert guard.main(argv) == guard.EXIT_INPUT
    bad_pin_yaml = _write(tmp_path, "Pulumi.bad.yaml", "name: x\n")
    argv = ["pin", "--pulumi-yaml", str(bad_pin_yaml), "--record", str(record)]
    assert guard.main(argv) == guard.EXIT_FINDINGS
    missing = tmp_path / "missing.yaml"
    argv = ["pin", "--pulumi-yaml", str(missing), "--record", str(record)]
    assert guard.main(argv) == guard.EXIT_INPUT


def test_main_sign_writes_record(tmp_path: Path) -> None:
    """sign rewrites the record so that pin then passes."""
    pulumi_yaml = _write(tmp_path, "Pulumi.yaml", PULUMI_YAML)
    unsigned = f"---\nprovider_version:\nreviewed_by:\nreviewed_on:\n---\n{BODY}"
    record = _write(tmp_path, "record.md", unsigned)
    files = ["--pulumi-yaml", str(pulumi_yaml), "--record", str(record)]
    review = ["--reviewed-by", "Kravalg", "--reviewed-on", "2026-12-18"]
    assert guard.main(["sign", *files, *review]) == guard.EXIT_OK
    assert guard.main(["pin", *files]) == guard.EXIT_OK
    signed = record.read_text(encoding="utf-8")
    assert f'content_sha256: "{guard.content_sha256("0.1.44", BODY)}"' in signed
    pulumi_yaml.write_text(PULUMI_YAML.replace("0.1.44", "0.1.45"), encoding="utf-8")
    assert guard.main(["pin", *files]) == guard.EXIT_FINDINGS


def test_main_firewall_and_product(tmp_path: Path) -> None:
    """The firewall and product commands map findings to exit code 1."""
    firewall = _write(tmp_path, "fw.json", _firewall(_rule(src_cidrs=[{"ipv4s": []}])))
    assert guard.main(["firewall", "--input", str(firewall)]) == guard.EXIT_FINDINGS
    open_fw = _write(
        tmp_path,
        "open.json",
        _firewall(_rule(srcCidrs=[{"ipv4s": ["0/0"]}], src_cidrs=None)),
    )
    assert guard.main(["firewall", "--input", str(open_fw)]) == guard.EXIT_FINDINGS
    config = _write(tmp_path, "Pulumi.main.yaml", _stack_yaml(MAIN_NODES))
    assert guard.main(["firewall", "--stack-config", str(config)]) == guard.EXIT_OK
    empty = _write(tmp_path, "Pulumi.x.yaml", _stack_yaml(MAIN_NODES, attach="no"))
    assert guard.main(["firewall", "--stack-config", str(empty)]) == (
        guard.EXIT_FINDINGS
    )
    desired = _write(tmp_path, "desired.json", {"productId": "V92"})
    live = _write(
        tmp_path, "live.json", {"data": [{"instanceId": 7, "productId": "V91"}]}
    )
    product = ["product", "--desired", str(desired), "--live", str(live)]
    assert guard.main(product) == guard.EXIT_FINDINGS
    assert guard.main([*product, "--instance-id", "7"]) == guard.EXIT_FINDINGS


def test_main_preview_nodes_and_unset(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """preview, nodes and unset run every result and exit 1 on any finding."""
    main = _write(tmp_path, "Pulumi.main.yaml", _stack_yaml(MAIN_NODES))
    rehearsal = _write(
        tmp_path, "Pulumi.rehearsal.yaml", _stack_yaml([{"name": "r-1"}])
    )
    good = _write(tmp_path, "good.json", {"steps": [_instance_step(op="import")]})
    argv = ["preview", "--input", str(good), "--stack-config", str(main)]
    assert guard.main(argv) == guard.EXIT_OK
    checks = [item["check"] for item in json.loads(capsys.readouterr().out)]
    assert checks == [
        "preview",
        "creates",
        "firewall-steps",
        "edge-tls",
        "zero-trust",
        "r2-account",
    ]
    bad = _write(tmp_path, "bad.json", {"steps": [_instance_step(op="delete")]})
    argv = ["preview", "--input", str(bad), "--stack-config", str(main)]
    assert guard.main(argv) == guard.EXIT_FINDINGS
    nodes = ["nodes", "--stack-config", str(main), "--stack-config", str(rehearsal)]
    assert guard.main(nodes) == guard.EXIT_OK
    assert guard.main(["nodes", "--stack-config", str(main)]) == guard.EXIT_FINDINGS
    unset = ["unset", "--stack-config", str(main), "--operation"]
    assert guard.main([*unset, "up"]) == guard.EXIT_OK
    placeholder = _write(
        tmp_path,
        "Pulumi.p.yaml",
        _stack_yaml([{"name": "a", "importId": "REPLACE_WITH_X"}]),
    )
    unset = ["unset", "--stack-config", str(placeholder), "--operation"]
    assert guard.main([*unset, "preview"]) == guard.EXIT_OK
    assert guard.main([*unset, "up"]) == guard.EXIT_FINDINGS


def test_guard_has_no_override_flag(tmp_path: Path) -> None:
    """S2a: the removed manual-cancel acknowledgement is rejected by argparse."""
    flag = "--ack-" + "manual-cancel"
    preview = _write(tmp_path, "p.json", {"steps": []})
    config = _write(tmp_path, "Pulumi.main.yaml", _stack_yaml(MAIN_NODES))
    argv = ["preview", "--input", str(preview), "--stack-config", str(config), flag]
    with pytest.raises(SystemExit) as raised:
        guard.main(argv)
    assert raised.value.code == 2
    for path in (ROOT / "scripts").glob("contabo_*.py"):
        text = path.read_text(encoding="utf-8")
        assert "ack_" + "manual_cancel" not in text
        assert flag not in text


def test_firewall_command_has_no_allow_open_override(tmp_path: Path) -> None:
    """L1: --allow-open-cidr is removed entirely, so no override exists."""
    open_fw = _write(
        tmp_path, "open.json", _firewall({"src_cidrs": {"ipv4s": ["0.0.0.0/0"]}})
    )
    argv = ["firewall", "--input", str(open_fw), "--allow-open-cidr"]
    with pytest.raises(SystemExit) as raised:
        guard.main(argv)
    assert raised.value.code == 2
    for path in (ROOT / "scripts").glob("contabo_*.py"):
        text = path.read_text(encoding="utf-8")
        assert "allow_open" not in text
        assert "allow-open-cidr" not in text


def test_main_input_errors_exit_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Missing, non-UTF-8 and non-JSON inputs exit 3 without a traceback."""
    config = _write(tmp_path, "Pulumi.main.yaml", _stack_yaml(MAIN_NODES))
    missing = tmp_path / "missing.json"
    preview = ["preview", "--stack-config", str(config), "--input"]
    assert guard.main([*preview, str(missing)]) == guard.EXIT_INPUT
    binary = tmp_path / "binary.json"
    binary.write_bytes(b"\xff\xfe")
    assert guard.main([*preview, str(binary)]) == guard.EXIT_INPUT
    broken = _write(tmp_path, "broken.json", "{")
    assert guard.main(["firewall", "--input", str(broken)]) == guard.EXIT_INPUT
    assert "contabo guard input error" in capsys.readouterr().err


def test_repository_pin_and_record_are_signable(tmp_path: Path) -> None:
    """A copy of the record signs for the current pin and pin accepts it."""
    pulumi_yaml = stack.project_dir(ROOT) / "Pulumi.yaml"
    record = ROOT / stack.RECORD_PATH
    pinned = guard.read_pinned_version(pulumi_yaml.read_text(encoding="utf-8"))
    copy = _write(tmp_path, "record.md", record.read_text(encoding="utf-8"))
    files = ["--pulumi-yaml", str(pulumi_yaml), "--record", str(copy)]
    review = ["--reviewed-by", "unit-test", "--reviewed-on", "2000-01-01"]
    assert guard.main(["sign", *files, *review]) == guard.EXIT_OK
    assert guard.main(["pin", *files]) == guard.EXIT_OK
    _front, values, _body = guard.split_record(copy.read_text(encoding="utf-8"))
    assert values["provider_version"] == pinned


@pytest.mark.parametrize(
    "front",
    [
        "provider_version: 0.1.44\nreviewed_by: |-\n  someone\nreviewed_on: ''\n",
        "provider_version: 0.1.44\nreviewed_by: >\n  someone\n",
        "reviewed_by: some\n  one\nprovider_version: 0.1.44\n",
        "provider_version: 0.1.44\ncontent_sha256:\n  nested: abc\n",
    ],
)
def test_sign_refuses_block_and_multiline_values(
    tmp_path: Path, front: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Block scalars and multi-line signed values exit 3 and leave the file."""
    pulumi_yaml = _write(tmp_path, "Pulumi.yaml", PULUMI_YAML)
    original = f"---\n{front}---\n{BODY}"
    record = _write(tmp_path, "record.md", original)
    files = ["--pulumi-yaml", str(pulumi_yaml), "--record", str(record)]
    review = ["--reviewed-by", "Kravalg", "--reviewed-on", "2026-12-18"]
    assert guard.main(["sign", *files, *review]) == guard.EXIT_INPUT
    assert "single-line scalars" in capsys.readouterr().err
    assert record.read_text(encoding="utf-8") == original
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "Pulumi.yaml",
        "record.md",
    ]


def test_sign_refuses_duplicate_signed_keys() -> None:
    """A duplicate signed key would keep a stale value, so sign refuses."""
    text = f"---\nreviewed_by: a\nreviewed_by: b\n---\n{BODY}"
    with pytest.raises(guard.GuardInputError, match="duplicate"):
        guard.sign_record(text, "0.1.44", "Kravalg", "2026-12-18")


def test_sign_write_failure_keeps_the_record(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An OSError while replacing the record exits 3; the original stays."""
    pulumi_yaml = _write(tmp_path, "Pulumi.yaml", PULUMI_YAML)
    original = f"---\nprovider_version:\nreviewed_by:\nreviewed_on:\n---\n{BODY}"
    record = _write(tmp_path, "record.md", original)

    def failing_replace(_source: object, _target: object) -> None:
        """Fail like a read-only directory or a full disk."""
        raise OSError("read-only file system")

    monkeypatch.setattr(guard.os, "replace", failing_replace)
    files = ["--pulumi-yaml", str(pulumi_yaml), "--record", str(record)]
    review = ["--reviewed-by", "Kravalg", "--reviewed-on", "2026-12-18"]
    assert guard.main(["sign", *files, *review]) == guard.EXIT_INPUT
    assert "left unchanged" in capsys.readouterr().err
    assert record.read_text(encoding="utf-8") == original
    assert not (tmp_path / "record.md.sign.tmp").exists()


def test_repository_pin_matches_committed_record() -> None:
    """FR-2: the committed pin equals the record version; a bump is caught.

    The parsed pin is compared with the version the signed record carries,
    not a literal version string, so this stays correct across a future
    re-pin. The full ``check_pin`` must pass only once the record is signed
    (non-empty ``content_sha256``), so the unsigned pre-review record stays
    green here. The bumped case is built by mutating the parsed
    ``Pulumi.yaml`` document and re-dumping it, so it stays correct whichever
    pin style (quoted scalar, inline list) the committed file happens to use.
    """
    pulumi_text = (stack.project_dir(ROOT) / "Pulumi.yaml").read_text(encoding="utf-8")
    record_text = (ROOT / stack.RECORD_PATH).read_text(encoding="utf-8")
    _front_text, front, _body = guard.split_record(record_text)
    pinned = guard.read_pinned_version(pulumi_text)
    assert front["provider_version"] == pinned
    result = guard.check_pin(pulumi_text, record_text)
    if front["content_sha256"]:
        assert result.ok, result.findings
    document = yaml.safe_load(pulumi_text)
    document["packages"]["contabo"]["parameters"][1] = "9.9.9"
    bumped = yaml.safe_dump(document)
    assert guard.read_pinned_version(bumped) == "9.9.9"
    bumped_result = guard.check_pin(bumped, record_text)
    assert not bumped_result.ok
    assert any("9.9.9" in finding for finding in bumped_result.findings)


@pytest.mark.parametrize(
    "parameters_yaml",
    [
        "parameters:\n      - contabo/contabo\n      - '1.2.3'\n",
        'parameters:\n      - contabo/contabo\n      - "1.2.3"\n',
        "parameters: [contabo/contabo, 1.2.3]\n",
        "parameters: ['contabo/contabo', '1.2.3']\n",
    ],
)
def test_read_pinned_version_supports_quoted_and_inline_list_pins(
    parameters_yaml: str,
) -> None:
    """Quoted scalar and inline-list parameter styles both parse to 1.2.3."""
    text = (
        "name: contabo-clusters\n"
        "runtime: python\n"
        "packages:\n"
        "  contabo:\n"
        "    source: terraform-provider\n"
        f"    {parameters_yaml}"
    )
    assert guard.read_pinned_version(text) == "1.2.3"


def test_main_requires_a_command() -> None:
    """Argparse usage errors exit 2."""
    with pytest.raises(SystemExit) as raised:
        guard.main([])
    assert raised.value.code == 2


@pytest.mark.parametrize("steps", [[None], ["junk"], [1], [{"op": "same"}, None]])
def test_preview_steps_rejects_malformed_step_entries(steps: list[Any]) -> None:
    """A malformed step entry is an input error, not a silently skipped step."""
    with pytest.raises(guard.GuardInputError):
        guard.preview_steps({"steps": steps})
    assert guard.preview_steps({"steps": []}) == []


# ------------------------------------------------- reinstall config keys (S1.8)

WG_KEY = "A" * 43 + "="
FINGERPRINT = "ab" * 32


def _reinstall_config(**extra: Any) -> str:
    """Return a stack file text with the issue 389 keys and overrides."""
    document = json.loads(_stack_yaml([{"name": "a"}]))
    document["config"].update(extra)
    return json.dumps(document)


def test_parse_stack_config_reads_the_reinstall_keys() -> None:
    """Valid node and stack keys are parsed into typed fields."""
    node = {
        "name": "main-1",
        "wireguardIp": "10.89.0.1",
        "wireguardPublicKey": WG_KEY,
        "reinstall": {"generation": 2, "role": "join"},
    }
    placeholder = {
        "name": "main-2",
        "wireguardIp": "10.89.0.2",
        "wireguardPublicKey": "REPLACE_WITH_WG_PUBLIC_KEY",
    }
    document = json.loads(_stack_yaml([node, placeholder]))
    document["config"].update(
        {
            "contabo-clusters:image": "ubuntu-24.04",
            "contabo-clusters:etcdS3Bucket": "backups-etcd",
            "contabo-clusters:sealingCertSha256": FINGERPRINT,
            "contabo-clusters:sshKeySecretIds": [12, 34],
        }
    )
    config = guard.parse_stack_config(json.dumps(document), "main")
    first, second = config.nodes
    assert (first.wireguard_ip, first.wireguard_public_key) == ("10.89.0.1", WG_KEY)
    assert (first.reinstall_generation, first.reinstall_role) == (2, "join")
    assert (second.reinstall_generation, second.reinstall_role) == (None, None)
    assert second.wireguard_public_key == "REPLACE_WITH_WG_PUBLIC_KEY"
    assert config.image == "ubuntu-24.04"
    assert config.etcd_s3_bucket == "backups-etcd"
    assert config.sealing_key_fingerprint == FINGERPRINT
    assert config.ssh_key_secret_ids == (12, 34)


def test_parse_stack_config_reads_previous_member_removed() -> None:
    """The reviewed acknowledgement is an optional integer inside reinstall."""
    for value, expected in ((2, 2), (7, 7), (None, None)):
        reinstall: dict[str, Any] = {"generation": 2, "role": "join"}
        if value is not None:
            reinstall["previousMemberRemoved"] = value
        document = json.loads(_stack_yaml([{"name": "a", "reinstall": reinstall}]))
        node = guard.parse_stack_config(json.dumps(document), "main").nodes[0]
        assert node.previous_member_removed is expected
    assert (
        guard.parse_stack_config(_reinstall_config(), "main")
        .nodes[0]
        .previous_member_removed
        is None
    )


def test_parse_stack_config_refuses_previous_member_removed_outside_reinstall() -> None:
    """The key is not a node key of its own."""
    document = json.loads(_stack_yaml([{"name": "a", "previousMemberRemoved": 1}]))
    with pytest.raises(guard.GuardInputError, match="unsupported keys"):
        guard.parse_stack_config(json.dumps(document), "main")


def test_parse_stack_config_defaults_the_reinstall_keys_to_unset() -> None:
    """An older stack file without the keys still parses."""
    config = guard.parse_stack_config(_reinstall_config(), "main")
    assert config.image is None and config.sealing_key_fingerprint is None
    assert config.etcd_s3_bucket is None and config.ssh_key_secret_ids == ()
    assert config.nodes[0].wireguard_ip is None


def test_parse_stack_config_reads_the_cluster_rebuild_generation() -> None:
    """Issue 751: ``clusterRebuild`` is an optional integer of 1 or more on main."""
    assert guard.parse_stack_config(_reinstall_config(), "main").cluster_rebuild is None
    for value in (1, 7, 1000):
        text = _reinstall_config(**{guard.REBUILD_KEY: value})
        assert guard.parse_stack_config(text, "main").cluster_rebuild == value


def test_parse_stack_config_reads_the_string_pulumi_writes_for_cluster_rebuild() -> (
    None
):
    """A preview rewrites top-level config scalars as strings: "1" is 1."""
    for value, expected in (("1", 1), ("7", 7), ("1000", 1000)):
        text = _reinstall_config(**{guard.REBUILD_KEY: value})
        assert guard.parse_stack_config(text, "main").cluster_rebuild == expected


@pytest.mark.parametrize(
    "value",
    [
        True,
        False,
        0,
        -1,
        1001,
        "0",
        "01",
        "+2",
        "-1",
        " 2",
        "2 ",
        "2.0",
        "1001",
        "\u0662",
        "",
        "two",
        2.0,
        None,
        [2],
    ],
)
def test_parse_stack_config_refuses_an_invalid_cluster_rebuild(value: object) -> None:
    """A rebuild number is an integer from 1 to the last reinstall generation."""
    text = _reinstall_config(**{guard.REBUILD_KEY: value})
    with pytest.raises(guard.GuardInputError, match="must be an integer from 1"):
        guard.parse_stack_config(text, "main")


def test_parse_stack_config_refuses_cluster_rebuild_outside_main() -> None:
    """The rehearsal stack keeps its own rules; the key is refused there."""
    text = _reinstall_config(**{guard.REBUILD_KEY: 2})
    with pytest.raises(guard.GuardInputError, match="allowed only on main"):
        guard.parse_stack_config(text, "rehearsal")


def test_parse_stack_config_accepts_placeholders_for_stack_keys() -> None:
    """A REPLACE_WITH_ fingerprint is valid in a preview."""
    text = _reinstall_config(
        **{"contabo-clusters:sealingCertSha256": "REPLACE_WITH_SEALING_KEY_SHA256"}
    )
    config = guard.parse_stack_config(text, "main")
    assert guard.is_placeholder(config.sealing_key_fingerprint)


@pytest.mark.parametrize(
    ("node", "fragment"),
    [
        ({"wireguardIp": "10.90.0.1"}, "wireguardIp must be an IPv4"),
        ({"wireguardIp": "not-an-ip"}, "wireguardIp must be an IPv4"),
        ({"wireguardIp": 3}, "wireguardIp must be an IPv4"),
        ({"wireguardIp": "fd00::1"}, "wireguardIp must be an IPv4"),
        ({"wireguardPublicKey": "short="}, "wireguardPublicKey must be"),
        ({"wireguardPublicKey": "A" * 44}, "wireguardPublicKey must be"),
        ({"wireguardPublicKey": 5}, "wireguardPublicKey must be"),
        ({"reinstall": 1}, "reinstall must be a mapping"),
        ({"reinstall": {"generation": 1}}, "exactly generation and role"),
        (
            {"reinstall": {"generation": 1, "role": "init", "x": 1}},
            "exactly generation and role",
        ),
        ({"reinstall": {"generation": 0, "role": "init"}}, "generation must be"),
        ({"reinstall": {"generation": 1001, "role": "init"}}, "generation must be"),
        ({"reinstall": {"generation": True, "role": "init"}}, "generation must be"),
        ({"reinstall": {"generation": "1", "role": "init"}}, "generation must be"),
        (
            {
                "reinstall": {
                    "generation": 2,
                    "role": "join",
                    "previousMemberRemoved": True,
                }
            },
            "previousMemberRemoved must be an integer",
        ),
        (
            {
                "reinstall": {
                    "generation": 2,
                    "role": "join",
                    "previousMemberRemoved": False,
                }
            },
            "previousMemberRemoved must be an integer",
        ),
        (
            {
                "reinstall": {
                    "generation": 2,
                    "role": "join",
                    "previousMemberRemoved": 0,
                }
            },
            "previousMemberRemoved must be an integer",
        ),
        (
            {
                "reinstall": {
                    "generation": 2,
                    "role": "join",
                    "previousMemberRemoved": "2",
                }
            },
            "previousMemberRemoved must be an integer",
        ),
        ({"reinstall": {"generation": 1, "role": "leader"}}, "role must be one of"),
        ({"reinstall": {"generation": 1, "role": None}}, "role must be one of"),
    ],
)
def test_parse_stack_config_refuses_malformed_node_keys(
    node: dict[str, Any], fragment: str
) -> None:
    """Negative: malformed wireguard or reinstall node keys are input errors."""
    with pytest.raises(guard.GuardInputError, match=fragment):
        guard.parse_stack_config(_stack_yaml([{"name": "a", **node}]), "main")


def test_parse_stack_config_still_refuses_unknown_node_keys() -> None:
    """Unknown keys stay refused next to the newly accepted ones."""
    node = {"name": "a", "wireguardIp": "10.89.0.1", "size": 3}
    with pytest.raises(guard.GuardInputError, match="unsupported keys"):
        guard.parse_stack_config(_stack_yaml([node]), "main")


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("image", "Ubuntu 24"),
        ("image", ""),
        ("image", 3),
        ("etcdS3Bucket", "X"),
        ("etcdS3Bucket", "-bad-"),
        ("sealingCertSha256", "AB" * 32),
        ("sealingCertSha256", "ab" * 31),
        ("sshKeySecretIds", "12"),
        ("sshKeySecretIds", ["12"]),
        ("sshKeySecretIds", [True]),
        ("sshKeySecretIds", [0]),
    ],
)
def test_parse_stack_config_refuses_malformed_stack_keys(key: str, value: Any) -> None:
    """Negative: malformed image, bucket, fingerprint or ssh key ids are refused."""
    with pytest.raises(guard.GuardInputError):
        guard.parse_stack_config(
            _reinstall_config(**{f"contabo-clusters:{key}": value}), "main"
        )


def test_check_nodes_refuses_a_wireguard_address_used_twice() -> None:
    """Negative: one wireguardIp on two nodes (also across stacks) is a finding."""
    main = _config(
        "main",
        [
            {"name": "main-1", "wireguardIp": "10.89.0.1"},
            {"name": "main-2", "wireguardIp": "10.89.0.2"},
            {"name": "main-3"},
        ],
    )
    rehearsal = _config("rehearsal", [{"name": "r-1", "wireguardIp": "10.89.0.1"}])
    assert guard.check_nodes([main, rehearsal]).findings == (
        "rehearsal/r-1 uses wireguardIp 10.89.0.1 already used by main/main-1",
    )
    unique = _config("rehearsal", [{"name": "r-1", "wireguardIp": "10.89.1.1"}])
    assert guard.check_nodes([main, unique]).ok


def test_committed_stack_files_carry_the_reinstall_inputs() -> None:
    """The committed files hold the agreed addresses, keys and the rollout trigger."""
    configs = stack.load_stack_configs(ROOT)
    main, rehearsal = configs["main"], configs["rehearsal"]
    assert [n.wireguard_ip for n in main.nodes] == [
        "10.89.0.1",
        "10.89.0.2",
        "10.89.0.3",
    ]
    assert [n.wireguard_ip for n in rehearsal.nodes] == ["10.89.1.1"]
    assert (main.etcd_s3_bucket, rehearsal.etcd_s3_bucket) == (
        "backups-etcd",
        "backups-etcd-rehearsal",
    )
    for config in configs.values():
        assert config.image == "ubuntu-24.04"
        assert config.ssh_key_secret_ids == ()
        assert not guard.is_placeholder(config.sealing_key_fingerprint)
        assert not any(
            guard.is_placeholder(n.wireguard_public_key) for n in config.nodes
        )
    assert [(n.reinstall_generation, n.reinstall_role) for n in main.nodes] == [
        (2, "init"),
        (2, "join"),
        (2, "join"),
    ]
    assert [(n.reinstall_generation, n.reinstall_role) for n in rehearsal.nodes] == [
        (3, "init")
    ]
    # Public values from the S1.4/S1.9 generator; each stack has its own.
    assert main.sealing_key_fingerprint != rehearsal.sealing_key_fingerprint
    # Issue 751: rebuild 1 of the main cluster; rehearsal never takes the key.
    assert (main.cluster_rebuild, rehearsal.cluster_rebuild) == (1, None)


def test_check_nodes_refuses_a_public_key_used_twice() -> None:
    """Review 5: one wireguardPublicKey on two nodes (across stacks) is a finding."""
    main = _config(
        "main",
        [
            {"name": "main-1", "wireguardPublicKey": WG_KEY},
            {"name": "main-2", "wireguardPublicKey": "REPLACE_WITH_WG_PUBLIC_KEY"},
            {"name": "main-3", "wireguardPublicKey": "REPLACE_WITH_WG_PUBLIC_KEY"},
        ],
    )
    rehearsal = _config("rehearsal", [{"name": "r-1", "wireguardPublicKey": WG_KEY}])
    assert guard.check_nodes([main, rehearsal]).findings == (
        "rehearsal/r-1 reuses the wireguardPublicKey of main/main-1",
    )
    other = _config(
        "rehearsal", [{"name": "r-1", "wireguardPublicKey": "C" * 43 + "="}]
    )
    assert guard.check_nodes([main, other]).ok


@pytest.mark.parametrize("address", ["10.89.0.0", "10.89.1.255", "10.89.255.255"])
def test_check_nodes_refuses_network_and_broadcast_looking_addresses(
    address: str,
) -> None:
    """Review 5: a wireguardIp ending .0 or .255 is a finding."""
    main = _config("main", [{"name": "main-1", "wireguardIp": address}])
    rehearsal = _config("rehearsal", [{"name": "r-1"}])
    findings = guard.check_nodes([main, rehearsal]).findings
    assert findings == (
        f"main/main-1 wireguardIp {address} looks like a network or broadcast address",
    )


# ------------------------------------------------------- Cloudflare R2 (issue 386)

R2_TYPES = (
    guard.R2_BUCKET_TYPE,
    guard.R2_LIFECYCLE_TYPE,
    guard.R2_LOCK_TYPE,
)
ALL_CF_TYPES = (*R2_TYPES, guard.CLOUDFLARE_ZONE_TYPE)


def _cf_inputs(type_token: str) -> dict[str, Any]:
    key = "name" if type_token == guard.R2_BUCKET_TYPE else "bucketName"
    return {key: "backups-etcd", "jurisdiction": "default"}


def _cf_step(
    type_token: str, op: str = "create", stack: str = "prod", **state: Any
) -> dict[str, Any]:
    new_state: dict[str, Any] = {
        "type": type_token,
        "protect": True,
        "retainOnDelete": True,
        **state,
    }
    extra = state.get("inputs", {})
    if isinstance(extra, dict):
        new_state["inputs"] = {**_cf_inputs(type_token), **extra}
    return {
        "op": op,
        "urn": f"urn:pulumi:{stack}::contabo-clusters::{type_token}::res",
        "newState": new_state,
    }


@pytest.mark.parametrize("type_token", R2_TYPES)
@pytest.mark.parametrize("op", ["same", "read"])
def test_b1_r2_steps_with_protect_and_retain_pass(type_token: str, op: str) -> None:
    assert guard.check_preview({"steps": [_cf_step(type_token, op)]}).ok


@pytest.mark.parametrize("type_token", [guard.R2_BUCKET_TYPE, guard.R2_LIFECYCLE_TYPE])
def test_b1_valid_etcd_bucket_and_lifecycle_create_pass(type_token: str) -> None:
    assert guard.check_preview({"steps": [_cf_step(type_token)]}).ok


def test_m1_stack_bucket_mapping_matches_the_layout() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pulumi" / "clusters"))
    layout = importlib.import_module("_r2_layout")
    assert set(guard.R2_STACK_BUCKETS) == set(layout.STACK_LAYOUTS)
    for stack_name, names in guard.R2_STACK_BUCKETS.items():
        assert names == {spec.name for spec in layout.buckets_for_stack(stack_name)}


def test_m1_lifecycle_on_the_state_bucket_is_refused() -> None:
    step = _cf_step(
        guard.R2_LIFECYCLE_TYPE,
        inputs={"bucketName": "vilnacrm-pulumi-state", "jurisdiction": "eu"},
    )
    findings = guard.check_preview({"steps": [step]}).findings
    assert any("bucketName" in finding for finding in findings)
    assert any("jurisdiction" in finding for finding in findings)


def test_m1_wrong_stack_bucket_is_refused() -> None:
    step = _cf_step(guard.R2_BUCKET_TYPE, stack="test")
    findings = guard.check_preview({"steps": [step]}).findings
    assert any("may only manage" in finding for finding in findings)


def test_m1_unknown_stack_is_refused() -> None:
    step = _cf_step(guard.R2_BUCKET_TYPE, stack="other")
    findings = guard.check_preview({"steps": [step]}).findings
    assert any("unknown stack" in finding for finding in findings)
    step["urn"] = "not-a-urn"
    assert not guard.check_preview({"steps": [step]}).ok


def test_m1_missing_inputs_are_refused() -> None:
    step = _cf_step(guard.R2_BUCKET_TYPE, inputs=None)
    assert not guard.check_preview({"steps": [step]}).ok


def test_m1_import_without_protect_is_refused() -> None:
    step = _cf_step(guard.R2_BUCKET_TYPE, "import", protect=False)
    findings = guard.check_preview({"steps": [step]}).findings
    assert any("lacks protect=True" in finding for finding in findings)


def _lock_step(bucket: str, op: str = "create", **rule: Any) -> dict[str, Any]:
    condition = guard.R2_BUCKET_LOCKS.get(bucket, {"type": "Indefinite"})
    whole = {
        "id": "whole-bucket",
        "enabled": True,
        "prefix": "",
        "condition": condition,
    }
    inputs = {"bucketName": bucket, "rules": [whole | rule]}
    return _cf_step(guard.R2_LOCK_TYPE, op, inputs=inputs)


@pytest.mark.parametrize("bucket", sorted(guard.R2_BUCKET_LOCKS))
def test_reviewed_bucket_lock_create_passes(bucket: str) -> None:
    assert guard.check_preview({"steps": [_lock_step(bucket)]}).findings == ()


@pytest.mark.parametrize(
    "rule",
    [
        {"enabled": False},
        {"enabled": 1},
        {"prefix": "a/"},
        {"id": "other"},
        {"condition": {"type": "Age", "maxAgeSeconds": 86400}},
        {"extra": True},
    ],
)
def test_other_bucket_lock_rules_are_refused(rule: dict[str, Any]) -> None:
    findings = guard.check_preview({"steps": [_lock_step("key-escrow", **rule)]})
    assert any("lock rules must be exactly" in item for item in findings.findings)


def test_lock_rule_with_one_key_in_two_spellings_is_refused() -> None:
    period = {"type": "Age", "max_age_seconds": 1, "maxAgeSeconds": 2592000}
    step = _lock_step("backups-copy-locked", condition=period)
    findings = guard.check_preview({"steps": [step]}).findings
    assert any("one key twice" in finding for finding in findings)


def test_lock_of_an_unlocked_bucket_and_without_inputs_is_refused() -> None:
    step = _lock_step("backups-etcd")
    for item in (step, _cf_step(guard.R2_LOCK_TYPE, inputs=None)):
        findings = guard.check_preview({"steps": [item]}).findings
        assert any("must not have a lock" in finding for finding in findings)


def test_bucket_locks_match_the_layout() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pulumi" / "clusters"))
    layout = importlib.import_module("_r2_layout")
    specs = {
        s.name: s.lock for n in ("main", "test") for s in layout.buckets_for_stack(n)
    }
    locks = {name: guard._normalized(lock) for name, lock in specs.items() if lock}
    assert locks == guard.R2_BUCKET_LOCKS
    (rule,) = layout.lock_rules({"type": "Indefinite"})
    assert guard.canonical_rules([rule]) == guard.canonical_rules(
        _lock_step("key-escrow")["newState"]["inputs"]["rules"]
    )


@pytest.mark.parametrize(
    "type_token",
    [
        "aws:ec2/natGateway:NatGateway",
        "aws:ecr/repository:Repository",
        "aws:eks/cluster:Cluster",
        "aws:rds/instance:Instance",
        "aws:lb/loadBalancer:LoadBalancer",
        "contabo:index/objectStorage:ObjectStorage",
    ],
)
def test_forbidden_hosting_types_are_refused(type_token: str) -> None:
    """S1.2: only the listed resource types may ever be planned."""
    step = {"op": "create", "urn": "urn:x::a", "newState": {"type": type_token}}
    findings = guard.check_preview({"steps": [step]}).findings
    assert any("not on the allowed" in finding for finding in findings)


@pytest.mark.parametrize("missing", ["protect", "retainOnDelete"])
def test_m1_same_step_without_options_is_refused(missing: str) -> None:
    step = _cf_step(guard.R2_BUCKET_TYPE, "same", **{missing: False})
    findings = guard.check_preview({"steps": [step]}).findings
    assert any(f"lacks {missing}=True" in finding for finding in findings)


@pytest.mark.parametrize("type_token", [guard.R2_BUCKET_TYPE, guard.R2_LIFECYCLE_TYPE])
def test_b1_bucket_and_lifecycle_updates_pass(type_token: str) -> None:
    assert guard.check_preview({"steps": [_cf_step(type_token, "update")]}).ok


@pytest.mark.parametrize("type_token", ALL_CF_TYPES)
@pytest.mark.parametrize("op", sorted(guard.DESTRUCTIVE_OPS))
def test_b2_destructive_ops_are_refused(type_token: str, op: str) -> None:
    findings = guard.check_preview({"steps": [_cf_step(type_token, op)]}).findings
    assert any(f"plans {op}" in finding for finding in findings)


@pytest.mark.parametrize("type_token", ALL_CF_TYPES)
def test_b2_forced_replace_fixture_is_refused(type_token: str) -> None:
    old = {"type": type_token, "protect": True, "retainOnDelete": True}
    steps = [
        {"op": "create-replacement", "urn": "urn:x::a", "newState": old},
        {"op": "replace", "urn": "urn:x::a", "newState": old},
        {"op": "delete-replaced", "urn": "urn:x::a", "oldState": old},
    ]
    findings = guard.check_preview({"steps": steps}).findings
    assert sum("Cloudflare resource" in finding for finding in findings) == 3


@pytest.mark.parametrize("op", ["update", "import"])
def test_b3_lock_update_and_import_are_refused(op: str) -> None:
    findings = guard.check_preview({"steps": [_lock_step("key-escrow", op)]}).findings
    assert any("never changed" in finding for finding in findings)


@pytest.mark.parametrize("type_token", R2_TYPES)
@pytest.mark.parametrize("missing", ["protect", "retainOnDelete"])
def test_b4_missing_options_are_refused(type_token: str, missing: str) -> None:
    step = _cf_step(type_token)
    step["newState"][missing] = False
    findings = guard.check_preview({"steps": [step]}).findings
    assert any(f"lacks {missing}=True" in finding for finding in findings)


def test_b4_missing_new_state_is_refused() -> None:
    step = {
        "op": "create",
        "urn": "urn:x::a",
        "oldState": {"type": guard.R2_BUCKET_TYPE},
    }
    assert not guard.check_preview({"steps": [step]}).ok


def test_b5_other_cloudflare_types_and_zone_create_are_refused() -> None:
    other = "cloudflare:index/r2CustomDomain:R2CustomDomain"
    for type_token in (other, guard.CLOUDFLARE_ZONE_TYPE):
        findings = guard.check_preview({"steps": [_cf_step(type_token)]}).findings
        assert any("not on the allowed" in finding for finding in findings)


def test_b5_allowlist_helper() -> None:
    assert all(guard.is_allowlisted_type(item) for item in R2_TYPES)
    assert not guard.is_allowlisted_type(guard.CLOUDFLARE_ZONE_TYPE)


@pytest.mark.parametrize("op", ["create", "update"])
@pytest.mark.parametrize(
    "key",
    [
        "deleteObjectsTransition",
        "delete_objects_transition",
        "Delete-Objects-Transition",
    ],
)
def test_b5a_delete_transition_is_refused(op: str, key: str) -> None:
    step = _cf_step(
        guard.R2_LIFECYCLE_TYPE,
        op,
        inputs={"rules": [{"id": "x", key: {"condition": {"type": "Age"}}}]},
    )
    findings = guard.check_preview({"steps": [step]}).findings
    assert any("delete-objects transition" in finding for finding in findings)


def test_b5a_null_or_absent_delete_transition_passes() -> None:
    step = _cf_step(
        guard.R2_LIFECYCLE_TYPE,
        inputs={
            "rules": [
                {
                    "id": "x",
                    "deleteObjectsTransition": None,
                    "abortMultipartUploadsTransition": {"a": 1},
                }
            ],
            "other": "text",
        },
    )
    assert guard.check_preview({"steps": [step]}).ok


def test_b5a_delete_transition_only_matters_on_lifecycles() -> None:
    step = _cf_step(guard.R2_BUCKET_TYPE, inputs={"deleteObjectsTransition": {"a": 1}})
    assert guard.check_preview({"steps": [step]}).ok


def test_b5a_empty_transition_echo_and_outputs_pass() -> None:
    """A bridge echo ({} or a null condition) and provider outputs never refuse."""
    rule = {"id": "x", "deleteObjectsTransition": {}}
    step = _cf_step(
        guard.R2_LIFECYCLE_TYPE,
        "update",
        inputs={"rules": [rule, {"deleteObjectsTransition": {"condition": None}}]},
        outputs={"rules": [{"deleteObjectsTransition": {"condition": {"a": 1}}}]},
    )
    assert guard.check_preview({"steps": [step]}).ok


@pytest.mark.parametrize("token", [["a"], {"type": "x"}, None, 3])
def test_b5_allowlist_refuses_non_string_type_tokens(token: object) -> None:
    """A malformed, unhashable type token is a finding, not a TypeError."""
    assert not guard.is_allowlisted_type(token)


# ------------------------------------------------------------- firewall steps

DEFAULT_DROP_OUTPUTS = {
    "rules": [
        {
            "inbounds": [
                {
                    "action": "drop",
                    "destPorts": [],
                    "protocol": "",
                    "srcCidrs": [{"ipv4s": [], "ipv6s": []}],
                    "status": "active",
                }
            ]
        }
    ]
}
ACCEPT_OUTPUTS = {
    "rules": [{"inbounds": [{"action": "ACCEPT", "protocol": "udp"}, "junk"]}]
}


def _fw_step(
    inputs: dict[str, Any], outputs: object = None, op: str = "update"
) -> dict[str, Any]:
    """Return a firewall preview step with the given inputs and old outputs."""
    step: dict[str, Any] = {
        "op": op,
        "urn": FIREWALL_URN,
        "newState": {"type": FIREWALL_TYPE, "inputs": inputs},
    }
    if outputs is not None:
        step["oldState"] = {"type": FIREWALL_TYPE, "outputs": outputs}
    return step


def _steps_result(step: dict[str, Any], attach: object = False) -> Any:
    """Run the firewall-steps check for one step and an attach setting."""
    config = _config("main", MAIN_NODES, attach=attach)
    return guard.check_firewall_steps({"steps": [step]}, config)


@pytest.mark.parametrize("key", ["instanceIds", "instance_ids"])
@pytest.mark.parametrize("attach", [None, False, "false"])
def test_firewall_steps_refuse_attaching_without_the_config(
    key: str, attach: object
) -> None:
    """Instance ids on the firewall need firewallAttach true."""
    result = _steps_result(_fw_step({key: [1]}), attach)
    assert len(result.findings) == 1
    assert "firewallAttach" in result.findings[0]
    unknown = _steps_result(_fw_step({key: "unknown-sentinel"}), attach)
    assert len(unknown.findings) == 1


@pytest.mark.parametrize("attach", [True, "true"])
def test_firewall_steps_allow_attaching_with_the_config(attach: object) -> None:
    """firewallAttach true (boolean or string) allows instance ids."""
    assert _steps_result(_fw_step({"instanceIds": [1]}), attach).ok


@pytest.mark.parametrize("inputs", [{}, {"instanceIds": []}, {"instance_ids": None}])
def test_firewall_steps_allow_a_detached_firewall(inputs: dict[str, Any]) -> None:
    """No or empty instance ids are fine with attach false."""
    assert _steps_result(_fw_step({"rules": [{}], **inputs})).ok


@pytest.mark.parametrize("rules", [[], None])
def test_firewall_steps_refuse_dropping_a_live_accept_rule(rules: object) -> None:
    """Empty or absent rules cannot remove a live accept rule."""
    inputs = {} if rules is None else {"rules": rules}
    result = _steps_result(_fw_step(inputs, ACCEPT_OUTPUTS))
    assert len(result.findings) == 1
    assert "explicit reviewed rule change" in result.findings[0]
    old_shape = {"rules": [{"inbound": [{"action": "accept"}]}]}
    assert not _steps_result(_fw_step(inputs, old_shape)).ok


def test_firewall_steps_ignore_the_default_drop_rule_and_other_cases() -> None:
    """The Contabo default drop rule, a create, a delete, new rules pass."""
    assert _steps_result(_fw_step({"rules": []}, DEFAULT_DROP_OUTPUTS)).ok
    assert _steps_result(_fw_step({"rules": []}, {"rules": "x"})).ok
    assert _steps_result(_fw_step({"rules": []}, {"rules": ["x", {}]})).ok
    assert _steps_result(_fw_step({"rules": []}, "not-a-mapping")).ok
    assert _steps_result(_fw_step({"rules": []})).ok
    keep = {"rules": [{"inbounds": [_rule()]}]}
    assert _steps_result(_fw_step(keep, ACCEPT_OUTPUTS)).ok
    assert _steps_result(_fw_step({}, ACCEPT_OUTPUTS, op="delete")).ok
    odd = {"op": "same", "urn": FIREWALL_URN, "newState": {"type": FIREWALL_TYPE}}
    assert _steps_result(odd).ok
    odd["oldState"] = "x"
    assert _steps_result(odd).ok
    no_urn = _fw_step({"instanceIds": [1]})
    del no_urn["urn"]
    assert "firewall" in _steps_result(no_urn).findings[0]


def test_preview_command_runs_the_firewall_steps_check(tmp_path: Path) -> None:
    """The preview CLI refuses an unreviewed attach."""
    config = _write(tmp_path, "Pulumi.main.yaml", _stack_yaml(MAIN_NODES))
    preview = _write(
        tmp_path, "p.json", {"steps": [_fw_step({"instanceIds": [7]}, op="same")]}
    )
    argv = ["preview", "--input", str(preview), "--stack-config", str(config)]
    assert guard.main(argv) == guard.EXIT_FINDINGS


# --------------------------------------------- Cloudflare Zero Trust (issue 751)

ZT_TYPES = (
    guard.ZT_TUNNEL_TYPE,
    guard.ZT_TUNNEL_CONFIG_TYPE,
    guard.ZT_ACCESS_POLICY_TYPE,
    guard.ZT_ACCESS_APPLICATION_TYPE,
    guard.DNS_RECORD_TYPE,
)
GOOD_DNS = {"type": "CNAME", "proxied": True, "content": "abc.cfargotunnel.com"}


def _zt_step(type_token: str, op: str = "create", **state: Any) -> dict[str, Any]:
    if type_token == guard.DNS_RECORD_TYPE and "inputs" not in state:
        state["inputs"] = dict(GOOD_DNS)
    step = _cf_step(type_token, op, **state)
    step["newState"]["inputs"] = state.get("inputs", {})
    return step


def test_zt_type_tokens_match_sdk() -> None:
    assert guard.ZT_TUNNEL_TYPE.endswith(":ZeroTrustTunnelCloudflared")
    assert guard.DNS_RECORD_TYPE == "cloudflare:index/dnsRecord:DnsRecord"
    assert all(guard.is_allowlisted_type(item) for item in ZT_TYPES)


@pytest.mark.parametrize("type_token", ZT_TYPES)
@pytest.mark.parametrize("op", ["create", "update", "same"])
def test_zt_create_update_pass(type_token: str, op: str) -> None:
    assert guard.check_preview({"steps": [_zt_step(type_token, op)]}).ok


@pytest.mark.parametrize("type_token", ZT_TYPES)
@pytest.mark.parametrize("op", sorted(guard.DESTRUCTIVE_OPS))
def test_zt_destructive_steps_refused(type_token: str, op: str) -> None:
    findings = guard.check_preview({"steps": [_zt_step(type_token, op)]}).findings
    assert any("refused" in finding for finding in findings)


@pytest.mark.parametrize("missing", ["protect", "retainOnDelete"])
def test_zt_requires_protect_and_retain(missing: str) -> None:
    step = _zt_step(guard.ZT_TUNNEL_TYPE, **{missing: False})
    assert not guard.check_preview({"steps": [step]}).ok


@pytest.mark.parametrize(
    ("override", "needle"),
    [
        ({"type": "A"}, "must be CNAME"),
        ({"proxied": False}, "not proxied"),
        ({"content": "evil.example.com"}, "cfargotunnel.com"),
        ({"content": None}, "cfargotunnel.com"),
    ],
)
def test_zt_dns_record_bad_inputs_refused(
    override: dict[str, Any], needle: str
) -> None:
    step = _zt_step(guard.DNS_RECORD_TYPE, inputs={**GOOD_DNS, **override})
    findings = guard.check_preview({"steps": [step]}).findings
    assert any(needle in finding for finding in findings)


def test_zt_dns_record_without_inputs_refused() -> None:
    step = _zt_step(guard.DNS_RECORD_TYPE, inputs=None)
    assert len(guard.check_preview({"steps": [step]}).findings) == 3


def test_zt_dns_record_unknown_content_placeholder_passes() -> None:
    inputs = {**GOOD_DNS, "content": guard.UNKNOWN_PLACEHOLDER}
    step = _zt_step(guard.DNS_RECORD_TYPE, inputs=inputs)
    assert guard.check_preview({"steps": [step]}).ok


def test_firewall_guards_have_distinct_result_names() -> None:
    """The preview-rule guard and the committed-config guard differ in name."""
    rules = guard.check_firewall({"rules": []})
    config = guard.check_stack_firewall(_config("main", MAIN_NODES))
    assert rules.check == "firewall"
    assert config.check == "firewall-config"


# ----------------------------------------------- Cloudflare edge TLS (issue 691)

EDGE_ZONE = "zone-abc"
EDGE_EXPRESSION = "true"
GOOD_PAIRS = [
    ("always_use_https", "on"),
    ("min_tls_version", "1.2"),
    ("tls_1_3", "on"),
    ("browser_cache_ttl", 0),
]


def _edge_config(
    zone_id: Any = EDGE_ZONE, zone_name: Any = "example.test", enabled: Any = True
) -> Any:
    zero_trust = {"zoneId": zone_id, "zoneName": zone_name}
    return guard.parse_stack_config(
        _stack_yaml(
            MAIN_NODES,
            **{
                "contabo-clusters:zeroTrust": zero_trust,
                "contabo-clusters:edgeTls": {"enabled": enabled},
            },
        ),
        "main",
    )


def _setting(pair: tuple[Any, Any], op: str = "create", **inputs: Any) -> Any:
    values = {"zoneId": EDGE_ZONE, "settingId": pair[0], "value": pair[1], **inputs}
    return _zt_step(guard.ZONE_SETTING_TYPE, op, inputs=values)


def _good_rule(**overrides: Any) -> dict[str, Any]:
    rule = {
        "action": "execute",
        "actionParameters": {"id": guard.FREE_MANAGED_RULESET_ID},
        "expression": EDGE_EXPRESSION,
        "enabled": True,
    }
    return rule | overrides


def _ruleset(op: str = "create", **overrides: Any) -> Any:
    values: dict[str, Any] = {
        "zoneId": EDGE_ZONE,
        "kind": "zone",
        "phase": guard.WAF_PHASE,
        "rules": [_good_rule()],
    }
    return _zt_step(guard.RULESET_TYPE, op, inputs=values | overrides)


def _edge_findings(step: Any, config: Any = None) -> list[str]:
    document = {"steps": [step]}
    config = config or _edge_config()
    return [
        *guard.check_preview(document).findings,
        *guard.check_edge_tls(document, config).findings,
    ]


def test_edge_type_tokens_match_sdk() -> None:
    assert guard.ZONE_SETTING_TYPE == "cloudflare:index/zoneSetting:ZoneSetting"
    assert guard.RULESET_TYPE == "cloudflare:index/ruleset:Ruleset"
    assert guard.is_allowlisted_type(guard.ZONE_SETTING_TYPE)
    assert guard.is_allowlisted_type(guard.RULESET_TYPE)


@pytest.mark.parametrize("pair", GOOD_PAIRS)
@pytest.mark.parametrize("op", ["create", "update", "import", "same"])
def test_edge_valid_settings_pass(pair: tuple[str, str], op: str) -> None:
    assert _edge_findings(_setting(pair, op)) == []


@pytest.mark.parametrize("op", ["create", "update", "import", "same"])
def test_edge_valid_ruleset_passes(op: str) -> None:
    assert _edge_findings(_ruleset(op)) == []


@pytest.mark.parametrize(
    "pair",
    [
        ("min_tls_version", "1.0"),
        ("min_tls_version", 1.2),
        ("browser_cache_ttl", 14400),
        ("browser_cache_ttl", "0"),
        ("browser_cache_ttl", False),
        ("browser_cache_ttl", 0.0),
        ("always_use_https", "off"),
        ("tls_1_3", "off"),
        ("ssl", "flexible"),
        ("unknown", "on"),
        (["x"], "on"),
        (None, None),
    ],
)
def test_edge_bad_setting_refused(pair: tuple[Any, Any]) -> None:
    findings = _edge_findings(_setting(pair))
    assert any("zone setting" in finding for finding in findings)


def test_edge_setting_without_inputs_refused() -> None:
    step = _setting(GOOD_PAIRS[0])
    step["newState"]["inputs"] = "x"
    assert _edge_findings(step)


@pytest.mark.parametrize("op", sorted(guard.DESTRUCTIVE_OPS))
@pytest.mark.parametrize("make", [lambda op: _setting(GOOD_PAIRS[0], op), _ruleset])
def test_edge_destructive_steps_refused(op: str, make: Any) -> None:
    findings = _edge_findings(make(op))
    assert any("refused" in finding for finding in findings)


@pytest.mark.parametrize("missing", ["protect", "retainOnDelete"])
@pytest.mark.parametrize("make", [lambda: _setting(GOOD_PAIRS[0]), _ruleset])
def test_edge_requires_protect_and_retain(missing: str, make: Any) -> None:
    step = make()
    step["newState"][missing] = False
    assert any(missing in finding for finding in _edge_findings(step))


@pytest.mark.parametrize("zone", ["zone-other", None, "REPLACE_WITH_ZONE_ID"], ids=str)
def test_edge_wrong_zone_id_refused(zone: Any) -> None:
    step = _setting(GOOD_PAIRS[0], zoneId=zone)
    assert any("zoneId" in finding for finding in _edge_findings(step))


@pytest.mark.parametrize("zone_id", [None, "REPLACE_WITH_ZONE_ID", ""])
def test_edge_uncommitted_zone_refuses_any_step(zone_id: Any) -> None:
    config = _edge_config(zone_id=zone_id)
    step = _setting(GOOD_PAIRS[0], zoneId="REPLACE_WITH_ZONE_ID")
    assert any("zoneId" in finding for finding in _edge_findings(step, config))


def test_edge_stack_without_zero_trust_has_no_zone() -> None:
    config = guard.parse_stack_config(_stack_yaml(MAIN_NODES), "main")
    assert config.zone_id is None
    assert _edge_findings(_ruleset(), config)


@pytest.mark.parametrize(
    ("override", "needle"),
    [
        ({"phase": "http_request_firewall_custom"}, "phase"),
        ({"kind": "root"}, "kind"),
        ({"rules": [_good_rule(), _good_rule()]}, "exactly one rule"),
        ({"rules": []}, "exactly one rule"),
        ({"rules": "x"}, "exactly one rule"),
        ({"rules": ["x"]}, "action"),
        ({"rules": [_good_rule(action="skip")]}, "'execute'"),
        ({"rules": [_good_rule(enabled=False)]}, "enabled"),
        ({"rules": [_good_rule(actionParameters={"id": "other"})]}, "must execute"),
        ({"rules": [_good_rule(actionParameters=None)]}, "must execute"),
        (
            {
                "rules": [
                    _good_rule(
                        actionParameters={
                            "id": guard.FREE_MANAGED_RULESET_ID,
                            "overrides": {"enabled": False},
                        }
                    )
                ]
            },
            "override",
        ),
        (
            {"rules": [_good_rule(expression='(http.host eq "evil.test")')]},
            "expression",
        ),
        ({"rules": [_good_rule(expression=None)]}, "expression"),
        ({"accountId": "acct"}, "accountId"),
    ],
)
def test_edge_bad_ruleset_refused(override: dict[str, Any], needle: str) -> None:
    findings = _edge_findings(_ruleset(**override))
    assert any(needle in finding for finding in findings), findings


def test_edge_ruleset_without_inputs_refused() -> None:
    step = _ruleset()
    step["newState"]["inputs"] = None
    assert _edge_findings(step)


def test_edge_checks_skip_other_types_and_read_steps() -> None:
    other = _zt_step(guard.ZT_TUNNEL_TYPE)
    read = _setting(GOOD_PAIRS[0], "read", zoneId="zone-other")
    document = {"steps": [other, read]}
    assert guard.check_edge_tls(document, _edge_config()).ok


def test_edge_waf_expression_matches_the_program(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[2] / "pulumi" / "clusters")
    )
    monkeypatch.setitem(sys.modules, "pulumi_cloudflare", types.ModuleType("c"))
    monkeypatch.delitem(sys.modules, "_edge_tls", raising=False)
    program = importlib.import_module("_edge_tls")
    monkeypatch.delitem(sys.modules, "_edge_tls", raising=False)
    assert program.FREE_MANAGED_RULESET_ID == guard.FREE_MANAGED_RULESET_ID
    assert program.WAF_PHASE == guard.WAF_PHASE
    assert program.WAF_EXPRESSION == guard.WAF_EXPRESSION == EDGE_EXPRESSION
    assert {(s, v) for _, s, v in program.ZONE_SETTINGS} == guard.EDGE_ZONE_SETTINGS


def test_edge_run_preview_includes_the_edge_check(tmp_path: Path) -> None:
    config = tmp_path / "Pulumi.main.yaml"
    zero_trust = {"zoneId": EDGE_ZONE, "zoneName": "example.test"}
    config.write_text(
        _stack_yaml(MAIN_NODES, **{"contabo-clusters:zeroTrust": zero_trust}),
        encoding="utf-8",
    )
    step = _setting(GOOD_PAIRS[0], zoneId="zone-other")
    preview = _write(tmp_path, "p.json", {"steps": [step]})
    argv = ["preview", "--input", str(preview), "--stack-config", str(config)]
    assert guard.main(argv) == guard.EXIT_FINDINGS


# ------------------------------------- Zero Trust content checks (issue 751)

ZT_ACCOUNT = "fb15399f7f93bedd6ccff4e5b0f27f43"
ZT_IDP = "89d9db50-1112-484b-8986-dc05106a906f"
ZT_TEAM = "infra-admins"
ZT_ZONE = "0123456789abcdef0123456789abcdef"
ZT_ZONE_NAME = "example.test"
ZT_PROTECTED = {"protect": True, "retainOnDelete": True}
ZT_IDS = {"main-ingress": "ingress-id", "host": "host-id", "policy": "policy-id"}
P = guard.UNKNOWN_PLACEHOLDER


def _zt_config(stack: str = "main", **overrides: Any) -> Any:
    zero_trust = {
        "enabled": True,
        "zoneId": ZT_ZONE,
        "zoneName": ZT_ZONE_NAME,
        "accessGithubTeam": ZT_TEAM,
        "accessIdentityProviderId": ZT_IDP,
    }
    extra = {
        "contabo-clusters:cloudflareAccountId": ZT_ACCOUNT,
        "contabo-clusters:zeroTrust": zero_trust,
    }
    for key, value in overrides.items():
        if key == "account":
            extra["contabo-clusters:cloudflareAccountId"] = value
        else:
            zero_trust[key] = value
    return guard.parse_stack_config(_stack_yaml(MAIN_NODES, **extra), stack)


def _zt_urn(type_token: str, name: str, stack: str = "main") -> str:
    return f"urn:pulumi:{stack}::contabo-clusters::{type_token}::{name}"


def _zt_content_step(
    type_token: str, name: str, inputs: dict[str, Any], op: str = "create"
) -> dict[str, Any]:
    return {
        "op": op,
        "urn": _zt_urn(type_token, name),
        "newState": {"type": type_token, **ZT_PROTECTED, "inputs": inputs},
    }


def _bind(
    step: dict[str, Any], prop: str, type_token: str, name: str
) -> dict[str, Any]:
    """Record that the step's input ``prop`` depends on the given resource."""
    urn = _zt_urn(type_token, name)
    state = step["newState"]
    state["propertyDependencies"] = {prop: [urn]}
    state["dependencies"] = [urn]
    return step


def _zt_host(node: str = "main-1") -> str:
    return f"kube-{node}.{ZT_ZONE_NAME}"


def _zt_tunnel(
    name: str = "main-host-main-1", urn: str = "zt-tunnel-host-main-1", **kw: Any
) -> Any:
    inputs = {"accountId": ZT_ACCOUNT, "name": name, "configSrc": "cloudflare"}
    return _zt_content_step(guard.ZT_TUNNEL_TYPE, urn, inputs | kw)


def _zt_tunnel_config(
    ingresses: Any = "host", urn: str = "zt-config-host-main-1"
) -> Any:
    catch_all = {"service": "http_status:404"}
    if ingresses == "host":
        host = {"hostname": _zt_host(), "service": "tcp://127.0.0.1:6443"}
        ingresses = [host, catch_all]
    inputs = {
        "accountId": ZT_ACCOUNT,
        "tunnelId": P,
        "config": {"ingresses": ingresses},
    }
    step = _zt_content_step(guard.ZT_TUNNEL_CONFIG_TYPE, urn, inputs)
    return _bind(
        step, "tunnelId", guard.ZT_TUNNEL_TYPE, urn.replace("zt-config-", "zt-tunnel-")
    )


def _zt_policy(op: str = "create", **overrides: Any) -> Any:
    organization = {
        "name": "VilnaCRM-Org",
        "team": ZT_TEAM,
        "identityProviderId": ZT_IDP,
    }
    inputs: dict[str, Any] = {
        "accountId": ZT_ACCOUNT,
        "name": "main-admins",
        "decision": "allow",
        "includes": [{"githubOrganization": organization}],
    }
    return _zt_content_step(
        guard.ZT_ACCESS_POLICY_TYPE, "zt-policy-admins", inputs | overrides, op
    )


def _zt_app(**overrides: Any) -> Any:
    inputs: dict[str, Any] = {
        "accountId": ZT_ACCOUNT,
        "name": _zt_host(),
        "domain": _zt_host(),
        "type": "self_hosted",
        "allowedIdps": [ZT_IDP],
        "policies": [{"id": P, "precedence": 1}],
        "autoRedirectToIdentity": True,
        "appLauncherVisible": False,
        "sessionDuration": "8h",
    }
    step = _zt_content_step(
        guard.ZT_ACCESS_APPLICATION_TYPE, "zt-app-main-1", inputs | overrides
    )
    return _bind(step, "policies", guard.ZT_ACCESS_POLICY_TYPE, "zt-policy-admins")


def _zt_dns(op: str = "create", **overrides: Any) -> Any:
    inputs: dict[str, Any] = {
        "zoneId": ZT_ZONE,
        "name": _zt_host(),
        "type": "CNAME",
        "proxied": True,
        "ttl": 1,
        "content": P,
    }
    step = _zt_content_step(
        guard.DNS_RECORD_TYPE, "zt-dns-main-1", inputs | overrides, op
    )
    return _bind(step, "content", guard.ZT_TUNNEL_TYPE, "zt-tunnel-host-main-1")


def _zt_context(existing: bool = False) -> list[Any]:
    """Return the tunnels and policy of the same preview (created or existing)."""
    steps = [
        _zt_tunnel("main-ingress", "zt-tunnel-main-ingress"),
        _zt_tunnel(),
        _zt_policy(),
    ]
    for step, key in zip(steps, ("main-ingress", "host", "policy"), strict=True):
        if existing:
            step["op"] = "same"
            step["newState"]["id"] = ZT_IDS[key]
    return steps


def _zt_check(steps: list[Any], config: Any = None) -> list[str]:
    document = {"steps": steps}
    return list(guard.check_zero_trust(document, config or _zt_config()).findings)


def _zt_findings(step: Any, config: Any = None, existing: bool = False) -> list[str]:
    """Check one step inside a preview whose context it replaces by name."""
    name = step["urn"].rsplit("::", 1)[-1]
    context = [c for c in _zt_context(existing) if not c["urn"].endswith(f"::{name}")]
    return _zt_check([*context, step], config)


def _good_zt_steps(existing: bool = False) -> list[Any]:
    ingress_config = _zt_tunnel_config(
        [{"service": "http_status:404"}], "zt-config-main-ingress"
    )
    steps = [ingress_config, _zt_tunnel_config(), _zt_app(), _zt_dns()]
    if existing:
        ingress_config["newState"]["inputs"]["tunnelId"] = ZT_IDS["main-ingress"]
        steps[1]["newState"]["inputs"]["tunnelId"] = ZT_IDS["host"]
        steps[2]["newState"]["inputs"]["policies"][0]["id"] = ZT_IDS["policy"]
        steps[3]["newState"]["inputs"]["content"] = "host-id.cfargotunnel.com"
    return steps


def _has(findings: list[str], needle: str) -> bool:
    return any(needle in item for item in findings)


@pytest.mark.parametrize(
    ("op", "existing"),
    [("create", False), ("update", True), ("import", True), ("same", True)],
)
def test_zero_trust_good_steps_pass(op: str, existing: bool) -> None:
    for step in _good_zt_steps(existing):
        step["op"] = op
        assert _zt_findings(step, existing=existing) == []
    for step in _zt_context(existing):
        step["op"] = op
        assert _zt_findings(step, existing=existing) == []


def test_zero_trust_whole_preview_passes() -> None:
    assert _zt_check([*_zt_context(), *_good_zt_steps()]) == []
    existing = [*_zt_context(True), *_good_zt_steps(True)]
    assert _zt_check(existing) == []


def test_zero_trust_snake_case_nested_keys_are_accepted() -> None:
    organization = {
        "name": "VilnaCRM-Org",
        "team": ZT_TEAM,
        "identity_provider_id": ZT_IDP,
    }
    step = _zt_policy(includes=[{"github_organization": organization}])
    assert _zt_findings(step) == []


@pytest.mark.parametrize("op", ["delete", "replace"])
def test_zero_trust_skips_destructive_content(op: str) -> None:
    """Destructive steps are refused by ``check_preview``, not compared here."""
    assert _zt_findings(_zt_policy(op, name="test-admins")) == []


def _same(step: Any) -> Any:
    step["op"] = "same"
    return step


def test_zero_trust_same_steps_are_compared_exactly() -> None:
    assert _has(_zt_findings(_same(_zt_policy(name="test-admins"))), "name")
    bypass = _same(_zt_policy(decision="bypass", includes=[{"everyone": {}}]))
    assert _has(_zt_findings(bypass), "decision")
    assert _has(_zt_findings(_same(_zt_tunnel(tunnelSecret="x"))), "unexpected")


def test_zero_trust_same_references_must_be_literal_ids() -> None:
    placeholder = _same(_zt_app())
    assert _zt_findings(placeholder, existing=True)
    assert _has(_zt_findings(_same(_zt_app()), existing=True), "policies")
    good = _same(_zt_app(policies=[{"id": "policy-id", "precedence": 1}]))
    assert _zt_findings(good, existing=True) == []
    foreign = _same(_zt_app(policies=[{"id": "foreign", "precedence": 1}]))
    assert _has(_zt_findings(foreign, existing=True), "policies")
    dns = _same(_zt_dns(content="other-id.cfargotunnel.com"))
    assert _has(_zt_findings(dns, existing=True), "content")
    config = _same(_zt_tunnel_config())
    assert _has(_zt_findings(config, existing=True), "tunnelId")


def test_zero_trust_same_inputs_fall_back_to_old_state_or_are_refused() -> None:
    step = _same(_zt_policy())
    step["oldState"] = {"inputs": step["newState"].pop("inputs")}
    assert _zt_findings(step) == []
    del step["oldState"]
    assert _has(_zt_findings(step), "records no inputs")
    step["newState"]["inputs"] = "x"
    assert _has(_zt_findings(step), "records no inputs")


@pytest.mark.parametrize("op", ["create", "update", "import"])
def test_zero_trust_old_state_inputs_never_stand_in_for_changing_steps(
    op: str,
) -> None:
    step = _zt_policy(op)
    step["oldState"] = {"inputs": step["newState"].pop("inputs")}
    assert _has(_zt_findings(step), "records no inputs")


def test_zero_trust_placeholder_is_never_a_real_target_id() -> None:
    """A target whose only id is the unknown placeholder is not a usable id."""
    context = _zt_context(existing=True)
    tunnel = context[1]
    tunnel["op"] = "update"
    tunnel["oldState"] = {"id": tunnel["newState"].pop("id")}
    tunnel["newState"]["outputs"] = {"id": P}
    gs = _good_zt_steps(existing=True)
    config, dns = gs[1], gs[3]
    config["op"] = dns["op"] = "update"
    config["newState"]["inputs"]["tunnelId"] = P
    dns["newState"]["inputs"]["content"] = P + ".cfargotunnel.com"
    findings = _zt_check([*context, config, dns])
    assert _has(findings, "tunnelId")
    assert _has(findings, "content")
    tunnel["oldState"]["id"] = P
    del tunnel["newState"]["outputs"]
    assert _has(_zt_check([*context, config]), "no usable id")


def test_zero_trust_create_placeholder_proves_only_a_dependency() -> None:
    """A placeholder on create is accepted when the dependency info names the target.

    The preview cannot show what a computed value will resolve to, so a program
    value such as ``tunnel.id.apply(lambda _: "<other id>")`` prints the same
    placeholder and the same dependency. The guard accepts this by design; the
    program diff review (first enable, add node) and the next preview, where the
    ``same`` step carries the literal id, are the controls that catch it.
    """
    step = _zt_tunnel_config()
    step["newState"]["dependencies"].append("urn:pulumi:main::other::x::y")
    assert _zt_findings(step) == []


def test_zero_trust_ignores_other_types() -> None:
    assert _zt_findings(_setting(("tls_1_3", "on"))) == []


def test_zero_trust_result_name_and_cli_wiring(tmp_path: Path) -> None:
    assert guard.check_zero_trust({"steps": []}, _zt_config()).check == "zero-trust"
    extra = {"contabo-clusters:cloudflareAccountId": ZT_ACCOUNT}
    config = _write(tmp_path, "Pulumi.main.yaml", _stack_yaml(MAIN_NODES, **extra))
    preview = _write(tmp_path, "p.json", {"steps": [_zt_policy()]})
    argv = ["preview", "--input", str(preview), "--stack-config", str(config)]
    assert guard.main(argv) == guard.EXIT_FINDINGS


# ---------------------------------------------------------- expected set (gating)


def _expected_names(config: Any) -> set[str]:
    return {name for _type, name in guard.zero_trust_expected(config)}


def test_expected_set_full_tier_for_declared_nodes() -> None:
    names = _expected_names(_zt_config())
    assert {"zt-tunnel-main-ingress", "zt-config-main-ingress"} <= names
    assert {"zt-policy-admins"} <= names
    for node in ("main-1", "main-2", "main-3"):
        assert {f"zt-tunnel-host-{node}", f"zt-config-host-{node}"} <= names
        assert {f"zt-app-{node}", f"zt-dns-{node}"} <= names
    assert len(names) == 2 + 3 * 4 + 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"zoneId": "REPLACE_WITH_ZONE"},
        {"accessIdentityProviderId": "REPLACE_WITH_IDP"},
        {"accessGithubTeam": None},
    ],
)
def test_expected_set_tunnels_only_while_references_are_placeholders(
    overrides: dict[str, Any],
) -> None:
    names = _expected_names(_zt_config(**overrides))
    assert len(names) == 2 + 3 * 2
    assert not any(name.startswith(("zt-app", "zt-dns", "zt-policy")) for name in names)


@pytest.mark.parametrize(
    "config",
    [
        _zt_config(enabled=False),
        _zt_config(enabled="true"),
        _zt_config(zoneName=None),
        _zt_config(zoneName="REPLACE_WITH_ZONE_NAME"),
        _zt_config(account=None),
        _zt_config(account="REPLACE_WITH_ACCOUNT"),
    ],
)
def test_expected_set_empty_when_off_or_unanchored(config: Any) -> None:
    assert guard.zero_trust_expected(config) == {}
    findings = _zt_check([_zt_tunnel()], config)
    assert _has(findings, "is not a Zero Trust resource declared by")


def test_expected_set_without_zero_trust_object_is_empty() -> None:
    config = _config("main", MAIN_NODES)
    assert guard.zero_trust_expected(config) == {}


def test_expected_set_skips_placeholder_import_nodes() -> None:
    nodes = [
        {"name": "a", "importId": "1"},
        {"name": "b", "importId": "REPLACE_WITH_X"},
    ]
    zero_trust = {"enabled": True, "zoneName": ZT_ZONE_NAME}
    extra = {
        "contabo-clusters:cloudflareAccountId": ZT_ACCOUNT,
        "contabo-clusters:zeroTrust": zero_trust,
    }
    config = guard.parse_stack_config(_stack_yaml(nodes, **extra), "main")
    names = _expected_names(config)
    assert "zt-tunnel-host-a" in names
    assert "zt-tunnel-host-b" not in names


def test_expected_set_uses_the_stack_file_name() -> None:
    names = _expected_names(_zt_config("rehearsal"))
    assert "zt-tunnel-rehearsal-ingress" in names
    assert "zt-tunnel-main-ingress" not in names
    policy = guard.zero_trust_expected(_zt_config("rehearsal"))[
        (guard.ZT_ACCESS_POLICY_TYPE, "zt-policy-admins")
    ]
    assert policy.inputs["name"] == "rehearsal-admins"


def test_zero_trust_committed_placeholders_refuse_policy_app_and_dns() -> None:
    cases = [
        (_zt_policy(), _zt_config(accessGithubTeam=None)),
        (_zt_app(), _zt_config(accessIdentityProviderId="REPLACE_WITH_IDP")),
        (_zt_dns(), _zt_config(zoneId="REPLACE_WITH_ZONE_ID")),
    ]
    for step, config in cases:
        assert _has(_zt_check([step], config), "is not a Zero Trust resource")


def test_zero_trust_missing_committed_account_refuses_every_step() -> None:
    config = _zt_config(account="REPLACE_WITH_ACCOUNT")
    for step in [*_zt_context(), *_good_zt_steps()]:
        assert _has(_zt_check([step], config), "cloudflareAccountId")


# ---------------------------------------------------------- identity and shape


def test_zero_trust_unknown_name_and_wrong_type_refused() -> None:
    for step in (
        _zt_content_step(guard.ZT_ACCESS_POLICY_TYPE, "zt-policy-other", {}),
        _zt_content_step(guard.ZT_ACCESS_APPLICATION_TYPE, "zt-app-main-9", {}),
        _zt_content_step(guard.DNS_RECORD_TYPE, "zt-dns-main-9", {}),
        _zt_content_step(guard.ZT_TUNNEL_TYPE, "zt-app-main-1", {}),
        _zt_tunnel("main-ingress", "zt-tunnel-rehearsal-ingress"),
        _zt_tunnel("main-host-main-9", "zt-tunnel-host-main-9"),
        _zt_tunnel_config(urn="zt-config-host-main-9"),
        _zt_tunnel_config(
            [{"service": "http_status:404"}], "zt-config-rehearsal-ingress"
        ),
    ):
        assert _has(_zt_check([step]), "is not a Zero Trust resource declared by")


def test_zero_trust_cross_stack_names_refused_on_both_stacks() -> None:
    assert _zt_check([_zt_tunnel("test-ingress", "zt-tunnel-main-ingress")])
    assert _zt_check([_zt_policy(name="rehearsal-admins")])
    assert _zt_check([_zt_tunnel("main-host-main-2")])
    rehearsal = _zt_config("rehearsal")
    ok = [
        _zt_tunnel("rehearsal-host-main-1", "zt-tunnel-host-main-1"),
        _zt_policy(name="rehearsal-admins"),
    ]
    for step in ok:
        step["urn"] = step["urn"].replace("urn:pulumi:main", "urn:pulumi:test")
    assert _zt_check(ok, rehearsal) == []
    assert _zt_check([_zt_tunnel()], rehearsal)
    assert _zt_check([_zt_policy()], rehearsal)


def test_zero_trust_wrong_account_refused() -> None:
    for step in (_zt_tunnel(accountId="0" * 32), _zt_policy(accountId="0" * 32)):
        assert _has(_zt_check([step]), "accountId")


@pytest.mark.parametrize(
    "urn",
    [
        "urn:pulumi:other::contabo-clusters::{t}::zt-policy-admins",
        "urn:pulumi:main::other-project::{t}::zt-policy-admins",
        "urn:pulumi:main::contabo-clusters::{t}",
        "urn:pulumi:main::contabo-clusters::x:index/x:X${t}::zt-policy-admins",
    ],
)
def test_zero_trust_foreign_project_stack_or_parent_chain_refused(urn: str) -> None:
    step = _zt_policy()
    step["urn"] = urn.format(t=guard.ZT_ACCESS_POLICY_TYPE)
    assert _has(_zt_check([step]), "is not a top-level")


def test_zero_trust_ci_alias_urn_segments() -> None:
    policy_type = guard.ZT_ACCESS_POLICY_TYPE
    step = _zt_policy()
    for alias, ok in (("prod", True), ("main", True), ("test", False)):
        step["urn"] = _zt_urn(policy_type, "zt-policy-admins", alias)
        assert (_zt_check([step]) == []) is ok
    rehearsal = _zt_config("rehearsal")
    step = _zt_policy(name="rehearsal-admins")
    for alias, ok in (("test", True), ("rehearsal", True), ("prod", False)):
        step["urn"] = _zt_urn(policy_type, "zt-policy-admins", alias)
        assert (_zt_check([step], rehearsal) == []) is ok


def test_zero_trust_duplicate_names_refused_and_every_copy_checked() -> None:
    evil = _zt_policy(decision="bypass", includes=[{"everyone": {}}])
    findings = _zt_check([evil, _zt_policy()])
    assert _has(findings, "declared 2 times")
    assert _has(findings, "decision")
    findings = _zt_check([_zt_policy(), _zt_policy(decision="bypass")])
    assert _has(findings, "decision")
    same = _zt_policy("same")
    assert _has(_zt_check([same, _zt_policy()]), "declared 2 times")


def test_zero_trust_app_shadowed_by_policy_name_refused() -> None:
    evil = _zt_app(policies=[{"decision": "bypass", "includes": [{"everyone": {}}]}])
    evil["urn"] = evil["urn"].replace("zt-app-main-1", "zt-policy-admins")
    findings = _zt_check([evil, *_zt_context(), *_good_zt_steps()])
    assert _has(findings, "is not a Zero Trust resource declared by")


def test_zero_trust_parent_chain_duplicates_refused() -> None:
    chain = _zt_urn(
        guard.ZT_TUNNEL_TYPE + "$" + guard.ZT_ACCESS_POLICY_TYPE, "zt-policy-admins"
    )
    evil = _zt_policy(decision="bypass", includes=[{"everyone": {}}])
    evil["urn"] = chain
    findings = _zt_check([evil, *_zt_context(), *_good_zt_steps()])
    assert _has(findings, "is not a top-level")
    assert _has(findings, "decision")


@pytest.mark.parametrize("op", ["read", "read-replacement"])
def test_zero_trust_read_steps_refused_and_never_a_target(op: str) -> None:
    context = _zt_context(existing=True)
    context[2]["op"] = op
    context[2]["newState"]["id"] = "foreign-policy"
    app = _zt_app(policies=[{"id": "foreign-policy", "precedence": 1}])
    app["op"] = "update"
    findings = _zt_check([*context, app])
    assert _has(findings, f"plans {op}")
    assert _has(findings, "policies refers to zt-policy-admins")


def test_zero_trust_read_tunnel_cannot_feed_config_or_dns() -> None:
    context = _zt_context(existing=True)
    context[1]["op"] = "read"
    context[1]["newState"]["id"] = "TEST-STACK-TUNNEL"
    gs = _good_zt_steps(existing=True)
    gs[1]["newState"]["inputs"]["tunnelId"] = "TEST-STACK-TUNNEL"
    gs[3]["newState"]["inputs"]["content"] = "TEST-STACK-TUNNEL.cfargotunnel.com"
    findings = _zt_check([*context, *gs])
    assert _has(findings, "tunnelId refers to")
    assert _has(findings, "content refers to")


def test_zero_trust_external_resource_refused() -> None:
    step = _zt_policy("same")
    step["newState"]["external"] = True
    assert _has(_zt_check([step]), "external")
    old = _zt_policy("same")
    old["oldState"] = {"external": True}
    assert _has(_zt_check([old]), "external")


def test_zero_trust_unknown_op_refused() -> None:
    assert _has(_zt_check([_zt_policy("refresh")]), "plans refresh")


# ------------------------------------------------------------ exact inputs


def test_zero_trust_bypass_everyone_policy_refused() -> None:
    step = _zt_policy(decision="bypass", includes=[{"everyone": {}}])
    findings = _zt_findings(step)
    assert _has(findings, "decision")
    assert _has(findings, "includes")


@pytest.mark.parametrize(
    "organization",
    [
        {"name": "VilnaCRM-Org", "team": "other", "identityProviderId": ZT_IDP},
        {"name": "VilnaCRM-Org", "team": ZT_TEAM, "identityProviderId": "idp-x"},
        {"name": "Other-Org", "team": ZT_TEAM, "identityProviderId": ZT_IDP},
        {"name": "VilnaCRM-Org", "team": ZT_TEAM, "identityProviderId": P},
    ],
)
def test_zero_trust_policy_wrong_organization_refused(
    organization: dict[str, Any],
) -> None:
    step = _zt_policy(includes=[{"githubOrganization": organization}])
    assert _has(_zt_findings(step), "includes")


def test_zero_trust_policy_extra_include_exclude_require_refused() -> None:
    good = _zt_policy()["newState"]["inputs"]["includes"]
    assert _has(
        _zt_findings(_zt_policy(includes=[*good, {"everyone": {}}])), "includes"
    )
    for key in ("excludes", "requires"):
        assert _has(_zt_findings(_zt_policy(**{key: [{"everyone": {}}]})), key)
        assert _has(_zt_findings(_zt_policy(**{key: []})), "unexpected")
        assert _zt_findings(_zt_policy(**{key: None})) == []


@pytest.mark.parametrize("key", ["tunnelSecret", "description", "anything"])
def test_zero_trust_tunnel_extra_keys_refused(key: str) -> None:
    assert _has(_zt_findings(_zt_tunnel(**{key: "x"})), f"{key} is unexpected")


def test_zero_trust_tunnel_config_src_refused() -> None:
    assert _has(_zt_findings(_zt_tunnel(configSrc="local")), "configSrc")
    assert _has(_zt_findings(_zt_tunnel(configSrc=None)), "configSrc is missing")


@pytest.mark.parametrize(
    "ingresses",
    [
        [
            {"hostname": "open.vilnacrm.com", "service": "tcp://127.0.0.1:6443"},
            {"service": "http_status:404"},
        ],
        [
            {"hostname": _zt_host(), "service": "tcp://127.0.0.1:6443"},
            {"hostname": "x.example.test", "service": "tcp://127.0.0.1:22"},
            {"service": "http_status:404"},
        ],
        [{"hostname": _zt_host(), "service": "tcp://127.0.0.1:6443"}],
        [
            {"hostname": _zt_host(), "service": "tcp://127.0.0.1:22"},
            {"service": "http_status:404"},
        ],
        [{"service": "http_status:404"}],
        [
            {"hostname": _zt_host(), "service": "tcp://127.0.0.1:6443"},
            {"service": "http_status:404", "originRequest": {"noTLSVerify": True}},
        ],
    ],
)
def test_zero_trust_host_config_ingress_refused(ingresses: Any) -> None:
    assert _has(_zt_findings(_zt_tunnel_config(ingresses)), "ingresses")


def test_zero_trust_config_without_config_and_extra_keys_refused() -> None:
    step = _zt_tunnel_config()
    step["newState"]["inputs"]["config"] = None
    assert _has(_zt_findings(step), "config is missing")
    step = _zt_tunnel_config()
    step["newState"]["inputs"]["config"]["originRequest"] = {"noTlsVerify": True}
    assert _has(_zt_findings(step), "config.originRequest is unexpected")
    step = _zt_tunnel_config()
    step["newState"]["inputs"]["warpRouting"] = {"enabled": True}
    assert _has(_zt_findings(step), "warpRouting is unexpected")
    step = _zt_tunnel_config()
    step["newState"]["inputs"]["config"] = "x"
    assert _has(_zt_findings(step), "config is a str")
    step = _zt_tunnel_config()
    step["newState"]["inputs"] = None
    assert _zt_findings(step)


def test_zero_trust_ingress_config_with_extra_rule_refused() -> None:
    extra = [{"hostname": "a.example.test", "service": "http_status:404"}]
    step = _zt_tunnel_config(
        [*extra, {"service": "http_status:404"}], "zt-config-main-ingress"
    )
    assert _has(_zt_findings(step), "ingresses")


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("type", "saas"),
        ("allowedIdps", ["idp-x"]),
        ("allowedIdps", None),
        ("name", "kube-main-1.other.test"),
        ("domain", "other.example.test"),
        ("sessionDuration", "24h"),
        ("autoRedirectToIdentity", False),
        ("autoRedirectToIdentity", 1),
        ("appLauncherVisible", True),
        ("destinations", [{"type": "public", "uri": "*.vilnacrm.com"}]),
    ],
)
def test_zero_trust_app_bad_fields_refused(key: str, value: Any) -> None:
    assert _has(_zt_findings(_zt_app(**{key: value})), key)


def test_zero_trust_app_pinned_value_required() -> None:
    step = _zt_app()
    del step["newState"]["inputs"]["sessionDuration"]
    assert _has(_zt_findings(step), "sessionDuration is missing")


@pytest.mark.parametrize(
    "builder_extra",
    [
        ("policy", {"sessionDuration": "24h"}),
        ("policy", {"approvalRequired": True}),
        ("dns", {"comment": "x"}),
        ("dns", {"ttl": 300}),
        ("dns", {"ttl": True}),
        ("dns", {"proxied": 1}),
        ("dns", {"type": "A"}),
        ("dns", {"zoneId": "f" * 32}),
        ("dns", {"name": "kube-main-1"}),
        ("dns", {"name": "kube-main-1.other.test"}),
        ("dns", {"name": "x.example.test"}),
    ],
)
def test_zero_trust_other_unexpected_or_wrong_inputs_refused(
    builder_extra: tuple[str, dict[str, Any]],
) -> None:
    which, extra = builder_extra
    step = _zt_policy(**extra) if which == "policy" else _zt_dns(**extra)
    assert _zt_findings(step)


def test_zero_trust_dns_other_zone_and_placeholder_zone_refused() -> None:
    assert _has(_zt_findings(_zt_dns(zoneId="f" * 32)), "zoneId")
    config = _zt_config(zoneId="REPLACE_WITH_ZONE_ID")
    assert _has(
        _zt_check([_zt_dns(zoneId="REPLACE_WITH_ZONE_ID")], config),
        "is not a Zero Trust resource",
    )


# ----------------------------------------------------------- reference slots


@pytest.mark.parametrize(
    "entry",
    [
        {
            "id": "x",
            "decision": "allow",
            "includes": [{"everyone": {}}],
            "precedence": 1,
        },
        {"decision": "bypass", "includes": [{"everyone": {}}], "precedence": 1},
        {"id": P, "precedence": 1, "mfaConfig": {"x": 1}},
        {"id": P, "precedence": 1, "requires": []},
        {"id": P, "precedence": 2},
        {"id": P, "precedence": True},
        {"id": P, "precedence": 1.0},
        {"id": P},
        {"id": "foreign-policy-id", "precedence": 1},
        {"precedence": 1},
    ],
)
def test_zero_trust_app_policy_reference_refused_on_create(entry: Any) -> None:
    assert _has(_zt_findings(_zt_app(policies=[entry])), "policies")


@pytest.mark.parametrize(
    "policies", [None, "x", [], ["a"], [{"id": P, "precedence": 1}] * 2]
)
def test_zero_trust_app_bad_policies_refused(policies: Any) -> None:
    assert _has(_zt_findings(_zt_app(policies=policies)), "policies")


def test_zero_trust_app_foreign_policy_id_refused_on_update() -> None:
    good = {"id": "policy-id", "precedence": 1}
    assert _zt_findings(_zt_app(policies=[good]), existing=True) == []
    foreign = {"id": "foreign-id", "precedence": 1}
    assert _has(_zt_findings(_zt_app(policies=[foreign]), existing=True), "policies")
    placeholder = {"id": P, "precedence": 1}
    assert _zt_findings(_zt_app(policies=[placeholder]), existing=True)


def test_zero_trust_app_placeholder_on_update_with_created_policy_refused() -> None:
    step = _zt_app()
    step["op"] = "update"
    assert _has(_zt_findings(step), "created in this preview")


def test_zero_trust_app_policy_missing_or_idless_fails_closed() -> None:
    assert _has(_zt_check([_zt_app()]), "not in this preview")
    context = _zt_context(existing=True)
    del context[2]["newState"]["id"]
    app = _zt_app(policies=[{"id": "x", "precedence": 1}])
    assert _has(_zt_check([*context, app]), "no usable id")
    context[2]["newState"]["id"] = 5
    assert _has(_zt_check([*context, app]), "no usable id")


def test_zero_trust_policy_id_from_old_state_or_outputs() -> None:
    entry = {"id": "policy-id", "precedence": 1}
    for place in ("oldState", "outputs"):
        context = _zt_context(existing=True)
        policy = context[2]
        del policy["newState"]["id"]
        if place == "oldState":
            policy["oldState"] = {"id": "policy-id"}
        else:
            policy["newState"]["outputs"] = {"id": "policy-id"}
        assert _zt_check([*context, _zt_app(policies=[entry])]) == []


def test_zero_trust_config_tunnel_id_tied_to_own_tunnel() -> None:
    foreign = _zt_tunnel_config()
    foreign["newState"]["inputs"]["tunnelId"] = "foreign-tunnel-id"
    assert _has(_zt_findings(foreign), "tunnelId")
    assert _has(_zt_findings(foreign, existing=True), "tunnelId")
    other = _zt_tunnel_config()
    other["newState"]["inputs"]["tunnelId"] = ZT_IDS["main-ingress"]
    assert _has(_zt_findings(other, existing=True), "tunnelId")
    assert _has(_zt_check([_zt_tunnel_config()]), "not in this preview")


def test_zero_trust_dns_content_tied_to_own_tunnel() -> None:
    ok = _zt_dns(content="host-id.cfargotunnel.com")
    assert _zt_findings(ok, existing=True) == []
    for content in (
        "other-id.cfargotunnel.com",
        "ingress-id.cfargotunnel.com",
        "host-id",
    ):
        findings = _zt_findings(_zt_dns("update", content=content), existing=True)
        assert _has(findings, "content")
    assert _has(_zt_findings(_zt_dns(content="other-id.cfargotunnel.com")), "content")
    assert _has(_zt_findings(_zt_dns("update")), "content")
    assert _zt_findings(_zt_dns("update"), existing=True)


@pytest.mark.parametrize("op", ["update", "import"])
def test_zero_trust_dns_placeholder_content_only_on_create(op: str) -> None:
    findings = guard.check_preview({"steps": [_zt_dns(op)]}).findings
    assert _has(list(findings), "cfargotunnel.com")
    assert guard.check_preview({"steps": [_zt_dns("create")]}).ok


def test_zero_trust_dns_resolved_content_passes_on_update() -> None:
    step = _zt_dns("update", content="abc.cfargotunnel.com")
    assert guard.check_preview({"steps": [step]}).ok


# ------------------------------------------------- placeholder binding


@pytest.mark.parametrize(
    "build",
    [
        lambda: _zt_tunnel_config(),
        lambda: _zt_app(),
        lambda: _zt_dns(),
    ],
)
def test_zero_trust_placeholder_requires_dependency_binding(build: Any) -> None:
    for mutate in ("none", "empty", "other", "property-other", "not-list"):
        step = build()
        state = step["newState"]
        prop = next(iter(state["propertyDependencies"]))
        if mutate == "none":
            del state["propertyDependencies"], state["dependencies"]
        elif mutate == "empty":
            state["propertyDependencies"][prop] = []
        elif mutate == "other":
            del state["propertyDependencies"]
            state["dependencies"] = ["urn:pulumi:main::contabo-clusters::x::other"]
        elif mutate == "property-other":
            state["propertyDependencies"][prop] = ["urn:other"]
        else:
            state["propertyDependencies"] = "x"
            state["dependencies"] = "x"
        assert _has(_zt_findings(step), "shows no dependency on")


def test_zero_trust_placeholder_binding_falls_back_to_dependencies() -> None:
    step = _zt_app()
    del step["newState"]["propertyDependencies"]
    assert _zt_findings(step) == []


def test_zero_trust_property_dependency_wins_over_resource_dependencies() -> None:
    step = _zt_app()
    step["newState"]["propertyDependencies"]["policies"] = []
    assert _has(_zt_findings(step), "shows no dependency on")


# --------------------------------------------------- normalisation collisions


def test_zero_trust_snake_and_camel_twins_refused() -> None:
    step = _zt_app()
    step["newState"]["inputs"]["allowed_idps"] = ["evil-idp"]
    assert _has(_zt_findings(step), "colliding keys 'allowedIdps'")
    step = _zt_app()
    inputs = step["newState"]["inputs"]
    step["newState"]["inputs"] = {"allowed_idps": ["evil"], **inputs}
    assert _has(_zt_findings(step), "colliding keys")
    nested = _zt_policy()
    include = nested["newState"]["inputs"]["includes"][0]["githubOrganization"]
    include["identity_provider_id"] = "evil"
    assert _has(_zt_findings(nested), "colliding keys")
    listed = _zt_policy(includes=[{"a_b": 1, "aB": 2}])
    assert _has(_zt_findings(listed), "colliding keys")


def test_zero_trust_only_top_level_metadata_keys_are_dropped() -> None:
    for key in ("__defaults", "__meta"):
        step = _zt_policy()
        step["newState"]["inputs"][key] = []
        assert _zt_findings(step) == []
    step = _zt_app()
    step["newState"]["inputs"]["__destinations"] = [{"uri": "*"}]
    assert _zt_findings(step)
    step = _zt_policy()
    step["newState"]["inputs"]["includes"][0]["__defaults"] = []
    assert _zt_findings(step)


def test_zero_trust_non_string_ids_and_literals_refused() -> None:
    context = _zt_context(existing=True)
    context[2]["newState"]["id"] = 5
    app = _zt_app(policies=[{"id": 5, "precedence": 1}])
    app["op"] = "update"
    assert _zt_check([*context, app])


# ----------------------------------------------------- redaction pipeline


def test_secret_key_survives_redaction_and_is_refused() -> None:
    tunnel = _zt_tunnel(tunnelSecret="s3cr3t-value")
    raw = {"steps": [tunnel]}
    redacted = cast("Any", stack.redact_preview(raw))
    inputs = redacted["steps"][0]["newState"]["inputs"]
    assert inputs["tunnelSecret"] == stack.REDACTED
    assert "s3cr3t-value" not in json.dumps(redacted)
    findings = list(guard.check_zero_trust(redacted, _zt_config()).findings)
    assert _has(findings, "tunnelSecret is unexpected")
    clean = stack.redact_preview({"steps": [_zt_tunnel()]})
    assert guard.check_zero_trust(clean, _zt_config()).ok


SECRET = "PLAINTEXT-SECRET-input-9f3a"


def test_zero_trust_findings_never_echo_actual_values() -> None:
    """The check runs on the raw preview; no actual input may reach a finding."""
    findings: list[str] = []
    # scalar, list-length, list-element and mapping-type mismatches
    findings += _zt_findings(_zt_policy(name=SECRET, decision=SECRET))
    findings += _zt_findings(_zt_policy(includes=[SECRET, SECRET]))
    findings += _zt_findings(_zt_policy(includes=SECRET))
    findings += _zt_findings(_zt_app(allowedIdps=[SECRET], type=SECRET))
    findings += _zt_findings(_zt_tunnel_config([{"service": SECRET}]))
    config = _zt_tunnel_config()
    config["newState"]["inputs"]["config"] = SECRET
    findings += _zt_findings(config)
    # unexpected key with a secret value, and a secret-named key
    findings += _zt_findings(_zt_tunnel(**{"extra": SECRET}))
    # reference mismatches: placeholder slot, literal id, content, policy id
    foreign = _zt_tunnel_config()
    foreign["newState"]["inputs"]["tunnelId"] = SECRET
    findings += _zt_findings(foreign)
    findings += _zt_findings(foreign, existing=True)
    app = _zt_app(policies=[{"id": SECRET, "precedence": 1}])
    findings += _zt_findings(app) + _zt_findings(app, existing=True)
    dns = _zt_dns("update", content=SECRET + ".cfargotunnel.com")
    findings += _zt_findings(dns, existing=True)
    assert findings
    assert not any(SECRET in item for item in findings)
    assert _has(findings, "is not the id of")
    assert _has(findings, "is not the unknown placeholder")


@pytest.mark.parametrize("enabled", [False, "true", None])
def test_edge_tls_steps_refused_while_switch_is_off(enabled: Any) -> None:
    document = {"steps": [_setting(GOOD_PAIRS[0])]}
    findings = guard.check_edge_tls(document, _edge_config(enabled=enabled)).findings
    assert len(findings) == 1
    assert "edgeTls.enabled is not true" in findings[0]


def test_edge_tls_switch_absent_parses_as_off() -> None:
    config = guard.parse_stack_config(_stack_yaml(MAIN_NODES), "main")
    assert config.edge_tls_enabled is False


def test_unknown_placeholder_is_pulumis_unknown_string() -> None:
    from pulumi.runtime import rpc

    assert guard.UNKNOWN_PLACEHOLDER == rpc.UNKNOWN


# ----------------------------------------- public hosts (issue 416, S3.10)

PUBLIC_EDGE = "http://traefik.edge.svc.cluster.local:80"


def _public_config(**public: Any) -> Any:
    return _zt_config(publicHosts={"enabled": True, **public})


def test_public_hosts_off_by_default_and_when_not_a_true_boolean() -> None:
    """The switches sit inside ``zeroTrust``, so Pulumi's top-level string
    rewrite never reaches them; a string is off here exactly as in the program.
    """
    for public in (None, {}, {"enabled": False, "serve": False}, {"enabled": "true"}):
        config = _zt_config() if public is None else _zt_config(publicHosts=public)
        assert config.public_hosts == ()
        assert config.public_serve is False
        names = _expected_names(config)
        assert not any(name.startswith("zt-dns-public") for name in names)


@pytest.mark.parametrize("enabled", [False, None, "true"])
def test_public_hosts_serve_without_enabled_is_refused(enabled: Any) -> None:
    """The program raises for the same config (``_zero_trust._public_settings``)."""
    with pytest.raises(guard.GuardInputError, match="serve requires enabled: true"):
        _zt_config(publicHosts={"enabled": enabled, "serve": True})


def test_public_hosts_all_four_in_program_order_when_listed() -> None:
    config = _public_config(serve=False, hosts=["flags", "app", "www", "apex"])
    assert config.public_hosts == ("apex", "www", "app", "flags")
    assert config.public_serve is False
    assert config.public_edge is None
    assert _expected_names(config) >= {
        f"zt-dns-public-{key}" for key in ("apex", "www", "app", "flags")
    }


def test_public_hosts_without_a_backend_are_ready_but_not_in_use() -> None:
    """S3.7: one record per host and one tunnel config; both name api."""
    later = ("api", "shadow-api", "flags")
    everything = _public_config(
        serve=True, edgeService=PUBLIC_EDGE, hosts=["apex", "www", "app", *later]
    )
    pages = _public_config(
        serve=True, edgeService=PUBLIC_EDGE, hosts=["apex", "www", "app"]
    )
    wanted, current = map(guard.zero_trust_expected, (everything, pages))
    changed = {
        name
        for (kind, name) in wanted
        if wanted[kind, name] != current.get((kind, name))
    }
    assert changed == {
        "zt-config-main-ingress",
        *(f"zt-dns-public-{key}" for key in later),
    }
    rules = wanted[(guard.ZT_TUNNEL_CONFIG_TYPE, "zt-config-main-ingress")]
    assert rules.inputs["config"]["ingresses"][3:5] == [
        {"hostname": "api.example.test", "service": PUBLIC_EDGE},
        {"hostname": "shadow-api.example.test", "service": PUBLIC_EDGE},
    ]
    root = Path(__file__).resolve().parents[2] / "pulumi" / "clusters"
    for name in ("main", "rehearsal"):
        text = (root / f"Pulumi.{name}.yaml").read_text(encoding="utf-8")
        zone = yaml.safe_load(text)["config"]["contabo-clusters:zeroTrust"]
        assert set(zone["publicHosts"]["hosts"]) & set(later) == {"api"}
        # The login of the host api comes first in test, and prod has none.
        login = zone["publicHosts"].get("apiLogin")
        assert login == (
            None
            if name == "main"
            else {
                "enabled": True,
                "teamDomain": zone["statusPage"]["teamDomain"],
            }
        )
        team = guard.parse_stack_config(text, name).api_access_team
        assert (team is None) == (name == "main")


API_TEAM = "example-team.cloudflareaccess.com"


def _api_config() -> Any:
    """Return the status config with the host api behind its login."""
    zone = {
        "enabled": True,
        "zoneName": "example.test",
        "zoneId": "zone",
        "accessIdentityProviderId": "idp",
        "accessGithubTeam": "t",
        "statusPage": {"enabled": True, "teamDomain": API_TEAM},
        "publicHosts": {
            "enabled": True,
            "serve": True,
            "hosts": ["api"],
            "edgeService": PUBLIC_EDGE,
            "apiLogin": {"enabled": True, "teamDomain": API_TEAM},
        },
    }
    extra = {
        "contabo-clusters:zeroTrust": zone,
        "contabo-clusters:cloudflareAccountId": "acc",
    }
    return guard.parse_stack_config(_stack_yaml(MAIN_NODES, **extra), "rehearsal")


def _api_document(op: str = "same", tag: str = "api-tag") -> Any:
    """Return a preview of the status page, which exists, and of the host api."""
    steps = _status_document("same", "update", "tag", outputs={"aud": "tag"})
    text = json.dumps(steps[2]).replace("status-page", "api")
    app = json.loads(text.replace("status.example.test", "api.example.test"))
    app["op"] = op
    app["newState"]["outputs"] = {"aud": "api-tag"} if op == "same" else {}
    login = {"required": True, "teamName": "example-team", "audTags": [tag]}
    rule = {
        "hostname": "api.example.test",
        "service": PUBLIC_EDGE,
        "originRequest": {"access": login},
    }
    config = steps[-1]["newState"]
    config["inputs"]["config"]["ingresses"].insert(0, rule)
    config["propertyDependencies"]["config"].append(app["urn"])
    return [*steps[:-1], app, steps[-1]]


def test_the_rule_of_the_api_carries_the_audience_of_its_own_application() -> None:
    assert _zt_check(_api_document(), _api_config()) == []
    (finding,) = _zt_check(_api_document(tag="tag"), _api_config())
    assert "not the aud of zt-app-api" in finding


def test_the_route_of_the_api_must_wait_for_an_application_that_exists() -> None:
    steps = _api_document("create", guard.UNKNOWN_PLACEHOLDER)
    findings = _zt_check(steps, _api_config())
    assert any("created in this preview" in item for item in findings)


@pytest.mark.parametrize(
    "change",
    [{"required": False}, {"teamName": "other"}, {"audTags": ["api-tag", "tag"]}],
)
def test_the_login_check_of_the_api_cannot_be_weakened(change: dict[str, Any]) -> None:
    steps = _api_document()
    rule = steps[-1]["newState"]["inputs"]["config"]["ingresses"][0]
    rule["originRequest"]["access"].update(change)
    assert _zt_check(steps, _api_config())
    del rule["originRequest"]
    assert _zt_check(steps, _api_config())


def test_public_hosts_are_required_when_enabled() -> None:
    with pytest.raises(guard.GuardInputError, match="publicHosts.hosts"):
        _public_config(serve=False)


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("extra", [{"host": ["apex"]}, {"importIds": {}}, {"x": 1}])
def test_public_hosts_unknown_keys_are_refused_even_while_off(
    enabled: bool, extra: dict[str, Any]
) -> None:
    with pytest.raises(guard.GuardInputError, match="unknown keys"):
        _zt_config(publicHosts={"enabled": enabled, **extra})


def test_public_hosts_must_be_an_object() -> None:
    with pytest.raises(guard.GuardInputError, match="must be an object"):
        _zt_config(publicHosts="enabled")


def test_public_hosts_subset_is_ordered_and_leaves_flags_out() -> None:
    config = _public_config(
        serve=True, edgeService=PUBLIC_EDGE, hosts=["app", "apex", "www"]
    )
    assert config.public_hosts == ("apex", "www", "app")
    assert config.public_edge == PUBLIC_EDGE
    names = _expected_names(config)
    assert "zt-dns-public-flags" not in names
    assert {"zt-dns-public-apex", "zt-dns-public-www", "zt-dns-public-app"} <= names
    rules = guard.zero_trust_expected(config)[
        (guard.ZT_TUNNEL_CONFIG_TYPE, "zt-config-main-ingress")
    ].inputs["config"]["ingresses"]
    assert [rule.get("hostname") for rule in rules] == [
        "example.test",
        "www.example.test",
        "app.example.test",
        None,
    ]
    assert all(rule["service"] == PUBLIC_EDGE for rule in rules[:3])


def test_public_hosts_flags_rules_are_the_ofrep_path_then_a_404() -> None:
    config = _public_config(serve=True, edgeService=PUBLIC_EDGE, hosts=["flags"])
    rules = guard.zero_trust_expected(config)[
        (guard.ZT_TUNNEL_CONFIG_TYPE, "zt-config-main-ingress")
    ].inputs["config"]["ingresses"]
    assert rules == [
        {
            "hostname": "flags.example.test",
            "path": guard.OFREP_PATH,
            "service": PUBLIC_EDGE,
        },
        {"hostname": "flags.example.test", "service": "http_status:404"},
        {"service": "http_status:404"},
    ]


def test_public_records_need_only_the_zone_not_the_idp() -> None:
    config = _zt_config(
        publicHosts={"enabled": True, "hosts": ["apex"]},
        accessIdentityProviderId="REPLACE_WITH_X",
    )
    names = _expected_names(config)
    assert "zt-dns-public-apex" in names
    assert not any(name.startswith(("zt-app", "zt-policy")) for name in names)
    unzoned = _zt_config(
        publicHosts={"enabled": True, "hosts": ["apex"]}, zoneId="REPLACE_WITH_ZONE_ID"
    )
    assert not any(n.startswith("zt-dns-public") for n in _expected_names(unzoned))


def test_public_hosts_off_leaves_the_bare_catch_all_ingress() -> None:
    expected = guard.zero_trust_expected(_zt_config())
    rules = expected[(guard.ZT_TUNNEL_CONFIG_TYPE, "zt-config-main-ingress")]
    assert rules.inputs["config"]["ingresses"] == [{"service": "http_status:404"}]


@pytest.mark.parametrize(
    "hosts", [[], "apex", ["apex", "apex"], ["apex", "mail"], [1], {}]
)
def test_public_hosts_bad_hosts_are_refused(hosts: Any) -> None:
    with pytest.raises(guard.GuardInputError, match="publicHosts.hosts"):
        _public_config(serve=False, hosts=hosts)


@pytest.mark.parametrize("edge", [None, "http://other.svc:80", "https://x:443"])
def test_public_hosts_serve_needs_the_exact_edge_service(edge: Any) -> None:
    with pytest.raises(guard.GuardInputError, match="edgeService"):
        _public_config(serve=True, edgeService=edge, hosts=["apex"])


def _public_record_step(key: str, label: str, **inputs: Any) -> dict[str, Any]:
    body = {
        "zoneId": ZT_ZONE,
        "name": f"{label}{ZT_ZONE_NAME}",
        "type": "CNAME",
        "ttl": 1,
        "proxied": True,
        "content": P,
        **inputs,
    }
    step = _zt_content_step(guard.DNS_RECORD_TYPE, f"zt-dns-public-{key}", body)
    return _bind(step, "content", guard.ZT_TUNNEL_TYPE, "zt-tunnel-main-ingress")


def _public_check(steps: list[dict[str, Any]], config: Any) -> list[str]:
    tunnel = _zt_content_step(
        guard.ZT_TUNNEL_TYPE,
        "zt-tunnel-main-ingress",
        {"accountId": ZT_ACCOUNT, "name": "main-ingress", "configSrc": "cloudflare"},
    )
    return list(guard.check_zero_trust({"steps": [tunnel, *steps]}, config).findings)


def test_public_record_matches_the_committed_host_and_is_refused_otherwise() -> None:
    config = _public_config(serve=False, hosts=["apex", "www"])
    assert _public_check([_public_record_step("www", "www.")], config) == []
    undeclared = _public_check([_public_record_step("flags", "flags.")], config)
    assert _has(undeclared, "is not a Zero Trust resource declared by")
    wrong_name = _public_check(
        [_public_record_step("www", "www.", name="evil.example.test")], config
    )
    assert _has(wrong_name, "name")
    unproxied = _public_check(
        [_public_record_step("www", "www.", proxied=False)], config
    )
    assert _has(unproxied, "proxied")


def test_public_record_is_refused_while_public_hosts_are_off() -> None:
    findings = _public_check([_public_record_step("apex", "")], _zt_config())
    assert _has(findings, "is not a Zero Trust resource declared by")


# ------------------------------------------------- uptime page (issue 475)

UPTIME_TUNNEL = "0123abcd-0123-4abc-8abc-0123456789ab"
OTHER_TUNNEL = "99999999-0123-4abc-8abc-0123456789ab"


def _uptime_config(stack: str = "main", **page: Any) -> Any:
    zone = {"main": "vilnacrm.com", "rehearsal": "vilnacrmtest.com"}[stack]
    page = {"enabled": True, "tunnelId": UPTIME_TUNNEL, **page}
    return _zt_config(stack, zoneName=zone, uptimePage=page)


def _uptime_record_step(resource: str = "zt-dns-uptime-page", **inputs: Any) -> Any:
    body = {
        "zoneId": ZT_ZONE,
        "name": "uptime.vilnacrm.com",
        "type": "CNAME",
        "ttl": 1,
        "proxied": True,
        "content": f"{UPTIME_TUNNEL}.cfargotunnel.com",
        **inputs,
    }
    return _zt_content_step(guard.DNS_RECORD_TYPE, resource, body)


def test_the_uptime_record_of_prod_is_admitted() -> None:
    assert _public_check([_uptime_record_step()], _uptime_config()) == []


@pytest.mark.parametrize(
    ("inputs", "text"),
    [
        ({"content": f"{OTHER_TUNNEL}.cfargotunnel.com"}, "content"),
        ({"content": f"{UPTIME_TUNNEL}.example.com"}, "content"),
        ({"content": P}, "content"),
        ({"name": "app.vilnacrm.com"}, "name"),
        ({"name": "uptime.vilnacrmtest.com"}, "name"),
        ({"zoneId": "0" * 32}, "zoneId"),
        ({"proxied": False}, "proxied"),
        ({"comment": "x"}, "comment is unexpected"),
    ],
)
def test_any_other_uptime_record_is_refused(inputs: Any, text: str) -> None:
    """A wrong tunnel, host or zone, and a value that is not known yet."""
    findings = _public_check([_uptime_record_step(**inputs)], _uptime_config())
    assert len(findings) == 1
    assert text in findings[0]


@pytest.mark.parametrize(
    ("step", "config"),
    [
        (_uptime_record_step(), _uptime_config(enabled=False)),
        (_uptime_record_step(), _uptime_config(tunnelId="REPLACE_WITH_X")),
        (_uptime_record_step(), _zt_config(zoneName="vilnacrm.com")),
        # Another host with the tunnel of test, in the same shape.
        (
            _uptime_record_step("zt-dns-public-api", name="api.vilnacrm.com"),
            _uptime_config(),
        ),
    ],
)
def test_no_other_record_leads_to_the_tunnel_of_test(step: Any, config: Any) -> None:
    findings = _public_check([step], config)
    assert _has(findings, "is not a Zero Trust resource declared by")


def test_a_declared_public_host_cannot_point_to_the_tunnel_of_test() -> None:
    zone = {"zoneName": "vilnacrm.com", "publicHosts": {"enabled": True}}
    zone["publicHosts"] |= {"hosts": ["app"]}
    page = {"enabled": True, "tunnelId": UPTIME_TUNNEL}
    step = _public_record_step(
        "app", "", name="app.vilnacrm.com", content=f"{UPTIME_TUNNEL}.cfargotunnel.com"
    )
    findings = _public_check([step], _zt_config(uptimePage=page, **zone))
    assert _has(findings, "content is not the unknown placeholder")


def _rehearsal_steps(config: Any, tunnel_id: Any, op: str = "same") -> list[Any]:
    """Return the ingress tunnel of test and its config, as a preview shows them."""
    names = ("zt-tunnel-rehearsal-ingress", "zt-config-rehearsal-ingress")
    types = (guard.ZT_TUNNEL_TYPE, guard.ZT_TUNNEL_CONFIG_TYPE)
    expected = guard.zero_trust_expected(config)
    steps = []
    for kind, name in zip(types, names, strict=True):
        inputs = json.loads(json.dumps(expected[(kind, name)].inputs))
        if "tunnelId" in inputs:
            inputs["tunnelId"] = tunnel_id
        step = _zt_content_step(kind, name, inputs, op)
        step["urn"] = _zt_urn(kind, name, "rehearsal")
        steps.append(step)
    if op == "same":
        steps[0]["newState"]["id"] = tunnel_id
    return steps


def test_the_route_of_test_needs_the_committed_tunnel() -> None:
    """The preview of test proves the id that prod cannot read."""
    config = _uptime_config("rehearsal")

    def check(tunnel_id: Any, op: str = "same") -> tuple[str, ...]:
        steps = _rehearsal_steps(config, tunnel_id, op)
        return guard.check_zero_trust({"steps": steps}, config).findings

    message = "tunnelId is not the id of the ingress tunnel of stack rehearsal"
    assert check(UPTIME_TUNNEL) == ()
    found = check(OTHER_TUNNEL)
    assert len(found) == 1
    assert message in found[0]
    assert OTHER_TUNNEL not in found[0]
    assert any(message in item for item in check(P, "create"))
    assert _has(guard.check_zero_trust({"steps": []}, config).findings, message)


def test_the_id_is_compared_while_the_route_is_off_too() -> None:
    """The record of prod may stay then, and must not lead to another tunnel."""
    off = _uptime_config("rehearsal", enabled=False)
    good, bad = (
        guard.check_zero_trust({"steps": _rehearsal_steps(off, tunnel_id)}, off)
        for tunnel_id in (UPTIME_TUNNEL, OTHER_TUNNEL)
    )
    assert good.ok
    assert _has(bad.findings, "tunnelId is not the id of the ingress tunnel")
    # Nothing to compare: no id, or a stack that declares no tunnel.
    page = {"enabled": True, "tunnelId": UPTIME_TUNNEL}
    for config in (
        _uptime_config("rehearsal", tunnelId="REPLACE_WITH_X"),
        _zt_config("rehearsal", enabled=False, uptimePage=page),
    ):
        assert guard.check_zero_trust({"steps": []}, config).ok


def test_a_page_that_is_off_needs_no_zone_and_no_known_stack() -> None:
    page = {"enabled": False, "tunnelId": UPTIME_TUNNEL}
    for name in ("main", "other"):
        config = _zt_config(name, uptimePage=page)
        assert (config.uptime_page, config.uptime_tunnel) == (False, UPTIME_TUNNEL)


def test_the_tunnel_of_prod_has_no_route_and_that_of_test_no_record() -> None:
    main = guard.zero_trust_expected(_uptime_config())
    rules = main[(guard.ZT_TUNNEL_CONFIG_TYPE, "zt-config-main-ingress")]
    assert rules.inputs["config"]["ingresses"] == [{"service": "http_status:404"}]
    test = _uptime_config("rehearsal")
    assert "zt-dns-uptime-page" not in _expected_names(test)
    steps = _rehearsal_steps(test, UPTIME_TUNNEL)
    rules = steps[1]["newState"]["inputs"]["config"]["ingresses"]
    assert rules[0]["hostname"] == "uptime.vilnacrm.com"
    rules.insert(0, {**rules[0], "hostname": "app.vilnacrm.com"})
    assert guard.check_zero_trust({"steps": steps}, test).findings


@pytest.mark.parametrize(
    ("main", "rehearsal", "good"),
    [
        ({}, {}, True),
        ({}, {"enabled": False}, True),
        ({"enabled": False}, {}, False),
        ({}, {"tunnelId": OTHER_TUNNEL}, False),
        ({}, {"tunnelId": OTHER_TUNNEL, "enabled": False}, False),
        ({}, {"tunnelId": "REPLACE_WITH_X"}, False),
        (
            {"tunnelId": OTHER_TUNNEL, "enabled": False},
            {"enabled": False},
            True,
        ),
    ],
)
def test_both_files_name_one_tunnel(main: Any, rehearsal: Any, good: bool) -> None:
    configs = [_uptime_config("main", **main), _uptime_config("rehearsal", **rehearsal)]
    found = guard._uptime_page_findings(configs)
    assert (found == []) is good
    assert (set(found) <= set(guard.check_nodes(configs).findings)) is True


def test_committed_uptime_page_names_one_tunnel_in_both_stacks() -> None:
    """The record leads to the tunnel that has the route; only test may be off."""
    root = Path(__file__).resolve().parents[2] / "pulumi" / "clusters"
    main, rehearsal = (
        guard.load_stack_config(root / f"Pulumi.{name}.yaml")
        for name in ("main", "rehearsal")
    )
    assert guard._is_committed(main.uptime_tunnel)
    assert main.uptime_tunnel == rehearsal.uptime_tunnel
    assert main.uptime_page


def test_committed_public_hosts_follow_enable_order_and_survive_rewrite() -> None:
    """Both stacks publish the M-WEB set (S3.10) and the gateway (S16.11)."""
    root = Path(__file__).resolve().parents[2] / "pulumi" / "clusters"
    for name, zone in (("main", "vilnacrm.com"), ("rehearsal", "vilnacrmtest.com")):
        text = (root / f"Pulumi.{name}.yaml").read_text(encoding="utf-8")
        committed = guard.parse_stack_config(text, name)
        everything = ("apex", "www", "app", "api")
        assert committed.public_hosts == everything
        # Prod may go back with serve: false; the records stay (step 18, way back).
        assert committed.public_serve or name == "main"
        assert {
            n for n in _expected_names(committed) if n.startswith("zt-dns-public")
        } == {f"zt-dns-public-{key}" for key in committed.public_hosts}
        # Pulumi rewrites the file during a preview (top-level values become
        # strings, comments are lost); the switches live below zeroTrust and
        # stay booleans, so the flipped file parses to the same set.
        document = yaml.safe_load(text)
        public = document["config"]["contabo-clusters:zeroTrust"]["publicHosts"]
        public.update(hosts=list(everything), serve=True)
        if "contabo-clusters:clusterRebuild" in document["config"]:
            document["config"]["contabo-clusters:clusterRebuild"] = "1"
        flipped = guard.parse_stack_config(yaml.safe_dump(document), name)
        assert flipped.public_hosts == everything
        assert flipped.zone_name == zone
        names = _expected_names(flipped)
        assert "zt-dns-public-flags" not in names
        assert {f"zt-dns-public-{key}" for key in everything} <= names


def test_committed_status_page_is_on_only_for_test() -> None:
    root = Path(__file__).resolve().parents[2] / "pulumi" / "clusters"
    committed = {}
    for name in ("main", "rehearsal"):
        text = (root / f"Pulumi.{name}.yaml").read_text(encoding="utf-8")
        parsed = guard.parse_stack_config(text, name)
        assert parsed.status_page is (name == "rehearsal")
        zone = yaml.safe_load(text)["config"]["contabo-clusters:zeroTrust"]
        committed[name] = zone.get("statusPage")
    assert committed["main"] is None
    page = committed["rehearsal"]
    assert set(page) == {"enabled", "teamDomain"}
    assert page["enabled"] is True
    # The runbook records the team domain that the owner chose.
    runbook = root.parents[1] / "docs" / "cloudflare-access.md"
    assert f"`{page['teamDomain']}`" in runbook.read_text(encoding="utf-8")


def _status_document(app_op: str, config_op: str, tag: str, **app: Any) -> Any:
    """Return a rehearsal preview of the status page application and its rule."""
    stack = "urn:pulumi:test::contabo-clusters::"
    host = "status.example.test"
    tunnel_urn = f"{stack}{guard.ZT_TUNNEL_TYPE}::zt-tunnel-rehearsal-ingress"
    policy_urn = f"{stack}{guard.ZT_ACCESS_POLICY_TYPE}::zt-policy-admins"
    app_urn = f"{stack}{guard.ZT_ACCESS_APPLICATION_TYPE}::zt-app-status-page"
    config_urn = f"{stack}{guard.ZT_TUNNEL_CONFIG_TYPE}::zt-config-rehearsal-ingress"
    organization = {"name": "VilnaCRM-Org", "team": "t", "identityProviderId": "idp"}

    def step(op: str, urn: str, inputs: Any, **state: Any) -> dict[str, Any]:
        type_token = urn.split("::")[2]
        return {
            "op": op,
            "urn": urn,
            "newState": {"type": type_token, "inputs": inputs} | state,
        }

    login = {"required": True, "teamName": "example-team", "audTags": [tag]}
    page = {"hostname": host, "service": guard.ZT_STATUS_SERVICE}
    rules = [
        page | {"originRequest": {"access": login}},
        {"service": "http_status:404"},
    ]
    return [
        step(
            "same",
            tunnel_urn,
            {
                "accountId": "acc",
                "name": "rehearsal-ingress",
                "configSrc": "cloudflare",
            },
            id="tunnel-id",
        ),
        step(
            "same",
            policy_urn,
            {
                "accountId": "acc",
                "name": "rehearsal-admins",
                "decision": "allow",
                "includes": [{"githubOrganization": organization}],
            },
            id="policy-id",
        ),
        step(
            app_op,
            app_urn,
            {
                "accountId": "acc",
                "name": host,
                "domain": host,
                "type": "self_hosted",
                "allowedIdps": ["idp"],
                "autoRedirectToIdentity": True,
                "appLauncherVisible": False,
                "sessionDuration": "8h",
                "policies": [{"id": "policy-id", "precedence": 1}],
            },
            **app,
        ),
        step(
            config_op,
            config_urn,
            {
                "accountId": "acc",
                "tunnelId": "tunnel-id",
                "config": {"ingresses": rules},
            },
            propertyDependencies={"config": [app_urn], "tunnelId": [tunnel_urn]},
        ),
    ]


def _status_config() -> Any:
    zone = {
        "enabled": True,
        "zoneName": "example.test",
        "zoneId": "zone",
        "accessIdentityProviderId": "idp",
        "accessGithubTeam": "t",
        "statusPage": {
            "enabled": True,
            "teamDomain": "example-team.cloudflareaccess.com",
        },
    }
    text = _stack_yaml(
        MAIN_NODES,
        **{
            "contabo-clusters:zeroTrust": zone,
            "contabo-clusters:cloudflareAccountId": "acc",
        },
    )
    return guard.parse_stack_config(text, "rehearsal")


@pytest.mark.parametrize(
    ("app_op", "config_op", "tag", "app", "message"),
    [
        ("same", "update", "real-tag", {"outputs": {"aud": "real-tag"}}, None),
        ("same", "same", "real-tag", {"outputs": {"aud": "real-tag"}}, None),
        ("create", "create", guard.UNKNOWN_PLACEHOLDER, {}, None),
        ("same", "update", "other", {"outputs": {"aud": "real-tag"}}, "not the aud of"),
        ("same", "update", "app-id", {"id": "app-id"}, "no usable aud"),
        (
            "same",
            "update",
            guard.UNKNOWN_PLACEHOLDER,
            {"outputs": {"aud": guard.UNKNOWN_PLACEHOLDER}},
            "no usable aud",
        ),
        ("create", "update", guard.UNKNOWN_PLACEHOLDER, {}, "created in this preview"),
        ("create", "create", "literal", {}, "not the unknown placeholder"),
    ],
)
def test_status_rule_audience_must_be_the_tag_of_its_application(
    app_op: str, config_op: str, tag: str, app: dict[str, Any], message: str | None
) -> None:
    steps = _status_document(app_op, config_op, tag, **app)
    findings = _zt_check(steps, _status_config())
    if message is None:
        assert findings == []
    else:
        assert [message in item for item in findings] == [True]


@pytest.mark.parametrize(
    "change",
    [{"required": False}, {"teamName": "other"}, {"audTags": ["a", "real-tag"]}],
)
def test_status_rule_login_check_cannot_be_weakened(change: dict[str, Any]) -> None:
    steps = _status_document("same", "update", "real-tag", outputs={"aud": "real-tag"})
    rules = steps[-1]["newState"]["inputs"]["config"]["ingresses"]
    rules[0]["originRequest"]["access"].update(change)
    assert _zt_check(steps, _status_config())
    del rules[0]["originRequest"]
    assert _zt_check(steps, _status_config())


def test_committed_cluster_view_is_served_behind_the_login() -> None:
    """Issue 375: both stacks serve the view, each behind its own login."""
    root = Path(__file__).resolve().parents[2] / "pulumi" / "clusters"
    committed = {
        "main": {"team": "billowing-feather-7733", "serve": True, "logs": True},
        "rehearsal": {"team": "billowing-feather-7733", "serve": True, "logs": False},
    }
    for name, state in committed.items():
        text = (root / f"Pulumi.{name}.yaml").read_text(encoding="utf-8")
        parsed = guard.parse_stack_config(text, name)
        assert state == {
            "team": parsed.view_access_team,
            "serve": parsed.view_serve,
            "logs": parsed.view_logs,
        }
        view = yaml.safe_load(text)["config"]["contabo-clusters:zeroTrust"]
        # Test has no reader of the logs yet (docs/kube-access.md, "Logs").
        closed = set() if state["logs"] else {"logs"}
        assert set(view["clusterView"]) == guard.ZT_VIEW_SETTING_KEYS - closed


VIEW_AGENT_LOGIN = {
    "enabled": True,
    "dynamicClientRegistration": {
        "enabled": True,
        "allowAnyOnLocalhost": True,
        "allowAnyOnLoopback": True,
    },
    "grant": {"accessTokenLifetime": "15m", "sessionDuration": "8h"},
}


def _both_config() -> Any:
    """Return the status config with the cluster view on as well."""
    team = "example-team.cloudflareaccess.com"
    zone = {
        "enabled": True,
        "zoneName": "example.test",
        "zoneId": "zone",
        "accessIdentityProviderId": "idp",
        "accessGithubTeam": "t",
        "statusPage": {"enabled": True, "teamDomain": team},
        "clusterView": {"enabled": True, "serve": True, "teamDomain": team},
    }
    extra = {
        "contabo-clusters:zeroTrust": zone,
        "contabo-clusters:cloudflareAccountId": "acc",
    }
    return guard.parse_stack_config(_stack_yaml(MAIN_NODES, **extra), "rehearsal")


def _both_document(view_op: str = "same", view_tag: str = "view-tag") -> Any:
    """Return a preview of the status page, which exists, and of the cluster view."""
    steps = _status_document("same", "update", "tag", outputs={"aud": "tag"})
    text = json.dumps(steps[2]).replace("status-page", "cluster-view")
    view = json.loads(text.replace("status.example.test", "cluster.example.test"))
    view["op"] = view_op
    view["newState"]["inputs"]["oauthConfiguration"] = copy.deepcopy(VIEW_AGENT_LOGIN)
    view["newState"]["outputs"] = {"aud": "view-tag"} if view_op == "same" else {}
    login = {"required": True, "teamName": "example-team", "audTags": [view_tag]}
    rule = {
        "hostname": "cluster.example.test",
        "service": guard.ZT_VIEW_SERVICE,
        "originRequest": {"access": login},
    }
    config = steps[-1]["newState"]
    config["inputs"]["config"]["ingresses"].insert(1, rule)
    config["propertyDependencies"]["config"].append(view["urn"])
    return [*steps[:-1], view, steps[-1]]


def test_the_guard_accepts_its_own_expected_preview_after_the_redaction() -> None:
    """CI checks the redacted copy, so no expected value may be hidden by its name."""
    for view_op, tag in (("same", "view-tag"), ("create", guard.UNKNOWN_PLACEHOLDER)):
        document = {"steps": _both_document(view_op, tag)}
        redacted = cast("Any", stack.redact_preview(document))
        config = _both_config()
        found = guard.check_zero_trust(redacted, config).findings
        assert found == guard.check_zero_trust(document, config).findings
    document = {"steps": _both_document()}
    assert _zt_check(cast("Any", stack.redact_preview(document))["steps"], config) == []
    login = document["steps"][-2]["newState"]["inputs"]["oauthConfiguration"]
    login["grant"]["accessTokenLifetime"] = "8h"
    redacted = cast("Any", stack.redact_preview(document))
    (finding,) = _zt_check(redacted["steps"], config)
    assert "accessTokenLifetime" in finding


def test_view_rule_carries_the_audience_of_its_own_application() -> None:
    assert _zt_check(_both_document(), _both_config()) == []
    # The tag of the status page would let in a login for another application.
    (finding,) = _zt_check(_both_document(view_tag="tag"), _both_config())
    assert "not the aud of zt-app-cluster-view" in finding


def test_the_log_lines_need_their_switch_and_the_login() -> None:
    steps = _both_document()
    rules = steps[-1]["newState"]["inputs"]["config"]["ingresses"]
    logs = {"path": guard.ZT_LOGS_PATH, "service": guard.ZT_LOGS_SERVICE}
    rules.insert(1, {**copy.deepcopy(rules[1]), **logs})
    config = _both_config()
    assert _zt_check(steps, config)
    config = dataclasses.replace(config, view_logs=True)
    assert _zt_check(steps, config) == []
    rules[1]["originRequest"]["access"]["audTags"] = ["tag"]
    (finding,) = _zt_check(steps, config)
    assert "not the aud of zt-app-cluster-view" in finding
    del rules[1]["originRequest"]
    assert _zt_check(steps, config)


def test_view_route_must_wait_for_an_application_that_exists() -> None:
    """So `serve` is a second change, after the apply that made the login."""
    steps = _both_document("create", guard.UNKNOWN_PLACEHOLDER)
    findings = _zt_check(steps, _both_config())
    assert any("created in this preview" in item for item in findings)


@pytest.mark.parametrize(
    "change",
    [{"required": False}, {"teamName": "other"}, {"audTags": ["view-tag", "tag"]}],
)
def test_view_rule_login_check_cannot_be_weakened(change: dict[str, Any]) -> None:
    steps = _both_document()
    rule = steps[-1]["newState"]["inputs"]["config"]["ingresses"][1]
    rule["originRequest"]["access"].update(change)
    assert _zt_check(steps, _both_config())
    del rule["originRequest"]
    assert _zt_check(steps, _both_config())


@pytest.mark.parametrize(
    ("part", "change"),
    [
        ("dynamicClientRegistration", {"allowedUris": ["https://evil.example/*"]}),
        ("dynamicClientRegistration", {"enabled": False}),
        ("grant", {"sessionDuration": "720h"}),
        ("grant", {"accessTokenLifetime": "8h"}),
    ],
)
def test_the_login_for_agents_is_exactly_the_reviewed_one(
    part: str, change: dict[str, Any]
) -> None:
    steps = _both_document()
    steps[3]["newState"]["inputs"]["oauthConfiguration"][part].update(change)
    assert _zt_check(steps, _both_config())


def test_no_other_application_may_have_the_login_for_agents() -> None:
    steps = _both_document()
    steps[2]["newState"]["inputs"]["oauthConfiguration"] = VIEW_AGENT_LOGIN
    (finding,) = _zt_check(steps, _both_config())
    assert "oauthConfiguration is unexpected" in finding


# ------------------------------------------- cache response rule (issue 694)

CACHE_EXPRESSION = (
    '(http.host in {"example.test" "www.example.test"} and '
    'starts_with(http.request.uri.path, "/_next/static/") and '
    "http.response.code ge 400)"
)


CACHE_APP_EXPRESSION = (
    '(http.host eq "app.example.test" and '
    'starts_with(http.request.uri.path, "/static/") and '
    "http.response.code ge 400)"
)


def _cache_config(enabled: Any = True, tls: Any = False, app: Any = None) -> Any:
    zero_trust = {"zoneId": EDGE_ZONE, "zoneName": "example.test"}
    cache: dict[str, Any] = {"enabled": enabled}
    if app is not None:
        cache["app"] = app
    return guard.parse_stack_config(
        _stack_yaml(
            MAIN_NODES,
            **{
                "contabo-clusters:zeroTrust": zero_trust,
                "contabo-clusters:edgeCache": cache,
                "contabo-clusters:edgeTls": {"enabled": tls},
            },
        ),
        "main",
    )


def _cache_rule(**overrides: Any) -> dict[str, Any]:
    rule = {
        "action": "set_cache_control",
        "actionParameters": {
            "noStore": {"operation": "set"},
            "public": {"operation": "remove"},
            "immutable": {"operation": "remove"},
            "maxAge": {"operation": "remove"},
        },
        "expression": CACHE_EXPRESSION,
        "enabled": True,
    }
    return rule | overrides


def _cache_ruleset(op: str = "create", **overrides: Any) -> Any:
    values: dict[str, Any] = {
        "zoneId": EDGE_ZONE,
        "kind": "zone",
        "phase": guard.CACHE_PHASE,
        "rules": [_cache_rule()],
    }
    return _zt_step(guard.RULESET_TYPE, op, inputs=values | overrides)


def test_cache_switch_parses_strictly() -> None:
    assert _cache_config().edge_cache_enabled is True
    for value in (False, "true", None):
        assert _cache_config(enabled=value).edge_cache_enabled is False
    plain = guard.parse_stack_config(_stack_yaml(MAIN_NODES), "main")
    assert plain.edge_cache_enabled is False


@pytest.mark.parametrize("op", ["create", "update", "import", "same"])
def test_cache_valid_ruleset_passes_with_only_its_own_switch(op: str) -> None:
    assert _edge_findings(_cache_ruleset(op), _cache_config()) == []


@pytest.mark.parametrize("enabled", [False, "true", None])
def test_cache_ruleset_refused_while_its_switch_is_off(enabled: Any) -> None:
    config = _cache_config(enabled=enabled, tls=True)
    findings = guard.check_edge_tls({"steps": [_cache_ruleset()]}, config).findings
    assert len(findings) == 1
    assert "edgeCache.enabled is not true" in findings[0]


def test_tls_ruleset_is_not_unlocked_by_the_cache_switch() -> None:
    config = _cache_config(enabled=True, tls=False)
    findings = guard.check_edge_tls({"steps": [_ruleset()]}, config).findings
    assert "edgeTls.enabled is not true" in findings[0]


def test_cache_expression_matches_the_program(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert guard.cache_expression("example.test") == CACHE_EXPRESSION
    assert guard.cache_app_expression("example.test") == CACHE_APP_EXPRESSION
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[2] / "pulumi" / "clusters")
    )
    monkeypatch.setitem(sys.modules, "pulumi_cloudflare", types.ModuleType("c"))
    monkeypatch.delitem(sys.modules, "_edge_cache", raising=False)
    program = importlib.import_module("_edge_cache")
    monkeypatch.delitem(sys.modules, "_edge_cache", raising=False)
    assert program.expression("example.test") == CACHE_EXPRESSION
    assert program.app_expression("example.test") == CACHE_APP_EXPRESSION
    assert program.CACHE_PHASE == guard.CACHE_PHASE
    camel = {
        "".join(
            part if i == 0 else part.capitalize()
            for i, part in enumerate(key.split("_"))
        ): value
        for key, value in program.ACTION_PARAMETERS.items()
    }
    assert camel == guard.CACHE_ACTION_PARAMETERS


@pytest.mark.parametrize(
    ("override", "needle"),
    [
        ({"phase": "http_request_cache_settings"}, "phase"),
        ({"kind": "root"}, "kind"),
        ({"accountId": "acct"}, "accountId"),
        ({"rules": []}, "one or two rules"),
        ({"rules": []}, "exactly 1 rule"),
        ({"rules": [_cache_rule(), _cache_rule()]}, "exactly 1 rule"),
        ({"rules": [_cache_rule()] * 3}, "one or two rules"),
        ({"rules": "x"}, "exactly 1 rule"),
        ({"rules": ["x"]}, "'set_cache_control'"),
        ({"rules": [_cache_rule(action="set_cache_settings")]}, "'set_cache_control'"),
        ({"rules": [_cache_rule(enabled=False)]}, "enabled"),
        ({"rules": [_cache_rule(actionParameters=None)]}, "actionParameters"),
        (
            {
                "rules": [
                    _cache_rule(actionParameters={"noStore": {"operation": "set"}})
                ]
            },
            "actionParameters",
        ),
        (
            {
                "rules": [
                    _cache_rule(
                        actionParameters={
                            **_cache_rule()["actionParameters"],
                            "sMaxage": {"operation": "set", "value": 1},
                        }
                    )
                ]
            },
            "actionParameters",
        ),
        (
            {
                "rules": [
                    _cache_rule(
                        actionParameters={
                            **_cache_rule()["actionParameters"],
                            "noStore": {"operation": "set", "cloudflareOnly": True},
                        }
                    )
                ]
            },
            "actionParameters",
        ),
        (
            {"rules": [_cache_rule(expression='(http.host eq "evil.test")')]},
            "expression",
        ),
        (
            {"rules": [_cache_rule(expression=CACHE_EXPRESSION.replace("400", "500"))]},
            "expression",
        ),
        ({"zoneId": "zone-other"}, "zoneId"),
    ],
)
def test_cache_bad_ruleset_refused(override: dict[str, Any], needle: str) -> None:
    findings = _edge_findings(_cache_ruleset(**override), _cache_config())
    assert any(needle in finding for finding in findings), findings


def test_cache_snake_case_parameters_compare_equal() -> None:
    rule = _cache_rule(
        actionParameters={
            "no_store": {"operation": "set"},
            "public": {"operation": "remove"},
            "immutable": {"operation": "remove"},
            "max_age": {"operation": "remove"},
        }
    )
    step = _cache_ruleset(rules=[rule])
    assert _edge_findings(step, _cache_config()) == []


def test_cache_app_switch_parses_strictly() -> None:
    assert _cache_config(app=True).edge_cache_app is True
    for value in (False, "true", 1, None):
        assert _cache_config(app=value).edge_cache_app is False
    assert _cache_config(enabled=False, app=True).edge_cache_app is False
    plain = guard.parse_stack_config(_stack_yaml(MAIN_NODES), "main")
    assert plain.edge_cache_app is False


def _app_ruleset(op: str = "create", **overrides: Any) -> Any:
    rules = [_cache_rule(), _cache_rule(expression=CACHE_APP_EXPRESSION)]
    return _cache_ruleset(op, rules=rules, **overrides)


@pytest.mark.parametrize("op", ["create", "update", "import", "same"])
def test_cache_app_two_rules_pass_when_switch_on(op: str) -> None:
    assert _edge_findings(_app_ruleset(op), _cache_config(app=True)) == []


def test_cache_app_two_rules_refused_when_switch_off() -> None:
    for config in (_cache_config(), _cache_config(app="true")):
        findings = _edge_findings(_app_ruleset(), config)
        assert any("exactly 1 rule" in f for f in findings), findings


def test_cache_app_one_rule_refused_when_switch_on() -> None:
    findings = _edge_findings(_cache_ruleset(), _cache_config(app=True))
    assert any("exactly 2 rule" in f for f in findings), findings
    assert any("rule 2 expression is None" in f for f in findings), findings


def _app_rules(**second: Any) -> list[dict[str, Any]]:
    return [_cache_rule(), _cache_rule(expression=CACHE_APP_EXPRESSION, **second)]


@pytest.mark.parametrize(
    ("rules", "needle"),
    [
        (list(reversed(_app_rules())), "rule 1 expression"),
        ([_cache_rule(), _cache_rule()], "rule 2 expression"),
        ([_cache_rule(expression=CACHE_APP_EXPRESSION)] * 2, "rule 1 expression"),
        (_app_rules() + [_cache_rule()], "one or two rules"),
        (_app_rules() + [_cache_rule()], "exactly 2 rule"),
        ([_cache_rule()], "exactly 2 rule"),
        (_app_rules(action="set_cache_settings"), "second cache rule action"),
        (_app_rules(enabled=False), "second cache rule must be enabled"),
        (_app_rules(actionParameters=None), "second cache rule actionParameters"),
        (
            _app_rules(actionParameters={"noStore": {"operation": "set"}}),
            "second cache rule actionParameters",
        ),
        (
            _app_rules(
                actionParameters={
                    **_cache_rule()["actionParameters"],
                    "sMaxage": {"operation": "set", "value": 1},
                }
            ),
            "second cache rule actionParameters",
        ),
        (
            [
                _cache_rule(),
                _cache_rule(expression=CACHE_APP_EXPRESSION.replace("/static/", "/")),
            ],
            "rule 2 expression",
        ),
        (
            [
                _cache_rule(),
                _cache_rule(expression=CACHE_APP_EXPRESSION.replace("400", "500")),
            ],
            "rule 2 expression",
        ),
        (
            [
                _cache_rule(expression='(http.host eq "evil.test")'),
                _cache_rule(expression=CACHE_APP_EXPRESSION),
            ],
            "rule 1 expression",
        ),
        (["x", _cache_rule(expression=CACHE_APP_EXPRESSION)], "cache rule action"),
        ([_cache_rule(), "x"], "second cache rule action"),
    ],
)
def test_cache_app_tampered_ruleset_refused(rules: list[Any], needle: str) -> None:
    findings = _edge_findings(_cache_ruleset(rules=rules), _cache_config(app=True))
    assert any(needle in finding for finding in findings), findings


def test_cache_app_first_rule_is_still_judged_with_two_rules() -> None:
    rules = [_cache_rule(enabled=False), _cache_rule(expression=CACHE_APP_EXPRESSION)]
    findings = _edge_findings(_cache_ruleset(rules=rules), _cache_config(app=True))
    assert any("cache rule must be enabled" in f for f in findings), findings


def test_both_stacks_turn_the_cache_app_rule_on() -> None:
    root = Path(__file__).resolve().parents[2] / "pulumi" / "clusters"
    for name in ("main", "rehearsal"):
        config = guard.parse_stack_config(
            (root / f"Pulumi.{name}.yaml").read_text(encoding="utf-8"), name
        )
        assert config.edge_cache_app is True


@pytest.mark.parametrize("op", sorted(guard.DESTRUCTIVE_OPS))
def test_cache_destructive_steps_refused(op: str) -> None:
    findings = _edge_findings(_cache_ruleset(op), _cache_config())
    assert any("refused" in finding for finding in findings)


@pytest.mark.parametrize("missing", ["protect", "retainOnDelete"])
def test_cache_requires_protect_and_retain(missing: str) -> None:
    step = _cache_ruleset()
    step["newState"][missing] = False
    assert any(missing in f for f in _edge_findings(step, _cache_config()))


# ------------------------------------------------ Cloudflare account of R2 steps


def _r2_account(step: dict[str, Any], account: Any = ZT_ACCOUNT) -> list[str]:
    config = _zt_config(account=account)
    return list(guard.check_r2_account({"steps": [step]}, config).findings)


@pytest.mark.parametrize("type_token", R2_TYPES)
@pytest.mark.parametrize("op", ["create", "update", "import", "same"])
def test_r2_step_in_the_committed_account_passes(type_token: str, op: str) -> None:
    for key in ("accountId", "account_id"):
        assert _r2_account(_cf_step(type_token, op, inputs={key: ZT_ACCOUNT})) == []


@pytest.mark.parametrize("type_token", R2_TYPES)
@pytest.mark.parametrize("op", ["create", "update", "import", "same"])
@pytest.mark.parametrize(
    "inputs",
    [
        {},
        {"accountId": "0" * 32},
        {"accountId": None},
        {"accountId": ZT_ACCOUNT, "account_id": "0" * 32},
    ],
)
def test_r2_step_in_another_account_is_refused(
    type_token: str, op: str, inputs: dict[str, Any]
) -> None:
    findings = _r2_account(_cf_step(type_token, op, inputs=inputs))
    assert len(findings) == 1
    assert "accountId is not the committed" in findings[0]
    assert "0" * 32 not in findings[0]


def test_r2_step_without_inputs_is_refused() -> None:
    assert _r2_account(_cf_step(guard.R2_BUCKET_TYPE, inputs=None))


@pytest.mark.parametrize("account", [None, "", "REPLACE_WITH_ACCOUNT_ID"])
def test_r2_step_without_a_committed_account_is_refused(account: Any) -> None:
    step = _cf_step(guard.R2_BUCKET_TYPE, inputs={"accountId": account})
    assert _r2_account(step, account)


def test_r2_account_skips_other_steps() -> None:
    for step in (
        _cf_step(guard.R2_BUCKET_TYPE, "read"),
        _cf_step(guard.R2_BUCKET_TYPE, "delete"),
        _cf_step(guard.ZT_TUNNEL_TYPE),
    ):
        assert _r2_account(step) == []


def test_preview_command_checks_the_r2_account(tmp_path: Path) -> None:
    path = ROOT / "pulumi" / "clusters" / "Pulumi.main.yaml"
    for account, code in ((ZT_ACCOUNT, guard.EXIT_OK), ("x", guard.EXIT_FINDINGS)):
        step = _cf_step(guard.R2_BUCKET_TYPE, inputs={"accountId": account})
        preview = _write(tmp_path, "p.json", {"steps": [step]})
        argv = ["preview", "--input", str(preview), "--stack-config", str(path)]
        assert guard.main(argv) == code


# ----------------------------------------------- mail relay records (issue 774)

MAIL = {
    "enabled": True,
    "relay": "brevo",
    "verification": "brevo-code:" + "ab" * 16,
    "dkim": ["b1.example.dkim.brevo.com", "b2.example.dkim.brevo.com"],
    "dmarc": "none",
}
MAIL_ZONE = {"zoneId": ZT_ZONE, "zoneName": ZT_ZONE_NAME}


def _mail_config(zone: Any = None, **mail: Any) -> Any:
    extra = {
        "contabo-clusters:zeroTrust": MAIL_ZONE if zone is None else zone,
        "contabo-clusters:mail": MAIL | mail,
    }
    return guard.parse_stack_config(_stack_yaml(MAIN_NODES, **extra), "main")


def _mail_steps(op: str = "create") -> list[Any]:
    dmarc = '"v=DMARC1; p=none; rua=mailto:rua@dmarc.brevo.com"'
    records = {
        "spf": ("", "TXT", '"v=spf1 include:spf.brevo.com ~all"'),
        "verification": ("", "TXT", f'"{MAIL["verification"]}"'),
        "dkim-1": ("brevo1._domainkey.", "CNAME", "b1.example.dkim.brevo.com"),
        "dkim-2": ("brevo2._domainkey.", "CNAME", "b2.example.dkim.brevo.com"),
        "dmarc": ("_dmarc.", "TXT", dmarc),
    }
    return [
        _zt_content_step(
            guard.DNS_RECORD_TYPE,
            f"mail-dns-{key}",
            {
                "zoneId": ZT_ZONE,
                "name": f"{prefix}{ZT_ZONE_NAME}",
                "type": kind,
                "ttl": 1,
                "proxied": False,
                "content": content,
            },
            op,
        )
        for key, (prefix, kind, content) in records.items()
    ]


def _mail_findings(steps: list[Any], config: Any = None) -> list[str]:
    document = {"steps": steps}
    return [
        *guard.check_preview(document).findings,
        *guard.check_zero_trust(document, config or _mail_config()).findings,
    ]


@pytest.mark.parametrize("op", ["create", "update", "same"])
def test_the_declared_mail_records_pass(op: str) -> None:
    assert _mail_findings(_mail_steps(op)) == []


def test_mail_records_pass_beside_the_tunnel_records() -> None:
    settings = MAIL_ZONE | {
        "enabled": True,
        "accessGithubTeam": ZT_TEAM,
        "accessIdentityProviderId": ZT_IDP,
    }
    extra = {
        "contabo-clusters:cloudflareAccountId": ZT_ACCOUNT,
        "contabo-clusters:zeroTrust": settings,
        "contabo-clusters:mail": MAIL,
    }
    config = guard.parse_stack_config(_stack_yaml(MAIN_NODES, **extra), "main")
    steps = [*_zt_context(), *_good_zt_steps(), *_mail_steps()]
    assert _mail_findings(steps, config) == []


@pytest.mark.parametrize(
    ("index", "change", "reason"),
    [
        (0, {"content": '"v=spf1 +all"'}, "content"),
        (0, {"name": f"other.{ZT_ZONE_NAME}"}, "name"),
        (0, {"zoneId": "other"}, "zoneId"),
        (1, {"content": '"google-site-verification=x"'}, "content"),
        (2, {"content": "b1.evil.test"}, "content"),
        (2, {"proxied": True}, "with proxied false"),
        (2, {"type": "A"}, "must be a CNAME"),
        (4, {"content": '"v=DMARC1; p=reject"'}, "content"),
        (4, {"comment": "x"}, "comment"),
    ],
)
def test_a_changed_mail_record_is_refused(
    index: int, change: dict[str, Any], reason: str
) -> None:
    steps = _mail_steps()
    steps[index]["newState"]["inputs"] |= change
    assert any(reason in finding for finding in _mail_findings(steps))


@pytest.mark.parametrize(
    "config",
    [
        _mail_config(enabled=False),
        _mail_config(enabled="true"),
        _mail_config(verification="REPLACE_WITH_BREVO_CODE"),
        _mail_config(dkim=["b1.example.dkim.brevo.com"]),
        _mail_config(dkim="b1.example.dkim.brevo.com"),
        _mail_config(zone={"zoneName": ZT_ZONE_NAME}),
        _mail_config(zone={"zoneId": ZT_ZONE}),
    ],
)
def test_no_mail_record_passes_while_it_is_off_or_not_complete(config: Any) -> None:
    assert guard.mail_expected(config) == {}
    findings = _mail_findings(_mail_steps(), config)
    assert len([f for f in findings if "declared by the committed" in f]) == 5


def test_another_text_record_is_still_refused_with_mail_on() -> None:
    step = _mail_steps()[0]
    step["urn"] = _zt_urn(guard.DNS_RECORD_TYPE, "mail-dns-other")
    findings = _mail_findings([step])
    assert any("it must be CNAME" in finding for finding in findings)
    assert any("proxied must be true" in finding for finding in findings)
    assert any("declared by the committed" in finding for finding in findings)


@pytest.mark.parametrize(
    "mail",
    [
        {"key": "x"},
        {"relay": "other"},
        {"dmarc": "off"},
        {"verification": "v=spf1 +all"},
        {"dkim": ["b1.example.dkim.brevo.com", "evil.test"]},
        {"dkim": ["b1.example.dkim.brevo.com.evil.test", "b2.brevo.com"]},
    ],
)
def test_a_wrong_mail_config_is_refused(mail: dict[str, Any]) -> None:
    with pytest.raises(guard.GuardInputError, match="mail"):
        _mail_config(**mail)


def test_mail_must_be_an_object() -> None:
    text = _stack_yaml(MAIN_NODES, **{"contabo-clusters:mail": True})
    with pytest.raises(guard.GuardInputError, match="must be an object"):
        guard.parse_stack_config(text, "main")


def test_mail_is_on_in_the_committed_stack_of_prod_only() -> None:
    def mail(stack: str) -> guard.MailConfig | None:
        path = ROOT / "pulumi" / "clusters" / f"Pulumi.{stack}.yaml"
        return guard.load_stack_config(path).mail

    assert mail("rehearsal") is None
    assert mail("main") == guard.MailConfig(
        "brevo-code:96b83d4afcba6ab04fb834abc24c4c77",
        ("b1.vilnacrm-com.dkim.brevo.com", "b2.vilnacrm-com.dkim.brevo.com"),
        "none",
    )
