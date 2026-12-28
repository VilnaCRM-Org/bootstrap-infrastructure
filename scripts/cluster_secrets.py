"""Owner-run helper for the cluster bootstrap secrets (issues 385 and 390).

Subcommands: ``generate`` creates the k3s token, one WireGuard keypair per node
and the Sealed Secrets key pair of one stack and stores them as secrets of the
GitHub Environment ``contabo-<env>``; ``argocd`` stores the owner-provided
Argo CD GitHub App values; ``check`` compares secret names, scope and
environment reviewers (drawn only from Kravalg and dmytrocraft) with
``pulumi/clusters/cluster-secrets.json``;
``verify-escrow`` decrypts the offline sealing-key copy in memory;
``fingerprint`` prints the SHA-256 of a certificate's DER bytes.

Secret hygiene: every value is built in memory and passed to ``gh secret set``
only through stdin (``input=``). It never appears in argv, stdout, stderr, a
log, an exception or a repository file. The sealing key and certificate are
also written once, as one passphrase-protected PKCS#12 bundle (PBES2, PBKDF2
with ``KDF_ROUNDS`` iterations), to an owner-given escrow directory outside any
git work tree, and re-read before any secret is stored. Every subprocess uses a
fixed argv and no shell; error messages carry only the command and exit code.
"""

from __future__ import annotations

import argparse
import getpass
import re
import secrets
import subprocess  # nosec B404 - fixed argv only, shell=False throughout
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from _cluster_secrets_contract import (
    CLUSTERS_DIR,
    FINGERPRINT_KEY,
    NODES_KEY,
    bootstrap_names,
    env_names,
    load_contract,
    node_names,
    stack_config,
    stack_fingerprint,
    wg_name,
)
from _cluster_secrets_errors import (
    EXIT_FAILED,
    EXIT_OK,
    ClusterSecretsError,
    Prompt,
    Runner,
    UsageError,
)
from _cluster_secrets_github import (
    Gh,
    environment_findings,
    existing,
    scope_findings,
)
from _cluster_secrets_keys import (
    ESCROW_SUFFIX,
    cert_pem,
    escrow_dir,
    escrow_path,
    fingerprint,
    key_pem,
    new_sealing,
    new_wireguard,
    open_escrow,
    read_app_key,
    read_passphrase,
    write_escrow,
)
from _cluster_secrets_store import (
    SEALING_NAMES,
    Item,
    labels_of,
    select_items,
    store,
)
from cryptography import x509

DESCRIPTION = "Generate, store, check and escrow the cluster bootstrap secrets."
DEFAULT_REPO = "VilnaCRM-Org/bootstrap-infrastructure"
JOIN_NAME = "K3S_CLUSTER_TOKEN"
SEALING_KEY, SEALING_CERT = SEALING_NAMES
SEALING = "sealing"
ARGOCD = "argocd"
ARGOCD_NAMES = (
    "ARGOCD_GITHUB_APP_ID",
    "ARGOCD_GITHUB_APP_INSTALLATION_ID",
    "ARGOCD_GITHUB_APP_PRIVATE_KEY",
)
ROTATE_ITEM = re.compile(r"\w+", re.ASCII)


@dataclass(frozen=True)
class Context:
    """Injectable collaborators; tests replace them with fakes."""

    repo: str
    runner: Runner
    prompt: Prompt
    clusters_dir: Path


def _env_name(contract: dict[str, Any], env: str) -> str:
    return str(contract["environments"][env]["github_environment"])


def _snippet(config_pubs: dict[str, str], digest: str | None) -> list[str]:
    lines = ["Stack config lines to commit through a PR:"]
    if digest:
        lines.append(f"  {FINGERPRINT_KEY}: {digest}")
    if config_pubs:
        lines.append(f"  {NODES_KEY}:  # add to the existing entry of each node")
        for node, public in config_pubs.items():
            lines += [f"    - name: {node}", f"      wireguardPublicKey: {public}"]
    return lines


def generate_items(nodes: Sequence[str]) -> list[Item]:
    """Items in storage order; the sealing pair is last and consecutive."""
    wg = [Item(wg_name(n), (wg_name(n),)) for n in nodes]
    token = Item(JOIN_NAME, (JOIN_NAME,))
    return [token, *wg, Item(SEALING, (SEALING_KEY, SEALING_CERT))]


def build_values(
    env: str,
    chosen: Sequence[Item],
    nodes: Sequence[str],
    escrow: tuple[Path, str] | None,
) -> tuple[dict[str, str], dict[str, str], str | None, list[Path]]:
    """Build every value in memory; write and verify escrow before returning."""
    values: dict[str, str] = {}
    publics: dict[str, str] = {}
    digest: str | None = None
    written: list[Path] = []
    labels = {item.label for item in chosen}
    if JOIN_NAME in labels:
        values[JOIN_NAME] = secrets.token_hex(32)
    for node in nodes:
        if wg_name(node) in labels:
            values[wg_name(node)], publics[node] = new_wireguard()
    if escrow is not None:
        key, cert = new_sealing()
        digest = fingerprint(cert)
        path = escrow_path(escrow[0], env, digest)
        write_escrow(path, env, key, cert, escrow[1])
        written = [path]
        values[SEALING_KEY], values[SEALING_CERT] = key_pem(key), cert_pem(cert)
    return values, publics, digest, written


def cmd_generate(ctx: Context, args: argparse.Namespace) -> int:
    """Generate and store the stack's secrets; print only public values."""
    contract = load_contract(ctx.clusters_dir)
    config = stack_config(ctx.clusters_dir, contract, args.environment)
    nodes = node_names(config)
    required = env_names(contract, args.environment)
    if not nodes or not {wg_name(n) for n in nodes} <= required:
        raise UsageError("the stack nodes do not match the contract; update both")
    gh, env = Gh(ctx.runner, ctx.repo), _env_name(contract, args.environment)
    chosen = select_items(generate_items(nodes), existing(gh, env), args.rotate or [])
    escrow = None
    if any(item.label == SEALING for item in chosen):
        escrow = (
            escrow_dir(args.escrow_dir),
            read_passphrase(ctx.prompt, confirm=True),
        )
    values, publics, digest, written = build_values(
        args.environment, chosen, nodes, escrow
    )
    done = store(gh, env, values, written, labels_of(chosen))
    print(f"Set in {env}: {', '.join(done)}")
    for path in written:
        print(f"Escrow bundle (keep two offline copies in two places): {path}")
    print("\n".join(_snippet(publics, digest)))
    return EXIT_OK


def cmd_argocd(ctx: Context, args: argparse.Namespace) -> int:
    """Validate and store the three Argo CD GitHub App secrets."""
    for label, value in (
        ("app-id", args.app_id),
        ("installation-id", args.installation_id),
    ):
        if not value.isascii() or not value.isdigit():
            raise UsageError(f"--{label} must be digits")
    private = read_app_key(args.private_key_file)
    contract = load_contract(ctx.clusters_dir)
    gh, env = Gh(ctx.runner, ctx.repo), _env_name(contract, args.environment)
    item = Item(ARGOCD, ARGOCD_NAMES)
    select_items([item], existing(gh, env), args.rotate or [])
    values = dict(zip(ARGOCD_NAMES, (args.app_id, args.installation_id, private)))
    print(f"Set in {env}: {', '.join(store(gh, env, values, (), labels_of([item])))}")
    return EXIT_OK


def cmd_check(ctx: Context, args: argparse.Namespace) -> int:
    """Names-only check of the environments against the contract."""
    contract = load_contract(ctx.clusters_dir)
    gh = Gh(ctx.runner, ctx.repo)
    envs = (
        list(contract["environments"])
        if args.environment == "all"
        else [args.environment]
    )
    findings = scope_findings(gh, bootstrap_names(contract))
    for env in envs:
        findings += environment_findings(
            gh, _env_name(contract, env), env_names(contract, env)
        )
    if findings:
        print("\n".join(f"FAIL {finding}" for finding in findings))
        return EXIT_FAILED
    print(f"OK {', '.join(envs)}: names, scope and reviewers match the contract")
    return EXIT_OK


def cmd_verify_escrow(ctx: Context, args: argparse.Namespace) -> int:
    """Decrypt every escrow bundle of the environment and compare with the stack."""
    contract = load_contract(ctx.clusters_dir)
    committed = stack_fingerprint(
        stack_config(ctx.clusters_dir, contract, args.environment)
    )
    bundles = sorted(
        escrow_dir(args.escrow_dir).glob(f"sealing-{args.environment}-*{ESCROW_SUFFIX}")
    )
    if not bundles:
        raise ClusterSecretsError(f"no escrow bundle for {args.environment} found")
    passphrase = read_passphrase(ctx.prompt, confirm=False)
    digests = []
    for bundle in bundles:
        try:
            digests.append(open_escrow(bundle, passphrase))
        except ClusterSecretsError:
            print(f"{bundle.name}: cannot open (wrong passphrase or file)")
        else:
            print(f"{bundle.name}: fingerprint {digests[-1]}")
    if committed is None:
        raise ClusterSecretsError("sealingCertSha256 is not yet committed")
    if committed not in digests:
        raise ClusterSecretsError("no escrow fingerprint matches sealingCertSha256")
    print("OK: an escrow copy matches sealingCertSha256")
    return EXIT_OK


def cmd_fingerprint(ctx: Context, args: argparse.Namespace) -> int:
    """Print the SHA-256 of a certificate's DER bytes."""
    try:
        cert = x509.load_pem_x509_certificate(Path(args.cert_file).read_bytes())
    except (ValueError, OSError) as error:
        raise UsageError(
            f"{args.cert_file} is not a readable PEM certificate"
        ) from error
    print(fingerprint(cert))
    return EXIT_OK


COMMANDS: dict[str, Callable[[Context, argparse.Namespace], int]] = {
    "generate": cmd_generate,
    "argocd": cmd_argocd,
    "check": cmd_check,
    "verify-escrow": cmd_verify_escrow,
    "fingerprint": cmd_fingerprint,
}


def _rotate_item(value: str) -> str:
    if not ROTATE_ITEM.fullmatch(value):
        raise argparse.ArgumentTypeError(f"{value!r} must match \\w+")
    return value


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("--repo", default=DEFAULT_REPO)
    sub = parser.add_subparsers(dest="command", required=True)
    envs = ("test", "prod")

    def add(name: str, choices: Sequence[str] = envs) -> argparse.ArgumentParser:
        child = sub.add_parser(name)
        if name != "fingerprint":
            child.add_argument("--environment", required=True, choices=choices)
        return child

    rotate = {
        "nargs": "+",
        "action": "extend",
        "metavar": "ITEM",
        "type": _rotate_item,
    }
    gen = add("generate")
    gen.add_argument("--escrow-dir", required=True)
    gen.add_argument("--rotate", **rotate)
    arg = add("argocd")
    arg.add_argument("--app-id", required=True)
    arg.add_argument("--installation-id", required=True)
    arg.add_argument("--private-key-file", required=True)
    arg.add_argument("--rotate", **rotate)
    add("check", (*envs, "all"))
    add("verify-escrow").add_argument("--escrow-dir", required=True)
    add("fingerprint").add_argument("--cert-file", required=True)
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: Runner = subprocess.run,
    prompt: Prompt = getpass.getpass,
    clusters_dir: Path = CLUSTERS_DIR,
) -> int:
    """Run one subcommand; collaborators are injectable for tests."""
    args = _build_parser().parse_args(argv)
    ctx = Context(args.repo, runner, prompt, clusters_dir)
    try:
        return COMMANDS[args.command](ctx, args)
    except ClusterSecretsError as error:
        print(f"cluster-secrets refused: {error}", file=sys.stderr)
        return error.code


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
