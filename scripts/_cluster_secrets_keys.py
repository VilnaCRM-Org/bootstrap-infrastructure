"""Key material and offline escrow of the cluster secrets helper.

Generates the WireGuard and Sealed Secrets key material in memory, escrows the
sealing pair as one passphrase-protected PKCS#12 bundle (PBES2, PBKDF2 with
``KDF_ROUNDS`` iterations) and validates the escrow directory. Nothing here
prints or logs a value.
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import os
from pathlib import Path
from typing import Any

from _cluster_secrets_errors import ClusterSecretsError, Prompt, UsageError
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa, x25519
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

REPO_ROOT = Path(__file__).resolve().parent.parent
RSA_BITS = 4096
CERT_DAYS = 3650
MIN_PASSPHRASE = 16
KDF_ROUNDS = 600000
ESCROW_SUFFIX = ".p12"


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


def read_escrow(bundle: Path, passphrase: str) -> tuple[Any, x509.Certificate]:
    """Decrypt a PKCS#12 bundle in memory; return its matching key and certificate."""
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
    return key, cert


def open_escrow(bundle: Path, passphrase: str) -> str:
    """Decrypt a PKCS#12 bundle in memory and return the SHA-256 of its certificate."""
    return fingerprint(read_escrow(bundle, passphrase)[1])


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
