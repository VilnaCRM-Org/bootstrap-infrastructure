"""Owner-run helper for the cluster bootstrap secrets (issues 385 and 390).

Subcommands: ``generate`` creates the k3s token, one WireGuard keypair per node
and the Sealed Secrets key pair of one stack and stores them as secrets of the
GitHub Environment ``contabo-<env>``; ``argocd`` stores the owner-provided
Argo CD GitHub App values; ``check`` compares secret names, scope and
environment protection with ``pulumi/clusters/cluster-secrets.json``;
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
import base64
import datetime
import getpass
import hashlib
import json
import os
import re
import secrets
import subprocess  # nosec B404 - fixed argv only, shell=False throughout
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa, x25519
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

DESCRIPTION = "Generate, store, check and escrow the cluster bootstrap secrets."
DEFAULT_REPO = "VilnaCRM-Org/bootstrap-infrastructure"
REPO_ROOT = Path(__file__).resolve().parent.parent
CLUSTERS_DIR = REPO_ROOT / "pulumi" / "clusters"
CONTRACT_NAME = "cluster-secrets.json"
WG_PREFIX = "CONTABO_WG_PRIVATE_KEY_"
JOIN_NAME = "K3S_CLUSTER_TOKEN"
SEALING_NAMES = (
    "K3S_SEALING_KEY_PEM",
    "K3S_SEALING_CERT_PEM",
)
SEALING_KEY, SEALING_CERT = SEALING_NAMES
SEALING = "sealing"
ARGOCD = "argocd"
ARGOCD_NAMES = (
    "ARGOCD_GITHUB_APP_ID",
    "ARGOCD_GITHUB_APP_INSTALLATION_ID",
    "ARGOCD_GITHUB_APP_PRIVATE_KEY",
)
RSA_BITS = 4096
CERT_DAYS = 3650
MIN_PASSPHRASE = 16
KDF_ROUNDS = 600000
ESCROW_SUFFIX = ".p12"
ROTATE_ITEM = re.compile(r"[A-Za-z0-9_]+")
PLACEHOLDER = "REPLACE_WITH_"
SCOPES = ("environment", "organization")
SOURCES = ("generated", "owner", "r2-etcd-key", "state-backend")
FINGERPRINT_KEY = "contabo-clusters:sealingKeyFingerprint"
NODES_KEY = "contabo-clusters:nodes"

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


@dataclass(frozen=True)
class Item:
    """One generated unit; ``names`` are stored consecutively, in order."""

    label: str
    names: tuple[str, ...]


@dataclass(frozen=True)
class Context:
    """Injectable collaborators; tests replace them with fakes."""

    repo: str
    runner: Runner
    prompt: Prompt
    clusters_dir: Path


# ---------------------------------------------------------------- contract


def load_contract(clusters_dir: Path = CLUSTERS_DIR) -> dict[str, Any]:
    """Load and shape-check the secret contract (names and scope only)."""
    data = json.loads((clusters_dir / CONTRACT_NAME).read_text(encoding="utf-8"))
    for row in data["secrets"]:
        if row["scope"] not in SCOPES or row["source"] not in SOURCES:
            raise UsageError(f"contract row {row['name']} has an invalid scope/source")
    return data


def env_names(contract: dict[str, Any], env: str) -> set[str]:
    """Names the environment of ``env`` must hold."""
    return {
        row["name"]
        for row in contract["secrets"]
        if row["scope"] == "environment" and env in row["environments"]
    }


def bootstrap_names(contract: dict[str, Any]) -> set[str]:
    """Every environment-scoped name; none may exist at repo or org level."""
    return {r["name"] for r in contract["secrets"] if r["scope"] == "environment"}


def stack_config(clusters_dir: Path, contract: dict[str, Any], env: str) -> dict:
    """Read the ``config`` mapping of the stack file of ``env``."""
    path = clusters_dir / contract["environments"][env]["stack_file"]
    return yaml.safe_load(path.read_text(encoding="utf-8"))["config"]


def node_names(config: dict[str, Any]) -> list[str]:
    """Node names of a stack config."""
    return [node["name"] for node in config.get(NODES_KEY, [])]


def wg_name(node: str) -> str:
    """Environment secret name of a node's WireGuard private key."""
    return WG_PREFIX + node.upper().replace("-", "_")


def stack_fingerprint(config: dict[str, Any]) -> str | None:
    """Committed sealing fingerprint, or None when absent or a placeholder."""
    value = config.get(FINGERPRINT_KEY)
    if not isinstance(value, str) or value.startswith(PLACEHOLDER):
        return None
    return value


# --------------------------------------------------------------------- gh


class Gh:
    """Fixed-argv ``gh`` calls; values travel only through stdin."""

    def __init__(self, runner: Runner, repo: str) -> None:
        """Bind the injected runner and the repository slug."""
        self.runner = runner
        self.repo = repo

    def _run(self, argv: Sequence[str], stdin: str | None = None) -> str:
        done = self.runner(
            ["gh", *argv],
            shell=False,
            check=False,
            capture_output=True,
            text=True,
            input=stdin,
        )
        if done.returncode != 0:
            raise ClusterSecretsError(f"`gh {argv[0]}` failed (exit {done.returncode})")
        return str(done.stdout)

    def lines(self, path: str, jq: str) -> list[str]:
        """Return the jq output lines of a paginated API read."""
        out = self._run(["api", path, "--paginate", "--jq", jq])
        return [line for line in out.splitlines() if line]

    def secret_names(self, path: str) -> set[str]:
        """Return secret names (never values) listed at ``path``."""
        return set(self.lines(path, ".secrets[].name"))

    def meta(self, path: str) -> dict[str, Any]:
        """Return the JSON metadata at ``path``."""
        try:
            data = json.loads(self._run(["api", path]))
        except json.JSONDecodeError as error:
            raise ClusterSecretsError("`gh api` returned invalid JSON") from error
        if not isinstance(data, dict):
            raise ClusterSecretsError("`gh api` returned an unexpected shape")
        return data

    def set_secret(self, env: str, name: str, value: str) -> None:
        """Store one environment secret; the value is stdin only."""
        self._run(
            ["secret", "set", name, "--env", env, "--repo", self.repo], stdin=value
        )


# ------------------------------------------------------------ key material


def fingerprint(cert: x509.Certificate) -> str:
    """Lowercase hex SHA-256 of the certificate DER bytes."""
    der = cert.public_bytes(serialization.Encoding.DER)
    return hashlib.sha256(der).hexdigest()


def new_wireguard() -> tuple[str, str]:
    """Return (private, public) as canonical standard base64 of 32 bytes."""
    key = x25519.X25519PrivateKey.generate()
    raw = serialization.Encoding.Raw
    private = key.private_bytes(
        raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    public = key.public_key().public_bytes(raw, serialization.PublicFormat.Raw)
    return (
        base64.b64encode(private).decode("ascii"),
        base64.b64encode(public).decode("ascii"),
    )


def new_sealing() -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    """Return an RSA key and its self-signed Sealed Secrets certificate."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=RSA_BITS)
    name = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, "sealed-secret"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "sealed-secret"),
        ]
    )
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=CERT_DAYS))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
        .sign(key, hashes.SHA256())
    )
    return key, cert


def key_pem(key: rsa.RSAPrivateKey) -> str:
    """Unencrypted PKCS#8 PEM text, for the GitHub secret value only."""
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return pem.decode("ascii")


def cert_pem(cert: x509.Certificate) -> str:
    """PEM text of a certificate."""
    return cert.public_bytes(serialization.Encoding.PEM).decode("ascii")


def _public_der(public: Any) -> bytes:
    return public.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )


def open_escrow(bundle: Path, passphrase: str) -> str:
    """Decrypt a PKCS#12 bundle in memory; match key and certificate; return SHA-256."""
    try:
        key, cert, _ = pkcs12.load_key_and_certificates(
            bundle.read_bytes(), passphrase.encode()
        )
    except (ValueError, TypeError, OSError) as error:
        raise ClusterSecretsError(
            f"cannot open the escrow bundle {bundle.name} (wrong passphrase or file)"
        ) from error
    if key is None or cert is None:
        raise ClusterSecretsError(f"{bundle.name} lacks a key or a certificate")
    if _public_der(key.public_key()) != _public_der(cert.public_key()):
        raise ClusterSecretsError(f"{bundle.name} key does not match its certificate")
    return fingerprint(cert)


def seal_bundle(
    env: str, key: rsa.RSAPrivateKey, cert: x509.Certificate, passphrase: str
) -> bytes:
    """Serialize key and certificate as one PKCS#12 bundle (PBES2, PBKDF2-SHA256)."""
    encryption = (
        serialization.PrivateFormat.PKCS12.encryption_builder()
        .kdf_rounds(KDF_ROUNDS)
        .key_cert_algorithm(pkcs12.PBES.PBESv2SHA256AndAES256CBC)
        .hmac_hash(hashes.SHA256())
        .build(passphrase.encode())
    )
    return pkcs12.serialize_key_and_certificates(
        f"sealed-secrets-{env}".encode(), key, cert, None, encryption
    )


# ------------------------------------------------------------------ escrow


def escrow_dir(value: str) -> Path:
    """Resolve the escrow directory: private, owned, and outside every git work tree."""
    try:
        path = Path(value).resolve(strict=True)
    except OSError as error:
        raise UsageError(f"escrow directory {value} does not exist") from error
    if not path.is_dir():
        raise UsageError(f"escrow path {path} is not a directory")
    if path == REPO_ROOT or REPO_ROOT in path.parents:
        raise UsageError(f"escrow directory {path} must be outside the repository")
    if any((parent / ".git").exists() for parent in (path, *path.parents)):
        raise UsageError(f"escrow directory {path} must be outside any git work tree")
    info = path.stat()
    if info.st_uid != os.getuid():
        raise UsageError(f"escrow directory {path} must be owned by the current user")
    if info.st_mode & 0o022:
        raise UsageError(f"escrow directory {path} must not be group/world-writable")
    return path


def read_passphrase(prompt: Prompt, confirm: bool) -> str:
    """Prompt for the escrow passphrase (twice when creating it)."""
    first = prompt("Escrow passphrase: ")
    if not confirm:
        return first
    if len(first) < MIN_PASSPHRASE:
        raise UsageError(f"the passphrase needs at least {MIN_PASSPHRASE} characters")
    if prompt("Repeat the passphrase: ") != first:
        raise UsageError("the two passphrases differ")
    return first


def escrow_path(directory: Path, env: str, digest: str) -> Path:
    """PKCS#12 bundle path for one sealing pair."""
    return directory / f"sealing-{env}-{digest[:16]}{ESCROW_SUFFIX}"


def _write_new(path: Path, data: bytes) -> None:
    """Create ``path`` with mode 0600; never overwrite an existing file."""
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    try:
        descriptor = os.open(path, flags, 0o600)
    except FileExistsError as error:
        raise ClusterSecretsError(
            f"{path} exists; escrow is never overwritten"
        ) from error
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)


def write_escrow(
    path: Path,
    env: str,
    key: rsa.RSAPrivateKey,
    cert: x509.Certificate,
    passphrase: str,
) -> None:
    """Write the encrypted bundle, then re-read and compare it."""
    _write_new(path, seal_bundle(env, key, cert, passphrase))
    if open_escrow(path, passphrase) != fingerprint(cert):
        raise ClusterSecretsError("the escrow copy does not match the generated key")


# --------------------------------------------------------------- selection


def resolve_rotate(items: Sequence[Item], tokens: Sequence[str]) -> set[str]:
    """Map ``--rotate`` tokens to item labels; refuse half of a pair."""
    labels = {item.label for item in items}
    by_name = {name: item for item in items for name in item.names}
    chosen: set[str] = set()
    for token in tokens:
        if token in labels:
            chosen.add(token)
        elif token in by_name:
            raise UsageError(
                f"{token} belongs to the pair '{by_name[token].label}'; "
                f"rotate it only as '--rotate {by_name[token].label}'"
            )
        else:
            raise UsageError(f"--rotate {token} is not an item of this command")
    return chosen


def refuse_existing(present: Sequence[Item], existing: set[str]) -> UsageError:
    """The refusal for names that already exist and are not rotated."""
    names = sorted(n for i in present for n in i.names if n in existing)
    return UsageError(
        f"already set in the environment: {', '.join(names)}; "
        "rerun with --rotate to replace them"
    )


def select_items(
    items: Sequence[Item], existing: set[str], tokens: Sequence[str]
) -> list[Item]:
    """Pick what to store: missing items, plus rotated ones; refuse silent overwrite."""
    chosen = resolve_rotate(items, tokens)
    present = [i for i in items if existing.intersection(i.names)]
    if present and not tokens:
        raise refuse_existing(present, existing)
    return [i for i in items if i not in present or i.label in chosen]


def escrow_state(done: Sequence[str], env_name: str) -> str:
    """Describe the escrow file against the stored sealing names."""
    stored = len(set(SEALING_NAMES) & set(done))
    if stored == len(SEALING_NAMES):
        return "valid"
    if stored:
        return (
            f"match the NEW key, but the stored sealing pair in {env_name} is "
            "INCONSISTENT; rerun with ROTATE=sealing before any reinstall"
        )
    return "STALE (neither sealing name was set)"


def failure_report(
    done: Sequence[str],
    pending: Sequence[str],
    escrow: Sequence[Path],
    env_name: str = "",
) -> str:
    """Names set, names not set and the escrow state after a failed set."""
    lines = [f"set: {', '.join(done) or 'none'}", f"not set: {', '.join(pending)}"]
    if escrow:
        paths = ", ".join(str(path) for path in escrow)
        lines.append(f"escrow files {escrow_state(done, env_name)}: {paths}")
    lines.append("rerun with --rotate for the names that were set")
    return "; ".join(lines)


def store(
    gh: Gh, env: str, values: dict[str, str], escrow: Sequence[Path] = ()
) -> list[str]:
    """Store values in order; on a failure report names and escrow paths only."""
    done: list[str] = []
    for name, value in values.items():
        try:
            gh.set_secret(env, name, value)
        except ClusterSecretsError as error:
            pending = [n for n in values if n not in done]
            raise ClusterSecretsError(
                f"{error}; {failure_report(done, pending, escrow, env)}"
            ) from None
        done.append(name)
    return done


# ---------------------------------------------------------------- commands


def _env_name(contract: dict[str, Any], env: str) -> str:
    return str(contract["environments"][env]["github_environment"])


def _existing(gh: Gh, env_name: str) -> set[str]:
    return gh.secret_names(f"repos/{gh.repo}/environments/{env_name}/secrets")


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
    chosen = select_items(generate_items(nodes), _existing(gh, env), args.rotate or [])
    escrow = None
    if any(item.label == SEALING for item in chosen):
        escrow = (
            escrow_dir(args.escrow_dir),
            read_passphrase(ctx.prompt, confirm=True),
        )
    values, publics, digest, written = build_values(
        args.environment, chosen, nodes, escrow
    )
    done = store(gh, env, values, written)
    print(f"Set in {env}: {', '.join(done)}")
    for path in written:
        print(f"Escrow bundle (copy offline to two custodians): {path}")
    print("\n".join(_snippet(publics, digest)))
    return EXIT_OK


def read_app_key(path: str) -> str:
    """Return an unencrypted RSA private key PEM, validated and never printed."""
    try:
        text = Path(path).read_text(encoding="ascii")
        key = serialization.load_pem_private_key(text.encode("ascii"), None)
    except (ValueError, TypeError, OSError) as error:
        raise UsageError(f"{path} is not an unencrypted RSA private key PEM") from error
    if not isinstance(key, rsa.RSAPrivateKey):
        raise UsageError(f"{path} is not an RSA private key")
    return text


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
    select_items([item], _existing(gh, env), args.rotate or [])
    values = dict(zip(ARGOCD_NAMES, (args.app_id, args.installation_id, private)))
    print(f"Set in {env}: {', '.join(store(gh, env, values))}")
    return EXIT_OK


def environment_findings(gh: Gh, env_name: str, required: set[str]) -> list[str]:
    """Findings for one environment: missing and foreign names, protection."""
    names = _existing(gh, env_name)
    findings = [f"{env_name}: missing {n}" for n in sorted(required - names)]
    foreign = {n for n in names if n.startswith(WG_PREFIX)} - required
    findings += [f"{env_name}: foreign WireGuard name {n}" for n in sorted(foreign)]
    return findings + protection_findings(gh, env_name)


def reviewer_findings(meta: dict[str, Any], env_name: str) -> list[str]:
    """Require reviewers, no self review and no administrator bypass."""
    rules = meta.get("protection_rules") or []
    rule = next(
        (
            r
            for r in rules
            if r.get("type") == "required_reviewers" and r.get("reviewers")
        ),
        None,
    )
    if rule is None:
        findings = [f"{env_name}: no required reviewer"]
    else:
        findings = []
        if not rule.get("prevent_self_review"):
            findings.append(f"{env_name}: prevent_self_review is not enabled")
    if meta.get("can_admins_bypass") is not False:
        findings.append(f"{env_name}: administrators can bypass protection rules")
    return findings


def branch_findings(gh: Gh, meta: dict[str, Any], env_name: str) -> list[str]:
    """Require custom branch policies listing exactly the branch main."""
    policy = meta.get("deployment_branch_policy") or {}
    if policy.get("protected_branches") or not policy.get("custom_branch_policies"):
        return [f"{env_name}: no main-only custom deployment branch policy"]
    path = f"repos/{gh.repo}/environments/{env_name}/deployment-branch-policies"
    entries = gh.lines(path, '.branch_policies[] | "\\(.type):\\(.name)"')
    if entries != ["branch:main"]:
        return [f"{env_name}: branch policies must list only the branch main"]
    return []


def protection_findings(gh: Gh, env_name: str) -> list[str]:
    """Reviewers without bypass or self review, and a main-only branch policy."""
    meta = gh.meta(f"repos/{gh.repo}/environments/{env_name}")
    return reviewer_findings(meta, env_name) + branch_findings(gh, meta, env_name)


def scope_findings(gh: Gh, bootstrap: set[str]) -> list[str]:
    """Bootstrap names must not exist at repository or organization level."""
    findings = []
    for kind, path in (
        ("repository", f"repos/{gh.repo}/actions/secrets"),
        ("organization", f"repos/{gh.repo}/actions/organization-secrets"),
    ):
        names = gh.secret_names(path) & bootstrap
        findings += [f"{kind} secret uses bootstrap name {n}" for n in sorted(names)]
    return findings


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
    print(f"OK {', '.join(envs)}: names, scope and protection match the contract")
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
        digests.append(open_escrow(bundle, passphrase))
        print(f"{bundle.name}: fingerprint {digests[-1]}")
    if committed is None:
        raise ClusterSecretsError("sealingKeyFingerprint is not yet committed")
    if committed not in digests:
        raise ClusterSecretsError("no escrow fingerprint matches sealingKeyFingerprint")
    print("OK: an escrow copy matches sealingKeyFingerprint")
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
        raise argparse.ArgumentTypeError(f"{value!r} must match [A-Za-z0-9_]+")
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
