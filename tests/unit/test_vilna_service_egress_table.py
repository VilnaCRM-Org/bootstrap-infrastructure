"""The library egress table equals the platform tenancy class table (S7.3)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "charts/vilna-service/templates/_networkpolicy.tpl"
TENANCY = ROOT / "platform/tenancy/values.yaml"


def _library_classes() -> dict[str, object]:
    text = TEMPLATE.read_text(encoding="utf-8")
    match = re.search(
        r'\{\{- define "vilna-service.egressClasses" -\}\}\n(.*?)\n\{\{- end -\}\}',
        text,
        re.DOTALL,
    )
    assert match is not None
    return yaml.safe_load(match.group(1))


def test_library_classes_equal_the_tenancy_classes() -> None:
    tenancy = yaml.safe_load(TENANCY.read_text(encoding="utf-8"))["classes"]
    assert _library_classes() == tenancy


def test_library_schema_enum_lists_every_in_cluster_class() -> None:
    schema = json.loads(
        (ROOT / "charts/vilna-service/values.schema.json").read_text(encoding="utf-8")
    )
    enum = schema["properties"]["egress"]["properties"]["classes"]["items"]["enum"]
    tenancy = yaml.safe_load(TENANCY.read_text(encoding="utf-8"))["classes"]
    assert sorted(enum) == sorted(set(tenancy) - {"external"})
