#!/usr/bin/env python3
"""Run the library packaging step of service-publish with the real helm (S7.11).

It extracts the run script of the workflow step "Package the chart" and runs it
with bash, the real ``helm`` on PATH and a small real library chart
(tests/fixtures/service-publish/library) that it pushes first to a plain-HTTP OCI
registry at ``SP_REGISTRY`` (default ``localhost:5000``; the self-test workflow
starts the pinned registry image there). ``cosign`` is a recording stub: the
keyless verification needs GitHub's OIDC, and the signature checks themselves are
covered by tests/unit/test_service_publish_workflow_contracts.py. The assertions
are about what the real tools produce: the library archive sits inside the
packaged chart, the build context stays clean, and a wrong recorded digest stops
the step.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess  # nosec B404
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/service-publish.yml"
LIBRARY = ROOT / "tests/fixtures/service-publish/library"
SERVICE = "svc"
IMAGE = f"localhost:5000/vilnacrm-org/{SERVICE}"
REGISTRY = os.environ.get("SP_REGISTRY", "localhost:5000")


def run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # nosec B603
        argv, capture_output=True, text=True, check=False, **kwargs
    )


def package_step() -> str:
    document = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = document["jobs"]["publish"]["steps"]
    return next(s["run"] for s in steps if s["name"] == "Package the chart")


def build_workspace(root: Path, digest: str) -> Path:
    chart = root / "workspace" / "chart"
    chart.mkdir(parents=True)
    dependency = {
        "name": "vilna-service",
        "version": "0.4.0",
        "repository": f"oci://{REGISTRY}/charts",
    }
    meta = {"apiVersion": "v2", "name": SERVICE, "version": "0.1.0"}
    meta |= {"type": "application", "dependencies": [dependency]}
    (chart / "Chart.yaml").write_text(yaml.safe_dump(meta), encoding="utf-8")
    (chart / "Chart.lock").write_text(
        yaml.safe_dump({"dependencies": [dependency]}), encoding="utf-8"
    )
    (chart / "vilna-service.digest").write_text(f"{digest}\n", encoding="utf-8")
    (chart / "templates").mkdir()
    (chart / "templates" / "all.yaml").write_text("# empty\n", encoding="utf-8")
    return chart.parent


def run_step(root: Path, workspace: Path, digest: str) -> tuple[int, str, Path]:
    bin_dir = root / "bin"
    bin_dir.mkdir(exist_ok=True)
    calls = root / "cosign-calls"
    stub = bin_dir / "cosign"
    stub.write_text(f'#!/bin/bash\necho "$@" >> "{calls}"\n', encoding="utf-8")
    stub.chmod(0o755)
    runner = root / f"runner-{digest[7:15]}"
    runner.mkdir()
    output = root / f"output-{digest[7:15]}"
    output.write_text("", encoding="utf-8")
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "HOME": str(root / "home"),
        "HELM_CACHE_HOME": str(root / "helm/cache"),
        "HELM_CONFIG_HOME": str(root / "helm/config"),
        "HELM_DATA_HOME": str(root / "helm/data"),
        "RUNNER_TEMP": str(runner),
        "GITHUB_OUTPUT": str(output),
        "CHART": "chart",
        "IMAGE": IMAGE,
        "LIBRARY_CHART": f"{REGISTRY}/charts/vilna-service",
        "LIBRARY_SIGNER": "https://example.invalid/library@refs/heads/main",
        "COSIGN_PUBLIC_KEY": "placeholder",
    }
    done = run(
        ["bash", "--noprofile", "--norc", "-c", package_step()], env=env, cwd=workspace
    )
    return done.returncode, done.stdout + done.stderr, output


def main() -> int:
    if shutil.which("helm") is None:
        print("helm is not on PATH", file=sys.stderr)
        return 2
    root = Path(tempfile.mkdtemp(prefix="sp-library-"))
    env = {**os.environ, "HOME": str(root / "home")}
    packed = run(["helm", "package", str(LIBRARY), "--destination", str(root)], env=env)
    assert packed.returncode == 0, packed.stderr
    pushed = run(
        [
            "helm",
            "push",
            str(root / "vilna-service-0.4.0.tgz"),
            f"oci://{REGISTRY}/charts",
            "--plain-http",
        ],
        env=env,
    )
    match = re.search(r"^Digest: (sha256:[0-9a-f]{64})$", pushed.stderr, re.MULTILINE)
    assert pushed.returncode == 0 and match, pushed.stderr
    digest = match.group(1)

    workspace = build_workspace(root, digest)
    code, text, output = run_step(root, workspace, digest)
    assert code == 0, text
    package = Path(
        dict(line.split("=", 1) for line in output.read_text().splitlines())[
            "chart_tgz"
        ]
    )
    with tarfile.open(package) as outer:
        names = outer.getnames()
        # helm package stores a packaged dependency expanded, not as a nested .tgz.
        for expected in (
            f"{SERVICE}/charts/vilna-service/Chart.yaml",
            f"{SERVICE}/charts/vilna-service/templates/_helpers.tpl",
        ):
            assert expected in names, names
        assert not any(name.endswith(".tgz") for name in names), names
        meta = outer.extractfile(f"{SERVICE}/charts/vilna-service/Chart.yaml")
        assert meta is not None
        library = yaml.safe_load(meta.read())
        assert (library["name"], library["type"], library["version"]) == (
            "vilna-service",
            "library",
            "0.4.0",
        )
    assert not (workspace / "chart" / "charts").exists(), (
        "the build context was changed"
    )
    calls = (root / "cosign-calls").read_text(encoding="utf-8")
    assert calls.count("verify") == 2 and digest in calls
    print(
        f"ok: the real library is inside {package.name} and the build context is clean"
    )

    wrong = "sha256:" + "0" * 64
    (workspace / "chart" / "vilna-service.digest").write_text(
        f"{wrong}\n", encoding="utf-8"
    )
    code, text, _ = run_step(root, workspace, wrong)
    assert code != 0 and "another digest than the recorded" in text, text
    print("ok: a wrong recorded digest stops the step")
    shutil.rmtree(root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
