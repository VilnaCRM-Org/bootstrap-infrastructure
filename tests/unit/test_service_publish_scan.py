"""The vulnerability gate of the reusable service-publish workflow (S6.7)."""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess  # nosec B404
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/service-publish.yml"
FIXTURE = ROOT / "tests/fixtures/service-publish/critical-finding"
SCAN = "Refuse critical vulnerabilities"
AFTER = (
    "Sign and attest the image",
    "Verify the image signatures and attestations",
    "Push the chart",
    "Sign and verify the chart",
    "Tag the image and the chart with the source commit",
)
# A stand-in for Trivy: it records its arguments and answers from files.
TRIVY = """#!/usr/bin/env bash
echo "$PWD: $*" >> "$RUNNER_TEMP/calls"
[[ "$1" == image ]] || exit 0
if [[ -s "$RUNNER_TEMP/broken" ]]; then
  sed -i 1d "$RUNNER_TEMP/broken"
  exit 1
fi
while [[ $# -gt 0 ]]; do
  case "$1" in
    --output) output="$2" ;;
    --platform) platform="${2#linux/}" ;;
  esac
  shift
done
cp "$RUNNER_TEMP/report-$platform" "$output"
"""


def steps() -> list[dict[str, Any]]:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    found: list[dict[str, Any]] = workflow["jobs"]["publish"]["steps"]
    return found


def report(*severities: str) -> str:
    found = [{"Severity": severity} for severity in severities]
    return json.dumps({"Results": [{"Vulnerabilities": found}, {"Target": "clean"}]})


class Run:
    """The directories of one run of the step."""

    def __init__(self, tmp_path: Path) -> None:
        self.temp = tmp_path / "temp"
        self.workspace = tmp_path / "workspace"
        self.bin = tmp_path / "bin"
        for path in (self.temp, self.workspace, self.bin):
            path.mkdir()
        self.tool("trivy", TRIVY)
        self.tool("retry-pause", "#!/usr/bin/env bash\nexit 0\n")
        for platform in ("amd64", "arm64"):
            self.report(platform)

    def tool(self, name: str, text: str) -> None:
        path = self.bin / name
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)

    def report(self, platform: str, *severities: str) -> None:
        path = self.temp / f"report-{platform}"
        path.write_text(report(*severities), encoding="utf-8")

    def exceptions(self, *entries: dict[str, Any]) -> None:
        text = yaml.safe_dump({"vulnerabilities": list(entries)})
        (self.workspace / ".trivyignore.yaml").write_text(text, encoding="utf-8")

    def __call__(self, expect: str = "false") -> tuple[int, str, str]:
        (script,) = [item["run"] for item in steps() if item["name"] == SCAN]
        output = self.temp / "output"
        output.write_text("", encoding="utf-8")
        bash = shutil.which("bash")
        assert bash
        env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "RUNNER_TEMP": str(self.temp),
            "GITHUB_WORKSPACE": str(self.workspace),
            "GITHUB_OUTPUT": str(output),
            "IMAGE": "localhost:5000/x",
            "DIGEST": "sha256:" + "a" * 64,
            "EXPECT_CRITICAL": expect,
        }
        done = subprocess.run(  # nosec B603
            [bash, "--noprofile", "--norc", "-c", script],
            env=env,
            cwd=self.workspace,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        return done.returncode, done.stdout + done.stderr, output.read_text()


@pytest.fixture
def run(tmp_path: Path) -> Run:
    return Run(tmp_path)


def exception(**changes: Any) -> dict[str, Any]:
    end = dt.datetime.now(dt.timezone.utc).date() + dt.timedelta(days=30)
    base = {
        "id": "CVE-2026-12345",
        "statement": "The vulnerable parser is never reached here.",
        "expired_at": end,
    }
    return {**base, **changes}


def test_nothing_is_signed_without_a_clean_scan() -> None:
    names = [item["name"] for item in steps()]
    for name in AFTER:
        (item,) = [entry for entry in steps() if entry["name"] == name]
        assert "steps.scan.outputs.clean == 'true'" in item["if"], name
        assert names.index(SCAN) < names.index(name)
    later = [entry for entry in steps()[names.index(SCAN) + 1 :] if "if" in entry]
    assert {entry["name"] for entry in later if "clean" in entry["if"]} == set(AFTER)


def test_a_clean_image_passes_on_both_platforms(run: Run) -> None:
    code, _text, output = run()
    assert (code, output) == (0, "clean=true\n")
    calls = (run.temp / "calls").read_text(encoding="utf-8")
    assert calls.count(" image --image-src remote --platform linux/") == 2
    assert f"localhost:5000/x@sha256:{'a' * 64}" in calls
    # Settings of the repository under test must not reach Trivy.
    assert all(
        line.startswith(f"{run.temp}/trivy/cwd: ") for line in calls.splitlines()
    )


@pytest.mark.parametrize("platform", ["amd64", "arm64"])
def test_a_critical_finding_on_one_platform_stops_the_publish(
    run: Run, platform: str
) -> None:
    run.report(platform, "CRITICAL")
    code, text, output = run()
    assert (code, output) == (1, "")
    assert "::error::1 critical vulnerabilities" in text


def test_other_severities_do_not_stop_the_publish(run: Run) -> None:
    run.report("amd64", "HIGH", "LOW")
    assert run()[0] == 0


def test_a_scan_that_fails_once_is_repeated(run: Run) -> None:
    (run.temp / "broken").write_text("1\n", encoding="utf-8")
    code, text, output = run()
    assert (code, output) == (0, "clean=true\n")
    assert "::warning::the vulnerability scan did not run" in text


def test_a_scan_that_never_runs_fails_closed(run: Run) -> None:
    (run.temp / "broken").write_text("1\n" * 9, encoding="utf-8")
    code, text, output = run()
    assert (code, output) == (1, "")
    assert "the vulnerability scan of linux/amd64 did not run" in text


def test_the_self_test_mode_needs_a_finding_and_never_says_clean(run: Run) -> None:
    assert run("true")[0] == 1
    run.report("arm64", "CRITICAL")
    code, text, output = run("true")
    assert (code, output) == (0, "")
    assert "nothing is signed" in text


def test_a_reviewed_exception_reaches_trivy(run: Run) -> None:
    run.exceptions(exception())
    assert run()[0] == 0
    passed = (run.temp / "trivy/exceptions.yaml").read_text(encoding="utf-8")
    assert yaml.safe_load(passed)["vulnerabilities"][0]["id"] == "CVE-2026-12345"


TODAY = dt.datetime.now(dt.timezone.utc).date()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"id": "CVE-*"}, "must name one CVE"),
        ({"statement": "no"}, "must say why"),
        ({"statement": None}, "must say why"),
        ({"expired_at": "never"}, "must be a date"),
        ({"expired_at": TODAY - dt.timedelta(days=1)}, "in the next 90 days"),
        ({"expired_at": TODAY + dt.timedelta(days=120)}, "in the next 90 days"),
        ({"paths": ["usr"]}, "exactly id, statement and expired_at"),
    ],
)
def test_an_exception_without_a_review_is_refused(
    run: Run, change: dict[str, Any], message: str
) -> None:
    run.exceptions(exception(**change))
    code, text, output = run()
    assert (code, output) == (1, "")
    assert message in text


@pytest.mark.parametrize(
    "text", ["{", "[]", "misconfigurations: []", "vulnerabilities: x"]
)
def test_an_unreadable_exception_file_is_refused(run: Run, text: str) -> None:
    (run.workspace / ".trivyignore.yaml").write_text(text, encoding="utf-8")
    assert run()[0] == 1


def test_a_linked_exception_file_is_refused(run: Run, tmp_path: Path) -> None:
    (run.workspace / ".trivyignore.yaml").symlink_to(tmp_path / "elsewhere")
    assert run()[0] == 1


def test_the_fixture_only_names_a_vulnerable_package() -> None:
    package = json.loads((FIXTURE / "package.json").read_text(encoding="utf-8"))
    assert (package["name"], package["version"]) == ("minimist", "1.2.5")
    assert sorted(path.name for path in FIXTURE.iterdir()) == [
        "Dockerfile",
        "package.json",
    ]
