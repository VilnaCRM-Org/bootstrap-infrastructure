"""One line must not hold the collector, whatever a client puts into it.

A program can log a text of a client, so a line can be made to cost much. This runs
the two programs of ``files/collect.yaml`` for container lines on shapes of nearly
16 KiB, the longest line that passes, and measures each one. Needs Docker, some
seconds and only the standard library.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable
from typing import Any

from masking_compare import FILE, HEAD, pinned, rules, run

SIZE = 16_000
COPIES = 5
# For the fastest of the copies. The worst took 16 ms on a busy machine of four cores.
# Before the limits a list of 8000 numbers behind a name took 2600 ms.
LIMIT_MS = 60
LOOKUP = re.compile(r'get_enrichment_table_record\("names", .*?\) \?\? \{\}')


def packed(value: Any) -> str:
    """JSON without spaces."""
    return json.dumps(value, separators=(",", ":"))


def largest(make: Callable[[int], Any]) -> str:
    """The longest document of a shape that fits into one line."""
    low, high = 1, SIZE
    while low < high:
        middle = (low + high + 1) // 2
        if len(packed(make(middle))) <= SIZE:
            low = middle
        else:
            high = middle - 1
    return packed(make(low))


def keys(count: int, name: str) -> dict[str, int]:
    """An object with many keys."""
    return {f"{name}{number}": number for number in range(count)}


def nested(levels: int) -> str:
    """JSON in JSON, some levels deep."""
    text = packed({"token": "x", "a": "y" * 200})
    for _ in range(levels):
        text = packed({"m": text})
    return text


def shapes() -> dict[str, str]:
    """Each shape by its name."""
    found = {
        "a list": largest(lambda n: ["pwd", *[1] * n]),
        "a list in a text": largest(lambda n: {"message": packed(["pwd", *[1] * n])}),
        "a list below the limit": packed(["pwd", *["x \\n token=1"] * 990])[:SIZE],
        "lists of 60": largest(lambda n: [["pwd", *[1] * 60]] * n),
        "small lists": largest(lambda n: [["pwd", 1, 1]] * n),
        "small lists below the limit": packed([["pwd", "token=1 x"]] * 480),
        "a list of texts": largest(lambda n: ["token=1"] * n),
        "deep lists": '["pwd",' * 100 + "1" + "]" * 100,
        "an object": largest(lambda n: keys(n, "pwd")),
        "an object with one name": largest(lambda n: {**keys(n, "k"), "pwd": 1}),
        "an object below the limit": packed({**keys(990, "key"), "pwd": 1}),
        "objects of 15": packed([keys(15, "pwd")] * 60),
        "pairs": largest(lambda n: [{"name": "pwd", "value": 1}] * n),
        "a pair with many keys": largest(lambda n: {"name": "pwd", **keys(n, "k")}),
        "JSON in JSON": nested(6),
    }
    pieces = [
        "token ",
        "a-token ",
        "a-",
        "token_",
        " is",
        "\\",
        "\\ntoken",
        "a.rs:1 token ",
    ]
    pieces += [
        "token/",
        "a.b.",
        "A\\",
        "a::",
        "1.",
        "a:",
        "abcdef0123",
        "a@a.",
        "+1",
        "[",
    ]
    pieces += ["eyJaaaaa.", "crates/a/b.rs:1 ", "crates/", '"\\"', "\x1b[1m", "\x1b["]
    for piece in pieces:
        found[f"many {piece!r}"] = (piece * SIZE)[:SIZE]
    found["token and many ' is'"] = "token" + " is" * 5000
    return found


def main() -> int:
    """Measure every shape in both programs, and print the slow ones."""
    sent = [(name, line) for name, line in shapes().items() for _ in range(COPIES)]
    # In a namespace that has both records.
    records = [{"file": FILE, "message": HEAD + line} for _, line in sent]
    slow = 0
    for step in ("container_lines", "safe_lines"):
        # Only a running collector has the list of names. A lookup takes microseconds.
        program = LOOKUP.sub('parse_json("{}") ?? {}', rules(step))
        program = f"began = now()\n{program}\nlast = now()\n"
        program += 'took = to_unix_timestamp(last, "microseconds")\n'
        program += (
            'took = took - to_unix_timestamp(began, "microseconds")\nto_string(took)'
        )
        best: dict[str, float] = {}
        for (name, _), took in zip(sent, run(pinned(), program, records), strict=True):
            best[name] = min(best.get(name, 1e9), int(took) / 1000)
        most, name = max((took, shape) for shape, took in best.items())
        print(f"{step}: at most {most:.1f} ms, {name}")
        bad = {shape: took for shape, took in best.items() if took > LIMIT_MS}
        slow += len(bad)
        for shape, took in bad.items():
            print(f"FAIL: {took:.0f} ms, {shape}")
    return int(slow > 0)


if __name__ == "__main__":
    sys.exit(main())
