"""Unit tests for the clusters program with R2 buckets (issue 386, A4-A6).

``pulumi/clusters/__main__.py`` is executed from its real path against fake
``pulumi``, ``pulumi_contabo`` and ``pulumi_cloudflare`` modules that record
every declared resource. No provider, network or credential is involved.
"""

from __future__ import annotations

import runpy
import sys
import types
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

CLUSTERS_DIR = Path(__file__).resolve().parents[2] / "pulumi" / "clusters"
ACCOUNT = "fb15399f7f93bedd6ccff4e5b0f27f43"
MAIN_BUCKETS = [
    "backups-etcd",
    "backups-pg",
    "log-archive",
    "backups-copy-locked",
    "backups-pg-locked",
    "pulumi-state-backup",
    "key-escrow",
]
REHEARSAL_BUCKETS = ["backups-etcd-rehearsal", "backups-pg-rehearsal"]
MAIN_LOCKS = {
    "log-archive": {"type": "Age", "max_age_seconds": 34560000},
    "backups-copy-locked": {"type": "Age", "max_age_seconds": 2592000},
    "backups-pg-locked": {"type": "Age", "max_age_seconds": 2592000},
    "key-escrow": {"type": "Indefinite"},
}


@dataclass
class Recorder:
    config: dict[str, Any]
    stack: str
    resources: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)
    exports: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def of(self, kind: str) -> list[tuple[str, dict[str, Any]]]:
        return [(n, k) for t, n, k in self.resources if t == kind]


def _cls(rec: Recorder, kind: str) -> type:
    def __init__(self: Any, name: str, /, **kwargs: Any) -> None:
        rec.resources.append((kind, name, kwargs))
        self.id = f"{name}-id"
        self.ip_configs = [{"v4s": [{"ip": "8.8.8.8"}]}]

    return type(kind, (), {"__init__": __init__})


@dataclass
class FakeOutput:
    """A resolved stand-in for ``pulumi.Output``."""

    value: Any

    @staticmethod
    def all(*values: Any) -> FakeOutput:
        return FakeOutput(list(values))

    def apply(self, func: Any) -> FakeOutput:
        return FakeOutput(func(self.value))


def _modules(rec: Recorder) -> dict[str, types.ModuleType]:
    pulumi = types.ModuleType("pulumi")

    class Config:
        def require(self, key: str) -> Any:
            return rec.config[key]

        require_object = require

        def get_object(self, key: str) -> Any:
            return rec.config.get(key)

        def get_bool(self, key: str) -> Any:
            return rec.config.get(key)

    pulumi.Config = Config  # type: ignore[attr-defined]
    pulumi.ResourceOptions = lambda **kw: kw  # type: ignore[attr-defined]
    pulumi.Output = FakeOutput  # type: ignore[attr-defined]
    pulumi.get_stack = lambda: rec.stack  # type: ignore[attr-defined]
    pulumi.export = rec.exports.__setitem__  # type: ignore[attr-defined]
    pulumi.log = types.SimpleNamespace(warn=rec.warnings.append)  # type: ignore[attr-defined]

    contabo = types.ModuleType("pulumi_contabo")
    contabo.Instance = _cls(rec, "Instance")  # type: ignore[attr-defined]
    contabo.Firewall = _cls(rec, "Firewall")  # type: ignore[attr-defined]

    cloudflare = types.ModuleType("pulumi_cloudflare")
    for kind in ("Provider", "R2Bucket", "R2BucketLifecycle", "R2BucketLock"):
        setattr(cloudflare, kind, _cls(rec, kind))
    return {
        "pulumi": pulumi,
        "pulumi_contabo": contabo,
        "pulumi_cloudflare": cloudflare,
    }


def _config(**overrides: Any) -> dict[str, Any]:
    base = {
        "productId": "V167",
        "region": "EU",
        "nodes": [{"name": "n-1", "importId": "1"}],
        "cloudflareAccountId": ACCOUNT,
    }
    return base | overrides


def _run(
    monkeypatch: pytest.MonkeyPatch, stack: str, config: dict[str, Any] | None = None
) -> Recorder:
    rec = Recorder(config or _config(), stack)
    for name, module in _modules(rec).items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.syspath_prepend(str(CLUSTERS_DIR))
    sys.modules.pop("_r2_layout", None)
    sys.modules.pop("_zero_trust", None)
    runpy.run_path(str(CLUSTERS_DIR / "__main__.py"), run_name="__main__")
    return rec


@pytest.mark.parametrize(
    ("stack", "names"),
    [
        ("prod", MAIN_BUCKETS),
        ("main", MAIN_BUCKETS),
        ("test", REHEARSAL_BUCKETS),
        ("rehearsal", REHEARSAL_BUCKETS),
    ],
)
def test_a4_every_r2_resource_is_protected_and_shaped(
    monkeypatch: pytest.MonkeyPatch, stack: str, names: list[str]
) -> None:
    rec = _run(monkeypatch, stack)
    assert rec.exports["r2Buckets"] == names
    buckets = rec.of("R2Bucket")
    assert [k["name"] for _n, k in buckets] == names
    (_pn, provider_kwargs) = rec.of("Provider")[0]
    for kind in ("R2Bucket", "R2BucketLifecycle"):
        for _name, kwargs in rec.of(kind):
            opts = kwargs["opts"]
            assert opts["protect"] is True
            assert opts["retain_on_delete"] is True
            assert kwargs["account_id"] == ACCOUNT
            assert kwargs["jurisdiction"] == "default"
    assert all(k["location"] == "weur" for _n, k in buckets)
    lifecycles = rec.of("R2BucketLifecycle")
    assert [k["bucket_name"] for _n, k in lifecycles] == names
    for _n, kwargs in lifecycles:
        (rule,) = kwargs["rules"]
        assert rule["abort_multipart_uploads_transition"]["condition"] == {
            "type": "Age",
            "max_age": 604800,
        }
        assert "delete_objects_transition" not in rule
        assert len(kwargs["rules"]) == 1
    assert provider_kwargs == {}


def test_a4_dependencies_and_single_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    rec = _run(monkeypatch, "prod")
    assert len(rec.of("Provider")) == 1
    bucket_ids = {f"r2-{n}-id" for n in MAIN_BUCKETS}
    for _n, kwargs in rec.of("R2BucketLifecycle"):
        (dep,) = kwargs["opts"]["depends_on"]
        assert dep.id in bucket_ids
        assert dep.id == f"r2-{kwargs['bucket_name']}-id"
    for kind in ("R2Bucket", "R2BucketLifecycle"):
        providers = {id(k["opts"]["provider"]) for _n, k in rec.of(kind)}
        assert len(providers) == 1


def test_a4a_no_api_token(monkeypatch: pytest.MonkeyPatch) -> None:
    rec = _run(monkeypatch, "prod")
    assert "api_token" not in rec.of("Provider")[0][1]
    for _t, _n, kwargs in rec.resources:
        assert "api_token" not in kwargs


@pytest.mark.parametrize(("stack", "locks"), [("prod", MAIN_LOCKS), ("test", {})])
def test_a5_only_the_listed_buckets_are_locked(
    monkeypatch: pytest.MonkeyPatch, stack: str, locks: dict[str, Any]
) -> None:
    """S1.5: a locked bucket carries a whole-bucket lock, protect and retain."""
    rec = _run(monkeypatch, stack)
    found = {}
    for name, kwargs in rec.of("R2BucketLock"):
        bucket = kwargs["bucket_name"]
        assert name == f"r2-lock-{bucket}"
        assert (kwargs["account_id"], kwargs["jurisdiction"]) == (ACCOUNT, "default")
        (dependency,) = kwargs["opts"]["depends_on"]
        assert dependency.id == f"r2-{bucket}-id"
        assert kwargs["opts"]["protect"] is True
        assert kwargs["opts"]["retain_on_delete"] is True
        (rule,) = kwargs["rules"]
        assert (rule["id"], rule["enabled"], rule["prefix"]) == (
            "whole-bucket",
            True,
            "",
        )
        found[bucket] = rule["condition"]
    assert found == locks


def test_a6_instances_and_firewall_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    rec = _run(monkeypatch, "prod")
    ((name, kwargs),) = rec.of("Instance")
    assert name == "n-1"
    assert kwargs["opts"]["import_"] == "1"
    assert kwargs["opts"]["protect"] is True
    ((fw_name, fw),) = rec.of("Firewall")
    assert fw_name == "cluster-fw"
    assert fw["name"] == "prod-cluster"
    assert fw["instance_ids"] is None
    assert fw["rules"].value == []
    assert rec.exports["instanceIds"] == ["n-1-id"]
    assert rec.exports["peerIpv4"].value == []


def test_existing_paths_placeholder_and_missing_import(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    nodes = [
        {"name": "p-1", "importId": "REPLACE_WITH_ID"},
        {"name": "new-1", "displayName": "New"},
    ]
    rec = _run(monkeypatch, "test", _config(nodes=nodes))
    assert len(rec.warnings) == 1
    ((name, kwargs),) = rec.of("Instance")
    assert name == "new-1"
    assert kwargs["display_name"] == "New"
    assert kwargs["opts"]["import_"] is None


def test_unknown_stack_declares_no_r2_resource(monkeypatch: pytest.MonkeyPatch) -> None:
    rec = Recorder(_config(), "dev")
    for name, module in _modules(rec).items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.syspath_prepend(str(CLUSTERS_DIR))
    with pytest.raises(ValueError, match="unknown stack"):
        runpy.run_path(str(CLUSTERS_DIR / "__main__.py"), run_name="__main__")
    assert not rec.of("Provider")
    assert not rec.of("R2Bucket")
