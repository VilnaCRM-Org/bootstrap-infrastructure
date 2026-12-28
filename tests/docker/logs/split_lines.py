"""Lines in pieces, as the collector gets them from the container runtime.

Runs the pinned Vector with ``files/collect.yaml`` on files that grow while it reads. A
line that is too long, and one whose end does not come in time, must leave a marker with
the pod and nothing of the text, also when the rest arrives later. ``vector test``
cannot wait, so this needs Docker, about a minute and only the standard library.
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
# The parts of a secret must not come out. 70 pieces of 16 KiB are more than 1 MiB.
SECRET = '{"message":"m","password":"MARK-ONE'
LONG = [("P", SECRET), *[("P", "MARK" * 4096)] * 70, ("P", "MARK-TWO"), ("F", 'MARK"}')]
AFTER = [("F", "the next line")]
SECONDS = 120


def write(folder: Path, pod: str, pieces: list[tuple[str, str]], name: str) -> None:
    """Add pieces to a log file of a pod, in the form of the container runtime."""
    target = folder / f"crm_{pod}_0a1b/app"
    target.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with (target / name).open("a", encoding="utf-8") as file:
        file.writelines(f"{stamp} stdout {part} {text}\n" for part, text in pieces)


def lines() -> dict[str, list[str]]:
    """What has come out, for each pod."""
    text = subprocess.run(  # nosec B603 B607
        ["docker", "logs", NAME], check=True, capture_output=True, text=True
    ).stdout
    found: dict[str, list[str]] = {}
    for line in text.splitlines():
        record = json.loads(line)
        # Without these nobody could find the place of the loss.
        assert record["namespace"] == "crm" and record["timestamp"]  # nosec B101
        found.setdefault(record["pod"], []).append(record["message"])
    return found


def wait(pod: str, message: str) -> bool:
    """Whether a message of a pod comes in time."""
    deadline = time.monotonic() + SECONDS
    while time.monotonic() < deadline:
        if message in lines().get(pod, []):
            return True
        time.sleep(1)
    return False


def clean() -> None:
    """Remove the container."""
    with contextlib.suppress(subprocess.CalledProcessError):
        subprocess.run(  # nosec B603 B607
            ["docker", "rm", "--force", "--volumes", NAME],
            check=True,
            capture_output=True,
        )


def main() -> int:
    """Write the pieces, wait for the markers, then send the rest."""
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    ((image),) = re.findall(r"^VECTOR_IMAGE = (\S+)$", makefile, re.MULTILINE)
    folder = Path(tempfile.mkdtemp(prefix=NAME))
    clean()
    try:
        folder.chmod(0o755)
        (folder / "console.yaml").write_text(CONSOLE, encoding="utf-8")
        # Vector knows a file by its first line, so each needs one of its own.
        for pod in ("long", "late", "moved"):
            write(folder / "pods", pod, [("F", f"start {pod}")], "0.log")
        write(folder / "pods", "long", [*LONG, *AFTER], "0.log")
        write(folder / "pods", "late", [("P", SECRET)], "0.log")
        write(folder / "pods", "moved", [("P", SECRET)], "0.log")
        argv = ["docker", "run", "--detach", "--name", NAME, "--network", "none"]
        argv += ["--volume", f"{folder}/pods:/var/log/pods:ro", "--volume"]
        argv += [f"{CONFIG}:/etc/vector/collect.yaml:ro", "--volume"]
        argv += [f"{folder}/console.yaml:/etc/vector/console.yaml:ro"]
        argv += ["--volume", "/vector-data-dir", image, "--config-dir", "/etc/vector"]
        subprocess.run(argv, check=True, capture_output=True)  # nosec B603
        found = []
        if not (wait("long", "[withheld: too long]") and wait("long", AFTER[0][1])):
            found.append("a line that is too long leaves no marker")
        # The runtime starts a new file between two pieces.
        moved = folder / "pods/crm_moved_0a1b/app"
        (moved / "0.log").rename(moved / "0.log.20261229-000000")
        write(folder / "pods", "moved", [("F", 'MARK-TWO"}'), *AFTER], "0.log")
        if not wait("moved", AFTER[0][1]):
            found.append("a new file stops the lines")
        if not wait("late", "[withheld: no end]"):
            found.append("a line without its end leaves no marker")
        write(
            folder / "pods", "late", [("P", "MARK"), ("F", 'MARK"}'), *AFTER], "0.log"
        )
        if not wait("late", AFTER[0][1]):
            found.append("the line after a withheld one is missing")
        text = json.dumps(lines())
        found += [f"a part of a secret came out: {text}"] if "MARK" in text else []
    finally:
        clean()
        shutil.rmtree(folder, ignore_errors=True)
    print("\n".join(["FAIL", *found]) if found else "PASS")
    return int(bool(found))


if __name__ == "__main__":
    sys.exit(main())
