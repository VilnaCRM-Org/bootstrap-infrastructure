"""How long the test site has served one release without a break (S8.4, issue 460).

The observations of earlier runs are a list of stretches, oldest first. In a stretch
every observation found the same commit, and no pause was longer than ``MAX_GAP``.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from typing import Any

from release_record import SHA_RE

# While a release soaks, a run looks every 15 minutes (promote.py). It may miss some.
MAX_GAP = 60 * 60
# Different commits, not interruptions: a closed stretch is dropped when its commit
# comes back, so the commit before it is never pushed out.
KEEP = 20
SCHEMA = 1


class SoakError(Exception):
    """The stored observations cannot be used; the message says why."""


@dataclass(frozen=True)
class Stretch:
    """A time in which every observation found one commit; times are Unix seconds."""

    commit: str
    since: int
    seen: int
    open: bool = True


def advance(
    stretches: Sequence[Stretch], commit: str | None, now: int
) -> list[Stretch]:
    """Add one observation; ``None`` means not healthy and ends the last stretch."""
    done = list(stretches)
    if done:
        last = done.pop()
        if last.open and last.commit == commit and 0 <= now - last.seen <= MAX_GAP:
            return [*done, replace(last, seen=now)]
        done.append(replace(last, open=False))
    if commit:
        done = [item for item in done if item.commit != commit]
        done.append(Stretch(commit, now, now))
    return done[-KEEP:]


def soaked(stretches: Sequence[Stretch], commit: str, seconds: int, now: int) -> str:
    """Return why ``commit`` has not soaked long enough yet, or ``""``.

    Only the last stretch counts, and only when this run has extended it. So one
    unhealthy answer, a gap or another commit asks for a new full soak.

    An earlier stretch must show another commit. Without one there was no stable version
    to compare with, and Argo Rollouts skips the canary and its analysis.
    """
    last = stretches[-1] if stretches else None
    if last is None or not last.open or (last.commit, last.seen) != (commit, now):
        return "test does not serve it now"
    if all(item.commit == commit for item in stretches):
        return "no other commit was seen before it, so its canary compared nothing"
    healthy = last.seen - last.since
    if healthy < seconds:
        return f"healthy for {healthy // 60} of {seconds // 60} minutes"
    return ""


def dump(service: str, stretches: Sequence[Stretch], holds: Sequence[int]) -> str:
    """Return the state file of a service."""
    items = [asdict(item) for item in stretches]
    document = {"schema": SCHEMA, "service": service, "stretches": items}
    return json.dumps({**document, "holds": list(holds)})


def load(text: str, service: str, now: int) -> tuple[list[Stretch], list[int]]:
    """Read a state file; raise ``SoakError`` when any part of it is not plausible."""
    try:
        document = json.loads(text)
        if (document["schema"], document["service"]) != (SCHEMA, service):
            raise ValueError
        stretches = [Stretch(**item) for item in document["stretches"]]
        holds = list(document["holds"])
    except (ValueError, KeyError, TypeError):
        raise SoakError("the stored state is malformed") from None
    if not all(type(number) is int and number > 0 for number in holds):
        raise SoakError("the stored holds are not plausible")
    previous = 0
    for item in stretches:
        if not _typed(item) or not previous <= item.since <= item.seen <= now:
            raise SoakError("the stored state is not plausible")
        previous = item.seen
    return stretches, holds


def _typed(item: Stretch) -> bool:
    pairs: list[tuple[Any, type]] = [
        (item.commit, str),
        (item.since, int),
        (item.seen, int),
        (item.open, bool),
    ]
    right = all(type(value) is kind for value, kind in pairs)
    return right and SHA_RE.fullmatch(item.commit) is not None
