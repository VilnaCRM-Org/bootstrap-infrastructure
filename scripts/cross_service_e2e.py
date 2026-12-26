"""The cross-service suite against test (S36.3, issue 685).

One synthetic visitor registers, a client gets a token, a call goes through the gateway
to the new user, and the notification about the registration appears. Paths and fields
are those of the contract of the user service. No contract names the address of the
notification yet, so it is a setting, and without it the suite fails.

A step that fails is tried once more. The report names both attempts, but never a body,
a token or an address of a person. Only the API of test can be the target.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
import time
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from _release_http import Call, HttpError, Opener, default_opener, request

API = "https://api.vilnacrmtest.com"
STEPS = ("registration", "token", "gateway", "notification")
ATTEMPTS = 2
RETRY_PAUSE = 10
# The event passes a queue, so one attempt looks for it several times.
POLLS = 12
POLL_PAUSE = 5
TOKEN_RE = re.compile(r"[A-Za-z0-9._~+/=-]+")
ID_RE = re.compile(r"[0-9A-Za-z-]{1,64}")
PATH_RE = re.compile(r"/[0-9A-Za-z/_.?=&{}-]{1,200}")
SETTINGS = ("E2E_CLIENT_ID", "E2E_CLIENT_SECRET", "E2E_NOTIFICATION_PATH")


class StepError(Exception):
    """A step did not do what it should; the message holds nothing from an answer."""


@dataclass
class Visitor:
    """The state that one step hands to the next."""

    opener: Opener
    settings: Mapping[str, str]
    sleep: Callable[[float], None]
    known: dict[str, str] = field(default_factory=dict)

    def _ask(self, method: str, path: str, payload: Any = None) -> Any:
        headers = {"Accept": "application/json", "User-Agent": "vilna-e2e"}
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload).encode()
        if "token" in self.known:
            headers["Authorization"] = f"Bearer {self.known['token']}"
        data = request(self.opener, Call(f"{API}{path}", method, headers, body))
        try:
            return json.loads(data)
        except (ValueError, RecursionError):
            raise StepError("the answer is no JSON") from None

    def registration(self) -> None:
        """Register a new synthetic user; every attempt has an address of its own."""
        email = f"e2e-{secrets.token_hex(8)}@example.com"
        password = f"E2e-{secrets.token_hex(12)}-1"
        payload = {"email": email, "initials": "E2E Synthetic", "password": password}
        found = _text(self._ask("POST", "/api/users", payload), "id")
        if not ID_RE.fullmatch(found):
            raise StepError("the answer holds no usable id")
        self.known |= {"id": found, "email": email}

    def token(self) -> None:
        """Get a token for the client of the suite."""
        payload = {
            "grant_type": "client_credentials",
            "client_id": self.settings["E2E_CLIENT_ID"],
            "client_secret": self.settings["E2E_CLIENT_SECRET"],
        }
        answer = self._ask("POST", "/api/oauth/token", payload)
        token = _text(answer, "access_token")
        # An error about a wrong header would show the token in the log.
        if not TOKEN_RE.fullmatch(token):
            raise StepError("the answer holds no usable access_token")
        self.known["token"] = token

    def gateway(self) -> None:
        """Read the new user through the gateway with the token."""
        answer = self._ask("GET", f"/api/users/{self.known['id']}")
        if _text(answer, "email") != self.known["email"]:
            raise StepError("the gateway returned another user")

    def notification(self) -> None:
        """Wait until the notification about the new user can be read."""
        name = urllib.parse.quote(self.known["id"], safe="")
        path = self.settings["E2E_NOTIFICATION_PATH"].replace("{id}", name)
        for poll in range(POLLS):
            if poll:
                self.sleep(POLL_PAUSE)
            try:
                if self.known["id"] in json.dumps(self._ask("GET", path)):
                    return
            except HttpError as error:
                if error.status != 404:
                    raise
        raise StepError("no notification names the new user")


def _text(answer: Any, key: str) -> str:
    value = answer.get(key) if isinstance(answer, dict) else None
    if not isinstance(value, str) or not value:
        raise StepError(f"the answer holds no {key}")
    return value


def _attempt(step: Callable[[], None]) -> str:
    """Run a step once; return what was wrong, or ``""``."""
    try:
        step()
    except (HttpError, StepError) as error:
        return str(error)
    return ""


def _passes(name: str, visitor: Visitor, report: list[str]) -> bool:
    """Run a step until it passes, at most ``ATTEMPTS`` times; report each attempt."""
    for attempt in range(1, ATTEMPTS + 1):
        if attempt > 1:
            visitor.sleep(RETRY_PAUSE)
        problem = _attempt(getattr(visitor, name))
        report.append(f"| {name} | {attempt} | {problem or 'ok'} |")
        if not problem:
            return True
    return False


def run(visitor: Visitor) -> tuple[str, list[str]]:
    """Run the steps in turn; return the failed one, or ``""``, and the report."""
    report = ["| Step | Attempt | Result |", "| --- | --- | --- |"]
    for name in STEPS:
        if not _passes(name, visitor, report):
            return name, report
    return "", report


def settings_problem(env: Mapping[str, str]) -> str:
    """Return why the suite cannot start, or ``""``; name no value."""
    missing = [name for name in SETTINGS if not env.get(name)]
    if missing:
        return f"not set: {', '.join(missing)}"
    path = env["E2E_NOTIFICATION_PATH"]
    if not PATH_RE.fullmatch(path) or path.startswith("//") or "{id}" not in path:
        return "E2E_NOTIFICATION_PATH must be a path of the API that holds {id}"
    return ""


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] = os.environ,
    opener: Opener | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Run the suite and write the report; return 1 when a step failed twice."""
    parser = argparse.ArgumentParser(description="Cross-service suite against test.")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    problem = settings_problem(env)
    if problem:
        print(f"::error::{problem}", file=sys.stderr)
        return 1
    failed, report = run(Visitor(opener or default_opener(), env, sleep))
    args.report.write_text("\n".join(report) + "\n", encoding="utf-8")
    if failed:
        print(f"::error::the step {failed} failed twice", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
