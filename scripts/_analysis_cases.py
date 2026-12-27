"""Analyses that Argo Rollouts may run for a service, and near misses.

The policy ``vilna-tenancy-analysis`` keeps them from writing into the metrics store.
``platform_admission.py e2e`` sends them to a real API server.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

ANALYSIS_POLICY = "vilna-tenancy-analysis"
STORE = "http://vmsingle-metrics.observability.svc:8428"
NAMESPACE = "website-test"
PROBE = "admission-probe"
PLUGIN = "vilnacrm/github-verify"


def analysis(
    *providers: dict[str, Any],
    kind: str = "AnalysisTemplate",
    namespace: str = NAMESPACE,
) -> dict[str, Any]:
    """Return an analysis with one measurement for each of ``providers``."""
    return {
        "apiVersion": "argoproj.io/v1alpha1",
        "kind": kind,
        "metadata": {"name": PROBE, "namespace": namespace},
        "spec": {
            "args": [{"name": "address", "value": STORE}],
            "metrics": [
                {"name": f"probe-{number}", "provider": provider}
                for number, provider in enumerate(providers)
            ],
        },
    }


def question(**fields: Any) -> dict[str, Any]:
    """Return the measurement of the library chart, changed by ``fields``."""
    return {"prometheus": {"address": STORE, "query": "up", "timeout": 30, **fields}}


def _job() -> dict[str, Any]:
    pod = {"restartPolicy": "Never", "containers": [{"name": "load", "image": "x"}]}
    return {"job": {"spec": {"template": {"spec": pod}}}}


def _web(path: str) -> dict[str, Any]:
    return {"web": {"url": f"{STORE}{path}", "method": "POST", "body": "up 1"}}


def smuggled(kind: str = "AnalysisTemplate") -> dict[str, Any]:
    """Return a plugin that the controller turns into a web request.

    It replaces ``{{args.<name>}}`` in the JSON text of the metric. These two names hold
    JSON, so each tag spans several fields and cuts them out.
    """
    config = {
        "a": "}}",
        "provider": _web("/api/v1/import/prometheus"),
        "r": {"r": {"r": {"s": "{{args.b"}, "t": 0}, "t": 0},
        "t": "}}",
    }
    item = analysis({"plugin": {PLUGIN: config}}, kind=kind)
    item["spec"]["metrics"][0]["successCondition"] = "{{args.a"
    first = f'a","provider":{{"plugin":{{"{PLUGIN}":{{"a":"'
    second = 'b"},"t":0},"t":0},"t":"'
    item["spec"]["args"] = [{"name": name, "value": "true"} for name in (first, second)]
    return item


def admitted() -> Iterator[tuple[str, dict[str, Any]]]:
    """Yield what the library chart renders, and a template outside the services."""
    asked = question()
    span = {"start": "now() - duration('5m')", "end": "now()", "step": "1m"}
    yield "a question to the metrics store", analysis(asked)
    yield "a question over a range", analysis(question(rangeQuery=span))
    yield "a Job", analysis(_job())
    yield "the plugin of the platform", analysis({"plugin": {PLUGIN: {"a": "b"}}})
    yield "a question as a run", analysis(asked, kind="AnalysisRun")
    # Argo Rollouts writes these empty blocks into every AnalysisRun that it creates.
    empty = question(authentication={"oauth2": {}, "sigv4": {}})
    yield "a question as the controller writes it", analysis(empty, kind="AnalysisRun")
    hashed = analysis(question(query='up{pod=~"{{args.canary-hash}}"}'))
    hashed["spec"]["args"] = [{"name": "canary-hash"}]
    yield "the argument of the library chart", hashed
    outside = analysis(_web("/api/v1/import/prometheus"), namespace="default")
    yield "a web request outside the service namespaces", outside


def refused() -> Iterator[tuple[str, dict[str, Any]]]:
    """Yield what could write or delete metrics, or reach another address."""
    write = _web("/api/v1/import/prometheus")
    oauth = {"oauth2": {"tokenUrl": f"{STORE}/api/v1/admin/tsdb/delete_series"}}
    header = [{"key": "X-Probe", "value": "a"}]
    for what, provider in (
        ("a web request", write),
        ("another provider", {"graphite": {"address": STORE, "query": "up"}}),
        ("another address", question(address="http://example.invalid:8428")),
        ("a path in the address", question(address=f"{STORE}/api/v1/import")),
        ("an argument as the address", question(address="{{args.address}}")),
        ("no address", {"prometheus": {"query": "up"}}),
        ("a login", question(authentication=oauth)),
        (
            "a login beside an empty one",
            question(authentication={**oauth, "sigv4": {}}),
        ),
        ("a login of AWS", question(authentication={"sigv4": {"region": "a"}})),
        ("a header", question(headers=header)),
        ("another plugin", {"plugin": {"example/other": {"a": "b"}}}),
        ("a second provider", {**question(), **write}),
    ):
        yield what, analysis(provider)
    yield "a web request as the second metric", analysis(question(), write)
    yield "a web request as a run", analysis(write, kind="AnalysisRun")
    yield "a web request inside the names of arguments", smuggled()
    yield "the same as a run", smuggled("AnalysisRun")
