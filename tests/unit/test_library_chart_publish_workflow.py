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


def test_trigger_is_a_main_push_on_the_chart_paths_only() -> None:
    document = load()
    on = document[True] if True in document else document["on"]
    assert list(on) == ["push"]
    assert on["push"]["branches"] == ["main"]
    assert on["push"]["paths"] == [
        "charts/vilna-service/**",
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
    checkout = steps()[0]
    assert checkout["with"] == {"persist-credentials": False}


def test_run_blocks_never_interpolate_expressions() -> None:
    for item in steps():
        script = item.get("run")
        if script is not None:
            assert not EXPRESSION.search(script), item["name"]
            assert script.startswith("set -euo pipefail\n")


def test_secrets_reach_only_the_key_check_and_signing_steps() -> None:
    holders = {
        item["name"]
        for item in steps()
        if "${{ secrets.COSIGN_PRIVATE_KEY }}" in item.get("env", {}).values()
    }
    assert holders == {
        "Check the key against the committed public key",
        "Sign the chart with the key and keylessly",
    }
    check = step("Require the signing material")["env"]
    assert check["HAS_PRIVATE_KEY"] == "${{ secrets.COSIGN_PRIVATE_KEY != '' }}"


def test_the_requirement_step_runs_before_any_install_or_push() -> None:
    names = [item["name"] for item in steps()]
    assert names.index("Require the signing material") == 1
    assert names.index("Require the signing material") < names.index(
        "Install the pinned helm and cosign"
    )
    assert names.index("Check the key against the committed public key") < names.index(
        "Push the chart"
    )
    assert names.index("Push the chart") < names.index(
        "Sign the chart with the key and keylessly"
    )
    assert names.index("Sign the chart with the key and keylessly") < names.index(
        "Verify both signatures"
    )


def test_pins_come_from_the_pin_file_not_from_a_copy() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "platform/versions.yaml" in text
    assert not re.search(r"\b[0-9a-f]{64}\b", text)
    assert "COSIGN_VERSION" not in text


def test_no_tlog_bypass_or_error_suppression() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    for forbidden in (
        "--insecure",
        "tlog-upload=false",
        "continue-on-error",
        "--force",
    ):
        assert forbidden not in text
    assert text.count("|| true") == 1


def test_keyless_verification_pins_issuer_identity_and_repository() -> None:
    script = step("Verify both signatures")["run"]
    assert (
        "--certificate-oidc-issuer https://token.actions.githubusercontent.com"
        in script
    )
    assert (
        "library-chart-publish.yml@refs/heads/main" in script
        and "--certificate-github-workflow-repository" in script
    )
    assert script.count('--key "$PUBLIC_KEY_PATH"') == 2


def test_new_content_for_a_published_version_is_refused() -> None:
    script = step("Require identical content")["run"]
    assert "bump version" in script
    assert step("Require identical content")["if"] == (
        "steps.existing.outputs.exists == 'true'"
    )
    assert step("Push the chart")["if"] == "steps.existing.outputs.exists == 'false'"


def script_of(name_part: str) -> str:
    return step(name_part)["run"]


def run_script(
    script: str, tmp_path: Path, env: dict[str, str], fake_helm: str | None = None
) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    if fake_helm is not None:
        helm = bin_dir / "helm"
        helm.write_text(f"#!/bin/bash\n{fake_helm}\n", encoding="utf-8")
        helm.chmod(helm.stat().st_mode | stat.S_IEXEC)
    base = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "REGISTRY": "ghcr.io/vilnacrm-org",
        "CHART_NAME": "vilna-service",
        "CHART_DIR": "charts/vilna-service",
        "PUBLIC_KEY_PATH": str(tmp_path / "cosign.pub"),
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


def existing(tmp_path: Path, helm: str) -> subprocess.CompletedProcess[str]:
    return run_script(
        script_of("Find an already published version"),
        tmp_path,
        {"VERSION": "0.4.0"},
        fake_helm=helm,
    )


def test_a_published_version_reports_its_single_digest(tmp_path: Path) -> None:
    result = existing(tmp_path, f"echo 'Pulled: x'; echo 'Digest: {DIGEST}'")
    assert result.returncode == 0, result.stderr
    output = (tmp_path / "output").read_text(encoding="utf-8")
    assert output == f"exists=true\ndigest={DIGEST}\n"


def test_a_published_version_without_one_digest_fails(tmp_path: Path) -> None:
    result = existing(tmp_path, "echo 'Pulled: x'")
    assert result.returncode == 1
    assert "did not report exactly one digest" in result.stdout


def test_a_plain_not_found_means_the_version_is_new(tmp_path: Path) -> None:
    result = existing(
        tmp_path,
        "echo 'Error: ghcr.io/x/charts/vilna-service:0.4.0: not found' >&2; exit 1",
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "output").read_text(encoding="utf-8") == "exists=false\n"


def test_any_other_registry_error_stops_the_job(tmp_path: Path) -> None:
    result = existing(tmp_path, "echo 'Error: denied: permission_denied' >&2; exit 1")
    assert result.returncode == 1
    assert "could not tell whether version 0.4.0 is already published" in result.stdout


def make_chart(root: Path, name: str, body: str) -> Path:
    chart = root / "src" / name
    chart.mkdir(parents=True)
    (chart / "Chart.yaml").write_text(body, encoding="utf-8")
    return chart


def pack(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(  # nosec B603 B607
        ["tar", "-czf", str(target), "-C", str(source.parent), source.name],
        check=True,
    )


@pytest.mark.parametrize(("published_body", "code"), [("a", 0), ("b", 1)])
def test_published_content_must_equal_the_local_package(
    tmp_path: Path, published_body: str, code: int
) -> None:
    local = make_chart(tmp_path / "l", "vilna-service", "a")
    published = make_chart(tmp_path / "p", "vilna-service", published_body)
    package = tmp_path / "package" / "vilna-service-0.4.0.tgz"
    pack(local, package)
    pack(published, tmp_path / "published" / "vilna-service-0.4.0.tgz")
    result = run_script(
        script_of("Require identical content"),
        tmp_path,
        {"PACKAGE": str(package), "VERSION": "0.4.0"},
    )
    assert result.returncode == code, result.stdout
    if code:
        assert "already published with different content; bump version" in result.stdout
    else:
        assert "nothing is pushed" in result.stdout


def package_run(
    tmp_path: Path, chart_body: str, helm: str
) -> subprocess.CompletedProcess[str]:
    (tmp_path / "charts" / "vilna-service").mkdir(parents=True)
    (tmp_path / "charts/vilna-service/Chart.yaml").write_text(
        chart_body, encoding="utf-8"
    )
    return run_script(script_of("Package the chart"), tmp_path, {}, fake_helm=helm)


PACKAGER = (
    'mkdir -p "$RUNNER_TEMP/package"; '
    ': > "$RUNNER_TEMP/package/vilna-service-0.4.0.tgz"'
)


def test_package_step_accepts_the_library_chart(tmp_path: Path) -> None:
    body = "name: vilna-service\ntype: library\nversion: 0.4.0\n"
    result = package_run(tmp_path, body, PACKAGER)
    assert result.returncode == 0, result.stdout + result.stderr
    output = (tmp_path / "output").read_text(encoding="utf-8")
    assert output.endswith("vilna-service-0.4.0.tgz\nversion=0.4.0\n")


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("name: other\ntype: library\nversion: 0.4.0\n", "the chart name must be"),
        (
            "name: vilna-service\ntype: application\nversion: 0.4.0\n",
            "type must be library",
        ),
        ("name: vilna-service\ntype: library\nversion: v1\n", "semantic version"),
    ],
)
def test_package_step_rejects_a_wrong_name_type_or_version(
    tmp_path: Path, body: str, message: str
) -> None:
    result = package_run(tmp_path, body, PACKAGER)
    assert result.returncode == 1
    assert message in result.stdout


def test_package_step_rejects_symbolic_links(tmp_path: Path) -> None:
    body = "name: vilna-service\ntype: library\nversion: 0.4.0\n"
    (tmp_path / "charts" / "vilna-service").mkdir(parents=True)
    (tmp_path / "charts/vilna-service/link").symlink_to("/etc/passwd")
    (tmp_path / "charts/vilna-service/Chart.yaml").write_text(body, encoding="utf-8")
    result = run_script(
        script_of("Package the chart"), tmp_path, {}, fake_helm=PACKAGER
    )
    assert result.returncode == 1
    assert "must not contain symbolic links" in result.stdout


def test_package_step_requires_the_package_file(tmp_path: Path) -> None:
    body = "name: vilna-service\ntype: library\nversion: 0.4.0\n"
    result = package_run(tmp_path, body, "true")
    assert result.returncode == 1
    assert "did not write" in result.stdout


def test_push_step_needs_exactly_one_digest(tmp_path: Path) -> None:
    package = tmp_path / "p.tgz"
    package.write_text("x", encoding="utf-8")
    one = run_script(
        script_of("Push the chart"),
        tmp_path,
        {"PACKAGE": str(package)},
        fake_helm=f"echo 'Digest: {DIGEST}' >&2",
    )
    assert one.returncode == 0, one.stdout
    assert (tmp_path / "output").read_text(encoding="utf-8") == f"digest={DIGEST}\n"
    none = run_script(
        script_of("Push the chart"),
        tmp_path,
        {"PACKAGE": str(package)},
        fake_helm="true",
    )
    assert none.returncode == 1
    assert "exactly one chart digest" in none.stdout
