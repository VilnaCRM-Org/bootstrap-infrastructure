"""External probe of every hostname that the clusters stacks publish (issue 392).

The host list comes from the committed ``Pulumi.<stack>.yaml`` files through the
pre-apply guard, so a new host is probed without a change here:

* a served public host with a page (apex, www, app) must answer 200;
* the uptime page, which runs in test under a host of the prod zone, must answer 200 as
  long as the test stack has its route;
* the host ``api`` must answer like the API gateway (``_gateway_probe.py``), once a
  stack file lists it. In test it must ask a visitor for the login instead;
* a host behind Cloudflare Access must redirect a visitor without a login to the
  login page of our own Access team, so a lost or foreign login is found as well;
* the host with a login for agents (managed OAuth) may also refuse with 401, because
  Access takes a client that is no browser for an agent. The answer must then point to
  the login data below the host itself. It does not name the team. The path of the
  agents is probed as well, because an application for one path could open it alone.

An Access team belongs to a Cloudflare account. The stack that names it
(``teamDomain`` of ``statusPage`` or ``clusterView``) counts for every stack of the
same account.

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
from functools import partial
from http.client import HTTPException
from pathlib import Path

import _gateway_probe as gateway
import contabo_preapply_guard as guard
from _release_http import Opener, default_opener

LOGIN_DOMAIN = ".cloudflareaccess.com"
TIMEOUT = 15
ATTEMPTS = 3
PAUSE = 20
# Seconds for all hosts together. The job in contabo-site-probe.yml ends after 20
# minutes, and it must still write its issue when no host answers. Each stack file has
# an equal share, and the next one gets what is left: an outage of test hides no prod.
BUDGET = 840
# The other public hosts (shadow-api, flags) have no page to ask for.
PAGE_KEYS = frozenset({"apex", "www", "app"})
GATEWAY_KEY = "api"
GATEWAY_LOGIN = f"zt-app-{GATEWAY_KEY}"
TEST_STACK = "rehearsal"

# Radar serves its read-only tools for agents here (docs/kube-access.md).
AGENT_PATH = "/mcp-readonly"


@dataclass(frozen=True)
class Target:
    """One hostname and whether it must ask for a login, and of which team."""

    host: str
    login: bool
    team: str | None = None
    agents: bool = False
    path: str = "/"
    gateway: bool = False


def access_teams(configs: Sequence[guard.StackConfig]) -> dict[str, str]:
    """Return the Access team of each Cloudflare account that a stack names."""
    return {
        config.account_id: team
        for config in configs
        for team in (config.view_access_team, config.status_access_team)
        if config.account_id and team
    }


def _uptime_targets(rules: Sequence[Mapping[str, object]]) -> list[Target]:
    """Return the uptime page if these rules of a tunnel lead to it."""
    hosts = {rule.get("hostname") for rule in rules}
    host = guard.ZT_UPTIME_HOST
    return [Target(host, False)] if host in hosts else []


def _public_targets(key: str, host: str, team: str | None, test: bool) -> list[Target]:
    """Return the checks of one public host; some have nothing to ask for.

    The gateway of test is only for people with a login. So it is good only while it
    asks for that, whatever the stack file declares.
    """
    if key == GATEWAY_KEY:
        return [Target(host, True, team) if test else Target(host, False, gateway=True)]
    return [Target(host, False)] if key in PAGE_KEYS else []


def targets(config: guard.StackConfig, teams: Mapping[str, str]) -> list[Target]:
    """Return the hosts that this stack publishes."""
    found: list[Target] = []
    for (type_token, name), item in guard.zero_trust_expected(config).items():
        if name == GATEWAY_LOGIN and GATEWAY_KEY not in config.public_hosts:
            # The login exists one apply before the name.
            continue
        if type_token == guard.ZT_ACCESS_APPLICATION_TYPE:
            team = teams.get(str(config.account_id))
            agents = "oauthConfiguration" in item.inputs
            for path in ("/", AGENT_PATH) if agents else ("/",):
                found.append(Target(item.inputs["domain"], True, team, agents, path))
        elif type_token == guard.ZT_TUNNEL_CONFIG_TYPE:
            found.extend(_uptime_targets(item.inputs["config"]["ingresses"]))
        elif name.startswith("zt-dns-public-") and config.public_serve:
            key = name.removeprefix("zt-dns-public-")
            host, team = item.inputs["name"], teams.get(str(config.account_id))
            test = config.stack == TEST_STACK
            found.extend(_public_targets(key, host, team, test))
    return sorted(set(found), key=lambda target: (target.host, target.path))


def _answer(opener: Opener, address: str) -> tuple[int, str, str]:
    """Return the status, the redirect host and the login challenge of one request."""
    headers = {
        "User-Agent": "vilna-site-probe",
        "Accept": "text/html",
        "Cache-Control": "no-cache",
    }
    call = urllib.request.Request(f"https://{address}", headers=headers)
    try:
        with opener(call, timeout=TIMEOUT) as got:
            return got.status, "", ""
    except urllib.error.HTTPError as error:
        location = error.headers.get("Location") or ""
        challenge = error.headers.get("WWW-Authenticate") or ""
        return error.code, urllib.parse.urlsplit(location).hostname or "", challenge


def _agent_login(status: int, challenge: str, host: str) -> bool:
    """Return whether the answer is the 401 of managed OAuth for this host."""
    text = challenge.lower()
    return (
        status == 401
        and text.startswith("bearer ")
        and f"https://{host}/.well-known/" in text
    )


def problem(opener: Opener, target: Target) -> str | None:
    """Return what is wrong with one host, or None."""
    if target.gateway:
        return gateway.problem(opener, target.host)
    try:
        status, location, challenge = _answer(opener, target.host + target.path)
    except (OSError, HTTPException, ValueError) as error:
        return type(error).__name__
    if not target.login:
        return None if status == 200 else f"status {status}, expected 200"
    if target.team is None:
        return "no stack file names the Access team of its account"
    if status == 302 and location == f"{target.team}{LOGIN_DOMAIN}":
        return None
    if target.agents and _agent_login(status, challenge, target.host):
        return None
    return f"status {status}, expected the redirect to the Access login"


def probe(
    opener: Opener,
    target: Target,
    pause: Callable[[float], None],
    late: Callable[[], bool] = lambda: False,
) -> str | None:
    """Return the last problem after a few attempts, or None at the first success.

    A run that is ``late`` starts no new attempt. A host never asked is a problem.
    """
    found: str | None = "not asked, the run took too long"
    for attempt in range(ATTEMPTS):
        if late():
            break
        if attempt:
            pause(PAUSE)
        found = problem(opener, target)
        if found is None:
            return None
    return found


def _after(end: float) -> bool:
    """Return whether this moment has passed."""
    return time.monotonic() > end


def main(argv: Sequence[str] | None = None) -> int:
    """Probe the hosts of the given stack files and print one line per host."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args(argv)
    opener, failed = default_opener(), False
    configs = {path: guard.load_stack_config(path) for path in args.files}
    teams = access_teams(list(configs.values()))
    start = time.monotonic()
    for number, (path, config) in enumerate(configs.items(), start=1):
        end = start + BUDGET * number / len(configs)
        found = targets(config, teams)
        if not found:
            failed = True
            print(f"- {path.name}: no published host found")
        for target in found:
            late = partial(_after, end)
            result = probe(opener, target, time.sleep, late)
            failed = failed or result is not None
            print(f"- {target.host}{target.path.rstrip('/')}: {result or 'ok'}")
    return 1 if failed else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
