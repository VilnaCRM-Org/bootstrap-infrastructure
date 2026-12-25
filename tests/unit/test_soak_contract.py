"""The soak measures the release that test serves, not commits (S8.6, FR-46, NFR-27)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _soak as soak  # noqa: E402
import promote  # noqa: E402

HOUR = 60 * 60
OLD, RELEASED = "a" * 40, "b" * 40


def test_the_soak_of_a_service_in_prod_is_never_below_one_hour() -> None:
    # The soak is a constant, not a setting: this test refuses a shorter one. The first
    # release of a service, which replaces nothing, waits half an hour (owner decision).
    assert promote.SOAK >= HOUR
    assert promote.FIRST_SOAK < promote.SOAK


def test_a_commit_that_changes_no_manifest_inherits_the_soak() -> None:
    # Such a commit has no release, so test goes on to serve the same one. However many
    # come while it soaks, the observation and with it the soak do not start again.
    stretches = soak.advance([], OLD, 0)
    for now in range(HOUR // 4, HOUR // 4 + promote.SOAK + 1, HOUR // 4):
        stretches = soak.advance(stretches, RELEASED, now)
    assert [item.commit for item in stretches] == [OLD, RELEASED]
    assert soak.soaked(stretches, RELEASED, promote.SOAK, now) == ""


def test_a_new_release_starts_a_new_soak() -> None:
    stretches = soak.advance(soak.advance([], RELEASED, 0), "c" * 40, HOUR // 4)
    left = soak.soaked(stretches, "c" * 40, promote.SOAK, HOUR // 4)
    assert left == "healthy for 0 of 120 minutes"
