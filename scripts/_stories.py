"""The stories of issue 307 and the register of their state (S0.1, S0.8).

``epics.md`` says which stories exist. ``story-register.json`` says how far each one is
and what proves it. Nothing here opens a network connection.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "specs" / "issue-307-k8s-native-platform"
PLAN = "epics.md"
REGISTER = "story-register.json"
OWNER = "VilnaCRM-Org"
PLATFORM = "bootstrap-infrastructure"

DONE = "done"
REST = "merged_with_rest"
OPEN = "in_open_pull_request"
WAITING = "not_started"
DROPPED = "dropped"
STATES = (DONE, REST, OPEN, WAITING, DROPPED)
STATE_NAMES = {
    DONE: "done",
    REST: "merged, with a rest",
    OPEN: "in an open pull request",
    WAITING: "not started",
    DROPPED: "dropped",
}

STORY = re.compile(r"S\d+\.\d+[a-z]?")
_HEADING = re.compile(r"^### (S\d+\.\d+[a-z]?) (.+)$")
_PULL = re.compile(r"[a-z][a-z-]*#[1-9]\d*")


class StoryError(Exception):
    """The plan or the register cannot be used; the message says why."""


@dataclass(frozen=True)
class Planned:
    """One story of ``epics.md``."""

    id: str
    title: str
    repository: str
    phase: str
    milestone: str
    depends: tuple[str, ...]

    @property
    def epic(self) -> str:
        """Return the epic, for example ``E14`` for ``S14.2``."""
        return epic_of(self.id)

    @property
    def mweb(self) -> bool:
        """Say whether the story belongs to the website milestone, its exit included."""
        return self.milestone.startswith("M-WEB")

    @property
    def superseded(self) -> bool:
        """Say whether the plan itself has retired this story."""
        return "(superseded" in self.title


@dataclass(frozen=True)
class Entry:
    """One line of the register."""

    id: str
    issue: int
    issueOpen: bool  # noqa: N815 - the name of the field in the JSON file
    repository: str
    state: str
    evidence: str
    paths: list[str] = field(default_factory=list)
    pullRequests: list[str] = field(default_factory=list)  # noqa: N815
    missing: str = ""
    proposeDrop: str = ""  # noqa: N815

    @property
    def closed(self) -> bool:
        """Say whether nothing is left to do."""
        return self.state in (DONE, DROPPED)

    @property
    def link(self) -> str:
        """Return the address of the issue."""
        return issue_link(self.issue)


@dataclass(frozen=True)
class Register:
    """The register with the commits that it was checked against."""

    as_of: str
    commits: list[str]
    epic_issues: dict[str, int]
    entries: dict[str, Entry]


def epic_of(story: str) -> str:
    """Return the epic of a story id."""
    return "E" + story[1:].split(".")[0]


def issue_link(number: int) -> str:
    """Return the address of an issue of this repository."""
    return f"https://github.com/{OWNER}/{PLATFORM}/issues/{number}"


def _value(block: str, name: str) -> str:
    """Return one ``**Name:** value`` of a story, or an empty string."""
    match = re.search(rf"\*\*{name}:\*\* ([^·\n]*)", block)
    return match.group(1).strip().strip("`") if match else ""


def parse_plan(text: str) -> dict[str, Planned]:
    """Return the stories of the text of ``epics.md`` in their order."""
    plan: dict[str, Planned] = {}
    for block in re.split(r"(?m)^(?=#{1,3} )", text):
        head = _HEADING.match(block.partition("\n")[0])
        if not head:
            continue
        story = Planned(
            id=head.group(1),
            title=head.group(2),
            repository=_value(block, "Repository"),
            phase=_value(block, "Phase"),
            milestone=_value(block, "Milestone"),
            depends=tuple(STORY.findall(_value(block, "Depends on"))),
        )
        if story.id in plan:
            raise StoryError(f"{PLAN} has {story.id} twice")
        plan[story.id] = story
    if not plan:
        raise StoryError(f"{PLAN} has no story")
    return plan


def _well_typed(entry: Entry) -> bool:
    """Say whether every field has the type that its annotation promises."""
    texts = (entry.id, entry.repository, entry.state, entry.evidence)
    lists = (entry.paths, entry.pullRequests)
    checks = [
        *(isinstance(text, str) for text in (*texts, entry.missing, entry.proposeDrop)),
        *(isinstance(items, list) for items in lists),
        type(entry.issue) is int,
        type(entry.issueOpen) is bool,
    ]
    return all(checks) and all(isinstance(item, str) for one in lists for item in one)


def _entry(raw: Any) -> Entry:
    """Return one entry; refuse a field that is unknown, missing or of another type."""
    if not isinstance(raw, dict):
        raise StoryError("a story of the register is not an object")
    name = raw.get("id", "a story without an id")
    known = {item.name for item in fields(Entry)}
    if set(raw) != known:
        wrong = ", ".join(sorted(set(raw) ^ known))
        raise StoryError(f"{name}: unknown or missing fields: {wrong}")
    entry = Entry(**raw)
    if not _well_typed(entry):
        raise StoryError(f"{name}: a field has the wrong type")
    return entry


def parse_register(text: str) -> Register:
    """Return the register of the text of the JSON file."""
    try:
        raw = json.loads(text)
        entries = [_entry(item) for item in raw["stories"]]
        register = Register(
            raw["asOf"], raw["commits"], raw["epicIssues"], {e.id: e for e in entries}
        )
    except (ValueError, KeyError, TypeError) as error:
        raise StoryError(f"{REGISTER} cannot be read: {error!r}") from error
    if len(register.entries) != len(entries):
        raise StoryError(f"{REGISTER} has a story twice")
    return register


def load(directory: Path = SPEC) -> tuple[dict[str, Planned], Register]:
    """Read the plan and the register."""
    plan = parse_plan((directory / PLAN).read_text(encoding="utf-8"))
    text = (directory / REGISTER).read_text(encoding="utf-8")
    return plan, parse_register(text)


def _closed_problems(entry: Entry) -> list[str]:
    """Return what does not fit to a story that is finished."""
    problems = []
    if entry.missing:
        problems.append(f"is {entry.state} but names something missing")
    if entry.proposeDrop:
        problems.append("is finished, so it cannot be proposed for a drop")
    return problems


def _open_problems(entry: Entry) -> list[str]:
    """Return what does not fit to a story that is not finished."""
    problems = []
    if not entry.missing:
        problems.append("is not finished but does not say what is missing")
    if entry.state == OPEN and not entry.pullRequests:
        problems.append("names no pull request")
    return problems


def _state_problems(story: Planned, entry: Entry) -> list[str]:
    """Return what does not fit between the state and the other fields."""
    if entry.state not in STATES:
        return [f"unknown state {entry.state}"]
    problems = _closed_problems(entry) if entry.closed else _open_problems(entry)
    if story.superseded and entry.state != DROPPED:
        problems.append("the plan has superseded it, so the state must be dropped")
    if entry.state in (DONE, REST) and not (entry.paths or entry.pullRequests):
        problems.append("names neither a path nor a pull request")
    return problems


def _entry_problems(story: Planned, entry: Entry) -> list[str]:
    """Return every problem of one entry."""
    problems = _state_problems(story, entry)
    if entry.repository != story.repository:
        problems.append(f"the plan gives it to {story.repository}")
    if entry.issue < 1:
        problems.append("has no issue")
    if not entry.evidence.strip():
        problems.append("has no evidence")
    problems += [
        f"{pull} is not written like {PLATFORM}#1"
        for pull in entry.pullRequests
        if not _PULL.fullmatch(pull)
    ]
    return [f"{entry.id}: {problem}" for problem in problems]


def _story_problems(plan: dict[str, Planned], register: Register) -> list[str]:
    """Return the stories that only one side has, and every wrong entry."""
    entries = register.entries
    found = [f"{name}: missing in {REGISTER}" for name in plan.keys() - entries]
    found += [f"{name}: not in {PLAN}" for name in entries.keys() - plan]
    found.sort()
    for name, story in plan.items():
        if name in entries:
            found += _entry_problems(story, entries[name])
    if not found and list(plan) != list(entries):
        found.append(f"{REGISTER} is not in the order of {PLAN}")
    return found


def _issue_problems(plan: dict[str, Planned], register: Register) -> list[str]:
    """Return the epics without an issue and the issues that are there twice."""
    epics = {story.epic for story in plan.values()} - register.epic_issues.keys()
    count = Counter(entry.issue for entry in register.entries.values())
    twice = sorted(number for number, times in count.items() if times > 1)
    return [
        *(f"{epic}: no issue in epicIssues" for epic in sorted(epics)),
        *(f"#{number}: is the issue of two stories" for number in twice),
    ]


def problems_of(plan: dict[str, Planned], register: Register) -> list[str]:
    """Compare the register with the plan; return one line for each problem."""
    return _story_problems(plan, register) + _issue_problems(plan, register)


def table(head: Sequence[str], rows: Sequence[Sequence[object]]) -> list[str]:
    """Return a Markdown table."""
    lines = [
        "| " + " | ".join(head) + " |",
        "| " + " | ".join("---" for _ in head) + " |",
    ]
    for row in rows:
        cells = (str(cell).replace("|", "\\|") for cell in row)
        lines.append("| " + " | ".join(cells) + " |")
    return lines
