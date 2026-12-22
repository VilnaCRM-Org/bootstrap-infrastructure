"""Issues with the label ``hold-prod``: they stop every promotion (S8.7, issue 463).

Everybody with the triage role may close an issue or remove a label. So a hold ends only
when the owner has done one of the two. The events of the issue say who it was, and
nobody can change them.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Any

from _release_http import GitHub, HttpError
from _release_origin import MERGERS
from release_pr import RefusedError

HOLD_LABEL = "hold-prod"
OWNER = 9444106
OWNER_LOGIN = MERGERS[OWNER]
PAGE = 100
CHANGES = {
    "labeled": ("label", True),
    "unlabeled": ("label", False),
    "reopened": ("open", True),
    "closed": ("open", False),
}
OWN_LABEL = {"name": HOLD_LABEL}


def _pages(github: GitHub, path: str) -> Iterator[Any]:
    """Yield the items of every page; refuse an answer that is no list."""
    page, more = 1, True
    while more:
        items = github.call("GET", f"{path}per_page={PAGE}&page={page}")
        if not isinstance(items, list):
            raise RefusedError(f"it is unclear whether a {HOLD_LABEL} issue is open")
        yield from items
        page, more = page + 1, len(items) == PAGE


def _lifted(github: GitHub, repo: str, number: int) -> bool:
    """Return whether the owner has closed the issue or removed its label."""
    on = {"label": True, "open": True}
    for item in _pages(github, f"repos/{repo}/issues/{number}/events?"):
        change = CHANGES.get(item["event"])
        if change is None or item.get("label", OWN_LABEL)["name"] != HOLD_LABEL:
            continue
        key, value = change
        # Anybody may set a hold again, only the owner may end it.
        if value or (item["actor"] or {}).get("id") == OWNER:
            on[key] = value
    return not all(on.values())


def _deleted(error: HttpError) -> bool:
    """Return whether an issue is gone; only an administrator can delete one."""
    return error.status == 410


def active_holds(github: GitHub, repo: str, known: Iterable[int] = ()) -> list[int]:
    """Return the holds that the owner has not lifted; refuse an unclear answer.

    GitHub does not list an issue any more that has lost the label. ``known`` are the
    holds that an earlier run has seen, so that none can disappear this way.
    """
    path = f"repos/{repo}/issues?state=all&labels={HOLD_LABEL}&"
    numbers = {*known, *(int(item["number"]) for item in _pages(github, path))}
    found = []
    for number in sorted(numbers):
        try:
            if not _lifted(github, repo, number):
                found.append(number)
        except HttpError as error:
            if not _deleted(error):
                raise
    return found
