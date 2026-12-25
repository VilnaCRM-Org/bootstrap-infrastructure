"""Who may change ``release.yaml`` in a service, and how (S8.3, issue 459)."""

from __future__ import annotations

import base64
import io
import json
import sys
import urllib.error
from collections.abc import Sequence
from email.message import Message
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _release_origin as ro  # noqa: E402
import _release_signatures as sig  # noqa: E402
import release_record as rr  # noqa: E402
import release_shape as rs  # noqa: E402

REPO = "VilnaCRM-Org/website"
MAIN, BASE, HEAD, LATER = ("a" * 40, "d" * 40, "b" * 40, "e" * 40)
OLD, NEW = ("1" * 40, "2" * 40)
IMAGE, CHART = ("sha256:" + "b" * 64, "sha256:" + "c" * 64)
PLACEHOLDER = rr.placeholder("website")
WORKFLOW = ROOT / ".github/workflows/service-ci.yml"


def record(sha: str) -> str:
    return rr.ReleaseRecord("website", sha, IMAGE, "1.2.3", CHART).render()


class Api:
    """Answers like GitHub for pull request 7; every file belongs to a commit."""

    def __init__(self) -> None:
        self.opener = rs.RELEASE_BOT
        self.target = "main"
        # What the pull request names, one entry per read; the last one stays.
        self.heads = [HEAD]
        before = {"src/a.ts": ("100644", "a"), rr.RELEASE_PATH: ("100644", record(OLD))}
        after = {**before, rr.RELEASE_PATH: ("100644", record(NEW))}
        self.trees: dict[str, dict[str, tuple[str, str]]] = {
            MAIN: dict(before),
            BASE: before,
            HEAD: after,
        }
        self.commits = [self.commit(HEAD, BASE)]
        self.released = [OLD, NEW]
        self.truncated = ""
        self.reads: list[str] = []

    @staticmethod
    def commit(sha: str, *parents: str) -> dict[str, Any]:
        """A commit as GitHub shows it: anyone can name the App as its author."""
        return {
            "sha": sha,
            "parents": [{"sha": item} for item in parents],
            "author": {"login": rs.RELEASE_BOT},
            "committer": {"login": "web-flow"},
            "commit": {"verification": {"verified": True}},
        }

    def human(self) -> None:
        self.opener = "someone"
        self.trees[HEAD] = dict(self.trees[BASE])

    def put(self, path: str, text: str, mode: str = "100644") -> None:
        self.trees[HEAD][path] = (mode, text)

    def _answer(self, path: str) -> Any:
        if path == "pulls/7":
            head = self.heads.pop(0) if len(self.heads) > 1 else self.heads[0]
            return {
                "user": {"login": self.opener},
                "base": {"ref": self.target},
                "head": {"sha": head},
            }
        if path == "git/ref/heads/main":
            return {"ref": "refs/heads/main", "object": {"type": "commit", "sha": MAIN}}
        if path.startswith("compare/"):
            return self._compare(*path.removeprefix("compare/").split("..."))
        if path.startswith("git/trees/"):
            commit = path.removeprefix("git/trees/").removesuffix("?recursive=1")
            items = [
                {"path": name, "mode": mode, "sha": text, "type": "blob"}
                for name, (mode, text) in self.trees[commit].items()
            ]
            folder = {"path": "src", "mode": "040000", "sha": commit, "type": "tree"}
            return {"tree": [*items, folder], "truncated": commit == self.truncated}
        name, _, commit = path.partition("?ref=")
        assert name == f"contents/{rr.RELEASE_PATH}"
        if name.removeprefix("contents/") not in self.trees[commit]:
            raise urllib.error.HTTPError("u", 404, "x", Message(), None)
        text = self.trees[commit][rr.RELEASE_PATH][1]
        content = base64.b64encode(text.encode()).decode()
        return {"content": content, "sha": "blob"}

    def _compare(self, old: str, new: str) -> Any:
        if (old, new) == (MAIN, HEAD):
            return {"merge_base_commit": {"sha": BASE}, "commits": self.commits}
        order = self.released.index(new) - self.released.index(old)
        names = {0: "identical", 1: "ahead", -1: "behind"}
        return {"status": names[order], "files": []}

    def __call__(self, message: Any, timeout: float) -> io.BytesIO:
        assert message.get_method() == "GET" and timeout > 0
        prefix = f"https://api.github.com/repos/{REPO}/"
        assert message.full_url.startswith(prefix)
        path = message.full_url.removeprefix(prefix)
        self.reads.append(path)
        return io.BytesIO(json.dumps(self._answer(path)).encode())


@pytest.fixture
def api() -> Api:
    return Api()


@pytest.fixture(autouse=True)
def origins(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The commits whose origin was checked; test_release_origin.py has the rules."""
    seen: list[str] = []

    def check(self: ro.Origin, head: str) -> int:
        assert self.repo == REPO
        seen.append(head)
        return 1

    monkeypatch.setattr(ro.Origin, "check", check)
    return seen


OUTPUT = "github-output"


def refuse_to_run(argv: Sequence[str]) -> str:
    raise AssertionError(f"ran {argv}")


def run(
    api: Api, capsys: Any, tmp: Path, *flags: str, **values: Any
) -> tuple[int, str]:
    """Return the exit code and what was printed."""
    head, repo = values.get("head", HEAD), values.get("repo", REPO)
    argv = ["--repo", repo, "--number", "7", "--head", head, *flags]
    argv += ["--github-output", str(tmp / OUTPUT)]
    runner = values.get("runner", refuse_to_run)
    code = rs.main(argv, {"GH_TOKEN": "test"}, api, runner)
    captured = capsys.readouterr()
    assert bool(captured.err) == (code == 1)
    return code, captured.out + captured.err


def test_one_release_of_the_app_passes(api: Api, capsys: Any, tmp_path: Path) -> None:
    assert run(api, capsys, tmp_path) == (0, f"releases {NEW}\n")
    assert (tmp_path / OUTPUT).read_text() == "release=true\n"
    for commit in (MAIN, BASE):
        api.trees[commit][rr.RELEASE_PATH] = ("100644", PLACEHOLDER)
    assert run(api, capsys, tmp_path)[0] == 0


def test_a_pull_request_without_the_release_file_passes(
    api: Api, capsys: Any, tmp_path: Path
) -> None:
    api.human()
    api.put("src/a.ts", "changed")
    api.commits = [api.commit(LATER, BASE), api.commit(HEAD, LATER)]
    assert run(api, capsys, tmp_path) == (0, "releases nothing\n")
    assert (tmp_path / OUTPUT).read_text() == "release=false\n"


def modify(api: Api) -> None:
    api.put(rr.RELEASE_PATH, record(NEW))


def remove(api: Api) -> None:
    del api.trees[HEAD][rr.RELEASE_PATH]


def rename(api: Api) -> None:
    api.trees[HEAD]["other.yaml"] = api.trees[HEAD].pop(rr.RELEASE_PATH)


def make_link(api: Api) -> None:
    api.put(rr.RELEASE_PATH, record(OLD), "120000")


def back_to_placeholder(api: Api) -> None:
    api.put(rr.RELEASE_PATH, PLACEHOLDER)


@pytest.mark.parametrize(
    "change", [modify, remove, rename, make_link, back_to_placeholder]
)
def test_a_person_may_not_change_the_release_file(
    api: Api, capsys: Any, tmp_path: Path, change: Any
) -> None:
    api.human()
    change(api)
    code, text = run(api, capsys, tmp_path)
    assert code == 1 and "only vilna-release[bot] may change" in text
    assert not (tmp_path / OUTPUT).exists()


def test_a_forged_author_does_not_make_a_release(
    api: Api, capsys: Any, tmp_path: Path
) -> None:
    # The commit names the App and GitHub signed it; a person opened the request.
    api.opener = "someone"
    commit = api.commits[0]
    assert commit["author"]["login"] == rs.RELEASE_BOT
    assert commit["commit"]["verification"]["verified"]
    code, text = run(api, capsys, tmp_path)
    assert code == 1 and "only vilna-release[bot] may change" in text


def test_a_new_service_starts_with_the_placeholder(
    api: Api, capsys: Any, tmp_path: Path
) -> None:
    for commit in (MAIN, BASE):
        del api.trees[commit][rr.RELEASE_PATH]
    api.human()
    api.put("deploy/chart/Chart.yaml", "chart")
    for text in (record(NEW), rr.placeholder("crm")):
        api.put(rr.RELEASE_PATH, text)
        assert run(api, capsys, tmp_path)[0] == 1
    api.put(rr.RELEASE_PATH, PLACEHOLDER)
    assert run(api, capsys, tmp_path) == (0, "releases nothing\n")
    api.put(rr.RELEASE_PATH, PLACEHOLDER, "120000")
    assert "not an ordinary file" in run(api, capsys, tmp_path)[1]


def second_commit(api: Api) -> None:
    api.commits = [api.commit(LATER, BASE), api.commit(HEAD, LATER)]


def missing_on_main(api: Api) -> None:
    for commit in (MAIN, BASE):
        del api.trees[commit][rr.RELEASE_PATH]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (second_commit, "exactly one commit"),
        (lambda a: a.commits.clear(), "exactly one commit"),
        (lambda a: a.commits[0].update(sha=LATER), "exactly one commit"),
        (lambda a: a.commits[0].update(parents=[{"sha": MAIN}]), "exactly one"),
        (lambda a: a.commits[0]["parents"].append({"sha": MAIN}), "exactly one"),
        (lambda a: a.put("src/b.ts", "x"), "changes only"),
        (lambda a: a.put("src/a.ts", "a", "100755"), "changes only"),
        (lambda a: a.trees[HEAD].pop("src/a.ts"), "changes only"),
        (rename, "changes only"),
        (missing_on_main, "changes only"),
        (remove, "not an ordinary file"),
        (lambda a: a.put(rr.RELEASE_PATH, record(NEW), "120000"), "ordinary file"),
        (lambda a: a.put(rr.RELEASE_PATH, record(NEW), "100755"), "ordinary file"),
        (lambda a: a.put(rr.RELEASE_PATH, record(NEW) + "x: 1\n"), "canonical form"),
        (back_to_placeholder, "placeholder"),
        (lambda a: a.released.reverse(), "not newer"),
        (lambda a: setattr(a, "released", [NEW, OLD]), "not newer"),
        (lambda a: setattr(a, "target", "dev"), "not for main"),
        (lambda a: setattr(a, "truncated", HEAD), "is incomplete"),
        (lambda a: setattr(a, "truncated", BASE), "is incomplete"),
    ],
)
def test_the_app_may_do_nothing_but_one_release(
    api: Api, capsys: Any, tmp_path: Path, change: Any, reason: str
) -> None:
    change(api)
    code, text = run(api, capsys, tmp_path)
    assert code == 1 and reason in text


def test_the_release_must_be_newer_than_the_one_on_main_now(
    api: Api, capsys: Any, tmp_path: Path
) -> None:
    # The branch started before the same release was merged.
    api.trees[MAIN][rr.RELEASE_PATH] = ("100644", record(NEW))
    assert "not newer" in run(api, capsys, tmp_path)[1]


def test_a_push_during_the_check_is_never_approved(
    api: Api, capsys: Any, tmp_path: Path
) -> None:
    # The second commit arrives after the first read of the pull request.
    api.heads = [HEAD, LATER]
    code, text = run(api, capsys, tmp_path)
    assert code == 1 and "another commit" in text
    # Everything but the pull request itself was read at the commit of the run.
    reads = [item for item in api.reads if item != "pulls/7"]
    assert not any(LATER in item for item in reads)
    assert any(HEAD in item for item in reads)
    # The run of an older commit says nothing about the newer one.
    assert "another commit" in run(api, capsys, tmp_path)[1]
    api.heads = ["main"]
    assert run(api, capsys, tmp_path, head="main")[0] == 1


def artifacts(signed_for: str) -> Any:
    """Return a runner that knows only the signatures of one commit."""

    def runner(argv: Sequence[str]) -> str:
        if argv[0] == "git":
            return ""
        flag = "--certificate-github-workflow-sha"
        if flag in argv and argv[argv.index(flag) + 1] != signed_for:
            raise sig.SignatureError("cosign verify failed")
        if argv[1] == "verify":
            return ""
        kind = argv[argv.index("--type") + 1]
        name, _, digest = argv[-1].partition("@sha256:")
        statement = {
            "predicateType": sig.ATTESTATION_TYPES[kind],
            "subject": [{"name": name, "digest": {"sha256": digest}}],
        }
        payload = base64.b64encode(json.dumps(statement).encode()).decode()
        return (json.dumps({"payload": payload}) + "\n") * sig.PLATFORMS

    return runner


def signed_root(tmp: Path) -> tuple[str, str]:
    key = tmp / sig.PUBLIC_KEY
    key.parent.mkdir(parents=True)
    key.write_text("public", encoding="utf-8")
    return ("--root", str(tmp))


def test_the_artifacts_must_belong_to_the_released_commit(
    api: Api, capsys: Any, tmp_path: Path, origins: list[str]
) -> None:
    flags = (*signed_root(tmp_path), "--artifacts")
    good = run(api, capsys, tmp_path, *flags, runner=artifacts(NEW))
    assert good == (0, f"releases {NEW}\n") and origins == [NEW]
    # Digests that were built and signed for another commit.
    code, text = run(api, capsys, tmp_path, *flags, runner=artifacts(OLD))
    assert code == 1 and "cosign verify failed" in text


def test_a_commit_of_an_untrusted_origin_is_not_released(
    api: Api, capsys: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def check(_self: ro.Origin, head: str) -> int:
        raise ro.OriginError(f"{head} has no merged pull request")

    monkeypatch.setattr(ro.Origin, "check", check)
    code, text = run(api, capsys, tmp_path, "--artifacts")
    assert code == 1 and "has no merged pull request" in text


def test_nothing_is_verified_for_an_ordinary_pull_request(
    api: Api, capsys: Any, tmp_path: Path, origins: list[str]
) -> None:
    api.human()
    assert run(api, capsys, tmp_path, "--artifacts")[0] == 0
    assert origins == []


@pytest.mark.parametrize("repo", ["other/website", "VilnaCRM-Org/a/b", ""])
def test_only_repositories_of_the_organisation(
    api: Api, capsys: Any, tmp_path: Path, repo: str
) -> None:
    text = run(api, capsys, tmp_path, repo=repo)[1]
    assert "needs a repository of VilnaCRM-Org" in text


def test_a_token_is_required(api: Api, capsys: Any, tmp_path: Path) -> None:
    argv = ["--repo", REPO, "--number", "7", "--head", HEAD]
    assert rs.main([*argv, "--github-output", str(tmp_path / OUTPUT)], {}, api) == 1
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
    checkout = job["steps"][0]
    assert checkout["with"] == {
        "repository": "VilnaCRM-Org/bootstrap-infrastructure",
        "ref": "refs/heads/main",
        "fetch-depth": 0,
        "persist-credentials": False,
    }
    assert len([item for item in job["steps"] if "uses" in item]) == 1
    assert "continue-on-error" not in str(job) and "secrets" not in text
    for item in job["steps"][1:]:
        assert "${{" not in item["run"]


def test_a_release_cannot_pass_without_its_artifacts() -> None:
    job = yaml.safe_load(WORKFLOW.read_text())["jobs"]["release-shape"]
    _checkout, shape, install, artifact = job["steps"]
    assert "if" not in shape and "--artifacts" not in shape["run"]
    assert '"$EVENT" != pull_request_target' in shape["run"]
    # A missing output counts as a release.
    assert install["if"] == artifact["if"] == "steps.shape.outputs.release != 'false'"
    assert "--artifacts" in artifact["run"]
    assert job["env"]["HEAD"] == "${{ github.event.pull_request.head.sha }}"
    for item in (shape, artifact):
        assert '--head "$HEAD"' in item["run"]
    cosign = yaml.safe_load((ROOT / "platform/versions.yaml").read_text())["tools"]
    assert job["env"]["COSIGN_VERSION"] == cosign["cosign"]["version"]
    assert job["env"]["COSIGN_SHA256"] == cosign["cosign"]["sha256"]["linux-amd64"]
    assert "sha256sum --check --strict" in install["run"]


# The rulesets that the owner creates


def test_the_rulesets_leave_the_release_refs_to_the_app() -> None:
    folder = ROOT / "docs/rulesets/website"
    documents = {item.name: json.loads(item.read_text()) for item in folder.iterdir()}
    found = {}
    for name, item in documents.items():
        assert item["enforcement"] == "active"
        (ref,) = item["conditions"]["ref_name"]["include"]
        assert item["conditions"]["ref_name"]["exclude"] == []
        assert ref.startswith("refs/tags/" if item["target"] == "tag" else "refs/heads")
        # The number of the App is not known yet, and GitHub refuses 0.
        app = {"actor_id": 0, "actor_type": "Integration", "bypass_mode": "always"}
        assert item["bypass_actors"] in ([], [app])
        rules = {rule["type"] for rule in item["rules"]}
        found[name] = (ref, bool(item["bypass_actors"]), rules)
    history = {"deletion", "non_fast_forward"}
    assert found == {
        "1-release-branches.json": (
            "refs/heads/release/*",
            True,
            {"creation", "update", "deletion"},
        ),
        "2-deploy-prod-app.json": (
            "refs/heads/deploy/prod",
            True,
            {"creation", "update"},
        ),
        "3-deploy-prod-history.json": ("refs/heads/deploy/prod", False, history),
        "4-prod-tags-app.json": ("refs/tags/prod/*", True, {"creation"}),
        "5-prod-tags-history.json": ("refs/tags/prod/*", False, {"update", *history}),
    }
    guide = (ROOT / "docs/service-release.md").read_text(encoding="utf-8")
    assert all(f"\ncreate {name}\n" in guide for name in documents)


FLAGS = "deploy/flags/prod.yaml"
FLAG = """website.banner:
  variations: {"on": true, "off": false}
  defaultRule: {variation: "on"}
"""
MOVED = FLAG.replace('"off": false', '"off": 0')
KILL = FLAG.replace('variation: "on"}', 'variation: "off"}')


class FlagApi(Api):
    """The release App changes a flag file and not the release."""

    def __init__(self) -> None:
        super().__init__()
        for commit, text in ((MAIN, FLAG), (BASE, FLAG), (HEAD, KILL)):
            self.trees[commit][FLAGS] = ("100644", text)
        self.trees[HEAD][rr.RELEASE_PATH] = self.trees[BASE][rr.RELEASE_PATH]

    def _answer(self, path: str) -> Any:
        name, _, commit = path.partition("?ref=")
        if name != f"contents/{FLAGS}":
            return super()._answer(path)
        if FLAGS not in self.trees[commit]:
            raise urllib.error.HTTPError("u", 404, "x", Message(), None)
        text = self.trees[commit][FLAGS][1]
        return {"content": base64.b64encode(text.encode()).decode(), "sha": "blob"}


def test_a_kill_of_the_app_passes_only_when_it_is_switched_on(
    capsys: Any, tmp_path: Path
) -> None:
    code, text = run(FlagApi(), capsys, tmp_path, "--flag-kill")
    assert (code, text) == (0, "kills website.banner\nreleases nothing\n")
    assert "a release changes only" in run(FlagApi(), capsys, tmp_path)[1]
    assert "--flag-kill" not in WORKFLOW.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda a: a.put("src/a.ts", "x"), "changes one file"),
        (second_commit, "changes one file"),
        (lambda a: a.put(FLAGS, KILL, "120000"), "not an ordinary file"),
        (lambda a: a.trees[HEAD].pop(FLAGS), "not an ordinary file"),
        (lambda a: a.trees[BASE].pop(FLAGS), "not an ordinary file"),
        (lambda a: a.put(FLAGS, FLAG + "website.new: {}\n"), "neither adds"),
        (lambda a: a.put(rr.RELEASE_PATH, record(NEW)), "a release changes only"),
        # The branch starts at an old commit, and main has another flag file by now.
        (lambda a: a.trees[MAIN].update({FLAGS: ("100644", MOVED)}), "changed on main"),
        (lambda a: a.trees[MAIN].pop(FLAGS), "changed on main"),
        # A person pushed onto the branch of the App.
        (lambda a: a.commits.insert(0, a.commit(LATER, BASE)), "changes one file"),
    ],
)
def test_the_app_may_do_nothing_but_one_kill(
    capsys: Any, tmp_path: Path, change: Any, reason: str
) -> None:
    api = FlagApi()
    change(api)
    code, text = run(api, capsys, tmp_path, "--flag-kill")
    assert code == 1 and reason in text


def test_a_release_still_passes_with_the_switch(
    api: Api, capsys: Any, tmp_path: Path
) -> None:
    assert run(api, capsys, tmp_path, "--flag-kill")[0] == 0
