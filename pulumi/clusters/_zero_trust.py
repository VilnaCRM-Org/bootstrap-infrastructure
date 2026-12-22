"""Cloudflare Tunnel and Access resources of a clusters stack (issue 751, S38.3).

Gated by the committed non-secret stack config object ``zeroTrust`` (see
``Pulumi.main.yaml``). The caller passes the explicit ``cloudflare.Provider`` of
the stack, so no API token enters Pulumi state.

* ``enabled`` false (the default): nothing is declared.
* ``enabled`` true with a ``REPLACE_WITH_`` ``zoneId``,
  ``accessIdentityProviderId`` or ``accessGithubTeam``: only the tunnels and
  their configs, plus a warning; no Access policy, application or DNS record.
* everything set: tunnels, tunnel configs, one reusable Access policy, one
  Access application per admin hostname and one proxied CNAME per hostname.
* ``statusPage.enabled`` true as well (issue 384, only the rehearsal stack): one more
  Access application and CNAME for ``status.<zone>``, and its ingress tunnel rule.

Tunnels are remotely managed (``config_src = "cloudflare"``). ``tunnel_secret``
is never set; Cloudflare generates it and the reinstall helper fetches the
connector token at reinstall time. Every resource is protected and none uses
``delete_before_replace``. A hostname never resolves before its Access
application exists (the record ``depends_on`` the application, which
``depends_on`` the policy). Hostnames are first-level names of the zone.

API names checked against ``pulumi-cloudflare==6.15.0`` on 2026-12-21
(installed in a scratch venv; nothing has run against Cloudflare):

* ``ZeroTrustTunnelCloudflared(account_id, name, config_src)``; ``tunnel_secret``
  exists and is deliberately unused.
* ``ZeroTrustTunnelCloudflaredConfig(account_id, tunnel_id,
  config={"ingresses": [{"hostname", "service"}, ...]})``.
* ``ZeroTrustAccessPolicy(account_id, name, decision,
  includes=[{"github_organization": {"name", "team", "identity_provider_id"}}])``.
* ``ZeroTrustAccessApplication(account_id, name, domain, type="self_hosted",
  allowed_idps, auto_redirect_to_identity, app_launcher_visible,
  session_duration, policies=[{"id", "precedence"}])``.
* ``DnsRecord(zone_id, name, type, ttl, proxied, content)``. ``Record`` is
  deprecated in 6.15.0 in favour of ``DnsRecord``, so ``DnsRecord`` is used.
"""

from __future__ import annotations

from typing import Any

import pulumi_cloudflare as cloudflare

import pulumi

PLACEHOLDER_PREFIX = "REPLACE_WITH_"
GITHUB_ORGANIZATION = "VilnaCRM-Org"
API_SERVICE = "tcp://127.0.0.1:6443"
CATCH_ALL = {"service": "http_status:404"}
SESSION_DURATION = "8h"
TUNNEL_DOMAIN = "cfargotunnel.com"
# Public hosts (issue 416): fixed list, not configurable. Keys double as the
# ``hosts`` entries and the ``zt-dns-public-<key>`` resource names.
PUBLIC_LABELS = {"apex": None, "www": "www", "app": "app", "flags": "flags"}
PUBLIC_SETTING_KEYS = frozenset({"enabled", "serve", "hosts", "edgeService"})
EDGE_SERVICES = frozenset(
    {
        "http://traefik.edge.svc.cluster.local:80",
    }
)
# The status page of the test cluster (issue 384). Fixed host and origin; it goes past
# Traefik, so it also answers while the edge is broken. It shows logs, so the stack of
# the prod cluster refuses it.
STATUS_KEY = "status-page"
STATUS_LABEL = "status"
STATUS_SERVICE = "http://status-page.status-page.svc.cluster.local:80"
STATUS_REFUSED_STACK = "main"
# OFREP bulk and single-flag evaluation; the first key character excludes
# ``.`` and ``..`` segments.
OFREP_PATH = r"^/ofrep/v1/evaluate/flags(/[A-Za-z0-9][A-Za-z0-9._-]*)?$"


def _is_set(value: Any) -> bool:
    """Return True when the value is present and not a ``REPLACE_WITH_`` value."""
    return bool(value) and not str(value).startswith(PLACEHOLDER_PREFIX)


def _protected(provider: Any, **extra: Any) -> Any:
    """Return protected, retained resource options on the explicit provider.

    The pre-apply guard requires ``protect`` and ``retainOnDelete`` on every
    Cloudflare create or update step.
    """
    return pulumi.ResourceOptions(
        provider=provider, protect=True, retain_on_delete=True, **extra
    )


def _tunnel(
    key: str, name: str, account_id: str, ingresses: list[dict[str, str]], provider: Any
) -> Any:
    """Declare one remotely managed tunnel and its ingress configuration."""
    tunnel = cloudflare.ZeroTrustTunnelCloudflared(
        f"zt-tunnel-{key}",
        account_id=account_id,
        name=name,
        config_src="cloudflare",
        opts=_protected(provider),
    )
    cloudflare.ZeroTrustTunnelCloudflaredConfig(
        f"zt-config-{key}",
        account_id=account_id,
        tunnel_id=tunnel.id,
        config={"ingresses": ingresses},
        opts=_protected(provider, depends_on=[tunnel]),
    )
    return tunnel


def _access(
    stack: str, account_id: str, settings: dict[str, Any], provider: Any
) -> Any:
    """Declare the reusable allow policy of the stack."""
    return cloudflare.ZeroTrustAccessPolicy(
        "zt-policy-admins",
        account_id=account_id,
        name=f"{stack}-admins",
        decision="allow",
        includes=[
            {
                "github_organization": {
                    "name": GITHUB_ORGANIZATION,
                    "team": settings["accessGithubTeam"],
                    "identity_provider_id": settings["accessIdentityProviderId"],
                }
            }
        ],
        opts=_protected(provider),
    )


def _admin_hostname(
    node: str,
    tunnel: Any,
    policy: Any,
    account_id: str,
    settings: dict[str, Any],
    provider: Any,
    host: str = "",
) -> None:
    """Declare the Access application, then the DNS record of one hostname."""
    hostname = host or _hostname(node, settings)
    app = cloudflare.ZeroTrustAccessApplication(
        f"zt-app-{node}",
        account_id=account_id,
        name=hostname,
        domain=hostname,
        type="self_hosted",
        allowed_idps=[settings["accessIdentityProviderId"]],
        auto_redirect_to_identity=True,
        app_launcher_visible=False,
        session_duration=SESSION_DURATION,
        policies=[{"id": policy.id, "precedence": 1}],
        opts=_protected(provider, depends_on=[policy]),
    )
    cloudflare.DnsRecord(
        f"zt-dns-{node}",
        zone_id=settings["zoneId"],
        name=hostname,
        type="CNAME",
        ttl=1,
        proxied=True,
        content=pulumi.Output.format("{0}." + TUNNEL_DOMAIN, tunnel.id),
        opts=_protected(provider, depends_on=[app]),
    )


def _hostname(node: str, settings: dict[str, Any]) -> str:
    """Return the first-level admin hostname of a node."""
    return f"kube-{node}.{settings['zoneName']}"


def _status_host(settings: dict[str, Any]) -> str:
    """Return the first-level hostname of the status page."""
    return f"{STATUS_LABEL}.{settings['zoneName']}"


def _access_ready(settings: dict[str, Any]) -> bool:
    """Return True when every value that Access and DNS need is committed."""
    return all(
        _is_set(settings.get(key))
        for key in ("zoneId", "accessIdentityProviderId", "accessGithubTeam")
    )


def _status_enabled(settings: dict[str, Any], stack: str) -> bool:
    """Return whether the status page is declared; refuse it for the prod stack.

    Without Access it stays off as a whole, so its route never exists alone.
    """
    raw = settings.get("statusPage")
    if raw is None:
        return False
    if not isinstance(raw, dict) or set(raw) != {"enabled"}:
        raise ValueError("zeroTrust.statusPage must be an object with only enabled")
    if raw["enabled"] is not True:
        return False
    if stack == STATUS_REFUSED_STACK:
        raise ValueError("zeroTrust.statusPage is only for the test cluster")
    return _access_ready(settings)


def _public_object(settings: dict[str, Any]) -> dict[str, Any] | None:
    """Return the ``publicHosts`` object after the type checks, None if unset."""
    raw = settings.get("publicHosts")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("zeroTrust.publicHosts must be an object")
    unknown = sorted(str(key) for key in set(raw) - PUBLIC_SETTING_KEYS)
    if unknown:
        raise ValueError(
            f"zeroTrust.publicHosts has unknown keys {unknown}; "
            f"allowed: {sorted(PUBLIC_SETTING_KEYS)}"
        )
    return raw


def _public_settings(settings: dict[str, Any]) -> dict[str, Any] | None:
    """Return the validated ``publicHosts`` object, or None when it is off."""
    raw = _public_object(settings) or {}
    enabled = raw.get("enabled") is True
    if raw.get("serve") is True and not enabled:
        raise ValueError("zeroTrust.publicHosts.serve requires enabled: true")
    if not enabled:
        return None
    _public_keys(raw)
    if raw.get("serve") is True and raw.get("edgeService") not in EDGE_SERVICES:
        raise ValueError(
            f"zeroTrust.publicHosts.edgeService must be one of {sorted(EDGE_SERVICES)}"
        )
    return raw


def _public_keys(public: dict[str, Any]) -> list[str]:
    """Return the declared public host keys in fixed order.

    ``hosts`` is required when the hosts are enabled: exposing a host is always
    an explicit choice. The M-WEB value is apex, www and app; ``flags`` waits
    for its own story (S9.6).
    """
    chosen = public.get("hosts")
    if (
        not isinstance(chosen, list)
        or not chosen
        or not all(isinstance(item, str) and item in PUBLIC_LABELS for item in chosen)
        or len(set(chosen)) != len(chosen)
    ):
        raise ValueError(
            "zeroTrust.publicHosts.hosts must be a non-empty list of unique "
            f"keys from {sorted(PUBLIC_LABELS)}"
        )
    return [key for key in PUBLIC_LABELS if key in chosen]


def _public_fqdn(key: str, settings: dict[str, Any]) -> str:
    """Return the name of a public host; the apex is the zone name."""
    label = PUBLIC_LABELS[key]
    zone = settings["zoneName"]
    return zone if label is None else f"{label}.{zone}"


def _public_rules(public: dict[str, Any], settings: dict[str, Any]) -> list[Any]:
    """Return the ingress rules of the public hosts, in match order."""
    edge = public["edgeService"]
    keys = _public_keys(public)
    rules: list[dict[str, str]] = [
        {"hostname": _public_fqdn(key, settings), "service": edge}
        for key in keys
        if key != "flags"
    ]
    if "flags" in keys:
        flags = _public_fqdn("flags", settings)
        rules.append({"hostname": flags, "path": OFREP_PATH, "service": edge})
        rules.append({"hostname": flags, **CATCH_ALL})
    return rules


def _ingress_rules(
    settings: dict[str, Any], public: dict[str, Any] | None, status: bool
) -> list[Any]:
    """Return the ingress tunnel rules: public hosts, the status page, then 404."""
    rules: list[dict[str, str]] = []
    if public is not None and public.get("serve") is True:
        rules += _public_rules(public, settings)
    if status:
        rules.append({"hostname": _status_host(settings), "service": STATUS_SERVICE})
    return [*rules, CATCH_ALL]


def _public_records(
    tunnel: Any,
    public: dict[str, Any],
    settings: dict[str, Any],
    provider: Any,
) -> list[str]:
    """Declare one proxied CNAME per public host; return the names."""
    if not _is_set(settings.get("zoneId")):
        pulumi.log.warn(
            "zeroTrust.publicHosts is enabled but zoneId is still a "
            "REPLACE_WITH_ placeholder; no public DNS record is declared"
        )
        return []
    names = []
    for key in _public_keys(public):
        name = _public_fqdn(key, settings)
        cloudflare.DnsRecord(
            f"zt-dns-public-{key}",
            zone_id=settings["zoneId"],
            name=name,
            type="CNAME",
            ttl=1,
            proxied=True,
            content=pulumi.Output.format("{0}." + TUNNEL_DOMAIN, tunnel.id),
            opts=_protected(provider),
        )
        names.append(name)
    return names


def _warn_ignored_public_hosts(settings: dict[str, Any] | None) -> None:
    """Warn when ``publicHosts`` is enabled but zeroTrust itself is off."""
    public = (settings or {}).get("publicHosts")
    if isinstance(public, dict) and public.get("enabled") is True:
        pulumi.log.warn(
            "zeroTrust.publicHosts.enabled is true but zeroTrust.enabled is "
            "not; publicHosts is ignored and nothing is declared"
        )


def declare(
    provider: Any,
    account_id: str,
    stack: str,
    node_names: list[str],
    settings: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[str]] | None:
    """Declare the Zero Trust resources.

    Return the tunnel ids and the declared public host names, or None if off.
    """
    if not settings or settings.get("enabled") is not True:
        _warn_ignored_public_hosts(settings)
        return None
    public = _public_settings(settings)
    status = _status_enabled(settings, stack)
    ingress = _tunnel(
        f"{stack}-ingress",
        f"{stack}-ingress",
        account_id,
        _ingress_rules(settings, public, status),
        provider,
    )
    tunnels = {"ingress": ingress.id}
    hosts = {}
    for node in node_names:
        hosts[node] = _tunnel(
            f"host-{node}",
            f"{stack}-host-{node}",
            account_id,
            [
                {"hostname": _hostname(node, settings), "service": API_SERVICE},
                CATCH_ALL,
            ],
            provider,
        )
        tunnels[f"host-{node}"] = hosts[node].id
    names = (
        _public_records(ingress, public, settings, provider)
        if public is not None
        else []
    )
    if not _access_ready(settings):
        pulumi.log.warn(
            "zeroTrust is enabled but zoneId, accessIdentityProviderId or "
            "accessGithubTeam is still a REPLACE_WITH_ placeholder; no Access "
            "policy, no Access application and no admin (kube-<node>) DNS "
            "record is declared"
        )
        return tunnels, names
    policy = _access(stack, account_id, settings, provider)
    for node, tunnel in hosts.items():
        _admin_hostname(node, tunnel, policy, account_id, settings, provider)
    if status:
        host = _status_host(settings)
        _admin_hostname(
            STATUS_KEY, ingress, policy, account_id, settings, provider, host
        )
    return tunnels, names
