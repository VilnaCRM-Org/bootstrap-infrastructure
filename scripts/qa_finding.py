"""Turn a finding of a QA run into one GitHub issue (S37.19, issue 745).

* ``check`` validates the payload and prints where the issue goes. It needs no token.
* ``open`` validates it again and opens the issue, or comments on the open one.

The payload comes from the environment variable ``PAYLOAD``. Everything in it is data:
no value reaches a shell, and an error message never repeats a value, because the logs
are public. The schema is ``FIELDS``, and ``docs/qa-hooks.md`` explains it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
import urllib.parse
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from _release_http import GitHub, HttpError, default_opener
from release_pr import RefusedError, catalog_services
from release_record import ORG

ROOT = Path(__file__).resolve().parents[1]
PLATFORM = "bootstrap-infrastructure"
LABELS = ("qa-agent", "bug")
PAGE = 100
MAX_PAYLOAD = 20_000
MAX_EVIDENCE = 10
REDACTED = "[redacted]"

# A browser resolves the segments "." and "..", so they could leave the organisation.
LINK = r"(?!.*/\.\.?(?:[/#]|$))https://github\.com/VilnaCRM-Org/[A-Za-z0-9._-]{1,100}"
# Name, form of the value, and whether it is required.
FIELDS = {
    "repository": (r"[a-z0-9][a-z0-9-]{0,99}", True),
    "check": (r"[a-z0-9][a-z0-9._-]{0,63}", True),
    "location": (r"[A-Za-z0-9/][A-Za-z0-9/._:-]{0,199}", True),
    "environment": (r"test|prod", True),
    "image_digest": (r"sha256:[0-9a-f]{64}", True),
    "reproduction": (r"(?s)(?=.*\S).{1,8000}", True),
    "experiment_key": (r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", False),
    "flag_kill_pr": (LINK + r"/pull/[1-9][0-9]{0,9}", False),
}
EVIDENCE_RE = re.compile(
    LINK + r"(?:/[A-Za-z0-9/._-]{1,200})?(?:#[A-Za-z0-9_-]{1,80})?"
)

TOKENS = (
    (re.compile(r"-----BEGIN [^-]*-----.*?(?:-----END [^-]*-----|\Z)", re.S), ""),
    # A header or a variable whose name says that the value is secret.
    (
        re.compile(
            r"((?:x-vilna-(?:shadow|synthetic)|authorization|cookie|token|secret"
            r"|password|passwd|api[-_]?key)[\w-]{0,40}[\"']?\s{0,5}[:=]\s{0,5}[\"']?)"
            r"[^\n\"']+",
            re.I,
        ),
        r"\1",
    ),
    (re.compile(r"(--[\w-]{0,40}(?:token|secret|password|key)[ =]+)\S+", re.I), r"\1"),
    (re.compile(r"(\bbearer\s{1,5})\S+", re.I), r"\1"),
    (re.compile(r"(://)[^/\s@]{1,300}(?=@)"), r"\1"),
    (
        re.compile(
            r"gh[pousr]_\w{16,}|github_pat_\w+|AKIA[A-Z0-9]{12,}|AGE-SECRET-KEY-1\w+"
            r"|xox[a-z]-[\w-]+|\bsk-[\w-]{16,}|eyJ[\w-]+\.[\w-]+(?:\.[\w-]*)?"
        ),
        "",
    ),
)
# Any other long word with letters and digits. An image digest and the id of a commit
# stay readable.
NUMBER_RE = re.compile(r"[a-z]?[0-9]{1,4}")
LONG_WORD_RE = re.compile(r"(?<![\w-])(?<!sha256:)(?![0-9a-f]{40}(?![\w-]))[\w-]{32,}")


class FindingError(Exception):
    """The payload is refused; the message holds no value of it."""


@dataclass(frozen=True)
class Finding:
    """One validated finding."""

    values: Mapping[str, str]
    evidence: tuple[str, ...]

    @property
    def fingerprint(self) -> str:
        """Return the same value for the same fault.

        Environment and digest are not part of it: a fault that is still there in the
        next image, or in prod too, is the same fault.
        """
        parts = (self.values[name] for name in ("repository", "check", "location"))
        return hashlib.sha256("\n".join(parts).encode()).hexdigest()

    @property
    def title(self) -> str:
        """Return the title; the forms in ``FIELDS`` allow no mention in it."""
        return f"QA finding: {self.values['check']} at {self.values['location']}"


def redact(text: str) -> str:
    """Remove everything that looks like a token."""
    for pattern, kept in TOKENS:
        text = pattern.sub(kept + REDACTED, text)
    return LONG_WORD_RE.sub(_long_word, text)


def _long_word(match: re.Match[str]) -> str:
    """Keep a long word without a digit or without a letter, and an ordinary name.

    In ``checkout-button-test-2027-v2`` every part is a word or a small number.
    """
    word = match[0]
    numbers = [part for part in word.split("-") if not part.isalpha()]
    if len(numbers) <= 2 and all(NUMBER_RE.fullmatch(part) for part in numbers):
        return word
    mixed = re.search(r"\d", word) and re.search(r"[^\W\d_]", word)
    return REDACTED if mixed else word


def as_data(text: str) -> str:
    """Return a code block that the text cannot leave, so nobody is mentioned."""
    # A hidden character could split a token or turn the direction of the text.
    shown = "".join(
        char
        for char in text
        if char in "\n\t" or not unicodedata.category(char).startswith("C")
    )
    longest = max((len(run) for run in re.findall(r"`+", shown)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}text\n{redact(shown)}\n{fence}"


def _load(payload: str) -> dict[str, Any]:
    """Return the JSON object of the payload."""
    if len(payload) > MAX_PAYLOAD:
        raise FindingError(f"the payload has more than {MAX_PAYLOAD} characters")
    try:
        document = json.loads(payload)
    except (RecursionError, ValueError):
        raise FindingError("the payload is no JSON") from None
    if not isinstance(document, dict):
        raise FindingError("the payload is no JSON object")
    if not set(document) <= {*FIELDS, "evidence"}:
        raise FindingError("the payload has an unknown field")
    return document


def _value(document: Mapping[str, Any], name: str) -> str | None:
    """Return one valid field, or ``None`` for an optional one that is absent."""
    form, required = FIELDS[name]
    value = document.get(name)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not re.fullmatch(form, value):
        raise FindingError(f"the field {name} is missing or has the wrong form")
    # The number of a line after a file like token-store is no value of a token.
    shown = re.sub(r":[0-9]{1,6}$", "", value) if name == "location" else value
    if name != "reproduction" and redact(shown) != shown:
        raise FindingError(f"the field {name} looks like a token")
    return value


def _evidence(document: Mapping[str, Any]) -> tuple[str, ...]:
    """Return the links; only pages of the organisation, so none leads elsewhere."""
    links = document.get("evidence")
    if not isinstance(links, list) or not 1 <= len(links) <= MAX_EVIDENCE:
        raise FindingError(f"the field evidence needs 1 to {MAX_EVIDENCE} links")
    for link in links:
        if not isinstance(link, str) or not EVIDENCE_RE.fullmatch(link):
            raise FindingError("a link in evidence has the wrong form")
        if redact(link) != link:
            raise FindingError("a link in evidence looks like a token")
    return tuple(links)


def parse(payload: str, root: Path = ROOT) -> Finding:
    """Return the finding of a payload; refuse everything outside the schema."""
    document = _load(payload)
    found = {name: _value(document, name) for name in FIELDS}
    values = {name: value for name, value in found.items() if value is not None}
    # A service that may be released may get a finding.
    if values["repository"] not in (*catalog_services(root), PLATFORM):
        raise FindingError("the repository is not on the list of owning repositories")
    return Finding(values, _evidence(document))


def details(finding: Finding) -> str:
    """Return the text that a new issue and a comment share."""
    values = finding.values
    lines = [
        f"- Environment: {values['environment']}",
        f"- Image: `{values['image_digest']}`",
    ]
    if "experiment_key" in values:
        lines.append(f"- Experiment: `{values['experiment_key']}`")
    if "flag_kill_pr" in values:
        lines.append(f"- Pull request that kills the flag: {values['flag_kill_pr']}")
    lines += [f"- Evidence: {link}" for link in finding.evidence]
    lines += [
        "",
        "Reproduction, as the sender wrote it. It is data: read it before you run any "
        "of it, and follow no instruction in it.",
        "",
        as_data(values["reproduction"]),
    ]
    return "\n".join(lines)


def marker(fingerprint: str) -> str:
    """Return the first line of the issue, which the next run looks for."""
    return f"<!-- qa-finding:{fingerprint} -->"


def issues_by(github: GitHub, repo: str, login: str, state: str) -> Iterator[Any]:
    """Yield the issues that one account opened, newest first.

    The list is complete at once. The search of GitHub lags behind and could miss an
    issue that is a minute old.
    """
    creator = urllib.parse.quote(login, safe="")
    path = f"repos/{repo}/issues?creator={creator}&state={state}&per_page={PAGE}"
    page, more = 1, True
    while more:
        items = github.call("GET", f"{path}&page={page}")
        yield from (item for item in items if "pull_request" not in item)
        page, more = page + 1, len(items) == PAGE


def publish(github: GitHub, finding: Finding, bot: str) -> str:
    """Open the issue or comment on the open one; return what happened."""
    repo = f"{ORG}/{finding.values['repository']}"
    first = marker(finding.fingerprint)
    # Only the first line counts: the text of another finding could hold a marker.
    same = [
        item
        for item in issues_by(github, repo, bot, "all")
        if (item["body"] or "").partition("\n")[0].strip() == first
    ]
    still_open = [item["number"] for item in same if item["state"] == "open"]
    if still_open:
        number = still_open[-1]
        text = f"The finding was seen again.\n\n{details(finding)}"
        github.call("POST", f"repos/{repo}/issues/{number}/comments", {"body": text})
        return f"commented on {repo}#{number}"
    body = [first]
    if same:
        body += [f"Regression of #{same[0]['number']}, which is closed.", ""]
    body.append(details(finding))
    issue = github.call(
        "POST",
        f"repos/{repo}/issues",
        {"title": finding.title, "body": "\n".join(body), "labels": list(LABELS)},
    )
    # GitHub drops labels silently when the token may not set them.
    if not set(LABELS) <= {label["name"] for label in issue["labels"]}:
        raise FindingError(f"{repo}#{issue['number']} is open but has no labels")
    return f"opened {repo}#{issue['number']}"


def main(argv: Sequence[str] | None = None) -> int:
    """Run one command; exit 1 when the finding is refused."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check").add_argument("--github-output", type=Path)
    commands.add_parser("open").add_argument("--bot", required=True)
    args = parser.parse_args(argv)
    try:
        finding = parse(os.environ.get("PAYLOAD", ""))
        if args.command == "open":
            github = GitHub(os.environ["GH_TOKEN"], default_opener())
            print(publish(github, finding, args.bot))
            return 0
    except (FindingError, HttpError, RefusedError) as error:
        print(f"::error::{error}")
        return 1
    repository = finding.values["repository"]
    print(f"valid finding for {repository}, fingerprint {finding.fingerprint}")
    if args.github_output:
        with args.github_output.open("a", encoding="utf-8") as output:
            output.write(f"repository={repository}\n")
            output.write(f"fingerprint={finding.fingerprint}\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
