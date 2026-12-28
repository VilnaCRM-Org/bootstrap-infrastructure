"""Masking stays on, and nobody reads a log that it has not passed.

``make test-platform-logs`` feeds one made-up record of each kind below through the real
configuration of the collector. This file makes sure that no kind loses its record, that
nothing goes around the rules, and that no way to read logs opens without them
(docs/kube-access.md, "Logs"). Owner decision of 2026-12-28.
"""

from __future__ import annotations

import json
import re
import subprocess  # nosec B404 - this Python with a fixed argument
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml
from test_platform_tree_support import ROOT, pt

# isort: split
# The import above puts `scripts` on the path.
import contabo_preapply_guard as guard

LOGS = ROOT / "platform/addons/logs"
RECORDS = ROOT / "tests/docker/logs/masking_cases.py"
# What may never be in a line of a program, each as JSON and as plain text.
KINDS = (
    "authorization header",
    "client address",
    "cookie header",
    "credential digest",
    "credentials in a url",
    "jwt",
    "mail address",
    "name of a person",
    "passport or bank card",
    "password",
    "phone number",
    "private key",
    "secret in a query",
    "session id",
    "sha-256 of a mail address",
    "token",
)
# What an incident needs, so the rules must leave it alone.
KEPT = (
    "keep the text of an error",
    "keep addresses of pods, nodes and the program",
    "keep ids and times",
    "keep a decision of the gateway, which iam-control reads back",
)
FORMS = (
    "mask header list: names and values",
    "mask header list: flat",
    "mask header list: tuples",
    "mask key over several lines: the last line",
    "mask spaces: a name at the end",
    "mask spaces: a national phone number",
    "mask spaces: a card number",
    "mask word: a password with a sign that ends other values",
    "mask word: a password with a backslash",
    "mask a key that comes twice",
    "mask the message of an exception about a token, and keep its class",
    "mask the result of a call, also when its name is kept elsewhere",
    "keep the stack trace of a PHP error about a token",
    "keep the name of a Secret that Kubernetes does not find",
    "keep the place in the source and hide the value behind it",
)
# Namespaces whose raw pod logs the cluster view may read, and the proof for each: the
# release whose output was reviewed, and that every older pod is gone, because its lines
# stay. Raw logs pass no masking. Empty: nothing is open.
CLEAN_LOGS: dict[str, str] = {}


def load(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def merged(addon: str, env: str) -> Any:
    folder = ROOT / "platform/addons" / addon
    return pt._merge(load(folder / "values.yaml"), load(folder / f"values-{env}.yaml"))


def reader_filter() -> dict[str, str]:
    """The labels that a line must have before a reader gets it."""
    ((user),) = load(LOGS / "files/reader.yaml")["users"]
    ((route),) = user["url_map"]
    ((text),) = parse_qs(urlsplit(route["url_prefix"]).query)["extra_stream_filters"]
    assert re.fullmatch(r'\{\w+="\w+"(?:,\w+="\w+")*\}', text)
    return dict(re.findall(r'(\w+)="(\w+)"', text))


def test_every_kind_of_sensitive_data_has_its_records() -> None:
    printed = subprocess.run(  # nosec B603
        [sys.executable, str(RECORDS)], check=True, capture_output=True, text=True
    )
    cases = json.loads(printed.stdout)["tests"]
    names = [case["name"] for case in cases]
    assert len(names) == len(set(names))
    wanted = {f"mask {kind}: {form}" for kind in KINDS for form in ("json", "text")}
    assert wanted | set(KEPT) | set(FORMS) <= set(names)
    for case in cases:
        # A condition holds when one record passes, so there must be only one.
        ((record),) = case["inputs"]
        assert record["insert_at"] == "container_lines"
        ((output),) = case["outputs"]
        assert output["extract_from"] == "container_lines"
        ((condition),) = output["conditions"]
        assert "assert!(" in condition["source"]
        assert condition["source"].endswith("\ntrue")
        if case["name"].startswith("mask "):
            assert "assert!(!contains(text, " in condition["source"]


def test_the_records_run_in_ci_with_the_configuration_that_is_deployed() -> None:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    target = makefile.split("\ntest-platform-logs:")[1].split("\n\n")[0]
    files = "/logs/files/collect.yaml /logs/files/archive.yaml"
    assert f"test {files} /logs/tests/vector.yaml /masking.json" in target
    assert f"python3 ./{RECORDS.relative_to(ROOT)} > " in target
    # The rules before these, on the same lines: nothing that they hid may come out.
    assert "\tpython3 ./tests/docker/logs/masking_compare.py\n" in target + "\n"
    tenancy = makefile.split("\ntest-platform-tenancy:")[1].split("\n\n")[0]
    for name in ("logs", "logs-split", "logs-reader"):
        assert f"$(MAKE) test-platform-{name}\n" in tenancy
    chart = (LOGS / "templates/collector.yaml").read_text(encoding="utf-8")
    assert "files/collect.yaml" in chart


def test_nothing_goes_around_the_rules() -> None:
    """One chain from the files of the containers to the sinks."""
    config = load(LOGS / "files/collect.yaml")
    archive = load(LOGS / "files/archive.yaml")
    steps = {**config["transforms"], **archive.get("transforms", {})}
    sinks = {**config["sinks"], **archive["sinks"]}
    readers: dict[str, set[str]] = {}
    for name, part in {**steps, **sinks}.items():
        for source in part["inputs"]:
            readers.setdefault(source, set()).add(name)
    assert readers["containers"] == {"container_whole"}
    assert readers["container_whole"] == {"container_lines"}
    # container_whole needs the place of a line (tests/docker/logs/split_lines.py).
    assert config["sources"]["containers"]["offset_key"] == "offset"
    # A line that a rule cannot judge is dropped, not passed on.
    judge = steps["container_lines"]
    assert judge["drop_on_error"] is judge["drop_on_abort"] is True
    assert "reroute_dropped" not in judge


def test_every_rule_for_names_knows_the_same_names() -> None:
    """The check in front, a flag, and a name before a value."""
    config = load(LOGS / "files/collect.yaml")
    program = config["transforms"]["container_lines"]["source"]
    lists = re.findall(r"\(\?:(passw[^\n]*?card_\?\(\?:number\|no\))\)", program)
    assert len(lists) == 3 and len(set(lists)) == 1


def test_only_a_line_without_names_and_escapes_skips_the_slow_part() -> None:
    config = load(LOGS / "files/collect.yaml")
    program = config["transforms"]["container_lines"]["source"]
    start = program.index("names = r")
    first = re.findall(r"^if .*\{$", program[start:].replace("  ", ""), re.M)[0]
    ways = ['contains(text, "\\\\")', "match(text, names)"]
    ways.append('contains(text, "-----BEGIN")')
    assert first == f"if {' || '.join(ways)} {{"


def test_readers_get_only_lines_of_the_current_rules() -> None:
    """So lines from before a new rule stay closed, whatever the order of the merges."""
    config = load(LOGS / "files/collect.yaml")
    program = config["transforms"]["container_lines"]["source"]
    version = re.findall(r'record\.mask = "(\d+)"', program)
    assert reader_filter() == {"kind": "app", "mask": version[0]} and len(version) == 1
    # The label is set after the last rule.
    assert program.index("record.mask") > program.rindex("replace(")
    assert ".mask" not in config["transforms"]["audit_lines"]["source"]
    ((labels),) = parse_qs(urlsplit(config["sinks"]["store"]["uri"]).query)[
        "_stream_fields"
    ]
    assert {"kind", "mask"} <= set(labels.split(","))


def test_a_reader_needs_a_login_and_can_only_ask() -> None:
    config = load(LOGS / "files/reader.yaml")
    assert set(config) == {"users"}
    ((user),) = config["users"]
    assert user["username"] == "log-reader"
    assert user["password"] == "%{READER_PASSWORD}"  # nosec B105 - a variable
    ((route),) = user["url_map"]
    assert route["src_paths"] == ["/logs/select/logsql/(query|hits|stats_query)"]


@pytest.mark.parametrize(("env", "stack"), [("test", "rehearsal"), ("prod", "main")])
def test_the_way_to_the_log_lines_opens_as_a_whole(env: str, stack: str) -> None:
    """The route waits for the proxy; the proxy waits for a password of the owner."""
    logs = merged("logs", env)
    reader = logs["enabled"] and logs["reader"]["enabled"]
    way = merged("cloudflared", env)["clusterView"]["logs"]
    route = guard.load_stack_config(ROOT / f"pulumi/clusters/Pulumi.{stack}.yaml")
    assert way is reader
    assert reader or not route.view_logs


def _log_rights(document: Any) -> list[Any]:
    """The rules of a role that show pod logs, a wildcard included."""
    return [
        rule
        for rule in document.get("rules") or []
        if {"pods/log", "pods/*", "*/log", "*"} & set(rule.get("resources", []))
        and {"", "*"} & set(rule.get("apiGroups", []))
    ]


def _place(kind: str, name: str, namespace: str | None) -> tuple[str, str, str | None]:
    return kind, name, namespace if kind == "Role" else None


def _opened(documents: list[Any]) -> set[str]:
    """The namespaces, or `*`, whose raw logs one file opens to the view."""
    roles = {
        _place(doc["kind"], doc["metadata"]["name"], doc["metadata"].get("namespace"))
        for doc in documents
        if _log_rights(doc)
    }
    bindings = [
        (doc["metadata"].get("namespace"), doc["roleRef"])
        for doc in documents
        if "cluster-view" in {item["name"] for item in doc.get("subjects") or []}
    ]
    return {
        home or "*"
        for home, ref in bindings
        if _place(ref["kind"], ref["name"], home) in roles
    }


def _open_logs() -> set[str]:
    """The namespaces, or `*`, whose raw logs the account of the view may read."""
    files = sorted((ROOT / "platform/rbac").glob("*.yaml"))
    found = [_opened(docs) for path in files for docs in load(path).values()]
    return set().union(*found)


def test_raw_pod_logs_are_open_only_where_the_output_is_proven_clean() -> None:
    """Radar reads them from Kubernetes, past the collector and its rules."""
    assert _open_logs() == set(CLEAN_LOGS)
    assert "*" not in CLEAN_LOGS
    assert all(CLEAN_LOGS.values())


def test_the_search_for_log_rights_finds_them() -> None:
    rule = {"apiGroups": [""], "resources": ["pods/log"], "verbs": ["get"]}
    assert _log_rights({"rules": [rule]}) == [rule]
    assert _log_rights({"rules": [{**rule, "resources": ["*"]}]})
    assert not _log_rights({"rules": [{**rule, "resources": ["pods"]}]})
    assert not _log_rights({})
