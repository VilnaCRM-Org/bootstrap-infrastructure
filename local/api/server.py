"""Stand-in for the API gateway on the local cluster, until its image is published.

It answers the two GraphQL operations that the website and the CRM send, from the seed
data, and keeps new users in memory. Never in test or prod (docs/local-cluster.md).
"""

from __future__ import annotations

import base64
import hmac
import json
import os
import re
import time
import uuid
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

MAX_BODY = 64 * 1024
ORIGIN = re.compile(r"http://[a-z0-9-]+\.localhost(:\d+)?")
OPERATIONS = ("createUser", "signInUser")


class Api:
    """The seeded users and the demo sign-in."""

    def __init__(self, seed: Mapping[str, Any], password: str) -> None:
        self.users: list[dict[str, Any]] = [dict(user) for user in seed["users"]]
        self.password = password

    def create_user(self, given: Mapping[str, Any]) -> dict[str, Any]:
        """Add a user in memory, as the sign-up form of the website asks."""
        user = {
            "id": str(uuid.uuid4()),
            "email": str(given.get("email", "")),
            "initials": str(given.get("initials", "")),
            "confirmed": False,
        }
        self.users.append(user)
        return {"user": user, "clientMutationId": given.get("clientMutationId")}

    def sign_in(self, given: Mapping[str, Any]) -> dict[str, Any] | None:
        """A session for a seeded user with the generated password, or None."""
        email = str(given.get("email", ""))
        known = any(user["email"] == email for user in self.users)
        sent = str(given.get("password", "")).encode()
        if not hmac.compare_digest(sent, self.password.encode()) or not known:
            return None
        user = {
            "success": True,
            "twoFactorEnabled": False,
            "accessToken": token(email),
            "refreshToken": uuid.uuid4().hex,
            "pendingSessionId": None,
        }
        return {"user": user}

    def graphql(self, body: Any) -> dict[str, Any]:
        """Answer one GraphQL request."""
        document = body if isinstance(body, dict) else {}
        query = str(document.get("query", ""))
        variables = document.get("variables")
        given = variables.get("input") if isinstance(variables, dict) else None
        name = next((item for item in OPERATIONS if f"{item}(" in query), "")
        if not name or not isinstance(given, dict):
            known = " and ".join(OPERATIONS)
            return failure(f"the local API answers only {known}")
        if name == "createUser":
            return {"data": {name: self.create_user(given)}}
        session = self.sign_in(given)
        return {"data": {name: session}} if session else failure("Invalid credentials.")


def failure(message: str) -> dict[str, Any]:
    """A GraphQL error."""
    return {"errors": [{"message": message}], "data": None}


def token(subject: str) -> str:
    """An unsigned JWT that lasts a day; the pages read only its expiry."""
    parts = ({"alg": "none"}, {"sub": subject, "exp": int(time.time()) + 86400})
    encoded = [
        base64.urlsafe_b64encode(json.dumps(part).encode()).rstrip(b"=").decode()
        for part in parts
    ]
    return ".".join([*encoded, "local"])


class Handler(BaseHTTPRequestHandler):
    """HTTP in front of :class:`Api`."""

    api: Api

    def _given(self, name: str, default: str) -> str:
        """A header of the request, in one line, so that an answer may repeat it."""
        return self.headers.get(name, default).replace("\r", "").replace("\n", "")

    def _send(self, status: int, document: Any) -> None:
        data = json.dumps(document).encode()
        self.send_response(status)
        origin = self._given("Origin", "")
        if ORIGIN.fullmatch(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Credentials", "true")
            self.send_header("Vary", "Origin")
            asked = self._given("Access-Control-Request-Headers", "content-type")
            self.send_header("Access-Control-Allow-Headers", asked)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self) -> None:
        """The preflight request of a browser."""
        self._send(200, {})

    def do_GET(self) -> None:
        """The health check and the seeded users."""
        if self.path == "/":
            self._send(200, {"service": "local-api", "users": len(self.api.users)})
        elif self.path == "/api/users":
            self._send(200, self.api.users)
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self) -> None:
        """GraphQL on /graphql."""
        length = self.headers.get("Content-Length", "")
        if self.path.rstrip("/") not in ("/graphql", "/api/graphql"):
            self._send(404, {"error": "not found"})
        elif not length.isdigit() or int(length) > MAX_BODY:
            self._send(413, failure("the request needs a body of at most 64 KiB"))
        else:
            try:
                body = json.loads(self.rfile.read(int(length)))
            except ValueError:
                self._send(400, failure("the request holds no JSON"))
                return
            self._send(200, self.api.graphql(body))


def make_server(address: tuple[str, int], api: Api) -> ThreadingHTTPServer:
    """An HTTP server for ``api``."""
    handler = type("BoundHandler", (Handler,), {"api": api})
    return ThreadingHTTPServer(address, handler)


def main() -> None:
    """Serve the seed data next to this file on port 8080."""
    seed = json.loads(Path(os.environ["SEED_FILE"]).read_text(encoding="utf-8"))
    api = Api(seed, os.environ["DEMO_PASSWORD"])
    # The pod needs every address; only the edge may reach it.
    make_server(("0.0.0.0", 8080), api).serve_forever()  # nosec B104


if __name__ == "__main__":  # pragma: no cover
    main()
