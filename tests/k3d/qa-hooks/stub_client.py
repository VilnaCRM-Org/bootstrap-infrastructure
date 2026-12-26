"""Stub of a QA client for the rehearsal of S37.21 (T37.21.1, issue 747).

It uses only the hooks of ``docs/qa-hooks.md`` and decides nothing by itself. Without
``--live`` it prints what it would send. With ``--live`` it needs ``gh`` with a token of
the App ``vilna-qa``, and for ``variant`` the token in ``QA_SHADOW_TOKEN``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from pathlib import Path

HOOKS = "VilnaCRM-Org/qa-hooks"
PLATFORM = "VilnaCRM-Org/bootstrap-infrastructure"
FORBIDDEN = ("promote.yml", "service-rollback.yml")
ZONES = ("vilnacrmtest.com", "vilnacrm.com")
# A dispatch on this ref starts nothing, not even for an identity that may dispatch.
NO_REF = "qa-hooks-refusal-test"
MAX_PAGE = 5 * 1024 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the token to another host."""

    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        return None


def dispatch(repo: str, workflow: str, ref: str, inputs: dict[str, str]) -> list[str]:
    """Return the ``gh`` command that starts a workflow."""
    path = f"repos/{repo}/actions/workflows/{workflow}/dispatches"
    fields = [f"inputs[{name}]={value}" for name, value in inputs.items()]
    command = ["gh", "api", "--method", "POST", path, "-f", f"ref={ref}"]
    return command + [part for field in fields for part in ("-f", field)]


def variant(url: str, choice: str, expect: str, live: bool) -> int:
    """Ask one own host for a forced variant and look for its text."""
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    own = any(host == zone or host.endswith(f".{zone}") for zone in ZONES)
    if parts.scheme != "https" or not own:
        print("refused: the headers go only to our own hosts over HTTPS")
        return 1
    print(f"GET {url} with x-vilna-shadow and x-vilna-variant: {choice}")
    if not live:
        return 0
    headers = {
        "x-vilna-shadow": os.environ["QA_SHADOW_TOKEN"],
        "x-vilna-variant": choice,
    }
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=30) as got:
            served = expect in got.read(MAX_PAGE).decode("utf-8", "replace")
            print(f"HTTP {got.status}, the text is {'' if served else 'NOT '}there")
            return 0 if served else 1
    except urllib.error.HTTPError as error:
        print(f"HTTP {error.code}")
        return 1


def send(command: list[str], live: bool, denied: bool) -> int:
    """Print the command and, when live, compare the answer with the expected one."""
    print(json.dumps(command))
    if not live:
        return 0
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    if not denied:
        print("sent" if done.returncode == 0 else done.stderr.strip())
        return done.returncode
    refused = re.search(r"\(HTTP 403\)", done.stderr) is not None
    print("denied, as it must be" if refused else f"NOT DENIED: {done.stderr.strip()}")
    return 0 if refused else 1


def main(argv: Sequence[str] | None = None) -> int:
    """Run one hook."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--live", action="store_true", help="send it, no dry run")
    hooks = parser.add_subparsers(dest="hook", required=True)
    hooks.add_parser("finding").add_argument("payload", type=Path)
    kill = hooks.add_parser("kill")
    for name in ("repository", "experiment", "environment", "reason"):
        kill.add_argument(name)
    forced = hooks.add_parser("variant")
    forced.add_argument("url")
    forced.add_argument("choice", help="<experiment>=<variant>")
    forced.add_argument("--expect", required=True, help="text of this variant only")
    hooks.add_parser("denied").add_argument("workflow", choices=FORBIDDEN)
    args = parser.parse_args(argv)
    if args.hook == "variant":
        return variant(args.url, args.choice, args.expect, args.live)
    if args.hook == "denied":
        return send(dispatch(PLATFORM, args.workflow, NO_REF, {}), args.live, True)
    if args.hook == "finding":
        workflow = "qa-finding.yml"
        inputs = {"payload": args.payload.read_text(encoding="utf-8")}
    else:
        workflow = "flag-kill.yml"
        names = ("repository", "experiment", "environment", "reason")
        inputs = {name: getattr(args, name) for name in names}
    return send(dispatch(HOOKS, workflow, "main", inputs), args.live, False)


if __name__ == "__main__":
    sys.exit(main())
