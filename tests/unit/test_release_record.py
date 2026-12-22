"""Unit tests for the canonical release record (S6.3)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import release_record as rr  # noqa: E402

VALUES: dict[str, str] = {
    "service": "website",
    "source_sha": "a" * 40,
    "image_digest": "sha256:" + "b" * 64,
    "chart_version": "1.2.3",
    "chart_digest": "sha256:" + "c" * 64,
}


def record(**overrides: Any) -> rr.ReleaseRecord:
    return rr.ReleaseRecord(**{**VALUES, **overrides})


def test_the_full_record_is_the_documented_yaml() -> None:
    text = record().render()
    assert yaml.safe_load(text) == {
        "schemaVersion": 1,
        "service": "website",
        "source-sha": "a" * 40,
        "image": {"digest": "sha256:" + "b" * 64},
        "chart": {"version": "1.2.3", "digest": "sha256:" + "c" * 64},
    }
    assert rr.parse(text, "website") == record()


def test_values_stay_strings_when_they_look_like_numbers() -> None:
    text = record(source_sha="1" * 40, chart_version="1.2.3-0").render()
    document = yaml.safe_load(text)
    assert document["source-sha"] == "1" * 40
    assert document["chart"]["version"] == "1.2.3-0"
    exponent = record(source_sha="1e" + "5" * 38).render()
    assert yaml.safe_load(exponent)["source-sha"] == "1e" + "5" * 38


def test_the_first_digest_line_is_the_image() -> None:
    # The website build reads its predecessor from the first `digest:` line.
    lines = [line.strip() for line in record().render().splitlines()]
    digests = [line for line in lines if line.startswith("digest: ")]
    assert digests[0] == "digest: " + VALUES["image_digest"]


def test_the_placeholder_holds_no_release() -> None:
    text = rr.placeholder("website")
    assert yaml.safe_load(text) == {"schemaVersion": 1, "service": "website"}
    assert rr.parse(text, "website") is None
    with pytest.raises(rr.RecordError):
        rr.placeholder("Web/site")


@pytest.mark.parametrize(
    "overrides",
    [
        {"service": "Website"},
        {"service": "a/b"},
        {"source_sha": "a" * 39},
        {"source_sha": "A" * 40},
        {"source_sha": "a" * 40 + "\n"},
        {"image_digest": "b" * 64},
        {"image_digest": "sha256:" + "b" * 63},
        {"chart_version": ""},
        {"chart_version": "1.2"},
        {"chart_version": "1.2.\u0663"},
        {"chart_version": "1.2.3+build"},
        {"chart_version": '1.2.3"\nx: y'},
        {"chart_version": None},
        {"chart_digest": "latest"},
    ],
)
def test_invalid_values_are_refused(overrides: dict[str, Any]) -> None:
    with pytest.raises(rr.RecordError):
        record(**overrides)


@pytest.mark.parametrize(
    "change",
    [
        lambda text: text + "extra: 1\n",
        lambda text: text + "---\nservice: other\n",
        lambda text: text.removesuffix("\n"),
        lambda text: text.replace("website", "other"),
        lambda text: text.replace("schemaVersion: 1", "schemaVersion: 2"),
        lambda text: text.replace("b" * 64, "latest"),
        lambda text: text.replace("# Written", "# Edited"),
        lambda text: text.replace("\n", "\r\n"),
        lambda text: "",
    ],
)
def test_only_the_canonical_bytes_parse(change: Any) -> None:
    for text in (record().render(), rr.placeholder("website")):
        changed = change(text)
        if changed != text:
            with pytest.raises(rr.RecordError):
                rr.parse(changed, "website")
