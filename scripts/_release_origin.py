"""Check that every commit of a release was merged by a trusted person (S6.3).

Until the owner has tightened the rules of ``main``, the key of the App ``vilnacrm-app``
can put unreviewed code there. So a release is refused unless every commit since the
reviewed ``BASELINES`` commit is the merge of a pull request by a person in ``MERGERS``.
Both lists are kept for each service, so an entry for one never counts for another.
Two Apps may add commits that hold no code: ``vilnacrm-app`` pushes the changelog and
the version number, and ``vilna-release`` merges ``release.yaml`` or the kill of a flag.

The range does not start at the released commit, because ``release.yaml`` itself lies on
``main``: whoever can write there could name a bad commit as released and so hide it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

import tomllib
from _flag_change import FLAG_PATHS, requires_flags_lint
from _release_change import ChangeError, files
from _release_history import Releases
from _release_http import GitHub, NotTextError
from release_record import RELEASE_PATH, SHA_RE, parse

# Who may merge code that is released: account id and login. The id decides, because a
# login can be given up and registered again by somebody else.
OWNER, OWNER_LOGIN = 9444106, "Kravalg"
# api-gateway-service is in neither list until the owner names its mergers and its first
# reviewed commit, so every release of it is refused.
MERGERS = {
    "website": {OWNER: OWNER_LOGIN},
    "crm": {OWNER: OWNER_LOGIN},
    "user-service": {OWNER: OWNER_LOGIN},
}
VERSION_BOT = "vilnacrm-app[bot]"
RELEASE_BOT = "vilna-release[bot]"
CHANGELOG = "CHANGELOG.md"
VERSION_FILE = "package.json"
# The same for a Rust repository; the lock file repeats the version of its own packages.
CARGO_FILE, CARGO_LOCK = "Cargo.toml", "Cargo.lock"
# The whole line of the only top-level version, as the changelog action writes it.
VERSION_LINE_RE = re.compile(
    r'^  "version": "(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}"', re.MULTILINE
)
CARGO_VERSION_RE = re.compile(
    r'version = "((?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2})"'
)
CONTROL_RE = re.compile(r"[^\t\n\r\x20-\x7e\xa0-\U0010ffff]")
# The history of a service up to this commit of its main is accepted as it is. The first
# promotion to prod moves the start of the check forward by itself (``Origin._base``).
BASELINES = {
    "website": "80f7d411dbc76690fb3a7e662a682472a8a968ba",
    "crm": "056315097e94b937d872b5c6609c5d8c60159d19",
    "user-service": "510746938ad5f31f37137b97ec45debfa1d990c6",
}
VERSION_FILES = frozenset({CHANGELOG, VERSION_FILE, CARGO_FILE, CARGO_LOCK})
PROD_BRANCH = "deploy/prod"
PROTECTED = {"creation", "update", "deletion", "non_fast_forward"}
PAGE = 100
MAX_COMMITS = 400


class OriginError(ChangeError):
    """A commit of the release did not come from a trusted merge."""


@dataclass(frozen=True)
class Origin:
    """Reads the history of one service repository."""

    github: GitHub
    repo: str

    def check(self, head: str) -> int:
        """Refuse an untrusted commit up to ``head``; return the number checked."""
        parent = base = self._base()
        commits = [] if base == head else self._range(base, head)
        for commit in commits:
            sha = commit["sha"]
            if [item["sha"] for item in commit["parents"]] != [parent]:
                raise OriginError(f"commit {sha} is not a single step after {parent}")
            reason = self._untrusted(sha, parent)
            if reason:
                raise OriginError(f"commit {sha} {reason}")
            parent = sha
        if parent != head:
            raise OriginError(f"the history between {base} and {head} is incomplete")
        return len(commits)

    def _base(self) -> str:
        """Return the newest commit up to which the history needs no check any more."""
        base = BASELINES.get(self.repo.rpartition("/")[2])
        if base is None:
            raise OriginError(f"{self.repo} has no reviewed first commit in BASELINES")
        proven = self._proven()
        # A person may have moved BASELINES past it.
        if proven and self._call(f"compare/{base}...{proven}")["status"] == "ahead":
            return proven
        return base

    def _proven(self) -> str | None:
        """Return the source commit of the release in prod, or ``None``.

        The release App writes only a release that has passed this check, and a checked
        commit never changes. The rules must be there, but they do not say who may
        bypass them, and this token cannot read that. So the log of GitHub must name the
        App for every commit that the branch lists. After one commit of anybody else
        none of them counts.
        """
        head = self.github.branch(self.repo, PROD_BRANCH)
        if head is None:
            return None
        rules = {item["type"] for item in self._call(f"rules/branches/{PROD_BRANCH}")}
        if not PROTECTED <= rules:
            return None
        service = self.repo.rpartition("/")[2]
        line = Releases(self.github, service).history(head, strict=True)
        if not {head} <= {commit for commit, _ in line} <= self._written_by_app():
            return None
        return line[0][1].source_sha

    def _written_by_app(self) -> set[str]:
        """Return the commits that the release App put on ``deploy/prod``."""
        items = self._activity(PROD_BRANCH, RELEASE_BOT)
        kinds = {"push", "branch_creation"}
        return {item["after"] for item in items if item["activity_type"] in kinds}

    def _activity(self, branch: str, actor: str) -> list[Any]:
        """Return what GitHub logged about a branch for one actor."""
        name = actor.replace("[", "%5B").replace("]", "%5D")
        query = f"ref=refs/heads/{branch}&actor={name}&per_page={PAGE}"
        return [
            item
            for item in self._call(f"activity?{query}")
            if (item["actor"] or {}).get("login") == actor
            and item["ref"] == f"refs/heads/{branch}"
        ]

    def _call(self, path: str) -> Any:
        return self.github.call("GET", f"repos/{self.repo}/{path}")

    def _range(self, base: str, head: str) -> list[Any]:
        """Return the commits after ``base`` up to ``head``, oldest first."""
        if not SHA_RE.fullmatch(head):
            raise OriginError("the released commit is not a full SHA")
        commits: list[Any] = []
        for page in range(1, MAX_COMMITS // PAGE + 1):
            found = self._call(f"compare/{base}...{head}?per_page={PAGE}&page={page}")
            if found["status"] != "ahead" or found["total_commits"] > MAX_COMMITS:
                raise OriginError(f"{head} is not a short way ahead of {base}")
            commits += found["commits"]
            if len(commits) >= found["total_commits"]:
                break
        return commits

    def _untrusted(self, sha: str, parent: str) -> str:
        """Return why a commit is not trusted, or ``""``."""
        numbers = [
            item["number"]
            for item in self._call(f"commits/{sha}/pulls")
            if item["merge_commit_sha"] == sha and item["merged_at"]
        ]
        if len(numbers) > 1:
            return f"belongs to several pull requests: {numbers}"
        if numbers:
            return self._untrusted_merge(numbers[0], sha, parent)
        if not self._pushed_by_version_bot(sha, parent):
            return "has no merged pull request"
        return self._untrusted_change(sha, parent, VERSION_FILES)

    def _untrusted_merge(self, number: int, sha: str, parent: str) -> str:
        pull = self._call(f"pulls/{number}")
        what = f"was merged with pull request #{number}"
        target = (pull["base"]["repo"]["full_name"], pull["base"]["ref"])
        if not pull["merged"] or target != (self.repo, "main"):
            return f"{what}, which did not go to main of {self.repo}"
        # With auto-merge, commits that come after the click are merged in its name.
        if pull["auto_merge"]:
            return f"{what} by auto-merge"
        merger = pull["merged_by"] or {}
        trusted = MERGERS[self.repo.rpartition("/")[2]]
        if merger.get("type") == "User" and merger.get("id") in trusted:
            return ""
        if merger.get("type") == "Bot" and merger.get("login") == RELEASE_BOT:
            return self._untrusted_release(sha, parent)
        return f"{what} by {merger.get('login')}, who is not on the list of mergers"

    def _untrusted_release(self, sha: str, parent: str) -> str:
        """Return why a merge by the release App is not trusted, or ``""``.

        A kill counts only where the required flags-lint lets nothing else pass.
        """
        problem = self._untrusted_change(sha, parent, {RELEASE_PATH})
        if problem and requires_flags_lint(
            self._call("rules/branches/main?per_page=100")
        ):
            return self._untrusted_change(sha, parent, FLAG_PATHS.values())
        return problem

    def _untrusted_change(self, sha: str, parent: str, allowed: Collection[str]) -> str:
        """Return what an App changed besides the ``allowed`` files, or ``""``."""
        before = files(self.github, self.repo, parent)
        after = files(self.github, self.repo, sha)
        changed = {name for name, _ in before.items() ^ after.items()}
        if not changed <= set(allowed):
            return f"is by an App and changes {sorted(changed - set(allowed))[:5]}"
        # Another mode would turn a file into a link or a program.
        if any(after.get(name, ("", ""))[0] != "100644" for name in changed):
            return "is by an App and changes the kind of a file"
        texts = {
            name: (
                self._text(name, parent) if name in before else "",
                self._text(name, sha),
            )
            for name in sorted(changed)
        }
        if RELEASE_PATH in changed:
            parse(texts[RELEASE_PATH][1], self.repo.rpartition("/")[2])
        name = _changed_beyond_version(texts)
        return name and f"is by an App and changes more of {name} than the version"

    def _pushed_by_version_bot(self, sha: str, parent: str) -> bool:
        """Return whether the App pushed exactly this one commit to ``main``."""
        fields = ("after", "before", "activity_type")
        return any(
            tuple(item[key] for key in fields) == (sha, parent, "push")
            for item in self._activity("main", VERSION_BOT)
        )

    def _text(self, name: str, ref: str) -> str:
        """Return a file as text; raise when it is absent or no plain text."""
        try:
            found = self.github.file(self.repo, name, ref)
        except NotTextError:
            found = None
        if found is None or CONTROL_RE.search(found[0]):
            raise OriginError(f"{name} of {ref} is missing or not plain text")
        return found[0]


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Build an object; refuse a repeated key, because parsers differ about it."""
    document = dict(pairs)
    if len(document) != len(pairs):
        raise ValueError("repeated key")
    return document


def _changed_beyond_version(texts: dict[str, tuple[str, str]]) -> str:
    """Return the version file that changed in more than the version, or ``""``."""
    if VERSION_FILE in texts and not only_version(*texts[VERSION_FILE]):
        return VERSION_FILE
    if {CARGO_FILE, CARGO_LOCK} & texts.keys() and not only_cargo_version(texts):
        return CARGO_FILE
    return ""


def only_version(before: str, after: str) -> bool:
    """Return whether two ``package.json`` texts differ only in the top version.

    The texts are compared, not the parsed documents: two parsers may read the same
    text differently, for example when a key is repeated.
    """
    old, new = VERSION_LINE_RE.findall(before), VERSION_LINE_RE.findall(after)
    if len(old) != 1 or len(new) != 1:
        return False
    expected = VERSION_LINE_RE.sub(lambda _: new[0], before)
    try:
        documents = [
            json.loads(text, object_pairs_hook=_unique) for text in (before, after)
        ]
        versions = [f'  "version": "{item["version"]}"' for item in documents]
    except (ValueError, KeyError, TypeError):
        return False
    return after == expected and versions == [old[0], new[0]]


def only_cargo_version(texts: dict[str, tuple[str, str]]) -> bool:
    """Return whether the Cargo files differ only in the version of the workspace.

    ``texts`` holds each changed file before and after. ``Cargo.toml`` must be among
    them, and ``Cargo.lock`` may follow it only for packages without a source, which are
    those of the repository itself.
    """
    manifest = _version_lines(*texts.get(CARGO_FILE, ("", "")))
    if len(manifest) != 1:
        return False
    try:
        old, new = map(tomllib.loads, texts[CARGO_FILE])
        lock, locked = map(tomllib.loads, texts.get(CARGO_LOCK, ("", "")))
        if not _cargo_moved(old, new, *manifest[0]):
            return False
        return CARGO_LOCK not in texts or (
            set(_version_lines(*texts[CARGO_LOCK])) == set(manifest)
            and _lock_moved(lock, locked, *manifest[0])
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def _version_lines(before: str, after: str) -> list[tuple[str, str]]:
    """Return old and new version per changed line; nothing for any other change."""
    old, new = before.split("\n"), after.split("\n")
    if len(old) != len(new):
        return []
    found = []
    for pair in zip(old, new):
        if pair[0] != pair[1]:
            first, last = map(CARGO_VERSION_RE.fullmatch, pair)
            if not first or not last:
                return []
            found.append((first[1], last[1]))
    return found


def _cargo_moved(
    before: dict[str, Any], after: dict[str, Any], old: str, new: str
) -> bool:
    """Return whether the changed line is the version of the workspace or package."""
    for document in (before, after):
        owner = document.get("workspace", document)["package"]
        if owner["version"] != (old if document is before else new):
            return False
        del owner["version"]
    return before == after


def _lock_moved(
    before: dict[str, Any], after: dict[str, Any], old: str, new: str
) -> bool:
    """Return whether only packages of the repository went from ``old`` to ``new``."""
    for first, last in zip(before["package"], after["package"], strict=True):
        if first != last:
            if "source" in first or (first["version"], last["version"]) != (old, new):
                return False
            last["version"] = old
    return before == after
