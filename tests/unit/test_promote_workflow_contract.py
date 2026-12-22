"""Contracts of the promote workflow (S8.4 and S8.5, issues 460 and 461)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _site_probe as st  # noqa: E402
import promote as pm  # noqa: E402

TEXT = (ROOT / pm.WORKFLOW).read_text(encoding="utf-8")
DOCUMENT: dict[Any, Any] = yaml.safe_load(TEXT)
JOBS: dict[str, dict[str, Any]] = DOCUMENT["jobs"]
SELECT = JOBS["select"]
STEPS: list[dict[str, Any]] = SELECT["steps"]


def step(prefix: str) -> dict[str, Any]:
    found = [item for item in STEPS if item.get("uses", "").startswith(prefix)]
    assert len(found) == 1
    return found[0]


def test_only_the_schedule_and_the_maintainers_can_start_it() -> None:
    assert DOCUMENT[True] == {
        "schedule": [{"cron": "3,18,33,48 * * * *"}],
        "workflow_dispatch": None,
    }
    guard = JOBS["dispatch-guard"]
    assert guard["uses"] == "./.github/workflows/dispatch-guard.yml"
    assert guard["with"] == {"allowlist": "Kravalg,dmytrocraft"}
    assert SELECT["needs"] == "dispatch-guard"
    assert SELECT["if"] == (
        "vars.PROMOTION_AUTOMATION_ENABLED == 'true' "
        "&& github.ref == 'refs/heads/main' "
        "&& (github.event_name != 'workflow_dispatch' "
        "|| github.triggering_actor == github.actor)"
    )


def test_it_reads_only_and_holds_no_secret() -> None:
    assert set(JOBS) == {"dispatch-guard", "select"}
    assert DOCUMENT["permissions"] == JOBS["dispatch-guard"]["permissions"] == {}
    assert SELECT["permissions"] == {"actions": "read", "contents": "read"}
    assert "environment" not in SELECT
    assert "secrets." not in TEXT


def test_every_site_is_selected_one_run_at_a_time() -> None:
    assert SELECT["strategy"]["matrix"] == {"service": sorted(st.SITES)}
    assert SELECT["concurrency"] == {
        "group": "promote-select-${{ matrix.service }}",
        "cancel-in-progress": False,
    }


def test_the_state_comes_only_from_the_located_run() -> None:
    names = [item.get("id") for item in STEPS]
    assert names.index("locate") < names.index("select")
    take, store = step("actions/download-artifact@"), step("actions/upload-artifact@")
    assert take["if"] == "steps.locate.outputs.run-id != ''"
    # A failed download fails the run before anything is stored.
    assert "continue-on-error" not in TEXT
    select = STEPS[names.index("select")]
    assert select["env"]["STATE_RUN"] == "${{ steps.locate.outputs.run-id }}"
    assert '--state-run "$STATE_RUN"' in select["run"]
    assert "if" not in select and names.index("select") > STEPS.index(take)
    assert take["with"]["run-id"] == "${{ steps.locate.outputs.run-id }}"
    assert take["with"]["path"] == "${{ runner.temp }}/before"
    assert take["with"]["name"] == store["with"]["name"]
    assert store["with"]["name"] == "promotion-state-${{ matrix.service }}"
    assert store["with"]["path"] == "${{ runner.temp }}/after/state.json"
    # A refusal must not cost the soak.
    assert store["if"] == "${{ !cancelled() }}"


def test_values_reach_scripts_only_through_the_environment() -> None:
    for item in STEPS:
        assert "${{" not in item.get("run", "")


def test_the_cosign_pin_equals_the_pin_file() -> None:
    pins = yaml.safe_load((ROOT / "platform/versions.yaml").read_text())
    cosign = pins["tools"]["cosign"]
    assert SELECT["env"]["COSIGN_VERSION"] == cosign["version"]
    assert SELECT["env"]["COSIGN_SHA256"] == cosign["sha256"]["linux-amd64"]


def test_main_is_checked_out_with_history_for_the_signer_list() -> None:
    assert STEPS[0]["with"] == {"fetch-depth": 0, "persist-credentials": False}
