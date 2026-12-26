"""Render the chart of a service for the base and the head of a pull request (S36.28).

A release pull request changes ``deploy/chart/release.yaml``: then both sides are the
published charts of the two records, by digest, which is what Argo CD applies. Any other
pull request compares the chart sources. Needs helm, and PyYAML as on the runners.

Exit code 1 when the head does not render; the message names the file.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess  # nosec B404
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

from platform_versions import _details_block, _fence, _unified_diff
from release_record import (
    RELEASE_PATH,
    SERVICE_RE,
    RecordError,
    ReleaseRecord,
    parse,
)

CHART = Path(RELEASE_PATH).parent
REGISTRY = "ghcr.io/vilnacrm-org"
ENVIRONMENTS = ("test", "prod")
HELM_TIMEOUT_SECONDS = 120
MAX_CHARS = 58_000
# A helm message names a file by the chart name: `website/templates/all.yaml:3:4`.
_FILE = re.compile(
    r"[\w.-]+/((?:templates|charts)/[\w./-]+|values[\w.-]*\.(?:yaml|json))"
)
_VALUES = re.compile(
    r"[\w./-]*/(values[\w.-]*\.(?:yaml|json)|Chart\.(?:yaml|lock)|release\.yaml)"
)

Runner = Callable[..., "subprocess.CompletedProcess[str]"]


class RenderError(Exception):
    """A side does not render."""


def _run(argv: Sequence[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # nosec B603
        list(argv),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=HELM_TIMEOUT_SECONDS,
    )


def failed_file(message: str) -> str:
    """Return the chart file that a helm message names, or the chart directory."""
    match = _FILE.search(message) or _VALUES.search(message)
    return f"{CHART}/{match.group(1)}" if match else str(CHART)


class Renderer:
    """Renders one service with an empty helm home."""

    def __init__(self, service: str, helm: str, work: Path, runner: Runner) -> None:
        self.service, self.helm, self.work, self.runner = service, helm, work, runner

    def _call(self, *args: str) -> str:
        home = str(self.work / "home")
        # Nothing else of the environment, so no token reaches a chart.
        names = ("PATH", "SSL_CERT_FILE", "HTTPS_PROXY", "NO_PROXY")
        env = {name: os.environ[name] for name in names if name in os.environ}
        env["HOME"] = home
        try:
            result = self.runner([self.helm, *args], env)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RenderError(f"helm {args[0]}: {exc}") from exc
        if result.returncode != 0:
            raise RenderError(f"helm {args[0]}: {result.stderr.strip()[-2000:]}")
        return result.stdout

    def published(self, side: str, record: ReleaseRecord | None) -> Path | None:
        """Pull the chart of a release record; the placeholder has none."""
        if record is None:
            return None
        ref = f"oci://{REGISTRY}/charts/{self.service}@{record.chart_digest}"
        dest = self.work / side
        self._call("pull", ref, "--untar", "--untardir", str(dest))
        return dest / self.service

    def source(self, tree: Path) -> Path | None:
        """Return the chart of a checkout, with its library chart downloaded."""
        chart = tree / CHART
        if not (chart / "Chart.yaml").is_file():
            return None
        self._call("dependency", "build", str(chart))
        return chart

    def render(self, chart: Path | None, env: str, record: ReleaseRecord | None) -> str:
        """Render one environment as the ApplicationSet of the services does."""
        if chart is None:
            return ""
        namespace = self.service + ("" if env == "prod" else f"-{env}")
        argv = ["template", self.service, str(chart), "--namespace", namespace]
        for name in ("values.yaml", f"values-{env}.yaml"):
            argv += ["--values", str(chart / name)]
        # Without a release there is no digest yet: zeros keep the render valid.
        digest = record.image_digest if record else f"sha256:{'0' * 64}"
        for key, value in (
            ("repository", f"{REGISTRY}/{self.service}"),
            ("digest", digest),
        ):
            argv += ["--set-string", f"vilna-service.image.{key}={value}"]
        return self._call(*argv)


def _record(tree: Path, service: str) -> ReleaseRecord | None:
    path = tree / RELEASE_PATH
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    try:
        return parse(text, service) if text else None
    except RecordError as exc:
        raise RenderError(f"{RELEASE_PATH}: {exc}") from exc


def _side(
    renderer: Renderer, side: str, tree: Path, *, release: bool
) -> dict[str, str]:
    record = _record(tree, renderer.service)
    if release:
        chart = renderer.published(side, record)
    else:
        chart = renderer.source(tree)
    return {env: renderer.render(chart, env, record) for env in ENVIRONMENTS}


def build(renderer: Renderer, base: Path, head: Path) -> str:
    """Return the Markdown of the diff; raise ``RenderError`` for a broken head."""
    release = head.joinpath(RELEASE_PATH).is_file() and (
        not base.joinpath(RELEASE_PATH).is_file()
        or base.joinpath(RELEASE_PATH).read_bytes()
        != head.joinpath(RELEASE_PATH).read_bytes()
    )
    after = _side(renderer, "head", head, release=release)
    note = "the published charts of the two releases" if release else "deploy/chart"
    lines = [f"# Rendered diff of {renderer.service}\n", f"Compared: {note}.\n"]
    try:
        before = _side(renderer, "base", base, release=release)
    except RenderError as exc:
        # The base is not the fault of this pull request.
        text = str(exc)[:1000]
        fence = _fence(text)
        lines.append(f"The base does not render:\n\n{fence}\n{text}\n{fence}\n")
        before = dict.fromkeys(ENVIRONMENTS, "")
    budget = MAX_CHARS - sum(map(len, lines))
    for env in ENVIRONMENTS:
        diff = _unified_diff(before[env], after[env], f"{renderer.service}/{env}")
        # Each environment gets its share, so a large first one hides nothing.
        limit = budget // 2
        block = _details_block(env, diff, limit) if diff else None
        lines.append(block or f"{env}: no rendered change.\n")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None, *, runner: Runner = _run) -> int:
    """Write the diff; return 1 when the head does not render."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for flag in ("--service", "--base", "--head", "--helm", "--out"):
        parser.add_argument(flag, required=True)
    args = parser.parse_args(argv)
    if not SERVICE_RE.fullmatch(args.service):
        parser.error("--service is not a service name")
    out = Path(args.out)
    out.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix="service-diff-") as work:
        renderer = Renderer(args.service, args.helm, Path(work), runner)
        try:
            text = build(renderer, Path(args.base), Path(args.head))
        except RenderError as exc:
            message = " ".join(str(exc).split())
            print(f"::error file={failed_file(message)}::{message}")
            return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
