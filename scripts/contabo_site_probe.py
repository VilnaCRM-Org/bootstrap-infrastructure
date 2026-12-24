"""External probe of every hostname that the clusters stacks publish (issue 392).

The host list comes from the committed ``Pulumi.<stack>.yaml`` files through the
pre-apply guard, so a new host is probed without a change here:

* a served public host with a page (apex, www, app, uptime) must answer 200;
* a host behind Cloudflare Access must redirect a visitor without a login to the
  login page of our own Access team, so a lost or foreign login is found as well.

An Access team belongs to a Cloudflare account. Only the test stack names it
(``statusPage.teamDomain``), and it counts for every stack of the same account.

Read-only, no credentials. Exit code 0 when every host is good, 1 otherwise.
"""

from __future__ import annotations

import argparse
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path

import contabo_preapply_guard as guard
from _release_http import Opener, default_opener

LOGIN_DOMAIN = ".cloudflareaccess.com"
TIMEOUT = 15
ATTEMPTS = 3
PAUSE = 20
# The other public hosts (api, shadow-api, flags) have no page to ask for.
PAGE_KEYS = frozenset({"apex", "www", "app", "uptime"})


@dataclass(frozen=True)
class Target:
    """One hostname and whether it must ask for a login, and of which team."""

    host: str
    login: bool
    team: str | None = None


def access_teams(configs: Sequence[guard.StackConfig]) -> dict[str, str]:
    """Return the Access team of each Cloudflare account that a stack names."""
    return {
        config.account_id: config.status_access_team
        for config in configs
        if config.account_id and config.status_access_team
    }


def targets(config: guard.StackConfig, teams: Mapping[str, str]) -> list[Target]:
    """Return the hosts that this stack publishes."""
    found = []
    for (type_token, name), item in guard.zero_trust_expected(config).items():
        if type_token == guard.ZT_ACCESS_APPLICATION_TYPE:
            team = teams.get(str(config.account_id))
            found.append(Target(item.inputs["domain"], True, team))
        elif name.startswith("zt-dns-public-") and config.public_serve:
            if name.removeprefix("zt-dns-public-") in PAGE_KEYS:
                found.append(Target(item.inputs["name"], False))
    return sorted(found, key=lambda target: target.host)


def _answer(opener: Opener, host: str) -> tuple[int, str]:
    """Return the status and the redirect host of one request."""
    headers = {"User-Agent": "vilna-site-probe", "Cache-Control": "no-cache"}
    call = urllib.request.Request(f"https://{host}/", headers=headers)
    try:
        with opener(call, timeout=TIMEOUT) as got:
            return got.status, ""
    except urllib.error.HTTPError as error:
        location = error.headers.get("Location") or ""
        return error.code, urllib.parse.urlsplit(location).hostname or ""


def problem(opener: Opener, target: Target) -> str | None:
    """Return what is wrong with one host, or None."""
    try:
        status, location = _answer(opener, target.host)
    except (OSError, HTTPException, ValueError) as error:
        return type(error).__name__
    if not target.login:
        return None if status == 200 else f"status {status}, expected 200"
    if target.team is None:
        return "no stack file names the Access team of its account"
    if status == 302 and location == f"{target.team}{LOGIN_DOMAIN}":
        return None
    return f"status {status}, expected the redirect to the Access login"


def probe(opener: Opener, target: Target, pause: Callable[[float], None]) -> str | None:
    """Return the last problem after a few attempts, or None at the first success."""
    found = None
    for attempt in range(ATTEMPTS):
        if attempt:
            pause(PAUSE)
        found = problem(opener, target)
        if found is None:
            return None
    return found


def main(argv: Sequence[str] | None = None) -> int:
    """Probe the hosts of the given stack files and print one line per host."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args(argv)
    opener, failed = default_opener(), False
    configs = {path: guard.load_stack_config(path) for path in args.files}
    teams = access_teams(list(configs.values()))
    for path, config in configs.items():
        found = targets(config, teams)
        if not found:
            failed = True
            print(f"- {path.name}: no published host found")
        for target in found:
            result = probe(opener, target, time.sleep)
            failed = failed or result is not None
            print(f"- {target.host}: {result or 'ok'}")
    return 1 if failed else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
