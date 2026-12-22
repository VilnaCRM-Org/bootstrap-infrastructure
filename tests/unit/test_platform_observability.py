"""The committed values of the add-on observability (S9.1, issue 468)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
ADDON = ROOT / "platform/addons/observability"
OPERATOR = "victoria-metrics-operator"


def load(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def image_refs(node: Any) -> list[str]:
    """Every ``repository:tag`` of the values, with the registry when it is set."""
    if not isinstance(node, dict):
        return []
    refs = [ref for value in node.values() for ref in image_refs(value)]
    if "repository" in node:
        parts = (node.get("registry"), node["repository"])
        refs.append(f"{'/'.join(filter(None, parts))}:{node['tag']}")
    return refs


def pinned_refs() -> set[str]:
    images = load(ROOT / "platform/versions.yaml")["addons"]["observability"]["images"]
    return {f"{item['name']}:{item['tag']}@{item['digest']}" for item in images}


def test_every_image_of_the_values_is_pinned() -> None:
    values = load(ADDON / "values.yaml")
    reloader = values[OPERATOR].pop("configReloader")["image"]
    assert set(image_refs(values)) == pinned_refs()
    # PV004 cannot hold the tag of the reloader, so its pin is checked here.
    operator = values[OPERATOR]["image"]
    assert reloader["repository"] == operator["repository"]
    tag, _, digest = reloader["tag"].partition("@sha256:")
    assert tag == f"config-reloader-{operator['tag'].partition('@')[0]}"
    assert len(digest) == 64 and digest not in operator["tag"]


def test_no_environment_changes_an_image() -> None:
    for env in ("local", "test", "prod"):
        assert image_refs(load(ADDON / f"values-{env}.yaml")) == [], env
