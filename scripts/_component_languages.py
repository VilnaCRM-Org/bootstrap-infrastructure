"""The language of every platform component, and their page (S4.7, NFR-32)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from _bundle_images import licence_table

ALLOWED = frozenset({"Go", "Rust"})
# The four exceptions of NFR-32, as the last part of an image name. PgBouncer belongs to
# PostgreSQL.
ACCEPTED = frozenset({"postgresql", "pgbouncer", "valkey", "kafka", "pgbackrest"})
PAGE = "docs/platform-components.md"
HEADER = (
    "<!-- Written by `python scripts/platform_bundle.py table`; do not edit. The source"
    " is charts/vilna-platform/licences.yaml. -->\n"
)


def languages(table: Mapping[str, Any]) -> dict[str, str]:
    """Return the language of each image."""
    return {
        name: language
        for language, names in table["languages"].items()
        for name in names
    }


def _table_problems(images: set[str], listed: list[str]) -> list[str]:
    """Compare the images with the names in the language table."""
    twice = {name for name in listed if listed.count(name) > 1}
    found = [f"{name} has no language" for name in sorted(images - set(listed))]
    found += [f"{name} is not in images" for name in sorted(set(listed) - images)]
    return found + [f"{name} is listed twice" for name in sorted(twice)]


def _needs_reason(name: str, language: str) -> bool:
    return language not in ALLOWED and name.rpartition("/")[2] not in ACCEPTED


def _reason_problems(
    needed: Mapping[str, str], reasons: Mapping[str, Any]
) -> list[str]:
    """Return the components without a reason, and the reasons without a component."""
    found = [
        f"{name} is {language}: only Go and Rust pass without a reason in"
        " language_exceptions"
        for name, language in sorted(needed.items())
        if not str(reasons.get(name) or "").strip()
    ]
    extra = sorted(set(reasons) - set(needed))
    return found + [f"language_exceptions: {name} needs none" for name in extra]


def problems(table: Mapping[str, Any]) -> list[str]:
    """Compare the languages with the images of the table and with the policy."""
    listed = [name for names in table["languages"].values() for name in names]
    needed = {
        name: language
        for name, language in languages(table).items()
        if _needs_reason(name, language)
    }
    found = [f"languages: {i}" for i in _table_problems(set(table["images"]), listed)]
    return found + _reason_problems(needed, table.get("language_exceptions") or {})


def page(table: Mapping[str, Any], versions: Mapping[str, Any]) -> str:
    """Return the page with version, licence and language of every component."""
    exceptions = table.get("language_exceptions") or {}
    lines = ["", "## Languages", "", "| Component | Language | Reason |"]
    lines.append("| --- | --- | --- |")
    lines += [
        f"| `{name}` | {language} | {exceptions.get(name, '-')} |"
        for name, language in sorted(languages(table).items())
    ]
    return HEADER + "\n" + licence_table(table, versions) + "\n".join([*lines, ""])
