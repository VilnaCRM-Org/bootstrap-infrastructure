"""Unit tests for the Contabo pre-apply guards (issue 749)."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import contabo_preapply_guard as guard  # noqa: E402

PULUMI_YAML = """name: contabo-provider-spike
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
        "title: Contabo spike\n"
        f'provider_version: "{version}"\n'
        f'reviewed_by: "{by}"\n'
        f'reviewed_on: "{on}"\n'
        f'content_sha256: "{digest}"\n'
        f"---\n{body}"
    )


def _instance_step(**overrides: Any) -> dict[str, Any]:
    """Return a Contabo instance preview step with ignoreChanges set."""
    step: dict[str, Any] = {
        "op": "same",
        "urn": "urn:pulumi:spike::p::contabo:index/instance:Instance::vm",
        "newState": {
            "type": INSTANCE_TYPE,
            "ignoreChanges": ["userData", "imageId"],
        },
    }
    step.update(overrides)
    return step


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


def test_check_pin_fails_on_unsigned_record() -> None:
    """Empty reviewer fields and a placeholder hash all fail."""
    text = (
        "---\nprovider_version: 0.1.44\nreviewed_by:\nreviewed_on:\n"
        f"content_sha256:\n---\n{BODY}"
    )
    findings = guard.check_pin(PULUMI_YAML, text).findings
    assert any("reviewed_by is empty" in item for item in findings)
    assert any("reviewed_on is empty" in item for item in findings)
    assert any("content_sha256 mismatch" in item for item in findings)


def test_check_pin_reports_missing_version_as_none() -> None:
    """A record without provider_version reports <none>."""
    text = f"---\nreviewed_by: a\nreviewed_on: 2026-12-17\n---\n{BODY}"
    findings = guard.check_pin(PULUMI_YAML, text).findings
    assert any("signed for <none>" in item for item in findings)


def test_check_pin_fails_on_body_change() -> None:
    """Editing the body after signing invalidates content_sha256."""
    text = _record() + "extra\n"
    findings = guard.check_pin(PULUMI_YAML, text).findings
    assert findings == (
        "record provider_version or body changed since it was signed "
        "(content_sha256 mismatch); re-read the record and sign it",
    )


def test_content_sha256_covers_provider_version() -> None:
    """The signed digest is SHA-256 of provider_version, a newline and the body."""
    expected = hashlib.sha256(f"0.1.44\n{BODY}".encode()).hexdigest()
    assert guard.content_sha256("0.1.44", BODY) == expected
    assert guard.content_sha256("0.1.45", BODY) != expected


def test_check_pin_fails_on_front_matter_only_version_bump() -> None:
    """N3: bumping the pin and the front-matter version without signing fails.

    Pulumi.yaml and provider_version agree on 0.1.45, the reviewer fields and
    the body are untouched, but the digest was signed for 0.1.44.
    """
    signed = _record()
    bumped_record = signed.replace(
        'provider_version: "0.1.44"', 'provider_version: "0.1.45"'
    )
    bumped_yaml = PULUMI_YAML.replace("- 0.1.44\n", "- 0.1.45\n")
    assert guard.check_pin(PULUMI_YAML, signed).ok
    findings = guard.check_pin(bumped_yaml, bumped_record).findings
    assert findings == (
        "record provider_version or body changed since it was signed "
        "(content_sha256 mismatch); re-read the record and sign it",
    )


def test_check_pin_reports_bad_pulumi_yaml_as_finding() -> None:
    """A broken pin is a finding, and no version comparison is made."""
    findings = guard.check_pin("name: x\n", _record()).findings
    assert findings == ("Pulumi.yaml has no packages.contabo entry",)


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


def _firewall(rule: object, rules_key: str = "inbound") -> dict[str, Any]:
    """Return a firewall spec with one inbound rule."""
    return {"rules": {rules_key: [rule]}}


@pytest.mark.parametrize(
    "rule",
    [
        {"src_cidr": {"ipv4": ["10.0.0.0/8"]}},
        {"srcCidr": {"ipv4s": ["10.0.0.1"], "ipv6s": ["2001:db8::/32"]}},
        {"src_cidr": [{"ipv6": "2001:db8::1"}]},
    ],
)
def test_check_firewall_accepts_valid_sources(rule: dict[str, Any]) -> None:
    """Valid IPv4/IPv6 CIDRs and IPs in either spelling pass."""
    assert guard.check_firewall(_firewall(rule)).ok
    assert guard.check_firewall(_firewall(rule, "inbounds")).ok


@pytest.mark.parametrize(
    ("rule", "fragment"),
    [
        ({"protocol": "tcp"}, "has no src_cidr"),
        ({"src_cidr": None}, "has no src_cidr"),
        ({"src_cidr": {}}, "has an empty src_cidr"),
        ({"src_cidr": {"ipv4": [], "ipv6": []}}, "has an empty src_cidr"),
        ({"src_cidr": {"ipv4": [""]}}, "empty ipv4 source"),
        ({"src_cidr": {"ipv4": [None]}}, "empty ipv4 source"),
        ({"src_cidr": {"ipv4": ["300.1.1.1/8"]}}, "invalid ipv4 source"),
        ({"src_cidr": {"ipv6": ["10.0.0.0/8"]}}, "under ipv6"),
        ({"src_cidr": {"ipv4": ["0.0.0.0/0"]}}, "to the internet"),
        ({"src_cidr": {"ipv6": ["::/0"]}}, "to the internet"),
        ({"src_cidr": ["not-a-block"]}, "malformed src_cidr"),
        ("not-a-rule", "is not an object"),
    ],
)
def test_check_firewall_rejects_bad_sources(rule: object, fragment: str) -> None:
    """Missing, empty, invalid and open sources are findings."""
    findings = guard.check_firewall(_firewall(rule)).findings
    assert len(findings) == 1
    assert fragment in findings[0]


EMPTY_SOURCE = (
    "firewall 0 inbound rule 0 has an empty src_cidr; the provider is reported to panic"
)


@pytest.mark.parametrize(
    "inputs",
    [
        # Object shape from earlier rounds.
        {"rules": {"inbounds": [{"srcCidr": {"ipv4s": []}}]}},
        # Block-list shape of the 0.1.44 schema, as the scratch program sends it.
        {"rules": [{"inbound": [{"src_cidr": [{"ipv4": []}]}]}]},
        # Block-list shape with bridge pluralisation in preview JSON.
        {"rules": [{"inbounds": [{"srcCidrs": [{"ipv4s": []}]}]}]},
    ],
)
def test_check_firewall_detects_empty_cidr_in_both_shapes(
    inputs: dict[str, Any],
) -> None:
    """An empty source is a finding in object and block-list preview shapes."""
    step = {"op": "create", "newState": {"type": FIREWALL_TYPE, "inputs": inputs}}
    assert guard.check_firewall({"steps": [step]}).findings == (EMPTY_SOURCE,)


def test_check_firewall_accepts_block_list_shape_with_source() -> None:
    """A block-list rule with a valid source passes."""
    spec = {"rules": [{"inbound": [{"src_cidr": [{"ipv4": ["10.0.0.0/8"]}]}]}]}
    assert guard.check_firewall(spec).ok


def test_check_firewall_allows_open_cidr_only_with_flag() -> None:
    """The explicit allow flag accepts 0.0.0.0/0."""
    spec = _firewall({"src_cidr": {"ipv4": ["0.0.0.0/0"]}})
    assert guard.check_firewall(spec, allow_open=True).ok


def test_check_firewall_reads_preview_steps() -> None:
    """Firewall steps are checked; deletes, non-firewalls and junk are skipped."""
    bad_rules = {"rules": [{"inbound": {"src_cidr": {"ipv4": []}}}, "junk"]}
    document = {
        "steps": [
            "junk",
            {"op": "delete", "oldState": {"type": FIREWALL_TYPE, "inputs": bad_rules}},
            {"op": "create", "newState": {"type": INSTANCE_TYPE, "inputs": {}}},
            {"op": "create", "newState": {"type": FIREWALL_TYPE, "inputs": "x"}},
            {"op": "create", "newState": {"type": FIREWALL_TYPE, "inputs": bad_rules}},
            {"op": "create", "newState": {"type": FIREWALL_TYPE, "inputs": {}}},
            {"op": "create"},
        ]
    }
    findings = guard.check_firewall(document).findings
    assert findings == (
        "firewall 0 inbound rule 0 has an empty src_cidr; "
        "the provider is reported to panic",
    )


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


# ----------------------------------------------------------------------- preview


def test_check_preview_passes_for_guarded_instance() -> None:
    """An unchanged instance with both ignoreChanges entries passes."""
    document = {"steps": [_instance_step(), "junk", {"op": "create"}]}
    assert guard.check_preview(document).ok


@pytest.mark.parametrize("op", ["delete", "replace", "create-replacement"])
def test_check_preview_rejects_instance_delete_without_ack(op: str) -> None:
    """Delete/replace needs the manual-cancellation acknowledgement."""
    step = _instance_step(op=op)
    findings = guard.check_preview({"steps": [step]}).findings
    assert any("--ack-manual-cancel" in item for item in findings)
    assert guard.check_preview({"steps": [step]}, ack_manual_cancel=True).ok


def test_check_preview_uses_old_state_for_deletes() -> None:
    """A delete step without newState is still identified and flagged."""
    step = {"op": "delete", "oldState": {"type": INSTANCE_TYPE, "urn": "urn:old"}}
    findings = guard.check_preview({"steps": [step]}).findings
    assert findings == (
        "urn:old plans delete; Contabo destroy can return HTTP 422, so "
        "cancellation is a manual API step: pass --ack-manual-cancel",
    )
    assert guard.check_preview({"steps": [step]}, ack_manual_cancel=True).ok


@pytest.mark.parametrize(
    ("ignored", "missing"),
    [
        (None, "userData, imageId"),
        (["user_data", "imageId"], "userData"),
        ("imageId", "userData"),
        (["userData[0]", "imageId.child"], "userData, imageId"),
        (["userData.x", "imageId"], "userData"),
    ],
)
def test_check_preview_requires_ignore_changes(ignored: object, missing: str) -> None:
    """Whole userData and imageId entries are required; nested paths do not count."""
    step = _instance_step()
    step["newState"]["ignoreChanges"] = ignored
    findings = guard.check_preview({"steps": [step]}).findings
    assert findings == (
        "urn:pulumi:spike::p::contabo:index/instance:Instance::vm "
        f"lacks ignoreChanges for {missing}",
    )


def test_check_preview_rejects_reinstall_property_changes() -> None:
    """Changes to userData, imageId, rootPassword or sshKeys are refused."""
    step = _instance_step(
        op="update",
        urn=None,
        diffReasons=["user_data", "unrelated"],
        replaceReasons="not-a-list",
        detailedDiff={"sshKeys[0]": {}, "rootPassword.value": {}},
    )
    step["newState"]["urn"] = "urn:state"
    findings = guard.check_preview({"steps": [step]}).findings
    assert findings == (
        "urn:state changes userData, rootPassword, sshKeys; Contabo reinstalls "
        "the server and wipes its disk",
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
    assert json.loads(capsys.readouterr().out)["ok"] is True
    record.write_text(_record(version="0.1.43"), encoding="utf-8")
    assert guard.main(argv) == guard.EXIT_FINDINGS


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
    # Bumping the pin and the front-matter version without re-signing fails.
    pulumi_yaml.write_text(PULUMI_YAML.replace("0.1.44", "0.1.45"), encoding="utf-8")
    record.write_text(
        signed.replace('provider_version: "0.1.44"', 'provider_version: "0.1.45"'),
        encoding="utf-8",
    )
    assert guard.main(["pin", *files]) == guard.EXIT_FINDINGS


def test_main_firewall_product_and_preview(tmp_path: Path) -> None:
    """The JSON-reading commands map findings to exit code 1."""
    firewall = _write(tmp_path, "fw.json", _firewall({"src_cidr": {"ipv4": []}}))
    assert guard.main(["firewall", "--input", str(firewall)]) == guard.EXIT_FINDINGS
    open_fw = _write(tmp_path, "open.json", _firewall({"srcCidr": {"ipv4": "0/0"}}))
    assert guard.main(["firewall", "--input", str(open_fw)]) == guard.EXIT_FINDINGS
    desired = _write(tmp_path, "desired.json", {"productId": "V92"})
    live = _write(
        tmp_path, "live.json", {"data": [{"instanceId": 7, "productId": "V91"}]}
    )
    product = ["product", "--desired", str(desired), "--live", str(live)]
    assert guard.main(product) == guard.EXIT_FINDINGS
    assert guard.main([*product, "--instance-id", "7"]) == guard.EXIT_FINDINGS
    preview = _write(tmp_path, "preview.json", {"steps": [_instance_step(op="delete")]})
    argv = ["preview", "--input", str(preview)]
    assert guard.main(argv) == guard.EXIT_FINDINGS
    assert guard.main([*argv, "--ack-manual-cancel"]) == guard.EXIT_OK


def test_main_input_errors_exit_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Missing, non-UTF-8 and non-JSON inputs exit 3 without a traceback."""
    missing = tmp_path / "missing.json"
    assert guard.main(["preview", "--input", str(missing)]) == guard.EXIT_INPUT
    binary = tmp_path / "binary.json"
    binary.write_bytes(b"\xff\xfe")
    assert guard.main(["preview", "--input", str(binary)]) == guard.EXIT_INPUT
    broken = _write(tmp_path, "broken.json", "{")
    assert guard.main(["firewall", "--input", str(broken)]) == guard.EXIT_INPUT
    assert "contabo guard input error" in capsys.readouterr().err


def test_repository_pin_and_record_are_signable(tmp_path: Path) -> None:
    """A copy of the record signs for the current pin and pin accepts it."""
    root = Path(__file__).resolve().parents[2]
    pulumi_yaml = root / "spikes" / "contabo-provider" / "Pulumi.yaml"
    record = root / "docs" / "spikes" / "contabo-provider.md"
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

    Version equality is asserted on the committed files at every state. The
    full ``check_pin`` must pass only once the record is signed (non-empty
    ``content_sha256``), so the unsigned pre-review record stays green here,
    while a bumped copy of ``Pulumi.yaml`` always fails the guard.
    """
    root = Path(__file__).resolve().parents[2]
    pulumi_text = (root / "spikes" / "contabo-provider" / "Pulumi.yaml").read_text(
        encoding="utf-8"
    )
    record_text = (root / "docs" / "spikes" / "contabo-provider.md").read_text(
        encoding="utf-8"
    )
    _front_text, front, _body = guard.split_record(record_text)
    pinned = guard.read_pinned_version(pulumi_text)
    assert front["provider_version"] == pinned
    result = guard.check_pin(pulumi_text, record_text)
    if front["content_sha256"]:
        assert result.ok, result.findings
    bumped = pulumi_text.replace(f"- {pinned}\n", "- 9.9.9\n")
    assert guard.read_pinned_version(bumped) == "9.9.9"
    bumped_result = guard.check_pin(bumped, record_text)
    assert not bumped_result.ok
    assert any("9.9.9" in finding for finding in bumped_result.findings)


def test_main_requires_a_command() -> None:
    """Argparse usage errors exit 2."""
    with pytest.raises(SystemExit) as raised:
        guard.main([])
    assert raised.value.code == 2
