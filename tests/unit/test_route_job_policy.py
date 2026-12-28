"""The prepared admission of the route registration (S7.7)."""

from __future__ import annotations

import json
import subprocess  # nosec B404
from pathlib import Path
from typing import Any

import pytest
from test_platform_admission import ADDON, HELM, ce, helm_docs, load, pa
from test_platform_tree_support import ROOT

rc = pa.routes
VALID = ROOT / "tests/charts/vilna-service-consumer/values/valid"
CLIENT = (
    "ghcr.io/vilnacrm-org/api-gateway-service@sha256:"
    "bbd2f9466441471d5e0f754017eacb1f5644f449fca1ffc55a1861924af1a3d3"
)
ENTRY = "docker.io/a/b@sha256:" + "0" * 64
needs_helm = pytest.mark.skipif(HELM is None, reason="helm is not installed")


def policies(env: str, *args: str) -> dict[str, Any]:
    chart = ROOT / ADDON
    docs = helm_docs(str(chart), "-f", str(chart / f"values-{env}.yaml"), *args)
    return {
        doc["metadata"]["name"]: doc["spec"]
        for doc in docs
        if doc["kind"] == pa.POLICY_KIND
    }


def test_test_and_prod_admit_the_one_client_of_the_gateway() -> None:
    """An entry is a decision of the owner: it goes with the client of the gateway."""
    values = load(ROOT, f"{ADDON}/values.yaml")
    assert values["images"]["routes"] == {"images": [], "command": []}
    for env in ("test", "prod"):
        assert load(ROOT, f"{ADDON}/values-{env}.yaml")["images"]["routes"] == {
            "images": [CLIENT],
            "command": ["/app/service", "route-register"],
        }


@needs_helm
def test_without_an_entry_the_policy_of_the_load_judges_every_job() -> None:
    found = policies("test", "--set-json", "images.routes.images=[]")
    assert rc.ROUTE_POLICY not in found
    names = [item["name"] for item in found[pa.JOB_POLICY]["matchConditions"]]
    assert names == ["argo-rollouts-or-load"]
    assert "route-register" not in json.dumps(found)


@needs_helm
@pytest.mark.parametrize("env", ["test", "prod"])
def test_only_this_client_with_its_command_is_admitted(env: str) -> None:
    rules = [
        item["expression"] for item in policies(env)[rc.ROUTE_POLICY]["validations"]
    ]
    assert f"c.image in ['{CLIENT}']" in rules[0]
    assert "c.command == ['/app/service','route-register']" in rules[1]


@needs_helm
def test_with_an_entry_each_job_has_exactly_one_policy() -> None:
    entry = json.dumps({"images": [ENTRY], "command": []})
    found = policies("test", "--set-json", f"images.routes={entry}")
    (route,) = found[rc.ROUTE_POLICY]["matchConditions"]
    _first, rest = found[pa.JOB_POLICY]["matchConditions"]
    assert rest["expression"] == f"!{route['expression']}"
    # Without a command the image starts the client itself, and nothing else may start.
    rules = [item["expression"] for item in found[rc.ROUTE_POLICY]["validations"]]
    assert "!has(c.args) && !has(c.command) &&" in rules[1].replace("\n", " ")
    assert f"c.image in ['{ENTRY}']" in rules[0]


@needs_helm
@pytest.mark.parametrize(
    "value",
    [
        "images.routes.images={docker.io/a/b:1.0}",
        "images.routes.images={docker.io/a/b'@sha256:" + "0" * 64 + "}",
        "images.routes.command={a'b}",
    ],
)
def test_an_entry_cannot_change_the_expression(value: str) -> None:
    chart = ROOT / ADDON
    argv = [str(HELM), "template", "x", str(chart), "--set", value]
    done = subprocess.run(  # nosec B603
        argv, capture_output=True, text=True, check=False
    )
    assert done.returncode != 0
    assert "routes" in done.stderr


@needs_helm
def test_the_admitted_job_is_the_one_of_the_library_chart(tmp_path: Path) -> None:
    gateway = "http://api-gateway.api-gateway-test.svc.cluster.local:8081"
    changes = {
        "name": "website",
        "priorityClassName": "vilna-test",
        "routeRegister.gatewayUrl": gateway,
    }
    sets = ",".join(f"vilna-service.{key}={value}" for key, value in changes.items())
    chart = str(ce.cs._stage(ROOT, tmp_path))
    values = str(VALID / "route-register.yaml")
    docs = helm_docs(chart, "-f", values, "-n", pa.NAMESPACE, "--set", sets)
    (template,) = (doc for doc in docs if doc["kind"] == "AnalysisTemplate")
    (metric,) = template["spec"]["metrics"]
    assert metric["provider"]["job"]["spec"] == rc.route_job()["spec"]


def test_the_deadline_is_the_longest_of_the_library_chart() -> None:
    schema = json.loads(
        (ROOT / "charts/vilna-service/values.schema.json").read_text(encoding="utf-8")
    )
    register = schema["properties"]["routeRegister"]["properties"]
    assert register["activeDeadlineSeconds"]["maximum"] == rc.MAX_ROUTE_SECONDS
    text = (ROOT / ADDON / "templates/route-jobs.yaml").read_text(encoding="utf-8")
    assert f"activeDeadlineSeconds <= {rc.MAX_ROUTE_SECONDS}\n" in text
