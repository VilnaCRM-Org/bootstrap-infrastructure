"""Lines in pieces, and every name of a secret, through the collector as it runs.

Runs the pinned Vector with ``files/collect.yaml`` on files that grow, change their
names and are read again after a restart. A line that does not come as one whole piece
must leave a marker with the pod and nothing of its text, and the next line must
be there.
``vector test`` knows no files, so this needs Docker, about a minute and only the
standard library.
"""

from __future__ import annotations

import contextlib
import json
import re
import shutil
import subprocess  # nosec B404 - docker with fixed arguments
import sys
import tempfile
import time
from pathlib import Path

from masking_cases import LOOKS_GONE, named

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / "platform/addons/logs/files/collect.yaml"
NAME = "logs-split-lines-test"
CONSOLE = """sinks:
  console:
    type: console
    inputs: [container_lines]
    encoding: {codec: json}
"""
LOG = "0.log"
ROTATED = "0.log.20261229-000000"
# MARK is a part that must not come out.
FIRST = '{"message":"m","password":"MARK'
TOO_LONG = "[withheld: too long]"
NO_START = "[withheld: no start]"
AFTER = "the next line"
NOISE = "x " * 500
SECONDS = 60
# The collector forgets its files above this number. A test cannot wait for so many.
LIMIT, LOW_LIMIT = "count > 10000 ", "count > 3 "
MANY = [f"many{number}" for number in range(8)]

Piece = tuple[str, str]


def write(
    folder: Path, pod: str, name: str, *pieces: Piece, stream: str = "stdout"
) -> None:
    """Add pieces to a log file of a pod, in the form of the container runtime."""
    target = folder / f"crm_{pod}_0a1b/app"
    target.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with (target / name).open("a", encoding="utf-8") as file:
        file.writelines(f"{stamp} {stream} {part} {text}\n" for part, text in pieces)


def start(pod: str) -> Piece:
    """A first line of its own, because Vector knows a file by its first line."""
    return "F", f"start {pod}"


def rest(pod: str) -> Piece:
    """The end of a line, which must never come out."""
    return "F", f'MARK {pod}"}}'


def docker(*argv: str) -> str:
    """Run docker and return what it prints."""
    done = subprocess.run(  # nosec B603 B607
        ["docker", *argv], check=True, capture_output=True, text=True
    )
    return done.stdout


def messages() -> dict[str, list[str]]:
    """What has come out, for each pod."""
    found: dict[str, list[str]] = {}
    for line in docker("logs", NAME).splitlines():
        record = json.loads(line)
        # Without these nobody could find the place of the loss.
        assert record["namespace"] == "crm" and record["timestamp"]  # nosec B101
        found.setdefault(record["pod"], []).append(record["message"])
    return found


def expect(pod: str, *wanted: str) -> list[str]:
    """Wait until a pod has all its messages; return what is wrong with them.

    The collector may read an old and a new file in any order, so the order is free.
    """
    deadline = time.monotonic() + SECONDS
    found: list[str] = []
    while time.monotonic() < deadline and len(found) < len(wanted):
        time.sleep(1)
        found = messages().get(pod, [])
    return [] if sorted(found) == sorted(wanted) else [f"{pod}: {found}, not {wanted}"]


def rotate(pods: Path, pod: str) -> None:
    """What the kubelet does with a file of 10 MiB: a new name, then a new file."""
    folder = pods / f"crm_{pod}_0a1b/app"
    (folder / LOG).rename(folder / ROTATED)
    write(pods, pod, LOG, rest(pod), ("F", AFTER))


def prepare(pods: Path) -> None:
    """The files that stand there before the collector starts."""
    pieces = [("P", FIRST), *[("P", "MARK" * 4096)] * 70, rest("long")]
    write(pods, "long", LOG, start("long"), *pieces, ("F", AFTER))
    for pod in ("late", "moved", "restart", "both"):
        write(pods, pod, LOG, start(pod), ("P", FIRST))
    write(pods, "whole", LOG, start("whole"), ("F", AFTER))
    write(pods, "streams", LOG, start("streams"), ("F", AFTER))
    write(pods, "streams", LOG, ("F", "MARK"), ("F", AFTER), stream="stderr")
    write(pods, "names", LOG, start("names"), *(("F", text) for text in named()))
    # Two files of one container, read in turns: the old one ends inside a line, and
    # the new one goes on with it. Both are larger than one turn of the reader.
    noise = [("F", NOISE)] * 200
    write(pods, "backlog", ROTATED, start("backlog"), *noise, ("P", FIRST))
    lines = [("P", FIRST), rest("backlog"), *noise, ("F", AFTER)]
    write(pods, "backlog", LOG, rest("backlog"), *lines)


def run(folder: Path, image: str, limit: str = LIMIT) -> None:
    """Start the collector on the files, without a network."""
    config = CONFIG.read_text(encoding="utf-8")
    assert config.count(LIMIT) == 1  # nosec B101
    (folder / CONFIG.name).write_text(config.replace(LIMIT, limit), encoding="utf-8")
    (folder / "console.yaml").write_text(CONSOLE, encoding="utf-8")
    argv = ["run", "--detach", "--name", NAME, "--network", "none", "--volume"]
    argv += [f"{folder}/pods:/var/log/pods:ro", "--volume"]
    argv += [f"{folder}/{CONFIG.name}:/etc/vector/collect.yaml:ro", "--volume"]
    argv += [f"{CONFIG.with_name('names.csv')}:/etc/vector/names.csv:ro", "--volume"]
    argv += [f"{folder}/console.yaml:/etc/vector/console.yaml:ro", "--volume"]
    docker(*argv, "/vector-data-dir", image, "--config-dir", "/etc/vector")


def names() -> list[str]:
    """Every name of a secret in every form, through the collector as it runs."""
    sent = named()
    deadline = time.monotonic() + SECONDS
    found: list[str] = []
    while time.monotonic() < deadline and len(found) <= len(sent):
        time.sleep(1)
        found = messages().get("names", [])
    pairs = zip(sent, found[1:], strict=False)
    gone = ("MARK", *LOOKS_GONE)
    clear = [text for text, line in pairs if any(part in line for part in gone)]
    lost = len(sent) + 1 - len(found)
    return (
        [f"in clear text: {len(clear)}, {clear}, lost: {lost}"] if clear or lost else []
    )


def grow(pods: Path) -> list[str]:
    """The lines go on while the collector reads."""
    found = expect("long", NO_START, TOO_LONG, AFTER)
    found += expect("streams", NO_START, AFTER, NO_START, AFTER)
    old, new = [NO_START, TOO_LONG], [NO_START, TOO_LONG, AFTER]
    found += expect("backlog", *old, *new, *[NOISE] * 400)
    for pod in ("late", "moved", "restart", "both"):
        found += expect(pod, NO_START, TOO_LONG)
    found += expect("whole", NO_START, AFTER)
    write(pods, "late", LOG, ("P", "MARK"), rest("late"), ("F", AFTER))
    # The new file starts inside a line. How the old one ended does not matter, because
    # it may not have been read to its end.
    rotate(pods, "moved")
    rotate(pods, "whole")
    found += expect("late", NO_START, TOO_LONG, AFTER)
    found += expect("moved", NO_START, TOO_LONG, NO_START, AFTER)
    return found + expect("whole", NO_START, AFTER, NO_START, AFTER)


def restart(pods: Path) -> list[str]:
    """The collector comes back inside a line, and knows nothing of its start."""
    # Vector writes down how far it has read, at the latest after ten seconds.
    time.sleep(11)
    docker("stop", "--time", "5", NAME)
    write(pods, "restart", LOG, rest("restart"), ("F", AFTER))
    # The old file was read to its end before the stop, so nothing tells how it ended.
    rotate(pods, "both")
    docker("start", NAME)
    found = expect("restart", NO_START, TOO_LONG, NO_START, AFTER)
    return found + expect("both", NO_START, TOO_LONG, NO_START, AFTER)


def forget(image: str) -> list[str]:
    """More files than the collector keeps in mind, each inside a line.

    For a file that it has forgotten the end of the line is withheld like a first line.
    """
    folder = Path(tempfile.mkdtemp(prefix=NAME))
    pods = folder / "pods"
    try:
        folder.chmod(0o755)
        for pod in MANY:
            write(pods, pod, LOG, start(pod), ("P", FIRST))
        run(folder, image, LOW_LIMIT)
        found = [line for pod in MANY for line in expect(pod, NO_START, TOO_LONG)]
        for pod in MANY:
            write(pods, pod, LOG, rest(pod), ("F", AFTER))
        deadline = time.monotonic() + SECONDS
        lines: dict[str, list[str]] = {}
        while time.monotonic() < deadline and not all(
            AFTER in lines.get(pod, []) for pod in MANY
        ):
            time.sleep(1)
            lines = messages()
        known = sorted([NO_START, TOO_LONG, AFTER])
        forgotten = sorted([*known, NO_START])
        ends = [sorted(lines.get(pod, [])) for pod in MANY]
        found += [f"limit: {end}" for end in ends if end not in (known, forgotten)]
        found += [] if forgotten in ends else ["limit: no file was forgotten"]
    finally:
        clean(folder)
    return found


def clean(folder: Path) -> None:
    """Remove the container and the files."""
    with contextlib.suppress(subprocess.CalledProcessError):
        docker("rm", "--force", "--volumes", NAME)
    shutil.rmtree(folder, ignore_errors=True)


def main() -> int:
    """Run every case and look for a part that must not be there."""
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    ((image),) = re.findall(r"^VECTOR_IMAGE = (\S+)$", makefile, re.MULTILINE)
    folder = Path(tempfile.mkdtemp(prefix=NAME))
    try:
        folder.chmod(0o755)
        prepare(folder / "pods")
        run(folder, image)
        found = [*names(), *grow(folder / "pods"), *restart(folder / "pods")]
        text = json.dumps(messages())
        found += ["a part of a withheld line came out"] if "MARK" in text else []
    finally:
        clean(folder)
    found += forget(image)
    print("\n".join(["FAIL", *(line[:600] for line in found)]) if found else "PASS")
    return int(bool(found))


if __name__ == "__main__":
    sys.exit(main())
