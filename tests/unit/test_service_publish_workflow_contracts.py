"""Contracts for the reusable service-publish workflow and its self-test (S6.1)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess  # nosec B404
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
BASE_IMAGE = (
    "FROM busybox:1.37.0@sha256:"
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
    assert set(inputs) == {"context", "dockerfile", "target", "expect-build-failure"}
    assert inputs["context"]["default"] == "."
    assert inputs["dockerfile"]["default"] == "Dockerfile"
    assert inputs["target"]["default"] == "ghcr"
    assert inputs["expect-build-failure"]["type"] == "boolean"
    assert inputs["expect-build-failure"]["default"] is False
    assert all(item["type"] in {"string", "boolean"} for item in inputs.values())
    assert triggers["workflow_call"]["outputs"] == {
        "image": {
            "description": "Image name without tag.",
            "value": "${{ jobs.publish.outputs.image }}",
        },
        "digest": {
            "description": "Index digest, sha256 followed by 64 hex characters.",
            "value": "${{ jobs.publish.outputs.digest }}",
        },
    }
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "pull_request_target" not in text and "workflow_dispatch" not in text


def test_permissions_are_read_only_except_on_the_publish_job() -> None:
    workflow = load(WORKFLOW)
    assert workflow["permissions"] == {"contents": "read"}
    assert list(workflow["jobs"]) == ["publish"]
    job = workflow["jobs"]["publish"]
    assert job["permissions"] == {"contents": "read", "packages": "write"}
    assert job["runs-on"] == "ubuntu-24.04"
    assert job["timeout-minutes"] == 60
    assert workflow["defaults"] == {"run": {"shell": "bash"}}
    assert "concurrency" not in workflow and "concurrency" not in job
    assert "id-token" not in WORKFLOW.read_text(encoding="utf-8")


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
        assert "refs/heads/main" not in str(item) and "vilnacrm-org" not in str(item)
    login = step("Log in to GHCR")
    assert login["if"] == "steps.resolve.outputs.target == 'ghcr'"
    assert login["env"] == {"GHCR_TOKEN": "${{ github.token }}"}
    assert "--password-stdin" in login["run"]
    assert "printf '%s' \"$GHCR_TOKEN\" |" in login["run"]
    assert sum("docker login" in script for script in all_runs()) == 1
    local = step("Start the local registry")
    assert local["if"] == "steps.resolve.outputs.target == 'local'"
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
    script = step("Install buildx and syft")["run"]
    assert (
        "https://github.com/docker/buildx/releases/download/"
        "v${BUILDX_VERSION}/buildx-v${BUILDX_VERSION}.linux-amd64"
    ) in script
    assert (
        "https://github.com/anchore/syft/releases/download/"
        "v${SYFT_VERSION}/syft_${SYFT_VERSION}_linux_amd64.tar.gz"
    ) in script
    assert script.count("sha256sum --check --strict -") == 2
    assert script.index("${BUILDX_SHA256}") < script.index("install -m 0755")
    assert script.index("${SYFT_SHA256}") < script.index("tar -xzf")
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
        "--attest type=provenance,mode=max",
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
    assert assertion["if"] == "steps.resolve.outputs.expect_failure == 'true'"
    for needle in (
        '[[ "$BUILD_STATUS" -ne 0 ]]',
        "find_step linux/arm64",
        "find_step linux/amd64",
        '$2 == "[" platform && $4 == "RUN"',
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
    )
    for name in guarded:
        assert step(name)["if"] == "steps.resolve.outputs.expect_failure != 'true'"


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
        "BUILDKIT_IMAGE",
        "SYFT_SCANNER_IMAGE",
        "REGISTRY_IMAGE",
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
    assert workflow["concurrency"]["cancel-in-progress"] is True
    assert "github.workflow" in workflow["concurrency"]["group"]
    jobs = workflow["jobs"]
    assert set(jobs) == {"changes", "ok", "arm64-fails", "assert"}
    assert jobs["changes"]["name"] == "Detect changes"
    for name in ("ok", "arm64-fails"):
        assert jobs[name]["uses"] == "./.github/workflows/service-publish.yml"
        assert jobs[name]["permissions"] == {"contents": "read", "packages": "write"}
        assert jobs[name]["with"]["target"] == "local"
        assert jobs[name]["needs"] == "changes"
        assert jobs[name]["if"] == (
            "${{ !cancelled() && (needs.changes.result != 'success' "
            "|| needs.changes.outputs.service_publish == 'true') }}"
        )
        assert "timeout-minutes" not in jobs[name]
    assert jobs["ok"]["with"] == {
        "context": "tests/fixtures/service-publish/ok",
        "target": "local",
    }
    assert jobs["arm64-fails"]["with"] == {
        "context": "tests/fixtures/service-publish/arm64-fails",
        "target": "local",
        "expect-build-failure": True,
    }
    assert jobs["assert"]["needs"] == ["ok", "arm64-fails"]
    assert jobs["assert"]["permissions"] == {"contents": "read"}
    assert jobs["assert"]["timeout-minutes"] == 5
    script = jobs["assert"]["steps"][0]["run"]
    assert "^sha256:[0-9a-f]{64}$" in script
    assert jobs["assert"]["steps"][0]["env"]["DIGEST"] == (
        "${{ needs.ok.outputs.digest }}"
    )
    assert not EXPRESSION.search(script)


def test_fixtures_pin_the_base_image_and_only_arm64_can_fail() -> None:
    ok = (FIXTURES / "ok/Dockerfile").read_text(encoding="utf-8").splitlines()
    assert ok[0] == BASE_IMAGE and "RUN uname -m > /arch" in ok
    failing = (FIXTURES / "arm64-fails/Dockerfile").read_text(encoding="utf-8")
    assert failing.splitlines()[0] == BASE_IMAGE
    run = 'RUN if [ "$(uname -m)" = aarch64 ]; then sleep 20; exit 1; fi'
    assert run in failing.splitlines()
    for name in ("ok", "arm64-fails"):
        lines = (FIXTURES / name / "Dockerfile").read_text().splitlines()
        assert lines[-2:] == ["USER 65534", "HEALTHCHECK NONE"]


# --- behaviour of the resolve step ------------------------------------------------


def run_resolve(tmp_path: Path, **overrides: str) -> tuple[int, dict[str, str]]:
    env = {
        "INPUT_TARGET": "ghcr",
        "INPUT_EXPECT_FAILURE": "false",
        "INPUT_CONTEXT": ".",
        "INPUT_DOCKERFILE": "Dockerfile",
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


def run_confine(workspace: Path, context: str, dockerfile: str = "Dockerfile") -> int:
    bash = shutil.which("bash")
    assert bash is not None
    result = subprocess.run(  # nosec B603
        [bash, "--noprofile", "--norc", "-c", step("Confine the build context")["run"]],
        env={
            "PATH": os.environ["PATH"],
            "GITHUB_WORKSPACE": str(workspace),
            "CONTEXT": context,
            "DOCKERFILE": dockerfile,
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
    }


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
