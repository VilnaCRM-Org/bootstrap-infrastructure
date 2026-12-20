"""Helper for the Cloudflare R2 state-backend bootstrap stack (issue 749, FR-14).

The ``make state-backend-*`` targets call this module's subcommands, in this
order on a fresh setup:

* ``init`` creates the bootstrap stack ``state`` on a local ``file://``
  backend under ``~/.pulumi-bootstrap`` with the passphrase secrets provider.
* ``preview`` previews the bootstrap stack on that local backend.
* ``up`` previews with ``--json --save-plan``, refuses any delete, replace or
  discard step (no override), and applies exactly that saved plan with
  ``up --plan``.
* After ``migrate`` (the marker file exists) ``preview`` and ``up`` run the
  same flow against the R2 backend instead: backend URL from the committed
  account id, the bootstrap passphrase, the R2 S3 keys read in memory from the
  stale-but-readable local stack outputs, and the Cloudflare/GitHub tokens.
  They print one line naming the backend URL, never a secret.
* ``migrate`` moves the bootstrap stack into the R2 bucket it created: it
  reads the stack's secret outputs ``r2AccessKeyId``/``r2SecretAccessKey`` in
  memory, exports the local state, creates ``state`` on the R2 backend and
  imports the export there, then marks the local copy as migrated so
  ``preview``/``up`` switch to R2 and ``migrate`` refuses to run again.
* ``init-stacks`` creates the Contabo stacks ``test`` and ``prod`` on the R2
  backend with the passphrase secrets provider, keyed with the CI passphrase
  the bootstrap stack generated (the one CI reads as
  ``PULUMI_CONFIG_PASSPHRASE``); ``--stack test|prod`` creates only that stack,
  to resume an interrupted first setup.

Credentials: the account-owned Cloudflare bootstrap token and the
state-backend passphrase come from the Linux keyring through ``secret-tool
lookup``; a GitHub token comes from ``gh auth token`` (AGENTS.md rule 18). The
GitHub token is NOT read-only: the ``pulumi-github`` provider writes
organization secrets and variables with it, so it needs the ``admin:org``
scope. Every subprocess uses a fixed argv and no shell. No credential, no
passphrase and no stack secret output is ever printed, logged or written to a
file; each is passed only in the environment of the one ``pulumi`` child
process that needs it. The backend is selected per child process with
``PULUMI_BACKEND_URL`` so the owner's global ``pulumi login`` is never changed.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess  # nosec B404 - fixed argv only, shell=False throughout
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import contabo_preapply_guard as guard
import yaml
from contabo_stack import r2_backend_url

DESCRIPTION = "Bootstrap, apply and migrate the Cloudflare R2 state-backend stack."
REPO_ROOT = Path(__file__).resolve().parent.parent
# The only place the project paths are spelled out (mirrors PROJECT_DIR in
# contabo_stack.py).
PROJECT_DIR = REPO_ROOT / "pulumi" / "state-backend"
CLUSTERS_DIR = REPO_ROOT / "pulumi" / "clusters"
STATE_CONFIG = PROJECT_DIR / "Pulumi.state.yaml"
ACCOUNT_ID_KEY = "contabo-state-backend:accountId"
STACK = "state"
BACKEND_STACKS = ("test", "prod")
SECRETS_PROVIDER = "passphrase"
KEYRING_SERVICE = "vilnacrm"
# Keyring ``account`` attributes (entry labels, not values).
KEYRING_ACCOUNT = "cloudflare-bootstrap"
STATE_KEYRING_ACCOUNT = "state-backend-passphrase"
LOCAL_BACKEND_DIRNAME = ".pulumi-bootstrap"
MIGRATED_MARKER = "migrated-to-r2"
# (child env name, stack output name) of the R2 S3 keys; the values are
# secret stack outputs of pulumi/state-backend, read in memory only.
R2_OUTPUTS = (
    ("AWS_ACCESS_KEY_ID", "r2AccessKeyId"),
    ("AWS_SECRET_ACCESS_KEY", "r2SecretAccessKey"),
)
# Output name of the CI stacks' passphrase (the value is a secret output).
CI_KEY_OUTPUT = "pulumiConfigPassphrase"
# Removed from every child environment so an ambient value can never
# override the passphrase or backend this helper sets.
AMBIENT_OVERRIDES = ("PULUMI_CONFIG_PASSPHRASE_FILE",)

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


# ------------------------------------------------------------------ credentials


def _keyring_lookup(runner: SubprocessRunner, account: str, label: str) -> str:
    """Read one value from the Linux keyring; name only the missing entry."""
    result = _run(
        runner,
        ["secret-tool", "lookup", "service", KEYRING_SERVICE, "account", account],
    )
    value = result.stdout.strip() if result.returncode == 0 else ""
    if not value:
        raise StateBackendError(
            f"no {label} in the keyring; run "
            f'`secret-tool store --label="VilnaCRM {label}" '
            f"service {KEYRING_SERVICE} account {account}` first"
        )
    return value


def read_cloudflare_token(runner: SubprocessRunner) -> str:
    """Read the account-owned Cloudflare bootstrap API token from the keyring."""
    return _keyring_lookup(runner, KEYRING_ACCOUNT, "Cloudflare bootstrap token")


def read_state_passphrase(runner: SubprocessRunner) -> str:
    """Read the bootstrap stack's passphrase-provider secret from the keyring."""
    return _keyring_lookup(runner, STATE_KEYRING_ACCOUNT, "state-backend passphrase")


def read_github_token(runner: SubprocessRunner) -> str:
    """Read the GitHub token the ``pulumi-github`` provider writes org secrets with.

    It needs the ``admin:org`` scope: the bootstrap stack creates and updates
    organization Actions secrets and variables.
    """
    result = _run(runner, ["gh", "auth", "token"])
    token = result.stdout.strip() if result.returncode == 0 else ""
    if not token:
        raise StateBackendError(
            "`gh auth token` returned no token; run `gh auth login --scopes admin:org`"
        )
    return token


@dataclass(frozen=True)
class TokenReaders:
    """Injectable credential readers; tests replace them with fakes."""

    cloudflare: Callable[[SubprocessRunner], str] = read_cloudflare_token
    github: Callable[[SubprocessRunner], str] = read_github_token
    passphrase: Callable[[SubprocessRunner], str] = read_state_passphrase


@dataclass(frozen=True)
class Context:
    """Process inputs shared by the subcommands; all injectable for tests."""

    runner: SubprocessRunner
    environ: Mapping[str, str]
    readers: TokenReaders
    home: Path
    state_config: Path = STATE_CONFIG
    stack: str | None = None

    @property
    def local_dir(self) -> Path:
        """Return the directory of the local bootstrap backend."""
        return self.home / LOCAL_BACKEND_DIRNAME

    @property
    def local_url(self) -> str:
        """Return the ``file://`` login URL of the local bootstrap backend."""
        return f"file://{self.local_dir}"

    @property
    def marker(self) -> Path:
        """Return the file that records a completed migration to R2."""
        return self.local_dir / MIGRATED_MARKER


def _child_env(
    environ: Mapping[str, str], backend_url: str, passphrase: str, **extra: str
) -> dict[str, str]:
    """Return a copy of the environment for one pulumi child; never logged."""
    env = {key: value for key, value in environ.items() if key not in AMBIENT_OVERRIDES}
    env.update(
        {
            "PULUMI_BACKEND_URL": backend_url,
            "PULUMI_CONFIG_PASSPHRASE": passphrase,
            **extra,
        }
    )
    return env


def _pulumi_argv(
    *extra: str, project: Path = PROJECT_DIR, stack: str | None = STACK
) -> list[str]:
    """Return the fixed ``pulumi -C <project> --non-interactive [--stack]`` argv."""
    argv = ["pulumi", "-C", str(project), "--non-interactive"]
    if stack is not None:
        argv += ["--stack", stack]
    return [*argv, *extra]


def _stack_init_argv(name: str, project: Path = PROJECT_DIR) -> list[str]:
    """Return ``pulumi stack init <name> --secrets-provider passphrase``."""
    return _pulumi_argv(
        "stack",
        "init",
        name,
        "--secrets-provider",
        SECRETS_PROVIDER,
        project=project,
        stack=None,
    )


def _print_result(result: Any) -> None:
    """Echo a subprocess result; never used for secret-bearing output."""
    if result.stdout:
        print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
    if result.stderr:
        print(
            result.stderr,
            end="" if result.stderr.endswith("\n") else "\n",
            file=sys.stderr,
        )


def _run_sequence(
    runner: SubprocessRunner, steps: Sequence[tuple[list[str], dict[str, str]]]
) -> int:
    """Run pulumi steps in order; stop at the first failure."""
    for argv, env in steps:
        result = _run(runner, argv, env=env)
        _print_result(result)
        if result.returncode != 0:
            return int(result.returncode)
    return EXIT_OK


def read_account_id(path: Path) -> str:
    """Return the committed Cloudflare account id of the bootstrap stack."""
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    config = document.get("config") if isinstance(document, Mapping) else None
    value = config.get(ACCOUNT_ID_KEY) if isinstance(config, Mapping) else None
    if not isinstance(value, str) or not value.strip():
        raise StateBackendError(f"{path.name} has no {ACCOUNT_ID_KEY}")
    return value.strip()


def _read_stack_outputs(
    context: Context, passphrase: str, keys: Sequence[str]
) -> dict[str, str]:
    """Read secret outputs of the local bootstrap stack in memory only.

    The child's stdout holds secret values: it is parsed, never printed, and
    no error message quotes it.
    """
    env = _child_env(context.environ, context.local_url, passphrase)
    argv = _pulumi_argv("stack", "output", "--json", "--show-secrets")
    result = _run(context.runner, argv, env=env)
    if result.returncode != 0:
        raise StateBackendError(
            "could not read the bootstrap stack outputs from the local backend "
            f"(exit {result.returncode}); its output is not shown because it "
            "may hold secret values"
        )
    try:
        outputs = json.loads(result.stdout)
    except ValueError:
        raise StateBackendError(
            "the bootstrap stack outputs are not JSON; not shown"
        ) from None
    values: dict[str, str] = {}
    for key in keys:
        value = outputs.get(key) if isinstance(outputs, Mapping) else None
        if not isinstance(value, str) or not value:
            raise StateBackendError(
                f"the bootstrap stack has no {key} output; run "
                "`make state-backend-up` with the current program first"
            )
        values[key] = value
    return values


def _refuse_if_migrated(context: Context) -> None:
    """Refuse to touch the local bootstrap state once it was moved to R2."""
    if context.marker.exists():
        raise StateBackendError(
            f"the bootstrap stack was migrated to R2 ({context.marker} exists); "
            "the local state is stale and is never previewed, applied or "
            "migrated again (see docs/state-backend.md)"
        )


# ----------------------------------------------------------- destructive check


def destructive_findings(preview_json: str) -> list[str]:
    """Return one line per preview step that deletes, replaces or discards."""
    document = json.loads(preview_json)
    findings = []
    for step in guard.preview_steps(document):
        if step.get("op") in guard.DESTRUCTIVE_OPS:
            findings.append(f"{guard.step_urn(step)} plans {step.get('op')}")
    return findings


# ------------------------------------------------------------ command bodies


def _bootstrap_env(context: Context) -> dict[str, str]:
    """Return the env with every bootstrap credential for preview and up.

    On the local backend until the migration marker exists; afterwards on the
    R2 backend, with its S3 keys read in memory from the local stack outputs.
    """
    tokens = {
        "CLOUDFLARE_API_TOKEN": context.readers.cloudflare(context.runner),
        "GITHUB_TOKEN": context.readers.github(context.runner),
    }
    passphrase = context.readers.passphrase(context.runner)
    if not context.marker.exists():
        return _child_env(context.environ, context.local_url, passphrase, **tokens)
    outputs = _read_stack_outputs(context, passphrase, _r2_output_names())
    backend_url, env = _r2_env(context, passphrase, outputs, **tokens)
    print(f"using the R2 backend {backend_url} for these child processes only")
    return env


def _run_init_command(context: Context) -> int:
    """Create the ``state`` stack on the local backend (passphrase provider)."""
    passphrase = context.readers.passphrase(context.runner)
    context.local_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    env = _child_env(context.environ, context.local_url, passphrase)
    return _run_sequence(context.runner, [(_stack_init_argv(STACK), env)])


def _run_preview_command(context: Context) -> int:
    """Run a human-readable preview (local backend, or R2 once migrated)."""
    env = _bootstrap_env(context)
    return _run_sequence(context.runner, [(_pulumi_argv("preview"), env)])


def _run_up_command(context: Context) -> int:
    """Save the guarded preview's plan; refuse destroy/replace; apply that plan."""
    env = _bootstrap_env(context)
    runner = context.runner
    with tempfile.TemporaryDirectory(prefix="state-backend-plan-") as staging:
        plan = str(Path(staging) / "plan.json")
        argv = _pulumi_argv("preview", "--json", "--save-plan", plan)
        preview = _run(runner, argv, env=env)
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
        apply = _pulumi_argv("up", "--yes", "--plan", plan)
        return _run_sequence(runner, [(apply, env)])


def _r2_env(
    context: Context,
    passphrase: str,
    outputs: Mapping[str, str],
    **extra: str,
) -> tuple[str, dict[str, str]]:
    """Return the R2 backend URL and a child env with the R2 S3 keys."""
    backend_url = r2_backend_url(read_account_id(context.state_config))
    keys = {name: outputs[output] for name, output in R2_OUTPUTS}
    env = _child_env(context.environ, backend_url, passphrase, **keys, **extra)
    return backend_url, env


def _r2_output_names() -> tuple[str, ...]:
    """Return the stack output names of the two R2 S3 keys."""
    return tuple(output for _name, output in R2_OUTPUTS)


def _run_migrate_command(context: Context) -> int:
    """Export the local ``state`` stack and import it into the R2 backend."""
    _refuse_if_migrated(context)
    passphrase = context.readers.passphrase(context.runner)
    outputs = _read_stack_outputs(context, passphrase, _r2_output_names())
    backend_url, r2_env = _r2_env(context, passphrase, outputs)
    print(f"using the R2 backend {backend_url} for these child processes only")
    local_env = _child_env(context.environ, context.local_url, passphrase)
    with tempfile.TemporaryDirectory(prefix="state-backend-export-") as staging:
        export = str(Path(staging) / "state.json")
        code = _run_sequence(
            context.runner,
            [
                (_pulumi_argv("stack", "export", "--file", export), local_env),
                (_stack_init_argv(STACK), r2_env),
                (_pulumi_argv("stack", "import", "--file", export), r2_env),
            ],
        )
    if code == EXIT_OK:
        context.local_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        context.marker.write_text(f"{backend_url}\n", encoding="utf-8")
        print(f"migrated; {context.marker} now blocks the stale local state")
    return code


def _run_init_stacks_command(context: Context) -> int:
    """Create the Contabo stacks ``test`` and ``prod`` on the R2 backend."""
    passphrase = context.readers.passphrase(context.runner)
    keys = (*_r2_output_names(), CI_KEY_OUTPUT)
    outputs = _read_stack_outputs(context, passphrase, keys)
    # test/prod are encrypted with the CI passphrase, never the bootstrap one.
    _url, env = _r2_env(context, outputs[CI_KEY_OUTPUT], outputs)
    names = BACKEND_STACKS if context.stack is None else (context.stack,)
    steps = [(_stack_init_argv(name, CLUSTERS_DIR), env) for name in names]
    return _run_sequence(context.runner, steps)


COMMANDS: dict[str, Callable[[Context], int]] = {
    "init": _run_init_command,
    "preview": _run_preview_command,
    "up": _run_up_command,
    "migrate": _run_migrate_command,
    "init-stacks": _run_init_stacks_command,
}


def _build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser; only init-stacks takes an option (--stack)."""
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="create the state stack on the local backend")
    commands.add_parser("preview", help="preview the state-backend stack")
    commands.add_parser("up", help="refuse any destroy/replace, else apply the plan")
    commands.add_parser("migrate", help="move the state stack into the R2 bucket")
    init_stacks = commands.add_parser(
        "init-stacks", help="create test and prod on the R2 backend"
    )
    init_stacks.add_argument(
        "--stack",
        choices=BACKEND_STACKS,
        help="create only this stack (resume an interrupted first setup)",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    runner: SubprocessRunner = subprocess.run,
    readers: TokenReaders | None = None,
    home: Path | None = None,
    state_config: Path = STATE_CONFIG,
) -> int:
    """Run one subcommand; credentials and paths are injectable for tests."""
    args = _build_parser().parse_args(argv)
    context = Context(
        runner=runner,
        environ=dict(os.environ if environ is None else environ),
        readers=readers or TokenReaders(),
        home=Path.home() if home is None else home,
        state_config=state_config,
        stack=getattr(args, "stack", None),
    )
    try:
        return COMMANDS[args.command](context)
    except (StateBackendError, OSError) as error:
        print(f"contabo state-backend refused: {error}", file=sys.stderr)
        return EXIT_REFUSED


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
