"""Unit tests of the monthly cost ledger (issues 649 and 651)."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import contabo_cost_ledger as cost  # noqa: E402

ORDERED = "monthly term, as ordered"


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


def _ledger(**more: object) -> dict[str, object]:
    return json.loads((cost.CLUSTERS / cost.LEDGER).read_text("utf-8")) | more


def _compare(
    tmp_path: Path, head: Path, base: dict[str, object], capsys: object
) -> tuple[int, str]:
    folder = tmp_path / "base"
    folder.mkdir(exist_ok=True)
    (folder / cost.LEDGER).write_text(json.dumps(base), "utf-8")
    code = cost.main(["--directory", str(head), "--base", str(folder)])
    return code, capsys.readouterr().out  # type: ignore[attr-defined]


def test_a_new_server_shows_its_monthly_delta(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, text = _compare(tmp_path, cost.CLUSTERS, _ledger(servers=3), capsys)
    assert code == 0
    assert "| monthly term, as ordered | 71.33 | 93.22 | +21.90 |" in text
    assert "Internet egress: 0.00 EUR a month" in text and "Within 125 USD." in text
    assert "No difference" not in text


def test_no_delta_reminds_of_the_ledger_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, text = _compare(tmp_path, cost.CLUSTERS, _ledger(), capsys)
    assert code == 0 and "No difference in `cost-ledger.json`." in text


def test_a_delta_over_the_cap_fails_even_when_it_raises_the_cap(
    tmp_path: Path, directory: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    head = _ledger(servers=5, capUsd=500)
    head["scenarios"]["new term"] = head["scenarios"]["12-month term"]  # type: ignore[index]
    (directory / cost.LEDGER).write_text(json.dumps(head), "utf-8")
    code, text = _compare(tmp_path, directory, _ledger(), capsys)
    assert code == 1 and "Over the cap of 125 USD." in text
    assert "| new term | 0.00 |" in text


def test_a_dropped_price_scenario_fails(
    tmp_path: Path, directory: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    head = _ledger(servers=30, scenarios={})
    assert cost.scenario_lines(head) == ([], True)
    (directory / cost.LEDGER).write_text(json.dumps(head), "utf-8")
    code, text = _compare(tmp_path, directory, _ledger(), capsys)
    assert code == 1 and "these prices are gone: 12-month term, monthly term" in text


def test_the_cost_dashboard_uses_the_server_prices_of_the_ledger() -> None:
    ledger = json.loads((cost.CLUSTERS / "cost-ledger.json").read_text("utf-8"))
    ordered = ledger["scenarios"][ORDERED]
    addon = ROOT / "platform/addons/observability"
    price = {
        name: yaml.safe_load((addon / name).read_text("utf-8"))["capacity"]
        for name in ("values.yaml", "values-test.yaml")
    }
    # The region fee is once in the ledger: only the server of test is in the UK.
    server, fee = ordered["serverEur"], ordered["regionFeeEur"]
    assert price["values.yaml"]["serverEurPerMonth"] == pytest.approx(server)
    assert price["values-test.yaml"]["serverEurPerMonth"] == pytest.approx(server + fee)
    prod = yaml.safe_load((addon / "values-prod.yaml").read_text("utf-8"))
    assert "serverEurPerMonth" not in prod.get("capacity", {})
