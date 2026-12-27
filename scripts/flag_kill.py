#!/usr/bin/env python3
"""Plan the kill of one experiment or ladder flag (S37.13, FR-45, FR-98).

``flag-kill.yml`` runs this without a write token. It checks the inputs, reads the flag
file on ``main`` of the service, writes the kill shape, checks its own result with
``flags-lint`` and hands a sealed plan to flag_kill_pr.py, which holds the App token.

A key that serves nothing but control is refused, unless the App has merged a kill of it
before: then the run ends well and does nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from _flag_change import FLAG_PATHS, kill_branch
from _flag_file import FlagFile, FlagFileError, exposed, read
from _flag_kill_shape import kill_text
from _flag_rules import structure
from _release_http import GitHub, HttpError, default_opener
from _run_plan import PlanError, seal
from flag_kill_pr import KillPlan, KillPublisher, kill_inputs
from flags_lint import only_kill
from release_pr import RefusedError, catalog_services, main_commit
from release_record import ORG
from release_shape import RELEASE_BOT

REFUSALS = (RefusedError, PlanError, FlagFileError)


@dataclass(frozen=True)
class Planner:
    """Read-only half: writes the new text of the flag file."""

    github: GitHub
    services: Sequence[str]

    def plan(self, inputs: Mapping[str, str]) -> KillPlan | None:
        """Return the plan, or ``None`` when the flag is killed already."""
        service, key, env = (
            inputs[name] for name in ("repository", "experiment", "environment")
        )
        if service not in self.services:
            raise RefusedError(f"{service} is not in the tenant catalog")
        repo = f"{ORG}/{service}"
        file, blob = self._read(repo, env, key)
        if not exposed(file.flags[key], key, env):
            killer = KillPublisher(self.github, RELEASE_BOT)
            if killer.merged_before(repo, kill_branch(env, key)):
                return None
            raise RefusedError(f"{key} is not active in {env}: it serves only control")
        text = kill_text(file, key, env)
        problems = only_kill(file, read(text), env)
        if problems:
            raise RefusedError(f"flags-lint refuses the kill: {'; '.join(problems)}")
        return KillPlan(**inputs, blob=blob, text=text)

    def _read(self, repo: str, env: str, key: str) -> tuple[FlagFile, str]:
        """Return the flag file on main and its id; the flag must be in it."""
        path = FLAG_PATHS[env]
        found = self.github.file(repo, path, main_commit(self.github, repo))
        text, blob = found or ("", "")
        file = read(text)
        if key not in file.flags:
            raise RefusedError(f"{key} is no flag of {path} in {repo}")
        problems = structure(key, file.flags[key])
        if problems:
            raise RefusedError(f"{key} cannot be killed: {'; '.join(problems)}")
        return file, blob


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Plan the kill of one flag.")
    parser.add_argument("--root", type=Path, default=Path(__file__).parents[1])
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--github-output", type=Path, required=True)
    return parser


def _run(args: argparse.Namespace, env: Mapping[str, str], opener: Any) -> bool:
    """Write the plan; return whether there is something to kill."""
    github = GitHub(env.get("GH_TOKEN", ""), opener)
    if not github.token:
        raise RefusedError("GH_TOKEN is not set")
    inputs = kill_inputs(env)
    plan = Planner(github, catalog_services(args.root)).plan(inputs)
    if plan is None:
        print(f"{inputs['experiment']} is killed already; nothing to do")
        return False
    args.plan.write_text(seal(vars(plan), env, time.time()), encoding="utf-8")
    print(f"the kill of {plan.experiment} in {plan.environment} is planned")
    return True


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] = os.environ,
    opener: Any = None,
) -> int:
    """Exit 1 without a plan when the request is refused."""
    args = _parser().parse_args(argv)
    try:
        kill, refused = _run(args, env, opener or default_opener()), False
    except REFUSALS as error:
        print(f"::error::{error}", file=sys.stderr)
        kill, refused = False, True
    except HttpError as error:
        # Nobody has refused this kill, so the workflow reports it as pending.
        print(f"::error::{error}", file=sys.stderr)
        return 1
    with args.github_output.open("a", encoding="utf-8") as handle:
        handle.write(f"kill={json.dumps(kill)}\nrefused={json.dumps(refused)}\n")
    return int(refused)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
