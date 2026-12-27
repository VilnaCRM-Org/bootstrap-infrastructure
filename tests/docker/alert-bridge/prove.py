"""Proof of the path from a metric to an issue and a flag kill (S9.4, S9.7, S9.11).

It runs the real vmalert, Alertmanager, VictoriaMetrics and VictoriaLogs, and the image
of alert-bridge, with the rules and the configuration of the add-on observability.
Only GitHub is made up, and the addresses are local. README.md has the commands.
"""

from __future__ import annotations

import argparse
import http.server
import json
import subprocess  # nosec B404 - docker, helm and openssl with fixed arguments
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "platform/addons/observability"
OPTIONS = ROOT / "tests/fixtures/platform/observability/options.yaml"
# The digest of the add-on platform-logs, which takes it from quay.io.
LOGS_IMAGE = (
    "docker.io/victoriametrics/victoria-logs:v1.55.0@sha256:"
    "7bec543b83cbff641e4b568c6f28d8e9cd779e4eab3add9f8806c32af23ea1e1"
)
FAKE_PORT = 18080
WAIT_SECONDS = 240
METRICS = "http://127.0.0.1:8428"
KILL = "/repos/example/platform/actions/workflows/flag-kill.yml/dispatches"


class GitHub(http.server.BaseHTTPRequestHandler):
    """The few answers of the GitHub API that alert-bridge needs."""

    issues: list[dict[str, Any]] = []
    calls: list[tuple[str, str, Any]] = []

    def handle_any(self) -> None:
        """Answer one request and remember it."""
        size = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(size) or b"null")
        path = self.path.split("?")[0]
        self.calls.append((self.command, path, body))
        answer: Any = {}
        if path.endswith("/access_tokens"):
            answer = {"token": "made-up"}
        elif path == "/app":
            answer = {"slug": "made-up-app"}
        elif path.endswith("/issues") and self.command == "GET":
            answer = self.issues
        elif path.endswith("/issues"):
            labels = [{"name": name} for name in body["labels"]]
            number = len(self.issues) + 1
            answer = {**body, "number": number, "state": "open", "labels": labels}
            answer["user"] = {"login": "made-up-app[bot]"}
            self.issues.append(answer)
        elif self.command == "PATCH":
            self.issues[int(path.rsplit("/", 1)[1]) - 1].update(body)
        data = json.dumps(answer).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PATCH = handle_any

    def log_message(self, *_args: object) -> None:
        """Write nothing."""


def run(*argv: str) -> str:
    """Run a program and return what it prints."""
    done = subprocess.run(  # noqa: S603  # nosec B603
        argv, check=True, capture_output=True, text=True
    )
    return done.stdout


def ask(url: str, data: bytes | None = None) -> str:
    """Send one request to a local program."""
    # Without this type VictoriaLogs takes the body for a form and stores nothing.
    headers = {"Content-Type": "application/stream+json"}
    request = urllib.request.Request(url, data, headers)  # noqa: S310
    with urllib.request.urlopen(request, timeout=30) as answer:  # noqa: S310  # nosec B310
        return answer.read().decode()


def wait(what: str, check: Callable[[], Any]) -> float:
    """Wait until ``check`` returns something true; return the seconds."""
    start = time.monotonic()
    while time.monotonic() < start + WAIT_SECONDS:
        try:
            if check():
                return time.monotonic() - start
        except (urllib.error.URLError, ConnectionError):
            pass
        time.sleep(1)
    raise SystemExit(f"FAIL {what}: nothing after {WAIT_SECONDS} seconds")


def write_files(work: Path, helm: str) -> tuple[dict[str, str], str]:
    """Write the files; return the images and the source argument."""
    values = ("values.yaml", "values-prod.yaml")
    flags = [flag for name in values for flag in ("-f", str(ADDON / name))]
    chart = ("template", "observability", str(ADDON), "-n", "observability")
    found = {}
    groups = []
    for doc in yaml.safe_load_all(run(helm, *chart, *flags, "-f", str(OPTIONS))):
        if doc and doc["kind"] == "PrometheusRule":
            groups += doc["spec"]["groups"]
        elif doc and doc["kind"].startswith("VM"):
            found[doc["kind"]] = doc["spec"]
    # What the operator adds to every rule of this namespace.
    for group in groups:
        for rule in group["rules"]:
            rule.setdefault("labels", {})["namespace"] = "observability"
    kept = {"website", "issues", "flag-guardrails", "monitoring"}
    groups = [group for group in groups if group["name"] in kept]
    config = found["VMAlertmanager"]["configRawYaml"]
    local = config.replace("alert-bridge.alert-bridge.svc", "127.0.0.1")
    assert local != config
    (work / "rules.yaml").write_text(yaml.safe_dump({"groups": groups}))
    (work / "alertmanager.yaml").write_text(local)
    credentials = work / "credentials"
    credentials.mkdir()
    key = credentials / "private-key"
    run("openssl", "genrsa", "-out", str(key), "2048")
    (credentials / "app-id").write_text("1")
    (credentials / "installation-id").write_text("2")
    for path in (work, credentials, *work.rglob("*")):
        path.chmod(0o755 if path.is_dir() else 0o644)
    images = {
        kind: "{repository}:{tag}".format(**spec["image"])
        for kind, spec in found.items()
        if "image" in spec
    }
    return images, found["VMAlert"]["extraArgs"]["external.alert.source"]


def programs(work: Path, helm: str, bridge: str) -> dict[str, list[str]]:
    """Return the arguments of ``docker run`` for each program."""
    images, source = write_files(work, helm)
    mount = f"--volume={work}:/w:ro"
    return {
        "metrics": [images["VMSingle"]],
        "logs": [LOGS_IMAGE],
        "alertmanager": [
            mount,
            images["VMAlertmanager"],
            "--config.file=/w/alertmanager.yaml",
            "--cluster.listen-address=",
        ],
        "vmalert": [
            mount,
            images["VMAlert"],
            "-rule=/w/rules.yaml",
            "-evaluationInterval=5s",
            f"-datasource.url={METRICS}",
            f"-remoteWrite.url={METRICS}",
            "-notifier.url=http://127.0.0.1:9093",
            f"-external.alert.source={source}",
        ],
        "bridge": [mount, bridge, *bridge_arguments()],
    }


def bridge_arguments() -> list[str]:
    """Return the options of alert-bridge; those of the chart, with local addresses."""
    options = {
        "environment": "prod",
        "repository": "example/issues",
        "credentials": "/w/credentials",
        "drills": "latest",
        "kill-repository": "example/platform",
        "kill-credentials": "/w/credentials",
        "metrics-url": METRICS,
        "logs-url": "http://127.0.0.1:9428",
        "api-url": f"http://127.0.0.1:{FAKE_PORT}",
    }
    return [part for name, value in options.items() for part in (f"--{name}", value)]


def feed(errors: Callable[[], bool], stop: threading.Event) -> None:
    """Write the requests of the website every 5 seconds."""
    router = "httproute-website-website-gw-edge-edge-ep-web-0-0123456789abcdef0123"
    label = f'namespace="observability",router="{router}@kubernetesgateway"'
    good, bad = 0, 0
    while not stop.wait(5):
        good += 100
        bad += 20 if errors() else 0
        lines = (
            f'traefik_router_requests_total{{{label},code="200"}} {good}\n'
            f'traefik_router_requests_total{{{label},code="500"}} {bad}\n'
        )
        ask(f"{METRICS}/api/v1/import/prometheus", lines.encode())


def write_log() -> None:
    """Write one line of the website, as the collector does."""
    line = {
        "_time": "0",
        "_msg": "no route password=hunter2",
        "kind": "app",
        "namespace": "website",
        "container": "web",
        "level": "error",
    }
    url = (
        "http://127.0.0.1:9428/insert/jsonline?_stream_fields=kind,namespace,container"
    )
    ask(url, json.dumps(line).encode())


def issue(title: str) -> str:
    """Return the text of the only issue with this title, or nothing."""
    texts = [item["body"] for item in GitHub.issues if item["title"] == title]
    if len(texts) > 1:
        raise SystemExit(f"FAIL {len(texts)} issues have the title {title}")
    return texts[0] if texts else ""


def prove() -> None:
    """Break the website, look at the issues and the kill, repair it, report a drill."""
    broken, stop = threading.Event(), threading.Event()
    write_log()
    threading.Thread(target=feed, args=(broken.is_set, stop), daemon=True).start()
    time.sleep(20)
    if [call for call in GitHub.calls if call[1] == KILL]:
        raise SystemExit("FAIL a kill without a broken guardrail")
    broken.set()
    seconds = wait("kill", lambda: [c for c in GitHub.calls if c[1] == KILL])
    print(f"PASS the kill was asked {seconds:.0f} s after the first error")
    flag = "[prod] FlagGuardrailBroken: website.hero"
    burn = "[prod] ErrorBudgetBurnFast: website"
    for title in (flag, burn):
        seconds = wait(title, lambda title=title: issue(title))
        print(f"PASS issue '{title}' after {seconds:.0f} s more")
    text = issue(flag)
    for part in (
        "Query: service:http_error_ratio:rate5m{",
        '{service="website", revision="all", source="visitors"} 0.',
        "15 minutes: 1 lines, container web, level error",
        "Flag Kill was started for website.hero",
    ):
        if part not in text:
            raise SystemExit(f"FAIL {part!r} is not in the issue:\n{text}")
    if "hunter2" in text or "failed" in text:
        raise SystemExit(f"FAIL the issue:\n{text}")
    print("PASS the issue has the query, its result and the count of the log")
    print(text)
    (_, _, body) = next(call for call in GitHub.calls if call[1] == KILL)
    print(f"the kill: {json.dumps(body)}")
    report = {"drill": "latest", "passed": False, "lines": ["FAIL the restore"]}
    ask("http://127.0.0.1:8082/drills", json.dumps(report).encode())
    if "FAIL the restore" not in issue("[prod] Restore drill: latest"):
        raise SystemExit("FAIL the drill has no issue")
    if 'failed{drill="latest"} 1' not in ask("http://127.0.0.1:8081/metrics"):
        raise SystemExit("FAIL the failed drill is not in the metrics")
    print("PASS the failed drill has an issue and a metric")
    stop.set()


def main() -> None:
    """Start everything, prove it and stop everything."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--helm", default="helm")
    parser.add_argument("--image", default="alert-bridge:e2e")
    args = parser.parse_args()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", FAKE_PORT), GitHub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    started = []
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        commands = programs(work, args.helm, args.image)
        try:
            for name, arguments in commands.items():
                started.append(f"alert-bridge-proof-{name}")
                options = ("run", "--detach", "--rm", "--network=host")
                run("docker", *options, f"--name={started[-1]}", *arguments)
            for port in (8428, 9428):
                wait(
                    f"port {port}",
                    lambda port=port: ask(f"http://127.0.0.1:{port}/health"),
                )
            wait("alert-bridge", lambda: ask("http://127.0.0.1:8081/healthz"))
            prove()
        finally:
            for name in started:
                subprocess.run(  # noqa: S603  # nosec B603 B607
                    ["docker", "stop", "--time=2", name],
                    check=False,
                    capture_output=True,
                )


if __name__ == "__main__":
    main()
