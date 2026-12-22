#!/usr/bin/env python3
"""Run the library chart publish for real against a throwaway registry (S7.11).

Needs the pinned ``helm`` and ``cosign`` on PATH and a plain-HTTP OCI registry at
``LCP_REGISTRY`` (default ``localhost:5000``). It generates its own cosign key.
The keyless signature needs GitHub's OIDC token and is not exercised here; only
the first real publish proves it. No secret and no network beyond the registry
and cosign's transparency log is used.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess  # nosec B404
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import library_chart_publish as lcp  # noqa: E402

REGISTRY = os.environ.get("LCP_REGISTRY", "localhost:5000")
CHART = ROOT / "charts" / "vilna-service"
PASSED: list[str] = []


def check(condition: bool, label: str) -> None:
    """Record one passed scenario or stop the run."""
    if not condition:
        raise SystemExit(f"FAILED: {label}")
    PASSED.append(label)
    print(f"ok: {label}")


def copy_chart(root: Path, name: str, version: str | None = None) -> Path:
    """Copy the chart into ``root/name``, optionally with another version."""
    target = root / name
    shutil.copytree(CHART, target)
    if version:
        manifest = target / "Chart.yaml"
        text = manifest.read_text(encoding="utf-8")
        manifest.write_text(re.sub(r"(?m)^version: .*$", f"version: {version}", text))
    return target


def publisher(chart: Path, work: Path, key: Path, env: dict[str, str]) -> lcp.Publisher:
    config = lcp.Config(
        chart_dir=chart,
        work=work,
        registry=f"{REGISTRY}/vilnacrm-org",
        scratch=f"{REGISTRY}/scratch",
        public_key=key,
        plain_http=True,
        keyless=False,
    )
    return lcp.Publisher(config, env=env)


def stops(chart: Path, work: Path, key: Path, env: dict[str, str]) -> str:
    """Return the message of the PublishError that the publish must raise."""
    try:
        publisher(chart, work, key, env).publish()
    except lcp.PublishError as exc:
        return str(exc)
    raise SystemExit("FAILED: the publish was expected to stop")


def verify(
    reference: str, key: Path, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    argv = ["cosign", "verify", "--key", str(key), reference]
    return subprocess.run(  # nosec B603 B607
        argv, env=env, capture_output=True, text=True, check=False
    )


def tamper(version: str) -> str:
    """Add an annotation to the published manifest and return its new digest."""
    url = f"http://{REGISTRY}/v2/vilnacrm-org/charts/vilna-service/manifests/{version}"
    accept = {"Accept": "application/vnd.oci.image.manifest.v1+json"}
    with urllib.request.urlopen(urllib.request.Request(url, headers=accept)) as reply:  # noqa: S310  # nosec B310
        content_type = reply.headers["Content-Type"]
        manifest = json.loads(reply.read())
    manifest["annotations"]["tampered"] = "yes"
    body = json.dumps(manifest).encode()
    headers = {"Content-Type": content_type}
    put = urllib.request.Request(url, data=body, method="PUT", headers=headers)
    with urllib.request.urlopen(put) as reply:  # noqa: S310  # nosec B310
        return reply.headers["Docker-Content-Digest"]


def main() -> int:
    """Run every scenario against one registry and one generated key."""
    tmp = Path(tempfile.mkdtemp(prefix="lcp-e2e-"))
    password = secrets.token_hex(16)
    env = {**os.environ, "COSIGN_PASSWORD": password}
    subprocess.run(  # nosec B603 B607
        ["cosign", "generate-key-pair", "--output-key-prefix", str(tmp / "key")],
        env=env,
        check=True,
        capture_output=True,
    )
    key = tmp / "key.pub"
    env["COSIGN_PRIVATE_KEY"] = (tmp / "key.key").read_text(encoding="utf-8")
    base = f"{REGISTRY}/vilnacrm-org/charts/vilna-service"

    chart = copy_chart(tmp, "first")
    first = publisher(chart, tmp / "w1", key, env).publish()
    check(first["state"] == "pushed", "first publish pushes and signs")
    check(
        verify(f"{base}@{first['digest']}", key, env).returncode == 0,
        "the key signature verifies",
    )

    again = publisher(chart, tmp / "w2", key, env).publish()
    check(
        again == {**first, "state": "published"},
        "a re-run on the same commit changes nothing",
    )

    later = copy_chart(tmp, "later")
    os.utime(later / "values.yaml", (1_600_000_000, 1_600_000_000))
    (later / "templates" / "_all.tpl").chmod(0o600)
    check(
        publisher(later, tmp / "w3", key, env).publish()["digest"] == first["digest"],
        "an unchanged chart in a later commit reproduces the digest",
    )

    changed = copy_chart(tmp, "changed")
    with (changed / "values.yaml").open("a", encoding="utf-8") as handle:
        handle.write("# changed without a version bump\n")
    check(
        "bump version" in stops(changed, tmp / "w4", key, env),
        "a change without a version bump is refused",
    )

    bad = copy_chart(tmp, "resumable", "99.0.1")
    wrong = {**env, "COSIGN_PASSWORD": "wrong-password"}
    check(
        "cosign sign failed" in stops(bad, tmp / "w5", key, wrong),
        "a signing failure stops after the push",
    )
    unsigned = lcp.Registry(REGISTRY, True, lcp._fetch, {}).lookup(
        "vilnacrm-org/charts/vilna-service", "99.0.1"
    )
    check(unsigned is not None, "the pushed version stays in the registry")
    missing = verify(f"{base}@{unsigned}", key, env)
    check(
        missing.returncode != 0 and lcp.NO_SIGNATURE.search(missing.stderr) is not None,
        "cosign words an unsigned digest as: "
        + missing.stderr.strip().splitlines()[-1],
    )
    resumed = publisher(bad, tmp / "w6", key, env).publish()
    check(
        resumed["state"] == "published" and resumed["digest"] == unsigned,
        "the re-run signs the existing digest",
    )
    check(
        verify(f"{base}@{unsigned}", key, env).returncode == 0,
        "the resumed signature verifies",
    )

    evil = tamper("99.0.1")
    check(
        "bump version" in stops(bad, tmp / "w7", key, env),
        "a tampered manifest is refused",
    )
    check(
        verify(f"{base}@{evil}", key, env).returncode != 0,
        "the tampered manifest was not signed",
    )

    absent = lcp.Registry(REGISTRY, True, lcp._fetch, {}).lookup(
        "vilnacrm-org/charts/vilna-service", "9.9.9"
    )
    check(absent is None, "an absent version is answered with a plain 404")
    print(f"{len(PASSED)} checks passed; the keyless signature is not covered here")
    shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
