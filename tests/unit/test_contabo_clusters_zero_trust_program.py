"""Unit tests for the Zero Trust part of the clusters program (issue 751, B1).

``pulumi/clusters/__main__.py`` is executed from its real path against fake
``pulumi``, ``pulumi_contabo`` and ``pulumi_cloudflare`` modules that record
every declared resource. No provider, network or credential is involved.
"""

from __future__ import annotations

import re
import runpy
import sys
import types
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


def _public(**overrides: Any) -> dict[str, Any]:
    base = {
        "enabled": True,
        "serve": True,
        "edgeService": EDGE,
        "importIds": {},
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
    config_name = "zt-config-main-ingress"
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
        (dependency,) = record["opts"]["depends_on"]
        assert dependency.name == config_name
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


def test_import_ids_set_import_option_for_those_labels_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ids = {"www": "rec-w", "flags": "rec-f"}
    rec = _run(monkeypatch, _settings(publicHosts=_public(importIds=ids)))
    records = rec.of("DnsRecord")
    assert records["zt-dns-public-www"]["opts"]["import_"] == "zone-1/rec-w"
    assert records["zt-dns-public-flags"]["opts"]["import_"] == "zone-1/rec-f"
    assert "import_" not in records["zt-dns-public-app"]["opts"]
    assert "import_" not in records["zt-dns-public-apex"]["opts"]


@pytest.mark.parametrize("key", ["api", "@", "kube-n-1"])
def test_unknown_import_id_key_raises(
    monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    with pytest.raises(ValueError, match="unknown keys"):
        _run(monkeypatch, _settings(publicHosts=_public(importIds={key: "x"})))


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


def test_guard_ofrep_path_matches_the_program() -> None:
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
        (_public(importIds="x"), "importIds must be an object"),
        (_public(importIds=["www"]), "importIds must be an object"),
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
    assert "admin (kube-<node>) DNS record" in warning
