#!/usr/bin/env python3
"""Asks a running gateway whether it keeps two contracts. No gateway has them yet.

* ``tenant`` is the refusal test of S37.17 (docs/qa-hooks.md, "The refusal test"). It
  deletes an id that does not exist in a tenant that is not synthetic, first without and
  then with the synthetic token. Only 403 for the second one passes, and only when reads
  with the token get 404 before and after it. A broken guard cannot change data that way.
* ``shadow`` checks the hosts ``api`` and ``shadow-api`` (S37.8, docs/shadow-canary.md).

A token comes from a file and goes only to these hosts, over HTTPS, and no redirect is
followed. No message holds a token.
"""

from __future__ import annotations

import argparse
import re
import secrets
import sys
import urllib.error
import urllib.request
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path

from _release_http import Opener, default_opener

DOMAINS = {"test": "vilnacrmtest.com", "prod": "vilnacrm.com"}
TOKEN_RE = re.compile(r"[0-9a-f]{64}")
BEARER_RE = re.compile(r"[A-Za-z0-9._~+/=-]+")
SHADOW, SYNTHETIC = "x-vilna-shadow", "x-vilna-synthetic"
TIMEOUT = 15


class ConformanceError(Exception):
    """The check could not run or the contract is broken."""


@dataclass(frozen=True)
class Answer:
    """What the checks need of an answer; the header names are in small letters."""

    status: int
    headers: Mapping[str, str]


@dataclass(frozen=True)
class Gateway:
    """The hosts of one environment."""

    environment: str
    opener: Opener

    def ask(
        self, host: str, path: str, headers: Mapping[str, str], method: str = "GET"
    ) -> Answer:
        """Send one request; an HTTP error status is an answer too."""
        url = f"https://{host}.{DOMAINS[self.environment]}{path}"
        call = urllib.request.Request(url, headers=dict(headers), method=method)
        try:
            with self.opener(call, timeout=TIMEOUT) as got:
                status, found = got.status, got.headers
        except urllib.error.HTTPError as error:
            status, found = error.code, error.headers
        except (OSError, HTTPException) as error:
            raise ConformanceError(f"{host}: {type(error).__name__}") from None
        return Answer(status, {key.lower(): text for key, text in found.items()})


def token(path: Path, form: re.Pattern[str] = TOKEN_RE) -> str:
    """Read one token; the message does not repeat what is in the file."""
    text = path.read_text(encoding="utf-8").strip()
    if not form.fullmatch(text):
        raise ConformanceError(f"{path.name} holds no token of the right form")
    return text


def tenant(gateway: Gateway, path: str, bearer: str, qa_token: str) -> list[str]:
    """Return the problems of the refusal test; ``path`` holds the word ``{id}``."""
    if path.count("{id}") != 1 or not path.endswith("/{id}") or "?" in path:
        raise ConformanceError("the path must end with /{id} and have no query")
    # A random id on every run, so nobody can have created it.
    target = path.replace("{id}", str(uuid.uuid4()))
    account = {"authorization": f"Bearer {bearer}"}
    found = gateway.ask("api", target, account).status
    if found != 404:
        raise ConformanceError(f"the id must not exist: got {found}, not 404. Stopped")
    # Without the token the same delete must reach the service. Otherwise something else
    # refuses it, such as the role of the account, and a 403 would prove nothing.
    plain = gateway.ask("api", target, account, "DELETE").status
    if plain != 404:
        text = f"the same delete without the token got {plain}, not 404. Stopped"
        raise ConformanceError(text)
    sent = {**account, SYNTHETIC: qa_token}
    # A token that is not valid gets 403 for everything, a valid one may read.
    read = gateway.ask("api", target, sent).status
    if read != 404:
        text = f"a read with the token got {read}, not 404: is it valid? Stopped"
        raise ConformanceError(text)
    status = gateway.ask("api", target, sent, "DELETE").status
    if status != 403:
        return [f"the write came through to the service: got {status}, not 403"]
    # Once more with a new id, which no cache knows: the token must still be valid.
    fresh = path.replace("{id}", str(uuid.uuid4()))
    read = gateway.ask("api", fresh, sent).status
    if read != 404:
        raise ConformanceError(f"a last read with the token got {read}, not 404")
    return []


def shadow(gateway: Gateway, path: str, shadow_token: str) -> list[str]:
    """Return the problems of the shadow path of the gateway."""
    problems = []
    for host in ("shadow-api", "api"):
        good = gateway.ask(host, path, {SHADOW: shadow_token})
        if good.status != 200:
            problems.append(f"{host}: a valid token gets {good.status}, not 200")
        control = good.headers.get("cache-control", "").lower().split(",")
        if "no-store" not in [item.strip() for item in control]:
            problems.append(f"{host}: the shadow answer lacks Cache-Control: no-store")
        if any(name.startswith("x-vilna-") for name in good.headers):
            problems.append(f"{host}: the answer has a header x-vilna-")
        wrong = gateway.ask(host, path, {SHADOW: secrets.token_hex(32)}).status
        if wrong != 403:
            problems.append(f"{host}: a wrong token gets {wrong}, not 403")
    usual = gateway.ask("api", path, {"x-vilna-made-up": "1"}).status
    if usual != 200:
        problems.append(f"api: a request without a token gets {usual}, not 200")
    return problems


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Check the contracts of the gateway.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("tenant", "shadow"):
        command = commands.add_parser(name)
        command.add_argument("--environment", choices=sorted(DOMAINS), required=True)
        command.add_argument("--path", required=True, help="starts with /")
        command.add_argument("--token-file", type=Path, required=True)
    commands.choices["tenant"].add_argument("--bearer-file", type=Path, required=True)
    return parser


def _run(args: argparse.Namespace, opener: Opener) -> list[str]:
    # Without the slash the text could become a part of the name of the host.
    if not re.fullmatch(r"/[A-Za-z0-9/{}._~-]*", args.path):
        raise ConformanceError("the path must start with / and hold no special sign")
    gateway, value = Gateway(args.environment, opener), token(args.token_file)
    if args.command == "shadow":
        return shadow(gateway, args.path, value)
    bearer = token(args.bearer_file, BEARER_RE)
    return tenant(gateway, args.path, bearer, value)


def main(argv: Sequence[str] | None = None, opener: Opener | None = None) -> int:
    """Exit 1 when the contract is broken or the check could not run."""
    args = _parser().parse_args(argv)
    try:
        problems = _run(args, opener or default_opener())
    except ConformanceError as error:
        problems = [str(error)]
    for problem in problems:
        print(f"::error::{problem}", file=sys.stderr)
    if not problems:
        print(f"the contract {args.command} holds in {args.environment}")
    return int(bool(problems))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
