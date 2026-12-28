"""Minimal HTTPS clients for the release scripts: GitHub REST and GHCR reads.

Standard library only. Redirects are refused, so a token never follows one to
another host.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from release_record import SHA_RE

GITHUB_API = "https://api.github.com"
REGISTRY = "https://ghcr.io"
TIMEOUT = 30
MAX_BODY = 8 * 1024 * 1024
MANIFEST_TYPES = ", ".join(
    (
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.oci.image.manifest.v1+json",
    )
)

Opener = Callable[..., Any]


class HttpError(Exception):
    """A request failed; carries the HTTP status, or 0 for a transport error."""

    def __init__(self, status: int, where: str) -> None:
        """Keep the status and a location without credentials."""
        super().__init__(f"HTTP {status or 'transport error'} for {where}")
        self.status = status


class NotTextError(HttpError):
    """GitHub answered, but the path holds no text file. Asking again does not help."""

    def __init__(self, where: str) -> None:
        """Say what is wrong instead of blaming the transport."""
        super().__init__(0, where)
        self.args = (f"{where} is no text file",)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Turn every redirect into an error."""

    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        """Refuse the redirect; urllib then raises the 3xx as an HTTPError."""
        return None


def default_opener() -> Opener:
    """Return an opener that never follows a redirect."""
    return urllib.request.build_opener(_NoRedirect).open


@dataclass(frozen=True)
class Call:
    """One HTTP request."""

    url: str
    method: str = "GET"
    headers: Mapping[str, str] = field(default_factory=dict)
    body: bytes | None = None


def request(opener: Opener, call: Call) -> bytes:
    """Send one request and return its body; raise ``HttpError`` otherwise."""
    where = f"{call.method} {urllib.parse.urlsplit(call.url).path}"
    message = urllib.request.Request(
        call.url, data=call.body, method=call.method, headers=dict(call.headers)
    )
    try:
        with opener(message, timeout=TIMEOUT) as response:
            data = response.read(MAX_BODY + 1)
    except urllib.error.HTTPError as error:
        raise HttpError(error.code, where) from None
    except (OSError, http.client.HTTPException):
        raise HttpError(0, where) from None
    if len(data) > MAX_BODY:
        raise HttpError(0, f"{where} (body too large)")
    return data


@dataclass(frozen=True)
class GitHub:
    """GitHub REST client bound to one token."""

    token: str
    opener: Opener

    def call(self, method: str, path: str, payload: Any = None) -> Any:
        """Call ``path`` and return the decoded JSON (``None`` without a body)."""
        body = None if payload is None else json.dumps(payload).encode()
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "User-Agent": "release-automation",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        call = Call(f"{GITHUB_API}/{path}", method, headers, body)
        data = request(self.opener, call)
        return json.loads(data) if data else None

    def branch(self, repo: str, name: str) -> str | None:
        """Return the commit of a branch, or ``None`` when it is absent.

        Every other call takes this commit and no name: GitHub also accepts a tag where
        it accepts a branch, and a tag may be called ``main``.
        """
        full = f"refs/heads/{name}"
        try:
            found = self.call("GET", f"repos/{repo}/git/ref/heads/{name}")
        except HttpError as error:
            if error.status == 404:
                return None
            raise
        kind, sha = found["object"]["type"], found["object"]["sha"]
        if found["ref"] != full or kind != "commit" or not SHA_RE.fullmatch(sha):
            raise HttpError(0, f"{full} names no commit")
        return str(sha)

    def file(self, repo: str, path: str, commit: str) -> tuple[str, str] | None:
        """Return ``(text, blob sha)`` of a file, or ``None`` when it is absent."""
        if not SHA_RE.fullmatch(commit):
            raise ValueError("a file is read at a commit, never at a branch or tag")
        query = urllib.parse.urlencode({"ref": commit})
        try:
            document = self.call("GET", f"repos/{repo}/contents/{path}?{query}")
        except HttpError as error:
            if error.status == 404:
                return None
            raise
        # A service owns this path, so it may be a folder or hold any bytes. One refused
        # service must not stop the run for the others.
        try:
            # GitHub sends a file over 1 MB with the encoding "none" and no content.
            if document.get("encoding", "base64") != "base64":
                raise NotTextError(f"{path} of {repo}")
            text = base64.b64decode(document["content"]).decode()
            return text, str(document["sha"])
        except (AttributeError, KeyError, TypeError, ValueError):
            raise NotTextError(f"{path} of {repo}") from None


@dataclass(frozen=True)
class Manifest:
    """One OCI manifest and the digest of its exact bytes."""

    digest: str
    document: dict[str, Any]


@dataclass(frozen=True)
class Registry:
    """Anonymous GHCR reader; the packages are public."""

    opener: Opener

    def token(self, repository: str) -> str | None:
        """Return an anonymous pull token, ``None`` when the package is unreadable."""
        query = urllib.parse.urlencode(
            {"service": "ghcr.io", "scope": f"repository:{repository}:pull"}
        )
        try:
            data = request(self.opener, Call(f"{REGISTRY}/token?{query}"))
        except HttpError as error:
            if error.status in {401, 403, 404}:
                return None
            raise
        return str(json.loads(data)["token"])

    def manifest(self, repository: str, reference: str, token: str) -> Manifest | None:
        """Return the manifest of a tag, or ``None`` when the tag does not exist."""
        call = Call(
            f"{REGISTRY}/v2/{repository}/manifests/{reference}",
            headers={"Accept": MANIFEST_TYPES, "Authorization": f"Bearer {token}"},
        )
        try:
            data = request(self.opener, call)
        except HttpError as error:
            if error.status == 404:
                return None
            raise
        # A service writes this package; a refused one must not stop the others.
        try:
            document = json.loads(data)
            dict((document.get("annotations") or {}).items())
        except (AttributeError, RecursionError, ValueError):
            raise HttpError(0, f"{reference} of {repository} is no manifest") from None
        return Manifest(f"sha256:{hashlib.sha256(data).hexdigest()}", document)
