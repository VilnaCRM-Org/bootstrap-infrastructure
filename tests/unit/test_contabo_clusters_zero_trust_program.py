"""Unit tests for the Zero Trust part of the clusters program (issue 751, B1).

``pulumi/clusters/__main__.py`` is executed from its real path against fake
``pulumi``, ``pulumi_contabo`` and ``pulumi_cloudflare`` modules that record
every declared resource. No provider, network or credential is involved.
"""

from __future__ import annotations

import ast
import json
import re
import runpy
import sys
import types
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

CLUSTERS_DIR = Path(__file__).resolve().parents[2] / "pulumi" / "clusters"
ACCOUNT = "fb15399f7f93bedd6ccff4e5b0f27f43"
EDGE = "http://traefik.edge.svc.cluster.local:80"
REAL_ID = "0123abcd-0123-4abc-8abc-0123456789ab"
ZERO_TRUST_KINDS = (
    "ZeroTrustTunnelCloudflared",
    "ZeroTrustTunnelCloudflaredConfig",
    "ZeroTrustAccessPolicy",
    "ZeroTrustAccessApplication",
    "DnsRecord",
)


@dataclass
class FakeOutput:
    """A resolved stand-in for ``pulumi.Output``."""

    value: Any

    @staticmethod
    def all(*values: Any) -> FakeOutput:
        return FakeOutput(list(values))

    @staticmethod
    def format(template: str, *values: FakeOutput) -> FakeOutput:
        return FakeOutput(template.format(*[v.value for v in values]))

    def apply(self, func: Any) -> FakeOutput:
        return FakeOutput(func(self.value))


@dataclass
class Recorder:
    config: dict[str, Any]
    stack: str
    resources: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)
    exports: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def of(self, kind: str) -> dict[str, dict[str, Any]]:
        return {n: k for t, n, k in self.resources if t == kind}


def _cls(rec: Recorder, kind: str) -> type:
    def __init__(self: Any, name: str, /, **kwargs: Any) -> None:
        rec.resources.append((kind, name, kwargs))
        self.name = name
        self.id = FakeOutput(f"{name}-id")
        self.aud = FakeOutput(f"{name}-aud")
        self.ip_configs = [{"v4s": [{"ip": "8.8.8.8"}]}]

    return type(kind, (), {"__init__": __init__})


def _modules(rec: Recorder) -> dict[str, types.ModuleType]:
    pulumi = types.ModuleType("pulumi")

    class Config:
        def require(self, key: str) -> Any:
            return rec.config[key]

        require_object = require

        def get_bool(self, key: str) -> Any:
            return rec.config.get(key)

        def get_object(self, key: str) -> Any:
            return rec.config.get(key)

    pulumi.Config = Config  # type: ignore[attr-defined]
    pulumi.ResourceOptions = lambda **kw: kw  # type: ignore[attr-defined]
    pulumi.Output = FakeOutput  # type: ignore[attr-defined]
    pulumi.get_stack = lambda: rec.stack  # type: ignore[attr-defined]
    pulumi.export = rec.exports.__setitem__  # type: ignore[attr-defined]
    pulumi.log = types.SimpleNamespace(warn=rec.warnings.append)  # type: ignore[attr-defined]
    contabo = types.ModuleType("pulumi_contabo")
    contabo.Instance = _cls(rec, "Instance")  # type: ignore[attr-defined]
    contabo.Firewall = _cls(rec, "Firewall")  # type: ignore[attr-defined]
    cloudflare = types.ModuleType("pulumi_cloudflare")
    r2_kinds = ("R2Bucket", "R2BucketLifecycle", "R2BucketLock")
    for kind in ("Provider", *r2_kinds, *ZERO_TRUST_KINDS):
        setattr(cloudflare, kind, _cls(rec, kind))
    return {
        "pulumi": pulumi,
        "pulumi_contabo": contabo,
        "pulumi_cloudflare": cloudflare,
    }


def _settings(**overrides: Any) -> dict[str, Any]:
    base = {
        "enabled": True,
        "zoneName": "example.test",
        "zoneId": "zone-1",
        "accessIdentityProviderId": "idp-1",
        "accessGithubTeam": "platform-admins",
    }
    return base | overrides


def _public(**overrides: Any) -> dict[str, Any]:
    base = {
        "enabled": True,
        "serve": True,
        "edgeService": EDGE,
        "hosts": ["apex", "www", "app", "flags"],
    }
    return base | overrides


def _run(
    monkeypatch: pytest.MonkeyPatch,
    zero_trust: Any,
    nodes: list[dict[str, Any]] | None = None,
    stack: str = "main",
) -> Recorder:
    config: dict[str, Any] = {
        "productId": "V167",
        "region": "EU",
        "nodes": nodes or [{"name": "n-1", "importId": "1"}, {"name": "n-2"}],
        "cloudflareAccountId": ACCOUNT,
    }
    if zero_trust is not None:
        config["zeroTrust"] = zero_trust
    rec = Recorder(config, stack)
    for name, module in _modules(rec).items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.syspath_prepend(str(CLUSTERS_DIR))
    sys.modules.pop("_r2_layout", None)
    sys.modules.pop("_zero_trust", None)
    runpy.run_path(str(CLUSTERS_DIR / "__main__.py"), run_name="__main__")
    return rec


@pytest.mark.parametrize(
    "settings", [None, {}, _settings(enabled=False), {"enabled": "true"}]
)
def test_disabled_declares_nothing_and_exports_nothing(
    monkeypatch: pytest.MonkeyPatch, settings: Any
) -> None:
    rec = _run(monkeypatch, settings)
    for kind in ZERO_TRUST_KINDS:
        assert rec.of(kind) == {}
    assert "tunnelIds" not in rec.exports
    assert rec.warnings == []


def test_full_set_of_resources(monkeypatch: pytest.MonkeyPatch) -> None:
    rec = _run(monkeypatch, _settings())
    tunnels = rec.of("ZeroTrustTunnelCloudflared")
    assert {k["name"] for k in tunnels.values()} == {
        "main-ingress",
        "main-host-n-1",
        "main-host-n-2",
    }
    assert all(k["config_src"] == "cloudflare" for k in tunnels.values())
    assert all(k["account_id"] == ACCOUNT for k in tunnels.values())
    configs = {
        k["tunnel_id"].value: k["config"]
        for k in rec.of("ZeroTrustTunnelCloudflaredConfig").values()
    }
    assert configs["zt-tunnel-main-ingress-id"] == {
        "ingresses": [{"service": "http_status:404"}]
    }
    for node in ("n-1", "n-2"):
        assert configs[f"zt-tunnel-host-{node}-id"] == {
            "ingresses": [
                {
                    "hostname": f"kube-{node}.example.test",
                    "service": "tcp://127.0.0.1:6443",
                },
                {"service": "http_status:404"},
            ]
        }
    ((_, policy),) = rec.of("ZeroTrustAccessPolicy").items()
    assert policy["name"] == "main-admins"
    assert policy["decision"] == "allow"
    assert policy["includes"] == [
        {
            "github_organization": {
                "name": "VilnaCRM-Org",
                "team": "platform-admins",
                "identity_provider_id": "idp-1",
            }
        }
    ]
    assert set(rec.exports["tunnelIds"]) == {"ingress", "host-n-1", "host-n-2"}
    assert rec.exports["tunnelIds"]["host-n-1"].value == "zt-tunnel-host-n-1-id"
    # S39.7: the address of each cluster API is a stack output.
    assert rec.exports["clusterEndpoints"] == {
        "n-1": "https://kube-n-1.example.test",
        "n-2": "https://kube-n-2.example.test",
    }
    assert set(rec.exports) == {
        "instanceIds",
        "peerIpv4",
        "r2Buckets",
        "tunnelIds",
        "clusterEndpoints",
    }
    assert rec.warnings == []


def test_apps_carry_only_the_admins_policy_and_dns_follows_the_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run(monkeypatch, _settings())
    apps = rec.of("ZeroTrustAccessApplication")
    records = rec.of("DnsRecord")
    assert set(apps) == {"zt-app-n-1", "zt-app-n-2"}
    assert set(records) == {"zt-dns-n-1", "zt-dns-n-2"}
    policy_id = "zt-policy-admins-id"
    for node in ("n-1", "n-2"):
        app = apps[f"zt-app-{node}"]
        hostname = f"kube-{node}.example.test"
        assert app["domain"] == hostname
        assert app["type"] == "self_hosted"
        assert app["allowed_idps"] == ["idp-1"]
        assert app["auto_redirect_to_identity"] is True
        assert app["app_launcher_visible"] is False
        assert app["session_duration"] == "8h"
        assert [p["id"].value for p in app["policies"]] == [policy_id]
        (dependency,) = app["opts"]["depends_on"]
        assert dependency.id.value == policy_id
        record = records[f"zt-dns-{node}"]
        assert record["name"] == hostname
        assert record["type"] == "CNAME"
        assert record["ttl"] == 1
        assert record["proxied"] is True
        assert record["zone_id"] == "zone-1"
        assert record["content"].value == f"zt-tunnel-host-{node}-id.cfargotunnel.com"
        (app_dependency,) = record["opts"]["depends_on"]
        assert app_dependency.name == f"zt-app-{node}"


def test_hostnames_are_first_level_names_of_the_zone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run(monkeypatch, _settings())
    for record in rec.of("DnsRecord").values():
        label, _dot, rest = record["name"].partition(".")
        assert rest == "example.test"
        assert "." not in label


def test_everything_is_protected_and_has_no_secret_or_replace_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run(monkeypatch, _settings())
    provider = rec.of("Provider")
    assert len(provider) == 1
    for kind in ZERO_TRUST_KINDS:
        assert rec.of(kind), kind
        for kwargs in rec.of(kind).values():
            opts = kwargs["opts"]
            assert opts["protect"] is True
            assert opts["retain_on_delete"] is True
            assert "delete_before_replace" not in opts
            assert opts["provider"].__class__.__name__ == "Provider"
            assert "tunnel_secret" not in kwargs
            assert "api_token" not in kwargs


@pytest.mark.parametrize(
    "overrides",
    [
        {"zoneId": "REPLACE_WITH_ZONE_ID"},
        {"accessIdentityProviderId": "REPLACE_WITH_IDP_ID"},
        {"accessGithubTeam": "REPLACE_WITH_TEAM"},
        {"accessGithubTeam": None},
        {"zoneId": None},
    ],
)
def test_placeholder_declares_only_tunnels_and_warns(
    monkeypatch: pytest.MonkeyPatch, overrides: dict[str, Any]
) -> None:
    rec = _run(monkeypatch, _settings(**overrides))
    assert len(rec.of("ZeroTrustTunnelCloudflared")) == 3
    assert len(rec.of("ZeroTrustTunnelCloudflaredConfig")) == 3
    for kind in ("ZeroTrustAccessPolicy", "ZeroTrustAccessApplication", "DnsRecord"):
        assert rec.of(kind) == {}
    (warning,) = rec.warnings
    assert "REPLACE_WITH_" in warning
    assert set(rec.exports["tunnelIds"]) == {"ingress", "host-n-1", "host-n-2"}
    assert rec.exports["clusterEndpoints"] == {}


def test_node_with_placeholder_import_is_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    nodes = [
        {"name": "n-1", "importId": "1"},
        {"name": "p-1", "importId": "REPLACE_WITH_X"},
    ]
    rec = _run(monkeypatch, _settings(), nodes)
    names = {k["name"] for k in rec.of("ZeroTrustTunnelCloudflared").values()}
    assert names == {"main-ingress", "main-host-n-1"}
    assert set(rec.of("DnsRecord")) == {"zt-dns-n-1"}


@pytest.mark.parametrize(
    ("ci_stack", "layout"), [("prod", "main"), ("test", "rehearsal")]
)
def test_names_follow_the_stack_file_not_the_ci_alias(
    monkeypatch: pytest.MonkeyPatch, ci_stack: str, layout: str
) -> None:
    """CI runs ``--stack prod|test``; the reinstall helper looks tunnels up by
    the stack-file name (``main``/``rehearsal``), so both must agree."""
    rec = _run(monkeypatch, _settings(), stack=ci_stack)
    names = {k["name"] for k in rec.of("ZeroTrustTunnelCloudflared").values()}
    assert names == {f"{layout}-ingress", f"{layout}-host-n-1", f"{layout}-host-n-2"}
    policies = rec.of("ZeroTrustAccessPolicy")
    assert {k["name"] for k in policies.values()} == {f"{layout}-admins"}


@pytest.mark.parametrize("op", ["create", "import", "update"])
@pytest.mark.parametrize(
    ("stack", "zone"),
    [
        ("main", "vilnacrm.com"),
        ("prod", "vilnacrm.com"),
        ("rehearsal", "vilnacrmtest.com"),
        ("test", "vilnacrmtest.com"),
    ],
)
@pytest.mark.parametrize("public", [None, "on", "records-only"])
def test_declared_resources_pass_the_pre_apply_guard(
    monkeypatch: pytest.MonkeyPatch,
    public: str | None,
    stack: str,
    zone: str,
    op: str,
) -> None:
    """Feed the options and DNS inputs the program emits into the guard."""
    scripts = str(Path(__file__).resolve().parents[2] / "scripts")
    monkeypatch.syspath_prepend(scripts)
    import contabo_preapply_guard as guard  # noqa: PLC0415

    tokens = {
        "ZeroTrustTunnelCloudflared": guard.ZT_TUNNEL_TYPE,
        "ZeroTrustTunnelCloudflaredConfig": guard.ZT_TUNNEL_CONFIG_TYPE,
        "ZeroTrustAccessPolicy": guard.ZT_ACCESS_POLICY_TYPE,
        "ZeroTrustAccessApplication": guard.ZT_ACCESS_APPLICATION_TYPE,
        "DnsRecord": guard.DNS_RECORD_TYPE,
    }
    extra = {} if public is None else {"publicHosts": _public(serve=public == "on")}
    rec = _run(monkeypatch, _settings(zoneName=zone, **extra), stack=stack)
    steps = []
    for kind, token in tokens.items():
        for name, kwargs in rec.of(kind).items():
            inputs = {
                key: getattr(value, "value", value)
                for key, value in kwargs.items()
                if key in ("name", "type", "proxied", "content", "config")
            }
            if "content" in inputs:  # a real tunnel id instead of the fake one
                inputs["content"] = re.sub(
                    r"^.*(?=\.cfargotunnel)", REAL_ID, inputs["content"]
                )
            steps.append(
                {
                    "op": op,
                    "urn": f"urn:pulumi:{stack}::contabo-clusters::{token}::{name}",
                    "newState": {
                        "type": token,
                        "protect": kwargs["opts"]["protect"],
                        "retainOnDelete": kwargs["opts"]["retain_on_delete"],
                        "inputs": inputs,
                    },
                }
            )
    assert len(steps) >= len(tokens)
    assert bool(rec.of("DnsRecord").get("zt-dns-public-flags")) is (public is not None)
    result = guard.check_preview({"steps": steps})
    assert result.ok, result.findings


def _camel_inputs(value: Any) -> Any:
    """Return program kwargs as Pulumi prints them: camelCase, resolved."""
    value = getattr(value, "value", value)
    if isinstance(value, dict):
        return {
            _to_camel(key): _camel_inputs(item)
            for key, item in value.items()
            if key != "opts"
        }
    if isinstance(value, list):
        return [_camel_inputs(item) for item in value]
    return value


def _to_camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(part.capitalize() for part in rest)


def _guard(monkeypatch: pytest.MonkeyPatch) -> Any:
    scripts = str(Path(__file__).resolve().parents[2] / "scripts")
    monkeypatch.syspath_prepend(scripts)
    import contabo_preapply_guard as guard  # noqa: PLC0415

    return guard


def _tokens(guard: Any) -> dict[str, str]:
    return {
        "ZeroTrustTunnelCloudflared": guard.ZT_TUNNEL_TYPE,
        "ZeroTrustTunnelCloudflaredConfig": guard.ZT_TUNNEL_CONFIG_TYPE,
        "ZeroTrustAccessPolicy": guard.ZT_ACCESS_POLICY_TYPE,
        "ZeroTrustAccessApplication": guard.ZT_ACCESS_APPLICATION_TYPE,
        "DnsRecord": guard.DNS_RECORD_TYPE,
    }


REAL_SETTINGS = {
    "zoneId": "0123456789abcdef0123456789abcdef",
    "accessIdentityProviderId": "89d9db50-1112-484b-8986-dc05106a906f",
    "accessGithubTeam": "infra-admins",
}


def _guard_config(
    guard: Any, layout: str, settings: Any, nodes: list[dict[str, Any]] | None = None
) -> Any:
    config: dict[str, Any] = {
        "contabo-clusters:region": "EU",
        "contabo-clusters:productId": "V167",
        "contabo-clusters:nodes": nodes or [{"name": "n-1"}, {"name": "n-2"}],
        "contabo-clusters:cloudflareAccountId": ACCOUNT,
    }
    if settings is not None:
        config["contabo-clusters:zeroTrust"] = settings
    return guard.parse_stack_config(json.dumps({"config": config}), layout)


# Reference slots of the program: (input path, dependency property).
def _slot_value(kind: str, inputs: dict[str, Any]) -> tuple[Any, str, str] | None:
    """Return (value, property, suffix to strip) of a kind's reference slot."""
    if kind == "ZeroTrustTunnelCloudflaredConfig":
        return inputs["tunnelId"], "tunnelId", ""
    if kind == "ZeroTrustAccessApplication":
        return inputs["policies"][0]["id"], "policies", ""
    if kind == "DnsRecord":
        return inputs["content"], "content", ".cfargotunnel.com"
    return None


def _set_slot(kind: str, inputs: dict[str, Any], value: Any) -> None:
    if kind == "ZeroTrustTunnelCloudflaredConfig":
        inputs["tunnelId"] = value
    elif kind == "ZeroTrustAccessApplication":
        inputs["policies"][0]["id"] = value
    elif kind == "DnsRecord":
        inputs["content"] = value


def _declared(rec: Recorder, guard: Any) -> dict[tuple[str, str], dict[str, Any]]:
    """Return the program's declared resources keyed like the guard's set."""
    return {
        (token, name): _camel_inputs(kwargs)
        for kind, token in _tokens(guard).items()
        for name, kwargs in rec.of(kind).items()
    }


@pytest.mark.parametrize(
    ("settings", "nodes"),
    [
        (_settings(**REAL_SETTINGS), None),
        (_settings(**REAL_SETTINGS), [{"name": "n-1", "importId": "1"}]),
        (
            _settings(**REAL_SETTINGS),
            [
                {"name": "n-1", "importId": "1"},
                {"name": "p", "importId": "REPLACE_WITH_X"},
            ],
        ),
        (_settings(**{**REAL_SETTINGS, "zoneId": "REPLACE_WITH_ZONE_ID"}), None),
        (
            _settings(**{**REAL_SETTINGS, "accessGithubTeam": "REPLACE_WITH_TEAM"}),
            None,
        ),
        (
            _settings(
                **{**REAL_SETTINGS, "accessIdentityProviderId": "REPLACE_WITH_I"}
            ),
            None,
        ),
        (_settings(enabled=False, **REAL_SETTINGS), None),
        (None, None),
        # Public hosts (issue 416): all four served, records only, the M-WEB
        # subset without flags, and the zone / IdP placeholder corners.
        (_settings(publicHosts=_public(), **REAL_SETTINGS), None),
        (_settings(publicHosts=_public(serve=False), **REAL_SETTINGS), None),
        (
            _settings(
                publicHosts=_public(hosts=["apex", "www", "app"]), **REAL_SETTINGS
            ),
            None,
        ),
        (_settings(publicHosts=_public(hosts=["flags"]), **REAL_SETTINGS), None),
        (
            _settings(
                publicHosts=_public(),
                **{**REAL_SETTINGS, "accessIdentityProviderId": "REPLACE_WITH_I"},
            ),
            None,
        ),
        (
            _settings(
                publicHosts=_public(),
                **{**REAL_SETTINGS, "zoneId": "REPLACE_WITH_ZONE_ID"},
            ),
            None,
        ),
        (
            _settings(publicHosts=_public(enabled=False, serve=False), **REAL_SETTINGS),
            None,
        ),
    ],
)
@pytest.mark.parametrize(
    ("ci_stack", "layout"), [("prod", "main"), ("test", "rehearsal")]
)
def test_guard_expected_set_equals_the_programs_declared_resources(
    monkeypatch: pytest.MonkeyPatch,
    ci_stack: str,
    layout: str,
    settings: Any,
    nodes: Any,
) -> None:
    """Parity: the guard's independent builder and the program agree exactly."""
    guard = _guard(monkeypatch)
    rec = _run(monkeypatch, settings, nodes, stack=ci_stack)
    expected = guard.zero_trust_expected(_guard_config(guard, layout, settings, nodes))
    _assert_same_resources(guard, rec, expected)


@pytest.mark.parametrize(
    ("ci_stack", "layout", "extra"),
    [
        ("main", "main", {"standInTunnel": "0a1b2c3d-0000-4000-8000-00000000000a"}),
        ("test", "rehearsal", {"standInFor": "vilnacrm.com"}),
        (
            "test",
            "rehearsal",
            {"standInFor": "vilnacrm.com", "hosts": ["apex", "flags"]},
        ),
    ],
)
@pytest.mark.parametrize("serve", [True, False])
def test_guard_and_program_agree_on_the_stand_in(
    monkeypatch: pytest.MonkeyPatch,
    ci_stack: str,
    layout: str,
    extra: dict[str, Any],
    serve: bool,
) -> None:
    guard = _guard(monkeypatch)
    settings = _settings(publicHosts=_public(serve=serve, **extra), **REAL_SETTINGS)
    rec = _run(monkeypatch, settings, stack=ci_stack)
    expected = guard.zero_trust_expected(_guard_config(guard, layout, settings))
    _assert_same_resources(guard, rec, expected)


def _assert_same_resources(guard: Any, rec: Recorder, expected: Any) -> None:
    declared = {}
    for kind, token in _tokens(guard).items():
        for name, kwargs in rec.of(kind).items():
            inputs = _camel_inputs(kwargs)
            literal = kind == "DnsRecord" and isinstance(kwargs["content"], str)
            if _slot_value(kind, inputs) is not None and not literal:
                _set_slot(kind, inputs, guard.ZT_SLOT)
            declared[(token, name)] = inputs
    assert declared == {key: value.inputs for key, value in expected.items()}


def _depend(
    rec: Recorder, guard: Any, kind: str, kwargs: dict[str, Any], urn_of: Any
) -> dict[str, Any]:
    """Return the dependency info the real program yields for one resource."""
    tokens = _tokens(guard)
    by_name = {n: t for k, t in tokens.items() for n in rec.of(k)}
    names = [getattr(item, "name") for item in kwargs["opts"].get("depends_on", [])]
    slot = _slot_value(kind, _camel_inputs(kwargs))
    info: dict[str, Any] = {}
    if slot is not None:
        value, prop, suffix = slot
        target = value.removesuffix(suffix).removesuffix("-id")
        info["propertyDependencies"] = {prop: [urn_of(by_name[target], target)]}
        names.append(target)
    info["dependencies"] = [urn_of(by_name[n], n) for n in dict.fromkeys(names)]
    return info


UPTIME_RULE = {
    "hostname": "uptime.vilnacrm.com",
    "service": "http://uptime-page.uptime-page.svc.cluster.local:80",
}


def _uptime(zone: str, public: bool = True, **overrides: Any) -> dict[str, Any]:
    page = {"enabled": True, "tunnelId": REAL_ID, **overrides}
    extra = {"publicHosts": _public()} if public else {}
    settings = _settings(uptimePage=page, **extra, **REAL_SETTINGS)
    return settings | {"zoneName": zone}


def _uptime_part(monkeypatch: pytest.MonkeyPatch, stack: str, settings: Any) -> Any:
    """Return the record and the rules of the page; the program and the guard agree."""
    layout = {"prod": "main", "test": "rehearsal"}[stack]
    guard = _guard(monkeypatch)
    rec = _run(monkeypatch, settings, stack=stack)
    expected = guard.zero_trust_expected(_guard_config(guard, layout, settings))
    configs = rec.of("ZeroTrustTunnelCloudflaredConfig")
    for name, config in configs.items():
        key = (guard.ZT_TUNNEL_CONFIG_TYPE, name)
        assert _camel_inputs(config["config"]) == expected[key].inputs["config"]
    records = rec.of("DnsRecord")
    assert set(records) == {n for t, n in expected if t == guard.DNS_RECORD_TYPE}
    record = records.get("zt-dns-uptime-page")
    if record is not None:
        key = (guard.DNS_RECORD_TYPE, "zt-dns-uptime-page")
        assert _camel_inputs(record) == expected[key].inputs
    rules = {
        name: config["config"]["ingresses"].count(UPTIME_RULE)
        for name, config in configs.items()
        if UPTIME_RULE in config["config"]["ingresses"]
    }
    return record, rules


@pytest.mark.parametrize("public", [True, False])
def test_uptime_page_is_a_route_in_test_and_a_record_in_prod(
    monkeypatch: pytest.MonkeyPatch, public: bool
) -> None:
    """Issue 475: each stack has one part, and the record leads to the other tunnel."""
    test = _uptime_part(monkeypatch, "test", _uptime("vilnacrmtest.com", public))
    assert test == (None, {"zt-config-rehearsal-ingress": 1})
    record, rules = _uptime_part(monkeypatch, "prod", _uptime("vilnacrm.com", public))
    assert rules == {}
    options = record.pop("opts")
    assert options["protect"] is options["retain_on_delete"] is True
    assert record == {
        "zone_id": REAL_SETTINGS["zoneId"],
        "name": "uptime.vilnacrm.com",
        "type": "CNAME",
        "ttl": 1,
        "proxied": True,
        "content": f"{REAL_ID}.cfargotunnel.com",
    }


@pytest.mark.parametrize(
    "change",
    [
        {"enabled": False},
        {"enabled": "true"},
        {"tunnelId": "REPLACE_WITH_REHEARSAL_INGRESS_TUNNEL_ID"},
    ],
)
@pytest.mark.parametrize(
    ("stack", "zone"), [("test", "vilnacrmtest.com"), ("prod", "vilnacrm.com")]
)
def test_uptime_page_is_off_without_a_true_boolean_and_a_real_tunnel(
    monkeypatch: pytest.MonkeyPatch, stack: str, zone: str, change: Any
) -> None:
    settings = _uptime(zone, **change)
    assert _uptime_part(monkeypatch, stack, settings) == (None, {})


def test_uptime_page_needs_the_zone_id_for_its_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _uptime("vilnacrm.com") | {"zoneId": "REPLACE_WITH_ZONE_ID"}
    assert _uptime_part(monkeypatch, "prod", settings) == (None, {})


@pytest.mark.parametrize(
    ("stack", "layout", "zone", "page", "message"),
    [
        ("prod", "main", "vilnacrmtest.com", {}, "needs the zone of"),
        ("prod", "main", "vilnacrm.com", {"tunnelId": "x"}, "must be a tunnel id"),
        ("test", "rehearsal", "vilnacrmtest.com", {"tunnelId": None}, "a tunnel id"),
        ("prod", "main", "vilnacrm.com", {"tunnelId": f"{REAL_ID}x"}, "a tunnel id"),
        ("prod", "main", "vilnacrm.com", {"tunnelId": f"{REAL_ID}\n"}, "a tunnel id"),
        ("test", "rehearsal", "vilnacrmtest.com", {"host": "a"}, "only enabled and"),
    ],
)
def test_uptime_page_is_refused_by_the_program_and_the_guard(
    monkeypatch: pytest.MonkeyPatch,
    stack: str,
    layout: str,
    zone: str,
    page: Any,
    message: str,
) -> None:
    settings = _uptime(zone, **page)
    guard = _guard(monkeypatch)
    with pytest.raises(guard.GuardInputError, match=message):
        _guard_config(guard, layout, settings)
    with pytest.raises(ValueError, match=message):
        _run(monkeypatch, settings, stack=stack)


def test_uptime_page_is_refused_for_an_unknown_stack(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``__main__`` knows only the two stacks, so the function is called directly."""
    settings = _uptime("vilnacrm.com")
    guard = _guard(monkeypatch)
    with pytest.raises(guard.GuardInputError, match="unknown to the stack other"):
        _guard_config(guard, "other", settings)
    for name, module in _modules(Recorder({}, "other")).items():
        monkeypatch.setitem(sys.modules, name, module)
    program = runpy.run_path(str(CLUSTERS_DIR / "_zero_trust.py"))
    with pytest.raises(ValueError, match="unknown to the stack other"):
        program["_uptime_tunnel"](settings, "other")


@pytest.mark.parametrize("value", [None, True, "on", [], {}, {"enabled": True}])
def test_uptime_page_needs_both_keys(
    monkeypatch: pytest.MonkeyPatch, value: Any
) -> None:
    settings = _settings(uptimePage=value, **REAL_SETTINGS)
    guard = _guard(monkeypatch)
    if value is None:
        assert _uptime_part(monkeypatch, "test", settings) == (None, {})
        return
    with pytest.raises(ValueError, match="only enabled and tunnelId"):
        _run(monkeypatch, settings, stack="test")
    with pytest.raises(guard.GuardInputError, match="only enabled and tunnelId"):
        _guard_config(guard, "rehearsal", settings)


@pytest.mark.parametrize(("stack", "layout"), [("prod", "main"), ("test", "rehearsal")])
def test_no_stack_can_publish_uptime_in_its_own_zone(
    monkeypatch: pytest.MonkeyPatch, stack: str, layout: str
) -> None:
    """The host has one address: the list of the public hosts does not know it."""
    settings = _settings(publicHosts=_public(hosts=["uptime"]), **REAL_SETTINGS)
    guard = _guard(monkeypatch)
    with pytest.raises(ValueError, match="publicHosts.hosts"):
        _run(monkeypatch, settings, stack=stack)
    with pytest.raises(guard.GuardInputError, match="publicHosts.hosts"):
        _guard_config(guard, layout, settings)


STATUS_NAMES = {"zt-app-status-page", "zt-dns-status-page"}


@pytest.mark.parametrize("public", [None, "on"])
def test_status_page_is_one_access_host_on_the_ingress_tunnel(
    monkeypatch: pytest.MonkeyPatch, public: str | None
) -> None:
    """The program and the guard agree, and the host has the admins policy only."""
    extra = {} if public is None else {"publicHosts": _public()}
    settings = _settings(statusPage={"enabled": True}, **extra, **REAL_SETTINGS)
    guard = _guard(monkeypatch)
    rec = _run(monkeypatch, settings, stack="test")
    apps = rec.of("ZeroTrustAccessApplication")
    app, node = apps["zt-app-status-page"], apps["zt-app-n-1"]
    host = f"status.{settings['zoneName']}"
    assert (app["name"], app["domain"]) == (host, host)
    same = set(app) - {"name", "domain", "opts", "policies"}
    assert {key: app[key] for key in same} == {key: node[key] for key in same}
    assert [p["id"].value for p in app["policies"]] == ["zt-policy-admins-id"]
    record = rec.of("DnsRecord")["zt-dns-status-page"]
    assert record["name"] == host
    assert record["content"].value == (
        "zt-tunnel-rehearsal-ingress-id.cfargotunnel.com"
    )
    (dependency,) = record["opts"]["depends_on"]
    assert dependency.name == "zt-app-status-page"
    configs = rec.of("ZeroTrustTunnelCloudflaredConfig")
    rules = configs["zt-config-rehearsal-ingress"]["config"]["ingresses"]
    origin = "http://status-page.status-page.svc.cluster.local:80"
    assert rules[-2:] == [
        {"hostname": host, "service": origin},
        {"service": "http_status:404"},
    ]
    assert len(rules) == (2 if public is None else 7)
    expected = guard.zero_trust_expected(_guard_config(guard, "rehearsal", settings))
    declared = {}
    for key, inputs in _declared(rec, guard).items():
        kind = next(k for k, token in _tokens(guard).items() if token == key[0])
        if _slot_value(kind, inputs) is not None:
            _set_slot(kind, inputs, guard.ZT_SLOT)
        declared[key] = inputs
    assert declared == {key: value.inputs for key, value in expected.items()}


@pytest.mark.parametrize(
    "missing",
    [
        {"accessIdentityProviderId": "REPLACE_WITH_I"},
        {"accessGithubTeam": "REPLACE_WITH_TEAM"},
        {"zoneId": "REPLACE_WITH_ZONE_ID"},
    ],
)
def test_status_page_has_no_route_without_access(
    monkeypatch: pytest.MonkeyPatch, missing: dict[str, str]
) -> None:
    settings = _settings(statusPage={"enabled": True}, **{**REAL_SETTINGS, **missing})
    guard = _guard(monkeypatch)
    rec = _run(monkeypatch, settings, stack="test")
    configs = rec.of("ZeroTrustTunnelCloudflaredConfig")
    rules = configs["zt-config-rehearsal-ingress"]["config"]["ingresses"]
    assert rules == [{"service": "http_status:404"}]
    expected = guard.zero_trust_expected(_guard_config(guard, "rehearsal", settings))
    key = (guard.ZT_TUNNEL_CONFIG_TYPE, "zt-config-rehearsal-ingress")
    assert expected[key].inputs["config"]["ingresses"] == rules
    assert not STATUS_NAMES & {name for _type, name in expected}


@pytest.mark.parametrize(
    "value", [None, {"enabled": False}, {"enabled": "true"}, {"enabled": 1}]
)
def test_status_page_is_off_unless_it_is_a_true_boolean(
    monkeypatch: pytest.MonkeyPatch, value: Any
) -> None:
    settings = _settings(statusPage=value, **REAL_SETTINGS)
    guard = _guard(monkeypatch)
    # The committed `false` of a stack is no reason to refuse the prod stack.
    rec = _run(monkeypatch, settings, stack="prod")
    names = {name for _kind, name, _kwargs in rec.resources}
    assert not STATUS_NAMES & names
    assert _guard_config(guard, "main", settings).status_page is False


@pytest.mark.parametrize(
    ("value", "stack", "layout", "message"),
    [
        ({"enabled": True}, "prod", "main", "only for the test cluster"),
        ("on", "test", "rehearsal", "object with only enabled"),
        ({}, "test", "rehearsal", "object with only enabled"),
        (
            {"teamDomain": "a.cloudflareaccess.com"},
            "test",
            "rehearsal",
            "object with only enabled",
        ),
        ({"enabled": True, "x": 1}, "test", "rehearsal", "object with only enabled"),
        ({"enabled": True, "teamDomain": 1}, "test", "rehearsal", "must be <team>"),
        ({"enabled": True, "teamDomain": ""}, "test", "rehearsal", "must be <team>"),
        (
            {"enabled": False, "teamDomain": "a.example"},
            "test",
            "rehearsal",
            "must be <team>",
        ),
        (
            {"enabled": True, "teamDomain": "a.cloudflareaccess.com.example"},
            "test",
            "rehearsal",
            "must be <team>",
        ),
    ],
)
def test_status_page_is_refused_by_the_program_and_the_guard(
    monkeypatch: pytest.MonkeyPatch, value: Any, stack: str, layout: str, message: str
) -> None:
    settings = _settings(statusPage=value, **REAL_SETTINGS)
    guard = _guard(monkeypatch)
    with pytest.raises(ValueError, match=message):
        _run(monkeypatch, settings, stack=stack)
    with pytest.raises(guard.GuardInputError, match=message):
        _guard_config(guard, layout, settings)


def test_status_rule_checks_the_login_with_the_audience_of_its_own_application(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The tag is the provider output, and the guard expects exactly this rule."""
    page = {"enabled": True, "teamDomain": "example-team.cloudflareaccess.com"}
    settings = _settings(statusPage=page, **REAL_SETTINGS)
    guard = _guard(monkeypatch)
    rec = _run(monkeypatch, settings, stack="test")
    configs = rec.of("ZeroTrustTunnelCloudflaredConfig")
    rules = configs["zt-config-rehearsal-ingress"]["config"]["ingresses"]
    login = rules[-2]["origin_request"]["access"]
    assert login["required"] is True
    assert login["team_name"] == "example-team"
    assert [tag.value for tag in login["aud_tags"]] == ["zt-app-status-page-aud"]
    assert rules[-1] == {"service": "http_status:404"}
    expected = guard.zero_trust_expected(_guard_config(guard, "rehearsal", settings))
    key = (guard.ZT_TUNNEL_CONFIG_TYPE, "zt-config-rehearsal-ingress")
    declared = _camel_inputs(rules)
    declared[-2]["originRequest"]["access"]["audTags"] = [guard.ZT_AUDIENCE_SLOT]
    assert expected[key].inputs["config"]["ingresses"] == declared


VIEW_NAMES = {"zt-app-cluster-view", "zt-dns-cluster-view"}
VIEW_TEAM = "example-team.cloudflareaccess.com"
CATCH_ALL = {"service": "http_status:404"}


def _view(**overrides: Any) -> dict[str, Any]:
    return {"enabled": True, "serve": True, "teamDomain": VIEW_TEAM} | overrides


@pytest.mark.parametrize("serve", [False, True])
@pytest.mark.parametrize(
    ("ci_stack", "layout"), [("prod", "main"), ("test", "rehearsal")]
)
def test_the_cluster_view_is_a_login_first_and_a_route_only_with_serve(
    monkeypatch: pytest.MonkeyPatch, ci_stack: str, layout: str, serve: bool
) -> None:
    """The program and the guard agree in both steps and in both clusters."""
    settings = _settings(clusterView=_view(serve=serve), **REAL_SETTINGS)
    guard = _guard(monkeypatch)
    rec = _run(monkeypatch, settings, stack=ci_stack)
    apps = rec.of("ZeroTrustAccessApplication")
    app, node = apps["zt-app-cluster-view"], apps["zt-app-n-1"]
    host = f"cluster.{settings['zoneName']}"
    assert (app["name"], app["domain"]) == (host, host)
    same = set(node) - {"name", "domain", "opts", "policies"}
    assert {key: app[key] for key in same} == {key: node[key] for key in same}
    assert set(app) - set(node) == {"oauth_configuration"}
    assert [p["id"].value for p in app["policies"]] == ["zt-policy-admins-id"]
    # A client of the agents may send the login only to the computer of the user.
    assert app["oauth_configuration"] == {
        "enabled": True,
        "dynamic_client_registration": {
            "enabled": True,
            "allow_any_on_localhost": True,
            "allow_any_on_loopback": True,
        },
        "grant": {"access_token_lifetime": "15m", "session_duration": "8h"},
    }
    record = rec.of("DnsRecord")["zt-dns-cluster-view"]
    assert record["content"].value == f"zt-tunnel-{layout}-ingress-id.cfargotunnel.com"
    (dependency,) = record["opts"]["depends_on"]
    assert dependency.name == "zt-app-cluster-view"
    configs = rec.of("ZeroTrustTunnelCloudflaredConfig")
    rules = configs[f"zt-config-{layout}-ingress"]["config"]["ingresses"]
    assert rules[-1] == CATCH_ALL
    assert len(rules) == (2 if serve else 1)
    declared = {key: item for key, item in _declared(rec, guard).items()}
    if serve:
        login = rules[0]["origin_request"]["access"]
        assert (login["required"], login["team_name"]) == (True, "example-team")
        assert [tag.value for tag in login["aud_tags"]] == ["zt-app-cluster-view-aud"]
        key = (guard.ZT_TUNNEL_CONFIG_TYPE, f"zt-config-{layout}-ingress")
        rule = declared[key]["config"]["ingresses"][0]
        rule["originRequest"]["access"]["audTags"] = [guard.ZT_VIEW_AUDIENCE_SLOT]
    for (token, _name), inputs in declared.items():
        kind = next(k for k, known in _tokens(guard).items() if known == token)
        if _slot_value(kind, inputs) is not None:
            _set_slot(kind, inputs, guard.ZT_SLOT)
    expected = guard.zero_trust_expected(_guard_config(guard, layout, settings))
    assert declared == {key: value.inputs for key, value in expected.items()}


def test_the_log_lines_are_a_path_of_the_view_with_the_same_login(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first match counts, so the path stands before the host as a whole."""
    settings = _settings(clusterView=_view(logs=True), **REAL_SETTINGS)
    guard = _guard(monkeypatch)
    rec = _run(monkeypatch, settings, stack="prod")
    configs = rec.of("ZeroTrustTunnelCloudflaredConfig")
    logs, view, last = configs["zt-config-main-ingress"]["config"]["ingresses"]
    assert (logs["path"], logs["service"]) == (
        guard.ZT_LOGS_PATH,
        guard.ZT_LOGS_SERVICE,
    )
    assert "path" not in view and last == CATCH_ALL
    assert logs["hostname"] == view["hostname"]
    assert logs["origin_request"] == view["origin_request"]
    assert logs["origin_request"]["access"]["required"] is True
    expected = guard.zero_trust_expected(_guard_config(guard, "main", settings))
    key = (guard.ZT_TUNNEL_CONFIG_TYPE, "zt-config-main-ingress")
    declared = _camel_inputs([logs, view, last])
    slots = (guard.ZT_LOGS_AUDIENCE_SLOT, guard.ZT_VIEW_AUDIENCE_SLOT)
    for rule, slot in zip(declared, slots, strict=False):
        rule["originRequest"]["access"]["audTags"] = [slot]
    assert expected[key].inputs["config"]["ingresses"] == declared


def test_only_the_cluster_view_has_the_login_for_agents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(
        statusPage={"enabled": True}, clusterView=_view(), **REAL_SETTINGS
    )
    rec = _run(monkeypatch, settings, stack="test")
    apps = rec.of("ZeroTrustAccessApplication")
    assert {n for n, app in apps.items() if "oauth_configuration" in app} == {
        "zt-app-cluster-view"
    }
    configs = rec.of("ZeroTrustTunnelCloudflaredConfig")
    rules = configs["zt-config-rehearsal-ingress"]["config"]["ingresses"]
    assert [rule.get("hostname", "").partition(".")[0] for rule in rules] == [
        "status",
        "cluster",
        "",
    ]


@pytest.mark.parametrize(
    "missing",
    [
        {"accessIdentityProviderId": "REPLACE_WITH_I"},
        {"accessGithubTeam": "REPLACE_WITH_TEAM"},
        {"zoneId": "REPLACE_WITH_ZONE_ID"},
    ],
)
def test_the_cluster_view_has_no_route_without_access(
    monkeypatch: pytest.MonkeyPatch, missing: dict[str, str]
) -> None:
    settings = _settings(clusterView=_view(), **{**REAL_SETTINGS, **missing})
    guard = _guard(monkeypatch)
    rec = _run(monkeypatch, settings, stack="test")
    configs = rec.of("ZeroTrustTunnelCloudflaredConfig")
    rules = configs["zt-config-rehearsal-ingress"]["config"]["ingresses"]
    assert rules == [CATCH_ALL]
    expected = guard.zero_trust_expected(_guard_config(guard, "rehearsal", settings))
    key = (guard.ZT_TUNNEL_CONFIG_TYPE, "zt-config-rehearsal-ingress")
    assert expected[key].inputs["config"]["ingresses"] == rules
    assert not VIEW_NAMES & {name for _type, name in expected}


@pytest.mark.parametrize(
    "value",
    [None, {"enabled": False}, _view(enabled=False, serve=False), {"enabled": "true"}],
)
def test_the_cluster_view_is_off_unless_it_is_a_true_boolean(
    monkeypatch: pytest.MonkeyPatch, value: Any
) -> None:
    settings = _settings(clusterView=value, **REAL_SETTINGS)
    guard = _guard(monkeypatch)
    rec = _run(monkeypatch, settings, stack="prod")
    assert not VIEW_NAMES & {name for _kind, name, _kwargs in rec.resources}
    config = _guard_config(guard, "main", settings)
    assert (config.view_access_team, config.view_serve) == (None, False)


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("on", "object with only enabled"),
        ({}, "object with only enabled"),
        ({"teamDomain": VIEW_TEAM}, "object with only enabled"),
        (_view(hosts=["x"]), "object with only enabled"),
        (_view(teamDomain=None), "clusterView requires teamDomain"),
        ({"enabled": True}, "clusterView requires teamDomain"),
        (_view(teamDomain="a.example"), "must be <team>"),
        (_view(enabled=False, teamDomain=1), "must be <team>"),
        (_view(enabled=False), "serve requires enabled"),
        (_view(enabled="true"), "serve requires enabled"),
        (_view(serve=False, logs=True), "logs requires serve"),
    ],
)
def test_the_cluster_view_is_refused_by_the_program_and_the_guard(
    monkeypatch: pytest.MonkeyPatch, value: Any, message: str
) -> None:
    settings = _settings(clusterView=value, **REAL_SETTINGS)
    guard = _guard(monkeypatch)
    with pytest.raises(ValueError, match=message):
        _run(monkeypatch, settings, stack="test")
    with pytest.raises(guard.GuardInputError, match=message):
        _guard_config(guard, "rehearsal", settings)


@pytest.mark.parametrize("mode", ["create", "existing", "all-same"])
@pytest.mark.parametrize(
    ("ci_stack", "layout"), [("prod", "main"), ("test", "rehearsal")]
)
def test_declared_resources_pass_the_zero_trust_content_check(
    monkeypatch: pytest.MonkeyPatch, ci_stack: str, layout: str, mode: str
) -> None:
    """The program's inputs and dependencies satisfy ``check_zero_trust``."""
    guard = _guard(monkeypatch)
    settings = _settings(**REAL_SETTINGS)
    rec = _run(monkeypatch, settings, stack=ci_stack)
    config = _guard_config(guard, layout, settings)

    def urn_of(token: str, name: str) -> str:
        return f"urn:pulumi:{ci_stack}::contabo-clusters::{token}::{name}"

    steps = []
    for kind, token in _tokens(guard).items():
        for name, kwargs in rec.of(kind).items():
            inputs = _camel_inputs(kwargs)
            state: dict[str, Any] = {"type": token, "inputs": inputs}
            op = "create"
            if mode == "all-same":
                # A later preview: every resource is unchanged and carries the
                # literal ids the program's references resolve to.
                op = "same"
                state["id"] = f"{name}-id"
            elif mode == "existing":
                # Tunnels and the policy already exist (their ids are the fake
                # ids the program's references resolve to); the rest updates.
                op = "update"
                if kind in ("ZeroTrustTunnelCloudflared", "ZeroTrustAccessPolicy"):
                    op = "same"
                    state["id"] = f"{name}-id"
            if mode == "create":
                if _slot_value(kind, inputs) is not None:
                    _set_slot(kind, inputs, guard.UNKNOWN_PLACEHOLDER)
                state.update(_depend(rec, guard, kind, kwargs, urn_of))
            steps.append({"op": op, "urn": urn_of(token, name), "newState": state})
    assert len(steps) == 3 + 3 + 1 + 2 + 2
    result = guard.check_zero_trust({"steps": steps}, config)
    assert result.ok, result.findings


# ----------------------------------------------- reference sites (review-time pin)

ZERO_TRUST_SOURCE = CLUSTERS_DIR / "_zero_trust.py"
KIND_TUNNEL = "ZeroTrustTunnelCloudflared"
KIND_POLICY = "ZeroTrustAccessPolicy"
STAND_IN_CONTENT = "f'{stand_in}.{TUNNEL_DOMAIN}'"
EXPECTED_SITES = {
    "ZeroTrustTunnelCloudflaredConfig": 1,
    "ZeroTrustAccessApplication": 1,
    "DnsRecord": 4,
}


def _constructor_kind(node: ast.AST) -> str | None:
    """Return ``X`` for a ``cloudflare.X(...)`` call, else None."""
    func = node.func if isinstance(node, ast.Call) else None
    if (
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
        and func.value.id == "cloudflare"
    ):
        return func.attr
    return None


def _is_id_of(node: ast.AST, var: str) -> bool:
    """Return True for exactly ``<var>.id``."""
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "id"
        and isinstance(node.value, ast.Name)
        and node.value.id == var
    )


def _is_const(node: ast.AST, value: object) -> bool:
    return isinstance(node, ast.Constant) and node.value == value


def _keyword(call: ast.Call, name: str) -> ast.AST | None:
    return next((kw.value for kw in call.keywords if kw.arg == name), None)


def _is_domain_format(node: ast.AST | None, var: str) -> bool:
    """Return True for exactly the ``Output.format`` of the tunnel id and domain."""
    if not (isinstance(node, ast.Call) and len(node.args) == 2 and not node.keywords):
        return False
    func, template, ref = node.func, node.args[0], node.args[1]
    return (
        ast.unparse(func) == "pulumi.Output.format"
        and isinstance(template, ast.BinOp)
        and isinstance(template.op, ast.Add)
        and _is_const(template.left, "{0}.")
        and isinstance(template.right, ast.Name)
        and template.right.id == "TUNNEL_DOMAIN"
        and _is_id_of(ref, var)
    )


def _is_policy_entry(node: ast.AST | None, var: str) -> bool:
    """Return True for exactly ``[{"id": <var>.id, "precedence": 1}]``."""
    if not (isinstance(node, ast.List) and len(node.elts) == 1):
        return False
    entry = node.elts[0]
    return (
        isinstance(entry, ast.Dict)
        and len(entry.keys) == 2
        and _is_const(entry.keys[0], "id")
        and _is_const(entry.keys[1], "precedence")
        and _is_id_of(entry.values[0], var)
        and _is_const(entry.values[1], 1)
    )


def _is_uptime_record(call: ast.Call) -> bool:
    """Return True for exactly the record of the uptime page.

    It is the one record that no output of this stack can name: the tunnel belongs to
    the other stack. So the host and the committed id are pinned instead.
    """
    name, host, content = (
        call.args[0],
        _keyword(call, "name"),
        _keyword(call, "content"),
    )
    return (
        _is_const(name, "zt-dns-uptime-page")
        and host is not None
        and ast.unparse(host) == "UPTIME_HOST"
        and content is not None
        and ast.unparse(content) == "f'{tunnel_id}.{TUNNEL_DOMAIN}'"
    )


def _site_problems(
    call: ast.Call, kind: str, tunnel: str, policy: str, function: str
) -> list[str]:
    """Return the problems of one reference site, by the constructor kind.

    ``_stand_in_record`` is the one site without a reference: its target is the
    committed tunnel id, which the guard compares as a literal.
    """
    if function == "_stand_in_record":
        content = _keyword(call, "content")
        ok = content is not None and ast.unparse(content) == STAND_IN_CONTENT
        return [] if ok else ["the stand-in record has another target"]
    if kind == "ZeroTrustTunnelCloudflaredConfig":
        ok = _is_id_of(_keyword(call, "tunnel_id"), tunnel)
    elif kind == "ZeroTrustAccessApplication":
        ok = _is_policy_entry(_keyword(call, "policies"), policy)
    elif not tunnel:
        ok = _is_uptime_record(call)
    else:
        ok = _is_domain_format(_keyword(call, "content"), tunnel)
    return [] if ok else [f"{kind} reference is not the pinned direct output"]


def _function_vars(function: ast.FunctionDef) -> tuple[str, str]:
    """Return the tunnel and policy names a function may reference.

    Each is a variable bound to the constructor result in the same function or
    a parameter named ``tunnel``/``policy`` (checked at its call site).
    """
    bound = {KIND_TUNNEL: "", KIND_POLICY: ""}
    for node in ast.walk(function):
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            kind = _constructor_kind(node.value)
            if kind in bound:
                bound[kind] = node.targets[0].id
    params = {arg.arg for arg in function.args.args}
    tunnel = bound[KIND_TUNNEL] or ("tunnel" if "tunnel" in params else "")
    policy = bound[KIND_POLICY] or ("policy" if "policy" in params else "")
    return tunnel, policy


def _declare_problems(tree: ast.Module) -> list[str]:
    """Pin how ``declare`` feeds the tunnel and policy to the access helper."""
    source = ast.unparse(tree)
    needed = (
        "policy = _access(stack, account_id, settings, provider)",
        "hosts[node] = _tunnel(",
        "for node, tunnel in hosts.items():",
        "node_app = _access_app(node, policy, account_id, settings, provider)",
        "_access_record(node, tunnel, node_app, settings, provider)",
        "ingress = _tunnel(",
        "_access_app(STATUS_KEY, policy, account_id, settings, provider)",
        "_ingress_rules(settings, public, uptime_rules, status_app, view_app, api_app)",
        "_public_rules(public, settings, api_app)",
        "_login_check(public['apiLogin']['teamDomain'], api_app)",
        "_public_records(ingress, public, settings, provider, api_app)",
        "_access_app(API_KEY, policy, account_id, settings, provider)",
        "depends_on=[api_app] if key == API_KEY and api_app is not None else []",
        "_view_rules(settings, view_app)",
        "view_app = _view_app(settings, policy, account_id, provider)",
        "_access_app(VIEW_KEY, policy, account_id, settings, provider)",
        "_login_check(settings['clusterView']['teamDomain'], app)",
        "_access_record(VIEW_KEY, ingress, view_app, settings, provider)",
        "_status_rule(settings, app)",
        "UPTIME_HOST = 'uptime.vilnacrm.com'",
        "uptime = _uptime_tunnel(settings, stack)",
        "uptime_rules = _uptime_rules(stack, uptime)",
        "_uptime_record(settings, stack, uptime, provider)",
        "'aud_tags': [app.aud]",
        "_access_record(STATUS_KEY, ingress, status_app, settings, provider)",
        "return tunnel",
        "_stand_in_record(key, public['standInTunnel'], settings, provider)",
    )
    problems = [f"missing {text!r}" for text in needed if text not in source]
    constants = [n for n in tree.body if isinstance(n, ast.Assign)]
    domain = [n for n in constants if ast.unparse(n.targets[0]) == "TUNNEL_DOMAIN"]
    if not domain or not _is_const(domain[0].value, "cfargotunnel.com"):
        problems.append("TUNNEL_DOMAIN is not the literal cfargotunnel.com")
    return problems


TRACKED_NAMES = frozenset(
    {
        "tunnel",
        "ingress",
        "policy",
        "hosts",
        "app",
        "node_app",
        "status_app",
        "view_app",
        "api_app",
        "cloudflare",
        "pulumi",
        "TUNNEL_DOMAIN",
    }
)
# (scope, name, kind, fingerprint) of every binding of a tracked name that
# ``_zero_trust.py`` may contain; anything else is a rebinding.
ALLOWED_BINDINGS = sorted(
    [
        ("<module>", "cloudflare", "alias", "pulumi_cloudflare"),
        ("<module>", "pulumi", "alias", "pulumi"),
        ("<module>", "TUNNEL_DOMAIN", "Assign", "'cfargotunnel.com'"),
        ("_tunnel", "tunnel", "Assign", "cloudflare.ZeroTrustTunnelCloudflared"),
        ("_access_app", "policy", "arg", ""),
        ("_view_app", "policy", "arg", ""),
        ("_api_app", "policy", "arg", ""),
        ("_access_record", "tunnel", "arg", ""),
        ("_access_record", "app", "arg", ""),
        ("_status_rule", "app", "arg", ""),
        ("_login_check", "app", "arg", ""),
        ("_view_rules", "app", "arg", ""),
        ("_ingress_rules", "app", "arg", ""),
        ("_ingress_rules", "view_app", "arg", ""),
        ("_ingress_rules", "api_app", "arg", ""),
        ("_public_rules", "api_app", "arg", ""),
        ("_public_records", "api_app", "arg", ""),
        ("_public_records", "tunnel", "arg", ""),
        ("declare", "ingress", "Assign", "_tunnel"),
        ("declare", "hosts", "Assign", "{}"),
        (
            "declare",
            "policy",
            "Assign",
            "_access(stack, account_id, settings, provider) if ready else None",
        ),
        (
            "declare",
            "status_app",
            "Assign",
            "_access_app(STATUS_KEY, policy, account_id, settings, provider) "
            "if status else None",
        ),
        ("declare", "view_app", "Assign", "_view_app"),
        ("declare", "api_app", "Assign", "_api_app"),
        ("declare", "node_app", "Assign", "_access_app"),
        ("declare", "tunnel", "For", "hosts.items()"),
    ]
)
FORBIDDEN_NAMES = frozenset(
    {
        "getattr", "setattr", "delattr", "exec", "eval", "compile", "importlib",
        "__import__", "__getitem__", "__dict__", "__setattr__", "__getattribute__",
        "globals", "locals", "vars", "type", "super",
    }
)  # fmt: skip
ALLOWED_PULUMI_ATTRIBUTES = frozenset({"ResourceOptions", "Output", "log"})
PINNED_CONSTRUCTORS = frozenset(
    {
        "ZeroTrustTunnelCloudflared",
        "ZeroTrustTunnelCloudflaredConfig",
        "ZeroTrustAccessPolicy",
        "ZeroTrustAccessApplication",
        "DnsRecord",
    }
)
PROTECTED_MODULES = frozenset({"_zero_trust", "cloudflare"})


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    return {
        child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)
    }


def _fingerprint(node: ast.AST) -> str:
    """Return what a binding is bound to: a call's callee or the expression."""
    if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
        return ast.unparse(node.value.func)
    if isinstance(node, ast.Assign):
        return ast.unparse(node.value)
    if isinstance(node, (ast.For, ast.AsyncFor)):
        return ast.unparse(node.iter)
    return ""


def _name_binding(
    node: ast.Name, parents: Mapping[ast.AST, ast.AST]
) -> tuple[str, str]:
    """Return the kind and fingerprint of a Name that is stored or deleted."""
    current: ast.AST = node
    while current in parents:
        current = parents[current]
        if isinstance(current, (ast.NamedExpr, ast.comprehension, ast.stmt)):
            return type(current).__name__, _fingerprint(current)
    return "Name", ""


def _bound_names(scope: ast.AST) -> list[tuple[str, str, str]]:
    """Return (name, kind, fingerprint) of every binding of a tracked name."""
    parents = _parents(scope)
    found: list[tuple[str, str, str]] = []
    for node in ast.walk(scope):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            found.append((node.id, *_name_binding(node, parents)))
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            found.extend((name, "Global", "") for name in node.names)
        elif isinstance(node, ast.arg):
            found.append((node.arg, "arg", ""))
        elif isinstance(node, ast.alias):
            found.append(((node.asname or node.name).split(".")[0], "alias", node.name))
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.ExceptHandler)):
            found.append((str(node.name), type(node).__name__, ""))
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)):
            found.append((str(node.name), "Match", ""))
        elif isinstance(node, ast.MatchMapping):
            found.append((str(node.rest), "Match", ""))
    return [item for item in found if item[0] in TRACKED_NAMES]


def _binding_problems(tree: ast.Module) -> list[str]:
    """Refuse any binding of a tracked name beyond the pinned ones."""
    actual = [
        ("<module>", *item)
        for statement in tree.body
        if not isinstance(statement, ast.FunctionDef)
        for item in _bound_names(statement)
    ]
    for function in (n for n in tree.body if isinstance(n, ast.FunctionDef)):
        actual.extend((function.name, *item) for item in _bound_names(function))
    if sorted(actual) == ALLOWED_BINDINGS:
        return []
    return [
        f"bindings of tracked names are {sorted(actual)}; expected {ALLOWED_BINDINGS}"
    ]


EXPECTED_RETURNS = {
    "_is_set": 1,
    "_protected": 1,
    "_tunnel": 1,
    "_access": 1,
    "_access_app": 1,
    "_access_record": 0,
    "_status_rule": 1,
    "_login_check": 1,
    "_view_rules": 2,
    "_check_team_domain": 0,
    "_check_view_switches": 0,
    "_view_enabled": 2,
    "_view_app": 2,
    "_uptime_object": 2,
    "_uptime_tunnel": 3,
    "_uptime_rules": 2,
    "_uptime_record": 1,
    "_hostname": 1,
    "_access_ready": 1,
    "_status_enabled": 3,
    "_public_object": 2,
    "_public_settings": 2,
    "_public_keys": 1,
    "_public_fqdn": 1,
    "_public_rules": 1,
    "_ingress_rules": 1,
    "_check_stand_in": 0,
    "_check_api_login": 1,
    "_check_test_hosts": 0,
    "_api_login": 1,
    "_api_app": 2,
    "_stand_in_rules": 2,
    "_public_records": 4,
    "_stand_in_record": 0,
    "_warn_ignored_public_hosts": 0,
    "endpoints": 1,
    "declare": 3,
}
ALLOWED_STORES = [("declare", "hosts[node]", "_tunnel")]


def _store_base(node: ast.AST) -> str | None:
    """Return the Name an attribute or subscript chain is rooted at."""
    while isinstance(node, (ast.Attribute, ast.Subscript)):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def _shape_problems(tree: ast.Module) -> list[str]:
    """Pin the number of returns per function and stores through tracked names."""
    functions = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    returns = {
        f.name: sum(isinstance(n, ast.Return) for n in ast.walk(f)) for f in functions
    }
    problems = []
    if returns != EXPECTED_RETURNS:
        problems.append(f"return counts are {returns}; expected {EXPECTED_RETURNS}")
    stores = []
    for function in functions:
        for node in ast.walk(function):
            targets = getattr(node, "targets", None) or [getattr(node, "target", None)]
            if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Delete)):
                stores.extend(
                    (function.name, ast.unparse(t), _fingerprint(node))
                    for target in targets
                    for t in ast.walk(target)
                    if isinstance(t, (ast.Attribute, ast.Subscript))
                    and _store_base(t) in TRACKED_NAMES
                )
    if stores != ALLOWED_STORES:
        problems.append(f"stores through tracked names are {stores}")
    return problems


def _forbidden_problems(tree: ast.Module) -> list[str]:
    """Refuse dynamic access and any ``pulumi`` use beyond the pinned ones."""
    problems = []
    for node in ast.walk(tree):
        name = node.id if isinstance(node, ast.Name) else getattr(node, "attr", None)
        if name in FORBIDDEN_NAMES:
            problems.append(f"{name} is not allowed")
        if isinstance(node, ast.Lambda):
            problems.append("a lambda is not allowed")
        if isinstance(node, ast.Attribute) and str(name).startswith("apply"):
            problems.append("an apply transform is not allowed")
        if (
            isinstance(node, ast.Attribute)
            and ast.unparse(node.value) == "pulumi.Output"
            and node.attr != "format"
        ):
            problems.append("only pulumi.Output.format is allowed")
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "pulumi"
            and node.attr not in ALLOWED_PULUMI_ATTRIBUTES | {"Output"}
        ):
            problems.append(f"pulumi.{node.attr} is not allowed")
    formats = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and ast.unparse(n.func) == "pulumi.Output.format"
    ]
    if len(formats) != 2:
        problems.append(
            f"expected two pulumi.Output.format calls, found {len(formats)}"
        )
    return problems


def reference_site_problems(source: str) -> list[str]:
    """Check every cross-resource reference of the program source.

    Config ``tunnel_id``, application ``policies[0].id`` and DNS ``content``
    must be the direct ``.id`` of a tunnel or policy of the same function (no
    ``.apply``, literal, f-string or other call), the number of sites must not
    change, no tracked name (``tunnel``, ``policy``, ``hosts``, ``pulumi``,
    ``cloudflare``, ``TUNNEL_DOMAIN``) may be rebound beyond the pinned
    bindings, and no dynamic access or other ``pulumi.Output`` call may appear.
    This is a best-effort lint, not a security boundary.
    """
    tree = ast.parse(source)
    problems = _declare_problems(tree)
    problems.extend(_binding_problems(tree))
    problems.extend(_shape_problems(tree))
    problems.extend(_forbidden_problems(tree))
    sites = dict.fromkeys(EXPECTED_SITES, 0)
    for function in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        tunnel, policy = _function_vars(function)
        for call in (n for n in ast.walk(function) if isinstance(n, ast.Call)):
            kind = _constructor_kind(call)
            if kind in sites:
                sites[kind] += 1
                problems.extend(
                    _site_problems(call, kind, tunnel, policy, function.name)
                )
    if sites != EXPECTED_SITES:
        problems.append(f"reference sites are {sites}; expected {EXPECTED_SITES}")
    return problems


def sibling_module_problems(source: str) -> list[str]:
    """Flag Zero Trust constructors and module tampering outside the program.

    No other module of ``pulumi/clusters`` may name a Zero Trust or DNS
    constructor, import ``_zero_trust`` other than as plain ``import
    _zero_trust``, or assign to / ``setattr`` an attribute of ``_zero_trust`` or
    ``cloudflare``.
    """
    problems = []
    tree = ast.parse(source)
    for node in ast.walk(tree):
        name = node.id if isinstance(node, ast.Name) else getattr(node, "attr", None)
        if isinstance(node, ast.alias):
            name = node.name.split(".")[-1]
        if name in PINNED_CONSTRUCTORS:
            problems.append(f"{name} is declared outside _zero_trust.py")
        problems.extend(_tampering(node))
    return problems


def _tampering(node: ast.AST) -> list[str]:
    """Return the problems of one node that rewrites a protected module."""
    targets: list[ast.AST] = []
    if isinstance(node, ast.Assign):
        targets = list(node.targets)
    elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
        targets = [node.target]
    elif isinstance(node, ast.Delete):
        targets = list(node.targets)
    found = [
        f"assigns to {ast.unparse(t)}"
        for target in targets
        for t in ast.walk(target)
        if isinstance(t, ast.Attribute) and ast.unparse(t.value) in PROTECTED_MODULES
    ]
    if isinstance(node, ast.Call) and ast.unparse(node.func) in {"setattr", "delattr"}:
        found.append("setattr/delattr is not allowed")
    if isinstance(node, ast.ImportFrom) and node.module == "_zero_trust":
        found.append("from _zero_trust import is not allowed")
    if isinstance(node, ast.alias) and node.name == "_zero_trust" and node.asname:
        found.append("_zero_trust must be imported without an alias")
    return found


def test_program_reference_sites_are_direct_same_stack_outputs() -> None:
    """Lint the program's three reference fields against careless changes.

    The guard accepts the unknown placeholder on create when the dependency
    info names the target, which cannot prove the applied value. This test is a
    best-effort lint against accidental or careless reference changes, not a
    security boundary: deliberate Python indirection defeats it. The boundaries
    are the runtime exact-match guard, ``same``-step detection on the next
    preview and the ``contabo-<env>`` environment approval after review of the
    whole diff (CODEOWNERS is a merge gate only).
    """
    source = ZERO_TRUST_SOURCE.read_text(encoding="utf-8")
    assert reference_site_problems(source) == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("tunnel_id=tunnel.id,", 'tunnel_id=tunnel.id.apply(lambda _: "x"),'),
        ("tunnel_id=tunnel.id,", 'tunnel_id="0f0f0f0f-0000-0000-0000-000000000000",'),
        ("tunnel_id=tunnel.id,", 'tunnel_id=f"{tunnel.id}",'),
        ("tunnel_id=tunnel.id,", "tunnel_id=str(tunnel.id),"),
        ("tunnel_id=tunnel.id,", "tunnel_id=other.id,"),
        ('"id": policy.id,', '"id": "0f0f0f0f-0000-0000-0000-000000000000",'),
        ('"id": policy.id,', '"id": policy.id.apply(lambda _: "x"),'),
        ('"id": policy.id,', '"id": other.id,'),
        ('"id": policy.id, "precedence": 1', '"id": policy.id, "precedence": 2'),
        (
            'policies=[{"id": policy.id',
            'policies=[{"id": "x", "decision": "bypass"}, {"id": policy.id',
        ),
        ('"{0}." + TUNNEL_DOMAIN, tunnel.id', '"{0}." + TUNNEL_DOMAIN, other.id'),
        (
            '"{0}." + TUNNEL_DOMAIN, tunnel.id',
            '"{0}." + TUNNEL_DOMAIN, tunnel.id.apply(lambda _: "x")',
        ),
        ('"{0}." + TUNNEL_DOMAIN', '"x.example.com"'),
        ('TUNNEL_DOMAIN = "cfargotunnel.com"', 'TUNNEL_DOMAIN = "example.com"'),
        ("policy = _access(", "policy = _other("),
        (
            "_access_record(node, tunnel, node_app,",
            "_access_record(node, node_app, tunnel,",
        ),
        ("STATUS_KEY, ingress, status_app,", "STATUS_KEY, status_app, ingress,"),
        ("_access_app(node, policy,", "_access_app(node, tunnel,"),
        ("[app.aud]", '["0f0f"]'),
        ("[app.aud]", "[app.aud, other.aud]"),
        ('f"{stand_in}.{TUNNEL_DOMAIN}"', 'f"{stand_in}.example.com"'),
        ('key, public["standInTunnel"],', 'key, "0f0f",'),
        (
            "uptime_rules, status_app, view_app, api_app)",
            "uptime_rules, policy, view_app, api_app)",
        ),
        (
            "uptime_rules, status_app, view_app, api_app)",
            "uptime_rules, status_app, status_app, api_app)",
        ),
        (
            "uptime_rules, status_app, view_app, api_app)",
            "uptime_rules, status_app, view_app, None)",
        ),
        ("settings, provider, api_app)", "settings, provider, None)"),
        ('["teamDomain"], api_app)', '["teamDomain"], view_app)'),
        ("_access_app(API_KEY, policy,", "_access_app(API_KEY, status_app,"),
        ("depends_on=[api_app] if", "depends_on=[] if"),
        ("VIEW_KEY, ingress, view_app,", "VIEW_KEY, view_app, ingress,"),
        ("{tunnel_id}.{TUNNEL_DOMAIN}", "{tunnel_id}.example.com"),
        ("name=UPTIME_HOST", 'name="www.vilnacrm.com"'),
        ('"zt-dns-uptime-page"', '"zt-dns-other"'),
        (
            "_uptime_record(settings, stack, uptime,",
            "_uptime_record(settings, stack, other,",
        ),
        ("VIEW_KEY, ingress, view_app,", "VIEW_KEY, ingress, status_app,"),
    ],
)
def test_program_reference_site_mutations_are_refused(old: str, new: str) -> None:
    source = ZERO_TRUST_SOURCE.read_text(encoding="utf-8")
    assert old in source
    assert reference_site_problems(source.replace(old, new, 1))


def test_program_reference_site_count_change_is_refused() -> None:
    source = ZERO_TRUST_SOURCE.read_text(encoding="utf-8")
    extra = (
        "\n\ndef _extra(tunnel: Any, account_id: str) -> None:\n"
        "    cloudflare.ZeroTrustTunnelCloudflaredConfig(\n"
        '        "x", account_id=account_id, tunnel_id=tunnel.id, config={}\n'
        "    )\n"
    )
    assert any("expected" in p for p in reference_site_problems(source + extra))


DOC = (
    '    """Declare the DNS record of one hostname, after its Access application."""\n'
)


@pytest.mark.parametrize(
    "insert",
    [
        'tunnel = ns(id=pulumi.Output.format("{1}", tunnel.id, "P"))',
        'policy = ns(id=getattr(policy.id, "app" + "ly")(f))',
        'policy = ns(id=pulumi.Output.all(policy.id, "P").__getitem__(1))',
        "tunnel: Any = other",
        "tunnel += other",
        "(tunnel := other)",
        "global tunnel",
        "nonlocal policy",
        "del policy",
        "for tunnel in others: pass",
        "with ctx() as policy: pass",
        "_ = [1 for tunnel in others]",
        "import other as tunnel",
        "def policy(): pass",
        "class tunnel: pass",
        "pulumi = other",
        "cloudflare = other",
        "hosts = other",
        "TUNNEL_DOMAIN = 'x'",
        "x = pulumi.Output.all(policy.id)",
        "x = pulumi.runtime",
        "x = vars(tunnel)",
        "x = tunnel.__dict__",
        "x = eval('1')",
        "x = importlib.import_module('x')",
        "setattr(tunnel, 'id', 1)",
        "x = exec",
    ],
)
def test_program_rebinding_and_dynamic_access_are_refused(insert: str) -> None:
    """Round 4: rebinding a tracked name or dynamic access cannot slip past."""
    source = ZERO_TRUST_SOURCE.read_text(encoding="utf-8")
    assert DOC in source
    mutated = source.replace(DOC, DOC + f"    {insert}\n", 1)
    assert reference_site_problems(mutated)


def test_program_rebinding_after_the_constructor_and_in_try_is_refused() -> None:
    source = ZERO_TRUST_SOURCE.read_text(encoding="utf-8")
    old = "    return tunnel\n"
    assert old in source
    after = source.replace(old, "    tunnel = other\n" + old, 1)
    assert reference_site_problems(after)
    handler = source.replace(
        old,
        "    try:\n        pass\n    except Exception as tunnel:\n        pass\n" + old,
        1,
    )
    assert reference_site_problems(handler)
    matched = source.replace(
        old, "    match 1:\n        case _ as tunnel:\n            pass\n" + old, 1
    )
    assert reference_site_problems(matched)
    star = source.replace(
        old, "    match 1:\n        case [*tunnel]:\n            pass\n" + old, 1
    )
    assert reference_site_problems(star)
    rest = source.replace(
        old, "    match 1:\n        case {**policy}:\n            pass\n" + old, 1
    )
    assert reference_site_problems(rest)


def test_program_second_output_format_is_refused() -> None:
    source = ZERO_TRUST_SOURCE.read_text(encoding="utf-8")
    mutated = source.replace(DOC, DOC + '    x = pulumi.Output.format("{0}", 1)\n', 1)
    assert any(
        "two pulumi.Output.format" in p for p in reference_site_problems(mutated)
    )


# The mail records (issue 774) are the one other site of a DNS record, exactly once. The
# guard compares each of them with the committed config, like every other record.
MAIL_SITE = {"_mail.py": ["DnsRecord is declared outside _zero_trust.py"]}
CLUSTER_MODULES = sorted(
    path for path in CLUSTERS_DIR.glob("*.py") if path.name != "_zero_trust.py"
)


@pytest.mark.parametrize("path", CLUSTER_MODULES, ids=lambda path: path.name)
def test_no_other_cluster_module_declares_zero_trust_or_dns_resources(
    path: Path,
) -> None:
    """Existing sites are pinned by count: none outside ``_zero_trust.py``."""
    problems = sibling_module_problems(path.read_text(encoding="utf-8"))
    assert problems == MAIL_SITE.get(path.name, [])


@pytest.mark.parametrize(
    "line",
    [
        "x = cloudflare.DnsRecord('a')",
        "x = cloudflare.ZeroTrustAccessPolicy('a')",
        "x = cloudflare.ZeroTrustAccessApplication('a')",
        "x = cloudflare.ZeroTrustTunnelCloudflared('a')",
        "x = cloudflare.ZeroTrustTunnelCloudflaredConfig('a')",
        "from pulumi_cloudflare import DnsRecord",
        "x = DnsRecord('a')",
        "_zero_trust.declare = other",
        "_zero_trust._access = other",
        "cloudflare.DnsRecord = other",
        "_zero_trust.declare += 1",
        "_zero_trust.declare: Any = other",
        "del _zero_trust.declare",
        "setattr(_zero_trust, 'declare', other)",
        "delattr(cloudflare, 'X')",
        "from _zero_trust import declare",
        "import _zero_trust as zt",
    ],
)
def test_sibling_module_mutations_are_refused(line: str) -> None:
    source = (CLUSTERS_DIR / "__main__.py").read_text(encoding="utf-8")
    assert sibling_module_problems(source + "\n" + line + "\n")


def test_program_store_through_tracked_name_and_early_return_are_refused() -> None:
    source = ZERO_TRUST_SOURCE.read_text(encoding="utf-8")
    old = "    return tunnel\n"
    assert old in source
    store = source.replace(
        old, "    hosts[node] = types.SimpleNamespace(id='x')\n" + old, 1
    )
    assert any("stores through" in p for p in reference_site_problems(store))
    attribute = source.replace(old, "    tunnel.id = 'x'\n" + old, 1)
    assert any("stores through" in p for p in reference_site_problems(attribute))
    early = source.replace(old, "    if node:\n        return other\n" + old, 1)
    assert any("return counts" in p for p in reference_site_problems(early))
    augmented = source.replace(old, "    hosts[node] += 1\n" + old, 1)
    assert reference_site_problems(augmented)
    deleted = source.replace(old, "    del hosts[node]\n" + old, 1)
    assert reference_site_problems(deleted)


# ------------------------------------------------ public hosts (issue 416, S3.10)

PUBLIC_NAMES = [
    "example.test",
    "www.example.test",
    "app.example.test",
    "flags.example.test",
]
OFREP = r"^/ofrep/v1/evaluate/flags(/[A-Za-z0-9][A-Za-z0-9._-]*)?$"


def _ingress_config(rec: Recorder) -> dict[str, Any]:
    configs = {
        k["tunnel_id"].value: k["config"]
        for k in rec.of("ZeroTrustTunnelCloudflaredConfig").values()
    }
    return configs["zt-tunnel-main-ingress-id"]


@pytest.mark.parametrize(
    "public",
    [
        None,
        {},
        {"enabled": False},
        {"enabled": False, "serve": False},
        {"enabled": "true"},
    ],
)
def test_public_hosts_off_keeps_the_catch_all_and_exports_nothing(
    monkeypatch: pytest.MonkeyPatch, public: Any
) -> None:
    extra = {} if public is None else {"publicHosts": public}
    rec = _run(monkeypatch, _settings(**extra))
    assert _ingress_config(rec) == {"ingresses": [{"service": "http_status:404"}]}
    assert not [n for n in rec.of("DnsRecord") if n.startswith("zt-dns-public")]
    assert "publicHosts" not in rec.exports


def test_enabled_and_serving_declares_rules_in_order_and_four_records(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run(monkeypatch, _settings(publicHosts=_public()))
    catch = {"service": "http_status:404"}
    assert _ingress_config(rec) == {
        "ingresses": [
            {"hostname": "example.test", "service": EDGE},
            {"hostname": "www.example.test", "service": EDGE},
            {"hostname": "app.example.test", "service": EDGE},
            {"hostname": "flags.example.test", "path": OFREP, "service": EDGE},
            {"hostname": "flags.example.test", **catch},
            catch,
        ]
    }
    records = rec.of("DnsRecord")
    keys = ["apex", "www", "app", "flags"]
    assert [records[f"zt-dns-public-{k}"]["name"] for k in keys] == PUBLIC_NAMES
    for key in keys:
        record = records[f"zt-dns-public-{key}"]
        assert record["type"] == "CNAME"
        assert record["ttl"] == 1
        assert record["proxied"] is True
        assert record["zone_id"] == "zone-1"
        assert record["content"].value == "zt-tunnel-main-ingress-id.cfargotunnel.com"
        assert record["opts"]["protect"] is True
        assert record["opts"]["retain_on_delete"] is True
        assert "import_" not in record["opts"]
        assert record["opts"]["depends_on"] == []
    assert rec.exports["publicHosts"] == PUBLIC_NAMES
    assert not any(h.startswith("kube-") for h in PUBLIC_NAMES)
    assert rec.warnings == []


def test_no_public_rule_targets_the_api_or_a_host_tunnel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run(monkeypatch, _settings(publicHosts=_public()))
    for rule in _ingress_config(rec)["ingresses"]:
        assert "6443" not in rule["service"]
        assert not rule.get("hostname", "").startswith("kube-")
    for kwargs in rec.of("ZeroTrustTunnelCloudflaredConfig").values():
        if kwargs["tunnel_id"].value != "zt-tunnel-main-ingress-id":
            hostnames = [r.get("hostname", "") for r in kwargs["config"]["ingresses"]]
            assert not set(hostnames) & set(PUBLIC_NAMES)


def test_serve_false_keeps_records_and_the_catch_all_only_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run(monkeypatch, _settings(publicHosts=_public(serve=False)))
    assert _ingress_config(rec) == {"ingresses": [{"service": "http_status:404"}]}
    assert len([n for n in rec.of("DnsRecord") if n.startswith("zt-dns-public")]) == 4
    assert rec.exports["publicHosts"] == PUBLIC_NAMES


def test_serve_without_enabled_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="requires enabled"):
        _run(monkeypatch, _settings(publicHosts=_public(enabled=False)))


@pytest.mark.parametrize(
    "extra", [{"host": ["apex"]}, {"importIds": {}}, {"Hosts": ["apex"]}, {"x": 1}]
)
@pytest.mark.parametrize("enabled", [True, False])
def test_unknown_public_hosts_keys_raise_even_while_off(
    monkeypatch: pytest.MonkeyPatch, extra: dict[str, Any], enabled: bool
) -> None:
    public = _public(enabled=enabled, serve=False, **extra)
    with pytest.raises(ValueError, match="unknown keys"):
        _run(monkeypatch, _settings(publicHosts=public))


@pytest.mark.parametrize("serve", [True, False])
def test_hosts_are_required_when_enabled(
    monkeypatch: pytest.MonkeyPatch, serve: bool
) -> None:
    public = _public(serve=serve)
    del public["hosts"]
    with pytest.raises(ValueError, match="publicHosts.hosts"):
        _run(monkeypatch, _settings(publicHosts=public))


def test_wrong_hosts_raise_before_any_resource_uses_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without the id of the zone no record reads the list, so the settings must."""
    public = _public(serve=False, hosts=["typo"])
    with pytest.raises(ValueError, match="publicHosts.hosts"):
        _run(monkeypatch, _settings(publicHosts=public, zoneId="REPLACE_WITH_ZONE_ID"))


def test_records_carry_no_import_option(monkeypatch: pytest.MonkeyPatch) -> None:
    rec = _run(monkeypatch, _settings(publicHosts=_public()))
    for kwargs in rec.of("DnsRecord").values():
        assert "import_" not in kwargs["opts"]


@pytest.mark.parametrize(
    "service",
    [
        None,
        "",
        "http://traefik.edge.svc.cluster.local:8080",
        "http://traefik.edge.svc.cluster.local:9000",
        "http://traefik.edge.svc.cluster.local:80/",
        "http://user@traefik.edge.svc.cluster.local:80",
        "http://traefik.other.svc.cluster.local:80",
        "http://other.edge.svc.cluster.local:80",
        "http://kubernetes.default.svc:443",
        "tcp://127.0.0.1:6443",
        "https://traefik.edge.svc.cluster.local:443",
    ],
)
def test_bad_edge_service_raises_when_serving(
    monkeypatch: pytest.MonkeyPatch, service: Any
) -> None:
    with pytest.raises(ValueError, match="edgeService"):
        _run(monkeypatch, _settings(publicHosts=_public(edgeService=service)))


def test_edge_service_is_not_checked_without_serve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run(
        monkeypatch, _settings(publicHosts=_public(serve=False, edgeService="x"))
    )
    assert rec.exports["publicHosts"] == PUBLIC_NAMES


def test_placeholder_zone_declares_rules_only_and_warns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run(
        monkeypatch,
        _settings(zoneId="REPLACE_WITH_ZONE_ID", publicHosts=_public()),
    )
    assert len(_ingress_config(rec)["ingresses"]) == 6
    assert rec.of("DnsRecord") == {}
    assert "publicHosts" not in rec.exports
    assert any("publicHosts" in w for w in rec.warnings)
    assert len(rec.warnings) == 2


def test_public_records_need_only_the_zone_id(monkeypatch: pytest.MonkeyPatch) -> None:
    rec = _run(
        monkeypatch,
        _settings(
            accessIdentityProviderId="REPLACE_WITH_IDP_ID", publicHosts=_public()
        ),
    )
    assert set(rec.of("DnsRecord")) == {
        f"zt-dns-public-{k}" for k in ("apex", "www", "app", "flags")
    }
    assert rec.of("ZeroTrustAccessApplication") == {}
    assert rec.exports["publicHosts"] == PUBLIC_NAMES


@pytest.mark.parametrize(
    "path",
    [
        "/ofrep/v1/evaluate/flags",
        "/ofrep/v1/evaluate/flags/new-checkout",
        "/ofrep/v1/evaluate/flags/a.b_c-1",
    ],
)
def test_flags_regex_accepts_ofrep_paths(path: str) -> None:
    assert re.fullmatch(OFREP, path)


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/ofrep/v1/evaluate/flags/..",
        "/ofrep/v1/evaluate/flags/.",
        "/ofrep/v1/flags",
        "/admin",
        "//ofrep/v1/evaluate/flags",
        "/OFREP/v1/evaluate/flags",
        "/ofrep/v1/evaluate/flags/",
        "/ofrep/v1/evaluate/flags/a/b",
        "/ofrep/v1/evaluate/flags\n/x",
    ],
)
def test_flags_regex_rejects_other_paths(path: str) -> None:
    assert not re.fullmatch(OFREP, path)
    assert not re.search(OFREP, path)


def test_program_regex_is_the_tested_regex(monkeypatch: pytest.MonkeyPatch) -> None:
    rec = _run(monkeypatch, _settings(publicHosts=_public()))
    paths = [r["path"] for r in _ingress_config(rec)["ingresses"] if "path" in r]
    assert paths == [OFREP]


def test_flags_not_found_rule_precedes_the_catch_all(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run(monkeypatch, _settings(publicHosts=_public()))
    rules = _ingress_config(rec)["ingresses"]
    assert rules[-2] == {"hostname": "flags.example.test", "service": "http_status:404"}
    assert rules[-1] == {"service": "http_status:404"}


def test_guard_ofrep_path_matches_the_program(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _run(monkeypatch, _settings(publicHosts=_public()))  # loads the fake SDK first
    scripts = str(Path(__file__).resolve().parents[2] / "scripts")
    sys.path.insert(0, scripts)
    sys.path.insert(0, str(CLUSTERS_DIR))
    try:
        import _zero_trust  # noqa: PLC0415
        import contabo_preapply_guard as guard  # noqa: PLC0415
    finally:
        sys.path.remove(scripts)
        sys.path.remove(str(CLUSTERS_DIR))
    assert guard.OFREP_PATH == _zero_trust.OFREP_PATH == OFREP
    assert guard.EDGE_SERVICES == _zero_trust.EDGE_SERVICES


@pytest.mark.parametrize(
    ("public", "needle"),
    [
        ("on", "publicHosts must be an object"),
        (["x"], "publicHosts must be an object"),
        (7, "publicHosts must be an object"),
    ],
)
def test_wrong_typed_public_hosts_settings_raise(
    monkeypatch: pytest.MonkeyPatch, public: Any, needle: str
) -> None:
    with pytest.raises(ValueError, match=needle):
        _run(monkeypatch, _settings(publicHosts=public))


@pytest.mark.parametrize("zero_trust", [None, {}, {"enabled": False}])
def test_public_hosts_enabled_without_zero_trust_warns_and_declares_nothing(
    monkeypatch: pytest.MonkeyPatch, zero_trust: Any
) -> None:
    settings = {**(zero_trust or {}), "publicHosts": _public()}
    rec = _run(monkeypatch, settings)
    assert rec.of("ZeroTrustTunnelCloudflared") == {}
    (warning,) = rec.warnings
    assert "publicHosts is ignored" in warning


def test_no_warning_when_both_are_off(monkeypatch: pytest.MonkeyPatch) -> None:
    for zero_trust in (None, {"publicHosts": {"enabled": False}}, {"publicHosts": "x"}):
        assert _run(monkeypatch, zero_trust).warnings == []


def test_placeholder_idp_still_declares_public_records_and_says_admin_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run(
        monkeypatch,
        _settings(
            accessIdentityProviderId="REPLACE_WITH_IDP_ID", publicHosts=_public()
        ),
    )
    names = sorted(rec.of("DnsRecord"))
    assert names == [f"zt-dns-public-{key}" for key in ("apex", "app", "flags", "www")]
    assert rec.of("ZeroTrustAccessApplication") == {}
    (warning,) = rec.warnings
    assert "admin (kube-<node>) DNS" in warning


@pytest.mark.parametrize("hosts", [None, ["apex", "www", "app"], ["api", "shadow-api"]])
@pytest.mark.parametrize("mode", ["create", "existing"])
def test_public_hosts_pass_the_zero_trust_content_check(
    monkeypatch: pytest.MonkeyPatch, mode: str, hosts: list[str] | None
) -> None:
    """Public records and rules satisfy ``check_zero_trust`` with their refs."""
    guard = _guard(monkeypatch)
    extra = {} if hosts is None else {"hosts": hosts}
    settings = _settings(publicHosts=_public(**extra), **REAL_SETTINGS)
    # The host api is without a login only in prod.
    ci_stack, layout = (
        ("prod", "main") if "api" in (hosts or []) else ("test", "rehearsal")
    )
    rec = _run(monkeypatch, settings, stack=ci_stack)
    config = _guard_config(guard, layout, settings)

    def urn_of(token: str, name: str) -> str:
        return f"urn:pulumi:{ci_stack}::contabo-clusters::{token}::{name}"

    steps = []
    for kind, token in _tokens(guard).items():
        for name, kwargs in rec.of(kind).items():
            inputs = _camel_inputs(kwargs)
            state: dict[str, Any] = {"type": token, "inputs": inputs}
            op = "create"
            if mode == "existing":
                op = "update"
                if kind in ("ZeroTrustTunnelCloudflared", "ZeroTrustAccessPolicy"):
                    op = "same"
                    state["id"] = f"{name}-id"
            else:
                if _slot_value(kind, inputs) is not None:
                    _set_slot(kind, inputs, guard.UNKNOWN_PLACEHOLDER)
                state.update(_depend(rec, guard, kind, kwargs, urn_of))
            steps.append({"op": op, "urn": urn_of(token, name), "newState": state})
    records = [s for s in steps if s["urn"].split("::")[-1].startswith("zt-dns-public")]
    assert len(records) == (4 if hosts is None else len(hosts))
    result = guard.check_zero_trust({"steps": steps}, config)
    assert result.ok, result.findings
    # A flags record the committed config does not declare is refused.
    if hosts is not None:
        extra_step = {
            **records[0],
            "urn": urn_of(guard.DNS_RECORD_TYPE, "zt-dns-public-flags"),
        }
        refused = guard.check_zero_trust({"steps": [*steps, extra_step]}, config)
        assert not refused.ok


def test_hosts_subset_serves_apex_www_app_and_declares_no_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-WEB: flags waits for S9.6, so the owner can list only three hosts."""
    rec = _run(
        monkeypatch,
        _settings(publicHosts=_public(hosts=["app", "apex", "www"])),
    )
    assert _ingress_config(rec) == {
        "ingresses": [
            {"hostname": "example.test", "service": EDGE},
            {"hostname": "www.example.test", "service": EDGE},
            {"hostname": "app.example.test", "service": EDGE},
            {"service": "http_status:404"},
        ]
    }
    assert sorted(n for n in rec.of("DnsRecord") if "public" in n) == [
        "zt-dns-public-apex",
        "zt-dns-public-app",
        "zt-dns-public-www",
    ]
    assert rec.exports["publicHosts"] == PUBLIC_NAMES[:3]


def test_hosts_api_and_shadow_api_go_to_the_edge_before_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S3.7: whole hosts to the edge service, in the order that the guard expects."""
    hosts = ["flags", "shadow-api", "api"]
    rec = _run(monkeypatch, _settings(publicHosts=_public(hosts=hosts)))
    assert _ingress_config(rec)["ingresses"] == [
        {"hostname": "api.example.test", "service": EDGE},
        {"hostname": "shadow-api.example.test", "service": EDGE},
        {"hostname": "flags.example.test", "path": OFREP, "service": EDGE},
        {"hostname": "flags.example.test", "service": "http_status:404"},
        {"service": "http_status:404"},
    ]
    names = ["api.example.test", "shadow-api.example.test", "flags.example.test"]
    assert rec.exports["publicHosts"] == names


def test_hosts_flags_only_declares_the_flags_record_and_rules(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run(monkeypatch, _settings(publicHosts=_public(hosts=["flags"])))
    assert [r.get("hostname") for r in _ingress_config(rec)["ingresses"]] == [
        "flags.example.test",
        "flags.example.test",
        None,
    ]
    assert [n for n in rec.of("DnsRecord") if "public" in n] == ["zt-dns-public-flags"]


@pytest.mark.parametrize(
    "hosts", [[], "apex", ["apex", "apex"], ["apex", "mail"], [1], [["apex"]], {}]
)
def test_hosts_must_be_a_unique_non_empty_list_of_known_keys(
    monkeypatch: pytest.MonkeyPatch, hosts: Any
) -> None:
    with pytest.raises(ValueError, match="publicHosts.hosts"):
        _run(monkeypatch, _settings(publicHosts=_public(hosts=hosts)))


# ------------------------------------------- the login of the host api in test (S16.5)


def _api_public(**overrides: Any) -> dict[str, Any]:
    login = {"enabled": True, "teamDomain": VIEW_TEAM}
    return _public(hosts=["apex", "api"], apiLogin=login) | overrides


@pytest.mark.parametrize("serve", [True, False])
def test_the_host_api_of_test_is_behind_the_login(
    monkeypatch: pytest.MonkeyPatch, serve: bool
) -> None:
    """Application first, then the record; the connector checks the login as well."""
    settings = _settings(publicHosts=_api_public(serve=serve), **REAL_SETTINGS)
    guard = _guard(monkeypatch)
    rec = _run(monkeypatch, settings, stack="test")
    apps = rec.of("ZeroTrustAccessApplication")
    app, node = apps["zt-app-api"], apps["zt-app-n-1"]
    assert (app["name"], app["domain"]) == ("api.example.test", "api.example.test")
    same = set(node) - {"name", "domain", "opts", "policies"}
    assert set(app) == set(node)
    assert {key: app[key] for key in same} == {key: node[key] for key in same}
    records = rec.of("DnsRecord")
    assert "zt-dns-api" not in records
    (dependency,) = records["zt-dns-public-api"]["opts"]["depends_on"]
    assert dependency.name == "zt-app-api"
    assert records["zt-dns-public-apex"]["opts"]["depends_on"] == []
    expected = guard.zero_trust_expected(_guard_config(guard, "rehearsal", settings))
    configs = rec.of("ZeroTrustTunnelCloudflaredConfig")
    rules = configs["zt-config-rehearsal-ingress"]["config"]["ingresses"]
    declared = _camel_inputs(rules)
    if serve:
        login = rules[1]["origin_request"]["access"]
        assert (login["required"], login["team_name"]) == (True, "example-team")
        assert [tag.value for tag in login["aud_tags"]] == ["zt-app-api-aud"]
        access = declared[1]["originRequest"]["access"]
        access["audTags"] = [guard.ZT_API_AUDIENCE_SLOT]
        assert "originRequest" not in declared[0]
    key = (guard.ZT_TUNNEL_CONFIG_TYPE, "zt-config-rehearsal-ingress")
    assert expected[key].inputs["config"]["ingresses"] == declared
    names = {name for kind in _tokens(guard) for name in rec.of(kind)}
    assert {name for _type, name in expected} == names


def test_the_login_of_the_api_exists_before_its_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first of the two changes: an application, and neither record nor rule."""
    settings = _settings(publicHosts=_api_public(hosts=["apex"]), **REAL_SETTINGS)
    guard = _guard(monkeypatch)
    rec = _run(monkeypatch, settings, stack="test")
    assert "zt-app-api" in rec.of("ZeroTrustAccessApplication")
    assert "zt-dns-public-api" not in rec.of("DnsRecord")
    expected = guard.zero_trust_expected(_guard_config(guard, "rehearsal", settings))
    _assert_same_resources(guard, rec, expected)


def test_the_stand_in_never_opens_the_api_of_test(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The lost name has no login, so it gets no rule while the name of test has one."""
    settings = _settings(
        publicHosts=_api_public(standInFor="vilnacrm.com"), **REAL_SETTINGS
    )
    guard = _guard(monkeypatch)
    rec = _run(monkeypatch, settings, stack="test")
    configs = rec.of("ZeroTrustTunnelCloudflaredConfig")
    rules = configs["zt-config-rehearsal-ingress"]["config"]["ingresses"]
    hosts = [rule.get("hostname") for rule in rules]
    assert hosts == ["example.test", "api.example.test", "vilnacrm.com", None]
    expected = guard.zero_trust_expected(_guard_config(guard, "rehearsal", settings))
    key = (guard.ZT_TUNNEL_CONFIG_TYPE, "zt-config-rehearsal-ingress")
    ingresses = expected[key].inputs["config"]["ingresses"]
    assert [rule.get("hostname") for rule in ingresses] == hosts


@pytest.mark.parametrize(
    ("ci_stack", "layout", "public", "message"),
    [
        ("test", "rehearsal", {"apiLogin": None}, "only with apiLogin"),
        (
            "test",
            "rehearsal",
            {"apiLogin": {"enabled": False, "teamDomain": VIEW_TEAM}},
            "only with apiLogin",
        ),
        (
            "test",
            "rehearsal",
            {"apiLogin": {"enabled": "true", "teamDomain": VIEW_TEAM}},
            "only with apiLogin",
        ),
        ("test", "rehearsal", {"apiLogin": True}, "object with only"),
        ("test", "rehearsal", {"apiLogin": {"enabled": True}}, "object with only"),
        (
            "test",
            "rehearsal",
            {"apiLogin": {"enabled": True, "teamDomain": None}},
            "teamDomain",
        ),
        (
            "test",
            "rehearsal",
            {"apiLogin": {"enabled": True, "teamDomain": "login.example.com"}},
            "must be <team>",
        ),
        ("test", "rehearsal", {"hosts": ["api", "shadow-api"]}, "not name shadow-api"),
        (
            "test",
            "rehearsal",
            {"hosts": ["shadow-api"], "apiLogin": None, "serve": False},
            "not name shadow-api",
        ),
        ("prod", "main", {}, "only for the test cluster"),
        # The shape counts while everything is off as well.
        ("prod", "main", {"enabled": False, "serve": False}, "only for the test"),
    ],
)
def test_the_host_api_without_its_login_is_refused(
    monkeypatch: pytest.MonkeyPatch,
    ci_stack: str,
    layout: str,
    public: dict[str, Any],
    message: str,
) -> None:
    settings = _settings(publicHosts=_api_public(**public), **REAL_SETTINGS)
    guard = _guard(monkeypatch)
    with pytest.raises(ValueError, match=message):
        _run(monkeypatch, settings, stack=ci_stack)
    with pytest.raises(guard.GuardInputError, match=message):
        _guard_config(guard, layout, settings)


@pytest.mark.parametrize(
    "key", ["zoneId", "accessIdentityProviderId", "accessGithubTeam"]
)
def test_the_host_api_needs_a_complete_access_configuration(
    monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    settings = _settings(
        publicHosts=_api_public(), **{**REAL_SETTINGS, key: "REPLACE_WITH_X"}
    )
    guard = _guard(monkeypatch)
    with pytest.raises(ValueError, match="complete Access"):
        _run(monkeypatch, settings, stack="test")
    with pytest.raises(guard.GuardInputError, match="complete Access"):
        _guard_config(guard, "rehearsal", settings)


# ----------------------------------------------------- loss of the prod site (645)

LOST_ZONE = "vilnacrm.com"
PAGES = ["apex", "www", "app"]


def test_stand_in_tunnel_answers_the_prod_names_with_its_own_host_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    public = _public(hosts=[*PAGES, "flags"], standInFor=LOST_ZONE)
    rec = _run(monkeypatch, _settings(publicHosts=public), stack="rehearsal")
    rules = rec.of("ZeroTrustTunnelCloudflaredConfig")["zt-config-rehearsal-ingress"][
        "config"
    ]["ingresses"]
    assert rules[-4:] == [
        {
            "hostname": f"{label}{LOST_ZONE}",
            "service": EDGE,
            "origin_request": {"http_host_header": f"{label}example.test"},
        }
        for label in ("", "www.", "app.")
    ] + [{"service": "http_status:404"}]
    # Only the rules change: no record of the lost zone belongs to this stack.
    assert rec.exports["publicHosts"] == PUBLIC_NAMES


def test_stand_in_records_keep_their_names_and_point_to_the_other_tunnel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    normal = _run(monkeypatch, _settings(publicHosts=_public(hosts=PAGES)))
    public = _public(hosts=PAGES, standInTunnel=REAL_ID)
    switched = _run(monkeypatch, _settings(publicHosts=public))
    before, after = normal.of("DnsRecord"), switched.of("DnsRecord")
    assert set(before) == set(after)
    for name, kwargs in after.items():
        if not name.startswith("zt-dns-public-"):
            continue
        assert kwargs["content"] == f"{REAL_ID}.cfargotunnel.com"
        assert {k: v for k, v in kwargs.items() if k not in ("content", "opts")} == {
            k: v for k, v in before[name].items() if k not in ("content", "opts")
        }
    assert switched.exports["publicHosts"] == PUBLIC_NAMES[:3]
    assert sum("points to the stand-in tunnel" in w for w in switched.warnings) == 3
    assert normal.warnings == []


@pytest.mark.parametrize(
    ("stack", "extra"),
    [
        ("main", {"standInFor": LOST_ZONE}),
        ("rehearsal", {"standInFor": "example.com"}),
        ("rehearsal", {"standInFor": [LOST_ZONE]}),
        ("rehearsal", {"standInFor": ""}),
        ("rehearsal", {"standInTunnel": REAL_ID}),
        ("main", {"standInTunnel": f"{REAL_ID}.cfargotunnel.com"}),
        ("main", {"standInTunnel": REAL_ID.upper()}),
        ("main", {"standInTunnel": f"{REAL_ID}\n"}),
        ("main", {"standInTunnel": 7}),
        ("main", {"standInTunnel": ""}),
    ],
)
@pytest.mark.parametrize("enabled", [True, False])
def test_stand_in_values_are_refused_by_the_program_and_the_guard(
    monkeypatch: pytest.MonkeyPatch, stack: str, extra: dict[str, Any], enabled: bool
) -> None:
    guard = _guard(monkeypatch)
    settings = _settings(
        publicHosts=_public(hosts=PAGES, enabled=enabled, serve=enabled, **extra),
        **REAL_SETTINGS,
    )
    with pytest.raises(ValueError, match="standIn"):
        _run(monkeypatch, settings, stack=stack)
    with pytest.raises(guard.GuardInputError, match="standIn"):
        _guard_config(guard, stack, settings)


@pytest.mark.parametrize(
    ("layout", "extra"),
    [("main", {"standInTunnel": REAL_ID}), ("rehearsal", {"standInFor": LOST_ZONE})],
)
def test_stand_in_passes_the_content_check_only_as_committed(
    monkeypatch: pytest.MonkeyPatch, layout: str, extra: dict[str, Any]
) -> None:
    """The switch is an update in place, and the same plan fails without the commit."""
    guard = _guard(monkeypatch)
    settings = _settings(publicHosts=_public(hosts=PAGES, **extra), **REAL_SETTINGS)
    rec = _run(monkeypatch, settings, stack=layout)
    steps = []
    for (token, name), inputs in _declared(rec, guard).items():
        same = token in (guard.ZT_TUNNEL_TYPE, guard.ZT_ACCESS_POLICY_TYPE)
        state: dict[str, Any] = {"type": token, "inputs": inputs}
        if same:
            state["id"] = f"{name}-id"
        steps.append(
            {
                "op": "same" if same else "update",
                "urn": f"urn:pulumi:{layout}::contabo-clusters::{token}::{name}",
                "newState": state,
            }
        )
    config = _guard_config(guard, layout, settings)
    result = guard.check_zero_trust({"steps": steps}, config)
    assert result.ok, result.findings
    normal = _settings(publicHosts=_public(hosts=PAGES), **REAL_SETTINGS)
    refused = guard.check_zero_trust(
        {"steps": steps}, _guard_config(guard, layout, normal)
    )
    assert not refused.ok
