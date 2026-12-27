#!/usr/bin/env python3
"""Two checks around test traffic on the running sites (S37.5, S37.16).

* ``leaks`` looks for the values of the shadow tokens in logs, traces, HAR files and
  exported issues, also base64-encoded and inside zip and gzip files. It prints names of
  files only. A file that it cannot open fails the check.
  It does not find what somebody hides on purpose in a forged zip.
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
import lzma
import os
import re
import sys
import zipfile
import zlib
from collections.abc import Iterator, Mapping, Sequence
from itertools import chain
from pathlib import Path
from typing import IO, Any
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
EMBEDDED = re.compile(rb";base64,([A-Za-z0-9+/]{20,}={0,2})")
MAX_FILE = 256 * 1024 * 1024
# For all files that one search unpacks, so a small archive cannot cost hours.
MAX_UNPACKED = 1024 * 1024 * 1024
MAX_FILES = 100_000
MAX_DEPTH = 4
# bzip2, xz, zstd, 7z, RAR and the old format of xz.
UNSUPPORTED = (
    b"BZh",
    b"\xfd7zXZ",
    b"\x28\xb5\x2f\xfd",
    b"7z\xbc\xaf\x27\x1c",
    b"Rar!\x1a\x07",
    b"\x5d\x00\x00",
)
UNREADABLE = (
    zipfile.BadZipFile,
    zlib.error,
    lzma.LZMAError,
    EOFError,
    RuntimeError,
    UnicodeDecodeError,
    OSError,
)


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


class Search:
    """Looks for byte texts in files, with one limit for all that it unpacks."""

    def __init__(self, wanted: Sequence[bytes]) -> None:
        self.wanted = wanted
        self.bytes_left, self.files_left = MAX_UNPACKED, MAX_FILES

    def hide(self, name: str) -> str:
        """Return a name that is safe to print: no token, no line break."""
        raw = name.encode("utf-8", "surrogateescape")
        for item in self.wanted:
            raw = raw.replace(item, b"[token]")
        text = raw.decode("utf-8", "replace").replace("%", "%25")
        return "".join(char if char.isprintable() else "?" for char in text)

    def read(self, path: Path) -> bytes:
        """Return the content; no error names a token that is in the path."""
        try:
            with path.open("rb") as handle:
                content = handle.read(MAX_FILE + 1)
        except OSError:
            raise CheckError(f"{self.hide(str(path))}: cannot be read") from None
        if len(content) > MAX_FILE:
            raise CheckError(f"{self.hide(str(path))}: too large")
        return content

    def _unpack(self, name: str, handle: IO[bytes]) -> bytes:
        """Return one member, and never read more than the limits allow."""
        content = handle.read(min(MAX_FILE, self.bytes_left) + 1)
        self._take(name, len(content))
        if len(content) > MAX_FILE:
            raise CheckError(f"{self.hide(name)}: too large")
        return content

    def _take(self, name: str, size: int) -> None:
        self.bytes_left -= size
        self.files_left -= 1
        if self.bytes_left < 0 or self.files_left < 0:
            raise CheckError(f"{self.hide(name)}: too large")

    def _packed(self, name: str, data: bytes) -> Iterator[tuple[str, bytes]]:
        """Yield the files inside a zip or gzip file; refuse the other formats."""
        if data.startswith(UNSUPPORTED):
            raise CheckError(f"{self.hide(name)}: unpack this format first")
        try:
            if data.startswith(b"\x1f\x8b"):
                with gzip.open(io.BytesIO(data)) as handle:
                    content = self._unpack(name, handle)
                yield f"{name}!", content
            elif zipfile.is_zipfile(io.BytesIO(data)):
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    for item in archive.infolist():
                        with archive.open(item) as handle:
                            content = self._unpack(name, handle)
                        yield f"{name}!{item.filename}", content
        except UNREADABLE:
            raise CheckError(f"{self.hide(name)}: cannot be opened") from None

    def _embedded(self, name: str, data: bytes) -> Iterator[tuple[str, bytes]]:
        """Yield the files in base64, as the zip in the HTML report of Playwright."""
        for found in EMBEDDED.finditer(data):
            text = found.group(1)
            content = base64.b64decode(text[: len(text) // 4 * 4])
            self._take(name, len(content))
            yield f"{name}!base64", content

    def holding(self, name: str, data: bytes, depth: int = 0) -> Iterator[str]:
        """Yield the printable name of each file with a hit in its name or content."""
        raw = name.encode("utf-8", "surrogateescape")
        if any(item in data or item in raw for item in self.wanted):
            yield self.hide(name)
        for inner, content in chain(
            self._packed(name, data), self._embedded(name, data)
        ):
            if depth == MAX_DEPTH:
                raise CheckError(f"{self.hide(name)}: packed too deeply")
            yield from self.holding(inner, content, depth + 1)


def _refuse(error: OSError) -> None:
    raise error


def _files(roots: Sequence[Path], own: set[Path]) -> Iterator[Path]:
    """Yield the files; a folder that cannot be read, or is a link, is an error."""
    for root in roots:
        root.stat()
        names = [root]
        for folder, below, files in os.walk(root, onerror=_refuse):
            # The walk does not follow a link, so its files would go unseen.
            for link in (Path(folder, name) for name in below):
                if link.is_symlink():
                    raise OSError(0, "a link to a folder is not searched", str(link))
            names += [Path(folder, name) for name in sorted(files)]
        yield from (
            path for path in names if path.is_file() and path.resolve() not in own
        )


def leaks(token_files: Sequence[Path], roots: Sequence[Path]) -> list[str]:
    """Return the names of the files below ``roots`` that hold a token."""
    wanted: list[bytes] = []
    for path in token_files:
        token = path.read_bytes().strip()
        if not TOKEN_RE.fullmatch(token):
            raise CheckError(f"{path} holds no token of 64 hex digits")
        wanted += forms(token)
    search = Search(wanted)
    try:
        files = list(_files(roots, {path.resolve() for path in token_files}))
    except OSError as error:
        name = search.hide(str(error.filename))
        raise CheckError(f"{name}: {error.strerror}") from None
    if not files:
        raise CheckError("there is no file to search")
    found: list[str] = []
    for path in files:
        found += search.holding(str(path), search.read(path))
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


def _visits(requests: Sequence[Mapping[str, Any]], sites: set[str]) -> Iterator[str]:
    """Yield what is wrong with the cookies of the requests to the site."""
    pages = [item for item in requests if urlsplit(item["url"]).hostname in sites]
    if not pages:
        yield "the file has no request to the site"
    if any(_pairs(item["cookies"]).get(COOKIE[0]) != COOKIE[1] for item in pages):
        yield f"a request to the site had no cookie {'='.join(COOKIE)}"


def page(har: Any, service: str, environment: str, allowed: set[str]) -> list[str]:
    """Return the problems of the pages in a HAR file."""
    sites = set(SITES[service][environment])
    own = sites | {f"{name}.{DOMAINS[environment]}" for name in OWN}
    try:
        requests = [entry["request"] for entry in har["log"]["entries"]]
        problems = {_request(item, own, allowed) for item in requests}
        problems |= set(_visits(requests, sites))
    except (KeyError, TypeError, ValueError, AttributeError):
        raise CheckError("the HAR file cannot be read") from None
    return sorted(problems - {""})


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
