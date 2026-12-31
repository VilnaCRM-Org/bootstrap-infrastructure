"""The sentences of our own scripts reach the list without a value."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from test_platform_tree_support import ROOT

# isort: split
# The import above puts `scripts` on the path.
import platform_log_names as names
import platform_log_own as own

SOURCE = '''
import sys

class CopyError(Exception):
    """An error of ours."""

class NothingToDoError(Exception):
    """No failure."""

class Helper(Base):
    """No exception."""

def work(name, code, good):
    if code:
        raise CopyError(f"{name} {code}: status {code} at once")
    failure = module.CopyError("the store is full; delete something")
    raise NothingToDoError("the work is done")
    raise ValueError("an error of Python")
    raise CopyError(name)
    raise CopyError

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
"""


def test_a_python_file_gives_its_failures_as_templates() -> None:
    tree = ast.parse(SOURCE)
    ours = own.exceptions_of(tree)
    assert ours == {"CopyError", "NothingToDoError"}
    rows = {row for row in own.python_rows(tree, ours) if own.usable(row[1])}
    assert rows == {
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
    }


@pytest.mark.parametrize(
    "text", ["*", "*: *", "a: *", "the id 12345", 'a "quote"', "key=value", "a\nline"]
)
def test_a_text_that_says_nothing_or_holds_a_value_is_no_row(text: str) -> None:
    assert not own.usable(text)


def test_the_list_holds_what_the_scripts_say_now() -> None:
    """After a change of a script: ``make platform-log-names-own``, then read it."""
    assert names.LIST.read_text(encoding="utf-8") == names.kept(names.LIST)


def test_no_script_is_forgotten(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = own.rows_of(ROOT)
    said = {text for kind, text in rows if kind in {"sentence", "reason"}}
    # What the failed run of 2026-12-31 could have said.
    assert {"error: *", "* failed with HTTP *", "* failed: *"} <= said
    assert {"error: the run broke (*)", "tls-copy: *", "standby-repair: *"} <= said
    assert ("script", "backup_copy.py") in rows
    assert ("exception", "R2Error") in rows
    # A row that is left out is still said, so the list of them does not grow old.
    monkeypatch.setattr(own, "LEFT_OUT", frozenset())
    everything = {text for _, text in own.rows_of(ROOT)}
    left_out = _left_out()
    assert left_out and left_out <= everything
    assert not left_out & said


def _left_out() -> set[str]:
    source = Path(own.__file__).read_text(encoding="utf-8")
    ((block),) = re.findall(r"^LEFT_OUT = frozenset\((.*?)^\)", source, re.M | re.S)
    return set(ast.literal_eval(block.strip()))


def test_a_longer_row_stands_for_the_shorter_one(tmp_path: Path) -> None:
    folder = tmp_path / "platform/addons/one/files"
    folder.mkdir(parents=True)
    text = 'echo "the key is short" >&2\necho "the key is short; stop" >&2\n'
    (folder / "a.sh").write_text(text, encoding="utf-8")
    hidden = tmp_path / "platform/addons/status-page/files"
    hidden.mkdir(parents=True)
    (hidden / "b.sh").write_text('echo "not in prod" >&2\n', encoding="utf-8")
    assert own.rows_of(tmp_path) == {("sentence", "the key is short*")}
