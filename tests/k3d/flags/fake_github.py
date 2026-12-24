"""The part of the GitHub contents API that the flag relay uses, in memory.

GET /repos/<owner>/<name>/contents/<path>?ref=<branch> returns the file with the raw
media type. PUT on the same address "merges" a change. PUT /down with 1 or 0 starts and
ends an outage. GET /seen tells how many reads had a token.
"""

import http.server
import json
from typing import Any

FILES: dict[str, bytes] = {}
STATE: dict[str, Any] = {"down": False, "with_token": 0, "without_token": 0}


class Handler(http.server.BaseHTTPRequestHandler):
    def reply(self, code: int, body: bytes = b"") -> None:
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = self.path.partition("?")[0]
        if path == "/seen":
            self.reply(200, json.dumps(STATE).encode())
            return
        token = self.headers.get("Authorization")
        STATE["with_token" if token else "without_token"] += 1
        if STATE["down"]:
            self.reply(503)
        elif path in FILES:
            self.reply(200, FILES[path])
        else:
            self.reply(404)

    def do_PUT(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/down":
            STATE["down"] = body == b"1"
        else:
            FILES[self.path] = body
        self.reply(200)

    def log_message(self, *_args: object) -> None:
        """Write nothing."""


http.server.ThreadingHTTPServer(("", 8080), Handler).serve_forever()
