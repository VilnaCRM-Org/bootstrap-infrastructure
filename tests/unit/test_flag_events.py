"""Facts about flag events that more than one file states (S37.11 to S37.13).

``make test-flag-events`` runs the pipeline and the alerts. The script in
``tests/k3d/flag-events`` runs the whole way.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from flag_kill_pr import INPUTS, kill_inputs  # noqa: E402

CHART = ROOT / "platform" / "addons" / "flag-events"
ANALYSIS = ROOT / "charts" / "ab-analysis"
COMPONENT = ROOT / "components" / "ab-analysis"
ALERT_BRIDGE = ROOT / "docs" / "examples" / "alert-bridge"


def _yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_it_is_off_everywhere() -> None:
    values = _yaml(CHART / "values.yaml")
    assert values["enabled"] is False
    addons = CHART.parent
    assert _yaml(addons / "kafka" / "values.yaml")["platformClients"] == []
    for environment in ("local", "test", "prod"):
        file = f"values-{environment}.yaml"
        own = _yaml(CHART / file)
        assert own.pop("enabled") is False
        assert own.pop("environment") == environment.replace("local", "test")
        # The namespace is the one of the brokers of this environment.
        kafka = {**_yaml(addons / "kafka" / "values.yaml")}
        kafka |= _yaml(addons / "kafka" / file)
        home = {**values["kafka"], **own.pop("kafka", {})}["namespace"]
        assert home == kafka["namespace"], environment
        assert own == {}
        assert kafka["platformClients"] == [], environment
        spaces = _yaml(addons / "namespaces" / file)["namespaces"]
        assert not spaces.get("flag-events", {}).get("enabled", False), environment
    spaces = _yaml(addons / "namespaces" / "values.yaml")["namespaces"]
    # The level `privileged` needs a reviewed exception in PT014 first.
    assert spaces["flag-events"] == {"enabled": False}


def test_the_analysis_is_no_add_on_and_not_next_to_the_shipper() -> None:
    """It holds the key of an App; the namespace of the shipper must be privileged."""
    assert _yaml(ANALYSIS / "values.yaml")["enabled"] is False
    assert not (CHART.parent / "ab-analysis").exists()
    spec = _yaml(ROOT / "platform/projects/addon-flag-events.yaml")["spec"]
    allowed = {item["kind"] for item in spec["namespaceResourceWhitelist"]}
    kinds = "ConfigMap DaemonSet NetworkPolicy PrometheusRule SealedSecret Service"
    assert allowed == {*kinds.split(), "ServiceMonitor"}
    assert "clusterResourceWhitelist" not in spec


def test_the_tested_vector_is_the_deployed_one() -> None:
    image = _yaml(CHART / "values.yaml")["image"]
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    pinned = "{repository}:{tag}@{digest}".format(**image)
    assert f"VECTOR_IMAGE = {pinned}\n" in makefile


def test_the_shipper_never_drops_an_event_because_of_time() -> None:
    sink = _yaml(CHART / "files" / "ship.yaml")["sinks"]["kafka"]
    assert sink["message_timeout_ms"] == 0
    assert sink["buffer"]["type"] == "disk"
    assert sink["buffer"]["when_full"] == "drop_newest"
    # Measured with Vector 0.63: it keeps 128 MiB of the size free.
    assert sink["buffer"]["max_size"] == 384 * 1024 * 1024 + 32
    assert sink["librdkafka_options"] == {"queue.buffering.max.messages": "5000"}


def test_every_alert_of_the_shipper_uses_a_number_that_is_kept() -> None:
    rules = (CHART / "files" / "alerts.yaml").read_text(encoding="utf-8")
    monitor = (CHART / "templates" / "monitoring.yaml").read_text(encoding="utf-8")
    kept = re.search(r"regex: (vector_.*)", monitor)
    assert kept
    used = set(re.findall(r"\bvector_[a-z_]+", rules))
    assert len(used) > 3
    assert [name for name in sorted(used) if not re.fullmatch(kept[1], name)] == []


def test_the_shipper_and_the_schema_have_the_same_fields() -> None:
    schema = json.loads(
        (COMPONENT / "schema" / "evaluation-event.schema.json").read_text("utf-8")
    )
    source = _yaml(CHART / "files" / "ship.yaml")["transforms"]["evaluations"]["source"]
    written = set(re.findall(r'^\s*"(\w+)":', source, re.M))
    data = schema["properties"]["data"]
    assert written == set(schema["required"]) | set(data["required"])
    for pattern in ("flagKey", "targetingKeyHash"):
        assert f"r'{data['properties'][pattern]['pattern']}'" in source


def test_the_analysis_gets_only_options_that_it_knows() -> None:
    template = (ANALYSIS / "templates" / "analysis.yaml").read_text(encoding="utf-8")
    program = (COMPONENT / "src" / "main.rs").read_text(encoding="utf-8")
    options = set(re.findall(r"- (--[a-z-]+)$", template, re.M))
    known = set(re.findall(r'"(--[a-z-]+)"', program))
    assert options == known - {"--api-url"}


def test_every_alert_of_the_analysis_uses_a_number_that_it_sends() -> None:
    rules = (ANALYSIS / "files" / "alerts.yaml").read_text(encoding="utf-8")
    program = (COMPONENT / "src" / "metrics.rs").read_text(encoding="utf-8")
    used = set(re.findall(r"\bab_[a-z_]+", rules))
    assert used
    assert [name for name in sorted(used) if name not in program] == []


def test_an_alert_has_every_input_of_the_kill() -> None:
    """The contract of alert-bridge: labels and the summary become the inputs."""
    [group] = _yaml(ALERT_BRIDGE / "guardrail-rule.yaml")["groups"]
    [rule] = group["rules"]
    labels = rule["labels"]
    assert labels["flag_kill"] == "true"
    inputs = {name: labels[name] for name in INPUTS[:3]}
    inputs["reason"] = rule["annotations"]["summary"]
    call = json.loads((ALERT_BRIDGE / "dispatch.json").read_text(encoding="utf-8"))
    assert call == {"ref": "refs/heads/main", "inputs": inputs}
    assert kill_inputs({name.upper(): text for name, text in inputs.items()}) == inputs
    workflow = _yaml(ROOT / ".github" / "workflows" / "flag-kill.yml")
    assert set(workflow[True]["workflow_dispatch"]["inputs"]) == set(inputs)
