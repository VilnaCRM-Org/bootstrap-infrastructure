"""What the test site runs, seen from outside (S8.4, issue 460)."""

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

import _site_state as st  # noqa: E402

A, B, C = ("a" * 40, "b" * 40, "c" * 40)
HOSTS = st.SITES["website"]["test"]
FRESH = {"Cache-Control": "no-store", "CF-Cache-Status": "DYNAMIC"}
HOUR = 3600
SOAK = 2 * HOUR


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


def history(*observations: tuple[str | None, int]) -> list[st.Stretch]:
    found: list[st.Stretch] = []
    for commit, now in observations:
        found = st.advance(found, commit, now)
    return found


def test_a_stretch_grows_while_the_same_commit_answers() -> None:
    found = history((A, 0), (A, HOUR), (A, 2 * HOUR), (B, 2 * HOUR + 60))
    assert found == [
        st.Stretch(A, 0, 2 * HOUR, open=False),
        st.Stretch(B, 2 * HOUR + 60, 2 * HOUR + 60),
    ]


@pytest.mark.parametrize(
    "later",
    [
        [(None, 60), (A, 120)],
        [(None, 60), (None, 90), (A, 120)],
        [(A, st.MAX_GAP + 1)],
        [(B, 60), (A, 120)],
    ],
)
def test_an_outage_a_gap_and_another_commit_start_a_new_stretch(later: Any) -> None:
    found = history((A, 0), *later)
    assert found[0] == st.Stretch(A, 0, 0, open=False)
    assert found[-1] == st.Stretch(A, later[-1][1], later[-1][1])


def test_a_clock_that_runs_back_starts_a_new_stretch() -> None:
    assert len(history((A, 100), (A, 50))) == 2


def test_nothing_healthy_leaves_nothing_and_old_stretches_are_dropped() -> None:
    assert history((None, 0)) == []
    many = [(item, 60 * n) for n, item in enumerate([A, B] * st.KEEP)]
    assert len(history(*many)) == st.KEEP


def test_the_soak_needs_one_unbroken_stretch_after_another_commit() -> None:
    before = st.Stretch(B, 0, 10, open=False)
    whole = st.Stretch(A, 20, 20 + SOAK)
    short = st.Stretch(A, 20, 19 + SOAK, open=False)
    assert st.soaked([before, whole], A, SOAK) == ""
    assert st.soaked([before, whole], C, SOAK) == "never seen healthy"
    assert (
        st.soaked([before, short, short], A, SOAK) == "healthy for 119 of 120 minutes"
    )
    assert "compared nothing" in st.soaked([whole], A, SOAK)
    # What came before the first other commit does not count.
    assert "compared nothing" in st.soaked([whole, before], A, SOAK)
    late = st.Stretch(A, 0, 60)
    assert st.soaked([whole, before, late], A, SOAK) == "healthy for 1 of 120 minutes"


def test_a_soak_counts_after_the_next_release_has_started() -> None:
    found = [st.Stretch(B, 0, 0), st.Stretch(A, 9, 9 + SOAK), st.Stretch(C, 9999, 9999)]
    assert st.soaked(found, A, SOAK) == ""


def test_the_state_file_keeps_everything() -> None:
    found = history((A, 1), (B, 60), (B, 120))
    assert st.load(st.dump("website", found), "website", 120) == found
    assert st.load(st.dump("website", []), "website", 0) == []


def state(*stretches: Any, **overrides: Any) -> str:
    document = {"schema": 1, "service": "website", "stretches": list(stretches)}
    return json.dumps({**document, **overrides})


GOOD = {"commit": A, "since": 10, "seen": 20, "open": True}


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("{", "malformed"),
        ("[]", "malformed"),
        ("{}", "malformed"),
        (state(schema=2), "malformed"),
        (state(service="crm"), "malformed"),
        (state(stretches=1), "malformed"),
        (state({**GOOD, "extra": 1}), "malformed"),
        (state({"commit": A}), "malformed"),
        (state({**GOOD, "commit": "main"}), "not plausible"),
        (state({**GOOD, "commit": 1}), "not plausible"),
        (state({**GOOD, "since": "10"}), "not plausible"),
        (state({**GOOD, "since": True}), "not plausible"),
        (state({**GOOD, "seen": 20.5}), "not plausible"),
        (state({**GOOD, "open": 1}), "not plausible"),
        (state({**GOOD, "since": -1}), "not plausible"),
        (state({**GOOD, "since": 21}), "not plausible"),
        (state({**GOOD, "seen": 101}), "not plausible"),
        (state(GOOD, {**GOOD, "since": 19}), "not plausible"),
    ],
)
def test_a_state_that_cannot_be_true_is_refused(text: str, reason: str) -> None:
    with pytest.raises(st.StateError, match=reason):
        st.load(text, "website", 100)


def test_every_site_has_both_environments_and_no_shared_host() -> None:
    for site in st.SITES.values():
        assert set(site) == {"test", "prod"}
        assert not set(site["test"]) & set(site["prod"])
