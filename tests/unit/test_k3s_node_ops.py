"""Tests of the script that restores, rejoins and upgrades one k3s server."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import runpy
import subprocess
import sys
import urllib.error
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import k3s_first_boot  # noqa: E402
import k3s_node_ops as ops  # noqa: E402

OLD = "v1.34.13+k3s1"
NEW = "v1.35.12+k3s1"
OLDER = "v1.33.20+k3s1"
SNAPSHOT = "etcd-snapshot-main-1-1798067922"
BINARY = b"new k3s"
URL = "https://example.test/k3s"
PIN = {"version": NEW, "url": URL, "sha256": hashlib.sha256(BINARY).hexdigest()}


class Fake:
    """A node in a temporary directory with a scripted k3s."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.calls: list[list[str]] = []
        self.lines: list[str] = []
        self.clock = 1000.0
        self.reset_output = f"level=info msg={ops.RESET_DONE}"
        self.codes: dict[str, int] = {}
        self.version_text: str | None = None
        self.not_ready = 0
        self.put(ops.CONFIG, b"node-name: main-1\nnode-ip: 10.89.0.1\n")
        self.put(ops.K3S, b"old k3s")
        self.put(ops.SCRIPT, b"script")
        self.host = ops.Host(
            run=self.run,
            fetch=lambda url: BINARY if url == URL else b"",
            now=lambda: self.clock,
            sleep=self.sleep,
            root=root,
            out=self.lines.append,
        )

    def path(self, logical: str) -> Path:
        return self.root / logical.lstrip("/")

    def put(self, logical: str, data: bytes) -> Path:
        path = self.path(logical)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def sleep(self, seconds: float) -> None:
        self.clock += seconds

    def version(self, binary: str = ops.K3S) -> str:
        content = self.path(binary).read_bytes()
        return {BINARY: NEW, b"older k3s": OLDER}.get(content, OLD)

    def run(self, argv: Sequence[str]) -> tuple[int, str]:
        self.calls.append(list(argv))
        if "--version" in argv:
            text = self.version_text
            return (
                0,
                f"k3s version {self.version(argv[0])} (abc)\n"
                if text is None
                else text,
            )
        if "--cluster-reset" in argv:
            return self.codes.get("reset", 0), self.reset_output
        if "kubectl" in argv:
            self.not_ready -= 1
            return 0, f"{self.version()} {'Unknown' if self.not_ready >= 0 else 'True'}"
        return self.codes.get(argv[1], 0), "token: do-not-print"

    def main(self, *argv: str) -> int:
        return ops.main(argv, self.host)


@pytest.fixture
def node(tmp_path: Path) -> Fake:
    return Fake(tmp_path)


def _mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


# ------------------------------------------------------------- restore and rejoin


def test_restore_runs_once_before_k3s_and_leaves_no_peer(node: Fake) -> None:
    assert node.main("schedule", "restore", "--snapshot", SNAPSHOT) == 0
    assert node.calls == []  # nothing happens before the reboot
    link = node.path(ops.UNIT_LINK)
    assert os.readlink(link) == ops.UNIT
    assert node.path(ops.UNIT).read_text(encoding="utf-8") == ops.UNIT_TEXT
    assert _mode(node.path(ops.JOB)) == 0o600

    assert node.main("run-job") == 0
    assert node.calls == [
        [
            ops.K3S,
            "server",
            "--cluster-reset",
            f"--cluster-reset-restore-path={SNAPSHOT}",
        ]
    ]
    drop_in = node.path(ops.DROP_IN)
    assert drop_in.read_text(encoding="utf-8") == 'server: ""\n'
    assert _mode(drop_in) == 0o600
    assert not link.is_symlink()
    assert not node.path(ops.JOB).exists()
    assert json.loads(node.path(ops.JOB_DONE).read_text())["snapshot"] == SNAPSHOT

    node.calls.clear()
    assert node.main("run-job") == 0
    assert node.calls == []
    assert node.lines[-1] == "node-ops: no job is scheduled"


def test_restore_from_the_disk_does_not_ask_r2(node: Fake) -> None:
    node.put(f"{ops.SNAPSHOTS}/{SNAPSHOT}", b"data")
    argv = ["schedule", "restore", "--snapshot", SNAPSHOT, "--source", "disk"]
    assert node.main(*argv) == 0
    assert node.main("run-job") == 0
    assert node.calls[0][-2:] == [
        "--etcd-s3=false",
        f"--cluster-reset-restore-path={ops.SNAPSHOTS}/{SNAPSHOT}",
    ]


def test_restore_from_the_disk_needs_the_file(
    node: Fake, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["schedule", "restore", "--snapshot", SNAPSHOT, "--source", "disk"]
    assert node.main(*argv) == 1
    assert f"snapshot {SNAPSHOT} is not in" in capsys.readouterr().err
    assert not node.path(ops.JOB).exists()


@pytest.mark.parametrize(
    ("code", "output", "reason"),
    [
        (1, "snapshot missing hash token: secret", "cluster-reset failed (exit 1)"),
        (0, "started normally", "k3s did not report the reset"),
    ],
)
def test_failed_restore_keeps_the_job_so_k3s_stays_down(
    node: Fake,
    capsys: pytest.CaptureFixture[str],
    code: int,
    output: str,
    reason: str,
) -> None:
    node.codes["reset"], node.reset_output = code, output
    node.main("schedule", "restore", "--snapshot", SNAPSHOT)
    assert node.main("run-job") == 1
    error = capsys.readouterr().err
    assert reason in error
    assert "secret" not in error + "".join(node.lines)
    assert output in node.path(ops.LOG).read_text(encoding="utf-8")
    assert _mode(node.path(ops.LOG)) == 0o600
    assert node.path(ops.JOB).exists()
    assert node.path(ops.UNIT_LINK).is_symlink()

    assert node.main("cancel") == 0
    assert not node.path(ops.JOB).exists()
    assert not node.path(ops.UNIT_LINK).is_symlink()


def test_rejoin_keeps_the_old_datastore_and_joins_the_restored_server(
    node: Fake,
) -> None:
    node.put(f"{ops.DATASTORE}/etcd/member", b"old")
    assert node.main("schedule", "rejoin", "--server", "10.89.0.2") == 0
    assert node.main("run-job") == 0
    assert not node.path(ops.DATASTORE).exists()
    aside = node.path(f"{ops.DATASTORE}-before-rejoin-1000")
    assert (aside / "etcd/member").read_bytes() == b"old"
    text = node.path(ops.DROP_IN).read_text(encoding="utf-8")
    assert text == 'server: "https://10.89.0.2:6443"\n'
    assert node.calls == []


def test_rejoin_works_on_an_empty_server(node: Fake) -> None:
    node.main("schedule", "rejoin", "--server", "10.89.0.2")
    assert node.main("run-job") == 0
    assert not any("old datastore" in line for line in node.lines)


@pytest.mark.parametrize(
    "job", [["restore", "--snapshot", SNAPSHOT], ["rejoin", "--server", "10.89.0.2"]]
)
def test_previous_binary_comes_back_before_the_job(node: Fake, job: list[str]) -> None:
    node.put(ops.K3S, BINARY)
    node.put(ops.K3S_PREVIOUS, b"old k3s")
    assert node.main("schedule", *job, "--previous-binary", OLD) == 0
    assert node.main("run-job") == 0
    assert node.path(ops.K3S).read_bytes() == b"old k3s"
    assert _mode(node.path(ops.K3S)) == 0o755
    assert node.calls[0] == [ops.K3S, "--version"]
    assert f"node-ops: k3s is {OLD} again" in node.lines


REJOIN = ["schedule", "rejoin", "--server", "10.89.0.2"]


@pytest.mark.parametrize(
    ("kept", "reason"),
    [
        (None, "k3s.previous does not exist"),
        (b"older k3s", f"k3s.previous is {OLDER}, not {OLD}"),
    ],
)
def test_previous_binary_must_be_the_wanted_one(
    node: Fake, capsys: pytest.CaptureFixture[str], kept: bytes | None, reason: str
) -> None:
    node.put(ops.K3S, BINARY)
    if kept is not None:
        node.put(ops.K3S_PREVIOUS, kept)
    assert node.main(*REJOIN, "--previous-binary", OLD) == 1
    assert reason in capsys.readouterr().err
    assert not node.path(ops.JOB).exists()


def test_a_server_that_was_not_upgraded_keeps_its_binary(node: Fake) -> None:
    node.put(ops.K3S_PREVIOUS, b"older k3s")
    assert node.main(*REJOIN, "--previous-binary", OLD) == 0
    assert node.main("run-job") == 0
    assert node.path(ops.K3S).read_bytes() == b"old k3s"


def test_a_missing_binary_leaves_the_datastore_in_place(node: Fake) -> None:
    node.put(ops.K3S, BINARY)
    node.put(ops.K3S_PREVIOUS, b"old k3s")
    node.put(f"{ops.DATASTORE}/etcd/member", b"old")
    node.main(*REJOIN, "--previous-binary", OLD)
    node.path(ops.K3S_PREVIOUS).unlink()
    assert node.main("run-job") == 1
    assert node.path(f"{ops.DATASTORE}/etcd/member").exists()


@pytest.mark.parametrize(
    ("server", "reason"),
    [("10.89.0.1", "is this node"), ("10.89.1.1", "is in another cluster")],
)
def test_rejoin_needs_another_server_of_the_same_cluster(
    node: Fake, capsys: pytest.CaptureFixture[str], server: str, reason: str
) -> None:
    assert node.main("schedule", "rejoin", "--server", server) == 1
    assert reason in capsys.readouterr().err
    assert not node.path(ops.JOB).exists()


def test_schedule_replaces_an_older_job(node: Fake) -> None:
    node.main("schedule", "restore", "--snapshot", "wrong")
    node.main("schedule", "restore", "--snapshot", SNAPSHOT)
    assert json.loads(node.path(ops.JOB).read_text())["snapshot"] == SNAPSHOT


@pytest.mark.parametrize(
    ("missing", "reason"),
    [(ops.SCRIPT, "copy this script"), (ops.CONFIG, "has no node-name")],
)
def test_schedule_checks_the_node_first(
    node: Fake, capsys: pytest.CaptureFixture[str], missing: str, reason: str
) -> None:
    node.path(missing).unlink()
    assert node.main("schedule", "rejoin", "--server", "10.89.0.2") == 1
    assert reason in capsys.readouterr().err
    assert not node.path(ops.JOB).exists()


def test_config_without_a_node_name_is_refused(node: Fake) -> None:
    node.put(ops.CONFIG, b"token: x\n")
    with pytest.raises(ops.NodeOpsError, match="has no node-name"):
        ops.node_name(node.host)


def test_snapshots_lists_the_newest_first(
    node: Fake, capsys: pytest.CaptureFixture[str]
) -> None:
    assert node.main("snapshots") == 1
    assert "no snapshot on this disk" in capsys.readouterr().err
    for name, taken in (("a", 86400), ("b", 172800)):
        os.utime(node.put(f"{ops.SNAPSHOTS}/{name}", b"x" * 7), (taken, taken))
    assert node.main("snapshots") == 0
    assert node.lines == [
        "1970-01-03T00:00:00Z            7 b",
        "1970-01-02T00:00:00Z            7 a",
    ]


# ------------------------------------------------------------------------ upgrade


def test_upgrade_takes_a_snapshot_and_keeps_the_old_binary(node: Fake) -> None:
    node.not_ready = 2
    assert node.main("upgrade", "--pin", json.dumps(PIN)) == 0
    assert node.path(ops.K3S).read_bytes() == BINARY
    assert node.path(ops.K3S_PREVIOUS).read_bytes() == b"old k3s"
    assert _mode(node.path(ops.K3S)) == 0o755
    assert node.calls[1:3] == [
        [ops.K3S, "etcd-snapshot", "save", "--name", "pre-upgrade-v1-34-13-k3s1"],
        ["systemctl", "restart", "k3s"],
    ]
    assert node.clock == 1000 + 2 * ops.POLL_SECONDS
    assert node.lines[-1] == f"node-ops: main-1 is Ready with {NEW}"
    assert not any("do-not-print" in line for line in node.lines)


def test_upgrade_can_run_again_after_the_binary_was_replaced(node: Fake) -> None:
    node.put(ops.K3S, BINARY)
    node.put(ops.K3S_PREVIOUS, b"old k3s")
    assert node.main("upgrade", "--pin", json.dumps(PIN)) == 0
    assert node.path(ops.K3S_PREVIOUS).read_bytes() == b"old k3s"
    assert ["systemctl", "restart", "k3s"] in node.calls
    assert not any("etcd-snapshot" in call for call in node.calls)


def test_upgrade_reports_a_node_that_does_not_become_ready(
    node: Fake, capsys: pytest.CaptureFixture[str]
) -> None:
    node.not_ready = 10**6
    assert node.main("upgrade", "--pin", json.dumps(PIN)) == 1
    assert f"main-1 is not Ready with {NEW}" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("pin", "reason"),
    [
        ({"sha256": "0" * 64}, "another checksum"),
        ({"sha256": "abc"}, "no sha256"),
        ({"version": "1.35"}, "no k3s version"),
        ({"version": OLD}, "is not newer than"),
        ({"version": "v1.34.9+k3s1"}, "is not newer than"),
        ({"version": "v1.36.0+k3s1"}, "skips a minor version"),
        ({"version": "v2.0.0+k3s1"}, "skips a minor version"),
    ],
)
def test_upgrade_refuses_a_wrong_pin_and_changes_nothing(
    node: Fake,
    capsys: pytest.CaptureFixture[str],
    pin: dict[str, Any],
    reason: str,
) -> None:
    assert node.main("upgrade", "--pin", json.dumps(PIN | pin)) == 1
    assert reason in capsys.readouterr().err
    assert node.path(ops.K3S).read_bytes() == b"old k3s"
    assert not any("restart" in call for call in node.calls)


@pytest.mark.parametrize("text", ["", "[]", "{}", '"x"'])
def test_pin_must_be_the_json_of_the_pin_file(text: str) -> None:
    with pytest.raises(ops.NodeOpsError, match="not the JSON"):
        ops.read_pin(text)


def test_upgrade_stops_when_the_snapshot_fails(
    node: Fake, capsys: pytest.CaptureFixture[str]
) -> None:
    node.codes["etcd-snapshot"] = 1
    assert node.main("upgrade", "--pin", json.dumps(PIN)) == 1
    error = capsys.readouterr().err
    assert "snapshot failed (exit 1)" in error
    assert "do-not-print" not in error
    assert node.path(ops.K3S).read_bytes() == b"old k3s"


@pytest.mark.parametrize("text", ["", "k3s version unknown"])
def test_unknown_installed_version_is_refused(node: Fake, text: str) -> None:
    node.version_text = text
    with pytest.raises(ops.NodeOpsError, match="gave no version"):
        ops.installed_version(node.host)


def test_the_committed_pin_is_accepted() -> None:
    text = (ROOT / "pulumi/clusters/k3s-pin.json").read_text(encoding="utf-8")
    assert ops.read_pin(text)["version"] == json.loads(text)["version"]


# ------------------------------------------------------------ contract and effects


def test_unit_runs_before_the_unit_that_first_boot_installs() -> None:
    assert "Before=k3s.service" in ops.UNIT_TEXT
    assert f"{ops.SCRIPT} run-job" in ops.UNIT_TEXT
    assert ops.UNIT_LINK.startswith("/etc/systemd/system/k3s.service.requires/")
    assert f"{ops.K3S} server" in k3s_first_boot.K3S_UNIT_TEXT


@pytest.mark.parametrize("value", ["../x", "", "-x", "a b", "a/b", "x" * 202])
def test_snapshot_must_be_a_plain_name(value: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        ops.snapshot_name(value)


@pytest.mark.parametrize("value", ["main-1", "8.8.8.8", "10.89.0.1/16"])
def test_server_must_be_a_wireguard_address(value: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        ops.server_address(value)


def test_previous_binary_needs_a_version() -> None:
    assert ops.k3s_version(OLD) == OLD
    with pytest.raises(argparse.ArgumentTypeError):
        ops.k3s_version("1.34")


def test_system_run_returns_code_and_all_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    code = "import sys; print('a'); print('b', file=sys.stderr); sys.exit(3)"
    assert ops.system_run([sys.executable, "-c", code]) in [
        (3, "a\nb\n"),
        (3, "b\na\n"),
    ]
    assert ops.system_run(["/does/not/exist"]) == (127, "")

    def slow(*_: Any, **__: Any) -> None:
        raise subprocess.TimeoutExpired("x", 1)

    monkeypatch.setattr(ops.subprocess, "run", slow)
    assert ops.system_run(["x"]) == (124, "")


def test_system_fetch_reads_https_only(monkeypatch: pytest.MonkeyPatch) -> None:
    class Response:
        def __enter__(self) -> Response:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def read(self) -> bytes:
            return BINARY

    monkeypatch.setattr(ops.urllib.request, "urlopen", lambda *_, **__: Response())
    assert ops.system_fetch(URL) == BINARY
    with pytest.raises(ops.NodeOpsError, match="not https"):
        ops.system_fetch("http://example.test/k3s")

    def broken(*_: Any, **__: Any) -> None:
        raise urllib.error.URLError("no route")

    monkeypatch.setattr(ops.urllib.request, "urlopen", broken)
    with pytest.raises(ops.NodeOpsError, match=r"download failed \(URLError\)"):
        ops.system_fetch(URL)


def test_system_host_is_the_default(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    host = ops.system_host()
    assert host.root == Path("/")
    host.out("x")
    assert capsys.readouterr().out == "x\n"
    fake = Fake(tmp_path)
    monkeypatch.setattr(ops, "system_host", lambda: fake.host)
    assert ops.main(["cancel"]) == 0
    assert fake.lines == ["node-ops: no job is scheduled"]


def test_the_command_line_needs_a_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["k3s_node_ops.py"])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(ops.__file__, run_name="__main__")
    assert exit_info.value.code == 2
