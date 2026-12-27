"""What a service without a public page runs, by its report (S14.13)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from test_site_probe import FRESH, Answer, Site

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _release_report as rt  # noqa: E402
import _site_probe as probe  # noqa: E402
import release_record as rr  # noqa: E402

NOW = 1_000_000
OLD, NEW, AGAIN = ("1" * 40, "2" * 40, "3" * 40)
D_OLD, D_NEW, D_OTHER = ("sha256:" + letter * 64 for letter in "abc")
SERVICE = "user-service"


def record(sha: str, image: str) -> rr.ReleaseRecord:
    return rr.ReleaseRecord(SERVICE, sha, image, "1.2.3", "sha256:" + "d" * 64)


RECORDS = [record(NEW, D_NEW), record(OLD, D_OLD)]


def answer(**changes: Any) -> Answer:
    body = {
        "schema": 1,
        "service": SERVICE,
        "environment": "prod",
        "written": NOW,
        "digests": [D_NEW],
        "healthy": True,
        **changes,
    }
    headers = {name.replace("-", "_"): value for name, value in FRESH.items()}
    return Answer(body, **headers)


def ask(site: Any, records: Any = RECORDS, env: str = "prod") -> set[str]:
    return rt.running(site, SERVICE, env, records, lambda: NOW + 0.5)


def test_the_digest_is_the_commit_of_its_release_record() -> None:
    site = Site(answer())
    assert ask(site) == {NEW}
    (url,) = site.urls
    address = "https://vilnacrm.com/platform/release/user-service.json?probe="
    assert url.startswith(address)
    site = Site(answer(environment="test"))
    assert ask(site, env="test") == {NEW}
    assert site.urls[0].startswith("https://vilnacrmtest.com/platform/release/")


def test_two_versions_are_a_canary_whatever_its_health() -> None:
    for healthy in (True, False):
        site = Site(answer(digests=[D_NEW, D_OLD], healthy=healthy))
        assert ask(site) == {NEW, OLD}


def test_a_digest_that_nobody_released_is_no_commit() -> None:
    assert ask(Site(answer(digests=[D_OTHER]))) == {D_OTHER}


def test_an_image_released_twice_is_its_newest_commit() -> None:
    # The records are the newest first.
    assert ask(Site(answer()), [record(AGAIN, D_NEW), *RECORDS]) == {AGAIN}


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"schema": 2}, "about something else"),
        ({"service": "crm"}, "about something else"),
        ({"environment": "test"}, "about something else"),
        ({"healthy": 1}, "malformed"),
        ({"healthy": False}, "has not ended well"),
        ({"healthy": False, "digests": [D_NEW, D_NEW]}, "has not ended well"),
        ({"written": True}, "malformed"),
        ({"written": f"{NOW}"}, "malformed"),
        ({"written": NOW - rt.MAX_AGE - 1}, "out of date"),
        ({"written": NOW + rt.MAX_AHEAD + 1}, "out of date"),
        ({"digests": []}, "malformed"),
        ({"digests": D_NEW}, "malformed"),
        ({"digests": [None]}, "malformed"),
        ({"digests": [D_NEW[:-1]]}, "malformed"),
        ({"digests": [D_NEW] * (rt.MAX_DIGESTS + 1)}, "malformed"),
    ],
)
def test_an_unclear_report_is_not_healthy(changes: Any, reason: str) -> None:
    with pytest.raises(probe.StateError, match=reason):
        ask(Site(answer(**changes)))


@pytest.mark.parametrize("body", [b"<html>", [], {}, {"schema": 1}])
def test_an_answer_that_is_no_report_is_not_healthy(body: Any) -> None:
    headers = {name.replace("-", "_"): value for name, value in FRESH.items()}
    with pytest.raises(probe.StateError, match="malformed"):
        ask(Site(Answer(body, **headers)))


def test_a_cached_or_missing_report_is_not_healthy() -> None:
    cached = answer()
    del cached.headers["CF-Cache-Status"]
    cached.headers["CF-Cache-Status"] = "HIT"
    for item, reason in ((cached, "cache"), (Answer({}, 404), "unexpected status")):
        with pytest.raises(probe.StateError, match=reason):
            ask(Site(item))


def test_the_services_with_and_without_a_page_are_different_ones() -> None:
    assert rt.SERVICES == ("website", "crm", "user-service")
    assert not set(rt.REPORTED) & set(probe.SITES)
    # The report is on the host of the website of the same environment.
    for env, host in rt.HOSTS.items():
        assert host in probe.SITES["website"][env]
