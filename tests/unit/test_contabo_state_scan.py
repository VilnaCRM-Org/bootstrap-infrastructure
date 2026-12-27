"""Unit tests of the state scan for unencrypted secrets (S1.4)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import contabo_state_scan as scan  # noqa: E402

ENVIRON = {"PULUMI_CONFIG_PASSPHRASE": "job-pass", "AWS_SECRET_ACCESS_KEY": "job-key"}
# Built from parts, so that no secret scanner takes this file for a real key.
PEM = "-----BEGIN " + "PRIVATE KEY-----"


def _encrypted(**extra: Any) -> dict[str, Any]:
    return {"4" * 32: "1" * 32, "ciphertext": "v1:x", **extra}


def _state(outputs: dict[str, Any], **resource: Any) -> dict[str, Any]:
    entry = {"urn": "urn:a", "outputs": outputs, **resource}
    return {"deployment": {"resources": [entry]}}


@pytest.mark.parametrize(
    "outputs",
    [
        {"name": "vps", "tunnelSecret": _encrypted()},
        # A number is the id of a secret that Contabo stores.
        {"rootPassword": 1234, "sshKeys": ["77"], "secretId": "77", "token": ""},
        {"nested": [{"apiKey": None}]},
    ],
)
def test_encrypted_values_and_ids_are_clean(outputs: dict[str, Any]) -> None:
    state = _state(outputs, additionalSecretOutputs=["tunnelSecret"])
    assert scan.findings(state, ENVIRON) == []


@pytest.mark.parametrize(
    ("outputs", "expected"),
    [
        ({"note": PEM}, "private key block"),
        ({"note": "x job-pass y"}, "value of PULUMI_CONFIG_PASSPHRASE"),
        ({"note": "job-key"}, "value of AWS_SECRET_ACCESS_KEY"),
        ({"tunnel_secret": "plain"}, "plain value under a secret name"),
        ({"auth": {"accessToken": {"value": "plain"}}}, "plain value under a secret"),
        ({"password": _encrypted(plaintext='"plain"')}, "plain value under a secret"),
        ({"secret": {"ciphertext": "plain"}}, "plain value under a secret name"),
        ({"password": {"4" * 32: "plain", "ciphertext": "x"}}, "plain value under a"),
        ({"oauth2Pass": "plain"}, "plain value under a secret name"),
        ({"a job-pass key": 1}, "value of PULUMI_CONFIG_PASSPHRASE"),
        ({"job-pass": {"note": PEM}}, "private key block"),
    ],
)
def test_each_kind_of_plain_secret_is_found_without_its_value(
    outputs: dict[str, Any], expected: str
) -> None:
    found = scan.findings(_state(outputs), ENVIRON)
    assert any(line.startswith(expected) for line in found)
    text = "\n".join(found)
    for value in ("plain'", '"plain"', "job-pass", "job-key", PEM):
        assert value not in text


def _lifetime(value: Any) -> dict[str, Any]:
    return {"oauthConfiguration": {"grant": {"accessTokenLifetime": value}}}


@pytest.mark.parametrize("bag", ["inputs", "outputs"])
@pytest.mark.parametrize("duration", ["15m", "24h", "900s"])
def test_the_lifetime_of_a_login_is_no_secret(bag: str, duration: str) -> None:
    state = {"deployment": {"resources": [{bag: _lifetime(duration)}]}}
    assert scan.findings(state, ENVIRON) == []


@pytest.mark.parametrize(
    "outputs",
    [
        # Any other text at that place.
        *(
            _lifetime(value)
            for value in (
                "plain",
                "0m",
                "-15m",
                "15d",
                "15 m",
                "15m ",
                "15m\n",
                "x15m",
                "12345h",
                "\u0661\u0665m",
                "24h0m0s",
                {"value": "15m"},
                ["15m"],
            )
        ),
        # A duration at any other place whose name says that it is a secret.
        {"accessTokenLifetime": "15m"},
        {"grant": {"accessTokenLifetime": "15m"}},
        {"oauthConfiguration": {"accessTokenLifetime": "15m"}},
        {"oauthConfiguration": {"grant": {"accessToken": "15m"}}},
        {"oauthConfiguration": {"grant": {"refreshTokenLifetime": "15m"}}},
        {"oauth_configuration": {"grant": {"access_token_lifetime": "15m"}}},
        {"tunnelSecret": _lifetime("15m")},
        {"nested": _lifetime("15m")},
        {"inputs": _lifetime("15m")},
        {"tunnelSecret": {"inputs": _lifetime("15m")}},
        {"oauthConfiguration.grant.accessTokenLifetime": "15m"},
        {"OAuthConfiguration": {"grant": {"accessTokenLifetime": "15m"}}},
        _lifetime(_encrypted(plaintext='"15m"')),
        {"oauthConfiguration": {"grant": {"accessTokenLifetime": {"grant": "15m"}}}},
    ],
)
def test_every_other_value_under_the_name_token_is_found(
    outputs: dict[str, Any],
) -> None:
    found = scan.findings(_state(outputs), ENVIRON)
    assert found
    assert all(line.startswith("plain value under a secret name: ") for line in found)


@pytest.mark.parametrize(
    "deployment",
    [
        {"x": {"inputs": _lifetime("15m")}},
        {"x": [{"inputs": _lifetime("15m")}]},
        {"resources": [{"token": {"inputs": _lifetime("15m")}}]},
        {"resources": [{"x": {"inputs": _lifetime("15m")}}]},
        {"pending_operations": [{"resource": {"inputs": _lifetime("15m")}}]},
    ],
)
def test_the_lifetime_is_accepted_only_directly_in_a_resource(
    deployment: dict[str, Any],
) -> None:
    assert len(scan.findings({"deployment": deployment}, ENVIRON)) == 1


def test_the_lifetime_still_counts_when_it_holds_a_secret_of_the_job() -> None:
    found = scan.findings(_state(_lifetime("15m")), {"AWS_SECRET_ACCESS_KEY": "15m"})
    assert [line.split(":")[0] for line in found] == ["value of AWS_SECRET_ACCESS_KEY"]


def test_the_fingerprint_ignores_only_the_ciphertext(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """S39.6: a restore encrypts each secret again; anything else is a difference."""
    path = tmp_path / "test.json"

    def printed(outputs: dict[str, Any], **resource: Any) -> str:
        path.write_text(json.dumps(_state(outputs, **resource)), "utf-8")
        assert scan.main(["--fingerprint", str(path)]) == 0
        return capsys.readouterr().out.strip()

    first = printed({"key": _encrypted(), "list": [1, {"a": None}]})
    assert len(first) == 64
    again = {
        "key": {**_encrypted(), "ciphertext": "v1:other"},
        "list": [1, {"a": None}],
    }
    assert printed(again) == first
    others = [
        printed({"key": "plain", "list": [1, {"a": None}]}),
        printed({"key": _encrypted(), "list": [2, {"a": None}]}),
        printed({"key": _encrypted()}),
        printed({"key": _encrypted(), "list": [1, {"a": None}]}, protect=True),
    ]
    assert len({first, *others}) == 5
    path.write_text("{}", "utf-8")
    assert scan.main(["--fingerprint", str(path)]) == 1


def test_main_scans_a_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "test.json"
    path.write_text(json.dumps(_state({"name": "vps"})), "utf-8")
    monkeypatch.setattr(sys, "argv", ["scan", str(path)])
    assert scan.main() == 0
    assert "scanned 1 resources, 0 unencrypted secrets" in capsys.readouterr().out
    path.write_text(json.dumps(_state({"password": "seeded"})), "utf-8")
    assert scan.main([str(path)]) == 1
    out = capsys.readouterr().out
    assert "deployment.resources.0.outputs.password" in out
    assert "seeded" not in out


@pytest.mark.parametrize("text", ["not json", "[]", "{}", '{"deployment": null}'])
def test_an_unreadable_export_is_not_clean(tmp_path: Path, text: str) -> None:
    path = tmp_path / "test.json"
    path.write_text(text, "utf-8")
    assert scan.main([str(path)]) == 1
