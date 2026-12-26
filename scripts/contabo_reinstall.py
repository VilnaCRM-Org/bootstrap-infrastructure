"""Reinstall helper for the Contabo k3s nodes (issue 389, S1.8).

Pulumi keeps ``ignoreChanges`` on ``userData``, ``imageId``, ``rootPassword`` and
``sshKeys``; a node is reinstalled only by this helper, from the approved apply
job, after ``pulumi up`` succeeded.

Subcommands:

* ``fetch`` reads (GET only) the reinstall ledger, the done reports of accepted
  nodes and the standard image list into ``--output-dir`` for the preview job.
* ``plan`` computes the deterministic, secret-free ``reinstall-plan.json`` from
  the committed stack file, the redacted preview, the ``discover`` summary, the
  ledger and the label acknowledgement. Findings RI001 to RI019 and RI021 refuse
  an ``up`` while a node is pending. RI018 and RI019 refuse a firewall attach and also
  refuse it when no node is pending (issue 792).
* ``apply`` recomputes the plan from live reads, requires the same SHA-256 as the
  approved plan, checks the bootstrap inputs (RI020: the Cloudflare tunnel
  tokens of a Zero Trust stack), then wipes at most one node:
  two-phase ledger, bootstrap object, presigned URLs, user data scan and one
  Contabo ``PUT /v1/compute/instances/<id>``.

The only Contabo write of the repository is the one reinstall ``PUT`` below. Secret
values come from the environment, are never printed, never written to a local file
and reach only the bootstrap object in the R2 state bucket. The user data carries
presigned URLs and no secret.
"""

from __future__ import annotations

import argparse
import base64
import datetime
import hashlib
import hmac
import html
import http.client
import importlib
import importlib.util
import ipaddress
import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import contabo_cloud_init as cloud_init
import contabo_preapply_guard as guard
import contabo_stack as stack_helpers
import yaml
from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2

DESCRIPTION = "Plan and apply the pinned k3s reinstall of the Contabo nodes."
ACK_LABEL = "allow-destructive-infra-change"
REPO_URL = "https://github.com/VilnaCRM-Org/bootstrap-infrastructure.git"
CERT_RE = re.compile(
    r"-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----", re.DOTALL
)
ENV_BY_STACK = {stack: env for env, stack in stack_helpers.ENVIRONMENT_STACKS.items()}
TENANCY_VALUES = Path("platform/tenancy/values.yaml")
PLAN_SCHEMA = 1
ATTACH_CODES = frozenset({"RI018", "RI019"})
# Only these firewall steps can change the attachment; ``same`` never does.
ATTACH_OPS = ("create", "update")
UNKNOWN_IDS = "<unknown>"

# ----------------------------------------------------------------- R2 and Contabo
R2_REGION = "auto"
R2_SERVICE = "s3"
# The state bucket is created with ``jurisdiction: eu`` (see ``r2_backend_url``),
# so its S3 API is reachable only through the ``.eu.`` endpoint.
R2_STATE_HOST = "{account}.eu.r2.cloudflarestorage.com"
# The etcd snapshot bucket endpoint written into the k3s config (S1.5).
R2_ETCD_ENDPOINT = "{account}.r2.cloudflarestorage.com"
LEDGER_PREFIX = "contabo-reinstall"
# Done reports stay under ``BOOTSTRAP_PREFIX``; the secret-bearing per-node
# objects live under their own prefix so a 1-day R2 expiry rule can cover it.
BOOTSTRAP_PREFIX = "contabo-bootstrap"
BOOTSTRAP_OBJECT_PREFIX = "contabo-bootstrap-objects"
OBJECT_KEY = re.compile(
    r"contabo-bootstrap-objects/(?P<stack>[a-z0-9-]+)/(?P<node>[a-z0-9-]+)/"
    r"(?P<nonce>[0-9a-f]{32})\.json"
)
GET_EXPIRY = 3600
DELETE_EXPIRY = 3600
DONE_EXPIRY = 604800
MAX_PRESIGN = 604800
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
INSTANCE_PATH = "/v1/compute/instances/{instance_id}"
INSTANCE_ID = re.compile(r"\d{1,20}")
IMAGES_PATH = "/v1/compute/images"
PAGE_SIZE = stack_helpers.PAGE_SIZE
TIMEOUT = 30.0
LEDGER_STATUSES = ("intent", "accepted", "failed")
REPORT_APPLICATIONS = ("root", "argocd")
COMMON_ENV = (
    "K3S_CLUSTER_TOKEN",
    "K3S_ETCD_S3_ACCESS_KEY_ID",
    "K3S_ETCD_S3_SECRET_ACCESS_KEY",
)
INIT_ENV = (
    "K3S_SEALING_CERT_PEM",
    "K3S_SEALING_KEY_PEM",
    "ARGOCD_GITHUB_APP_ID",
    "ARGOCD_GITHUB_APP_INSTALLATION_ID",
    "ARGOCD_GITHUB_APP_PRIVATE_KEY",
)
R2_ENV = (
    ("R2_ACCESS_KEY_ID", "AWS_ACCESS_KEY_ID"),
    ("R2_SECRET_ACCESS_KEY", "AWS_SECRET_ACCESS_KEY"),
)
WG_ENV_PREFIX = "CONTABO_WG_PRIVATE_KEY_"
# Cloudflare Zero Trust (issue 751): the tunnel tokens are fetched at apply time.
CLOUDFLARE_ENV = "CLOUDFLARE_API_TOKEN"
CLOUDFLARE_API = "https://api.cloudflare.com/client/v4"
ZERO_TRUST_KEY = "contabo-clusters:zeroTrust"
TUNNEL_ID = re.compile(r"[0-9A-Za-z-]{1,64}")
TUNNEL_TOKEN = re.compile(r"[\x21-\x7e]{1,4096}")
REVISION = re.compile(r"[0-9a-f]{40}")
SEAM_MODULE = "contabo_node_network"
SEAM_KEYS = ("files", "units", "mask", "interface")

Opener = Callable[..., Any]
Clock = Callable[[], datetime.datetime]


class ReinstallError(RuntimeError):
    """Raised when an input is malformed or an exchange fails."""


class OutcomeUnknown(ReinstallError):
    """Raised when the Contabo call may or may not have started a reinstall."""


class DefiniteRejection(ReinstallError):
    """Raised when the reinstall PUT was definitely never repeated or applied."""


class TransportError(OSError):
    """Raised for a protocol-level HTTP failure (for example a truncated body)."""


class LedgerConflict(ReinstallError):
    """Raised when a conditional ledger write finds a changed ledger."""


# ------------------------------------------------------------------------ SigV4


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


def presign_url(
    *,
    method: str,
    host: str,
    path: str,
    expires: int,
    access_key: str,
    secret: str,
    amz_date: str,
    region: str = R2_REGION,
    service: str = R2_SERVICE,
) -> str:
    """Return a SigV4 query-string presigned URL (signed header: host only)."""
    if not 1 <= expires <= MAX_PRESIGN:
        raise ValueError(f"presign expiry must be 1..{MAX_PRESIGN} seconds")
    scope = f"{amz_date[:8]}/{region}/{service}/aws4_request"
    query = {
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
        "X-Amz-Credential": f"{access_key}/{scope}",
        "X-Amz-Date": amz_date,
        "X-Amz-Expires": str(expires),
        "X-Amz-SignedHeaders": "host",
    }
    _names, signature = sigv4_signature(
        method=method,
        path=path,
        query=query,
        headers={"host": host},
        payload_hash="UNSIGNED-PAYLOAD",
        secret=secret,
        amz_date=amz_date,
        region=region,
        service=service,
    )
    query["X-Amz-Signature"] = signature
    return f"https://{host}{canonical_path(path)}?{canonical_query(query)}"


# --------------------------------------------------------------------------- HTTP


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so a signature or token never follows to another host."""

    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        """Return None so urllib raises instead of following the redirect."""
        return None


def default_opener() -> Opener:
    """Return the redirect-refusing urllib opener."""
    return urllib.request.build_opener(_NoRedirect).open


def _http(
    opener: Opener, request: urllib.request.Request
) -> tuple[int, bytes, Mapping[str, str]]:
    """Send one request; HTTP error statuses (redirects too) are returned."""
    try:
        with opener(request, timeout=TIMEOUT) as response:
            headers = getattr(response, "headers", None) or {}
            return int(response.status), response.read(), headers
    except urllib.error.HTTPError as error:
        try:
            return int(error.code), error.read(), {}
        except http.client.HTTPException as broken:
            raise TransportError(type(broken).__name__) from broken
        finally:
            error.close()
    except http.client.HTTPException as error:
        raise TransportError(type(error).__name__) from error


def _json_body(body: bytes) -> Any:
    """Decode a JSON body; anything else (including empty) decodes to None."""
    try:
        return json.loads(body.decode("utf-8")) if body else None
    except ValueError:
        return None


class R2Client:
    """SigV4 client for the one R2 state bucket (ledger and bootstrap objects)."""

    def __init__(
        self,
        account_id: str,
        access_key: str,
        secret_key: str,
        opener: Opener,
        clock: Clock,
        bucket: str = stack_helpers.R2_BUCKET,
    ) -> None:
        """Store the credentials; no request is made yet."""
        self.host = R2_STATE_HOST.format(account=account_id)
        self.bucket = bucket
        self._access_key = access_key
        self._secret_key = secret_key
        self._open = opener
        self._clock = clock

    def _path(self, key: str) -> str:
        """Return the path-style object path."""
        return f"/{self.bucket}/{key}" if key else f"/{self.bucket}"

    def _amz_date(self) -> str:
        """Return the current UTC time in SigV4 form."""
        return self._clock().strftime("%Y%m%dT%H%M%SZ")

    def _signed(
        self,
        method: str,
        key: str,
        query: Mapping[str, str],
        body: bytes,
        extra: Mapping[str, str],
    ) -> tuple[int, bytes, Mapping[str, str]]:
        """Send one header-signed request."""
        amz_date = self._amz_date()
        payload_hash = hashlib.sha256(body).hexdigest()
        headers = {
            "host": self.host,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
            **extra,
        }
        path = self._path(key)
        names, signature = sigv4_signature(
            method=method,
            path=path,
            query=query,
            headers=headers,
            payload_hash=payload_hash,
            secret=self._secret_key,
            amz_date=amz_date,
            region=R2_REGION,
            service=R2_SERVICE,
        )
        scope = f"{amz_date[:8]}/{R2_REGION}/{R2_SERVICE}/aws4_request"
        sent = {name: value for name, value in headers.items() if name != "host"}
        sent["Authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={self._access_key}/{scope},"
            f"SignedHeaders={names},Signature={signature}"
        )
        url = f"https://{self.host}{canonical_path(path)}"
        if query:
            url = f"{url}?{canonical_query(query)}"
        request = urllib.request.Request(  # nosec B310 - fixed https R2 host
            url, data=body or None, method=method, headers=sent
        )
        return _http(self._open, request)

    def get_object(self, key: str) -> tuple[bytes, str | None] | None:
        """Return ``(body, etag)``, or None when the object does not exist."""
        status, body, headers = self._signed("GET", key, {}, b"", {})
        if status == 404:
            return None
        if status != 200:
            raise ReinstallError(f"R2 GET of {key} failed with HTTP {status}")
        return body, headers.get("ETag")

    def put_object(
        self,
        key: str,
        body: bytes,
        *,
        if_match: str | None = None,
        if_none_match: bool = False,
    ) -> str | None:
        """Write an object, optionally conditionally; return the new ETag."""
        extra = {"content-type": "application/json"}
        if if_match is not None:
            extra["if-match"] = if_match
        if if_none_match:
            extra["if-none-match"] = "*"
        status, _body, headers = self._signed("PUT", key, {}, body, extra)
        if status == 412:
            raise LedgerConflict(
                f"R2 conditional write of {key} found a changed object"
            )
        if status != 200:
            raise ReinstallError(f"R2 PUT of {key} failed with HTTP {status}")
        return headers.get("ETag")

    def delete_object(self, key: str) -> None:
        """Delete an object; a missing object counts as deleted."""
        status, _body, _headers = self._signed("DELETE", key, {}, b"", {})
        if status not in (200, 204, 404):
            raise ReinstallError(f"R2 DELETE of {key} failed with HTTP {status}")

    def list_keys(self, prefix: str) -> list[str]:
        """Return every key under a prefix, following every continuation."""
        keys: list[str] = []
        token: str | None = None
        while True:
            query = {"list-type": "2", "prefix": prefix}
            if token is not None:
                query["continuation-token"] = token
            status, body, _headers = self._signed("GET", "", query, b"", {})
            if status != 200:
                raise ReinstallError(f"R2 list of {prefix} failed with HTTP {status}")
            text = body.decode("utf-8", "replace")
            keys.extend(html.unescape(k) for k in re.findall(r"<Key>(.*?)</Key>", text))
            more = re.search(
                r"<NextContinuationToken>(.*?)</NextContinuationToken>", text
            )
            if "<IsTruncated>true</IsTruncated>" not in text:
                return keys
            if more is None:
                raise ReinstallError(
                    f"R2 list of {prefix} is truncated without a continuation token"
                )
            token = html.unescape(more.group(1))

    def presign(self, method: str, key: str, expires: int) -> str:
        """Return a presigned URL for one object and verb."""
        return presign_url(
            method=method,
            host=self.host,
            path=self._path(key),
            expires=expires,
            access_key=self._access_key,
            secret=self._secret_key,
            amz_date=self._amz_date(),
        )


class ContaboReinstallClient:
    """Contabo client: image listing (GET) and the one reinstall PUT."""

    def __init__(self, credentials: stack_helpers.Credentials, opener: Opener) -> None:
        """Prepare the token source; no request is made yet."""
        self._open = opener
        self._tokens = stack_helpers.OAuthTokenSource(credentials, opener, TIMEOUT)

    def _headers(self) -> dict[str, str]:
        """Return the bearer headers of one request."""
        return {
            "Authorization": f"Bearer {self._tokens.token()}",
            "x-request-id": str(uuid.uuid4()),
        }

    def _get_images_once(self, query: str) -> tuple[int, bytes]:
        """Send one GET of the image list."""
        request = urllib.request.Request(  # nosec B310 - fixed https base URL
            f"{stack_helpers.API_BASE}{IMAGES_PATH}?{query}",
            method="GET",
            headers=self._headers(),
        )
        status, body, _headers = _http(self._open, request)
        return status, body

    def _images_page(self, query: str, page: int) -> tuple[list[Any], int]:
        """Return one page of images and the page count; retry once after a 401."""
        status, body = self._get_images_once(query)
        if status == 401:
            self._tokens.reset()
            status, body = self._get_images_once(query)
        payload = _json_body(body)
        pagination = payload.get("_pagination") if isinstance(payload, dict) else None
        total = pagination.get("totalPages") if isinstance(pagination, dict) else None
        data = payload.get("data") if isinstance(payload, dict) else None
        if status != 200 or not isinstance(data, list) or not isinstance(total, int):
            raise ReinstallError(f"GET {IMAGES_PATH} page {page} failed: HTTP {status}")
        return data, total

    def list_images(self, name: str) -> list[dict[str, Any]]:
        """Return the standard images that match a name, following every page."""
        images: list[dict[str, Any]] = []
        page = 1
        while True:
            query = urllib.parse.urlencode(
                {"standardImage": "true", "name": name, "page": page, "size": PAGE_SIZE}
            )
            data, total = self._images_page(query, page)
            images.extend(item for item in data if isinstance(item, dict))
            if page >= total:
                return images
            page += 1

    def _put_once(
        self,
        instance_id: str,
        payload: bytes,
        auth: Mapping[str, str] | None = None,
    ) -> tuple[int, bytes]:
        """Send the one reinstall request (with ``auth`` headers when given)."""
        headers = {**(auth or self._headers()), "Content-Type": "application/json"}
        request = urllib.request.Request(  # nosec B310 - fixed https base URL
            stack_helpers.API_BASE + INSTANCE_PATH.format(instance_id=instance_id),
            data=payload,
            method="PUT",
            headers=headers,
        )
        status, body, _headers = _http(self._open, request)
        return status, body

    def _retry_put(self, instance_id: str, payload: bytes) -> tuple[int, bytes]:
        """Repeat the PUT after a 401; a failed token fetch sent no second PUT.

        Any failure of the refresh (API refusal, transport error, timeout or a
        broken HTTP exchange) is a definite rejection, not an unknown outcome.
        """
        try:
            auth = self._headers()
        except (stack_helpers.StackError, OSError, http.client.HTTPException) as error:
            raise DefiniteRejection(
                "the Contabo token refresh failed after a 401; no second reinstall "
                f"call was sent ({type(error).__name__})"
            ) from error
        return self._put_once(instance_id, payload, auth)

    def put_instance(
        self, instance_id: str, document: Mapping[str, Any]
    ) -> tuple[int, Any]:
        """Send the reinstall; return the status and the decoded body.

        An unreadable network exchange raises ``OutcomeUnknown``: the server may
        already have started the wipe.
        """
        if not INSTANCE_ID.fullmatch(instance_id):
            raise ReinstallError("the instance id must be numeric")
        payload = json.dumps(document, separators=(",", ":")).encode("utf-8")
        try:
            status, body = self._put_once(instance_id, payload)
            if status == 401:
                self._tokens.reset()
                status, body = self._retry_put(instance_id, payload)
        except OSError as error:
            raise OutcomeUnknown(
                f"the Contabo reinstall call failed: {type(error).__name__}"
            ) from error
        return status, _json_body(body)


# ------------------------------------------------------------------------ ledger


@dataclass(frozen=True)
class Ledger:
    """The reinstall ledger of one stack, with the ETag it was read at."""

    stack: str
    nodes: Mapping[str, Mapping[str, Any]]
    etag: str | None = None

    def generation(self, node: str) -> int:
        """Return the applied generation of a node (0 when never reinstalled)."""
        return int(self.nodes.get(node, {}).get("generation", 0))

    def document(self) -> dict[str, Any]:
        """Return the JSON document of the ledger."""
        return {"schema": 1, "stack": self.stack, "nodes": dict(self.nodes)}

    def with_entry(
        self, node: str, entry: Mapping[str, Any], etag: str | None
    ) -> Ledger:
        """Return the ledger with one node entry replaced."""
        return Ledger(self.stack, {**self.nodes, node: dict(entry)}, etag)


def ledger_key(stack: str) -> str:
    """Return the R2 key of a stack's ledger."""
    return f"{LEDGER_PREFIX}/{stack}.json"


def _entry_problem(node: str, entry: object) -> str | None:
    """Return why a ledger entry is malformed, or None."""
    if not isinstance(entry, Mapping):
        return f"ledger entry {node} is not an object"
    for valid, problem in ENTRY_CHECKS:
        if not valid(entry):
            return f"ledger entry {node} {problem}"
    return None


def _member_generation_valid(value: object) -> bool:
    """Return whether a ``memberGeneration`` is absent, None or an int of 1 or more."""
    if value is None:
        return True
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


# Each check of a ledger entry object, in order, with the problem it reports.
ENTRY_CHECKS: tuple[tuple[Callable[[Mapping[str, Any]], bool], str], ...] = (
    (
        lambda entry: (
            isinstance(entry.get("generation"), int)
            and not isinstance(entry.get("generation"), bool)
        ),
        "has no integer generation",
    ),
    (lambda entry: entry.get("status") in LEDGER_STATUSES, "has an unknown status"),
    (
        lambda entry: entry.get("role") in guard.REINSTALL_ROLES,
        "has an unknown role",
    ),
    (
        lambda entry: all(
            isinstance(entry.get(name), str) for name in ("instanceId", "objectKey")
        ),
        "lacks instanceId or objectKey",
    ),
    (
        lambda entry: _member_generation_valid(entry.get("memberGeneration")),
        "has an invalid memberGeneration",
    ),
    (
        lambda entry: _member_generation_valid(entry.get("rebuildMember")),
        "has an invalid rebuildMember",
    ),
)


def rebuild_member(entry: Mapping[str, Any]) -> int | None:
    """Return the rebuild number the node may have joined, or None.

    ``rebuildMember`` is sticky. The apply writes it on an intent or an
    acceptance made while ``clusterRebuild`` was set, so it names the rebuilt
    cluster the node may belong to. A failure never changes it.
    """
    value = entry.get("rebuildMember")
    return None if value is None else int(value)


def member_generation(entry: Mapping[str, Any]) -> int | None:
    """Return the highest generation that may have joined the cluster, or None.

    ``memberGeneration`` is sticky. An entry written before the field existed
    counts as a member at its own generation when it was accepted or still an
    intent (outcome unknown).
    """
    if "memberGeneration" in entry:
        value = entry["memberGeneration"]
        return None if value is None else int(value)
    if entry["status"] in ("accepted", "intent"):
        return int(entry["generation"])
    return None


def parse_ledger(document: object, stack: str, etag: str | None = None) -> Ledger:
    """Validate a ledger document; ``None`` is the empty ledger."""
    if document is None:
        return Ledger(stack, {}, etag)
    nodes = document.get("nodes") if isinstance(document, Mapping) else None
    if (
        not isinstance(document, Mapping)
        or document.get("schema") != 1
        or document.get("stack") != stack
        or not isinstance(nodes, Mapping)
    ):
        raise ReinstallError("the ledger is not a schema 1 document of this stack")
    for node, entry in nodes.items():
        problem = _entry_problem(str(node), entry)
        if problem is not None:
            raise ReinstallError(problem)
    return Ledger(stack, {str(k): dict(v) for k, v in nodes.items()}, etag)


def read_ledger(r2: R2Client, stack: str) -> Ledger:
    """Read the ledger and its ETag from R2; an absent object is empty."""
    found = r2.get_object(ledger_key(stack))
    if found is None:
        return Ledger(stack, {}, None)
    body, etag = found
    return parse_ledger(_json_body(body), stack, etag)


def canonical_json(document: object) -> str:
    """Return the canonical JSON text of a document."""
    return json.dumps(
        document, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )


def write_entry(
    r2: R2Client, ledger: Ledger, node: str, entry: Mapping[str, Any]
) -> Ledger:
    """Write one node entry conditionally on the ledger ETag; return the new ledger."""
    updated = ledger.with_entry(node, entry, None)
    body = canonical_json(updated.document()).encode("utf-8")
    etag = r2.put_object(
        ledger_key(ledger.stack),
        body,
        if_match=ledger.etag,
        if_none_match=ledger.etag is None,
    )
    if etag is None:
        raise ReinstallError(
            "the ledger write returned no ETag; the ledger is unverified"
        )
    return Ledger(updated.stack, updated.nodes, etag)


def nonce_of(object_key: str) -> str:
    """Return the nonce of a bootstrap object key, or an empty string."""
    match = OBJECT_KEY.fullmatch(object_key)
    return match.group("nonce") if match else ""


def done_key(object_key: str) -> str:
    """Return the done-report key that belongs to a bootstrap object key."""
    report = object_key.removesuffix(".json") + ".done.json"
    return report.replace(f"{BOOTSTRAP_OBJECT_PREFIX}/", f"{BOOTSTRAP_PREFIX}/", 1)


def fetch_done_reports(r2: R2Client, ledger: Ledger) -> dict[str, Any]:
    """Read the done report of every accepted node (None when absent)."""
    reports: dict[str, Any] = {}
    for node, entry in sorted(ledger.nodes.items()):
        if entry["status"] != "accepted" or not nonce_of(entry["objectKey"]):
            continue
        found = r2.get_object(done_key(entry["objectKey"]))
        reports[node] = None if found is None else _json_body(found[0])
    return reports


# -------------------------------------------------------------------- verification


def _versions_agree(report: Mapping[str, Any], version: str) -> bool:
    """Return True when the report and every kubelet show the ledger version."""
    kubelets = report.get("kubeletVersions")
    return (
        report.get("k3sVersion") == version
        and isinstance(kubelets, Mapping)
        and bool(kubelets)
        and all(value == version for value in kubelets.values())
    )


def _applications_healthy(report: Mapping[str, Any]) -> bool:
    """Return True when root and argocd are Synced and Healthy."""
    applications = report.get("applications")
    if not isinstance(applications, Mapping):
        return False
    return all(
        isinstance(applications.get(name), Mapping)
        and applications[name].get("sync") == "Synced"
        and applications[name].get("health") == "Healthy"
        for name in REPORT_APPLICATIONS
    )


def _report_identity(
    stack: str,
    node: str,
    entry: Mapping[str, Any],
    report: Mapping[str, Any],
    fingerprint: str | None,
) -> bool:
    """Return True when the done report names this stack, node, nonce and seal."""
    nonce = nonce_of(entry["objectKey"])
    return (
        report.get("schema") == 1
        and report.get("stack") == stack
        and report.get("node") == node
        and report.get("generation") == entry["generation"]
        and bool(nonce)
        and report.get("nonce") == nonce
        and report.get("result") == "ok"
        and fingerprint is not None
        and report.get("sealingFingerprint") == fingerprint
    )


def is_verified(
    stack: str,
    node: str,
    entry: Mapping[str, Any] | None,
    report: object,
    fingerprint: str | None,
) -> bool:
    """Return True when the ledger and a matching ``ok`` done report agree."""
    if (
        entry is None
        or entry["status"] != "accepted"
        or not isinstance(report, Mapping)
    ):
        return False
    identity = _report_identity(stack, node, entry, report, fingerprint)
    if not identity or not _versions_agree(report, str(entry.get("k3sVersion"))):
        return False
    return entry["role"] != "init" or _applications_healthy(report)


# --------------------------------------------------------------------------- plan


@dataclass(frozen=True)
class PlanInputs:
    """Everything the plan derives its decisions from; no secret value."""

    root: Path
    configs: Mapping[str, guard.StackConfig]
    stack: str
    preview: object
    instances: object
    ledger: Ledger
    done_reports: Mapping[str, Any]
    images: Sequence[Mapping[str, Any]]
    destructive_ack: bool


Finding = tuple[str, str, str]


def load_network_module() -> Any | None:
    """Return the optional S1.3 network seam module, or None while it is absent."""
    if importlib.util.find_spec(SEAM_MODULE) is None:
        return None
    return importlib.import_module(SEAM_MODULE)


def _live_ips(instances: object) -> dict[str, str]:
    """Return ``{instanceId: public IPv4}`` from the discover summary."""
    return {
        str(item.get("instanceId")): str(item["ipv4"])
        for item in stack_helpers._live_instances(instances)
        if item.get("ipv4")
    }


def _node_ip(node: guard.StackNode, ips: Mapping[str, str]) -> str | None:
    """Return the live public IPv4 of a node resolved by its import id."""
    return ips.get(str(node.import_id)) if node.imports else None


def _node_cidrs(inputs: PlanInputs) -> list[str]:
    """Return the sorted live public IPv4 /32 of the nodes of both stacks."""
    ips = _live_ips(inputs.instances)
    found = {
        ip
        for config in inputs.configs.values()
        for node in config.nodes
        if (ip := _node_ip(node, ips)) is not None
    }
    return [f"{ip}/32" for ip in sorted(found, key=ipaddress.IPv4Address)]


def _recorded_rebuild(inputs: PlanInputs) -> int:
    """Return the highest ``rebuildMember`` of the ledger, or 0."""
    return max(
        (rebuild_member(entry) or 0 for entry in inputs.ledger.nodes.values()),
        default=0,
    )


def _rebuild(inputs: PlanInputs) -> int | None:
    """Return the rebuild in force: ``clusterRebuild``, else the ledger's, or None.

    Only ``main`` can set ``clusterRebuild`` (the stack file parser refuses it
    elsewhere). Once a rebuild is recorded in the ledger it stays in force
    after the key is removed, so removing the key never makes the nodes of a
    replaced cluster count as verified again.
    """
    flag = inputs.configs[inputs.stack].cluster_rebuild
    return flag if flag is not None else _recorded_rebuild(inputs) or None


def _in_rebuild(inputs: PlanInputs, entry: Mapping[str, Any]) -> bool:
    """Return True without a rebuild in force, else when the entry joined it."""
    rebuild = _rebuild(inputs)
    return rebuild is None or rebuild_member(entry) == rebuild


def _verified_nodes(inputs: PlanInputs) -> set[str]:
    """Return the nodes of the stack the ledger and done reports verify.

    While ``clusterRebuild`` N is set, only an entry the apply wrote under N
    (``rebuildMember`` N) can be verified; any other verification belongs to a
    cluster the rebuild replaces.
    """
    config = inputs.configs[inputs.stack]
    return {
        name
        for name, entry in inputs.ledger.nodes.items()
        if _in_rebuild(inputs, entry)
        and is_verified(
            inputs.stack,
            name,
            entry,
            inputs.done_reports.get(name),
            config.sealing_key_fingerprint,
        )
    }


def _pending(inputs: PlanInputs) -> list[guard.StackNode]:
    """Return the nodes whose configured generation is not the applied one."""
    return [
        node
        for node in inputs.configs[inputs.stack].nodes
        if node.reinstall_generation is not None
        and node.reinstall_generation != inputs.ledger.generation(node.name)
    ]


def _generation_findings(
    inputs: PlanInputs, pending: Sequence[guard.StackNode]
) -> list[Finding]:
    """RI001: only the next generation may be configured."""
    return [
        (
            "RI001",
            node.name,
            f"reinstall generation {node.reinstall_generation} is not the ledger "
            f"generation {inputs.ledger.generation(node.name)} plus one",
        )
        for node in pending
        if node.reinstall_generation != inputs.ledger.generation(node.name) + 1
    ]


def _role_findings(
    inputs: PlanInputs, pending: Sequence[guard.StackNode], verified: set[str]
) -> list[Finding]:
    """RI002 to RI005 and RI016: how many nodes, which roles, which peers."""
    findings: list[Finding] = []
    if inputs.stack == "rehearsal":
        findings.extend(
            ("RI003", node.name, "the rehearsal node always reinstalls with role init")
            for node in pending
            if node.reinstall_role == "join"
        )
        return findings
    if len(pending) > 1:
        findings.append(
            (
                "RI002",
                "",
                "main reinstalls at most one node per apply; pending: "
                + ", ".join(sorted(node.name for node in pending)),
            )
        )
    for node in pending:
        findings.extend(_main_role_findings(inputs, node, pending, verified))
    return findings


def _main_role_findings(
    inputs: PlanInputs,
    node: guard.StackNode,
    pending: Sequence[guard.StackNode],
    verified: set[str],
) -> list[Finding]:
    """RI004, RI005 and RI016 for one pending node of ``main``."""
    peers = sorted(verified - {node.name})
    if node.reinstall_role == "join":
        return _join_findings(inputs, node, peers)
    others_init = [
        name
        for name, entry in inputs.ledger.nodes.items()
        if name != node.name
        and entry["role"] == "init"
        and entry["status"] in ("intent", "accepted")
        and _in_rebuild(inputs, entry)
    ]
    if verified or others_init or len(pending) > 1:
        return [
            (
                "RI004",
                node.name,
                "main role init is allowed only while no node is verified, no other "
                "node is an init intent or accepted, and no other node is pending",
            )
        ]
    return []


def _rebuilt_away(inputs: PlanInputs, previous: Mapping[str, Any]) -> bool:
    """Return True when the node's membership belongs to a replaced cluster.

    With ``clusterRebuild`` N, a node whose entry never reached ``intent`` or
    ``accepted`` under N was never a member of the rebuilt cluster. It joins a
    peer verified under N (RI005), so that cluster holds no node object and no
    etcd member of it; there is nothing to remove.
    """
    rebuild = _rebuild(inputs)
    return rebuild is not None and rebuild_member(previous) != rebuild


def _former_member_findings(inputs: PlanInputs, node: guard.StackNode) -> list[Finding]:
    """RI017: a former member rejoins only after its node was removed."""
    previous = inputs.ledger.nodes.get(node.name)
    if (
        previous is None
        or member_generation(previous) is None
        or node.previous_member_removed == node.reinstall_generation
        or _rebuilt_away(inputs, previous)
    ):
        return []
    return [
        (
            "RI017",
            node.name,
            "the node was a cluster member; run kubectl delete node from a healthy "
            "server, then set reinstall.previousMemberRemoved to the reinstall "
            "generation",
        )
    ]


def _join_findings(
    inputs: PlanInputs, node: guard.StackNode, peers: Sequence[str]
) -> list[Finding]:
    """RI005 (no verified peer) and RI016 (pin differs from a peer's version)."""
    if not peers:
        return [("RI005", node.name, "role join needs a verified peer in the ledger")]
    pin = _k3s_version(inputs.root)
    member = _former_member_findings(inputs, node)
    return member + [
        (
            "RI016",
            node.name,
            f"the k3s pin {pin} differs from {version} of verified peer {peer}",
        )
        for peer in peers
        if (version := _report_version(inputs, peer)) != pin
    ]


def _rebuild_findings(
    inputs: PlanInputs, pending: Sequence[guard.StackNode]
) -> list[Finding]:
    """RI021: the rebuild of main stays one-shot while a rebuild is in force.

    ``clusterRebuild`` must not be below a rebuild the ledger already records,
    so an old number cannot void newer verifications. An init is refused once
    another node reached ``intent`` or ``accepted`` under the same number: that
    node may belong to the rebuilt cluster, so only a reviewed higher
    ``clusterRebuild`` may start another rebuild. The init node's own entry
    does not count, so a failed rebuild init can retry.
    """
    flag = inputs.configs[inputs.stack].cluster_rebuild
    recorded = _recorded_rebuild(inputs)
    findings: list[Finding] = []
    if flag is not None and recorded > flag:
        findings.append(
            (
                "RI021",
                "",
                f"clusterRebuild {flag} is below rebuild {recorded} in the ledger",
            )
        )
    rebuild = _rebuild(inputs)
    if rebuild is None:
        return findings
    return findings + _rebuild_init_findings(inputs, pending, rebuild)


def _rebuild_init_findings(
    inputs: PlanInputs, pending: Sequence[guard.StackNode], rebuild: int
) -> list[Finding]:
    """RI021: refuse an init once another node joined rebuild ``rebuild``."""
    members = sorted(
        name
        for name, entry in inputs.ledger.nodes.items()
        if rebuild_member(entry) == rebuild
    )
    findings: list[Finding] = []
    for node in pending:
        others = [name for name in members if name != node.name]
        if node.reinstall_role == "init" and others:
            findings.append(
                (
                    "RI021",
                    node.name,
                    f"{', '.join(others)} already joined rebuild {rebuild}; "
                    "another init needs a reviewed higher clusterRebuild",
                )
            )
    return findings


def _report_version(inputs: PlanInputs, peer: str) -> str:
    """Return the k3s version of a verified peer's done report."""
    return str(inputs.done_reports[peer]["k3sVersion"])


def _k3s_version(root: Path) -> str | None:
    """Return the pinned k3s version, or None when the pin cannot be loaded."""
    try:
        return str(cloud_init.load_pins(root)[0].version)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _identity_findings(
    inputs: PlanInputs, pending: Sequence[guard.StackNode]
) -> list[Finding]:
    """RI006: the wiped id is the imported, tracked, ledger-known and unique one."""
    tracked = stack_helpers._state_tracked_by_name(inputs.preview)
    live = {
        str(item.get("instanceId"))
        for item in stack_helpers._live_instances(inputs.instances)
    }
    findings: list[Finding] = []
    for node in pending:
        problem = _identity_problem(inputs, node, tracked, live)
        if problem is not None:
            findings.append(("RI006", node.name, problem))
    return findings


def _identity_problem(
    inputs: PlanInputs,
    node: guard.StackNode,
    tracked: Mapping[str, str],
    live: set[str],
) -> str | None:
    """Return why a pending node's instance id cannot be trusted, or None."""
    if not node.imports:
        return "the node has no numeric importId"
    instance_id = str(node.import_id)
    if instance_id not in live:
        return "the instance is not in the live discover output"
    if tracked.get(node.name) != instance_id:
        return "Pulumi state does not track this instance id for the node"
    previous = inputs.ledger.nodes.get(node.name)
    if previous is not None and previous["instanceId"] != instance_id:
        return "the ledger recorded another instance id for the node"
    owners = _other_owners(inputs, node, instance_id)
    if owners:
        return f"another node ({', '.join(owners)}) uses the same instance id"
    return None


def _other_owners(
    inputs: PlanInputs, node: guard.StackNode, instance_id: str
) -> list[str]:
    """Return the other stack nodes that import the same instance id."""
    return [
        f"{config.stack}/{other.name}"
        for config in inputs.configs.values()
        for other in config.nodes
        if other.imports
        and other.import_id == instance_id
        and (config.stack, other.name) != (inputs.stack, node.name)
    ]


def _image_findings(inputs: PlanInputs) -> tuple[str | None, list[Finding]]:
    """RI007: the configured image name resolves to exactly one image."""
    name = inputs.configs[inputs.stack].image
    matches = [
        str(item["imageId"])
        for item in inputs.images
        if name is not None and item.get("name") == name and item.get("imageId")
    ]
    if len(set(matches)) == 1:
        return matches[0], []
    return None, [
        (
            "RI007",
            "",
            f"image {name!r} resolves to {len(set(matches))} standard images; "
            "exactly one is required",
        )
    ]


def _cidr_findings(inputs: PlanInputs, cidrs: Sequence[str]) -> list[Finding]:
    """RI012: committed ``cluster.nodeCidrs`` equal the live public /32 set."""
    try:
        document = yaml.safe_load((inputs.root / TENANCY_VALUES).read_text("utf-8"))
        committed = document["cluster"]["nodeCidrs"]
    except (OSError, yaml.YAMLError, KeyError, TypeError):
        committed = None
    if isinstance(committed, list) and sorted(map(str, committed)) == sorted(cidrs):
        return []
    return [
        (
            "RI012",
            "",
            "platform/tenancy/values.yaml cluster.nodeCidrs differs from the live "
            f"public IPv4 /32 set of both stacks ({len(cidrs)} nodes)",
        )
    ]


def _config_findings(inputs: PlanInputs) -> list[Finding]:
    """RI008 (config part), RI009, RI010 and RI014: static readiness of the stack."""
    config = inputs.configs[inputs.stack]
    findings: list[Finding] = []
    if config.etcd_s3_bucket is None or guard.is_placeholder(config.etcd_s3_bucket):
        findings.append(("RI008", "", "missing config etcdS3Bucket"))
    if load_network_module() is None:
        findings.append(("RI009", "", "network-seam-missing"))
    fingerprint = config.sealing_key_fingerprint
    if fingerprint is None or guard.is_placeholder(fingerprint):
        findings.append(("RI010", "", "sealingCertSha256 is not set"))
    ips = _live_ips(inputs.instances)
    for node in config.nodes:
        findings.extend(_peer_findings(node, ips))
    return findings


def _peer_findings(node: guard.StackNode, ips: Mapping[str, str]) -> list[Finding]:
    """RI014: every node of the stack is a peer and needs address, key and IPv4."""
    key = node.wireguard_public_key
    missing = [
        label
        for label, bad in (
            ("wireguardIp", node.wireguard_ip is None),
            ("wireguardPublicKey", key is None or guard.is_placeholder(key)),
            ("live public IPv4", _node_ip(node, ips) is None),
        )
        if bad
    ]
    if not missing:
        return []
    return [("RI014", node.name, "peer lacks " + ", ".join(missing))]


def _ledger_findings(inputs: PlanInputs) -> list[Finding]:
    """RI015: intent or failed at the configured generation moves only by a bump."""
    return [
        (
            "RI015",
            node.name,
            f"ledger status {inputs.ledger.nodes[node.name]['status']} at generation "
            f"{node.reinstall_generation}; only a reviewed bump to generation "
            f"{int(node.reinstall_generation or 0) + 1} moves on",
        )
        for node in inputs.configs[inputs.stack].nodes
        if node.name in inputs.ledger.nodes
        and node.reinstall_generation == inputs.ledger.generation(node.name)
        and inputs.ledger.nodes[node.name]["status"] != "accepted"
    ]


def _id_list(value: object) -> tuple[str, ...]:
    """Return the sorted instance ids of a value.

    ``None`` and an empty value have no id. Any other value that is not a list,
    such as Pulumi's unknown-value string, is one unknown id, so an unknown
    attachment fails closed and counts as a change.
    """
    if value is None or value in ("", [], ()):
        return ()
    if not isinstance(value, list):
        return (UNKNOWN_IDS,)
    return tuple(sorted(str(item) for item in value))


def _step_ids(state: object) -> list[tuple[str, ...]]:
    """Return the non-empty instance id lists of a state, inputs and outputs."""
    found: list[tuple[str, ...]] = []
    if isinstance(state, Mapping):
        for section in ("inputs", "outputs"):
            values = state.get(section)
            for key in guard.INSTANCE_IDS_KEYS:
                ids = _id_list(values.get(key)) if isinstance(values, Mapping) else ()
                if ids:
                    found.append(ids)
    return found


def _attaches(step: Mapping[str, Any]) -> bool:
    """Return True when a Firewall step sets instance ids its old state lacks."""
    new = _step_ids({"inputs": guard.step_state(step).get("inputs")})
    old = _step_ids(step.get("oldState"))
    return bool(new) and (not old or any(ids != new[0] for ids in new[1:] + old))


def attach_change(preview: object) -> bool:
    """Return True when the preview attaches or re-targets the cluster firewall.

    A ``create`` or ``update`` step of a ``Firewall`` counts when its new
    ``instanceIds`` are not empty and differ from the old ones. A ``same`` step
    never counts, even when its old state lacks the ids. An absent or empty
    old value counts as different. A detach (empty new ids) does not count.
    """
    return any(
        guard.protected_kind(step) == "Firewall"
        and step.get("op") in ATTACH_OPS
        and _attaches(step)
        for step in guard.preview_steps(preview)
    )


def _attach_findings(inputs: PlanInputs, pending: Sequence[object]) -> list[Finding]:
    """RI018 and RI019: attach only alone and only after every node is verified."""
    if not attach_change(inputs.preview):
        return []
    findings: list[Finding] = []
    if pending:
        findings.append(
            (
                "RI018",
                "",
                "the preview attaches the firewall in the same apply as a "
                "pending reinstall; attach in its own apply",
            )
        )
    verified = _verified_nodes(inputs)
    findings += [
        (
            "RI019",
            node.name,
            "the preview attaches the firewall but this node is not verified "
            "(ledger accepted plus an ok done report)",
        )
        for node in inputs.configs[inputs.stack].nodes
        if node.name not in verified
    ]
    return findings


def _entry_for(
    inputs: PlanInputs,
    node: guard.StackNode,
    image_id: str | None,
    verified: set[str],
) -> dict[str, Any]:
    """Return the plan entry of one pending node."""
    config = inputs.configs[inputs.stack]
    peers = {
        peer.name: peer.wireguard_ip
        for peer in config.nodes
        if peer.name in verified and peer.name != node.name
    }
    join_server = peers[min(peers)] if node.reinstall_role == "join" and peers else None
    ips = _live_ips(inputs.instances)
    entry: dict[str, Any] = {
        "node": node.name,
        "instanceId": str(node.import_id) if node.imports else None,
        "generation": node.reinstall_generation,
        "role": node.reinstall_role,
        "joinServer": join_server,
        "imageId": image_id,
        "k3sVersion": _k3s_version(inputs.root),
        "publicIpv4": _node_ip(node, ips),
    }
    # Recorded as ``rebuildMember`` by an intent or acceptance; it names the
    # rebuilt cluster the node may join, with or without ``clusterRebuild``.
    rebuild = _rebuild(inputs)
    if rebuild is not None:
        entry["rebuild"] = rebuild
    return entry


def build_plan(inputs: PlanInputs) -> dict[str, Any]:
    """Return the deterministic reinstall plan; it holds no secret value."""
    pending = _pending(inputs)
    findings: list[Finding] = _ledger_findings(inputs)
    entries: list[dict[str, Any]] = []
    findings += _attach_findings(inputs, pending)
    cidrs = _node_cidrs(inputs)
    verified = _verified_nodes(inputs)
    if pending:
        image_id, image_findings = _image_findings(inputs)
        findings += _generation_findings(inputs, pending)
        findings += _role_findings(inputs, pending, verified)
        findings += _rebuild_findings(inputs, pending)
        findings += _identity_findings(inputs, pending)
        findings += image_findings
        findings += _config_findings(inputs)
        findings += _cidr_findings(inputs, cidrs)
        findings += [
            ("RI013", "", text) for text in cloud_init.check_k3s_pin(inputs.root)
        ]
        if not inputs.destructive_ack:
            findings.append(("RI011", "", f"the label {ACK_LABEL} is absent"))
        entries = [_entry_for(inputs, node, image_id, verified) for node in pending]
    return {
        "schema": PLAN_SCHEMA,
        "stack": inputs.stack,
        "pending": sorted(entries, key=lambda entry: entry["node"]),
        "findings": [
            {"code": code, "node": node, "message": message}
            for code, node, message in sorted(set(findings))
        ],
        "nodeCidrs": cidrs,
        # Shown in the preview comment. A change of this set between the reviewed
        # preview and the apply changes the plan hash and refuses the apply.
        "verified": sorted(verified),
        # Nodes the ledger records with role join. A join node never reports
        # Argo CD applications, so the comment shows them as n/a. The role
        # comes from the reviewed ledger, never from a node-written report.
        "joinNodes": sorted(
            name
            for name, entry in inputs.ledger.nodes.items()
            if entry["role"] == "join"
        ),
    }


def plan_sha256(plan: object) -> str:
    """Return the SHA-256 of the canonical JSON of a plan."""
    return hashlib.sha256(canonical_json(plan).encode("utf-8")).hexdigest()


def blocking(plan: Mapping[str, Any]) -> bool:
    """Return True when a finding must refuse the ``up``.

    An RI018 or RI019 finding always blocks. Any other finding blocks only
    while a node is pending.
    """
    findings = plan["findings"]
    if any(item["code"] in ATTACH_CODES for item in findings):
        return True
    return bool(plan["pending"]) and bool(findings)


# ----------------------------------------------------------------- apply: inputs


def wg_env_name(node: str) -> str:
    """Return the environment variable of a node's WireGuard private key."""
    return WG_ENV_PREFIX + node.upper().replace("-", "_")


def required_env(role: str, node: str) -> list[str]:
    """Return the bootstrap input variables a node of a role needs."""
    names = [*COMMON_ENV, wg_env_name(node)]
    return [*names, *INIT_ENV] if role == "init" else names


def missing_env(environ: Mapping[str, str], names: Iterable[str]) -> list[str]:
    """Return the names (never values) of unset or empty variables."""
    return sorted(name for name in names if not environ.get(name))


def _first_certificate_der(pem: str) -> bytes | None:
    """Return the DER of the first PEM certificate block of a text, or None."""
    match = CERT_RE.search(pem)
    if match is None:
        return None
    try:
        return base64.b64decode("".join(match.group(1).split()), validate=True)
    except ValueError:
        return None


def sealing_fingerprint(pem: str) -> str | None:
    """Return the SHA-256 (hex) of the first certificate's DER, or None.

    The first block is taken like the node's first boot does, so leading
    whitespace or a bundle yields the same fingerprint on both sides.
    """
    der = _first_certificate_der(pem)
    return None if der is None else hashlib.sha256(der).hexdigest()


def seam_env(node: str, environ: Mapping[str, str]) -> dict[str, str]:
    """Return only the variable the seam needs: this node's WireGuard key."""
    name = wg_env_name(node)
    return {name: environ[name]} if environ.get(name) else {}


def foreign_key_names(inputs: PlanInputs, environ: Mapping[str, str]) -> list[str]:
    """Return set WireGuard key variables of nodes outside the current stack."""
    own = {wg_env_name(n.name) for n in inputs.configs[inputs.stack].nodes}
    return sorted(
        name
        for name, value in environ.items()
        if name.startswith(WG_ENV_PREFIX) and value and name not in own
    )


def seam_output(
    inputs: PlanInputs, node: guard.StackNode, environ: Mapping[str, str]
) -> tuple[dict[str, Any] | None, list[Finding]]:
    """Call the S1.3 seam for a node; return its output or an RI009 finding."""
    module = load_network_module()
    if module is None:
        return None, [("RI009", node.name, "network-seam-missing")]
    config = inputs.configs[inputs.stack]
    ips = _live_ips(inputs.instances)
    peers = {
        peer.name: {
            "publicIpv4": _node_ip(peer, ips),
            "wireguardIp": peer.wireguard_ip,
            "publicKey": peer.wireguard_public_key,
        }
        for peer in config.nodes
    }
    try:
        output = module.node_network(
            inputs.stack, node.name, seam_env(node.name, environ), peers
        )
    except Exception as error:  # noqa: BLE001 - the seam is foreign code
        return None, [
            ("RI009", node.name, f"the network seam failed: {type(error).__name__}")
        ]
    if not isinstance(output, dict) or not all(key in output for key in SEAM_KEYS):
        return None, [
            ("RI009", node.name, "the network seam returned an unusable result")
        ]
    return output, []


def zero_trust_enabled(root: Path, stack: str) -> bool:
    """Return whether the committed stack file enables Zero Trust (default off)."""
    path = stack_helpers.stack_config_path(root, stack)
    document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    settings = (document.get("config") or {}).get(ZERO_TRUST_KEY) or {}
    return settings.get("enabled") is True


def _cloudflare_get(opener: Opener, url: str, api_token: str) -> tuple[int, Any]:
    """GET one Cloudflare API URL; return the status and the decoded JSON body.

    A transport failure raises with its class name only. No response body is
    ever returned in an error message: a token response holds the secret.
    """
    request = urllib.request.Request(  # nosec B310 - fixed https base URL
        url,
        method="GET",
        headers={"Authorization": f"Bearer {api_token}", "Accept": "application/json"},
    )
    try:
        status, body, _headers = _http(opener, request)
    except OSError as error:
        raise ReinstallError(
            f"the Cloudflare request failed: {type(error).__name__}"
        ) from None
    return status, _json_body(body)


def _payload_result(payload: Any) -> Any:
    """Return the ``result`` member of a Cloudflare JSON envelope, or None."""
    return payload.get("result") if isinstance(payload, dict) else None


def _lookup_tunnel_id(opener: Opener, base: str, api_token: str, name: str) -> str:
    """Return the id of the one live tunnel named ``name``."""
    query = urllib.parse.urlencode({"name": name, "is_deleted": "false"})
    status, payload = _cloudflare_get(opener, f"{base}/cfd_tunnel?{query}", api_token)
    result = _payload_result(payload)
    if status != 200 or not isinstance(result, list):
        raise ReinstallError(f"tunnel {name} lookup failed: HTTP {status}")
    if len(result) != 1:
        raise ReinstallError(f"tunnel {name} lookup found {len(result)} tunnels")
    tunnel_id = result[0].get("id") if isinstance(result[0], dict) else None
    if not isinstance(tunnel_id, str) or not TUNNEL_ID.fullmatch(tunnel_id):
        raise ReinstallError(f"tunnel {name} lookup returned no usable id")
    return tunnel_id


def fetch_tunnel_token(
    opener: Opener, account_id: str, api_token: str, name: str
) -> str:
    """Return the connector token of the one live tunnel named ``name``."""
    base = f"{CLOUDFLARE_API}/accounts/{urllib.parse.quote(account_id, safe='')}"
    tunnel_id = _lookup_tunnel_id(opener, base, api_token, name)
    status, payload = _cloudflare_get(
        opener, f"{base}/cfd_tunnel/{tunnel_id}/token", api_token
    )
    token = _payload_result(payload)
    if status != 200 or not (isinstance(token, str) and TUNNEL_TOKEN.fullmatch(token)):
        raise ReinstallError(f"tunnel {name} token fetch failed: HTTP {status}")
    return token


def tunnel_tokens(tunnels: Mapping[str, Mapping[str, str | None]]) -> tuple[str, ...]:
    """Return every fetched tunnel token held in a tunnels mapping."""
    return tuple(
        token for section in tunnels.values() for token in section.values() if token
    )


def tunnel_findings(
    ctx: ApplyContext, inputs: PlanInputs, entry: Mapping[str, Any]
) -> list[Finding]:
    """RI020: fetch the node's tunnel tokens when Zero Trust is enabled.

    Missing credentials are RI008 (names only). A fetched token is masked at
    once and stored in ``ctx.tunnels``; nothing is written to R2 or Contabo.
    """
    node = str(entry["node"])
    if not zero_trust_enabled(inputs.root, inputs.stack):
        return []
    api_token = ctx.environ.get(CLOUDFLARE_ENV, "")
    if not api_token:
        return [("RI008", node, f"missing variables: {CLOUDFLARE_ENV}")]
    account = ctx.environ["R2_ACCOUNT_ID"]
    section: dict[str, str | None] = {"hostToken": None, "ingressToken": None}
    wanted = {"hostToken": f"{inputs.stack}-host-{node}"}
    if entry["role"] == "init":
        wanted["ingressToken"] = f"{inputs.stack}-ingress"
    try:
        for key, name in wanted.items():
            section[key] = fetch_tunnel_token(ctx.opener, account, api_token, name)
            ctx.out(f"::add-mask::{section[key]}")
    except ReinstallError as error:
        # Tokens fetched before the failure stay hidden for later output.
        ctx.tunnels[node] = section
        return [("RI020", node, str(error))]
    ctx.tunnels[node] = section
    return []


def apply_env_findings(
    inputs: PlanInputs,
    entry: Mapping[str, Any],
    environ: Mapping[str, str],
) -> tuple[dict[str, Any] | None, list[Finding]]:
    """RI008, RI009, RI010 and RI014 checks that need the job environment."""
    node = next(
        n for n in inputs.configs[inputs.stack].nodes if n.name == entry["node"]
    )
    findings: list[Finding] = []
    names = missing_env(environ, required_env(str(entry["role"]), node.name))
    if names:
        findings.append(("RI008", node.name, "missing variables: " + ", ".join(names)))
    foreign = foreign_key_names(inputs, environ)
    if foreign:
        findings.append(
            ("RI008", node.name, "unexpected variables: " + ", ".join(foreign))
        )
    network, seam = seam_output(inputs, node, environ)
    findings += seam
    if entry["role"] == "init":
        message = sealing_problem(
            environ.get("K3S_SEALING_CERT_PEM", ""),
            environ.get("K3S_SEALING_KEY_PEM", ""),
            inputs.configs[inputs.stack].sealing_key_fingerprint,
        )
        if message:
            findings.append(("RI010", node.name, message))
    return network, findings


def _public_key_der(public_key: Any) -> bytes:
    """Return the SubjectPublicKeyInfo DER bytes of a public key."""
    return public_key.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )


def sealing_key_matches(cert_pem: str, key_pem: str) -> bool:
    """Return whether the private key belongs to the certificate; never raises."""
    try:
        der = _first_certificate_der(cert_pem)
        if der is None:
            return False
        cert = x509.load_der_x509_certificate(der)
        key = serialization.load_pem_private_key(key_pem.encode("utf-8"), None)
        return hmac.compare_digest(
            _public_key_der(cert.public_key()), _public_key_der(key.public_key())
        )
    except (ValueError, TypeError, UnsupportedAlgorithm):
        return False


def sealing_problem(cert: str, key: str, expected: str | None) -> str | None:
    """Return the RI010 message for the sealing pair, or None; no values printed."""
    if not cert:
        return None
    if sealing_fingerprint(cert) != expected:
        return "the sealing certificate does not match the fingerprint"
    if key and not sealing_key_matches(cert, key):
        return "the sealing key does not match the sealing certificate"
    return None


def bootstrap_object(
    entry: Mapping[str, Any],
    stack: str,
    network: Mapping[str, Any],
    environ: Mapping[str, str],
    cloudflared: Mapping[str, str | None] | None = None,
) -> dict[str, Any]:
    """Return the bootstrap object document (the only holder of secret values)."""
    init = entry["role"] == "init"
    return {
        "schema": 1,
        "stack": stack,
        "node": entry["node"],
        "generation": entry["generation"],
        "role": entry["role"],
        "k3s": {
            "token": environ["K3S_CLUSTER_TOKEN"],
            "etcdS3AccessKeyId": environ["K3S_ETCD_S3_ACCESS_KEY_ID"],
            "etcdS3SecretAccessKey": environ["K3S_ETCD_S3_SECRET_ACCESS_KEY"],
        },
        "sealing": (
            {
                "cert": environ["K3S_SEALING_CERT_PEM"],
                "key": environ["K3S_SEALING_KEY_PEM"],
            }
            if init
            else None
        ),
        "argocdGithubApp": (
            {
                "appId": environ["ARGOCD_GITHUB_APP_ID"],
                "installationId": environ["ARGOCD_GITHUB_APP_INSTALLATION_ID"],
                "privateKey": environ["ARGOCD_GITHUB_APP_PRIVATE_KEY"],
            }
            if init
            else None
        ),
        "network": dict(network),
        "cloudflared": None if cloudflared is None else dict(cloudflared),
    }


def secret_values(environ: Mapping[str, str], names: Iterable[str]) -> tuple[str, ...]:
    """Return the values of the named variables that are set."""
    return tuple(environ[name] for name in names if environ.get(name))


# ---------------------------------------------------------------- apply: execution


@dataclass(frozen=True)
class ApplyContext:
    """Clients and process inputs shared by the apply steps."""

    r2: R2Client
    contabo: ContaboReinstallClient
    environ: Mapping[str, str]
    clock: Clock
    hidden: tuple[str, ...]
    out: Callable[[str], None]
    repo_revision: str
    opener: Opener = field(default_factory=default_opener)
    tunnels: dict[str, dict[str, str | None]] = field(default_factory=dict)

    def secrets_now(self) -> tuple[str, ...]:
        """Return the startup secrets plus every tunnel token fetched so far."""
        return (*self.hidden, *tunnel_tokens(self.tunnels))


def _entry_record(
    entry: Mapping[str, Any],
    status: str,
    object_key: str,
    clock: Clock,
    previous: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the ledger record of a pending node in one status.

    ``memberGeneration`` is carried forward and raised by an intent or an
    acceptance; a failure never lowers it. ``rebuildMember`` is carried forward
    the same way and set by an intent or an acceptance of a plan entry that
    carries ``rebuild`` (``clusterRebuild`` was set).
    """
    member = None if previous is None else member_generation(previous)
    rebuilt = None if previous is None else rebuild_member(previous)
    if status in ("intent", "accepted"):
        member = max(member or 0, int(entry["generation"]))
        rebuilt = entry.get("rebuild", rebuilt)
    record = {
        "generation": entry["generation"],
        "role": entry["role"],
        "instanceId": entry["instanceId"],
        "imageId": entry["imageId"],
        "k3sVersion": entry["k3sVersion"],
        "status": status,
        "objectKey": object_key,
        "memberGeneration": member,
        "updatedAt": clock().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if rebuilt is not None:
        record["rebuildMember"] = rebuilt
    return record


def _node_spec(
    inputs: PlanInputs, entry: Mapping[str, Any], account_id: str, repo_revision: str
) -> Any:
    """Return the renderer spec of a pending node."""
    config = inputs.configs[inputs.stack]
    node = next(n for n in config.nodes if n.name == entry["node"])
    k3s, helm, kubectl, cloudflared = cloud_init.load_pins(inputs.root)
    return cloud_init.NodeSpec(
        stack=inputs.stack,
        env=ENV_BY_STACK[inputs.stack],
        node=node.name,
        generation=int(entry["generation"]),
        role=str(entry["role"]),
        wireguard_ip=str(node.wireguard_ip),
        join_server=entry["joinServer"],
        k3s=k3s,
        helm=helm,
        kubectl=kubectl,
        cloudflared=cloudflared,
        etcd_s3_endpoint=R2_ETCD_ENDPOINT.format(account=account_id),
        etcd_s3_bucket=str(config.etcd_s3_bucket),
        sealing_fingerprint=str(config.sealing_key_fingerprint),
        repo_url=REPO_URL,
        repo_revision=repo_revision,
        api_audit=config.api_audit,
    )


def _wipe_request(
    inputs: PlanInputs, entry: Mapping[str, Any], user_data: str
) -> dict[str, Any]:
    """Return the body of the one reinstall call."""
    body: dict[str, Any] = {"imageId": entry["imageId"], "userData": user_data}
    ssh_keys = inputs.configs[inputs.stack].ssh_key_secret_ids
    if ssh_keys:
        body["sshKeys"] = list(ssh_keys)
    return body


def _accepted(status: int, payload: Any, instance_id: str) -> bool:
    """Return True for HTTP 200 whose first record names the same instance."""
    data = payload.get("data") if isinstance(payload, Mapping) else None
    first = data[0] if isinstance(data, list) and data else None
    return (
        status == 200
        and isinstance(first, Mapping)
        and str(first.get("instanceId")) == instance_id
    )


def _prepare(
    ctx: ApplyContext,
    inputs: PlanInputs,
    entry: Mapping[str, Any],
    network: Mapping[str, Any],
    repo_revision: str,
) -> tuple[str, bytes, str]:
    """Render and scan the user data; return the object key, bytes and user data.

    Nothing is written here: the presigned URLs are computed locally.
    """
    stack = inputs.stack
    nonce = secrets.token_hex(16)
    key = f"{BOOTSTRAP_OBJECT_PREFIX}/{stack}/{entry['node']}/{nonce}.json"
    document = bootstrap_object(
        entry, stack, network, ctx.environ, ctx.tunnels.get(str(entry["node"]))
    )
    payload = canonical_json(document).encode("utf-8")
    urls = cloud_init.BootstrapUrls(
        get_url=ctx.r2.presign("GET", key, GET_EXPIRY),
        delete_url=ctx.r2.presign("DELETE", key, DELETE_EXPIRY),
        done_url=ctx.r2.presign("PUT", done_key(key), DONE_EXPIRY),
        object_sha256=hashlib.sha256(payload).hexdigest(),
        nonce=nonce,
    )
    account_id = ctx.environ["R2_ACCOUNT_ID"]
    spec = _node_spec(inputs, entry, account_id, repo_revision)
    user_data = cloud_init.render_user_data(spec, urls)
    problems = cloud_init.scan_user_data(user_data, ctx.secrets_now())
    if problems:
        raise ReinstallError(
            f"the user data scan refused {len(problems)} problem(s); nothing written"
        )
    return key, payload, user_data


def _record_outcome(
    ctx: ApplyContext,
    ledger: Ledger,
    entry: Mapping[str, Any],
    key: str,
    status: str,
    previous: Mapping[str, Any] | None,
) -> Ledger:
    """Write the ledger entry of the final status of one attempt.

    ``previous`` is the entry from before this attempt's intent write, so a
    definite rejection (no wipe happened) cannot mark the node a member.
    """
    return write_entry(
        ctx.r2,
        ledger,
        str(entry["node"]),
        _entry_record(entry, status, key, ctx.clock, previous),
    )


def _wipe(
    ctx: ApplyContext,
    inputs: PlanInputs,
    entry: Mapping[str, Any],
    network: Mapping[str, Any],
    ledger: Ledger,
) -> tuple[int, Ledger]:
    """Reinstall one node with the two-phase ledger; return the exit code."""
    node = str(entry["node"])
    key, payload, user_data = _prepare(ctx, inputs, entry, network, ctx.repo_revision)
    # The conditional intent write comes first: a changed ledger aborts before
    # anything is deleted or written. It carries the new object key.
    before = ledger.nodes.get(node)
    try:
        ledger = _record_outcome(ctx, ledger, entry, key, "intent", before)
    except LedgerConflict:
        raise
    except (ReinstallError, stack_helpers.StackError, OSError) as error:
        # Nothing was uploaded or deleted yet, but the write may have landed.
        ctx.out(f"intent write of {node} failed: {type(error).__name__}")
        ctx.out("contabo reinstall failed: intent outcome unknown")
        return EXIT_FAILED, ledger
    try:
        return _run_wipe(
            ctx, inputs, entry, (ledger, before), (key, payload, user_data)
        )
    except (ReinstallError, stack_helpers.StackError, OSError) as error:
        _discard(ctx, key)
        ctx.out(
            f"{type(error).__name__} after the intent write of {node}; the ledger "
            "keeps status intent, so only a reviewed generation bump moves on"
        )
        return EXIT_FAILED, ledger


def _discard(ctx: ApplyContext, key: str) -> None:
    """Delete the bootstrap object of this attempt; never raise."""
    try:
        ctx.r2.delete_object(key)
    except (ReinstallError, OSError):
        ctx.out("the bootstrap object could not be deleted; remove it by hand")


def _run_wipe(
    ctx: ApplyContext,
    inputs: PlanInputs,
    entry: Mapping[str, Any],
    state: tuple[Ledger, Mapping[str, Any] | None],
    material: tuple[str, bytes, str],
) -> tuple[int, Ledger]:
    """Clean up, upload the object and call Contabo once; the intent is written.

    ``state`` is the ledger after the intent write and the node's entry before it.
    """
    ledger, before = state
    key, payload, user_data = material
    node = str(entry["node"])
    prefix = f"{BOOTSTRAP_OBJECT_PREFIX}/{inputs.stack}/{node}/"
    for leftover in ctx.r2.list_keys(prefix):
        if leftover != key:
            ctx.r2.delete_object(leftover)
    ctx.r2.put_object(key, payload)
    instance_id = str(entry["instanceId"])
    ctx.out(
        f"reinstall {node} instance {instance_id} generation "
        f"{entry['generation']} object {key}"
    )
    try:
        status, response = ctx.contabo.put_instance(
            instance_id, _wipe_request(inputs, entry, user_data)
        )
    except OutcomeUnknown as error:
        ctx.out(f"outcome unknown for {node}: {error}; the ledger keeps status intent")
        return EXIT_FAILED, ledger
    except DefiniteRejection as error:
        _discard(ctx, key)
        ledger, _saved = _settle(ctx, ledger, entry, key, "failed", before)
        ctx.out(f"rejected {node}: {error}")
        return EXIT_FAILED, ledger
    if _accepted(status, response, instance_id):
        ledger, saved = _settle(ctx, ledger, entry, key, "accepted", before)
        ctx.out(f"accepted {node} generation {entry['generation']}")
        return (EXIT_OK if saved else EXIT_FAILED), ledger
    if 400 <= status < 500:
        _discard(ctx, key)
        ledger, _saved = _settle(ctx, ledger, entry, key, "failed", before)
        ctx.out(f"rejected {node} with HTTP {status}")
        return EXIT_FAILED, ledger
    ctx.out(f"unconfirmed {node} (HTTP {status}); the ledger keeps status intent")
    return EXIT_FAILED, ledger


def _settle(
    ctx: ApplyContext,
    ledger: Ledger,
    entry: Mapping[str, Any],
    key: str,
    status: str,
    before: Mapping[str, Any] | None,
) -> tuple[Ledger, bool]:
    """Write the final ledger status; a failed write leaves the intent record."""
    try:
        return _record_outcome(ctx, ledger, entry, key, status, before), True
    except (ReinstallError, OSError) as error:
        ctx.out(
            f"the ledger write of status {status} failed ({error}); the ledger keeps "
            "status intent, so only a reviewed generation bump moves on"
        )
        return ledger, False


def _plan_gate(
    ctx: ApplyContext,
    inputs: PlanInputs,
    plan: Mapping[str, Any],
    approved: Mapping[str, Any],
) -> int | None:
    """Return an exit code when the approved plan stops the apply, else None."""
    if approved.get("schema") != PLAN_SCHEMA or approved.get("stack") != inputs.stack:
        ctx.out("refused: the approved plan is not a plan of this stack")
        return EXIT_REFUSED
    if approved["pending"] and not inputs.destructive_ack:
        ctx.out(f"refused: the label {ACK_LABEL} is no longer present")
        return EXIT_REFUSED
    if plan_sha256(plan) != plan_sha256(approved):
        ctx.out("refused: the live plan differs from the approved plan (stale input)")
        return EXIT_REFUSED
    if not approved["pending"]:
        ctx.out("no reinstall pending")
        return EXIT_OK
    if plan["findings"]:
        ctx.out(f"refused: {len(plan['findings'])} plan finding(s); see the plan")
        return EXIT_REFUSED
    return None


def apply_plan(
    ctx: ApplyContext,
    inputs: PlanInputs,
    approved: Mapping[str, Any],
) -> int:
    """Check the approved plan against the live one, then wipe each pending node."""
    if ctx.environ.get(CLOUDFLARE_ENV) and zero_trust_enabled(
        inputs.root, inputs.stack
    ):
        ctx.out(f"::add-mask::{ctx.environ[CLOUDFLARE_ENV]}")
    plan = build_plan(inputs)
    early = _plan_gate(ctx, inputs, plan, approved)
    if early is not None:
        return early
    prepared, findings = _check_environment(ctx, inputs, plan)
    if findings:
        for code, node, message in sorted(findings):
            ctx.out(f"refused {code} {node}: {message}")
        return EXIT_REFUSED
    ledger = inputs.ledger
    code = EXIT_OK
    for entry, network in prepared:
        code, ledger = _wipe(ctx, inputs, entry, network, ledger)
        if code != EXIT_OK:
            break
    return code


def _check_environment(
    ctx: ApplyContext, inputs: PlanInputs, plan: Mapping[str, Any]
) -> tuple[list[tuple[Mapping[str, Any], dict[str, Any]]], list[Finding]]:
    """Run the environment checks of every pending node before any write."""
    prepared: list[tuple[Mapping[str, Any], dict[str, Any]]] = []
    findings: list[Finding] = []
    for entry in plan["pending"]:
        network, found = apply_env_findings(inputs, entry, ctx.environ)
        found += tunnel_findings(ctx, inputs, entry)
        findings += found
        if network is not None and not found:
            prepared.append((entry, network))
    return prepared, findings


# ---------------------------------------------------------------------------- CLI


def _revision(value: str) -> str:
    """Validate a 40-character lowercase hex commit id."""
    if not REVISION.fullmatch(value):
        raise argparse.ArgumentTypeError("must be 40 lowercase hex characters")
    return value


def _build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser."""
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    commands = parser.add_subparsers(dest="command", required=True)
    stacks = sorted(stack_helpers.ENVIRONMENT_STACKS.values())
    fetch = commands.add_parser("fetch", help="read the ledger, reports and images")
    fetch.add_argument("--root", type=Path, default=Path())
    fetch.add_argument("--stack", choices=stacks, required=True)
    fetch.add_argument("--output-dir", type=Path, required=True)
    plan = commands.add_parser("plan", help="write reinstall-plan.json")
    apply = commands.add_parser("apply", help="reinstall the approved pending node")
    for sub in (plan, apply):
        sub.add_argument("--root", type=Path, default=Path())
        sub.add_argument("--stack", choices=stacks, required=True)
        sub.add_argument("--preview", type=Path, required=True)
        sub.add_argument("--destructive-ack", choices=("true", "false"), required=True)
    plan.add_argument("--instances", type=Path, required=True)
    plan.add_argument("--ledger", type=Path)
    plan.add_argument("--done-reports", type=Path)
    plan.add_argument("--images", type=Path)
    plan.add_argument("--output", type=Path, required=True)
    apply.add_argument("--approved-plan", type=Path, required=True)
    apply.add_argument("--repo-revision", type=_revision, required=True)
    return parser


def _r2_from_env(environ: Mapping[str, str], opener: Opener, clock: Clock) -> R2Client:
    """Build the R2 client from the environment; name only missing variables."""
    access, secret = (
        environ.get(first) or environ.get(second) for first, second in R2_ENV
    )
    account = environ.get("R2_ACCOUNT_ID")
    missing = [
        name
        for name, value in (
            (R2_ENV[0][0], access),
            (R2_ENV[1][0], secret),
            ("R2_ACCOUNT_ID", account),
        )
        if not value
    ]
    if missing:
        raise ReinstallError("missing environment variables: " + ", ".join(missing))
    return R2Client(str(account), str(access), str(secret), opener, clock)


def _hidden(environ: Mapping[str, str]) -> tuple[str, ...]:
    """Return every secret value the process holds, for scrubbing output."""
    names = [
        *COMMON_ENV,
        *INIT_ENV,
        *stack_helpers.CREDENTIAL_ENV,
        *(name for pair in R2_ENV for name in pair),
        CLOUDFLARE_ENV,
        *(name for name in environ if name.startswith(WG_ENV_PREFIX)),
    ]
    return secret_values(environ, names)


def scan_secrets(environ: Mapping[str, str]) -> tuple[str, ...]:
    """Return the values the user data scan must not find.

    The R2 access key ids are public identifiers and appear in every presigned
    URL by design (``X-Amz-Credential``); they are scrubbed from output but are
    not scan targets. Every secret value is.
    """
    public = {environ.get(name) for name in R2_ENV[0]}
    return tuple(value for value in _hidden(environ) if value not in public)


def _write_text(path: Path, text: str) -> None:
    """Write a text file, creating its directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _read_optional(path: Path | None) -> Any:
    """Read a JSON file, or None when no path is given."""
    return None if path is None else guard.read_json(path)


def _inputs(
    args: argparse.Namespace,
    configs: Mapping[str, guard.StackConfig],
    ledger: Ledger,
    done_reports: Mapping[str, Any],
    images: Sequence[Mapping[str, Any]],
    instances: object,
) -> PlanInputs:
    """Assemble the plan inputs from parsed arguments and gathered state."""
    return PlanInputs(
        root=args.root,
        configs=configs,
        stack=args.stack,
        preview=guard.read_json(args.preview),
        instances=instances,
        ledger=ledger,
        done_reports=done_reports,
        images=images,
        destructive_ack=args.destructive_ack == "true",
    )


def _run_plan(args: argparse.Namespace, ctx: dict[str, Any]) -> int:
    """Write the plan; exit 1 when ``blocking`` refuses it.

    That is any RI018 or RI019 finding, or a pending node with any finding.
    """
    configs = stack_helpers.load_stack_configs(args.root)
    document = _read_optional(args.ledger)
    reports = _read_optional(args.done_reports) or {}
    images = _read_optional(args.images) or []
    inputs = _inputs(
        args,
        configs,
        parse_ledger(document, args.stack),
        reports,
        images,
        guard.read_json(args.instances),
    )
    plan = build_plan(inputs)
    _write_text(args.output, canonical_json(plan) + "\n")
    print(
        f"plan {plan_sha256(plan)}: {len(plan['pending'])} pending, "
        f"{len(plan['findings'])} finding(s)"
    )
    for finding in plan["findings"]:
        print(f"{finding['code']} {finding['node']}: {finding['message']}")
    return EXIT_FAILED if blocking(plan) else EXIT_OK


def _gather(
    r2: R2Client, contabo: ContaboReinstallClient, config: guard.StackConfig, stack: str
) -> tuple[Ledger, dict[str, Any], list[dict[str, Any]]]:
    """Read the ledger, the done reports and the image list."""
    ledger = read_ledger(r2, stack)
    images = contabo.list_images(config.image) if config.image else []
    return ledger, fetch_done_reports(r2, ledger), images


def _run_fetch(args: argparse.Namespace, ctx: dict[str, Any]) -> int:
    """Write the ledger, the done reports and the image list for ``plan``."""
    configs = stack_helpers.load_stack_configs(args.root)
    environ, opener, clock = ctx["environ"], ctx["opener"], ctx["clock"]
    r2 = _r2_from_env(environ, opener, clock)
    credentials = stack_helpers.credentials_from_env(environ)
    contabo = ContaboReinstallClient(credentials, opener)
    ledger, reports, images = _gather(r2, contabo, configs[args.stack], args.stack)
    out = args.output_dir
    _write_text(out / "ledger.json", canonical_json(ledger.document()) + "\n")
    _write_text(out / "done-reports.json", canonical_json(reports) + "\n")
    slim = [{"imageId": i.get("imageId"), "name": i.get("name")} for i in images]
    _write_text(out / "images.json", canonical_json(slim) + "\n")
    print(
        f"fetched {len(ledger.nodes)} ledger node(s), {len(reports)} report slot(s), "
        f"{len(images)} image(s)"
    )
    return EXIT_OK


def _run_apply(args: argparse.Namespace, ctx: dict[str, Any]) -> int:
    """Recompute the plan from live reads and apply the approved one."""
    environ, opener, clock = ctx["environ"], ctx["opener"], ctx["clock"]
    approved = guard.read_json(args.approved_plan)
    if not isinstance(approved, Mapping) or not isinstance(
        approved.get("pending"), list
    ):
        raise ReinstallError("the approved plan is not a reinstall plan")
    configs = stack_helpers.load_stack_configs(args.root)
    r2 = _r2_from_env(environ, opener, clock)
    credentials = stack_helpers.credentials_from_env(environ)
    contabo = ContaboReinstallClient(credentials, opener)
    ledger, reports, images = _gather(r2, contabo, configs[args.stack], args.stack)
    live = stack_helpers.ContaboReadClient(
        credentials, opener, TIMEOUT
    ).list_instances()
    instances = {"data": [stack_helpers.instance_summary(item) for item in live]}
    inputs = _inputs(args, configs, ledger, reports, images, instances)
    run = ApplyContext(
        r2,
        contabo,
        environ,
        clock,
        scan_secrets(environ),
        print,
        args.repo_revision,
        opener,
        ctx["tunnels"],
    )
    return apply_plan(run, inputs, approved)


COMMANDS: dict[str, Callable[[argparse.Namespace, dict[str, Any]], int]] = {
    "fetch": _run_fetch,
    "plan": _run_plan,
    "apply": _run_apply,
}


def _utc_now() -> datetime.datetime:
    """Return the current UTC time."""
    return datetime.datetime.now(datetime.timezone.utc)


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    opener: Opener | None = None,
    clock: Clock = _utc_now,
) -> int:
    """Run one subcommand; HTTP and the clock are injectable so tests stay offline."""
    args = _build_parser().parse_args(argv)
    env = dict(os.environ if environ is None else environ)
    ctx = {
        "environ": env,
        "opener": opener or default_opener(),
        "clock": clock,
        "tunnels": {},
    }
    try:
        return COMMANDS[args.command](args, ctx)
    except (
        ReinstallError,
        stack_helpers.StackError,
        guard.GuardInputError,
        OSError,
        ValueError,
    ) as error:
        hidden = (*_hidden(env), *tunnel_tokens(ctx["tunnels"]))
        message = stack_helpers.redact_text(str(error), hidden)
        print(f"contabo reinstall refused: {message}", file=sys.stderr)
        return EXIT_REFUSED
    except Exception as error:  # noqa: BLE001 - last resort; class name only
        print(f"contabo reinstall failed: {type(error).__name__}", file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
