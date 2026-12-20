"""Convert a pinned Argo Rollouts CRD into strict kubeconform JSON schemas."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

import platform_versions as pv
import yaml

_CRD_GROUP = re.compile(
    r"[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*"
)
_CRD_KIND = re.compile(r"[A-Z][A-Za-z0-9]{0,62}")
_CRD_VERSION = re.compile(r"v\d+((alpha|beta)\d+)?", re.ASCII)
_MAX_GROUP = 253
_DATA_KEYS = frozenset({"default", "example", "enum", "const"})


def _open_object(node: dict[str, Any]) -> bool:
    """Return whether an object schema should gain ``additionalProperties: false``."""
    return (
        "properties" in node
        and "additionalProperties" not in node
        and node.get("x-kubernetes-preserve-unknown-fields") is not True
    )


def _strict(node: Any, root: bool = False) -> None:
    """Close every object schema, as kubeconform's openapi2jsonschema does.

    A mapping with ``properties`` and no ``additionalProperties`` gets
    ``additionalProperties: false`` unless it is the root or is marked
    ``x-kubernetes-preserve-unknown-fields: true``. The ``properties`` map
    itself is not a schema: only its values are walked as schemas.
    """
    if isinstance(node, list):
        for item in node:
            _strict(item)
    elif isinstance(node, dict):
        _strict_mapping(node, root)


def _schema_children(key: str, value: Any) -> list[Any]:
    """Return the sub-schemas under one key.

    ``properties`` holds a name map. ``default``, ``example``, ``enum`` and
    ``const`` hold data, not schemas, so they have no sub-schemas.
    """
    if key in _DATA_KEYS:
        return []
    if key == "properties" and isinstance(value, dict):
        return list(value.values())
    return [value]


def _strict_mapping(node: dict[str, Any], root: bool) -> None:
    if not root and _open_object(node):
        node["additionalProperties"] = False
    for key, value in node.items():
        for child in _schema_children(key, value):
            _strict(child)


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _read_crd(path: Path, rel: str, pin: str) -> Any:
    """Return the parsed CRD after its sha256 matches the pin."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise pv.ToolError(f"{rel}: cannot read the CRD: {exc}") from exc
    digest = hashlib.sha256(raw).hexdigest()
    if digest != pin:
        raise pv.ToolError(f"{rel}: sha256 {digest} does not match recorded {pin}")
    try:
        loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
        return yaml.load(raw, Loader=loader)  # nosec B506 - a SafeLoader
    except yaml.YAMLError as exc:
        raise pv.ToolError(f"{rel}: invalid YAML: {exc}") from exc


def _crd_spec(doc: Any, rel: str) -> dict[str, Any]:
    kind = _mapping(doc).get("kind")
    if (
        _mapping(doc).get("apiVersion") != "apiextensions.k8s.io/v1"
        or kind != "CustomResourceDefinition"
    ):
        raise pv.ToolError(f"{rel}: not an apiextensions.k8s.io/v1 CRD")
    return _mapping(_mapping(doc).get("spec"))


def _crd_names(spec: dict[str, Any], rel: str) -> tuple[str, str]:
    group, kind = spec.get("group"), _mapping(spec.get("names")).get("kind")
    if not (
        isinstance(group, str)
        and len(group) <= _MAX_GROUP
        and _CRD_GROUP.fullmatch(group)
    ):
        raise pv.ToolError(f"{rel}: spec.group is not a DNS-1123 subdomain")
    if not (isinstance(kind, str) and _CRD_KIND.fullmatch(kind)):
        raise pv.ToolError(f"{rel}: spec.names.kind does not match {_CRD_KIND.pattern}")
    return group, kind


def _crd_version(entry: Any, rel: str) -> tuple[str, dict[str, Any]]:
    name = _mapping(entry).get("name")
    schema = _mapping(_mapping(entry).get("schema")).get("openAPIV3Schema")
    if (
        isinstance(name, str)
        and _CRD_VERSION.fullmatch(name)
        and isinstance(schema, dict)
    ):
        return name, schema
    raise pv.ToolError(f"{rel}: a version lacks a valid name or schema")


def _crd_schemas(doc: Any, rel: str) -> list[tuple[str, dict[str, Any]]]:
    """Validate a CRD and return ``(relative path, strict schema)`` per version."""
    spec = _crd_spec(doc, rel)
    group, kind = _crd_names(spec, rel)
    versions = spec.get("versions")
    if not isinstance(versions, list) or not versions:
        raise pv.ToolError(f"{rel}: spec.versions is empty")
    found: list[tuple[str, dict[str, Any]]] = []
    for entry in versions:
        name, schema = _crd_version(entry, rel)
        _strict(schema, root=True)
        found.append((f"{group}/{kind.lower()}_{name}.json", schema))
    return found
