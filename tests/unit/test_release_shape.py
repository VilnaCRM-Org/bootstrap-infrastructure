"""Who may change ``release.yaml`` in a service, and how (S8.3, issue 459)."""

from __future__ import annotations

import base64
import io
import json
import sys
import urllib.error
from email.message import Message
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import release_record as rr  # noqa: E402
import release_shape as rs  # noqa: E402

REPO = "VilnaCRM-Org/website"
BASE, HEAD, OLD, NEW = ("a" * 40, "b" * 40, "1" * 40, "2" * 40)
WORKFLOW = ROOT / ".github/workflows/service-ci.yml"


def record(sha: str) -> str:
    digests = ("sha256:" + "b" * 64, "1.2.3", "sha256:" + "c" * 64)
    return rr.ReleaseRecord("website", sha, *digests).render()


class Api:
    """Answers like GitHub for pull request 7."""

    def __init__(self) -> None:
        self.pull: dict[str, Any] = {
            "number": 7,
            "user": {"login": rs.RELEASE_BOT},
            "changed_files": 1,
            "base": {"ref": "main", "sha": BASE},
            "head": {
                "ref": f"release/{NEW}",
                "sha": HEAD,
                "repo": {"full_name": REPO},
            },
        }
        self.files: list[dict[str, Any]] = [
            {"filename": rr.RELEASE_PATH, "status": "modified"}
        ]
        self.commits = [self.commit()]
        self.texts: dict[str, str | None] = {BASE: record(OLD), HEAD: record(NEW)}
        self.mode = "100644"

    @staticmethod
    def commit(**overrides: Any) -> dict[str, Any]:
        return {
            "sha": HEAD,
            "author": {"login": rs.RELEASE_BOT},
            "committer": {"login": "web-flow"},
            "commit": {"verification": {"verified": True}},
            **overrides,
        }

    def human(self, *files: tuple[str, str]) -> None:
        self.pull["user"] = {"login": "someone"}
        self.files = [{"filename": name, "status": status} for name, status in files]
        self.pull["changed_files"] = len(files)

    def _answer(self, path: str) -> Any:
        if path == "pulls/7":
            return self.pull
        if path.startswith("pulls/7/files?per_page=100&page="):
            start = (int(path.rpartition("=")[2]) - 1) * 100
            return self.files[start : start + 100]
        if path == "pulls/7/commits?per_page=100":
            return self.commits
        if path.startswith("git/trees/"):
            assert path.endswith(":deploy/chart")
            other = {"path": "values.yaml", "mode": "100644"}
            return {"tree": [other, {"path": "release.yaml", "mode": self.mode}]}
        name, _, commit = path.partition("?ref=")
        assert name == f"contents/{rr.RELEASE_PATH}"
        text = self.texts[commit]
        if text is None:
            raise urllib.error.HTTPError("u", 404, "x", Message(), None)
        content = base64.b64encode(text.encode()).decode()
        return {"content": content, "sha": "blob"}

    def __call__(self, message: Any, timeout: float) -> io.BytesIO:
        assert message.get_method() == "GET" and timeout > 0
        prefix = f"https://api.github.com/repos/{REPO}/"
        assert message.full_url.startswith(prefix)
        found = self._answer(message.full_url.removeprefix(prefix))
        return io.BytesIO(json.dumps(found).encode())


@pytest.fixture
def api() -> Api:
    return Api()


def run(api: Api, capsys: Any, head: str = HEAD, repo: str = REPO) -> tuple[int, str]:
    argv = ["--repo", repo, "--number", "7", "--head", head]
    code = rs.main(argv, {"GH_TOKEN": "test"}, api)
    captured = capsys.readouterr()
    assert bool(captured.err) == (code == 1)
    return code, captured.out + captured.err


def test_one_release_of_the_app_passes(api: Api, capsys: Any) -> None:
    assert run(api, capsys) == (0, f"releases {NEW}\n")
    api.texts[BASE] = rr.placeholder("website")
    assert run(api, capsys)[0] == 0


def test_a_pull_request_without_the_release_file_passes(api: Api, capsys: Any) -> None:
    api.human(("src/index.ts", "modified"), ("deploy/chart/values.yaml", "modified"))
    assert run(api, capsys) == (0, f"does not touch {rr.RELEASE_PATH}\n")
    api.human(*[(f"src/{n}.ts", "added") for n in range(250)])
    assert run(api, capsys)[0] == 0
    # The file is the last of 251, on the third page.
    api.human(*[(f"src/{n}.ts", "added") for n in range(250)], (rr.RELEASE_PATH, "x"))
    assert run(api, capsys)[0] == 1


@pytest.mark.parametrize("status", ["modified", "removed", "renamed", "added"])
def test_a_person_may_not_change_the_release_file(
    api: Api, capsys: Any, status: str
) -> None:
    api.human((rr.RELEASE_PATH, status), ("src/index.ts", "modified"))
    code, text = run(api, capsys)
    assert code == 1 and "only vilna-release[bot] may change" in text


def test_moving_the_release_file_away_is_a_change(api: Api, capsys: Any) -> None:
    api.human(("other.yaml", "renamed"))
    api.files[0]["previous_filename"] = rr.RELEASE_PATH
    code, text = run(api, capsys)
    assert code == 1 and "only vilna-release[bot] may change" in text


def test_a_new_service_starts_with_the_placeholder(api: Api, capsys: Any) -> None:
    api.human((rr.RELEASE_PATH, "added"), ("deploy/chart/Chart.yaml", "added"))
    assert run(api, capsys)[0] == 1  # a whole record
    api.texts[HEAD] = rr.placeholder("crm")
    assert run(api, capsys)[0] == 1
    api.texts[HEAD] = rr.placeholder("website")
    assert run(api, capsys)[0] == 0
    api.mode = "120000"
    assert "not an ordinary file" in run(api, capsys)[1]


def no_repo(api: Api) -> None:
    api.pull["head"]["repo"] = None


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda a: a.files[0].update(filename="src/a"), "changes only"),
        (lambda a: a.files[0].update(status="added"), "changes only"),
        (lambda a: a.pull["base"].update(ref="dev"), "from this repository to main"),
        (lambda a: a.pull["head"].update(repo={"full_name": "x/y"}), "to main"),
        (no_repo, "from this repository to main"),
        (lambda a: a.pull["head"].update(ref="release/x"), "not named like"),
        (lambda a: a.commits.append(a.commit()), "one commit, made and signed"),
        (lambda a: a.commits[0].update(sha=OLD), "one commit, made and signed"),
        (lambda a: a.commits[0].update(author={"login": "x"}), "one commit"),
        (lambda a: a.commits[0].update(author=None), "one commit"),
        (lambda a: a.commits[0].update(committer={"login": "x"}), "one commit"),
        (lambda a: a.commits[0].update(committer=None), "one commit"),
        (
            lambda a: a.commits[0].update(commit={"verification": {"verified": False}}),
            "one commit",
        ),
        (lambda a: a.texts.update({HEAD: record(NEW) + "x: 1\n"}), "canonical form"),
        (lambda a: a.texts.update({HEAD: rr.placeholder("website")}), "placeholder"),
        (lambda a: a.texts.update({HEAD: None}), "canonical form"),
        (lambda a: a.texts.update({BASE: record(NEW)}), "already on main"),
        (lambda a: setattr(a, "mode", "120000"), "not an ordinary file"),
        (lambda a: setattr(a, "mode", "100755"), "not an ordinary file"),
    ],
)
def test_the_app_may_do_nothing_but_one_release(
    api: Api, capsys: Any, change: Any, reason: str
) -> None:
    change(api)
    code, text = run(api, capsys)
    assert code == 1 and reason in text


def test_an_app_pull_request_with_a_second_file_fails(api: Api, capsys: Any) -> None:
    api.files.append({"filename": "src/index.ts", "status": "modified"})
    api.pull["changed_files"] = 2
    code, text = run(api, capsys)
    assert code == 1 and "changes only" in text


def test_an_incomplete_answer_fails(api: Api, capsys: Any) -> None:
    api.pull["changed_files"] = 2
    assert "is incomplete" in run(api, capsys)[1]
    api.pull["changed_files"] = rs.MAX_FILES + 1
    assert "more than 3000 files" in run(api, capsys)[1]


def test_only_the_run_of_the_newest_commit_decides(api: Api, capsys: Any) -> None:
    code, text = run(api, capsys, head=OLD)
    assert code == 1 and "a newer commit" in text
    api.pull["head"]["sha"] = "main"
    assert run(api, capsys, head="main")[0] == 1


@pytest.mark.parametrize("repo", ["other/website", "VilnaCRM-Org/a/b", ""])
def test_only_repositories_of_the_organisation(
    api: Api, capsys: Any, repo: str
) -> None:
    assert "needs a repository of VilnaCRM-Org" in run(api, capsys, repo=repo)[1]


def test_a_token_is_required(api: Api, capsys: Any) -> None:
    argv = ["--repo", REPO, "--number", "7", "--head", HEAD]
    assert rs.main(argv, {}, api) == 1
    assert "GH_TOKEN" in capsys.readouterr().err


# The workflow


def test_the_workflow_runs_only_code_of_our_main() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    document: dict[Any, Any] = yaml.safe_load(text)
    assert document[True] == {"workflow_call": None}
    assert document["permissions"] == {}
    assert list(document["jobs"]) == ["release-shape"]
    job = document["jobs"]["release-shape"]
    assert job["name"] == "Release shape"
    assert "if" not in job
    assert job["permissions"] == {"contents": "read", "pull-requests": "read"}
    checkout, check = job["steps"]
    assert checkout["with"] == {
        "repository": "VilnaCRM-Org/bootstrap-infrastructure",
        "ref": "refs/heads/main",
        "persist-credentials": False,
    }
    assert "${{" not in check["run"] and "continue-on-error" not in str(job)
    assert '"$EVENT" != pull_request_target' in check["run"]
    assert "secrets" not in text
