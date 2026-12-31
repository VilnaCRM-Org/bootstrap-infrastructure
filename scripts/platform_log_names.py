"""The names that a safe log record may hold (docs/kube-access.md, "Logs").

A collector cannot tell the name of a module from a secret by its form. So it writes
only names of ``platform/addons/logs/files/names.csv``. This script makes that list from
the source of the services: every file below ``crates/``, its module, and every crate
that a service is built with. It reads git and runs nothing of the services.

For the services in ``MESSAGES`` it also lists the constant texts of ``error!``,
``warn!`` and ``log_failure!``, also when the call names a constant of the same file. A
text with a placeholder is left out, because a value stands in it. The collector writes
such a text only when the message of a line is exactly the same. An operation, such as
``kafka.metadata``, is listed only from the gateway, where a call makes a failure.

With ``--platform`` the list also holds what a record of the platform may name: the
sentences of our own scripts (``platform_log_own``), the exceptions of Python, and the
words of other programs in ``platform_log_programs.csv``. That file is made by hand from
the pinned releases, and its rows ``upstream`` name the commits. Without a checkout the
rows of the services stay as they are.

``make platform-log-names`` fetches the public repositories and writes the list,
``make platform-log-names-own`` writes only the rows of the platform again.
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import subprocess  # nosec B404 - git with fixed arguments
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path, PurePosixPath

import platform_log_own
import tomllib

ROOT = Path(__file__).resolve().parents[1]
LIST = ROOT / "platform/addons/logs/files/names.csv"
PROGRAMS = ROOT / "scripts/platform_log_programs.csv"
# The kinds that come from the source of the services.
SERVICE_KINDS = ("source", "crate", "file", "message", "module", "operation")
# The exceptions of the standard library that our scripts can meet. A traceback ends
# with such a name, and a script writes it when a call fails.
EXCEPTIONS = """ArithmeticError AssertionError AttributeError BlockingIOError
BrokenPipeError ConnectionAbortedError ConnectionError ConnectionRefusedError
ConnectionResetError EOFError Exception FileExistsError FileNotFoundError HTTPError
HTTPException ImportError IncompleteRead IndexError IsADirectoryError JSONDecodeError
KeyError KeyboardInterrupt LookupError MemoryError ModuleNotFoundError NameError
NotADirectoryError NotImplementedError OSError OverflowError PermissionError
RecursionError RemoteDisconnected RuntimeError SSLCertVerificationError
SSLEOFError SSLError SSLZeroReturnError StopIteration SyntaxError SystemExit
TimeoutError TypeError URLError UnicodeDecodeError UnicodeEncodeError ValueError
ZeroDivisionError gaierror""".split()
# The server of website and crm. It comes as an image, so no Cargo.lock names it.
EXTRA_CRATES = ("static_web_server",)
FILE = re.compile(r"crates/(?:[a-z0-9_-]+/)+[a-z0-9_]+\.rs")
CRATE = re.compile(r"[a-z][a-z0-9_]*")

# The services whose texts may be read. Each one more needs a person who reads its rows.
MESSAGES = frozenset({"api-gateway-service", "user-service"})
# A raw string, a string, or a character. A lifetime is no character.
QUOTED = r'\bb?r(?P<raw>#*)".*?"(?P=raw)|"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.[^\']*)\''
# What is no code, or a call. The end of a comment needs a count, because they nest.
NEXT = re.compile(
    rf"{QUOTED}|//[^\n]*|(?P<comment>/\*)"
    r"|(?P<call>(?<![\w:])(?:tracing::)?(?:error|warn)!\()"
    r"|(?P<failure>(?<![\w:])(?:shared_logging::)?log_failure!\()",
    re.DOTALL,
)
# A string, or the start of a comment.
ASIDE = re.compile(rf"{QUOTED}|//[^\n]*|(?P<comment>/\*)", re.DOTALL)
# One of these, a comment, or one other sign.
PIECE = re.compile(rf"{QUOTED}|//[^\n]*|/\*.*?\*/|.", re.DOTALL)
# A text that is the name of a constant or of a variable, alone or in a string.
NAMED = re.compile(r'(?P<quote>"\{)?(?P<name>[A-Za-z_]\w*)(?(quote)\}")')
# The only service that writes why a call failed.
FAILURES = "api-gateway-service"
OPERATION = r'"([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+)"'
# An operation in a call that makes or logs a failure, and one that has a name.
FAILED = re.compile(
    rf"\b(?:caused_by|of_kind|failure|log_call_failed)\(\s*(?:\w+,\s*)?{OPERATION}"
)
GIVEN = re.compile(rf"\b(?:const|let)\s+(\w+)(?:: &str)? = {OPERATION};")
TEXT = re.compile(r"[A-Za-z][A-Za-z0-9 ,.:;/()'-]{3,199}")

Row = tuple[str, str]


def git(repository: Path, *argv: str) -> str:
    """What one git command prints."""
    return subprocess.run(  # nosec B603 B607
        ["git", "-C", str(repository), *argv],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def module_of(crate: str, inside: PurePosixPath) -> str:
    """The module that a file below ``src`` holds, as tracing writes it."""
    parts = list(inside.with_suffix("").parts)
    if parts[-1] in {"lib", "main", "mod"}:
        parts.pop()
    return "::".join([crate, *parts])


def source_files(paths: Iterable[str]) -> list[str]:
    """The files of the running program, without the tests."""
    return [
        path
        for path in paths
        if FILE.fullmatch(path)
        and "/src/" in path
        and not {"tests", "tests.rs", "fixtures"} & set(PurePosixPath(path).parts)
    ]


def arguments(source: str) -> list[str]:
    """The arguments of a call, from behind its opening bracket."""
    found, depth = [""], 1
    for piece in (match.group() for match in PIECE.finditer(source)):
        depth += (piece in {"(", "[", "{"}) - (piece in {")", "]", "}"})
        if depth == 0:
            break
        if piece in {",", ";"} and depth == 1:
            found.append("")
        elif not piece.startswith(("//", "/*")):
            found[-1] += piece
    return [argument.strip() for argument in found if argument.strip()]


def comment_end(source: str, start: int) -> int:
    """The place behind a block comment, from behind its first sign."""
    depth = 1
    for sign in re.compile(r"/\*|\*/").finditer(source, start):
        depth += 1 if sign.group() == "/*" else -1
        if depth == 0:
            return sign.end()
    return len(source)


def calls(source: str) -> Iterator[tuple[int, int]]:
    """The place behind the bracket of each call, and which argument is the text.

    Calls in comments and strings do not count.
    """
    place = 0
    while match := NEXT.search(source, place):
        place = match.end()
        if match["comment"]:
            place = comment_end(source, place)
        elif match["call"]:
            yield place, -1
        elif match["failure"]:
            # log_failure!(LEVEL, failure, text; more fields)
            yield place, 2


def value_of(name: str, source: str, place: int) -> str:
    """The text that a constant has, or that a variable got last before this place."""
    kind = "const|static" if name.isupper() else "let"
    # A text may hold a semicolon, which would end any other value.
    text = r'"(?:[^"\\]|\\.)*"|[^;"][^;]*'
    given = rf"\b(?:{kind})\s+{name}\b[^=;]*=\s*(?P<text>{text});"
    found = list(re.finditer(given, source, re.DOTALL))
    if kind == "let":
        found = [match for match in found if match.end() < place]
    return found[-1]["text"].strip() if found else ""


def messages_of(source: str) -> set[str]:
    """The constant texts of the errors, warnings and failures in one file."""
    found = set()
    for place, which in calls(source):
        text = "".join(arguments(source[place:])[which:][:1])
        named = NAMED.fullmatch(text)
        value = value_of(named["name"], source, place) if named else text
        # A backslash at the end of a line joins it with the next one.
        joined = re.sub(r"\\\n\s*", "", value)
        if joined[:1] == joined[-1:] == '"' and TEXT.fullmatch(joined[1:-1]):
            found.add(joined[1:-1])
    return found


def code_of(source: str) -> str:
    """The source without comments, and with no string but names of operations."""
    kept, place = [], 0
    while match := ASIDE.search(source, place):
        kept.append(source[place : match.start()])
        place = match.end()
        if match["comment"]:
            place = comment_end(source, place)
        elif not match.group().startswith("//"):
            name = re.fullmatch(OPERATION, match.group())
            kept.append(name.group() if name else '""')
    return "".join([*kept, source[place:]])


def operations_of(source: str) -> set[str]:
    """The operations of the failures in one file, not in comments or strings."""
    code = code_of(source)
    used = set(re.findall(r"\b(?:caused_by|of_kind)\(\s*(\w+),", code))
    named = {
        text
        for name, text in GIVEN.findall(code)
        if name in used or name.lower() == "operation"
    }
    return named | set(FAILED.findall(code))


def names_of(
    repository: Path, ref: str, messages: bool = False, failures: bool = False
) -> set[Row]:
    """The rows of one service at one commit."""
    paths = git(repository, "ls-tree", "-r", "--name-only", ref).splitlines()
    crates: dict[str, str] = {}
    rows: set[Row] = set()
    for path in source_files(paths):
        folder, inside = path.split("/src/", 1)
        if folder not in crates:
            manifest = tomllib.loads(
                git(repository, "show", f"{ref}:{folder}/Cargo.toml")
            )
            crates[folder] = manifest["package"]["name"].replace("-", "_")
        rows |= {
            ("file", path),
            ("module", module_of(crates[folder], PurePosixPath(inside))),
        }
        if messages:
            source = git(repository, "show", f"{ref}:{path}")
            rows |= {("message", text) for text in messages_of(source)}
            if failures:
                rows |= {("operation", name) for name in operations_of(source)}
    lock = tomllib.loads(git(repository, "show", f"{ref}:Cargo.lock"))
    found = {package["name"].replace("-", "_") for package in lock["package"]}
    return rows | {("crate", name) for name in found if CRATE.fullmatch(name)}


def read_rows(path: Path) -> list[Row]:
    """The rows of a list, without its head."""
    with path.open(encoding="utf-8") as file:
        return [(row["kind"], row["name"]) for row in csv.DictReader(file)]


def platform_rows(root: Path = ROOT) -> set[Row]:
    """The rows of the platform: its own scripts and the programs that it runs."""
    return {
        *platform_log_own.rows_of(root)[0],
        *(("exception", name) for name in EXCEPTIONS),
        *read_rows(PROGRAMS),
    }


def kept(path: Path) -> str:
    """The list with the rows of the services as they are, and the others anew."""
    rows = [row for row in read_rows(path) if row[0] in SERVICE_KINDS]
    sources = [row for row in rows if row[0] == "source"]
    return as_csv(sources, {*rows, *platform_rows()} - set(sources))


def as_csv(sources: list[Row], rows: set[Row]) -> str:
    """The rows in order, behind those that name the commits."""
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerows([("kind", "name"), *sources, *sorted(rows)])
    return text.getvalue()


def render(repositories: dict[str, Path], ref: str) -> str:
    """The list as CSV: where it comes from first, then the names in order."""
    rows: set[Row] = {("crate", name) for name in EXTRA_CRATES}
    sources = []
    for name, folder in sorted(repositories.items()):
        commit = git(folder, "rev-parse", ref).strip()
        sources.append(("source", f"{name}@{commit}"))
        rows |= names_of(folder, commit, name in MESSAGES, name == FAILURES)
    return as_csv(sources, rows)


def main(argv: list[str] | None = None) -> int:
    """Write the list from the given checkouts."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default="HEAD")
    parser.add_argument("--out", type=Path, default=LIST)
    parser.add_argument("--platform", action="store_true")
    parser.add_argument("checkouts", nargs="*", type=Path, metavar="checkout")
    args = parser.parse_args(argv)
    if not args.checkouts and not args.platform:
        parser.error("name a checkout, or use --platform")
    if args.checkouts:
        text = render({path.name: path for path in args.checkouts}, args.ref)
        args.out.write_text(text, encoding="utf-8")
    if args.platform:
        text = kept(args.out)
        args.out.write_text(text, encoding="utf-8")
    print(f"{text.count(chr(10)) - 1} rows in {args.out}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
