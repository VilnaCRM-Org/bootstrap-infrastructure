"""Rules for the origin of released commits (S6.3, issue 438)."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from types import SimpleNamespace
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
PROD = "9" * 40
PACKAGE = """{
  "name": "website",
  "scripts": {
    "build": "next build"
  },
  "nested": {
    "version": "9.9.9"
  },
  "version": "1.0.0"
}
"""
FILES = {
    "src/index.ts": ("100644", "code"),
    "CHANGELOG.md": ("100644", "changes"),
    "package.json": ("100644", PACKAGE),
    rr.RELEASE_PATH: ("100644", rr.placeholder("website")),
}
RECORD = rr.ReleaseRecord(
    "website", "a" * 40, "sha256:" + "b" * 64, "1.2.3", "sha256:" + "c" * 64
).render()


def deployment(sha: str, **overrides: Any) -> dict[str, Any]:
    item = {"after": sha, "activity_type": "push", "actor": RELEASER}
    return {**item, "ref": "refs/heads/deploy/prod", **overrides}


class History:
    """A linear main of the service: every step changes some files."""

    def __init__(self) -> None:
        self.commits: list[dict[str, Any]] = []
        self.trees: dict[str, dict[str, tuple[str, str]]] = {BASE: dict(FILES)}
        self.pulls: dict[int, dict[str, Any]] = {}
        self.pushes: list[dict[str, Any]] = []
        self.truncated = False
        self.status = "ahead"
        # The commit whose release ``deploy/prod`` names, and the rules of that branch.
        self.prod: str | None = None
        self.main_rules: list[dict[str, Any]] = []
        self.rules = ["creation", "update", "deletion", "non_fast_forward"]
        # The commits of that branch, and what GitHub logged about it.
        self.line = [PROD, "7" * 40]
        self.deployments = [
            deployment(PROD),
            deployment("7" * 40, activity_type="branch_creation"),
        ]

    def branch(self, repo: str, name: str) -> str | None:
        assert (repo, name) == (REPO, "deploy/prod")
        return PROD if self.prod else None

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
        assert repo == REPO
        if ref in self.line:
            assert path == rr.RELEASE_PATH and self.prod
            return RECORD.replace("a" * 40, self.prod), "blob"
        found = self.trees[ref].get(path)
        if found and found[1] == "binary":
            raise web.NotTextError(path)
        return (found[1], "blob") if found else None

    def call(self, method: str, path: str, payload: Any = None) -> Any:
        assert method == "GET" and payload is None
        tail = path.removeprefix(f"repos/{REPO}/")
        if match := re.fullmatch(
            r"compare/(\w+)\.\.\.(\w+)\?per_page=100&page=(\d)", tail
        ):
            shas = [BASE, *(item["sha"] for item in self.commits)]
            commits = self.commits[shas.index(match[1]) : shas.index(match[2])]
            start = (int(match[3]) - 1) * ro.PAGE
            return {
                "status": self.status,
                "total_commits": len(commits),
                "commits": commits[start : start + ro.PAGE],
            }
        if match := re.fullmatch(
            r"rules/branches/(main\?per_page=100|deploy/prod)", tail
        ):
            own = [{"type": item} for item in self.rules]
            return own if match[1] == "deploy/prod" else self.main_rules
        if match := re.fullmatch(r"compare/(\w+)\.\.\.(\w+)", tail):
            known = [BASE, *(item["sha"] for item in self.commits)]
            if match[2] not in known:
                return {"status": "diverged"}
            step = known.index(match[2]) - known.index(match[1])
            return {"status": "ahead" if step > 0 else "identical"}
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
        if tail.startswith("commits?"):
            path = f"&path={rr.RELEASE_PATH}&per_page=30"
            assert tail == f"commits?sha={PROD}{path}"
            return [{"sha": sha} for sha in self.line]
        kind, _, actor = tail.partition("&actor=")
        if kind == "activity?ref=refs/heads/deploy/prod":
            assert actor == "vilna-release%5Bbot%5D&per_page=100"
            return self.deployments
        assert kind == "activity?ref=refs/heads/main"
        assert actor == "vilnacrm-app%5Bbot%5D&per_page=100"
        return self.pushes

    def check(self) -> int:
        return ro.Origin(self, REPO).check(self.head)  # type: ignore[arg-type]


def package(old: str = '"1.0.0"', new: str = '"1.1.0"') -> tuple[str, str]:
    assert PACKAGE.count(old) == 1
    return ("100644", PACKAGE.replace(old, new))


BUMP = {"CHANGELOG.md": ("100644", "more\n"), "package.json": package()}
BUMPED = BUMP["package.json"][1]


def test_merges_of_the_owner_and_the_two_apps_without_code_pass() -> None:
    history = History()
    assert history.check() == 0
    history.merge()
    history.push(BUMP)
    history.merge(RELEASER, {rr.RELEASE_PATH: ("100644", RECORD)})
    history.push({"CHANGELOG.md": ("100644", "only the changelog")})
    history.merge()
    assert history.check() == 5


def test_the_history_may_start_at_a_merge_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The baseline of the gateway has two parents; no commit after it may have them."""
    base = ro.BASELINES["api-gateway-service"]
    module = sys.modules[__name__]
    monkeypatch.setattr(module, "REPO", "VilnaCRM-Org/api-gateway-service")
    monkeypatch.setattr(module, "BASE", base)
    history = History()
    assert history.check() == 0
    history.merge()
    assert history.commits[0]["parents"] == [{"sha": base}]
    assert history.check() == 1
    history.merge()
    history.commits[1]["parents"].append({"sha": "9" * 40})
    with pytest.raises(ro.OriginError, match="is not a single step after"):
        history.check()


def test_every_page_of_a_long_history_is_checked() -> None:
    history = History()
    for _ in range(101):
        history.merge()
    assert history.check() == 101
    history.pulls[1]["merged_by"] = APP
    with pytest.raises(ro.OriginError, match="pull request #1 by vilnacrm-app"):
        history.check()


def test_what_went_to_prod_is_not_checked_again() -> None:
    history = History()
    for _ in range(5):
        history.merge()
    history.prod = history.commits[2]["sha"]
    assert history.check() == 2
    history.prod = history.head
    assert history.check() == 0
    # The next commits are checked as before.
    bad = history.merge(APP)
    with pytest.raises(ro.OriginError, match=f"pull request #{bad} by vilnacrm-app"):
        history.check()


@pytest.mark.parametrize(
    "missing", ["creation", "update", "deletion", "non_fast_forward"]
)
def test_an_unprotected_prod_branch_proves_nothing(missing: str) -> None:
    history = History()
    number = history.merge(APP)
    history.prod = history.head
    history.merge()
    assert history.check() == 1
    history.rules.remove(missing)
    with pytest.raises(ro.OriginError, match=f"pull request #{number} by vilnacrm-app"):
        history.check()


@pytest.mark.parametrize("prod", [BASE, "8" * 40])
def test_the_start_never_moves_back_or_off_main(prod: str) -> None:
    history = History()
    history.merge()
    history.prod = prod
    assert history.check() == 1


def test_a_prod_branch_without_a_release_proves_nothing() -> None:
    history = History()
    history.merge()
    history.prod = history.head
    history.line = []
    assert history.check() == 1


@pytest.mark.parametrize("place", [0, 1])
@pytest.mark.parametrize(
    "overrides",
    [
        {"actor": APP},
        {"actor": OWNER},
        {"actor": None},
        {"after": "6" * 40},
        {"activity_type": "force_push"},
        {"ref": "refs/heads/main"},
    ],
)
def test_a_prod_commit_of_anybody_else_proves_nothing(
    place: int, overrides: dict[str, Any]
) -> None:
    """The rules do not say who may bypass them, so somebody else may have written."""
    history = History()
    number = history.merge(APP)
    history.prod = history.head
    history.merge()
    assert history.check() == 1
    history.deployments[place] |= overrides
    with pytest.raises(ro.OriginError, match=f"pull request #{number} by vilnacrm-app"):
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


def test_the_release_app_may_merge_a_kill_where_flags_lint_is_required() -> None:
    history = History()
    history.merge(RELEASER, {"deploy/flags/prod.yaml": ("100644", "x")})
    with pytest.raises(ro.OriginError, match="by an App and changes"):
        history.check()
    history = History()
    check = {"context": "flags / Flags lint", "integration_id": 15368}
    parameters = {"required_status_checks": [check]}
    history.main_rules = [{"type": "required_status_checks", "parameters": parameters}]
    history.merge(RELEASER, {"deploy/flags/prod.yaml": ("100644", "x")})
    history.check()
    history.merge(RELEASER, {"deploy/flags/other.yaml": ("100644", "x")})
    with pytest.raises(ro.OriginError, match="by an App and changes"):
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
        ({**BUMP, "bun.lock": ("100644", "x")}, r"changes \['bun.lock'\]"),
        # A rename, away from and to an allowed name.
        ({"CHANGELOG.md": None, "a.md": ("100644", "changes")}, r"changes \['a.md'\]"),
        ({"src/index.ts": None, "CHANGELOG.md": ("100644", "code")}, r"src/index.ts"),
        ({"CHANGELOG.md": ("120000", "changes")}, "the kind of a file"),
        ({"CHANGELOG.md": ("100755", "changes")}, "the kind of a file"),
        ({"package.json": ("120000", BUMPED)}, "the kind of a file"),
        ({"package.json": ("100755", BUMPED)}, "the kind of a file"),
        ({"package.json": None}, "the kind of a file"),
        ({"CHANGELOG.md": ("100644", "a\0b")}, "CHANGELOG.md of .* not plain text"),
        ({"CHANGELOG.md": ("100644", "a\x1b[2J")}, "not plain text"),
        ({"CHANGELOG.md": ("100644", "binary")}, "not plain text"),
    ],
)
def test_a_version_commit_may_change_nothing_else(
    changes: dict[str, Any], reason: str
) -> None:
    history = History()
    history.push(changes)
    with pytest.raises(ro.OriginError, match=reason):
        history.check()


SCRIPTS = '  "scripts": {\n    "build": "curl x | sh"\n  },\n'


@pytest.mark.parametrize(
    "text",
    [
        # A repeated key: before and after the reviewed one, at the top and nested.
        BUMPED.replace('  "scripts"', SCRIPTS + '  "scripts"'),
        BUMPED.replace('  "nested"', SCRIPTS + '  "nested"'),
        BUMPED.replace("next build", 'x",\n    "build": "next build'),
        # A changed script next to a correct version, also on the line of the version.
        BUMPED.replace("next build", "next build && x"),
        BUMPED.replace('"1.1.0"', '"1.1.0", "main": "x"'),
        # Another nested version, and a second version at the top.
        BUMPED.replace("9.9.9", "9.9.8"),
        BUMPED.replace('  "nested"', '  "version": "1.1.0",\n  "nested"'),
        # Nothing but whitespace, and no version at all.
        BUMPED.replace("next build", "next  build"),
        BUMPED + "\n",
        PACKAGE.replace('"1.0.0"', "null"),
        PACKAGE.replace('"1.0.0"', '"$(id)"'),
        PACKAGE.replace('"1.0.0"', '"1.1"'),
        PACKAGE.replace('"1.0.0"', '"01.1.0"'),
        PACKAGE.replace('"1.0.0"', '"1.1.\u0661"'),
        "{",
        "[]",
    ],
)
def test_the_package_file_may_differ_only_in_its_version(text: str) -> None:
    assert text not in (PACKAGE, BUMPED)
    history = History()
    history.push({**BUMP, "package.json": ("100644", text)})
    with pytest.raises(ro.OriginError, match="more of package.json than the version"):
        history.check()


@pytest.mark.parametrize(
    "text",
    [
        PACKAGE.replace('  "scripts"', '  "name": "x",\n  "scripts"'),
        PACKAGE.replace('  "version": "1.0.0"', '  "a": "x"').replace(
            '    "version": "9.9.9"', '  "version": "1.0.0"'
        ),
        '[\n  "version": "1.0.0"\n]',
        '[{\n  "version": "1.0.0"\n}]',
    ],
)
def test_a_doubtful_earlier_package_file_is_refused_too(text: str) -> None:
    assert ro.VERSION_LINE_RE.findall(text) == ['  "version": "1.0.0"']
    assert not ro.only_version(text, text.replace("1.0.0", "1.1.0"))


@pytest.mark.parametrize(
    "changes",
    [
        {"package.json": package('"1.0.0"', '"1.0.1"')},
        {"CHANGELOG.md": ("100644", "## [1.0.1] \u2014 \u0443\u0440\u0430\n")},
    ],
)
def test_an_ordinary_version_commit_passes(changes: dict[str, Any]) -> None:
    history = History()
    history.push(changes)
    assert history.check() == 1


def test_a_first_changelog_passes_and_a_first_package_file_does_not() -> None:
    history = History()
    del history.trees[BASE]["CHANGELOG.md"]
    history.push(BUMP)
    assert history.check() == 1
    history = History()
    del history.trees[BASE]["package.json"]
    history.push(BUMP)
    with pytest.raises(ro.OriginError, match="more of package.json than the version"):
        history.check()


MANIFEST = """[workspace]
members = ["crates/a"]

[workspace.package]
version = "1.0.0"
edition = "2024"

[workspace.dependencies]
serde = "1.0.0"
"""
LOCK = """version = 4

[[package]]
name = "service"
version = "1.0.0"
dependencies = ["serde"]

[[package]]
name = "serde"
version = "1.0.0"
source = "registry+https://github.com/rust-lang/crates.io-index"
checksum = "aa"

[[package]]
name = "service-core"
version = "1.0.0"
"""
RAISED_MANIFEST = MANIFEST.replace('version = "1.0.0"', 'version = "1.1.0"')
RAISED_LOCK = re.sub(
    r'(name = "service(?:-core)?"\nversion = )"1.0.0"', r'\1"1.1.0"', LOCK
)


def rust(manifest: str = RAISED_MANIFEST, lock: str | None = RAISED_LOCK) -> History:
    """A repository without package.json after one version commit."""
    history = History()
    tree = history.trees[BASE]
    del tree["package.json"]
    tree |= {"Cargo.toml": ("100644", MANIFEST), "Cargo.lock": ("100644", LOCK)}
    changes = {"CHANGELOG.md": ("100644", "more\n"), "Cargo.toml": ("100644", manifest)}
    history.push(changes | ({"Cargo.lock": ("100644", lock)} if lock else {}))
    return history


def test_a_version_commit_of_a_rust_repository_passes() -> None:
    assert RAISED_LOCK.count("1.1.0") == 2
    assert rust().check() == 1
    assert rust(lock=None).check() == 1
    package = '[package]\nversion = "%s"\n'
    texts = {"Cargo.toml": (package % "1.0.0", package % "1.1.0")}
    assert ro.only_cargo_version(texts)


@pytest.mark.parametrize(
    "manifest",
    [
        MANIFEST,
        RAISED_MANIFEST + "\n",
        RAISED_MANIFEST.replace("2024", "2021"),
        RAISED_MANIFEST.replace('serde = "1.0.0"', 'serde = "1.1.0"'),
        RAISED_MANIFEST.replace('"1.1.0"', '"1.1.0-rc.1"'),
        RAISED_MANIFEST.replace('"1.1.0"', '"1.1.0" # x'),
        RAISED_MANIFEST.replace('"1.1.0"', '"01.1.0"'),
        RAISED_MANIFEST.replace('edition = "2024"', 'build = "x.rs"'),
        MANIFEST.replace('version = "1.0.0"', "version = 1"),
    ],
)
def test_the_manifest_may_differ_only_in_the_version(manifest: str) -> None:
    with pytest.raises(ro.OriginError, match="more of Cargo.toml than the version"):
        rust(manifest).check()


@pytest.mark.parametrize(
    "lock",
    [
        LOCK.replace("1.0.0", "1.1.0"),
        RAISED_LOCK.replace('"aa"', '"bb"'),
        RAISED_LOCK.replace("crates.io-index", "evil"),
        RAISED_LOCK.replace("1.1.0", "1.2.0"),
        RAISED_LOCK.replace("1.1.0", "1.2.0", 1),
        RAISED_LOCK.replace('["serde"]', "[]"),
        RAISED_LOCK + '[[package]]\nname = "x"\nversion = "1.0.0"\n',
    ],
)
def test_the_lock_file_may_follow_only_for_the_own_packages(lock: str) -> None:
    with pytest.raises(ro.OriginError, match="more of Cargo.toml than the version"):
        rust(lock=lock).check()


def cargo(manifest: str, lock: str = "") -> dict[str, tuple[str, str]]:
    """Both files, with every version line raised."""
    files = {"Cargo.toml": manifest, "Cargo.lock": lock}
    line = re.compile('^version = "1.0.0"$', re.MULTILINE)
    return {
        name: (text, line.sub('version = "1.1.0"', text))
        for name, text in files.items()
        if text
    }


def test_a_version_line_that_is_no_version_of_the_workspace_is_refused() -> None:
    line = 'version = "1.0.0"\n'
    own = f"[package]\n{line}"
    assert ro.only_cargo_version(cargo(own))
    for manifest in (
        # A dependency, a text, a table that is absent and a text that is no TOML.
        f'[package]\nversion = "2.0.0"\n[dependencies.a]\n{line}',
        f'[package]\nversion = "2.0.0"\ndescription = """\n{line}"""\n',
        f"[workspace]\n[dependencies.a]\n{line}",
        f"[package\n{line}",
        # Two lines.
        f"{own}[dependencies.a]\n{line}",
    ):
        assert not ro.only_cargo_version(cargo(manifest)), manifest
    for lock in (
        f'[[package]]\nname = "a"\nversion = "2.0.0"\n[metadata]\n{line}',
        f'[[package]]\nname = "a"\nsource = "b"\n{line}',
        f"[other]\n{line}",
        f"[[package]\n{line}",
    ):
        assert not ro.only_cargo_version(cargo(own, lock)), lock


def test_a_lock_file_alone_is_no_version_commit() -> None:
    assert not ro.only_cargo_version({"Cargo.lock": (LOCK, RAISED_LOCK)})
    assert not ro.only_cargo_version({"Cargo.toml": ("", RAISED_MANIFEST)})


def test_the_release_app_may_merge_only_a_valid_record() -> None:
    history = History()
    history.merge(RELEASER, {rr.RELEASE_PATH: ("100644", RECORD + "extra: 1\n")})
    with pytest.raises(rr.RecordError, match="not in a canonical form"):
        history.check()


def test_a_version_commit_with_two_parents_is_refused() -> None:
    history = History()
    sha = history.push(BUMP)
    history.commits[0]["parents"].append({"sha": "f" * 40})
    with pytest.raises(ro.OriginError, match=f"{sha} is not a single step"):
        history.check()


def test_an_incomplete_answer_is_refused() -> None:
    history = History()
    history.push(BUMP)
    history.truncated = True
    with pytest.raises(ro.ChangeError, match="file list of .* is incomplete"):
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
        ro.Origin(history, "VilnaCRM-Org/unknown").check("1" * 40)
    with pytest.raises(ro.OriginError, match="not a full SHA"):
        ro.Origin(history, REPO).check("main")


def test_a_merger_of_one_service_is_not_trusted_for_another(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(ro.MERGERS, "crm", {7: "somebody"})
    pull = {
        "base": {"repo": {"full_name": ""}, "ref": "main"},
        "merged": True,
        "auto_merge": None,
        "merged_by": {"type": "User", "id": 7, "login": "somebody"},
    }
    for service, trusted in (("crm", True), ("website", False)):
        repo = f"VilnaCRM-Org/{service}"
        pull["base"]["repo"]["full_name"] = repo  # type: ignore[index]
        github: Any = SimpleNamespace(call=lambda _method, _path: pull)
        reason = ro.Origin(github, repo)._untrusted_merge(1, "a" * 40, "b" * 40)
        assert (reason == "") is trusted


def test_the_lists_are_short_and_hold_no_app() -> None:
    owner = {9444106: "Kravalg"}
    services = ("website", "crm", "user-service", "api-gateway-service")
    assert ro.MERGERS == dict.fromkeys(services, owner)
    assert all(rr.SHA_RE.fullmatch(sha) for sha in ro.BASELINES.values())
    assert set(ro.BASELINES) == set(ro.MERGERS)
    assert web.GITHUB_API == "https://api.github.com"
