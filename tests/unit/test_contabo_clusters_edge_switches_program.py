"""Unit tests of the edge switches that no stack sets yet (issues 689, 690, 694, 698).

``edgeProtection`` and ``edgeCdn`` run through ``pulumi/clusters/__main__.py`` against
fake modules, and the rules that the program declares go through the pre-apply guard,
which holds its own copy. No provider, network or credential is involved.
"""

from __future__ import annotations

import re
import runpy
import sys
from pathlib import Path
from typing import Any
from urllib.parse import unquote_plus, urlsplit

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import contabo_preapply_guard as guard  # noqa: E402
import test_contabo_clusters_zero_trust_program as zt  # noqa: E402

CLUSTERS_DIR = zt.CLUSTERS_DIR
ZONE = {"zoneId": "zone-1", "zoneName": "example.test"}
MODULES = ("_r2_layout", "_zero_trust", "_edge_tls", "_edge_cache")
NEW_MODULES = ("_edge_guard", "_edge_cdn")
UNSET_KEYS = ("edgeCdn", "apiAudit")
COMMITTED = {"countryBlock": True, "probeBlock": False}
PROTECTION = {"countryBlock": True, "probeBlock": False, "rateLimit": True}
CDN = {"mode": "cloudflare", "enabled": True}
PROBE = guard.PROBE_EXPRESSION


def _run(
    monkeypatch: pytest.MonkeyPatch, stack: str = "main", **settings: Any
) -> zt.Recorder:
    config: dict[str, Any] = {
        "productId": "V167",
        "region": "EU",
        "nodes": [{"name": "n-1", "importId": "1"}],
        "cloudflareAccountId": zt.ACCOUNT,
        "zeroTrust": ZONE,
        **settings,
    }
    rec = zt.Recorder(config, stack)
    modules = zt._modules(rec)
    for kind in ("ZoneSetting", "Ruleset"):
        setattr(modules["pulumi_cloudflare"], kind, zt._cls(rec, kind))
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.syspath_prepend(str(CLUSTERS_DIR))
    for name in (*MODULES, *NEW_MODULES):
        sys.modules.pop(name, None)
    runpy.run_path(str(CLUSTERS_DIR / "__main__.py"), run_name="__main__")
    return rec


def _committed(file: str) -> dict[str, Any]:
    path = CLUSTERS_DIR / f"Pulumi.{file}.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))["config"]


def _guard_config(**settings: Any) -> guard.StackConfig:
    config = {
        "contabo-clusters:productId": "V167",
        "contabo-clusters:region": "EU",
        "contabo-clusters:nodes": [{"name": "main-1", "importId": "1"}],
        "contabo-clusters:zeroTrust": ZONE,
        **{f"contabo-clusters:{key}": value for key, value in settings.items()},
    }
    return guard.parse_stack_config(yaml.safe_dump({"config": config}), "main")


def _camel(value: Any) -> Any:
    """Return the inputs as a preview prints them."""
    if isinstance(value, dict):
        return {guard._camel(k): _camel(v) for k, v in value.items() if v is not None}
    return [_camel(item) for item in value] if isinstance(value, list) else value


def _steps(rec: zt.Recorder, op: str = "create") -> list[dict[str, Any]]:
    """Return the preview steps of the rulesets that the program declared."""
    steps = []
    for name, kwargs in rec.of("Ruleset").items():
        inputs = _camel({key: v for key, v in kwargs.items() if key != "opts"})
        state = {
            "type": guard.RULESET_TYPE,
            "protect": True,
            "retainOnDelete": True,
            "inputs": inputs,
        }
        urn = f"urn:pulumi:main::contabo-clusters::{guard.RULESET_TYPE}::{name}"
        steps.append({"op": op, "urn": urn, "newState": state})
    return steps


def _findings(steps: list[dict[str, Any]], config: guard.StackConfig) -> list[str]:
    document = {"steps": steps}
    return [
        *guard.check_preview(document).findings,
        *guard.check_edge_tls(document, config).findings,
    ]


@pytest.mark.parametrize(("file", "stack"), [("main", "prod"), ("rehearsal", "test")])
def test_the_committed_stacks_block_a_country_and_nothing_else_new(
    monkeypatch: pytest.MonkeyPatch, file: str, stack: str
) -> None:
    committed = _committed(file)
    assert not [key for key in UNSET_KEYS if f"contabo-clusters:{key}" in committed]
    settings = {
        key: committed[f"contabo-clusters:{key}"]
        for key in ("edgeTls", "edgeCache", "edgeProtection", "zeroTrust")
    }
    settings["zeroTrust"] = {
        key: settings["zeroTrust"][key] for key in ("zoneId", "zoneName")
    }
    rec = _run(monkeypatch, stack, **settings)
    assert sorted(rec.of("Ruleset")) == [
        "edge-cache-static-no-store",
        "edge-protection-custom",
        "edge-waf-managed",
    ]
    assert len(rec.of("ZoneSetting")) == 4
    zone_id = settings["zeroTrust"]["zoneId"]
    assert rec.exports["edgeProtection"] == {"zoneId": zone_id, **COMMITTED}
    assert "edgeCdn" not in rec.exports
    enabled = [
        rule["expression"]
        for rule in rec.of("Ruleset")["edge-protection-custom"]["rules"]
        if rule["enabled"]
    ]
    assert enabled == ['(ip.src.country in {"RU"})']
    text = (CLUSTERS_DIR / f"Pulumi.{file}.yaml").read_text(encoding="utf-8")
    config = guard.parse_stack_config(text, file)
    assert config.edge_protection == (True, False, None)
    assert (config.edge_cdn, config.api_audit) == (None, False)
    assert _findings(_steps(rec), config) == []


def test_protection_declares_both_rulesets(monkeypatch: pytest.MonkeyPatch) -> None:
    rec = _run(monkeypatch, "test", edgeProtection=PROTECTION)
    rulesets = rec.of("Ruleset")
    assert sorted(rulesets) == ["edge-protection-custom", "edge-protection-rate"]
    custom = rulesets["edge-protection-custom"]
    assert custom["phase"] == "http_request_firewall_custom"
    assert custom["name"] == "rehearsal edge blocks"
    country, probe = custom["rules"]
    assert country["expression"] == '(ip.src.country in {"RU"})'
    assert (country["enabled"], probe["enabled"]) == (True, False)
    assert {rule["action"] for rule in custom["rules"]} == {"block"}
    ((rule,),) = [rulesets["edge-protection-rate"]["rules"]]
    assert rule["ratelimit"] == {
        "characteristics": ["ip.src", "cf.colo.id"],
        "period": 10,
        "requests_per_period": 333,
        "mitigation_timeout": 10,
    }
    for ruleset in rulesets.values():
        assert (ruleset["zone_id"], ruleset["kind"]) == ("zone-1", "zone")
        assert ruleset["opts"]["protect"] is True
        assert ruleset["opts"]["retain_on_delete"] is True
    assert rec.exports["edgeProtection"] == {"zoneId": "zone-1", **PROTECTION}


def test_without_the_rate_key_its_phase_is_not_touched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """vilnacrm.com has a ruleset in that phase that is not ours."""
    rec = _run(monkeypatch, edgeProtection=COMMITTED)
    assert list(rec.of("Ruleset")) == ["edge-protection-custom"]
    assert rec.exports["edgeProtection"] == {"zoneId": "zone-1", **COMMITTED}


def test_the_guard_refuses_the_rate_phase_without_its_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps = _steps(_run(monkeypatch, edgeProtection={**COMMITTED, "rateLimit": False}))
    assert len(steps) == 2
    (finding,) = _findings(steps, _guard_config(edgeProtection=COMMITTED))
    assert "does not declare the phase 'http_ratelimit'" in finding


def test_the_rate_is_the_limit_of_the_story() -> None:
    """333 in 10 seconds is the highest rate that keeps 10000 in 5 minutes."""
    limit = guard.RATE_LIMIT
    windows = 300 // limit["period"]
    assert limit["requestsPerPeriod"] * windows <= 10000
    assert (limit["requestsPerPeriod"] + 1) * windows > 10000


def test_the_free_plan_syntax_is_kept() -> None:
    """Free has no regular expressions, and a rate limit sees only the path."""
    for text in (guard.PROBE_EXPRESSION, guard.COUNTRY_EXPRESSION):
        assert "matches" not in text and "~" not in text
        assert len(text) < 4096
    assert guard.RATE_EXPRESSION == 'starts_with(http.request.uri.path, "/")'


def _is_probe(target: str) -> bool:
    """Answer the probe rule for a path with a query, as Cloudflare reads the rule."""
    url = urlsplit(target)
    paths = re.findall(r'starts_with\(lower\([a-z._]+path\), "([^"]+)"\)', PROBE)
    queries = re.findall(r'query\)\) contains "([^"]+)"', PROBE)
    assert (
        len(paths) + len(queries) == len(re.findall(r" or (?:starts|lower)", PROBE)) + 1
    )
    query = unquote_plus(url.query).lower()
    return url.path.lower().startswith(tuple(paths)) or any(q in query for q in queries)


@pytest.mark.parametrize(
    "target",
    [
        "/.env",
        "/.ENV.production",
        "/.git/config",
        "/wp-login.php",
        "/xmlrpc.php?rsd",
        "/?q=<script",
        "/?q=%3CScript%3Ealert(1)",
        "/api/users?id=1+UNION+SELECT+password",
        "/?id=%27%20or%20%271%27=%271",
        "/?file=../../etc/passwd",
    ],
)
def test_a_probe_is_blocked(target: str) -> None:
    assert _is_probe(target)


@pytest.mark.parametrize(
    "target",
    [
        "/",
        "/_next/static/chunks/main-0a1b2c.js",
        "/static/js/index.0a1b2c.js",
        "/version.json",
        "/sign-in?redirect=%2Fcontacts%3Fpage%3D2",
        "/sign-up?email=o%27brien%40example.test",
        "/reset-password?token=made-up",
        "/oauth/callback?code=4%2F0AbC-_d&state=..%2F",
        "/api/graphql",
        "/api/users?name=select&sort=union",
        "/contacts?q=script+or+union",
        "/.well-known/acme-challenge/x",
    ],
)
def test_a_visitor_and_a_sign_in_are_not_blocked(target: str) -> None:
    """The false-positive set of S36.7. The rule never reads a body, so what a person
    types into a form cannot match."""
    assert not _is_probe(target)
    assert "body" not in PROBE


def test_cdn_declares_two_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    rec = _run(monkeypatch, edgeCdn=CDN)
    ((name, ruleset),) = rec.of("Ruleset").items()
    assert (name, ruleset["phase"]) == ("edge-cdn-cache", "http_request_cache_settings")
    static, uncached = ruleset["rules"]
    assert static["action_parameters"]["edge_ttl"] == {"mode": "respect_origin"}
    assert '"app.example.test"' in static["expression"]
    assert uncached["action_parameters"] == {"cache": False}
    assert uncached["expression"] == (
        '(http.host in {"api.example.test" "shadow-api.example.test" '
        '"flags.example.test"})'
    )
    assert ruleset["opts"]["protect"] is True
    assert rec.exports["edgeCdn"] == {"zoneId": "zone-1", "enabled": True}


@pytest.mark.parametrize("enabled", [True, False])
def test_mode_none_declares_nothing(
    monkeypatch: pytest.MonkeyPatch, enabled: bool
) -> None:
    rec = _run(monkeypatch, edgeCdn={"mode": "none", "enabled": enabled})
    assert rec.of("Ruleset") == {}
    assert "edgeCdn" not in rec.exports


@pytest.mark.parametrize("settings", [{"edgeCdn": CDN}, {"edgeProtection": PROTECTION}])
@pytest.mark.parametrize("zone", [None, {"zoneId": "REPLACE_WITH_ZONE_ID"}])
def test_a_missing_zone_warns_and_declares_nothing(
    monkeypatch: pytest.MonkeyPatch, settings: dict[str, Any], zone: Any
) -> None:
    rec = _run(monkeypatch, zeroTrust=zone, **settings)
    assert rec.of("Ruleset") == {}
    (warning,) = rec.warnings
    assert "REPLACE_WITH_" in warning


BAD_SETTINGS = [
    ("edgeProtection", {}),
    ("edgeProtection", "on"),
    ("edgeProtection", {**PROTECTION, "rateLimit": "true"}),
    ("edgeProtection", {**PROTECTION, "more": True}),
    ("edgeProtection", {"countryBlock": True}),
    ("edgeProtection", {"countryBlock": True, "rateLimit": False}),
    ("edgeProtection", {**COMMITTED, "rateLimit": None}),
    ("edgeCdn", {}),
    ("edgeCdn", "cloudflare"),
    ("edgeCdn", {"mode": "cloudfront", "enabled": True}),
    ("edgeCdn", {"mode": "cloudflare"}),
    ("edgeCdn", {"mode": "cloudflare", "enabled": 1}),
    ("edgeCdn", {**CDN, "more": True}),
]


@pytest.mark.parametrize(("key", "value"), BAD_SETTINGS)
def test_program_and_guard_refuse_the_same_settings(
    monkeypatch: pytest.MonkeyPatch, key: str, value: Any
) -> None:
    with pytest.raises(ValueError, match=key):
        _run(monkeypatch, **{key: value})
    with pytest.raises(guard.GuardInputError, match=key):
        _guard_config(**{key: value})


@pytest.mark.parametrize(
    ("value", "want"), [(True, True), (False, False), ("true", True), ("false", False)]
)
def test_api_audit_is_a_boolean(value: Any, want: bool) -> None:
    assert _guard_config(apiAudit=value).api_audit is want


@pytest.mark.parametrize("value", ["yes", 1, None, {"enabled": True}])
def test_api_audit_refuses_anything_else(value: Any) -> None:
    with pytest.raises(guard.GuardInputError, match="apiAudit"):
        _guard_config(apiAudit=value)


SETTINGS = [
    {"edgeProtection": PROTECTION},
    {"edgeProtection": COMMITTED},
    {"edgeProtection": dict.fromkeys(PROTECTION, False)},
    {"edgeCdn": CDN},
    {"edgeCdn": {**CDN, "enabled": False}},
]


@pytest.mark.parametrize("settings", SETTINGS)
@pytest.mark.parametrize("op", ["create", "update", "same"])
def test_the_guard_accepts_exactly_what_the_program_declares(
    monkeypatch: pytest.MonkeyPatch, settings: dict[str, Any], op: str
) -> None:
    steps = _steps(_run(monkeypatch, **settings), op)
    assert steps
    assert _findings(steps, _guard_config(**settings)) == []


@pytest.mark.parametrize("settings", SETTINGS)
def test_the_guard_refuses_the_rules_while_the_key_is_unset(
    monkeypatch: pytest.MonkeyPatch, settings: dict[str, Any]
) -> None:
    steps = _steps(_run(monkeypatch, **settings))
    config = _guard_config(edgeTls={"enabled": True}, edgeCache={"enabled": True})
    findings = _findings(steps, config)
    assert len(findings) == len(steps)
    assert all("does not declare the phase" in item for item in findings)


def _change(steps: list[dict[str, Any]], path: tuple[Any, ...], value: Any) -> None:
    node: Any = steps[-1]["newState"]["inputs"]
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value


@pytest.mark.parametrize(
    ("settings", "path", "value"),
    [
        ({"edgeCdn": CDN}, ("rules",), []),
        ({"edgeCdn": CDN}, ("rules",), "x"),
        ({"edgeCdn": CDN}, ("rules", 0), "x"),
        ({"edgeCdn": CDN}, ("rules", 0, "enabled"), False),
        ({"edgeCdn": CDN}, ("rules", 0, "enabled"), 1),
        ({"edgeCdn": CDN}, ("rules", 1, "actionParameters", "cache"), True),
        ({"edgeCdn": CDN}, ("rules", 0, "expression"), "true"),
        ({"edgeCdn": CDN}, ("rules", 0, "logging"), {"enabled": False}),
        ({"edgeCdn": CDN}, ("rules", 0, "action_parameters"), {"cache": True}),
        ({"edgeCdn": CDN}, ("zoneId",), "zone-2"),
        ({"edgeCdn": CDN}, ("accountId",), "a"),
        ({"edgeCdn": CDN}, ("kind",), "root"),
        ({"edgeCdn": CDN}, ("phase",), ["http_request_cache_settings"]),
        ({"edgeProtection": PROTECTION}, ("rules", 0, "action"), "skip"),
        ({"edgeProtection": PROTECTION}, ("rules", 0, "expression"), "false"),
        (
            {"edgeProtection": PROTECTION},
            ("rules", 0, "ratelimit", "requestsPerPeriod"),
            10000,
        ),
    ],
)
def test_the_guard_refuses_any_other_rule(
    monkeypatch: pytest.MonkeyPatch,
    settings: dict[str, Any],
    path: tuple[Any, ...],
    value: Any,
) -> None:
    steps = _steps(_run(monkeypatch, **settings))
    _change(steps, path, value)
    assert _findings(steps, _guard_config(**settings))


@pytest.mark.parametrize("op", sorted(guard.DESTRUCTIVE_OPS))
def test_the_guard_refuses_a_delete(monkeypatch: pytest.MonkeyPatch, op: str) -> None:
    steps = _steps(_run(monkeypatch, edgeCdn=CDN), op)
    assert "refused" in _findings(steps, _guard_config(edgeCdn=CDN))[0]


def test_no_cloudfront_resource_passes_the_guard() -> None:
    """T36.12.5: the stack may hold no AWS resource."""
    token = "aws:cloudfront/distribution:Distribution"
    step = {"op": "create", "urn": "u", "newState": {"type": token, "inputs": {}}}
    findings = guard.check_preview({"steps": [step]}).findings
    assert any("not on the allowed" in item for item in findings)
