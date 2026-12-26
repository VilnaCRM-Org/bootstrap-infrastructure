"""Unit tests for the Contabo k3s cloud-init renderer and scanner (issue 389).

No network, no credentials: every URL, key and token below is a sentinel.
"""

from __future__ import annotations

import base64
import gzip
import json
import shutil
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import contabo_cloud_init as ci  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
FINGERPRINT = "ab" * 32
REVISION = "0123456789abcdef0123456789abcdef01234567"
SENTINEL_TOKEN = "SENTINEL-CLUSTER-TOKEN-0001"
SENTINEL_KEY = "SENTINEL-S3-SECRET-0002"
HOST = "acct.r2.cloudflarestorage.com"
PREFIX = f"https://{HOST}/bucket/contabo-bootstrap-objects/main/main-2"


def presigned(name: str, expires: int, host: str = HOST) -> str:
    """Return a fake presigned URL (done reports live under their own prefix)."""
    prefix = (
        "contabo-bootstrap"
        if name.endswith(".done.json")
        else ("contabo-bootstrap-objects")
    )
    return (
        f"https://{host}/bucket/{prefix}/main/main-2/{name}"
        f"?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Expires={expires}"
        "&X-Amz-Signature=deadbeef"
    )


def urls(**changes: Any) -> ci.BootstrapUrls:
    """Return valid bootstrap URLs with optional field changes."""
    values: dict[str, Any] = {
        "get_url": presigned("n1.json", 3600),
        "delete_url": presigned("n1.json", 3600),
        "done_url": presigned("n1.done.json", 604800),
        "object_sha256": "cd" * 32,
        "nonce": "n1",
    }
    values.update(changes)
    return ci.BootstrapUrls(**values)


def spec(**changes: Any) -> ci.NodeSpec:
    """Return a valid join node spec with optional field changes."""
    k3s, helm, kubectl, cloudflared = ci.load_pins(REPO)
    values: dict[str, Any] = {
        "stack": "main",
        "env": "prod",
        "node": "main-2",
        "generation": 1,
        "role": "join",
        "wireguard_ip": "10.89.0.2",
        "join_server": "10.89.0.1",
        "k3s": k3s,
        "helm": helm,
        "kubectl": kubectl,
        "cloudflared": cloudflared,
        "etcd_s3_endpoint": HOST,
        "etcd_s3_bucket": "backups-etcd",
        "sealing_fingerprint": FINGERPRINT,
        "repo_url": "https://github.com/VilnaCRM-Org/bootstrap-infrastructure.git",
        "repo_revision": REVISION,
    }
    values.update(changes)
    return ci.NodeSpec(**values)


def init_spec(**changes: Any) -> ci.NodeSpec:
    """Return a valid init node spec."""
    base: dict[str, Any] = {
        "role": "init",
        "join_server": None,
        "node": "main-1",
        "wireguard_ip": "10.89.0.1",
    }
    return spec(**{**base, **changes})


def files_of(user_data: str) -> dict[str, dict[str, str]]:
    """Return the write_files entries by path."""
    document = yaml.safe_load(user_data)
    return {entry["path"]: entry for entry in document["write_files"]}


def decode(entry: dict[str, str]) -> str:
    """Decode a gz+b64 write_files entry."""
    return gzip.decompress(base64.b64decode(entry["content"])).decode()


def rebuild(user_data: str, path: str, text: str, **entry_changes: Any) -> str:
    """Return user data whose file at ``path`` holds ``text`` (gz+b64)."""
    document = yaml.safe_load(user_data)
    for entry in document["write_files"]:
        if entry["path"] == path:
            entry["content"] = base64.b64encode(gzip.compress(text.encode())).decode()
            entry.update(entry_changes)
    return "#cloud-config\n" + yaml.safe_dump(document, width=10**9)


def first_boot(user_data: str) -> dict[str, Any]:
    """Return the decoded first-boot.json."""
    return json.loads(decode(files_of(user_data)[ci.FIRST_BOOT_CONFIG_PATH]))


def with_urls(user_data: str, **changes: str) -> str:
    """Return user data whose first-boot.json URLs are changed."""
    config = first_boot(user_data)
    config["bootstrap"].update(changes)
    return rebuild(user_data, ci.FIRST_BOOT_CONFIG_PATH, json.dumps(config))


# ------------------------------------------------------------------- render


def test_init_config_has_cluster_init_and_no_server() -> None:
    """A1: init renders cluster-init and no server."""
    config = yaml.safe_load(ci.render_k3s_config(init_spec()))
    assert config["cluster-init"] is True
    assert "server" not in config


def test_init_config_never_restores_an_etcd_snapshot() -> None:
    """Issue 751: a rebuild init starts a fresh cluster; old snapshots stay unused."""
    config = yaml.safe_load(ci.render_k3s_config(init_spec()))
    assert not [key for key in config if key.startswith("cluster-reset")]
    assert config["etcd-s3"] is True


def test_join_config_has_server_and_no_cluster_init() -> None:
    """A1 edge: join renders server https://<peer>:6443 only."""
    config = yaml.safe_load(ci.render_k3s_config(spec()))
    assert config["server"] == "https://10.89.0.1:6443"
    assert "cluster-init" not in config


def test_config_listens_on_wireguard_and_holds_no_secret() -> None:
    """D9: bind, node-ip, advertise, flannel, kubelet and tls-san use wg0."""
    text = ci.render_k3s_config(spec())
    config = yaml.safe_load(text)
    ip = "10.89.0.2"
    assert config["node-ip"] == config["advertise-address"] == ip
    assert config["bind-address"] == ip
    assert config["flannel-iface"] == "wg0"
    assert config["flannel-backend"] == "vxlan"
    assert config["kubelet-arg"] == [f"address={ip}"]
    assert config["tls-san"] == [ip]
    assert config["secrets-encryption"] is True
    assert config["disable"] == ["traefik"]
    assert config["etcd-s3"] is True
    assert config["etcd-s3-folder"] == "main"
    assert config["etcd-s3-endpoint"] == HOST
    assert config["etcd-snapshot-schedule-cron"] == "0 */6 * * *"
    assert config["etcd-snapshot-retention"] == 56
    assert config["write-kubeconfig-mode"] == "0600"
    for forbidden in ("token", "etcd-s3-access-key", "etcd-s3-secret-key"):
        assert forbidden not in config


def test_user_data_shape_and_determinism() -> None:
    """The document is #cloud-config, deterministic and runs the script once."""
    first = ci.render_user_data(spec(), urls())
    assert first == ci.render_user_data(spec(), urls())
    assert first.startswith("#cloud-config\n")
    document = yaml.safe_load(first)
    assert document["runcmd"] == [
        [
            "python3",
            "-I",
            ci.FIRST_BOOT_SCRIPT_PATH,
            "--config",
            ci.FIRST_BOOT_CONFIG_PATH,
        ]
    ]
    files = files_of(first)
    assert {e["permissions"] for e in files.values()} == {"0600", "0700"}
    assert files[ci.FIRST_BOOT_SCRIPT_PATH]["permissions"] == "0700"
    assert all(e["encoding"] == "gz+b64" for e in files.values())
    script = (REPO / "scripts" / "k3s_first_boot.py").read_text()
    assert decode(files[ci.FIRST_BOOT_SCRIPT_PATH]) == script
    assert decode(files[ci.K3S_CONFIG_PATH]) == ci.render_k3s_config(spec())


def test_first_boot_json_carries_pins_and_urls() -> None:
    """first-boot.json holds the pins, the three URLs and the fingerprint."""
    data = urls()
    config = first_boot(ci.render_user_data(spec(), data))
    assert config["generation"] == 1
    assert config["role"] == "join"
    assert config["joinServer"] == "10.89.0.1"
    assert config["sealingFingerprint"] == FINGERPRINT
    assert config["repoRevision"] == REVISION
    assert config["k3s"]["version"] == "v1.34.13+k3s1"
    assert config["helm"]["url"].endswith("-linux-amd64.tar.gz")
    assert config["kubectl"]["url"].endswith("/bin/linux/amd64/kubectl")
    assert config["cloudflared"]["url"].endswith("/cloudflared-linux-amd64")
    assert config["cloudflared"]["sha256"] == spec().cloudflared.sha256
    assert config["bootstrap"] == {
        "getUrl": data.get_url,
        "deleteUrl": data.delete_url,
        "doneUrl": data.done_url,
        "sha256": data.object_sha256,
        "nonce": "n1",
    }


def test_render_refuses_oversized_user_data(monkeypatch: pytest.MonkeyPatch) -> None:
    """A document above 32 KiB raises ValueError."""
    assert len(ci.render_user_data(spec(), urls()).encode()) < ci.MAX_USER_DATA_BYTES
    monkeypatch.setattr(ci, "MAX_USER_DATA_BYTES", 100)
    with pytest.raises(ValueError, match="32 KiB"):
        ci.render_user_data(spec(), urls())


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"stack": "other"}, "stack"),
        ({"env": "dev"}, "env"),
        ({"role": "boss"}, "role"),
        ({"generation": 0}, "generation"),
        ({"sealing_fingerprint": "ABC"}, "sealing_fingerprint"),
        ({"wireguard_ip": "192.0.2.1"}, "wireguard_ip"),
        ({"wireguard_ip": "nonsense"}, "wireguard_ip"),
        ({"join_server": None}, "join_server"),
        ({"join_server": "192.0.2.9"}, "join_server"),
        ({"etcd_s3_bucket": ""}, "node/etcd_s3"),
        ({"repo_url": "http://example.test/x.git"}, "repo_url"),
        ({"repo_revision": "main"}, "repo_revision"),
        ({"repo_revision": REVISION.upper()}, "repo_revision"),
    ],
)
def test_invalid_specs_are_refused(changes: dict[str, Any], field: str) -> None:
    """Every invalid field is named in the error."""
    with pytest.raises(ValueError, match=field):
        ci.render_user_data(spec(**changes), urls())


def test_init_with_join_server_is_refused() -> None:
    """Init must not carry a join server."""
    with pytest.raises(ValueError, match="join_server"):
        ci.render_k3s_config(init_spec(join_server="10.89.0.1"))


# --------------------------------------------------------------------- scan


def test_rendered_user_data_scans_clean() -> None:
    """A2: only the three presigned URLs and allowed hosts appear."""
    user_data = ci.render_user_data(spec(), urls())
    assert ci.scan_user_data(user_data, [SENTINEL_TOKEN, "", SENTINEL_KEY]) == []


def test_scan_finds_injected_secret_in_decoded_file() -> None:
    """A secret hidden inside a gz+b64 file is found; its value is not printed."""
    user_data = ci.render_user_data(spec(), urls())
    config = first_boot(user_data)
    config["note"] = SENTINEL_TOKEN
    bad = rebuild(user_data, ci.FIRST_BOOT_CONFIG_PATH, json.dumps(config))
    findings = ci.scan_user_data(bad, [SENTINEL_TOKEN])
    assert findings == [f"secret value #0 found in {ci.FIRST_BOOT_CONFIG_PATH}"]
    assert SENTINEL_TOKEN not in "".join(findings)


# Built at run time so the test file holds no literal private-key header.
PEM_MARKER = "-----BEGIN " + "PRIVATE KEY-----"


def test_scan_finds_secret_in_plain_text_and_pem() -> None:
    """Plain content and private key markers are found."""
    user_data = ci.render_user_data(spec(), urls())
    plain = rebuild(
        user_data,
        ci.K3S_CONFIG_PATH,
        f"x: {SENTINEL_KEY}\n{PEM_MARKER}\n",
    )
    document = yaml.safe_load(plain)
    for entry in document["write_files"]:
        if entry["path"] == ci.K3S_CONFIG_PATH:
            entry["content"] = f"x: {SENTINEL_KEY}\n{PEM_MARKER}\n"
            del entry["encoding"]
    text = "#cloud-config\n" + yaml.safe_dump(document, width=10**9)
    findings = ci.scan_user_data(text, [SENTINEL_KEY])
    assert f"secret value #0 found in {ci.K3S_CONFIG_PATH}" in findings
    assert f"private key block found in {ci.K3S_CONFIG_PATH}" in findings


def test_scan_refuses_expiry_above_limits() -> None:
    """A2 negative and A12: GET/DELETE above 3600 fail; done up to 604800."""
    user_data = ci.render_user_data(spec(), urls())
    long_get = with_urls(user_data, getUrl=presigned("n1.json", 3601))
    assert any(
        "get URL expiry 3601s exceeds 3600s" in f
        for f in ci.scan_user_data(long_get, [])
    )
    long_delete = with_urls(user_data, deleteUrl=presigned("n1.json", 7200))
    assert any(
        "delete URL expiry 7200s" in f for f in ci.scan_user_data(long_delete, [])
    )
    long_done = with_urls(user_data, doneUrl=presigned("n1.done.json", 604801))
    assert any(
        "done URL expiry 604801s exceeds" in f for f in ci.scan_user_data(long_done, [])
    )
    week_done = with_urls(user_data, doneUrl=presigned("n1.done.json", 604800))
    assert ci.scan_user_data(week_done, []) == []


BAD_KEY = "get URL path is not the expected bootstrap object key"


def scan_with(user_data: str, **changes: str) -> list[str]:
    """Scan user data whose first-boot.json URLs are changed."""
    return ci.scan_user_data(with_urls(user_data, **changes), [])


def test_scan_refuses_wrong_key_suffix_nonce_stack_and_bucket() -> None:
    """GET/DELETE live under contabo-bootstrap-objects, PUT under contabo-bootstrap."""
    user_data = ci.render_user_data(spec(), urls())
    swapped = scan_with(
        user_data,
        getUrl=presigned("n1.done.json", 3600),
        doneUrl=presigned("n1.json", 60),
    )
    assert BAD_KEY in swapped
    assert "done URL path is not the expected bootstrap object key" in swapped
    assert BAD_KEY in scan_with(user_data, getUrl=presigned("other.json", 60))
    wrong_stack = presigned("n1.json", 60).replace("/main/", "/rehearsal/")
    assert BAD_KEY in scan_with(user_data, getUrl=wrong_stack)
    wrong_node = presigned("n1.json", 60).replace("main-2", "main-3")
    assert BAD_KEY in scan_with(user_data, getUrl=wrong_node)
    elsewhere = presigned("n1.json", 60).replace("contabo-bootstrap", "state")
    assert BAD_KEY in scan_with(user_data, getUrl=elsewhere)
    old_prefix = presigned("n1.json", 60).replace(
        "contabo-bootstrap-objects", "contabo-bootstrap"
    )
    assert BAD_KEY in scan_with(user_data, getUrl=old_prefix)
    assert "delete URL path is not the expected bootstrap object key" in scan_with(
        user_data, deleteUrl=old_prefix
    )
    done_in_objects = presigned("n1.done.json", 60).replace(
        "contabo-bootstrap/", "contabo-bootstrap-objects/"
    )
    assert "done URL path is not the expected bootstrap object key" in scan_with(
        user_data, doneUrl=done_in_objects
    )
    other_bucket = presigned("n1.json", 60).replace("/bucket/", "/other/")
    assert "delete URL path is not the expected bootstrap object key" in scan_with(
        user_data, getUrl=other_bucket
    )
    suffix = presigned("n1.json", 60) + "/extra"
    assert BAD_KEY in scan_with(user_data, getUrl=suffix.replace("?", "x?", 1))


def test_scan_refuses_host_scheme_userinfo_and_signature_problems() -> None:
    """Shared exact R2 host, https, no userinfo, signature and expiry."""
    user_data = ci.render_user_data(spec(), urls())
    not_shared = "is not an https URL on the shared R2 host"
    other = presigned("n1.json", 60, host="evil.example")
    findings = scan_with(user_data, deleteUrl=other)
    assert f"delete URL {not_shared}" in findings
    findings = scan_with(user_data, getUrl=other)
    assert "get URL is not an R2 bucket URL" in findings
    assert f"delete URL {not_shared}" in findings
    http_url = presigned("n1.json", 60).replace("https", "http")
    assert f"get URL {not_shared}" in scan_with(user_data, getUrl=http_url)
    userinfo = presigned("n1.json", 60).replace("//", "//user:pw@")
    assert f"get URL {not_shared}" in scan_with(user_data, getUrl=userinfo)
    port = presigned("n1.json", 60).replace(HOST, HOST + ":8443")
    assert f"get URL {not_shared}" in scan_with(user_data, getUrl=port)
    unsigned = f"{PREFIX}/n1.json?X-Amz-Expires=60"
    assert "get URL is not presigned" in scan_with(user_data, getUrl=unsigned)
    no_expiry = f"{PREFIX}/n1.json?X-Amz-Signature=aa"
    assert "get URL has no valid X-Amz-Expires" in scan_with(
        user_data, getUrl=no_expiry
    )
    odd = f"{PREFIX}/n1.json?X-Amz-Signature=aa&X-Amz-Expires=abc"
    assert "get URL has no valid X-Amz-Expires" in scan_with(user_data, getUrl=odd)
    no_bucket = f"https://{HOST}/x?X-Amz-Signature=a&X-Amz-Expires=5"
    assert "get URL is not an R2 bucket URL" in scan_with(user_data, getUrl=no_bucket)


def test_scan_refuses_plain_url_with_credentials() -> None:
    """A URL with userinfo is refused even on an allowed host."""
    user_data = ci.render_user_data(spec(), urls())
    bad = rebuild(user_data, ci.K3S_CONFIG_PATH, "# https://user:pw@github.com/x\n")
    assert any("URL with credentials" in f for f in ci.scan_user_data(bad, []))


def test_scan_does_not_let_a_second_file_hide_a_secret() -> None:
    """Files are scanned by index: duplicate paths cannot overwrite each other."""
    user_data = ci.render_user_data(spec(), urls())
    document = yaml.safe_load(user_data)
    extra = dict(document["write_files"][0])
    extra["content"] = base64.b64encode(
        gzip.compress(f"x {SENTINEL_TOKEN}".encode())
    ).decode()
    document["write_files"].insert(0, extra)
    document["write_files"].append(dict(document["write_files"][1]))
    text = "#cloud-config\n" + yaml.safe_dump(document, width=10**9)
    findings = ci.scan_user_data(text, [SENTINEL_TOKEN])
    assert findings == [f"secret value #0 found in {ci.K3S_CONFIG_PATH}"]
    document["write_files"].append(
        [e for e in document["write_files"] if e["path"] == ci.FIRST_BOOT_CONFIG_PATH][
            0
        ]
    )
    twice = "#cloud-config\n" + yaml.safe_dump(document, width=10**9)
    assert f"{ci.FIRST_BOOT_CONFIG_PATH} must appear exactly once" in ci.scan_user_data(
        twice, []
    )


def test_scan_finds_escaped_and_raw_secret_forms() -> None:
    """A secret with quotes is found in its JSON-escaped form and in raw user data."""
    secret = 'tok"en\\x'
    user_data = ci.render_user_data(spec(), urls())
    config = first_boot(user_data)
    config["note"] = secret
    bad = rebuild(user_data, ci.FIRST_BOOT_CONFIG_PATH, json.dumps(config))
    assert ci.scan_user_data(bad, [secret]) == [
        f"secret value #0 found in {ci.FIRST_BOOT_CONFIG_PATH}"
    ]
    raw = user_data + f"\n# {SENTINEL_KEY}\n"
    assert "secret value #0 found in user data" in ci.scan_user_data(
        raw, [SENTINEL_KEY]
    )


def test_scan_refuses_other_presigned_and_foreign_urls() -> None:
    """Only the three presigned URLs and the allowed hosts may appear."""
    user_data = ci.render_user_data(spec(), urls())
    extra = rebuild(user_data, ci.K3S_CONFIG_PATH, f"# {presigned('other.json', 60)}\n")
    assert any("unexpected presigned URL" in f for f in ci.scan_user_data(extra, []))
    foreign = rebuild(user_data, ci.K3S_CONFIG_PATH, "# https://evil.example/x\n")
    assert any(
        "URL host evil.example is not allowed" in f
        for f in ci.scan_user_data(foreign, [])
    )
    insecure = rebuild(user_data, ci.K3S_CONFIG_PATH, "# http://github.com/x\n")
    assert any(
        "URL host github.com is not allowed" in f
        for f in ci.scan_user_data(insecure, [])
    )
    allowed = rebuild(
        user_data, ci.K3S_CONFIG_PATH, "# https://10.89.0.9:6443 https://dl.k8s.io/x\n"
    )
    assert ci.scan_user_data(allowed, []) == []


def test_scan_reports_missing_or_broken_first_boot_json() -> None:
    """The three URLs must be readable from first-boot.json."""
    user_data = ci.render_user_data(spec(), urls())
    document = yaml.safe_load(user_data)
    document["write_files"] = [
        e for e in document["write_files"] if e["path"] != ci.FIRST_BOOT_CONFIG_PATH
    ]
    missing = "#cloud-config\n" + yaml.safe_dump(document)
    assert f"{ci.FIRST_BOOT_CONFIG_PATH} must appear exactly once" in ci.scan_user_data(
        missing, []
    )
    for text in ("not json", json.dumps({"bootstrap": {"getUrl": "x"}}), "[]"):
        broken = rebuild(user_data, ci.FIRST_BOOT_CONFIG_PATH, text)
        assert (
            f"{ci.FIRST_BOOT_CONFIG_PATH} has no bootstrap URLs"
            in ci.scan_user_data(broken, [])
        )
    non_text = json.dumps(
        {
            "stack": "main",
            "node": "main-2",
            "bootstrap": {"getUrl": 1, "deleteUrl": 2, "doneUrl": 3, "nonce": "n"},
        }
    )
    broken = rebuild(user_data, ci.FIRST_BOOT_CONFIG_PATH, non_text)
    assert (
        f"{ci.FIRST_BOOT_CONFIG_PATH} has non-text bootstrap URLs"
        in ci.scan_user_data(broken, [])
    )


def test_scan_reports_document_problems() -> None:
    """Header, YAML and write_files problems are findings."""
    assert "user data does not start with #cloud-config" in ci.scan_user_data(
        "a: 1\n", []
    )
    assert "user data is not valid YAML" in ci.scan_user_data(
        "#cloud-config\n: [\n", []
    )
    plain_list = "#cloud-config\n- 1\n"
    assert f"{ci.FIRST_BOOT_CONFIG_PATH} must appear exactly once" in ci.scan_user_data(
        plain_list, []
    )
    bad_files = "#cloud-config\nwrite_files: nope\n"
    assert f"{ci.FIRST_BOOT_CONFIG_PATH} must appear exactly once" in ci.scan_user_data(
        bad_files, []
    )


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ("text", "write_files entry without text content"),
        ({"path": "/a", "content": 5}, "write_files entry without text content"),
        (
            {"path": "/a", "content": "a", "encoding": "gz+b64"},
            "/a: content does not decode as gz+b64",
        ),
        (
            {"path": "/a", "content": "a", "encoding": "b64"},
            "/a: content does not decode as b64",
        ),
        (
            {"path": "/a", "content": "x", "encoding": "rot13"},
            "/a: unsupported encoding rot13",
        ),
    ],
)
def test_scan_reports_bad_write_files_entries(entry: Any, message: str) -> None:
    """Undecodable or unsupported entries are findings, not exceptions."""
    user_data = "#cloud-config\n" + yaml.safe_dump({"write_files": [entry]})
    assert message in ci.scan_user_data(user_data, [])


def test_scan_decodes_plain_b64_and_truncated_gzip() -> None:
    """b64 entries are decoded and scanned; truncated gzip is a finding."""
    encoded = base64.b64encode(f"x {SENTINEL_TOKEN}".encode()).decode()
    entries = [{"path": "/b", "content": encoded, "encoding": "b64"}]
    user_data = "#cloud-config\n" + yaml.safe_dump({"write_files": entries})
    assert "secret value #0 found in /b" in ci.scan_user_data(
        user_data, [SENTINEL_TOKEN]
    )
    truncated = base64.b64encode(gzip.compress(b"hello world" * 50)[:20]).decode()
    entries = [{"path": "/c", "content": truncated, "encoding": "gz+b64"}]
    user_data = "#cloud-config\n" + yaml.safe_dump({"write_files": entries})
    assert "/c: content does not decode as gz+b64" in ci.scan_user_data(user_data, [])


# --------------------------------------------------------------------- pins


def test_load_pins_matches_repository_files() -> None:
    """The pins come from k3s-pin.json and platform/versions.yaml."""
    k3s, helm, kubectl, cloudflared = ci.load_pins(REPO)
    pin = json.loads((REPO / "pulumi/clusters/k3s-pin.json").read_text())
    versions = yaml.safe_load((REPO / "platform/versions.yaml").read_text())["tools"]
    assert (k3s.version, k3s.url, k3s.sha256) == (
        pin["version"],
        pin["url"],
        pin["sha256"],
    )
    assert helm.sha256 == versions["helm"]["sha256"]["linux-amd64"]
    assert (
        helm.url
        == f"https://get.helm.sh/helm-v{versions['helm']['version']}-linux-amd64.tar.gz"
    )
    assert kubectl.sha256 == versions["kubectl"]["sha256"]["linux-amd64"]
    assert kubectl.url == (
        f"https://dl.k8s.io/release/v{versions['kubectl']['version']}/bin/linux/amd64/kubectl"
    )
    assert cloudflared.version == str(versions["cloudflared"]["version"])
    assert cloudflared.sha256 == versions["cloudflared"]["sha256"]["linux-amd64"]
    assert cloudflared.url == (
        "https://github.com/cloudflare/cloudflared/releases/download/"
        f"{cloudflared.version}/cloudflared-linux-amd64"
    )
    assert urlsplit(cloudflared.url).hostname in ci.ALLOWED_HOSTS


def test_k3s_pin_equals_k3d_node_image_tag() -> None:
    """A8: the committed pin matches the k3d node image tag."""
    assert ci.check_k3s_pin(REPO) == []


def make_root(tmp_path: Path) -> Path:
    """Copy the two pin files to a scratch root."""
    for relative in (ci.K3S_PIN_RELATIVE, ci.VERSIONS_RELATIVE):
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / relative, target)
    return tmp_path


def edit_json(path: Path, **changes: Any) -> None:
    """Update a JSON file."""
    data = json.loads(path.read_text())
    data.update(changes)
    path.write_text(json.dumps(data))


def edit_versions(root: Path, mutate: Any) -> None:
    """Mutate the scratch versions.yaml."""
    path = root / ci.VERSIONS_RELATIVE
    data = yaml.safe_load(path.read_text())
    mutate(data)
    path.write_text(yaml.safe_dump(data))


def test_check_k3s_pin_reports_version_and_url_drift(tmp_path: Path) -> None:
    """A8 negative: another version or URL is reported."""
    root = make_root(tmp_path)
    edit_json(root / ci.K3S_PIN_RELATIVE, version="v1.34.12+k3s1")
    messages = ci.check_k3s_pin(root)
    assert messages[0] == (
        "k3s pin v1.34.12+k3s1 differs from the k3d node image tag v1.34.13+k3s1"
    )
    assert len(messages) == 2
    assert "url" in messages[1]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["tools"]["k3d"]["node_image"].update(tag="latest"),
        lambda d: d["tools"]["k3d"].pop("node_image"),
    ],
)
def test_check_k3s_pin_reports_bad_k3d_tag(tmp_path: Path, mutate: Any) -> None:
    """An unusable k3d tag is reported, not raised."""
    root = make_root(tmp_path)
    edit_versions(root, mutate)
    assert ci.check_k3s_pin(root)[0].startswith("k3s pin unreadable: ")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"sha256": "XYZ"}, "k3s pin sha256 is not 64 lowercase hex characters"),
        ({"url": "http://example.test/k3s"}, "k3s pin url is not https"),
    ],
)
def test_load_pins_refuses_bad_k3s_pin(
    tmp_path: Path, change: dict[str, str], message: str
) -> None:
    """A malformed pin raises ValueError."""
    root = make_root(tmp_path)
    edit_json(root / ci.K3S_PIN_RELATIVE, **change)
    with pytest.raises(ValueError, match=message):
        ci.load_pins(root)


def test_load_pins_refuses_missing_pieces(tmp_path: Path) -> None:
    """Missing files, fields and tool pins raise ValueError."""
    with pytest.raises(ValueError, match="cannot read k3s-pin.json"):
        ci.load_pins(tmp_path)
    root = make_root(tmp_path / "a")
    (root / ci.K3S_PIN_RELATIVE).write_text("[]")
    with pytest.raises(ValueError, match="not a JSON object"):
        ci.load_pins(root)
    (root / ci.K3S_PIN_RELATIVE).write_text("{}")
    with pytest.raises(ValueError, match="no version field"):
        ci.load_pins(root)
    root = make_root(tmp_path / "b")
    (root / ci.VERSIONS_RELATIVE).write_text("tools: 3\n")
    with pytest.raises(ValueError, match="no tools mapping"):
        ci.load_pins(root)
    (root / ci.VERSIONS_RELATIVE).write_text(": [\n")
    with pytest.raises(ValueError, match="cannot read versions.yaml"):
        ci.load_pins(root)
    (root / ci.VERSIONS_RELATIVE).unlink()
    with pytest.raises(ValueError, match="cannot read versions.yaml"):
        ci.load_pins(root)
    root = make_root(tmp_path / "c")
    edit_versions(root, lambda d: d["tools"]["helm"]["sha256"].pop("linux-amd64"))
    with pytest.raises(ValueError, match="no linux-amd64 helm pin"):
        ci.load_pins(root)
    root = make_root(tmp_path / "d")
    edit_versions(root, lambda d: d["tools"].pop("cloudflared"))
    with pytest.raises(ValueError, match="no linux-amd64 cloudflared pin"):
        ci.load_pins(root)


# ------------------------------------------- API server audit log (issue 698)


def test_audit_is_off_by_default() -> None:
    user_data = ci.render_user_data(spec(), urls())
    assert ci.AUDIT_POLICY_PATH not in files_of(user_data)
    assert "kube-apiserver-arg" not in yaml.safe_load(ci.render_k3s_config(spec()))
    assert ci.render_user_data(spec(api_audit=False), urls()) == user_data


@pytest.mark.parametrize("make", [spec, init_spec])
def test_audit_adds_only_the_policy_and_its_arguments(make: Any) -> None:
    off, on = make(), make(api_audit=True)
    config = yaml.safe_load(ci.render_k3s_config(on))
    assert config.pop("kube-apiserver-arg") == [
        "audit-policy-file=/etc/rancher/k3s/audit-policy.yaml",
        "audit-log-path=/var/log/kubernetes/audit/audit.log",
        "audit-log-maxsize=50",
        "audit-log-maxbackup=4",
        "audit-log-maxage=3",
    ]
    assert config == yaml.safe_load(ci.render_k3s_config(off))
    first, second = (ci.render_user_data(on, urls()) for _ in range(2))
    assert first == second
    assert len(first.encode()) < ci.MAX_USER_DATA_BYTES
    plain = ci.render_user_data(off, urls())
    scans = [ci.scan_user_data(text, [SENTINEL_TOKEN]) for text in (first, plain)]
    assert scans[0] == scans[1]
    files = files_of(first)
    policy = files.pop(ci.AUDIT_POLICY_PATH)
    assert policy["permissions"] == "0600"
    assert set(files) == set(files_of(plain))
    source = (REPO / "scripts" / "k3s_audit_policy.yaml").read_text(encoding="utf-8")
    assert yaml.safe_load(decode(policy)) == yaml.safe_load(source)


def test_audit_log_fits_the_disk_budget_of_a_node() -> None:
    limits = ci.AUDIT_LOG_LIMITS
    assert limits["maxsize"] * (limits["maxbackup"] + 1) <= 250


def test_audit_policy_never_logs_content_that_may_be_secret() -> None:
    policy = yaml.safe_load(ci.render_audit_policy())
    rules = policy["rules"]
    first = rules[0]
    assert first["level"] == "Metadata"
    assert not {"users", "userGroups", "verbs", "namespaces"} & set(first)
    secret = {("", "secrets"), ("", "serviceaccounts/token")}
    secret.add(("bitnami.com", "sealedsecrets"))
    named = {
        (entry["group"], name)
        for entry in first["resources"]
        for name in entry["resources"]
    }
    assert named == secret
    assert {rule["level"] for rule in rules} == {"Metadata", "None", "Request"}
    (request,) = [rule for rule in rules if rule["level"] == "Request"]
    assert {(e["group"], *e.get("resources", ["*"])) for e in request["resources"]} == {
        ("", "namespaces"),
        ("admissionregistration.k8s.io", "*"),
        ("argoproj.io", "appprojects"),
        ("networking.k8s.io", "networkpolicies"),
        ("rbac.authorization.k8s.io", "*"),
    }
    assert rules[-1] == {"level": "Metadata"}


def _audit_level(resource: str, verb: str, group: str, name: str) -> str:
    """Return the level of the first rule that matches a request for a core resource."""
    for rule in yaml.safe_load(ci.render_audit_policy())["rules"]:
        kinds = rule.get("resources")
        if (
            not rule.get("nonResourceURLs")
            and (not rule.get("verbs") or verb in rule["verbs"])
            and (not rule.get("userGroups") or group in rule["userGroups"])
            and (not rule.get("users") or name in rule["users"])
            and (
                not kinds
                or any(
                    item["group"] == ""
                    and resource in item.get("resources", [resource])
                    for item in kinds
                )
            )
        ):
            return rule["level"]
    raise AssertionError("no rule matches")


@pytest.mark.parametrize(
    ("resource", "verb", "level"),
    [
        ("secrets", "get", "Metadata"),
        ("secrets", "list", "Metadata"),
        # A shell over a WebSocket is a "get" for the API server.
        ("pods/exec", "get", "Metadata"),
        ("pods/attach", "get", "Metadata"),
        ("pods/portforward", "get", "Metadata"),
        ("pods/proxy", "get", "Metadata"),
        ("services/proxy", "get", "Metadata"),
        ("nodes/proxy", "get", "Metadata"),
        ("pods", "delete", "Metadata"),
        ("namespaces", "delete", "Request"),
        ("pods", "get", "None"),
        ("configmaps", "watch", "None"),
    ],
)
def test_audit_level_for_the_token_of_a_pod(
    resource: str, verb: str, level: str
) -> None:
    user = "system:serviceaccount:crm:default"
    assert _audit_level(resource, verb, "system:serviceaccounts", user) == level
