#!/usr/bin/env python3
"""Refuse a service that depends on the SDK of AWS (S23.5, NFR-24).

A service must run on any cluster. It reaches object storage through the S3 protocol
with a neutral client. The gate reads the dependency and lock files that git tracks, and
in them only the names of what is asked for or installed: a lock file also repeats what
an installed package suggests, and that is no dependency.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess  # nosec B404
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

import tomllib
import yaml

SDK = re.compile(
    r"@aws-sdk/.+|@smithy/.+|aws-(?:sdk|config)(?:-.+)?|aws/aws-sdk-php.*|async-aws/.+"
    r"|github\.com/aws/aws-sdk-go.*|(?:aio)?boto(?:3|core)?|rusoto_.+"
)
PACKAGE_LISTS = ("dependencies", "devDependencies", "optionalDependencies")
CARGO_LISTS = ("dependencies", "dev-dependencies", "build-dependencies")
PYTHON_NAME = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
# pip also takes the address of a repository: git+https://host/boto/boto3@1.0
REPOSITORY = re.compile(
    r"\s*(?:-e\s+)?[a-z+]+://\S*?/([\w.-]+?)(?:\.git)?(?:[@#]\S*)?\s*"
)
SETUP_KEY = re.compile(r"\s*[\w.-]+\s*=(?!=)")
QUOTED = re.compile(r"""['"]([^'"]+)['"]""")

Names = Iterator[str]


def _keys(document: Any, *path: str) -> Names:
    for key in path:
        document = document.get(key, {}) if isinstance(document, Mapping) else {}
    yield from (str(key) for key in document)


def _python(requirement: str) -> str:
    match = REPOSITORY.fullmatch(requirement) or PYTHON_NAME.match(requirement)
    return re.sub(r"[-_.]+", "-", match[1]) if match else ""


def _package_json(text: str) -> Names:
    document = json.loads(text)
    for part in PACKAGE_LISTS:
        for name, version in document.get(part, {}).items():
            yield name
            # An alias: "s3": "npm:aws-sdk@2".
            if str(version).startswith("npm:"):
                yield str(version)[4:].rpartition("@")[0] or str(version)[4:]


def _npm_lock(text: str) -> Names:
    document = json.loads(text)
    for path, entry in document.get("packages", {}).items():
        yield entry.get("name") or path.rpartition("node_modules/")[2]
    yield from _npm_tree(document.get("dependencies", {}))


def _npm_tree(tree: Mapping[str, Any]) -> Names:
    for name, entry in tree.items():
        yield name
        yield from _npm_tree(entry.get("dependencies", {}))


def _bun_lock(text: str) -> Names:
    # JSON with trailing commas; a package is `"path": ["name@version", ...`.
    yield from re.findall(r'\[\s*"((?:@[^"@/]+/)?[^"@]+)@', text)


def _pnpm_lock(text: str) -> Names:
    # pnpm 12 writes two documents: its own dependencies and those of the project.
    for document in yaml.safe_load_all(text):
        if document is None:
            continue
        if not isinstance(document, Mapping):
            raise ValueError("a lock file of pnpm is a map")
        for key in _keys(document, "packages"):
            yield re.sub(r"(?<=.)(?:@|/\d).*", "", key.lstrip("/"))


def _yarn_lock(text: str) -> Names:
    for line in text.splitlines():
        if line and line[0] not in "# ":
            for wanted in line.rstrip(":").replace('"', "").split(", "):
                yield re.sub(r"(?<=.)@.*", "", wanted)
                yield re.sub(r"(?<=.)@.*", "", wanted.partition("@npm:")[2])


def _composer_json(text: str) -> Names:
    document = json.loads(text)
    yield from (*_keys(document, "require"), *_keys(document, "require-dev"))


def _composer_lock(text: str) -> Names:
    document = json.loads(text)
    for part in ("packages", "packages-dev"):
        yield from (item["name"] for item in document.get(part) or [])


def _go_mod(text: str) -> Names:
    for line in text.splitlines():
        yield from line.partition("//")[0].split()


def _cargo_toml(text: str) -> Names:
    document = tomllib.loads(text)
    tables = [document, document.get("workspace", {})]
    for table in (*tables, *document.get("target", {}).values()):
        for part in CARGO_LISTS:
            for name, entry in table.get(part, {}).items():
                yield entry.get("package", name) if isinstance(entry, dict) else name


def _toml_lock(text: str) -> Names:
    yield from (item["name"] for item in tomllib.loads(text).get("package", []))


def _pyproject(text: str) -> Names:
    document = tomllib.loads(text)
    project = document.get("project", {})
    lists = [project.get("dependencies", [])]
    lists += project.get("optional-dependencies", {}).values()
    lists += document.get("dependency-groups", {}).values()
    for wanted in lists:
        yield from (_python(item) for item in wanted if isinstance(item, str))
    tools = document.get("tool", {})
    lists = [tools.get("uv", {}).get("dev-dependencies", [])]
    lists += tools.get("pdm", {}).get("dev-dependencies", {}).values()
    yield from (_python(item) for wanted in lists for item in wanted)
    poetry = tools.get("poetry", {})
    for table in (poetry, *poetry.get("group", {}).values()):
        yield from (*_keys(table, "dependencies"), *_keys(table, "dev-dependencies"))


def _pipfile(text: str) -> Names:
    document = tomllib.loads(text)
    yield from (*_keys(document, "packages"), *_keys(document, "dev-packages"))


def _pipfile_lock(text: str) -> Names:
    document = json.loads(text)
    yield from (*_keys(document, "default"), *_keys(document, "develop"))


def _requirements(text: str) -> Names:
    yield from (_python(line) for line in text.splitlines())


def _setup(text: str) -> Names:
    # Code, which is not run: every line and every quoted text that starts with a name.
    for line in text.splitlines():
        code = line.partition("#")[0]
        value = SETUP_KEY.sub("", code, count=1)
        yield from (_python(item) for item in (code, value, *QUOTED.findall(code)))


READERS: dict[str, Callable[[str], Names]] = {
    "bun.lock": _bun_lock,
    "cargo.lock": _toml_lock,
    "cargo.toml": _cargo_toml,
    "composer.json": _composer_json,
    "composer.lock": _composer_lock,
    "go.mod": _go_mod,
    "npm-shrinkwrap.json": _npm_lock,
    "package-lock.json": _npm_lock,
    "package.json": _package_json,
    "pipfile": _pipfile,
    "pipfile.lock": _pipfile_lock,
    "pnpm-lock.yaml": _pnpm_lock,
    "poetry.lock": _toml_lock,
    "pyproject.toml": _pyproject,
    "setup.cfg": _setup,
    "setup.py": _setup,
    "uv.lock": _toml_lock,
    "yarn.lock": _yarn_lock,
}


def reader(path: str) -> Callable[[str], Names] | None:
    """Return the function that reads the names in this file, if it lists any."""
    file = PurePosixPath(path.lower())
    text = file.suffix in {".txt", ".in"}
    if text and ("requirements" in file.stem or file.parent.name == "requirements"):
        return _requirements
    return READERS.get(file.name)


def tracked(root: Path) -> list[str]:
    """Return the dependency files that git tracks."""
    done = subprocess.run(  # nosec B603 B607
        ["git", "-C", str(root), "ls-files", "-z"],
        check=True,
        capture_output=True,
        text=True,
    )
    return [name for name in done.stdout.split("\0") if name and reader(name)]


def findings(root: Path, names: Sequence[str]) -> Iterator[str]:
    """Yield one line for each package found, and for a file that cannot be read."""
    for name in names:
        read = reader(name) or _requirements
        text = (root / name).read_text(encoding="utf-8", errors="replace")
        try:
            wanted = {str(item).lower() for item in read(text)}
        except (ValueError, KeyError, TypeError, AttributeError, yaml.YAMLError):
            yield f"{name}: cannot be read, so the gate cannot check it"
            continue
        for item in sorted(item for item in wanted if SDK.fullmatch(item)):
            yield f"{name}: {item} belongs to the SDK of AWS"


def main(argv: Sequence[str] | None = None) -> int:
    """Check one repository; return 1 for a finding or without a file to check."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("."))
    root = parser.parse_args(argv).root
    try:
        names = tracked(root)
    except subprocess.CalledProcessError as error:
        print(f"error: git ls-files failed: {error.stderr.strip()}", file=sys.stderr)
        return 1
    if not names:
        print("error: no dependency file found, so the gate checked nothing")
        return 1
    found = list(findings(root, names))
    for line in found:
        print(f"error: {line}")
    print(f"{len(names)} files checked, {len(found)} findings")
    return 1 if found else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
