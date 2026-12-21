"""Read-only external probe of the Cloudflare edge TLS posture (issue 691).

For one hostname it checks, with no credentials and no Cloudflare API call:

* ``http://<host>/x`` answers 301 or 308 with ``Location: https://<host>/x``
  and an empty or tiny body;
* a TLS 1.1 handshake fails (not ok, marked skipped, when the local OpenSSL
  cannot offer TLS 1.1: the check fails closed);
* a TLS 1.2 handshake succeeds and ALPN negotiates ``h2``;
* with ``--waf`` (apex and ``www`` only), one harmless Log4Shell-shaped query
  string (CVE-2021-44228, covered by the Cloudflare Free Managed Ruleset) is
  answered 403 by Cloudflare. The lookup target is ``probe.invalid``, which can
  never resolve, so nothing is executed anywhere.

The presence of ``Strict-Transport-Security`` on the HTTPS response is reported
as information only and never fails the probe. Network calls are injectable.
Exit code 0 only when every non-skipped check passes.
"""

from __future__ import annotations

import argparse
import http.client
import json
import socket
import ssl
import sys
from collections.abc import Callable, Sequence
from typing import Any

# AC1 says "no content": no page is served. Cloudflare's own 301 carries a
# short HTML stub, so a body up to this size is accepted as "no content".
MAX_BODY_BYTES = 512
REDIRECT_STATUSES = (301, 308)
TIMEOUT_SECONDS = 10
# ${jndi:ldap://probe.invalid/a}, URL-encoded; ``.invalid`` never resolves.
WAF_PROBE_PATH = "/?q=%24%7Bjndi%3Aldap%3A%2F%2Fprobe.invalid%2Fa%7D"
WAF_BLOCK_STATUS = 403
SKIPPED_NO_TLS11 = "skipped: client cannot offer TLS 1.1"
# OpenSSL reason when the local library refuses to offer the pinned version.
LOCAL_NO_PROTOCOL = "NO_PROTOCOLS_AVAILABLE"

HttpGet = Callable[[str, str, bool], tuple[int, dict[str, str], bytes]]
Handshake = Callable[[str, str], str | None]


def http_get(host: str, path: str, secure: bool) -> tuple[int, dict[str, str], bytes]:
    """Return status, lower-cased headers and a body prefix; no redirect follow."""
    factory = http.client.HTTPSConnection if secure else http.client.HTTPConnection
    connection = factory(host, timeout=TIMEOUT_SECONDS)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        headers = {key.lower(): value for key, value in response.getheaders()}
        return response.status, headers, response.read(MAX_BODY_BYTES + 1)
    finally:
        connection.close()


def _context(version: ssl.TLSVersion) -> ssl.SSLContext:
    """Return a client context pinned to exactly one TLS version.

    Below TLS 1.2 the context only asks whether the server accepts the
    protocol: certificate checks are off (no request is sent) and the OpenSSL
    security level is lowered so a modern client can still offer TLS 1.1. A
    certificate error therefore never counts as a refused handshake.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if version < ssl.TLSVersion.TLSv1_2:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        context.set_ciphers("DEFAULT:@SECLEVEL=0")
    context.minimum_version = version
    context.maximum_version = version
    context.set_alpn_protocols(["h2", "http/1.1"])
    return context


def handshake(host: str, version_name: str) -> str | None:
    """Return the negotiated ALPN protocol (or "") on success, None on refusal.

    Only a TLS-level failure (an ``ssl.SSLError`` from the server) counts as a
    refusal. A network error (DNS, timeout, reset) is raised as ``OSError`` so
    it can never pass as "TLS 1.1 refused". Raises ``ValueError`` when the
    local OpenSSL cannot offer the version.
    """
    version = ssl.TLSVersion[version_name]
    try:
        context = _context(version)
    except (ssl.SSLError, ValueError) as error:
        raise ValueError(SKIPPED_NO_TLS11) from error
    try:
        with socket.create_connection((host, 443), timeout=TIMEOUT_SECONDS) as raw:
            with context.wrap_socket(raw, server_hostname=host) as tls:
                return tls.selected_alpn_protocol() or ""
    except ssl.SSLError as error:
        if getattr(error, "reason", None) == LOCAL_NO_PROTOCOL:
            raise ValueError(SKIPPED_NO_TLS11) from error
        return None


def check_redirect(host: str, getter: HttpGet) -> dict[str, Any]:
    """Check the plain-HTTP permanent redirect to the same path over HTTPS."""
    status, headers, body = getter(host, "/x", False)
    expected = f"https://{host}/x"
    ok = (
        status in REDIRECT_STATUSES
        and headers.get("location") == expected
        and len(body) <= MAX_BODY_BYTES
    )
    return {
        "name": "http-redirect",
        "ok": ok,
        "status": status,
        "location": headers.get("location"),
        "bodyBytes": len(body),
    }


def check_tls11_refused(host: str, shaker: Handshake) -> dict[str, Any]:
    """Check that a TLS 1.1 handshake fails.

    Fails closed: when this client cannot offer TLS 1.1 the check is not ok,
    because AC2 was never tested; run the probe from a client that can.
    """
    try:
        result = shaker(host, "TLSv1_1")
    except ValueError:
        return {"name": "tls11-refused", "ok": False, "skipped": SKIPPED_NO_TLS11}
    return {"name": "tls11-refused", "ok": result is None}


def check_tls12_h2(host: str, shaker: Handshake) -> dict[str, Any]:
    """Check that TLS 1.2 succeeds and ALPN negotiates h2."""
    try:
        alpn = shaker(host, "TLSv1_2")
    except ValueError:
        return {"name": "tls12-h2", "ok": False, "alpn": None}
    return {"name": "tls12-h2", "ok": alpn == "h2", "alpn": alpn}


def hsts_info(host: str, getter: HttpGet) -> dict[str, Any]:
    """Report Strict-Transport-Security on the HTTPS response (info only)."""
    try:
        _, headers, _ = getter(host, "/", True)
    except (OSError, http.client.HTTPException):
        return {"name": "hsts", "ok": True, "info": "unreachable"}
    value = headers.get("strict-transport-security")
    return {"name": "hsts", "ok": True, "info": value is not None, "value": value}


def check_waf_blocks(host: str, getter: HttpGet) -> dict[str, Any]:
    """Check that the managed WAF blocks one known attack probe over HTTPS."""
    status, headers, _ = getter(host, WAF_PROBE_PATH, True)
    by_cloudflare = headers.get("server") == "cloudflare" and "cf-ray" in headers
    return {
        "name": "waf-blocks",
        "ok": status == WAF_BLOCK_STATUS and by_cloudflare,
        "status": status,
        "byCloudflare": by_cloudflare,
    }


def run_probe(
    host: str, getter: HttpGet, shaker: Handshake, waf: bool = False
) -> dict[str, Any]:
    """Run every check for one host and return the JSON-ready result."""
    checks = [
        check_redirect(host, getter),
        check_tls11_refused(host, shaker),
        check_tls12_h2(host, shaker),
        hsts_info(host, getter),
    ]
    if waf:
        checks.append(check_waf_blocks(host, getter))
    return {"host": host, "ok": all(c["ok"] for c in checks), "checks": checks}


def main(
    argv: Sequence[str] | None = None,
    getter: HttpGet = http_get,
    shaker: Handshake = handshake,
) -> int:
    """Probe one hostname, print JSON and return 0 only when it passes."""
    parser = argparse.ArgumentParser(description="Read-only edge TLS probe.")
    parser.add_argument("--host", required=True, help="Hostname to probe.")
    parser.add_argument(
        "--waf",
        action="store_true",
        help="Also send one harmless attack probe (apex and www only).",
    )
    args = parser.parse_args(argv)
    try:
        result = run_probe(args.host, getter, shaker, args.waf)
    except (OSError, http.client.HTTPException) as error:
        result = {"host": args.host, "ok": False, "error": type(error).__name__}
    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
