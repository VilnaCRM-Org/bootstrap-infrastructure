"""Tests of the register of old ids (S39.1)."""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
ids = importlib.import_module("superseded_ids")

PRD = """| ID | Requirement |
| --- | --- |
| FR-1 | A page is served |
| FR-2 | **Superseded.** The old zone is copied |
| FR-3 | Superseded in part: only the first half counts |
"""
ARCHITECTURE = """## ADR-1 One old server (superseded by ADR-2)
### ADR-2 Three servers
| **R1** | **Superseded.** A lost zone |
| R2 | A lost node |
| OQ-D1 | List of services: decided; superseded by the greenfield decision |
| D1 | Which parts? | **Decided on 2026-12-07; superseded on 2026-12-12.** None |
"""
KEPT = {
    "prd.md": {"FR-2": "The old zone is copied"},
    "architecture.md": {
        "ADR-1": "One old server",
        "R1": "A lost zone",
        "OQ-D1": "List of services",
        "D1": "Which parts?",
    },
    "epics.md": {"S1.2": "Move the zone"},
}
EPICS = """### S1.1 Buy a server
### S1.2 Move the zone (superseded (see S1.3))
### S1.3a Create the zone
### S1.3b Fill the zone (superseded in part)
"""


def plan(root: Path, **changes: str) -> Path:
    """Write a small plan; ``changes`` replaces whole documents by their stem."""
    texts = {"prd": PRD, "architecture": ARCHITECTURE, "epics": EPICS, **changes}
    (root / ids.SPECS).mkdir(parents=True)
    for name in ids.DOCUMENTS:
        text = texts.get(Path(name).stem, "")
        (root / ids.SPECS / name).write_text(text, encoding="utf-8")
    path = root / ids.REGISTER
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(KEPT), encoding="utf-8")
    return root


def findings(root: Path) -> list[str]:
    register = json.loads((root / ids.REGISTER).read_text(encoding="utf-8"))
    return list(ids.problems(root, register))


def test_the_plan_of_this_repository_keeps_its_ids(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert ids.main(["check", "--root", str(ROOT)]) == 0
    assert capsys.readouterr().out.endswith(" ids kept, 0 findings\n")


def test_each_way_to_mark_an_id_is_read(tmp_path: Path) -> None:
    assert findings(plan(tmp_path)) == []


def test_a_part_of_a_story_is_still_alive() -> None:
    marks = {name: texts[0][1] for name, texts in ids.read_ids(EPICS + PRD).items()}
    assert [name for name, mark in marks.items() if mark] == ["S1.2", "FR-2"]


@pytest.mark.parametrize(
    ("old", "new", "found"),
    [
        (
            "| FR-2 | **Superseded.** The old zone is copied |\n",
            "",
            [
                "prd.md: FR-2 is gone; an id stays, marked as superseded",
                "FR-2 is defined in no document; an id is never deleted",
            ],
        ),
        (
            "**Superseded.** The old zone is copied",
            "A new idea",
            [
                "prd.md: FR-2 is not marked superseded any more;"
                " a new idea needs a new id"
            ],
        ),
        (
            "The old zone is copied",
            "Another one",
            [
                "prd.md: FR-2 does not say 'The old zone is copied' any more;"
                " was it renumbered?"
            ],
        ),
        (
            "A page is served",
            "Superseded: a page is served",
            [
                "prd.md: FR-1 is superseded;"
                " add it to docs/registers/superseded-ids.json"
            ],
        ),
    ],
)
def test_a_lost_or_changed_id_is_a_finding(
    tmp_path: Path, old: str, new: str, found: list[str]
) -> None:
    assert findings(plan(tmp_path, prd=PRD.replace(old, new))) == found


def test_an_id_that_leaves_with_its_entry_leaves_a_gap(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    line = "| FR-2 | **Superseded.** The old zone is copied |\n"
    root = plan(tmp_path, prd=PRD.replace(line, ""))
    kept = {**KEPT, "prd.md": {}}
    (root / ids.REGISTER).write_text(json.dumps(kept), encoding="utf-8")
    assert ids.main(["check", "--root", str(root)]) == 1
    output = capsys.readouterr()
    assert (
        output.err == "error: FR-2 is defined in no document; an id is never deleted\n"
    )
    assert output.out == "5 ids kept, 1 findings\n"


def test_an_old_id_has_no_second_living_text(tmp_path: Path) -> None:
    epics = EPICS + "### S1.2 Something new\n"
    # The PRD repeats a requirement in the table of the epics, without the mark.
    prd = PRD + "| FR-2 | Zones | E3, E11 | bootstrap |\n"
    assert findings(plan(tmp_path / "story", epics=epics, prd=prd)) == [
        "epics.md: S1.2 is there a second time without the mark; use a new id"
    ]
    risk = ARCHITECTURE + "| R1 | A new risk | E3 | High |\n"
    assert findings(plan(tmp_path / "risk", architecture=risk)) == [
        "architecture.md: R1 is there a second time without the mark; use a new id"
    ]
    prd += "| FR-2 | A new requirement | Test |\n"
    assert findings(plan(tmp_path / "row", prd=prd)) == [
        "prd.md: FR-2 is there a second time without the mark; use a new id"
    ]


def test_a_row_of_the_second_table_defines_nothing(tmp_path: Path) -> None:
    prd = PRD.replace("| FR-1 | A page is served |\n", "")
    prd += "| FR-1 | Pages | E2 | web |\n"
    epics = EPICS + "| FR-1 | Pages | E2 | S1.1 |\n"
    assert findings(plan(tmp_path, prd=prd, epics=epics)) == [
        "FR-1 is defined in no document; an id is never deleted"
    ]


def test_an_entry_never_leaves_the_register(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    line = (
        "| OQ-D1 | List of services: decided; superseded by the greenfield decision |\n"
    )
    root = plan(tmp_path, architecture=ARCHITECTURE.replace(line, ""))
    base = tmp_path / "base.json"
    base.write_text(json.dumps(KEPT), encoding="utf-8")
    register = json.loads(json.dumps(KEPT))
    del register["architecture.md"]["OQ-D1"]
    register["architecture.md"]["R1"] = "A lost"
    (root / ids.REGISTER).write_text(json.dumps(register), encoding="utf-8")
    command = ["check", "--root", str(root)]
    assert ids.main(command) == 0
    assert ids.main([*command, "--base", str(base)]) == 1
    assert capsys.readouterr().err == (
        "error: docs/registers/superseded-ids.json: architecture.md: OQ-D1 left the"
        " register\n"
        "error: docs/registers/superseded-ids.json: architecture.md: R1 has other words"
        " than before\n"
    )


def test_an_entry_needs_words_and_a_document_of_the_plan(tmp_path: Path) -> None:
    root = plan(tmp_path)
    kept = {**KEPT, "prd.md": {"FR-2": ""}, "other.md": {}}
    (root / ids.REGISTER).write_text(json.dumps(kept), encoding="utf-8")
    other, words = findings(root)
    assert other.endswith("other.md is no document of the plan")
    assert "FR-2 does not say ''" in words


def test_the_list_is_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert ids.main(["list", "--root", str(plan(tmp_path))]) == 0
    assert "epics.md: S1.2: Move the zone\n" in capsys.readouterr().out
