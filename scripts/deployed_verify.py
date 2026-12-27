"""The checks around the suites of ``deployed-verify.yml`` (S37.3, issue 729).

* ``plan`` turns the declared suites into the matrix and waits until the site serves the
  release that is expected. The site names only a commit; ``release.yaml`` says which
  image digest belongs to it. With the shadow token it asks the canary instead of the
  version of the visitors (docs/shadow-canary.md). In prod it takes out the suites that
  write, and lists the service as untested, while it has no synthetic tenant (S37.17).
* ``check`` asks the site once more after the suites, so that a result never mixes two
  releases.
* ``scan`` refuses a report that holds the shadow token, or a request with one of our
  headers to a foreign host. It runs before the report is published.

Standard library only: nothing is installed next to the suites of a service.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import io
import json
import lzma
import os
import re
import sys
import time
import zipfile
import zlib
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from _release_history import Releases
from _release_http import GitHub, HttpError, Opener, default_opener
from _site_probe import SITES, StateError, observe
from prod_branch import PROD_BRANCH
from release_pr import RefusedError
from release_record import RecordError, ReleaseRecord

TARGET_RE = re.compile(r"[a-z0-9][a-z0-9_-]*")
MAX_SUITES = 20
# A target with this end runs only the specs with the tag @prod-safe. The name is asked
# for instead of a filter, so a repository without such specs fails and never runs all.
PROD_SUFFIX = "-prod-safe"
# The same for a shadow canary: the target must send the token, or it would test the
# version of the visitors and pass without having seen the canary.
SHADOW_SUFFIX = "-shadow"
TOKEN_RE = re.compile(r"[0-9a-f]{64}")
# Services that keep no data of a tenant, so nothing of them waits for one.
WITHOUT_TENANTS = frozenset({"crm", "website"})
# The services with a synthetic tenant (docs/qa-hooks.md, "Synthetic tenants"), none so
# far: service, environment, and a path of the gateway that ends with /{id} and belongs
# to a tenant that is not synthetic. The refusal test sends its delete there. The entry
# stands here and not in the caller, so that no service can say it of itself.
SYNTHETIC_TENANTS: Mapping[str, Mapping[str, str]] = {}
PAUSE = 60
# The relay of the flags is an own host of the same environment (epic E37).
RELAYS = {"test": "flags.vilnacrmtest.com", "prod": "flags.vilnacrm.com"}
SHADOW = "x-vilna-shadow"
HEADERS = frozenset({SHADOW, "x-vilna-synthetic", "x-vilna-variant"})
MAX_FILE = 256 * 1024 * 1024
MAX_DEPTH = 3
UNREADABLE = (
    zipfile.BadZipFile,
    zlib.error,
    lzma.LZMAError,
    EOFError,
    RuntimeError,
    OSError,
    ValueError,
)
# gzip, bzip2, xz and zstd.
PACKED = (b"\x1f\x8b", b"BZh", b"\xfd7zXZ", b"\x28\xb5\x2f\xfd")
# The HTML report of Playwright holds its data as a zip file in a script element.
EMBEDDED = re.compile(rb"data:application/zip;base64,([A-Za-z0-9+/=]+)")
LOGS = (".har", ".trace", ".network", ".json", ".jsonl", ".ndjson")


class LeakError(Exception):
    """A report may not be published; the message never repeats what was found."""


# ---------------------------------------------------------------------- plan


def _names(text: str, least: int = 1) -> list[str]:
    """Return the declared targets; refuse anything that is not a list of names."""
    try:
        names = json.loads(text)
    except ValueError:
        names = None
    if not isinstance(names, list) or not least <= len(names) <= MAX_SUITES:
        raise RefusedError(
            f"suites must be a JSON list of {least} to {MAX_SUITES} targets"
        )
    if not all(isinstance(name, str) and TARGET_RE.fullmatch(name) for name in names):
        raise RefusedError("a suite must be one make target of [a-z0-9_-]")
    if len(set(names)) != len(names):
        raise RefusedError("a suite is named twice")
    return names


def suites(text: str, profile: str, shadow: bool = False) -> list[str]:
    """Return the make targets to run."""
    end = SHADOW_SUFFIX if shadow else ""
    end += PROD_SUFFIX if profile == "prod" else ""
    return [name + end for name in _names(text)]


def untested(service: str, profile: str, api: Sequence[str]) -> str:
    """Say why a run in prod does not test the service, or return an empty text."""
    if profile != "prod":
        return ""
    if not api:
        # A backend that names none would pass without one test of its interface.
        return "" if service in WITHOUT_TENANTS else "it names no suite in api-suites"
    if SYNTHETIC_TENANTS.get(service, {}).get("prod"):
        return ""
    return f"it has no synthetic tenant in prod, so these did not run: {list(api)}"


def expected(
    github: GitHub, service: str, profile: str, commit: str
) -> ReleaseRecord | None:
    """Return the release that the environment should serve, ``None`` without one.

    Test follows the release file at the commit of the caller, prod its own branch.
    """
    releases = Releases(github, service)
    if profile == "prod":
        head = github.branch(releases.repo, PROD_BRANCH)
        return releases.record(head) if head else None
    return releases.record(commit)


def shadowed(opener: Opener, token: str) -> Opener:
    """Return an opener for the site that sends the shadow token, if there is one."""
    if not token:
        return opener

    def call(request: Any, **options: Any) -> Any:
        request.add_header(SHADOW, token)
        return opener(request, **options)

    return call


def await_commit(
    opener: Opener,
    hosts: Sequence[str],
    commit: str,
    wait: int,
    sleep: Callable[[float], None],
    strict: bool = False,
) -> None:
    """Return when every host serves ``commit``; raise after ``wait`` seconds.

    With ``strict`` another commit raises at once, and only a lost answer is waited for.
    """
    left = wait
    while True:
        try:
            seen = observe(opener, hosts)
            problem = "" if seen == commit else f"the site serves {seen}"
            if problem and strict:
                raise RefusedError(problem)
        except StateError as error:
            problem = str(error)
        if not problem:
            return
        if left < PAUSE:
            raise RefusedError(f"the site does not serve {commit}: {problem}")
        print(f"not yet: {problem}", flush=True)
        sleep(PAUSE)
        left -= PAUSE


def _chosen(args: argparse.Namespace, shadow: bool) -> tuple[list[str], str]:
    """Return the targets that run, and why the service is untested or an empty text."""
    names = suites(args.suites, args.profile, shadow)
    api = _names(args.api_suites, 0)
    if set(api) & set(_names(args.suites)):
        raise RefusedError("a suite is named in suites and in api-suites")
    reason = untested(args.service, args.profile, api)
    if api and not reason:
        names += suites(args.api_suites, args.profile, shadow)
    return names, reason


def _without_site(args: argparse.Namespace, reason: str) -> None:
    """List a service in prod whose site nobody has named here; refuse it in test."""
    if args.profile != "prod":
        raise RefusedError(f"no site of {args.service} is in scripts/_site_probe.py")
    _nothing(args, reason or "its site is not in scripts/_site_probe.py")


def _nothing(args: argparse.Namespace, reason: str) -> None:
    """Start no suite, and list the service as untested when there is a reason."""
    if reason:
        print(f"\n**Untested: {args.service}**, {reason}")
    found = {"suites": "[]", "untested": "true" if reason else ""}
    _output(args.github_output, dict.fromkeys(OUTPUTS, "") | found)


def _plan(args: argparse.Namespace, github: GitHub, site: Opener, shadow: bool) -> None:
    names, reason = _chosen(args, shadow)
    if args.service not in SITES:
        _without_site(args, reason)
        return
    record = expected(github, args.service, args.profile, args.commit)
    if record is None and not args.digest:
        print(f"{args.profile} has no release of {args.service}; nothing to verify")
        _nothing(args, reason)
        return
    if record is None or args.digest not in {"", record.image_digest}:
        raise RefusedError(f"{args.profile} should not serve the digest of this run")
    hosts = SITES[args.service][args.profile]
    if args.target_host not in {"", *hosts}:
        raise RefusedError(f"the target host is no host of {args.service}")
    await_commit(site, hosts, record.source_sha, args.wait * 60, time.sleep)
    host = args.target_host or hosts[0]
    print(f"{host} serves {record.source_sha}, image {record.image_digest}")
    if reason:
        print(f"\n**Untested: {args.service}**, {reason}")
    refusal = SYNTHETIC_TENANTS.get(args.service, {}).get(args.profile, "")
    values = (json.dumps(names), record.source_sha, f"https://{host}")
    found = (*values, "true" if reason else "", refusal)
    _output(args.github_output, dict(zip(OUTPUTS, found, strict=True)))


# What the jobs of the workflow get: `untested` is true or empty, `refusal` a path or
# empty.
OUTPUTS = ("suites", "commit", "url", "untested", "refusal")


def _output(path: Path, values: Mapping[str, str]) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.writelines(f"{key}={value}\n" for key, value in values.items())


# ---------------------------------------------------------------------- scan


def _requests(value: Any) -> Iterator[tuple[str, set[str]]]:
    """Yield address and header names of every request in a log, however deep."""
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, dict):
            stack.extend(item.values())
            if isinstance(item.get("url"), str):
                yield item["url"], _header_names(item.get("headers"))


def _header_names(headers: Any) -> set[str]:
    if isinstance(headers, dict):
        return {str(name).lower() for name in headers}
    if isinstance(headers, list):
        return {
            str(item.get("name")).lower() for item in headers if isinstance(item, dict)
        }
    return set()


def _documents(name: str, data: bytes) -> Iterator[Any]:
    """Yield the JSON documents of a log: one file, or one per line."""
    try:
        yield json.loads(data)
        return
    except (ValueError, RecursionError):
        if name.endswith(".har"):
            raise LeakError(f"{name} cannot be read") from None
    for line in data.splitlines():
        if line.strip():
            try:
                yield json.loads(line)
            except (ValueError, RecursionError):
                raise LeakError(f"{name} cannot be read") from None


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def _stays(url: str, allowed: set[str]) -> bool:
    """Return whether a request goes to our hosts; a bare path stays on the site."""
    if "\\" in url:
        # A browser reads it as a slash, and this library does not.
        return False
    path = url.startswith("/") and not url.startswith("//")
    return path or _host(url) in allowed


def _members(name: str, data: bytes) -> Iterator[tuple[str, bytes]]:
    """Yield the files of a zip file, each within the limit of size."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if sum(entry.file_size for entry in entries) > MAX_FILE:
                raise LeakError(f"{name} is too large to be checked")
            for entry in entries:
                yield f"{name}!{entry.filename}", archive.read(entry)
    except UNREADABLE:
        raise LeakError(f"{name} cannot be read") from None


def _packed(name: str, data: bytes) -> Iterator[tuple[str, bytes]]:
    """Yield the files that are packed into this one."""
    if data.startswith(PACKED):
        raise LeakError(f"{name} is packed in a way that is not checked")
    if name.endswith(".zip") or zipfile.is_zipfile(io.BytesIO(data)):
        yield from _members(name, data)
    for number, match in enumerate(EMBEDDED.finditer(data)):
        try:
            inner = base64.b64decode(match.group(1), validate=True)
        except binascii.Error:
            raise LeakError(f"{name} cannot be read") from None
        yield from _members(f"{name}#{number}", inner)


def _holds(data: bytes, token: str) -> bool:
    """Return whether the token is there: as text in any case, in UTF-16 or base64."""
    text, lower = token.encode(), data.lower()
    # Without its last byte the form of UTF-16 fits both byte orders.
    if any(form in lower for form in (text, token.encode("utf-16-le")[:-1])):
        return True
    # Base64 packs three bytes into four characters, so a text has three forms. The
    # first and the last characters depend on the neighbours and are left out.
    for shift in range(3):
        packed = base64.b64encode(bytes(shift) + text)
        if packed[-(-shift * 8 // 6) : (shift + len(text)) * 8 // 6] in data:
            return True
    return False


def inspect(name: str, data: bytes, token: str, allowed: set[str], depth: int) -> None:
    """Raise when one file holds the token or shows a header that left our hosts."""
    if token and _holds(data, token):
        raise LeakError(f"{name} holds the shadow token")
    if name.lower().endswith(LOGS):
        for document in _documents(name.lower(), data):
            for url, headers in _requests(document):
                if headers & HEADERS and not _stays(url, allowed):
                    raise LeakError(f"{name} shows our headers on {_host(url)!r}")
    for inner, content in _packed(name, data):
        if depth == MAX_DEPTH:
            raise LeakError(f"{name} is packed too deeply to be checked")
        inspect(inner, content, token, allowed, depth + 1)


def scan(roots: Sequence[Path], token: str, allowed: set[str]) -> int:
    """Inspect every file below ``roots``; return how many there were."""
    count = 0
    for root in roots:
        # A single file is a report too. A link could show a file from elsewhere.
        for path in [root, *sorted(root.rglob("*"))]:
            if path.is_symlink():
                raise LeakError(f"{path} is a link")
            if not path.is_file():
                continue
            if path.stat().st_size > MAX_FILE:
                raise LeakError(f"{path} is too large to be checked")
            inspect(str(path), path.read_bytes(), token, allowed, 0)
            count += 1
    return count


def report_paths(text: str, base: Path) -> list[Path]:
    """Return the report paths, one per line, that lie inside ``base``."""
    found = []
    for line in filter(None, (item.strip() for item in text.splitlines())):
        path = base / line
        # The upload reads these lines too, and would expand `~`, `*` and a backslash.
        plain = re.fullmatch(r"[A-Za-z0-9._/-]+", line)
        if not plain or base.resolve() not in path.resolve().parents:
            raise LeakError("a report path must name one path inside the repository")
        found.append(path)
    return found


# ---------------------------------------------------------------------- main


def _service(text: str) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", text):
        raise argparse.ArgumentTypeError("not a name of a repository")
    return text


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Checks around the deployed suites.")
    commands = parser.add_subparsers(dest="command", required=True)
    plan, check, look = (commands.add_parser(n) for n in ("plan", "check", "scan"))
    # Prod lists a service without a site as untested, so the plan takes other names too.
    plan.add_argument("--service", type=_service, required=True)
    for command in (check, look):
        command.add_argument("--service", choices=sorted(SITES), required=True)
    for command in (plan, check, look):
        command.add_argument("--profile", choices=("test", "prod"), required=True)
    for command in (plan, check):
        command.add_argument("--commit", required=True)
    plan.add_argument("--suites", required=True)
    plan.add_argument("--api-suites", default="[]")
    plan.add_argument("--digest", default="")
    plan.add_argument("--target-host", default="")
    plan.add_argument("--wait", type=int, choices=range(0, 121), default=0)
    plan.add_argument("--github-output", type=Path, required=True)
    look.add_argument("--base", type=Path, required=True)
    look.add_argument("--reports", default="")
    return parser


def _run(args: argparse.Namespace, env: Mapping[str, str], opener: Opener) -> None:
    token = env.get("SHADOW_TOKEN", "")
    if token and not TOKEN_RE.fullmatch(token):
        # A line break in it would end in a traceback that shows the token.
        raise RefusedError("the shadow token must be 64 characters of 0-9 and a-f")
    # GitHub is asked without the token of the site.
    site = shadowed(opener, token)
    if args.command == "plan":
        _plan(args, GitHub(env.get("GH_TOKEN", ""), opener), site, bool(token))
        return
    hosts = SITES[args.service][args.profile]
    if args.command == "check":
        await_commit(site, hosts, args.commit, 120, time.sleep, strict=True)
    else:
        allowed = {*hosts, RELAYS[args.profile]}
        paths = report_paths(args.reports, args.base)
        count = scan(paths, token, allowed)
        print(f"{count} report files hold no token and no leaked header")


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] = os.environ,
    opener: Opener | None = None,
) -> int:
    """Run one subcommand; a refusal prints one error line and returns 1."""
    args = _parser().parse_args(argv)
    try:
        _run(args, env, opener or default_opener())
    except (RefusedError, RecordError, HttpError, LeakError) as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
