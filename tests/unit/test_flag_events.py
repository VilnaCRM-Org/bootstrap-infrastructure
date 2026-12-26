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

CHART = ROOT / "charts" / "flag-events"
COMPONENT = ROOT / "components" / "ab-analysis"
ALERT_BRIDGE = ROOT / "docs" / "examples" / "alert-bridge"


def _yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_no_cluster_has_the_chart() -> None:
    """The ApplicationSet deploys every directory below platform/addons."""
    values = _yaml(CHART / "values.yaml")
    assert values["enabled"] is False
    assert values["analysis"]["enabled"] is False
    for environment in ("test", "prod"):
        own = _yaml(CHART / f"values-{environment}.yaml")
        assert own == {"environment": environment}
    assert not (ROOT / "platform" / "addons" / "flag-events").exists()
    assert "flag-events" not in _yaml(ROOT / "platform" / "versions.yaml")["addons"]


def test_the_tested_vector_is_the_deployed_one() -> None:
    image = _yaml(CHART / "values.yaml")["shipper"]["image"]
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    pinned = "{repository}:{tag}@{digest}".format(**image)
    assert f"FLAG_EVENTS_VECTOR_IMAGE = {pinned}\n" in makefile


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
    template = (CHART / "templates" / "analysis.yaml").read_text(encoding="utf-8")
    program = (COMPONENT / "src" / "main.rs").read_text(encoding="utf-8")
    options = set(re.findall(r"- (--[a-z-]+)$", template, re.M))
    known = set(re.findall(r'"(--[a-z-]+)"', program))
    assert options == known - {"--api-url"}


def test_every_alert_of_the_analysis_uses_a_number_that_it_sends() -> None:
    rules = (CHART / "files" / "analysis-alerts.yaml").read_text(encoding="utf-8")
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
    assert call == {"ref": "main", "inputs": inputs}
    assert kill_inputs({name.upper(): text for name, text in inputs.items()}) == inputs
    workflow = _yaml(ROOT / ".github" / "workflows" / "flag-kill.yml")
    assert set(workflow[True]["workflow_dispatch"]["inputs"]) == set(inputs)
