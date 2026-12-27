"""Tests of the register of add-on exemptions (S4.8, FR-37, NFR-11)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import addon_exemptions as ex  # noqa: E402

SAFE = {
    "name": "agent",
    "securityContext": {"runAsNonRoot": True, "readOnlyRootFilesystem": True},
    "resources": {"requests": {"cpu": "1m", "memory": "1Mi"}},
}
ROOTED = {**SAFE, "securityContext": {"readOnlyRootFilesystem": True}}
ENTRY = {
    "addon": "node",
    "container": "agent",
    "rules": ["non-root"],
    "reason": "Reads /proc of the node, which only root may",
}


def daemon(*containers: dict[str, Any], **pod: Any) -> dict[str, Any]:
    spec = {"template": {"spec": {"containers": list(containers), **pod}}}
    return {"kind": "DaemonSet", "metadata": {"name": "node"}, "spec": spec}


def repo(tmp_path: Path, *entries: Any, addon: str = "node") -> Path:
    chart = tmp_path / ex.ADDONS / addon
    chart.mkdir(parents=True, exist_ok=True)
    (chart / "Chart.yaml").write_text("name: node\n", encoding="utf-8")
    text = yaml.safe_dump({"exemptions": list(entries)})
    (tmp_path / ex.REGISTER).write_text(text, encoding="utf-8")
    return tmp_path


def helm(*documents: Any, code: int = 0) -> Any:
    def run(argv: list[str], **_: Any) -> Any:
        assert argv[:3] == ["helm", "template", "node"]
        text = yaml.safe_dump_all(documents)
        return SimpleNamespace(returncode=code, stdout=text, stderr="no chart")

    return run


@pytest.mark.parametrize(
    ("container", "pod", "broken"),
    [
        (SAFE, {}, []),
        (ROOTED, {}, ["non-root"]),
        (ROOTED, {"securityContext": {"runAsNonRoot": True}}, []),
        (SAFE, {"securityContext": {"runAsNonRoot": False}}, []),
        (SAFE, {"securityContext": {"runAsUser": 0}}, ["non-root"]),
        ({"name": "x"}, {}, ["non-root", "read-only-root", "requests"]),
        ({**SAFE, "resources": {"requests": {"cpu": "1m"}}}, {}, ["requests"]),
    ],
)
def test_the_rules_are_those_of_the_admission_policy(
    container: dict[str, Any], pod: dict[str, Any], broken: list[str]
) -> None:
    assert ex.broken_rules(pod, container) == broken


def test_pods_are_found_in_every_kind() -> None:
    job = {"jobTemplate": {"spec": {"template": {"spec": {"containers": [ROOTED]}}}}}
    documents = [
        daemon(SAFE, initContainers=[{**ROOTED, "name": "init"}]),
        {"kind": "CronJob", "metadata": {"name": "c"}, "spec": job},
        {"kind": "Pod", "metadata": {"name": "p"}, "spec": {"containers": [ROOTED]}},
        {"kind": "Many", "metadata": {}, "spec": {"pods": [{"containers": [ROOTED]}]}},
        {"kind": "CustomResourceDefinition", "spec": {"containers": [ROOTED]}},
        None,
    ]
    found = ex.gaps("node", documents, "prod")
    assert [gap.container for gap in found] == ["init", "agent", "agent", "agent"]
    assert found[1].where == "CronJob/c (prod)"


def test_a_root_container_needs_an_entry_with_a_reason(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = helm(daemon(ROOTED))
    root = repo(tmp_path)
    assert ex.main(["--root", str(root)], bad) == 1
    error = capsys.readouterr().err
    assert "node DaemonSet/node (prod): container agent breaks non-root" in error
    repo(tmp_path, ENTRY)
    assert ex.main(["--root", str(root)], bad) == 0


def test_an_entry_covers_only_its_container_and_rule(tmp_path: Path) -> None:
    root = repo(tmp_path, ENTRY)
    other = {**ROOTED, "name": "other"}
    assert "container other" in ex.check(root, "helm", helm(daemon(ROOTED, other)))[0]
    writable = {**ROOTED, "securityContext": {}}
    found = ex.check(root, "helm", helm(daemon(writable)))
    assert len(found) == 3 and all("breaks read-only-root" in line for line in found)


def test_an_entry_that_nothing_needs_is_refused(tmp_path: Path) -> None:
    found = ex.check(repo(tmp_path, ENTRY), "helm", helm(daemon(SAFE)))
    assert found == [
        f"{ex.REGISTER}: nothing needs node agent non-root any more; remove it"
    ]


@pytest.mark.parametrize(
    ("entries", "message"),
    [
        (["x"], "must have the keys"),
        ([{**ENTRY, "extra": 1}], "must have the keys"),
        ([{**ENTRY, "rules": "non-root"}], "must have the keys"),
        ([{**ENTRY, "rules": []}], "may only name"),
        ([{**ENTRY, "rules": ["digest"]}], "may only name"),
        ([{**ENTRY, "reason": "because"}], "must say why"),
        ([{**ENTRY, "reason": 7}], "must say why"),
        ([ENTRY, ENTRY], "repeats node agent non-root"),
    ],
)
def test_a_register_with_another_shape_is_refused(
    tmp_path: Path, entries: list[Any], message: str
) -> None:
    with pytest.raises(ex.ExemptionError, match=message):
        ex.register(repo(tmp_path, *entries))


def test_a_file_without_the_list_is_refused(tmp_path: Path) -> None:
    root = repo(tmp_path)
    (root / ex.REGISTER).write_text("exemptions: {}\n", encoding="utf-8")
    assert ex.main(["--root", str(root)]) == 1


def test_a_failed_render_is_a_problem(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = repo(tmp_path)
    assert ex.main(["--root", str(root)], helm(code=1)) == 1
    assert "node for local: no chart" in capsys.readouterr().err

    def slow(argv: list[str], **_: Any) -> Any:
        raise subprocess.TimeoutExpired(argv, 1)

    assert ex.main(["--root", str(root)], slow) == 1
    (root / ex.ADDONS / "node/Chart.yaml").unlink()
    assert ex.main(["--root", str(root)], helm()) == 1
    assert "has no add-on" in capsys.readouterr().err


def test_the_register_of_this_repository_is_well_formed() -> None:
    addons = {path.name for path in (ROOT / ex.ADDONS).iterdir()}
    assert {key[0] for key in ex.register(ROOT)} <= addons
