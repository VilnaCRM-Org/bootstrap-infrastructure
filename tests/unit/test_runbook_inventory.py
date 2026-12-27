"""Tests of scripts/runbook_inventory.py (issue 605), first on the repository itself."""

from __future__ import annotations

import runpy
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import runbook_inventory as ri  # noqa: E402

TODAY = date(2026, 12, 23)


def test_the_repository_has_no_finding() -> None:
    """Dead links, missing owners and unknown commands fail this test in CI."""
    findings, reports = ri.check(ROOT, date.max)
    assert findings == []
    assert any(report.startswith("Site loss: no live drill") for report in reports)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A small repository whose inventory is correct."""
    for folder in (ri.RUNBOOKS, "scripts", ".github/workflows"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "Makefile").write_text("probe: ## Probe.\nVALUE := 1\n")
    (tmp_path / "scripts/tool.py").touch()
    (tmp_path / ".github/workflows/drift.yml").touch()
    rows = [
        f"| {name} | [page](page.md#a-b-1) | `@owner` | 2026-12-01 | never |"
        for name in ri.REQUIRED
    ]
    index = "\n".join(["# Runbooks", "", ri.HEADER, "| --- |", *rows, "", "End."])
    (tmp_path / ri.INDEX).write_text(index)
    page = (
        "# A `B`\n\n## [A b](https://example.com)\n\n"
        "[top](#a-b) [web](https://example.com/x#y) `make probe` scripts/tool.py\n"
        "make sure\n"
        "see drift.yml and https://example.com/other.yml\n\n"
        "```bash\n# no heading [x](gone.md)\nmake probe HOST=a\n```\n"
    )
    (tmp_path / ri.RUNBOOKS / "page.md").write_text(page)
    return tmp_path


def change(repo: Path, name: str, old: str, new: str) -> None:
    path = repo / ri.RUNBOOKS / name
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new, 1))


def test_a_correct_repository(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert ri.check(repo, TODAY) == ([], [])
    assert ri.main(["--root", str(repo)]) == 0
    assert capsys.readouterr().out == "0 errors, 0 open\n"


@pytest.mark.parametrize(
    ("name", "old", "new", "finding"),
    [
        ("README.md", "| Node loss |", "| Other |", "Node loss: not in the inventory"),
        ("README.md", ri.HEADER, "| Runbook |", "Node loss: not in the inventory"),
        ("README.md", "`@owner`", "", "Node loss: no owner like `@login`"),
        ("README.md", "2026-12-01", "2027-01-01", "Node loss: 2027-01-01 is in the"),
        ("README.md", "2026-12-01", "soon", "Node loss: 'soon' is neither a date"),
        ("README.md", "[page](page.md#a-b-1)", "page", "Node loss: neither a link"),
        ("README.md", "page.md#a-b-1", "page.md#c", "README.md: dead anchor page.md#c"),
        ("page.md", "(#a-b)", "(gone.md)", "page.md: dead link gone.md"),
        ("page.md", "`make probe`", "`make gone`", "page.md: no Make target gone"),
        ("page.md", "scripts/tool.py", "scripts/no.py", "no script scripts/no.py"),
        ("page.md", "see drift.yml", "see no.yml", "page.md: no workflow no.yml"),
    ],
)
def test_each_mistake_is_found(
    repo: Path, name: str, old: str, new: str, finding: str
) -> None:
    change(repo, name, old, new)
    findings, _ = ri.check(repo, TODAY)
    assert any(finding in item for item in findings), findings


def test_a_page_outside_the_inventory_is_found(repo: Path) -> None:
    (repo / ri.RUNBOOKS / "new.md").write_text("# New\n")
    assert ri.check(repo, TODAY)[0] == ["new.md: not in the inventory"]
    change(repo, "README.md", "[page](page.md#a-b-1)", "not written: `new.md` of #1")
    assert ri.check(repo, TODAY)[0] == []


def test_what_was_never_tried_is_reported(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    change(repo, "README.md", "2026-12-01 | never", "never | never")
    change(repo, "README.md", "2026-12-01 | never", "never | 2026-12-02")
    change(repo, "README.md", "2026-12-01 | never", "soon | never")
    change(repo, "README.md", "[page](page.md#a-b-1)", "not written: later")
    monkeypatch.setattr(sys, "argv", ["x", "--root", str(repo)])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(ri.__file__, run_name="__main__")
    assert exit_info.value.code == 1
    out, err = capsys.readouterr()
    assert out.splitlines() == [
        "open: Node loss: not written: later",
        "open: etcd restore: no live drill, only in a lab, 2026-12-02",
        "1 errors, 2 open",
    ]
    assert "Sealing key custody and rotation: 'soon' is neither" in err
