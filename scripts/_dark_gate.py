"""The gates of a service without a public page before prod (S14.13).

Such a service gets no routed share of visitors, so ``_canary_gate.py`` cannot judge its
canary. In its place the reviewed chart must run the checks that need no visitors: the
queries about the canary pods in test and prod, and in test the smoke test after the
sync. The keys are those of the chart of user-service.

The chart of the API gateway is built on the library chart and routes its canary by
weight. So its gate is the one of the website, plus the synthetic load: before the
public name exists, only that load reaches the canary.

The availability record of the service must also be signed, because the service then
runs in prod, with or without traffic.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from typing import Any

import yaml
from _canary_gate import (
    LIBRARY,
    MAX_MINUTES,
    _at,
    _ends_in_time,
    _merged,
    _positive,
    _visible,
    analysis_gap,
)

RECORD_PATH = "deploy/flags/availability-record.yaml"
SMOKE, HEALTH = "canary-smoke", "canary-health"
# Prod has no smoke test after the sync, so its canary is measured as well.
ANALYSES = {"test": {SMOKE}, "prod": {SMOKE, HEALTH}}


def _analyses(steps: Any, wanted: set[str]) -> bool:
    """Return whether the wanted analyses judge new pods, the last one at the end.

    The first step makes the new pods, and only the last one replaces every old one.
    """
    if not isinstance(steps, list) or not steps or steps[-1] != {"setWeight": 100}:
        return False
    before = steps[:-1]
    weights = [_at(step, "setWeight") for step in before]
    named = [_at(step, "analysis") for step in before]
    return (
        _visible(before)
        and _positive(next(iter(weights), None))
        and named[-1] in (SMOKE, HEALTH)
        and all(name in named for name in wanted)
    )


def dark_gap(files: Mapping[str, str], env: str) -> str:
    """Return why the release would not be checked in ``env``, or ``""``."""
    try:
        values = _merged(
            yaml.safe_load(files["values.yaml"]),
            yaml.safe_load(files[f"values-{env}.yaml"]),
        )
    except yaml.YAMLError:
        return "a file of the chart is not valid YAML"
    canary = _at(values, "rollout", "canary")
    analysis = _at(values, "analysis")
    address = _at(analysis, "prometheus", "address")
    smoke = (_at(values, "gate", "enabled"), _at(values, "gate", "lanes", "smoke"))
    gates = {
        f"the Rollout is off in {env}": _at(values, "rollout", "enabled") is True,
        f"the canary analysis is off in {env}": _at(analysis, "enabled") is True,
        # The admission policies refuse a Job of the Rollouts controller.
        f"the canary analysis reads no metrics in {env}": (
            _at(analysis, "smoke", "provider") == "prometheus"
            and isinstance(address, str)
            and address != ""
        ),
        f"the canary does not end with its analysis in {env}": _analyses(
            _at(canary, "steps"), ANALYSES[env]
        ),
        f"the canary can take over {MAX_MINUTES} minutes in {env}": _ends_in_time(
            canary
        ),
        "the smoke test after the sync is off in test": (
            env != "test" or (smoke[0] is True and _at(smoke[1], "enabled") is True)
        ),
    }
    return next((reason for reason, passed in gates.items() if not passed), "")


def library_gap(files: Mapping[str, str], env: str) -> str:
    """Return why the canary of a library chart is not measured without visitors."""
    gap = analysis_gap(files, env)
    if gap:
        return gap
    values = _merged(
        yaml.safe_load(files["values.yaml"]),
        yaml.safe_load(files[f"values-{env}.yaml"]),
    )
    if _at(values, LIBRARY, "syntheticLoad", "enabled") is not True:
        return f"the synthetic load is off in {env}, and no visitor replaces it"
    return ""


# Which gate reads the chart of a service without a public page.
GAPS: Mapping[str, Callable[[Mapping[str, str], str], str]] = {
    "user-service": dark_gap,
    "api-gateway-service": library_gap,
}


def _signed(text: str, now: int) -> bool:
    try:
        record = yaml.safe_load(text)
    except yaml.YAMLError:
        return False
    by, at = _at(record, "signed_by"), str(_at(record, "signed_at"))
    try:
        moment = datetime.fromisoformat(at)
    except ValueError:
        return False
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return (
        _at(record, "signed") is True
        and isinstance(by, str)
        and by.strip() != ""
        and moment.timestamp() <= now
    )


def record_gap(read: Callable[[str], str | None], places: list[str], now: int) -> str:
    """Return why the availability record does not count, or ``""``.

    ``read`` returns the record at a commit. It must be signed in the release itself,
    whose commits are all proven, and still be signed on ``main`` today.
    """
    for commit in places:
        text = read(commit)
        if text is None:
            return f"the availability record {RECORD_PATH} is missing at {commit}"
        if not _signed(text, now):
            return f"the availability record {RECORD_PATH} is not signed at {commit}"
    return ""
