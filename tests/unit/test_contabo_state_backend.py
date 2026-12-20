"""Unit tests for the state-backend bootstrap helper (issue 749, FR-14).

Every subprocess is a fake; no test runs pulumi, secret-tool or gh. All
credential values are obvious placeholders.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import contabo_preapply_guard as guard  # noqa: E402
import contabo_stack as stack  # noqa: E402
import contabo_state_backend as state_backend  # noqa: E402

INSTANCE_LIKE_TYPE = "cloudflare:index/r2Bucket:R2Bucket"
URN = f"urn:pulumi:state::contabo-state-backend::{INSTANCE_LIKE_TYPE}::pulumi-state"
ACCOUNT = "fb15399f7f93bedd6ccff4e5b0f27f43"
SECRETS = {
    "cloudflare": "fake-cf-token",
    "github": "fake-gh-token",
    "passphrase": "fake-state-passphrase",
}
OUTPUTS = {
    "r2AccessKeyId": "fake-r2-access-key-id",
    "r2SecretAccessKey": "fake-r2-secret-access-key",
    "pulumiConfigPassphrase": "fake-ci-passphrase",
    "bucketName": "vilnacrm-pulumi-state",
}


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


def _readers() -> state_backend.TokenReaders:
    """Return fake credential readers that never run a subprocess."""
    return state_backend.TokenReaders(
        cloudflare=lambda _runner: SECRETS["cloudflare"],
        github=lambda _runner: SECRETS["github"],
        passphrase=lambda _runner: SECRETS["passphrase"],
    )


def _state_config(tmp_path: Path, account: object = ACCOUNT) -> Path:
    """Write a Pulumi.state.yaml fixture."""
    path = tmp_path / "Pulumi.state.yaml"
    path.write_text(
        json.dumps({"config": {state_backend.ACCOUNT_ID_KEY: account}}),
        encoding="utf-8",
    )
    return path


def _main(command: str, runner: QueueRunner, tmp_path: Path, **kwargs: Any) -> int:
    """Run main() with fakes, a temporary home and a fixture config."""
    config = kwargs.get("state_config") or _state_config(tmp_path)
    return state_backend.main(
        [command, *kwargs.get("extra", ())],
        environ={"PATH": "/bin"},
        runner=runner,
        readers=_readers(),
        home=tmp_path / "home",
        state_config=config,
    )


def _assert_no_secret_printed(captured: Any) -> None:
    """No credential, passphrase or secret output ever reaches the terminal."""
    text = captured.out + captured.err
    for value in [*SECRETS.values(), *OUTPUTS.values()]:
        if value != OUTPUTS["bucketName"]:
            assert value not in text


# ------------------------------------------------------------------ credentials


@pytest.mark.parametrize(
    ("reader", "fragment", "account"),
    [
        (
            state_backend.read_cloudflare_token,
            "no Cloudflare bootstrap token",
            "cloudflare-bootstrap",
        ),
        (
            state_backend.read_state_passphrase,
            "no state-backend passphrase",
            "state-backend-passphrase",
        ),
    ],
)
@pytest.mark.parametrize(
    "result",
    [
        _result(returncode=1, stderr="no such secret"),
        _result(returncode=0, stdout="   \n"),
    ],
)
def test_keyring_readers_raise_a_clear_error_when_missing(
    reader: Any, fragment: str, account: str, result: Any
) -> None:
    """A failed lookup or an empty secret raises and names the keyring entry."""
    runner = QueueRunner([result])
    with pytest.raises(state_backend.StateBackendError) as raised:
        reader(runner)
    message = str(raised.value)
    assert fragment in message
    assert f"service vilnacrm account {account}" in message
    assert "secret-tool store" in message


@pytest.mark.parametrize(
    ("reader", "account"),
    [
        (state_backend.read_cloudflare_token, "cloudflare-bootstrap"),
        (state_backend.read_state_passphrase, "state-backend-passphrase"),
    ],
)
def test_keyring_readers_return_the_stripped_secret(reader: Any, account: str) -> None:
    """A lookup uses the fixed argv, no shell, and strips surrounding space."""
    runner = QueueRunner([_result(returncode=0, stdout="  secret-value\n")])
    assert reader(runner) == "secret-value"
    argv, kwargs = runner.calls[0]
    assert argv == ["secret-tool", "lookup", "service", "vilnacrm", "account", account]
    assert kwargs["shell"] is False
    assert kwargs["capture_output"] is True


@pytest.mark.parametrize(
    "result",
    [_result(returncode=1, stderr="not logged in"), _result(returncode=0, stdout="")],
)
def test_read_github_token_raises_and_asks_for_admin_org(result: Any) -> None:
    """A failed or empty `gh auth token` asks for a login with admin:org."""
    runner = QueueRunner([result])
    with pytest.raises(state_backend.StateBackendError, match="admin:org"):
        state_backend.read_github_token(runner)


def test_read_github_token_returns_the_stripped_token() -> None:
    """A successful call returns the token with surrounding space trimmed."""
    runner = QueueRunner([_result(returncode=0, stdout="gho_fake\n")])
    assert state_backend.read_github_token(runner) == "gho_fake"
    assert runner.calls[0][0] == ["gh", "auth", "token"]


def test_github_token_is_documented_as_writing_org_secrets() -> None:
    """Fix 7: the token is not read-only; it needs admin:org."""
    source = Path(state_backend.__file__).read_text(encoding="utf-8")
    assert "read-only use" not in source
    assert "admin:org" in (state_backend.read_github_token.__doc__ or "")


def test_child_env_sets_backend_and_passphrase_without_mutating_input() -> None:
    """The input mapping is never mutated; ambient passphrase files are dropped."""
    environ = {"PATH": "/bin", "PULUMI_CONFIG_PASSPHRASE_FILE": "/tmp/x"}
    env = state_backend._child_env(environ, "file:///b", "p", EXTRA="e")
    assert env == {
        "PATH": "/bin",
        "PULUMI_BACKEND_URL": "file:///b",
        "PULUMI_CONFIG_PASSPHRASE": "p",
        "EXTRA": "e",
    }
    assert environ == {"PATH": "/bin", "PULUMI_CONFIG_PASSPHRASE_FILE": "/tmp/x"}


def test_pulumi_argv_targets_the_project_and_stack() -> None:
    """Every pulumi call is scoped to a fixed project directory and stack."""
    assert state_backend._pulumi_argv("preview", "--json") == [
        "pulumi",
        "-C",
        str(state_backend.PROJECT_DIR),
        "--non-interactive",
        "--stack",
        "state",
        "preview",
        "--json",
    ]
    assert state_backend._stack_init_argv("test", state_backend.CLUSTERS_DIR) == [
        "pulumi",
        "-C",
        str(state_backend.CLUSTERS_DIR),
        "--non-interactive",
        "stack",
        "init",
        "test",
        "--secrets-provider",
        "passphrase",
    ]


def test_context_paths_live_under_the_bootstrap_home(tmp_path: Path) -> None:
    """The local backend is file:// under ~/.pulumi-bootstrap."""
    context = state_backend.Context(
        runner=QueueRunner([]), environ={}, readers=_readers(), home=tmp_path
    )
    assert context.local_dir == tmp_path / ".pulumi-bootstrap"
    assert context.local_url == f"file://{tmp_path}/.pulumi-bootstrap"
    assert context.marker == tmp_path / ".pulumi-bootstrap" / "migrated-to-r2"


@pytest.mark.parametrize(
    "document",
    ["not a mapping", {"config": "x"}, {"config": {}}, {"config": {"k": 1}}],
)
def test_read_account_id_refuses_a_missing_value(
    tmp_path: Path, document: object
) -> None:
    """The committed accountId must be a non-empty string."""
    path = tmp_path / "Pulumi.state.yaml"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(state_backend.StateBackendError, match="accountId"):
        state_backend.read_account_id(path)


def test_read_account_id_reads_the_committed_config() -> None:
    """The real committed Pulumi.state.yaml names the Cloudflare account id."""
    assert state_backend.read_account_id(state_backend.STATE_CONFIG) == ACCOUNT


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
    document = {"steps": [{"op": "same", "urn": URN}, {"op": "delete", "urn": URN}]}
    findings = state_backend.destructive_findings(json.dumps(document))
    assert findings == [f"{URN} plans delete"]


# ------------------------------------------------------------------------ init


def test_init_creates_the_state_stack_on_the_local_backend(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """init makes ~/.pulumi-bootstrap and runs stack init with a passphrase."""
    runner = QueueRunner([_result(stdout="Created stack 'state'\n")])
    assert _main("init", runner, tmp_path) == state_backend.EXIT_OK
    local = tmp_path / "home" / ".pulumi-bootstrap"
    assert local.is_dir()
    argv, kwargs = runner.calls[0]
    assert argv == state_backend._stack_init_argv("state")
    assert kwargs["env"]["PULUMI_BACKEND_URL"] == f"file://{local}"
    assert kwargs["env"]["PULUMI_CONFIG_PASSPHRASE"] == SECRETS["passphrase"]
    assert "CLOUDFLARE_API_TOKEN" not in kwargs["env"]
    _assert_no_secret_printed(capsys.readouterr())


def test_init_propagates_a_pulumi_failure(tmp_path: Path) -> None:
    """A failed stack init returns pulumi's exit code."""
    runner = QueueRunner([_result(returncode=255, stderr="already exists")])
    assert _main("init", runner, tmp_path) == 255


# --------------------------------------------------------------- preview / up


def test_preview_uses_every_credential_on_the_local_backend(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """preview runs once with the three credentials, only in the child env."""
    runner = QueueRunner([_result(stdout="diff\n")])
    assert _main("preview", runner, tmp_path) == 0
    argv, kwargs = runner.calls[0]
    assert argv == state_backend._pulumi_argv("preview")
    env = kwargs["env"]
    assert env["CLOUDFLARE_API_TOKEN"] == SECRETS["cloudflare"]
    assert env["GITHUB_TOKEN"] == SECRETS["github"]
    assert env["PULUMI_CONFIG_PASSPHRASE"] == SECRETS["passphrase"]
    assert env["PULUMI_BACKEND_URL"].startswith("file://")
    _assert_no_secret_printed(capsys.readouterr())


def test_up_saves_the_guarded_plan_and_applies_exactly_that_plan(
    tmp_path: Path,
) -> None:
    """Fix 7a: preview --json --save-plan <tmp>, then up --plan <same tmp>."""
    clean = json.dumps({"steps": [{"op": "same", "urn": URN}]})
    runner = QueueRunner([_result(stdout=clean), _result(stdout="applied\n")])
    assert _main("up", runner, tmp_path) == 0
    preview_argv = runner.calls[0][0]
    up_argv = runner.calls[1][0]
    assert preview_argv[-4:-1] == ["preview", "--json", "--save-plan"]
    plan = preview_argv[-1]
    assert up_argv[-4:] == ["up", "--yes", "--plan", plan]
    assert plan.endswith("plan.json")
    assert not Path(plan).exists()  # the staging directory is removed


def test_up_refuses_on_a_destructive_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """up never applies when the preview would delete or replace a resource."""
    preview_json = json.dumps({"steps": [{"op": "replace", "urn": URN}]})
    runner = QueueRunner([_result(stdout=preview_json)])
    assert _main("up", runner, tmp_path) == state_backend.EXIT_REFUSED
    assert len(runner.calls) == 1
    assert "there is no override" in capsys.readouterr().err


def test_up_propagates_a_failed_preview(tmp_path: Path) -> None:
    """A preview that itself fails short-circuits before the destructive check."""
    runner = QueueRunner([_result(returncode=1, stderr="boom")])
    assert _main("up", runner, tmp_path) == 1
    assert len(runner.calls) == 1


def _mark_migrated(tmp_path: Path) -> None:
    """Create the migration marker under the fake home."""
    marker = tmp_path / "home" / ".pulumi-bootstrap" / "migrated-to-r2"
    marker.parent.mkdir(parents=True)
    marker.write_text("s3://x\n", encoding="utf-8")


def test_migrate_refuses_once_migrated(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Once migrated, the stale local state is never migrated again."""
    _mark_migrated(tmp_path)
    runner = QueueRunner([])
    assert _main("migrate", runner, tmp_path) == state_backend.EXIT_REFUSED
    assert runner.calls == []
    assert "migrated to R2" in capsys.readouterr().err


def _assert_r2_env(env: dict[str, str]) -> None:
    """The child env targets R2 and carries the four credentials."""
    assert env["PULUMI_BACKEND_URL"] == stack.r2_backend_url(ACCOUNT)
    assert env["AWS_ACCESS_KEY_ID"] == OUTPUTS["r2AccessKeyId"]
    assert env["AWS_SECRET_ACCESS_KEY"] == OUTPUTS["r2SecretAccessKey"]
    assert env["PULUMI_CONFIG_PASSPHRASE"] == SECRETS["passphrase"]
    assert env["CLOUDFLARE_API_TOKEN"] == SECRETS["cloudflare"]
    assert env["GITHUB_TOKEN"] == SECRETS["github"]


def test_preview_after_migration_runs_on_r2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """E1: keys come from the local outputs; the child targets the R2 backend."""
    _mark_migrated(tmp_path)
    runner = QueueRunner([_outputs(), _result(stdout="diff\n")])
    assert _main("preview", runner, tmp_path) == 0
    (read_argv, read_kw), (argv, kwargs) = runner.calls
    assert read_argv[-4:] == ["stack", "output", "--json", "--show-secrets"]
    assert read_kw["env"]["PULUMI_BACKEND_URL"].startswith("file://")
    assert argv == state_backend._pulumi_argv("preview")
    _assert_r2_env(kwargs["env"])
    captured = capsys.readouterr()
    assert stack.r2_backend_url(ACCOUNT) in captured.out
    _assert_no_secret_printed(captured)


def test_up_after_migration_applies_the_saved_plan_on_r2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """E1: both the preview and the apply child use the R2 env."""
    _mark_migrated(tmp_path)
    clean = json.dumps({"steps": [{"op": "same", "urn": URN}]})
    runner = QueueRunner([_outputs(), _result(stdout=clean), _result(stdout="ok\n")])
    assert _main("up", runner, tmp_path) == 0
    assert len(runner.calls) == 3
    for _argv, kwargs in runner.calls[1:]:
        _assert_r2_env(kwargs["env"])
    assert runner.calls[2][0][-4:-1] == ["up", "--yes", "--plan"]
    _assert_no_secret_printed(capsys.readouterr())


def test_up_after_migration_refuses_a_destructive_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """E3: the destructive-step refusal holds on the R2 backend."""
    _mark_migrated(tmp_path)
    preview_json = json.dumps({"steps": [{"op": "delete", "urn": URN}]})
    runner = QueueRunner([_outputs(), _result(stdout=preview_json)])
    assert _main("up", runner, tmp_path) == state_backend.EXIT_REFUSED
    assert len(runner.calls) == 2
    captured = capsys.readouterr()
    assert "there is no override" in captured.err
    _assert_no_secret_printed(captured)


def test_preview_after_migration_refuses_unreadable_outputs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """E4: a failed output read refuses without quoting its stdout."""
    _mark_migrated(tmp_path)
    runner = QueueRunner([_result(returncode=1, stdout=json.dumps(OUTPUTS))])
    assert _main("preview", runner, tmp_path) == state_backend.EXIT_REFUSED
    assert len(runner.calls) == 1
    _assert_no_secret_printed(capsys.readouterr())


# --------------------------------------------------------------------- migrate


def _outputs(**overrides: Any) -> Any:
    """Return a successful `stack output --json --show-secrets` fixture."""
    return _result(stdout=json.dumps({**OUTPUTS, **overrides}))


def test_migrate_moves_the_state_into_r2_without_printing_secrets(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Fix 7c: outputs in memory, R2 keys only in the child env, then import."""
    runner = QueueRunner(
        [
            _outputs(),
            _result(stdout=""),
            _result(stdout="Created stack 'state'\n"),
            _result(stdout="Import complete.\n"),
        ]
    )
    assert _main("migrate", runner, tmp_path) == 0
    (out_argv, out_kw), export, init, imported = runner.calls
    assert out_argv == state_backend._pulumi_argv(
        "stack", "output", "--json", "--show-secrets"
    )
    assert out_kw["env"]["PULUMI_BACKEND_URL"].startswith("file://")
    assert "AWS_ACCESS_KEY_ID" not in out_kw["env"]
    assert export[0][-4:-1] == ["stack", "export", "--file"]
    assert export[1]["env"]["PULUMI_BACKEND_URL"].startswith("file://")
    url = stack.r2_backend_url(ACCOUNT)
    assert ".eu.r2." in url
    assert init[0] == state_backend._stack_init_argv("state")
    assert imported[0][-4:] == ["stack", "import", "--file", export[0][-1]]
    for _argv, kwargs in (init, imported):
        env = kwargs["env"]
        assert env["PULUMI_BACKEND_URL"] == url
        assert env["AWS_ACCESS_KEY_ID"] == OUTPUTS["r2AccessKeyId"]
        assert env["AWS_SECRET_ACCESS_KEY"] == OUTPUTS["r2SecretAccessKey"]
        assert env["PULUMI_CONFIG_PASSPHRASE"] == SECRETS["passphrase"]
    marker = tmp_path / "home" / ".pulumi-bootstrap" / "migrated-to-r2"
    assert marker.read_text(encoding="utf-8") == f"{url}\n"
    _assert_no_secret_printed(capsys.readouterr())


def test_migrate_stops_at_the_first_failure_and_keeps_local_state(
    tmp_path: Path,
) -> None:
    """A failed import neither writes the marker nor continues."""
    (tmp_path / "home" / ".pulumi-bootstrap").mkdir(parents=True)
    runner = QueueRunner(
        [_outputs(), _result(), _result(returncode=0), _result(returncode=9)]
    )
    assert _main("migrate", runner, tmp_path) == 9
    assert not (tmp_path / "home" / ".pulumi-bootstrap" / "migrated-to-r2").exists()


@pytest.mark.parametrize(
    ("response", "fragment"),
    [
        (_result(returncode=1, stdout='{"r2AccessKeyId": "x"}'), "exit 1"),
        (_result(stdout="not json fake-r2-secret-access-key"), "not JSON"),
        (_result(stdout="[1, 2]"), "no r2AccessKeyId output"),
        (_outputs(r2SecretAccessKey=""), "no r2SecretAccessKey output"),
        (_outputs(r2AccessKeyId=5), "no r2AccessKeyId output"),
    ],
)
def test_migrate_refuses_unreadable_outputs_without_quoting_them(
    tmp_path: Path,
    response: Any,
    fragment: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed, malformed or incomplete output read never echoes stdout."""
    runner = QueueRunner([response])
    assert _main("migrate", runner, tmp_path) == state_backend.EXIT_REFUSED
    assert len(runner.calls) == 1
    captured = capsys.readouterr()
    assert fragment in captured.err
    assert '"x"' not in captured.err
    _assert_no_secret_printed(captured)


def test_migrate_refuses_without_a_committed_account_id(tmp_path: Path) -> None:
    """No R2 URL is ever built from an empty account id."""
    runner = QueueRunner([_outputs()])
    config = _state_config(tmp_path, account="  ")
    code = _main("migrate", runner, tmp_path, state_config=config)
    assert code == state_backend.EXIT_REFUSED
    assert len(runner.calls) == 1


# ----------------------------------------------------------------- init-stacks


def test_init_stacks_creates_test_and_prod_with_the_ci_passphrase(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Fix 7c: test and prod live on R2, keyed with the CI passphrase."""
    runner = QueueRunner([_outputs(), _result(), _result()])
    assert _main("init-stacks", runner, tmp_path) == 0
    (_out, out_kw), *inits = runner.calls
    assert out_kw["env"]["PULUMI_CONFIG_PASSPHRASE"] == SECRETS["passphrase"]
    assert [argv for argv, _kw in inits] == [
        state_backend._stack_init_argv("test", state_backend.CLUSTERS_DIR),
        state_backend._stack_init_argv("prod", state_backend.CLUSTERS_DIR),
    ]
    for _argv, kwargs in inits:
        env = kwargs["env"]
        assert env["PULUMI_BACKEND_URL"] == stack.r2_backend_url(ACCOUNT)
        assert env["PULUMI_CONFIG_PASSPHRASE"] == OUTPUTS["pulumiConfigPassphrase"]
        assert env["AWS_SECRET_ACCESS_KEY"] == OUTPUTS["r2SecretAccessKey"]
        assert "CLOUDFLARE_API_TOKEN" not in env
    _assert_no_secret_printed(capsys.readouterr())


def test_init_stacks_needs_the_ci_passphrase_output(tmp_path: Path) -> None:
    """Without the CI passphrase output nothing is created."""
    runner = QueueRunner([_outputs(pulumiConfigPassphrase=None)])
    assert _main("init-stacks", runner, tmp_path) == state_backend.EXIT_REFUSED
    assert len(runner.calls) == 1


def test_init_stacks_stops_when_test_fails(tmp_path: Path) -> None:
    """prod is not created when test failed."""
    runner = QueueRunner([_outputs(), _result(returncode=3)])
    assert _main("init-stacks", runner, tmp_path) == 3
    assert len(runner.calls) == 2


# ----------------------------------------------------------------------- main


def test_main_uses_the_default_readers_through_the_runner(tmp_path: Path) -> None:
    """Without injected readers, keyring and gh are called via the runner."""
    runner = QueueRunner(
        [
            _result(stdout="fake-cf-token\n"),
            _result(stdout="fake-gh-token\n"),
            _result(stdout="fake-state-passphrase\n"),
            _result(stdout="ok\n"),
        ]
    )
    code = state_backend.main(["preview"], environ={}, runner=runner, home=tmp_path)
    assert code == 0
    assert runner.calls[0][0][-1] == "cloudflare-bootstrap"
    assert runner.calls[1][0] == ["gh", "auth", "token"]
    assert runner.calls[2][0][-1] == "state-backend-passphrase"
    assert runner.calls[3][1]["env"]["GITHUB_TOKEN"] == "fake-gh-token"


def test_main_refuses_when_a_credential_is_missing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """main() exits EXIT_REFUSED and never calls pulumi when a secret is absent."""
    runner = QueueRunner([_result(returncode=1, stderr="no such secret")])
    code = state_backend.main(["init"], environ={}, runner=runner, home=tmp_path)
    assert code == state_backend.EXIT_REFUSED
    assert len(runner.calls) == 1
    assert "no state-backend passphrase" in capsys.readouterr().err


def test_main_reports_os_errors_as_refusals(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unreadable config file is a refusal, not a traceback."""
    runner = QueueRunner([_outputs()])
    missing = tmp_path / "none.yaml"
    code = _main("migrate", runner, tmp_path, state_config=missing)
    assert code == state_backend.EXIT_REFUSED
    assert "contabo state-backend refused" in capsys.readouterr().err


def test_main_defaults_to_the_process_environment_and_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """environ and home default to os.environ and Path.home()."""
    monkeypatch.setattr(state_backend.Path, "home", lambda: tmp_path)
    monkeypatch.setenv("CONTABO_TEST_MARKER", "1")
    runner = QueueRunner([_result()])
    assert state_backend.main(["init"], runner=runner, readers=_readers()) == 0
    env = runner.calls[0][1]["env"]
    assert env["CONTABO_TEST_MARKER"] == "1"
    assert env["PULUMI_BACKEND_URL"] == f"file://{tmp_path}/.pulumi-bootstrap"


def test_main_requires_a_known_command() -> None:
    """Argparse rejects an unknown or missing subcommand."""
    with pytest.raises(SystemExit) as raised:
        state_backend.main([])
    assert raised.value.code == 2


def test_guard_and_backend_url_are_reused_not_redefined() -> None:
    """The destructive-op set and the R2 URL come from the shared modules."""
    assert state_backend.guard is guard
    assert state_backend.r2_backend_url is stack.r2_backend_url
    assert "delete" in guard.DESTRUCTIVE_OPS


def test_init_stacks_can_create_only_the_missing_stack(tmp_path: Path) -> None:
    """--stack resumes an interrupted first setup without touching the other."""
    runner = QueueRunner([_outputs(), _result()])
    assert _main("init-stacks", runner, tmp_path, extra=("--stack", "prod")) == 0
    (_out, _kw), *inits = runner.calls
    assert [argv for argv, _kw in inits] == [
        state_backend._stack_init_argv("prod", state_backend.CLUSTERS_DIR)
    ]
    with pytest.raises(SystemExit):
        _main("init-stacks", QueueRunner([]), tmp_path, extra=("--stack", "dev"))
