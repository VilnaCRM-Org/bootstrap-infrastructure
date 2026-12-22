"""The release record ``deploy/chart/release.yaml`` of a service repository (S6.3).

The file has exactly two canonical forms: the placeholder of a service that was
never released, and the full record. ``parse`` accepts only the exact bytes that
``render`` writes, so an edited file, a second YAML document or an extra key is an
error and never a release. The ApplicationSet of S8.1 reads the same keys.
Standard library only: the job that holds the App token installs nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

ORG = "VilnaCRM-Org"
RELEASE_PATH = "deploy/chart/release.yaml"
SCHEMA_VERSION = 1

SHA_RE = re.compile(r"[0-9a-f]{40}")
DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
SERVICE_RE = re.compile(r"[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?")
# The tag grammar excludes the build metadata of semver (``+``).
# ``\d`` would also accept the digits of other scripts.
VERSION_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z][0-9A-Za-z.-]{0,63})?")

HEADER = "# Written only by release-pr.yml of bootstrap-infrastructure. Do not edit.\n"
PLACEHOLDER = HEADER + "schemaVersion: {schema}\nservice: {service}\n"
FULL = (
    PLACEHOLDER
    + 'source-sha: "{source_sha}"\n'
    + "image:\n"
    + "  digest: {image_digest}\n"
    + "chart:\n"
    + '  version: "{chart_version}"\n'
    + "  digest: {chart_digest}\n"
)


class RecordError(ValueError):
    """A release record is not in a canonical form."""


@dataclass(frozen=True)
class ReleaseRecord:
    """One released artifact pair of a service."""

    service: str
    source_sha: str
    image_digest: str
    chart_version: str
    chart_digest: str

    def __post_init__(self) -> None:
        """Refuse a value that could change the structure of the file."""
        checks = (
            ("service", SERVICE_RE, self.service),
            ("source-sha", SHA_RE, self.source_sha),
            ("image digest", DIGEST_RE, self.image_digest),
            ("chart version", VERSION_RE, self.chart_version),
            ("chart digest", DIGEST_RE, self.chart_digest),
        )
        for name, pattern, value in checks:
            if not isinstance(value, str) or not pattern.fullmatch(value):
                raise RecordError(f"invalid {name}")

    def render(self) -> str:
        """Return the canonical file content."""
        return FULL.format(schema=SCHEMA_VERSION, **vars(self))


def placeholder(service: str) -> str:
    """Return the canonical file of a service without a release."""
    if not SERVICE_RE.fullmatch(service):
        raise RecordError("invalid service")
    return PLACEHOLDER.format(schema=SCHEMA_VERSION, service=service)


def _pattern(service: str) -> re.Pattern[str]:
    fields = {
        "schema": str(SCHEMA_VERSION),
        "service": re.escape(service),
        "source_sha": f"(?P<source_sha>{SHA_RE.pattern})",
        "image_digest": f"(?P<image_digest>{DIGEST_RE.pattern})",
        "chart_version": f"(?P<chart_version>{VERSION_RE.pattern})",
        "chart_digest": f"(?P<chart_digest>{DIGEST_RE.pattern})",
    }
    text = re.escape(FULL)
    for name, value in fields.items():
        text = text.replace(re.escape("{" + name + "}"), value)
    return re.compile(text)


def parse(text: str, service: str) -> ReleaseRecord | None:
    """Return the record, or ``None`` for the placeholder of ``service``."""
    if text == placeholder(service):
        return None
    match = _pattern(service).fullmatch(text)
    if match is None:
        raise RecordError(f"{RELEASE_PATH} is not in a canonical form for {service}")
    return ReleaseRecord(service=service, **match.groupdict())
