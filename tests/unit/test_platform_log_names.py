"""The list of names for safe log records comes from the source of the services."""

from __future__ import annotations

import csv
import subprocess  # nosec B404 - git with fixed arguments
from pathlib import Path

import pytest
from test_platform_tree_support import ROOT

# isort: split
# The import above puts `scripts` on the path.
import platform_log_names as names

LOCK = """[[package]]
name = "sqlx-core"

[[package]]
name = "Odd.Name"
"""
MANIFEST = '[package]\nname = "user-domain"\n'
FILES = {
    "Cargo.lock": LOCK,
    "crates/user/domain/Cargo.toml": MANIFEST,
    "crates/user/domain/src/lib.rs": "",
    "crates/user/domain/src/mail.rs": "",
    "crates/user/domain/src/mail/address.rs": "",
    "crates/user/domain/src/mail/tests.rs": "",
    "crates/user/domain/src/tests/mail.rs": "",
    "crates/user/domain/build.rs": "",
    "crates/user/domain/src/Odd Name.rs": "",
    "docs/src/other.rs": "",
}


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """A service with one commit."""
    folder = tmp_path / "user-service"
    for name, text in FILES.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    who = ["-c", "user.name=test", "-c", "user.email=test@example.test"]
    commit = [*who, "-c", "commit.gpgsign=false", "commit", "--quiet", "-m", "test"]
    for argv in (["init", "--quiet"], ["add", "."], commit):
        subprocess.run(["git", "-C", str(folder), *argv], check=True)  # nosec B603 B607
    return folder


def test_the_list_holds_files_modules_and_crates(
    checkout: Path, tmp_path: Path
) -> None:
    out = tmp_path / "names.csv"
    assert names.main(["--out", str(out), str(checkout)]) == 0
    with out.open(encoding="utf-8") as file:
        rows = [tuple(row) for row in csv.reader(file)]
    head = names.git(checkout, "rev-parse", "HEAD").strip()
    assert rows == [
        ("kind", "name"),
        ("source", f"user-service@{head}"),
        ("crate", "sqlx_core"),
        ("crate", "static_web_server"),
        ("file", "crates/user/domain/src/lib.rs"),
        ("file", "crates/user/domain/src/mail.rs"),
        ("file", "crates/user/domain/src/mail/address.rs"),
        ("module", "user_domain"),
        ("module", "user_domain::mail"),
        ("module", "user_domain::mail::address"),
    ]


def test_the_make_target_reads_the_services_of_the_list() -> None:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    target = makefile.split("\nplatform-log-names:")[1].split("\n\n")[0]
    text = names.LIST.read_text(encoding="utf-8")
    for service in ("user-service", "api-gateway-service"):
        assert f" .artifacts/log-names/{service}" in target
        assert f"\nsource,{service}@" in text
