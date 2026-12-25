"""Serve the date of the last successful read of the flag files as a metric.

The relay writes this date only to /info, as JSON. The standard library is enough.
"""

import contextlib
import http.client
import http.server
import json
import signal
import sys
from datetime import datetime

RELAY = "127.0.0.1:1032"
METRIC = "flags_last_refresh_timestamp_seconds"
HELP = "Unix time of the last successful read of all flag files."


def render(info: bytes) -> bytes:
    """Return the metric for one answer of /info."""
    stamp = datetime.fromisoformat(json.loads(info)["cacheRefresh"]).timestamp()
    text = f"# HELP {METRIC} {HELP}\n# TYPE {METRIC} gauge\n{METRIC} {stamp:.0f}\n"
    return text.encode()


class Handler(http.server.BaseHTTPRequestHandler):
    """GET /metrics, and 503 without a good answer of the relay."""

    timeout = 5

    def do_GET(self) -> None:
        if self.path != "/metrics":
            self.send_error(404)
            return
        try:
            relay = http.client.HTTPConnection(RELAY, timeout=2)
            with contextlib.closing(relay):
                relay.request("GET", "/info")
                answer = relay.getresponse()
                if answer.status != 200:
                    raise http.client.HTTPException(answer.status)
                body = render(answer.read(65536))
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
            self.send_error(503)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        """Write no line per scrape."""


def main(port: int = 9102) -> None:
    # The first process of a container ignores SIGTERM without a handler. The old pod
    # would then stay for the whole grace period.
    signal.signal(signal.SIGTERM, lambda *_args: sys.exit(0))
    http.server.ThreadingHTTPServer(("", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
