"""What the cluster view can do with the metrics through its proxy.

Starts the pinned store and the pinned vmauth with ``files/view.yaml`` of the add-on
observability. Every request goes to the store itself first, where it must work, so that
a refusal by the proxy proves something. Needs only Docker and the standard library.
"""

from __future__ import annotations

import contextlib
import re
import subprocess  # nosec B404 - docker with fixed arguments
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ADDON = Path(__file__).resolve().parents[3] / "platform/addons/observability"
NAME = "metrics-view-test"
IMAGES = r"repository: (\S+/(?:victoria-metrics|vmauth))\n\s+tag: (\S+)"
SELECT = "query=up"
# Method, path and body.
READS = [
    ("GET", f"/api/v1/query?{SELECT}", None),
    ("POST", "/api/v1/query", SELECT),
    ("GET", f"/api/v1/query_range?{SELECT}&step=30", None),
    ("GET", "/api/v1/series?match[]=up", None),
    ("GET", "/api/v1/labels", None),
    ("GET", "/api/v1/label/__name__/values", None),
    ("GET", "/api/v1/metadata", None),
]
CLOSED = [
    ("POST", "/api/v1/import/prometheus", "planted 1\n"),
    ("POST", "/write", "planted,a=b value=1"),
    ("GET", "/api/v1/export?match[]=up", None),
    ("GET", "/api/v1/status/tsdb", None),
    ("GET", "/api/v1/status/active_queries", None),
    ("GET", "/federate?match[]=up", None),
    ("GET", "/snapshot/list", None),
    ("GET", "/internal/force_flush", None),
    ("GET", "/metrics", None),
    ("GET", "/flags", None),
    ("GET", "/prometheus/api/v1/query?" + SELECT, None),
    # Last, because it works on the store.
    ("POST", "/api/v1/admin/tsdb/delete_series?match[]=planted", None),
]
# Ways to hide a closed path behind an open one. Only the proxy is asked.
TRICKS = [
    "/api/v1/query/../admin/tsdb/delete_series?match[]=up",
    "/api/v1/query/%2e%2e/admin/tsdb/delete_series?match[]=up",
    "/api/v1/label/../admin/tsdb/delete_series/values",
    "/api/v1/label/..%2fadmin%2ftsdb%2fdelete_series%3f/values",
    "//api/v1/admin/tsdb/delete_series?match[]=up",
    "/-/reload",
    "/debug/pprof/cmdline",
]


def docker(*argv: str) -> str:
    """Run one docker command and return what it prints."""
    return subprocess.run(  # nosec B603 B607
        ["docker", *argv], check=True, capture_output=True, text=True
    ).stdout.strip()


def start(name: str, image: str, port: int, *extra: str, args: list[str]) -> str:
    """Start one container and return its address on this machine."""
    flags = ["--detach", "--read-only", "--cap-drop", "ALL", "--user", "65532:65532"]
    flags += ["--network", NAME, "--publish", f"127.0.0.1::{port}", *extra]
    docker("run", "--name", name, *flags, image, *args)
    return "http://" + docker("port", name, str(port)).splitlines()[0]


def ask(base: str, method: str, path: str, body: str | None = None) -> int:
    """The status of one request, 0 while nobody answers."""
    data = body.encode() if body else None
    request = urllib.request.Request(base + path, data=data, method=method)  # nosec B310
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:  # nosec B310
            return int(answer.status)
    except urllib.error.HTTPError as error:
        return error.code
    except OSError:
        return 0


def problems(store: str, proxy: str) -> list[str]:
    """Every request that the proxy treats in the wrong way."""
    found = []
    for method, path, body in [*READS, *CLOSED]:
        if ask(store, method, path, body) not in {200, 204}:
            found.append(f"{method} {path} fails on the store and proves nothing")
    for method, path, body in READS:
        if ask(proxy, method, path, body) != 200:
            found.append(f"{method} {path} does not pass")
    for method, path, body in [*CLOSED, *(("GET", trick, None) for trick in TRICKS)]:
        if ask(proxy, method, path, body) < 400:
            found.append(f"{method} {path} passes")
    return found


def clean() -> None:
    """Remove the containers and the network."""
    names = [f"{NAME}-store", f"{NAME}-proxy"]
    for argv in (["rm", "--force", "--volumes", *names], ["network", "rm", NAME]):
        with contextlib.suppress(subprocess.CalledProcessError):
            docker(*argv)


def main() -> int:
    """Start both, ask, and print what is wrong."""
    images = dict(re.findall(IMAGES, (ADDON / "values.yaml").read_text("utf-8")))
    pinned = {name.rsplit("/", 1)[1]: f"{name}:{tag}" for name, tag in images.items()}
    clean()
    try:
        docker("network", "create", NAME)
        store = start(
            f"{NAME}-store",
            pinned["victoria-metrics"],
            8428,
            *("--network-alias", "vmsingle-metrics", "--tmpfs", "/data:mode=1777"),
            args=["-storageDataPath=/data"],
        )
        proxy = start(
            f"{NAME}-proxy",
            pinned["vmauth"],
            8427,
            *("--volume", f"{ADDON}/files/view.yaml:/etc/vmauth/auth.yaml:ro"),
            args=[
                "-auth.config=/etc/vmauth/auth.yaml",
                "-httpListenAddr=:8427",
                "-httpInternalListenAddr=:8081",
            ],
        )
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and ask(proxy, *READS[0]) != 200:
            time.sleep(0.5)
        found = problems(store, proxy)
    finally:
        clean()
    print("\n".join(["FAIL", *found]) if found else "PASS")
    return int(bool(found))


if __name__ == "__main__":
    sys.exit(main())
