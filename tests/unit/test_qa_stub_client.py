"""Tests of the stub QA client: dry by default, and only the documented hooks."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "stub_client", ROOT / "tests/k3d/qa-hooks/stub_client.py"
)
assert SPEC and SPEC.loader
stub = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(stub)


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Record every command; GitHub answers with ``stub.answer``."""
    seen: list[list[str]] = []

    def run(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        seen.append(command)
        code, text = stub.answer
        return subprocess.CompletedProcess(command, code, "", text)

    monkeypatch.setattr(stub, "answer", (0, ""), raising=False)
    monkeypatch.setattr(stub.subprocess, "run", run)
    return seen


def test_nothing_is_sent_without_live(
    calls: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(stub.urllib.request, "build_opener", None)
    payload = tmp_path / "finding.json"
    payload.write_text('{"a": "$(id)"}')
    assert stub.main(["finding", str(payload)]) == 0
    assert stub.main(["kill", "website", "hero", "test", "drill"]) == 0
    assert stub.main(["denied", "promote.yml"]) == 0
    assert (
        stub.main(["variant", "https://vilnacrmtest.com/", "hero=b", "--expect", "New"])
        == 0
    )
    assert calls == []
    finding, kill, denied, _ = capsys.readouterr().out.splitlines()
    hooks = "repos/VilnaCRM-Org/qa-hooks/actions/workflows/"
    assert json.loads(finding)[4:] == [
        f"{hooks}qa-finding.yml/dispatches",
        "-f",
        "ref=main",
        "-f",
        'inputs[payload]={"a": "$(id)"}',
    ]
    assert json.loads(kill)[4] == f"{hooks}flag-kill.yml/dispatches"
    # A dispatch that is not denied must not start a promotion either.
    assert f"ref={stub.NO_REF}" in json.loads(denied)


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        ((1, "gh: Resource not accessible by integration (HTTP 403)"), 0),
        ((1, "gh: No ref found for: qa-hooks-refusal-test (HTTP 422)"), 1),
        ((0, ""), 1),
    ],
)
def test_only_a_403_counts_as_denied(
    calls: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
    answer: tuple[int, str],
    code: int,
) -> None:
    monkeypatch.setattr(stub, "answer", answer)
    assert stub.main(["--live", "denied", "service-rollback.yml"]) == code
    assert len(calls) == 1


@pytest.mark.parametrize(
    "url",
    ["https://example.com/", "http://vilnacrm.com/", "https://notvilnacrm.com/"],
)
def test_the_token_goes_only_to_own_hosts(url: str) -> None:
    # Without the refusal this would fail for the missing QA_SHADOW_TOKEN.
    assert stub.main(["--live", "variant", url, "hero=b", "--expect", "New"]) == 1
