"""Tests of the kill shape of a flag file (S8.3, FR-45)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _flag_kill as fk  # noqa: E402

PROD, TEST = "deploy/flags/prod.yaml", "deploy/flags/test.yaml"
HEAD = """website.banner:
  codeDefault: false
  variations: {"on": true, "off": false}
"""
RULES = """  targeting:
    - {name: qa-forced, query: key eq "qa", variation: "on"}
    - {name: beta, query: beta eq true, percentage: {"on": 50, "off": 50}}
"""
LIVE = (
    HEAD
    + RULES
    + """  defaultRule: {percentage: {"on": 5, "off": 95}}
  scheduledRollout:
    - date: 2027-01-12T09:00:00Z
      defaultRule: {percentage: {"on": 25, "off": 75}}
"""
)
OTHER = """website.search:
  codeDefault: false
  variations: {"on": true, "off": false}
  defaultRule: {variation: "off"}
"""
OFF = '  defaultRule: {variation: "off"}\n'
KILLED_RULES = """  targeting:
    - {name: qa-forced, query: key eq "qa", variation: "off"}
    - {name: beta, query: beta eq true, variation: "off"}
"""
QA_KEPT = KILLED_RULES.replace('"qa", variation: "off"', '"qa", variation: "on"')


def refused(before: str, after: str, path: str = PROD) -> str:
    with pytest.raises(fk.KillError) as error:
        fk.check(path, before, after)
    return str(error.value)


def test_a_kill_gives_everybody_the_control_variation() -> None:
    after = HEAD + KILLED_RULES + OFF + OTHER
    assert fk.check(PROD, LIVE + OTHER, after) == ["website.banner"]


def test_only_the_test_file_may_keep_the_forced_rule_of_a_tester() -> None:
    after = HEAD + QA_KEPT + OFF
    assert fk.check(TEST, LIVE, after) == ["website.banner"]
    assert "not a kill" in refused(LIVE, after)
    # In test the rule stays as it is: a kill does not have to touch it.
    assert "not a kill" in refused(LIVE, HEAD + KILLED_RULES + OFF, TEST)


def test_a_disabled_flag_is_a_kill() -> None:
    assert fk.check(PROD, LIVE, LIVE + "  disable: true\n") == ["website.banner"]
    enabled = LIVE + "  disable: false\n"
    assert fk.check(PROD, enabled, LIVE + "  disable: true\n") == ["website.banner"]
    # A text is no boolean: the relay would refuse the file and keep every old flag.
    assert "not a kill" in refused(LIVE, LIVE + '  disable: "true"\n')
    # A disabled flag gives the default in the code, which must be the control.
    for odd in (
        OTHER.replace("codeDefault: false", "codeDefault: true"),
        OTHER.replace("  codeDefault: false\n", ""),
    ):
        assert "codeDefault must be" in refused(odd, odd + "  disable: true\n")
    disabled = LIVE + "  disable: true\n"
    assert "not a kill" in refused(disabled, LIVE)


def test_the_control_variation_is_the_one_that_main_names() -> None:
    before = LIVE.replace(
        '{"on": true, "off": false}\n  targeting', "{a: 1, b: 2}\n  targeting"
    )
    assert "no control variation 'off'" in refused(before, HEAD + OFF)
    before = before.replace(
        "  codeDefault", "  metadata: {control: a}\n  codeDefault", 1
    )
    (rule,) = [fk.killed("x", flag, "prod") for flag in fk.parse(before).values()]
    assert rule["defaultRule"] == {"variation": "a"}
    after = before.partition("  targeting")[0] + KILLED_RULES.replace('"off"', "a")
    assert fk.check(PROD, before, after + "  defaultRule: {variation: a}\n")
    other = before.replace("control: a", "control: b")
    assert "not a kill" in refused(before, other)


@pytest.mark.parametrize(
    "after",
    [
        LIVE.replace('"on": 5, "off": 95', '"on": 100, "off": 0'),
        LIVE.replace('"on": 5, "off": 95', '"on": 0, "off": 100'),
        HEAD + KILLED_RULES + '  defaultRule: {variation: "on"}\n',
        # The rollout would switch it on again.
        HEAD
        + KILLED_RULES
        + OFF
        + LIVE.partition("  defaultRule")[2].partition("\n")[2],
        HEAD + RULES + OFF,
        HEAD + OFF,
        HEAD + KILLED_RULES + OFF + "  extra: 1\n",
        HEAD.replace("codeDefault: false", "codeDefault: true") + KILLED_RULES + OFF,
        HEAD.replace('"off": false', '"off": true') + KILLED_RULES + OFF,
        HEAD.replace('"off": false', '"off": "false"') + KILLED_RULES + OFF,
    ],
)
def test_anything_else_is_not_a_kill(after: str) -> None:
    assert "website.banner: the change is not a kill" in refused(LIVE, after)


def test_another_flag_must_stay_as_it_is() -> None:
    killed = HEAD + KILLED_RULES + OFF
    enabled = OTHER.replace('{variation: "off"}', '{variation: "on"}')
    assert "website.search" in refused(LIVE + OTHER, killed + enabled)
    assert "neither adds nor removes" in refused(LIVE + OTHER, killed)
    assert "neither adds nor removes" in refused(LIVE, killed + OTHER)
    assert "kills no flag" in refused(OTHER, OTHER + "# a comment\n")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (OTHER + OTHER, "repeat a key"),
        ("? [a]\n: {}\n", "repeat a key"),
        ("a: &x {b: 1}\nc: *x\n", "anchors"),
        ("a: !!map {}\n", "anchors"),
        ("a: {<<: {b: 1}}\n", "merge maps"),
        ("a: [", "not one YAML document"),
        ("a: {}\n---\nb: {}\n", "not one YAML document"),
        ("- a\n", "a map of flags"),
        ("a: 1\n", "a map of flags"),
    ],
)
def test_a_file_that_can_be_read_in_two_ways_is_refused(
    text: str, message: str
) -> None:
    assert message in refused(LIVE, text)


def test_odd_targeting_is_refused() -> None:
    for targeting, message in (("7", "must be a list"), ("[7]", "must be a map")):
        before = f"{OTHER}  targeting: {targeting}\n"
        after = before.replace("codeDefault: false", "codeDefault: true")
        assert message in refused(before, after)


def test_only_the_two_flag_files_and_no_empty_one() -> None:
    for path in ("deploy/flags/local.yaml", "x/deploy/flags/test.yaml", "a.yaml"):
        assert "changes only" in refused(LIVE, LIVE, path)
    assert "kills no flag" in refused("", "")
