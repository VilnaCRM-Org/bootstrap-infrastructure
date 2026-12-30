"""The rules for lines of programs against the ones that were live before them.

Runs both on every made-up line of masking_cases.py, in one program each of the pinned
Vector. No line may bring out MARK, and none may show a word that the rules before
hid. That holds for new names and forms too, which no single record can. Needs Docker,
half a minute and only the standard library.
"""

from __future__ import annotations

import json
import re
import subprocess  # nosec B404 - docker with fixed arguments
import sys
import tempfile
from collections import Counter
from pathlib import Path

from masking_cases import LOOKS_GONE, MASKS, cases, named, related

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / "platform/addons/logs/files/collect.yaml"
BEFORE = Path(__file__).with_name("masking_before.vrl")
FILE = "/var/log/pods/crm_web-1_0a1b/web/0.log"
HEAD = "2026-12-28T10:00:00Z stdout F "
# Shown again on purpose: the addresses of pods, nodes and the program itself.
INSIDE = re.compile(r"\b(?:10|127)(?:\.\d{1,3}){3}\b")
# The value of a secret that is not set tells nothing.
EMPTY = ("null", "true", "false")


def pinned() -> str:
    """The image of the collector."""
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    ((image),) = re.findall(r"^VECTOR_IMAGE = (\S+)$", makefile, re.MULTILINE)
    return image


def rules(step: str = "container_lines") -> str:
    """The program of one step, without a parser for YAML."""
    text = CONFIG.read_text(encoding="utf-8").split(f"\n  {step}:\n")[1]
    block = text.split("    source: |-\n")[1]
    lines = []
    for line in block.splitlines():
        if line.strip() and not line.startswith("      "):
            break
        lines.append(line[6:])
    return "\n".join(lines)


def run(image: str, program: str, records: list[dict[str, str]]) -> list[str]:
    """What the program makes of each record, as text."""
    with tempfile.TemporaryDirectory(prefix="logs-masking-") as name:
        folder = Path(name)
        folder.chmod(0o755)
        (folder / "rules.vrl").write_text(program, encoding="utf-8")
        lines = "".join(json.dumps(record) + "\n" for record in records)
        (folder / "in.json").write_text(lines, encoding="utf-8")
        argv = ["docker", "run", "--rm", "--network", "none", "--env"]
        argv += ["VECTOR_NODE_NAME=node-test", "--volume", f"{folder}:/in:ro", image]
        argv += ["vrl", "--input", "/in/in.json", "--program", "/in/rules.vrl"]
        done = subprocess.run(argv, capture_output=True, text=True)  # nosec B603
    # The program prints a colour code as it is, which strict JSON does not allow.
    answers = [line for line in done.stdout.split("\n") if line.startswith('"')]
    found = [json.loads(line, strict=False) for line in answers]
    if done.returncode or len(found) != len(records):
        print(done.stderr[-2000:])
        raise SystemExit(f"FAIL: {len(found)} answers for {len(records)} lines")
    return found


def words(text: str) -> Counter[str]:
    """The words of a line, without the markers of the rules."""
    text = re.sub(rf"\[(?:{'|'.join(MASKS)}|login)\]", " ", INSIDE.sub(" ", text))
    found = re.findall(r"[A-Za-z0-9]{2,}", text)
    return Counter(word for word in found if word not in EMPTY)


def main() -> int:
    """Compare, and print the lines that show too much."""
    image = pinned()
    listed = [
        case["inputs"][0]["log_fields"]["message"].removeprefix(HEAD)
        for case in cases()
    ]
    strict = named()
    sent = strict + listed + related()
    records = [{"file": FILE, "message": HEAD + text} for text in sent]
    after = run(image, f"{rules()}\nstring!(.message)", records)
    before = run(
        image, BEFORE.read_text(encoding="utf-8"), [{"text": text} for text in sent]
    )
    gone = ("MARK", *LOOKS_GONE)
    clear = [
        text
        for text, line in zip(strict, after, strict=False)
        if any(part in line for part in gone)
    ]
    more = [
        (text, new)
        for text, old, new in zip(sent, before, after, strict=True)
        if (words(new) & words(text)) - words(old)
    ]
    print(
        f"{len(sent)} lines, in clear text: {len(clear)}, more than before: {len(more)}"
    )
    for item in [*clear[:20], *more[:20]]:
        print("FAIL:", item)
    return 1 if clear or more else 0


if __name__ == "__main__":
    sys.exit(main())
