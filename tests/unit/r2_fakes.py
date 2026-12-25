"""An S3 server in memory for the tests of the copy and custody scripts."""

from __future__ import annotations

import hashlib
import io
import urllib.error
import urllib.parse
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from xml.sax.saxutils import escape

import r2_objects as r2

ACCOUNT = "0123456789abcdef0123456789abcdef"
START = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


class FakeR2:
    """Buckets as ``{bucket: {key: (data, modified, headers)}}``; two keys on a page."""

    def __init__(self) -> None:
        """Start with no bucket, at a fixed time."""
        self.now = START
        self.buckets: dict[str, dict[str, tuple[bytes, datetime, Any]]] = {}
        self.locked: set[str] = set()
        self.fail: Callable[[str, str, str], int | Exception | None] = (
            lambda method, bucket, key: None
        )
        self.requests: list[Any] = []
        self.body = lambda: io.BytesIO(b"<Error><Code>Refused</Code>secret</Error>")

    def bucket(self, name: str) -> r2.Bucket:
        """Open a bucket, and make it if it is new."""
        self.buckets.setdefault(name, {})
        return r2.Bucket(ACCOUNT, name, ("id", "key"), self, lambda: self.now)

    def put(self, bucket: str, key: str, data: bytes, when: datetime = START) -> None:
        """Store an object directly."""
        self.buckets.setdefault(bucket, {})[key] = (data, when, {})

    def __call__(self, request: Any, timeout: float) -> Any:
        """Answer one request."""
        assert timeout > 0
        self.requests.append(request)
        url = urllib.parse.urlsplit(request.full_url)
        _root, bucket, *rest = url.path.split("/", 2)
        key = urllib.parse.unquote(rest[0]) if rest else ""
        method = request.get_method()
        answer = self.fail(method, bucket, key)
        if isinstance(answer, Exception):
            raise answer
        objects = self.buckets[bucket]
        if answer is None and bucket in self.locked:
            if method == "DELETE" or (method == "PUT" and key in objects):
                answer = 403
        if answer is not None:
            raise urllib.error.HTTPError(
                request.full_url, answer, "no", {}, self.body()
            )  # type: ignore[arg-type]
        if method == "PUT":
            data = (
                request.data.read() if hasattr(request.data, "read") else request.data
            )
            objects[key] = (data or b"", self.now, dict(request.header_items()))
        elif method == "DELETE":
            objects.pop(key)
        elif not key:
            return io.BytesIO(self._page(objects, urllib.parse.parse_qs(url.query)))
        else:
            return io.BytesIO(objects[key][0])
        return io.BytesIO(b"")

    @staticmethod
    def _page(objects: dict[str, Any], query: dict[str, list[str]]) -> bytes:
        """Return one page of a listing."""
        prefix = query.get("prefix", [""])[0]
        start = int(query.get("continuation-token", ["0"])[0])
        keys = sorted(key for key in objects if key.startswith(prefix))
        rows = "".join(
            f"<Contents><Key>{escape(key)}</Key><Size>{len(objects[key][0])}</Size>"
            f'<ETag>"{hashlib.md5(objects[key][0], usedforsecurity=False).hexdigest()}"'
            f"</ETag><LastModified>{objects[key][1]:%Y-%m-%dT%H:%M:%S.000Z}"
            "</LastModified></Contents>"
            for key in keys[start : start + 2]
        )
        more = len(keys) > start + 2
        token = f"<NextContinuationToken>{start + 2}</NextContinuationToken>"
        return (
            '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            f"<IsTruncated>{str(more).lower()}</IsTruncated>{token if more else ''}"
            f"{rows}</ListBucketResult>"
        ).encode()
