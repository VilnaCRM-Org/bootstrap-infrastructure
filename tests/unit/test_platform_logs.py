"""Unit tests of the prepared log chart and of the prepared edge access log.

Both are off (docs/edge-and-logs.md). ``make test-platform-logs`` runs the pipeline and
the alerts; here are the facts that more than one file states.
"""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import platform_tree as pt  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "tests" / "fixtures" / "platform" / "logs"
CHART = REPO / "charts" / "platform-logs"
EDGE = REPO / "platform" / "addons" / "edge"


def _yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _access_log() -> dict[str, Any]:
    values = _yaml(EDGE / "tests" / "values" / "access-log.yaml")
    return values["traefik"]["accessLog"]


def test_no_cluster_has_the_log_chart() -> None:
    """The ApplicationSet deploys every directory below platform/addons."""
    assert not (REPO / "platform" / "addons" / "logs").exists()
    assert _yaml(CHART / "values.yaml")["enabled"] is False
    assert "logs" not in _yaml(REPO / "platform" / "versions.yaml")["addons"]
    projects = {path.name for path in (REPO / "platform" / "projects").iterdir()}
    assert "addon-logs.yaml" not in projects


def test_no_environment_writes_an_access_log() -> None:
    for name in ("values.yaml", "values-test.yaml", "values-prod.yaml"):
        assert "accessLog" not in _yaml(EDGE / name).get("traefik", {})


def test_images_are_pinned_and_tested_as_deployed() -> None:
    values = _yaml(CHART / "values.yaml")
    images = [values["image"], values["store"]["image"]]
    pinned = _yaml(FIXTURES / "pin.yaml")["logs"]["images"]
    assert pinned == [
        {"name": item["repository"], "tag": item["tag"], "digest": item["digest"]}
        for item in images
    ]
    vector = "{repository}:{tag}@{digest}".format(**images[0])
    makefile = (REPO / "Makefile").read_text(encoding="utf-8")
    assert f"VECTOR_IMAGE = {vector}\n" in makefile


def test_the_switch_on_passes_the_rules_of_the_tree(tmp_path: Path) -> None:
    """The steps of docs/edge-and-logs.md, on a copy of the tree."""
    tree = tmp_path / "platform"
    shutil.copytree(REPO / "platform", tree)
    shutil.copytree(CHART, tree / "addons" / "logs")
    shutil.copy(FIXTURES / "addon-logs.yaml", tree / "projects")
    pins = _yaml(tree / "versions.yaml")
    pins["addons"] |= _yaml(FIXTURES / "pin.yaml")
    projects = _yaml(tree / "projects" / "kustomization.yaml")
    projects["resources"].append("addon-logs.yaml")
    namespaces = _yaml(tree / "addons" / "namespaces" / "values.yaml")
    namespaces["namespaces"]["logs"] = {"enabled": False}
    owner = _yaml(tree / "projects" / "addon-namespaces.yaml")
    owner["spec"]["clusterResourceWhitelist"].append(
        {"group": "", "kind": "Namespace", "name": "logs"}
    )
    for name, document in (
        ("versions.yaml", pins),
        ("projects/kustomization.yaml", projects),
        ("projects/addon-namespaces.yaml", owner),
        ("addons/namespaces/values.yaml", namespaces),
    ):
        (tree / name).write_text(yaml.safe_dump(document, sort_keys=False), "utf-8")
    assert [item.render() for item in pt.run_check(tmp_path)] == []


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
    ((names),) = re.findall(r"for_each\((\[[^]]+\])\)", program["source"])
    assert fields == {"time", "status", "requests", *re.findall(r'"([a-z_]+)"', names)}


def test_no_environment_reads_the_blocks_or_writes_the_archive() -> None:
    for name in ("values", "values-local", "values-test", "values-prod"):
        values = _yaml(CHART / f"{name}.yaml")
        assert values.get("blocks", {}).get("enabled", False) is False
        assert values.get("archive", {}).get("enabled", False) is False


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
