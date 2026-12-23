"""Verify that a published image and chart come from one trusted build (S6.3).

Both artifacts must carry the owner's key signature and a keyless signature whose
certificate names this repository's ``service-publish.yml`` at a commit of ``main``
that is not older than ``SIGNER_FLOOR``, the service repository, a push to its
``main`` and the exact source commit. The image must also carry both attestation
types with both methods, each with one statement per platform about this image.

The verified provenance also says which image the build was given as its predecessor.
"""

from __future__ import annotations

import base64
import json
import subprocess  # nosec B404
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from release_record import ORG, SHA_RE

ISSUER = "https://token.actions.githubusercontent.com"
SIGNER = (
    r"https://github\.com/VilnaCRM-Org/bootstrap-infrastructure"
    r"/\.github/workflows/service-publish\.yml"
)
# The first commit of main whose service-publish.yml signs with both methods.
# Raise it when an older version of the workflow must no longer be trusted.
SIGNER_FLOOR = "95c449c3022e2dc6ec264badf64c29162e27698b"
PUBLIC_KEY = "platform/signing/cosign.pub"
ATTESTATION_TYPES = {
    "spdxjson": "https://spdx.dev/Document",
    "slsaprovenance1": "https://slsa.dev/provenance/v1",
}
PROVENANCE = "slsaprovenance1"
PREDECESSOR_ARG = "build-arg:PREDECESSOR_DIGEST"
PLATFORMS = 2
TIMEOUT = 300

Runner = Callable[[Sequence[str]], str]


class SignatureError(Exception):
    """An artifact is not proven to come from the trusted build."""


def run(argv: Sequence[str]) -> str:
    """Run one command and return its stdout; the output of a failure is not shown."""
    try:
        done = subprocess.run(  # nosec B603
            list(argv), capture_output=True, text=True, check=False, timeout=TIMEOUT
        )
    except (OSError, subprocess.TimeoutExpired):
        raise SignatureError(f"{argv[0]} {argv[1]} could not be run") from None
    if done.returncode != 0:
        raise SignatureError(f"{argv[0]} {argv[1]} failed")
    return done.stdout


@dataclass(frozen=True)
class Verifier:
    """Checks artifacts against the pins of one checkout of ``main``."""

    root: Path
    runner: Runner

    def signer_commits(self) -> list[str]:
        """Return the commits of the checked-out ``main`` since the floor."""
        listed = self.runner(
            [
                "git",
                "-C",
                str(self.root),
                "rev-list",
                "--first-parent",
                f"{SIGNER_FLOOR}..HEAD",
            ]
        ).split()
        commits = [SIGNER_FLOOR, *listed]
        if not all(SHA_RE.fullmatch(item) for item in commits):
            raise SignatureError("git returned an unexpected commit list")
        return commits

    def _methods(self, repo: str, source_sha: str) -> list[list[str]]:
        key = self.root / PUBLIC_KEY
        if not key.is_file():
            raise SignatureError(f"{PUBLIC_KEY} is missing; no release is possible")
        allowed = "|".join(self.signer_commits())
        return [
            ["--key", str(key)],
            [
                "--certificate-oidc-issuer",
                ISSUER,
                "--certificate-identity-regexp",
                f"^{SIGNER}@({allowed})$",
                "--certificate-github-workflow-repository",
                f"{ORG}/{repo}",
                "--certificate-github-workflow-ref",
                "refs/heads/main",
                "--certificate-github-workflow-trigger",
                "push",
                "--certificate-github-workflow-sha",
                source_sha,
            ],
        ]

    def verify(
        self, repo: str, source_sha: str, image: str, image_digest: str, chart: str
    ) -> frozenset[str | None]:
        """Raise ``SignatureError`` unless every check of the module text holds.

        Return the predecessors that the statements name; ``None`` stands for a build
        without one. More than one value means that the platforms differ.
        """
        reference = f"{image}@{image_digest}"
        predecessors: set[str | None] = set()
        for flags in self._methods(repo, source_sha):
            self.runner(["cosign", "verify", *flags, reference])
            self.runner(["cosign", "verify", *flags, chart])
            for kind, predicate in ATTESTATION_TYPES.items():
                output = self.runner(
                    ["cosign", "verify-attestation", *flags, "--type", kind, reference]
                )
                found = _statements(output, predicate, image, image_digest)
                if kind == PROVENANCE:
                    predecessors.update(_predecessor(item) for item in found)
        return frozenset(predecessors)


def _predecessor(statement: Any) -> str | None:
    """Return the predecessor digest that BuildKit recorded, if there is one."""
    try:
        definition = statement["predicate"]["buildDefinition"]
        arguments = definition["externalParameters"]["request"]["args"]
        return str(arguments[PREDECESSOR_ARG])
    except (KeyError, TypeError):
        return None


def _statements(output: str, predicate: str, image: str, digest: str) -> list[Any]:
    """Return the statements; refuse any that is not about this image."""
    subject = [{"name": image, "digest": {"sha256": digest.removeprefix("sha256:")}}]
    try:
        statements: list[Any] = [
            json.loads(base64.b64decode(json.loads(line)["payload"]))
            for line in output.splitlines()
            if line.strip()
        ]
        valid = len(statements) == PLATFORMS and all(
            item["predicateType"] == predicate and item["subject"] == subject
            for item in statements
        )
    except (KeyError, TypeError, ValueError):
        statements, valid = [], False
    if not valid:
        raise SignatureError(f"the {predicate} attestations do not match the image")
    return statements
