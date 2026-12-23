"""Cloudflare cache response rule for static 404s of a clusters stack (issue 694).

static-web-server sends ``Cache-Control: public, max-age=31536000, immutable``
for every answer under ``/_next/static/``, 404s included. During a rollout
Cloudflare could cache such a 404 for a year and break the site. One zone
ruleset in the ``http_response_cache_settings`` phase fixes that: for the apex
and ``www`` hosts, paths under ``/_next/static/`` and response codes of 400 or
more, ``set_cache_control`` sets ``no-store`` and removes ``public``,
``immutable`` and ``max-age``.

Gated by the committed non-secret stack config object ``edgeCache`` (see
``Pulumi.main.yaml``); the zone id and name come from ``zeroTrust``. The
caller passes the explicit ``cloudflare.Provider``, so no token enters state.

Optional second rule for the CRM single-page app: ``app: true`` in the same
object (only the literal ``true``, and only while ``enabled`` is true) adds a
rule for ``app.<zone>`` and paths under ``/static/`` (where rsbuild puts the
hashed files of the CRM), same action. A phase has one ruleset per zone, so it
is a second rule of the same ruleset. Without ``app`` nothing changes.

* ``enabled`` not true (the default): nothing is declared.
* ``enabled`` true with a missing or ``REPLACE_WITH_`` zone id or name:
  nothing is declared and a warning is logged.
* everything set: one zone ruleset with one rule (two with ``app``), protected
  and retained.

API names checked against ``pulumi-cloudflare==6.15.0`` (wheel sha256
4b6bf8a8..., 2026-12-22; nothing has run against Cloudflare):
``Ruleset(zone_id, kind="zone", phase, name, description, rules=[{"action":
"set_cache_control", "action_parameters": {"no_store": {"operation": "set"},
"public"|"immutable"|"max_age": {"operation": "remove"}}, "expression",
"description", "enabled"}])``. ``phase`` is a free string and ``action``
lists ``set_cache_control`` in the 6.15.0 schema.
"""

from __future__ import annotations

from typing import Any

import pulumi_cloudflare as cloudflare

import pulumi

PLACEHOLDER_PREFIX = "REPLACE_WITH_"
CACHE_PHASE = "http_response_cache_settings"
STATIC_PATH = "/_next/static/"
APP_STATIC_PATH = "/static/"
ERROR_CODE = 400
# The directives the rule changes; the pre-apply guard mirrors this exactly.
ACTION_PARAMETERS = {
    "no_store": {"operation": "set"},
    "public": {"operation": "remove"},
    "immutable": {"operation": "remove"},
    "max_age": {"operation": "remove"},
}


def _is_set(value: Any) -> bool:
    """Return True when the value is present and not a ``REPLACE_WITH_`` value."""
    return bool(value) and not str(value).startswith(PLACEHOLDER_PREFIX)


def expression(zone_name: str) -> str:
    """Return the rule expression for the apex and ``www`` of the zone."""
    return (
        f'(http.host in {{"{zone_name}" "www.{zone_name}"}} and '
        f'starts_with(http.request.uri.path, "{STATIC_PATH}") and '
        f"http.response.code ge {ERROR_CODE})"
    )


def app_expression(zone_name: str) -> str:
    """Return the rule expression for the CRM app host of the zone."""
    return (
        f'(http.host eq "app.{zone_name}" and '
        f'starts_with(http.request.uri.path, "{APP_STATIC_PATH}") and '
        f"http.response.code ge {ERROR_CODE})"
    )


def _app_enabled(settings: dict[str, Any]) -> bool:
    """Return True only for the literal ``app: true`` of an enabled object."""
    return settings.get("app") is True


def declare(
    provider: Any,
    stack: str,
    settings: dict[str, Any] | None,
    zero_trust: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Declare the cache response ruleset; return the export dict, or None."""
    if not settings or settings.get("enabled") is not True:
        return None
    zone = zero_trust or {}
    zone_id = zone.get("zoneId")
    zone_name = zone.get("zoneName")
    if not (_is_set(zone_id) and _is_set(zone_name)):
        pulumi.log.warn(
            "edgeCache is enabled but zeroTrust.zoneId or zoneName is missing or "
            "still a REPLACE_WITH_ placeholder; no cache response rule is declared"
        )
        return None
    rules = [
        {
            "action": "set_cache_control",
            "action_parameters": ACTION_PARAMETERS,
            "expression": expression(zone_name),
            "description": "Static errors are never cached (immutable 404)",
            "enabled": True,
        }
    ]
    hosts = [zone_name, f"www.{zone_name}"]
    if _app_enabled(settings):
        rules.append(
            {
                "action": "set_cache_control",
                "action_parameters": ACTION_PARAMETERS,
                "expression": app_expression(zone_name),
                "description": "CRM app static errors are never cached",
                "enabled": True,
            }
        )
        hosts.append(f"app.{zone_name}")
    cloudflare.Ruleset(
        "edge-cache-static-no-store",
        zone_id=zone_id,
        kind="zone",
        phase=CACHE_PHASE,
        name=f"{stack} static error no-store",
        description="No-store for 4xx and 5xx answers under /_next/static/",
        rules=rules,
        opts=pulumi.ResourceOptions(
            provider=provider, protect=True, retain_on_delete=True
        ),
    )
    return {"zoneId": zone_id, "hosts": hosts}
