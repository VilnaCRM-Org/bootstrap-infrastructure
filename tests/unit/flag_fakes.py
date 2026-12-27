"""One flag file and a small GitHub for the tests of the flags (S37.10, S37.13)."""

from __future__ import annotations

import base64
import io
import json
import re
import urllib.error
from datetime import datetime, timezone
from email.message import Message
from typing import Any

REPO = "VilnaCRM-Org/website"
NOW = datetime(2026, 12, 24, 12, tzinfo=timezone.utc)
MAIN, HEAD, OTHER = "a" * 40, "b" * 40, "c" * 40
PATH = "deploy/flags/test.yaml"
HERO, SEARCH = "website.hero", "website.search"
TEXT = """\
# Flags of the website.
website.hero:
  codeDefault: plain
  variations: {control: plain, blue: blue, red: red}
  experiment:
    owner: "@VilnaCRM-Org/web"
    hypothesis: A coloured hero brings more sign-ups.
    metrics: {primary: signup_rate, secondary: [bounce_rate]}
    guardrails:
      - {name: errors, query: "sum(rate(errors[5m])) > 1"}
    killCondition: A guardrail is broken for 5 minutes.
    control: control
    startDate: "2026-12-20"
    maximumDurationDays: 14
    minimumSampleSize: 1000
    qaRules: [qa-blue]
  targeting:
    - name: qa-blue # forced
      query: qa-agents eq "website.hero=blue"
      variation: blue
    - name: qa
      query: qa eq true
      percentage:
        blue: 50
        red: 50 # QA sees both
    - name: loyal
      query: visits gt 10
      percentage: {control: 95, red: 5}
  defaultRule: {variation: control} # the start
  scheduledRollout:
    - date: 2026-12-21T09:00:00Z
      defaultRule: {percentage: {control: 99, blue: 0.5, red: 0.5}}
    - date: 2026-12-27T09:00:00Z
      defaultRule: {percentage: {control: 95, blue: 2.5, red: 2.5}} # the last step

# A ladder flag.
website.search:
  codeDefault: false
  variations: {"on": true, "off": false}
  targeting:
    - {name: qa, query: qa eq true, variation: "on"}
  defaultRule: {variation: "off"}
  scheduledRollout:
    - date: 2026-12-26T09:00:00Z
      defaultRule: {percentage: {"on": 1, "off": 99}}
    - date: 2026-12-27T09:00:00Z
      defaultRule: {percentage: {"on": 5, "off": 95}}
"""
CHECKS = ("release / Release shape", "flags / Flags lint")


def error(status: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("u", status, "x", Message(), None)


def rules(patterns: list[str], *checks: str) -> list[dict[str, Any]]:
    """Return the rules of ``main`` with one reviewer and these checks."""
    reviewer = {"file_patterns": patterns, "minimum_approvals": 1}
    required = [{"context": name, "integration_id": 15368} for name in checks]
    return [
        {"type": "deletion", "ruleset_id": 1},
        {"type": "non_fast_forward", "ruleset_id": 1},
        {
            "type": "pull_request",
            "ruleset_id": 2,
            "parameters": {"required_reviewers": [reviewer]},
        },
        {
            "type": "required_status_checks",
            "ruleset_id": 2,
            "parameters": {
                "strict_required_status_checks_policy": True,
                "required_status_checks": required,
            },
        },
    ]


class FakeGitHub:
    """An opener that answers like GitHub for the repositories of the services.

    ``trees`` maps a commit to its files, each with its mode and its text.
    """

    def __init__(self, text: str | None = TEXT) -> None:
        files = {"src/a.ts": ("100644", "a")}
        if text is not None:
            files[PATH] = ("100644", text)
        self.trees: dict[str, dict[str, tuple[str, str]]] = {MAIN: files}
        self.parents = {MAIN: [OTHER]}
        self.pulls: list[dict[str, Any]] = []
        self.branch_rules: list[dict[str, Any]] = [
            {"type": name} for name in ("creation", "update", "deletion")
        ]
        self.main_rules: list[dict[str, Any]] = []
        self.bypass = "never"
        self.merge_answers: list[int] = []
        self.failures: dict[str, int] = {}
        self.calls: list[tuple[str, str, Any]] = []

    def commit(self, sha: str, text: str, parent: str = MAIN) -> None:
        self.trees[sha] = {**self.trees[parent], PATH: ("100644", text)}
        self.parents[sha] = [parent]

    def pull(self, sha: str, login: str, branch: str, **more: Any) -> dict[str, Any]:
        item = {
            "number": len(self.pulls) + 1,
            "state": "open",
            "merged": False,
            "merged_at": None,
            "user": {"login": login},
            "base": {"ref": "main"},
            "head": {"sha": sha, "ref": branch, "repo": {"full_name": REPO}},
            **more,
        }
        self.pulls.append(item)
        return item

    def writes(self) -> list[str]:
        return [f"{verb} {path}" for verb, path, _ in self.calls if verb != "GET"]

    def __call__(self, message: Any, timeout: float) -> io.BytesIO:
        assert timeout > 0
        verb, url = message.get_method(), message.full_url
        path = url.removeprefix("https://api.github.com/repos/VilnaCRM-Org/")
        body = json.loads(message.data) if message.data else None
        self.calls.append((verb, path, body))
        for part, status in self.failures.items():
            if part in f"{verb} {path}":
                raise error(status)
        answer = self.answer(verb, path.partition("/")[2], body)
        return io.BytesIO(b"" if answer is None else json.dumps(answer).encode())

    def answer(self, verb: str, path: str, body: Any) -> Any:
        if verb != "GET":
            return self._write(verb, path, body)
        routes = {
            r"git/ref/heads/main": self._main,
            r"contents/(.*)\?ref=(.*)": self._contents,
            r"compare/(.*)\.\.\.(.*)": self._compare,
            r"git/trees/(.*)\?recursive=1": self._tree,
            r"pulls\?(.*)": self._listed,
            r"pulls/(\d+)": lambda number: self.pulls[int(number) - 1],
            r"rules/branches/(.*)\?per_page=100": self._rules,
            r"rulesets/\d+": lambda: {"current_user_can_bypass": self.bypass},
        }
        for pattern, route in routes.items():
            match = re.fullmatch(pattern, path)
            if match:
                return route(*match.groups())
        raise AssertionError(path)

    def _main(self) -> Any:
        return {"ref": "refs/heads/main", "object": {"type": "commit", "sha": MAIN}}

    def _contents(self, path: str, commit: str) -> Any:
        if path not in self.trees[commit]:
            raise error(404)
        text = self.trees[commit][path][1]
        content = base64.b64encode(text.encode()).decode()
        return {"content": content, "sha": f"blob-{commit[0]}"}

    def _compare(self, _main: str, head: str) -> Any:
        parents = [{"sha": item} for item in self.parents[head]]
        return {
            "merge_base_commit": {"sha": self.parents[head][0]},
            "commits": [{"sha": head, "parents": parents}],
        }

    def _tree(self, commit: str) -> Any:
        tree = [
            {"path": path, "mode": mode, "sha": text, "type": "blob"}
            for path, (mode, text) in self.trees[commit].items()
        ]
        return {"tree": tree, "truncated": False}

    def _listed(self, query: str) -> Any:
        match = re.search(r"head=VilnaCRM-Org:([^&]*)", query)
        assert match
        return [item for item in self.pulls if item["head"]["ref"] == match.group(1)]

    def _rules(self, branch: str) -> Any:
        return self.main_rules if branch == "main" else self.branch_rules

    def _write(self, verb: str, path: str, body: Any) -> Any:
        if path.endswith("/merge"):
            return self._merge(int(path.split("/")[1]))
        if verb == "PUT":
            self.commit(HEAD, base64.b64decode(body["content"]).decode())
        elif verb == "POST" and path == "pulls":
            return self.pull(HEAD, "vilna-release[bot]", body["head"])
        elif verb == "PATCH" and path.startswith("pulls/"):
            self.pulls[int(path.split("/")[1]) - 1].update(body)
        return None

    def _merge(self, number: int) -> Any:
        if self.merge_answers:
            raise error(self.merge_answers.pop(0))
        self.pulls[number - 1].update(merged=True, state="closed", merged_at="now")
        return {"merged": True}
