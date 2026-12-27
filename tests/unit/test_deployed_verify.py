"""The checks around the suites of deployed-verify.yml (S37.3)."""

from __future__ import annotations

import base64
import io
import json
import sys
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import deployed_verify as dv  # noqa: E402
import release_record as rr  # noqa: E402
from _site_probe import SITES, StateError  # noqa: E402
from release_pr import RefusedError  # noqa: E402

A, B = ("a" * 40, "b" * 40)
HEAD, PROD = ("c" * 40, "d" * 40)
DIGEST = "sha256:" + "1" * 64
TOKEN = "a1" * 32
HOSTS = {*SITES["website"]["test"], dv.RELAYS["test"]}


# The suites


def test_the_suites_are_the_targets_of_the_caller() -> None:
    text = '["check-deployed-content", "test-deployed-e2e"]'
    assert dv.suites(text, "test") == json.loads(text)
    # Never the plain target in prod: a repository without such specs must fail.
    assert dv.suites(text, "prod") == [
        "check-deployed-content-prod-safe",
        "test-deployed-e2e-prod-safe",
    ]
    # The same behind the token: a suite that ignores it would pass without the canary.
    assert dv.suites('["a"]', "test", shadow=True) == ["a-shadow"]
    assert dv.suites('["a"]', "prod", shadow=True) == ["a-shadow-prod-safe"]


@pytest.mark.parametrize(
    "text",
    ["", "{}", "[]", '"a"', "[1]", '["-f"]', '["a b"]', '["A"]', '["a=b"]', '["a","a"]']
    + [json.dumps([f"s{n}" for n in range(dv.MAX_SUITES + 1)])],
)
def test_anything_else_is_refused(text: str) -> None:
    with pytest.raises(RefusedError):
        dv.suites(text, "test")


def test_nobody_has_a_synthetic_tenant_yet() -> None:
    """An entry needs the tenant and the policy first (docs/qa-hooks.md)."""
    assert dv.SYNTHETIC_TENANTS == {}
    assert dv.WITHOUT_TENANTS <= set(SITES)


def test_a_service_without_a_tenant_is_untested_in_prod_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert dv.untested("website", "prod", []) == ""
    assert "['e2e']" in dv.untested("website", "prod", ["e2e"])
    # A backend that forgets to name its suites is not tested either.
    assert "names no suite" in dv.untested("core-service", "prod", [])
    assert dv.untested("core-service", "test", ["e2e"]) == ""
    tenants = {"core-service": {"test": "/api/a/{id}"}}
    monkeypatch.setattr(dv, "SYNTHETIC_TENANTS", tenants)
    assert dv.untested("core-service", "prod", ["e2e"])
    tenants["core-service"]["prod"] = ""
    assert dv.untested("core-service", "prod", ["e2e"])
    tenants["core-service"]["prod"] = "/api/a/{id}"
    assert dv.untested("core-service", "prod", ["e2e"]) == ""
    assert "names no suite" in dv.untested("core-service", "prod", [])


# The release


class FakeGitHub:
    records: dict[str, str] = {}
    prod: str | None = PROD

    def __init__(self, _token: str = "", _opener: Any = None) -> None:
        pass

    def branch(self, repo: str, name: str) -> str | None:
        assert (repo, name) == ("VilnaCRM-Org/website", "deploy/prod")
        return self.prod

    def file(self, repo: str, path: str, commit: str) -> tuple[str, str]:
        assert (repo, path) == ("VilnaCRM-Org/website", rr.RELEASE_PATH)
        return self.records[commit], "blob"


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> type[FakeGitHub]:
    class Mine(FakeGitHub):
        records = {
            HEAD: rr.ReleaseRecord("website", A, DIGEST, "1.0.0", DIGEST).render(),
            PROD: rr.ReleaseRecord("website", B, DIGEST, "1.0.0", DIGEST).render(),
        }

    monkeypatch.setattr(dv, "GitHub", Mine)
    return Mine


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Return what the site answers in turn; the last answer repeats."""
    answers: list[Any] = [A]

    def observe(_opener: Any, _hosts: Any) -> str:
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(dv, "observe", observe)
    return answers


def plan(tmp_path: Path, *extra: str, profile: str = "test") -> tuple[int, str]:
    path = tmp_path / "output"
    path.unlink(missing_ok=True)
    argv = ["plan", "--service", "website", "--profile", profile, "--commit", HEAD]
    argv += ["--suites", '["one"]', "--github-output", str(path), *extra]
    code = dv.main(argv, env={}, opener=lambda *_a, **_k: None)
    return code, path.read_text() if path.exists() else ""


def outputs(
    suites: str, commit: str = "", url: str = "", untested: str = "", refusal: str = ""
) -> str:
    return (
        f"suites={suites}\ncommit={commit}\nurl={url}\n"
        f"untested={untested}\nrefusal={refusal}\n"
    )


@pytest.mark.usefixtures("github")
def test_a_suite_that_writes_waits_in_prod_for_the_tenant(
    tmp_path: Path,
    served: list[Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    api = ("--api-suites", '["e2e"]')
    want = outputs('["one", "e2e"]', A, "https://vilnacrmtest.com")
    assert plan(tmp_path, *api) == (0, want)
    assert "Untested" not in capsys.readouterr().out
    served[:] = [B]
    site = "https://vilnacrm.com"
    want = outputs('["one-prod-safe"]', B, site, untested="true")
    assert plan(tmp_path, *api, profile="prod") == (0, want)
    assert "**Untested: website**" in capsys.readouterr().out
    path = "/api/users/{id}"
    monkeypatch.setattr(dv, "SYNTHETIC_TENANTS", {"website": {"prod": path}})
    names = '["one-prod-safe", "e2e-prod-safe"]'
    want = outputs(names, B, site, refusal=path)
    assert plan(tmp_path, *api, profile="prod") == (0, want)


def test_prod_lists_a_backend_without_a_site_and_asks_nobody(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    backend = ("--service", "user-service")
    api = ("--api-suites", '["e2e"]')
    want = outputs("[]", untested="true")
    assert plan(tmp_path, *backend, *api, profile="prod") == (0, want)
    out = capsys.readouterr().out
    assert "**Untested: user-service**, it has no synthetic tenant" in out
    tenants = {"user-service": {"prod": "/api/users/{id}"}}
    monkeypatch.setattr(dv, "SYNTHETIC_TENANTS", tenants)
    assert plan(tmp_path, *backend, *api, profile="prod") == (0, want)
    assert "its site is not in scripts/_site_probe.py" in capsys.readouterr().out
    assert plan(tmp_path, *backend, *api) == (1, "")
    assert "no site of user-service" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        plan(tmp_path, "--service", "a b")


@pytest.mark.parametrize("text", ['["one"]', '["-f"]', "{}"])
def test_a_wrong_list_of_api_suites_is_refused(tmp_path: Path, text: str) -> None:
    assert plan(tmp_path, "--api-suites", text) == (1, "")


@pytest.mark.usefixtures("github", "served")
def test_the_expected_release_starts_the_suites(tmp_path: Path) -> None:
    want = outputs('["one"]', A, "https://vilnacrmtest.com")
    assert plan(tmp_path) == (0, want)
    assert plan(tmp_path, "--digest", DIGEST) == (0, want)


@pytest.mark.usefixtures("github")
def test_prod_follows_its_own_branch(tmp_path: Path, served: list[Any]) -> None:
    served[:] = [B]
    want = outputs('["one-prod-safe"]', B, "https://vilnacrm.com")
    assert plan(tmp_path, profile="prod") == (0, want)


@pytest.mark.usefixtures("github", "served")
def test_the_target_host_must_be_one_of_the_service(tmp_path: Path) -> None:
    code, text = plan(tmp_path, "--target-host", "www.vilnacrmtest.com")
    assert code == 0 and "url=https://www.vilnacrmtest.com\n" in text
    assert plan(tmp_path, "--target-host", "example.com") == (1, "")


def test_the_token_goes_with_every_question_to_the_site_only() -> None:
    seen = []

    def site(request: Any, timeout: int) -> str:
        seen.append((request.get_header("X-vilna-shadow"), timeout))
        return "answer"

    assert dv.shadowed(site, "") is site
    request = urllib.request.Request("https://vilnacrmtest.com/version.json")
    assert dv.shadowed(site, TOKEN)(request, timeout=3) == "answer"
    assert seen == [(TOKEN, 3)]


@pytest.mark.usefixtures("github")
def test_github_never_gets_the_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    openers: dict[str, Any] = {}

    def opener(*_args: Any, **_options: Any) -> None:
        return None

    class Mine(dv.GitHub):
        def __init__(self, token: str, used: Any) -> None:
            super().__init__(token, used)
            openers["github"] = used

    def observe(used: Any, _hosts: Any) -> str:
        openers["site"] = used
        return A

    monkeypatch.setattr(dv, "GitHub", Mine)
    monkeypatch.setattr(dv, "observe", observe)
    argv = ["plan", "--service", "website", "--profile", "test", "--commit", HEAD]
    argv += ["--suites", '["one"]', "--github-output", str(tmp_path / "output")]
    assert dv.main(argv, env={"SHADOW_TOKEN": TOKEN}, opener=opener) == 0
    assert openers["github"] is opener and openers["site"] is not opener
    assert 'suites=["one-shadow"]' in (tmp_path / "output").read_text()


@pytest.mark.usefixtures("github", "served")
def test_another_digest_fails_before_any_suite(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert plan(tmp_path, "--digest", "sha256:" + "2" * 64) == (1, "")
    assert "should not serve the digest" in capsys.readouterr().err


@pytest.mark.usefixtures("served")
def test_without_a_release_there_is_nothing_to_verify(
    tmp_path: Path, github: type[FakeGitHub]
) -> None:
    github.records[HEAD] = rr.placeholder("website")
    assert plan(tmp_path) == (0, outputs("[]"))
    assert plan(tmp_path, "--digest", DIGEST) == (1, "")
    github.prod = None
    assert plan(tmp_path, profile="prod") == (0, outputs("[]"))
    # Without a release it is untested all the same, and must not look like a pass.
    api = ("--api-suites", '["e2e"]')
    want = outputs("[]", untested="true")
    assert plan(tmp_path, *api, profile="prod") == (0, want)


@pytest.mark.usefixtures("github")
def test_the_rollout_is_waited_for(
    tmp_path: Path, served: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    pauses: list[float] = []
    monkeypatch.setattr(dv.time, "sleep", pauses.append)
    served[:] = [B, StateError("several commits answer"), A]
    assert plan(tmp_path, "--wait", "2")[0] == 0
    assert pauses == [dv.PAUSE] * 2
    served[:] = [B]
    assert plan(tmp_path, "--wait", "1") == (1, "")
    assert plan(tmp_path) == (1, "")
    assert len(pauses) == 3


def test_the_site_is_asked_again_after_the_suites(
    served: list[Any],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    argv = ["check", "--service", "website", "--profile", "test", "--commit", A]
    assert dv.main(argv, env={}) == 0
    served[:] = [B]
    assert dv.main(argv, env={}) == 1
    assert f"the site serves {B}" in capsys.readouterr().err
    # One lost answer is asked for again, another release is not.
    pauses: list[float] = []
    monkeypatch.setattr(dv.time, "sleep", pauses.append)
    served[:] = [StateError("a timeout"), A]
    assert dv.main(argv, env={}) == 0
    served[:] = [StateError("a timeout"), B, A]
    assert dv.main(argv, env={}) == 1
    assert pauses == [dv.PAUSE] * 2


# The reports


def packed(**files: bytes | str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name.replace("__", "."), content)
    return buffer.getvalue()


def har(url: str, headers: Any) -> str:
    request = {"method": "GET", "url": url, "headers": headers}
    return json.dumps({"log": {"entries": [{"request": request}]}})


SHADOW = [{"name": "X-Vilna-Shadow", "value": "x"}]
FOREIGN = "https://cdn.example.net/a.js"
OWN = "https://www.vilnacrmtest.com/"


def scan(tmp_path: Path, name: str, content: bytes | str, token: str = TOKEN) -> int:
    path = tmp_path / "report" / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(content.encode() if isinstance(content, str) else content)
    argv = ["scan", "--service", "website", "--profile", "test"]
    argv += ["--base", str(tmp_path), "--reports", "report\n"]
    code = dv.main(argv, env={"SHADOW_TOKEN": token})
    path.unlink()
    return code


def test_a_clean_report_may_be_published(tmp_path: Path) -> None:
    line = json.dumps({"snapshot": {"request": {"url": OWN, "headers": SHADOW}}})
    for name, content in {
        "index.html": "<html></html>",
        "a.har": har(OWN, SHADOW),
        "b.har": har("https://flags.vilnacrmtest.com/", {"x-vilna-synthetic": "1"}),
        "c.har": har(FOREIGN, [{"name": "Accept", "value": "*/*"}, "odd"]),
        "d.har": har(FOREIGN, None),
        "e.network": f"{line}\n\n{line}\n",
        "f.zip": packed(trace__network=line),
        "g.json": f"{line}\n{line}",
        "h.zip": packed(empty__json=""),
        "i.har": har("/api/users", SHADOW),
    }.items():
        assert scan(tmp_path, name, content) == 0, name


@pytest.mark.parametrize("header", sorted(dv.HEADERS))
def test_a_header_on_a_foreign_host_is_found(tmp_path: Path, header: str) -> None:
    listed = [{"name": header.title(), "value": "1"}]
    line = json.dumps({"snapshot": {"request": {"url": FOREIGN, "headers": listed}}})
    archive = packed(trace__network=line)
    page = f'x = "data:application/zip;base64,{base64.b64encode(archive).decode()}"'
    for name, content in {
        "a.har": har(FOREIGN, listed),
        "b.HAR": har(FOREIGN, {header: "1"}),
        "c.trace": f"{line}\n{line}",
        "d.zip": archive,
        "e.zip": packed(inner__zip=archive),
        "e.bin": b"some bytes before" + archive,
        "index.html": page,
        # A name that only starts like one of our hosts.
        "f.har": har("https://vilnacrmtest.com.example.net/", listed),
        "g.har": har("https://[broken", listed),
        "h.har": har("//cdn.example.net/a.js", listed),
        "j.har": har("https://cdn.example.net\\@vilnacrmtest.com/", listed),
        "k.har": har("/\\cdn.example.net/", listed),
        "i.json": f"{line}\n{line}",
    }.items():
        assert scan(tmp_path, name, content, token="") == 1, name


def test_the_token_is_found_wherever_it_is_and_never_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for name, content in {
        "log.txt": f"header {TOKEN}",
        "a.har": har(OWN, [{"name": "x-vilna-shadow", "value": TOKEN}]),
        "b.zip": packed(a__txt=TOKEN),
        "upper.txt": TOKEN.upper(),
        "utf16.txt": TOKEN.encode("utf-16-le"),
        "utf16be.txt": TOKEN.encode("utf-16-be"),
        **{
            f"base64-{before}-{after}.txt": base64.b64encode(
                b"x" * before + TOKEN.encode() + b"y" * after
            )
            for before in range(5)
            for after in range(3)
        },
    }.items():
        assert scan(tmp_path, name, content) == 1, name
    text = capsys.readouterr()
    assert "holds the shadow token" in text.err
    assert TOKEN not in text.err + text.out


@pytest.mark.parametrize("token", [TOKEN + "\n", TOKEN[:-1], TOKEN.upper()])
def test_a_broken_token_is_refused_and_never_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], token: str
) -> None:
    assert scan(tmp_path, "log.txt", "nothing", token=token) == 1
    text = capsys.readouterr()
    assert "must be 64 characters" in text.err
    assert token.strip() not in text.err + text.out


def test_a_report_that_cannot_be_read_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def damaged(method: int, at: int) -> bytes:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", method) as archive:
            archive.writestr("a.txt", bytes(range(256)) * 9)
        data = bytearray(buffer.getvalue())
        data[at] ^= 0xFF
        return bytes(data)

    # The data starts after 30 bytes and the name; LZMA has a header of 9 bytes.
    deflated, lzma = zipfile.ZIP_DEFLATED, zipfile.ZIP_LZMA
    deep = packed(a__txt="x")
    for _ in range(dv.MAX_DEPTH + 1):
        deep = packed(inner__zip=deep)
    for name, content in {
        "a.har": "{",
        "a.trace": '{"a": 1}\n{',
        "a.ndjson": "{",
        "a.har.gz": b"\x1f\x8b...",
        "a.har.bz2": b"BZh9...",
        "c.zip": damaged(deflated, 35),
        "d.zip": damaged(lzma, 44),
        "e.zip": damaged(deflated, -6),
        "a.zip": "no archive",
        "b.zip": deep,
        "a.html": "data:application/zip;base64,abc",
    }.items():
        assert scan(tmp_path, name, content) == 1, name
    monkeypatch.setattr(dv, "MAX_FILE", 100)
    assert scan(tmp_path, "large.txt", "x" * 101) == 1
    assert scan(tmp_path, "bomb.zip", b"") == 1
    with pytest.raises(dv.LeakError, match="too large"):
        list(dv._members("bomb.zip", packed(a__txt="x" * 101)))


def test_a_link_is_refused(tmp_path: Path) -> None:
    (tmp_path / "link").symlink_to(tmp_path)
    with pytest.raises(dv.LeakError, match="is a link"):
        dv.scan([tmp_path / "link"], "", HOSTS)


def test_one_file_and_a_missing_folder_are_fine(tmp_path: Path) -> None:
    (tmp_path / "a.log").write_text("x")
    paths = dv.report_paths("a.log\n\n missing \n", tmp_path)
    assert dv.scan(paths, TOKEN, HOSTS) == 1


@pytest.mark.parametrize(
    "line", ["../x", "/etc", "a*", "!a", ".", "a/../..", "~/x", "rep\\orts"]
)
def test_a_report_path_stays_inside_the_repository(tmp_path: Path, line: str) -> None:
    with pytest.raises(dv.LeakError):
        dv.report_paths(line, tmp_path)
