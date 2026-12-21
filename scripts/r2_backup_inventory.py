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
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

EXIT_OK = 0
EXIT_ALERT = 1
EXIT_USAGE = 2

DESCRIPTION = "Fetch and evaluate the R2 backup inventory."
API_BASE = "https://api.cloudflare.com/client/v4"
TIMEOUT = 20
PAGE_SIZE = 1000
MAX_PAGES = 10
BUCKET_MISSING_CODE = 10006
VERSION = 1

# Thresholds (inclusive at the boundary).
ETCD_MAX_AGE = datetime.timedelta(hours=13)
PG_BASE_MAX_AGE = datetime.timedelta(hours=26)
WAL_MAX_LAG = datetime.timedelta(minutes=5)

# Repository prefix inside the pg buckets (pgBackRest ``repo1-path``), with a
# trailing slash when not empty.
PG_REPO_PREFIX = ""
MAX_LABEL_TRIES = 3
MAX_KEYS = 10
KEY_CAP = 160

STACK_LAYOUTS = {
    "main": "main",
    "prod": "main",
    "rehearsal": "rehearsal",
    "test": "rehearsal",
}
LAYOUT_BUCKETS = {
    "main": {"etcd": "backups-etcd", "pg": "backups-pg"},
    "rehearsal": {"etcd": "backups-etcd-rehearsal", "pg": "backups-pg-rehearsal"},
}
PENDING_WHY = {
    "etcd": "no k3s node in the stack config",
    "pg-base": "stanza not initialised",
    "pg-wal": "stanza not initialised",
}
SOURCE_NAMES = ("etcd", "pg-base", "pg-wal")
STATUSES = ("listed", "absent", "error", "truncated")

ACCOUNT_RE = re.compile(r"[0-9a-f]{32}")
BUCKET_RE = re.compile(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]")
STANZA_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
LABEL_RE = re.compile(r"\d{8}-\d{6}F(?:_\d{8}-\d{6}[DI])?")
PG_VERSION_RE = re.compile(r"(\d+)-(\d+)")
WAL_DIR_RE = re.compile(r"[0-9A-Fa-f]{16}")
SEGMENT = r"[0-9A-Fa-f]{24}(?:-[0-9a-f]{40})?(?:\.(?:gz|zst|lz4|bz2))?"
COMPRESSION = r"(?:\.(?:gz|zip|zst|lz4|bz2))?"
MD_SPECIAL = re.compile(r"([\\`*_\[\]<>|#!])")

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


class InventoryError(Exception):
    """The inventory or a config input cannot be used (exit 2)."""


# ------------------------------------------------------------------ time helpers


def parse_time(text: str) -> datetime.datetime:
    """Parse an ISO-8601 timestamp with a zone into UTC; raise ``ValueError``."""
    value = datetime.datetime.fromisoformat(text)
    if value.tzinfo is None:
        raise ValueError("timestamp without zone")
    return value.astimezone(datetime.timezone.utc)


def format_time(value: datetime.datetime) -> str:
    """Format a UTC instant as ``YYYY-MM-DDTHH:MM:SSZ``."""
    return value.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def layout_key(stack: str) -> str:
    """Return ``main`` or ``rehearsal`` for a stack name; ``ValueError`` otherwise."""
    try:
        return STACK_LAYOUTS[stack]
    except KeyError:
        raise ValueError(f"unknown stack {stack!r}") from None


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
        return json.loads(body.decode("utf-8")) if body else None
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
    cursor: str | None


@dataclass(frozen=True)
class Listing:
    """All pages of one listing."""

    objects: list[dict[str, Any]]
    prefixes: list[str]


def _object(item: Any) -> dict[str, Any]:
    """Validate and reduce one API object to key, size and last_modified."""
    if not isinstance(item, dict):
        raise ListError("bad response")
    key, size, modified = item.get("key"), item.get("size"), item.get("last_modified")
    if not (isinstance(key, str) and key and isinstance(modified, str)):
        raise ListError("bad response")
    if not isinstance(size, int) or isinstance(size, bool):
        raise ListError("bad response")
    try:
        parse_time(modified)
    except ValueError:
        raise ListError("bad response") from None
    return {"key": key, "size": size, "last_modified": modified}


def _strings(value: Any) -> list[str]:
    """Return a list of strings or raise ``ListError``."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise ListError("bad response")
    return [str(item) for item in value]


def _envelope(status: int, body: bytes) -> tuple[list[Any], dict[str, Any]]:
    """Return ``result`` and ``result_info`` of a successful answer."""
    doc = _json(body)
    if status == 404 or _has_missing_code(doc):
        raise BucketAbsent
    if status != 200:
        raise ListError(f"http {status}")
    if not isinstance(doc, dict) or doc.get("success") is not True:
        raise ListError("bad response")
    result, info = doc.get("result"), doc.get("result_info")
    if not isinstance(result, list) or not isinstance(info, dict):
        raise ListError("bad response")
    return result, info


def parse_page(status: int, body: bytes) -> Page:
    """Turn one HTTP answer into a page; raise ``ListError`` or ``BucketAbsent``."""
    result, info = _envelope(status, body)
    truncated, cursor = info.get("is_truncated") is True, info.get("cursor")
    if truncated and not (isinstance(cursor, str) and cursor):
        raise ListError("bad response")
    return Page(
        [_object(item) for item in result],
        _strings(info.get("delimited")),
        truncated,
        cursor if truncated else None,
    )


class Lister:
    """Cloudflare R2 list-objects client; GET only, one token, one account."""

    def __init__(self, opener: Opener, token: str, account: str) -> None:
        """Validate the account id and keep the token in memory only."""
        if not ACCOUNT_RE.fullmatch(account):
            raise ValueError("invalid account id")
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


# ---------------------------------------------------------------------- evaluate


@dataclass(frozen=True)
class Source:
    """One validated inventory source."""

    name: str
    kind: str
    bucket: str
    status: str
    objects: list[tuple[str, datetime.datetime]] = field(default_factory=list)
    reason: str = ""
    stanza_initialised: bool = False


@dataclass(frozen=True)
class Row:
    """The verdict of one source."""

    name: str
    kind: str
    bucket: str
    state: str
    alert: str = ""
    detail: str = ""
    keys: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class Rule:
    """Freshness rule of one source."""

    pattern: re.Pattern[str]
    limit: datetime.timedelta
    missing: str
    stale: str


def build_rules(layout: str) -> dict[str, Rule]:
    """Return the freshness rule of every known source for one layout."""
    prefix = re.escape(PG_REPO_PREFIX)
    stanza = r"[A-Za-z0-9._-]{1,64}"
    etcd = re.escape(f"{layout}/etcd-snapshot-") + r"[A-Za-z0-9._-]+-\d+" + COMPRESSION
    label = r"\d{8}-\d{6}F(?:_\d{8}-\d{6}[DI])?"
    base = rf"{prefix}backup/{stanza}/{label}/backup\.manifest"
    wal = rf"{prefix}archive/{stanza}/\d+-\d+/[0-9A-Fa-f]{{16}}/{SEGMENT}"
    return {
        "etcd": Rule(
            re.compile(etcd), ETCD_MAX_AGE, "EtcdSnapshotMissing", "EtcdSnapshotStale"
        ),
        "pg-base": Rule(
            re.compile(base),
            PG_BASE_MAX_AGE,
            "PgBaseBackupMissing",
            "PgBaseBackupMissing",
        ),
        "pg-wal": Rule(
            re.compile(wal), WAL_MAX_LAG, "PgWalArchiveLag", "PgWalArchiveLag"
        ),
    }


def _valid_object(item: Any) -> tuple[str, datetime.datetime]:
    """Validate one inventory object; raise ``ValueError`` when malformed."""
    if not isinstance(item, dict):
        raise ValueError("object")
    key, modified, size = item.get("key"), item.get("last_modified"), item.get("size")
    if not (isinstance(key, str) and isinstance(modified, str)):
        raise ValueError("object")
    if not isinstance(size, int) or isinstance(size, bool):
        raise ValueError("object")
    return key, parse_time(modified)


def parse_source(raw: Any) -> Source:
    """Validate one inventory source strictly; malformed becomes an error source."""
    name = raw.get("name") if isinstance(raw, dict) else None
    shown = name if isinstance(name, str) and name in SOURCE_NAMES else "unknown"
    try:
        return _parse_source(raw)
    except (ValueError, TypeError):
        return Source(shown, "r2", "", "error", reason="malformed source")


def _parse_source(raw: Any) -> Source:
    """Parse a source or raise ``ValueError``."""
    if not isinstance(raw, dict) or not isinstance(raw.get("name"), str):
        raise ValueError("source")
    kind = raw.get("kind")
    if not isinstance(kind, str):
        raise ValueError("kind")
    if kind != "r2":
        return Source(raw["name"], kind, "", "listed")
    return _parse_r2(raw)


def _parse_r2(raw: dict[str, Any]) -> Source:
    """Parse an r2 source or raise ``ValueError``."""
    bucket, status, objects = raw.get("bucket"), raw.get("status"), raw.get("objects")
    initialised, reason = raw.get("stanza_initialised", False), raw.get("reason")
    if raw["name"] not in SOURCE_NAMES or status not in STATUSES:
        raise ValueError("source")
    if not isinstance(bucket, str) or not BUCKET_RE.fullmatch(bucket):
        raise ValueError("source")
    if not isinstance(objects, list) or not isinstance(initialised, bool):
        raise ValueError("source")
    return Source(
        raw["name"],
        "r2",
        bucket,
        str(status),
        [_valid_object(o) for o in objects],
        reason if isinstance(reason, str) else "",
        initialised,
    )


def load_inventory(path: Path) -> tuple[dict[str, Any], list[Source]]:
    """Read and validate an inventory file; raise ``InventoryError``."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise InventoryError("cannot read inventory") from None
    if not isinstance(doc, dict) or doc.get("version") != VERSION:
        raise InventoryError("bad inventory")
    if doc.get("layout") not in LAYOUT_BUCKETS or not isinstance(
        doc.get("sources"), list
    ):
        raise InventoryError("bad inventory")
    stack, fetched = doc.get("stack"), doc.get("fetched_at")
    if not isinstance(stack, str) or not isinstance(fetched, str):
        raise InventoryError("bad inventory")
    try:
        parse_time(fetched)
    except ValueError:
        raise InventoryError("bad inventory") from None
    return doc, [parse_source(item) for item in doc["sources"]]


def etcd_expected(root: Path, layout: str) -> bool:
    """Return True when the stack config gives any node a ``reinstall`` mapping."""
    path = root / "pulumi" / "clusters" / f"Pulumi.{layout}.yaml"
    try:
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        raise InventoryError("cannot read stack config") from None
    values = config.get("config") if isinstance(config, dict) else None
    nodes = values.get("contabo-clusters:nodes") if isinstance(values, dict) else None
    if not isinstance(nodes, list):
        return False
    return any(
        isinstance(n, dict) and isinstance(n.get("reinstall"), dict) for n in nodes
    )


def _counted(
    source: Source, rule: Rule, now: datetime.datetime
) -> list[dict[str, Any]]:
    """Return the matching keys of a source, newest first, with age in seconds."""
    found = [
        {"key": key, "age_seconds": max(0, int((now - when).total_seconds()))}
        for key, when in source.objects
        if rule.pattern.fullmatch(key)
    ]
    return sorted(found, key=lambda item: item["age_seconds"])


def judge(source: Source, rule: Rule, expected: bool, now: datetime.datetime) -> Row:
    """Apply one freshness rule to an r2 source."""
    ident = (source.name, "r2", source.bucket)
    if source.status in ("error", "truncated"):
        return Row(*ident, "error", detail=source.reason or source.status)
    keys = _counted(source, rule, now)[:MAX_KEYS] if source.status == "listed" else []
    if not expected:
        why = "bucket absent" if source.status == "absent" else PENDING_WHY[source.name]
        return Row(*ident, "pending", detail=why, keys=keys)
    if not keys:
        return Row(*ident, "firing", alert=rule.missing, keys=keys)
    if keys[0]["age_seconds"] > rule.limit.total_seconds():
        return Row(*ident, "firing", alert=rule.stale, keys=keys)
    return Row(*ident, "ok", keys=keys)


def _not_counted(source: Source) -> Row:
    """Return the row of a source that is not an R2 backup."""
    return Row(source.name, source.kind, "", "not-counted")


def evaluate_sources(
    layout: str, sources: Sequence[Source], expected_etcd: bool, now: datetime.datetime
) -> list[Row]:
    """Evaluate every source; non-r2 sources are listed as not counted."""
    rules = build_rules(layout)
    pg_expected = any(
        s.name == "pg-base" and s.status == "listed" and s.stanza_initialised
        for s in sources
        if s.kind == "r2"
    )
    expected = {"etcd": expected_etcd, "pg-base": pg_expected, "pg-wal": pg_expected}
    rows = []
    for source in sources:
        if source.kind != "r2":
            rows.append(_not_counted(source))
        elif source.status == "error" and not source.bucket:
            rows.append(Row(source.name, "r2", "", "error", detail=source.reason))
        else:
            rows.append(judge(source, rules[source.name], expected[source.name], now))
    return rows


# ---------------------------------------------------------------------- rendering


def sanitize(text: str, limit: int = KEY_CAP) -> str:
    """Strip control characters, cap the length and escape Markdown specials."""
    clean = "".join(c for c in text if unicodedata.category(c)[0] != "C")
    return MD_SPECIAL.sub(r"\\\1", clean[:limit])


def format_age(seconds: int) -> str:
    """Return a short human age."""
    if seconds < 120:
        return f"{seconds} s"
    if seconds < 7200:
        return f"{seconds // 60} min"
    if seconds < 172800:
        return f"{seconds / 3600:.1f} h"
    return f"{seconds // 86400} d"


def _status_text(row: Row) -> str:
    """Return the status word of a row."""
    if row.state == "firing":
        return f"firing {row.alert}"
    if row.state == "error":
        return f"error: {sanitize(row.detail)}"
    if row.state == "pending":
        return f"pending ({sanitize(row.detail)})"
    return row.state


def _row_lines(row: Row) -> list[str]:
    """Render one r2 source: a line with the newest key plus up to nine more."""
    name, bucket = sanitize(row.name), sanitize(row.bucket)
    where = f" (bucket {bucket})" if row.bucket else ""
    head = f"- **{name}**{where}: {_status_text(row)}"
    if not row.keys:
        return [f"{head}; no counted objects"]
    first = row.keys[0]
    lines = [
        f"{head}; newest {sanitize(first['key'])}, "
        f"{format_age(first['age_seconds'])} old"
    ]
    for item in row.keys[1:MAX_KEYS]:
        lines.append(
            f"  - {sanitize(item['key'])}, {format_age(item['age_seconds'])} old"
        )
    return lines


def render_markdown(rows: Sequence[Row]) -> str:
    """Render the ``### Backup inventory`` block."""
    lines = ["### Backup inventory", ""]
    skipped = [row for row in rows if row.state == "not-counted"]
    for row in rows:
        if row.state != "not-counted":
            lines += _row_lines(row)
    if skipped:
        names = ", ".join(f"{sanitize(r.name)} ({sanitize(r.kind)})" for r in skipped)
        lines.append(f"- Not counted (not an R2 backup): {names}")
    return "\n".join(lines) + "\n"


def missing_rows() -> list[Row]:
    """Return the single error row of an absent inventory file."""
    return [Row("inventory", "r2", "", "error", detail="inventory missing")]


def result_document(
    meta: Mapping[str, Any], rows: Sequence[Row], now: datetime.datetime
) -> dict[str, Any]:
    """Build the JSON result of an evaluation."""
    return {
        "version": VERSION,
        "evaluated_at": format_time(now),
        "stack": meta.get("stack"),
        "layout": meta.get("layout"),
        "fetched_at": meta.get("fetched_at"),
        "alerts": [row.alert for row in rows if row.state == "firing"],
        "problems": [row.name for row in rows if row.state == "error"],
        "sources": [asdict(row) for row in rows],
    }


# --------------------------------------------------------------------------- CLI


def _write(path: Path, text: str) -> None:
    """Write a text file, creating parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser."""
    parser = argparse.ArgumentParser(description=DESCRIPTION)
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
    meta, sources = load_inventory(args.inventory)
    expected = etcd_expected(args.root, meta["layout"])
    return meta, evaluate_sources(meta["layout"], sources, expected, now)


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
    except SystemExit as error:
        return int(error.code or 0)
    if args.command == "evaluate":
        return run_evaluate(args)
    moment = now or datetime.datetime.now(datetime.timezone.utc)
    return run_fetch(
        args, os.environ if env is None else env, opener or default_opener(), moment
    )


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
