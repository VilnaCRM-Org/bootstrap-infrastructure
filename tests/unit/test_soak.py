"""How long the test site has served one release (S8.4, issue 460)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _soak as st  # noqa: E402

A, B, C = ("a" * 40, "b" * 40, "c" * 40)
HOUR = 3600
SOAK = 2 * HOUR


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
    others = [st.Stretch(commit, now, now, open=False) for commit, now in later[:-1]]
    assert found == [
        *(item for item in others if item.commit),
        st.Stretch(A, later[-1][1], later[-1][1]),
    ]


def test_a_clock_that_runs_back_starts_a_new_stretch() -> None:
    assert history((A, 100), (A, 50)) == [st.Stretch(A, 50, 50)]


def test_nothing_healthy_leaves_nothing_and_old_stretches_are_dropped() -> None:
    assert history((None, 0)) == []
    many = [(f"{n:040x}", 60 * n) for n in range(st.KEEP + 5)]
    assert [item.commit for item in history(*many)] == [
        commit for commit, _now in many[-st.KEEP :]
    ]


def test_interruptions_never_push_out_the_commit_before() -> None:
    flapping = [(commit, 60 * n) for n, commit in enumerate([A, None] * st.KEEP, 1)]
    found = history((B, 0), *flapping, *every_quarter(A, 60 * 60, 9))
    assert [item.commit for item in found] == [B, A]
    assert st.soaked(found, A, SOAK, found[-1].seen) == ""


QUARTER = 15 * 60


def every_quarter(commit: str | None, start: int, count: int) -> list[Any]:
    return [(commit, start + n * QUARTER) for n in range(count)]


def why(*observations: tuple[str | None, int], commit: str = A) -> str:
    """Return why ``commit`` may not go on, right after the last observation."""
    return st.soaked(history(*observations), commit, SOAK, observations[-1][1])


def test_two_hours_after_another_commit_are_a_soak() -> None:
    whole = every_quarter(A, 60, 9)
    assert why((B, 0), *whole) == ""
    assert why((B, 0), *whole[:-1]) == "healthy for 105 of 120 minutes"
    assert "compared nothing" in why(*whole)
    assert "does not serve it now" in why((B, 0), *whole, commit=B)
    assert "does not serve it now" in st.soaked([], A, SOAK, 0)


@pytest.mark.parametrize("bad", [None, B, C])
def test_whatever_follows_a_whole_soak_asks_for_a_new_one(bad: str | None) -> None:
    before = [(B, 0), *every_quarter(A, 60, 9)]
    end = before[-1][1]
    assert "does not serve it now" in why(*before, (bad, end + 60))
    again = every_quarter(A, end + 120, 9)
    assert why(*before, (bad, end + 60), *again[:1]) == "healthy for 0 of 120 minutes"
    assert "healthy for 105" in why(*before, (bad, end + 60), *again[:-1])
    assert why(*before, (bad, end + 60), *again) == ""


def test_a_gap_after_a_whole_soak_asks_for_a_new_one() -> None:
    before = [(B, 0), *every_quarter(A, 60, 9)]
    late = before[-1][1] + st.MAX_GAP + 1
    assert why(*before, (A, late)) == "healthy for 0 of 120 minutes"


def test_an_old_observation_is_not_the_present() -> None:
    before = history((B, 0), *every_quarter(A, 60, 9))
    assert st.soaked(before, A, SOAK, before[-1].seen) == ""
    assert "does not serve it now" in st.soaked(before, A, SOAK, before[-1].seen + 1)


def test_the_state_file_keeps_everything() -> None:
    found = history((A, 1), (B, 60), (B, 120))
    assert st.load(st.dump("website", found, [7]), "website", 120) == (found, [7])
    assert st.load(st.dump("website", [], []), "website", 0) == ([], [])


def state(*stretches: Any, **overrides: Any) -> str:
    document = {"schema": 1, "service": "website", "stretches": list(stretches)}
    document["holds"] = []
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
        (state(holds=1), "malformed"),
        (state(holds=["7"]), "not plausible"),
        (state(holds=[0]), "not plausible"),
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
    with pytest.raises(st.SoakError, match=reason):
        st.load(text, "website", 100)
