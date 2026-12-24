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
  With ``statusPage.teamDomain`` the connector also checks the Access login itself:
  the rule carries ``origin_request.access`` with the audience tag that the provider
  returns for the application, so nobody copies the tag by hand.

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
* ``origin_request={"http_host_header": ...}`` of an ingress rule (2026-12-23).
* ``origin_request={"access": {"required", "team_name", "aud_tags"}}`` of an ingress
  rule, and the output ``aud`` of ``ZeroTrustAccessApplication`` (2026-12-23).
* ``DnsRecord(zone_id, name, type, ttl, proxied, content)``. ``Record`` is
  deprecated in 6.15.0 in favour of ``DnsRecord``, so ``DnsRecord`` is used.
"""

from __future__ import annotations

import re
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
# ``api``, ``shadow-api`` and ``flags`` (S3.7, issue 413) have no backend yet, so no
# stack file lists them. ``uptime`` is the public uptime page (issue 475); it goes past
# Traefik to its own Service, and the stack of the prod cluster refuses it.
PUBLIC_LABELS = {
    "apex": None,
    "www": "www",
    "app": "app",
    "api": "api",
    "shadow-api": "shadow-api",
    "flags": "flags",
    "uptime": "uptime",
}
UPTIME_SERVICE = "http://uptime-page.uptime-page.svc.cluster.local:80"
PUBLIC_SETTING_KEYS = frozenset(
    {"enabled", "serve", "hosts", "edgeService", "standInFor", "standInTunnel"}
)
# Loss of the prod site (issue 645, docs/runbooks/site-loss.md). ``standInFor`` makes
# the ingress tunnel of the test cluster answer the prod names too; ``standInTunnel``
# points the public records of the prod zone to that tunnel, by its id. Both are unset
# in normal times, and neither changes a record of another name.
STAND_IN_ZONES = frozenset({"vilnacrm.com"})
STAND_IN_TARGET_STACK = "main"
TUNNEL_ID = r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"
EDGE_SERVICES = frozenset(
    {
        "http://traefik.edge.svc.cluster.local:80",
    }
)
# The status page of the test cluster (issue 384). Fixed host and origin; it goes past
# Traefik, so it also answers while the edge is broken. The stack of the prod cluster
# refuses it.
STATUS_KEY = "status-page"
STATUS_LABEL = "status"
STATUS_SERVICE = "http://status-page.status-page.svc.cluster.local:80"
STATUS_REFUSED_STACK = "main"
STATUS_SETTING_KEYS = frozenset({"enabled", "teamDomain"})
# The public host of the Access login page; its first label is the team name.
TEAM_DOMAIN = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.cloudflareaccess\.com"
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
    key: str, name: str, account_id: str, ingresses: list[dict[str, Any]], provider: Any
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


def _access_app(
    node: str,
    policy: Any,
    account_id: str,
    settings: dict[str, Any],
    provider: Any,
) -> Any:
    """Declare the Access application of one hostname."""
    hostname = _hostname(node, settings)
    return cloudflare.ZeroTrustAccessApplication(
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


def _access_record(
    node: str, tunnel: Any, app: Any, settings: dict[str, Any], provider: Any
) -> None:
    """Declare the DNS record of one hostname, after its Access application."""
    cloudflare.DnsRecord(
        f"zt-dns-{node}",
        zone_id=settings["zoneId"],
        name=_hostname(node, settings),
        type="CNAME",
        ttl=1,
        proxied=True,
        content=pulumi.Output.format("{0}." + TUNNEL_DOMAIN, tunnel.id),
        opts=_protected(provider, depends_on=[app]),
    )


def _hostname(node: str, settings: dict[str, Any]) -> str:
    """Return the first-level hostname of a node, or of the status page."""
    label = STATUS_LABEL if node == STATUS_KEY else f"kube-{node}"
    return f"{label}.{settings['zoneName']}"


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
    if (
        not isinstance(raw, dict)
        or "enabled" not in raw
        or set(raw) - STATUS_SETTING_KEYS
    ):
        raise ValueError(
            "zeroTrust.statusPage must be an object with only enabled and teamDomain"
        )
    domain = raw.get("teamDomain")
    if domain is not None and not (
        isinstance(domain, str) and re.fullmatch(TEAM_DOMAIN, domain)
    ):
        raise ValueError(
            "zeroTrust.statusPage.teamDomain must be <team>.cloudflareaccess.com"
        )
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


def _check_stand_in(raw: dict[str, Any], stack: str) -> None:
    """Refuse a stand-in value of the wrong stack or shape, also while it is off."""
    prod = stack == STAND_IN_TARGET_STACK
    zone, tunnel_id = raw.get("standInFor"), raw.get("standInTunnel")
    if zone is not None and (
        prod or not isinstance(zone, str) or zone not in STAND_IN_ZONES
    ):
        raise ValueError(
            "zeroTrust.publicHosts.standInFor is only for the test cluster and "
            f"must be one of {sorted(STAND_IN_ZONES)}"
        )
    if tunnel_id is not None and not (
        prod and isinstance(tunnel_id, str) and re.fullmatch(TUNNEL_ID, tunnel_id)
    ):
        raise ValueError(
            "zeroTrust.publicHosts.standInTunnel is only for the prod cluster and "
            "must be a tunnel id"
        )


def _public_settings(settings: dict[str, Any], stack: str) -> dict[str, Any] | None:
    """Return the validated ``publicHosts`` object, or None when it is off."""
    raw = _public_object(settings) or {}
    _check_stand_in(raw, stack)
    enabled = raw.get("enabled") is True
    if raw.get("serve") is True and not enabled:
        raise ValueError("zeroTrust.publicHosts.serve requires enabled: true")
    if not enabled:
        return None
    if "uptime" in _public_keys(raw) and stack == STATUS_REFUSED_STACK:
        raise ValueError(
            "zeroTrust.publicHosts.hosts: uptime is only for the test cluster"
        )
    if raw.get("serve") is True and raw.get("edgeService") not in EDGE_SERVICES:
        raise ValueError(
            f"zeroTrust.publicHosts.edgeService must be one of {sorted(EDGE_SERVICES)}"
        )
    return raw


def _public_keys(public: dict[str, Any]) -> list[str]:
    """Return the declared public host keys in fixed order.

    ``hosts`` is required when the hosts are enabled: exposing a host is always
    an explicit choice. The M-WEB value is apex, www and app; the other hosts
    wait for their backends (``flags``: S9.6, ``shadow-api``: S37.8).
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
    rules: list[dict[str, Any]] = [
        {
            "hostname": _public_fqdn(key, settings),
            "service": UPTIME_SERVICE if key == "uptime" else edge,
        }
        for key in keys
        if key != "flags"
    ]
    if "flags" in keys:
        flags = _public_fqdn("flags", settings)
        rules.append({"hostname": flags, "path": OFREP_PATH, "service": edge})
        rules.append({"hostname": flags, **CATCH_ALL})
    return [*rules, *_stand_in_rules(public, settings)]


def _stand_in_rules(public: dict[str, Any], settings: dict[str, Any]) -> list[Any]:
    """Return the rules that answer the names of the lost zone, if one is set.

    The edge knows only its own names, so each rule sends the matching own name as
    the ``Host`` header. ``flags`` has no rule here, and neither has
    ``uptime``, which prod never has.
    """
    if public.get("standInFor") is None:
        return []
    lost = {**settings, "zoneName": public["standInFor"]}
    return [
        {
            "hostname": _public_fqdn(key, lost),
            "service": public["edgeService"],
            "origin_request": {"http_host_header": _public_fqdn(key, settings)},
        }
        for key in _public_keys(public)
        if key not in ("flags", "uptime")
    ]


def _status_rule(settings: dict[str, Any], app: Any) -> dict[str, Any]:
    """Return the ingress rule of the status page.

    With ``teamDomain`` the connector refuses a request without a valid login for
    this application, so the page stays closed if the application is ever removed
    by hand.
    """
    rule = {"hostname": _hostname(STATUS_KEY, settings), "service": STATUS_SERVICE}
    domain = settings["statusPage"].get("teamDomain")
    if domain is None:
        return rule
    team = domain.partition(".")[0]
    login = {"required": True, "team_name": team, "aud_tags": [app.aud]}
    return {**rule, "origin_request": {"access": login}}


def _ingress_rules(
    settings: dict[str, Any], public: dict[str, Any] | None, app: Any
) -> list[Any]:
    """Return the ingress tunnel rules: public hosts, the status page, then 404.

    ``app`` is the Access application of the status page, None while it is off.
    """
    rules: list[dict[str, Any]] = []
    if public is not None and public.get("serve") is True:
        rules += _public_rules(public, settings)
    if app is not None:
        rules.append(_status_rule(settings, app))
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
    keys = _public_keys(public)
    if public.get("standInTunnel") is not None:
        for key in keys:
            _stand_in_record(key, public["standInTunnel"], settings, provider)
        return [_public_fqdn(key, settings) for key in keys]
    for key in keys:
        cloudflare.DnsRecord(
            f"zt-dns-public-{key}",
            zone_id=settings["zoneId"],
            name=_public_fqdn(key, settings),
            type="CNAME",
            ttl=1,
            proxied=True,
            content=pulumi.Output.format("{0}." + TUNNEL_DOMAIN, tunnel.id),
            opts=_protected(provider),
        )
    return [_public_fqdn(key, settings) for key in keys]


def _stand_in_record(
    key: str, stand_in: str, settings: dict[str, Any], provider: Any
) -> None:
    """Declare one public record with the tunnel of the stand-in as its target.

    It keeps its resource name, so the switch and the way back are updates in place.
    """
    pulumi.log.warn(f"{_public_fqdn(key, settings)} points to the stand-in tunnel")
    cloudflare.DnsRecord(
        f"zt-dns-public-{key}",
        zone_id=settings["zoneId"],
        name=_public_fqdn(key, settings),
        type="CNAME",
        ttl=1,
        proxied=True,
        content=f"{stand_in}.{TUNNEL_DOMAIN}",
        opts=_protected(provider),
    )


def _warn_ignored_public_hosts(settings: dict[str, Any] | None) -> None:
    """Warn when ``publicHosts`` is enabled but zeroTrust itself is off."""
    public = (settings or {}).get("publicHosts")
    if isinstance(public, dict) and public.get("enabled") is True:
        pulumi.log.warn(
            "zeroTrust.publicHosts.enabled is true but zeroTrust.enabled is "
            "not; publicHosts is ignored and nothing is declared"
        )


def endpoints(node_names: list[str], settings: dict[str, Any] | None) -> dict[str, str]:
    """Return the Kubernetes API address per node; only with an Access host."""
    names = node_names if settings and _access_ready(settings) else []
    return {node: f"https://{_hostname(node, settings or {})}" for node in names}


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
    public = _public_settings(settings, stack)
    status = _status_enabled(settings, stack)
    ready = _access_ready(settings)
    policy = _access(stack, account_id, settings, provider) if ready else None
    status_app = (
        _access_app(STATUS_KEY, policy, account_id, settings, provider)
        if status
        else None
    )
    ingress = _tunnel(
        f"{stack}-ingress",
        f"{stack}-ingress",
        account_id,
        _ingress_rules(settings, public, status_app),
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
    if not ready:
        pulumi.log.warn(
            "zeroTrust is enabled but zoneId, accessIdentityProviderId or "
            "accessGithubTeam is still a REPLACE_WITH_ placeholder; no Access "
            "policy, no Access application and no admin (kube-<node>) DNS "
            "record is declared"
        )
        return tunnels, names
    for node, tunnel in hosts.items():
        node_app = _access_app(node, policy, account_id, settings, provider)
        _access_record(node, tunnel, node_app, settings, provider)
    if status:
        _access_record(STATUS_KEY, ingress, status_app, settings, provider)
    return tunnels, names
