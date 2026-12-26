"""The kill pull request, as GitHub shows it (S37.13, FR-45).

Standard library only: the job that holds the App token installs nothing. The content of
the file is judged by ``flags-lint``; a repository without that required check gets no
pass for such a pull request.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from _release_change import Change, ChangeError

ENVIRONMENTS = ("test", "prod")
FLAG_PATHS = {env: f"deploy/flags/{env}.yaml" for env in ENVIRONMENTS}
# The required check of flags-lint.yml and the App "GitHub Actions" that reports it.
FLAGS_CHECK = ("flags / Flags lint", 15368)


def kill_branch(env: str, key: str) -> str:
    """Return the branch of a kill; the rules of ``release/*`` protect it."""
    return f"release/flag-kill-{key}-{env}"


def one_flag_file(change: Change) -> str:
    """Return the only file of the change; refuse anything but one commit to it."""
    if change.commits != [(change.head, [change.base])]:
        raise ChangeError("a kill is exactly one commit")
    path = next(iter(change.names), "")
    if len(change.names) != 1 or path not in FLAG_PATHS.values():
        raise ChangeError("a kill changes only one file of deploy/flags")
    if path not in change.before or change.after.get(path, ("", ""))[0] != "100644":
        raise ChangeError(f"{path} is not an ordinary file that exists already")
    return path


def requires_flags_lint(rules: Sequence[Any]) -> bool:
    """Return whether a merge to the branch with these rules needs ``flags-lint``."""
    return FLAGS_CHECK in {
        (check["context"], check.get("integration_id"))
        for rule in rules
        if rule["type"] == "required_status_checks"
        for check in rule["parameters"]["required_status_checks"]
    }


def requires_newest_main(rules: Sequence[Any]) -> bool:
    """Return whether a change must be checked again after another one was merged."""
    return any(
        rule["parameters"].get("strict_required_status_checks_policy") is True
        for rule in rules
        if rule["type"] == "required_status_checks"
    )
