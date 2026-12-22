"""Rules for the origin of released commits (S6.3, issue 438)."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _release_http as web  # noqa: E402
import _release_origin as ro  # noqa: E402
import release_record as rr  # noqa: E402

REPO = "VilnaCRM-Org/website"
OWNER = {"login": "Kravalg", "id": 9444106, "type": "User"}
APP = {"login": "vilnacrm-app[bot]", "id": 2, "type": "Bot"}
RELEASER = {"login": "vilna-release[bot]", "id": 3, "type": "Bot"}
BASE = ro.BASELINES["website"]
FILES = {
    "src/index.ts": ("100644", "code"),
    "CHANGELOG.md": ("100644", "changes"),
    "package.json": ("100644", json.dumps({"version": "1.0.0", "private": True})),
    rr.RELEASE_PATH: ("100644", "placeholder"),
}


class History:
    """A linear main of the service: every step changes some files."""

    def __init__(self) -> None:
        self.commits: list[dict[str, Any]] = []
        self.trees: dict[str, dict[str, tuple[str, str]]] = {BASE: dict(FILES)}
        self.pulls: dict[int, dict[str, Any]] = {}
        self.pushes: list[dict[str, Any]] = []
        self.truncated = False
        self.status = "ahead"

    @property
    def head(self) -> str:
        return self.commits[-1]["sha"] if self.commits else BASE

    def commit(self, changes: dict[str, tuple[str, str] | None]) -> str:
        parent, sha = self.head, f"{len(self.commits) + 1:040x}"
        self.commits.append({"sha": sha, "parents": [{"sha": parent}]})
        files = {**self.trees[parent], **changes}
        self.trees[sha] = {k: v for k, v in files.items() if v is not None}
        return sha

    def merge(
        self,
        merger: Any = OWNER,
        changes: dict[str, tuple[str, str] | None] | None = None,
        **overrides: Any,
    ) -> int:
        sha = self.commit(changes or {"src/index.ts": ("100644", self.head)})
        number = len(self.pulls) + 1
        self.pulls[number] = {
            "number": number,
            "merged": True,
            "merged_at": "2026-12-22T00:00:00Z",
            "merge_commit_sha": sha,
            "merged_by": merger,
            "auto_merge": None,
            "base": {"ref": "main", "repo": {"full_name": REPO}},
            **overrides,
        }
        return number

    def push(self, changes: dict[str, Any], **overrides: Any) -> str:
        before = self.head
        sha = self.commit(changes)
        self.pushes.append(
            {
                "after": sha,
                "before": before,
                "activity_type": "push",
                "ref": "refs/heads/main",
                "actor": APP,
                **overrides,
            }
        )
        return sha

    def file(self, repo: str, path: str, ref: str) -> tuple[str, str] | None:
        assert (repo, path) == (REPO, "package.json")
        found = self.trees[ref].get(path)
        return (found[1], "blob") if found else None

    def call(self, method: str, path: str, payload: Any = None) -> Any:
        assert method == "GET" and payload is None
        tail = path.removeprefix(f"repos/{REPO}/")
        if match := re.fullmatch(
            r"compare/(\w+)\.\.\.(\w+)\?per_page=100&page=(\d)", tail
        ):
            assert match[1] == BASE
            shas = [item["sha"] for item in self.commits]
            commits = self.commits[: shas.index(match[2]) + 1]
            start = (int(match[3]) - 1) * ro.PAGE
            return {
                "status": self.status,
                "total_commits": len(commits),
                "commits": commits[start : start + ro.PAGE],
            }
        if match := re.fullmatch(r"commits/(\w+)/pulls", tail):
            # GitHub also lists pull requests that only contain the commit.
            other = {"number": 99, "merge_commit_sha": "x", "merged_at": None}
            own = [p for p in self.pulls.values() if p["merge_commit_sha"] == match[1]]
            return [other, *own]
        if match := re.fullmatch(r"pulls/(\d+)", tail):
            return self.pulls[int(match[1])]
        if match := re.fullmatch(r"git/trees/(\w+)\?recursive=1", tail):
            tree = [
                {"path": name, "mode": mode, "sha": sha, "type": "blob"}
                for name, (mode, sha) in self.trees[match[1]].items()
            ]
            folder = {"path": "src", "mode": "040000", "sha": match[1], "type": "tree"}
            return {"truncated": self.truncated, "tree": [*tree, folder]}
        assert tail.startswith("activity?ref=refs/heads/main&activity_type=push")
        assert "&actor=vilnacrm-app%5Bbot%5D&" in tail
        return self.pushes

    def check(self) -> int:
        return ro.Origin(self, REPO).check(self.head)  # type: ignore[arg-type]


def package(**changes: Any) -> tuple[str, str]:
    return ("100644", json.dumps({"version": "1.0.0", "private": True, **changes}))


BUMP = {"CHANGELOG.md": ("100644", "more"), "package.json": package(version="1.1.0")}


def test_merges_of_the_owner_and_the_two_apps_without_code_pass() -> None:
    history = History()
    assert history.check() == 0
    history.merge()
    history.push(BUMP)
    history.merge(RELEASER, {rr.RELEASE_PATH: ("100644", "record")})
    history.push({"CHANGELOG.md": ("100644", "only the changelog")})
    history.merge()
    assert history.check() == 5


def test_every_page_of_a_long_history_is_checked() -> None:
    history = History()
    for _ in range(101):
        history.merge()
    assert history.check() == 101
    history.pulls[1]["merged_by"] = APP
    with pytest.raises(ro.OriginError, match="pull request #1 by vilnacrm-app"):
        history.check()


def test_a_later_good_merge_does_not_carry_a_bad_commit() -> None:
    history = History()
    number = history.merge(APP)
    bad = history.head
    history.merge()
    reason = (
        f"commit {bad} was merged with pull request #{number} by vilnacrm-app[bot], "
        "who is not on the list of mergers"
    )
    with pytest.raises(ro.OriginError, match=re.escape(reason)):
        history.check()


@pytest.mark.parametrize(
    "merger",
    [
        APP,
        None,
        {**OWNER, "id": 1},
        {**OWNER, "type": "Bot"},
        {"login": "vilna-release[bot]", "id": 4, "type": "User"},
    ],
)
def test_only_a_listed_person_may_merge_code(merger: Any) -> None:
    history = History()
    history.merge(merger, {rr.RELEASE_PATH: ("100644", "x"), "src/a": ("100644", "x")})
    with pytest.raises(ro.OriginError, match="not on the list of mergers"):
        history.check()


def test_the_release_app_may_merge_only_the_release_file() -> None:
    history = History()
    changes = {rr.RELEASE_PATH: ("100644", "x"), "src/a": ("100644", "x")}
    history.merge(RELEASER, changes)
    with pytest.raises(ro.OriginError, match=r"by an App and changes \['src/a'\]"):
        history.check()


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"merged": False}, "did not go to main"),
        ({"base": {"ref": "dev", "repo": {"full_name": REPO}}}, "did not go to main"),
        ({"base": {"ref": "main", "repo": {"full_name": "x/y"}}}, "did not go to main"),
        ({"auto_merge": {"enabled_by": OWNER}}, "by auto-merge"),
        ({"merged_at": None}, "has no merged pull request"),
    ],
)
def test_the_pull_request_must_be_an_ordinary_merge_to_main(
    overrides: dict[str, Any], reason: str
) -> None:
    history = History()
    history.merge(OWNER, None, **overrides)
    with pytest.raises(ro.OriginError, match=reason):
        history.check()


def test_a_commit_with_two_pull_requests_is_refused() -> None:
    history = History()
    history.merge()
    history.pulls[2] = {**history.pulls[1], "number": 2}
    with pytest.raises(ro.OriginError, match="several pull requests: \\[1, 2\\]"):
        history.check()


@pytest.mark.parametrize(
    "overrides",
    [
        {"actor": OWNER},
        {"actor": None},
        {"before": "0" * 40},
        {"after": "0" * 40},
        {"activity_type": "force_push"},
        {"ref": "refs/heads/dev"},
    ],
)
def test_a_push_counts_only_as_one_commit_of_the_app(overrides: dict[str, Any]) -> None:
    history = History()
    sha = history.push(BUMP, **overrides)
    with pytest.raises(ro.OriginError, match=f"{sha} has no merged pull request"):
        history.check()


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({**BUMP, "src/a.ts": ("100644", "x")}, r"changes \['src/a.ts'\]"),
        ({**BUMP, "src/index.ts": None}, r"changes \['src/index.ts'\]"),
        ({"CHANGELOG.md": ("120000", "changes")}, "the kind of a file"),
        ({"CHANGELOG.md": ("100755", "changes")}, "the kind of a file"),
        ({"package.json": None}, "the kind of a file"),
        ({"package.json": package(scripts={"build": "x"})}, "than the version"),
        ({"package.json": package(version="1.1.0", private=1)}, "than the version"),
        ({"package.json": package(version="$(id)")}, "than the version"),
        ({"package.json": package(version=None)}, "than the version"),
        ({"package.json": ("100644", "[]")}, "is not a JSON object"),
        ({"package.json": ("100644", "{")}, "is not a JSON object"),
    ],
)
def test_a_version_commit_may_change_nothing_else(
    changes: dict[str, Any], reason: str
) -> None:
    history = History()
    history.push(changes)
    with pytest.raises(ro.OriginError, match=reason):
        history.check()


def test_a_missing_package_file_is_refused() -> None:
    history = History()
    del history.trees[BASE]["package.json"]
    history.push(BUMP)
    with pytest.raises(ro.OriginError, match="is not a JSON object"):
        history.check()


def test_an_incomplete_answer_is_refused() -> None:
    history = History()
    history.push(BUMP)
    history.truncated = True
    with pytest.raises(ro.OriginError, match="file list of .* is incomplete"):
        history.check()


def test_the_history_must_be_one_line_from_the_baseline() -> None:
    history = History()
    history.merge()
    history.merge()
    history.commits[1]["parents"].append({"sha": "f" * 40})
    with pytest.raises(ro.OriginError, match="not a single step"):
        history.check()
    history.commits[1]["parents"] = [{"sha": "f" * 40}]
    with pytest.raises(ro.OriginError, match="not a single step"):
        history.check()


def test_a_range_that_is_not_ahead_or_too_long_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    history = History()
    history.merge()
    history.status = "diverged"
    with pytest.raises(ro.OriginError, match="not a short way ahead"):
        history.check()
    history.status = "ahead"
    monkeypatch.setattr(ro, "MAX_COMMITS", 0)
    with pytest.raises(ro.OriginError, match="is incomplete"):
        history.check()
    monkeypatch.setattr(ro, "MAX_COMMITS", 100)
    for _ in range(100):
        history.merge()
    with pytest.raises(ro.OriginError, match="not a short way ahead"):
        history.check()


def test_a_service_needs_a_baseline_and_a_full_commit() -> None:
    history: Any = History()
    with pytest.raises(ro.OriginError, match="no reviewed first commit"):
        ro.Origin(history, "VilnaCRM-Org/crm").check("1" * 40)
    with pytest.raises(ro.OriginError, match="not a full SHA"):
        ro.Origin(history, REPO).check("main")


def test_the_lists_are_short_and_hold_no_app() -> None:
    assert ro.MERGERS == {9444106: "Kravalg"}
    assert all(rr.SHA_RE.fullmatch(sha) for sha in ro.BASELINES.values())
    assert web.GITHUB_API == "https://api.github.com"
