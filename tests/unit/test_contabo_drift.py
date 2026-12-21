"""Unit tests for the drift and idempotence helper (issues 707 and 770).

Every input is a small in-memory document written to ``tmp_path``; nothing
reaches the network and no value of any property is ever asserted to appear
in a report.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import contabo_drift as drift  # noqa: E402
import contabo_stack as stack  # noqa: E402

INSTANCE_TYPE = "contabo:index/instance:Instance"
FIREWALL_TYPE = "contabo:index/firewall:Firewall"
URN = "urn:pulumi:test::contabo-clusters::"
RUN_URL = "https://github.com/example/repo/actions/runs/42"
NOW = "2026-12-21T02:00:00Z"
SECRET_VALUE = "s3cr3t-value-must-never-appear"


def _step(name: str, op: str = "same", **extra: Any) -> dict[str, Any]:
    """Build one preview step for a contabo resource."""
    urn = f"{URN}{INSTANCE_TYPE}::{name}"
    state = {"urn": urn, "type": INSTANCE_TYPE, "inputs": {}, "outputs": {}}
    return {"op": op, "urn": urn, "newState": state, **extra}


def _preview(*steps: dict[str, Any]) -> dict[str, Any]:
    """Wrap steps as ``pulumi preview --json`` output."""
    return {"steps": list(steps), "changeSummary": {}}


def _write(path: Path, document: object) -> Path:
    """Write a JSON document and return its path."""
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _analyse(
    tmp_path: Path, document: object | None, status: int = 0, env: str = "test"
) -> tuple[int, dict[str, Any]]:
    """Run ``analyse`` and return the exit code and the report."""
    preview = tmp_path / "preview.json"
    if document is not None:
        _write(preview, document)
    output = tmp_path / "report.json"
    code = drift.main(
        [
            "analyse",
            "--preview",
            str(preview),
            "--environment",
            env,
            "--pulumi-status",
            str(status),
            "--output",
            str(output),
        ]
    )
    return code, json.loads(output.read_text(encoding="utf-8"))


# ----------------------------------------------------------------------- matrix


def test_matrix_equals_the_scope_map(capsys: pytest.CaptureFixture[str]) -> None:
    """FR-1: the nightly matrix is built from ENVIRONMENT_STACKS."""
    assert drift.main(["matrix"]) == drift.EXIT_OK
    matrix = json.loads(capsys.readouterr().out)
    assert {
        leg["environment"]: leg["stack"] for leg in matrix["include"]
    } == stack.ENVIRONMENT_STACKS
    assert len(matrix["include"]) == len(stack.ENVIRONMENT_STACKS)


# ---------------------------------------------------------------------- analyse


def test_clean_preview_is_clean(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only ``same`` steps and an unchanged refresh step: no drift."""
    unchanged = _step("main-1", "refresh", oldState={"outputs": {"a": 1}})
    unchanged["newState"] = {"outputs": {"a": 1}, "inputs": {}}
    code, report = _analyse(tmp_path, _preview(_step("main-1"), unchanged))
    assert code == drift.EXIT_OK
    assert report == {
        "environment": "test",
        "stack": "rehearsal",
        "status": "clean",
        "changes": [],
        "pulumi_status": 0,
        "diagnostics_count": 0,
        "diagnostics_urns": [],
    }
    assert "test is clean" in capsys.readouterr().out


def test_seeded_drift_is_named_without_any_value(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An update, a changed refresh and a reordered firewall rule are named."""
    update = _step(
        "main-1",
        "update",
        detailedDiff={"displayName": {"kind": "update"}, "sshKeys[0]": {}},
    )
    refreshed = _step("main-2", "refresh")
    refreshed["oldState"] = {
        "inputs": {"region": "EU"},
        "outputs": {"status": "running", "rootPassword": SECRET_VALUE, "same": 1},
    }
    refreshed["newState"] = {
        "inputs": {"region": "EU"},
        "outputs": {"status": "stopped", "rootPassword": "other", "same": 1},
    }
    firewall_urn = f"{URN}{FIREWALL_TYPE}::fw"
    reordered = {
        "op": "update",
        "urn": firewall_urn,
        "newState": {"type": FIREWALL_TYPE},
        "diffs": ["rules"],
        "detailedDiff": {"rules[1]": {"kind": "update"}, "rules[0]": {"kind": "u"}},
    }
    code, report = _analyse(tmp_path, _preview(update, refreshed, reordered))
    assert code == drift.EXIT_FINDINGS
    assert report["status"] == "drift"
    by_urn = {change["urn"]: change for change in report["changes"]}
    assert by_urn[firewall_urn]["kind"] == "pending"
    assert by_urn[update["urn"]]["kind"] == "pending"
    assert by_urn[refreshed["urn"]]["kind"] == "drift"
    assert by_urn[firewall_urn]["properties"] == ["rules"]
    assert by_urn[firewall_urn]["type"] == FIREWALL_TYPE
    assert by_urn[update["urn"]]["properties"] == ["displayName", "sshKeys"]
    assert by_urn[update["urn"]]["op"] == "update"
    assert by_urn[refreshed["urn"]]["properties"] == ["rootPassword", "status"]
    assert by_urn[refreshed["urn"]]["op"] == "refresh"
    assert [c["urn"] for c in report["changes"]] == sorted(by_urn)
    text = json.dumps(report) + capsys.readouterr().out
    assert SECRET_VALUE not in text
    assert "stopped" not in text


def test_refresh_reports_a_resource_that_vanishes_or_appears() -> None:
    """A refresh with one missing side is a change even with no property."""
    gone = {"op": "refresh", "urn": "urn:x", "oldState": {"type": "t:a:b"}}
    appeared = {"op": "refresh", "urn": "urn:y", "newState": {"type": "t:a:b"}}
    assert drift.step_change(gone) == {
        "urn": "urn:x",
        "type": "t:a:b",
        "op": "refresh",
        "kind": "drift",
        "properties": [],
    }
    assert drift.step_change(appeared) is not None
    assert drift.step_change({"op": "refresh", "urn": "urn:z"}) is None


def test_any_other_op_is_a_change_and_unknown_ops_are_named() -> None:
    """Replace, delete, create and a step without an op all count."""
    for op in ("create", "delete", "replace", "read", "create-replacement"):
        change = drift.step_change({"op": op, "urn": "urn:a"})
        assert change is not None
        assert change["op"] == op
        assert change["type"] == drift.UNKNOWN_TYPE
    unnamed = drift.step_change({"urn": "urn:a"})
    assert unnamed is not None
    assert unnamed["op"] == drift.UNKNOWN_OP
    assert drift.step_change({"op": 7, "urn": "urn:a"}) is not None


def test_pulumi_error_without_changes_is_failed(tmp_path: Path) -> None:
    """A non-zero Pulumi exit with nothing to explain it is a failure."""
    code, report = _analyse(tmp_path, _preview(_step("main-1")), status=255)
    assert code == drift.EXIT_FINDINGS
    assert report["status"] == "failed"
    assert report["pulumi_status"] == 255


def test_changes_win_over_a_pulumi_status(tmp_path: Path) -> None:
    """--expect-no-changes exits non-zero on changes; the changes are the cause."""
    code, report = _analyse(
        tmp_path, _preview(_step("main-1", "update", diffs=["region"])), status=2
    )
    assert code == drift.EXIT_FINDINGS
    assert report["status"] == "pending"
    assert report["pulumi_status"] == 2


def test_a_plan_step_after_a_refresh_change_of_the_same_urn_is_drift(
    tmp_path: Path,
) -> None:
    """A URN whose refresh changed state is drift in every one of its steps."""
    refreshed = _step("main-1", "refresh")
    refreshed["oldState"] = {"outputs": {"status": "running"}}
    refreshed["newState"] = {"outputs": {"status": "stopped"}}
    update = _step("main-1", "update", diffs=["displayName"])
    other = _step("main-2", "update", diffs=["displayName"])
    _code, report = _analyse(tmp_path, _preview(refreshed, update, other))
    assert report["status"] == "drift"
    kinds = {(c["urn"], c["op"]): c["kind"] for c in report["changes"]}
    assert kinds[(update["urn"], "update")] == "drift"
    assert kinds[(update["urn"], "refresh")] == "drift"
    assert kinds[(other["urn"], "update")] == "pending"


def test_a_plan_only_difference_is_pending(tmp_path: Path) -> None:
    """A plan step with no refresh change is pending and keeps the run red."""
    code, report = _analyse(
        tmp_path, _preview(_step("a", "update", diffs=["region"])), status=0
    )
    assert (code, report["status"]) == (drift.EXIT_FINDINGS, "pending")


def test_refresh_of_ignored_instance_properties_is_not_drift(tmp_path: Path) -> None:
    """A reinstall property changed on an Instance by the refresh is clean."""
    for name in drift.guard.IGNORED_PROPERTIES:
        step = _step("main-1", "refresh")
        step["oldState"] = {"type": INSTANCE_TYPE, "inputs": {name: "a"}}
        step["newState"] = {
            "type": INSTANCE_TYPE,
            "inputs": {name: "b"},
            "outputs": {name: "b"},
        }
        code, report = _analyse(tmp_path, _preview(step))
        assert (code, report["status"]) == (drift.EXIT_OK, "clean"), name
    other = _step("fw", "refresh")
    other["oldState"] = {"type": FIREWALL_TYPE, "inputs": {"imageId": "a"}}
    other["newState"] = {"type": FIREWALL_TYPE, "inputs": {"imageId": "b"}}
    assert _analyse(tmp_path, _preview(other))[1]["status"] == "drift"
    mixed = _step("main-1", "refresh")
    mixed["oldState"] = {
        "type": INSTANCE_TYPE,
        "outputs": {"imageId": "a", "status": "x"},
    }
    mixed["newState"] = {
        "type": INSTANCE_TYPE,
        "outputs": {"imageId": "b", "status": "y"},
    }
    report = _analyse(tmp_path, _preview(mixed))[1]
    assert report["changes"][0]["properties"] == ["status"]


def test_diagnostics_are_logged_scrubbed_and_never_stored(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A diagnostics-only document is failed; messages reach only the log."""
    monkeypatch.setenv("CNTB_OAUTH2_PASS", SECRET_VALUE)
    diagnostics = [
        {"severity": "error", "message": "boom @team | " + "x" * 700, "urn": "urn:a"},
        {"severity": "error", "message": f"leaked {SECRET_VALUE}"},
        {"severity": "warning", "message": "only a warning"},
        "not a mapping",
    ]
    diagnostics += [{"severity": "error", "message": f"extra {n}"} for n in range(25)]
    code, report = _analyse(tmp_path, {"diagnostics": diagnostics})
    out = capsys.readouterr().out
    assert code == drift.EXIT_FINDINGS
    assert report["status"] == "failed"
    assert report["diagnostics_count"] == 27
    assert report["diagnostics_urns"] == ["urn:a"]
    text = json.dumps(report)
    assert "boom" not in text
    assert SECRET_VALUE not in out
    assert "only a warning" not in out
    lines = [line for line in out.splitlines() if line.startswith("  ! ")]
    assert len(lines) == drift.MAX_DIAGNOSTICS
    assert "&#64;team" in lines[0]
    assert len(lines[0]) <= len("  ! ") + drift.MAX_DIAGNOSTIC_CHARS


@pytest.mark.parametrize("document", [None, "not-json", [], {"steps": "x"}])
def test_missing_or_malformed_preview_is_failed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], document: object
) -> None:
    """A missing, non-JSON or non-preview input yields a failed report."""
    preview = tmp_path / "preview.json"
    if isinstance(document, str):
        preview.write_text(document, encoding="utf-8")
        document = None
    code, report = _analyse(tmp_path, document)
    assert code == drift.EXIT_FINDINGS
    assert report["status"] == "failed"
    assert report["changes"] == []
    assert "not readable" in capsys.readouterr().out


def test_report_is_deterministic_and_sorted(tmp_path: Path) -> None:
    """Step order in the preview does not change the report bytes."""
    first = _step("b", "update", diffs=["region"])
    second = _step("a", "update", diffs=["region"])
    _analyse(tmp_path, _preview(first, second))
    one = (tmp_path / "report.json").read_text(encoding="utf-8")
    _analyse(tmp_path, _preview(second, first))
    assert (tmp_path / "report.json").read_text(encoding="utf-8") == one
    assert [c["urn"] for c in json.loads(one)["changes"]] == sorted(
        [first["urn"], second["urn"]]
    )


def test_analyse_rejects_an_unknown_environment(tmp_path: Path) -> None:
    """argparse refuses an environment outside the scope map."""
    with pytest.raises(SystemExit) as raised:
        drift.main(
            [
                "analyse",
                "--preview",
                str(tmp_path / "p"),
                "--environment",
                "staging",
                "--output",
                str(tmp_path / "o"),
            ]
        )
    assert raised.value.code == drift.EXIT_REFUSED


# ------------------------------------------------------------------- issue body


def _report(status: str = "drift", changes: object = None) -> dict[str, Any]:
    """Build a report document."""
    return {
        "environment": "test",
        "stack": "rehearsal",
        "status": status,
        "changes": [] if changes is None else changes,
        "pulumi_status": 2,
    }


def _body(tmp_path: Path, document: object, *extra: str) -> tuple[int, str, str]:
    """Run ``issue-body`` on a document; return code, stdout and stderr text."""
    path = _write(tmp_path / "doc.json", document)
    return _run_cli(["issue-body", "--report", str(path), *extra])


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    """Run main and return its exit code and captured output."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = drift.main(argv)
    return code, out.getvalue(), err.getvalue()


def test_issue_body_escapes_every_value(tmp_path: Path) -> None:
    """A pipe or @mention in a URN, type or property never reaches Markdown raw."""
    change = {
        "urn": "urn:pulumi:test::p::t::a|b @maintainer <b>`x`</b>\nnext",
        "type": "t:a|b",
        "op": "update",
        "properties": ["na|me", "@team"],
    }
    code, body, _err = _body(tmp_path, _report(changes=[change]), "--run-url", RUN_URL)
    assert code == drift.EXIT_OK
    assert "@maintainer" not in body
    assert "@team" not in body
    assert "&#64;maintainer" in body
    assert "a&#124;b" in body
    assert "<b>" not in body
    assert "\nnext" not in body
    assert "| Resource | Type | Operation | Kind | Changed properties |" in body
    row = next(line for line in body.splitlines() if "maintainer" in line)
    assert row.count("|") == 6
    assert RUN_URL in body
    assert "Property names only" in body


def test_issue_body_failed_and_clean_texts(tmp_path: Path) -> None:
    """A failed report explains itself; a clean one says no drift."""
    _code, failed, _err = _body(tmp_path, _report("failed"), "--run-url", RUN_URL)
    assert "could not prove" in failed
    assert "| Resource |" not in failed
    _code, clean, _err = _body(tmp_path, _report("clean"), "--run-url", RUN_URL)
    assert "No drift." in clean
    placeholder = {**_report("failed"), "reason": "ended @early"}
    _code, text, _err = _body(tmp_path, placeholder, "--run-url", RUN_URL)
    assert "Reason: ended &#64;early" in text
    _code, pending, _err = _body(tmp_path, _report("pending"), "--run-url", RUN_URL)
    assert "does not block a prod up" in pending


def test_issue_body_truncates_a_long_table(tmp_path: Path) -> None:
    """Rows beyond the cap are counted, not rendered."""
    changes = [
        {"urn": f"urn:{n}", "type": "t", "op": "update", "properties": []}
        for n in range(drift.MAX_TABLE_ROWS + 3)
    ]
    _code, body, _err = _body(tmp_path, _report(changes=changes), "--run-url", RUN_URL)
    assert "3 more changes not shown." in body
    assert body.count("| urn:") == drift.MAX_TABLE_ROWS
    assert "| - |" in body  # a change with no property names


@pytest.mark.parametrize(
    "document",
    [
        [],
        {"status": "weird", "environment": "test", "changes": []},
        {"status": "drift", "environment": "nope", "changes": []},
        {"status": "drift", "environment": "test", "changes": "x"},
        {"status": "drift", "environment": "test", "changes": ["x"]},
        {
            "status": "drift",
            "environment": "test",
            "changes": [{"urn": "u", "properties": "x"}],
        },
    ],
)
def test_issue_body_refuses_a_malformed_report(
    tmp_path: Path, document: object
) -> None:
    """A report that does not match the schema exits 2."""
    code, body, err = _body(tmp_path, document, "--run-url", RUN_URL)
    assert code == drift.EXIT_REFUSED
    assert body == ""
    assert "refused" in err


def test_issue_body_refuses_a_missing_file_and_a_bad_url(tmp_path: Path) -> None:
    """A missing report or a non-https run URL exits 2."""
    code, _out, _err = _run_cli(
        ["issue-body", "--report", str(tmp_path / "none"), "--run-url", RUN_URL]
    )
    assert code == drift.EXIT_REFUSED
    code, _out, err = _body(tmp_path, _report(), "--run-url", "javascript:x")
    assert code == drift.EXIT_REFUSED
    assert "https://" in err


def test_gap_body_escapes_and_validates(tmp_path: Path) -> None:
    """The gap issue body lists escaped reasons and the previous run."""
    gap = {
        "gap": True,
        "reasons": ["late @someone | now"],
        "previous_run_id": 7,
        "previous_created_at": "2026-12-19T01:43:00Z",
        "previous_conclusion": "cancelled",
    }
    code, body, _err = _body(tmp_path, gap, "--run-url", RUN_URL, "--kind", "gap")
    assert code == drift.EXIT_OK
    assert "@someone" not in body
    assert "&#64;someone" in body
    assert "Previous scheduled run: 7" in body
    code, _out, err = _body(
        tmp_path, {"reasons": "x"}, "--run-url", RUN_URL, "--kind", "gap"
    )
    assert code == drift.EXIT_REFUSED
    assert "reasons" in err


# -------------------------------------------------------------------------- gap


def _run(
    run_id: int, created: str, conclusion: str | None = "success"
) -> dict[str, Any]:
    """Build one workflow run object."""
    return {"id": run_id, "created_at": created, "conclusion": conclusion}


def _gap(
    tmp_path: Path, runs: object, current: str = "99", extra: tuple[str, ...] = ()
) -> tuple[int, dict[str, Any], str]:
    """Run ``gap`` and return code, JSON finding and stderr."""
    path = _write(tmp_path / "runs.json", runs)
    code, out, err = _run_cli(
        [
            "gap",
            "--runs",
            str(path),
            "--current-run-id",
            current,
            "--now",
            NOW,
            *extra,
        ]
    )
    return code, (json.loads(out) if out else {}), err


def test_first_ever_run_is_not_a_gap(tmp_path: Path) -> None:
    """No earlier scheduled run, or only the current one, is fine."""
    code, finding, _err = _gap(tmp_path, {"workflow_runs": []})
    assert (code, finding["gap"]) == (drift.EXIT_OK, False)
    code, finding, _err = _gap(
        tmp_path, {"workflow_runs": [_run(99, "2026-12-21T01:43:00Z", None)]}
    )
    assert (code, finding["gap"]) == (drift.EXIT_OK, False)
    assert finding["previous_run_id"] is None


def test_recent_successful_or_failed_previous_run_is_not_a_gap(
    tmp_path: Path,
) -> None:
    """A failed or timed-out run is the drift issue's business, not a gap."""
    for conclusion in ("success", "failure", "timed_out", None):
        runs = [_run(99, "2026-12-21T01:43:00Z", None)]
        runs.append(_run(98, "2026-12-20T01:43:00Z", conclusion))
        code, finding, _err = _gap(tmp_path, runs)
        assert code == drift.EXIT_OK, conclusion
        assert finding["previous_run_id"] == 98


def test_the_latest_earlier_run_decides(tmp_path: Path) -> None:
    """An old cancelled run does not matter when a newer one succeeded."""
    runs = [
        _run(1, "2026-12-10T01:43:00Z", "cancelled"),
        _run(98, "2026-12-20T01:43:00Z", "success"),
        _run(99, "2026-12-21T01:43:00Z", None),
    ]
    code, finding, _err = _gap(tmp_path, runs)
    assert code == drift.EXIT_OK
    assert finding["previous_run_id"] == 98


@pytest.mark.parametrize(
    "conclusion", ["cancelled", "skipped", "startup_failure", "stale"]
)
def test_unfinished_previous_conclusions_are_gaps(
    tmp_path: Path, conclusion: str
) -> None:
    """Cancelled, skipped, startup_failure and stale runs are gaps."""
    runs = [_run(98, "2026-12-20T01:43:00Z", conclusion)]
    code, finding, _err = _gap(tmp_path, runs)
    assert code == drift.EXIT_FINDINGS
    assert finding["gap"] is True
    assert finding["previous_conclusion"] == conclusion
    assert conclusion in finding["reasons"][0]


def test_an_old_previous_run_is_a_gap_and_the_limit_is_configurable(
    tmp_path: Path,
) -> None:
    """Older than --max-gap-hours is a gap; the plain list shape works too."""
    runs = [_run(98, "2026-12-19T01:43:00Z")]
    code, finding, _err = _gap(tmp_path, runs)
    assert code == drift.EXIT_FINDINGS
    assert "over the 26 hour limit" in finding["reasons"][0]
    code, finding, _err = _gap(tmp_path, runs, extra=("--max-gap-hours", "72"))
    assert code == drift.EXIT_OK
    assert finding["max_gap_hours"] == 72


def test_gap_age_is_measured_from_the_current_runs_created_at(tmp_path: Path) -> None:
    """A late start of this run is not a gap; the wall clock is the fallback."""
    runs = [
        _run(98, "2026-12-20T01:43:00Z"),
        _run(99, "2026-12-21T02:30:00Z", None),
    ]
    # 49 hours old against the wall clock NOW would be fine, but is measured
    # from the current run: 24.8 hours.
    code, finding, _err = _gap(tmp_path, runs, extra=("--max-gap-hours", "25"))
    assert (code, finding["gap"]) == (drift.EXIT_OK, False)
    code, finding, _err = _gap(tmp_path, runs, extra=("--max-gap-hours", "24"))
    assert code == drift.EXIT_FINDINGS
    assert "24.8 hours old" in finding["reasons"][0]
    # Not in the response: --now is the reference (24.3 hours here).
    code, finding, _err = _gap(
        tmp_path, [_run(98, "2026-12-20T01:43:00Z")], extra=("--max-gap-hours", "24")
    )
    assert code == drift.EXIT_FINDINGS
    assert "24.3 hours old" in finding["reasons"][0]


def test_a_run_can_be_both_cancelled_and_old(tmp_path: Path) -> None:
    """Both reasons are listed."""
    code, finding, _err = _gap(
        tmp_path, [_run(98, "2026-12-01T01:43:00Z", "cancelled")]
    )
    assert code == drift.EXIT_FINDINGS
    assert len(finding["reasons"]) == 2


@pytest.mark.parametrize(
    "runs",
    [
        "x",
        {"workflow_runs": "x"},
        {"workflow_runs": [1]},
        [{"id": 1, "created_at": "garbage"}],
        [{"id": 1, "created_at": "2026-12-20T01:43:00"}],
        [{"id": 1}],
    ],
)
def test_gap_refuses_malformed_runs(tmp_path: Path, runs: object) -> None:
    """A malformed runs document or timestamp exits 2."""
    code, _finding, err = _gap(tmp_path, runs)
    assert code == drift.EXIT_REFUSED
    assert "refused" in err


def test_gap_refuses_a_bad_now_and_a_bad_limit(tmp_path: Path) -> None:
    """A naive or malformed --now exits 2; a non-positive limit is rejected."""
    path = _write(tmp_path / "runs.json", [])
    for now in ("yesterday", "2026-12-21T02:00:00"):
        code, _out, err = _run_cli(
            ["gap", "--runs", str(path), "--current-run-id", "1", "--now", now]
        )
        assert code == drift.EXIT_REFUSED
        assert "--now" in err
    for limit in ("0", "-1", "abc"):
        with pytest.raises(SystemExit) as raised:
            drift.main(
                [
                    "gap",
                    "--runs",
                    str(path),
                    "--current-run-id",
                    "1",
                    "--now",
                    NOW,
                    "--max-gap-hours",
                    limit,
                ]
            )
        assert raised.value.code == drift.EXIT_REFUSED


def test_positive_hours_parses_numbers() -> None:
    """The argparse type accepts a positive float."""
    assert drift._positive_hours("1.5") == 1.5
    with pytest.raises(argparse.ArgumentTypeError):
        drift._positive_hours("0")


# -------------------------------------------------------------------- prod block


def _issue(number: object, labels: object, state: object = "OPEN") -> dict[str, Any]:
    """Build one ``gh issue list --json number,labels,state`` entry."""
    return {"number": number, "labels": labels, "state": state}


def _block(tmp_path: Path, issues: object) -> tuple[int, str, str]:
    """Run ``prod-block`` on a document."""
    path = _write(tmp_path / "issues.json", issues)
    return _run_cli(["prod-block", "--issues", str(path)])


def test_prod_block_passes_without_a_test_drift_issue(tmp_path: Path) -> None:
    """No issue, or only other labels, lets prod continue."""
    code, out, _err = _block(tmp_path, [])
    assert code == drift.EXIT_OK
    assert "may continue" in out
    other = [_issue(1, [{"name": "contabo-drift-prod"}, {"name": "bug"}])]
    assert _block(tmp_path, other)[0] == drift.EXIT_OK


def test_prod_block_refuses_an_open_test_drift_issue(tmp_path: Path) -> None:
    """Open issues with the label block and are numbered in order."""
    issues = [
        _issue(12, [{"name": "contabo-drift"}, {"name": "contabo-drift-test"}]),
        _issue(5, ["contabo-drift-test"], "open"),
        _issue(7, [{"name": "contabo-drift-test"}], "CLOSED"),
    ]
    code, out, _err = _block(tmp_path, issues)
    assert code == drift.EXIT_FINDINGS
    assert "#5, #12" in out
    assert "#7" not in out


@pytest.mark.parametrize(
    "issues",
    [
        {"number": 1},
        ["x"],
        [_issue("1", [])],
        [_issue(True, [])],
        [_issue(1, [], None)],
        [_issue(1, "x")],
        [_issue(1, [3])],
        [_issue(1, [{"name": 3}])],
    ],
)
def test_prod_block_fails_closed_on_malformed_input(
    tmp_path: Path, issues: object
) -> None:
    """Malformed input exits 2, never 0."""
    code, _out, err = _block(tmp_path, issues)
    assert code == drift.EXIT_REFUSED
    assert "refused" in err


def test_prod_block_refuses_a_missing_file(tmp_path: Path) -> None:
    """A missing issue list exits 2."""
    code, _out, _err = _run_cli(["prod-block", "--issues", str(tmp_path / "none")])
    assert code == drift.EXIT_REFUSED


def test_label_constant_matches_the_workflow_contract() -> None:
    """The label the workflow applies is the label the block reads."""
    assert drift.TEST_DRIFT_LABEL == "contabo-drift-test"
