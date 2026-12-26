"""The rules of ``flags-lint`` for one flag (S9.6, S9.10, S37.10)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

import _json_schema
from _flag_file import (
    QA_QUERY,
    QA_RULE,
    control,
    end_date,
    ended,
    forced,
    instant,
    same,
    shares,
)

RUNGS = (0, 1, 5, 25, 50, 100)
# More than this needs the signed availability record (S36.44).
SIGNED_ABOVE = 5
FLAG_SCHEMA = _json_schema.load("flag")
EXPERIMENT_SCHEMA = _json_schema.load("experiment")


@dataclass(frozen=True)
class Place:
    """What the rules know besides the flag itself."""

    env: str
    now: datetime
    signed: bool = False


def structure(name: str, flag: Any) -> list[str]:
    """Return why the relay or this linter could misread the flag."""
    found = _json_schema.problems(flag, FLAG_SCHEMA)
    return found or [*_control(flag), *_references(flag), *_dates(flag)]


def _control(flag: dict[str, Any]) -> Iterator[str]:
    """The default in the code must be what control serves."""
    variations, default = flag["variations"], flag["codeDefault"]
    if "experiment" not in flag:
        if sorted(map(repr, variations.values())) != ["False", "True"]:
            yield "variations: a flag without experiment has one true and one false"
        if default is not False:
            yield "codeDefault: must be false"
        return
    base = flag["experiment"]["control"]
    if base not in variations:
        yield f"experiment.control: {base} is no variation"
    elif not same(variations[base], default):
        yield "codeDefault: must be the value of experiment.control"


def _all_rules(flag: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    yield "defaultRule", flag["defaultRule"]
    for index, rule in enumerate(flag.get("targeting", [])):
        yield f"targeting[{index}]", rule
    for index, step in enumerate(flag.get("scheduledRollout", [])):
        yield f"scheduledRollout[{index}].defaultRule", step["defaultRule"]


def _references(flag: dict[str, Any]) -> Iterator[str]:
    for where, rule in _all_rules(flag):
        for name in sorted(_used(rule) - set(flag["variations"])):
            yield f"{where}: {name} is no variation"
        if "percentage" in rule and round(sum(rule["percentage"].values()), 6) != 100:
            yield f"{where}.percentage: the sum must be 100"
        ramp = rule.get("progressiveRollout")
        # The relay reads an end of 0 percent as 100.
        if ramp and ramp["end"]["percentage"] <= ramp["initial"]["percentage"]:
            yield f"{where}.progressiveRollout: must end higher than it starts"
    names = [rule["name"] for rule in flag.get("targeting", [])]
    if len(set(names)) != len(names):
        yield "targeting: two rules have the same name"


def _used(rule: dict[str, Any]) -> set[str]:
    """Return the variations that a rule names; it has only one kind of them."""
    if "variation" in rule:
        return {rule["variation"]}
    ends = rule.get("progressiveRollout", {}).values()
    return {*rule.get("percentage", {}), *(end["variation"] for end in ends)}


def _dates(flag: dict[str, Any]) -> Iterator[str]:
    """Check that each date exists and that the steps are in order."""
    try:
        for where, rule in _all_rules(flag):
            ramp = rule.get("progressiveRollout")
            if ramp and instant(ramp["initial"]["date"]) >= instant(
                ramp["end"]["date"]
            ):
                yield f"{where}.progressiveRollout: must end after its start"
        dates = [instant(step["date"]) for step in flag.get("scheduledRollout", [])]
        if dates != sorted(set(dates)):
            yield "scheduledRollout: the dates must rise from step to step"
        if "startDate" in flag.get("experiment", {}):
            end_date({"maximumDurationDays": 0, **flag["experiment"]})
    except (TypeError, ValueError, OverflowError) as error:
        yield f"a date is not valid: {error}"


def _start(flag: dict[str, Any]) -> datetime | None:
    """Return the start of an experiment, or ``None`` for a ladder flag."""
    if "startDate" not in flag.get("experiment", {}):
        return None
    day = end_date({**flag["experiment"], "maximumDurationDays": 0})
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)


def exposure(name: str, flag: dict[str, Any], place: Place) -> list[str]:
    """Check the ladder QA, 1, 5, 25, 50, 100 percent and the targeting rules."""
    return [
        *_ladder(name, flag, place),
        *_targeting(name, flag, place),
        *_early(name, flag, place),
    ]


def _early(name: str, flag: dict[str, Any], place: Place) -> Iterator[str]:
    """Refuse a variant before the start: nobody would judge its guardrails."""
    start = _start(flag)
    if start is None:
        return
    for index, step in enumerate(flag.get("scheduledRollout", [])):
        if instant(step["date"]) < start:
            where = f"scheduledRollout[{index}].date"
            yield f"{where}: is before experiment.startDate"
    if start <= place.now:
        return
    for index, _ in _cohorts(name, flag, place):
        where = f"targeting[{index}]"
        yield f"{where}: must not serve a variant before experiment.startDate"


def _ladder(name: str, flag: dict[str, Any], place: Place) -> Iterator[str]:
    base = control(flag)
    if max(shares(flag["defaultRule"], base)) > 0:
        yield f"defaultRule: must serve only {base}; raise it in scheduledRollout"
    steps = [step["defaultRule"] for step in flag.get("scheduledRollout", [])]
    before = 0.0
    for index, rule in enumerate(steps):
        where = f"scheduledRollout[{index}]"
        yield from (f"{where}: {text}" for text in _step(before, rule, base, place))
        before = shares(rule, base)[1]
        if index and "progressiveRollout" in steps[index - 1]:
            yield f"{where}: has no effect after a progressiveRollout"
    if steps and not _has_qa(name, flag, place):
        yield f"targeting: skips the step QA; add the rule {QA_RULE}"


def _step(
    before: float, rule: dict[str, Any], base: str, place: Place
) -> Iterator[str]:
    """Check one step after a step that ended at ``before`` percent."""
    first, last = shares(rule, base)
    if not {first, last} <= set(RUNGS):
        yield f"only {RUNGS} percent are steps, not {first:g} to {last:g}"
    elif first > next((rung for rung in RUNGS if rung > before), 100):
        yield f"skips a step from {before:g} to {first:g} percent"
    if last > SIGNED_ABOVE and not place.signed:
        yield f"{last:g} percent needs the signed availability record"


def _has_qa(name: str, flag: dict[str, Any], place: Place) -> bool:
    return any(
        rule["name"] == QA_RULE or forced(flag, rule, name, place.env)
        for rule in flag.get("targeting", [])
        if max(shares(rule, control(flag))) > 0
    )


def _cohorts(
    name: str, flag: dict[str, Any], place: Place
) -> Iterator[tuple[int, float]]:
    """Return each rule that serves a variant to visitors, with its share."""
    for index, rule in enumerate(flag.get("targeting", [])):
        share = max(shares(rule, control(flag)))
        exempt = rule["name"] == QA_RULE or forced(flag, rule, name, place.env)
        if share and not exempt:
            yield index, share


def _targeting(name: str, flag: dict[str, Any], place: Place) -> Iterator[str]:
    for index, rule in enumerate(flag.get("targeting", [])):
        if rule["name"] == QA_RULE and rule["query"].strip() != QA_QUERY:
            where = f"targeting[{index}].query"
            yield f"{where}: the rule {QA_RULE} has the query {QA_QUERY}"
    for index, share in _cohorts(name, flag, place):
        where = f"targeting[{index}]"
        if "experiment" not in flag:
            yield f"{where}: only the rule {QA_RULE} may serve something else than off"
        elif share > SIGNED_ABOVE and not place.signed:
            yield (
                f"{where}: {share:g} percent of a cohort needs the signed"
                " availability record"
            )


def experiment(name: str, flag: dict[str, Any], place: Place) -> list[str]:
    """Check the metadata of an experiment, its end and its QA rules."""
    block = flag["experiment"]
    found = _json_schema.problems(block, EXPERIMENT_SCHEMA, "experiment")
    if found:
        return found
    if ended(block, place.now):
        found.append(
            "experiment.maximumDurationDays: the experiment ended on"
            f" {end_date(block)}; only its kill may change the flag"
        )
    if flag.get("disable") is True:
        found.append("disable: an experiment is killed, not disabled")
    known = {
        rule["name"]
        for rule in flag.get("targeting", [])
        if forced(flag, rule, name, place.env)
    }
    found += [
        f"experiment.qaRules: {rule} is no rule that forces one variant in test"
        for rule in block.get("qaRules", [])
        if rule not in known
    ]
    return found


def transition(
    old: dict[str, Any], new: dict[str, Any], at_rest: bool, place: Place
) -> list[str]:
    """Check what a pull request may not do to a flag that exists."""
    found = [*_meaning(old, new)]
    found += [] if at_rest else _running(old.get("experiment"), new, place)
    return [*found, *new_steps(old, new, place)]


def new_steps(old: Any, new: dict[str, Any], place: Place) -> Iterator[str]:
    """Refuse a step in the past that was not there: one merge would skip a step.

    ``old`` may be missing or malformed. The steps of a disabled flag served nobody.
    """
    served = isinstance(old, dict) and old.get("disable") is not True
    kept = old.get("scheduledRollout") if served else None
    known = kept if isinstance(kept, list) else []
    for index, step in enumerate(new.get("scheduledRollout", [])):
        ramp = step["defaultRule"].get("progressiveRollout")
        dates = [step["date"], *([ramp["initial"]["date"]] if ramp else [])]
        if any(same(step, item) for item in known):
            continue
        if min(map(instant, dates)) <= place.now:
            yield f"scheduledRollout[{index}].date: a new step is in the past"


def _meaning(old: dict[str, Any], new: dict[str, Any]) -> Iterator[str]:
    """Keep what control and each variation stand for.

    The exposure is measured against control. If control could get another value, every
    user would see the change at once, and a kill would keep it.
    """
    if not same(old["codeDefault"], new["codeDefault"]):
        yield "codeDefault: may not change; use a new key for a new default"
    for name, value in new["variations"].items():
        if name in old["variations"] and not same(old["variations"][name], value):
            yield f"variations.{name}: may not get another value; add a variation"


def _running(block: Any, new: dict[str, Any], place: Place) -> list[str]:
    """Check a change to an experiment that still serves its variants."""
    if block is None:
        return []
    if "experiment" not in new:
        return ["experiment: kill the experiment before you remove the block"]
    if ended(block, place.now):
        return [f"experiment: it ended on {end_date(block)}; only its kill may pass"]
    if date.fromisoformat(block["startDate"]) > place.now.date():
        return []
    # Else the end would move, and the analysis would count from zero.
    after = new["experiment"]
    found = []
    if after["startDate"] != block["startDate"]:
        found.append("experiment.startDate: may not change while the experiment runs")
    if after["maximumDurationDays"] > block["maximumDurationDays"]:
        found.append("experiment.maximumDurationDays: may not grow while it runs")
    return found
