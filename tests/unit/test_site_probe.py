"""What a site runs, seen from outside (S8.4, issue 460)."""

from __future__ import annotations

import json
import sys
import urllib.error
from email.message import Message
from http.client import IncompleteRead
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _site_probe as st  # noqa: E402

A, B = ("a" * 40, "b" * 40)
HOSTS = st.SITES["website"]["test"]
FRESH = {"Cache-Control": "no-store", "CF-Cache-Status": "DYNAMIC"}


class Answer:
    def __init__(self, body: Any, status: int = 200, **headers: str) -> None:
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.status = status
        self.headers = Message()
        for name, value in headers.items():
            self.headers[name.replace("_", "-")] = value

    def __enter__(self) -> Answer:
        return self

    def __exit__(self, *_error: object) -> None:
        return None

    def read(self, size: int) -> bytes:
        return self.body[:size]


def fresh(commit: Any = A, **headers: str) -> Answer:
    named = {name.replace("-", "_"): value for name, value in FRESH.items()}
    body = {"version": "1.0.0", "commit": commit, "builtAt": "x"}
    return Answer(body, **{**named, **headers})


class Site:
    """Answers with ``answers`` in turn; the last one repeats."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.urls: list[str] = []

    def __call__(self, request: Any, timeout: float) -> Any:
        assert timeout == st.TIMEOUT and request.get_method() == "GET"
        assert not request.has_header("Authorization")
        self.urls.append(request.full_url)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_every_host_is_asked_often_and_never_with_the_same_address() -> None:
    site = Site(fresh())
    assert st.observe(site, HOSTS) == A
    assert len(site.urls) == len(set(site.urls)) == st.SAMPLES_PER_HOST * len(HOSTS)
    for host in HOSTS:
        prefix = f"https://{host}/version.json?probe="
        assert sum(url.startswith(prefix) for url in site.urls) == st.SAMPLES_PER_HOST


def test_one_other_commit_in_the_answers_is_a_running_rollout() -> None:
    site = Site(*[fresh()] * 7, fresh(B), fresh())
    with pytest.raises(st.StateError, match="several commits answer"):
        st.observe(site, HOSTS)


HTTP_ERROR = urllib.error.HTTPError("u", 503, "x", Message(), None)


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (fresh(CF_Cache_Status="HIT"), "may come from a cache"),
        (fresh(CF_Cache_Status="REVALIDATED"), "may come from a cache"),
        (Answer({"commit": A}, Cache_Control="no-store"), "may come from a cache"),
        (fresh(Age="3"), "may come from a cache"),
        (fresh(Cache_Control="public, max-age=0"), "lacks Cache-Control: no-store"),
        (fresh(Cache_Control="x-no-store"), "lacks Cache-Control: no-store"),
        (Answer({"commit": A}, CF_Cache_Status="DYNAMIC"), "lacks Cache-Control"),
        (fresh("unknown"), "names no commit"),
        (fresh(None), "names no commit"),
        (fresh(A[:7]), "names no commit"),
        (Answer([], 200, Cache_Control="no-store", CF_Cache_Status="BYPASS"), "names"),
        (Answer({}, 200, Cache_Control="no-store", CF_Cache_Status="BYPASS"), "names"),
        (
            Answer(b"<", 200, Cache_Control="no-store", CF_Cache_Status="BYPASS"),
            "names",
        ),
        (Answer({"commit": A}, 206, **{}), "unexpected status or size"),
        (Answer(b"x" * (st.MAX_BODY + 1)), "unexpected status or size"),
        (HTTP_ERROR, "HTTPError"),
        (TimeoutError(), "TimeoutError"),
        (IncompleteRead(b""), "IncompleteRead"),
    ],
)
def test_every_unclear_answer_is_not_healthy(answer: Any, reason: str) -> None:
    with pytest.raises(st.StateError, match=f"^{HOSTS[0]}: .*{reason}"):
        st.observe(Site(answer), HOSTS)


def test_other_spellings_of_no_store_and_bypass_count() -> None:
    answer = fresh(Cache_Control="private, No-Store", CF_Cache_Status="BYPASS")
    assert st.observe(Site(answer), HOSTS) == A


def test_every_site_has_both_environments_and_no_shared_host() -> None:
    hosts = []
    for site in st.SITES.values():
        assert set(site) == {"test", "prod"}
        hosts += [*site["test"], *site["prod"]]
    # Not between two services either: one would be judged by the pages of the other.
    assert len(hosts) == len(set(hosts))


def test_the_crm_has_only_the_host_of_the_app() -> None:
    want = {"test": ("app.vilnacrmtest.com",), "prod": ("app.vilnacrm.com",)}
    assert st.SITES["crm"] == want
