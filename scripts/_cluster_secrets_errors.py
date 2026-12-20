"""Shared errors, exit codes and callable types of the cluster secrets helper."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2

Runner = Callable[..., Any]
Prompt = Callable[[str], str]


class ClusterSecretsError(RuntimeError):
    """A check, verification or storage failure (exit 1); never holds a value."""

    code = EXIT_FAILED


class UsageError(ClusterSecretsError):
    """Invalid input or a refused overwrite (exit 2)."""

    code = EXIT_USAGE
