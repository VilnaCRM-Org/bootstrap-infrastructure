"""Unit tests for the node-side first-boot script (issue 389, S1.8).

Every effect (commands, HTTP, clock, filesystem root) is a fake. Secrets are
sentinel strings that must never reach stdout, stderr, the done report or the
command lines.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import subprocess
import sys
import tarfile
import urllib.error
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import k3s_first_boot as fb  # noqa: E402

VERSION = "v1.34.13+k3s1"
NODE = "main-1"
CERT_BYTES = b"sealing-certificate-der"
CERT_PEM = (
    "-----BEGIN CERTIFICATE-----\n"
    + base64.b64encode(CERT_BYTES).decode()
    + "\n-----END CERTIFICATE-----\n"
)
OTHER_PEM = CERT_PEM.replace("c2VhbGluZy1j", "b3RoZXItY2Vy")
FINGERPRINT = hashlib.sha256(CERT_BYTES).hexdigest()
REVISION = "0123456789abcdef0123456789abcdef01234567"
SENTINELS = {
    "token": "SENTINEL-TOKEN-1",
    "access": "SENTINEL-ACCESS-2",
    "secret": "SENTINEL-S3SECRET-3",
    "key": "SENTINEL-SEALING-KEY-4",
    "app": "SENTINEL-APP-KEY-5",
    "wg": "SENTINEL-WG-PRIVATE-6",
    "host": "SENTINEL-HOST-TUNNEL-7",
    "ingress": "SENTINEL-INGRESS-TUNNEL-8",
}
GET_URL = "https://r2.test/bucket/contabo-bootstrap-objects/main/main-1/n1.json?sig=get"
DELETE_URL = (
    "https://r2.test/bucket/contabo-bootstrap-objects/main/main-1/n1.json?sig=del"
)
DONE_URL = "https://r2.test/bucket/contabo-bootstrap/main/main-1/n1.done.json?sig=put"
K3S_URL = "https://dl.test/k3s"
HELM_URL = "https://dl.test/helm.tgz"
KUBECTL_URL = "https://dl.test/kubectl"
CLOUDFLARED_URL = "https://dl.test/cloudflared"
CONFIG_PATH = "/etc/vilna/first-boot.json"
KUBECTL_PREFIX = [fb.K3S_BIN, "kubectl", "--kubeconfig", fb.KUBECONFIG_WG]
WRITE_VERBS = {"apply", "enable", "mask", "daemon-reload", "stop", "clone", "bootstrap"}


def sha(data: bytes) -> str:
    """Return a SHA-256 hex digest."""
    return hashlib.sha256(data).hexdigest()


def helm_tarball(member: str = "linux-amd64/helm", body: bytes = b"HELM-BIN") -> bytes:
    """Return a gzip tar holding one file."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo(member)
        info.size = len(body)
        tar.addfile(info, io.BytesIO(body))
    return buffer.getvalue()


def tunnel_section(**changes: Any) -> dict[str, Any]:
    """Return an enabled bootstrap cloudflared section."""
    section: dict[str, Any] = {
        "hostToken": SENTINELS["host"],
        "ingressToken": SENTINELS["ingress"],
    }
    section.update(changes)
    return section


def object_document(role: str, node: str = NODE, **changes: Any) -> dict[str, Any]:
    """Return a bootstrap object."""
    document: dict[str, Any] = {
        "cloudflared": None,
        "schema": 1,
        "stack": "main",
        "node": node,
        "generation": 1,
        "role": role,
        "k3s": {
            "token": SENTINELS["token"],
            "etcdS3AccessKeyId": SENTINELS["access"],
            "etcdS3SecretAccessKey": SENTINELS["secret"],
        },
        "sealing": (
            {"cert": CERT_PEM, "key": SENTINELS["key"]} if role == "init" else None
        ),
        "argocdGithubApp": (
            {"appId": "11", "installationId": "22", "privateKey": SENTINELS["app"]}
            if role == "init"
            else None
        ),
        "network": {
            "files": [
                {
                    "path": "/etc/wireguard/wg0.conf",
                    "mode": "0600",
                    "content": SENTINELS["wg"],
                }
            ],
            "units": ["vilna-host-firewall", "wg-quick@wg0"],
            "mask": ["nftables"],
            "interface": "wg0",
        },
    }
    document.update(changes)
    return document


class FakeClock:
    """A clock whose sleep advances monotonic."""

    def __init__(self) -> None:
        """Start at zero."""
        self.now = 0.0

    def monotonic(self) -> float:
        """Return the fake time."""
        return self.now

    def sleep(self, seconds: float) -> None:
        """Advance the fake time."""
        self.now += seconds


class Node:
    """A fake node: filesystem under tmp_path, commands, HTTP and cluster."""

    def __init__(
        self,
        tmp_path: Path,
        role: str = "init",
        node: str = NODE,
        tunnel: bool = False,
    ) -> None:
        """Create the config file and the default healthy world."""
        self.root = tmp_path
        self.role = role
        self.node = node
        self.clock = FakeClock()
        self.out: list[str] = []
        self.calls: list[list[str]] = []
        self.stdins: list[bytes] = []
        self.requests: list[tuple[str, str]] = []
        self.events: list[str] = []
        self.reports: list[dict[str, Any]] = []
        self.applied: list[dict[str, Any]] = []
        self.fail: dict[tuple[str, ...], int] = {}
        self.head = REVISION
        self.wg_up = True
        self.writes_kubeconfig = True
        self.ready = True
        self.nodes = {node: VERSION}
        self.secrets: list[str] = [] if role == "init" else [CERT_PEM]
        self.apps_ok = True
        cloudflared = tunnel_section() if tunnel else None
        self.object_body = json.dumps(
            object_document(role, node, cloudflared=cloudflared)
        ).encode()
        self.object_status = 200
        self.delete_status = 204
        self.put_status = 200
        self.get_hook: Any = None
        self.k3s_bin = b"K3S-BIN"
        self.helm_tar = helm_tarball()
        self.kubectl_bin = b"KUBECTL-BIN"
        self.cloudflared_bin = b"CLOUDFLARED-BIN"
        self.write_config()

    def write_config(self, **changes: Any) -> None:
        """Write first-boot.json for the current binaries and object."""
        document: dict[str, Any] = {
            "schema": 1,
            "stack": "main",
            "env": "prod",
            "node": self.node,
            "generation": 1,
            "role": self.role,
            "wireguardIp": "10.89.0.2",
            "wireguardInterface": "wg0",
            "joinServer": None if self.role == "init" else "10.89.0.1",
            "k3s": {"version": VERSION, "url": K3S_URL, "sha256": sha(self.k3s_bin)},
            "helm": {
                "version": "v3.22.1",
                "url": HELM_URL,
                "sha256": sha(self.helm_tar),
            },
            "kubectl": {
                "version": "v1.34.13",
                "url": KUBECTL_URL,
                "sha256": sha(self.kubectl_bin),
            },
            "cloudflared": {
                "version": "2026.12.0",
                "url": CLOUDFLARED_URL,
                "sha256": sha(self.cloudflared_bin),
            },
            "repoUrl": "https://github.com/Example-Org/bootstrap-infrastructure.git",
            "repoRevision": REVISION,
            "sealingFingerprint": FINGERPRINT,
            "bootstrap": {
                "getUrl": GET_URL,
                "deleteUrl": DELETE_URL,
                "doneUrl": DONE_URL,
                "sha256": sha(self.object_body),
                "nonce": "n1",
            },
        }
        document.update(changes)
        path = self.root / CONFIG_PATH.lstrip("/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document), encoding="utf-8")

    @property
    def host(self) -> fb.Host:
        """Return the fake host."""
        return fb.Host(
            runner=self.run,
            http=self.http,
            clock=fb.Clock(self.clock.monotonic, self.clock.sleep),
            root=self.root,
            out=self.out.append,
        )

    def reset(self) -> None:
        """Forget recorded calls (keep the world)."""
        self.calls.clear()
        self.requests.clear()
        self.events.clear()
        self.out.clear()

    # -------------------------------------------------------------- commands

    def run(
        self, argv: Any, stdin: bytes | None = None, timeout: float = 120
    ) -> fb.RunResult:
        """Fake command runner."""
        argv = list(argv)
        self.calls.append(argv)
        if stdin is not None:
            self.stdins.append(stdin)
        for prefix, code in self.fail.items():
            if tuple(argv[: len(prefix)]) == prefix:
                return fb.RunResult(code)
        if argv[:4] == KUBECTL_PREFIX:
            return self.kubectl(argv[4:], stdin)
        return self.other(argv)

    def other(self, argv: list[str]) -> fb.RunResult:
        """Non-kubectl commands."""
        if argv[0] == "ip":
            self.events.append("ip")
            line = "3: wg0 inet 10.89.0.2/32 scope global wg0\n"
            return fb.RunResult(0, line if self.wg_up else "")
        if argv == [fb.K3S_BIN, "--version"]:
            if not (self.root / fb.K3S_BIN.lstrip("/")).exists():
                return fb.RunResult(127)
            return fb.RunResult(0, f"k3s version {VERSION} (abc)\ngo version go1\n")
        if argv == ["systemctl", "enable", "--now", "k3s"] and self.writes_kubeconfig:
            path = self.root / fb.KUBECONFIG.lstrip("/")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                "clusters:\n- cluster:\n    server: https://127.0.0.1:6443\n  name: d\n"
            )
        if argv[0] == "git" and "init" in argv:
            (self.root / argv[-1].lstrip("/")).mkdir(parents=True, exist_ok=True)
        if argv[0] == "git" and "rev-parse" in argv:
            return fb.RunResult(0, self.head + "\n")
        if "bootstrap" in argv:
            self.events.append("bootstrap")
        if argv == ["systemctl", "disable", "--now", "k3s"]:
            self.events.append("stop-k3s")
        return fb.RunResult(0)

    def kubectl(self, args: list[str], stdin: bytes | None) -> fb.RunResult:
        """Fake ``k3s kubectl``."""
        if args[:2] == ["get", "node"]:
            status = "True" if self.ready else "False"
            body = {"status": {"conditions": [{"type": "Ready", "status": status}]}}
            return fb.RunResult(0, json.dumps(body))
        if args[:2] == ["get", "nodes"]:
            self.events.append("get-nodes")
            items = [
                {
                    "metadata": {"name": name},
                    "status": {"nodeInfo": {"kubeletVersion": version}},
                }
                for name, version in self.nodes.items()
            ]
            return fb.RunResult(0, json.dumps({"items": items}))
        if "secret" in args:
            self.events.append("get-secret")
            items = [
                {"data": {"tls.crt": base64.b64encode(pem.encode()).decode()}}
                for pem in self.secrets
            ]
            return fb.RunResult(0, json.dumps({"items": items}))
        if args[0] == "apply":
            return self.apply(stdin)
        return self.applications()

    def apply(self, stdin: bytes | None) -> fb.RunResult:
        """Record a server-side apply."""
        manifest = json.loads(stdin or b"{}")
        self.applied.append(manifest)
        self.events.append(f"apply-{manifest['metadata']['name']}")
        if manifest["metadata"]["name"] == "sealing-key-bootstrap":
            cert = base64.b64decode(manifest["data"]["tls.crt"]).decode()
            self.secrets.append(cert)
        return fb.RunResult(0)

    def applications(self) -> fb.RunResult:
        """Fake the Applications query."""
        state = ("Synced", "Healthy") if self.apps_ok else ("OutOfSync", "Progressing")
        items = [
            {
                "metadata": {"name": name},
                "status": {
                    "sync": {"status": state[0]},
                    "health": {"status": state[1]},
                },
            }
            for name in ("root", "argocd")
        ]
        return fb.RunResult(0, json.dumps({"items": items}))

    # ------------------------------------------------------------------ http

    def http(
        self,
        method: str,
        url: str,
        body: bytes | None = None,
        headers: Any = None,
    ) -> fb.HttpResponse:
        """Fake HTTP."""
        self.requests.append((method, url))
        if self.get_hook is not None:
            override = self.get_hook(method, url)
            if override is not None:
                return override
        if (method, url) == ("GET", GET_URL):
            self.events.append("get-object")
            return fb.HttpResponse(self.object_status, self.object_body)
        if method == "DELETE":
            self.events.append("delete-object")
            return fb.HttpResponse(self.delete_status)
        if method == "PUT":
            self.events.append("put-report")
            self.reports.append(json.loads(body or b"{}"))
            return fb.HttpResponse(self.put_status)
        downloads = {
            K3S_URL: self.k3s_bin,
            HELM_URL: self.helm_tar,
            KUBECTL_URL: self.kubectl_bin,
            CLOUDFLARED_URL: self.cloudflared_bin,
        }
        return fb.HttpResponse(200, downloads[url])

    # --------------------------------------------------------------- helpers

    def main(self) -> int:
        """Run main against this node."""
        return fb.main(["--config", CONFIG_PATH], host=self.host)

    def verbs(self) -> set[str]:
        """Return write-like command words of the recorded calls."""
        return {word for call in self.calls for word in call if word in WRITE_VERBS}

    def tree(self) -> dict[str, bytes]:
        """Return every file below root except the config."""
        return {
            str(p.relative_to(self.root)): p.read_bytes()
            for p in sorted(self.root.rglob("*"))
            if p.is_file()
        }

    def transcript(self, captured: str = "") -> str:
        """Return everything printed or sent that must stay secret-free."""
        argv = " ".join(" ".join(call) for call in self.calls)
        reports = json.dumps(self.reports)
        return "\n".join(self.out) + argv + reports + captured


def assert_no_secrets(text: str) -> None:
    """Fail when any sentinel secret appears in text."""
    for name, value in SENTINELS.items():
        assert value not in text, name


# ----------------------------------------------------------- full flows


def test_init_first_boot_runs_every_step_in_order(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A fresh init node runs all steps, deletes the object, reports ok."""
    node = Node(tmp_path)
    assert node.main() == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert_no_secrets(node.transcript(captured.out))
    events = node.events
    assert events.index("get-object") < events.index("delete-object")
    assert events.index("delete-object") < events.index("ip")
    assert events.index("apply-sealing-key-bootstrap") < events.index("bootstrap")
    assert events.index("bootstrap") < events.index("put-report")
    assert events[-1] == "put-report"
    assert [(m, u) for m, u in node.requests if m != "GET"] == [
        ("DELETE", DELETE_URL),
        ("PUT", DONE_URL),
    ]
    assert node.out[-1] == "first-boot: complete"


def test_init_first_boot_writes_files_and_applies_manifests(tmp_path: Path) -> None:
    """Secrets go to the 0600 drop-in; manifests go on stdin; tools installed."""
    node = Node(tmp_path)
    assert node.main() == 0
    secrets = node.root / fb.K3S_SECRETS.lstrip("/")
    assert secrets.stat().st_mode & 0o777 == 0o600
    text = secrets.read_text()
    assert f'token: "{SENTINELS["token"]}"' in text
    assert f'etcd-s3-access-key: "{SENTINELS["access"]}"' in text
    assert f'etcd-s3-secret-key: "{SENTINELS["secret"]}"' in text
    wg = node.root / "etc/wireguard/wg0.conf"
    assert wg.read_text() == SENTINELS["wg"] and wg.stat().st_mode & 0o777 == 0o600
    assert (node.root / "usr/local/bin/k3s").read_bytes() == b"K3S-BIN"
    assert (node.root / "usr/local/bin/helm").read_bytes() == b"HELM-BIN"
    assert (node.root / "usr/local/bin/kubectl").read_bytes() == b"KUBECTL-BIN"
    assert (node.root / "usr/local/bin/k3s").stat().st_mode & 0o777 == 0o755
    assert "wg-quick@wg0.service" in (node.root / fb.K3S_UNIT.lstrip("/")).read_text()
    assert not (node.root / fb.OBJECT_COPY.lstrip("/")).exists()
    names = [m["metadata"]["name"] for m in node.applied]
    assert names == ["sealing-key-bootstrap", "argocd", "repo-creds"]
    sealing, namespace, creds = node.applied
    assert sealing["type"] == "kubernetes.io/tls"
    assert sealing["metadata"]["namespace"] == "kube-system"
    assert sealing["metadata"]["labels"] == {
        "sealedsecrets.bitnami.com/sealed-secrets-key": "active"
    }
    assert namespace["kind"] == "Namespace"
    assert creds["stringData"]["url"] == "https://github.com/Example-Org"
    assert creds["stringData"]["githubAppPrivateKey"] == SENTINELS["app"]
    assert ["systemctl", "mask", "--now", "--", "nftables"] in node.calls
    assert [
        "systemctl",
        "enable",
        "--now",
        "--",
        "vilna-host-firewall",
        "wg-quick@wg0",
    ] in node.calls
    bootstrap = next(c for c in node.calls if "bootstrap" in c)
    assert bootstrap[:2] == ["python3", "-I"]
    assert bootstrap[bootstrap.index("--env") + 1] == "prod"
    assert bootstrap[bootstrap.index("--kubeconfig") + 1] == fb.KUBECONFIG_WG


def test_done_report_is_last_and_holds_no_secret(tmp_path: Path) -> None:
    """A11: the report has the contract fields and no secret."""
    node = Node(tmp_path)
    assert node.main() == 0
    assert len(node.reports) == 1
    assert node.reports[0] == {
        "schema": 1,
        "stack": "main",
        "node": NODE,
        "generation": 1,
        "nonce": "n1",
        "result": "ok",
        "failedCheck": None,
        "k3sVersion": VERSION,
        "kubeletVersions": {NODE: VERSION},
        "sealingFingerprint": FINGERPRINT,
        "applications": {
            "root": {"sync": "Synced", "health": "Healthy"},
            "argocd": {"sync": "Synced", "health": "Healthy"},
        },
    }
    assert_no_secrets(json.dumps(node.reports))
    final = node.root / "var/lib/vilna/first-boot/generation-1.done"
    assert final.exists()
    assert (node.root / "var/lib/vilna/first-boot/g1/report.done").exists()


def test_second_run_changes_nothing(tmp_path: Path) -> None:
    """A3: the rerun issues no write command, no request, and says no change."""
    node = Node(tmp_path)
    assert node.main() == 0
    before = node.tree()
    node.reset()
    assert node.main() == 0
    assert node.out[-1] == "first-boot: no change"
    assert node.verbs() == set()
    assert node.requests == []
    assert node.tree() == before
    assert node.stdins[-1:] != [] and all(
        c[:4] == KUBECTL_PREFIX or c[0] == "ip" for c in node.calls
    )


def test_join_first_boot_applies_nothing_and_verifies(tmp_path: Path) -> None:
    """A7: join never applies keys or Argo CD, but verifies health and key."""
    node = Node(tmp_path, role="join", node="main-2")
    node.nodes = {"main-1": VERSION, "main-2": VERSION}
    assert node.main() == 0
    assert node.applied == []
    assert not any(c[0] == "git" or "bootstrap" in c for c in node.calls)
    assert not (node.root / "usr/local/bin/helm").exists()
    report = node.reports[0]
    assert report["result"] == "ok"
    assert report["applications"] == {}
    assert report["sealingFingerprint"] == FINGERPRINT
    assert report["kubeletVersions"] == {"main-1": VERSION, "main-2": VERSION}


def test_join_without_sealing_key_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A join node must find the cluster's key Secret."""
    node = Node(tmp_path, role="join", node="main-2")
    node.secrets = []
    assert node.main() == 1
    assert "sealing key missing on cluster" in capsys.readouterr().err
    assert node.applied == []


# ------------------------------------------------------ sealing and versions


def test_sealing_mismatch_exits_3_and_runs_nothing_later(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A4: another installed fingerprint exits 3 before any later step."""
    node = Node(tmp_path)
    node.secrets = [OTHER_PEM]
    assert node.main() == 3
    assert capsys.readouterr().err == "first-boot: sealing key mismatch\n"
    assert node.applied == []
    assert not any(c[0] == "git" or "bootstrap" in c for c in node.calls)
    assert node.events.count("delete-object") == 1
    assert not (node.root / "var/lib/vilna/first-boot/g1/sealing.done").exists()


@pytest.mark.parametrize("pinned_first", [True, False])
def test_renewed_sealing_keys_pass_when_pinned_one_is_among_them(
    tmp_path: Path, pinned_first: bool
) -> None:
    """Several active keys pass if the pinned fingerprint is one of them."""
    node = Node(tmp_path, role="join", node="main-2")
    node.secrets = [CERT_PEM, OTHER_PEM] if pinned_first else [OTHER_PEM, CERT_PEM]
    boot = fb.FirstBoot(node.host, fb.load_config(node.host, CONFIG_PATH))
    assert boot.sealing_fingerprints()
    assert boot.facts["fingerprint"] == FINGERPRINT


def test_several_sealing_keys_none_pinned_exit_3(tmp_path: Path) -> None:
    """With no active key matching the pin the check exits 3."""
    node = Node(tmp_path, role="join", node="main-2")
    node.secrets = [OTHER_PEM, "not a certificate"]
    assert node.main() == 3


def test_unparsable_installed_key_counts_as_mismatch(tmp_path: Path) -> None:
    """A Secret whose certificate cannot be read is a mismatch."""
    node = Node(tmp_path)
    node.secrets = ["not a certificate"]
    assert node.main() == 3


def test_init_refuses_object_cert_with_other_fingerprint(tmp_path: Path) -> None:
    """The object's own cert must match the expected fingerprint before apply."""
    node = Node(tmp_path)
    document = object_document("init")
    document["sealing"]["cert"] = OTHER_PEM
    node.object_body = json.dumps(document).encode()
    node.write_config()
    assert node.main() == 3
    assert node.applied == []


def test_version_mismatch_after_join_stops_k3s_reports_and_exits_5(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A13: a peer on another version stops k3s, uploads failed, exits 5."""
    node = Node(tmp_path, role="join", node="main-2")
    node.nodes = {"main-1": "v1.34.12+k3s1", "main-2": VERSION}
    assert node.main() == 5
    err = capsys.readouterr().err
    assert err == (f"first-boot: kubelet version mismatch (pin {VERSION}): main-1\n")
    assert "stop-k3s" in node.events
    assert ["systemctl", "disable", "--now", "k3s"] in node.calls
    assert ["systemctl", "stop", "k3s"] not in node.calls
    assert "get-secret" not in node.events
    assert len(node.reports) == 1
    assert node.reports[0]["result"] == "failed"
    assert node.reports[0]["failedCheck"] == "kubelet-version"
    assert node.reports[0]["kubeletVersions"]["main-1"] == "v1.34.12+k3s1"
    assert not (node.root / "var/lib/vilna/first-boot/g1/k3s.done").exists()


def test_verify_only_rerun_reports_version_drift_without_writing(
    tmp_path: Path,
) -> None:
    """After completion a drifted version exits 5 without stop or upload."""
    node = Node(tmp_path)
    assert node.main() == 0
    node.reset()
    node.nodes["main-9"] = "v9"
    assert node.main() == 5
    assert node.verbs() == set()
    assert node.requests == []


def test_verify_failure_uploads_failed_report_for_applications(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Applications that never sync fail after a bounded wait with a report."""
    node = Node(tmp_path)
    node.apps_ok = False
    assert node.main() == 1
    assert "Applications not Synced and Healthy within 600s" in capsys.readouterr().err
    assert node.reports[-1]["result"] == "failed"
    assert node.reports[-1]["failedCheck"] == "applications"
    assert 600 <= node.clock.now < 700
    assert not (node.root / "var/lib/vilna/first-boot/generation-1.done").exists()
    node.apps_ok = True
    node.object_status = 404
    node.reset()
    assert node.main() == 0
    assert "get-object" not in node.events


def test_existing_binary_but_missing_unit_still_writes_unit(tmp_path: Path) -> None:
    """A partial first run: version matches, unit missing -> unit, reload, enable."""
    node = Node(tmp_path)
    binary = node.root / fb.K3S_BIN.lstrip("/")
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_bytes(node.k3s_bin)
    binary.chmod(0o755)
    assert node.main() == 0
    unit = node.root / fb.K3S_UNIT.lstrip("/")
    assert "wg-quick@wg0.service" in unit.read_text()
    calls = node.calls
    reload_at = calls.index(["systemctl", "daemon-reload"])
    assert reload_at < calls.index(["systemctl", "enable", "--now", "k3s"])


def test_verify_without_any_sealing_secret_fails(tmp_path: Path) -> None:
    """Verify requires a key Secret to exist."""
    node = Node(tmp_path, role="join", node="main-2")
    node.nodes = {"main-2": VERSION}
    boot = fb.FirstBoot(node.host, fb.load_config(node.host, CONFIG_PATH))
    node.secrets = []
    with pytest.raises(fb.FirstBootError) as caught:
        boot.verify(report_failures=True)
    assert caught.value.check == "sealing-fingerprint"
    assert node.reports[-1]["failedCheck"] == "sealing-fingerprint"


# --------------------------------------------------------- checksums, bounds


def test_object_checksum_mismatch_exits_before_any_install(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A5: an object with another SHA-256 stops everything."""
    node = Node(tmp_path)
    node.object_body = b"tampered"
    node.write_config(
        bootstrap={
            **json.loads((tmp_path / CONFIG_PATH.lstrip("/")).read_text())["bootstrap"],
            "sha256": "0" * 64,
        }
    )
    assert node.main() == 1
    assert capsys.readouterr().err == "first-boot: bootstrap object checksum mismatch\n"
    assert node.calls == []
    assert not (node.root / fb.OBJECT_COPY.lstrip("/")).exists()


@pytest.mark.parametrize("which", ["k3s", "helm", "kubectl"])
def test_binary_checksum_mismatch_exits_before_installing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], which: str
) -> None:
    """A5: a download with another SHA-256 is never installed."""
    node = Node(tmp_path)
    config = json.loads((tmp_path / CONFIG_PATH.lstrip("/")).read_text())
    config[which]["sha256"] = "f" * 64
    node.write_config(**{which: config[which]})
    assert node.main() == 1
    assert capsys.readouterr().err == f"first-boot: {which} checksum mismatch\n"
    installed = node.root / "usr/local/bin" / which
    assert not installed.exists()
    if which == "k3s":
        assert ["systemctl", "enable", "--now", "k3s"] not in node.calls


def test_wireguard_never_ready_fails_after_bounded_wait(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A6: the wait for wg0 is bounded and k3s is never installed."""
    node = Node(tmp_path)
    node.wg_up = False
    assert node.main() == 1
    assert "wg0 did not carry 10.89.0.2 within 300s" in capsys.readouterr().err
    assert 300 <= node.clock.now < 320
    assert not (node.root / "usr/local/bin/k3s").exists()


def test_node_never_ready_fails_after_bounded_wait(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The Ready wait is bounded."""
    node = Node(tmp_path)
    node.ready = False
    assert node.main() == 1
    assert f"node {NODE} not Ready within 600s" in capsys.readouterr().err
    assert 600 <= node.clock.now < 620


# ----------------------------------------------------- object availability


def test_object_gone_and_step_unmarked_exits_4(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A10: a missing object with an unmarked step exits 4."""
    node = Node(tmp_path)
    node.object_status = 404
    assert node.main() == 4
    assert capsys.readouterr().err == (
        "first-boot: bootstrap object unavailable; bump the generation\n"
    )
    assert node.requests == [("GET", GET_URL)]
    assert node.clock.now == 0


def test_object_fetch_failures_other_than_403_404_exit_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Exit 4 is only for 403/404; 5xx, 410 and network errors are exit 1."""
    node = Node(tmp_path)
    node.object_status = 503
    assert node.main() == 1
    assert capsys.readouterr().err == "first-boot: bootstrap object fetch failed\n"
    assert len(node.requests) == fb.RETRY_ATTEMPTS
    assert node.clock.now == (fb.RETRY_ATTEMPTS - 1) * fb.RETRY_DELAY
    gone = Node(tmp_path / "g")
    gone.object_status = 410
    assert gone.main() == 1
    assert "bootstrap object fetch failed" in capsys.readouterr().err
    down = Node(tmp_path / "d")
    down.get_hook = lambda m, u: (_ for _ in ()).throw(OSError("down"))
    assert down.main() == 1
    assert "bootstrap object fetch failed" in capsys.readouterr().err
    assert down.calls == []


def test_object_forbidden_exits_4(tmp_path: Path) -> None:
    """An expired presigned URL (403) exits 4."""
    node = Node(tmp_path)
    node.object_status = 403
    assert node.main() == 4


def test_remote_delete_happens_right_after_fetch_and_rerun_works(
    tmp_path: Path,
) -> None:
    """A failed early DELETE leaves the local copy; the rerun deletes again."""
    node = Node(tmp_path)
    node.delete_status = 500
    assert node.main() == 1
    assert node.events == [
        "get-object",
        "delete-object",
        "delete-object",
        "delete-object",
        "delete-object",
    ]
    assert (node.root / fb.OBJECT_COPY.lstrip("/")).exists()
    assert not (node.root / "var/lib/vilna/first-boot/g1/fetch.done").exists()
    node.delete_status = 204
    node.object_status = 404
    node.reset()
    assert node.main() == 0
    assert "get-object" not in node.events
    assert node.events.count("delete-object") == 1
    assert not (node.root / fb.OBJECT_COPY.lstrip("/")).exists()
    assert (node.root / "var/lib/vilna/first-boot/g1/cleanup.done").exists()


def test_object_gone_after_delete_marked_rerun_succeeds(tmp_path: Path) -> None:
    """A10: after the delete step the rerun needs no object."""
    node = Node(tmp_path)
    assert node.main() == 0
    (node.root / "var/lib/vilna/first-boot/generation-1.done").unlink()
    (node.root / "var/lib/vilna/first-boot/g1/report.done").unlink()
    node.object_status = 404
    node.reset()
    assert node.main() == 0
    assert "get-object" not in node.events
    assert node.out[-1] == "first-boot: complete"


def test_object_gone_with_unmarked_network_exits_4(tmp_path: Path) -> None:
    """A10: delete marked but an earlier step unmarked and object gone exits 4."""
    node = Node(tmp_path)
    assert node.main() == 0
    state = node.root / "var/lib/vilna/first-boot"
    (state / "generation-1.done").unlink()
    (state / "g1/network.done").unlink()
    node.object_status = 404
    assert node.main() == 4


def test_local_object_copy_serves_a_rerun_after_a_failure(tmp_path: Path) -> None:
    """A failure after the fetch keeps a 0600 copy; the rerun skips the GET."""
    node = Node(tmp_path)
    node.fail[("systemctl", "enable", "--now", "k3s")] = 1
    assert node.main() == 1
    copy = node.root / fb.OBJECT_COPY.lstrip("/")
    assert copy.stat().st_mode & 0o777 == 0o600
    node.fail.clear()
    node.object_status = 404
    node.reset()
    assert node.main() == 0
    assert "get-object" not in node.events


def test_object_for_another_node_or_invalid_is_refused(tmp_path: Path) -> None:
    """Identity and JSON checks on the object."""
    node = Node(tmp_path)
    node.object_body = json.dumps(object_document("init", node="main-3")).encode()
    node.write_config()
    assert node.main() == 1
    other = Node(tmp_path / "b")
    other.object_body = b"not json"
    other.write_config()
    assert other.main() == 1
    third = Node(tmp_path / "c")
    third.object_body = b"[]"
    third.write_config()
    assert third.main() == 1


def test_missing_network_section_and_bad_sections(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Missing or malformed sections fail with a one-line reason."""
    base = object_document("init")
    cases = {
        "network": (
            {**base, "network": None},
            "bootstrap object has no network section",
        ),
        "k3s": ({**base, "k3s": {"token": "x"}}, "bootstrap k3s section is incomplete"),
        "iface": (
            {**base, "network": {**base["network"], "interface": "eth0"}},
            "bootstrap network section is invalid",
        ),
        "units": (
            {**base, "network": {**base["network"], "units": ["a b"]}},
            "bootstrap network section is invalid",
        ),
        "mask": (
            {**base, "network": {**base["network"], "mask": "nftables"}},
            "bootstrap network section is invalid",
        ),
        "files": (
            {**base, "network": {**base["network"], "files": {}}},
            "bootstrap network section is invalid",
        ),
    }
    for index, (document, reason) in enumerate(cases.values()):
        node = Node(tmp_path / str(index))
        node.object_body = json.dumps(document).encode()
        node.write_config()
        assert node.main() == 1
        assert reason in capsys.readouterr().err


@pytest.mark.parametrize(
    "entry",
    [
        "text",
        {"mode": "0600", "content": "x"},
        {"path": "relative", "mode": "0600", "content": "x"},
        {"path": "/etc/../x", "mode": "0600", "content": "x"},
        {"path": "/etc/x", "mode": "zz", "content": "x"},
        {"path": "/etc/x", "mode": "0600", "content": 5},
        {"path": 5, "mode": "0600", "content": "x"},
        {"path": "/etc/passwd", "mode": "0600", "content": "x"},
        {"path": "/etc/wireguardx/a", "mode": "0600", "content": "x"},
        {"path": "/etc/wireguard/", "mode": "0600", "content": "x"},
        {"path": "/etc/wireguard//a", "mode": "0600", "content": "x"},
        {"path": "/etc/wireguard/./a", "mode": "0600", "content": "x"},
        {"path": "/etc/wireguard/../x", "mode": "0600", "content": "x"},
        {"path": "/etc/wireguard/a", "mode": "0666", "content": "x"},
        {"path": "/etc/wireguard/a", "mode": "0700", "content": "x"},
        {"path": "/etc/systemd/system/other.service", "mode": "0644", "content": "x"},
        {"path": "/usr/local/bin/k3s", "mode": "0644", "content": "x"},
    ],
)
def test_invalid_network_file_entries_are_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], entry: Any
) -> None:
    """Each malformed file entry stops the network step."""
    node = Node(tmp_path)
    document = object_document("init")
    document["network"]["files"] = [entry]
    node.object_body = json.dumps(document).encode()
    node.write_config()
    assert node.main() == 1
    assert "bootstrap network file is invalid" in capsys.readouterr().err
    assert "systemctl" not in {c[0] for c in node.calls}


def test_missing_sealing_and_github_sections_on_init(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Init needs the sealing and GitHub App sections to be complete."""
    base = object_document("init")
    cases = [
        (
            {**base, "sealing": {"cert": CERT_PEM}},
            "bootstrap sealing section is incomplete",
        ),
        ({**base, "sealing": None}, "bootstrap object has no sealing section"),
        (
            {**base, "argocdGithubApp": {"appId": "1"}},
            "bootstrap GitHub App section is incomplete",
        ),
    ]
    for index, (document, reason) in enumerate(cases):
        node = Node(tmp_path / str(index))
        node.object_body = json.dumps(document).encode()
        node.write_config()
        assert node.main() == 1
        assert reason in capsys.readouterr().err


# ------------------------------------------------------- command failures


@pytest.mark.parametrize(
    ("prefix", "reason"),
    [
        (("systemctl", "daemon-reload"), "systemctl daemon-reload failed (exit 7)"),
        (("systemctl", "mask"), "systemctl mask failed (exit 7)"),
        (
            ("systemctl", "enable", "--now", "--"),
            "systemctl enable units failed (exit 7)",
        ),
        (
            ("systemctl", "enable", "--now", "k3s"),
            "systemctl enable k3s failed (exit 7)",
        ),
        (("git", "init"), "git init failed (exit 7)"),
        (("git", "-C"), "git fetch failed (exit 7)"),
        (("python3", "-I"), "platform bootstrap failed (exit 7)"),
        (
            (fb.K3S_BIN, "kubectl", "--kubeconfig", fb.KUBECONFIG_WG, "apply"),
            "apply sealing key failed (exit 7)",
        ),
    ],
)
def test_command_failures_exit_1_with_one_line(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    prefix: tuple[str, ...],
    reason: str,
) -> None:
    """A failing command ends first boot with its fixed reason."""
    node = Node(tmp_path)
    node.fail[prefix] = 7
    assert node.main() == 1
    err = capsys.readouterr().err
    assert err == f"first-boot: {reason}\n"
    assert_no_secrets(node.transcript(err))


def test_repo_credential_apply_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing namespace apply stops the Argo CD step."""
    node = Node(tmp_path)
    original = node.apply
    state = {"count": 0}

    def flaky(stdin: bytes | None) -> fb.RunResult:
        state["count"] += 1
        return fb.RunResult(9) if state["count"] == 2 else original(stdin)

    node.apply = flaky  # type: ignore[method-assign]
    assert node.main() == 1
    assert "apply namespace argocd failed (exit 9)" in capsys.readouterr().err


def test_helm_archive_problems(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Archive without the helm member, directory member, empty file, garbage."""
    directory = io.BytesIO()
    with tarfile.open(fileobj=directory, mode="w:gz") as tar:
        info = tarfile.TarInfo("linux-amd64/helm")
        info.type = tarfile.DIRTYPE
        tar.addfile(info)
    archives = [
        helm_tarball(member="other/helm"),
        directory.getvalue(),
        helm_tarball(body=b""),
        b"not a tarball",
    ]
    for index, archive in enumerate(archives):
        node = Node(tmp_path / str(index))
        node.helm_tar = archive
        node.write_config()
        assert node.main() == 1
        assert "helm archive has no helm binary" in capsys.readouterr().err


def test_kubectl_read_failures(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Unreadable node or secret listings are failures, not crashes."""
    node = Node(tmp_path)
    node.fail[(*KUBECTL_PREFIX, "get", "nodes")] = 1
    assert node.main() == 1
    assert "kubectl get nodes failed" in capsys.readouterr().err
    broken = Node(tmp_path / "b")
    original = broken.kubectl
    broken.kubectl = (
        lambda args, stdin: (  # type: ignore[method-assign]
            fb.RunResult(0, "garbage")
            if args[:2] == ["get", "nodes"]
            else original(args, stdin)
        )
    )
    assert broken.main() == 1
    assert "kubectl get nodes failed" in capsys.readouterr().err
    empty = Node(tmp_path / "c")
    empty.nodes = {}
    assert empty.main() == 1
    assert "kubectl get nodes failed" in capsys.readouterr().err
    secrets = Node(tmp_path / "d")
    secrets.fail[(*KUBECTL_PREFIX, "-n", "kube-system")] = 1
    assert secrets.main() == 1
    assert "kubectl get secret failed" in capsys.readouterr().err
    garbage = Node(tmp_path / "e")
    original = garbage.kubectl
    garbage.kubectl = lambda args, stdin: (  # type: ignore[method-assign]
        fb.RunResult(0, "garbage") if "secret" in args else original(args, stdin)
    )
    assert garbage.main() == 1
    assert "kubectl get secret failed" in capsys.readouterr().err


def test_node_ready_and_applications_tolerate_garbage(tmp_path: Path) -> None:
    """Unparsable kubectl output means not ready, not a crash."""
    node = Node(tmp_path)
    boot = fb.FirstBoot(node.host, fb.load_config(node.host, CONFIG_PATH))
    kubeconfig = node.root / fb.KUBECONFIG.lstrip("/")
    kubeconfig.parent.mkdir(parents=True)
    kubeconfig.write_text("server: https://127.0.0.1:6443\n")
    node.kubectl = lambda args, stdin: fb.RunResult(0, "garbage")  # type: ignore[method-assign]
    assert boot.node_ready() is False
    assert boot.apps_healthy() is False


# ------------------------------------------------------- http and delete


def test_delete_and_upload_failures(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing DELETE or done upload fails first boot after bounded retries."""
    node = Node(tmp_path)
    node.delete_status = 403
    assert node.main() == 1
    assert "bootstrap object delete failed" in capsys.readouterr().err
    upload = Node(tmp_path / "u")
    upload.put_status = 403
    assert upload.main() == 1
    assert "done report upload failed" in capsys.readouterr().err
    assert not (upload.root / "var/lib/vilna/first-boot/generation-1.done").exists()


def test_delete_accepts_not_found(tmp_path: Path) -> None:
    """A 404 on DELETE means the object is already gone."""
    node = Node(tmp_path)
    node.delete_status = 404
    assert node.main() == 0


def test_requests_retry_five_hundreds_and_network_errors(tmp_path: Path) -> None:
    """Transient failures are retried a bounded number of times."""
    node = Node(tmp_path)
    calls = {"n": 0}

    def hook(method: str, url: str) -> fb.HttpResponse | None:
        if (method, url) == ("GET", GET_URL):
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("down")
            if calls["n"] == 2:
                return fb.HttpResponse(503)
        return None

    node.get_hook = hook
    assert node.main() == 0
    assert calls["n"] == 3
    always = Node(tmp_path / "x")
    always.get_hook = lambda m, u: (
        (_ for _ in ()).throw(OSError("down")) if u == K3S_URL else None
    )
    assert always.main() == 1
    assert always.requests.count(("GET", K3S_URL)) == fb.RETRY_ATTEMPTS


def test_download_status_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-200 download is a failure with the tool name."""
    node = Node(tmp_path)
    node.get_hook = lambda m, u: fb.HttpResponse(404) if u == KUBECTL_URL else None
    assert node.main() == 1
    assert "kubectl download failed" in capsys.readouterr().err


# ---------------------------------------------------------- unit helpers


def test_load_config_errors(tmp_path: Path) -> None:
    """Missing, broken and invalid-role configs are refused."""
    node = Node(tmp_path)
    host = node.host
    with pytest.raises(fb.FirstBootError, match="first-boot config is invalid"):
        fb.load_config(host, "/missing.json")
    (tmp_path / "bad.json").write_text("{}")
    with pytest.raises(fb.FirstBootError):
        fb.load_config(host, "/bad.json")
    for changes in ({"role": "boss"}, {"generation": 0}):
        node.write_config(**changes)
        with pytest.raises(fb.FirstBootError):
            fb.load_config(host, CONFIG_PATH)


def test_certificate_fingerprint_edge_cases() -> None:
    """Chains use the first certificate; bad input gives None."""
    assert fb.certificate_fingerprint(CERT_PEM + OTHER_PEM) == FINGERPRINT
    assert fb.certificate_fingerprint("nothing") is None
    bad = "-----BEGIN CERTIFICATE-----\n@@@\n-----END CERTIFICATE-----\n"
    assert fb.certificate_fingerprint(bad) is None


def test_write_file_is_idempotent(tmp_path: Path) -> None:
    """An identical write changes nothing; another mode or content rewrites."""
    node = Node(tmp_path)
    boot = fb.FirstBoot(node.host, fb.load_config(node.host, CONFIG_PATH))
    assert boot.write_file("/etc/x/y", b"a", 0o600) is True
    assert boot.write_file("/etc/x/y", b"a", 0o600) is False
    assert boot.write_file("/etc/x/y", b"a", 0o644) is True
    assert boot.write_file("/etc/x/y", b"b", 0o644) is True
    assert not list((tmp_path / "etc/x").glob(".*"))


def test_wait_until_is_bounded(tmp_path: Path) -> None:
    """The poll helper gives up at the deadline and returns early on success."""
    node = Node(tmp_path)
    boot = fb.FirstBoot(node.host, fb.load_config(node.host, CONFIG_PATH))
    assert boot.wait_until(lambda: False, 12, 5) is False
    assert 12 <= node.clock.now < 20
    ticks = iter([False, True])
    assert boot.wait_until(lambda: next(ticks), 100, 5) is True


def test_system_runner_maps_outcomes(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real runner never uses a shell and maps failures to codes."""
    seen: dict[str, Any] = {}

    def fake_run(argv: list[str], **kwargs: Any) -> Any:
        seen.update(kwargs, argv=argv)
        return subprocess.CompletedProcess(argv, 3, b"out", b"err\xff")

    monkeypatch.setattr(fb.subprocess, "run", fake_run)
    result = fb.system_runner(["x", "y"], stdin=b"in", timeout=5)
    assert (result.returncode, result.stdout) == (3, "out")
    assert seen["argv"] == ["x", "y"] and seen["input"] == b"in"
    assert "shell" not in seen and seen["capture_output"] is True

    def missing(argv: list[str], **kwargs: Any) -> Any:
        raise FileNotFoundError

    monkeypatch.setattr(fb.subprocess, "run", missing)
    assert fb.system_runner(["x"]).returncode == 127

    def slow(argv: list[str], **kwargs: Any) -> Any:
        raise subprocess.TimeoutExpired(argv, 1)

    monkeypatch.setattr(fb.subprocess, "run", slow)
    assert fb.system_runner(["x"]).returncode == 124


def test_system_http_maps_outcomes(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real client refuses plain http and returns HTTP errors as statuses."""
    assert fb.system_http("GET", "http://insecure.test/x").status == 400

    class Reply:
        status = 200

        def read(self) -> bytes:
            return b"body"

        def __enter__(self) -> Reply:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

    monkeypatch.setattr(fb.urllib.request, "urlopen", lambda request, timeout: Reply())
    response = fb.system_http("PUT", "https://x.test/a", b"d", {"Content-Type": "t"})
    assert (response.status, response.body) == (200, b"body")

    def refused(request: Any, timeout: float) -> Any:
        raise urllib.error.HTTPError("https://x.test", 403, "no", {}, None)  # type: ignore[arg-type]

    monkeypatch.setattr(fb.urllib.request, "urlopen", refused)
    assert fb.system_http("GET", "https://x.test/a").status == 403


def test_system_host_wires_the_real_effects(capsys: pytest.CaptureFixture[str]) -> None:
    """The real host uses the system runner, http client and root."""
    host = fb.system_host()
    assert host.runner is fb.system_runner and host.http is fb.system_http
    assert host.root == Path("/") and host.path("/etc/x") == Path("/etc/x")
    host.out("line")
    assert capsys.readouterr().out == "line\n"
    assert host.clock.monotonic() >= 0


def test_main_reports_unexpected_errors_in_one_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unexpected exception becomes a one-line failure without a trace."""
    node = Node(tmp_path)
    node.http = lambda *a, **k: 1 / 0  # type: ignore[method-assign]
    assert node.main() == 1
    assert capsys.readouterr().err == "first-boot: unexpected ZeroDivisionError\n"


def test_main_requires_config_argument() -> None:
    """The CLI refuses a missing --config."""
    with pytest.raises(SystemExit) as caught:
        fb.parse_args([])
    assert caught.value.code == 2


def test_secret_listing_with_error_exit_is_a_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-zero kubectl exit fails even when stdout looks valid."""
    node = Node(tmp_path)
    original = node.kubectl
    node.kubectl = lambda args, stdin: (  # type: ignore[method-assign]
        fb.RunResult(1, '{"items": []}') if "secret" in args else original(args, stdin)
    )
    assert node.main() == 1
    assert "kubectl get secret failed" in capsys.readouterr().err


def test_kubectl_uses_a_wireguard_kubeconfig(tmp_path: Path) -> None:
    """k3s-wg.yaml is k3s.yaml with the server on the WireGuard IP (0600)."""
    node = Node(tmp_path)
    assert node.main() == 0
    source = (node.root / fb.KUBECONFIG.lstrip("/")).read_text()
    target = node.root / fb.KUBECONFIG_WG.lstrip("/")
    assert "https://127.0.0.1:6443" in source
    assert target.read_text() == source.replace("127.0.0.1", "10.89.0.2")
    assert target.stat().st_mode & 0o777 == 0o600
    kubectl_calls = [c for c in node.calls if c[1:2] == ["kubectl"]]
    assert kubectl_calls
    assert all(c[:4] == KUBECTL_PREFIX for c in kubectl_calls)
    assert all(fb.KUBECONFIG not in c for c in node.calls)


def test_missing_k3s_kubeconfig_keeps_waiting_then_fails(tmp_path: Path) -> None:
    """Without k3s.yaml the node never becomes Ready within the bound."""
    node = Node(tmp_path)
    node.writes_kubeconfig = False
    assert node.main() == 1
    assert not (node.root / fb.KUBECONFIG_WG.lstrip("/")).exists()
    assert 600 <= node.clock.now < 620


def test_allowed_network_files_and_modes(tmp_path: Path) -> None:
    """Allowlisted paths and modes are written; /etc/wireguard/ is forced 0600."""
    node = Node(tmp_path)
    document = object_document("init")
    cases = {
        "/etc/wireguard/wg0.conf": "0644",
        "/etc/vilna/net.json": "0644",
        "/etc/systemd/system/k3s.service.d/10-net.conf": "0640",
        "/etc/systemd/system/wg-quick@wg0.service.d/10.conf": "0600",
        "/etc/systemd/system/vilna-host-firewall.service": "0644",
        "/usr/local/lib/vilna/fw.py": "0640",
    }
    document["network"]["files"] = [
        {"path": path, "mode": mode, "content": "x"} for path, mode in cases.items()
    ]
    node.object_body = json.dumps(document).encode()
    node.write_config()
    assert node.main() == 0
    for path, mode in cases.items():
        written = node.root / path.lstrip("/")
        expected = 0o600 if path.startswith("/etc/wireguard/") else int(mode, 8)
        assert written.stat().st_mode & 0o777 == expected, path


@pytest.mark.parametrize("unit", ["-evil", "a b", "x\n", "", ".hidden", "--now"])
def test_unit_names_must_start_alphanumeric_and_fullmatch(unit: str) -> None:
    """Names that could be read as options or contain whitespace are refused."""
    assert fb.FirstBoot.names([unit]) is False
    assert fb.FirstBoot.names(["wg-quick@wg0", "nftables.service"]) is True
    assert fb.FirstBoot.names("nftables") is False


def test_empty_unit_lists_skip_mask_and_enable(tmp_path: Path) -> None:
    """With no units to mask or enable only daemon-reload runs."""
    node = Node(tmp_path)
    document = object_document("init")
    document["network"]["units"] = []
    document["network"]["mask"] = []
    node.object_body = json.dumps(document).encode()
    node.write_config()
    assert node.main() == 0
    assert ["systemctl", "daemon-reload"] in node.calls
    assert not any(c[:2] == ["systemctl", "mask"] for c in node.calls)
    assert not any(
        c[:3] == ["systemctl", "enable", "--now"] and "k3s" not in c for c in node.calls
    )


def test_write_file_never_follows_a_planted_temp_symlink(tmp_path: Path) -> None:
    """A symlink at the temp path is replaced, not followed."""
    node = Node(tmp_path)
    boot = fb.FirstBoot(node.host, fb.load_config(node.host, CONFIG_PATH))
    victim = tmp_path / "victim"
    victim.write_text("keep")
    target = tmp_path / "etc/x/y"
    target.parent.mkdir(parents=True)
    (target.parent / ".y.tmp").symlink_to(victim)
    assert boot.write_file("/etc/x/y", b"new", 0o600) is True
    assert victim.read_text() == "keep"
    assert target.read_bytes() == b"new" and not target.is_symlink()
    assert target.stat().st_mode & 0o777 == 0o600


def test_repository_is_fetched_at_the_pinned_revision(tmp_path: Path) -> None:
    """git init, shallow fetch of the sha, detached checkout; no clone of main."""
    node = Node(tmp_path)
    assert node.main() == 0
    repo = "/var/lib/vilna/first-boot/g1/repo"
    git = [c for c in node.calls if c[0] == "git"]
    url = "https://github.com/Example-Org/bootstrap-infrastructure.git"
    assert git == [
        ["git", "init", "--quiet", repo],
        ["git", "-C", repo, "fetch", "--quiet", "--depth", "1", url, REVISION],
        ["git", "-C", repo, "checkout", "--quiet", "--detach", "FETCH_HEAD"],
        ["git", "-C", repo, "rev-parse", "HEAD"],
    ]
    assert not any("clone" in c or "--branch" in c for c in node.calls)


def test_revision_mismatch_after_checkout_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """HEAD must equal the pinned revision before bootstrap runs."""
    node = Node(tmp_path)
    node.head = "f" * 40
    assert node.main() == 1
    assert capsys.readouterr().err == "first-boot: repository revision mismatch\n"
    assert not any("bootstrap" in c for c in node.calls)


@pytest.mark.parametrize("revision", ["main", "ABC", "0" * 39, "g" * 40])
def test_config_requires_a_full_lowercase_revision(
    tmp_path: Path, revision: str
) -> None:
    """repoRevision must be 40 lowercase hex characters."""
    node = Node(tmp_path)
    node.write_config(repoRevision=revision)
    with pytest.raises(fb.FirstBootError, match="config is invalid"):
        fb.load_config(node.host, CONFIG_PATH)


# ------------------------------------------------------------ host tunnel


def first_index(calls: list[list[str]], argv: list[str]) -> int:
    """Return the index of the first call equal to ``argv``."""
    return calls.index(argv)


def test_disabled_tunnel_skips_host_tunnel_and_secret(tmp_path: Path) -> None:
    """A null cloudflared section installs nothing and applies no Secret."""
    node = Node(tmp_path)
    assert node.main() == 0
    assert (node.root / "var/lib/vilna/first-boot/g1/host_tunnel.done").exists()
    assert not (node.root / fb.CLOUDFLARED_BIN.lstrip("/")).exists()
    assert not (node.root / fb.CLOUDFLARED_CREDENTIAL.lstrip("/")).exists()
    assert not (node.root / fb.CLOUDFLARED_UNIT.lstrip("/")).exists()
    assert CLOUDFLARED_URL not in [url for _, url in node.requests]
    assert all("vilna-host-tunnel.service" not in " ".join(c) for c in node.calls)
    assert [m["metadata"]["name"] for m in node.applied] == [
        "sealing-key-bootstrap",
        "argocd",
        "repo-creds",
    ]
    assert "first-boot: host tunnel disabled" in node.out


def test_missing_cloudflared_key_counts_as_disabled(tmp_path: Path) -> None:
    """An object without the key (an older object) skips the step."""
    node = Node(tmp_path)
    document = json.loads(node.object_body)
    del document["cloudflared"]
    node.object_body = json.dumps(document).encode()
    node.write_config(
        bootstrap={
            "getUrl": GET_URL,
            "deleteUrl": DELETE_URL,
            "doneUrl": DONE_URL,
            "sha256": sha(node.object_body),
            "nonce": "n1",
        }
    )
    assert node.main() == 0
    assert not (node.root / fb.CLOUDFLARED_UNIT.lstrip("/")).exists()


def test_init_node_installs_host_tunnel_and_applies_ingress_secret(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """D7: binary, 0600 token, hardened unit, then the init-only Secret."""
    node = Node(tmp_path, tunnel=True)
    assert node.main() == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    leaked = node.transcript(captured.out)
    assert SENTINELS["host"] not in leaked
    assert SENTINELS["ingress"] not in leaked
    binary = node.root / fb.CLOUDFLARED_BIN.lstrip("/")
    assert binary.read_bytes() == b"CLOUDFLARED-BIN"
    assert binary.stat().st_mode & 0o777 == 0o755
    token = node.root / fb.CLOUDFLARED_CREDENTIAL.lstrip("/")
    assert token.read_text() == SENTINELS["host"]
    assert token.stat().st_mode & 0o777 == 0o600
    unit = node.root / fb.CLOUDFLARED_UNIT.lstrip("/")
    assert unit.stat().st_mode & 0o777 == 0o644
    text = unit.read_text()
    for line in (
        "After=network-online.target",
        "Wants=network-online.target",
        "DynamicUser=yes",
        "LoadCredential=token:/etc/vilna/cloudflared/host.token",
        "ExecStart=/usr/local/bin/cloudflared tunnel --no-autoupdate "
        "--metrics 127.0.0.1:20241 run --token-file ${CREDENTIALS_DIRECTORY}/token",
        "Restart=always",
        "RestartSec=5",
        "NoNewPrivileges=yes",
        "ProtectSystem=strict",
        "ProtectHome=yes",
        "PrivateTmp=yes",
        "CapabilityBoundingSet=",
        "RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK",
        "WantedBy=multi-user.target",
    ):
        assert line in text.splitlines()
    assert SENTINELS["host"] not in text
    calls = node.calls
    reload_at = first_index(calls, ["systemctl", "daemon-reload"])
    enable = ["systemctl", "enable", "--now", "vilna-host-tunnel.service"]
    k3s_enable = ["systemctl", "enable", "--now", "k3s"]
    wg_enable = [
        "systemctl",
        "enable",
        "--now",
        "--",
        "vilna-host-firewall",
        "wg-quick@wg0",
    ]
    assert (
        first_index(calls, wg_enable)
        < first_index(calls, enable)
        < first_index(calls, k3s_enable)
    )
    assert reload_at < first_index(calls, enable)
    names = [m["metadata"]["name"] for m in node.applied]
    assert names == [
        "sealing-key-bootstrap",
        "cloudflared",
        "tunnel-token",
        "argocd",
        "repo-creds",
    ]
    namespace, secret = node.applied[1], node.applied[2]
    assert namespace["kind"] == "Namespace"
    assert secret["type"] == "Opaque"
    assert secret["metadata"]["namespace"] == "cloudflared"
    assert secret["stringData"] == {"token": SENTINELS["ingress"]}
    assert not (node.root / fb.OBJECT_COPY.lstrip("/")).exists()


def test_join_node_gets_host_tunnel_but_no_ingress_secret(tmp_path: Path) -> None:
    """Only the init node applies the ingress Secret."""
    node = Node(tmp_path, role="join", node="main-2", tunnel=True)
    assert node.main() == 0
    assert (node.root / fb.CLOUDFLARED_CREDENTIAL.lstrip("/")).read_text() == SENTINELS[
        "host"
    ]
    assert node.applied == []


def test_host_tunnel_rerun_is_idempotent(tmp_path: Path) -> None:
    """A present, matching binary and unchanged files cause no work."""
    node = Node(tmp_path, tunnel=True)
    assert node.main() == 0
    marker = node.root / "var/lib/vilna/first-boot/g1/host_tunnel.done"
    marker.unlink()
    (node.root / "var/lib/vilna/first-boot/generation-1.done").unlink()
    node.calls.clear()
    node.requests.clear()
    (node.root / fb.OBJECT_COPY.lstrip("/")).parent.mkdir(parents=True, exist_ok=True)
    (node.root / fb.OBJECT_COPY.lstrip("/")).write_bytes(node.object_body)
    host = node.host
    fb.FirstBoot(host, fb.load_config(host, CONFIG_PATH)).step_host_tunnel()
    assert CLOUDFLARED_URL not in [url for _, url in node.requests]
    assert ["systemctl", "daemon-reload"] not in node.calls
    assert ["systemctl", "enable", "--now", "vilna-host-tunnel.service"] in node.calls


@pytest.mark.parametrize(
    ("section", "reason"),
    [
        ("text", "bootstrap cloudflared section is invalid"),
        ({}, "bootstrap cloudflared hostToken is missing or invalid"),
        ({"hostToken": 5}, "bootstrap cloudflared hostToken is missing or invalid"),
        (
            {"hostToken": "has space"},
            "bootstrap cloudflared hostToken is missing or invalid",
        ),
        (
            {"hostToken": "line\nbreak"},
            "bootstrap cloudflared hostToken is missing or invalid",
        ),
        (
            {"hostToken": SENTINELS["host"]},
            "bootstrap cloudflared ingressToken is missing or invalid",
        ),
    ],
)
def test_invalid_cloudflared_sections_fail_without_leaking(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    section: Any,
    reason: str,
) -> None:
    """Malformed sections stop first boot with a fixed reason, no secret."""
    node = Node(tmp_path)
    document = json.loads(node.object_body)
    document["cloudflared"] = section
    node.object_body = json.dumps(document).encode()
    node.write_config(
        bootstrap={
            "getUrl": GET_URL,
            "deleteUrl": DELETE_URL,
            "doneUrl": DONE_URL,
            "sha256": sha(node.object_body),
            "nonce": "n1",
        }
    )
    assert node.main() == 1
    err = capsys.readouterr().err
    assert err == f"first-boot: {reason}\n"
    assert SENTINELS["host"] not in err
    assert [m["metadata"]["name"] for m in node.applied] != ["tunnel-token"]


def test_cloudflared_checksum_mismatch_and_unit_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A bad download is never installed; a failing enable stops the boot."""
    node = Node(tmp_path, tunnel=True)
    config = json.loads((tmp_path / CONFIG_PATH.lstrip("/")).read_text())
    config["cloudflared"]["sha256"] = "f" * 64
    node.write_config(cloudflared=config["cloudflared"])
    assert node.main() == 1
    assert capsys.readouterr().err == "first-boot: cloudflared checksum mismatch\n"
    assert not (node.root / fb.CLOUDFLARED_BIN.lstrip("/")).exists()
    other = Node(tmp_path / "b", tunnel=True)
    other.fail[("systemctl", "enable", "--now", "vilna-host-tunnel.service")] = 1
    assert other.main() == 1
    assert "systemctl enable host tunnel failed (exit 1)" in capsys.readouterr().err


def test_k3s_unit_starts_a_plain_server_without_a_restore() -> None:
    """Issue 751: first boot never passes cluster-reset or a restore path to k3s."""
    exec_lines = [
        line for line in fb.K3S_UNIT_TEXT.splitlines() if line.startswith("ExecStart=")
    ]
    assert exec_lines == ["ExecStart=/usr/local/bin/k3s server"]
    assert "cluster-reset" not in fb.K3S_UNIT_TEXT
