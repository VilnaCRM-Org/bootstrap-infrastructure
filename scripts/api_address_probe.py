"""Prove from outside which client address the API gateway sees (S16.11, issue 550).

Two steps, both read-only and without a credential:

* ``ask`` sends one plain request and one request per forged address header to
  ``/version.json`` of the host ``api``. The gateway must answer 200, fresh from the
  origin. Cloudflare may refuse a forged request itself with 403. It writes a record
  with the ray id of every answer and the address that Cloudflare saw
  (``/cdn-cgi/trace``).
* ``check`` reads that record and the lines of the gateway for those ray ids, as the
  log store returns them. Every request that reached the gateway must have its line,
  with the real address and without the forged one.

Only the second step proves the client address: the answer of a gateway does not show
it. The record holds the public address of the computer that asked, so it stays local,
and no output names it.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import secrets
import sys
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from http.client import HTTPException
from pathlib import Path
from typing import Any

from _release_http import Opener, default_opener
from _site_probe import UNCACHED, VERSION_PATH

HOSTS = ("api.vilnacrm.com", "api.vilnacrmtest.com")
TRACE_PATH = "/cdn-cgi/trace"
TIMEOUT = 15
MAX_BODY = 4096
# TEST-NET-2 (RFC 5737): nobody has this address.
FORGED = "198.51.100.66"
HEADERS = (
    "CF-Connecting-IP",
    "CF_Connecting_IP",
    "True-Client-IP",
    "X-Forwarded-For",
    "X-Real-IP",
    "X_Real_IP",
    "Forwarded",
)
PLAIN = "none"


class ProbeError(Exception):
    """The host gave no clear answer; the message names no address."""


def _get(
    opener: Opener, host: str, path: str, extra: Mapping[str, str]
) -> tuple[int, Any, bytes]:
    """Return status, headers and body of one request; never follow a redirect."""
    headers = {"Cache-Control": "no-cache", "User-Agent": "vilna-site-probe", **extra}
    call = urllib.request.Request(f"https://{host}{path}", headers=headers)
    try:
        with opener(call, timeout=TIMEOUT) as got:
            return got.status, got.headers, got.read(MAX_BODY)
    except urllib.error.HTTPError as error:
        return error.code, error.headers, b""
    except (OSError, HTTPException) as error:
        raise ProbeError(f"{host}{path}: {type(error).__name__}") from None


def own_address(opener: Opener, host: str) -> str:
    """Return the address that Cloudflare sees for this computer."""
    status, _headers, body = _get(opener, host, TRACE_PATH, {})
    lines = body.decode("utf-8", "replace").splitlines() if status == 200 else []
    found = dict(line.partition("=")[::2] for line in lines).get("ip", "")
    try:
        return str(ipaddress.ip_address(found))
    except ValueError:
        raise ProbeError(f"{host}{TRACE_PATH}: status {status}, no address") from None


def _fresh(headers: Any) -> bool:
    """Return whether the answer surely comes from the origin."""
    control = (headers.get("Cache-Control") or "").lower().split(",")
    return (
        "no-store" in [item.strip() for item in control]
        and headers.get("CF-Cache-Status") in UNCACHED
        and not headers.get("Age")
    )


def ask_once(opener: Opener, host: str, header: str) -> dict[str, Any]:
    """Send one request, with one forged header unless it is ``PLAIN``."""
    value = f"for={FORGED}" if header == "Forwarded" else FORGED
    extra = {} if header == PLAIN else {header: value}
    path = f"{VERSION_PATH}?probe={secrets.token_hex(8)}"
    status, headers, _body = _get(opener, host, path, extra)
    ray = str(headers.get("CF-Ray") or "").partition("-")[0]
    if not ray:
        raise ProbeError(f"{host}: an answer without a ray id, header {header}")
    if status == 403 and header != PLAIN:
        return {"header": header, "ray": ray, "reached": False}
    if status != 200 or not _fresh(headers):
        raise ProbeError(f"{host}: status {status} or a cached answer, header {header}")
    return {"header": header, "ray": ray, "reached": True}


def ask(opener: Opener, host: str) -> dict[str, Any]:
    """Return the record of one run."""
    address = own_address(opener, host)
    requests = [ask_once(opener, host, header) for header in (PLAIN, *HEADERS)]
    return {"host": host, "address": address, "requests": requests}


def spellings(address: str) -> tuple[str, ...]:
    """Return the full address and the short forms that the collector writes."""
    if ":" in address:
        # The collector keeps the two first groups in both of its forms.
        first = ":".join(address.split(":")[:2])
        return (address, f"{first}:x", f"{first}::/32")
    first = ".".join(address.split(".")[:2])
    return (address, f"{first}.x.x", f"{first}.0.0/16")


def _texts(node: Any) -> list[str]:
    """Return every value of a log line as text, the nested ones as well."""
    if isinstance(node, Mapping):
        return [text for item in node.values() for text in _texts(item)]
    if isinstance(node, list):
        return [text for item in node for text in _texts(item)]
    return [str(node)]


def _lines(text: str) -> list[list[str]]:
    """Return the values of every JSON line; the store adds the raw line as a text."""
    try:
        return [_texts(json.loads(line)) for line in text.splitlines() if line.strip()]
    except ValueError:
        raise ProbeError("the log is not one JSON object per line") from None


def problems(record: Mapping[str, Any], log: str) -> list[str]:
    """Return what the lines of the gateway do not prove, empty when all is proven."""
    lines, found = _lines(log), []
    real, forged = spellings(record["address"]), spellings(FORGED)
    for item in record["requests"]:
        header, ray = item["header"], item["ray"]
        own = [line for line in lines if any(ray in text for text in line)]
        if not item["reached"]:
            if own:
                found.append(f"{header}: refused outside, but the gateway has a line")
            continue
        if not own:
            found.append(f"{header}: no line of the gateway with ray id {ray}")
        for line in own:
            if any(part in text for text in line for part in forged):
                found.append(f"{header}: the line has the forged address")
            if not any(part in text for text in line for part in real):
                found.append(f"{header}: the line lacks the real address")
    return found


def _cmd_ask(args: argparse.Namespace, opener: Opener) -> int:
    record = ask(opener, args.host)
    args.record.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    for item in record["requests"]:
        state = "answered by the gateway" if item["reached"] else "refused outside"
        print(f"- {item['header']}: {state}, ray id {item['ray']}")
    print("The client address is not proven yet: run `check` with the gateway log.")
    return 0


def _cmd_check(args: argparse.Namespace, _opener: Opener) -> int:
    record = json.loads(args.record.read_text(encoding="utf-8"))
    found = problems(record, args.log.read_text(encoding="utf-8"))
    for line in found:
        print(f"- {line}")
    if not found:
        count = sum(item["reached"] for item in record["requests"])
        print(f"ok: {count} requests have the real address, none a forged one")
    return 1 if found else 0


def main(argv: Sequence[str] | None = None, opener: Opener | None = None) -> int:
    """Run one step and return 0 only when it found no problem."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    steps = parser.add_subparsers(required=True)
    asking = steps.add_parser("ask", help="send the requests and write the record")
    asking.add_argument("--host", required=True, choices=HOSTS)
    asking.set_defaults(run=_cmd_ask)
    checking = steps.add_parser("check", help="compare the record with the log")
    checking.add_argument("--log", required=True, type=Path)
    checking.set_defaults(run=_cmd_check)
    for step in (asking, checking):
        step.add_argument("--record", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        return int(args.run(args, opener or default_opener()))
    except ProbeError as error:
        print(f"- {error}")
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
