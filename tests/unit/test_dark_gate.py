"""The gates of a service without a public page (S14.13)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _dark_gate as dg  # noqa: E402
from test_canary_gate import FILES  # noqa: E402

# The keys of the chart of user-service.
VALUES = """
rollout:
  enabled: true
  canary:
    steps:
      - setWeight: 25
      - analysis: canary-smoke
      - setWeight: 50
      - pause: {duration: 60s}
      - analysis: canary-health
      - setWeight: 100
analysis:
  enabled: true
  smoke: {provider: job}
  prometheus: {address: ""}
gate:
  enabled: false
  lanes: {smoke: {enabled: true}}
"""
MEASURED = """
analysis:
  smoke: {provider: prometheus}
  prometheus: {address: "http://metrics:8428"}
"""
TEST = f"""
rollout:
  canary:
    steps: [{{setWeight: 50}}, {{analysis: canary-smoke}}, {{setWeight: 100}}]
gate: {{enabled: true}}
{MEASURED}"""
SMOKE, HEALTH = ({"analysis": "canary-smoke"}, {"analysis": "canary-health"})
FULL, HALF = ({"setWeight": 100}, {"setWeight": 50})


def gap(env: str, changed: Any = None) -> str:
    """The gap with ``changed`` merged into the values of the environment."""
    own = yaml.safe_load(TEST if env == "test" else MEASURED)
    text = yaml.safe_dump(dg._merged(own, changed or {}))
    return dg.dark_gap({"values.yaml": VALUES, f"values-{env}.yaml": text}, env)


def steps(*items: Any) -> Any:
    return {"rollout": {"canary": {"steps": list(items)}}}


def test_the_reviewed_chart_passes_in_both_environments() -> None:
    assert gap("test") == gap("prod") == ""


@pytest.mark.parametrize("env", ["test", "prod"])
@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        ({"rollout": {"enabled": False}}, "the Rollout is off"),
        ({"rollout": None}, "the Rollout is off"),
        ({"analysis": {"enabled": "true"}}, "the canary analysis is off"),
        ({"analysis": {"smoke": {"provider": "job"}}}, "reads no metrics"),
        ({"analysis": {"prometheus": {"address": ""}}}, "reads no metrics"),
        ({"analysis": {"prometheus": {"address": 1}}}, "reads no metrics"),
        ({"rollout": {"canary": {"steps": None}}}, "does not end with its analysis"),
        (steps(FULL), "does not end with its analysis"),
        (steps(HALF, FULL), "does not end with its analysis"),
        (steps(SMOKE, HEALTH), "does not end with its analysis"),
        (steps(SMOKE, HEALTH, HALF, FULL), "does not end with its analysis"),
        (steps(FULL, SMOKE, HEALTH, FULL), "does not end with its analysis"),
        (steps({"analysis": ["x"]}, FULL), "does not end with its analysis"),
        (steps(SMOKE, HEALTH, FULL), "does not end with its analysis"),
        (steps({"setWeight": 0}, SMOKE, HEALTH, FULL), "does not end with its"),
        (steps(HALF, {"pause": {}}, SMOKE, HEALTH, SMOKE, FULL), "minutes"),
    ],
)
def test_each_missing_check_is_named(env: str, changed: Any, reason: str) -> None:
    found = gap(env, changed)
    assert reason in found and found.endswith(f"in {env}")


def test_prod_needs_both_analyses_and_test_the_smoke_after_the_sync() -> None:
    assert "does not end with its analysis in prod" in gap(
        "prod", steps(HALF, SMOKE, FULL)
    )
    assert gap("test", steps(HALF, SMOKE, FULL)) == ""
    off = "the smoke test after the sync is off in test"
    assert gap("test", {"gate": {"enabled": False}}) == off
    assert gap("test", {"gate": {"lanes": {"smoke": {"enabled": False}}}}) == off
    assert gap("prod", {"gate": {"enabled": False}}) == ""


def test_a_broken_file_is_a_gap() -> None:
    files = {"values.yaml": "a: [", "values-test.yaml": ""}
    assert dg.dark_gap(files, "test") == "a file of the chart is not valid YAML"


def test_a_library_chart_needs_the_load_as_well_as_the_gate_of_the_website() -> None:
    def found(prod: str, env: str = "prod") -> str:
        load = "vilna-service: {analysis: {enabled: true}, syntheticLoad: %s}"
        files = {name: load % "{enabled: true}" for name in FILES if "-" in name}
        return dg.library_gap({**FILES, **files, "values-prod.yaml": load % prod}, env)

    assert found("{enabled: true}") == ""
    for off in ("{enabled: false}", '{enabled: "true"}', "null"):
        assert "the synthetic load is off in prod" in found(off)
        assert found(off, "test") == ""
    # What stops the website stops it too, a broken file included.
    off = {**FILES, "values-prod.yaml": "{}"}
    assert dg.library_gap(off, "prod") == "the canary analysis is off in prod"
    assert "not valid YAML" in dg.library_gap({**FILES, "values.yaml": "a: ["}, "test")


# The availability record

SIGNED = "signed: true\nsigned_by: Kravalg\nsigned_at: 2026-12-28\n"
NOW = 1_798_675_200  # 2026-12-31


def test_a_signed_record_opens_the_way() -> None:
    assert dg.record_gap({"a": SIGNED, "b": SIGNED}.get, ["a", "b"], NOW) == ""
    late = SIGNED.replace("2026-12-28", '"2026-12-30T12:00:00+02:00"')
    assert dg.record_gap({"a": late}.get, ["a"], NOW) == ""


@pytest.mark.parametrize(
    "text",
    [
        "",
        "signed: [",
        SIGNED.replace("true", "false"),
        SIGNED.replace("true", '"true"'),
        "signed: true\n",
        SIGNED.replace("Kravalg", '" "'),
        SIGNED.replace("Kravalg", "1"),
        SIGNED.replace("signed_by: Kravalg\n", ""),
        SIGNED.replace("2026-12-28", "soon"),
        SIGNED.replace("signed_at: 2026-12-28\n", ""),
        # Nobody signs in the future.
        SIGNED.replace("2026-12-28", "2027-01-02"),
    ],
)
def test_a_record_that_is_not_signed_stops_the_promotion(text: str) -> None:
    found = dg.record_gap({"a": SIGNED, "b": text}.get, ["a", "b"], NOW)
    assert found == f"the availability record {dg.RECORD_PATH} is not signed at b"


def test_a_missing_record_stops_the_promotion() -> None:
    found = dg.record_gap({}.get, ["a"], NOW)
    assert found == f"the availability record {dg.RECORD_PATH} is missing at a"
