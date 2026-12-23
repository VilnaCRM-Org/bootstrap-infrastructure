"""Restore, rejoin and upgrade one k3s server by hand (issues 639, 640, 642).

It runs as root **on the node** with the system ``python3 -I`` and therefore imports
only the Python standard library. Nobody has a shell on a node, so there are two ways to
start it. docs/runbooks/etcd-restore-contabo.md and docs/runbooks/k3s-upgrade.md show
both:

* the cluster has no quorum: from the Contabo rescue system, ``schedule restore`` or
  ``schedule rejoin`` writes a job, and the unit ``vilna-node-ops`` runs it once at the
  next boot, before k3s. If the job fails, k3s does not start and the job stays;
* the API answers: ``upgrade`` through ``kubectl debug node/<node>``.

Nothing is deleted. The old datastore is renamed, and the old binary is kept as
``k3s.previous``. The output of k3s goes to ``/var/log/vilna-node-ops.log`` (mode 0600)
and is never printed, because it can name the join token.

Exit codes: 0 success, 1 failure (one line ``node-ops: <reason>`` on stderr), 2 usage.
"""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import re
import subprocess  # nosec B404 - fixed argv only, shell=False throughout
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

K3S = "/usr/local/bin/k3s"
K3S_PREVIOUS = "/usr/local/bin/k3s.previous"
CONFIG = "/etc/rancher/k3s/config.yaml"
DROP_IN = "/etc/rancher/k3s/config.yaml.d/90-vilna-node-ops.yaml"
DATASTORE = "/var/lib/rancher/k3s/server/db"
SNAPSHOTS = f"{DATASTORE}/snapshots"
LOG = "/var/log/vilna-node-ops.log"
JOB = "/etc/vilna/node-ops.json"
JOB_DONE = "/etc/vilna/node-ops.done.json"
SCRIPT = "/usr/local/lib/vilna/k3s_node_ops.py"
UNIT = "/etc/systemd/system/vilna-node-ops.service"
# k3s requires the unit, so a failed job keeps k3s down.
UNIT_LINK = "/etc/systemd/system/k3s.service.requires/vilna-node-ops.service"
UNIT_TEXT = f"""[Unit]
Description=One job of docs/runbooks/etcd-restore-contabo.md, before k3s
Wants=network-online.target
After=network-online.target wg-quick@wg0.service
Before=k3s.service

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I {SCRIPT} run-job
StandardOutput=journal+console
StandardError=journal+console
TimeoutStartSec=1800
"""
RESET_DONE = "Managed etcd cluster membership has been reset"
COMMAND_TIMEOUT = 1500
READY_TIMEOUT = 600
POLL_SECONDS = 5
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,200}")
VERSION_RE = re.compile(r"v(\d+)\.(\d+)\.(\d+)\+k3s(\d+)")
SHA256_RE = re.compile(r"[0-9a-f]{64}")
NODE_RE = re.compile(r"(?m)^node-name: ([a-z0-9-]+)$")
ADDRESS_RE = re.compile(r"(?m)^node-ip: ([0-9.]+)$")


class NodeOpsError(Exception):
    """A failure with a one-line reason that holds no secret."""


@dataclass(frozen=True)
class Host:
    """The effects the script may use; the tests inject fakes."""

    run: Callable[[Sequence[str]], tuple[int, str]]
    fetch: Callable[[str], bytes]
    now: Callable[[], float]
    sleep: Callable[[float], None]
    root: Path
    out: Callable[[str], None]

    def path(self, logical: str) -> Path:
        """Map an absolute path of the node to the real path under ``root``."""
        return self.root / logical.lstrip("/")


def system_run(argv: Sequence[str]) -> tuple[int, str]:
    """Run one command without a shell; return its exit code and all output."""
    try:
        done = subprocess.run(  # nosec B603 - fixed argv, no shell
            list(argv),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=COMMAND_TIMEOUT,
            check=False,
        )
    except FileNotFoundError:
        return 127, ""
    except subprocess.TimeoutExpired:
        return 124, ""
    return done.returncode, done.stdout.decode("utf-8", "replace")


def system_fetch(url: str) -> bytes:
    """Return the body of an https URL."""
    if not url.startswith("https://"):
        raise NodeOpsError("the download url is not https")
    try:
        with urllib.request.urlopen(url, timeout=300) as response:  # nosec B310
            return response.read()
    except (urllib.error.URLError, OSError) as exc:
        raise NodeOpsError(f"download failed ({type(exc).__name__})") from exc


def system_host() -> Host:
    """Return the real host."""
    return Host(
        run=system_run,
        fetch=system_fetch,
        now=time.time,
        sleep=time.sleep,
        root=Path("/"),
        out=lambda line: print(line, flush=True),
    )


def say(host: Host, message: str) -> None:
    """Print one progress line."""
    host.out(f"node-ops: {message}")


def write(host: Host, logical: str, data: bytes, mode: int) -> None:
    """Write a file atomically with ``mode``."""
    target = host.path(logical)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{target.name}.tmp")
    temp.unlink(missing_ok=True)
    descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(descriptor, "wb") as handle:
        os.fchmod(handle.fileno(), mode)
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, target)


def log(host: Host, text: str) -> None:
    """Append command output to the log that only root can read."""
    path = host.path(LOG)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(descriptor, "a", encoding="utf-8") as handle:
        os.fchmod(handle.fileno(), 0o600)
        handle.write(text)


def run(host: Host, argv: Sequence[str], what: str) -> str:
    """Run a command, log its output, and raise with a fixed reason if it fails."""
    code, output = host.run(argv)
    log(host, f"--- {what} (exit {code})\n{output}\n")
    if code != 0:
        raise NodeOpsError(f"{what} failed (exit {code}); read {LOG}")
    return output


def node_name(host: Host) -> str:
    """Return the ``node-name`` that cloud-init wrote."""
    return config_value(host, NODE_RE, "node-name")


def config_value(host: Host, pattern: re.Pattern[str], key: str) -> str:
    """Return one value of the k3s configuration."""
    try:
        match = pattern.search(host.path(CONFIG).read_text(encoding="utf-8"))
    except OSError:
        match = None
    if match is None:
        raise NodeOpsError(f"{CONFIG} has no {key}; is this a k3s node?")
    return match.group(1)


def check_peer(host: Host, server: str) -> None:
    """Refuse the node itself and a server of another cluster."""
    own = config_value(host, ADDRESS_RE, "node-ip")
    if server == own:
        raise NodeOpsError(f"{server} is this node; give the restored server")
    if server.rpartition(".")[0] != own.rpartition(".")[0]:
        raise NodeOpsError(f"{server} is in another cluster than {own}")


def set_server(host: Host, address: str) -> None:
    """Point k3s at a peer, or at nobody with an empty address.

    k3s reads the directory after ``config.yaml``, so this wins over the address of
    the first server, which a joined node carries from its installation.
    """
    server = f"https://{address}:6443" if address else ""
    write(host, DROP_IN, f"server: {json.dumps(server)}\n".encode(), 0o600)


def installed_version(host: Host, binary: str = K3S) -> str:
    """Return the version of a k3s binary."""
    words = run(host, [binary, "--version"], "k3s --version").split()
    if len(words) < 3 or not VERSION_RE.fullmatch(words[2]):
        raise NodeOpsError("k3s --version gave no version")
    return words[2]


def wait_ready(host: Host, node: str, version: str) -> None:
    """Wait until the node is Ready and runs ``version``."""
    path = (
        '{.status.nodeInfo.kubeletVersion} {.status.conditions[?(@.type=="Ready")]'
        ".status}"
    )
    argv = [K3S, "kubectl", "get", "node", node, "-o", f"jsonpath={path}"]
    deadline = host.now() + READY_TIMEOUT
    while host.run(argv) != (0, f"{version} True"):
        if host.now() >= deadline:
            raise NodeOpsError(f"{node} is not Ready with {version}; read journal k3s")
        host.sleep(POLL_SECONDS)
    say(host, f"{node} is Ready with {version}")


# ------------------------------------------------------------------------- jobs


def list_snapshots(host: Host) -> None:
    """Print the snapshots on the disk of this node, the newest first."""
    folder = host.path(SNAPSHOTS)
    files = [item for item in folder.glob("*") if item.is_file()]
    if not files:
        raise NodeOpsError("no snapshot on this disk; use one from the R2 bucket")
    for item in sorted(files, key=lambda file: file.stat().st_mtime, reverse=True):
        stat = item.stat()
        taken = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stat.st_mtime))
        host.out(f"{taken} {stat.st_size:>12} {item.name}")


def snapshot_arguments(host: Host, name: str, source: str) -> list[str]:
    """Return the k3s arguments that name the snapshot."""
    if source == "r2":
        return [f"--cluster-reset-restore-path={name}"]
    path = f"{SNAPSHOTS}/{name}"
    if not host.path(path).is_file():
        raise NodeOpsError(f"snapshot {name} is not in {SNAPSHOTS}")
    return ["--etcd-s3=false", f"--cluster-reset-restore-path={path}"]


def restore(host: Host, job: dict[str, Any]) -> None:
    """Make this node a cluster of one server with the state of a snapshot."""
    arguments = snapshot_arguments(host, job["snapshot"], job["source"])
    use_previous_binary(host, job["previous_binary"])
    set_server(host, "")
    say(host, f"restoring {job['snapshot']} from {job['source']}")
    output = run(host, [K3S, "server", "--cluster-reset", *arguments], "cluster-reset")
    if RESET_DONE not in output:
        raise NodeOpsError(f"k3s did not report the reset; read {LOG}")
    say(host, "restored; this node is now the only etcd member")


def rejoin(host: Host, job: dict[str, Any]) -> None:
    """Put the old datastore aside, so that this node joins the restored server."""
    use_previous_binary(host, job["previous_binary"])
    datastore = host.path(DATASTORE)
    if datastore.exists():
        aside = f"{DATASTORE}-before-rejoin-{int(host.now())}"
        datastore.rename(host.path(aside))
        say(host, f"the old datastore is in {aside}")
    set_server(host, job["server"])
    say(host, f"this node joins {job['server']}")


def needs_previous_binary(host: Host, wanted: str | None) -> bool:
    """Return whether the kept binary must come back, and refuse a wrong one.

    A server that was not upgraded has the wanted version already. Its kept binary, if
    any, is from the upgrade before and is too old.
    """
    if wanted is None or installed_version(host) == wanted:
        return False
    if not host.path(K3S_PREVIOUS).is_file():
        raise NodeOpsError(f"{K3S_PREVIOUS} does not exist")
    kept = installed_version(host, K3S_PREVIOUS)
    if kept != wanted:
        raise NodeOpsError(f"{K3S_PREVIOUS} is {kept}, not {wanted}")
    return True


def use_previous_binary(host: Host, wanted: str | None) -> None:
    """Put back the k3s binary that ``upgrade`` kept, if it is needed."""
    if needs_previous_binary(host, wanted):
        write(host, K3S, host.path(K3S_PREVIOUS).read_bytes(), 0o755)
        say(host, f"k3s is {installed_version(host)} again")


JOBS: dict[str, Callable[[Host, dict[str, Any]], None]] = {
    "restore": restore,
    "rejoin": rejoin,
}


def schedule(host: Host, job: dict[str, Any]) -> None:
    """Write the job and the unit that runs it once before the next start of k3s."""
    node = node_name(host)
    if job["action"] == "restore":
        snapshot_arguments(host, job["snapshot"], job["source"])
    else:
        check_peer(host, job["server"])
    needs_previous_binary(host, job["previous_binary"])
    if not host.path(SCRIPT).is_file():
        raise NodeOpsError(f"copy this script to {SCRIPT} first")
    write(host, UNIT, UNIT_TEXT.encode(), 0o644)
    write(host, JOB, (json.dumps(job, sort_keys=True) + "\n").encode(), 0o600)
    link = host.path(UNIT_LINK)
    link.parent.mkdir(parents=True, exist_ok=True)
    link.unlink(missing_ok=True)
    link.symlink_to(UNIT)
    say(host, f"{job['action']} of {node} runs at the next boot, before k3s")


def cancel(host: Host) -> None:
    """Remove a job that did not run, or that failed."""
    host.path(UNIT_LINK).unlink(missing_ok=True)
    host.path(JOB).unlink(missing_ok=True)
    say(host, "no job is scheduled")


def run_job(host: Host) -> None:
    """Run the scheduled job once. A failed job stays, and k3s does not start."""
    path = host.path(JOB)
    if not path.exists():
        say(host, "no job is scheduled")
        return
    job = json.loads(path.read_text(encoding="utf-8"))
    JOBS[job["action"]](host, job)
    os.replace(path, host.path(JOB_DONE))
    host.path(UNIT_LINK).unlink(missing_ok=True)
    say(host, "job done, k3s starts now")


# ---------------------------------------------------------------------- upgrade


def version_key(version: str) -> tuple[int, ...]:
    """Return a k3s version as numbers."""
    match = VERSION_RE.fullmatch(version)
    if match is None:
        raise NodeOpsError("the pin has no k3s version like v1.34.13+k3s1")
    return tuple(int(part) for part in match.groups())


def read_pin(text: str) -> dict[str, str]:
    """Return the checked content of ``pulumi/clusters/k3s-pin.json``."""
    try:
        raw = json.loads(text)
        pin = {key: str(raw[key]) for key in ("version", "url", "sha256")}
    except (ValueError, KeyError, TypeError) as exc:
        raise NodeOpsError("the pin is not the JSON of k3s-pin.json") from exc
    version_key(pin["version"])
    if not SHA256_RE.fullmatch(pin["sha256"]):
        raise NodeOpsError("the pin has no sha256")
    return pin


def check_step(current: str, wanted: str) -> None:
    """Refuse a downgrade and a step of more than one minor version."""
    old, new = version_key(current), version_key(wanted)
    if new <= old:
        raise NodeOpsError(f"{wanted} is not newer than {current}")
    if new[0] != old[0] or new[1] - old[1] > 1:
        raise NodeOpsError(f"{current} to {wanted} skips a minor version")


def upgrade(host: Host, pin_text: str) -> None:
    """Take a snapshot, replace the k3s binary with the pinned one and restart it."""
    pin = read_pin(pin_text)
    node = node_name(host)
    current = installed_version(host)
    if hashlib.sha256(host.path(K3S).read_bytes()).hexdigest() == pin["sha256"]:
        say(host, f"{current} is on the disk already, so only the restart is left")
    else:
        replace_binary(host, pin, current)
    run(host, ["systemctl", "restart", "k3s"], "restart of k3s")
    wait_ready(host, node, pin["version"])


def replace_binary(host: Host, pin: dict[str, str], current: str) -> None:
    """Take a snapshot, keep the old binary and put the pinned one in its place."""
    check_step(current, pin["version"])
    binary = host.fetch(pin["url"])
    if hashlib.sha256(binary).hexdigest() != pin["sha256"]:
        raise NodeOpsError("the k3s download has another checksum than the pin")
    name = "pre-upgrade-" + re.sub(r"[^a-z0-9]+", "-", current)
    run(host, [K3S, "etcd-snapshot", "save", "--name", name], "snapshot")
    say(host, f"snapshot {name} is saved")
    write(host, K3S_PREVIOUS, host.path(K3S).read_bytes(), 0o755)
    write(host, K3S, binary, 0o755)


# -------------------------------------------------------------------------- cli


def snapshot_name(value: str) -> str:
    """Accept one plain snapshot file name."""
    if not NAME_RE.fullmatch(value):
        raise argparse.ArgumentTypeError("give the plain name of one snapshot")
    return value


def k3s_version(value: str) -> str:
    """Accept one k3s version."""
    if not VERSION_RE.fullmatch(value):
        raise argparse.ArgumentTypeError("give a version like v1.34.13+k3s1")
    return value


def server_address(value: str) -> str:
    """Accept the WireGuard address of a server."""
    try:
        address = ipaddress.IPv4Address(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("give an IPv4 address") from exc
    if address not in ipaddress.ip_network("10.89.0.0/16"):
        raise argparse.ArgumentTypeError("give the WireGuard address of a server")
    return value


def build_parser() -> argparse.ArgumentParser:
    """Return the command line."""
    parser = argparse.ArgumentParser(prog="k3s_node_ops.py")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("snapshots", help="list the snapshots on this disk")
    plan = commands.add_parser("schedule", help="run a job once at the next boot")
    jobs = plan.add_subparsers(dest="action", required=True)
    old: dict[str, Any] = {
        "type": k3s_version,
        "metavar": "VERSION",
        "help": "go back to this k3s, which the upgrade kept",
    }
    item = jobs.add_parser("restore", help="restore a snapshot on this one server")
    item.add_argument("--snapshot", required=True, type=snapshot_name)
    item.add_argument("--source", choices=("r2", "disk"), default="r2")
    item.add_argument("--previous-binary", **old)
    item = jobs.add_parser("rejoin", help="join the restored server again")
    item.add_argument("--server", required=True, type=server_address)
    item.add_argument("--previous-binary", **old)
    commands.add_parser("cancel", help="remove the scheduled job")
    commands.add_parser("run-job", help="used by the unit vilna-node-ops")
    item = commands.add_parser("upgrade", help="install the pinned k3s on this node")
    item.add_argument("--pin", required=True, help="content of k3s-pin.json")
    return parser


def dispatch(host: Host, args: argparse.Namespace) -> None:
    """Run the chosen command."""
    if args.command == "schedule":
        job = {key: value for key, value in vars(args).items() if key != "command"}
        schedule(host, job)
    elif args.command == "upgrade":
        upgrade(host, args.pin)
    else:
        {"snapshots": list_snapshots, "cancel": cancel, "run-job": run_job}[
            args.command
        ](host)


def main(argv: Sequence[str] | None = None, host: Host | None = None) -> int:
    """Run the command line."""
    args = build_parser().parse_args(argv)
    try:
        dispatch(host or system_host(), args)
    except NodeOpsError as exc:
        print(f"node-ops: {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
