"""The contracts of the gateway, checked against stand-ins for it (S37.8, S37.17)."""

from __future__ import annotations

import io
import sys
import urllib.error
from collections.abc import Callable
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import gateway_conformance as gc  # noqa: E402

TOKEN = "a" * 64
Rule = Callable[[str, str, dict[str, str]], tuple[int, dict[str, str]]]


class Stub:
    """Answers like a gateway with the given rule, and keeps the requests."""

    def __init__(self, rule: Rule) -> None:
        self.rule = rule
        self.calls: list[tuple[str, str, dict[str, str]]] = []

    def __call__(self, call: Any, timeout: float) -> Any:
        assert timeout == gc.TIMEOUT
        headers = {key.lower(): value for key, value in call.header_items()}
        self.calls.append((call.method, call.full_url, headers))
        status, found = self.rule(call.method, call.full_url, headers)
        message = Message()
        for name, value in found.items():
            message[name] = value
        if status >= 400:
            raise urllib.error.HTTPError(call.full_url, status, "", message, None)
        answer = io.BytesIO()
        answer.status, answer.headers = status, message  # type: ignore[attr-defined]
        return answer


def refusing(method: str, _url: str, headers: dict[str, str]) -> tuple[int, dict]:
    """A gateway that keeps the contract of the synthetic tenants."""
    return (403 if method == "DELETE" and gc.SYNTHETIC in headers else 404), {}


def guarded(_method: str, _url: str, headers: dict[str, str]) -> tuple[int, dict]:
    """A gateway that keeps the contract of the shadow path."""
    if headers.get(gc.SHADOW, TOKEN) != TOKEN:
        return 403, {}
    return 200, {"Cache-Control": "private, no-store"} if gc.SHADOW in headers else {}


@pytest.fixture
def files(tmp_path: Path) -> list[str]:
    (tmp_path / "qa.token").write_text(f"{TOKEN}\n")
    (tmp_path / "bearer").write_text("made-up\n")
    return ["--token-file", str(tmp_path / "qa.token")]


def tenant(files: list[str], stub: Stub, path: str = "/api/users/{id}") -> int:
    bearer = str(Path(files[1]).parent / "bearer")
    options = ["--environment", "prod", "--path", path, "--bearer-file", bearer]
    return gc.main(["tenant", *options, *files], stub)


def test_the_refusal_passes_and_sends_only_a_delete_of_a_new_id(
    files: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    stub = Stub(refusing)
    assert tenant(files, stub) == 0
    assert tenant(files, stub) == 0
    assert "the contract tenant holds in prod" in capsys.readouterr().out
    assert [call[0] for call in stub.calls] == [
        "GET",
        "DELETE",
        "GET",
        "DELETE",
        "GET",
    ] * 2
    urls = [call[1] for call in stub.calls]
    assert len(set(urls[:4])) == len(set(urls[5:9])) == 1 and len(set(urls)) == 4
    assert all(url.startswith("https://api.vilnacrm.com/api/users/") for url in urls)
    assert not any(gc.SYNTHETIC in call[2] for call in stub.calls[:2])
    assert all(call[2][gc.SYNTHETIC] == TOKEN for call in stub.calls[2:5])


@pytest.mark.parametrize("status", [204, 404, 401, 500])
def test_every_other_answer_to_the_write_fails(
    status: int, files: list[str], capsys: pytest.CaptureFixture[str]
) -> None:

    def answer(method: str, _url: str, sent: dict[str, str]) -> tuple[int, dict]:
        write = method == "DELETE" and gc.SYNTHETIC in sent
        return (status if write else 404), {}

    stub = Stub(answer)
    assert tenant(files, stub) == 1
    error = capsys.readouterr().err
    assert f"got {status}, not 403" in error
    assert TOKEN not in error


@pytest.mark.parametrize("status", [403, 405])
def test_a_delete_that_is_refused_anyway_proves_nothing(
    status: int, files: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    stub = Stub(lambda method, *_: (status if method == "DELETE" else 404, {}))
    assert tenant(files, stub) == 1
    assert f"without the token got {status}, not 404" in capsys.readouterr().err
    assert len(stub.calls) == 2


def test_a_token_that_is_not_valid_proves_nothing(
    files: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """The gateway answers it with 403 too, also when nothing guards the tenant."""
    stub = Stub(lambda _m, _u, sent: (403 if gc.SYNTHETIC in sent else 404, {}))
    assert tenant(files, stub) == 1
    assert "a read with the token got 403, not 404" in capsys.readouterr().err
    assert len(stub.calls) == 3


def test_a_token_that_ends_before_the_delete_proves_nothing(
    files: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    stub = Stub(lambda *_: (404 if len(stub.calls) <= 3 else 403, {}))
    assert tenant(files, stub) == 1
    assert "a last read with the token got 403" in capsys.readouterr().err


def test_an_id_that_exists_stops_the_test(files: list[str]) -> None:
    stub = Stub(lambda *_: (200, {}))
    assert tenant(files, stub) == 1
    assert [call[0] for call in stub.calls] == ["GET"]


@pytest.mark.parametrize(
    "path",
    [
        "/api/users",
        "/{id}/all",
        "/{id}/{id}",
        ".evil.test/{id}",
        "/a?x=/{id}",
        "/@/{id}",
    ],
)
def test_a_path_that_could_hit_more_than_one_id_is_refused(
    path: str, files: list[str]
) -> None:
    stub = Stub(refusing)
    assert tenant(files, stub, path) == 1
    assert stub.calls == []


def shadow(files: list[str], stub: Stub) -> int:
    options = ["--environment", "test", "--path", "/health"]
    return gc.main(["shadow", *options, *files], stub)


def test_the_shadow_path_passes(files: list[str]) -> None:
    stub = Stub(guarded)
    assert shadow(files, stub) == 0
    hosts = {url.split("/")[2] for _, url, _ in stub.calls}
    assert hosts == {"api.vilnacrmtest.com", "shadow-api.vilnacrmtest.com"}


@pytest.mark.parametrize(
    ("rule", "problems"),
    [
        (
            lambda *_: (200, {"Cache-Control": "no-store"}),
            ["shadow-api: a wrong token gets 200", "api: a wrong token gets 200"],
        ),
        (
            lambda *_: (403, {}),
            ["a valid token gets 403", "a request without a token gets 403"],
        ),
        (
            lambda _m, _u, headers: (
                403 if headers.get(gc.SHADOW, TOKEN) != TOKEN else 200,
                {"Cache-Control": "max-age=60", "X-Vilna-Revision": "canary"},
            ),
            ["lacks Cache-Control: no-store", "the answer has a header x-vilna-"],
        ),
    ],
)
def test_a_broken_shadow_path_fails(
    rule: Rule,
    problems: list[str],
    files: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert shadow(files, Stub(rule)) == 1
    error = capsys.readouterr().err
    assert all(problem in error for problem in problems)


def test_an_unreachable_gateway_and_a_bad_token_file_fail(
    files: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def down(*_: Any, **__: Any) -> Any:
        raise urllib.error.URLError("no route")

    monkeypatch.setattr(gc, "default_opener", lambda: down)
    assert gc.main(["shadow", "--environment", "test", "--path", "/", *files]) == 1
    Path(files[1]).write_text("secret-text")
    assert shadow(files, Stub(guarded)) == 1
    error = capsys.readouterr().err
    assert "shadow-api: URLError" in error
    assert "qa.token holds no token" in error
    assert "secret-text" not in error


def test_a_broken_bearer_is_refused_and_not_printed(
    files: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "bearer").write_text("made\nup")
    stub = Stub(refusing)
    assert tenant(files, stub) == 1 and stub.calls == []
    assert (
        capsys.readouterr().err == "::error::bearer holds no token of the right form\n"
    )
