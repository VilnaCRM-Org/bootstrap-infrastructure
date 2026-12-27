"""The reviewed chart must analyse its canary (S8.5, issue 461)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _canary_gate as cg  # noqa: E402

CHART = """
dependencies:
  - {name: other, version: 9.9.9}
  - {name: vilna-service, version: 0.6.0}
"""
VALUES = """
vilna-service:
  analysis: {enabled: false, minRequestRate: 0.5}
  canary: {trafficRouting: {enabled: true}, steps: [{setWeight: 60}]}
"""
ON = "vilna-service: {analysis: {enabled: true}}"
FILES = {
    "Chart.yaml": CHART,
    "values.yaml": VALUES,
    "values-test.yaml": ON,
    "values-prod.yaml": ON,
}


def service(text: str) -> str:
    return f"vilna-service: {{{text}}}"


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"values-test.yaml": "{}"}, "the canary analysis is off in test"),
        ({"values-prod.yaml": ""}, "the canary analysis is off in prod"),
        ({"values-prod.yaml": service("analysis: null")}, "is off in prod"),
        (
            {"values-prod.yaml": service('analysis: {enabled: "true"}')},
            "is off in prod",
        ),
        (
            {
                "values-prod.yaml": service(
                    "analysis: {enabled: true}, "
                    "canary: {trafficRouting: {enabled: false}}"
                )
            },
            "no measured share of the traffic in prod",
        ),
        (
            {
                "values-test.yaml": service(
                    "analysis: {enabled: true, minRequestRate: 0}"
                )
            },
            "no minRequestRate in test",
        ),
        (
            {
                "values-prod.yaml": service(
                    "analysis: {enabled: true, minRequestRate: true}"
                )
            },
            "no minRequestRate in prod",
        ),
        (
            {
                "values-prod.yaml": service(
                    "analysis: {enabled: true, minRequestRate: x}"
                )
            },
            "no minRequestRate in prod",
        ),
        ({"Chart.yaml": CHART.replace("0.6.0", "0.5.9")}, "pin vilna-service 0.6.0"),
        ({"Chart.yaml": CHART.replace("0.6.0", "^0.6.0")}, "pin vilna-service 0.6.0"),
        ({"Chart.yaml": "dependencies: x"}, "pin vilna-service 0.6.0"),
        ({"Chart.yaml": "- x"}, "pin vilna-service 0.6.0"),
        (
            {"Chart.yaml": CHART.replace("version: 0.6.0", "version: 0.6.0, alias: x")},
            "pin vilna-service 0.6.0",
        ),
        (
            {"Chart.yaml": CHART + "  - {name: vilna-service, version: 0.6.0}\n"},
            "pin vilna-service 0.6.0",
        ),
        ({"values.yaml": "a: [\n"}, "not valid YAML"),
    ],
)
def test_a_release_without_canary_analysis_is_named(
    changes: dict[str, str], reason: str
) -> None:
    files = {**FILES, **changes}
    gaps = [cg.analysis_gap(files, env) for env in ("test", "prod")]
    assert reason in " and ".join(gaps)


def test_a_complete_chart_passes() -> None:
    assert set(FILES) == set(cg.CHART_FILES)
    assert cg.analysis_gap(FILES, "test") == cg.analysis_gap(FILES, "prod") == ""
    files = {**FILES, "Chart.yaml": CHART.replace("0.6.0", "1.0.0")}
    files["values-prod.yaml"] = service("analysis: {enabled: true, minRequestRate: 2}")
    assert cg.analysis_gap(files, "prod") == ""


@pytest.mark.parametrize("rate", ["0", "-1", ".nan", "true", "x", "null", "[1]"])
def test_only_a_number_above_zero_is_a_request_rate(rate: str) -> None:
    text = service(f"analysis: {{enabled: true, minRequestRate: {rate}}}")
    gap = cg.analysis_gap({**FILES, "values-test.yaml": text}, "test")
    assert gap == "the canary analysis has no minRequestRate in test"


def test_other_digits_are_no_version() -> None:
    files = {**FILES, "Chart.yaml": CHART.replace("0.6.0", "\u0661.6.0")}
    assert "does not pin" in cg.analysis_gap(files, "test")


@pytest.mark.parametrize(
    ("steps", "passes"),
    [
        ("[{setWeight: 20}, {pause: {duration: 60s}}, {setWeight: 80}]", True),
        ("[{setWeight: 20}, {setWeight: 81}]", False),
        ("[{setWeight: 100}, {analysis: {}}]", False),
        ("[{setWeight: '20'}]", False),
        ("{setWeight: 20}", False),
        ("null", False),
    ],
)
def test_a_paused_canary_must_stay_visible(steps: str, passes: bool) -> None:
    """At 100 percent only the new version answers although the canary is paused."""
    on = service(f"analysis: {{enabled: true}}, canary: {{steps: {steps}}}")
    gap = cg.analysis_gap({**FILES, "values-test.yaml": on}, "test")
    reason = "canary.steps has no weights up to 80 in test"
    assert gap == ("" if passes else reason)


@pytest.mark.parametrize(
    ("steps", "passes"),
    [
        ("[{analysis: {}}, {pause: {duration: 20m}}, {analysis: {}}]", True),
        ("[{analysis: {}}, {pause: {duration: 1201s}}, {analysis: {}}]", False),
        ("[{analysis: {}}, {analysis: {}}, {analysis: {}}, {analysis: {}}]", True),
        ("[{pause: {duration: 1h}}]", False),
        # Without an end: a person has to continue it.
        ("[{pause: {}}]", False),
        ("[{pause: null}]", False),
        ("[{pause: {duration: 5}}]", False),
        ("[text, {setWeight: 20}]", True),
    ],
)
def test_a_canary_must_end_before_the_watch_does(steps: str, passes: bool) -> None:
    on = service(f"analysis: {{enabled: true}}, canary: {{steps: {steps}}}")
    gap = cg.analysis_gap({**FILES, "values-prod.yaml": on}, "prod")
    assert gap == ("" if passes else "canary.steps can take over 40 minutes in prod")


@pytest.mark.parametrize(
    ("shadow", "passes"),
    [
        ("{enabled: false, verify: {deadlineMinutes: 40}}", True),
        ("{enabled: true, verify: {deadlineMinutes: 10}}", True),
        ("{enabled: true, verify: {deadlineMinutes: 11}}", False),
        ("{enabled: true, verify: {deadlineMinutes: '5'}}", False),
        # The default of the library chart, 20 minutes.
        ("{enabled: true}", False),
        ("null", True),
    ],
)
def test_the_shadow_step_counts_as_time_of_the_canary(
    shadow: str, passes: bool
) -> None:
    steps = "[{analysis: {}}, {pause: {duration: 10m}}, {analysis: {}}]"
    canary = f"canary: {{steps: {steps}, shadow: {shadow}}}"
    on = service(f"analysis: {{enabled: true}}, {canary}")
    files = {**FILES, "values-prod.yaml": on, "values-test.yaml": on}
    gap = cg.analysis_gap(files, "prod")
    assert gap == ("" if passes else "canary.steps can take over 40 minutes in prod")


def test_the_default_of_the_library_is_known() -> None:
    values = yaml.safe_load(
        (ROOT / "charts/vilna-service/values.yaml").read_text(encoding="utf-8")
    )
    verify = values["canary"]["shadow"]["verify"]
    assert verify["deadlineMinutes"] == cg.SHADOW_MINUTES
    on = service(
        "analysis: {enabled: true}, "
        "canary: {steps: [{analysis: {}}, {analysis: {}}], shadow: {enabled: true}}"
    )
    gap = cg.analysis_gap({**FILES, "values-prod.yaml": on}, "prod")
    assert gap == "the shadow canary is on in prod and not in test"
    both = {**FILES, "values-prod.yaml": on, "values-test.yaml": on}
    assert cg.analysis_gap(both, "prod") == cg.analysis_gap(both, "test") == ""
    # The other way round is the order of docs/shadow-canary.md.
    assert cg.analysis_gap({**FILES, "values-test.yaml": on}, "prod") == ""
