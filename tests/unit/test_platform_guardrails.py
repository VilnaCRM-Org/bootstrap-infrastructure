"""Each guardrail gate fails on a bad example (S36.27, S36.29, S36.30)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import platform_guardrails as gr  # noqa: E402
import platform_tree as pt  # noqa: E402

RBAC = "rbac.authorization.k8s.io/v1"
KEEP = {gr.SYNC_OPTIONS: "Prune=false,Delete=false"}
REASON = "A reviewed reason that is long enough."


def role(kind: str = "Role", name: str = "demo", **rule: Any) -> dict[str, Any]:
    return {
        "apiVersion": RBAC,
        "kind": kind,
        "metadata": {"name": name},
        "rules": [rule] if rule else None,
    }


def obj(api: str, kind: str, name: str = "x", **more: Any) -> dict[str, Any]:
    meta = {"name": name, **more.pop("metadata", {})}
    return {"apiVersion": api, "kind": kind, "metadata": meta, **more}


READ = {"apiGroups": [""], "resources": ["secrets"], "verbs": ["get"]}


@pytest.mark.parametrize(
    ("doc", "risks"),
    [
        (role(apiGroups=[""], resources=["pods"], verbs=["get"]), set()),
        (role(apiGroups=[""], resources=["pods"], verbs=["*"]), {"wildcard"}),
        (role(apiGroups=["apps"], resources=["*"], verbs=["get"]), {"wildcard"}),
        (role(apiGroups=["*"], resources=["pods"], verbs=["get"]), {"wildcard"}),
        (role(nonResourceURLs=["/debug/*"], verbs=["get"]), {"wildcard"}),
        (role(**READ), {"secret-read"}),
        (role(**{**READ, "verbs": ["create"]}), set()),
        (role(**{**READ, "apiGroups": ["example.com"]}), set()),
        (role(**READ, resourceNames=["one"]), {"named-secret-read"}),
        (
            role(apiGroups=[""], resources=["users"], verbs=["impersonate"]),
            {"escalation"},
        ),
        (
            role(apiGroups=[""], resources=["*"], verbs=["list"]),
            {"wildcard", "secret-read"},
        ),
        (
            role("ClusterRole", apiGroups=[""], resources=["pods"], verbs=["get"]),
            {"cluster-wide"},
        ),
        ({**role(), "rules": ["no mapping"]}, set()),
    ],
)
def test_rbac_risks(doc: dict[str, Any], risks: set[str]) -> None:
    found = gr.rbac_risks([doc, obj("v1", "ConfigMap")], "demo")
    assert found.get(f"{doc['kind']}/demo", set()) == risks


def test_a_binding_to_a_role_outside_the_render_is_a_risk() -> None:
    def binding(target: str, kind: str = "ClusterRole") -> dict[str, Any]:
        ref = {"kind": kind, "name": target}
        meta = {"namespace": "other"}
        return obj(RBAC, "RoleBinding", target, metadata=meta, roleRef=ref)

    docs = [role("ClusterRole", "own"), binding("own"), binding("cluster-admin")]
    docs.append(binding("local", "Role"))
    assert gr.rbac_risks(docs, "demo") == {
        "ClusterRole/own": {"cluster-wide"},
        "RoleBinding/other/cluster-admin": {"foreign-role:cluster-admin"},
    }


@pytest.mark.parametrize(
    ("doc", "stateful"),
    [
        (obj("v1", "PersistentVolumeClaim"), True),
        (obj("postgresql.cnpg.io/v1", "Cluster"), True),
        (obj("example.com/v1", "Cluster"), False),
        (obj("apps/v1", "StatefulSet", spec={"volumeClaimTemplates": [{}]}), True),
        (obj("apps/v1", "StatefulSet", spec={}), False),
        (obj("v1", "ConfigMap"), False),
    ],
)
def test_stateful_objects_need_both_keep_options(
    doc: dict[str, Any], stateful: bool
) -> None:
    assert gr.is_stateful(doc) is stateful
    assert bool(gr.unkept([doc], "demo")) is stateful
    for value, kept in (("Prune=false", False), ("Prune=false, Delete=false", True)):
        doc["metadata"]["annotations"] = {gr.SYNC_OPTIONS: value}
        assert bool(gr.unkept([doc], "demo")) is (stateful and not kept)


# ------------------------------------------------------------ the whole command


class Runner:
    """Stands in for helm and trivy."""

    def __init__(self, docs: list[dict[str, Any]], ids: tuple[str, ...] = ()) -> None:
        self.docs, self.ids, self.skip = docs, ids, False

    def __call__(self, argv: list[str], **_kwargs: Any) -> Any:
        if argv[1] == "template":
            return subprocess.CompletedProcess(argv, 0, yaml.safe_dump_all(self.docs))
        failed = [{"ID": item} for item in self.ids]
        results = [{"Target": "test/demo.yaml", "Misconfigurations": failed}]
        results.append({"Target": "prod/demo.yaml"})
        text = json.dumps({"Results": None if self.skip else results})
        return subprocess.CompletedProcess(argv, 0, text)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    addon = tmp_path / "platform/addons/demo"
    addon.mkdir(parents=True)
    (addon / "Chart.yaml").write_text("name: demo\n")
    for name in ("values.yaml", "values-test.yaml", "values-prod.yaml"):
        (addon / name).write_text("{}\n")
    (tmp_path / "bin").mkdir()
    for name in ("helm", "trivy"):
        (tmp_path / "bin" / name).touch()
    (tmp_path / "render/head").mkdir(parents=True)
    reasons(tmp_path)
    owners(tmp_path)
    return tmp_path


def owners(repo: Path, **unlabelled: str) -> None:
    path = repo / gr.OWNERS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"addons": {"demo": "ops"}, "unlabelled": unlabelled}
    path.write_text(json.dumps(data))


def reasons(repo: Path, **sections: Any) -> None:
    path = repo / gr.REASONS_FILE
    path.parent.mkdir(exist_ok=True)
    data = {"rbac": [], "stateful": [], "scan": []} | sections
    path.write_text(yaml.safe_dump(data))


def run(repo: Path, runner: Runner, *more: str) -> int:
    argv = ["check", "--root", str(repo), "--tools", str(repo / "bin")]
    argv += ["--render-dir", str(repo / "render"), "--output-dir", str(repo / "out")]
    return gr.main([*argv, *more], runner=runner)


Capture = pytest.CaptureFixture[str]


def test_a_clean_render_passes(repo: Path) -> None:
    assert run(repo, Runner([obj("v1", "ConfigMap")])) == 0


def test_a_new_wildcard_cluster_role_fails(repo: Path, capsys: Capture) -> None:
    bad = role("ClusterRole", apiGroups=["*"], resources=["*"], verbs=["*"])
    assert run(repo, Runner([bad])) == 1
    lines = capsys.readouterr().err.splitlines()
    assert [line.split(": ", 2)[1:] for line in lines] == [
        ["ClusterRole/demo", f"{risk} without a recorded reason"]
        for risk in ("cluster-wide", "secret-read", "wildcard")
    ]
    assert all(line.startswith("GR001 platform/addons/demo") for line in lines)


def test_the_tokenreviews_exception_passes_with_its_reason(
    repo: Path, capsys: Capture
) -> None:
    rule = {"apiGroups": ["authentication.k8s.io"], "resources": ["tokenreviews"]}
    runner = Runner([role("ClusterRole", **rule, verbs=["create"])])
    assert run(repo, runner) == 1
    entry = {"addon": "demo", "object": "ClusterRole/demo", "reason": REASON}
    reasons(repo, rbac=[entry | {"allow": ["cluster-wide"]}])
    assert run(repo, runner) == 0
    # A reason for another object does not help.
    other = entry | {"object": "ClusterRole/other", "allow": ["cluster-wide"]}
    reasons(repo, rbac=[other])
    assert run(repo, runner) == 1
    # A reason that allows more than the object needs is stale.
    capsys.readouterr()
    reasons(repo, rbac=[entry | {"allow": ["cluster-wide", "wildcard"]}])
    assert run(repo, runner) == 1
    assert capsys.readouterr().err.startswith("GR005 ")


def test_a_stateful_object_without_the_options_fails(
    repo: Path, capsys: Capture
) -> None:
    runner = Runner([obj("postgresql.cnpg.io/v1", "Cluster", "pg")])
    assert run(repo, runner) == 1
    assert "GR002" in capsys.readouterr().err
    entry = {"addon": ["demo"], "object": "Cluster/*", "reason": REASON}
    reasons(repo, stateful=[entry])
    assert run(repo, runner) == 0


def test_a_critical_finding_fails(repo: Path, capsys: Capture) -> None:
    runner = Runner([obj("v1", "ConfigMap")], ("KSV-9999",))
    assert run(repo, runner) == 1
    assert "GR004 platform/addons/demo trivy: CRITICAL KSV-9999" in (
        capsys.readouterr().err
    )
    reasons(repo, scan=[{"addon": "demo", "scan": "KSV-9999", "reason": REASON}])
    assert run(repo, runner) == 0


def test_a_render_that_trivy_did_not_read_is_an_error(
    repo: Path, capsys: Capture
) -> None:
    runner = Runner([obj("v1", "ConfigMap")])
    runner.skip = True
    assert run(repo, runner) == 3
    assert "trivy skipped prod/demo.yaml, test/demo.yaml" in capsys.readouterr().err


def write_render(repo: Path, side: str, addon: str, *docs: dict[str, Any]) -> None:
    path = repo / "render" / side / addon / "prod.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump_all(docs))


def test_removing_the_pg_cluster_fails_without_the_label(
    repo: Path, capsys: Capture
) -> None:
    pg = obj("postgresql.cnpg.io/v1", "Cluster", "pg", metadata={"namespace": "db"})
    meta = {"namespace": "db"}
    claim = obj("v1", "PersistentVolumeClaim", "same", metadata=meta)
    crd = obj("apiextensions.k8s.io/v1", gr.CRD, "same")
    write_render(repo, "base", "databases", pg, claim, crd, obj("v1", "ConfigMap"))
    write_render(repo, "head", "other", claim, crd)
    runner = Runner([obj("v1", "ConfigMap")])
    assert run(repo, runner) == 1
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1 and lines[0].startswith("GR003 render prod: Cluster/db/pg ")
    assert "approved-config-change" in lines[0]
    assert run(repo, runner, "--approved", "") == 1
    assert run(repo, runner, "--approved", "true") == 0
    assert "approved removal: Cluster/db/pg (prod)" in capsys.readouterr().out


def test_moving_a_cluster_to_another_add_on_is_a_removal(
    repo: Path, capsys: Capture
) -> None:
    pg = obj("postgresql.cnpg.io/v1", "Cluster", "pg")
    write_render(repo, "base", "a", pg)
    write_render(repo, "head", "b", pg)
    assert run(repo, Runner([obj("v1", "ConfigMap")])) == 1
    assert "Cluster/a/pg is stateful" in capsys.readouterr().err


def test_a_new_subject_of_a_reviewed_role_is_a_risk() -> None:
    ref = {"kind": "ClusterRole", "name": "own"}
    group = {"kind": "Group", "name": "system:authenticated"}
    docs = [role("ClusterRole", "own")]
    docs.append(obj(RBAC, "ClusterRoleBinding", "b", roleRef=ref, subjects=[group]))
    risk = "binds:ClusterRole/own:Group/system:authenticated"
    assert gr.rbac_risks(docs, "demo")["ClusterRoleBinding/b"] == {risk}
    # PT015 pins the bindings of this add-on.
    assert "ClusterRoleBinding/b" not in gr.rbac_risks(docs, "edge")


def test_trivy_reads_no_settings_of_the_repository(repo: Path) -> None:
    seen: list[list[str]] = []
    inner = Runner([obj("v1", "ConfigMap")])

    def spy(argv: list[str], **kwargs: Any) -> Any:
        seen.append(argv)
        return inner(argv, **kwargs)

    assert run(repo, spy) == 0  # type: ignore[arg-type]
    argv = next(item for item in seen if item[1] == "config")
    for flag in ("--ignorefile", "--config"):
        assert Path(argv[argv.index(flag) + 1]).read_text() == ""
    assert "--disable-telemetry" in argv


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ([], "needs exactly the sections"),
        ({"rbac": [], "stateful": [], "scan": [{}]}, "needs exactly the keys"),
        (
            {
                "rbac": [],
                "scan": [],
                "stateful": [{"addon": "a", "object": "b", "reason": "short"}],
            },
            "too short",
        ),
    ],
)
def test_malformed_reasons_fail(
    repo: Path, capsys: Capture, data: Any, message: str
) -> None:
    (repo / gr.REASONS_FILE).write_text(yaml.safe_dump(data))
    assert run(repo, Runner([obj("v1", "ConfigMap")])) == 1
    assert message in capsys.readouterr().err


def test_missing_tools_and_renders_are_usage_errors(
    repo: Path, capsys: Capture
) -> None:
    (repo / "render/head").rmdir()
    assert run(repo, Runner([obj("v1", "ConfigMap")])) == 2
    assert "make test-platform-versions" in capsys.readouterr().err
    (repo / "bin/trivy").unlink()
    assert run(repo, Runner([])) == 2


def test_the_committed_reasons_are_well_formed() -> None:
    data = yaml.safe_load((ROOT / gr.REASONS_FILE).read_text(encoding="utf-8"))
    assert gr.Reasons(data).findings == []
    addons = {path.name for path in (ROOT / pt.ADDONS_DIR).iterdir()}
    named = [
        name
        for section in gr.SECTIONS
        for entry in data[section]
        for name in (gr._list(entry["addon"]) or [entry["addon"]])
    ]
    assert named and set(named) <= addons


def workload(kind: str = "Deployment", owner: str | None = None) -> dict[str, Any]:
    labels = {} if owner is None else {gr.OWNER_LABEL: owner}
    return obj("apps/v1", kind, metadata={"name": "web", "labels": labels})


@pytest.mark.parametrize(
    ("doc", "code"),
    [
        (workload(owner="ops"), 0),
        (workload("CronJob", "ops"), 0),
        (workload("Job"), 0),
        (workload(), 1),
        (workload("StatefulSet", "someone-else"), 1),
    ],
)
def test_a_workload_carries_the_label_of_its_owner(
    repo: Path, capsys: Capture, doc: dict[str, Any], code: int
) -> None:
    assert run(repo, Runner([doc])) == code
    assert ("GR006 platform/addons/demo" in capsys.readouterr().err) is bool(code)


@pytest.mark.parametrize("kind", ["Deployment", "CronJob"])
def test_the_label_on_the_pods_fails(repo: Path, capsys: Capture, kind: str) -> None:
    doc = workload(kind, owner="ops")
    spec = {"template": {"metadata": {"labels": {gr.OWNER_LABEL: "ops"}}}}
    doc["spec"] = {"jobTemplate": {"spec": spec}} if kind == "CronJob" else spec
    assert run(repo, Runner([doc])) == 1
    assert "on the pods restarts them" in capsys.readouterr().err


def test_an_unlabelled_workload_needs_a_reason_that_is_still_true(
    repo: Path, capsys: Capture
) -> None:
    key, reason = "demo: Deployment/web", "the chart has no value for this label"
    owners(repo, **{key: "short"})
    assert run(repo, Runner([workload()])) == 1
    owners(repo, **{key: reason})
    assert run(repo, Runner([workload()])) == 0
    capsys.readouterr()
    assert run(repo, Runner([workload(owner="ops")])) == 1
    assert "nothing needs this exception" in capsys.readouterr().err


def test_an_exception_never_covers_a_wrong_label(repo: Path) -> None:
    owners(repo, **{"demo: Deployment/web": "the chart has no value for this label"})
    assert run(repo, Runner([workload(owner="someone-else")])) == 1


def test_an_add_on_without_an_owner_fails(repo: Path) -> None:
    (repo / gr.OWNERS_FILE).write_text('{"addons": {}}')
    assert run(repo, Runner([workload()])) == 1
