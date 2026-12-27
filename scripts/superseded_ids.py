"""Keep every id that the plan has given up (S39.1, docs/close-out.md, "Old ids").

An id of the plan never gets a second meaning, because issues, commits and records name
it. ``docs/registers/superseded-ids.json`` holds, for each document, the ids that are
marked superseded and a few words of each. ``check`` fails when

* such an id is gone, has lost its mark or has other words, so it was renumbered;
* an id is marked superseded and is not in the register;
* a number is missing in a row such as R1, R2, R4;
* an entry of an older register, given with ``--base``, is gone or has other words.

``list`` prints the register. It reads local files only. Exit codes: 0 no finding,
1 findings, 2 usage.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path

REGISTER = Path("docs/registers/superseded-ids.json")
SPECS = Path("specs/issue-307-k8s-native-platform")
PRD = "prd.md"
DOCUMENTS = (
    "architecture.md",
    "epics.md",
    "migration-strategy.md",
    PRD,
    "product-brief.md",
)
ROW = re.compile(r"^\| \**([A-Z][A-Z0-9-]*\d)\** +\| *(.*)")
HEADING = re.compile(r"^#{2,4} ((?:ADR-|S\d+\.)\d+[a-z]?) (.*)")
# A row begins with the mark or has it after its decision, a heading ends with it.
# One that is superseded in part is alive.
ROW_MARK = re.compile(
    r"\**superseded(?! in part)\b"
    r"|.*; superseded (?:by the greenfield decision|on \d{4}-)",
    re.IGNORECASE,
)
HEADING_MARK = re.compile(r"\(superseded(?! in part)(?: \([^()]*\)|[^()]*)\)$")
# The PRD has a second table with the epics of each requirement, without the mark.
TRACE = re.compile(r"[^|]*\| *E\d+(?:, E\d+)* *\|")
# The rows of ids that count from 1 without a gap over all documents.
SERIES = re.compile(r"(R|FR-|NFR-|ADR-|S\d+\.)(\d+)[a-z]?")

Texts = dict[str, list[tuple[str, bool]]]


def read_ids(text: str, traced: bool = False) -> Texts:
    """Return each id of a document with its texts and whether each is superseded.

    ``traced`` leaves out the second table of the PRD: a row there defines nothing.
    """
    found: Texts = defaultdict(list)
    for line in text.split("\n"):
        row = ROW.match(line)
        if row and traced and TRACE.match(row[2]):
            continue
        if row:
            found[row[1]].append((row[2], bool(ROW_MARK.match(row[2]))))
        elif heading := HEADING.match(line):
            marked = bool(HEADING_MARK.search(heading[2]))
            found[heading[1]].append((heading[2], marked))
    return found


def kept_problems(kept: Mapping[str, str], found: Texts) -> Iterator[str]:
    """Yield each id of the register that its document does not keep."""
    for name, words in kept.items():
        marked = [text for text, mark in found.get(name, []) if mark]
        if name not in found:
            yield f"{name} is gone; an id stays, marked as superseded"
        elif not marked:
            yield f"{name} is not marked superseded any more; a new idea needs a new id"
        elif len(marked) < len(found[name]):
            yield f"{name} is there a second time without the mark; use a new id"
        elif not words or not any(words in text for text in marked):
            yield f"{name} does not say {words!r} any more; was it renumbered?"


def gap_problems(names: Sequence[str]) -> Iterator[str]:
    """Yield each number that is missing below the highest of its row."""
    rows: dict[str, set[int]] = defaultdict(set)
    for name in names:
        if match := SERIES.fullmatch(name):
            rows[match[1]].add(int(match[2]))
    for prefix, numbers in sorted(rows.items()):
        for number in sorted(set(range(1, max(numbers))) - numbers):
            yield f"{prefix}{number} is defined in no document; an id is never deleted"


def document_problems(
    document: str, kept: Mapping[str, str], found: Texts
) -> Iterator[str]:
    """Yield every finding of one document against its part of the register."""
    for problem in kept_problems(kept, found):
        yield f"{document}: {problem}"
    for name, texts in found.items():
        if name not in kept and any(mark for _text, mark in texts):
            yield f"{document}: {name} is superseded; add it to {REGISTER}"


def problems(root: Path, register: Mapping[str, Mapping[str, str]]) -> Iterator[str]:
    """Yield every finding of the documents against the register."""
    names: list[str] = []
    for document in register.keys() - set(DOCUMENTS):
        yield f"{REGISTER}: {document} is no document of the plan"
    for document in DOCUMENTS:
        text = (root / SPECS / document).read_text(encoding="utf-8")
        found = read_ids(text, traced=document == PRD)
        # The epics repeat every requirement in a table; only the PRD defines one.
        repeated = () if document == PRD else ("FR-", "NFR-")
        names += [name for name in found if not name.startswith(repeated)]
        yield from document_problems(document, register.get(document, {}), found)
    yield from gap_problems(names)


def dropped(
    base: Mapping[str, Mapping[str, str]], register: Mapping[str, Mapping[str, str]]
) -> Iterator[str]:
    """Yield every entry of ``base`` that left the register or has other words."""
    for document, kept in base.items():
        now = register.get(document, {})
        for name, words in kept.items():
            if name not in now:
                yield f"{REGISTER}: {document}: {name} left the register"
            elif now[name] != words:
                yield f"{REGISTER}: {document}: {name} has other words than before"


def main(argv: Sequence[str] | None = None) -> int:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("command", choices=("check", "list"))
    parser.add_argument("--root", type=Path, default=Path())
    parser.add_argument("--base", type=Path, help="an older copy of the register")
    args = parser.parse_args(argv)
    register = json.loads((args.root / REGISTER).read_text(encoding="utf-8"))
    if args.command == "list":
        for document, kept in register.items():
            for name, words in kept.items():
                print(f"{document}: {name}: {words}")
        return 0
    findings = list(problems(args.root, register))
    if args.base:
        base = json.loads(args.base.read_text(encoding="utf-8"))
        findings += sorted(dropped(base, register))
    for finding in findings:
        print(f"error: {finding}", file=sys.stderr)
    print(f"{sum(map(len, register.values()))} ids kept, {len(findings)} findings")
    return 1 if findings else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
