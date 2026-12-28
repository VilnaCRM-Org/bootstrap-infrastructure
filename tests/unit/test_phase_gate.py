"""Unit tests of the phase gates (issue 307, S0.8 to S0.13)."""

from __future__ import annotations

import copy
import json
import shutil
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _stories as st  # noqa: E402
import contabo_cost_ledger as cost  # noqa: E402
import phase_gate as pg  # noqa: E402

FILES = (st.PLAN, st.REGISTER, pg.GATES, pg.MATRIX)


@pytest.fixture
def gate() -> pg.Gate:
    """Return the committed gate with data that a test may change."""
    loaded = pg.load()
    entries = dict(loaded.register.entries)
    register = replace(loaded.register, entries=entries)
    return replace(loaded, register=register, data=copy.deepcopy(loaded.data))


@pytest.fixture
def directory(tmp_path: Path) -> Path:
    """Return a copy of the committed files."""
    for name in FILES:
        shutil.copy(st.SPEC / name, tmp_path / name)
    return tmp_path


LINK = "https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/1"
SIGNATURE = f"The owner, 2027-06-01, {LINK}"


def finish(gate: pg.Gate) -> None:
    """Finish every story, record every item and sign everything."""
    for name, entry in gate.register.entries.items():
        state = entry.state if entry.closed else st.DONE
        gate.register.entries[name] = replace(entry, state=state, missing="")
    for phase in gate.data["phases"]:
        phase["signature"] = SIGNATURE
        for item in (*phase["entry"], *phase["exit"]):
            item["record"] = LINK
            if "window" in item:
                item["window"] |= {"from": "2027-01-01T00:00", "to": "2027-01-08T00:00"}
    for name in ("ledgerRecords", "adoption"):
        gate.data[name] = dict.fromkeys(gate.data[name], LINK)
    lost = [name for name in gate.register.entries if pg._lost(gate, name)]
    gate.data["dropRecords"] = dict.fromkeys(lost, LINK)
    gate.data.update({"paritySignature": SIGNATURE, "parityCheck": LINK})


def item_of(gate: pg.Gate, name: str) -> dict[str, Any]:
    """Return one item of the checklists."""
    phase = gate.phases[name.split("-")[0]]
    return next(item for item in phase["exit"] if item["id"] == name)


def set_state(gate: pg.Gate, name: str, state: str) -> None:
    """Change the state of one story."""
    entry = gate.register.entries[name]
    gate.register.entries[name] = replace(entry, state=state, missing="A port.")


def without_dropped_rows(gate: pg.Gate) -> pg.Gate:
    """Return the gate without the rows that rest on dropped stories."""
    dropped = pg.parity(gate)["dropped"]
    return replace(gate, rows=[row for row in gate.rows if row not in dropped])


def test_committed_pages_are_written_from_the_data(gate: pg.Gate) -> None:
    for name, text in (
        (pg.CHECKLISTS, pg.checklists(gate)),
        (pg.RECORDS, pg.records(gate)),
    ):
        assert (st.SPEC / name).read_text(encoding="utf-8") == text


def test_checklists_mark_the_dropped_stories(gate: pg.Gate) -> None:
    text = pg.checklists(gate)
    for name, mark in (("S36.33", True), ("S36.41", True), ("S36.43", False)):
        link = f"[{name}]({gate.register.entries[name].link})"
        assert link in text
        assert (f"{link} (dropped)" in text) is mark


def test_an_open_phase_is_blocked_and_names_what_is_missing(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert pg.main(["phase", "P1"]) == 1
    out = capsys.readouterr().out
    assert out.startswith("exit of P1: blocked, ")
    assert "- the exit of P0 has not passed: P0-X1, " in out
    assert "- P1-X11 A restore of an etcd snapshot works. no record" in out
    assert "- the owner has not signed the exit of P1" in out


def test_a_finished_phase_passes(gate: pg.Gate) -> None:
    finish(gate)
    done = without_dropped_rows(gate)
    for phase in done.phases:
        assert pg.exit_problems(done, phase) == []
    assert "State: **passed**." in pg.records(done)


@pytest.mark.parametrize("phase", ["P1", "P2", "P3", "P4", "P5"])
def test_a_phase_needs_the_exit_of_the_one_before(gate: pg.Gate, phase: str) -> None:
    finish(gate)
    before = gate.before(phase)
    assert before is not None
    gate = without_dropped_rows(gate)
    assert pg.entry_problems(gate, phase) == []
    gate.phases[before]["signature"] = ""
    found = pg.entry_problems(gate, phase)
    assert len(found) == 1
    assert found[0].startswith(f"the exit of {before} has not passed: signature; all ")


def test_the_start_of_a_phase_can_be_asked(capsys: pytest.CaptureFixture[str]) -> None:
    assert pg.main(["phase", "P0", "--entry"]) == 0
    assert capsys.readouterr().out == "start of P0: free\n"


def test_an_open_p0_item_blocks_p1_but_never_the_website_milestone(
    gate: pg.Gate, capsys: pytest.CaptureFixture[str]
) -> None:
    finish(gate)
    assert pg.story_problems(gate, "S5.1") == []
    set_state(gate, "S39.5", st.WAITING)
    assert pg.story_problems(gate, "S5.1") == ["P0 item S39.5 is not started: A port."]
    assert pg.main(["story", "S19.6"]) == 0
    assert pg.main(["story", "S8.8"]) == 0
    assert capsys.readouterr().out == "S19.6: free\nS8.8: free\n"
    assert pg.main(["story", "S18.6"]) == 1


def test_an_unsigned_p0_exit_blocks_p1(gate: pg.Gate) -> None:
    finish(gate)
    gate.phases["P0"]["signature"] = ""
    assert pg.story_problems(gate, "S5.1") == [
        "the exit of P0 has not passed: signature; all 1 points: phase_gate.py phase P0"
    ]


def test_a_later_story_waits_for_its_phase_and_the_roadmap_for_nothing(
    gate: pg.Gate,
) -> None:
    assert (
        "the exit of P2 has not passed: P2-X1" in pg.story_problems(gate, "S14.13")[0]
    )
    assert pg.story_problems(gate, "S35.1") == []


def test_an_unknown_story_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    assert pg.main(["story", "S99.1"]) == 2
    assert "S99.1 is not in epics.md" in capsys.readouterr().err


def test_the_p2_exit_names_a_repository_without_the_owner_principles(
    gate: pg.Gate,
) -> None:
    finish(gate)
    gate.data["adoption"]["crm"] = ""
    assert pg.exit_problems(gate, "P2") == ["crm has not recorded the owner principles"]


def test_the_parity_stories_of_a_phase_belong_to_its_exit(gate: pg.Gate) -> None:
    names = pg.phase_stories(gate, "P1")
    own = {s.id for s in gate.plan.values() if s.epic == "E36" and s.phase == "P1"}
    assert own
    assert own <= set(names)
    assert "S0.9" not in names


def test_the_cost_ledger_is_checked_at_its_phases(
    gate: pg.Gate, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    finish(gate)
    gate.data["ledgerRecords"]["P1"] = ""
    record = "cost ledger: no record of the check with measured memory figures"
    assert pg.ledger_problems(gate, "P1") == [record]
    assert pg.ledger_problems(gate, "P2") == []
    ledger = json.loads(
        (cost.CLUSTERS / "cost-ledger.json").read_text(encoding="utf-8")
    )
    (tmp_path / "cost-ledger.json").write_text(json.dumps(ledger | {"capUsd": 90}))
    monkeypatch.setattr(cost, "CLUSTERS", tmp_path)
    found = pg.ledger_problems(gate, "P5")
    assert len(found) == 2
    assert all("is over 90 USD a month" in line for line in found)


def test_every_row_of_the_matrix_is_read_once(gate: pg.Gate) -> None:
    names = [row.id for row in gate.rows]
    assert len(names) == len(set(names)) > 200
    text = (st.SPEC / pg.MATRIX).read_text(encoding="utf-8")
    assert all(f"| {name} " in text for name in names)


def test_a_dropped_story_needs_a_record_in_its_place(gate: pg.Gate) -> None:
    finish(gate)
    item = item_of(gate, "P0-X3")
    item["record"] = None
    assert pg.item_problems(gate, item) == []
    set_state(gate, "S26.5", st.DROPPED)
    assert pg.item_problems(gate, item) == [
        "P0-X3 The edge is chosen. S26.5 was dropped, but no decision is linked "
        "in dropRecords",
        "P0-X3 The edge is chosen. S26.5 was dropped, so a record is needed",
    ]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"to": ""}, "the window has no start or no end"),
        ({"to": "2027-01-03T23:00"}, "the window is shorter than 72 hours"),
        ({"breaches": ["2027-01-02T10:00 Argo CD"]}, "the window has a breach"),
    ],
)
def test_the_72_hours_must_be_whole(
    gate: pg.Gate, change: dict[str, object], message: str
) -> None:
    finish(gate)
    item = item_of(gate, "P1-X3")
    item["window"] |= {"to": "2027-01-04T00:00"}
    assert pg.item_problems(gate, item) == []
    item["window"] |= change
    found = pg.item_problems(gate, item)
    assert len(found) == 1
    assert message in found[0]


def test_a_breach_before_the_window_stays_in_the_list(gate: pg.Gate) -> None:
    finish(gate)
    item = item_of(gate, "P1-X3")
    item["window"]["breaches"] = ["2026-12-31T10:00 Argo CD"]
    assert pg.item_problems(gate, item) == []


def test_a_dropped_story_of_a_phase_needs_its_decision(gate: pg.Gate) -> None:
    finish(gate)
    assert pg.exit_problems(gate, "P4") == []
    set_state(gate, "S36.20", st.DROPPED)
    assert pg.exit_problems(gate, "P4") == [
        "S36.20 was dropped, but no decision is linked in dropRecords"
    ]
    gate.data["dropRecords"]["S36.20"] = LINK
    assert pg.exit_problems(gate, "P4") == []


def test_no_gate_waits_for_a_story_that_waits_for_it(gate: pg.Gate) -> None:
    order = [*gate.phases, "roadmap"]
    for name, phase in gate.phases.items():
        place = order.index(name)
        exits = [*pg.phase_stories(gate, name), *stories_of(phase["exit"])]
        assert all(order.index(gate.plan[n].phase) <= place for n in exits)
        entries = stories_of(phase["entry"])
        assert all(order.index(gate.plan[n].phase) < place for n in entries)


def test_a_story_that_does_an_item_of_a_gate_is_free(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert pg.main(["story", "S1.13"]) == 0
    assert pg.main(["story", "S15.1"]) == 0
    assert capsys.readouterr().out == "S1.13: free\nS15.1: free\n"


def stories_of(items: list[dict[str, Any]]) -> list[str]:
    """Return every story that these items name."""
    return [name for item in items for name in item["stories"]]


def test_the_observation_window_of_p4_is_seven_days(gate: pg.Gate) -> None:
    assert item_of(gate, "P4-X2")["window"]["hours"] == 7 * 24


def matrix(section: str, verdict: str, stories: str) -> list[pg.Row]:
    """Return the only row of a small matrix."""
    line = f"| PM-1 | A \\| B | before | {verdict} | {stories} |"
    return pg.parse_matrix(f"| PM-9 | x |\n### {section}. Rows\n{line}\n## End\n{line}")


@pytest.mark.parametrize(
    ("verdict", "stories", "state"),
    [
        ("parity", "S7.1", "closed"),
        ("parity", "S7.1, S9.5", "closed"),
        ("parity", "S9.5", "dropped"),
        ("parity", "S7.1, S5.4", "waiting"),
        ("parity", "S99.1", "waiting"),
        ("parity", "existing plan", "without a story"),
        ("accepted exception", "S7.1", "exception"),
    ],
)
def test_the_state_of_a_row_follows_its_stories(
    gate: pg.Gate, verdict: str, stories: str, state: str
) -> None:
    rows = matrix("1", verdict, stories)
    assert [row.capability for row in rows] == ["A \\| B"]
    assert pg.row_state(gate, rows[0]) == state


@pytest.mark.parametrize(
    ("section", "verdict", "stories", "message"),
    [
        ("13", "new", "S7.1", "PM-1 has no merged story of E37 or E39"),
        ("13", "new", "S37.1", ""),
        ("1", "missing, fixed by S9.5", "S9.5", "PM-1 rests on dropped stories"),
        ("1", "weaker", "FR-1", "PM-1 is weaker and has no story"),
        ("1", "better", "FR-1", ""),
        ("1", "weaker; residual accepted exception", "S5.4", "PM-1 waits for S5.4"),
        ("1", "accepted exception (S0.13)", "S0.13", ""),
    ],
)
def test_the_sign_off_names_what_a_row_needs(
    gate: pg.Gate, section: str, verdict: str, stories: str, message: str
) -> None:
    finish(gate)
    for name in ("S5.4", "S0.13"):
        set_state(gate, name, st.WAITING)
    found = pg.parity_problems(replace(gate, rows=matrix(section, verdict, stories)))
    assert len(found) == (1 if message else 0)
    assert message in "".join(found)


def test_rows_without_a_story_need_one_record(gate: pg.Gate) -> None:
    finish(gate)
    gate.data["parityCheck"] = ""
    found = pg.parity_problems(replace(gate, rows=matrix("1", "parity", "FR-1")))
    assert found == ["parity: no record of the check of 1 rows without a story"]


@pytest.mark.parametrize(
    ("section", "verdict", "story", "count"),
    [
        ("1", "weaker, fixed by S36.12; residual accepted exception", "S36.12", 1),
        ("1", "missing, fixed by S7.1, S36.12", "S7.1, S36.12", 1),
        ("1", "accepted exception (S0.13)", "S36.12", 0),
        ("13", "new", "S37.14", 2),
    ],
)
def test_a_lost_fix_needs_a_line_in_the_exceptions(
    gate: pg.Gate, section: str, verdict: str, story: str, count: int
) -> None:
    finish(gate)
    for name in ("S36.12", "S37.14"):
        set_state(gate, name, st.DROPPED)
    small = replace(gate, rows=matrix(section, verdict, story))
    assert len(pg.parity_problems(small)) == count
    small.data["parityExceptions"]["PM-1"] = LINK
    assert pg.parity_problems(small) == []


def test_parity_waits_for_the_signature(capsys: pytest.CaptureFixture[str]) -> None:
    assert pg.main(["parity"]) == 1
    assert "the owner has not signed the 23 exceptions" in capsys.readouterr().out


def test_write_makes_both_pages(directory: Path) -> None:
    assert pg.main(["--directory", str(directory), "write"]) == 0
    for name in (pg.CHECKLISTS, pg.RECORDS):
        assert (directory / name).read_bytes() == (st.SPEC / name).read_bytes()


def refused(directory: Path, text: str, capsys: pytest.CaptureFixture[str]) -> str:
    """Return the message of the gate for this gate data."""
    (directory / pg.GATES).write_text(text, encoding="utf-8")
    assert pg.main(["--directory", str(directory), "parity"]) == 2
    return capsys.readouterr().err


def test_unusable_gate_data_is_refused(
    directory: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = (directory / pg.GATES).read_text(encoding="utf-8")
    assert "cannot be read" in refused(directory, "{", capsys)
    data: dict[str, Any] = json.loads(text)
    data["p0Items"].append("S99.1")
    message = refused(directory, json.dumps(data), capsys)
    assert "names S99.1, not in epics.md" in message
    data = json.loads(text)
    del data["phases"][0]["ledger"]
    message = refused(directory, json.dumps(data), capsys)
    assert "P0 has unknown or missing fields" in message
    data = json.loads(text)
    window = next(i["window"] for i in data["phases"][1]["exit"] if "window" in i)
    window |= {"from": "Monday", "to": "Friday"}
    assert "cannot be read" in refused(directory, json.dumps(data), capsys)


@pytest.mark.parametrize("record", [" ", "FAILED: gap on day 2", False])
def test_a_record_must_be_a_link(
    directory: Path, capsys: pytest.CaptureFixture[str], record: object
) -> None:
    data = json.loads((directory / pg.GATES).read_text(encoding="utf-8"))
    data["phases"][1]["exit"][0]["record"] = record
    data["phases"][1]["exit"][2]["record"] = None
    data["adoption"]["crm"] = data["ledgerRecords"]["P1"] = "yes"
    data["phases"][0]["signature"] = data["paritySignature"] = "ok"
    message = refused(directory, json.dumps(data), capsys)
    for text in (
        "P1-X3 has no story, so it needs a record",
        "the record of P1-X1 is not a link",
        "the record of crm is not a link",
        "the record of ledger P1 is not a link",
        "the signature of P0 is not 'name, date, link'",
        "the signature of parity is not",
    ):
        assert text in message


def test_a_date_in_the_future_proves_nothing(
    directory: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    data = json.loads((directory / pg.GATES).read_text(encoding="utf-8"))
    data["phases"][0]["signature"] = SIGNATURE
    window = next(i["window"] for i in data["phases"][1]["exit"] if "window" in i)
    window |= {"from": "2027-05-01T00:00", "to": "2027-05-04T00:00"}
    monkeypatch.setattr(pg, "_now", lambda: datetime(2027, 5, 3, 23))
    message = refused(directory, json.dumps(data), capsys)
    assert "2027-05-04 00:00:00 is in the future" in message
    assert "2027-06-01 00:00:00 is in the future" in message
    data["phases"][0]["signature"] = f"The owner, 2027-99-99, {LINK}"
    assert "cannot be read" in refused(directory, json.dumps(data), capsys)


def test_now_is_the_real_time() -> None:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    assert timedelta(0) <= pg._now() - now < timedelta(minutes=1)


def test_names_that_do_not_exist_are_refused(
    directory: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = json.loads((directory / pg.GATES).read_text(encoding="utf-8"))
    data["parityExceptions"]["PM-999"] = data["dropRecords"]["S99.1"] = LINK
    message = refused(directory, json.dumps(data), capsys)
    assert "names PM-999, not in" in message
    assert "names S99.1, not in" in message
    window = next(i["window"] for i in data["phases"][1]["exit"] if "window" in i)
    window |= {"from": "2026-01-01", "to": "2026-01-05", "breaches": [""]}
    assert "cannot be read" in refused(directory, json.dumps(data), capsys)


def test_every_repository_of_the_owner_principles_is_asked(gate: pg.Gate) -> None:
    services = {"website", "crm", "user-service", "core-service"}
    assert services < gate.data["adoption"].keys()
    assert len(gate.data["adoption"]) == 8


def test_a_signing_story_that_fixes_a_row_keeps_it_open(gate: pg.Gate) -> None:
    rows = matrix("1", "weaker, fixed by S36.44", "S36.44")
    small = replace(gate, rows=rows)
    assert pg.row_state(small, rows[0]) == "waiting"
    assert "parity: PM-1 waits for S36.44" in pg.parity_problems(small)
