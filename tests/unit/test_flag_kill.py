"""The plan, the pull request, the notice and the drill of a kill (S37.13)."""

from __future__ import annotations

import io
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _flag_file as ff  # noqa: E402
import _flag_kill_shape as ks  # noqa: E402
import _release_http as web  # noqa: E402
import _run_plan as plans  # noqa: E402
import flag_kill as fk  # noqa: E402
import flag_kill_drill as fd  # noqa: E402
import flag_kill_pr as fp  # noqa: E402
import release_pr as rp  # noqa: E402
from flag_fakes import (  # noqa: E402
    CHECKS,
    HEAD,
    HERO,
    MAIN,
    OTHER,
    PATH,
    SEARCH,
    TEXT,
    FakeGitHub,
    error,
    rules,
)

BOT = "vilna-release[bot]"
BRANCH = f"release/flag-kill-{HERO}-test"
RUN = {"GITHUB_RUN_ID": "7", "GITHUB_RUN_ATTEMPT": "1", "GH_TOKEN": "t"}
INPUTS = {
    "REPOSITORY": "website",
    "EXPERIMENT": HERO,
    "ENVIRONMENT": "test",
    "REASON": "The error rate `doubled` @everyone",
}
ENV = {**RUN, **INPUTS}
KILLED = ks.kill_text(ff.read(TEXT), HERO, "test")
FLAG_EXCEPTIONS = [
    "!deploy/chart/release.yaml",
    "!deploy/flags/prod.yaml",
    "!deploy/flags/test.yaml",
]


def ready(text: str | None = TEXT) -> FakeGitHub:
    """Return a service whose rules let the App merge a kill."""
    api = FakeGitHub(text)
    api.main_rules = rules([*rp.ALL_FILES, *FLAG_EXCEPTIONS], *CHECKS)
    return api


def plan(api: Any, tmp: Path, **env: str) -> tuple[int, dict[str, Any]]:
    """Run the planner; return its exit code and its outputs."""
    output = tmp / "output"
    output.write_text("")
    argv = ["--plan", str(tmp / "plan.json"), "--github-output", str(output)]
    code = fk.main(argv, {**ENV, **env}, api)
    lines = [line.split("=", 1) for line in output.read_text().splitlines()]
    return code, {key: json.loads(value) for key, value in lines}


REFUSED = {"kill": False, "refused": True}


# ------------------------------------------------------------------ plan


def test_the_plan_holds_the_kill_and_writes_nothing(tmp_path: Path) -> None:
    api = ready()
    assert plan(api, tmp_path) == (0, {"kill": True, "refused": False})
    text = (tmp_path / "plan.json").read_text()
    found = fp.KillPlan(**plans.unseal(text, RUN, json.loads(text)["made"]))
    assert (found.text, found.blob, found.path) == (KILLED, "blob-a", PATH)
    assert found.branch == BRANCH and found.reason == INPUTS["REASON"]
    assert api.writes() == []


@pytest.mark.parametrize(
    ("env", "text"),
    [
        ({"REASON": ""}, "reason: must match"),
        ({"REASON": "  "}, "reason: must match"),
        ({"REASON": "a\nb"}, "reason: must match"),
        ({"REASON": "x" * 501}, "reason: has over 500 characters"),
        ({"EXPERIMENT": ""}, "experiment: must match"),
        ({"EXPERIMENT": "website.hero\n"}, "experiment: must match"),
        ({"EXPERIMENT": "../hero"}, "experiment: must match"),
        ({"EXPERIMENT": "website.none"}, "website.none is no flag of"),
        ({"ENVIRONMENT": "staging"}, "environment: must be one of"),
        ({"ENVIRONMENT": "prod"}, "is no flag of deploy/flags/prod.yaml"),
        ({"REPOSITORY": "evil"}, "evil is not in the tenant catalog"),
        ({"REPOSITORY": "a/b"}, "repository: must match"),
        ({"GH_TOKEN": ""}, "GH_TOKEN is not set"),
        ({"GITHUB_RUN_ID": ""}, "GITHUB_RUN_ID"),
    ],
)
def test_a_bad_request_opens_nothing(
    env: dict[str, str], text: str, tmp_path: Path, capsys: Any
) -> None:
    api = ready()
    assert plan(api, tmp_path, **env) == (1, REFUSED)
    assert text in capsys.readouterr().err
    assert api.writes() == [] and not (tmp_path / "plan.json").exists()


def test_a_broken_file_or_flag_is_refused(tmp_path: Path, capsys: Any) -> None:
    broken = TEXT.replace("codeDefault: plain", "codeDefault: blue")
    for text in ("a: [", broken):
        assert plan(ready(text), tmp_path) == (1, REFUSED)
    assert "website.hero cannot be killed: codeDefault" in capsys.readouterr().err


def test_the_lint_has_the_last_word(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.setattr(fk, "only_kill", lambda *_: ["no"])
    assert plan(ready(), tmp_path) == (1, REFUSED)
    assert "flags-lint refuses the kill: no" in capsys.readouterr().err


def test_an_outage_is_no_refusal(tmp_path: Path) -> None:
    api = ready()
    api.failures = {"git/ref": 502}
    assert plan(api, tmp_path) == (1, {})


def test_a_killed_flag_ends_well_only_after_a_kill(tmp_path: Path, capsys: Any) -> None:
    api = ready(KILLED)
    assert plan(api, tmp_path) == (1, REFUSED)
    assert "website.hero is not active in test" in capsys.readouterr().err
    api.pull(HEAD, "somebody", BRANCH, merged_at="now")
    api.pull(HEAD, BOT, BRANCH, state="closed")
    assert plan(api, tmp_path) == (1, REFUSED)
    api.pull(HEAD, BOT, BRANCH, state="closed", merged_at="now")
    assert plan(api, tmp_path) == (0, {"kill": False, "refused": False})
    assert "is killed already; nothing to do" in capsys.readouterr().out


# ------------------------------------------------------------------ open and merge


class Clock:
    def __init__(self) -> None:
        self.now, self.pauses = 0.0, 0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.pauses += 1


def kill_plan(**values: str) -> fp.KillPlan:
    inputs = {key.lower(): value for key, value in INPUTS.items()}
    return fp.KillPlan(**{**inputs, "blob": "blob-a", "text": KILLED, **values})


def publish(api: FakeGitHub, clock: Clock | None = None, **values: str) -> str:
    clock = clock or Clock()
    github = web.GitHub("t", api)
    publisher = fp.KillPublisher(github, BOT, clock=clock, sleep=clock.sleep)
    return publisher.kill(kill_plan(**values))


def test_the_kill_is_opened_and_merged_with_its_checked_commit() -> None:
    api, clock = ready(), Clock()
    api.merge_answers = [405, 409, 502]
    text = publish(api, clock)
    assert text == "https://github.com/VilnaCRM-Org/website/pull/1 is merged"
    assert clock.pauses == 3
    assert api.trees[HEAD][PATH] == ("100644", KILLED)
    assert api.writes()[:4] == [
        f"DELETE website/git/refs/heads/{BRANCH}",
        "POST website/git/refs",
        f"PUT website/contents/{PATH}",
        "POST website/pulls",
    ]
    bodies = [body for verb, path, body in api.calls if path.endswith("/merge")]
    assert bodies == [{"sha": HEAD, "merge_method": "squash"}] * 4
    opened = next(body for _, path, body in api.calls if path == "website/pulls")
    assert opened["title"] == "fix(#739): kill website.hero in test"
    assert opened["maintainer_can_modify"] is False
    # The reason is code, so it mentions nobody.
    assert "Reason: `The error rate 'doubled' @everyone`" in opened["body"]


def test_without_the_right_rules_the_pull_request_stays_open() -> None:
    loose = rules([*rp.ALL_FILES, *FLAG_EXCEPTIONS], *CHECKS)
    del loose[-1]["parameters"]["strict_required_status_checks_policy"]
    for main_rules, missing in (
        ([], "the rules of main, the required check release / Release shape"),
        (rules([*rp.ALL_FILES, *FLAG_EXCEPTIONS], CHECKS[0]), CHECKS[1]),
        (rules([*rp.ALL_FILES, FLAG_EXCEPTIONS[0]], *CHECKS), "a review by a person"),
        (loose, "up-to-date branches (strict)"),
    ):
        api = ready()
        api.main_rules = main_rules
        with pytest.raises(rp.RefusedError, match="waits for a person") as caught:
            publish(api)
        assert missing in str(caught.value)
        assert api.pulls[0]["state"] == "open"
        assert not any(item.endswith("/merge") for item in api.writes())
    api = ready()
    api.bypass, api.branch_rules = "always", []
    with pytest.raises(rp.RefusedError, match="that bind the App, the rules of rel"):
        publish(api)


def test_a_failed_check_ends_the_wait_and_leaves_the_pull_request() -> None:
    api, clock = ready(), Clock()
    api.merge_answers = [405] * 1000
    with pytest.raises(rp.RefusedError, match="could not be merged for 7 minutes"):
        publish(api, clock)
    assert api.pulls[0]["state"] == "open"
    assert clock.now <= fp.MERGE_WAIT


def test_a_second_dispatch_finds_the_open_kill() -> None:
    api = ready()
    api.commit(HEAD, KILLED)
    api.pull(HEAD, BOT, BRANCH)
    api.merge_answers = [405]
    assert publish(api).endswith("/pull/1 of an earlier run is open")
    assert publish(api).endswith("/pull/1 of an earlier run is merged")
    assert len(api.pulls) == 1
    api = ready()
    api.commit(HEAD, KILLED)
    api.pull(HEAD, BOT, BRANCH)
    api.main_rules = []
    assert publish(api).endswith("is open")
    assert api.writes() == []


def test_an_open_kill_behind_main_is_replaced() -> None:
    api = ready()
    old = "d" * 40
    api.trees[OTHER] = api.trees[MAIN]
    api.commit(old, KILLED, OTHER)
    api.pull(old, BOT, BRANCH)
    assert publish(api).endswith("/pull/2 is merged")
    assert api.pulls[0]["state"] == "closed"


def test_nothing_is_done_when_main_has_moved() -> None:
    api = ready(KILLED)
    assert publish(api) == f"{HERO} is killed already; nothing to do"
    for text, blob in ((TEXT, "blob-x"), (None, "blob-a")):
        api = ready(text)
        with pytest.raises(rp.RefusedError, match="has changed meanwhile"):
            publish(api, blob=blob)
        assert api.writes() == []


def test_a_pull_request_with_another_change_is_closed() -> None:
    class Odd(FakeGitHub):
        def commit(self, sha: str, text: str, parent: str = MAIN) -> None:
            super().commit(sha, text, parent)
            self.trees[sha]["src/a.ts"] = ("100644", "bad")

    api = Odd()
    api.main_rules = ready().main_rules
    with pytest.raises(rp.RefusedError, match="#1 is not exactly the kill; closed"):
        publish(api)
    assert api.pulls[0]["state"] == "closed"


def test_a_new_commit_during_the_check_stops_it() -> None:
    api = ready()
    api.commit(HEAD, KILLED)
    item = api.pull(HEAD, BOT, BRANCH)
    answer = api.answer

    def moving(verb: str, path: str, body: Any) -> Any:
        found = json.loads(json.dumps(answer(verb, path, body)))
        if path == "pulls/1":
            item["head"]["sha"] = OTHER
        return found

    api.answer = moving  # ty: ignore[invalid-assignment]
    with pytest.raises(rp.RefusedError, match="#1 changed while it was checked"):
        publish(api)


def test_the_open_command_takes_the_sealed_plan(tmp_path: Path, capsys: Any) -> None:
    api = ready()
    assert plan(api, tmp_path)[0] == 0
    argv = ["open", "--plan", str(tmp_path / "plan.json"), "--bot", BOT]
    assert fp.main(argv, RUN, api) == 0
    assert "/pull/1 is merged" in capsys.readouterr().out
    assert fp.main(argv, {**RUN, "GITHUB_RUN_ID": "8"}, api) == 1
    assert fp.main(argv, {**RUN, "GH_TOKEN": ""}, api) == 1
    assert "GH_TOKEN is not set" in capsys.readouterr().err


# ------------------------------------------------------------------ notice


class Issues:
    def __init__(self, *items: tuple[int, str, str]) -> None:
        self.items = [
            {"number": number, "title": title, "user": {"login": login}}
            for number, title, login in items
        ]
        self.posts: list[tuple[str, Any]] = []

    def __call__(self, message: Any, timeout: float) -> io.BytesIO:
        prefix = "https://api.github.com/repos/VilnaCRM-Org/bootstrap-infrastructure/"
        path = message.full_url.removeprefix(prefix)
        if message.get_method() == "POST":
            self.posts.append((path, json.loads(message.data)))
            return io.BytesIO(b'{"number": 9}')
        assert "state=open&creator=github-actions%5Bbot%5D" in path
        return io.BytesIO(json.dumps(self.items).encode())


def test_a_pending_kill_has_one_issue(capsys: Any) -> None:
    title = f"Flag kill pending: {HERO} (test)"
    argv = ["notify", "--run-url", "https://run"]
    issues = Issues((3, title, "somebody"), (4, "Other", fp.NOTICE_BOT))
    assert fp.main(argv, ENV, issues) == 0
    path, body = issues.posts[0]
    assert (path, body["title"]) == ("issues", title)
    for part in ("@Kravalg", "https://run", BRANCH, "`The error rate 'doubled'"):
        assert part in body["body"]
    known = Issues((3, title, fp.NOTICE_BOT))
    assert fp.main(argv, ENV, known) == 0
    assert known.posts[0][0] == "issues/3/comments"
    assert capsys.readouterr().out == "opened #9\ncommented on #3\n"
    assert fp.main(argv, {**ENV, "ENVIRONMENT": "x"}, known) == 1


@pytest.mark.parametrize("broken", [False, True])
def test_slack_hears_of_a_pending_kill_too(capsys: Any, broken: bool) -> None:
    hook = "https://hooks.slack.com/services/T0/B0/hidden"
    issues, told = Issues(), []

    def opener(message: Any, timeout: float) -> Any:
        if message.full_url != hook:
            return issues(message, timeout)
        assert "Authorization" not in message.headers
        told.append(json.loads(message.data))
        if broken:
            raise error(500)
        return io.BytesIO(b"ok")

    argv = ["notify", "--run-url", "https://run"]
    env = {**ENV, "SLACK_WEBHOOK_URL": hook}
    assert fp.main(argv, env, opener) == int(broken)
    # The issue is there in both cases, and Slack gets no text of the caller.
    assert len(issues.posts) == 1
    text = f"The kill of {HERO} (website, test) is not merged: https://run"
    assert told == [{"text": text}]
    output = capsys.readouterr()
    assert "opened #9" in output.out and "hidden" not in output.out + output.err
    env["SLACK_WEBHOOK_URL"] = "https://example.com/services/hidden"
    assert fp.main(argv, env, opener) == 1
    assert len(told) == 1
    assert "hidden" not in capsys.readouterr().err


# ------------------------------------------------------------------ drill


class Relay(Clock):
    """The relay and the dispatch; a kill is live ``delay`` seconds later."""

    def __init__(self, *delays: float, users: int = 3) -> None:
        super().__init__()
        self.delays, self.users = list(delays), users
        self.killed: dict[str, float] = {}
        self.inputs: list[dict[str, str]] = []
        self.broken = 0

    def __call__(self, message: Any = None, timeout: float = 0) -> Any:
        if message is None:
            return self.now
        body = json.loads(message.data)
        if "actions/workflows/flag-kill.yml/dispatches" in message.full_url:
            assert body["ref"] == "refs/heads/main"
            self.inputs.append(body["inputs"])
            self.killed[body["inputs"]["experiment"]] = self.now + self.delays.pop(0)
            return io.BytesIO(b"")
        assert message.full_url.startswith("http://relay/ofrep/v1/evaluate/flags/")
        if self.broken:
            self.broken -= 1
            raise error(500)
        key = message.full_url.rpartition("/")[2]
        user = int(body["context"]["targetingKey"].partition("-")[2])
        live = user >= self.users and self.now < self.killed.get(key, 1e9)
        return io.BytesIO(json.dumps({"variant": "blue" if live else "ctl"}).encode())


def drill(relay: Relay, *keys: str) -> list[float]:
    github = web.GitHub("t", relay)
    found = fd.Drill(github, "http://relay", "ctl", clock=relay, sleep=relay.sleep)
    return found.run("website", keys)


def test_the_drill_measures_from_the_dispatch_to_control() -> None:
    relay = Relay(50, 118.5, 700)
    relay.broken = 2
    seconds = drill(relay, "website.a", "website.b", "website.c")
    assert seconds == [50, 119, 600]
    assert relay.inputs[1] == {
        "repository": "website",
        "experiment": "website.b",
        "environment": "test",
        "reason": "Drill 2 of 3 (S37.13)",
    }
    text = fd.report(["website.a", "website.b", "website.c"], seconds)
    assert "| `website.b` | 119 | yes |" in text
    assert "| `website.c` | 600 | **no** |" in text
    assert text.endswith("Runs: 3. Maximum: 600 s. Median: 119 s.")


def test_a_drill_starts_nothing_when_one_experiment_does_not_run() -> None:
    relay = Relay(1, users=fd.USERS)
    with pytest.raises(rp.RefusedError, match="website.a serves only ctl"):
        drill(relay, "website.a")
    assert relay.inputs == []


def test_the_drill_command(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    argv = ["--repository", "website", "--relay", "http://relay/", HERO]
    assert fd.main(argv, {}, Relay()) == 1
    for seconds, code in ((120.0, 0), (121.0, 1)):
        monkeypatch.setattr(fd.Drill, "run", lambda *_, value=seconds: [value])
        assert fd.main(argv, {"GH_TOKEN": "t"}, Relay()) == code
    assert "Maximum: 121 s" in capsys.readouterr().out


# ------------------------------------------------------------------ workflow

WORKFLOW = ROOT / ".github/workflows/flag-kill.yml"
RAW = WORKFLOW.read_text(encoding="utf-8")
DOCUMENT: dict[Any, Any] = yaml.safe_load(RAW)
JOBS: dict[str, dict[str, Any]] = DOCUMENT["jobs"]
SAME_ACTOR = (
    "(github.event_name != 'workflow_dispatch' "
    "|| github.triggering_actor == github.actor)"
)
SWITCH = "vars.FLAG_KILL_ENABLED == 'true'"


def test_only_the_listed_callers_can_kill() -> None:
    assert set(DOCUMENT[True]) == {"workflow_dispatch"}
    guard = JOBS["dispatch-guard"]
    assert next(iter(JOBS)) == "dispatch-guard"
    assert guard["with"] == {
        "allowlist": "vilna-dispatch[bot],vilna-hook-relay[bot],Kravalg,dmytrocraft"
    }
    for name in ("plan", "open", "notify"):
        assert "dispatch-guard" in JOBS[name]["needs"]
        for part in (SWITCH, "github.ref == 'refs/heads/main'", SAME_ACTOR):
            assert part in JOBS[name]["if"].split(" && "), (name, part)


def test_the_inputs_reach_the_scripts_only_through_the_environment() -> None:
    inputs = DOCUMENT[True]["workflow_dispatch"]["inputs"]
    assert set(inputs) == set(fp.INPUTS)
    assert all(item["required"] for item in inputs.values())
    assert sorted(inputs["repository"]["options"]) == rp.catalog_services(ROOT)
    # The step before the token of the App knows the same services.
    steps = {step.get("name"): step for step in JOBS["open"]["steps"]}
    run = steps["Refuse a run without a known service"]["run"]
    for name in [*rp.catalog_services(ROOT), "evil", ""]:
        code = subprocess.run(
            ["bash", "-c", run], env={"REPOSITORY": name}, check=False
        ).returncode
        assert (code == 0) is (name in rp.catalog_services(ROOT)), name
    assert DOCUMENT["env"] == {
        name.upper(): "${{ inputs." + name + " }}" for name in fp.INPUTS
    }
    for job in ("plan", "open", "notify"):
        for step in JOBS[job]["steps"]:
            assert "${{" not in step.get("run", "")


def test_the_app_key_is_only_in_the_job_that_merges() -> None:
    assert DOCUMENT["permissions"] == {}
    assert [name for name, job in JOBS.items() if "environment" in job] == ["open"]
    assert JOBS["open"]["environment"] == "release"
    assert set(re.findall(r"secrets\.(\w+)", RAW)) == {
        "RELEASE_APP_PRIVATE_KEY",
        "FLAG_KILL_SLACK_WEBHOOK_URL",
    }
    assert "secrets." not in json.dumps(JOBS["plan"])
    assert "RELEASE_APP" not in json.dumps(JOBS["notify"])
    assert json.dumps(JOBS["open"]).count("secrets.") == 1
    mint = next(step for step in JOBS["open"]["steps"] if step.get("id") == "app")
    assert mint["with"] == {
        "client-id": "${{ vars.RELEASE_APP_CLIENT_ID }}",
        "private-key": "${{ secrets.RELEASE_APP_PRIVATE_KEY }}",
        "owner": "VilnaCRM-Org",
        "repositories": "${{ env.REPOSITORY }}",
        "permission-contents": "write",
        "permission-pull-requests": "write",
    }
    for name in ("open", "notify"):
        for step in JOBS[name]["steps"]:
            for word in ("pip ", "uv ", "curl", "npm", "docker"):
                assert word not in step.get("run", "")
    assert JOBS["plan"]["permissions"] == {"contents": "read"}
    assert JOBS["open"]["permissions"] == {"contents": "read"}
    assert JOBS["notify"]["permissions"] == {"contents": "read", "issues": "write"}


def test_no_kill_can_push_another_one_out_of_the_queue() -> None:
    assert "concurrency" not in DOCUMENT
    group = JOBS["open"]["concurrency"]
    assert group["cancel-in-progress"] is False
    for name in ("repository", "environment", "experiment"):
        assert "inputs." + name in group["group"]
    assert fp.MERGE_WAIT + 2 * 60 <= JOBS["open"]["timeout-minutes"] * 60 <= 600


def test_a_refused_request_opens_no_notice() -> None:
    condition = JOBS["notify"]["if"]
    assert condition.startswith("always() && needs.dispatch-guard.result == 'success'")
    assert "needs.plan.outputs.refused != 'true'" in condition
    for name in ("plan", "open"):
        assert (
            f"""contains(fromJSON('["failure","cancelled"]'), needs.{name}.result)"""
            in (condition)
        )


def test_the_search_flag_of_the_fixture_can_be_killed_too(tmp_path: Path) -> None:
    assert plan(ready(), tmp_path, EXPERIMENT=SEARCH)[1]["kill"] is True
