"""Tests for the S3 client of the copy and custody scripts (issues 696 and 766)."""

from __future__ import annotations

import base64
import hashlib
import io
import socket
import ssl
import sys
import urllib.request
from pathlib import Path
from typing import Any
from urllib.error import URLError

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests/unit")]

import _sigv4  # noqa: E402
import r2_objects as r2  # noqa: E402
from r2_fakes import ACCOUNT, FakeR2  # noqa: E402

KEY = base64.b64encode(b"k" * 32).decode()


def test_the_signature_is_the_one_of_the_aws_example() -> None:
    """GET Object with a range, from the S3 documentation of Signature Version 4."""
    empty = hashlib.sha256(b"").hexdigest()
    names, signature = _sigv4.sigv4_signature(
        method="GET",
        path="/test.txt",
        query={},
        headers={
            "Host": "examplebucket.s3.amazonaws.com",
            "Range": "bytes=0-9",
            "x-amz-content-sha256": empty,
            "x-amz-date": "20130524T000000Z",
        },
        payload_hash=empty,
        secret="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",  # gitleaks:allow
        amz_date="20130524T000000Z",
        region="us-east-1",
        service="s3",
    )
    assert names == "host;range;x-amz-content-sha256;x-amz-date"
    assert signature == (
        "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
    )


def test_objects_go_up_and_down_through_files(tmp_path: Path) -> None:
    """A name with special characters, three pages, and private files."""
    fake = FakeR2()
    bucket = fake.bucket("backups-etcd")
    source = tmp_path / "source"
    source.write_bytes(b"data")
    names = ["main/a &amp; b+c", "main/b", "main/c", "main/d", "main/e"]
    for name in names:
        bucket.upload(name, source, KEY)
    fake.put("backups-etcd", "other", b"")
    items = list(bucket.items("main/"))
    assert [item.key for item in items] == names
    assert {item.etag for item in items} == {hashlib.md5(b"data").hexdigest()}
    bucket.download(items[0], tmp_path / "copy", KEY)
    assert (tmp_path / "copy").read_bytes() == b"data"
    assert (tmp_path / "copy").stat().st_mode & 0o777 == 0o600
    bucket.delete("main/b")
    assert len(list(bucket.items("main/"))) == 4
    headers = {k.lower(): v for k, v in fake.requests[0].header_items()}
    assert headers["x-amz-server-side-encryption-customer-key"] == KEY
    assert (
        headers["content-md5"]
        == base64.b64encode(hashlib.md5(b"data").digest()).decode()
    )
    assert "x-amz-server-side-encryption-customer-key;" in headers["authorization"]


def test_a_wrong_size_and_a_big_file_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A short answer is an error, and so is an object above the limit of one PUT."""
    fake = FakeR2()
    bucket = fake.bucket("backups-etcd")
    fake.put("backups-etcd", "a", b"long")
    (item,) = bucket.items()
    fake.put("backups-etcd", "a", b"x")
    with pytest.raises(r2.R2Error, match="another size"):
        bucket.download(item, tmp_path / "a")
    monkeypatch.setattr(r2, "MAX_PUT", 0)
    with pytest.raises(r2.R2Error, match="multipart"):
        bucket.upload("b", tmp_path / "a")


@pytest.mark.parametrize(
    ("answer", "text"),
    [
        (403, "HTTP 403"),
        (TimeoutError("secret"), "failed: TimeoutError$"),
        # urllib puts an error of the connection into another one.
        (URLError(TimeoutError("secret")), "failed: TimeoutError$"),
        (URLError(socket.gaierror(-2, "secret")), "failed: gaierror$"),
        (URLError(ssl.SSLCertVerificationError("secret")), "failed: SSLCertV"),
        (URLError("secret"), "failed: URLError$"),
    ],
)
def test_an_error_names_the_verb_and_the_bucket_only(answer: Any, text: str) -> None:
    """No body and no credential is in the message."""
    fake = FakeR2()
    bucket = fake.bucket("backups-etcd")
    fake.fail = lambda method, name, key: answer
    with pytest.raises(r2.R2Error, match=text) as caught:
        bucket.delete("a")
    assert str(caught.value).startswith("DELETE on backups-etcd failed")
    assert "secret" not in str(caught.value)


@pytest.mark.parametrize(
    ("body", "text"),
    [
        (b"<!DOCTYPE x><x/>", "not readable: it has a doc"),
        (b"<x", "not readable"),
        (b"<x><Contents><Size>a</Size></Contents></x>", "not readable"),
        (b"<x><IsTruncated>true</IsTruncated></x>", "not readable: its next page"),
    ],
)
def test_a_bad_listing_is_an_error(body: bytes, text: str) -> None:
    """A listing that cannot be read is never an empty bucket."""
    bucket = r2.Bucket(
        ACCOUNT, "backups-etcd", ("a", "b"), lambda *_a, **_k: io.BytesIO(body)
    )
    with pytest.raises(r2.R2Error, match=text):
        list(bucket.items())


def test_wrong_names_and_keys_are_refused() -> None:
    """The account and the bucket name go into the address."""
    for account, name in (("x", "backups-etcd"), (ACCOUNT, "a/b")):
        with pytest.raises(r2.R2Error, match="not valid"):
            r2.Bucket(account, name, ("a", "b"))
    assert r2.customer_key_headers(None) == {}
    for key in ("***", base64.b64encode(b"short").decode()):
        with pytest.raises(r2.R2Error, match="not 32 bytes"):
            r2.customer_key_headers(key)


def test_the_opener_refuses_redirects() -> None:
    """A signature never goes to another host."""
    assert r2.default_opener()
    handler = r2._NoRedirect()
    request = urllib.request.Request("https://a.test")
    assert handler.redirect_request(request, None, 302, "", {}, "https://b") is None


def test_the_key_pair_of_a_token() -> None:
    """R2 derives the pair: the id of the token and the SHA-256 of its value."""

    def answer(body: bytes) -> Any:
        return lambda request, timeout: io.BytesIO(body)

    good = answer(b'{"result": {"id": "abc"}}')
    assert r2.pair_of_token(ACCOUNT, "token", good) == (
        "abc",
        hashlib.sha256(b"token").hexdigest(),
    )
    with pytest.raises(r2.R2Error, match="does not confirm"):
        r2.pair_of_token(ACCOUNT, "token", answer(b'{"result": null}'))
    with pytest.raises(r2.R2Error, match="not valid"):
        r2.pair_of_token("x", "token", good)
