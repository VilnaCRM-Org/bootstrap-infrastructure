"""Compare what a service declares for Kafka with the rights file (S7.6, issue 449).

``service-ci.yml`` runs this for every pull request to ``main`` of a service. It reads
the values files of ``deploy/chart`` at the commit of the run, as data: nothing of the
pull request is checked out or run. The declaration in them then goes through
``provision.sh``, the script of the Job in the cluster, with the rights file of
``main``. So the check and the Job can never judge a line differently.

The script gets stand-ins for the tools of Kafka, which know no topic and accept every
change. What depends on the live cluster, such as a topic that would be lost, only the
Job can refuse.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess  # nosec B404
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml
from _release_http import GitHub, HttpError, default_opener
from release_record import ORG, SHA_RE

ADDON = "platform/addons/kafka/files"
CHART = "deploy/chart"
LIBRARY = "vilna-service"
ENVIRONMENTS = ("test", "prod")
REPO_RE = re.compile(rf"{ORG}/([a-z0-9][a-z0-9-]*)")
# A field of a line. A blank or a new line in it would add a line that nobody declared.
FIELD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._=-]{0,199}")
# The name of a user is also the name of a file here.
USER_RE = re.compile(r"[a-z][a-z0-9.-]{2,99}")
LISTS = ("topics", "users", "acls")
KINDS = {
    "topicPrefixes": "topic-prefix",
    "topics": "topic",
    "users": "user",
    "groupPrefixes": "group-prefix",
    "transactionalPrefixes": "transactional-prefix",
}
TOOLS = ("kafka-topics.sh", "kafka-configs.sh", "kafka-acls.sh")
TIMEOUT = 60

Runner = Callable[..., Any]
Lines = Sequence[str]


class DeclarationError(Exception):
    """The declaration is refused or cannot be read."""


def merged(old: Any, new: Any) -> Any:
    """Return the values as Helm merges them: maps by key, and null removes a key."""
    if not isinstance(old, Mapping) or not isinstance(new, Mapping):
        return new
    result = {**old}
    for key, value in new.items():
        if value is None:
            result.pop(key, None)
        else:
            result[key] = merged(old.get(key), value)
    return result


def _library(text: str, path: str) -> Mapping[str, Any]:
    """Return the values of the library chart in one values file."""
    try:
        document = yaml.safe_load(text)
    except (yaml.YAMLError, RecursionError, ValueError):
        raise DeclarationError(f"{path} is no valid YAML") from None
    values = {} if document is None else document
    found = values.get(LIBRARY) if isinstance(values, dict) else values
    if found is None:
        return {}
    if not isinstance(found, dict):
        raise DeclarationError(f"{path}: {LIBRARY} must be a map")
    return found


def _field(value: Any, what: str) -> str:
    # To the schema of the chart ``3.0`` is an integer too.
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value) if type(value) in (str, int) else ""
    if not FIELD_RE.fullmatch(text):
        raise DeclarationError(f"{what}: {str(value)[:80]!r} is not allowed")
    return text


def _items(kafka: Mapping[str, Any], name: str) -> Iterator[tuple[str, dict[str, Any]]]:
    items = kafka.get(name) or []
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        raise DeclarationError(f"kafka.{name} must be a list of maps")
    for number, item in enumerate(items):
        yield f"kafka.{name}[{number}]", item


def _settings(item: Mapping[str, Any], what: str) -> str:
    config = item.get("config") or {}
    if not isinstance(config, dict):
        raise DeclarationError(f"{what}.config must be a map")
    pairs = (f"{key}={value}" for key, value in config.items())
    # Helm writes the keys of a map in this order too.
    return ",".join(_field(pair, f"{what}.config") for pair in sorted(pairs)) or "-"


def _operations(item: Mapping[str, Any], what: str) -> str:
    found = item.get("operations") or []
    if not isinstance(found, list):
        raise DeclarationError(f"{what}.operations must be a list")
    return ",".join(_field(entry, f"{what}.operations") for entry in found) or "-"


def declaration(kafka: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """Return the lines that ``_kafka.tpl`` writes, and the names of the users."""
    lines, users = [], []

    def fields(what: str, item: Mapping[str, Any], *keys: str) -> str:
        return " ".join(_field(item.get(key), f"{what}.{key}") for key in keys)

    for what, item in _items(kafka, "topics"):
        size = fields(what, item, "name", "partitions")
        lines.append(f"topic {size} {_settings(item, what)}")
    for what, item in _items(kafka, "users"):
        rates = fields(what, item, "name", "producerByteRate", "consumerByteRate")
        lines.append(f"user {rates}")
        users.append(str(item["name"]))
    for what, item in _items(kafka, "acls"):
        right = fields(what, item, "user", "type", "pattern", "name")
        lines.append(f"acl {right} {_operations(item, what)}")
    return lines, users


def grant_lines(rights: Mapping[str, Any]) -> list[str]:
    """Return the lines of the ConfigMap ``kafka-grants``."""
    lines = [
        f"{KINDS[key]} {service} {name}"
        for service, owned in rights["owners"].items()
        for key, names in owned.items()
        for name in names
    ]
    return lines + [
        f"grant {item['consumer']} {item['topic']} {','.join(item['operations'])} "
        f"{item['group']}"
        for item in rights["grants"]
    ]


def _write(work: Path, rights: Mapping[str, Any], lines: Lines, users: Lines) -> None:
    """Lay out what the Job mounts, with tools that do nothing."""
    files = {
        "grants/grants": "\n".join(grant_lines(rights)),
        "declaration/declaration": "\n".join(lines),
        "admin/password": "unused",
        **{f"bin/{tool}": "#!/bin/bash\nexit 0" for tool in TOOLS},
        # The Secret is sealed, so nobody here can read the real password.
        **{f"users/{name}": "x" * 24 for name in users},
    }
    for name, text in files.items():
        path = work / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"{text}\n", encoding="utf-8")
        path.chmod(0o700)


def judge(
    root: Path, service: str, kafka: Mapping[str, Any], runner: Runner
) -> list[str]:
    """Return why ``provision.sh`` refuses the declaration, or nothing."""
    lines, users = declaration(kafka)
    if bad := [name for name in users if not USER_RE.fullmatch(name)]:
        raise DeclarationError(f"kafka.users: {bad[0]} is no name of a user")
    rights = yaml.safe_load((root / ADDON / "grants.yaml").read_text("utf-8"))
    with tempfile.TemporaryDirectory(prefix="service-kafka-") as folder:
        work = Path(folder)
        _write(work, rights, lines, users)
        done = runner(
            ["bash", str(root / ADDON / "provision.sh")],
            # Not the environment of the job, which has a token.
            env={
                "PATH": os.defpath,
                "SERVICE": service,
                "PROVISION_ROOT": folder,
                "KAFKA_BIN": str(work / "bin"),
                "BOOTSTRAP": "none",
                "WORK_DIR": folder,
            },
            capture_output=True,
            text=True,
            check=False,
            timeout=TIMEOUT,
        )
    if done.returncode == 0:
        return []
    refused = [
        line for line in done.stderr.splitlines() if line.startswith("refused: ")
    ]
    return refused or [f"provision.sh failed: {done.stderr.strip()[-300:]}"]


def _declared(
    values: Mapping[str, Any], env: str, service: str
) -> Mapping[str, Any] | None:
    """Return the declaration of one environment, if Kafka is on there."""
    kafka = values.get("kafka") or {}
    if not isinstance(kafka, dict):
        raise DeclarationError(f"{env}: {LIBRARY}.kafka must be a map")
    if not kafka.get("enabled"):
        return None
    if values.get("name") != service:
        raise DeclarationError(f"{env}: {LIBRARY}.name must be {service}")
    return kafka


def check(github: GitHub, root: Path, repo: str, head: str, runner: Runner) -> str:
    """Return what was checked; raise ``DeclarationError`` for a refused one."""
    match = REPO_RE.fullmatch(repo)
    if match is None or not github.token or not SHA_RE.fullmatch(head):
        raise DeclarationError(f"needs a repository of {ORG}, a commit and GH_TOKEN")
    service = match.group(1)

    def read(name: str) -> Mapping[str, Any]:
        path = f"{CHART}/{name}"
        found = github.file(repo, path, head)
        return _library(found[0], path) if found else {}

    # Below, 404 means that a file is absent, so the commit itself must be there.
    github.call("GET", f"repos/{repo}/git/commits/{head}")
    base = read("values.yaml")
    checked, problems = [], []
    for env in ENVIRONMENTS:
        values = merged(base, read(f"values-{env}.yaml"))
        kafka = _declared(values, env, service)
        if kafka is None:
            continue
        problems += [f"{env}: {line}" for line in judge(root, service, kafka, runner)]
        checked.append(env)
    if problems:
        raise DeclarationError("\n".join(problems))
    return ", ".join(checked)


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] = os.environ,
    opener: Any = None,
    runner: Runner = subprocess.run,
) -> int:
    """Exit 0 when the rights file allows the declaration or there is none."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).parents[1])
    parser.add_argument("--repo", required=True)
    parser.add_argument("--head", required=True)
    args = parser.parse_args(argv)
    github = GitHub(env.get("GH_TOKEN", ""), opener or default_opener())
    try:
        checked = check(github, args.root, args.repo, args.head, runner)
    except (DeclarationError, HttpError, subprocess.TimeoutExpired) as error:
        for line in str(error).splitlines():
            print(f"::error::{line}", file=sys.stderr)
        return 1
    print(f"allowed: {checked}" if checked else "nothing is declared for Kafka")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
