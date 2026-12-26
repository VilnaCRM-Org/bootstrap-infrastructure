"""Contracts for the reusable service-publish workflow and its self-test (S6.1)."""

from __future__ import annotations

import base64
import functools
import hashlib
import http.server
import io
import json
import os
import re
import shutil
import socket
import subprocess  # nosec B404
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from email.message import Message
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/service-publish.yml"
SELFTEST = ROOT / ".github/workflows/service-publish-selftest.yml"
FIXTURES = ROOT / "tests/fixtures/service-publish"
FULL_SHA = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")
EXPRESSION = re.compile(r"\$\{\{.*?\}\}", re.DOTALL)
CHECKOUT = "actions/checkout@34e114876b0b11c390a56381ad16ebd13914f8d5"
UPLOAD = "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02"
GUARD = "steps.signing-key.outputs.key == 'present'"
UNGUARDED = {
    "Resolve and validate inputs",
    "Require the signing key",
    "Write the job summary",
    "List the local registry catalog after a failure",
    "Clean up the signing material",
    "Log out of GHCR",
}
BASE_IMAGE = (
    "FROM busybox:1.37.0@sha256:"
    "5b0da975d434fb4475a57a353c505122dffbe8b066b7414a3a4391e20bc41028"
)

PREDECESSOR = (
    "docker-image://docker.io/library/busybox@sha256:"
    "5b0da975d434fb4475a57a353c505122dffbe8b066b7414a3a4391e20bc41028"
)


def load(path: Path) -> dict[Any, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def publish_steps() -> list[dict[str, Any]]:
    return load(WORKFLOW)["jobs"]["publish"]["steps"]


def step(name_part: str) -> dict[str, Any]:
    matches = [item for item in publish_steps() if name_part in item.get("name", "")]
    assert len(matches) == 1, name_part
    return matches[0]


def all_runs() -> list[str]:
    return [item["run"] for item in publish_steps() if "run" in item]


def test_workflow_is_reusable_only_with_the_documented_interface() -> None:
    triggers = load(WORKFLOW)[True]
    assert set(triggers) == {"workflow_call"}
    inputs = triggers["workflow_call"]["inputs"]
    assert set(inputs) == {
        "context",
        "dockerfile",
        "target",
        "expect-build-failure",
        "chart",
        "build-args",
        "build-contexts",
        "smoke-target",
        "signing-key",
        "expect-signing-key-failure",
        "expect-critical-finding",
        "quality-target",
    }
    assert inputs["expect-critical-finding"]["default"] is False
    for name in ("build-args", "build-contexts", "quality-target", "smoke-target"):
        assert inputs[name]["default"] == "" and inputs[name]["type"] == "string"
    assert inputs["chart"]["default"] == "" and inputs["chart"]["type"] == "string"
    assert inputs["signing-key"]["default"] == "auto"
    assert inputs["expect-signing-key-failure"]["default"] is False
    assert inputs["expect-signing-key-failure"]["type"] == "boolean"
    secrets = triggers["workflow_call"]["secrets"]
    assert set(secrets) == {"COSIGN_PRIVATE_KEY", "COSIGN_PASSWORD"}
    assert all(item["required"] is False for item in secrets.values())
    assert inputs["context"]["default"] == "."
    assert inputs["dockerfile"]["default"] == "Dockerfile"
    assert inputs["target"]["default"] == "ghcr"
    assert inputs["expect-build-failure"]["type"] == "boolean"
    assert inputs["expect-build-failure"]["default"] is False
    assert all(item["type"] in {"string", "boolean"} for item in inputs.values())
    outputs = triggers["workflow_call"]["outputs"]
    assert set(outputs) == {
        "image",
        "digest",
        "chart",
        "chart-digest",
        "signatures",
        "signing-key",
    }
    assert outputs["image"]["description"] == "Image name without tag."
    assert outputs["digest"]["value"] == "${{ jobs.publish.outputs.digest }}"
    for name, item in outputs.items():
        assert item["value"] == f"${{{{ jobs.publish.outputs.{name} }}}}"
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "pull_request_target" not in text and "workflow_dispatch" not in text


def test_permissions_are_read_only_except_on_the_publish_job() -> None:
    workflow = load(WORKFLOW)
    assert workflow["permissions"] == {"contents": "read"}
    assert list(workflow["jobs"]) == ["quality", "publish"]
    assert workflow["jobs"]["quality"]["permissions"] == {"contents": "read"}
    job = workflow["jobs"]["publish"]
    assert job["permissions"] == {
        "contents": "read",
        "packages": "write",
        "id-token": "write",
    }
    assert job["runs-on"] == "ubuntu-24.04"
    assert job["timeout-minutes"] == 60
    # The same condition as the ghcr gate of the resolve step.
    assert job["environment"] == (
        "${{ inputs.target == 'ghcr' && github.event_name == 'push' "
        "&& github.ref == 'refs/heads/main' "
        "&& github.repository_owner == 'VilnaCRM-Org' "
        "&& github.event.repository.fork == false && 'publish' || '' }}"
    )
    assert workflow["defaults"] == {"run": {"shell": "bash"}}
    assert "concurrency" not in workflow and "concurrency" not in job
    assert "id-token" not in str(workflow["permissions"])


def test_only_pinned_checkout_and_upload_artifact_actions_are_used() -> None:
    uses = [item["uses"] for item in publish_steps() if "uses" in item]
    assert sorted(uses) == sorted([CHECKOUT, UPLOAD])
    assert all(FULL_SHA.match(value) for value in uses)
    assert not any(value.startswith("docker/") for value in uses)
    assert "docker/setup" not in WORKFLOW.read_text(encoding="utf-8")
    assert "docker/build-push-action" not in WORKFLOW.read_text(encoding="utf-8")
    checkout = next(item for item in publish_steps() if item.get("uses") == CHECKOUT)
    assert checkout["with"] == {"persist-credentials": False}
    upload = next(item for item in publish_steps() if item.get("uses") == UPLOAD)
    assert upload["with"]["retention-days"] == 30
    assert upload["with"]["if-no-files-found"] == "error"
    assert upload["with"]["name"] == "sbom-${{ steps.digest.outputs.short }}"


def test_run_blocks_never_interpolate_expressions_or_untrusted_data() -> None:
    for script in all_runs():
        assert not EXPRESSION.search(script), script
        assert "inputs." not in script.replace("INPUT_", "")
        assert "github.event" not in script and "head_ref" not in script
        assert script.startswith("set -euo pipefail\n")


def test_untrusted_context_reaches_the_workflow_only_through_env_or_with() -> None:
    for item in publish_steps():
        for value in item.get("env", {}).values():
            assert "github.head_ref" not in str(value)
    resolve = step("Resolve and validate inputs")["env"]
    assert resolve == {
        "INPUT_TARGET": "${{ inputs.target }}",
        "INPUT_EXPECT_FAILURE": "${{ inputs.expect-build-failure }}",
        "INPUT_CONTEXT": "${{ inputs.context }}",
        "INPUT_DOCKERFILE": "${{ inputs.dockerfile }}",
        "INPUT_CHART": "${{ inputs.chart }}",
        "INPUT_BUILD_ARGS": "${{ inputs.build-args }}",
        "INPUT_BUILD_CONTEXTS": "${{ inputs.build-contexts }}",
        "INPUT_SMOKE_TARGET": "${{ inputs.smoke-target }}",
        "INPUT_SIGNING_KEY": "${{ inputs.signing-key }}",
        "INPUT_EXPECT_KEY_FAILURE": "${{ inputs.expect-signing-key-failure }}",
        "INPUT_EXPECT_CRITICAL": "${{ inputs.expect-critical-finding }}",
        "EVENT_NAME": "${{ github.event_name }}",
        "REF": "${{ github.ref }}",
        "REPOSITORY": "${{ github.repository }}",
        "OWNER": "${{ github.repository_owner }}",
        "FORK": "${{ github.event.repository.fork }}",
    }
    for item in publish_steps():
        if item.get("name") != "Resolve and validate inputs":
            assert "inputs." not in str(item), item


def test_ghcr_gate_lives_only_in_the_resolve_step_with_the_owner_condition() -> None:
    gate = (
        '[[ "$INPUT_TARGET" == ghcr && "$EVENT_NAME" == push '
        '&& "$REF" == refs/heads/main && "$owner" == vilnacrm-org '
        '&& "$FORK" == false ]]'
    )
    assert gate in step("Resolve and validate inputs")["run"]
    assert 'owner="${OWNER,,}"' in step("Resolve and validate inputs")["run"]
    for item in publish_steps():
        if item.get("name") == "Resolve and validate inputs":
            continue
        assert "refs/heads/main" not in str(item)
        if item.get("name") != "Require the signing key":
            assert "vilnacrm-org" not in str(item)
    login = step("Log in to GHCR")
    assert login["if"] == f"{GUARD} && steps.resolve.outputs.target == 'ghcr'"
    assert login["env"] == {"GHCR_TOKEN": "${{ github.token }}"}
    assert "--password-stdin" in login["run"]
    assert "printf '%s' \"$GHCR_TOKEN\" |" in login["run"]
    assert sum("docker login" in script for script in all_runs()) == 1
    local = step("Start the local registry")
    assert local["if"] == f"{GUARD} && steps.resolve.outputs.target == 'local'"
    assert "-p 127.0.0.1:5000:5000" in local["run"]
    assert '"$REGISTRY_IMAGE"' in local["run"]


def test_resolve_step_validates_paths_target_and_names() -> None:
    script = step("Resolve and validate inputs")["run"]
    for needle in (
        "^[A-Za-z0-9._/-]+$",
        '[[ "$value" != /* ]]',
        '[[ "/$value/" != *"/../"* ]]',
        "^[a-z0-9]+((\\.|_|__|-+)[a-z0-9]+)*$",
        "ghcr | local",
        "true | false",
        "registry=ghcr.io/vilnacrm-org",
        "registry=localhost:5000/vilnacrm-org",
        'echo "image=$registry/$name"',
    ):
        assert needle in script, needle


def test_tools_are_downloaded_from_release_urls_and_checksum_verified() -> None:
    script = step("Install buildx, syft, cosign, trivy and helm")["run"]
    assert (
        "https://github.com/docker/buildx/releases/download/"
        "v${BUILDX_VERSION}/buildx-v${BUILDX_VERSION}.linux-amd64"
    ) in script
    assert (
        "https://github.com/anchore/syft/releases/download/"
        "v${SYFT_VERSION}/syft_${SYFT_VERSION}_linux_amd64.tar.gz"
    ) in script
    assert (
        "https://github.com/sigstore/cosign/releases/download/"
        "v${COSIGN_VERSION}/cosign-linux-amd64"
    ) in script
    assert "https://get.helm.sh/helm-v${HELM_VERSION}-linux-amd64.tar.gz" in script
    assert script.count("sha256sum --check --strict -") == 5
    assert script.index("${BUILDX_SHA256}") < script.index("install -m 0755")
    assert script.index("${SYFT_SHA256}") < script.index("tar -xzf")
    assert script.index("${COSIGN_SHA256}") < script.index(
        'install -m 0755 "$downloads/cosign"'
    )
    assert (
        "https://github.com/aquasecurity/trivy/releases/download/"
        "v${TRIVY_VERSION}/trivy_${TRIVY_VERSION}_Linux-64bit.tar.gz"
    ) in script
    assert script.index("${TRIVY_SHA256}") < script.index('"$RUNNER_TEMP/bin" trivy')
    assert script.index("${HELM_SHA256}") < script.index("--strip-components=1")
    assert "linux-amd64/helm" in script
    assert '"$RUNNER_ARCH" != X64' in script
    assert "--proto '=https'" in script


def test_builder_uses_the_pinned_image_host_network_and_http_registry() -> None:
    script = step("Create the BuildKit builder")["run"]
    assert '[registry."localhost:5000"]' in script and "http = true" in script
    for needle in (
        "--name publish",
        "--driver docker-container",
        '--driver-opt "image=$BUILDKIT_IMAGE"',
        "--driver-opt network=host",
        '--buildkitd-config "$config"',
        "--use --bootstrap",
    ):
        assert needle in script, needle


def test_build_step_flags_are_atomic_and_attested() -> None:
    build = step("Build and push by digest")
    script = build["run"]
    for needle in (
        "--builder publish",
        "--platform linux/amd64,linux/arm64",
        '--attest "type=sbom,generator=$SYFT_SCANNER_IMAGE"',
        "--attest type=provenance,mode=max,version=v1",
        '"org.opencontainers.image.source=$GITHUB_SERVER_URL/$GITHUB_REPOSITORY"',
        '"org.opencontainers.image.revision=$GITHUB_SHA"',
        '"type=image,name=$IMAGE,push-by-digest=true,name-canonical=true,push=true"',
        "--progress=plain",
        '--metadata-file "$RUNNER_TEMP/metadata.json"',
        '"$RUNNER_TEMP/build.log"',
        '--file "${CONTEXT%/}/$DOCKERFILE"',
    ):
        assert needle in script, needle
    assert script.count("docker buildx build") == 1
    assert "--platform linux/amd64 " not in script and "--load" not in script
    assert "continue-on-error" not in build
    assert build["env"]["IMAGE"] == "${{ steps.resolve.outputs.image }}"
    assert 'exit "$status"' in script and "EXPECT_FAILURE" in script


def test_expect_failure_assertion_checks_arm64_error_amd64_done_and_catalog() -> None:
    assertion = step("Assert the expected arm64 build failure")
    script = assertion["run"]
    assert (
        assertion["if"] == f"{GUARD} && steps.resolve.outputs.expect_failure == 'true'"
    )
    for needle in (
        '[[ "$BUILD_STATUS" -ne 0 ]]',
        "find_step linux/arm64",
        "find_step linux/amd64",
        '$2 == "[" platform && ($4 == "RUN" || $5 == "RUN")',
        'grep -Eq "^#${arm_step} ERROR" "$log"',
        'grep -Eq "^#${amd_step} DONE" "$log"',
        '[[ "$arm_command" == "$amd_command" ]]',
        "http://localhost:5000/v2/_catalog",
        "index($repository) | not",
        'repository="${IMAGE#localhost:5000/}"',
    ):
        assert needle in script, needle


def test_steps_after_the_build_are_skipped_in_expect_failure_mode() -> None:
    guarded = (
        "Read the image digest",
        "Verify platforms, SBOM and provenance",
        "Export per-platform SBOMs with syft",
        "Upload the SBOMs",
        "Refuse critical vulnerabilities",
    )
    for name in guarded:
        assert step(name)["if"] == (
            f"{GUARD} && steps.resolve.outputs.expect_failure != 'true'"
        )


def test_digest_step_validates_the_metadata_digest() -> None:
    digest = step("Read the image digest")
    assert digest["id"] == "digest"
    assert "'.[\"containerimage.digest\"] // empty'" in digest["run"]
    assert "^sha256:[0-9a-f]{64}$" in digest["run"]
    assert 'echo "digest=$digest"' in digest["run"]
    job = load(WORKFLOW)["jobs"]["publish"]
    assert job["outputs"] == {
        "image": "${{ steps.resolve.outputs.image }}",
        "digest": "${{ steps.digest.outputs.digest }}",
        "chart": "${{ steps.push.outputs.chart }}",
        "chart-digest": "${{ steps.push.outputs.chart_digest }}",
        "signatures": "${{ steps.sign.outputs.signatures }}",
        "signing-key": "${{ steps.signing-key.outputs.key }}",
    }


def test_verify_step_inspects_both_platforms_sbom_and_provenance() -> None:
    script = step("Verify platforms, SBOM and provenance")["run"]
    for needle in (
        "docker buildx imagetools inspect --builder publish",
        '"$reference" --format "$1"',
        "inspect '{{json .}}'",
        ".manifest.manifests[]",
        'has("vnd.docker.reference.type") | not',
        '"linux/amd64,linux/arm64"',
        "inspect '{{json .SBOM}}'",
        '.["linux/amd64"].SPDX | type == "object"',
        '.["linux/arm64"].SPDX | type == "object"',
        "inspect '{{json .Provenance}}'",
        '.["linux/amd64"].SLSA | type == "object"',
        '.["linux/arm64"].SLSA | type == "object"',
        'reference="$IMAGE@$DIGEST"',
    ):
        assert needle in script, needle


def test_syft_export_scans_each_platform_from_the_pushed_digest() -> None:
    export = step("Export per-platform SBOMs with syft")
    assert 'syft scan "registry:$IMAGE@$DIGEST"' in export["run"]
    assert "linux/amd64 linux/arm64" in export["run"]
    assert "spdx-json=" in export["run"]
    assert export["env"]["SYFT_CHECK_FOR_APP_UPDATE"] == "false"
    insecure = export["env"]["SYFT_REGISTRY_INSECURE_USE_HTTP"]
    assert "steps.resolve.outputs.target == 'local'" in insecure


def test_summary_and_failure_catalog_listing() -> None:
    assert "GITHUB_STEP_SUMMARY" in step("Write the job summary")["run"]
    failure = step("List the local registry catalog")
    assert failure["if"] == "failure() && steps.resolve.outputs.target == 'local'"
    assert "http://localhost:5000/v2/_catalog" in failure["run"]


def test_image_refs_and_pins_come_only_from_env() -> None:
    env = load(WORKFLOW)["env"]
    assert set(env) == {
        "SYFT_VERSION",
        "SYFT_SHA256",
        "BUILDX_VERSION",
        "BUILDX_SHA256",
        "COSIGN_VERSION",
        "COSIGN_SHA256",
        "TRIVY_VERSION",
        "TRIVY_SHA256",
        "HELM_VERSION",
        "HELM_SHA256",
        "BUILDKIT_IMAGE",
        "SYFT_SCANNER_IMAGE",
        "REGISTRY_IMAGE",
        "COSIGN_PUBLIC_KEY",
        "LIBRARY_CHART",
        "LIBRARY_SIGNER",
    }
    for value in env.values():
        assert isinstance(value, str) and "${{" not in value
    for key in ("BUILDKIT_IMAGE", "SYFT_SCANNER_IMAGE", "REGISTRY_IMAGE"):
        assert re.fullmatch(r"[a-z0-9./-]+:[0-9v.]+@sha256:[0-9a-f]{64}", env[key])
    assert "localhost:5000" in WORKFLOW.read_text(encoding="utf-8")
    assert "127.0.0.1:5000" in WORKFLOW.read_text(encoding="utf-8")
    for script in all_runs():
        assert "@sha256:" not in script


def test_selftest_wiring() -> None:
    workflow = load(SELFTEST)
    assert set(workflow[True]) == {"pull_request", "push"}
    assert workflow[True]["push"] == {"branches": ["main"]}
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["concurrency"]["cancel-in-progress"] == (
        "${{ github.event_name == 'pull_request' }}"
    )
    assert "github.workflow" in workflow["concurrency"]["group"]
    jobs = workflow["jobs"]
    tested = [
        "ok",
        "arm64-fails",
        "arm64-smoke-fails",
        "critical-finding",
        "key-missing",
    ]
    assert list(jobs) == ["changes", *tested, "assert"]
    assert jobs["changes"]["name"] == "Detect changes"
    for name in tested:
        assert jobs[name]["uses"] == "./.github/workflows/service-publish.yml"
        assert jobs[name]["permissions"] == {
            "contents": "read",
            "packages": "write",
            "id-token": "write",
        }
        assert jobs[name]["with"]["target"] == "local"
        assert jobs[name]["needs"] == "changes"
        assert jobs[name]["if"] == (
            "${{ !cancelled() && (needs.changes.result != 'success' "
            "|| needs.changes.outputs.service_publish == 'true') }}"
        )
        assert "timeout-minutes" not in jobs[name]
        assert "secrets" not in jobs[name]
    assert jobs["ok"]["with"] == {
        "quality-target": "help",
        "context": "tests/fixtures/service-publish/ok",
        "target": "local",
        "chart": (
            "${{ github.event.repository.name == 'bootstrap-infrastructure' "
            "&& 'tests/fixtures/service-publish/chart' || '' }}"
        ),
        "build-args": "COMMIT_SHA=${{ github.sha }}\n",
        "smoke-target": "smoke",
        "build-contexts": f"predecessor={PREDECESSOR}\n",
    }
    assert jobs["arm64-smoke-fails"]["with"] == {
        "context": "tests/fixtures/service-publish/arm64-smoke-fails",
        "target": "local",
        "smoke-target": "smoke",
        "expect-build-failure": True,
    }
    assert jobs["arm64-fails"]["with"] == {
        "context": "tests/fixtures/service-publish/arm64-fails",
        "target": "local",
        "expect-build-failure": True,
    }
    assert jobs["critical-finding"]["with"] == {
        "context": "tests/fixtures/service-publish/critical-finding",
        "target": "local",
        "expect-critical-finding": True,
    }
    assert jobs["key-missing"]["with"] == {
        "context": "tests/fixtures/service-publish/ok",
        "target": "local",
        "signing-key": "secret",
        "expect-signing-key-failure": True,
    }
    assert jobs["assert"]["needs"] == tested
    assert jobs["assert"]["permissions"] == {"contents": "read"}
    assert jobs["assert"]["timeout-minutes"] == 5
    check = jobs["assert"]["steps"][0]
    script = check["run"]
    assert "^sha256:[0-9a-f]{64}$" in script
    assert check["env"]["DIGEST"] == "${{ needs.ok.outputs.digest }}"
    assert check["env"]["CHART_DIGEST"] == "${{ needs.ok.outputs.chart-digest }}"
    assert check["env"]["REPOSITORY_NAME"] == "${{ github.event.repository.name }}"
    assert '"$REPOSITORY_NAME" == bootstrap-infrastructure' in script
    assert '-z "$CHART" && -z "$CHART_DIGEST"' in script
    assert check["env"]["MISSING_KEY"] == "${{ needs.key-missing.outputs.signing-key }}"
    assert not EXPRESSION.search(script)
    assert "key+keyless" in script and "dependabot[bot]" in script
    assert "VilnaCRM-Org/bootstrap-infrastructure" in script
    assert "localhost:5000/vilnacrm-org/charts/bootstrap-infrastructure" in script
    assert '-n "$CRITICAL_DIGEST" && -z "$CRITICAL_SIGNATURES"' in script
    assert '-z "$MISSING_DIGEST"' in script


def test_fixture_chart_is_named_like_the_repository_and_has_no_templates() -> None:
    chart = FIXTURES / "chart"
    data = load(chart / "Chart.yaml")
    assert data["name"] == "bootstrap-infrastructure"
    assert data["apiVersion"] == "v2" and data["type"] == "application"
    assert data["version"] == "0.1.0"
    assert [item.name for item in chart.iterdir()] == ["Chart.yaml"]


def test_fixtures_pin_the_base_image_and_only_arm64_can_fail() -> None:
    ok = (FIXTURES / "ok/Dockerfile").read_text(encoding="utf-8").splitlines()
    assert ok[0] == "FROM scratch AS predecessor"
    assert ok[2] == f"{BASE_IMAGE} AS release" and "RUN uname -m > /arch" in ok
    assert "COPY --from=predecessor /etc/passwd /predecessor-passwd" in ok
    failing = (FIXTURES / "arm64-fails/Dockerfile").read_text(encoding="utf-8")
    assert failing.splitlines()[0] == BASE_IMAGE
    run = 'RUN if [ "$(uname -m)" = aarch64 ]; then sleep 20; exit 1; fi'
    assert run in failing.splitlines()
    smoke = (FIXTURES / "arm64-smoke-fails/Dockerfile").read_text(encoding="utf-8")
    assert smoke.splitlines()[0] == f"{BASE_IMAGE} AS release"
    # The only RUN step is the smoke test, or the assertion would look at another one.
    assert [line for line in smoke.splitlines() if line.startswith("RUN")] == [run]
    for name in ("ok", "arm64-fails", "arm64-smoke-fails", "critical-finding"):
        lines = (FIXTURES / name / "Dockerfile").read_text().splitlines()
        assert lines[-2:] == ["USER 65534", "HEALTHCHECK NONE"]


# --- behaviour of the resolve step ------------------------------------------------


def run_resolve(tmp_path: Path, **overrides: str) -> tuple[int, dict[str, str]]:
    env = {
        "INPUT_TARGET": "ghcr",
        "INPUT_EXPECT_FAILURE": "false",
        "INPUT_CONTEXT": ".",
        "INPUT_DOCKERFILE": "Dockerfile",
        "INPUT_CHART": "",
        "INPUT_BUILD_ARGS": "",
        "INPUT_BUILD_CONTEXTS": "",
        "INPUT_SMOKE_TARGET": "",
        "INPUT_SIGNING_KEY": "auto",
        "INPUT_EXPECT_KEY_FAILURE": "false",
        "INPUT_EXPECT_CRITICAL": "false",
        "EVENT_NAME": "push",
        "REF": "refs/heads/main",
        "REPOSITORY": "VilnaCRM-Org/Website",
        "OWNER": "VilnaCRM-Org",
        "FORK": "false",
        **overrides,
    }
    output = tmp_path / "output"
    output.write_text("", encoding="utf-8")
    bash = shutil.which("bash")
    assert bash is not None
    result = subprocess.run(  # nosec B603
        [
            bash,
            "--noprofile",
            "--norc",
            "-c",
            step("Resolve and validate inputs")["run"],
        ],
        env={"PATH": os.environ["PATH"], "GITHUB_OUTPUT": str(output), **env},
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    pairs = [line.split("=", 1) for line in output.read_text().splitlines()]
    return result.returncode, {key: value for key, value in pairs}


def test_main_push_of_the_organisation_targets_ghcr(tmp_path: Path) -> None:
    code, out = run_resolve(tmp_path)
    assert code == 0
    assert out["target"] == "ghcr"
    assert out["image"] == "ghcr.io/vilnacrm-org/website"
    assert out["expect_failure"] == "false" and out["context"] == "."


@pytest.mark.parametrize(
    "overrides",
    [
        {"EVENT_NAME": "pull_request"},
        {"EVENT_NAME": "workflow_dispatch"},
        {"REF": "refs/heads/feature"},
        {"REF": "refs/tags/v1.0.0"},
        {"REF": "refs/pull/7/merge", "EVENT_NAME": "pull_request"},
        {"OWNER": "someone-else", "REPOSITORY": "someone-else/Website"},
        {"INPUT_TARGET": "local"},
        {"FORK": "true"},
        {"FORK": ""},
    ],
)
def test_everything_but_a_main_push_of_the_organisation_stays_local(
    tmp_path: Path, overrides: dict[str, str]
) -> None:
    code, out = run_resolve(tmp_path, **overrides)
    assert code == 0
    assert out["target"] == "local"
    assert out["registry"] == "localhost:5000/vilnacrm-org"
    assert out["image"].startswith("localhost:5000/vilnacrm-org/")


@pytest.mark.parametrize(
    ("repository", "image"),
    [
        ("VilnaCRM-Org/service--api", "ghcr.io/vilnacrm-org/service--api"),
        ("VilnaCRM-Org/service__api", "ghcr.io/vilnacrm-org/service__api"),
        ("VilnaCRM-Org/a.b_c-d", "ghcr.io/vilnacrm-org/a.b_c-d"),
    ],
)
def test_docker_separator_grammar_is_accepted(
    tmp_path: Path, repository: str, image: str
) -> None:
    code, out = run_resolve(tmp_path, REPOSITORY=repository)
    assert code == 0 and out["image"] == image


def test_owner_comparison_is_case_insensitive(tmp_path: Path) -> None:
    code, out = run_resolve(tmp_path, OWNER="VILNACRM-ORG")
    assert code == 0 and out["target"] == "ghcr"


@pytest.mark.parametrize(
    "overrides",
    [
        {"INPUT_CONTEXT": "../x"},
        {"INPUT_CONTEXT": "a/../b"},
        {"INPUT_CONTEXT": ".."},
        {"INPUT_CONTEXT": "/abs"},
        {"INPUT_CONTEXT": ""},
        {"INPUT_CONTEXT": "a b"},
        {"INPUT_CONTEXT": "a;b"},
        {"INPUT_CONTEXT": "$(id)"},
        {"INPUT_CONTEXT": "-"},
        {"INPUT_CONTEXT": "--no-cache"},
        {"INPUT_CONTEXT": "-f"},
        {"INPUT_CONTEXT": "a/-b"},
        {"INPUT_DOCKERFILE": "-f"},
        {"INPUT_DOCKERFILE": "--no-cache"},
        {"INPUT_DOCKERFILE": "a/-b"},
        {"INPUT_DOCKERFILE": "../Dockerfile"},
        {"INPUT_DOCKERFILE": "/etc/passwd"},
        {"INPUT_DOCKERFILE": ""},
        {"INPUT_DOCKERFILE": "a`b"},
        {"INPUT_TARGET": "docker"},
        {"INPUT_TARGET": ""},
        {"INPUT_EXPECT_FAILURE": "yes"},
        {"INPUT_EXPECT_FAILURE": "true", "INPUT_TARGET": "ghcr"},
        {"REPOSITORY": "VilnaCRM-Org/-bad"},
        {"REPOSITORY": "VilnaCRM-Org/a..b"},
        {"REPOSITORY": "VilnaCRM-Org/a___b"},
        {"REPOSITORY": "VilnaCRM-Org/a_"},
        {"REPOSITORY": "VilnaCRM-Org/_a"},
        {"REPOSITORY": "VilnaCRM-Org/bad name"},
    ],
)
def test_invalid_inputs_fail_before_any_output(
    tmp_path: Path, overrides: dict[str, str]
) -> None:
    code, out = run_resolve(tmp_path, **overrides)
    assert code == 1 and out == {}


@pytest.mark.parametrize(
    "context", [".", "service", "tests/fixtures/service-publish/ok", "a.b/c_d-e"]
)
def test_valid_contexts_are_accepted(tmp_path: Path, context: str) -> None:
    code, out = run_resolve(tmp_path, INPUT_CONTEXT=context)
    assert code == 0 and out["context"] == context


def test_expect_failure_is_accepted_with_the_local_target(tmp_path: Path) -> None:
    code, out = run_resolve(tmp_path, INPUT_TARGET="local", INPUT_EXPECT_FAILURE="true")
    assert code == 0 and out["expect_failure"] == "true" and out["target"] == "local"


SHA = "a" * 40
IMAGE_PIN = "ghcr.io/vilnacrm-org/website@sha256:" + "b" * 64


def test_build_args_and_contexts_are_normalized_to_single_words(tmp_path: Path) -> None:
    code, out = run_resolve(
        tmp_path,
        INPUT_BUILD_ARGS=f"\nCOMMIT_SHA={SHA}\nEMPTY=\nAT=2026-12-20T10:00:00Z\n",
        INPUT_BUILD_CONTEXTS=(
            f"predecessor=docker-image://{IMAGE_PIN}\n"
            f"other=docker-image://localhost:5000/a/b@sha256:{'c' * 64}\n"
        ),
    )
    assert code == 0
    assert out["build_args"] == f"COMMIT_SHA={SHA} EMPTY= AT=2026-12-20T10:00:00Z"
    assert out["build_contexts"] == (
        f"predecessor=docker-image://{IMAGE_PIN} "
        f"other=docker-image://localhost:5000/a/b@sha256:{'c' * 64}"
    )


def test_build_args_and_contexts_default_to_nothing(tmp_path: Path) -> None:
    code, out = run_resolve(tmp_path)
    assert code == 0 and out["build_args"] == "" and out["build_contexts"] == ""


@pytest.mark.parametrize(
    "value",
    [
        "GITHUB_TOKEN",
        "--push",
        "--output=type=local",
        "A=b c",
        "A=b\tc",
        "A=b\r",
        "A=$(id)",
        "A=`id`",
        'A="b"',
        "A=b;c",
        "A=b,c",
        "=b",
        "1A=b",
        "A-B=c",
        " A=b",
        "A=1\nA=2",
        "A=1\n--load",
        "BUILDKIT_SYNTAX=evil/frontend",
        "buildkit_syntax=evil/frontend",
        "BUILDKIT_INLINE_CACHE=1",
        "HTTP_PROXY=http://evil",
        "https_proxy=http://evil",
        "ALL_PROXY=http://evil",
    ],
)
def test_invalid_build_args_fail_before_any_output(tmp_path: Path, value: str) -> None:
    code, out = run_resolve(tmp_path, INPUT_BUILD_ARGS=value)
    assert code == 1 and out == {}


@pytest.mark.parametrize(
    "value",
    [
        "predecessor",
        "predecessor=.",
        "predecessor=/etc",
        "predecessor=https://example.com/x.git",
        "predecessor=oci-layout:///tmp/x@sha256:" + "b" * 64,
        "predecessor=docker-image://ghcr.io/vilnacrm-org/website:latest",
        "predecessor=docker-image://ghcr.io/vilnacrm-org/website:1@sha256:" + "b" * 64,
        "predecessor=docker-image://ghcr.io/x@sha256:" + "b" * 63,
        "predecessor=docker-image://website@sha256:" + "b" * 64,
        f"--build-arg=docker-image://{IMAGE_PIN}",
        f"Pred=docker-image://{IMAGE_PIN}",
        f"a/b=docker-image://{IMAGE_PIN}",
        f"context=docker-image://{IMAGE_PIN}",
        f"dockerfile=docker-image://{IMAGE_PIN}",
        f"p=docker-image://{IMAGE_PIN} --push",
        f"p=docker-image://{IMAGE_PIN}\np=docker-image://{IMAGE_PIN}",
    ],
)
def test_invalid_build_contexts_fail_before_any_output(
    tmp_path: Path, value: str
) -> None:
    code, out = run_resolve(tmp_path, INPUT_BUILD_CONTEXTS=value)
    assert code == 1 and out == {}


@pytest.mark.parametrize(
    "name", ["contexts", "context-a", "my_dockerfile", "dockerfile2"]
)
def test_names_that_only_contain_a_reserved_word_are_accepted(
    tmp_path: Path, name: str
) -> None:
    code, out = run_resolve(
        tmp_path, INPUT_BUILD_CONTEXTS=f"{name}=docker-image://{IMAGE_PIN}"
    )
    assert code == 0 and out["build_contexts"] == f"{name}=docker-image://{IMAGE_PIN}"


def run_confine(
    workspace: Path,
    context: str,
    dockerfile: str = "Dockerfile",
    chart: str = "",
    smoke: str = "",
) -> int:
    bash = shutil.which("bash")
    assert bash is not None
    result = subprocess.run(  # nosec B603
        [bash, "--noprofile", "--norc", "-c", step("Confine the build context")["run"]],
        env={
            "PATH": os.environ["PATH"],
            "GITHUB_WORKSPACE": str(workspace),
            "CONTEXT": context,
            "DOCKERFILE": dockerfile,
            "CHART": chart,
            "SMOKE_TARGET": smoke,
        },
        cwd=workspace,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    return result.returncode


def test_confine_step_runs_right_after_checkout_and_reads_resolved_outputs() -> None:
    names = [item.get("uses") or item["name"] for item in publish_steps()]
    assert names.index("Confine the build context to the workspace") == (
        names.index(CHECKOUT) + 1
    )
    env = step("Confine the build context")["env"]
    assert env == {
        "CONTEXT": "${{ steps.resolve.outputs.context }}",
        "DOCKERFILE": "${{ steps.resolve.outputs.dockerfile }}",
        "CHART": "${{ steps.resolve.outputs.chart }}",
        "SMOKE_TARGET": "${{ steps.resolve.outputs.smoke_target }}",
    }


@pytest.mark.parametrize(
    ("dockerfile", "code"),
    [
        ("FROM a AS release\nFROM release AS smoke\nFROM release\n", 0),
        ("from --platform=$P a as Smoke\nFROM b AS release\n", 0),
        # The last stage would be published, with the test in it.
        ("FROM a AS release\nFROM release AS smoke\n", 1),
        ("FROM a AS release\nFROM release\n", 1),
        ("FROM a AS smoke\nFROM a AS SMOKE\n", 1),
        # These lines are no stages, so the smoke stage is the last one.
        ("FROM a AS smoke\nRUN python3 <<EOF\nfrom x import y\nEOF\n", 1),
        ("FROM a AS smoke\nRUN echo \\\nfrom b\n", 1),
        ("FROM a AS smoke\nRUN echo \\ \n# text\n\n  from b\n", 1),
        ("# escape=`\nFROM a AS smoke\nRUN echo `\nfrom b\n", 1),
        ("FROM a AS smoke\nRUN echo \\\n  b\nFROM b\n", 0),
        # Many comments with Windows line ends must not take minutes.
        ("FROM a AS smoke\r\nFROM b\r\nRUN c \\\r\n" + "# x\r\n" * 500 + "d\r\n", 0),
        ("FROM a AS smoke\r\nRUN c \\\r\n" + "# x\r\n" * 500 + "FROM b\r\n", 1),
    ],
)
def test_the_smoke_stage_exists_and_is_not_the_last(
    tmp_path: Path, dockerfile: str, code: int
) -> None:
    (tmp_path / "Dockerfile").write_text(dockerfile, encoding="utf-8")
    assert run_confine(tmp_path, ".", smoke="smoke") == code
    assert run_confine(tmp_path, ".") == 0


def test_confine_step_accepts_normal_paths(tmp_path: Path) -> None:
    (tmp_path / "svc").mkdir()
    (tmp_path / "svc/Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    (tmp_path / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    assert run_confine(tmp_path, "svc") == 0
    assert run_confine(tmp_path, ".") == 0


def test_confine_step_rejects_symlink_escapes(tmp_path: Path) -> None:
    workspace, outside = tmp_path / "ws", tmp_path / "outside"
    workspace.mkdir()
    outside.mkdir()
    (outside / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    (workspace / "link").symlink_to(outside)
    assert run_confine(workspace, "link") == 1
    (workspace / "svc").mkdir()
    (workspace / "svc/Dockerfile").symlink_to(outside / "Dockerfile")
    assert run_confine(workspace, "svc") == 1


def test_confine_step_rejects_missing_paths(tmp_path: Path) -> None:
    assert run_confine(tmp_path, "missing") != 0


PINNED_FRONTEND = "docker/dockerfile:1.14@sha256:" + "a" * 64


@pytest.mark.parametrize(
    ("header", "accepted"),
    [
        ("", True),
        (f"# syntax={PINNED_FRONTEND}\n", True),
        (f"#  SYNTAX = {PINNED_FRONTEND}\n", True),
        ("# syntax=docker/dockerfile:1\n", False),
        ("#syntax=docker/dockerfile:1\n", False),
        ("  # Syntax = example.com/frontend:latest\n", False),
        ("# syntax=docker/dockerfile@sha256:" + "A" * 64 + "\n", False),
        ("# check=error=true\n", True),
        ("\ufeff# syntax=docker/dockerfile:1\n", False),
        (f"\ufeff# syntax={PINNED_FRONTEND}\n", True),
        ("// syntax=docker/dockerfile:1\n", False),
        (f"// syntax={PINNED_FRONTEND}\n", True),
        ("/* syntax=docker/dockerfile:1 */\n", False),
        ('{"syntax": "docker/dockerfile:1"}\n', False),
        (f'{{"syntax": "{PINNED_FRONTEND}"}}\n', False),
        ('{"\\u0073yntax":"docker/dockerfile:1"}\n', False),
        (f'{{"\\u0073yntax":"{PINNED_FRONTEND}"}}\n', False),
        ('{"SYNTAX":"docker/dockerfile:1"}\n', False),
        (' \n\t{"syntax":"docker/dockerfile:1"}\n', False),
        ('\ufeff{"syntax":"docker/dockerfile:1"}\n', False),
        ('#!/bin/sh\n{"\\u0073yntax":"docker/dockerfile:1"}\n', False),
        (f'#!/bin/sh\n{{"\\u0073yntax":"{PINNED_FRONTEND}"}}\n', False),
        ('\ufeff#!/bin/sh\n{"syntax":"docker/dockerfile:1"}\n', False),
        ('\ufeff#!/bin/sh\n  {"syntax":"docker/dockerfile:1"}\n', False),
        ("#!/bin/sh\n# syntax=docker/dockerfile:1\n", False),
        (f"\ufeff#!/bin/sh\n# syntax={PINNED_FRONTEND}\n", True),
        ("#!/bin/sh\n", True),
        ("#\u00a0syntax=docker/dockerfile:1\n", False),
        (f"#\u00a0syntax={PINNED_FRONTEND}\n", True),
        ("#\u2003syntax\u2003=\u2003docker/dockerfile:1\n", False),
        ("\u00a0# syntax=docker/dockerfile:1\n", False),
        ("#\tsyntax\t=\tdocker/dockerfile:1\n", False),
        ("# syntax = docker/dockerfile:1 extra\n", False),
        ("RUN echo syntax=docker/dockerfile:1\n", True),
        ("# syntax highlighting = on\n", True),
        ("#\x0bsyntax=docker/dockerfile:1\n", False),
        ("RUN true\x0c# syntax=docker/dockerfile:1\n", False),
        ("# note\u2028# syntax=docker/dockerfile:1\n", False),
        ("# note\x85\n", False),
        ("# note\x1e\n", False),
        ("# syntax=\n", False),
        ("# syntax=docker/dockerfile:1\r\n", False),
    ],
)
def test_confine_step_requires_a_digest_pinned_syntax_frontend(
    tmp_path: Path, header: str, accepted: bool
) -> None:
    body = header if "{" in header else f"{header}FROM scratch\n"
    (tmp_path / "Dockerfile").write_text(body, encoding="utf-8")
    assert (run_confine(tmp_path, ".") == 0) is accepted


def test_ghcr_logout_is_the_last_step_and_always_runs_for_ghcr() -> None:
    last = publish_steps()[-1]
    assert last["name"] == "Log out of GHCR"
    assert last["if"] == "always() && steps.resolve.outputs.target == 'ghcr'"
    assert "docker logout ghcr.io" in last["run"]


# --- S6.2: dual cosign signing, attestation and chart push ------------------------

BASH = shutil.which("bash") or "bash"
PEM = (
    "-----BEGIN PUBLIC KEY-----\n"
    "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA\n"
    "-----END PUBLIC KEY-----\n"
)
INDEX_HEX = "a" * 64
INDEX_DIGEST = f"sha256:{INDEX_HEX}"
IMAGE = "localhost:5000/vilnacrm-org/bootstrap-infrastructure"
PLATFORMS = ("amd64", "arm64")


def write_stub(directory: Path, name: str, body: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    target.write_text("#!/usr/bin/env bash\n" + body, encoding="utf-8")
    target.chmod(0o755)


@functools.cache
def registry_retry() -> str:
    """Return the retry command that the install step writes."""
    script = step("Install buildx, syft, cosign, trivy and helm")["run"]
    return written(script, "registry-retry", "SH")


@functools.cache
def retry_pause() -> str:
    """Return the only command that waits; the install step writes it too."""
    script = step("Install buildx, syft, cosign, trivy and helm")["run"]
    return written(script, "retry-pause", "PAUSE")


def written(script: str, name: str, end: str) -> str:
    head, body = script.split(f"<<'{end}'\n#!/usr/bin/env bash\n")
    assert head.endswith(f'cat > "$RUNNER_TEMP/bin/{name}" ')
    return body.split(f"\n{end}\n")[0] + "\n"


FAR = str(2**40)


def run_step(
    tmp_path: Path, name: str, env: dict[str, str], *, cwd: Path | None = None
) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    runner = tmp_path / "runner"
    runner.mkdir(exist_ok=True)
    output = tmp_path / "gh-output"
    output.write_text("", encoding="utf-8")
    write_stub(tmp_path / "tools", "registry-retry", registry_retry())
    write_stub(tmp_path / "tools", "retry-pause", retry_pause())
    base = {
        "PATH": f"{tmp_path / 'bin'}:{tmp_path / 'tools'}:{os.environ['PATH']}",
        "RUNNER_TEMP": str(runner),
        "GITHUB_OUTPUT": str(output),
        "RETRY_UNTIL": FAR,
    }
    result = subprocess.run(  # nosec B603
        [BASH, "--noprofile", "--norc", "-c", step(name)["run"]],
        env={**base, **env},
        cwd=cwd or tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    pairs = [line.split("=", 1) for line in output.read_text().splitlines()]
    return result, {key: value for key, value in pairs}


# Build arguments and named contexts


def run_build(
    tmp_path: Path, build_args: str, contexts: str, smoke: str = "", stub: str = ""
) -> list[str]:
    calls = tmp_path / "docker-args"
    body = f"printf '%s\\n' \"$@\" >> '{calls}'\n{stub}"
    write_stub(tmp_path / "bin", "docker", body)
    result, out = run_step(
        tmp_path,
        "Build and push by digest",
        {
            "IMAGE": "localhost:5000/vilnacrm-org/website",
            "CONTEXT": ".",
            "DOCKERFILE": "Dockerfile",
            "EXPECT_FAILURE": "false",
            "BUILD_ARGS": build_args,
            "BUILD_CONTEXTS": contexts,
            "SMOKE_TARGET": smoke,
            "SYFT_SCANNER_IMAGE": "scanner",
            "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_REPOSITORY": "VilnaCRM-Org/website",
            "GITHUB_SHA": SHA,
        },
    )
    assert result.returncode == int(out["status"]), result.stderr
    assert (result.returncode == 0) is not bool(stub)
    return calls.read_text(encoding="utf-8").splitlines()


def test_build_step_passes_each_entry_as_one_argument(tmp_path: Path) -> None:
    context = f"predecessor=docker-image://{IMAGE_PIN}"
    calls = run_build(tmp_path, f"COMMIT_SHA={SHA} EMPTY=", context)
    names = [calls[i + 1] for i, item in enumerate(calls) if item == "--build-arg"]
    assert names == [f"COMMIT_SHA={SHA}", "EMPTY="]
    assert calls[calls.index("--build-context") + 1] == context
    assert calls[-1] == "."


def test_build_step_adds_nothing_without_entries(tmp_path: Path) -> None:
    calls = run_build(tmp_path, "", "")
    assert "--build-arg" not in calls and "--build-context" not in calls
    assert "" not in calls
    assert calls.count("build") == 1 and "--target" not in calls


def test_the_smoke_test_of_both_platforms_runs_before_the_push(tmp_path: Path) -> None:
    calls = run_build(tmp_path, f"COMMIT_SHA={SHA}", "", "smoke")
    second = calls.index("build", 2)
    first, push = calls[:second], calls[second:]
    assert calls.count("build") == 2
    for call in (first, push):
        assert call[call.index("--platform") + 1] == "linux/amd64,linux/arm64"
        assert f"COMMIT_SHA={SHA}" in call
    assert first[first.index("--target") + 1] == "smoke"
    assert first[first.index("--output") + 1] == "type=cacheonly"
    assert "--target" not in push and "push=true" in push[push.index("--output") + 1]


def test_a_failed_smoke_test_pushes_nothing(tmp_path: Path) -> None:
    calls = run_build(tmp_path, "", "", "smoke", "exit 7")
    assert calls.count("build") == 1 and "type=cacheonly" in calls
    assert not [item for item in calls if "push" in item]


@pytest.mark.parametrize("name", ["Smoke", "-smoke", "a b", "smoke\nx", "$(id)"])
def test_an_invalid_smoke_target_fails_before_any_output(
    tmp_path: Path, name: str
) -> None:
    code, out = run_resolve(tmp_path, INPUT_SMOKE_TARGET=name)
    assert code == 1 and out == {}
    other = f"smoke=docker-image://docker.io/a/b@sha256:{'a' * 64}"
    replaced = {"INPUT_SMOKE_TARGET": "smoke", "INPUT_BUILD_CONTEXTS": other}
    assert run_resolve(tmp_path, **replaced) == (1, {})
    code, out = run_resolve(tmp_path, INPUT_SMOKE_TARGET="smoke")
    assert code == 0 and out["smoke_target"] == "smoke"


def seed_platform_check(
    tmp_path: Path, args: dict[str, str], arm_args: dict[str, str] | None = None
) -> dict[str, str]:
    def slsa(values: dict[str, str]) -> dict[str, Any]:
        request = {"externalParameters": {"request": {"args": values}}}
        return {"SLSA": {"buildDefinition": request}}

    platforms = [
        {"platform": {"os": "linux", "architecture": arch}}
        for arch in ("amd64", "arm64")
    ]
    documents = {
        "index": {"manifest": {"manifests": platforms}},
        "sbom": {f"linux/{arch}": {"SPDX": {}} for arch in ("amd64", "arm64")},
        "provenance": {
            "linux/amd64": slsa(args),
            "linux/arm64": slsa(args if arm_args is None else arm_args),
        },
    }
    for name, document in documents.items():
        (tmp_path / f"{name}.json").write_text(json.dumps(document), encoding="utf-8")
    write_stub(
        tmp_path / "bin",
        "docker",
        f"""case "${{@: -1}}" in
  *SBOM*) cat '{tmp_path}/sbom.json' ;;
  *Provenance*) cat '{tmp_path}/provenance.json' ;;
  *) cat '{tmp_path}/index.json' ;;
esac
""",
    )
    return {
        "IMAGE": "localhost:5000/vilnacrm-org/website",
        "DIGEST": "sha256:" + "d" * 64,
        "BUILD_ARGS": f"COMMIT_SHA={SHA} QUERY=a:b",
        "BUILD_CONTEXTS": f"predecessor=docker-image://{IMAGE_PIN}",
    }


def run_platform_check(
    tmp_path: Path, args: dict[str, str], *, arm_args: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    env = seed_platform_check(tmp_path, args, arm_args)
    result, _ = run_step(tmp_path, "Verify platforms, SBOM and provenance", env)
    return result


RECORDED = {
    "build-arg:COMMIT_SHA": SHA,
    "build-arg:QUERY": "a:b",
    "context:predecessor": f"docker-image://{IMAGE_PIN}",
}


def test_provenance_that_records_every_entry_is_accepted(tmp_path: Path) -> None:
    result = run_platform_check(tmp_path, RECORDED)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("key", sorted(RECORDED))
def test_provenance_without_an_entry_fails(tmp_path: Path, key: str) -> None:
    wrong = {**RECORDED, key: "other"}
    missing = {name: value for name, value in RECORDED.items() if name != key}
    for args, arm_args in ((wrong, None), (missing, None), (RECORDED, missing)):
        result = run_platform_check(tmp_path, args, arm_args=arm_args)
        assert result.returncode == 1
        assert f"the provenance does not record {key}" in result.stdout


# Interface, guards and secret handling


def test_key_requirement_is_the_second_step_and_cannot_be_skipped() -> None:
    names = [item["name"] for item in publish_steps()]
    assert names[:2] == ["Resolve and validate inputs", "Require the signing key"]
    gate = step("Require the signing key")
    assert gate["id"] == "signing-key"
    assert "if" not in gate and "continue-on-error" not in gate
    env = gate["env"]
    assert env["HAS_PRIVATE_KEY"] == "${{ secrets.COSIGN_PRIVATE_KEY != '' }}"
    assert env["HAS_PASSWORD"] == "${{ secrets.COSIGN_PASSWORD != '' }}"
    assert not any(
        "secrets." in str(value) and "!=" not in str(value) for value in env.values()
    )


def test_every_step_after_the_key_requirement_is_guarded_except_four() -> None:
    steps = publish_steps()
    assert {
        item["name"] for item in steps if GUARD not in item.get("if", "")
    } == UNGUARDED
    for item in steps:
        if item["name"] in UNGUARDED:
            continue
        assert item["if"] == GUARD or item["if"].startswith(f"{GUARD} && "), item[
            "name"
        ]
    assert "if" not in steps[0] and "if" not in steps[1]


def test_secrets_reach_only_the_signing_steps_and_only_in_secret_mode() -> None:
    allowed = {
        "Require the signing key",
        "Prepare the signing key",
        "Sign and attest the image",
        "Sign and verify the chart",
    }
    for item in publish_steps():
        if "secrets." not in str(item):
            continue
        assert item["name"] in allowed, item["name"]
        assert "secrets." not in item["run"] and "secrets." not in item.get("if", "")
        if item["name"] == "Require the signing key":
            continue
        for key in ("COSIGN_PRIVATE_KEY", "COSIGN_PASSWORD"):
            value = item["env"][key]
            assert value.startswith(
                "${{ steps.resolve.outputs.key_mode == 'secret' && "
            )
            assert value.endswith(f"secrets.{key} || '' }}}}")
    text = WORKFLOW.read_text(encoding="utf-8")
    assert text.count("secrets.COSIGN_PRIVATE_KEY") == 4
    assert "secrets: inherit" not in text and "toJSON(secrets)" not in text


def test_signing_steps_use_the_key_before_the_keyless_flow() -> None:
    for name, keyless_marker in (
        ("Sign and attest the image", 'sigstore sign --yes --recursive "$reference"'),
        ("Sign and verify the chart", 'sigstore sign --yes "$reference"'),
    ):
        script = step(name)["run"]
        first_keyless = script.index(keyless_marker)
        assert script.rindex("--key env://COSIGN_PRIVATE_KEY") < first_keyless
        assert "unset COSIGN_PRIVATE_KEY COSIGN_PASSWORD" in script
        assert script.index("unset COSIGN_PRIVATE_KEY") < first_keyless
        assert "env://COSIGN_PRIVATE_KEY" in script


def test_no_tlog_bypass_error_suppression_or_continue_on_error() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    for forbidden in (
        "--tlog-upload=false",
        "--insecure-ignore-tlog",
        "--insecure-ignore-sct",
        "continue-on-error",
        "--allow-insecure-registry",
        "--dependency-update",
    ):
        assert forbidden not in text, forbidden
    assert not re.search(r"(cosign|helm)[^\n]*\|\| true", text)
    assert not re.search(r"COSIGN_(PRIVATE_KEY|PASSWORD)=[\"']?[^\"'$\s]", text)


def test_keyless_verification_pins_issuer_identity_and_extensions() -> None:
    script = step("Verify the image signatures and attestations")["run"]
    for needle in (
        "--certificate-oidc-issuer https://token.actions.githubusercontent.com",
        "--certificate-identity-regexp '^https://github\\.com/VilnaCRM-Org/"
        "bootstrap-infrastructure/\\.github/workflows/service-publish\\.yml@'",
        '--certificate-github-workflow-repository "$GITHUB_REPOSITORY"',
        '--certificate-github-workflow-ref "$GITHUB_REF"',
        '--certificate-github-workflow-trigger "$GITHUB_EVENT_NAME"',
        '--certificate-github-workflow-sha "$GITHUB_SHA"',
        "--offline=true",
        "wrong_repository=VilnaCRM-Org/not-a-repository",
        '--certificate-github-workflow-repository "$wrong_repository"',
        "decoy.pub",
        "no matching (signatures|attestations)",
        'expected GithubWorkflowRepository to be \\"$escaped\\"',
    ):
        assert needle in script, needle
    assert "length == 2" in script and "$index_hex" in script


def test_install_prepare_and_chart_steps_are_wired_in_order() -> None:
    names = [item["name"] for item in publish_steps()]
    order = [
        "Require the signing key",
        "Install buildx, syft, cosign, trivy and helm",
        "Prepare the signing key",
        "Log in to GHCR",
        "Log helm in to the chart registry",
        "Package the chart",
        "Build and push by digest",
        "Sign and attest the image",
        "Verify the image signatures and attestations",
        "Push the chart",
        "Sign and verify the chart",
        "Write the job summary",
    ]
    positions = [next(i for i, n in enumerate(names) if n.startswith(x)) for x in order]
    assert positions == sorted(positions)
    assert step("Package the chart")["if"].endswith("steps.resolve.outputs.chart != ''")
    login = step("Log helm in to the chart registry")
    assert "steps.resolve.outputs.target == 'ghcr'" in login["if"]
    assert (
        "helm registry login ghcr.io" in login["run"]
        and "--password-stdin" in login["run"]
    )
    assert (
        "--attest type=provenance,mode=max,version=v1" in step("Build and push")["run"]
    )


def test_cleanup_step_always_runs_and_removes_the_key_directory() -> None:
    cleanup = step("Clean up the signing material")
    assert cleanup["if"] == "always()"
    assert 'rm -rf "$RUNNER_TEMP/cosign"' in cleanup["run"]
    assert "helm registry logout ghcr.io" in cleanup["run"]
    assert publish_steps()[-1]["name"] == "Log out of GHCR"


# Resolve step: key modes, chart and self-test mode


@pytest.mark.parametrize(
    ("overrides", "mode"),
    [
        ({}, "secret"),
        ({"EVENT_NAME": "pull_request", "REF": "refs/pull/1/merge"}, "ephemeral"),
        ({"INPUT_TARGET": "local"}, "ephemeral"),
        (
            {
                "EVENT_NAME": "pull_request",
                "REF": "refs/pull/1/merge",
                "INPUT_SIGNING_KEY": "ephemeral",
            },
            "ephemeral",
        ),
        ({"INPUT_SIGNING_KEY": "secret"}, "secret"),
    ],
)
def test_effective_key_mode(
    tmp_path: Path, overrides: dict[str, str], mode: str
) -> None:
    code, out = run_resolve(tmp_path, **overrides)
    assert code == 0 and out["key_mode"] == mode


def test_ephemeral_key_is_rejected_on_the_effective_ghcr_target(tmp_path: Path) -> None:
    code, out = run_resolve(tmp_path, INPUT_SIGNING_KEY="ephemeral")
    assert code == 1 and out == {}


@pytest.mark.parametrize(
    "overrides",
    [
        {"INPUT_SIGNING_KEY": "key"},
        {"INPUT_SIGNING_KEY": ""},
        {"INPUT_EXPECT_KEY_FAILURE": "yes"},
        {"INPUT_EXPECT_KEY_FAILURE": "true"},
        {
            "INPUT_EXPECT_KEY_FAILURE": "true",
            "INPUT_TARGET": "ghcr",
            "INPUT_SIGNING_KEY": "secret",
        },
        {
            "INPUT_EXPECT_KEY_FAILURE": "true",
            "INPUT_TARGET": "local",
            "INPUT_SIGNING_KEY": "auto",
        },
        {
            "INPUT_EXPECT_KEY_FAILURE": "true",
            "INPUT_TARGET": "local",
            "INPUT_SIGNING_KEY": "secret",
            "INPUT_EXPECT_FAILURE": "true",
        },
        {"INPUT_CHART": "../chart"},
        {"INPUT_CHART": "/abs"},
        {"INPUT_CHART": "a b"},
        {"INPUT_CHART": "-chart"},
    ],
)
def test_invalid_signing_and_chart_inputs_fail_before_any_output(
    tmp_path: Path, overrides: dict[str, str]
) -> None:
    code, out = run_resolve(tmp_path, **overrides)
    assert code == 1 and out == {}


def test_self_test_mode_and_chart_are_accepted_on_the_local_secret_path(
    tmp_path: Path,
) -> None:
    code, out = run_resolve(
        tmp_path,
        INPUT_TARGET="local",
        INPUT_SIGNING_KEY="secret",
        INPUT_EXPECT_KEY_FAILURE="true",
        INPUT_CHART="tests/fixtures/service-publish/chart",
    )
    assert code == 0
    assert out["expect_key_failure"] == "true" and out["key_mode"] == "secret"
    assert out["chart"] == "tests/fixtures/service-publish/chart"


def test_keyless_flag_is_true_only_for_the_canonical_repository(
    tmp_path: Path,
) -> None:
    canonical = run_resolve(
        tmp_path,
        INPUT_TARGET="local",
        REPOSITORY="VilnaCRM-Org/bootstrap-infrastructure",
    )
    assert canonical[1]["keyless_ok"] == "true"
    org_fork = run_resolve(
        tmp_path, INPUT_TARGET="local", REPOSITORY="VilnaCRM-Org/renamed-fork"
    )
    assert org_fork[1]["keyless_ok"] == "false"
    assert run_resolve(tmp_path)[1]["keyless_ok"] == "false"
    other = run_resolve(tmp_path, OWNER="someone-else", REPOSITORY="someone-else/x")
    assert other[1]["keyless_ok"] == "false"


# Require the signing key


def require_env(**overrides: str) -> dict[str, str]:
    return {
        "KEY_MODE": "secret",
        "TARGET": "ghcr",
        "EXPECT_KEY_FAILURE": "false",
        "KEYLESS_OK": "true",
        "HAS_PRIVATE_KEY": "true",
        "HAS_PASSWORD": "true",
        "COSIGN_PUBLIC_KEY": PEM,
        "ACTIONS_ID_TOKEN_REQUEST_URL": "https://token.example/request",
        **overrides,
    }


def run_require(tmp_path: Path, **overrides: str) -> tuple[int, dict[str, str], str]:
    env = require_env(**overrides)
    env = {key: value for key, value in env.items() if value != "<unset>"}
    result, out = run_step(tmp_path, "Require the signing key", env)
    return result.returncode, out, result.stdout


def test_ghcr_with_every_requirement_is_present_and_keyless(tmp_path: Path) -> None:
    code, out, _ = run_require(tmp_path)
    assert code == 0
    assert out == {"key": "present", "keyless": "yes", "keyless_reason": ""}


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"HAS_PRIVATE_KEY": "false"}, "secret COSIGN_PRIVATE_KEY"),
        ({"HAS_PASSWORD": "false"}, "secret COSIGN_PASSWORD"),
        ({"COSIGN_PUBLIC_KEY": ""}, "committed public key"),
        ({"COSIGN_PUBLIC_KEY": " \n"}, "committed public key"),
        ({"ACTIONS_ID_TOKEN_REQUEST_URL": "<unset>"}, "OIDC token endpoint"),
    ],
)
def test_ghcr_refuses_to_publish_without_any_one_requirement(
    tmp_path: Path, overrides: dict[str, str], message: str
) -> None:
    code, out, stdout = run_require(tmp_path, **overrides)
    assert code == 1
    assert out["key"] == "missing" and "present" not in out.values()
    assert message in stdout
    assert "refusing to publish without the cosign key" in stdout


def test_ghcr_without_secrets_pin_or_oidc_names_every_missing_item(
    tmp_path: Path,
) -> None:
    code, out, stdout = run_require(
        tmp_path,
        HAS_PRIVATE_KEY="false",
        HAS_PASSWORD="false",
        COSIGN_PUBLIC_KEY="",
        ACTIONS_ID_TOKEN_REQUEST_URL="<unset>",
    )
    assert code == 1 and out["key"] == "missing"
    assert stdout.count("::error::missing ") == 4


def test_ghcr_never_skips_keyless(tmp_path: Path) -> None:
    code, out, _ = run_require(tmp_path, KEYLESS_OK="false")
    assert code == 0 and out["keyless"] == "yes"


def test_local_auto_mode_needs_no_secret_and_warns_without_oidc(tmp_path: Path) -> None:
    code, out, stdout = run_require(
        tmp_path,
        KEY_MODE="ephemeral",
        TARGET="local",
        HAS_PRIVATE_KEY="false",
        HAS_PASSWORD="false",
        COSIGN_PUBLIC_KEY="",
        ACTIONS_ID_TOKEN_REQUEST_URL="<unset>",
    )
    assert code == 0
    assert out == {"key": "present", "keyless": "no", "keyless_reason": "no OIDC token"}
    assert "::warning::keyless signing skipped: no OIDC token" in stdout


def test_local_keyless_runs_only_for_the_canonical_repository(
    tmp_path: Path,
) -> None:
    code, out, stdout = run_require(
        tmp_path, KEY_MODE="ephemeral", TARGET="local", KEYLESS_OK="false"
    )
    assert code == 0 and out["keyless"] == "no"
    assert out["keyless_reason"] == (
        "not the canonical bootstrap-infrastructure repository"
    )
    assert "::warning::" in stdout
    code, out, stdout = run_require(tmp_path, KEY_MODE="ephemeral", TARGET="local")
    assert code == 0 and out["keyless"] == "yes" and "::warning::" not in stdout


def test_self_test_mode_stops_green_when_the_key_is_missing(tmp_path: Path) -> None:
    code, out, _ = run_require(
        tmp_path,
        TARGET="local",
        EXPECT_KEY_FAILURE="true",
        HAS_PRIVATE_KEY="false",
        HAS_PASSWORD="false",
        COSIGN_PUBLIC_KEY="",
    )
    assert code == 0 and out["key"] == "missing"


def test_self_test_mode_fails_when_the_key_is_present(tmp_path: Path) -> None:
    code, out, _ = run_require(tmp_path, TARGET="local", EXPECT_KEY_FAILURE="true")
    assert code == 1 and out["key"] == "present"


# Confine step: chart directory


def make_chart(workspace: Path) -> Path:
    chart = workspace / "charts/app"
    chart.mkdir(parents=True)
    (chart / "Chart.yaml").write_text("name: app\n", encoding="utf-8")
    (workspace / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    return chart


def test_confine_accepts_a_chart_inside_the_workspace(tmp_path: Path) -> None:
    make_chart(tmp_path)
    assert run_confine(tmp_path, ".", chart="charts/app") == 0


def test_confine_accepts_a_chart_at_the_workspace_root(tmp_path: Path) -> None:
    (tmp_path / "Chart.yaml").write_text("name: app\n", encoding="utf-8")
    (tmp_path / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    assert run_confine(tmp_path, ".", chart=".") == 0


def test_confine_rejects_a_workspace_root_chart_without_chart_yaml(
    tmp_path: Path,
) -> None:
    (tmp_path / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    assert run_confine(tmp_path, ".", chart=".") == 1


def test_confine_rejects_a_chart_without_chart_yaml(tmp_path: Path) -> None:
    (make_chart(tmp_path) / "Chart.yaml").unlink()
    assert run_confine(tmp_path, ".", chart="charts/app") == 1


def test_confine_rejects_a_chart_that_escapes_through_a_symlink(tmp_path: Path) -> None:
    workspace, outside = tmp_path / "ws", tmp_path / "outside"
    workspace.mkdir()
    (outside).mkdir()
    (outside / "Chart.yaml").write_text("name: app\n", encoding="utf-8")
    (workspace / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    (workspace / "link").symlink_to(outside)
    assert run_confine(workspace, ".", chart="link") == 1


def test_confine_rejects_symlinks_inside_the_chart(tmp_path: Path) -> None:
    chart = make_chart(tmp_path)
    (chart / "leak").symlink_to("/etc/hostname")
    assert run_confine(tmp_path, ".", chart="charts/app") == 1


def test_confine_rejects_a_missing_chart_directory(tmp_path: Path) -> None:
    make_chart(tmp_path)
    assert run_confine(tmp_path, ".", chart="charts/none") != 0


# Prepare the signing key (stub cosign)

COSIGN_STUB = r"""
log="${STUB_LOG:-/dev/null}"
cmd="$1"
shift
case "$cmd" in
  public-key)
    echo "public-key $*" >> "$log"
    [[ -z "${STUB_PUBLIC_KEY_FAILS:-}" ]] || { echo "wrong password" >&2; exit 1; }
    printf '%s\n' "$STUB_DERIVED_KEY"
    ;;
  generate-key-pair)
    prefix=""
    while [[ $# -gt 0 ]]; do
      [[ "$1" != --output-key-prefix ]] || prefix="$2"
      shift
    done
    echo "generate-key-pair $prefix password=${COSIGN_PASSWORD:+set}" >> "$log"
    echo "stub private $prefix" > "$prefix.key"
    echo "stub public $prefix" > "$prefix.pub"
    ;;
  verify)
    args="$*"
    if [[ "$args" == *decoy.pub* ]]; then
      case "${STUB_DECOY:-reject}" in
        reject) echo "Error: no matching signatures" >&2; exit 1 ;;
        accept) exit 0 ;;
        *) echo "Error: dial tcp: connection refused" >&2; exit 1 ;;
      esac
    fi
    if [[ "$args" == *not-a-repository* ]]; then
      case "${STUB_WRONG_REPO:-reject}" in
        reject)
          msg="failed to verify certificate identity: no matching CertificateIdentity"
          msg="$msg found, last error: expected GithubWorkflowRepository to be"
          echo "$msg \"VilnaCRM-Org/not-a-repository\", got \"VilnaCRM-Org/x\"" >&2
          exit 1
          ;;
        accept) exit 0 ;;
        other)
          echo "Error: no matching signatures: other identity" >&2
          exit 1
          ;;
        *) echo "Error: dial tcp: connection refused" >&2; exit 1 ;;
      esac
    fi
    echo "verify $args" >> "$log"
    ;;
  verify-attestation)
    args="$*"
    type=""
    while [[ $# -gt 0 ]]; do
      [[ "$1" != --type ]] || type="$2"
      shift
    done
    echo "verify-attestation $args" >> "$log"
    cat "$STUB_DIR/att-$type.json"
    ;;
  *)
    echo "$cmd $* key=${COSIGN_PRIVATE_KEY:+set}" >> "$log"
    count="$(grep -Ec '^(sign|attest) ' "$log" || true)"
    if [[ -n "${STUB_DIR:-}" && -f "$STUB_DIR/fail-$count" ]]; then
      cat "$STUB_DIR/fail-$count" >&2
      exit 1
    fi
    ;;
esac
"""


def prepare_env(tmp_path: Path, mode: str, **extra: str) -> dict[str, str]:
    write_stub(tmp_path / "bin", "cosign", COSIGN_STUB)
    return {
        "KEY_MODE": mode,
        "COSIGN_PUBLIC_KEY": PEM,
        "COSIGN_PRIVATE_KEY": "private" if mode == "secret" else "",
        "COSIGN_PASSWORD": "secret-password" if mode == "secret" else "",
        "STUB_DERIVED_KEY": PEM.rstrip("\n"),
        "STUB_LOG": str(tmp_path / "calls.log"),
        **extra,
    }


def test_secret_key_matching_the_pin_is_accepted_and_the_pin_is_written(
    tmp_path: Path,
) -> None:
    result, _ = run_step(
        tmp_path, "Prepare the signing key", prepare_env(tmp_path, "secret")
    )
    assert result.returncode == 0, result.stdout + result.stderr
    key_dir = tmp_path / "runner/cosign"
    assert (key_dir / "cosign.pub").read_text(encoding="utf-8") == PEM
    assert (key_dir / "decoy.pub").is_file() and (key_dir / "decoy.key").is_file()
    assert not (key_dir / "cosign.key").exists() and not (key_dir / "password").exists()
    assert (
        "public-key --key env://COSIGN_PRIVATE_KEY"
        in (tmp_path / "calls.log").read_text()
    )


def test_secret_key_that_differs_from_the_pin_fails(tmp_path: Path) -> None:
    env = prepare_env(tmp_path, "secret", STUB_DERIVED_KEY=PEM.replace("AAAA", "CCCC"))
    result, _ = run_step(tmp_path, "Prepare the signing key", env)
    assert result.returncode == 1
    assert "does not match the published public key" in result.stdout
    assert not (tmp_path / "runner/cosign/decoy.key").exists()


def test_secret_key_that_cannot_be_read_fails(tmp_path: Path) -> None:
    env = prepare_env(tmp_path, "secret", STUB_PUBLIC_KEY_FAILS="1")
    result, _ = run_step(tmp_path, "Prepare the signing key", env)
    assert result.returncode == 1 and "wrong password" in result.stderr


def test_secret_key_with_an_empty_pin_never_matches(tmp_path: Path) -> None:
    env = prepare_env(tmp_path, "secret", COSIGN_PUBLIC_KEY="")
    result, _ = run_step(tmp_path, "Prepare the signing key", env)
    assert result.returncode == 1


def test_ephemeral_mode_generates_a_masked_key_pair_and_a_decoy(tmp_path: Path) -> None:
    result, _ = run_step(
        tmp_path, "Prepare the signing key", prepare_env(tmp_path, "ephemeral")
    )
    assert result.returncode == 0, result.stdout + result.stderr
    key_dir = tmp_path / "runner/cosign"
    for name in ("cosign.key", "cosign.pub", "decoy.key", "decoy.pub", "password"):
        assert (key_dir / name).is_file(), name
    assert (key_dir / "password").read_text(encoding="utf-8")
    assert result.stdout.count("::add-mask::") == 2
    calls = (tmp_path / "calls.log").read_text(encoding="utf-8")
    assert calls.count("generate-key-pair") == 2 and calls.count("password=set") == 2
    assert "public-key" not in calls
    assert oct((key_dir / "password").stat().st_mode & 0o777) == "0o600"


# Package the chart (stub helm)

HELM_STUB = r"""
log="${STUB_LOG:-/dev/null}"
echo "helm $*" >> "$log"
case "$1" in
  package)
    destination=""
    while [[ $# -gt 0 ]]; do
      [[ "$1" != --destination ]] || destination="$2"
      shift
    done
    mkdir -p "$destination"
    strip() { head -1 | sed 's/ *#.*//' | tr -d '"'; }
    name="$(sed -n 's/^name: //p' <<< "$STUB_CHART_YAML" | strip)"
    version="$(sed -n 's/^version: //p' <<< "$STUB_CHART_YAML" | strip)"
    [[ -n "${STUB_NO_PACKAGE:-}" ]] || : > "$destination/$name-$version.tgz"
    ;;
  show)
    echo "helm show must not be used to read Chart.yaml" >&2
    exit 1
    ;;
  push)
    printf '%s\n' "$STUB_PUSH_OUTPUT" >&2
    ;;
  registry)
    ;;
  pull)
    [[ -z "${STUB_PULL_FAILS:-}" ]] || { echo "Error: not found" >&2; exit 1; }
    printf 'library' > "${@: -1}/vilna-service-0.4.0.tgz"
    printf 'Pulled: x\nDigest: %s\n' "$STUB_LIBRARY_DIGEST" >&2
    ;;
esac
"""
CHART_YAML = (
    "apiVersion: v2\nname: bootstrap-infrastructure\nversion: 0.1.0\ntype: application"
)


def package_env(
    tmp_path: Path, chart_yaml: str = CHART_YAML, **extra: str
) -> dict[str, str]:
    write_stub(tmp_path / "bin", "helm", HELM_STUB)
    chart_dir = tmp_path / "tests/fixtures/service-publish/chart"
    chart_dir.mkdir(parents=True, exist_ok=True)
    (chart_dir / "Chart.yaml").write_text(chart_yaml + "\n", encoding="utf-8")
    return {
        "CHART": "tests/fixtures/service-publish/chart",
        "IMAGE": IMAGE,
        "STUB_CHART_YAML": chart_yaml,
        "STUB_LOG": str(tmp_path / "calls.log"),
        "LIBRARY_CHART": load(WORKFLOW)["env"]["LIBRARY_CHART"],
        **extra,
    }


def test_chart_is_packaged_with_name_and_version_outputs(tmp_path: Path) -> None:
    result, out = run_step(tmp_path, "Package the chart", package_env(tmp_path))
    assert result.returncode == 0, result.stdout + result.stderr
    assert (
        out["chart_name"] == "bootstrap-infrastructure"
        and out["chart_version"] == "0.1.0"
    )
    assert out["chart_tgz"] == str(
        tmp_path / "runner/chart/bootstrap-infrastructure-0.1.0.tgz"
    )
    calls = (tmp_path / "calls.log").read_text(encoding="utf-8")
    copy = tmp_path / "runner/chart-source"
    assert f"helm package {copy} --destination" in calls and "helm pull" not in calls
    assert (copy / "Chart.yaml").is_file() and not (copy / "charts").exists()
    assert "dependency" not in calls


@pytest.mark.parametrize(
    "chart_yaml",
    [
        CHART_YAML.replace("name: bootstrap-infrastructure", "name: other-service"),
        CHART_YAML.replace(
            "name: bootstrap-infrastructure", "name: Bootstrap-Infrastructure"
        ),
        CHART_YAML + "\nname: bootstrap-infrastructure",
        CHART_YAML + "\nversion: 0.2.0",
        CHART_YAML.replace("name: bootstrap-infrastructure\n", ""),
        CHART_YAML.replace("version: 0.1.0", "version: 1.2"),
        CHART_YAML.replace("version: 0.1.0", "version: [1]"),
        "- not a mapping",
        CHART_YAML.replace("version: 0.1.0", "version: latest"),
        CHART_YAML.replace("version: 0.1.0\n", ""),
    ],
)
def test_chart_name_and_version_are_validated(tmp_path: Path, chart_yaml: str) -> None:
    result, out = run_step(
        tmp_path, "Package the chart", package_env(tmp_path, chart_yaml)
    )
    assert result.returncode == 1 and out == {}


@pytest.mark.parametrize(
    "chart_yaml",
    [
        CHART_YAML.replace("version: 0.1.0", 'version: "0.1.0"'),
        CHART_YAML.replace(
            "name: bootstrap-infrastructure", 'name: "bootstrap-infrastructure"'
        ),
        CHART_YAML.replace("version: 0.1.0", "version: 0.1.0 # release"),
        CHART_YAML.replace(
            "name: bootstrap-infrastructure", "name: bootstrap-infrastructure # n"
        ),
    ],
)
def test_quoted_values_and_trailing_comments_are_accepted(
    tmp_path: Path, chart_yaml: str
) -> None:
    result, out = run_step(
        tmp_path, "Package the chart", package_env(tmp_path, chart_yaml)
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert out["chart_name"] == "bootstrap-infrastructure"
    assert out["chart_version"] == "0.1.0"


def test_chart_metadata_is_read_from_the_source_file_not_from_helm_show() -> None:
    script = step("Package the chart")["run"]
    assert "helm show" not in script
    assert 'cp -- "$CHART/Chart.yaml"' in script


def test_chart_step_fails_with_a_clear_error_when_pyyaml_is_missing(
    tmp_path: Path,
) -> None:
    env = package_env(tmp_path)
    write_stub(tmp_path / "bin", "python3", "exit 1\n")
    result, out = run_step(tmp_path, "Package the chart", env)
    assert result.returncode == 1 and out == {}
    assert "PyYAML is required to read Chart.yaml" in result.stdout
    assert not (tmp_path / "calls.log").exists()


LIBRARY_DIGEST = "sha256:" + "e" * 64
LIBRARY = {
    "name": "vilna-service",
    "version": "0.4.0",
    "repository": "oci://ghcr.io/vilnacrm-org/charts",
}


def run_with_library(
    tmp_path: Path,
    *,
    declared: Any = None,
    locked: Any = None,
    digest: str | None = LIBRARY_DIGEST,
    **extra: str,
) -> subprocess.CompletedProcess[str]:
    declared = [LIBRARY] if declared is None else declared
    chart_yaml = f"{CHART_YAML}\n{yaml.safe_dump({'dependencies': declared})}"
    env = package_env(tmp_path, chart_yaml)
    write_stub(tmp_path / "bin", "cosign", COSIGN_STUB)
    chart = tmp_path / env["CHART"]
    lock = {"dependencies": declared if locked is None else locked}
    (chart / "Chart.lock").write_text(yaml.safe_dump(lock), encoding="utf-8")
    if digest is not None:
        (chart / "vilna-service.digest").write_text(f"{digest}\n", encoding="utf-8")
    workflow_env = load(WORKFLOW)["env"]
    env |= {
        "COSIGN_PUBLIC_KEY": PEM,
        "LIBRARY_CHART": workflow_env["LIBRARY_CHART"],
        "LIBRARY_SIGNER": workflow_env["LIBRARY_SIGNER"],
        "STUB_LIBRARY_DIGEST": LIBRARY_DIGEST,
        **extra,
    }
    return run_step(tmp_path, "Package the chart", env)[0]


def test_the_library_is_verified_and_packaged_into_the_chart(tmp_path: Path) -> None:
    result = run_with_library(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    runner = tmp_path / "runner"
    library = "ghcr.io/vilnacrm-org/charts/vilna-service"
    calls = (tmp_path / "calls.log").read_text(encoding="utf-8").splitlines()
    pulled, by_key, keyless, packaged = calls
    assert pulled.startswith(f"helm pull oci://{library} --version 0.4.0 ")
    assert by_key == (f"verify --key {runner}/library.pub {library}@{LIBRARY_DIGEST}")
    assert keyless == (
        "verify --certificate-oidc-issuer https://token.actions.githubusercontent.com "
        "--certificate-identity https://github.com/VilnaCRM-Org/bootstrap-infrastructure"
        "/.github/workflows/library-chart-publish.yml@refs/heads/main "
        f"--certificate-github-workflow-trigger push {library}@{LIBRARY_DIGEST}"
    )
    assert packaged.startswith(f"helm package {runner}/chart-source ")
    charts = runner / "chart-source/charts"
    assert [item.name for item in charts.iterdir()] == ["vilna-service-0.4.0.tgz"]
    # The workspace, which is the build context of the image, stays as it was.
    assert not (tmp_path / "tests/fixtures/service-publish/chart/charts").exists()


@pytest.mark.parametrize(
    "declared",
    [
        [{**LIBRARY, "name": "other"}],
        [{**LIBRARY, "repository": "oci://ghcr.io/someone/charts"}],
        [{**LIBRARY, "repository": "file://../lib"}],
        [{**LIBRARY, "version": "^0.4.0"}],
        [{**LIBRARY, "version": "0.4"}],
        [{**LIBRARY, "version": "0.4.0 || 9.9.9"}],
        [{**LIBRARY, "alias": "evil"}],
        [{**LIBRARY, "condition": "x.enabled"}],
        [LIBRARY, {**LIBRARY, "name": "other"}],
        ["vilna-service"],
        {"vilna-service": "0.4.0"},
    ],
)
def test_only_the_exact_library_dependency_is_accepted(
    tmp_path: Path, declared: Any
) -> None:
    result = run_with_library(tmp_path, declared=declared)
    assert result.returncode == 1
    assert "the only allowed dependency is vilna-service" in result.stderr
    assert not (tmp_path / "calls.log").exists()


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"locked": [{**LIBRARY, "version": "0.3.0"}]}, "Chart.lock does not match"),
        ({"locked": []}, "Chart.lock does not match"),
        ({"digest": None}, "vilna-service.digest must hold"),
        ({"digest": "unpublished"}, "vilna-service.digest must hold"),
        ({"digest": LIBRARY_DIGEST[:-1]}, "vilna-service.digest must hold"),
        ({"COSIGN_PUBLIC_KEY": " \n"}, "without the committed public key"),
        ({"STUB_LIBRARY_DIGEST": "sha256:" + "0" * 64}, "another digest"),
        ({"STUB_PULL_FAILS": "1"}, "not found"),
    ],
)
def test_an_unproven_library_stops_the_publish(
    tmp_path: Path, options: dict[str, Any], message: str
) -> None:
    result = run_with_library(tmp_path, **options)
    assert result.returncode == 1 and message in result.stdout + result.stderr
    calls = tmp_path / "calls.log"
    assert not calls.exists() or "helm package" not in calls.read_text()


def test_a_library_that_does_not_verify_stops_the_publish(tmp_path: Path) -> None:
    for needle in ("--key", "--certificate-identity"):
        case = tmp_path / needle.strip("-")
        case.mkdir()
        env_path = f"{case / 'first'}:{case / 'bin'}:{os.environ['PATH']}"
        stub = f'[[ "$*" != *"{needle}"* ]] || exit 1\n'
        write_stub(case / "first", "cosign", stub)
        result = run_with_library(case, PATH=env_path)
        assert result.returncode == 1
        assert "helm package" not in (case / "calls.log").read_text()


def test_a_committed_charts_directory_or_a_missing_lock_is_refused(
    tmp_path: Path,
) -> None:
    env = package_env(tmp_path)
    env["LIBRARY_CHART"] = load(WORKFLOW)["env"]["LIBRARY_CHART"]
    chart = tmp_path / env["CHART"]
    (chart / "charts").mkdir()
    result, _ = run_step(tmp_path, "Package the chart", env)
    assert result.returncode == 1 and "charts directory" in result.stderr
    other = tmp_path / "other"
    other.mkdir()
    result = run_with_library(other)
    assert result.returncode == 0
    (other / env["CHART"] / "Chart.lock").unlink()
    shutil.rmtree(other / "runner")
    env = package_env(
        other, f"{CHART_YAML}\n{yaml.safe_dump({'dependencies': [LIBRARY]})}"
    )
    env["LIBRARY_CHART"] = load(WORKFLOW)["env"]["LIBRARY_CHART"]
    result, _ = run_step(other, "Package the chart", env)
    assert result.returncode == 1 and "Chart.lock is missing" in result.stderr


def test_missing_package_file_fails(tmp_path: Path) -> None:
    result, _ = run_step(
        tmp_path, "Package the chart", package_env(tmp_path, STUB_NO_PACKAGE="1")
    )
    assert result.returncode == 1 and "did not write" in result.stdout


# Push the chart (stub helm)

CHART_DIGEST = "sha256:" + "c" * 64


def push_env(tmp_path: Path, target: str, output: str, **extra: str) -> dict[str, str]:
    write_stub(tmp_path / "bin", "helm", HELM_STUB)
    return {
        "REGISTRY": "localhost:5000/vilnacrm-org"
        if target == "local"
        else "ghcr.io/vilnacrm-org",
        "TARGET": target,
        "CHART_TGZ": str(tmp_path / "chart.tgz"),
        "CHART_NAME": "bootstrap-infrastructure",
        "STUB_PUSH_OUTPUT": output,
        "STUB_LOG": str(tmp_path / "calls.log"),
        **extra,
    }


@pytest.mark.parametrize(("target", "plain_http"), [("local", True), ("ghcr", False)])
def test_chart_push_reads_the_digest_from_stderr_and_uses_http_only_locally(
    tmp_path: Path, target: str, plain_http: bool
) -> None:
    output = f"Pushed: x:0.1.0\nDigest: {CHART_DIGEST}"
    result, out = run_step(
        tmp_path, "Push the chart", push_env(tmp_path, target, output)
    )
    assert result.returncode == 0, result.stdout + result.stderr
    calls = (tmp_path / "calls.log").read_text(encoding="utf-8")
    assert ("--plain-http" in calls) is plain_http
    registry = (
        "localhost:5000/vilnacrm-org" if target == "local" else "ghcr.io/vilnacrm-org"
    )
    assert f"oci://{registry}/charts" in calls
    assert out == {
        "chart": f"{registry}/charts/bootstrap-infrastructure",
        "chart_digest": CHART_DIGEST,
    }


@pytest.mark.parametrize(
    "output",
    [
        "Pushed: x:0.1.0",
        f"Digest: {CHART_DIGEST}\nDigest: {CHART_DIGEST}",
        "Digest: sha256:short",
        f"  Digest: {CHART_DIGEST}",
    ],
)
def test_chart_push_without_exactly_one_digest_line_fails(
    tmp_path: Path, output: str
) -> None:
    result, out = run_step(
        tmp_path, "Push the chart", push_env(tmp_path, "local", output)
    )
    assert result.returncode == 1 and out == {}


# Push the chart when the registry cannot find the manifest to tag (stub helm)

OTHER_DIGEST = "sha256:" + "d" * 64
TAG_LAG = f'Error: failed to perform "Tag" on destination: {CHART_DIGEST}: not found'
LAG_HELM_STUB = r"""
echo "helm $*" >> "$STUB_LOG"
state="$STUB_LOG.state"
case "$1" in
  push)
    count=$(( $(cat "$state" 2>/dev/null || echo 0) + 1 ))
    echo "$count" > "$state"
    if (( count <= STUB_PUSH_FAILS )); then
      printf 'Pushed: x\n%s\n' "$STUB_PUSH_ERROR" >&2
      exit 1
    fi
    printf 'Pushed: x:0.1.0\nDigest: %s\n' "$STUB_PUSH_DIGEST" >&2
    ;;
  pull)
    case "$STUB_TAG" in
      absent) echo "Error: x:0.1.0: not found" >&2; exit 1 ;;
      broken) echo "Error: denied" >&2; exit 1 ;;
      *) printf 'Pulled: x\nDigest: %s\n' "$STUB_TAG_DIGEST" >&2 ;;
    esac
    ;;
esac
"""


def lag_env(tmp_path: Path, fails: int, **extra: str) -> dict[str, str]:
    values = {
        "CHART_TGZ": str(tmp_path / "bootstrap-infrastructure-0.1.0.tgz"),
        "STUB_PUSH_FAILS": str(fails),
        "STUB_PUSH_ERROR": TAG_LAG,
        "STUB_PUSH_DIGEST": CHART_DIGEST,
        "STUB_TAG": "absent",
        "STUB_TAG_DIGEST": CHART_DIGEST,
        **extra,
    }
    env = push_env(tmp_path, "ghcr", "", **values)
    write_stub(tmp_path / "bin", "helm", LAG_HELM_STUB)
    write_stub(tmp_path / "bin", "sleep", 'echo "sleep $*" >> "$STUB_LOG"\n')
    return env


def lag_calls(tmp_path: Path) -> list[str]:
    return (tmp_path / "calls.log").read_text(encoding="utf-8").splitlines()


def test_a_lagging_tag_is_repeated_with_growing_pauses_and_one_digest(
    tmp_path: Path,
) -> None:
    env = lag_env(tmp_path, 3)
    result, out = run_step(tmp_path, "Push the chart", env)
    assert result.returncode == 0, result.stdout + result.stderr
    calls = lag_calls(tmp_path)
    assert [c for c in calls if c.startswith("sleep")] == [
        "sleep 5",
        "sleep 15",
        "sleep 45",
    ]
    assert len([c for c in calls if c.startswith("helm push")]) == 4
    assert len([c for c in calls if c.startswith("helm pull")]) == 3
    assert all("--version 0.1.0" in c for c in calls if c.startswith("helm pull"))
    assert out == {
        "chart": "ghcr.io/vilnacrm-org/charts/bootstrap-infrastructure",
        "chart_digest": CHART_DIGEST,
    }


def test_a_tag_error_that_stays_fails_after_four_attempts(tmp_path: Path) -> None:
    result, out = run_step(tmp_path, "Push the chart", lag_env(tmp_path, 9))
    assert result.returncode == 1 and out == {}
    assert "after 4 attempts" in result.stdout
    calls = lag_calls(tmp_path)
    assert len([c for c in calls if c.startswith("helm push")]) == 4
    assert len([c for c in calls if c.startswith("sleep")]) == 3


def test_a_tag_that_landed_with_the_same_manifest_ends_the_repetition(
    tmp_path: Path,
) -> None:
    env = lag_env(tmp_path, 9, STUB_TAG="same")
    result, out = run_step(tmp_path, "Push the chart", env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert out["chart_digest"] == CHART_DIGEST
    assert len([c for c in lag_calls(tmp_path) if c.startswith("helm push")]) == 1


def test_a_service_tag_on_an_older_digest_is_normal_and_the_push_is_repeated(
    tmp_path: Path,
) -> None:
    env = lag_env(tmp_path, 1, STUB_TAG="other", STUB_TAG_DIGEST=OTHER_DIGEST)
    result, out = run_step(tmp_path, "Push the chart", env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert out["chart_digest"] == CHART_DIGEST
    assert len([c for c in lag_calls(tmp_path) if c.startswith("helm push")]) == 2


def test_a_service_tag_on_an_older_digest_does_not_hide_a_persistent_error(
    tmp_path: Path,
) -> None:
    env = lag_env(tmp_path, 9, STUB_TAG="other", STUB_TAG_DIGEST=OTHER_DIGEST)
    result, out = run_step(tmp_path, "Push the chart", env)
    assert result.returncode == 1 and out == {}
    assert "after 4 attempts" in result.stdout


def test_a_tag_check_that_cannot_answer_stops_the_repetition(tmp_path: Path) -> None:
    result, out = run_step(
        tmp_path, "Push the chart", lag_env(tmp_path, 9, STUB_TAG="broken")
    )
    assert result.returncode == 1 and out == {}
    assert "could not tell whether chart version 0.1.0 exists" in result.stdout
    assert len([c for c in lag_calls(tmp_path) if c.startswith("helm push")]) == 1


@pytest.mark.parametrize(
    "error",
    [
        "Error: unauthorized",
        'Error: failed to perform "Tag" on destination: sha256:short: not found',
        f'Error: failed to perform "Push" on destination: {CHART_DIGEST}: not found',
        f'Error: failed to perform "Tag" on destination: {CHART_DIGEST}: denied',
    ],
)
def test_every_other_push_error_stops_at_once(tmp_path: Path, error: str) -> None:
    env = lag_env(tmp_path, 9, STUB_PUSH_ERROR=error)
    result, out = run_step(tmp_path, "Push the chart", env)
    assert result.returncode == 1 and out == {}
    calls = lag_calls(tmp_path)
    assert len([c for c in calls if c.startswith("helm push")]) == 1
    assert not [c for c in calls if c.startswith(("sleep", "helm pull"))]


def test_a_repeat_that_reports_another_manifest_is_refused(tmp_path: Path) -> None:
    env = lag_env(tmp_path, 1, STUB_PUSH_DIGEST=OTHER_DIGEST)
    result, out = run_step(tmp_path, "Push the chart", env)
    assert result.returncode == 1 and out == {}


# Tag the image and the chart with the source commit


class TagRegistry(http.server.BaseHTTPRequestHandler):
    """A registry that stores manifests by digest and by tag."""

    manifests: dict[str, bytes] = {}
    types: dict[str, str] = {}
    corrupt = False

    def do_GET(self) -> None:  # noqa: N802
        body = self.manifests.get(self.path)
        self.send_response(404 if body is None else 200)
        self.end_headers()
        self.wfile.write(b"" if body is None else body)

    def do_PUT(self) -> None:  # noqa: N802
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.manifests[self.path] = body + (b" " if self.corrupt else b"")
        self.types[self.path] = self.headers["Content-Type"]
        self.send_response(201)
        self.end_headers()

    def log_message(self, *_args: Any) -> None:
        return


@pytest.fixture
def tag_registry() -> Iterator[tuple[str, type[TagRegistry]]]:
    handler = type("Handler", (TagRegistry,), {"manifests": {}, "types": {}})
    server = http.server.HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"127.0.0.1:{server.server_port}", handler
    server.shutdown()
    server.server_close()


INDEX_BYTES = b'{"schemaVersion": 2, "manifests": []}\n'
CHART_BYTES = b'{"schemaVersion": 2, "config": {}, "layers": []}'
TAG_STEP = "Tag the image and the chart with the source commit"


def tag_env(host: str, **extra: str) -> dict[str, str]:
    return {
        "IMAGE": f"{host}/vilnacrm-org/website",
        "DIGEST": f"sha256:{hashlib.sha256(INDEX_BYTES).hexdigest()}",
        "CHART": f"{host}/vilnacrm-org/charts/website",
        "CHART_DIGEST": f"sha256:{hashlib.sha256(CHART_BYTES).hexdigest()}",
        "TARGET": "local",
        "REGISTRY_TOKEN": "",
        "GITHUB_ACTOR": "someone",
        "GITHUB_SHA": SHA,
        **extra,
    }


def seed_tags(handler: type[TagRegistry], env: dict[str, str]) -> None:
    for name, digest, body in (
        ("website", env["DIGEST"], INDEX_BYTES),
        ("charts/website", env["CHART_DIGEST"], CHART_BYTES),
    ):
        handler.manifests[f"/v2/vilnacrm-org/{name}/manifests/{digest}"] = body


def test_tags_point_at_the_exact_published_bytes(
    tmp_path: Path, tag_registry: tuple[str, type[TagRegistry]]
) -> None:
    host, handler = tag_registry
    env = tag_env(host)
    seed_tags(handler, env)
    result, _ = run_step(tmp_path, TAG_STEP, env)
    assert result.returncode == 0, result.stderr
    image = f"/v2/vilnacrm-org/website/manifests/source-{SHA}"
    chart = f"/v2/vilnacrm-org/charts/website/manifests/source-{SHA}"
    assert handler.manifests[image] == INDEX_BYTES
    assert handler.manifests[chart] == CHART_BYTES
    assert handler.types == {
        image: "application/vnd.oci.image.index.v1+json",
        chart: "application/vnd.oci.image.manifest.v1+json",
    }


@pytest.mark.parametrize("code", [404, 429, 500, 502, 503, 504])
@pytest.mark.parametrize("late", ["read back", "write"])
def test_tagging_repeats_a_call_that_the_registry_cannot_answer_yet(
    tmp_path: Path, tag_registry: tuple[str, type[TagRegistry]], code: int, late: str
) -> None:
    host, handler = tag_registry
    env = tag_env(host)
    seed_tags(handler, env)
    method = "do_GET" if late == "read back" else "do_PUT"
    normal, refused = getattr(handler, method), []

    def lagging(self: TagRegistry) -> None:
        if "/charts/" in self.path and "source-" in self.path and len(refused) < 3:
            self.rfile.read(int(self.headers["Content-Length"] or 0))
            refused.append(self.path)
            self.send_response(code)
            self.end_headers()
            return
        normal(self)

    setattr(handler, method, lagging)
    result, _ = run_step(tmp_path, TAG_STEP, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(refused) == 3
    assert result.stdout.count(f"answered HTTP {code}; again in") == 3
    chart = f"/v2/vilnacrm-org/charts/website/manifests/source-{SHA}"
    assert handler.manifests[chart] == CHART_BYTES


def test_tagging_waits_longer_for_ghcr_and_gives_up_after_four_attempts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[str] = []
    pauses: list[int] = []

    class Missing(Registry):
        def open(self, request: Any, timeout: float) -> io.BytesIO:
            if "/token?" in request.full_url:
                return super().open(request, timeout)
            calls.append(request.full_url)
            raise urllib.error.HTTPError(request.full_url, 404, "", Message(), None)

    monkeypatch.setenv("RETRY_UNTIL", FAR)
    for name, value in tag_env("ghcr.io", TARGET="ghcr", REGISTRY_TOKEN="x").items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(urllib.request, "build_opener", lambda *_args: Missing())
    monkeypatch.setattr(time, "sleep", pauses.append)
    script = step(TAG_STEP)["run"].split("<<'PY'\n")[1].split("\nPY")[0]
    with pytest.raises(SystemExit) as stopped:
        exec(compile(script, TAG_STEP, "exec"), {"__name__": "tag"})  # nosec B102
    assert stopped.value.code == 1
    assert len(calls) == 4 and pauses == [5, 15, 45]
    assert "::error::GET https://ghcr.io/v2/" in capsys.readouterr().out


def tag_failure(tmp_path: Path, env: dict[str, str]) -> str:
    """Run the tag step, which must fail by itself, and return its error line."""
    result, _ = run_step(tmp_path, TAG_STEP, env)
    assert result.returncode == 1, result.stderr
    assert result.stderr == ""
    errors = [line for line in result.stdout.splitlines() if "::error::" in line]
    assert len(errors) == 1
    return errors[0].removeprefix("::error::")


def test_tagging_fails_when_the_digest_does_not_exist(
    tmp_path: Path, tag_registry: tuple[str, type[TagRegistry]]
) -> None:
    host, handler = tag_registry
    env = tag_env(host)
    url = f"http://{env['IMAGE'].replace('/', '/v2/', 1)}/manifests/{env['DIGEST']}"
    assert tag_failure(tmp_path, env) == f"GET {url} answered HTTP 404"
    assert handler.manifests == {}


def test_tagging_fails_when_the_registry_returns_other_bytes(
    tmp_path: Path, tag_registry: tuple[str, type[TagRegistry]]
) -> None:
    host, handler = tag_registry
    wrong = "sha256:" + "0" * 64
    env = tag_env(host, DIGEST=wrong)
    seed_tags(handler, env)
    message = f"does not have the digest {wrong}"
    assert tag_failure(tmp_path, env) == f"vilnacrm-org/website:{wrong} {message}"
    assert not any("source-" in path for path in handler.manifests)
    env = tag_env(host)
    seed_tags(handler, env)
    handler.corrupt = True
    message = f"does not have the digest {env['DIGEST']}"
    assert tag_failure(tmp_path, env).endswith(f"website:source-{SHA} {message}")


def test_tagging_fails_when_the_registry_is_unreachable(tmp_path: Path) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        env = tag_env(f"127.0.0.1:{probe.getsockname()[1]}")
        assert tag_failure(tmp_path, env).endswith("failed: URLError")


class Registry:
    """A stand-in for ghcr.io behind the opener of the tag step."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    def open(self, request: Any, timeout: float) -> io.BytesIO:
        assert timeout == 60
        url, header = request.full_url, request.get_header("Authorization")
        self.calls.append((request.get_method(), url, header))
        if "/token?" in url:
            return io.BytesIO(b'{"token": "bearer-SENTINEL"}')
        return io.BytesIO(CHART_BYTES if "/charts/" in url else INDEX_BYTES)


def test_ghcr_gets_a_scoped_token_for_each_package(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    registry = Registry()
    env = tag_env("ghcr.io", TARGET="ghcr", REGISTRY_TOKEN="registry-SENTINEL")
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(urllib.request, "build_opener", lambda *_args: registry)
    script = step(TAG_STEP)["run"].split("<<'PY'\n")[1].split("\nPY")[0]
    exec(compile(script, TAG_STEP, "exec"), {"__name__": "tag"})  # nosec B102
    basic = base64.b64encode(b"someone:registry-SENTINEL").decode()
    scope = "https://ghcr.io/token?service=ghcr.io&scope=repository:vilnacrm-org"
    for package in ("website", "charts/website"):
        base = f"https://ghcr.io/v2/vilnacrm-org/{package}/manifests"
        token = ("GET", f"{scope}/{package}:pull,push", f"Basic {basic}")
        assert registry.calls.count(token) == 1
        tagged = f"{base}/source-{SHA}"
        assert ("PUT", tagged, "Bearer bearer-SENTINEL") in registry.calls
    assert all(url.startswith("https://ghcr.io/") for _m, url, _h in registry.calls)
    out = capsys.readouterr()
    assert "SENTINEL" not in out.out + out.err


def test_the_tag_step_sends_the_token_to_no_redirect(
    tmp_path: Path, tag_registry: tuple[str, type[TagRegistry]]
) -> None:
    host, handler = tag_registry

    def redirect(self: TagRegistry) -> None:
        self.send_response(302)
        self.send_header("Location", f"http://{host}/elsewhere")
        self.end_headers()

    handler.do_GET = redirect  # type: ignore[method-assign]
    assert tag_failure(tmp_path, tag_env(host)).endswith("answered HTTP 302")


def test_tagging_is_the_last_registry_write_and_needs_a_chart() -> None:
    names = [item.get("name", "") for item in publish_steps()]
    tagging = step(TAG_STEP)
    assert names.index("Sign and verify the chart") < names.index(tagging["name"])
    assert names.index(tagging["name"]) < names.index("Write the job summary")
    assert tagging["if"] == (
        f"{GUARD} && steps.scan.outputs.clean == 'true' "
        "&& steps.resolve.outputs.chart != ''"
    )
    assert tagging["env"]["REGISTRY_TOKEN"] == (
        "${{ steps.resolve.outputs.target == 'ghcr' && github.token || '' }}"
    )


# Cleanup


def test_cleanup_removes_keys_and_logs_helm_out_only_for_ghcr_charts(
    tmp_path: Path,
) -> None:
    write_stub(tmp_path / "bin", "helm", HELM_STUB)
    keys = tmp_path / "runner/cosign"
    for target, chart, logged in (
        ("local", "", False),
        ("ghcr", "", False),
        ("ghcr", "charts/app", True),
    ):
        keys.mkdir(parents=True, exist_ok=True)
        (keys / "cosign.key").write_text("x", encoding="utf-8")
        log = tmp_path / "calls.log"
        log.write_text("", encoding="utf-8")
        env = {"TARGET": target, "CHART": chart, "STUB_LOG": str(log)}
        result, _ = run_step(tmp_path, "Clean up the signing material", env)
        assert result.returncode == 0
        assert not keys.exists()
        assert ("helm registry logout ghcr.io" in log.read_text()) is logged


def test_cleanup_does_not_fail_when_helm_was_never_installed(tmp_path: Path) -> None:
    tools = tmp_path / "bin"
    tools.mkdir()
    for name in ("rm",):
        (tools / name).symlink_to(shutil.which(name) or name)
    runner = tmp_path / "runner"
    runner.mkdir()
    result = subprocess.run(  # nosec B603
        [BASH, "--noprofile", "--norc", "-c", step("Clean up the signing")["run"]],
        env={
            "PATH": str(tools),
            "RUNNER_TEMP": str(runner),
            "TARGET": "ghcr",
            "CHART": "c",
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0


# Sign and attest the image (stub cosign and docker)


def provenance_doc(
    build_type: str = "https://example.test/build", **overrides: Any
) -> dict[str, Any]:
    document: dict[str, Any] = {}
    for arch in PLATFORMS:
        predicate = {
            "buildDefinition": {
                "buildType": build_type,
                "externalParameters": {"platform": arch},
            },
            "runDetails": {"builder": {}},
        }
        document[f"linux/{arch}"] = {"SLSA": overrides.get(arch, predicate)}
    return document


def spdx_doc(arch: str) -> dict[str, Any]:
    return {
        "spdxVersion": "SPDX-2.3",
        "name": f"image-{arch}",
        "documentNamespace": f"https://example.test/{arch}",
        "creationInfo": {"created": f"2026-12-20T00:00:0{len(arch) % 9}Z"},
        "packages": [{"name": arch, "versionInfo": "1"}],
    }


def inspect_doc() -> dict[str, Any]:
    manifests = [
        {
            "digest": f"sha256:{'1' * 64}",
            "platform": {"os": "linux", "architecture": "amd64"},
        },
        {
            "digest": f"sha256:{'2' * 64}",
            "platform": {"os": "linux", "architecture": "arm64"},
        },
        {
            "digest": f"sha256:{'3' * 64}",
            "annotations": {"vnd.docker.reference.type": "attestation-manifest"},
            "platform": {"os": "unknown", "architecture": "unknown"},
        },
    ]
    return {"manifest": {"manifests": manifests}}


DOCKER_STUB = r"""
case "$*" in
  *"{{json .Provenance}}"*) cat "$STUB_DIR/provenance.json" ;;
  *"{{json .}}"*) cat "$STUB_DIR/inspect.json" ;;
  *) exit 1 ;;
esac
"""


def seed_image(
    tmp_path: Path,
    provenance: dict[str, Any] | None = None,
    sboms: dict[str, Any] | None = None,
) -> Path:
    write_stub(tmp_path / "bin", "cosign", COSIGN_STUB)
    write_stub(tmp_path / "bin", "docker", DOCKER_STUB)
    stub_dir = tmp_path / "stub"
    stub_dir.mkdir(exist_ok=True)
    (stub_dir / "inspect.json").write_text(json.dumps(inspect_doc()), encoding="utf-8")
    (stub_dir / "provenance.json").write_text(
        json.dumps(provenance or provenance_doc()), encoding="utf-8"
    )
    sbom_dir = tmp_path / "runner/sbom"
    sbom_dir.mkdir(parents=True, exist_ok=True)
    for arch in PLATFORMS:
        document = (sboms or {}).get(arch, spdx_doc(arch))
        (sbom_dir / f"sbom-linux-{arch}-aaaaaaaaaaaa.spdx.json").write_text(
            json.dumps(document), encoding="utf-8"
        )
    provenance_dir = tmp_path / "runner/provenance"
    provenance_dir.mkdir(parents=True, exist_ok=True)
    for arch in PLATFORMS:
        predicate = (
            (provenance or provenance_doc()).get(f"linux/{arch}", {}).get("SLSA")
        )
        (provenance_dir / f"linux-{arch}.json").write_text(
            json.dumps(predicate), encoding="utf-8"
        )
    key_dir = tmp_path / "runner/cosign"
    key_dir.mkdir(parents=True, exist_ok=True)
    (key_dir / "cosign.key").write_text("private", encoding="utf-8")
    (key_dir / "cosign.pub").write_text("public", encoding="utf-8")
    (key_dir / "decoy.pub").write_text("decoy", encoding="utf-8")
    (key_dir / "password").write_text("pw", encoding="utf-8")
    return stub_dir


def sign_env(tmp_path: Path, keyless: str = "yes", **extra: str) -> dict[str, str]:
    return {
        "IMAGE": IMAGE,
        "DIGEST": INDEX_DIGEST,
        "SHORT": "aaaaaaaaaaaa",
        "KEY_MODE": "ephemeral",
        "KEYLESS": keyless,
        "COSIGN_PRIVATE_KEY": "",
        "COSIGN_PASSWORD": "",
        "STUB_DIR": str(tmp_path / "stub"),
        "STUB_LOG": str(tmp_path / "calls.log"),
        **extra,
    }


def calls_of(tmp_path: Path) -> list[str]:
    log = tmp_path / "calls.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def test_signing_signs_and_attests_with_the_key_before_the_keyless_flow(
    tmp_path: Path,
) -> None:
    seed_image(tmp_path)
    result, out = run_step(tmp_path, "Sign and attest the image", sign_env(tmp_path))
    assert result.returncode == 0, result.stdout + result.stderr
    assert out == {"signatures": "key+keyless"}
    calls = calls_of(tmp_path)
    assert len(calls) == 10
    keyed, keyless = calls[:5], calls[5:]
    assert all(
        "--key env://COSIGN_PRIVATE_KEY" in call and "key=set" in call for call in keyed
    )
    assert all("--key" not in call and "key=set" not in call for call in keyless)
    for group in (keyed, keyless):
        assert group[0].startswith("sign --yes --recursive")
        assert sum("--type spdxjson" in call for call in group) == 2
        assert sum("--type slsaprovenance1" in call for call in group) == 2
        assert all(f"{IMAGE}@{INDEX_DIGEST}" in call for call in group)


def test_signing_without_keyless_records_only_the_key_signature(tmp_path: Path) -> None:
    seed_image(tmp_path)
    result, out = run_step(
        tmp_path, "Sign and attest the image", sign_env(tmp_path, "no")
    )
    assert result.returncode == 0
    assert out == {"signatures": "key"} and len(calls_of(tmp_path)) == 5


def test_signing_in_secret_mode_uses_the_step_environment_key(tmp_path: Path) -> None:
    seed_image(tmp_path)
    env = sign_env(tmp_path, "no", KEY_MODE="secret")
    env.update(dict.fromkeys(("COSIGN_PRIVATE_KEY", "COSIGN_PASSWORD"), "placeholder"))
    shutil.rmtree(tmp_path / "runner/cosign")
    result, out = run_step(tmp_path, "Sign and attest the image", env)
    assert result.returncode == 0 and out == {"signatures": "key"}


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {},
        {"buildDefinition": {}},
        {"buildDefinition": {"buildType": ""}},
        {"buildDefinition": {"buildType": 7}},
        {"buildDefinition": "x"},
        {"builder": {"id": ""}, "buildType": "https://slsa.dev/provenance/v0.2"},
    ],
)
def test_signing_rejects_empty_or_non_v1_provenance_before_any_cosign_call(
    tmp_path: Path, bad: Any
) -> None:
    document = provenance_doc()
    document["linux/amd64"]["SLSA"] = bad
    seed_image(tmp_path, document)
    result, out = run_step(tmp_path, "Sign and attest the image", sign_env(tmp_path))
    assert result.returncode == 1 and out == {}
    assert "empty or not SLSA v1" in result.stdout
    assert calls_of(tmp_path) == []


def test_signing_rejects_a_platform_without_provenance(tmp_path: Path) -> None:
    document = provenance_doc()
    del document["linux/arm64"]
    seed_image(tmp_path, document)
    result, _ = run_step(tmp_path, "Sign and attest the image", sign_env(tmp_path))
    assert result.returncode == 1 and calls_of(tmp_path) == []


def test_signing_rejects_equal_provenance_predicates_even_with_other_key_order(
    tmp_path: Path,
) -> None:
    document = provenance_doc()
    amd = document["linux/amd64"]["SLSA"]
    document["linux/arm64"]["SLSA"] = {
        "runDetails": {"builder": {"id": "different run details"}},
        "buildDefinition": dict(reversed(list(amd["buildDefinition"].items()))),
    }
    seed_image(tmp_path, document)
    result, _ = run_step(tmp_path, "Sign and attest the image", sign_env(tmp_path))
    assert (
        result.returncode == 1
        and "provenance predicates of both platforms are equal" in result.stdout
    )
    assert calls_of(tmp_path) == []


def test_signing_accepts_identical_package_lists_on_both_platforms(
    tmp_path: Path,
) -> None:
    same = spdx_doc("amd64")
    other = dict(same, documentNamespace="https://example.test/other-scan")
    seed_image(tmp_path, sboms={"amd64": same, "arm64": other})
    result, out = run_step(tmp_path, "Sign and attest the image", sign_env(tmp_path))
    assert result.returncode == 0, result.stdout + result.stderr
    assert out == {"signatures": "key+keyless"}


# Verify the image signatures and attestations (stub cosign and docker)


REKOR = "https://rekor.sigstore.dev/api/v1/log/entries"
SIGNING = f"signing [{IMAGE}@{INDEX_DIGEST}]: recursively signing: signing digest"
# The first two are the messages of the failed runs 51071662797 and 51072253278.
OUTAGES = {
    "502": f'signing bundle: error signing bundle: Post "{REKOR}": giving up after 2 '
    "attempt(s): status 502: <html><head>\n<h1>Error: Server Error</h1>",
    "conflict-timeout": "signing bundle: error signing bundle: failed to fetch "
    f'conflicting entry: Get "{REKOR}/3f28": context deadline exceeded',
    "conflict-502": "failed to fetch conflicting entry: "
    "[GET /api/v1/log/entries/{entryUUID}][502] getLogEntryByUUID default {}",
    "conflict-404": "failed to fetch conflicting entry: "
    "[GET /api/v1/log/entries/{entryUUID}][404] getLogEntryByUuidNotFound",
    "default-503": "[POST /api/v1/log/entries][503] createLogEntry default {}",
    "429": f'Post "{REKOR}": giving up after 2 attempt(s): status 429: slow down',
    "fulcio-timeout": 'Post "https://fulcio.sigstore.dev/api/v2/signingCert": '
    "net/http: TLS handshake timeout",
    "reset": f'Post "{REKOR}": read tcp 10.0.0.1:1->10.0.0.2:443: read: '
    "connection reset by peer",
    "eof": f'Post "{REKOR}": EOF',
    # The line cosign v3.1.6 prints (checked against the pinned binary with a stub
    # Fulcio): it names no URL.
    "fulcio-503": "signing bundle: error signing bundle: Fulcio returned 503: "
    '{"code": 503, "message": "synthetic outage"}',
    "fulcio-500": "signing bundle: error signing bundle: Fulcio returned 500: oops",
    "fulcio-429": "signing bundle: error signing bundle: Fulcio returned 429: "
    "slow down",
}
PERMANENT = {
    "bad-request": "[POST /api/v1/log/entries][400] createLogEntryBadRequest {}",
    "conflict": "[POST /api/v1/log/entries][409] createLogEntryConflict {}",
    "status-400": f'Post "{REKOR}": giving up after 2 attempt(s): status 400: no',
    "tls": f'Post "{REKOR}": tls: failed to verify certificate: x509: unknown CA',
    "registry": 'Put "http://localhost:5000/v2/x": context deadline exceeded',
    "registry-502": 'Put "https://ghcr.io/v2/x": giving up after 2 attempt(s): '
    "status 502",
    "key": "getting signer: reading key: decrypt: encrypted: decryption failed",
    "verification": "signing bundle: error signing bundle: failed to verify log "
    "inclusion: not enough verified log entries from transparency log: 0 < 1",
    "look-alike": 'Post "https://rekor.sigstore.dev.example.com/api": i/o timeout',
    "fulcio-400": "signing bundle: error signing bundle: Fulcio returned 400: "
    '{"code": 400, "message": "bad token"}',
    "fulcio-401": "signing bundle: error signing bundle: Fulcio returned 401: no",
    "fulcio-404": "signing bundle: error signing bundle: Fulcio returned 404: no",
    "fulcio-four-digits": "signing bundle: error signing bundle: "
    "Fulcio returned 5030: x",
    "fulcio-prefix": "signing bundle: error signing bundle: Fulcio returned 1503: x",
    "fulcio-no-colon": "signing bundle: error signing bundle: Fulcio returned 503",
    "other-line": "wrong password\n"
    f'note: Post "{REKOR}": giving up after 2 attempt(s): status 502',
}


def fail_calls(tmp_path: Path, message: str, *numbers: int) -> None:
    """Make the given sign and attest calls (counted from 1) fail with ``message``."""
    write_stub(tmp_path / "bin", "sleep", f"echo \"$1\" >> '{tmp_path}/sleeps'\n")
    for number in numbers:
        text = f"Signing artifact...\nError: {SIGNING}: {message}\n"
        (tmp_path / f"stub/fail-{number}").write_text(text, encoding="utf-8")


def sleeps(tmp_path: Path) -> list[str]:
    path = tmp_path / "sleeps"
    return path.read_text(encoding="utf-8").split() if path.exists() else []


@pytest.mark.parametrize("name", sorted(OUTAGES))
@pytest.mark.parametrize("number", [1, 2, 6, 10])
def test_signing_repeats_the_same_call_after_a_sigstore_outage(
    tmp_path: Path, name: str, number: int
) -> None:
    seed_image(tmp_path)
    result, _ = run_step(tmp_path, "Sign and attest the image", sign_env(tmp_path))
    assert result.returncode == 0
    expected = calls_of(tmp_path)
    (tmp_path / "calls.log").unlink()
    fail_calls(tmp_path, OUTAGES[name], number)
    result, out = run_step(tmp_path, "Sign and attest the image", sign_env(tmp_path))
    assert result.returncode == 0, result.stdout + result.stderr
    assert out == {"signatures": "key+keyless"}
    assert "attempt 1 of 4" in result.stdout and SIGNING in result.stderr
    assert sleeps(tmp_path) == ["10"]
    # Exactly the failed call runs again, with the same arguments and the same method.
    expected.insert(number - 1, expected[number - 1])
    assert calls_of(tmp_path) == expected


def test_signing_fails_closed_after_four_attempts(tmp_path: Path) -> None:
    seed_image(tmp_path)
    fail_calls(tmp_path, OUTAGES["502"], *range(6, 30))
    result, out = run_step(tmp_path, "Sign and attest the image", sign_env(tmp_path))
    assert result.returncode == 1 and out == {}
    assert "did not answer in 4 attempts" in result.stdout
    assert sleeps(tmp_path) == ["10", "40", "90"]
    assert len(calls_of(tmp_path)) == 9


@pytest.mark.parametrize("name", sorted(PERMANENT))
def test_signing_never_repeats_another_failure(tmp_path: Path, name: str) -> None:
    seed_image(tmp_path)
    fail_calls(tmp_path, PERMANENT[name], 2)
    result, out = run_step(tmp_path, "Sign and attest the image", sign_env(tmp_path))
    assert result.returncode == 1 and out == {}
    assert len(calls_of(tmp_path)) == 2 and sleeps(tmp_path) == []


def test_only_signing_calls_are_repeated_and_both_steps_share_the_rule() -> None:
    names = ("Sign and attest the image", "Sign and verify the chart")
    blocks = [script for script in all_runs() if "sigstore() {" in script]
    assert [step(name)["run"] for name in names] == blocks
    bodies = [
        script[script.index("sigstore() {") :].split("\n}\n")[0] for script in blocks
    ]
    assert bodies[0] == bodies[1]
    for script in all_runs():
        assert not re.search(r"^\s*cosign (sign|attest) ", script, re.MULTILINE)
        assert "sigstore verify" not in script


def envelope(predicate_type: str, predicate: Any, digest: str = INDEX_HEX) -> str:
    statement = {
        "predicateType": predicate_type,
        "subject": [{"name": IMAGE, "digest": {"sha256": digest}}],
        "predicate": predicate,
    }
    payload = base64.b64encode(json.dumps(statement).encode()).decode()
    return json.dumps(
        {"payload": payload, "payloadType": "application/vnd.in-toto+json"}
    )


def seed_attestations(
    tmp_path: Path,
    *,
    spdx: list[str] | None = None,
    slsa: list[str] | None = None,
    provenance: dict[str, Any] | None = None,
) -> None:
    document = provenance or provenance_doc()
    spdx_lines = spdx or [
        envelope("https://spdx.dev/Document", spdx_doc(a)) for a in PLATFORMS
    ]
    slsa_lines = slsa or [
        envelope("https://slsa.dev/provenance/v1", document[f"linux/{a}"]["SLSA"])
        for a in PLATFORMS
    ]
    stub_dir = tmp_path / "stub"
    (stub_dir / "att-spdxjson.json").write_text(
        "\n".join(spdx_lines) + "\n", encoding="utf-8"
    )
    (stub_dir / "att-slsaprovenance1.json").write_text(
        "\n".join(slsa_lines) + "\n", encoding="utf-8"
    )


def verify_env(tmp_path: Path, keyless: str = "yes", **extra: str) -> dict[str, str]:
    return {
        **sign_env(tmp_path, keyless),
        "GITHUB_REPOSITORY": "VilnaCRM-Org/bootstrap-infrastructure",
        "GITHUB_REF": "refs/pull/1/merge",
        "GITHUB_EVENT_NAME": "pull_request",
        "GITHUB_SHA": "f" * 40,
        **extra,
    }


def run_verify(
    tmp_path: Path, keyless: str = "yes", **extra: str
) -> subprocess.CompletedProcess[str]:
    result, _ = run_step(
        tmp_path,
        "Verify the image signatures and attestations",
        verify_env(tmp_path, keyless, **extra),
    )
    return result


def seed_verify(tmp_path: Path, **kwargs: Any) -> None:
    seed_image(tmp_path, kwargs.get("provenance"))
    seed_attestations(tmp_path, **kwargs)


def test_verification_checks_both_methods_on_the_index_and_both_platforms(
    tmp_path: Path,
) -> None:
    seed_verify(tmp_path)
    result = run_verify(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    calls = calls_of(tmp_path)
    key_verifies = [c for c in calls if c.startswith("verify --key")]
    keyless_verifies = [c for c in calls if c.startswith("verify --certificate")]
    assert (
        len(key_verifies) == 4 and sum("--offline=true" in c for c in key_verifies) == 1
    )
    assert len(keyless_verifies) == 3
    refs = {
        f"{IMAGE}@{INDEX_DIGEST}",
        f"{IMAGE}@sha256:{'1' * 64}",
        f"{IMAGE}@sha256:{'2' * 64}",
    }
    assert {c.rsplit(" ", 1)[1] for c in key_verifies} == refs
    for call in keyless_verifies:
        for needle in (
            "--certificate-oidc-issuer https://token.actions.githubusercontent.com",
            "--certificate-github-workflow-repository "
            "VilnaCRM-Org/bootstrap-infrastructure",
            "--certificate-github-workflow-ref refs/pull/1/merge",
            "--certificate-github-workflow-trigger pull_request",
            f"--certificate-github-workflow-sha {'f' * 40}",
        ):
            assert needle in call
    attestations = [c for c in calls if c.startswith("verify-attestation")]
    assert len(attestations) == 4
    assert sum("--type spdxjson" in c for c in attestations) == 2


def test_verification_without_keyless_skips_the_keyless_checks(tmp_path: Path) -> None:
    seed_verify(tmp_path)
    result = run_verify(tmp_path, "no", STUB_WRONG_REPO="accept")
    assert result.returncode == 0
    calls = calls_of(tmp_path)
    assert not any("--certificate" in call for call in calls)
    assert len([c for c in calls if c.startswith("verify-attestation")]) == 2


@pytest.mark.parametrize("mode", ["accept", "network"])
def test_decoy_key_must_be_rejected_for_the_expected_reason(
    tmp_path: Path, mode: str
) -> None:
    seed_verify(tmp_path)
    result = run_verify(tmp_path, STUB_DECOY=mode)
    assert result.returncode == 1


@pytest.mark.parametrize("mode", ["accept", "network", "other"])
def test_wrong_repository_must_be_rejected_for_the_expected_reason(
    tmp_path: Path, mode: str
) -> None:
    seed_verify(tmp_path)
    result = run_verify(tmp_path, STUB_WRONG_REPO=mode)
    assert result.returncode == 1


def test_verification_fails_when_a_platform_manifest_is_missing(tmp_path: Path) -> None:
    seed_verify(tmp_path)
    document = inspect_doc()
    del document["manifest"]["manifests"][1]
    (tmp_path / "stub/inspect.json").write_text(json.dumps(document), encoding="utf-8")
    assert run_verify(tmp_path).returncode == 1


@pytest.mark.parametrize("count", [1, 3])
def test_verification_requires_exactly_two_statements_per_type(
    tmp_path: Path, count: int
) -> None:
    lines = [envelope("https://spdx.dev/Document", spdx_doc("amd64"))] * count
    seed_verify(tmp_path, spdx=lines)
    assert run_verify(tmp_path).returncode == 1


def test_verification_rejects_a_statement_about_another_digest(tmp_path: Path) -> None:
    lines = [
        envelope(
            "https://slsa.dev/provenance/v1", provenance_doc()["linux/amd64"]["SLSA"]
        ),
        envelope(
            "https://slsa.dev/provenance/v1",
            provenance_doc()["linux/arm64"]["SLSA"],
            "b" * 64,
        ),
    ]
    seed_verify(tmp_path, slsa=lines)
    assert run_verify(tmp_path).returncode == 1


def test_verification_rejects_the_wrong_predicate_type(tmp_path: Path) -> None:
    lines = [envelope("https://example.test/other", spdx_doc(a)) for a in PLATFORMS]
    seed_verify(tmp_path, spdx=lines)
    assert run_verify(tmp_path).returncode == 1


def test_verification_rejects_a_sbom_statement_that_differs_from_the_input(
    tmp_path: Path,
) -> None:
    lines = [
        envelope("https://spdx.dev/Document", spdx_doc("amd64")),
        envelope("https://spdx.dev/Document", {"name": "tampered"}),
    ]
    seed_verify(tmp_path, spdx=lines)
    result = run_verify(tmp_path)
    assert (
        result.returncode == 1
        and "differ from the per-platform predicates" in result.stdout
    )


def test_verification_rejects_a_duplicated_platform_statement(tmp_path: Path) -> None:
    lines = [envelope("https://spdx.dev/Document", spdx_doc("amd64"))] * 2
    seed_verify(tmp_path, spdx=lines)
    assert run_verify(tmp_path).returncode == 1


def test_verification_rejects_a_build_type_that_differs_from_the_inspected_one(
    tmp_path: Path,
) -> None:
    seed_verify(tmp_path)
    (tmp_path / "stub/provenance.json").write_text(
        json.dumps(provenance_doc("https://example.test/other-build-type")),
        encoding="utf-8",
    )
    result = run_verify(tmp_path)
    assert result.returncode == 1 and "buildType does not match" in result.stdout


def test_verification_rejects_empty_provenance_build_types(tmp_path: Path) -> None:
    document = provenance_doc("")
    seed_verify(tmp_path, provenance=document)
    assert run_verify(tmp_path).returncode == 1


# Sign and verify the chart (stub cosign)


def chart_env(tmp_path: Path, keyless: str = "yes", **extra: str) -> dict[str, str]:
    seed_image(tmp_path)
    return {
        **verify_env(tmp_path, keyless, **extra),
        "CHART": "localhost:5000/vilnacrm-org/charts/bootstrap-infrastructure",
        "CHART_DIGEST": CHART_DIGEST,
    }


def test_chart_is_signed_with_the_key_then_keylessly_and_verified_both_ways(
    tmp_path: Path,
) -> None:
    result, _ = run_step(tmp_path, "Sign and verify the chart", chart_env(tmp_path))
    assert result.returncode == 0, result.stdout + result.stderr
    calls = calls_of(tmp_path)
    reference = (
        f"localhost:5000/vilnacrm-org/charts/bootstrap-infrastructure@{CHART_DIGEST}"
    )
    assert calls[0] == f"sign --yes --key env://COSIGN_PRIVATE_KEY {reference} key=set"
    assert calls[1] == f"sign --yes {reference} key="
    verifies = calls[2:]
    assert len(verifies) == 3 and sum("--offline=true" in c for c in verifies) == 1
    assert sum("--certificate-github-workflow-sha" in c for c in verifies) == 1


def test_chart_without_keyless_is_only_signed_with_the_key(tmp_path: Path) -> None:
    result, _ = run_step(
        tmp_path, "Sign and verify the chart", chart_env(tmp_path, "no")
    )
    assert result.returncode == 0
    assert len(calls_of(tmp_path)) == 3


@pytest.mark.parametrize("mode", ["accept", "network"])
def test_chart_decoy_key_must_be_rejected_for_the_expected_reason(
    tmp_path: Path, mode: str
) -> None:
    result, _ = run_step(
        tmp_path, "Sign and verify the chart", chart_env(tmp_path, STUB_DECOY=mode)
    )
    assert result.returncode == 1


# Reads that GHCR cannot answer yet

PLATFORM_STEP = "Verify platforms, SBOM and provenance"
SYFT_STEP = "Export per-platform SBOMs with syft"
SIGN_STEP = "Sign and attest the image"
VERIFY_STEP = "Verify the image signatures and attestations"
CHART_STEP = "Sign and verify the chart"
MANIFEST_URL = f"https://ghcr.io/v2/vilnacrm-org/website/manifests/{INDEX_DIGEST}"
# The buildx lines were printed by the pinned v0.39.1 against a stub registry; the first
# one is also in run 51218888689. The other lines follow the pinned cosign source and
# the registry library that cosign and syft use.
BUILDX_LAG = f"ERROR: ghcr.io/vilnacrm-org/website@{INDEX_DIGEST}: not found"
LIBRARY_LAG = f"GET {MANIFEST_URL}: MANIFEST_UNKNOWN: manifest unknown"
SYFT_LAG = f" - oci-registry: failed to get image descriptor: {LIBRARY_LAG}"
COSIGN_LAG = f"Error: image tag not found: {LIBRARY_LAG}"
BUILDX_STATUS = f"unexpected status from HEAD request to {MANIFEST_URL}"
LAGS = {
    "buildx": BUILDX_LAG,
    "buildx-child": "ERROR: failed to copy: httpReadSeeker: failed open: content at "
    f"{MANIFEST_URL} not found: not found",
    "buildx-blob": 'ERROR: template: :1:7: executing "" at <.SBOM>: error calling '
    f"SBOM: failed to copy: could not fetch content descriptor {INDEX_DIGEST} "
    "(application/vnd.in-toto+json) from remote: not found",
    "buildx-429": f"ERROR: {BUILDX_STATUS}: 429 Too Many Requests",
    "buildx-503": f"ERROR: {BUILDX_STATUS}: 503 Service Unavailable\nunknown: x",
    "library": COSIGN_LAG,
    "library-syft": SYFT_LAG,
    "library-head": f"Error: HEAD {MANIFEST_URL}: unexpected status code 404 Not Found "
    "(HEAD responses have no body, use GET for details)",
    "library-429": f"Error: GET {MANIFEST_URL}: TOOMANYREQUESTS: slow down",
    "library-502": f"Error: GET {MANIFEST_URL}: unexpected status code 502 Bad Gateway",
    "no-signature": "Error: no signatures found",
    "no-bundle": "Error: no valid bundles exist in registry",
    "no-attestation": "Error: no matching attestations: ",
}
REFUSALS = {
    "buildx-401": f"ERROR: {BUILDX_STATUS}: 401 Unauthorized",
    "buildx-builder": 'ERROR: no builder "publish" found',
    "library-401": f"Error: GET {MANIFEST_URL}: UNAUTHORIZED: authentication required",
    "library-403": f"Error: GET {MANIFEST_URL}: DENIED: denied",
    "library-400": f"Error: GET {MANIFEST_URL}: unexpected status code 400 Bad Request",
    # A repeated write could store a second attestation.
    "library-write": f"Error: PUT {MANIFEST_URL}: unexpected status code 502 "
    "Bad Gateway",
    "bad-signature": "Error: no matching signatures: invalid signature when validating "
    "ASN.1 encoded signature",
    "bad-attestation": "Error: no matching attestations: failed to verify signature",
    "wrong-type": "Error: none of the attestations matched the predicate type: x",
    "other-host": "Error: GET https://example.com/x: unexpected status code 404 "
    "Not Found",
    "network": f'Error: Get "{MANIFEST_URL}": dial tcp: connection refused',
    "silent": "",
}
KEYED = "--key env://COSIGN_PRIVATE_KEY"
READS = [
    (PLATFORM_STEP, "docker", "{{json .}}", BUILDX_LAG),
    (PLATFORM_STEP, "docker", "{{json .SBOM}}", BUILDX_LAG),
    (PLATFORM_STEP, "docker", "{{json .Provenance}}", BUILDX_LAG),
    (SYFT_STEP, "syft", "linux/arm64", SYFT_LAG),
    (SIGN_STEP, "docker", "{{json .Provenance}}", BUILDX_LAG),
    (SIGN_STEP, "cosign", f"sign --yes --recursive {KEYED}", COSIGN_LAG),
    (SIGN_STEP, "cosign", "sign --yes --recursive local", COSIGN_LAG),
    (SIGN_STEP, "cosign", f"attest --yes {KEYED} --type spdxjson", COSIGN_LAG),
    (SIGN_STEP, "cosign", "attest --yes --type slsaprovenance1", COSIGN_LAG),
    (VERIFY_STEP, "docker", "{{json .}}", BUILDX_LAG),
    (VERIFY_STEP, "docker", "{{json .Provenance}}", BUILDX_LAG),
    (VERIFY_STEP, "cosign", "cosign.pub localhost", LAGS["no-signature"]),
    (VERIFY_STEP, "cosign", "--certificate-github-workflow-sha", COSIGN_LAG),
    (VERIFY_STEP, "cosign", "--offline=true", COSIGN_LAG),
    (VERIFY_STEP, "cosign", "--type spdxjson", LAGS["no-attestation"]),
    (VERIFY_STEP, "cosign", "--type slsaprovenance1", COSIGN_LAG),
    (VERIFY_STEP, "cosign", "decoy.pub", COSIGN_LAG),
    (VERIFY_STEP, "cosign", "not-a-repository", COSIGN_LAG),
    (CHART_STEP, "cosign", f"sign --yes {KEYED}", COSIGN_LAG),
    (CHART_STEP, "cosign", "sign --yes local", COSIGN_LAG),
    (CHART_STEP, "cosign", "cosign.pub localhost", LAGS["no-signature"]),
    (CHART_STEP, "cosign", "--offline=true", COSIGN_LAG),
    (CHART_STEP, "cosign", "--certificate-github-workflow-sha", COSIGN_LAG),
    (CHART_STEP, "cosign", "decoy.pub", COSIGN_LAG),
]
covered_read = pytest.mark.parametrize(
    ("name", "tool", "match", "message"), READS, ids=[f"{r[0]}-{r[2]}" for r in READS]
)


def seed_read(tmp_path: Path, name: str) -> dict[str, str]:
    """Prepare a step that succeeds as long as the registry answers."""
    if name == PLATFORM_STEP:
        return seed_platform_check(tmp_path, RECORDED)
    if name == CHART_STEP:
        return chart_env(tmp_path)
    seed_verify(tmp_path)
    write_stub(
        tmp_path / "bin", "syft", 'out="${@: -1}"\necho "{}" > "${out#spdx-json=}"\n'
    )
    return verify_env(tmp_path)


def refuse(tmp_path: Path, tool: str, match: str, message: str, times: int) -> None:
    """Let the first ``times`` calls of ``tool`` with ``match`` in them fail."""
    tools = tmp_path / "bin"
    (tools / tool).rename(tools / f"{tool}-real")
    (tmp_path / "message").write_text(message + "\n", encoding="utf-8")
    write_stub(
        tools,
        tool,
        f"""if [[ "$*" == *'{match}'* ]]; then
  echo x >> '{tmp_path}/matched'
  if [[ "$(wc -l < '{tmp_path}/matched')" -le {times} ]]; then
    echo "partial output"
    cat '{tmp_path}/message' >&2
    exit 7
  fi
fi
exec '{tools}/{tool}-real' "$@"
""",
    )
    write_stub(tools, "sleep", f"echo \"$1\" >> '{tmp_path}/sleeps'\n")


def matched(tmp_path: Path) -> int:
    return len((tmp_path / "matched").read_text(encoding="utf-8").splitlines())


@covered_read
def test_a_read_that_the_registry_cannot_answer_yet_is_repeated(
    tmp_path: Path, name: str, tool: str, match: str, message: str
) -> None:
    env = seed_read(tmp_path, name)
    refuse(tmp_path, tool, match, message, 3)
    result, _ = run_step(tmp_path, name, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert sleeps(tmp_path) == ["5", "15", "45"]
    assert not list((tmp_path / "runner").glob("registry-*"))


@covered_read
def test_a_read_that_stays_unanswered_fails_after_four_attempts(
    tmp_path: Path, name: str, tool: str, match: str, message: str
) -> None:
    env = seed_read(tmp_path, name)
    refuse(tmp_path, tool, match, message, 99)
    result, out = run_step(tmp_path, name, env)
    assert result.returncode != 0 and out == {}
    assert matched(tmp_path) == 4 and sleeps(tmp_path) == ["5", "15", "45"]
    assert message.strip() in result.stderr


@covered_read
def test_a_read_that_the_registry_refuses_is_not_repeated(
    tmp_path: Path, name: str, tool: str, match: str, message: str
) -> None:
    env = seed_read(tmp_path, name)
    refuse(tmp_path, tool, match, REFUSALS["library-401"], 99)
    result, out = run_step(tmp_path, name, env)
    assert result.returncode != 0 and out == {}
    assert matched(tmp_path) == 1 and sleeps(tmp_path) == []


def retry(tmp_path: Path, message: str, times: int) -> tuple[int, str, str]:
    """Run the retry command alone, with a tool that fails ``times`` times."""
    write_stub(tmp_path / "bin", "tool", 'echo "result $*"\n')
    refuse(tmp_path, "tool", "read", message, times)
    write_stub(tmp_path / "bin", "registry-retry", registry_retry())
    write_stub(tmp_path / "bin", "retry-pause", retry_pause())
    path = f"{tmp_path / 'bin'}:{os.environ['PATH']}"
    result = subprocess.run(  # nosec B603
        [str(tmp_path / "bin/registry-retry"), "tool", "read", "a b"],
        env={"PATH": path, "RUNNER_TEMP": str(tmp_path), "RETRY_UNTIL": FAR},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    return result.returncode, result.stdout, result.stderr


@pytest.mark.parametrize("lag", sorted(LAGS))
def test_every_lag_answer_is_repeated_and_only_the_last_output_counts(
    tmp_path: Path, lag: str
) -> None:
    code, stdout, stderr = retry(tmp_path, LAGS[lag], 1)
    assert (code, stdout) == (0, "result read a b\n")
    assert sleeps(tmp_path) == ["5"] and stderr.startswith("::warning::tool: ")
    # The decoy check reads this output: no reason of an earlier attempt may show.
    assert "no matching" not in stderr


@pytest.mark.parametrize("refusal", sorted(REFUSALS))
def test_every_other_answer_fails_at_once_with_its_own_status(
    tmp_path: Path, refusal: str
) -> None:
    code, _, stderr = retry(tmp_path, REFUSALS[refusal], 1)
    assert code == 7 and stderr == REFUSALS[refusal] + "\n"
    assert matched(tmp_path) == 1 and sleeps(tmp_path) == []


# All waits together end long before the job is cancelled


@covered_read
def test_a_read_is_not_repeated_when_the_time_is_over(
    tmp_path: Path, name: str, tool: str, match: str, message: str
) -> None:
    env = {**seed_read(tmp_path, name), "RETRY_UNTIL": "0"}
    refuse(tmp_path, tool, match, message, 1)
    result, out = run_step(tmp_path, name, env)
    assert result.returncode != 0 and out == {}
    assert matched(tmp_path) == 1 and sleeps(tmp_path) == []
    assert "no time is left for another attempt" in result.stderr
    # The reason is still the answer of the registry.
    assert message.strip() in result.stderr


def test_signing_is_not_repeated_when_the_time_is_over(tmp_path: Path) -> None:
    seed_image(tmp_path)
    fail_calls(tmp_path, OUTAGES["502"], 2)
    env = {**sign_env(tmp_path), "RETRY_UNTIL": "0"}
    result, out = run_step(tmp_path, "Sign and attest the image", env)
    assert result.returncode == 1 and out == {}
    assert len(calls_of(tmp_path)) == 2 and sleeps(tmp_path) == []
    assert OUTAGES["502"] in result.stderr


def test_the_chart_push_is_not_repeated_when_the_time_is_over(tmp_path: Path) -> None:
    env = {**lag_env(tmp_path, 1), "RETRY_UNTIL": "0"}
    result, out = run_step(tmp_path, "Push the chart", env)
    assert result.returncode == 1 and out == {}
    calls = lag_calls(tmp_path)
    assert len([c for c in calls if c.startswith("helm push")]) == 1
    assert not [c for c in calls if c.startswith("sleep")]


def test_tagging_is_not_repeated_when_the_time_is_over(
    tmp_path: Path, tag_registry: tuple[str, type[TagRegistry]]
) -> None:
    host, handler = tag_registry
    env = {**tag_env(host), "RETRY_UNTIL": "0"}
    assert tag_failure(tmp_path, env).endswith("answered HTTP 404")
    seed_tags(handler, env)
    result, _ = run_step(tmp_path, TAG_STEP, env)
    assert result.returncode == 0


def test_every_wait_after_the_install_has_the_same_end() -> None:
    install = step("Install buildx, syft, cosign, trivy and helm")["run"]
    minutes = re.search(
        r"RETRY_UNTIL=\$\(\(\$\(date \+%s\) \+ (\d+) \* 60\)\)", install
    )
    assert minutes is not None and install.count('>> "$GITHUB_ENV"') == 1
    # The rest is for the last call and for a publish that needs no repetition.
    limit = load(WORKFLOW)["jobs"]["publish"]["timeout-minutes"]
    assert int(minutes[1]) + 15 <= limit == 60
    assert retry_pause().count("sleep ") == 1
    for item in publish_steps():
        script = item.get("run", "").replace(retry_pause(), "")
        if item["name"] != "Start the local registry":
            assert not re.search(r"^\s*sleep ", script, re.MULTILINE), item["name"]


def test_every_registry_read_after_the_push_uses_the_retry_command() -> None:
    names = [item["name"] for item in publish_steps()]
    install = names.index("Install buildx, syft, cosign, trivy and helm")
    first = names.index(PLATFORM_STEP)
    assert install < first
    for item in publish_steps()[first:]:
        for line in item.get("run", "").splitlines():
            if re.search(
                r"imagetools inspect|syft scan|\bcosign (verify|\"\$@\")", line
            ):
                assert "registry-retry " in line, line


@pytest.mark.parametrize(
    ("event", "ref"),
    [
        ("push", "refs/heads/main"),
        ("push", "refs/heads/feature"),
        ("pull_request", "refs/pull/1/merge"),
        ("workflow_dispatch", "refs/heads/main"),
    ],
)
def test_secret_key_is_refused_on_the_local_target_for_every_event(
    tmp_path: Path, event: str, ref: str
) -> None:
    code, out = run_resolve(
        tmp_path,
        INPUT_TARGET="local",
        INPUT_SIGNING_KEY="secret",
        EVENT_NAME=event,
        REF=ref,
    )
    assert code == 1 and out == {}


def test_secret_key_is_refused_when_ghcr_falls_back_to_local(tmp_path: Path) -> None:
    code, out = run_resolve(
        tmp_path,
        INPUT_SIGNING_KEY="secret",
        EVENT_NAME="pull_request",
        REF="refs/pull/1/merge",
    )
    assert code == 1 and out == {}
    code, out = run_resolve(tmp_path, INPUT_SIGNING_KEY="secret")
    assert code == 0 and out["key_mode"] == "secret" and out["target"] == "ghcr"
