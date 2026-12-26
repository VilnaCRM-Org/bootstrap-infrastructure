"""Render and scan the cloud-init user data of a Contabo k3s node (issue 389).

This module is pure: it reads the repository pins, renders a ``#cloud-config``
document and scans a document before it is sent. It performs no network call
and writes no file.

The user data carries no secret. It holds the non-secret k3s config, the
first-boot script (``scripts/k3s_first_boot.py``), the first-boot parameters
(``/etc/vilna/first-boot.json``) and three presigned URLs: a GET and a DELETE
of the per-node bootstrap object (expiry at most one hour) and a PUT of the
done report (expiry at most seven days). Secrets reach the node through the
bootstrap object, which the first-boot script deletes.
"""

from __future__ import annotations

import base64
import gzip
import ipaddress
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

import yaml

K3S_PIN_RELATIVE = Path("pulumi") / "clusters" / "k3s-pin.json"
VERSIONS_RELATIVE = Path("platform") / "versions.yaml"
MAX_USER_DATA_BYTES = 32 * 1024
GET_DELETE_MAX_EXPIRY = 3600
DONE_MAX_EXPIRY = 604800
CLOUD_CONFIG_HEADER = "#cloud-config"
FIRST_BOOT_SCRIPT_PATH = "/usr/local/lib/vilna/k3s_first_boot.py"
FIRST_BOOT_CONFIG_PATH = "/etc/vilna/first-boot.json"
K3S_CONFIG_PATH = "/etc/rancher/k3s/config.yaml"
AUDIT_POLICY_PATH = "/etc/rancher/k3s/audit-policy.yaml"
# Not below the k3s server directory: a log collector that mounts this directory sees
# no token or key of the cluster.
AUDIT_LOG_PATH = "/var/log/kubernetes/audit/audit.log"
# At most 5 files of 50 MB (the current one and 4 older ones), none older than 3 days.
AUDIT_LOG_LIMITS = {"maxsize": 50, "maxbackup": 4, "maxage": 3}
WIREGUARD_INTERFACE = "wg0"
STACKS = ("main", "rehearsal")
ENVS = ("prod", "test")
ROLES = ("init", "join")
PACKAGES = ("ca-certificates", "git", "nftables", "wireguard-tools")
SNAPSHOT_CRON = "0 */6 * * *"
SNAPSHOT_RETENTION = 56
SHA1_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
URL_RE = re.compile(r"https?://[^\s\"'<>\\,)]+")
TAG_RE = re.compile(r"^(v\d+\.\d+\.\d+)-(k3s\d+)$")
ALLOWED_HOSTS = frozenset({"github.com", "get.helm.sh", "dl.k8s.io"})
PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
PRESIGN_HOST_SUFFIX = ".r2.cloudflarestorage.com"
BOOTSTRAP_PREFIX = "contabo-bootstrap"
BOOTSTRAP_OBJECT_PREFIX = "contabo-bootstrap-objects"
DONE_SUFFIX = ".done.json"
WIREGUARD_NET = ipaddress.ip_network("10.89.0.0/16")


@dataclass(frozen=True)
class ToolPin:
    """One downloadable, sha256-verified file."""

    version: str
    url: str
    sha256: str


@dataclass(frozen=True)
class NodeSpec:
    """Everything the renderer needs to know about one node."""

    stack: str
    env: str
    node: str
    generation: int
    role: str
    wireguard_ip: str
    join_server: str | None
    k3s: ToolPin
    helm: ToolPin
    kubectl: ToolPin
    cloudflared: ToolPin
    etcd_s3_endpoint: str
    etcd_s3_bucket: str
    sealing_fingerprint: str
    repo_url: str
    repo_revision: str
    # The API server writes an audit log (issue 698); off adds nothing to the node.
    api_audit: bool = False


@dataclass(frozen=True)
class BootstrapUrls:
    """The presigned URLs and the object checksum for one node."""

    get_url: str
    delete_url: str
    done_url: str
    object_sha256: str
    nonce: str


def _pin_from(version: str, url: str, sha256: str, label: str) -> ToolPin:
    """Build a pin after checking the checksum and the URL scheme."""
    if not SHA256_RE.match(sha256):
        raise ValueError(f"{label} pin sha256 is not 64 lowercase hex characters")
    if not url.startswith("https://"):
        raise ValueError(f"{label} pin url is not https")
    return ToolPin(version=version, url=url, sha256=sha256)


def _read_json(path: Path) -> dict[str, Any]:
    """Return a JSON object from a file or raise ``ValueError``."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read {path.name}: {type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} is not a JSON object")
    return data


def _read_versions(root: Path) -> dict[str, Any]:
    """Return the parsed ``platform/versions.yaml`` mapping."""
    path = root / VERSIONS_RELATIVE
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"cannot read {path.name}: {type(exc).__name__}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("tools"), dict):
        raise ValueError("platform/versions.yaml has no tools mapping")
    return data


def _tool_entry(versions: dict[str, Any], name: str) -> tuple[str, str]:
    """Return ``(version, linux-amd64 sha256)`` of a tool in versions.yaml."""
    entry = versions["tools"].get(name)
    try:
        return str(entry["version"]), str(entry["sha256"]["linux-amd64"])
    except (KeyError, TypeError) as exc:
        raise ValueError(
            f"platform/versions.yaml has no linux-amd64 {name} pin"
        ) from exc


def load_pins(root: Path) -> tuple[ToolPin, ToolPin, ToolPin, ToolPin]:
    """Return the k3s, helm, kubectl and cloudflared pins at ``root``."""
    raw = _read_json(root / K3S_PIN_RELATIVE)
    try:
        k3s = _pin_from(str(raw["version"]), str(raw["url"]), str(raw["sha256"]), "k3s")
    except KeyError as exc:
        raise ValueError(f"k3s pin has no {exc.args[0]} field") from exc
    versions = _read_versions(root)
    helm_version, helm_sha = _tool_entry(versions, "helm")
    kubectl_version, kubectl_sha = _tool_entry(versions, "kubectl")
    helm = _pin_from(
        f"v{helm_version}",
        f"https://get.helm.sh/helm-v{helm_version}-linux-amd64.tar.gz",
        helm_sha,
        "helm",
    )
    kubectl = _pin_from(
        f"v{kubectl_version}",
        f"https://dl.k8s.io/release/v{kubectl_version}/bin/linux/amd64/kubectl",
        kubectl_sha,
        "kubectl",
    )
    cloudflared_version, cloudflared_sha = _tool_entry(versions, "cloudflared")
    cloudflared = _pin_from(
        cloudflared_version,
        "https://github.com/cloudflare/cloudflared/releases/download/"
        f"{cloudflared_version}/cloudflared-linux-amd64",
        cloudflared_sha,
        "cloudflared",
    )
    return k3s, helm, kubectl, cloudflared


def _expected_k3s_version(root: Path) -> str:
    """Map the k3d node image tag to the k3s release version."""
    versions = _read_versions(root)
    try:
        tag = str(versions["tools"]["k3d"]["node_image"]["tag"])
    except (KeyError, TypeError) as exc:
        raise ValueError("platform/versions.yaml has no k3d node image tag") from exc
    match = TAG_RE.match(tag)
    if match is None:
        raise ValueError("k3d node image tag is not <version>-k3s<n>")
    return f"{match.group(1)}+{match.group(2)}"


def check_k3s_pin(root: Path) -> list[str]:
    """Return RI013 messages; an empty list means the pin matches the k3d tag."""
    try:
        expected = _expected_k3s_version(root)
        pin = load_pins(root)[0]
    except ValueError as exc:
        return [f"k3s pin unreadable: {exc}"]
    messages: list[str] = []
    if pin.version != expected:
        messages.append(
            f"k3s pin {pin.version} differs from the k3d node image tag {expected}"
        )
    tag = quote(pin.version, safe="")
    release = f"https://github.com/k3s-io/k3s/releases/download/{tag}/k3s"
    if pin.url != release:
        messages.append("k3s pin url does not point at the pinned release binary")
    return messages


def _join_problem(spec: NodeSpec) -> bool:
    """Return whether the join server contradicts the role."""
    if (spec.role == "join") != (spec.join_server is not None):
        return True
    return spec.join_server is not None and not _is_wireguard_ip(spec.join_server)


def _validate_spec(spec: NodeSpec) -> None:
    """Raise ``ValueError`` for a spec that cannot produce a safe node."""
    checks = {
        "stack": spec.stack in STACKS,
        "env": spec.env in ENVS,
        "role": spec.role in ROLES,
        "generation": isinstance(spec.generation, int) and spec.generation >= 1,
        "sealing_fingerprint": bool(SHA256_RE.match(spec.sealing_fingerprint)),
        "wireguard_ip": _is_wireguard_ip(spec.wireguard_ip),
        "join_server": not _join_problem(spec),
        "node/etcd_s3": bool(
            spec.node and spec.etcd_s3_endpoint and spec.etcd_s3_bucket
        ),
        "repo_url": spec.repo_url.startswith("https://"),
        "repo_revision": bool(SHA1_RE.match(spec.repo_revision)),
    }
    problems = [name for name, ok in checks.items() if not ok]
    if problems:
        raise ValueError("invalid node spec: " + ", ".join(problems))


def _is_wireguard_ip(value: str) -> bool:
    """Return whether ``value`` is an IPv4 address inside 10.89.0.0/16."""
    try:
        return ipaddress.IPv4Address(value) in WIREGUARD_NET
    except ValueError:
        return False


def _audit_arguments() -> list[str]:
    """Return the ``kube-apiserver-arg`` list of the audit log."""
    return [
        f"audit-policy-file={AUDIT_POLICY_PATH}",
        f"audit-log-path={AUDIT_LOG_PATH}",
        *(f"audit-log-{name}={value}" for name, value in AUDIT_LOG_LIMITS.items()),
    ]


def render_audit_policy() -> str:
    """Return the audit policy without its comments."""
    path = Path(__file__).with_name("k3s_audit_policy.yaml")
    policy = yaml.safe_load(path.read_text(encoding="utf-8"))
    return yaml.safe_dump(policy, sort_keys=False)


def render_k3s_config(spec: NodeSpec) -> str:
    """Return the non-secret ``/etc/rancher/k3s/config.yaml`` text."""
    _validate_spec(spec)
    ip = spec.wireguard_ip
    config: dict[str, Any] = {
        "node-name": spec.node,
        "node-ip": ip,
        "advertise-address": ip,
        "bind-address": ip,
        "tls-san": [ip],
        "flannel-iface": WIREGUARD_INTERFACE,
        "flannel-backend": "vxlan",
        "kubelet-arg": [f"address={ip}"],
        "disable": ["traefik"],
        "secrets-encryption": True,
        "write-kubeconfig-mode": "0600",
        "etcd-s3": True,
        "etcd-s3-endpoint": spec.etcd_s3_endpoint,
        "etcd-s3-bucket": spec.etcd_s3_bucket,
        "etcd-s3-folder": spec.stack,
        "etcd-snapshot-schedule-cron": SNAPSHOT_CRON,
        "etcd-snapshot-retention": SNAPSHOT_RETENTION,
    }
    if spec.role == "init":
        config["cluster-init"] = True
    else:
        config["server"] = f"https://{spec.join_server}:6443"
    if spec.api_audit:
        config["kube-apiserver-arg"] = _audit_arguments()
    return yaml.safe_dump(config, sort_keys=False)


def _pin_dict(pin: ToolPin) -> dict[str, str]:
    """Return a pin as the JSON object first boot reads."""
    return {"version": pin.version, "url": pin.url, "sha256": pin.sha256}


def _first_boot_config(spec: NodeSpec, urls: BootstrapUrls) -> str:
    """Return the JSON text of ``/etc/vilna/first-boot.json``."""
    document = {
        "schema": 1,
        "stack": spec.stack,
        "env": spec.env,
        "node": spec.node,
        "generation": spec.generation,
        "role": spec.role,
        "wireguardIp": spec.wireguard_ip,
        "wireguardInterface": WIREGUARD_INTERFACE,
        "joinServer": spec.join_server,
        "k3s": _pin_dict(spec.k3s),
        "helm": _pin_dict(spec.helm),
        "kubectl": _pin_dict(spec.kubectl),
        "cloudflared": _pin_dict(spec.cloudflared),
        "repoUrl": spec.repo_url,
        "repoRevision": spec.repo_revision,
        "sealingFingerprint": spec.sealing_fingerprint,
        "bootstrap": {
            "getUrl": urls.get_url,
            "deleteUrl": urls.delete_url,
            "doneUrl": urls.done_url,
            "sha256": urls.object_sha256,
            "nonce": urls.nonce,
        },
    }
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def _gz_b64(text: str) -> str:
    """Return gzip (mtime 0, so the output is stable) plus base64 of text."""
    return base64.b64encode(gzip.compress(text.encode("utf-8"), mtime=0)).decode(
        "ascii"
    )


def _file_entry(path: str, permissions: str, text: str) -> dict[str, str]:
    """Return a cloud-init ``write_files`` entry with gz+b64 content."""
    return {
        "path": path,
        "owner": "root:root",
        "permissions": permissions,
        "encoding": "gz+b64",
        "content": _gz_b64(text),
    }


def render_user_data(spec: NodeSpec, urls: BootstrapUrls) -> str:
    """Return the ``#cloud-config`` document; raise ``ValueError`` above 32 KiB."""
    _validate_spec(spec)
    script = Path(__file__).with_name("k3s_first_boot.py").read_text(encoding="utf-8")
    document: dict[str, Any] = {
        "package_update": True,
        "packages": list(PACKAGES),
        "write_files": [
            _file_entry(K3S_CONFIG_PATH, "0600", render_k3s_config(spec)),
            _file_entry(FIRST_BOOT_SCRIPT_PATH, "0700", script),
            _file_entry(FIRST_BOOT_CONFIG_PATH, "0600", _first_boot_config(spec, urls)),
        ],
        "runcmd": [
            [
                "python3",
                "-I",
                FIRST_BOOT_SCRIPT_PATH,
                "--config",
                FIRST_BOOT_CONFIG_PATH,
            ]
        ],
    }
    if spec.api_audit:
        policy = _file_entry(AUDIT_POLICY_PATH, "0600", render_audit_policy())
        document["write_files"].insert(1, policy)
    text = (
        CLOUD_CONFIG_HEADER
        + "\n"
        + yaml.safe_dump(document, sort_keys=False, width=10**9)
    )
    if len(text.encode("utf-8")) > MAX_USER_DATA_BYTES:
        raise ValueError("user data exceeds 32 KiB")
    return text


def _decode_entry(entry: Any) -> tuple[str, str | None, str | None]:
    """Return ``(path, decoded text, problem)`` of one write_files entry."""
    if not isinstance(entry, dict) or not isinstance(entry.get("content"), str):
        return "?", None, "write_files entry without text content"
    path = str(entry.get("path", "?"))
    content = entry["content"]
    encoding = entry.get("encoding", "")
    try:
        if encoding == "gz+b64":
            return path, gzip.decompress(base64.b64decode(content)).decode(), None
        if encoding == "b64":
            return path, base64.b64decode(content).decode(), None
    except (ValueError, OSError, EOFError):
        return path, None, f"{path}: content does not decode as {encoding}"
    if encoding:
        return path, None, f"{path}: unsupported encoding {encoding}"
    return path, content, None


def _decode_texts(user_data: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Return ``(label, text)`` per decoded file (a list, never keyed by path)."""
    texts: list[tuple[str, str]] = []
    problems: list[str] = []
    if not user_data.startswith(CLOUD_CONFIG_HEADER + "\n"):
        problems.append("user data does not start with #cloud-config")
    try:
        document = yaml.safe_load(user_data)
    except yaml.YAMLError:
        return texts, problems + ["user data is not valid YAML"]
    files = document.get("write_files", []) if isinstance(document, dict) else []
    for entry in files if isinstance(files, list) else []:
        path, text, problem = _decode_entry(entry)
        if problem is not None:
            problems.append(problem)
        else:
            texts.append((path, text or ""))
    return texts, problems


def _secret_forms(secret: str) -> set[str]:
    """Return the plain and the JSON-escaped form of a secret value."""
    return {secret, json.dumps(secret)[1:-1]}


def _scan_secrets(
    texts: list[tuple[str, str]], secret_values: Iterable[str]
) -> list[str]:
    """Report secret values and key material found in any text."""
    findings: list[str] = []
    for index, secret in enumerate(v for v in secret_values if v):
        forms = _secret_forms(secret)
        for where, text in texts:
            if any(form in text for form in forms):
                findings.append(f"secret value #{index} found in {where}")
    for where, text in texts:
        if PRIVATE_KEY_RE.search(text):
            findings.append(f"private key block found in {where}")
    return findings


def _expiry(parts: Any) -> int | None:
    """Return ``X-Amz-Expires`` of a split URL, or None."""
    values = parse_qs(parts.query).get("X-Amz-Expires", [])
    return int(values[0]) if len(values) == 1 and values[0].isdigit() else None


def _check_presigned(
    name: str, url: str, limit: int, host: str, key_re: re.Pattern[str]
) -> list[str]:
    """Return findings for one presigned URL of the first-boot parameters."""
    parts = urlsplit(url)
    findings: list[str] = []
    query = parse_qs(parts.query)
    if parts.scheme != "https" or parts.hostname != host or parts.netloc != host:
        findings.append(f"{name} URL is not an https URL on the shared R2 host")
    if not key_re.match(parts.path):
        findings.append(f"{name} URL path is not the expected bootstrap object key")
    if "X-Amz-Signature" not in query:
        findings.append(f"{name} URL is not presigned")
    expiry = _expiry(parts)
    if expiry is None:
        findings.append(f"{name} URL has no valid X-Amz-Expires")
    elif expiry > limit:
        findings.append(f"{name} URL expiry {expiry}s exceeds {limit}s")
    return findings


def _first_boot_document(
    texts: list[tuple[str, str]],
) -> tuple[dict[str, Any], list[str]]:
    """Return the parsed first-boot.json and any problems."""
    raws = [text for where, text in texts if where == FIRST_BOOT_CONFIG_PATH]
    if len(raws) != 1:
        return {}, [f"{FIRST_BOOT_CONFIG_PATH} must appear exactly once"]
    try:
        document = json.loads(raws[0])
        bootstrap = document["bootstrap"]
        values = [bootstrap[k] for k in ("getUrl", "deleteUrl", "doneUrl", "nonce")]
        values += [document["stack"], document["node"]]
    except (ValueError, KeyError, TypeError):
        return {}, [f"{FIRST_BOOT_CONFIG_PATH} has no bootstrap URLs"]
    if not all(isinstance(value, str) and value for value in values):
        return {}, [f"{FIRST_BOOT_CONFIG_PATH} has non-text bootstrap URLs"]
    return document, []


def _scan_urls(texts: list[tuple[str, str]], user_data: str) -> list[str]:
    """Allow the three presigned URLs and a short list of plain hosts."""
    document, findings = _first_boot_document(texts)
    allowed: set[str] = set()
    if document:
        findings += _check_bootstrap(document)
        bootstrap = document["bootstrap"]
        allowed = {bootstrap["getUrl"], bootstrap["deleteUrl"], bootstrap["doneUrl"]}
    for where, text in [("user data", user_data), *texts]:
        for url in URL_RE.findall(text):
            if url not in allowed:
                findings += _check_plain_url(where, url)
    return findings


def _check_bootstrap(document: dict[str, Any]) -> list[str]:
    """Check the three presigned URLs against stack, node, nonce and host."""
    bootstrap = document["bootstrap"]
    parts = urlsplit(bootstrap["getUrl"])
    host = parts.hostname or ""
    bucket = parts.path.split("/")[1] if parts.path.count("/") > 1 else ""
    findings: list[str] = []
    if not host.endswith(PRESIGN_HOST_SUFFIX) or not bucket:
        findings.append("get URL is not an R2 bucket URL")
    tail = [document["stack"], document["node"]]
    plain_dir = "/".join([bucket, BOOTSTRAP_OBJECT_PREFIX, *tail])
    done_dir = "/".join([bucket, BOOTSTRAP_PREFIX, *tail])
    nonce = bootstrap["nonce"]
    plain = re.compile(rf"^{re.escape(f'/{plain_dir}/{nonce}')}\.json$")
    done = re.compile(rf"^{re.escape(f'/{done_dir}/{nonce}')}{re.escape(DONE_SUFFIX)}$")
    findings += _check_presigned(
        "get", bootstrap["getUrl"], GET_DELETE_MAX_EXPIRY, host, plain
    )
    findings += _check_presigned(
        "delete", bootstrap["deleteUrl"], GET_DELETE_MAX_EXPIRY, host, plain
    )
    findings += _check_presigned(
        "done", bootstrap["doneUrl"], DONE_MAX_EXPIRY, host, done
    )
    return findings


def _check_plain_url(where: str, url: str) -> list[str]:
    """Return findings for a URL that is not one of the presigned URLs."""
    parts = urlsplit(url)
    if "x-amz-" in parts.query.lower():
        return [f"unexpected presigned URL for host {parts.hostname} in {where}"]
    host = parts.hostname or ""
    if "@" in parts.netloc:
        return [f"URL with credentials for host {host} in {where}"]
    if parts.scheme != "https" or not (host in ALLOWED_HOSTS or _is_wireguard_ip(host)):
        return [f"URL host {host} is not allowed in {where}"]
    return []


def scan_user_data(user_data: str, secret_values: Iterable[str]) -> list[str]:
    """Return findings for rendered user data; an empty list means clean."""
    texts, findings = _decode_texts(user_data)
    secrets = list(secret_values)
    findings += _scan_secrets([("user data", user_data), *texts], secrets)
    findings += _scan_urls(texts, user_data)
    return findings
