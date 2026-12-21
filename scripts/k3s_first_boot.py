"""First-boot script of a Contabo k3s node (issue 389, S1.8).

It runs as root from cloud-init ``runcmd`` with the system ``python3 -I`` and
therefore imports only the Python standard library. All effects go through a
``Host`` (runner, http, clock, filesystem root), so the unit tests use fakes.

It reads ``/etc/vilna/first-boot.json`` (written by the user data, no secret),
fetches the per-node bootstrap object (the only place secrets travel), and then
runs these steps, each guarded by a marker file under
``/var/lib/vilna/first-boot/g<generation>/<step>.done``: fetch the object,
network, k3s secrets file, pinned k3s, sealing key, Argo CD (init only), delete
the object, verify, done report. A rerun skips every marked step. After the
final marker exists a rerun only verifies and prints ``first-boot: no change``.

Exit codes: 0 success, 1 other failure, 3 sealing key mismatch, 4 bootstrap
object unavailable, 5 kubelet version mismatch. Every failure prints one line
``first-boot: <reason>`` on stderr. No secret value is ever printed: commands
that carry secrets take them on stdin and their output is never echoed.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import io
import json
import os
import posixpath
import re
import shutil
import stat
import subprocess  # nosec B404 - fixed argv only, shell=False throughout
import sys
import tarfile
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeGuard

EXIT_FAILURE = 1
EXIT_SEALING = 3
EXIT_OBJECT = 4
EXIT_VERSION = 5

STATE_DIR = "/var/lib/vilna/first-boot"
OBJECT_COPY = f"{STATE_DIR}/bootstrap-object.json"
K3S_BIN = "/usr/local/bin/k3s"
HELM_BIN = "/usr/local/bin/helm"
KUBECTL_BIN = "/usr/local/bin/kubectl"
CLOUDFLARED_BIN = "/usr/local/bin/cloudflared"
CLOUDFLARED_CREDENTIAL = "/etc/vilna/cloudflared/host.token"
CLOUDFLARED_UNIT = "/etc/systemd/system/vilna-host-tunnel.service"
CLOUDFLARED_UNIT_NAME = "vilna-host-tunnel.service"
K3S_UNIT = "/etc/systemd/system/k3s.service"
K3S_SECRETS = "/etc/rancher/k3s/config.yaml.d/10-secrets.yaml"
KUBECONFIG = "/etc/rancher/k3s/k3s.yaml"
KUBECONFIG_WG = "/etc/rancher/k3s/k3s-wg.yaml"
SERVER_RE = re.compile(r"(?m)^(\s*server:\s*)https://\S+$")
SEALING_LABEL = "sealedsecrets.bitnami.com/sealed-secrets-key=active"
FIELD_MANAGER = "vilna-first-boot"
WG_WAIT = 300
NODE_WAIT = 600
APPS_WAIT = 600
POLL_INTERVAL = 5
RETRY_ATTEMPTS = 4
RETRY_DELAY = 5
STEP_TIMEOUT = 900
OBJECT_GONE = frozenset({403, 404})
DELETE_OK = frozenset({200, 204, 404})
UPLOAD_OK = frozenset({200, 201, 204})
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9@._-]*")
REVISION_RE = re.compile(r"[0-9a-f]{40}")
NETWORK_MODES = frozenset({0o600, 0o640, 0o644})
NETWORK_PREFIXES = (
    "/etc/wireguard/",
    "/etc/vilna/",
    "/etc/systemd/system/k3s.service.d/",
    "/etc/systemd/system/wg-quick@wg0.service.d/",
    "/usr/local/lib/vilna/",
)
NETWORK_FILES = frozenset({"/etc/systemd/system/vilna-host-firewall.service"})
WIREGUARD_DIR = "/etc/wireguard/"
CERT_RE = re.compile(
    r"-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----", re.DOTALL
)
K3S_UNIT_TEXT = """[Unit]
Description=Lightweight Kubernetes
Wants=network-online.target
After=network-online.target wg-quick@wg0.service

[Install]
WantedBy=multi-user.target

[Service]
Type=notify
KillMode=process
Delegate=yes
LimitNOFILE=1048576
LimitNPROC=infinity
LimitCORE=infinity
TasksMax=infinity
TimeoutStartSec=0
Restart=always
RestartSec=5s
ExecStartPre=-/sbin/modprobe br_netfilter
ExecStartPre=-/sbin/modprobe overlay
ExecStart=/usr/local/bin/k3s server
"""
HOST_TUNNEL_EXEC = (
    "/usr/local/bin/cloudflared tunnel --no-autoupdate --metrics 127.0.0.1:20241 "
    "run --token-file ${CREDENTIALS_DIRECTORY}/token"
)
HOST_TUNNEL_UNIT_TEXT = f"""[Unit]
Description=Cloudflare host tunnel for the kube API
After=network-online.target
Wants=network-online.target

[Service]
DynamicUser=yes
LoadCredential=token:/etc/vilna/cloudflared/host.token
ExecStart={HOST_TUNNEL_EXEC}
Restart=always
RestartSec=5
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
CapabilityBoundingSet=
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK

[Install]
WantedBy=multi-user.target
"""
TOKEN_RE = re.compile(r"[\x21-\x7e]+")


class FirstBootError(Exception):
    """A failure with an exit code, a one-line reason and a check name."""

    def __init__(self, code: int, reason: str, check: str | None = None) -> None:
        """Store the exit code, reason and (for verify steps) the check name."""
        super().__init__(reason)
        self.code = code
        self.reason = reason
        self.check = check


@dataclass(frozen=True)
class RunResult:
    """Outcome of one command."""

    returncode: int
    stdout: str = ""
    stderr: str = ""


@dataclass(frozen=True)
class HttpResponse:
    """Outcome of one HTTP request."""

    status: int
    body: bytes = b""


Runner = Callable[..., RunResult]
HttpClient = Callable[..., HttpResponse]


@dataclass(frozen=True)
class Clock:
    """Time source; tests inject a fake whose ``sleep`` advances ``monotonic``."""

    monotonic: Callable[[], float]
    sleep: Callable[[float], None]


@dataclass(frozen=True)
class Host:
    """The effects the script may use."""

    runner: Runner
    http: HttpClient
    clock: Clock
    root: Path
    out: Callable[[str], None]

    def path(self, logical: str) -> Path:
        """Map an absolute path of the node to the real path under ``root``."""
        return self.root / logical.lstrip("/")


@dataclass(frozen=True)
class Pin:
    """A pinned download."""

    version: str
    url: str
    sha256: str


@dataclass(frozen=True)
class Config:
    """Parsed ``/etc/vilna/first-boot.json``."""

    stack: str
    env: str
    node: str
    generation: int
    role: str
    wireguard_ip: str
    interface: str
    k3s: Pin
    helm: Pin
    kubectl: Pin
    cloudflared: Pin
    repo_url: str
    repo_revision: str
    sealing_fingerprint: str
    get_url: str
    delete_url: str
    done_url: str
    object_sha256: str
    nonce: str


def system_runner(
    argv: Sequence[str], stdin: bytes | None = None, timeout: float = 120
) -> RunResult:
    """Run one command without a shell; output stays in memory."""
    try:
        proc = subprocess.run(  # nosec B603 - fixed argv, no shell
            list(argv),
            input=stdin,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        return RunResult(127)
    except subprocess.TimeoutExpired:
        return RunResult(124)
    return RunResult(
        proc.returncode,
        proc.stdout.decode("utf-8", "replace"),
        proc.stderr.decode("utf-8", "replace"),
    )


def system_http(
    method: str,
    url: str,
    body: bytes | None = None,
    headers: Mapping[str, str] | None = None,
) -> HttpResponse:
    """Send one https request; HTTP error statuses are returned, not raised."""
    if not url.startswith("https://"):
        return HttpResponse(400)
    request = urllib.request.Request(  # nosec B310 - https checked above
        url, data=body, method=method, headers=dict(headers or {})
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # nosec B310
            return HttpResponse(response.status, response.read())
    except urllib.error.HTTPError as exc:
        return HttpResponse(exc.code)


def system_host() -> Host:
    """Return the real host."""
    import time

    return Host(
        runner=system_runner,
        http=system_http,
        clock=Clock(time.monotonic, time.sleep),
        root=Path("/"),
        out=lambda line: print(line, flush=True),
    )


def load_config(host: Host, path: str) -> Config:
    """Read and validate the first-boot parameters."""
    try:
        raw = json.loads(host.path(path).read_text(encoding="utf-8"))
        boot = raw["bootstrap"]
        config = Config(
            stack=str(raw["stack"]),
            env=str(raw["env"]),
            node=str(raw["node"]),
            generation=int(raw["generation"]),
            role=str(raw["role"]),
            wireguard_ip=str(raw["wireguardIp"]),
            interface=str(raw["wireguardInterface"]),
            k3s=Pin(**raw["k3s"]),
            helm=Pin(**raw["helm"]),
            kubectl=Pin(**raw["kubectl"]),
            cloudflared=Pin(**raw["cloudflared"]),
            repo_url=str(raw["repoUrl"]),
            repo_revision=str(raw["repoRevision"]),
            sealing_fingerprint=str(raw["sealingFingerprint"]),
            get_url=str(boot["getUrl"]),
            delete_url=str(boot["deleteUrl"]),
            done_url=str(boot["doneUrl"]),
            object_sha256=str(boot["sha256"]),
            nonce=str(boot["nonce"]),
        )
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise FirstBootError(EXIT_FAILURE, "first-boot config is invalid") from exc
    if (
        config.role not in ("init", "join")
        or config.generation < 1
        or not REVISION_RE.fullmatch(config.repo_revision)
    ):
        raise FirstBootError(EXIT_FAILURE, "first-boot config is invalid")
    return config


def certificate_fingerprint(pem: str) -> str | None:
    """Return the SHA-256 of the first certificate's DER bytes, or None."""
    match = CERT_RE.search(pem)
    if match is None:
        return None
    try:
        der = base64.b64decode("".join(match.group(1).split()), validate=True)
    except ValueError:
        return None
    return hashlib.sha256(der).hexdigest()


class FirstBoot:
    """The first-boot procedure for one node and generation."""

    def __init__(self, host: Host, config: Config) -> None:
        """Bind the host and the parameters."""
        self.host = host
        self.cfg = config
        self.facts: dict[str, Any] = {}
        self._object: dict[str, Any] | None = None

    # ------------------------------------------------------------ plumbing

    def log(self, message: str) -> None:
        """Print one progress line."""
        self.host.out(f"first-boot: {message}")

    def run_cmd(
        self, argv: Sequence[str], what: str, stdin: bytes | None = None
    ) -> RunResult:
        """Run a command; a non-zero exit raises with a fixed reason."""
        result = self.host.runner(argv, stdin=stdin, timeout=STEP_TIMEOUT)
        if result.returncode != 0:
            raise FirstBootError(
                EXIT_FAILURE, f"{what} failed (exit {result.returncode})"
            )
        return result

    def kubectl(self, args: Sequence[str], stdin: bytes | None = None) -> RunResult:
        """Run the bundled ``k3s kubectl`` against the local kubeconfig."""
        argv = [K3S_BIN, "kubectl", "--kubeconfig", KUBECONFIG_WG, *args]
        return self.host.runner(argv, stdin=stdin, timeout=120)

    def wait_until(
        self, check: Callable[[], bool], timeout: float, interval: float = POLL_INTERVAL
    ) -> bool:
        """Poll ``check`` until it is true or ``timeout`` seconds passed."""
        clock = self.host.clock
        deadline = clock.monotonic() + timeout
        while True:
            if check():
                return True
            if clock.monotonic() >= deadline:
                return False
            clock.sleep(interval)

    def request(
        self,
        method: str,
        url: str,
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResponse | None:
        """Send a request with bounded retries on network errors and 5xx."""
        response: HttpResponse | None = None
        for attempt in range(RETRY_ATTEMPTS):
            try:
                response = self.host.http(method, url, body, headers)
            except OSError:
                response = None
            if response is not None and response.status < 500:
                return response
            if attempt + 1 < RETRY_ATTEMPTS:
                self.host.clock.sleep(RETRY_DELAY)
        return response

    def write_file(self, logical: str, data: bytes, mode: int) -> bool:
        """Write a file atomically with ``mode``; return False if unchanged."""
        target = self.host.path(logical)
        if (
            target.is_file()
            and target.read_bytes() == data
            and stat.S_IMODE(target.stat().st_mode) == mode
        ):
            return False
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(f".{target.name}.tmp")
        temp.unlink(missing_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        descriptor = os.open(temp, flags, mode)
        with os.fdopen(descriptor, "wb") as handle:
            os.fchmod(handle.fileno(), mode)
            handle.write(data)
        os.replace(temp, target)
        return True

    def marker(self, step: str) -> Path:
        """Return the marker path of one step of this generation."""
        return self.host.path(f"{STATE_DIR}/g{self.cfg.generation}/{step}.done")

    def final_marker(self) -> Path:
        """Return the marker path of the finished generation."""
        return self.host.path(f"{STATE_DIR}/generation-{self.cfg.generation}.done")

    @staticmethod
    def touch(path: Path) -> None:
        """Create a marker file."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("done\n", encoding="utf-8")

    def download(self, pin: Pin, label: str) -> bytes:
        """Download a pinned file and verify its SHA-256."""
        response = self.request("GET", pin.url)
        if response is None or response.status != 200:
            raise FirstBootError(EXIT_FAILURE, f"{label} download failed")
        if hashlib.sha256(response.body).hexdigest() != pin.sha256:
            raise FirstBootError(EXIT_FAILURE, f"{label} checksum mismatch")
        return response.body

    # -------------------------------------------------------------- driver

    def run(self) -> None:
        """Run every unmarked step, verify, upload the done report."""
        if self.final_marker().exists():
            self.verify(report_failures=False)
            self.log("no change")
            return
        steps: list[tuple[str, Callable[[], None]]] = [
            ("fetch", self.step_fetch),
            ("network", self.step_network),
            ("host_tunnel", self.step_host_tunnel),
            ("secrets", self.step_secrets),
            ("k3s", self.step_k3s),
            ("sealing", self.step_sealing),
            ("tunnel_secret", self.step_tunnel_secret),
            ("argocd", self.step_argocd),
            ("cleanup", self.step_cleanup),
        ]
        for name, action in steps:
            self.run_step(name, action)
        self.verify(report_failures=True)
        self.run_step("report", lambda: self.upload_report("ok", None))
        self.touch(self.final_marker())
        self.log("complete")

    def run_step(self, name: str, action: Callable[[], None]) -> None:
        """Run one step unless its marker exists, then write the marker."""
        if self.marker(name).exists():
            self.log(f"step {name} already done")
            return
        self.log(f"step {name}")
        action()
        self.touch(self.marker(name))

    # --------------------------------------------------------- bootstrap object

    def load_object(self) -> dict[str, Any]:
        """Return the verified bootstrap object (local copy or fresh GET)."""
        if self._object is not None:
            return self._object
        local = self.host.path(OBJECT_COPY)
        body = local.read_bytes() if local.exists() else self.fetch_object()
        if hashlib.sha256(body).hexdigest() != self.cfg.object_sha256:
            raise FirstBootError(EXIT_FAILURE, "bootstrap object checksum mismatch")
        try:
            document = json.loads(body)
            identity = (
                document["schema"],
                document["stack"],
                document["node"],
                document["generation"],
                document["role"],
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise FirstBootError(EXIT_FAILURE, "bootstrap object is invalid") from exc
        expected = (
            1,
            self.cfg.stack,
            self.cfg.node,
            self.cfg.generation,
            self.cfg.role,
        )
        if identity != expected:
            raise FirstBootError(EXIT_FAILURE, "bootstrap object is for another node")
        self.write_file(OBJECT_COPY, body, 0o600)
        self._object = document
        return document

    def fetch_object(self) -> bytes:
        """GET the bootstrap object: exit 4 only for 403/404, else exit 1."""
        response = self.request("GET", self.cfg.get_url)
        if response is not None and response.status in OBJECT_GONE:
            raise FirstBootError(
                EXIT_OBJECT, "bootstrap object unavailable; bump the generation"
            )
        if response is None or response.status != 200:
            raise FirstBootError(EXIT_FAILURE, "bootstrap object fetch failed")
        return response.body

    def section(self, name: str) -> dict[str, Any]:
        """Return a required object section."""
        value = self.load_object().get(name)
        if not isinstance(value, dict):
            raise FirstBootError(
                EXIT_FAILURE, f"bootstrap object has no {name} section"
            )
        return value

    def step_fetch(self) -> None:
        """Fetch and verify the object, keep a local copy, delete the remote."""
        self.load_object()
        response = self.request("DELETE", self.cfg.delete_url)
        if response is None or response.status not in DELETE_OK:
            raise FirstBootError(EXIT_FAILURE, "bootstrap object delete failed")

    def step_cleanup(self) -> None:
        """Remove the local copy of the bootstrap object."""
        self.host.path(OBJECT_COPY).unlink(missing_ok=True)
        self._object = None

    # ------------------------------------------------------------------ network

    def step_network(self) -> None:
        """Write the network files, start the units, wait for the interface."""
        network = self.section("network")
        files, units, masked = self.network_lists(network)
        for entry in files:
            self.write_network_file(entry)
        self.run_cmd(["systemctl", "daemon-reload"], "systemctl daemon-reload")
        if masked:
            argv = ["systemctl", "mask", "--now", "--", *masked]
            self.run_cmd(argv, "systemctl mask")
        if units:
            argv = ["systemctl", "enable", "--now", "--", *units]
            self.run_cmd(argv, "systemctl enable units")
        if not self.wait_until(self.interface_ready, WG_WAIT):
            raise FirstBootError(
                EXIT_FAILURE,
                f"{self.cfg.interface} did not carry {self.cfg.wireguard_ip} "
                f"within {WG_WAIT}s",
            )

    @staticmethod
    def names(value: Any) -> TypeGuard[list[str]]:
        """Return whether value is a list of plain unit names."""
        return isinstance(value, list) and all(
            isinstance(item, str) and NAME_RE.fullmatch(item) for item in value
        )

    def network_lists(
        self, network: dict[str, Any]
    ) -> tuple[list[Any], list[str], list[str]]:
        """Return the validated files, units and masked units."""
        files = network.get("files")
        units = network.get("units")
        masked = network.get("mask")
        if (
            network.get("interface") != self.cfg.interface
            or not isinstance(files, list)
            or not self.names(units)
            or not self.names(masked)
        ):
            raise FirstBootError(EXIT_FAILURE, "bootstrap network section is invalid")
        return files, units, masked

    @staticmethod
    def parse_network_file(entry: Any) -> tuple[str, int, str] | None:
        """Return ``(path, mode, content)`` of a valid entry, else None."""
        try:
            path, mode, content = entry["path"], int(entry["mode"], 8), entry["content"]
        except (KeyError, TypeError, ValueError):
            return None
        if not (isinstance(path, str) and isinstance(content, str)):
            return None
        if mode not in NETWORK_MODES or posixpath.normpath(path) != path:
            return None
        if path not in NETWORK_FILES and not path.startswith(NETWORK_PREFIXES):
            return None
        if path.startswith(WIREGUARD_DIR):
            mode = 0o600
        return path, mode, content

    def write_network_file(self, entry: Any) -> None:
        """Write one file of the network section."""
        parsed = self.parse_network_file(entry)
        if parsed is None:
            raise FirstBootError(EXIT_FAILURE, "bootstrap network file is invalid")
        path, mode, content = parsed
        self.write_file(path, content.encode("utf-8"), mode)

    def interface_ready(self) -> bool:
        """Return whether the interface carries the WireGuard address."""
        result = self.host.runner(
            ["ip", "-4", "-o", "addr", "show", "dev", self.cfg.interface],
            stdin=None,
            timeout=30,
        )
        pattern = rf"\binet {re.escape(self.cfg.wireguard_ip)}/"
        return result.returncode == 0 and re.search(pattern, result.stdout) is not None

    # -------------------------------------------------------------- host tunnel

    def cloudflared_section(self) -> dict[str, Any] | None:
        """Return the bootstrap ``cloudflared`` section, or None when disabled."""
        value = self.load_object().get("cloudflared")
        if value is None:
            return None
        if not isinstance(value, dict):
            raise FirstBootError(
                EXIT_FAILURE, "bootstrap cloudflared section is invalid"
            )
        return value

    @staticmethod
    def tunnel_token(section: dict[str, Any], key: str) -> str:
        """Return a tunnel token that is one printable word, else fail."""
        token = section.get(key)
        if not (isinstance(token, str) and TOKEN_RE.fullmatch(token)):
            raise FirstBootError(
                EXIT_FAILURE, f"bootstrap cloudflared {key} is missing or invalid"
            )
        return token

    def step_host_tunnel(self) -> None:
        """Install cloudflared and run the host tunnel unit (skipped if disabled)."""
        section = self.cloudflared_section()
        if section is None:
            self.log("host tunnel disabled")
            return
        token = self.tunnel_token(section, "hostToken")
        binary = self.host.path(CLOUDFLARED_BIN)
        if not (
            binary.is_file()
            and hashlib.sha256(binary.read_bytes()).hexdigest()
            == self.cfg.cloudflared.sha256
        ):
            data = self.download(self.cfg.cloudflared, "cloudflared")
            self.write_file(CLOUDFLARED_BIN, data, 0o755)
        self.write_file(CLOUDFLARED_CREDENTIAL, token.encode("ascii"), 0o600)
        if self.write_file(CLOUDFLARED_UNIT, HOST_TUNNEL_UNIT_TEXT.encode(), 0o644):
            self.run_cmd(["systemctl", "daemon-reload"], "systemctl daemon-reload")
        self.run_cmd(
            ["systemctl", "enable", "--now", CLOUDFLARED_UNIT_NAME],
            "systemctl enable host tunnel",
        )

    def step_tunnel_secret(self) -> None:
        """Init only: apply namespace cloudflared and Secret tunnel-token."""
        if self.cfg.role != "init":
            return
        section = self.cloudflared_section()
        if section is None:
            return
        token = self.tunnel_token(section, "ingressToken")
        self.apply(
            {
                "apiVersion": "v1",
                "kind": "Namespace",
                "metadata": {"name": "cloudflared"},
            },
            "apply namespace cloudflared",
        )
        self.apply(
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "type": "Opaque",
                "metadata": {"name": "tunnel-token", "namespace": "cloudflared"},
                "stringData": {"token": token},
            },
            "apply tunnel token",
        )

    # ------------------------------------------------------------------ secrets

    def step_secrets(self) -> None:
        """Write the k3s secrets drop-in from the bootstrap object."""
        creds = self.section("k3s")
        try:
            lines = [
                f"token: {json.dumps(str(creds['token']))}",
                f"etcd-s3-access-key: {json.dumps(str(creds['etcdS3AccessKeyId']))}",
                "etcd-s3-secret-key: "
                + json.dumps(str(creds["etcdS3SecretAccessKey"])),
            ]
        except KeyError as exc:
            raise FirstBootError(
                EXIT_FAILURE, "bootstrap k3s section is incomplete"
            ) from exc
        self.write_file(K3S_SECRETS, ("\n".join(lines) + "\n").encode(), 0o600)

    # --------------------------------------------------------------------- k3s

    def installed_k3s_version(self) -> str | None:
        """Return the installed k3s version, or None."""
        result = self.host.runner([K3S_BIN, "--version"], stdin=None, timeout=30)
        words = result.stdout.split()
        if result.returncode != 0 or len(words) < 3:
            return None
        return words[2]

    def step_k3s(self) -> None:
        """Install the pinned k3s, start it, wait for Ready, check versions."""
        if self.installed_k3s_version() != self.cfg.k3s.version:
            binary = self.download(self.cfg.k3s, "k3s")
            self.write_file(K3S_BIN, binary, 0o755)
        if self.write_file(K3S_UNIT, K3S_UNIT_TEXT.encode(), 0o644):
            self.run_cmd(["systemctl", "daemon-reload"], "systemctl daemon-reload")
        self.run_cmd(["systemctl", "enable", "--now", "k3s"], "systemctl enable k3s")
        if not self.wait_until(self.node_ready, NODE_WAIT):
            raise FirstBootError(
                EXIT_FAILURE, f"node {self.cfg.node} not Ready within {NODE_WAIT}s"
            )
        self.check_versions(stop_on_mismatch=True)

    def write_wg_kubeconfig(self) -> bool:
        """Write k3s-wg.yaml with the server on the WireGuard IP."""
        source = self.host.path(KUBECONFIG)
        if not source.is_file():
            return False
        server = "\\g<1>" + "https://" + self.cfg.wireguard_ip + ":6443"
        text = SERVER_RE.sub(server, source.read_text(encoding="utf-8"))
        self.write_file(KUBECONFIG_WG, text.encode("utf-8"), 0o600)
        return True

    def node_ready(self) -> bool:
        """Return whether this node reports Ready."""
        if not self.write_wg_kubeconfig():
            return False
        result = self.kubectl(["get", "node", self.cfg.node, "-o", "json"])
        try:
            conditions = json.loads(result.stdout)["status"]["conditions"]
            return result.returncode == 0 and any(
                item["type"] == "Ready" and item["status"] == "True"
                for item in conditions
            )
        except (ValueError, KeyError, TypeError):
            return False

    def kubelet_versions(self) -> dict[str, str]:
        """Return node name to kubelet version for every node."""
        result = self.kubectl(["get", "nodes", "-o", "json"])
        try:
            items = json.loads(result.stdout)["items"]
            versions = {
                str(item["metadata"]["name"]): str(
                    item["status"]["nodeInfo"]["kubeletVersion"]
                )
                for item in items
            }
        except (ValueError, KeyError, TypeError) as exc:
            raise FirstBootError(EXIT_FAILURE, "kubectl get nodes failed") from exc
        if result.returncode != 0 or not versions:
            raise FirstBootError(EXIT_FAILURE, "kubectl get nodes failed")
        self.facts["versions"] = versions
        return versions

    def check_versions(self, stop_on_mismatch: bool) -> None:
        """Require every kubelet to run the pinned version (exit 5)."""
        versions = self.kubelet_versions()
        bad = sorted(n for n, v in versions.items() if v != self.cfg.k3s.version)
        if not bad:
            return
        if stop_on_mismatch:
            self.host.runner(
                ["systemctl", "disable", "--now", "k3s"], stdin=None, timeout=120
            )
            self.report_failure("kubelet-version")
        raise FirstBootError(
            EXIT_VERSION,
            f"kubelet version mismatch (pin {self.cfg.k3s.version}): {', '.join(bad)}",
            check="kubelet-version",
        )

    # ------------------------------------------------------------------ sealing

    def sealing_fingerprints(self) -> list[str | None]:
        """Return the cert fingerprints of every active sealing key Secret."""
        result = self.kubectl(
            ["-n", "kube-system", "get", "secret", "-l", SEALING_LABEL, "-o", "json"]
        )
        try:
            items = json.loads(result.stdout)["items"]
            certs = [
                base64.b64decode(item["data"]["tls.crt"]).decode("utf-8", "replace")
                for item in items
            ]
        except (ValueError, KeyError, TypeError) as exc:
            raise FirstBootError(EXIT_FAILURE, "kubectl get secret failed") from exc
        if result.returncode != 0:
            raise FirstBootError(EXIT_FAILURE, "kubectl get secret failed")
        found = [certificate_fingerprint(cert) for cert in certs]
        # Key renewal leaves several active keys; the pinned one must be among them.
        if found and self.cfg.sealing_fingerprint not in found:
            raise FirstBootError(
                EXIT_SEALING, "sealing key mismatch", check="sealing-fingerprint"
            )
        if found:
            self.facts["fingerprint"] = self.cfg.sealing_fingerprint
        return found

    def step_sealing(self) -> None:
        """Verify the active sealing key; apply it on the init node if absent."""
        if self.sealing_fingerprints():
            return
        if self.cfg.role != "init":
            raise FirstBootError(EXIT_FAILURE, "sealing key missing on cluster")
        sealing = self.section("sealing")
        cert, key = sealing.get("cert"), sealing.get("key")
        if not (isinstance(cert, str) and isinstance(key, str)):
            raise FirstBootError(
                EXIT_FAILURE, "bootstrap sealing section is incomplete"
            )
        if certificate_fingerprint(cert) != self.cfg.sealing_fingerprint:
            raise FirstBootError(EXIT_SEALING, "sealing key mismatch")
        self.apply(
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "type": "kubernetes.io/tls",
                "metadata": {
                    "name": "sealing-key-bootstrap",
                    "namespace": "kube-system",
                    "labels": {
                        "sealedsecrets.bitnami.com/sealed-secrets-key": "active"
                    },
                },
                "data": {"tls.crt": self.b64(cert), "tls.key": self.b64(key)},
            },
            "apply sealing key",
        )

    @staticmethod
    def b64(text: str) -> str:
        """Return base64 text of a string."""
        return base64.b64encode(text.encode("utf-8")).decode("ascii")

    def apply(self, manifest: dict[str, Any], what: str) -> None:
        """Server-side apply a manifest passed on stdin (never in argv)."""
        result = self.kubectl(
            ["apply", "--server-side", f"--field-manager={FIELD_MANAGER}", "-f", "-"],
            stdin=json.dumps(manifest).encode("utf-8"),
        )
        if result.returncode != 0:
            raise FirstBootError(
                EXIT_FAILURE, f"{what} failed (exit {result.returncode})"
            )

    # ------------------------------------------------------------------- argocd

    def step_argocd(self) -> None:
        """Init only: repo credentials, pinned tools, platform bootstrap."""
        if self.cfg.role != "init":
            return
        self.apply_repo_credentials()
        repo = f"{STATE_DIR}/g{self.cfg.generation}/repo"
        shutil.rmtree(self.host.path(repo), ignore_errors=True)
        self.checkout_revision(repo)
        self.install_tools()
        self.run_cmd(
            [
                "python3",
                "-I",
                f"{repo}/scripts/platform_tree.py",
                "bootstrap",
                "--env",
                self.cfg.env,
                "--helm",
                HELM_BIN,
                "--kubectl",
                KUBECTL_BIN,
                "--kubeconfig",
                KUBECONFIG_WG,
                "--timeout",
                "300",
            ],
            "platform bootstrap",
        )

    def checkout_revision(self, repo: str) -> None:
        """Fetch exactly the pinned commit and check it out detached."""
        rev = self.cfg.repo_revision
        self.run_cmd(["git", "init", "--quiet", repo], "git init")
        git = ["git", "-C", repo]
        fetch = [*git, "fetch", "--quiet", "--depth", "1", self.cfg.repo_url, rev]
        self.run_cmd(fetch, "git fetch")
        self.run_cmd(
            [*git, "checkout", "--quiet", "--detach", "FETCH_HEAD"], "git checkout"
        )
        head = self.run_cmd([*git, "rev-parse", "HEAD"], "git rev-parse")
        if head.stdout.strip() != rev:
            raise FirstBootError(EXIT_FAILURE, "repository revision mismatch")

    def apply_repo_credentials(self) -> None:
        """Create namespace argocd and the GitHub App repo-creds Secret."""
        app = self.section("argocdGithubApp")
        try:
            data = {
                "githubAppID": str(app["appId"]),
                "githubAppInstallationID": str(app["installationId"]),
                "githubAppPrivateKey": str(app["privateKey"]),
            }
        except KeyError as exc:
            raise FirstBootError(
                EXIT_FAILURE, "bootstrap GitHub App section is incomplete"
            ) from exc
        organisation_url = self.cfg.repo_url.rsplit("/", 1)[0]
        self.apply(
            {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": "argocd"}},
            "apply namespace argocd",
        )
        self.apply(
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "metadata": {
                    "name": "repo-creds",
                    "namespace": "argocd",
                    "labels": {"argocd.argoproj.io/secret-type": "repo-creds"},
                },
                "stringData": {"type": "git", "url": organisation_url, **data},
            },
            "apply repo credentials",
        )

    def install_tools(self) -> None:
        """Install the pinned helm (from its tarball) and kubectl."""
        archive = self.download(self.cfg.helm, "helm")
        try:
            with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
                member = tar.extractfile("linux-amd64/helm")
                binary = member.read() if member is not None else b""
        except (KeyError, tarfile.TarError) as exc:
            raise FirstBootError(
                EXIT_FAILURE, "helm archive has no helm binary"
            ) from exc
        if not binary:
            raise FirstBootError(EXIT_FAILURE, "helm archive has no helm binary")
        self.write_file(HELM_BIN, binary, 0o755)
        self.write_file(KUBECTL_BIN, self.download(self.cfg.kubectl, "kubectl"), 0o755)

    # ------------------------------------------------------------------- verify

    def verify(self, report_failures: bool) -> None:
        """Check versions, sealing key and (init) Applications."""
        try:
            self.check_versions(stop_on_mismatch=False)
            if not self.sealing_fingerprints():
                raise FirstBootError(
                    EXIT_FAILURE,
                    "no sealing key Secret found",
                    check="sealing-fingerprint",
                )
            if self.cfg.role == "init" and not self.wait_until(
                self.apps_healthy, APPS_WAIT, 10
            ):
                raise FirstBootError(
                    EXIT_FAILURE,
                    f"Applications not Synced and Healthy within {APPS_WAIT}s",
                    check="applications",
                )
        except FirstBootError as exc:
            if report_failures:
                self.report_failure(exc.check or "verify")
            raise

    def apps_healthy(self) -> bool:
        """Return whether Applications root and argocd are Synced and Healthy."""
        result = self.kubectl(
            [
                "-n",
                "argocd",
                "get",
                "applications.argoproj.io",
                "root",
                "argocd",
                "-o",
                "json",
            ]
        )
        try:
            apps = {
                item["metadata"]["name"]: {
                    "sync": item["status"]["sync"]["status"],
                    "health": item["status"]["health"]["status"],
                }
                for item in json.loads(result.stdout)["items"]
            }
        except (ValueError, KeyError, TypeError):
            return False
        self.facts["applications"] = apps
        return result.returncode == 0 and all(
            apps.get(name) == {"sync": "Synced", "health": "Healthy"}
            for name in ("root", "argocd")
        )

    # ------------------------------------------------------------- done report

    def report_failure(self, check: str) -> None:
        """Upload a failed done report; its own failure is ignored."""
        with contextlib.suppress(FirstBootError):
            self.upload_report("failed", check)

    def upload_report(self, result: str, failed_check: str | None) -> None:
        """PUT the done report (no secret) to the presigned URL."""
        applications = self.facts.get("applications", {})
        report = {
            "schema": 1,
            "stack": self.cfg.stack,
            "node": self.cfg.node,
            "generation": self.cfg.generation,
            "nonce": self.cfg.nonce,
            "result": result,
            "failedCheck": failed_check,
            "k3sVersion": self.cfg.k3s.version,
            "kubeletVersions": self.facts.get("versions", {}),
            "sealingFingerprint": self.facts.get("fingerprint"),
            "applications": applications,
        }
        body = (json.dumps(report, sort_keys=True) + "\n").encode("utf-8")
        response = self.request(
            "PUT", self.cfg.done_url, body, {"Content-Type": "application/json"}
        )
        if response is None or response.status not in UPLOAD_OK:
            raise FirstBootError(EXIT_FAILURE, "done report upload failed")


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    """Parse the command line."""
    parser = argparse.ArgumentParser(description="First boot of a Contabo k3s node.")
    parser.add_argument("--config", required=True, help="path of first-boot.json")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None, host: Host | None = None) -> int:
    """Run first boot and return the exit code."""
    args = parse_args(argv)
    active = host or system_host()
    try:
        FirstBoot(active, load_config(active, args.config)).run()
    except FirstBootError as exc:
        print(f"first-boot: {exc.reason}", file=sys.stderr)
        return exc.code
    except Exception as exc:  # one-line failure, no traceback
        print(f"first-boot: unexpected {type(exc).__name__}", file=sys.stderr)
        return EXIT_FAILURE
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
