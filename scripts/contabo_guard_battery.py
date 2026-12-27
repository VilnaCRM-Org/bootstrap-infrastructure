"""Offline run of the Contabo pre-apply guard (issue 768, ``make test-guardrails``).

The required check ``Local Battery`` runs this. It gives
``contabo_preapply_guard.py`` the same commands as the apply job of
``contabo-pulumi.yml``: first on the committed files of ``pulumi/clusters``, then on
small previews in ``tests/fixtures/contabo_guard``. The guard must accept the first
preview and refuse each of the others, for the reason in ``REFUSED``. It needs no
credentials and no network.
"""

from __future__ import annotations

import contextlib
import io
import json
from collections.abc import Sequence
from pathlib import Path

import contabo_preapply_guard as guard

ROOT = Path(__file__).resolve().parents[1]
PROJECT = Path("pulumi/clusters")
RECORD = Path("docs/contabo-provider.md")
FIXTURES = Path("tests/fixtures/contabo_guard")
STACKS = ("main", "rehearsal")
# Fixture, guard command, and a part of the finding that must be the reason.
REFUSED = (
    ("refused-delete-instance.json", "preview", "plans delete; deleting"),
    ("refused-reinstall.json", "preview", "wipes its disk"),
    ("refused-unprotected.json", "preview", "lacks protect=True"),
    ("refused-other-cloud.json", "preview", "not on the allowed"),
    ("refused-open-firewall.json", "firewall", "0.0.0.0/0"),
)


def run_guard(argv: Sequence[str]) -> tuple[int, list[str]]:
    """Run one guard command; return its exit code and its findings."""
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = guard.main(argv)
    results = json.loads(output.getvalue() or "[]")
    return code, [text for result in results for text in result["findings"]]


def _stack(root: Path, stack: str) -> list[str]:
    return ["--stack-config", str(root / PROJECT / f"Pulumi.{stack}.yaml")]


def _preview(root: Path, command: str, name: str) -> list[str]:
    argv = [command, "--input", str(root / FIXTURES / name)]
    return argv + (_stack(root, "main") if command == "preview" else [])


def accepted_commands(root: Path) -> list[list[str]]:
    """Return the guard commands that must pass."""
    pin = ["pin", "--pulumi-yaml", str(root / PROJECT / "Pulumi.yaml")]
    pin += ["--record", str(root / RECORD)]
    pin += ["--requirements", str(root / PROJECT / "requirements.txt")]
    commands = [pin, ["nodes", *(arg for name in STACKS for arg in _stack(root, name))]]
    for name in STACKS:
        commands.append(["firewall", *_stack(root, name)])
        commands.append(["unset", *_stack(root, name), "--operation", "up"])
    names = ("firewall", "preview")
    return commands + [_preview(root, name, "accepted.json") for name in names]


def problems(root: Path) -> list[str]:
    """Return every case in which the guard gave the wrong answer."""
    wrong = []
    for argv in accepted_commands(root):
        code, findings = run_guard(argv)
        if code != guard.EXIT_OK:
            wrong.append(f"{' '.join(argv)}: exit {code}, {findings}")
    for name, command, reason in REFUSED:
        code, findings = run_guard(_preview(root, command, name))
        if code != guard.EXIT_FINDINGS or not any(reason in item for item in findings):
            wrong.append(f"{name} was not refused with '{reason}': {code}, {findings}")
    return wrong


def main(root: Path = ROOT) -> int:
    """Print the wrong answers, or how many commands gave the right one."""
    wrong = problems(root)
    for line in wrong:
        print(f"error: {line}")
    if not wrong:
        passed = len(accepted_commands(root))
        print(
            f"contabo guard: {passed} accepted and {len(REFUSED)} refused as expected"
        )
    return 1 if wrong else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
