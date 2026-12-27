"""Cloudflare rate limit, country block and probe block (issues 689 and 690).

Up to two zone rulesets, on the rules that the Free plan already includes:

* phase ``http_request_firewall_custom``: rule 1 blocks the countries of
  ``BLOCKED_COUNTRIES``, rule 2 blocks scanner paths and plain injection probes in
  the query string. Cloudflare answers 403.
* phase ``http_ratelimit``: one rule, ``RATE_LIMIT_REQUESTS`` requests in 10 seconds
  per client address. Cloudflare answers 429 for 10 seconds.

Gated by the committed non-secret stack config object ``edgeProtection``. Both stacks
set it with the country block only. The zone id comes from ``zeroTrust``.

* object unset: nothing is declared.
* object set: it must hold the booleans ``countryBlock`` and ``probeBlock``, and it may
  hold ``rateLimit``. The first ruleset is declared, and the second only if
  ``rateLimit`` is there: a zone takes one ruleset per phase, and vilnacrm.com has one
  in ``http_ratelimit`` that is not ours. Each rule is enabled only if its switch is
  true. The rulesets are protected, so ``false`` is the way back, not the removal of
  a key.
* object set with a missing or ``REPLACE_WITH_`` zone id: nothing is declared and a
  warning is logged.

The Free plan has one rate limit rule with a period and a timeout of 10 seconds, and
its expression may use only the path. So 10000 requests in 5 minutes become 333 in 10
seconds. The rules have not run against Cloudflare (docs/edge-and-logs.md).
"""

from __future__ import annotations

from typing import Any

import pulumi_cloudflare as cloudflare

import pulumi

PLACEHOLDER_PREFIX = "REPLACE_WITH_"
CUSTOM_PHASE = "http_request_firewall_custom"
RATE_PHASE = "http_ratelimit"
SWITCHES = ("countryBlock", "probeBlock")
OPTIONAL_SWITCH = "rateLimit"
BLOCKED_COUNTRIES = ("RU",)
# No own host has these paths. Compared in lower case.
PROBE_PATHS = ("/.env", "/.git/", "/wp-login.php", "/wp-admin/", "/xmlrpc.php")
# Compared with the decoded query string in lower case. The body is never read, so a
# sign-in form cannot match.
PROBE_QUERIES = (
    "union select",
    "union all select",
    "' or '1'='1",
    "<script",
    "../../",
    "/etc/passwd",
)
RATE_LIMIT = {
    "characteristics": ["ip.src", "cf.colo.id"],
    "period": 10,
    "requests_per_period": 333,
    "mitigation_timeout": 10,
}
RATE_EXPRESSION = 'starts_with(http.request.uri.path, "/")'


def country_expression() -> str:
    """Return the expression that matches the blocked countries."""
    countries = " ".join(f'"{item}"' for item in BLOCKED_COUNTRIES)
    return f"(ip.src.country in {{{countries}}})"


def probe_expression() -> str:
    """Return the expression that matches scanner paths and injection probes."""
    paths = [
        f'starts_with(lower(http.request.uri.path), "{item}")' for item in PROBE_PATHS
    ]
    queries = [
        f'lower(url_decode(http.request.uri.query)) contains "{item}"'
        for item in PROBE_QUERIES
    ]
    return f"({' or '.join([*paths, *queries])})"


def _is_set(value: Any) -> bool:
    """Return True when the value is present and not a ``REPLACE_WITH_`` value."""
    return bool(value) and not str(value).startswith(PLACEHOLDER_PREFIX)


def _switches(settings: Any) -> dict[str, bool]:
    """Return the switches; refuse a missing, unknown or non-boolean one."""
    if (
        not isinstance(settings, dict)
        or set(settings) - {OPTIONAL_SWITCH} != set(SWITCHES)
        or not all(isinstance(value, bool) for value in settings.values())
    ):
        raise ValueError(
            f"edgeProtection must hold the booleans {SWITCHES} and may hold "
            f"{OPTIONAL_SWITCH}, nothing else"
        )
    return settings


def _block(expression: str, description: str, enabled: bool) -> dict[str, Any]:
    """Return one block rule."""
    return {
        "action": "block",
        "expression": expression,
        "description": description,
        "enabled": enabled,
    }


def declare(
    provider: Any, stack: str, settings: Any, zero_trust: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Declare the rulesets; return the export dict, or None."""
    if settings is None:
        return None
    switches = _switches(settings)
    zone_id = (zero_trust or {}).get("zoneId")
    if not _is_set(zone_id):
        pulumi.log.warn(
            "edgeProtection is set but zeroTrust.zoneId is missing or still a "
            "REPLACE_WITH_ placeholder; no protection rule is declared"
        )
        return None
    rulesets = {
        "edge-protection-custom": (
            CUSTOM_PHASE,
            "blocks",
            [
                _block(
                    country_expression(), "Blocked countries", switches["countryBlock"]
                ),
                _block(
                    probe_expression(), "Scanners and probes", switches["probeBlock"]
                ),
            ],
        ),
    }
    if OPTIONAL_SWITCH in switches:
        rate = _block(
            RATE_EXPRESSION, "Requests per client address", switches[OPTIONAL_SWITCH]
        )
        rulesets["edge-protection-rate"] = (
            RATE_PHASE,
            "rate limit",
            [{**rate, "ratelimit": RATE_LIMIT}],
        )
    for name, (phase, title, rules) in rulesets.items():
        cloudflare.Ruleset(
            name,
            zone_id=zone_id,
            kind="zone",
            phase=phase,
            name=f"{stack} edge {title}",
            description="Edge protection of the zone (docs/edge-and-logs.md)",
            rules=rules,
            opts=pulumi.ResourceOptions(
                provider=provider, protect=True, retain_on_delete=True
            ),
        )
    return {"zoneId": zone_id, **switches}
