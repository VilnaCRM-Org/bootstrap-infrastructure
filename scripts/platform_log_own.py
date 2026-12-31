"""The sentences that the scripts of the add-ons write about a failure.

A safe log record holds no text of a program (docs/kube-access.md, "Logs"), only rows of
a reviewed list. This module reads those rows out of the source of our own scripts below
``platform/addons/*/files`` and runs nothing of them. Of Python it reads the syntax
tree, of a shell script each line with ``>&2``, ``echo "FAIL`` or ``problem "``.

A value in a sentence becomes ``*``, so the list never holds one. The collector compares
a line with the rows and writes the row, never the line. There are two kinds:

sentence  a whole line that tells about a failure: it goes to stderr, or names a FAIL.
reason    the text of an error, or of a list `problems`: a part of such a line.

A text that is no row must stand in ``LEFT_OUT``. Not seen are a failure on stdout
without the word FAIL, and scripts inside the templates of a chart.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

Row = tuple[str, str]

# Stands for a line of Python that this module cannot read.
UNKNOWN = "`sys.stderr` or a FAIL in another way"

SCRIPTS = "platform/addons/*/files"
KINDS = frozenset({".py", ".sh"})
# Not in prod, and its page shows its errors.
NO_READER = frozenset({"status-page"})
# Rows that are not listed, so that the list stays short enough for a review. A unit
# test refuses one that no script says any more.
LEFT_OUT = frozenset(
    {
        # No failure: one for each round.
        "*: written",
        # Only a class or a status in it, and the record has both beside the sentence.
        "*: *",
        "`http.client.HTTPException(answer.status)`",
        "the API server answers *",
        # `*: status *` fits, and the record has the status. When the API gave no answer
        # it is 0, which is no status: then the record has no number.
        "cannot remove *: status *, or not of the drill",
        "the scratch cluster was refused: status *",
        # `the listing is not readable` fits.
        "the listing is not readable: it has a document type",
        "the listing is not readable: its next page is missing",
        # The text of another program, which may hold a value.
        '[ -n "$waited" ] || echo "$1 $2: waiting: $(tail -1 "$errors")" >&2',
        'cat "$errors" >&2',
        'grep -m 3 "Exception" "$work/login" >&2 || true',
        # `FAIL *` fits, and what is wrong is in the reason.
        "FAIL *: *",
        # `FAIL *` fits, and the next lines have the reasons.
        "FAIL *: * tables, * rows, *",
        # `FAIL *` fits, but nothing names the cause. When no record of a run has
        # a reason or an exception, it compared no table, or its error is not listed.
        "FAIL no table was checked, so the drill proves nothing",
        # No record of its own: a line with FAIL always stands before it.
        "restore drill FAILED",
        # `error: *` fits, and what is wrong is in the reason.
        "error: *: *",
        # No record of its own: a line with `refused: *` always stands before it.
        "nothing was changed",
        # `the password of * must be 24 to 128 letters and digits*` fits.
        "the password of admin must be 24 to 128 letters and digits",
        # Only in commands that a person runs by hand (docs/backup-copy.md).
        "* is not empty",
        "* was changed or deleted: * has no lock",
        "a copy has a name that leads out of the folder",
        "error: no copy after an hour: *",
        "no copy of * from before *",
        "restore into a scratch bucket, never into a bucket in use",
        "the key pair can read or change *",
        "write the time with its zone, as in 10:00Z",
        # A mistake in the declaration of the topics. `refused: *` tells that there is
        # one, the Job of test tells it first, and the pull request shows the rest.
        "* is declared twice",
        "* owns nothing in the grants",
        "*: bad cluster name",
        "*: bad name",
        "*: bad pattern *",
        "*: bad type",
        "*: only these operations are allowed: *",
        "*: the group does not belong to *",
        "*: the topic belongs to another service and no grant names it",
        "*: the transactional id does not belong to *",
        "ACL of *: the user is not declared",
        "line * of the declaration is not known",
        "topic * does not belong to *",
        "topic * exists but is not declared any more*",
        "topic * has * partitions and cannot get fewer",
        "topic * is declared twice",
        "topic * is not named <context>.<stream>.v<major>[.retry|.dlq]",
        "topic * needs retention.ms or retention.bytes",
        "topic *: * is set twice",
        "topic *: bad partitions",
        "topic *: the setting * is not allowed",
        "unknown line in the grants: *",
        "user * does not belong to *",
        "user * is declared twice",
        "user *: bad byte rate",
        # Known limits: a password in a Secret of Kafka is missing or has a wrong form,
        # and the record says only `refused: *`. Test does not tell it first, because
        # each cluster has its own Secrets. A plainer line needs a change of
        # exporter-user.sh and provision.sh, which runs their Jobs in prod again.
        "refused: the password of * must be 24 to 128 letters and digits*",
        "the password of user * must be 24 to 128 letters and digits",
        "user * has no password in the Secret kafka-user-*",
        # So rare that the broader row for the line is enough. The admission refuses an
        # image without a digest, and the account and the buckets come from the chart.
        "a pod names its image without a digest",
        "the account id or the bucket name is not valid",
        "there are too many pods",
        "it is not known since when * is not ready",
    }
)
# An exception that says that there is nothing to do.
NO_FAILURE = "NothingToDoError"
WORD = re.compile(r"[A-Za-z]{4}")
# No quote, no digit in a row that could be an id, and no sign that only a value has.
FORM = re.compile(r"(?!.*\d{4})[A-Za-z0-9 ,.:()*'-]{4,199}")
# A text in double quotes without a command in it.
SHELL_TEXT = r'"(?P<text>(?:[^"\\`$]|\\.|\$\w+|\$\{[^}"]+\})*)"'
SHELL_ECHO = re.compile(rf"\becho {SHELL_TEXT}(?P<to> >&2)?")
SHELL_PRINTF = re.compile(r"\bprintf '(?P<text>[^'\\]*)\\n' .*>&2")
# The function that collects what is wrong, as the list `problems` does in Python.
SHELL_PROBLEM = re.compile(rf"\bproblem {SHELL_TEXT}")
# What makes a line of a script a failure, in whatever form it is written.
SHELL_FAILS = re.compile(r""">&2|/dev/stderr|\becho .FAIL(?!.*>&2)|\bproblem ["'$]""")
# Any echo or printf that does not end on stderr, with the first word that it writes.
SHELL_QUIET = re.compile(
    r"""\b(?:echo|printf)(?: -\w+)* (?P<word>"(?:[^"\\]|\\.)*"|'[^']*'|[^\s"';|&)]+)"""
    r"""(?![^\n]*>&2)"""
)
SHELL_COMMENT = re.compile(r"^\s*#.*", re.MULTILINE)
SHELL_VALUE = re.compile(r'\\?"?(?:\$\{[^}"]+\}|\$\w+)\\?"?|%s')


def folded(text: str) -> str:
    """One row: values side by side are one, and so is all behind a semicolon."""
    return re.sub(r"\*(?:\s*\*)+", "*", re.sub(r";.*", "*", text)).strip()


def usable(text: str) -> bool:
    """Whether a row says something, and holds only plain signs."""
    return bool(WORD.search(text) and FORM.fullmatch(text))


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


def is_code(node: ast.expr) -> bool:
    """Whether the run ends with a number: itself, or what ``main()`` returns."""
    if isinstance(node, ast.Constant):
        return not isinstance(node.value, str)
    return isinstance(node, ast.Call) and ast.unparse(node.func) == "main"


def rows_with(kind: str, node: ast.AST, said: ast.expr) -> set[Row]:
    """The rows of a text. One that is only a value is the code itself, for a look."""
    code = f"`{ast.unparse(node)}`"
    return {(kind, code if text == "*" else text) for text in texts(said)}


def values(tree: ast.AST) -> dict[str, list[ast.expr]]:
    """All that each variable gets anywhere in the file."""
    found: dict[str, list[ast.expr]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                found.setdefault(ast.unparse(target), []).append(node.value)
        elif isinstance(node, ast.AnnAssign | ast.AugAssign | ast.NamedExpr):
            if node.value:
                found.setdefault(ast.unparse(node.target), []).append(node.value)
    return found


def exceptions_of(trees: list[ast.Module]) -> set[str]:
    """The names of the exceptions that the files define, also one below another."""
    classes = {
        node.name: {ast.unparse(base).rsplit(".", 1)[-1] for base in node.bases}
        for tree in trees
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
    }
    bases = set().union(*classes.values())
    known = {name for name in bases if re.search(r"(Exception|Error)$", name)}
    for _ in classes:
        known |= {name for name, above in classes.items() if above & known}
    return known & set(classes)


def of_print(node: ast.Call, said: ast.expr) -> set[Row]:
    """The rows of a line that goes to stderr, or that names a FAIL.

    Of a line in several parts no part is a row, so it counts as not known.
    """
    file = [ast.unparse(k.value) for k in node.keywords if k.arg == "file"]
    failed = re.compile("" if file == ["sys.stderr"] else r"\bFAIL(?:ED)?\b")
    parts = [said, *node.args[1:]]
    rows = {row for part in parts for row in rows_with("sentence", node, part)}
    rows = {row for row in rows if failed.search(row[1])}
    return {("sentence", UNKNOWN)} if rows and len(parts) > 1 else rows


def of_call(node: ast.Call, said: ast.expr, ours: set[str]) -> set[Row]:
    """The rows of one call that prints ``said``, ends the run or makes an error."""
    whole = ast.unparse(node.func)
    name = whole.rsplit(".", 1)[-1]
    if name == "print":
        return of_print(node, said)
    ends = name in {"SystemExit", "exit"} and not is_code(said)
    if ends or whole == "sys.stderr.write":
        return rows_with("sentence", node, said)
    if name in ours - {NO_FAILURE} or whole == "problems.append":
        return rows_with("reason", node, said)
    return set()


def of_raise(node: ast.Raise) -> set[Row]:
    """The text of any error, also of one of Python, but for those that end the run."""
    if not isinstance(node.exc, ast.Call) or not node.exc.args:
        return set()
    name = ast.unparse(node.exc.func).rsplit(".", 1)[-1]
    if name in {"SystemExit", NO_FAILURE}:
        return set()
    return rows_with("reason", node.exc, node.exc.args[0])


def of_problems(node: ast.Assign) -> set[Row]:
    """The texts that a list `problems` starts with."""
    if ast.unparse(node.targets[0]) != "problems":
        return set()
    said = node.value
    parts = said.elts if isinstance(said, ast.List) else []
    if isinstance(said, ast.ListComp):
        parts = [said.elt]
    return {("reason", text) for part in parts for text in texts(part)}


def other_stderr(tree: ast.AST) -> bool:
    """Whether ``sys.stderr`` stands anywhere but in ``print`` and its ``write``."""
    known = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            code = ast.unparse(node)
            known += code.startswith("sys.stderr.write(")
            known += code.startswith("print(") and "file=sys.stderr" in code
    names = [n for n in ast.walk(tree) if isinstance(n, ast.Attribute)]
    return known < sum(ast.unparse(name) == "sys.stderr" for name in names)


def python_rows(tree: ast.AST, ours: set[str]) -> set[Row]:
    """All that one Python file says of a failure. ``ours`` are our own exceptions."""
    rows = {("sentence", UNKNOWN)} if other_stderr(tree) else set()
    given = values(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and node.args:
            first = node.args[0]
            for said in given.get(ast.unparse(first), [first]):
                rows |= of_call(node, said, ours)
        elif isinstance(node, ast.Raise):
            rows |= of_raise(node)
        elif isinstance(node, ast.Assign):
            rows |= of_problems(node)
    return {(kind, folded(text)) for kind, text in rows}


def said_on(line: str) -> list[tuple[str, re.Match[str]]]:
    """The texts of a failure on one line of a shell script."""
    echoes = SHELL_ECHO.finditer(line)
    return [
        *(("sentence", e) for e in echoes if e["to"] or e["text"].startswith("FAIL")),
        *(("sentence", said) for said in SHELL_PRINTF.finditer(line)),
        *(("reason", said) for said in SHELL_PROBLEM.finditer(line)),
    ]


def shell_rows(source: str) -> set[Row]:
    """All that one shell script says of a failure. A line of another form is a row."""
    rows = set()
    for line in SHELL_COMMENT.sub("", source).splitlines():
        found = said_on(line)
        for kind, said in found:
            rows.add((kind, folded(SHELL_VALUE.sub("*", said["text"]))))
        if len(found) < len(SHELL_FAILS.findall(line)):
            rows.add(("sentence", line.strip()))
    return rows


def printed(tree: ast.AST) -> list[str]:
    """The texts of each ``print`` without a file, so to stdout."""
    given = values(tree)
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    prints = [node for node in calls if ast.unparse(node.func) == "print"]
    said = []
    for node in prints:
        if node.args and "file" not in {k.arg for k in node.keywords}:
            first = node.args[0]
            for way in given.get(ast.unparse(first), [first]):
                said += texts(way)
    return said


def quiet_rows(path: Path) -> set[str]:
    """What a script writes to stdout without FAIL in front, so what is no failure.

    Lines that a shell script writes into a file are among them. They do no harm here.
    """
    source = path.read_text(encoding="utf-8")
    if path.suffix == ".py":
        said = printed(ast.parse(source))
    else:
        found = [m["word"].strip("\"'") for m in SHELL_QUIET.finditer(source)]
        said = [SHELL_VALUE.sub("*", re.sub(r"\$\(.*", "*", t)) for t in found]
    return {text for text in said if not text.startswith("FAIL")}


def scripts_of(root: Path) -> list[Path]:
    """The Python and shell files of the add-ons, but for those without a reader."""
    folders = [f for f in root.glob(SCRIPTS) if f.parent.name not in NO_READER]
    return sorted(p for f in folders for p in f.rglob("*") if p.suffix in KINDS)


def said_in(paths: list[Path], ours: set[str], trees: list[ast.Module]) -> set[Row]:
    """All that the scripts say of a failure; ``text*`` also stands for ``text``."""
    said = {row for tree in trees for row in python_rows(tree, ours)}
    for path in paths:
        if path.suffix == ".sh":
            said |= shell_rows(path.read_text(encoding="utf-8"))
    return said - {(kind, text[:-1]) for kind, text in said if text.endswith("*")}


def exception_rows(ours: set[str], files: list[Path]) -> set[Row]:
    """The names for a crash: the classes and the files."""
    return {("exception", name) for name in ours} | {("script", f.name) for f in files}


def rows_of(root: Path) -> tuple[set[Row], set[str]]:
    """The rows of every script, and the texts that are neither listed nor left out.

    A test refuses such a text: the script needs plainer words, or ``LEFT_OUT`` a row
    that says why.
    """
    paths = scripts_of(root)
    files = [path for path in paths if path.suffix == ".py"]
    trees = [ast.parse(path.read_text(encoding="utf-8")) for path in files]
    ours = exceptions_of(trees)
    said = {row for row in said_in(paths, ours, trees) if row[1] not in LEFT_OUT}
    listed = {row for row in said if usable(row[1])}
    return listed | exception_rows(ours, files), {text for _, text in said - listed}
