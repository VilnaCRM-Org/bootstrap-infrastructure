"""The monthly evidence and the report by owner (S36.37, S36.39)."""

from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import guardrail_registers as registers  # noqa: E402
import platform_evidence as pe  # noqa: E402

TODAY = dt.date(2027, 1, 1)


def api(success: int) -> pe.Api:
    def call(path: str) -> Any:
        assert "created=2026-12-01..2026-12-31" in path
        if "status=success" not in path:
            return {"total_count": 0, "workflow_runs": []}
        run = {"created_at": "2026-12-31T01:00:00Z", "html_url": "https://run.invalid"}
        return {"total_count": success, "workflow_runs": [run] * min(success, 1)}

    return call


def test_one_file_per_layer_is_published(tmp_path: Path) -> None:
    argv = ["layers", "--root", str(ROOT), "--out", str(tmp_path / "out")]
    assert pe.main(argv, api=api(31), today=TODAY) == 0
    files = {path.name: path.read_text() for path in (tmp_path / "out").iterdir()}
    assert set(files) == {f"layer-{name}.md" for name in registers.LAYERS}
    row = "| `contabo-drift.yml` | 31 | 0 | 0 | 0 | [2026-12-31T01:00:00Z]"
    assert row in files["layer-k3s.md"] and "Gaps: none." in files["layer-k3s.md"]
    assert "Not live: " in files["layer-kafka.md"]


def test_a_month_without_a_success_is_a_gap(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["layers", "--root", str(ROOT), "--out", str(tmp_path)]
    assert pe.main(argv, api=api(0), today=TODAY) == 1
    assert capsys.readouterr().out.splitlines() == [
        "no successful run last month in the layer edge",
        "no successful run last month in the layer k3s",
    ]


def test_a_layer_without_an_owner_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = json.loads((ROOT / registers.OWNERS).read_text())
    del data["layers"]["kafka"]["owner"]
    path = tmp_path / registers.OWNERS
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(data))
    argv = ["layers", "--root", str(tmp_path), "--out", str(tmp_path / "out")]
    assert pe.main(argv, api=api(1)) == 2
    assert "without an owner: kafka" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_the_api_call_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    done = subprocess.CompletedProcess([], 0, '{"a": 1}', "")
    monkeypatch.setattr(pe.subprocess, "run", lambda *_a, **_k: done)
    assert pe._api("x") == {"a": 1}
    done.returncode, done.stderr = 1, "HTTP 403"
    with pytest.raises(pe.EvidenceError, match="HTTP 403"):
        pe._api("x")


RENDER = """
kind: {kind}
spec:
  replicas: 2
  template:
    spec:
      containers:
        - resources: {{requests: {{memory: 1Mi, cpu: 250m}}}}
        - {{}}
---
kind: ConfigMap
"""


def test_the_report_lists_requests_by_owner_and_the_ledger(tmp_path: Path) -> None:
    renders = tmp_path / "render"
    addons = json.loads((ROOT / registers.OWNERS).read_text())["addons"]
    for name in addons:
        for env, kind in (("test", "Deployment"), ("prod", "DaemonSet")):
            path = renders / name / f"{env}.yaml"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(RENDER.format(kind=kind))
    argv = ["owners", "--root", str(ROOT), "--render-dir", str(renders)]
    argv += ["--out", str(tmp_path / "out")]
    assert pe.main(argv) == 0
    text = (tmp_path / "out/owners.md").read_text()
    count = len(addons)
    # The quota of the deployed services of the team counts too, here user-service.
    quota, cpu = pe._tenant_requests(ROOT, "test")["platform"]
    memory = (count * 2 * 1024**2 + quota) / 1e6
    assert f"| test | platform | {memory:.0f} | {count / 2 + cpu:.2f}" in text
    quota, _cpu = pe._tenant_requests(ROOT, "prod").get("platform", (0.0, 0.0))
    memory = (count * 3 * 1024**2 + quota) / 1e6
    assert f"| prod | platform | {memory:.0f} |" in text
    assert "| prod | web |" in text and "USD of 125 USD" in text
    (renders / "edge/prod.yaml").unlink()
    assert pe.main(argv) == 2


def test_quantities() -> None:
    assert [pe.quantity(item) for item in (None, "2", "1Gi")] == [0, 2, 1024**3]
    with pytest.raises(pe.EvidenceError, match="unknown quantity"):
        pe.quantity("many")


def test_only_the_services_of_the_environment_count(tmp_path: Path) -> None:
    """Today every service runs in both, so the repository itself cannot show it."""
    folder = tmp_path / "platform/tenancy/tenants"
    folder.mkdir(parents=True)
    sizes = "sizes: {small: {prod: {memory: 1Gi, cpu: 1}}}\n"
    (folder.parent / "values.yaml").write_text(sizes)
    for name, on in (("a", "true"), ("b", "false")):
        text = f"tenant: {{team: {name}, size: small, deploy: {{prod: {on}}}}}\n"
        (folder / f"{name}.yaml").write_text(text)
    assert set(pe._tenant_requests(tmp_path, "prod")) == {"a"}
