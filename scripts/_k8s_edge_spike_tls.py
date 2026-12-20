"""Throw-away TLS fixtures for the k3d edge harness.

Certificates and keys exist only in memory and in the disposable cluster; they
are never written to the repository, logged or placed in the report. The
report keeps only SHA-256 fingerprints and subject names.
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import re

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

PEM_CERT = re.compile(
    r"-----BEGIN CERTIFICATE-----\s+(.+?)\s+-----END CERTIFICATE-----", re.DOTALL
)
EDGE_HOSTS = ("edge-spike.test", "www.edge-spike.test")
BACKEND_ORGANIZATION = "edge-spike-tls-backend"
MALFORMED_PEM = (
    b"-----BEGIN CERTIFICATE-----\nbm90LWEtY2VydA==\n-----END CERTIFICATE-----\n"
)


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def self_signed(hosts: tuple[str, ...], organization: str) -> tuple[bytes, bytes]:
    """Return a PEM certificate and PEM key valid for one day."""
    key = ec.generate_private_key(ec.SECP384R1())
    subject = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, hosts[0]),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, organization),
        ]
    )
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(host) for host in hosts]),
            critical=False,
        )
        .sign(key, hashes.SHA384())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return certificate.public_bytes(serialization.Encoding.PEM), key_pem


def secret_values(
    edge: tuple[bytes, bytes], backend: tuple[bytes, bytes]
) -> dict[str, str]:
    """Runtime placeholder values for ``90-tls-fixtures.yaml``."""
    return {
        "edge_tls_crt": _b64(edge[0]),
        "edge_tls_key": _b64(edge[1]),
        "backend_tls_crt": _b64(backend[0]),
        "backend_tls_key": _b64(backend[1]),
    }


def malformed_values(backend: tuple[bytes, bytes]) -> dict[str, str]:
    """Runtime values with an unparsable edge certificate (H12 negative)."""
    return secret_values((MALFORMED_PEM, MALFORMED_PEM), backend)


def first_certificate(text: str) -> x509.Certificate | None:
    """Parse the first PEM certificate in curl ``%{certs}`` output."""
    match = PEM_CERT.search(text)
    if match is None:
        return None
    body = "".join(match.group(1).split())
    try:
        return x509.load_der_x509_certificate(base64.b64decode(body))
    except ValueError:
        return None


def fingerprint(certificate: x509.Certificate) -> str:
    """SHA-256 fingerprint of a certificate's DER encoding."""
    der = certificate.public_bytes(serialization.Encoding.DER)
    return hashlib.sha256(der).hexdigest()


def pem_fingerprint(pem: bytes) -> str:
    """Fingerprint of a generated PEM certificate."""
    return fingerprint(x509.load_pem_x509_certificate(pem))


def dns_names(certificate: x509.Certificate) -> tuple[str, ...]:
    """Subject alternative DNS names of a certificate."""
    try:
        extension = certificate.extensions.get_extension_for_class(
            x509.SubjectAlternativeName
        )
    except x509.ExtensionNotFound:
        return ()
    return tuple(extension.value.get_values_for_type(x509.DNSName))


def organization(certificate: x509.Certificate) -> str:
    """Subject organisation (marks which backend served a certificate)."""
    values = certificate.subject.get_attributes_for_oid(NameOID.ORGANIZATION_NAME)
    return str(values[0].value) if values else ""
