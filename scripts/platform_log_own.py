"""The sentences that the scripts of the add-ons write about a failure.

A safe log record holds no text of a program (docs/kube-access.md, "Logs"), only rows of
a reviewed list. This module reads those rows out of the source of our own scripts below
``platform/addons/*/files`` and runs nothing of them. Of Python it reads the syntax
tree, of a shell script the calls of ``echo`` and ``printf`` on a line of their own.

A value in a sentence becomes ``*``, so the list never holds one. The collector compares
a line with the rows and writes the row, never the line. There are two kinds:

sentence  a whole line that tells about a failure: it goes to stderr, or names a FAIL.
reason    the text of an exception of ours, which stands somewhere in such a line.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

Row = tuple[str, str]

SCRIPTS = "platform/addons/*/files"
# Not in prod, and its page shows its errors.
NO_READER = frozenset({"status-page"})
# Rows that are not listed, so that the list stays short enough for a review. A unit
# test refuses one that no script says any more.
LEFT_OUT = frozenset(
    {
        # No failure: one for each round.
        "*: written",
        # Another row says the same.
        "FAIL *: * tables, * rows, *",
        "FAIL no table was checked, so the drill proves nothing",
        "error: *: *",
        "nothing was changed",
        "refused: the password of * must be 24 to 128 letters and digits*",
        "the password of admin must be 24 to 128 letters and digits",
        # Only in commands that a person runs by hand (docs/backup-copy.md).
        "* is not empty",
        "* was changed or deleted: * has no lock",
        "a copy has a name that leads out of the folder",
        "error: no copy after an hour: *",
        "no copy of * from before *",
        "restore into a scratch bucket, never into a bucket in use",
        "the key pair can read or change *",
        # So rare that the broader row for the line is enough.
        "it is not known since when * is not ready",
        "the listing ends without its next page",
        "the listing has a document type",
    }
)
# An exception that says that there is nothing to do.
NO_FAILURE = "NothingToDoError"
WORD = re.compile(r"[A-Za-z]{4}")
# No quote, no digit in a row that could be an id, and no sign that only a value has.
FORM = re.compile(r"(?!.*\d{4})[A-Za-z0-9 ,.:()*'-]{4,199}")
# A text in double quotes without a command in it.
SHELL_TEXT = r'"(?P<text>(?:[^"\\`$]|\\.|\$\w+|\$\{\w+\})*)"'
SHELL_ECHO = re.compile(rf"^\s*echo {SHELL_TEXT}(?P<to> >&2)?\s*$", re.MULTILINE)
SHELL_PRINTF = re.compile(r"^\s*printf '(?P<text>[^'\\]*)\\n' .*>&2\s*$", re.MULTILINE)
SHELL_VALUE = re.compile(r'\\?"?(?:\$\{\w+\}|\$\w+)\\?"?|%s')


def folded(text: str) -> str:
    """One row: values side by side are one, and so is all behind a semicolon."""
    return re.sub(r"\*(?:\s*\*)+", "*", re.sub(r";.*", "*", text)).strip()


def usable(text: str) -> bool:
    """Whether a row says something, and holds only plain signs."""
    return bool(WORD.search(text) and FORM.fullmatch(text)) and text not in LEFT_OUT


def texts(node: ast.expr) -> list[str]:
    """The templates of an expression: any value in it is ``*``, a choice gives both."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.IfExp):
        return [*texts(node.body), *texts(node.orelse)]
    if isinstance(node, ast.JoinedStr):
        found = [""]
        for number, part in enumerate(node.values):
            # Only a choice in front, such as FAIL or PASS, is worth two rows.
            ways = texts(part)
            if number == 0 and isinstance(part, ast.FormattedValue):
                ways = texts(part.value)
            found = [before + text for before in found for text in ways]
        return found
    return ["*"]


def calls(tree: ast.AST) -> Iterator[tuple[str, ast.expr, str]]:
    """The last name of each call, its first argument, and the file it writes to."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and node.args:
            files = [ast.unparse(k.value) for k in node.keywords if k.arg == "file"]
            name = ast.unparse(node.func).rsplit(".", 1)[-1]
            yield name, node.args[0], "".join(files)


def values(tree: ast.AST) -> dict[str, ast.expr]:
    """The text that each variable gets last."""
    return {
        node.targets[0].id: node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and isinstance(node.value, ast.IfExp | ast.JoinedStr)
    }


def exceptions_of(tree: ast.AST) -> set[str]:
    """The names of the exceptions that a file defines."""
    return {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
        and any(re.search(r"Exception$", ast.unparse(base)) for base in node.bases)
    }


def python_rows(tree: ast.AST, ours: set[str]) -> set[Row]:
    """The rows of one Python file. ``ours`` are the exceptions of all scripts."""
    rows = set()
    given = values(tree)
    for name, first, file in calls(tree):
        if name == "print":
            said = given.get(first.id, first) if isinstance(first, ast.Name) else first
            rows |= {
                ("sentence", folded(text))
                for text in texts(said)
                if file == "sys.stderr" or re.search(r"\bFAIL(?:ED)?\b", text)
            }
        elif name in ours - {NO_FAILURE}:
            rows |= {("reason", folded(text)) for text in texts(first)}
    return rows


def shell_rows(source: str) -> set[Row]:
    """The rows of one shell script."""
    found = [*SHELL_ECHO.finditer(source), *SHELL_PRINTF.finditer(source)]
    return {
        ("sentence", folded(SHELL_VALUE.sub("*", match["text"])))
        for match in found
        if match["text"].startswith("FAIL") or ">&2" in match.group()
    }


def said_in(folders: list[Path], ours: set[str], trees: list[ast.Module]) -> set[Row]:
    """The usable rows of all scripts; ``text*`` also stands for ``text``."""
    said = {row for tree in trees for row in python_rows(tree, ours)}
    for folder in folders:
        for path in folder.rglob("*.sh"):
            said |= shell_rows(path.read_text(encoding="utf-8"))
    longer = {(kind, text[:-1]) for kind, text in said if text.endswith("*")}
    return {row for row in said - longer if usable(row[1])}


def rows_of(root: Path) -> set[Row]:
    """The rows of every script of the add-ons, and the names of the Python files."""
    found = root.glob(SCRIPTS)
    folders = [folder for folder in found if folder.parent.name not in NO_READER]
    paths = [path for folder in folders for path in folder.rglob("*.py")]
    trees = [ast.parse(path.read_text(encoding="utf-8")) for path in paths]
    ours = {name for tree in trees for name in exceptions_of(tree)}
    return {
        *said_in(folders, ours, trees),
        *(("exception", name) for name in ours),
        *(("script", path.name) for path in paths),
    }
