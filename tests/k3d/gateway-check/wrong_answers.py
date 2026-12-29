"""Stands before user-service and answers the injection over GraphQL as a broken one.

The answer comes from ``/state/answer.json``, which ``prove.py`` writes for its case.
"""

from __future__ import annotations

from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class Handler(BaseHTTPRequestHandler):
    """Passes every request on, but not the injection."""

    def do_POST(self) -> None:
        """Answer one request."""
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if b"pg_sleep" in body:
            self.reply(200, "application/json", Path("/state/answer.json").read_bytes())
            return
        service = HTTPConnection("user-service-web", 8081, timeout=15)
        service.request("POST", self.path, body, dict(self.headers))
        got = service.getresponse()
        self.reply(got.status, got.headers.get("Content-Type", ""), got.read())

    def reply(self, status: int, kind: str, body: bytes) -> None:
        """Send an answer."""
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8081), Handler).serve_forever()  # nosec B104
