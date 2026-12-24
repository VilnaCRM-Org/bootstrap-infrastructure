"""Unit tests for the edge TLS part of the clusters program (issue 691, S36.9).

``pulumi/clusters/__main__.py`` is executed from its real path against the fake
modules of the Zero Trust program test, extended with ``ZoneSetting`` and
``Ruleset``. No provider, network or credential is involved.
"""

from __future__ import annotations

import runpy
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_contabo_clusters_zero_trust_program as zt  # noqa: E402

CLUSTERS_DIR = zt.CLUSTERS_DIR
FREE_ID = "77454fe2d30c4220b5701f6fdfb893ba"


def _run(
    monkeypatch: pytest.MonkeyPatch,
    edge: Any,
    zero_trust: Any,
    stack: str = "main",
) -> zt.Recorder:
    config: dict[str, Any] = {
        "productId": "V167",
        "region": "EU",
        "nodes": [{"name": "n-1", "importId": "1"}],
        "cloudflareAccountId": zt.ACCOUNT,
    }
    if edge is not None:
        config["edgeTls"] = edge
    if zero_trust is not None:
        config["zeroTrust"] = zero_trust
    rec = zt.Recorder(config, stack)
    modules = zt._modules(rec)
    for kind in ("ZoneSetting", "Ruleset"):
        setattr(modules["pulumi_cloudflare"], kind, zt._cls(rec, kind))
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.syspath_prepend(str(CLUSTERS_DIR))
    for name in ("_r2_layout", "_zero_trust", "_edge_tls"):
        sys.modules.pop(name, None)
    runpy.run_path(str(CLUSTERS_DIR / "__main__.py"), run_name="__main__")
    return rec


def _zone(**overrides: Any) -> dict[str, Any]:
    return {"zoneId": "zone-1", "zoneName": "example.test"} | overrides


@pytest.mark.parametrize("edge", [None, {}, {"enabled": False}, {"enabled": "true"}])
def test_off_by_default(monkeypatch: pytest.MonkeyPatch, edge: Any) -> None:
    rec = _run(monkeypatch, edge, _zone())
    assert rec.of("ZoneSetting") == {}
    assert rec.of("Ruleset") == {}
    assert "edgeTls" not in rec.exports
    assert rec.warnings == []


@pytest.mark.parametrize(
    "zero_trust",
    [
        None,
        {},
        _zone(zoneId="REPLACE_WITH_ZONE_ID"),
        _zone(zoneId=None),
        _zone(zoneName=None),
    ],
)
def test_missing_or_placeholder_zone_warns_and_declares_nothing(
    monkeypatch: pytest.MonkeyPatch, zero_trust: Any
) -> None:
    rec = _run(monkeypatch, {"enabled": True}, zero_trust)
    assert rec.of("ZoneSetting") == {}
    assert rec.of("Ruleset") == {}
    assert "edgeTls" not in rec.exports
    (warning,) = rec.warnings
    assert "REPLACE_WITH_" in warning


def test_enabled_declares_four_settings_and_one_ruleset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run(monkeypatch, {"enabled": True}, _zone())
    settings = rec.of("ZoneSetting")
    assert {n: (k["setting_id"], k["value"]) for n, k in settings.items()} == {
        "edge-always-use-https": ("always_use_https", "on"),
        "edge-min-tls-version": ("min_tls_version", "1.2"),
        "edge-tls-1-3": ("tls_1_3", "on"),
        "edge-browser-cache-ttl": ("browser_cache_ttl", 0),
    }
    ((name, ruleset),) = rec.of("Ruleset").items()
    assert name == "edge-waf-managed"
    assert ruleset["zone_id"] == "zone-1"
    assert ruleset["kind"] == "zone"
    assert ruleset["phase"] == "http_request_firewall_managed"
    assert ruleset["name"] == "main free managed WAF"
    (rule,) = ruleset["rules"]
    assert rule["action"] == "execute"
    assert rule["action_parameters"] == {"id": FREE_ID}
    assert rule["enabled"] is True
    assert rule["expression"] == "true"
    assert rec.exports["edgeTls"] == {
        "zoneId": "zone-1",
        "settings": {
            "always_use_https": "on",
            "min_tls_version": "1.2",
            "tls_1_3": "on",
            "browser_cache_ttl": 0,
        },
        "wafExpression": "true",
    }
    assert rec.warnings == []


def test_everything_is_protected_on_the_explicit_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run(monkeypatch, {"enabled": True}, _zone())
    for kind in ("ZoneSetting", "Ruleset"):
        for kwargs in rec.of(kind).values():
            opts = kwargs["opts"]
            assert opts["protect"] is True
            assert opts["retain_on_delete"] is True
            assert opts["provider"].__class__.__name__ == "Provider"


@pytest.mark.parametrize(("stack", "layout"), [("prod", "main"), ("test", "rehearsal")])
def test_ruleset_name_follows_the_stack_file(
    monkeypatch: pytest.MonkeyPatch, stack: str, layout: str
) -> None:
    rec = _run(monkeypatch, {"enabled": True}, _zone(), stack=stack)
    ((_, ruleset),) = rec.of("Ruleset").items()
    assert ruleset["name"] == f"{layout} free managed WAF"


@pytest.mark.parametrize(
    ("file", "zone"), [("main", "vilnacrm.com"), ("rehearsal", "vilnacrmtest.com")]
)
def test_stack_files_enable_edge_tls_with_real_zone(file: str, zone: str) -> None:
    path = CLUSTERS_DIR / f"Pulumi.{file}.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))["config"]
    edge = config["contabo-clusters:edgeTls"]
    assert set(edge) == {"enabled"}
    assert isinstance(edge["enabled"], bool)
    zone_id = str(config["contabo-clusters:zeroTrust"]["zoneId"])
    if zone_id.startswith("REPLACE_WITH_"):
        # Owner step 4 turns it on only after the real zone id is committed.
        assert edge["enabled"] is False
    assert config["contabo-clusters:zeroTrust"]["zoneName"] == zone


@pytest.mark.parametrize(
    ("file", "zone", "stack"),
    [("main", "vilnacrm.com", "prod"), ("rehearsal", "vilnacrmtest.com", "test")],
)
def test_expression_for_the_committed_zones(
    monkeypatch: pytest.MonkeyPatch, file: str, zone: str, stack: str
) -> None:
    path = CLUSTERS_DIR / f"Pulumi.{file}.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))["config"]
    zero_trust = config["contabo-clusters:zeroTrust"] | {"zoneId": "zone-1"}
    rec = _run(monkeypatch, {"enabled": True}, zero_trust, stack=stack)
    ((_, ruleset),) = rec.of("Ruleset").items()
    assert ruleset["zone_id"] == "zone-1"
    assert ruleset["rules"][0]["expression"] == "true"


@pytest.mark.parametrize(
    ("file", "cache"),
    [("main", {"enabled": True}), ("rehearsal", {"enabled": True, "app": True})],
)
def test_a_stack_that_serves_public_hosts_has_the_edge_settings_on(
    file: str, cache: dict[str, bool]
) -> None:
    path = CLUSTERS_DIR / f"Pulumi.{file}.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))["config"]
    if config["contabo-clusters:zeroTrust"]["publicHosts"]["serve"]:
        assert config["contabo-clusters:edgeTls"] == {"enabled": True}
        assert config["contabo-clusters:edgeCache"] == cache
