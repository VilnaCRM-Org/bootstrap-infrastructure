"""Unit tests for the GitHub and GHCR clients of the release scripts (S6.3)."""

from __future__ import annotations

import base64
import hashlib
import http.server
import io
import json
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import _release_http as web  # noqa: E402

TOKEN = "token-SENTINEL"
SHA = "a" * 40
peers: list[Any] = []


class FakeOpener:
    """Returns one prepared answer and records the request."""

    def __init__(self, answer: bytes | Exception) -> None:
        self.answer = answer
        self.request: urllib.request.Request | None = None
        self.timeout: float | None = None

    def __call__(self, message: urllib.request.Request, timeout: float) -> io.BytesIO:
        self.request, self.timeout = message, timeout
        if isinstance(self.answer, Exception):
            raise self.answer
        return io.BytesIO(self.answer)


def http_error(status: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://x", status, "no", Message(), None)


def test_github_sends_the_token_and_the_json_payload() -> None:
    opener = FakeOpener(b'{"number": 3}')
    answer = web.GitHub(TOKEN, opener).call("POST", "repos/o/r/pulls", {"a": 1})
    assert answer == {"number": 3}
    sent = opener.request
    assert sent is not None and sent.get_method() == "POST"
    assert sent.full_url == "https://api.github.com/repos/o/r/pulls"
    assert sent.get_header("Authorization") == f"Bearer {TOKEN}"
    assert json.loads(sent.data or b"") == {"a": 1}
    assert opener.timeout == web.TIMEOUT


def test_github_returns_none_for_an_empty_body_and_sends_none() -> None:
    opener = FakeOpener(b"")
    assert web.GitHub(TOKEN, opener).call("DELETE", "x") is None
    assert opener.request is not None and opener.request.data is None


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (http_error(500), 500),
        (urllib.error.URLError("refused"), 0),
        (TimeoutError(), 0),
        (web.http.client.BadStatusLine("x"), 0),
    ],
)
def test_failures_become_http_errors_without_credentials(
    error: Exception, status: int
) -> None:
    with pytest.raises(web.HttpError) as caught:
        web.GitHub(TOKEN, FakeOpener(error)).call("GET", "repos/o/r?q=1")
    assert caught.value.status == status
    assert "GET /repos/o/r" in str(caught.value) and TOKEN not in str(caught.value)


def test_an_oversized_body_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web, "MAX_BODY", 3)
    with pytest.raises(web.HttpError, match="too large"):
        web.GitHub(TOKEN, FakeOpener(b"1234")).call("GET", "x")


def test_file_returns_text_and_blob_or_none() -> None:
    document = {"content": base64.b64encode(b"hello").decode(), "sha": "blob"}
    opener = FakeOpener(json.dumps(document).encode())
    assert web.GitHub(TOKEN, opener).file("o/r", "a/b", SHA) == ("hello", "blob")
    assert opener.request is not None
    assert opener.request.full_url.endswith(f"/repos/o/r/contents/a/b?ref={SHA}")
    assert web.GitHub(TOKEN, FakeOpener(http_error(404))).file("o/r", "a", SHA) is None
    with pytest.raises(web.HttpError):
        web.GitHub(TOKEN, FakeOpener(http_error(403))).file("o/r", "a", SHA)


@pytest.mark.parametrize(
    "document",
    [
        [{"name": "a", "type": "file"}],
        {"type": "submodule", "sha": "blob"},
        {"content": None, "sha": "blob"},
        # A file over 1 MB.
        {"content": "", "encoding": "none", "sha": "blob"},
        {"content": base64.b64encode(b"\xff").decode(), "sha": "blob"},
    ],
)
def test_a_path_without_a_text_file_is_a_failed_request(document: Any) -> None:
    opener = FakeOpener(json.dumps(document).encode())
    with pytest.raises(web.NotTextError, match="^a of o/r is no text file$"):
        web.GitHub(TOKEN, opener).file("o/r", "a", SHA)


@pytest.mark.parametrize("name", ["main", "refs/heads/main", "deploy/prod", SHA[:12]])
def test_a_file_is_never_read_at_a_name(name: str) -> None:
    opener = FakeOpener(b"{}")
    with pytest.raises(ValueError, match="never at a branch or tag"):
        web.GitHub(TOKEN, opener).file("o/r", "a", name)
    assert opener.request is None


def ref(name: str = "refs/heads/main", kind: str = "commit", sha: str = SHA) -> bytes:
    return json.dumps({"ref": name, "object": {"type": kind, "sha": sha}}).encode()


def test_a_branch_is_resolved_by_its_full_name() -> None:
    opener = FakeOpener(ref())
    assert web.GitHub(TOKEN, opener).branch("o/r", "main") == SHA
    assert opener.request is not None
    assert opener.request.full_url.endswith("/repos/o/r/git/ref/heads/main")
    assert web.GitHub(TOKEN, FakeOpener(http_error(404))).branch("o/r", "main") is None
    with pytest.raises(web.HttpError):
        web.GitHub(TOKEN, FakeOpener(http_error(403))).branch("o/r", "main")


@pytest.mark.parametrize(
    "answer", [ref("refs/tags/main"), ref(kind="tag"), ref(sha="main")]
)
def test_a_tag_named_main_is_not_the_branch(answer: bytes) -> None:
    with pytest.raises(web.HttpError, match="refs/heads/main names no commit"):
        web.GitHub(TOKEN, FakeOpener(answer)).branch("o/r", "main")


def test_registry_token_is_none_for_an_unreadable_package() -> None:
    opener = FakeOpener(b'{"token": "anonymous"}')
    assert web.Registry(opener).token("vilnacrm-org/website") == "anonymous"
    assert opener.request is not None
    assert "scope=repository%3Avilnacrm-org%2Fwebsite%3Apull" in opener.request.full_url
    for status in (401, 403, 404):
        assert web.Registry(FakeOpener(http_error(status))).token("x") is None
    with pytest.raises(web.HttpError):
        web.Registry(FakeOpener(http_error(502))).token("x")


@pytest.mark.parametrize(
    "body", [b"[]", b"no json", b"\xff", b'{"annotations": ["a"]}', b"[" * 100_000]
)
def test_a_tag_without_a_manifest_is_a_failed_request(body: bytes) -> None:
    with pytest.raises(web.HttpError, match="is no manifest"):
        web.Registry(FakeOpener(body)).manifest("a/b", "source-1", "anonymous")


def test_manifest_digest_is_computed_from_the_bytes() -> None:
    body = b'{"mediaType": "x"}'
    opener = FakeOpener(body)
    manifest = web.Registry(opener).manifest("a/b", "source-1", "anonymous")
    assert manifest == web.Manifest(
        f"sha256:{hashlib.sha256(body).hexdigest()}", {"mediaType": "x"}
    )
    assert opener.request is not None
    assert opener.request.full_url == "https://ghcr.io/v2/a/b/manifests/source-1"
    missing = web.Registry(FakeOpener(http_error(404)))
    assert missing.manifest("a/b", "t", "anonymous") is None
    with pytest.raises(web.HttpError):
        web.Registry(FakeOpener(http_error(401))).manifest("a/b", "t", "anonymous")


@pytest.fixture
def redirecting_server() -> Iterator[tuple[str, list[str]]]:
    seen: list[str] = []
    peers.clear()

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:  # noqa: N802
            seen.append(self.path)
            peers.append(self.client_address)
            self.send_response(302 if self.path == "/start" else 200)
            self.send_header("Location", "/target")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_args: Any) -> None:
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}", seen
    server.shutdown()
    server.server_close()


def test_every_request_has_a_connection_of_its_own(
    redirecting_server: tuple[str, list[str]],
) -> None:
    """A kept connection could ask one version again and again (_site_probe.py)."""
    base, _seen = redirecting_server
    opener = web.default_opener()
    for _ in range(3):
        web.request(opener, web.Call(f"{base}/target"))
    assert len(set(peers)) == 3


def test_the_default_opener_never_follows_a_redirect(
    redirecting_server: tuple[str, list[str]],
) -> None:
    base, seen = redirecting_server
    with pytest.raises(web.HttpError) as caught:
        web.request(web.default_opener(), web.Call(f"{base}/start"))
    assert caught.value.status == 302 and seen == ["/start"]
