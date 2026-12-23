"""Unit tests for the drift and idempotence helper (issues 707 and 770).

Every input is a small in-memory document written to ``tmp_path``; nothing
reaches the network and no value of any property is ever asserted to appear
in a report.
"""

from __future__ import annotations

import argparse
import contextlib
import fnmatch
import io
import json
import re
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


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "contabo_drift"
DYNAMIC = "pulumi-python:dynamic:Resource"


def _fixture(name: str) -> dict[str, Any]:
    """Load a trimmed real ``pulumi preview --refresh --json`` capture."""
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def _by_urn(report: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    """Index the changes of a report by (resource name, op)."""
    return {(c["urn"].rsplit("::", 1)[-1], c["op"]): c for c in report["changes"]}


def _refreshed(
    old: dict[str, Any], new: dict[str, Any], type_token: str = INSTANCE_TYPE
) -> list[dict[str, Any]]:
    """Build real-shape steps: a refresh (pre-refresh state twice), then a
    ``same`` step whose oldState is the refreshed state."""
    urn = f"{URN}{type_token}::n"

    def state(values: dict[str, Any]) -> dict[str, Any]:
        return {"urn": urn, "type": type_token, "created": "t", **values}

    return [
        {"op": "refresh", "urn": urn, "oldState": state(old), "newState": state(old)},
        {"op": "same", "urn": urn, "oldState": state(new), "newState": state(new)},
    ]


def test_real_clean_capture_is_clean(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A: refresh then same for every URN is clean."""
    code, report = _analyse(tmp_path, _fixture("a"))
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


def test_real_out_of_band_capture_is_drift_with_names_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """B: an output of ``a`` and a status of ``b`` changed after the refresh."""
    code, report = _analyse(tmp_path, _fixture("b"), status=2)
    assert code == drift.EXIT_FINDINGS
    assert report["status"] == "drift"
    changes = _by_urn(report)
    assert changes[("a", "refresh")]["properties"] == ["size"]
    assert changes[("a", "refresh")]["kind"] == "drift"
    assert changes[("a", "update")]["kind"] == "drift"
    assert changes[("b", "refresh")]["properties"] == ["status"]
    assert changes[("b", "refresh")]["type"] == DYNAMIC
    assert [c["urn"] for c in report["changes"]] == sorted(
        c["urn"] for c in report["changes"]
    )
    text = json.dumps(report) + capsys.readouterr().out
    assert "stopped" not in text
    assert "running" not in text


def test_real_code_only_capture_is_pending(tmp_path: Path) -> None:
    """C: only the program changed; the refresh found nothing."""
    code, report = _analyse(tmp_path, _fixture("c"), status=2)
    assert code == drift.EXIT_FINDINGS
    assert report["status"] == "pending"
    assert [c["kind"] for c in report["changes"]] == ["pending"]
    assert report["changes"][0]["op"] == "update"


def test_real_program_error_capture_is_failed_and_keeps_its_changes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """E: a preview that died after the refresh steps is failed."""
    code, report = _analyse(tmp_path, _fixture("e"), status=255)
    assert code == drift.EXIT_FINDINGS
    assert report["status"] == "failed"
    assert report["diagnostics_count"] == 2
    assert report["diagnostics_urns"] == [f"urn:pulumi:dev::driftexp::{DYNAMIC}::b"]
    assert "Preview failed" not in json.dumps(report)
    assert "Preview failed" in capsys.readouterr().out


def test_real_error_with_changes_is_failed_and_lists_them(tmp_path: Path) -> None:
    """F: an error diagnostic beats a pending change; the change stays listed."""
    code, report = _analyse(tmp_path, _fixture("f"), status=1)
    assert code == drift.EXIT_FINDINGS
    assert report["status"] == "failed"
    assert report["changes"]
    assert {c["kind"] for c in report["changes"]} == {"pending"}


def test_a_resource_missing_after_the_refresh_is_drift(tmp_path: Path) -> None:
    """A refresh followed by a create of the same URN means it vanished."""
    steps = _refreshed({"outputs": {"a": 1}}, {"outputs": {"a": 1}})
    steps[1] = {"op": "create", "urn": steps[1]["urn"], "newState": {"type": "t"}}
    code, report = _analyse(tmp_path, _preview(*steps))
    assert code == drift.EXIT_FINDINGS
    assert report["status"] == "drift"
    assert _by_urn(report)[("n", "refresh")]["properties"] == []
    assert _by_urn(report)[("n", "create")]["kind"] == "drift"


def test_refresh_without_a_following_step_compares_its_own_states() -> None:
    """The fallback: a refresh whose old and new state differ, or a side missing."""
    changed = {
        "op": "refresh",
        "urn": "urn:x",
        "oldState": {"outputs": {"s": 1}},
        "newState": {"outputs": {"s": 2}},
    }
    assert drift.step_change(changed)["properties"] == ["s"]  # type: ignore[index]
    gone = {"op": "refresh", "urn": "urn:x", "oldState": {"type": "t:a:b"}}
    appeared = {"op": "refresh", "urn": "urn:y", "newState": {"type": "t:a:b"}}
    assert drift.step_change(gone)["properties"] == []  # type: ignore[index]
    assert drift.step_change(appeared) is not None
    assert drift.step_change({"op": "refresh", "urn": "urn:z"}) is None
    no_state = {"op": "update", "urn": "urn:u"}
    assert drift.step_change({"op": "refresh", "urn": "urn:u"}, no_state) is None


def test_a_reordered_firewall_rule_list_is_named(tmp_path: Path) -> None:
    """A rules list reordered in the refreshed state is drift on ``rules``."""
    old = {"outputs": {"rules": [{"port": 22}, {"port": 80}], "name": "fw"}}
    new = {"outputs": {"rules": [{"port": 80}, {"port": 22}], "name": "fw"}}
    code, report = _analyse(
        tmp_path, _preview(*_refreshed(old, new, FIREWALL_TYPE)), status=2
    )
    assert code == drift.EXIT_FINDINGS
    assert report["status"] == "drift"
    assert report["changes"][0]["properties"] == ["rules"]
    assert report["changes"][0]["type"] == FIREWALL_TYPE


def test_refresh_of_ignored_instance_properties_is_not_drift(tmp_path: Path) -> None:
    """Only imageId (or any reinstall property) differing on an Instance is clean."""
    for name in drift.guard.IGNORED_PROPERTIES:
        steps = _refreshed({"inputs": {name: "a"}}, {"inputs": {name: "b"}})
        code, report = _analyse(tmp_path, _preview(*steps))
        assert (code, report["status"]) == (drift.EXIT_OK, "clean"), name
    steps = _refreshed({"outputs": {"imageId": "a"}}, {"outputs": {"imageId": "b"}})
    assert _analyse(tmp_path, _preview(*steps))[1]["status"] == "clean"
    other = _refreshed(
        {"inputs": {"imageId": "a"}}, {"inputs": {"imageId": "b"}}, FIREWALL_TYPE
    )
    assert _analyse(tmp_path, _preview(*other))[1]["status"] == "drift"
    mixed = _refreshed(
        {"outputs": {"imageId": "a", "status": "x"}},
        {"outputs": {"imageId": "b", "status": "y"}},
    )
    report = _analyse(tmp_path, _preview(*mixed))[1]
    assert report["changes"][0]["properties"] == ["status"]


def test_timestamps_are_not_compared(tmp_path: Path) -> None:
    """Only inputs and outputs count; created and modified differ per run."""
    steps = _refreshed({"outputs": {"a": 1}}, {"outputs": {"a": 1}})
    steps[1]["oldState"]["modified"] = "later"
    assert _analyse(tmp_path, _preview(*steps))[1]["status"] == "clean"


def test_any_other_op_is_a_change_and_unknown_ops_are_drift() -> None:
    """Known plan ops are pending; an unknown or missing op fails closed."""
    for op in ("create", "delete", "replace", "read", "create-replacement"):
        change = drift.step_change({"op": op, "urn": "urn:a"})
        assert change is not None
        assert (change["op"], change["kind"]) == (op, "pending")
        assert change["type"] == drift.UNKNOWN_TYPE
    unnamed = drift.step_change({"urn": "urn:a"})
    assert unnamed is not None
    assert (unnamed["op"], unnamed["kind"]) == (drift.UNKNOWN_OP, "drift")
    odd = drift.step_change({"op": "teleport", "urn": "urn:a"})
    assert odd is not None
    assert odd["kind"] == "drift"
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
    """A URN with refresh drift is drift in every step; others stay pending."""
    steps = _refreshed({"outputs": {"s": 1}}, {"outputs": {"s": 2}})
    steps[1]["op"] = "update"
    steps[1]["diffs"] = ["displayName"]
    other = _step("other", "update", diffs=["displayName"])
    _code, report = _analyse(tmp_path, _preview(*steps, other))
    assert report["status"] == "drift"
    kinds = {key: c["kind"] for key, c in _by_urn(report).items()}
    assert kinds == {
        ("n", "refresh"): "drift",
        ("n", "update"): "drift",
        ("other", "update"): "pending",
    }


def test_a_plan_only_difference_is_pending(tmp_path: Path) -> None:
    """A plan step with no refresh change is pending and keeps the run red."""
    code, report = _analyse(
        tmp_path, _preview(_step("a", "update", diffs=["region"])), status=0
    )
    assert (code, report["status"]) == (drift.EXIT_FINDINGS, "pending")


def test_diagnostics_are_logged_scrubbed_and_never_stored(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A diagnostics-only document is failed; messages reach only the log."""
    monkeypatch.setenv("CNTB_OAUTH2_PASS", SECRET_VALUE)
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "r2-secret-must-not-appear")
    monkeypatch.setenv("PULUMI_CONFIG_PASSPHRASE", "passphrase-must-not-appear")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "cf-token-must-not-appear")
    diagnostics = [
        {"severity": "error", "message": "boom @team | " + "x" * 700, "urn": "urn:a"},
        {"severity": "error", "message": f"leaked {SECRET_VALUE}"},
        {"severity": "error", "message": "r2-secret-must-not-appear"},
        {"severity": "error", "message": "passphrase-must-not-appear"},
        {"severity": "error", "message": "cf-token-must-not-appear"},
        {"severity": "warning", "message": "only a warning"},
        "not a mapping",
    ]
    diagnostics += [{"severity": "error", "message": f"extra {n}"} for n in range(25)]
    code, report = _analyse(tmp_path, {"diagnostics": diagnostics})
    out = capsys.readouterr().out
    assert code == drift.EXIT_FINDINGS
    assert report["status"] == "failed"
    assert report["diagnostics_count"] == 30
    assert report["diagnostics_urns"] == ["urn:a"]
    assert "boom" not in json.dumps(report)
    for hidden in (SECRET_VALUE, "r2-secret", "passphrase-must", "cf-token"):
        assert hidden not in out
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


def test_a_protected_delete_fails_and_names_the_unmerged_pull_request(
    tmp_path: Path,
) -> None:
    """Applied but not merged: Pulumi refuses the delete, so the status is failed."""
    step = {"op": "delete", "urn": "urn:rule", "oldState": {"type": "t", "inputs": {}}}
    document = {
        "steps": [step],
        "diagnostics": [{"severity": "error", "message": "it is protected"}],
    }
    report = drift.build_report("test", [(document, 255)])
    assert report["status"] == "failed"
    _code, body, _err = _body(tmp_path, report, "--run-url", RUN_URL)
    assert "applied but not merged, merge it and start Contabo Drift by hand" in body
    assert "removed on purpose, the owner's state step" in body
    _code, other, _err = _body(tmp_path, _report("failed"), "--run-url", RUN_URL)
    assert "applied but not merged" not in other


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
    assert "state matches the infrastructure" not in pending
    assert "no out-of-band change" in pending
    never_ran = {**_report("failed"), "pulumi_status": None}
    _code, text, _err = _body(tmp_path, never_ran, "--run-url", RUN_URL)
    assert "Pulumi exit status: not run" in text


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


def test_refresh_excludes_prints_one_pattern_per_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The read-token previews exclude exactly the documented URN patterns."""
    assert drift.main(["refresh-excludes"]) == drift.EXIT_OK
    lines = capsys.readouterr().out.splitlines()
    assert lines == list(drift.REFRESH_EXCLUDED_URNS)
    assert all(line.startswith("**cloudflare:index/") for line in lines)


def _cloudflare_type_token(class_name: str) -> str:
    """Return the Pulumi type token of a ``pulumi_cloudflare`` resource class."""
    module = class_name[0].lower() + class_name[1:]
    return f"cloudflare:index/{module}:{class_name}"


def _urn_matches(pattern: str, urn: str) -> bool:
    """Match a Pulumi ``--exclude`` wildcard (``**`` any text) against a URN."""

    return fnmatch.fnmatchcase(urn, pattern.replace("**", "*"))


# Cloudflare types the R2 read token can refresh (R2 read on the account).
R2_READABLE_TYPES = frozenset(
    {"Provider", "R2Bucket", "R2BucketLifecycle", "R2BucketLock"}
)


def test_every_cloudflare_type_is_r2_readable_or_excluded() -> None:
    """A new Cloudflare type in pulumi/clusters must be readable or excluded.

    The drift and idempotence previews refresh with the R2 read token only; a
    type it cannot read would make every nightly fail and block prod.
    """

    root = Path(__file__).resolve().parents[2] / "pulumi" / "clusters"
    classes = {
        match.group(1)
        for path in root.glob("*.py")
        for match in re.finditer(r"cloudflare\.([A-Z]\w*)\(", path.read_text())
    }
    assert {"R2Bucket", "ZeroTrustTunnelCloudflared"} <= classes
    for class_name in sorted(classes - R2_READABLE_TYPES):
        urn = (
            "urn:pulumi:test::contabo-clusters::"
            f"{_cloudflare_type_token(class_name)}::example"
        )
        assert any(
            _urn_matches(pattern, urn) for pattern in drift.REFRESH_EXCLUDED_URNS
        ), class_name
    for class_name in R2_READABLE_TYPES - {"Provider"}:
        urn = (
            "urn:pulumi:test::contabo-clusters::"
            f"{_cloudflare_type_token(class_name)}::example"
        )
        assert not any(
            _urn_matches(pattern, urn) for pattern in drift.REFRESH_EXCLUDED_URNS
        ), class_name


# ------------------------------------------------------- two-pass edge drift (751)


def _analyse_parts(
    tmp_path: Path,
    parts: list[tuple[object | None, int | None]],
    env: str = "test",
) -> tuple[int, dict[str, Any] | None]:
    """Run ``analyse`` with one ``--preview`` (and status) per part."""
    argv = ["analyse", "--environment", env]
    for index, (document, status) in enumerate(parts):
        preview = tmp_path / f"preview-{index}.json"
        if document is not None:
            _write(preview, document)
        argv += ["--preview", str(preview)]
        if status is not None:
            argv += ["--pulumi-status", str(status)]
    output = tmp_path / "report.json"
    code = drift.main([*argv, "--output", str(output)])
    if not output.exists():
        return code, None
    return code, json.loads(output.read_text(encoding="utf-8"))


def test_real_two_pass_captures_report_only_the_edge_drift(tmp_path: Path) -> None:
    """G+H: the R2 pass is clean, the targeted edge pass shows the drift."""
    clean, _ = _analyse_parts(tmp_path, [(_fixture("g"), 0)])
    assert clean == drift.EXIT_OK
    code, report = _analyse_parts(tmp_path, [(_fixture("g"), 0), (_fixture("h"), 0)])
    assert code == drift.EXIT_FINDINGS
    assert report is not None
    assert report["status"] == "drift"
    assert [
        (c["urn"].rsplit("::", 1)[-1], c["op"], c["properties"])
        for c in report["changes"]
    ] == [("edgeone", "refresh", ["v"])]
    assert report["pulumi_status"] == 0


def test_two_passes_combine_statuses_and_keep_the_first_non_zero(
    tmp_path: Path,
) -> None:
    """A failed edge pass fails the report although the R2 pass is clean."""
    code, report = _analyse_parts(tmp_path, [(_fixture("a"), 0), (_preview(), 255)])
    assert code == drift.EXIT_FINDINGS
    assert report is not None
    assert report["status"] == "failed"
    assert report["pulumi_status"] == 255
    pending = _step("p", "update", diffs=["region"])
    code, report = _analyse_parts(tmp_path, [(_preview(pending), 2), (_preview(), 0)])
    assert report is not None
    assert report["status"] == "pending"
    assert report["pulumi_status"] == 2


def test_a_missing_edge_preview_fails_the_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An edge pass that wrote nothing is failed, never clean."""
    code, report = _analyse_parts(tmp_path, [(_fixture("a"), 0), (None, 0)])
    assert code == drift.EXIT_FINDINGS
    assert report is not None
    assert report["status"] == "failed"
    assert "preview-1.json is not readable" in capsys.readouterr().out


def test_drift_in_one_pass_marks_the_same_urn_of_the_other(tmp_path: Path) -> None:
    """Drift wins for a URN across passes, as it does within one preview."""
    steps = _refreshed({"outputs": {"a": 1}}, {"outputs": {"a": 2}})
    plan = {**steps[1], "op": "update", "diffs": ["a"]}
    code, report = _analyse_parts(
        tmp_path, [(_preview(*steps), 0), (_preview(plan), 2)]
    )
    assert code == drift.EXIT_FINDINGS
    assert report is not None
    assert {c["kind"] for c in report["changes"]} == {"drift"}


def test_analyse_defaults_every_status_and_refuses_unpaired_statuses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """No status means 0 for every preview; a partial list is refused."""
    code, report = _analyse_parts(
        tmp_path, [(_fixture("a"), None), (_fixture("a"), None)]
    )
    assert code == drift.EXIT_OK
    assert report is not None
    assert report["status"] == "clean"
    (tmp_path / "report.json").unlink()
    code, report = _analyse_parts(tmp_path, [(_fixture("a"), 0), (_fixture("a"), None)])
    assert code == drift.EXIT_REFUSED
    assert report is None
    assert "one --pulumi-status per --preview" in capsys.readouterr().err


def test_the_edge_token_is_scrubbed_from_the_log(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The edge token name is scrubbed like every preview credential."""
    monkeypatch.setenv(drift.EDGE_READ_ENV, "edge-token-must-not-appear")
    assert drift.EDGE_READ_ENV == "CLOUDFLARE_EDGE_READ_TOKEN"
    assert set(stack.PREVIEW_SCRUB_ENV) < set(drift.SCRUB_ENV)
    errors = {
        "diagnostics": [
            {"severity": "error", "message": "denied edge-token-must-not-appear"}
        ]
    }
    code, report = _analyse_parts(tmp_path, [(_fixture("a"), 0), (errors, 255)])
    assert code == drift.EXIT_FINDINGS
    assert report is not None
    assert report["status"] == "failed"
    out = capsys.readouterr().out
    assert "redacted" in out
    assert "edge-token-must-not-appear" not in out


def test_edge_targets_print_the_excluded_patterns(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The edge pass targets exactly what the R2 pass excludes."""
    assert drift.main(["edge-targets"]) == drift.EXIT_OK
    lines = capsys.readouterr().out.splitlines()
    assert lines == list(drift.EDGE_URNS) == list(drift.REFRESH_EXCLUDED_URNS)


# The read permission group the edge token holds for each edge type
# (pulumi/state-backend/__main__.py, EDGE_READ_GROUPS); a new edge type needs
# its own reviewed read group, never a write group.
EDGE_READ_GROUP_OF_TYPE = {
    "ZeroTrustTunnelCloudflared": "Cloudflare Tunnel Read",
    "ZeroTrustTunnelCloudflaredConfig": "Cloudflare Tunnel Read",
    "ZeroTrustAccessPolicy": "Access: Apps and Policies Read",
    "ZeroTrustAccessApplication": "Access: Apps and Policies Read",
    "DnsRecord": "DNS Read",
    "Ruleset": "Zone WAF Read",
    "ZoneSetting": "Zone Settings Read",
}


def test_every_edge_type_has_a_read_group_of_the_edge_token() -> None:
    """Each Cloudflare type the edge pass targets maps to one read group."""
    root = Path(__file__).resolve().parents[2] / "pulumi" / "clusters"
    classes = {
        match.group(1)
        for path in root.glob("*.py")
        for match in re.finditer(r"cloudflare\.([A-Z]\w*)\(", path.read_text())
    }
    edge = {
        name
        for name in classes - R2_READABLE_TYPES
        if any(
            _urn_matches(
                pattern,
                f"urn:pulumi:test::contabo-clusters::{_cloudflare_type_token(name)}::x",
            )
            for pattern in drift.EDGE_URNS
        )
    }
    assert edge == set(EDGE_READ_GROUP_OF_TYPE)
    assert all(group.endswith(" Read") for group in EDGE_READ_GROUP_OF_TYPE.values())


@pytest.mark.parametrize(
    ("token", "name"),
    [
        ("cloudflare:index/ruleset:Ruleset", "edge-cache-static-no-store"),
        ("cloudflare:index/dnsRecord:DnsRecord", "zt-dns-public-apex"),
        ("cloudflare:index/dnsRecord:DnsRecord", "zt-dns-public-flags"),
        (
            "cloudflare:index/zeroTrustTunnelCloudflaredConfig:"
            "ZeroTrustTunnelCloudflaredConfig",
            "zt-config-main-ingress",
        ),
    ],
)
def test_public_host_resources_are_read_by_the_edge_pass_only(
    token: str, name: str
) -> None:
    """Issue 416: public records and rules are drift-checked by the edge token."""
    urn = f"urn:pulumi:prod::contabo-clusters::{token}::{name}"
    assert any(_urn_matches(pattern, urn) for pattern in drift.EDGE_URNS)


def test_tunnel_connection_state_is_not_drift_but_its_config_is(
    tmp_path: Path,
) -> None:
    """A connector reconnect changes only volatile outputs; a rename is drift."""
    tunnel = drift.TUNNEL_TYPE
    old = {
        "inputs": {"name": "rehearsal-host-rehearsal-1"},
        "outputs": {
            "name": "rehearsal-host-rehearsal-1",
            "status": "inactive",
            "connections": [],
            "connsActiveAt": None,
            "connsInactiveAt": "t0",
        },
    }
    reconnected = {
        "inputs": old["inputs"],
        "outputs": {
            **old["outputs"],
            "status": "healthy",
            "connections": [{"colo_name": "fra"}],
            "connsActiveAt": "t1",
        },
    }
    code, report = _analyse(tmp_path, _preview(*_refreshed(old, reconnected, tunnel)))
    assert code == drift.EXIT_OK
    assert report["status"] == "clean"
    renamed = {**reconnected, "outputs": {**reconnected["outputs"], "name": "x"}}
    renamed["outputs"]["deletedAt"] = "t2"
    code, report = _analyse(tmp_path, _preview(*_refreshed(old, renamed, tunnel)))
    assert code == drift.EXIT_FINDINGS
    assert report["status"] == "drift"
    assert report["changes"][0]["properties"] == ["deletedAt", "name"]


def test_volatile_properties_apply_only_to_their_type() -> None:
    """Another type, or a missing type token, compares every property."""
    old = {"outputs": {"status": "a"}}
    new = {"outputs": {"status": "b"}}
    assert drift.state_diff(old, new, drift.TUNNEL_TYPE) == []
    assert drift.state_diff(old, new, "cloudflare:index/dnsRecord:DnsRecord") == [
        "status"
    ]
    assert drift.state_diff(old, new, None) == ["status"]


# Run 50919380569, the first nightly with the edge pass: shapes of the states
# it refreshed (values are stand-ins; the real ones never leave the runner).
R2_BUCKET_TYPE = "cloudflare:index/r2Bucket:R2Bucket"


def _delta(ps: dict[str, Any], renamed: dict[str, str] | None = None) -> Any:
    """Build a ``__pulumi_raw_state_delta`` of the bridged providers."""
    obj: dict[str, Any] = {"ps": ps}
    if renamed is not None:
        obj["renamed"] = renamed
    return {"obj": obj}


def _firewall_state(
    statuses: list[dict[str, Any]], inbounds: list[dict[str, Any]]
) -> dict[str, Any]:
    """Build a Contabo firewall state with its raw state delta."""
    rules = [{"inbounds": inbounds}]
    status_delta = {"arr": {"el": {str(i): {"obj": {}} for i in range(len(statuses))}}}
    rules_delta = {
        "arr": {"el": {"0": {"obj": {"ps": {"inbounds": {"arr": len(inbounds)}}}}}}
    }
    return {
        "inputs": {"instanceIds": [1, 2, 3], "rules": rules, "status": "active"},
        "outputs": {
            "instanceIds": [1, 2, 3],
            "rules": rules,
            "status": "active",
            "instancesStatuses": statuses,
            drift.RAW_STATE_DELTA: _delta(
                {
                    "instanceIds": {"arr": {}},
                    "instancesStatuses": status_delta,
                    "rules": rules_delta,
                },
                {"instancesStatuses": "instances_status"},
            ),
        },
    }


ACCEPT = {"protocol": "udp", "destPorts": ["51820"], "action": "accept"}
PEERS = ["185.177.116.94/32", "212.90.121.155/32", "217.76.61.160/32"]
# The reviewed prod rule as the program sets it (inputs) and as the provider
# reads it back (outputs: every source set present, sets in hash order).
DESIRED_RULE = {
    "action": "accept",
    "destPorts": ["51820"],
    "protocol": "udp",
    "srcCidrs": [{"ipv4s": PEERS}],
    "status": "active",
}
LIVE_RULE = {
    **DESIRED_RULE,
    "srcCidrs": [{"ipv4s": [PEERS[2], PEERS[0], PEERS[1]], "ipv6s": []}],
}
# Contabo's own default rule as the provider reads it back.
DEFAULT_RULE = {
    "action": "drop",
    "destPorts": [],
    "protocol": "",
    "srcCidrs": [{"ipv4s": [], "ipv6s": []}],
    "status": "active",
}
REPORTED = [
    {"instanceId": node, "status": "ok", "errorMessage": ""} for node in (3, 1, 2)
]


def test_r2_location_hint_case_is_not_drift_but_another_location_is(
    tmp_path: Path,
) -> None:
    """Cloudflare returns the hint ``weur`` as ``WEUR``; ``enam`` is drift."""
    hint = {"inputs": {"location": "weur"}, "outputs": {"location": "weur"}}
    upper = {"inputs": {"location": "WEUR"}, "outputs": {"location": "WEUR"}}
    steps = _refreshed(hint, upper, R2_BUCKET_TYPE)
    code, report = _analyse(tmp_path, _preview(*steps))
    assert code == drift.EXIT_OK
    assert report["status"] == "clean"
    moved = {"inputs": {"location": "ENAM"}, "outputs": {"location": "ENAM"}}
    code, report = _analyse(
        tmp_path, _preview(*_refreshed(hint, moved, R2_BUCKET_TYPE))
    )
    assert code == drift.EXIT_FINDINGS
    assert report["changes"][0]["properties"] == ["location"]
    gone = {"inputs": {}, "outputs": {"location": None}}
    assert drift.state_diff(hint, gone, R2_BUCKET_TYPE) == ["location"]
    assert drift.state_diff(hint, upper, "cloudflare:index/dnsRecord:DnsRecord") == [
        "location"
    ]


def test_firewall_node_statuses_and_their_delta_are_not_drift(tmp_path: Path) -> None:
    """The test leg: nodes reported after the attach; rules are unchanged."""
    old = _firewall_state([], [ACCEPT])
    new = _firewall_state(REPORTED, [ACCEPT])
    code, report = _analyse(
        tmp_path, _preview(*_refreshed(old, new, drift.FIREWALL_TYPE))
    )
    assert code == drift.EXIT_OK
    assert report["status"] == "clean"


def test_firewall_rules_and_attachment_changes_stay_drift(tmp_path: Path) -> None:
    """The prod leg: a live rule change is drift, and so is a detach."""
    old = _firewall_state([], [ACCEPT])
    extra = {"protocol": "tcp", "destPorts": ["22"], "action": "accept"}
    new = _firewall_state(REPORTED, [ACCEPT, extra])
    steps = _refreshed(old, new, drift.FIREWALL_TYPE)
    plan = {
        **steps[1],
        "op": "update",
        "diffs": ["rules"],
        "newState": steps[0]["oldState"],
    }
    code, report = _analyse(tmp_path, _preview(steps[0], plan))
    assert code == drift.EXIT_FINDINGS
    assert report["status"] == "drift"
    assert [(c["op"], c["kind"], c["properties"]) for c in report["changes"]] == [
        ("refresh", "drift", [drift.RAW_STATE_DELTA, "rules"]),
        ("update", "drift", ["rules"]),
    ]
    detached = _firewall_state([], [ACCEPT])
    detached["inputs"]["instanceIds"] = []
    detached["outputs"]["instanceIds"] = []
    assert drift.state_diff(old, detached, drift.FIREWALL_TYPE) == ["instanceIds"]
    stale = _firewall_state(REPORTED, [ACCEPT])
    stale["outputs"]["instanceIds"] = []
    healthy = _firewall_state(REPORTED, [ACCEPT])
    # Unchanged statuses are not a change; the detach itself is the drift.
    assert drift.state_diff(healthy, stale, drift.FIREWALL_TYPE) == ["instanceIds"]


def _status_drift(statuses: list[Any]) -> list[str]:
    """Return the drifted names when the statuses replace a healthy list."""
    return drift.state_diff(
        _firewall_state(REPORTED, [ACCEPT]),
        _firewall_state(statuses, [ACCEPT]),
        drift.FIREWALL_TYPE,
    )


def test_a_failed_or_pending_firewall_apply_is_drift(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A node whose firewall failed or is pending stays drift, names only."""
    failed = [dict(REPORTED[0], status="error", errorMessage=SECRET_VALUE)]
    failed += REPORTED[1:]
    expected = [drift.RAW_STATE_DELTA, "instancesStatuses"]
    assert _status_drift(failed) == ["instancesStatuses"]
    pending = [dict(entry, status="processing") for entry in REPORTED]
    assert _status_drift(pending) == ["instancesStatuses"]
    old = _firewall_state([], [ACCEPT])
    steps = _refreshed(old, _firewall_state(failed, [ACCEPT]), drift.FIREWALL_TYPE)
    code, report = _analyse(tmp_path, _preview(*steps))
    assert code == drift.EXIT_FINDINGS
    assert report["changes"][0]["properties"] == expected
    assert SECRET_VALUE not in json.dumps(report)
    assert SECRET_VALUE not in capsys.readouterr().out


def test_partial_foreign_or_unknown_firewall_statuses_are_drift() -> None:
    """Statuses must cover exactly instanceIds, in the known entry shape."""
    assert _status_drift(REPORTED[:2]) == [drift.RAW_STATE_DELTA, "instancesStatuses"]
    foreign = [*REPORTED[:2], dict(REPORTED[2], instanceId=9)]
    assert _status_drift(foreign) == ["instancesStatuses"]
    extra_key = [dict(REPORTED[0], note="x"), *REPORTED[1:]]
    assert _status_drift(extra_key) == ["instancesStatuses"]
    assert _status_drift(["active", *REPORTED[1:]]) == ["instancesStatuses"]
    vanished = [drift.RAW_STATE_DELTA, "instancesStatuses"]
    assert _status_drift([]) == vanished
    unattached = _firewall_state([], [ACCEPT])
    unattached["outputs"]["instanceIds"] = []
    assert drift.state_diff(
        _firewall_state([], [ACCEPT]), unattached, drift.FIREWALL_TYPE
    ) == ["instanceIds"]
    no_ids = _firewall_state(REPORTED, [ACCEPT])
    no_ids["outputs"]["instanceIds"] = None
    assert drift.state_diff(
        _firewall_state([], [ACCEPT]), no_ids, drift.FIREWALL_TYPE
    ) == [drift.RAW_STATE_DELTA, "instanceIds", "instancesStatuses"]
    shapeless = _firewall_state([], [ACCEPT])
    shapeless["outputs"]["instancesStatuses"] = None
    assert drift.state_diff(
        _firewall_state([], [ACCEPT]), shapeless, drift.FIREWALL_TYPE
    ) == ["instancesStatuses"]


def test_tunnel_connection_delta_is_not_drift_but_other_delta_entries_are(
    tmp_path: Path,
) -> None:
    """A connector coming up changes the tunnel delta; ``deletedAt`` does not."""
    tunnel = drift.TUNNEL_TYPE
    inactive = {
        "outputs": {
            "name": "rehearsal-host-rehearsal-1",
            "connections": [],
            drift.RAW_STATE_DELTA: _delta(
                {"connections": {"arr": {}}, "connsActiveAt": 0, "deletedAt": 0}
            ),
        }
    }
    connected = {
        "outputs": {
            "name": "rehearsal-host-rehearsal-1",
            "connections": [{"colo_name": "fra"}],
            drift.RAW_STATE_DELTA: _delta({"deletedAt": 0}),
        }
    }
    code, report = _analyse(
        tmp_path, _preview(*_refreshed(inactive, connected, tunnel))
    )
    assert code == drift.EXIT_OK
    assert report["status"] == "clean"
    deleted = {
        "outputs": {
            **connected["outputs"],
            drift.RAW_STATE_DELTA: _delta({"deletedAt": 1}),
        }
    }
    assert drift.state_diff(inactive, deleted, tunnel) == [drift.RAW_STATE_DELTA]


def test_raw_delta_pruning_keeps_every_other_shape() -> None:
    """Only the ``ps``/``renamed`` entries of the volatile names are dropped."""
    names = frozenset({"v"})
    assert drift._raw_delta_without({"obj": {"ps": {"v": 1}}}, frozenset()) == {
        "obj": {"ps": {"v": 1}}
    }
    assert drift._raw_delta_without(None, names) is None
    assert drift._raw_delta_without({"arr": {}}, names) == {"arr": {}}
    assert drift._raw_delta_without({"obj": {"ps": "x", "renamed": {}}}, names) == {
        "obj": {"ps": "x"}
    }
    assert drift._raw_delta_without(
        {"obj": {"ps": {"v": 1, "k": 2}, "renamed": {"v": "w"}}}, names
    ) == {"obj": {"ps": {"k": 2}}}
    delta = {"obj": {"ps": {"v": 1}}}
    assert drift.state_diff(
        {"outputs": {drift.RAW_STATE_DELTA: delta}},
        {"outputs": {drift.RAW_STATE_DELTA: {"obj": {}}}},
        None,
    ) == [drift.RAW_STATE_DELTA]


def _rules(*inbounds: dict[str, Any]) -> list[dict[str, Any]]:
    """Wrap inbound rules as a firewall ``rules`` value."""
    return [{"inbounds": list(inbounds)}]


def _prod_firewall(
    inputs: list[dict[str, Any]], outputs: list[dict[str, Any]], statuses: list[Any]
) -> dict[str, Any]:
    """Build a prod firewall state with the given rules and statuses."""
    state = _firewall_state(statuses, [])
    state["inputs"]["rules"] = inputs
    state["outputs"]["rules"] = outputs
    count = len(outputs[0]["inbounds"]) if outputs else 0
    delta = state["outputs"][drift.RAW_STATE_DELTA]["obj"]["ps"]["rules"]
    delta["arr"]["el"]["0"]["obj"]["ps"]["inbounds"]["arr"] = count
    return state


def _prod_leg(*live: dict[str, Any], diffs: tuple[str, ...] = ("rules",)) -> Any:
    """Build the prod refresh and plan steps of run 50919380569.

    The stored state holds the reviewed rule (applied without a read back);
    the refresh reads ``live`` and the node statuses; the plan updates
    ``rules`` back to the program's inputs.
    """
    stored = _prod_firewall(_rules(DESIRED_RULE), _rules(LIVE_RULE), [])
    refreshed = _prod_firewall(_rules(*live), _rules(*live), REPORTED)
    steps = _refreshed(stored, refreshed, drift.FIREWALL_TYPE)
    plan = {**steps[1], "op": "update", "diffs": list(diffs)}
    plan["newState"] = {**steps[0]["oldState"], "outputs": {}}
    return {**_preview(steps[0], plan), "duration": 1987664023}


# The stderr of run 50919380569's prod R2 pass (its only stderr line).
EXPECT_STDERR = "error: error: no changes were expected but changes were proposed\n"


def _analyse_nightly(
    tmp_path: Path,
    document: object,
    status: int = 255,
    stderr: str | None = EXPECT_STDERR,
) -> tuple[int, dict[str, Any]]:
    """Run ``analyse`` as the nightly does: equivalence on, stderr captured."""
    preview = _write(tmp_path / "preview.json", document)
    captured = tmp_path / "preview.stderr"
    captured.unlink(missing_ok=True)
    if stderr is not None:
        captured.write_text(stderr, encoding="utf-8")
    output = tmp_path / "report.json"
    code = drift.main(
        [
            "analyse",
            "--nightly-equivalence",
            "--preview",
            str(preview),
            "--pulumi-status",
            str(status),
            "--pulumi-stderr",
            str(captured),
            "--environment",
            "prod",
            "--output",
            str(output),
        ]
    )
    return code, json.loads(output.read_text(encoding="utf-8"))


def test_contabo_default_rule_after_the_reviewed_rule_is_not_drift(
    tmp_path: Path,
) -> None:
    """The prod leg: reviewed rule plus Contabo's trailing default rule."""
    code, report = _analyse_nightly(tmp_path, _prod_leg(LIVE_RULE, DEFAULT_RULE))
    assert code == drift.EXIT_OK
    assert report["status"] == "clean"
    named = {**DEFAULT_RULE, "displayName": "Block all traffic"}
    code, report = _analyse_nightly(tmp_path, _prod_leg(LIVE_RULE, named))
    assert (code, report["status"]) == (drift.EXIT_OK, "clean")
    coloured = (
        "\x1b[31merror: \x1b[0mno changes were expected but changes were proposed"
    )
    code, report = _analyse_nightly(
        tmp_path, _prod_leg(LIVE_RULE, DEFAULT_RULE), stderr=f"\n{coloured}\n\n"
    )
    assert (code, report["status"]) == (drift.EXIT_OK, "clean")


def test_the_idempotence_check_keeps_the_default_rule_update(tmp_path: Path) -> None:
    """Without ``--nightly-equivalence`` every planned operation counts."""
    code, report = _analyse(
        tmp_path, _prod_leg(LIVE_RULE, DEFAULT_RULE), status=255, env="prod"
    )
    assert code == drift.EXIT_FINDINGS
    assert [(c["op"], c["properties"]) for c in report["changes"]] == [
        ("update", ["rules"])
    ]
    plan = _prod_leg(LIVE_RULE, DEFAULT_RULE)["steps"][1]
    code, report = _analyse(tmp_path, _preview(plan), status=255, env="prod")
    assert (code, report["status"]) == (drift.EXIT_FINDINGS, "pending")


def test_a_default_rule_update_needs_the_refresh_to_produce_it(
    tmp_path: Path,
) -> None:
    """No refresh before it, or a stored rule set already ending with it."""
    plan = _prod_leg(LIVE_RULE, DEFAULT_RULE)["steps"][1]
    lone = {**_preview(plan), "duration": 1}
    code, report = _analyse_nightly(tmp_path, lone)
    assert (code, report["status"]) == (drift.EXIT_FINDINGS, "pending")
    document = _prod_leg(LIVE_RULE, DEFAULT_RULE)
    refresh = document["steps"][0]
    refresh["oldState"]["outputs"]["rules"] = _rules(LIVE_RULE, DEFAULT_RULE)
    assert drift.default_rule_updates(document) == []
    refresh["oldState"] = None
    assert drift.default_rule_updates(document) == []


@pytest.mark.parametrize(
    ("document_change", "status", "stderr"),
    [
        ({}, 255, None),
        ({}, 255, ""),
        ({}, 255, EXPECT_STDERR + "error: preview interrupted\n"),
        ({}, 255, "error: an unhandled error occurred\n"),
        ({"duration": None}, 255, EXPECT_STDERR),
        ({"duration": True}, 255, EXPECT_STDERR),
        ({"changeSummary": None}, 255, EXPECT_STDERR),
        ({"diagnostics": [{"severity": "error", "message": "x"}]}, 255, EXPECT_STDERR),
    ],
)
def test_only_the_proven_expect_no_changes_exit_is_explained(
    tmp_path: Path,
    document_change: dict[str, Any],
    status: int,
    stderr: str | None,
) -> None:
    """An interrupted, incomplete or otherwise failed preview stays failed."""
    document = {**_prod_leg(LIVE_RULE, DEFAULT_RULE), **document_change}
    code, report = _analyse_nightly(tmp_path, document, status, stderr)
    assert (code, report["status"]) == (drift.EXIT_FINDINGS, "failed")


def test_expected_exit_needs_a_complete_mapping_document() -> None:
    """A non-mapping document never proves the expected exit."""
    assert not drift.expected_no_changes_exit(["x"], EXPECT_STDERR)
    complete = {"changeSummary": {}, "duration": 1}
    assert drift.expected_no_changes_exit(complete, EXPECT_STDERR)
    assert not drift.expected_no_changes_exit(complete, " \n")


def test_unpaired_stderr_files_are_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--pulumi-stderr`` repeats once per ``--preview`` when given."""
    preview = _write(tmp_path / "p.json", _preview())
    code = drift.main(
        [
            "analyse",
            "--preview",
            str(preview),
            "--preview",
            str(preview),
            "--pulumi-stderr",
            str(tmp_path / "missing.stderr"),
            "--environment",
            "test",
            "--output",
            str(tmp_path / "r.json"),
        ]
    )
    assert code == drift.EXIT_REFUSED
    assert "one --pulumi-stderr per --preview" in capsys.readouterr().err
    assert drift._read_stderr(tmp_path / "missing.stderr") is None
    binary = tmp_path / "binary.stderr"
    binary.write_bytes(b"\xff\xfe")
    assert drift._read_stderr(binary) is None


@pytest.mark.parametrize(
    "live",
    [
        (LIVE_RULE, {**DEFAULT_RULE, "protocol": "tcp", "destPorts": ["22"]}),
        (LIVE_RULE, {**DEFAULT_RULE, "action": "accept"}),
        (LIVE_RULE, {**DEFAULT_RULE, "srcCidrs": [{"ipv4s": ["AnyIPv4"]}]}),
        (LIVE_RULE, {**DEFAULT_RULE, "displayName": "Allow all traffic"}),
        (LIVE_RULE, DEFAULT_RULE, DEFAULT_RULE),
        (DEFAULT_RULE, LIVE_RULE),
        (LIVE_RULE, {**ACCEPT, "destPorts": ["22"]}, DEFAULT_RULE),
        ({**LIVE_RULE, "status": "inactive"}, DEFAULT_RULE),
        ({**LIVE_RULE, "srcCidrs": [{"ipv4s": PEERS[:2]}]}, DEFAULT_RULE),
        ({**LIVE_RULE, "srcCidrs": [{"ipv4s": PEERS, "ipv6s": ["AnyIPv6"]}]},),
        (
            {**LIVE_RULE, "srcCidrs": [{"ipv4s": PEERS, "ipv6s": ["::/0"]}]},
            DEFAULT_RULE,
        ),
        ({**LIVE_RULE, "srcCidrs": [{"ipv4s": PEERS, "ipv6s": None}]}, DEFAULT_RULE),
        ({**LIVE_RULE, "srcCidrs": [{"ipv6s": []}]}, DEFAULT_RULE),
        (
            {**LIVE_RULE, "srcCidrs": [{"ipv4s": ["AnyIPv4"], "ipv6s": []}]},
            DEFAULT_RULE,
        ),
        (DEFAULT_RULE,),
    ],
)
def test_any_other_live_rule_difference_stays_drift(
    tmp_path: Path, live: tuple[dict[str, Any], ...]
) -> None:
    """An extra, missing, reordered or changed rule is drift, both steps."""
    code, report = _analyse_nightly(tmp_path, _prod_leg(*live))
    assert code == drift.EXIT_FINDINGS
    assert report["status"] == "drift"
    assert [(c["op"], "rules" in c["properties"]) for c in report["changes"]] == [
        ("refresh", True),
        ("update", True),
    ]


def test_a_default_rule_update_needs_rules_only_on_a_firewall(tmp_path: Path) -> None:
    """Another changed property, type, op or shape keeps the update."""
    code, report = _analyse_nightly(
        tmp_path, _prod_leg(LIVE_RULE, DEFAULT_RULE, diffs=("rules", "name"))
    )
    assert code == drift.EXIT_FINDINGS
    assert [(c["op"], c["kind"]) for c in report["changes"]] == [("update", "pending")]
    refresh, plan = _prod_leg(LIVE_RULE, DEFAULT_RULE)["steps"]
    stored = refresh["oldState"]
    assert drift.default_rule_update(plan, stored)
    assert not drift.default_rule_update(plan, None)
    wrong = {**plan, "newState": {**plan["newState"], "type": INSTANCE_TYPE}}
    assert not drift.default_rule_update(wrong, stored)
    assert not drift.default_rule_update({**plan, "op": "replace"}, stored)
    assert not drift.default_rule_update({**plan, "diffs": []}, stored)
    broken = {**plan, "oldState": {**plan["oldState"], "outputs": {"rules": None}}}
    assert not drift.default_rule_update(broken, stored)
    no_inputs = {**plan, "newState": {**plan["newState"], "inputs": {}}}
    assert not drift.default_rule_update(no_inputs, stored)
    assert not drift.default_rule_update(plan, {**stored, "outputs": {}})


def test_a_vanished_default_rule_or_an_unexplained_exit_is_not_clean(
    tmp_path: Path,
) -> None:
    """Only the live side drops a default rule; a bare bad exit still fails."""
    stored = _prod_firewall(_rules(DESIRED_RULE), _rules(LIVE_RULE, DEFAULT_RULE), [])
    live = _prod_firewall(_rules(DESIRED_RULE), _rules(LIVE_RULE), [])
    assert drift.state_diff(stored, live, drift.FIREWALL_TYPE) == [
        drift.RAW_STATE_DELTA,
        "rules",
    ]
    clean = _preview(*_refreshed(stored, stored, drift.FIREWALL_TYPE))
    code, report = _analyse(tmp_path, clean, status=255)
    assert (code, report["status"]) == (drift.EXIT_FINDINGS, "failed")


def test_firewall_rule_canonical_form_keeps_unknown_shapes() -> None:
    """Unknown shapes are returned as they are, so they are compared whole."""
    canonical = drift._firewall_rules
    assert canonical(None, live=True) is None
    assert canonical(["x"], live=True) == ["x"]
    assert canonical([{"inbounds": "x"}], live=True) == [{"inbounds": "x"}]
    assert canonical([{"inbounds": ["x"]}], live=True) == [{"inbounds": ["x"]}]
    odd = {"srcCidrs": "x", "destPorts": [1, "2"]}
    assert canonical(_rules(odd), live=True) == _rules(odd)
    assert canonical(_rules({"srcCidrs": ["x"]}), live=True) == _rules(
        {"srcCidrs": ["x"]}
    )
    two_groups = [*_rules(LIVE_RULE, DEFAULT_RULE), *_rules(DEFAULT_RULE)]
    expected = [*_rules(LIVE_RULE, DEFAULT_RULE), *_rules(DEFAULT_RULE)]
    assert canonical(two_groups, live=True) == canonical(expected, live=False)
    assert canonical(_rules(), live=True) == _rules()
    assert canonical(_rules(DEFAULT_RULE), live=True) == _rules()
    assert canonical(_rules(DEFAULT_RULE), live=False) != _rules()


def test_a_missing_address_family_is_an_explicit_empty_set() -> None:
    """Absent equals ``[]`` in both directions; any address or None differs."""
    canonical = drift._firewall_rules
    peers_only = {**DESIRED_RULE, "srcCidrs": [{"ipv4s": PEERS}]}
    explicit = {**DESIRED_RULE, "srcCidrs": [{"ipv4s": PEERS, "ipv6s": []}]}
    assert canonical(_rules(peers_only), live=False) == canonical(
        _rules(explicit), live=True
    )
    assert canonical(_rules(explicit), live=False) == canonical(
        _rules(peers_only), live=True
    )
    for ipv6 in (["2001:db8::/32"], ["AnyIPv6"], None):
        wider = {**DESIRED_RULE, "srcCidrs": [{"ipv4s": PEERS, "ipv6s": ipv6}]}
        assert canonical(_rules(peers_only), live=False) != canonical(
            _rules(wider), live=True
        )
        assert canonical(_rules(wider), live=False) != canonical(
            _rules(peers_only), live=True
        )
    bare_default = {**DEFAULT_RULE, "srcCidrs": [{}]}
    assert canonical(_rules(LIVE_RULE, bare_default), live=True) == canonical(
        _rules(DESIRED_RULE), live=False
    )


def test_a_declared_default_rule_keeps_a_second_live_one_visible(
    tmp_path: Path,
) -> None:
    """A program rule set ending in a default rule gets no allowance.

    A trailing live default rule is then not Contabo's addition: the refresh
    reports it and the planned update stays a change, even in the nightly.
    """
    declared = _rules(LIVE_RULE, DEFAULT_RULE)
    stored = _prod_firewall(declared, declared, [])
    refreshed = _prod_firewall(
        declared, _rules(LIVE_RULE, DEFAULT_RULE, DEFAULT_RULE), REPORTED
    )
    steps = _refreshed(stored, refreshed, drift.FIREWALL_TYPE)
    plan = {**steps[1], "op": "update", "diffs": ["rules"]}
    plan["newState"] = {**steps[0]["oldState"], "outputs": {}}
    document = {**_preview(steps[0], plan), "duration": 1}
    code, report = _analyse_nightly(tmp_path, document)
    assert code == drift.EXIT_FINDINGS
    assert [(c["op"], "rules" in c["properties"]) for c in report["changes"]] == [
        ("refresh", True),
        ("update", True),
    ]
    assert drift.default_rule_updates(document) == []


def test_ends_with_default_rule_refuses_unknown_shapes() -> None:
    """Only one rule group whose last inbound rule is the default counts."""
    assert drift._ends_with_default_rule(_rules(LIVE_RULE, DEFAULT_RULE))
    assert not drift._ends_with_default_rule(_rules(LIVE_RULE))
    assert not drift._ends_with_default_rule(_rules())
    assert not drift._ends_with_default_rule([*_rules(), *_rules(DEFAULT_RULE)])
    assert not drift._ends_with_default_rule([{"inbounds": None}])
    assert not drift._ends_with_default_rule(["x"])
    assert not drift._ends_with_default_rule(None)
