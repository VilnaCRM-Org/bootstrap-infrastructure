"""Pure evaluation and rendering rules of the R2 backup inventory (issue 752).

Split from ``r2_backup_inventory.py`` (the fetcher and CLI). No network, no Pulumi:
it validates an inventory document, applies the freshness rules and renders the
sanitised Markdown block. Object keys are untrusted and are escaped and capped
before they reach Markdown.
"""

from __future__ import annotations

import datetime
import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

EXIT_OK = 0
VERSION = 1
BAD_INVENTORY = "bad inventory"
BAD_SOURCE = "source"
BAD_OBJECT = "object"

# Thresholds (inclusive at the boundary).
ETCD_MAX_AGE = datetime.timedelta(hours=13)
PG_BASE_MAX_AGE = datetime.timedelta(hours=26)
WAL_MAX_LAG = datetime.timedelta(minutes=5)

MAX_KEYS = 10
KEY_CAP = 160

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

BUCKET_RE = re.compile(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]")
SEGMENT = r"[0-9A-Fa-f]{24}(?:-[0-9a-f]{40})?(?:\.(?:gz|zst|lz4|bz2))?"
COMPRESSION = r"(?:\.(?:gz|zip|zst|lz4|bz2))?"
ZERO_WIDTH = "\u200b"
AUTOLINK = re.compile(r"@|://|www\.", re.IGNORECASE)
MD_SPECIAL = re.compile(r"([\\`*_\[\]<>|#!])")


class InventoryError(Exception):
    """The inventory or a config input cannot be used (exit 2)."""


class InputError(ValueError):
    """A value does not have the required shape."""


def parse_time(text: str) -> datetime.datetime:
    """Parse an ISO-8601 timestamp with a zone into UTC; raise ``ValueError``."""
    value = datetime.datetime.fromisoformat(text)
    if value.tzinfo is None:
        raise InputError("timestamp without zone")
    return value.astimezone(datetime.timezone.utc)


def format_time(value: datetime.datetime) -> str:
    """Format a UTC instant as ``YYYY-MM-DDTHH:MM:SSZ``."""
    return value.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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


def build_rules(layout: str, pg_prefix: str) -> dict[str, Rule]:
    """Return the freshness rule of every known source for one layout."""
    prefix = re.escape(pg_prefix)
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
        raise InputError(BAD_OBJECT)
    key, modified, size = item.get("key"), item.get("last_modified"), item.get("size")
    if not (isinstance(key, str) and isinstance(modified, str)):
        raise InputError(BAD_OBJECT)
    if not isinstance(size, int) or isinstance(size, bool):
        raise InputError(BAD_OBJECT)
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
        raise InputError(BAD_SOURCE)
    kind = raw.get("kind")
    if not isinstance(kind, str):
        raise InputError("kind")
    if kind != "r2":
        return Source(raw["name"], kind, "", "listed")
    return _parse_r2(raw)


def _parse_r2(raw: dict[str, Any]) -> Source:
    """Parse an r2 source or raise ``ValueError``."""
    bucket, status, objects = raw.get("bucket"), raw.get("status"), raw.get("objects")
    initialised, reason = raw.get("stanza_initialised", False), raw.get("reason")
    if raw["name"] not in SOURCE_NAMES or status not in STATUSES:
        raise InputError(BAD_SOURCE)
    if not isinstance(bucket, str) or not BUCKET_RE.fullmatch(bucket):
        raise InputError(BAD_SOURCE)
    if not isinstance(objects, list) or not isinstance(initialised, bool):
        raise InputError(BAD_SOURCE)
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
        raise InventoryError(BAD_INVENTORY)
    if doc.get("layout") not in LAYOUT_BUCKETS or not isinstance(
        doc.get("sources"), list
    ):
        raise InventoryError(BAD_INVENTORY)
    stack, fetched = doc.get("stack"), doc.get("fetched_at")
    if not isinstance(stack, str) or not isinstance(fetched, str):
        raise InventoryError(BAD_INVENTORY)
    try:
        parse_time(fetched)
    except ValueError:
        raise InventoryError(BAD_INVENTORY) from None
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
    layout: str,
    sources: Sequence[Source],
    expected_etcd: bool,
    now: datetime.datetime,
    pg_prefix: str,
) -> list[Row]:
    """Evaluate every source; non-r2 sources are listed as not counted."""
    rules = build_rules(layout, pg_prefix)
    pg_expected = any(
        s.name == "pg-base" and s.status == "listed" and s.stanza_initialised
        for s in sources
        if s.kind == "r2"
    )
    # pg-base and pg-wal judge the newest object across all stanzas of the bucket.
    # A per-stanza rule is left to issue 803 for buckets that hold several stanzas.
    expected = {"etcd": expected_etcd, "pg-base": pg_expected, "pg-wal": pg_expected}
    rows = []
    for source in sources:
        if source.kind != "r2":
            rows.append(_not_counted(source))
        elif source.status == "error" and not source.bucket:
            rows.append(Row(source.name, "r2", "", "error", detail=source.reason))
        else:
            rows.append(judge(source, rules[source.name], expected[source.name], now))
    return rows + _cardinality_rows(sources)


def _cardinality_rows(sources: Sequence[Source]) -> list[Row]:
    """Return an error row for every name without exactly one r2 source."""
    rows = []
    for name in SOURCE_NAMES:
        count = sum(1 for s in sources if s.kind == "r2" and s.name == name)
        if count != 1:
            detail = "source missing" if count == 0 else "source duplicated"
            rows.append(Row(name, "r2", "", "error", detail=detail))
    return rows


# ---------------------------------------------------------------------- rendering


def sanitize(text: str, limit: int = KEY_CAP) -> str:
    """Strip control characters, cap the length and escape Markdown specials."""
    clean = "".join(c for c in text if unicodedata.category(c)[0] != "C")
    escaped = MD_SPECIAL.sub(r"\\\1", clean[:limit])
    return AUTOLINK.sub(_break_link, escaped)


def _break_link(match: re.Match[str]) -> str:
    """Insert a zero-width space so a mention or autolink no longer triggers."""
    text = match.group(0)
    return text[0] + ZERO_WIDTH + text[1:]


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


def unreadable_rows() -> list[Row]:
    """Return the single error row of an inventory that could not be evaluated."""
    return [Row("inventory", "r2", "", "error", detail="inventory unreadable")]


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
