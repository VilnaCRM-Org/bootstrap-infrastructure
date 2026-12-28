"""Say whether a phase of issue 307 may start or end, and name what is missing.

``phase P1`` judges the exit of a phase, with ``--entry`` its start. ``story S5.1`` says
whether that story may start. ``parity`` counts the rows of the parity matrix. ``write``
writes the checklists and the exit records. The facts come from ``phase-gates.json`` and
the story register. A blocked gate gives exit code 1.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import _stories as st
import contabo_cost_ledger as cost

GATES = "phase-gates.json"
MATRIX = "parity-matrix.md"
CHECKLISTS = "phase-checklists.md"
RECORDS = "exit-records.md"
PHASES = ("P0", "P1", "P2", "P3", "P4", "P5")
PRINCIPLES = ("E36", "E37")
# Sections of the matrix whose rows need a story of these epics (S0.13).
NEW_ROWS = {"13": ("E37", "E39"), "14": ("E37", "E39")}
ROW_STATES = ("closed", "waiting", "dropped", "exception", "without a story")
# The stories that write the exit records and the sign-off cannot wait for themselves.
SIGNING = ("S0.12", "S0.13", "S36.44")
# The tracker is pasted into an issue, where a relative link leads nowhere.
FOLDER = f"https://github.com/{st.OWNER}/{st.PLATFORM}/blob/main/specs/{st.SPEC.name}"
LINK = re.compile(r"https://\S+")
SIGNATURE = re.compile(r"\S.*, (\d{4}-\d\d-\d\d), https://\S+")
PHASE_FIELDS = set("id name exitStory epics ledger entry exit signature".split())


@dataclass(frozen=True)
class Row:
    """One capability of the parity matrix."""

    id: str
    section: str
    capability: str
    verdict: str
    stories: tuple[str, ...]


@dataclass(frozen=True)
class Gate:
    """Everything that a gate looks at."""

    plan: dict[str, st.Planned]
    register: st.Register
    data: dict[str, Any]
    rows: list[Row]

    @property
    def phases(self) -> dict[str, dict[str, Any]]:
        """Return the phases by their names, in order."""
        return {phase["id"]: phase for phase in self.data["phases"]}

    def before(self, phase: str) -> str | None:
        """Return the phase before this one."""
        names = list(self.phases)
        place = names.index(phase)
        return names[place - 1] if place else None


def parse_matrix(text: str) -> list[Row]:
    """Return the capability rows of the text of ``parity-matrix.md``."""
    rows, section = [], ""
    for line in text.splitlines():
        if line.startswith("#"):
            match = re.match(r"### (\d+)\.", line)
            section = match.group(1) if match else ""
        elif section and line.startswith("| PM-"):
            cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", line)[1:-1]]
            stories = tuple(st.STORY.findall(cells[4]))
            rows.append(Row(cells[0], section, cells[1], cells[3], stories))
    return rows


def _references(data: Mapping[str, Any]) -> set[str]:
    """Return every story that the gate data names."""
    names = {phase["exitStory"] for phase in data["phases"]} | set(data["p0Items"])
    for phase in data["phases"]:
        for item in (*phase["entry"], *phase["exit"]):
            names.update(item["stories"], [item["doneBy"]] if "doneBy" in item else [])
    return names


def _items(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return every item of every checklist."""
    phases = data["phases"]
    return [item for phase in phases for item in (*phase["entry"], *phase["exit"])]


def _links(data: Mapping[str, Any]) -> dict[str, Any]:
    """Return every field that holds a link once it is filled."""
    links = {item["id"]: item["record"] for item in _items(data)}
    links |= {f"ledger {name}": link for name, link in data["ledgerRecords"].items()}
    links |= {f"dropped {name}": link for name, link in data["dropRecords"].items()}
    links |= data["parityExceptions"] | data["adoption"]
    return links | {"parityCheck": data["parityCheck"]}


def _signatures(data: Mapping[str, Any]) -> dict[str, Any]:
    """Return every signature."""
    signed = {phase["id"]: phase["signature"] for phase in data["phases"]}
    return signed | {"parity": data["paritySignature"]}


def _wrong(fields: Mapping[str, Any], pattern: re.Pattern[str]) -> list[str]:
    """Return the names of the fields that are neither empty nor like the pattern."""
    filled = {
        name: str(text) for name, text in fields.items() if text not in ("", None)
    }
    return [name for name, text in filled.items() if not pattern.fullmatch(text)]


def _dates(data: Mapping[str, Any]) -> list[datetime]:
    """Return the start of the day of every signature and the end of every window.

    A text that is no date raises ``ValueError``.
    """
    signed = (SIGNATURE.fullmatch(str(text)) for text in _signatures(data).values())
    days = [datetime.fromisoformat(match.group(1)) for match in signed if match]
    windows = [item["window"] for item in _items(data) if "window" in item]
    for window in windows:
        window_problem(window)
    ends = [window["to"] for window in windows if window["to"]]
    return days + [datetime.fromisoformat(end) for end in ends]


def _now() -> datetime:
    """Return the time in UTC, in a place where a test can change it."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _wrong_phases(data: Mapping[str, Any]) -> list[str]:
    """Return the phases with wrong fields and the items that nothing can prove."""
    records = _links(data)
    phases = [p["id"] for p in data["phases"] if set(p) != PHASE_FIELDS]
    alone = [item["id"] for item in _items(data) if not item["stories"]]
    silent = [name for name in alone if records[name] is None]
    return [
        *(f"{name} has unknown or missing fields" for name in phases),
        *(f"{name} has no story, so it needs a record" for name in silent),
    ]


def _wrong_records(data: Mapping[str, Any]) -> list[str]:
    """Return every record that is no link and every signature without date and link."""
    signed = _wrong(_signatures(data), SIGNATURE)
    late = sorted(day for day in _dates(data) if day > _now())
    links = _wrong(_links(data), LINK)
    return [
        *(f"the record of {name} is not a link" for name in links),
        *(f"the signature of {name} is not 'name, date, link'" for name in signed),
        *(f"{day} is in the future" for day in late),
    ]


def load(directory: Path = st.SPEC) -> Gate:
    """Read the plan, the register, the gate data and the matrix."""
    plan, register = st.load(directory)
    problems = st.problems_of(plan, register)
    try:
        data = json.loads((directory / GATES).read_text(encoding="utf-8"))
        rows = parse_matrix((directory / MATRIX).read_text(encoding="utf-8"))
        unknown = (_references(data) | data["dropRecords"].keys()) - plan.keys()
        lines = data["parityExceptions"].keys() - {row.id for row in rows}
        wrong = _wrong_phases(data) + _wrong_records(data)
    except (LookupError, ValueError, TypeError) as error:
        raise st.StoryError(f"{GATES} cannot be read: {error!r}") from error
    problems += [f"{GATES} names {name}, not in {st.PLAN}" for name in sorted(unknown)]
    problems += [f"{GATES} names {name}, not in {MATRIX}" for name in sorted(lines)]
    problems += [f"{GATES}: {problem}" for problem in wrong]
    if problems:
        raise st.StoryError("\n".join(problems))
    return Gate(plan, register, data, rows)


def _lost(gate: Gate, name: str) -> bool:
    """Say whether a story was dropped after the plan, not by the plan itself."""
    entry, story = gate.register.entries.get(name), gate.plan.get(name)
    if entry is None or story is None:
        return False
    return entry.state == st.DROPPED and not story.superseded


def _open_story(gate: Gate, name: str) -> str:
    """Return why a story is not finished, or an empty string.

    A story that was dropped needs the decision about it in ``dropRecords``.
    """
    entry = gate.register.entries[name]
    if _lost(gate, name) and not gate.data["dropRecords"].get(name):
        return f"{name} was dropped, but no decision is linked in dropRecords"
    if entry.closed:
        return ""
    return f"{name} is {st.STATE_NAMES[entry.state]}: {entry.missing}"


def window_problem(window: Mapping[str, Any]) -> str:
    """Return why a time without a breach is not proven, or an empty string."""
    if not (window["from"] and window["to"]):
        return "the window has no start or no end"
    start, end = (datetime.fromisoformat(window[key]) for key in ("from", "to"))
    times = [datetime.fromisoformat(text.split()[0]) for text in window["breaches"]]
    if any(start <= time <= end for time in times):
        return "the window has a breach, so it starts again after it"
    if end - start < timedelta(hours=window["hours"]):
        return f"the window is shorter than {window['hours']} hours"
    return ""


def _record_problems(gate: Gate, item: Mapping[str, Any]) -> list[str]:
    """Return why the record of an item is not enough.

    A dropped story proves nothing, so an item that rests on one needs its own record.
    """
    if item["record"] is not None:
        return [] if item["record"] else ["no record"]
    dropped = [name for name in item["stories"] if _lost(gate, name)]
    return [f"{name} was dropped, so a record is needed" for name in dropped]


def item_problems(gate: Gate, item: Mapping[str, Any]) -> list[str]:
    """Return what an item of a checklist still needs."""
    found = [reason for name in item["stories"] if (reason := _open_story(gate, name))]
    found += _record_problems(gate, item)
    if "window" in item and (reason := window_problem(item["window"])):
        found.append(reason)
    return [f"{item['id']} {item['text']} {reason}" for reason in found]


def phase_stories(gate: Gate, phase: str) -> list[str]:
    """Return the stories that the exit of a phase needs besides its items.

    These are the ones that its exit story depends on, and the parity (E36) and
    principle (E37) stories of the phase.
    """
    exits = {data["exitStory"] for data in gate.phases.values()}
    needs = gate.plan[gate.phases[phase]["exitStory"]].depends
    own = [
        s.id for s in gate.plan.values() if s.epic in PRINCIPLES and s.phase == phase
    ]
    return [name for name in dict.fromkeys((*needs, *own)) if name not in exits]


def ledger_problems(gate: Gate, phase: str) -> list[str]:
    """Return what the cost checkpoint of a phase still needs."""
    if not gate.phases[phase]["ledger"]:
        return []
    ledger = json.loads(
        (cost.CLUSTERS / "cost-ledger.json").read_text(encoding="utf-8")
    )
    found = [
        f"cost ledger: {name} is over {ledger['capUsd']} USD a month"
        for name, prices in ledger["scenarios"].items()
        if cost.total_eur(ledger, prices) * prices["usdPerEur"] > ledger["capUsd"]
    ]
    if not gate.data["ledgerRecords"][phase]:
        found.append("cost ledger: no record of the check with measured memory figures")
    return found


def row_state(gate: Gate, row: Row) -> str:
    """Return one of ``ROW_STATES`` for a row of the matrix."""
    signed = "exception" in row.verdict or "P-D7" in row.verdict
    if row.id in gate.data["parityExceptions"]:
        return "exception"
    # The exception of a weaker row covers only what its fix leaves open.
    if _lost_stories(gate, row) and (row.verdict.startswith("weaker") or not signed):
        return "dropped"
    return "exception" if signed else _story_state(gate, row)


def _story_state(gate: Gate, row: Row) -> str:
    """Return the state of a row that has no exception."""
    if not row.stories:
        return "without a story"
    if open_stories(gate, row):
        return "waiting"
    entries = gate.register.entries
    states = {entries[name].state for name in row.stories if name in entries}
    return "closed" if st.DONE in states else "dropped"


def _lost_stories(gate: Gate, row: Row) -> list[str]:
    """Return the stories of a row that were dropped after the plan."""
    return [name for name in row.stories if _lost(gate, name)]


def open_stories(gate: Gate, row: Row) -> list[str]:
    """Return the unfinished stories of a row, without those that only sign it."""
    names = [
        name
        for name in row.stories
        if name not in SIGNING or f"fixed by {name}" in row.verdict
    ]
    entries = gate.register.entries
    return [name for name in names if name not in entries or not entries[name].closed]


def parity(gate: Gate) -> dict[str, list[Row]]:
    """Return the rows of the matrix by their state."""
    found: dict[str, list[Row]] = {state: [] for state in ROW_STATES}
    for row in gate.rows:
        found[row_state(gate, row)].append(row)
    return found


def _new_row_problems(gate: Gate) -> list[str]:
    """Return the rows of sections 13 and 14 without a merged story of their epics."""
    entries, found = gate.register.entries, []
    for row in gate.rows:
        epics = NEW_ROWS.get(row.section, ())
        own = [name for name in row.stories if st.epic_of(name) in epics]
        merged = any(name in entries and entries[name].state == st.DONE for name in own)
        if epics and not merged and row.id not in gate.data["parityExceptions"]:
            found.append(
                f"parity: {row.id} has no merged story of {' or '.join(epics)}"
            )
    return found


def parity_problems(gate: Gate) -> list[str]:
    """Return what the sign-off of the matrix still needs."""
    rows = parity(gate)
    found = [
        f"parity: {row.id} waits for {', '.join(names)}"
        for row in gate.rows
        if (names := open_stories(gate, row))
    ]
    found += [
        f"parity: {row.id} rests on dropped stories: parityExceptions needs a line"
        for row in rows["dropped"]
    ]
    alone = rows["without a story"]
    found += [
        f"parity: {row.id} is {row.verdict} and has no story"
        for row in alone
        if not row.verdict.startswith(("parity", "better"))
    ]
    if alone and not gate.data["parityCheck"]:
        found.append(
            f"parity: no record of the check of {len(alone)} rows without a story"
        )
    if not gate.data["paritySignature"]:
        count = len(rows["exception"])
        found.append(f"parity: the owner has not signed the {count} exceptions")
    return found + _new_row_problems(gate)


def _special_problems(gate: Gate, phase: str) -> list[str]:
    """Return what only the exits of P2 (S37.22) and P5 (S0.13) ask for."""
    if phase == "P2":
        waiting = [name for name, link in gate.data["adoption"].items() if not link]
        return [f"{name} has not recorded the owner principles" for name in waiting]
    return parity_problems(gate) if phase == "P5" else []


def exit_problems(gate: Gate, phase: str) -> list[str]:
    """Return everything that keeps a phase open."""
    data = gate.phases[phase]
    found = entry_problems(gate, phase)
    for item in data["exit"]:
        found += item_problems(gate, item)
    stories = (_open_story(gate, name) for name in phase_stories(gate, phase))
    found += [reason for reason in stories if reason]
    found += ledger_problems(gate, phase)
    found += _special_problems(gate, phase)
    if not data["signature"]:
        found.append(f"the owner has not signed the exit of {phase}")
    return found


def entry_problems(gate: Gate, phase: str) -> list[str]:
    """Return what keeps a phase from starting."""
    found = []
    before = gate.before(phase)
    if before and (problems := exit_problems(gate, before)):
        items = gate.phases[before]["exit"]
        names = [item["id"] for item in items if item_problems(gate, item)]
        found.append(
            f"the exit of {before} has not passed: {', '.join(names) or 'signature'}; "
            f"all {len(problems)} points: phase_gate.py phase {before}"
        )
    if phase == "P1":
        found += _p0_items(gate)
    for item in gate.phases[phase]["entry"]:
        found += item_problems(gate, item)
    return found


def _p0_items(gate: Gate) -> list[str]:
    """Return the open P0 items that M-WEB does not need (S0.7)."""
    reasons = (_open_story(gate, name) for name in gate.data["p0Items"])
    return [f"P0 item {reason}" for reason in reasons if reason]


def story_problems(gate: Gate, name: str) -> list[str]:
    """Return what blocks one story.

    The website milestone is never blocked by an item outside of it, and the roadmap
    has no phase. A story that does an item of an earlier gate (``doneBy``) is free too,
    or both would wait for each other. Any other story waits for the start of its phase.
    """
    story = gate.plan[name]
    helps = {item.get("doneBy") for item in _items(gate.data)}
    if story.mweb or name in helps or story.phase not in gate.phases:
        return []
    return entry_problems(gate, story.phase)


def _link(gate: Gate, name: str) -> str:
    """Return a story as a link to its issue."""
    return f"[{name}]({gate.register.entries[name].link})"


def _epic(gate: Gate, name: str) -> str:
    return f"[{name}]({st.issue_link(gate.register.epic_issues[name])})"


def _checkpoints(gate: Gate, phase: str) -> list[str]:
    """Return the lines of the checks that every exit of this phase runs."""
    lines = []
    if gate.phases[phase]["ledger"]:
        lines.append(
            "- [ ] Cost ledger at or under the cap, with measured memory figures"
        )
    if phase == "P2":
        names = ", ".join(gate.data["adoption"])
        lines.append(f"- [ ] Owner principles recorded by: {names} (S37.22)")
    if phase == "P5":
        lines.append("- [ ] Every row of `parity-matrix.md` closed, exceptions signed")
    return [*lines, "- [ ] Signed by the owner"]


def _boxes(gate: Gate, items: Sequence[Mapping[str, Any]]) -> list[str]:
    lines = []
    for item in items:
        stories = ", ".join(_link(gate, name) for name in item["stories"])
        lines.append(f"- [ ] {item['text']}" + (f" ({stories})" if stories else ""))
    return lines


def _state_link(gate: Gate, name: str) -> str:
    """Return the link of a story, and say so when the owner dropped it."""
    return _link(gate, name) + (" (dropped)" if _lost(gate, name) else "")


def _by_epic(gate: Gate, names: Sequence[str]) -> list[str]:
    """Return one line for the parity, the principle and the other stories."""
    lines = []
    for title, epics in (("Parity (E36)", ("E36",)), ("Principles (E37)", ("E37",))):
        part = [_state_link(gate, name) for name in names if st.epic_of(name) in epics]
        lines.append(f"- [ ] {title}: {', '.join(part) or 'none in this phase'}")
    rest = [
        _state_link(gate, name) for name in names if st.epic_of(name) not in PRINCIPLES
    ]
    return [*lines, f"- [ ] Other stories: {', '.join(rest) or 'none'}"]


def _phase_checklist(gate: Gate, name: str) -> list[str]:
    """Return the checklist of one phase."""
    phase = gate.phases[name]
    before = gate.before(name)
    p0_items = ", ".join(_link(gate, item) for item in gate.data["p0Items"])
    start = [f"- [ ] The exit of {before} has passed"] if before else []
    start += [f"- [ ] P0 items outside M-WEB: {p0_items}"] if name == "P1" else []
    return [
        "",
        f"## {name} {phase['name']}",
        "",
        f"Epics: {', '.join(_epic(gate, epic) for epic in phase['epics'])}",
        "",
        "Start:",
        "",
        *start,
        *_boxes(gate, phase["entry"]),
        "",
        "End:",
        "",
        *_boxes(gate, phase["exit"]),
        *_by_epic(gate, phase_stories(gate, name)),
        *_checkpoints(gate, name),
    ]


def checklists(gate: Gate) -> str:
    """Return the text of the tracker: the plan with every checklist."""
    lines = [
        "# Phase plan and checklists (tracker, E0)",
        "",
        f"Written by `scripts/phase_gate.py write` from `{GATES}`.",
        "Change the data, not this page. It is the text for issue "
        f"{_epic(gate, 'E0')}; a person puts it there.",
        "The boxes stay empty here: `scripts/phase_gate.py phase P1` says what is",
        "open.",
        "",
        f"- The plan: [strategy]({FOLDER}/migration-strategy.md),",
        f"  [stories]({FOLDER}/{st.PLAN}),",
        f"  [parity matrix]({FOLDER}/{MATRIX}) with epic "
        f"{_epic(gate, 'E36')}, and the state of each story in",
        f"  [{st.REGISTER}]({FOLDER}/{st.REGISTER}).",
        f"- The Rust provider slice of {_link(gate, 'S28.3')} belongs to",
        "  `rust-service-template`, through the seam of S12.9, so that every Rust",
        "  service inherits it (decision C-1).",
        "- The logic of the QA agents belongs to the team-lead plugin and is out of",
        "  scope here. This repository provides only the hooks.",
        "- Expected of every frontend: static pages, one routing source, assets",
        "  compressed before the release, caching, HTTP/3, a budget for the critical",
        "  path, performance targets that only rise, and Web Vitals of real users.",
        "- The website milestone (M-WEB) is never blocked by an item outside of it.",
    ]
    for name in gate.phases:
        lines += _phase_checklist(gate, name)
    everywhere = {epic for phase in gate.phases.values() for epic in phase["epics"]}
    others = [epic for epic in gate.register.epic_issues if epic not in everywhere]
    lines += ["", "## Outside the phases", ""]
    lines += [f"- {_epic(gate, epic)}" for epic in others]
    return "\n".join(lines) + "\n"


def _record_row(gate: Gate, item: Mapping[str, Any]) -> list[str]:
    """Return one line of an exit record."""
    stories = "<br>".join(
        f"{_link(gate, name)} {st.STATE_NAMES[gate.register.entries[name].state]}"
        for name in item["stories"]
    )
    result = "open" if item_problems(gate, item) else "**met**"
    record = item["record"] if item["record"] is not None else "the stories"
    fact = item["fact"] or "Nothing to add."
    if "window" in item:
        window = item["window"]
        span = f"{window['from'] or 'open'} to {window['to'] or 'open'}"
        fact += f" Window of {window['hours']} hours: {span}."
    return [item["id"], item["text"], stories, fact, record or "missing", result]


def _parity_section(gate: Gate) -> list[str]:
    """Return the parity part of the last record (S0.13)."""
    rows = parity(gate)
    counts = [(state, len(rows[state])) for state in ROW_STATES]
    exceptions = [
        (row.id, row.capability, row.verdict, ", ".join(open_stories(gate, row)))
        for row in rows["exception"]
    ]
    return [
        "",
        "### Parity",
        "",
        f"{len(gate.rows)} rows. `closed`: every story of the row is finished.",
        "",
        *st.table(["Rows that are", "Number"], counts),
        "",
        "The rows without a story are `parity` or `better` in the matrix. One",
        "record of a check at the end covers them (`parityCheck`).",
        "",
        "The exceptions are losses, not parity. The owner signs them all at once,",
        "after the stories of the last column:",
        "",
        *st.table(["Row", "Capability", "Verdict", "Still open"], exceptions),
        "",
        f"Signature: {gate.data['paritySignature'] or 'to be recorded by the owner'}",
    ]


def _phase_record(gate: Gate, name: str) -> list[str]:
    """Return the exit record of one phase."""
    phase = gate.phases[name]
    found = exit_problems(gate, name)
    head = ["Item", "Criterion", "Stories", "Fact", "Record", "Result"]
    items = [_record_row(gate, item) for item in (*phase["entry"], *phase["exit"])]
    rest = [n for n in phase_stories(gate, name) if _open_story(gate, n)]
    links = ", ".join(_link(gate, n) for n in rest) or "none"
    ledger = [f"- {problem}" for problem in ledger_problems(gate, name)]
    return [
        "",
        f"## {name} {phase['name']} ({phase['exitStory']})",
        "",
        f"State: {f'open, {len(found)} points' if found else '**passed**'}.",
        "",
        f"Signature: {phase['signature'] or 'to be recorded by the owner'}",
        "",
        *st.table(head, items),
        "",
        f"Other stories that must finish first ({len(rest)}): {links}",
        *(["", *ledger] if ledger else []),
    ]


def records(gate: Gate) -> str:
    """Return the page with the exit record of every phase."""
    lines = [
        "# Exit records of the phases (S0.7, S0.9 to S0.13)",
        "",
        f"Written by `scripts/phase_gate.py write` from `{GATES}` and the",
        f"story register, state of {gate.data['asOf']}. Change the data, not",
        "this page.",
        "",
        gate.data["note"],
        "",
        "To close an item, write the link to its evidence into `record`. To sign a",
        "phase, write the name, the date and the link of the comment into `signature`.",
        "The gate ignores a signature while something else is open.",
    ]
    for name in gate.phases:
        lines += _phase_record(gate, name)
    lines += _parity_section(gate)
    return "\n".join(lines) + "\n"


def _report(name: str, problems: Sequence[str]) -> int:
    """Print the verdict of a gate."""
    if not problems:
        print(f"{name}: free")
        return 0
    print(f"{name}: blocked, {len(problems)} points")
    print("\n".join(f"- {problem}" for problem in problems))
    return 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--directory", type=Path, default=st.SPEC)
    commands = parser.add_subparsers(dest="command", required=True)
    phase = commands.add_parser("phase", help="judge the exit or the start of a phase")
    phase.add_argument("name", choices=PHASES)
    phase.add_argument("--entry", action="store_true", help="judge the start")
    story = commands.add_parser("story", help="say whether a story may start")
    story.add_argument("name")
    commands.add_parser("parity", help="judge the parity matrix")
    commands.add_parser("write", help=f"write {CHECKLISTS} and {RECORDS}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run one command; return 1 when the gate is blocked."""
    options = _parser().parse_args(argv)
    try:
        gate = load(options.directory)
    except (OSError, st.StoryError) as error:
        print(error, file=sys.stderr)
        return 2
    if options.command == "parity":
        return _report("parity", parity_problems(gate))
    if options.command == "write":
        for name, text in ((CHECKLISTS, checklists(gate)), (RECORDS, records(gate))):
            (options.directory / name).write_text(text, encoding="utf-8")
        return 0
    if options.command == "story":
        if options.name not in gate.plan:
            print(f"{options.name} is not in {st.PLAN}", file=sys.stderr)
            return 2
        return _report(options.name, story_problems(gate, options.name))
    if options.entry:
        return _report(f"start of {options.name}", entry_problems(gate, options.name))
    return _report(f"exit of {options.name}", exit_problems(gate, options.name))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
