"""Unit tests for the state-backend bootstrap program's pure helpers (FR-13).

``__main__.py`` imports ``pulumi``, ``pulumi_cloudflare``, ``pulumi_github``
and ``pulumi_random``, none of which are installed outside the operator's
bootstrap environment, so it is never imported here. Only the helpers it
calls, which import none of those packages, are tested.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
PROGRAM_DIR = _REPO_ROOT / "pulumi" / "state-backend"
sys.path.insert(0, str(PROGRAM_DIR))

import _token_digest as digest  # noqa: E402


def test_sha256_hex_matches_hashlib() -> None:
    """The digest is the plain SHA-256 hex digest of the UTF-8 value."""
    assert (
        digest.sha256_hex("token-value") == hashlib.sha256(b"token-value").hexdigest()
    )
    assert digest.sha256_hex("") == hashlib.sha256(b"").hexdigest()


def test_sha256_hex_never_returns_the_input() -> None:
    """The digest never leaks the raw token value it was computed from."""
    assert "token-value" not in digest.sha256_hex("token-value")


def test_is_placeholder_detects_the_fixed_prefix() -> None:
    """Only values starting with the committed placeholder prefix match."""
    assert digest.is_placeholder("REPLACE_WITH_X")
    assert not digest.is_placeholder("123456789")
    assert not digest.is_placeholder("")
