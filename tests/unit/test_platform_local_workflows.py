"""Contracts of the workflows of the local cluster (S10.1, S36.32).

``service-install.yml`` runs code of pull requests of other repositories, so its events,
rights and inputs may not change by accident.
"""

from __future__ import annotations

import os
import shutil
import subprocess  # nosec B404
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"
INSTALL = WORKFLOWS / "service-install.yml"
LOCAL = WORKFLOWS / "local-cluster.yml"
GUARD = "Check the event and the inputs"
GOOD = {
    "EVENT": "pull_request",
    "SERVICE": "website",
    "DIRECTORY": ".",
    "SERVICES_FILE": "local/services.yaml",
}


def load(path: Path) -> dict[Any, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def triggers(path: Path) -> dict[str, Any]:
    # YAML reads the key `on` as a boolean.
    return load(path)[True]


def steps() -> dict[str, dict[str, Any]]:
    return {item["name"]: item for item in load(INSTALL)["jobs"]["install"]["steps"]}


@pytest.mark.parametrize("path", [INSTALL, LOCAL], ids=lambda path: path.name)
def test_rights_and_secrets(path: Path) -> None:
    workflow = load(path)
    assert workflow["permissions"] == {}
    for job in workflow["jobs"].values():
        assert job["permissions"] == {"contents": "read"}
        assert "secrets" not in job
        for step in job.get("steps", []):
            if "actions/checkout@" in step.get("uses", ""):
                assert step["with"]["persist-credentials"] is False
    text = path.read_text(encoding="utf-8")
    assert "secrets." not in text and "vars." not in text


def test_the_inputs_that_services_use() -> None:
    call = triggers(INSTALL)
    assert set(call) == {"workflow_call"} and set(call["workflow_call"]) == {"inputs"}
    inputs = call["workflow_call"]["inputs"]
    given = {
        name: (item["required"], item.get("default")) for name, item in inputs.items()
    }
    assert given == {
        "service": (True, None),
        "directory": (False, "."),
        "services-file": (False, "local/services.yaml"),
    }


def test_the_scripts_come_from_main() -> None:
    checkout = steps()["Check out bootstrap-infrastructure"]["with"]
    name = "VilnaCRM-Org/bootstrap-infrastructure"
    assert checkout["repository"] == name
    assert checkout["ref"] == (
        f"${{{{ github.repository == '{name}' && github.sha || 'refs/heads/main' }}}}"
    )


def test_the_guard_is_first_and_the_cleanup_always_runs() -> None:
    ordered = list(steps().values())
    assert ordered[0]["name"] == GUARD
    assert ordered[-1]["if"] == "always()"
    assert "label=k3d.cluster=service-pr" in ordered[-1]["run"]
    install = steps()["Install the chart, its hook Jobs and the policies"]["run"]
    assert 'install "$SERVICE" --name service-pr' in install
    # An expression in a script would run what a caller writes into an input.
    assert not any("${{" in step.get("run", "") for step in ordered)


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({}, 0),
        ({"EVENT": "merge_group"}, 0),
        ({"EVENT": "push"}, 0),
        ({"DIRECTORY": "services/website"}, 0),
        ({"EVENT": "pull_request_target"}, 1),
        ({"EVENT": "workflow_run"}, 1),
        ({"SERVICE": "--name=x"}, 1),
        ({"SERVICE": "a b"}, 1),
        ({"DIRECTORY": "../x"}, 1),
        ({"DIRECTORY": "/etc"}, 1),
        ({"DIRECTORY": ""}, 1),
        ({"SERVICES_FILE": "local/../../x"}, 1),
    ],
)
def test_the_guard(change: dict[str, str], code: int) -> None:
    argv = [shutil.which("bash") or "bash", "-c", steps()[GUARD]["run"]]
    env = {"PATH": os.environ["PATH"], **GOOD, **change}
    result = subprocess.run(argv, env=env, capture_output=True, check=False)  # nosec B603
    assert result.returncode == code


def test_the_local_cluster_runs_when_its_own_files_change_and_at_night() -> None:
    on = triggers(LOCAL)
    assert set(on) == {"pull_request"}
    paths = set(on["pull_request"]["paths"])
    assert {"local/**", "Tiltfile", "scripts/platform_local*.py"} <= paths
    assert {"tests/fixtures/local/**", "tests/e2e/local_cluster_e2e.py"} <= paths
    assert {f".github/workflows/{path.name}" for path in (INSTALL, LOCAL)} <= paths
    jobs = load(LOCAL)["jobs"]
    assert jobs["scenario"]["strategy"]["matrix"] == {"scenario": ["start"]}
    night = load(WORKFLOWS / "nightly-clusters.yml")["jobs"]["local"]
    scenarios = ["start", "tilt", "faults", "backends", "hooks"]
    assert night["strategy"]["matrix"] == {"scenario": scenarios}
    assert jobs["service-install"]["uses"] == "./.github/workflows/service-install.yml"
