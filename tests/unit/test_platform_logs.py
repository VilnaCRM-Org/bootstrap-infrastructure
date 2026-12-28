"""Unit tests of the add-on logs and of the prepared edge access log.

The add-on is on, in prod with its proxy, and the access log is off
(docs/edge-and-logs.md). ``make test-platform-logs`` runs the pipeline and
the alerts; here are the facts that more than one file states.
"""

from __future__ import annotations

import re
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
CHART = REPO / "platform" / "addons" / "logs"
EDGE = REPO / "platform" / "addons" / "edge"


def _yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _access_log() -> dict[str, Any]:
    values = _yaml(EDGE / "tests" / "values" / "access-log.yaml")
    return values["traefik"]["accessLog"]


def test_only_test_opens_the_log_store_without_a_login() -> None:
    switches = {}
    for name in ("values", "values-local", "values-test", "values-prod"):
        values = _yaml(CHART / f"{name}.yaml")
        parts = (values, values.get("gateway", {}), values.get("proxy", {}))
        switches[name] = [part.get("enabled", False) for part in parts]
    assert switches == {
        "values": [False, False, False],
        "values-local": [False, False, False],
        "values-test": [True, True, False],
        "values-prod": [True, False, True],
    }


def test_the_proxy_answers_one_query_address_for_the_lines_of_the_gateway() -> None:
    """A second user, address or a missing filter would show the lines of others."""
    config = _yaml(CHART / "files" / "proxy.yaml")
    assert set(config) == {"users"}
    ((user),) = config["users"]
    assert set(user) == {"username", "password", "url_map"}
    assert user["password"] == "%{PROXY_PASSWORD}"
    query, health = user["url_map"]
    assert set(query) == set(health) == {"src_paths", "url_prefix"}
    assert query["src_paths"] == ["/select/logsql/query"]
    assert parse_qs(urlsplit(query["url_prefix"]).query) == {
        "extra_stream_filters": ['{namespace="${NAMESPACE}",container="iam-gateway"}']
    }
    assert health == {
        "src_paths": ["/health"],
        "url_prefix": "http://victoria-logs:9428",
    }


def test_the_filter_of_the_proxy_names_labels_of_the_streams() -> None:
    uri = _yaml(CHART / "files" / "collect.yaml")["sinks"]["store"]["uri"]
    ((labels),) = parse_qs(urlsplit(uri).query)["_stream_fields"]
    assert {"namespace", "container"} <= set(labels.split(","))


def _collected(path: str) -> bool:
    """Whether the collector reads a file; `*` of its patterns never crosses a slash."""
    source = _yaml(CHART / "files" / "collect.yaml")["sources"]["containers"]

    def hit(pattern: str) -> bool:
        pairs = zip(path.split("/"), pattern.split("/"), strict=False)
        same = path.count("/") == pattern.count("/")
        return same and all(fnmatchcase(part, glob) for part, glob in pairs)

    return any(map(hit, source["include"])) and not any(map(hit, source["exclude"]))


@pytest.mark.parametrize(
    "pod",
    [
        "databases_pg-1_0a1b/postgres",
        "edge_traefik-7d9_0a1b/traefik",
        "kafka_kafka-0_0a1b/kafka",
        "kube-system_coredns-5b7_0a1b/coredns",
        "user-service_user-service-web-6d6_0a1b/user-service",
        "valkey_valkey-sentinel-0_0a1b/sentinel",
    ],
)
def test_the_collector_reads_every_pod_that_an_incident_needs(pod: str) -> None:
    """No list of namespaces, so nothing has to be added for a new one."""
    assert _collected(f"/var/log/pods/{pod}/0.log")
    assert _collected(f"/var/log/pods/{pod}/0.log.20261228-184403")
    assert not _collected(f"/var/log/pods/{pod}/0.log.20261228-184403.gz")
    assert not _collected("/var/log/pods/logs_vector-x_0a1b/vector/0.log")


def test_no_environment_writes_an_access_log() -> None:
    for name in ("values.yaml", "values-test.yaml", "values-prod.yaml"):
        assert "accessLog" not in _yaml(EDGE / name).get("traefik", {})


def test_images_are_pinned_and_tested_as_deployed() -> None:
    values = _yaml(CHART / "values.yaml")
    images = [values["image"], values["store"]["image"], values["proxy"]["image"]]
    pins = _yaml(REPO / "platform" / "versions.yaml")["addons"]["logs"]["images"]
    assert pins == [
        {"name": item["repository"], "tag": item["tag"], "digest": item["digest"]}
        for item in images
    ]
    vector = "{repository}:{tag}@{digest}".format(**images[0])
    makefile = (REPO / "Makefile").read_text(encoding="utf-8")
    assert f"VECTOR_IMAGE = {vector}\n" in makefile


def test_the_collector_reads_only_fields_that_the_edge_writes() -> None:
    source = _yaml(CHART / "files" / "collect.yaml")
    program = source["transforms"]["container_lines"]["source"]
    fields = _access_log()["fields"]
    read = set(re.findall(r"entry\.([A-Z][A-Za-z]+)", program))
    assert read | {"StartUTC"} == set(fields["names"])
    headers = set(re.findall(r'entry\."request_([A-Za-z-]+)"', program))
    assert headers == set(fields["headers"]["names"])
    assert set(fields["names"].values()) == {"keep"}
    assert fields["defaultMode"] == fields["headers"]["defaultMode"] == "drop"


def test_the_reader_of_the_blocks_asks_for_no_personal_data() -> None:
    source = (CHART / "files" / "blocks.yaml").read_text(encoding="utf-8")
    ((asked),) = re.findall(r"\}\)\{(action [A-Za-z ]+)\}", source)
    assert set(asked.split()) == {
        "action",
        "clientCountryName",
        "clientRequestHTTPHost",
        "clientRequestHTTPMethodName",
        "datetime",
        "edgeResponseStatus",
        "rayName",
        "ruleId",
        "rulesetId",
        "sampleInterval",
        "source",
    }


def test_the_collector_takes_every_field_that_the_reader_of_the_blocks_prints() -> None:
    printed = _yaml(CHART / "files" / "blocks.yaml")["transforms"]["answers"]["source"]
    fields = set(re.findall(r'^\s+"([a-z_]+)": ', printed, re.MULTILINE))
    program = _yaml(CHART / "files" / "collect.yaml")["transforms"]["container_lines"]
    ((names),) = re.findall(r'for_each\((\["host"[^]]+\])\)', program["source"])
    assert fields == {"time", "status", "requests", *re.findall(r'"([a-z_]+)"', names)}


def test_no_environment_turns_on_an_optional_part() -> None:
    for name in ("values", "values-local", "values-test", "values-prod"):
        values = _yaml(CHART / f"{name}.yaml")
        for part in ("archive", "blocks"):
            assert values.get(part, {}).get("enabled", False) is False


def test_the_audit_directory_is_the_same_on_the_node_and_in_the_chart() -> None:
    cloud_init = (REPO / "scripts" / "contabo_cloud_init.py").read_text("utf-8")
    ((directory),) = re.findall(r'AUDIT_LOG_PATH = "(.+)/audit\.log"', cloud_init)
    source = _yaml(CHART / "files" / "collect.yaml")["sources"]["audit"]
    assert source["include"] == [f"{directory}/audit*.log"]
    template = (CHART / "templates" / "collector.yaml").read_text(encoding="utf-8")
    assert f"path: {directory}\n" in template


def test_the_archive_writes_to_the_bucket_with_the_long_lock() -> None:
    layout = (REPO / "pulumi" / "clusters" / "_r2_layout.py").read_text("utf-8")
    bucket = _yaml(CHART / "values.yaml")["archive"]["bucket"]
    assert bucket == "log-archive"
    assert f'"{bucket}"' in layout


def test_only_the_collector_uses_the_rights_of_the_namespace() -> None:
    """The level `privileged` of `logs` is for three directories and root, no more."""
    templates = {
        path.name: path.read_text(encoding="utf-8")
        for path in sorted((CHART / "templates").iterdir())
    }
    loose = re.compile(
        r"hostPath:|hostPort:|runAsUser: 0\b|runAsNonRoot: false|\badd:|procMount:"
        r"|privileged: true|allowPrivilegeEscalation: true"
        r"|host(?:Network|PID|IPC): true"
    )
    found = {name: sorted(loose.findall(text)) for name, text in templates.items()}
    assert {name: hits for name, hits in found.items() if hits} == {
        "collector.yaml": ["hostPath:"] * 3 + ["runAsUser: 0"]
    }
    collector = templates["collector.yaml"]
    assert re.findall(r"hostPath:\s+path: (\S+)", collector) == [
        "/var/log/pods",
        "/var/log/kubernetes/audit",
        "/var/lib/vector-logs",
    ]
    assert re.findall(
        r"^kind: (Deployment|DaemonSet|\w*Job|StatefulSet)$", collector, re.M
    ) == ["DaemonSet"]
    # Each pod template of the chart drops every capability and forbids a new privilege.
    for name, text in templates.items():
        pods = len(re.findall(r"^\s*containers:", text, re.M))
        assert text.count("drop: [ALL]") == pods, name
        assert text.count("allowPrivilegeEscalation: false") == pods, name
        # No part of a pod comes from the values, where this test would not see it.
        assert not re.search(r"toYaml .*(?i:security|volume)", text), name
