"""Copies that only a custodian can open (S1.14, S39.6, S39.9).

state-put    Encrypt the daily state exports to every custodian, store them in R2.
state-check  Fail when the newest copy of a stack is older than 24 hours or damaged.
state-open   Write the newest copy of a stack into a new folder, for an emergency.
state-drill  Restore the newest copy with the key of one custodian into an empty
             backend on this computer, and require a preview without a difference.
escrow-put   Encrypt a sealing key to every custodian and store it in ``key-escrow``.
escrow-open  Open that copy with the key of one custodian and write it as a new
             offline bundle, like the one of ``make cluster-secrets-generate``.
escrow-export  In CI: encrypt the sealing key that GitHub holds to the committed
             recovery key of the owner. For a lost passphrase of the offline bundle.
escrow-import  Turn that file into a new offline bundle.

The custodians are in ``pulumi/clusters/custodians.json``, with public age keys. A state
copy holds the export, encrypted with the passphrase of CI, and that passphrase.
Anyone can encrypt to a public key, so a copy is also signed: the key of the signature
is derived from the passphrase of CI, its public half is ``stateKey`` in the same file,
and the signature covers the stack and the time. So it also works when GitHub and the
password store of the owner are gone.
No command prints a secret, and none writes one to a disk outside a private folder.

Exit codes: 0 good, 1 a problem, 2 usage. docs/custody.md is the runbook.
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
import shutil
import subprocess  # nosec B404 - fixed argv only, no shell
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pyrage as _pyrage
import r2_objects as r2
from _cluster_secrets_contract import (
    CLUSTERS_DIR,
    load_contract,
    stack_config,
    stack_fingerprint,
)
from _cluster_secrets_errors import ClusterSecretsError, Prompt
from _cluster_secrets_keys import (
    cert_pem,
    escrow_dir,
    escrow_path,
    fingerprint,
    key_pem,
    read_escrow,
    read_passphrase,
    write_escrow,
)
from contabo_state_scan import fingerprint as state_fingerprint
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

# The package has no type information.
pyrage: Any = _pyrage

STATE_BUCKET = "pulumi-state-backup"
ESCROW_BUCKET = "key-escrow"
CONFIG_FILES = {"test": "Pulumi.rehearsal.yaml", "prod": "Pulumi.main.yaml"}
CUSTODIANS = CLUSTERS_DIR / "custodians.json"
RECOVERY = CLUSTERS_DIR / "recovery-recipient.txt"
MAX_AGE_HOURS = 24
STATE_NAME = re.compile(
    r"(?P<stack>[a-z]+)/(?P<time>[0-9]{8}T[0-9]{6}Z)\.[0-9a-f]{128}\.age"
)
NEW_FILE = os.O_CREAT | os.O_EXCL | os.O_WRONLY
SECRET_KEY = "AGE-SECRET-KEY-"  # nosec B105 - the prefix of a key, not a key
SCRATCH_PROJECT = "name: contabo-clusters\nruntime: yaml\n"

Runner = Callable[[Sequence[str], Mapping[str, str]], None]


class CustodyError(Exception):
    """A failure with a one-line reason that holds no secret."""


def custodians(path: Path = CUSTODIANS) -> list[Any]:
    """Return the public keys of the custodians, at least one.

    The owner decided for one custodian on 2026-12-27 and knows the risk.
    """
    entries = json.loads(path.read_text(encoding="utf-8"))["custodians"]
    if not entries:
        raise CustodyError(f"{path.name} names no custodian")
    for field in ("name", "recipient"):
        if len({item[field] for item in entries}) < len(entries):
            raise CustodyError(f"{path.name} has the same {field} twice")
    try:
        return [pyrage.x25519.Recipient.from_str(item["recipient"]) for item in entries]
    except pyrage.RecipientError as error:
        raise CustodyError(f"{path.name} holds a wrong public key: {error}") from None


def identity(path: Path) -> Any:
    """Return the private key of a custodian from a file of ``age-keygen``."""
    try:
        lines = path.read_text(encoding="utf-8").split()
        found = [word for word in lines if word.startswith(SECRET_KEY)]
        return pyrage.x25519.Identity.from_str(found[0])
    except (OSError, UnicodeError, IndexError, pyrage.IdentityError):
        raise CustodyError(f"{path.name} is not a private key of age") from None


def committed_keys(path: Path = CUSTODIANS) -> dict[str, Any]:
    """Return the content of the file of custodians."""
    return json.loads(path.read_text(encoding="utf-8"))


def signing_key(passphrase: str) -> ed25519.Ed25519PrivateKey:
    """Derive the key that signs the state copies from the random CI passphrase."""
    seed = HKDF(hashes.SHA256(), 32, None, b"vilnacrm state copy v1")
    return ed25519.Ed25519PrivateKey.from_private_bytes(
        seed.derive(passphrase.encode())
    )


def signed_text(folder: str, data: bytes) -> bytes:
    """Return what a signature covers: the stack, the time and the content."""
    return f"{folder}\n{hashlib.sha256(data).hexdigest()}".encode()


def verified_time(item: r2.Item, stack: str) -> datetime.datetime:
    """Return the time in the name of a state copy; its signature covers it."""
    found = STATE_NAME.fullmatch(item.key)
    if found is None or found["stack"] != stack:
        raise CustodyError(f"{item.key} is not the name of a state copy")
    try:
        return datetime.datetime.strptime(found["time"], "%Y%m%dT%H%M%S%z")
    except ValueError:
        raise CustodyError(f"{item.key} has an impossible time") from None


def verify_state(name: str, data: bytes) -> None:
    """Fail unless the copy was signed with the passphrase of CI."""
    body, _dot, signature = name.removesuffix(".age").rpartition(".")
    committed = committed_keys().get("stateKey") or ""
    try:
        public = ed25519.Ed25519PublicKey.from_public_bytes(bytes.fromhex(committed))
        public.verify(bytes.fromhex(signature), signed_text(body, data))
    except (ValueError, InvalidSignature):
        raise CustodyError(f"{name} is damaged or not signed by CI") from None


def store(bucket: r2.Bucket, name: str, data: bytes) -> None:
    """Write bytes as an object."""
    with tempfile.TemporaryDirectory(prefix="custody-") as folder:
        path = Path(folder) / "object"
        path.write_bytes(data)
        bucket.upload(name, path)


def load(bucket: r2.Bucket, item: r2.Item) -> bytes:
    """Read an object."""
    with tempfile.TemporaryDirectory(prefix="custody-") as folder:
        path = Path(folder) / "object"
        bucket.download(item, path)
        return path.read_bytes()


def open_copy(data: bytes, key: Any) -> dict[str, str]:
    """Decrypt a copy with the key of one custodian."""
    try:
        return json.loads(pyrage.decrypt(data, [key]))
    except pyrage.DecryptError:
        raise CustodyError("this key does not open the copy") from None


def sealed(document: Mapping[str, str], keys: Sequence[Any]) -> bytes:
    """Encrypt a document to every custodian."""
    return pyrage.encrypt(json.dumps(document).encode(), keys)


def copy_name(folder: str, now: datetime.datetime) -> str:
    """Return the first part of the name of a copy: its folder and the time."""
    return f"{folder}/{now:%Y%m%dT%H%M%SZ}"


# ------------------------------------------------------------------------- state


def state_put(
    bucket: r2.Bucket, exports: Path, passphrase: str, now: datetime.datetime
) -> None:
    """Store the encrypted export of each stack."""
    if not passphrase:
        raise CustodyError("PULUMI_CONFIG_PASSPHRASE is not set")
    keys, private = custodians(), signing_key(passphrase)
    public = private.public_key().public_bytes_raw().hex()
    if committed_keys().get("stateKey") != public:
        raise CustodyError(f"commit this public key as stateKey: {public}")
    missing = []
    for stack in CONFIG_FILES:
        paths = list(exports.rglob(f"{stack}.json.gpg"))
        if len(paths) != 1:
            missing.append(f"{len(paths)} exports are named {stack}.json.gpg")
            continue
        export = base64.b64encode(paths[0].read_bytes()).decode()
        data = sealed(
            {"stack": stack, "export": export, "passphrase": passphrase}, keys
        )
        body = copy_name(stack, now)
        name = f"{body}.{private.sign(signed_text(body, data)).hex()}.age"
        store(bucket, name, data)
        print(f"stored {name}")
    if missing:
        raise CustodyError("; ".join(missing))


def newest(
    bucket: r2.Bucket, stack: str, now: datetime.datetime, emergency: bool = False
) -> tuple[r2.Item, bytes]:
    """Return the newest copy of a stack; fail when it is old, damaged or forged.

    In an emergency the age does not count, and a bad object is skipped, so that nobody
    can hide the good copies behind it.
    """
    newest_first = sorted(
        bucket.items(f"{stack}/"), key=lambda item: item.key, reverse=True
    )
    skipped = ""
    for item in newest_first:
        try:
            written = verified_time(item, stack)
            data = load(bucket, item)
            verify_state(item.key, data)
        except (CustodyError, r2.R2Error) as error:
            if not emergency:
                raise
            print(f"skipped {item.key[:21]}: {error}", file=sys.stderr)
            skipped = ". A newer object was skipped: first run it again"
            continue
        if not emergency and now - written > datetime.timedelta(hours=MAX_AGE_HOURS):
            raise CustodyError(
                f"the newest copy of {stack} is older than {MAX_AGE_HOURS} hours"
            )
        print(f"the newest readable copy is {item.key[:21]}{skipped}")
        return item, data
    raise CustodyError(f"there is no copy of {stack}")


def child_environment() -> dict[str, str]:
    """Return the environment for gpg and Pulumi, without the keys of the copies."""
    return {k: v for k, v in os.environ.items() if not k.startswith("CUSTODY_")}


def state_open(copy: Mapping[str, str], folder: Path) -> None:
    """Write the encrypted export and its passphrase into a new private folder."""
    folder.mkdir(mode=0o700)
    for name, data in (
        (f"{copy['stack']}.json.gpg", base64.b64decode(copy["export"])),
        ("passphrase", copy["passphrase"].encode()),
    ):
        with os.fdopen(os.open(folder / name, NEW_FILE, 0o600), "wb") as sink:
            sink.write(data)
    print(f"wrote {folder}. It opens every secret: delete it after use")


def system_run(argv: Sequence[str], environ: Mapping[str, str]) -> None:
    """Run one command without a shell; its output goes to the terminal."""
    done = subprocess.run(argv, env=dict(environ), check=False)  # nosec B603
    if done.returncode:
        raise CustodyError(f"{' '.join(argv[:1])} failed; see its message above")


def decrypt_export(copy: Mapping[str, str], work: Path, run: Runner) -> Path:
    """Decrypt the export inside a copy with the passphrase inside it."""
    encrypted, plain, secret = (work / n for n in ("export.gpg", "export.json", "pass"))
    encrypted.write_bytes(base64.b64decode(copy["export"]))
    secret.write_text(copy["passphrase"], encoding="utf-8")
    argv = ["gpg", "--batch", "--yes", "--quiet", "--pinentry-mode", "loopback"]
    argv += ["--passphrase-file", str(secret), "--output", str(plain)]
    run([*argv, "--decrypt", str(encrypted)], child_environment())
    return plain


def resources(path: Path) -> object:
    """Return the resources of an export."""
    return json.loads(path.read_text(encoding="utf-8"))["deployment"]["resources"]


def state_drill(
    copy: Mapping[str, str], stack: str, preview: bool, run: Runner = system_run
) -> None:
    """Restore one copy into an empty backend and compare it with the code."""
    if copy["stack"] != stack:
        raise CustodyError(f"the copy is of {copy['stack']}, not of {stack}")
    with tempfile.TemporaryDirectory(prefix="custody-") as folder:
        work = Path(folder)
        plain = decrypt_export(copy, work, run)
        (work / "backend").mkdir()
        (work / "Pulumi.yaml").write_text(SCRATCH_PROJECT, encoding="utf-8")
        environ = {
            **child_environment(),
            "PULUMI_BACKEND_URL": f"file://{work / 'backend'}",
            "PULUMI_CONFIG_PASSPHRASE": copy["passphrase"],
        }
        pulumi = ["pulumi", "-C", folder, "--non-interactive", "stack"]
        restored = work / "restored.json"
        run([*pulumi, "init", stack, "--secrets-provider", "passphrase"], environ)
        run([*pulumi, "import", "--stack", stack, "--file", str(plain)], environ)
        run([*pulumi, "export", "--stack", stack, "--file", str(restored)], environ)
        if state_fingerprint(resources(restored)) != state_fingerprint(
            resources(plain)
        ):
            raise CustodyError("the restored state differs from the copy")
        print(f"{stack}: the state is restored and every secret decrypts")
        if not preview:
            print(f"{stack}: NO PREVIEW, so the drill is not complete")
            return
        # A copy, because Pulumi writes its salt into the file.
        config = str(work / CONFIG_FILES[stack])
        shutil.copyfile(CLUSTERS_DIR / CONFIG_FILES[stack], config)
        argv = ["pulumi", "-C", str(CLUSTERS_DIR), "--non-interactive", "preview"]
        argv += ["--stack", stack, "--config-file", config, "--expect-no-changes"]
        run(argv, environ)
        print(f"{stack}: the preview shows no difference. The drill passed")


# ------------------------------------------------------------------------ escrow


def committed_fingerprint(environment: str) -> str:
    """Return the fingerprint of the sealing certificate in the stack file."""
    config = stack_config(CLUSTERS_DIR, load_contract(CLUSTERS_DIR), environment)
    digest = stack_fingerprint(config)
    if digest is None:
        raise CustodyError("sealingCertSha256 is not committed yet")
    return digest


def escrow_put(bucket: r2.Bucket, args: argparse.Namespace, prompt: Prompt) -> None:
    """Store the sealing key; write nothing when its fingerprint is a wrong one."""
    keys, wanted = custodians(), committed_fingerprint(args.environment)
    key, cert = read_escrow(args.bundle, read_passphrase(prompt, confirm=False))
    if fingerprint(cert) != wanted:
        raise CustodyError("the fingerprint is not sealingCertSha256; nothing written")
    folder = f"sealing-{args.environment}/{wanted}"
    if next(bucket.items(f"{folder}/"), None) is not None and not args.again:
        raise CustodyError(f"{folder} is stored already; add --again for another copy")
    if not args.go:
        print(f"the key is the right one; would store it for ever below {folder}")
        return
    data = sealed({"key": key_pem(key), "certificate": cert_pem(cert)}, keys)
    name = f"{copy_name(folder, r2.utc_now())}.age"
    store(bucket, name, data)
    print(f"stored {name}")


def escrow_key(data: bytes, key: Any, wanted: str) -> tuple[Any, x509.Certificate]:
    """Return the sealing key of one object, when it is the committed one."""
    return checked_pair(open_copy(data, key), wanted)


def checked_pair(copy: Mapping[str, str], wanted: str) -> tuple[Any, x509.Certificate]:
    """Return key and certificate, when they are the committed pair."""
    private = serialization.load_pem_private_key(copy["key"].encode(), None)
    cert = x509.load_pem_x509_certificate(copy["certificate"].encode())
    if (
        not isinstance(private, rsa.RSAPrivateKey)
        or fingerprint(cert) != wanted
        or private.public_key() != cert.public_key()
    ):
        raise CustodyError("the copy does not hold the key of sealingCertSha256")
    return private, cert


def escrow_open(
    bucket: r2.Bucket, environment: str, key_file: Path, folder: str, prompt: Prompt
) -> None:
    """Write the stored sealing key as a new offline bundle."""
    directory, wanted = escrow_dir(folder), committed_fingerprint(environment)
    own = identity(key_file)
    # Nothing can be deleted there, so a bad object must not hide a good one.
    for item in bucket.items(f"sealing-{environment}/{wanted}/"):
        try:
            key, cert = escrow_key(load(bucket, item), own, wanted)
            break
        except Exception as error:
            print(f"skipped {item.key}: {type(error).__name__}", file=sys.stderr)
    else:
        raise CustodyError(f"no good copy of the sealing key of {environment}")
    path = escrow_path(directory, environment, wanted)
    write_escrow(path, environment, key, cert, read_passphrase(prompt, confirm=True))
    print(f"fingerprint {wanted} matches sealingCertSha256; wrote {path}")


def recovery_recipient(path: Path = RECOVERY) -> Any:
    """Return the public key of the owner, the only one that may open an export."""
    try:
        return pyrage.x25519.Recipient.from_str(path.read_text("utf-8").strip())
    except (OSError, UnicodeError, pyrage.RecipientError):
        raise CustodyError(f"{path.name} does not hold one public key of age") from None


def escrow_export(environment: str, output: Path) -> None:
    """Encrypt the sealing key of the process environment to the owner."""
    owner, wanted = recovery_recipient(), committed_fingerprint(environment)
    private = os.environ.get("K3S_SEALING_KEY_PEM", "")
    public = os.environ.get("K3S_SEALING_CERT_PEM", "")
    try:
        key, cert = checked_pair({"key": private, "certificate": public}, wanted)
    except (ValueError, TypeError):
        # The reason of a parser could quote its input.
        raise CustodyError("the secrets do not hold a key and a certificate") from None
    data = sealed({"key": key_pem(key), "certificate": cert_pem(cert)}, [owner])
    with os.fdopen(os.open(output, NEW_FILE, 0o600), "wb") as handle:
        handle.write(data)
    print(f"the key of {wanted} is encrypted to {owner}")


def escrow_import(
    source: Path, environment: str, key_file: Path, folder: str, prompt: Prompt
) -> None:
    """Write an export as a new offline bundle; it must hold the committed key."""
    directory, wanted = escrow_dir(folder), committed_fingerprint(environment)
    try:
        key, cert = escrow_key(source.read_bytes(), identity(key_file), wanted)
    except (OSError, ValueError, TypeError, KeyError):
        raise CustodyError(f"{source.name} does not open with this key") from None
    path = escrow_path(directory, environment, wanted)
    write_escrow(path, environment, key, cert, read_passphrase(prompt, confirm=True))
    print(f"fingerprint {wanted} matches sealingCertSha256; wrote {path}")


# --------------------------------------------------------------------------- CLI


def open_bucket(name: str) -> r2.Bucket:
    """Open a bucket with the key pair of the environment."""
    names = ("CUSTODY_ACCESS_KEY_ID", "CUSTODY_SECRET_ACCESS_KEY", "R2_ACCOUNT_ID")
    access, secret, account = (os.environ.get(name, "") for name in names)
    if not (access and secret):
        raise CustodyError(f"{names[0]} and {names[1]} are not set")
    return r2.Bucket(account, name, (access, secret))


def parse(argv: Sequence[str] | None) -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("state-put").add_argument("--exports", type=Path, required=True)
    commands.add_parser("state-check")
    drill = commands.add_parser("state-drill")
    drill.add_argument("--stack", choices=tuple(CONFIG_FILES), required=True)
    drill.add_argument("--no-preview", action="store_true")
    drill.add_argument("--any-age", action="store_true", help="in an emergency")
    opened = commands.add_parser("state-open")
    opened.add_argument("--stack", choices=tuple(CONFIG_FILES), required=True)
    opened.add_argument("--to", type=Path, required=True, help="a new folder")
    put = commands.add_parser("escrow-put")
    put.add_argument("--go", action="store_true", help="really store it")
    put.add_argument("--again", action="store_true", help="although one is there")
    put.add_argument("--bundle", type=Path, required=True)
    reopen = commands.add_parser("escrow-open")
    reopen.add_argument("--escrow-dir", required=True)
    export = commands.add_parser("escrow-export")
    export.add_argument("--output", type=Path, required=True, help="a new file")
    bring = commands.add_parser("escrow-import")
    bring.add_argument("--file", type=Path, required=True)
    bring.add_argument("--escrow-dir", required=True)
    for command in (put, reopen, export, bring):
        command.add_argument(
            "--environment", choices=tuple(CONFIG_FILES), required=True
        )
    for command in (drill, opened, reopen, bring):
        command.add_argument("--identity", type=Path, required=True)
    return parser.parse_args(argv)


def run_state(args: argparse.Namespace) -> None:
    """Run one of the state commands."""
    bucket, now = open_bucket(STATE_BUCKET), r2.utc_now()
    if args.command == "state-put":
        passphrase = os.environ.get("PULUMI_CONFIG_PASSPHRASE", "")
        state_put(bucket, args.exports, passphrase, now)
    elif args.command == "state-check":
        for stack in CONFIG_FILES:
            item, _data = newest(bucket, stack, now)
            print(f"good: {item.key}")
    elif args.command == "state-open":
        _item, data = newest(bucket, args.stack, now, emergency=True)
        state_open(open_copy(data, identity(args.identity)), args.to)
    else:
        key = identity(args.identity)
        _item, data = newest(bucket, args.stack, now, args.any_age)
        state_drill(open_copy(data, key), args.stack, not args.no_preview)


def run_escrow(args: argparse.Namespace, prompt: Prompt) -> None:
    """Run one of the escrow commands."""
    if args.command == "escrow-export":
        escrow_export(args.environment, args.output)
        return
    if args.command == "escrow-import":
        escrow_import(
            args.file, args.environment, args.identity, args.escrow_dir, prompt
        )
        return
    bucket = open_bucket(ESCROW_BUCKET)
    if args.command == "escrow-put":
        escrow_put(bucket, args, prompt)
    else:
        escrow_open(bucket, args.environment, args.identity, args.escrow_dir, prompt)


def main(argv: Sequence[str] | None = None, prompt: Prompt = getpass.getpass) -> int:
    """Command line entry point."""
    args = parse(argv)
    try:
        if args.command.startswith("state"):
            run_state(args)
        else:
            run_escrow(args, prompt)
    except (CustodyError, ClusterSecretsError, r2.R2Error) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
