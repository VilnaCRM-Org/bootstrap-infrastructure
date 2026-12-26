"""The cross-service suite against test (S36.3)."""

from __future__ import annotations

import io
import json
import sys
import urllib.error
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import cross_service_e2e as e2e  # noqa: E402

ENV = {
    "E2E_CLIENT_ID": "client",
    "E2E_CLIENT_SECRET": "client-secret-value",
    "E2E_NOTIFICATION_PATH": "/api/notifications?user={id}",
}


class Answer(io.BytesIO):
    """An answer of urllib."""


class Api:
    """The services of test; ``broken`` maps a path to its answers, in turn."""

    def __init__(self) -> None:
        self.users: dict[str, str] = {}
        self.calls: list[tuple[str, str, str | None]] = []
        self.broken: dict[str, list[Any]] = {}
        self.silent = 0

    def __call__(self, call: Any, timeout: float) -> Any:
        assert call.full_url.startswith(f"{e2e.API}/")
        path = call.full_url.removeprefix(e2e.API)
        self.calls.append((call.method, path, call.get_header("Authorization")))
        answers = self.broken.get(path.partition("?")[0])
        if answers:
            answer = answers.pop(0)
            if isinstance(answer, int):
                raise urllib.error.HTTPError(path, answer, "x", Message(), None)
            return Answer(answer)
        return Answer(json.dumps(self._answer(call.method, path, call.data)).encode())

    def _answer(self, method: str, path: str, data: bytes | None) -> Any:
        if (method, path) == ("POST", "/api/users"):
            number = f"user-{len(self.users)}"
            self.users[number] = json.loads(data or b"")["email"]
            return {"id": number}
        if path == "/api/oauth/token":
            assert json.loads(data or b"")["client_secret"] == "client-secret-value"
            return {"access_token": "token-value"}
        if path.startswith("/api/users/"):
            return {"email": self.users[path.rpartition("/")[2]]}
        if self.silent:
            self.silent -= 1
            return []
        return [{"user": path.rpartition("=")[2]}]


def suite(
    tmp_path: Path, api: Api, env: dict[str, str] | None = None
) -> tuple[int, str, list[float]]:
    pauses: list[float] = []
    path = tmp_path / "report.md"
    settings = ENV if env is None else env
    code = e2e.main(
        ["--report", str(path)], env=settings, opener=api, sleep=pauses.append
    )
    return code, path.read_text() if path.exists() else "", pauses


def test_every_step_passes_and_only_later_calls_carry_the_token(tmp_path: Path) -> None:
    api = Api()
    code, report, pauses = suite(tmp_path, api)
    assert (code, pauses) == (0, [])
    assert api.calls == [
        ("POST", "/api/users", None),
        ("POST", "/api/oauth/token", None),
        ("GET", "/api/users/user-0", "Bearer token-value"),
        ("GET", "/api/notifications?user=user-0", "Bearer token-value"),
    ]
    names = ("registration", "token", "gateway", "notification")
    assert [f"| {name} | 1 | ok |" in report for name in names] == [True] * 4
    for secret in ("token-value", "client-secret-value", "example.com"):
        assert secret not in report


def test_one_failed_attempt_is_tried_again(tmp_path: Path) -> None:
    api = Api()
    api.broken["/api/oauth/token"] = [503]
    code, report, pauses = suite(tmp_path, api)
    assert (code, pauses) == (0, [e2e.RETRY_PAUSE])
    assert "| token | 1 | HTTP 503 for POST /api/oauth/token |" in report
    assert "| token | 2 | ok |" in report


def test_a_step_that_fails_twice_ends_the_run_and_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    api = Api()
    api.broken["/api/users/user-0"] = [502, 500]
    code, report, _pauses = suite(tmp_path, api)
    assert code == 1
    assert "::error::the step gateway failed twice" in capsys.readouterr().err
    assert "| gateway | 1 | HTTP 502" in report and "| gateway | 2 | HTTP 500" in report
    assert "notification" not in report


@pytest.mark.parametrize(
    ("path", "answer", "text"),
    [
        ("/api/users", b"<html>", "the answer is no JSON"),
        ("/api/users", b'{"id": 5}', "the answer holds no id"),
        ("/api/users", b'{"id": "../x"}', "the answer holds no usable id"),
        ("/api/users", b"[]", "the answer holds no id"),
        ("/api/oauth/token", b'{"access_token": ""}', "holds no access_token"),
        ("/api/oauth/token", b'{"access_token": "a\\nb"}', "no usable access_token"),
        ("/api/users/user-0", b'{"email": "b@c"}', "returned another user"),
    ],
)
def test_a_wrong_answer_fails_the_step(
    tmp_path: Path, path: str, answer: bytes, text: str
) -> None:
    api = Api()
    api.broken[path] = [answer, answer]
    code, report, _pauses = suite(tmp_path, api)
    assert code == 1 and report.count(text) == 2


def test_the_notification_may_need_time(tmp_path: Path) -> None:
    api = Api()
    api.silent = 3
    api.broken["/api/notifications"] = [404]
    code, report, pauses = suite(tmp_path, api)
    assert (code, pauses) == (0, [e2e.POLL_PAUSE] * 4)
    assert "| notification | 1 | ok |" in report


def test_a_notification_that_never_comes_fails(tmp_path: Path) -> None:
    api = Api()
    api.silent = 1000
    code, report, _pauses = suite(tmp_path, api)
    assert code == 1 and report.count("no notification names the new user") == 2
    api = Api()
    api.broken["/api/notifications"] = [500, 500]
    assert suite(tmp_path, api)[0] == 1


@pytest.mark.parametrize(
    "path", ["", "//evil.test/{id}", "https://evil.test/{id}", "/api/x", "/{id}@x"]
)
def test_wrong_settings_send_no_request(
    tmp_path: Path, path: str, capsys: pytest.CaptureFixture[str]
) -> None:
    api = Api()
    code, report, _pauses = suite(tmp_path, api, {**ENV, "E2E_NOTIFICATION_PATH": path})
    assert (code, report, api.calls) == (1, "", [])
    text = capsys.readouterr().err
    assert "E2E_NOTIFICATION_PATH" in text and "client-secret-value" not in text


def test_the_paths_are_those_of_the_contract_and_only_test_is_a_target() -> None:
    assert e2e.API == "https://api.vilnacrmtest.com"
