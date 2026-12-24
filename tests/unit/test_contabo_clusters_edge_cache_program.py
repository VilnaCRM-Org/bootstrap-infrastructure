"""Unit tests for the cache response rule of the clusters program (issue 694).

``pulumi/clusters/__main__.py`` runs from its real path against the fake
modules of the Zero Trust program test, extended with ``Ruleset``. No provider,
network or credential is involved.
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
EXPRESSION = (
    '(http.host in {"example.test" "www.example.test"} and '
    'starts_with(http.request.uri.path, "/_next/static/") and '
    "http.response.code ge 400)"
)
APP_EXPRESSION = (
    '(http.host eq "app.example.test" and '
    'starts_with(http.request.uri.path, "/static/") and '
    "http.response.code ge 400)"
)


def _run(
    monkeypatch: pytest.MonkeyPatch,
    cache: Any,
    zero_trust: Any,
    stack: str = "main",
    edge_tls: Any = None,
) -> zt.Recorder:
    config: dict[str, Any] = {
        "productId": "V167",
        "region": "EU",
        "nodes": [{"name": "n-1", "importId": "1"}],
        "cloudflareAccountId": zt.ACCOUNT,
    }
    for key, value in (
        ("edgeCache", cache),
        ("zeroTrust", zero_trust),
        ("edgeTls", edge_tls),
    ):
        if value is not None:
            config[key] = value
    rec = zt.Recorder(config, stack)
    modules = zt._modules(rec)
    for kind in ("ZoneSetting", "Ruleset"):
        setattr(modules["pulumi_cloudflare"], kind, zt._cls(rec, kind))
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.syspath_prepend(str(CLUSTERS_DIR))
    for name in ("_r2_layout", "_zero_trust", "_edge_tls", "_edge_cache"):
        sys.modules.pop(name, None)
    runpy.run_path(str(CLUSTERS_DIR / "__main__.py"), run_name="__main__")
    return rec


def _zone(**overrides: Any) -> dict[str, Any]:
    return {"zoneId": "zone-1", "zoneName": "example.test"} | overrides


@pytest.mark.parametrize("cache", [None, {}, {"enabled": False}, {"enabled": "true"}])
def test_off_by_default_declares_nothing(
    monkeypatch: pytest.MonkeyPatch, cache: Any
) -> None:
    rec = _run(monkeypatch, cache, _zone())
    assert rec.of("Ruleset") == {}
    assert "edgeCache" not in rec.exports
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
    assert rec.of("Ruleset") == {}
    assert "edgeCache" not in rec.exports
    (warning,) = rec.warnings
    assert "REPLACE_WITH_" in warning


def test_enabled_declares_one_ruleset_with_one_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run(monkeypatch, {"enabled": True}, _zone())
    ((name, ruleset),) = rec.of("Ruleset").items()
    assert name == "edge-cache-static-no-store"
    assert ruleset["zone_id"] == "zone-1"
    assert ruleset["kind"] == "zone"
    assert ruleset["phase"] == "http_response_cache_settings"
    assert ruleset["name"] == "main static error no-store"
    (rule,) = ruleset["rules"]
    assert rule["action"] == "set_cache_control"
    assert rule["action_parameters"] == {
        "no_store": {"operation": "set"},
        "public": {"operation": "remove"},
        "immutable": {"operation": "remove"},
        "max_age": {"operation": "remove"},
    }
    assert rule["enabled"] is True
    assert rule["expression"] == EXPRESSION
    assert rec.exports["edgeCache"] == {
        "zoneId": "zone-1",
        "hosts": ["example.test", "www.example.test"],
    }
    assert rec.warnings == []
    assert rec.of("ZoneSetting") == {}


def test_it_is_independent_of_the_edge_tls_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run(monkeypatch, {"enabled": True}, _zone(), edge_tls={"enabled": True})
    assert sorted(rec.of("Ruleset")) == [
        "edge-cache-static-no-store",
        "edge-waf-managed",
    ]


def test_protected_and_retained_on_the_explicit_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run(monkeypatch, {"enabled": True}, _zone())
    for kwargs in rec.of("Ruleset").values():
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
    assert ruleset["name"] == f"{layout} static error no-store"


@pytest.mark.parametrize(
    ("file", "zone", "stack", "want"),
    [
        ("main", "vilnacrm.com", "prod", {"enabled": True}),
        ("rehearsal", "vilnacrmtest.com", "test", {"enabled": True, "app": True}),
    ],
)
def test_stack_files_turn_it_on_for_the_committed_zone(
    monkeypatch: pytest.MonkeyPatch, file: str, zone: str, stack: str, want: Any
) -> None:
    path = CLUSTERS_DIR / f"Pulumi.{file}.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))["config"]
    cache = config["contabo-clusters:edgeCache"]
    assert cache == want
    zero_trust = config["contabo-clusters:zeroTrust"]
    assert zero_trust["zoneName"] == zone
    off = _run(monkeypatch, {"enabled": False}, zero_trust, stack=stack)
    assert off.of("Ruleset") == {}
    on = _run(monkeypatch, cache, zero_trust, stack=stack)
    ((_, ruleset),) = on.of("Ruleset").items()
    assert ruleset["rules"][0]["expression"] == EXPRESSION.replace("example.test", zone)


def test_app_true_adds_a_second_rule_and_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run(monkeypatch, {"enabled": True, "app": True}, _zone())
    ((name, ruleset),) = rec.of("Ruleset").items()
    assert name == "edge-cache-static-no-store"
    first, second = ruleset["rules"]
    assert first["expression"] == EXPRESSION
    assert second["expression"] == APP_EXPRESSION
    assert second["action"] == first["action"] == "set_cache_control"
    assert second["action_parameters"] == first["action_parameters"]
    assert second["enabled"] is True
    assert second["description"] != first["description"]
    assert rec.exports["edgeCache"] == {
        "zoneId": "zone-1",
        "hosts": ["example.test", "www.example.test", "app.example.test"],
    }


@pytest.mark.parametrize("app", [None, False, "true", 1, "yes", [True]])
def test_app_other_than_literal_true_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, app: Any
) -> None:
    base = _run(monkeypatch, {"enabled": True}, _zone())
    cache = {"enabled": True, "app": app}
    rec = _run(monkeypatch, cache, _zone())

    def plain(r: zt.Recorder) -> dict[str, Any]:
        return {
            name: {k: v for k, v in kwargs.items() if k != "opts"}
            for name, kwargs in r.of("Ruleset").items()
        }

    assert plain(rec) == plain(base)
    assert len(rec.of("Ruleset")["edge-cache-static-no-store"]["rules"]) == 1
    assert rec.exports["edgeCache"] == base.exports["edgeCache"]


@pytest.mark.parametrize("enabled", [False, "true", None])
def test_app_alone_without_enabled_declares_nothing(
    monkeypatch: pytest.MonkeyPatch, enabled: Any
) -> None:
    rec = _run(monkeypatch, {"enabled": enabled, "app": True}, _zone())
    assert rec.of("Ruleset") == {}
    assert "edgeCache" not in rec.exports


@pytest.mark.parametrize(("file", "app"), [("main", False), ("rehearsal", True)])
def test_the_rule_of_the_crm_is_on_in_test_and_off_in_prod(
    monkeypatch: pytest.MonkeyPatch, file: str, app: bool
) -> None:
    path = CLUSTERS_DIR / f"Pulumi.{file}.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))["config"]
    cache = config["contabo-clusters:edgeCache"]
    stack = "prod" if file == "main" else "test"
    rec = _run(monkeypatch, cache, config["contabo-clusters:zeroTrust"], stack=stack)
    ((_, ruleset),) = rec.of("Ruleset").items()
    assert len(ruleset["rules"]) == 1 + app
    assert len(rec.exports["edgeCache"]["hosts"]) == 2 + app
