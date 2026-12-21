"""R2 backup inventory and alert rules (issue 752, Story A).

Two subcommands, both metadata only (no object body is ever read):

* ``fetch`` lists the backup buckets of one stack through the Cloudflare REST
  API (``Workers R2 Storage Read`` is enough) and writes ``backup-inventory.json``.
  A failed source becomes status ``error`` in the file; the command still exits 0.
* ``evaluate`` applies the freshness rules to an inventory file and renders a
  JSON result plus a sanitised Markdown block for a PR summary or a job summary.

Object keys are untrusted: they are matched with strict patterns, stripped of
control characters, escaped and capped before they reach Markdown, and they are
never printed to stdout. The API token comes from ``CLOUDFLARE_API_TOKEN`` and is
never written anywhere. No Pulumi import: the layout map mirrors
``pulumi/clusters/_r2_layout.py``.
"""

from __future__ import annotations

import argparse
import datetime
import functools
import http.client
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from r2_backup_rules import (
    BUCKET_RE,
    EXIT_OK,
    LAYOUT_BUCKETS,
    SEGMENT,
    VERSION,
    InputError,
    InventoryError,
    Row,
    etcd_expected,
    evaluate_sources,
    format_time,
    load_inventory,
    missing_rows,
    parse_time,
    render_markdown,
    result_document,
    unreadable_rows,
)

EXIT_ALERT = 1
EXIT_USAGE = 2

DESCRIPTION = "Fetch and evaluate the R2 backup inventory."
API_BASE = "https://api.cloudflare.com/client/v4"
TIMEOUT = 20
PAGE_SIZE = 1000
MAX_PAGES = 10
BUCKET_MISSING_CODE = 10006

# Repository prefix inside the pg buckets (pgBackRest ``repo1-path``), with a
# trailing slash when not empty.
PG_REPO_PREFIX = ""
MAX_LABEL_TRIES = 3

STACK_LAYOUTS = {
    "main": "main",
    "prod": "main",
    "rehearsal": "rehearsal",
    "test": "rehearsal",
}

ACCOUNT_RE = re.compile(r"[0-9a-f]{32}")
STANZA_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
LABEL_RE = re.compile(r"\d{8}-\d{6}F(?:_\d{8}-\d{6}[DI])?")
PG_VERSION_RE = re.compile(r"(\d+)-(\d+)")
WAL_DIR_RE = re.compile(r"[0-9A-Fa-f]{16}")

NESTED_KEYS = {
    "delimited": "delimited",
    "cursor": "cursor",
    "is_truncated": "is_truncated",
    "truncated": "is_truncated",
}
BAD_ENVELOPE = "bad response: envelope"
BAD_RESULT = "bad response: result"
BAD_INFO = "bad response: result_info"
BAD_TRUNCATED = "bad response: is_truncated"
BAD_CURSOR = "bad response: cursor"
BAD_DELIMITED = "bad response: delimited"
BAD_OBJECT_REASON = "bad response: object"
BAD_KEY = "bad response: key"
BAD_SIZE = "bad response: size"
BAD_TIME = "bad response: last_modified"

Opener = Callable[..., Any]


class ListError(Exception):
    """A listing failed; ``reason`` is a short fixed string, never a body."""

    def __init__(self, reason: str) -> None:
        """Store the fixed reason."""
        super().__init__(reason)
        self.reason = reason


class BucketAbsent(ListError):
    """The bucket does not exist."""

    def __init__(self) -> None:
        """Use the fixed reason ``bucket absent``."""
        super().__init__("bucket absent")


def layout_key(stack: str) -> str:
    """Return ``main`` or ``rehearsal`` for a stack name; ``ValueError`` otherwise."""
    try:
        return STACK_LAYOUTS[stack]
    except KeyError:
        raise InputError(f"unknown stack {stack!r}") from None


# --------------------------------------------------------------------------- HTTP


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so the bearer token never follows to another host."""

    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        """Return None so urllib raises instead of following the redirect."""
        return None


def default_opener() -> Opener:
    """Return the redirect-refusing urllib opener."""
    return urllib.request.build_opener(_NoRedirect).open


def _http(opener: Opener, request: urllib.request.Request) -> tuple[int, bytes]:
    """Send one request; HTTP error statuses (redirects too) are returned."""
    try:
        with opener(request, timeout=TIMEOUT) as response:
            return int(response.status), response.read()
    except urllib.error.HTTPError as error:
        try:
            return int(error.code), error.read()
        except (OSError, http.client.HTTPException):
            return int(error.code), b""
        finally:
            error.close()
    except (OSError, http.client.HTTPException):
        raise ListError("transport error") from None


def _json(body: bytes) -> Any:
    """Decode a JSON body; anything else decodes to None."""
    try:
        return json.loads(body.decode("utf-8"))
    except ValueError:
        return None


def _has_missing_code(doc: Any) -> bool:
    """Return True when the error list carries the bucket-missing code."""
    errors = doc.get("errors") if isinstance(doc, dict) else None
    if not isinstance(errors, list):
        return False
    return any(
        isinstance(item, dict) and item.get("code") == BUCKET_MISSING_CODE
        for item in errors
    )


# --------------------------------------------------------------------------- list


@dataclass(frozen=True)
class Page:
    """One parsed listing page."""

    objects: list[dict[str, Any]]
    prefixes: list[str]
    truncated: bool
    cursor: str


@dataclass(frozen=True)
class Listing:
    """All pages of one listing."""

    objects: list[dict[str, Any]]
    prefixes: list[str]


def _size(value: Any) -> int:
    """Return a size given as an int or a decimal-digit string."""
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return int(value)
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    raise ListError(BAD_SIZE)


def _modified(item: dict[str, Any]) -> str:
    """Return the object time (``last_modified`` or ``uploaded``) as UTC text."""
    value = item.get("last_modified") or item.get("uploaded")
    if not isinstance(value, str):
        raise ListError(BAD_TIME)
    try:
        return format_time(parse_time(value))
    except ValueError:
        raise ListError(BAD_TIME) from None


def _object(item: Any) -> dict[str, Any]:
    """Validate and reduce one API object to key, size and last_modified."""
    if not isinstance(item, dict):
        raise ListError(BAD_OBJECT_REASON)
    key = item.get("key")
    if not (isinstance(key, str) and key):
        raise ListError(BAD_KEY)
    return {
        "key": key,
        "size": _size(item.get("size")),
        "last_modified": _modified(item),
    }


def _strings(value: Any) -> list[str]:
    """Return a list of strings (``None`` is empty) or raise ``ListError``."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise ListError(BAD_DELIMITED)
    return [str(item) for item in value]


def _envelope(status: int, body: bytes) -> tuple[list[Any], dict[str, Any]]:
    """Return ``result`` and ``result_info`` (empty when absent) of an answer."""
    doc = _json(body)
    if _has_missing_code(doc):
        raise BucketAbsent
    if status != 200:
        raise ListError(f"http {status}")
    if not isinstance(doc, dict) or doc.get("success") is not True:
        raise ListError(BAD_ENVELOPE)
    info = doc.get("result_info") or {}
    if not isinstance(info, dict):
        raise ListError(BAD_INFO)
    return _unwrap(doc.get("result"), info)


def _unwrap(result: Any, info: dict[str, Any]) -> tuple[list[Any], dict[str, Any]]:
    """Accept a list, null (empty page) or an object nesting ``objects``."""
    if result is None:
        return [], info
    if isinstance(result, list):
        return result, info
    if isinstance(result, dict) and isinstance(result.get("objects"), list):
        nested = {NESTED_KEYS[k]: v for k, v in result.items() if k in NESTED_KEYS}
        return result["objects"], {**info, **nested}
    raise ListError(BAD_RESULT)


def _truncated(value: Any) -> bool:
    """Read ``is_truncated`` as a bool, a ``"true"``/``"false"`` string or absent."""
    if value is None or isinstance(value, bool):
        return bool(value)
    if isinstance(value, str) and value.lower() in ("true", "false"):
        return value.lower() == "true"
    raise ListError(BAD_TRUNCATED)


def parse_page(status: int, body: bytes) -> Page:
    """Turn one HTTP answer into a page; raise ``ListError`` or ``BucketAbsent``."""
    result, info = _envelope(status, body)
    truncated, raw_cursor = _truncated(info.get("is_truncated")), info.get("cursor")
    cursor = raw_cursor if isinstance(raw_cursor, str) else ""
    if truncated and not cursor:
        raise ListError(BAD_CURSOR)
    return Page(
        [_object(item) for item in result],
        _strings(info.get("delimited")),
        truncated,
        cursor,
    )


class Lister:
    """Cloudflare R2 list-objects client; GET only, one token, one account."""

    def __init__(self, opener: Opener, token: str, account: str) -> None:
        """Validate the account id and keep the token in memory only."""
        if not ACCOUNT_RE.fullmatch(account):
            raise InputError("invalid account id")
        self._open = opener
        self._token = token
        self._account = account
        self.truncated = False

    def _request(
        self, bucket: str, prefix: str, delimiter: str | None, cursor: str | None
    ) -> urllib.request.Request:
        """Build one list-objects request."""
        query: dict[str, str] = {"per_page": str(PAGE_SIZE), "prefix": prefix}
        if delimiter:
            query["delimiter"] = delimiter
        if cursor:
            query["cursor"] = cursor
        url = (
            f"{API_BASE}/accounts/{self._account}/r2/buckets/{bucket}/objects"
            f"?{urllib.parse.urlencode(query)}"
        )
        headers = {
            "Authorization": f"Bearer {self._token}",
            "cf-r2-jurisdiction": "default",
            "Accept": "application/json",
        }
        return urllib.request.Request(url, headers=headers, method="GET")

    def list(self, bucket: str, prefix: str, delimiter: str | None) -> Listing:
        """List up to ``MAX_PAGES`` pages; set ``truncated`` when more remain."""
        if not BUCKET_RE.fullmatch(bucket):
            raise ListError("bad bucket")
        objects: list[dict[str, Any]] = []
        prefixes: list[str] = []
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            page = parse_page(
                *_http(self._open, self._request(bucket, prefix, delimiter, cursor))
            )
            objects += page.objects
            prefixes += page.prefixes
            if not page.truncated:
                return Listing(objects, prefixes)
            cursor = page.cursor
        self.truncated = True
        return Listing(objects, prefixes)


# ------------------------------------------------------------------------- walks


def _children(
    prefixes: Sequence[str], parent: str, pattern: re.Pattern[str]
) -> list[str]:
    """Return child names of ``parent`` from common prefixes that match ``pattern``."""
    names = []
    for item in prefixes:
        name = item[len(parent) :].removesuffix("/") if item.startswith(parent) else ""
        if name and item.endswith("/") and pattern.fullmatch(name):
            names.append(name)
    return sorted(set(names))


def _exact(lister: Lister, bucket: str, key: str) -> dict[str, Any] | None:
    """Return the object whose key is exactly ``key`` (prefix listing of that key)."""
    for item in lister.list(bucket, key, None).objects:
        if item["key"] == key:
            return item
    return None


def _label_time(label: str) -> str:
    """Return the sortable timestamp of the last component of a pgBackRest label."""
    return label.rsplit("_", 1)[-1][:15]


def walk_etcd(layout: str, lister: Lister, bucket: str) -> dict[str, Any]:
    """List the etcd snapshot folder of one layout."""
    return {"objects": lister.list(bucket, f"{layout}/", None).objects}


def _stanza_manifest(lister: Lister, bucket: str, stanza: str) -> dict[str, Any] | None:
    """Return the newest completed manifest of a stanza, or None."""
    parent = f"{PG_REPO_PREFIX}backup/{stanza}/"
    labels = _children(lister.list(bucket, parent, "/").prefixes, parent, LABEL_RE)
    for label in sorted(labels, key=_label_time, reverse=True)[:MAX_LABEL_TRIES]:
        found = _exact(lister, bucket, f"{parent}{label}/backup.manifest")
        if found:
            return found
    return None


def walk_pg_base(lister: Lister, bucket: str) -> dict[str, Any]:
    """Find initialised stanzas and their newest base-backup manifests."""
    root = f"{PG_REPO_PREFIX}backup/"
    initialised = False
    objects = []
    for stanza in _children(lister.list(bucket, root, "/").prefixes, root, STANZA_RE):
        if _exact(lister, bucket, f"{root}{stanza}/backup.info"):
            initialised = True
        manifest = _stanza_manifest(lister, bucket, stanza)
        if manifest:
            objects.append(manifest)
    return {"objects": objects, "stanza_initialised": initialised}


def _numeric_key(name: str) -> tuple[int, int]:
    """Sort key of a ``<pgver>-<n>`` directory name (numeric, not lexical)."""
    match = PG_VERSION_RE.fullmatch(name)
    return (int(match.group(1)), int(match.group(2))) if match else (0, 0)


def _newest_child(
    lister: Lister,
    bucket: str,
    parent: str,
    pattern: re.Pattern[str],
    order: Callable[[str], Any],
) -> str | None:
    """Return the child directory with the highest ``order`` (None when empty)."""
    names = _children(lister.list(bucket, parent, "/").prefixes, parent, pattern)
    return max(names, key=order, default=None)


def _newest_segment(lister: Lister, bucket: str, stanza: str) -> dict[str, Any] | None:
    """Return the newest WAL segment object of a stanza, or None."""
    base = f"{PG_REPO_PREFIX}archive/{stanza}/"
    version = _newest_child(lister, bucket, base, PG_VERSION_RE, _numeric_key)
    wal_dir = None
    if version:
        wal_dir = _newest_child(
            lister, bucket, f"{base}{version}/", WAL_DIR_RE, str.upper
        )
    if wal_dir is None:
        return None
    leaf = f"{base}{version}/{wal_dir}/"
    pattern = re.compile(re.escape(leaf) + SEGMENT)
    found = [
        o
        for o in lister.list(bucket, leaf, None).objects
        if pattern.fullmatch(o["key"])
    ]
    return max(found, key=lambda o: parse_time(o["last_modified"]), default=None)


def walk_pg_wal(lister: Lister, bucket: str) -> dict[str, Any]:
    """Find the newest archived WAL segment of every stanza."""
    root = f"{PG_REPO_PREFIX}archive/"
    stanzas = _children(lister.list(bucket, root, "/").prefixes, root, STANZA_RE)
    segments = (_newest_segment(lister, bucket, stanza) for stanza in stanzas)
    return {"objects": [item for item in segments if item]}


Walk = Callable[[Lister, str], dict[str, Any]]


def collect(lister: Lister, name: str, bucket: str, walk: Walk) -> dict[str, Any]:
    """Run one walk and return the inventory entry of the source."""
    lister.truncated = False
    source: dict[str, Any] = {
        "name": name,
        "kind": "r2",
        "bucket": bucket,
        "status": "listed",
        "objects": [],
    }
    try:
        source.update(walk(lister, bucket))
    except BucketAbsent:
        source["status"] = "absent"
    except ListError as error:
        source.update(status="error", reason=error.reason)
    else:
        if lister.truncated:
            source["status"] = "truncated"
    return source


def build_inventory(
    stack: str, lister: Lister, now: datetime.datetime
) -> dict[str, Any]:
    """List every expected source of ``stack`` and return the inventory document."""
    layout = layout_key(stack)
    buckets = LAYOUT_BUCKETS[layout]
    sources = [
        collect(lister, "etcd", buckets["etcd"], functools.partial(walk_etcd, layout)),
        collect(lister, "pg-base", buckets["pg"], walk_pg_base),
        collect(lister, "pg-wal", buckets["pg"], walk_pg_wal),
    ]
    return {
        "version": VERSION,
        "stack": stack,
        "layout": layout,
        "fetched_at": format_time(now),
        "sources": sources,
    }


# --------------------------------------------------------------------------- CLI


def _write(path: Path, text: str) -> None:
    """Write a text file, creating parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class ParserExit(Exception):
    """The parser wants to end the run (usage error or ``--help``)."""

    def __init__(self, status: int) -> None:
        """Keep the exit status."""
        super().__init__(status)
        self.status = status


class _Parser(argparse.ArgumentParser):
    """Argument parser that reports its exit instead of ending the process."""

    def error(self, message: str) -> Any:
        """Print the usage line (no argument values) and request exit 2."""
        del message  # may echo argument values; only the usage line is printed
        self.print_usage(sys.stderr)
        raise ParserExit(EXIT_USAGE)

    def exit(self, status: int = 0, message: str | None = None) -> Any:
        """Request the exit status instead of calling ``sys.exit``."""
        del message
        raise ParserExit(status)


def _build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser."""
    parser = _Parser(description=DESCRIPTION)
    commands = parser.add_subparsers(dest="command", required=True)
    fetch = commands.add_parser("fetch", help="list the buckets of a stack")
    fetch.add_argument("--stack", required=True, choices=sorted(STACK_LAYOUTS))
    fetch.add_argument("--account-id", required=True)
    fetch.add_argument("--output", required=True, type=Path)
    evaluate = commands.add_parser("evaluate", help="apply the alert rules")
    evaluate.add_argument("--inventory", required=True, type=Path)
    evaluate.add_argument("--root", required=True, type=Path)
    evaluate.add_argument("--now", required=True)
    evaluate.add_argument("--output", required=True, type=Path)
    evaluate.add_argument("--markdown", type=Path)
    evaluate.add_argument("--fail-on-alert", action="store_true")
    evaluate.add_argument("--missing", action="store_true")
    evaluate.add_argument("--unreadable", action="store_true")
    return parser


def run_fetch(
    args: argparse.Namespace,
    env: Mapping[str, str],
    opener: Opener,
    now: datetime.datetime,
) -> int:
    """Run ``fetch``; exit 2 for an empty token or a bad account id."""
    token = env.get("CLOUDFLARE_API_TOKEN", "")
    if not token or not ACCOUNT_RE.fullmatch(args.account_id):
        print("inventory: refused", file=sys.stderr)
        return EXIT_USAGE
    document = build_inventory(args.stack, Lister(opener, token, args.account_id), now)
    _write(args.output, json.dumps(document, indent=2, sort_keys=True) + "\n")
    print("inventory: written")
    return EXIT_OK


def _evaluate_rows(
    args: argparse.Namespace, now: datetime.datetime
) -> tuple[dict[str, Any], list[Row]]:
    """Load inputs and return the metadata and rows; raise ``InventoryError``."""
    if args.missing:
        return {}, missing_rows()
    if args.unreadable:
        return {}, unreadable_rows()
    meta, sources = load_inventory(args.inventory)
    expected = etcd_expected(args.root, meta["layout"])
    return meta, evaluate_sources(
        meta["layout"], sources, expected, now, PG_REPO_PREFIX
    )


def run_evaluate(args: argparse.Namespace) -> int:
    """Run ``evaluate``; exit 1 only with ``--fail-on-alert`` and a problem."""
    try:
        now = parse_time(args.now)
        meta, rows = _evaluate_rows(args, now)
    except (ValueError, InventoryError):
        print("inventory: unreadable", file=sys.stderr)
        return EXIT_USAGE
    _write(args.output, json.dumps(result_document(meta, rows, now), indent=2) + "\n")
    if args.markdown:
        _write(args.markdown, render_markdown(rows))
    print("inventory: evaluated")
    bad = any(row.state in ("firing", "error") for row in rows)
    return EXIT_ALERT if args.fail_on_alert and bad else EXIT_OK


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    opener: Opener | None = None,
    now: datetime.datetime | None = None,
) -> int:
    """Entry point; ``env``, ``opener`` and ``now`` are injectable for tests."""
    try:
        args = _build_parser().parse_args(argv)
    except ParserExit as error:
        return error.status
    if args.command == "evaluate":
        return run_evaluate(args)
    moment = now or datetime.datetime.now(datetime.timezone.utc)
    return run_fetch(
        args, os.environ if env is None else env, opener or default_opener(), moment
    )


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
