"""Check the runbooks and their inventory (issue 605, S22.4).

docs/runbooks/README.md lists every runbook with its owner and the dates of its last
live and lab drill. This fails on a required runbook that is not listed, no owner, a
wrong date, a dead link, and a script, a Make target or a workflow that a runbook
names and that does not exist. It reports, without failing, what is not written yet and
what was never tried live.

Exit codes: 0 no finding, 1 findings, 2 usage.
"""

from __future__ import annotations

import argparse
import itertools
import re
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

RUNBOOKS = Path("docs/runbooks")
INDEX = RUNBOOKS / "README.md"
HEADER = "| Runbook | Where | Owner | Last live drill | Last lab drill |"
# The lists of S22.4 and S36.34 in specs/issue-307-k8s-native-platform/epics.md.
REQUIRED = (
    "Node loss",
    "etcd restore",
    "Sealing key custody and rotation",
    "Client install",
    "PostgreSQL restore",
    "Site loss",
    "Kafka restore",
    "First-serve rollback",
    "Close-out",
    "Break-glass access",
    "Promote, hold and roll back",
    "Stuck or out-of-sync application",
    "Failed certificate",
)
NEVER = "never"
NOT_WRITTEN = re.compile(r"not written: \S.*")
OWNER = re.compile(r"`@[A-Za-z0-9-]+`")
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
FENCE = re.compile(r"(?ms)^ *```.*?^ *```")
HEADING = re.compile(r"(?m)^#+ +(.+?) *$")
SCRIPT = re.compile(r"\bscripts/[\w./-]+\.py\b")
MAKE = re.compile(r"\bmake ([a-z][a-z0-9-]+)")
CODE = re.compile(r"```.*?```|`[^`\n]+`", re.DOTALL)
WORKFLOW = re.compile(r"(?<![\w/.-])(?:\.github/workflows/)?([\w-]+\.yml)\b")
TARGET = re.compile(r"(?m)^([a-z][a-z0-9-]+):(?!=)")


@dataclass(frozen=True)
class Runbook:
    """One line of the inventory."""

    name: str
    where: str
    owner: str
    live: str
    lab: str


def read_index(text: str) -> list[Runbook]:
    """Return the lines of the inventory table."""
    lines = iter(text.splitlines())
    if HEADER not in lines:
        return []
    next(lines, None)
    rows = itertools.takewhile(lambda line: line.startswith("|"), lines)
    return [
        Runbook(*(cell.strip() for cell in line.strip("| ").split(" | ")))
        for line in rows
    ]


def anchors(text: str) -> set[str]:
    """Return the anchors that GitHub makes from the headings of a page."""
    found: set[str] = set()
    for title in HEADING.findall(FENCE.sub("", text)):
        plain = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title).lower()
        slug = re.sub(r"[^\w\- ]", "", plain).replace(" ", "-")
        number = 0
        unique = slug
        while unique in found:
            number += 1
            unique = f"{slug}-{number}"
        found.add(unique)
    return found


def dead_links(page: Path) -> Iterator[str]:
    """Yield the relative links of a page that lead nowhere."""
    text = page.read_text(encoding="utf-8")
    for link in LINK.findall(FENCE.sub("", text)):
        if "://" in link:
            continue
        path, _, anchor = link.partition("#")
        target = page.parent / path if path else page
        if not target.exists():
            yield f"dead link {link}"
        elif anchor and anchor not in anchors(target.read_text(encoding="utf-8")):
            yield f"dead anchor {link}"


def unknown_names(root: Path, text: str) -> Iterator[str]:
    """Yield the scripts, Make targets and workflows that do not exist."""
    targets = set(TARGET.findall((root / "Makefile").read_text(encoding="utf-8")))
    for script in sorted(set(SCRIPT.findall(text))):
        if not (root / script).is_file():
            yield f"no script {script}"
    code = "\n".join(CODE.findall(text))  # "make" is also a word of the prose
    for target in sorted(set(MAKE.findall(code)) - targets):
        yield f"no Make target {target}"
    for name in sorted(set(WORKFLOW.findall(text))):
        if not (root / ".github/workflows" / name).is_file():
            yield f"no workflow {name}"


def date_problem(value: str, today: date) -> str | None:
    """Say why a drill date is wrong."""
    if value == NEVER:
        return None
    try:
        drilled = date.fromisoformat(value)
    except ValueError:
        return f"{value!r} is neither a date like 2026-12-23 nor {NEVER!r}"
    return f"{value} is in the future" if drilled > today else None


def row_problems(row: Runbook, today: date) -> Iterator[str]:
    """Yield what is wrong with one line of the inventory."""
    if not LINK.search(row.where) and not NOT_WRITTEN.fullmatch(row.where):
        yield "neither a link nor 'not written: <reason>'"
    if not OWNER.fullmatch(row.owner):
        yield "no owner like `@login`"
    yield from filter(None, (date_problem(day, today) for day in (row.live, row.lab)))


def index_problems(rows: Sequence[Runbook], pages: set[str], today: date) -> list[str]:
    """Return what is wrong with the inventory table."""
    missing = sorted(set(REQUIRED) - {row.name for row in rows})
    # A page that another pull request brings is listed by its name alone.
    listed = {page for page in pages for row in rows if page in row.where}
    found = [f"{name}: not in the inventory" for name in missing]
    for row in rows:
        found.extend(f"{row.name}: {problem}" for problem in row_problems(row, today))
    found.extend(f"{page}: not in the inventory" for page in sorted(pages - listed))
    return found


def check(root: Path, today: date) -> tuple[list[str], list[str]]:
    """Return the findings and the reports for the repository at ``root``."""
    pages = sorted((root / RUNBOOKS).glob("*.md"))
    rows = read_index((root / INDEX).read_text(encoding="utf-8"))
    findings = index_problems(rows, {p.name for p in pages} - {INDEX.name}, today)
    for page in pages:
        text = page.read_text(encoding="utf-8")
        problems = [*dead_links(page), *unknown_names(root, text)]
        findings += [f"{RUNBOOKS / page.name}: {problem}" for problem in problems]
    reports = []
    for row in rows:
        if not LINK.search(row.where):
            reports.append(f"{row.name}: {row.where}")
        elif row.live == NEVER:
            tried = "never tried" if row.lab == NEVER else f"only in a lab, {row.lab}"
            reports.append(f"{row.name}: no live drill, {tried}")
    return findings, reports


def main(argv: Sequence[str] | None = None) -> int:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path())
    args = parser.parse_args(argv)
    findings, reports = check(args.root, datetime.now(UTC).date())
    for report in reports:
        print(f"open: {report}")
    for finding in findings:
        print(f"error: {finding}", file=sys.stderr)
    print(f"{len(findings)} errors, {len(reports)} open")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
