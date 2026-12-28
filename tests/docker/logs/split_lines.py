"""Lines in pieces, as the collector gets them from the container runtime.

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

Piece = tuple[str, str]


def write(folder: Path, pod: str, name: str, *pieces: Piece) -> None:
    """Add pieces to a log file of a pod, in the form of the container runtime."""
    target = folder / f"crm_{pod}_0a1b/app"
    target.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with (target / name).open("a", encoding="utf-8") as file:
        file.writelines(f"{stamp} stdout {part} {text}\n" for part, text in pieces)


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


def expect(pod: str, wanted: list[str]) -> list[str]:
    """Wait until a pod has all its messages; return what is wrong with them."""
    deadline = time.monotonic() + SECONDS
    found: list[str] = []
    while time.monotonic() < deadline and len(found) < len(wanted):
        time.sleep(1)
        found = messages().get(pod, [])
    return [] if found == wanted else [f"{pod}: {found}, not {wanted}"]


def prepare(pods: Path) -> None:
    """The files that stand there before the collector starts."""
    pieces = [("P", FIRST), *[("P", "MARK" * 4096)] * 70, rest("long")]
    write(pods, "long", LOG, start("long"), *pieces, ("F", AFTER))
    for pod in ("late", "moved", "restart"):
        write(pods, pod, LOG, start(pod), ("P", FIRST))
    write(pods, "whole", LOG, start("whole"))
    # Not read yet: the old file ends inside a line, and the new one goes on with it.
    # The old one is larger than one turn of the reader, and both hold a cut line.
    noise = [("F", NOISE)] * 200
    write(pods, "backlog", ROTATED, start("backlog"), *noise, ("P", FIRST))
    time.sleep(1.1)
    lines = [rest("backlog"), ("P", FIRST), rest("backlog"), ("F", AFTER)]
    write(pods, "backlog", LOG, *lines)


def run(folder: Path, image: str) -> None:
    """Start the collector on the files, without a network."""
    (folder / "console.yaml").write_text(CONSOLE, encoding="utf-8")
    argv = ["run", "--detach", "--name", NAME, "--network", "none", "--volume"]
    argv += [f"{folder}/pods:/var/log/pods:ro", "--volume"]
    argv += [f"{CONFIG}:/etc/vector/collect.yaml:ro", "--volume"]
    argv += [f"{folder}/console.yaml:/etc/vector/console.yaml:ro", "--volume"]
    docker(*argv, "/vector-data-dir", image, "--config-dir", "/etc/vector")


def grow(pods: Path) -> list[str]:
    """The lines go on while the collector reads."""
    found = expect("long", [start("long")[1], TOO_LONG, AFTER])
    wanted = [start("backlog")[1], *[NOISE] * 200, TOO_LONG, TOO_LONG, AFTER]
    found += expect("backlog", wanted)
    for pod in ("late", "moved", "restart"):
        found += expect(pod, [start(pod)[1], TOO_LONG])
    found += expect("whole", [start("whole")[1]])
    write(pods, "late", LOG, ("P", "MARK"), rest("late"), ("F", AFTER))
    # The runtime starts a new file between two pieces.
    folder = pods / "crm_moved_0a1b/app"
    (folder / LOG).rename(folder / ROTATED)
    write(pods, "moved", LOG, rest("moved"), ("F", AFTER))
    # Here the old file ended with a whole line. The first one of the new file could
    # still be the end of a line whose start comes later, so it is lost too.
    folder = pods / "crm_whole_0a1b/app"
    (folder / LOG).rename(folder / ROTATED)
    write(pods, "whole", LOG, rest("whole"), ("F", AFTER))
    for pod in ("late", "moved"):
        found += expect(pod, [start(pod)[1], TOO_LONG, AFTER])
    return found + expect("whole", [start("whole")[1], NO_START, AFTER])


def restart(pods: Path) -> list[str]:
    """The collector comes back inside a line, and knows nothing of its start."""
    # Vector writes down every second how far it has read.
    time.sleep(3)
    docker("stop", "--time", "5", NAME)
    write(pods, "restart", LOG, rest("restart"), ("F", AFTER))
    write(pods, "new", LOG, start("new"), ("F", AFTER))
    docker("start", NAME)
    found = expect("restart", [start("restart")[1], TOO_LONG, NO_START, AFTER])
    # A file that is read from its first byte loses nothing.
    return found + expect("new", [start("new")[1], AFTER])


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
        found = [*grow(folder / "pods"), *restart(folder / "pods")]
        text = json.dumps(messages())
        found += ["a part of a withheld line came out"] if "MARK" in text else []
    finally:
        clean(folder)
    print("\n".join(["FAIL", *(line[:600] for line in found)]) if found else "PASS")
    return int(bool(found))


if __name__ == "__main__":
    sys.exit(main())
