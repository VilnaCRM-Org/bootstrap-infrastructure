"""Unit tests for the mail records of the clusters program (issue 774).

``pulumi/clusters/__main__.py`` runs against the fake modules of the Zero Trust program
test. No provider, network or credential is involved.
"""

from __future__ import annotations

import json
import runpy
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "scripts"))

import contabo_preapply_guard as guard  # noqa: E402
import test_contabo_clusters_zero_trust_program as zt  # noqa: E402

ZONE = {"zoneId": "zone-1", "zoneName": "example.test"}
MAIL = {
    "enabled": True,
    "relay": "brevo",
    "verification": "brevo-code:" + "0f" * 16,
    "dkim": ["b1.example.dkim.brevo.com", "b2.example.dkim.brevo.com"],
    "dmarc": "quarantine",
}


def _run(monkeypatch: pytest.MonkeyPatch, mail: Any, zone: Any) -> zt.Recorder:
    config: dict[str, Any] = {
        "productId": "V167",
        "region": "EU",
        "nodes": [{"name": "n-1", "importId": "1"}],
        "cloudflareAccountId": zt.ACCOUNT,
    }
    config |= {
        key: value
        for key, value in (("mail", mail), ("zeroTrust", zone))
        if value is not None
    }
    rec = zt.Recorder(config, "main")
    for name, module in zt._modules(rec).items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.syspath_prepend(str(zt.CLUSTERS_DIR))
    for name in ("_r2_layout", "_zero_trust", "_edge_tls", "_edge_cache", "_mail"):
        sys.modules.pop(name, None)
    runpy.run_path(str(zt.CLUSTERS_DIR / "__main__.py"), run_name="__main__")
    return rec


@pytest.mark.parametrize("mail", [None, {}, {"enabled": False}, {"enabled": "true"}])
def test_off_by_default(monkeypatch: pytest.MonkeyPatch, mail: Any) -> None:
    rec = _run(monkeypatch, mail, ZONE)
    assert rec.of("DnsRecord") == {}
    assert "mailRecords" not in rec.exports
    assert rec.warnings == []


@pytest.mark.parametrize(
    ("mail", "zone"),
    [
        (MAIL, None),
        (MAIL, {"zoneName": "example.test"}),
        (MAIL | {"verification": "REPLACE_WITH_BREVO_CODE"}, ZONE),
        (MAIL | {"dkim": ["b1.example.dkim.brevo.com"]}, ZONE),
        ({"enabled": True}, ZONE),
    ],
)
def test_an_incomplete_config_warns_and_declares_nothing(
    monkeypatch: pytest.MonkeyPatch, mail: Any, zone: Any
) -> None:
    rec = _run(monkeypatch, mail, zone)
    assert rec.of("DnsRecord") == {}
    (warning,) = rec.warnings
    assert "REPLACE_WITH_" in warning


def test_the_program_declares_exactly_what_the_guard_expects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run(monkeypatch, MAIL, ZONE)
    config = {
        "contabo-clusters:region": "EU",
        "contabo-clusters:productId": "V167",
        "contabo-clusters:nodes": [{"name": "n-1"}],
        "contabo-clusters:zeroTrust": ZONE,
        "contabo-clusters:mail": MAIL,
    }
    stack = guard.parse_stack_config(json.dumps({"config": config}), "main")
    expected = {
        name: item.inputs for (_type, name), item in guard.mail_expected(stack).items()
    }
    declared = rec.of("DnsRecord")
    assert {name: zt._camel_inputs(kw) for name, kw in declared.items()} == expected
    assert rec.exports["mailRecords"] == [
        "example.test",
        "example.test",
        "brevo1._domainkey.example.test",
        "brevo2._domainkey.example.test",
        "_dmarc.example.test",
    ]


def test_every_record_is_protected_and_retained(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for kwargs in _run(monkeypatch, MAIL, ZONE).of("DnsRecord").values():
        options = kwargs["opts"]
        assert options["protect"] is True
        assert options["retain_on_delete"] is True
        assert options["provider"] is not None
