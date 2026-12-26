"""Check the story register of issue 307 and print what it says.

``check`` compares ``story-register.json`` with ``epics.md``; with ``--paths`` it also
looks for every path that is named as evidence. ``percentages`` prints how far each epic
is. ``write`` writes the two lists for the owner. ``close`` prints the commands that
close the issues of finished stories. It runs them only with ``--run``.
"""

from __future__ import annotations

import argparse
import re
import shlex
import subprocess  # nosec B404 - gh with fixed arguments, only with --run
import sys
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Sequence
from pathlib import Path

import _stories as st

LISTS = "owner-lists.md"
# ``website#1`` becomes a link on GitHub only with the owner in front of it.
_REFERENCE = re.compile(r"(?<![\w/-])([a-z][a-z-]*#\d+)")


def missing_paths(register: st.Register, root: Path, clones: Path | None) -> list[str]:
    """Return the evidence paths that do not exist.

    The paths of other repositories need ``clones``, a folder with one clone for each.
    """
    found = []
    for entry in register.entries.values():
        base = root if entry.repository == st.PLATFORM else None
        if base is None and clones is not None:
            base = clones / entry.repository
        if base is not None:
            gone = (path for path in entry.paths if not (base / path).exists())
            found += [f"{entry.id}: no {path} in {entry.repository}" for path in gone]
    return found


def _percent(part: int, whole: int) -> str:
    """Return a whole percentage that is 100 only when everything is done."""
    return f"{part * 100 // whole} %" if whole else "-"


def _row(name: str, entries: Iterable[st.Entry]) -> list[object]:
    """Count the states of some stories. Dropped stories are no work and count apart."""
    count = Counter(entry.state for entry in entries)
    active = sum(count.values()) - count[st.DROPPED]
    on_main = count[st.DONE] + count[st.REST]
    states: list[object] = [count[state] for state in st.STATES]
    shares = [_percent(count[st.DONE], active), _percent(on_main, active)]
    return [name, active, *states, *shares]


def percentages(plan: dict[str, st.Planned], register: st.Register) -> list[str]:
    """Return the table with one row for each epic, M-WEB and everything."""
    entries = register.entries
    epics = list(dict.fromkeys(story.epic for story in plan.values()))
    rows = [
        _row(epic, (e for e in entries.values() if st.epic_of(e.id) == epic))
        for epic in epics
    ]
    first = [entries[s.id] for s in plan.values() if s.mweb]
    rows += [_row("M-WEB", first), _row("All", entries.values())]
    names = [st.STATE_NAMES[state].capitalize() for state in st.STATES]
    return st.table(
        ["Epic", "Stories", *names, "Done", "At least partly on main"], rows
    )


def to_close(register: st.Register) -> list[st.Entry]:
    """Return the finished stories whose issue is still open."""
    entries = register.entries.values()
    return [entry for entry in entries if entry.closed and entry.issueOpen]


def to_drop(register: st.Register) -> list[st.Entry]:
    """Return the stories that are proposed for a drop."""
    return [entry for entry in register.entries.values() if entry.proposeDrop]


def _issue(entry: st.Entry) -> str:
    return f"[#{entry.issue}]({entry.link})"


def _drop_rows(
    plan: dict[str, st.Planned], entries: Sequence[st.Entry]
) -> list[tuple[str, ...]]:
    """Return the table rows of the stories that are proposed for a drop."""
    return [(e.id, _issue(e), plan[e.id].title, e.proposeDrop) for e in entries]


def owner_lists(plan: dict[str, st.Planned], register: st.Register) -> str:
    """Return the page with the percentages and the two lists for the owner."""
    close = [
        (e.id, _issue(e), plan[e.id].title, e.evidence) for e in to_close(register)
    ]
    drops = to_drop(register)
    whole = [e for e in drops if e.state != st.REST]
    rest = [e for e in drops if e.state == st.REST]
    entries = register.entries.values()
    early = [e for e in entries if not (e.closed or e.issueOpen)]
    lines = [
        "# Lists for the owner: progress, issues to close, stories to drop",
        "",
        f"Written by `scripts/story_register.py write` from `{st.REGISTER}`, state of",
        f"{register.as_of}. Change the register, not this page.",
        "",
        "## Progress",
        "",
        "A share counts stories, not days of work. Dropped stories are left out of it.",
        "",
        *percentages(plan, register),
        "",
        f"## Issues that can be closed ({len(close)})",
        "",
        "Every criterion is met on `main`, or a recorded decision moved or changed it.",
        "`uv run python scripts/story_register.py close` prints the commands and",
        "closes nothing. With `--run` and the names of the stories, or `all`, it",
        "closes them.",
        "",
        *st.table(["Story", "Issue", "Title", "Evidence"], close),
        "",
        "## Stories proposed for a drop",
        "",
        "Nothing is dropped until the owner says so. After a yes, write the",
        "decision and its date into `evidence`, empty `missing` and `proposeDrop`, and",
        "write the pages again. `close` then lists the issue.",
        "",
        f"### The whole story ({len(whole)})",
        "",
        "Set the state to `dropped` and link the decision in `dropRecords` of",
        "`phase-gates.json`. A row of the parity matrix that then rests on a dropped",
        "story needs the same link in `parityExceptions`.",
        "",
        *st.table(["Story", "Issue", "Title", "Reason"], _drop_rows(plan, whole)),
        "",
        f"### Only the rest of it ({len(rest)})",
        "",
        "The main part is merged. Set the state to `done`.",
        "",
        *st.table(["Story", "Issue", "Title", "Reason"], _drop_rows(plan, rest)),
        "",
        f"## Closed on GitHub, but not finished ({len(early)})",
        "",
        "Open these issues again, or decide about the rest.",
        "",
        *st.table(
            ["Story", "Issue", "Title", "Missing"],
            [(e.id, _issue(e), plan[e.id].title, e.missing) for e in early],
        ),
    ]
    return "\n".join(lines) + "\n"


def close_command(entry: st.Entry) -> list[str]:
    """Return the command that closes the issue of a finished story."""
    reason = "completed" if entry.state == st.DONE else "not planned"
    evidence = _REFERENCE.sub(rf"{st.OWNER}/\1", entry.evidence)
    comment = f"{entry.id} is {st.STATE_NAMES[entry.state]}. {evidence}"
    repository = f"{st.OWNER}/{st.PLATFORM}"
    return [
        *("gh", "issue", "close", str(entry.issue), "--repo", repository),
        *("--reason", reason, "--comment", comment),
    ]


def _refusal(names: Sequence[str], ready: Collection[str], run: bool) -> str:
    """Return why ``close`` cannot do what it was asked, or an empty string."""
    if run and not names:
        return "--run needs the names of the stories, or the word all"
    unknown = [name for name in names if name not in ready and list(names) != ["all"]]
    if unknown:
        return "not finished, or already closed: " + ", ".join(unknown)
    return ""


def close(
    register: st.Register, names: Sequence[str], run: bool, call: Callable[..., object]
) -> int:
    """Print the commands for ``names``, or for all; run them only with ``run``."""
    ready = {entry.id: entry for entry in to_close(register)}
    refusal = _refusal(names, ready, run)
    if refusal:
        print(refusal, file=sys.stderr)
        return 1
    wanted = [ready[name] for name in names if name in ready] or list(ready.values())
    for entry in wanted:
        command = close_command(entry)
        print(shlex.join(command), flush=True)
        if run:
            try:
                call(command, check=True)  # nosec B603 - no shell, fixed arguments
            except (OSError, subprocess.CalledProcessError) as error:
                print(f"stopped at {entry.id}, the ones before it are closed: {error}")
                return 1
    if not run:
        print(f"# dry run: {len(wanted)} issues, nothing was closed")
    return 0


def _report(problems: Sequence[str], good: str) -> int:
    print("\n".join(problems) if problems else good)
    return 1 if problems else 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--directory", type=Path, default=st.SPEC)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="compare the register with the plan")
    check.add_argument("--paths", action="store_true", help="also look for each path")
    check.add_argument("--clones", type=Path, help="folder with the other repositories")
    commands.add_parser("percentages", help="print how far each epic is")
    commands.add_parser("write", help=f"write {LISTS}")
    closing = commands.add_parser("close", help="print the commands that close issues")
    closing.add_argument("stories", nargs="*", help="story names, or all")
    closing.add_argument("--run", action="store_true", help="really close the issues")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run one command; return 1 when the register has a problem."""
    options = _parser().parse_args(argv)
    try:
        plan, register = st.load(options.directory)
    except (OSError, st.StoryError) as error:
        return _report([str(error)], "")
    problems = st.problems_of(plan, register)
    if options.command == "check" and options.paths:
        problems += missing_paths(register, st.ROOT, options.clones)
    if problems or options.command == "check":
        good = f"{len(register.entries)} stories, all of them match {st.PLAN}"
        return _report(problems, good)
    if options.command == "percentages":
        return _report([], "\n".join(percentages(plan, register)))
    if options.command == "write":
        page = options.directory / LISTS
        page.write_text(owner_lists(plan, register), encoding="utf-8")
        return _report([], f"wrote {page}")
    return close(register, options.stories, options.run, subprocess.run)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
