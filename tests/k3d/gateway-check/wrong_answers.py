"""Stands before user-service and gives wrong answers.

The answer to a sign-out gets lost. The one to the injection over GraphQL comes from
``/state/answer.json``, which ``prove.py`` writes for its case.
"""

from __future__ import annotations

from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class Handler(BaseHTTPRequestHandler):
    """Passes every request on, but not the injection."""

    def do_POST(self) -> None:
        """Answer one request; only GraphQL and the sign-out come here."""
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if b"pg_sleep" in body:
            self.reply(200, Path("/state/answer.json").read_bytes())
            return
        path = "/api/signout" if self.path == "/api/signout" else "/api/graphql"
        service = HTTPConnection("user-service-web", 8081, timeout=15)
        service.request("POST", path, body, dict(self.headers))
        got = service.getresponse()
        answer = got.read()
        lost = path == "/api/signout" and got.status == 204
        self.reply(502 if lost else got.status, answer)

    def reply(self, status: int, body: bytes) -> None:
        """Send an answer."""
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8081), Handler).serve_forever()  # nosec B104
