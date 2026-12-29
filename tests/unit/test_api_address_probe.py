"""Tests of the outside proof of the client address (S16.11, issue 550)."""

from __future__ import annotations

import email.message
import json
import re
import sys
import urllib.error
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import api_address_probe as probe  # noqa: E402

HOST = "api.vilnacrm.com"
OWN = "203.0.113.7"
TEST = "api.vilnacrmtest.com"
LOGIN = "aaa.bbb.ccc"
REFUSAL = probe.expected(HOST, 401)
GATEWAY = {probe.MARKER: "7"}


def _message(values: dict[str, str]) -> email.message.Message:
    found = email.message.Message()
    for name, value in values.items():
        found[name] = value
    return found


class _Answer:
    def __init__(self, status: int, headers: dict[str, str], body: bytes) -> None:
        self.status, self.headers, self.body = status, _message(headers), body

    def __enter__(self) -> _Answer:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def read(self, limit: int) -> bytes:
        return self.body[:limit]


class Site:
    """Cloudflare and the gateway; ``refused`` headers get a 403 of Cloudflare."""

    def __init__(self, **change: Any) -> None:
        self.trace = f"h={HOST}\nip={OWN}\nts=1\n".encode()
        self.refused: set[str] = set()
        self.status = REFUSAL
        self.headers = dict(GATEWAY)
        self.echo = True
        self.calls: list[Any] = []
        for name, value in change.items():
            setattr(self, name, value)

    def __call__(self, call: Any, timeout: int) -> _Answer:
        assert timeout == probe.TIMEOUT
        self.calls.append(call)
        if call.full_url.endswith(probe.TRACE_PATH):
            return _Answer(200, {}, self.trace)
        sent = {name.lower() for name, _value in call.header_items()}
        status, headers = self.status, dict(self.headers)
        if sent & {item.lower() for item in self.refused}:
            status, headers = 403, {}
        elif self.echo:
            headers["X-Request-Id"] = call.get_header("X-request-id")
        if status >= 300:
            message = _message(headers)
            raise urllib.error.HTTPError(call.full_url, status, "x", message, None)
        return _Answer(status, headers, b"{}")


def _line(name: str, address: str) -> str:
    """Return an access line of the gateway: collected_line in its collected_sink.rs."""
    line = {
        "kind": "record",
        "lane": "audit",
        "method": "GET",
        "host": HOST,
        "route_template": "/api/users",
        "status": 401,
        "request_id": name,
        "subject_id": None,
        "decision": "deny",
        "reason": "credential_missing",
        "caller_digest": "0a1b2c3d",
        "client_address": address,
    }
    return json.dumps(line)


def _event(name: str) -> str:
    """Return the metric event of the same request: builder.rs, telemetry.rs."""
    span = {"request_id": name, "decision": "deny", "name": "gateway.request"}
    line = {
        "level": "INFO",
        "metric": "gateway_decisions_total",
        "reason": "credential_missing",
        "value": 1,
        "target": "metrics",
        "span": span,
        "spans": [span],
    }
    return json.dumps({"_msg": json.dumps(line), "kind": "app"})


def _log(record: dict[str, Any], address: str = "203.0.x.x") -> str:
    """Return the lines of the store, one of them without a relation to the probe."""
    lines = [{"_msg": "other", "list": [1, {"a": probe.FORGED}]}]
    for item in record["requests"]:
        if item["reached"]:
            more = {"tags": [{"status": 401}], "note": "{no json"}
            flat = {"log.client_address": address, "more": more, "kind": "app"}
            lines.append(json.loads(_event(item["id"])))
            lines.append({"_msg": _line(item["id"], address), **flat})
    return "\n\n".join(json.dumps(line) for line in lines)


class _GatewayRefuses(Site):
    """A gateway that answers 403 itself as soon as an address header is forged."""

    def __call__(self, call: Any, timeout: int) -> _Answer:
        forged = any(probe.FORGED in value for _name, value in call.header_items())
        self.status = 403 if forged else REFUSAL
        return super().__call__(call, timeout)


def test_ask_sends_each_forged_header_alone() -> None:
    site = Site()
    record = probe.ask(site, HOST)
    assert (record["host"], record["address"]) == (HOST, OWN)
    headers = [item["header"] for item in record["requests"]]
    assert headers == [probe.PLAIN, *probe.HEADERS]
    assert all(item["reached"] for item in record["requests"])
    names = [item["id"] for item in record["requests"]]
    assert len(set(names)) == len(headers)
    # The gateway takes only this form, and repeats it (request_id.rs).
    assert all(re.fullmatch(r"address-probe-[0-9a-f]{16}", name) for name in names)
    trace, plain, *forged = site.calls
    for call in (trace, plain):
        assert probe.FORGED not in str(call.header_items())
    for call, name in zip(forged, probe.HEADERS, strict=True):
        values = [value for _n, value in call.header_items() if probe.FORGED in value]
        want = f"for={probe.FORGED}" if name == "Forwarded" else probe.FORGED
        assert values == [want]
    sent = [call.get_header("X-request-id") for call in (plain, *forged)]
    assert sent == names
    assert {call.full_url for call in (plain, *forged)} == {f"https://{HOST}/api/users"}
    assert not any(call.has_header("Cf-access-token") for call in site.calls)


def test_a_refusal_outside_counts_only_for_a_forged_header() -> None:
    record = probe.ask(Site(refused={"CF-Connecting-IP"}), HOST)
    reached = {item["header"]: item["reached"] for item in record["requests"]}
    assert reached["CF-Connecting-IP"] is False
    assert sum(reached.values()) == len(probe.HEADERS)
    with pytest.raises(probe.ProbeError, match="status 403, no refusal"):
        probe.ask(Site(status=403), HOST)
    # The gateway itself refused the forged header: that is not Cloudflare.
    with pytest.raises(probe.ProbeError, match="gateway: CF-Connecting-IP"):
        probe.ask(_GatewayRefuses(), HOST)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"trace": b"h=x"}, "status 200, no address"),
        ({"trace": b"ip=<script>"}, "status 200, no address"),
        ({"status": 200}, "status 200, no refusal"),
        ({"status": 302}, "status 302, no refusal"),
        ({"status": 502}, "status 502, no refusal"),
        ({"headers": {}}, f"status {REFUSAL}, no refusal"),
        ({"echo": False}, "did not take the request id"),
        (
            {"headers": {**GATEWAY, "X-Request-Id": "old"}, "echo": False},
            "did not take the request id",
        ),
    ],
)
def test_an_unclear_answer_is_a_problem(change: dict[str, Any], message: str) -> None:
    with pytest.raises(probe.ProbeError, match=message):
        probe.ask(Site(**change), HOST)


def test_a_failed_trace_and_a_network_error_are_problems() -> None:
    def refused(call: Any, timeout: int) -> Any:
        raise urllib.error.HTTPError(call.full_url, 404, "x", _message({}), None)

    with pytest.raises(probe.ProbeError, match="status 404, no address"):
        probe.ask(refused, HOST)

    def broken(call: Any, timeout: int) -> Any:
        raise TimeoutError

    with pytest.raises(probe.ProbeError, match="TimeoutError"):
        probe.ask(broken, HOST)


@pytest.mark.parametrize(
    ("own", "logged"),
    [
        (OWN, OWN),
        (OWN, "203.0.x.x"),
        (OWN, "203.0.0.0/16"),
        ("2001:db8:1::7", "2001:db8:1::7"),
        ("2001:db8:1::7", "2001:db8:x"),
        ("2001:db8:1::7", "2001:db8::/32"),
        ("2001:db8:1234:5678::1", "2001:db8:xx"),
        ("2001:db8:1:2:3:4:5:6", "2001:db8:x"),
        ("2001::5", "2001:x"),
    ],
)
def test_every_form_of_the_collector_is_a_proof(own: str, logged: str) -> None:
    record = probe.ask(Site(trace=f"ip={own}".encode()), HOST)
    assert probe.problems(record, _log(record, logged)) == []


def test_the_short_form_follows_the_rules_of_the_collector() -> None:
    rules = (ROOT / "platform/addons/logs/files/collect.yaml").read_text("utf-8")
    places = [rules.index(f"r'{rule}', \"${{net}}x\"") for rule in probe.SHORTEN]
    assert places == sorted(places)


def _collected(text: str) -> str:
    """Return the text after the rules of the collector for a program line."""
    rules = (ROOT / "platform/addons/logs/files/collect.yaml").read_text("utf-8")
    start = rules.index("PRIVATE KEY")
    found = re.findall(r"""replace\(text, r'(.*?)', "(.*?)"\)""", rules[start - 60 :])
    assert len(found) > 12
    for rule, new in found:
        text = re.sub(rule, re.sub(r"\$\{(\w+)\}", r"\\g<\1>", new), text)
    return text


@pytest.mark.parametrize("own", ["203.0.113.7", "2001:db8:1234:5678::1", "2001::5"])
def test_a_line_of_the_gateway_survives_the_collector(own: str) -> None:
    record = probe.ask(Site(trace=f"ip={own}".encode()), HOST)
    lines = [_collected(_line(item["id"], own)) for item in record["requests"]]
    assert not any(own in line for line in lines)
    log = "\n".join(json.dumps({"_msg": line, "kind": "app"}) for line in lines)
    assert probe.problems(record, log) == []
    # The older name of the field makes a rule cut the line, so nothing is proven.
    old = [
        _collected(
            _line(item["id"], own).replace("caller_digest", "credential_digest_prefix")
        )
        for item in record["requests"]
    ]
    broken = "\n".join(json.dumps({"_msg": line, "kind": "app"}) for line in old)
    assert "no access record" in "".join(probe.problems(record, broken))


def test_only_the_access_record_proves_the_address() -> None:
    record = probe.ask(Site(), HOST)
    events = "\n".join(_event(item["id"]) for item in record["requests"])
    found = probe.problems(record, events)
    assert len(found) == len(record["requests"])
    assert all("no access record of the gateway" in text for text in found)
    # Another line of the request with the forged address is still a defect.
    line = json.dumps({"_msg": f"{record['requests'][0]['id']} {probe.FORGED}"})
    assert probe.problems(record, f"{_log(record)}\n{line}") == [
        "none: the line has the forged address"
    ]


def test_each_defect_of_the_log_is_reported() -> None:
    record = probe.ask(Site(refused={"Forwarded"}), HOST)
    log = _log(record)
    assert probe.problems(record, log) == []
    plain = record["requests"][0]["id"]
    assert probe.problems(record, log.replace(plain, "gone")) == [
        f"none: no line of the gateway with request id {plain}"
    ]
    forged = probe.problems(record, _log(record, "198.51.x.x"))
    assert "none: the line has the forged address" in forged
    wrong = "none: the field client_address is not the real address"
    assert wrong in forged
    # A longer address, two addresses, and the one of the proxy.
    for address in ("203.0.113.70", f"203.0.x.x, {probe.FORGED}", "10.42.0.9"):
        assert wrong in probe.problems(record, _log(record, address))
    assert wrong in probe.problems(record, log.replace("client_address", "peer"))
    refused = record["requests"][-1]["id"]
    line = json.dumps({"_msg": f"request {refused} from 203.0.x.x"})
    assert probe.problems(record, f"{log}\n{line}") == [
        "Forwarded: refused outside, but the gateway has a line"
    ]
    with pytest.raises(probe.ProbeError, match="not one JSON object"):
        probe.problems(record, "plain text")
    record["requests"] = []
    with pytest.raises(probe.ProbeError, match="not complete"):
        probe.problems(record, log)


def test_main_runs_both_steps_and_never_prints_an_address(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    record, log = tmp_path / "record.json", tmp_path / "log.json"
    asking = ["ask", "--host", HOST, "--record", str(record)]
    assert probe.main(asking, Site(refused={"Forwarded"})) == 0
    log.write_text(_log(json.loads(record.read_text("utf-8"))), encoding="utf-8")
    checking = ["check", "--record", str(record), "--log", str(log)]
    assert record.stat().st_mode & 0o777 == 0o600
    assert probe.main(checking) == 0
    good = capsys.readouterr().out
    assert "The client address is not proven yet" in good
    assert "- Forwarded: refused outside, request id " in good
    assert "ok: 7 requests have the real address, none a forged one" in good
    log.write_text("", encoding="utf-8")
    assert probe.main(checking) == 1
    log.write_text("{", encoding="utf-8")
    assert probe.main(checking) == 1
    log.unlink()
    assert probe.main(checking) == 1
    assert "log.json: FileNotFoundError" in capsys.readouterr().out
    assert probe.main(asking, Site()) == 1
    assert "exists: delete it" in capsys.readouterr().out
    record.unlink()
    assert probe.main(asking, Site(status=502)) == 1
    assert not record.exists()
    assert OWN not in good + capsys.readouterr().out


def test_only_the_two_hosts_of_the_gateway_can_be_asked() -> None:
    with pytest.raises(SystemExit):
        probe.main(["ask", "--host", "example.com", "--record", "x"], Site())


def test_the_host_of_test_needs_a_login_that_no_file_and_no_output_holds(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = tmp_path / "record.json"
    asking = ["ask", "--host", TEST, "--record", str(record)]
    for value in ("", "not a token"):
        monkeypatch.setenv("CF_ACCESS_TOKEN", value)
        assert probe.main(asking, Site()) == 1
        assert "must hold the token" in capsys.readouterr().out
    monkeypatch.setenv("CF_ACCESS_TOKEN", LOGIN)
    # Test has its routes: 401, not the 404 of a host without them.
    assert probe.main(asking, Site(status=404)) == 1
    site = Site(status=401)
    assert probe.main(asking, site) == 0
    assert len(site.calls) == len(probe.HEADERS) + 2
    assert all(call.get_header("Cf-access-token") == LOGIN for call in site.calls)
    assert LOGIN not in record.read_text("utf-8") + capsys.readouterr().out
    # The public host never gets it.
    record.unlink()
    public = Site()
    assert probe.main(["ask", "--host", HOST, "--record", str(record)], public) == 0
    assert not any(call.has_header("Cf-access-token") for call in public.calls)
