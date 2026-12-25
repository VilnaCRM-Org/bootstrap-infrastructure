"""Check the outbound mail relay (issues 765 and 774; docs/mail-relay.md).

ports    Open each port of the relay and finish the TLS handshake. No login, no mail.
headers  A received test mail passed SPF, DKIM and DMARC.
usage    How much of the free daily limit is used. The API key of the relay comes from
         ``MAIL_RELAY_API_KEY`` and is never printed.

Only the standard library, so that ``ports`` can run in a plain Python container on a
server. Exit codes: 0 good, 1 a finding, 2 usage or an unreadable input.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import smtplib
import ssl
import sys
from collections.abc import Callable, Sequence
from email import message_from_bytes
from email.message import Message
from pathlib import Path

HOST = "smtp-relay.brevo.com"
PORTS = (587, 2525, 465)
TLS_PORT = 465
TIMEOUT = 15
DAILY_LIMIT = 300
ALERT_PERCENT = 80
FALLBACK = "Mailjet (in-v3.mailjet.com, port 587)"
API_HOST = "api.brevo.com"
API_PATH = "/v3/smtp/statistics/aggregatedReport?days=1"
KEY_NAME = "MAIL_RELAY_API_KEY"
METHODS = ("spf", "dkim", "dmarc")
COMMENT = re.compile(r"\([^()]*\)")
DMARC_DOMAIN = re.compile(r"header\.from=([a-z0-9.-]+)")


class InputError(Exception):
    """An input or an answer that cannot be judged; the text holds no secret."""


def handshake(host: str, port: int) -> None:
    """Greet the relay with a checked certificate and leave without a login."""
    context = ssl.create_default_context()
    if port == TLS_PORT:
        with smtplib.SMTP_SSL(host, port, timeout=TIMEOUT, context=context) as relay:
            relay.ehlo()
        return
    with smtplib.SMTP(host, port, timeout=TIMEOUT) as relay:
        relay.starttls(context=context)
        relay.ehlo()


def check_ports(
    host: str, ports: Sequence[int], connect: Callable[[str, int], None]
) -> list[str]:
    """Print one line per port; return the ports that do not work."""
    failed = []
    for port in ports:
        try:
            connect(host, port)
        except (OSError, smtplib.SMTPException) as error:
            failed.append(f"{host}:{port} failed ({type(error).__name__})")
        else:
            print(f"{host}:{port} open, TLS good")
    return failed


def results(mail: Message, server: str) -> str:
    """Return what the receiving server itself wrote about the mail.

    A sender can add such a header too, so only the topmost one counts, and it must
    carry the name of the receiving server.
    """
    header = mail.get("Authentication-Results")
    if header is None:
        raise InputError("the mail has no Authentication-Results header")
    text = COMMENT.sub("", " ".join(str(header).split())).lower()
    name, _, rest = text.partition(";")
    if name.split()[:1] != [server.lower()]:
        raise InputError(f"the topmost Authentication-Results is not from {server}")
    return rest


def check_headers(mail: Message, server: str, domain: str) -> list[str]:
    """Return each method that did not pass, and a DMARC result of another domain."""
    parts = [part.strip() for part in results(mail, server).split(";")]
    findings: list[str] = [
        f"{method} did not pass"
        for method in METHODS
        if not any(re.match(rf"{method}=pass\b", part) for part in parts)
    ]
    dmarc = " ".join(part for part in parts if part.startswith("dmarc="))
    if DMARC_DOMAIN.findall(dmarc) != [domain.lower()]:
        findings.append(f"the DMARC result is not for {domain}")
    return findings


def api_report(key: str) -> bytes:
    """Return today's report of the relay."""
    context = ssl.create_default_context()
    connection = http.client.HTTPSConnection(API_HOST, timeout=TIMEOUT, context=context)
    try:
        connection.request("GET", API_PATH, headers={"api-key": key})
        answer = connection.getresponse()
        body = answer.read()
    except (OSError, http.client.HTTPException) as error:
        raise InputError(f"no answer from {API_HOST}: {type(error).__name__}") from None
    finally:
        connection.close()
    if answer.status != 200:
        raise InputError(f"{API_HOST} answered HTTP {answer.status}")
    return body


def check_usage(body: bytes, limit: int) -> list[str]:
    """Print the use of today; return a finding from 80 percent of the limit."""
    try:
        used = json.loads(body)["requests"]
    except (ValueError, KeyError, TypeError):
        used = None
    if not isinstance(used, int) or isinstance(used, bool) or used < 0:
        raise InputError("the report of the relay holds no number of requests")
    line = f"{used} of {limit} mails used today"
    print(line)
    if used * 100 < limit * ALERT_PERCENT:
        return []
    return [f"{line}, the alert is at {ALERT_PERCENT} percent. Fallback: {FALLBACK}"]


def positive(value: str) -> int:
    """Parse a limit above zero, so that the alert can never be off."""
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be above zero")
    return number


def parse(argv: Sequence[str] | None) -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    ports = commands.add_parser("ports", help="check the ports from this machine")
    ports.add_argument("--host", default=HOST)
    ports.add_argument("--port", type=int, action="append", help=f"default {PORTS}")
    headers = commands.add_parser("headers", help="check a received test mail")
    headers.add_argument("--server", required=True, help="for example mx.google.com")
    headers.add_argument("--domain", required=True, help="the domain of the sender")
    headers.add_argument("file", type=Path, help="the mail with all its headers")
    usage = commands.add_parser("usage", help="compare today with the daily limit")
    usage.add_argument("--limit", type=positive, default=DAILY_LIMIT)
    return parser.parse_args(argv)


def run(
    args: argparse.Namespace,
    connect: Callable[[str, int], None],
    report: Callable[[str], bytes],
) -> list[str]:
    """Run one command and return its findings."""
    if args.command == "ports":
        return check_ports(args.host, args.port or PORTS, connect)
    if args.command == "headers":
        mail = message_from_bytes(args.file.read_bytes())
        return check_headers(mail, args.server, args.domain)
    key = os.environ.get(KEY_NAME, "").strip()
    # A bad header value would stand in the error text, and so in a public issue.
    if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
        raise InputError(f"{KEY_NAME} is not set or not a key")
    return check_usage(report(key), args.limit)


def main(
    argv: Sequence[str] | None = None,
    connect: Callable[[str, int], None] = handshake,
    report: Callable[[str], bytes] = api_report,
) -> int:
    """Command line entry point."""
    args = parse(argv)
    try:
        findings = run(args, connect, report)
    except (InputError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    for finding in findings:
        print(f"FAIL {finding}")
    if not findings:
        print("PASS")
    return 1 if findings else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
