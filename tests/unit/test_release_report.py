"""What a service without a public page runs, by its report (S14.13)."""

from __future__ import annotations

import re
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


@pytest.mark.parametrize("env", ["test", "prod"])
def test_the_report_counts_only_while_its_route_is_on(tmp_path: Path, env: str) -> None:
    def write(addon: str, text: str) -> None:
        path = tmp_path / f"platform/addons/{addon}/values-{env}.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    now = {
        name: (ROOT / f"platform/addons/{name}/values-{env}.yaml").read_text()
        for name in rt.ROUTE
    }
    # Start without the route, whether this environment has it or not.
    now["edge"] = now["edge"].replace(" release-report,", "")
    on = re.sub(r"(?m)^enabled: .*$", "enabled: true", now["release-report"])
    lists = r"(?m)(^ {4}apex: .*|^ {4}kubernetesGateway:\n.*)\bholding-page\b"
    edge, count = re.subn(lists, r"\1holding-page, release-report", now["edge"])
    assert count == 2
    write("release-report", on)
    write("edge", edge)
    rt.check_route(tmp_path, SERVICE, env)
    half = re.sub(lists, r"\1holding-page, release-report", now["edge"], count=1)
    for addon, text in (
        ("edge", half),
        ("edge", now["edge"]),
        ("release-report", on.replace("enabled: true", "enabled: false")),
    ):
        write("edge", edge)
        write(addon, text)
        with pytest.raises(probe.StateError, match=f"is off in {env}"):
            rt.check_route(tmp_path, SERVICE, env)


@pytest.mark.parametrize(
    ("services", "routed"),
    [
        ("[user-service]", {"user-service"}),
        ("[user-service, api-gateway-service]", {*rt.REPORTED}),
        ("[api-gateway-service, user-service]", {*rt.REPORTED}),
        ("[api-gateway, my-user-service, user-service-2]", set()),
        ("[]  # user-service, api-gateway-service", set()),
    ],
)
def test_a_service_without_its_own_route_has_no_report(
    tmp_path: Path, services: str, routed: set[str]
) -> None:
    for addon, text in (
        ("release-report", f"enabled: true\nservices: {services}\n"),
        (
            "edge",
            "    apex: {hostname: x, namespaces: [release-report]}\n"
            "    kubernetesGateway:\n      namespaces: [release-report]\n",
        ),
    ):
        path = tmp_path / f"platform/addons/{addon}/values-prod.yaml"
        path.parent.mkdir(parents=True)
        path.write_text(text, encoding="utf-8")
    found = set()
    for service in rt.REPORTED:
        try:
            rt.check_route(tmp_path, service, "prod")
        except probe.StateError as error:
            assert f"of {service} is off in prod" in str(error)
        else:
            found.add(service)
    assert found == routed


def test_a_digest_that_nobody_released_is_no_commit() -> None:
    assert ask(Site(answer(digests=[D_OTHER]))) == {D_OTHER}


def test_an_image_of_two_commits_names_none() -> None:
    assert ask(Site(answer()), [*RECORDS, *RECORDS]) == {NEW}
    # Two images of one commit are one version, so its deployment must have ended.
    two = [record(NEW, D_NEW), record(NEW, D_OLD)]
    assert ask(Site(answer(digests=[D_NEW, D_OLD])), two) == {NEW}
    with pytest.raises(probe.StateError, match="has not ended well"):
        ask(Site(answer(digests=[D_NEW, D_OLD], healthy=False)), two)
    with pytest.raises(probe.StateError, match="two commits"):
        ask(Site(answer()), [record(AGAIN, D_NEW), *RECORDS])


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"schema": 2}, "about something else"),
        ({"schema": True}, "about something else"),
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
    assert rt.SERVICES == ("website", "crm", "user-service", "api-gateway-service")
    assert not set(rt.REPORTED) & set(probe.SITES)
    # The report is on the host of the website of the same environment.
    for env, host in rt.HOSTS.items():
        assert host in probe.SITES["website"][env]
