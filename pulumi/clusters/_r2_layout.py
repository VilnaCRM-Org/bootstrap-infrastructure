"""Pure R2 bucket layout of the clusters stacks (issue 386, S1.5).

No Pulumi import: the layout is data and rule shapes only, so it is unit
tested without any provider.

Stack mapping. The committed config files are ``Pulumi.main.yaml`` and
``Pulumi.rehearsal.yaml``, but CI selects the backend stacks ``prod`` and
``test`` and passes the matching ``--config-file``. ``pulumi.get_stack()``
therefore returns ``prod`` or ``test`` in CI. ``prod`` and ``main`` map to the
``main`` layout; ``test`` and ``rehearsal`` map to the ``rehearsal`` layout.
Any other stack name raises ``ValueError`` so an unknown stack declares nothing.

Scope: main declares ``backups-etcd`` and rehearsal declares
``backups-etcd-rehearsal``. A follow-up story adds the other FR-108 buckets and
their locks.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

JURISDICTION = "default"
LOCATION = "weur"
ABORT_MULTIPART_SECONDS = 7 * 86400
ABORT_RULE_ID = "abort-multipart"

STACK_LAYOUTS = {
    "main": "main",
    "prod": "main",
    "rehearsal": "rehearsal",
    "test": "rehearsal",
}


@dataclass(frozen=True)
class BucketSpec:
    """One bucket name."""

    name: str


_LAYOUTS: dict[str, tuple[BucketSpec, ...]] = {
    "main": (BucketSpec("backups-etcd"),),
    "rehearsal": (BucketSpec("backups-etcd-rehearsal"),),
}


def layout_key(stack: str) -> str:
    """Return ``main`` or ``rehearsal`` for a stack name; ``ValueError`` otherwise."""
    try:
        return STACK_LAYOUTS[stack]
    except KeyError:
        raise ValueError(
            f"unknown stack {stack!r}; expected one of {sorted(STACK_LAYOUTS)}"
        ) from None


def buckets_for_stack(stack: str) -> tuple[BucketSpec, ...]:
    """Return the ordered buckets of a stack."""
    return _LAYOUTS[layout_key(stack)]


def lifecycle_rules() -> list[dict[str, Any]]:
    """Return the only lifecycle rule: abort stale multipart uploads."""
    return [
        {
            "id": ABORT_RULE_ID,
            "enabled": True,
            "conditions": {"prefix": ""},
            "abort_multipart_uploads_transition": {
                "condition": {"type": "Age", "max_age": ABORT_MULTIPART_SECONDS}
            },
        }
    ]
