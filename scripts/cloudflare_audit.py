"""Report risky changes in the Cloudflare account (issue 704, S36.22).

``fetch`` reads the audit log and writes a short list: for each event its id, its kind,
what was done and the time. ``report`` turns the events that no issue names yet
into the text of one issue.

The issue is public. So an event is reduced in memory, before anything is written, and
every word of the result comes from the lists in this file. Names, e-mail and IP
addresses, hosts, the path of a request and the answers of Cloudflare are dropped;
whoever may read the account finds the event by its id.

Reads that worked are ignored. An event that no rule knows is reported, because a new
product of Cloudflare must not go unseen.

A flood of calls can make the log longer than one run may read. Then the changes that
were read are reported all the same, and the text says that the log was cut.

Exit codes: 0 done, 1 the log could not be read, 2 usage.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

STEPS = (
    "https://github.com/VilnaCRM-Org/bootstrap-infrastructure/blob/main/docs/"
    "cloudflare-audit.md#an-event-that-nobody-knows"
)
API = "https://api.cloudflare.com/client/v4/accounts/{account}/logs/audit"
TOKEN = "CLOUDFLARE_API_TOKEN"  # noqa: S105  # nosec B105 - the name of a variable
ACCOUNT = re.compile(r"[0-9a-f]{32}")
EVENT_ID = re.compile(r"[A-Za-z0-9-]{8,64}")
PAGE_SIZE = 100
MAX_PAGES = 300
# The job may take 10 minutes. What was read must be written before that.
MAX_SECONDS = 360
MAX_ROWS = 200

# The first rule that fits names the kind. It is looked for in the product and the type
# of the resource and in the path of the request.
KINDS = (
    ("token or key", re.compile(r"token|api[ _-]?key|origin[ _-]?ca", re.I)),
    (
        "member or role",
        re.compile(r"member|role|permission[ _-]?group|(?<![a-z])sso(?![a-z])", re.I),
    ),
    ("DNS record", re.compile(r"(?<![a-z])dns", re.I)),
    ("R2 bucket or its policy", re.compile(r"(?<![a-z0-9])r2(?![a-z0-9])", re.I)),
)
OTHER = "other"
REFUSED = "refused call"
ACTIONS = ("create", "update", "delete", "view")
UNKNOWN = "unknown"
CUT = {
    "id": UNKNOWN,
    "kind": "the log was not read to its end",
    "action": UNKNOWN,
    "time": UNKNOWN,
}

Event = Mapping[str, Any]
Fetch = Callable[[str], Any]


class AuditError(Exception):
    """The log could not be read."""


def part(event: Event, group: str, name: str) -> str:
    """Return one value of an event as text; anything unexpected is empty."""
    values = event.get(group)
    value = values.get(name) if isinstance(values, Mapping) else None
    return str(value) if isinstance(value, str | int) else ""


def minute(text: str) -> str:
    """Return a time in UTC, without seconds."""
    try:
        return f"{datetime.fromisoformat(text).astimezone(UTC):%Y-%m-%d %H:%M} UTC"
    except ValueError:
        return UNKNOWN


def is_refused(event: Event) -> bool:
    """Say whether Cloudflare refused the call."""
    failed = part(event, "action", "result").lower() == "failure"
    return failed or part(event, "raw", "status_code") in {"401", "403"}


def kind_of(event: Event) -> str:
    """Return the name of the first rule that fits."""
    path = part(event, "raw", "uri").partition("?")[0]
    where = [part(event, "resource", name) for name in ("product", "type")]
    text = "\n".join([*where, path])
    return next((name for name, rule in KINDS if rule.search(text)), OTHER)


def reduce_event(event: Event) -> dict[str, str] | None:
    """Return what may be public of an event, and None for a read that worked."""
    action = part(event, "action", "type").lower()
    refused = is_refused(event)
    if action == "view" and not refused:
        return None
    kind = kind_of(event)
    number = str(event.get("id") or "")
    return {
        "id": number if EVENT_ID.fullmatch(number) else UNKNOWN,
        "kind": f"{REFUSED}: {kind}" if refused else kind,
        "action": action if action in ACTIONS else UNKNOWN,
        "time": minute(part(event, "action", "time")),
    }


def reduce_events(events: Iterable[Any]) -> list[dict[str, str]]:
    """Reduce all events; one that is no object is an unknown event."""
    reduced = (
        reduce_event(event if isinstance(event, dict) else {}) for event in events
    )
    return [event for event in reduced if event]


def call(token: str) -> Fetch:
    """Return a function that reads one address of the API."""

    def fetch(url: str) -> Any:
        request = urllib.request.Request(  # noqa: S310  # nosec B310 - always https
            url, headers={"Authorization": f"Bearer {token}"}
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as answer:  # noqa: S310  # nosec B310
                return json.load(answer)
        except urllib.error.HTTPError as error:
            raise AuditError(f"Cloudflare answered with status {error.code}") from None
        except (OSError, ValueError) as error:
            raise AuditError(f"no answer: {type(error).__name__}") from None

    return fetch


def read_log(
    fetch: Fetch, account: str, since: datetime, before: datetime
) -> tuple[int, list[dict[str, str]]]:
    """Return how many events the log has and the reduced ones.

    Only a log whose first page cannot be read is an error. What was read before a later
    failure is kept, and :data:`CUT` says that something is missing.
    """
    query = {
        "since": f"{since:%Y-%m-%dT%H:%M:%SZ}",
        "before": f"{before:%Y-%m-%dT%H:%M:%SZ}",
        "direction": "asc",
        "limit": str(PAGE_SIZE),
    }
    count, events = 0, []
    end = time.monotonic() + MAX_SECONDS
    for number in range(MAX_PAGES):
        if time.monotonic() > end:
            break
        address = f"{API.format(account=account)}?{urllib.parse.urlencode(query)}"
        try:
            found, cursor = read_page(fetch(address))
        except AuditError as error:
            if number == 0:
                raise
            print(f"page {number + 1} could not be read: {error}", file=sys.stderr)
            break
        count += len(found)
        events += reduce_events(found)
        if not found or not cursor:
            return count, events
        query["cursor"] = cursor
    return count, [*events, dict(CUT)]


def read_page(page: Any) -> tuple[list[Any], str]:
    """Return the events of one answer and where the next page starts."""
    found = page.get("result") if isinstance(page, dict) else None
    if not isinstance(found, list) or page.get("success") is False:
        raise AuditError("the answer has no list of events")
    return found, part(page, "result_info", "cursor")


def report(events: Sequence[Mapping[str, str]], seen: str, run_url: str) -> str:
    """Return the text of the issue, empty when an issue names every event already.

    ``seen`` is the text of the earlier issues. An event without an id is always new.
    """
    known = set(re.findall(r"`([A-Za-z0-9-]{8,64})`", seen))
    new = [event for event in events if event["id"] not in known]
    if not new:
        return ""
    cut = CUT in new
    lines = [
        "**The log was not read to its end**, so more events can be missing here.\n"
        if cut
        else "",
        f"The audit log of the Cloudflare account has {len(new) - cut} new changes or",
        "refused calls.",
        "",
        "Did you or a pipeline of ours do each of them? If not, follow",
        f"[the steps]({STEPS}).",
        "Who did it is in the dashboard, under the id. It is left out here, because",
        "everybody can read this issue.",
        "",
        "| Time | Kind | Action | Id |",
        "| --- | --- | --- | --- |",
    ]
    # Refused calls last: whoever makes many of them must not push a change out.
    rows = sorted(
        (event for event in new if event != CUT),
        key=lambda event: (event["kind"].startswith(REFUSED), event["time"]),
    )
    lines += [
        f"| {event['time']} | {event['kind']} | {event['action']} | `{event['id']}` |"
        for event in rows[:MAX_ROWS]
    ]
    if len(rows) > MAX_ROWS:
        lines += ["", f"{len(rows) - MAX_ROWS} more events are only in the audit log."]
    return "\n".join([*lines, "", f"Run: {run_url}", ""]).lstrip()


def main(argv: Sequence[str] | None = None, now: datetime | None = None) -> int:
    """Run the command line."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    item = commands.add_parser("fetch", help="read the log and write the short list")
    item.add_argument("--account-id", required=True)
    item.add_argument("--hours", type=int, default=26)
    item.add_argument("--output", type=Path, required=True)
    item = commands.add_parser("report", help="write the text of the issue")
    item.add_argument("--events", type=Path, required=True)
    item.add_argument("--seen", type=Path, required=True)
    item.add_argument("--run-url", required=True)
    item.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "report":
        events = json.loads(args.events.read_text())
        text = report(events, args.seen.read_text(), args.run_url)
        args.output.write_text(text)
        print("new events" if text else "nothing new")
        return 0
    token = os.environ.get(TOKEN, "")
    if not token or not ACCOUNT.fullmatch(args.account_id):
        parser.error(f"{TOKEN} or the account id is missing or malformed")
    now = now or datetime.now(UTC)
    try:
        count, events = read_log(
            call(token), args.account_id, now - timedelta(hours=args.hours), now
        )
    except AuditError as error:
        print(f"the audit log could not be read: {error}", file=sys.stderr)
        return 1
    args.output.write_text(json.dumps(events, indent=2))
    print(f"{count} events read, {len(events)} kept")
    return 0


if __name__ == "__main__":
    sys.exit(main())
