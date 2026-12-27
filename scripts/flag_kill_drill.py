#!/usr/bin/env python3
"""Measure how long a kill takes, from the dispatch to control served (S37.13, NFR-36).

A maintainer runs it by hand against test, where the relay is reachable, for example
over a port forward. Each experiment is killed for real, so it takes one fresh drill
experiment for each run. Nothing here is started by a workflow.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from _release_http import Call, GitHub, HttpError, default_opener, request
from flag_kill_pr import HERE, kill_inputs
from release_pr import RefusedError

LIMIT = 120
# A kill that is too slow is still measured, so that the report says how slow.
GIVE_UP = 600
PAUSE = 1
USERS = 1000


@dataclass(frozen=True)
class Drill:
    """Dispatches kills one after the other and watches the relay."""

    github: GitHub
    relay: str
    control: str
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep

    def run(self, repository: str, keys: Sequence[str]) -> list[float]:
        """Return the seconds of each kill, in the order of the keys."""
        requests = [
            kill_inputs(
                {
                    "REPOSITORY": repository,
                    "EXPERIMENT": key,
                    "ENVIRONMENT": "test",
                    "REASON": f"Drill {number} of {len(keys)} (S37.13)",
                }
            )
            for number, key in enumerate(keys, 1)
        ]
        # Find every user first: a missing one must not leave a half-done drill.
        users = [self._exposed_user(key) for key in keys]
        return [
            self._measure(inputs, user)
            for inputs, user in zip(requests, users, strict=True)
        ]

    def _measure(self, inputs: Mapping[str, str], user: str) -> float:
        start = self.clock()
        path = f"repos/{HERE}/actions/workflows/flag-kill.yml/dispatches"
        # The full name, so that a tag called main is never started.
        body = {"ref": "refs/heads/main", "inputs": dict(inputs)}
        self.github.call("POST", path, body)
        while self.clock() - start < GIVE_UP:
            if self._variant(inputs["experiment"], user) == self.control:
                break
            self.sleep(PAUSE)
        return self.clock() - start

    def _exposed_user(self, key: str) -> str:
        """Return a made-up user who gets another variant than control now."""
        for number in range(USERS):
            user = f"drill-{number}"
            if self._variant(key, user) not in {self.control, ""}:
                return user
        raise RefusedError(f"{key} serves only {self.control}; it cannot be drilled")

    def _variant(self, key: str, user: str) -> str:
        """Ask the relay over OFREP; an answer that fails counts as no variant."""
        call = Call(
            f"{self.relay}/ofrep/v1/evaluate/flags/{quote(key, safe='')}",
            "POST",
            {"Content-Type": "application/json"},
            json.dumps({"context": {"targetingKey": user}}).encode(),
        )
        try:
            answer = json.loads(request(self.github.opener, call))
        except (HttpError, ValueError):
            return ""
        return str(answer.get("variant", ""))


def report(keys: Sequence[str], seconds: Sequence[float]) -> str:
    """Return the table of the drill with its maximum and its median."""
    rows = [
        f"| `{key}` | {value:.0f} | {'yes' if value <= LIMIT else '**no**'} |"
        for key, value in zip(keys, seconds, strict=True)
    ]
    return "\n".join(
        [
            f"| Experiment | Seconds | Within {LIMIT} |",
            "| --- | --- | --- |",
            *rows,
            "",
            f"Runs: {len(seconds)}. Maximum: {max(seconds):.0f} s."
            f" Median: {statistics.median(seconds):.0f} s.",
        ]
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Measure the kill of experiments.")
    parser.add_argument("--repository", required=True)
    parser.add_argument("--relay", required=True, help="like http://127.0.0.1:1031")
    parser.add_argument("--control", default="control")
    parser.add_argument("keys", nargs="+", help="running experiments, ten for a proof")
    return parser


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] = os.environ,
    opener: Any = None,
) -> int:
    """Exit 0 when each kill was within the limit."""
    args = _parser().parse_args(argv)
    github = GitHub(env.get("GH_TOKEN", ""), opener or default_opener())
    try:
        if not github.token:
            raise RefusedError("GH_TOKEN is not set")
        drill = Drill(github, args.relay.rstrip("/"), args.control)
        seconds = drill.run(args.repository, args.keys)
    except (RefusedError, HttpError) as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    print(report(args.keys, seconds))
    return int(max(seconds) > LIMIT)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
