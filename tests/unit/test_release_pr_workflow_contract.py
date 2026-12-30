"""Contracts of the release-pr workflow (S6.3, issue 438)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import release_pr as rp  # noqa: E402

WORKFLOW = ROOT / ".github/workflows/release-pr.yml"
TEXT = WORKFLOW.read_text(encoding="utf-8")
DOCUMENT: dict[Any, Any] = yaml.safe_load(TEXT)
JOBS: dict[str, dict[str, Any]] = DOCUMENT["jobs"]
SAME_ACTOR = (
    "(github.event_name != 'workflow_dispatch' "
    "|| github.triggering_actor == github.actor)"
)


def steps(job: str) -> list[dict[str, Any]]:
    return JOBS[job]["steps"]


SERVICE = (
    "inputs.service || (github.event.schedule == '14,29,44,59 * * * *' "
    "&& 'crm') || (github.event.schedule == '2,17,32,47 * * * *' "
    "&& 'user-service') || (github.event.schedule == '5,20,35,50 * * * *' "
    "&& 'api-gateway-service') || 'website'"
)


def test_one_run_serves_one_service_of_the_catalog() -> None:
    # A build of one service would otherwise end the look for the other one.
    crons = [item["cron"] for item in DOCUMENT[True]["schedule"]]
    assert crons == [
        "7,22,37,52 * * * *",
        "14,29,44,59 * * * *",
        "2,17,32,47 * * * *",
        "5,20,35,50 * * * *",
    ]
    # Every cron but the one of the website is in the expression, once.
    assert [SERVICE.count(f"'{cron}'") for cron in crons] == [0, 1, 1, 1]
    choice = DOCUMENT[True]["workflow_dispatch"]["inputs"]["service"]
    assert (choice["type"], choice["default"]) == ("choice", "website")
    assert sorted(choice["options"]) == rp.catalog_services(ROOT)
    # promote.yml compares this title.
    assert DOCUMENT["run-name"] == "Release PR ${{ " + SERVICE + " }}"
    promote = (ROOT / ".github/workflows/promote.yml").read_text()
    for name in ("crm", "user-service", "api-gateway-service"):
        assert f"display_title == '{DOCUMENT['name']} {name}'" in promote
    step = next(item for item in steps("plan") if item.get("id") == "plan")
    assert step["env"]["SERVICE"] == "${{ " + SERVICE + " }}"


def test_only_the_schedule_and_the_maintainers_can_start_it() -> None:
    assert set(DOCUMENT[True]) == {"schedule", "workflow_dispatch"}
    guard = JOBS["dispatch-guard"]
    assert guard["uses"] == "./.github/workflows/dispatch-guard.yml"
    assert guard["with"] == {"allowlist": "Kravalg,dmytrocraft"}
    assert JOBS["plan"]["if"] == (
        "vars.RELEASE_AUTOMATION_ENABLED == 'true' "
        f"&& github.ref == 'refs/heads/main' && {SAME_ACTOR}"
    )
    assert JOBS["refused"]["if"] == (
        f"needs.plan.outputs.refused != '[]' && {SAME_ACTOR}"
    )
    # The switch is read again when the job with the key starts.
    assert JOBS["open"]["if"] == (
        "vars.RELEASE_AUTOMATION_ENABLED == 'true' "
        "&& needs.plan.outputs.open != '[]' "
        f"&& github.ref == 'refs/heads/main' && {SAME_ACTOR}"
    )
    for name in ("open", "refused"):
        assert JOBS[name]["needs"] == ["dispatch-guard", "plan"]


def test_permissions_are_read_only() -> None:
    assert DOCUMENT["permissions"] == {}
    assert JOBS["dispatch-guard"]["permissions"] == {}
    assert JOBS["refused"]["permissions"] == {}
    for name in ("plan", "open"):
        assert JOBS[name]["permissions"] == {"contents": "read"}


def test_the_app_key_is_only_in_the_job_that_opens_the_pull_request() -> None:
    assert [name for name, job in JOBS.items() if "environment" in job] == ["open"]
    assert JOBS["open"]["environment"] == "release"
    assert TEXT.count("secrets.") == 1
    mint = next(item for item in steps("open") if item.get("id") == "app")
    assert mint["with"] == {
        "client-id": "${{ vars.RELEASE_APP_CLIENT_ID }}",
        "private-key": "${{ secrets.RELEASE_APP_PRIVATE_KEY }}",
        "owner": "VilnaCRM-Org",
        "repositories": "${{ matrix.service }}",
        "permission-contents": "write",
        "permission-pull-requests": "write",
    }
    users = [item for item in steps("open") if "outputs.token" in str(item)]
    assert [item["name"] for item in users] == [
        "Open the release PR and close older ones"
    ]
    assert "VILNACRM_APP" not in TEXT


def test_a_person_merges_until_the_owner_switches_it_on() -> None:
    last = steps("open")[-1]
    assert last["env"]["AUTO_MERGE"] == "${{ vars.RELEASE_AUTO_MERGE }}"
    assert '--auto-merge "$AUTO_MERGE"' in last["run"]
    assert last["env"]["LINK_CHECKS"] == "${{ vars.RELEASE_LINK_CHECKS }}"
    assert '--link-checks "$LINK_CHECKS"' in last["run"]


def test_the_job_outlives_the_wait_for_the_check() -> None:
    # The rest is for the set-up and the pull request. The App token lives an hour.
    assert rp.MERGE_WAIT + 8 * 60 <= JOBS["open"]["timeout-minutes"] * 60 < 60 * 60
    assert JOBS["open"]["concurrency"]["cancel-in-progress"] is False


# A waiting job would otherwise use the lists of trust from the start of its run.
FRESH = {"ref": "refs/heads/main", "persist-credentials": False}


def test_only_a_scheduled_run_looks_for_hours_and_blocks_no_maintainer() -> None:
    plan = JOBS["plan"]
    step = next(item for item in steps("plan") if item.get("id") == "plan")
    assert step["env"]["WAIT"] == "${{ github.event_name == 'schedule' }}"
    assert '--wait "$WAIT"' in step["run"]
    # The rest is for the set-up and the last look. GitHub ends a job after 6 hours.
    assert rp.LOOK_WAIT + 20 * 60 <= plan["timeout-minutes"] * 60 < 6 * 60 * 60
    assert plan["concurrency"] == {
        "group": "release-pr-look-${{ " + SERVICE + " }}-"
        "${{ github.event_name == 'schedule' "
        "&& 'schedule' || github.run_id }}",
        "cancel-in-progress": False,
    }


def test_the_job_with_the_key_builds_and_installs_nothing() -> None:
    for item in steps("open"):
        run = item.get("run", "")
        for word in ("pip ", "uv ", "curl", "npm", "docker", "cosign"):
            assert word not in run
        if str(item.get("uses", "")).startswith("actions/checkout@"):
            assert item["with"] == FRESH


def test_inputs_reach_scripts_only_through_the_environment() -> None:
    for job in ("plan", "refused", "open"):
        for item in steps(job):
            assert "${{" not in item.get("run", "")


def test_an_image_without_the_last_files_needs_an_explicit_input() -> None:
    declared = DOCUMENT[True]["workflow_dispatch"]["inputs"]["allow-stale-predecessor"]
    assert (declared["type"], declared["default"]) == ("boolean", False)
    step = next(item for item in steps("plan") if item.get("id") == "plan")
    assert step["env"]["ALLOW_STALE"] == "${{ inputs.allow-stale-predecessor }}"
    assert '--allow-stale-predecessor "$ALLOW_STALE"' in step["run"]


def test_the_cosign_pin_equals_the_pin_file() -> None:
    pins = yaml.safe_load((ROOT / "platform/versions.yaml").read_text())
    cosign = pins["tools"]["cosign"]
    assert JOBS["plan"]["env"] == {
        "COSIGN_VERSION": cosign["version"],
        "COSIGN_SHA256": cosign["sha256"]["linux-amd64"],
    }


def test_main_is_checked_out_with_history_for_the_signer_list() -> None:
    checkout = steps("plan")[0]
    assert checkout["with"] == {**FRESH, "fetch-depth": 0}
