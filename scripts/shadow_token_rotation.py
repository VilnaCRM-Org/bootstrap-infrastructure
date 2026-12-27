#!/usr/bin/env python3
"""Rotate one token of the shadow canary (S37.5, issue 731, FR-95, NFR-37).

* ``rotate`` makes a new value and opens the pull request with its ciphertext. It waits
  until a person has merged it and the guard accepts the value, and then gives the value
  to the holder. The value lives only in the memory of this process. A run that ends
  early breaks nothing: the holder still has the old value, which stays valid.
* ``repeat`` is for a run that ended between the merge and the holder: it replaces only
  ``current``, so the old value of the holder stays valid.
* ``retire`` opens the pull request that ends the old value, on the second day after.
* ``check`` fails when a token is older than 30 days. It needs no secret.

docs/shadow-canary.md has the setup. ``shadow-token-rotation.yml`` runs this file.
"""

from __future__ import annotations

import argparse
import os
import re
import secrets
import subprocess  # nosec B404 - only passed on to the fixed `gh secret set`
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from http.client import HTTPException
from pathlib import Path
from typing import Any

import platform_tree as pt
import yaml
from _cluster_secrets_contract import load_contract, stack_config, stack_fingerprint
from _cluster_secrets_errors import ClusterSecretsError
from _cluster_secrets_github import Gh
from _cluster_secrets_keys import fingerprint
from _release_http import GitHub, HttpError, default_opener
from _site_probe import SITES
from cryptography import x509
from platform_secrets_e2e import seal
from release_record import ORG

ISSUE = 731
HERE = f"{ORG}/bootstrap-infrastructure"
ROOT = Path(__file__).resolve().parents[1]
ENVIRONMENTS = ("test", "prod")
# Token in the values of the edge: its header, and the GitHub environment and the secret
# of its holder. `qa-agents` holds the tokens of both clusters, so there a token of prod
# ends with _PROD. The verification has an environment of its own for prod instead.
TOKENS = {
    "verify-shadow": ("x-vilna-shadow", "deployed-verify", "VERIFY_SHADOW_TOKEN"),
    "qa-agents-shadow": ("x-vilna-shadow", "qa-agents", "QA_SHADOW_TOKEN"),
    "qa-agents-synthetic": ("x-vilna-synthetic", "qa-agents", "QA_SYNTHETIC_TOKEN"),
}
VERIFY = "verify-shadow"
MAX_AGE = 30
# A date has no hour, so only the second day after it is surely 24 hours later.
OVERLAP = timedelta(days=2)
MERGE_WAIT = 35 * 60
GUARD_WAIT = 12 * 60
PAUSE = 20


class RotationError(Exception):
    """The rotation cannot go on; the message says what is still valid."""


@dataclass(frozen=True)
class Tokens:
    """The committed state of the tokens of one environment."""

    root: Path
    environment: str

    def path(self, addon: str) -> str:
        """Return the values file of an add-on in this environment."""
        return f"platform/addons/{addon}/values-{self.environment}.yaml"

    def _values(self, addon: str) -> dict[str, Any]:
        text = (self.root / self.path(addon)).read_text(encoding="utf-8")
        return yaml.safe_load(text) or {}

    def dates(self) -> dict[str, date]:
        """Return the day of each token; a malformed one is an error."""
        found = self._values("observability").get("rules", {}).get("shadowTokens", {})
        try:
            return {name: date.fromisoformat(str(day)) for name, day in found.items()}
        except ValueError as error:
            raise RotationError(f"{self.environment}: {error}") from None

    def sealed(self, token: str) -> dict[str, str]:
        """Return the ciphertexts of a token; refuse one that is not in use."""
        shadow = self._values("edge").get("shadow", {})
        value = shadow.get("tokens", {}).get(token, {})
        if not (shadow.get("enabled") and value.get("current")):
            raise RotationError(f"{token} is not in use in {self.environment}")
        return {age: value.get(age) or "" for age in ("current", "previous")}

    def write(self, token: str, sealed: Mapping[str, str], day: date | None) -> None:
        """Write the ciphertexts, the date and the digests of the two add-ons."""
        pair = ", ".join(f'{age}: "{sealed[age]}"' for age in ("current", "previous"))
        self._line("edge", rf"{token}: \{{.*\}}", f"{token}: {{{pair}}}")
        if day is not None:
            pattern = rf'{token}: ["\']?\d{{4}}-\d\d-\d\d["\']?'
            self._line("observability", pattern, f'{token}: "{day}"')
        for addon in ("edge", "observability") if day else ("edge",):
            self._digest(addon)

    def _line(self, addon: str, pattern: str, text: str) -> None:
        file = self.root / self.path(addon)
        old = file.read_text(encoding="utf-8")
        new, count = re.subn(rf"(?m)^( +){pattern}$", lambda m: m[1] + text, old)
        if count != 1:
            raise RotationError(
                f"{self.path(addon)} must have this token on exactly one line"
            )
        file.write_text(new, encoding="utf-8")

    def _digest(self, addon: str) -> None:
        file = self.root / "platform" / "versions.yaml"
        text = file.read_text(encoding="utf-8")
        old = yaml.safe_load(text)["addons"][addon]["chart"]["digest"]
        new = pt.tree_digest(self.root / "platform" / "addons" / addon)
        if text.count(old) != 1:
            raise RotationError(f"the digest of {addon} is not unique")
        file.write_text(text.replace(old, new), encoding="utf-8")


def services(root: Path, environment: str) -> list[str]:
    """Return the services that have the routes of the shadow canary."""
    found = [
        path.stem
        for path in sorted((root / "platform" / "tenancy" / "tenants").glob("*.yaml"))
        if yaml.safe_load(path.read_text(encoding="utf-8"))
        .get("shadow", {})
        .get(environment)
    ]
    if not found:
        raise RotationError(f"no service has the shadow canary in {environment}")
    return found


def holder(token: str, environment: str) -> tuple[str, str]:
    """Return the GitHub environment and the secret in which the holder reads it."""
    _, store, name = TOKENS[token]
    if environment != "prod":
        return store, name
    return (f"{store}-prod", name) if token == VERIFY else (store, f"{name}_PROD")


def certificate(root: Path, environment: str, pem: str) -> x509.Certificate:
    """Return the sealing certificate when it is the committed one of the cluster."""
    clusters = root / "pulumi" / "clusters"
    config = stack_config(clusters, load_contract(clusters), environment)
    try:
        found = x509.load_pem_x509_certificate(pem.encode())
    except ValueError:
        raise RotationError("the sealing certificate is not a certificate") from None
    if fingerprint(found) != stack_fingerprint(config):
        raise RotationError("the sealing certificate is not the committed one")
    return found


@dataclass(frozen=True)
class Guard:
    """Asks a site of the environment whether the guard accepts a value."""

    opener: Any
    url: str
    header: str

    def accepts(self, value: str) -> bool:
        """Return whether the guard lets the value pass, and refuses a random one.

        Without the second an answer of Cloudflare could look like one of the guard.
        """
        if self._ask(secrets.token_hex(32)) != 403:
            return False
        status = self._ask(value)
        return 200 <= status < 400 or status == 404

    def _ask(self, value: str) -> int:
        """Return the status, or 0 without an answer; no redirect gets the value."""
        request = urllib.request.Request(  # noqa: S310  # nosec B310 - fixed https URL
            self.url, headers={self.header: value, "User-Agent": "release-automation"}
        )
        try:
            with self.opener(request, timeout=15):
                return 200
        except urllib.error.HTTPError as error:
            return error.code
        except (OSError, HTTPException):
            return 0


@dataclass(frozen=True)
class Proposal:
    """Opens the pull request and waits for the person who merges it."""

    github: GitHub
    base: str
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep

    def open(self, root: Path, branch: str, title: str, body: str) -> int:
        """Send the changed files as one commit on ``base``."""
        paths = _changed(root, self.github, self.base)
        tree = self._post(
            "git/trees",
            {
                "base_tree": self.github.call(
                    "GET", f"repos/{HERE}/git/commits/{self.base}"
                )["tree"]["sha"],
                "tree": [
                    {"path": path, "mode": "100644", "type": "blob", "content": text}
                    for path, text in paths.items()
                ],
            },
        )
        commit = self._post(
            "git/commits",
            {"message": title, "tree": tree["sha"], "parents": [self.base]},
        )
        self._post("git/refs", {"ref": f"refs/heads/{branch}", "sha": commit["sha"]})
        pull = {"title": title, "head": branch, "base": "main", "body": body}
        return int(self._post("pulls", pull)["number"])

    def _post(self, path: str, payload: Mapping[str, Any]) -> Any:
        return self.github.call("POST", f"repos/{HERE}/{path}", payload)

    def merged(self, number: int) -> bool:
        """Wait for the merge; return False when it is closed or takes too long."""

        def ask() -> bool | None:
            try:
                pull = self.github.call("GET", f"repos/{HERE}/pulls/{number}")
            except HttpError as error:
                print(f"::warning::{error}")
                return None
            if pull["merged"]:
                return True
            return False if pull["state"] == "closed" else None

        return bool(self.until(ask, MERGE_WAIT))

    def until(self, ask: Callable[[], bool | None], limit: float) -> bool | None:
        """Repeat ``ask`` until it knows the answer or the time is over."""
        end = self.clock() + limit
        while (answer := ask()) is None and self.clock() + PAUSE < end:
            self.sleep(PAUSE)
        return answer


def _changed(root: Path, github: GitHub, base: str) -> dict[str, str]:
    """Return the files that differ from ``base``; only the values and the pins may."""
    names = ["platform/versions.yaml"]
    for environment in ENVIRONMENTS:
        tokens = Tokens(root, environment)
        names += [tokens.path("edge"), tokens.path("observability")]
    changed = {}
    for name in names:
        text = (root / name).read_text(encoding="utf-8")
        found = github.file(HERE, name, base)
        if found is None or found[0] != text:
            changed[name] = text
    return changed


@dataclass(frozen=True)
class Rotation:
    """One run for one token of one environment."""

    tokens: Tokens
    token: str
    today: date

    def propose(self, proposal: Proposal, sealed: Mapping[str, str], mode: str) -> int:
        """Write the change and open its pull request."""
        day = None if mode == "retire" else self.today
        self.tokens.write(self.token, sealed, day)
        where = f"{self.token} in {self.tokens.environment}"
        name = f"{self.tokens.environment}-{self.token}-{secrets.token_hex(4)}"
        body = (
            f"`{mode}` of the token `{self.token}` in {self.tokens.environment}. It"
            " changes only ciphertexts, the date and the chart digests.\n\n"
            "**Merge it within 35 minutes**, while `shadow-token-rotation.yml` waits."
            " Later, close it and start the run again (docs/shadow-canary.md).\n"
        )
        if mode == "retire":
            body = f"Ends the old value of `{self.token}`. The new one is in use.\n"
        title = f"chore(#{ISSUE}): {mode} the token {where}"
        return proposal.open(self.tokens.root, f"shadow-token/{name}", title, body)

    def retire(self, proposal: Proposal) -> str:
        """End the old value when it was valid for at least 24 hours."""
        sealed = self.tokens.sealed(self.token)
        if not sealed["previous"]:
            return f"{self.token} has no old value; nothing to do"
        issued = self.tokens.dates().get(self.token)
        if issued is None or self.today < issued + OVERLAP:
            day = "?" if issued is None else issued + OVERLAP
            raise RotationError(f"the old value of {self.token} is needed until {day}")
        number = self.propose(proposal, {**sealed, "previous": ""}, "retire")
        return f"https://github.com/{HERE}/pull/{number} ends the old value"

    def rotate(
        self,
        proposal: Proposal,
        cert: x509.Certificate,
        guard: Guard,
        give: Callable[[str], None],
        repeat: bool = False,
    ) -> str:
        """Bring a new value into the guard, and then to the holder."""
        sealed = self.tokens.sealed(self.token)
        if sealed["previous"] and not repeat:
            raise RotationError(f"retire the old value of {self.token} first")
        if repeat and not sealed["previous"]:
            # It would end the only value that the holder has.
            raise RotationError(f"nothing of {self.token} to repeat: start `rotate`")
        value = secrets.token_hex(32)
        # Before anything else: the log of the run replaces the value from here on.
        print(f"::add-mask::{value}", flush=True)
        new = seal(cert, "edge", "shadow-guard", value.encode())
        old = sealed["previous" if repeat else "current"]
        mode = "repeat" if repeat else "rotate"
        number = self.propose(proposal, {"current": new, "previous": old}, mode)
        print(f"::notice::merge https://github.com/{HERE}/pull/{number}", flush=True)
        if not proposal.merged(number):
            raise RotationError(
                f"#{number} is not merged; close it. The holder keeps the old value,"
                " which is still valid"
            )
        if not proposal.until(lambda: guard.accepts(value) or None, GUARD_WAIT):
            raise RotationError(
                "the guard does not accept the new value. The holder keeps the one it"
                " has: the old one is still valid, but one from a rotation that had"
                " finished is not. Look at the SealedSecret shadow-guard, then start"
                " the run with `repeat`"
            )
        give(value)
        return f"{self.token} in {self.tokens.environment} is new; retire the old value"


def too_old(root: Path, today: date) -> list[str]:
    """Return one line for each token that is older than 30 days."""
    lines = []
    for environment in ENVIRONMENTS:
        for token, issued in Tokens(root, environment).dates().items():
            age = (today - issued).days
            print(f"{environment} {token}: {age} days")
            if age > MAX_AGE:
                lines.append(f"{token} in {environment} is {age} days old")
    return lines


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Rotate a token of the shadow canary.")
    commands = parser.add_subparsers(dest="mode", required=True)
    commands.add_parser("check")
    for mode in ("rotate", "repeat", "retire"):
        command = commands.add_parser(mode)
        command.add_argument("--environment", choices=ENVIRONMENTS, required=True)
        command.add_argument("--token", choices=sorted(TOKENS), required=True)
    parser.add_argument("--root", type=Path, default=ROOT)
    return parser


def _run(args: argparse.Namespace, env: Mapping[str, str], opener: Any) -> str:
    today = datetime.now(UTC).date()
    if args.mode == "check":
        found = too_old(args.root, today)
        if found:
            raise RotationError("; ".join(found))
        return "no token is older than 30 days"
    if not env.get("GH_TOKEN") or not env.get("GITHUB_SHA"):
        raise RotationError("GH_TOKEN and GITHUB_SHA must be set")
    tokens = Tokens(args.root, args.environment)
    rotation = Rotation(tokens, args.token, today)
    proposal = Proposal(GitHub(env["GH_TOKEN"], opener), env["GITHUB_SHA"])
    if args.mode == "retire":
        return rotation.retire(proposal)
    if not env.get("HOLDER_TOKEN"):
        raise RotationError("HOLDER_TOKEN must be set")
    header = TOKENS[args.token][0]
    store, secret = holder(args.token, args.environment)
    users = services(args.root, args.environment)
    repositories = users if args.token == VERIFY else ["qa-hooks"]
    site = SITES[users[0]][args.environment][0]

    def give(value: str) -> None:
        for repository in repositories:
            Gh(_runner(env["HOLDER_TOKEN"]), f"{ORG}/{repository}").set_secret(
                store, secret, value
            )

    cert = certificate(args.root, args.environment, env.get("SEALING_CERT_PEM", ""))
    guard = Guard(opener, f"https://{site}/", header)
    return rotation.rotate(proposal, cert, guard, give, args.mode == "repeat")


def _runner(token: str) -> Any:
    """Return ``subprocess.run`` with the token of the holders in place of ours."""

    def run(argv: Sequence[str], **options: Any) -> Any:
        environment = {**os.environ, "GH_TOKEN": token}
        return subprocess.run(argv, env=environment, **options)  # noqa: PLW1510  # nosec B603

    return run


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] = os.environ,
    opener: Any = None,
) -> int:
    """Run one command; an expected problem prints one error and returns 1."""
    args = _parser().parse_args(argv)
    try:
        print(_run(args, env, opener or default_opener()))
    except (RotationError, HttpError, ClusterSecretsError, pt.UsageError) as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
