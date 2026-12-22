"""Contracts and shell behaviour of the library chart publish workflow (S7.11)."""

from __future__ import annotations

import hashlib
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


def test_secrets_reach_only_the_key_check_and_signing_steps() -> None:
    holders = {
        item["name"]
        for item in steps()
        if "${{ secrets.COSIGN_PRIVATE_KEY }}" in item.get("env", {}).values()
    }
    assert holders == {
        "Check the key against the committed public key",
        "Sign what is missing",
    }
    check = step("Require the signing material")["env"]
    assert check["HAS_PRIVATE_KEY"] == "${{ secrets.COSIGN_PRIVATE_KEY != '' }}"


def test_steps_run_in_the_safe_order() -> None:
    names = [item["name"] for item in steps()]
    order = [
        "Require the signing material",
        "Install the pinned helm and cosign",
        "Check the key against the committed public key",
        "Package the chart deterministically",
        "Log helm and Docker in to GHCR",
        "Find an already published version",
        "Require the published layer to equal this commit's package",
        "Push the chart",
        "Sign what is missing",
        "Verify both signatures",
    ]
    assert names.index(order[0]) == 1
    positions = [names.index(name) for name in order]
    assert positions == sorted(positions)


def test_docker_is_logged_in_for_cosign_with_the_token_on_stdin() -> None:
    script = script_of("Log helm and Docker in to GHCR")
    assert 'docker login ghcr.io --username "$GITHUB_ACTOR" --password-stdin' in script
    assert "helm registry login ghcr.io" in script
    assert script.count("printf '%s' \"$GHCR_TOKEN\" |") == 2
    assert "docker logout ghcr.io" in script_of("Clean up")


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
    cleanup = script_of("Clean up")
    assert text.count("|| true") == cleanup.count("|| true") == 2


def test_keyless_verification_pins_issuer_identity_and_repository() -> None:
    script = step("Verify both signatures")["run"]
    assert (
        "--certificate-oidc-issuer https://token.actions.githubusercontent.com"
        in script
    )
    assert '--certificate-identity "$IDENTITY"' in script
    assert "--certificate-github-workflow-repository" in script
    assert script.count('--key "$PUBLIC_KEY_PATH"') == 2
    identity = load()["env"]["IDENTITY"]
    assert identity.endswith("/library-chart-publish.yml@refs/heads/main")


def test_a_published_version_is_never_signed_without_the_layer_gate() -> None:
    gate = step("Require the published layer")
    assert gate["if"] == "steps.existing.outputs.exists == 'true'"
    assert "bump version" in gate["run"]
    assert step("Push the chart")["if"] == "steps.existing.outputs.exists == 'false'"
    assert "if" not in step("Sign what is missing")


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


def existing(
    tmp_path: Path, helm: str, curl: str = "echo 000"
) -> subprocess.CompletedProcess[str]:
    return run_script(
        script_of("Find an already published version"),
        tmp_path,
        {"VERSION": "0.4.0", "GHCR_TOKEN": "t"},
        fake_helm=helm,
        curl=curl,
    )


def test_a_published_version_reports_its_single_digest(tmp_path: Path) -> None:
    result = existing(tmp_path, f"echo 'Pulled: x' >&2; echo 'Digest: {DIGEST}' >&2")
    assert result.returncode == 0, result.stderr
    output = (tmp_path / "output").read_text(encoding="utf-8")
    assert output == f"exists=true\ndigest={DIGEST}\n"


def test_a_published_version_without_one_digest_fails(tmp_path: Path) -> None:
    result = existing(tmp_path, "echo 'Pulled: x' >&2")
    assert result.returncode == 1
    assert "did not report exactly one digest" in result.stdout


def test_a_plain_not_found_means_the_version_is_new(tmp_path: Path) -> None:
    helm = (
        "echo 'Error: failed to perform FetchReference: r:0.4.0: not found' >&2; exit 1"
    )
    result = existing(tmp_path, helm)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "output").read_text(encoding="utf-8") == "exists=false\n"


def test_an_unauthorized_reply_is_new_only_when_the_packages_api_says_404(
    tmp_path: Path,
) -> None:
    helm = "echo 'Error: r: unauthorized: authentication required' >&2; exit 1"
    result = existing(tmp_path, helm, curl="echo 404")
    assert result.returncode == 0, result.stderr
    assert "this is the first publish" in result.stdout
    assert (tmp_path / "output").read_text(encoding="utf-8") == "exists=false\n"


@pytest.mark.parametrize("code", ["200", "401", "403", "500", "000"])
def test_real_registry_errors_stop_the_first_publish(tmp_path: Path, code: str) -> None:
    helm = "echo 'Error: r: denied' >&2; exit 1"
    result = existing(tmp_path, helm, curl=f"echo {code}")
    assert result.returncode == 1
    assert "could not tell whether version 0.4.0 is already published" in result.stdout
    assert f"the Packages API answered {code}" in result.stdout


def test_a_failed_api_call_counts_as_an_unknown_answer(tmp_path: Path) -> None:
    helm = "echo 'Error: r: denied' >&2; exit 1"
    result = existing(tmp_path, helm, curl="exit 6")
    assert result.returncode == 1
    assert "the Packages API answered 000" in result.stdout


def tar_chart(root: Path, body: str, mtime: int) -> Path:
    source = root / "src" / "vilna-service"
    source.mkdir(parents=True, exist_ok=True)
    (source / "Chart.yaml").write_text(body, encoding="utf-8")
    os.utime(source / "Chart.yaml", (mtime, mtime))
    package = root / f"raw-{mtime}.tgz"
    subprocess.run(  # nosec B603 B607
        ["tar", "-czf", str(package), "-C", str(source.parent), "vilna-service"],
        check=True,
    )
    return package


CHART_BODY = "name: vilna-service\ntype: library\nversion: 0.4.0\n"


def package_run(
    tmp_path: Path, body: str, mtime: int = 1
) -> subprocess.CompletedProcess[str]:
    chart_dir = tmp_path / "charts" / "vilna-service"
    chart_dir.mkdir(parents=True, exist_ok=True)
    (chart_dir / "Chart.yaml").write_text(body, encoding="utf-8")
    raw = tar_chart(tmp_path, body, mtime)
    helm = f'dest="$4"; mkdir -p "$dest"; cp "{raw}" "$dest/vilna-service-0.4.0.tgz"'
    git = "echo 1700000000"
    return run_script(
        script_of("Package the chart deterministically"),
        tmp_path,
        {},
        fake_helm=helm,
        git=git,
    )


def test_the_package_is_byte_identical_for_the_same_content(tmp_path: Path) -> None:
    digests = []
    for index, mtime in enumerate((1, 99999)):
        root = tmp_path / str(index)
        root.mkdir()
        result = package_run(root, CHART_BODY, mtime)
        assert result.returncode == 0, result.stdout + result.stderr
        output = (root / "output").read_text(encoding="utf-8").splitlines()
        assert output[1] == "version=0.4.0"
        digests.append(output[2])
        package = Path(output[0].removeprefix("package="))
        assert int(package.stat().st_mtime) == 1700000000
    assert digests[0] == digests[1] and digests[0].startswith("layer=sha256:")


def test_the_package_changes_when_the_content_changes(tmp_path: Path) -> None:
    layers = []
    for index, body in enumerate((CHART_BODY, CHART_BODY + "# changed\n")):
        root = tmp_path / str(index)
        root.mkdir()
        assert package_run(root, body).returncode == 0
        layers.append((root / "output").read_text(encoding="utf-8").splitlines()[2])
    assert layers[0] != layers[1]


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
    result = package_run(tmp_path, body)
    assert result.returncode == 1
    assert message in result.stdout


def test_package_step_rejects_symbolic_links(tmp_path: Path) -> None:
    chart_dir = tmp_path / "charts" / "vilna-service"
    chart_dir.mkdir(parents=True)
    (chart_dir / "Chart.yaml").write_text(CHART_BODY, encoding="utf-8")
    (chart_dir / "link").symlink_to("/etc/passwd")
    result = run_script(
        script_of("Package the chart deterministically"), tmp_path, {}, fake_helm="true"
    )
    assert result.returncode == 1
    assert "must not contain symbolic links" in result.stdout


def test_package_step_requires_the_package_file(tmp_path: Path) -> None:
    chart_dir = tmp_path / "charts" / "vilna-service"
    chart_dir.mkdir(parents=True)
    (chart_dir / "Chart.yaml").write_text(CHART_BODY, encoding="utf-8")
    result = run_script(
        script_of("Package the chart deterministically"), tmp_path, {}, fake_helm="true"
    )
    assert result.returncode == 1
    assert "did not write" in result.stdout


def gate(
    tmp_path: Path, published: bytes, layer_of: bytes
) -> subprocess.CompletedProcess[str]:
    folder = tmp_path / "published"
    folder.mkdir()
    (folder / "vilna-service-0.4.0.tgz").write_bytes(published)
    layer = "sha256:" + hashlib.sha256(layer_of).hexdigest()
    return run_script(
        script_of("Require the published layer"),
        tmp_path,
        {"VERSION": "0.4.0", "LAYER": layer},
    )


def test_a_published_layer_equal_to_this_commit_is_accepted(tmp_path: Path) -> None:
    result = gate(tmp_path, b"same", b"same")
    assert result.returncode == 0, result.stdout
    assert "nothing is pushed" in result.stdout


def test_a_published_layer_that_differs_demands_a_version_bump(tmp_path: Path) -> None:
    result = gate(tmp_path, b"old", b"new")
    assert result.returncode == 1
    assert "already published with different content" in result.stdout
    assert "bump version" in result.stdout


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


def sign(
    tmp_path: Path, present: str, other_error: bool = False
) -> subprocess.CompletedProcess[str]:
    """Run the signing step with a fake cosign that has the signatures in `present`."""
    log = tmp_path / "calls.log"
    cosign = f"""
echo "$@" >> "{log}"
if [[ "$1" == sign ]]; then exit 0; fi
if [[ {int(other_error)} -eq 1 ]]; then echo 'Error: network down' >&2; exit 1; fi
if [[ "$*" == *--key* ]]; then kind=key; else kind=keyless; fi
if [[ " {present} " == *" $kind "* ]]; then exit 0; fi
echo 'Error: no matching signatures' >&2; exit 1
"""
    return run_script(
        script_of("Sign what is missing"),
        tmp_path,
        {
            "DIGEST": DIGEST,
            "COSIGN_PRIVATE_KEY": "k",
            "COSIGN_PASSWORD": "p",
        },
        cosign=cosign,
    )


def signed_calls(tmp_path: Path) -> list[str]:
    log = tmp_path / "calls.log"
    lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return [line for line in lines if line.startswith("sign")]


@pytest.mark.parametrize(
    ("present", "signed"),
    [
        ("key keyless", 0),
        ("key", 1),
        ("keyless", 1),
        ("", 2),
    ],
)
def test_only_the_missing_signatures_are_made(
    tmp_path: Path, present: str, signed: int
) -> None:
    result = sign(tmp_path, present)
    assert result.returncode == 0, result.stdout + result.stderr
    calls = signed_calls(tmp_path)
    assert len(calls) == signed
    if "key" not in present.split():
        assert any("--key env://COSIGN_PRIVATE_KEY" in call for call in calls)
    if "keyless" not in present.split():
        assert any("--key" not in call for call in calls)
    assert all(
        f"ghcr.io/vilnacrm-org/charts/vilna-service@{DIGEST}" in c for c in calls
    )


def test_a_verification_error_other_than_a_missing_signature_stops_signing(
    tmp_path: Path,
) -> None:
    result = sign(tmp_path, "", other_error=True)
    assert result.returncode == 1
    assert "other than a missing signature" in result.stdout
    assert signed_calls(tmp_path) == []
