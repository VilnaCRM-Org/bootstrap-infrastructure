"""Commit statuses that show how far a release is (E36)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import deploy_status as ds  # noqa: E402
import release_record as rr  # noqa: E402

REPO = "VilnaCRM-Org/website"
MAIN, SOURCE, PROD = ("a" * 40, "b" * 40, "c" * 40)
DIGEST = "sha256:" + "1" * 64
RECORD = rr.ReleaseRecord("website", SOURCE, DIGEST, "1.0.0", DIGEST)
PASSED = ds.Verdict("success", "passed", "https://run")


class FakeGitHub:
    """The branches, files, tags and statuses of the service."""

    def __init__(self) -> None:
        self.files = {MAIN: RECORD.render(), PROD: RECORD.render()}
        self.prod: str | None = PROD
        self.tags: list[str] = [f"healthy-{PROD}"]
        self.shown: dict[str, list[dict[str, Any]]] = {}
        self.written: list[tuple[str, dict[str, Any]]] = []

    def branch(self, repo: str, name: str) -> str | None:
        assert repo == REPO
        return MAIN if name == "main" else self.prod

    def file(self, repo: str, path: str, commit: str) -> tuple[str, str]:
        assert (repo, path) == (REPO, rr.RELEASE_PATH)
        return self.files[commit], "blob"

    def call(self, method: str, path: str, payload: Any = None) -> Any:
        tail = path.removeprefix(f"repos/{REPO}/")
        if method == "POST":
            sha = tail.removeprefix("statuses/")
            self.written.append((sha, payload))
            self.shown.setdefault(sha, []).append({"target_url": None, **payload})
            return {}
        if tail.startswith("git/matching-refs/"):
            return [
                {"ref": f"refs/tags/prod/{tag}", "object": {"sha": PROD}}
                for tag in self.tags
            ]
        if tail.endswith("/status?per_page=100"):
            return {"statuses": self.shown.get(tail.split("/")[1], [])}
        if tail.startswith("commits?sha="):
            date = {"committer": {"date": "1970-01-01T00:16:40Z"}}
            return [{"sha": tail.partition("=")[2][:40], "commit": date}]
        raise AssertionError(path)


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    fake = FakeGitHub()

    def deployed(_github: Any, repo: str, commit: str, now: int) -> ds.Verdict:
        assert (repo, commit, now) == (REPO, MAIN, 5000)
        return PASSED

    def cross(_github: Any, since: int, now: int) -> ds.Verdict:
        assert (since, now) == (1000, 5000)
        return ds.Verdict("pending", "x" * 200, "https://e2e")

    monkeypatch.setattr(ds, "deployed", deployed)
    monkeypatch.setattr(ds, "cross_service", cross)
    monkeypatch.setattr(
        ds,
        "published",
        lambda _g, _r, sha, _n: (
            ds.Verdict("failure", "publish.yml ended as failure")
            if sha == MAIN
            else PASSED
        ),
    )
    monkeypatch.setattr(ds.time, "time", lambda: 5000.5)
    return fake


def write(github: FakeGitHub) -> dict[tuple[str, str], str]:
    reader: Any = github
    ds.write(ds.Reader(reader, "website", 5000), reader)
    return {(sha, item["context"]): item["state"] for sha, item in github.written}


def test_every_state_is_shown_on_the_released_commit(github: FakeGitHub) -> None:
    assert write(github) == {
        # The head of main shows its own red publish; nothing of it is released.
        (MAIN, "deploy/ci"): "failure",
        (SOURCE, "deploy/ci"): "success",
        (SOURCE, "deploy/verify"): "success",
        (SOURCE, "deploy/test-e2e"): "pending",
        (SOURCE, "deploy/prod"): "success",
    }
    texts = {item["context"]: item for _sha, item in github.written}
    assert len(texts["deploy/test-e2e"]["description"]) == ds.MAX_TEXT
    assert texts["deploy/verify"]["target_url"] == "https://run"
    assert "target_url" not in texts["deploy/prod"]


def test_an_unchanged_status_is_not_written_again(github: FakeGitHub) -> None:
    write(github)
    github.written.clear()
    assert write(github) == {}
    github.tags = [f"failed-{PROD}"]
    assert write(github) == {(SOURCE, "deploy/prod"): "failure"}
    assert github.written[0][1]["description"] == "the release is failed in prod"


def test_a_status_without_text_is_replaced(github: FakeGitHub) -> None:
    empty = {"state": "success", "description": None, "target_url": None}
    github.shown[SOURCE] = [{**empty, "context": "deploy/prod"}]
    assert write(github)[SOURCE, "deploy/prod"] == "success"


def test_a_suite_without_a_run_has_no_status(
    github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    none = ds.Verdict("failure", "no run")
    monkeypatch.setattr(ds, "deployed", lambda *_args: none)
    monkeypatch.setattr(ds, "cross_service", lambda *_args: none)
    names = {name for _sha, name in write(github)}
    assert names == {"deploy/ci", "deploy/prod"}


def test_a_release_that_was_rolled_back_is_red(
    github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The branch is A, the bad B, and A again."""
    bad = rr.ReleaseRecord("website", "d" * 40, DIGEST, "1.0.0", DIGEST)
    line = [(PROD, RECORD), ("e" * 40, bad), ("f" * 40, RECORD)]
    real = ds.Releases.history

    def history(self: Any, commit: str, **options: Any) -> Any:
        return line if commit == PROD else real(self, commit, **options)

    monkeypatch.setattr(ds.Releases, "history", history)
    states = write(github)
    assert states["d" * 40, "deploy/prod"] == "failure"
    assert states[SOURCE, "deploy/prod"] == "success"


def test_prod_waits_for_its_verdict(github: FakeGitHub) -> None:
    github.tags = []
    assert write(github)[SOURCE, "deploy/prod"] == "pending"


def test_a_service_without_a_release_shows_only_its_publish(
    github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    github.files[MAIN] = rr.placeholder("website")
    github.prod = None
    assert write(github) == {(MAIN, "deploy/ci"): "failure"}
    monkeypatch.setattr(ds, "published", lambda *_args: None)
    github.written.clear()
    github.shown.clear()
    assert write(github) == {}


def test_a_release_of_the_head_is_shown_once(github: FakeGitHub) -> None:
    record = rr.ReleaseRecord("website", MAIN, DIGEST, "1.0.0", DIGEST)
    github.files[MAIN] = record.render()
    write(github)
    contexts = [item["context"] for _sha, item in github.written]
    assert contexts.count("deploy/ci") == 1


def test_only_the_app_token_writes(
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    tokens: list[str] = []

    class Client:
        def __init__(self, token: str, _opener: Any) -> None:
            self.token = token

        def __getattr__(self, name: str) -> Any:
            return getattr(github, name)

        def call(self, method: str, path: str, payload: Any = None) -> Any:
            if method == "POST":
                tokens.append(self.token)
            return github.call(method, path, payload)

    monkeypatch.setattr(ds, "GitHub", Client)
    env = {"GH_TOKEN": "run", "STATUS_TOKEN": "app"}
    argv = ["--service", "website"]
    assert ds.main(argv, env=env) == 0
    assert set(tokens) == {"app"}
    assert "deploy/prod of" in capsys.readouterr().out
    assert ds.main(argv, env=env) == 0
    assert capsys.readouterr().out == "every status is up to date\n"
    assert ds.main(argv, env={"GH_TOKEN": "run"}) == 1
    assert "must be set" in capsys.readouterr().err
