"""How often does the canary rule `visitor-latency` stop a good release? (S36.6)

It plays the rule of charts/vilna-service (issue 688) against made-up visitors: the
histogram buckets of Traefik, `histogram_quantile` over 5 minutes every 30 seconds, the
mean of 10 minutes and the limits of the chart's values. In a good release stable and
canary are the same, so every stop is a false alarm. In the other cases the canary is
really worse, which shows what a rule still finds.

It changes nothing and reads only the chart. `make simulate-canary` prints the table of
specs/issue-307-k8s-native-platform/canary-low-traffic.md. The latency is a model and no
measurement of prod; the options change it.
"""

from __future__ import annotations

import argparse
import math
import random
import statistics
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
STEP = 30  # seconds between two evaluations of the recording rules
WINDOW = 10  # steps of rate(...[5m])
MINUTE = 2  # steps of rate(...[1m]) in the proposal
MEAN = 20  # steps of avg_over_time(...[10m])
STEPS = WINDOW + MEAN

Counts = list[int]


@dataclass(frozen=True)
class Limits:
    """The numbers of the rule, from the values of the chart."""

    buckets: tuple[float, ...]
    factor: float
    floor: float
    cap: float
    min_rate: float


@dataclass(frozen=True)
class Traffic:
    """The visitors of one version."""

    rate: float  # requests per second
    median: float  # seconds
    spread: float  # sigma of the log-normal latency
    pauses: float  # share of the steps in which the pod or the node is busy
    pause: float  # seconds that a request then waits longer
    slower: float = 1.0  # factor of a version that is really slower


def read_limits(root: Path, min_rate: float) -> Limits:
    """Read the limits of the rule and the buckets of Traefik."""
    chart = yaml.safe_load((root / "charts/vilna-service/values.yaml").read_text())
    edge = (root / "platform/addons/edge/values.yaml").read_text()
    line = next(
        line for line in edge.splitlines() if line.strip().startswith("buckets:")
    )
    analysis = chart["analysis"]
    return Limits(
        buckets=tuple(float(part) for part in line.split('"')[1].split(",")),
        factor=analysis["maxLatencyFactor"],
        floor=analysis["latencyFloorSeconds"],
        cap=analysis["latencyCapSeconds"],
        min_rate=min_rate,
    )


def visitors(
    source: random.Random, traffic: Traffic, buckets: Sequence[float]
) -> list[Counts]:
    """Return the requests per step and bucket; the last bucket is +Inf."""
    steps = []
    for _ in range(STEPS):
        counts = [0] * (len(buckets) + 1)
        busy = traffic.pause if source.random() < traffic.pauses else 0.0
        clock = source.expovariate(traffic.rate)
        while clock < STEP:
            clock += source.expovariate(traffic.rate)
            seconds = source.lognormvariate(math.log(traffic.median), traffic.spread)
            seconds = seconds * traffic.slower + busy
            counts[sum(1 for bound in buckets if seconds > bound)] += 1
        steps.append(counts)
    return steps


def total(steps: Sequence[Counts]) -> Counts:
    """Add the buckets of several steps."""
    return [sum(column) for column in zip(*steps, strict=True)]


def quantile(
    counts: Counts, buckets: Sequence[float], share: float = 0.95
) -> float | None:
    """Return what histogram_quantile returns, and None without requests."""
    if not sum(counts):
        return None
    rank = share * sum(counts)
    seen, low = 0, 0.0
    for count, high in zip(counts, buckets, strict=False):
        if count and seen + count >= rank:
            return low + (high - low) * (rank - seen) / count
        seen, low = seen + count, high
    return buckets[-1]


def mean_p95(steps: Sequence[Counts], buckets: Sequence[float]) -> float | None:
    """Return the mean of the p95 of 5 minutes over the last 10 minutes."""
    windows = (steps[end - WINDOW : end] for end in range(WINDOW + 1, STEPS + 1))
    found = [quantile(total(window), buckets) for window in windows]
    values = [value for value in found if value is not None]
    return sum(values) / len(values) if values else None


def too_slow(new: float | None, old: float | None, limits: Limits) -> bool:
    """Compare the canary with the limit that follows from stable."""
    if new is None or old is None:
        return False
    limit = min(max(old, limits.floor), limits.cap / limits.factor)
    return new / limit > limits.factor


def today(canary: Sequence[Counts], stable: Sequence[Counts], limits: Limits) -> bool:
    """Say whether the rule of the chart stops the canary."""
    for steps in (canary, stable):
        if sum(total(steps[-WINDOW:])) / (WINDOW * STEP) < limits.min_rate:
            return False
    return too_slow(
        mean_p95(canary, limits.buckets), mean_p95(stable, limits.buckets), limits
    )


def median_p95(steps: Sequence[Counts], buckets: Sequence[float]) -> float | None:
    """Return the median of the p95 of 1 minute over the last 10 minutes."""
    windows = (steps[end - MINUTE : end] for end in range(WINDOW + 1, STEPS + 1))
    found = [quantile(total(window), buckets) for window in windows]
    values = [value for value in found if value is not None]
    return statistics.median(values) if values else None


def proposed(
    canary: Sequence[Counts], stable: Sequence[Counts], limits: Limits
) -> bool:
    """Say whether the proposal stops the canary: today's rule and most minutes."""
    return today(canary, stable, limits) and too_slow(
        median_p95(canary, limits.buckets), median_p95(stable, limits.buckets), limits
    )


Rule = Callable[[Sequence[Counts], Sequence[Counts]], bool]


def stops(
    seed: int,
    runs: int,
    canary: Traffic,
    stable: Traffic,
    limits: Limits,
    rules: Sequence[Rule],
) -> list[float]:
    """Return for each rule the share of the canaries that it stops."""
    source = random.Random(seed)  # noqa: S311  # nosec B311 - a simulation
    counts = [0] * len(rules)
    for _ in range(runs):
        new = visitors(source, canary, limits.buckets)
        old = visitors(source, stable, limits.buckets)
        for index, rule in enumerate(rules):
            counts[index] += rule(new, old)
    return [count / runs for count in counts]


def margin(share: float, runs: int) -> float:
    """Return half of the 95 % interval of a share, in the worst case for 0 and 1."""
    return max(1.96 * math.sqrt(share * (1 - share) / runs), 3 / runs)


# Name, factor of the canary's latency, and the share of the time that canary and stable
# are busy.
CASES: tuple[tuple[str, float, float, float], ...] = (
    ("good, nothing is ever busy", 1, 0, 0),
    ("good, both are busy 3 % of the time", 1, 0.03, 0.03),
    ("good, both are busy 9 % of the time", 1, 0.09, 0.09),
    ("bad, 3 times slower", 3, 0.03, 0.03),
    ("bad, 6 times slower", 6, 0.03, 0.03),
    ("bad, busy a quarter of the time", 1, 0.25, 0.03),
    ("bad, busy three quarters of the time", 1, 0.75, 0.03),
)


def table(args: argparse.Namespace, limits: Limits) -> list[str]:
    """Return the lines of the result."""
    lines = [
        "| Canary | Requests per second of each version "
        "| Today stops | The proposal stops |",
        "| --- | --- | --- | --- |",
    ]
    rules: list[Rule] = [
        lambda new, old: today(new, old, limits),
        lambda new, old: proposed(new, old, limits),
    ]

    for name, slower, new_busy, old_busy in CASES:
        for rate in args.rates:
            shape = (rate, args.median, args.spread)
            canary = Traffic(*shape, new_busy, args.pause, slower)
            stable = Traffic(*shape, old_busy, args.pause)
            found = stops(args.seed, args.runs, canary, stable, limits, rules)
            cells = " | ".join(f"{s:.1%} ± {margin(s, args.runs):.1%}" for s in found)
            lines.append(f"| {name} | {rate:g} | {cells} |")
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--runs", type=int, default=400)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--rates", type=float, nargs="+", default=[0.6, 2])
    parser.add_argument("--pause", type=float, default=0.2, help="seconds")
    parser.add_argument("--median", type=float, default=0.02, help="seconds")
    parser.add_argument("--spread", type=float, default=0.8)
    parser.add_argument("--min-rate", type=float, default=0.5)
    args = parser.parse_args(argv)
    print("\n".join(table(args, read_limits(args.root, args.min_rate))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
