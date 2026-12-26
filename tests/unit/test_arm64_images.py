"""Tests of the arm64 check of our base images (S24.1, FR-39, NFR-25)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import arm64_images as arm  # noqa: E402

IMAGE = f"docker.io/a/b:1@sha256:{'a' * 64}"
BOTH = ("amd64", "arm64")


def repo(tmp_path: Path, text: str) -> Path:
    path = tmp_path / arm.FIXTURES / "web/Dockerfile"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return tmp_path


def registry(*names: str, code: int = 0, text: str | None = None) -> Any:
    entries = [{"platform": {"os": "linux", "architecture": name}} for name in names]
    body = json.dumps({"manifests": entries}) if text is None else text

    def run(argv: list[str], **_: Any) -> Any:
        assert argv[:3] == ["docker", "buildx", "imagetools"] and argv[-1] == IMAGE
        return SimpleNamespace(returncode=code, stdout=body, stderr="not found")

    return run


def test_only_images_of_a_registry_are_asked() -> None:
    text = f"FROM {IMAGE} AS base\nfrom base as smoke\nFROM scratch\n"
    text += "FROM --platform=$P x\n"
    assert arm.external(text) == [IMAGE, "x"]


def test_an_image_without_arm64_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = repo(tmp_path, f"FROM {IMAGE}\n")
    assert arm.main(["--root", str(root)], registry(*BOTH)) == 0
    assert arm.main(["--root", str(root)], registry("amd64")) == 1
    assert f"web: {IMAGE} has no build for linux/arm64" in capsys.readouterr().err
    assert "linux/amd64 and linux/arm64" in arm.check(root, registry(text="{}"))[0]


def test_an_image_without_a_digest_is_refused(tmp_path: Path) -> None:
    found = arm.check(repo(tmp_path, "FROM docker.io/a/b:1\n"), registry())
    assert found == ["web: docker.io/a/b:1 has no digest"]


@pytest.mark.parametrize("text", ["no json", "[]", '{"manifests": [{}]}'])
def test_an_answer_that_is_no_manifest_is_a_problem(tmp_path: Path, text: str) -> None:
    found = arm.check(repo(tmp_path, f"FROM {IMAGE}\n"), registry(text=text))
    assert found == [f"web: {IMAGE}: the manifest cannot be read"]


def test_a_registry_that_does_not_answer_is_a_problem(tmp_path: Path) -> None:
    root = repo(tmp_path, f"FROM {IMAGE}\n")
    assert arm.check(root, registry(code=1)) == [f"web: {IMAGE}: not found"]

    def missing(argv: list[str], **_: Any) -> Any:
        raise FileNotFoundError(argv[0])

    assert arm.check(root, missing) == [f"web: {IMAGE}: FileNotFoundError"]
    assert arm.check(tmp_path / "empty") == [f"{arm.FIXTURES} has no Dockerfile"]


def test_the_workflow_starts_every_base_image_on_arm64_without_emulation() -> None:
    folders = sorted(path.parent.name for path in (ROOT / arm.FIXTURES).glob("*/*"))
    text = (ROOT / ".github/workflows/arm64-images.yml").read_text(encoding="utf-8")
    jobs = yaml.safe_load(text)["jobs"]
    smoke = jobs["smoke"]
    assert smoke["strategy"]["matrix"]["image"] == folders
    assert smoke["runs-on"] == "ubuntu-24.04-arm" and "qemu" not in text.lower()
    assert smoke["needs"] == "manifests" and "secrets." not in text
    for folder in folders:
        dockerfile = (ROOT / arm.FIXTURES / folder / "Dockerfile").read_text()
        assert " AS smoke\n" in dockerfile
        assert all(arm.PINNED.fullmatch(image) for image in arm.external(dockerfile))
