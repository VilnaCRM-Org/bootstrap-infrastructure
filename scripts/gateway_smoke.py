#!/usr/bin/env python3
"""Ask the public API gateway of one environment, by hand and read-only (issue 356).

``test`` is behind Cloudflare Access. Put the token of your own login into
``CF_ACCESS_TOKEN`` (docs/cloudflare-access.md, "API gateway"). It goes only to that
host, never through a redirect, and is never printed. ``prod`` needs no login.

Exit code 0 when every check is good, 1 when one is not, 2 when the call is wrong.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Sequence

import _gateway_probe as gateway
from _release_http import default_opener

HOSTS = {"test": "api.vilnacrmtest.com", "prod": "api.vilnacrm.com"}
TOKEN = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the checks against one host and print one line for each."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("environment", choices=sorted(HOSTS))
    args = parser.parse_args(argv)
    login = ""
    if args.environment == "test":
        login = os.environ.get("CF_ACCESS_TOKEN", "").strip()
        if not TOKEN.fullmatch(login):
            parser.error("CF_ACCESS_TOKEN must hold the token of your Access login")
    found = gateway.results(default_opener(), HOSTS[args.environment], login)
    for name, text in found:
        print(f"- {name}: {text or 'ok'}")
    return 1 if any(text for _, text in found) else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
