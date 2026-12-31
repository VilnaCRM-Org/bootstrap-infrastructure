"""Prove from outside which client address the API gateway sees (S16.11, issue 550).

Two steps, both read-only:

* ``ask`` sends one plain request and one request per forged address header to
  ``/api/users`` of the host ``api``, each with a request id of its own. The gateway
  must refuse it with 401 and repeat that id: it logs every refusal, but only a sample
  of what it lets through. Cloudflare may refuse a forged request itself with 403. It
  writes a record with the ids and the address that Cloudflare saw
  (``/cdn-cgi/trace``).
* ``check`` reads that record and the lines of the gateway for those ids, as the log
  store returns them. Every request that reached the gateway must have its access
  record, with the real address in the field ``client_address``, and no line of it may
  hold the forged one. The other lines of a request, like its metric event, have no
  address and prove nothing.

The host of test is behind Cloudflare Access. There ``ask`` needs the token of your own
login in ``CF_ACCESS_TOKEN``, like ``gateway_smoke.py``. It goes only to that host and
is never written down.

Only the second step proves the client address: the answer of a gateway does not show
it. The record holds the public address of the computer that asked, so it stays local,
and no output names it.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.request
from collections.abc import Iterator, Mapping, Sequence
from http.client import HTTPException
from pathlib import Path
from typing import Any

from _gateway_probe import MARKER, PRIVATE
from _release_http import Opener, default_opener

TEST_HOST = "api.vilnacrmtest.com"
HOSTS = ("api.vilnacrm.com", TEST_HOST)
TOKEN = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
REQUEST_ID = "X-Request-Id"
# The words to search the log for. The collector cuts nothing out of such an id.
ID_PREFIX = "address-probe"
FIELD = "client_address"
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
# The collector owns the rules. Its rules that shorten an address of IPv6 are read from
# its file, so that there is no second copy of them.
COLLECTOR = (
    Path(__file__).resolve().parents[1] / "platform/addons/logs/files/collect.yaml"
)
SHORTEN = re.compile(r"""replace\(text, r'(.*?)', "\$\{net\}x"\)""")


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


def own_address(opener: Opener, host: str, access: Mapping[str, str]) -> str:
    """Return the address that Cloudflare sees for this computer."""
    status, _headers, body = _get(opener, host, TRACE_PATH, access)
    lines = body.decode("utf-8", "replace").splitlines() if status == 200 else []
    found = dict(line.partition("=")[::2] for line in lines).get("ip", "")
    try:
        return str(ipaddress.ip_address(found))
    except ValueError:
        raise ProbeError(f"{host}{TRACE_PATH}: status {status}, no address") from None


def ask_once(
    opener: Opener, host: str, header: str, access: Mapping[str, str]
) -> dict[str, Any]:
    """Send one request, with one forged header unless it is ``PLAIN``."""
    value = f"for={FORGED}" if header == "Forwarded" else FORGED
    forged = {} if header == PLAIN else {header: value}
    name = f"{ID_PREFIX}-{secrets.token_hex(8)}"
    extra = {**access, **forged, REQUEST_ID: name}
    status, headers, _body = _get(opener, host, PRIVATE, extra)
    if status == 403 and header != PLAIN and not headers.get(MARKER):
        return {"header": header, "id": name, "reached": False}
    if status != 401 or not headers.get(MARKER):
        raise ProbeError(
            f"{host}: status {status}, no refusal of the gateway: {header}"
        )
    # Nobody else can know the id, so the answer is also not from a cache.
    if headers.get(REQUEST_ID) != name:
        raise ProbeError(f"{host}: the gateway did not take the request id: {header}")
    return {"header": header, "id": name, "reached": True}


def ask(opener: Opener, host: str, login: str = "") -> dict[str, Any]:
    """Return the record of one run."""
    access = {"cf-access-token": login} if login else {}
    address = own_address(opener, host, access)
    requests = [ask_once(opener, host, header, access) for header in (PLAIN, *HEADERS)]
    return {"host": host, "address": address, "requests": requests}


def shorten_rules() -> list[str]:
    """Return the collector's rules for an address of IPv6, in their order."""
    found = SHORTEN.findall(COLLECTOR.read_text(encoding="utf-8"))
    if not found:
        raise ProbeError(f"{COLLECTOR.name} has no rule that shortens an address")
    return found


def spellings(address: str) -> tuple[str, ...]:
    """Return the full address and the short forms that the collector writes."""
    if ":" in address:
        first, short = ":".join(address.split(":")[:2]), address
        for rule in shorten_rules():
            short = re.sub(rule, r"\g<net>x", short)
        return (address, short, f"{first}::/32")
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


def _is_record(line: Any, name: str) -> bool:
    """Return whether this is the access record of the request, not another line."""
    return "record" in _values(line, "kind") and _values(line, "request_id") == {name}


def _address_problems(name: str, lines: list[Any], real: Sequence[str]) -> list[str]:
    """Return what is wrong with the addresses in the lines of one request."""
    found = []
    records = [line for line in lines if _is_record(line, name)]
    if not records:
        found.append(f"no access record of the gateway with request id {name}")
    if any(_holds(line, spellings(FORGED)) for line in lines):
        found.append("the line has the forged address")
    values = [_values(line, FIELD) for line in records]
    if not all(value and value <= set(real) for value in values):
        found.append(f"the field {FIELD} is not the real address")
    return found


def _request_problems(
    item: Mapping[str, Any], own: list[Any], real: Sequence[str]
) -> list[str]:
    """Return what the lines of one request do not prove."""
    if not item["reached"]:
        return ["refused outside, but the gateway has a line"] if own else []
    if not own:
        return [f"no line of the gateway with request id {item['id']}"]
    return _address_problems(item["id"], own, real)


def problems(record: Mapping[str, Any], log: str) -> list[str]:
    """Return what the lines of the gateway do not prove, empty when all is proven."""
    lines, found = _lines(log), []
    if [item["header"] for item in record["requests"]] != [PLAIN, *HEADERS]:
        raise ProbeError("the record is not complete: run `ask` again")
    real = spellings(record["address"])
    for item in record["requests"]:
        own = [line for line in lines if _holds(line, (item["id"],))]
        wrong = _request_problems(item, own, real)
        found.extend(f"{item['header']}: {text}" for text in wrong)
    return found


def _cmd_ask(args: argparse.Namespace, opener: Opener) -> int:
    if args.record.exists():
        raise ProbeError(f"{args.record} exists: delete it or name another file")
    login = ""
    if args.host == TEST_HOST:
        login = os.environ.get("CF_ACCESS_TOKEN", "").strip()
        if not TOKEN.fullmatch(login):
            raise ProbeError("CF_ACCESS_TOKEN must hold the token of your Access login")
    record = ask(opener, args.host, login)
    # Only this user may read the address, and an old record is never mixed up.
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    with open(os.open(args.record, flags, 0o600), "w", encoding="utf-8") as target:
        target.write(json.dumps(record, indent=2) + "\n")
    for item in record["requests"]:
        state = "answered by the gateway" if item["reached"] else "refused outside"
        print(f"- {item['header']}: {state}, request id {item['id']}")
    print("The client address is not proven yet: run `check` with the gateway log.")
    return 0


def _cmd_check(args: argparse.Namespace, _opener: Opener) -> int:
    try:
        record = json.loads(args.record.read_text(encoding="utf-8"))
        found = problems(record, args.log.read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ProbeError(
            f"cannot read {args.record} and {args.log}: {type(error).__name__}"
        ) from None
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
