"""Unit tests for the pure R2 layout of the clusters stacks (issue 386, A1-A3)."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pulumi" / "clusters"))
layout = importlib.import_module("_r2_layout")


@pytest.mark.parametrize("stack", ["main", "prod"])
def test_a1_main_layout(stack: str) -> None:
    names = [spec.name for spec in layout.buckets_for_stack(stack)]
    assert names == [
        "backups-etcd",
        "backups-pg",
        "log-archive",
        "backups-copy-locked",
        "backups-pg-locked",
        "pulumi-state-backup",
        "key-escrow",
    ]


@pytest.mark.parametrize("stack", ["rehearsal", "test"])
def test_a2_rehearsal_layout(stack: str) -> None:
    assert layout.buckets_for_stack(stack) == (
        layout.BucketSpec("backups-etcd-rehearsal"),
        layout.BucketSpec("backups-pg-rehearsal"),
    )


@pytest.mark.parametrize("stack", ["", "dev", "Main", "state"])
def test_a3_unknown_stack_raises(stack: str) -> None:
    with pytest.raises(ValueError, match="unknown stack"):
        layout.buckets_for_stack(stack)


def test_layout_key_maps_ci_and_file_names() -> None:
    assert [layout.layout_key(s) for s in ("prod", "main", "test", "rehearsal")] == [
        "main",
        "main",
        "rehearsal",
        "rehearsal",
    ]


def test_lifecycle_rules_only_abort_multipart() -> None:
    (rule,) = layout.lifecycle_rules()
    assert rule == {
        "id": "abort-multipart",
        "enabled": True,
        "conditions": {"prefix": ""},
        "abort_multipart_uploads_transition": {
            "condition": {"type": "Age", "max_age": 604800}
        },
    }


def test_lock_rules_cover_the_whole_bucket() -> None:
    assert layout.lock_rules({"type": "Indefinite"}) == [
        {
            "id": "whole-bucket",
            "enabled": True,
            "prefix": "",
            "condition": {"type": "Indefinite"},
        }
    ]
