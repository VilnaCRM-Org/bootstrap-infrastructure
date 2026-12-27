"""The rules for flag files, one test for each (S9.6, S9.10, S37.10)."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _flag_change as fc  # noqa: E402
import _flag_file as ff  # noqa: E402
import _flag_kill_shape as ks  # noqa: E402
import _json_schema as js  # noqa: E402
import flags_lint as fl  # noqa: E402
import release_pr as rp  # noqa: E402
from flag_fakes import (  # noqa: E402
    HEAD,
    HERO,
    MAIN,
    NOW,
    PATH,
    REPO,
    SEARCH,
    TEXT,
    FakeGitHub,
)

BASE = ff.read(TEXT)
LATE = NOW + timedelta(days=30)
RECORD = {
    "signedBy": "Kravalg",
    "signedOn": "2026-12-24",
    "services": {"website": {"rto": "1 h", "rpo": "5 min"}},
}
Change = Callable[[dict[str, Any]], object]


def changed(name: str, change: Change) -> ff.FlagFile:
    """Return the file with one changed flag."""
    flags = json.loads(json.dumps(BASE.flags))
    change(flags[name])
    # YAML is a superset of JSON.
    return ff.read(json.dumps(flags))


def lint(
    head: ff.FlagFile,
    base: ff.FlagFile | None = None,
    search: fl.Search = fl.no_code,
    **place: Any,
) -> list[str]:
    known = fl.rules.Place(**{"env": "test", "now": NOW, **place})
    return fl.Linter("website", known, search).check(head, base)


def at(path: str, value: Any) -> Change:
    """Return a change that sets one field, or removes it with ``...``."""

    def change(flag: dict[str, Any]) -> None:
        *parents, last = [int(p) if p.isdigit() else p for p in path.split("/")]
        target: Any = flag
        for key in parents:
            target = target[key]
        if value is ...:
            del target[last]
        else:
            target[last] = value

    return change


def test_a_complete_experiment_and_a_ladder_pass() -> None:
    assert lint(BASE) == lint(BASE, BASE) == []
    assert lint(ff.read("")) == []


@pytest.mark.parametrize(
    "field",
    [
        "owner",
        "hypothesis",
        "metrics",
        "guardrails",
        "killCondition",
        "startDate",
        "maximumDurationDays",
    ],
)
def test_a_missing_field_of_an_experiment_is_named(field: str) -> None:
    head = changed(HERO, at(f"experiment/{field}", ...))
    assert lint(head) == [f"{HERO}: experiment.{field}: is missing"]


CONTROL_80 = {"percentage": {"control": 80, "blue": 10, "red": 10}}
WRONG_HERO = [
    ("experiment/control", ..., "experiment.control: is missing"),
    ("experiment/control", "green", "experiment.control: green is no variation"),
    ("experiment/control", "blue", "codeDefault: must be the value of"),
    ("experiment", True, "experiment: must be of type object"),
    ("experiment/note", "x", "experiment.note: is not allowed here"),
    ("experiment/owner", "somebody", "experiment.owner: must match"),
    ("experiment/startDate", "2026-02-30", "a date is not valid"),
    ("experiment/startDate", 5, "a date is not valid"),
    ("experiment/startDate", "2026-12-01", "experiment ended on 2026-12-15"),
    ("experiment/qaRules", ["qa"], "experiment.qaRules: qa is no rule that forces"),
    ("disable", True, "disable: an experiment is killed"),
    ("defaultRule/variation", "blue", "defaultRule: must serve only control"),
    ("targeting/2/percentage", {"control": 94, "red": 6}, "targeting[2]: 6 percent of"),
    ("targeting/2/name", "qa-two", None),
    ("targeting/2/name", "qa", "two rules have the same name"),
    ("targeting/0/query", 'qa-agents ne "x"', "qa-blue is no rule that forces"),
    ("targeting/1/query", 'country eq "UA"', "the rule qa has the query qa eq true"),
    ("experiment/startDate", "2026-12-25", "[0].date: is before experiment.startDate"),
    ("experiment/startDate", "2026-12-25", "[2]: must not serve a variant before"),
    ("experiment/guardrails/0/name", "a" * 101, "has over 100 characters"),
    ("scheduledRollout/1/defaultRule", CONTROL_80, "only (0, 1, 5, 25, 50, 100)"),
]


@pytest.mark.parametrize(("path", "value", "text"), WRONG_HERO)
def test_each_rule_of_an_experiment(path: str, value: Any, text: str | None) -> None:
    found = lint(changed(HERO, at(path, value)))
    assert found == [] if text is None else any(text in item for item in found), found


def half(on: float) -> dict[str, Any]:
    return {"percentage": {"on": on, "off": 100 - on}}


def ramp(first: Any, last: Any, **ends: Any) -> dict[str, Any]:
    initial = {"variation": "off", "percentage": first, "date": "2026-12-28T09:00:00Z"}
    end = {"variation": "on", "percentage": last, "date": "2026-12-30T09:00:00Z"}
    initial.update(ends.get("initial", {}))
    end.update(ends.get("end", {}))
    return {"progressiveRollout": {"initial": initial, "end": end}}


def steps(*rules: dict[str, Any]) -> Change:
    listed = [
        {"date": f"2026-12-{26 + day}T09:00:00Z", "defaultRule": rule}
        for day, rule in enumerate(rules)
    ]
    return at("scheduledRollout", listed)


WRONG_SEARCH: list[tuple[Change, str]] = [
    (at("defaultRule/variation", "on"), "defaultRule: must serve only off"),
    (at("codeDefault", True), "codeDefault: must be false"),
    (at("codeDefault", ...), "codeDefault: is missing"),
    (at("variations/on", "yes"), "one true and one false"),
    (at("experimentation", {}), "experimentation: is not allowed here"),
    (at("defaultRule/variation", "none"), "defaultRule: none is no variation"),
    (at("defaultRule/percentage", {"on": 0}), "defaultRule: may have only 1"),
    (at("targeting", []), "skips the step QA"),
    (at("targeting/0/name", "ua"), "targeting[0]: only the rule qa may serve"),
    (at("targeting/0/query", " "), "targeting[0].query: must match"),
    (steps(half(5)), "scheduledRollout[0]: skips a step from 0 to 5 percent"),
    (steps(half(1), half(50)), "scheduledRollout[1]: skips a step from 1 to 50"),
    (steps(half(3)), "not 3 to 3"),
    (steps({"percentage": {"on": 1}}), "percentage: the sum must be 100"),
    (steps({"percentage": {"on": True}}), "percentage.on: must be of type number"),
    (steps(half(1), half(5), half(25)), "25 percent needs the signed"),
    (steps(ramp(0, 100)), "100 percent needs the signed"),
    (steps(ramp(5, 5)), "must end higher than it starts"),
    (steps(ramp(0, 5), half(5)), "scheduledRollout[1]: has no effect after"),
    (steps(ramp(0, 5, initial={"variation": "on"})), "not 100 to 100|skips a step"),
    (steps(ramp(0, 5, end={"date": "2026-12-01T00:00:00Z"})), "must end after its"),
    (steps(ramp(0, 5, end={"date": "2026-13-01T00:00:00Z"})), "a date is not valid"),
    (at("scheduledRollout/0/date", "2026-12-26 09:00:00Z"), "date: must match"),
    (at("scheduledRollout/0/date", "2026-12-29T09:00:00Z"), "the dates must rise"),
]


@pytest.mark.parametrize(("change", "text"), WRONG_SEARCH)
def test_each_rule_of_the_ladder(change: Change, text: str) -> None:
    found = lint(changed(SEARCH, change))
    assert any(part in item for item in found for part in text.split("|")), found


def test_more_than_5_percent_passes_only_with_the_signed_record() -> None:
    full = steps(half(1), half(5), half(25), half(50), half(100))
    assert len(lint(changed(SEARCH, full))) == 3
    assert lint(changed(SEARCH, full), signed=True) == []
    assert lint(changed(SEARCH, steps(ramp(0, 100))), signed=True) == []
    cohort = changed(HERO, at("targeting/2/percentage", {"control": 50, "red": 50}))
    assert len(lint(cohort)) == 1 and lint(cohort, signed=True) == []


def test_a_ladder_may_go_down_but_never_up_by_two_steps() -> None:
    assert lint(changed(SEARCH, steps(half(1), half(5), half(0), half(1)))) == []
    down = ramp(0, 5, end={"variation": "off"})
    assert lint(changed(SEARCH, steps(half(1), down))) == []
    found = lint(changed(SEARCH, steps(half(1), half(5), half(0), half(5))))
    assert found == [f"{SEARCH}: scheduledRollout[3]: skips a step from 0 to 5 percent"]


def test_a_harmless_targeting_rule_and_no_steps_are_allowed() -> None:
    off = {"name": "blocked", "query": 'country eq "XX"', "variation": "off"}
    head = changed(SEARCH, lambda flag: flag["targeting"].append(off))
    assert lint(head) == []
    assert lint(changed(SEARCH, at("scheduledRollout", ...))) == []


def test_a_rule_that_forces_a_variant_exists_in_test_only() -> None:
    found = lint(BASE, env="prod")
    assert any("qa-blue is no rule that forces one variant in test" in x for x in found)
    assert any("targeting[0]: 100 percent of a cohort" in item for item in found)


def test_the_name_starts_with_the_service() -> None:
    for name in ("hero", "crm.hero", "website.Hero", "website.a.b"):
        head = ff.read(TEXT.replace(f"{HERO}:", f"{name}:"))
        assert lint(head) == [
            f"{name}: the name must be website.<flag> in small letters,"
            " at most 100 characters"
        ]


KILLED = ff.read(ks.kill_text(BASE, HERO, "test"))


def by_hand(flag: dict[str, Any]) -> None:
    """The kill shape as a person may write it, with percentages of 0."""
    none = {"control": 100, "blue": 0, "red": 0}
    flag["targeting"][1]["percentage"] = none
    flag["targeting"][2]["percentage"] = none
    del flag["scheduledRollout"]


def test_the_kill_passes_after_the_end_date_and_rests() -> None:
    assert any("ended on 2027-01-03" in item for item in lint(BASE, BASE, now=LATE))
    assert lint(KILLED, BASE, now=LATE) == []
    assert lint(changed(HERO, by_hand), BASE, now=LATE) == []
    # Later pull requests find the killed flag as it is.
    other = ff.read(KILLED.text.replace("# A ladder flag.", "# x"))
    assert lint(other, KILLED, now=LATE) == []
    next_step = KILLED.text.replace('{"on": 5, "off": 95}', '{"on": 1, "off": 99}')
    assert lint(ff.read(next_step), KILLED, now=NOW) == []


def kill_and(change: Change) -> ff.FlagFile:
    def both(flag: dict[str, Any]) -> None:
        by_hand(flag)
        change(flag)

    return changed(HERO, both)


@pytest.mark.parametrize(
    "head",
    [
        changed(HERO, at("experiment/hypothesis", "Something else entirely.")),
        changed(HERO, at("experiment/maximumDurationDays", 300)),
        changed(HERO, at("scheduledRollout", ...)),
        kill_and(at("experiment/killCondition", "Never, whatever happens.")),
        kill_and(at("defaultRule/variation", "red")),
        kill_and(at("targeting/1/percentage", {"control": 99, "red": 1})),
        kill_and(at("targeting/1/query", "qa eq false")),
        kill_and(at("targeting/2", ...)),
        kill_and(at("targeting/0/variation", "red")),
        kill_and(at("trackEvents", False)),
        kill_and(at("disable", True)),
    ],
)
def test_any_other_change_fails_after_the_end_date(head: ff.FlagFile) -> None:
    assert lint(head, BASE, now=LATE)


def test_a_kill_does_not_wait_for_another_flag() -> None:
    late = BASE.text.replace("website.hero", "website.old").partition("# A ladder")[0]
    base = ff.read(TEXT + late.partition("\n")[2])
    assert lint(ff.read(ks.kill_text(base, HERO, "test")), base, now=LATE) == []
    assert lint(ff.read(ks.kill_text(base, SEARCH, "test")), base, now=LATE) == []
    assert lint(base, base, now=LATE)


def test_an_experiment_cannot_leave_its_rules_by_losing_the_block() -> None:
    def plain(flag: dict[str, Any]) -> None:
        del flag["experiment"]
        flag["variations"] = {"on": True, "off": False}
        flag.update(codeDefault=False, defaultRule={"variation": "off"}, targeting=[])
        del flag["scheduledRollout"]

    head = changed(HERO, plain)
    text = "experiment: kill the experiment before you remove the block"
    default = "codeDefault: may not change; use a new key for a new default"
    assert lint(head, BASE) == [f"{HERO}: {default}", f"{HERO}: {text}"]
    assert lint(head, ff.read(TEXT.replace("owner:", "own:"))) == []
    free = {**BASE.flags, **KILLED.flags, HERO: head.flags[HERO]}
    assert lint(replace(head, flags=free), KILLED) == [f"{HERO}: {default}"]


def test_a_new_flag_starts_at_the_first_step() -> None:
    late = datetime(2027, 1, 12, tzinfo=timezone.utc)
    past = "scheduledRollout[0].date: a new step is in the past"
    only = ff.read(json.dumps({SEARCH: changed(SEARCH, steps(half(1))).flags[SEARCH]}))
    assert lint(only, now=late) == []
    assert lint(only, ff.FlagFile(), now=late) == [f"{SEARCH}: {past}"]
    # A flag of main that breaks a newer rule can be repaired, with the steps it had.
    flag = only.flags[SEARCH]
    bad = {**flag, "note": "x"}
    assert lint(only, ff.read(json.dumps({SEARCH: bad})), now=late) == []
    # Nobody was served while it was disabled, so its steps are new again.
    killed = ff.read(json.dumps({SEARCH: {**bad, "disable": True}}))
    assert lint(only, killed, now=late) == [f"{SEARCH}: {past}"]
    bad["scheduledRollout"] = 5
    broken = ff.read(json.dumps({SEARCH: bad}))
    assert lint(only, broken, now=late) == [f"{SEARCH}: {past}"]
    # The start of a ramp counts like the date of its step.
    ramped = changed(
        SEARCH, steps(ramp(0, 1, initial={"date": "2026-12-01T00:00:00Z"}))
    )
    assert any(past in item for item in lint(ramped, ff.FlagFile()))


def test_a_running_experiment_keeps_its_end() -> None:
    start, days = "experiment/startDate", "experiment/maximumDurationDays"
    moved = changed(HERO, at(start, "2026-12-21"))
    longer = changed(HERO, at(days, 15))
    assert lint(moved, BASE) == [
        f"{HERO}: experiment.startDate: may not change while the experiment runs"
    ]
    assert lint(longer, BASE) == [
        f"{HERO}: experiment.maximumDurationDays: may not grow while it runs"
    ]
    assert lint(changed(HERO, at(days, 13)), BASE) == []
    # Nobody has seen it yet, so everything may still move.
    early = datetime(2026, 12, 19, tzinfo=timezone.utc)
    quiet = {**json.loads(json.dumps(BASE.flags))}
    del quiet[HERO]["targeting"][2]
    planned = ff.read(json.dumps(quiet))
    quiet[HERO]["experiment"].update(startDate="2026-12-21", maximumDurationDays=30)
    assert lint(ff.read(json.dumps(quiet)), planned, now=early) == []


def test_nobody_can_change_what_control_means() -> None:
    """Else everybody gets the new value at once, and a kill keeps it."""

    def swap_values(flag: dict[str, Any]) -> None:
        flag["codeDefault"] = "blue"
        flag["variations"].update(control="blue", blue="plain")

    def swap_control(flag: dict[str, Any]) -> None:
        flag["codeDefault"] = flag["experiment"]["control"] = "blue"
        flag["defaultRule"] = {"variation": "blue"}
        flag["targeting"] = [flag["targeting"][1]]
        flag["targeting"][0]["percentage"] = {"red": 100}
        del flag["experiment"]["qaRules"], flag["scheduledRollout"]

    default = f"{HERO}: codeDefault: may not change; use a new key for a new default"
    value = f"{HERO}: variations.{{}}: may not get another value; add a variation"
    both = [default, value.format("control"), value.format("blue")]
    assert lint(changed(HERO, swap_values)) == []
    assert lint(changed(HERO, swap_control)) == []
    for base in (BASE, KILLED):
        # After a kill the old step of the file is a new one, and in the past.
        found = lint(changed(HERO, swap_values), base)
        assert [item for item in found if "scheduledRollout" not in item] == both
        assert lint(changed(HERO, swap_control), base) == [default]
    more = changed(HERO, at("variations/green", "green"))
    assert lint(more, BASE) == []


def test_a_new_step_may_not_lie_in_the_past() -> None:
    # Else one merge would jump over steps that nobody has seen.
    old = "2026-12-20T09:00:00Z"
    head = ff.read(TEXT.replace("2026-12-26T09:00:00Z", old))
    text = f"{SEARCH}: scheduledRollout[0].date: a new step is in the past"
    assert lint(head, BASE) == [text]
    assert lint(head, head) == []
    # A disabled flag comes back as a new one.
    off = ff.read(ks.kill_text(head, SEARCH, "test"))
    assert lint(off, off) == []
    assert lint(head, off) == [text]


def test_a_removed_flag_may_not_be_in_the_code(tmp_path: Path) -> None:
    def git(*command: str) -> None:
        subprocess.run(["git", "-C", str(tmp_path), *command], check=True)

    git("init", "-q")
    (tmp_path / "src").mkdir()
    (tmp_path / "deploy/flags").mkdir(parents=True)
    (tmp_path / PATH).write_text(TEXT)
    (tmp_path / "notes.md").write_text(SEARCH)
    code = tmp_path / "src/a.ts"
    head = ff.read(TEXT.partition("# A ladder")[0])
    answers = []
    for text in (f"use('{SEARCH}')", f"use('{SEARCH}-page')", "use('websiteXsearch')"):
        code.write_text(text)
        git("add", ".")
        git("-c", "user.name=a", "-c", "user.email=a@b", "commit", "-qm", "x")
        search = fl.search_in(tmp_path, "HEAD")
        answers.append(lint(head, BASE, search=search))
    used = f"{SEARCH}: is removed, but src/a.ts still uses it"
    assert answers == [[used], [], []]
    with pytest.raises(rp.RefusedError, match="cannot search the code"):
        fl.search_in(tmp_path, "none")(SEARCH)
    with pytest.raises(rp.RefusedError, match="name the code with --code"):
        lint(head, BASE)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("a: [", "no valid flag file"),
        ("- a", "must map names to flags"),
        ("a: 1\na: 2", "line 2: a is there twice"),
        ("a: {on: 1}", 'line 1: write the name in quotes, like "on"'),
        ("a: &x 1\nb: *x", "line 2: aliases are not allowed"),
        ("a:\n  b: yes", "line 2: write yes as JSON does"),
        ("a: 010", "write 010 as JSON does"),
        ("a: .nan", "write .nan as JSON does"),
        ("a: 1e3", "put 1e3 in quotes"),
        ("a: 0o17", "put 0o17 in quotes"),
        ("a: [08]", "put 08 in quotes"),
        ("a: 2026-12-24", "put 2026-12-24 in quotes"),
        ("a: !!set {b}", "line 1: the tag"),
        ("a: !!binary aGk=", "line 1: the tag"),
        ("a: !!python/name:os.system x", "line 1: the tag"),
        ("a: !!binary true", "line 1: the tag"),
        ("a: !!timestamp 5", "line 1: the tag"),
        ("a: !!int x", "no valid flag file"),
        ("a: 1\n---\nb: 2", "no valid flag file"),
        ("a: \x00", "no valid flag file"),
    ],
)
def test_an_unclear_file_is_refused(text: str, message: str) -> None:
    with pytest.raises(ff.FlagFileError, match="(?s)" + message):
        ff.read(text)


# ------------------------------------------------------------------ the kill text


def test_a_kill_keeps_every_other_line() -> None:
    before, after = TEXT.splitlines(), KILLED.text.splitlines()
    assert [line for line in after if line not in before] == [
        '      variation: "control" # QA sees both',
        '      variation: "control"',
    ]
    assert "# the start" in KILLED.text and "# forced" in KILLED.text
    assert "scheduledRollout" not in KILLED.text.partition("# A ladder")[0]
    assert KILLED.flags[SEARCH] == BASE.flags[SEARCH]
    assert ks.kill_text(KILLED, HERO, "test") == KILLED.text


def test_a_kill_in_prod_sets_every_rule_to_control() -> None:
    flag = ff.read(ks.kill_text(BASE, HERO, "prod")).flags[HERO]
    assert [rule["variation"] for rule in flag["targeting"]] == ["control"] * 3
    assert not ff.exposed(flag, HERO, "prod") and not ff.exposed(flag, HERO, "test")
    assert ff.exposed(BASE.flags[HERO], HERO, "test")


def test_a_ladder_flag_is_disabled() -> None:
    text = ks.kill_text(BASE, SEARCH, "test")
    assert "website.search:\n  disable: true\n  codeDefault: false\n" in text
    assert lint(ff.read(text), BASE) == []
    assert not ff.exposed(ff.read(text).flags[SEARCH], SEARCH, "test")
    again = text.replace("disable: true", "disable: false # not yet")
    assert ks.kill_text(ff.read(again), SEARCH, "test") == text.replace(
        "disable: true", "disable: true # not yet"
    )


def test_a_kill_can_write_the_short_form_too() -> None:
    flat = "\n".join(
        f"{json.dumps(name)}: {json.dumps(flag)}" for name, flag in BASE.flags.items()
    )
    file = ff.read(flat)
    for name in (HERO, SEARCH):
        file = ff.read(ks.kill_text(file, name, "test"))
    assert ks.is_kill(BASE.flags[HERO], file.flags[HERO], HERO, "test")
    assert file.flags[SEARCH]["disable"] is True
    first = json.loads(json.dumps(BASE.flags[HERO]))
    steps_first = {"scheduledRollout": first.pop("scheduledRollout"), **first}
    text = json.dumps({HERO: steps_first})
    assert "scheduledRollout" not in ks.kill_text(ff.read(text), HERO, "test")


def test_a_kill_without_a_last_line_break_or_targeting() -> None:
    head = TEXT.partition("  targeting:")[0]
    tail = TEXT.partition("  defaultRule: {variation: control}")[2]
    text = (
        f"{head}  defaultRule: {{variation: control}}{tail.partition('# the last')[0]}"
    )
    killed = ks.kill_text(ff.read(text.rstrip()), HERO, "test")
    assert killed == f"{head}  defaultRule: {{variation: control}} # the start\n"


def test_a_kill_that_would_change_more_is_not_written(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ks, "_disable", lambda _node: (0, 0, "website.x: 1\n"))
    with pytest.raises(ff.FlagFileError, match="without another change"):
        ks.kill_text(BASE, SEARCH, "test")


# ------------------------------------------------------------------ schemas


def test_every_schema_uses_only_what_the_checker_knows() -> None:
    def walk(schema: Any) -> None:
        assert set(schema) <= set(js.KEYWORDS) | js.NOTES | {"$ref"}
        for name in ("properties", "$defs"):
            for item in schema.get(name, {}).values():
                walk(item)
        for name in ("items", "propertyNames", "additionalProperties"):
            if isinstance(schema.get(name), dict):
                walk(schema[name])

    paths = sorted(js.SCHEMAS.glob("*.json"))
    assert len(paths) == 5
    for path in paths:
        walk(js.load(path.name.removesuffix(".schema.json")))


def test_the_schema_checker_refuses_what_it_does_not_know() -> None:
    with pytest.raises(ValueError, match="unknown keywords: .'oneOf'"):
        js.problems({}, {"oneOf": []})
    assert js.problems(1, {"type": "string"}) == [
        "the document: must be of type string"
    ]
    assert js.problems("a\n", {"type": "string", "pattern": "^a$"})
    assert js.problems("abc", {"maxLength": 2}) == [
        "the document: has over 2 characters"
    ]


# ------------------------------------------------------------------ command line


def run(*argv: str, api: Any = None, now: Any = NOW, token: str = "t") -> int:
    return fl.main(list(argv), {"GH_TOKEN": token}, api, now)


def test_files_on_disk(tmp_path: Path, capsys: Any) -> None:
    old, new, record = (tmp_path / name for name in ("old", "new", "record"))
    old.write_text(TEXT)
    new.write_text(KILLED.text)
    argv = ["files", "--service", "website", "--environment", "test"]
    assert run(*argv, str(old)) == 0
    assert run(*argv, "--base", str(old), str(new), now=LATE) == 0
    assert run(*argv, str(new), now=LATE) == 1
    assert (
        "::error::website.hero: experiment.maximumDuration" in capsys.readouterr().err
    )
    big = changed(SEARCH, steps(half(1), half(5), half(25)))
    new.write_text(big.text)
    assert run(*argv, str(new)) == 1
    record.write_text(json.dumps(RECORD))
    argv += ["--availability-record", str(record)]
    assert run(*argv, str(new)) == 0
    record.write_text(json.dumps({**RECORD, "services": {"crm": {"rto": "1"}}}))
    assert run(*argv, str(new)) == 1
    assert "services.crm.rpo: is missing" in capsys.readouterr().err
    record.write_text(json.dumps({**RECORD, "services": {}}))
    assert run(*argv, str(new)) == 1
    gone = ["--base", str(old), "--code", str(tmp_path), "--code-revision", "x"]
    new.write_text(TEXT.partition("# A ladder")[0])
    assert run(*argv[:5], *gone, str(new)) == 1
    assert "cannot search the code" in capsys.readouterr().err


PULL = ["pull", "--repo", REPO, "--number", "1", "--head", HEAD]


def opened(text: str, login: str = "somebody", base: str | None = TEXT) -> FakeGitHub:
    api = FakeGitHub(base)
    api.commit(HEAD, text)
    api.pull(HEAD, login, "x")
    return api


def test_a_pull_request_is_read_over_the_api(capsys: Any) -> None:
    # The first step of the file is over: a new flag would jump over it.
    assert run(*PULL, api=opened(TEXT, base=None)) == 1
    assert "[0].date: a new step is in the past" in capsys.readouterr().err
    fresh = changed(HERO, at("scheduledRollout", ...)).flags
    fresh = {HERO: json.loads(json.dumps(fresh[HERO]))}
    del fresh[HERO]["targeting"][2]
    assert run(*PULL, api=opened(json.dumps(fresh), base=None)) == 0
    broken = opened(TEXT.replace("owner:", "own:"))
    assert run(*PULL, api=broken) == 1
    assert f"{PATH}: {HERO}: experiment.owner: is missing" in capsys.readouterr().err
    assert run(*PULL, api=opened("a: [")) == 1
    # A broken file on main can be repaired.
    assert run(*PULL, api=opened(TEXT, base="a: [")) == 0
    gone = opened(TEXT)
    del gone.trees[HEAD][PATH]
    assert run(*PULL, api=gone) == 1
    assert "name the code with --code" in capsys.readouterr().err
    link = opened(TEXT)
    link.trees[HEAD][PATH] = ("120000", "other")
    assert run(*PULL, api=link) == 1
    assert "must be an ordinary file" in capsys.readouterr().err


def test_a_pull_request_without_flags_passes() -> None:
    api = opened(TEXT, "vilna-release[bot]")
    api.trees[HEAD]["deploy/chart/release.yaml"] = ("100644", "x")
    assert run(*PULL, api=api) == 0


BOT = "vilna-release[bot]"


def test_the_app_may_write_only_the_exact_kill(capsys: Any) -> None:
    assert run(*PULL, api=opened(KILLED.text, BOT)) == 0
    assert run(*PULL, api=opened(ks.kill_text(BASE, SEARCH, "test"), BOT)) == 0
    twice = ks.kill_text(KILLED, SEARCH, "test")
    enabled = ks.kill_text(BASE, SEARCH, "test").replace("disable: true", "x: 1")
    comment = KILLED.text + "# more\n"
    for text in (twice, enabled, comment, changed(HERO, by_hand).text, TEXT + "#\n"):
        assert run(*PULL, api=opened(text, BOT)) == 1
        assert "only write the exact kill of one flag" in capsys.readouterr().err
    more = opened(KILLED.text, BOT)
    more.trees[HEAD]["src/a.ts"] = ("100644", "b")
    assert run(*PULL, api=more) == 1
    assert "a kill changes only one file" in capsys.readouterr().err
    assert run(*PULL, api=opened(KILLED.text, BOT, base="a: [")) == 1


def test_a_kill_leaves_a_malformed_flag_alone() -> None:
    bad = TEXT.replace("codeDefault: false", "code: false")
    text = ks.kill_text(ff.read(bad), HERO, "test")
    assert run(*PULL, api=opened(text, BOT, base=bad)) == 0


def test_the_run_belongs_to_one_commit_and_one_repository(capsys: Any) -> None:
    assert run(*PULL[:-1], MAIN, api=opened(TEXT)) == 1
    other = opened(TEXT)
    other.pulls[0]["base"]["ref"] = "next"
    assert run(*PULL, api=other) == 1
    assert run(*PULL, api=opened(TEXT), token="") == 1
    argv = [item.replace(REPO, "evil/website") for item in PULL]
    assert run(*argv, api=opened(TEXT)) == 1
    assert "needs a repository of VilnaCRM-Org" in capsys.readouterr().err


# ------------------------------------------------------------------ workflow and docs

WORKFLOW = ROOT / ".github/workflows/flags-lint.yml"


def test_the_required_check_runs_nothing_of_the_pull_request() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    document: dict[Any, Any] = yaml.safe_load(text)
    assert document[True] == {"workflow_call": None}
    assert document["permissions"] == {}
    assert list(document["jobs"]) == ["flags-lint"]
    job = document["jobs"]["flags-lint"]
    # The service calls it in a job `flags`.
    assert fc.FLAGS_CHECK[0] == f"flags / {job['name']}"
    assert "if" not in job and "secrets." not in text
    assert job["permissions"] == {"contents": "read", "pull-requests": "read"}
    checkouts = [
        step for step in job["steps"] if "actions/checkout@" in step.get("uses", "")
    ]
    assert [step["with"] for step in checkouts] == [
        {
            "repository": "VilnaCRM-Org/bootstrap-infrastructure",
            "ref": "refs/heads/main",
            "persist-credentials": False,
        }
    ]
    assert all("${{" not in step.get("run", "") for step in job["steps"])
    assert "--bare" in text and '"$EVENT" != pull_request_target' in text
    assert all("if" not in step for step in job["steps"])


def test_the_example_of_the_docs_is_valid() -> None:
    text = (ROOT / "docs/experiments.md").read_text(encoding="utf-8")
    example = text.partition("```yaml\nwebsite.")[2].partition("```")[0]
    file = ff.read(f"website.{example}")
    assert list(file.flags) == ["website.hero", "website.search"]
    assert lint(file) == []
    template = ROOT / ".github/PULL_REQUEST_TEMPLATE/experiment.md"
    for field in js.load("experiment")["required"]:
        assert f"`{field}`" in text, field
        assert f"`{field}`" in template.read_text(encoding="utf-8"), field
