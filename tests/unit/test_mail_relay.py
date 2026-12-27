"""Unit tests of the mail relay checks and their workflow (issues 765 and 774)."""

from __future__ import annotations

import http.client
import smtplib
import sys
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import mail_relay  # noqa: E402

WORKFLOW = ROOT / ".github" / "workflows" / "mail-relay-usage.yml"
GOOD = (
    "mx.example.net; dkim=pass (good; key) header.i=@example.test;\r\n"
    " spf=pass smtp.mailfrom=relay.test; dmarc=pass (p=NONE) header.from=example.test"
)


class _Relay:
    """A fake SMTP client that records the calls."""

    calls: list[str] = []

    def __init__(self, host: str, port: int, **options: Any) -> None:
        self.calls.append(f"{type(self).__name__} {host}:{port} {sorted(options)}")

    def __enter__(self) -> _Relay:
        return self

    def __exit__(self, *_args: object) -> None:
        self.calls.append("quit")

    def starttls(self, context: Any) -> None:
        assert context.check_hostname
        self.calls.append("starttls")

    def ehlo(self) -> None:
        self.calls.append("ehlo")


class _Direct(_Relay):
    """The client with TLS from the first byte."""


def test_the_handshake_uses_checked_tls_and_no_login(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_Relay, "calls", [])
    monkeypatch.setattr(smtplib, "SMTP", _Relay)
    monkeypatch.setattr(smtplib, "SMTP_SSL", _Direct)
    mail_relay.handshake("relay.test", 587)
    mail_relay.handshake("relay.test", 465)
    assert _Relay.calls == [
        "_Relay relay.test:587 ['timeout']",
        "starttls",
        "ehlo",
        "quit",
        "_Direct relay.test:465 ['context', 'timeout']",
        "ehlo",
        "quit",
    ]


def test_ports_names_each_port_that_fails(capsys: pytest.CaptureFixture[str]) -> None:
    def connect(_host: str, port: int) -> None:
        if port == 587:
            raise TimeoutError
        if port == 465:
            raise smtplib.SMTPServerDisconnected

    assert mail_relay.main(["ports"], connect=connect) == 1
    out = capsys.readouterr().out
    assert "FAIL smtp-relay.brevo.com:587 failed (TimeoutError)" in out
    assert "smtp-relay.brevo.com:2525 open, TLS good" in out
    assert "465 failed (SMTPServerDisconnected)" in out
    argv = ["ports", "--host", "relay.test", "--port", "2525"]
    assert mail_relay.main(argv, connect=connect) == 0
    assert capsys.readouterr().out == "relay.test:2525 open, TLS good\nPASS\n"


def _mail(tmp_path: Path, *results: str) -> str:
    text = "".join(f"Authentication-Results: {result}\r\n" for result in results)
    path = tmp_path / "mail.eml"
    path.write_text(f"{text}From: a@example.test\r\n\r\nbody\r\n", encoding="utf-8")
    return str(path)


def _headers(path: str) -> int:
    server = ["--server", "mx.example.net", "--domain", "example.test"]
    return mail_relay.main(["headers", *server, path])


def test_a_mail_that_passed_all_three(tmp_path: Path) -> None:
    assert _headers(_mail(tmp_path, GOOD)) == 0


@pytest.mark.parametrize(
    ("old", "new", "finding"),
    [
        ("spf=pass", "spf=softfail", "spf did not pass"),
        ("dkim=pass", "dkim=fail", "dkim did not pass"),
        ("dmarc=pass", "dmarc=none", "dmarc did not pass"),
        ("dmarc=pass", "dmarc=passed", "dmarc did not pass"),
        ("from=example.test", "from=other.test", "not for example.test"),
        ("from=example.test", "from=example.test.evil", "not for example.test"),
    ],
)
def test_a_mail_that_failed_one(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    old: str,
    new: str,
    finding: str,
) -> None:
    assert _headers(_mail(tmp_path, GOOD.replace(old, new))) == 1
    assert finding in capsys.readouterr().out


def test_a_header_of_the_sender_does_not_count(tmp_path: Path) -> None:
    bad = GOOD.replace("spf=pass", "spf=fail")
    assert _headers(_mail(tmp_path, bad, GOOD)) == 1
    assert _headers(_mail(tmp_path, GOOD.replace("mx.example", "mx.evil"))) == 2
    assert _headers(_mail(tmp_path, "; spf=pass")) == 2
    assert _headers(_mail(tmp_path)) == 2
    assert _headers(str(tmp_path / "missing.eml")) == 2


def test_a_mail_object_works_too() -> None:
    mail = EmailMessage()
    mail["Authentication-Results"] = " ".join(GOOD.split())
    assert mail_relay.check_headers(mail, "MX.example.net", "Example.test") == []


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (b'{"requests": 239}', 0),
        (b'{"requests": 240}', 1),
        (b'{"requests": 301}', 1),
        (b'{"requests": -1}', 2),
        (b'{"requests": true}', 2),
        (b'{"requests": "9"}', 2),
        (b"{}", 2),
        (b"[]", 2),
        (b"no json", 2),
    ],
)
def test_usage_alerts_from_80_percent(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    body: bytes,
    code: int,
) -> None:
    monkeypatch.setenv(mail_relay.KEY_NAME, "the-key")

    def report(key: str) -> bytes:
        assert key == "the-key"
        return body

    assert mail_relay.main(["usage"], report=report) == code
    printed = capsys.readouterr()
    assert "the-key" not in printed.out + printed.err
    assert ("Fallback: Mailjet" in printed.out) is (code == 1)


def test_usage_needs_a_key_and_a_limit_above_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(mail_relay.KEY_NAME, raising=False)
    assert mail_relay.main(["usage"]) == 2
    with pytest.raises(SystemExit):
        mail_relay.main(["usage", "--limit", "0"])
    assert mail_relay.parse(["usage", "--limit", "100"]).limit == 100


class _Connection:
    """A fake HTTPS connection."""

    status = 200
    error: Exception | None = None

    def __init__(self, host: str, **_options: Any) -> None:
        assert host == "api.brevo.com"

    def request(self, method: str, path: str, headers: dict[str, str]) -> None:
        assert (method, path) == ("GET", mail_relay.API_PATH)
        assert headers == {"api-key": "the-key"}
        if self.error:
            raise self.error

    def getresponse(self) -> _Connection:
        return self

    def read(self) -> bytes:
        return b"body"

    def close(self) -> None:
        """Do nothing."""


def test_the_report_comes_from_the_api(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(http.client, "HTTPSConnection", _Connection)
    assert mail_relay.api_report("the-key") == b"body"
    monkeypatch.setattr(_Connection, "status", 401)
    with pytest.raises(mail_relay.InputError, match="HTTP 401"):
        mail_relay.api_report("the-key")
    monkeypatch.setattr(_Connection, "error", OSError("the-key"))
    with pytest.raises(mail_relay.InputError, match="OSError$"):
        mail_relay.api_report("the-key")


def test_a_key_with_a_line_break_never_reaches_a_message(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """http.client would repeat a bad header value, and the issue is public."""
    seen: list[str] = []
    args = mail_relay.parse(["usage"])

    def report(key: str) -> bytes:
        seen.append(key)
        return b'{"requests": 1}'

    monkeypatch.setenv(mail_relay.KEY_NAME, "the-key\n")
    assert mail_relay.run(args, lambda host, port: None, report) == []
    assert seen == ["the-key"]
    monkeypatch.setenv(mail_relay.KEY_NAME, "the-key\nX: y")
    assert mail_relay.main(["usage"]) == 2
    assert "the-key" not in "".join(capsys.readouterr())


def test_the_workflow_is_off_and_gives_the_key_to_one_step() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    workflow: dict[Any, Any] = yaml.safe_load(text)
    assert set(workflow[True]) == {"schedule", "workflow_dispatch"}
    assert workflow["permissions"] == {}
    job = workflow["jobs"]["usage"]
    assert job["if"].startswith("vars.MAIL_RELAY_USAGE_ENABLED == 'true' &&")
    assert "github.ref == 'refs/heads/main' &&" in job["if"]
    assert "github.triggering_actor == github.actor" in job["if"]
    assert job["needs"] == "dispatch-guard"
    assert job["environment"] == "mail-relay"
    assert job["permissions"] == {"contents": "read", "issues": "write"}
    guard = workflow["jobs"]["dispatch-guard"]
    assert guard["with"]["allowlist"] == "Kravalg,dmytrocraft"
    assert text.count("secrets.") == 1
    (reader,) = [s for s in job["steps"] if "MAIL_RELAY_API_KEY" in s.get("env", {})]
    assert "python3 -I scripts/mail_relay.py usage" in reader["run"]
    assert "GH_TOKEN" not in reader["env"]
