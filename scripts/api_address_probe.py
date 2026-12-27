"""Prove from outside which client address the API gateway sees (S16.11, issue 550).

Two steps, both read-only and without a credential:

* ``ask`` sends one plain request and one request per forged address header to
  ``/version.json`` of the host ``api``. The gateway must answer 200, fresh from the
  origin. Cloudflare may refuse a forged request itself with 403. It writes a record
  with the ray id of every answer and the address that Cloudflare saw
  (``/cdn-cgi/trace``).
* ``check`` reads that record and the lines of the gateway for those ray ids, as the
  log store returns them. Every request that reached the gateway must have its line,
  with the real address in the field that ``--field`` names, and nowhere the forged one.

Only the second step proves the client address: the answer of a gateway does not show
it. The record holds the public address of the computer that asked, so it stays local,
and no output names it.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import secrets
import sys
import urllib.error
import urllib.request
from collections.abc import Iterator, Mapping, Sequence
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


def _objects(node: Any) -> Iterator[Mapping[str, Any]]:
    """Yield every object of a log line, also one that a value holds as JSON text."""
    if isinstance(node, str) and node.startswith("{"):
        try:
            node = json.loads(node)
        except ValueError:
            return
    if isinstance(node, Mapping):
        yield node
        for item in node.values():
            yield from _objects(item)


def _values(line: Any, field: str) -> set[str]:
    """Return the values of a field; the store may flatten it to ``a.b.field``."""
    return {
        str(value)
        for node in _objects(line)
        for key, value in node.items()
        if key == field or key.endswith(f".{field}")
    }


def _texts(node: Any) -> list[str]:
    """Return every value of a log line as text, the nested ones as well."""
    if isinstance(node, Mapping):
        return [text for item in node.values() for text in _texts(item)]
    if isinstance(node, list):
        return [text for item in node for text in _texts(item)]
    return [str(node)]


def _lines(text: str) -> list[Any]:
    """Return every JSON line."""
    try:
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    except ValueError:
        raise ProbeError("the log is not one JSON object per line") from None


def _holds(line: Any, parts: Sequence[str]) -> bool:
    """Return whether one of the values holds one of these parts."""
    return any(part in text for text in _texts(line) for part in parts)


def _address_problems(lines: list[Any], real: Sequence[str], field: str) -> list[str]:
    """Return what is wrong with the addresses in the lines of one request."""
    found = []
    if any(_holds(line, spellings(FORGED)) for line in lines):
        found.append("the line has the forged address")
    values = [_values(line, field) for line in lines]
    if not all(value and value <= set(real) for value in values):
        found.append(f"the field {field} is not the real address")
    return found


def _request_problems(
    item: Mapping[str, Any], own: list[Any], real: Sequence[str], field: str
) -> list[str]:
    """Return what the lines of one request do not prove."""
    if not item["reached"]:
        return ["refused outside, but the gateway has a line"] if own else []
    if not own:
        return [f"no line of the gateway with ray id {item['ray']}"]
    return _address_problems(own, real, field)


def problems(record: Mapping[str, Any], log: str, field: str) -> list[str]:
    """Return what the lines of the gateway do not prove, empty when all is proven."""
    lines, found = _lines(log), []
    if [item["header"] for item in record["requests"]] != [PLAIN, *HEADERS]:
        raise ProbeError("the record is not complete: run `ask` again")
    real = spellings(record["address"])
    for item in record["requests"]:
        own = [line for line in lines if _holds(line, (item["ray"],))]
        wrong = _request_problems(item, own, real, field)
        found.extend(f"{item['header']}: {text}" for text in wrong)
    return found


def _cmd_ask(args: argparse.Namespace, opener: Opener) -> int:
    if args.record.exists():
        raise ProbeError(f"{args.record} exists: delete it or name another file")
    record = ask(opener, args.host)
    # Only this user may read the address, and an old record is never mixed up.
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    with open(os.open(args.record, flags, 0o600), "w", encoding="utf-8") as target:
        target.write(json.dumps(record, indent=2) + "\n")
    for item in record["requests"]:
        state = "answered by the gateway" if item["reached"] else "refused outside"
        print(f"- {item['header']}: {state}, ray id {item['ray']}")
    print("The client address is not proven yet: run `check` with the gateway log.")
    return 0


def _cmd_check(args: argparse.Namespace, _opener: Opener) -> int:
    record = json.loads(args.record.read_text(encoding="utf-8"))
    found = problems(record, args.log.read_text(encoding="utf-8"), args.field)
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
    checking.add_argument(
        "--field", required=True, help="the field of the client address in the log"
    )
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
