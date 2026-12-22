"""What a cluster runs, seen from outside, and for how long (S8.4, issue 460).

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
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from http.client import HTTPException
from typing import Any

from _release_http import Opener
from release_record import SHA_RE

VERSION_PATH = "/version.json"
# Per service and environment. One Rollout serves all hosts of an environment.
SITES: Mapping[str, Mapping[str, tuple[str, ...]]] = {
    "website": {
        "test": ("vilnacrmtest.com", "www.vilnacrmtest.com"),
        "prod": ("vilnacrm.com", "www.vilnacrm.com"),
    }
}
# A canary that gets half of the traffic hides from 20 answers once in a million times.
SAMPLES_PER_HOST = 10
UNCACHED = {"DYNAMIC", "BYPASS"}
TIMEOUT = 15
MAX_BODY = 4096
# The workflow runs every 15 minutes, but GitHub delays and drops scheduled runs.
MAX_GAP = 60 * 60
KEEP = 20
SCHEMA = 1


class StateError(Exception):
    """The site gave no clear answer; the message says what was wrong."""


def _sample(opener: Opener, host: str) -> str:
    """Return the commit that one fresh answer of ``host`` names."""
    url = f"https://{host}{VERSION_PATH}?probe={secrets.token_hex(8)}"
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
    return _commit(host, body)


def _commit(host: str, body: bytes) -> str:
    try:
        commit = json.loads(body)["commit"]
    except (ValueError, KeyError, TypeError):
        commit = None
    if not isinstance(commit, str) or not SHA_RE.fullmatch(commit):
        raise StateError(f"{host}: the answer names no commit")
    return commit


def observe(opener: Opener, hosts: Sequence[str]) -> str:
    """Return the commit that every host serves; raise when there is not exactly one."""
    seen = {_sample(opener, host) for _ in range(SAMPLES_PER_HOST) for host in hosts}
    if len(seen) != 1:
        raise StateError(f"several commits answer: {sorted(seen)}")
    return seen.pop()


@dataclass(frozen=True)
class Stretch:
    """A time in which every observation found one commit; times are Unix seconds."""

    commit: str
    since: int
    seen: int
    open: bool = True


def advance(
    stretches: Sequence[Stretch], commit: str | None, now: int
) -> list[Stretch]:
    """Add one observation; ``None`` means not healthy and ends the last stretch."""
    done = list(stretches)
    if done:
        last = done.pop()
        if last.open and last.commit == commit and 0 <= now - last.seen <= MAX_GAP:
            return [*done, replace(last, seen=now)]
        done.append(replace(last, open=False))
    if commit:
        done.append(Stretch(commit, now, now))
    return done[-KEEP:]


def soaked(stretches: Sequence[Stretch], commit: str, seconds: int) -> str:
    """Return why ``commit`` has not soaked long enough yet, or ``""``.

    An earlier stretch must show another commit. Without one there was no stable version
    to compare with, and Argo Rollouts skips the canary and its analysis.
    """
    commits = [item.commit for item in stretches]
    if commit not in commits:
        return "never seen healthy"
    first_other = next((i for i, item in enumerate(commits) if item != commit), None)
    after = stretches[first_other:] if first_other is not None else []
    lengths = [item.seen - item.since for item in after if item.commit == commit]
    if not lengths:
        return "no other commit was seen before it, so its canary compared nothing"
    if max(lengths) < seconds:
        return f"healthy for {max(lengths) // 60} of {seconds // 60} minutes"
    return ""


def dump(service: str, stretches: Sequence[Stretch]) -> str:
    """Return the state file of a service."""
    items = [asdict(item) for item in stretches]
    return json.dumps({"schema": SCHEMA, "service": service, "stretches": items})


def load(text: str, service: str, now: int) -> list[Stretch]:
    """Read a state file; raise ``StateError`` when any part of it is not plausible."""
    try:
        document = json.loads(text)
        if (document["schema"], document["service"]) != (SCHEMA, service):
            raise ValueError
        stretches = [Stretch(**item) for item in document["stretches"]]
    except (ValueError, KeyError, TypeError):
        raise StateError("the stored state is malformed") from None
    previous = 0
    for item in stretches:
        if not _typed(item) or not previous <= item.since <= item.seen <= now:
            raise StateError("the stored state is not plausible")
        previous = item.seen
    return stretches


def _typed(item: Stretch) -> bool:
    pairs: list[tuple[Any, type]] = [
        (item.commit, str),
        (item.since, int),
        (item.seen, int),
        (item.open, bool),
    ]
    right = all(type(value) is kind for value, kind in pairs)
    return right and SHA_RE.fullmatch(item.commit) is not None
