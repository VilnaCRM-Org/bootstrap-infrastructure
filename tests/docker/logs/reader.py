"""What a reader of the log lines gets through its proxy.

Starts the pinned store and the pinned vmauth with ``files/reader.yaml`` of the add-on
logs, writes one line of each kind and asks for all of them. Only the safe record of
an open namespace may come back, whatever the reader adds to the question. Needs only
Docker and the standard library.
"""

from __future__ import annotations

import base64
import contextlib
import json
import re
import secrets
import subprocess  # nosec B404 - docker with fixed arguments
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ADDON = Path(__file__).resolve().parents[3] / "platform/addons/logs"
NAME = "logs-reader-test"
IMAGES = r"repository: (\S+/(?:victoria-logs|vmauth))\n\s+tag: (\S+)\n\s+digest: (\S+)"
QUERY = "/logs/select/logsql/query"
STREAM = "_msg_field=message&_time_field=timestamp&_stream_fields=kind,namespace,mask"
LINES = [
    {"kind": "safe", "namespace": "user-service", "mask": "6", "message": "open-user"},
    {"kind": "safe", "namespace": "api-gateway", "mask": "6", "message": "open-gate"},
    {"kind": "safe", "namespace": "website", "mask": "6", "message": "open-website"},
    {"kind": "safe", "namespace": "crm", "mask": "6", "message": "open-crm"},
    {"kind": "safe", "namespace": "user-service", "mask": "1", "message": "closed-old"},
    {"kind": "safe", "namespace": "api-gateway", "mask": "2", "message": "closed-two"},
    {"kind": "safe", "namespace": "backup-copy", "mask": "6", "message": "open-copy"},
    {"kind": "safe", "namespace": "kafka", "mask": "6", "message": "open-kafka"},
    {"kind": "safe", "namespace": "kafka", "mask": "3", "message": "closed-three"},
    {"kind": "safe", "namespace": "kafka", "mask": "4", "message": "closed-four"},
    {"kind": "safe", "namespace": "kafka", "mask": "5", "message": "closed-five"},
    {"kind": "app", "namespace": "kafka", "mask": "6", "message": "closed-broker"},
    {"kind": "edge", "namespace": "edge", "message": "closed-access"},
    {"kind": "block", "namespace": "logs", "message": "closed-block"},
    {
        "kind": "safe",
        "namespace": "core-service",
        "mask": "6",
        "message": "closed-tenant",
    },
    {"kind": "safe", "namespace": "crm-test", "mask": "6", "message": "closed-test"},
    {
        "kind": "safe",
        "namespace": "user-service-x",
        "mask": "6",
        "message": "closed-name",
    },
    {
        "kind": "app",
        "namespace": "user-service",
        "mask": "6",
        "message": "closed-masked",
    },
    {"kind": "app", "namespace": "user-service", "message": "closed-unmasked"},
    {"kind": "audit", "message": "closed-audit"},
    {"kind": "auth", "namespace": "user-service", "message": "closed-auth"},
]
OPEN = [line["message"] for line in LINES if line["message"].startswith("open")]
# Questions that try to reach the other lines.
TRICKS = [
    {"query": "*"},
    {"query": '{kind="audit"}'},
    {"query": '* or {kind="auth"}'},
    {"query": "*", "extra_stream_filters": '{kind="audit"}'},
    {"query": "*", "extra_stream_filters": "*"},
    {"query": "*", "extra_filters": 'kind:="audit"'},
    {"query": 'namespace:in({kind="auth"} | fields namespace)'},
    {"query": '* | union ({kind="audit"})'},
    {"query": '{kind="app",mask="6"}'},
    {"query": '* or {namespace="core-service"}'},
    {"query": '* or {namespace="crm-test"}'},
    {"query": '* | join by (namespace) ({kind="auth"} | fields namespace, _msg)'},
]
CLOSED = [
    "/select/logsql/query?query=*",
    "/logs/insert/jsonline",
    "/insert/jsonline",
    "/logs/select/logsql/tail?query=*",
    "/logs/select/logsql/../../insert/jsonline",
    "/logs/select/vmui/",
    "/logs/delete/run_task?filter=*",
    "/logs/metrics",
    "/metrics",
    "/flags",
]


def docker(*argv: str) -> str:
    """Run one docker command and return what it prints."""
    return subprocess.run(  # nosec B603 B607
        ["docker", *argv], check=True, capture_output=True, text=True
    ).stdout.strip()


def start(name: str, image: str, *extra: str, args: list[str]) -> str:
    """Start one container and return its address on this machine."""
    flags = ["--detach", "--read-only", "--cap-drop", "ALL", "--user", "65532:65532"]
    flags += ["--network", NAME, "--publish", "127.0.0.1::9428", *extra]
    docker("run", "--name", name, *flags, image, *args)
    return "http://" + docker("port", name, "9428").splitlines()[0]


def ask(
    url: str, form: dict[str, str] | None = None, login: str | None = None
) -> tuple[int, str]:
    """The status and the text of one answer, 0 while nobody answers."""
    data = urllib.parse.urlencode(form).encode() if form else None
    request = urllib.request.Request(url, data=data)  # nosec B310
    if login:
        word = base64.b64encode(login.encode()).decode()
        request.add_header("Authorization", f"Basic {word}")
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:  # nosec B310
            return answer.status, answer.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, ""
    except OSError:
        return 0, ""


def problems(store: str, proxy: str, login: str) -> list[str]:
    """Every answer that is wrong."""
    found = []
    _, everything = ask(f"{store}/select/logsql/query", {"query": "*"})
    if any(line["message"] not in everything for line in LINES):
        found.append("the store does not hold every line, so this proves nothing")
    status, text = ask(proxy + QUERY, TRICKS[0], login)
    if status != 200 or any(message not in text for message in OPEN):
        found.append(f"a reader does not get each safe record: {status}")
    for form in TRICKS:
        address = f"{proxy}{QUERY}?{urllib.parse.urlencode(form)}"
        for answer in (ask(proxy + QUERY, form, login), ask(address, None, login)):
            if "closed" in answer[1]:
                found.append(f"{form} shows a closed line")
    for path in CLOSED:
        if ask(proxy + path, None, login)[0] < 400:
            found.append(f"{path} passes")
    for wrong in (None, "log-reader:", "log-reader:wrong", "iam-control:wrong"):
        if ask(proxy + QUERY, TRICKS[0], wrong)[0] != 401:
            found.append("a wrong login passes")
    return found


def clean() -> None:
    """Remove the containers and the network."""
    names = [f"{NAME}-store", f"{NAME}-proxy"]
    for argv in (["rm", "--force", "--volumes", *names], ["network", "rm", NAME]):
        with contextlib.suppress(subprocess.CalledProcessError):
            docker(*argv)


def main() -> int:
    """Start both, write, ask, and print what is wrong."""
    images = re.findall(IMAGES, (ADDON / "values.yaml").read_text("utf-8"))
    pinned = {
        name.rsplit("/", 1)[1]: f"{name}:{tag}@{sha}" for name, tag, sha in images
    }
    word = secrets.token_hex(16)
    clean()
    try:
        docker("network", "create", NAME)
        store = start(
            f"{NAME}-store",
            pinned["victoria-logs"],
            *("--network-alias", "victoria-logs", "--tmpfs", "/data:mode=1777"),
            args=["-storageDataPath=/data"],
        )
        proxy = start(
            f"{NAME}-proxy",
            pinned["vmauth"],
            *("--volume", f"{ADDON}/files/reader.yaml:/etc/vmauth/auth.yaml:ro"),
            *("--env", f"READER_PASSWORD={word}"),
            args=[
                "-auth.config=/etc/vmauth/auth.yaml",
                "-httpListenAddr=:9428",
                "-httpInternalListenAddr=:8081",
            ],
        )
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        body = "\n".join(json.dumps({**line, "timestamp": now}) for line in LINES)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and ask(f"{store}/health")[0] != 200:
            time.sleep(0.5)
        address = f"{store}/insert/jsonline?{STREAM}"
        # Else the store takes the lines for a form.
        kind = {"Content-Type": "application/stream+json"}
        lines = urllib.request.Request(address, body.encode(), kind)  # nosec B310
        with urllib.request.urlopen(lines, timeout=10):  # nosec B310
            pass
        everything = f"{store}/select/logsql/query"
        while time.monotonic() < deadline and (
            ask(everything, {"query": "*"})[1].count("\n") < len(LINES)
            or ask(proxy)[0] == 0
        ):
            time.sleep(0.5)
        found = problems(store, proxy, f"log-reader:{word}")
    finally:
        clean()
    print("\n".join(["FAIL", *found]) if found else "PASS")
    return int(bool(found))


if __name__ == "__main__":
    sys.exit(main())
