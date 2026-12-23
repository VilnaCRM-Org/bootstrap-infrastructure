#!/usr/bin/env python3
"""Mirror and verify published images without access to Sigstore (S6.8, S23.6).

A client without internet access copies an image into its own registry with ``mirror``
and checks it with ``verify``. ``verify`` needs three files of this repository and the
registry, nothing else: it runs cosign with an empty home directory and a proxy that
does not exist, so a check that wants to reach Sigstore fails and never passes by luck.

``drill`` proves both on a local registry: the owner key and the keyless signature must
verify, and an unsigned image, an image with the signatures of another one, a foreign
key and the repository of another service must fail. It only needs Python and the pinned
cosign (docs/offline-signatures.md).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess  # nosec B404
import sys
import tempfile
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

SIGNING = Path("platform/signing")
PUBLIC_KEY = "cosign.pub"
TRUSTED_ROOT = "trusted_root.json"
COMMITS = "workflow-commits.txt"
ISSUER = "https://token.actions.githubusercontent.com"
IDENTITY = (
    r"^https://github\.com/VilnaCRM-Org/bootstrap-infrastructure"
    r"/\.github/workflows/service-publish\.yml@(?:{commits})$"
)
REPOSITORY_RE = re.compile(r"VilnaCRM-Org/[A-Za-z0-9._-]+")
IMAGE_RE = re.compile(r"([a-z0-9][a-z0-9.:/_-]*)@sha256:([0-9a-f]{64})")
LOCAL_RE = re.compile(r"(?:localhost|127\.0\.0\.1):[0-9]{1,5}")
INDEX = "application/vnd.oci.image.index.v1+json"
MANIFEST = "application/vnd.oci.image.manifest.v1+json"
NOWHERE = "http://127.0.0.1:1"
PROXIES = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY")
TIMEOUT = 300

Runner = Callable[[Sequence[str], Mapping[str, str] | None], int]


class OfflineError(Exception):
    """A mirror or a check did not end as it must."""


def run(argv: Sequence[str], env: Mapping[str, str] | None) -> int:
    """Run cosign and return its exit code; its messages go to the terminal."""
    try:
        done = subprocess.run(  # nosec B603
            list(argv), env=env, stdout=sys.stderr, check=False, timeout=TIMEOUT
        )
    except (OSError, subprocess.TimeoutExpired):
        raise OfflineError(f"{argv[0]} {argv[1]} could not be run") from None
    return done.returncode


def split(image: str) -> tuple[str, str]:
    """Return the repository and the hex digest of ``REPOSITORY@sha256:DIGEST``."""
    match = IMAGE_RE.fullmatch(image)
    if match is None:
        raise OfflineError(f"{image!r} is not REPOSITORY@sha256:DIGEST")
    return match[1], match[2]


def mirror(image: str, target: str, runner: Runner = run) -> str:
    """Copy an image and its signatures into ``target`` and return its new name.

    The signatures are in a list with the tag ``sha256-DIGEST``. cosign v3.1.6 writes
    the image itself under that tag, so the list must be copied after the image.
    """
    source, digest = split(image)
    pairs = (
        (image, f"{target}:release-{digest[:12]}"),
        (f"{source}:sha256-{digest}", f"{target}:sha256-{digest}"),
    )
    for origin, copy in pairs:
        if runner(["cosign", "copy", "--force", origin, copy], None) != 0:
            raise OfflineError(f"could not copy {origin}")
    return f"{target}@sha256:{digest}"


def offline_env(home: str, environ: Mapping[str, str]) -> dict[str, str]:
    """Return an environment in which only a registry on this machine is reachable."""
    dropped = {name.lower() for name in (*PROXIES, "NO_PROXY")}
    kept = {
        name: value
        for name, value in environ.items()
        if name.lower() not in dropped and not name.startswith(("SIGSTORE_", "TUF_"))
    }
    # The empty home hides the login to a private registry, so name its folder.
    login = str(Path(environ.get("HOME", "")) / ".docker")
    kept.setdefault("DOCKER_CONFIG", login)
    dead = dict.fromkeys(PROXIES, NOWHERE)
    return {**kept, **dead, "NO_PROXY": "localhost,127.0.0.1", "HOME": home}


def key_flags(signing: Path, key: Path | None = None) -> list[str]:
    """Return the flags for the key of the owner."""
    root = str(signing / TRUSTED_ROOT)
    return ["--trusted-root", root, "--key", str(key or signing / PUBLIC_KEY)]


def keyless_flags(signing: Path, repository: str) -> list[str]:
    """Return the flags for the certificate of ``service-publish.yml``.

    The identity is the same for every caller of the workflow, so the certificate must
    also name the service, its branch ``main`` and a push.
    """
    if REPOSITORY_RE.fullmatch(repository) is None:
        raise OfflineError(f"{repository!r} is not VilnaCRM-Org/REPOSITORY")
    commits = (signing / COMMITS).read_text(encoding="utf-8").split()
    if not commits or not all(re.fullmatch("[0-9a-f]{40}", item) for item in commits):
        raise OfflineError(f"{COMMITS} must list full commits")
    return [
        "--trusted-root",
        str(signing / TRUSTED_ROOT),
        "--certificate-oidc-issuer",
        ISSUER,
        "--certificate-github-workflow-repository",
        repository,
        "--certificate-github-workflow-ref",
        "refs/heads/main",
        "--certificate-github-workflow-trigger",
        "push",
        "--certificate-identity-regexp",
        IDENTITY.replace("{commits}", "|".join(commits)),
    ]


def verified(
    image: str, flags: Sequence[str], registry: str = "", runner: Runner = run
) -> bool:
    """Tell whether cosign accepts the image without reaching Sigstore."""
    split(image)
    with tempfile.TemporaryDirectory() as home:
        env = offline_env(home, os.environ)
        if registry:
            env["NO_PROXY"] += f",{registry}"
        return runner(["cosign", "verify", *flags, image], env) == 0


def _request(url: str, body: bytes | None = None, kind: str = INDEX) -> bytes:
    header = "Accept" if body is None else "Content-Type"
    method = "GET" if body is None else "PUT"
    if not url.startswith(("http://localhost:", "http://127.0.0.1:")):
        raise OfflineError("the drill writes only to a registry on this machine")
    request = urllib.request.Request(  # noqa: S310
        url, data=body, method=method, headers={header: kind}
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=30) as answer:
        return bytes(answer.read())


def tamper(image: str) -> tuple[str, Callable[[], None]]:
    """Store a changed copy of an image; return its name and how to steal signatures."""
    repository, digest = split(image)
    host, _, name = repository.partition("/")
    base = f"http://{host}/v2/{name}/manifests"
    changed = json.loads(_request(f"{base}/sha256:{digest}"))
    changed["annotations"] = {"tampered": "true"}
    body = json.dumps(changed).encode()
    other = hashlib.sha256(body).hexdigest()
    _request(f"{base}/sha256:{other}", body)

    def steal() -> None:
        signatures = _request(f"{base}/sha256-{digest}")
        _request(f"{base}/sha256-{other}", signatures)

    return f"{repository}@sha256:{other}", steal


def drill(
    image: str,
    registry: str,
    signing: Path,
    foreign: Path,
    repository: str,
    runner: Runner = run,
) -> list[str]:
    """Run every case on a local registry and return the ones that went wrong."""
    if LOCAL_RE.fullmatch(registry) is None:
        raise OfflineError("the drill needs a registry such as localhost:5000")
    name = split(image)[0].rpartition("/")[2]
    copy = mirror(image, f"{registry}/offline-drill/{name}", runner)
    fake, steal = tamper(copy)
    owner = key_flags(signing)
    keyless = keyless_flags(signing, repository)
    other = keyless_flags(signing, f"{repository}-other")
    results = [
        ("the key of the owner", True, verified(copy, owner, runner=runner)),
        (
            "the keyless signature, whose certificate expired long ago",
            True,
            verified(copy, keyless, runner=runner),
        ),
        (
            "the keyless signature for the repository of another service",
            False,
            verified(copy, other, runner=runner),
        ),
        (
            "a foreign key",
            False,
            verified(copy, key_flags(signing, foreign), runner=runner),
        ),
        ("a changed image", False, verified(fake, owner, runner=runner)),
    ]
    steal()
    stolen = verified(fake, owner, runner=runner)
    results.append(
        ("a changed image with the signatures of the real one", False, stolen)
    )
    for case, wanted, got in results:
        word = "accepted" if got else "refused"
        print(f"{'ok' if got is wanted else 'FAIL'}: {case} is {word}")
    return [case for case, wanted, got in results if got is not wanted]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--signing", type=Path, default=SIGNING)
    commands = parser.add_subparsers(dest="command", required=True)
    copy = commands.add_parser("mirror", help="copy an image with its signatures")
    copy.add_argument("--to", required=True, help="repository in your registry")
    check = commands.add_parser("verify", help="check an image without Sigstore")
    check.add_argument("--registry", default="", help="host of your registry")
    check.add_argument(
        "--keyless",
        metavar="VilnaCRM-Org/REPOSITORY",
        help="check the certificate of this service instead of the key",
    )
    test = commands.add_parser("drill", help="prove the checks on a local registry")
    test.add_argument("--registry", default="localhost:5000")
    test.add_argument("--foreign-key", type=Path, required=True)
    test.add_argument("--repository", required=True, help="source of the image")
    for command in (copy, check, test):
        command.add_argument("--image", required=True)
    return parser


def _execute(args: argparse.Namespace) -> int:
    if args.command == "mirror":
        print(mirror(args.image, args.to))
        return 0
    if args.command == "drill":
        cases = (args.registry, args.signing, args.foreign_key, args.repository)
        return 1 if drill(args.image, *cases) else 0
    flags = key_flags(args.signing)
    if args.keyless is not None:
        flags = keyless_flags(args.signing, args.keyless)
    good = verified(args.image, flags, args.registry)
    print("verified" if good else "NOT verified: do not run this image")
    return 0 if good else 1


def main(argv: Sequence[str] | None = None) -> int:
    """Run one command; every problem ends with a message and exit code 1."""
    try:
        return _execute(_parser().parse_args(argv))
    except (OfflineError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
