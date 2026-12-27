"""Read ``deploy/flags/<env>.yaml`` strictly (S9.6, S37.10).

The relay is a Go program and reads some YAML differently from PyYAML. One file that it
cannot read stops the updates of all services. So anything unclear is refused here:
unquoted ``on`` and ``off`` as names, a repeated key, an alias, a tag.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

import yaml

PLAIN_RE = re.compile(r"true|false|-?(0|[1-9][0-9]*)(\.[0-9]+)?")
# The relay may read such a text as a number or a time.
UNCLEAR_RE = re.compile(r"[-+]?\.?[0-9][\w.:+-]*")
DATES = ("date", "startDate")
SERVES = ("variation", "percentage", "progressiveRollout")
QA_RULE = "qa"
QA_QUERY = "qa eq true"
MAP_TAG, SEQ_TAG, STR_TAG = (
    f"tag:yaml.org,2002:{name}" for name in ("map", "seq", "str")
)
SCALARS = {
    f"tag:yaml.org,2002:{name}" for name in ("str", "bool", "int", "float", "null")
}


class FlagFileError(ValueError):
    """The file cannot be read without a doubt."""


class _Loader(yaml.SafeLoader):
    """A loader without aliases, which keeps a date as the text that the relay reads."""

    def compose_node(self, parent: Any, index: Any) -> Any:
        """Refuse an alias."""
        if self.check_event(yaml.AliasEvent):
            line = self.peek_event().start_mark.line + 1
            raise FlagFileError(f"line {line}: aliases are not allowed")
        return super().compose_node(parent, index)


_Loader.yaml_implicit_resolvers = {
    first: [item for item in resolvers if not item[0].endswith(":timestamp")]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def _value(loader: _Loader, node: yaml.Node, key: str = "") -> Any:
    """Return the plain value of a node."""
    line = node.start_mark.line + 1
    if isinstance(node, yaml.MappingNode) and node.tag == MAP_TAG:
        return _mapping(loader, node)
    if isinstance(node, yaml.SequenceNode) and node.tag == SEQ_TAG:
        return [_value(loader, item) for item in node.value]
    if isinstance(node, yaml.ScalarNode) and node.tag in SCALARS:
        return _scalar(loader, node, key, line)
    raise FlagFileError(f"line {line}: the tag {node.tag} is not allowed")


def _scalar(loader: _Loader, node: yaml.ScalarNode, key: str, line: int) -> Any:
    """Return a value that the relay reads the same way."""
    value = loader.construct_object(node)
    plain = isinstance(value, str) and node.style is None
    if plain and key not in DATES and UNCLEAR_RE.fullmatch(value):
        raise FlagFileError(f"line {line}: put {value} in quotes")
    # The relay reads another YAML: `yes` is a text there, and 010 another number.
    if isinstance(value, str) or PLAIN_RE.fullmatch(node.value):
        return value
    raise FlagFileError(f"line {line}: write {node.value} as JSON does")


def _mapping(loader: _Loader, node: yaml.MappingNode) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for key, value in node.value:
        line = key.start_mark.line + 1
        if key.tag != STR_TAG or not isinstance(key, yaml.ScalarNode):
            raise FlagFileError(f'line {line}: write the name in quotes, like "on"')
        if key.value in found:
            raise FlagFileError(f"line {line}: {key.value} is there twice")
        found[key.value] = _value(loader, value, key.value)
    return found


@dataclass(frozen=True)
class FlagFile:
    """One parsed file: its text, its flags and their places in the text."""

    text: str = ""
    flags: dict[str, Any] = field(default_factory=dict)
    nodes: dict[str, yaml.Node] = field(default_factory=dict)


def read(text: str) -> FlagFile:
    """Parse the text of a flag file."""
    try:
        loader = _Loader(text)
        root = loader.get_single_node()
        flags = {} if root is None else _value(loader, root)
    except (yaml.YAMLError, RecursionError, ValueError) as error:
        raise FlagFileError(f"no valid flag file: {error}") from None
    if not isinstance(flags, dict):
        raise FlagFileError("no valid flag file: it must map names to flags")
    nodes = {} if root is None else {key.value: value for key, value in root.value}
    return FlagFile(text, flags, nodes)


def same(one: Any, other: Any) -> bool:
    """Compare two values like JSON does, where ``true`` is not ``1``."""
    return json.dumps(one, sort_keys=True) == json.dumps(other, sort_keys=True)


def control(flag: dict[str, Any]) -> str:
    """Return the control variant, or the variation of a ladder flag that is off."""
    if "experiment" in flag:
        return str(flag["experiment"]["control"])
    return next(name for name, value in flag["variations"].items() if value is False)


def shares(rule: dict[str, Any], base: str) -> tuple[float, float]:
    """Return the percent that do not get ``base``: at first and at the end."""
    if "variation" in rule:
        share = 0.0 if rule["variation"] == base else 100.0
        return share, share
    if "percentage" in rule:
        parts = rule["percentage"].items()
        # 1.1 + 3.9 is not exactly 5 for a computer.
        share = round(sum(part for name, part in parts if name != base), 6)
        return share, share
    ramp = rule["progressiveRollout"]
    first, last = ramp["initial"], ramp["end"]
    if first["variation"] != base:
        return 100.0, 100.0
    if last["variation"] == base:
        return 0.0, 0.0
    return first["percentage"], last["percentage"]


def forced(flag: dict[str, Any], rule: dict[str, Any], name: str, env: str) -> bool:
    """Return whether the rule forces one variant for a QA session, in test only."""
    names = flag.get("experiment", {}).get("qaRules", [])
    wanted = qa_context(name, str(rule.get("variation")))
    query = f'qa-agents eq "{wanted["qa-agents"]}"'
    return env == "test" and rule["name"] in names and rule["query"].strip() == query


def qa_context(name: str, variant: str) -> dict[str, str]:
    """Return the attribute of the evaluation context that forces a variant."""
    return {"qa-agents": f"{name}={variant}"}


def instant(text: str) -> datetime:
    """Return a moment of the file; raise ``ValueError`` for an impossible one."""
    return datetime.fromisoformat(text)


def end_date(experiment: dict[str, Any]) -> date:
    """Return the first day (UTC) on which the experiment may not run any more."""
    start = date.fromisoformat(experiment["startDate"])
    return start + timedelta(days=experiment["maximumDurationDays"])


def ended(experiment: dict[str, Any], now: datetime) -> bool:
    """Return whether the maximum duration is over."""
    return now.astimezone(timezone.utc).date() >= end_date(experiment)


def exposed(flag: dict[str, Any], name: str, env: str) -> bool:
    """Return whether anybody but a forced QA session can miss control."""
    if flag.get("disable") is True:
        return False
    return any(max(shares(rule, control(flag))) > 0 for rule in _rules(flag, name, env))


def _rules(flag: dict[str, Any], name: str, env: str) -> Iterator[dict[str, Any]]:
    yield flag["defaultRule"]
    yield from (step["defaultRule"] for step in flag.get("scheduledRollout", []))
    for rule in flag.get("targeting", []):
        if not forced(flag, rule, name, env):
            yield rule
