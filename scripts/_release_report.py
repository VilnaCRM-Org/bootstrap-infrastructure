"""What a service without a public page runs, by its image digest (S14.13).

The add-on ``release-report`` answers for such a service on the public host of the
website: the image digests of its running pods, and whether Argo CD has finished the
whole deployment of the wanted one, its smoke test after the sync included
(docs/release-report.md). The digest is looked up in the release records of the service.

The rules are those of ``_site_probe.py``: only a fresh answer of the origin counts, and
everything unclear is not healthy. Standard library only.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from _release_http import Opener
from _site_probe import SITES, StateError, fetch
from release_record import DIGEST_RE, ReleaseRecord

SCHEMA = 1
REPORT_PATH = "/platform/release/{service}.json"
# The host of the website of each environment serves the report.
HOSTS: Mapping[str, str] = {"test": "vilnacrmtest.com", "prod": "vilnacrm.com"}
# Services whose version no public page names.
REPORTED = ("user-service", "api-gateway-service")
SERVICES = (*SITES, *REPORTED)
# The reporter writes every 30 seconds. An older report means that it has stopped.
MAX_AGE = 180
# The clocks of a runner and of a node differ by less.
MAX_AHEAD = 60
# Old and new version of a canary, and one more.
MAX_DIGESTS = 10
# The committed values that let the report answer, as patterns (docs/release-report.md).
ROUTE: Mapping[str, tuple[str, ...]] = {
    "release-report": (r"^enabled: true *$",),
    "edge": (
        r"^ {4}apex: \{.*namespaces: \[(?:[^]]* )?release-report[],]",
        r"^ {4}kubernetesGateway:\n {6}namespaces: \[(?:[^]]* )?release-report[],]",
    ),
}


def check_route(root: Path, service: str, env: str) -> None:
    """Raise unless the reviewed values of ``env`` give the path to the report.

    Without its route the website answers the same path, and may say anything. Each
    service has a route of its own, so the values must name it too.
    """
    named = rf"^services: \[(?:[^]]* )?{re.escape(service)}[],]"
    routes = {**ROUTE, "release-report": (*ROUTE["release-report"], named)}
    for addon, patterns in routes.items():
        path = root / f"platform/addons/{addon}/values-{env}.yaml"
        text = path.read_text(encoding="utf-8")
        if not all(re.search(item, text, re.MULTILINE) for item in patterns):
            raise StateError(
                f"the release report of {service} is off in {env}"
                f" ({path.name}, {addon})"
            )


def _are_digests(found: object) -> bool:
    """Return whether ``found`` is a list of one or more image digests."""
    if not isinstance(found, list) or not 0 < len(found) <= MAX_DIGESTS:
        return False
    return all(isinstance(item, str) and DIGEST_RE.fullmatch(item) for item in found)


def _report(opener: Opener, service: str, env: str) -> tuple[list[str], bool, int]:
    """Return the digests, the health and the time of a well-formed report."""
    host = HOSTS[env]
    body = fetch(opener, host, REPORT_PATH.format(service=service))
    try:
        found = json.loads(body)
        named = (found["schema"], found["service"], found["environment"])
        digests, healthy, written = (
            found[key] for key in ("digests", "healthy", "written")
        )
    except (ValueError, KeyError, TypeError):
        raise StateError(f"{host}: the report is malformed") from None
    if named != (SCHEMA, service, env) or type(found["schema"]) is not int:
        raise StateError(f"{host}: the report is about something else")
    # Not isinstance: a bool is an int too.
    if (type(healthy), type(written)) != (bool, int) or not _are_digests(digests):
        raise StateError(f"{host}: the report is malformed")
    return digests, healthy, written


def running(
    opener: Opener,
    service: str,
    env: str,
    records: Sequence[ReleaseRecord],
    now: Callable[[], float] = time.time,
) -> set[str]:
    """Return every commit that runs; raise when that is not clear.

    One version alone counts only when its deployment has ended well. Several are a
    canary, which is never finished. A digest without a record stays as it is, so it is
    no commit of anybody.
    """
    digests, healthy, written = _report(opener, service, env)
    if not -MAX_AHEAD <= now() - written <= MAX_AGE:
        raise StateError(f"{service} in {env}: the report is out of date")
    commits: dict[str, str] = {}
    for item in records:
        if commits.setdefault(item.image_digest, item.source_sha) != item.source_sha:
            raise StateError(f"{service}: two commits are released with one image")
    seen = {commits.get(digest, digest) for digest in digests}
    if len(seen) == 1 and not healthy:
        raise StateError(f"{service} in {env}: the deployment has not ended well")
    return seen
