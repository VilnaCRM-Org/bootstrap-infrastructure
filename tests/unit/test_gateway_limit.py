"""Unit tests of the limit test of the API gateway of test (issue 356)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import gateway_limit as limit  # noqa: E402

SCRIPT = (ROOT / "scripts/gateway_limit.js").read_text(encoding="utf-8")
KINDS = ("passed", "limited", "cloudflare_limit", "refused", *limit.ERRORS)


def numbers(
    passed: int = 40_000, limited: int = 12_000, p95: float = 40, **kinds: int
) -> dict[str, Any]:
    return {
        "offered": 2600,
        "elapsed": 12.3,
        "all": dict.fromkeys(KINDS, 0) | kinds,
        "passed": passed,
        "limited": limited,
        "seconds": 20,
        "p95": p95,
        "startP95": 30,
        "notSent": 0,
    }


@pytest.mark.parametrize(
    ("found", "code", "text"),
    [
        (numbers(), 0, "the gateway limits this address at 2,000/s"),
        (numbers(48_000, 4_000), 1, "was there more than one?"),
        (numbers(10_000, 42_000), 1, "let 500/s pass, expected about 2,000/s"),
        (numbers(52_000, 0), 1, "let 2,600/s pass, expected about 2,000/s. Each pod"),
        (numbers(20_000, 0), 3, "only 1,000/s arrived. The answers stayed fast, so"),
        (numbers(20_000, 0, 900), 3, "The answers became slow under load"),
        (numbers(0, 0), 3, "only 0/s arrived"),
        # A sender that stalls and then sends a burst.
        (numbers(30_000, 500, 900), 3, "not decided: only 1,525/s arrived, and 1.6%"),
        (numbers(40_000, 3_500), 3, "not decided: only 2,175/s arrived, and 8.0%"),
        (numbers(10_000, 33_000), 1, "limits too early: only 2,150/s arrived"),
        (numbers(10_000, 28_000), 1, "limits too early: only 1,900/s arrived"),
        (numbers(cloudflare_limit=1), 3, "Cloudflare was the limit, not the gateway"),
        (numbers(refused=1, no_answer=9), 3, "The gateway was not the limit"),
        (numbers(0, 0, login=1, no_answer=9), 1, "stopped: Cloudflare Access asked"),
        (numbers(no_answer=1), 1, "stopped: a request got no answer"),
    ],
)
def test_the_verdict_names_what_the_limit_was(
    found: dict[str, Any], code: int, text: str
) -> None:
    got, said = limit.verdict(found)
    assert (got, text in said) == (code, True), said


def test_the_load_goes_to_the_gateway_of_test_and_nowhere_else() -> None:
    hosts = re.findall(r"https?://[^'`\"\s]+", SCRIPT)
    assert set(hosts) == {limit.URL}
    # The token is the only setting, so no setting can name another host.
    assert set(re.findall(r"__ENV\.(\w+)", SCRIPT)) == {"CF_ACCESS_TOKEN"}
    assert "maxRedirects: 0" in SCRIPT


def test_the_load_lasts_40_seconds_and_stops_at_an_error() -> None:
    seconds = [int(value) for value in re.findall(r"duration: '(\d+)s'", SCRIPT)]
    assert sum(seconds) == 40
    assert limit.LONGEST == 70
    assert "exec.test.abort()" in SCRIPT
    assert limit.HIGHEST < int(re.findall(r"offered = (\d+)", SCRIPT)[0]) <= 3000


def test_both_files_know_the_same_kinds() -> None:
    listed = SCRIPT[SCRIPT.index("const kinds") : SCRIPT.index("const all")]
    assert set(re.findall(r"'(\w+)'", listed)) == set(KINDS)


def test_the_token_is_not_in_the_call() -> None:
    call = limit.command("k6-1")
    assert call[call.index("-e") + 1] == "CF_ACCESS_TOKEN"
    (image,) = (part for part in call if "@" in part)
    assert re.fullmatch(r"docker\.io/grafana/k6@sha256:[0-9a-f]{64}", image)


class Docker:
    """Stands for the calls of Docker."""

    def __init__(self, answer: str | None) -> None:
        self.answer = answer
        self.calls: list[str] = []
        self.names: list[str] = []

    def __call__(self, call: list[str], **given: Any) -> Any:
        self.calls.append(call[1])
        if call[1] == "run":
            assert given["env"]["CF_ACCESS_TOKEN"] == "a.b.c"
            assert "a.b.c" not in call
            self.names.append(call[call.index("--name") + 1])
            if self.answer is None:
                raise subprocess.TimeoutExpired(call, given["timeout"])
        if call[1] == "rm":
            self.names.append(call[-1])
        return subprocess.CompletedProcess(call, 0, self.answer, "")


@pytest.mark.parametrize(
    ("answer", "code", "text"),
    [
        (json.dumps(numbers()), 0, "- 429 of the gateway: 23.1%"),
        (json.dumps(numbers(0, 0, login=1)), 1, "- before the stop: 1 answers in 12 s"),
        ("", 1, "k6 gave no numbers"),
        ("[]", 1, "k6 gave no numbers"),
        (None, 1, "did not end in time"),
    ],
)
def test_a_run_prints_the_numbers_and_always_cleans_up(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answer: str | None,
    code: int,
    text: str,
) -> None:
    docker = Docker(answer)
    monkeypatch.setattr(limit.subprocess, "run", docker)
    monkeypatch.setenv("CF_ACCESS_TOKEN", "a.b.c\n")
    assert limit.main([limit.URL]) == code
    out = capsys.readouterr().out
    assert text in out
    assert "a.b.c" not in out
    assert docker.calls == ["pull", "run", "rm"]


def test_a_run_removes_only_its_own_container(monkeypatch: pytest.MonkeyPatch) -> None:
    docker = Docker("")
    monkeypatch.setattr(limit.subprocess, "run", docker)
    limit.measure("a.b.c")
    limit.measure("a.b.c")
    first, first_end, second, second_end = docker.names
    assert first == first_end
    assert second == second_end
    assert first != second


@pytest.mark.parametrize(
    ("url", "token"),
    [
        ("https://api.vilnacrm.com", "a.b.c"),
        ("http://api.vilnacrmtest.com", "a.b.c"),
        ("https://api.vilnacrmtest.com.example.org", "a.b.c"),
        (limit.URL, ""),
        (limit.URL, "no token"),
    ],
)
def test_another_host_or_no_login_starts_nothing(
    monkeypatch: pytest.MonkeyPatch, url: str, token: str
) -> None:
    docker = Docker("")
    monkeypatch.setattr(limit.subprocess, "run", docker)
    monkeypatch.setenv("CF_ACCESS_TOKEN", token)
    with pytest.raises(SystemExit) as stop:
        limit.main([url])
    assert stop.value.code == 2
    assert docker.calls == []
