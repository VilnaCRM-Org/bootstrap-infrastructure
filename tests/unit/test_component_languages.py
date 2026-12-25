"""Tests of the language table and the component page (S4.7, NFR-31, NFR-32)."""

from __future__ import annotations

import copy
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _component_languages as cl  # noqa: E402

TABLE: dict[str, Any] = yaml.safe_load(
    (ROOT / "charts/vilna-platform/licences.yaml").read_text(encoding="utf-8")
)
VERSIONS: dict[str, Any] = yaml.safe_load(
    (ROOT / "platform/versions.yaml").read_text(encoding="utf-8")
)
REDIS = "ecr-public.aws.com/docker/library/redis"


@pytest.fixture
def table() -> dict[str, Any]:
    return copy.deepcopy(TABLE)


def add(table: dict[str, Any], name: str, language: str) -> None:
    table["images"][name] = {"licence": "MIT", "bundle": True}
    table["languages"].setdefault(language, []).append(name)


def test_every_component_has_a_language_and_every_other_one_a_reason() -> None:
    assert cl.problems(TABLE) == []


def test_the_committed_page_is_current() -> None:
    page = (ROOT / cl.PAGE).read_text(encoding="utf-8")
    assert page == cl.page(TABLE, VERSIONS)
    assert "| `docker.io/traefik` | Go | - |" in page


def test_another_language_needs_a_recorded_reason(table: dict[str, Any]) -> None:
    add(table, "docker.io/example/tool", "Java")
    (found,) = cl.problems(table)
    assert found.startswith("docker.io/example/tool is Java: only Go and Rust pass")
    table["language_exceptions"]["docker.io/example/tool"] = " "
    assert len(cl.problems(table)) == 1
    table["language_exceptions"]["docker.io/example/tool"] = "Nothing else does it"
    assert cl.problems(table) == []


@pytest.mark.parametrize("name", sorted(cl.ACCEPTED))
def test_the_accepted_programs_need_no_reason(table: dict[str, Any], name: str) -> None:
    add(table, f"docker.io/example/{name}", "C")
    assert cl.problems(table) == []


def test_the_table_and_the_images_must_agree(table: dict[str, Any]) -> None:
    table["languages"]["Go"].remove("docker.io/traefik")
    table["languages"]["Rust"] += ["docker.io/gone", REDIS]
    table["language_exceptions"]["docker.io/grafana/k6"] = "not needed"
    found = "\n".join(cl.problems(table))
    assert "languages: docker.io/traefik has no language" in found
    assert "languages: docker.io/gone is not in images" in found
    assert f"languages: {REDIS} is listed twice" in found
    assert "language_exceptions: docker.io/grafana/k6 needs none" in found


def test_a_table_without_exceptions_is_read(table: dict[str, Any]) -> None:
    del table["language_exceptions"]
    assert len(cl.problems(table)) == 3
    assert "| Python | - |" in cl.page(table, VERSIONS)
