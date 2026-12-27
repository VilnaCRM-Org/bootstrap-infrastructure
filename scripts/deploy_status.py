"""Commit statuses that show how far a release is (E36: S36.1 to S36.4).

* ``deploy/ci``: the quality target and the publish of the commit;
* ``deploy/verify``: the suites against the test site;
* ``deploy/test-e2e``: the cross-service suite;
* ``deploy/prod``: the verdict about the release in prod.

They only show. ``promote.py`` reads the runs themselves, so a status that somebody else
writes opens no gate. Reads use the token of the run; the App token only writes.
Standard library only: the job that holds the App token installs nothing.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

from _release_history import Releases
from _release_http import GitHub, HttpError, Opener, default_opener
from _site_probe import SITES
from _verification import (
    FAILURE,
    PENDING,
    SUCCESS,
    Verdict,
    cross_service,
    deployed,
    published,
    seconds,
)
from prod_branch import HEALTHY, ProdBranch
from release_pr import RefusedError, main_commit
from release_record import RELEASE_PATH, RecordError

# GitHub refuses a longer description.
MAX_TEXT = 140
# Older releases keep the status that they have.
MAX_WITHDRAWN = 3


@dataclass(frozen=True)
class Reader:
    """Judges the releases of one service."""

    github: GitHub
    service: str
    now: int

    @property
    def releases(self) -> Releases:
        """Return the reader of the releases of the service."""
        return Releases(self.github, self.service)

    def statuses(self) -> Iterator[tuple[str, str, Verdict]]:
        """Yield commit, context and verdict of everything that is known."""
        repo = self.releases.repo
        main = main_commit(self.github, repo)
        yield from self._ci(main)
        release = self.releases.record(main)
        if release is not None:
            sha = release.source_sha
            if sha != main:
                yield from self._ci(sha)
            # One call and not the whole history: promote.py shares the limit.
            query = f"?sha={main}&path={RELEASE_PATH}&per_page=1"
            newest = self.github.call("GET", f"repos/{repo}/commits{query}")[0]
            merged = newest["sha"]
            suites = deployed(self.github, repo, merged, self.now)
            since = seconds(newest["commit"]["committer"]["date"])
            suite = cross_service(self.github, since, self.now)
            found = {"deploy/verify": suites, "deploy/test-e2e": suite}
            # Without a run there is nothing to show; the service may not use the suite.
            yield from ((sha, name, item) for name, item in found.items() if item.url)
        yield from self._prod()

    def _ci(self, sha: str) -> Iterator[tuple[str, str, Verdict]]:
        """Judge the publish of a commit; a commit that publishes nothing has none."""
        verdict = published(self.github, self.releases.repo, sha, self.now)
        if verdict is not None:
            yield sha, "deploy/ci", verdict

    def _prod(self) -> Iterator[tuple[str, str, Verdict]]:
        branch = ProdBranch(self.github, self.service)
        head = branch.head()
        record = self.releases.record(head) if head else None
        if head is None or record is None:
            return
        state = branch.state(head)
        verdict = Verdict(PENDING, "prod is being watched")
        if state:
            good = SUCCESS if state == HEALTHY else FAILURE
            verdict = Verdict(good, f"the release is {state} in prod")
        yield record.source_sha, "deploy/prod", verdict
        for old in branch.withdrawn(head)[-MAX_WITHDRAWN:]:
            if old != record:
                text = "the release failed in prod or was rolled back"
                yield old.source_sha, "deploy/prod", Verdict(FAILURE, text)


def _shown(reader: GitHub, repo: str, sha: str) -> dict[str, tuple[str, str, str]]:
    """Return the newest status of every context; GitHub keeps only 1000 of each."""
    found = reader.call("GET", f"repos/{repo}/commits/{sha}/status?per_page=100")
    return {
        item["context"]: (
            item["state"],
            item["description"] or "",
            item["target_url"] or "",
        )
        for item in found["statuses"]
    }


def write(reader: Reader, writer: GitHub) -> list[str]:
    """Write every status that has changed; return one line for each."""
    repo = reader.releases.repo
    lines = []
    for sha, context, verdict in reader.statuses():
        want = (verdict.state, verdict.text[:MAX_TEXT], verdict.url)
        if _shown(reader.github, repo, sha).get(context) == want:
            continue
        payload = {"context": context, "state": want[0], "description": want[1]}
        if verdict.url:
            payload["target_url"] = verdict.url
        writer.call("POST", f"repos/{repo}/statuses/{sha}", payload)
        lines.append(f"{context} of {sha}: {verdict.state} ({verdict.text})")
    return lines


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] = os.environ,
    opener: Opener | None = None,
) -> int:
    """Write the statuses of one service; a refusal prints one line and returns 1."""
    parser = argparse.ArgumentParser(description="Show a release as commit statuses.")
    parser.add_argument("--service", choices=sorted(SITES), required=True)
    args = parser.parse_args(argv)
    connect = opener or default_opener()
    tokens = [env.get(name, "") for name in ("GH_TOKEN", "STATUS_TOKEN")]
    try:
        if not all(tokens):
            raise RefusedError("GH_TOKEN and STATUS_TOKEN must be set")
        reader, writer = (GitHub(token, connect) for token in tokens)
        lines = write(Reader(reader, args.service, int(time.time())), writer)
        print("\n".join(lines) or "every status is up to date")
    except (RefusedError, RecordError, HttpError) as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
