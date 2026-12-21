"""Unit tests for the external network check (issue 792).

No test opens a socket: the connector is injected or ``socket`` is replaced.
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import contabo_network_check as nc  # noqa: E402

A1, A2 = "85.190.234.133", "185.177.116.94"
PORTS = list(nc.PORTS)


def refuse(address: str, port: int, timeout: float) -> None:
    """Fail as a closed port does."""
    raise ConnectionRefusedError


def drop(address: str, port: int, timeout: float) -> None:
    """Fail as a filtered port does."""
    raise TimeoutError


def accept(address: str, port: int, timeout: float) -> None:
    """Succeed as an open port does."""


def write_values(path: Path, text: str) -> Path:
    """Write a values file and return its path."""
    path.write_text(text, encoding="utf-8")
    return path


def test_the_port_list_and_limits_are_fixed() -> None:
    """The probe is small and polite."""
    assert nc.PORTS == (22, 80, 443, 2379, 2380, 6443, 9100, 10249, 10250)
    assert nc.MAX_WORKERS == 8
    assert nc.DEFAULT_TIMEOUT == pytest.approx(3.0)


@pytest.mark.parametrize(
    ("text", "expected"), [(A1, A1), (f"{A1}/32", A1), ("8.8.8.8/32", "8.8.8.8")]
)
def test_parse_address_accepts_public_ipv4(text: str, expected: str) -> None:
    """A plain address and a /32 are both accepted."""
    assert nc.parse_address(text) == expected


@pytest.mark.parametrize(
    "text",
    [f"{A1}/24", f"{A1}/", "abc", "2001:db8::1", "10.0.0.1", "192.168.1.1/32", ""],
)
def test_parse_address_rejects_other_input(text: str) -> None:
    """Non-/32, non-IPv4 and non-public addresses are input errors."""
    with pytest.raises(nc.InputError):
        nc.parse_address(text)


def test_load_addresses_reads_node_cidrs(tmp_path: Path) -> None:
    """The /32 entries of cluster.nodeCidrs become plain addresses."""
    path = write_values(
        tmp_path / "v.yaml", f"cluster:\n  nodeCidrs:\n    - {A1}/32\n    - {A2}/32\n"
    )
    assert nc.load_addresses(path) == [A1, A2]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "cluster: 1\n",
        "cluster: {}\n",
        "cluster:\n  nodeCidrs: []\n",
        "cluster:\n  nodeCidrs: x\n",
        "cluster:\n  nodeCidrs: [10.0.0.0/8]\n",
        "a: [\n",
    ],
)
def test_load_addresses_rejects_bad_files(tmp_path: Path, text: str) -> None:
    """A missing list, a bad entry or invalid YAML is an input error."""
    with pytest.raises(nc.InputError):
        nc.load_addresses(write_values(tmp_path / "v.yaml", text))


def test_load_addresses_rejects_a_missing_file(tmp_path: Path) -> None:
    """An unreadable file is an input error."""
    with pytest.raises(nc.InputError, match="cannot read"):
        nc.load_addresses(tmp_path / "absent.yaml")


def test_the_committed_values_file_gives_public_addresses() -> None:
    """The real tenancy values parse with the same rules."""
    addresses = nc.load_addresses(nc.DEFAULT_VALUES)
    assert addresses and all(nc.parse_address(item) == item for item in addresses)


@pytest.mark.parametrize(
    ("error", "state"),
    [
        (None, "open"),
        (ConnectionRefusedError(), "closed"),
        (ConnectionResetError(), "closed"),
        (TimeoutError(), "filtered"),
        (OSError("Network is unreachable"), "error"),
        (PermissionError(), "error"),
    ],
)
def test_classify_maps_errors_to_states(error: Exception | None, state: str) -> None:
    """Each connect outcome maps to exactly one state."""

    def connector(address: str, port: int, timeout: float) -> None:
        if error is not None:
            raise error

    assert nc.classify(connector, A1, 22, 1.0) == {
        "address": A1,
        "port": 22,
        "state": state,
    }


def test_run_checks_probes_every_port_once_in_order() -> None:
    """Addresses are deduplicated and sorted; each pair is probed once."""
    seen: list[tuple[str, int, float]] = []
    lock = threading.Lock()

    def connector(address: str, port: int, timeout: float) -> None:
        with lock:
            seen.append((address, port, timeout))
        raise TimeoutError

    results = nc.run_checks([A1, A2, A1], connector, 2.5)
    assert [(r["address"], r["port"]) for r in results] == [
        (a, p) for a in (A1, A2) for p in PORTS
    ]
    assert len(seen) == 2 * len(PORTS) and {s[2] for s in seen} == {2.5}


def test_run_checks_never_exceeds_eight_connections() -> None:
    """At most eight connects run at the same time."""
    lock = threading.Lock()
    state = {"now": 0, "peak": 0}
    gate = threading.Barrier(nc.MAX_WORKERS)

    def connector(address: str, port: int, timeout: float) -> None:
        with lock:
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
        try:
            gate.wait(timeout=0.05)
        except threading.BrokenBarrierError:
            pass
        with lock:
            state["now"] -= 1

    nc.run_checks([A1, A2], connector, 1.0)
    assert 1 <= state["peak"] <= nc.MAX_WORKERS


def test_summary_and_report_shape() -> None:
    """One line per address; the JSON report lists every probe."""
    results = [
        {"address": A1, "port": 22, "state": "filtered"},
        {"address": A1, "port": 80, "state": "open"},
        {"address": A1, "port": 443, "state": "closed"},
        {"address": A2, "port": 22, "state": "filtered"},
    ]
    assert nc.summary_lines(results) == [
        f"{A1}: filtered 22; open 80; closed 443; error none",
        f"{A2}: filtered 22; open none; closed none; error none",
    ]
    document = nc.report(results)
    assert document["schema"] == nc.SCHEMA
    assert document["results"] == results and document["allFiltered"] is False
    assert nc.report(results[:1] + results[3:])["allFiltered"] is True


def test_positive_timeout_parser() -> None:
    """The timeout must be a number above zero."""
    assert nc._positive("0.5") == pytest.approx(0.5)
    for text in ("0", "-1", "x", "nan", "inf"):
        with pytest.raises(argparse.ArgumentTypeError):
            nc._positive(text)


def test_main_all_filtered_exits_zero_and_writes_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Exit 0, one line per address and a JSON file when all is filtered."""
    out = tmp_path / "report.json"
    code = nc.main(
        ["--address", A1, "--address", f"{A2}/32", "--output", str(out)],
        connector=drop,
    )
    assert code == 0
    lines = capsys.readouterr().out.splitlines()
    ports = ",".join(map(str, PORTS))
    assert lines[0] == f"{A1}: filtered {ports}; open none; closed none; error none"
    assert len(lines) == 2
    document = json.loads(out.read_text(encoding="utf-8"))
    assert document["allFiltered"] is True
    assert len(document["results"]) == 2 * len(PORTS)


@pytest.mark.parametrize("connector", [accept, refuse])
def test_main_exits_one_when_any_port_answers(
    connector: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """An open or a closed port is not filtered."""
    assert nc.main(["--address", A1, "--timeout", "1"], connector=connector) == 1
    assert A1 in capsys.readouterr().out


def test_main_reads_the_values_file(tmp_path: Path) -> None:
    """Without --address the addresses come from --values."""
    path = write_values(tmp_path / "v.yaml", f"cluster:\n  nodeCidrs: [{A1}/32]\n")
    assert nc.main(["--values", str(path)], connector=drop) == 0


def test_main_reports_input_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A bad address, a bad file or an unwritable output exits 2."""
    assert nc.main(["--address", "10.0.0.1"], connector=drop) == 2
    assert nc.main(["--values", str(tmp_path / "none.yaml")], connector=drop) == 2
    blocked = tmp_path / "missing" / "out.json"
    assert nc.main(["--address", A1, "--output", str(blocked)], connector=drop) == 2
    assert capsys.readouterr().err.count("contabo network check refused") == 3


def test_tcp_connect_uses_a_timeout_and_closes(monkeypatch: pytest.MonkeyPatch) -> None:
    """The default connector opens one connection with the timeout and closes it."""
    calls: list[Any] = []

    class FakeSocket:
        def close(self) -> None:
            calls.append("close")

    def create(target: tuple[str, int], timeout: float) -> FakeSocket:
        calls.append((target, timeout))
        return FakeSocket()

    monkeypatch.setattr(socket, "create_connection", create)
    nc.tcp_connect(A1, 22, 3.0)
    assert calls == [((A1, 22), 3.0), "close"]


def test_exit_code_prefers_an_answer_then_an_error() -> None:
    """An answer exits 1, an error alone exits 2, all filtered exits 0."""

    def row(state: str) -> dict[str, Any]:
        return {"address": A1, "port": 22, "state": state}

    assert nc.exit_code([row("filtered")]) == 0
    assert nc.exit_code([row("filtered"), row("error")]) == 2
    assert nc.exit_code([row("error"), row("closed")]) == 1
    assert nc.exit_code([row("open")]) == 1


def test_main_local_errors_are_inconclusive(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No route on the probing host never looks like a filtered port."""

    def no_route(address: str, port: int, timeout: float) -> None:
        raise OSError("Network is unreachable")

    assert nc.main(["--address", A1], connector=no_route) == 2
    captured = capsys.readouterr()
    assert "inconclusive" in captured.err
    assert "error 22," in captured.out
