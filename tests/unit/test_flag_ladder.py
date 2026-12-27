"""Tests of the example of an exposure ladder (issue 477, S9.10).

The linter of the experiments (issue 738) judges a real flag file. This keeps the
example that people copy complete, and the same in the document and in the file.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "tests/fixtures/flags/ladder.yaml"
FLAG: dict[str, Any] = yaml.safe_load(EXAMPLE.read_text())["website.new-search"]


def test_the_example_has_every_step_in_order() -> None:
    steps = FLAG["scheduledRollout"]
    shares = [
        step["defaultRule"].get("percentage", {"on": 100, "off": 0}) for step in steps
    ]
    assert [share["on"] for share in shares] == [1, 5, 25, 50, 100]
    assert all(share["on"] + share["off"] == 100 for share in shares)
    dates = [step["date"] for step in steps]
    assert dates == sorted(set(dates))
    last = steps[-1]["defaultRule"]
    assert last.get("variation") == "on" or last["percentage"]["on"] == 100
    assert FLAG["codeDefault"] is False
    assert FLAG["defaultRule"] == {"variation": "off"}


def test_the_document_shows_the_same_example() -> None:
    text = (ROOT / "docs/feature-flags.md").read_text()
    blocks = re.findall(r"```yaml\n(website\.new-search:.*?)```", text, re.S)
    assert [yaml.safe_load(block) for block in blocks] == [{"website.new-search": FLAG}]


def test_the_template_is_the_one_that_the_document_names() -> None:
    names = re.findall(
        r"\?template=([\w.-]+)", (ROOT / "docs/feature-flags.md").read_text()
    )
    assert names
    assert all((ROOT / ".github/PULL_REQUEST_TEMPLATE" / n).is_file() for n in names)
