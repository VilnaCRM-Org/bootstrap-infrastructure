"""The kill shape of FR-45: what it is, and how to write it (S37.13).

An experiment serves its control variant to everybody: the default rule and each
targeting rule serve only control, and no rollout step is left. A named rule that forces
a variant for a QA session stays, in test only. A ladder flag is disabled instead.
Nothing else of the flag may change.
"""

from __future__ import annotations

import json
from typing import Any

import yaml
from _flag_file import SERVES, FlagFile, FlagFileError, control, forced, read, same

Edit = tuple[int, int, str]


def _serves_only(rule: dict[str, Any], base: str) -> bool:
    """Return whether the rule gives control to everybody whom it matches."""
    if "percentage" in rule:
        parts = rule["percentage"]
        return parts.get(base) == 100 and sum(parts.values()) == 100
    return rule.get("variation") == base


def _rest(rule: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in rule.items() if key not in SERVES}


def _killed(old: dict[str, Any], new: dict[str, Any], base: str) -> bool:
    if _serves_only(old, base):
        return same(old, new)
    return same(_rest(old), _rest(new)) and _serves_only(new, base)


def _frame(flag: dict[str, Any]) -> dict[str, Any]:
    """Return what no kill changes."""
    changing = {"defaultRule", "targeting", "scheduledRollout"}
    return {key: value for key, value in flag.items() if key not in changing}


def is_kill(old: Any, new: Any, name: str, env: str) -> bool:
    """Return whether ``new`` is ``old`` in the kill shape, and nothing else.

    Both must have the right structure. A flag that is killed already equals its kill.
    """
    if "experiment" not in old:
        return same({**old, "disable": True}, new)
    before, after = old.get("targeting", []), new.get("targeting", [])
    if "scheduledRollout" in new or not same(_frame(old), _frame(new)):
        return False
    if len(before) != len(after):
        return False
    base = control(old)
    rules = [(old["defaultRule"], new["defaultRule"], False)]
    for one, two in zip(before, after, strict=True):
        rules.append((one, two, forced(old, one, name, env)))
    return all(
        same(one, two) if stays else _killed(one, two, base)
        for one, two, stays in rules
    )


def kill_text(file: FlagFile, name: str, env: str) -> str:
    """Return the text of the file with one flag killed; all other text stays."""
    flag, node = file.flags[name], file.nodes[name]
    if "experiment" in flag:
        edits = _experiment_edits(file, name, env)
    else:
        edits = [_disable(node)]
    text = file.text
    for start, stop, new in sorted(edits, reverse=True):
        text = text[:start] + new + text[stop:]
    result = read(text)
    others = {**file.flags, name: None}
    if not is_kill(flag, result.flags.get(name), name, env) or not same(
        others, {**result.flags, name: None}
    ):
        raise FlagFileError(f"cannot write the kill of {name} without another change")
    return text


def _is_flow(node: yaml.Node) -> bool:
    """Return whether the mapping is written with braces."""
    return isinstance(node, yaml.CollectionNode) and bool(node.flow_style)


def _pairs(node: yaml.Node) -> dict[str, tuple[yaml.Node, yaml.Node]]:
    return {key.value: (key, value) for key, value in node.value}


def _end(node: yaml.Node) -> int:
    """Return where the node ends; PyYAML counts the comments after a block too."""
    if isinstance(node, yaml.CollectionNode) and not _is_flow(node):
        last = node.value[-1]
        return _end(last[1] if isinstance(last, tuple) else last)
    return node.end_mark.index


def _experiment_edits(file: FlagFile, name: str, env: str) -> list[Edit]:
    flag, node = file.flags[name], file.nodes[name]
    base, pairs = control(flag), _pairs(node)
    rules = [(flag["defaultRule"], pairs["defaultRule"][1])]
    if "targeting" in flag:
        listed = zip(flag["targeting"], pairs["targeting"][1].value, strict=True)
        rules += [item for item in listed if not forced(flag, item[0], name, env)]
    edits = [
        _serve(place, base) for rule, place in rules if not _serves_only(rule, base)
    ]
    if "scheduledRollout" in flag:
        edits.append(_without_steps(node, file.text))
    return edits


def _serve(rule: yaml.Node, base: str) -> Edit:
    pairs = _pairs(rule)
    key, value = next(pairs[name] for name in SERVES if name in pairs)
    return key.start_mark.index, _end(value), f"variation: {json.dumps(base)}"


def _without_steps(node: yaml.Node, text: str) -> Edit:
    """Remove ``scheduledRollout``: whole lines, or the entry of a ``{}`` mapping."""
    names = [key.value for key, _ in node.value]
    index = names.index("scheduledRollout")
    key, value = node.value[index]
    if not _is_flow(node):
        start = key.start_mark.index - key.start_mark.column
        # The rest of the last line, for example a comment, and its line break.
        rest = text[_end(value) :].partition("\n")
        return start, _end(value) + len(rest[0]) + len(rest[1]), ""
    if index:
        return _end(node.value[index - 1][1]), _end(value), ""
    return key.start_mark.index, node.value[1][0].start_mark.index, ""


def _disable(node: yaml.Node) -> Edit:
    pairs = _pairs(node)
    if "disable" in pairs:
        value = pairs["disable"][1]
        return value.start_mark.index, value.end_mark.index, "true"
    first = node.value[0][0].start_mark
    gap = ", " if _is_flow(node) else "\n" + " " * first.column
    return first.index, first.index, f"disable: true{gap}"
