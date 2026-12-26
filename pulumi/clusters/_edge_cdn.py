"""Cloudflare cache request rules of the frontends (issue 694, S36.12).

One zone ruleset in the phase ``http_request_cache_settings`` with two rules:

1. The hashed files of the website and the CRM are cached for as long as their own
   ``Cache-Control`` says. While Cloudflare fetches a newer copy it serves the old one.
2. The API and flag hosts are never cached, whatever their paths look like.

Gated by the committed non-secret stack config object ``edgeCdn``, which no stack sets
yet. The zone id and name come from ``zeroTrust``.

* object unset or ``mode: none``: nothing is declared.
* ``mode: cloudflare``: the ruleset is declared and its rules are enabled only while
  ``enabled`` is true. It is protected, so ``enabled: false`` is the way back.
* a missing or ``REPLACE_WITH_`` zone id or name: nothing is declared and a warning is
  logged.

HTML has no rule: the shortest edge time of the Free plan is 2 hours, longer than a
canary. Brotli and IPv6 have no resource: Cloudflare turns both on for a Free zone. The
rules have not run against Cloudflare (docs/edge-and-logs.md).
"""

from __future__ import annotations

from typing import Any

import pulumi_cloudflare as cloudflare

import pulumi

PLACEHOLDER_PREFIX = "REPLACE_WITH_"
CDN_PHASE = "http_request_cache_settings"
MODES = ("none", "cloudflare")
STATIC_PATH = "/_next/static/"
APP_STATIC_PATH = "/static/"
UNCACHED_LABELS = ("api", "shadow-api", "flags")
STATIC_PARAMETERS = {
    "cache": True,
    "edge_ttl": {"mode": "respect_origin"},
    "browser_ttl": {"mode": "respect_origin"},
    "serve_stale": {"disable_stale_while_updating": False},
}
UNCACHED_PARAMETERS = {"cache": False}


def static_expression(zone_name: str) -> str:
    """Return the expression of the hashed files of the website and the CRM."""
    return (
        f'((http.host in {{"{zone_name}" "www.{zone_name}"}} and '
        f'starts_with(http.request.uri.path, "{STATIC_PATH}")) or '
        f'(http.host eq "app.{zone_name}" and '
        f'starts_with(http.request.uri.path, "{APP_STATIC_PATH}")))'
    )


def uncached_expression(zone_name: str) -> str:
    """Return the expression of the hosts that are never cached."""
    hosts = " ".join(f'"{label}.{zone_name}"' for label in UNCACHED_LABELS)
    return f"(http.host in {{{hosts}}})"


def _is_set(value: Any) -> bool:
    """Return True when the value is present and not a ``REPLACE_WITH_`` value."""
    return bool(value) and not str(value).startswith(PLACEHOLDER_PREFIX)


def _enabled(settings: Any) -> bool | None:
    """Return the switch in mode ``cloudflare`` and None in mode ``none``."""
    if (
        not isinstance(settings, dict)
        or set(settings) != {"mode", "enabled"}
        or settings["mode"] not in MODES
        or not isinstance(settings["enabled"], bool)
    ):
        raise ValueError(f"edgeCdn must hold mode ({MODES}) and the boolean enabled")
    return settings["enabled"] if settings["mode"] == "cloudflare" else None


def declare(
    provider: Any, stack: str, settings: Any, zero_trust: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Declare the cache ruleset; return the export dict, or None."""
    enabled = None if settings is None else _enabled(settings)
    if enabled is None:
        return None
    zone = zero_trust or {}
    zone_id, zone_name = zone.get("zoneId"), zone.get("zoneName")
    if not (_is_set(zone_id) and _is_set(zone_name)):
        pulumi.log.warn(
            "edgeCdn is cloudflare but zeroTrust.zoneId or zoneName is missing or "
            "still a REPLACE_WITH_ placeholder; no cache rule is declared"
        )
        return None
    rules = [
        {
            "action": "set_cache_settings",
            "action_parameters": parameters,
            "expression": expression,
            "description": description,
            "enabled": enabled,
        }
        for parameters, expression, description in (
            (STATIC_PARAMETERS, static_expression(zone_name), "Hashed files"),
            (UNCACHED_PARAMETERS, uncached_expression(zone_name), "Never cached"),
        )
    ]
    cloudflare.Ruleset(
        "edge-cdn-cache",
        zone_id=zone_id,
        kind="zone",
        phase=CDN_PHASE,
        name=f"{stack} edge cache",
        description="Cache of the frontends (docs/edge-and-logs.md)",
        rules=rules,
        opts=pulumi.ResourceOptions(
            provider=provider, protect=True, retain_on_delete=True
        ),
    )
    return {"zoneId": zone_id, "enabled": enabled}
