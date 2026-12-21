"""GitHub access and names-only check findings of the cluster secrets helper.

Every call is a fixed-argv ``gh`` invocation without a shell; values travel
only through stdin and error messages carry the command and exit code only.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from _cluster_secrets_errors import ClusterSecretsError, Runner

WG_PREFIX = "CONTABO_WG_PRIVATE_KEY_"
REVIEWER_LOGINS = frozenset({"Kravalg", "dmytrocraft"})


class Gh:
    """Fixed-argv ``gh`` calls; values travel only through stdin."""

    def __init__(self, runner: Runner, repo: str) -> None:
        """Bind the injected runner and the repository slug."""
        self.runner = runner
        self.repo = repo

    def _run(self, argv: Sequence[str], stdin: str | None = None) -> str:
        done = self.runner(
            ["gh", *argv],
            shell=False,
            check=False,
            capture_output=True,
            text=True,
            input=stdin,
        )
        if done.returncode != 0:
            raise ClusterSecretsError(f"`gh {argv[0]}` failed (exit {done.returncode})")
        return str(done.stdout)

    def lines(self, path: str, jq: str) -> list[str]:
        """Return the jq output lines of a paginated API read."""
        out = self._run(["api", path, "--paginate", "--jq", jq])
        return [line for line in out.splitlines() if line]

    def secret_names(self, path: str) -> set[str]:
        """Return secret names (never values) listed at ``path``."""
        return set(self.lines(path, ".secrets[].name"))

    def meta(self, path: str) -> dict[str, Any]:
        """Return the JSON metadata at ``path``."""
        try:
            data = json.loads(self._run(["api", path]))
        except json.JSONDecodeError as error:
            raise ClusterSecretsError("`gh api` returned invalid JSON") from error
        if not isinstance(data, dict):
            raise ClusterSecretsError("`gh api` returned an unexpected shape")
        return data

    def set_secret(self, env: str, name: str, value: str) -> None:
        """Store one environment secret; the value is stdin only."""
        self._run(
            ["secret", "set", name, "--env", env, "--repo", self.repo], stdin=value
        )


def existing(gh: Gh, env_name: str) -> set[str]:
    """Secret names stored in one GitHub Environment."""
    return gh.secret_names(f"repos/{gh.repo}/environments/{env_name}/secrets")


def environment_findings(gh: Gh, env_name: str, required: set[str]) -> list[str]:
    """Findings for one environment: missing and foreign names, reviewers."""
    names = existing(gh, env_name)
    findings = [f"{env_name}: missing {n}" for n in sorted(required - names)]
    foreign = {n for n in names if n.startswith(WG_PREFIX)} - required
    findings += [f"{env_name}: foreign WireGuard name {n}" for n in sorted(foreign)]
    meta = gh.meta(f"repos/{gh.repo}/environments/{env_name}")
    return findings + reviewer_findings(meta, env_name)


def _allowed_reviewer(reviewer: dict[str, Any]) -> bool:
    login = (reviewer.get("reviewer") or {}).get("login")
    return reviewer.get("type") == "User" and login in REVIEWER_LOGINS


def reviewer_findings(meta: dict[str, Any], env_name: str) -> list[str]:
    """Require reviewers, every one a User drawn from the allowed logins."""
    rules = meta.get("protection_rules") or []
    reviewers = [
        reviewer
        for rule in rules
        if rule.get("type") == "required_reviewers"
        for reviewer in rule.get("reviewers") or []
    ]
    if not reviewers:
        return [f"{env_name}: no required reviewer"]
    if all(_allowed_reviewer(r) for r in reviewers):
        return []
    allowed = " and ".join(sorted(REVIEWER_LOGINS))
    return [f"{env_name}: reviewers must be Users drawn only from {allowed}"]


def scope_findings(gh: Gh, bootstrap: set[str]) -> list[str]:
    """Bootstrap names must not exist at repository or organization level."""
    findings = []
    for kind, path in (
        ("repository", f"repos/{gh.repo}/actions/secrets"),
        ("organization", f"repos/{gh.repo}/actions/organization-secrets"),
    ):
        names = gh.secret_names(path) & bootstrap
        findings += [f"{kind} secret uses bootstrap name {n}" for n in sorted(names)]
    return findings
