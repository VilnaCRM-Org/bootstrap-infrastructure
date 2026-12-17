"""Pure helpers for the state-backend bootstrap program (issue 749, FR-13).

Kept free of any ``pulumi`` or provider import so they can be unit-tested
without network access or the ``pulumi-cloudflare``/``pulumi-github`` SDKs,
which are not installed outside the operator's bootstrap environment.
"""

from __future__ import annotations

import hashlib

PLACEHOLDER_PREFIX = "REPLACE_WITH_"


def sha256_hex(value: str) -> str:
    """Return the SHA-256 hex digest of a Cloudflare API token value.

    FR-13 stores this digest, never the token value itself, as the
    ``R2_SECRET_ACCESS_KEY`` organization secret.
    """
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def is_placeholder(value: str) -> bool:
    """Return True for a committed ``REPLACE_WITH_...`` placeholder value."""
    return value.startswith(PLACEHOLDER_PREFIX)
