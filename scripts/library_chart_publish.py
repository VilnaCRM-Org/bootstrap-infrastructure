#!/usr/bin/env python3
"""Publish the vilna-service library chart to an OCI registry (S7.11).

The workflow stays thin and calls this helper, which is also what the
local-registry test runs. It does five things:

1. Packages the chart deterministically. ``helm package`` stamps the build time,
   so the archive is rebuilt with sorted entries, fixed owner, mode and mtime and
   a gzip header without name or time. The same commit gives the same bytes with
   the same Python, zlib and Helm; an upgrade of any of them can change the bytes
   and then the next publish of an existing version fails with "bump version".
2. Rebuilds the expected OCI manifest: it pushes the package to a scratch
   registry with ``helm push`` and reads the digest. The package file time is
   fixed, which Helm copies into the ``created`` annotation, so the digest is a
   function of the chart content alone.
3. Asks the target registry whether the version exists. An unambiguous 404 means
   absent. A 401 or 403 is ambiguous: only the GitHub Packages API answering 404
   then counts as absent. That cannot overwrite a version: a token that cannot see
   a package cannot push to it either, and the version is looked up again right
   before the push.
4. Pushes a new version. An existing version must have exactly the expected
   manifest digest (same config, layers and annotations), otherwise the run fails
   with "bump version". Nothing is ever signed unless the digest is the expected
   one.
5. Signs only what is missing (the key signature, and the keyless one when
   enabled) and verifies both.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import subprocess  # nosec B404
import sys
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
DIGEST = re.compile(r"^Digest: (sha256:[0-9a-f]{64})$", re.MULTILINE)
TAG_LAG = re.compile(
    r'^Error: failed to perform "Tag" on destination: '
    r"(sha256:[0-9a-f]{64}): not found$",
    re.MULTILINE,
)
# Pauses (seconds) before the 2nd, 3rd and 4th ``helm push``: 4 attempts in all.
PUSH_PAUSES = (5, 15, 45)
SEMVER = re.compile(r"^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$", re.ASCII)
CHART_NAME = "vilna-service"
# Helm copies the archive file time into the OCI "created" annotation. A fixed
# time (2000-01-01) keeps the manifest digest a function of the chart content, so
# a later commit that leaves the chart unchanged still reproduces it.
PACKAGE_EPOCH = 946684800
# cosign words an unsigned digest differently across versions and commands.
NO_SIGNATURE = re.compile(
    r"no matching signatures|no matching attestations|no signatures found",
    re.IGNORECASE,
)
# Secrets that only specific commands may see: the key and its password go to
# the key-based cosign sign, the registry token to in-process registry requests.
KEY_SECRETS = ("COSIGN_PRIVATE_KEY", "COSIGN_PASSWORD")
TOKEN_SECRETS = ("REGISTRY_USER", "REGISTRY_PASSWORD")
ABSENT_CODES = frozenset({"MANIFEST_UNKNOWN", "NAME_UNKNOWN"})
MANIFEST_TYPES = ", ".join(
    (
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    )
)
Runner = Callable[..., Any]
Fetch = Callable[[str, dict[str, str]], tuple[int, dict[str, str], bytes]]


class TagLag(Exception):
    """``helm push`` stored the manifest but the registry did not find it to tag."""

    def __init__(self, digest: str, detail: str):
        super().__init__(detail)
        self.digest = digest


class PublishError(Exception):
    """A condition that stops the publish; the message is safe to print."""


def _safe(text: str) -> str:
    return CONTROL.sub("", text)


def _tail(text: str) -> str:
    """Keep the end of tool output: cosign prints a long notice before the error."""
    return _safe(text.strip())[-400:]


def _run(argv: Sequence[str], **kwargs: Any) -> Any:
    return subprocess.run(  # nosec B603
        list(argv), capture_output=True, text=True, check=False, **kwargs
    )


def _fetch(url: str, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
    """GET without following the registry's own error handling."""
    parts = urllib.parse.urlsplit(url)
    local = parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost")
    if parts.scheme != "https" and not local:
        raise PublishError(f"refusing a non-TLS request to {_safe(url)}")
    request = urllib.request.Request(url, headers=headers)  # noqa: S310  # nosec B310
    try:
        with urllib.request.urlopen(request, timeout=30) as reply:  # noqa: S310  # nosec B310
            return (
                reply.status,
                {k.lower(): v for k, v in reply.headers.items()},
                reply.read(),
            )
    except urllib.error.HTTPError as exc:
        body = exc.read()
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, body


@dataclass(frozen=True)
class Package:
    """The deterministic chart archive."""

    name: str
    version: str
    path: Path
    layer: str


@dataclass(frozen=True)
class Config:
    """Everything the publish needs; secrets come from the environment."""

    chart_dir: Path
    work: Path
    registry: str
    scratch: str
    public_key: Path
    plain_http: bool = False
    keyless: bool = True
    identity: str = ""
    repository: str = ""
    packages_org: str = ""
    repo_path: str = "charts"


class Registry:
    """Minimal OCI registry client for manifest lookups with bearer auth."""

    def __init__(self, host: str, plain_http: bool, fetch: Fetch, env: dict[str, str]):
        self.host = host
        self.plain_http = plain_http
        self.base = f"{'http' if plain_http else 'https'}://{host}"
        self.fetch = fetch
        self.user = env.get("REGISTRY_USER", "")
        self.password = env.get("REGISTRY_PASSWORD", "")

    def _token(self, challenge: str) -> dict[str, str]:
        fields = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
        realm = fields.get("realm", "")
        self._pin_realm(realm)
        query = urllib.parse.urlencode(
            {k: v for k, v in fields.items() if k in ("service", "scope")}
        )
        headers = {}
        if self.user:
            pair = f"{self.user}:{self.password}".encode()
            headers["Authorization"] = "Basic " + base64.b64encode(pair).decode()
        status, _, body = self.fetch(f"{realm}?{query}", headers)
        if status != 200:
            return {}
        token = json.loads(body).get("token") or json.loads(body).get("access_token")
        return {"Authorization": f"Bearer {token}"} if token else {}

    def _pin_realm(self, realm: str) -> None:
        """Send credentials only to the registry's own token endpoint.

        The realm comes from a response header. It must be HTTPS on the registry
        host (ghcr.io); the plain-HTTP scratch registry of the tests may use HTTP
        on its own host and port.
        """
        parts = urllib.parse.urlsplit(realm)
        try:
            port = parts.port
        except ValueError:
            port = -1
        if self.plain_http:
            allowed = parts.scheme == "http" and parts.netloc == self.host
        else:
            own = parts.hostname == self.host.split(":")[0]
            allowed = parts.scheme == "https" and own and port in (None, 443)
        if not allowed:
            raise PublishError(
                f"refusing a token realm outside the registry host {self.host}"
            )

    def manifest(self, path: str, tag: str) -> tuple[int, dict[str, str], bytes]:
        """GET a manifest, answering one bearer challenge."""
        url = f"{self.base}/v2/{path}/manifests/{tag}"
        headers: dict[str, str] = {"Accept": MANIFEST_TYPES}
        status, reply, body = self.fetch(url, headers)
        challenge = reply.get("www-authenticate", "")
        if status == 401 and challenge.lower().startswith("bearer "):
            headers.update(self._token(challenge))
            status, reply, body = self.fetch(url, headers)
        return status, reply, body

    def lookup(self, path: str, tag: str) -> str | None:
        """Return the manifest digest, None when absent, or raise when ambiguous."""
        status, reply, body = self.manifest(path, tag)
        if status == 200:
            digest = reply.get("docker-content-digest") or (
                "sha256:" + hashlib.sha256(body).hexdigest()
            )
            return digest
        if status == 404 and _error_codes(body) & ABSENT_CODES:
            return None
        raise AmbiguousRegistry(status)


class AmbiguousRegistry(PublishError):
    """The registry's answer neither shows nor excludes the version."""

    def __init__(self, status: int):
        super().__init__(f"the registry answered {status}")
        self.status = status


def _error_codes(body: bytes) -> set[str]:
    try:
        errors = json.loads(body).get("errors", [])
    except (ValueError, AttributeError):
        return set()
    return {item.get("code", "") for item in errors if isinstance(item, dict)}


def deterministic_archive(unpacked: Path, name: str) -> bytes:
    """Return a gzip tar of ``unpacked/name`` that depends only on the content.

    Entries are sorted by name; owner, group, mtime and mode are fixed (0755 for
    directories, 0644 for files), so file order, modes and owners of the source
    tree do not change the bytes.
    """
    root = unpacked / name
    paths = sorted(
        [root, *root.rglob("*")], key=lambda item: item.relative_to(unpacked).as_posix()
    )
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for path in paths:
            info = tar.gettarinfo(
                str(path), arcname=path.relative_to(unpacked).as_posix()
            )
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mtime = 0
            info.mode = 0o755 if info.isdir() else 0o644
            info.pax_headers = {}
            if info.isfile():
                with path.open("rb") as handle:
                    tar.addfile(info, handle)
            else:
                tar.addfile(info)
    out = io.BytesIO()
    with gzip.GzipFile(
        fileobj=out, mode="wb", mtime=0, filename="", compresslevel=9
    ) as z:
        z.write(buffer.getvalue())
    return out.getvalue()


class Publisher:
    """Runs the publish with injectable process and network access."""

    def __init__(
        self,
        config: Config,
        runner: Runner = _run,
        fetch: Fetch = _fetch,
        env: dict[str, str] | None = None,
        pause: Callable[[float], None] = time.sleep,
    ):
        self.config = config
        self.pause = pause
        self.run = runner
        self.fetch = fetch
        self.env = dict(os.environ if env is None else env)

    def _clean_env(self) -> dict[str, str]:
        """The environment without the key, its password and the registry token."""
        drop = {*KEY_SECRETS, *TOKEN_SECRETS}
        return {k: v for k, v in self.env.items() if k not in drop}

    def _tool(self, argv: Sequence[str], error: str) -> Any:
        result = self.run(argv, env=self._clean_env())
        if result.returncode != 0:
            detail = _tail(result.stderr or result.stdout or "")
            raise PublishError(f"{error}: {detail}")
        return result

    def package(self) -> Package:
        """Build the deterministic archive of the chart."""
        meta = yaml.safe_load((self.config.chart_dir / "Chart.yaml").read_text("utf-8"))
        name, kind, version = meta.get("name"), meta.get("type"), meta.get("version")
        if name != CHART_NAME:
            raise PublishError(f"the chart name must be {CHART_NAME}")
        if kind != "library":
            raise PublishError("the chart type must be library")
        if not (isinstance(version, str) and SEMVER.fullmatch(version)):
            raise PublishError("the chart version must be a semantic version")
        if any(p.is_symlink() for p in self.config.chart_dir.rglob("*")):
            raise PublishError("the chart directory must not contain symbolic links")
        raw, unpacked = self.config.work / "raw", self.config.work / "unpacked"
        for folder in (raw, unpacked):
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir(parents=True)
        self._tool(
            ["helm", "package", str(self.config.chart_dir), "--destination", str(raw)],
            "helm package failed",
        )
        archive = raw / f"{name}-{version}.tgz"
        if not archive.is_file():
            raise PublishError(f"helm package did not write {archive.name}")
        with tarfile.open(archive) as tar:
            tar.extractall(unpacked, filter="data")  # nosec B202
        path = self.config.work / f"{name}-{version}.tgz"
        path.write_bytes(deterministic_archive(unpacked, name))
        os.utime(path, (PACKAGE_EPOCH, PACKAGE_EPOCH))
        layer = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
        return Package(str(name), version, path, layer)

    def _push(self, package: Package, host: str, plain_http: bool) -> str:
        argv = [
            "helm",
            "push",
            str(package.path),
            f"oci://{host}/{self.config.repo_path}",
        ]
        if plain_http:
            argv.append("--plain-http")
        result = self.run(argv, env=self._clean_env())
        if result.returncode != 0:
            detail = (result.stderr or "") + (result.stdout or "")
            lag = TAG_LAG.search(detail)
            if lag:
                raise TagLag(lag.group(1), _tail(detail))
            raise PublishError(f"helm push failed: {_tail(detail)}")
        digests = DIGEST.findall((result.stderr or "") + (result.stdout or ""))
        if len(digests) != 1:
            raise PublishError("helm push did not report exactly one digest")
        return digests[0]

    def _push_published(self, package: Package) -> str:
        """Push to the target registry; repeat only when the registry lags.

        GHCR can answer 404 to the tag request right after it created a new
        package, although the manifest was just stored by digest. Helm reports
        exactly ``failed to perform "Tag" on destination: <digest>: not found``.
        Nothing else is repeated. Before each repeat the version is looked up:
        a tag that appeared with other content stops the run (a version is never
        overwritten); a tag with this manifest means the earlier attempt landed.
        An untagged manifest does not publish a version, and the same push is
        content-addressed, so a repeat stores the same bytes.
        """
        pauses = iter(PUSH_PAUSES)
        while True:
            try:
                return self._push(package, self.config.registry, self.config.plain_http)
            except TagLag as lag:
                published = self.lookup(package)
                if published == lag.digest:
                    return lag.digest
                if published is not None:
                    raise PublishError(
                        f"version {package.version} appeared with a different manifest "
                        f"({published}) while the push was repeated; bump version"
                    ) from lag
                pause = next(pauses, None)
                if pause is None:
                    raise PublishError(
                        f"helm push failed after {len(PUSH_PAUSES) + 1} attempts: {lag}"
                    ) from lag
                self.pause(pause)

    def expected_digest(self, package: Package) -> str:
        """Rebuild the manifest from this commit in the scratch registry."""
        return self._push(package, self.config.scratch, True)

    def _registry(self) -> Registry:
        host = self.config.registry.split("/", 1)[0]
        return Registry(host, self.config.plain_http, self.fetch, self.env)

    def _path(self, package: Package) -> str:
        """Repository path of the chart inside the registry host."""
        prefix = self.config.registry.partition("/")[2]
        parts = [prefix, self.config.repo_path, package.name]
        return "/".join(part for part in parts if part)

    def lookup(self, package: Package) -> str | None:
        """Return the digest of the published version, or None when absent."""
        try:
            return self._registry().lookup(self._path(package), package.version)
        except AmbiguousRegistry as exc:
            if not self._package_absent(package, exc.status):
                raise PublishError(
                    f"could not tell whether version {package.version} is already "
                    f"published (registry {exc.status}, Packages API not 404)"
                ) from exc
            return None

    def _package_absent(self, package: Package, status: int) -> bool:
        """Only the Packages API answering 404 shows an absent package."""
        org = self.config.packages_org
        if not org or status not in (401, 403):
            return False
        name = urllib.parse.quote(f"{self.config.repo_path}/{package.name}", safe="")
        url = f"https://api.github.com/orgs/{org}/packages/container/{name}"
        headers = {"Accept": "application/vnd.github+json"}
        token = self.env.get("REGISTRY_PASSWORD", "")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return self.fetch(url, headers)[0] == 404

    def _verify(self, reference: str, keyless: bool) -> bool:
        """Return True when the signature verifies, False when it is missing."""
        argv = ["cosign", "verify"]
        if keyless:
            argv += [
                "--certificate-oidc-issuer",
                "https://token.actions.githubusercontent.com",
                "--certificate-identity",
                self.config.identity,
                "--certificate-github-workflow-repository",
                self.config.repository,
            ]
        else:
            argv += ["--key", str(self.config.public_key)]
        result = self.run([*argv, reference], env=self._clean_env())
        if result.returncode == 0:
            return True
        text = result.stderr or ""
        if NO_SIGNATURE.search(text):
            return False
        raise PublishError(f"verification failed: {_tail(text)}")

    def _sign(self, reference: str, keyless: bool) -> None:
        argv = ["cosign", "sign", "--yes"]
        env = self._clean_env()
        if not keyless:
            argv += ["--key", "env://COSIGN_PRIVATE_KEY"]
            env.update({k: self.env[k] for k in KEY_SECRETS if k in self.env})
        result = self.run([*argv, reference], env=env)
        if result.returncode != 0:
            raise PublishError(f"cosign sign failed: {_tail(result.stderr or '')}")

    def sign_missing(self, package: Package, digest: str, expected: str) -> None:
        """Sign what is missing of a digest that equals the expected manifest."""
        if digest != expected:
            raise PublishError(
                "refusing to sign a manifest that is not the expected one"
            )
        reference = (
            f"{self.config.registry}/{self.config.repo_path}/{package.name}@{digest}"
        )
        modes = [False, True] if self.config.keyless else [False]
        for keyless in modes:
            if not self._verify(reference, keyless):
                self._sign(reference, keyless)
            if not self._verify(reference, keyless):
                raise PublishError("the signature does not verify after signing")

    def publish(self) -> dict[str, str]:
        """Run the whole publish and return the outputs."""
        package = self.package()
        expected = self.expected_digest(package)
        digest = self.lookup(package)
        if digest is None:
            if self.lookup(package) is not None:
                raise PublishError("the version appeared while this run was starting")
            pushed = self._push_published(package)
            if pushed != expected:
                raise PublishError("the pushed manifest is not the rebuilt manifest")
            digest, state = pushed, "pushed"
        elif digest != expected:
            raise PublishError(
                f"version {package.version} is already published with a different "
                f"manifest ({digest}; this commit builds {expected}); bump version "
                f"in {self.config.chart_dir}/Chart.yaml"
            )
        else:
            state = "published"
        self.sign_missing(package, digest, expected)
        return {"version": package.version, "digest": digest, "state": state}


def install_cosign(pins: Path, dest: Path, opener: Callable[[str], bytes]) -> Path:
    """Download the pinned cosign into ``dest`` after verifying its sha256."""
    pin = yaml.safe_load(pins.read_text(encoding="utf-8"))["tools"]["cosign"]
    version, sha256 = pin["version"], pin["sha256"]["linux-amd64"]
    if not (
        re.fullmatch(r"\d+\.\d+\.\d+", str(version), re.ASCII)
        and re.fullmatch(r"[0-9a-f]{64}", str(sha256))
    ):
        raise PublishError("the cosign pin is malformed")
    url = f"https://github.com/sigstore/cosign/releases/download/v{version}/cosign-linux-amd64"
    data = opener(url)
    if hashlib.sha256(data).hexdigest() != sha256:
        raise PublishError("the cosign download does not match the pinned sha256")
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / "cosign"
    target.write_bytes(data)
    target.chmod(0o755)
    return target


def registry_image(pins: Path) -> str:
    """Return the pinned registry image reference."""
    pin = yaml.safe_load(pins.read_text(encoding="utf-8"))["build_images"]["registry"]
    return f"{pin['image']}:{pin['tag']}@{pin['digest']}"


def _download(url: str) -> bytes:
    if not url.startswith("https://"):
        raise PublishError("downloads must use https")
    with urllib.request.urlopen(url, timeout=120) as reply:  # noqa: S310  # nosec B310
        return reply.read()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="library_chart_publish")
    sub = parser.add_subparsers(dest="command", required=True)
    cosign = sub.add_parser("install-cosign")
    cosign.add_argument("--pins", required=True)
    cosign.add_argument("--dest", required=True)
    image = sub.add_parser("registry-image")
    image.add_argument("--pins", required=True)
    publish = sub.add_parser("publish")
    for flag in ("chart-dir", "work", "registry", "scratch", "public-key"):
        publish.add_argument(f"--{flag}", required=True)
    publish.add_argument("--plain-http", action="store_true")
    publish.add_argument("--no-keyless", action="store_true")
    publish.add_argument("--identity", default="")
    publish.add_argument("--repository", default="")
    publish.add_argument("--packages-org", default="")
    publish.add_argument("--github-output", default="")
    return parser


def _publish_command(args: argparse.Namespace) -> int:
    config = Config(
        chart_dir=Path(args.chart_dir),
        work=Path(args.work),
        registry=args.registry,
        scratch=args.scratch,
        public_key=Path(args.public_key),
        plain_http=args.plain_http,
        keyless=not args.no_keyless,
        identity=args.identity,
        repository=args.repository,
        packages_org=args.packages_org,
    )
    outputs = Publisher(config).publish()
    lines = "".join(f"{key}={value}\n" for key, value in outputs.items())
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as handle:
            handle.write(lines)
    print(lines, end="")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI; return 1 when the publish must stop."""
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "install-cosign":
            print(install_cosign(Path(args.pins), Path(args.dest), _download))
        elif args.command == "registry-image":
            print(registry_image(Path(args.pins)))
        else:
            return _publish_command(args)
    except (PublishError, OSError, KeyError, ValueError, yaml.YAMLError) as exc:
        print(f"::error::{_safe(str(exc))}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
