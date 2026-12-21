"""Pure helpers for the state-backend bootstrap program (issue 749, FR-13).

Kept free of any ``pulumi`` or provider import so they can be unit-tested
without network access or the ``pulumi-cloudflare``/``pulumi-github`` SDKs,
which are not installed outside the operator's bootstrap environment.
"""

from __future__ import annotations

import hashlib

PLACEHOLDER_PREFIX = "REPLACE_WITH_"
R2_JURISDICTION = "eu"
DEFAULT_JURISDICTION = "default"


def sha256_hex(value: str) -> str:
    """Return the SHA-256 hex digest of a Cloudflare API token value.

    FR-13 stores this digest, never the token value itself, as the
    ``R2_SECRET_ACCESS_KEY`` organization secret.
    """
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def is_placeholder(value: str) -> bool:
    """Return True for a committed ``REPLACE_WITH_...`` placeholder value."""
    return value.startswith(PLACEHOLDER_PREFIX)


def r2_bucket_resource_key(
    account_id: str, bucket: str, jurisdiction: str = R2_JURISDICTION
) -> str:
    """Return the Cloudflare token resource key of one R2 bucket.

    The jurisdiction is part of the key, so an EU bucket is
    ``com.cloudflare.edge.r2.bucket.<account>_eu_<bucket>``.
    """
    return f"com.cloudflare.edge.r2.bucket.{account_id}_{jurisdiction}_{bucket}"


def account_resource_key(account_id: str) -> str:
    """Return the Cloudflare token resource key of the whole account."""
    return f"com.cloudflare.api.account.{account_id}"


def zone_resource_key(zone_id: str) -> str:
    """Return the Cloudflare token resource key of one DNS zone."""
    return f"com.cloudflare.api.account.zone.{zone_id}"


def repository_ids(repository_id: str, *, dry_run: bool) -> list[int]:
    """Return ``selected_repository_ids`` for the org secrets and variable.

    A committed placeholder yields an empty list only for a preview
    (``dry_run``); outside a preview it raises, as does a non-numeric id.
    """
    if is_placeholder(repository_id):
        if dry_run:
            return []
        raise ValueError(
            f"repositoryId is still {repository_id}; set the numeric id of "
            "VilnaCRM-Org/bootstrap-infrastructure (gh api "
            "repos/VilnaCRM-Org/bootstrap-infrastructure --jq .id) before up"
        )
    if not repository_id.isdigit():
        raise ValueError("repositoryId must be the numeric GitHub repository id")
    return [int(repository_id)]
