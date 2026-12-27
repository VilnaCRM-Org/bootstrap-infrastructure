"""Tests of the outside proof of the client address (S16.11, issue 550)."""

from __future__ import annotations

import email.message
import json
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
FIELD = "client_ip"
FRESH = {"Cache-Control": "private, no-store", "CF-Cache-Status": "DYNAMIC"}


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
        self.status = 200
        self.headers = dict(FRESH)
        self.ray = True
        self.calls: list[Any] = []
        for name, value in change.items():
            setattr(self, name, value)

    def __call__(self, call: Any, timeout: int) -> _Answer:
        assert timeout == probe.TIMEOUT
        self.calls.append(call)
        if call.full_url.endswith(probe.TRACE_PATH):
            return _Answer(200, {}, self.trace)
        sent = {name.lower() for name, _value in call.header_items()}
        status = 403 if sent & {item.lower() for item in self.refused} else self.status
        ray = {"CF-Ray": f"ray{len(self.calls):013d}-FRA"} if self.ray else {}
        headers = self.headers | ray
        if status != 200:
            message = _message(headers)
            raise urllib.error.HTTPError(call.full_url, status, "x", message, None)
        return _Answer(status, headers, b"{}")


def _log(record: dict[str, Any], address: str = "203.0.x.x") -> str:
    """Return the lines of the store, one of them without a relation to the probe."""
    lines = [{"_msg": "other", "list": [1, {"a": probe.FORGED}]}]
    for item in record["requests"]:
        if item["reached"]:
            raw = json.dumps({"ray": item["ray"], "client_ip": address})
            more = {"tags": [{"status": 200}], "note": "{no json"}
            lines.append({"_msg": raw, "http.client_ip": address, "more": more})
    return "\n\n".join(json.dumps(line) for line in lines)


def test_ask_sends_each_forged_header_alone() -> None:
    site = Site()
    record = probe.ask(site, HOST)
    assert (record["host"], record["address"]) == (HOST, OWN)
    headers = [item["header"] for item in record["requests"]]
    assert headers == [probe.PLAIN, *probe.HEADERS]
    assert all(item["reached"] for item in record["requests"])
    assert len({item["ray"] for item in record["requests"]}) == len(headers)
    assert not any("-" in item["ray"] for item in record["requests"])
    trace, plain, *forged = site.calls
    for call in (trace, plain):
        assert probe.FORGED not in str(call.header_items())
    for call, name in zip(forged, probe.HEADERS, strict=True):
        values = [value for _n, value in call.header_items() if probe.FORGED in value]
        want = f"for={probe.FORGED}" if name == "Forwarded" else probe.FORGED
        assert values == [want]
    assert len({call.full_url for call in site.calls}) == len(site.calls)


def test_a_refusal_outside_counts_only_for_a_forged_header() -> None:
    record = probe.ask(Site(refused={"CF-Connecting-IP"}), HOST)
    reached = {item["header"]: item["reached"] for item in record["requests"]}
    assert reached["CF-Connecting-IP"] is False
    assert sum(reached.values()) == len(probe.HEADERS)
    with pytest.raises(probe.ProbeError, match="status 403 or a cached"):
        probe.ask(Site(status=403), HOST)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"trace": b"h=x"}, "status 200, no address"),
        ({"trace": b"ip=<script>"}, "status 200, no address"),
        ({"status": 302}, "status 302 or a cached"),
        ({"status": 502}, "status 502 or a cached"),
        ({"headers": {**FRESH, "Cache-Control": "public"}}, "or a cached"),
        ({"headers": {**FRESH, "CF-Cache-Status": "HIT"}}, "or a cached"),
        ({"headers": {**FRESH, "Age": "4"}}, "or a cached"),
        ({"headers": {}}, "or a cached"),
        ({"ray": False}, "without a ray id"),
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
    ],
)
def test_every_form_of_the_collector_is_a_proof(own: str, logged: str) -> None:
    record = probe.ask(Site(trace=f"ip={own}".encode()), HOST)
    assert probe.problems(record, _log(record, logged), FIELD) == []


def test_each_defect_of_the_log_is_reported() -> None:
    record = probe.ask(Site(refused={"Forwarded"}), HOST)
    log = _log(record)
    assert probe.problems(record, log, FIELD) == []
    plain = record["requests"][0]["ray"]
    assert probe.problems(record, log.replace(plain, "gone"), FIELD) == [
        f"none: no line of the gateway with ray id {plain}"
    ]
    forged = probe.problems(record, _log(record, "198.51.x.x"), FIELD)
    assert "none: the line has the forged address" in forged
    wrong = f"none: the field {FIELD} is not the real address"
    assert wrong in forged
    # A longer address, another field, and no such field.
    for address in ("203.0.113.70", f"203.0.x.x, {probe.FORGED}", "10.42.0.9"):
        assert wrong in probe.problems(record, _log(record, address), FIELD)
    assert "none: the field peer is not the real address" in probe.problems(
        record, log, "peer"
    )
    ray = record["requests"][-1]["ray"]
    line = json.dumps({"_msg": f"trace {ray} from 203.0.x.x"})
    assert probe.problems(record, f"{log}\n{line}", FIELD) == [
        "Forwarded: refused outside, but the gateway has a line"
    ]
    with pytest.raises(probe.ProbeError, match="not one JSON object"):
        probe.problems(record, "plain text", FIELD)
    record["requests"] = []
    with pytest.raises(probe.ProbeError, match="not complete"):
        probe.problems(record, log, FIELD)


def test_main_runs_both_steps_and_never_prints_an_address(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    record, log = tmp_path / "record.json", tmp_path / "log.json"
    asking = ["ask", "--host", HOST, "--record", str(record)]
    assert probe.main(asking, Site(refused={"Forwarded"})) == 0
    log.write_text(_log(json.loads(record.read_text("utf-8"))), encoding="utf-8")
    checking = ["check", "--record", str(record), "--log", str(log)]
    checking += ["--field", FIELD]
    assert record.stat().st_mode & 0o777 == 0o600
    assert probe.main(checking) == 0
    good = capsys.readouterr().out
    assert "The client address is not proven yet" in good
    assert "- Forwarded: refused outside, ray id " in good
    assert "ok: 7 requests have the real address, none a forged one" in good
    log.write_text("", encoding="utf-8")
    assert probe.main(checking) == 1
    log.write_text("{", encoding="utf-8")
    assert probe.main(checking) == 1
    assert probe.main(asking, Site()) == 1
    assert "exists: delete it" in capsys.readouterr().out
    record.unlink()
    assert probe.main(asking, Site(status=502)) == 1
    assert not record.exists()
    assert OWN not in good + capsys.readouterr().out


def test_only_the_two_hosts_of_the_gateway_can_be_asked() -> None:
    with pytest.raises(SystemExit):
        probe.main(["ask", "--host", "example.com", "--record", "x"], Site())
