"""Whether the reviewed chart of a release analyses its canary (S8.5, issue 461)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

import yaml

CHART_FILES = ("Chart.yaml", "values.yaml", "values-test.yaml", "values-prod.yaml")
LIBRARY = "vilna-service"
# The first library chart with AnalysisTemplates. Its rule VS26 refuses a chart whose
# last weight is not followed by an analysis step with all three templates.
LIBRARY_FLOOR = (0, 6, 0)
# At a higher weight the old version answers so rarely that a paused canary could look
# like a finished rollout (_site_probe.py). At 100 it never answers.
MAX_WEIGHT = 80
# The watch of prod gives a rollout an hour (prod_watch.py); the rest is the margin.
MAX_MINUTES = 40
# One analysis step of the library chart (docs/vilna-service-chart.md).
ANALYSIS_MINUTES = 10
# The default of canary.shadow.verify.deadlineMinutes in the library chart.
SHADOW_MINUTES = 20
PAUSE_RE = re.compile(r"([1-9][0-9]{0,4})([smh])")
UNITS = {"s": 1 / 60, "m": 1, "h": 60}
# ``\d`` would also accept the digits of other scripts.
VERSION_RE = re.compile(r"([0-9]+)\.([0-9]+)\.([0-9]+)")


def _merged(base: Any, override: Any) -> Any:
    """Merge two values files like Helm: maps deeply, everything else replaced."""
    if not isinstance(base, dict) or not isinstance(override, dict):
        return override
    changed = {key: _merged(base.get(key), value) for key, value in override.items()}
    return {**base, **changed}


def _at(document: Any, *path: str) -> Any:
    for key in path:
        document = document.get(key) if isinstance(document, dict) else None
    return document


def _library_is_new(chart: Any) -> bool:
    """Return whether the chart pins exactly one library, at the floor or newer."""
    items = _at(chart, "dependencies")
    pins = [
        VERSION_RE.fullmatch(str(_at(item, "version")))
        for item in (items if isinstance(items, list) else [])
        if _at(item, "name") == LIBRARY and _at(item, "alias") is None
    ]
    if len(pins) != 1 or pins[0] is None:
        return False
    return tuple(int(part) for part in pins[0].groups()) >= LIBRARY_FLOOR


def _positive(value: Any) -> bool:
    """Return whether ``value`` is a number above zero; NaN and booleans are not."""
    return type(value) in {int, float} and value > 0


def _visible(steps: Any) -> bool:
    """Return whether the old version keeps a visible share in every step."""
    if not isinstance(steps, list):
        return False
    weights = [_at(step, "setWeight") for step in steps]
    return all(
        weight is None or (type(weight) is int and weight <= MAX_WEIGHT)
        for weight in weights
    )


def _minutes(step: Any) -> float:
    """Return how long a canary step takes; a pause without an end takes for ever."""
    if _at(step, "analysis") is not None:
        return ANALYSIS_MINUTES
    if not isinstance(step, dict) or "pause" not in step:
        return 0
    found = PAUSE_RE.fullmatch(str(_at(step, "pause", "duration")))
    return int(found[1]) * UNITS[found[2]] if found else float("inf")


def _shadow_minutes(canary: Any) -> float:
    """Return how long the verification before the first step may take (S37.4)."""
    if _at(canary, "shadow", "enabled") is not True:
        return 0
    minutes = _at(canary, "shadow", "verify", "deadlineMinutes")
    if minutes is None:
        return SHADOW_MINUTES
    return minutes if type(minutes) is int else float("inf")


def _ends_in_time(canary: Any) -> bool:
    """Return whether the canary ends long before the watch does."""
    steps = _at(canary, "steps")
    if not isinstance(steps, list):
        return False
    return sum(map(_minutes, steps)) + _shadow_minutes(canary) <= MAX_MINUTES


def _shadow_is_tested(documents: Mapping[str, Any], env: str) -> bool:
    """Return whether test verifies the pod before visitors too, if ``env`` does."""
    on = {
        name: _at(
            _merged(documents["values.yaml"], documents[f"values-{name}.yaml"]),
            LIBRARY, "canary", "shadow", "enabled",
        )
        is True
        for name in ("test", env)
    }  # fmt: skip
    return on["test"] or not on[env]


def analysis_gap(files: Mapping[str, str], env: str) -> str:
    """Return why the canary analysis is not on in ``env``, or ``""``.

    ``files`` are the files ``CHART_FILES`` at the released commit.
    """
    try:
        documents = {name: yaml.safe_load(text) for name, text in files.items()}
    except yaml.YAMLError:
        return "a file of the chart is not valid YAML"
    values = _merged(documents["values.yaml"], documents[f"values-{env}.yaml"])
    service = _at(values, LIBRARY)
    floor = ".".join(str(part) for part in LIBRARY_FLOOR)
    gates = {
        f"the chart does not pin {LIBRARY} {floor} or newer": _library_is_new(
            documents["Chart.yaml"]
        ),
        f"the canary analysis is off in {env}": (
            _at(service, "analysis", "enabled") is True
        ),
        f"the canary gets no measured share of the traffic in {env}": (
            _at(service, "canary", "trafficRouting", "enabled") is True
        ),
        f"the canary analysis has no minRequestRate in {env}": _positive(
            _at(service, "analysis", "minRequestRate")
        ),
        f"canary.steps has no weights up to {MAX_WEIGHT} in {env}": _visible(
            _at(service, "canary", "steps")
        ),
        f"canary.steps can take over {MAX_MINUTES} minutes in {env}": _ends_in_time(
            _at(service, "canary")
        ),
        f"the shadow canary is on in {env} and not in test": _shadow_is_tested(
            documents, env
        ),
    }
    return next((reason for reason, passed in gates.items() if not passed), "")
