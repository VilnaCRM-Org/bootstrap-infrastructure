"""List, read, write and delete objects of one R2 bucket (standard library only).

The buckets of ``pulumi/clusters`` are in the default jurisdiction. A body goes through
a file, so that a base backup never has to fit into memory. An error names the verb, the
bucket, the HTTP status and the error code of S3, never more of a body or a credential.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import datetime
import hashlib
import http.client
import json
import os
import re
import shutil
import urllib.error
import urllib.request
import xml.etree.ElementTree as ElementTree  # nosec B405 - see _parse_listing
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from _sigv4 import canonical_path, canonical_query, sigv4_signature

API = "https://api.cloudflare.com/client/v4/accounts/{account}/tokens/verify"
ENDPOINT = "https://{account}.r2.cloudflarestorage.com"
REGION = "auto"
TIMEOUT = 300
# The largest object that one PUT may write.
MAX_PUT = 5 * 1024**3
ACCOUNT = re.compile(r"[0-9a-f]{32}")
BUCKET = re.compile(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]")
ERROR_CODE = re.compile(rb"<Code>([A-Za-z0-9]{1,60})</Code>")
EMPTY = hashlib.sha256(b"").hexdigest()

Opener = Callable[..., Any]


class R2Error(Exception):
    """A request failed, or an answer or an input is not usable."""

    status: int | None = None


@dataclass(frozen=True)
class Item:
    """One object of a listing."""

    key: str
    size: int
    etag: str
    modified: datetime.datetime


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects, so that a signature never follows to another host."""

    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        """Return None, which makes urllib raise."""


def default_opener() -> Opener:
    """Return an opener that refuses redirects."""
    return urllib.request.build_opener(_NoRedirect).open


def utc_now() -> datetime.datetime:
    """Return the current time."""
    return datetime.datetime.now(datetime.timezone.utc)


def customer_key_headers(key: str | None) -> dict[str, str]:
    """Return the SSE-C headers of a base64 key of 32 bytes, or none without a key."""
    if not key:
        return {}
    try:
        raw = base64.b64decode(key, validate=True)
    except binascii.Error:
        raw = b""
    if len(raw) != 32:
        raise R2Error("the customer key is not 32 bytes in base64")
    # S3 wants the MD5 of the key as a checksum; it protects nothing.
    digest = hashlib.md5(raw, usedforsecurity=False).digest()
    prefix = "x-amz-server-side-encryption-customer"
    return {
        f"{prefix}-algorithm": "AES256",
        f"{prefix}-key": key,
        f"{prefix}-key-md5": base64.b64encode(digest).decode(),
    }


def pair_of_token(
    account: str, token: str, opener: Opener | None = None
) -> tuple[str, str]:
    """Return the S3 key pair of a Cloudflare token: its id and its SHA-256."""
    if not ACCOUNT.fullmatch(account):
        raise R2Error("the account id is not valid")
    request = urllib.request.Request(
        API.format(account=account), headers={"Authorization": f"Bearer {token}"}
    )
    try:
        with (opener or default_opener())(request, timeout=TIMEOUT) as response:
            name = json.loads(response.read())["result"]["id"]
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
        raise R2Error("Cloudflare does not confirm the token") from None
    return str(name), hashlib.sha256(token.encode()).hexdigest()


def file_md5(path: Path) -> bytes:
    """Return the MD5 of a file, the checksum that S3 compares on a write."""
    with path.open("rb") as handle:
        return hashlib.file_digest(
            handle, lambda: hashlib.md5(usedforsecurity=False)
        ).digest()


def _text(node: ElementTree.Element, name: str) -> str:
    """Return the text of a child element in any namespace, or an empty string."""
    return node.findtext(f"{{*}}{name}") or ""


def _parse_listing(body: bytes) -> tuple[list[Item], str]:
    """Return the objects of one page and the token of the next one."""
    # The answer comes from R2 over TLS; a DTD, the way to an entity attack, is refused.
    if b"<!DOCTYPE" in body:
        raise R2Error("the listing is not readable: it has a document type")
    try:
        root = ElementTree.fromstring(body)  # nosec B314
        items = [
            Item(
                key=_text(entry, "Key"),
                size=int(_text(entry, "Size")),
                etag=_text(entry, "ETag").strip('"'),
                modified=datetime.datetime.fromisoformat(_text(entry, "LastModified")),
            )
            for entry in root.iterfind("{*}Contents")
        ]
    except (ElementTree.ParseError, ValueError) as error:
        raise R2Error("the listing is not readable") from error
    more = _text(root, "IsTruncated") == "true"
    token = _text(root, "NextContinuationToken")
    if more and not token:
        raise R2Error("the listing is not readable: its next page is missing")
    return items, token if more else ""


class Bucket:
    """One bucket with the key pair that may reach it."""

    def __init__(
        self,
        account: str,
        name: str,
        key_pair: tuple[str, str],
        opener: Opener | None = None,
        clock: Callable[[], datetime.datetime] = utc_now,
        endpoint: str = ENDPOINT,
    ) -> None:
        """Check the names; no request is made yet."""
        if not ACCOUNT.fullmatch(account) or not BUCKET.fullmatch(name):
            raise R2Error("the account id or the bucket name is not valid")
        self.name = name
        self._base = endpoint.format(account=account)
        self._access, self._secret = key_pair
        self._open = opener or default_opener()
        self._clock = clock

    def _request(
        self,
        method: str,
        key: str,
        query: Mapping[str, str],
        extra: Mapping[str, str],
        data: Any = None,
    ) -> urllib.request.Request:
        """Build one signed request; the body is covered by TLS and Content-MD5."""
        date = self._clock().strftime("%Y%m%dT%H%M%SZ")
        payload = "UNSIGNED-PAYLOAD" if data is not None else EMPTY
        headers = {
            "host": self._base.split("//", 1)[1],
            "x-amz-content-sha256": payload,
            "x-amz-date": date,
            **extra,
        }
        path = f"/{self.name}/{key}" if key else f"/{self.name}"
        names, signature = sigv4_signature(
            method=method,
            path=path,
            query=query,
            headers=headers,
            payload_hash=payload,
            secret=self._secret,
            amz_date=date,
            region=REGION,
            service="s3",
        )
        scope = f"{date[:8]}/{REGION}/s3/aws4_request"
        sent = {name: value for name, value in headers.items() if name != "host"}
        sent["Authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={self._access}/{scope},"
            f"SignedHeaders={names},Signature={signature}"
        )
        url = f"{self._base}{canonical_path(path)}"
        if query:
            url = f"{url}?{canonical_query(query)}"
        return urllib.request.Request(url, data=data, method=method, headers=sent)

    def _send(self, request: urllib.request.Request, sink: Any = None) -> bytes:
        """Send a request; write the answer to ``sink`` or return it."""
        what = f"{request.method} on {self.name}"
        try:
            with self._open(request, timeout=TIMEOUT) as response:
                if sink is None:
                    return response.read()
                shutil.copyfileobj(response, sink)
                return b""
        except urllib.error.HTTPError as error:
            found = None
            with contextlib.suppress(OSError, http.client.HTTPException):
                found = ERROR_CODE.search(error.read(4096))
            error.close()
            reason = f" ({found[1].decode()})" if found else ""
            failure = R2Error(f"{what} failed with HTTP {error.code}{reason}")
            failure.status = error.code
            raise failure from None
        except (OSError, http.client.HTTPException) as error:
            # urllib hides an error of the connection, such as a timeout, in a URLError.
            inner = getattr(error, "reason", None)
            cause = inner if isinstance(inner, Exception) else error
            raise R2Error(f"{what} failed: {type(cause).__name__}") from None

    def items(self, prefix: str = "") -> Iterator[Item]:
        """Yield every object below a prefix."""
        following: str | None = None
        while True:
            query = {"list-type": "2", "prefix": prefix}
            if following:
                query["continuation-token"] = following
            page, following = _parse_listing(
                self._send(self._request("GET", "", query, {}))
            )
            yield from page
            if not following:
                return

    def download(self, item: Item, path: Path, sse_key: str | None = None) -> None:
        """Read an object into a new file that only this user can read."""
        request = self._request("GET", item.key, {}, customer_key_headers(sse_key))
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "wb") as sink:
            self._send(request, sink)
        if path.stat().st_size != item.size:
            raise R2Error(f"GET on {self.name} gave another size than the listing")

    def upload(self, key: str, path: Path, sse_key: str | None = None) -> None:
        """Write a file as an object; R2 compares its checksum."""
        size = path.stat().st_size
        if size > MAX_PUT:
            raise R2Error(f"an object of {size} bytes needs a multipart upload")
        extra = {
            "content-length": str(size),
            "content-md5": base64.b64encode(file_md5(path)).decode(),
            "content-type": "application/octet-stream",
            **customer_key_headers(sse_key),
        }
        with path.open("rb") as data:
            self._send(self._request("PUT", key, {}, extra, data))

    def delete(self, key: str) -> None:
        """Delete an object."""
        self._send(self._request("DELETE", key, {}, {}))
