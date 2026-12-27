"""What a site runs, seen from outside (S8.4, issue 460).

The website answers ``/version.json`` with the commit it was built from. While a canary
runs, old and new commit answer in turn; after an abort only the old one does. So when
every answer names one commit, the rollout of that commit has ended. No cluster needs a
key or a page about itself for this.

An answer counts only when it comes from the origin: over TLS, from the host that was
asked, never from a cache. Everything unclear counts as not healthy.
"""

from __future__ import annotations

import json
import secrets
import urllib.request
from collections.abc import Collection, Mapping, Sequence
from http.client import HTTPException

from _release_http import Opener
from release_record import SHA_RE

VERSION_PATH = "/version.json"
# Per service and environment. One Rollout serves all hosts of an environment.
SITES: Mapping[str, Mapping[str, tuple[str, ...]]] = {
    "website": {
        "test": ("vilnacrmtest.com", "www.vilnacrmtest.com"),
        "prod": ("vilnacrm.com", "www.vilnacrm.com"),
    },
    "crm": {
        "test": ("app.vilnacrmtest.com",),
        "prod": ("app.vilnacrm.com",),
    },
}
# A canary that gets half of the traffic hides from 20 answers once in a million times.
SAMPLES_PER_HOST = 10
UNCACHED = {"DYNAMIC", "BYPASS"}
TIMEOUT = 15
MAX_BODY = 4096


class StateError(Exception):
    """The site gave no clear answer; the message says what was wrong."""


def fetch(opener: Opener, host: str, path: str) -> bytes:
    """Return one fresh answer of ``host`` that surely comes from the origin."""
    url = f"https://{host}{path}?probe={secrets.token_hex(8)}"
    headers = {"Cache-Control": "no-cache", "User-Agent": "release-automation"}
    call = urllib.request.Request(url, headers=headers)
    try:
        with opener(call, timeout=TIMEOUT) as got:
            status, answer, body = got.status, got.headers, got.read(MAX_BODY + 1)
    except (OSError, HTTPException) as error:
        # An HTTP error status and a refused redirect are an OSError too.
        raise StateError(f"{host}: {type(error).__name__}") from None
    if status != 200 or len(body) > MAX_BODY:
        raise StateError(f"{host}: unexpected status or size")
    control = (answer.get("Cache-Control") or "").lower().split(",")
    if "no-store" not in [item.strip() for item in control]:
        raise StateError(f"{host}: the answer lacks Cache-Control: no-store")
    if answer.get("CF-Cache-Status") not in UNCACHED or answer.get("Age"):
        raise StateError(f"{host}: the answer may come from a cache")
    return body


def _sample(opener: Opener, host: str) -> str:
    """Return the commit that one fresh answer of ``host`` names."""
    return _commit(host, fetch(opener, host, VERSION_PATH))


def _commit(host: str, body: bytes) -> str:
    try:
        commit = json.loads(body)["commit"]
    except (ValueError, KeyError, TypeError):
        commit = None
    if not isinstance(commit, str) or not SHA_RE.fullmatch(commit):
        raise StateError(f"{host}: the answer names no commit")
    return commit


def answers(opener: Opener, hosts: Sequence[str]) -> set[str]:
    """Return every commit that the hosts name; raise when one answer is not clear."""
    return {_sample(opener, host) for _ in range(SAMPLES_PER_HOST) for host in hosts}


def observe(opener: Opener, hosts: Sequence[str]) -> str:
    """Return the commit that every host serves; raise when there is not exactly one."""
    return only(answers(opener, hosts))


def only(seen: Collection[str]) -> str:
    """Return the one commit of an observation; several are a canary."""
    if len(seen) != 1:
        raise StateError(f"several commits answer: {sorted(seen)}")
    return next(iter(seen))
