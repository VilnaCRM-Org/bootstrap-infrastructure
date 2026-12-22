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
    }
    return next((reason for reason, passed in gates.items() if not passed), "")
