"""Tests for the read-only measurement of a public site."""

from __future__ import annotations

import http.client
import io
import itertools
import json
import signal
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import _site_timeline as timeline  # noqa: E402
import measure_site as site  # noqa: E402
from _site_timeline import Answer  # noqa: E402

OLD, NEW, NEXT = "a" * 40, "b" * 40, "c" * 40
T0 = 1_800_000_000.0


def _run(*parts: tuple[int, str], rate: int = 20) -> list[Answer]:
    """Return ``rate`` answers a second; the letters of a part answer in turn."""
    commits = {"a": OLD, "b": NEW, "c": NEXT}
    moments = itertools.count()
    return [
        Answer(T0 + next(moments) / rate, 0.05, "200", commits[mix[i % len(mix)]])
        for seconds, mix in parts
        for i in range(seconds * rate)
    ]


def _shape(answers: list[Answer]) -> list[tuple[int, dict[str, int]]]:
    return [
        (
            round(item.start - T0),
            {
                name[0]: round(100 * n / sum(item.counts.values()))
                for name, n in item.counts.items()
            },
        )
        for item in timeline.phases(answers)
    ]


def test_each_weight_of_a_finished_canary_is_found() -> None:
    answers = _run((60, "a"), (120, "aaab"), (120, "ab"), (60, "b"))
    assert _shape(answers) == [
        (0, {"a": 100}),
        (60, {"a": 75, "b": 25}),
        (180, {"a": 50, "b": 50}),
        (300, {"b": 100}),
    ]


def test_an_aborted_canary_ends_with_the_old_version() -> None:
    assert _shape(_run((60, "a"), (60, "ab"), (60, "a"))) == [
        (0, {"a": 100}),
        (60, {"a": 50, "b": 50}),
        (120, {"a": 100}),
    ]


def test_a_newer_release_replaces_the_canary() -> None:
    assert _shape(_run((30, "a"), (60, "ab"), (60, "ac"), (30, "c"))) == [
        (0, {"a": 100}),
        (30, {"a": 50, "b": 50}),
        (90, {"a": 50, "c": 50}),
        (150, {"c": 100}),
    ]


def test_a_short_canary_between_quiet_hours_is_found() -> None:
    assert _shape(_run((3400, "a"), (360, "ab"), (3400, "a"))) == [
        (0, {"a": 100}),
        (3400, {"a": 50, "b": 50}),
        (3760, {"a": 100}),
    ]


def test_a_small_drift_is_no_new_weight() -> None:
    drift = _run((600, "ab"), (600, "ab" * 12 + "a"), rate=40)
    assert len(timeline.phases(drift)) == 1


def test_a_site_without_a_good_answer_has_no_phase() -> None:
    assert timeline.phases([Answer(T0, 1, "503")]) == []


def test_the_gap_counts_from_answer_to_answer_and_to_both_ends() -> None:
    good = [Answer(T0 + 10, 0.5, "200", OLD), Answer(T0 + 11, 0.5, "200", OLD)]
    bad = [Answer(T0, 1, "503"), Answer(T0 + 12, 5, "TimeoutError")]
    assert timeline.longest_gap(good) == (T0 + 10.5, 1.0)
    assert timeline.longest_gap([bad[0], *good]) == (T0, 10.5)
    assert timeline.longest_gap([*good, bad[1]]) == (T0 + 11.5, 5.5)


@pytest.mark.parametrize(
    ("parts", "expected"),
    [
        ([(400, "a")], False),
        ([(60, "ab"), (290, "b")], False),
        ([(60, "ab"), (310, "b")], True),
        ([(10, "a"), (60, "ab"), (310, "a")], True),
        ([(60, "a"), (400, "ab")], False),
    ],
)
def test_settled_needs_a_rollout_and_then_one_version(
    parts: list[tuple[int, str]], expected: bool
) -> None:
    assert timeline.settled(_run(*parts, rate=2), 300) is expected


def test_an_outage_is_not_a_version_that_answers_alone() -> None:
    canary = _run((60, "ab"), rate=2)
    back = Answer(T0 + 420, 0.1, "200", NEW)
    assert timeline.settled([*canary, back], 300) is False
    steady = _run((60, "ab"), (310, "b"), rate=2)
    down = Answer(T0 + 410, 5, "TimeoutError")
    assert timeline.settled([*steady, down], 300) is False


def test_nothing_is_settled_without_a_good_answer() -> None:
    assert timeline.settled([Answer(T0, 1, "503")], 300) is False


def test_the_report_names_what_a_person_has_to_note() -> None:
    answers = [
        *_run((60, "a"), (60, "ab")),
        Answer(T0 + 120, 1.5, "503"),
        Answer(T0 + 122, 0.1, "200", OLD, cached=True),
        Answer(T0 + 123, 0.1, "200", NEW),
    ]
    text = timeline.report(list(reversed(answers)))
    assert "Measured 2027-01-15, 08:00:00 to 08:02:03 UTC, 2.1 minutes" in text
    assert "Requests: 2403, 19.5 a second" in text
    assert "Codes: 200: 2402, 503: 1" in text
    assert "median 0.05 s, 95 % 0.05 s, longest 1.50 s" in text
    assert "without a good answer: 3.1 s, from 08:02:00" in text
    assert "Bad answers: 2" in text
    assert "08:02:00  503  names no version  1.50 s" in text
    assert "08:02:02  200  from the cache of Cloudflare  0.10 s" in text
    assert f"{NEW}  08:01:00  08:02:03  601 answers" in text
    assert "08:01:00 to 08:02:03    1.0 min  bbbbbbbb 50.1 % (601)" in text
    assert "more, see the log" not in text


def test_a_long_outage_is_cut_in_the_report() -> None:
    text = timeline.report([Answer(T0 + i, 0.1, "502") for i in range(25)])
    assert "Bad answers: 25" in text
    assert text.count("names no version") == timeline.MAX_LISTED
    assert "and 5 more, see the log" in text


class _Response:
    def __init__(self, status: int, body: bytes, cache: str | None) -> None:
        self.status, self._body, self._cache = status, body, cache

    def read(self, size: int) -> bytes:
        return self._body[:size]

    def getheader(self, name: str, default: str) -> str:
        assert name == "CF-Cache-Status"
        return default if self._cache is None else self._cache


class _Connection:
    result: _Response | Exception
    closed = 0

    def __init__(self, host: str, **options: object) -> None:
        assert (host, options) == ("example.test", {"timeout": 5, "context": site.TLS})

    def request(self, method: str, path: str, headers: dict[str, str]) -> None:
        assert (method, path) == ("GET", "/version.json")
        assert set(headers) == {"User-Agent"}

    def getresponse(self) -> _Response:
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def close(self) -> None:
        type(self).closed += 1


GOOD = json.dumps({"commit": OLD}).encode()


@pytest.mark.parametrize(
    ("result", "code", "commit", "cached"),
    [
        (
            _Response(200, GOOD, "DYNAMIC"),
            "200",
            OLD,
            0,
        ),
        (_Response(200, GOOD, None), "200", OLD, 0),
        (_Response(200, GOOD, "HIT"), "200", OLD, 1),
        (_Response(200, b'{"commit": 7}', "DYNAMIC"), "200", "", 0),
        (_Response(200, b'{"commit": "main"}', "DYNAMIC"), "200", "", 0),
        (_Response(200, b"[]", "DYNAMIC"), "200", "", 0),
        (_Response(503, b"no available server", "DYNAMIC"), "503", "", 0),
        (TimeoutError(), "TimeoutError", "", 0),
        (http.client.BadStatusLine("x"), "BadStatusLine", "", 0),
    ],
)
def test_one_request_becomes_one_answer(
    monkeypatch: pytest.MonkeyPatch,
    result: _Response | Exception,
    code: str,
    commit: str,
    cached: int,
) -> None:
    monkeypatch.setattr(http.client, "HTTPSConnection", _Connection)
    monkeypatch.setattr(_Connection, "result", result, raising=False)
    closed = _Connection.closed
    got = site.ask("example.test")
    assert (got.code, got.commit, got.cached) == (code, commit, bool(cached))
    assert got.start <= time.time() and got.seconds >= 0
    assert _Connection.closed == closed + 1


def test_the_progress_line_shows_the_mix_of_the_last_seconds() -> None:
    answers = [Answer(T0 - 60, 1, "502"), *_run((8, "ab"))]
    line = site.progress(answers, T0 + 8)
    assert line == (
        "08:00:08 UTC  160 requests  aaaaaaaa 50 %, bbbbbbbb 50 %  bad so far: 1"
    )
    assert "0 requests  no good answer" in site.progress(answers, T0 + 100)


def _options(*extra: str) -> list[str]:
    return ["--host", "example.test", "--clients", "2", *extra]


def test_a_measurement_ends_at_its_limit_and_keeps_every_answer(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    handlers: dict[int, object] = {}
    monkeypatch.setattr(signal, "signal", handlers.__setitem__)
    answer = Answer(T0, 0.1, "200", OLD)
    assert site.main(_options("--minutes", "0.005"), lambda _host: answer) == 0
    printed = capsys.readouterr()
    (log,) = (tmp_path / ".artifacts").glob("measure-example.test-*.jsonl")
    assert "Stop with Ctrl-C" in printed.err
    assert set(handlers) == {signal.SIGINT, signal.SIGTERM}
    assert len(site.read_log(log)) >= 2
    assert site.main(["--report", str(log)]) == 0
    assert capsys.readouterr().out == printed.out


def test_ctrl_c_ends_the_measurement_with_a_report(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    handlers: dict[int, object] = {}
    monkeypatch.setattr(signal, "signal", handlers.__setitem__)

    def asker(_host: str) -> Answer:
        handlers[signal.SIGINT](signal.SIGINT, None)  # type: ignore[operator]
        return Answer(T0, 0.1, "200", OLD)

    assert site.main(_options("--log", str(tmp_path / "log")), asker) == 0
    assert "Requests: " in capsys.readouterr().out


@pytest.mark.parametrize("wanted", [True, False])
def test_until_settled_ends_after_the_rollout(
    monkeypatch: pytest.MonkeyPatch, wanted: bool
) -> None:
    monkeypatch.setattr(site, "PROGRESS_SECONDS", 0.01)
    recorder = site.Recorder(io.StringIO())
    for answer in _run((60, "ab"), (310, "b"), rate=1):
        recorder.add(answer)
    options = site._parser().parse_args(
        _options("--minutes", "0.01", *(["--until-settled"] if wanted else []))
    )
    begin = time.monotonic()
    late = Answer(T0 + 371, 0.1, "200", NEW)
    site.measure(options, recorder, threading.Event(), lambda _host: late)
    assert (time.monotonic() - begin < 0.5) is wanted


def test_an_empty_log_has_no_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "log").write_text("")
    assert site.main(["--report", str(tmp_path / "log")]) == 1
    assert "No answers." in capsys.readouterr().err


def test_an_old_log_is_never_overwritten(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(signal, "signal", lambda *_: None)
    (tmp_path / "log").write_text("old")
    with pytest.raises(FileExistsError):
        site.main(_options("--log", str(tmp_path / "log")))
    assert (tmp_path / "log").read_text() == "old"


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--host", "https://example.test"],
        ["--host", "example.test/version.json"],
        ["--host", "localhost"],
        ["--host", ""],
        ["--host", "example.test", "--clients", "0"],
        ["--host", "example.test", "--clients", "21"],
        ["--host", "example.test", "--clients", "x"],
        ["--host", "example.test", "--minutes", "0"],
        ["--host", "example.test", "--minutes", "nan"],
        ["--host", "example.test", "--minutes", "inf"],
        ["--host", "example.test", "--minutes", "x"],
        ["--host", "example.test", "--report", "log"],
    ],
)
def test_wrong_options_are_refused(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        site.main(argv)
