"""Check a document against a JSON schema of ``scripts/schemas``.

It knows only the keywords in ``KEYWORDS`` and refuses a schema that uses another one.
Standard library only: jobs that hold a token install nothing.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

SCHEMAS = Path(__file__).with_name("schemas")
TYPES: dict[str, tuple[type, ...]] = {
    "object": (dict,),
    "array": (list,),
    "string": (str,),
    "boolean": (bool,),
    "integer": (int,),
    "number": (int, float),
}
NOTES = {"$schema", "$defs", "title", "description"}


def load(name: str) -> dict[str, Any]:
    """Return the schema ``<name>.schema.json``."""
    path = SCHEMAS / f"{name}.schema.json"
    return dict(json.loads(path.read_text(encoding="utf-8")))


def problems(document: Any, schema: Mapping[str, Any], where: str = "") -> list[str]:
    """Return what is wrong, each with the path of the field."""
    return list(_check(document, schema, where, schema))


def _join(where: str, name: object) -> str:
    return f"{where}.{name}" if where else str(name)


def _check(
    value: Any, schema: Mapping[str, Any], where: str, root: Mapping[str, Any]
) -> Iterator[str]:
    if "$ref" in schema:
        schema = root["$defs"][schema["$ref"].removeprefix("#/$defs/")]
    unknown = set(schema) - set(KEYWORDS) - NOTES
    if unknown:
        raise ValueError(f"the schema uses unknown keywords: {sorted(unknown)}")
    kind = schema.get("type")
    if kind is not None and not _is(value, kind):
        yield f"{where or 'the document'}: must be of type {kind}"
        return
    for keyword, argument in schema.items():
        if keyword in KEYWORDS:
            yield from KEYWORDS[keyword](value, argument, where, root, schema)


def _is(value: Any, kind: str) -> bool:
    """Tell the types apart like JSON does: ``true`` is no number."""
    if isinstance(value, bool):
        return kind == "boolean"
    return isinstance(value, TYPES[kind])


Rule = Callable[[Any, Any, str, Mapping[str, Any], Mapping[str, Any]], Iterator[str]]


def _rule(test: Callable[[Any, Any], bool], text: str) -> Rule:
    """Return a rule that needs only the value and its argument."""

    def check(value: Any, argument: Any, where: str, *_: Any) -> Iterator[str]:
        if not test(value, argument):
            yield f"{where or 'the document'}: {text.format(argument)}"

    return check


def _matches(value: str, pattern: str) -> bool:
    # In Python ``$`` also matches before a last newline.
    return re.search(re.sub(r"\$$", r"\\Z", pattern), value) is not None


def _required(value: Any, names: Any, where: str, *_: Any) -> Iterator[str]:
    for name in names:
        if name not in value:
            yield f"{_join(where, name)}: is missing"


def _properties(
    value: Any, schemas: Any, where: str, root: Mapping[str, Any], _own: Any
) -> Iterator[str]:
    for name, schema in schemas.items():
        if name in value:
            yield from _check(value[name], schema, _join(where, name), root)


def _additional(
    value: Any, rule: Any, where: str, root: Mapping[str, Any], own: Any
) -> Iterator[str]:
    for name in value:
        if name in own.get("properties", {}):
            continue
        if rule is False:
            yield f"{_join(where, name)}: is not allowed here"
        else:
            yield from _check(value[name], rule, _join(where, name), root)


def _names(
    value: Any, schema: Any, where: str, root: Mapping[str, Any], _own: Any
) -> Iterator[str]:
    for name in value:
        yield from _check(name, schema, _join(where, name), root)


def _items(
    value: Any, schema: Any, where: str, root: Mapping[str, Any], _own: Any
) -> Iterator[str]:
    for index, item in enumerate(value):
        yield from _check(item, schema, f"{where}[{index}]", root)


KEYWORDS: dict[str, Rule] = {
    "type": _rule(lambda _value, _kind: True, ""),
    "required": _required,
    "properties": _properties,
    "additionalProperties": _additional,
    "propertyNames": _names,
    "items": _items,
    "enum": _rule(lambda value, allowed: value in allowed, "must be one of {}"),
    "pattern": _rule(_matches, "must match {}"),
    "minLength": _rule(lambda value, low: len(value) >= low, "needs {} characters"),
    "maxLength": _rule(lambda value, top: len(value) <= top, "has over {} characters"),
    "minItems": _rule(lambda value, low: len(value) >= low, "needs {} or more items"),
    "minProperties": _rule(lambda value, low: len(value) >= low, "needs {} or more"),
    "maxProperties": _rule(lambda value, top: len(value) <= top, "may have only {}"),
    "minimum": _rule(lambda value, low: value >= low, "must be {} or more"),
    "maximum": _rule(lambda value, top: value <= top, "must be {} or less"),
}
