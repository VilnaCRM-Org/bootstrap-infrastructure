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
* ``clusterView.enabled`` true (issue 375): one more Access application, with managed
  OAuth for the AI agents, and CNAME for ``cluster.<zone>``. No route yet, so a login
  that passes gets a 404. ``clusterView.serve`` true adds the tunnel rule, always with
  the login check of the connector. ``clusterView.logs`` true adds a second rule with
  the same check, for the path ``/logs/`` of the same host: the masked log lines.
* ``publicHosts.apiLogin.enabled`` true (S16.5, not in the prod stack): one more Access
  application, for ``api.<zone>``. In the test stack the public host ``api`` needs it,
  and its tunnel rule then always carries the login check of the connector.
* ``uptimePage.enabled`` true (issue 475): the public uptime page of the test cluster
  under the prod domain, ``uptime.vilnacrm.com``. The stacks share it, because each
  token writes only its own zone: ``rehearsal`` adds the rule of its ingress tunnel,
  ``main`` only the proxied CNAME to that tunnel. Both files name its id, ``tunnelId``.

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
* ``oauth_configuration={"enabled", "dynamic_client_registration": {"enabled",
  "allow_any_on_localhost", "allow_any_on_loopback"}, "grant": {"access_token_lifetime",
  "session_duration"}}`` of ``ZeroTrustAccessApplication`` (2026-12-24); the provider
  calls it beta.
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
# stack file lists them.
PUBLIC_LABELS = {
    "apex": None,
    "www": "www",
    "app": "app",
    "api": "api",
    "shadow-api": "shadow-api",
    "flags": "flags",
}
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
# In test only the team may reach the host ``api`` (S16.5, docs/backend-launch.md,
# "Owner decisions"). The prod stack refuses the switch: there the host is public.
API_KEY = "api"
API_LOGIN_KEYS = frozenset({"enabled", "teamDomain"})
API_LOGIN_REFUSED_STACK = "main"
# Loss of the prod site (issue 645, docs/runbooks/site-loss.md). ``standInFor`` makes
# the ingress tunnel of the test cluster answer the prod names too; ``standInTunnel``
# points the public records of the prod zone to that tunnel, by its id. Both are unset
# in normal times, and neither changes a record of another name.
STAND_IN_ZONES = frozenset({"vilnacrm.com"})
STAND_IN_TARGET_STACK = "main"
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
# The view of the cluster for the admins and their AI agents (issue 375), in both
# clusters. Fixed host and origin, and also past Traefik.
VIEW_KEY = "cluster-view"
VIEW_SERVICE = "http://cluster-view.cluster-view.svc.cluster.local:80"
VIEW_SETTING_KEYS = frozenset({"enabled", "logs", "serve", "teamDomain"})
# The proxy of the log store that asks for a login and shows only masked lines.
LOGS_PATH = "^/logs/"
LOGS_SERVICE = "http://victoria-logs-reader.logs.svc.cluster.local:9428"
AGENT_LOGIN_LIFETIME = "15m"
# The public uptime page (issue 475). It runs in the test cluster and measures prod, and
# its address is in the zone of prod. Fixed host and origin, past Traefik. No other host
# of one zone leads to the tunnel of the other stack.
UPTIME_HOST = "uptime.vilnacrm.com"
UPTIME_SERVICE = "http://uptime-page.uptime-page.svc.cluster.local:80"
UPTIME_DNS_STACK = "main"
UPTIME_ROUTE_STACK = "rehearsal"
UPTIME_SETTING_KEYS = frozenset({"enabled", "tunnelId"})
TUNNEL_ID = r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"
# Access is the OAuth server for clients that are no browser. A client may register
# itself only with a redirect to the computer of the user, and there is no other secret.
VIEW_AGENT_LOGIN = {
    "enabled": True,
    "dynamic_client_registration": {
        "enabled": True,
        "allow_any_on_localhost": True,
        "allow_any_on_loopback": True,
    },
    "grant": {
        "access_token_lifetime": AGENT_LOGIN_LIFETIME,
        "session_duration": SESSION_DURATION,
    },
}
# First label of the hosts that belong to no node.
LABELS = {STATUS_KEY: STATUS_LABEL, VIEW_KEY: "cluster", API_KEY: "api"}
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
        **({"oauth_configuration": VIEW_AGENT_LOGIN} if node == VIEW_KEY else {}),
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
    """Return the first-level hostname of a node, the status page or the view."""
    label = LABELS.get(node, f"kube-{node}")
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
    _check_team_domain("statusPage", raw)
    if raw["enabled"] is not True:
        return False
    if stack == STATUS_REFUSED_STACK:
        raise ValueError("zeroTrust.statusPage is only for the test cluster")
    return _access_ready(settings)


def _check_team_domain(name: str, raw: dict[str, Any]) -> None:
    """Refuse a ``teamDomain`` that is set and is no host of a login page."""
    domain = raw.get("teamDomain")
    if domain is not None and not (
        isinstance(domain, str) and re.fullmatch(TEAM_DOMAIN, domain)
    ):
        raise ValueError(
            f"zeroTrust.{name}.teamDomain must be <team>.cloudflareaccess.com"
        )


def _check_view_switches(raw: dict[str, Any]) -> None:
    """Refuse a switch of the cluster view without the one that it stands on."""
    if raw.get("serve") is True and raw["enabled"] is not True:
        raise ValueError("zeroTrust.clusterView.serve requires enabled: true")
    if raw.get("logs") is True and raw.get("serve") is not True:
        raise ValueError("zeroTrust.clusterView.logs requires serve: true")


def _view_enabled(settings: dict[str, Any]) -> bool:
    """Return whether the cluster view is declared; it needs the team of the login."""
    raw = settings.get("clusterView")
    if raw is None:
        return False
    if (
        not isinstance(raw, dict)
        or "enabled" not in raw
        or set(raw) - VIEW_SETTING_KEYS
    ):
        raise ValueError(
            "zeroTrust.clusterView must be an object with only enabled, logs, "
            "serve and teamDomain"
        )
    _check_team_domain("clusterView", raw)
    _check_view_switches(raw)
    enabled = raw["enabled"] is True
    if enabled and raw.get("teamDomain") is None:
        raise ValueError("zeroTrust.clusterView requires teamDomain")
    return enabled and _access_ready(settings)


def _view_app(
    settings: dict[str, Any], policy: Any, account_id: str, provider: Any
) -> Any:
    """Declare the Access application of the cluster view, or return None if off."""
    if not _view_enabled(settings):
        return None
    return _access_app(VIEW_KEY, policy, account_id, settings, provider)


def _uptime_object(settings: dict[str, Any]) -> dict[str, Any] | None:
    """Return the ``uptimePage`` object after the shape checks, None if unset."""
    raw = settings.get("uptimePage")
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) != UPTIME_SETTING_KEYS:
        raise ValueError(
            "zeroTrust.uptimePage must be an object with only enabled and tunnelId"
        )
    tunnel_id = str(raw["tunnelId"])
    if not (
        tunnel_id.startswith(PLACEHOLDER_PREFIX) or re.fullmatch(TUNNEL_ID, tunnel_id)
    ):
        raise ValueError("zeroTrust.uptimePage.tunnelId must be a tunnel id")
    return raw


def _uptime_tunnel(settings: dict[str, Any], stack: str) -> str | None:
    """Return the committed tunnel id of the uptime page, None while it is off.

    The id is a value of the test stack that the prod stack cannot read. The pre-apply
    guard compares it with the real tunnel in every preview of the test stack.
    """
    raw = _uptime_object(settings)
    if raw is None or raw["enabled"] is not True:
        return None
    if stack not in (UPTIME_DNS_STACK, UPTIME_ROUTE_STACK):
        raise ValueError(f"zeroTrust.uptimePage is unknown to the stack {stack}")
    if stack == UPTIME_DNS_STACK and UPTIME_HOST != f"uptime.{settings['zoneName']}":
        raise ValueError(f"zeroTrust.uptimePage needs the zone of {UPTIME_HOST}")
    if not _is_set(raw["tunnelId"]):
        pulumi.log.warn(
            "zeroTrust.uptimePage is enabled but tunnelId is still a REPLACE_WITH_ "
            "placeholder; neither its route nor its DNS record is declared"
        )
        return None
    return str(raw["tunnelId"])


def _uptime_rules(stack: str, tunnel_id: str | None) -> list[dict[str, str]]:
    """Return the ingress rule of the uptime page, only in the stack that runs it."""
    if tunnel_id is None or stack != UPTIME_ROUTE_STACK:
        return []
    return [{"hostname": UPTIME_HOST, "service": UPTIME_SERVICE}]


def _uptime_record(
    settings: dict[str, Any], stack: str, tunnel_id: str | None, provider: Any
) -> None:
    """Declare the record of the uptime page: the prod zone, the tunnel of test."""
    zone_id = settings.get("zoneId")
    if tunnel_id is None or stack != UPTIME_DNS_STACK or not _is_set(zone_id):
        return
    cloudflare.DnsRecord(
        "zt-dns-uptime-page",
        zone_id=zone_id,
        name=UPTIME_HOST,
        type="CNAME",
        ttl=1,
        proxied=True,
        content=f"{tunnel_id}.{TUNNEL_DOMAIN}",
        opts=_protected(provider),
    )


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


def _check_api_login(raw: dict[str, Any], stack: str) -> None:
    """Refuse a wrong ``apiLogin``, also while it is off."""
    login = raw.get("apiLogin")
    if login is None:
        return
    if not isinstance(login, dict) or set(login) != API_LOGIN_KEYS:
        raise ValueError(
            "zeroTrust.publicHosts.apiLogin must be an object with only enabled "
            "and teamDomain"
        )
    if stack == API_LOGIN_REFUSED_STACK:
        raise ValueError("zeroTrust.publicHosts.apiLogin is only for the test cluster")
    if login["teamDomain"] is None:
        raise ValueError("zeroTrust.publicHosts.apiLogin requires teamDomain")
    _check_team_domain("publicHosts.apiLogin", login)


def _api_login(public: dict[str, Any] | None, settings: dict[str, Any]) -> bool:
    """Return whether the host ``api`` has an Access application in this stack."""
    login = (public or {}).get("apiLogin") or {}
    return login.get("enabled") is True and _access_ready(settings)


def _api_app(
    public: dict[str, Any] | None,
    settings: dict[str, Any],
    policy: Any,
    account_id: str,
    provider: Any,
) -> Any:
    """Declare the Access application of the host ``api``, or return None."""
    if not _api_login(public, settings):
        return None
    return _access_app(API_KEY, policy, account_id, settings, provider)


def _check_test_hosts(keys: list[str], login: bool) -> None:
    """Refuse a way to the gateway of the test cluster that asks for no login."""
    if API_KEY in keys and not login:
        raise ValueError(
            "zeroTrust.publicHosts.hosts may name api in the test cluster only with "
            "apiLogin.enabled and a complete Access configuration"
        )
    if "shadow-api" in keys:
        raise ValueError(
            "zeroTrust.publicHosts.hosts must not name shadow-api in the test cluster: "
            "it leads to the gateway and has no login"
        )


def _public_settings(settings: dict[str, Any], stack: str) -> dict[str, Any] | None:
    """Return the validated ``publicHosts`` object, or None when it is off."""
    raw = _public_object(settings) or {}
    _check_stand_in(raw, stack)
    _check_api_login(raw, stack)
    enabled = raw.get("enabled") is True
    if raw.get("serve") is True and not enabled:
        raise ValueError("zeroTrust.publicHosts.serve requires enabled: true")
    if not enabled:
        return None
    keys = _public_keys(raw)
    if stack != API_LOGIN_REFUSED_STACK:
        _check_test_hosts(keys, _api_login(raw, settings))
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


def _public_rules(
    public: dict[str, Any], settings: dict[str, Any], api_app: Any
) -> list[Any]:
    """Return the ingress rules of the public hosts, in match order.

    ``api_app`` is the Access application of the host ``api``. With it, the connector
    refuses a request to that host without a login, also if the application is removed
    by hand.
    """
    edge = public["edgeService"]
    keys = _public_keys(public)
    rules: list[dict[str, Any]] = [
        {
            "hostname": _public_fqdn(key, settings),
            "service": edge,
            **(
                _login_check(public["apiLogin"]["teamDomain"], api_app)
                if key == API_KEY and api_app is not None
                else {}
            ),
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
    the ``Host`` header. ``flags`` has no rule here, and neither has ``api``: the lost
    name has no login, so a rule would open the gateway of test to everybody.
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
        if key not in ("flags", API_KEY)
    ]


def _status_rule(settings: dict[str, Any], app: Any) -> dict[str, Any]:
    """Return the ingress rule of the status page.

    With ``teamDomain`` the connector refuses a request without a valid login for
    this application, so the page stays closed if the application is ever removed
    by hand.
    """
    rule = {"hostname": _hostname(STATUS_KEY, settings), "service": STATUS_SERVICE}
    domain = settings["statusPage"].get("teamDomain")
    return rule if domain is None else {**rule, **_login_check(domain, app)}


def _login_check(domain: str, app: Any) -> dict[str, Any]:
    """Return the part of a rule that makes the connector check the Access login."""
    team = domain.partition(".")[0]
    login = {"required": True, "team_name": team, "aud_tags": [app.aud]}
    return {"origin_request": {"access": login}}


def _view_rules(settings: dict[str, Any], app: Any) -> list[dict[str, Any]]:
    """Return the ingress rules of the cluster view, only with ``serve``.

    With ``logs`` the path of the log lines comes first, because the first match counts.

    The login check is not optional here: without it, an application removed by hand
    would show the cluster to everybody.
    """
    if app is None or settings["clusterView"].get("serve") is not True:
        return []
    host = {"hostname": _hostname(VIEW_KEY, settings)}
    check = _login_check(settings["clusterView"]["teamDomain"], app)
    rules = [{**host, "service": VIEW_SERVICE, **check}]
    if settings["clusterView"].get("logs") is True:
        rules.insert(0, {**host, "path": LOGS_PATH, "service": LOGS_SERVICE, **check})
    return rules


def _ingress_rules(
    settings: dict[str, Any],
    public: dict[str, Any] | None,
    uptime: list[dict[str, str]],
    app: Any,
    view_app: Any,
    api_app: Any,
) -> list[Any]:
    """Return the rules: public hosts, uptime page, status page, view, then 404.

    ``uptime`` is the rule of the uptime page, empty where it does not run. ``app``,
    ``view_app`` and ``api_app`` are the Access applications of the status page, of the
    cluster view and of the host ``api``, None while they are off.
    """
    rules: list[dict[str, Any]] = []
    if public is not None and public.get("serve") is True:
        rules += _public_rules(public, settings, api_app)
    rules += uptime
    if app is not None:
        rules.append(_status_rule(settings, app))
    return [*rules, *_view_rules(settings, view_app), CATCH_ALL]


def _public_records(
    tunnel: Any,
    public: dict[str, Any] | None,
    settings: dict[str, Any],
    provider: Any,
    api_app: Any,
) -> list[str]:
    """Declare one proxied CNAME per public host, if any; return the names.

    The host ``api`` does not resolve before its Access application, if it has one.
    """
    if public is None:
        return []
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
            opts=_protected(
                provider,
                depends_on=[api_app] if key == API_KEY and api_app is not None else [],
            ),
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
    uptime = _uptime_tunnel(settings, stack)
    uptime_rules = _uptime_rules(stack, uptime)
    status = _status_enabled(settings, stack)
    ready = _access_ready(settings)
    policy = _access(stack, account_id, settings, provider) if ready else None
    status_app = (
        _access_app(STATUS_KEY, policy, account_id, settings, provider)
        if status
        else None
    )
    view_app = _view_app(settings, policy, account_id, provider)
    api_app = _api_app(public, settings, policy, account_id, provider)
    ingress = _tunnel(
        f"{stack}-ingress",
        f"{stack}-ingress",
        account_id,
        _ingress_rules(settings, public, uptime_rules, status_app, view_app, api_app),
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
    names = _public_records(ingress, public, settings, provider, api_app)
    _uptime_record(settings, stack, uptime, provider)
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
    if view_app is not None:
        _access_record(VIEW_KEY, ingress, view_app, settings, provider)
    return tunnels, names
