"""Guide one person through a live drill and record its times.

list  Show the drills in the order to do them.
run   Show every step of one drill. With ``--go``: walk through it, run the commands
      that stand in a step after a yes, and write the times into a record.
page  Print docs/runbooks/live-drills.md, which is made from the same catalog.

The catalog is docs/runbooks/live-drills.json. Without ``--go`` nothing runs. A command
runs without a shell, and a person says if its output is right. A failed one can be run
again; otherwise the drill ends with its way back.
Exit codes: 0 passed or only shown, 1 stopped or over its limit, 2 usage.
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import shlex
import subprocess  # nosec B404 - commands of the reviewed catalog, no shell
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "docs/runbooks/live-drills.json"
SETTING = re.compile(r"([a-z_]+)=([A-Za-z0-9._/~:@+][A-Za-z0-9._/~:@+-]*)")
SLOT = re.compile(r"\{([a-z_]+)\}")
FIELDS = (
    "id",
    "title",
    "stories",
    "where",
    "needs",
    "downtime",
    "back",
    "stop",
    "steps",
)

Ask = Callable[[str], str]
Run = Callable[[Sequence[str]], int]
Clock = Callable[[], float]


class DrillError(Exception):
    """The drill cannot start, or it was stopped."""


def load(path: Path = CATALOG) -> dict[str, Any]:
    """Return the catalog; every drill must have every field."""
    catalog = json.loads(path.read_text(encoding="utf-8"))
    for drill in catalog["drills"]:
        empty = [name for name in FIELDS if not drill.get(name)]
        if empty:
            raise DrillError(f"{drill.get('id')}: nothing in {', '.join(empty)}")
    return catalog


def find(catalog: Mapping[str, Any], name: str) -> dict[str, Any]:
    """Return one drill."""
    for drill in catalog["drills"]:
        if drill["id"] == name:
            return drill
    raise DrillError(f"no drill is named {name}")


def slots(drill: Mapping[str, Any]) -> set[str]:
    """Return the settings that the commands of a drill need."""
    commands = " ".join(step.get("run", "") for step in drill["steps"])
    return set(SLOT.findall(commands))


def fill(command: str, settings: Mapping[str, str]) -> str:
    """Put the settings into a command; an unknown one stays visible."""
    return SLOT.sub(lambda found: settings.get(found[1], found[0]), command)


def show(drill: Mapping[str, Any], settings: Mapping[str, str]) -> str:
    """Return a drill as text for the terminal."""
    lines = [
        f"{drill['id']}: {drill['title']} ({', '.join(drill['stories'])})",
        f"Where: {drill['where']}",
        f"Needs: {drill['needs']}",
        f"Downtime: {drill['downtime']}",
        f"Way back: {drill['back']}",
        *(f"Stop if: {condition}" for condition in drill["stop"]),
    ]
    for number, step in enumerate(drill["steps"], 1):
        lines.append(f"{number}. {step['do']}")
        if "run" in step:
            lines.append(f"     {fill(step['run'], settings)}")
    return "\n".join(lines)


def system_run(argv: Sequence[str]) -> int:
    """Run one command of the catalog in the repository."""
    try:
        return subprocess.run(argv, cwd=ROOT, check=False).returncode  # nosec B603
    except OSError as error:
        print(f"error: {type(error).__name__}: {argv[0]}", file=sys.stderr)
        return 127


def yes(ask: Ask, question: str) -> bool:
    """Ask; anything but y is a no."""
    return ask(f"{question} [y = yes, anything else = stop] ").strip().lower() == "y"


def words(command: str) -> list[str]:
    """Split a command as a shell does, also with ``~`` for the home folder."""
    return [
        str(Path(word).expanduser()) if word[:1] == "~" else word
        for word in shlex.split(command)
    ]


def do_step(command: str | None, ask: Ask, run: Run, clock: Clock) -> tuple[str, float]:
    """Do one step; return how it ended (done, failed or stopped) and when."""
    if command is None:
        return ("done" if yes(ask, "Done?") else "stopped"), clock()
    print(f"     {command}")
    if not yes(ask, "Run it?"):
        return "stopped", clock()
    argv = words(command)
    # An API that still starts refuses at once, and a list may not be complete yet.
    while True:
        failed = run(argv) != 0
        ended = clock()
        question = "It failed." if failed else "Is it as the step says? [y = yes]"
        answer = ask(f"{question} [r = run again, anything else = stop] ")
        answer = answer.strip().lower()
        if answer != "r":
            return ("done" if answer == "y" and not failed else "failed"), ended


def stamp(seconds: float) -> str:
    """Return a time in UTC."""
    moment = datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc)
    return f"{moment:%Y-%m-%d %H:%M:%S}"


def verdict(drill: Mapping[str, Any], times: Mapping[str, float], state: str) -> str:
    """Return the result, with the time between the two marks and its limit."""
    limit = drill.get("limit")
    if state != "done":
        return f"**{state.upper()}**"
    if not limit:
        return "**PASSED**"
    minutes = (times[limit["to"]] - times[limit["from"]]) / 60
    word = "PASSED" if minutes <= limit["minutes"] else "OVER THE LIMIT"
    return f"**{word}**: {minutes:.1f} of {limit['minutes']} minutes ({limit['rule']})"


def walk(
    drill: Mapping[str, Any],
    settings: Mapping[str, str],
    record: Path,
    ask: Ask,
    run: Run,
    clock: Clock,
) -> bool:
    """Walk through a drill, writing the record after every step."""
    lines = [f"## {drill['id']}: {drill['title']}", "", "| UTC | Step | Result |"]
    lines.append("| --- | --- | --- |")
    times: dict[str, float] = {}
    state = "done"
    for number, step in enumerate(drill["steps"], 1):
        print(f"\n{number}. {step['do']}")
        command = fill(step["run"], settings) if "run" in step else None
        state, now = do_step(command, ask, run, clock)
        if "mark" in step:
            times[step["mark"]] = now
        lines.append(f"| {stamp(now)} | {number}. {step['do']} | {state} |")
        record.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if state != "done":
            print(f"\nThe drill ends here. Way back: {drill['back']}")
            break
    result = verdict(drill, times, state)
    record.write_text("\n".join([*lines, "", result, ""]), encoding="utf-8")
    print(f"\n{result}\nRecord: {record}")
    return result.startswith("**PASSED**")


def page(catalog: Mapping[str, Any]) -> str:
    """Return the runbook page."""
    drills = catalog["drills"]
    lines = ["# Live drills", "", *catalog["intro"], ""]
    lines += [
        "| # | Drill | Stories | Where | Downtime |",
        "| --- | --- | --- | --- | --- |",
    ]
    for number, drill in enumerate(drills, 1):
        stories = ", ".join(drill["stories"])
        link = f"[{drill['id']}](#{drill['id']})"
        lines.append(
            f"| {number} | {link}: {drill['title']} | {stories} | {drill['where']} | "
            f"{drill['downtime']} |"
        )
    for drill in drills:
        lines += ["", f"## {drill['id']}", "", f"{drill['title']}.", ""]
        lines += [
            f"- **Needs:** {drill['needs']}",
            f"- **Downtime:** {drill['downtime']}",
        ]
        lines += [f"- **Way back:** {drill['back']}"]
        lines += [f"- **Stop if:** {condition}" for condition in drill["stop"]]
        lines.append("")
        for number, step in enumerate(drill["steps"], 1):
            lines.append(f"{number}. {step['do']}")
            if "run" in step:
                lines += ["", "   ```bash", f"   {step['run']}", "   ```", ""]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).rstrip() + "\n"


def parse(argv: Sequence[str] | None) -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    commands.add_parser("page")
    run = commands.add_parser("run")
    run.add_argument("drill")
    run.add_argument("--set", action="append", default=[], metavar="NAME=VALUE")
    run.add_argument("--go", action="store_true", help="really do the drill")
    run.add_argument("--record", type=Path, help="a new file for the times")
    return parser.parse_args(argv)


def read_settings(pairs: Sequence[str]) -> dict[str, str]:
    """Return the settings of the command line."""
    found = [SETTING.fullmatch(pair) for pair in pairs]
    if not all(found):
        raise DrillError("write a setting as name=value, without spaces")
    return {match[1]: match[2] for match in found if match}


def start(args: argparse.Namespace, ask: Ask, run: Run, clock: Clock) -> int:
    """Show or do one drill."""
    drill, settings = find(load(), args.drill), read_settings(args.set)
    print(show(drill, settings))
    if not args.go:
        print("\nNothing ran. Add --go and --record <file> to do it.")
        return 0
    if missing := sorted(slots(drill) - set(settings)):
        raise DrillError(f"set {', '.join(f'--set {name}=...' for name in missing)}")
    if args.record is None or args.record.exists():
        raise DrillError("--record needs the name of a new file")
    return 0 if walk(drill, settings, args.record, ask, run, clock) else 1


def main(
    argv: Sequence[str] | None = None,
    ask: Ask = input,
    run: Run = system_run,
    clock: Clock = time.time,
) -> int:
    """Command line entry point."""
    args = parse(argv)
    try:
        if args.command == "run":
            return start(args, ask, run, clock)
        catalog = load()
    except DrillError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    if args.command == "page":
        print(page(catalog), end="")
        return 0
    for number, drill in enumerate(catalog["drills"], 1):
        print(f"{number}. {drill['id']}: {drill['title']} ({drill['where']})")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
