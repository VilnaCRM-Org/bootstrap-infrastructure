"""A TLS client for the edge e2e: one handshake and at most one request.

It runs in a pod with ``python3 -c``: <server> <host> <TLS version> <ALPN protocol>
[<path> [<header name>]]. It prints one JSON object and never fails on a refused
handshake. The certificate comes from the private CA of a disposable cluster, so the
client reads its names and does not verify the chain.
"""

import json
import re
import socket
import ssl
import sys

ADDRESS = "203.0.113.7"
FORGED = "198.51.100.66"
FORGED_HEADERS = ("X-Forwarded-For", "X-Real-IP", "X_Real_IP", "X.Real.IP", "Forwarded")


def names(der):
    """The host names in the certificate, read from its bytes."""
    return [item.decode() for item in re.findall(rb"[a-z0-9.-]+\.[a-z]{2,}", der)]


def context(version, protocol):
    """A client that offers exactly one TLS version and one ALPN protocol."""
    made = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    made.check_hostname = False
    made.verify_mode = ssl.CERT_NONE
    # OpenSSL offers TLS 1.1 only at security level 0.
    made.set_ciphers("ALL:@SECLEVEL=0")
    chosen = ssl.TLSVersion[f"TLSv{version.replace('.', '_')}"]
    made.minimum_version = made.maximum_version = chosen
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


def probe(server, host, version, protocol, path="", *extra):
    """Return what the handshake and the request gave."""
    try:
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
