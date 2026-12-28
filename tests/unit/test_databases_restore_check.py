"""The check of a restored copy (platform/addons/databases/files/restore-check.sh)."""

from __future__ import annotations

import os
import subprocess  # nosec B404
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__)
    .resolve()
    .parents[2]
    .joinpath("platform/addons/databases/files/restore-check.sh")
)
# Answers like psql: $4 is the connection string, the last argument the statement.
PSQL = """#!/bin/bash
target="$4" statement="${@: -1}"
[[ $target == *"sslmode=require"* ]] || exit 9
host=${target#host=}; host=${host%% *}
base=${target#*dbname=}; base=${base%% *}
[[ $target == *" user=owner-of-$base "* ]] || exit 7
[ "$PGPASSWORD" = "password-of-$base" ] || exit 8
[ -e "$FAKE/$host.$base.down" ] && exit 2
[ "$statement" = "select 1" ] || echo "$statement" >>"$FAKE/asked"
if [ -e "$FAKE/$host.$base.restarts" ] && [ "$statement" != "select 1" ]; then
  rm "$FAKE/$host.$base.restarts"
  echo "half an answer"
  exit 2
fi
[ -e "$FAKE/$host.$base.broken" ] && [[ $statement != *pg_class* ]] && exit 1
case $statement in
  "select 1") echo 1 ;;
  *pg_class*) cut -d' ' -f1 "$FAKE/$host.$base" 2>/dev/null || true ;;
  *)
    table=${statement##*from }
    grep "^${table% t} " "$FAKE/$host.$base" | cut -d' ' -f2-
    ;;
esac
"""


@pytest.fixture
def run(tmp_path: Path):
    """Run the script with a psql that reads its answers from files."""
    script = tmp_path / "restore-check.sh"
    script.write_text(
        SCRIPT.read_text(encoding="utf-8").replace("/logins/", f"{tmp_path}/logins/"),
        encoding="utf-8",
    )
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "psql").write_text(PSQL, encoding="utf-8")
    (fake / "psql").chmod(0o755)
    for name in ("core", "users"):
        login = tmp_path / "logins" / name
        login.mkdir(parents=True)
        (login / "password").write_text(f"password-of-{name}", encoding="utf-8")
        # The owner of a database may have another name (`owner` in the values).
        (login / "username").write_text(f"owner-of-{name}", encoding="utf-8")

    def call(files: dict[str, str], compare: str = "true", wait: str = "5"):
        for name, text in files.items():
            (fake / name).write_text(text, encoding="utf-8")
        env = {
            "PATH": f"{fake}:{os.environ['PATH']}",
            "FAKE": str(fake),
            "DATABASES": "core users",
            "COMPARE": compare,
            "WAIT_SECONDS": wait,
            "RETRY_SECONDS": "3",
        }
        return subprocess.run(  # nosec B603 B607
            ["bash", str(script)], env=env, capture_output=True, text=True, timeout=60
        )

    return call


SAME = {
    "pg-rw.users": "public.accounts 3 42\npublic.keys 1 7\n",
    "pg-restore-rw.users": "public.accounts 3 42\npublic.keys 1 7\n",
}


def test_an_equal_copy_passes_and_shows_counts(run) -> None:
    done = run(SAME)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "public.accounts 3 42" in done.stdout
    assert "OK: users is the same in pg" in done.stdout
    assert "(no table)" in done.stdout  # core
    assert done.stdout.endswith("PASSED\n")


@pytest.mark.parametrize(
    "copy", ["public.accounts 2 40\npublic.keys 1 7\n", "public.accounts 3 42\n", ""]
)
def test_a_different_copy_fails_and_shows_the_difference(run, copy: str) -> None:
    done = run({**SAME, "pg-restore-rw.users": copy})
    assert done.returncode == 1
    assert "FAIL: users differs" in done.stdout
    assert "PASSED" not in done.stdout


def test_a_time_in_the_past_is_only_listed(run) -> None:
    done = run({**SAME, "pg-restore-rw.users": "public.accounts 2 40\n"}, "false")
    assert done.returncode == 0
    assert "public.accounts 2 40" in done.stdout
    assert "differs" not in done.stdout


@pytest.mark.parametrize(
    ("host", "message"),
    [
        ("pg-restore-rw", "FAIL: users: the restored copy cannot be read"),
        ("pg-rw", "FAIL: users: pg cannot be read"),
    ],
)
def test_a_database_that_does_not_answer_fails(run, host: str, message: str) -> None:
    done = run({**SAME, f"{host}.users.down": ""})
    assert done.returncode == 1
    assert message in done.stdout


def test_a_copy_that_never_starts_fails(run) -> None:
    done = run({**SAME, "pg-restore-rw.core.down": ""}, wait="1")
    assert done.returncode == 1
    assert "pg-restore does not answer after 1 s" in done.stdout


@pytest.mark.parametrize("host", ["pg-restore-rw", "pg-rw"])
def test_a_restart_during_the_check_is_waited_for(run, host: str) -> None:
    """The operator restarts the copy once, right after its first answer."""
    done = run({**SAME, f"{host}.users.restarts": ""})
    assert done.returncode == 0, done.stdout + done.stderr
    assert "half an answer" not in done.stdout
    assert done.stdout.endswith("PASSED\n")


def test_a_table_that_cannot_be_read_fails_at_once(run, tmp_path: Path) -> None:
    done = run({**SAME, "pg-restore-rw.users.broken": ""})
    assert done.returncode == 1
    assert "FAIL: users: the restored copy cannot be read" in done.stdout
    asked = (tmp_path / "bin/asked").read_text(encoding="utf-8")
    assert asked.count("from public.accounts t") == 1
