"""Pre-apply guards for the pinned Contabo Terraform-bridge provider (issue 749).

The guards read Pulumi files, committed stack config, ``pulumi preview --json``
output and Contabo API JSON from local files only. They never call the network
and they only report property names, resource URNs, ids and network values,
never credential values. No guard can be overridden from the command line.

The ``preview`` command also runs ``check_zero_trust`` (issue 751): every
create, update or import of a Cloudflare Zero Trust tunnel, tunnel config,
Access policy, Access application or tunnel DNS record must match the
committed ``Pulumi.<stack>.yaml`` (account id, ``zeroTrust`` zone, GitHub team
and identity provider, declared nodes) and carry only this stack's names, so a
preview of one stack cannot touch the other stack's resources.

Exit codes: 0 when every check passes, 1 when the check produced findings and 3
when an input file is missing or malformed. Argparse usage errors exit with 2.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import hashlib
import ipaddress
import json
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_INPUT = 3

DESCRIPTION = "Pre-apply guards for the pinned Contabo Terraform-bridge provider."
PACKAGE_NAME = "contabo"
PROVIDER_SOURCE = "terraform-provider"
PROVIDER_NAME = "contabo/contabo"
EXACT_VERSION = re.compile(r"\d+\.\d+\.\d+")
FRONT_MATTER_OPEN = "---\n"
FRONT_MATTER_CLOSE = "\n---\n"
RECORD_KEYS = ("provider_version", "reviewed_by", "reviewed_on", "content_sha256")
# ``sign`` rewrites the signed keys line by line, so it supports only
# single-line scalars for them; block scalars such as ``|-`` are refused.
BLOCK_SCALAR = re.compile(r"[|>][0-9+-]*\s*(?:#.*)?")
# Changing any of these reinstalls a Contabo server and wipes its disk. They
# must be exactly the ``ignoreChanges`` of every instance and never change.
REINSTALL_PROPERTIES = ("userData", "imageId", "rootPassword", "sshKeys")
# Instances ignore the reinstall properties and region. The provider never
# reads region back, so an imported server would otherwise always plan a
# region update; a live server cannot move region.
IGNORED_PROPERTIES = (*REINSTALL_PROPERTIES, "region")
# Operations that delete, replace or forget a protected resource. The last
# three are the import-replacement and state-removal (discard) variants.
DESTRUCTIVE_OPS = frozenset(
    {
        "delete",
        "replace",
        "create-replacement",
        "delete-replaced",
        "import-replacement",
        "discard",
        "discard-replaced",
    }
)
PROTECTED_KINDS = ("Instance", "Firewall")
# Issue 386: Cloudflare R2 resources of ``pulumi/clusters``. The first three
# may be created or updated (with protect and retainOnDelete); the zone is
# protected from any destructive step but stays off the allowlist until a story
# that declares one.
# Issue 751: the Zero Trust resources of ``pulumi/clusters/_zero_trust.py`` (two
# tunnel types, Access policy and application, and the proxied tunnel DNS
# record) follow the same rule: create/update allowed with protect and
# retainOnDelete, every destructive step refused. A DnsRecord must also be a
# proxied CNAME to ``<id>.cfargotunnel.com``.
R2_BUCKET_TYPE = "cloudflare:index/r2Bucket:R2Bucket"
R2_LIFECYCLE_TYPE = "cloudflare:index/r2BucketLifecycle:R2BucketLifecycle"
R2_LOCK_TYPE = "cloudflare:index/r2BucketLock:R2BucketLock"
CLOUDFLARE_ZONE_TYPE = "cloudflare:index/zone:Zone"
ZT_TUNNEL_TYPE = (
    "cloudflare:index/zeroTrustTunnelCloudflared:ZeroTrustTunnelCloudflared"
)
ZT_TUNNEL_CONFIG_TYPE = (
    "cloudflare:index/zeroTrustTunnelCloudflaredConfig:ZeroTrustTunnelCloudflaredConfig"
)
ZT_ACCESS_POLICY_TYPE = "cloudflare:index/zeroTrustAccessPolicy:ZeroTrustAccessPolicy"
ZT_ACCESS_APPLICATION_TYPE = (
    "cloudflare:index/zeroTrustAccessApplication:ZeroTrustAccessApplication"
)
DNS_RECORD_TYPE = "cloudflare:index/dnsRecord:DnsRecord"
# Issue 691: edge TLS zone settings and the Free managed WAF ruleset of
# ``pulumi/clusters/_edge_tls.py``. Only the exact values below may be applied,
# so a PR cannot silently weaken TLS; every destructive step is refused.
ZONE_SETTING_TYPE = "cloudflare:index/zoneSetting:ZoneSetting"
RULESET_TYPE = "cloudflare:index/ruleset:Ruleset"
EDGE_ZONE_SETTINGS = frozenset(
    {
        ("always_use_https", "on"),
        ("min_tls_version", "1.2"),
        ("tls_1_3", "on"),
    }
)
FREE_MANAGED_RULESET_ID = "77454fe2d30c4220b5701f6fdfb893ba"
WAF_PHASE = "http_request_firewall_managed"
EDGE_TLS_TYPES = frozenset({ZONE_SETTING_TYPE, RULESET_TYPE})
R2_TYPES = frozenset({R2_BUCKET_TYPE, R2_LIFECYCLE_TYPE, R2_LOCK_TYPE})
ZERO_TRUST_TYPES = frozenset(
    {
        ZT_TUNNEL_TYPE,
        ZT_TUNNEL_CONFIG_TYPE,
        ZT_ACCESS_POLICY_TYPE,
        ZT_ACCESS_APPLICATION_TYPE,
        DNS_RECORD_TYPE,
    }
)
CLOUDFLARE_ALLOWED_TYPES = frozenset({*R2_TYPES, *ZERO_TRUST_TYPES, *EDGE_TLS_TYPES})
CLOUDFLARE_PROTECTED_TYPES = frozenset(
    {*CLOUDFLARE_ALLOWED_TYPES, CLOUDFLARE_ZONE_TYPE}
)
TUNNEL_CNAME_SUFFIX = ".cfargotunnel.com"
# Pulumi's preview prints a not-yet-known value (a tunnel id) as this string.
UNKNOWN_PLACEHOLDER = "04da6788-b8d2-436e-b188-3c8cd8e3f7e4"
DELETE_TRANSITION_KEY = "deleteobjectstransition"
# Buckets each stack may declare; mirrors pulumi/clusters/_r2_layout.py
# (``buckets_for_stack``), which a unit test keeps in sync.
R2_STACK_BUCKETS = {
    "prod": frozenset({"backups-etcd"}),
    "main": frozenset({"backups-etcd"}),
    "test": frozenset({"backups-etcd-rehearsal"}),
    "rehearsal": frozenset({"backups-etcd-rehearsal"}),
}
R2_JURISDICTION = "default"
# fix-brief-5: every non-same/read preview step must carry a resource type on
# this allowlist. Anything else (an unexpected Contabo resource type such as
# ObjectStorage or PrivateNetwork, which this stack never declares) is
# refused outright, derived purely from the existing guard helpers.
SAME_OR_READ_OPS = frozenset({"same", "read"})
PULUMI_STACK_TYPE = "pulumi:pulumi:Stack"
PULUMI_PROVIDER_PREFIX = "pulumi:providers:"
# A property key matching this name (any case, any separator) is refused on
# any Instance step; servers are adopted only through the committed
# importId, never a resource input or a property the provider diffs.
EXISTING_INSTANCE_ID_KEY = "existinginstanceid"
# Committed stack config (``Pulumi.<stack>.yaml``); non-secret values only.
CONFIG_NAMESPACE = "contabo-clusters"
NODES_KEY = f"{CONFIG_NAMESPACE}:nodes"
PRODUCT_KEY = f"{CONFIG_NAMESPACE}:productId"
REGION_KEY = f"{CONFIG_NAMESPACE}:region"
IMAGE_KEY = f"{CONFIG_NAMESPACE}:image"
ETCD_BUCKET_KEY = f"{CONFIG_NAMESPACE}:etcdS3Bucket"
SEALING_KEY = f"{CONFIG_NAMESPACE}:sealingCertSha256"
SSH_KEYS_KEY = f"{CONFIG_NAMESPACE}:sshKeySecretIds"
# Issue 389 (S1.8): the non-secret reinstall inputs of the stack files.
WIREGUARD_NETWORK = ipaddress.ip_network("10.89.0.0/16")
WIREGUARD_PUBLIC_KEY = re.compile(r"[A-Za-z0-9+/]{43}=")
IMAGE_NAME = re.compile(r"[a-z0-9][a-z0-9.-]{0,63}")
BUCKET_NAME = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")
SEALING_FINGERPRINT = re.compile(r"[0-9a-f]{64}")
REINSTALL_ROLES = ("init", "join")
REINSTALL_GENERATIONS = range(1, 1001)
ATTACH_KEY = f"{CONFIG_NAMESPACE}:firewallAttach"
ZERO_TRUST_KEY = f"{CONFIG_NAMESPACE}:zeroTrust"
ACCOUNT_ID_KEY = f"{CONFIG_NAMESPACE}:cloudflareAccountId"
# Retired by S1.3 (issue 384): peers come from the instance outputs now, so a
# committed source list would be dead config that looks authoritative.
ATTACH_STRINGS = ("true", "false")
LEGACY_SOURCE_KEY = f"{CONFIG_NAMESPACE}:firewallSourceIpv4"
PLACEHOLDER_PREFIX = "REPLACE_WITH_"
MAX_NODES = 4
STACK_NODE_LIMITS = {"main": 3, "rehearsal": 1}
# H1, reworded (fix-brief-5): this is a safety net, not a trusted constant.
# Since fix-brief-4 collapsed the separate trusted checkout, this file runs
# from the same ref as the pull request under review, so a write-access PR
# author could edit this cap in the same commit as a raised
# STACK_NODE_LIMITS. Against that threat model the only real boundary is
# write access itself (intake's permission check) plus @Kravalg's
# environment approval for every `up`; this constant only stops an
# accidental extra node in committed config from silently creating more
# servers than were reviewed. `main` imports the benchmark VPS and may
# create at most its two remaining nodes; the rehearsal node is always
# adopted by hand and is never created by CI.
STACK_CREATE_LIMITS = {"main": 2, "rehearsal": 0}
# For an Instance `update` step, only these properties may change; every
# other changed property is refused (M1), even when it is not one of the
# four reinstall properties below.
INSTANCE_UPDATE_ALLOWED_PROPERTIES = frozenset({"displayName"})
STACK_FILE = re.compile(r"Pulumi\.([a-z][a-z0-9-]*)\.yaml")
NODE_NAME = re.compile(r"[a-z][a-z0-9-]{0,39}")
IMPORT_ID = re.compile(r"\d{1,20}")
NODE_KEYS = frozenset(
    {
        "name",
        "importId",
        "displayName",
        "wireguardIp",
        "wireguardPublicKey",
        "reinstall",
    }
)
OPEN_NETWORKS = frozenset(
    {ipaddress.ip_network("0.0.0.0/0"), ipaddress.ip_network("::/0")}
)
ADDRESS_FAMILIES = {"ipv4": 4, "ipv6": 6}
# The Terraform bridge may pluralise list properties (``inbounds``, ``ipv4s``)
# and camelCase nested names (``srcCidr``); accept both spellings. The 0.1.44
# schema declares ``rules``, ``inbound`` and ``src_cidr`` as block lists, so a
# rule source may arrive as an object or as a list of blocks (``srcCidrs``).
# Provider schema names, pinned to the generated SDK (``pulumi_contabo``
# ``_inputs.py``, ``FirewallRuleArgsDict`` -> ``inbounds``,
# ``FirewallRuleInboundArgsDict`` -> ``dest_ports``, ``src_cidrs``, ``protocol``,
# ``action``, ``status``, ``FirewallRuleInboundSrcCidrArgsDict`` -> ``ipv4s``,
# ``ipv6s``); the wire form is camelCase. The singular spellings below are NOT
# provider names: the Terraform bridge drops them silently, so a rule written
# with them is no rule at all (the #791 firewall was created that way).
FAMILY_KEYS = {"ipv4": ("ipv4s",), "ipv6": ("ipv6s",)}
INBOUND_KEYS = ("inbounds",)
SOURCE_KEYS = ("src_cidrs", "srcCidrs")
PORT_KEYS = ("dest_ports", "destPorts")
LEGACY_KEYS = frozenset({"inbound", "src_cidr", "srcCidr", "ipv4", "ipv6"})
# Keys the guard understands; any other key is refused (fail closed), so a
# provider-side spelling it does not read can never carry an unchecked source.
RULES_BLOCK_KEYS = frozenset(INBOUND_KEYS)
RULE_KEYS = frozenset({"protocol", "action", "status", *PORT_KEYS, *SOURCE_KEYS})
SOURCE_BLOCK_KEYS = frozenset(key for keys in FAMILY_KEYS.values() for key in keys)
# S1.3 port set (mirrors ``pulumi/clusters/cluster_network.py``; a unit test
# keeps them equal). The provider layer accepts only the WireGuard port; the k3s
# ports are reachable only inside wg0 through the host layer.
ALLOWED_PORTS = {"udp": frozenset({"51820"})}


class GuardInputError(ValueError):
    """Raised when a guard input is missing, unreadable or malformed."""


class GuardYamlSyntaxError(GuardInputError):
    """Raised when YAML text itself fails to parse.

    A distinct subtype from the semantic "well-formed YAML but the pin or
    record content is wrong" errors ``read_pinned_version`` also raises:
    ``check_pin`` must let a syntax error reach the CLI as an input error
    (exit 3) instead of folding it into a ``pin`` finding (exit 1).
    """


@dataclass(frozen=True)
class GuardResult:
    """Outcome of one guard check with its human-readable findings."""

    check: str
    findings: tuple[str, ...]

    @property
    def ok(self) -> bool:
        """Return True when the check produced no findings."""
        return not self.findings

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable summary of the result."""
        return {"check": self.check, "ok": self.ok, "findings": list(self.findings)}


# --------------------------------------------------------------------------- pin


def _load_yaml(text: str, label: str) -> Any:
    """Parse YAML text or raise a guard input error naming the input."""
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise GuardYamlSyntaxError(f"{label} is not valid YAML") from error


def read_pinned_version(pulumi_yaml_text: str) -> str:
    """Return the exact provider version pinned in the project ``Pulumi.yaml``.

    The package must come from ``terraform-provider`` with the parameters
    ``[contabo/contabo, x.y.z]``. Ranges, operators and missing pins raise.
    """
    document = _load_yaml(pulumi_yaml_text, "Pulumi.yaml")
    packages = document.get("packages") if isinstance(document, dict) else None
    package = packages.get(PACKAGE_NAME) if isinstance(packages, dict) else None
    if not isinstance(package, dict):
        raise GuardInputError("Pulumi.yaml has no packages.contabo entry")
    if package.get("source") != PROVIDER_SOURCE:
        raise GuardInputError("packages.contabo.source must be terraform-provider")
    parameters = package.get("parameters")
    if (
        not isinstance(parameters, list)
        or len(parameters) != 2
        or parameters[0] != PROVIDER_NAME
    ):
        raise GuardInputError(
            "packages.contabo.parameters must be [contabo/contabo, <exact x.y.z>]"
        )
    version = parameters[1]
    if not isinstance(version, str) or not EXACT_VERSION.fullmatch(version):
        raise GuardInputError(
            "the contabo provider version must be an exact x.y.z pin, not a range"
        )
    return version


def _scalar(value: object) -> str:
    """Render a front-matter scalar as text; empty for missing values."""
    if value is None:
        return ""
    if isinstance(value, datetime.date):
        return value.isoformat()
    return str(value)


def split_record(text: str) -> tuple[str, dict[str, str], str]:
    """Split the record into front-matter text, the signed keys and the body."""
    if not text.startswith(FRONT_MATTER_OPEN):
        raise GuardInputError("the record must start with YAML front matter")
    end = text.find(FRONT_MATTER_CLOSE, len(FRONT_MATTER_OPEN) - 1)
    if end < 0:
        raise GuardInputError("the record front matter is not closed")
    front_text = text[len(FRONT_MATTER_OPEN) : end]
    front = (
        _load_yaml(front_text, "record front matter") if front_text.strip() else None
    )
    if not isinstance(front, dict):
        raise GuardInputError("the record front matter must be a mapping")
    values = {key: _scalar(front.get(key)) for key in RECORD_KEYS}
    return front_text, values, text[end + len(FRONT_MATTER_CLOSE) :]


def content_sha256(provider_version: str, body: str) -> str:
    """Return the signed digest: SHA-256 of ``provider_version``, LF, body.

    Covering the version means that editing only the front-matter
    ``provider_version`` (without a new review and ``sign``) breaks the hash.
    """
    signed = f"{provider_version}\n{body}"
    return hashlib.sha256(signed.encode("utf-8")).hexdigest()


def check_pin(pulumi_yaml_text: str, record_text: str) -> GuardResult:
    """Require the exact pin to match the recorded provider version."""
    findings: list[str] = []
    try:
        pinned: str | None = read_pinned_version(pulumi_yaml_text)
    except GuardYamlSyntaxError:
        raise
    except GuardInputError as error:
        findings.append(str(error))
        pinned = None
    _front_text, front, _body = split_record(record_text)
    if pinned is not None and front["provider_version"] != pinned:
        signed = front["provider_version"] or "<none>"
        findings.append(
            f"Pulumi.yaml pins contabo {pinned} but the record is signed for "
            f"{signed}; re-read the record, re-verify P1 to P5 and sign it"
        )
    # Owner decision 2026-12-20: the review signature is optional; only the
    # recorded provider_version must match the exact pin.
    return GuardResult("pin", tuple(findings))


def _validate_review(reviewed_by: str, reviewed_on: str) -> None:
    """Reject empty or multi-line reviewer names and non-ISO review dates."""
    if not reviewed_by.strip() or "\n" in reviewed_by or "\r" in reviewed_by:
        raise GuardInputError("reviewed_by must be a non-empty single line")
    try:
        parsed = datetime.date.fromisoformat(reviewed_on)
    except ValueError as error:
        raise GuardInputError("reviewed_on must be an ISO date YYYY-MM-DD") from error
    if parsed.isoformat() != reviewed_on:
        raise GuardInputError("reviewed_on must be an ISO date YYYY-MM-DD")


def _reject_unsupported_forms(front_text: str) -> None:
    """Refuse signed keys whose value is a block scalar or spans several lines."""
    lines = front_text.split("\n")
    for index, line in enumerate(lines):
        key, separator, value = line.partition(":")
        if not separator or key not in RECORD_KEYS:
            continue
        following = lines[index + 1] if index + 1 < len(lines) else ""
        if BLOCK_SCALAR.fullmatch(value.strip()) or following[:1] in (" ", "\t"):
            raise GuardInputError(
                f"front matter {key} uses a block or multi-line value; sign "
                "supports only single-line scalars, so the record was not written"
            )


def _rewrite_front_matter(front_text: str, values: Mapping[str, str]) -> str:
    """Replace or append the signed top-level keys; keep every other line."""
    pending = dict(values)
    lines: list[str] = []
    for line in front_text.split("\n"):
        key = line.split(":", 1)[0]
        if ":" in line and key in pending:
            lines.append(f"{key}: {json.dumps(pending.pop(key))}")
        else:
            lines.append(line)
    lines.extend(f"{key}: {json.dumps(value)}" for key, value in pending.items())
    return "\n".join(lines)


def sign_record(
    record_text: str, pinned_version: str, reviewed_by: str, reviewed_on: str
) -> str:
    """Return the record signed for the pinned version and the current body.

    Signing needs a new review: the ``reviewed_by``/``reviewed_on`` pair must
    differ from the pair already recorded.
    """
    _validate_review(reviewed_by, reviewed_on)
    front_text, front, body = split_record(record_text)
    if (front["reviewed_by"], front["reviewed_on"]) == (reviewed_by, reviewed_on):
        raise GuardInputError(
            "sign needs a new reviewed_by/reviewed_on pair; re-read the record first"
        )
    _reject_unsupported_forms(front_text)
    values = {
        "provider_version": pinned_version,
        "reviewed_by": reviewed_by,
        "reviewed_on": reviewed_on,
        "content_sha256": content_sha256(pinned_version, body),
    }
    rewritten = _rewrite_front_matter(front_text, values)
    signed = f"{FRONT_MATTER_OPEN}{rewritten}{FRONT_MATTER_CLOSE}{body}"
    _front, written, written_body = split_record(signed)
    if written != values or written_body != body:
        raise GuardInputError(
            "sign would not produce the signed values (duplicate or unsupported "
            "front-matter keys); the record was not written"
        )
    return signed


def write_record(path: Path, text: str) -> None:
    """Replace the record through a sibling temp file; keep it on failure."""
    staging = path.with_name(f"{path.name}.sign.tmp")
    try:
        staging.write_text(text, encoding="utf-8")
        os.replace(staging, path)
    except OSError as error:
        with contextlib.suppress(OSError):
            staging.unlink(missing_ok=True)
        raise GuardInputError(f"cannot write {path}; it was left unchanged") from error


# ---------------------------------------------------------------------- firewall


def is_contabo_type(type_token: object, kind: str) -> bool:
    """Return True for a Contabo resource type token of the given kind."""
    return (
        isinstance(type_token, str)
        and type_token.startswith(f"{PACKAGE_NAME}:")
        and type_token.endswith(f":{kind}")
    )


def is_allowlisted_type(type_token: object) -> bool:
    """Return True for a resource type this stack is allowed to change.

    A protected Contabo Instance or Firewall, the Pulumi stack
    pseudo-resource, or any provider resource (``pulumi:providers:*``, a
    package install/configure step, never a Contabo server or firewall).
    """
    if any(is_contabo_type(type_token, kind) for kind in PROTECTED_KINDS):
        return True
    return isinstance(type_token, str) and (
        type_token in CLOUDFLARE_ALLOWED_TYPES
        or type_token == PULUMI_STACK_TYPE
        or type_token.startswith(PULUMI_PROVIDER_PREFIX)
    )


def _normalized_key(name: object) -> str:
    """Lower-case a property name and drop separators for loose matching."""
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def _existing_instance_id_findings(step: Mapping[str, Any], urn: str) -> list[str]:
    """Refuse a non-empty existingInstanceId on an Instance step's inputs.

    The provider is asked to adopt a server only through the committed
    ``importId``; an ``existingInstanceId`` input or changed property would
    let the Pulumi program itself alias an existing server outside the
    guarded import path.
    """
    findings: list[str] = []
    inputs = step_state(step).get("inputs")
    if isinstance(inputs, Mapping):
        for key, value in inputs.items():
            if _normalized_key(key) == EXISTING_INSTANCE_ID_KEY and value not in (
                None,
                "",
            ):
                findings.append(
                    f"{urn} sets {key} to {value!r}; servers are adopted only "
                    "through the committed importId, never a resource input"
                )
    for name in changed_properties(step):
        if _normalized_key(name) == EXISTING_INSTANCE_ID_KEY:
            findings.append(
                f"{urn} changes {name}; servers are adopted only through the "
                "committed importId, never a resource input"
            )
    return findings


def _as_list(value: object) -> list[Any]:
    """Wrap a single value in a list; keep lists unchanged."""
    return value if isinstance(value, list) else [value]


def step_state(step: Mapping[str, Any]) -> Mapping[str, Any]:
    """Return the new state of a preview step, or the old state for deletes."""
    for key in ("newState", "oldState"):
        state = step.get(key)
        if isinstance(state, Mapping):
            return state
    return {}


def _require_mapping(value: object, message: str) -> Mapping[str, Any]:
    """Return a JSON object as a typed mapping or raise a guard input error."""
    if not isinstance(value, Mapping):
        raise GuardInputError(message)
    return cast("Mapping[str, Any]", value)


def extract_firewalls(value: object) -> list[Mapping[str, Any]]:
    """Return firewall specs from preview JSON or a single firewall spec."""
    document = _require_mapping(value, "the firewall input must be a JSON object")
    steps = document.get("steps")
    if steps is None:
        if "rules" not in document:
            raise GuardInputError(
                "the firewall input has neither steps nor rules; it is not a "
                "preview or a firewall spec"
            )
        return [document]
    if not isinstance(steps, list):
        raise GuardInputError("preview steps must be a list")
    firewalls: list[Mapping[str, Any]] = []
    for step in steps:
        if not isinstance(step, Mapping) or step.get("op") == "delete":
            continue
        state = step_state(step)
        inputs = state.get("inputs")
        if is_contabo_type(state.get("type"), "Firewall") and isinstance(
            inputs, Mapping
        ):
            firewalls.append(inputs)
    return firewalls


def _key_findings(
    label: str, block: Mapping[str, Any], allowed: frozenset[str]
) -> list[str]:
    """Refuse keys outside the provider schema; legacy names are ignored silently."""
    findings: list[str] = []
    legacy = sorted(str(key) for key in set(block) & LEGACY_KEYS)
    if legacy:
        findings.append(
            f"{label} uses {legacy}, which the provider ignores silently; the rule "
            "would be dropped. Use inbounds, src_cidrs, ipv4s and ipv6s"
        )
    unknown = sorted(str(key) for key in set(block) - allowed - LEGACY_KEYS)
    if unknown:
        findings.append(f"{label} has unknown keys {unknown}")
    return findings


def _inbound_rules(firewall: Mapping[str, Any]) -> tuple[list[Any], list[str]]:
    """Return every inbound rule of a firewall spec and the shape findings.

    Fails closed: a ``rules`` or ``inbound`` value that is not a list (for
    example the preview's unknown-value string sentinel) is a finding, never
    silently skipped.
    """
    rules: list[Any] = []
    findings: list[str] = []
    blocks = firewall.get("rules")
    if blocks is None:
        return rules, findings
    if not isinstance(blocks, list):
        return rules, ["firewall rules are not a list; the rules cannot be verified"]
    for block in blocks:
        if not isinstance(block, Mapping):
            findings.append("a firewall rules block is not an object")
            continue
        findings.extend(
            _key_findings("a firewall rules block", block, RULES_BLOCK_KEYS)
        )
        for key in INBOUND_KEYS:
            value = block.get(key)
            if value is None:
                continue
            if isinstance(value, list):
                rules.extend(value)
            else:
                findings.append(f"firewall {key} is not a list; it cannot be verified")
    return rules, findings


def _check_network(label: str, family: str, value: object) -> list[str]:
    """Validate one source of an inbound rule: a single IPv4 host, never open."""
    if not isinstance(value, str) or not value.strip():
        return [f"{label} has an empty {family} source"]
    try:
        network = ipaddress.ip_network(value.strip(), strict=False)
    except ValueError:
        return [f"{label} has an invalid {family} source {value!r}"]
    if network.version != ADDRESS_FAMILIES[family]:
        return [f"{label} lists {value!r} under {family}"]
    if network in OPEN_NETWORKS:
        return [f"{label} opens {value!r} to the internet; no override is allowed"]
    if network.version != 4 or network.prefixlen != network.max_prefixlen:
        return [f"{label} source {value!r} is not a single IPv4 /32 host"]
    return []


def _source_entries(src: object) -> list[tuple[str, object]] | None:
    """Flatten ``src_cidr`` blocks into (family, value) pairs; None if malformed."""
    if not isinstance(src, list):
        return None
    entries: list[tuple[str, object]] = []
    for block in src:
        if not isinstance(block, Mapping):
            return None
        for family, keys in FAMILY_KEYS.items():
            for key in keys:
                values = block.get(key)
                if values is None:
                    continue
                if not isinstance(values, list):
                    return None
                entries.extend((family, value) for value in values)
    return entries


def _first_value(rule: Mapping[str, Any], keys: Sequence[str]) -> object:
    """Return the first non-null value of a rule under the given spellings."""
    for key in keys:
        if rule.get(key) is not None:
            return rule[key]
    return None


def _check_ports(label: str, protocol: object, ports: object) -> list[str]:
    """Refuse a protocol or port outside the S1.3 peer set; no port means all."""
    if not isinstance(protocol, str) or protocol.lower() not in ALLOWED_PORTS:
        return [f"{label} protocol {protocol!r} is not allowed; only udp is"]
    if not isinstance(ports, list) or not ports:
        return [f"{label} has no dest_ports list; Contabo would open every port"]
    allowed = ALLOWED_PORTS[protocol.lower()]
    findings: list[str] = []
    for port in ports:
        valid = isinstance(port, (str, int)) and not isinstance(port, bool)
        if not valid or str(port) not in allowed:
            findings.append(
                f"{label} accepts {protocol} port {port!r} outside the peer set "
                f"{sorted(allowed)}"
            )
    return findings


def check_inbound_rule(label: str, rule: object) -> list[str]:
    """Require single-host sources, a known protocol and only peer-set ports."""
    if not isinstance(rule, Mapping):
        return [f"{label} is not an object"]
    typed = cast("Mapping[str, Any]", rule)
    findings = _check_ports(
        label, typed.get("protocol"), _first_value(typed, PORT_KEYS)
    )
    findings.extend(_key_findings(label, typed, RULE_KEYS))
    src = _first_value(typed, SOURCE_KEYS)
    if isinstance(src, list):
        for block in src:
            if isinstance(block, Mapping):
                findings.extend(_key_findings(label, block, SOURCE_BLOCK_KEYS))
    if src is None:
        return [
            *findings,
            f"{label} has no src_cidr; the provider is reported to panic on it",
        ]
    entries = _source_entries(src)
    if entries is None:
        return [*findings, f"{label} has a malformed src_cidr"]
    if not entries:
        return [
            *findings,
            f"{label} has an empty src_cidr; the provider is reported to panic",
        ]
    for family, value in entries:
        findings.extend(_check_network(label, family, value))
    return findings


def check_firewall(document: object) -> GuardResult:
    """Validate every inbound rule of every firewall in the input."""
    findings: list[str] = []
    for firewall_index, firewall in enumerate(extract_firewalls(document)):
        rules, shape_findings = _inbound_rules(firewall)
        findings.extend(shape_findings)
        for rule_index, rule in enumerate(rules):
            label = f"firewall {firewall_index} inbound rule {rule_index}"
            findings.extend(check_inbound_rule(label, rule))
    return GuardResult("firewall", tuple(findings))


def check_stack_firewall(config: StackConfig) -> GuardResult:
    """Check the committed firewall settings of one stack file.

    ``firewallAttach``, when present, must be a boolean or the exact strings
    ``"true"`` or ``"false"`` (Pulumi stores config values as strings and
    ``pulumi.Config.get_bool`` parses only those two); anything else, such as
    ``"False"`` or ``"yes"``, is refused. The retired
    ``firewallSourceIpv4`` key must be gone.
    """
    findings: list[str] = []
    if config.legacy_source_key:
        findings.append(
            f"Pulumi.{config.stack}.yaml still sets {LEGACY_SOURCE_KEY}; peers "
            "come from the instance outputs, remove the key"
        )
    attach = config.firewall_attach
    if attach is not None and not (
        isinstance(attach, bool) or attach in ATTACH_STRINGS
    ):
        findings.append(
            f"Pulumi.{config.stack}.yaml {ATTACH_KEY} must be a boolean, "
            f"not {config.firewall_attach!r}"
        )
    return GuardResult("firewall-config", tuple(findings))


# ----------------------------------------------------------------------- product


def desired_product_id(value: object) -> str:
    """Return the desired product id from ``{"productId": ...}`` JSON."""
    document = _require_mapping(
        value, "the desired product input must be a JSON object"
    )
    value = document.get("productId", document.get("product_id"))
    if not isinstance(value, str) or not value:
        raise GuardInputError("the desired product input has no productId")
    return value


def _api_instances(document: object) -> list[Any]:
    """Return the instance records of a Contabo API instance response."""
    if not isinstance(document, Mapping):
        raise GuardInputError("the live product input must be a JSON object")
    data = cast("Mapping[str, Any]", document).get("data")
    if data is None:
        return [document]
    if not isinstance(data, list):
        raise GuardInputError("the live product input data must be a list")
    return data


def live_product_id(document: object, instance_id: str | None = None) -> str:
    """Return the API product id of one instance from Contabo API JSON."""
    instances = [item for item in _api_instances(document) if isinstance(item, Mapping)]
    if instance_id is not None:
        instances = [
            item for item in instances if str(item.get("instanceId")) == instance_id
        ]
    if len(instances) != 1:
        raise GuardInputError(
            "the live product input must identify exactly one instance; "
            "pass --instance-id"
        )
    value = instances[0].get("productId")
    if not isinstance(value, str) or not value:
        raise GuardInputError("the live instance has no productId")
    return value


def check_product(desired: str, live: str, instance_label: str = "") -> GuardResult:
    """Fail when the desired product differs from the product the API reports."""
    if desired == live:
        return GuardResult("product", ())
    target = f" for instance {instance_label}" if instance_label else ""
    return GuardResult(
        "product",
        (
            f"desired product_id {desired} differs from the Contabo API product "
            f"{live}{target}; the provider silently ignores product_id changes, "
            "so upgrade through Contabo and then align the code",
        ),
    )


# ------------------------------------------------------------------ stack config


def is_placeholder(value: object) -> bool:
    """Return True for a committed ``REPLACE_WITH_...`` placeholder value."""
    return isinstance(value, str) and value.startswith(PLACEHOLDER_PREFIX)


@dataclass(frozen=True)
class StackNode:
    """One declared server of a stack, optionally adopted by instance id."""

    name: str
    import_id: str | None = None
    display_name: str | None = None
    wireguard_ip: str | None = None
    wireguard_public_key: str | None = None
    reinstall_generation: int | None = None
    reinstall_role: str | None = None
    previous_member_removed: int | None = None

    @property
    def import_unset(self) -> bool:
        """Return True while the import id is still the committed placeholder."""
        return is_placeholder(self.import_id)

    @property
    def imports(self) -> bool:
        """Return True when the node adopts an existing server by its id."""
        return self.import_id is not None and not self.import_unset


@dataclass(frozen=True)
class StackConfig:
    """The non-secret config of one committed ``Pulumi.<stack>.yaml`` file."""

    stack: str
    nodes: tuple[StackNode, ...]
    product_id: str
    region: str
    firewall_attach: object = None
    legacy_source_key: bool = False
    image: str | None = None
    etcd_s3_bucket: str | None = None
    sealing_key_fingerprint: str | None = None
    ssh_key_secret_ids: tuple[int, ...] = ()
    zone_id: str | None = None
    zone_name: str | None = None
    account_id: str | None = None
    access_github_team: str | None = None
    access_idp_id: str | None = None


def stack_name(path: Path) -> str:
    """Return the stack name of a ``Pulumi.<stack>.yaml`` path."""
    match = STACK_FILE.fullmatch(path.name)
    if match is None:
        raise GuardInputError(f"{path.name} is not a Pulumi.<stack>.yaml file")
    return match.group(1)


def _reject_secure(value: object, label: str) -> None:
    """Refuse encrypted ``secure:`` values; committed config is non-secret."""
    if isinstance(value, Mapping):
        if "secure" in value:
            raise GuardInputError(
                f"{label} holds a secure value; commit non-secret config only"
            )
        children: list[object] = list(value.values())
    else:
        children = value if isinstance(value, list) else []
    for child in children:
        _reject_secure(child, label)


def _config_string(config: Mapping[str, Any], key: str, label: str) -> str:
    """Return a required non-empty string config value."""
    value = config.get(key)
    if not isinstance(value, str) or not value.strip():
        raise GuardInputError(f"{label} needs a non-empty {key}")
    return value


def _import_id(node: Mapping[str, Any], label: str) -> str | None:
    """Return a node's numeric import id or its placeholder; None if absent."""
    value = node.get("importId")
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str) or not (
        is_placeholder(value) or IMPORT_ID.fullmatch(value)
    ):
        raise GuardInputError(
            f"{label} importId must be a numeric Contabo instance id or a "
            f"{PLACEHOLDER_PREFIX} placeholder"
        )
    return value


def _wireguard_ip(node: Mapping[str, Any], label: str) -> str | None:
    """Return a node's WireGuard address inside 10.89.0.0/16; None if absent."""
    value = node.get("wireguardIp")
    if value is None:
        return None
    try:
        address = ipaddress.IPv4Address(value) if isinstance(value, str) else None
    except ValueError:
        address = None
    if address is None or address not in WIREGUARD_NETWORK:
        raise GuardInputError(
            f"{label} wireguardIp must be an IPv4 address inside {WIREGUARD_NETWORK}"
        )
    return str(address)


def _wireguard_public_key(node: Mapping[str, Any], label: str) -> str | None:
    """Return a node's WireGuard public key or its placeholder; None if absent."""
    value = node.get("wireguardPublicKey")
    if value is None:
        return None
    if not isinstance(value, str) or not (
        is_placeholder(value) or WIREGUARD_PUBLIC_KEY.fullmatch(value)
    ):
        raise GuardInputError(
            f"{label} wireguardPublicKey must be a 44-character base64 key or a "
            f"{PLACEHOLDER_PREFIX} placeholder"
        )
    return value


def _parse_removed(entry: Mapping[str, Any], label: str) -> int | None:
    """Return the optional ``previousMemberRemoved`` integer (at least 1)."""
    if "previousMemberRemoved" not in entry:
        return None
    removed = entry["previousMemberRemoved"]
    if not isinstance(removed, int) or isinstance(removed, bool) or removed < 1:
        raise GuardInputError(
            f"{label} reinstall previousMemberRemoved must be an integer of at "
            "least 1 equal to the reinstall generation"
        )
    return removed


def _parse_reinstall(
    value: object, label: str
) -> tuple[int | None, str | None, int | None]:
    """Validate a node's optional ``reinstall`` trigger.

    Returns the generation, the role and the reviewed ``previousMemberRemoved``
    acknowledgement (an optional integer that must equal the generation to count;
    valid only inside ``reinstall``).
    """
    if value is None:
        return None, None, None
    entry = _require_mapping(value, f"{label} reinstall must be a mapping")
    if (
        not {"generation", "role"}
        <= set(entry)
        <= {
            "generation",
            "role",
            "previousMemberRemoved",
        }
    ):
        raise GuardInputError(
            f"{label} reinstall needs exactly generation and role, plus the optional "
            "previousMemberRemoved"
        )
    generation = entry["generation"]
    if (
        not isinstance(generation, int)
        or isinstance(generation, bool)
        or generation not in REINSTALL_GENERATIONS
    ):
        raise GuardInputError(
            f"{label} reinstall generation must be an integer from "
            f"{REINSTALL_GENERATIONS.start} to {REINSTALL_GENERATIONS.stop - 1}"
        )
    role = entry["role"]
    if role not in REINSTALL_ROLES:
        raise GuardInputError(
            f"{label} reinstall role must be one of {list(REINSTALL_ROLES)}"
        )
    return generation, str(role), _parse_removed(entry, label)


def _parse_node(value: object, label: str) -> StackNode:
    """Validate one entry of the ``nodes`` list."""
    node = _require_mapping(value, f"{label} must be a mapping")
    unknown = sorted(set(node) - NODE_KEYS)
    if unknown:
        raise GuardInputError(f"{label} has unsupported keys {unknown}")
    name = node.get("name")
    if not isinstance(name, str) or not NODE_NAME.fullmatch(name):
        raise GuardInputError(f"{label} name must match {NODE_NAME.pattern}")
    display = node.get("displayName")
    if display is not None and (not isinstance(display, str) or not display.strip()):
        raise GuardInputError(f"{label} displayName must be a non-empty string")
    generation, role, removed = _parse_reinstall(node.get("reinstall"), label)
    return StackNode(
        name,
        _import_id(node, label),
        display,
        _wireguard_ip(node, label),
        _wireguard_public_key(node, label),
        generation,
        role,
        removed,
    )


def _parse_nodes(value: object, label: str) -> tuple[StackNode, ...]:
    """Validate the ``nodes`` list: non-empty, unique names."""
    if not isinstance(value, list) or not value:
        raise GuardInputError(f"{label} needs a non-empty {NODES_KEY} list")
    nodes = tuple(
        _parse_node(item, f"{label} node {index}") for index, item in enumerate(value)
    )
    names = [node.name for node in nodes]
    if len(set(names)) != len(names):
        raise GuardInputError(f"{label} declares duplicate node names")
    return nodes


def _optional_pattern(
    config: Mapping[str, Any], key: str, pattern: re.Pattern[str], label: str
) -> str | None:
    """Return an optional string config value matching a pattern or placeholder."""
    value = config.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not (
        is_placeholder(value) or pattern.fullmatch(value)
    ):
        raise GuardInputError(
            f"{label} {key} must match {pattern.pattern} or be a "
            f"{PLACEHOLDER_PREFIX} placeholder"
        )
    return value


def _parse_ssh_key_ids(value: object, label: str) -> tuple[int, ...]:
    """Return the optional Contabo secret ids (integers) of the rescue keys."""
    if value is None:
        return ()
    items = value if isinstance(value, list) else None
    ids = tuple(
        item
        for item in items or ()
        if isinstance(item, int) and not isinstance(item, bool) and item > 0
    )
    if items is None or len(ids) != len(items):
        raise GuardInputError(f"{label} {SSH_KEYS_KEY} must be a list of integers")
    return ids


def parse_stack_config(text: str, stack: str) -> StackConfig:
    """Parse and validate the non-secret config of one stack file."""
    label = f"Pulumi.{stack}.yaml"
    document = _load_yaml(text, label)
    config = _require_mapping(
        document.get("config") if isinstance(document, Mapping) else None,
        f"{label} has no config mapping",
    )
    _reject_secure(config, label)
    return StackConfig(
        stack=stack,
        nodes=_parse_nodes(config.get(NODES_KEY), label),
        product_id=_config_string(config, PRODUCT_KEY, label),
        region=_config_string(config, REGION_KEY, label),
        image=_optional_pattern(config, IMAGE_KEY, IMAGE_NAME, label),
        etcd_s3_bucket=_optional_pattern(config, ETCD_BUCKET_KEY, BUCKET_NAME, label),
        sealing_key_fingerprint=_optional_pattern(
            config, SEALING_KEY, SEALING_FINGERPRINT, label
        ),
        ssh_key_secret_ids=_parse_ssh_key_ids(config.get(SSH_KEYS_KEY), label),
        firewall_attach=config.get(ATTACH_KEY),
        legacy_source_key=LEGACY_SOURCE_KEY in config,
        zone_id=_zone_value(config, "zoneId"),
        zone_name=_zone_value(config, "zoneName"),
        account_id=_optional_string(config.get(ACCOUNT_ID_KEY)),
        access_github_team=_zone_value(config, "accessGithubTeam"),
        access_idp_id=_zone_value(config, "accessIdentityProviderId"),
    )


def _optional_string(value: object) -> str | None:
    """Return the value when it is a string, else None."""
    return value if isinstance(value, str) else None


def _zone_value(config: Mapping[str, Any], key: str) -> str | None:
    """Return a string of the committed ``zeroTrust`` object, else None."""
    zero_trust = config.get(ZERO_TRUST_KEY)
    value = zero_trust.get(key) if isinstance(zero_trust, Mapping) else None
    return value if isinstance(value, str) else None


def load_stack_config(path: Path) -> StackConfig:
    """Read and parse one committed ``Pulumi.<stack>.yaml`` file."""
    return parse_stack_config(_read_text(path), stack_name(path))


# -------------------------------------------------------------------- node cap


def _stack_set_findings(configs: Sequence[StackConfig]) -> list[str]:
    """Require each committed stack exactly once and within its own limit."""
    stacks = [config.stack for config in configs]
    findings = [
        f"stack {stack} must be given exactly once"
        for stack in STACK_NODE_LIMITS
        if stacks.count(stack) != 1
    ]
    for config in configs:
        limit = STACK_NODE_LIMITS.get(config.stack)
        if limit is None:
            findings.append(f"stack {config.stack} is not a committed stack")
        elif len(config.nodes) > limit:
            findings.append(
                f"stack {config.stack} declares {len(config.nodes)} nodes; "
                f"at most {limit} are approved"
            )
    return findings


def _duplicate_import_findings(configs: Sequence[StackConfig]) -> list[str]:
    """Refuse one existing server adopted by two nodes or stacks."""
    owners: dict[str, str] = {}
    findings: list[str] = []
    for config in configs:
        for node in config.nodes:
            if not node.imports:
                continue
            owner = f"{config.stack}/{node.name}"
            first = owners.setdefault(str(node.import_id), owner)
            if first != owner:
                findings.append(
                    f"{owner} imports instance {node.import_id} already "
                    f"imported by {first}"
                )
    return findings


def _duplicate_wireguard_findings(configs: Sequence[StackConfig]) -> list[str]:
    """Refuse one WireGuard address given to two nodes across both stacks."""
    owners: dict[str, str] = {}
    findings: list[str] = []
    for config in configs:
        for node in config.nodes:
            if node.wireguard_ip is None:
                continue
            if node.wireguard_ip.endswith((".0", ".255")):
                findings.append(
                    f"{config.stack}/{node.name} wireguardIp {node.wireguard_ip} "
                    "looks like a network or broadcast address"
                )
            owner = f"{config.stack}/{node.name}"
            first = owners.setdefault(node.wireguard_ip, owner)
            if first != owner:
                findings.append(
                    f"{owner} uses wireguardIp {node.wireguard_ip} already "
                    f"used by {first}"
                )
    return findings


def _duplicate_public_key_findings(configs: Sequence[StackConfig]) -> list[str]:
    """Refuse one WireGuard public key on two nodes; placeholders are exempt."""
    owners: dict[str, str] = {}
    findings: list[str] = []
    for config in configs:
        for node in config.nodes:
            key = node.wireguard_public_key
            if key is None or is_placeholder(key):
                continue
            owner = f"{config.stack}/{node.name}"
            first = owners.setdefault(key, owner)
            if first != owner:
                findings.append(f"{owner} reuses the wireguardPublicKey of {first}")
    return findings


def check_nodes(configs: Sequence[StackConfig]) -> GuardResult:
    """Cap the declared servers across every committed stack file."""
    findings = _stack_set_findings(configs)
    total = sum(len(config.nodes) for config in configs)
    if total > MAX_NODES:
        findings.append(
            f"the stacks declare {total} nodes; at most {MAX_NODES} Cloud VPS 8 "
            "NVMe servers are approved in total"
        )
    findings.extend(_duplicate_import_findings(configs))
    findings.extend(_duplicate_wireguard_findings(configs))
    findings.extend(_duplicate_public_key_findings(configs))
    return GuardResult("nodes", tuple(findings))


def check_unset_import(config: StackConfig, operation: str) -> GuardResult:
    """Refuse ``up`` while an import id is still the committed placeholder."""
    if operation != "up":
        return GuardResult("unset-import", ())
    findings = tuple(
        f"stack {config.stack} node {node.name} importId is still "
        f"{node.import_id}; set the instance id found by discover"
        for node in config.nodes
        if node.import_unset
    )
    return GuardResult("unset-import", findings)


def check_unset_product(config: StackConfig, operation: str) -> GuardResult:
    """Refuse ``up`` while the product id is still the committed placeholder."""
    if operation != "up" or not is_placeholder(config.product_id):
        return GuardResult("unset-product", ())
    return GuardResult(
        "unset-product",
        (
            f"stack {config.stack} productId is still {config.product_id}; set "
            "the Cloud VPS 8 NVMe product id reported by discover",
        ),
    )


# ----------------------------------------------------------------------- preview


def _camel(name: str) -> str:
    """Convert a snake_case property name to camelCase."""
    head, *rest = name.split("_")
    return head + "".join(part[:1].upper() + part[1:] for part in rest)


def _top_level_property(path: object) -> str:
    """Return the camelCase top-level property of a Pulumi property path."""
    text = str(path)
    for separator in (".", "["):
        text = text.split(separator, 1)[0]
    return _camel(text)


def changed_properties(step: Mapping[str, Any]) -> set[str]:
    """Collect the top-level properties a preview step changes."""
    names: list[object] = []
    for key in ("diffReasons", "replaceReasons", "diffs"):
        value = step.get(key)
        if isinstance(value, list):
            names.extend(value)
    detailed = step.get("detailedDiff")
    if isinstance(detailed, Mapping):
        names.extend(detailed)
    return {_top_level_property(name) for name in names}


def step_urn(step: Mapping[str, Any]) -> str:
    """Return the URN of a preview step or a stable placeholder."""
    return str(step.get("urn") or step_state(step).get("urn") or "<unknown urn>")


def resource_name(urn: str) -> str:
    """Return the logical resource name at the end of a URN."""
    return urn.rsplit("::", 1)[-1]


def protected_kind(step: Mapping[str, Any]) -> str | None:
    """Return ``Instance`` or ``Firewall`` for protected Contabo steps."""
    type_token = step_state(step).get("type")
    for kind in PROTECTED_KINDS:
        if is_contabo_type(type_token, kind):
            return kind
    return None


def preview_steps(document: object) -> list[Any]:
    """Return the steps of ``pulumi preview --json`` output."""
    message = "the preview input must be pulumi preview --json output"
    steps = _require_mapping(document, message).get("steps")
    if not isinstance(steps, list) or not all(
        isinstance(step, Mapping) for step in steps
    ):
        raise GuardInputError(message)
    return steps


def _option_findings(step: Mapping[str, Any], kind: str, urn: str) -> list[str]:
    """Require protect, retainOnDelete and, for instances, exact ignoreChanges."""
    state = step.get("newState")
    if not isinstance(state, Mapping):
        return [f"{urn} has no newState; its resource options cannot be verified"]
    findings = [
        f"{urn} lacks {option}=True"
        for option in ("protect", "retainOnDelete")
        if state.get(option) is not True
    ]
    if kind == "Instance":
        raw = state.get("ignoreChanges")
        ignored = sorted(str(name) for name in _as_list(raw) if name is not None)
        if ignored != sorted(IGNORED_PROPERTIES):
            findings.append(
                f"{urn} ignoreChanges is {ignored}; it must be exactly "
                f"{sorted(IGNORED_PROPERTIES)}"
            )
    return findings


def _protected_step_findings(step: Mapping[str, Any], kind: str) -> list[str]:
    """Return the findings for one instance or firewall preview step."""
    urn = step_urn(step)
    findings = _existing_instance_id_findings(step, urn) if kind == "Instance" else []
    op = step.get("op")
    if op in DESTRUCTIVE_OPS:
        findings.append(
            f"{urn} plans {op}; deleting, replacing or forgetting a Contabo "
            f"{kind} is refused (destroy can return HTTP 422 and a cancellation "
            "cannot be undone)"
        )
        return findings
    findings.extend(_option_findings(step, kind, urn))
    changed = changed_properties(step)
    reinstall_changed = [name for name in REINSTALL_PROPERTIES if name in changed]
    if reinstall_changed:
        findings.append(
            f"{urn} {op} changes {', '.join(reinstall_changed)}; Contabo "
            "reinstalls the server and wipes its disk"
        )
    if kind == "Instance" and op == "update":
        disallowed = sorted(
            changed - INSTANCE_UPDATE_ALLOWED_PROPERTIES - set(REINSTALL_PROPERTIES)
        )
        if not changed:
            findings.append(
                f"{urn} update reports no changed properties; an empty diff "
                "cannot prove the update only touches "
                f"{sorted(INSTANCE_UPDATE_ALLOWED_PROPERTIES)}"
            )
        if disallowed:
            findings.append(
                f"{urn} update changes {', '.join(disallowed)}; only "
                f"{sorted(INSTANCE_UPDATE_ALLOWED_PROPERTIES)} may be updated"
            )
    return findings


def cloudflare_type(step: Mapping[str, Any]) -> str | None:
    """Return the protected Cloudflare type token of a step, if it has one."""
    type_token = step_state(step).get("type")
    if isinstance(type_token, str) and type_token in CLOUDFLARE_PROTECTED_TYPES:
        return type_token
    return None


def _is_set_transition(key: object, item: object) -> bool:
    """Return True for a delete-objects transition that carries a condition.

    A bridge echo such as ``{}`` or ``{"condition": null}`` is not a rule.
    """
    return (
        _normalized_key(key) == DELETE_TRANSITION_KEY
        and isinstance(item, Mapping)
        and item.get("condition") is not None
    )


def _has_delete_transition(value: object) -> bool:
    """Return True when the step inputs carry a delete-objects transition.

    Only ``inputs`` are scanned, never provider ``outputs``.
    """
    if isinstance(value, Mapping):
        return any(
            _is_set_transition(key, item) or _has_delete_transition(item)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(_has_delete_transition(item) for item in value)
    return False


def _r2_layout_findings(
    step: Mapping[str, Any], type_token: str, urn: str
) -> list[str]:
    """Require the stack's own bucket name and the default jurisdiction."""
    if type_token not in R2_TYPES:
        return []
    match = re.match(r"urn:pulumi:([^:]*)::", urn)
    stack = match.group(1) if match else ""
    allowed = R2_STACK_BUCKETS.get(stack)
    if allowed is None:
        return [f"{urn} is an R2 resource of unknown stack {stack!r}"]
    inputs = step_state(step).get("inputs")
    values = inputs if isinstance(inputs, Mapping) else {}
    name_key = "name" if type_token == R2_BUCKET_TYPE else "bucketName"
    findings = []
    if values.get(name_key) not in allowed:
        findings.append(
            f"{urn} {name_key} is {values.get(name_key)!r}; stack {stack} may "
            f"only manage {sorted(allowed)}"
        )
    if values.get("jurisdiction") != R2_JURISDICTION:
        findings.append(
            f"{urn} jurisdiction is {values.get('jurisdiction')!r}; it must be "
            f"{R2_JURISDICTION!r}"
        )
    return findings


def _dns_record_findings(step: Mapping[str, Any], urn: str) -> list[str]:
    """Require a proxied CNAME that targets a ``cfargotunnel.com`` host."""
    inputs = step_state(step).get("inputs")
    values = inputs if isinstance(inputs, Mapping) else {}
    findings = []
    if values.get("type") != "CNAME":
        findings.append(
            f"{urn} DNS record type is {values.get('type')!r}; it must be CNAME"
        )
    if values.get("proxied") is not True:
        findings.append(f"{urn} DNS record is not proxied; proxied must be true")
    content = values.get("content")
    # The tunnel id behind the content is unknown only while the record is
    # created; an update or import must carry the resolved ``<id>.cfargotunnel.com``.
    unknown_ok = content == UNKNOWN_PLACEHOLDER and step.get("op") == "create"
    if not unknown_ok and not (
        isinstance(content, str) and content.endswith(TUNNEL_CNAME_SUFFIX)
    ):
        findings.append(
            f"{urn} DNS record content is {content!r}; it must end with "
            f"{TUNNEL_CNAME_SUFFIX!r}"
        )
    return findings


def _zone_setting_findings(step: Mapping[str, Any], urn: str) -> list[str]:
    """Require one of the exact allowed (settingId, value) pairs."""
    inputs = step_state(step).get("inputs")
    values = inputs if isinstance(inputs, Mapping) else {}
    pair = (values.get("settingId"), values.get("value"))
    if all(isinstance(item, str) for item in pair) and pair in EDGE_ZONE_SETTINGS:
        return []
    return [
        f"{urn} zone setting {pair[0]!r} is {pair[1]!r}; only "
        f"{sorted(EDGE_ZONE_SETTINGS)} may be applied"
    ]


def _ruleset_rule_findings(rules: object, urn: str) -> list[str]:
    """Require exactly one enabled execute rule of the Free managed ruleset."""
    if not (isinstance(rules, list) and len(rules) == 1):
        return [f"{urn} ruleset must carry exactly one rule"]
    rule = rules[0] if isinstance(rules[0], Mapping) else {}
    params = rule.get("actionParameters")
    managed_id = params.get("id") if isinstance(params, Mapping) else None
    findings = []
    if rule.get("action") != "execute":
        findings.append(f"{urn} ruleset rule action must be 'execute'")
    if managed_id != FREE_MANAGED_RULESET_ID:
        findings.append(
            f"{urn} ruleset rule must execute {FREE_MANAGED_RULESET_ID!r}, "
            f"not {managed_id!r}"
        )
    if rule.get("enabled") is not True:
        findings.append(f"{urn} ruleset rule must be enabled")
    if isinstance(params, Mapping) and set(params) - {"id"}:
        findings.append(
            f"{urn} ruleset rule actionParameters may carry only id; an "
            "override can turn the managed WAF off"
        )
    return findings


def _ruleset_findings(step: Mapping[str, Any], urn: str) -> list[str]:
    """Require a zone ruleset of the managed-WAF phase with the exact rule."""
    inputs = step_state(step).get("inputs")
    values = inputs if isinstance(inputs, Mapping) else {}
    findings = []
    if values.get("kind") != "zone":
        findings.append(f"{urn} ruleset kind must be 'zone'")
    if values.get("phase") != WAF_PHASE:
        findings.append(f"{urn} ruleset phase must be {WAF_PHASE!r}")
    if values.get("accountId") is not None:
        findings.append(f"{urn} ruleset must not set accountId; it is zone scoped")
    findings.extend(_ruleset_rule_findings(values.get("rules"), urn))
    return findings


def _cloudflare_step_findings(step: Mapping[str, Any], type_token: str) -> list[str]:
    """Return the findings for one R2, Zero Trust, DNS record or zone step."""
    urn = step_urn(step)
    op = step.get("op")
    if op in DESTRUCTIVE_OPS:
        return [
            f"{urn} plans {op}; deleting, replacing or forgetting a Cloudflare "
            f"resource of type {type_token} is refused"
        ]
    if op == "read":
        return []
    findings = _option_findings(step, "Cloudflare", urn)
    if op not in ("create", "update", "import"):
        return findings
    findings.extend(_type_specific_findings(step, type_token, op, urn))
    return findings


def _type_specific_findings(
    step: Mapping[str, Any], type_token: str, op: object, urn: str
) -> list[str]:
    """Return the per-type rules of a create, update or import step."""
    findings: list[str] = []
    if type_token == R2_LOCK_TYPE:
        findings.append(
            f"{urn} {op}s an R2 bucket lock; R2 bucket locks are deferred to issue #796"
            if op in ("create", "import")
            else f"{urn} updates an R2 bucket lock; locks are never changed"
        )
    findings.extend(_r2_layout_findings(step, type_token, urn))
    if type_token == DNS_RECORD_TYPE:
        findings.extend(_dns_record_findings(step, urn))
    if type_token == ZONE_SETTING_TYPE:
        findings.extend(_zone_setting_findings(step, urn))
    if type_token == RULESET_TYPE:
        findings.extend(_ruleset_findings(step, urn))
    inputs = step_state(step).get("inputs")
    if type_token == R2_LIFECYCLE_TYPE and _has_delete_transition(inputs):
        findings.append(
            f"{urn} {op} sets a delete-objects transition; lifecycle rules may "
            "only abort multipart uploads"
        )
    return findings


def check_preview(document: object) -> GuardResult:
    """Validate every preview step against the resource-type allowlist and the
    protected-type rules for Contabo instances and firewalls (fix-brief-5).
    """
    findings: list[str] = []
    for step in preview_steps(document):
        op = step.get("op")
        if op not in SAME_OR_READ_OPS and not is_allowlisted_type(
            step_state(step).get("type")
        ):
            findings.append(
                f"{step_urn(step)} plans {op} for resource type "
                f"{step_state(step).get('type')!r}, which is not on the allowed "
                "Contabo/Pulumi resource-type list"
            )
        kind = protected_kind(step)
        if kind is not None:
            findings.extend(_protected_step_findings(step, kind))
        cloudflare = cloudflare_type(step)
        if cloudflare is not None:
            findings.extend(_cloudflare_step_findings(step, cloudflare))
    return GuardResult("preview", tuple(findings))


def waf_expression(zone_name: str) -> str:
    """Return the exact managed-WAF rule expression of a zone."""
    return f'(http.host in {{"{zone_name}" "www.{zone_name}"}})'


def _edge_step_findings(step: Mapping[str, Any], config: StackConfig) -> list[str]:
    """Tie one zone setting or ruleset step to the committed zone."""
    urn = step_urn(step)
    inputs = step_state(step).get("inputs")
    values = inputs if isinstance(inputs, Mapping) else {}
    zone_id = config.zone_id
    committed = bool(zone_id) and not str(zone_id).startswith("REPLACE_WITH_")
    if not committed or values.get("zoneId") != zone_id:
        return [
            f"{urn} zoneId is {values.get('zoneId')!r}; it must equal the "
            f"committed zeroTrust.zoneId of stack {config.stack}"
        ]
    if step_state(step).get("type") != RULESET_TYPE:
        return []
    rules = values.get("rules")
    rule = rules[0] if isinstance(rules, list) and rules else None
    expression = rule.get("expression") if isinstance(rule, Mapping) else None
    if expression != waf_expression(str(config.zone_name)):
        return [
            f"{urn} ruleset expression is {expression!r}; it must be "
            f"{waf_expression(str(config.zone_name))!r}"
        ]
    return []


def check_edge_tls(document: object, config: StackConfig) -> GuardResult:
    """Require edge TLS steps to target the committed zone and WAF hosts.

    Applies to every non-destructive, non-read step of a ZoneSetting or Ruleset
    (create, update and import); destructive steps are refused by
    ``check_preview``.
    """
    findings: list[str] = []
    for step in preview_steps(document):
        if step_state(step).get("type") not in EDGE_TLS_TYPES:
            continue
        if step.get("op") in DESTRUCTIVE_OPS or step.get("op") in SAME_OR_READ_OPS:
            continue
        findings.extend(_edge_step_findings(step, config))
    return GuardResult("edge-tls", tuple(findings))


# ------------------------------------------------- Zero Trust content (issue 751)

ZT_GITHUB_ORGANIZATION = "VilnaCRM-Org"
ZT_API_SERVICE = "tcp://127.0.0.1:6443"
ZT_CATCH_ALL = {"service": "http_status:404"}
# Committed config values each Zero Trust type needs before it can be checked,
# besides the account id every type needs. A tunnel needs nothing more: the
# program declares tunnels while the zone or identity provider is a placeholder.
ZT_REQUIRED = {
    ZT_TUNNEL_TYPE: (),
    ZT_TUNNEL_CONFIG_TYPE: ("zone_name",),
    ZT_ACCESS_POLICY_TYPE: ("access_github_team", "access_idp_id"),
    ZT_ACCESS_APPLICATION_TYPE: ("zone_name", "access_idp_id"),
    DNS_RECORD_TYPE: ("zone_id", "zone_name"),
}
ZT_TUNNEL_KEYS = frozenset({"accountId", "name", "configSrc"})
ZT_CONFIG_KEYS = frozenset({"accountId", "tunnelId", "config"})
ZT_POLICY_KEYS = frozenset({"accountId", "name", "decision", "includes"})
ZT_POLICY_REF_KEYS = frozenset({"id", "precedence"})
ZT_APP_PINNED = {
    "autoRedirectToIdentity": True,
    "appLauncherVisible": False,
    "sessionDuration": "8h",
}
ZT_APP_KEYS = frozenset(
    {
        "accountId",
        "name",
        "domain",
        "type",
        "allowedIdps",
        "policies",
        *ZT_APP_PINNED,
    }
)
ZT_DNS_KEYS = frozenset({"zoneId", "name", "type", "ttl", "proxied", "content"})
ZT_CONFIG_LABELS = {
    "account_id": "contabo-clusters:cloudflareAccountId",
    "zone_id": "zeroTrust.zoneId",
    "zone_name": "zeroTrust.zoneName",
    "access_github_team": "zeroTrust.accessGithubTeam",
    "access_idp_id": "zeroTrust.accessIdentityProviderId",
}


def _is_committed(value: object) -> bool:
    """Return True for a non-empty string that is not a placeholder."""
    return isinstance(value, str) and bool(value) and not is_placeholder(value)


def _normalized(value: object) -> Any:
    """Return the value with every mapping key in camelCase and nulls dropped.

    Pulumi prints preview inputs in camelCase at every level, but this guard
    cannot prove from a live run that nested keys of the provider's object
    inputs (``githubOrganization.identityProviderId``) are never snake_case, so
    both spellings compare equal rather than guess. Keys starting with ``__``
    (the Python SDK's ``__defaults`` bookkeeping, not a provider input) are
    dropped.
    """
    if isinstance(value, Mapping):
        return {
            _camel(str(key)): _normalized(item)
            for key, item in value.items()
            if item is not None and not str(key).startswith("__")
        }
    if isinstance(value, list):
        return [_normalized(item) for item in value]
    return value


def _expect(urn: str, label: str, actual: object, expected: object) -> list[str]:
    """Return one finding unless the actual value equals the expected one."""
    if actual == expected:
        return []
    return [f"{urn} {label} is {actual!r}; it must be {expected!r}"]


def _only_keys(
    urn: str, label: str, value: object, allowed: frozenset[str]
) -> list[str]:
    """Refuse any key of a mapping outside the keys the program sets."""
    extra = sorted(set(value) - allowed) if isinstance(value, Mapping) else []
    if not extra:
        return []
    return [
        f"{urn} sets unexpected {label} {extra}; only {sorted(allowed)} are allowed"
    ]


@dataclass(frozen=True)
class _ZtStep:
    """One Zero Trust step with the preview it is part of."""

    urn: str
    op: object
    values: dict[str, Any]
    config: StackConfig
    steps: Mapping[str, Mapping[str, Any]]


def _step_id(step: Mapping[str, Any]) -> str | None:
    """Return the resource id a preview step carries, else None."""
    for key in ("newState", "oldState"):
        state = step.get(key)
        if not isinstance(state, Mapping):
            continue
        outputs = state.get("outputs")
        nested = outputs.get("id") if isinstance(outputs, Mapping) else None
        for candidate in (state.get("id"), nested):
            if isinstance(candidate, str) and candidate:
                return candidate
    return None


def _zt_ref_findings(
    ctx: _ZtStep, label: str, actual: object, target: str, *, template: str = "{}"
) -> list[str]:
    """Tie a reference to the id of the resource ``target`` of this preview.

    The unknown placeholder is valid only while the target is created in the
    same preview (and the referring step is a create); otherwise the value must
    be the real id of the target. A missing target or id fails closed.
    """
    step = ctx.steps.get(target)
    if step is None:
        return [f"{ctx.urn} {label} refers to {target}, which is not in this preview"]
    if step.get("op") == "create":
        if ctx.op == "create":
            return _expect(ctx.urn, label, actual, UNKNOWN_PLACEHOLDER)
        return [
            f"{ctx.urn} {label} refers to {target}, which is created in this preview"
        ]
    resource_id = _step_id(step)
    if resource_id is None:
        return [
            f"{ctx.urn} {label} refers to {target}, which has no id in this preview"
        ]
    return _expect(ctx.urn, label, actual, template.format(resource_id))


def _zt_hostname(node: str, config: StackConfig) -> str:
    """Return the admin hostname of a declared node."""
    return f"kube-{node}.{config.zone_name}"


def _zt_node(urn: str, prefix: str, config: StackConfig) -> str | None:
    """Return the declared node a ``<prefix><node>`` resource name refers to."""
    name = resource_name(urn)
    node = name.removeprefix(prefix) if name.startswith(prefix) else None
    return node if node in {item.name for item in config.nodes} else None


def _zt_unscoped(urn: str, what: str, config: StackConfig) -> list[str]:
    """Return the finding for a resource that this stack does not declare."""
    return [
        f"{urn} is not a {what} declared by stack {config.stack}; Zero Trust "
        "resources of another stack or an unknown node are refused"
    ]


def _zt_committed_findings(urn: str, type_token: str, config: StackConfig) -> list[str]:
    """Refuse a step whose committed reference values are missing."""
    attributes = ("account_id", *ZT_REQUIRED[type_token])
    return [
        f"{urn} cannot be checked: committed {ZT_CONFIG_LABELS[attribute]} of "
        f"stack {config.stack} is missing or a REPLACE_WITH_ placeholder"
        for attribute in attributes
        if not _is_committed(getattr(config, attribute))
    ]


def _zt_tunnel_findings(ctx: _ZtStep) -> list[str]:
    """Require a remotely managed tunnel named for this stack, with no secret."""
    stack = ctx.config.stack
    names = {f"zt-tunnel-{stack}-ingress": f"{stack}-ingress"}
    names.update(
        {
            f"zt-tunnel-host-{node.name}": f"{stack}-host-{node.name}"
            for node in ctx.config.nodes
        }
    )
    expected = names.get(resource_name(ctx.urn))
    if expected is None:
        return _zt_unscoped(ctx.urn, "tunnel", ctx.config)
    findings = _only_keys(ctx.urn, "inputs", ctx.values, ZT_TUNNEL_KEYS)
    findings.extend(_expect(ctx.urn, "tunnel name", ctx.values.get("name"), expected))
    findings.extend(
        _expect(ctx.urn, "configSrc", ctx.values.get("configSrc"), "cloudflare")
    )
    return findings


def _zt_ingresses(urn: str, config: StackConfig) -> list[dict[str, str]] | None:
    """Return the only ingress list the tunnel config of this URN may carry."""
    name = resource_name(urn)
    if name == f"zt-config-{config.stack}-ingress":
        return [dict(ZT_CATCH_ALL)]
    node = _zt_node(urn, "zt-config-host-", config)
    if node is None:
        return None
    rule = {"hostname": _zt_hostname(node, config), "service": ZT_API_SERVICE}
    return [rule, dict(ZT_CATCH_ALL)]


def _zt_config_findings(ctx: _ZtStep) -> list[str]:
    """Allow only the hostname rule for the API and the 404 catch-all."""
    expected = _zt_ingresses(ctx.urn, ctx.config)
    if expected is None:
        return _zt_unscoped(ctx.urn, "tunnel config", ctx.config)
    body = ctx.values.get("config")
    ingresses = body.get("ingresses") if isinstance(body, dict) else None
    findings = _only_keys(ctx.urn, "inputs", ctx.values, ZT_CONFIG_KEYS)
    findings.extend(_only_keys(ctx.urn, "config keys", body, frozenset({"ingresses"})))
    findings.extend(_expect(ctx.urn, "ingresses", ingresses, expected))
    target = resource_name(ctx.urn).replace("zt-config-", "zt-tunnel-", 1)
    findings.extend(
        _zt_ref_findings(ctx, "tunnelId", ctx.values.get("tunnelId"), target)
    )
    return findings


def _zt_policy_findings(ctx: _ZtStep) -> list[str]:
    """Allow only the GitHub team of this stack's identity provider."""
    urn, values, config = ctx.urn, ctx.values, ctx.config
    if resource_name(urn) != "zt-policy-admins":
        return _zt_unscoped(urn, "Access policy", config)
    organization = {
        "name": ZT_GITHUB_ORGANIZATION,
        "team": config.access_github_team,
        "identityProviderId": config.access_idp_id,
    }
    findings = _only_keys(urn, "inputs", values, ZT_POLICY_KEYS)
    findings.extend(_expect(urn, "name", values.get("name"), f"{config.stack}-admins"))
    findings.extend(_expect(urn, "decision", values.get("decision"), "allow"))
    findings.extend(
        _expect(
            urn,
            "includes",
            values.get("includes"),
            [{"githubOrganization": organization}],
        )
    )
    return findings


def _zt_policy_ref_findings(ctx: _ZtStep) -> list[str]:
    """Require exactly one reference to this stack's policy, with no inline rule."""
    policies = ctx.values.get("policies")
    if not (isinstance(policies, list) and len(policies) == 1):
        return [
            f"{ctx.urn} policies are {policies!r}; they must be exactly one "
            "reference to the stack's zt-policy-admins"
        ]
    entry = policies[0]
    if not isinstance(entry, dict):
        return [f"{ctx.urn} policies entry is {entry!r}; it must be a mapping"]
    findings = _only_keys(ctx.urn, "policy reference keys", entry, ZT_POLICY_REF_KEYS)
    findings.extend(_expect(ctx.urn, "policy precedence", entry.get("precedence"), 1))
    findings.extend(
        _zt_ref_findings(ctx, "policy id", entry.get("id"), "zt-policy-admins")
    )
    return findings


def _zt_app_findings(ctx: _ZtStep) -> list[str]:
    """Tie the Access application to a declared node's hostname and its policy."""
    urn, values, config = ctx.urn, ctx.values, ctx.config
    node = _zt_node(urn, "zt-app-", config)
    if node is None:
        return _zt_unscoped(urn, "Access application", config)
    hostname = _zt_hostname(node, config)
    findings = _only_keys(urn, "inputs", values, ZT_APP_KEYS)
    for key, expected in (
        ("name", hostname),
        ("domain", hostname),
        ("type", "self_hosted"),
        ("allowedIdps", [config.access_idp_id]),
        *ZT_APP_PINNED.items(),
    ):
        findings.extend(_expect(urn, key, values.get(key), expected))
    findings.extend(_zt_policy_ref_findings(ctx))
    return findings


def _zt_dns_findings(ctx: _ZtStep) -> list[str]:
    """Tie the DNS record to the committed zone and its own host's tunnel."""
    urn, values, config = ctx.urn, ctx.values, ctx.config
    node = _zt_node(urn, "zt-dns-", config)
    if node is None:
        return _zt_unscoped(urn, "DNS record", config)
    findings = _only_keys(urn, "inputs", values, ZT_DNS_KEYS)
    findings.extend(_expect(urn, "zoneId", values.get("zoneId"), config.zone_id))
    findings.extend(
        _expect(urn, "name", values.get("name"), _zt_hostname(node, config))
    )
    findings.extend(_expect(urn, "ttl", values.get("ttl"), 1))
    findings.extend(
        _zt_ref_findings(
            ctx,
            "content",
            values.get("content"),
            f"zt-tunnel-host-{node}",
            template="{}" + TUNNEL_CNAME_SUFFIX,
        )
    )
    return findings


ZT_CHECKS: dict[str, Callable[[_ZtStep], list[str]]] = {
    ZT_TUNNEL_TYPE: _zt_tunnel_findings,
    ZT_TUNNEL_CONFIG_TYPE: _zt_config_findings,
    ZT_ACCESS_POLICY_TYPE: _zt_policy_findings,
    ZT_ACCESS_APPLICATION_TYPE: _zt_app_findings,
    DNS_RECORD_TYPE: _zt_dns_findings,
}


def _zt_step_findings(
    step: Mapping[str, Any],
    config: StackConfig,
    steps: Mapping[str, Mapping[str, Any]],
) -> list[str]:
    """Return the content findings of one Zero Trust create/update/import step."""
    urn = step_urn(step)
    type_token = str(step_state(step).get("type"))
    inputs = _normalized(step_state(step).get("inputs"))
    values = inputs if isinstance(inputs, dict) else {}
    findings = _zt_committed_findings(urn, type_token, config)
    if findings:
        return findings
    if type_token != DNS_RECORD_TYPE:
        findings.extend(
            _expect(urn, "accountId", values.get("accountId"), config.account_id)
        )
    ctx = _ZtStep(urn, step.get("op"), values, config, steps)
    findings.extend(ZT_CHECKS[type_token](ctx))
    return findings


def check_zero_trust(document: object, config: StackConfig) -> GuardResult:
    """Require every Zero Trust step to match what this stack's program declares.

    Applies to every create, update and import step of a tunnel, tunnel config,
    Access policy, Access application or DNS record; destructive steps are
    refused by ``check_preview``. The account id, names, hostnames, ingress
    rules, policy rules, identity provider and zone must equal the committed
    ``Pulumi.<stack>.yaml`` values, and resources of the other stack (the
    Cloudflare token is account-wide) or of an undeclared node are refused.
    Any input key the program does not set is refused, so an inline policy rule
    in an application, an extra destination or an origin request cannot pass.
    The references between resources are tied inside the preview: a config
    targets its own tunnel, a DNS record its own host tunnel and an application
    this stack's policy, by the real id of that resource, or by the unknown
    placeholder only while that resource is created in the same preview.
    """
    all_steps = preview_steps(document)
    by_name = {
        resource_name(step_urn(step)): step
        for step in all_steps
        if step_state(step).get("type") in ZERO_TRUST_TYPES
    }
    findings: list[str] = []
    for step in by_name.values():
        if step.get("op") in DESTRUCTIVE_OPS or step.get("op") in SAME_OR_READ_OPS:
            continue
        findings.extend(_zt_step_findings(step, config, by_name))
    return GuardResult("zero-trust", tuple(findings))


def _create_step_findings(
    step: Mapping[str, Any], nodes: Mapping[str, StackNode], stack: str
) -> list[str]:
    """Tie one instance step to a declared node; refuse create-for-import."""
    urn = step_urn(step)
    node = nodes.get(resource_name(urn))
    if node is None:
        return [f"{urn} is not a declared node of stack {stack}"]
    if step.get("op") == "create" and node.imports:
        return [
            f"{urn} would order a new server instead of importing instance "
            f"{node.import_id}"
        ]
    return []


def check_creates(document: object, config: StackConfig) -> GuardResult:
    """Cap instance creates at the declared non-imported nodes and the fixed cap.

    ``STACK_CREATE_LIMITS`` is a safety net applied regardless of what the
    committed config declares (H1): it can only lower the cap below what the
    config would otherwise allow, never raise it. It runs from the same ref as
    the pull request, so it is not a boundary against a malicious write-access
    author.
    """
    nodes = {node.name: node for node in config.nodes}
    declared = sum(1 for node in config.nodes if not node.imports)
    cap = STACK_CREATE_LIMITS.get(config.stack, 0)
    allowed = min(declared, cap)
    findings: list[str] = []
    creates = 0
    for step in preview_steps(document):
        if protected_kind(step) != "Instance":
            continue
        findings.extend(_create_step_findings(step, nodes, config.stack))
        creates += int(step.get("op") == "create")
    if creates > allowed:
        findings.append(
            f"the preview creates {creates} instances but stack {config.stack} "
            f"may create at most {allowed} (declared nodes without an import, "
            f"capped at {cap})"
        )
    return GuardResult("creates", tuple(findings))


INSTANCE_IDS_KEYS = ("instanceIds", "instance_ids")


def _accept_rules(outputs: object) -> list[Any]:
    """Return the ``accept`` inbound rules of a firewall's old output rules."""
    rules = outputs.get("rules") if isinstance(outputs, Mapping) else None
    found: list[Any] = []
    for block in _mappings(rules):
        for key in ("inbounds", "inbound"):
            found.extend(
                rule
                for rule in _mappings(block.get(key))
                if str(rule.get("action", "")).lower() == "accept"
            )
    return found


def _mappings(value: object) -> list[Mapping[str, Any]]:
    """Return the mapping items of a list; anything else yields nothing."""
    items = value if isinstance(value, list) else []
    return [
        cast("Mapping[str, Any]", item) for item in items if isinstance(item, Mapping)
    ]


def _firewall_step_findings(step: Mapping[str, Any], attach: bool) -> list[str]:
    """Check one non-delete Firewall step: attachment and dropped accept rules."""
    state = step_state(step)
    inputs = state.get("inputs")
    inputs = inputs if isinstance(inputs, Mapping) else {}
    urn = step.get("urn", "firewall")
    findings: list[str] = []
    if not attach and any(
        inputs.get(key) not in (None, []) for key in INSTANCE_IDS_KEYS
    ):
        findings.append(
            f"{urn} attaches instances but firewallAttach is not true in the "
            "committed stack config; attaching is a reviewed config change"
        )
    old = step.get("oldState")
    old_outputs = old.get("outputs") if isinstance(old, Mapping) else None
    if inputs.get("rules") in (None, []) and _accept_rules(old_outputs):
        findings.append(
            f"{urn} sets no rules but the live firewall has an accept rule; the "
            "provider does not diff an empty list, so the old rule would stay "
            "live. Remove accept rules with an explicit reviewed rule change"
        )
    return findings


def check_firewall_steps(document: object, config: StackConfig) -> GuardResult:
    """Refuse an unreviewed attachment and an accept rule that cannot be removed.

    Attaching (``instanceIds``) needs ``firewallAttach`` true (boolean or the
    string ``"true"``) in the committed stack config. Empty or absent rules
    cannot remove a live ``accept`` rule, because the provider does not diff an
    empty list; Contabo's default ``drop`` rule is not an accept rule.
    """
    attach = config.firewall_attach is True or config.firewall_attach == "true"
    findings: list[str] = []
    for step in preview_steps(document):
        if protected_kind(step) == "Firewall" and step.get("op") != "delete":
            findings.extend(_firewall_step_findings(step, attach))
    return GuardResult("firewall-steps", tuple(findings))


# --------------------------------------------------------------------------- CLI


def _read_text(path: Path) -> str:
    """Read a UTF-8 input file or raise a guard input error."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise GuardInputError(f"cannot read {path}") from error


def read_json(path: Path) -> Any:
    """Read a JSON input file or raise a guard input error."""
    try:
        return json.loads(_read_text(path))
    except json.JSONDecodeError as error:
        raise GuardInputError(f"{path} is not valid JSON") from error


def _build_parser() -> argparse.ArgumentParser:
    """Build the guard command-line parser; no command takes an override."""
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    commands = parser.add_subparsers(dest="command", required=True)
    pin = commands.add_parser("pin", help="check the provider pin and the record")
    sign = commands.add_parser("sign", help="sign the record for the pinned version")
    for sub in (pin, sign):
        sub.add_argument("--pulumi-yaml", type=Path, required=True)
        sub.add_argument("--record", type=Path, required=True)
    sign.add_argument("--reviewed-by", required=True)
    sign.add_argument("--reviewed-on", required=True)
    firewall = commands.add_parser(
        "firewall", help="check firewall rules or committed firewall config"
    )
    source = firewall.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", type=Path)
    source.add_argument("--stack-config", type=Path)
    product = commands.add_parser("product", help="compare desired and live product")
    product.add_argument("--desired", type=Path, required=True)
    product.add_argument("--live", type=Path, required=True)
    product.add_argument("--instance-id")
    preview = commands.add_parser("preview", help="check pulumi preview --json")
    preview.add_argument("--input", type=Path, required=True)
    preview.add_argument("--stack-config", type=Path, required=True)
    nodes = commands.add_parser("nodes", help="cap nodes across the stack files")
    nodes.add_argument("--stack-config", type=Path, action="append", required=True)
    unset = commands.add_parser("unset", help="refuse placeholders for up")
    unset.add_argument("--stack-config", type=Path, required=True)
    unset.add_argument("--operation", choices=("preview", "up"), required=True)
    return parser


def _run_pin(args: argparse.Namespace) -> list[GuardResult]:
    """Check the pin against the record."""
    return [check_pin(_read_text(args.pulumi_yaml), _read_text(args.record))]


def _run_sign(args: argparse.Namespace) -> list[GuardResult]:
    """Sign the record in place and return an empty result."""
    pinned = read_pinned_version(_read_text(args.pulumi_yaml))
    signed = sign_record(
        _read_text(args.record), pinned, args.reviewed_by, args.reviewed_on
    )
    write_record(args.record, signed)
    return [GuardResult("sign", ())]


def _run_firewall(args: argparse.Namespace) -> list[GuardResult]:
    """Check the firewall of a preview or of a committed stack file."""
    if args.stack_config is not None:
        return [check_stack_firewall(load_stack_config(args.stack_config))]
    return [check_firewall(read_json(args.input))]


def _run_product(args: argparse.Namespace) -> list[GuardResult]:
    """Compare the desired and the live product id."""
    desired = desired_product_id(read_json(args.desired))
    live = live_product_id(read_json(args.live), args.instance_id)
    return [check_product(desired, live, args.instance_id or "")]


def _run_preview(args: argparse.Namespace) -> list[GuardResult]:
    """Check a preview against the protected-type rules and the create cap."""
    document = read_json(args.input)
    config = load_stack_config(args.stack_config)
    return [
        check_preview(document),
        check_creates(document, config),
        check_firewall_steps(document, config),
        check_edge_tls(document, config),
        check_zero_trust(document, config),
    ]


def _run_nodes(args: argparse.Namespace) -> list[GuardResult]:
    """Cap the nodes across the given stack files."""
    return [check_nodes([load_stack_config(path) for path in args.stack_config])]


def _run_unset(args: argparse.Namespace) -> list[GuardResult]:
    """Refuse committed placeholders for ``up``."""
    config = load_stack_config(args.stack_config)
    return [
        check_unset_import(config, args.operation),
        check_unset_product(config, args.operation),
    ]


COMMANDS: dict[str, Callable[[argparse.Namespace], list[GuardResult]]] = {
    "pin": _run_pin,
    "sign": _run_sign,
    "firewall": _run_firewall,
    "product": _run_product,
    "preview": _run_preview,
    "nodes": _run_nodes,
    "unset": _run_unset,
}


def main(argv: Sequence[str] | None = None) -> int:
    """Run one guard command and return its exit code."""
    args = _build_parser().parse_args(argv)
    try:
        results = COMMANDS[args.command](args)
    except GuardInputError as error:
        print(f"contabo guard input error: {error}", file=sys.stderr)
        return EXIT_INPUT
    print(json.dumps([result.as_dict() for result in results], indent=2))
    return EXIT_OK if all(result.ok for result in results) else EXIT_FINDINGS


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
