#!/usr/bin/env python3
"""Show that the API gateway of test limits one client address (issue 356).

By hand only, and only for ``https://api.vilnacrmtest.com``: 40 seconds with up to 2,600
requests a second from this computer. It needs Docker and, in ``CF_ACCESS_TOKEN``, the
token of your own Access login, which is never printed. The first answer that is not the
expected one stops the load (docs/gateway-check.md, "The limit of the gateway itself").

Exit code 0 when the gateway limits at the expected rate, 1 when it does not or an error
stopped the run, 2 when the call is wrong, 3 when something else was the limit.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess  # nosec B404
import sys
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import yaml
from _gateway_probe import TOKEN

ROOT = Path(__file__).resolve().parents[1]
URL = "https://api.vilnacrmtest.com"
LIMIT = 2000
# What may pass in a second, for the clocks and the way through the tunnel.
LOWEST, HIGHEST = LIMIT * 0.9, LIMIT * 1.1
# With fewer requests than HIGHEST: more 429 than a burst of a stalled sender explains.
MANY = 0.1
# 40 seconds of load, one request before it and the last answers after it.
LONGEST = 70
PROVEN, WRONG, OTHER_LIMIT = 0, 1, 3

ERRORS = {
    "login": "Cloudflare Access asked for a login; get a new token",
    "tunnel": "Cloudflare got no answer from the cluster",
    "edge": "the edge answered instead of the gateway",
    "gateway": "the gateway gave an answer that is neither 401 nor its limit",
    "foreign": "an answer did not come through Cloudflare",
    "no_answer": "a request got no answer within 10 seconds",
}


def command(name: str) -> list[str]:
    """Return the call of k6, with the image that the library chart pins."""
    values = yaml.safe_load((ROOT / "charts/vilna-service/values.yaml").read_text())
    image = values["syntheticLoad"]["image"]
    script = f"{ROOT / 'scripts/gateway_limit.js'}:/gateway_limit.js:ro"
    return [
        *("docker", "run", "--rm", "--name", name, "--read-only"),
        *("--cap-drop", "ALL", "--tmpfs", "/tmp", "-v", script),  # nosec B108
        # Only the names: the token must not stand in the list of processes.
        *("-e", "CF_ACCESS_TOKEN", "-e", "K6_LOG_OUTPUT=none"),
        f"{image['repository']}@{image['digest']}",
        *("run", "--quiet", "--no-usage-report", "--address", "", "/gateway_limit.js"),
    ]


def measure(token: str) -> dict[str, Any] | None:
    """Run the load and return its numbers, or None when there are none."""
    # Its own name, so that the end removes no container of another run.
    name = f"vilna-gateway-limit-{uuid.uuid4().hex}"
    call = command(name)
    image = next(part for part in call if "@sha256:" in part)
    # Before the clock starts.
    pull = ["docker", "pull", "--quiet", image]
    subprocess.run(pull, check=True, stdout=subprocess.DEVNULL)  # nosec
    try:
        done = subprocess.run(  # nosec
            call,
            env={**os.environ, "CF_ACCESS_TOKEN": token},
            capture_output=True,
            text=True,
            check=False,
            timeout=LONGEST,
        )
        found = json.loads(done.stdout)
    except (subprocess.TimeoutExpired, ValueError):
        return None
    finally:
        # Also after Ctrl+C, so that no load goes on.
        subprocess.run(  # nosec
            ["docker", "rm", "--force", name], capture_output=True, check=False
        )
    return found if isinstance(found, dict) else None


def rates(found: dict[str, Any]) -> tuple[float, float, float]:
    """Return the answers and the admitted requests a second, and the share of 429."""
    answers = found["passed"] + found["limited"]
    if not answers or not found["seconds"]:
        return 0, 0, 0
    seconds = found["seconds"]
    return answers / seconds, found["passed"] / seconds, found["limited"] / answers


def stopped(found: dict[str, Any]) -> tuple[int, str] | None:
    """Return why the load was stopped early, or None."""
    counts = found["all"]
    if counts["cloudflare_limit"]:
        text = "Cloudflare was the limit, not the gateway: it answered 429 itself"
        return OTHER_LIMIT, text
    if counts["refused"]:
        text = "Cloudflare refused a request with 403: a rule, or the login"
        return OTHER_LIMIT, f"{text}. The gateway was not the limit"
    # Requests that the stop itself cut off count as "no answer", so that comes last.
    wrong = next((text for kind, text in ERRORS.items() if counts[kind]), None)
    return (WRONG, f"stopped: {wrong}") if wrong else None


def verdict(found: dict[str, Any]) -> tuple[int, str]:
    """Return the exit code and what the numbers say about the limit."""
    early = stopped(found)
    if early:
        return early
    reached, admitted, share = rates(found)
    if reached > HIGHEST:
        if LOWEST <= admitted <= HIGHEST:
            return PROVEN, f"the gateway limits this address at {admitted:,.0f}/s"
        text = f"the gateway let {admitted:,.0f}/s pass, expected about {LIMIT:,}/s"
        if admitted > HIGHEST:
            text += ". Each pod counts alone: was there more than one?"
        return WRONG, text
    if found["limited"]:
        text = f"{reached:,.0f}/s arrived, and {share:.1%} got the 429 of the gateway"
        if admitted < LOWEST and share >= MANY:
            return WRONG, f"the gateway limits too early: only {text}"
        return OTHER_LIMIT, f"not decided: only {text}. Too few to judge the limit"
    text = f"the gateway was not the limit: only {reached:,.0f}/s arrived"
    if found["p95"] > 2 * found["startP95"]:
        slow = (
            "The answers became slow under load: this computer or its line, Cloudflare"
        )
        return OTHER_LIMIT, f"{text}. {slow}, the tunnel or a busy server"
    return OTHER_LIMIT, f"{text}. The answers stayed fast, so the sender was the limit"


def main(argv: Sequence[str] | None = None) -> int:
    """Check the call, run the load and print the numbers and the verdict."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("url", choices=[URL], help="only the gateway of test")
    parser.parse_args(argv)
    token = os.environ.get("CF_ACCESS_TOKEN", "").strip()
    if not TOKEN.fullmatch(token):
        parser.error("CF_ACCESS_TOKEN must hold the token of your Access login")
    found = measure(token)
    if found is None:
        print("- result: k6 gave no numbers, or did not end in time")
        return WRONG
    code, text = verdict(found)
    if stopped(found):
        count = sum(found["all"].values())
        print(f"- before the stop: {count:,} answers in {found['elapsed']:.0f} seconds")
    else:
        reached, admitted, share = rates(found)
        print(f"- offered: {found['offered']:,}/s, not sent {found['notSent']:,.0f}")
        print(f"- reached: {reached:,.0f}/s over {found['seconds']:.0f} seconds")
        print(f"- admitted: {admitted:,.0f}/s")
        print(f"- 429 of the gateway: {share:.1%}")
        print(f"- p95: {found['p95']:.0f} ms, {found['startP95']:.0f} ms at the start")
    print(f"- result: {text}")
    return code


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
