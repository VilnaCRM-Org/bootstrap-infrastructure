"""Contract of the hook files for `qa-hooks` and of the rights of the bots (S37.15)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
HOOKS = ROOT / "docs" / "examples" / "qa-hooks"
GUARD = "/.github/workflows/dispatch-guard.yml"
PEOPLE = {"Kravalg", "dmytrocraft"}
# The only workflows that a bot may start by hand, and which bots.
BOTS = {
    "contabo-pulumi.yml": {"github-actions[bot]"},
    "flag-kill.yml": {"vilna-dispatch[bot]", "vilna-hook-relay[bot]"},
    "qa-finding.yml": {"vilna-hook-relay[bot]"},
}


def load(path: Path) -> dict[Any, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def allowed(document: dict[Any, Any]) -> set[str]:
    guard = document["jobs"]["dispatch-guard"]
    assert guard["uses"].partition("@")[0].endswith(GUARD)
    return set(guard["with"]["allowlist"].split(","))


def guard_result(allowlist: str, actor: str) -> int:
    """Run the real script of the guard."""
    [step] = load(WORKFLOWS / "dispatch-guard.yml")["jobs"]["guard"]["steps"]
    env = {
        "PATH": "/usr/bin:/bin",
        "EVENT_NAME": "workflow_dispatch",
        "TRIGGERING_ACTOR": actor,
        "ALLOWLIST": allowlist,
    }
    argv = ["bash", "-c", step["run"]]
    return subprocess.run(argv, env=env, check=False, capture_output=True).returncode


def test_a_bot_can_start_only_the_workflows_that_are_meant_for_it() -> None:
    found = {}
    for path in sorted(WORKFLOWS.glob("*.yml")):
        document = load(path)
        if "workflow_dispatch" in document[True]:
            names = allowed(document)
            # The export of the sealing keys is for the owner alone.
            owner_only = path.name == "sealing-key-recovery.yml"
            assert names >= ({"Kravalg"} if owner_only else PEOPLE), path.name
            found[path.name] = names - PEOPLE
    assert {name: bots for name, bots in found.items() if bots} == BOTS
    assert {"promote.yml", "service-rollback.yml", "release-pr.yml"} <= set(found)


@pytest.mark.parametrize("name", ["promote.yml", "service-rollback.yml"])
def test_the_guard_refuses_the_bots_at_a_promotion_and_a_rollback(name: str) -> None:
    guard = load(WORKFLOWS / name)["jobs"]["dispatch-guard"]["with"]["allowlist"]
    for bot in ("vilna-dispatch", "vilna-hook-relay", "vilna-qa"):
        assert guard_result(guard, f"{bot}[bot]") == 1
    assert guard_result(guard, "Kravalg") == 0


def test_the_agents_reach_two_hooks_and_nothing_else() -> None:
    assert {path.name for path in HOOKS.iterdir()} == {
        "qa-finding.yml",
        "qa-finding-open.yml",
        "flag-kill.yml",
    }
    for name, target in (
        ("qa-finding.yml", "qa-hooks"),
        ("flag-kill.yml", "bootstrap-infrastructure"),
    ):
        document = load(HOOKS / name)
        assert set(document[True]) == {"workflow_dispatch"}
        assert document["permissions"] == {}
        assert allowed(document) == {"vilna-qa[bot]", *PEOPLE}
        assert set(document["jobs"]) == {"dispatch-guard", "relay"}
        relay = document["jobs"]["relay"]
        assert relay["needs"] == "dispatch-guard"
        assert relay["environment"] == "hook-relay"
        assert relay["if"].startswith("github.ref == 'refs/heads/main' && ")
        assert "github.triggering_actor == github.actor" in relay["if"]
        mint, start = relay["steps"]
        assert re.fullmatch(r".+@[0-9a-f]{40}", mint["uses"])
        rights = {k: v for k, v in mint["with"].items() if k.startswith("permission-")}
        assert rights == {"permission-actions": "write"}
        assert mint["with"]["repositories"] == target
        assert f"--repo VilnaCRM-Org/{target} --ref refs/heads/main" in start["run"]
        assert "${{" not in start["run"]


def test_the_hook_for_the_issue_leaves_the_guard_to_the_called_workflow() -> None:
    document = load(HOOKS / "qa-finding-open.yml")
    assert document["permissions"] == {}
    assert set(document[True]) == {"workflow_dispatch"}
    [job] = document["jobs"].values()
    assert job["uses"].startswith(
        "VilnaCRM-Org/bootstrap-infrastructure/.github/workflows/qa-finding.yml@"
    )
    assert job["permissions"] == {"contents": "read"}
    assert "vilna-qa[bot]" not in allowed(load(WORKFLOWS / "qa-finding.yml"))


def test_the_hooks_have_the_inputs_of_what_they_start() -> None:
    kill = load(WORKFLOWS / "flag-kill.yml")[True]["workflow_dispatch"]["inputs"]
    hook = load(HOOKS / "flag-kill.yml")
    assert hook[True]["workflow_dispatch"]["inputs"] == kill
    start = hook["jobs"]["relay"]["steps"][1]
    assert set(re.findall(r'-f (\w+)="\$(\w+)"', start["run"])) == {
        (name, name.upper()) for name in kill
    }
    assert {name.upper() for name in kill} | {"GH_TOKEN"} == set(start["env"])
    finding = load(WORKFLOWS / "qa-finding.yml")[True]["workflow_dispatch"]
    for name in ("qa-finding.yml", "qa-finding-open.yml"):
        assert load(HOOKS / name)[True]["workflow_dispatch"] == finding


def test_the_edge_makes_no_exemption_for_an_address() -> None:
    """The runners of GitHub share their addresses with strangers (T37.15.5)."""
    by_address = re.compile(
        r"ClientIP|ipAllowList|ipWhiteList|sourceRange|excludedIPs|ip\.src", re.I
    )
    roots = (
        ("platform/addons/edge", "*.yaml"),
        ("platform/addons/edge", "*.tpl"),
        ("platform/tenancy", "*.yaml"),
        ("charts/vilna-service", "*.tpl"),
    )
    found_in = [list((ROOT / folder).rglob(kind)) for folder, kind in roots]
    assert all(found_in)
    files = [path for group in found_in for path in group]
    # The deny-all of a closed route names the broadcast address, which no client has.
    closed = re.compile(r"ipAllowList:\s+sourceRange: \[255\.255\.255\.255/32\]")
    found = {
        (path.name, match.group())
        for path in files
        for match in by_address.finditer(closed.sub("", path.read_text("utf-8")))
    }
    assert found == set()
