"""Public DNS records of the mail relay (issue 774, S39.14, ADR-50).

A switch in the committed, non-secret stack config object ``mail``. The relay account
and its key are owner steps (``docs/mail-relay.md``); this module holds only values that
anybody can read in public DNS. The zone id and name come from ``zeroTrust``.

* ``enabled`` not true (the default): nothing is declared.
* ``enabled`` true with a missing or ``REPLACE_WITH_`` value: nothing is declared and a
  warning is logged.
* everything set: five records, not proxied, protected and retained: SPF, the code that
  proves the domain to the relay, two DKIM CNAMEs and DMARC.

``scripts/contabo_preapply_guard.py`` (``mail_expected``) holds an independent copy of
the exact records. TXT contents carry their quotes, the form that Cloudflare stores. No
record was ever applied: the preview after the first ``up`` must show no change.
"""

from __future__ import annotations

from typing import Any

import pulumi_cloudflare as cloudflare

import pulumi

PLACEHOLDER_PREFIX = "REPLACE_WITH_"
SPF = "v=spf1 include:spf.brevo.com ~all"
DMARC = "v=DMARC1; p={policy}; rua=mailto:rua@dmarc.brevo.com"


def _is_set(value: Any) -> bool:
    """Return True when the value is present and not a ``REPLACE_WITH_`` value."""
    return bool(value) and not str(value).startswith(PLACEHOLDER_PREFIX)


def _values(settings: dict[str, Any], zone: dict[str, Any]) -> list[Any]:
    """Return every value that the records need; a missing one is None."""
    dkim = settings.get("dkim") or []
    first, second = dkim if len(dkim) == 2 else (None, None)
    return [
        zone.get("zoneId"),
        zone.get("zoneName"),
        settings.get("verification"),
        first,
        second,
    ]


def declare(
    provider: Any, settings: dict[str, Any] | None, zero_trust: dict[str, Any] | None
) -> list[str] | None:
    """Declare the mail records of the zone; return their names, or None."""
    if not settings or settings.get("enabled") is not True:
        return None
    values = _values(settings, zero_trust or {})
    if not all(_is_set(value) for value in values):
        pulumi.log.warn(
            "mail is enabled but zeroTrust.zoneId or zoneName, mail.verification or "
            "one of the two mail.dkim targets is missing or still a REPLACE_WITH_ "
            "placeholder; no mail record is declared"
        )
        return None
    zone_id, zone, code, first, second = values
    dmarc = DMARC.format(policy=settings.get("dmarc"))
    records = {
        "spf": (zone, "TXT", f'"{SPF}"'),
        "verification": (zone, "TXT", f'"{code}"'),
        "dkim-1": (f"brevo1._domainkey.{zone}", "CNAME", first),
        "dkim-2": (f"brevo2._domainkey.{zone}", "CNAME", second),
        "dmarc": (f"_dmarc.{zone}", "TXT", f'"{dmarc}"'),
    }
    for key, (name, kind, content) in records.items():
        cloudflare.DnsRecord(
            f"mail-dns-{key}",
            zone_id=zone_id,
            name=name,
            type=kind,
            ttl=1,
            proxied=False,
            content=content,
            opts=pulumi.ResourceOptions(
                provider=provider, protect=True, retain_on_delete=True
            ),
        )
    return [name for name, _kind, _content in records.values()]
