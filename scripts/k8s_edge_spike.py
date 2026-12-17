#!/usr/bin/env python3
"""k3d edge harness for issue #623 (S26.1): render | run | report.

``render`` validates the pins and renders every manifest (run-time TLS values
are redacted). ``run`` creates the ephemeral ``edge-spike`` k3d cluster, runs
the H1 to H13 matrix, deletes the cluster and writes report.json/report.md.
``report`` recomputes the verdict of a saved report.json and rewrites
report.md. No cloud account, AWS variable or secret is used.
"""

from __future__ import annotations

import argparse
import os
import subprocess  # nosec B404
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from _k8s_edge_spike_pins import (
    HARNESS_ROOT,
    load_pins,
    render_all,
    render_values,
    values_paths,
)
from _k8s_edge_spike_report import ReportIncomplete, rerender
from _k8s_edge_spike_run import Dependencies, RunOptions, default_dependencies, execute
from _k8s_edge_spike_runner import allowlisted_env

DESCRIPTION = "k3d edge harness for issue #623 (S26.1): render | run | report."
DEFAULT_REPORT_DIR = Path(".artifacts") / "edge-spike"
# PinError is a ValueError; ReportIncomplete means the marker is still present.
USAGE_ERRORS = (FileNotFoundError, ValueError, ReportIncomplete)
REPO_ROOT = Path(__file__).resolve().parents[1]
STRICT_TOOLS_ENV = "EDGE_SPIKE_STRICT_TOOLS"
GitRunner = Callable[[list[str]], str | None]
# Only harness inputs make a run "dirty"; untracked files never do.
HARNESS_PATHS = (
    "scripts",
    "tests/k3d",
    "Makefile",
    "pyproject.toml",
    "uv.lock",
    ".github/workflows/k8s-edge-spike.yml",
    "docs/edge-spike.md",
)
DIRTY_STATUS = ["status", "--porcelain", "--untracked-files=all", "--", *HARNESS_PATHS]


def run_git(args: list[str], environ: Mapping[str, str] | None = None) -> str | None:
    """stdout of one read-only git command in the repository, None on failure.

    ``--no-optional-locks`` keeps ``git status`` from writing the index, and the
    child gets only the allowlisted environment (no GIT_*, AWS_* or tokens).
    """
    source = os.environ if environ is None else environ
    try:
        completed = subprocess.run(  # nosec B603 B607
            ["git", "--no-optional-locks", *args],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            shell=False,
            env=allowlisted_env(source),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return completed.stdout if completed.returncode == 0 else None


def build_parser() -> argparse.ArgumentParser:
    """CLI definition."""
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument(
        "--root", type=Path, default=HARNESS_ROOT, help="harness directory"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    render = commands.add_parser("render", help="validate pins and render manifests")
    render.add_argument("--output-dir", type=Path, help="write rendered manifests here")
    run = commands.add_parser(
        "run", help="create the cluster, run the matrix, clean up"
    )
    run.add_argument(
        "--replace", action="store_true", help="replace an existing edge-spike cluster"
    )
    run.add_argument(
        "--keep-cluster", action="store_true", help="skip the final cluster delete"
    )
    run.add_argument("--report-dir", type=Path, default=DEFAULT_REPORT_DIR)
    run.add_argument(
        "--commit-sha", default=None, help="defaults to GITHUB_SHA, then git HEAD"
    )
    report = commands.add_parser(
        "report", help="recompute the verdict of a saved report"
    )
    report.add_argument("--report-dir", type=Path, default=DEFAULT_REPORT_DIR)
    return parser


def run_metadata(
    environ: Mapping[str, str], commit_sha: str | None, git: GitRunner = run_git
) -> dict[str, Any]:
    """Commit SHA, whether the worktree is dirty and, in CI, the run URL."""
    head = (git(["rev-parse", "HEAD"]) or "").strip()
    sha = commit_sha or environ.get("GITHUB_SHA") or head or "unknown"
    status = git(list(DIRTY_STATUS))
    metadata: dict[str, Any] = {
        "commit_sha": sha,
        "dirty": None if status is None else bool(status.strip()),
    }
    parts = [
        environ.get(key)
        for key in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID")
    ]
    if all(parts):
        metadata["run_url"] = f"{parts[0]}/{parts[1]}/actions/runs/{parts[2]}"
    return metadata


def command_render(root: Path, output_dir: Path | None) -> int:
    """Render every manifest and every values file; optionally write them out."""
    pins = load_pins(root / "versions.json")
    rendered = render_all(root, pins)
    for manifest in rendered:
        if output_dir is not None:
            output_dir.mkdir(parents=True, exist_ok=True)
            (output_dir / manifest.name).write_text(manifest.text, encoding="utf-8")
        print(f"{manifest.name}: {len(manifest.documents)} documents")
    values_dir = root / "values"
    for path in values_paths(root):
        name = str(path.relative_to(values_dir))
        text = render_values(root, pins, name, None)
        if output_dir is not None:
            target = output_dir / "values" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        print(f"values/{name}: rendered")
    return 0


def command_run(
    args: argparse.Namespace, environ: Mapping[str, str], deps: Dependencies
) -> int:
    """Run the harness and print where the report went."""
    options = RunOptions(
        root=args.root,
        report_dir=args.report_dir,
        replace=args.replace,
        keep_cluster=args.keep_cluster,
        metadata=run_metadata(environ, args.commit_sha),
        strict_tools=environ.get(STRICT_TOOLS_ENV) == "1",
    )
    document, code = execute(options, deps)
    print(f"edge verdict: {document['edge_verdict']} (report: {args.report_dir})")
    return code


def command_report(report_dir: Path) -> int:
    """Recompute the verdict and rewrite report.md."""
    verdict, markdown = rerender(report_dir)
    print(f"edge verdict: {verdict} (report: {markdown})")
    return 0


def main(
    argv: Sequence[str] | None = None,
    environ: Mapping[str, str] | None = None,
    deps: Dependencies | None = None,
) -> int:
    """Entry point."""
    args = build_parser().parse_args(argv)
    env = dict(os.environ) if environ is None else dict(environ)
    try:
        if args.command == "render":
            return command_render(args.root, args.output_dir)
        if args.command == "run":
            return command_run(args, env, deps or default_dependencies(env))
        return command_report(args.report_dir)
    except USAGE_ERRORS as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
