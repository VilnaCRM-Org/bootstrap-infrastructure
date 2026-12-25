"""Tests of the leak search and of the page check for test traffic (S37.5, S37.16)."""

from __future__ import annotations

import base64
import gzip
import io
import json
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import synthetic_check as check  # noqa: E402

TOKEN = b"0123456789abcdef" * 4
SITE = "https://vilnacrmtest.com"
COOKIE = [{"name": "vilna_synthetic", "value": "qa-agent"}]
INGEST = "https://o1.ingest.de.sentry.io/api/2/envelope/"


def zipped(name: str, data: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(name, data)
    return buffer.getvalue()


def leaks(folder: Path, *more: str) -> int:
    token = folder / "verify.token"
    if not token.exists():
        token.write_bytes(TOKEN + b"\n")
    return check.main(["leaks", "--token-file", str(token), str(folder), *more])


@pytest.mark.parametrize(
    "data",
    [
        b"x-vilna-shadow: " + TOKEN,
        *(base64.b64encode(b"a" * shift + TOKEN + b"tail") for shift in range(3)),
        gzip.compress(b"log " + TOKEN),
        zipped("trace.network", TOKEN),
        zipped("inner.zip", zipped("a.har", gzip.compress(TOKEN))),
    ],
)
def test_a_token_is_found_in_every_form(
    tmp_path: Path, capsys: Any, data: bytes
) -> None:
    (tmp_path / "clean.log").write_bytes(b"nothing")
    (tmp_path / "report").write_bytes(data)
    assert leaks(tmp_path) == 1
    text = "".join(capsys.readouterr())
    assert f"{tmp_path}/report" in text
    assert "clean.log" not in text and TOKEN.decode() not in text


def test_clean_files_pass(tmp_path: Path, capsys: Any) -> None:
    (tmp_path / "a.log").write_bytes(b"0123456789abcdef" * 3)
    (tmp_path / "b.gz").write_bytes(gzip.compress(b"a"))
    assert leaks(tmp_path) == 0
    assert "nothing found" in capsys.readouterr().out


def test_what_cannot_be_searched_fails(
    tmp_path: Path, capsys: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert leaks(tmp_path) == 1
    assert "no file to search" in capsys.readouterr().err
    report = tmp_path / "report"
    report.write_bytes(b"\x1f\x8bbroken")
    assert leaks(tmp_path) == 1
    assert "cannot be opened" in capsys.readouterr().err
    deep = b"a"
    for _ in range(6):
        deep = zipped("a.zip", deep)
    report.write_bytes(deep)
    assert leaks(tmp_path) == 1
    assert "too deeply" in capsys.readouterr().err
    monkeypatch.setattr(check, "MAX_FILE", 150)
    for data in (b"a" * 151, gzip.compress(b"a" * 151), zipped("a", b"a" * 151)):
        report.write_bytes(data)
        monkeypatch.setattr(check, "MAX_FILE", 150)
        assert leaks(tmp_path) == 1
        assert "too large" in capsys.readouterr().err


def test_a_large_member_is_refused_before_it_is_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(check, "MAX_FILE", 10)
    with pytest.raises(check.CheckError, match="too large"):
        list(check.holding("a", zipped("b", b"a" * 11), [TOKEN]))


def test_the_token_file_must_hold_a_token(tmp_path: Path, capsys: Any) -> None:
    (tmp_path / "verify.token").write_bytes(b"short")
    assert leaks(tmp_path) == 1
    assert "holds no token" in capsys.readouterr().err


def entry(url: str, cookies: Any = (), **more: Any) -> dict[str, Any]:
    return {"request": {"url": url, "headers": [], "cookies": list(cookies)} | more}


def envelope(tags: Any, kind: str = "event") -> dict[str, str]:
    lines = ({"dsn": "x"}, {"type": kind}, {"message": "a", "tags": tags})
    return {"text": "\n".join(map(json.dumps, lines)) + "\n"}


def run(tmp_path: Path, *entries: Any, allow: tuple[str, ...] = ()) -> int:
    path = tmp_path / "page.har"
    path.write_text(json.dumps({"log": {"entries": entries}}))
    argv = ["page", "--service", "website", "--environment", "test"]
    for host in allow:
        argv += ["--allow-host", host]
    return check.main([*argv, str(path)])


def test_a_page_that_keeps_the_contract_passes(tmp_path: Path) -> None:
    ours = [{"name": "X-Vilna-Synthetic", "value": "x"}]
    assert (
        run(
            tmp_path,
            entry(f"{SITE}/", COOKIE, headers=ours),
            entry("https://flags.vilnacrmtest.com/ofrep/v1", headers=ours),
            entry("data:image/png;base64,AA"),
            entry(INGEST, postData=envelope({"synthetic": "qa-agent"})),
            entry(INGEST, postData=envelope([["synthetic", "qa-agent"]])),
            entry(INGEST, postData=envelope(None, "session")),
            entry("https://fonts.example.com/a"),
            allow=("fonts.example.com",),
        )
        == 0
    )


@pytest.mark.parametrize(
    ("more", "message"),
    [
        (entry("https://www.google-analytics.com/g/collect"), "is no host of ours"),
        (entry(f"{SITE}/b"), "no cookie vilna_synthetic=qa-agent"),
        (entry(INGEST, postData=envelope({})), "without the tag"),
        (entry(INGEST, postData=envelope(None)), "without the tag"),
        (entry(INGEST), "does not show"),
        (
            entry(INGEST, headers=[{"name": "x-vilna-shadow", "value": "x"}]),
            "got a header",
        ),
        (entry("https://app.vilnacrm.com/"), "app.vilnacrm.com is no host"),
    ],
)
def test_a_page_that_breaks_the_contract_fails(
    tmp_path: Path, capsys: Any, more: Any, message: str
) -> None:
    assert run(tmp_path, entry(f"{SITE}/", COOKIE), more) == 1
    assert message in capsys.readouterr().err


def test_a_file_without_the_site_or_without_sense_fails(
    tmp_path: Path, capsys: Any
) -> None:
    assert run(tmp_path) == 1
    assert "no request to the site" in capsys.readouterr().err
    assert run(tmp_path, {"request": {}}) == 1
    assert "cannot be read" in capsys.readouterr().err
    (tmp_path / "a.har").write_text("{")
    argv = ["page", "--service", "crm", "--environment", "prod"]
    assert check.main([*argv, str(tmp_path / "a.har")]) == 1
    assert "cannot be read" in capsys.readouterr().err
