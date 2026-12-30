"""Unit tests of the external host probe (issue 392) and of its workflow."""

from __future__ import annotations

import email.message
import sys
import types
import urllib.error
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import contabo_site_probe as probe  # noqa: E402

STACKS = ROOT / "pulumi" / "clusters"
WORKFLOW = ROOT / ".github" / "workflows" / "contabo-site-probe.yml"
LOGIN = "https://team.cloudflareaccess.com/cdn-cgi/access/login/x"


class _Answer:
    """A context manager with a status, like the answer of urllib."""

    def __init__(self, status: int) -> None:
        self.status = status

    def __enter__(self) -> _Answer:
        return self

    def __exit__(self, *_: object) -> None:
        return None


def _opener(
    status: int, location: str | None = None, challenge: str | None = None
) -> Any:
    """Return an opener that answers like ``default_opener`` does."""

    def open_(call: Any, timeout: int) -> _Answer:
        assert timeout == probe.TIMEOUT
        if status == 200:
            return _Answer(status)
        headers = email.message.Message()
        if location:
            headers["Location"] = location
        if challenge:
            headers["WWW-Authenticate"] = challenge
        raise urllib.error.HTTPError(call.full_url, status, "x", headers, None)

    return open_


def _config(stack: str, change: Any = None) -> str:
    document = yaml.safe_load((STACKS / f"Pulumi.{stack}.yaml").read_text("utf-8"))
    if change:
        document["config"]["contabo-clusters:zeroTrust"]["publicHosts"].update(change)
    return yaml.safe_dump(document)


def _targets(text: str, stack: str, teams: Any = None) -> list[probe.Target]:
    return probe.targets(probe.guard.parse_stack_config(text, stack), teams or {})


def test_hosts_of_the_test_stack() -> None:
    zone = "vilnacrmtest.com"
    settings = yaml.safe_load(_config("rehearsal"))["config"]
    page = settings["contabo-clusters:zeroTrust"]["statusPage"]
    team = page["teamDomain"].removesuffix(".cloudflareaccess.com")
    config = probe.guard.parse_stack_config(_config("rehearsal"), "rehearsal")
    assert probe.targets(config, probe.access_teams([config])) == [
        probe.Target(f"api.{zone}", True, team),
        probe.Target(f"app.{zone}", False),
        probe.Target(f"cluster.{zone}", True, team, agents=True),
        probe.Target(f"cluster.{zone}", True, team, agents=True, path="/mcp-readonly"),
        probe.Target(f"kube-rehearsal-1.{zone}", True, team),
        probe.Target(f"status.{zone}", True, team),
        probe.Target("uptime.vilnacrm.com", False),
        probe.Target(zone, False),
        probe.Target(f"www.{zone}", False),
    ]


def test_prod_hosts_must_ask_for_a_login_of_the_same_team() -> None:
    main = probe.guard.parse_stack_config(_config("main"), "main")
    test = probe.guard.parse_stack_config(_config("rehearsal"), "rehearsal")
    teams = probe.access_teams([main, test])
    assert teams == {main.account_id: test.status_access_team}
    logins = [target for target in probe.targets(main, teams) if target.login]
    assert logins
    assert {target.team for target in logins} == {test.status_access_team}


def test_prod_gets_the_team_from_the_test_stack_without_its_own_view() -> None:
    document = yaml.safe_load(_config("main"))
    zone = document["config"]["contabo-clusters:zeroTrust"]
    zone["clusterView"].update(enabled=False, serve=False, logs=False)
    main = probe.guard.parse_stack_config(yaml.safe_dump(document), "main")
    test = probe.guard.parse_stack_config(_config("rehearsal"), "rehearsal")
    assert probe.access_teams([main]) == {}
    teams = probe.access_teams([main, test])
    assert teams == {main.account_id: test.status_access_team}


def test_a_login_without_a_known_team_is_a_problem() -> None:
    target = probe.Target("a.test", True)
    found = probe.problem(_opener(302, LOGIN), target)
    assert found == "no stack file names the Access team of its account"


def test_public_hosts_count_only_while_they_are_served() -> None:
    on = {"enabled": True, "serve": True, "hosts": list(probe.guard.PUBLIC_KEYS)}
    public = [t for t in _targets(_config("main", on), "main") if not t.login]
    assert public == [
        probe.Target("api.vilnacrm.com", False, gateway=True),
        probe.Target("app.vilnacrm.com", False),
        probe.Target("vilnacrm.com", False),
        probe.Target("www.vilnacrm.com", False),
    ]
    off = on | {"serve": False}
    assert all(t.login for t in _targets(_config("main", off), "main"))


def test_the_api_of_test_must_ask_for_a_login_as_soon_as_it_has_a_name() -> None:
    team = "team.cloudflareaccess.com"
    login = {"apiLogin": {"enabled": True, "teamDomain": team}}
    host = "api.vilnacrmtest.com"

    def found(*hosts: str) -> list[probe.Target]:
        text = _config("rehearsal", login | {"hosts": ["apex", *hosts]})
        return [item for item in _targets(text, "rehearsal") if item.host == host]

    assert found() == []
    assert found("api") == [probe.Target(host, True)]


def test_the_gateway_of_test_must_ask_for_the_login() -> None:
    """An open gateway is no good answer there; the guard refuses it without a login."""
    team = "team.cloudflareaccess.com"
    on = {"hosts": ["apex", "api"], "apiLogin": {"enabled": True, "teamDomain": team}}
    config = probe.guard.parse_stack_config(_config("rehearsal", on), "rehearsal")
    teams = probe.access_teams([config])
    host = "api.vilnacrmtest.com"
    (found,) = [t for t in probe.targets(config, teams) if t.host == host]
    assert (found.login, found.gateway) == (True, False)
    assert probe.problem(_opener(200), found) is not None
    login_page = f"https://{found.team}.cloudflareaccess.com/x"
    assert probe.problem(_opener(302, login_page), found) is None


def test_the_gateway_has_its_own_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(probe.gateway, "problem", lambda _, host: f"asked {host}")
    target = probe.Target("api.a.test", False, gateway=True)
    assert probe.problem(_opener(200), target) == "asked api.a.test"


@pytest.mark.parametrize("enabled", [True, False])
def test_the_uptime_page_counts_while_test_has_its_route(enabled: bool) -> None:
    """Its record is in the prod stack, but the test stack opens and closes it."""
    page = {
        "enabled": enabled,
        "tunnelId": "0123abcd-0123-4abc-8abc-0123456789ab",
    }
    hosts = {}
    for stack in ("main", "rehearsal"):
        document = yaml.safe_load(_config(stack))
        document["config"]["contabo-clusters:zeroTrust"]["uptimePage"] = page
        found = _targets(yaml.safe_dump(document), stack)
        hosts[stack] = [t for t in found if t.host.startswith("uptime.")]
    want = [probe.Target("uptime.vilnacrm.com", False)] if enabled else []
    assert hosts == {"main": [], "rehearsal": want}


@pytest.mark.parametrize(
    ("status", "location", "login", "good"),
    [
        (200, None, False, True),
        (404, None, False, False),
        (302, LOGIN, False, False),
        (302, LOGIN, True, True),
        (200, None, True, False),
        (302, "https://cloudflareaccess.com.example/x", True, False),
        (302, None, True, False),
        (403, LOGIN, True, False),
    ],
)
def test_one_answer(status: int, location: str | None, login: bool, good: bool) -> None:
    found = probe.problem(
        _opener(status, location), probe.Target("a.test", login, "team")
    )
    assert (found is None) is good


def test_the_login_of_a_foreign_team_is_a_problem() -> None:
    opener = _opener(302, LOGIN)
    assert probe.problem(opener, probe.Target("a.test", True, "team")) is None
    assert probe.problem(opener, probe.Target("a.test", True, "other")) is not None


CHALLENGE = (
    'Bearer realm="x", resource_metadata='
    '"https://a.test/.well-known/oauth-protected-resource"'
)


@pytest.mark.parametrize(
    ("status", "challenge", "agents", "good"),
    [
        (401, CHALLENGE, True, True),
        (401, CHALLENGE, False, False),
        (401, None, True, False),
        (401, 'Basic realm="https://a.test/.well-known/"', True, False),
        (401, CHALLENGE.replace("a.test", "b.test"), True, False),
        (200, None, True, False),
        (403, CHALLENGE, True, False),
    ],
)
def test_the_host_of_the_agents_may_ask_for_a_login_with_401(
    status: int, challenge: str | None, agents: bool, good: bool
) -> None:
    target = probe.Target("a.test", True, "team", agents)
    found = probe.problem(_opener(status, None, challenge), target)
    assert (found is None) is good


def test_the_path_of_the_agents_is_asked() -> None:
    asked: list[str] = []

    def open_(call: Any, timeout: int) -> _Answer:
        asked.append(call.full_url)
        return _Answer(200)

    target = probe.Target("a.test", True, "team", True, probe.AGENT_PATH)
    assert probe.problem(open_, target) is not None
    assert asked == ["https://a.test/mcp-readonly"]


def test_the_view_names_the_team_too() -> None:
    main = probe.guard.parse_stack_config(_config("main"), "main")
    teams = probe.access_teams([main])
    assert teams == {main.account_id: "billowing-feather-7733"}
    team = "billowing-feather-7733"
    found = [t for t in probe.targets(main, teams) if t.host == "cluster.vilnacrm.com"]
    assert found == [
        probe.Target("cluster.vilnacrm.com", True, team, agents=True),
        probe.Target("cluster.vilnacrm.com", True, team, True, probe.AGENT_PATH),
    ]


def test_a_network_error_is_a_problem() -> None:
    def broken(*_: object, **__: object) -> None:
        raise TimeoutError

    assert probe.problem(broken, probe.Target("a.test", False)) == "TimeoutError"


def test_a_short_failure_is_tried_again() -> None:
    openers = iter([_opener(502), _opener(200)])
    pauses: list[float] = []

    def flaky(call: Any, timeout: int) -> Any:
        return next(openers)(call, timeout=timeout)

    target = probe.Target("a.test", False)
    assert probe.probe(flaky, target, pauses.append) is None
    assert pauses == [probe.PAUSE]
    assert probe.probe(_opener(502), target, pauses.append)
    assert len(pauses) == 1 + probe.ATTEMPTS - 1


def test_main_reports_every_host(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clock = types.SimpleNamespace(sleep=lambda _: None, monotonic=lambda: 0.0)
    monkeypatch.setattr(probe, "time", clock)
    monkeypatch.setattr(probe, "default_opener", lambda: _opener(200))
    path = str(STACKS / "Pulumi.rehearsal.yaml")
    assert probe.main([path]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert "- vilnacrmtest.com: ok" in lines
    assert any("status.vilnacrmtest.com: status 200, expected" in x for x in lines)
    only_public = [probe.Target("a.test", False)]
    monkeypatch.setattr(probe, "targets", lambda *_: only_public)
    assert probe.main([path]) == 0
    monkeypatch.setattr(probe, "targets", lambda *_: [])
    assert probe.main([path]) == 1
    assert "no published host" in capsys.readouterr().out


def test_a_late_run_asks_no_more_and_still_reports(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    asked: list[str] = []
    seconds = iter([0.0, 1.0, probe.BUDGET + 1.0, probe.BUDGET + 2.0])

    def no_answer(opener: object, target: probe.Target) -> str:
        asked.append(target.host)
        return "TimeoutError"

    clock = types.SimpleNamespace(sleep=lambda _: None, monotonic=lambda: next(seconds))
    monkeypatch.setattr(probe, "time", clock)
    monkeypatch.setattr(probe, "problem", no_answer)
    hosts = [probe.Target("a.test", False), probe.Target("b.test", False)]
    monkeypatch.setattr(probe, "targets", lambda *_: hosts)
    assert probe.main([str(STACKS / "Pulumi.rehearsal.yaml")]) == 1
    assert asked == ["a.test"]
    out = capsys.readouterr().out
    assert "- a.test: TimeoutError" in out
    assert "- b.test: not asked, the run took too long" in out


def test_an_outage_of_the_first_cluster_leaves_time_for_the_second(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now, asked = [0.0], []

    def advance(seconds: float) -> None:
        now[0] += seconds

    def no_answer(opener: object, target: probe.Target) -> str:
        asked.append((target.host, now[0]))
        advance(probe.TIMEOUT)
        return "TimeoutError"

    clock = types.SimpleNamespace(sleep=advance, monotonic=lambda: now[0])
    monkeypatch.setattr(probe, "time", clock)
    monkeypatch.setattr(probe, "problem", no_answer)
    monkeypatch.setattr(
        probe,
        "targets",
        lambda config, _: [
            probe.Target(f"{config.stack}-{i}.test", False) for i in range(20)
        ],
    )
    files = [str(STACKS / f"Pulumi.{name}.yaml") for name in ("rehearsal", "main")]
    assert probe.main(files) == 1
    first, second = (
        [at for host, at in asked if host.startswith(name)]
        for name in ("rehearsal", "main")
    )
    last = probe.PAUSE + probe.TIMEOUT
    assert max(first) <= probe.BUDGET / 2 + last
    assert min(second) <= probe.BUDGET / 2 + last
    assert probe.BUDGET / 2 < max(second) <= probe.BUDGET + last


def test_the_job_has_time_left_to_write_its_issue() -> None:
    text = (STACKS.parents[1] / ".github/workflows/contabo-site-probe.yml").read_text(
        encoding="utf-8"
    )
    limit = yaml.safe_load(text)["jobs"]["probe"]["timeout-minutes"] * 60
    last = probe.PAUSE + len(probe.gateway.CHECKS) * probe.gateway.TIMEOUT
    assert probe.BUDGET + last <= limit - 240


def test_workflow_watches_the_schedules_without_a_secret() -> None:
    """S39.6 and S37.2: the watch runs outside the workflows that it watches."""
    job = yaml.safe_load(WORKFLOW.read_text("utf-8"))["jobs"]["watch"]
    assert job["needs"] == "dispatch-guard"
    assert job["permissions"] == {
        "actions": "read",
        "contents": "read",
        "issues": "write",
    }
    assert job["steps"][0]["with"]["ref"] == (
        "${{ github.event.repository.default_branch }}"
    )
    run = job["steps"][-1]["run"]
    assert (
        "contabo-state-backup.yml/runs?branch=main&event=schedule&status=success" in run
    )
    for command in ("schedule_watch.py", "gh issue create", "gh issue close"):
        assert command in run


def test_workflow_probes_both_stacks_without_a_secret() -> None:
    text = WORKFLOW.read_text("utf-8")
    document: dict[Any, Any] = yaml.safe_load(text)
    assert set(document[True]) == {"schedule", "workflow_dispatch"}
    assert document["permissions"] == {}
    job = document["jobs"]["probe"]
    assert job["needs"] == "dispatch-guard"
    assert job["permissions"] == {"contents": "read", "issues": "write"}
    assert "secrets." not in text
    assert job["steps"][0]["with"]["ref"] == (
        "${{ github.event.repository.default_branch }}"
    )
    assert job["steps"][-1]["if"] == "${{ !cancelled() }}"
    run = job["steps"][-1]["run"]
    for stack in ("main", "rehearsal"):
        assert f"pulumi/clusters/Pulumi.{stack}.yaml" in run
    for command in ("gh issue create", "gh issue close"):
        assert command in run
