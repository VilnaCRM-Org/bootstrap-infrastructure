"""What a commit changes, read only at commits (S6.3 and S8.3).

A pull request can get a new commit between two reads. So nothing here reads the files
or the commits of a pull request: the caller names its head once, and every answer is
about that commit.

Author, committer and the "verified" mark of a commit prove nothing here. GitHub signs
the squash merge of a pull request with the name of its author, whoever merges it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from _release_http import GitHub
from release_record import RELEASE_PATH

Files = Mapping[str, tuple[str, str]]


class ChangeError(Exception):
    """A change is not what it must be, or it cannot be read completely."""


def files(github: GitHub, repo: str, commit: str) -> Files:
    """Return mode and content id of every file of a commit."""
    tree = github.call("GET", f"repos/{repo}/git/trees/{commit}?recursive=1")
    if tree["truncated"]:
        raise ChangeError(f"the file list of {commit} is incomplete")
    return {
        item["path"]: (item["mode"], item["sha"])
        for item in tree["tree"]
        if item["type"] != "tree"
    }


class Change:
    """Everything between ``main`` and one head."""

    def __init__(self, github: GitHub, repo: str, main: str, head: str) -> None:
        """Compare the head with the commit of ``main`` that it starts from."""
        compared: Any = github.call("GET", f"repos/{repo}/compare/{main}...{head}")
        self.github, self.repo, self.head = github, repo, head
        self.base = str(compared["merge_base_commit"]["sha"])
        self.commits = [
            (item["sha"], [parent["sha"] for parent in item["parents"]])
            for item in compared["commits"]
        ]
        self.before = files(github, repo, self.base)
        self.after = files(github, repo, head)
        self.names = {name for name, _ in self.before.items() ^ self.after.items()}

    def release_text(self) -> str:
        """Return ``release.yaml`` of the head; refuse a link or a program."""
        found = self.github.file(self.repo, RELEASE_PATH, self.head)
        if found is None or self.after.get(RELEASE_PATH, ("", ""))[0] != "100644":
            raise ChangeError(f"{RELEASE_PATH} is not an ordinary file")
        return found[0]

    def one_release(self) -> str:
        """Return the new ``release.yaml``; refuse anything but this one change."""
        if self.commits != [(self.head, [self.base])]:
            raise ChangeError("a release is exactly one commit")
        if self.names != {RELEASE_PATH} or RELEASE_PATH not in self.before:
            raise ChangeError(f"a release changes only {RELEASE_PATH}")
        return self.release_text()
