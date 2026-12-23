"""Refuse a Pulumi state export that holds an unencrypted secret (S1.4).

Reads one ``pulumi stack export`` file and prints only the place of each finding,
never a value. A finding is a private key block, the value of a secret that the
backup job itself holds, or a plain string under an input or output whose name
says that it is a secret. Pulumi replaces a real secret with a ciphertext object.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

JOB_SECRETS = ("AWS_SECRET_ACCESS_KEY", "PULUMI_CONFIG_PASSPHRASE")
PROPERTY_BAGS = {"inputs", "outputs"}
SECRET_NAMES = (
    "secret",
    "password",
    "passphrase",
    "token",
    "credential",
    "privatekey",
    "apikey",
    "userdata",
    "oauth2pass",
)
HEX_32 = re.compile(r"[0-9a-f]{32}")


def _encrypted(node: Mapping[str, Any]) -> bool:
    """Return True for Pulumi's secret: a hex signature pair and a ciphertext."""
    rest = [item for item in node.items() if item[0] not in ("ciphertext", "plaintext")]
    return (
        isinstance(node.get("ciphertext"), str)
        and len(rest) == 1
        and all(HEX_32.fullmatch(str(part)) for part in rest[0])
    )


def strings(
    node: Any, path: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], str]]:
    """Yield each plain string with its path; skip values that Pulumi encrypted."""
    if isinstance(node, dict):
        if _encrypted(node):
            # `plaintext` exists only in an export made with --show-secrets.
            node = {"plaintext": node["plaintext"]} if "plaintext" in node else {}
        for key, value in node.items():
            yield (*path, "<key>"), key
            yield from strings(value, (*path, key))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from strings(value, (*path, str(index)))
    elif isinstance(node, str):
        yield path, node


def _secret_name(path: tuple[str, ...]) -> bool:
    """Return True for a secret-named property below ``inputs`` or ``outputs``."""
    bags = [index for index, key in enumerate(path) if key in PROPERTY_BAGS]
    if not bags or path[-1] == "<key>":
        return False
    names = ["".join(c for c in key.lower() if c.isalnum()) for key in path[bags[0] :]]
    return any(part in name for name in names for part in SECRET_NAMES)


def _reasons(
    path: tuple[str, ...], text: str, known: Mapping[str, str]
) -> Iterator[str]:
    """Yield why one plain string counts as an unencrypted secret."""
    yield from (f"value of {name}" for name, value in known.items() if value in text)
    if "PRIVATE KEY-----" in text:
        yield "private key block"
    # A number under such a name is the id of a stored secret, not its value.
    if text and not text.isdigit() and _secret_name(path):
        yield "plain value under a secret name"


def findings(document: object, environ: Mapping[str, str]) -> list[str]:
    """Return one line per unencrypted secret: the reason and the place."""
    known = {name: environ[name] for name in JOB_SECRETS if environ.get(name)}
    found = []
    for path, text in strings(document):
        place = ".".join(path)
        if any(value in place for value in known.values()):
            place = "<hidden: the path itself holds the secret>"
        found += [f"{reason}: {place}" for reason in _reasons(path, text, known)]
    return found


def main(argv: Sequence[str] | None = None) -> int:
    """Scan one export; exit 0 when clean and 1 on a finding or unreadable file."""
    (path,) = sys.argv[1:] if argv is None else argv
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
        resources = document["deployment"]["resources"]
    except (OSError, ValueError, KeyError, TypeError):
        print("the state export is not readable as a Pulumi deployment")
        return 1
    found = findings(document, os.environ)
    for line in found:
        print(line)
    print(f"scanned {len(resources)} resources, {len(found)} unencrypted secrets")
    return 1 if found else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
