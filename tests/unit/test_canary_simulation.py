"""Tests of the low-traffic simulation of the canary (issue 688, S36.6)."""

from __future__ import annotations

import random
import runpy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import canary_simulation as cs  # noqa: E402

LIMITS = cs.Limits((0.05, 0.1, 0.25, 1), factor=1.5, floor=0.05, cap=1, min_rate=0.5)
FAST, SLOW, NOBODY = [20, 0, 0, 0, 0], [0, 0, 20, 0, 0], [0, 0, 0, 0, 0]


def test_the_limits_are_those_of_the_chart_and_the_edge() -> None:
    limits = cs.read_limits(ROOT, 0.5)
    assert limits.buckets[:3] == (0.005, 0.01, 0.025)
    assert (limits.factor, limits.floor, limits.cap) == (1.5, 0.05, 1)


@pytest.mark.parametrize(
    ("counts", "seconds"),
    [
        ([100, 0, 0, 0, 0], 0.0475),  # 95 % of the way through the first bucket
        ([90, 10, 0, 0, 0], 0.075),
        ([0, 0, 0, 0, 5], 1),  # +Inf answers with the highest bound
        (NOBODY, None),
    ],
)
def test_the_quantile_is_the_one_of_prometheus(
    counts: list[int], seconds: float | None
) -> None:
    assert cs.quantile(counts, LIMITS.buckets) == pytest.approx(seconds)


def test_one_busy_half_minute_stops_a_good_canary_only_today() -> None:
    stable = [FAST] * cs.STEPS
    canary = [*stable[:-12], SLOW, *stable[-11:]]
    assert cs.today(canary, stable, LIMITS)
    assert not cs.proposed(canary, stable, LIMITS)


def test_both_rules_stop_a_slow_canary_and_pass_a_quick_one() -> None:
    fast, slow = [FAST] * cs.STEPS, [SLOW] * cs.STEPS
    for rule in (cs.today, cs.proposed):
        assert rule(slow, fast, LIMITS)
        assert not rule(fast, fast, LIMITS)


def test_too_few_visitors_are_not_judged() -> None:
    fast, slow = [FAST] * cs.STEPS, [SLOW] * cs.STEPS
    few = [[0, 0, 10, 0, 0]] * cs.STEPS  # 0.33 requests per second
    assert not cs.today(few, fast, LIMITS)
    assert not cs.today(slow, [[10, 0, 0, 0, 0]] * cs.STEPS, LIMITS)
    nobody = [NOBODY] * cs.STEPS
    assert cs.mean_p95(nobody, LIMITS.buckets) is None
    assert cs.median_p95(nobody, LIMITS.buckets) is None
    assert not cs.too_slow(None, 0.1, LIMITS)


def test_visitors_come_at_the_rate_and_wait_during_a_pause() -> None:
    traffic = cs.Traffic(rate=2, median=0.01, spread=0.1, pauses=1, pause=0.2)
    steps = cs.visitors(random.Random(1), traffic, LIMITS.buckets)
    counts = cs.total(steps)
    assert sum(counts) == pytest.approx(2 * cs.STEP * cs.STEPS, rel=0.1)
    assert counts[2] == sum(counts)  # 0.21 s


def test_the_margin_is_never_zero() -> None:
    assert cs.margin(0, 300) == 0.01
    assert cs.margin(0.5, 100) == pytest.approx(0.098)


def test_the_table_has_a_line_for_every_case(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    script = str(ROOT / "scripts/canary_simulation.py")
    monkeypatch.setattr(sys, "argv", [script, "--runs=2", "--rates", "0.6"])
    with pytest.raises(SystemExit) as done:
        runpy.run_path(script, run_name="__main__")
    assert done.value.code == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2 + len(cs.CASES)
    assert lines[-1].startswith("| bad, busy three quarters of the time | 0.6 | ")
