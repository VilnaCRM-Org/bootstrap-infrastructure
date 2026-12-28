"""Tests of the age and the order of k3s upgrades (S4.5, FR-9)."""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import k3s_upgrades as ku  # noqa: E402

TODAY = date(2027, 3, 1)
MINORS = {"1.35": date(2026, 1, 1), "1.36": date(2027, 2, 1)}
SNAPSHOT = "pre-upgrade-main-1-1769212800"


DONE = {"start": date(2027, 1, 24), "snapshot": SNAPSHOT, "done": date(2027, 1, 25)}

NEXT = {"start": DONE["done"], "snapshot": SNAPSHOT}


def entry(version: str = "v1.35.8+k3s1", **parts: Any) -> dict[str, Any]:
    good = {
        "test": {"done": date(2027, 1, 10)},
        "prod": {"start": date(2027, 1, 24), "snapshot": SNAPSHOT},
    }
    return {"version": version, **good, **parts}


def repo(
    tmp_path: Path, *upgrades: Any, pin: str = "v1.35.8+k3s1", **more: Any
) -> Path:
    for rel in (ku.PIN, ku.RECORD):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps({"version": pin, "url": "u", "sha256": "s"})
    (tmp_path / ku.PIN).write_text(text, encoding="utf-8")
    record = {"checked": TODAY, "minors": MINORS, "upgrades": list(upgrades)}
    record |= {"start": "v1.34.13+k3s1" if upgrades else pin, **more}
    (tmp_path / ku.RECORD).write_text(yaml.safe_dump(record), encoding="utf-8")
    return tmp_path


def test_the_files_of_this_repository_are_well_formed_and_in_order() -> None:
    state = ku.load(ROOT)
    assert ku.order_problems(state, state.checked) == []
    assert state.pin[0] in state.minors


def test_a_current_pin_and_a_good_upgrade_pass(tmp_path: Path) -> None:
    assert ku.check(repo(tmp_path, entry()), TODAY) == []


def test_a_minor_may_wait_90_days_and_not_one_more(tmp_path: Path) -> None:
    root = repo(tmp_path, checked=date(2027, 5, 1))
    assert ku.check(root, date(2027, 5, 2)) == []
    found = ku.check(root, date(2027, 5, 3))
    assert found == [
        "KU002 Kubernetes 1.36 has been out for 91 days and the pin is 1.35:"
        " 1 upgrade(s), one minor at a time"
    ]


def test_the_list_of_minors_must_be_fresh_and_name_the_pin(tmp_path: Path) -> None:
    old = ku.check(repo(tmp_path, checked=date(2026, 11, 30)), TODAY)
    assert len(old) == 1 and "last checked on 2026-11-30" in old[0]
    future = ku.check(repo(tmp_path, checked=date(2027, 3, 2)), TODAY)
    assert future == ["KU003 checked is in the future"]
    pin = "v1.40.1+k3s1"
    unknown = ku.check(repo(tmp_path, pin=pin, start=pin), TODAY)
    assert unknown == ["KU003 minors does not name the pinned 1.40"]


@pytest.mark.parametrize(
    ("second", "message"),
    [
        ("v1.35.8+k3s1", "must be newer than v1.35.8+k3s1"),
        ("v1.34.9+k3s1", "must be newer than v1.35.8+k3s1"),
        ("v1.37.1+k3s1", "skips a minor after v1.35.8+k3s1"),
    ],
)
def test_upgrades_go_one_minor_at_a_time(
    tmp_path: Path, second: str, message: str
) -> None:
    found = ku.check(repo(tmp_path, entry(), entry(second)), TODAY)
    # Test and prod both ran it, so both broke the order.
    assert found == [f"KU004 {second} {message}", f"KU004 {second} prod {message}"]


def test_prod_runs_every_minor_too(tmp_path: Path) -> None:
    """Prod may not jump over a minor that only test has run."""
    second = "v1.36.4+k3s1"
    waiting = repo(tmp_path, entry(prod={}), entry(second, prod={}))
    message = "prod skips a minor after v1.34.13+k3s1"
    assert ku.check(waiting, TODAY) == []
    assert ku.may_start(waiting, second, TODAY) == message
    jumped = repo(tmp_path, entry(prod={}), entry(second))
    assert ku.check(jumped, TODAY) == [f"KU004 {second} {message}"]


def test_the_first_upgrade_starts_from_what_runs(tmp_path: Path) -> None:
    first = "v1.36.4+k3s1"
    root = repo(tmp_path, entry(first, prod={}), pin=first)
    message = f"KU004 {first} skips a minor after v1.34.13+k3s1"
    assert ku.check(root, TODAY) == [message]
    assert ku.may_start(root, first, TODAY) == message
    unrecorded = ku.check(repo(tmp_path, start="v1.34.13+k3s1"), TODAY)
    assert unrecorded == [f"KU004 {ku.RECORD} has no entry for the pinned version"]


def test_prod_gets_the_versions_in_their_order(tmp_path: Path) -> None:
    late = {"start": date(2027, 1, 28), "snapshot": SNAPSHOT}
    root = repo(tmp_path, entry(prod=late), entry("v1.36.4+k3s1"))
    assert ku.check(root, TODAY) == [
        "KU004 v1.36.4+k3s1 prod would get it before v1.35.8+k3s1"
    ]


def test_the_next_minor_or_patch_passes(tmp_path: Path) -> None:
    second = entry("v1.35.9+k3s1", prod={**DONE, "start": DONE["done"]})
    more = [entry(prod=DONE), second, entry("v1.36.1+k3s1", prod=second["prod"])]
    assert ku.check(repo(tmp_path, *more), TODAY) == []


@pytest.mark.parametrize("prod", [{}, {"done": date(2027, 1, 26)}])
def test_prod_finishes_one_version_before_the_next(
    tmp_path: Path, prod: dict[str, Any]
) -> None:
    first = entry(prod={**DONE, "done": None, **prod} if prod else entry()["prod"])
    second = entry("v1.36.1+k3s1", prod=DONE)
    root = repo(tmp_path, first, second)
    assert ku.check(root, TODAY) == [
        "KU004 v1.36.1+k3s1 prod must first be done with v1.35.8+k3s1"
    ]
    assert ku.running(root, "v1.34.13+k3s1", TODAY) == "v1.34.13+k3s1"


def test_a_finished_version_cannot_start_again(tmp_path: Path) -> None:
    """After a way back an old prod.done would let a newer server join."""
    root = repo(tmp_path, entry(prod=DONE))
    assert "take prod.done out" in ku.may_start(root, "v1.35.8+k3s1", TODAY)


@pytest.mark.parametrize(
    ("parts", "message"),
    [
        ({"test": {}}, "test has not run it yet"),
        ({"test": {"done": date(2027, 1, 11)}}, "prod may start on 2027-01-25"),
        ({"prod": {"start": date(2027, 1, 24)}}, "must name the etcd snapshot"),
        ({"prod": {"start": date(2027, 1, 24), "snapshot": "x"}}, "must name the etcd"),
    ],
)
def test_prod_needs_two_weeks_in_test_and_a_snapshot(
    tmp_path: Path, parts: dict[str, Any], message: str
) -> None:
    root = repo(tmp_path, entry(**parts))
    found = ku.check(root, TODAY)
    assert len(found) == 1 and found[0].startswith("KU005") and message in found[0]
    assert ku.may_start(root, "v1.35.8+k3s1", TODAY) == found[0]


def test_a_day_in_the_future_is_refused(tmp_path: Path) -> None:
    root = repo(tmp_path, entry(test={"done": date(2027, 3, 2)}, prod={}))
    assert ku.check(root, TODAY) == ["KU004 v1.35.8+k3s1 has a day in the future"]


def test_a_server_runs_what_prod_is_done_with(tmp_path: Path) -> None:
    old, new, newer = "v1.34.13+k3s1", "v1.35.8+k3s1", "v1.36.1+k3s1"
    root = repo(
        tmp_path,
        entry(prod=DONE),
        entry(newer, prod=NEXT),
    )
    assert ku.check(root, TODAY) == []
    # The next upgrade has only started, so some servers may still have the old version.
    assert ku.running(root, old, TODAY) == new
    # A server that was reinstalled later reports a newer version itself.
    assert ku.running(root, newer, TODAY) == newer
    # A day in the future is no fact.
    assert ku.running(root, old, date(2027, 1, 24)) == old
    assert ku.running(root, "unknown", TODAY) == "unknown"
    assert ku.running(repo(tmp_path, entry()), old, TODAY) == old


def test_a_broken_record_says_nothing_about_a_server(tmp_path: Path) -> None:
    old = "v1.34.13+k3s1"
    assert ku.running(tmp_path, old, TODAY) == old
    assert ku.running(repo(tmp_path, entry(test={}, prod=DONE)), old, TODAY) == old


def test_prod_is_not_done_before_it_starts(tmp_path: Path) -> None:
    early = {**DONE, "done": date(2027, 1, 23)}
    found = ku.check(repo(tmp_path, entry(prod=early)), TODAY)
    assert found == ["KU005 v1.35.8+k3s1: prod.done is before prod.start"]
    late = {**DONE, "done": date(2027, 3, 2)}
    found = ku.check(repo(tmp_path, entry(prod=late)), TODAY)
    assert found == ["KU004 v1.35.8+k3s1 has a day in the future"]


def test_prod_may_start_only_after_the_wait(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    waiting = entry(prod={})
    root = repo(tmp_path, waiting)
    command = ["--root", str(root), "may-start", "--version", "v1.35.8+k3s1"]
    assert ku.main(command, date(2027, 1, 23)) == 1
    assert "prod may start on 2027-01-24" in capsys.readouterr().out
    assert ku.main(command, TODAY) == 1
    assert "must name the etcd snapshot" in capsys.readouterr().out
    repo(tmp_path, entry())
    assert ku.main(command, TODAY) == 0
    assert "has no entry" in ku.may_start(root, "v1.36.1+k3s1", TODAY)
    assert "is not a version" in ku.may_start(root, "1.36", TODAY)


@pytest.mark.parametrize(
    ("more", "message"),
    [
        ({"extra": 1}, "may only have the keys"),
        ({"minors": {}}, "minors must name a version"),
        ({"minors": {1.35: TODAY}}, "must be a text"),
        ({"minors": {"1.35": "soon"}}, "minors.1.35 must be a date"),
        ({"checked": "today"}, "checked must be a date"),
        ({"upgrades": {}}, "upgrades must be a list"),
        ({"upgrades": ["v1"]}, "upgrades[0] may only have the keys"),
        ({"upgrades": [entry("latest")]}, "'latest' is not a version"),
        ({"upgrades": [entry(test={"day": TODAY})]}, "upgrades[0].test may only"),
        (
            {"upgrades": [entry(prod={"start": TODAY, "snapshot": 7})]},
            "snapshot must be the name",
        ),
    ],
)
def test_another_shape_is_refused(
    tmp_path: Path, more: dict[str, Any], message: str
) -> None:
    found = ku.check(repo(tmp_path, **more), TODAY)
    assert len(found) == 1 and found[0].startswith("KU001") and message in found[0]


def test_a_missing_file_is_a_problem(tmp_path: Path) -> None:
    assert ku.check(tmp_path, TODAY)[0].startswith("KU001 FileNotFoundError")


def test_a_warning_covers_the_age_and_nothing_else(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    late = date(2027, 5, 3)
    root = repo(tmp_path, checked=late)
    assert ku.main(["--root", str(root), "check"], late) == 1
    assert ku.main(["--root", str(root), "check", "--warn"], late) == 0
    assert "::warning::KU002" in capsys.readouterr().err
    repo(tmp_path, entry(test={}))
    assert ku.main(["--root", str(root), "check", "--warn"], TODAY) == 1
    repo(tmp_path)
    assert ku.main(["--root", str(root), "check"], TODAY) == 0
    assert ku.main(["--root", str(root), "check", "--warn"]) in {0, 1}
