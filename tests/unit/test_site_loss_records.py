"""Tests of scripts/site_loss_records.py (issue 757)."""

from __future__ import annotations

import runpy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import site_loss_records as slr  # noqa: E402

ZONE = """;;
;; Domain:     vilnacrm.com.
;; Exported:   2026-12-23 20:00:00
;;

;; SOA Record
vilnacrm.com\t3600\tIN\tSOA\tns.cloudflare.com. dns.example. 205 10000 2400

;; CNAME Records
vilnacrm.com.\t1\tIN\tCNAME\told.cfargotunnel.com. ; cf_tags=cf-proxied:true
www.vilnacrm.com.\t1\tIN\tCNAME\told.cfargotunnel.com. ; cf_tags=cf-proxied:true

;; MX and TXT Records
vilnacrm.com.\t1\tIN\tMX\t1 mx-one.example.com.
vilnacrm.com.\t1\tIN\tMX\t5 mx-two.example.com.
vilnacrm.com.\t1\tIN\tTXT\t"v=spf1 include:_spf.example.com; ~all"
"""
NAMES = ["vilnacrm.com", "www.vilnacrm.com"]


def run(tmp_path: Path, after: str, *names: str, before: str = ZONE) -> int:
    (tmp_path / "before.txt").write_text(before, encoding="utf-8")
    (tmp_path / "after.txt").write_text(after, encoding="utf-8")
    argv = [str(tmp_path / "before.txt"), str(tmp_path / "after.txt")]
    return slr.main([*argv, *(["--switched", *names] if names else [])])


def test_the_switch_and_the_way_back(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    switched = ZONE.replace("old.cf", "new.cf").replace(" 205 ", " 206 ")
    assert run(tmp_path, switched, *NAMES) == 0
    assert capsys.readouterr().out == "5 records, 2 to switch, 0 problems\n"
    assert run(tmp_path, ZONE.replace(" 205 ", " 207 ")) == 0


@pytest.mark.parametrize(
    ("old", "new", "finding"),
    [
        (
            "vilnacrm.com.\t1\tIN\tMX\t5 mx-two.example.com.\n",
            "",
            "vilnacrm.com MX changed",
        ),
        (
            'vilnacrm.com.\t1\tIN\tTXT\t"v=spf1 ',
            'x.\t1\tIN\tTXT\t"',
            "vilnacrm.com TXT is lost",
        ),
        (
            ";; CNAME",
            "app.vilnacrm.com.\t1\tIN\tA\t192.0.2.1\n;;",
            "app.vilnacrm.com A is new",
        ),
        (
            "www.vilnacrm.com.\t1\tIN\tCNAME\tnew",
            "www.vilnacrm.com.\t1\tIN\tCNAME\told",
            "www.vilnacrm.com CNAME was not switched",
        ),
        (
            "www.vilnacrm.com.\t1\tIN\tCNAME",
            "www2.vilnacrm.com.\t1\tIN\tCNAME",
            "www.vilnacrm.com CNAME was not switched",
        ),
    ],
)
def test_every_other_difference_is_a_problem(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    old: str,
    new: str,
    finding: str,
) -> None:
    switched = ZONE.replace("old.cf", "new.cf")
    assert old in switched
    assert run(tmp_path, switched.replace(old, new), *NAMES) == 1
    out = capsys.readouterr().out
    assert finding in out.splitlines()
    assert "example.com" not in out


def test_the_way_back_must_be_complete(tmp_path: Path) -> None:
    assert run(tmp_path, ZONE.replace("old.cf", "new.cf")) == 1


@pytest.mark.parametrize("text", ["", "<html>\n", ";; empty\n"])
def test_a_file_that_is_no_export_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str
) -> None:
    assert run(tmp_path, text) == 1
    assert "after.txt" in capsys.readouterr().err


def test_a_missing_file_fails_from_the_command_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "argv", ["x", str(tmp_path / "a"), str(tmp_path / "b")])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(slr.__file__, run_name="__main__")
    assert exit_info.value.code == 1
