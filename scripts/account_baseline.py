"""Check the provider accounts against the committed list (issues 703 and 706).

``list`` prints the baseline of ``pulumi/clusters/account-baseline.json`` and needs no
credential. ``verify`` reads GitHub through the ``gh`` login of an organization owner
and Cloudflare with the read-only token in ``CLOUDFLARE_API_TOKEN``, and fails on:

* a second factor that is not required, or a member without one;
* a weaker rule for the default branch, or a wrong reviewer of an apply;
* a Cloudflare token that is unknown, missing, or has another scope than the list;
* an answer that cannot be read;
* a manual item that nobody checked in time.

It changes nothing. It prints names, scopes and dates, never a value.

Exit codes: 0 no finding, 1 findings, 2 usage.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import subprocess  # nosec B404 - fixed gh argv in _cluster_secrets_github
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from _cluster_secrets_errors import ClusterSecretsError, Runner
from _cluster_secrets_github import Gh, reviewer_findings
from r2_backup_inventory import Opener, default_opener

BASELINE = Path("pulumi/clusters/account-baseline.json")
API = "https://api.cloudflare.com/client/v4"
TOKEN_ENV = "CLOUDFLARE_API_TOKEN"  # nosec B105 - the name of a variable
PAGE = 50
MAX_PAGES = 20
TIMEOUT = 30

# One policy of a token: its effect, its permission groups and what they reach.
Policy = tuple[str, frozenset[str], frozenset[str]]


class Unreadable(RuntimeError):
    """An answer that cannot be judged; the message is fixed text."""


# ------------------------------------------------------------------------ GitHub


def organization_findings(gh: Gh, organization: str) -> Iterator[str]:
    """Yield what is wrong with the second factor of the organization."""
    answer = gh.meta(f"orgs/{organization}").get("two_factor_requirement_enabled")
    if answer is None:
        yield "GitHub: two-factor requirement not readable; log in as an owner"
    elif answer is not True:
        yield "GitHub: the organization does not require two-factor login"
    for kind in ("members", "outside_collaborators"):
        path = f"orgs/{organization}/{kind}?filter=2fa_disabled&per_page=100"
        for login in gh.lines(path, ".[].login"):
            yield f"GitHub: {login} ({kind}) has no two-factor login"


def _bypass_findings(ruleset: Mapping[str, Any], allowed: Iterable[int]) -> list[str]:
    """Return who may ignore the rules without being on the list."""
    actors = ruleset.get("bypass_actors")
    if not isinstance(actors, list):
        return ["GitHub: bypass list of the ruleset not readable; log in as an owner"]
    known = {("User", actor) for actor in allowed}
    return [
        f"GitHub: {actor.get('actor_type')} {actor.get('actor_id')} may skip the rules"
        for actor in actors
        if (actor.get("actor_type"), actor.get("actor_id")) not in known
    ]


def ruleset_findings(gh: Gh, repository: str, wanted: Mapping[str, Any]) -> list[str]:
    """Return what is weaker in the ruleset of the default branch than the list."""
    name = wanted["name"]
    query = f'.[] | select(.name == "{name}" and .target == "branch") | .id'
    ids = gh.lines(f"repos/{repository}/rulesets?per_page=100", query)
    if len(ids) != 1:
        return [f"GitHub: {len(ids)} branch rulesets are named {name}, not one"]
    ruleset = gh.meta(f"repos/{repository}/rulesets/{ids[0]}")
    findings = _bypass_findings(ruleset, wanted["bypassUsers"])
    if ruleset.get("enforcement") != "active":
        findings.append(f"GitHub: the ruleset {name} is not active")
    refs = ruleset["conditions"]["ref_name"]
    if wanted["ref"] not in refs["include"] or refs["exclude"]:
        findings.append(f"GitHub: the ruleset {name} does not cover the default branch")
    rules = {rule["type"]: rule.get("parameters") or {} for rule in ruleset["rules"]}
    for rule in sorted(set(wanted["rules"]) - set(rules)):
        findings.append(f"GitHub: the ruleset {name} has no rule {rule}")
    review = rules.get("pull_request", {})
    if review.get("required_approving_review_count", 0) < wanted["minApprovals"]:
        findings.append(f"GitHub: fewer than {wanted['minApprovals']} approvals")
    if review.get("require_code_owner_review") is not True:
        findings.append("GitHub: no review by a code owner is required")
    return findings


def github_findings(gh: Gh, wanted: Mapping[str, Any]) -> Iterator[str]:
    """Yield every finding of the GitHub part."""
    yield from organization_findings(gh, wanted["organization"])
    repository = wanted["repository"]
    yield from ruleset_findings(gh, repository, wanted["ruleset"])
    for environment in wanted["environments"]:
        meta = gh.meta(f"repos/{repository}/environments/{environment}")
        for finding in reviewer_findings(meta, environment):
            yield f"GitHub: {finding}"


# -------------------------------------------------------------------- Cloudflare


def _page(opener: Opener, token: str, path: str) -> list[dict[str, Any]]:
    """Return one page of a Cloudflare list; ``Unreadable`` for anything else."""
    request = urllib.request.Request(  # nosec B310 - fixed https host
        f"{API}/{path}", headers={"Authorization": f"Bearer {token}"}
    )
    try:
        with opener(request, timeout=TIMEOUT) as response:
            document = json.loads(response.read())
    except urllib.error.HTTPError as error:
        error.close()
        raise Unreadable(f"HTTP {error.code}") from None
    except (OSError, ValueError, http.client.HTTPException):
        raise Unreadable("no usable answer") from None
    if not isinstance(document, dict) or document.get("success") is not True:
        raise Unreadable("no success in the answer")
    result = document.get("result")
    if not isinstance(result, list):
        raise Unreadable("no list in the answer")
    return result


def listing(opener: Opener, token: str, path: str) -> list[dict[str, Any]]:
    """Return every entry of a Cloudflare list."""
    entries: list[dict[str, Any]] = []
    for number in range(1, MAX_PAGES + 1):
        page = _page(opener, token, f"{path}?per_page={PAGE}&page={number}")
        # A server that ignores the page number would repeat the first page for ever.
        if number > 1 and page and page[0] in entries:
            raise Unreadable("the pages repeat")
        entries += page
        if len(page) < PAGE:
            return entries
    raise Unreadable(f"more than {MAX_PAGES} pages")


def resource_key(cloudflare: Mapping[str, Any], target: str) -> str:
    """Return the resource key that Cloudflare uses for a target of the list."""
    account = cloudflare["accountId"]
    kind, _, rest = target.partition(":")
    if kind == "bucket":
        jurisdiction, _, bucket = rest.partition(":")
        return f"com.cloudflare.edge.r2.bucket.{account}_{jurisdiction}_{bucket}"
    if kind == "zone":
        return f"com.cloudflare.api.account.zone.{cloudflare['zones'][rest]}"
    return f"com.cloudflare.api.account.{account}"


def wanted_policies(
    cloudflare: Mapping[str, Any], grants: Iterable[Mapping[str, Any]]
) -> set[Policy]:
    """Return the policies that the list gives a token."""
    return {
        (
            "allow",
            frozenset(grant["groups"]),
            frozenset({resource_key(cloudflare, grant["on"])}),
        )
        for grant in grants
    }


def live_policies(token: Mapping[str, Any]) -> set[Policy]:
    """Return the policies that a token has."""
    return {
        (
            policy["effect"],
            frozenset(group["name"] for group in policy["permission_groups"]),
            frozenset(policy["resources"]),
        )
        for policy in token["policies"]
    }


def _scope(policies: set[Policy]) -> str:
    """Return policies as text. It holds names of groups and ids, no secret."""
    parts = [
        f"{', '.join(sorted(g))} on {', '.join(sorted(r))}" for _, g, r in policies
    ]
    return "; ".join(sorted(parts)) or "nothing"


def token_findings(
    tokens: Sequence[Mapping[str, Any]], cloudflare: Mapping[str, Any]
) -> Iterator[str]:
    """Yield each token that is unknown, missing, doubled or has another scope."""
    known = cloudflare["tokens"]
    listed = {**known, **cloudflare["temporaryTokens"]}
    seen: set[str] = set()
    for token in tokens:
        name = str(token["name"])
        if name in seen:
            yield f"Cloudflare: two tokens are named {name!r}"
        seen.add(name)
        if name not in listed:
            yield f"Cloudflare: token {name!r} is not on the list; revoke it"
            continue
        if token.get("status") != "active" and name in known:
            yield f"Cloudflare: token {name} is not active"
        extra = live_policies(token) - wanted_policies(cloudflare, listed[name])
        lost = wanted_policies(cloudflare, listed[name]) - live_policies(token)
        if extra:
            yield f"Cloudflare: token {name} has more than the list: {_scope(extra)}"
        elif lost:
            yield f"Cloudflare: token {name} lacks: {_scope(lost)}"
    for name in sorted(set(known) - seen):
        yield f"Cloudflare: token {name} is missing"


def member_findings(members: Sequence[Mapping[str, Any]]) -> Iterator[str]:
    """Yield each accepted member of whom a second factor is not proven."""
    if not members:
        yield "Cloudflare: the list of members is empty"
    for number, member in enumerate(members, 1):
        user = member.get("user") or {}
        if user.get("two_factor_authentication_enabled") is not True:
            # An address is personal data, so only the place in the list is shown.
            yield f"Cloudflare: member {number} of the list has no two-factor login"


def cloudflare_findings(
    opener: Opener, token: str, cloudflare: Mapping[str, Any]
) -> Iterator[str]:
    """Yield every finding of the Cloudflare part."""
    account = f"accounts/{cloudflare['accountId']}"
    yield from token_findings(listing(opener, token, f"{account}/tokens"), cloudflare)
    yield from member_findings(listing(opener, token, f"{account}/members"))


# ------------------------------------------------------------------ manual items


def manual_findings(items: Iterable[Mapping[str, Any]], today: date) -> Iterator[str]:
    """Yield each manual item without a check that is recent enough."""
    for item in items:
        if not item["checked"]:
            yield f"{item['provider']}: {item['id']} was never checked"
            continue
        checked = date.fromisoformat(item["checked"])
        if checked > today:
            yield f"{item['provider']}: {item['id']} has a date in the future"
        elif today - checked > timedelta(days=item["maxAgeDays"]):
            yield f"{item['provider']}: {item['id']} was last checked on {checked}"


# --------------------------------------------------------------------------- CLI


def checklist(baseline: Mapping[str, Any]) -> Iterator[str]:
    """Yield the baseline as text."""
    github, cloudflare = baseline["github"], baseline["cloudflare"]
    yield "Checked by the script:"
    yield f"- GitHub: {github['organization']} requires two-factor login of everybody"
    yield f"- GitHub: ruleset {github['ruleset']['name']} protects the default branch"
    yield f"- GitHub: reviewers of {', '.join(github['environments'])}"
    yield "- Cloudflare: every member has two-factor login"
    yield "- Cloudflare: exactly these account tokens"
    for name, grants in cloudflare["tokens"].items():
        scope = "; ".join(f"{', '.join(g['groups'])} on {g['on']}" for g in grants)
        yield f"  - {name}: {scope}"
    yield "Checked by a person:"
    for item in baseline["manual"]:
        checked = item["checked"] or "never"
        yield f"- {item['id']} ({item['owner']}, last {checked}): {item['what']}"
    yield "Not used:"
    yield from (f"- {name}: {why}" for name, why in baseline["notUsed"].items())


def _part(name: str, check: Callable[[], Iterator[str]]) -> list[str]:
    """Run one part; an answer that cannot be judged is a finding, not a crash."""
    findings: list[str] = []
    try:
        for finding in check():
            findings.append(finding)
    except (Unreadable, ClusterSecretsError) as error:
        findings.append(f"{name}: not readable: {error}")
    except (LookupError, TypeError, AttributeError, ValueError) as error:
        findings.append(f"{name}: not readable: {type(error).__name__}")
    return findings


def verify(
    baseline: Mapping[str, Any], gh: Gh, opener: Opener, token: str, today: date
) -> list[str]:
    """Return every finding of all three parts."""
    findings = _part("GitHub", lambda: github_findings(gh, baseline["github"]))
    if token:
        cloudflare = baseline["cloudflare"]
        findings += _part(
            "Cloudflare", lambda: cloudflare_findings(opener, token, cloudflare)
        )
    else:
        findings.append(f"Cloudflare: not readable: {TOKEN_ENV} is not set")
    return findings + _part("List", lambda: manual_findings(baseline["manual"], today))


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: Runner = subprocess.run,
    opener: Opener | None = None,
) -> int:
    """Command line entry point; the tests replace the two collaborators."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("command", choices=("list", "verify"))
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    args = parser.parse_args(argv)
    baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
    if args.command == "list":
        print("\n".join(checklist(baseline)))
        return 0
    findings = verify(
        baseline,
        Gh(runner, baseline["github"]["repository"]),
        opener or default_opener(),
        os.environ.get(TOKEN_ENV, ""),
        datetime.now(UTC).date(),
    )
    for finding in findings:
        print(f"FAIL {finding}")
    print(f"{len(findings)} findings")
    return 1 if findings else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
