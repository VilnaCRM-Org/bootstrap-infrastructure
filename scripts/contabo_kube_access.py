"""Personal kube admin credentials for the Contabo clusters (issue 751).

Runs on the workstation of one admin. It makes three things and prints no key:

* ``request``: a private key (mode 0600, outside every git repository) and a
  certificate signing request with ``CN=<GitHub login>`` and the admin group;
* ``manifest``: the Kubernetes ``CertificateSigningRequest`` of that request, which
  an existing admin applies and approves;
* ``kubeconfig``: a kubeconfig for the local end of ``cloudflared access tcp``, after
  the check that the certificate belongs to the key, the person and the group.

Runbook: docs/cloudflare-access.md, "Personal kube credentials". The certificate is
the second gate; the first is Cloudflare Access. No cluster or network is contacted.
"""

from __future__ import annotations

import argparse
import base64
import re
import subprocess  # nosec B404
import sys
from collections.abc import Sequence
from pathlib import Path

import yaml

ADMIN_GROUP = "vilna:infra-admins"
LOGIN = re.compile(r"[A-Za-z0-9](?:-?[A-Za-z0-9]){0,38}")
ENVIRONMENTS = ("test", "prod")
LOCAL_SERVER = "https://127.0.0.1:16443"
# Kubernetes cannot revoke a client certificate, so it must run out soon.
CERTIFICATE_SECONDS = 30 * 86400


class AccessError(ValueError):
    """The request cannot be served; the message names no secret."""


def openssl(*arguments: str) -> str:
    """Run the system openssl with a fixed argument list and return its output."""
    result = subprocess.run(  # nosec B603 B607
        ["openssl", *arguments], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise AccessError(f"openssl {arguments[0]} failed")
    return result.stdout


def paths(directory: Path, environment: str, login: str) -> dict[str, Path]:
    """Return the file names of one person in one environment."""
    if not LOGIN.fullmatch(login):
        raise AccessError("the login must be a GitHub login")
    stem = f"{environment}-{login}"
    return {
        kind: directory / f"{stem}.{kind}" for kind in ("key", "csr", "crt", "yaml")
    }


def refuse_repository(directory: Path) -> None:
    """Refuse a directory inside a git work tree, so that no key is committed."""
    for parent in (directory, *directory.parents):
        if (parent / ".git").exists():
            raise AccessError(f"{directory} is inside a git repository")


def request(directory: Path, environment: str, login: str) -> Path:
    """Create the key and the signing request; never replace an existing key."""
    files = paths(directory, environment, login)
    refuse_repository(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        files["key"].touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        raise AccessError(
            f"{files['key']} exists; move it away to start again"
        ) from None
    key = str(files["key"])
    openssl(
        *("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256"),
        *("-out", key),
    )
    subject = f"/O={ADMIN_GROUP}/CN={login}"
    openssl("req", "-new", "-key", key, "-subj", subject, "-out", str(files["csr"]))
    return files["csr"]


def manifest(directory: Path, environment: str, login: str) -> str:
    """Return the Kubernetes signing request of the existing CSR file."""
    csr = paths(directory, environment, login)["csr"]
    openssl("req", "-in", str(csr), "-noout", "-verify")
    document = {
        "apiVersion": "certificates.k8s.io/v1",
        "kind": "CertificateSigningRequest",
        "metadata": {"name": f"admin-{login.lower()}"},
        "spec": {
            "request": base64.b64encode(csr.read_bytes()).decode("ascii"),
            "signerName": "kubernetes.io/kube-apiserver-client",
            "expirationSeconds": CERTIFICATE_SECONDS,
            "usages": ["client auth"],
        },
    }
    return yaml.safe_dump(document, sort_keys=False)


def check_certificate(files: dict[str, Path], login: str) -> None:
    """Refuse a certificate of another key, person or group, or an expired one."""
    certificate, key = str(files["crt"]), str(files["key"])
    if openssl("x509", "-in", certificate, "-noout", "-pubkey") != openssl(
        "pkey", "-in", key, "-pubout"
    ):
        raise AccessError("the certificate does not belong to the key")
    subject = openssl(
        "x509", "-in", certificate, "-noout", "-subject", "-nameopt", "sep_multiline"
    )
    names = {line.strip() for line in subject.splitlines()[1:]}
    if names != {f"O={ADMIN_GROUP}", f"CN={login}"}:
        raise AccessError("the certificate names another person or group")
    openssl("x509", "-in", certificate, "-noout", "-checkend", "0")


def kubeconfig(directory: Path, environment: str, login: str, ca: Path) -> Path:
    """Write the kubeconfig that points at the key and certificate files."""
    files = paths(directory, environment, login)
    check_certificate(files, login)
    openssl("x509", "-in", str(ca), "-noout")
    name = f"vilna-{environment}"
    user = f"{name}-{login}"
    cluster = {
        "server": LOCAL_SERVER,
        "certificate-authority": str(ca.resolve()),
    }
    credentials = {
        "client-certificate": str(files["crt"].resolve()),
        "client-key": str(files["key"].resolve()),
    }
    document = {
        "apiVersion": "v1",
        "kind": "Config",
        "clusters": [{"name": name, "cluster": cluster}],
        "users": [{"name": user, "user": credentials}],
        "contexts": [{"name": name, "context": {"cluster": name, "user": user}}],
        "current-context": name,
    }
    files["yaml"].touch(mode=0o600)
    files["yaml"].write_text(yaml.safe_dump(document, sort_keys=False), "utf-8")
    return files["yaml"]


def build_parser() -> argparse.ArgumentParser:
    """Return the command line parser."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("request", "manifest", "kubeconfig"):
        sub = commands.add_parser(command)
        sub.add_argument("--environment", choices=ENVIRONMENTS, required=True)
        sub.add_argument("--login", required=True, help="GitHub login")
        sub.add_argument(
            "--directory", type=Path, default=Path.home() / ".config" / "vilna-kube"
        )
        if command == "kubeconfig":
            sub.add_argument("--ca", type=Path, required=True, help="server CA file")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run one command; return 0, or 1 with the reason on stderr."""
    args = build_parser().parse_args(argv)
    target = (args.directory.expanduser().resolve(), args.environment, args.login)
    try:
        if args.command == "request":
            print(request(*target))
        elif args.command == "manifest":
            print(manifest(*target), end="")
        else:
            print(kubeconfig(*target, args.ca))
    except (AccessError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
