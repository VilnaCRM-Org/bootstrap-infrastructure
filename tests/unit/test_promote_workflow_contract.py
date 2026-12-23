"""Contracts of the promote workflow (S8.4 and S8.5, issues 460 and 461)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _site_probe as st  # noqa: E402
import _soak as st_soak  # noqa: E402
import prod_watch as pw  # noqa: E402
import promote as pm  # noqa: E402

TEXT = (ROOT / pm.WORKFLOW).read_text(encoding="utf-8")
DOCUMENT: dict[Any, Any] = yaml.safe_load(TEXT)
JOBS: dict[str, dict[str, Any]] = DOCUMENT["jobs"]
SELECT = JOBS["select"]
PROMOTE = JOBS["promote"]
STEPS: list[dict[str, Any]] = SELECT["steps"]


DOWNLOAD, UPLOAD = ("actions/download-artifact@", "actions/upload-artifact@")
SAME_ACTOR = (
    "(github.event_name != 'workflow_dispatch' "
    "|| github.triggering_actor == github.actor)"
)


def step(prefix: str, name: str | None = None) -> dict[str, Any]:
    found = [
        item
        for item in STEPS
        if item.get("uses", "").startswith(prefix)
        and (name is None or item["with"]["name"] == name)
    ]
    assert len(found) == 1
    return found[0]


def test_only_the_schedule_a_release_run_and_the_maintainers_can_start_it() -> None:
    assert DOCUMENT[True] == {
        "schedule": [{"cron": "3,18,33,48 * * * *"}],
        "workflow_run": {
            "workflows": ["Release PR"],
            "types": ["completed"],
            "branches": ["main"],
        },
        "workflow_dispatch": None,
    }
    guard = JOBS["dispatch-guard"]
    assert guard["uses"] == "./.github/workflows/dispatch-guard.yml"
    assert guard["with"] == {"allowlist": "Kravalg,dmytrocraft"}
    assert SELECT["needs"] == "dispatch-guard"
    assert SELECT["if"] == (
        "vars.PROMOTION_AUTOMATION_ENABLED == 'true' "
        "&& github.ref == 'refs/heads/main' "
        f"&& {SAME_ACTOR}"
    )


def test_a_workflow_with_the_name_of_the_release_run_starts_nothing() -> None:
    release = yaml.safe_load((ROOT / ".github/workflows/release-pr.yml").read_text())
    assert release["name"] == "Release PR"
    assert JOBS["dispatch-guard"]["if"].split() == [
        "github.event_name",
        "!=",
        "'workflow_run'",
        "||",
        "(github.event.workflow_run.path",
        "==",
        "'.github/workflows/release-pr.yml'",
        "&&",
        "github.event.workflow_run.head_repository.full_name",
        "==",
        "github.repository",
        "&&",
        """contains(fromJSON('["schedule","workflow_dispatch"]'),""",
        "github.event.workflow_run.event))",
    ]
    # Every other job needs a guard that has passed.
    for name in ("watch", "settle"):
        assert "needs.dispatch-guard.result == 'success'" in JOBS[name]["if"]
    assert "always()" not in SELECT["if"] + JOBS["promote"]["if"]
    # Nothing of the run that started this one is used.
    assert TEXT.count("github.event.workflow_run.") == 3


def test_the_selection_reads_only_and_holds_no_secret() -> None:
    assert set(JOBS) == {"dispatch-guard", "select", "promote", "watch", "settle"}
    assert DOCUMENT["permissions"] == JOBS["dispatch-guard"]["permissions"] == {}
    assert SELECT["permissions"] == {"actions": "read", "contents": "read"}
    assert "environment" not in SELECT and "secrets." not in str(SELECT)


def test_the_job_outlives_the_longest_wait() -> None:
    # The rest is for the set-up, the last look and the signatures.
    assert pm.WAIT + 20 * 60 <= SELECT["timeout-minutes"] * 60 <= 5 * 60 * 60
    # Looks are never so rare that one that fails ends the soak.
    assert pm.MAX_FAILURES * pm.PAUSE < st_soak.MAX_GAP


def test_the_one_service_is_the_same_everywhere() -> None:
    assert [DOCUMENT["env"]["SERVICE"]] == list(st.SITES) == ["website"]
    for job in (SELECT, PROMOTE):
        assert "strategy" not in job and "SERVICE" not in str(job.get("env"))
        assert job["concurrency"]["cancel-in-progress"] is False


def test_only_a_selected_release_reaches_the_job_with_the_key() -> None:
    assert PROMOTE["needs"] == ["dispatch-guard", "select"]
    # The switch is read again when this job starts.
    assert PROMOTE["if"] == (
        "vars.PROMOTION_AUTOMATION_ENABLED == 'true' "
        "&& needs.select.outputs.promote == 'true' "
        f"&& github.ref == 'refs/heads/main' && {SAME_ACTOR}"
    )
    assert SELECT["outputs"] == {"promote": "${{ steps.select.outputs.promote }}"}
    hand = step(UPLOAD, "promotion-plan")
    assert hand["if"] == "steps.select.outputs.promote == 'true'"
    take = PROMOTE["steps"][2]
    assert take["uses"].startswith(DOWNLOAD)
    # No run-id: the plan can only come from this run.
    assert set(take["with"]) == {"name", "path"}
    assert take["with"]["name"] == "promotion-plan"


def test_the_token_may_only_write_contents_of_the_service() -> None:
    assert PROMOTE["environment"] == "release"
    assert PROMOTE["permissions"] == {"contents": "read"}
    assert TEXT.count("secrets.") == 2
    mint = PROMOTE["steps"][3]
    assert mint["with"] == {
        "client-id": "${{ vars.RELEASE_APP_CLIENT_ID }}",
        "private-key": "${{ secrets.RELEASE_APP_PRIVATE_KEY }}",
        "owner": "VilnaCRM-Org",
        "repositories": "website",
        "permission-contents": "write",
        "permission-issues": "read",
    }
    for item in PROMOTE["steps"]:
        for word in ("pip ", "uv ", "curl", "npm", "docker", "cosign"):
            assert word not in item.get("run", "")


def test_the_state_comes_only_from_the_located_run() -> None:
    names = [item.get("id") for item in STEPS]
    assert names.index("locate") < names.index("select")
    take, store = step(DOWNLOAD), step(UPLOAD, "promotion-state-website")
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
    assert store["with"]["name"] == "promotion-state-website"
    assert store["with"]["path"] == "${{ runner.temp }}/after/state.json"
    # A refusal must not cost the soak.
    assert store["if"] == "${{ always() }}"


def test_values_reach_scripts_only_through_the_environment() -> None:
    for item in [item for job in JOBS.values() for item in job.get("steps", [])]:
        assert "${{" not in item.get("run", "")


def test_the_cosign_pin_equals_the_pin_file() -> None:
    pins = yaml.safe_load((ROOT / "platform/versions.yaml").read_text())
    cosign = pins["tools"]["cosign"]
    assert SELECT["env"]["COSIGN_VERSION"] == cosign["version"]
    assert SELECT["env"]["COSIGN_SHA256"] == cosign["sha256"]["linux-amd64"]


def test_main_is_checked_out_with_history_for_the_signer_list() -> None:
    # A waiting job would otherwise use the lists of trust from the start of its run.
    assert STEPS[0]["with"] == {
        "ref": "refs/heads/main",
        "fetch-depth": 0,
        "persist-credentials": False,
    }


# The watch

GUARDED = "always() && needs.dispatch-guard.result == 'success'"


def test_prod_is_watched_whatever_happened_to_the_promotion() -> None:
    job = JOBS["watch"]
    assert job["needs"] == ["dispatch-guard", "promote"]
    # `always()`: after a failed, cancelled or skipped promotion too. The switch off
    # stops promotions only; without any value nothing was ever deployed.
    assert job["if"] == (
        f"{GUARDED} && vars.PROMOTION_AUTOMATION_ENABLED != '' "
        f"&& github.ref == 'refs/heads/main' && {SAME_ACTOR}"
    )
    # It takes nothing from the other jobs.
    assert "needs." not in str(job["steps"])
    assert "environment" not in job and "secrets." not in str(job)
    assert job["permissions"] == {"contents": "read"}
    assert pw.LIMIT < job["timeout-minutes"] * 60
    assert job["concurrency"] == {"group": "watch-prod", "cancel-in-progress": False}


def test_every_job_uses_the_code_of_main_of_today() -> None:
    # A plan of one job is read by the next one, so all of them take the same code.
    for name in ("promote", "watch", "settle"):
        checkout = JOBS[name]["steps"][0]
        assert checkout["with"] == {
            "ref": "refs/heads/main",
            "persist-credentials": False,
        }


def test_every_verdict_is_settled_with_the_key() -> None:
    job = JOBS["settle"]
    assert job["needs"] == ["dispatch-guard", "watch"]
    assert job["if"] == (
        f"{GUARDED} && needs.watch.outputs.verdict != '' && {SAME_ACTOR}"
    )
    for name in ("commit", "verdict"):
        output = JOBS["watch"]["outputs"][name]
        assert output == f"${{{{ steps.watch.outputs.{name} }}}}"
        value = job["steps"][-1]["env"][name.upper()]
        assert value == f"${{{{ needs.watch.outputs.{name} }}}}"
    assert job["environment"] == "release"
    assert job["permissions"] == {"contents": "read"}
    mint = PROMOTE["steps"][3]
    want = {**mint["with"], "permission-issues": "write"}
    assert job["steps"][2] == {**mint, "with": want}
    assert job["steps"][:2] == PROMOTE["steps"][:2] and len(job["steps"]) == 4


# The rollback

ROLLBACK_TEXT = (ROOT / ".github/workflows/service-rollback.yml").read_text()
ROLLBACK: dict[Any, Any] = yaml.safe_load(ROLLBACK_TEXT)


def test_only_a_maintainer_starts_a_rollback() -> None:
    assert set(ROLLBACK[True]) == {"workflow_dispatch"}
    assert set(ROLLBACK["jobs"]) == {"dispatch-guard", "rollback"}
    # The same guard, without the condition for a start by the end of `release-pr.yml`.
    guard = {key: value for key, value in JOBS["dispatch-guard"].items() if key != "if"}
    assert ROLLBACK["jobs"]["dispatch-guard"] == guard
    job = ROLLBACK["jobs"]["rollback"]
    assert job["needs"] == "dispatch-guard"
    assert job["if"] == f"github.ref == 'refs/heads/main' && {SAME_ACTOR}"
    assert ROLLBACK["permissions"] == {} and job["permissions"] == {"contents": "read"}
    assert job["environment"] == "release"


def test_no_stop_and_no_waiting_promotion_blocks_a_rollback() -> None:
    job = ROLLBACK["jobs"]["rollback"]
    assert "vars.PROMOTION" not in str(job)
    assert job["concurrency"]["group"] != PROMOTE["concurrency"]["group"]
    assert job["concurrency"]["cancel-in-progress"] is False


def test_the_rollback_uses_the_same_steps_as_the_promotion() -> None:
    steps = ROLLBACK["jobs"]["rollback"]["steps"]
    promote = PROMOTE["steps"]
    assert steps[:2] == promote[:2]
    mint = dict(promote[3]["with"])
    del mint["permission-issues"]
    assert steps[2] == {**promote[3], "with": mint}
    assert ROLLBACK_TEXT.count("secrets.") == 1
    last = steps[3]
    assert last["env"]["TAG"] == "${{ inputs.tag }}"
    assert '--tag "$TAG"' in last["run"] and "${{" not in last["run"]
    assert len(steps) == 4
