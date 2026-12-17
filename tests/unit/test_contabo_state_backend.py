"""Unit tests for the state-backend bootstrap helper (issue 749, FR-14)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import contabo_preapply_guard as guard  # noqa: E402
import contabo_state_backend as state_backend  # noqa: E402

INSTANCE_LIKE_TYPE = "cloudflare:index/r2Bucket:R2Bucket"
URN = f"urn:pulumi:state::contabo-state-backend::{INSTANCE_LIKE_TYPE}::pulumi-state"


def _result(returncode: int = 0, stdout: str = "", stderr: str = "") -> Any:
    """Return a subprocess.CompletedProcess-shaped fixture."""
    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr
    )


class QueueRunner:
    """A fake subprocess runner that serves queued results in call order."""

    def __init__(self, responses: list[Any]) -> None:
        """Queue the responses this fake will return, one call each."""
        self._responses = list(responses)
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def __call__(self, argv: list[str], **kwargs: Any) -> Any:
        """Record one call and return its queued response."""
        self.calls.append((argv, kwargs))
        return self._responses.pop(0)


# ------------------------------------------------------------------ credentials


@pytest.mark.parametrize(
    ("result", "fragment"),
    [
        (_result(returncode=1, stderr="no such secret"), "no Cloudflare bootstrap"),
        (_result(returncode=0, stdout="   \n"), "no Cloudflare bootstrap"),
    ],
)
def test_read_cloudflare_token_raises_when_missing(result: Any, fragment: str) -> None:
    """A failed lookup or an empty secret both raise a clear error."""
    runner = QueueRunner([result])
    with pytest.raises(state_backend.StateBackendError, match=fragment):
        state_backend.read_cloudflare_token(runner)


def test_read_cloudflare_token_returns_the_stripped_secret() -> None:
    """A successful lookup returns the secret with surrounding space trimmed."""
    runner = QueueRunner([_result(returncode=0, stdout="  secret-value\n")])
    assert state_backend.read_cloudflare_token(runner) == "secret-value"
    argv, kwargs = runner.calls[0]
    assert argv == [
        "secret-tool",
        "lookup",
        "service",
        "vilnacrm",
        "account",
        "cloudflare-bootstrap",
    ]
    assert kwargs["shell"] is False


@pytest.mark.parametrize(
    "result",
    [_result(returncode=1, stderr="not logged in"), _result(returncode=0, stdout="")],
)
def test_read_github_token_raises_when_missing(result: Any) -> None:
    """A failed or empty `gh auth token` raises a clear error."""
    runner = QueueRunner([result])
    with pytest.raises(state_backend.StateBackendError, match="gh auth login"):
        state_backend.read_github_token(runner)


def test_read_github_token_returns_the_stripped_token() -> None:
    """A successful call returns the token with surrounding space trimmed."""
    runner = QueueRunner([_result(returncode=0, stdout="gho_abc123\n")])
    assert state_backend.read_github_token(runner) == "gho_abc123"
    argv, _kwargs = runner.calls[0]
    assert argv == ["gh", "auth", "token"]


def test_env_with_tokens_adds_both_without_mutating_input() -> None:
    """The input mapping is never mutated; both tokens land in the copy."""
    environ = {"PATH": "/bin"}
    env = state_backend._env_with_tokens(environ, "cf-token", "gh-token")
    assert env == {
        "PATH": "/bin",
        "CLOUDFLARE_API_TOKEN": "cf-token",
        "GITHUB_TOKEN": "gh-token",
    }
    assert environ == {"PATH": "/bin"}


def test_pulumi_argv_targets_the_project_and_stack() -> None:
    """Every pulumi call is scoped to the fixed project directory and stack."""
    argv = state_backend._pulumi_argv("preview", "--json")
    assert argv == [
        "pulumi",
        "-C",
        str(state_backend.PROJECT_DIR),
        "--non-interactive",
        "--stack",
        "state",
        "preview",
        "--json",
    ]


# -------------------------------------------------------------------- printing


@pytest.mark.parametrize(
    ("result", "expected_out", "expected_err"),
    [
        (_result(stdout="line", stderr=""), "line\n", ""),
        (_result(stdout="line\n", stderr=""), "line\n", ""),
        (_result(stdout="", stderr="oops"), "", "oops\n"),
        (_result(stdout="", stderr="oops\n"), "", "oops\n"),
        (_result(stdout="", stderr=""), "", ""),
    ],
)
def test_print_result_normalises_trailing_newlines(
    result: Any,
    expected_out: str,
    expected_err: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Output is printed once, with exactly one trailing newline when present."""
    state_backend._print_result(result)
    captured = capsys.readouterr()
    assert captured.out == expected_out
    assert captured.err == expected_err


# --------------------------------------------------------------- destructive


def test_destructive_findings_detects_only_destructive_ops() -> None:
    """Only delete/replace/discard-family steps are reported."""
    document = {
        "steps": [
            {"op": "same", "urn": URN},
            {"op": "delete", "urn": URN},
            "junk",
        ]
    }
    findings = state_backend.destructive_findings(json.dumps(document))
    assert findings == [f"{URN} plans delete"]


# ------------------------------------------------------------- command bodies


def test_run_preview_command_echoes_and_returns_pulumi_exit_code() -> None:
    """preview just runs pulumi preview and echoes its result."""
    runner = QueueRunner([_result(returncode=0, stdout="diff\n")])
    code = state_backend._run_preview_command(runner, {"CLOUDFLARE_API_TOKEN": "x"})
    assert code == 0
    argv, kwargs = runner.calls[0]
    assert argv[-1] == "preview"
    assert kwargs["env"] == {"CLOUDFLARE_API_TOKEN": "x"}


def test_run_up_command_refuses_on_a_destructive_step() -> None:
    """up never applies when the preview would delete or replace a resource."""
    preview_json = json.dumps({"steps": [{"op": "replace", "urn": URN}]})
    runner = QueueRunner([_result(returncode=0, stdout=preview_json)])
    code = state_backend._run_up_command(runner, {})
    assert code == state_backend.EXIT_REFUSED
    assert len(runner.calls) == 1  # `up` itself is never invoked


def test_run_up_command_propagates_a_failed_preview() -> None:
    """A preview that itself fails short-circuits before the destructive check."""
    runner = QueueRunner([_result(returncode=1, stderr="boom")])
    code = state_backend._run_up_command(runner, {})
    assert code == 1
    assert len(runner.calls) == 1


def test_run_up_command_applies_a_clean_preview() -> None:
    """A clean preview is followed by exactly one `pulumi up --yes` call."""
    clean_preview = json.dumps({"steps": [{"op": "same", "urn": URN}]})
    runner = QueueRunner(
        [
            _result(returncode=0, stdout=clean_preview),
            _result(returncode=0, stdout="applied\n"),
        ]
    )
    code = state_backend._run_up_command(runner, {})
    assert code == 0
    assert len(runner.calls) == 2
    assert runner.calls[1][0][-2:] == ["up", "--yes"]


# ----------------------------------------------------------------------- main


def _credential_responses() -> list[Any]:
    """Return the two queued subprocess results for both token lookups."""
    return [
        _result(returncode=0, stdout="cf-secret\n"),
        _result(returncode=0, stdout="gh-token\n"),
    ]


def test_main_preview_end_to_end() -> None:
    """main() wires the default readers through the injected runner for preview."""
    runner = QueueRunner(
        [*_credential_responses(), _result(returncode=0, stdout="ok\n")]
    )
    assert state_backend.main(["preview"], runner=runner) == 0
    assert len(runner.calls) == 3
    assert runner.calls[0][0][:2] == ["secret-tool", "lookup"]
    assert runner.calls[1][0] == ["gh", "auth", "token"]
    assert runner.calls[2][1]["env"]["CLOUDFLARE_API_TOKEN"] == "cf-secret"
    assert runner.calls[2][1]["env"]["GITHUB_TOKEN"] == "gh-token"


def test_main_up_end_to_end() -> None:
    """main() runs the full up flow: both tokens, preview, then apply."""
    clean_preview = json.dumps({"steps": []})
    runner = QueueRunner(
        [
            *_credential_responses(),
            _result(returncode=0, stdout=clean_preview),
            _result(returncode=0, stdout="applied\n"),
        ]
    )
    assert state_backend.main(["up"], runner=runner) == 0
    assert len(runner.calls) == 4


def test_main_refuses_when_a_credential_is_missing(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """main() exits EXIT_REFUSED and never calls pulumi when a token is absent."""
    runner = QueueRunner([_result(returncode=1, stderr="no such secret")])
    assert state_backend.main(["preview"], runner=runner) == state_backend.EXIT_REFUSED
    assert len(runner.calls) == 1
    assert "contabo state-backend refused" in capsys.readouterr().err


def test_main_requires_a_known_command() -> None:
    """Argparse rejects an unknown or missing subcommand."""
    with pytest.raises(SystemExit) as raised:
        state_backend.main([])
    assert raised.value.code == 2


def test_guard_destructive_ops_are_reused_not_redefined() -> None:
    """The destructive-op set is imported from the shared guard, not copied."""
    assert state_backend.guard is guard
    assert "delete" in guard.DESTRUCTIVE_OPS
