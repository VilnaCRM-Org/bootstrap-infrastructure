"""Moving ``deploy/prod`` (S8.7, issue 463)."""

from __future__ import annotations

import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _release_http as web  # noqa: E402
import _run_plan as rn  # noqa: E402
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
        self.lost = False
        self.other_tags: list[str] = []
        # Answers of the issue list, one per read; the last one stays.
        self.issues: list[Any] = [[]]
        self.order = [S1, S2, S3]
        self.wrote_at: list[str] = []

    def branch(self, repo: str, name: str) -> str | None:
        assert repo == REPO
        return {"main": MAIN, "deploy/prod": self.prod}[name]

    def file(self, repo: str, path: str, commit: str) -> tuple[str, str] | None:
        assert (repo, path) == (REPO, rr.RELEASE_PATH)
        return self.files[commit], "blob"

    def call(self, method: str, path: str, payload: Any = None) -> Any:
        tail = path.removeprefix(f"repos/{REPO}/").removeprefix("git/")
        self.wrote_at.append(f"{method} {tail}")
        if self.fail and self.fail in f"{method} {tail}":
            raise web.HttpError(422, tail)
        if method == "GET":
            return self._get(tail)
        return getattr(self, f"_{method.lower()}_{tail.partition('/')[0]}")(payload)

    def _get(self, tail: str) -> Any:
        if tail.startswith("issues/"):
            assert tail.endswith("/events?per_page=100&page=1")
            return []
        if tail == "issues?state=all&labels=hold-prod&per_page=100&page=1":
            return self.issues.pop(0) if len(self.issues) > 1 else self.issues[0]
        if tail.startswith("compare/"):
            return self._compare(*tail.removeprefix("compare/").split("..."))
        if tail.startswith("commits?"):
            head, path = tail.removeprefix("commits?sha=").split("&")[:2]
            assert path == f"path={rr.RELEASE_PATH}"
            return [{"sha": item} for item in self._line(head)]
        return self._tags(tail)

    def _line(self, commit: str) -> list[str]:
        """The commit and everything before it, newest first."""
        found = [commit]
        while self.parents.get(found[-1]):
            found += self.parents[found[-1]]
        return found

    def _compare(self, base: str, head: str) -> dict[str, Any]:
        line = self.order
        if base in self.parents and head in self.parents:
            line = self._line(head)[::-1]
        if base not in line or head not in line:
            raise web.HttpError(404, "compare")
        ahead = line.index(head) > line.index(base)
        return {"status": "ahead" if ahead else "behind"}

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
            self._lose_answer()
        else:
            assert payload["ref"] not in self.tags
            self.tags[payload["ref"]] = payload["sha"]

    def _patch_refs(self, payload: Any) -> None:
        assert payload["force"] is False
        if self.parents[payload["sha"]] != [self.prod]:
            raise web.HttpError(422, "not a fast forward")
        self.prod = payload["sha"]
        self._lose_answer()

    def _lose_answer(self) -> None:
        """Fail after the branch has moved, when a test asks for it."""
        if self.lost:
            raise web.HttpError(0, "the answer was lost")


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch) -> Repo:
    found = Repo(record(S1).render())

    def client(token: str, _opener: Any) -> Repo:
        found.token = token
        return found

    monkeypatch.setattr(pb, "GitHub", client)
    return found


RUN = {"GITHUB_RUN_ID": "77", "GITHUB_RUN_ATTEMPT": "1", "GH_TOKEN": "test"}


def promote(
    repo: Repo, tmp_path: Path, sha: str, prod: str | None, **env: str
) -> tuple[int, Path]:
    """Run ``promote`` one minute after the plan was made."""
    path = tmp_path / "plan.json"
    plan = asdict(pb.Promotion(record(sha), prod))
    path.write_text(rn.seal(plan, RUN, NOW - 60), encoding="utf-8")
    argv = ["promote", "--service", "website", "--plan", str(path)]
    return pb.main(argv, {**RUN, **env}, now=NOW), path


def rollback(repo: Repo, *flags: str) -> int:
    argv = ["rollback", "--service", "website", *flags]
    return pb.main(argv, {"GH_TOKEN": "test"}, now=NOW)


def deploy(repo: Repo, tmp_path: Path, *shas: str) -> list[str]:
    """Promote one release after the other; return the commits of the branch."""
    found = []
    for sha in shas:
        repo.files[MAIN] = record(sha).render()
        assert promote(repo, tmp_path, sha, repo.prod)[0] == 0
        assert repo.prod is not None
        found.append(repo.prod)
    return found


def test_the_first_promotion_creates_a_branch_with_one_file(
    repo: Repo, tmp_path: Path, capsys: Any
) -> None:
    assert promote(repo, tmp_path, S1, None)[0] == 0
    assert repo.prod is not None
    assert repo.parents[repo.prod] == []
    assert repo.files[repo.prod] == record(S1).render()
    assert repo.messages[repo.prod] == f"chore: deploy {S1}"
    assert repo.tags == {f"refs/tags/prod/{DAY}.1": repo.prod}
    text = f"{S1} goes to prod as refs/tags/prod/{DAY}.1\n"
    assert capsys.readouterr().out.endswith(f"None is replaced by {repo.prod}\n{text}")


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


def test_a_lost_answer_is_not_a_failed_deployment(repo: Repo, tmp_path: Path) -> None:
    repo.lost = True
    first, second = deploy(repo, tmp_path, S1, S2)
    assert repo.parents[second] == [first]
    assert list(repo.tags.values()) == [first, second]


def test_a_real_error_of_the_move_fails_the_run(
    repo: Repo, tmp_path: Path, capsys: Any
) -> None:
    (first,) = deploy(repo, tmp_path, S1)
    repo.files[MAIN] = record(S2).render()
    repo.fail = "PATCH refs"
    assert promote(repo, tmp_path, S2, first)[0] == 1
    assert "HTTP 422" in capsys.readouterr().err
    assert repo.prod == first and len(repo.tags) == 1


def test_a_failed_tag_does_not_hide_the_deployment(
    repo: Repo, tmp_path: Path, capsys: Any
) -> None:
    (first,) = deploy(repo, tmp_path, S1)
    repo.files[MAIN] = record(S2).render()
    # The branch moves with PATCH, so only the tag fails.
    repo.fail = "POST refs"
    assert promote(repo, tmp_path, S2, first)[0] == 0
    assert "the next deployment adds the tag" in capsys.readouterr().out
    second = repo.prod
    assert second != first and len(repo.tags) == 1
    repo.fail = ""
    assert rollback(repo) == 0
    assert list(repo.tags.values()) == [first, second, repo.prod]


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


def test_two_runs_cannot_overwrite_each_other(repo: Repo, tmp_path: Path) -> None:
    (first,) = deploy(repo, tmp_path, S1)
    repo.files[MAIN] = record(S2).render()
    real = repo.branch

    def slow(name: str, branch: str) -> str | None:
        # The branch moves right after this run has read it.
        found = real(name, branch)
        if branch == "deploy/prod":
            repo.prod = "e" * 40
        return found

    repo.branch = slow  # type: ignore[method-assign]
    assert promote(repo, tmp_path, S2, first)[0] == 1
    assert repo.prod == "e" * 40 and len(repo.tags) == 1


def test_a_hold_that_opens_after_the_plan_stops_the_write(
    repo: Repo, tmp_path: Path, capsys: Any
) -> None:
    repo.issues = [[{"number": 5}]]
    assert promote(repo, tmp_path, S1, None)[0] == 1
    assert "hold-prod issues: [5]" in capsys.readouterr().err
    assert repo.prod is None and repo.tags == {}
    # Nothing but the move of the branch and its tag comes after the question.
    repo.issues = [[]]
    repo.wrote_at.clear()
    deploy(repo, tmp_path, S1)
    asked = next(n for n, item in enumerate(repo.wrote_at) if "issues?" in item)
    assert [item.split("?")[0] for item in repo.wrote_at[asked + 1 :]] == [
        "POST refs",
        "GET matching-refs/tags/prod/",
        "POST refs",
    ]


@pytest.mark.parametrize("answer", [None, {}, {"message": "x"}, "", 0])
def test_an_unclear_answer_about_holds_stops_the_write(
    repo: Repo, tmp_path: Path, capsys: Any, answer: Any
) -> None:
    repo.issues = [answer]
    assert promote(repo, tmp_path, S1, None)[0] == 1
    assert "it is unclear whether" in capsys.readouterr().err
    assert repo.prod is None


def test_an_error_while_the_hold_is_read_stops_the_write(
    repo: Repo, tmp_path: Path, capsys: Any
) -> None:
    repo.fail = "GET issues"
    assert promote(repo, tmp_path, S1, None)[0] == 1
    assert "HTTP 422" in capsys.readouterr().err
    assert repo.prod is None


@pytest.mark.parametrize(
    ("env", "reason"),
    [
        ({"GITHUB_RUN_ATTEMPT": "2"}, "the plan is of run 77.1, this is run 77.2"),
        ({"GITHUB_RUN_ID": "78"}, "the plan is of run 77.1, this is run 78.1"),
        ({"GITHUB_RUN_ID": ""}, "GITHUB_RUN_ID and GITHUB_RUN_ATTEMPT are not set"),
    ],
)
def test_a_plan_is_good_for_one_attempt_of_one_run(
    repo: Repo, tmp_path: Path, capsys: Any, env: dict[str, str], reason: str
) -> None:
    assert promote(repo, tmp_path, S1, None, **env)[0] == 1
    assert reason in capsys.readouterr().err
    assert repo.wrote_at == []


def test_an_old_plan_is_refused(repo: Repo, tmp_path: Path, capsys: Any) -> None:
    _code, path = promote(repo, tmp_path, S1, "e" * 40)
    argv = ["promote", "--service", "website", "--plan", str(path)]
    repo.wrote_at.clear()
    assert pb.main(argv, RUN, now=NOW + rn.MAX_AGE) == 1
    assert "the plan is too old" in capsys.readouterr().err
    assert repo.wrote_at == []


def test_a_rollback_goes_to_the_release_before(
    repo: Repo, tmp_path: Path, capsys: Any
) -> None:
    deploy(repo, tmp_path, S1, S2, S3)
    capsys.readouterr()
    for old, new, number in ((S3, S2, 4), (S2, S1, 5)):
        before = repo.prod
        assert rollback(repo) == 0
        # A release that was rolled back never returns by itself.
        name = f"refs/tags/prod/{DAY}.{number}"
        text = f"\n{old} is replaced by {new} as {name}\n"
        assert capsys.readouterr().out.endswith(text)
        assert repo.prod is not None and repo.parents[repo.prod] == [before]
        assert repo.files[repo.prod] == record(new).render()
        assert repo.tags[name] == repo.prod
    assert rollback(repo) == 1
    assert "no other tagged release" in capsys.readouterr().err


def test_a_rollback_works_under_a_hold(repo: Repo, tmp_path: Path) -> None:
    deploy(repo, tmp_path, S1, S2)
    repo.wrote_at.clear()
    repo.issues = [[{"number": 5}]]
    assert rollback(repo) == 0
    assert repo.prod and repo.files[repo.prod] == record(S1).render()
    assert not any("issues" in item for item in repo.wrote_at)


def test_a_rollback_does_not_ask_for_holds_at_all(repo: Repo, tmp_path: Path) -> None:
    deploy(repo, tmp_path, S1, S2)
    repo.fail = "GET issues"
    assert rollback(repo, "--tag", f"prod/{DAY}.1") == 0
    assert repo.prod and repo.files[repo.prod] == record(S1).render()


def test_an_automatic_rollback_replaces_only_what_it_watched(
    repo: Repo, tmp_path: Path
) -> None:
    first, second = deploy(repo, tmp_path, S1, S2)
    branch = pb.ProdBranch(repo, "website")  # type: ignore[arg-type]
    with pytest.raises(pb.RefusedError, match="moved on"):
        branch.rollback("", DAY, first)
    assert repo.prod == second
    assert S1 in branch.rollback("", DAY, second)


def test_every_deployment_has_one_state(repo: Repo, tmp_path: Path) -> None:
    branch = pb.ProdBranch(repo, "website")  # type: ignore[arg-type]
    first, second = deploy(repo, tmp_path, S1, S2)
    assert branch.state(first) == branch.state(second) == ""
    branch.mark(first, pb.HEALTHY)
    assert branch.state(first) == "healthy" and branch.state(second) == ""
    # A tag with the right name on another commit proves nothing.
    repo.tags[f"refs/tags/prod/healthy-{second}"] = first
    assert branch.state(second) == ""
    # A rollback is possible in every state, and it needs a verdict of its own.
    assert rollback(repo) == 0
    assert repo.prod and branch.state(repo.prod) == ""
    assert branch.is_rollback(repo.prod) and not branch.is_rollback(second)
    assert not branch.is_rollback(first)
    assert repo.files[repo.prod] == record(S1).render()
    # Only deployments count as a target; the verdicts are no deployments.
    assert rollback(repo, "--tag", f"prod/healthy-{first}") == 1
    branch.mark(repo.prod, pb.FAILED)
    assert branch.state(repo.prod) == "failed"


def test_a_release_that_was_replaced_or_failed_never_comes_back(
    repo: Repo, tmp_path: Path, capsys: Any
) -> None:
    branch = pb.ProdBranch(repo, "website")  # type: ignore[arg-type]
    deploy(repo, tmp_path, S1, S2)
    assert rollback(repo) == 0
    assert rollback(repo, "--tag", f"prod/{DAY}.2") == 1
    assert "failed in prod or was rolled back" in capsys.readouterr().err
    # The next release failed and was not replaced: neither it nor S2 is a target.
    deploy(repo, tmp_path, S3)
    assert repo.prod
    third = repo.prod
    branch.mark(third, pb.FAILED)
    assert rollback(repo, "--tag", f"prod/{DAY}.2") == 1
    assert rollback(repo) == 0
    assert repo.files[repo.prod] == record(S1).render()
    assert rollback(repo, "--tag", f"prod/{DAY}.4") == 1
    assert capsys.readouterr().err.count("failed in prod or was rolled back") == 2


def test_a_failed_rollback_does_not_taint_its_release(
    repo: Repo, tmp_path: Path
) -> None:
    branch = pb.ProdBranch(repo, "website")  # type: ignore[arg-type]
    deploy(repo, tmp_path, S1, S2)
    assert rollback(repo) == 0 and repo.prod
    branch.mark(repo.prod, pb.FAILED)
    deploy(repo, tmp_path, S3)
    assert rollback(repo) == 0
    assert repo.files[repo.prod] == record(S1).render()


def test_a_first_release_that_failed_is_no_target(repo: Repo, tmp_path: Path) -> None:
    branch = pb.ProdBranch(repo, "website")  # type: ignore[arg-type]
    (first,) = deploy(repo, tmp_path, S1)
    branch.mark(first, pb.FAILED)
    deploy(repo, tmp_path, S2)
    assert rollback(repo) == 1
    assert rollback(repo, "--tag", f"prod/{DAY}.1") == 1


def test_an_unclear_state_is_an_error(repo: Repo, tmp_path: Path) -> None:
    (first,) = deploy(repo, tmp_path, S1)
    repo.fail = "GET matching-refs"
    with pytest.raises(web.HttpError):
        pb.ProdBranch(repo, "website").state(first)  # type: ignore[arg-type]


def test_a_named_tag_must_be_a_deployment(
    repo: Repo, tmp_path: Path, capsys: Any
) -> None:
    _first, _second, head = deploy(repo, tmp_path, S1, S2, S3)
    # A tag beside the branch, for example one that a person made.
    repo.tags["refs/tags/prod/20261201.1"] = MAIN
    for name in (
        "prod/20261201.1",
        "prod/20261222.9",
        "prod/latest",
        "v1.0.0",
        "refs/tags/prod/20261222.1",
        "../x",
    ):
        assert rollback(repo, "--tag", name) == 1
        assert "has no such tag" in capsys.readouterr().err
    assert rollback(repo, "--tag", f"prod/{DAY}.3") == 1
    assert "no other tagged release" in capsys.readouterr().err
    assert repo.prod == head
    assert rollback(repo, "--tag", f"prod/{DAY}.1") == 0
    assert repo.files[repo.prod] == record(S1).render()


def test_only_a_tagged_deployment_comes_back(repo: Repo, tmp_path: Path) -> None:
    first, second, _third = deploy(repo, tmp_path, S1, S2, S3)
    repo.tags = {name: sha for name, sha in repo.tags.items() if sha != second}
    assert rollback(repo) == 0
    assert repo.prod and repo.files[repo.prod] == record(S1).render()
    assert first in repo.tags.values()


def test_there_is_nothing_to_roll_back_before_the_first_promotion(
    repo: Repo, capsys: Any
) -> None:
    assert rollback(repo) == 1
    repo.prod = "f" * 40
    repo.files[repo.prod] = rr.placeholder("website")
    assert rollback(repo) == 1
    assert capsys.readouterr().err.count("deploy/prod holds no release") == 2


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


def test_the_plan_must_be_for_the_service(repo: Repo) -> None:
    plan = pb.Promotion(record(S1), "e" * 40)
    document = asdict(plan)
    assert pb.load_promotion(document) == plan
    with pytest.raises(pb.RefusedError, match="for another service"):
        pb.ProdBranch(repo, "crm").promote(plan, DAY)  # type: ignore[arg-type]
    document["record"]["source_sha"] = "main"
    with pytest.raises(rr.RecordError, match="invalid source-sha"):
        pb.load_promotion(document)


def test_a_token_and_a_valid_service_are_required(
    repo: Repo, tmp_path: Path, capsys: Any
) -> None:
    code, path = promote(repo, tmp_path, S1, None, GH_TOKEN="")
    assert code == 1 and "GH_TOKEN is not set" in capsys.readouterr().err
    argv = ["promote", "--service", "../x", "--plan", str(path)]
    assert pb.main(argv, {"GH_TOKEN": "test"}) == 1
    assert "invalid service" in capsys.readouterr().err
