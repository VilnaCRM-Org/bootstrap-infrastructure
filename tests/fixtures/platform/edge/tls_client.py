"""A TLS client for the edge e2e: one handshake and at most one request.

The version ``floor`` sends two bare ClientHello messages instead, one for TLS 1.2 and
one for TLS 1.1, and tells how the server answers each. They differ only in the
version, so the first proves that the second is not refused for its form. No TLS
library is needed for it, which would have to allow an old version.

It runs in a pod with ``python3 -c``: <server> <host> <TLS version> <ALPN protocol>
[<path> [<header name>]]. It prints one JSON object and never fails on a refused
handshake. The certificate comes from the private CA of a disposable cluster, so the
client reads its names and does not verify the chain.
"""

import json
import re
import socket
import ssl
import struct
import sys

ADDRESS = "203.0.113.7"
FORGED = "198.51.100.66"
FORGED_HEADERS = ("X-Forwarded-For", "X-Real-IP", "X_Real_IP", "X.Real.IP", "Forwarded")


def names(der):
    """The host names in the certificate, read from its bytes."""
    return [item.decode() for item in re.findall(rb"[a-z0-9.-]+\.[a-z]{2,}", der)]


def sized(size, body):
    """Put the length of ``body`` in front of it."""
    return struct.pack(size, len(body)) + body


def extension(number, body):
    """One extension of a ClientHello."""
    return struct.pack(">H", number) + sized(">H", body)


def hello(host, minor):
    """A ClientHello for TLS 1.``minor`` as the highest version."""
    version = bytes([3, minor + 1])
    # ECDHE with AES: GCM for TLS 1.2 and CBC for both, for RSA and ECDSA certificates.
    ciphers = bytes.fromhex("c02fc02bc013c009")
    name = b"\0" + sized(">H", host.encode())
    extensions = (
        extension(0, sized(">H", name))
        + extension(10, sized(">H", bytes.fromhex("001d0017")))
        + extension(11, sized(">B", b"\0"))
        + extension(13, sized(">H", bytes.fromhex("0804040104030501")))
    )
    body = version + bytes(range(32)) + sized(">B", b"") + sized(">H", ciphers)
    body += sized(">B", b"\0") + sized(">H", extensions)
    message = b"\1" + struct.pack(">I", len(body))[1:] + body
    return b"\x16\3\1" + sized(">H", message)


def floor(server, host):
    """How the server answers a ClientHello of TLS 1.2 and one of TLS 1.1."""
    found = {}
    for minor in (2, 1):
        with socket.create_connection((server, 443), timeout=10) as raw:
            raw.sendall(hello(host, minor))
            answer = raw.makefile("rb").read(7)
        kind = {b"\x16": "handshake", b"\x15": "alert"}.get(answer[:1], "nothing")
        number = f" {answer[6]}" if kind == "alert" and len(answer) == 7 else ""
        found[f"1.{minor}"] = kind + number
    return found


def context(version, protocol):
    """A client that offers exactly one TLS version and one ALPN protocol."""
    made = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    made.check_hostname = False
    made.verify_mode = ssl.CERT_NONE
    made.minimum_version = ssl.TLSVersion.TLSv1_2
    if version == "1.3":
        made.minimum_version = ssl.TLSVersion.TLSv1_3
    else:
        made.maximum_version = ssl.TLSVersion.TLSv1_2
    made.set_alpn_protocols([protocol])
    return made


def request(link, host, path, extra):
    """Send one request with forged headers and return the answer."""
    lines = [f"GET {path} HTTP/1.1", f"Host: {host}", f"CF-Connecting-IP: {ADDRESS}"]
    if extra:
        lines += [f"{name}: must-not-pass" for name in extra]
    else:
        lines += [f"{name}: {FORGED}" for name in FORGED_HEADERS]
    link.sendall("\r\n".join([*lines, "Connection: close", "", ""]).encode())
    parts = []
    while part := link.recv(65536):
        parts.append(part)
    return b"".join(parts).decode("utf-8", "replace")


def probe(server, host, version, protocol="", path="", *extra):
    """Return what the handshake and the request gave."""
    try:
        if version == "floor":
            return floor(server, host)
        with socket.create_connection((server, 443), timeout=10) as raw:
            with context(version, protocol).wrap_socket(
                raw, server_hostname=host
            ) as link:
                found = {
                    "version": link.version(),
                    "alpn": link.selected_alpn_protocol(),
                    "names": names(link.getpeercert(True)),
                }
                if path:
                    found["answer"] = request(link, host, path, extra)
                return found
    except ssl.SSLError as error:
        return {"error": error.reason or "SSLError"}
    except OSError as error:
        return {"error": type(error).__name__}


if __name__ == "__main__":
    print(json.dumps(probe(*sys.argv[1:])))
