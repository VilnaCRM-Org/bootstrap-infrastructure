"""The sentences of our own scripts reach the list without a value."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest
from test_platform_tree_support import ROOT

# isort: split
# The import above puts `scripts` on the path.
import platform_log_names as names
import platform_log_own as own

QUIET = ROOT / "tests/fixtures/platform/quiet_texts.json"
SOURCE = '''
import sys

class CopyError(Exception):
    """An error of ours."""

class NothingToDoError(Exception):
    """No failure."""

class Below(module.CopyError):
    """One below another."""

class OfPython(ValueError):
    """One below an error of Python."""

class Helper(Base):
    """No exception."""

def work(name, code, good):
    if code:
        raise CopyError(f"{name} {code}: status {code} at once")
    failure = module.CopyError("the store is full; delete something")
    raise NothingToDoError("the work is done")
    raise ValueError("a text in a traceback")
    raise Below("the disk is broken")
    raise CopyError(name)
    raise CopyError
    raise
    raise failure

def judge(rows):
    problems = [f"no right to read {name}" for name in rows]
    problems = ["nothing can be read"]
    problems = other()
    problems.append(f"{name} differs")
    others = ["a list of something else"]

def main():
    print("all is good")
    print()
    print(f"error: {name}", file=sys.stderr)
    print("a line for a file", file=out)
    print(f"{'FAIL' if bad else 'PASS'} {name}: {1 if bad else 2} rows")
    end = "drill passed" if good else "drill FAILED"
    print(end)
    print(other)
    counted = 3
    log("a line of another function", file=sys.stderr)
    print("the id 12345 stands here", file=sys.stderr)
    print(f"{name}: {code}", file=sys.stderr)
    sys.stderr.write("the pipe is closed\\n")
    sys.exit("no input was given")
    sys.exit(reason)
    sys.exit(2)
    sys.exit(main())
    raise SystemExit("the end came early" if good else 1)
'''
SHELL = r"""
echo "all is good"
echo "sasl.jaas.config=password=\"$2\";"
echo "cannot read $table of ${label}" >&2
  echo "the ACL \"$id\" stays" >&2
echo "$1 $2: waiting: $(tail -1 "$errors")" >&2
echo "FAIL: $database: it cannot be read"
echo "secret=$password" > "$work/login"
printf 'refused: %s\n' "${problems[@]}" >&2
printf '%s' "$out"
printf 'to a file %s\n' "$out" > file
[ -n "$1" ] || { echo "no name for ${list//,/ }" >&2; exit 1; }
[ -n "$1" ] || problem "user $1 has no password"
problem() { problems+=("$1"); }
# echo "a comment" >&2
echo 'one quote' >&2
cat >&2 <<END
echo "all is good"; echo "$(work)" >&2
"""


def test_a_python_file_gives_its_failures_as_templates() -> None:
    tree = ast.parse(SOURCE)
    ours = own.exceptions_of([tree])
    assert ours == {"CopyError", "NothingToDoError", "Below", "OfPython"}
    rows = own.python_rows(tree, ours)
    # What says nothing comes too, for the test that no text is forgotten.
    assert {text for _, text in rows if not own.usable(text)} == {
        "*: *",
        "the id 12345 stands here",
        "`CopyError(name)`",
        # The call of `log`.
        own.UNKNOWN,
        "`sys.exit(reason)`",
        "`SystemExit('the end came early' if good else 1)`",
    }
    assert {row for row in rows if own.usable(row[1])} == {
        ("reason", "a text in a traceback"),
        ("reason", "the disk is broken"),
        ("reason", "no right to read *"),
        ("reason", "nothing can be read"),
        ("reason", "* differs"),
        ("sentence", "the pipe is closed"),
        ("sentence", "no input was given"),
        ("sentence", "the end came early"),
        ("reason", "*: status * at once"),
        ("reason", "the store is full*"),
        ("sentence", "error: *"),
        ("sentence", "FAIL *: * rows"),
        ("sentence", "drill FAILED"),
    }


def test_a_shell_script_gives_only_what_goes_to_stderr_or_fails() -> None:
    assert own.shell_rows(SHELL) == {
        ("sentence", "cannot read * of *"),
        ("sentence", "the ACL * stays"),
        ("sentence", "FAIL: *: it cannot be read"),
        ("sentence", "refused: *"),
        ("sentence", "no name for *"),
        ("reason", "user * has no password"),
        # A line of another form is there as it is, so that somebody looks at it.
        ("sentence", 'echo "$1 $2: waiting: $(tail -1 "$errors")" >&2'),
        ("sentence", "echo 'one quote' >&2"),
        ("sentence", "cat >&2 <<END"),
        ("sentence", 'echo "all is good"; echo "$(work)" >&2'),
    }


@pytest.mark.parametrize(
    ("line", "known"),
    [
        ("print('a text', file=sys.stderr)", True),
        ("sys.stderr.write('a text')", True),
        ("out = sys.stderr", False),
        ("sys.stderr.writelines(['a text'])", False),
        ("run(stderr=PIPE)", True),
    ],
)
def test_another_way_to_stderr_is_not_silent(line: str, known: bool) -> None:
    rows = own.python_rows(ast.parse(line), set())
    assert (("sentence", own.UNKNOWN) not in rows) is known
    assert not own.usable(own.UNKNOWN)


@pytest.mark.parametrize(
    "text", ["*", "*: *", "a: *", "the id 12345", 'a "quote"', "key=value", "a\nline"]
)
def test_a_text_that_says_nothing_or_holds_a_value_is_no_row(text: str) -> None:
    assert not own.usable(text)


def test_the_list_holds_what_the_scripts_say_now() -> None:
    """After a change of a script: ``make platform-log-names-own``, then read it."""
    assert names.LIST.read_text(encoding="utf-8") == names.kept(names.LIST)


def test_no_script_is_forgotten(monkeypatch: pytest.MonkeyPatch) -> None:
    rows, forgotten = own.rows_of(ROOT)
    # Use plainer words in the script, or give LEFT_OUT a row and say why.
    assert forgotten == set()
    said = {text for kind, text in rows if kind in {"sentence", "reason"}}
    # What the failed run of 2026-12-31 could have said.
    assert {"error: *", "* failed with HTTP *", "* failed: *"} <= said
    assert {"error: the run broke (*)", "tls-copy: *", "standby-repair: *"} <= said
    assert ("script", "backup_copy.py") in rows
    assert ("exception", "R2Error") in rows
    # A row that is left out is still said, so the list of them does not grow old.
    monkeypatch.setattr(own, "LEFT_OUT", frozenset())
    listed, others = own.rows_of(ROOT)
    everything = {text for _, text in listed} | others
    left_out = _left_out()
    assert left_out and left_out <= everything
    assert not left_out & said


def _left_out() -> set[str]:
    source = Path(own.__file__).read_text(encoding="utf-8")
    ((block),) = re.findall(r"^LEFT_OUT = frozenset\((.*?)^\)", source, re.M | re.S)
    return set(ast.literal_eval(block.strip()))


@pytest.mark.parametrize("kind", ["=", ": str =", "+="])
def test_every_text_that_a_variable_gets_is_there(kind: str) -> None:
    """Also one that a later line of the file replaces."""
    lines = (
        f"text {kind} 'the first is broken'",
        "text = f'the second {name} is broken'",
        "if (text := 'the third is broken'): text = other()",
        "print(text, file=sys.stderr)",
    )
    assert own.python_rows(ast.parse("\n".join(lines)), set()) == {
        ("sentence", "the first is broken"),
        ("sentence", "the second * is broken"),
        ("sentence", "the third is broken"),
        ("sentence", "`print(text, file=sys.stderr)`"),
    }


@pytest.mark.parametrize(
    ("line", "rows"),
    [
        ("print('error:', name, file=sys.stderr)", {("sentence", own.UNKNOWN)}),
        ("print(name, 'FAIL')", {("sentence", own.UNKNOWN)}),
        ("print('all is good', name)", set()),
    ],
)
def test_a_line_in_several_parts_is_not_known(line: str, rows: set[own.Row]) -> None:
    assert own.python_rows(ast.parse(line), set()) == rows


def test_the_quiet_texts_of_a_script_are_found(tmp_path: Path) -> None:
    code = tmp_path / "a.py"
    code.write_text(SOURCE, encoding="utf-8")
    assert own.quiet_rows(code) == {
        "all is good",
        "PASS *: * rows",
        "drill passed",
        "drill FAILED",
        "*",
    }
    shell = tmp_path / "a.sh"
    shell.write_text(SHELL, encoding="utf-8")
    assert {"all is good", "secret=*"} <= own.quiet_rows(shell)
    assert not own.quiet_rows(shell) & {"cannot read * of *", "the ACL * stays"}


LISTED = {
    text: re.escape(text).replace(r"\*", ".*")
    for kind, text in own.rows_of(ROOT)[0]
    if kind == "sentence"
}


def _sentence(stream: str, text: str) -> str | None:
    """The row that the collector writes for a line of a script, as in `safe_lines`."""
    if stream != "stderr" and not text.startswith("FAIL"):
        return None
    found = [row for row, form in LISTED.items() if re.fullmatch(form, text)]
    return max(found, key=len, default=None)


def test_no_success_of_a_script_is_a_failure_in_the_records() -> None:
    """Seen live on 2026-12-31: `tls-copy: *` stood for a copy that went well."""
    collector = (ROOT / "platform/addons/logs/files/collect.yaml").read_text("utf-8")
    rule = 'entry == {} && (line.stream == "stderr" || starts_with(text, "FAIL")) &&'
    assert collector.count(rule) == 1
    scripts = own.scripts_of(ROOT)
    quiet = {row.replace("*", "x") for path in scripts for row in own.quiet_rows(path)}
    assert "tls-copy: the certificate in x is up to date" in quiet
    assert "standby-repair: the operator rebuilds x" in quiet
    assert not [text for text in quiet if _sentence("stdout", text)]
    # The stream decides: the same words on stderr would be one.
    assert [text for text in quiet if _sentence("stderr", text)]
    assert _sentence("stderr", "tls-copy: x has no key") == "tls-copy: *"
    # A round that went well goes to stderr in one script.
    assert _sentence("stderr", "user-service: written") is None


def test_every_text_on_stdout_was_reviewed_as_no_failure() -> None:
    """The collector takes stdout without FAIL for a success, so a person must agree.

    A new text belongs in the list only when it tells of no failure. Else it goes to
    stderr. `restore drill FAILED` may stay: a line with FAIL in front comes before it.
    """
    reviewed = json.loads(QUIET.read_text(encoding="utf-8"))
    addons = ROOT / "platform/addons"
    found = {
        path.relative_to(addons).as_posix(): sorted(own.quiet_rows(path))
        for path in own.scripts_of(ROOT)
    }
    assert {name: rows for name, rows in found.items() if rows} == reviewed
    late = {row for rows in reviewed.values() for row in rows if "FAIL" in row}
    assert late == {"restore drill FAILED"} <= own.LEFT_OUT


@pytest.mark.parametrize(
    "line", ['echo "no login"', "echo 'no login'", "printf 'no login\\n'", "echo no"]
)
def test_a_failure_that_loses_its_stderr_is_seen(tmp_path: Path, line: str) -> None:
    script = tmp_path / "a.sh"
    script.write_text(f"{line} >&2\n", encoding="utf-8")
    assert own.quiet_rows(script) == set()
    script.write_text(f"{line}\n", encoding="utf-8")
    assert len(own.quiet_rows(script)) == 1


def test_a_longer_row_stands_for_the_shorter_one(tmp_path: Path) -> None:
    folder = tmp_path / "platform/addons/one/files"
    folder.mkdir(parents=True)
    text = 'echo "the key is short" >&2\necho "the key is short; stop" >&2\n'
    (folder / "a.sh").write_text(text, encoding="utf-8")
    hidden = tmp_path / "platform/addons/status-page/files"
    hidden.mkdir(parents=True)
    (hidden / "b.sh").write_text('echo "not in prod" >&2\n', encoding="utf-8")
    assert own.rows_of(tmp_path) == ({("sentence", "the key is short*")}, set())
    (folder / "a.sh").write_text('echo "a=$1" >&2\n', encoding="utf-8")
    (folder / "b.py").write_text("raise ValueError(text)\n", encoding="utf-8")
    assert own.rows_of(tmp_path) == (
        {("script", "b.py")},
        {"a=*", "`ValueError(text)`"},
    )
