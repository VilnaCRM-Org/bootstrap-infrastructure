"""The only subprocess boundary of the k3d edge harness.

``SubprocessRunner`` executes ``k3d``, ``kubectl`` and ``helm`` only, never
through a shell. ``kubectl`` and ``helm`` argv must start with the harness
kubeconfig and context and may not override them later; they may use only the
subcommands and standalone short flags the harness calls (``--`` passes the
rest to the container only for ``kubectl exec``). ``k3d`` may touch only
the ``edge-spike`` cluster. The child environment is built from an allowlist
(no ``AWS_*`` or other credentials) and points ``KUBECONFIG`` at the temporary
file. ``SignalGuard`` turns SIGTERM and SIGINT into ``RunInterrupted`` so the
caller's ``finally`` cleanup runs, and ignores both while cleanup runs.
"""

from __future__ import annotations

import signal
import subprocess  # nosec B404
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import Any, Protocol

CLUSTER_NAME = "edge-spike"
CONTEXT_NAME = f"k3d-{CLUSTER_NAME}"
ALLOWED_BINARIES = ("k3d", "kubectl", "helm")
K3D_CREATE_FLAGS = (
    "--kubeconfig-update-default=false",
    "--kubeconfig-switch-context=false",
)
# k3d v5.9 parses `[HOST:]PORT|random` and picks a free port for `random`.
K3D_API_PORT = "127.0.0.1:random"
K3D_FORMS = {
    ("version",): False,
    ("cluster", "list"): False,
    ("cluster", "create"): True,
    ("cluster", "delete"): True,
    ("kubeconfig", "get"): True,
}
K3D_EXACT = {
    ("version",): ["k3d", "version"],
    ("cluster", "delete"): ["k3d", "cluster", "delete", CLUSTER_NAME],
    ("kubeconfig", "get"): ["k3d", "kubeconfig", "get", CLUSTER_NAME],
}
OVERRIDE_FLAGS = (
    "--kubeconfig",
    "--context",
    "--kube-context",
    "--server",
    "-s",
    "--cluster",
    "--user",
    "--token",
    "--as",
    "--kube-apiserver",
    # further credential/endpoint overrides of kubectl and helm
    "--as-group",
    "--as-uid",
    "--certificate-authority",
    "--client-certificate",
    "--client-key",
    "--insecure-skip-tls-verify",
    "--tls-server-name",
    "--username",
    "--password",
    "--kube-token",
    "--kube-as-user",
    "--kube-as-group",
    "--kube-ca-file",
    "--kube-insecure-skip-tls-verify",
    "--kube-tls-server-name",
)
# Subcommands and standalone short flags the harness call sites really use.
CLIENT_SUBCOMMANDS = {
    "kubectl": frozenset(
        {"apply", "delete", "exec", "get", "patch", "rollout", "version", "wait"}
    ),
    "helm": frozenset({"pull", "upgrade", "version"}),
}
CLIENT_SHORT_FLAGS = {
    "kubectl": frozenset({"-n", "-o", "-l", "-A", "-f", "-p", "-"}),
    "helm": frozenset(),
}
ENV_ALLOWLIST = frozenset(
    {"PATH", "HOME", "TMPDIR", "LANG", "DOCKER_HOST", "DOCKER_CONFIG"}
)
ENV_PREFIXES = ("LC_", "XDG_")
TIMEOUT_RETURNCODE = 124


class CommandRefused(RuntimeError):
    """An argv outside the allowlist or without the pinned kubeconfig/context."""


class RunInterrupted(RuntimeError):
    """SIGTERM or SIGINT arrived; cleanup must still run."""

    def __init__(self, signum: int) -> None:
        super().__init__(f"interrupted by signal {signum}")
        self.signum = signum


@dataclass(frozen=True)
class Completed:
    """Captured result of one command."""

    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        """True when the command exited 0."""
        return self.returncode == 0


class CommandFailed(RuntimeError):
    """A required command exited non-zero."""

    def __init__(self, completed: Completed) -> None:
        summary = " ".join(completed.argv[:6])
        tail = completed.stderr.strip()[-400:]
        super().__init__(f"command failed ({completed.returncode}): {summary}: {tail}")
        self.completed = completed


class Runner(Protocol):
    """Injectable command runner (a scripted fake in unit tests)."""

    def run(
        self,
        argv: Sequence[str],
        *,
        input_text: str | None = None,
        timeout: float = 300.0,
    ) -> Completed:
        """Run one argv and capture its output."""
        ...


@dataclass(frozen=True)
class KubeTarget:
    """The pinned kubeconfig file and context of the harness cluster."""

    kubeconfig: Path
    context: str = CONTEXT_NAME


def kubectl_argv(target: KubeTarget, *args: str) -> list[str]:
    """kubectl argv pinned to the harness kubeconfig and context."""
    return [
        "kubectl",
        "--kubeconfig",
        str(target.kubeconfig),
        "--context",
        target.context,
        *args,
    ]


def helm_argv(target: KubeTarget, *args: str) -> list[str]:
    """helm argv pinned to the harness kubeconfig and context."""
    return [
        "helm",
        "--kubeconfig",
        str(target.kubeconfig),
        "--kube-context",
        target.context,
        *args,
    ]


def _is_override(arg: str) -> bool:
    """True for a cluster/credential override flag (also the ``=`` form)."""
    return any(arg == flag or arg.startswith(f"{flag}=") for flag in OVERRIDE_FLAGS)


def _subcommand(rest: Sequence[str]) -> str:
    """First argument after any leading ``-n NAMESPACE`` pairs ("" if none)."""
    index = 0
    while list(rest[index : index + 1]) == ["-n"]:
        index += 2
    return rest[index] if index < len(rest) else ""


def _unknown_short_flags(binary: str, rest: Sequence[str]) -> list[str]:
    """Single-dash arguments that are not a standalone used short flag.

    This refuses glued forms such as ``-shttps://x`` or ``-Ashttps://x``.
    """
    allowed = CLIENT_SHORT_FLAGS[binary]
    return [
        arg
        for arg in rest
        if arg.startswith("-") and not arg.startswith("--") and arg not in allowed
    ]


def _validate_prefix(argv: Sequence[str], target: KubeTarget) -> None:
    context_flag = "--context" if argv[0] == "kubectl" else "--kube-context"
    prefix = ["--kubeconfig", str(target.kubeconfig), context_flag, target.context]
    if list(argv[1:5]) != prefix:
        raise CommandRefused(
            f"{argv[0]} argv must start with --kubeconfig {target.kubeconfig} "
            f"{context_flag} {target.context}"
        )


def _validate_kube_client(argv: Sequence[str], target: KubeTarget) -> None:
    _validate_prefix(argv, target)
    binary = argv[0]
    rest = list(argv[5:])
    subcommand = _subcommand(rest)
    # kubectl exec passes everything after `--` to the container command.
    if binary == "kubectl" and subcommand == "exec" and "--" in rest:
        rest = rest[: rest.index("--")]
    overrides = [arg for arg in rest if _is_override(arg)]
    if overrides:
        raise CommandRefused(f"{binary} argv may not override the target: {overrides}")
    unknown = _unknown_short_flags(binary, rest)
    if unknown:
        raise CommandRefused(f"{binary} argv refuses short flags: {unknown}")
    if subcommand not in CLIENT_SUBCOMMANDS[binary]:
        raise CommandRefused(f"{binary} subcommand not allowed: {subcommand!r}")


def _create_extras(argv: Sequence[str]) -> list[str]:
    """``--all`` and every ``--kubeconfig*`` flag besides the pinned two."""
    return [
        arg
        for arg in argv[4:]
        if arg == "--all"
        or (arg.startswith("--kubeconfig") and arg not in K3D_CREATE_FLAGS)
    ]


def _validate_k3d_create(argv: Sequence[str]) -> None:
    if not set(K3D_CREATE_FLAGS) <= set(argv):
        raise CommandRefused(
            "k3d cluster create must not update the default kubeconfig"
        )
    extra = _create_extras(argv)
    if extra:
        raise CommandRefused(f"k3d cluster create refuses {extra}")
    ports = [argv[i + 1] for i in range(len(argv) - 1) if argv[i] == "--api-port"]
    if ports != [K3D_API_PORT]:
        raise CommandRefused(f"k3d cluster create must pin --api-port {K3D_API_PORT}")


def _validate_k3d(argv: Sequence[str]) -> None:
    form = tuple(argv[1:2]) if argv[1:2] == ["version"] else tuple(argv[1:3])
    if form not in K3D_FORMS:
        raise CommandRefused(f"k3d subcommand not allowed: {' '.join(argv[1:3])}")
    if K3D_FORMS[form] and argv[3:4] != [CLUSTER_NAME]:
        raise CommandRefused(f"k3d may only touch the {CLUSTER_NAME} cluster")
    if form in K3D_EXACT and list(argv) != K3D_EXACT[form]:
        raise CommandRefused(f"k3d argv must be exactly {' '.join(K3D_EXACT[form])}")
    if form == ("cluster", "create"):
        _validate_k3d_create(argv)


def validate_argv(argv: Sequence[str], target: KubeTarget) -> None:
    """Refuse anything outside the allowlist or the pinned cluster."""
    if not argv or argv[0] not in ALLOWED_BINARIES:
        raise CommandRefused(f"binary not allowed: {argv[0] if argv else '<empty>'}")
    if argv[0] == "k3d":
        _validate_k3d(argv)
        return
    _validate_kube_client(argv, target)


def allowlisted_env(source: Mapping[str, str]) -> dict[str, str]:
    """Only the allowlisted variables of ``source`` (no AWS_*, GIT_*, tokens)."""
    return {
        key: value
        for key, value in source.items()
        if key in ENV_ALLOWLIST or key.startswith(ENV_PREFIXES)
    }


def child_env(source: Mapping[str, str], target: KubeTarget) -> dict[str, str]:
    """Allowlisted child environment with KUBECONFIG pinned (no AWS_*, tokens)."""
    env = allowlisted_env(source)
    env["KUBECONFIG"] = str(target.kubeconfig)
    return env


Executor = Callable[..., Any]


class SubprocessRunner:
    """Real runner: allowlisted argv, no shell, captured text output."""

    def __init__(
        self,
        target: KubeTarget,
        environ: Mapping[str, str],
        executor: Executor = subprocess.run,
    ) -> None:
        self.target = target
        self._environ = dict(environ)
        self._executor = executor

    def run(
        self,
        argv: Sequence[str],
        *,
        input_text: str | None = None,
        timeout: float = 300.0,
    ) -> Completed:
        """Validate and execute one command."""
        validate_argv(argv, self.target)
        try:
            process = self._executor(  # nosec B603
                list(argv),
                input=input_text,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                shell=False,
                env=child_env(self._environ, self.target),
            )
        except subprocess.TimeoutExpired:
            return Completed(
                tuple(argv), TIMEOUT_RETURNCODE, "", f"timed out after {timeout}s"
            )
        return Completed(
            tuple(argv), process.returncode, process.stdout or "", process.stderr or ""
        )


def raise_interrupt(signum: int, _frame: FrameType | None) -> None:
    """Signal handler: turn SIGTERM/SIGINT into an exception."""
    raise RunInterrupted(signum)


GUARDED_SIGNALS = (signal.SIGTERM, signal.SIGINT)


class SignalGuard:
    """Raise ``RunInterrupted`` on SIGTERM/SIGINT; ``ignore()`` for cleanup.

    On exit the handlers that were active before ``__enter__`` come back, so
    no raising handler is left between the cleanup and the process exit.
    """

    def __init__(self, install: Callable[[int, Any], Any] = signal.signal) -> None:
        self._install = install
        self._previous: dict[int, Any] = {}

    def __enter__(self) -> SignalGuard:
        self._previous = {
            signum: self._install(signum, raise_interrupt) for signum in GUARDED_SIGNALS
        }
        return self

    def ignore(self) -> None:
        """Ignore SIGTERM/SIGINT (teardown and report writing must finish)."""
        for signum in GUARDED_SIGNALS:
            self._install(signum, signal.SIG_IGN)

    def __exit__(self, *_exc: object) -> None:
        for signum, handler in self._previous.items():
            self._install(signum, handler)
