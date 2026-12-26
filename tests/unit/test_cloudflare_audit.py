"""Tests of the Cloudflare audit check and its workflow (issue 704, S36.22)."""

from __future__ import annotations

import io
import json
import re
import runpy
import sys
import urllib.error
from datetime import UTC, datetime
from email.message import Message
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import cloudflare_audit as audit  # noqa: E402

CASES = json.loads((ROOT / "tests/fixtures/cloudflare/audit.json").read_text())
WORKFLOW_TEXT = (ROOT / ".github/workflows/cloudflare-audit.yml").read_text()
WORKFLOW: dict[Any, Any] = yaml.safe_load(WORKFLOW_TEXT)
JOBS = WORKFLOW["jobs"]
ACCOUNT = "0" * 32
NOW = datetime(2026, 12, 26, 9, tzinfo=UTC)
RUN = "https://github.com/example/platform/actions/runs/1"
EVENTS = [case["event"] for case in CASES]


@pytest.mark.parametrize("case", CASES, ids=lambda case: str(case["kind"]))
def test_replay_names_the_kind_and_ignores_a_read(case: dict[str, Any]) -> None:
    found = audit.reduce_event(case["event"])
    assert (found["kind"] if found else None) == case["kind"]


def test_the_issue_holds_no_name_and_no_address() -> None:
    events = audit.reduce_events(EVENTS)
    text = audit.report(events, "", RUN)
    assert "has 6 new changes" in text
    for private in ("example.org", "192.0.2", "secret-name", "/accounts", "zones"):
        assert private not in text
    row = "| 2026-12-26 08:03 UTC | DNS record | update | `{}` |"
    assert row.format("00000000-0000-4000-8000-000000000004") in text
    assert "| unknown | other | unknown |" in text


@pytest.mark.parametrize(
    "event", ["text", {}, {"id": "`|x", "action": [], "raw": None}]
)
def test_a_broken_event_is_reported_and_cannot_change_the_table(event: Any) -> None:
    unknown = {"kind": "other", "id": "unknown", "action": "unknown", "time": "unknown"}
    assert audit.reduce_events([event]) == [unknown]


def test_an_event_is_reported_once_but_one_without_an_id_always() -> None:
    events = audit.reduce_events([*EVENTS, {}])
    first = audit.report(events, "", RUN)
    again = audit.report(events, first, RUN)
    assert "has 1 new changes" in again
    assert audit.report(events[:-1], first, RUN) == ""


def test_a_flood_is_cut_and_says_so() -> None:
    events = [
        {"id": f"event-{n:04}", "kind": "other", "action": "update", "time": "unknown"}
        for n in range(audit.MAX_ROWS + 5)
    ]
    text = audit.report(events, "", RUN)
    assert text.count("| other |") == audit.MAX_ROWS
    assert "5 more events are only in the audit log" in text


class Api:
    """The answers of the audit log, one page after the other."""

    def __init__(self, *pages: Any) -> None:
        self.pages = list(pages)
        self.requests: list[Any] = []

    def open(self, request: Any, timeout: int) -> io.BytesIO:
        self.requests.append(request)
        page = self.pages.pop(0)
        if isinstance(page, Exception):
            raise page
        return io.BytesIO(json.dumps(page).encode())


def fetch(monkeypatch: pytest.MonkeyPatch, api: Api, output: Path) -> int:
    monkeypatch.setenv(audit.TOKEN, "made-up")
    monkeypatch.setattr(audit.urllib.request, "urlopen", api.open)
    options = ["fetch", f"--account-id={ACCOUNT}", f"--output={output}"]
    return audit.main(options, NOW)


def test_fetch_reads_every_page_and_writes_only_the_short_list(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    api = Api(
        {"success": True, "result": EVENTS[:3], "result_info": {"cursor": "next"}},
        {"success": True, "result": EVENTS[3:], "result_info": {}},
    )
    output = tmp_path / "events.json"
    assert fetch(monkeypatch, api, output) == 0
    first, second = (parse_qs(urlsplit(r.full_url).query) for r in api.requests)
    assert first["direction"] == ["asc"]
    assert first["since"] == ["2026-12-25T07:00:00Z"]
    assert first["before"] == ["2026-12-26T09:00:00Z"]
    assert "cursor" not in first and second["cursor"] == ["next"]
    assert api.requests[0].get_header("Authorization") == "Bearer made-up"
    written = json.loads(output.read_text())
    assert len(written) == 6
    assert {key for event in written for key in event} == {
        "id",
        "kind",
        "action",
        "time",
    }


@pytest.mark.parametrize(
    ("page", "reason"),
    [
        (
            urllib.error.HTTPError("https://x", 403, "secret-name", Message(), None),
            "status 403",
        ),
        (TimeoutError("secret-name"), "TimeoutError"),
        ({"success": False, "result": []}, "no list of events"),
        (["secret-name"], "no list of events"),
    ],
)
def test_an_unreadable_log_fails_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    page: Any,
    reason: str,
) -> None:
    output = tmp_path / "events.json"
    assert fetch(monkeypatch, Api(page), output) == 1
    assert not output.exists()
    errors = capsys.readouterr().err
    assert reason in errors and "secret-name" not in errors


def test_a_flood_of_reads_hides_no_change(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audit, "MAX_PAGES", 2)
    change = {"id": "change-0001", "action": {"type": "update"}}
    view = {"id": "view-000001", "action": {"type": "view", "result": "success"}}
    page = {"result": [change, view], "result_info": {"cursor": "again"}}
    count, events = audit.read_log(lambda _url: page, ACCOUNT, NOW, NOW)
    assert count == 4 and events[-1] == audit.CUT
    text = audit.report(events, "", RUN)
    assert "`change-0001`" in text and "not read to its end" in text
    # The cut is told again in every run, although the change is known.
    assert "not read to its end" in audit.report(events, text, RUN)


def test_a_slow_log_is_cut_before_the_job_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = iter([0.0, 1.0, audit.MAX_SECONDS + 1.0])
    monkeypatch.setattr(audit.time, "monotonic", lambda: next(clock))
    page = {"result": [{"id": "change-0001"}], "result_info": {"cursor": "again"}}
    count, events = audit.read_log(lambda _url: page, ACCOUNT, NOW, NOW)
    assert (count, len(events), events[-1]) == (1, 2, audit.CUT)
    minutes = JOBS["read"]["timeout-minutes"]
    assert audit.MAX_SECONDS + 60 < minutes * 60


def test_a_later_page_that_fails_keeps_what_was_read(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    first = {"result": EVENTS, "result_info": {"cursor": "next"}}
    output = tmp_path / "events.json"
    assert fetch(monkeypatch, Api(first, TimeoutError("secret-name")), output) == 0
    written = json.loads(output.read_text())
    assert len(written) == len(audit.reduce_events(EVENTS)) + 1
    assert written[-1] == audit.CUT
    errors = capsys.readouterr().err
    assert "page 2 could not be read" in errors and "secret-name" not in errors


def test_many_changes_do_not_push_out_the_cut() -> None:
    change = {"kind": "other", "action": "update", "time": "2026-12-26 01:00 UTC"}
    events = [{**change, "id": f"event-{n:04}"} for n in range(audit.MAX_ROWS + 5)]
    text = audit.report([*events, dict(audit.CUT)], "", RUN)
    assert text.startswith("**The log was not read to its end**")
    assert f"has {audit.MAX_ROWS + 5} new changes" in text
    assert "5 more events are only in the audit log" in text


def test_many_refused_calls_do_not_push_out_a_change() -> None:
    refused = [
        {
            "id": f"event-{n:04}",
            "kind": f"{audit.REFUSED}: other",
            "action": "view",
            "time": "2026-12-26 01:00 UTC",
        }
        for n in range(audit.MAX_ROWS)
    ]
    change = {**refused[0], "id": "change-0001", "kind": "DNS record"}
    change["time"] = "2026-12-26 09:00 UTC"
    assert "`change-0001`" in audit.report([*refused, change], "", RUN)


@pytest.mark.parametrize("product", ["sso", "access_sso", "sso_connectors"])
def test_sso_is_a_matter_of_members(product: str) -> None:
    event = {"action": {"type": "update"}, "resource": {"product": product}}
    assert audit.kind_of(event) == "member or role"
    assert audit.kind_of({"resource": {"product": "lesson"}}) == audit.OTHER


def test_fetch_needs_a_token_and_an_account(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(audit.TOKEN, raising=False)
    with pytest.raises(SystemExit) as done:
        audit.main(["fetch", f"--account-id={ACCOUNT}", "--output=x"])
    assert done.value.code == 2


def test_report_writes_the_text_and_an_empty_file_without_news(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    events, seen, output = (tmp_path / name for name in ("events", "seen", "body"))
    events.write_text(json.dumps(audit.reduce_events(EVENTS)))
    seen.write_text("")
    options = [f"--events={events}", f"--seen={seen}", f"--run-url={RUN}"]
    script = str(ROOT / "scripts/cloudflare_audit.py")
    monkeypatch.setattr(sys, "argv", [script, "report", *options, f"--output={output}"])
    with pytest.raises(SystemExit) as done:
        runpy.run_path(script, run_name="__main__")
    assert done.value.code == 0
    assert RUN in output.read_text()
    seen.write_text(output.read_text())
    assert audit.main(["report", *options, f"--output={output}"]) == 0
    assert output.read_text() == ""
    assert capsys.readouterr().out == "new events\nnothing new\n"


# -------------------------------------------------------------------- the workflow


def test_the_workflow_is_off_until_the_owner_turns_it_on() -> None:
    assert JOBS["read"]["if"].startswith("vars.CLOUDFLARE_AUDIT_ENABLED == 'true' &&")
    assert "triggering_actor == github.actor" in JOBS["read"]["if"]
    assert JOBS["read"]["needs"] == "dispatch-guard"
    # A skipped or failed `read` skips `issue` too: without a status function in its
    # `if`, GitHub adds success().
    assert JOBS["issue"]["needs"] == "read"
    assert JOBS["issue"]["if"] == (
        "github.event_name != 'workflow_dispatch' || "
        "github.triggering_actor == github.actor"
    )


def test_the_token_and_the_right_to_write_are_in_different_jobs() -> None:
    assert WORKFLOW["permissions"] == {}
    assert JOBS["read"]["permissions"] == {"actions": "read", "contents": "read"}
    assert JOBS["read"]["environment"] == "cloudflare-audit"
    assert WORKFLOW_TEXT.count("secrets.") == 1
    assert "secrets." not in yaml.safe_dump(JOBS["issue"])
    (step,) = [s for s in JOBS["read"]["steps"] if "secrets." in yaml.safe_dump(s)]
    assert set(step["env"]) == {audit.TOKEN, "ACCOUNT_ID"}
    assert "${{" not in step["run"]
    # The rule of the environment is checked before the token is used.
    steps = JOBS["read"]["steps"]
    (check,) = [s for s in steps if "deployment-branch-policies" in s.get("run", "")]
    assert steps.index(check) < steps.index(step)


def test_every_action_is_pinned_and_a_failure_is_reported() -> None:
    uses = re.findall(r"uses: (\S+)", WORKFLOW_TEXT)
    remote = [name for name in uses if not name.startswith("./")]
    assert remote and all(re.search(r"@[0-9a-f]{40}$", name) for name in remote)
    alert = yaml.safe_load(
        (ROOT / ".github/workflows/nightly-failure-alert.yml").read_text()
    )
    assert WORKFLOW["name"] in alert[True]["workflow_run"]["workflows"]
