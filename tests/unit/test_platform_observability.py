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


def run_rules(tmp_path: Path, text: str, code: int = 0, addon: str = "") -> int:
    def runner(argv: list[str], **_kwargs: Any) -> Any:
        assert argv[:3] == ["helm", "template", addon or "observability"]
        assert argv[-2:] == ["--set", "enabled=true"]
        return subprocess.CompletedProcess(argv, code, stdout=text, stderr="broken")

    argv = ["rules", "--helm", "helm", "--out", str(tmp_path / "out/rules.yaml")]
    tests = tmp_path / "some_test.yaml"
    tests.write_text("tests: []\n", encoding="utf-8")
    argv += ["--addon", addon] if addon else []
    return int(po.main([*argv, "--tests", str(tests)], pt.Deps(runner=runner)))


def test_the_rules_of_another_addon_can_be_written(tmp_path: Path) -> None:
    assert run_rules(tmp_path, yaml.safe_dump(rule("flags")), addon="flags") == 0
    groups = load(tmp_path / "out/rules.yaml")["groups"]
    assert [group["name"] for group in groups] == ["flags"]


def test_rules_of_every_prometheus_rule_reach_the_file(tmp_path: Path) -> None:
    wrapped = {"kind": "List", "items": [rule("b", "c")]}
    docs = [None, {"kind": "Service"}, rule("a"), wrapped]
    assert run_rules(tmp_path, yaml.safe_dump_all(docs)) == 0
    groups = load(tmp_path / "out/rules.yaml")["groups"]
    assert [group["name"] for group in groups] == ["a", "b", "c"]
    assert load(tmp_path / "out/some_test.yaml") == {"tests": []}


def test_more_values_turn_on_what_is_off(tmp_path: Path) -> None:
    seen: list[list[str]] = []

    def runner(argv: list[str], **_kwargs: Any) -> Any:
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, yaml.dump(rule("a")), "")

    argv = ["rules", "--helm", "helm", "--out", str(tmp_path / "rules.yaml")]
    assert po.main([*argv, "--values", "on.yaml"], pt.Deps(runner=runner)) == 0
    # After the files of the environment, so that it wins.
    assert seen[0][-4:] == ["--values", "on.yaml", "--set", "enabled=true"]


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
OPENED_LATER = {"notification-service-test": {8080}}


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
    # The log store is an add-on with monitors of its own, not a tenant.
    for namespace in set(later["watch"]) - {"logs"}:
        service = namespace.removesuffix("-test")
        file = ROOT / f"platform/tenancy/tenants/{service}.yaml"
        opened = set(load(file)["tenant"]["scrapePorts"])
        assert ports[namespace] == opened | OPENED_LATER.get(namespace, set())
        assert ports[f"argo-rollouts-{service}"] == {8090}


def monitor(regex: str) -> dict[str, Any]:
    drop = {"action": "drop", "regex": "requests_total"}
    keep = {"action": "keep", "regex": regex}
    spec = {"endpoints": [{"metricRelabelings": [drop, keep]}, {"port": "own"}]}
    return {"kind": "ServiceMonitor", "spec": spec}


def deployment(*args: str) -> dict[str, Any]:
    spec = {"containers": [{"args": list(args)}, {"name": "bare"}]}
    return {"kind": "Deployment", "spec": {"template": {"spec": spec}}}


def alert(name: str, expr: str) -> dict[str, Any]:
    doc = rule("alerts")
    doc["spec"]["groups"][0]["rules"] = [{"alert": name, "expr": expr}]
    return doc


def board(query: str) -> dict[str, Any]:
    plugin = {"spec": {"plugin": {"spec": {"query": query}}}}
    panel = {"spec": {"display": {"name": "Load"}, "queries": [plugin]}}
    spec = {"panels": {"p": panel}}
    dashboard = {"kind": "Dashboard", "metadata": {"name": "edge"}, "spec": spec}
    text = yaml.safe_dump_all([{"kind": "Project"}, dashboard])
    return {"kind": "ConfigMap", "data": {"board.yaml": text}}


def lint(*docs: dict[str, Any]) -> list[str]:
    return list(po.lint({"test": yaml.safe_dump_all(docs)}))


def test_metric_names_ignore_labels_functions_and_strings() -> None:
    query = 'sum by (code) (rate(a_total{x="b{c",y=~"d.*"}[5m])) / job:b {} > 0'
    assert po.metric_names(query) == {"a_total", "job:b"}


def test_a_metric_that_nothing_collects_is_found() -> None:
    problems = lint(monitor("a_total|b_.+"), alert("X", "a_total{} + b_c{} + a{} > 0"))
    assert problems == ["test: rule X: nothing collects a"]


def test_dashboards_are_read_and_need_a_selector() -> None:
    empty = {"kind": "ConfigMap"}
    kept = monitor("a_total")
    assert lint(empty, kept, board("rate(a_total{}[5m])")) == []
    lost = "test: dashboard edge, Load: nothing collects b"
    assert lint(kept, board("b{}")) == [lost]
    bare = "test: dashboard edge, Load: a_total needs a selector in braces"
    assert lint(kept, board("a_total")) == [bare]


def test_a_metric_without_a_selector_is_found_in_a_rule_too() -> None:
    found = lint(monitor("a"), alert("X", "sum by (pod) (a{}) / foo_total > 0"))
    assert found == ["test: rule X: foo_total needs a selector in braces"]


@pytest.mark.parametrize(
    "query",
    [
        "vector(1)",
        'min(sum(increase(a{b="c d"}[1h] offset 1d)), a{}) >= 4e2',
        "a{} and on (x) group_left (y) (a{} unless a{} == bool 1) or a{x=~'z'}",
    ],
)
def test_words_that_are_no_metrics(query: str) -> None:
    assert po.bare_metrics(query) == set()


def test_allowlists_recorded_and_own_metrics_are_known() -> None:
    recorded = rule("r")
    recorded["spec"]["groups"][0]["rules"] = [{"record": "a:b", "expr": "up{}"}]
    allowed = deployment("--port=1", "--metric-allowlist=kube_a,kube_b.*")
    expression = "a:b{} + kube_a{} + kube_bc{} + up{}"
    assert lint(recorded, allowed, alert("X", expression)) == []


def named_board(service: str) -> dict[str, Any]:
    meta = {"name": f"service-{service}"}
    spec: dict[str, Any] = {"panels": {}}
    text = yaml.safe_dump({"kind": "Dashboard", "metadata": meta, "spec": spec})
    return {"kind": "ConfigMap", "data": {"board.yaml": text}}


def test_a_deployed_service_needs_a_dashboard(tmp_path: Path) -> None:
    folder = tmp_path / po.TENANTS
    folder.mkdir(parents=True)
    for name, deploy in (("a", "{test: true, prod: false}"), ("b", "{test: true}")):
        text = f"tenant: {{name: {name}, deploy: {deploy}}}"
        (folder / f"{name}.yaml").write_text(text)
    (folder / "c.yaml").write_text("tenant: {name: c}")
    renders = {"test": yaml.safe_dump(named_board("a")), "prod": ""}
    (problem,) = po.undrawn(tmp_path, renders)
    assert problem.startswith("test: the service b has no dashboard")


@pytest.mark.parametrize(("query", "code"), [("a{} > 0", 0), ("b{} > 0", 1)])
def test_lint_renders_every_environment(capsys: Any, query: str, code: int) -> None:
    seen = []
    names = [po._board(item) for item in po._tenants(ROOT)]
    assert "service-iam-gateway" in names and "service-api-gateway" not in names
    drawn = [named_board(name.removeprefix("service-")) for name in names]

    def runner(argv: list[str], **_kwargs: Any) -> Any:
        seen.append(next(Path(arg).name for arg in argv if "values-" in arg))
        text = yaml.safe_dump_all([monitor("a"), alert("X", query), *drawn])
        return subprocess.CompletedProcess(argv, 0, stdout=text, stderr="")

    assert po.main(["lint", "--helm", "helm"], pt.Deps(runner=runner)) == code
    assert sorted(seen) == ["values-local.yaml", "values-prod.yaml", "values-test.yaml"]
    output = capsys.readouterr()
    assert ("nothing collects b" in output.err) is bool(code)
    assert ("is collected" in output.out) is not bool(code)
