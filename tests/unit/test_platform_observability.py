"""The add-on observability: committed pins and the rule file (S9.1, S9.2)."""

from __future__ import annotations

import importlib
import re
import subprocess  # nosec B404
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_platform_tree_support import ROOT, pt

po = importlib.import_module("platform_observability")
ADDON = ROOT / "platform/addons/observability"
OPERATOR = "victoria-metrics-operator"


def load(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def image_refs(node: Any) -> list[str]:
    """Every ``repository:tag`` of the values, with the registry when it is set."""
    if not isinstance(node, dict):
        return []
    refs = [ref for value in node.values() for ref in image_refs(value)]
    if "repository" in node:
        parts = (node.get("registry"), node["repository"])
        refs.append(f"{'/'.join(filter(None, parts))}:{node['tag']}")
    return refs


def pinned_refs() -> set[str]:
    images = load(ROOT / "platform/versions.yaml")["addons"]["observability"]["images"]
    return {f"{item['name']}:{item['tag']}@{item['digest']}" for item in images}


def k6_ref() -> str:
    """The load image of the library chart, whose values name the tag in a comment."""
    text = (ROOT / "charts/vilna-service/values.yaml").read_text(encoding="utf-8")
    image = yaml.safe_load(text)["syntheticLoad"]["image"]
    tag = re.findall(r"# ([0-9.]+)\n    digest: " + image["digest"], text)
    assert len(tag) == 1
    return f"{image['repository']}:{tag[0]}@{image['digest']}"


def test_every_image_of_the_values_is_pinned() -> None:
    values = load(ADDON / "values.yaml")
    reloader = values[OPERATOR].pop("configReloader")["image"]
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    tool = re.findall(r"^VMALERT_TOOL_IMAGE = (\S+)$", makefile, re.MULTILINE)
    assert len(tool) == 1
    assert {*image_refs(values), *tool, k6_ref()} == pinned_refs()
    # PV004 cannot hold the tag of the reloader, so its pin is checked here.
    operator = values[OPERATOR]["image"]
    assert reloader["repository"] == operator["repository"]
    tag, _, digest = reloader["tag"].partition("@sha256:")
    assert tag == f"config-reloader-{operator['tag'].partition('@')[0]}"
    assert len(digest) == 64 and digest not in operator["tag"]


def test_no_environment_changes_an_image() -> None:
    for env in ("local", "test", "prod"):
        assert image_refs(load(ADDON / f"values-{env}.yaml")) == [], env


def rule(*names: str) -> dict[str, Any]:
    groups = [{"name": name, "rules": []} for name in names]
    return {"kind": "PrometheusRule", "spec": {"groups": groups}}


def run_rules(tmp_path: Path, text: str, code: int = 0) -> int:
    def runner(argv: list[str], **_kwargs: Any) -> Any:
        assert argv[:3] == ["helm", "template", "observability"]
        assert argv[-2:] == ["--set", "enabled=true"]
        return subprocess.CompletedProcess(argv, code, stdout=text, stderr="broken")

    argv = ["rules", "--helm", "helm", "--out", str(tmp_path / "out/rules.yaml")]
    tests = tmp_path / "some_test.yaml"
    tests.write_text("tests: []\n", encoding="utf-8")
    return int(po.main([*argv, "--tests", str(tests)], pt.Deps(runner=runner)))


def test_rules_of_every_prometheus_rule_reach_the_file(tmp_path: Path) -> None:
    wrapped = {"kind": "List", "items": [rule("b", "c")]}
    docs = [None, {"kind": "Service"}, rule("a"), wrapped]
    assert run_rules(tmp_path, yaml.safe_dump_all(docs)) == 0
    groups = load(tmp_path / "out/rules.yaml")["groups"]
    assert [group["name"] for group in groups] == ["a", "b", "c"]
    assert load(tmp_path / "out/some_test.yaml") == {"tests": []}


def test_rules_without_a_tests_file(tmp_path: Path) -> None:
    def runner(argv: list[str], **_kwargs: Any) -> Any:
        text = yaml.safe_dump(rule("a"))
        return subprocess.CompletedProcess(argv, 0, stdout=text, stderr="")

    argv = ["rules", "--helm", "helm", "--out", str(tmp_path / "rules.yaml")]
    assert po.main(argv, pt.Deps(runner=runner)) == 0
    assert [item.name for item in tmp_path.iterdir()] == ["rules.yaml"]


def test_the_values_of_a_test_come_after_those_of_the_environment(
    tmp_path: Path,
) -> None:
    calls: list[list[str]] = []

    def runner(argv: list[str], **_kwargs: Any) -> Any:
        calls.append(argv)
        text = yaml.safe_dump(rule("a"))
        return subprocess.CompletedProcess(argv, 0, stdout=text, stderr="")

    argv = ["rules", "--helm", "helm", "--out", str(tmp_path / "rules.yaml")]
    assert po.main([*argv, "--values", "extra.yaml"], pt.Deps(runner=runner)) == 0
    assert calls[0][-6:-2] == [
        "--values",
        str(ADDON / "values-test.yaml"),
        "--values",
        "extra.yaml",
    ]


@pytest.mark.parametrize(("code", "expected"), [(0, 1), (1, 3)])
def test_no_rules_or_a_failed_render_fails(
    tmp_path: Path, capsys: Any, code: int, expected: int
) -> None:
    assert run_rules(tmp_path, "kind: Service\n", code) == expected
    assert "error: " in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


# Ports that also serve an API, so a tenant opens them only together with its metrics.
OPENED_LATER = {"notification-service-test": {8080}, "api-gateway-test": {8081}}


def test_the_prepared_backend_values_keep_what_runs_and_match_the_tenants() -> None:
    now = load(ADDON / "values-test.yaml")
    later = load(ADDON / "tests/values/backend.yaml")
    for key, items in (
        ("targets", now["targets"]),
        ("services", now["services"]),
    ):
        assert all(item in later[key] for item in items), key
    clients = later["metrics"]["clients"]
    assert all(item in clients for item in now["metrics"]["clients"])
    assert later[OPERATOR]["watchNamespaces"] == ["observability", *later["watch"]]
    ports = {item["namespace"]: set(item["ports"]) for item in later["targets"]}
    for namespace in later["watch"]:
        service = namespace.removesuffix("-test")
        file = ROOT / f"platform/tenancy/tenants/{service}.yaml"
        opened = set(load(file)["tenant"]["scrapePorts"])
        assert ports[namespace] == opened | OPENED_LATER.get(namespace, set())
        assert ports[f"argo-rollouts-{service}"] == {8090}
