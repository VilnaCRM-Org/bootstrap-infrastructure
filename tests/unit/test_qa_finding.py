"""Tests of the QA findings against a fixture repository (S37.19, issue 745)."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import qa_finding as qa  # noqa: E402

BOT = "vilna-hook-relay[bot]"
RUN = "https://github.com/VilnaCRM-Org/website/actions/runs/51425268929"
DIGEST = "sha256:" + "0a" * 32
SHA = "80f7d411dbc76690fb3a7e662a682472a8a968ba"
ORG_URL = "https://github.com/VilnaCRM-Org"
FAKE = "a1B2" * 10
WORKFLOW = ROOT / ".github/workflows/qa-finding.yml"
TEXT = WORKFLOW.read_text(encoding="utf-8")
DOCUMENT: dict[Any, Any] = yaml.safe_load(TEXT)
JOBS: dict[str, dict[str, Any]] = DOCUMENT["jobs"]


def payload(**changes: Any) -> dict[str, Any]:
    values = {
        "repository": "website",
        "check": "content-check",
        "location": "/en/pricing",
        "environment": "test",
        "image_digest": DIGEST,
        "reproduction": "Open /en/pricing",
        "evidence": [RUN],
        **changes,
    }
    return {name: value for name, value in values.items() if value is not None}


def finding(**changes: Any) -> qa.Finding:
    return qa.parse(json.dumps(payload(**changes)))


class Repo:
    """GitHub as seen by the App: one repository with its issues."""

    def __init__(self, *issues: dict[str, Any], labels: bool = True) -> None:
        self.issues = list(issues)
        self.labels = labels
        self.writes: list[tuple[str, Any]] = []

    def call(self, method: str, path: str, body: Any = None) -> Any:
        if method == "GET":
            url = urlsplit(path)
            query = {key: value[0] for key, value in parse_qs(url.query).items()}
            assert url.path == "repos/VilnaCRM-Org/website/issues"
            assert (query["creator"], query["state"]) == (BOT, "all")
            start = (int(query["page"]) - 1) * qa.PAGE
            return self.issues[start : start + qa.PAGE]
        self.writes.append((path, body))
        if path.endswith("/comments"):
            return {}
        names = body["labels"] if self.labels else []
        return {"number": 50, "labels": [{"name": name} for name in names]}


def issue(number: int, state: str, body: str | None, **more: Any) -> dict[str, Any]:
    return {"number": number, "state": state, "body": body, **more}


def old(number: int, state: str) -> dict[str, Any]:
    return issue(number, state, qa.marker(finding().fingerprint) + "\r\ntext")


def test_a_new_fingerprint_opens_one_issue_with_everything() -> None:
    repo = Repo()
    item = finding(
        experiment_key="new-hero",
        flag_kill_pr="https://github.com/VilnaCRM-Org/website/pull/7",
    )
    assert qa.publish(repo, item, BOT) == "opened VilnaCRM-Org/website#50"
    [(path, sent)] = repo.writes
    assert path == "repos/VilnaCRM-Org/website/issues"
    assert sent["labels"] == ["qa-agent", "bug"]
    assert sent["title"] == "QA finding: content-check at /en/pricing"
    assert sent["body"].splitlines()[0] == qa.marker(item.fingerprint)
    for part in (
        "- Environment: test",
        f"- Image: `{DIGEST}`",
        "- Experiment: `new-hero`",
        "- Pull request that kills the flag: https://github.com/",
        f"- Evidence: {RUN}",
        "```text\nOpen /en/pricing\n```",
    ):
        assert part in sent["body"]
    assert "Regression" not in sent["body"]


def test_an_open_issue_gets_a_comment_and_no_second_issue() -> None:
    repo = Repo(old(9, "open"), old(8, "closed"), old(3, "open"))
    assert qa.publish(repo, finding(), BOT) == "commented on VilnaCRM-Org/website#3"
    [(path, sent)] = repo.writes
    assert path == "repos/VilnaCRM-Org/website/issues/3/comments"
    assert RUN in sent["body"] and "Experiment" not in sent["body"]


def test_a_closed_issue_is_linked_as_a_regression() -> None:
    repo = Repo(old(9, "closed"), old(3, "closed"))
    assert qa.publish(repo, finding(), BOT) == "opened VilnaCRM-Org/website#50"
    assert "Regression of #9, which is closed." in repo.writes[0][1]["body"]


def test_only_the_first_line_of_an_issue_names_its_finding() -> None:
    first = qa.marker(finding().fingerprint)
    # Another finding may carry this marker in its text to swallow this one.
    others = [issue(2, "open", f"<!-- other -->\n{first}"), issue(1, "open", None)]
    others.append(issue(4, "open", first, pull_request={}))
    repo = Repo(*others)
    assert qa.publish(repo, finding(), BOT).startswith("opened")


def test_the_lookup_reads_every_page() -> None:
    filler = [issue(1000 - n, "open", "x") for n in range(qa.PAGE)]
    repo = Repo(*filler, old(5, "open"))
    assert qa.publish(repo, finding(), BOT) == "commented on VilnaCRM-Org/website#5"


def test_an_issue_without_its_labels_is_an_error() -> None:
    with pytest.raises(qa.FindingError, match="website#50 is open but has no labels"):
        qa.publish(Repo(labels=False), finding(), BOT)


@pytest.mark.parametrize(
    "location",
    [
        "tests/e2e/checkout-flow-for-guest-users-v2.spec.ts:10",
        "src/token-store:12",
        "components/password-reset:30",
        "/checkout-button-colour-test-2027-q1",
    ],
)
def test_an_ordinary_place_is_no_token(location: str) -> None:
    assert finding(location=location).values["location"] == location


@pytest.mark.parametrize("word", ["a1b2-" * 7 + "c3d4", "1234-" * 7 + "abcd"])
def test_a_key_in_short_blocks_is_still_a_token(word: str) -> None:
    assert qa.redact(f"x {word} y") == f"x {qa.REDACTED} y"


def test_the_fingerprint_follows_the_fault_and_not_the_image() -> None:
    same = finding(environment="prod", image_digest="sha256:" + "1" * 64)
    assert same.fingerprint == finding().fingerprint
    text = b"website\ncontent-check\n/en/pricing"
    assert same.fingerprint == hashlib.sha256(text).hexdigest()
    for change in ({"check": "axe"}, {"location": "/uk"}, {"repository": "crm"}):
        assert finding(**change).fingerprint != same.fingerprint


@pytest.mark.parametrize(
    "name", [name for name, (_, required) in qa.FIELDS.items() if required]
)
def test_a_missing_field_is_refused(name: str) -> None:
    with pytest.raises(qa.FindingError, match=f"{name} is missing"):
        finding(**{name: None})


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"evidence": None}, "evidence needs 1 to 10"),
        ({"evidence": []}, "evidence needs"),
        ({"evidence": [RUN] * 11}, "evidence needs"),
        ({"evidence": [1]}, "link in evidence has the wrong form"),
        ({"evidence": ["https://example.com/x"]}, "wrong form"),
        ({"evidence": [RUN + "?token=1"]}, "wrong form"),
        ({"evidence": [f"{ORG_URL}/../evil/repo/releases"]}, "wrong form"),
        ({"evidence": [f"{ORG_URL}/website/../../evil/repo"]}, "wrong form"),
        ({"evidence": [f"{ORG_URL}/website/a/.."]}, "wrong form"),
        ({"evidence": [f"{ORG_URL}/website/./a"]}, "wrong form"),
        ({"flag_kill_pr": f"{ORG_URL}/../pull/1"}, "flag_kill_pr"),
        ({"evidence": [f"{RUN}/{FAKE}"]}, "link in evidence looks like a token"),
        ({"location": f"/{FAKE}"}, "location looks like a token"),
        ({"location": "/en @Kravalg"}, "location"),
        ({"check": "a\nb"}, "check"),
        ({"environment": "staging"}, "environment"),
        ({"image_digest": "latest"}, "image_digest"),
        ({"reproduction": " \n "}, "reproduction"),
        ({"reproduction": "x" * 8001}, "reproduction"),
        ({"experiment_key": 5}, "experiment_key"),
        ({"flag_kill_pr": RUN}, "flag_kill_pr"),
        ({"repository": "teams"}, "not on the list"),
        ({"repository": "../crm"}, "repository"),
        ({"surprise": "x"}, "unknown field"),
    ],
)
def test_a_wrong_payload_is_refused(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(qa.FindingError, match=message) as caught:
        finding(**changes)
    assert FAKE not in str(caught.value)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "no JSON"),
        ("[" * 10_000, "no JSON"),
        ("[]", "no JSON object"),
        ("x" * 20_001, "more than 20000"),
    ],
)
def test_a_payload_that_is_no_object_is_refused(text: str, message: str) -> None:
    with pytest.raises(qa.FindingError, match=message):
        qa.parse(text)


def test_every_service_of_the_catalog_and_the_platform_can_get_a_finding() -> None:
    for name in ("website", "crm", "bootstrap-infrastructure"):
        assert finding(repository=name).values["repository"] == name


@pytest.mark.parametrize(
    "text",
    [
        f"curl -H 'x-vilna-shadow: {FAKE[:8]}' https://vilnacrmtest.com",
        f"X-Vilna-Synthetic={FAKE[:8]}",
        f'{{"access_token": "{FAKE[:8]}"}}',
        f"Authorization: Basic {FAKE[:8]}",
        f"run --api-key {FAKE[:8]}",
        f"bearer {FAKE[:8]}",
        f"https://user:{FAKE[:8]}@example.com/",
        f"ghs_{FAKE[:20]}",
        f"github_pat_{FAKE}",
        f"eyJ{FAKE[:8]}.eyJ{FAKE[:8]}.{FAKE[:8]}",
        f"-----BEGIN KEY-----\n{FAKE[:8]}\n-----END KEY-----",
        f"-----BEGIN KEY-----\n{FAKE[:8]}",
        f"the value {FAKE} was used",
        "0a" * 32,
        # A hidden character must not split a token.
        f"ghs_\u200b{FAKE[:20]}",
    ],
)
def test_token_patterns_are_redacted(text: str) -> None:
    shown = qa.as_data(text)
    assert qa.REDACTED in shown
    assert FAKE[:8] not in shown and "0a0a" not in shown


def test_ordinary_text_stays_readable() -> None:
    text = f"commit {SHA}\nimage {DIGEST}\n{'long-word-' * 5}\tdone"
    assert qa.as_data(text) == f"```text\n{text}\n```"


def test_text_cannot_leave_its_block() -> None:
    text = "```\n@Kravalg $(id) `x`\n`````\n<img src=x>\u202e\x1b\r"
    shown = qa.as_data(text).split("\n")
    assert shown[0] == "``````text" and shown[-1] == "``````"
    assert not any(line.startswith("``````") for line in shown[1:-1])
    assert not set("\u202e\x1b\r") & set("".join(shown))


def test_check_writes_the_outputs_and_needs_no_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.setenv("PAYLOAD", json.dumps(payload()))
    output = tmp_path / "output"
    assert qa.main(["check"]) == 0
    assert qa.main(["check", "--github-output", str(output)]) == 0
    assert output.read_text() == (
        f"repository=website\nfingerprint={finding().fingerprint}\n"
    )
    assert "valid finding for website" in capsys.readouterr().out
    monkeypatch.delenv("PAYLOAD")
    assert qa.main(["check"]) == 1
    assert "::error::the payload is no JSON" in capsys.readouterr().out


def test_open_publishes_with_the_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PAYLOAD", json.dumps(payload()))
    monkeypatch.setenv("GH_TOKEN", "app-token")
    tokens: list[str] = []

    def client(token: str, _opener: Any) -> Repo:
        tokens.append(token)
        return Repo()

    monkeypatch.setattr(qa, "GitHub", client)
    assert qa.main(["open", "--bot", BOT]) == 0
    assert tokens == ["app-token"]
    assert "opened VilnaCRM-Org/website#50" in capsys.readouterr().out


SAME_ACTOR = (
    "(github.event_name != 'workflow_dispatch' "
    "|| github.triggering_actor == github.actor)"
)


def test_the_workflow_is_guarded_and_off_by_default() -> None:
    assert set(DOCUMENT[True]) == {"workflow_call", "workflow_dispatch"}
    assert next(iter(JOBS)) == "dispatch-guard"
    guard = JOBS["dispatch-guard"]
    assert guard["uses"] == "./.github/workflows/dispatch-guard.yml"
    assert guard["with"] == {"allowlist": f"{BOT},Kravalg,dmytrocraft"}
    # The guard passes every event that is no dispatch, so the jobs ask for one.
    for name in ("check", "open"):
        assert JOBS[name]["if"] == (
            "vars.QA_FINDING_ENABLED == 'true' && github.ref == 'refs/heads/main' "
            f"&& github.event_name == 'workflow_dispatch' && {SAME_ACTOR}"
        )
    assert JOBS["check"]["needs"] == "dispatch-guard"
    assert JOBS["open"]["needs"] == ["dispatch-guard", "check"]


def test_the_key_is_only_in_the_job_that_opens_the_issue() -> None:
    assert DOCUMENT["permissions"] == {} == JOBS["dispatch-guard"]["permissions"]
    for name in ("check", "open"):
        assert JOBS[name]["permissions"] == {"contents": "read"}
    assert "environment" not in JOBS["check"]
    assert JOBS["open"]["environment"] == "hook-relay"
    assert TEXT.count("secrets.") == 1 and "VILNACRM_APP" not in TEXT
    mint = next(item for item in JOBS["open"]["steps"] if item.get("id") == "app")
    assert mint["with"] == {
        "client-id": "${{ vars.HOOK_RELAY_APP_CLIENT_ID }}",
        "private-key": "${{ secrets.HOOK_RELAY_APP_PRIVATE_KEY }}",
        "owner": "VilnaCRM-Org",
        "repositories": "${{ needs.check.outputs.repository }}",
        "permission-issues": "write",
    }


def test_inputs_reach_the_script_only_through_the_environment() -> None:
    for job in ("check", "open"):
        for step in JOBS[job]["steps"]:
            assert "${{" not in step.get("run", "")
            if "actions/checkout@" in step.get("uses", ""):
                # Called from qa-hooks, `github.repository` is not this one.
                assert step["with"] == {
                    "repository": "VilnaCRM-Org/bootstrap-infrastructure",
                    "ref": "refs/heads/main",
                    "persist-credentials": False,
                }
    assert TEXT.count("inputs.payload") == 2
    assert JOBS["open"]["concurrency"]["cancel-in-progress"] is False


def test_the_documented_payload_is_valid() -> None:
    document = (ROOT / "docs/qa-hooks.md").read_text(encoding="utf-8")
    [example] = re.findall(r"```json\n(.*?)```", document, re.S)
    assert qa.parse(example).values["repository"] == "website"
    for name in (*qa.FIELDS, "evidence"):
        assert f"| `{name}` |" in document
