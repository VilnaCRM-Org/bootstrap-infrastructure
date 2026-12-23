"""Unit tests of the monthly cost ledger (issues 649 and 651)."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import contabo_cost_ledger as cost  # noqa: E402


@pytest.fixture
def directory(tmp_path: Path) -> Path:
    """Return a copy of the stack files and of the committed ledger."""
    for name in ("cost-ledger.json", "Pulumi.main.yaml", "Pulumi.rehearsal.yaml"):
        shutil.copy(cost.CLUSTERS / name, tmp_path / name)
    return tmp_path


def test_committed_ledger_is_under_the_cap(capsys: pytest.CaptureFixture[str]) -> None:
    assert cost.main([]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "monthly term, as ordered: 86.86 EUR, 93.22 USD of 125 USD, ok",
        "12-month term: 76.78 EUR, 82.40 USD of 125 USD, ok",
        "monthly term at the worst exchange rate: 86.86 EUR, 112.91 USD of 125 USD, ok",
        "price source: Contabo order page, read by the owner on 2026-12-16 "
        "(issue 649); setup fee: 0.00 EUR once",
    ]


def test_an_unread_setup_fee_is_named_as_open(
    directory: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = directory / "cost-ledger.json"
    ledger = json.loads(path.read_text("utf-8"))
    ledger["prices"]["setupFeeEur"] = None
    path.write_text(json.dumps(ledger), "utf-8")
    assert cost.main(["--directory", str(directory)]) == 0
    assert "setup fee: to be recorded by the owner" in capsys.readouterr().out


def test_a_recorded_setup_fee_is_shown_apart_from_the_monthly_total(
    directory: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = directory / "cost-ledger.json"
    ledger = json.loads(path.read_text("utf-8"))
    ledger["prices"] |= {"source": "invoice", "setupFeeEur": 9}
    path.write_text(json.dumps(ledger), "utf-8")
    assert cost.main(["--directory", str(directory)]) == 0
    out = capsys.readouterr().out
    assert "price source: invoice; setup fee: 9.00 EUR once" in out
    assert "86.86 EUR, 93.22 USD" in out


def test_a_scenario_over_the_cap_names_the_plan_change(
    directory: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = directory / "cost-ledger.json"
    ledger = json.loads(path.read_text("utf-8")) | {"capUsd": 100}
    path.write_text(json.dumps(ledger), "utf-8")
    assert cost.main(["--directory", str(directory)]) == 1
    lines = capsys.readouterr().out.splitlines()
    flagged = [line.endswith("another provider") for line in lines[:3]]
    assert flagged == [False, False, True]


def test_another_number_of_servers_is_refused(
    directory: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = directory / "cost-ledger.json"
    ledger = json.loads(path.read_text("utf-8")) | {"servers": 3}
    path.write_text(json.dumps(ledger), "utf-8")
    assert cost.main(["--directory", str(directory)]) == 1
    assert "declare 4 servers, not 3" in capsys.readouterr().out
