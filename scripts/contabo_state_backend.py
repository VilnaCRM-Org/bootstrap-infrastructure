"""Helper for the Cloudflare R2 state-backend bootstrap stack (issue 749, FR-14).

``make state-backend-preview`` and ``make state-backend-up`` call this
module's ``preview`` and ``up`` subcommands. The owner's one manual credential
(the account-owned Cloudflare bootstrap token) is read from the Linux keyring
with ``secret-tool lookup``; a GitHub token is read with ``gh auth token`` the
same way the preview-oriented Make targets already do (AGENTS.md rule 18).
Both subprocess calls use a fixed argv and no shell. Neither value is ever
printed, logged or written to a file; each is passed only as the
``CLOUDFLARE_API_TOKEN``/``GITHUB_TOKEN`` environment of the one ``pulumi``
subprocess that needs it.

``up`` always previews first (``pulumi preview --json``) and refuses, without
running ``up``, if any step would delete, replace or discard a resource of
the bootstrap stack. There is no override flag.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess  # nosec B404 - fixed argv only, shell=False throughout
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import contabo_preapply_guard as guard

DESCRIPTION = "Preview or apply the Cloudflare R2 state-backend bootstrap stack."
# The only place the project path is spelled out (mirrors PROJECT_DIR in
# contabo_stack.py).
PROJECT_DIR = Path(__file__).resolve().parent.parent / "pulumi" / "state-backend"
STACK = "state"
KEYRING_SERVICE = "vilnacrm"
KEYRING_ACCOUNT = "cloudflare-bootstrap"

EXIT_OK = 0
EXIT_REFUSED = 2

SubprocessRunner = Callable[..., subprocess.CompletedProcess[str]]


class StateBackendError(RuntimeError):
    """Raised when a credential is missing or a precondition fails."""


def _run(runner: SubprocessRunner, argv: Sequence[str], **kwargs: Any) -> Any:
    """Run one fixed-argv subprocess without a shell and without raising."""
    return runner(
        list(argv), shell=False, check=False, capture_output=True, text=True, **kwargs
    )


def read_cloudflare_token(runner: SubprocessRunner) -> str:
    """Read the bootstrap Cloudflare API token from the Linux keyring."""
    result = _run(
        runner,
        [
            "secret-tool",
            "lookup",
            "service",
            KEYRING_SERVICE,
            "account",
            KEYRING_ACCOUNT,
        ],
    )
    token = result.stdout.strip() if result.returncode == 0 else ""
    if not token:
        raise StateBackendError(
            "no Cloudflare bootstrap token in the keyring; run "
            '`secret-tool store --label="VilnaCRM Cloudflare bootstrap token" '
            f"service {KEYRING_SERVICE} account {KEYRING_ACCOUNT}` first"
        )
    return token


def read_github_token(runner: SubprocessRunner) -> str:
    """Read a GitHub token for the ``pulumi-github`` provider, read-only use."""
    result = _run(runner, ["gh", "auth", "token"])
    token = result.stdout.strip() if result.returncode == 0 else ""
    if not token:
        raise StateBackendError(
            "`gh auth token` returned no token; run `gh auth login`"
        )
    return token


@dataclass(frozen=True)
class TokenReaders:
    """Injectable credential readers; tests replace both with fakes."""

    cloudflare: Callable[[SubprocessRunner], str] = read_cloudflare_token
    github: Callable[[SubprocessRunner], str] = read_github_token


def _env_with_tokens(
    environ: Mapping[str, str], cloudflare_token: str, github_token: str
) -> dict[str, str]:
    """Return a copy of the environment with both tokens added, never logged."""
    return {
        **environ,
        "CLOUDFLARE_API_TOKEN": cloudflare_token,
        "GITHUB_TOKEN": github_token,
    }


def _pulumi_argv(*extra: str) -> list[str]:
    """Return the fixed ``pulumi -C <project> --non-interactive --stack`` argv."""
    return [
        "pulumi",
        "-C",
        str(PROJECT_DIR),
        "--non-interactive",
        "--stack",
        STACK,
        *extra,
    ]


def _print_result(result: Any) -> None:
    """Echo a subprocess result; pulumi redacts its own secret outputs."""
    if result.stdout:
        print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
    if result.stderr:
        print(
            result.stderr,
            end="" if result.stderr.endswith("\n") else "\n",
            file=sys.stderr,
        )


def destructive_findings(preview_json: str) -> list[str]:
    """Return one line per preview step that deletes, replaces or discards."""
    document = json.loads(preview_json)
    findings = []
    for step in guard.preview_steps(document):
        if isinstance(step, Mapping) and step.get("op") in guard.DESTRUCTIVE_OPS:
            findings.append(f"{guard.step_urn(step)} plans {step.get('op')}")
    return findings


def _run_preview_command(runner: SubprocessRunner, env: dict[str, str]) -> int:
    """Run a human-readable preview and return its exit code."""
    result = _run(runner, _pulumi_argv("preview"), env=env)
    _print_result(result)
    return int(result.returncode)


def _run_up_command(runner: SubprocessRunner, env: dict[str, str]) -> int:
    """Preview first; refuse on any destroy/replace, else apply."""
    preview = _run(runner, _pulumi_argv("preview", "--json"), env=env)
    if preview.returncode != 0:
        _print_result(preview)
        return int(preview.returncode)
    findings = destructive_findings(preview.stdout)
    if findings:
        for finding in findings:
            print(f"::error::{finding}", file=sys.stderr)
        print(
            "refusing up: the preview would delete, replace or discard a "
            "state-backend resource; there is no override",
            file=sys.stderr,
        )
        return EXIT_REFUSED
    result = _run(runner, _pulumi_argv("up", "--yes"), env=env)
    _print_result(result)
    return int(result.returncode)


COMMANDS: dict[str, Callable[[SubprocessRunner, dict[str, str]], int]] = {
    "preview": _run_preview_command,
    "up": _run_up_command,
}


def _build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser; neither subcommand takes an argument."""
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("preview", help="preview the state-backend stack")
    commands.add_parser("up", help="refuse any destroy/replace, else apply")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    runner: SubprocessRunner = subprocess.run,
    readers: TokenReaders | None = None,
) -> int:
    """Run ``preview`` or ``up``; credentials are injectable so tests stay offline."""
    args = _build_parser().parse_args(argv)
    readers = readers or TokenReaders()
    try:
        cloudflare_token = readers.cloudflare(runner)
        github_token = readers.github(runner)
    except StateBackendError as error:
        print(f"contabo state-backend refused: {error}", file=sys.stderr)
        return EXIT_REFUSED
    base_environ = dict(os.environ if environ is None else environ)
    env = _env_with_tokens(base_environ, cloudflare_token, github_token)
    return COMMANDS[args.command](runner, env)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
