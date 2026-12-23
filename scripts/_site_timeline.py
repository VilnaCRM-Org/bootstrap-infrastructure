"""Turn the answers of a measured site into a report. Pure functions, no network.

The report says from outside what a rollout did: which version answered when, with which
share of the requests, how many answers were bad, and the longest time without a good
one. The weights are not read from the cluster: they are the points in time at which the
mix of versions changed most clearly.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import accumulate, pairwise

# A change of the mix is real when it explains the answers this much better (log
# likelihood). Chance reaches 15 less than once in thousands of measurements.
MIN_GAIN = 15.0
# Smaller changes than 5 percentage points are noise of the load balancing.
MIN_CHANGE = 0.05
# The change is measured on this many answers on each side, about half a minute. Over a
# longer time a short canary between two quiet hours would look like nothing.
NEARBY = 1000
# A version answers alone only while good answers come at least this often, in seconds.
MAX_SILENCE = 30.0
MAX_LISTED = 20
SHORT = 8


@dataclass(frozen=True)
class Answer:
    """One request: when it began, how long it took and what came back."""

    start: float
    seconds: float
    # The HTTP status, or the kind of the error when no answer came.
    code: str
    # The commit that the answer names; empty when it names none.
    commit: str = ""
    cached: bool = False

    @property
    def end(self) -> float:
        """Return the time at which the answer was complete."""
        return self.start + self.seconds

    @property
    def good(self) -> bool:
        """Tell whether a visitor would have got the page, and from the origin."""
        return self.code == "200" and bool(self.commit) and not self.cached


@dataclass(frozen=True)
class Phase:
    """A time in which the versions kept their share of the requests."""

    start: float
    end: float
    counts: Mapping[str, int]


def _fit(counts: Mapping[str, int]) -> float:
    """Return the log likelihood of these answers under their own mix."""
    total = sum(counts.values())
    return sum(n * math.log(n / total) for n in counts.values() if n)


def _change(left: Mapping[str, int], right: Mapping[str, int]) -> float:
    """Return the largest change of one version's share between two parts."""
    before, after = sum(left.values()), sum(right.values())
    return max(abs(left[name] / before - right[name] / after) for name in left)


def _cut(sums: Mapping[str, list[int]], low: int, high: int) -> int | None:
    """Return where the mix of the answers ``low`` to ``high`` changes, if it does."""

    def part(start: int, stop: int) -> dict[str, int]:
        return {name: row[stop] - row[start] for name, row in sums.items()}

    whole = _fit(part(low, high))
    best, where = MIN_GAIN, None
    for middle in range(low + 1, high):
        left, right = part(low, middle), part(middle, high)
        gain = _fit(left) + _fit(right) - whole
        if gain > best:
            best, where = gain, middle
    if where is None:
        return None
    left = part(max(low, where - NEARBY), where)
    right = part(where, min(high, where + NEARBY))
    return where if _change(left, right) >= MIN_CHANGE else None


def phases(answers: Sequence[Answer]) -> list[Phase]:
    """Split the good answers, ordered by time, where the mix of versions changes."""
    good = [item for item in answers if item.good]
    sums = {
        name: list(accumulate((item.commit == name for item in good), initial=0))
        for name in sorted({item.commit for item in good})
    }
    todo, borders = [(0, len(good))], {0, len(good)}
    while todo:
        low, high = todo.pop()
        middle = _cut(sums, low, high)
        if middle is not None:
            borders.add(middle)
            todo += [(low, middle), (middle, high)]
    return [
        Phase(
            good[low].start,
            good[high - 1].start,
            Counter(item.commit for item in good[low:high]),
        )
        for low, high in pairwise(sorted(borders))
    ]


def longest_gap(answers: Sequence[Answer]) -> tuple[float, float]:
    """Return start and length of the longest time without a complete good answer."""
    first = min(item.start for item in answers)
    last = max(item.end for item in answers)
    points = [first, *sorted(item.end for item in answers if item.good), last]
    start, end = max(pairwise(points), key=lambda pair: pair[1] - pair[0])
    return start, end - start


def settled(answers: Sequence[Answer], seconds: float) -> bool:
    """Tell whether a rollout was seen and one version has answered alone since then.

    ``answers`` are ordered by time. It does not say which version won.
    """
    good = [item for item in answers if item.good]
    if not good:
        return False
    since = good[-1].start - seconds
    recent = bisect_left(good, since, key=lambda item: item.start)
    before = {item.commit for item in good[:recent]}
    moments = [since, *(item.start for item in good[recent:]), answers[-1].start]
    steady = all(after - last <= MAX_SILENCE for last, after in pairwise(moments))
    alone = len({item.commit for item in good[recent:]}) == 1
    return steady and alone and len(before) > 1


def _clock(moment: float) -> str:
    return datetime.fromtimestamp(moment, UTC).strftime("%H:%M:%S")


def _share(counts: Mapping[str, int]) -> str:
    total = sum(counts.values())
    return ", ".join(
        f"{name[:SHORT]} {100 * n / total:.1f} % ({n})"
        for name, n in sorted(counts.items(), key=lambda item: -item[1])
    )


def _percentile(values: Sequence[float], part: float) -> float:
    return values[min(len(values) - 1, int(part * len(values)))]


def _bad(answers: Sequence[Answer]) -> list[str]:
    """List the bad answers, but not all of a long outage."""
    bad = [item for item in answers if not item.good]
    lines = [f"Bad answers: {len(bad)}"]
    lines += [
        f"  {_clock(item.start)}  {item.code}"
        f"{'  from the cache of Cloudflare' if item.cached else ''}"
        f"{'' if item.commit else '  names no version'}  {item.seconds:.2f} s"
        for item in bad[:MAX_LISTED]
    ]
    if len(bad) > MAX_LISTED:
        lines.append(f"  and {len(bad) - MAX_LISTED} more, see the log")
    return lines


def _versions(answers: Sequence[Answer]) -> list[str]:
    seen: dict[str, list[float]] = {}
    for item in answers:
        if item.good:
            seen.setdefault(item.commit, []).append(item.start)
    lines = ["Versions, with their first and last answer:"]
    lines += [
        f"  {commit}  {_clock(times[0])}  {_clock(times[-1])}  {len(times)} answers"
        for commit, times in seen.items()
    ]
    return lines


def report(answers: Sequence[Answer]) -> str:
    """Return the whole report as text. ``answers`` must not be empty."""
    ordered = sorted(answers, key=lambda item: item.start)
    begin, end = ordered[0].start, max(item.end for item in ordered)
    codes = Counter(item.code for item in ordered)
    times = sorted(item.seconds for item in ordered)
    gap, length = longest_gap(ordered)
    day = datetime.fromtimestamp(begin, UTC).date()
    lines = [
        f"Measured {day}, {_clock(begin)} to {_clock(end)} UTC, "
        f"{(end - begin) / 60:.1f} minutes",
        f"Requests: {len(ordered)}, {len(ordered) / max(end - begin, 1):.1f} a second",
        "Codes: " + ", ".join(f"{code}: {n}" for code, n in codes.most_common()),
        f"Time of an answer: median {_percentile(times, 0.5):.2f} s, "
        f"95 % {_percentile(times, 0.95):.2f} s, longest {times[-1]:.2f} s",
        f"Longest time without a good answer: {length:.1f} s, from {_clock(gap)}",
        *_bad(ordered),
        *_versions(ordered),
        "Share of the requests, each line until the mix changed:",
    ]
    lines += [
        f"  {_clock(item.start)} to {_clock(item.end)}  "
        f"{(item.end - item.start) / 60:5.1f} min  {_share(item.counts)}"
        for item in phases(ordered)
    ]
    return "\n".join(lines)
