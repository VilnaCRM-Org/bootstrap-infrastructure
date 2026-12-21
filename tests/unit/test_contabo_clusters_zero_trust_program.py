"""Unit tests for the Zero Trust part of the clusters program (issue 751, B1).

``pulumi/clusters/__main__.py`` is executed from its real path against fake
``pulumi``, ``pulumi_contabo`` and ``pulumi_cloudflare`` modules that record
every declared resource. No provider, network or credential is involved.
"""

from __future__ import annotations

import json
import runpy
import sys
import types
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

CLUSTERS_DIR = Path(__file__).resolve().parents[2] / "pulumi" / "clusters"
ACCOUNT = "fb15399f7f93bedd6ccff4e5b0f27f43"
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
    for kind in ("Provider", "R2Bucket", "R2BucketLifecycle", *ZERO_TRUST_KINDS):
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


def test_declared_resources_pass_the_pre_apply_guard(
    monkeypatch: pytest.MonkeyPatch,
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
    rec = _run(monkeypatch, _settings())
    steps = []
    for kind, token in tokens.items():
        for name, kwargs in rec.of(kind).items():
            inputs = {
                key: getattr(value, "value", value)
                for key, value in kwargs.items()
                if key in ("type", "proxied", "content")
            }
            steps.append(
                {
                    "op": "create",
                    "urn": f"urn:pulumi:main::contabo-clusters::{token}::{name}",
                    "newState": {
                        "type": token,
                        "protect": kwargs["opts"]["protect"],
                        "retainOnDelete": kwargs["opts"]["retain_on_delete"],
                        "inputs": inputs,
                    },
                }
            )
    assert len(steps) >= len(tokens)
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
            _settings(
                **{**REAL_SETTINGS, "accessIdentityProviderId": "REPLACE_WITH_I"}
            ),
            None,
        ),
        (_settings(enabled=False, **REAL_SETTINGS), None),
        (None, None),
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
    declared = {}
    for kind, token in _tokens(guard).items():
        for name, kwargs in rec.of(kind).items():
            inputs = _camel_inputs(kwargs)
            if _slot_value(kind, inputs) is not None:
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


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize(
    ("ci_stack", "layout"), [("prod", "main"), ("test", "rehearsal")]
)
def test_declared_resources_pass_the_zero_trust_content_check(
    monkeypatch: pytest.MonkeyPatch, ci_stack: str, layout: str, existing: bool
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
            if existing:
                # Tunnels and the policy already exist (their ids are the fake
                # ids the program's references resolve to); the rest updates.
                op = "update"
                if kind in ("ZeroTrustTunnelCloudflared", "ZeroTrustAccessPolicy"):
                    op = "same"
                    state["id"] = f"{name}-id"
            else:
                if _slot_value(kind, inputs) is not None:
                    _set_slot(kind, inputs, guard.UNKNOWN_PLACEHOLDER)
                state.update(_depend(rec, guard, kind, kwargs, urn_of))
            steps.append({"op": op, "urn": urn_of(token, name), "newState": state})
    assert len(steps) == 3 + 3 + 1 + 2 + 2
    result = guard.check_zero_trust({"steps": steps}, config)
    assert result.ok, result.findings
