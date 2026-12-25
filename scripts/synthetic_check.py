#!/usr/bin/env python3
"""Two checks around test traffic on the running sites (S37.5, S37.16).

* ``leaks`` looks for the values of the shadow tokens in logs, traces, HAR files and
  exported issues, also base64-encoded and inside zip and gzip files. It prints names of
  files only. A file that it cannot open fails the check.
* ``page`` reads the HAR file of pages that a browser loaded with the cookie
  ``vilna_synthetic=qa-agent``. Then a page loads no analytics, tags its Sentry events,
  and no header of ours leaves our hosts. A host that is not named here fails, so a new
  analytics service is found without a list of all of them.

Standard library only. docs/qa-hooks.md has the contract for the frontends.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import io
import json
import re
import sys
import zipfile
import zlib
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from _site_probe import SITES

TOKEN_RE = re.compile(rb"[0-9a-f]{64}")
COOKIE = ("vilna_synthetic", "qa-agent")
HEADERS = {"x-vilna-shadow", "x-vilna-synthetic", "x-vilna-variant"}
DOMAINS = {"test": "vilnacrmtest.com", "prod": "vilnacrm.com"}
# Own hosts without a page: the API and the relay of the flags.
OWN = ("api", "flags")
SENTRY = re.compile(r"(?:[a-z0-9-]+\.)*ingest(?:\.[a-z]{2})?\.sentry\.io|sentry\.io")
# Only these items of an envelope have tags. A session or a report of losses has none.
TAGGED = {"event", "transaction"}
MAX_FILE = 256 * 1024 * 1024
MAX_DEPTH = 4
UNREADABLE = (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, OSError)


class CheckError(Exception):
    """A check failed; the message never holds a token."""


# --------------------------------------------------------------------- leaks


def forms(token: bytes) -> list[bytes]:
    """Return the token and the parts of its base64 text at each of the 3 offsets."""
    found = [token]
    for shift in range(3):
        text = base64.b64encode(bytes(shift) + token)
        # The first and the last characters also depend on the bytes around the token.
        found.append(text[4 if shift else 0 : -4])
    return found


def _packed(name: str, data: bytes) -> Iterator[tuple[str, bytes]]:
    """Yield the files inside a zip or gzip file, each within the limit of size."""
    try:
        if data.startswith(b"\x1f\x8b"):
            with gzip.open(io.BytesIO(data)) as handle:
                content = handle.read(MAX_FILE + 1)
            if len(content) > MAX_FILE:
                raise CheckError(f"{name}: too large")
            yield f"{name}!", content
        elif zipfile.is_zipfile(io.BytesIO(data)):
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if sum(item.file_size for item in archive.infolist()) > MAX_FILE:
                    raise CheckError(f"{name}: too large")
                for item in archive.infolist():
                    yield f"{name}!{item.filename}", archive.read(item)
    except UNREADABLE:
        raise CheckError(f"{name}: cannot be opened") from None


def holding(
    name: str, data: bytes, wanted: Sequence[bytes], depth: int = 0
) -> Iterator[str]:
    """Yield the name of each file that holds one of the byte texts."""
    if any(item in data for item in wanted):
        yield name
    for inner, content in _packed(name, data):
        if depth == MAX_DEPTH:
            raise CheckError(f"{name}: packed too deeply")
        yield from holding(inner, content, wanted, depth + 1)


def leaks(token_files: Sequence[Path], roots: Sequence[Path]) -> list[str]:
    """Return the names of the files below ``roots`` that hold a token."""
    wanted: list[bytes] = []
    for path in token_files:
        token = path.read_bytes().strip()
        if not TOKEN_RE.fullmatch(token):
            raise CheckError(f"{path} holds no token of 64 hex digits")
        wanted += forms(token)
    own = {path.resolve() for path in token_files}
    found: list[str] = []
    seen = 0
    for root in roots:
        for path in [root, *sorted(root.rglob("*"))]:
            if not path.is_file() or path.resolve() in own:
                continue
            seen += 1
            if path.stat().st_size > MAX_FILE:
                raise CheckError(f"{path}: too large")
            found += holding(str(path), path.read_bytes(), wanted)
    if not seen:
        raise CheckError("there is no file to search")
    return found


# ---------------------------------------------------------------------- page


def _pairs(items: Any) -> dict[str, str]:
    return {str(item["name"]).lower(): str(item["value"]) for item in items}


def _events(body: str) -> Iterator[Mapping[str, Any]]:
    """Yield the events of a Sentry envelope: a header line before each item."""
    lines = [line for line in body.split("\n")[1:] if line]
    for head, payload in zip(lines[::2], lines[1::2], strict=True):
        if json.loads(head).get("type") in TAGGED:
            yield json.loads(payload)


def _tagged(event: Mapping[str, Any]) -> bool:
    tags = event.get("tags") or {}
    pairs = tags.items() if isinstance(tags, dict) else map(tuple, tags)
    return ("synthetic", COOKIE[1]) in pairs


def _request(request: Mapping[str, Any], own: set[str], allowed: set[str]) -> str:
    """Return what is wrong with one request, or nothing."""
    url = urlsplit(request["url"])
    host = (url.hostname or "").lower()
    if url.scheme in {"data", "blob"} or host in own:
        return ""
    if HEADERS & set(_pairs(request["headers"])):
        return f"{host} got a header of the test tokens"
    if SENTRY.fullmatch(host):
        body = (request.get("postData") or {}).get("text", "")
        if not body:
            return f"{host} got an event that the file does not show"
        if not all(map(_tagged, _events(body))):
            return f"{host} got an event without the tag synthetic"
        return ""
    return "" if host in allowed else f"{host} is no host of ours and not allowed"


def page(har: Any, service: str, environment: str, allowed: set[str]) -> list[str]:
    """Return the problems of the pages in a HAR file."""
    sites = set(SITES[service][environment])
    own = sites | {f"{name}.{DOMAINS[environment]}" for name in OWN}
    try:
        requests = [entry["request"] for entry in har["log"]["entries"]]
        pages = [item for item in requests if urlsplit(item["url"]).hostname in sites]
        problems = [_request(item, own, allowed) for item in requests]
        cookies = [_pairs(item["cookies"]) for item in pages]
    except (KeyError, TypeError, ValueError, AttributeError):
        raise CheckError("the HAR file cannot be read") from None
    if not pages:
        problems.append("the file has no request to the site")
    if any(found.get(COOKIE[0]) != COOKIE[1] for found in cookies):
        problems.append(f"a request to the site had no cookie {'='.join(COOKIE)}")
    return sorted({item for item in problems if item})


# ---------------------------------------------------------------------- main


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Checks around test traffic.")
    commands = parser.add_subparsers(dest="command", required=True)
    search = commands.add_parser("leaks")
    search.add_argument("--token-file", type=Path, action="append", required=True)
    search.add_argument("paths", type=Path, nargs="+")
    look = commands.add_parser("page")
    look.add_argument("--service", choices=sorted(SITES), required=True)
    look.add_argument("--environment", choices=sorted(DOMAINS), required=True)
    look.add_argument("--allow-host", action="append", default=[])
    look.add_argument("har", type=Path)
    return parser


def _run(args: argparse.Namespace) -> list[str]:
    if args.command == "leaks":
        return leaks(args.token_file, args.paths)
    try:
        har = json.loads(args.har.read_bytes())
    except ValueError:
        raise CheckError("the HAR file cannot be read") from None
    return page(har, args.service, args.environment, set(args.allow_host))


def main(argv: Sequence[str] | None = None) -> int:
    """Print the problems and return 1 when there is one."""
    try:
        problems = _run(_parser().parse_args(argv))
    except (CheckError, OSError) as error:
        problems = [str(error)]
    for problem in problems:
        print(f"::error::{problem}", file=sys.stderr)
    if not problems:
        print("nothing found")
    return int(bool(problems))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
