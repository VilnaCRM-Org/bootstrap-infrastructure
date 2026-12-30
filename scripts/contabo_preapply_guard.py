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
EXACT_REQUIREMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*==\d+\.\d+\.\d+")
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
# Issue 386: Cloudflare R2 resources of ``pulumi/clusters``. Buckets and
# lifecycles may be created or updated (with protect and retainOnDelete), a lock
# may only be created, with the exact rule of ``R2_BUCKET_LOCKS``; the zone is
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
        # 0 means "respect the origin headers" (issue 384).
        ("browser_cache_ttl", 0),
    }
)
FREE_MANAGED_RULESET_ID = "77454fe2d30c4220b5701f6fdfb893ba"
WAF_PHASE = "http_request_firewall_managed"
# Copy of WAF_EXPRESSION in pulumi/clusters/_edge_tls.py: all requests of the zone.
WAF_EXPRESSION = "true"
# Issue 694: the cache response rule of ``pulumi/clusters/_edge_cache.py``.
CACHE_PHASE = "http_response_cache_settings"
CACHE_STATIC_PATH = "/_next/static/"
CACHE_APP_STATIC_PATH = "/static/"
CACHE_ERROR_CODE = 400
CACHE_ACTION_PARAMETERS = {
    "noStore": {"operation": "set"},
    "public": {"operation": "remove"},
    "immutable": {"operation": "remove"},
    "maxAge": {"operation": "remove"},
}
# Issues 689, 690 and 694: exact copies of the rules of ``_edge_guard.py`` and
# ``_edge_cdn.py`` in pulumi/clusters. The committed stacks turn on only the
# country block.
CUSTOM_PHASE = "http_request_firewall_custom"
RATE_PHASE = "http_ratelimit"
CDN_PHASE = "http_request_cache_settings"
PROTECTION_SWITCHES = ("countryBlock", "probeBlock")
PROTECTION_OPTIONAL = "rateLimit"
COUNTRY_EXPRESSION = '(ip.src.country in {"RU"})'
PROBE_EXPRESSION = (
    '(starts_with(lower(http.request.uri.path), "/.env")'
    ' or starts_with(lower(http.request.uri.path), "/.git/")'
    ' or starts_with(lower(http.request.uri.path), "/wp-login.php")'
    ' or starts_with(lower(http.request.uri.path), "/wp-admin/")'
    ' or starts_with(lower(http.request.uri.path), "/xmlrpc.php")'
    ' or lower(url_decode(http.request.uri.query)) contains "union select"'
    ' or lower(url_decode(http.request.uri.query)) contains "union all select"'
    " or lower(url_decode(http.request.uri.query)) contains \"' or '1'='1\""
    ' or lower(url_decode(http.request.uri.query)) contains "<script"'
    ' or lower(url_decode(http.request.uri.query)) contains "../../"'
    ' or lower(url_decode(http.request.uri.query)) contains "/etc/passwd")'
)
RATE_EXPRESSION = 'starts_with(http.request.uri.path, "/")'
RATE_LIMIT = {
    "characteristics": ["ip.src", "cf.colo.id"],
    "period": 10,
    "requestsPerPeriod": 333,
    "mitigationTimeout": 10,
}
CDN_STATIC_PARAMETERS = {
    "cache": True,
    "edgeTtl": {"mode": "respect_origin"},
    "browserTtl": {"mode": "respect_origin"},
    "serveStale": {"disableStaleWhileUpdating": False},
}
CDN_UNCACHED_PARAMETERS = {"cache": False}
# Phase -> the stack config object that declares it.
EXACT_PHASES: dict[str, str] = {
    CUSTOM_PHASE: "edgeProtection",
    RATE_PHASE: "edgeProtection",
    CDN_PHASE: "edgeCdn",
}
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
# Public hosts (issue 416): key -> label of the zone. Mirrors
# pulumi/clusters/_zero_trust.py (PUBLIC_LABELS, EDGE_SERVICES, OFREP_PATH); a
# unit test keeps them equal.
PUBLIC_KEYS = {
    "apex": "",
    "www": "www.",
    "app": "app.",
    "api": "api.",
    "shadow-api": "shadow-api.",
    "flags": "flags.",
}
# The public uptime page (issue 475), an independent copy as well. It runs in the test
# cluster under a host of the prod zone: the only record that may point to the tunnel of
# another stack, and the only rule for a host of another zone.
ZT_UPTIME_HOST = "uptime.vilnacrm.com"
ZT_UPTIME_DNS_STACK = "main"
ZT_UPTIME_ROUTE_STACK = "rehearsal"
ZT_UPTIME_SETTING_KEYS = frozenset({"enabled", "tunnelId"})
ZT_TUNNEL_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
ZT_UPTIME_RECORD = "zt-dns-uptime-page"
ZT_UPTIME_SERVICE = "http://uptime-page.uptime-page.svc.cluster.local:80"
PUBLIC_SETTING_KEYS = frozenset(
    {
        "enabled",
        "serve",
        "hosts",
        "edgeService",
        "standInFor",
        "standInTunnel",
        "apiLogin",
    }
)
# The login of the host ``api`` in test (S16.5), an independent copy as well.
ZT_API_KEY = "api"
ZT_API_LOGIN_KEYS = frozenset({"enabled", "teamDomain"})
ZT_API_LOGIN_REFUSED_STACK = "main"
# Loss of the prod site (issue 645), an independent copy as well.
STAND_IN_ZONES = frozenset({"vilnacrm.com"})
STAND_IN_TARGET_STACK = "main"
# The status page of the test cluster (issue 384), an independent copy as well.
ZT_STATUS_KEY = "status-page"
ZT_STATUS_SERVICE = "http://status-page.status-page.svc.cluster.local:80"
ZT_STATUS_REFUSED_STACK = "main"
ZT_STATUS_SETTING_KEYS = frozenset({"enabled", "teamDomain"})
# The cluster view (issue 375), an independent copy as well.
ZT_VIEW_KEY = "cluster-view"
ZT_VIEW_LABEL = "cluster"
ZT_VIEW_SERVICE = "http://cluster-view.cluster-view.svc.cluster.local:80"
ZT_VIEW_SETTING_KEYS = frozenset({"enabled", "logs", "serve", "teamDomain"})
ZT_LOGS_PATH = "^/logs/"
ZT_LOGS_SERVICE = "http://victoria-logs-reader.logs.svc.cluster.local:9428"
ZT_VIEW_AGENT_LOGIN = {
    "enabled": True,
    "dynamicClientRegistration": {
        "enabled": True,
        "allowAnyOnLocalhost": True,
        "allowAnyOnLoopback": True,
    },
    "grant": {"accessTokenLifetime": "15m", "sessionDuration": "8h"},
}
ZT_TEAM_DOMAIN = re.compile(
    r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.cloudflareaccess\.com"
)
EDGE_SERVICES = frozenset({"http://traefik.edge.svc.cluster.local:80"})
# Issue 774: the public mail records of ``pulumi/clusters/_mail.py``. They are the only
# records that are not a proxied CNAME to a tunnel; ``check_zero_trust`` compares the
# values with the committed config.
MAIL_RELAY = "brevo"
MAIL_VERIFICATION = re.compile(r"brevo-code:[0-9a-f]{32}")
MAIL_DKIM_TARGET = re.compile(r"([a-z0-9][a-z0-9-]{0,62}\.){1,6}brevo\.com")
MAIL_DMARC_POLICIES = ("none", "quarantine", "reject")
MAIL_SPF = "v=spf1 include:spf.brevo.com ~all"
MAIL_DMARC = "v=DMARC1; p={policy}; rua=mailto:rua@dmarc.brevo.com"
MAIL_SETTING_KEYS = frozenset({"enabled", "relay", "verification", "dkim", "dmarc"})
MAIL_RECORD_TYPES = {
    "mail-dns-spf": "TXT",
    "mail-dns-verification": "TXT",
    "mail-dns-dkim-1": "CNAME",
    "mail-dns-dkim-2": "CNAME",
    "mail-dns-dmarc": "TXT",
}
OFREP_PATH = r"^/ofrep/v1/evaluate/flags(/[A-Za-z0-9][A-Za-z0-9._-]*)?$"
# Pulumi's preview prints a not-yet-known value (a tunnel id) as this string.
UNKNOWN_PLACEHOLDER = "04da6b54-80e4-46f7-96ec-b56ff0331ba9"
DELETE_TRANSITION_KEY = "deleteobjectstransition"
# Buckets each stack may declare; mirrors pulumi/clusters/_r2_layout.py
# (``buckets_for_stack``), which a unit test keeps in sync.
R2_MAIN_BUCKETS = frozenset(
    {
        "backups-etcd",
        "backups-pg",
        "log-archive",
        "backups-copy-locked",
        "backups-pg-locked",
        "pulumi-state-backup",
        "key-escrow",
    }
)
R2_REHEARSAL_BUCKETS = frozenset({"backups-etcd-rehearsal", "backups-pg-rehearsal"})
R2_STACK_BUCKETS = {
    "prod": R2_MAIN_BUCKETS,
    "main": R2_MAIN_BUCKETS,
    "test": R2_REHEARSAL_BUCKETS,
    "rehearsal": R2_REHEARSAL_BUCKETS,
}
# Bucket -> condition of its one whole-bucket lock rule (issue 796); a bucket that
# is not listed has no lock.
R2_BUCKET_LOCKS: dict[str, dict[str, Any]] = {
    "log-archive": {"type": "Age", "maxAgeSeconds": 400 * 86400},
    "backups-copy-locked": {"type": "Age", "maxAgeSeconds": 30 * 86400},
    "backups-pg-locked": {"type": "Age", "maxAgeSeconds": 30 * 86400},
    "key-escrow": {"type": "Indefinite"},
}
R2_LOCK_RULE_ID = "whole-bucket"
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
# One-shot rebuild of the main cluster (issue 751); see docs/k3s-node-bootstrap.md.
REBUILD_KEY = f"{CONFIG_NAMESPACE}:clusterRebuild"
REBUILD_STACK = "main"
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
EDGE_TLS_KEY = f"{CONFIG_NAMESPACE}:edgeTls"
EDGE_CACHE_KEY = f"{CONFIG_NAMESPACE}:edgeCache"
EDGE_PROTECTION_KEY = f"{CONFIG_NAMESPACE}:edgeProtection"
EDGE_CDN_KEY = f"{CONFIG_NAMESPACE}:edgeCdn"
API_AUDIT_KEY = f"{CONFIG_NAMESPACE}:apiAudit"
MAIL_KEY = f"{CONFIG_NAMESPACE}:mail"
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


def check_requirements(text: str) -> GuardResult:
    """Require an exact ``name==x.y.z`` pin on every line of a requirements file."""
    lines = [line.strip() for line in text.splitlines()]
    packages = [line for line in lines if line and not line.startswith("#")]
    findings = [
        f"requirements line {line!r} is not an exact name==x.y.z pin"
        for line in packages
        if not EXACT_REQUIREMENT.fullmatch(line)
    ]
    if not packages:
        findings.append("the requirements file pins no package")
    return GuardResult("requirements-pin", tuple(findings))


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
class MailConfig:
    """The public DNS values of the mail relay in one committed stack file."""

    verification: str
    dkim: tuple[str, str]
    dmarc: str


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
    zero_trust_enabled: bool = False
    edge_tls_enabled: bool = False
    edge_cache_enabled: bool = False
    edge_cache_app: bool = False
    # Rule switches of ``edgeProtection`` in the order of PROTECTION_SWITCHES, and
    # the rule switch of ``edgeCdn`` in mode cloudflare; None declares nothing.
    edge_protection: tuple[bool, bool, bool | None] | None = None
    edge_cdn: bool | None = None
    # ``apiAudit`` (issue 698): the audit log of the API server of a reinstalled node.
    api_audit: bool = False
    # ``mail`` (issue 774); None while its switch is off or a value is a placeholder.
    mail: MailConfig | None = None
    cluster_rebuild: int | None = None
    # Declared public host keys (issue 416) in the program's fixed order; empty
    # while ``publicHosts.enabled`` is not true. ``public_serve`` adds the
    # ingress rules and ``public_edge`` is their edge Service.
    public_hosts: tuple[str, ...] = ()
    public_serve: bool = False
    public_edge: str | None = None
    # ``publicHosts.standInFor`` (test stack) and ``standInTunnel`` (prod stack) of
    # docs/runbooks/site-loss.md; both None in normal times.
    stand_in_for: str | None = None
    stand_in_tunnel: str | None = None
    # Team of ``publicHosts.apiLogin.teamDomain`` (S16.5), None while the switch is off:
    # the host ``api`` of the test cluster asks for a login.
    api_access_team: str | None = None
    # ``zeroTrust.statusPage.enabled`` (issue 384); refused for the prod stack.
    status_page: bool = False
    # Team of ``zeroTrust.statusPage.teamDomain``: the connector checks the login too.
    status_access_team: str | None = None
    # Team of ``zeroTrust.clusterView.teamDomain`` (issue 375), None while the view is
    # off. ``view_serve`` adds its ingress rule.
    view_access_team: str | None = None
    view_serve: bool = False
    view_logs: bool = False
    # ``zeroTrust.uptimePage`` (issue 475): the committed id of the tunnel of the test
    # stack, also while the page is off, and whether this stack declares its part.
    uptime_tunnel: str | None = None
    uptime_page: bool = False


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


def _parse_rebuild(config: Mapping[str, Any], stack: str, label: str) -> int | None:
    """Return the optional one-shot ``clusterRebuild`` number of ``main``.

    It is an integer from 1 to the last reinstall generation; only ``main``
    may set it. The reinstall helper records it as ``rebuildMember``.
    Pulumi stores top-level config values as strings and rewrites the stack
    file during a preview, so the canonical decimal string (``"1"``, no sign,
    space or leading zero) is the same number; any other string is refused.
    """
    if REBUILD_KEY not in config:
        return None
    if stack != REBUILD_STACK:
        raise GuardInputError(
            f"{label} {REBUILD_KEY} is allowed only on {REBUILD_STACK}"
        )
    value = config[REBUILD_KEY]
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        if str(int(value)) == value:
            value = int(value)
    if (
        not isinstance(value, int)
        or isinstance(value, bool)
        or value not in REINSTALL_GENERATIONS
    ):
        raise GuardInputError(
            f"{label} {REBUILD_KEY} must be an integer from 1 to "
            f"{REINSTALL_GENERATIONS.stop - 1}"
        )
    return value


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
        zero_trust_enabled=_zero_trust_enabled(config),
        edge_tls_enabled=_edge_tls_enabled(config),
        edge_cache_enabled=_edge_cache_enabled(config),
        edge_cache_app=_edge_cache_app(config),
        edge_protection=_edge_protection(config, label),
        edge_cdn=_edge_cdn(config, label),
        api_audit=_api_audit(config, label),
        mail=_parse_mail(config, label),
        cluster_rebuild=_parse_rebuild(config, stack, label),
        **_parse_public_hosts(config, stack, label),
        **_parse_status_page(config, stack, label),
        **_parse_cluster_view(config, label),
        **_parse_uptime_page(config, stack, label),
    )


def _public_settings(config: Mapping[str, Any], label: str) -> Mapping[str, Any]:
    """Return the ``publicHosts`` object after its shape checks, empty if unset."""
    zero_trust = config.get(ZERO_TRUST_KEY)
    raw = zero_trust.get("publicHosts") if isinstance(zero_trust, Mapping) else None
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise GuardInputError(f"{label} zeroTrust.publicHosts must be an object")
    unknown = sorted(str(key) for key in set(raw) - PUBLIC_SETTING_KEYS)
    if unknown:
        raise GuardInputError(
            f"{label} zeroTrust.publicHosts has unknown keys {unknown}; "
            f"allowed: {sorted(PUBLIC_SETTING_KEYS)}"
        )
    return raw


def _public_host_keys(hosts: object, label: str) -> tuple[str, ...]:
    """Return the listed host keys in program order; refuse any other value."""
    if (
        isinstance(hosts, list)
        and hosts
        and all(isinstance(item, str) and item in PUBLIC_KEYS for item in hosts)
        and len(set(hosts)) == len(hosts)
    ):
        return tuple(key for key in PUBLIC_KEYS if key in hosts)
    raise GuardInputError(
        f"{label} zeroTrust.publicHosts.hosts must be a non-empty list of "
        f"unique keys from {sorted(PUBLIC_KEYS)}"
    )


def _parse_stand_in(raw: Mapping[str, Any], stack: str, label: str) -> dict[str, Any]:
    """Return the stand-in fields (issue 645); refuse them on the wrong stack.

    They are checked while the public hosts are off too, as the program does.
    """
    prod = stack == STAND_IN_TARGET_STACK
    zone, tunnel_id = raw.get("standInFor"), raw.get("standInTunnel")
    if zone is not None and (
        prod or not isinstance(zone, str) or zone not in STAND_IN_ZONES
    ):
        raise GuardInputError(
            f"{label} zeroTrust.publicHosts.standInFor is only for the test cluster "
            f"and must be one of {sorted(STAND_IN_ZONES)}"
        )
    if tunnel_id is not None and not (
        prod and isinstance(tunnel_id, str) and ZT_TUNNEL_ID.fullmatch(tunnel_id)
    ):
        raise GuardInputError(
            f"{label} zeroTrust.publicHosts.standInTunnel is only for the prod "
            "cluster and must be a tunnel id"
        )
    return {"stand_in_for": zone, "stand_in_tunnel": tunnel_id}


def _parse_api_login(raw: Mapping[str, Any], stack: str, label: str) -> str | None:
    """Return the team of the login of ``api`` (S16.5), None while it is off.

    Its shape is checked while the public hosts are off too, as the program does.
    """
    login = raw.get("apiLogin")
    if login is None:
        return None
    if not isinstance(login, Mapping) or set(login) != ZT_API_LOGIN_KEYS:
        raise GuardInputError(
            f"{label} zeroTrust.publicHosts.apiLogin must be an object with only "
            "enabled and teamDomain"
        )
    if stack == ZT_API_LOGIN_REFUSED_STACK:
        raise GuardInputError(
            f"{label} zeroTrust.publicHosts.apiLogin is only for the test cluster"
        )
    domain = login["teamDomain"]
    if domain is None or not _is_team_domain(domain):
        raise GuardInputError(
            f"{label} zeroTrust.publicHosts.apiLogin.teamDomain must be "
            "<team>.cloudflareaccess.com"
        )
    return str(domain).partition(".")[0] if login["enabled"] is True else None


def _check_test_hosts(
    config: Mapping[str, Any], keys: Sequence[str], team: str | None, label: str
) -> None:
    """Refuse a way to the gateway of the test cluster that asks for no login."""
    if "shadow-api" in keys:
        raise GuardInputError(
            f"{label} zeroTrust.publicHosts.hosts must not name shadow-api in the test "
            "cluster: it leads to the gateway and has no login"
        )
    login = team is not None and all(
        _is_committed(_zone_value(config, name))
        for name in ("zoneId", "accessIdentityProviderId", "accessGithubTeam")
    )
    if ZT_API_KEY in keys and not login:
        raise GuardInputError(
            f"{label} zeroTrust.publicHosts.hosts may name api in the test cluster "
            "only with apiLogin.enabled and a complete Access configuration"
        )


def _parse_public_hosts(
    config: Mapping[str, Any], stack: str, label: str
) -> dict[str, Any]:
    """Return the ``publicHosts`` fields of a stack config (issue 416).

    Unknown keys are refused even while the switches are off (a typo such as
    ``host`` must never fall back to a default). ``hosts`` is required once
    enabled. Mirrors the program's gate: only ``enabled: true`` (a real boolean, as the
    program tests ``is True``) declares anything; ``serve`` needs it too. The
    object lives inside ``zeroTrust``, so Pulumi's string rewrite of top-level
    values (see ``_parse_rebuild``) does not reach these switches; a string
    ``"true"`` is deliberately off here, exactly as it is in the program.
    """
    raw = _public_settings(config, label)
    stand_in = _parse_stand_in(raw, stack, label)
    api_team = _parse_api_login(raw, stack, label)
    if raw.get("enabled") is not True:
        if raw.get("serve") is True:
            raise GuardInputError(
                f"{label} zeroTrust.publicHosts.serve requires enabled: true"
            )
        return {}
    keys = _public_host_keys(raw.get("hosts"), label)
    if stack != ZT_API_LOGIN_REFUSED_STACK:
        _check_test_hosts(config, keys, api_team, label)
    serve = raw.get("serve") is True
    edge = raw.get("edgeService")
    if serve and edge not in EDGE_SERVICES:
        raise GuardInputError(
            f"{label} zeroTrust.publicHosts.edgeService must be one of "
            f"{sorted(EDGE_SERVICES)}"
        )
    return {
        "public_hosts": keys,
        "public_serve": serve,
        "public_edge": edge if serve else None,
        "api_access_team": api_team,
        **stand_in,
    }


def _is_team_domain(value: object) -> bool:
    """Return True for an unset or a valid team domain."""
    return value is None or (
        isinstance(value, str) and ZT_TEAM_DOMAIN.fullmatch(value) is not None
    )


def _parse_status_page(
    config: Mapping[str, Any], stack: str, label: str
) -> dict[str, Any]:
    """Return the status page fields (issue 384); refuse the page for prod.

    Mirrors the program: only ``enabled: true`` counts, any key but ``teamDomain``
    is refused.
    """
    zero_trust = config.get(ZERO_TRUST_KEY)
    raw = zero_trust.get("statusPage") if isinstance(zero_trust, Mapping) else None
    if raw is None:
        return {}
    if (
        not isinstance(raw, Mapping)
        or "enabled" not in raw
        or set(raw) - ZT_STATUS_SETTING_KEYS
    ):
        raise GuardInputError(
            f"{label} zeroTrust.statusPage must be an object with only enabled "
            "and teamDomain"
        )
    domain = raw.get("teamDomain")
    if not _is_team_domain(domain):
        raise GuardInputError(
            f"{label} zeroTrust.statusPage.teamDomain must be "
            "<team>.cloudflareaccess.com"
        )
    if raw["enabled"] is not True:
        return {}
    if stack == ZT_STATUS_REFUSED_STACK:
        raise GuardInputError(
            f"{label} zeroTrust.statusPage is only for the test cluster"
        )
    team = domain.partition(".")[0] if domain else None
    return {"status_page": True, "status_access_team": team}


def _check_view_switches(raw: Mapping[str, Any], label: str) -> None:
    """Refuse a switch of the cluster view without the one that it stands on."""
    if raw.get("logs") is True and raw.get("serve") is not True:
        raise GuardInputError(
            f"{label} zeroTrust.clusterView.logs requires serve: true"
        )
    if raw.get("serve") is True and raw["enabled"] is not True:
        raise GuardInputError(
            f"{label} zeroTrust.clusterView.serve requires enabled: true"
        )


def _parse_cluster_view(config: Mapping[str, Any], label: str) -> dict[str, Any]:
    """Return the cluster view fields (issue 375).

    Mirrors the program: ``serve`` needs ``enabled``, which needs ``teamDomain``, so a
    route without the login check of the connector cannot be written.
    """
    zero_trust = config.get(ZERO_TRUST_KEY)
    raw = zero_trust.get("clusterView") if isinstance(zero_trust, Mapping) else None
    if raw is None:
        return {}
    if (
        not isinstance(raw, Mapping)
        or "enabled" not in raw
        or set(raw) - ZT_VIEW_SETTING_KEYS
    ):
        raise GuardInputError(
            f"{label} zeroTrust.clusterView must be an object with only enabled, "
            "logs, serve and teamDomain"
        )
    domain = raw.get("teamDomain")
    if not _is_team_domain(domain):
        raise GuardInputError(
            f"{label} zeroTrust.clusterView.teamDomain must be "
            "<team>.cloudflareaccess.com"
        )
    _check_view_switches(raw, label)
    if raw["enabled"] is not True:
        return {}
    if domain is None:
        raise GuardInputError(f"{label} zeroTrust.clusterView requires teamDomain")
    return {
        "view_access_team": domain.partition(".")[0],
        "view_serve": raw.get("serve") is True,
        "view_logs": raw.get("logs") is True,
    }


def _uptime_object(config: Mapping[str, Any], label: str) -> Mapping[str, Any] | None:
    """Return the ``uptimePage`` object after the shape checks, None if unset."""
    zero_trust = config.get(ZERO_TRUST_KEY)
    raw = zero_trust.get("uptimePage") if isinstance(zero_trust, Mapping) else None
    if raw is None:
        return None
    if not isinstance(raw, Mapping) or set(raw) != ZT_UPTIME_SETTING_KEYS:
        raise GuardInputError(
            f"{label} zeroTrust.uptimePage must be an object with only enabled "
            "and tunnelId"
        )
    tunnel = str(raw["tunnelId"])
    if not is_placeholder(tunnel) and not ZT_TUNNEL_ID.fullmatch(tunnel):
        raise GuardInputError(
            f"{label} zeroTrust.uptimePage.tunnelId must be a tunnel id"
        )
    return raw


def _check_uptime_stack(config: Mapping[str, Any], stack: str, label: str) -> None:
    """Refuse the page for another stack, or a record outside the zone of the host.

    Without a zone name nothing of the stack is declared, so there is no wrong zone.
    """
    if stack not in (ZT_UPTIME_DNS_STACK, ZT_UPTIME_ROUTE_STACK):
        raise GuardInputError(
            f"{label} zeroTrust.uptimePage is unknown to the stack {stack}"
        )
    zone = _zone_value(config, "zoneName") if stack == ZT_UPTIME_DNS_STACK else None
    if zone is not None and ZT_UPTIME_HOST != f"uptime.{zone}":
        raise GuardInputError(
            f"{label} zeroTrust.uptimePage needs the zone of {ZT_UPTIME_HOST}"
        )


def _parse_uptime_page(
    config: Mapping[str, Any], stack: str, label: str
) -> dict[str, Any]:
    """Return the uptime page fields (issue 475).

    Mirrors the program: both keys are required, only ``enabled: true`` counts, the
    stack that owns the record must own the zone of the host, and a placeholder id
    declares nothing.
    """
    raw = _uptime_object(config, label)
    if raw is None:
        return {}
    enabled = raw["enabled"] is True
    if enabled:
        _check_uptime_stack(config, stack, label)
    tunnel = str(raw["tunnelId"])
    return {
        "uptime_tunnel": tunnel,
        "uptime_page": enabled and not is_placeholder(tunnel),
    }


def _zero_trust_enabled(config: Mapping[str, Any]) -> bool:
    """Return True only for ``zeroTrust.enabled: true`` (the program's gate)."""
    zero_trust = config.get(ZERO_TRUST_KEY)
    return isinstance(zero_trust, Mapping) and zero_trust.get("enabled") is True


def _edge_tls_enabled(config: Mapping[str, Any]) -> bool:
    """Return True only for ``edgeTls.enabled: true`` (the program's gate)."""
    edge_tls = config.get(EDGE_TLS_KEY)
    return isinstance(edge_tls, Mapping) and edge_tls.get("enabled") is True


def _edge_cache_enabled(config: Mapping[str, Any]) -> bool:
    """Return True only for ``edgeCache.enabled: true`` (the program's gate)."""
    edge_cache = config.get(EDGE_CACHE_KEY)
    return isinstance(edge_cache, Mapping) and edge_cache.get("enabled") is True


def _edge_cache_app(config: Mapping[str, Any]) -> bool:
    """Return True only for ``edgeCache.app: true`` while ``enabled`` is true."""
    edge_cache = config.get(EDGE_CACHE_KEY)
    return (
        _edge_cache_enabled(config)
        and isinstance(edge_cache, Mapping)
        and edge_cache.get("app") is True
    )


def _edge_protection(
    config: Mapping[str, Any], label: str
) -> tuple[bool, bool, bool | None] | None:
    """Return the rule switches, the last one None when it is not set.

    Any other shape is refused, as the program does.
    """
    raw = config.get(EDGE_PROTECTION_KEY)
    if raw is None:
        return None
    if (
        not isinstance(raw, Mapping)
        or set(raw) - {PROTECTION_OPTIONAL} != set(PROTECTION_SWITCHES)
        or not all(isinstance(value, bool) for value in raw.values())
    ):
        raise GuardInputError(
            f"{label} edgeProtection must hold the booleans {PROTECTION_SWITCHES} "
            f"and may hold {PROTECTION_OPTIONAL}, nothing else"
        )
    return (raw["countryBlock"], raw["probeBlock"], raw.get(PROTECTION_OPTIONAL))


def _edge_cdn(config: Mapping[str, Any], label: str) -> bool | None:
    """Return the rule switch in mode cloudflare; None when unset or mode none."""
    raw = config.get(EDGE_CDN_KEY)
    if raw is None:
        return None
    if (
        not isinstance(raw, Mapping)
        or set(raw) != {"mode", "enabled"}
        or raw["mode"] not in ("none", "cloudflare")
        or not isinstance(raw["enabled"], bool)
    ):
        raise GuardInputError(
            f"{label} edgeCdn must hold mode (none or cloudflare) and the boolean "
            "enabled"
        )
    return raw["enabled"] if raw["mode"] == "cloudflare" else None


def _api_audit(config: Mapping[str, Any], label: str) -> bool:
    """Return the ``apiAudit`` switch; Pulumi may store a boolean as a string."""
    raw = config.get(API_AUDIT_KEY, False)
    if isinstance(raw, bool):
        return raw
    if raw in ATTACH_STRINGS:
        return raw == "true"
    raise GuardInputError(f"{label} {API_AUDIT_KEY} must be true or false")


def _mail_values(raw: Mapping[str, Any]) -> tuple[Any, ...]:
    """Return the verification code and both DKIM targets, or none if not a pair."""
    dkim = raw.get("dkim")
    if not isinstance(dkim, list) or len(dkim) != 2:
        return ()
    return (raw.get("verification"), *dkim)


def _mail_ready(raw: Mapping[str, Any]) -> bool:
    """Return True when the switch is on and every value is committed."""
    values = _mail_values(raw)
    return (
        raw.get("enabled") is True
        and bool(values)
        and all(_is_committed(item) for item in values)
    )


def _parse_mail(config: Mapping[str, Any], label: str) -> MailConfig | None:
    """Return the mail records of the stack (issue 774), or None while it is off.

    Mirrors the program: only ``enabled: true`` counts, and a missing or a
    placeholder value declares nothing. Any other value must have its exact form.
    """
    raw = config.get(MAIL_KEY)
    if raw is None:
        return None
    if not isinstance(raw, Mapping) or set(raw) - MAIL_SETTING_KEYS:
        raise GuardInputError(
            f"{label} mail must be an object with only {sorted(MAIL_SETTING_KEYS)}"
        )
    if not _mail_ready(raw):
        return None
    policy = raw.get("dmarc")
    if raw.get("relay") != MAIL_RELAY or policy not in MAIL_DMARC_POLICIES:
        raise GuardInputError(
            f"{label} mail.relay must be {MAIL_RELAY} and mail.dmarc one of "
            f"{', '.join(MAIL_DMARC_POLICIES)}"
        )
    code, *targets = _mail_values(raw)
    if not MAIL_VERIFICATION.fullmatch(code) or not all(
        MAIL_DKIM_TARGET.fullmatch(target) for target in targets
    ):
        raise GuardInputError(
            f"{label} mail.verification must be brevo-code:<32 hex digits> and "
            "each mail.dkim target a name below brevo.com"
        )
    return MailConfig(code, (targets[0], targets[1]), str(policy))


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


def _uptime_page_findings(configs: Sequence[StackConfig]) -> list[str]:
    """Require one tunnel id in both files, and no route without its record.

    The test stack may be off alone: that is the way back, and the host answers 404.
    """
    ids = {config.stack: config.uptime_tunnel for config in configs}
    on = {config.stack for config in configs if config.uptime_page}
    findings = []
    if on and ids.get(ZT_UPTIME_DNS_STACK) != ids.get(ZT_UPTIME_ROUTE_STACK):
        findings.append("zeroTrust.uptimePage.tunnelId differs between the stack files")
    if on == {ZT_UPTIME_ROUTE_STACK}:
        findings.append(
            f"zeroTrust.uptimePage is on in stack {ZT_UPTIME_ROUTE_STACK} without its "
            f"record in stack {ZT_UPTIME_DNS_STACK}"
        )
    return findings


def check_nodes(configs: Sequence[StackConfig]) -> GuardResult:
    """Cap the declared servers across every committed stack file.

    It is the check that sees both files, so it compares the uptime page as well.
    """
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
    findings.extend(_uptime_page_findings(configs))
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


def _r2_lock_findings(step: Mapping[str, Any], op: object, urn: str) -> list[str]:
    """Allow a lock only as a create with the exact reviewed rule of its bucket."""
    if op != "create":
        return [f"{urn} {op}s an R2 bucket lock; locks are only created, never changed"]
    inputs = step_state(step).get("inputs")
    values = inputs if isinstance(inputs, Mapping) else {}
    if _key_collisions(values):
        return [f"{urn} lock rules name one key twice"]
    condition = R2_BUCKET_LOCKS.get(str(values.get("bucketName")))
    if condition is None:
        return [f"{urn} locks a bucket that must not have a lock"]
    wanted = [
        {"id": R2_LOCK_RULE_ID, "enabled": True, "prefix": "", "condition": condition}
    ]
    if canonical_rules(values.get("rules")) == canonical_rules(wanted):
        return []
    return [f"{urn} lock rules must be exactly {wanted!r}"]


def canonical_rules(rules: object) -> str:
    """Return the rules as JSON, so that ``True`` and ``1`` stay different."""
    return json.dumps(_normalized(rules), sort_keys=True, default=str)


def _mail_shape_findings(urn: str, values: Mapping[str, Any]) -> list[str]:
    """Require the fixed type of a mail record, and that it is not proxied."""
    kind = MAIL_RECORD_TYPES[resource_name(urn)]
    if values.get("type") == kind and values.get("proxied") is False:
        return []
    return [f"{urn} mail record must be a {kind} with proxied false"]


def _dns_record_findings(step: Mapping[str, Any], urn: str) -> list[str]:
    """Require a proxied CNAME that targets a ``cfargotunnel.com`` host.

    A mail record (issue 774) has a fixed name and type instead and is never proxied;
    ``check_zero_trust`` compares its values with the committed config.
    """
    inputs = step_state(step).get("inputs")
    values = inputs if isinstance(inputs, Mapping) else {}
    if resource_name(urn) in MAIL_RECORD_TYPES:
        return _mail_shape_findings(urn, values)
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
    # Compared by type too: False and 0.0 are not the number 0.
    if any(
        pair == allowed and type(pair[1]) is type(allowed[1])
        for allowed in EDGE_ZONE_SETTINGS
    ):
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


def cache_expression(zone_name: str) -> str:
    """Return the exact cache response rule expression of a zone."""
    return (
        f'(http.host in {{"{zone_name}" "www.{zone_name}"}} and '
        f'starts_with(http.request.uri.path, "{CACHE_STATIC_PATH}") and '
        f"http.response.code ge {CACHE_ERROR_CODE})"
    )


def cache_app_expression(zone_name: str) -> str:
    """Return the exact cache response rule expression of the CRM app host."""
    return (
        f'(http.host eq "app.{zone_name}" and '
        f'starts_with(http.request.uri.path, "{CACHE_APP_STATIC_PATH}") and '
        f"http.response.code ge {CACHE_ERROR_CODE})"
    )


def _cache_rule_findings(rules: object, urn: str) -> list[str]:
    """Judge every rule: enabled ``set_cache_control`` with the exact parameters.

    One or two rules are possible; which count is right and the expressions
    depend on the committed switch and are checked in ``_edge_step_findings``.
    """
    if not (isinstance(rules, list) and len(rules) in (1, 2)):
        return [f"{urn} cache ruleset must carry one or two rules"]
    findings = []
    for index, item in enumerate(rules):
        label = "cache rule" if index == 0 else "second cache rule"
        rule = _normalized(item) if isinstance(item, Mapping) else {}
        if rule.get("action") != "set_cache_control":
            findings.append(f"{urn} {label} action must be 'set_cache_control'")
        if rule.get("actionParameters") != CACHE_ACTION_PARAMETERS:
            findings.append(
                f"{urn} {label} actionParameters must be exactly "
                f"{CACHE_ACTION_PARAMETERS!r}"
            )
        if rule.get("enabled") is not True:
            findings.append(f"{urn} {label} must be enabled")
    return findings


def _ruleset_findings(step: Mapping[str, Any], urn: str) -> list[str]:
    """Require a zone ruleset of a known phase with its exact rule.

    The rules of the phases in ``EXACT_PHASES`` depend on the committed switches, so
    ``_exact_rule_findings`` compares them.
    """
    inputs = step_state(step).get("inputs")
    values = inputs if isinstance(inputs, Mapping) else {}
    findings = []
    if values.get("kind") != "zone":
        findings.append(f"{urn} ruleset kind must be 'zone'")
    cache = values.get("phase") == CACHE_PHASE
    exact = str(values.get("phase")) in EXACT_PHASES
    if values.get("phase") != WAF_PHASE and not cache and not exact:
        findings.append(
            f"{urn} ruleset phase must be {WAF_PHASE!r}, {CACHE_PHASE!r} or one of "
            f"{list(EXACT_PHASES)}"
        )
    if values.get("accountId") is not None:
        findings.append(f"{urn} ruleset must not set accountId; it is zone scoped")
    rules = values.get("rules")
    if exact:
        return findings
    if cache:
        findings.extend(_cache_rule_findings(rules, urn))
    else:
        findings.extend(_ruleset_rule_findings(rules, urn))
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
        findings.extend(_r2_lock_findings(step, op, urn))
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


def _block_rule(
    expression: str, enabled: bool, **more: Mapping[str, Any]
) -> dict[str, Any]:
    """Return one exact block rule."""
    rule = {"action": "block", "expression": expression, "enabled": enabled}
    return {**rule, **more}


def _exact_rules(phase: object, config: StackConfig) -> list[dict[str, Any]] | None:
    """Return the exact rules of a phase of ``EXACT_PHASES``; None if it is off."""
    if phase == CDN_PHASE:
        if config.edge_cdn is None:
            return None
        zone = str(config.zone_name)
        static = (
            f'((http.host in {{"{zone}" "www.{zone}"}} and '
            f'starts_with(http.request.uri.path, "{CACHE_STATIC_PATH}")) or '
            f'(http.host eq "app.{zone}" and '
            f'starts_with(http.request.uri.path, "{CACHE_APP_STATIC_PATH}")))'
        )
        uncached = f'(http.host in {{"api.{zone}" "shadow-api.{zone}" "flags.{zone}"}})'
        return [
            {
                "action": "set_cache_settings",
                "actionParameters": parameters,
                "expression": expression,
                "enabled": config.edge_cdn,
            }
            for parameters, expression in (
                (CDN_STATIC_PARAMETERS, static),
                (CDN_UNCACHED_PARAMETERS, uncached),
            )
        ]
    if config.edge_protection is None:
        return None
    country, probe, rate = config.edge_protection
    if phase == RATE_PHASE:
        if rate is None:
            return None
        return [_block_rule(RATE_EXPRESSION, rate, ratelimit=RATE_LIMIT)]
    return [
        _block_rule(COUNTRY_EXPRESSION, country),
        _block_rule(PROBE_EXPRESSION, probe),
    ]


def _same_json(left: object, right: object) -> bool:
    """Compare as JSON text: ``True`` is not 1 and 10 is not 10.0."""
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def _exact_rule_findings(
    values: Mapping[str, Any], config: StackConfig, urn: str
) -> list[str]:
    """Compare every rule of an ``EXACT_PHASES`` ruleset, but for its description."""
    rules = values.get("rules")
    got = [
        {key: value for key, value in _normalized(rule).items() if key != "description"}
        if isinstance(rule, Mapping)
        else rule
        for rule in (rules if isinstance(rules, list) else [])
    ]
    wanted = _exact_rules(values.get("phase"), config)
    if _same_json(got, wanted) and not _key_collisions(rules):
        return []
    return [
        f"{urn} rules of phase {values.get('phase')!r} differ from the committed "
        f"switches of stack {config.stack}; they must be exactly {wanted!r}"
    ]


def _wanted_expressions(values: Mapping[str, Any], config: StackConfig) -> list[str]:
    """Return the exact rule expressions, in order, of the phase and the zone."""
    if values.get("phase") != CACHE_PHASE:
        return [WAF_EXPRESSION]
    zone = str(config.zone_name)
    wanted = [cache_expression(zone)]
    if config.edge_cache_app:
        wanted.append(cache_app_expression(zone))
    return wanted


def _ruleset_expression_findings(
    values: Mapping[str, Any], config: StackConfig, urn: str
) -> list[str]:
    """Require the exact expressions in order; the cache phase no other rule."""
    rules = values.get("rules")
    wanted = _wanted_expressions(values, config)
    findings = []
    if values.get("phase") == CACHE_PHASE and (
        not isinstance(rules, list) or len(rules) != len(wanted)
    ):
        findings.append(
            f"{urn} cache ruleset must carry exactly {len(wanted)} rule(s) "
            f"(edgeCache.app is {config.edge_cache_app})"
        )
    items = rules if isinstance(rules, list) else []
    for index, want in enumerate(wanted):
        rule = items[index] if index < len(items) else None
        expression = rule.get("expression") if isinstance(rule, Mapping) else None
        if expression != want:
            findings.append(
                f"{urn} ruleset rule {index + 1} expression is {expression!r}; "
                f"it must be {want!r}"
            )
    return findings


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
    if str(values.get("phase")) in EXACT_PHASES:
        return _exact_rule_findings(values, config, urn)
    return _ruleset_expression_findings(values, config, urn)


def _ruleset_phase(step: Mapping[str, Any]) -> object:
    """Return the phase of a Ruleset step, None for any other type."""
    inputs = step_state(step).get("inputs")
    if step_state(step).get("type") != RULESET_TYPE or not isinstance(inputs, Mapping):
        return None
    return inputs.get("phase")


def _edge_switch_problem(step: Mapping[str, Any], config: StackConfig) -> str:
    """Return why the committed switch of this edge step is off, or ``""``."""
    phase = str(_ruleset_phase(step))
    if phase in EXACT_PHASES:
        off = _exact_rules(phase, config) is None
        name = EXACT_PHASES[phase]
        return f"{name} does not declare the phase {phase!r}" if off else ""
    if phase == CACHE_PHASE:
        return "" if config.edge_cache_enabled else "edgeCache.enabled is not true"
    return "" if config.edge_tls_enabled else "edgeTls.enabled is not true"


def check_edge_tls(document: object, config: StackConfig) -> GuardResult:
    """Require the switch of the edge resource and the committed zone and hosts.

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
        problem = _edge_switch_problem(step, config)
        if problem:
            findings.append(
                f"{step_urn(step)} changes an edge resource while {problem} in the "
                f"committed config of stack {config.stack}"
            )
            continue
        findings.extend(_edge_step_findings(step, config))
    return GuardResult("edge-tls", tuple(findings))


# ------------------------------------------------- Zero Trust content (issue 751)
#
# Exact-match model. From the committed stack config alone (account id, the
# ``zeroTrust`` object, the declared nodes and the stack-file name) the guard
# builds the complete set of Zero Trust resources the program may declare and
# the full canonical input mapping of each. It is an independent copy of the
# rules of ``pulumi/clusters/_zero_trust.py``: the guard must not import or
# trust the program it checks, and a parity unit test keeps the two in sync.

ZT_PROJECT = "contabo-clusters"
ZT_GITHUB_ORGANIZATION = "VilnaCRM-Org"
ZT_API_SERVICE = "tcp://127.0.0.1:6443"
ZT_CATCH_ALL = {"service": "http_status:404"}
# Stack-file name -> the stack names its previews may carry in a URN (the CI
# aliases ``prod`` and ``test`` map to the files ``main`` and ``rehearsal``).
ZT_STACK_SEGMENTS = {
    "main": frozenset({"main", "prod"}),
    "rehearsal": frozenset({"rehearsal", "test"}),
}
ZT_STEP_OPS = frozenset({"create", "update", "import", "same"})
ZT_ID_OPS = frozenset({"same", "update", "import"})
# Bridge metadata of a step's inputs, dropped at the top level only.
ZT_METADATA_KEYS = frozenset({"__defaults", "__meta"})
ZT_SLOT = "<reference slot>"
ZT_AUDIENCE_SLOT = "<audience slot>"
ZT_VIEW_AUDIENCE_SLOT = "<audience slot of the cluster view>"
# A slot of its own, because a slot that stands twice keeps only its last value.
ZT_LOGS_AUDIENCE_SLOT = "<audience slot of the log lines>"
ZT_API_AUDIENCE_SLOT = "<audience slot of the host api>"
ZT_SLOTS = frozenset(
    {
        ZT_SLOT,
        ZT_AUDIENCE_SLOT,
        ZT_VIEW_AUDIENCE_SLOT,
        ZT_LOGS_AUDIENCE_SLOT,
        ZT_API_AUDIENCE_SLOT,
    }
)
ZT_NOT_DECLARED = (
    "is not a Zero Trust resource declared by the committed config of stack "
    "{stack} (zeroTrust.enabled, contabo-clusters:cloudflareAccountId, "
    "zeroTrust.zoneName, zoneId, accessIdentityProviderId, "
    "accessGithubTeam, mail and the declared nodes)"
)


def _is_committed(value: object) -> bool:
    """Return True for a non-empty string that is not a placeholder."""
    return isinstance(value, str) and bool(value) and not is_placeholder(value)


@dataclass(frozen=True)
class _Ref:
    """One reference slot of a resource: an output of another resource."""

    prop: str
    target: tuple[str, str]
    template: str = "{}"
    slot: str = ZT_SLOT
    output: str = "id"


@dataclass(frozen=True)
class _Expected:
    """The canonical inputs of one expected resource."""

    inputs: dict[str, Any]
    refs: tuple[_Ref, ...] = ()


def _zt_tunnel_expected(
    config: StackConfig, key: str, name: str, ingresses: Any, *refs: _Ref
) -> Any:
    """Return the expected tunnel and tunnel config entries of one tunnel.

    ``refs`` are the reference slots of the ingress rules.
    """
    account = config.account_id
    tunnel = (ZT_TUNNEL_TYPE, f"zt-tunnel-{key}")
    return {
        tunnel: _Expected(
            {"accountId": account, "name": name, "configSrc": "cloudflare"}
        ),
        (ZT_TUNNEL_CONFIG_TYPE, f"zt-config-{key}"): _Expected(
            {
                "accountId": account,
                "tunnelId": ZT_SLOT,
                "config": {"ingresses": ingresses},
            },
            (_Ref("tunnelId", tunnel), *refs),
        ),
    }


def _zt_status_expected(config: StackConfig) -> dict[Any, _Expected]:
    """Return the Access application and DNS record of the status page, if on."""
    if not config.status_page:
        return {}
    host = f"status.{config.zone_name}"
    return _zt_access_expected(config, ZT_STATUS_KEY, host, f"{config.stack}-ingress")


def _zt_view_expected(config: StackConfig) -> dict[Any, _Expected]:
    """Return the Access application and DNS record of the cluster view, if on.

    Its application has the managed OAuth of the agents, and no other one has it.
    """
    if config.view_access_team is None:
        return {}
    host = f"{ZT_VIEW_LABEL}.{config.zone_name}"
    found = _zt_access_expected(config, ZT_VIEW_KEY, host, f"{config.stack}-ingress")
    application = found[(ZT_ACCESS_APPLICATION_TYPE, f"zt-app-{ZT_VIEW_KEY}")]
    application.inputs["oauthConfiguration"] = ZT_VIEW_AGENT_LOGIN
    return found


def _zt_api_expected(config: StackConfig) -> dict[Any, _Expected]:
    """Return the Access application of the host ``api``, if its login is on.

    Its DNS record belongs to the public hosts and may follow in a later apply.
    """
    if config.api_access_team is None:
        return {}
    host = f"{PUBLIC_KEYS[ZT_API_KEY]}{config.zone_name}"
    found = _zt_access_expected(config, ZT_API_KEY, host, f"{config.stack}-ingress")
    key = (ZT_ACCESS_APPLICATION_TYPE, f"zt-app-{ZT_API_KEY}")
    return {key: found[key]}


def _zt_access_expected(
    config: StackConfig, node: str, host: str, tunnel_key: str
) -> dict[Any, _Expected]:
    """Return the expected Access application and DNS record of one hostname."""
    policy = (ZT_ACCESS_POLICY_TYPE, "zt-policy-admins")
    tunnel = (ZT_TUNNEL_TYPE, f"zt-tunnel-{tunnel_key}")
    application = {
        "accountId": config.account_id,
        "name": host,
        "domain": host,
        "type": "self_hosted",
        "allowedIdps": [config.access_idp_id],
        "autoRedirectToIdentity": True,
        "appLauncherVisible": False,
        "sessionDuration": "8h",
        "policies": [{"id": ZT_SLOT, "precedence": 1}],
    }
    record = {
        "zoneId": config.zone_id,
        "name": host,
        "type": "CNAME",
        "ttl": 1,
        "proxied": True,
        "content": ZT_SLOT,
    }
    return {
        (ZT_ACCESS_APPLICATION_TYPE, f"zt-app-{node}"): _Expected(
            application, (_Ref("policies", policy),)
        ),
        (DNS_RECORD_TYPE, f"zt-dns-{node}"): _Expected(
            record, (_Ref("content", tunnel, "{}" + TUNNEL_CNAME_SUFFIX),)
        ),
    }


def _zt_policy_expected(config: StackConfig) -> dict[Any, _Expected]:
    """Return the expected reusable allow policy of the stack."""
    organization = {
        "name": ZT_GITHUB_ORGANIZATION,
        "team": config.access_github_team,
        "identityProviderId": config.access_idp_id,
    }
    inputs = {
        "accountId": config.account_id,
        "name": f"{config.stack}-admins",
        "decision": "allow",
        "includes": [{"githubOrganization": organization}],
    }
    return {(ZT_ACCESS_POLICY_TYPE, "zt-policy-admins"): _Expected(inputs)}


def _zt_public_rules(config: StackConfig) -> tuple[list[dict[str, Any]], list[_Ref]]:
    """Return the ingress rules of the public hosts, in match order, and their slots."""
    edge = str(config.public_edge)
    zone = config.zone_name
    rules: list[dict[str, Any]] = [
        {
            "hostname": f"{PUBLIC_KEYS[key]}{zone}",
            "service": edge,
        }
        for key in config.public_hosts
        if key != "flags"
    ]
    refs: list[_Ref] = []
    if ZT_API_KEY in config.public_hosts and config.api_access_team is not None:
        check, ref = _zt_login_check(
            config.api_access_team, ZT_API_KEY, ZT_API_AUDIENCE_SLOT
        )
        rules[config.public_hosts.index(ZT_API_KEY)].update(check)
        refs.append(ref)
    if "flags" in config.public_hosts:
        flags = f"flags.{zone}"
        rules.append({"hostname": flags, "path": OFREP_PATH, "service": edge})
        rules.append({"hostname": flags, **ZT_CATCH_ALL})
    if config.stand_in_for is not None:
        rules.extend(
            {
                "hostname": f"{PUBLIC_KEYS[key]}{config.stand_in_for}",
                "service": edge,
                "originRequest": {"httpHostHeader": f"{PUBLIC_KEYS[key]}{zone}"},
            }
            for key in config.public_hosts
            if key not in ("flags", ZT_API_KEY)
        )
    return rules, refs


def _zt_public_expected(config: StackConfig) -> dict[Any, _Expected]:
    """Return the expected public DNS records (they need only the zone id)."""
    if not _is_committed(config.zone_id):
        return {}
    tunnel = (ZT_TUNNEL_TYPE, f"zt-tunnel-{config.stack}-ingress")
    content = ZT_SLOT
    refs: tuple[_Ref, ...] = (_Ref("content", tunnel, "{}" + TUNNEL_CNAME_SUFFIX),)
    if config.stand_in_tunnel is not None:
        # The target is the committed id of the stand-in, so nothing is a reference.
        content, refs = config.stand_in_tunnel + TUNNEL_CNAME_SUFFIX, ()
    return {
        (DNS_RECORD_TYPE, f"zt-dns-public-{key}"): _Expected(
            {
                "zoneId": config.zone_id,
                "name": f"{PUBLIC_KEYS[key]}{config.zone_name}",
                "type": "CNAME",
                "ttl": 1,
                "proxied": True,
                "content": content,
            },
            refs,
        )
        for key in config.public_hosts
    }


def _zt_uptime_expected(config: StackConfig) -> dict[Any, _Expected]:
    """Return the record of the uptime page: one host, one stack, one literal tunnel."""
    if (
        not config.uptime_page
        or config.stack != ZT_UPTIME_DNS_STACK
        or not _is_committed(config.zone_id)
    ):
        return {}
    record = {
        "zoneId": config.zone_id,
        "name": ZT_UPTIME_HOST,
        "type": "CNAME",
        "ttl": 1,
        "proxied": True,
        "content": f"{config.uptime_tunnel}{TUNNEL_CNAME_SUFFIX}",
    }
    return {(DNS_RECORD_TYPE, ZT_UPTIME_RECORD): _Expected(record)}


def _zt_uptime_findings(
    config: StackConfig,
    expected: Mapping[tuple[str, str], _Expected],
    index: Mapping[tuple[str, str], Mapping[str, Any]],
) -> list[str]:
    """Require that the committed tunnel id is the real ingress tunnel of test.

    The prod stack cannot read it, so this preview is where a wrong or old id is found,
    before the record of prod sends visitors there. It counts also while the route is
    off, because the record may stay. A tunnel that is created in this preview has no id
    yet and fails too. The real id is not echoed.
    """
    key = (ZT_TUNNEL_TYPE, f"zt-tunnel-{ZT_UPTIME_ROUTE_STACK}-ingress")
    if key not in expected or not _is_committed(config.uptime_tunnel):
        return []
    step = index.get(key)
    if step is not None and _step_output(step, "id") == config.uptime_tunnel:
        return []
    return [
        "zeroTrust.uptimePage.tunnelId is not the id of the ingress tunnel of stack "
        f"{config.stack} in this preview"
    ]


def _zt_access_ready(config: StackConfig) -> bool:
    """Return True when every value that Access and DNS need is committed."""
    return all(
        _is_committed(item)
        for item in (config.zone_id, config.access_idp_id, config.access_github_team)
    )


def _zt_ingress_expected(config: StackConfig) -> dict[tuple[str, str], _Expected]:
    """Return the ingress tunnel and its config; always ends in the bare 404."""
    rules: list[dict[str, Any]] = []
    refs: list[_Ref] = []
    if config.public_serve:
        rules, refs = _zt_public_rules(config)
    if config.uptime_page and config.stack == ZT_UPTIME_ROUTE_STACK:
        rules.append({"hostname": ZT_UPTIME_HOST, "service": ZT_UPTIME_SERVICE})
    if config.status_page and _zt_access_ready(config):
        rule, status_refs = _zt_status_rule(config)
        rules.append(rule)
        refs.extend(status_refs)
    if config.view_access_team and config.view_serve and _zt_access_ready(config):
        host = f"{ZT_VIEW_LABEL}.{config.zone_name}"
        if config.view_logs:
            check, ref = _zt_login_check(
                config.view_access_team, ZT_VIEW_KEY, ZT_LOGS_AUDIENCE_SLOT
            )
            logs = {"path": ZT_LOGS_PATH, "service": ZT_LOGS_SERVICE}
            rules.append({"hostname": host, **logs, **check})
            refs.append(ref)
        check, ref = _zt_login_check(
            config.view_access_team, ZT_VIEW_KEY, ZT_VIEW_AUDIENCE_SLOT
        )
        rules.append({"hostname": host, "service": ZT_VIEW_SERVICE, **check})
        refs.append(ref)
    rules.append(dict(ZT_CATCH_ALL))
    name = f"{config.stack}-ingress"
    return _zt_tunnel_expected(config, name, name, rules, *refs)


def _zt_status_rule(config: StackConfig) -> tuple[dict[str, Any], list[_Ref]]:
    """Return the status page rule and the slot of its audience tag, if any."""
    rule: dict[str, Any] = {
        "hostname": f"status.{config.zone_name}",
        "service": ZT_STATUS_SERVICE,
    }
    if config.status_access_team is None:
        return rule, []
    check, ref = _zt_login_check(
        config.status_access_team, ZT_STATUS_KEY, ZT_AUDIENCE_SLOT
    )
    return {**rule, **check}, [ref]


def _zt_login_check(team: str, key: str, slot: str) -> tuple[dict[str, Any], _Ref]:
    """Return the login check of a tunnel rule and the slot of its audience tag."""
    access = {"required": True, "teamName": team, "audTags": [slot]}
    application = (ZT_ACCESS_APPLICATION_TYPE, f"zt-app-{key}")
    ref = _Ref("config", application, slot=slot, output="aud")
    return {"originRequest": {"access": access}}, ref


def _zt_host_expected(
    config: StackConfig, node: str
) -> dict[tuple[str, str], _Expected]:
    """Return a node's host tunnel and its config (kube API rule, then 404)."""
    rule = {
        "hostname": f"kube-{node}.{config.zone_name}",
        "service": ZT_API_SERVICE,
    }
    return _zt_tunnel_expected(
        config,
        f"host-{node}",
        f"{config.stack}-host-{node}",
        [rule, dict(ZT_CATCH_ALL)],
    )


def zero_trust_expected(config: StackConfig) -> dict[tuple[str, str], _Expected]:
    """Return every Zero Trust resource the committed config lets a stack declare.

    Disabled, or without a committed account id and zone name (a placeholder
    ``cloudflareAccountId`` or ``zoneName``): nothing. While ``zoneId``, the
    identity provider or the GitHub team is still a placeholder: the tunnels
    and their configs only. Otherwise also the policy and, per node, an
    Access application and a DNS record. Nodes with a placeholder import are
    not declared. With ``publicHosts.enabled`` the declared public DNS records
    (they need only a committed ``zoneId``) are added, and with ``serve`` the
    ingress tunnel carries the public rules instead of the bare 404. With
    ``statusPage.enabled`` and Access configured, the status host is added, and with
    ``clusterView.enabled`` the host of the cluster view. ``uptimePage.enabled`` adds
    one ingress rule in the test stack and one DNS record in the prod stack.
    """
    if not (
        config.zero_trust_enabled
        and _is_committed(config.account_id)
        and _is_committed(config.zone_name)
    ):
        return {}
    nodes = [node.name for node in config.nodes if not node.import_unset]
    expected = _zt_ingress_expected(config)
    expected.update(_zt_public_expected(config))
    expected.update(_zt_uptime_expected(config))
    for node in nodes:
        expected.update(_zt_host_expected(config, node))
    if _zt_access_ready(config):
        expected.update(_zt_policy_expected(config))
        for node in nodes:
            host = f"kube-{node}.{config.zone_name}"
            expected.update(_zt_access_expected(config, node, host, f"host-{node}"))
        expected.update(_zt_status_expected(config))
        expected.update(_zt_view_expected(config))
        expected.update(_zt_api_expected(config))
    return expected


def mail_expected(config: StackConfig) -> dict[tuple[str, str], _Expected]:
    """Return the DNS records that the committed ``mail`` object declares."""
    if config.mail is None or not (
        _is_committed(config.zone_id) and _is_committed(config.zone_name)
    ):
        return {}
    zone, mail = config.zone_name, config.mail
    dmarc = MAIL_DMARC.format(policy=mail.dmarc)
    records = {
        "mail-dns-spf": (zone, f'"{MAIL_SPF}"'),
        "mail-dns-verification": (zone, f'"{mail.verification}"'),
        "mail-dns-dkim-1": (f"brevo1._domainkey.{zone}", mail.dkim[0]),
        "mail-dns-dkim-2": (f"brevo2._domainkey.{zone}", mail.dkim[1]),
        "mail-dns-dmarc": (f"_dmarc.{zone}", f'"{dmarc}"'),
    }
    return {
        (DNS_RECORD_TYPE, key): _Expected(
            {
                "zoneId": config.zone_id,
                "name": name,
                "type": MAIL_RECORD_TYPES[key],
                "ttl": 1,
                "proxied": False,
                "content": content,
            }
        )
        for key, (name, content) in records.items()
    }


def _normalized(value: object) -> Any:
    """Return the value with every mapping key in camelCase and nulls dropped.

    Pulumi prints preview inputs in camelCase at every level, but this guard
    cannot prove from a live run that nested keys of the provider's object
    inputs (``githubOrganization.identityProviderId``) are never snake_case, so
    both spellings compare equal rather than guess. ``_key_collisions`` refuses
    two raw keys that normalise to the same name.
    """
    if isinstance(value, Mapping):
        return {
            _camel(str(key)): _normalized(item)
            for key, item in value.items()
            if item is not None
        }
    if isinstance(value, list):
        return [_normalized(item) for item in value]
    return value


def _key_collisions(value: object) -> list[str]:
    """Return the normalised names that two raw keys of one mapping share."""
    if isinstance(value, list):
        return [name for item in value for name in _key_collisions(item)]
    if not isinstance(value, Mapping):
        return []
    names = [_camel(str(key)) for key in value]
    found = sorted({name for name in names if names.count(name) > 1})
    for item in value.values():
        found.extend(_key_collisions(item))
    return found


def _zt_inputs(step: Mapping[str, Any]) -> Any:
    """Return the raw inputs without the top-level bridge metadata keys.

    The new state's inputs are used; only a ``same`` step may fall back to the
    old state's (it may record them only there). None when none is available.
    """
    keys = ("newState", "oldState") if step.get("op") == "same" else ("newState",)
    for key in keys:
        state = step.get(key)
        inputs = state.get("inputs") if isinstance(state, Mapping) else None
        if isinstance(inputs, Mapping):
            return {k: v for k, v in inputs.items() if k not in ZT_METADATA_KEYS}
    return None


def _zt_mismatch(path: str, actual: object, expected: object) -> str:
    """Return the finding text of one differing value.

    The check runs on the raw preview, so the actual value is never printed
    (it could be a plaintext input); only its type and the expected value, which
    comes from the committed config, are.
    """
    return f"{path} is a {type(actual).__name__}; it must be {expected!r}"


def _zt_diff_mapping(
    path: str, actual: object, expected: dict[str, Any], slots: dict[str, Any]
) -> list[str]:
    """Compare two mappings key by key; extra and missing keys differ."""
    if not isinstance(actual, dict):
        return [_zt_mismatch(path or "inputs", actual, expected)]
    found: list[str] = []
    for key in sorted(set(actual) | set(expected)):
        sub = f"{path}.{key}" if path else key
        if key not in expected:
            found.append(f"{sub} is unexpected; the program does not set it")
        elif key not in actual:
            found.append(f"{sub} is missing; it must be {expected[key]!r}")
        else:
            found.extend(_zt_diff(sub, actual[key], expected[key], slots))
    return found


def _zt_diff_list(
    path: str, actual: object, expected: list[Any], slots: dict[str, Any]
) -> list[str]:
    """Compare two lists item by item; another length differs as a whole."""
    if not (isinstance(actual, list) and len(actual) == len(expected)):
        return [_zt_mismatch(path, actual, expected)]
    return [
        item
        for index, (a, e) in enumerate(zip(actual, expected, strict=True))
        for item in _zt_diff(f"{path}[{index}]", a, e, slots)
    ]


def _zt_diff(
    path: str, actual: object, expected: object, slots: dict[str, Any]
) -> list[str]:
    """Return how the actual value differs from the expected one, exactly.

    A reference slot matches anything and records the actual value. Scalars
    compare by type too, so ``True`` never equals ``1``.
    """
    if isinstance(expected, str) and expected in ZT_SLOTS:
        slots[expected] = actual
        return []
    if isinstance(expected, dict):
        return _zt_diff_mapping(path, actual, expected, slots)
    if isinstance(expected, list):
        return _zt_diff_list(path, actual, expected, slots)
    if actual == expected and type(actual) is type(expected):
        return []
    return [_zt_mismatch(path, actual, expected)]


@dataclass(frozen=True)
class _ZtStep:
    """One Zero Trust step with the expected steps of its preview."""

    urn: str
    op: object
    state: Mapping[str, Any]
    steps: Mapping[tuple[str, str], Mapping[str, Any]]


def _step_output(step: Mapping[str, Any], name: str) -> str | None:
    """Return a string output (or the resource id) of a preview step, else None."""
    for key in ("newState", "oldState"):
        state = step.get(key)
        if not isinstance(state, Mapping):
            continue
        outputs = state.get("outputs")
        nested = outputs.get(name) if isinstance(outputs, Mapping) else None
        for candidate in (state.get("id") if name == "id" else None, nested):
            # The unknown placeholder is never a real value.
            if isinstance(candidate, str) and candidate not in (
                "",
                UNKNOWN_PLACEHOLDER,
            ):
                return candidate
    return None


def _zt_bound(ctx: _ZtStep, prop: str, target: Mapping[str, Any]) -> bool:
    """Return True when the step's dependency info lists the target's URN.

    Pulumi records the resources an input was computed from in the state's
    ``propertyDependencies`` and the union with ``depends_on`` in
    ``dependencies``. The input's own entry is used when present, else the
    resource-wide list. Missing information fails closed.
    """
    by_property = ctx.state.get("propertyDependencies")
    found = by_property.get(prop) if isinstance(by_property, Mapping) else None
    if found is None:
        found = ctx.state.get("dependencies")
    return isinstance(found, list) and step_urn(target) in found


def _zt_ref_findings(ctx: _ZtStep, ref: _Ref, actual: object) -> list[str]:
    """Tie the reference slot to the id of its paired expected resource.

    The unknown placeholder is valid only while the target is created in the
    same preview, the referring step is a create and the step's dependency info
    shows the input (or, failing a per-property entry, the resource) depends on
    the target; otherwise the value must be the real id of a
    target that is ``same``, updated or imported (never read). A missing target
    or id fails closed.
    """
    label, name = ref.prop, ref.target[1]
    step = ctx.steps.get(ref.target)
    if step is None:
        return [f"{ctx.urn} {label} refers to {name}, which is not in this preview"]
    op = step.get("op")
    if op == "create":
        if ctx.op != "create":
            return [f"{ctx.urn} {label} refers to {name}, created in this preview"]
        findings = _ref_equals(
            ctx.urn, label, actual, UNKNOWN_PLACEHOLDER, "the unknown placeholder"
        )
        if not _zt_bound(ctx, label, step):
            findings.append(f"{ctx.urn} {label} shows no dependency on {name}")
        return findings
    value = _step_output(step, ref.output)
    if op not in ZT_ID_OPS or value is None:
        return [f"{ctx.urn} {label} refers to {name}, which has no usable {ref.output}"]
    expected = ref.template.format(value)
    return _ref_equals(ctx.urn, label, actual, expected, f"the {ref.output} of {name}")


def _ref_equals(
    urn: str, label: str, actual: object, expected: object, what: str
) -> list[str]:
    """Return one finding unless the reference equals the expected value.

    Neither the actual value nor the expected id is echoed.
    """
    if actual == expected and type(actual) is type(expected):
        return []
    return [f"{urn} {label} is not {what}"]


def _zt_content_findings(
    step: Mapping[str, Any],
    expected: _Expected,
    index: Mapping[tuple[str, str], Mapping[str, Any]],
) -> list[str]:
    """Compare a create, update, import or same step exactly with its inputs."""
    urn = step_urn(step)
    state = step_state(step)
    raw = _zt_inputs(step)
    if raw is None:
        return [f"{urn} records no inputs; it cannot be compared and is refused"]
    findings = [
        f"{urn} inputs have colliding keys {name!r}" for name in _key_collisions(raw)
    ]
    slots: dict[str, Any] = {}
    findings.extend(
        f"{urn} {item}"
        for item in _zt_diff("", _normalized(raw), expected.inputs, slots)
    )
    ctx = _ZtStep(urn, step.get("op"), state, index)
    for ref in expected.refs:
        findings.extend(_zt_ref_findings(ctx, ref, slots.get(ref.slot)))
    return findings


def _zt_urn_findings(urn: str, type_token: str, config: StackConfig) -> list[str]:
    """Require a top-level resource of this project and of this stack's names."""
    parts = urn.split("::")
    segments = ZT_STACK_SEGMENTS.get(config.stack, frozenset({config.stack}))
    allowed = {f"urn:pulumi:{item}" for item in segments}
    if (
        len(parts) == 4
        and parts[0] in allowed
        and parts[1:3] == [ZT_PROJECT, type_token]
    ):
        return []
    return [
        f"{urn} is not a top-level {type_token} resource of project {ZT_PROJECT} "
        f"in stack {sorted(segments)}"
    ]


def _zt_identity_findings(
    step: Mapping[str, Any],
    key: tuple[str, str],
    config: StackConfig,
    counts: Mapping[tuple[str, str], int],
) -> list[str]:
    """Return the findings that do not depend on the step's inputs."""
    urn, state, op = step_urn(step), step_state(step), step.get("op")
    findings = _zt_urn_findings(urn, key[0], config)
    if op not in ZT_STEP_OPS:
        findings.append(
            f"{urn} plans {op}; only create, update, import or same are allowed"
        )
    if state.get("external") is True or _old_external(step):
        findings.append(f"{urn} is an external (read) resource; it is refused")
    if counts[key] > 1:
        findings.append(f"{urn} is declared {counts[key]} times in this preview")
    return findings


def _old_external(step: Mapping[str, Any]) -> bool:
    """Return True when the old state of a step is an external resource."""
    old = step.get("oldState")
    return isinstance(old, Mapping) and old.get("external") is True


def _zt_step_findings(
    step: Mapping[str, Any],
    config: StackConfig,
    expected: Mapping[tuple[str, str], _Expected],
    counts: Mapping[tuple[str, str], int],
    index: Mapping[tuple[str, str], Mapping[str, Any]],
) -> list[str]:
    """Return the findings of one Zero Trust step."""
    op = step.get("op")
    if op in DESTRUCTIVE_OPS:
        return []
    key = (str(step_state(step).get("type")), resource_name(step_urn(step)))
    findings = _zt_identity_findings(step, key, config, counts)
    if key not in expected:
        findings.append(
            f"{step_urn(step)} {ZT_NOT_DECLARED.format(stack=config.stack)}"
        )
    elif op in ZT_STEP_OPS:
        findings.extend(_zt_content_findings(step, expected[key], index))
    return findings


def check_zero_trust(document: object, config: StackConfig) -> GuardResult:
    """Require every Zero Trust step to be exactly what the committed config declares.

    ``zero_trust_expected`` is the complete set of resources (type, top-level
    name, canonical inputs) the stack may declare. Every Zero Trust-typed step
    must be one of them, be a top-level resource of this project and this
    stack's names, appear once, and not be a read or external resource. Each
    create, update or import must carry exactly the expected inputs after one
    canonical normalisation (camelCase keys, nulls dropped, top-level
    ``__defaults``/``__meta`` dropped); an extra, missing or colliding key is a
    finding, so an inline rule, destination, origin request or secret cannot
    pass. ``same`` steps are compared like the rest (inputs from the new state,
    else the old state; none is refused), which catches an earlier out-of-band
    change or bad apply on the next preview; their references must be literal
    ids. The reference slots (tunnel id of a config, policy id of an
    application, tunnel id in DNS content, and the audience tag of the status
    page application in its ingress rule) must be the real value of the paired
    expected resource, or the unknown placeholder only on a create while that
    resource is created in the same preview and the step's dependency info
    names it. Limit: a placeholder on create proves only that the value depends
    on the target, not that the applied value is the target's id; a crafted
    computed value (``tunnel.id.apply(lambda _: "<other id>")``) is caught by
    review of the program diff on first-enable and add-node applies, and by the
    next preview, which compares the ``same`` step with literal ids.
    Destructive steps are refused by ``check_preview``. The mail records of
    ``mail_expected`` (issue 774) are part of the same exact set. The record of the
    uptime page holds the committed id of the tunnel of the test stack; the preview of
    that stack compares the id with the real tunnel, and ``check_nodes`` compares both
    files.
    """
    expected = {**zero_trust_expected(config), **mail_expected(config)}
    steps = [
        step
        for step in preview_steps(document)
        if step_state(step).get("type") in ZERO_TRUST_TYPES
    ]
    keys = [(str(step_state(s).get("type")), resource_name(step_urn(s))) for s in steps]
    counts = {key: keys.count(key) for key in keys}
    index: dict[tuple[str, str], Mapping[str, Any]] = {}
    for step, key in zip(steps, keys, strict=True):
        if key in expected and step.get("op") in ZT_STEP_OPS:
            index.setdefault(key, step)
    findings: list[str] = []
    for step in steps:
        findings.extend(_zt_step_findings(step, config, expected, counts, index))
    findings.extend(_zt_uptime_findings(config, expected, index))
    return GuardResult("zero-trust", tuple(findings))


def check_r2_account(document: object, config: StackConfig) -> GuardResult:
    """Require the committed Cloudflare account on every R2 step.

    Bucket names are unique only within an account, so a step that names another
    account would manage a foreign bucket, or a second set of our own. ``same``
    steps are compared too, which finds an earlier bad apply. Destructive steps
    are refused by ``check_preview``. The actual value is not echoed.
    """
    findings: list[str] = []
    for step in preview_steps(document):
        if step_state(step).get("type") not in R2_TYPES:
            continue
        if step.get("op") in DESTRUCTIVE_OPS or step.get("op") == "read":
            continue
        inputs = _zt_inputs(step) or {}
        accounts = [inputs[key] for key in inputs if _camel(str(key)) == "accountId"]
        if not _is_committed(config.account_id) or accounts != [config.account_id]:
            findings.append(
                f"{step_urn(step)} accountId is not the committed "
                f"{ACCOUNT_ID_KEY} of stack {config.stack}"
            )
    return GuardResult("r2-account", tuple(findings))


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
    pin.add_argument("--requirements", type=Path)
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
    """Check the pin against the record, and the Python pins when given."""
    results = [check_pin(_read_text(args.pulumi_yaml), _read_text(args.record))]
    if args.requirements is not None:
        results.append(check_requirements(_read_text(args.requirements)))
    return results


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
        check_r2_account(document, config),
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
