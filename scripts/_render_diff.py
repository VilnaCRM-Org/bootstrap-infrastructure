"""Markdown blocks of a rendered diff, shared by the platform and the service diff.

Standard library only: ``service_manifest_diff.py`` runs without an install step.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Sequence

_CELL_UNSAFE = re.compile(r"[^A-Za-z0-9._:/+\- ]")


def _cell(value: object, limit: int = 80) -> str:
    text = _CELL_UNSAFE.sub("?", str(value))
    return text[:limit] + ("..." if len(text) > limit else "")


def _fence(text: str) -> str:
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def _unified_diff(base: str, head: str, label: str) -> list[str]:
    return list(
        difflib.unified_diff(
            base.splitlines(),
            head.splitlines(),
            fromfile=f"base/{label}",
            tofile=f"head/{label}",
            lineterm="",
        )
    )


def _details_block(title: str, lines: Sequence[str], limit: int) -> str | None:
    added = sum(1 for line in lines[2:] if line.startswith("+"))
    removed = sum(1 for line in lines[2:] if line.startswith("-"))
    summary = f"{_cell(title)}: +{added} -{removed} lines"
    overhead = len(summary) + 200
    if limit <= overhead:
        return None
    body = "\n".join(lines)
    note = ""
    if len(body) > limit - overhead:
        body = body[: limit - overhead - 40].rsplit("\n", 1)[0]
        note = "\n... diff truncated ..."
    fence = _fence(body)
    return (
        f"<details><summary>{summary}</summary>\n\n"
        f"{fence}diff\n{body}{note}\n{fence}\n\n</details>\n"
    )
