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
import time
from collections.abc import Callable, Mapping, Sequence

from _release_http import Opener
from _site_probe import SITES, StateError, fetch
from release_record import DIGEST_RE, ReleaseRecord

SCHEMA = 1
REPORT_PATH = "/platform/release/{service}.json"
# The host of the website of each environment serves the report.
HOSTS: Mapping[str, str] = {"test": "vilnacrmtest.com", "prod": "vilnacrm.com"}
# Services whose version no public page names.
REPORTED = ("user-service",)
SERVICES = (*SITES, *REPORTED)
# The reporter writes every 30 seconds. An older report means that it has stopped.
MAX_AGE = 180
# The clocks of a runner and of a node differ by less.
MAX_AHEAD = 60
# Old and new version of a canary, and one more.
MAX_DIGESTS = 10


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
    if named != (SCHEMA, service, env):
        raise StateError(f"{host}: the report is about something else")
    if (
        type(healthy) is not bool
        or type(written) is not int
        or not isinstance(digests, list)
        or not 0 < len(digests) <= MAX_DIGESTS
        or not all(isinstance(d, str) and DIGEST_RE.fullmatch(d) for d in digests)
    ):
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
    if len(set(digests)) == 1 and not healthy:
        raise StateError(f"{service} in {env}: the deployment has not ended well")
    commits = {item.image_digest: item.source_sha for item in reversed(records)}
    return {commits.get(digest, digest) for digest in digests}
