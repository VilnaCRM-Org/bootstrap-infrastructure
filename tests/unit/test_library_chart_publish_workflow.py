"""Contracts and shell behaviour of the library chart publish workflow (S7.11)."""

from __future__ import annotations

import os
import re
import stat
import subprocess  # nosec B404
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/library-chart-publish.yml"
TEST_WORKFLOW = ROOT / ".github/workflows/library-chart-publish-test.yml"
CHECKOUT = "actions/checkout@34e114876b0b11c390a56381ad16ebd13914f8d5"
EXPRESSION = re.compile(r"\$\{\{.*?\}\}", re.DOTALL)
DIGEST = "sha256:" + "a" * 64


def load() -> dict[Any, Any]:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def steps() -> list[dict[str, Any]]:
    return load()["jobs"]["publish"]["steps"]


def step(name_part: str) -> dict[str, Any]:
    matches = [item for item in steps() if name_part in item.get("name", "")]
    assert len(matches) == 1, name_part
    return matches[0]


def test_trigger_is_a_main_push_on_the_chart_key_and_workflow_paths() -> None:
    document = load()
    on = document[True] if True in document else document["on"]
    assert list(on) == ["push"]
    assert on["push"]["branches"] == ["main"]
    assert on["push"]["paths"] == [
        "charts/vilna-service/**",
        "platform/signing/cosign.pub",
        ".github/workflows/library-chart-publish.yml",
    ]


def test_permissions_are_empty_at_top_and_minimal_on_the_job() -> None:
    document = load()
    assert document["permissions"] == {}
    job = document["jobs"]["publish"]
    assert job["permissions"] == {
        "contents": "read",
        "packages": "write",
        "id-token": "write",
    }
    assert job["environment"] == "library-chart-publish"
    assert "VilnaCRM-Org/bootstrap-infrastructure" in job["if"]
    assert "refs/heads/main" in job["if"]
    assert document["concurrency"]["cancel-in-progress"] is False


def test_only_the_pinned_checkout_action_is_used_without_credentials() -> None:
    uses = [item["uses"] for item in steps() if "uses" in item]
    assert uses == [CHECKOUT]
    assert steps()[0]["with"] == {"persist-credentials": False}


def test_run_blocks_never_interpolate_expressions() -> None:
    for item in steps():
        script = item.get("run")
        if script is not None:
            assert not EXPRESSION.search(script), item["name"]
            assert script.startswith("set -euo pipefail\n")


def test_secrets_reach_only_the_key_check_and_the_publish_step() -> None:
    holders = {
        item["name"]
        for item in steps()
        if "${{ secrets.COSIGN_PRIVATE_KEY }}" in item.get("env", {}).values()
    }
    assert holders == {
        "Check the key against the committed public key",
        "Publish, sign what is missing and verify",
    }
    check = step("Require the signing material")["env"]
    assert check["HAS_PRIVATE_KEY"] == "${{ secrets.COSIGN_PRIVATE_KEY != '' }}"


def test_the_workflow_is_thin_and_steps_run_in_the_safe_order() -> None:
    names = [item["name"] for item in steps()]
    order = [
        "Require the signing material",
        "Install the pinned helm and cosign",
        "Check the key against the committed public key",
        "Log helm and Docker in to GHCR",
        "Start the scratch registry",
        "Publish, sign what is missing and verify",
        "Write the job summary",
        "Clean up",
    ]
    assert names[1] == order[0]
    assert names[1:] == order
    publish = step("Publish, sign what is missing and verify")["run"]
    assert publish.count("library_chart_publish.py publish") == 1
    assert "helm push" not in WORKFLOW.read_text(encoding="utf-8")
    assert "cosign sign" not in WORKFLOW.read_text(encoding="utf-8")


def test_docker_is_logged_in_for_cosign_with_the_token_on_stdin() -> None:
    script = script_of("Log helm and Docker in to GHCR")
    assert 'docker login ghcr.io --username "$GITHUB_ACTOR" --password-stdin' in script
    assert "helm registry login ghcr.io" in script
    assert script.count("printf '%s' \"$GHCR_TOKEN\" |") == 2
    cleanup = script_of("Clean up")
    assert "docker logout ghcr.io" in cleanup
    assert "docker rm -f scratch" in cleanup


def test_pins_come_from_the_pin_file_not_from_a_copy() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "platform/versions.yaml" in text
    assert not re.search(r"\b[0-9a-f]{64}\b", text)
    assert "COSIGN_VERSION" not in text
    assert "registry-image --pins platform/versions.yaml" in text


def test_no_tlog_bypass_or_error_suppression() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    for forbidden in (
        "--insecure",
        "tlog-upload=false",
        "continue-on-error",
        "--force",
    ):
        assert forbidden not in text
    assert text.count("|| true") == script_of("Clean up").count("|| true") == 3


def test_the_publish_step_pins_identity_repository_and_registry_credentials() -> None:
    item = step("Publish, sign what is missing and verify")
    assert '--identity "$IDENTITY"' in item["run"]
    assert '--repository "$GITHUB_REPOSITORY"' in item["run"]
    assert item["env"]["REGISTRY_PASSWORD"] == "${{ github.token }}"
    assert load()["env"]["IDENTITY"].endswith(
        "/library-chart-publish.yml@refs/heads/main"
    )


def test_the_test_workflow_has_no_secrets_no_writes_and_no_publish_trigger() -> None:
    document = yaml.safe_load(TEST_WORKFLOW.read_text(encoding="utf-8"))
    on = document[True] if True in document else document["on"]
    assert list(on) == ["pull_request"]
    assert document["permissions"] == {}
    job = document["jobs"]["e2e"]
    assert job["permissions"] == {"contents": "read"}
    assert "environment" not in job
    text = TEST_WORKFLOW.read_text(encoding="utf-8")
    assert "secrets." not in text and "id-token" not in text and "packages:" not in text
    assert "push:" not in text
    assert "tests/e2e/library_chart_publish_e2e.py" in text
    assert "keyless signature needs GitHub's OIDC" in text
    uses = [item["uses"] for item in job["steps"] if "uses" in item]
    assert uses == [CHECKOUT]
    assert job["steps"][0]["with"] == {"persist-credentials": False}
    for item in job["steps"]:
        if "run" in item:
            assert not EXPRESSION.search(item["run"])


def script_of(name_part: str) -> str:
    return step(name_part)["run"]


def fake_tool(directory: Path, name: str, body: str) -> None:
    directory.mkdir(exist_ok=True)
    tool = directory / name
    tool.write_text(f"#!/bin/bash\n{body}\n", encoding="utf-8")
    tool.chmod(tool.stat().st_mode | stat.S_IEXEC)


def run_script(
    script: str,
    tmp_path: Path,
    env: dict[str, str],
    fake_helm: str | None = None,
    **tools: str,
) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    if fake_helm is not None:
        fake_tool(bin_dir, "helm", fake_helm)
    for name, body in tools.items():
        fake_tool(bin_dir, name, body)
    base = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "REGISTRY": "ghcr.io/vilnacrm-org",
        "CHART_NAME": "vilna-service",
        "CHART_DIR": "charts/vilna-service",
        "PUBLIC_KEY_PATH": str(tmp_path / "cosign.pub"),
        "IDENTITY": "https://example.invalid/workflow@refs/heads/main",
        "GITHUB_REPOSITORY": "o/r",
    }
    return subprocess.run(  # nosec B603 B607
        ["bash", "-c", script],
        cwd=tmp_path,
        env={**base, **env},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    ("env", "public_key", "message"),
    [
        (
            {"HAS_PRIVATE_KEY": "false", "HAS_PASSWORD": "true"},
            True,
            "missing secret COSIGN_PRIVATE_KEY",
        ),
        (
            {"HAS_PRIVATE_KEY": "true", "HAS_PASSWORD": "false"},
            True,
            "missing secret COSIGN_PASSWORD",
        ),
        (
            {"HAS_PRIVATE_KEY": "true", "HAS_PASSWORD": "true"},
            False,
            "missing the committed public key",
        ),
        (
            {"HAS_PRIVATE_KEY": "true", "HAS_PASSWORD": "true"},
            True,
            "missing the OIDC token endpoint",
        ),
    ],
)
def test_missing_signing_material_stops_the_job(
    tmp_path: Path, env: dict[str, str], public_key: bool, message: str
) -> None:
    if public_key:
        (tmp_path / "cosign.pub").write_text("key\n", encoding="utf-8")
    result = run_script(script_of("Require the signing material"), tmp_path, env)
    assert result.returncode == 1
    assert message in result.stdout
    assert "refusing to publish without the cosign key" in result.stdout


def test_complete_signing_material_passes(tmp_path: Path) -> None:
    (tmp_path / "cosign.pub").write_text("key\n", encoding="utf-8")
    env = {
        "HAS_PRIVATE_KEY": "true",
        "HAS_PASSWORD": "true",
        "ACTIONS_ID_TOKEN_REQUEST_URL": "https://example.invalid/token",
    }
    result = run_script(script_of("Require the signing material"), tmp_path, env)
    assert result.returncode == 0, result.stdout
