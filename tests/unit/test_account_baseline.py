"""Unit tests of the account baseline (issues 703 and 706, S36.21 and S36.24)."""

from __future__ import annotations

import copy
import importlib
import io
import json
import re
import subprocess
import sys
import urllib.error
from collections.abc import Callable
from datetime import UTC, date, datetime
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests" / "unit"))

import account_baseline as baseline  # noqa: E402

LIST = json.loads((ROOT / baseline.BASELINE).read_text("utf-8"))
SECRET = "the-token-value"  # nosec B105
TODAY = date(2026, 12, 25)


def _token(name: str, grants: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    """Return a token in the shape of the Cloudflare API."""
    policies = [
        {
            "effect": "allow",
            "permission_groups": [{"id": "x", "name": g} for g in grant["groups"]],
            "resources": {baseline.resource_key(LIST["cloudflare"], grant["on"]): "*"},
        }
        for grant in grants
    ]
    return {"name": name, "status": "active", "policies": policies, **extra}


class Live:
    """The answers of GitHub and Cloudflare when everything follows the list."""

    def __init__(self) -> None:
        reviewer = {"type": "User", "reviewer": {"login": "Kravalg"}}
        rules = [{"type": "required_reviewers", "reviewers": [reviewer]}]
        repo = "repos/VilnaCRM-Org/bootstrap-infrastructure"
        review = {
            "required_approving_review_count": 2,
            "require_code_owner_review": True,
        }
        self.ruleset: dict[str, Any] = {
            "enforcement": "active",
            "bypass_actors": [{"actor_type": "User", "actor_id": 9444106}],
            "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
            "rules": [
                {"type": "pull_request", "parameters": review},
                *({"type": r} for r in LIST["github"]["ruleset"]["rules"][:3]),
                {"type": "required_status_checks", "parameters": None},
            ],
        }
        org = "orgs/VilnaCRM-Org"
        self.gh: dict[str, Any] = {
            org: {"two_factor_requirement_enabled": True},
            f"{org}/members?filter=2fa_disabled&per_page=100": "",
            f"{org}/outside_collaborators?filter=2fa_disabled&per_page=100": "",
            f"{repo}/rulesets?per_page=100": "7\n",
            f"{repo}/rulesets/7": self.ruleset,
            f"{repo}/environments/contabo-prod": {"protection_rules": rules},
            f"{repo}/environments/contabo-test": {"protection_rules": rules},
        }
        self.tokens = [_token(n, g) for n, g in LIST["cloudflare"]["tokens"].items()]
        self.members: list[Any] = [
            {"user": {"two_factor_authentication_enabled": True}}
        ]
        self.answer: Callable[[str], Any] = self._cloudflare
        self.requests: list[Any] = []

    def runner(self, argv: list[str], **_kwargs: Any) -> Any:
        """Answer one ``gh api`` call."""
        answer = self.gh.get(argv[2])
        if answer is None:
            return subprocess.CompletedProcess(argv, 1, "", "")
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return subprocess.CompletedProcess(argv, 0, text, "")

    def _cloudflare(self, url: str) -> Any:
        entries = self.tokens if "/tokens?" in url else self.members
        page = int(url.rpartition("page=")[2])
        part = entries[(page - 1) * baseline.PAGE : page * baseline.PAGE]
        return {"success": True, "result": part}

    def opener(self, request: Any, timeout: int) -> io.BytesIO:
        """Answer one Cloudflare request."""
        assert timeout == baseline.TIMEOUT
        self.requests.append(request)
        answer = self.answer(request.full_url)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(
            answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        )

    def findings(self, listed: dict[str, Any] | None = None) -> list[str]:
        """Verify these answers against the list, with every manual item checked."""
        listed = copy.deepcopy(listed or LIST)
        for item in listed["manual"]:
            item["checked"] = TODAY.isoformat()
        gh = baseline.Gh(self.runner, listed["github"]["repository"])
        return baseline.verify(listed, gh, self.opener, SECRET, TODAY)


def test_accounts_that_follow_the_list_have_no_finding() -> None:
    live = Live()
    assert live.findings() == []
    assert {request.get_method() for request in live.requests} == {"GET"}
    assert all(r.full_url.startswith(baseline.API) for r in live.requests)


def test_the_token_table_is_the_state_backend_program(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The list and the program that makes the tokens cannot drift apart."""
    program = importlib.import_module("test_contabo_state_backend_program")
    cloudflare = LIST["cloudflare"]
    recorder = program._run_program(
        monkeypatch, zone_ids=cloudflare["zones"], copies=program.committed_copies()
    )
    names = {f"id-{i}": name for i, name in enumerate(recorder.group_names)}
    names |= {f"scoped-{name}": name for name, _ in recorder.scoped_groups}
    made = {
        token["name"]: {
            (
                policy["effect"],
                frozenset(names[g["id"]] for g in policy["permission_groups"]),
                frozenset(json.loads(policy["resources"])),
            )
            for policy in token["policies"]
        }
        for token in recorder.of_kind("AccountToken")
    }
    assert made == {
        name: baseline.wanted_policies(cloudflare, grants)
        for name, grants in cloudflare["tokens"].items()
    }


def test_the_ids_are_those_of_the_stacks() -> None:
    state = (ROOT / "pulumi/state-backend/Pulumi.state.yaml").read_text("utf-8")
    cloudflare = LIST["cloudflare"]
    for value in (cloudflare["accountId"], *cloudflare["zones"].values()):
        assert value in state


def test_the_aws_controls_stay_exceptions_until_the_owner_signs() -> None:
    specs = ROOT / "specs/issue-307-k8s-native-platform"
    matrix = (specs / "parity-matrix.md").read_text("utf-8")
    exceptions = matrix.partition("verified by the stories named in their row")[0]
    for row in ("PM-199", "PM-200", "PM-201"):
        *_, last = re.findall(rf"(?m)^\| {row} \|.*$", exceptions)
        assert "Greenfield:" in last and "verified by S36.21" in last
    assert "PM-199 to PM-201" in LIST["notUsed"]["AWS"]
    assert "S0.13" in LIST["notUsed"]["AWS"]


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (False, "the organization does not require two-factor login"),
        (None, "two-factor requirement not readable; log in as an owner"),
    ],
)
def test_the_organization_must_require_a_second_factor(
    answer: bool | None, expected: str
) -> None:
    live = Live()
    live.gh["orgs/VilnaCRM-Org"] = {"two_factor_requirement_enabled": answer}
    assert live.findings() == [f"GitHub: {expected}"]


def test_a_person_without_a_second_factor_is_named() -> None:
    live = Live()
    path = "orgs/VilnaCRM-Org/outside_collaborators?filter=2fa_disabled&per_page=100"
    live.gh[path] = "someone\n"
    expected = "GitHub: someone (outside_collaborators) has no two-factor login"
    assert live.findings() == [expected]


def _weaken(ruleset: dict[str, Any], key: str) -> None:
    review = ruleset["rules"][0]["parameters"]
    changes: dict[str, Callable[[], Any]] = {
        "bypass": lambda: ruleset["bypass_actors"].append(
            {"actor_type": "Integration", "actor_id": 1}
        ),
        "no bypass": lambda: ruleset.pop("bypass_actors"),
        "off": lambda: ruleset.update(enforcement="evaluate"),
        "other branch": lambda: ruleset["conditions"].update(
            ref_name={"include": ["refs/heads/x"], "exclude": []}
        ),
        "excluded": lambda: ruleset["conditions"]["ref_name"].update(exclude=["x"]),
        "deletion": lambda: ruleset["rules"].pop(2),
        "one approval": lambda: review.update(required_approving_review_count=1),
        "no owner": lambda: review.update(require_code_owner_review=False),
    }
    changes[key]()


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("bypass", "Integration 1 may skip the rules"),
        ("no bypass", "bypass list of the ruleset not readable; log in as an owner"),
        ("off", "the ruleset main is not active"),
        ("other branch", "the ruleset main does not cover the default branch"),
        ("excluded", "the ruleset main does not cover the default branch"),
        ("deletion", "the ruleset main has no rule deletion"),
        ("one approval", "fewer than 2 approvals"),
        ("no owner", "no review by a code owner is required"),
    ],
)
def test_a_weaker_ruleset_is_a_finding(change: str, expected: str) -> None:
    live = Live()
    _weaken(live.ruleset, change)
    assert live.findings() == [f"GitHub: {expected}"]


def test_a_missing_ruleset_and_a_wrong_reviewer_are_findings() -> None:
    live = Live()
    repo = "repos/VilnaCRM-Org/bootstrap-infrastructure"
    live.gh[f"{repo}/rulesets?per_page=100"] = ""
    live.gh[f"{repo}/environments/contabo-prod"] = {"protection_rules": []}
    assert live.findings() == [
        "GitHub: 0 branch rulesets are named main, not one",
        "GitHub: contabo-prod: no required reviewer",
    ]


def test_an_unreadable_github_answer_is_a_finding() -> None:
    live = Live()
    del live.gh["repos/VilnaCRM-Org/bootstrap-infrastructure/rulesets/7"]
    assert live.findings() == ["GitHub: not readable: `gh api` failed (exit 1)"]
    live = Live()
    del live.ruleset["conditions"]
    assert live.findings() == ["GitHub: not readable: KeyError"]


ACCOUNT = f"com.cloudflare.api.account.{LIST['cloudflare']['accountId']}"


def test_a_wider_token_is_a_finding() -> None:
    live = Live()
    read = next(t for t in live.tokens if t["name"] == "contabo-clusters-r2-read")
    groups = read["policies"][0]["permission_groups"]
    groups.append({"id": "y", "name": "Workers R2 Storage Write"})
    assert live.findings() == [
        "Cloudflare: token contabo-clusters-r2-read has more than the list: "
        f"Workers R2 Storage Read, Workers R2 Storage Write on {ACCOUNT}"
    ]


def test_a_token_on_every_bucket_is_wider_than_one_bucket() -> None:
    live = Live()
    etcd = next(t for t in live.tokens if t["name"] == "k3s-etcd-main")
    etcd["policies"][0]["resources"] = {ACCOUNT: "*"}
    (finding,) = live.findings()
    assert "token k3s-etcd-main has more than the list" in finding


def test_a_narrower_or_inactive_token_is_a_finding() -> None:
    live = Live()
    admin = next(t for t in live.tokens if t["name"] == "contabo-clusters-r2-admin")
    admin.update(policies=[], status="disabled")
    assert live.findings() == [
        "Cloudflare: token contabo-clusters-r2-admin is not active",
        "Cloudflare: token contabo-clusters-r2-admin lacks: "
        f"Workers R2 Storage Write on {ACCOUNT}",
    ]


def test_unknown_doubled_and_missing_tokens_are_findings() -> None:
    live = Live()
    first, second = live.tokens[0], live.tokens.pop()
    live.tokens += [_token("bootstrap", []), first]
    assert live.findings() == [
        "Cloudflare: token 'bootstrap' is not on the list; revoke it",
        f"Cloudflare: two tokens are named {first['name']!r}",
        f"Cloudflare: token {second['name']} is missing",
    ]


def test_the_token_of_the_check_itself_may_exist() -> None:
    live = Live()
    ((name, grants),) = LIST["cloudflare"]["temporaryTokens"].items()
    live.tokens.append(_token(name, grants, status="expired"))
    assert live.findings() == []


@pytest.mark.parametrize(
    ("members", "expected"),
    [
        ([], "the list of members is empty"),
        ([{"user": None}], "member 1 of the list has no two-factor login"),
        (
            [{"user": {"email": "a@b.c", "two_factor_authentication_enabled": False}}],
            "member 1 of the list has no two-factor login",
        ),
    ],
)
def test_a_cloudflare_member_needs_a_second_factor(
    members: list[Any], expected: str
) -> None:
    live = Live()
    live.members = members
    assert live.findings() == [f"Cloudflare: {expected}"]


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (urllib.error.HTTPError("u", 403, "no", Message(), io.BytesIO()), "HTTP 403"),
        (OSError(SECRET), "no usable answer"),
        (b"<html>", "no usable answer"),
        ([], "no success in the answer"),
        ({"success": False}, "no success in the answer"),
        ({"success": True, "result": None}, "no list in the answer"),
        ({"success": True, "result": [{"name": "x"}] * 50}, "the pages repeat"),
        ({"success": True, "result": ["x"]}, "TypeError"),
    ],
)
def test_an_unreadable_cloudflare_answer_is_a_finding(answer: Any, reason: str) -> None:
    live = Live()
    live.answer = lambda _url: answer
    assert live.findings() == [f"Cloudflare: not readable: {reason}"]


def test_every_page_is_read_and_the_number_of_pages_has_a_limit() -> None:
    live = Live()
    live.tokens += [_token(f"old-{number}", []) for number in range(60)]
    assert len(live.findings()) == 60
    live = Live()
    live.tokens = [{"name": str(number)} for number in range(2000)]
    assert live.findings() == ["Cloudflare: not readable: more than 20 pages"]


def test_manual_items_must_be_recent() -> None:
    dates = (None, "2026-09-25", "2026-09-26", "2026-12-26")
    items = [
        {"provider": "P", "id": str(n), "checked": day, "maxAgeDays": 90}
        for n, day in enumerate(dates)
    ]
    assert list(baseline.manual_findings(items, TODAY)) == [
        "P: 0 was never checked",
        "P: 1 was last checked on 2026-09-25",
        "P: 3 has a date in the future",
    ]


def test_every_manual_item_has_an_owner_and_a_quarter() -> None:
    assert len({item["id"] for item in LIST["manual"]}) == len(LIST["manual"])
    for item in LIST["manual"]:
        assert item["owner"].startswith("@") and item["maxAgeDays"] <= 90


def test_list_needs_no_credential(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(ROOT)
    monkeypatch.delenv(baseline.TOKEN_ENV, raising=False)
    assert baseline.main(["list"], runner=None) == 0  # type: ignore[arg-type]
    text = capsys.readouterr().out
    assert all(name in text for name in LIST["cloudflare"]["tokens"])
    assert "contabo-sign-in (@Kravalg, last " in text


def test_verify_never_prints_the_token(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(baseline.TOKEN_ENV, SECRET)
    live, listed = Live(), copy.deepcopy(LIST)
    for item in listed["manual"]:
        item["checked"] = datetime.now(UTC).date().isoformat()
    path = tmp_path / "list.json"
    path.write_text(json.dumps(listed), encoding="utf-8")
    argv = ["verify", "--baseline", str(path)]
    assert baseline.main(argv, runner=live.runner, opener=live.opener) == 0
    assert live.requests[0].get_header("Authorization") == f"Bearer {SECRET}"
    live.answer = lambda _url: OSError(SECRET)
    assert baseline.main(argv, runner=live.runner, opener=live.opener) == 1
    printed = capsys.readouterr()
    assert "1 findings" in printed.out
    assert SECRET not in printed.out + printed.err


def test_verify_without_a_token_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(ROOT)
    monkeypatch.delenv(baseline.TOKEN_ENV, raising=False)
    assert baseline.main(["verify"], runner=Live().runner) == 1
    text = capsys.readouterr().out
    assert "FAIL Cloudflare: not readable: CLOUDFLARE_API_TOKEN is not set" in text
