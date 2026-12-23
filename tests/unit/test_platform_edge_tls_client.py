"""The TLS client of the edge e2e against a local TLS server."""

from __future__ import annotations

import importlib.util
import socket
import ssl
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from test_platform_tree_support import ROOT

pe = importlib.import_module("platform_edge")
keys = importlib.import_module("_cluster_secrets_keys")
SPEC = importlib.util.spec_from_file_location("tls_client", ROOT / pe.TLS_SCRIPT)
assert SPEC is not None
assert SPEC.loader is not None
client = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(client)


@pytest.fixture
def server(tmp_path: Path, monkeypatch: Any) -> Iterator[list[bytes]]:
    """A server with the TLS floor of the edge that answers one line per request."""
    key, cert = keys.new_sealing()
    (tmp_path / "key").write_text(keys.key_pem(key), encoding="ascii")
    (tmp_path / "cert").write_text(keys.cert_pem(cert), encoding="ascii")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tmp_path / "cert", tmp_path / "key")
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.set_alpn_protocols(["h2", "http/1.1"])
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    real = socket.create_connection
    monkeypatch.setattr(
        client.socket,
        "create_connection",
        lambda address, timeout: real((address[0], port), timeout),
    )
    seen: list[bytes] = []

    def serve() -> None:
        while True:
            try:
                raw, _ = listener.accept()
            except OSError:
                return
            try:
                with context.wrap_socket(raw, server_side=True) as link:
                    if link.selected_alpn_protocol() == "http/1.1":
                        seen.append(link.recv(65536))
                        link.sendall(b"HTTP/1.1 200 OK\r\n\r\nhello")
            except OSError:
                pass

    threading.Thread(target=serve, daemon=True).start()
    yield seen
    listener.close()


def test_the_client_speaks_exactly_one_version_and_protocol(
    server: list[bytes],
) -> None:
    got = client.probe("127.0.0.1", "www.example.com", "1.2", "h2")
    assert (got["version"], got["alpn"]) == ("TLSv1.2", "h2")
    got = client.probe("127.0.0.1", "www.example.com", "1.3", "h2")
    assert got["version"] == "TLSv1.3"


def test_the_client_sees_the_floor_of_the_server(server: list[bytes]) -> None:
    got = client.probe("127.0.0.1", "www.example.com", "floor")
    assert got == {"1.2": "handshake", "1.1": "alert 70"}


def test_a_server_that_hangs_up_is_no_refusal(monkeypatch: Any) -> None:
    def connect(address: Any, timeout: int) -> socket.socket:
        ours, theirs = socket.socketpair()
        theirs.shutdown(socket.SHUT_WR)
        peers.append(theirs)
        return ours

    peers: list[socket.socket] = []
    monkeypatch.setattr(client.socket, "create_connection", connect)
    assert client.floor("x", "www.example.com") == {"1.2": "nothing", "1.1": "nothing"}
    for peer in peers:
        peer.close()


def test_the_client_sends_forged_or_odd_headers(server: list[bytes]) -> None:
    where = ("127.0.0.1", "www.example.com", "1.2", "http/1.1", "/x")
    assert client.probe(*where)["answer"].endswith("hello")
    client.probe(*where, "X_Probe")
    first, second = server
    assert f"X_Real_IP: {pe.FORGED_ADDRESS}\r\n".encode() in first
    assert f"CF-Connecting-IP: {pe.CLIENT_ADDRESS}\r\n".encode() in first
    assert f"X_Probe: {pe.BAD_VALUE}\r\n".encode() in second


def test_the_client_reads_host_names_and_reports_a_dead_server() -> None:
    assert client.names(b"\x82\x10vilnacrmtest.com0\x01") == ["vilnacrmtest.com"]
    got = client.probe("127.0.0.1", "x", "1.2", "h2")
    assert got == {"error": "ConnectionRefusedError"}
