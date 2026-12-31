#!/usr/bin/env python3
"""Seal the passwords of the metrics of Kafka and Valkey and write them into the values.

Usage: seal_store_passwords.py [--test-cert FILE] [--prod-cert FILE] [--replace]

The owner runs it on their own computer; it needs `kubeseal` and `openssl`. It first
compares each certificate with the SHA-256 that `main` of this repository names for the
cluster, because `kubeseal` accepts any certificate. It makes each password itself and
gives it to `kubeseal` on the standard input, so it is never shown, never on a command
line, in the environment or in a file. What it writes is sealed and no secret.

No values file is touched before all values are sealed and all new files are written.
Each file is then swapped in whole. Should a swap fail, the message names the files that
are written. A value that is already there stays unless --replace.

Exit status: 0 written; 1 not all could be sealed or written; 2 usage, a missing tool
or a wrong certificate.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import os
import pathlib
import re
import secrets
import shutil
import subprocess  # nosec B404 - fixed argv only, no shell
import sys
import tempfile
from collections.abc import Callable, Sequence

import yaml

HOST = "raw.githubusercontent.com"
SETTINGS = "/VilnaCRM-Org/bootstrap-infrastructure/main/pulumi/clusters/Pulumi.{}.yaml"
ROOT = pathlib.Path(__file__).resolve().parents[1]
STACKS = {"test": "rehearsal", "prod": "main"}
NAMESPACES = {
    "test": {"kafka": "kafka-test", "valkey": "valkey-test"},
    "prod": {"kafka": "kafka", "valkey": "valkey"},
}
SEALED = re.compile(r"Ag[A-Za-z0-9+/]{300,}={0,2}")

Run = Callable[[Sequence[str], bytes], bytes]
Wanted = Callable[[str], str]


class Refused(Exception):
    """No values file is changed."""


class Partial(Exception):
    """Some values files are written and others are not."""


def run(argv: Sequence[str], given: bytes = b"") -> bytes:
    """The standard output of a command; a secret goes in on the standard input."""
    done = subprocess.run(  # nosec B603
        list(argv), input=given, stdout=subprocess.PIPE, check=True
    )
    return done.stdout


def named_sum(stack: str) -> str:
    """The SHA-256 of the certificate that main names for the cluster of `stack`."""
    connection = http.client.HTTPSConnection(HOST, timeout=30)
    try:
        connection.request("GET", SETTINGS.format(stack))
        answer = connection.getresponse()
        text = answer.read().decode() if answer.status == http.client.OK else ""
    except (http.client.HTTPException, OSError) as error:
        raise Refused(f"{HOST} gave no answer: {error}") from error
    finally:
        connection.close()
    found = re.search(r"sealingCertSha256:\s*([0-9a-f]{64})\s*$", text, re.MULTILINE)
    if not found:
        raise Refused("main names no certificate for this cluster")
    return found.group(1)


def check_certificate(cert: str, wanted: str, command: Run = run) -> None:
    """Refuse a file that is not exactly the certificate of the cluster."""
    try:
        # With a second block kubeseal could seal for another certificate than this.
        if pathlib.Path(cert).read_bytes().count(b"-----BEGIN ") != 1:
            raise Refused(f"{cert} must hold one certificate and nothing else")
    except OSError as error:
        raise Refused(f"{cert} cannot be read") from error
    argv = ["openssl", "x509", "-in", cert, "-outform", "DER"]
    try:
        given = hashlib.sha256(command(argv, b"")).hexdigest()
    except subprocess.CalledProcessError as error:
        raise Refused(f"{cert} is no certificate") from error
    if given != wanted:
        raise Refused(f"{cert} is not the certificate of this cluster ({given})")


def sealed(cert: str, namespace: str, name: str, command: Run = run) -> str:
    """A new password of letters and digits, sealed for this Secret and no other."""
    argv = ["kubeseal", "--raw", "--scope", "strict", "--cert", cert]
    argv += ["--namespace", namespace, "--name", name, "--from-file=/dev/stdin"]
    blob = command(argv, secrets.token_hex(24).encode()).decode().strip()
    if not SEALED.fullmatch(blob):
        raise Refused(f"kubeseal gave no sealed value for {namespace}/{name}")
    return blob


def current(text: str) -> str:
    """`sealed.exporter` of a values file, empty when there is none."""
    values = yaml.safe_load(text) or {}
    return (values.get("sealed") or {}).get("exporter") or ""


def updated(text: str, blob: str) -> str:
    """The values with `sealed.exporter` set; every other line stays as it is."""
    block = re.search(r"^sealed:[ \t]*\n(?:(?:[ #].*)?\n)*", text, re.MULTILINE)
    if block is None:
        result = f"{text.rstrip(chr(10))}\nsealed:\n  exporter: {blob}\n"
    else:
        old = block.group(0)
        new, count = re.subn(
            r"^ {2}exporter:.*$", f"  exporter: {blob}", old, flags=re.MULTILINE
        )
        if not count:
            new = old.replace("\n", f"\n  exporter: {blob}\n", 1)
        result = text[: block.start()] + new + text[block.end() :]
    wanted = yaml.safe_load(text) or {}
    wanted["sealed"] = {**(wanted.get("sealed") or {}), "exporter": blob}
    if yaml.safe_load(result) != wanted:
        raise Refused("the values file has a form that this cannot edit")
    return result


def write(written: dict[pathlib.Path, str]) -> None:
    """Put every new text on the disk beside its file, then swap each one in whole."""
    ready: dict[pathlib.Path, pathlib.Path] = {}
    done: list[str] = []
    try:
        for path, text in written.items():
            handle, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
            ready[path] = pathlib.Path(name)
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                file.write(text)
                file.flush()
                os.fsync(file.fileno())
            shutil.copymode(path, name)
        for path, temporary in ready.items():
            os.replace(temporary, path)
            done.append(str(path))
    except OSError as error:
        if done:
            names = ", ".join(done)
            raise Partial(f"only {names} written: {error}") from error
        raise
    finally:
        for temporary in ready.values():
            temporary.unlink(missing_ok=True)


def seal(
    certs: dict[str, str], root: pathlib.Path, replace: bool, command: Run = run
) -> list[pathlib.Path]:
    """Seal every value of the environments in `certs`, then write all of them."""
    files = {
        (env, addon): root / f"platform/addons/{addon}/values-{env}.yaml"
        for env in certs
        for addon in ("kafka", "valkey")
    }
    texts = {key: path.read_text(encoding="utf-8") for key, path in files.items()}
    there = [str(files[key]) for key, text in texts.items() if current(text)]
    if there and not replace:
        raise Refused(f"sealed.exporter is already set in {', '.join(there)}")
    written = {
        key: updated(
            text,
            sealed(
                certs[key[0]],
                NAMESPACES[key[0]][key[1]],
                f"{key[1]}-exporter",
                command,
            ),
        )
        for key, text in texts.items()
    }
    write({files[key]: text for key, text in written.items()})
    return list(files.values())


def main(
    argv: Sequence[str] | None = None,
    wanted: Wanted = named_sum,
    command: Run = run,
) -> int:
    parser = argparse.ArgumentParser(
        description="Seal the passwords of the metrics of Kafka and Valkey."
    )
    parser.add_argument("--test-cert", help="certificate of the sealing key of test")
    parser.add_argument("--prod-cert", help="certificate of the sealing key of prod")
    parser.add_argument("--replace", action="store_true", help="make new passwords")
    parser.add_argument("--root", type=pathlib.Path, default=ROOT)
    options = parser.parse_args(argv)
    certs = {"test": options.test_cert, "prod": options.prod_cert}
    certs = {env: cert for env, cert in certs.items() if cert}
    if not certs:
        parser.error("give --test-cert, --prod-cert or both")
    try:
        for env, cert in certs.items():
            check_certificate(cert, wanted(STACKS[env]), command)
        command(["kubeseal", "--version"], b"")
    except (Refused, OSError, subprocess.CalledProcessError) as error:
        print(f"seal-store-passwords: {error}", file=sys.stderr)
        return 2
    try:
        files = seal(certs, options.root, options.replace, command)
    except Partial as error:
        print(
            f"seal-store-passwords: {error}. Run again with --replace.", file=sys.stderr
        )
        return 1
    except (Refused, OSError, subprocess.CalledProcessError, yaml.YAMLError) as error:
        print(
            f"seal-store-passwords: no values file was changed: {error}",
            file=sys.stderr,
        )
        return 1
    print("\n".join(f"sealed: {path}" for path in files))
    return 0


if __name__ == "__main__":
    sys.exit(main())
