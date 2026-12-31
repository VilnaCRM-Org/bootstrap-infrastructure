"""Masking stays on, and nobody reads the text of a log, only its safe record.

``make test-platform-logs`` feeds one made-up record of each kind below through the real
configuration of the collector. This file makes sure that no kind loses its record, that
nothing goes around the rules, and that no way to read logs opens without them
(docs/kube-access.md, "Logs"). Owner decision of 2026-12-28.
"""

from __future__ import annotations

import csv
import hashlib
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
import platform_log_own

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
    "mask limits: a long list behind a name",
    "mask limits: an object with many keys and one name",
    "mask limits: an object with many names",
    "mask limits: too many values",
    "drop a trace id or level that is a word",
    "drop a trace id or level that is a UUID",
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
# The digest of the rules for each version of `mask`. A changed rule needs a new one, or
# a reader would also get the lines from before the change. So add a row, never change
# one that is live. The list of names is not in it: it only grows and shrinks with the
# services. When a name goes because nobody may see it, raise the version by hand.
RULES = {
    "1": "4bf3a2a3f0c9bd79886c42925c1739e218d9da687e7c31a0d4f0eec5e48a925a",
    "2": "17a2eb404daba13f3b980db29b01d7fffbe1cb6b5d7d5169ccaee26c19ddd8ae",
    "3": "d5e285854821a99a356cbb7180d86c217c0fe042043d4852d19bb436b54b96c7",
    "4": "607db384ce954d4e641fcdb79b7d0b19395d60f93d556465d182127eaf00e607",
    "5": "447e91de97f43129717b13455b86d3d360b06f7e74434f3eba814a42745d80ec",
    "6": "27ed6db1851401986f57110dd2c5d8fb750a680dcc5b39571677db44d4d66d5c",
}
STEPS = ("container_whole", "container_lines", "safe_lines")


def load(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def merged(addon: str, env: str) -> Any:
    folder = ROOT / "platform/addons" / addon
    return pt._merge(load(folder / "values.yaml"), load(folder / f"values-{env}.yaml"))


def reader_filter() -> tuple[dict[str, str], list[str]]:
    """The labels and the namespaces that a line must have before a reader gets it."""
    ((user),) = load(LOGS / "files/reader.yaml")["users"]
    ((route),) = user["url_map"]
    ((text),) = parse_qs(urlsplit(route["url_prefix"]).query)["extra_stream_filters"]
    whole = r'\{((?:\w+="\w+",)+)namespace in \(("[a-z-]+"(?:,"[a-z-]+")*)\)\}'
    ((labels, namespaces),) = re.findall(rf"^{whole}$", text)
    found = dict(re.findall(r'(\w+)="(\w+)"', labels))
    return found, re.findall(r'"([a-z-]+)"', namespaces)


def program(step: str) -> str:
    return load(LOGS / "files/collect.yaml")["transforms"][step]["source"]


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
    # And no line may hold the collector.
    for name in ("masking_compare", "worst_lines"):
        assert f"\tpython3 ./tests/docker/logs/{name}.py\n" in target + "\n"
    tenancy = makefile.split("\ntest-platform-tenancy:")[1].split("\n\n")[0]
    for name in ("logs", "logs-split", "logs-safe", "logs-reader"):
        assert f"$(MAKE) test-platform-{name}\n" in tenancy
    chart = (LOGS / "templates/collector.yaml").read_text(encoding="utf-8")
    assert "files/collect.yaml" in chart and "files/names.csv" in chart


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
    assert readers["container_whole"] == {"container_lines", "safe_lines"}
    # The counter of Kafka and Valkey reads the safe records, never a line, and it is
    # the only way of a record to the metrics.
    assert readers["safe_lines"] == {"store", "store_labels"}
    assert readers["store_labels"] == {"store_records"}
    assert readers["store_records"] == {"metrics_endpoint"}
    labels = steps["store_labels"]
    assert labels["drop_on_error"] is labels["drop_on_abort"] is True
    kept = set(re.findall(r'^ +"(\w+)":', labels["source"], re.MULTILINE))
    tags = steps["store_records"]["metrics"][0]["tags"]
    assert kept == set(tags)
    sources = re.findall(r'^ +"(\w+)": (.+?),?$', labels["source"], re.MULTILINE)
    assert dict(sources) == {
        "namespace": ".namespace",
        "container": ".container",
        "level": ".level",
        "event": 'string(.event) ?? "none"',
        "reason": 'string(.reason) ?? "none"',
        "component": 'string(.component) ?? "none"',
        "node": ".node",
    }
    assert len(sources) == len(kept)
    assert tags == {key: f"{{{{ {key} }}}}" for key in kept}
    # container_whole needs the place of a line (tests/docker/logs/split_lines.py).
    assert config["sources"]["containers"]["offset_key"] == "offset"
    # A line that a rule cannot judge is dropped, not passed on.
    for name in ("container_lines", "safe_lines"):
        judge = steps[name]
        assert judge["drop_on_error"] is judge["drop_on_abort"] is True
        assert "reroute_dropped" not in judge


def test_every_rule_for_names_knows_the_same_names() -> None:
    """The check in front, a flag, and a name before a value."""
    names = r"\(\?:(passw[^\n]*?card_\?\(\?:number\|no\))\)"
    lists = re.findall(names, program("container_lines"))
    assert len(lists) == 3 and len(set(lists)) == 1


def test_only_a_line_without_names_and_escapes_skips_the_slow_part() -> None:
    text = program("container_lines")
    lines = [line.strip() for line in text[text.index("names = r") :].splitlines()]
    ways = ['contains(text, "\\\\")', "match(text, names)"]
    ways.append('contains(text, "-----BEGIN")')
    gate = lines.index(f"slow = {' || '.join(ways)}")
    assert not [line for line in lines[:gate] if line.startswith("if ")]
    # Nothing else decides, except that a line with too many values goes as a whole.
    found = [line for line in lines if re.search(r"^[^#]*\bslow\b", line)]
    many = 'if slow && length(split(text, ",", limit: 1002)) > 1000 {'
    assert found == [lines[gate], many, "slow = false", "if slow {"]
    assert lines[lines.index(many) + 1] == 'text = "[withheld: too many values]"'


def test_readers_get_only_lines_of_the_current_rules() -> None:
    """So lines from before a new rule stay closed, whatever the order of the merges."""
    config = load(LOGS / "files/collect.yaml")
    masked = program("container_lines")
    ((version),) = re.findall(r'record\.mask = "(\d+)"', masked)
    assert re.findall(r'"mask": "(\d+)"', program("safe_lines")) == [version]
    assert reader_filter()[0] == {"kind": "safe", "mask": version}
    # The label is set after the last rule.
    assert masked.index("record.mask") > masked.rindex("replace(")
    assert ".mask" not in program("audit_lines")
    ((labels),) = parse_qs(urlsplit(config["sinks"]["store"]["uri"]).query)[
        "_stream_fields"
    ]
    assert {"kind", "mask"} <= set(labels.split(","))


def test_a_changed_rule_has_a_new_version() -> None:
    """Add the digest that this prints under a new version, and raise `mask`."""
    ((version),) = re.findall(r'"mask": "(\d+)"', program("safe_lines"))
    text = "\n".join(program(step) for step in STEPS)
    assert RULES[version] == hashlib.sha256(text.encode()).hexdigest()
    assert version == max(RULES, key=int)


def running(env: str | None = None) -> set[str]:
    """The namespaces with pods of the platform, in one environment or in any."""
    found = load(ROOT / "platform/addons/namespaces/values.yaml")["namespaces"]
    if env:
        file = ROOT / f"platform/addons/namespaces/values-{env}.yaml"
        found = {k for k, v in load(file)["namespaces"].items() if v["enabled"]}
    # These three are older than the add-on `namespaces`. And one holds only Secrets.
    return {*found, "argocd", "cloudflared", "kube-system"} - {"api-gateway-secrets"}


def own_scripts() -> set[str]:
    """The namespaces of the add-ons with scripts, in every environment.

    ``flags`` is one: its script writes no sentence, but a crash names file and class.
    ``alert-bridge`` is none: it is a program in Rust, and no add-on yet. Its namespace
    opens with the add-on, as every new one (docs/kube-access.md).
    """
    found = set()
    for script in platform_log_own.scripts_of(ROOT):
        addon = script.relative_to(ROOT / "platform/addons").parts[0]
        for name in ("values.yaml", "values-test.yaml", "values-prod.yaml"):
            file = ROOT / "platform/addons" / addon / name
            given = (load(file) or {}) if file.is_file() else {}
            found.add(given.get("namespace", addon if name == "values.yaml" else None))
    return found - {None}


def test_a_reader_sees_only_what_was_opened() -> None:
    """The services and the parts of the platform of prod, by the owner on 2026-12-30
    and 2026-12-31.

    A service opens in a pull request of its own, which also changes this list. A new
    namespace of the platform needs a look at the form of its lines first.
    """
    form = r"includes\((\[[^\]]*\]), path\.namespace\)"
    listed, platform, scripts = re.findall(form, program("safe_lines"))
    services = ("api-gateway", "crm", "user-service", "website")
    wanted = sorted(name + end for name in services for end in ("", "-test"))
    assert json.loads(listed) == wanted
    assert json.loads(platform) == sorted(running())
    # Where our own scripts run: exactly the add-ons that have some.
    assert json.loads(scripts) == sorted(own_scripts())
    assert own_scripts() <= running()
    # None of test.
    assert reader_filter()[1] == sorted({*services, *running("prod")})
    assert not [name for name in reader_filter()[1] if name.endswith("-test")]


def test_the_safe_record_is_made_of_known_parts() -> None:
    """The text of the program is read there, and never put into the record.

    ``make test-platform-logs-safe`` proves it with the running collector.
    """
    text = program("safe_lines")
    start = text.index("record = {")
    fields = set(re.findall(r'^ {2}"(\w+)": ', text[start:], re.M))
    fields |= set(re.findall(r"\brecord\.(\w+) = ", text))
    assert fields == {
        *("kind", "mask", "timestamp", "node", "namespace", "pod", "container"),
        *("stream", "withheld", "level", "trace_id", "status", "duration_ms"),
        *("module", "source_file", "source_line", "unlisted", "message", "event"),
        *("operation", "dependency", "error_kind"),
        *("component", "reason", "exception", "error_code", "sql_state"),
    }
    # A text of an error may hold anything, so it is not even looked at.
    read = set(re.findall(r"\bentry\.(\w+)", text))
    assert read == {
        *("level", "trace_id", "status", "duration_ms", "target", "message"),
        *("operation", "dependency"),
        # Of the platform: names that are looked up, and what marks an access line.
        *("record", "logger", "controller", "component", "providerName"),
        *("RequestHost", "ClientAddr", "DownstreamStatus"),
    }
    assert set(re.findall(r"\binner\.(\w+)", text)) == {
        *("level", "error_severity", "sql_state_code"),
    }
    # Each of them only as a word of a list.
    assert text.count("entry.operation") == text.count("entry.dependency") == 1
    assert set(re.findall(r'entry\."([^"]+)"', text)) == {
        "http.response.status_code",
        "error.kind",
    }
    assert text.count("entry.message") == 1
    assert '{"kind": "message", "name": string(entry.message) ?? ""}' in text
    names = (
        "text",
        "entry",
        "plain",
        "line",
        "place",
        "found",
        "inner",
        "said",
        "rest",
    )
    names += ("word", "part", "klog", "logfmt", "metrics", "broker", "cache", "thrown")
    for name in names:
        assert not re.search(rf"record\.\w+ = {name}\b", text)


def test_the_names_of_the_safe_record_have_a_known_source() -> None:
    with (LOGS / "files/names.csv").open(encoding="utf-8") as file:
        rows = [(row["kind"], row["name"]) for row in csv.DictReader(file)]
    assert len(rows) == len(set(rows))
    forms = {
        "source": r"(?:api-gateway|user)-service@[0-9a-f]{40}",
        "crate": r"[a-z][a-z0-9_]*",
        "file": r"crates/[a-z0-9_/-]+\.rs",
        # A constant sentence: no placeholder, no digit in a row that could be an id.
        "message": r"(?!.*\d{3})[A-Za-z][A-Za-z0-9 ,.:;/()'-]{3,199}",
        # What the gateway did when a call failed, such as `kafka.metadata`.
        "operation": r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+",
        "module": r"[a-z][a-z0-9_]*(?:::[a-z][a-z0-9_]*)*",
        # A line of our own scripts, and the text of their errors, `*` for a value.
        "sentence": r"(?!.*\d{4})[A-Za-z*][A-Za-z0-9 ,.:()*'-]{3,199}",
        "reason": r"(?!.*\d{4})[A-Za-z*][A-Za-z0-9 ,.:()*'-]{3,199}",
        "script": r"[a-z0-9_-]+\.py",
        "exception": r"[A-Za-z][A-Za-z0-9]{3,39}",
        # Words of other programs, from scripts/platform_log_programs.csv.
        "upstream": r"[A-Za-z-]+/[a-z-]+@[0-9a-f]{40}|VictoriaMetrics/\w+@[0-9a-f]{40}",
        "component": r"[A-Za-z][A-Za-z0-9_./-]{1,79}",
        "gofile": r"[a-z0-9_]+\.go",
        "sentinel": r"[+-][a-z-]+",
        # A fixed text of a broker or of a Valkey server, `*` for every value.
        "server": r"[A-Z][A-Za-z0-9 ,.:;()?'\[\]*-]{3,199}",
        "sqlstate": r"[0-9A-Z]{5}",
    }
    assert {kind for kind, _ in rows} == set(forms)
    assert not [row for row in rows if not re.fullmatch(forms[row[0]], row[1])]
    assert sum(kind == "source" for kind, _ in rows) == 2
    # A person reads each of them in the review.
    texts = {"message", "sentence", "reason", "server"}
    assert 0 < sum(kind in texts for kind, _ in rows) <= 280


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
    """The namespaces, or `*`, whose raw logs the objects of one cluster open."""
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


def _opened_by(files: list[dict[str, list[Any]]]) -> set[str]:
    """The same for whole files: a role of one can be bound in another."""
    clusters = {env for file in files for env in file}
    return {
        place
        for env in clusters
        for place in _opened([doc for file in files for doc in file.get(env) or []])
    }


def _open_logs() -> set[str]:
    """The namespaces, or `*`, whose raw logs the account of the view may read."""
    files = sorted((ROOT / "platform/rbac").glob("*.yaml"))
    return _opened_by([load(path) for path in files])


def test_raw_pod_logs_are_open_only_where_the_output_is_proven_clean() -> None:
    """Radar reads them from Kubernetes, past the collector and its rules."""
    assert _open_logs() == set(CLEAN_LOGS)
    assert "*" not in CLEAN_LOGS
    assert all(CLEAN_LOGS.values())


def test_a_role_and_its_binding_are_found_in_two_files() -> None:
    rule = {"apiGroups": [""], "resources": ["pods/log"], "verbs": ["get"]}
    role = {"kind": "ClusterRole", "metadata": {"name": "logs"}, "rules": [rule]}
    binding = {
        "kind": "ClusterRoleBinding",
        "metadata": {"name": "view-logs"},
        "roleRef": {"kind": "ClusterRole", "name": "logs"},
        "subjects": [{"kind": "ServiceAccount", "name": "cluster-view"}],
    }
    assert _opened_by([{"prod": [role]}, {"prod": [binding]}]) == {"*"}
    # In two clusters they do not meet, and a role that nobody binds opens nothing.
    assert _opened_by([{"prod": [role]}, {"test": [binding]}]) == set()
    assert _opened_by([{"prod": [role]}, {"prod": []}]) == set()


def test_the_search_for_log_rights_finds_them() -> None:
    rule = {"apiGroups": [""], "resources": ["pods/log"], "verbs": ["get"]}
    assert _log_rights({"rules": [rule]}) == [rule]
    assert _log_rights({"rules": [{**rule, "resources": ["*"]}]})
    assert not _log_rights({"rules": [{**rule, "resources": ["pods"]}]})
    assert not _log_rights({})
