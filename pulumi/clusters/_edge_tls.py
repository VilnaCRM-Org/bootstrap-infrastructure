"""Cloudflare edge TLS and managed WAF of a clusters stack (issue 691, S36.9).

Gated by the committed non-secret stack config object ``edgeTls`` (see
``Pulumi.main.yaml``). The zone id and name come from the ``zeroTrust`` object,
the one source of truth for the zone. The caller passes the explicit
``cloudflare.Provider`` of the stack, so no API token enters Pulumi state.

* ``enabled`` not true (the default): nothing is declared.
* ``enabled`` true with a missing or ``REPLACE_WITH_`` ``zeroTrust.zoneId``:
  nothing is declared and a warning is logged.
* everything set: three zone settings (Always Use HTTPS on, minimum TLS 1.2,
  TLS 1.3 on) and one zone ruleset that executes the Cloudflare Free Managed
  Ruleset on all requests of the zone, as Cloudflare does by default.

Every resource is protected and retained on delete, so removing it from the
program never reverts the live setting. HSTS and HTTP/2 are deliberately not
managed here (see ``docs/cloudflare-edge-tls.md``).

API names checked against ``pulumi-cloudflare==6.15.0`` on 2026-12-21
(installed in a scratch venv; nothing has run against Cloudflare):

* ``ZoneSetting(zone_id, setting_id, value)``.
* ``Ruleset(zone_id, kind="zone", phase, name, description, rules=[{"action",
  "action_parameters": {"id"}, "expression", "description", "enabled"}])``.
"""

from __future__ import annotations

from typing import Any

import pulumi_cloudflare as cloudflare

import pulumi

PLACEHOLDER_PREFIX = "REPLACE_WITH_"
FREE_MANAGED_RULESET_ID = "77454fe2d30c4220b5701f6fdfb893ba"
WAF_PHASE = "http_request_firewall_managed"
# All requests of the zone. A free zone already runs the ruleset on every host, so a
# list of hosts here would take the protection away from the others.
WAF_EXPRESSION = "true"
# (resource name, zone setting id, value); the pre-apply guard allows only these.
ZONE_SETTINGS = (
    ("edge-always-use-https", "always_use_https", "on"),
    ("edge-min-tls-version", "min_tls_version", "1.2"),
    ("edge-tls-1-3", "tls_1_3", "on"),
    # 0 is "respect existing headers". The default of 4 hours overrides a shorter
    # Cache-Control of the origin, so browsers kept an old /sw.js (issue 384).
    ("edge-browser-cache-ttl", "browser_cache_ttl", 0),
)


def _is_set(value: Any) -> bool:
    """Return True when the value is present and not a ``REPLACE_WITH_`` value."""
    return bool(value) and not str(value).startswith(PLACEHOLDER_PREFIX)


def _protected(provider: Any) -> Any:
    """Return protected, retained resource options on the explicit provider.

    The pre-apply guard requires ``protect`` and ``retainOnDelete`` on every
    Cloudflare create or update step.
    """
    return pulumi.ResourceOptions(
        provider=provider, protect=True, retain_on_delete=True
    )


def _waf(stack: str, zone_id: str, provider: Any) -> None:
    """Declare the zone ruleset that runs the Free Managed Ruleset."""
    cloudflare.Ruleset(
        "edge-waf-managed",
        zone_id=zone_id,
        kind="zone",
        phase=WAF_PHASE,
        name=f"{stack} free managed WAF",
        description="Cloudflare Free Managed Ruleset on all requests of the zone",
        rules=[
            {
                "action": "execute",
                "action_parameters": {"id": FREE_MANAGED_RULESET_ID},
                "expression": WAF_EXPRESSION,
                "description": "Cloudflare Free Managed Ruleset on all requests",
                "enabled": True,
            }
        ],
        opts=_protected(provider),
    )


def declare(
    provider: Any,
    stack: str,
    settings_edge: dict[str, Any] | None,
    zero_trust: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Declare the edge TLS resources; return the export dict, or None if off."""
    if not settings_edge or settings_edge.get("enabled") is not True:
        return None
    zone = zero_trust or {}
    zone_id = zone.get("zoneId")
    zone_name = zone.get("zoneName")
    if not (_is_set(zone_id) and _is_set(zone_name)):
        pulumi.log.warn(
            "edgeTls is enabled but zeroTrust.zoneId or zoneName is missing or "
            "still a REPLACE_WITH_ placeholder; no zone setting or WAF ruleset "
            "is declared"
        )
        return None
    for name, setting_id, value in ZONE_SETTINGS:
        cloudflare.ZoneSetting(
            name,
            zone_id=zone_id,
            setting_id=setting_id,
            value=value,
            opts=_protected(provider),
        )
    _waf(stack, zone_id, provider)
    return {
        "zoneId": zone_id,
        "settings": {setting_id: value for _, setting_id, value in ZONE_SETTINGS},
        "wafExpression": WAF_EXPRESSION,
    }
