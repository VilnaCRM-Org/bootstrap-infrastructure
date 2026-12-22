"""Moving ``deploy/prod`` (S8.7, issue 463)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _release_http as web  # noqa: E402
import prod_branch as pb  # noqa: E402
import release_record as rr  # noqa: E402

REPO = "VilnaCRM-Org/website"
MAIN = "a" * 40
S1, S2, S3 = ("1" * 40, "2" * 40, "3" * 40)
DAY = "20261222"
NOW = 1_797_940_800.0  # 2026-12-22 12:00 UTC


def record(sha: str) -> rr.ReleaseRecord:
    digests = ("sha256:" + "b" * 64, "1.2.3", "sha256:" + "c" * 64)
    return rr.ReleaseRecord("website", sha, *digests)


class Repo:
    """The git data API of the service; a commit holds one release file."""

    def __init__(self, main: str) -> None:
        self.token = "test"
        self.files = {MAIN: main}
        self.parents: dict[str, list[str]] = {}
        self.trees: dict[str, str] = {}
        self.messages: dict[str, str] = {}
        self.prod: str | None = None
        self.tags: dict[str, str] = {}
        self.fail = ""
        self.other_tags: list[str] = []

    def branch(self, repo: str, name: str) -> str | None:
        assert repo == REPO
        return {"main": MAIN, "deploy/prod": self.prod}[name]

    def file(self, repo: str, path: str, commit: str) -> tuple[str, str] | None:
        assert (repo, path) == (REPO, rr.RELEASE_PATH)
        return self.files[commit], "blob"

    def call(self, method: str, path: str, payload: Any = None) -> Any:
        tail = path.removeprefix(f"repos/{REPO}/git/")
        if self.fail and self.fail in f"{method} {tail}":
            raise web.HttpError(422, tail)
        if method == "GET":
            return self._tags(tail)
        return getattr(self, f"_{method.lower()}_{tail.partition('/')[0]}")(payload)

    def _tags(self, tail: str) -> list[dict[str, Any]]:
        prefix = "matching-refs/tags/prod/?per_page=100&page="
        assert tail.startswith(prefix)
        start = (int(tail.removeprefix(prefix)) - 1) * 100
        names = [*self.tags.items(), *((name, MAIN) for name in self.other_tags)]
        page = names[start : start + 100]
        return [{"ref": name, "object": {"sha": sha}} for name, sha in page]

    def _post_trees(self, payload: Any) -> Any:
        # No base tree: the branch holds only this file.
        assert list(payload) == ["tree"]
        (entry,) = payload["tree"]
        content = entry.pop("content")
        assert entry == {"path": rr.RELEASE_PATH, "mode": "100644", "type": "blob"}
        tree = f"tree-{len(self.trees)}"
        self.trees[tree] = content
        return {"sha": tree}

    def _post_commits(self, payload: Any) -> Any:
        sha = f"{len(self.parents) + 1:040x}"
        self.parents[sha] = payload["parents"]
        self.files[sha] = self.trees[payload["tree"]]
        self.messages[sha] = payload["message"]
        return {"sha": sha}

    def _post_refs(self, payload: Any) -> None:
        if payload["ref"] == "refs/heads/deploy/prod":
            assert self.prod is None
            self.prod = payload["sha"]
        else:
            assert payload["ref"] not in self.tags
            self.tags[payload["ref"]] = payload["sha"]

    def _patch_refs(self, payload: Any) -> None:
        assert payload["force"] is False
        if self.parents[payload["sha"]] != [self.prod]:
            raise web.HttpError(422, "not a fast forward")
        self.prod = payload["sha"]


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch) -> Repo:
    found = Repo(record(S1).render())

    def client(token: str, _opener: Any) -> Repo:
        found.token = token
        return found

    monkeypatch.setattr(pb, "GitHub", client)
    return found


def promote(
    repo: Repo, tmp_path: Path, sha: str, prod: str | None, **env: str
) -> tuple[int, Path]:
    path = tmp_path / "plan.json"
    path.write_text(pb.Promotion(record(sha), prod).dump(), encoding="utf-8")
    argv = ["promote", "--service", "website", "--plan", str(path)]
    return pb.main(argv, {"GH_TOKEN": "test", **env}, now=NOW), path


def test_the_first_promotion_creates_a_branch_with_one_file(
    repo: Repo, tmp_path: Path, capsys: Any
) -> None:
    assert promote(repo, tmp_path, S1, None)[0] == 0
    assert repo.prod is not None
    assert repo.parents[repo.prod] == []
    assert repo.files[repo.prod] == record(S1).render()
    assert repo.messages[repo.prod] == f"chore(#463): deploy {S1}"
    assert repo.tags == {f"refs/tags/prod/{DAY}.1": repo.prod}
    text = f"{S1} goes to prod as refs/tags/prod/{DAY}.1\n"
    assert capsys.readouterr().out == text


def test_the_next_promotion_follows_the_current_commit(
    repo: Repo, tmp_path: Path
) -> None:
    promote(repo, tmp_path, S1, None)
    first = repo.prod
    repo.files[MAIN] = record(S2).render()
    assert promote(repo, tmp_path, S2, first)[0] == 0
    assert repo.prod is not None and repo.parents[repo.prod] == [first]
    assert repo.tags == {
        f"refs/tags/prod/{DAY}.1": first,
        f"refs/tags/prod/{DAY}.2": repo.prod,
    }


def test_a_missing_tag_is_made_up_for(repo: Repo, tmp_path: Path) -> None:
    repo.fail = "POST refs"
    first = repo.prod = "f" * 40
    repo.files[first] = record(S1).render()
    repo.files[MAIN] = record(S2).render()
    assert promote(repo, tmp_path, S2, first)[0] == 1
    assert repo.prod == first and repo.tags == {}
    repo.fail = ""
    assert promote(repo, tmp_path, S2, first)[0] == 0
    assert list(repo.tags.values()) == [first, repo.prod]


@pytest.mark.parametrize("planned", [None, "e" * 40])
def test_a_plan_for_another_state_of_prod_is_refused(
    repo: Repo, tmp_path: Path, capsys: Any, planned: str | None
) -> None:
    repo.prod = "f" * 40
    assert promote(repo, tmp_path, S1, planned)[0] == 1
    assert "deploy/prod moved after the plan" in capsys.readouterr().err
    assert repo.parents == {} and repo.tags == {}


def test_a_release_that_main_has_withdrawn_is_refused(
    repo: Repo, tmp_path: Path, capsys: Any
) -> None:
    for text in (record(S2).render(), rr.placeholder("website"), "edited"):
        repo.files[MAIN] = text
        assert promote(repo, tmp_path, S1, None)[0] == 1
        assert "::error::" in capsys.readouterr().err
    assert repo.prod is None


def test_two_runs_cannot_overwrite_each_other(repo: Repo) -> None:
    branch = pb.ProdBranch(repo, "website")  # type: ignore[arg-type]
    first = branch.advance(None, record(S1), "x")
    branch.advance(first, record(S2), "x")
    with pytest.raises(web.HttpError):
        branch.advance(first, record(S3), "x")


def test_tags_are_numbered_per_day_and_strange_ones_do_not_count(repo: Repo) -> None:
    branch = pb.ProdBranch(repo, "website")  # type: ignore[arg-type]
    repo.other_tags = ["refs/tags/prod/20261222.x", "refs/tags/prod/20261222.09"]
    repo.tags = {f"refs/tags/prod/20261221.{n}": f"{n:040x}" for n in range(1, 151)}
    repo.tags["refs/tags/prod/20261222.9"] = "9" * 40
    repo.tags["refs/tags/prod/20261222.10"] = "8" * 40
    assert branch.tag("7" * 40, DAY) == "refs/tags/prod/20261222.11"
    # A tagged commit keeps its tag, also when it is on the second page.
    assert branch.tag(f"{150:040x}", DAY) == "refs/tags/prod/20261221.150"
    assert len(repo.tags) == 153


def test_the_plan_must_be_for_the_service(tmp_path: Path, repo: Repo) -> None:
    _code, path = promote(repo, tmp_path, S1, "e" * 40)
    plan = pb.load_promotion(path.read_text(encoding="utf-8"))
    assert plan == pb.Promotion(record(S1), "e" * 40)
    with pytest.raises(pb.RefusedError, match="for another service"):
        pb.ProdBranch(repo, "crm").promote(plan, DAY)  # type: ignore[arg-type]
    document = json.loads(plan.dump())
    document["record"]["source_sha"] = "main"
    with pytest.raises(rr.RecordError, match="invalid source-sha"):
        pb.load_promotion(json.dumps(document))


def test_a_token_and_a_valid_service_are_required(
    repo: Repo, tmp_path: Path, capsys: Any
) -> None:
    code, path = promote(repo, tmp_path, S1, None, GH_TOKEN="")
    assert code == 1 and "GH_TOKEN is not set" in capsys.readouterr().err
    argv = ["promote", "--service", "../x", "--plan", str(path)]
    assert pb.main(argv, {"GH_TOKEN": "test"}) == 1
    assert "invalid service" in capsys.readouterr().err
