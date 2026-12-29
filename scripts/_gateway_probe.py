"""What the API gateway answers to a visitor without a login (issue 356, S16.11).

Read-only: four paths, only ``GET``, no body and no password. Each answer must carry
the header that the gateway adds to all of its answers, and come through Cloudflare. So
an error page of Cloudflare or the edge does not count. The header is no proof: whoever
controls the host can copy it.

**What this cannot prove.** The address that the gateway believes is in no answer. A
forged address must change nothing here, but only the access log shows that it was
ignored: ``scripts/api_address_probe.py`` compares it (docs/edge.md, "Prove the client
address of the gateway").
"""

from __future__ import annotations

import re
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from http.client import HTTPException

from _release_http import Opener
from _site_probe import UNCACHED

TIMEOUT = 15
MARKER = "X-IAM-Policy-Version"
# The token of a person for Cloudflare Access.
TOKEN = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
# Routes of user-service. The gateway admits a visitor to the first two only.
HEALTH, VERSION, PRIVATE = "/api/health", "/version.json", "/api/users"
UNKNOWN = "/verify/no-such-route"
# Hosts whose gateway has no routes yet. Every path must answer 404 there, so a route
# that comes too early is found as well. Take a host out when user-service may register
# its routes (docs/backend-launch.md, "The name before the routes").
WITHOUT_ROUTES = frozenset({"api.vilnacrm.com"})
# A documentation address (RFC 5737), which no visitor has.
FORGED = "198.51.100.66"
FORGED_PROXY = {
    "Forwarded": f"for={FORGED}",
    "True-Client-IP": FORGED,
    "X-Forwarded-For": FORGED,
    "X-Real-IP": FORGED,
}


@dataclass(frozen=True)
class Check:
    """One request and the status that it must get from the gateway."""

    name: str
    path: str
    status: int
    headers: Mapping[str, str] = field(default_factory=dict)
    # Cloudflare may refuse the request itself, before the tunnel.
    refusable: bool = False


CHECKS: Sequence[Check] = (
    Check("gateway", UNKNOWN, 404),
    Check("health without a login", HEALTH, 204),
    Check("version without a login", VERSION, 200),
    Check("no login, no data", PRIVATE, 401),
    Check("forged proxy headers", PRIVATE, 401, FORGED_PROXY),
    Check("forged CF-Connecting-IP", PRIVATE, 401, {"CF-Connecting-IP": FORGED}, True),
)


def expected(host: str, status: int) -> int:
    """Return the status that is right for this host: 404 while it has no routes."""
    return 404 if host in WITHOUT_ROUTES else status


def _wrong(check: Check, status: int, headers: Mapping[str, str]) -> str | None:
    """Return why this is not the expected answer of the gateway, or None."""
    own, cloudflare = headers.get(MARKER), headers.get("CF-Ray")
    if check.refusable and status == 403 and cloudflare and not own:
        return None
    if status != check.status:
        return f"status {status}, expected {check.status}"
    if not own:
        return f"status {status}, but not from the gateway"
    if not cloudflare:
        return "the answer did not come through Cloudflare"
    if headers.get("Age") or headers.get("CF-Cache-Status") not in UNCACHED:
        return "the answer may come from a cache"
    return None


def _ask(
    opener: Opener, host: str, check: Check, login: str
) -> tuple[str | None, bool]:
    """Return what is wrong with one answer, and whether there was one."""
    headers = {
        "User-Agent": "vilna-site-probe",
        "Accept": "application/json",
        "Cache-Control": "no-cache",
        **check.headers,
    }
    if login:
        headers["cf-access-token"] = login
    call = urllib.request.Request(f"https://{host}{check.path}", headers=headers)
    check = replace(check, status=expected(host, check.status))
    try:
        with opener(call, timeout=TIMEOUT) as got:
            return _wrong(check, got.status, got.headers), True
    except urllib.error.HTTPError as error:
        with error:
            return _wrong(check, error.code, error.headers), True
    except (OSError, HTTPException, ValueError) as error:
        # Only the type: the text of an error could repeat a header, and so the login.
        return type(error).__name__, False


def results(opener: Opener, host: str, login: str = "") -> list[tuple[str, str | None]]:
    """Return every check with what is wrong, or None; stop when no answer comes.

    ``login`` is the short-lived token of a person for Cloudflare Access.
    """
    found = []
    for check in CHECKS:
        text, answered = _ask(opener, host, check, login)
        found.append((check.name, text))
        if not answered:
            # A time limit for every check would hold up the other hosts.
            break
    return found


def problem(opener: Opener, host: str) -> str | None:
    """Return all that is wrong with the gateway behind ``host``, or None."""
    wrong = [f"{name}: {text}" for name, text in results(opener, host) if text]
    return "; ".join(wrong) or None
