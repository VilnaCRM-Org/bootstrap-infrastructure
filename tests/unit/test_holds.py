"""Only the owner lifts a ``hold-prod`` issue (S8.7, issue 463)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _holds as hd  # noqa: E402
import _release_http as web  # noqa: E402
import _release_origin as ro  # noqa: E402

REPO = "VilnaCRM-Org/website"
OWNER = {"id": 9444106, "login": "Kravalg"}
OTHER = {"id": 1, "login": "Kravalg"}


def event(kind: str, actor: Any = OTHER, label: str = "hold-prod") -> dict[str, Any]:
    item: dict[str, Any] = {"event": kind, "actor": actor}
    return {**item, "label": {"name": label}} if "label" in kind else item


class GitHub:
    """Issues with the label, and the events of every issue."""

    def __init__(self, **events: list[dict[str, Any]]) -> None:
        self.events = {int(name[1:]): items for name, items in events.items()}
        self.labelled: Any = list(self.events)
        self.gone: dict[int, int] = {}

    def call(self, method: str, path: str) -> Any:
        assert method == "GET"
        name, _, query = path.removeprefix(f"repos/{REPO}/").partition("?")
        query, _, page = query.partition("per_page=100&page=")
        if name == "issues":
            assert query == "state=all&labels=hold-prod&"
            if not isinstance(self.labelled, list):
                return self.labelled
            items = [{"number": number} for number in self.labelled]
        else:
            number = int(name.removeprefix("issues/").removesuffix("/events"))
            if number in self.gone:
                raise web.HttpError(self.gone[number], name)
            items = self.events[number]
        start = (int(page) - 1) * 100
        return items[start : start + 100]

    def active(self, *known: int) -> list[int]:
        return hd.active_holds(self, REPO, known)  # type: ignore[arg-type]


SET = event("labeled")


@pytest.mark.parametrize(
    ("events", "active"),
    [
        ([SET], True),
        ([SET, event("closed", OWNER)], False),
        ([SET, event("unlabeled", OWNER)], False),
        # Somebody with the triage role, a renamed account, an App, a deleted account.
        ([SET, event("closed")], True),
        ([SET, event("unlabeled")], True),
        ([SET, event("closed", None)], True),
        ([SET, event("closed", OWNER), event("reopened")], True),
        ([SET, event("unlabeled", OWNER), SET], True),
        # The order of two events of the owner does not matter, but a reopening does.
        ([SET, event("closed", OWNER), event("closed")], False),
        ([SET, event("unlabeled", OWNER, "bug"), event("mentioned", OWNER)], True),
        # The label was renamed, so its events have another name.
        ([event("labeled", OTHER, "old")], True),
    ],
)
def test_only_the_owner_ends_a_hold(events: list[Any], active: bool) -> None:
    assert GitHub(_5=events).active() == ([5] if active else [])


def test_a_hold_that_lost_its_label_is_not_forgotten() -> None:
    github = GitHub(_5=[SET, event("unlabeled")], _6=[SET])
    github.labelled = [6]
    assert github.active() == [6]
    assert github.active(5) == [5, 6]


def test_every_page_is_read() -> None:
    noise = [event("mentioned")] * 100
    github = GitHub(_5=[SET, *noise, event("closed", OWNER)], _6=[SET, *noise])
    assert github.active() == [6]
    github = GitHub(**{f"_{n}": [SET] for n in range(1, 102)})
    assert len(github.active()) == 101


@pytest.mark.parametrize("answer", [None, {}, {"message": "x"}, "", 0])
def test_an_unclear_answer_is_refused(answer: Any) -> None:
    github = GitHub()
    github.labelled = answer
    with pytest.raises(hd.RefusedError, match="unclear whether a hold-prod"):
        github.active()


def test_a_deleted_issue_is_no_hold_but_an_error_is_no_answer() -> None:
    github = GitHub(_5=[SET])
    github.gone = {5: 410}
    assert github.active() == []
    for status in (301, 403, 404, 500):
        github.gone = {5: status}
        with pytest.raises(web.HttpError):
            github.active()


def test_the_owner_is_the_person_who_may_merge() -> None:
    assert all(ro.MERGERS[name] == {hd.OWNER: "Kravalg"} for name in ro.MERGERS)
