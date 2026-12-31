"""Keep a second copy of the backups in a locked bucket (S36.14, S36.13).

copy     Write each object that has no copy yet to the locked bucket. With --prune also
         delete the copies that are older than 35 days and whose object is gone, while
         the databases have a base backup of the last two days.
check    Fail when an object is older than an hour and has no copy.
restore  Write the copies of one backup bucket into an empty bucket, with their
         first names; the newest copies that were made before a given time.
fetch    The same into a new folder, for a copy outside Cloudflare.
lock     Put one empty object into the locked bucket and prove that it stays.
scope    Prove that the SOURCE_ key pair cannot read or change another bucket.

A locked object cannot be overwritten, and Barman writes ``backup.info`` more than once.
So the name of a copy is ``<bucket>/<name>@<etag>``: every version stays until the lock
ends. ``docs/backup-copy.md`` is the runbook. Objects of the databases are encrypted
with a key of ours; with BACKUP_SSE_KEY they are read and written with it. They have an
own locked bucket, because a token that writes a bucket can also read it, and the pod
that copies them must not read the snapshots of etcd.

It uses only the standard library, because it runs in the cluster (add-on
``backup-copy``, which holds a copy of this file; a unit test keeps them equal).
Each bucket has its own key pair: SOURCE_, COPY_ and RESTORE_ before ACCESS_KEY_ID and
SECRET_ACCESS_KEY. ``check`` also takes the read token of CI. Without
``--go``, ``copy``, ``restore``, ``fetch`` and ``lock`` print what they would do.
Exit codes: 0 good, 1 a problem, 2 usage. Each failure ends with one line on stderr,
because the cluster keeps no other trace of a Job.
"""

from __future__ import annotations

import argparse
import datetime
import os
import signal
import sys
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path, PurePosixPath

import r2_objects as r2

# Each backup bucket and the locked bucket of its copies.
LOCKED = {
    "backups-etcd": "backups-copy-locked",
    "backups-pg": "backups-pg-locked",
    "backups-pg-rehearsal": "backups-copy-locked",
}
SOURCES = tuple(LOCKED)
FORBIDDEN = 403
MAX_LAG = datetime.timedelta(hours=1)
# Longer than the 30 days of the lock and than the 14 days of the backups.
KEEP = datetime.timedelta(days=35)
# `pg` makes a base backup every day; without it the WAL files restore nothing.
BASE_AGE = datetime.timedelta(days=2)


class Stopped(Exception):
    """The cluster ends the run. The handlers of a failed object catch R2Error only."""


def stop(_number: int, _frame: object) -> None:
    """Turn SIGTERM into an exception. The first process of a container ignores it."""
    raise Stopped


def copy_name(bucket: str, item: r2.Item) -> str:
    """Return the name of the copy of one version of an object."""
    return f"{bucket}/{item.key}@{item.etag}"


def missing(source: r2.Bucket, locked: r2.Bucket) -> list[r2.Item]:
    """Return the objects without a copy, the oldest first."""
    items = list(source.items())
    if not items:
        raise r2.R2Error(f"{source.name} is empty, so there is no backup to copy")
    copies = {item.key for item in locked.items(f"{source.name}/")}
    left = [item for item in items if copy_name(source.name, item) not in copies]
    return sorted(left, key=lambda item: (item.modified, item.key))


def move(
    source: r2.Bucket, item: r2.Item, target: r2.Bucket, name: str, sse: str | None
) -> None:
    """Copy one object through a file that only this user can read."""
    if item.size > r2.MAX_PUT:
        raise r2.R2Error(f"an object of {item.size} bytes needs a multipart upload")
    with tempfile.TemporaryDirectory(prefix="backup-copy-") as folder:
        path = Path(folder) / "object"
        source.download(item, path, sse)
        target.upload(name, path, sse)


def copy(
    source: r2.Bucket, locked: r2.Bucket, sse: str | None, go: bool
) -> tuple[int, int]:
    """Copy what is missing; one bad object does not stop the others."""
    left = missing(source, locked)
    failed = 0
    for item in left if go else ():
        try:
            move(source, item, locked, copy_name(source.name, item), sse)
        except r2.R2Error as error:
            failed += 1
            print(f"error: {item.key}: {error}", file=sys.stderr)
    return len(left), failed


def has_new_base(
    source: r2.Bucket, items: Iterable[r2.Item], sse: str | None, now: datetime.datetime
) -> bool:
    """Say whether Barman finished a base backup in the last two days."""
    found = [(PurePosixPath(item.key), item) for item in items]
    data = {path.parent for path, _ in found if path.name.startswith("data.tar")}
    for path, item in found:
        new = now - item.modified < BASE_AGE and path.parent in data
        if new and path.name == "backup.info":
            with tempfile.TemporaryDirectory(prefix="backup-copy-") as folder:
                info = Path(folder) / "info"
                source.download(item, info, sse)
                if "status=DONE" in info.read_text("utf-8").splitlines():
                    return True
    return False


def expired(
    source: r2.Bucket, locked: r2.Bucket, sse: str | None, now: datetime.datetime
) -> list[r2.Item]:
    """Return the old copies of the versions that the source does not hold any more."""
    items = list(source.items())
    if not has_new_base(source, items, sse, now):
        raise r2.R2Error(f"{source.name} has no new base backup, so no copy may go")
    names = {copy_name(source.name, item) for item in items}
    return [
        item
        for item in locked.items(f"{source.name}/")
        if item.key not in names and now - item.modified > KEEP
    ]


def prune(
    source: r2.Bucket, locked: r2.Bucket, sse: str | None, go: bool
) -> tuple[int, int]:
    """Delete the expired copies; one that stays does not stop the others."""
    old = expired(source, locked, sse, r2.utc_now())
    failed = 0
    for item in old if go else ():
        try:
            locked.delete(item.key)
        except r2.R2Error as error:
            failed += 1
            print(f"error: {item.key}: {error}", file=sys.stderr)
    return len(old), failed


def late(items: Iterable[r2.Item], now: datetime.datetime) -> list[r2.Item]:
    """Return the objects that should have a copy by now."""
    return [item for item in items if now - item.modified > MAX_LAG]


def versions(
    locked: r2.Bucket, bucket: str, before: datetime.datetime
) -> dict[str, r2.Item]:
    """Return the newest copy of each object that was written before a time."""
    chosen: dict[str, r2.Item] = {}
    prefix = f"{bucket}/"
    for item in sorted(locked.items(prefix), key=lambda item: item.modified):
        name, mark, _etag = item.key.removeprefix(prefix).rpartition("@")
        if mark and item.modified <= before:
            chosen[name] = item
    if not chosen:
        raise r2.R2Error(f"no copy of {bucket} from before {before.isoformat()}")
    return chosen


def restore(
    locked: r2.Bucket, chosen: Mapping[str, r2.Item], target: r2.Bucket, sse: str | None
) -> None:
    """Write the chosen copies into an empty bucket."""
    if next(iter(target.items()), None) is not None:
        raise r2.R2Error(f"{target.name} is not empty")
    for name, item in chosen.items():
        move(locked, item, target, name, sse)


def fetch(
    locked: r2.Bucket, chosen: Mapping[str, r2.Item], folder: Path, sse: str | None
) -> None:
    """Write the chosen copies into a new folder."""
    if any(PurePosixPath(name).is_absolute() or ".." in name for name in chosen):
        raise r2.R2Error("a copy has a name that leads out of the folder")
    folder.mkdir(mode=0o700)
    for name, item in chosen.items():
        path = folder / name
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        locked.download(item, path, sse)


def refused(action: Callable[[], object]) -> bool:
    """Return True when R2 itself refuses; another error proves nothing."""
    try:
        action()
    except r2.R2Error as error:
        if error.status != FORBIDDEN:
            raise
        print(f"refused, as it must be: {error}")
        return True
    return False


def prove_scope(own: r2.Bucket, other: r2.Bucket, now: datetime.datetime) -> None:
    """Try to write into and delete from a bucket that the key pair must not reach."""
    # A wrong or revoked key is refused everywhere, so it must first work at home.
    print(f"the key pair works: {len(list(own.items()))} objects in {own.name}")
    name = f"scope-test/{now:%Y%m%dT%H%M%SZ}"
    with tempfile.NamedTemporaryFile() as empty:
        write = refused(lambda: other.upload(name, Path(empty.name)))
    read = refused(lambda: next(other.items(), None))
    if not refused(lambda: other.delete(name)) or not write or not read:
        raise r2.R2Error(f"the key pair can read or change {other.name}")


def prove_lock(locked: r2.Bucket, now: datetime.datetime) -> None:
    """Write one empty object; fail unless its delete is refused and it stays."""
    name = f"lock-test/{now:%Y%m%dT%H%M%SZ}"
    with tempfile.NamedTemporaryFile() as empty:
        locked.upload(name, Path(empty.name))
        overwrite = refused(lambda: locked.upload(name, Path(empty.name)))
    if not refused(lambda: locked.delete(name)) or not overwrite:
        raise r2.R2Error(f"{name} was changed or deleted: {locked.name} has no lock")


def moment(text: str) -> datetime.datetime:
    """Read a time with its zone."""
    value = datetime.datetime.fromisoformat(text)
    if value.tzinfo is None:
        raise argparse.ArgumentTypeError("write the time with its zone, as in 10:00Z")
    return value


def parse(argv: Sequence[str] | None) -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("copy", "check", "restore", "fetch", "lock", "scope"):
        command = commands.add_parser(name)
        # `lock` proves the locked bucket that belongs to this backup bucket.
        command.add_argument("--bucket", choices=SOURCES, required=True)
        if name == "copy":
            command.add_argument("--prune", action="store_true")
        if name == "scope":
            command.add_argument("--own", required=True, help="the bucket of the key")
        if name in ("restore", "fetch"):
            command.add_argument("--before", type=moment, default=r2.utc_now())
        if name != "check":
            command.add_argument("--go", action="store_true", help="really do it")
        if name == "restore":
            command.add_argument("--to-bucket", required=True)
        if name == "fetch":
            command.add_argument("--to", type=Path, required=True)
    return parser.parse_args(argv)


def open_bucket(name: str, role: str, environ: Mapping[str, str]) -> r2.Bucket:
    """Open a bucket with the key pair of its role."""
    account = environ.get("R2_ACCOUNT_ID", "")
    names = f"{role}_ACCESS_KEY_ID", f"{role}_SECRET_ACCESS_KEY"
    pair = environ.get(names[0], ""), environ.get(names[1], "")
    token = environ.get("CLOUDFLARE_API_TOKEN")
    if token and not any(pair):
        pair = r2.pair_of_token(account, token)
    if not all(pair):
        raise r2.R2Error(f"the key pair is not set: {names[0]} and {names[1]}")
    return r2.Bucket(account, name, pair)


def run_proof(args: argparse.Namespace, environ: Mapping[str, str]) -> int:
    """Run ``lock`` or ``scope``."""
    scope = args.command == "scope"
    bucket, role = (args.bucket, "SOURCE") if scope else (LOCKED[args.bucket], "COPY")
    opened = open_bucket(bucket, role, environ)
    if args.go and scope:
        prove_scope(open_bucket(args.own, role, environ), opened, r2.utc_now())
    elif args.go:
        prove_lock(opened, r2.utc_now())
    word = "proved" if args.go else "would prove"
    print(f"{word} the {args.command} with {bucket}")
    return 0


def run_copies(
    args: argparse.Namespace, source: r2.Bucket, locked: r2.Bucket, sse: str | None
) -> int:
    """Run ``copy`` or ``check``."""
    if args.command == "check":
        left = late(missing(source, locked), r2.utc_now())
        for item in left:
            print(f"error: no copy after an hour: {item.key}", file=sys.stderr)
        print(f"{len(left)} objects of {source.name} are late")
        return 1 if left else 0
    count, failed = copy(source, locked, sse, args.go)
    print(f"{count} objects of {source.name} without a copy, {failed} failed")
    if args.prune and not failed:
        count, failed = prune(source, locked, sse, args.go)
        print(f"{count} old copies of {source.name}, {failed} not deleted")
    return 1 if failed else 0


def run_restore(
    args: argparse.Namespace, locked: r2.Bucket, environ: Mapping[str, str]
) -> int:
    """Run ``restore`` or ``fetch``."""
    sse = environ.get("BACKUP_SSE_KEY")
    chosen = versions(locked, args.bucket, args.before)
    size = sum(item.size for item in chosen.values())
    print(f"{len(chosen)} objects of {args.bucket}, {size} bytes")
    if not args.go:
        return 0
    if args.command == "fetch":
        fetch(locked, chosen, args.to, sse)
        return 0
    if args.to_bucket in {*SOURCES, *LOCKED.values()}:
        raise r2.R2Error("restore into a scratch bucket, never into a bucket in use")
    restore(locked, chosen, open_bucket(args.to_bucket, "RESTORE", environ), sse)
    return 0


def run(args: argparse.Namespace, environ: Mapping[str, str]) -> int:
    """Open the buckets and run one command."""
    if args.command in ("lock", "scope"):
        return run_proof(args, environ)
    locked = open_bucket(LOCKED[args.bucket], "COPY", environ)
    if args.command in ("restore", "fetch"):
        return run_restore(args, locked, environ)
    source = open_bucket(args.bucket, "SOURCE", environ)
    return run_copies(args, source, locked, environ.get("BACKUP_SSE_KEY"))


def main(argv: Sequence[str] | None = None) -> int:
    """Command line entry point."""
    try:
        args = parse(argv)
    except SystemExit as end:
        if end.code:  # not for --help
            print("error: the command line is not valid", file=sys.stderr)
        raise
    signal.signal(signal.SIGTERM, stop)
    try:
        return run(args, os.environ)
    except r2.R2Error as error:
        print(f"error: {error}", file=sys.stderr)
    except Stopped:
        print("error: the run was stopped before its end", file=sys.stderr)
    except Exception as error:  # noqa: BLE001 - its text may hold a value
        print(f"error: the run broke ({type(error).__name__})", file=sys.stderr)
    return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
