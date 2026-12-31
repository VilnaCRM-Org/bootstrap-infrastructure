"""The safe record of a log line holds nothing of the text of the program.

Runs the pinned Vector with ``files/collect.yaml`` on made-up lines of the services:
one for each way past the masking that a review found, and random lines. No rule can
find every secret, so this does not look for them. It checks that each field of each
record is a number in its range, a word of a list, or a name of ``files/names.csv``.
``platform_lines.py`` holds the lines of the programs of the platform.
Needs Docker, half a minute and only the standard library.
"""

from __future__ import annotations

import contextlib
import csv
import json
import random
import re
import shutil
import subprocess  # nosec B404 - docker with fixed arguments
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from masking_cases import PEM, SHA, TRACE, named
from platform_lines import CLOSED as CLOSED_LINES
from platform_lines import FIRST, LINES, NUMBER, WORD, Line, hostile

ROOT = Path(__file__).resolve().parents[3]
FILES = ROOT / "platform/addons/logs/files"
NAME = "logs-safe-lines-test"
CONSOLE = """sinks:
  console:
    type: console
    inputs: [safe_lines]
    encoding: {codec: json}
  counted:
    type: console
    inputs: [store_records]
    encoding: {codec: json}
"""
# The namespaces whose records become the counter `safe_log_records_total`.
STORES = ("kafka", "kafka-test", "valkey", "valkey-test")
# Where collect() keeps the samples of the counter. No namespace has a space.
COUNTED = "the counter"
CONSOLE_FILE = "console.yaml"
SECONDS = 90
STAMP = "2026-12-28T10:00:00Z"
OPEN = ("api-gateway", "crm", "user-service", "website")
CLOSED = ("core-service", "notification-service", "api-gateway-secrets", "crm-evil")
# WORD and this invented number must not come out in any form.
CODE = "zxq9hidden"
# An invented login. It is put together here, because in one piece the secret scan takes
# it for a real one.
LOGIN = ":".join(("admin", WORD))
# The only service that writes a trace id.
OURS = "user-service"
GATEWAY = "api-gateway"
# The services whose constant texts are on the list.
TEXTS = (OURS, GATEWAY)
EVENT = "a registration could not be stored"
FIXED = {
    "kind": "safe",
    "mask": "6",
    "node": "node-test",
    "container": "app",
    "stream": "stdout",
}
OPERATION = "kafka.metadata"
CAUSE = {
    "operation": OPERATION,
    "dependency": "message_broker",
    "error_kind": "timeout",
}
DEPENDENCIES = {"database", "cache", "message_broker", "log_store", "kubernetes"}
DEPENDENCIES |= {"upstream", "feature_flags", "mail_server", "file_system", "client"}
DEPENDENCIES |= {"process"}
KINDS = {"timeout", "connection_refused", "connection_lost", "unavailable", "tls"}
KINDS |= {"authentication", "permission_denied", "not_found", "conflict", "other"}
KINDS |= {"invalid_data", "rejected", "overloaded", "canceled", "configuration"}
KINDS |= {"panic", "invariant_broken"}
LEVELS = {"trace", "debug", "info", "warn", "error"}
# The answers of an S3 store that a record may name.
S3_CODES = {"AccessDenied", "BadDigest", "EntityTooLarge", "ExpiredToken"}
S3_CODES |= {"InternalError", "InvalidAccessKeyId", "InvalidArgument", "InvalidDigest"}
S3_CODES |= {"InvalidRequest", "MethodNotAllowed", "NoSuchBucket", "NoSuchKey"}
S3_CODES |= {"NotImplemented", "PreconditionFailed", "RequestTimeTooSkewed"}
S3_CODES |= {"RequestTimeout", "ServiceUnavailable", "SignatureDoesNotMatch"}
S3_CODES |= {"SlowDown", "TooManyRequests"}
TRACE_FORM = re.compile(r"[0-9a-f]{32}")
PLACE = "crates/service/src/main.rs"

# Every way past the masking of the stored text that the review found.
WAYS = (
    f"API key: {WORD}",
    f"password is {WORD}",
    f"password {WORD}",
    f"DB_PW={WORD} pin={WORD} verification_code={WORD} x-auth: {WORD}",
    json.dumps({"name": WORD, "display_name": WORD, "username": WORD, "dob": WORD}),
    f"#0 /srv/app/src/User.php(33): App\\User\\Factory->create('{WORD}', '{CODE}')",
    f'parameters: array{{"1":"{WORD}","2":"{CODE}"}}',
    f"DETAIL:  Failing row contains (1, {WORD}, {CODE}).",
    f"$$ {WORD} $$ and $tag${CODE}$tag$",
    "password:",
    f"  {WORD}",
    f"redis-cli -a {WORD} -h x; curl -u {LOGIN} https://x.test",
    f"https://x.test/{WORD}:{CODE}@y and //{WORD}@z and /reset/{WORD}/confirm",
    "UGFzc3dvcmQ9Wm9yYmxhdA== 5a6f72626c6174 [90, 111, 114, 98, 108, 97, 116]",
    "4111 1111 1111 1111 and DE89370400440532013000",
    f'"{WORD} x"@example.test, {WORD}@localhost, 203.0.113.009, 0xCB007109, 3405803785',
    f"\u043f\u0430\u0440\u043e\u043b\u044c: {WORD}, pass\u00adword: {WORD}",
    f"{SHA} -----BEGIN {PEM}-----",
    json.dumps({"level": WORD, "target": f"zorblat_quimby::{CODE}", "message": WORD}),
    json.dumps({"trace_id": WORD, "status": WORD, "duration_ms": CODE}),
    json.dumps({"trace_id": SHA, "status": 4711, "duration_ms": 41111111111}),
    json.dumps({"trace_id": [WORD], "status": {"a": WORD}, "level": {WORD: 1}}),
    json.dumps({"target": f"service::{CODE}", "panic": f"crates/{CODE}/src/a.rs:4711"}),
    json.dumps({"kind": WORD, "namespace": WORD, "pod": WORD, "withheld": WORD}),
    f"{WORD} ERROR {CODE}::x: {WORD}",
    f"2026-12-28T10:00:00Z ERROR {CODE}: {WORD}",
    f"at crates/service/src/{CODE}.rs:12 and crates/service/../{CODE}/main.rs:1",
)
ANSWER = "http.response.status_code"
KIND = "error.kind"
Case = tuple[str, dict[str, Any]]
# What an incident needs, and the whole of what a reader sees of it.
KNOWN: tuple[Case, ...] = (
    (
        json.dumps(
            {
                "timestamp": STAMP,
                "level": "INFO",
                "target": "service::http",
                "message": f"request completed {WORD}",
                ANSWER: 503,
                "duration_ms": 412,
                "trace_id": TRACE,
            }
        ),
        {
            "level": "info",
            "module": "service::http",
            "status": 503,
            "duration_ms": 412,
            "trace_id": TRACE,
        },
    ),
    (
        json.dumps(
            {
                "level": "ERROR",
                "target": "service::telemetry",
                "panic": f"panicked at {PLACE}:42:7:\n{WORD}",
            }
        ),
        {
            "level": "error",
            "module": "service::telemetry",
            "source_file": PLACE,
            "source_line": 42,
        },
    ),
    (
        json.dumps({"level": "WARN", "target": "sqlx::query", "statement": WORD}),
        {"level": "warn", "module": "sqlx"},
    ),
    (
        f"\x1b[2m{STAMP}\x1b[0m \x1b[31mERROR\x1b[0m static_web_server::x: {WORD}",
        {"level": "error", "module": "static_web_server"},
    ),
    (WORD, {}),
    # A constant text comes out, and never the value behind it.
    (
        json.dumps({"level": "WARN", "message": EVENT, "error": WORD, "panic": CODE}),
        {"level": "warn", "event": EVENT},
    ),
    *(
        (json.dumps({"level": "WARN", "message": text}), {"level": "warn"})
        for text in (
            f"{EVENT}.",
            f" {EVENT}",
            EVENT.capitalize(),
            f"{EVENT}: {WORD}",
            EVENT.replace("registration", f"registration {WORD}"),
            [EVENT],
        )
    ),
    (json.dumps({"error": EVENT, "reason": EVENT, "panic": EVENT}), {}),
    # Why a call of the gateway failed, and never the error itself.
    (
        json.dumps(
            {
                "level": "WARN",
                "operation": OPERATION,
                "dependency": "message_broker",
                KIND: "timeout",
                "error.code": CODE,
                "error": WORD,
            }
        ),
        {"level": "warn", **CAUSE},
    ),
    (json.dumps({"operation": WORD, "dependency": WORD, KIND: WORD}), {}),
    (
        json.dumps(
            {
                "operation": f"{OPERATION}.{CODE}",
                "dependency": ["database"],
                KIND: f"timeout {WORD}",
            }
        ),
        {},
    ),
    (json.dumps({"operation": OPERATION.upper(), "error": {"kind": "timeout"}}), {}),
    (EVENT, {}),
    # A ray id is no trace id of this service.
    (json.dumps({"trace_id": f"{TRACE[:16]}-FRA"}), {}),
    (json.dumps({"trace_id": TRACE[:16]}), {}),
)


def listed() -> dict[str, set[str]]:
    """The names of the list, for each kind."""
    found: dict[str, set[str]] = {}
    with (FILES / "names.csv").open(encoding="utf-8") as file:
        for row in csv.DictReader(file):
            found.setdefault(row["kind"], set()).add(row["name"])
    return found


def counter_problems(
    samples: list[dict[str, str]], lines: list[Line], records: list[dict[str, Any]]
) -> list[str]:
    """Every label of the counter is a word of a closed list or a name of Kubernetes."""
    names = listed()
    empty = {"none"}
    allowed = {
        "namespace": set(STORES),
        "container": {line.container for line in lines if line.namespace in STORES},
        "level": {"warn", "error"},
        "event": empty.union(names["sentence"], names["sentinel"], names["server"]),
        "reason": empty | names["reason"],
        "component": empty | names["component"],
        "node": {FIXED["node"]},
    }
    result = [
        f"counter: a label out of its list in {tags}"
        for tags in samples
        if set(tags) != set(allowed)
        or any(tags[key] not in allowed[key] for key in allowed)
    ]
    # Each record of a store is counted once, and nothing else.
    want = sum(record["namespace"] in STORES for record in records)
    if not samples or len(samples) != want:
        result.append(f"counter: {len(samples)} samples for {want} records of a store")
    return result


def random_records(count: int = 3000) -> list[str]:
    """Documents with the fields of a safe record and any value in them."""
    rng = random.Random(1007)  # nosec B311 - made-up lines
    fields = ["level", "target", "trace_id", "status", ANSWER, "duration_ms", "panic"]
    fields += ["message", "source_file", "module", "span", "kind"]
    fields += ["operation", "dependency", KIND]
    pieces = ["", WORD, CODE, "service", "::", "ERROR", "crates/", PLACE, ":12", " "]
    pieces += [
        EVENT,
        EVENT,
        TRACE,
        TRACE[:16],
        "-FRA",
        "503",
        "\n",
        "sqlx",
        OPERATION,
        "database",
        "timeout",
        "-1",
        "\\",
        '"',
    ]
    found = []
    for number in range(count):
        entry = {}
        for name in rng.sample(fields, 5):
            text = "".join(rng.choice(pieces) for _ in range(rng.randrange(1, 5)))
            entry[name] = rng.choice(
                [text, text, rng.randrange(-9, 9999), None, [text]]
            )
        line = json.dumps(entry)
        found.append(line if number % 3 else " ".join(map(str, entry.values())))
    return [line.replace("\n", " ") for line in found]


def stamped(number: int) -> str:
    """A time of its own for each line of the platform, to find its record again."""
    return (
        f"2026-12-28T{10 + number // 3600:02}:{number // 60 % 60:02}:{number % 60:02}Z"
    )


def platform_lines() -> list[Line]:
    """The known lines, then every way past the masking in each kind of program."""
    places = sorted({(line.namespace, line.container, line.stream) for line in LINES})
    ways = [*WAYS, *random_records(60)]
    more = [Line(a, b, text, None, c) for a, b, c in places for text in ways]
    return [*LINES, *CLOSED_LINES, *hostile(), *more]


def wrong_platform(record: dict[str, Any], names: dict[str, set[str]]) -> list[str]:
    """The fields of a record of the platform that are not made of known parts."""
    checks = {
        "kind": record.get("kind") == "safe",
        "mask": record.get("mask") == FIXED["mask"],
        "node": record.get("node") == FIXED["node"],
        "namespace": record.get("namespace") in {line.namespace for line in LINES},
        "pod": record.get("pod") == "case-1",
        "container": record.get("container") in {line.container for line in LINES}
        or record.get("container", "").startswith(FIRST),
        "stream": record.get("stream") in {"stdout", "stderr"},
        "timestamp": bool(re.fullmatch(r"[0-9TZ:-]{20}", record.get("timestamp", ""))),
        "message": record.get("message") == message_of(record),
        "level": record.get("level") in {"warn", "error"},
        "withheld": record.get("withheld", "no start") == "no start",
        "status": record.get("status", 200) in range(100, 600),
        "module": record.get("module", "sqlx") in names["module"] | names["crate"],
        "component": record.get("component", "postgres") in names["component"],
        "source_file": record.get("source_file", PLACE)
        in names["file"] | names["gofile"] | names["script"],
        "source_line": record.get("source_line", 1) in range(1, 100_000),
        "event": record.get("event", "error: *")
        in names["sentence"] | names["sentinel"] | names["server"],
        "reason": record.get("reason", "* failed: *") in names["reason"],
        "exception": record.get("exception", "OSError") in names["exception"],
        "error_code": record.get("error_code", "SlowDown") in S3_CODES,
        "sql_state": record.get("sql_state", "23505") in names["sqlstate"],
        "unlisted": record.get("unlisted", True) is True,
    }
    return [name for name, right in checks.items() if not right] + [
        name for name in record if name not in checks
    ]


def platform_problems(lines: list[Line], found: list[dict[str, Any]]) -> list[str]:
    """Everything that is wrong with the records of the platform."""
    names = listed()
    result = []
    records = {(item["namespace"], item["timestamp"]): item for item in found}
    if len(records) != len(found):
        result.append("a line of the platform has two records")
    for record in found:
        text = json.dumps(record)
        if bad := wrong_platform(record, names):
            result.append(f"{bad} in {text}")
        if any(secret in text for secret in (WORD, NUMBER, CODE)):
            result.append(f"a value came out: {text}")
    fixed = {*FIXED, "timestamp", "namespace", "pod", "message", "withheld"}
    for number, line in enumerate([*lines[: len(LINES)], *CLOSED_LINES]):
        record = records.get((line.namespace, stamped(number)))
        kept = record and {k: v for k, v in record.items() if k not in fixed}
        if kept != line.record:
            result.append(
                f"{line.namespace}: not {line.record} but {kept} of {line.text}"
            )
        if record:
            result += wrong_origin(record, line, first(lines, number))
    if not {"no start"} & {record.get("withheld") for record in found}:
        result.append("no first line of a file has a record")
    starts = [item for item in found if item["container"].startswith(FIRST)]
    if not starts or any(item.get("withheld") != "no start" for item in starts):
        result.append("a hostile first line did not go the way of a first line")
    return result


def wrong_origin(record: dict[str, Any], line: Line, start: bool) -> list[str]:
    """What a record says wrongly about the file of its line and its place in it."""
    checks = {
        "container": record.get("container") == line.container,
        "stream": record.get("stream") == line.stream,
        "withheld": (record.get("withheld") == "no start") == start,
    }
    return [
        f"{line.namespace}: a wrong {name} of {line.text}"
        for name, right in checks.items()
        if not right
    ]


def first(lines: list[Line], number: int) -> bool:
    """Whether a line is the first of its stream in the file of its container."""
    before = {(a.namespace, a.container, a.stream) for a in lines[:number]}
    line = lines[number]
    return (line.namespace, line.container, line.stream) not in before


def message_of(record: dict[str, Any]) -> str:
    """The message that the collector puts together from the other fields."""
    names = ("level", "withheld", "status", "module", "source_file", "event")
    names = (*names[:4], "component", *names[4:], "reason", "operation", "dependency")
    names += ("error_kind", "sql_state", "exception", "error_code")
    return " ".join(str(record[name]) for name in names if name in record) or "line"


def wrong(record: dict[str, Any], names: dict[str, set[str]]) -> list[str]:
    """The fields that are not made of known parts."""
    lines = range(1, 100_000)
    checks = {
        **{name: record.get(name) == value for name, value in FIXED.items()},
        "timestamp": record.get("timestamp") == STAMP,
        "namespace": record.get("namespace") in OPEN,
        "pod": record.get("pod") == "web-1",
        "message": record.get("message") == message_of(record),
        "level": record.get("level", "info") in LEVELS,
        "withheld": record.get("withheld", "no start") == "no start",
        "status": record.get("status", 200) in range(100, 600),
        "duration_ms": record.get("duration_ms", 0) in range(3_600_001),
        "trace_id": bool(TRACE_FORM.fullmatch(record.get("trace_id", TRACE))),
        "event": record.get("event", EVENT) in names["message"],
        "trace id of one service": record.get("namespace") == OURS
        or "trace_id" not in record,
        "text of two services": record.get("namespace") in TEXTS
        or "event" not in record,
        "operation": record.get("operation", OPERATION) in names["operation"],
        "dependency": record.get("dependency", "database") in DEPENDENCIES,
        "error_kind": record.get("error_kind", "timeout") in KINDS,
        "cause of one service": record.get("namespace") == GATEWAY
        or not set(CAUSE) & set(record),
        "module": record.get("module", "sqlx") in names["module"] | names["crate"],
        "source_file": record.get("source_file", PLACE) in names["file"],
        "source_line": record.get("source_line", 1) in lines,
        "unlisted": record.get("unlisted", True) is True,
    }
    return [name for name, right in checks.items() if not right] + [
        name for name in record if name not in checks
    ]


def docker(*argv: str) -> str:
    """Run docker and return what it prints."""
    return subprocess.run(  # nosec B603 B607
        ["docker", *argv], check=True, capture_output=True, text=True
    ).stdout


def write(pods: Path, namespace: str, lines: list[str]) -> None:
    """One file of one pod. Its first line is withheld, so that one is a start."""
    folder = pods / f"{namespace}_web-1_0a1b/app"
    folder.mkdir(parents=True)
    text = [f"start {namespace}", *lines]
    body = "".join(f"{STAMP} stdout F {line}\n" for line in text)
    (folder / "0.log").write_text(body, encoding="utf-8")


def write_platform(pods: Path, lines: list[Line]) -> None:
    """One file for each container, and no line in front: a Job writes none either."""
    for number, line in enumerate(lines):
        # The collector knows its own log by the name of the pod.
        pod = "vector-1" if line.container == "vector" else "case-1"
        folder = pods / f"{line.namespace}_{pod}_0a1b" / line.container
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "0.log").open("a", encoding="utf-8") as file:
            file.write(f"{stamped(number)} {line.stream} F {line.text}\n")


def collect(
    image: str, sent: dict[str, list[str]], platform: list[Line]
) -> dict[str, list[dict[str, Any]]]:
    """The safe records of each namespace, in the order of the lines."""
    folder = Path(tempfile.mkdtemp(prefix=NAME))
    want = sum(len(sent[name]) + 1 for name in OPEN)
    want += sum(line.record is not None for line in platform)
    try:
        folder.chmod(0o755)
        for namespace, lines in sent.items():
            write(folder / "pods", namespace, lines)
        write_platform(folder / "pods", platform)
        (folder / CONSOLE_FILE).write_text(CONSOLE, encoding="utf-8")
        argv = ["run", "--detach", "--name", NAME, "--network", "none"]
        argv += ["--env", f"VECTOR_NODE_NAME={FIXED['node']}"]
        argv += ["--volume", f"{folder}/pods:/var/log/pods:ro"]
        for path in (
            FILES / "collect.yaml",
            FILES / "names.csv",
            folder / CONSOLE_FILE,
        ):
            argv += ["--volume", f"{path}:/etc/vector/{path.name}:ro"]
        docker(
            *argv, "--volume", "/vector-data-dir", image, "--config-dir", "/etc/vector"
        )
        deadline = time.monotonic() + SECONDS
        text = ""
        while time.monotonic() < deadline and text.count("\n") < want:
            time.sleep(1)
            text = docker("logs", NAME)
        # A line of a closed namespace would come now, and the hostile ones too.
        before = ""
        while time.monotonic() < deadline and text != before:
            time.sleep(3)
            before, text = text, docker("logs", NAME)
    finally:
        with contextlib.suppress(subprocess.CalledProcessError):
            docker("rm", "--force", "--volumes", NAME)
        shutil.rmtree(folder, ignore_errors=True)
    found: dict[str, list[dict[str, Any]]] = {}
    for line in text.splitlines():
        record = json.loads(line)
        # A sample of the counter has a name and tags, a record of a line has neither.
        if "tags" in record:
            found.setdefault(COUNTED, []).append(record["tags"])
            continue
        found.setdefault(record["namespace"], []).append(record)
    return found


def problems(
    sent: dict[str, list[str]], found: dict[str, list[dict[str, Any]]]
) -> list[str]:
    """Everything that is wrong with the records."""
    names = listed()
    closed = sorted(set(found) - set(OPEN))
    result = [f"{name}: a safe record of a closed namespace" for name in closed]
    for name in OPEN:
        records = found.get(name, [])
        if len(records) != len(sent[name]) + 1:
            result.append(f"{name}: {len(records)} records for {len(sent[name])} lines")
        for line, record in zip(["start", *sent[name]], records, strict=False):
            bad = wrong(record, names)
            text = json.dumps(record)
            if bad or WORD in text or CODE in text:
                result.append(f"{name}: {bad} of {line} in {text}")
    fixed = {*FIXED, "timestamp", "namespace", "pod", "message"}
    for name in TEXTS:
        # Only one gives a trace id, only the other one the cause of a failure.
        hidden = set(CAUSE) if name == OURS else {"trace_id"}
        for (line, full), record in zip(KNOWN, found.get(name, [])[1:], strict=False):
            wanted = {key: full[key] for key in full if key not in hidden}
            kept = {key: value for key, value in record.items() if key not in fixed}
            if kept != wanted:
                result.append(f"{name}: not {wanted} but {kept} of {line}")
    return result


def main() -> int:
    """Send the lines, and print what must not be there."""
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    ((image),) = re.findall(r"^VECTOR_IMAGE = (\S+)$", makefile, re.MULTILINE)
    known = [line for line, _ in KNOWN]
    sent = {
        OURS: [*known, *WAYS, *random_records()],
        # The same lines, without a trace id and without a text.
        "crm": [*known, *WAYS],
        "website": random_records(300),
        GATEWAY: [*known, *WAYS, *random_records(1000), *named()],
        **dict.fromkeys(CLOSED, known),
    }
    platform = platform_lines()
    records = collect(image, sent, platform)
    samples = records.pop(COUNTED, [])
    ours = {line.namespace for line in LINES}
    shown = [item for name in ours for item in records.pop(name, [])]
    found = [*problems(sent, records), *platform_problems(platform, shown)]
    found += counter_problems(samples, platform, shown)
    print(
        "\n".join(["FAIL", *(line[:500] for line in found[:40])]) if found else "PASS"
    )
    return int(bool(found))


if __name__ == "__main__":
    sys.exit(main())
