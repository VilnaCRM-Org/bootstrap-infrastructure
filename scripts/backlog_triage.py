"""Check the triage of the open issues and pull requests (S0.3, S0.5, S0.6).

``check`` reconciles the counts of ``backlog-triage.json``: every open item has exactly
one rule, or a question for the owner. With ``--live`` it also reads the open items from
GitHub and names what came or went. ``write`` writes ``clean-up-list.md``. Nothing here
changes GitHub.
"""

from __future__ import annotations

import argparse
import json
import subprocess  # nosec B404 - gh with fixed arguments, read only
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import _stories as st

TRIAGE = "backlog-triage.json"
PAGE = "clean-up-list.md"
CLOSING = ("CLOSE-OBSOLETE", "CLOSE-DUPLICATE", "CLOSE-PR")
PULL_ONLY = ("MERGE-FIRST", "CLOSE-PR")
RULES = ("KEEP", "REWRITE", "MOVE", *CLOSING, "MERGE-FIRST")
PER_PAGE = 100


def _item_problems(item: dict[str, Any]) -> list[str]:
    """Return what is wrong with the rule of one item."""
    rule, question = item["rule"], item["question"]
    problems = []
    if bool(rule) == bool(question):
        problems.append("needs one rule or one question, not both")
    if rule and rule not in RULES:
        problems.append(f"has the unknown rule {rule}")
    if rule in PULL_ONLY and not item["pull"]:
        problems.append(f"is an issue, so {rule} does not fit")
    if rule not in ("", "KEEP") and not item["note"]:
        problems.append("has no reason")
    if rule == "CLOSE-DUPLICATE" and "#" not in item["note"]:
        problems.append("does not name the issue that survives")
    return problems


def problems_of(triage: dict[str, Any], register: st.Register) -> list[str]:
    """Reconcile the counts and check every rule."""
    known = _known(register)
    found = []
    for name, data in triage["repositories"].items():
        numbers = [item["number"] for item in data["items"]]
        if len(numbers) != len(set(numbers)):
            found.append(f"{name}: an item is there twice")
        if data["open"] != len(numbers) + data["inRegister"]:
            found.append(
                f"{name}: {data['open']} open items, but the list has another sum"
            )
        if name == st.PLATFORM and known & set(numbers):
            found.append(f"{name}: an issue of a story is in the triage")
        for item in data["items"]:
            problems = _item_problems(item)
            found += [f"{name}#{item['number']} {problem}" for problem in problems]
    return found


def _known(register: st.Register) -> set[int]:
    """Return the issues that the story register already covers."""
    stories = {entry.issue for entry in register.entries.values()}
    return stories | set(register.epic_issues.values())


def read_open(repository: str, call: Callable[..., Any]) -> set[int]:
    """Read the numbers of the open issues and pull requests of a repository."""
    numbers: set[int] = set()
    page = 1
    while True:
        query = f"state=open&per_page={PER_PAGE}&page={page}"
        path = f"repos/{st.OWNER}/{repository}/issues?{query}"
        command = ["gh", "api", path, "--jq", "[.[].number]"]
        result = call(command, check=True, capture_output=True, text=True)  # nosec B603
        part = json.loads(result.stdout)
        numbers.update(part)
        if len(part) < PER_PAGE:
            return numbers
        page += 1


def _story_changes(register: st.Register, live: set[int]) -> list[str]:
    """Return the stories whose issue was closed or opened since the register."""
    return [
        f"{entry.id}: issueOpen in {st.REGISTER} is out of date"
        for entry in register.entries.values()
        if entry.issueOpen != (entry.issue in live)
    ]


def changes(
    triage: dict[str, Any], register: st.Register, call: Callable[..., Any]
) -> list[str]:
    """Compare the triage with GitHub; return one line for each difference."""
    found = []
    for name, data in triage["repositories"].items():
        listed = {item["number"] for item in data["items"]}
        live = read_open(name, call)
        if name == st.PLATFORM:
            found += _story_changes(register, live)
            live -= _known(register)
        for text, numbers in (("new", live - listed), ("closed", listed - live)):
            if numbers:
                names = ", ".join(f"#{number}" for number in sorted(numbers))
                found.append(f"{name}: {text} since the triage: {names}")
    return found


def _rows(triage: dict[str, Any], rules: Sequence[str]) -> list[list[object]]:
    """Return the table rows of every item with one of these rules."""
    rows: list[list[object]] = []
    for name, data in triage["repositories"].items():
        for item in data["items"]:
            if item["rule"] in rules:
                kind = "pull" if item["pull"] else "issues"
                link = f"https://github.com/{st.OWNER}/{name}/{kind}/{item['number']}"
                text = item["question"] or item["rule"]
                note = item["note"]
                rows.append(
                    [f"[{name}#{item['number']}]({link})", item["title"], text, note]
                )
    return sorted(rows, key=lambda row: not str(row[3]).startswith("First: "))


def _counts(triage: dict[str, Any]) -> list[list[object]]:
    """Return one row of numbers for each repository."""
    rows: list[list[object]] = []
    for name, data in triage["repositories"].items():
        count = Counter(item["rule"] for item in data["items"])
        before = triage["planned"].get(name, "not counted")
        rows.append(
            [name, before, data["open"], data["inRegister"]]
            + [count[rule] for rule in (*RULES, "")]
        )
    return rows


def page(triage: dict[str, Any]) -> str:
    """Return the page with the counts and what to merge, close, move and answer."""
    head = ["Repository", "In the plan", "Open now", "Stories and epics", *RULES]
    columns = ["Item", "Title", "What", "Reason"]
    lines = [
        "# Clean-up list: open issues and pull requests (S0.3, S0.5, S0.6)",
        "",
        f"Written by `scripts/backlog_triage.py write` from `{TRIAGE}`, state of",
        f"{triage['asOf']}. Change the data, not this page. The rules are those of",
        "[strategy 9.1](migration-strategy.md#91-rules). `check --live` names what",
        "changed on GitHub since then. Nothing on this page was done: a person",
        "approves it, one repository at a time, and the comment of each closing links",
        "the strategy and the epic.",
        "",
        "## Counts",
        "",
        "The old number is the one of strategy 9.2. The difference in the old",
        "repositories was closed since 2026-12-06. This repository grew,",
        "because every story and epic of the plan has an issue here. Five repositories",
        "of services were not readable for this triage: user-service, core-service,",
        "api-gateway-service, notification-service and rust-service-template.",
        "",
        *st.table([*head, "Question"], _counts(triage)),
    ]
    parts = (
        ("Merge first, one at a time", ("MERGE-FIRST",)),
        ("Close", CLOSING),
        ("Move", ("MOVE",)),
        ("Rewrite", ("REWRITE",)),
        ("Questions to the owner", ("",)),
    )
    for title, rules in parts:
        lines += ["", f"## {title}", "", *st.table(columns, _rows(triage, rules))]
    return "\n".join(lines) + "\n"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--directory", type=Path, default=st.SPEC)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="reconcile the counts and the rules")
    check.add_argument("--live", action="store_true", help="compare with GitHub")
    commands.add_parser("write", help=f"write {PAGE}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run one command; return 1 when the triage has a problem or is out of date."""
    options = _parser().parse_args(argv)
    try:
        _, register = st.load(options.directory)
        text = (options.directory / TRIAGE).read_text(encoding="utf-8")
        triage = json.loads(text)
        problems = problems_of(triage, register)
        if options.command == "check" and options.live:
            problems += changes(triage, register, subprocess.run)
    except (OSError, ValueError, KeyError, st.StoryError) as error:
        problems = [f"cannot check the triage: {error!r}"]
    except subprocess.CalledProcessError as error:
        problems = [f"GitHub did not answer: {error.stderr}"]
    if problems:
        print("\n".join(problems))
        return 1
    if options.command == "write":
        (options.directory / PAGE).write_text(page(triage), encoding="utf-8")
    total = sum(data["open"] for data in triage["repositories"].values())
    print(f"{total} open items, all of them have one rule or a question")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
