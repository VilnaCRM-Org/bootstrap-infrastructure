"""The releases that a branch of a service has named (S8.5 and S8.7).

Standard library only: the job that holds the App token installs nothing.
"""

from __future__ import annotations

from dataclasses import dataclass

from _release_http import GitHub
from release_record import ORG, RELEASE_PATH, RecordError, ReleaseRecord, parse

# The latest promotion is newer than all before it, so a few commits are enough.
DEPTH = 30


@dataclass(frozen=True)
class Releases:
    """Reads ``release.yaml`` of one service, always at a commit."""

    github: GitHub
    service: str

    @property
    def repo(self) -> str:
        """Return the repository of the service."""
        return f"{ORG}/{self.service}"

    def record(self, commit: str) -> ReleaseRecord | None:
        """Return the release that ``release.yaml`` names at ``commit``."""
        found = self.github.file(self.repo, RELEASE_PATH, commit)
        return parse(found[0], self.service) if found else None

    def history(self, head: str, *, strict: bool) -> list[tuple[str, ReleaseRecord]]:
        """Return the commits up to ``head`` that name a release, newest first.

        An unreadable record is an error when ``strict``, and is skipped otherwise.
        """
        listed = self.github.call(
            "GET",
            f"repos/{self.repo}/commits"
            f"?sha={head}&path={RELEASE_PATH}&per_page={DEPTH}",
        )
        found = []
        for item in listed:
            try:
                record = self.record(item["sha"])
            except RecordError:
                if strict:
                    raise
                continue
            if record is not None:
                found.append((item["sha"], record))
        return found
