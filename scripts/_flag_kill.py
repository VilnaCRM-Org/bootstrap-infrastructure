"""The kill shape of a flag file: the only change of flags that needs no person (S8.3).

A kill gives every user the control variation, or disables the flag, and does nothing
else (FR-45). So the check computes the killed flag from the file on ``main`` and
accepts exactly that. Whoever wrote the commit, it can only switch something off.

The control variation is ``off``, or the one that ``metadata.control`` of the flag
names in the file on ``main``. A targeting rule with the name ``qa-forced`` may keep
its variation in the test file, so that a tester still sees the new behaviour.

YAML gives the same text several meanings (``on`` may be a boolean). So scalars are
compared as they are written, and repeated keys, anchors and tags are refused.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, NamedTuple

import yaml

PATH_RE = re.compile(r"deploy/flags/(test|prod)\.yaml")
QA_RULE = "qa-forced"
CONTROL = "off"
# Every way to give a part of the users another variation, now or later.
ROLLOUT = ("percentage", "progressiveRollout")


class KillError(Exception):
    """The change is not a kill; the message says why."""


class Scalar(NamedTuple):
    """One value as it is written: ``true`` and ``"true"`` differ."""

    text: str
    plain: bool


def _build(node: yaml.Node) -> Any:
    if isinstance(node, yaml.ScalarNode):
        return Scalar(node.value, node.style is None)
    if isinstance(node, yaml.SequenceNode):
        return [_build(item) for item in node.value]
    return _build_map(node)


def _build_map(node: yaml.Node) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for key, value in node.value:
        if not isinstance(key, yaml.ScalarNode) or key.value in found:
            raise KillError("a flag file must not repeat a key")
        if key.value == "<<":
            raise KillError("a flag file must not merge maps")
        found[key.value] = _build(value)
    return found


def parse(text: str) -> dict[str, dict[str, Any]]:
    """Return the flags of one file; refuse what two readers could understand twice."""
    try:
        for event in yaml.parse(text, Loader=yaml.SafeLoader):
            if getattr(event, "anchor", None) or getattr(event, "tag", None):
                raise KillError("a flag file must not use anchors, aliases or tags")
        node = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError as error:
        raise KillError("the flag file is not one YAML document") from error
    flags = _build(node) if node else {}
    if isinstance(flags, dict) and all(isinstance(v, dict) for v in flags.values()):
        return flags
    raise KillError("the flag file must be a map of flags")


def _text(value: Any) -> str:
    return value.text if isinstance(value, Scalar) else ""


def _control(name: str, flag: Mapping[str, Any]) -> str:
    metadata = flag.get("metadata")
    named = _text(metadata.get("control")) if isinstance(metadata, dict) else ""
    control = named or CONTROL
    variations = flag.get("variations")
    if not isinstance(variations, dict) or control not in variations:
        raise KillError(f"{name} has no control variation {control!r}")
    return control


def _killed_rule(rule: Any, control: str, env: str) -> Any:
    if not isinstance(rule, dict):
        raise KillError("a targeting rule must be a map")
    if env == "test" and _text(rule.get("name")) == QA_RULE:
        return rule
    kept = {key: value for key, value in rule.items() if key not in ROLLOUT}
    return {**kept, "variation": control}


def killed(name: str, flag: Mapping[str, Any], env: str) -> dict[str, Any]:
    """Return the flag after a kill; a text of ours matches any way to write it."""
    control = _control(name, flag)
    result = {key: value for key, value in flag.items() if key != "scheduledRollout"}
    result["defaultRule"] = {"variation": control}
    rules = flag.get("targeting")
    if rules is not None:
        if not isinstance(rules, list):
            raise KillError(f"{name}: targeting must be a list")
        result["targeting"] = [_killed_rule(rule, control, env) for rule in rules]
    return result


def _disabled(name: str, flag: Mapping[str, Any]) -> dict[str, Any]:
    """Return the disabled flag; users then get the default in the code."""
    control = flag["variations"][_control(name, flag)]
    if "codeDefault" not in flag or not _same(control, flag["codeDefault"]):
        raise KillError(
            f"{name}: codeDefault must be the value of the control variation"
        )
    return {**flag, "disable": Scalar("true", True)}


def _same(wanted: Any, found: Any) -> bool:
    # A text that ``killed`` puts in may be written with or without quotes.
    if type(wanted) is str:
        return isinstance(found, Scalar) and found.text == wanted
    if type(wanted) is not type(found) or len(wanted) != len(found):
        return False
    if isinstance(wanted, dict):
        return all(
            key in found and _same(value, found[key]) for key, value in wanted.items()
        )
    if isinstance(wanted, Scalar):
        return bool(wanted == found)
    return all(map(_same, wanted, found))


def check(path: str, before: str, after: str) -> list[str]:
    """Return the flags that the change kills; raise when it does anything else."""
    match = PATH_RE.fullmatch(path)
    if match is None:
        raise KillError("a kill changes only deploy/flags/test.yaml or prod.yaml")
    old, new = parse(before), parse(after)
    if old.keys() != new.keys():
        raise KillError("a kill neither adds nor removes a flag")
    changed = [name for name in old if not _same(old[name], new[name])]
    for name in changed:
        if "disable" in new[name] and "disable" not in old[name]:
            wanted = _disabled(name, old[name])
        else:
            wanted = killed(name, old[name], match[1])
        if not _same(wanted, new[name]):
            raise KillError(f"{name}: the change is not a kill")
    if not changed:
        raise KillError("the change kills no flag")
    return changed
