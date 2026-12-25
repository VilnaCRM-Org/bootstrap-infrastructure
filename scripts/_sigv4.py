"""Signature Version 4 for the S3 interface of Cloudflare R2, standard library only.

``contabo_reinstall`` and ``r2_objects`` share it. The backup copy also runs in a
cluster from the plain Python image, so nothing here may need another package.
"""

from __future__ import annotations

import hashlib
import hmac
import urllib.parse
from collections.abc import Mapping


def _hmac(key: bytes, text: str) -> bytes:
    """Return the HMAC-SHA256 of a text."""
    return hmac.new(key, text.encode("utf-8"), hashlib.sha256).digest()


def signing_key(secret: str, date: str, region: str, service: str) -> bytes:
    """Derive the AWS Signature Version 4 signing key."""
    key = _hmac(f"AWS4{secret}".encode(), date)
    return _hmac(_hmac(_hmac(key, region), service), "aws4_request")


def _quote(text: str) -> str:
    """Percent-encode with the SigV4 unreserved set."""
    return urllib.parse.quote(text, safe="-_.~")


def canonical_query(params: Mapping[str, str]) -> str:
    """Return the sorted, percent-encoded query string of SigV4."""
    return "&".join(
        f"{_quote(name)}={_quote(value)}" for name, value in sorted(params.items())
    )


def canonical_path(path: str) -> str:
    """Return the S3 canonical URI: each segment encoded once."""
    return urllib.parse.quote(path, safe="/-_.~")


def sigv4_signature(
    *,
    method: str,
    path: str,
    query: Mapping[str, str],
    headers: Mapping[str, str],
    payload_hash: str,
    secret: str,
    amz_date: str,
    region: str,
    service: str,
) -> tuple[str, str]:
    """Return ``(signed header names, hex signature)`` of one SigV4 request."""
    lowered = {name.lower(): " ".join(value.split()) for name, value in headers.items()}
    names = sorted(lowered)
    canonical = "\n".join(
        [
            method,
            canonical_path(path),
            canonical_query(query),
            "".join(f"{name}:{lowered[name]}\n" for name in names),
            ";".join(names),
            payload_hash,
        ]
    )
    date = amz_date[:8]
    scope = f"{date}/{region}/{service}/aws4_request"
    to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            scope,
            hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        ]
    )
    key = signing_key(secret, date, region, service)
    signature = hmac.new(key, to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    return ";".join(names), signature
