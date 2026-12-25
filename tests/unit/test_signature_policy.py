"""The signature policy agrees with the tenants and the image list (S6.4)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import platform_services as ps
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
ADDONS = ROOT / "platform/addons"
CHART = ADDONS / "policy-controller"


def _yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


VALUES = _yaml(CHART / "values.yaml")


def test_every_tenant_has_a_policy_for_its_own_repository() -> None:
    tenants = sorted(
        ps.repository(_yaml(path)["tenant"]["name"])
        for path in (ROOT / "platform/tenancy/tenants").glob("*.yaml")
    )
    assert VALUES["services"] == [
        {
            "image": f"ghcr.io/vilnacrm-org/{name}",
            "repository": f"VilnaCRM-Org/{name}",
        }
        for name in tenants
    ]


def test_the_exemptions_are_exactly_the_load_images() -> None:
    images = _yaml(ADDONS / "admission-policies/values.yaml")["images"]
    assert VALUES["exemptions"] == images["load"]
    assert "exemptions" not in _yaml(CHART / "values-prod.yaml")


def test_test_also_exempts_the_images_that_run_beside_a_service() -> None:
    base = _yaml(ADDONS / "admission-policies/values.yaml")["images"]
    test = _yaml(ADDONS / "admission-policies/values-test.yaml")["images"]
    exempted = _yaml(CHART / "values-test.yaml")["exemptions"]
    assert exempted == base["load"] + test["services"]


@pytest.mark.parametrize("env", ["local", "test", "prod"])
def test_nothing_is_refused_until_an_environment_says_so(env: str) -> None:
    merged = {**VALUES, **_yaml(CHART / f"values-{env}.yaml")}
    assert (merged["enabled"], merged["mode"]) == (False, "warn")


def test_the_versions_of_the_workflow_are_the_reviewed_ones() -> None:
    listed = (ROOT / "platform/signing/workflow-commits.txt").read_text().split()
    assert VALUES["workflowCommits"] == listed
    text = (CHART / "templates/policies.yaml").read_text(encoding="utf-8")
    assert "{40}" not in text


def test_the_policy_reads_the_statement_and_not_the_missing_certificate() -> None:
    """v0.15.1 leaves `githubWorkflow*` empty, so a CUE rule on it passes anything."""
    text = (CHART / "templates/policies.yaml").read_text(encoding="utf-8")
    assert "default isCompliant := false" in text
    assert "type: cue" not in text
    assert "githubWorkflow" not in text
