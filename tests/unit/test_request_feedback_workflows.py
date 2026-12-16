"""Authenticated rejection feedback cannot satisfy privileged execution guards."""

import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def workflow(name):
    """Read an exact local workflow for offline boundary checks."""
    return yaml.safe_load((ROOT / ".github/workflows" / name).read_text())






def test_retired_route_cannot_post_success(tmp_path):
    """Old dispatch fails without posting status, feedback or credentials."""
    document = workflow("pulumi-governance.yml")
    assert document["permissions"] == {}
    assert set(document["jobs"]) == {"retired"}
    job = document["jobs"]["retired"]
    assert job["permissions"] == {}
    assert len(job["steps"]) == 1
    script = "gh() { echo forbidden-gh-call; };\n" + job["steps"][0]["run"]
    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", script],
        env={"PATH": "/usr/bin:/bin"},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "forbidden-gh-call" not in result.stdout
    assert "state=success" not in result.stdout
    assert "uses" not in job["steps"][0]


@pytest.mark.parametrize(
    "credential",
    [
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "ACTIONS_ID_TOKEN_REQUEST_TOKEN",
    ],
)
@pytest.mark.parametrize("exit_code", [0, 7])
def test_advisory_evidence_strips_credentials_and_propagates_failure(
    tmp_path, credential, exit_code
):
    """Execute the exact workflow shell with a local uv double, without network."""
    job = workflow("well-architected-evidence.yml")["jobs"]["evidence_data"]
    assert job["permissions"] == {"contents": "read"}
    step = next(
        item
        for item in job["steps"]
        if item.get("name") == "Validate selected committed evidence and receipt hashes"
    )
    executable = tmp_path / ".local/bin/uv"
    executable.parent.mkdir(parents=True)
    executable.write_text(
        '#!/bin/sh\n/usr/bin/env\nprintf "arg=%s\\n" "$@"\nexit '
        + str(exit_code)
        + "\n"
    )
    executable.chmod(0o700)
    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", step["run"]],
        env={
            "PATH": "/usr/bin:/bin",
            "HOME": str(tmp_path),
            credential: "synthetic-never-forward",
            "GITHUB_REF": "refs/heads/untrusted",
        },
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == exit_code
    assert credential + "=" not in result.stdout
    assert "synthetic-never-forward" not in result.stdout
    assert "GITHUB_REF=" not in result.stdout
    assert "arg=--frozen" in result.stdout
    assert "arg=tests/unit/test_well_architected_evidence_data.py" in result.stdout
