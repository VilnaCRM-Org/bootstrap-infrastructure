"""Plans are valid for one attempt of one run (S6.3 and S8.7)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import _run_plan as rn  # noqa: E402

RUN = {"GITHUB_RUN_ID": "77", "GITHUB_RUN_ATTEMPT": "1"}
PLAN = {"service": "website"}


def test_a_plan_reaches_the_next_job_of_the_same_run() -> None:
    text = rn.seal(PLAN, RUN, 1000.9)
    for now in (1000, 1000 + rn.MAX_AGE):
        assert rn.unseal(text, RUN, now) == PLAN


@pytest.mark.parametrize("now", [999, 1001 + rn.MAX_AGE])
def test_an_old_plan_is_refused(now: int) -> None:
    with pytest.raises(rn.PlanError, match="too old"):
        rn.unseal(rn.seal(PLAN, RUN, 1000), RUN, now)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"GITHUB_RUN_ATTEMPT": "2"}, "is of run 77.1, this is run 77.2"),
        ({"GITHUB_RUN_ID": "78"}, "is of run 77.1, this is run 78.1"),
        ({"GITHUB_RUN_ID": ""}, "are not set"),
    ],
)
def test_a_rerun_and_another_run_are_refused(
    change: dict[str, str], reason: str
) -> None:
    text = rn.seal(PLAN, RUN, 1000)
    with pytest.raises(rn.PlanError, match=reason):
        rn.unseal(text, {**RUN, **change}, 1000)


def test_a_plan_without_a_run_is_not_written() -> None:
    with pytest.raises(rn.PlanError, match="are not set"):
        rn.seal(PLAN, {}, 1000)
