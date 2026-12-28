"""Unit tests for the Contabo reinstall helper (issue 389, S1.8).

Every HTTP exchange goes through an in-memory world (an R2 bucket with ETags and
a Contabo API); no test reaches the network. The renderer of Story A and the S1.3
network seam are faked, so these tests do not depend on their implementation. All
secret values are obvious sentinels that must never reach stdout, stderr or a file.
"""

from __future__ import annotations

import ast
import base64
import datetime
import hashlib
import http.client
import json
import os
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import _sigv4  # noqa: E402
import contabo_reinstall as ri  # noqa: E402
import contabo_stack as stack  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime.datetime(2026, 12, 21, 10, 0, 0, tzinfo=datetime.timezone.utc)
INSTANCE_TYPE = "contabo:index/instance:Instance"
WG_KEY = "B" * 43 + "="
PIN = "v1.34.13+k3s1"
REVISION = "ab12" * 10


def make_pair() -> tuple[str, str]:
    """Generate a throwaway self-signed certificate and its private key as PEM."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test-sealing")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(NOW)
        .not_valid_after(NOW + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    return cert.public_bytes(serialization.Encoding.PEM).decode(), key_pem


CERT_PEM, S_SEALING_KEY = make_pair()
DER = ssl.PEM_cert_to_DER_cert(CERT_PEM)
FINGERPRINT = hashlib.sha256(DER).hexdigest()
IDS = {"main-1": "101", "main-2": "102", "main-3": "103", "rehearsal-1": "104"}
IPS = {
    "101": "192.0.2.1",
    "102": "192.0.2.2",
    "103": "192.0.2.3",
    "104": "198.51.100.4",
}
CIDRS = [f"{ip}/32" for ip in IPS.values()]
WG_IPS = {
    "main-1": "10.89.0.1",
    "main-2": "10.89.0.2",
    "main-3": "10.89.0.3",
    "rehearsal-1": "10.89.1.1",
}
ACCOUNT = "acct123"
STATE_HOST = f"{ACCOUNT}.eu.r2.cloudflarestorage.com"
IMAGE_ID = "11111111-2222-3333-4444-555555555555"
# Sentinel secret values; they must never appear in any output or local file.
S_TOKEN = "sentinel-cluster-token"
S_ETCD_ID = "sentinel-etcd-id"
S_ETCD_SECRET = "sentinel-etcd-secret"
S_APP_ID = "sentinel-app-id"
S_APP_INSTALL = "sentinel-app-install"
S_APP_KEY = "sentinel-app-key"
S_WG = "sentinel-wg-private"
S_R2_ID = "sentinel-r2-id"
S_R2_SECRET = "sentinel-r2-secret"
S_CF_API = "sentinel-cloudflare-api"
S_HOST_TOKEN = "sentinel-host-tunnel-token"
S_INGRESS_TOKEN = "sentinel-ingress-tunnel-token"
S_CONTABO = ("sentinel-cid", "sentinel-csecret", "sentinel-cuser", "sentinel-cpass")
SENTINELS = (
    S_TOKEN,
    S_ETCD_ID,
    S_ETCD_SECRET,
    S_SEALING_KEY,
    S_APP_ID,
    S_APP_INSTALL,
    S_APP_KEY,
    S_WG,
    S_R2_ID,
    S_R2_SECRET,
    S_CF_API,
    S_HOST_TOKEN,
    S_INGRESS_TOKEN,
    *S_CONTABO,
)


def env_for(node: str = "main-1", **overrides: str | None) -> dict[str, str]:
    """Return a full environment with sentinel secrets; None removes a name."""
    environ = {
        "K3S_CLUSTER_TOKEN": S_TOKEN,
        "K3S_ETCD_S3_ACCESS_KEY_ID": S_ETCD_ID,
        "K3S_ETCD_S3_SECRET_ACCESS_KEY": S_ETCD_SECRET,
        "K3S_SEALING_CERT_PEM": CERT_PEM,
        "K3S_SEALING_KEY_PEM": S_SEALING_KEY,
        "ARGOCD_GITHUB_APP_ID": S_APP_ID,
        "ARGOCD_GITHUB_APP_INSTALLATION_ID": S_APP_INSTALL,
        "ARGOCD_GITHUB_APP_PRIVATE_KEY": S_APP_KEY,
        ri.wg_env_name(node): S_WG,
        "R2_ACCOUNT_ID": ACCOUNT,
        "CLOUDFLARE_API_TOKEN": S_CF_API,
        "R2_ACCESS_KEY_ID": S_R2_ID,
        "R2_SECRET_ACCESS_KEY": S_R2_SECRET,
        "CNTB_OAUTH2_CLIENT_ID": S_CONTABO[0],
        "CNTB_OAUTH2_CLIENT_SECRET": S_CONTABO[1],
        "CNTB_OAUTH2_USER": S_CONTABO[2],
        "CNTB_OAUTH2_PASS": S_CONTABO[3],
    }
    for name, value in overrides.items():
        if value is None:
            environ.pop(name)
        else:
            environ[name] = value
    return environ


# --------------------------------------------------------------------- fakes


@dataclass(frozen=True)
class FakePin:
    """Stand-in for the renderer's ToolPin."""

    version: str
    url: str
    sha256: str


@dataclass(frozen=True)
class FakeSpec:
    """Stand-in for the renderer's NodeSpec (same field names as section 12)."""

    stack: str
    env: str
    node: str
    generation: int
    role: str
    wireguard_ip: str
    join_server: str | None
    k3s: FakePin
    helm: FakePin
    kubectl: FakePin
    cloudflared: FakePin
    etcd_s3_endpoint: str
    etcd_s3_bucket: str
    sealing_fingerprint: str
    repo_url: str
    repo_revision: str
    api_audit: bool = False


@dataclass(frozen=True)
class FakeUrls:
    """Stand-in for the renderer's BootstrapUrls."""

    get_url: str
    delete_url: str
    done_url: str
    object_sha256: str
    nonce: str


class FakeCloudInit:
    """Fake of ``contabo_cloud_init`` with the section 12 contract."""

    NodeSpec = FakeSpec
    BootstrapUrls = FakeUrls

    def __init__(self) -> None:
        """Start with a clean pin, a clean scan and no calls."""
        self.pin_messages: list[str] = []
        self.pin_error: Exception | None = None
        self.scan_problems: list[str] = []
        self.rendered: list[tuple[FakeSpec, FakeUrls]] = []
        self.scanned: list[tuple[str, tuple[str, ...]]] = []

    def load_pins(self, root: Path) -> tuple[FakePin, FakePin, FakePin, FakePin]:
        """Return the four pins or raise the configured error."""
        if self.pin_error is not None:
            raise self.pin_error
        return (
            FakePin(PIN, "https://k3s.invalid/k3s", "a" * 64),
            FakePin("3.22.1", "https://helm.invalid/helm", "b" * 64),
            FakePin("1.34.13", "https://kubectl.invalid/kubectl", "c" * 64),
            FakePin("2026.12.0", "https://cf.invalid/cloudflared", "d" * 64),
        )

    def check_k3s_pin(self, root: Path) -> list[str]:
        """Return the configured RI013 messages."""
        return list(self.pin_messages)

    def render_user_data(self, spec: FakeSpec, urls: FakeUrls) -> str:
        """Return deterministic user data that holds the three presigned URLs."""
        self.rendered.append((spec, urls))
        return (
            f"#cloud-config\n# {spec.node} g{spec.generation} {spec.role}\n"
            f"get: {urls.get_url}\ndelete: {urls.delete_url}\ndone: {urls.done_url}\n"
        )

    def scan_user_data(self, user_data: str, secret_values: Any) -> list[str]:
        """Return the configured problems plus every secret found in the text."""
        values = tuple(secret_values)
        self.scanned.append((user_data, values))
        found = [f"secret {i}" for i, v in enumerate(values) if v in user_data]
        return [*self.scan_problems, *found]


class FakeSeam:
    """Fake of the S1.3 ``contabo_node_network`` module."""

    def __init__(self) -> None:
        """Record every call."""
        self.calls: list[tuple[str, str, dict[str, str], dict[str, Any]]] = []
        self.error: Exception | None = None
        self.result: Any = None

    def node_network(
        self,
        stack_name: str,
        node: str,
        environ: dict[str, str],
        peers: dict[str, Any],
    ) -> Any:
        """Return a seam result that carries the node's private key."""
        self.calls.append((stack_name, node, environ, peers))
        if self.error is not None:
            raise self.error
        if self.result is not None:
            return self.result
        return {
            "files": [
                {
                    "path": "/etc/wireguard/wg0.conf",
                    "mode": "0600",
                    "content": environ[ri.wg_env_name(node)],
                }
            ],
            "units": ["vilna-host-firewall", "wg-quick@wg0"],
            "mask": ["nftables"],
            "interface": "wg0",
        }


@pytest.fixture
def cloud(monkeypatch: pytest.MonkeyPatch) -> FakeCloudInit:
    """Replace the renderer module of Story A with a fake."""
    fake = FakeCloudInit()
    monkeypatch.setattr(ri, "cloud_init", fake)
    return fake


@pytest.fixture
def seam(monkeypatch: pytest.MonkeyPatch) -> FakeSeam:
    """Provide a present network seam."""
    fake = FakeSeam()
    monkeypatch.setattr(ri, "load_network_module", lambda: fake)
    return fake


class FakeResponse:
    """Context-managed HTTP response."""

    def __init__(
        self, status: int, body: bytes = b"", headers: dict[str, str] | None = None
    ) -> None:
        """Store the parts of the response."""
        self.status = status
        self._body = body
        self.headers = headers or {}

    def __enter__(self) -> FakeResponse:
        """Return the response itself."""
        return self

    def __exit__(self, *_args: object) -> None:
        """Close nothing."""

    def read(self) -> bytes:
        """Return the body."""
        return self._body


def _json(status: int, document: object) -> FakeResponse:
    """Return a JSON response."""
    return FakeResponse(status, json.dumps(document).encode())


@dataclass
class World:
    """An in-memory R2 bucket and Contabo API that record every request."""

    objects: dict[str, tuple[bytes, str]] = field(default_factory=dict)
    events: list[tuple[str, ...]] = field(default_factory=list)
    instances: list[dict[str, Any]] = field(default_factory=list)
    images: list[dict[str, Any]] = field(default_factory=list)
    put_results: list[Any] = field(default_factory=list)
    token_failures: int = 0
    etag_count: int = 0
    page_size: int = 2
    hooks: list[Callable[[urllib.request.Request, str, str], Any]] = field(
        default_factory=list
    )
    contabo_bodies: list[dict[str, Any]] = field(default_factory=list)
    headers_seen: list[dict[str, str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        """Seed the default instances and image."""
        self.instances = [
            {
                "instanceId": int(i),
                "displayName": n,
                "productId": "V167",
                "region": "EU",
                "status": "running",
                "ipConfig": {"v4": {"ip": IPS[i]}},
            }
            for n, i in IDS.items()
        ]
        self.images = [
            {"imageId": IMAGE_ID, "name": "ubuntu-24.04"},
            {"imageId": "other", "name": "ubuntu-24.04-minimal"},
        ]

    def __call__(self, request: urllib.request.Request, timeout: float) -> Any:
        """Serve one request."""
        assert timeout > 0
        parts = urllib.parse.urlsplit(request.full_url)
        self.headers_seen.append({k.lower(): v for k, v in request.header_items()})
        for hook in self.hooks:
            response = hook(request, parts.netloc, parts.path)
            if response is not None:
                return response
        if parts.netloc == "auth.contabo.com":
            return self._token()
        if parts.netloc == "api.contabo.com":
            return self._contabo(request, parts)
        assert parts.netloc == STATE_HOST, parts.netloc
        return self._r2(request, parts)

    def _token(self) -> FakeResponse:
        """Serve the OAuth token request."""
        if self.token_failures:
            self.token_failures -= 1
            return _json(401, {})
        return _json(200, {"access_token": "fake-access-token"})

    def _page(self, items: list[dict[str, Any]], query: dict[str, list[str]]) -> Any:
        """Return one page of a listing."""
        page = int(query["page"][0])
        total = max(1, -(-len(items) // self.page_size))
        chunk = items[(page - 1) * self.page_size : page * self.page_size]
        return _json(200, {"data": chunk, "_pagination": {"totalPages": total}})

    def _contabo(self, request: urllib.request.Request, parts: Any) -> Any:
        """Serve the Contabo API."""
        query = urllib.parse.parse_qs(parts.query)
        if request.get_method() == "PUT":
            instance_id = parts.path.rsplit("/", 1)[1]
            self.events.append(("contabo", "PUT", instance_id))
            self.contabo_bodies.append(json.loads(request.data))
            result = self.put_results.pop(0) if self.put_results else None
            if result is None:
                result = (200, {"data": [{"instanceId": int(instance_id)}]})
            if isinstance(result, Exception):
                raise result
            return _json(*result)
        if parts.path == "/v1/compute/images":
            assert query["standardImage"] == ["true"]
            name = query["name"][0]
            return self._page([i for i in self.images if name in i["name"]], query)
        assert parts.path == "/v1/compute/instances"
        return self._page(self.instances, query)

    def _r2(self, request: urllib.request.Request, parts: Any) -> Any:
        """Serve the R2 bucket."""
        headers = {k.lower(): v for k, v in request.header_items()}
        assert headers["authorization"].startswith("AWS4-HMAC-SHA256 Credential=")
        method = request.get_method()
        prefix = f"/{stack.R2_BUCKET}"
        assert parts.path.startswith(prefix)
        key = parts.path[len(prefix) :].lstrip("/")
        if method == "GET" and not key:
            return self._list(urllib.parse.parse_qs(parts.query))
        self.events.append(("r2", method, key))
        if method == "GET":
            found = self.objects.get(key)
            if found is None:
                return FakeResponse(404)
            return FakeResponse(200, found[0], {"ETag": found[1]})
        if method == "DELETE":
            self.objects.pop(key, None)
            return FakeResponse(204)
        assert method == "PUT"
        return self._put(key, request.data, headers)

    def _put(self, key: str, body: bytes, headers: dict[str, str]) -> FakeResponse:
        """Apply the conditional-write rules of the bucket."""
        current = self.objects.get(key)
        if "if-match" in headers and (
            current is None or current[1] != headers["if-match"]
        ):
            return FakeResponse(412)
        if headers.get("if-none-match") == "*" and current is not None:
            return FakeResponse(412)
        self.etag_count += 1
        etag = f'"etag-{self.etag_count}"'
        self.objects[key] = (body, etag)
        return FakeResponse(200, b"", {"ETag": etag})

    def _list(self, query: dict[str, list[str]]) -> FakeResponse:
        """Serve ListObjectsV2 with two keys per page."""
        keys = sorted(k for k in self.objects if k.startswith(query["prefix"][0]))
        start = (
            int(query["continuation-token"][0]) if "continuation-token" in query else 0
        )
        chunk = keys[start : start + 2]
        more = start + 2 < len(keys)
        xml = "".join(
            f"<Contents><Key>{k.replace('&', '&amp;')}</Key></Contents>" for k in chunk
        )
        xml += f"<IsTruncated>{'true' if more else 'false'}</IsTruncated>"
        if more:
            xml += f"<NextContinuationToken>{start + 2}</NextContinuationToken>"
        return FakeResponse(200, f"<ListBucketResult>{xml}</ListBucketResult>".encode())

    def put_json(self, key: str, document: object) -> str:
        """Store a JSON object directly; return its ETag."""
        self.etag_count += 1
        etag = f'"etag-{self.etag_count}"'
        self.objects[key] = (json.dumps(document).encode(), etag)
        return etag

    def r2_events(self, verb: str | None = None) -> list[tuple[str, ...]]:
        """Return the recorded R2 events, optionally of one verb."""
        return [e for e in self.events if e[0] == "r2" and verb in (None, e[1])]


# ------------------------------------------------------------- scenario builders


def object_key(stack_name: str, node: str, nonce: str = "a" * 32) -> str:
    """Return a bootstrap object key."""
    return f"contabo-bootstrap-objects/{stack_name}/{node}/{nonce}.json"


def ledger_entry(
    node: str,
    generation: int = 1,
    role: str = "init",
    status: str = "accepted",
    **kw: Any,
) -> dict[str, Any]:
    """Return a ledger entry of a node."""
    entry = {
        "generation": generation,
        "role": role,
        "instanceId": IDS[node],
        "imageId": IMAGE_ID,
        "k3sVersion": PIN,
        "status": status,
        "objectKey": object_key(
            node.split("-")[0].replace("rehearsal", "rehearsal"), node
        ),
        "updatedAt": "2026-12-20T00:00:00Z",
    }
    entry["objectKey"] = object_key(
        "main" if node.startswith("main") else "rehearsal", node
    )
    entry.update(kw)
    return entry


def make_ledger(stack_name: str = "main", **nodes: dict[str, Any]) -> ri.Ledger:
    """Return a ledger; keyword names use ``_`` for ``-``."""
    return ri.Ledger(
        stack_name, {k.replace("_", "-"): v for k, v in nodes.items()}, '"e0"'
    )


def done_report(name: str, entry: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    """Return an ``ok`` done report that matches a ledger entry."""
    report: dict[str, Any] = {
        "schema": 1,
        "stack": "main" if name.startswith("main") else "rehearsal",
        "node": name,
        "generation": entry["generation"],
        "nonce": ri.nonce_of(entry["objectKey"]),
        "result": "ok",
        "failedCheck": None,
        "k3sVersion": entry["k3sVersion"],
        "kubeletVersions": {name: entry["k3sVersion"]},
        "sealingFingerprint": FINGERPRINT,
        "applications": {
            "root": {"sync": "Synced", "health": "Healthy"},
            "argocd": {"sync": "Synced", "health": "Healthy"},
        },
    }
    report.update(overrides)
    return report


def write_stack_files(
    root: Path,
    main_reinstall: dict[str, dict[str, Any]] | None = None,
    rehearsal_reinstall: dict[str, Any] | None = None,
    main_extra: dict[str, Any] | None = None,
    rehearsal_extra: dict[str, Any] | None = None,
    node_overrides: dict[str, dict[str, Any]] | None = None,
    cidrs: list[str] | None = None,
) -> None:
    """Write both committed stack files, the tenancy values and a clean state."""
    overrides = node_overrides or {}

    def node(name: str, reinstall: dict[str, Any] | None) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "name": name,
            "importId": IDS[name],
            "wireguardIp": WG_IPS[name],
            "wireguardPublicKey": WG_KEY,
        }
        if reinstall is not None:
            entry["reinstall"] = reinstall
        entry.update(overrides.get(name, {}))
        return {k: v for k, v in entry.items() if v is not None}

    def config(extra: dict[str, Any] | None, nodes: list[dict[str, Any]]) -> str:
        values = {
            "contabo-clusters:region": "EU",
            "contabo-clusters:productId": "V167",
            "contabo-clusters:firewallSourceIpv4": ["192.0.2.99/32"],
            "contabo-clusters:image": "ubuntu-24.04",
            "contabo-clusters:etcdS3Bucket": "backups-etcd",
            "contabo-clusters:sealingCertSha256": FINGERPRINT,
            "contabo-clusters:sshKeySecretIds": [],
            "contabo-clusters:nodes": nodes,
        }
        values.update(extra or {})
        return json.dumps(
            {"config": {k: v for k, v in values.items() if v is not None}}
        )

    main_nodes = [
        node(n, (main_reinstall or {}).get(n)) for n in ("main-1", "main-2", "main-3")
    ]
    clusters = root / "pulumi" / "clusters"
    clusters.mkdir(parents=True, exist_ok=True)
    (clusters / "Pulumi.main.yaml").write_text(config(main_extra, main_nodes))
    rehearsal = [node("rehearsal-1", rehearsal_reinstall)]
    (clusters / "Pulumi.rehearsal.yaml").write_text(config(rehearsal_extra, rehearsal))
    tenancy = root / "platform" / "tenancy"
    tenancy.mkdir(parents=True, exist_ok=True)
    values = {"cluster": {"nodeCidrs": CIDRS if cidrs is None else cidrs}}
    (tenancy / "values.yaml").write_text(json.dumps(values))


def preview_for(
    stack_name: str, tracked: dict[str, str] | None = None
) -> dict[str, Any]:
    """Return a redacted preview in which Pulumi state tracks the stack's nodes."""
    nodes = [n for n in IDS if n.startswith("main") == (stack_name == "main")]
    tracked = IDS if tracked is None else tracked
    steps = [
        {
            "op": "same",
            "urn": f"urn:pulumi:{stack_name}::contabo-clusters::{INSTANCE_TYPE}::{n}",
            "oldState": {"id": tracked[n], "type": INSTANCE_TYPE},
            "newState": {"type": INSTANCE_TYPE},
        }
        for n in nodes
        if n in tracked
    ]
    return {"steps": steps}


def discover_doc(
    world_or_none: World | None = None, drop: tuple[str, ...] = ()
) -> dict[str, Any]:
    """Return a discover summary of the four servers."""
    data = [
        {"instanceId": i, "displayName": n, "ipv4": IPS[i]}
        for n, i in IDS.items()
        if i not in drop
    ]
    return {"data": data}


def build_inputs(
    tmp_path: Path,
    stack_name: str = "main",
    ledger: ri.Ledger | None = None,
    reports: dict[str, Any] | None = None,
    images: list[dict[str, Any]] | None = None,
    ack: bool = True,
    preview: Any = None,
    instances: Any = None,
    **stack_files: Any,
) -> ri.PlanInputs:
    """Write the stack files and assemble plan inputs."""
    write_stack_files(tmp_path, **stack_files)
    return ri.PlanInputs(
        root=tmp_path,
        configs=stack.load_stack_configs(tmp_path),
        stack=stack_name,
        preview=preview_for(stack_name) if preview is None else preview,
        instances=discover_doc() if instances is None else instances,
        ledger=ledger or ri.Ledger(stack_name, {}),
        done_reports=reports or {},
        images=[{"imageId": IMAGE_ID, "name": "ubuntu-24.04"}]
        if images is None
        else images,
        destructive_ack=ack,
    )


def codes(plan: dict[str, Any]) -> list[str]:
    """Return the sorted finding codes of a plan."""
    return sorted({f["code"] for f in plan["findings"]})


def init_main1(**kw: Any) -> dict[str, Any]:
    """Return the stack-file arguments of a main-1 init at generation 1."""
    return {"main_reinstall": {"main-1": {"generation": 1, "role": "init"}}, **kw}


def verified_main1() -> tuple[ri.Ledger, dict[str, Any]]:
    """Return a ledger and reports in which main-1 is verified."""
    entry = ledger_entry("main-1")
    return make_ledger(main_1=entry), {"main-1": done_report("main-1", entry)}


def join_main(node: str = "main-2", generation: int = 1, **kw: Any) -> dict[str, Any]:
    """Return the stack-file arguments of a join of one main node."""
    return {"main_reinstall": {node: {"generation": generation, "role": "join"}}, **kw}


# --------------------------------------------------------------------- SigV4

AWS_KEY = "AKIAIOSFODNN7EXAMPLE"
AWS_SECRET = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"  # AWS documentation example
AWS_DATE = "20130524T000000Z"
AWS_HOST = "examplebucket.s3.amazonaws.com"


def test_presign_matches_the_aws_documentation_vector() -> None:
    """The presigned GET example of the AWS S3 documentation reproduces exactly."""
    url = ri.presign_url(
        method="GET",
        host=AWS_HOST,
        path="/test.txt",
        expires=86400,
        access_key=AWS_KEY,
        secret=AWS_SECRET,
        amz_date=AWS_DATE,
        region="us-east-1",
    )
    parts = urllib.parse.urlsplit(url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", AWS_HOST, "/test.txt")
    assert urllib.parse.parse_qs(parts.query) == {
        "X-Amz-Algorithm": ["AWS4-HMAC-SHA256"],
        "X-Amz-Credential": ["AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request"],
        "X-Amz-Date": ["20130524T000000Z"],
        "X-Amz-Expires": ["86400"],
        "X-Amz-SignedHeaders": ["host"],
        "X-Amz-Signature": [
            "aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404"
        ],
    }


def test_header_signature_matches_the_aws_documentation_vector() -> None:
    """The ranged GET example of the AWS S3 documentation reproduces exactly."""
    names, signature = ri.sigv4_signature(
        method="GET",
        path="/test.txt",
        query={},
        headers={
            "Host": AWS_HOST,
            "Range": "bytes=0-9",
            "x-amz-content-sha256": ri.EMPTY_SHA256,
            "x-amz-date": AWS_DATE,
        },
        payload_hash=ri.EMPTY_SHA256,
        secret=AWS_SECRET,
        amz_date=AWS_DATE,
        region="us-east-1",
        service="s3",
    )
    assert names == "host;range;x-amz-content-sha256;x-amz-date"
    assert (
        signature == "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
    )


def test_signing_key_and_canonical_forms() -> None:
    """Keys and queries are encoded the SigV4 way."""
    assert len(_sigv4.signing_key("s", "20130524", "auto", "s3")) == 32
    assert ri.canonical_query({"b": "a b", "a": "x/y~"}) == "a=x%2Fy~&b=a%20b"
    assert ri.canonical_path("/b/k e/y.json") == "/b/k%20e/y.json"


@pytest.mark.parametrize("expires", [0, -1, 604801])
def test_presign_refuses_an_out_of_range_expiry(expires: int) -> None:
    """Negative: the SigV4 expiry is 1 to 604800 seconds."""
    with pytest.raises(ValueError, match="expiry"):
        ri.presign_url(
            method="GET",
            host="h",
            path="/b/k",
            expires=expires,
            access_key="a",
            secret="s",
            amz_date=AWS_DATE,
        )


# ------------------------------------------------------------------ R2 client


def _r2(world: World) -> ri.R2Client:
    """Return an R2 client over a world."""
    return ri.R2Client(ACCOUNT, S_R2_ID, S_R2_SECRET, world, lambda: NOW)


def test_r2_client_targets_the_eu_state_bucket_host() -> None:
    """The host and the path style follow the state backend (EU jurisdiction)."""
    client = _r2(World())
    assert client.host == STATE_HOST
    url = client.presign("GET", "contabo-bootstrap-objects/main/main-1/x.json", 3600)
    assert url.startswith(
        f"https://{STATE_HOST}/vilnacrm-pulumi-state/contabo-bootstrap-objects/"
    )
    assert "X-Amz-Expires=3600" in url and "X-Amz-SignedHeaders=host" in url


def test_r2_get_put_delete_roundtrip_and_conditional_writes() -> None:
    """GET 404, PUT with ETags, If-Match mismatch and If-None-Match conflict."""
    world = World()
    client = _r2(world)
    assert client.get_object("k.json") is None
    etag = client.put_object("k.json", b"1", if_none_match=True)
    assert client.get_object("k.json") == (b"1", etag)
    with pytest.raises(ri.LedgerConflict):
        client.put_object("k.json", b"2", if_none_match=True)
    with pytest.raises(ri.LedgerConflict):
        client.put_object("k.json", b"2", if_match='"stale"')
    assert client.put_object("k.json", b"3", if_match=etag) != etag
    client.delete_object("k.json")
    client.delete_object("k.json")
    assert client.get_object("k.json") is None


def test_r2_requests_are_signed_without_leaking_the_secret() -> None:
    """Every request carries a SigV4 authorization; the secret key never travels."""
    world = World()
    client = _r2(world)
    client.put_object("k.json", b"{}")
    sent = world.headers_seen[0]
    assert sent["authorization"].startswith(
        f"AWS4-HMAC-SHA256 Credential={S_R2_ID}/20261221/auto/s3/aws4_request"
    )
    assert (
        "signedheaders=content-type;host;x-amz-content-sha256;x-amz-date"
        in sent["authorization"].lower()
    )
    assert S_R2_SECRET not in json.dumps(sent)


def test_r2_errors_name_the_status_only() -> None:
    """Negative: unexpected statuses raise errors without bodies or secrets."""
    world = World()
    client = _r2(world)
    world.hooks.append(lambda *_a: FakeResponse(500, b"body " + S_R2_SECRET.encode()))
    for action in (
        lambda: client.get_object("k"),
        lambda: client.put_object("k", b"x"),
        lambda: client.delete_object("k"),
        lambda: client.list_keys("p/"),
    ):
        with pytest.raises(ri.ReinstallError, match="HTTP 500") as raised:
            action()
        assert S_R2_SECRET not in str(raised.value)


def test_r2_list_follows_every_continuation_and_unescapes() -> None:
    """Pagination is followed to the end; XML entities in keys are decoded."""
    world = World()
    for name in ("a", "b", "c&d", "e", "f"):
        world.put_json(f"p/{name}.json", {})
    world.put_json("other/x.json", {})
    assert _r2(world).list_keys("p/") == [
        "p/a.json",
        "p/b.json",
        "p/c&d.json",
        "p/e.json",
        "p/f.json",
    ]


def test_r2_list_refuses_a_truncated_page_without_a_token() -> None:
    """Negative: IsTruncated=true without a continuation token is an error."""
    world = World()
    body = b"<Key>k1</Key><IsTruncated>true</IsTruncated>"
    world.hooks.append(lambda *_a: FakeResponse(200, body))
    with pytest.raises(ri.ReinstallError, match="truncated"):
        _r2(world).list_keys("p/")


def test_http_returns_error_statuses_and_refuses_redirects() -> None:
    """HTTPError statuses come back as data; the opener refuses redirects."""

    def opener(request: urllib.request.Request, timeout: float) -> Any:
        raise urllib.error.HTTPError(request.full_url, 503, "x", {}, None)  # type: ignore[arg-type]

    request = urllib.request.Request("https://example.invalid/")
    assert ri._http(opener, request) == (503, b"", {})
    assert ri._NoRedirect().redirect_request() is None
    assert callable(ri.default_opener())


# --------------------------------------------------------------------- ledger


def test_parse_ledger_accepts_none_and_valid_documents() -> None:
    """None is the empty ledger; a valid document keeps its entries and ETag."""
    assert ri.parse_ledger(None, "main").nodes == {}
    entry = ledger_entry("main-1")
    ledger = ri.parse_ledger(
        {"schema": 1, "stack": "main", "nodes": {"main-1": entry}}, "main", '"e"'
    )
    assert ledger.etag == '"e"' and ledger.generation("main-1") == 1
    assert ledger.generation("main-2") == 0
    assert ri.ledger_key("main") == "contabo-reinstall/main.json"


@pytest.mark.parametrize(
    "document",
    [
        [],
        {"schema": 2, "stack": "main", "nodes": {}},
        {"schema": 1, "stack": "rehearsal", "nodes": {}},
        {"schema": 1, "stack": "main", "nodes": []},
        {"schema": 1, "stack": "main", "nodes": {"main-1": 3}},
        {
            "schema": 1,
            "stack": "main",
            "nodes": {"main-1": {**ledger_entry("main-1"), "generation": True}},
        },
        {
            "schema": 1,
            "stack": "main",
            "nodes": {"main-1": {**ledger_entry("main-1"), "status": "ok"}},
        },
        {
            "schema": 1,
            "stack": "main",
            "nodes": {"main-1": {**ledger_entry("main-1"), "role": "x"}},
        },
        {
            "schema": 1,
            "stack": "main",
            "nodes": {"main-1": {**ledger_entry("main-1"), "objectKey": 1}},
        },
        *(
            {
                "schema": 1,
                "stack": "main",
                "nodes": {"main-1": {**ledger_entry("main-1"), "memberGeneration": v}},
            }
            for v in ("x", True, 2.7, 0, -1)
        ),
    ],
)
def test_parse_ledger_refuses_malformed_documents(document: object) -> None:
    """Negative: a malformed ledger is an input error, never an empty ledger."""
    with pytest.raises(ri.ReinstallError):
        ri.parse_ledger(document, "main")


def test_read_ledger_and_write_entry_chain_etags() -> None:
    """Reading an absent ledger is empty; writes use If-None-Match then If-Match."""
    world = World()
    r2 = _r2(world)
    ledger = ri.read_ledger(r2, "main")
    assert ledger.nodes == {} and ledger.etag is None
    first = ri.write_entry(
        r2, ledger, "main-1", ledger_entry("main-1", status="intent")
    )
    second = ri.write_entry(
        r2, first, "main-2", ledger_entry("main-2", status="intent")
    )
    assert set(second.nodes) == {"main-1", "main-2"}
    stored = ri.read_ledger(r2, "main")
    assert stored.nodes == second.nodes and stored.etag == second.etag
    with pytest.raises(ri.LedgerConflict):
        ri.write_entry(r2, first, "main-3", ledger_entry("main-3", status="intent"))


def test_write_entry_refuses_a_put_without_an_etag() -> None:
    """Negative: a ledger write whose response has no ETag is not adopted."""
    world = World()
    r2 = _r2(world)
    real_put = world._put

    def put(key: str, body: bytes, headers: dict[str, str]) -> FakeResponse:
        real_put(key, body, headers)
        return FakeResponse(200, b"", {})

    world._put = put  # type: ignore[method-assign]
    with pytest.raises(ri.ReinstallError, match="no ETag"):
        ri.write_entry(r2, ri.Ledger("main", {}), "main-1", ledger_entry("main-1"))


def test_canonical_json_is_sorted_and_compact() -> None:
    """The plan and ledger text is canonical."""
    assert ri.canonical_json({"b": 1, "a": [1, "é"]}) == '{"a":[1,"\\u00e9"],"b":1}'


def test_nonce_and_done_key_follow_the_object_key() -> None:
    """The done report key and nonce derive from the bootstrap object key."""
    key = object_key("main", "main-1", "f" * 32)
    assert ri.nonce_of(key) == "f" * 32
    assert ri.done_key(key) == (
        "contabo-bootstrap/main/main-1/" + "f" * 32 + ".done.json"
    )
    assert ri.nonce_of("elsewhere/x.json") == ""


def test_fetch_done_reports_reads_only_accepted_nodes() -> None:
    """Accepted nodes get their done report (None when absent); others are skipped."""
    world = World()
    accepted = ledger_entry("main-1")
    world.put_json(ri.done_key(accepted["objectKey"]), {"result": "ok"})
    ledger = make_ledger(
        main_1=accepted,
        main_2=ledger_entry("main-2"),
        main_3=ledger_entry("main-3", status="intent"),
        rehearsal_1=ledger_entry("rehearsal-1", objectKey="weird/key.json"),
    )
    reports = ri.fetch_done_reports(_r2(world), ledger)
    assert reports == {"main-1": {"result": "ok"}, "main-2": None}


# ---------------------------------------------------------------- verification


def test_a_matching_ok_report_verifies_the_node() -> None:
    """9.2 and 10.2: ledger accepted plus an ok report with every match."""
    entry = ledger_entry("main-1")
    assert ri.is_verified(
        "main", "main-1", entry, done_report("main-1", entry), FINGERPRINT
    )


def _joined() -> dict[str, Any]:
    """Return a join-role ledger entry of main-2."""
    return ledger_entry("main-2", role="join")


@pytest.mark.parametrize(
    ("override", "why"),
    [
        ({"result": "failed"}, "result"),
        ({"result": None}, "result"),
        ({"schema": 2}, "schema"),
        ({"stack": "rehearsal"}, "stack"),
        ({"node": "main-3"}, "node"),
        ({"generation": 9}, "generation"),
        ({"nonce": "0" * 32}, "nonce"),
        ({"sealingFingerprint": "ff" * 32}, "fingerprint"),
        ({"k3sVersion": "v0.0.1+k3s1"}, "version"),
        ({"kubeletVersions": {"main-1": PIN, "main-2": "v0.0.1+k3s1"}}, "kubelet"),
        ({"kubeletVersions": {}}, "no kubelets"),
        ({"kubeletVersions": None}, "no kubelets"),
    ],
)
def test_a_wrong_report_does_not_verify(override: dict[str, Any], why: str) -> None:
    """B11 negative: any mismatch in the done report leaves the node unverified."""
    entry = _joined()
    report = done_report("main-2", entry, **override)
    assert not ri.is_verified("main", "main-2", entry, report, FINGERPRINT), why


def test_verification_needs_ledger_report_and_fingerprint() -> None:
    """Negative: no entry, a non-accepted entry, no report or no fingerprint."""
    entry = ledger_entry("main-1")
    report = done_report("main-1", entry)
    assert not ri.is_verified("main", "main-1", None, report, FINGERPRINT)
    for status in ("intent", "failed"):
        bad = {**entry, "status": status}
        assert not ri.is_verified("main", "main-1", bad, report, FINGERPRINT)
    assert not ri.is_verified("main", "main-1", entry, None, FINGERPRINT)
    assert not ri.is_verified("main", "main-1", entry, "text", FINGERPRINT)
    assert not ri.is_verified("main", "main-1", entry, report, None)
    odd = {**entry, "objectKey": "weird.json"}
    assert not ri.is_verified("main", "main-1", odd, report, FINGERPRINT)


@pytest.mark.parametrize(
    "applications",
    [
        None,
        {"root": {"sync": "Synced", "health": "Healthy"}},
        {
            "root": {"sync": "OutOfSync", "health": "Healthy"},
            "argocd": {"sync": "Synced", "health": "Healthy"},
        },
        {
            "root": {"sync": "Synced", "health": "Healthy"},
            "argocd": {"sync": "Synced", "health": "Degraded"},
        },
        {"root": 1, "argocd": 2},
    ],
)
def test_the_init_node_needs_healthy_applications(applications: Any) -> None:
    """B11: root and argocd Synced and Healthy are required on the init node."""
    entry = ledger_entry("main-1", role="init")
    report = done_report("main-1", entry, applications=applications)
    assert not ri.is_verified("main", "main-1", entry, report, FINGERPRINT)


def test_a_join_node_is_verified_without_applications() -> None:
    """Join nodes may omit the applications block."""
    entry = _joined()
    report = done_report("main-2", entry, applications=None)
    assert ri.is_verified("main", "main-2", entry, report, FINGERPRINT)


# ------------------------------------------------------------------ plan: happy


def test_plan_is_empty_without_a_reinstall_key(
    tmp_path: Path, cloud: FakeCloudInit
) -> None:
    """B1: no `reinstall` anywhere means an empty, passing plan."""
    plan = ri.build_plan(build_inputs(tmp_path))
    assert plan["pending"] == [] and plan["findings"] == []
    assert plan["nodeCidrs"] == sorted(CIDRS)
    assert not ri.blocking(plan)


def test_plan_is_empty_when_the_generation_is_already_applied(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """B1: config generation equal to the ledger generation is a no-op."""
    ledger, reports = verified_main1()
    inputs = build_inputs(tmp_path, ledger=ledger, reports=reports, **init_main1())
    plan = ri.build_plan(inputs)
    assert plan["pending"] == [] and plan["findings"] == []


def test_plan_does_not_check_global_rules_without_a_pending_node(
    tmp_path: Path, cloud: FakeCloudInit
) -> None:
    """With nothing pending the label, seam and pin never produce findings."""
    cloud.pin_messages = ["pin differs"]
    inputs = build_inputs(tmp_path, ack=False, cidrs=[])
    assert ri.build_plan(inputs)["findings"] == []


def test_main_init_plan_has_the_documented_shape(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """Section 4: one pending init node with every resolved field and no finding."""
    plan = ri.build_plan(build_inputs(tmp_path, **init_main1()))
    assert plan == {
        "schema": 1,
        "stack": "main",
        "pending": [
            {
                "node": "main-1",
                "instanceId": "101",
                "generation": 1,
                "role": "init",
                "joinServer": None,
                "imageId": IMAGE_ID,
                "k3sVersion": PIN,
                "publicIpv4": "192.0.2.1",
            }
        ],
        "findings": [],
        "nodeCidrs": sorted(CIDRS),
        "verified": [],
        "joinNodes": [],
    }
    assert set(plan) == {
        "schema",
        "stack",
        "pending",
        "findings",
        "nodeCidrs",
        "verified",
        "joinNodes",
    }


def test_rehearsal_init_plan_passes(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """The one-node rehearsal stack starts a new cluster with role init."""
    inputs = build_inputs(
        tmp_path,
        stack_name="rehearsal",
        rehearsal_reinstall={"generation": 1, "role": "init"},
    )
    plan = ri.build_plan(inputs)
    assert plan["findings"] == [] and plan["pending"][0]["node"] == "rehearsal-1"


def test_join_plan_targets_the_lowest_named_verified_peer(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """9.2.4: the join server is the wireguard address of the lowest verified peer."""
    e1, e2 = ledger_entry("main-1"), ledger_entry("main-2", role="join")
    ledger = make_ledger(main_1=e1, main_2=e2)
    reports = {"main-1": done_report("main-1", e1), "main-2": done_report("main-2", e2)}
    inputs = build_inputs(
        tmp_path, ledger=ledger, reports=reports, **join_main("main-3")
    )
    plan = ri.build_plan(inputs)
    assert plan["findings"] == []
    assert plan["pending"][0]["joinServer"] == "10.89.0.1"
    assert plan["pending"][0]["role"] == "join"


def test_plan_is_deterministic_and_has_no_secret_dependent_field(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """The plan text depends only on the inputs and always sorts its lists."""
    inputs = build_inputs(tmp_path, **init_main1())
    first, second = ri.build_plan(inputs), ri.build_plan(inputs)
    assert ri.canonical_json(first) == ri.canonical_json(second)
    assert (
        ri.plan_sha256(first)
        == hashlib.sha256(ri.canonical_json(first).encode()).hexdigest()
    )
    reordered = replace(
        inputs, instances={"data": list(reversed(inputs.instances["data"]))}
    )
    assert ri.plan_sha256(ri.build_plan(reordered)) == ri.plan_sha256(first)


# ------------------------------------------------------- plan: firewall attach

FIREWALL_TYPE = "contabo:index/firewall:Firewall"


def firewall_preview(
    new_ids: Any = None,
    old: dict[str, Any] | None = None,
    op: str = "update",
    key: str = "instanceIds",
) -> dict[str, Any]:
    """Return a redacted preview with one Firewall step and the node steps."""
    new_ids = ["101"] if new_ids is None else new_ids
    step: dict[str, Any] = {
        "op": op,
        "urn": "urn:pulumi:main::contabo-clusters::" + FIREWALL_TYPE + "::cluster-fw",
        "newState": {"type": FIREWALL_TYPE, "inputs": {key: new_ids}},
    }
    if old is not None:
        step["oldState"] = {"type": FIREWALL_TYPE, **old}
    return {"steps": [step]}


def with_nodes(preview: dict[str, Any]) -> dict[str, Any]:
    """Add the tracked main node steps to a firewall preview."""
    return {"steps": [*preview_for("main")["steps"], *preview["steps"]]}


def test_attach_change_compares_the_new_ids_with_the_old_state() -> None:
    """Absent, empty or different old ids attach; the same ids and a detach do not."""
    cases: list[tuple[dict[str, Any], bool]] = [
        (firewall_preview(old=None, op="create"), True),
        (firewall_preview(old={"inputs": {"instanceIds": []}}), True),
        (firewall_preview(old={"outputs": {"instance_ids": ["102"]}}), True),
        (firewall_preview(old={"inputs": {"instanceIds": ["101"]}}), False),
        (firewall_preview(old={"outputs": {"instanceIds": ["101"]}}), False),
        (firewall_preview(old={"outputs": {"instance_ids": ["101"]}}), False),
        (firewall_preview(old={"inputs": "x", "outputs": None}), True),
        (firewall_preview(new_ids=[], old={"inputs": {"instanceIds": ["1"]}}), False),
        (firewall_preview(new_ids="101", old=None), True),
        (firewall_preview(new_ids="", old=None), False),
        (firewall_preview(new_ids=None, old={"inputs": {"instanceIds": "u"}}), True),
        (
            firewall_preview(
                old={"inputs": {"instanceIds": ["101"]}}, key="instance_ids"
            ),
            False,
        ),
        (firewall_preview(op="delete", old={"inputs": {}}), False),
        (firewall_preview(op="same", old={"inputs": {}}), False),
        (firewall_preview(op="same", old=None), False),
    ]
    for preview, expected in cases:
        assert ri.attach_change(preview) is expected, preview
    assert ri.attach_change(preview_for("main")) is False
    mixed = firewall_preview(
        ["101", "102"], {"inputs": {"instanceIds": ["102", "101"]}}
    )
    assert ri.attach_change(mixed) is False
    both = firewall_preview(
        ["101"],
        {"inputs": {"instanceIds": ["101"]}, "outputs": {"instanceIds": ["9"]}},
    )
    assert ri.attach_change(both) is True
    two_new = firewall_preview(["101"], {"inputs": {"instanceIds": ["101"]}})
    two_new["steps"][0]["newState"]["inputs"]["instance_ids"] = ["102"]
    assert ri.attach_change(two_new) is True


@pytest.mark.usefixtures("cloud", "seam")
class TestAttachFindings:
    """RI018 and RI019: attach only alone and only after every node is verified."""

    @staticmethod
    def _verified_main() -> tuple[ri.Ledger, dict[str, Any]]:
        entries = {
            "main_1": ledger_entry("main-1"),
            "main_2": ledger_entry("main-2", role="join"),
            "main_3": ledger_entry("main-3", role="join"),
        }
        reports = {
            k.replace("_", "-"): done_report(k.replace("_", "-"), e)
            for k, e in entries.items()
        }
        return make_ledger(**entries), reports

    def test_ri018_attach_with_a_pending_reinstall(self, tmp_path: Path) -> None:
        """RI018: attach and a pending reinstall of the stack refuse the up."""
        ledger, reports = self._verified_main()
        acked = {
            "main-2": {"generation": 2, "role": "join", "previousMemberRemoved": 2}
        }
        plan = _plan(
            tmp_path,
            ledger=ledger,
            reports=reports,
            preview=with_nodes(firewall_preview(old=None, op="create")),
            main_reinstall=acked,
        )
        assert "RI018" in codes(plan)
        assert ri.blocking(plan)

    def test_ri019_attach_with_an_unverified_node(self, tmp_path: Path) -> None:
        """RI019: each configured node that is not verified gets one finding."""
        ledger, reports = verified_main1()
        plan = _plan(
            tmp_path,
            ledger=ledger,
            reports=reports,
            preview=with_nodes(firewall_preview(old=None, op="create")),
        )
        found = [(f["code"], f["node"]) for f in plan["findings"]]
        assert found == [("RI019", "main-2"), ("RI019", "main-3")]
        assert plan["pending"] == [] and ri.blocking(plan)

    def test_attach_with_all_nodes_verified_passes(self, tmp_path: Path) -> None:
        """No finding and no block when every node is verified and none pending."""
        ledger, reports = self._verified_main()
        plan = _plan(
            tmp_path,
            ledger=ledger,
            reports=reports,
            preview=with_nodes(firewall_preview(old=None, op="create")),
        )
        assert plan["findings"] == [] and not ri.blocking(plan)

    def test_no_attach_change_has_no_finding(self, tmp_path: Path) -> None:
        """Unchanged instance ids never produce RI018 or RI019."""
        preview = firewall_preview(old={"inputs": {"instanceIds": ["101"]}})
        plan = _plan(tmp_path, preview=with_nodes(preview))
        assert plan["findings"] == [] and not ri.blocking(plan)

    def test_detach_has_no_finding(self, tmp_path: Path) -> None:
        """Empty new ids detach the firewall; that is never refused."""
        preview = firewall_preview([], {"inputs": {"instanceIds": ["101"]}})
        plan = _plan(tmp_path, preview=with_nodes(preview))
        assert plan["findings"] == [] and not ri.blocking(plan)


def test_blocking_rule_for_attach_and_other_findings() -> None:
    """RI018 and RI019 block without a pending node; other findings do not."""
    finding = {"code": "RI019", "node": "main-2", "message": "m"}
    assert ri.blocking({"pending": [], "findings": [finding]})
    assert ri.blocking({"pending": [], "findings": [{**finding, "code": "RI018"}]})
    other = {**finding, "code": "RI015"}
    assert not ri.blocking({"pending": [], "findings": [other]})
    assert ri.blocking({"pending": [{"node": "x"}], "findings": [other]})
    assert not ri.blocking({"pending": [{"node": "x"}], "findings": []})
    assert not ri.blocking({"pending": [], "findings": []})


# ------------------------------------------------------------ plan: findings


def _plan(tmp_path: Path, **kw: Any) -> dict[str, Any]:
    """Build a plan from keyword inputs."""
    return ri.build_plan(build_inputs(tmp_path, **kw))


@pytest.mark.usefixtures("cloud", "seam")
class TestFindings:
    """Each finding RI001 to RI017 has a negative case (and the happy cases above)."""

    def test_ri001_skip_and_decrease(self, tmp_path: Path) -> None:
        """RI001: only ledger generation + 1 is allowed."""
        ledger, reports = verified_main1()
        skip = _plan(tmp_path, ledger=ledger, reports=reports, **join_main("main-2", 3))
        assert "RI001" in codes(skip)
        lower = _plan(
            tmp_path / "b",
            ledger=make_ledger(main_1=ledger_entry("main-1", 5)),
            reports={},
            **init_main1(),
        )
        assert "RI001" in codes(lower)

    def test_ri001_next_generation_is_fine(self, tmp_path: Path) -> None:
        """RI001 positive: generation 2 after ledger generation 1 passes."""
        e1, e2 = ledger_entry("main-1"), ledger_entry("main-2", role="join")
        ledger = make_ledger(main_1=e1, main_2=e2)
        reports = {"main-1": done_report("main-1", e1)}
        acked = {
            "main-2": {"generation": 2, "role": "join", "previousMemberRemoved": 2}
        }
        plan = _plan(tmp_path, ledger=ledger, reports=reports, main_reinstall=acked)
        assert plan["findings"] == []

    def test_ri002_two_pending_nodes_on_main(self, tmp_path: Path) -> None:
        """RI002: main reinstalls one node per apply."""
        ledger, reports = verified_main1()
        both = {
            "main_reinstall": {
                "main-2": {"generation": 1, "role": "join"},
                "main-3": {"generation": 1, "role": "join"},
            }
        }
        plan = _plan(tmp_path, ledger=ledger, reports=reports, **both)
        assert "RI002" in codes(plan)
        assert "main-2, main-3" in plan["findings"][0]["message"]

    def test_ri003_rehearsal_join(self, tmp_path: Path) -> None:
        """RI003: the rehearsal node never joins."""
        plan = _plan(
            tmp_path,
            stack_name="rehearsal",
            rehearsal_reinstall={"generation": 1, "role": "join"},
        )
        assert "RI003" in codes(plan)

    def test_ri004_init_while_a_node_is_verified(self, tmp_path: Path) -> None:
        """RI004: no init on main while any node is verified."""
        ledger, reports = verified_main1()
        main = {"main_reinstall": {"main-1": {"generation": 2, "role": "init"}}}
        assert "RI004" in codes(_plan(tmp_path, ledger=ledger, reports=reports, **main))

    def test_ri004_second_init_while_another_is_unverified(
        self, tmp_path: Path
    ) -> None:
        """B10: main-1 init accepted but unverified blocks an init of main-2."""
        ledger = make_ledger(main_1=ledger_entry("main-1"))
        main = {"main_reinstall": {"main-2": {"generation": 1, "role": "init"}}}
        assert "RI004" in codes(_plan(tmp_path, ledger=ledger, **main))

    def test_ri004_intent_init_of_another_node_blocks(self, tmp_path: Path) -> None:
        """B10: another node's init intent also blocks."""
        ledger = make_ledger(main_1=ledger_entry("main-1", status="intent"))
        main = {"main_reinstall": {"main-3": {"generation": 1, "role": "init"}}}
        assert "RI004" in codes(_plan(tmp_path, ledger=ledger, **main))

    def test_ri004_same_node_may_reinit_at_the_next_generation(
        self, tmp_path: Path
    ) -> None:
        """B10 positive: main-1 accepted but unverified may re-init at generation 2."""
        ledger = make_ledger(main_1=ledger_entry("main-1"))
        main = {"main_reinstall": {"main-1": {"generation": 2, "role": "init"}}}
        assert _plan(tmp_path, ledger=ledger, **main)["findings"] == []

    def test_ri004_failed_init_then_reinit(self, tmp_path: Path) -> None:
        """B8 positive: a failed init does not block; generation + 1 re-inits."""
        ledger = make_ledger(main_1=ledger_entry("main-1", status="failed"))
        main = {"main_reinstall": {"main-1": {"generation": 2, "role": "init"}}}
        assert _plan(tmp_path, ledger=ledger, **main)["findings"] == []

    def test_ri004_a_failed_init_of_another_node_does_not_block(
        self, tmp_path: Path
    ) -> None:
        """RI004 positive: only intent and accepted inits of other nodes count."""
        ledger = make_ledger(main_1=ledger_entry("main-1", status="failed"))
        main = {"main_reinstall": {"main-2": {"generation": 1, "role": "init"}}}
        assert _plan(tmp_path, ledger=ledger, **main)["findings"] == []

    def test_ri004_init_with_another_node_pending(self, tmp_path: Path) -> None:
        """RI004: init with another pending node is refused."""
        both = {
            "main_reinstall": {
                "main-1": {"generation": 1, "role": "init"},
                "main-2": {"generation": 1, "role": "join"},
            }
        }
        assert {"RI002", "RI004"} <= set(codes(_plan(tmp_path, **both)))

    def test_ri005_join_without_a_verified_peer(self, tmp_path: Path) -> None:
        """B8 and RI005: an accepted peer without a done report is unverified."""
        ledger = make_ledger(main_1=ledger_entry("main-1"))
        plan = _plan(tmp_path, ledger=ledger, reports={"main-1": None}, **join_main())
        assert "RI005" in codes(plan)
        assert plan["pending"][0]["joinServer"] is None

    def test_ri005_not_with_an_empty_ledger_either(self, tmp_path: Path) -> None:
        """RI005: a join into an empty ledger has no peer."""
        assert "RI005" in codes(_plan(tmp_path, **join_main()))

    def test_ri005_a_failed_report_is_no_peer(self, tmp_path: Path) -> None:
        """B11: a failed report does not verify the peer."""
        entry = ledger_entry("main-1")
        bad = done_report("main-1", entry, result="failed", failedCheck="argocd")
        plan = _plan(
            tmp_path,
            ledger=make_ledger(main_1=entry),
            reports={"main-1": bad},
            **join_main(),
        )
        assert "RI005" in codes(plan)

    def test_ri005_the_node_itself_is_no_peer(self, tmp_path: Path) -> None:
        """RI005: the reinstalled node is never its own join server."""
        entry = ledger_entry("main-2", role="join")
        plan = _plan(
            tmp_path,
            ledger=make_ledger(main_2=entry),
            reports={"main-2": done_report("main-2", entry)},
            **join_main("main-2", 2),
        )
        assert "RI005" in codes(plan)

    def test_ri006_identity_negatives(self, tmp_path: Path) -> None:
        """RI006: placeholder, not live, untracked, other tracked or ledger id."""
        ledger, reports = verified_main1()
        common = {"ledger": ledger, "reports": reports}
        cases = {
            "placeholder": {
                "node_overrides": {"main-2": {"importId": "REPLACE_WITH_ID"}}
            },
            "not live": {"instances": discover_doc(drop=("102",))},
            "untracked": {
                "preview": preview_for("main", {"main-1": "101", "main-3": "103"})
            },
            "other tracked": {"preview": preview_for("main", {**IDS, "main-2": "999"})},
        }
        for name, extra in cases.items():
            plan = _plan(
                tmp_path / name.replace(" ", "-"), **common, **join_main(), **extra
            )
            assert codes(plan).count("RI006") == 1, name
        other = make_ledger(
            main_1=ledger_entry("main-1"),
            main_2=ledger_entry("main-2", instanceId="999"),
        )
        plan = _plan(
            tmp_path / "ledger", ledger=other, reports=reports, **join_main("main-2", 2)
        )
        assert any(
            f["code"] == "RI006" and "ledger" in f["message"] for f in plan["findings"]
        )

    def test_ri006_duplicate_id_in_another_stack_file(self, tmp_path: Path) -> None:
        """B9: main-2 importId set to rehearsal-1's id is refused."""
        ledger, reports = verified_main1()
        plan = _plan(
            tmp_path,
            ledger=ledger,
            reports=reports,
            preview=preview_for("main", {**IDS, "main-2": "104"}),
            **join_main(node_overrides={"main-2": {"importId": "104"}}),
        )
        assert any(
            f["code"] == "RI006" and "rehearsal/rehearsal-1" in f["message"]
            for f in plan["findings"]
        )

    def test_ri006_the_ledger_instance_id_may_match(self, tmp_path: Path) -> None:
        """RI006 positive: the same instance in the ledger and the config passes."""
        e1, e2 = ledger_entry("main-1"), ledger_entry("main-2", role="join")
        plan = _plan(
            tmp_path,
            ledger=make_ledger(main_1=e1, main_2=e2),
            reports={"main-1": done_report("main-1", e1)},
            **join_main("main-2", 2),
        )
        assert "RI006" not in codes(plan)

    def test_ri007_image_resolution(self, tmp_path: Path) -> None:
        """RI007: zero or several images refuse; exactly one resolves."""
        none = _plan(tmp_path / "a", images=[], **init_main1())
        assert "RI007" in codes(none) and none["pending"][0]["imageId"] is None
        fuzzy = [{"imageId": "x", "name": "ubuntu-24.04-minimal"}]
        assert "RI007" in codes(_plan(tmp_path / "b", images=fuzzy, **init_main1()))
        two = [
            {"imageId": "x", "name": "ubuntu-24.04"},
            {"imageId": "y", "name": "ubuntu-24.04"},
        ]
        assert "RI007" in codes(_plan(tmp_path / "c", images=two, **init_main1()))
        noid = [{"name": "ubuntu-24.04"}]
        assert "RI007" in codes(_plan(tmp_path / "d", images=noid, **init_main1()))
        unset = _plan(
            tmp_path / "e", main_extra={"contabo-clusters:image": None}, **init_main1()
        )
        assert "RI007" in codes(unset)

    def test_ri007_duplicate_listing_of_one_image_is_one_image(
        self, tmp_path: Path
    ) -> None:
        """RI007 positive: the same imageId listed twice still resolves."""
        twice = [{"imageId": IMAGE_ID, "name": "ubuntu-24.04"}] * 2
        assert _plan(tmp_path, images=twice, **init_main1())["findings"] == []

    def test_ri008_config_bucket(self, tmp_path: Path) -> None:
        """RI008 (config part): the etcd bucket must be set."""
        missing = _plan(
            tmp_path / "a",
            main_extra={"contabo-clusters:etcdS3Bucket": None},
            **init_main1(),
        )
        placeholder = _plan(
            tmp_path / "b",
            main_extra={"contabo-clusters:etcdS3Bucket": "REPLACE_WITH_BUCKET"},
            **init_main1(),
        )
        assert "RI008" in codes(missing) and "RI008" in codes(placeholder)

    def test_ri010_sealing_fingerprint_placeholder(self, tmp_path: Path) -> None:
        """RI010: a placeholder or missing fingerprint blocks a pending reinstall."""
        for index, value in enumerate(("REPLACE_WITH_SEALING_KEY_SHA256", None)):
            extra = {"contabo-clusters:sealingCertSha256": value}
            plan = _plan(tmp_path / str(index), main_extra=extra, **init_main1())
            assert "RI010" in codes(plan)

    def test_ri011_label_absent(self, tmp_path: Path) -> None:
        """RI011: without the label every pending plan is refused."""
        plan = _plan(tmp_path, ack=False, **init_main1())
        assert codes(plan) == ["RI011"] and ri.blocking(plan)

    def test_ri012_node_cidrs(self, tmp_path: Path) -> None:
        """RI012: wrong, short, missing or malformed committed lists are refused."""
        for index, cidrs in enumerate(([], CIDRS[:3], [*CIDRS, "203.0.113.1/32"])):
            plan = _plan(tmp_path / str(index), cidrs=cidrs, **init_main1())
            assert "RI012" in codes(plan)
        broken = tmp_path / "broken"
        write_stack_files(broken, **init_main1())
        values = broken / "platform" / "tenancy" / "values.yaml"
        for text in ("{", "[]", json.dumps({"cluster": {"nodeCidrs": "x"}}), None):
            if text is None:
                values.unlink()
            else:
                values.write_text(text)
            inputs = replace(
                build_inputs(tmp_path / "unused", **init_main1()), root=broken
            )
            assert "RI012" in codes(ri.build_plan(inputs))

    def test_ri013_pin_findings_and_unreadable_pin(
        self, tmp_path: Path, cloud: FakeCloudInit
    ) -> None:
        """RI013: each pin message is a finding; an unreadable pin still plans."""
        cloud.pin_messages = ["pin differs from the k3d tag"]
        assert "RI013" in codes(_plan(tmp_path / "a", **init_main1()))
        cloud.pin_messages = []
        cloud.pin_error = ValueError("bad pin")
        plan = _plan(tmp_path / "b", **init_main1())
        assert plan["pending"][0]["k3sVersion"] is None

    def test_ri014_peers(self, tmp_path: Path) -> None:
        """RI014: every node of the stack needs address, public key and live IPv4."""
        cases = {
            "placeholder": {
                "node_overrides": {
                    "main-3": {"wireguardPublicKey": "REPLACE_WITH_WG_PUBLIC_KEY"}
                }
            },
            "no key": {"node_overrides": {"main-3": {"wireguardPublicKey": None}}},
            "no address": {"node_overrides": {"main-3": {"wireguardIp": None}}},
            "no ipv4": {"instances": discover_doc(drop=("103",))},
        }
        for name, extra in cases.items():
            plan = _plan(tmp_path / name.replace(" ", "-"), **init_main1(**extra))
            assert [f["node"] for f in plan["findings"] if f["code"] == "RI014"] == [
                "main-3"
            ], name

    def test_ri014_no_ip_when_the_discover_entry_has_none(self, tmp_path: Path) -> None:
        """RI014: a live server without an IPv4 cannot be a peer."""
        instances = {
            "data": [{"instanceId": "101", "ipv4": None}, *discover_doc()["data"][1:]]
        }
        plan = _plan(tmp_path, instances=instances, **init_main1())
        assert "RI014" in codes(plan)

    def test_ri015_intent_and_failed_at_the_configured_generation(
        self, tmp_path: Path
    ) -> None:
        """RI015: intent or failed at the configured generation; accepted is fine."""
        for status, expected in (
            ("intent", True),
            ("failed", True),
            ("accepted", False),
        ):
            ledger = make_ledger(main_1=ledger_entry("main-1", status=status))
            plan = _plan(tmp_path / status, ledger=ledger, **init_main1())
            assert ("RI015" in codes(plan)) is expected, status
            assert plan["pending"] == []
            assert not ri.blocking(plan)

    def test_ri015_blocks_a_pending_node_elsewhere(self, tmp_path: Path) -> None:
        """RI015 plus a pending node: the plan blocks."""
        ledger = make_ledger(main_1=ledger_entry("main-1", status="intent"))
        main = {
            "main_reinstall": {
                "main-1": {"generation": 1, "role": "init"},
                "main-3": {"generation": 1, "role": "join"},
            }
        }
        plan = _plan(tmp_path, ledger=ledger, **main)
        assert "RI015" in codes(plan) and ri.blocking(plan)

    def test_ri015_bump_clears_it(self, tmp_path: Path) -> None:
        """RI015 negative: generation + 1 re-inits an intent node."""
        ledger = make_ledger(main_1=ledger_entry("main-1", status="intent"))
        main = {"main_reinstall": {"main-1": {"generation": 2, "role": "init"}}}
        plan = _plan(tmp_path, ledger=ledger, **main)
        assert plan["findings"] == []

    def test_ri016_pin_differs_from_a_verified_peer(self, tmp_path: Path) -> None:
        """B12: join is refused when a verified peer runs another version."""
        entry = ledger_entry("main-1", k3sVersion="v1.33.0+k3s1")
        report = done_report("main-1", entry)
        plan = _plan(
            tmp_path,
            ledger=make_ledger(main_1=entry),
            reports={"main-1": report},
            **join_main(),
        )
        assert codes(plan) == ["RI016"]
        assert "v1.33.0+k3s1" in plan["findings"][0]["message"]

    @pytest.mark.parametrize(("done", "found"), [(True, []), (False, ["RI016"])])
    def test_ri016_reads_the_record_of_upgrades(
        self, tmp_path: Path, done: bool, found: list[str]
    ) -> None:
        """S29.5: a server may join after an upgrade that prod is done with."""
        old = "v1.33.9+k3s1"
        day = datetime.date(2026, 12, 1)
        prod = {"start": day, "snapshot": "pre-upgrade-main-1-1"}
        upgrade = {
            "version": PIN,
            "test": {"done": datetime.date(2026, 11, 1)},
            "prod": {**prod, "done": day} if done else prod,
        }
        entry = ledger_entry("main-1", k3sVersion=old)
        inputs = build_inputs(
            tmp_path,
            ledger=make_ledger(main_1=entry),
            reports={"main-1": done_report("main-1", entry)},
            **join_main(),
        )
        record = inputs.root / "platform/k3s-upgrades.yaml"
        record.parent.mkdir(parents=True, exist_ok=True)
        pin = inputs.root / "pulumi/clusters/k3s-pin.json"
        pin.write_text(json.dumps({"version": PIN, "url": "u", "sha256": "s"}))
        text = {"checked": day, "start": old, "minors": {"1.34": day}}
        record.write_text(yaml.safe_dump({**text, "upgrades": [upgrade]}))
        assert codes(ri.build_plan(inputs)) == found

    def test_ri017_former_member_needs_the_removal_acknowledgement(
        self, tmp_path: Path
    ) -> None:
        """RI017: a join of a node with an accepted generation needs the ack."""
        first = ledger_entry("main-1")
        second = ledger_entry("main-2", role="join")
        ledger = make_ledger(main_1=first, main_2=second)
        reports = {"main-1": done_report("main-1", first)}
        plan = _plan(
            tmp_path / "no",
            ledger=ledger,
            reports=reports,
            **join_main("main-2", 2),
        )
        assert codes(plan) == ["RI017"]
        assert "kubectl delete node" in plan["findings"][0]["message"]
        acked = {
            "main-2": {"generation": 2, "role": "join", "previousMemberRemoved": 2}
        }
        plan = _plan(
            tmp_path / "yes", ledger=ledger, reports=reports, main_reinstall=acked
        )
        assert plan["findings"] == []

    def test_ri017_not_for_a_first_join_or_a_never_member_failure(
        self, tmp_path: Path
    ) -> None:
        """RI017 negative: no entry, or a failure with no acceptance or intent."""
        ledger, reports = verified_main1()
        plan = _plan(tmp_path, ledger=ledger, reports=reports, **join_main())
        assert "RI017" not in codes(plan)
        failed = ledger_entry("main-2", role="join", status="failed")
        both = make_ledger(main_1=ledger.nodes["main-1"], main_2=failed)
        plan = _plan(
            tmp_path / "failed", ledger=both, reports=reports, **join_main("main-2", 2)
        )
        assert "RI017" not in codes(plan)
        explicit = {**failed, "memberGeneration": None}
        both = make_ledger(main_1=ledger.nodes["main-1"], main_2=explicit)
        plan = _plan(
            tmp_path / "null", ledger=both, reports=reports, **join_main("main-2", 2)
        )
        assert "RI017" not in codes(plan)

    @pytest.mark.parametrize(
        "extra",
        [
            {"status": "failed", "memberGeneration": 1},
            {"status": "intent"},
            {"status": "failed", "memberGeneration": 2},
        ],
    )
    def test_ri017_sticky_membership_survives_later_entries(
        self, tmp_path: Path, extra: dict[str, Any]
    ) -> None:
        """RI017: a later failed or intent entry does not hide earlier membership."""
        first = ledger_entry("main-1")
        later = {**ledger_entry("main-2", generation=2, role="join"), **extra}
        ledger = make_ledger(main_1=first, main_2=later)
        reports = {"main-1": done_report("main-1", first)}
        plan = _plan(tmp_path, ledger=ledger, reports=reports, **join_main("main-2", 3))
        assert "RI017" in codes(plan)

    def test_ri017_a_stale_acknowledgement_does_not_count(self, tmp_path: Path) -> None:
        """RI017: the ack must equal the node's current generation."""
        first = ledger_entry("main-1")
        second = ledger_entry("main-2", generation=2, role="join")
        ledger = make_ledger(main_1=first, main_2=second)
        reports = {"main-1": done_report("main-1", first)}
        stale = {
            "main-2": {"generation": 3, "role": "join", "previousMemberRemoved": 2}
        }
        plan = _plan(tmp_path, ledger=ledger, reports=reports, main_reinstall=stale)
        assert "RI017" in codes(plan)
        fresh = {
            "main-2": {"generation": 3, "role": "join", "previousMemberRemoved": 3}
        }
        plan = _plan(
            tmp_path / "ok", ledger=ledger, reports=reports, main_reinstall=fresh
        )
        assert plan["findings"] == []

    def test_ri016_pin_matches(self, tmp_path: Path) -> None:
        """B12 positive: a peer on the pinned version allows the join."""
        ledger, reports = verified_main1()
        assert (
            _plan(tmp_path, ledger=ledger, reports=reports, **join_main())["findings"]
            == []
        )

    def test_ri009_network_seam_missing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """RI009: a missing S1.3 module refuses with `network-seam-missing`."""
        monkeypatch.setattr(ri, "load_network_module", lambda: None)
        plan = _plan(tmp_path, **init_main1())
        assert plan["findings"] == [
            {"code": "RI009", "node": "", "message": "network-seam-missing"}
        ]


def test_load_network_module_finds_or_misses_the_seam(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The seam is an optional module found by name."""
    monkeypatch.setattr(ri.importlib.util, "find_spec", lambda name: None)
    assert ri.load_network_module() is None
    fake = SimpleNamespace(node_network=lambda *a: {})
    monkeypatch.setitem(sys.modules, "contabo_node_network", fake)
    monkeypatch.setattr(ri.importlib.util, "find_spec", lambda name: object())
    assert ri.load_network_module() is fake


# ------------------------------------------------------------ apply: preparation


def test_required_env_depends_on_the_role() -> None:
    """RI008 names: init needs the sealing and Argo CD inputs, join does not."""
    join = ri.required_env("join", "main-2")
    init = ri.required_env("init", "main-2")
    assert "CONTABO_WG_PRIVATE_KEY_MAIN_2" in join and "K3S_SEALING_KEY_PEM" not in join
    assert set(join) < set(init) and "ARGOCD_GITHUB_APP_PRIVATE_KEY" in init
    assert ri.missing_env({"A": "x", "B": ""}, ["B", "A", "C"]) == ["B", "C"]
    assert ri.secret_values({"A": "x", "B": ""}, ["A", "B", "C"]) == ("x",)


def test_sealing_fingerprint_of_a_certificate() -> None:
    """The fingerprint is the SHA-256 of the DER; garbage gives None."""
    assert ri.sealing_fingerprint(CERT_PEM) == FINGERPRINT
    assert ri.sealing_fingerprint("not a pem") is None


def _entry(node: str = "main-1", role: str = "init", **kw: Any) -> dict[str, Any]:
    """Return a plan entry."""
    entry = {
        "node": node,
        "instanceId": IDS[node],
        "generation": 1,
        "role": role,
        "joinServer": "10.89.0.1" if role == "join" else None,
        "imageId": IMAGE_ID,
        "k3sVersion": PIN,
        "publicIpv4": IPS[IDS[node]],
    }
    entry.update(kw)
    return entry


def test_apply_env_findings_pass_with_a_complete_environment(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """The seam gets the stack, node, environment and all peers."""
    inputs = build_inputs(tmp_path, **init_main1())
    network, findings = ri.apply_env_findings(inputs, _entry(), env_for())
    assert findings == [] and network is not None and network["interface"] == "wg0"
    stack_name, node, _environ, peers = seam.calls[0]
    assert (stack_name, node) == ("main", "main-1")
    assert peers["main-2"] == {
        "publicIpv4": "192.0.2.2",
        "wireguardIp": "10.89.0.2",
        "publicKey": WG_KEY,
    }
    assert sorted(peers) == ["main-1", "main-2", "main-3"]


def test_apply_env_findings_ri008_names_only(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """RI008 lists the missing names and never a value."""
    inputs = build_inputs(tmp_path, **init_main1())
    environ = env_for(K3S_CLUSTER_TOKEN=None, ARGOCD_GITHUB_APP_ID="")
    _network, findings = ri.apply_env_findings(inputs, _entry(), environ)
    message = next(m for c, _n, m in findings if c == "RI008")
    assert "K3S_CLUSTER_TOKEN" in message and "ARGOCD_GITHUB_APP_ID" in message
    assert all(value not in message for value in SENTINELS)


def test_apply_env_findings_join_needs_no_sealing_inputs(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """A join passes with only the common inputs and its own wireguard key."""
    inputs = build_inputs(tmp_path, **join_main())
    environ = {
        k: v
        for k, v in env_for("main-2").items()
        if not k.startswith(("K3S_SEALING", "ARGOCD"))
    }
    _network, findings = ri.apply_env_findings(
        inputs, _entry("main-2", "join"), environ
    )
    assert findings == []


def test_apply_env_findings_ri008_the_wireguard_key_is_required(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """RI008 includes the node's own CONTABO_WG_PRIVATE_KEY_<NODE>."""
    inputs = build_inputs(tmp_path, **init_main1())
    environ = env_for(CONTABO_WG_PRIVATE_KEY_MAIN_1=None)
    _network, findings = ri.apply_env_findings(inputs, _entry(), environ)
    assert any("CONTABO_WG_PRIVATE_KEY_MAIN_1" in m for _c, _n, m in findings)


def test_apply_env_findings_ri009_seam_failures(
    tmp_path: Path,
    cloud: FakeCloudInit,
    seam: FakeSeam,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """RI009: an absent seam, a raising seam and an unusable result all refuse."""
    inputs = build_inputs(tmp_path, **init_main1())
    seam.error = KeyError(S_WG)
    _n, raised = ri.apply_env_findings(inputs, _entry(), env_for())
    assert raised == [("RI009", "main-1", "the network seam failed: KeyError")]
    assert S_WG not in str(raised)
    seam.error, seam.result = None, {"files": []}
    assert ri.apply_env_findings(inputs, _entry(), env_for())[1][0][0] == "RI009"
    seam.result = [1]
    assert ri.apply_env_findings(inputs, _entry(), env_for())[1][0][0] == "RI009"
    monkeypatch.setattr(ri, "load_network_module", lambda: None)
    assert ri.apply_env_findings(inputs, _entry(), env_for())[1] == [
        ("RI009", "main-1", "network-seam-missing")
    ]


def test_apply_env_findings_ri010_certificate_mismatch(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """RI010: a certificate that does not match the reviewed fingerprint refuses."""
    inputs = build_inputs(tmp_path, **init_main1())
    other = ssl.DER_cert_to_PEM_cert(b"another certificate")
    for pem in (other, "garbage"):
        _n, findings = ri.apply_env_findings(
            inputs, _entry(), env_for(K3S_SEALING_CERT_PEM=pem)
        )
        assert [c for c, _n2, _m in findings] == ["RI010"]
    # A join node does not carry the certificate, so the check does not apply.
    inputs = build_inputs(tmp_path / "j", **join_main())
    environ = env_for("main-2", K3S_SEALING_CERT_PEM=other)
    assert ri.apply_env_findings(inputs, _entry("main-2", "join"), environ)[1] == []


def test_apply_env_findings_ri010_key_does_not_match_the_certificate(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """RI010: a key of another pair, or an unparsable key, refuses; no value printed."""
    inputs = build_inputs(tmp_path, **init_main1())
    _other_cert, other_key = make_pair()
    truncated = S_SEALING_KEY[:60]
    for key in (other_key, "not a key", truncated):
        _n, findings = ri.apply_env_findings(
            inputs, _entry(), env_for(K3S_SEALING_KEY_PEM=key)
        )
        assert [(c, m) for c, _n2, m in findings] == [
            ("RI010", "the sealing key does not match the sealing certificate")
        ]
        assert key not in str(findings) and CERT_PEM not in str(findings)
    assert ri.sealing_key_matches(CERT_PEM, S_SEALING_KEY)
    assert not ri.sealing_key_matches(CERT_PEM, "")
    # A missing certificate is RI008's finding, not RI010's.
    _n, missing = ri.apply_env_findings(
        inputs, _entry(), env_for(K3S_SEALING_CERT_PEM=None)
    )
    assert [c for c, _n2, _m in missing] == ["RI008"]


def test_sealing_fingerprint_takes_the_first_certificate_block() -> None:
    """RI010: leading whitespace or a bundle gives the node's fingerprint."""
    other_cert, _other_key = make_pair()
    assert ri.sealing_fingerprint("\n  \t" + CERT_PEM) == FINGERPRINT
    assert ri.sealing_fingerprint("note\n" + CERT_PEM + other_cert) == FINGERPRINT
    assert ri.sealing_fingerprint(CERT_PEM.replace("MI", "!!", 1)) is None
    assert ri.sealing_key_matches("\n" + CERT_PEM + other_cert, S_SEALING_KEY)
    assert not ri.sealing_key_matches("no certificate", S_SEALING_KEY)


def test_bootstrap_object_holds_secrets_only_for_the_role(cloud: FakeCloudInit) -> None:
    """Section 12: init carries sealing and Argo CD credentials, join carries null."""
    network = {"files": [], "units": [], "mask": [], "interface": "wg0"}
    init = ri.bootstrap_object(_entry(), "main", network, env_for())
    assert init["sealing"] == {"cert": CERT_PEM, "key": S_SEALING_KEY}
    assert init["argocdGithubApp"] == {
        "appId": S_APP_ID,
        "installationId": S_APP_INSTALL,
        "privateKey": S_APP_KEY,
    }
    assert init["k3s"]["token"] == S_TOKEN and init["schema"] == 1
    join = ri.bootstrap_object(
        _entry("main-2", "join"), "main", network, env_for("main-2")
    )
    assert join["sealing"] is None and join["argocdGithubApp"] is None
    assert join["network"] == network and join["role"] == "join"


# ------------------------------------------------------------------ apply: run


@dataclass
class Rig:
    """One apply scenario with its world, clients and captured output."""

    world: World
    ctx: ri.ApplyContext
    inputs: ri.PlanInputs
    approved: dict[str, Any]
    out: list[str]

    def run(self) -> int:
        """Run apply and return its exit code."""
        return ri.apply_plan(self.ctx, self.inputs, self.approved)

    @property
    def text(self) -> str:
        """Return everything the helper printed."""
        return "\n".join(self.out)

    def ledger(self) -> dict[str, Any]:
        """Return the stored ledger document."""
        return json.loads(self.world.objects[ri.ledger_key(self.inputs.stack)][0])


def make_rig(
    tmp_path: Path,
    cloud: FakeCloudInit,
    node: str = "main-1",
    role: str = "init",
    environ: dict[str, str] | None = None,
    ack: bool = True,
    ledger: ri.Ledger | None = None,
    reports: dict[str, Any] | None = None,
    **stack_files: Any,
) -> Rig:
    """Build a rig whose approved plan equals the live plan."""
    stack_name = "main" if node.startswith("main") else "rehearsal"
    if node.startswith("main"):
        stack_files.setdefault(
            "main_reinstall", {node: {"generation": 1, "role": role}}
        )
    else:
        stack_files.setdefault("rehearsal_reinstall", {"generation": 1, "role": role})
    inputs = build_inputs(
        tmp_path,
        stack_name=stack_name,
        ack=ack,
        ledger=ledger,
        reports=reports,
        **stack_files,
    )
    world = World()
    client = ri.ContaboReinstallClient(stack.credentials_from_env(env_for()), world)
    r2 = ri.R2Client(ACCOUNT, S_R2_ID, S_R2_SECRET, world, lambda: NOW)
    if ledger is not None:
        world.put_json(ri.ledger_key(stack_name), ledger.document())
        inputs = replace(inputs, ledger=ri.read_ledger(r2, stack_name))
    environ = env_for(node) if environ is None else environ
    out: list[str] = []
    ctx = ri.ApplyContext(
        r2,
        client,
        environ,
        lambda: NOW,
        ri.scan_secrets(environ),
        out.append,
        REVISION,
        world,
    )
    approved = ri.build_plan(replace(inputs, destructive_ack=True))
    return Rig(world, ctx, inputs, approved, out)


@pytest.fixture
def rig(tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam) -> Rig:
    """Return a main-1 init rig with a fake renderer and seam."""
    return make_rig(tmp_path, cloud)


def test_apply_reinstalls_in_two_phases(rig: Rig, cloud: FakeCloudInit) -> None:
    """B3 and B8: leftovers, object, intent, one Contabo PUT, accepted."""
    stale = "contabo-bootstrap-objects/main/main-1/" + "0" * 32 + ".json"
    rig.world.put_json(stale, {})
    rig.world.put_json(
        "contabo-bootstrap-objects/main/main-2/" + "1" * 32 + ".json", {}
    )
    assert rig.run() == 0
    kinds = [(e[0], e[1]) for e in rig.world.events if e[1] in ("PUT", "DELETE")]
    assert kinds == [
        ("r2", "PUT"),
        ("r2", "DELETE"),
        ("r2", "PUT"),
        ("contabo", "PUT"),
        ("r2", "PUT"),
    ]
    assert stale not in rig.world.objects
    assert any("main-2" in key for key in rig.world.objects)  # other nodes untouched
    assert [e for e in rig.world.events if e[0] == "contabo"] == [
        ("contabo", "PUT", "101")
    ]
    assert rig.world.contabo_bodies[0]["imageId"] == IMAGE_ID
    assert "sshKeys" not in rig.world.contabo_bodies[0]
    entry = rig.ledger()["nodes"]["main-1"]
    assert entry["status"] == "accepted" and entry["generation"] == 1
    assert entry["role"] == "init" and entry["instanceId"] == "101"
    assert entry["k3sVersion"] == PIN and entry["updatedAt"] == "2026-12-21T10:00:00Z"
    assert entry["objectKey"] in rig.world.objects
    assert entry["objectKey"] in rig.text
    assert "accepted main-1 generation 1" in rig.text


def test_apply_writes_the_bootstrap_object_and_clean_user_data(
    rig: Rig, cloud: FakeCloudInit
) -> None:
    """The object holds the secrets and its hash; the user data holds none."""
    assert rig.run() == 0
    key = rig.ledger()["nodes"]["main-1"]["objectKey"]
    body = rig.world.objects[key][0]
    document = json.loads(body)
    assert document["k3s"]["token"] == S_TOKEN
    assert document["network"]["files"][0]["content"] == S_WG
    user_data = rig.world.contabo_bodies[0]["userData"]
    assert all(value not in user_data for value in SENTINELS if value != S_R2_ID)
    spec, urls = cloud.rendered[0]
    assert urls.object_sha256 == hashlib.sha256(body).hexdigest()
    assert urls.nonce == ri.nonce_of(key)
    assert (spec.stack, spec.env, spec.node, spec.generation, spec.role) == (
        "main",
        "prod",
        "main-1",
        1,
        "init",
    )
    assert (spec.wireguard_ip, spec.join_server) == ("10.89.0.1", None)
    assert spec.etcd_s3_endpoint == f"{ACCOUNT}.r2.cloudflarestorage.com"
    assert (spec.etcd_s3_bucket, spec.sealing_fingerprint) == (
        "backups-etcd",
        FINGERPRINT,
    )
    assert spec.repo_url == ri.REPO_URL and spec.k3s.version == PIN
    scanned_user_data, scanned_secrets = cloud.scanned[0]
    assert scanned_user_data == user_data and S_TOKEN in scanned_secrets


def test_apply_presigns_the_three_urls_with_the_agreed_expiry(
    rig: Rig, cloud: FakeCloudInit
) -> None:
    """GET and DELETE live 3600 s; the done PUT lives 604800 s for the done key."""
    assert rig.run() == 0
    _spec, urls = cloud.rendered[0]
    key = rig.ledger()["nodes"]["main-1"]["objectKey"]

    def parse(url: str) -> tuple[str, dict[str, list[str]]]:
        parts = urllib.parse.urlsplit(url)
        return parts.path, urllib.parse.parse_qs(parts.query)

    for url, path, expires in (
        (urls.get_url, f"/vilnacrm-pulumi-state/{key}", "3600"),
        (urls.delete_url, f"/vilnacrm-pulumi-state/{key}", "3600"),
        (urls.done_url, f"/vilnacrm-pulumi-state/{ri.done_key(key)}", "604800"),
    ):
        found_path, query = parse(url)
        assert found_path == path and query["X-Amz-Expires"] == [expires]
    assert len({urls.get_url, urls.delete_url, urls.done_url}) == 3


def test_apply_prints_no_secret_url_or_user_data(
    rig: Rig, capsys: pytest.CaptureFixture[str]
) -> None:
    """B5: node, id, generation and object key only; no URL, signature or secret."""
    assert rig.run() == 0
    text = rig.text + capsys.readouterr().out
    for forbidden in (*SENTINELS, "X-Amz", "https://", "#cloud-config"):
        assert forbidden not in text


def test_apply_sends_ssh_key_ids_when_configured(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """The break-glass secret ids travel as `sshKeys`."""
    rig = make_rig(
        tmp_path, cloud, main_extra={"contabo-clusters:sshKeySecretIds": [12, 34]}
    )
    assert rig.run() == 0
    assert rig.world.contabo_bodies[0]["sshKeys"] == [12, 34]


def test_apply_join_object_has_no_sealing_or_argocd(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """A join reinstall uploads a bootstrap object without init-only secrets."""
    ledger, reports = verified_main1()
    environ = {
        k: v
        for k, v in env_for("main-2").items()
        if not k.startswith(("K3S_SEALING", "ARGOCD"))
    }
    rig = make_rig(
        tmp_path, cloud, "main-2", "join", environ, ledger=ledger, reports=reports
    )
    assert rig.run() == 0
    key = rig.ledger()["nodes"]["main-2"]["objectKey"]
    document = json.loads(rig.world.objects[key][0])
    assert document["sealing"] is None and document["argocdGithubApp"] is None
    assert cloud.rendered[0][0].join_server == "10.89.0.1"
    assert set(rig.ledger()["nodes"]) == {"main-1", "main-2"}


def test_apply_rehearsal_uses_the_test_environment(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """The rehearsal stack renders for the `test` environment."""
    rig = make_rig(tmp_path, cloud, "rehearsal-1")
    assert rig.run() == 0
    assert cloud.rendered[0][0].env == "test"
    assert ri.ledger_key("rehearsal") in rig.world.objects


@pytest.mark.parametrize("status", [400, 403, 404, 422])
def test_apply_definite_rejection_marks_failed_and_removes_the_object(
    rig: Rig, status: int
) -> None:
    """B3 and B8: a 4xx leaves status failed, deletes the object and exits 1."""
    rig.world.put_results.append((status, {"message": "no"}))
    assert rig.run() == 1
    entry = rig.ledger()["nodes"]["main-1"]
    assert entry["status"] == "failed"
    assert entry["objectKey"] not in rig.world.objects
    assert f"HTTP {status}" in rig.text


@pytest.mark.parametrize(
    "result",
    [
        (500, {}),
        (502, None),
        (200, {"data": []}),
        (200, {"data": [{"instanceId": 999}]}),
        (200, "text"),
        (200, None),
        (302, {}),
    ],
)
def test_apply_unconfirmed_outcome_keeps_intent(rig: Rig, result: Any) -> None:
    """B8: 5xx and 200 without the matching instance leave intent and the object."""
    rig.world.put_results.append(result)
    assert rig.run() == 1
    entry = rig.ledger()["nodes"]["main-1"]
    assert entry["status"] == "intent"
    assert entry["objectKey"] in rig.world.objects
    assert "ledger keeps status intent" in rig.text


def test_apply_network_error_keeps_intent(rig: Rig) -> None:
    """B8: a network error during the Contabo call leaves intent and exits 1."""
    rig.world.put_results.append(urllib.error.URLError("boom"))
    assert rig.run() == 1
    assert rig.ledger()["nodes"]["main-1"]["status"] == "intent"
    assert "outcome unknown" in rig.text and "URLError" in rig.text


def test_apply_retries_the_reinstall_once_on_an_expired_token(rig: Rig) -> None:
    """A 401 refreshes the token and repeats the PUT once."""
    rig.world.put_results.append((401, {}))
    assert rig.run() == 0
    assert [e for e in rig.world.events if e[0] == "contabo"] == [
        ("contabo", "PUT", "101")
    ] * 2


@pytest.mark.parametrize(
    "failure",
    [
        urllib.error.URLError("down"),
        TimeoutError("slow"),
        OSError("reset"),
        http.client.IncompleteRead(b"x"),
        http.client.BadStatusLine("x"),
        "http401",
    ],
)
def test_apply_401_then_failing_token_refresh_discards_the_object(
    rig: Rig, failure: Any
) -> None:
    """A 401 whose retry token fetch fails: exit 1, failed, own object deleted."""
    rig.world.put_results.append((401, {}))
    original = rig.world.hooks.copy()

    def break_token(request: urllib.request.Request, host: str, path: str) -> Any:
        if host == "auth.contabo.com" and rig.world.events[-1][:2] == (
            "contabo",
            "PUT",
        ):
            if failure == "http401":
                raise urllib.error.HTTPError(request.full_url, 401, "no", {}, None)  # type: ignore[arg-type]
            raise failure
        return None

    rig.world.hooks[:] = [*original, break_token]
    assert rig.run() == 1
    entry = rig.ledger()["nodes"]["main-1"]
    assert entry["status"] == "failed"
    assert entry["memberGeneration"] is None
    assert entry["objectKey"] not in rig.world.objects
    assert [e for e in rig.world.events if e[0] == "contabo"] == [
        ("contabo", "PUT", "101")
    ]
    assert "rejected main-1: the Contabo token refresh failed" in rig.text


def test_apply_accepted_entry_records_the_member_generation(rig: Rig) -> None:
    """The accepted entry carries memberGeneration; a failed rewrite keeps it."""
    assert rig.run() == 0
    assert rig.ledger()["nodes"]["main-1"]["memberGeneration"] == 1


def test_a_valid_member_generation_is_accepted() -> None:
    """Absent, None and an int of at least 1 are valid ledger fields."""
    for extra in ({}, {"memberGeneration": None}, {"memberGeneration": 3}):
        entry = {**ledger_entry("main-1"), **extra}
        assert ri._entry_problem("main-1", entry) is None
    bad = {**ledger_entry("main-1"), "memberGeneration": "x"}
    assert "memberGeneration" in str(ri._entry_problem("main-1", bad))


def test_a_rejection_of_a_never_joined_node_does_not_make_it_a_member(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """Low A: HTTP 4xx at generation 1 leaves no membership, so gen 2 has no RI017."""
    rig = make_rig(tmp_path / "a", cloud)
    rig.world.put_results.append((400, {}))
    assert rig.run() == 1
    entry = rig.ledger()["nodes"]["main-1"]
    assert entry["status"] == "failed" and entry["memberGeneration"] is None
    ledger = ri.parse_ledger(rig.ledger(), "main")
    plan = _plan(
        tmp_path / "b",
        ledger=ledger,
        main_reinstall={"main-1": {"generation": 2, "role": "init"}},
    )
    assert "RI017" not in codes(plan)


def test_a_rejection_of_a_former_member_keeps_its_membership(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """Low A: accepted at gen 1, rejected at gen 2 keeps memberGeneration 1."""
    first = ledger_entry("main-1")
    second = ledger_entry("main-2", role="join")
    ledger = make_ledger(main_1=first, main_2=second)
    reports = {"main-1": done_report("main-1", first)}
    ack = {"main-2": {"generation": 2, "role": "join", "previousMemberRemoved": 2}}
    rig = make_rig(
        tmp_path / "a",
        cloud,
        "main-2",
        "join",
        ledger=ledger,
        reports=reports,
        main_reinstall=ack,
    )
    rig.world.put_results.append((400, {}))
    assert rig.run() == 1
    entry = rig.ledger()["nodes"]["main-2"]
    assert entry["status"] == "failed" and entry["memberGeneration"] == 1
    plan = _plan(
        tmp_path / "b",
        ledger=ri.parse_ledger(rig.ledger(), "main"),
        reports=reports,
        main_reinstall={"main-2": {"generation": 3, "role": "join"}},
    )
    assert "RI017" in codes(plan)


def test_entry_record_member_generation_is_sticky() -> None:
    """Intent and accepted raise memberGeneration; failed and legacy keep it."""
    clock = lambda: datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)  # noqa: E731
    entry = {
        "generation": 3,
        "role": "join",
        "instanceId": "1",
        "imageId": "i",
        "k3sVersion": "v",
    }

    def record(status: str, previous: dict[str, Any] | None) -> Any:
        return ri._entry_record(entry, status, "k", clock, previous)["memberGeneration"]

    base = {"generation": 2, "status": "accepted"}
    assert record("failed", None) is None
    assert record("failed", {**base, "memberGeneration": None}) is None
    assert record("failed", base) == 2
    assert record("failed", {**base, "memberGeneration": 5}) == 5
    assert record("intent", base) == 3
    assert record("accepted", {**base, "memberGeneration": 5}) == 5
    assert record("accepted", {**base, "status": "failed"}) == 3
    assert ri.member_generation({"generation": 4, "status": "intent"}) == 4
    assert ri.member_generation({"generation": 4, "status": "failed"}) is None


def test_apply_ledger_write_failure_after_the_put_keeps_intent(rig: Rig) -> None:
    """B8: the final ledger write fails after Contabo accepted: exit 1, intent stays."""
    state = {"puts": 0}

    def fail_second_ledger_put(
        request: urllib.request.Request, host: str, path: str
    ) -> Any:
        if request.get_method() == "PUT" and path.endswith(
            "contabo-reinstall/main.json"
        ):
            state["puts"] += 1
            if state["puts"] == 2:
                return FakeResponse(500)
        return None

    rig.world.hooks.append(fail_second_ledger_put)
    assert rig.run() == 1
    assert rig.ledger()["nodes"]["main-1"]["status"] == "intent"
    assert "ledger write of status accepted failed" in rig.text
    assert "generation bump" in rig.text


def test_apply_failed_write_after_a_rejection_still_exits_1(rig: Rig) -> None:
    """A rejected reinstall whose `failed` record cannot be written still exits 1."""
    rig.world.put_results.append((400, {}))
    state = {"puts": 0}

    def fail_second_ledger_put(
        request: urllib.request.Request, host: str, path: str
    ) -> Any:
        if request.get_method() == "PUT" and path.endswith(
            "contabo-reinstall/main.json"
        ):
            state["puts"] += 1
            if state["puts"] == 2:
                return FakeResponse(412)
        return None

    rig.world.hooks.append(fail_second_ledger_put)
    assert rig.run() == 1
    assert "ledger write of status failed failed" in rig.text


def test_apply_intent_conflict_aborts_before_any_delete_or_write(rig: Rig) -> None:
    """Review 1: a 412 on the intent write deletes and writes nothing."""
    leftover = "contabo-bootstrap-objects/main/main-1/" + "0" * 32 + ".json"
    rig.world.put_json(leftover, {})
    rig.world.hooks.append(
        lambda req, host, path: (
            FakeResponse(412)
            if req.get_method() == "PUT"
            and path.endswith("contabo-reinstall/main.json")
            else None
        )
    )
    with pytest.raises(ri.LedgerConflict):
        rig.run()
    assert not [e for e in rig.world.events if e[0] == "contabo"]
    assert not rig.world.r2_events("DELETE")
    assert set(rig.world.objects) == {leftover}


def test_apply_intent_write_failure_exits_1_with_unknown_outcome(rig: Rig) -> None:
    """A 500 on the intent write exits 1 before any upload or Contabo call."""
    rig.world.hooks.append(
        lambda req, host, path: (
            FakeResponse(500)
            if req.get_method() == "PUT"
            and path.endswith("contabo-reinstall/main.json")
            else None
        )
    )
    assert rig.run() == 1
    assert "contabo reinstall failed: intent outcome unknown" in rig.text
    assert not [e for e in rig.world.events if e[0] == "contabo"]
    assert not rig.world.r2_events("DELETE")
    assert not [k for k in rig.world.objects if "contabo-bootstrap-objects" in k]


def test_cleanup_never_deletes_done_reports(rig: Rig) -> None:
    """Done reports and old-prefix keys survive the leftover cleanup."""
    done = "contabo-bootstrap/main/main-1/" + "0" * 32 + ".done.json"
    old = "contabo-bootstrap/main/main-1/" + "0" * 32 + ".json"
    leftover = "contabo-bootstrap-objects/main/main-1/" + "1" * 32 + ".json"
    for key in (done, old, leftover):
        rig.world.put_json(key, {})
    assert rig.run() == 0
    deleted = {e[2] for e in rig.world.r2_events("DELETE")}
    assert leftover in deleted
    assert done not in deleted and old not in deleted
    assert done in rig.world.objects


def test_apply_intent_precedes_cleanup_and_keeps_the_new_object(rig: Rig) -> None:
    """Review 1: intent first, leftovers deleted except the new key, then the object."""
    rig.world.put_json(
        "contabo-bootstrap-objects/main/main-1/" + "0" * 32 + ".json", {}
    )
    assert rig.run() == 0
    r2_writes = [e for e in rig.world.events if e[0] == "r2" and e[1] != "GET"]
    assert r2_writes[0][2] == "contabo-reinstall/main.json"
    assert r2_writes[1][1] == "DELETE" and r2_writes[2][1] == "PUT"
    key = rig.ledger()["nodes"]["main-1"]["objectKey"]
    assert key in rig.world.objects and r2_writes[2][2] == key


def test_apply_scan_problem_refuses_before_any_object_write(
    rig: Rig, cloud: FakeCloudInit
) -> None:
    """A user data scan problem aborts with nothing uploaded and no Contabo call."""
    cloud.scan_problems = ["token found"]
    with pytest.raises(ri.ReinstallError, match="1 problem"):
        rig.run()
    assert not rig.world.r2_events("PUT")
    assert not [e for e in rig.world.events if e[0] == "contabo"]


def test_apply_refuses_a_stale_plan(rig: Rig) -> None:
    """The recomputed plan must hash like the approved one; nothing is written."""
    rig.approved = {**rig.approved, "nodeCidrs": []}
    assert rig.run() == 2
    assert "differs from the approved plan" in rig.text
    assert not rig.world.events


def test_apply_refuses_when_the_label_was_removed(rig: Rig) -> None:
    """C3: the label is re-checked; its removal refuses before any write."""
    rig.inputs = replace(rig.inputs, destructive_ack=False)
    assert rig.run() == 2
    assert "allow-destructive-infra-change" in rig.text and not rig.world.events


def test_apply_refuses_a_plan_of_another_stack_or_schema(rig: Rig) -> None:
    """Negative: only a schema 1 plan of the same stack applies."""
    for approved in (
        {**rig.approved, "stack": "rehearsal"},
        {**rig.approved, "schema": 9},
    ):
        rig.approved = approved
        assert rig.run() == 2
    assert not rig.world.events


def test_apply_with_nothing_pending_is_a_noop(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """An approved empty plan applies nothing and exits 0."""
    ledger, reports = verified_main1()
    rig = make_rig(tmp_path, cloud, ledger=ledger, reports=reports, main_reinstall={})
    assert rig.run() == 0
    assert "no reinstall pending" in rig.text
    assert not [e for e in rig.world.events if e[1] != "GET"]


def test_apply_refuses_an_approved_plan_that_has_findings(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """A plan with findings never applies even when the live plan is identical."""
    rig = make_rig(tmp_path, cloud, images=[])
    assert rig.approved["findings"]
    assert rig.run() == 2
    assert "plan finding" in rig.text and not rig.world.events


def test_apply_refuses_before_any_write_on_missing_inputs(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """RI008: missing inputs refuse with names only and write nothing."""
    environ = env_for(K3S_CLUSTER_TOKEN=None, K3S_SEALING_KEY_PEM=None)
    rig = make_rig(tmp_path, cloud, environ=environ)
    assert rig.run() == 2
    assert "RI008 main-1" in rig.text and "K3S_CLUSTER_TOKEN" in rig.text
    assert not rig.world.events
    assert all(value not in rig.text for value in SENTINELS)


def test_apply_refuses_on_a_broken_seam_before_any_write(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """RI009 at apply: a raising seam refuses before the first write."""
    rig = make_rig(tmp_path, cloud)
    seam.error = RuntimeError("secret " + S_WG)
    assert rig.run() == 2
    assert "RI009" in rig.text and S_WG not in rig.text and not rig.world.events


def test_apply_refuses_a_non_matching_certificate(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """RI010 at apply: the certificate must match the reviewed fingerprint."""
    environ = env_for(K3S_SEALING_CERT_PEM=ssl.DER_cert_to_PEM_cert(b"other"))
    rig = make_rig(tmp_path, cloud, environ=environ)
    assert rig.run() == 2 and "RI010" in rig.text and not rig.world.events


def test_a_node_is_wiped_only_once_per_apply(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """A repeat run after success is a no-op: the ledger generation now matches."""
    rig = make_rig(tmp_path, cloud)
    assert rig.run() == 0
    again = replace(rig.inputs, ledger=ri.read_ledger(rig.ctx.r2, "main"))
    plan = ri.build_plan(again)
    assert plan["pending"] == []


# ------------------------------------------------------------- Contabo client


def _client(world: World) -> ri.ContaboReinstallClient:
    """Return a Contabo client over a world."""
    return ri.ContaboReinstallClient(stack.credentials_from_env(env_for()), world)


def test_list_images_follows_pages_and_refreshes_an_expired_token() -> None:
    """Images are read with GET only, every page, and a 401 retries once."""
    world = World(token_failures=0)
    world.images = [{"imageId": str(i), "name": "ubuntu-24.04"} for i in range(5)]
    seen = {"count": 0}

    def expire_once(request: urllib.request.Request, host: str, path: str) -> Any:
        if path == "/v1/compute/images" and seen["count"] == 0:
            seen["count"] += 1
            return FakeResponse(401)
        return None

    world.hooks.append(expire_once)
    assert len(_client(world).list_images("ubuntu-24.04")) == 5
    assert {e[1] for e in world.events if e[0] == "contabo"} == set()


@pytest.mark.parametrize(
    "response",
    [
        FakeResponse(500),
        FakeResponse(200, b"not json"),
        _json(200, {"data": 1}),
        _json(200, {"data": [], "_pagination": 1}),
    ],
)
def test_list_images_refuses_bad_answers(response: FakeResponse) -> None:
    """Negative: a bad status or a malformed page is an error."""
    world = World()
    world.hooks.append(
        lambda _r, host, path: response if path == "/v1/compute/images" else None
    )
    with pytest.raises(ri.ReinstallError, match="images"):
        _client(world).list_images("ubuntu-24.04")


def test_put_instance_rejects_a_non_numeric_id() -> None:
    """The write path accepts digits only."""
    with pytest.raises(ri.ReinstallError, match="numeric"):
        _client(World()).put_instance("12/../x", {})


def test_the_write_client_is_pinned_to_one_put_and_get_verbs() -> None:
    """B4: static check of every request this module can build."""
    source = Path(ri.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    assert ri.INSTANCE_PATH == "/v1/compute/instances/{instance_id}"
    assert ri.INSTANCE_ID.fullmatch("203859931") and not ri.INSTANCE_ID.fullmatch("")
    assert not ri.INSTANCE_ID.fullmatch("1/cancel")
    classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}

    def methods_of(node: ast.AST) -> list[Any]:
        found = []
        for call in ast.walk(node):
            if (
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "Request"
            ):
                method = next(kw.value for kw in call.keywords if kw.arg == "method")
                found.append(
                    method.value if isinstance(method, ast.Constant) else "<dynamic>"
                )
        return found

    assert sorted(methods_of(classes["ContaboReinstallClient"])) == ["GET", "PUT"]
    assert methods_of(classes["R2Client"]) == ["<dynamic>"]
    outside = [n for n in tree.body if not isinstance(n, ast.ClassDef)]
    # The one read outside the classes is the Cloudflare tunnel lookup (GET).
    assert methods_of(ast.Module(body=outside, type_ignores=[])) == ["GET"]
    strings = {
        n.value
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
    }
    assert "POST" not in strings and "PATCH" not in strings
    assert "/v1/compute/instances" not in strings  # only the id-bearing pattern exists
    assert not any(
        "cancel" in s.lower() or "/orders" in s for s in strings if s.startswith("/")
    )
    names = [
        n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef))
    ]
    forbidden = ("cancel", "order", "create", "destroy", "terminate")
    assert not [n for n in names if any(f in n.lower() for f in forbidden)]
    with_delete = [n for n in names if "delete" in n.lower()]
    assert with_delete == ["delete_object"]
    delete_owner = [
        c for c, node in classes.items() if "delete_object" in ast.unparse(node)
    ]
    assert delete_owner == ["R2Client"] or set(delete_owner) <= {
        "R2Client",
        "ApplyContext",
    }
    token_source = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Attribute) and n.attr == "OAuthTokenSource"
    ]
    assert token_source, "the token POST must stay in contabo_stack.OAuthTokenSource"


def test_the_stack_module_still_has_no_write_client() -> None:
    """contabo_stack.py keeps GET plus the token POST only; the write lives here."""
    text = Path(stack.__file__).read_text(encoding="utf-8")
    assert (
        '"PUT"' not in text
        and "reinstall"
        not in "".join(
            n.name
            for n in ast.walk(ast.parse(text))
            if isinstance(n, (ast.FunctionDef, ast.ClassDef))
        ).lower()
    )


# ------------------------------------------------------------------------ CLI


def _write(path: Path, document: object) -> Path:
    """Write a JSON file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _cli_args(
    tmp_path: Path, command: str, stack_name: str = "main", ack: str = "true"
) -> list[str]:
    """Return the arguments shared by plan and apply."""
    preview = _write(tmp_path / "in" / "preview.json", preview_for(stack_name))
    return [
        command,
        "--root",
        str(tmp_path),
        "--stack",
        stack_name,
        "--preview",
        str(preview),
        "--destructive-ack",
        ack,
    ]


def test_cli_plan_writes_canonical_json_and_exit_codes(
    tmp_path: Path,
    cloud: FakeCloudInit,
    seam: FakeSeam,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """plan: exit 0 for an empty plan; exit 1 with findings; output is canonical."""
    write_stack_files(tmp_path)
    instances = _write(tmp_path / "in" / "instances.json", discover_doc())
    output = tmp_path / "out" / "reinstall-plan.json"
    argv = [
        *_cli_args(tmp_path, "plan"),
        "--instances",
        str(instances),
        "--output",
        str(output),
    ]
    assert ri.main(argv, environ={}) == 0
    text = output.read_text(encoding="utf-8")
    assert text == ri.canonical_json(json.loads(text)) + "\n"
    assert json.loads(text)["pending"] == []
    write_stack_files(tmp_path, **init_main1())
    _write(tmp_path / "in" / "ledger.json", {"schema": 1, "stack": "main", "nodes": {}})
    _write(
        tmp_path / "in" / "images.json", [{"imageId": IMAGE_ID, "name": "ubuntu-24.04"}]
    )
    _write(tmp_path / "in" / "done.json", {})
    full = [
        *argv[:-2],
        "--ledger",
        str(tmp_path / "in" / "ledger.json"),
        "--images",
        str(tmp_path / "in" / "images.json"),
        "--done-reports",
        str(tmp_path / "in" / "done.json"),
        "--instances",
        str(instances),
        "--output",
        str(output),
    ]
    capsys.readouterr()
    assert ri.main(full, environ={}) == 0
    assert "1 pending, 0 finding(s)" in capsys.readouterr().out
    labelled = [*full]
    labelled[labelled.index("--destructive-ack") + 1] = "false"
    assert ri.main(labelled, environ={}) == 1
    assert "RI011" in capsys.readouterr().out


def test_cli_plan_exits_1_for_ri019_without_a_pending_node(
    tmp_path: Path,
    cloud: FakeCloudInit,
    seam: FakeSeam,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """plan: an attach while nodes are unverified exits 1 with nothing pending."""
    write_stack_files(tmp_path)
    instances = _write(tmp_path / "in" / "instances.json", discover_doc())
    output = tmp_path / "out" / "reinstall-plan.json"
    argv = [
        *_cli_args(tmp_path, "plan"),
        "--instances",
        str(instances),
        "--output",
        str(output),
    ]
    _write(
        tmp_path / "in" / "preview.json",
        with_nodes(firewall_preview(old=None, op="create")),
    )
    capsys.readouterr()
    assert ri.main(argv, environ={}) == 1
    out = capsys.readouterr().out
    assert "0 pending" in out and "RI019 main-1" in out
    assert json.loads(output.read_text(encoding="utf-8"))["pending"] == []


def test_cli_plan_refuses_missing_inputs(
    tmp_path: Path, cloud: FakeCloudInit, capsys: pytest.CaptureFixture[str]
) -> None:
    """Negative: a missing instances file is a refusal (exit 2) on stderr."""
    write_stack_files(tmp_path)
    argv = [
        *_cli_args(tmp_path, "plan"),
        "--instances",
        str(tmp_path / "missing.json"),
        "--output",
        str(tmp_path / "o.json"),
    ]
    assert ri.main(argv, environ={}) == 2
    assert "contabo reinstall refused" in capsys.readouterr().err


def test_cli_fetch_writes_ledger_reports_and_images(
    tmp_path: Path, cloud: FakeCloudInit
) -> None:
    """fetch reads the ledger, the done reports and the image list (GET only)."""
    write_stack_files(tmp_path)
    world = World()
    entry = ledger_entry("main-1")
    world.put_json(
        ri.ledger_key("main"),
        {"schema": 1, "stack": "main", "nodes": {"main-1": entry}},
    )
    world.put_json(ri.done_key(entry["objectKey"]), done_report("main-1", entry))
    out = tmp_path / "fetched"
    argv = [
        "fetch",
        "--root",
        str(tmp_path),
        "--stack",
        "main",
        "--output-dir",
        str(out),
    ]
    assert ri.main(argv, environ=env_for(), opener=world, clock=lambda: NOW) == 0
    assert (
        json.loads((out / "ledger.json").read_text())["nodes"]["main-1"]["status"]
        == "accepted"
    )
    assert (
        json.loads((out / "done-reports.json").read_text())["main-1"]["result"] == "ok"
    )
    assert json.loads((out / "images.json").read_text()) == [
        {"imageId": IMAGE_ID, "name": "ubuntu-24.04"},
        {"imageId": "other", "name": "ubuntu-24.04-minimal"},
    ]
    assert {e[1] for e in world.events} == {"GET"}


def test_cli_fetch_without_a_configured_image_lists_no_images(
    tmp_path: Path, cloud: FakeCloudInit
) -> None:
    """A stack without `image` yields an empty image list and no Contabo call."""
    write_stack_files(tmp_path, main_extra={"contabo-clusters:image": None})
    out = tmp_path / "fetched"
    argv = [
        "fetch",
        "--root",
        str(tmp_path),
        "--stack",
        "main",
        "--output-dir",
        str(out),
    ]
    assert ri.main(argv, environ=env_for(), opener=World(), clock=lambda: NOW) == 0
    assert json.loads((out / "images.json").read_text()) == []


@pytest.mark.parametrize(
    ("drop", "message"),
    [
        ("R2_ACCOUNT_ID", "R2_ACCOUNT_ID"),
        ("R2_ACCESS_KEY_ID", "R2_ACCESS_KEY_ID"),
        ("R2_SECRET_ACCESS_KEY", "R2_SECRET_ACCESS_KEY"),
        ("CNTB_OAUTH2_USER", "CNTB_OAUTH2_USER"),
    ],
)
def test_cli_fetch_names_missing_variables_only(
    tmp_path: Path,
    cloud: FakeCloudInit,
    capsys: pytest.CaptureFixture[str],
    drop: str,
    message: str,
) -> None:
    """Negative: a missing variable is named; no value is printed."""
    write_stack_files(tmp_path)
    argv = [
        "fetch",
        "--root",
        str(tmp_path),
        "--stack",
        "main",
        "--output-dir",
        str(tmp_path / "o"),
    ]
    assert (
        ri.main(
            argv, environ=env_for(**{drop: None}), opener=World(), clock=lambda: NOW
        )
        == 2
    )
    err = capsys.readouterr().err
    assert message in err and all(value not in err for value in SENTINELS)


def test_r2_credentials_may_come_from_the_aws_names(
    tmp_path: Path, cloud: FakeCloudInit
) -> None:
    """The workflow exports the R2 keys as AWS_*; both spellings are accepted."""
    write_stack_files(tmp_path)
    environ = env_for(R2_ACCESS_KEY_ID=None, R2_SECRET_ACCESS_KEY=None)
    environ.update(AWS_ACCESS_KEY_ID=S_R2_ID, AWS_SECRET_ACCESS_KEY=S_R2_SECRET)
    argv = [
        "fetch",
        "--root",
        str(tmp_path),
        "--stack",
        "main",
        "--output-dir",
        str(tmp_path / "o"),
    ]
    assert ri.main(argv, environ=environ, opener=World(), clock=lambda: NOW) == 0


def _apply_cli(
    tmp_path: Path,
    world: World,
    approved: object,
    environ: dict[str, str],
    ack: str = "true",
) -> int:
    """Run the apply subcommand against a world."""
    plan_file = _write(tmp_path / "in" / "approved.json", approved)
    argv = [
        *_cli_args(tmp_path, "apply", ack=ack),
        "--approved-plan",
        str(plan_file),
        "--repo-revision",
        REVISION,
    ]
    return ri.main(argv, environ=environ, opener=world, clock=lambda: NOW)


def test_cli_apply_end_to_end_with_sentinels(
    tmp_path: Path,
    cloud: FakeCloudInit,
    seam: FakeSeam,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """B3 and B5: the whole flow through main; no secret in output or any file."""
    write_stack_files(tmp_path, **init_main1())
    world = World()
    inputs = build_inputs(tmp_path / "scratch", **init_main1())
    inputs = replace(
        inputs,
        root=tmp_path,
        instances={"data": [stack.instance_summary(i) for i in world.instances]},
    )
    approved = ri.build_plan(inputs)
    assert approved["findings"] == [], approved["findings"]
    assert _apply_cli(tmp_path, world, approved, env_for()) == 0
    captured = capsys.readouterr()
    assert all(value not in captured.out + captured.err for value in SENTINELS)
    assert "X-Amz" not in captured.out
    written = [
        p for p in tmp_path.rglob("*") if p.is_file() and "scratch" not in p.parts
    ]
    for path in written:
        text = path.read_text(encoding="utf-8")
        assert all(value not in text for value in SENTINELS), path
    assert world.contabo_bodies and world.objects[ri.ledger_key("main")]


def test_cli_apply_refuses_a_stale_or_malformed_plan(
    tmp_path: Path,
    cloud: FakeCloudInit,
    seam: FakeSeam,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Negative: stale hash exits 2 without writes; a malformed plan is refused."""
    write_stack_files(tmp_path, **init_main1())
    world = World()
    stale = {
        "schema": 1,
        "stack": "main",
        "pending": [_entry()],
        "findings": [],
        "nodeCidrs": [],
    }
    assert _apply_cli(tmp_path, world, stale, env_for()) == 2
    assert not world.r2_events("PUT") and not world.r2_events("DELETE")
    assert _apply_cli(tmp_path, world, {"pending": "x"}, env_for()) == 2
    assert _apply_cli(tmp_path, world, ["x"], env_for()) == 2
    assert "not a reinstall plan" in capsys.readouterr().err


def test_cli_apply_names_missing_credentials_only(
    tmp_path: Path, cloud: FakeCloudInit, capsys: pytest.CaptureFixture[str]
) -> None:
    """Negative: missing Contabo credentials are named without values."""
    write_stack_files(tmp_path)
    plan = {
        "schema": 1,
        "stack": "main",
        "pending": [],
        "findings": [],
        "nodeCidrs": [],
    }
    environ = env_for(CNTB_OAUTH2_PASS=None)
    assert _apply_cli(tmp_path, World(), plan, environ) == 2
    err = capsys.readouterr().err
    assert "CNTB_OAUTH2_PASS" in err and all(value not in err for value in SENTINELS)


def test_main_scrubs_secret_values_from_errors(
    tmp_path: Path, cloud: FakeCloudInit, capsys: pytest.CaptureFixture[str]
) -> None:
    """An error text that holds a secret value is replaced before printing."""
    write_stack_files(tmp_path)
    environ = env_for()
    world = World()
    world.hooks.append(
        lambda *_a: (_ for _ in ()).throw(ValueError(f"oops {S_R2_SECRET}"))
    )
    argv = [
        "fetch",
        "--root",
        str(tmp_path),
        "--stack",
        "main",
        "--output-dir",
        str(tmp_path / "o"),
    ]
    assert ri.main(argv, environ=environ, opener=world, clock=lambda: NOW) == 2
    err = capsys.readouterr().err
    assert S_R2_SECRET not in err and "[redacted]" in err


def test_default_main_inputs_come_from_the_process(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Without injection main reads os.environ and the real clock and opener."""
    write_stack_files(tmp_path)
    monkeypatch.delenv("R2_ACCOUNT_ID", raising=False)
    argv = [
        "fetch",
        "--root",
        str(tmp_path),
        "--stack",
        "main",
        "--output-dir",
        str(tmp_path / "o"),
    ]
    assert ri.main(argv) == 2
    assert ri._utc_now().tzinfo is not None


# ------------------------------------------------------- contract with Story A


def test_the_real_renderer_accepts_what_apply_builds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contract smoke test against contabo_cloud_init (section 12), no fakes.

    Uses the repository pins; the node network seam stays faked.
    """
    import contabo_cloud_init as real

    monkeypatch.setattr(ri, "cloud_init", real)
    monkeypatch.setattr(ri, "load_network_module", lambda: FakeSeam())
    write_stack_files(tmp_path, **init_main1())
    inputs = build_inputs(tmp_path, **init_main1())
    inputs = replace(inputs, root=ROOT)
    world = World()
    environ = env_for()
    out: list[str] = []
    client = ri.ContaboReinstallClient(stack.credentials_from_env(environ), world)
    r2 = ri.R2Client(ACCOUNT, S_R2_ID, S_R2_SECRET, world, lambda: NOW)
    ctx = ri.ApplyContext(
        r2, client, environ, lambda: NOW, ri.scan_secrets(environ), out.append, REVISION
    )
    entry = ri.build_plan(replace(inputs, destructive_ack=True))["pending"][0]
    network, findings = ri.apply_env_findings(inputs, entry, environ)
    assert findings == [] and network is not None
    key, _payload, user_data = ri._prepare(ctx, inputs, entry, network, REVISION)
    assert user_data.startswith("#cloud-config")
    assert real.scan_user_data(user_data, ri.scan_secrets(environ)) == []
    assert key.startswith("contabo-bootstrap-objects/main/main-1/")


def _wireguard_key() -> str:
    """Return a fresh WireGuard-shaped key: 32 random bytes in base64."""
    return base64.b64encode(os.urandom(32)).decode("ascii")


def test_the_real_s13_seam_feeds_the_bootstrap_object_not_the_user_data(
    tmp_path: Path,
) -> None:
    """Integration: the real contabo_node_network and the real renderer, no fakes."""
    import contabo_cloud_init as real

    assert ri.load_network_module() is not None
    private = _wireguard_key()
    publics = {name: _wireguard_key() for name in ("main-1", "main-2", "main-3")}
    overrides = {name: {"wireguardPublicKey": key} for name, key in publics.items()}
    environ = env_for(**{ri.wg_env_name("main-1"): private})
    public = {"101": "8.8.4.1", "102": "8.8.4.2", "103": "8.8.4.3", "104": "8.8.4.4"}
    instances = {
        "data": [
            {"instanceId": i, "displayName": n, "ipv4": public[i]}
            for n, i in IDS.items()
        ]
    }
    kwargs = {
        **init_main1(),
        "node_overrides": overrides,
        "cidrs": [f"{ip}/32" for ip in public.values()],
    }
    inputs = replace(build_inputs(tmp_path, instances=instances, **kwargs), root=ROOT)
    entry = ri.build_plan(replace(inputs, destructive_ack=True))["pending"][0]
    network, findings = ri.apply_env_findings(inputs, entry, environ)
    assert findings == [] and network is not None
    assert network["units"] == ["vilna-host-firewall", "wg-quick@wg0"]
    assert network["mask"] == ["nftables"] and network["interface"] == "wg0"
    files = {item["path"]: item for item in network["files"]}
    wg0 = files["/etc/wireguard/wg0.conf"]
    assert wg0["mode"] == "0600" and f"PrivateKey = {private}" in wg0["content"]
    for peer in ("main-2", "main-3"):
        assert f"PublicKey = {publics[peer]}" in wg0["content"]
    assert f"PublicKey = {publics['main-1']}" not in wg0["content"]
    dropins = [path for path in files if path.endswith("10-vilna-host-firewall.conf")]
    assert sorted(dropins) == [
        "/etc/systemd/system/k3s.service.d/10-vilna-host-firewall.conf",
        "/etc/systemd/system/wg-quick@wg0.service.d/10-vilna-host-firewall.conf",
    ]
    assert len(files) == 5

    world = World()
    out: list[str] = []
    client = ri.ContaboReinstallClient(stack.credentials_from_env(environ), world)
    r2 = ri.R2Client(ACCOUNT, S_R2_ID, S_R2_SECRET, world, lambda: NOW)
    hidden = ri.scan_secrets(environ)
    assert private in hidden
    ctx = ri.ApplyContext(
        r2, client, environ, lambda: NOW, hidden, out.append, REVISION
    )
    _key, payload, user_data = ri._prepare(ctx, inputs, entry, network, REVISION)
    document = json.loads(payload)
    assert document["network"] == network
    assert real.scan_user_data(user_data, hidden) == []
    assert private not in user_data
    for item in network["files"]:
        assert item["content"] not in user_data
    assert "[Interface]" not in user_data
    assert private in payload.decode("utf-8")


def test_s13_seam_files_reach_only_the_bootstrap_object(
    tmp_path: Path,
    cloud: FakeCloudInit,
    seam: FakeSeam,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """S1.3 contract: the key stays in the R2 object; drop-ins pass unchanged."""
    dropins = [
        {
            "path": "/etc/systemd/system/k3s.service.d/10-vilna-host-firewall.conf",
            "mode": "0644",
            "content": "[Unit]\nAfter=vilna-host-firewall.service\n",
        },
        {
            "path": "/etc/systemd/system/wg-quick@wg0.service.d/"
            "10-vilna-host-firewall.conf",
            "mode": "0644",
            "content": "[Unit]\nBefore=vilna-host-firewall.service\n",
        },
    ]
    wireguard = {
        "path": "/etc/wireguard/wg0.conf",
        "mode": "0600",
        "content": f"[Interface]\nPrivateKey = {S_WG}\n",
    }
    seam.result = {
        "files": [wireguard, *dropins],
        "units": ["vilna-host-firewall", "wg-quick@wg0"],
        "mask": ["nftables"],
        "interface": "wg0",
    }
    rig = make_rig(tmp_path, cloud)
    assert rig.run() == 0
    key = rig.ledger()["nodes"]["main-1"]["objectKey"]
    body = rig.world.objects[key][0].decode()
    network = json.loads(body)["network"]
    assert network == seam.result
    assert network["files"][1:] == dropins
    assert S_WG in body
    user_data = rig.world.contabo_bodies[0]["userData"]
    assert S_WG not in user_data
    assert S_WG not in json.dumps(rig.approved)
    ledger_text = rig.world.objects[ri.ledger_key("main")][0].decode()
    assert S_WG not in ledger_text
    assert S_WG not in rig.text
    captured = capsys.readouterr()
    assert S_WG not in captured.out + captured.err
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert S_WG not in path.read_text(encoding="utf-8"), path
    others = [
        k for k, v in rig.world.objects.items() if k != key and S_WG.encode() in v[0]
    ]
    assert others == []


def test_http_exceptions_become_transport_errors() -> None:
    """Review 4: a truncated body maps to an OSError subclass, not a crash."""
    import http.client

    def opener(request: urllib.request.Request, timeout: float) -> Any:
        raise http.client.IncompleteRead(b"x")

    request = urllib.request.Request("https://example.invalid/")
    with pytest.raises(ri.TransportError, match="IncompleteRead"):
        ri._http(opener, request)

    class Broken(urllib.error.HTTPError):
        def read(self, *_a: Any) -> bytes:
            raise http.client.IncompleteRead(b"x")

    def error_opener(request: urllib.request.Request, timeout: float) -> Any:
        raise Broken(request.full_url, 500, "x", {}, None)  # type: ignore[arg-type]

    with pytest.raises(ri.TransportError):
        ri._http(error_opener, request)


def test_a_truncated_contabo_response_is_an_unknown_outcome(rig: Rig) -> None:
    """Review 4: IncompleteRead during the reinstall keeps intent and exits 1."""
    import http.client

    rig.world.put_results.append(http.client.IncompleteRead(b"x"))
    assert rig.run() == 1
    assert rig.ledger()["nodes"]["main-1"]["status"] == "intent"
    assert "outcome unknown" in rig.text


def test_main_catches_unexpected_errors_with_the_class_name_only(
    tmp_path: Path, cloud: FakeCloudInit, capsys: pytest.CaptureFixture[str]
) -> None:
    """Review 4: an unforeseen error prints one redacted line and exits 1."""
    write_stack_files(tmp_path)
    world = World()

    def boom(*_a: Any) -> Any:
        raise RuntimeError(S_R2_SECRET)

    world.hooks.append(boom)
    argv = [
        "fetch",
        "--root",
        str(tmp_path),
        "--stack",
        "main",
        "--output-dir",
        str(tmp_path / "o"),
    ]
    assert ri.main(argv, environ=env_for(), opener=world, clock=lambda: NOW) == 1
    err = capsys.readouterr().err
    assert err == "contabo reinstall failed: RuntimeError\n"


def test_apply_passes_the_repo_revision_into_the_spec(
    rig: Rig, cloud: FakeCloudInit
) -> None:
    """Review 6: the apply-time revision reaches NodeSpec and no plan field."""
    assert rig.run() == 0
    assert cloud.rendered[0][0].repo_revision == REVISION
    assert REVISION not in json.dumps(rig.approved)


@pytest.mark.parametrize("value", [None, "abc", "A" * 40, "g" * 40, "a" * 41])
def test_cli_apply_requires_a_valid_repo_revision(
    tmp_path: Path, value: str | None
) -> None:
    """Review 6: --repo-revision is required and must be 40 lowercase hex."""
    argv = [*_cli_args(tmp_path, "apply"), "--approved-plan", str(tmp_path / "p.json")]
    if value is not None:
        argv += ["--repo-revision", value]
    with pytest.raises(SystemExit) as raised:
        ri.main(argv, environ={})
    assert raised.value.code == 2


def test_apply_never_deletes_the_new_object_key(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review 1: the cleanup skips the new key even if it is already listed."""
    monkeypatch.setattr(ri.secrets, "token_hex", lambda _n: "c" * 32)
    key = "contabo-bootstrap-objects/main/main-1/" + "c" * 32 + ".json"
    rig.world.put_json(key, {})
    assert rig.run() == 0
    assert not [e for e in rig.world.r2_events("DELETE") if e[2] == key]
    assert json.loads(rig.world.objects[key][0])["node"] == "main-1"


def _main_apply(
    tmp_path: Path, world: World, environ: dict[str, str] | None = None
) -> tuple[int, dict[str, Any]]:
    """Run a full main-1 init apply through main(); return the code and ledger."""
    write_stack_files(tmp_path, **init_main1())
    inputs = build_inputs(tmp_path / "scratch", **init_main1())
    inputs = replace(
        inputs,
        root=tmp_path,
        instances={"data": [stack.instance_summary(i) for i in world.instances]},
    )
    approved = ri.build_plan(inputs)
    code = _apply_cli(tmp_path, world, approved, environ or env_for())
    stored = world.objects.get(ri.ledger_key("main"))
    return code, json.loads(stored[0]) if stored else {}


@pytest.mark.usefixtures("cloud", "seam")
class TestPostIntentFailures:
    """Round 2: exit 2 means nothing was written; later failures exit 1."""

    def test_bootstrap_put_500_exits_1_with_intent(self, tmp_path: Path) -> None:
        """A failing bootstrap object PUT keeps intent and exits 1."""
        world = World()
        world.hooks.append(
            lambda req, host, path: (
                FakeResponse(500)
                if req.get_method() == "PUT" and "contabo-bootstrap" in path
                else None
            )
        )
        code, ledger = _main_apply(tmp_path, world)
        assert code == 1
        assert ledger["nodes"]["main-1"]["status"] == "intent"
        assert not [e for e in world.events if e[0] == "contabo"]

    def test_leftover_delete_500_exits_1_with_intent(self, tmp_path: Path) -> None:
        """A failing leftover DELETE keeps intent and exits 1."""
        world = World()
        world.put_json(
            "contabo-bootstrap-objects/main/main-1/" + "0" * 32 + ".json", {}
        )
        world.hooks.append(
            lambda req, host, path: (
                FakeResponse(500) if req.get_method() == "DELETE" else None
            )
        )
        code, ledger = _main_apply(tmp_path, world)
        assert code == 1
        assert ledger["nodes"]["main-1"]["status"] == "intent"

    def test_network_error_after_intent_exits_1(self, tmp_path: Path) -> None:
        """An OSError after the intent write is also exit 1."""

        def broken(req: urllib.request.Request, host: str, path: str) -> Any:
            if req.get_method() == "PUT" and "contabo-bootstrap" in path:
                raise urllib.error.URLError("down")
            return None

        world = World()
        world.hooks.append(broken)
        code, ledger = _main_apply(tmp_path, world)
        assert code == 1 and ledger["nodes"]["main-1"]["status"] == "intent"

    def test_contabo_4xx_with_failing_delete_still_marks_failed(
        self, tmp_path: Path
    ) -> None:
        """A definite 4xx marks failed even when the own-key delete fails."""
        world = World()
        world.put_results.append((400, {}))
        world.hooks.append(
            lambda req, host, path: (
                FakeResponse(500) if req.get_method() == "DELETE" else None
            )
        )
        code, ledger = _main_apply(tmp_path, world)
        assert code == 1
        assert ledger["nodes"]["main-1"]["status"] == "failed"

    def test_the_own_object_is_removed_best_effort(self, tmp_path: Path) -> None:
        """After a post-intent failure the helper deletes its own object."""
        world = World()
        calls = {"n": 0}

        def fail_once(req: urllib.request.Request, host: str, path: str) -> Any:
            if req.get_method() == "PUT" and "contabo-bootstrap" in path:
                calls["n"] += 1
                return FakeResponse(500)
            return None

        world.hooks.append(fail_once)
        code, _ledger = _main_apply(tmp_path, world)
        assert code == 1 and calls["n"] == 1
        assert [e for e in world.r2_events("DELETE")]


@pytest.mark.usefixtures("cloud")
def test_foreign_wireguard_keys_are_refused(tmp_path: Path, seam: FakeSeam) -> None:
    """RI008: a key variable of a node outside this stack refuses before a write."""
    rig = make_rig(
        tmp_path,
        FakeCloudInit(),
        "rehearsal-1",
        environ=env_for("rehearsal-1", CONTABO_WG_PRIVATE_KEY_MAIN_1="x"),
    )
    assert rig.run() == 2
    assert "unexpected variables: CONTABO_WG_PRIVATE_KEY_MAIN_1" in rig.text
    assert not rig.world.events
    assert not seam.calls or all("x" not in c[2].values() for c in seam.calls)


def test_empty_foreign_keys_and_own_stack_keys_are_fine(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """RI008 negative: empty foreign variables and other main nodes' keys pass."""
    environ = env_for(
        CONTABO_WG_PRIVATE_KEY_REHEARSAL_1="", CONTABO_WG_PRIVATE_KEY_MAIN_2="k"
    )
    rig = make_rig(tmp_path, cloud, environ=environ)
    assert rig.run() == 0


def test_the_seam_receives_only_its_own_key(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """The seam gets exactly CONTABO_WG_PRIVATE_KEY_<NODE>, not the environment."""
    rig = make_rig(tmp_path, cloud)
    assert rig.run() == 0
    assert seam.calls[0][2] == {"CONTABO_WG_PRIVATE_KEY_MAIN_1": S_WG}
    assert ri.seam_env("main-1", {}) == {}


# ------------------------------------------------------ Cloudflare tunnel tokens

ZERO_TRUST_ON = {"contabo-clusters:zeroTrust": {"enabled": True}}
MASK = "::add-mask::"


class CloudflareFake:
    """Fake of the Cloudflare tunnel API with per-call overrides."""

    def __init__(self) -> None:
        """Know the tunnels of the main stack and their tokens."""
        self.ids = {
            "main-host-main-1": "id-host-1",
            "main-host-main-2": "id-host-2",
            "main-ingress": "id-ingress",
        }
        self.tokens = {
            "id-host-1": S_HOST_TOKEN,
            "id-host-2": S_HOST_TOKEN,
            "id-ingress": S_INGRESS_TOKEN,
        }
        self.calls: list[str] = []
        self.lookups: dict[str, Any] = {}
        self.token_answers: dict[str, Any] = {}

    def __call__(self, request: urllib.request.Request, host: str, path: str) -> Any:
        """Serve the two calls; other hosts fall through."""
        if host != "api.cloudflare.com":
            return None
        assert request.get_method() == "GET"
        assert request.get_header("Authorization") == f"Bearer {S_CF_API}"
        self.calls.append(path)
        assert path.startswith(f"/client/v4/accounts/{ACCOUNT}/cfd_tunnel")
        if path.endswith("/token"):
            tunnel = path.rsplit("/", 2)[1]
            if tunnel in self.token_answers:
                return self._answer(self.token_answers[tunnel])
            return _json(200, {"success": True, "result": self.tokens[tunnel]})
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(request.full_url).query)
        assert query["is_deleted"] == ["false"]
        name = query["name"][0]
        if name in self.lookups:
            return self._answer(self.lookups[name])
        return _json(200, {"result": [{"id": self.ids[name], "name": name}]})

    @staticmethod
    def _answer(answer: Any) -> Any:
        """Return a canned response, or raise a canned exception."""
        if isinstance(answer, Exception):
            raise answer
        return answer


def zt_rig(
    tmp_path: Path,
    cloud: FakeCloudInit,
    fake: CloudflareFake | None = None,
    node: str = "main-1",
    role: str = "init",
    environ: dict[str, str] | None = None,
    **kw: Any,
) -> tuple[Rig, CloudflareFake]:
    """Return a rig of a stack with Zero Trust enabled and a Cloudflare fake."""
    fake = fake or CloudflareFake()
    rig = make_rig(tmp_path, cloud, node, role, environ, main_extra=ZERO_TRUST_ON, **kw)
    rig.world.hooks.append(fake)
    return rig, fake


def join_kwargs() -> dict[str, Any]:
    """Return the keyword arguments of a main-2 join rig."""
    ledger, reports = verified_main1()
    environ = {
        k: v
        for k, v in env_for("main-2").items()
        if not k.startswith(("K3S_SEALING", "ARGOCD"))
    }
    return {
        "node": "main-2",
        "role": "join",
        "environ": environ,
        "ledger": ledger,
        "reports": reports,
    }


def unmasked(rig: Rig) -> str:
    """Return the output without the ``::add-mask::`` lines."""
    return "\n".join(line for line in rig.out if not line.startswith(MASK))


def test_zero_trust_enabled_reads_only_an_explicit_true(tmp_path: Path) -> None:
    """Missing, false and non-true values mean disabled."""
    for extra, expected in (
        ({}, False),
        ({"contabo-clusters:zeroTrust": {"enabled": False}}, False),
        ({"contabo-clusters:zeroTrust": {"enabled": "true"}}, False),
        ({"contabo-clusters:zeroTrust": {}}, False),
        (ZERO_TRUST_ON, True),
    ):
        write_stack_files(tmp_path, main_extra=extra)
        assert ri.zero_trust_enabled(tmp_path, "main") is expected
    (tmp_path / "pulumi/clusters/Pulumi.main.yaml").write_text("")
    assert ri.zero_trust_enabled(tmp_path, "main") is False


def test_disabled_stack_makes_no_cloudflare_call(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """Zero Trust off: no lookup, a null cloudflared section, no env needed."""
    environ = env_for(CLOUDFLARE_API_TOKEN=None)
    rig = make_rig(tmp_path, cloud, environ=environ)
    fake = CloudflareFake()
    rig.world.hooks.append(fake)
    assert rig.run() == 0
    assert fake.calls == []
    key = rig.ledger()["nodes"]["main-1"]["objectKey"]
    assert json.loads(rig.world.objects[key][0])["cloudflared"] is None
    assert not [line for line in rig.out if line.startswith(MASK)]


def test_enabled_init_node_fetches_both_tokens_before_any_write(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """D6: both tokens go into the object; masks come first; scan covers them."""
    rig, fake = zt_rig(tmp_path, cloud)
    order: list[str] = []
    rig.world.hooks.insert(0, lambda r, h, p: order.append(h) and None)
    assert rig.run() == 0
    assert order.index("api.cloudflare.com") < order.index(STATE_HOST)
    assert [c for c in fake.calls if c.endswith("/token")] == [
        "/client/v4/accounts/acct123/cfd_tunnel/id-host-1/token",
        "/client/v4/accounts/acct123/cfd_tunnel/id-ingress/token",
    ]
    key = rig.ledger()["nodes"]["main-1"]["objectKey"]
    document = json.loads(rig.world.objects[key][0])
    assert document["cloudflared"] == {
        "hostToken": S_HOST_TOKEN,
        "ingressToken": S_INGRESS_TOKEN,
    }
    assert rig.out[:3] == [
        f"{MASK}{S_CF_API}",
        f"{MASK}{S_HOST_TOKEN}",
        f"{MASK}{S_INGRESS_TOKEN}",
    ]
    assert all(value not in unmasked(rig) for value in SENTINELS)
    scanned = cloud.scanned[-1][1]
    assert (
        S_HOST_TOKEN in scanned and S_INGRESS_TOKEN in scanned and S_CF_API in scanned
    )
    assert S_HOST_TOKEN not in cloud.scanned[-1][0]


def test_enabled_join_node_fetches_only_its_host_token(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """A join node gets no ingress token and no ingress lookup."""
    rig, fake = zt_rig(tmp_path, cloud, **join_kwargs())
    assert rig.run() == 0
    assert not any("ingress" in call for call in fake.calls)
    key = rig.ledger()["nodes"]["main-2"]["objectKey"]
    document = json.loads(rig.world.objects[key][0])
    assert document["cloudflared"] == {"hostToken": S_HOST_TOKEN, "ingressToken": None}


def test_missing_cloudflare_credential_is_ri008_names_only(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """Enabled without CLOUDFLARE_API_TOKEN refuses before any write."""
    rig, fake = zt_rig(tmp_path, cloud, environ=env_for(CLOUDFLARE_API_TOKEN=None))
    assert rig.run() == 2
    assert "RI008 main-1: missing variables: CLOUDFLARE_API_TOKEN" in rig.text
    assert fake.calls == [] and rig.world.events == []


@pytest.mark.parametrize(
    ("lookup", "message"),
    [
        (_json(200, {"result": []}), "lookup found 0 tunnels"),
        (
            _json(200, {"result": [{"id": "a"}, {"id": "b"}]}),
            "lookup found 2 tunnels",
        ),
        (_json(500, {"result": [{"id": "a"}]}), "lookup failed: HTTP 500"),
        (_json(200, {"result": "nope"}), "lookup failed: HTTP 200"),
        (FakeResponse(200, b"not json"), "lookup failed: HTTP 200"),
        (_json(200, {"result": [{"name": "x"}]}), "returned no usable id"),
        (_json(200, {"result": ["x"]}), "returned no usable id"),
        (_json(200, {"result": [{"id": "../x"}]}), "returned no usable id"),
        (FakeResponse(302, b"", {"Location": "https://evil.test"}), "HTTP 302"),
        (urllib.error.URLError("boom " + S_HOST_TOKEN), "failed: URLError"),
    ],
)
def test_lookup_failures_are_ri020_and_write_nothing(
    tmp_path: Path,
    cloud: FakeCloudInit,
    seam: FakeSeam,
    lookup: Any,
    message: str,
) -> None:
    """Zero, two, malformed or failing lookups block with nothing written."""
    fake = CloudflareFake()
    fake.lookups["main-host-main-1"] = lookup
    rig, _ = zt_rig(tmp_path, cloud, fake)
    assert rig.run() == 2
    assert "RI020 main-1: " in rig.text and message in rig.text
    assert rig.world.events == [] and rig.world.objects.keys() <= {
        ri.ledger_key("main")
    }
    assert not rig.world.contabo_bodies
    assert all(value not in unmasked(rig) for value in SENTINELS)


@pytest.mark.parametrize(
    "answer",
    [
        _json(500, {"errors": [{"message": S_HOST_TOKEN}], "result": S_HOST_TOKEN}),
        _json(200, {"result": 5}),
        _json(200, {"result": "has space"}),
        _json(200, {"result": ""}),
        FakeResponse(200, b"[]"),
        FakeResponse(200, b""),
    ],
)
def test_failing_token_fetch_never_prints_the_token(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam, answer: Any
) -> None:
    """A failing token GET that echoes the token prints nothing of it."""
    fake = CloudflareFake()
    fake.token_answers["id-host-1"] = answer
    rig, _ = zt_rig(tmp_path, cloud, fake)
    assert rig.run() == 2
    assert "RI020 main-1: tunnel main-host-main-1 token fetch failed" in rig.text
    assert S_HOST_TOKEN not in rig.text
    assert rig.world.events == []


def test_ingress_failure_keeps_the_host_token_hidden(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """A later failure still redacts the token that was already fetched."""
    fake = CloudflareFake()
    fake.token_answers["id-ingress"] = _json(404, {"result": S_INGRESS_TOKEN})
    rig, _ = zt_rig(tmp_path, cloud, fake)
    assert rig.run() == 2
    assert rig.ctx.tunnels["main-1"] == {
        "hostToken": S_HOST_TOKEN,
        "ingressToken": None,
    }
    assert S_HOST_TOKEN in rig.ctx.secrets_now()
    assert S_INGRESS_TOKEN not in rig.text
    assert rig.world.events == []


def test_tunnel_tokens_collects_only_set_values() -> None:
    """The helper skips null tokens."""
    tunnels = {"a": {"hostToken": "x", "ingressToken": None}, "b": {"hostToken": "y"}}
    assert ri.tunnel_tokens(tunnels) == ("x", "y")


def test_main_redacts_fetched_tokens_from_a_late_error(
    tmp_path: Path,
    cloud: FakeCloudInit,
    seam: FakeSeam,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The top-level handler scrubs tokens fetched during apply."""
    write_stack_files(tmp_path, main_extra=ZERO_TRUST_ON, **init_main1())
    world = World()
    world.hooks.append(CloudflareFake())
    inputs = build_inputs(
        tmp_path / "scratch", main_extra=ZERO_TRUST_ON, **init_main1()
    )
    inputs = replace(
        inputs,
        root=tmp_path,
        instances={"data": [stack.instance_summary(i) for i in world.instances]},
    )
    approved = ri.build_plan(inputs)

    def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise ri.ReinstallError(f"late failure {S_HOST_TOKEN} {S_INGRESS_TOKEN}")

    monkeypatch.setattr(ri, "_wipe", boom)
    assert _apply_cli(tmp_path, world, approved, env_for()) == 2
    captured = capsys.readouterr()
    assert S_HOST_TOKEN not in captured.err and S_INGRESS_TOKEN not in captured.err
    assert "contabo reinstall refused" in captured.err
    assert f"{MASK}{S_HOST_TOKEN}" in captured.out
    assert not world.contabo_bodies


def test_default_apply_context_has_a_redirect_refusing_opener() -> None:
    """Without an injected opener the context uses the module default."""
    ctx = ri.ApplyContext(
        None,
        None,
        {},
        lambda: NOW,
        (),
        print,
        REVISION,
    )
    assert callable(ctx.opener) and ctx.tunnels == {}


@pytest.mark.usefixtures("cloud", "seam")
def test_plan_lists_the_verified_nodes_sorted(tmp_path: Path) -> None:
    """Accepted nodes with a passing done report appear in the plan's verified."""
    e1, e2 = ledger_entry("main-1"), ledger_entry("main-2", role="join")
    reports = {
        "main-1": done_report("main-1", e1),
        "main-2": done_report("main-2", e2, result="failed"),
    }
    plan = ri.build_plan(
        build_inputs(
            tmp_path, ledger=make_ledger(main_1=e1, main_2=e2), reports=reports
        )
    )
    assert plan["verified"] == ["main-1"]
    # The join roles come from the ledger, whatever the done report says.
    assert plan["joinNodes"] == ["main-2"]


# ------------------------------------------------- main cluster rebuild (issue 751)

REBUILD_KEY = "contabo-clusters:clusterRebuild"
OLD = ("main-1", "main-2", "main-3")


def rebuild(number: int = 1) -> dict[str, Any]:
    """Return the stack-file arguments that set ``clusterRebuild``."""
    return {"main_extra": {REBUILD_KEY: number}}


def entry(
    node: str,
    generation: int = 1,
    status: str = "accepted",
    rebuilt: int | None = None,
    member: int | None = -1,
) -> dict[str, Any]:
    """Return a ledger entry; main-1 is the init, the others join."""
    role = "init" if node == "main-1" else "join"
    extra: dict[str, Any] = {"memberGeneration": generation if member == -1 else member}
    if rebuilt is not None:
        extra["rebuildMember"] = rebuilt
    return ledger_entry(node, generation, role, status, **extra)


def state(
    *entries: dict[str, Any], unverified: tuple[str, ...] = ()
) -> tuple[ri.Ledger, dict[str, Any]]:
    """Return the ledger of main-1..3 in order and ``ok`` reports for them."""
    nodes = dict(zip(OLD, entries, strict=True))
    reports = {
        name: done_report(name, item)
        for name, item in nodes.items()
        if name not in unverified and item["status"] == "accepted"
    }
    return ri.Ledger("main", nodes, '"e0"'), reports


def old_cluster() -> tuple[ri.Ledger, dict[str, Any]]:
    """Return the prod state: three verified members at generation 1, no rebuild."""
    return state(*(entry(name) for name in OLD))


def configured(*generations: int, init: str = "main-1") -> dict[str, Any]:
    """Return ``main_reinstall`` for all three nodes, as the committed file has."""
    return {
        "main_reinstall": {
            name: {"generation": gen, "role": "init" if name == init else "join"}
            for name, gen in zip(OLD, generations, strict=True)
        }
    }


def rebuild_plan(
    tmp_path: Path,
    ledger_and_reports: tuple[ri.Ledger, dict[str, Any]],
    generations: tuple[int, int, int],
    number: int | None = 1,
    init: str = "main-1",
    **kw: Any,
) -> dict[str, Any]:
    """Return the plan of one state, config and optional ``clusterRebuild``."""
    ledger, reports = ledger_and_reports
    extra = {} if number is None else rebuild(number)
    return _plan(
        tmp_path,
        ledger=ledger,
        reports=reports,
        **configured(*generations, init=init),
        **extra,
        **kw,
    )


def after_step1(**kw: Any) -> tuple[ri.Ledger, dict[str, Any]]:
    """Return the state after the rebuild init of main-1 at generation 2."""
    return state(entry("main-1", 2, rebuilt=1), entry("main-2"), entry("main-3"), **kw)


@pytest.mark.usefixtures("cloud", "seam")
class TestClusterRebuild:
    """Issue 751: the one-shot rebuild of main (RI004, RI005, RI017, RI021)."""

    def test_step1_init_needs_the_flag(self, tmp_path: Path) -> None:
        """Without clusterRebuild the verified old cluster refuses the init."""
        plan = rebuild_plan(tmp_path, old_cluster(), (2, 1, 1), None)
        assert codes(plan) == ["RI004"]
        assert plan["verified"] == list(OLD)

    def test_step1_init_starts_the_rebuild(self, tmp_path: Path) -> None:
        """Step 1: old verifications are void, so main-1 inits a new cluster."""
        plan = rebuild_plan(tmp_path, old_cluster(), (2, 1, 1))
        assert plan["findings"] == [] and plan["verified"] == []
        (pending,) = plan["pending"]
        assert (pending["node"], pending["role"], pending["generation"]) == (
            "main-1",
            "init",
            2,
        )
        assert pending["joinServer"] is None and pending["rebuild"] == 1

    def test_step1_under_the_attached_firewall(self, tmp_path: Path) -> None:
        """An attached firewall with unchanged ids raises no RI018 or RI019."""
        attached = firewall_preview(old={"inputs": {"instanceIds": ["101"]}})
        plan = rebuild_plan(
            tmp_path, old_cluster(), (2, 1, 1), preview=with_nodes(attached)
        )
        assert plan["findings"] == []

    def test_a_retargeted_firewall_still_refuses(self, tmp_path: Path) -> None:
        """RI018 and RI019 keep working; void verifications count as unverified."""
        retarget = firewall_preview(old={"inputs": {"instanceIds": ["102"]}})
        plan = rebuild_plan(
            tmp_path, old_cluster(), (2, 1, 1), preview=with_nodes(retarget)
        )
        assert codes(plan) == ["RI018", "RI019"]

    def test_removing_the_flag_keeps_the_recorded_rebuild(self, tmp_path: Path) -> None:
        """Without clusterRebuild the ledger's rebuild stays in force."""
        plan = rebuild_plan(tmp_path, after_step1(), (2, 2, 1), None)
        assert plan["findings"] == [] and plan["verified"] == ["main-1"]
        assert plan["pending"][0]["rebuild"] == 1

    def test_removing_the_flag_never_revives_the_old_cluster(
        self, tmp_path: Path
    ) -> None:
        """Security F1: a stale low-named peer is never the join server."""
        partial = state(entry("main-1"), entry("main-2", 2, rebuilt=1), entry("main-3"))
        plan = rebuild_plan(tmp_path, partial, (1, 2, 2), None)
        assert plan["findings"] == [] and plan["verified"] == ["main-2"]
        assert plan["pending"][0]["joinServer"] == WG_IPS["main-2"]
        assert plan["pending"][0]["rebuild"] == 1
        retarget = firewall_preview(old={"inputs": {"instanceIds": ["102"]}})
        plan = rebuild_plan(
            tmp_path / "fw", partial, (1, 2, 1), None, preview=with_nodes(retarget)
        )
        assert [(f["code"], f["node"]) for f in plan["findings"]] == [
            ("RI019", "main-1"),
            ("RI019", "main-3"),
        ]

    def test_without_any_rebuild_the_rules_are_unchanged(self, tmp_path: Path) -> None:
        """No flag and no marker: a former member still trips RI017."""
        plain = state(entry("main-1", 2), entry("main-2"), entry("main-3"))
        assert codes(rebuild_plan(tmp_path, plain, (2, 2, 1), None)) == ["RI017"]

    def test_step2_join_to_the_rebuilt_init(self, tmp_path: Path) -> None:
        """Step 2: main-2 joins main-1; RI017 is satisfied."""
        plan = rebuild_plan(tmp_path, after_step1(), (2, 2, 1))
        assert plan["findings"] == [] and plan["verified"] == ["main-1"]
        assert plan["pending"][0]["joinServer"] == WG_IPS["main-1"]

    def test_step3_join_to_the_rebuilt_cluster(self, tmp_path: Path) -> None:
        """Step 3: main-3 joins; main-1 and main-2 of the rebuild are its peers."""
        after_step2 = state(
            entry("main-1", 2, rebuilt=1),
            entry("main-2", 2, rebuilt=1),
            entry("main-3"),
        )
        plan = rebuild_plan(tmp_path, after_step2, (2, 2, 2))
        assert plan["findings"] == [] and plan["verified"] == ["main-1", "main-2"]
        assert plan["pending"][0]["joinServer"] == WG_IPS["main-1"]

    def test_the_finished_rebuild_leaves_the_flag_inert(self, tmp_path: Path) -> None:
        """All three rebuilt: with nothing pending the flag changes nothing."""
        done = state(*(entry(name, 2, rebuilt=1) for name in OLD))
        plan = rebuild_plan(tmp_path, done, (2, 2, 2))
        assert plan["findings"] == [] and plan["pending"] == []
        assert plan["verified"] == list(OLD)

    def test_a_join_needs_a_peer_of_the_rebuild(self, tmp_path: Path) -> None:
        """RI005: a join before the rebuild init is verified has no peer."""
        plan = rebuild_plan(tmp_path, after_step1(unverified=("main-1",)), (2, 2, 1))
        assert codes(plan) == ["RI005"]
        plan = rebuild_plan(tmp_path / "old", old_cluster(), (1, 2, 1))
        assert codes(plan) == ["RI005"]

    def test_old_cluster_peers_at_high_generations_stay_void(
        self, tmp_path: Path
    ) -> None:
        """Audit F1: an old-cluster entry at any generation is never a rebuild peer."""
        rolled = state(entry("main-1"), entry("main-2", 2), entry("main-3"))
        plan = rebuild_plan(tmp_path, rolled, (1, 2, 2))
        assert codes(plan) == ["RI005"] and plan["verified"] == []
        reinit = state(entry("main-1", 2), entry("main-2"), entry("main-3"))
        plan = rebuild_plan(tmp_path / "init", reinit, (2, 2, 1))
        assert codes(plan) == ["RI005"]

    def test_a_leftover_flag_cannot_rebuild_again(self, tmp_path: Path) -> None:
        """RI021: after the joins, another init needs a higher clusterRebuild."""
        done = state(*(entry(name, 2, rebuilt=1) for name in OLD))
        plan = rebuild_plan(tmp_path, done, (3, 2, 2))
        assert codes(plan) == ["RI004", "RI021"]
        finding = next(f for f in plan["findings"] if f["code"] == "RI021")
        assert finding["message"].startswith("main-2, main-3 already joined rebuild 1")
        unverified = state(*(entry(name, 2, rebuilt=1) for name in OLD), unverified=OLD)
        plan = rebuild_plan(tmp_path / "unverified", unverified, (3, 2, 2))
        assert codes(plan) == ["RI021"]

    def test_a_lower_flag_is_refused(self, tmp_path: Path) -> None:
        """RI021: clusterRebuild below a recorded rebuild cannot void newer peers."""
        done = state(*(entry(name, 2, rebuilt=2) for name in OLD))
        plan = rebuild_plan(tmp_path, done, (2, 3, 2))
        assert ("RI021", "") in [(f["code"], f["node"]) for f in plan["findings"]]
        assert "below rebuild 2 in the ledger" in plan["findings"][-1]["message"]

    def test_a_higher_flag_may_rebuild_again(self, tmp_path: Path) -> None:
        """A reviewed higher clusterRebuild restarts from a new init."""
        done = state(*(entry(name, 2, rebuilt=1) for name in OLD), unverified=OLD)
        assert rebuild_plan(tmp_path, done, (3, 2, 2), 2)["findings"] == []
        restarted = state(
            entry("main-1", 3, rebuilt=2),
            entry("main-2", 2, rebuilt=1),
            entry("main-3", 2, rebuilt=1),
        )
        plan = rebuild_plan(tmp_path / "join", restarted, (3, 3, 2), 2)
        assert plan["findings"] == [] and plan["verified"] == ["main-1"]

    def test_a_failed_rebuild_init_may_retry(self, tmp_path: Path) -> None:
        """The init node's own entry never blocks its retry (RI021)."""
        accepted = after_step1(unverified=("main-1",))
        rejected = state(
            entry("main-1", 2, "failed", member=1), entry("main-2"), entry("main-3")
        )
        intent = state(
            entry("main-1", 2, "intent", rebuilt=1), entry("main-2"), entry("main-3")
        )
        for index, current in enumerate((accepted, rejected, intent)):
            plan = rebuild_plan(tmp_path / str(index), current, (3, 1, 1))
            assert plan["findings"] == [], index

    def test_a_member_of_the_rebuild_still_needs_removal(self, tmp_path: Path) -> None:
        """RI017: a node that joined under the flag may be a real member."""
        current = state(
            entry("main-1", 2, rebuilt=1),
            entry("main-2", 2, rebuilt=1),
            entry("main-3"),
            unverified=("main-2",),
        )
        assert codes(rebuild_plan(tmp_path, current, (2, 3, 1))) == ["RI017"]

    def test_a_definitely_rejected_join_may_retry(self, tmp_path: Path) -> None:
        """A join rejected under the flag never joined; RI017 stays satisfied."""
        current = state(
            entry("main-1", 2, rebuilt=1),
            entry("main-2", 2, "failed", member=1),
            entry("main-3"),
        )
        assert rebuild_plan(tmp_path, current, (2, 3, 1))["findings"] == []

    def test_a_stuck_join_restarts_from_that_node(self, tmp_path: Path) -> None:
        """Audit F2: an intent join is the next node to move; it inits rebuild 2."""
        stuck = state(
            entry("main-1", 2, rebuilt=1),
            entry("main-2", 2, "intent", rebuilt=1),
            entry("main-3"),
        )
        assert codes(rebuild_plan(tmp_path, stuck, (2, 2, 2))) == ["RI015"]
        plan = rebuild_plan(tmp_path / "init", stuck, (2, 3, 1), 2, init="main-2")
        assert plan["findings"] == [] and plan["verified"] == []
        new_init = state(
            entry("main-1", 2, rebuilt=1),
            {**entry("main-2", 3, rebuilt=2), "role": "init"},
            entry("main-3"),
        )
        plan = rebuild_plan(tmp_path / "m1", new_init, (3, 3, 1), 2, init="main-2")
        assert plan["findings"] == [] and plan["verified"] == ["main-2"]
        assert plan["pending"][0]["joinServer"] == WG_IPS["main-2"]
        plan = rebuild_plan(tmp_path / "m3", new_init, (2, 3, 2), 2, init="main-2")
        assert plan["findings"] == []

    def test_a_join_without_the_flag_inherits_the_marker(self, tmp_path: Path) -> None:
        """Audit P3: a later join is marked; re-adding the same number keeps RI017."""
        current = state(
            entry("main-1", 2, rebuilt=1),
            entry("main-2", 2, rebuilt=1),
            entry("main-3", 1),
        )
        acked = configured(2, 2, 2)
        acked["main_reinstall"]["main-3"]["previousMemberRemoved"] = 2
        ledger, reports = current
        plan = _plan(tmp_path, ledger=ledger, reports=reports, **acked)
        assert plan["findings"] == []
        assert plan["pending"][0]["rebuild"] == 1
        joined = state(
            entry("main-1", 2, rebuilt=1),
            entry("main-2", 2, rebuilt=1),
            entry("main-3", 2, rebuilt=1),
            unverified=("main-3",),
        )
        assert codes(rebuild_plan(tmp_path / "again", joined, (2, 2, 3))) == ["RI017"]
        old, old_reports = old_cluster()
        plan = _plan(tmp_path / "old", ledger=old, reports=old_reports, **acked)
        assert "rebuild" not in plan["pending"][0]

    def test_rehearsal_keeps_its_rules(self, tmp_path: Path) -> None:
        """The rehearsal stack file refuses the key."""
        with pytest.raises(stack.guard.GuardInputError, match="allowed only on main"):
            build_inputs(
                tmp_path,
                stack_name="rehearsal",
                rehearsal_extra={REBUILD_KEY: 1},
            )


def test_entry_record_marks_the_rebuild_membership() -> None:
    """Intent and accepted under a rebuild set rebuildMember; failed keeps it."""
    plan_entry = {
        "generation": 2,
        "role": "init",
        "instanceId": "101",
        "imageId": IMAGE_ID,
        "k3sVersion": PIN,
    }

    def record(
        status: str, previous: dict[str, Any] | None, **extra: Any
    ) -> int | None:
        written = ri._entry_record(
            {**plan_entry, **extra}, status, "k", lambda: NOW, previous
        )
        return written.get("rebuildMember")

    assert record("intent", None, rebuild=1) == 1
    assert record("accepted", None, rebuild=1) == 1
    assert record("failed", None, rebuild=1) is None
    assert record("accepted", None) is None
    assert "rebuildMember" not in ri._entry_record(
        plan_entry, "accepted", "k", lambda: NOW
    )
    marked = entry("main-1", rebuilt=1)
    assert record("failed", marked, rebuild=2) == 1
    assert record("accepted", marked) == 1
    assert record("accepted", marked, rebuild=2) == 2


def test_a_valid_rebuild_member_is_accepted() -> None:
    """Absent, None and an int of at least 1 are valid; anything else is not."""
    for extra in ({}, {"rebuildMember": None}, {"rebuildMember": 3}):
        assert ri._entry_problem("main-1", {**ledger_entry("main-1"), **extra}) is None
    for bad in ("x", 0, True):
        item = {**ledger_entry("main-1"), "rebuildMember": bad}
        assert "rebuildMember" in str(ri._entry_problem("main-1", item))


def test_apply_records_the_rebuild_membership(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """Step 1 applied: the accepted main-1 entry carries rebuildMember 1."""
    ledger, reports = old_cluster()
    rig = make_rig(
        tmp_path,
        cloud,
        ledger=ledger,
        reports=reports,
        main_reinstall={"main-1": {"generation": 2, "role": "init"}},
        **rebuild(),
    )
    assert rig.approved["findings"] == []
    assert rig.run() == 0
    written = rig.ledger()["nodes"]["main-1"]
    assert (written["status"], written["memberGeneration"]) == ("accepted", 2)
    assert written["rebuildMember"] == 1
    assert "rebuildMember" not in rig.ledger()["nodes"]["main-2"]


def test_a_rejected_rebuild_init_records_no_membership(
    tmp_path: Path, cloud: FakeCloudInit, seam: FakeSeam
) -> None:
    """A definite rejection keeps the entry outside the rebuild."""
    ledger, reports = old_cluster()
    rig = make_rig(
        tmp_path,
        cloud,
        ledger=ledger,
        reports=reports,
        main_reinstall={"main-1": {"generation": 2, "role": "init"}},
        **rebuild(),
    )
    rig.world.put_results.append((400, {}))
    assert rig.run() == 1
    written = rig.ledger()["nodes"]["main-1"]
    assert written["status"] == "failed" and "rebuildMember" not in written
