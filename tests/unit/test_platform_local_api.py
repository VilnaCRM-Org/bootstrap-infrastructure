"""The stand-in for the API gateway on the local cluster (local/api/server.py)."""

from __future__ import annotations

import base64
import http.client
import importlib.util
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SEED = json.loads((ROOT / "local/api/seed.json").read_text(encoding="utf-8"))
DEMO = "demo@vilnacrm.localhost"

_spec = importlib.util.spec_from_file_location(
    "local_api_server", ROOT / "local/api/server.py"
)
assert _spec and _spec.loader
server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(server)


@pytest.fixture
def api() -> Iterator[http.client.HTTPConnection]:
    """Serve the seed data on a free port."""
    httpd = server.make_server(("127.0.0.1", 0), server.Api(SEED, "generated"))
    httpd.RequestHandlerClass.log_message = lambda *_args: None
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    connection = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=5)
    yield connection
    connection.close()
    httpd.shutdown()
    httpd.server_close()


def ask(
    api: http.client.HTTPConnection,
    method: str,
    path: str,
    body: Any = None,
    **more: str,
) -> tuple[int, Any, http.client.HTTPResponse]:
    data = body if isinstance(body, str) else json.dumps(body)
    headers = {key.replace("_", "-"): value for key, value in more.items()}
    api.request(method, path, data if body is not None else None, headers)
    answer = api.getresponse()
    return answer.status, json.loads(answer.read()), answer


def graphql(api: http.client.HTTPConnection, name: str, given: Any) -> Any:
    query = f"mutation Any($input: {name}Input!) {{ {name}(input: $input) {{ user }} }}"
    body = {"query": query, "variables": {"input": given}}
    status, document, _ = ask(api, "POST", "/graphql", body)
    assert status == 200
    return document


def test_it_names_itself_and_lists_the_seed(api: http.client.HTTPConnection) -> None:
    status, document, _ = ask(api, "GET", "/")
    assert (status, document["service"]) == (200, "local-api")
    status, users, _ = ask(api, "GET", "/api/users")
    assert status == 200 and DEMO in [user["email"] for user in users]
    assert ask(api, "GET", "/other")[0] == 404


def test_a_page_of_a_local_host_may_call_it(api: http.client.HTTPConnection) -> None:
    page = "http://crm.localhost:8080"
    _, _, answer = ask(
        api, "OPTIONS", "/graphql", Origin=page, Access_Control_Request_Headers="x-a"
    )
    assert answer.getheader("Access-Control-Allow-Origin") == page
    assert answer.getheader("Access-Control-Allow-Headers") == "x-a"
    _, _, answer = ask(api, "OPTIONS", "/graphql", Origin="https://example.com")
    assert answer.getheader("Access-Control-Allow-Origin") is None


def test_an_answer_repeats_a_header_in_one_line(
    api: http.client.HTTPConnection,
) -> None:
    """A header may be folded over two lines; the answer must not be."""
    folded = {"Access_Control_Request_Headers": "content-type,\r\n x-one"}
    origin = "http://vilnacrm.localhost"
    _, _, answer = ask(api, "OPTIONS", "/graphql", Origin=origin, **folded)
    assert answer.getheader("Access-Control-Allow-Headers") == "content-type, x-one"


def test_sign_up_adds_a_user(api: http.client.HTTPConnection) -> None:
    given = {"email": "new@vilnacrm.localhost", "initials": "N U"}
    user = graphql(api, "createUser", given)["data"]["createUser"]["user"]
    assert user["email"] == given["email"] and user["confirmed"] is False
    assert user["id"] in [item["id"] for item in ask(api, "GET", "/api/users")[1]]


def test_only_the_generated_password_signs_in(api: http.client.HTTPConnection) -> None:
    given = {"email": DEMO, "password": "generated"}
    session = graphql(api, "signInUser", given)["data"]["signInUser"]["user"]
    payload = session["accessToken"].split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(payload + "=="))
    assert session["success"] and claims["sub"] == DEMO
    for wrong in ({"password": "x"}, {"email": "nobody@vilnacrm.localhost"}):
        answer = graphql(api, "signInUser", {**given, **wrong})
        assert answer["errors"][0]["message"] == "Invalid credentials."


@pytest.mark.parametrize("body", [[], {"query": "{ me }"}, {"query": "createUser("}])
def test_other_queries_get_an_error(api: http.client.HTTPConnection, body: Any) -> None:
    assert (
        "answers only" in ask(api, "POST", "/graphql", body)[1]["errors"][0]["message"]
    )


def test_malformed_requests(api: http.client.HTTPConnection) -> None:
    assert ask(api, "POST", "/other", {})[0] == 404
    assert ask(api, "POST", "/graphql", "{")[0] == 400
    assert ask(api, "POST", "/graphql", Content_Length="70000")[0] == 413


def test_main_reads_the_seed_and_the_password(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[Any] = []

    class Stub:
        def serve_forever(self) -> None:
            seen.append("served")

    def make(address: tuple[str, int], api: Any) -> Stub:
        seen.extend([address[1], len(api.users), api.password])
        return Stub()

    (tmp_path / "seed.json").write_text(json.dumps(SEED), encoding="utf-8")
    monkeypatch.setenv("SEED_FILE", str(tmp_path / "seed.json"))
    monkeypatch.setenv("DEMO_PASSWORD", "x")
    monkeypatch.setattr(server, "make_server", make)
    server.main()
    assert seen == [8080, len(SEED["users"]), "x", "served"]
