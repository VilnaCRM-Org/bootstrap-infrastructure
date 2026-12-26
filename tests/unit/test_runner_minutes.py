"""Tests of the runner minutes report on a sample month (S37.20, issue 746)."""

from __future__ import annotations

import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import runner_minutes as rm  # noqa: E402

DAYS = "2026-11-01..2026-11-30"
WORKFLOW = ROOT / ".github/workflows/runner-minutes.yml"
DOCUMENT: dict[Any, Any] = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def job(seconds: int, **changes: Any) -> dict[str, Any]:
    return {
        "conclusion": "success",
        "labels": ["ubuntu-24.04"],
        "started_at": "2026-11-02T10:00:00Z",
        "completed_at": f"2026-11-02T10:{seconds // 60:02}:{seconds % 60:02}Z",
        **changes,
    }


class Hub:
    """Answers by the first pattern that matches the path."""

    def __init__(self, **changes: Any) -> None:
        self.asked: list[str] = []
        self.sent: list[tuple[str, Any]] = []
        self.answers = {
            r"/issues\?": [],
            r"/workflows\?": {
                "total_count": 2,
                "workflows": [{"id": 1, "name": "PR | @x"}, {"id": 2, "name": "Idle"}],
            },
            r"/workflows/1/runs": {
                "total_count": 40,
                "workflow_runs": [{"id": n} for n in range(12)],
            },
            r"/workflows/2/runs": {"total_count": 0, "workflow_runs": []},
            r"/jobs\?": {"jobs": [job(61), job(5)]},
            r"^repos/[^/]+/[^/]+$": {"private": False},
        } | changes.get("answers", {})

    def call(self, method: str, path: str, body: Any = None) -> Any:
        if method == "POST":
            self.sent.append((path, body))
            return {}
        self.asked.append(path)
        answer = next(v for k, v in self.answers.items() if re.search(k, path))
        if isinstance(answer, Exception):
            raise answer
        return answer


def hub(**answers: Any) -> Hub:
    names = {"info": r"^repos/[^/]+/[^/]+$", "list": r"/workflows\?"}
    names |= {"runs": r"/workflows/1/runs", "issues": r"/issues\?"}
    return Hub(answers={names[key]: value for key, value in answers.items()})


def test_minutes_are_the_mean_of_a_sample_times_the_runs() -> None:
    api = hub()
    reading = rm.read(api, "website", DAYS)
    # 61 seconds count as two minutes and 5 seconds as one.
    assert reading == rm.Reading("website", True, (rm.Usage("PR | @x", 40, 120),))
    sampled = [path for path in api.asked if "/jobs?" in path]
    assert [path.split("/")[5] for path in sampled] == ["0", "4", "8"]
    assert all("filter=all" in path for path in sampled)
    assert any(f"created={DAYS}&status=completed" in path for path in api.asked)


def test_only_hosted_jobs_that_ran_count() -> None:
    late = "2026-11-02T11:00:00Z"
    jobs = [
        job(600, conclusion="skipped"),
        job(600, completed_at=None),
        job(600, labels=["self-hosted"]),
        job(600, started_at=late),
        job(600),
    ]
    assert rm.job_minutes(jobs) == 10


def test_a_repository_without_data_is_unmeasured_and_never_zero() -> None:
    idle = hub(runs={"total_count": 0, "workflow_runs": []})
    many = hub(list={"total_count": 101, "workflows": []})
    refused = hub(info=rm.HttpError(403, "x"))
    listing = hub(list=rm.HttpError(404, "x"))
    found = [rm.read(api, "crm", DAYS) for api in (idle, many, refused, listing)]
    assert [item.usage for item in found] == [None] * 4
    assert [item.public for item in found] == [True, True, None, True]
    text = rm.render("2026-11", found)
    assert text.count("| crm | all | unmeasured | unmeasured (") == 4
    assert "(no run) | $0 |" in text and "(HTTP 403 for x) | unknown |" in text


def test_the_report_lists_repositories_and_workflows_and_the_decision() -> None:
    usage = (rm.Usage("Small", 1, 2), rm.Usage("PR | @x", 40, 120))
    text = rm.render("2026-11", [rm.Reading("website", True, usage)])
    assert text.splitlines()[-3:] == [
        "| website | all | 41 | 122 | $0 |",
        "| website | `PR    x` | 40 | 120 | $0 |",
        "| website | `Small` | 1 | 2 | $0 |",
    ]
    for part in ("Decision of the owner, 2026-12-12", "$0 on public", "no cap"):
        assert part in text
    assert text.startswith("# ")


@pytest.mark.parametrize("answer", [{"private": True}, rm.HttpError(404, "x")])
def test_a_repository_that_is_not_public_gets_one_issue(answer: Any) -> None:
    reading = rm.read(hub(info=answer), "crm", DAYS)
    assert reading.public is False
    assert "| not free |" in rm.render("2026-11", [reading])
    title = "Runner minutes: VilnaCRM-Org/crm is not public"
    api = hub(issues=[{"title": "other"}])
    assert rm.alert(api, "o/r", [reading]) == [title]
    [(path, sent)] = api.sent
    assert path == "repos/o/r/issues" and sent["title"] == title
    assert "creator=github-actions%5Bbot%5D&state=open" in api.asked[0]
    known = hub(issues=[{"title": title}])
    assert rm.alert(known, "o/r", [reading]) == [] == known.sent


def test_public_and_unknown_repositories_raise_no_alert() -> None:
    api = hub()
    readings = [rm.Reading("crm", public, None) for public in (True, None)]
    assert rm.alert(api, "o/r", readings) == [] == api.asked


def test_main_takes_the_last_full_month_and_alerts_on_request(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GH_TOKEN", "t")
    api = hub(info={"private": True})
    monkeypatch.setattr(rm, "GitHub", lambda _token, _opener: api)
    now = datetime(2027, 1, 3, tzinfo=UTC)
    assert rm.main(["--month", ""], now) == 0
    assert capsys.readouterr().out.startswith("# Runner minutes of 2026-12\n")
    assert rm.main(["--section"], now) == 0
    assert capsys.readouterr().out.startswith("## Runner minutes of 2026-12\n")
    assert any("created=2026-12-01..2026-12-31&" in path for path in api.asked)
    assert api.sent == []
    assert rm.main(["--month", "2028-02", "--alert-repo", "o/r"], now) == 0
    assert any("created=2028-02-01..2028-02-29&" in path for path in api.asked)
    out = capsys.readouterr().out
    assert out.count("New issue:") == len(rm.REPOSITORIES) == len(api.sent)


def test_main_reports_a_wrong_month_and_a_failed_alert(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert rm.main(["--month", "2026-13"]) == 1
    assert "::error::the month has the form YYYY-MM" in capsys.readouterr().out
    monkeypatch.setenv("GH_TOKEN", "t")
    api = hub(info={"private": True}, issues=rm.HttpError(403, "issues"))
    monkeypatch.setattr(rm, "GitHub", lambda _token, _opener: api)
    assert rm.main(["--alert-repo", "o/r"]) == 1
    assert "::error::HTTP 403 for issues" in capsys.readouterr().out


def test_the_workflow_is_monthly_guarded_and_off_by_default() -> None:
    triggers = DOCUMENT[True]
    assert triggers["schedule"] == [{"cron": "23 5 3 * *"}]
    jobs = DOCUMENT["jobs"]
    assert next(iter(jobs)) == "dispatch-guard"
    assert jobs["dispatch-guard"]["with"] == {"allowlist": "Kravalg,dmytrocraft"}
    report = jobs["report"]
    assert report["if"] == (
        "vars.RUNNER_MINUTES_ENABLED == 'true' && github.ref == 'refs/heads/main' "
        "&& (github.event_name != 'workflow_dispatch' "
        "|| github.triggering_actor == github.actor)"
    )
    assert DOCUMENT["permissions"] == {}
    assert report["permissions"] == {
        "actions": "read",
        "contents": "read",
        "issues": "write",
    }
    assert "secrets." not in WORKFLOW.read_text(encoding="utf-8")
    assert "${{" not in report["steps"][-1]["run"]
