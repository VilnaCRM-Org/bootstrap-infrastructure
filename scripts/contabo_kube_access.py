"""Personal kube credentials for the Contabo clusters (issues 751 and 375).

For emergencies, and for the first admin of a cluster. The daily view needs none of this
(docs/kube-access.md). Runs on the workstation of the admin and prints no key.

Commands: ``request`` makes a key and a signing request. ``rescue`` writes the script
that signs the first admin of a cluster in the rescue system, and ``collect`` fetches
that certificate afterwards. ``renew`` gets a new key signed by the cluster before the
old certificate runs out. ``manifest`` and ``kubeconfig`` are the two ends of the path
for a second admin.

The certificate is the second gate; the first is Cloudflare Access.
"""

from __future__ import annotations

import argparse
import base64
import fcntl
import hashlib
import http.client
import re
import secrets
import shutil
import ssl
import stat
import subprocess  # nosec B404
import sys
import tempfile
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

import yaml

ADMIN_GROUP = "vilna:infra-admins"
LOGIN = re.compile(r"[A-Za-z0-9](?:-?[A-Za-z0-9]){0,38}")
# Local end of `cloudflared access tcp`. Two ports, so both clusters can be open.
PORTS = {"test": 16443, "prod": 16444}
# The first is the default: the only node of test, the init node of prod.
NODES = {"test": ("rehearsal-1",), "prod": ("main-1", "main-2", "main-3")}
# Kubernetes cannot revoke a client certificate, so it must run out soon.
LIFETIME_SECONDS = 30 * 86400
# 24 hexadecimal digits are 96 bits: short enough to type, far too many to search.
SHORT_HASH = 24
FINGERPRINT = re.compile(rf"[0-9a-f]{{{SHORT_HASH}}}")
MAX_RESPONSE_BYTES = 65536
WAIT_ATTEMPTS = 15
WAIT_SECONDS = 1.0

ROOT = Path(__file__).resolve().parents[1]
RESCUE_TEMPLATE = "scripts/contabo_first_admin.sh"
# What makes the rescue script. Both must be the reviewed files of main.
REVIEWED = (RESCUE_TEMPLATE, "scripts/contabo_kube_access.py")
RESCUE_URL = "https://github.com/VilnaCRM-Org/bootstrap-infrastructure/raw"


class AccessError(ValueError):
    """The request cannot be served; the message names no secret."""


@dataclass(frozen=True)
class Identity:
    """One admin in one environment, and the files that belong to them."""

    directory: Path
    environment: str
    login: str

    def __post_init__(self) -> None:
        """Refuse a login that could carry a path or another subject."""
        if not LOGIN.fullmatch(self.login):
            raise AccessError("the login must be a GitHub login")

    def file(self, kind: str) -> Path:
        """Return the path of one file, for example ``test-<login>.key``."""
        return self.directory / f"{self.environment}-{self.login}.{kind}"

    @property
    def subject(self) -> set[str]:
        """Return the names in the subject: the group and the login."""
        return {f"O={ADMIN_GROUP}", f"CN={self.login}"}

    @property
    def ca(self) -> Path:
        """Return the path of the public CA certificate of the cluster."""
        return self.directory / f"{self.environment}-ca.crt"


def run(
    program: str, *arguments: str, text: str | None = None, cwd: Path | None = None
) -> str:
    """Run a program with a fixed argument list and return its output."""
    result = subprocess.run(  # nosec B603
        [program, *arguments],
        input=text,
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        # Only kubectl explains itself: git could name a remote with a password in it.
        reason = f": {result.stderr.strip()[-300:]}" if program == "kubectl" else ""
        verb = next((item for item in arguments if not item.startswith("-")), "")
        raise AccessError(f"{program} {verb} failed{reason}")
    return result.stdout


def openssl(*arguments: str) -> str:
    """Run the system openssl."""
    return run("openssl", *arguments)


def prepare_directory(directory: Path) -> None:
    """Make the directory private; refuse one in a git work tree, where keys leak."""
    for parent in (directory, *directory.parents):
        if (parent / ".git").exists():
            raise AccessError(f"{directory} is inside a git repository")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    mode = stat.S_IMODE(directory.stat().st_mode)
    if mode & 0o077:
        directory.chmod(mode & 0o700)


def request(identity: Identity) -> Path:
    """Create the key and the signing request; never replace an existing key."""
    key = identity.file("key")
    try:
        key.touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        raise AccessError(f"{key} exists; move it away to start again") from None
    openssl(
        *("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256"),
        *("-out", str(key)),
    )
    csr = identity.file("csr")
    subject = f"/O={ADMIN_GROUP}/CN={identity.login}"
    openssl("req", "-new", "-key", str(key), "-subj", subject, "-out", str(csr))
    return csr


def manifest(identity: Identity, name: str) -> str:
    """Return the Kubernetes signing request of the existing CSR file."""
    csr = identity.file("csr")
    openssl("req", "-in", str(csr), "-noout", "-verify")
    document = {
        "apiVersion": "certificates.k8s.io/v1",
        "kind": "CertificateSigningRequest",
        "metadata": {"name": name},
        "spec": {
            "request": base64.b64encode(csr.read_bytes()).decode("ascii"),
            "signerName": "kubernetes.io/kube-apiserver-client",
            "expirationSeconds": LIFETIME_SECONDS,
            "usages": ["client auth"],
        },
    }
    return yaml.safe_dump(document, sort_keys=False)


def subject_names(*arguments: str) -> set[str]:
    """Return the names in the subject of a request or certificate."""
    subject = openssl(*arguments, "-noout", "-subject", "-nameopt", "sep_multiline")
    return {line.strip() for line in subject.splitlines()[1:]}


def public_key(identity: Identity) -> str:
    """Return the public half of the local key."""
    return openssl("pkey", "-in", str(identity.file("key")), "-pubout")


def check_certificate(identity: Identity, certificate: Path) -> None:
    """Refuse a certificate of another key, person or group, or an expired one."""
    source = str(certificate)
    if openssl("x509", "-in", source, "-noout", "-pubkey") != public_key(identity):
        raise AccessError("the certificate does not belong to the key")
    if subject_names("x509", "-in", source) != identity.subject:
        raise AccessError("the certificate names another person or group")
    openssl("x509", "-in", source, "-noout", "-checkend", "0")


def kubeconfig(identity: Identity, ca: Path) -> Path:
    """Write the kubeconfig that points at the key and certificate files."""
    check_certificate(identity, identity.file("crt"))
    openssl("x509", "-in", str(ca), "-noout")
    name = f"vilna-{identity.environment}"
    user = f"{name}-{identity.login}"
    cluster = {
        "server": f"https://127.0.0.1:{PORTS[identity.environment]}",
        "certificate-authority": str(ca.resolve()),
    }
    credentials = {
        "client-certificate": str(identity.file("crt").resolve()),
        "client-key": str(identity.file("key").resolve()),
    }
    document = {
        "apiVersion": "v1",
        "kind": "Config",
        "clusters": [{"name": name, "cluster": cluster}],
        "users": [{"name": user, "user": credentials}],
        "contexts": [{"name": name, "context": {"cluster": name, "user": user}}],
        "current-context": name,
    }
    target = identity.file("yaml")
    # Never half written: `renew` needs the old file to authenticate.
    with tempfile.TemporaryDirectory(dir=identity.directory) as folder:
        fresh = Path(folder) / target.name
        fresh.touch(mode=0o600)
        fresh.write_text(yaml.safe_dump(document, sort_keys=False), "utf-8")
        fresh.replace(target)
    return target


# ---------------------------------------------------------------- the first admin


def git(*arguments: str, text: str | None = None) -> str:
    """Run git in this checkout."""
    return run("git", *arguments, text=text, cwd=ROOT).strip()


def check_reviewed() -> None:
    """Refuse to build the script from anything but the reviewed files of main."""
    main_ref = "refs/remotes/origin/main"
    git("fetch", "--quiet", "origin", f"+refs/heads/main:{main_ref}")
    for name in REVIEWED:
        local = git("hash-object", "--no-filters", name)
        if git("rev-parse", f"{main_ref}:{name}") != local:
            raise AccessError(f"{name} differs from origin/main: update the checkout")


def rescue(identity: Identity, node: str) -> str:
    """Write the script that signs this request on ``node`` and return its sha256."""
    if node not in NODES[identity.environment]:
        raise AccessError(f"{node} is not a node of {identity.environment}")
    csr = str(identity.file("csr"))
    if subject_names("req", "-in", csr) != identity.subject:
        raise AccessError("the request names another person or group")
    if openssl("req", "-in", csr, "-noout", "-pubkey") != public_key(identity):
        raise AccessError("the request does not belong to the key")
    check_reviewed()
    text = openssl("req", "-in", csr).strip()
    values = {"NODE": node, "LOGIN": identity.login, "CSR": text}
    script = (ROOT / RESCUE_TEMPLATE).read_text("utf-8")
    for marker, value in values.items():
        script = script.replace(f"@{marker}@", value)
    data = script.encode("utf-8")
    identity.file("rescue.sh").write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def rescue_branch(identity: Identity, digest: str) -> str:
    """Return the name of the branch: one per script, so none is ever replaced."""
    return f"rescue-{identity.environment}-{digest[:8]}"


def publish(identity: Identity, branch: str) -> None:
    """Push the script, alone, to a new branch. It holds no secret.

    The branch gets one commit without history, so nothing of the checkout goes along
    and no workflow runs. A branch that exists already stays as it is: the hash decides
    in the rescue system whether its file is the right one.
    """
    reference = f"refs/heads/{branch}"
    if git("ls-remote", "origin", reference):
        return
    script = str(identity.file("rescue.sh"))
    blob = git("hash-object", "-w", "--no-filters", script)
    tree = git("mktree", text=f"100644 blob {blob}\ts\n")
    commit = git("commit-tree", tree, "-m", f"rescue script, {identity.environment}")
    git("push", "origin", f"{commit}:{reference}")


def rescue_steps(branch: str, digest: str) -> str:
    """Return what the owner types in the rescue system, and how to clean up."""
    check = f"sha256sum s|grep -q ^{digest[:SHORT_HASH]}"
    return (
        "Type these two lines in the console of the rescue system:\n"
        f"  wget -O s {RESCUE_URL}/{branch}/s\n"
        f"  if {check};then sh s;else echo WRONG FILE;fi\n"
        "WRONG FILE means that nothing ran: check both lines for a typing error.\n"
        "Afterwards delete the branch on this computer:\n"
        f"  git push origin --delete {branch}"
    )


def fetch(port: int, path: str) -> bytes:
    """Read one public file from the k3s server behind the tunnel.

    TLS proves nothing here, because the CA is not known yet. The callers check what
    they get: the CA against its fingerprint, the certificate against the own key.
    """
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    connection = http.client.HTTPSConnection(
        "127.0.0.1", port, timeout=20, context=context
    )
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        body = response.read(MAX_RESPONSE_BYTES)
    except (OSError, http.client.HTTPException) as error:
        raise AccessError(f"no answer on port {port}: {error}") from None
    finally:
        connection.close()
    if response.status != 200:
        raise AccessError(f"{path} answered {response.status}")
    return body


def collect(identity: Identity, fingerprint: str) -> Path:
    """Fetch the CA and the certificate of the first admin; write the kubeconfig."""
    wanted = "".join(fingerprint.split()).lower()
    if not FINGERPRINT.fullmatch(wanted):
        raise AccessError("the fingerprint has 24 characters, 0-9 and a-f")
    port = PORTS[identity.environment]
    ca = fetch(port, "/cacerts")
    if hashlib.sha256(ca).hexdigest()[:SHORT_HASH] != wanted:
        raise AccessError("the cluster has another fingerprint: do not go on")
    certificate = fetch(port, "/static/vilna-access/admin.crt")
    with tempfile.TemporaryDirectory(dir=identity.directory) as folder:
        fresh = Path(folder) / "crt"
        fresh.write_bytes(certificate)
        check_certificate(identity, fresh)
        fresh.replace(identity.file("crt"))
    identity.ca.write_bytes(ca)
    return kubeconfig(identity, identity.ca)


# --------------------------------------------------------- signed by the cluster


def sign_in_cluster(admin: Path, name: str, document: str) -> str:
    """Create and approve one signing request as the admin; return the certificate.

    ``create`` fails when the name exists, so only the own request is approved.
    Kubernetes deletes the request by itself after an hour.
    """
    options = (f"--kubeconfig={admin}", "--request-timeout=20s")
    run("kubectl", *options, "create", "-f", "-", text=document)
    run("kubectl", *options, "certificate", "approve", name)
    path = "jsonpath={.status.certificate}"
    for _attempt in range(WAIT_ATTEMPTS):
        encoded = run("kubectl", *options, "get", "csr", name, "-o", path)
        if encoded:
            return base64.b64decode(encoded).decode("ascii")
        time.sleep(WAIT_SECONDS)
    raise AccessError("the cluster approved the request but signed no certificate")


def pair_works(identity: Identity) -> bool:
    """Return whether the current certificate is good and fits the current key."""
    try:
        check_certificate(identity, identity.file("crt"))
    except AccessError:
        return False
    return True


def restore_pair(identity: Identity) -> None:
    """Put the old pair back if a renewal stopped while it replaced the files.

    A pair that works always stays, so a leftover copy never replaces a newer one. The
    old key is the marker: it is stored last and removed first, so with it the old
    certificate is there too, or is back in its place already.
    """
    key, certificate = identity.file("key.old"), identity.file("crt.old")
    if not key.is_file() or pair_works(identity):
        key.unlink(missing_ok=True)
        certificate.unlink(missing_ok=True)
        return
    if certificate.is_file():
        certificate.replace(identity.file("crt"))
    key.replace(identity.file("key"))


def replace_pair(identity: Identity, fresh: Identity) -> None:
    """Move the fresh files into place; keep the old pair until all are there."""
    for kind in ("crt", "key"):
        copy = fresh.file(f"{kind}.old")
        shutil.copy2(identity.file(kind), copy)
        copy.replace(identity.file(f"{kind}.old"))
    for kind in ("key", "csr", "crt"):
        fresh.file(kind).replace(identity.file(kind))
    for kind in ("key", "crt"):
        identity.file(f"{kind}.old").unlink()


@contextmanager
def only_renewal(identity: Identity) -> Iterator[None]:
    """Refuse a second renewal of this identity while one runs.

    The kernel drops the lock when the process ends, however it ends. The empty file
    stays: deleting it would let two runs lock two different files of the same name.
    """
    path = identity.file("lock")
    path.touch(mode=0o600)
    with path.open("rb") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise AccessError(
                f"another renew for {identity.login} in {identity.environment} "
                "is running: wait until it ends"
            ) from None
        yield


def renew(identity: Identity) -> Path:
    """Make a new key and certificate; replace the old files only when it worked."""
    admin = identity.file("yaml")
    if not admin.is_file():
        raise AccessError(f"{admin} is missing: there is no access to renew")
    if not identity.ca.is_file():
        raise AccessError(f"{identity.ca} is missing: copy the CA of the cluster there")
    with only_renewal(identity):
        restore_pair(identity)
        with tempfile.TemporaryDirectory(dir=identity.directory) as folder:
            fresh = replace(identity, directory=Path(folder))
            request(fresh)
            name = f"admin-{identity.login.lower()}-{secrets.token_hex(4)}"
            certificate = sign_in_cluster(admin, name, manifest(fresh, name))
            fresh.file("crt").write_text(certificate, "ascii")
            check_certificate(fresh, fresh.file("crt"))
            replace_pair(identity, fresh)
        return kubeconfig(identity, identity.ca)


# ------------------------------------------------------------------- command line


def build_parser() -> argparse.ArgumentParser:
    """Return the command line parser."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    added = {}
    for command in COMMANDS:
        sub = commands.add_parser(command)
        sub.add_argument("--environment", choices=tuple(PORTS), required=True)
        sub.add_argument("--login", required=True, help="GitHub login")
        sub.add_argument(
            "--directory", type=Path, default=Path.home() / ".config" / "vilna-kube"
        )
        added[command] = sub
    added["kubeconfig"].add_argument("--ca", type=Path, required=True)
    added["rescue"].add_argument("--node", help="default: the first node")
    added["rescue"].add_argument("--publish", action="store_true")
    added["collect"].add_argument("--fingerprint", required=True)
    return parser


def _rescue_command(identity: Identity, args: argparse.Namespace) -> str:
    digest = rescue(identity, args.node or NODES[identity.environment][0])
    branch = rescue_branch(identity, digest)
    if args.publish:
        publish(identity, branch)
    return rescue_steps(branch, digest)


COMMANDS = {
    "request": lambda identity, args: request(identity),
    "manifest": lambda identity, args: manifest(
        identity, f"admin-{identity.login.lower()}"
    ).rstrip(),
    "kubeconfig": lambda identity, args: kubeconfig(identity, args.ca),
    "rescue": _rescue_command,
    "collect": lambda identity, args: collect(identity, args.fingerprint),
    "renew": lambda identity, args: renew(identity),
}


def main(argv: Sequence[str] | None = None) -> int:
    """Run one command; return 0, or 1 with the reason on stderr."""
    args = build_parser().parse_args(argv)
    directory = args.directory.expanduser().resolve()
    try:
        identity = Identity(directory, args.environment, args.login)
        prepare_directory(directory)
        print(COMMANDS[args.command](identity, args))
    except (AccessError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
