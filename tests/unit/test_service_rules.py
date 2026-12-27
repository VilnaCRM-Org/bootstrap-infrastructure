"""Tests of the rules for service repositories (S7.13, S23.5) and their workflows."""

from __future__ import annotations

import importlib
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_platform_tree_support import ROOT

ts = importlib.import_module("template_sync_rules")
sdk = importlib.import_module("cloud_sdk_gate")

OWN = (
    "deploy/chart/values-test.yaml",
    "deploy/chart/release.yaml",
    "deploy/chart/sealed/db.yaml",
    "values-prod.yaml",
)


def git(root: Path, *argv: str) -> str:
    base = {key: os.environ[key] for key in ("PATH",)}
    env = base | {"HOME": str(root), "GIT_CONFIG_NOSYSTEM": "1"}
    names = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    done = subprocess.run(
        ["git", "-C", str(root), *names, *argv],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return done.stdout.strip()


def write(root: Path, text: str, *names: str) -> None:
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


@pytest.fixture
def service(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q", "-b", "main")
    write(tmp_path, "service", *OWN, "deploy/chart/Chart.yaml")
    rules = (ROOT / ts.RULES_FILE).read_text(encoding="utf-8")
    write(tmp_path, rules, ts.RULES_FILE)
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "service")
    git(tmp_path, "checkout", "-qb", "sync")
    return tmp_path


def commit_like_the_action(root: Path) -> None:
    """The steps of actions-template-sync 8ec19a5 after its pull."""
    git(root, "add", ".")
    lines = (root / ts.RULES_FILE).read_text(encoding="utf-8").splitlines()
    rules = [line for line in lines if line and not line.startswith("#")]
    git(root, "reset", "-q", "--", *rules)
    git(root, "clean", "-dfq")
    git(root, "checkout", "--", ".")
    git(root, "commit", "-qm", "sync")


def pull_request(root: Path) -> int:
    argv = ["--root", str(root), "pull-request", "--base", "main", "--head", "sync"]
    return ts.main(argv)


def test_the_rules_keep_the_files_of_the_service(service: Path) -> None:
    write(service, "template", *OWN, "deploy/chart/Chart.yaml", "a/values-new.yaml")
    commit_like_the_action(service)
    assert git(service, "diff", "--name-only", "main") == "deploy/chart/Chart.yaml"
    assert pull_request(service) == 0


@pytest.mark.parametrize("name", [*OWN, ts.RULES_FILE])
def test_a_sync_with_a_file_of_the_service_fails(
    service: Path, name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    text = (service / name).read_text(encoding="utf-8")
    write(service, f"{text}\n# template", name)
    git(service, "commit", "-qam", "sync")
    assert pull_request(service) == 1
    assert f"the sync must not change {name}" in capsys.readouterr().out


def test_a_rename_does_not_hide_a_file(service: Path) -> None:
    git(service, "mv", OWN[1], "deploy/chart/other.yaml")
    git(service, "commit", "-qm", "sync")
    assert pull_request(service) == 1


def test_an_unknown_commit_is_an_error(service: Path) -> None:
    argv = ["--root", str(service), "pull-request", "--base", "none", "--head", "sync"]
    assert ts.main(argv) == 1


def test_the_rules_must_be_there(tmp_path: Path) -> None:
    assert ts.main(["--root", str(tmp_path), "rules"]) == 1
    write(tmp_path, "values-*.yaml\nrelease.yaml\nsealed/\n", ts.RULES_FILE)
    assert ts.main(["--root", str(tmp_path), "rules"]) == 1
    write(tmp_path, "\n".join(ts.RULES), ts.RULES_FILE)
    assert ts.main(["--root", str(tmp_path), "rules"]) == 0
    write(tmp_path, "", f".github/{ts.RULES_FILE}")
    assert ts.main(["--root", str(tmp_path), "rules"]) == 1


def test_this_repository_has_the_rules() -> None:
    assert ts.main(["--root", str(ROOT), "rules"]) == 0


COMPOSER = """{"packages": [{"name": "monolog/monolog",
 "require-dev": {"aws/aws-sdk-php": "^3"}, "suggest": {"aws/aws-sdk-php": "x"}}%s]}"""
PNPM = "packages:\n  '%s@3.0.0(x@1)': {}\n  /left-pad/1.0.0: {}\n  /old@1.0.0: {}\n"
# pnpm 12 writes two documents into one file.
PNPM_12 = f"---\n{PNPM}\n---\n{PNPM}"
UV = '[[package]]\nname = "aiobotocore"\n'
CARGO = (
    '[target.x.dependencies]\ns3 = {package = "aws-sdk-s3", version = "1"}\na = "1"\n'
)
POETRY = '[tool.poetry.group.dev.dependencies]\nBoto3 = "1"\n'
SETUP = 'setup(install_requires=["x", "boto3>=1"])  # "botocore"'


@pytest.mark.parametrize(
    ("name", "text", "package"),
    [
        ("package.json", '{"dependencies": {"@aws-sdk/x": "3"}}', "@aws-sdk/x"),
        ("package.json", '{"devDependencies": {"s": "npm:aws-sdk@2"}}', "aws-sdk"),
        ("package.json", '{"dependencies": {"s": "npm:aws-sdk"}}', "aws-sdk"),
        (
            "npm-shrinkwrap.json",
            '{"packages": {"": {}, "node_modules/a/node_modules/aws-sdk": {}}}',
            "aws-sdk",
        ),
        (
            "package-lock.json",
            '{"dependencies": {"a": {"dependencies": {"aws-sdk": {}}}}}',
            "aws-sdk",
        ),
        ("bun.lock", '{"packages": {"a": ["aws-sdk@2.0.0", ""],}}', "aws-sdk"),
        ("bun.lock", '{"packages": {"a": ["@aws-sdk/x@2.0", ""],}}', "@aws-sdk/x"),
        ("pnpm-lock.yaml", PNPM % "@aws-sdk/x", "@aws-sdk/x"),
        ("pnpm-lock.yaml", PNPM_12 % ("pnpm", "@aws-sdk/x"), "@aws-sdk/x"),
        ("pnpm-lock.yaml", PNPM_12 % ("@aws-sdk/x", "k6"), "@aws-sdk/x"),
        ("yarn.lock", '# v1\n\n"@aws-sdk/x@^3", "@aws-sdk/x@^4":\n', "@aws-sdk/x"),
        ("yarn.lock", '"s3@npm:aws-sdk@2":\n  version: 2\n', "aws-sdk"),
        ("composer.json", '{"require": {"AWS/aws-sdk-php": "3"}}', "aws/aws-sdk-php"),
        (
            "composer.lock",
            COMPOSER % ', {"name": "async-aws/s3"}',
            "async-aws/s3",
        ),
        ("Cargo.toml", CARGO, "aws-sdk-s3"),
        ("Cargo.lock", '[[package]]\nname = "aws-config"\n', "aws-config"),
        (
            "go.mod",
            "require github.com/aws/aws-sdk-go-v2 v1.0.0",
            "github.com/aws/aws-sdk-go-v2",
        ),
        ("api/requirements-dev.txt", "Boto3==1.0", "boto3"),
        ("requirements/prod.txt", "boto3[crt]>=1", "boto3"),
        ("uv.lock", UV, "aiobotocore"),
        ("pyproject.toml", '[project]\ndependencies = ["boto3>1"]\n', "boto3"),
        ("pyproject.toml", '[dependency-groups]\na = ["boto3", {b = 1}]', "boto3"),
        ("pyproject.toml", POETRY, "boto3"),
        ("Pipfile", '[packages]\nboto3 = "*"\n', "boto3"),
        ("Pipfile.lock", '{"default": {"boto3": {}}}', "boto3"),
        ("setup.py", SETUP, "boto3"),
        ("setup.cfg", "install_requires =\n  boto3\n", "boto3"),
        ("setup.cfg", "install_requires = boto3>=1\n", "boto3"),
        ("requirements.txt", "git+https://github.com/boto/boto3@1.0\n", "boto3"),
        ("requirements.txt", "-e git+ssh://git@x/b/boto3.git#egg=y\n", "boto3"),
        ("pyproject.toml", '[tool.uv]\ndev-dependencies = ["boto3"]\n', "boto3"),
        ("pyproject.toml", '[tool.pdm.dev-dependencies]\na = ["boto3"]\n', "boto3"),
    ],
)
def test_the_sdk_of_aws_is_refused(
    service: Path, name: str, text: str, package: str
) -> None:
    write(service, text, name)
    git(service, "add", ".")
    found = list(sdk.findings(service, sdk.tracked(service)))
    assert found == [f"{name}: {package} belongs to the SDK of AWS"]
    assert sdk.main(["--root", str(service)]) == 1


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("package.json", '{"dependencies": {"laws": "1", "aws4fetch": "1"}}'),
        # What an installed package suggests or tests with is not installed.
        ("composer.lock", COMPOSER % ""),
        (
            "package-lock.json",
            '{"packages": {"node_modules/a": {"peerDependencies": {"aws-sdk": "2"},'
            ' "peerDependenciesMeta": {"aws-sdk": {"optional": true}}}}}',
        ),
        ("pnpm-lock.yaml", PNPM % "k6"),
        ("pnpm-lock.yaml", PNPM_12 % ("pnpm", "k6")),
        ("pnpm-lock.yaml", f"---\n---\n{PNPM % 'k6'}"),
        ("go.mod", "module x // github.com/aws/aws-sdk-go\n"),
        ("requirements.txt", "minio\n# boto3\n"),
    ],
)
def test_other_packages_pass(service: Path, name: str, text: str) -> None:
    write(service, text, name)
    git(service, "add", ".")
    assert sdk.main(["--root", str(service)]) == 0


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("package.json", "{"),
        ("pnpm-lock.yaml", "packages: {"),
        ("pnpm-lock.yaml", f"---\n{PNPM % 'k6'}\n---\npackages: {{"),
        ("pnpm-lock.yaml", f"---\n{PNPM % 'k6'}\n---\nno map"),
    ],
)
def test_a_file_that_cannot_be_read_does_not_pass(
    service: Path, name: str, text: str
) -> None:
    write(service, text, name)
    git(service, "add", ".")
    assert "cannot be read" in next(sdk.findings(service, [name]))
    assert sdk.main(["--root", str(service)]) == 1


def test_the_gate_must_check_something(service: Path, tmp_path: Path) -> None:
    assert sdk.main(["--root", str(service)]) == 1
    assert sdk.main(["--root", str(tmp_path / "none")]) == 1


def workflow(name: str) -> dict[Any, Any]:
    path = ROOT / ".github/workflows" / name
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_the_service_workflow_takes_the_checks_from_main() -> None:
    document = workflow("service-rules.yml")
    assert list(document[True]) == ["workflow_call"]
    assert document["permissions"] == {}
    job = document["jobs"]["rules"]
    assert job["permissions"] == {"contents": "read"}
    checkouts = [step["with"] for step in job["steps"] if "uses" in step]
    assert checkouts[0]["ref"] == "refs/heads/main"
    assert all(step["persist-credentials"] is False for step in checkouts)
    runs = [step["run"] for step in job["steps"] if "run" in step]
    assert all(run.startswith("python3 -I bootstrap/scripts/") for run in runs)


def test_platform_ci_has_no_right_and_skips_drafts() -> None:
    document = workflow("platform-ci.yml")
    assert list(document[True]) == ["pull_request"]
    assert document["permissions"] == {}
    jobs = document["jobs"]
    assert "draft" in jobs["bundle"]["if"]
    assert jobs["install"]["needs"] == "bundle"
    for job in jobs.values():
        assert job["permissions"] == {"contents": "read"}
    assert "secrets." not in str(document)


def test_a_release_has_the_bundle_the_licences_and_the_sbom() -> None:
    jobs = workflow("autorelease.yml")["jobs"]
    assert jobs["bundle"]["permissions"] == {"contents": "read"}
    assert "secrets." not in str(jobs["bundle"])
    assert jobs["build"]["needs"] == "bundle"
    paths = jobs["bundle"]["steps"][-1]["with"]["path"]
    for name in ("vilna-platform-bundle-*.tar.gz", "licences.md", "SHA256SUMS"):
        assert name in paths
    steps = {step.get("id"): step for step in jobs["build"]["steps"]}
    # A bundle of one commit must not become the release of another one.
    assert "git rev-parse HEAD" in steps["tip"]["run"]
    assert steps["changelog"]["if"] == "${{ steps.tip.outputs.same == 'true' }}"
    assert steps["changelog"]["with"]["skip-git-pull"] == "true"
    # The changelog step pushes the tag. A failed download after it would leave a tag
    # that never gets a release.
    order = [step["name"] for step in jobs["build"]["steps"]]
    download = order.index("Get the files of the release")
    assert download < order.index("Conventional Changelog Action")
    assert jobs["build"]["steps"][download]["if"] == steps["changelog"]["if"]
    assert '--commit "$GITHUB_SHA"' in jobs["bundle"]["steps"][-2]["run"]
    release = jobs["build"]["steps"][-1]["with"]
    assert release["files"].endswith("/release-files/*")
    assert release["fail_on_unmatched_files"] is True
