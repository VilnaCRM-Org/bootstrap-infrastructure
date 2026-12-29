"""Unit tests of the outside checks of the API gateway (issue 356, S16.11)."""

from __future__ import annotations

import email.message
import io
import sys
import urllib.error
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _gateway_probe as gateway  # noqa: E402
import gateway_smoke as smoke  # noqa: E402

HOST = "api.a.test"
GOOD = {
    gateway.UNKNOWN: 404,
    gateway.HEALTH: 204,
    gateway.VERSION: 200,
    gateway.PRIVATE: 401,
}
OWN = {gateway.MARKER: "7", "CF-Ray": "1", "CF-Cache-Status": "DYNAMIC"}
REFUSED = "forged CF-Connecting-IP"


def _headers(values: dict[str, str]) -> email.message.Message:
    message = email.message.Message()
    for name, value in values.items():
        message[name] = value
    return message


class _Answer:
    def __init__(self, status: int, headers: dict[str, str]) -> None:
        self.status, self.headers = status, _headers(headers)

    def __enter__(self) -> _Answer:
        return self

    def __exit__(self, *_: object) -> None:
        return None


class Gateway:
    """Answers like the gateway, except for what ``change`` says about one check."""

    def __init__(
        self, name: str = "", status: int = 0, headers: dict[str, str] | None = None
    ) -> None:
        self.name, self.status = name, status
        self.headers = OWN if headers is None else headers
        self.asked: list[Any] = []

    def __call__(self, call: Any, timeout: int) -> _Answer:
        assert timeout == gateway.TIMEOUT
        check = gateway.CHECKS[len(self.asked)]
        self.asked.append(call)
        status, headers = GOOD[call.selector], OWN
        if check.name == self.name:
            status, headers = self.status or status, self.headers
        if status < 300:
            return _Answer(status, headers)
        body = io.BytesIO()
        raise urllib.error.HTTPError(
            call.full_url, status, "x", _headers(headers), body
        )


def wrong(opener: Any) -> dict[str, str]:
    return {name: text for name, text in gateway.results(opener, HOST) if text}


def test_a_good_gateway_and_only_reading_requests() -> None:
    opener = Gateway()
    assert gateway.problem(opener, HOST) is None
    assert len(opener.asked) == len(gateway.CHECKS)
    for call in opener.asked:
        assert (call.get_method(), call.data, call.host) == ("GET", None, HOST)
        names = {name.lower() for name in call.headers}
        assert not names & {"authorization", "cookie", "cf-access-token"}


def test_the_forged_address_is_in_every_header_that_could_name_a_visitor() -> None:
    opener = Gateway()
    gateway.results(opener, HOST)
    *plain, proxy, cloudflare = opener.asked
    assert all(gateway.FORGED not in str(call.headers) for call in plain)
    forged = {
        name.lower() for name, text in proxy.header_items() if gateway.FORGED in text
    }
    assert forged == {"forwarded", "true-client-ip", "x-forwarded-for", "x-real-ip"}
    assert cloudflare.get_header("Cf-connecting-ip") == gateway.FORGED


@pytest.mark.parametrize(
    ("name", "status", "headers", "text"),
    [
        ("gateway", 404, {}, "status 404, but not from the gateway"),
        ("gateway", 503, OWN, "status 503, expected 404"),
        ("health without a login", 500, OWN, "status 500, expected 204"),
        ("health without a login", 200, OWN, "status 200, expected 204"),
        ("health without a login", 204, {}, "status 204, but not from the gateway"),
        ("version without a login", 401, OWN, "status 401, expected 200"),
        ("version without a login", 404, OWN, "status 404, expected 200"),
        ("no login, no data", 200, OWN, "status 200, expected 401"),
        ("no login, no data", 403, {"CF-Ray": "1"}, "status 403, expected 401"),
        ("forged proxy headers", 200, OWN, "status 200, expected 401"),
        ("forged proxy headers", 403, {"CF-Ray": "1"}, "status 403, expected 401"),
        (REFUSED, 200, OWN, "status 200, expected 401"),
        (REFUSED, 403, OWN, "status 403, expected 401"),
        (
            "gateway",
            0,
            {**OWN, gateway.MARKER: ""},
            "status 404, but not from the gateway",
        ),
        (
            "gateway",
            0,
            {gateway.MARKER: "7"},
            "the answer did not come through Cloudflare",
        ),
        (
            "gateway",
            0,
            {gateway.MARKER: "7", "CF-Ray": "1"},
            "the answer may come from a cache",
        ),
        (REFUSED, 403, {}, "status 403, expected 401"),
        (
            "health without a login",
            0,
            {**OWN, "Age": "3"},
            "the answer may come from a cache",
        ),
        (
            "health without a login",
            0,
            {**OWN, "CF-Cache-Status": "HIT"},
            "the answer may come from a cache",
        ),
    ],
)
def test_one_wrong_answer(
    name: str, status: int, headers: dict[str, str], text: str
) -> None:
    assert wrong(Gateway(name, status, headers)) == {name: text}
    assert gateway.problem(Gateway(name, status, headers), HOST) == f"{name}: {text}"


def test_without_routes_every_path_is_404(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gateway, "WITHOUT_ROUTES", frozenset({HOST}))
    # Routes that are there too early: all but the unknown path differ.
    assert set(wrong(Gateway())) == {check.name for check in gateway.CHECKS[1:]}
    assert wrong(Gateway())["no login, no data"] == "status 401, expected 404"
    monkeypatch.setitem(GOOD, gateway.HEALTH, 404)
    monkeypatch.setitem(GOOD, gateway.VERSION, 404)
    monkeypatch.setitem(GOOD, gateway.PRIVATE, 404)
    assert wrong(Gateway()) == {}
    assert wrong(Gateway(REFUSED, 403, {"CF-Ray": "1"})) == {}


def test_cloudflare_may_refuse_a_forged_address_itself() -> None:
    assert wrong(Gateway(REFUSED, 403, {"CF-Ray": "1"})) == {}


def test_an_error_names_only_its_type() -> None:
    def broken(*_: object, **__: object) -> None:
        raise ValueError("Invalid header value b'the-login'")

    # And no further request: each could wait for the whole time limit.
    found = gateway.results(broken, HOST, "the-login")
    assert found == [(gateway.CHECKS[0].name, "ValueError")]


def test_by_hand_in_prod_without_a_login(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    opener = Gateway()
    monkeypatch.setattr(smoke, "default_opener", lambda: opener)
    monkeypatch.setenv("CF_ACCESS_TOKEN", "a.b.c")
    monkeypatch.setattr(gateway, "WITHOUT_ROUTES", frozenset())
    assert smoke.main(["prod"]) == 0
    assert {call.host for call in opener.asked} == {"api.vilnacrm.com"}
    assert not any(call.has_header("Cf-access-token") for call in opener.asked)
    assert capsys.readouterr().out.count(": ok\n") == len(gateway.CHECKS)


def test_by_hand_in_test_with_the_login_of_a_person(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    opener = Gateway("gateway", 502, OWN)
    monkeypatch.setattr(smoke, "default_opener", lambda: opener)
    monkeypatch.setenv("CF_ACCESS_TOKEN", "head.body.sign\n")
    assert smoke.main(["test"]) == 1
    assert {call.host for call in opener.asked} == {"api.vilnacrmtest.com"}
    tokens = {call.get_header("Cf-access-token") for call in opener.asked}
    assert tokens == {"head.body.sign"}
    out = capsys.readouterr().out
    assert "- gateway: status 502, expected 404" in out
    assert "head.body" not in out


@pytest.mark.parametrize("token", [None, "", "Unable to find a token", "a.b.c\r\nX: y"])
def test_by_hand_in_test_needs_a_login(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    token: str | None,
) -> None:
    monkeypatch.setattr(smoke, "default_opener", lambda: pytest.fail("no request"))
    monkeypatch.delenv("CF_ACCESS_TOKEN", raising=False)
    if token is not None:
        monkeypatch.setenv("CF_ACCESS_TOKEN", token)
    with pytest.raises(SystemExit) as stop:
        smoke.main(["test"])
    assert stop.value.code == 2
    assert not token or token not in capsys.readouterr().err
