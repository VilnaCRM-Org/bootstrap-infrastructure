"""In-cluster probes for the k3d edge harness.

Every probe runs ``curl`` (or busybox ``nc`` for PROXY v2) inside the probe pod
of the actor namespace: ``cloudflared`` is the tunnel stand-in, ``other`` the
attacker. Probe output is parsed here; verdicts live in ``_k8s_edge_spike_verdicts``.
"""

from __future__ import annotations

import ipaddress
import json
import re
import struct
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from _k8s_edge_spike_cluster import Harness
from _k8s_edge_spike_pins import pin_int
from _k8s_edge_spike_runner import Completed
from _k8s_edge_spike_tls import first_certificate
from _k8s_edge_spike_verdicts import Outcome
from cryptography import x509

PROBE_POD = "probe"
STATUS_MARK = "@@status@@"
SEPARATOR = "@@end@@"
CURL_EXIT_KINDS = {7: "refused", 28: "timeout", 35: "tls_error", 60: "tls_error"}
WEBSITE_VERSION = re.compile(r"version=(v\d+)")
PROXY_V2_SIGNATURE = b"\r\n\r\n\x00\r\nQUIT\n"
PROXY_HOLD_SECONDS = 3
PROXY_NC_TIMEOUT = 5
PROXY_EVIDENCE_BYTES = 200


class ProbeError(RuntimeError):
    """The probe pod itself could not run the probe."""


@dataclass(frozen=True)
class Echo:
    """What the echo backend (traefik/whoami /api) reported."""

    name: str
    headers: dict[str, list[str]]


def curl_base(h: Harness) -> list[str]:
    """curl with the pinned connect and total timeouts."""
    return [
        "curl",
        "-sS",
        "--connect-timeout",
        str(pin_int(h.pins, "probe.connect_timeout_seconds")),
        "--max-time",
        str(pin_int(h.pins, "probe.max_time_seconds")),
    ]


def exec_probe(
    h: Harness, namespace: str, argv: Sequence[str], timeout: float = 60.0
) -> Completed:
    """Run argv in the probe pod of a namespace (never raises on exit codes)."""
    return h.kubectl(
        "-n", namespace, "exec", PROBE_POD, "--", *argv, timeout=timeout, check=False
    )


def failure_outcome(completed: Completed) -> Outcome:
    """Map a curl exit code to an outcome kind."""
    kind = CURL_EXIT_KINDS.get(completed.returncode, "error")
    return Outcome(kind, detail=f"exit {completed.returncode}")


def http_outcome(completed: Completed) -> Outcome:
    """Parse ``body + STATUS_MARK + code`` curl output."""
    if not completed.ok:
        return failure_outcome(completed)
    body, mark, code = completed.stdout.rpartition(STATUS_MARK)
    if not mark or not code.strip().isdigit():
        return Outcome("error", detail="no HTTP status in output")
    return Outcome("ok", int(code.strip()), body.rstrip("\n"))


def http_probe(
    h: Harness,
    namespace: str,
    url: str,
    *,
    host: str | None = None,
    headers: Sequence[tuple[str, str]] = (),
    head: bool = False,
) -> Outcome:
    """One HTTP request from the actor namespace."""
    argv = [*curl_base(h), "-o", "-", "-w", f"\n{STATUS_MARK}%{{http_code}}"]
    if head:
        argv.append("-I")
    if host is not None:
        argv += ["-H", f"Host: {host}"]
    for name, value in headers:
        argv += ["-H", f"{name}: {value}"]
    argv.append(url)
    return http_outcome(exec_probe(h, namespace, argv))


def parse_echo(body: str) -> Echo | None:
    """Parse the whoami /api JSON; header names are lower-cased."""
    try:
        data: Any = json.loads(body)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    headers: dict[str, list[str]] = {}
    for name, values in (data.get("headers") or {}).items():
        items = values if isinstance(values, list) else [values]
        headers.setdefault(str(name).lower(), []).extend(str(item) for item in items)
    return Echo(str(data.get("name", "")), headers)


def echo_probe(
    h: Harness,
    namespace: str,
    url: str,
    host: str,
    headers: Sequence[tuple[str, str]] = (),
) -> Echo | None:
    """GET the echo backend through the edge; None unless HTTP 200 JSON."""
    outcome = http_probe(h, namespace, url, host=host, headers=headers)
    return parse_echo(outcome.body) if outcome.http_ok else None


def echo_version(chunk: str) -> str | None:
    """Version of one echo response (whoami name)."""
    echo = parse_echo(chunk)
    return echo.name if echo is not None and echo.name else None


def website_version(chunk: str) -> str | None:
    """Version marker of one website response."""
    match = WEBSITE_VERSION.search(chunk)
    return match.group(1) if match else None


def loop_script(h: Harness, url: str, host: str, requests: int) -> str:
    """Shell loop for the probe pod: one new curl connection per request.

    Each iteration's curl exit status comes from the shell's ``$?``, not
    curl's own write-out variable, so a connection failure can never be
    folded into the body text the way the literal ``error`` marker was.
    """
    max_time = pin_int(h.pins, "probe.max_time_seconds")
    curl = (
        f'curl -sS --max-time {max_time} -H "Host: {host}" '
        f"-w '\\n{STATUS_MARK} %{{http_code}}' \"{url}\""
    )
    return (
        f'i=0; while [ "$i" -lt {requests} ]; do i=$((i+1)); '
        f"{curl}; rc=$?; "
        f"printf ' %s\\n{SEPARATOR}\\n' \"$rc\"; done"
    )


def parse_loop_chunk(chunk: str) -> str | None:
    """Body of one curl-loop iteration, or ``None`` unless it was HTTP 200.

    The frame is ``<body>\\n@@status@@ <http code> <curl exit>``. The body is
    classified only for curl exit 0 and HTTP 200; a frame without a parsable
    status line counts as an error.
    """
    body, mark, status = chunk.rpartition(f"\n{STATUS_MARK} ")
    if not mark:
        return None
    parts = status.split()
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        return None
    http_code, curl_exit = int(parts[0]), int(parts[1])
    return body if curl_exit == 0 and http_code == 200 else None


def sample_versions(
    h: Harness,
    namespace: str,
    url: str,
    host: str,
    requests: int,
    classify: Callable[[str], str | None],
) -> tuple[dict[str, int], int]:
    """Send ``requests`` requests and count responses per version."""
    timeout = requests * pin_int(h.pins, "probe.max_time_seconds") + 60
    completed = exec_probe(
        h, namespace, ["sh", "-c", loop_script(h, url, host, requests)], timeout=timeout
    )
    if not completed.ok:
        raise ProbeError(f"request loop failed: exit {completed.returncode}")
    chunks = completed.stdout.split(SEPARATOR)[:-1]
    counts: Counter[str] = Counter()
    errors = max(0, requests - len(chunks))
    for chunk in chunks[:requests]:
        body = parse_loop_chunk(chunk)
        version = classify(body) if body is not None else None
        if version is None:
            errors += 1
        else:
            counts[version] += 1
    return dict(counts), errors


def certificate_probe(
    h: Harness, namespace: str, host: str, port: int, address: str
) -> tuple[Outcome, x509.Certificate | None]:
    """TLS handshake with SNI ``host``; returns the served certificate."""
    argv = [
        *curl_base(h),
        "-k",
        "-o",
        "/dev/null",
        "-w",
        "%{certs}",
        "--resolve",
        f"{host}:{port}:{address}",
        f"https://{host}:{port}/",
    ]
    completed = exec_probe(h, namespace, argv)
    if not completed.ok:
        return failure_outcome(completed), None
    return Outcome("ok", body=completed.stdout), first_certificate(completed.stdout)


def proxy_v2_header(
    source: str, destination: str, source_port: int, port: int
) -> bytes:
    """Binary PROXY protocol v2 header (PROXY command, TCP over IPv4)."""
    addresses = (
        ipaddress.IPv4Address(source).packed
        + ipaddress.IPv4Address(destination).packed
        + struct.pack("!HH", source_port, port)
    )
    return (
        PROXY_V2_SIGNATURE
        + bytes([0x21, 0x11])
        + struct.pack("!H", len(addresses))
        + addresses
    )


def octal_escape(data: bytes) -> str:
    """printf-safe octal escapes for every byte."""
    return "".join(f"\\{byte:03o}" for byte in data)


def parse_raw_http(text: str) -> Outcome:
    """Parse a raw HTTP/1.1 response read by nc."""
    match = re.match(r"HTTP/1\.[01] (\d{3})", text)
    if match is None:
        return Outcome("error", detail="no HTTP response")
    start, end = text.find("{"), text.rfind("}")
    body = text[start : end + 1] if 0 <= start < end else ""
    return Outcome("ok", int(match.group(1)), body)


def proxy_probe(
    h: Harness, namespace: str, address: str, host: str, source: str
) -> tuple[Outcome, str]:
    """Send a PROXY v2 header claiming ``source`` followed by GET /api.

    stdin stays open for a few seconds so busybox ``nc`` does not close the
    connection before the response arrives. Returns the parsed outcome and
    the first bytes of the raw response for the evidence.
    """
    request = f"GET /api HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n"
    payload = proxy_v2_header(source, address, 40000, 80) + request.encode("ascii")
    script = (
        f"(printf '{octal_escape(payload)}'; sleep {PROXY_HOLD_SECONDS}) "
        f"| nc -w {PROXY_NC_TIMEOUT} {address} 80"
    )
    completed = exec_probe(h, namespace, ["sh", "-c", script])
    head = completed.stdout[:PROXY_EVIDENCE_BYTES]
    if completed.stdout.startswith("HTTP/1.") or completed.ok:
        return parse_raw_http(completed.stdout), head
    return failure_outcome(completed), head
