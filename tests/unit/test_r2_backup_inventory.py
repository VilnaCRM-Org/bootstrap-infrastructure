"""Unit tests for the R2 backup inventory helper (issue 752, Story A).

Every HTTP exchange goes through an in-memory fake of the Cloudflare list-objects
API; no test reaches the network. The token is an obvious sentinel that must never
reach stdout, stderr or a file.
"""

from __future__ import annotations

import datetime
import http.client
import io
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import r2_backup_inventory as inv  # noqa: E402
import r2_backup_rules as rules  # noqa: E402

UTC = datetime.timezone.utc
NOW = datetime.datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)
NOW_TEXT = "2026-12-21T12:00:00Z"
ACCOUNT = "ab" * 16
TOKEN = "tok-SENTINEL-do-not-leak"
HOUR = 3600
LABEL = "20261221-020000F"


def stamp(age_seconds: int) -> str:
    """Return the ISO timestamp of an object that is ``age_seconds`` old."""
    return (NOW - datetime.timedelta(seconds=age_seconds)).strftime(
        "%Y-%m-%dT%H:%M:%S.000Z"
    )


def make(key: str, age: int = 60, size: int = 10) -> dict[str, Any]:
    """Return one API object."""
    return {"key": key, "size": size, "last_modified": stamp(age)}


class FakeResponse:
    """Context-manager response of the fake opener."""

    def __init__(self, status: int, body: bytes) -> None:
        """Keep status and body."""
        self.status = status
        self._body = body

    def __enter__(self) -> FakeResponse:
        """Enter the context."""
        return self

    def __exit__(self, *_args: object) -> None:
        """Leave the context."""

    def read(self) -> bytes:
        """Return the body."""
        return self._body


class World:
    """In-memory R2 account: buckets of objects, answering list-objects."""

    def __init__(self, **buckets: list[dict[str, Any]]) -> None:
        """Create buckets (names use ``_`` for ``-`` in keyword form)."""
        self.buckets = {name.replace("_", "-"): list(v) for name, v in buckets.items()}
        self.calls: list[dict[str, Any]] = []
        self.override: Callable[[], FakeResponse] | None = None

    def add(self, bucket: str, *objects: dict[str, Any]) -> None:
        """Add objects to a bucket, creating it."""
        self.buckets.setdefault(bucket, []).extend(objects)

    def __call__(self, request: urllib.request.Request, timeout: float) -> Any:
        """Answer one request like the Cloudflare API."""
        parts = urllib.parse.urlsplit(request.full_url)
        query = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query).items()}
        bucket = parts.path.split("/")[-2]
        self.calls.append(
            {
                "bucket": bucket,
                "query": query,
                "headers": dict(request.header_items()),
                "method": request.get_method(),
                "timeout": timeout,
                "url": request.full_url,
            }
        )
        if self.override:
            return self.override()
        if bucket not in self.buckets:
            return FakeResponse(
                404,
                json.dumps({"success": False, "errors": [{"code": 10006}]}).encode(),
            )
        return FakeResponse(200, self._page(self.buckets[bucket], query))

    @staticmethod
    def _entries(objects: list[dict[str, Any]], query: dict[str, str]) -> list[Any]:
        """Return objects and common prefixes under the query prefix."""
        prefix, delimiter = query.get("prefix", ""), query.get("delimiter")
        entries: dict[str, Any] = {}
        for item in objects:
            if not item["key"].startswith(prefix):
                continue
            rest = item["key"][len(prefix) :]
            if delimiter and delimiter in rest:
                name = prefix + rest.split(delimiter)[0] + delimiter
                entries[name] = name
            else:
                entries[item["key"]] = item
        return [entries[k] for k in sorted(entries)]

    def _page(self, objects: list[dict[str, Any]], query: dict[str, str]) -> bytes:
        """Render one page of a listing."""
        entries = self._entries(objects, query)
        start, size = int(query.get("cursor", "0")), int(query["per_page"])
        chunk = entries[start : start + size]
        more = start + size < len(entries)
        info: dict[str, Any] = {
            "per_page": size,
            "is_truncated": more,
            "delimited": [e for e in chunk if isinstance(e, str)],
        }
        if more:
            info["cursor"] = str(start + size)
        body = {
            "success": True,
            "errors": [],
            "result": [e for e in chunk if not isinstance(e, str)],
            "result_info": info,
        }
        return json.dumps(body).encode()


def item_body(item_json: str) -> bytes:
    """Return a successful page body holding one raw object."""
    return json.dumps(
        {"success": True, "result": [json.loads(item_json)], "result_info": {}}
    ).encode()


def info_body(info: dict[str, Any]) -> bytes:
    """Return an empty successful page body with the given ``result_info``."""
    doc = {"success": True, "result": [], "result_info": info}
    return json.dumps(doc).encode()


def lister(world: Any) -> inv.Lister:
    """Return a lister over a fake world."""
    return inv.Lister(world, TOKEN, ACCOUNT)


def source(doc: dict[str, Any], name: str) -> dict[str, Any]:
    """Return one source of an inventory document."""
    return next(s for s in doc["sources"] if s["name"] == name)


def listing_world() -> World:
    """Return a world with rehearsal etcd snapshots only."""
    world = World()
    world.add(
        "backups-etcd-rehearsal",
        make("rehearsal/etcd-snapshot-rehearsal-1-1766300000", 3600),
    )
    return world


# ------------------------------------------------------------------- fetch: HTTP


def test_request_shape_and_token_only_in_header() -> None:
    """The request is a GET with the documented query and headers."""
    world = listing_world()
    doc = inv.build_inventory("test", lister(world), NOW)
    call = world.calls[0]
    assert call["method"] == "GET" and call["timeout"] == 20
    assert call["query"] == {"per_page": "1000", "prefix": "rehearsal/"}
    assert call["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert call["headers"]["Cf-r2-jurisdiction"] == "default"
    assert (
        f"/accounts/{ACCOUNT}/r2/buckets/backups-etcd-rehearsal/objects?" in call["url"]
    )
    assert TOKEN not in call["url"] and TOKEN not in json.dumps(doc)
    assert doc["layout"] == "rehearsal" and doc["stack"] == "test"
    assert doc["fetched_at"] == NOW_TEXT and doc["version"] == 1
    listed = source(doc, "etcd")
    assert listed["status"] == "listed" and listed["bucket"] == "backups-etcd-rehearsal"
    assert set(listed["objects"][0]) == {"key", "size", "last_modified"}


def test_unknown_stack_and_layout_map() -> None:
    """Stacks map like the Pulumi layout; unknown stacks raise."""
    assert [inv.layout_key(s) for s in ("prod", "main", "test", "rehearsal")] == [
        "main",
        "main",
        "rehearsal",
        "rehearsal",
    ]
    with pytest.raises(ValueError):
        inv.layout_key("dev")


def test_invalid_account_id() -> None:
    """An account id that is not 32 hex characters is refused."""
    with pytest.raises(ValueError):
        inv.Lister(World(), TOKEN, "nope")


def test_bad_bucket_name_is_an_error_source() -> None:
    """A bucket name outside the S3 charset never reaches the network."""
    world = World()
    entry = inv.collect(
        lister(world), "etcd", "Bad/Bucket", lambda li, b: li.list(b, "", None).__dict__
    )
    assert entry["status"] == "error" and entry["reason"] == "bad bucket"
    assert world.calls == []


def test_bucket_absent_only_with_code_10006() -> None:
    """Cloudflare code 10006 means absent (any status); a bare 404 is an error."""
    doc_ = inv.build_inventory("prod", lister(World()), NOW)
    assert {x["status"] for x in doc_["sources"]} == {"absent"}
    world = World()
    body = json.dumps({"success": False, "errors": [{"code": 10006}]}).encode()
    world.override = lambda: FakeResponse(400, body)
    built = inv.build_inventory("prod", lister(world), NOW)
    assert source(built, "etcd")["status"] == "absent"
    world.override = lambda: FakeResponse(404, b"{}")
    built = inv.build_inventory("prod", lister(world), NOW)
    assert source(built, "etcd")["status"] == "error"
    assert source(built, "etcd")["reason"] == "http 404"


@pytest.mark.parametrize(
    ("status", "body", "reason"),
    [
        (
            403,
            b'{"success": false, "errors": [{"code": 10000, "message": "SECRET-ish"}]}',
            "http 403",
        ),
        (500, b"", "http 500"),
        (200, b"not json", "bad response: envelope"),
        (200, b"", "bad response: envelope"),
        (200, b"[]", "bad response: envelope"),
        (200, b'{"success": false}', "bad response: envelope"),
        (200, b'{"errors": "x", "success": false}', "bad response: envelope"),
        (
            200,
            b'{"success": true, "result": {}, "result_info": {}}',
            "bad response: result",
        ),
        (200, b'{"success": true, "result": "x"}', "bad response: result"),
        (200, b'{"success": true, "result": {"objects": {}}}', "bad response: result"),
        (
            200,
            b'{"success": true, "result": [], "result_info": "x"}',
            "bad response: result_info",
        ),
        (
            200,
            b'{"success": true, "result": [1], "result_info": {}}',
            "bad response: object",
        ),
        (
            200,
            item_body(
                '{"key": "", "size": 1, "last_modified": "2026-01-01T00:00:00Z"}'
            ),
            "bad response: key",
        ),
        (
            200,
            item_body('{"key": 5, "size": 1, "last_modified": "2026-01-01T00:00:00Z"}'),
            "bad response: key",
        ),
        (
            200,
            item_body(
                '{"key": "a", "size": true, "last_modified": "2026-01-01T00:00:00Z"}'
            ),
            "bad response: size",
        ),
        (
            200,
            item_body(
                '{"key": "a", "size": "1x", "last_modified": "2026-01-01T00:00:00Z"}'
            ),
            "bad response: size",
        ),
        (
            200,
            item_body(
                '{"key": "a", "size": -1, "last_modified": "2026-01-01T00:00:00Z"}'
            ),
            "bad response: size",
        ),
        (
            200,
            item_body('{"key": "a", "last_modified": "2026-01-01T00:00:00Z"}'),
            "bad response: size",
        ),
        (
            200,
            item_body('{"key": "a", "size": 1, "last_modified": "yesterday"}'),
            "bad response: last_modified",
        ),
        (
            200,
            item_body(
                '{"key": "a", "size": 1, "last_modified": "2026-01-01T00:00:00"}'
            ),
            "bad response: last_modified",
        ),
        (200, item_body('{"key": "a", "size": 1}'), "bad response: last_modified"),
        (
            200,
            item_body('{"key": "a", "size": 1, "last_modified": 5}'),
            "bad response: last_modified",
        ),
        (
            200,
            b'{"success": true, "result": [], "result_info": {"delimited": "x"}}',
            "bad response: delimited",
        ),
        (
            200,
            b'{"success": true, "result": [], "result_info": {"delimited": [1]}}',
            "bad response: delimited",
        ),
        (
            200,
            b'{"success": true, "result": [], "result_info": {"is_truncated": true}}',
            "bad response: cursor",
        ),
        (
            200,
            info_body({"is_truncated": "TRUE", "cursor": ""}),
            "bad response: cursor",
        ),
        (
            200,
            b'{"success": true, "result": [], "result_info": {"is_truncated": 1}}',
            "bad response: is_truncated",
        ),
        (
            200,
            info_body({"is_truncated": "maybe"}),
            "bad response: is_truncated",
        ),
    ],
)
def test_error_sources_store_only_a_fixed_reason(
    status: int, body: bytes, reason: str
) -> None:
    """N1: API errors, 403 and malformed JSON give ``error`` and never keep a body."""
    world = World()
    world.override = lambda: FakeResponse(status, body)
    doc = inv.build_inventory("prod", lister(world), NOW)
    for entry in doc["sources"]:
        assert entry["status"] == "error" and entry["reason"] == reason
        assert entry["objects"] == []
    assert "SECRET" not in json.dumps(doc)


def test_transport_failures_and_redirects() -> None:
    """Transport errors and refused redirects become short fixed reasons."""
    for failure in (OSError("boom SECRET"), http.client.IncompleteRead(b"x")):
        world = World()

        def boom(error: Exception = failure) -> FakeResponse:
            raise error

        world.override = boom
        entry = source(inv.build_inventory("prod", lister(world), NOW), "etcd")
        assert entry["reason"] == "transport error"

    world = World()

    def moved() -> FakeResponse:
        raise urllib.error.HTTPError("u", 302, "Found", {}, io.BytesIO(b"<html>"))

    world.override = moved
    entry = source(inv.build_inventory("prod", lister(world), NOW), "etcd")
    assert entry["reason"] == "http 302"


def test_http_error_with_unreadable_body() -> None:
    """An HTTP error whose body cannot be read keeps its status."""

    class Broken(urllib.error.HTTPError):
        def read(self, n: int = -1) -> bytes:
            raise http.client.IncompleteRead(b"")

    world = World()

    def fail() -> FakeResponse:
        raise Broken("u", 502, "Bad", {}, io.BytesIO(b""))

    world.override = fail
    assert (
        source(inv.build_inventory("prod", lister(world), NOW), "etcd")["reason"]
        == "http 502"
    )


def test_default_opener_refuses_redirects() -> None:
    """The real opener is built from the redirect-refusing handler."""
    assert callable(inv.default_opener())
    handler = inv._NoRedirect()
    assert handler.redirect_request() is None


# ------------------------------------------------------------- fetch: pagination


def test_pagination_follows_cursor() -> None:
    """Pages are followed with the returned cursor."""
    world = World(
        backups_etcd_rehearsal=[make(f"rehearsal/k{i:05d}") for i in range(2500)]
    )
    result = lister(world).list("backups-etcd-rehearsal", "rehearsal/", None)
    assert len(result.objects) == 2500 and not lister(world).truncated
    assert [c["query"].get("cursor") for c in world.calls] == [None, "1000", "2000"]


def test_b2_more_pages_than_the_cap_is_truncated() -> None:
    """B2: stop at ten pages and mark the source ``truncated``."""
    world = World(
        backups_etcd_rehearsal=[make(f"rehearsal/k{i:05d}") for i in range(10_500)]
    )
    entry = source(inv.build_inventory("test", lister(world), NOW), "etcd")
    assert entry["status"] == "truncated" and len(entry["objects"]) == 10_000
    assert (
        len([c for c in world.calls if c["bucket"] == "backups-etcd-rehearsal"]) == 10
    )


# --------------------------------------------------------------- fetch: pg walks


def pg_world(
    *, wal: list[str] | None = None, extra: list[dict[str, Any]] | None = None
) -> World:
    """Return a main-layout world with an initialised stanza ``main``."""
    world = World()
    objects = [
        make("backup/main/backup.info", 100),
        make("backup/main/backup.info.copy", 100),
        make(f"backup/main/{LABEL}/backup.manifest", 2 * HOUR),
        make(f"backup/main/{LABEL}/backup.manifest.copy", 2 * HOUR),
        make(f"backup/main/{LABEL}/pg_data/base/1", 2 * HOUR),
    ]
    for key in wal or [
        "archive/main/19-1/0000000100000001/000000010000000100000001-"
        + "a" * 40
        + ".zst"
    ]:
        objects.append(make(key, 60))
    world.add("backups-pg", *objects, *(extra or []))
    return world


def test_b3_over_ten_thousand_data_objects_are_never_listed() -> None:
    """B3: the delimiter walk reaches the manifest without listing pg_data."""
    data = [make(f"backup/main/{LABEL}/pg_data/f{i}", 2 * HOUR) for i in range(10_500)]
    world = pg_world(extra=data)
    doc = inv.build_inventory("prod", lister(world), NOW)
    base = source(doc, "pg-base")
    assert base["status"] == "listed" and base["stanza_initialised"] is True
    assert [o["key"] for o in base["objects"]] == [
        f"backup/main/{LABEL}/backup.manifest"
    ]
    pg_calls = [c for c in world.calls if c["bucket"] == "backups-pg"]
    assert all("pg_data" not in c["query"]["prefix"] for c in pg_calls)
    assert all(c["query"]["prefix"] != f"backup/main/{LABEL}/" for c in pg_calls)
    assert max(len(json.dumps(c)) for c in pg_calls) < 2000


def test_pg_base_picks_newest_completed_label_and_skips_garbage() -> None:
    """The newest label with a manifest wins; invalid dirs and stanzas are skipped."""
    world = World()
    for label, age, manifest in [
        ("20261218-020000F", 80 * HOUR, True),
        ("20261219-020000F_20261219-120000I", 30 * HOUR, True),
        ("20261221-020000F_20261221-100000D", 5 * HOUR, False),
        ("20261220-020000F", 40 * HOUR, True),
        ("20261221-110000F", 60, False),
    ]:
        world.add("backups-pg", make(f"backup/s1/{label}/pg_data/x", age))
        if manifest:
            world.add("backups-pg", make(f"backup/s1/{label}/backup.manifest", age))
    world.add(
        "backups-pg",
        make("backup/s1/backup.info", 10),
        make("backup/s1/not-a-label/backup.manifest", 1),
        make("backup/bad stanza/backup.info", 1),
        make("backup/s1/backup.info.copy", 1),
    )
    base = source(inv.build_inventory("prod", lister(world), NOW), "pg-base")
    assert [o["key"] for o in base["objects"]] == [
        "backup/s1/20261220-020000F/backup.manifest"
    ]


def test_pg_base_gives_up_after_three_labels_without_manifest() -> None:
    """Only the newest three labels are probed for a completed manifest."""
    world = World()
    world.add("backups-pg", make("backup/s1/backup.info"))
    for day in range(10, 14):
        world.add("backups-pg", make(f"backup/s1/202612{day}-020000F/pg_data/x"))
    world.add("backups-pg", make("backup/s1/20261209-020000F/backup.manifest"))
    base = source(inv.build_inventory("prod", lister(world), NOW), "pg-base")
    assert base["objects"] == [] and base["stanza_initialised"] is True


def test_b4_wal_version_dirs_sort_numerically() -> None:
    """B4: ``19-10`` beats ``19-2``; the newest timeline/log dir is chosen by hex."""
    seg = "0000000100000001{:08X}"
    keys = [
        f"archive/main/19-2/0000000200000009/{seg.format(9)}",
        f"archive/main/19-10/0000000100000002/{seg.format(2)}",
        f"archive/main/19-10/00000001000000FF/{seg.format(7)}-{'b' * 40}.gz",
        f"archive/main/19-10/00000001000000FF/{seg.format(7)}.partial",
        f"archive/main/19-10/00000001000000FF/{seg.format(7)}.history",
        "archive/main/19-10/00000001000000FF/00000002.history",
        f"archive/main/19-10/not-hex/{seg.format(1)}",
        "archive/main/archive.info",
    ]
    world = pg_world(wal=keys)
    wal = source(inv.build_inventory("prod", lister(world), NOW), "pg-wal")
    assert [o["key"] for o in wal["objects"]] == [keys[2]]


def test_wal_newest_segment_by_last_modified_and_empty_cases() -> None:
    """The freshest of several segments is kept; stanzas without WAL give nothing."""
    base = "archive/main/19-1/0000000100000001/"
    keys = [base + "00000001000000010000000" + str(i) for i in range(1, 4)]
    world = World()
    for age, key in zip((300, 10, 200), keys, strict=True):
        world.add("backups-pg", make(key, age))
    world.add("backups-pg", make("archive/empty/readme", 1))
    world.add("backups-pg", make("archive/other/19-1/zz/x", 1))
    world.add("backups-pg", make("archive/nover/oops/x", 1))
    wal = source(inv.build_inventory("prod", lister(world), NOW), "pg-wal")
    assert [o["key"] for o in wal["objects"]] == [keys[1]]


def test_pg_bucket_without_stanzas_is_listed_but_uninitialised() -> None:
    """An existing pg bucket with no stanza has no flag and no objects."""
    world = World(backups_pg=[make("something-else", 1)])
    doc = inv.build_inventory("prod", lister(world), NOW)
    assert source(doc, "pg-base")["stanza_initialised"] is False
    assert source(doc, "pg-wal")["objects"] == []


def test_pg_repo_prefix_is_honoured(monkeypatch: pytest.MonkeyPatch) -> None:
    """A repository prefix moves the walk and the evaluation patterns."""
    monkeypatch.setattr(inv, "PG_REPO_PREFIX", "repo1/")
    world = World()
    world.add(
        "backups-pg",
        make("repo1/backup/main/backup.info"),
        make(f"repo1/backup/main/{LABEL}/backup.manifest", 100),
    )
    base = source(inv.build_inventory("prod", lister(world), NOW), "pg-base")
    assert [o["key"] for o in base["objects"]] == [
        f"repo1/backup/main/{LABEL}/backup.manifest"
    ]


# ------------------------------------------------------------ evaluate: harness


def write_config(root: Path, layout: str, *, reinstall: bool) -> None:
    """Write a minimal stack config under a fake repo root."""
    node: dict[str, Any] = {"name": f"{layout}-1"}
    if reinstall:
        node["reinstall"] = {"generation": 1}
    path = root / "pulumi" / "clusters" / f"Pulumi.{layout}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "config:\n  contabo-clusters:nodes:\n    - " + json.dumps(node) + "\n",
        encoding="utf-8",
    )


def evaluate(
    tmp_path: Path,
    document: dict[str, Any],
    *flags: str,
    now: str = NOW_TEXT,
) -> tuple[int, dict[str, Any], str]:
    """Run ``evaluate`` through ``main``; return exit code, result and markdown."""
    path = tmp_path / "inventory.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    out, md = tmp_path / "result.json", tmp_path / "result.md"
    code = inv.main(
        [
            "evaluate",
            "--inventory",
            str(path),
            "--root",
            str(tmp_path),
            "--now",
            now,
            "--output",
            str(out),
            "--markdown",
            str(md),
            *flags,
        ]
    )
    result = json.loads(out.read_text()) if out.exists() else {}
    return code, result, md.read_text() if md.exists() else ""


def doc(layout: str, *sources: dict[str, Any], fill: bool = True) -> dict[str, Any]:
    """Build an inventory document; missing r2 sources are filled with pending ones."""
    given = [x for x in sources if isinstance(x, dict) and x.get("kind") == "r2"]
    present = {x.get("name") for x in given}
    extra = []
    if fill:
        for name in rules.SOURCE_NAMES:
            if name not in present:
                bucket = "backups-etcd" if name == "etcd" else "backups-pg"
                status = "listed" if name == "etcd" else "absent"
                extra.append(
                    {
                        "name": name,
                        "kind": "r2",
                        "bucket": bucket,
                        "status": status,
                        "objects": [],
                    }
                )
    return {
        "version": 1,
        "stack": "prod",
        "layout": layout,
        "fetched_at": NOW_TEXT,
        "sources": [*sources, *extra],
    }


def etcd(
    objects: list[dict[str, Any]], status: str = "listed", layout: str = "rehearsal"
) -> dict[str, Any]:
    """Build an etcd source."""
    bucket = "backups-etcd" if layout == "main" else "backups-etcd-rehearsal"
    return {
        "name": "etcd",
        "kind": "r2",
        "bucket": bucket,
        "status": status,
        "objects": objects,
    }


def snap(
    age: int, layout: str = "rehearsal", node: str = "rehearsal-1"
) -> dict[str, Any]:
    """Build an etcd snapshot object."""
    return make(f"{layout}/etcd-snapshot-{node}-1766300000", age)


def rows(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Index result rows by source name."""
    return {r["name"]: r for r in result["sources"]}


# ------------------------------------------------------------------- evaluate: etcd


@pytest.mark.parametrize(
    ("age", "state", "alert"),
    [
        (13 * HOUR, "ok", ""),
        (13 * HOUR + 1, "firing", "EtcdSnapshotStale"),
        (HOUR, "ok", ""),
        (13 * HOUR - 1, "ok", ""),
    ],
)
def test_b1_etcd_boundary_is_inclusive(
    tmp_path: Path, age: int, state: str, alert: str
) -> None:
    """B1: exactly 13 h is ok; one second more fires EtcdSnapshotStale."""
    write_config(tmp_path, "rehearsal", reinstall=True)
    code, result, _md = evaluate(
        tmp_path, doc("rehearsal", etcd([snap(age)])), "--fail-on-alert"
    )
    row = rows(result)["etcd"]
    assert (row["state"], row["alert"]) == (state, alert)
    assert code == (1 if alert else 0)
    assert result["alerts"] == ([alert] if alert else [])


def test_etcd_missing_when_empty_or_bucket_absent(tmp_path: Path) -> None:
    """AC2c: an empty folder and an absent bucket fire EtcdSnapshotMissing."""
    write_config(tmp_path, "rehearsal", reinstall=True)
    for source_doc in (etcd([]), etcd([], "absent")):
        code, result, _md = evaluate(
            tmp_path, doc("rehearsal", source_doc), "--fail-on-alert"
        )
        assert rows(result)["etcd"]["alert"] == "EtcdSnapshotMissing" and code == 1


def test_p1_main_without_reinstall_is_pending(tmp_path: Path) -> None:
    """P1: no reinstall entry and no backup.info mean pending everywhere."""
    write_config(tmp_path, "main", reinstall=False)
    pg = {
        "name": "pg-base",
        "kind": "r2",
        "bucket": "backups-pg",
        "status": "listed",
        "objects": [],
        "stanza_initialised": False,
    }
    wal = {
        "name": "pg-wal",
        "kind": "r2",
        "bucket": "backups-pg",
        "status": "listed",
        "objects": [],
    }
    stale = etcd([snap(99 * HOUR, "main", "main-1")], layout="main")
    code, result, _md = evaluate(
        tmp_path, doc("main", stale, pg, wal), "--fail-on-alert"
    )
    assert code == 0 and result["alerts"] == [] and result["problems"] == []
    assert {r["state"] for r in result["sources"]} == {"pending"}


def test_n2_absent_pg_bucket_is_pending(tmp_path: Path) -> None:
    """N2: absent pg buckets are pending without an alert."""
    write_config(tmp_path, "main", reinstall=False)
    sources = [
        {
            "name": n,
            "kind": "r2",
            "bucket": "backups-pg",
            "status": "absent",
            "objects": [],
        }
        for n in ("pg-base", "pg-wal")
    ]
    code, result, _md = evaluate(tmp_path, doc("main", *sources), "--fail-on-alert")
    assert code == 0 and {r["state"] for r in result["sources"]} == {"pending"}


def test_k1_only_real_snapshots_count(tmp_path: Path) -> None:
    """K1: metadata, on-demand, other folders and hostile keys are not counted."""
    write_config(tmp_path, "rehearsal", reinstall=True)
    hostile = "rehearsal/etcd-snapshot-x-1\n::error::boom `x` |a|<b>"
    objects = [
        make("rehearsal/.metadata/etcd-snapshot-rehearsal-1-1766300000", 10),
        make("rehearsal/on-demand-rehearsal-1-1766300000", 10),
        make("main/etcd-snapshot-main-1-1766300000", 10),
        make("rehearsal/etcd-snapshot-rehearsal-1-1766300000.bad", 10),
        make("rehearsal/etcd-snapshot-rehearsal-1-1766300000\n", 10),
        make(hostile, 10),
        snap(12 * HOUR),
        make("rehearsal/etcd-snapshot-rehearsal-1-1766300001.zip", 13 * HOUR + 5),
    ]
    code, result, md = evaluate(
        tmp_path, doc("rehearsal", etcd(objects)), "--fail-on-alert"
    )
    row = rows(result)["etcd"]
    assert code == 0 and row["state"] == "ok"
    assert [k["key"] for k in row["keys"]] == [
        "rehearsal/etcd-snapshot-rehearsal-1-1766300000",
        "rehearsal/etcd-snapshot-rehearsal-1-1766300001.zip",
    ]
    assert "::error::" not in md


def test_markdown_escapes_hostile_keys_and_caps_lines(tmp_path: Path) -> None:
    """K1 rendering: a hostile key cannot start a new line or a workflow command."""
    write_config(tmp_path, "rehearsal", reinstall=True)
    hostile = "rehearsal/etcd-snapshot-x\n::error::`rm`|<b>\x1b[31m-1"
    long_node = "rehearsal/etcd-snapshot-" + "n" * 300 + "-1"
    objects = [make(hostile, 5), make(long_node, 6)]
    objects += [make(f"rehearsal/etcd-snapshot-n{i}-{i}", 10 + i) for i in range(14)]
    _code, result, md = evaluate(tmp_path, doc("rehearsal", etcd(objects)))
    lines = md.splitlines()
    assert lines[0] == "### Backup inventory"
    assert len(rows(result)["etcd"]["keys"]) == 10
    assert len([line for line in lines if line.startswith("  - ")]) == 9
    assert all(len(line) < 400 for line in lines)
    assert not any(line.startswith("::") for line in lines)
    assert "\x1b" not in md and "`" not in md.replace("\\`", "")


def test_markdown_sanitizer_directly() -> None:
    """Control characters go, specials are escaped, the cap is 160 characters."""
    hostile = "a\nb\r::error::c`d`|e<f>\x00\x1b‮g"
    out = rules.sanitize(hostile)
    assert "\n" not in out and "\x1b" not in out and "‮" not in out
    assert "`" not in out.replace("\\`", "")
    assert "|" not in out.replace("\\|", "") and "<" not in out.replace("\\<", "")
    assert "a-b.c" == rules.sanitize("a-b.c") and "\\_" in rules.sanitize("_")
    assert rules.sanitize("a" * 500) == "a" * 160


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (5, "5 s"),
        (119, "119 s"),
        (120, "2 min"),
        (7199, "119 min"),
        (7200, "2.0 h"),
        (172800, "2 d"),
    ],
)
def test_format_age(seconds: int, text: str) -> None:
    """Ages are short and deterministic."""
    assert rules.format_age(seconds) == text


# ------------------------------------------------------------------- evaluate: pg


def pg_sources(
    manifest_age: int | None, wal_age: int | None, *, initialised: bool = True
) -> list[dict[str, Any]]:
    """Build pg-base and pg-wal sources."""
    manifests = (
        []
        if manifest_age is None
        else [make(f"backup/main/{LABEL}/backup.manifest", manifest_age)]
    )
    segments = (
        []
        if wal_age is None
        else [
            make("archive/main/19-1/0000000100000001/000000010000000100000001", wal_age)
        ]
    )
    return [
        {
            "name": "pg-base",
            "kind": "r2",
            "bucket": "backups-pg",
            "status": "listed",
            "objects": manifests,
            "stanza_initialised": initialised,
        },
        {
            "name": "pg-wal",
            "kind": "r2",
            "bucket": "backups-pg",
            "status": "listed",
            "objects": segments,
        },
    ]


@pytest.mark.parametrize(
    ("manifest", "wal", "alerts"),
    [
        (26 * HOUR, 300, []),
        (26 * HOUR + 1, 300, ["PgBaseBackupMissing"]),
        (HOUR, 301, ["PgWalArchiveLag"]),
        (None, None, ["PgBaseBackupMissing", "PgWalArchiveLag"]),
        (HOUR, 0, []),
    ],
)
def test_pg_alerts(
    tmp_path: Path, manifest: int | None, wal: int | None, alerts: list[str]
) -> None:
    """AC2/AC2b: base backup older than 26 h or WAL older than 5 min fires."""
    write_config(tmp_path, "main", reinstall=False)
    code, result, _md = evaluate(
        tmp_path, doc("main", *pg_sources(manifest, wal)), "--fail-on-alert"
    )
    assert result["alerts"] == alerts and code == (1 if alerts else 0)


def test_pg_wal_pending_without_initialised_stanza(tmp_path: Path) -> None:
    """Without backup.info neither pg source is expected."""
    write_config(tmp_path, "main", reinstall=False)
    _c, result, _m = evaluate(
        tmp_path, doc("main", *pg_sources(None, None, initialised=False))
    )
    assert {r["state"] for r in result["sources"]} == {"pending"}


def test_future_timestamps_count_as_fresh(tmp_path: Path) -> None:
    """Clock skew (an object newer than ``now``) is age 0, not negative."""
    write_config(tmp_path, "main", reinstall=False)
    _c, result, _m = evaluate(tmp_path, doc("main", *pg_sources(HOUR, -600)))
    assert rows(result)["pg-wal"]["keys"][0]["age_seconds"] == 0


def test_ac3_contabo_snapshot_is_not_counted(tmp_path: Path) -> None:
    """AC3/AC3b: a fresh Contabo snapshot never rescues a stale etcd source."""
    write_config(tmp_path, "rehearsal", reinstall=True)
    contabo = {
        "name": "contabo-snapshot",
        "kind": "contabo",
        "objects": [make("snap", 1)],
    }
    code, result, md = evaluate(
        tmp_path, doc("rehearsal", etcd([snap(14 * HOUR)]), contabo), "--fail-on-alert"
    )
    assert code == 1 and result["alerts"] == ["EtcdSnapshotStale"]
    assert rows(result)["contabo-snapshot"]["state"] == "not-counted"
    assert "Not counted (not an R2 backup): contabo-snapshot (contabo)" in md


# ----------------------------------------------------------- evaluate: validation


@pytest.mark.parametrize("status", ["error", "truncated"])
def test_error_and_truncated_sources_fail_the_run(tmp_path: Path, status: str) -> None:
    """N1: error and truncated sources show their reason and fail with the flag."""
    write_config(tmp_path, "rehearsal", reinstall=False)
    broken = {**etcd([], status), "reason": "http 403"}
    code, result, md = evaluate(tmp_path, doc("rehearsal", broken), "--fail-on-alert")
    assert code == 1 and result["problems"] == ["etcd"]
    assert ("error: http 403" if status == "error" else "error: http 403") in md
    code, _r, _m = evaluate(tmp_path, doc("rehearsal", broken))
    assert code == 0


def test_truncated_without_reason_shows_status(tmp_path: Path) -> None:
    """A truncated source without a reason is labelled by its status."""
    write_config(tmp_path, "rehearsal", reinstall=True)
    _c, result, _m = evaluate(tmp_path, doc("rehearsal", etcd([], "truncated")))
    assert rows(result)["etcd"]["detail"] == "truncated"


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "string",
        {"kind": "r2"},
        {"name": "etcd"},
        {"name": "etcd", "kind": 3},
        {
            "name": "nope",
            "kind": "r2",
            "bucket": "backups-etcd",
            "status": "listed",
            "objects": [],
        },
        {
            "name": "etcd",
            "kind": "r2",
            "bucket": "Bad Bucket",
            "status": "listed",
            "objects": [],
        },
        {"name": "etcd", "kind": "r2", "bucket": 5, "status": "listed", "objects": []},
        {
            "name": "etcd",
            "kind": "r2",
            "bucket": "backups-etcd",
            "status": "weird",
            "objects": [],
        },
        {
            "name": "etcd",
            "kind": "r2",
            "bucket": "backups-etcd",
            "status": "listed",
            "objects": {},
        },
        {
            "name": "etcd",
            "kind": "r2",
            "bucket": "backups-etcd",
            "status": "listed",
            "objects": [],
            "stanza_initialised": "yes",
        },
        {
            "name": "etcd",
            "kind": "r2",
            "bucket": "backups-etcd",
            "status": "listed",
            "objects": ["x"],
        },
        {
            "name": "etcd",
            "kind": "r2",
            "bucket": "backups-etcd",
            "status": "listed",
            "objects": [{"key": 1, "size": 1, "last_modified": NOW_TEXT}],
        },
        {
            "name": "etcd",
            "kind": "r2",
            "bucket": "backups-etcd",
            "status": "listed",
            "objects": [{"key": "a", "size": True, "last_modified": NOW_TEXT}],
        },
        {
            "name": "etcd",
            "kind": "r2",
            "bucket": "backups-etcd",
            "status": "listed",
            "objects": [
                {"key": "a", "size": 1, "last_modified": "2026-01-01T00:00:00"}
            ],
        },
        {
            "name": "etcd",
            "kind": "r2",
            "bucket": "backups-etcd",
            "status": "listed",
            "objects": [{"key": "a", "size": 1, "last_modified": "junk"}],
        },
    ],
)
def test_malformed_sources_become_error_rows(tmp_path: Path, bad: Any) -> None:
    """A malformed source is an error row, never an ok."""
    write_config(tmp_path, "rehearsal", reinstall=True)
    code, result, _m = evaluate(tmp_path, doc("rehearsal", bad), "--fail-on-alert")
    assert code == 1 and result["sources"][0]["state"] == "error"
    assert result["sources"][0]["detail"] == "malformed source"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(version=2),
        lambda d: d.update(layout="prod"),
        lambda d: d.update(sources={}),
        lambda d: d.update(stack=None),
        lambda d: d.update(fetched_at=5),
        lambda d: d.update(fetched_at="nope"),
    ],
)
def test_unreadable_inventory_exits_2(
    tmp_path: Path, mutate: Callable[[dict[str, Any]], Any]
) -> None:
    """A structurally broken inventory is unreadable (exit 2, nothing written)."""
    write_config(tmp_path, "rehearsal", reinstall=True)
    document = doc("rehearsal", etcd([]))
    mutate(document)
    code, result, md = evaluate(tmp_path, document)
    assert code == 2 and result == {} and md == ""


def test_non_object_and_non_json_inventory(tmp_path: Path) -> None:
    """Non-object JSON, invalid JSON and a missing file are all unreadable."""
    write_config(tmp_path, "rehearsal", reinstall=True)
    out = tmp_path / "o.json"
    for text in ("[]", "{nope", None):
        path = tmp_path / "in.json"
        path.unlink(missing_ok=True)
        if text is not None:
            path.write_text(text)
        argv = [
            "evaluate",
            "--inventory",
            str(path),
            "--root",
            str(tmp_path),
            "--now",
            NOW_TEXT,
            "--output",
            str(out),
        ]
        assert inv.main(argv) == 2


@pytest.mark.parametrize("now", ["garbage", "2026-12-21T12:00:00"])
def test_bad_now_exits_2(tmp_path: Path, now: str) -> None:
    """``--now`` must be an aware ISO-8601 time."""
    write_config(tmp_path, "rehearsal", reinstall=True)
    code, _r, _m = evaluate(tmp_path, doc("rehearsal", etcd([])), now=now)
    assert code == 2


def test_missing_stack_config_exits_2(tmp_path: Path) -> None:
    """A repo root without the layout config is unreadable input."""
    code, _r, _m = evaluate(tmp_path, doc("rehearsal", etcd([])))
    assert code == 2


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "config:\n  contabo-clusters:nodes:\n    - {name: a, reinstall: {x: 1}}\n",
            True,
        ),
        ("config:\n  contabo-clusters:nodes:\n    - {name: a}\n", False),
        (
            "config:\n  contabo-clusters:nodes:\n    - {name: a, reinstall: yes}\n",
            False,
        ),
        ("config:\n  contabo-clusters:nodes:\n    - plain\n", False),
        ("config:\n  contabo-clusters:nodes: none\n", False),
        ("config: []\n", False),
        ("- list\n", False),
    ],
)
def test_etcd_expected_reads_reinstall_nodes(
    tmp_path: Path, text: str, expected: bool
) -> None:
    """etcd is expected only when some node has a ``reinstall`` mapping."""
    path = tmp_path / "pulumi" / "clusters" / "Pulumi.main.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(text)
    assert rules.etcd_expected(tmp_path, "main") is expected


def test_invalid_yaml_config_is_unreadable(tmp_path: Path) -> None:
    """Broken YAML raises an inventory error, not a traceback."""
    path = tmp_path / "pulumi" / "clusters" / "Pulumi.main.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("config: [unclosed")
    with pytest.raises(rules.InventoryError):
        rules.etcd_expected(tmp_path, "main")


# ------------------------------------------------------------------- evaluate: CLI


def test_missing_inventory_block(tmp_path: Path) -> None:
    """M1: ``--missing`` renders the missing block; fails only with the flag."""
    args = [
        "evaluate",
        "--inventory",
        str(tmp_path / "absent.json"),
        "--root",
        str(tmp_path),
        "--now",
        NOW_TEXT,
        "--output",
        str(tmp_path / "r.json"),
        "--markdown",
        str(tmp_path / "r.md"),
        "--missing",
    ]
    assert inv.main(args) == 0
    text = (tmp_path / "r.md").read_text()
    assert (
        text.startswith("### Backup inventory\n") and "error: inventory missing" in text
    )
    assert json.loads((tmp_path / "r.json").read_text())["problems"] == ["inventory"]
    assert inv.main([*args, "--fail-on-alert"]) == 1


def test_markdown_is_optional_and_stdout_is_fixed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without ``--markdown`` no file is written; stdout is a fixed line."""
    write_config(tmp_path, "rehearsal", reinstall=True)
    path = tmp_path / "i.json"
    path.write_text(
        json.dumps(
            doc("rehearsal", etcd([make("rehearsal/etcd-snapshot-n-1\n::x", 1)]))
        )
    )
    out = tmp_path / "sub" / "r.json"
    code = inv.main(
        [
            "evaluate",
            "--inventory",
            str(path),
            "--root",
            str(tmp_path),
            "--now",
            NOW_TEXT,
            "--output",
            str(out),
        ]
    )
    captured = capsys.readouterr()
    assert code == 0 and out.exists() and not (tmp_path / "r.md").exists()
    assert captured.out == "inventory: evaluated\n" and "::" not in captured.out


# --------------------------------------------------------------------- fetch: CLI


def run_fetch(
    tmp_path: Path, world: Any, env: dict[str, str], *extra: str, account: str = ACCOUNT
) -> int:
    """Run ``fetch`` through ``main`` with a fake opener."""
    argv = [
        "fetch",
        "--stack",
        "test",
        "--account-id",
        account,
        "--output",
        str(tmp_path / "out" / "inv.json"),
        *extra,
    ]
    return inv.main(argv, env=env, opener=world, now=NOW)


def test_fetch_writes_inventory_and_never_leaks_the_token(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Fetch exits 0, prints a fixed line and writes no token."""
    world = listing_world()
    assert run_fetch(tmp_path, world, {"CLOUDFLARE_API_TOKEN": TOKEN}) == 0
    captured = capsys.readouterr()
    written = (tmp_path / "out" / "inv.json").read_text()
    assert captured.out == "inventory: written\n" and captured.err == ""
    assert TOKEN not in written and "etcd-snapshot" in written
    assert json.loads(written)["sources"][1]["status"] == "absent"


def test_fetch_exits_0_even_when_all_sources_error(tmp_path: Path) -> None:
    """N1: API failures are data, not a command failure."""
    world = World()
    world.override = lambda: FakeResponse(403, b"{}")
    assert run_fetch(tmp_path, world, {"CLOUDFLARE_API_TOKEN": TOKEN}) == 0
    sources = json.loads((tmp_path / "out" / "inv.json").read_text())["sources"]
    assert {s["status"] for s in sources} == {"error"}


@pytest.mark.parametrize("env", [{}, {"CLOUDFLARE_API_TOKEN": ""}])
def test_fetch_refuses_empty_token(
    tmp_path: Path, env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty or missing token exits 2 and writes nothing."""
    assert run_fetch(tmp_path, World(), env) == 2
    assert not (tmp_path / "out").exists()
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("account", ["", "short", "G" * 32])
def test_fetch_refuses_bad_account(tmp_path: Path, account: str) -> None:
    """An empty or malformed account id exits 2."""
    assert (
        run_fetch(tmp_path, World(), {"CLOUDFLARE_API_TOKEN": TOKEN}, account=account)
        == 2
    )


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["fetch"],
        ["fetch", "--stack", "dev", "--account-id", ACCOUNT, "--output", "x"],
        ["bogus"],
        ["evaluate"],
    ],
)
def test_bad_arguments_exit_2(argv: list[str]) -> None:
    """Bad arguments exit 2 without a traceback; ``--help`` exits 0."""
    assert inv.main(argv) == 2
    assert inv.main(["--help"]) == 0


def test_main_reads_environment_and_default_opener(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without injection ``main`` uses the process environment (no token: exit 2)."""
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    argv = [
        "fetch",
        "--stack",
        "prod",
        "--account-id",
        ACCOUNT,
        "--output",
        str(tmp_path / "i.json"),
    ]
    assert inv.main(argv) == 2


def test_main_uses_real_clock_when_now_is_not_given(tmp_path: Path) -> None:
    """``fetched_at`` falls back to the current UTC time."""
    argv = [
        "fetch",
        "--stack",
        "prod",
        "--account-id",
        ACCOUNT,
        "--output",
        str(tmp_path / "i.json"),
    ]
    world = World()
    assert inv.main(argv, env={"CLOUDFLARE_API_TOKEN": TOKEN}, opener=world) == 0
    fetched = json.loads((tmp_path / "i.json").read_text())["fetched_at"]
    assert rules.parse_time(fetched).year >= 2026


def test_page_without_delimited_and_stanza_with_only_info_copy() -> None:
    """A page may omit ``delimited``; ``backup.info.copy`` is not ``backup.info``."""
    page = inv.parse_page(200, b'{"success": true, "result": [], "result_info": {}}')
    assert page.prefixes == [] and page.objects == [] and not page.truncated
    world = World()
    world.add(
        "backups-pg",
        make("backup/s1/backup.info.copy"),
        make(f"backup/s1/{LABEL}/backup.manifest", 100),
    )
    base = source(inv.build_inventory("prod", lister(world), NOW), "pg-base")
    assert base["stanza_initialised"] is False and len(base["objects"]) == 1


def test_pending_reasons_and_empty_bucket_rendering(tmp_path: Path) -> None:
    """Pending rows say why; an empty bucket omits the bucket part."""
    write_config(tmp_path, "main", reinstall=False)
    absent = {
        "name": "pg-wal",
        "kind": "r2",
        "bucket": "backups-pg",
        "status": "absent",
        "objects": [],
    }
    sources = [
        etcd([], layout="main"),
        *pg_sources(None, None, initialised=False)[:1],
        absent,
    ]
    _c, _r, md = evaluate(tmp_path, doc("main", *sources))
    assert "pending (no k3s node in the stack config)" in md
    assert "pending (stanza not initialised)" in md
    assert "pending (bucket absent)" in md
    missing = tmp_path / "m.md"
    inv.main(
        [
            "evaluate",
            "--inventory",
            "x",
            "--root",
            str(tmp_path),
            "--now",
            NOW_TEXT,
            "--output",
            str(tmp_path / "m.json"),
            "--markdown",
            str(missing),
            "--missing",
        ]
    )
    assert "(bucket" not in missing.read_text()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ({"size": 5, "last_modified": "2026-12-21T18:00:05.1234567Z"}, 5),
        ({"size": "12", "last_modified": "2026-12-21T18:00:05+02:00"}, 12),
        ({"size": 0, "uploaded": "2026-12-21T18:00:05.1Z"}, 0),
    ],
)
def test_tolerant_object_forms(raw: dict[str, Any], expected: int) -> None:
    """Size may be a digit string; time may be ``uploaded`` with any precision."""
    item = {"key": "k", **raw}
    page = inv.parse_page(200, item_body(json.dumps(item)))
    assert page.objects[0]["size"] == expected
    assert page.objects[0]["last_modified"].endswith("Z")
    assert page.objects[0]["last_modified"].startswith("2026-12-21T")


def test_offset_timestamp_is_normalised_to_utc() -> None:
    """An offset time is stored as UTC."""
    item = {"key": "k", "size": 1, "last_modified": "2026-12-21T18:00:05+02:00"}
    page = inv.parse_page(200, item_body(json.dumps(item)))
    assert page.objects[0]["last_modified"] == "2026-12-21T16:00:05Z"


@pytest.mark.parametrize(
    "info",
    [
        "",
        ', "result_info": null',
        ', "result_info": {}',
        ', "result_info": {"delimited": null, "cursor": null}',
        ', "result_info": {"is_truncated": "false", "cursor": ""}',
        ', "result_info": {"is_truncated": false, "cursor": 5}',
    ],
)
def test_tolerant_result_info(info: str) -> None:
    """A missing or null ``result_info`` and null fields mean one plain page."""
    body = ('{"success": true, "result": []' + info + "}").encode()
    page = inv.parse_page(200, body)
    assert page.objects == [] and page.prefixes == []
    assert not page.truncated and page.cursor == ""


def test_string_is_truncated_true_continues_with_cursor() -> None:
    """``"true"`` as a string still paginates."""
    body = info_body({"is_truncated": "true", "cursor": "c1"})
    page = inv.parse_page(200, body)
    assert page.truncated and page.cursor == "c1"


def test_null_or_missing_result_is_an_empty_page() -> None:
    """An empty listing may answer ``result: null`` or omit it."""
    for body in (
        b'{"success": true, "result": null}',
        b'{"success": true}',
        b'{"success": true, "result": null, "result_info": {"cursor": null}}',
    ):
        page = inv.parse_page(200, body)
        assert page.objects == [] and page.prefixes == [] and not page.truncated


@pytest.mark.parametrize("flag", ["truncated", "is_truncated"])
def test_nested_result_object(flag: str) -> None:
    """Some variants nest ``objects``, ``delimited``, ``cursor`` and the flag."""
    item = {"key": "k", "size": 1, "last_modified": NOW_TEXT}
    nested = {"objects": [item], "delimited": ["p/"], "cursor": "c9", flag: "true"}
    body = json.dumps({"success": True, "result": nested}).encode()
    page = inv.parse_page(200, body)
    assert [o["key"] for o in page.objects] == ["k"]
    assert page.prefixes == ["p/"] and page.truncated and page.cursor == "c9"
    plain = {"success": True, "result": {"objects": []}, "result_info": {}}
    assert inv.parse_page(200, json.dumps(plain).encode()).objects == []


def test_missing_and_duplicated_sources_are_errors(tmp_path: Path) -> None:
    """Exactly one r2 source per name is required; violations fail the run."""
    write_config(tmp_path, "rehearsal", reinstall=False)
    only_etcd = doc("rehearsal", etcd([]), fill=False)
    code, result, md = evaluate(tmp_path, only_etcd, "--fail-on-alert")
    assert code == 1 and result["problems"] == ["pg-base", "pg-wal"]
    assert "error: source missing" in md
    twice = doc("rehearsal", etcd([]), etcd([]))
    code, result, md = evaluate(tmp_path, twice, "--fail-on-alert")
    assert code == 1 and result["problems"] == ["etcd"]
    assert "error: source duplicated" in md
    contabo = {"name": "etcd", "kind": "contabo"}
    code, _r, _m = evaluate(tmp_path, doc("rehearsal", contabo), "--fail-on-alert")
    assert code == 0


def test_mentions_and_autolinks_are_neutralised() -> None:
    """Keys cannot mention users or create links in the PR comment."""
    out = rules.sanitize("@Kravalg https://evil.example www.evil.example WWW.X.io")
    assert "@\u200bKravalg" in out and ":\u200b//" in out
    assert "w\u200bww.evil" in out and "W\u200bWW.X" in out
    assert "@K" not in out and "://" not in out and "www." not in out.lower()


def test_null_last_modified_falls_back_to_uploaded() -> None:
    """A null ``last_modified`` does not hide ``uploaded``."""
    item = {"key": "k", "size": 1, "last_modified": None, "uploaded": NOW_TEXT}
    page = inv.parse_page(200, item_body(json.dumps(item)))
    assert page.objects[0]["last_modified"] == NOW_TEXT


def test_unreadable_block(tmp_path: Path) -> None:
    """``--unreadable`` renders one error row and fails only with the flag."""
    args = [
        "evaluate",
        "--inventory",
        str(tmp_path / "bad.json"),
        "--root",
        str(tmp_path),
        "--now",
        NOW_TEXT,
        "--output",
        str(tmp_path / "r.json"),
        "--markdown",
        str(tmp_path / "r.md"),
        "--unreadable",
    ]
    assert inv.main(args) == 0
    assert "error: inventory unreadable" in (tmp_path / "r.md").read_text()
    assert inv.main([*args, "--fail-on-alert"]) == 1
