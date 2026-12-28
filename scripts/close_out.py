"""Check the close-out of the legacy repositories (epic E11, docs/close-out.md).

issue       The steps of a closing issue are complete, in order and recorded (S11.1).
names       No workflow reads a secret or a variable that is about to go (S11.4).
references  Every mention of AWS or a Terraform state is on the list (S11.9).

It reads local files only and changes nothing. Exit codes: 0 no finding, 1 findings,
2 usage.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess  # nosec B404
import sys
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

LEGACY = (
    "api-gateway-infrastructure",
    "crm-infrastructure",
    "infrastructure-template",
    "user-service-infrastructure",
    "website-infrastructure",
)
STEPS = tuple(f"C{number}" for number in range(1, 10))
STEP = re.compile(
    r"^- \[([ xX])\] \*\*(C\d+)\*\*.*(?:\n[ \t]+- Record:[ \t]*(.*))?", re.M
)
LOGIN = re.compile(r"@[A-Za-z0-9-]+")
COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
# How a workflow reads a name: `secrets.NAME`, `vars['NAME']`, `vars[x && 'A' || 'B']`.
CONTEXT = re.compile(
    r"(?<![\w.-])(?:secrets|vars)\s*(?:\.\s*([\w*-]+)|\[([^\]]*))", re.IGNORECASE
)
GROUP = re.compile(r"\([^()]*\)")
# Only literals can come out: `'A'`, or `x && 'A' || y && 'B' || 'C'` of any length.
LITERALS = re.compile(r"\s*(?:[^&|]*&&\s*'[\w-]+'\s*\|\|)*\s*'[\w-]+'\s*")
# A second index, or a round bracket in a string, hides what the name depends on.
STRING = re.compile(r"'[^']*'")
LITERAL = re.compile(r"(?:&&|\|\||^)\s*'([\w-]+)'\s*(?=\|\||$)")
# All secrets at once: a called workflow that inherits them, or the whole object.
EVERY_NAME = re.compile(
    r"\bsecrets['\"]?\s*:(?:\s|#.*\n)*['\"]?inherit\b|\(\s*(?:secrets|vars)\s*[,)]",
    re.IGNORECASE,
)
# The API and the command line of GitHub take a name without a context.
COMMAND = re.compile(
    r"(?:\bgh (?:secret|variable) |/(?:secrets|variables)/).*", re.IGNORECASE
)
REFERENCE = re.compile(
    r"(?<![a-z])aws|amazon|boto3|botocore|terraform|tfstate|codebuild|codepipeline"
    r"|cloudformation|cloudfront|cloudtrail|cloudwatch|route ?53|dynamodb|guardduty"
    r"|secretsmanager|security ?hub|(?<![a-z])(?:ecr|eks|kms|sqs)(?![a-z])"
    # Not the names of our own identity service in the API gateway, like iam-control.
    r"|(?<![a-z])iam(?![a-z]|-(?:bootstrap|control|database-ca|gateway|jwt|migrate|relay|valkey)"
    r"|-\*|[-_](?:owner|runtime)|\\?\.(?:events|policy\\?\.state|\*)|[-.]\])"
    r"|elastic ?ip|(?<![a-z0-9])(?:acm|ebs|ec2|ses)(?![a-z0-9])",
    re.IGNORECASE,
)
LIST = Path("docs/aws-references.json")
KINDS = ("in use", "guard", "history", "open")


@dataclass(frozen=True)
class Entry:
    """One path pattern of the list: why its files may name AWS, and in which lines."""

    pattern: str
    kind: str
    lines: re.Pattern[str]
    limit: int


def field(body: str, name: str) -> str:
    """Return the text after a field at the top of a closing issue."""
    found = re.search(rf"^- {name}:[ \t]*(.*)$", body, re.MULTILINE)
    return found.group(1).strip() if found else ""


def people_problems(body: str) -> Iterator[str]:
    """Yield what is wrong with the two persons of a closing issue."""
    done_by, reviewer = field(body, "Done by"), field(body, "Second reviewer")
    for name, value in (("Done by", done_by), ("Second reviewer", reviewer)):
        if not LOGIN.fullmatch(value):
            yield f"{name}: no login like @name"
    if done_by.lower() == reviewer.lower():
        yield "Second reviewer: the same person as Done by"


def step_problems(steps: Sequence[tuple[bool, str, str]]) -> Iterator[str]:
    """Yield each ticked step without a record, or before an earlier one."""
    waiting = ""
    for ticked, name, record in steps:
        if not ticked:
            waiting = waiting or name
            continue
        if waiting:
            yield f"{name} is ticked before {waiting}"
        if not DATE.search(record):
            yield f"{name} is ticked without a record that has a date"


def issue_problems(body: str) -> Iterator[str]:
    """Yield what is wrong with a closing issue."""
    body = COMMENT.sub("", body.replace("\r\n", "\n"))
    repository = field(body, "Repository").strip("`").removeprefix("VilnaCRM-Org/")
    if repository not in LEGACY:
        yield f"Repository: {repository!r} is none of {', '.join(LEGACY)}"
    steps = [(mark != " ", name, record) for mark, name, record in STEP.findall(body)]
    if tuple(name for _, name, _ in steps) != STEPS:
        yield f"the steps are not {STEPS[0]} to {STEPS[-1]}, each once and in order"
    if any(ticked for ticked, _, _ in steps):
        yield from people_problems(body)
    yield from step_problems(steps)


def names_read(text: str) -> Iterator[tuple[int, tuple[str, ...]]]:
    """Yield where a workflow reads names, and which ones; none means any name."""
    for found in EVERY_NAME.finditer(text):
        yield found.start(), ()
    for found in COMMAND.finditer(text):
        yield found.start(), tuple(re.findall(r"[\w-]+", found.group()))
    for found in CONTEXT.finditer(text):
        name, index = found.groups()
        if index is None:
            yield found.start(), () if "*" in name else (name,)
            continue
        if "[" in index or re.search(r"[()]", "".join(STRING.findall(index))):
            yield found.start(), ()
            continue
        while GROUP.search(index):
            index = GROUP.sub("", index)
        known = LITERALS.fullmatch(index)
        yield found.start(), tuple(LITERAL.findall(index)) if known else ()


def name_problems(root: Path, names: Sequence[str]) -> Iterator[str]:
    """Yield each place below ``.github`` that reads one of the names, or may do so."""
    wanted = {name.upper() for name in names}
    folder = root / ".github"
    if not folder.is_dir():
        yield f"{root}: no .github, so nothing can be said about it"
    for path in sorted((*folder.rglob("*.yml"), *folder.rglob("*.yaml"))):
        text = path.read_text(encoding="utf-8")
        for start, read in sorted(names_read(text)):
            place = f"{path}:{text.count(chr(10), 0, start) + 1}"
            if not read:
                yield f"{place}: may read every name, look at it"
            for name in read:
                if name.upper() in wanted:
                    yield f"{place}: reads {name}"


def read_list(path: Path) -> list[Entry]:
    """Return the entries of the list, in its order."""
    if not path.is_file():
        return []
    entries = []
    for item in json.loads(path.read_text(encoding="utf-8")):
        if item["kind"] not in KINDS or not item["reason"]:
            raise ValueError(f"{path}: wrong kind or no reason for {item['paths']}")
        lines = re.compile(item.get("lines", ""))
        limit = item.get("limit", 0)
        entries += [Entry(path, item["kind"], lines, limit) for path in item["paths"]]
    return entries


def mentions(root: Path) -> Iterator[tuple[str, dict[int, str]]]:
    """Yield each tracked text file that names AWS or Terraform, with those lines."""
    command = ["git", "-C", str(root), "ls-files", "-z"]
    listed = subprocess.run(command, check=True, capture_output=True)  # nosec B603
    for name in filter(None, listed.stdout.decode().split("\0")):
        path = root / name
        data = path.read_bytes() if path.is_file() and not path.is_symlink() else b""
        if b"\0" in data:  # a packed chart, an image
            continue
        lines = enumerate(data.decode(errors="replace").split("\n"), 1)
        if found := {number: line for number, line in lines if REFERENCE.search(line)}:
            yield name, found


def entry_problems(
    name: str, found: dict[int, str], entry: Entry, limits: bool = False
) -> Iterator[str]:
    """Yield what the list does not settle in one file that it names.

    With ``limits`` an open file passes while it has no more lines than its ``limit``.
    """
    if entry.kind == "open" and not (limits and len(found) <= entry.limit):
        yield f"{name}: {len(found)} lines, open"
    for number, line in found.items():
        if not entry.lines.search(line):
            yield f"{name}:{number}: not what the list describes"


def reference_problems(
    root: Path, limits: bool = False
) -> tuple[list[str], Counter[str]]:
    """Return the findings, and the number of files of each kind."""
    listed = read_list(root / LIST)
    findings, kinds, used = [], Counter[str](), set[Entry]()
    for name, found in mentions(root):
        entry = next((e for e in listed if fnmatchcase(name, e.pattern)), None)
        if entry is None:
            kinds["not on the list"] += 1
            findings += [f"{name}:{number}: not on the list" for number in found]
            continue
        used.add(entry)
        kinds[entry.kind] += 1
        findings += entry_problems(name, found, entry, limits)
    findings += [
        f"{LIST}: {e.pattern} matches nothing" for e in listed if e not in used
    ]
    return findings, kinds


def parse(argv: Sequence[str] | None) -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    issue = commands.add_parser("issue", help="check the text of a closing issue")
    issue.add_argument(
        "file", type=argparse.FileType(encoding="utf-8"), help="- is stdin"
    )
    names = commands.add_parser(
        "names", help="look for readers of a secret or variable"
    )
    names.add_argument("--root", type=Path, action="append", required=True)
    names.add_argument("name", nargs="+")
    references = commands.add_parser("references", help="look for AWS and Terraform")
    references.add_argument("--root", type=Path, default=Path())
    references.add_argument(
        "--limits",
        action="store_true",
        help="accept an open file up to its limit, for the check of a pull request",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Command line entry point."""
    args = parse(argv)
    if args.command == "issue":
        with args.file as body:
            findings = list(issue_problems(body.read()))
    elif args.command == "names":
        findings = [
            line for root in args.root for line in name_problems(root, args.name)
        ]
    else:
        findings, kinds = reference_problems(args.root, args.limits)
        for kind, count in sorted(kinds.items()):
            print(f"{count} files: {kind}")
    for finding in findings:
        print(f"error: {finding}", file=sys.stderr)
    print(f"{len(findings)} findings")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
