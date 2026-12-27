"""The one pin rule for actions and reusable workflows (S36.31, issue 713).

Every ``uses:`` of a workflow or of a local action names a full commit SHA. The only
exception is a path in this repository. A branch, a tag or a short SHA fails.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

_PINNED = re.compile(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}")
_IMAGE = re.compile(r"docker://[^@\s]+@sha256:[0-9a-f]{64}")


def is_pinned(uses: str) -> bool:
    """Whether one ``uses:`` value cannot change without a commit here."""
    if uses.startswith("./"):
        return True
    return bool(_PINNED.fullmatch(uses) or _IMAGE.fullmatch(uses))


def _values(node: Any) -> Iterator[str]:
    """Yield every ``uses`` below a node, of a job and of a step alike."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "uses" and isinstance(value, str):
                yield value
            else:
                yield from _values(value)
    elif isinstance(node, list):
        for item in node:
            yield from _values(item)


def unpinned(root: Path) -> list[str]:
    """Return ``file: value`` for each reference that breaks the rule."""
    found = []
    for path in sorted((root / ".github").rglob("*.y*ml")):
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        for uses in _values(document):
            if not is_pinned(uses):
                found.append(f"{path.relative_to(root)}: {uses}")
    return found
