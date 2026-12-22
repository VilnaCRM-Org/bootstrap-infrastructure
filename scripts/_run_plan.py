"""A plan that one job hands to the next one of the same run (S6.3 and S8.7).

The first job checks a release without a key, the second one acts on it with the App
token. ``Re-run failed jobs`` would start only the second one, days later and with the
old plan. So a plan is valid only for its run, its attempt and a short time.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

MAX_AGE = 20 * 60
RUN_RE = re.compile(r"[0-9]+\.[0-9]+")


class PlanError(Exception):
    """The plan is not from this run, or it is too old."""


def _run(env: Mapping[str, str]) -> str:
    """Return the run and the attempt of this workflow, for example ``123.1``."""
    name = f"{env.get('GITHUB_RUN_ID', '')}.{env.get('GITHUB_RUN_ATTEMPT', '')}"
    if not RUN_RE.fullmatch(name):
        raise PlanError("GITHUB_RUN_ID and GITHUB_RUN_ATTEMPT are not set")
    return name


def seal(plan: Mapping[str, Any], env: Mapping[str, str], now: float) -> str:
    """Return the text of the plan file."""
    return json.dumps({"run": _run(env), "made": int(now), "plan": plan})


def unseal(text: str, env: Mapping[str, str], now: float) -> dict[str, Any]:
    """Return the plan; refuse one of another run or attempt, and an old one."""
    document, run = json.loads(text), _run(env)
    if document["run"] != run:
        raise PlanError(f"the plan is of run {document['run']}, this is run {run}")
    if not 0 <= now - document["made"] <= MAX_AGE:
        raise PlanError("the plan is too old; the next run plans again")
    return dict(document["plan"])
