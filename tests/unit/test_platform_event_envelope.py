"""Tests of scripts/platform_event_envelope.py (S5.2)."""

from __future__ import annotations

import copy
import importlib
import json
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
pe = importlib.import_module("platform_event_envelope")
SCHEMA = ROOT / pe.CONTRACT / "v1.schema.json"


def load() -> dict[str, Any]:
    return json.loads(SCHEMA.read_text(encoding="utf-8"))


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / pe.CONTRACT, tmp_path / pe.CONTRACT)
    return tmp_path


def write(root: Path, schema: dict[str, Any], name: str = "v1.schema.json") -> None:
    (root / pe.CONTRACT / name).write_text(json.dumps(schema), encoding="utf-8")


def test_the_committed_contract_passes() -> None:
    assert pe.main([]) == 0
    assert pe.main(["--root", str(ROOT), "--base-root", str(ROOT)]) == 0


def test_a_base_without_the_contract_allows_the_first_version(tmp_path: Path) -> None:
    assert pe.main(["--base-root", str(tmp_path)]) == 0


def test_additive_changes_pass(tree: Path) -> None:
    schema = load()
    schema["description"] = "Another text."
    schema["properties"]["traceId"] = {"type": "string"}
    schema["properties"]["type"]["maxLength"] = 200
    write(tree, schema)
    assert pe.check(tree, ROOT) == []


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (lambda s: s["required"].append("userId"), "the envelope: required changed"),
        (lambda s: s["required"].remove("id"), "the envelope: required changed"),
        (lambda s: s["properties"].pop("userId"), "userId: the member is gone"),
        (
            lambda s: s["properties"]["data"].update(type="array"),
            "data: type changed",
        ),
        (
            lambda s: s["properties"]["type"].update(maxLength=64),
            "type: maxLength changed",
        ),
        (
            lambda s: s["properties"]["type"].pop("maxLength"),
            "type: maxLength changed",
        ),
        (
            lambda s: s.update(additionalProperties=False),
            "the envelope: additionalProperties changed",
        ),
    ],
)
def test_breaking_changes_fail(change: Any, problem: str) -> None:
    schema = copy.deepcopy(load())
    change(schema)
    assert list(pe.breaking_changes(load(), schema)) == [problem]


def test_the_cli_reports_a_breaking_change(tree: Path, capsys: Any) -> None:
    schema = load()
    schema["properties"].pop("projectId")
    write(tree, schema)
    assert pe.main(["--root", str(tree), "--base-root", str(ROOT)]) == 1
    assert "breaking change: projectId: the member is gone" in capsys.readouterr().err


def test_a_released_schema_stays(tree: Path) -> None:
    (tree / pe.CONTRACT / "v1.schema.json").unlink()
    write(tree, load(), "v2.schema.json")
    assert pe.check(tree, ROOT) == ["v1.schema.json: a released schema is gone"]


def test_wrong_answers_on_examples_are_reported(tree: Path) -> None:
    schema = load()
    schema["properties"]["data"] = {}
    schema["required"].append("traceId")
    write(tree, schema)
    problems = pe.check(tree, None)
    assert any("examples/valid/notification.json is refused" in p for p in problems)
    schema["required"].remove("traceId")
    write(tree, schema)
    assert sorted(pe.check(tree, None)) == [
        "v1.schema.json: examples/invalid/data-is-a-list.json is accepted",
        "v1.schema.json: examples/invalid/email-in-data.json is accepted",
    ]
    shutil.rmtree(tree / pe.CONTRACT / "examples/valid")
    assert "v1.schema.json: examples/valid is empty" in pe.check(tree, None)


def test_a_missing_or_broken_schema_is_reported(tree: Path) -> None:
    write(tree, {"type": 5})
    assert "not a JSON schema" in pe.check(tree, None)[0]
    (tree / pe.CONTRACT / "v1.schema.json").unlink()
    assert pe.check(tree, None) == [f"{pe.CONTRACT} has no v<n>.schema.json"]
