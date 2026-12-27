"""Tests of scripts/platform_deploy_branches.py."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import platform_deploy_branches as branches  # noqa: E402


@pytest.fixture
def tenants(tmp_path: Path) -> Path:
    for name, deploy in (
        ("api-gateway", "{test: true, prod: true}"),
        ("off", "{test: true, prod: false}"),
        ("website", "{prod: true}"),
    ):
        text = f"tenant:\n  name: {name}\n  deploy: {deploy}\n"
        (tmp_path / f"{name}.yaml").write_text(text, "utf-8")
    (tmp_path / "new.yaml").write_text("tenant: {name: new}\n", "utf-8")
    return tmp_path


class Git:
    """Answers per repository, one after the other; the last one stays."""

    def __init__(self, **answers: list[Any]) -> None:
        self.answers = answers
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str], **options: Any) -> Any:
        assert options["check"] is False
        self.calls.append(argv)
        name = argv[3].rsplit("/", 1)[1].replace("-", "_")
        left = self.answers.get(name, [0])
        answer = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(returncode=answer, stderr="fatal: no network\n")


def test_every_service_of_prod_is_read(
    tenants: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git = Git()
    assert branches.main(git, tenants) == 0
    base = "https://github.com/VilnaCRM-Org/"
    assert [call[3] for call in git.calls] == [
        f"{base}api-gateway-service",
        f"{base}website",
    ]
    assert git.calls[0][4] == "refs/heads/deploy/prod"
    assert capsys.readouterr().out == "deploy/prod exists for: api-gateway, website\n"


def test_a_missing_branch_fails_at_once(
    tenants: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git = Git(website=[2])
    assert branches.main(git, tenants) == 1
    assert len(git.calls) == 2
    assert "website has deploy.prod: true, but" in capsys.readouterr().err


def test_a_network_error_is_tried_again(tenants: Path) -> None:
    slow = subprocess.TimeoutExpired("git", 30)
    assert branches.main(Git(website=[128, slow, 0]), tenants) == 0


@pytest.mark.parametrize(
    ("answer", "text"),
    [
        (128, "fatal: no network"),
        (subprocess.TimeoutExpired("git", 30), "no answer in 30 seconds"),
    ],
)
def test_an_unreadable_repository_fails(
    tenants: Path, capsys: pytest.CaptureFixture[str], answer: Any, text: str
) -> None:
    git = Git(website=[answer])
    assert branches.main(git, tenants) == 1
    assert len(git.calls) == 1 + branches.ATTEMPTS
    assert text in capsys.readouterr().err


def test_the_catalog_names_the_services_of_prod() -> None:
    assert "website" in branches.services_in_prod(ROOT / branches.TENANTS)
