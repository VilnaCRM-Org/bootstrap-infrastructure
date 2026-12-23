"""Measure from outside what visitors get during a rollout or a restart (S19.5).

Several clients ask ``/version.json`` of one public host again and again, each request
on a new connection. Every answer becomes one line of a log. At the end the report says
requests per second, codes, versions, the longest time without a good answer, and start
and end of each weight. It only reads one public file: no credentials, no cluster
access, standard library only. Usage: ``docs/service-release.md``, "Measure from
outside".
"""

from __future__ import annotations

import argparse
import http.client
import json
import math
import re
import signal
import ssl
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from _site_timeline import SHORT, Answer, report, settled

HOST_RE = re.compile(r"(?=.{4,253}\Z)[a-z0-9-]+(\.[a-z0-9-]+)+", re.ASCII)
COMMIT_RE = re.compile(r"[0-9a-f]{40}")
PATH = "/version.json"
# Git ignores this directory.
LOGS = Path(".artifacts")
TIMEOUT = 5
MAX_BODY = 4096
# Enough for a clear share in seconds, and no load that a visitor would feel.
CLIENTS = 10
MAX_CLIENTS = 20
PAUSE = 0.1
PROGRESS_SECONDS = 10
SETTLED_SECONDS = 300

# One for all requests, because reading the certificates each time costs much CPU.
TLS = ssl.create_default_context()

Ask = Callable[[str], Answer]


def _commit(body: bytes) -> str:
    try:
        commit = json.loads(body)["commit"]
    except (ValueError, KeyError, TypeError):
        return ""
    return commit if isinstance(commit, str) and COMMIT_RE.fullmatch(commit) else ""


def ask(host: str) -> Answer:
    """Send one request on a new connection. An error is an answer too."""
    start, clock = time.time(), time.monotonic()
    connection = http.client.HTTPSConnection(host, timeout=TIMEOUT, context=TLS)
    commit, cached = "", False
    try:
        connection.request("GET", PATH, headers={"User-Agent": "measure-site"})
        got = connection.getresponse()
        commit = _commit(got.read(MAX_BODY))
        code, cache = str(got.status), got.getheader("CF-Cache-Status", "")
        cached = cache not in {"", "DYNAMIC", "BYPASS"}
    except (OSError, http.client.HTTPException) as error:
        code = type(error).__name__
    finally:
        connection.close()
    return Answer(start, time.monotonic() - clock, code, commit, cached)


class Recorder:
    """Collects the answers of all clients, and writes each to the log at once."""

    def __init__(self, log: TextIO) -> None:
        """Write to ``log``, one JSON object a line."""
        self._log = log
        self._lock = threading.Lock()
        self._answers: list[Answer] = []

    def add(self, answer: Answer) -> None:
        """Keep one answer."""
        with self._lock:
            self._answers.append(answer)
            self._log.write(json.dumps(asdict(answer)) + "\n")
            self._log.flush()

    def answers(self) -> list[Answer]:
        """Return all answers so far, ordered by time."""
        with self._lock:
            return sorted(self._answers, key=lambda item: item.start)


def _client(host: str, asker: Ask, recorder: Recorder, stop: threading.Event) -> None:
    while not stop.is_set():
        recorder.add(asker(host))
        stop.wait(PAUSE)


def progress(answers: Sequence[Answer], now: float) -> str:
    """Return one line about the last seconds, to follow a rollout live."""
    recent = [item for item in answers if item.start >= now - PROGRESS_SECONDS]
    seen = Counter(item.commit[:SHORT] for item in recent if item.good)
    mix = ", ".join(
        f"{name} {100 * n / seen.total():.0f} %" for name, n in seen.most_common()
    )
    bad = sum(not item.good for item in answers)
    clock = datetime.fromtimestamp(now, UTC).strftime("%H:%M:%S")
    mix = mix or "no good answer"
    return f"{clock} UTC  {len(recent)} requests  {mix}  bad so far: {bad}"


def measure(
    options: argparse.Namespace,
    recorder: Recorder,
    stop: threading.Event,
    asker: Ask = ask,
) -> None:
    """Ask until ``stop``, the time limit or, when wanted, the end of a rollout."""
    clients = [
        threading.Thread(target=_client, args=(options.host, asker, recorder, stop))
        for _ in range(options.clients)
    ]
    for client in clients:
        client.start()
    end = time.monotonic() + options.minutes * 60
    try:
        while not stop.wait(min(PROGRESS_SECONDS, max(0, end - time.monotonic()))):
            answers = recorder.answers()
            print(progress(answers, time.time()), file=sys.stderr, flush=True)
            done = options.until_settled and settled(answers, SETTLED_SECONDS)
            if done or time.monotonic() >= end:
                break
    finally:
        stop.set()
        for client in clients:
            client.join()


def read_log(path: Path) -> list[Answer]:
    """Read the log of an earlier measurement."""
    with path.open(encoding="utf-8") as lines:
        return [Answer(**json.loads(line)) for line in lines]


def _host(value: str) -> str:
    if not HOST_RE.fullmatch(value):
        raise argparse.ArgumentTypeError("a host name without scheme and path")
    return value


def _clients(value: str) -> int:
    if not value.isdecimal() or not 1 <= int(value) <= MAX_CLIENTS:
        raise argparse.ArgumentTypeError(f"a number from 1 to {MAX_CLIENTS}")
    return int(value)


def _minutes(value: str) -> float:
    try:
        minutes = float(value)
    except ValueError:
        minutes = math.nan
    if not 0 < minutes < math.inf:
        raise argparse.ArgumentTypeError("a positive number")
    return minutes


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Measure a public site from outside.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--host", type=_host, help="Host to ask, such as example.com.")
    source.add_argument("--report", type=Path, help="Only read this log again.")
    parser.add_argument("--clients", type=_clients, default=CLIENTS)
    parser.add_argument("--minutes", type=_minutes, default=120, help="Longest time.")
    parser.add_argument(
        "--until-settled",
        action="store_true",
        help="Stop when a rollout was seen and one version answered 5 minutes alone.",
    )
    parser.add_argument("--log", type=Path, help="New file for the answers.")
    return parser


def main(argv: Sequence[str] | None = None, asker: Ask = ask) -> int:
    """Measure or read a log, print the report, and return 0 when there is one."""
    options = _parser().parse_args(argv)
    if options.report:
        answers = read_log(options.report)
    else:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = options.log or LOGS / f"measure-{options.host}-{stamp}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        stop = threading.Event()
        for name in (signal.SIGINT, signal.SIGTERM):
            signal.signal(name, lambda *_: stop.set())
        with path.open("x", encoding="utf-8") as log:
            recorder = Recorder(log)
            print(f"Log: {path}. Stop with Ctrl-C.", file=sys.stderr, flush=True)
            measure(options, recorder, stop, asker)
        answers = recorder.answers()
    if not answers:
        print("No answers.", file=sys.stderr)
        return 1
    print(report(answers))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
