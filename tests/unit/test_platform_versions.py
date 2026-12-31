"""Policy-rule tests for scripts/platform_versions.py (cases U-01 to U-36)."""

from __future__ import annotations

import copy
import datetime as dt
import hashlib
import importlib
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
pv = importlib.import_module("platform_versions")

TODAY = dt.date(2026, 12, 17)
CHART_DIGEST = "sha256:" + "a" * 64
IMAGE_DIGEST = "sha256:" + "b" * 64
FIXTURE_CHART = ROOT / "tests/fixtures/platform/charts/fixture-echo"
ADDON = ("addons", "cert-manager")
CHART = (*ADDON, "chart")
IMAGE0 = (*ADDON, "images", 0)
SCHEMA_BASE = (
    "https://raw.githubusercontent.com/yannh/kubernetes-json-schema/"
    "0123456789abcdef0123456789abcdef01234567/"
)
SCHEMA_LOCATION = (
    "https://raw.githubusercontent.com/yannh/kubernetes-json-schema/"
    + "0123456789abcdef0123456789abcdef01234567"
    + "/{{.NormalizedKubernetesVersion}}-standalone{{.StrictSuffix}}/"
    + "{{.ResourceKind}}{{.KindSuffix}}.json"
)


def _never_run(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError("no process may run in a policy test")


def _never_open(_url: str, _timeout: int) -> bytes:
    raise AssertionError("no download may happen in a policy test")


def deps(today: dt.date = TODAY) -> Any:
    return pv.Deps(lambda: today, _never_run, _never_open)


def tools_block() -> dict[str, Any]:
    return {
        "helm": {
            "version": "3.19.0",
            "released": dt.date(2026, 9, 1),
            "adopted": dt.date(2026, 10, 1),
            "sha256": {"linux-amd64": "a" * 64, "linux-arm64": "b" * 64},
        },
        "kubeconform": {
            "version": "0.7.0",
            "released": dt.date(2026, 9, 1),
            "adopted": dt.date(2026, 10, 1),
            "kubernetes_version": "1.33.0",
            "schema_location": SCHEMA_LOCATION,
            "sha256": {"linux-amd64": "c" * 64, "linux-arm64": "d" * 64},
        },
        "helm-unittest": {
            "version": "1.3.0",
            "released": dt.date(2026, 11, 27),
            "adopted": dt.date(2026, 12, 14),
            "sha256": {"linux-amd64": "e" * 64, "linux-arm64": "f" * 64},
        },
        "kubectl": _tool("1.33.5"),
        "k3d": {
            **_tool("5.9.0"),
            "node_image": node_image("rancher/k3s", "v1.33.4-k3s1"),
        },
        "kind": {
            **_tool("0.33.0"),
            "node_image": node_image("kindest/node", "v1.33.4"),
        },
    }


def _tool(version: str) -> dict[str, Any]:
    return {
        "version": version,
        "released": dt.date(2026, 9, 1),
        "adopted": dt.date(2026, 10, 1),
        "sha256": {"linux-amd64": "e" * 64, "linux-arm64": "f" * 64},
    }


def node_image(name: str, tag: str) -> dict[str, Any]:
    return {
        "name": name,
        "tag": tag,
        "digest": "sha256:" + "9" * 64,
        "released": dt.date(2026, 9, 1),
        "adopted": dt.date(2026, 10, 1),
    }


def addon_block() -> dict[str, Any]:
    return {
        "chart": {
            "name": "cert-manager",
            "source": "helm",
            "repository": "https://charts.jetstack.io",
            "version": "v1.16.1",
            "digest": CHART_DIGEST,
        },
        "released": dt.date(2026, 9, 1),
        "adopted": dt.date(2026, 10, 1),
        "images": [
            {
                "name": "quay.io/jetstack/cert-manager-controller",
                "tag": "v1.16.1",
                "digest": IMAGE_DIGEST,
            }
        ],
    }


def real_doc() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "tools": tools_block(),
        "addons": {"cert-manager": addon_block()},
    }


def fixture_doc() -> dict[str, Any]:
    entry = addon_block()
    entry["fixture"] = True
    return {"schema_version": 1, "addons": {"cert-manager": entry}}


def _walk(data: Any, path: tuple[Any, ...]) -> Any:
    for part in path:
        data = data[part]
    return data


def edit(data: Any, path: tuple[Any, ...], value: Any) -> None:
    _walk(data, path[:-1])[path[-1]] = value


def drop(data: Any, path: tuple[Any, ...]) -> None:
    del _walk(data, path[:-1])[path[-1]]


def write_yaml(path: Path, data: Any) -> Path:
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def run_data(
    tmp_path: Path,
    data: Any,
    *,
    fixture: bool = False,
    today: dt.date = TODAY,
    base_data: Any = None,
) -> list[Any]:
    pins = write_yaml(tmp_path / "pins.yaml", data)
    base = None
    if base_data is not None:
        base = str(write_yaml(tmp_path / "base.yaml", base_data))
    return pv.run_check(
        pins, root=tmp_path, deps=deps(today), base=base, fixture_mode=fixture
    )


def rules_of(findings: list[Any]) -> list[str]:
    return sorted({item.rule for item in findings})


def run_edit(
    tmp_path: Path, path: tuple[Any, ...], value: Any, **kwargs: Any
) -> list[str]:
    data = real_doc()
    edit(data, path, value)
    return rules_of(run_data(tmp_path, data, **kwargs))


def run_drop(tmp_path: Path, path: tuple[Any, ...], **kwargs: Any) -> list[str]:
    data = real_doc()
    drop(data, path)
    return rules_of(run_data(tmp_path, data, **kwargs))


def local_only_doc(tmp_path: Path) -> dict[str, Any]:
    """A fixture-mode pin whose local chart has no upstream (upstream: false)."""
    chart_dir = tmp_path / "chart"
    chart_dir.mkdir()
    (chart_dir / "Chart.yaml").write_text("name: x\n", encoding="utf-8")
    data = fixture_doc()
    data["addons"]["cert-manager"]["chart"] = {
        "name": "x",
        "source": "local",
        "path": "chart",
        "version": "0.1.0",
        "upstream": False,
        "digest": pv._tree_digest(chart_dir),
    }
    return data


def test_upstream_false_is_allowed_for_a_local_chart(tmp_path: Path) -> None:
    data = local_only_doc(tmp_path)
    assert run_data(tmp_path, data, fixture=True) == []


@pytest.mark.parametrize("value", [True, "false", 0])
def test_upstream_other_than_false_is_pv001(tmp_path: Path, value: Any) -> None:
    data = local_only_doc(tmp_path)
    data["addons"]["cert-manager"]["chart"]["upstream"] = value
    assert "PV001" in rules_of(run_data(tmp_path, data, fixture=True))


def test_upstream_false_with_a_remote_chart_is_pv001(tmp_path: Path) -> None:
    data = fixture_doc()
    data["addons"]["cert-manager"]["chart"]["upstream"] = False
    assert rules_of(run_data(tmp_path, data, fixture=True)) == ["PV001"]


def test_baseline_documents_pass(tmp_path: Path) -> None:
    assert run_data(tmp_path, real_doc()) == []
    assert run_data(tmp_path, fixture_doc(), fixture=True) == []


@pytest.mark.parametrize(
    "version",
    [
        "latest",
        "v1",
        "1.x",
        "1.2",
        "^1.2.3",
        "~1.2.3",
        ">=1.0.0",
        "1.2.3 - 1.3.0",
        "1.2.3 || 1.4.0",
        "1.2.*",
        "1.2.3-rc.1",
        "1.2.3+abc",
        "1.02.3",
        1.2,
        None,
    ],
)
def test_u01_to_u06_inexact_chart_versions_fail_pv003(
    tmp_path: Path, version: Any
) -> None:
    assert run_edit(tmp_path, (*CHART, "version"), version) == ["PV003"]


@pytest.mark.parametrize("version", ["v1.16.1", "0.1.0", "10.20.30"])
def test_u07_exact_chart_versions_pass(tmp_path: Path, version: str) -> None:
    assert run_edit(tmp_path, (*CHART, "version"), version) == []


@pytest.mark.parametrize(
    "tag", ["latest", "stable", "main", "master", "edge", "nightly", "dev", "LATEST"]
)
def test_u08_floating_image_tags_fail_pv004(tmp_path: Path, tag: str) -> None:
    assert run_edit(tmp_path, (*IMAGE0, "tag"), tag) == ["PV004"]


@pytest.mark.parametrize(
    "tag",
    [
        "v1",
        "1.x",
        "1.2",
        "",
        1.2,
        None,
        "1.2.3 ",
        # PostgreSQL: the minor release moves with every new build.
        "19.0-minimal-trixie",
        "19-202612070809-minimal-trixie",
        "19.0-2026120708-minimal-trixie",
    ],
)
def test_u09_inexact_image_tags_fail_pv004(tmp_path: Path, tag: Any) -> None:
    assert run_edit(tmp_path, (*IMAGE0, "tag"), tag) == ["PV004"]


@pytest.mark.parametrize(
    "tag",
    [
        "1.2.3-alpine",
        "v2.10.0-debian-12-r3",
        "0.0.1",
        "19.0-202612070809-minimal-trixie",
    ],
)
def test_u10_exact_image_tags_pass(tmp_path: Path, tag: str) -> None:
    assert run_edit(tmp_path, (*IMAGE0, "tag"), tag) == []


@pytest.mark.parametrize("owner", [CHART, IMAGE0])
def test_u11_u12_missing_digest_fails_pv005(
    tmp_path: Path, owner: tuple[Any, ...]
) -> None:
    assert run_drop(tmp_path, (*owner, "digest")) == ["PV005"]


@pytest.mark.parametrize(
    "digest",
    [
        "sha256:" + "A" * 64,
        "sha256:" + "a" * 63,
        "sha256:" + "a" * 65,
        "abc1234",
        "sha256:",
        "sha512:" + "a" * 128,
        "a" * 64,
        "sha256:" + "g" * 64,
        12345,
        None,
    ],
)
@pytest.mark.parametrize("owner", [CHART, IMAGE0])
def test_u13_to_u15_malformed_digest_fails_pv005(
    tmp_path: Path, owner: tuple[Any, ...], digest: Any
) -> None:
    assert run_edit(tmp_path, (*owner, "digest"), digest) == ["PV005"]


def _dates(data: Any, released: Any, adopted: Any) -> None:
    edit(data, (*ADDON, "released"), released)
    edit(data, (*ADDON, "adopted"), adopted)


@pytest.mark.parametrize(
    ("released", "adopted", "expected"),
    [
        (dt.date(2026, 11, 20), dt.date(2026, 12, 3), ["PV007"]),
        (dt.date(2026, 11, 20), dt.date(2026, 12, 4), []),
        (dt.date(2026, 11, 20), dt.date(2026, 12, 5), []),
        (dt.date(2026, 12, 3), dt.date(2026, 12, 17), []),
        (dt.date(2026, 11, 20), dt.date(2026, 12, 18), ["PV006"]),
        (dt.date(2026, 12, 18), dt.date(2026, 11, 20), ["PV006"]),
        (dt.date(2026, 12, 17), dt.date(2026, 12, 17), ["PV007"]),
        (dt.date(2999, 1, 1), dt.date(2999, 1, 2), ["PV006"]),
    ],
)
def test_u16_to_u21_age_and_date_ordering(
    tmp_path: Path, released: dt.date, adopted: dt.date, expected: list[str]
) -> None:
    data = real_doc()
    _dates(data, released, adopted)
    assert rules_of(run_data(tmp_path, data)) == expected


def test_u19_future_adoption_follows_the_injected_clock(tmp_path: Path) -> None:
    data = real_doc()
    _dates(data, dt.date(2026, 11, 20), dt.date(2026, 12, 18))
    assert rules_of(run_data(tmp_path, data, today=dt.date(2026, 12, 18))) == []
    assert rules_of(run_data(tmp_path, data, today=dt.date(2026, 12, 17))) == ["PV006"]


@pytest.mark.parametrize(
    "bad",
    [dt.datetime(2026, 11, 2, 10, 30), "11/02/2026", "2026-11-02", 20261102, True],
)
@pytest.mark.parametrize("field", ["released", "adopted"])
def test_u22_non_date_values_fail_pv006(tmp_path: Path, field: str, bad: Any) -> None:
    assert run_edit(tmp_path, (*ADDON, field), bad) == ["PV006"]


@pytest.mark.parametrize(
    "path",
    [
        (*CHART, "name"),
        (*CHART, "source"),
        (*CHART, "version"),
        (*IMAGE0, "name"),
        (*IMAGE0, "tag"),
        (*ADDON, "released"),
        (*ADDON, "adopted"),
        (*ADDON, "chart"),
        (*ADDON, "images"),
    ],
)
def test_u23_missing_required_field_fails_pv001_only(
    tmp_path: Path, path: tuple[Any, ...]
) -> None:
    assert run_drop(tmp_path, path) == ["PV001"]


def test_u23_missing_top_level_keys_fail_pv001(tmp_path: Path) -> None:
    for key in ("schema_version", "addons", "tools"):
        assert run_drop(tmp_path, (key,)) == ["PV001"]
    assert run_data(tmp_path, {"schema_version": 1, "addons": {}}, fixture=True) == []


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("surprise",), 1),
        ((*ADDON, "surprise"), 1),
        ((*CHART, "surprise"), 1),
        ((*IMAGE0, "surprise"), 1),
        (("tools", "surprise"), {}),
        (("tools", "helm", "surprise"), 1),
        (("schema_version",), 2),
        (("schema_version",), True),
        (("schema_version",), "1"),
        (("addons",), []),
        (("addons",), None),
        (("tools",), []),
        (("tools", "helm"), "3.19.0"),
        ((*ADDON,), "not-a-mapping"),
        ((*ADDON, "chart"), "not-a-mapping"),
        ((*ADDON, "images"), "not-a-list"),
        ((*ADDON, "images"), ["not-a-mapping"]),
        ((*CHART, "name"), 7),
        ((*CHART, "source"), 7),
        ((*CHART, "source"), "git"),
        ((*ADDON, "fixture"), "yes"),
        (("tools", "helm", "sha256"), "abc"),
    ],
)
def test_u24_schema_violations_fail_pv001(
    tmp_path: Path, path: tuple[Any, ...], value: Any
) -> None:
    assert "PV001" in run_edit(tmp_path, path, value)


def test_u24_unknown_key_is_the_only_finding(tmp_path: Path) -> None:
    assert run_edit(tmp_path, (*ADDON, "surprise"), 1) == ["PV001"]
    assert run_edit(tmp_path, ("schema_version",), 2) == ["PV001"]
    assert run_edit(tmp_path, ("addons",), []) == ["PV001"]
    assert run_edit(tmp_path, (*ADDON,), "not-a-mapping") == ["PV001"]


@pytest.mark.parametrize("document", [[], None, "text", 5])
def test_u24_non_mapping_document_fails_pv001(tmp_path: Path, document: Any) -> None:
    assert rules_of(run_data(tmp_path, document)) == ["PV001"]


@pytest.mark.parametrize(
    ("source", "missing"),
    [("local", "path"), ("helm", "repository"), ("oci", "repository")],
)
def test_u24_source_specific_required_keys(
    tmp_path: Path, source: str, missing: str
) -> None:
    data = real_doc()
    chart = _walk(data, CHART)
    chart["source"] = source
    chart.pop(missing, None)
    findings = run_data(tmp_path, data)
    assert rules_of(findings) == ["PV001"]
    assert findings[0].path.endswith(missing)


def test_u25_duplicate_add_on_key_fails_pv011(tmp_path: Path) -> None:
    text = yaml.safe_dump(real_doc(), sort_keys=False)
    entry = text.split("addons:\n", 1)[1]
    pins = tmp_path / "pins.yaml"
    pins.write_text(text + entry, encoding="utf-8")
    found = pv.run_check(pins, root=tmp_path, deps=deps())
    assert rules_of(found) == ["PV011"]
    assert found[0].file == str(pins)


def test_u26_duplicate_image_name_fails_pv011(tmp_path: Path) -> None:
    data = real_doc()
    images = _walk(data, (*ADDON, "images"))
    images.append(copy.deepcopy(images[0]))
    assert rules_of(run_data(tmp_path, data)) == ["PV011"]


POSTGRES = {
    "name": "ghcr.io/cloudnative-pg/postgresql",
    "tag": "19.0-202612070809-trixie",
    "digest": IMAGE_DIGEST,
}
OTHER_DIGEST = "sha256:" + "d" * 64


@pytest.mark.parametrize(
    ("tag", "digest", "rules"),
    [
        ("18.7-202612070809-trixie", OTHER_DIGEST, []),
        ("18.7-202612070809-trixie", IMAGE_DIGEST, ["PV011"]),
        ("19.1-202612070809-trixie", OTHER_DIGEST, ["PV011"]),
    ],
)
def test_postgresql_has_one_pin_per_major_version(
    tmp_path: Path, tag: str, digest: str, rules: list[str]
) -> None:
    """An upgrade and a restore of a time before it need both versions."""
    data = real_doc()
    second = {**POSTGRES, "tag": tag, "digest": digest}
    _walk(data, ADDON)["images"] = [POSTGRES, second]
    assert rules_of(run_data(tmp_path, data)) == rules


def test_the_pin_table_shows_both_major_versions() -> None:
    old = {**POSTGRES, "tag": "18.7-202612070809-trixie", "digest": OTHER_DIGEST}
    flat = pv._flatten_addon({"images": [POSTGRES, old]})
    assert flat["image ghcr.io/cloudnative-pg/postgresql 19 digest"] == IMAGE_DIGEST
    assert flat["image ghcr.io/cloudnative-pg/postgresql 18 digest"] == OTHER_DIGEST


@pytest.mark.parametrize(
    ("digest", "rules"), [(IMAGE_DIGEST, ["PV009"]), (OTHER_DIGEST, [])]
)
def test_a_new_major_version_needs_a_new_digest(
    tmp_path: Path, digest: str, rules: list[str]
) -> None:
    base = real_doc()
    _walk(base, ADDON)["images"] = [POSTGRES]
    head = copy.deepcopy(base)
    new = {**POSTGRES, "tag": "20.1-202712070809-trixie", "digest": digest}
    _walk(head, ADDON)["images"] = [new]
    assert rules_of(run_data(tmp_path, head, base_data=base)) == rules


@pytest.mark.parametrize("key", ["Cert_Manager", "x" * 64, "-bad", "bad-", "", 7])
def test_u27_invalid_add_on_keys_fail_pv002(tmp_path: Path, key: Any) -> None:
    data = real_doc()
    data["addons"] = {key: addon_block()}
    assert rules_of(run_data(tmp_path, data)) == ["PV002"]


@pytest.mark.parametrize("key", ["a", "cert-manager", "x" * 63, "a1-b2"])
def test_u27_valid_add_on_keys_pass(tmp_path: Path, key: str) -> None:
    data = real_doc()
    data["addons"] = {key: addon_block()}
    assert run_data(tmp_path, data) == []


def test_u28_fixture_marker_rules(tmp_path: Path) -> None:
    assert run_edit(tmp_path, (*ADDON, "fixture"), True) == ["PV010"]
    data = fixture_doc()
    drop(data, (*ADDON, "fixture"))
    assert rules_of(run_data(tmp_path, data, fixture=True)) == ["PV010"]
    data = fixture_doc()
    edit(data, (*ADDON, "fixture"), False)
    assert rules_of(run_data(tmp_path, data, fixture=True)) == ["PV010"]


def _local_doc(path: str, digest: str = CHART_DIGEST) -> dict[str, Any]:
    data = fixture_doc()
    chart = _walk(data, CHART)
    chart.pop("repository")
    chart.update({"source": "local", "path": path, "digest": digest})
    return data


@pytest.mark.parametrize(
    "path", ["../x", "/etc", "missing-dir", "", "a/../../outside", "pins.yaml"]
)
def test_u29_bad_local_paths_fail_pv010(tmp_path: Path, path: str) -> None:
    (tmp_path / "pins.yaml").write_text("x: 1\n", encoding="utf-8")
    assert rules_of(run_data(tmp_path, _local_doc(path), fixture=True)) == ["PV010"]


def _copy_chart(tmp_path: Path) -> Path:
    target = tmp_path / "charts" / "fixture-echo"
    shutil.copytree(FIXTURE_CHART, target)
    return target


def test_u30_local_digest_matches_and_detects_a_one_byte_change(
    tmp_path: Path,
) -> None:
    chart = _copy_chart(tmp_path)
    digest = pv._tree_digest(chart)
    data = _local_doc("charts/fixture-echo", digest)
    assert run_data(tmp_path, data, fixture=True) == []
    template = chart / "templates" / "service.yaml"
    template.write_bytes(template.read_bytes() + b"#")
    found = run_data(tmp_path, data, fixture=True)
    assert rules_of(found) == ["PV008"]
    assert digest not in found[0].message.split("expected")[0]


def test_u30_malformed_local_digest_is_pv005_only(tmp_path: Path) -> None:
    _copy_chart(tmp_path)
    data = _local_doc("charts/fixture-echo", "sha256:xyz")
    assert rules_of(run_data(tmp_path, data, fixture=True)) == ["PV005"]


def test_tree_digest_algorithm_is_stable(tmp_path: Path) -> None:
    chart = _copy_chart(tmp_path)
    digest = pv._tree_digest(chart)
    lines = "".join(
        f"{item.relative_to(chart).as_posix()}\0"
        f"{hashlib.sha256(item.read_bytes()).hexdigest()}\n"
        for item in sorted(chart.rglob("*"))
        if item.is_file()
    )
    assert digest == "sha256:" + hashlib.sha256(lines.encode()).hexdigest()
    (chart / "templates" / "extra.yaml").write_text("a: 1\n", encoding="utf-8")
    assert pv._tree_digest(chart) != digest


@pytest.mark.parametrize("name", ["__pycache__", ".DS_Store"])
def test_tree_digest_refuses_what_tools_leave(tmp_path: Path, name: str) -> None:
    """Neither a digest that CI cannot repeat nor a file that nobody checks."""
    chart = _copy_chart(tmp_path)
    nested = chart / "templates" / "nested" / name
    nested.mkdir(parents=True)
    with pytest.raises(pv.UsageError, match="must not be in a pinned chart"):
        pv._tree_digest(chart)


def test_tree_digest_includes_packaged_subcharts(tmp_path: Path) -> None:
    chart = _copy_chart(tmp_path)
    digest = pv._tree_digest(chart)
    (chart / "charts").mkdir()
    package = chart / "charts" / "dep.tgz"
    package.write_bytes(b"first")
    first = pv._tree_digest(chart)
    package.write_bytes(b"second")
    second = pv._tree_digest(chart)
    assert len({digest, first, second}) == 3


def test_committed_fixture_chart_digest_matches_the_fixture_pins() -> None:
    pins = yaml.safe_load((ROOT / "tests/fixtures/platform/versions.yaml").read_text())
    chart = pins["addons"]["fixture-echo"]["chart"]
    assert chart["digest"] == pv._tree_digest(ROOT / chart["path"])


def test_tree_digest_rejects_symlinks(tmp_path: Path) -> None:
    chart = _copy_chart(tmp_path)
    (chart / "link").symlink_to(chart / "Chart.yaml")
    with pytest.raises(pv.UsageError, match="symlinks"):
        pv._tree_digest(chart)


def _bumped(data: Any, **changes: Any) -> Any:
    head = copy.deepcopy(data)
    addon = _walk(head, ADDON)
    for dotted, value in changes.items():
        parts = dotted.split("__")
        target = addon
        for part in parts[:-1]:
            target = target[int(part) if part.isdigit() else part]
        target[parts[-1]] = value
    return head


@pytest.mark.parametrize(
    "changes",
    [
        {"chart__version": "v1.17.0"},
        {"chart__version": "v1.17.0", "chart__digest": "sha256:" + "c" * 64},
        {
            "chart__version": "v1.17.0",
            "chart__digest": "sha256:" + "c" * 64,
            "released": dt.date(2026, 9, 5),
        },
        {"images__0__tag": "v1.17.0"},
    ],
)
def test_u31_bump_without_matching_pin_changes_fails_pv009(
    tmp_path: Path, changes: dict[str, Any]
) -> None:
    base = real_doc()
    head = _bumped(base, **changes)
    assert rules_of(run_data(tmp_path, head, base_data=base)) == ["PV009"]


def test_u31_complete_bump_passes(tmp_path: Path) -> None:
    base = real_doc()
    head = _bumped(
        base,
        chart__version="v1.17.0",
        chart__digest="sha256:" + "c" * 64,
        released=dt.date(2026, 10, 10),
        adopted=dt.date(2026, 11, 20),
        images__0__tag="v1.17.0",
        images__0__digest="sha256:" + "d" * 64,
    )
    assert run_data(tmp_path, head, base_data=base) == []


def test_u31_unchanged_pins_do_not_fail_pv009(tmp_path: Path) -> None:
    base = real_doc()
    assert run_data(tmp_path, copy.deepcopy(base), base_data=base) == []


def test_u32_absent_new_and_removed_add_ons_are_not_pv009(tmp_path: Path) -> None:
    head = real_doc()
    pins = write_yaml(tmp_path / "pins.yaml", head)
    absent = str(tmp_path / "nope.yaml")
    found = pv.run_check(pins, root=tmp_path, deps=deps(), base=absent)
    assert found == []
    other = real_doc()
    other["addons"] = {"other": addon_block()}
    assert run_data(tmp_path, head, base_data=other) == []
    assert run_data(tmp_path, {**head, "addons": {}}, base_data=head) == []
    weird = real_doc()
    weird["addons"] = {"cert-manager": "not-a-mapping"}
    assert run_data(tmp_path, head, base_data=weird) == []
    assert run_data(tmp_path, head, base_data=["not", "a", "mapping"]) == []


def test_u32_duplicate_key_in_base_is_a_usage_error(tmp_path: Path) -> None:
    pins = write_yaml(tmp_path / "pins.yaml", real_doc())
    base = tmp_path / "base.yaml"
    base.write_text("a: 1\na: 2\n", encoding="utf-8")
    with pytest.raises(pv.UsageError, match="duplicate key"):
        pv.run_check(pins, root=tmp_path, deps=deps(), base=str(base))


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("tools", "helm", "version"), "latest"),
        (("tools", "helm", "version"), "4.0.0"),
        (("tools", "helm", "version"), "3.x"),
        (("tools", "helm", "version"), 3.19),
        (("tools", "kubeconform", "version"), "latest"),
        (("tools", "helm-unittest", "version"), "latest"),
        (("tools", "helm-unittest", "sha256", "linux-arm64"), "F" * 64),
        (("tools", "helm", "sha256", "linux-arm64"), "A" * 64),
        (("tools", "helm", "sha256", "linux-arm64"), "a" * 63),
        (("tools", "helm", "sha256", "linux-arm64"), 7),
        (("tools", "helm", "sha256", "linux-s390x"), "a" * 64),
        (("tools", "kubeconform", "kubernetes_version"), "1.x"),
        (("tools", "kubeconform", "kubernetes_version"), 1.33),
        (
            ("tools", "kubeconform", "schema_location"),
            "https://raw.githubusercontent.com/yannh/kubernetes-json-schema/"
            "master/{{.ResourceKind}}.json",
        ),
        (("tools", "kubeconform", "schema_location"), "http://example.com/x"),
        (("tools", "kubeconform", "schema_location"), SCHEMA_BASE + "../x/y.json"),
        (("tools", "kubeconform", "schema_location"), SCHEMA_BASE + "a/../b.json"),
        (("tools", "kubeconform", "schema_location"), SCHEMA_BASE + "a/.."),
        (("tools", "kubeconform", "schema_location"), SCHEMA_BASE + "x.json?a=1"),
        (("tools", "kubeconform", "schema_location"), SCHEMA_BASE + "a%2e%2e/x"),
        (("tools", "kubeconform", "schema_location"), SCHEMA_BASE + "a b.json"),
        (("tools", "kubeconform", "schema_location"), SCHEMA_BASE + "x@host.json"),
        (("tools", "kubeconform", "schema_location"), SCHEMA_BASE),
        (("tools", "kubeconform", "schema_location"), 7),
        (("tools", "kubeconform", "fallback_schema_location"), 7),
        (
            ("tools", "kubeconform", "fallback_schema_location"),
            "https://raw.githubusercontent.com/yannh/kubernetes-json-schema/"
            "master/{{.ResourceKind}}.json",
        ),
        (
            ("tools", "kubeconform", "fallback_schema_location"),
            SCHEMA_BASE + "../x/y.json",
        ),
    ],
)
def test_u33_tool_pin_violations_fail_pv030(
    tmp_path: Path, path: tuple[Any, ...], value: Any
) -> None:
    assert run_edit(tmp_path, path, value) == ["PV030"]


def test_schema_location_allows_template_suffixes_and_dotted_names(
    tmp_path: Path,
) -> None:
    path = ("tools", "kubeconform", "schema_location")
    assert run_edit(tmp_path, path, SCHEMA_BASE + "a..b/{{.ResourceKind}}.json") == []


def test_fallback_schema_location_is_optional_and_commit_pinned(
    tmp_path: Path,
) -> None:
    path = ("tools", "kubeconform", "fallback_schema_location")
    fallback = SCHEMA_BASE + "{{.NormalizedKubernetesVersion}}/{{.ResourceKind}}.json"
    assert run_edit(tmp_path, path, fallback) == []
    assert run_edit(
        tmp_path, ("tools", "helm", "fallback_schema_location"), fallback
    ) == ["PV001"]


def test_u33_missing_arch_checksum_fails_pv030(tmp_path: Path) -> None:
    data = real_doc()
    drop(data, ("tools", "helm", "sha256", "linux-arm64"))
    assert rules_of(run_data(tmp_path, data)) == ["PV030"]


def test_helm_unittest_pin_is_accepted(tmp_path: Path) -> None:
    assert "helm-unittest" in pv.TOOL_NAMES
    assert run_data(tmp_path, real_doc()) == []


def test_helm_unittest_has_no_major_version_rule(tmp_path: Path) -> None:
    assert run_edit(tmp_path, ("tools", "helm-unittest", "version"), "4.0.0") == []


def test_helm_unittest_missing_block_is_pv001(tmp_path: Path) -> None:
    assert run_drop(tmp_path, ("tools", "helm-unittest")) == ["PV001"]


def test_helm_unittest_missing_arch_checksum_fails_pv030(tmp_path: Path) -> None:
    data = real_doc()
    drop(data, ("tools", "helm-unittest", "sha256", "linux-arm64"))
    assert rules_of(run_data(tmp_path, data)) == ["PV030"]


def test_u33_missing_checksum_map_is_pv001(tmp_path: Path) -> None:
    assert run_drop(tmp_path, ("tools", "helm", "sha256")) == ["PV001"]


K3D_NODE = ("tools", "k3d", "node_image")
KIND_NODE = ("tools", "kind", "node_image")


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("tools", "kubectl", "version"), "latest"),
        (("tools", "k3d", "version"), "5.9"),
        (("tools", "kind", "sha256", "linux-arm64"), "F" * 64),
        ((*K3D_NODE, "tag"), "latest"),
        ((*K3D_NODE, "tag"), "Stable"),
        ((*K3D_NODE, "tag"), "v1.33"),
        ((*K3D_NODE, "tag"), "v2.33.4"),
        ((*K3D_NODE, "tag"), "v1.33.4-"),
        ((*K3D_NODE, "tag"), 1.33),
        ((*K3D_NODE, "tag"), "v1.34.13-k3s1"),
        ((*KIND_NODE, "tag"), "v1.32.0"),
        ((*K3D_NODE, "digest"), "sha256:" + "A" * 64),
        ((*KIND_NODE, "digest"), "sha256:" + "a" * 63),
        ((*KIND_NODE, "digest"), 7),
    ],
)
def test_cluster_tool_and_node_image_violations_fail_pv030(
    tmp_path: Path, path: tuple[Any, ...], value: Any
) -> None:
    assert run_edit(tmp_path, path, value) == ["PV030"]


def test_node_image_minor_mismatch_names_both_minors(tmp_path: Path) -> None:
    data = real_doc()
    edit(data, (*K3D_NODE, "tag"), "v1.34.13-k3s1")
    found = run_data(tmp_path, data)
    assert [item.path for item in found] == ["tools.k3d.node_image.tag"]
    assert "1.34" in found[0].message and "1.33" in found[0].message


def test_floating_and_inexact_node_tags_have_distinct_messages(
    tmp_path: Path,
) -> None:
    data = real_doc()
    edit(data, (*K3D_NODE, "tag"), "latest")
    assert "floating" in run_data(tmp_path, data)[0].message
    edit(data, (*K3D_NODE, "tag"), "v1.33")
    assert "not an exact" in run_data(tmp_path, data)[0].message


@pytest.mark.parametrize("tag", ["v1.33.4", "1.33.4", "v1.33.4-k3s1", "v1.33.10"])
def test_exact_node_image_tags_on_the_kubeconform_minor_pass(
    tmp_path: Path, tag: str
) -> None:
    assert run_edit(tmp_path, (*K3D_NODE, "tag"), tag) == []


def test_node_image_minor_is_not_compared_to_an_invalid_kubernetes_version(
    tmp_path: Path,
) -> None:
    data = real_doc()
    edit(data, ("tools", "kubeconform", "kubernetes_version"), "1.x")
    edit(data, (*K3D_NODE, "tag"), "v1.34.13-k3s1")
    found = run_data(tmp_path, data)
    assert [item.path for item in found] == ["tools.kubeconform.kubernetes_version"]


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (K3D_NODE, "rancher/k3s:v1.33.4-k3s1"),
        ((*K3D_NODE, "surprise"), 1),
        ((*KIND_NODE, "name"), 7),
        (("tools", "helm", "node_image"), node_image("rancher/k3s", "latest")),
        (("tools", "kubectl", "node_image"), node_image("kindest/node", "v1.33.4")),
    ],
)
def test_node_image_schema_violations_fail_pv001(
    tmp_path: Path, path: tuple[Any, ...], value: Any
) -> None:
    assert run_edit(tmp_path, path, value) == ["PV001"]


@pytest.mark.parametrize(
    "path",
    [
        K3D_NODE,
        KIND_NODE,
        (*K3D_NODE, "name"),
        (*K3D_NODE, "tag"),
        (*KIND_NODE, "digest"),
        (*KIND_NODE, "released"),
        (*KIND_NODE, "adopted"),
        ("tools", "kubectl"),
        ("tools", "kind"),
    ],
)
def test_missing_cluster_tool_fields_fail_pv001_only(
    tmp_path: Path, path: tuple[Any, ...]
) -> None:
    assert run_drop(tmp_path, path) == ["PV001"]


def test_node_image_dates_use_the_shared_rules(tmp_path: Path) -> None:
    data = real_doc()
    edit(data, (*KIND_NODE, "adopted"), dt.date(2026, 9, 14))
    found = run_data(tmp_path, data)
    assert rules_of(found) == ["PV007"]
    assert found[0].path == "tools.kind.node_image.adopted"
    edit(data, (*KIND_NODE, "adopted"), dt.date(2999, 1, 1))
    assert rules_of(run_data(tmp_path, data)) == ["PV006"]
    edit(data, (*KIND_NODE, "adopted"), "2026-10-01x")
    assert rules_of(run_data(tmp_path, data)) == ["PV006"]
    edit(data, (*KIND_NODE, "adopted"), dt.date(2026, 10, 1))
    edit(data, (*KIND_NODE, "released"), dt.date(2026, 10, 2))
    assert rules_of(run_data(tmp_path, data)) == ["PV006"]


def test_committed_real_pins_pass_with_the_committed_renovate_config() -> None:
    found = pv.run_check(
        ROOT / "platform/versions.yaml",
        root=ROOT,
        deps=deps(dt.date(2026, 12, 31)),
        renovate_config=str(ROOT / ".github/renovate.json"),
    )
    assert found == []


def test_tool_age_and_dates_use_the_shared_rules(tmp_path: Path) -> None:
    data = real_doc()
    edit(data, ("tools", "helm", "adopted"), dt.date(2026, 9, 10))
    assert rules_of(run_data(tmp_path, data)) == ["PV007"]
    edit(data, ("tools", "helm", "adopted"), dt.date(2999, 1, 1))
    assert rules_of(run_data(tmp_path, data)) == ["PV006"]


@pytest.mark.parametrize(
    "text",
    [
        "a: &x 1\nb: 2\n",
        "a: &x 1\nb: *x\n",
        "a: &x [1]\nb: *x\n",
        "a: !!str &x 1\n",
        "a: *x\n",
    ],
)
def test_yaml_anchors_and_aliases_are_pv001(tmp_path: Path, text: str) -> None:
    pins = tmp_path / "pins.yaml"
    pins.write_text(text, encoding="utf-8")
    found = pv.run_check(pins, root=tmp_path, deps=deps())
    assert rules_of(found) == ["PV001"]
    assert "anchors and aliases" in found[0].message and "line 1" in found[0].message
    good = write_yaml(tmp_path / "good.yaml", real_doc())
    with pytest.raises(pv.UsageError, match="anchors and aliases"):
        pv.run_check(good, root=tmp_path, deps=deps(), base=str(pins))


@pytest.mark.parametrize(
    "text", ["? [a, b]\n: 1\n", "? {a: 1}\n: 2\n", "x:\n  ? [a]\n  : 1\n"]
)
def test_non_scalar_mapping_keys_are_pv001(tmp_path: Path, text: str) -> None:
    pins = tmp_path / "pins.yaml"
    pins.write_text(text, encoding="utf-8")
    found = pv.run_check(pins, root=tmp_path, deps=deps())
    assert rules_of(found) == ["PV001"]
    assert "non-scalar mapping key" in found[0].message


def test_u35_empty_add_ons_with_valid_tools_pass(tmp_path: Path) -> None:
    data = real_doc()
    data["addons"] = {}
    assert run_data(tmp_path, data) == []


def test_u36_main_exit_codes_for_bad_input(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    syntax = tmp_path / "syntax.yaml"
    syntax.write_text("a: [unclosed\n", encoding="utf-8")
    big = tmp_path / "big.yaml"
    big.write_bytes(b"#" * (pv.MAX_YAML_BYTES + 1))
    for pins in (syntax, big, tmp_path / "missing.yaml"):
        argv = ["check", "--pins", str(pins), "--repo-root", str(tmp_path)]
        assert pv.main(argv, clock=lambda: TODAY) == 2
    assert capsys.readouterr().err.count("error:") == 3


def test_check_exit_codes_and_finding_line_format(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    good = write_yaml(tmp_path / "good.yaml", real_doc())
    argv = ["check", "--pins", str(good), "--repo-root", str(tmp_path)]
    assert pv.main(argv, clock=lambda: TODAY) == 0
    bad_data = real_doc()
    edit(bad_data, (*CHART, "version"), "latest")
    bad = write_yaml(tmp_path / "bad.yaml", bad_data)
    argv = ["check", "--pins", str(bad), "--repo-root", str(tmp_path)]
    assert pv.main(argv, clock=lambda: TODAY) == 1
    err = capsys.readouterr().err.strip()
    assert err.startswith(f"PV003 {bad} addons.cert-manager.chart.version: ")


def test_digest_command_prints_the_tree_digest(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    assert pv.main(["digest", "--chart", str(FIXTURE_CHART)]) == 0
    assert capsys.readouterr().out.strip() == pv._tree_digest(FIXTURE_CHART)
    assert pv.main(["digest", "--chart", str(tmp_path / "missing")]) == 2


def _policy_dir(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / "tests/fixtures/platform/policy", tmp_path / "policy")
    return tmp_path / "policy"


def _run_fixtures(directory: Path) -> int:
    argv = ["fixtures", "--dir", str(directory), "--repo-root", str(ROOT)]
    return pv.main(argv, clock=lambda: TODAY)


def test_committed_policy_fixtures_pass(tmp_path: Path) -> None:
    assert _run_fixtures(_policy_dir(tmp_path)) == 0


def test_fixtures_fail_when_a_fail_case_is_copied_into_pass(tmp_path: Path) -> None:
    directory = _policy_dir(tmp_path)
    shutil.copy(
        directory / "fail" / "PV004-image-latest.yaml", directory / "pass" / "bad.yaml"
    )
    assert _run_fixtures(directory) == 1


def test_fixtures_fail_when_a_fail_case_yields_the_wrong_rule(tmp_path: Path) -> None:
    directory = _policy_dir(tmp_path)
    shutil.move(
        directory / "fail" / "PV004-image-latest.yaml",
        directory / "fail" / "PV003-wrong.yaml",
    )
    assert _run_fixtures(directory) == 1
    shutil.copy(
        directory / "pass" / "age-14-days.yaml", directory / "fail" / "PV003-ok.yaml"
    )
    assert _run_fixtures(directory) == 1


def test_fixtures_fail_when_a_fail_case_is_not_named_by_rule(tmp_path: Path) -> None:
    directory = _policy_dir(tmp_path)
    shutil.copy(
        directory / "fail" / "PV004-image-latest.yaml", directory / "fail" / "oops.yaml"
    )
    assert _run_fixtures(directory) == 1


def test_fixtures_fail_when_a_directory_is_empty(tmp_path: Path) -> None:
    directory = _policy_dir(tmp_path)
    for item in (directory / "pass").glob("*.yaml"):
        item.unlink()
    assert _run_fixtures(directory) == 1


def test_finding_render_and_report_serialisation() -> None:
    finding = pv.Finding("PV001", "f.yaml", "a.b", "boom")
    assert finding.render() == "PV001 f.yaml a.b: boom"
    report = pv.Report()
    assert report.exit_code() == 0
    report.add("check", [finding])
    assert report.exit_code() == 1
    report.error = "tool failed"
    assert report.exit_code() == 3
    assert '"rule": "PV001"' in report.to_json()


@pytest.mark.parametrize("name", ["kind", "k3d", "kubectl"])
def test_empty_tool_entry_reports_missing_fields(tmp_path: Path, name: str) -> None:
    data = real_doc()
    edit(data, ("tools", name), {})
    found = run_data(tmp_path, data)
    paths = {item.path for item in found if item.rule == "PV001"}
    fields = ["version", "sha256"] + (["node_image"] if name != "kubectl" else [])
    for field in fields:
        assert any(path.startswith(f"tools.{name}.{field}") for path in paths), field


def test_install_tools_rejects_an_empty_tool_entry(tmp_path: Path) -> None:
    data = real_doc()
    edit(data, ("tools", "kind"), {})
    pins = write_yaml(tmp_path / "pins.yaml", data)
    with pytest.raises(pv.ToolError, match="are invalid"):
        pv.install_tools(pins, tmp_path / "dest", deps(), only=("kind",))


def test_install_tools_needs_the_pin_of_an_optional_tool(tmp_path: Path) -> None:
    data = real_doc()
    assert "cloudflared" not in data["tools"]
    pins = write_yaml(tmp_path / "pins.yaml", data)
    with pytest.raises(
        pv.ToolError, match=r"no pin for the tool\(s\) \['cloudflared'\]"
    ):
        pv.install_tools(pins, tmp_path / "dest", deps(), only=("cloudflared",))


# --- S6.1: publish tools, build images and PV014 -------------------------------

BUILD0 = ("build_images", "buildkit")
WORKFLOW_PATH = ROOT / pv.PUBLISH_WORKFLOW_PATH


def publish_tool(digits: str, version: str) -> dict[str, Any]:
    return {
        "version": version,
        "released": dt.date(2026, 11, 16),
        "adopted": dt.date(2026, 12, 17),
        "sha256": {
            "linux-amd64": digits[0] * 64,
            "linux-arm64": digits[1] * 64,
        },
    }


def build_image(image: str, tag: str, digit: str) -> dict[str, Any]:
    return {
        "image": image,
        "tag": tag,
        "digest": "sha256:" + digit * 64,
        "released": dt.date(2026, 11, 19),
        "adopted": dt.date(2026, 12, 17),
    }


def publish_doc() -> dict[str, Any]:
    data = real_doc()
    data["tools"]["syft"] = publish_tool("ef", "1.57.2")
    data["tools"]["buildx"] = publish_tool("ab", "0.39.1")
    data["tools"]["cosign"] = publish_tool("cd", "3.1.6")
    data["tools"]["trivy"] = publish_tool("12", "0.77.0")
    data["build_images"] = {
        "buildkit": build_image("moby/buildkit", "v0.35.1", "1"),
        "buildkit-syft-scanner": build_image(
            "docker/buildkit-syft-scanner", "1.13.0", "2"
        ),
        "registry": build_image("registry", "3.0.0", "3"),
    }
    return data


def run_publish(tmp_path: Path, path: tuple[Any, ...], value: Any) -> list[str]:
    data = publish_doc()
    edit(data, path, value)
    return rules_of(run_data(tmp_path, data))


def test_publish_baseline_passes_and_keys_stay_optional(tmp_path: Path) -> None:
    assert run_data(tmp_path, publish_doc()) == []
    assert run_data(tmp_path, real_doc()) == []
    assert pv.TOOL_NAMES == (
        "helm",
        "kubeconform",
        "helm-unittest",
        "kubectl",
        "k3d",
        "kind",
    )
    assert pv.PUBLISH_TOOL_NAMES == ("syft", "buildx", "cosign", "trivy")
    assert pv.HOST_TOOL_NAMES == ("cloudflared",)


@pytest.mark.parametrize("tag", ["latest", "v1", "1.2", "stable"])
def test_build_image_floating_or_inexact_tag_fails_pv004(
    tmp_path: Path, tag: str
) -> None:
    assert run_publish(tmp_path, (*BUILD0, "tag"), tag) == ["PV004"]


@pytest.mark.parametrize("digest", ["sha256:" + "a" * 63, "sha256:" + "A" * 64, None])
def test_build_image_malformed_digest_fails_pv005(tmp_path: Path, digest: Any) -> None:
    assert run_publish(tmp_path, (*BUILD0, "digest"), digest) == ["PV005"]


def test_build_image_missing_digest_fails_pv005(tmp_path: Path) -> None:
    data = publish_doc()
    drop(data, (*BUILD0, "digest"))
    assert rules_of(run_data(tmp_path, data)) == ["PV005"]


@pytest.mark.parametrize(
    ("released", "adopted", "expected"),
    [
        (dt.date(2026, 12, 3), dt.date(2026, 12, 17), []),
        (dt.date(2026, 12, 4), dt.date(2026, 12, 17), ["PV007"]),
    ],
)
def test_syft_age_boundary_follows_the_14_day_rule(
    tmp_path: Path, released: dt.date, adopted: dt.date, expected: list[str]
) -> None:
    data = publish_doc()
    data["tools"]["syft"]["released"] = released
    data["tools"]["syft"]["adopted"] = adopted
    assert rules_of(run_data(tmp_path, data)) == expected


@pytest.mark.parametrize(
    "path",
    [
        (*BUILD0, "surprise"),
        ("tools", "syft", "surprise"),
        ("tools", "buildx", "surprise"),
        ("tools", "cosign", "surprise"),
    ],
)
def test_unknown_publish_keys_fail_pv001(tmp_path: Path, path: tuple[Any, ...]) -> None:
    assert run_publish(tmp_path, path, 1) == ["PV001"]


@pytest.mark.parametrize(
    "path", [(*BUILD0, "image"), (*BUILD0, "tag"), (*BUILD0, "released")]
)
def test_missing_build_image_fields_fail_pv001(
    tmp_path: Path, path: tuple[Any, ...]
) -> None:
    data = publish_doc()
    drop(data, path)
    assert rules_of(run_data(tmp_path, data)) == ["PV001"]


@pytest.mark.parametrize(
    "image",
    [
        "moby/buildkit:v0.35.1",
        "moby/buildkit@sha256:" + "a" * 64,
        "Moby/BuildKit",
        "",
        "ghcr.io:\u0661\u0662/x",
        "registry:123",
        "localhost:5000",
        "moby/buildkit.",
        "moby/a___b",
        "moby/_a",
    ],
)
def test_build_image_name_must_be_a_bare_repository(tmp_path: Path, image: str) -> None:
    assert run_publish(tmp_path, (*BUILD0, "image"), image) == ["PV001"]


@pytest.mark.parametrize(
    "image",
    [
        "busybox",
        "localhost:5000/team/img",
        "ghcr.io/vilnacrm-org/service--api",
        "docker/other-scanner",
        "a.b/c__d",
    ],
)
def test_build_image_name_accepts_valid_repositories(
    tmp_path: Path, image: str
) -> None:
    assert run_publish(tmp_path, (*BUILD0, "image"), image) == []


def test_build_image_non_string_name_is_a_type_error_only(tmp_path: Path) -> None:
    assert run_publish(tmp_path, (*BUILD0, "image"), 7) == ["PV001"]


@pytest.mark.parametrize("images", [[], "x", None])
def test_build_images_must_be_a_mapping(tmp_path: Path, images: Any) -> None:
    data = publish_doc()
    data["build_images"] = images
    assert rules_of(run_data(tmp_path, data)) == ["PV001"]


def test_build_image_entry_must_be_a_mapping(tmp_path: Path) -> None:
    assert run_publish(tmp_path, BUILD0, "buildkit") == ["PV001"]


def test_build_image_key_must_be_a_dns_label(tmp_path: Path) -> None:
    data = publish_doc()
    data["build_images"]["Bad_Key"] = data["build_images"].pop("registry")
    assert rules_of(run_data(tmp_path, data)) == ["PV002"]


def test_duplicate_build_image_repository_fails_pv011(tmp_path: Path) -> None:
    data = publish_doc()
    data["build_images"]["registry"]["image"] = "moby/buildkit"
    assert rules_of(run_data(tmp_path, data)) == ["PV011"]


def test_publish_tool_must_be_a_mapping(tmp_path: Path) -> None:
    assert run_publish(tmp_path, ("tools", "syft"), "1.57.2") == ["PV001"]


def test_publish_tool_version_must_be_exact(tmp_path: Path) -> None:
    assert run_publish(tmp_path, ("tools", "buildx", "version"), "0.39") == ["PV030"]


def test_publish_tool_sha256_must_be_hex(tmp_path: Path) -> None:
    path = ("tools", "syft", "sha256", "linux-amd64")
    assert run_publish(tmp_path, path, "xyz") == ["PV030"]


def base_with(mutate: Any) -> Any:
    base = publish_doc()
    mutate(base)
    return base


def test_publish_tool_version_change_with_same_checksums_fails_pv009(
    tmp_path: Path,
) -> None:
    base = publish_doc()
    head = publish_doc()
    head["tools"]["syft"]["version"] = "1.58.0"
    found = run_data(tmp_path, head, base_data=base)
    assert rules_of(found) == ["PV009"]
    assert len(found) == 4  # two checksums, released and adopted unchanged


def test_publish_tool_full_bump_passes_pv009(tmp_path: Path) -> None:
    base = publish_doc()
    head = publish_doc()
    head["tools"]["syft"] = publish_tool("12", "1.58.0")
    head["tools"]["syft"]["released"] = dt.date(2026, 11, 20)
    head["tools"]["syft"]["adopted"] = dt.date(2026, 12, 16)
    assert run_data(tmp_path, head, base_data=base) == []


def test_publish_tool_unchanged_or_new_against_base_passes(tmp_path: Path) -> None:
    assert run_data(tmp_path, publish_doc(), base_data=publish_doc()) == []
    assert run_data(tmp_path, publish_doc(), base_data=real_doc()) == []


def test_publish_tool_bump_with_missing_head_fields_reports_only_set_ones(
    tmp_path: Path,
) -> None:
    head = publish_doc()
    head["tools"]["syft"]["version"] = "1.58.0"
    drop(head, ("tools", "syft", "sha256"))
    found = run_data(tmp_path, head, base_data=publish_doc())
    assert "PV009" in rules_of(found)


def test_build_image_tag_change_with_same_digest_fails_pv009(tmp_path: Path) -> None:
    head = publish_doc()
    head["build_images"]["buildkit"]["tag"] = "v0.35.2"
    found = run_data(tmp_path, head, base_data=publish_doc())
    assert rules_of(found) == ["PV009"]
    assert len(found) == 3  # digest, released and adopted unchanged


def test_build_image_full_bump_and_unchanged_tag_pass_pv009(tmp_path: Path) -> None:
    head = publish_doc()
    assert run_data(tmp_path, head, base_data=publish_doc()) == []
    head["build_images"]["buildkit"] = build_image("moby/buildkit", "v0.35.2", "9")
    head["build_images"]["buildkit"]["released"] = dt.date(2026, 11, 25)
    head["build_images"]["buildkit"]["adopted"] = dt.date(2026, 12, 16)
    assert run_data(tmp_path, head, base_data=publish_doc()) == []


def test_build_image_bump_without_head_digest_does_not_double_report(
    tmp_path: Path,
) -> None:
    head = publish_doc()
    head["build_images"]["buildkit"]["tag"] = "v0.35.2"
    drop(head, (*BUILD0, "digest"))
    found = run_data(tmp_path, head, base_data=publish_doc())
    assert rules_of(found) == ["PV005", "PV009"]


def test_new_build_image_against_a_base_without_it_is_not_a_bump(
    tmp_path: Path,
) -> None:
    base = publish_doc()
    del base["build_images"]["registry"]
    assert run_data(tmp_path, publish_doc(), base_data=base) == []


def test_fixture_mode_accepts_publish_blocks(tmp_path: Path) -> None:
    data = fixture_doc()
    data["build_images"] = publish_doc()["build_images"]
    assert run_data(tmp_path, data, fixture=True) == []


# PV014


def pins_file(tmp_path: Path, data: Any) -> Path:
    return write_yaml(tmp_path / "pins.yaml", data)


def copy_workflow(root: Path) -> Path:
    target = root / pv.PUBLISH_WORKFLOW_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(WORKFLOW_PATH, target)
    return target


def real_pins_document() -> Any:
    return yaml.safe_load((ROOT / pv.PINS_PATH).read_text(encoding="utf-8"))


def drift(tmp_path: Path, data: Any = None) -> list[Any]:
    pins = pins_file(tmp_path, real_pins_document() if data is None else data)
    return pv.pin_drift_findings(pins, tmp_path)


def test_pv014_real_workflow_matches_real_pins(tmp_path: Path) -> None:
    copy_workflow(tmp_path)
    assert drift(tmp_path) == []


def test_pv014_covers_every_documented_env_key() -> None:
    assert [key for key, _ in pv._WORKFLOW_PINS] == [
        "SYFT_VERSION",
        "SYFT_SHA256",
        "BUILDX_VERSION",
        "BUILDX_SHA256",
        "COSIGN_VERSION",
        "COSIGN_SHA256",
        "TRIVY_VERSION",
        "TRIVY_SHA256",
        "HELM_VERSION",
        "HELM_SHA256",
        "BUILDKIT_IMAGE",
        "SYFT_SCANNER_IMAGE",
        "REGISTRY_IMAGE",
    ]


def test_pv014_missing_workflow_file_is_one_finding(tmp_path: Path) -> None:
    found = drift(tmp_path)
    assert [item.rule for item in found] == ["PV014"]
    assert "missing" in found[0].message


def test_pv014_invalid_workflow_yaml_is_one_finding(tmp_path: Path) -> None:
    target = copy_workflow(tmp_path)
    target.write_text("env: [unclosed\n", encoding="utf-8")
    found = drift(tmp_path)
    assert [item.rule for item in found] == ["PV014"]
    assert "not valid YAML" in found[0].message


@pytest.mark.parametrize(
    "key", [key for key, _ in pv._WORKFLOW_PINS], ids=lambda key: key
)
def test_pv014_differing_value_names_the_key(tmp_path: Path, key: str) -> None:
    target = copy_workflow(tmp_path)
    workflow = yaml.safe_load(target.read_text(encoding="utf-8"))
    workflow["env"][key] = "tampered"
    target.write_text(yaml.safe_dump(workflow), encoding="utf-8")
    found = drift(tmp_path)
    assert [item.path for item in found] == [f"env.{key}"]
    assert found[0].rule == "PV014" and "differs" in found[0].message


@pytest.mark.parametrize(
    "key", [key for key, _ in pv._WORKFLOW_PINS], ids=lambda key: key
)
def test_pv014_missing_env_key_names_the_key(tmp_path: Path, key: str) -> None:
    target = copy_workflow(tmp_path)
    workflow = yaml.safe_load(target.read_text(encoding="utf-8"))
    del workflow["env"][key]
    target.write_text(yaml.safe_dump(workflow), encoding="utf-8")
    found = drift(tmp_path)
    assert [item.path for item in found] == [f"env.{key}"]
    assert "missing" in found[0].message


def test_pv014_workflow_without_env_reports_every_key(tmp_path: Path) -> None:
    target = copy_workflow(tmp_path)
    target.write_text("name: x\n", encoding="utf-8")
    assert len(drift(tmp_path)) == len(pv._WORKFLOW_PINS)
    target.write_text("- not\n- a mapping\n", encoding="utf-8")
    assert len(drift(tmp_path)) == len(pv._WORKFLOW_PINS)


def test_pv014_extra_env_keys_are_allowed(tmp_path: Path) -> None:
    target = copy_workflow(tmp_path)
    workflow = yaml.safe_load(target.read_text(encoding="utf-8"))
    workflow["env"]["UNRELATED"] = "value"
    target.write_text(yaml.safe_dump(workflow), encoding="utf-8")
    assert drift(tmp_path) == []


@pytest.mark.parametrize(
    "mutate",
    [
        lambda data: data.pop("build_images"),
        lambda data: data["build_images"].pop("registry"),
        lambda data: data["tools"].pop("syft"),
        lambda data: data["tools"].pop("cosign"),
        lambda data: data["tools"]["cosign"].pop("version"),
        lambda data: data["tools"]["helm"].pop("sha256"),
        lambda data: data["tools"]["buildx"].pop("sha256"),
        lambda data: data["build_images"]["buildkit"].pop("digest"),
        lambda data: data["build_images"].update(registry="registry"),
    ],
)
def test_pv014_missing_pin_in_versions_is_a_finding(
    tmp_path: Path, mutate: Any
) -> None:
    copy_workflow(tmp_path)
    data = real_pins_document()
    mutate(data)
    found = drift(tmp_path, data)
    assert found and {item.rule for item in found} == {"PV014"}
    assert all("missing from" in item.message for item in found)


def test_pv014_is_skipped_when_the_pin_file_cannot_load(tmp_path: Path) -> None:
    pins = tmp_path / "pins.yaml"
    pins.write_text("a: 1\na: 2\n", encoding="utf-8")
    assert pv.pin_drift_findings(pins, tmp_path) == []


def test_pv014_is_not_part_of_run_check_or_fixtures(tmp_path: Path) -> None:
    assert run_data(tmp_path, publish_doc()) == []
    fixtures = ROOT / pv.FIXTURE_POLICY_DIR
    assert pv.run_fixtures(fixtures, root=ROOT, deps=deps()) == []


def test_pin_value_formats_images_and_scalars() -> None:
    data = publish_doc()
    assert pv._pin_value(data, ("tools", "syft", "version")) == "1.57.2"
    assert pv._pin_value(data, BUILD0) == f"moby/buildkit:v0.35.1@sha256:{'1' * 64}"
    assert pv._pin_value(data, ("build_images", "nope")) is None
    assert pv._pin_value(data, ("tools", "syft", "released")) is None
    assert pv._pin_value(None, ("tools",)) is None


@pytest.mark.parametrize("tool", ["syft", "buildx", "cosign"])
def test_empty_publish_tool_mapping_fails_pv001(tmp_path: Path, tool: str) -> None:
    data = publish_doc()
    data["tools"][tool] = {}
    assert "PV001" in rules_of(run_data(tmp_path, data))


# PV009 for the cluster tools and their node images


@pytest.mark.parametrize("name", ["helm", "kubeconform", "kubectl", "k3d", "kind"])
def test_cluster_tool_version_change_with_same_checksums_fails_pv009(
    tmp_path: Path, name: str
) -> None:
    head = real_doc()
    major, minor, _ = str(head["tools"][name]["version"]).split(".")
    head["tools"][name]["version"] = f"{major}.{minor}.99"
    found = run_data(tmp_path, head, base_data=real_doc())
    assert rules_of(found) == ["PV009"]
    assert len(found) == 4  # two checksums, released and adopted unchanged


@pytest.mark.parametrize("name", ["k3d", "kind"])
def test_node_image_tag_change_with_same_digest_fails_pv009(
    tmp_path: Path, name: str
) -> None:
    head = real_doc()
    image = head["tools"][name]["node_image"]
    image["tag"] = image["tag"].replace(".", ".9", 2).replace(".9", ".", 1)
    found = run_data(tmp_path, head, base_data=real_doc())
    assert [item.rule for item in found] == ["PV009"] * 3
    assert {item.path for item in found} == {f"tools.{name}.node_image"}


def test_node_image_full_bump_passes_pv009(tmp_path: Path) -> None:
    head = real_doc()
    image = head["tools"]["k3d"]["node_image"]
    image["tag"] = image["tag"].replace(".", ".9", 2).replace(".9", ".", 1)
    image["digest"] = "sha256:" + "7" * 64
    image["released"] = image["released"] - dt.timedelta(days=1)
    image["adopted"] = image["adopted"] - dt.timedelta(days=1)
    assert run_data(tmp_path, head, base_data=real_doc()) == []


def test_new_cluster_tools_against_an_older_base_are_not_bumps(tmp_path: Path) -> None:
    base = real_doc()
    for name in ("kubectl", "k3d", "kind"):
        del base["tools"][name]
    assert run_data(tmp_path, real_doc(), base_data=base) == []


# --- S6.2: cosign pin, PV014 rows and PV015 -------------------------------------

COSIGN_ARM64 = ("tools", "cosign", "sha256", "linux-arm64")


@pytest.mark.parametrize(
    ("released", "adopted", "expected"),
    [
        (dt.date(2026, 11, 25), dt.date(2026, 12, 9), []),
        (dt.date(2026, 11, 25), dt.date(2026, 12, 8), ["PV007"]),
    ],
)
def test_cosign_age_boundary_follows_the_14_day_rule(
    tmp_path: Path, released: dt.date, adopted: dt.date, expected: list[str]
) -> None:
    data = publish_doc()
    data["tools"]["cosign"]["released"] = released
    data["tools"]["cosign"]["adopted"] = adopted
    assert rules_of(run_data(tmp_path, data)) == expected


def test_cosign_without_an_arm64_checksum_fails_pv030(tmp_path: Path) -> None:
    data = publish_doc()
    drop(data, COSIGN_ARM64)
    assert rules_of(run_data(tmp_path, data)) == ["PV030"]


def test_cosign_version_change_with_same_checksums_fails_pv009(tmp_path: Path) -> None:
    head = publish_doc()
    head["tools"]["cosign"]["version"] = "3.1.7"
    found = run_data(tmp_path, head, base_data=publish_doc())
    assert rules_of(found) == ["PV009"]


def test_cloudflared_is_a_checked_optional_host_tool(tmp_path: Path) -> None:
    data = real_doc()
    data["tools"]["cloudflared"] = publish_tool("ab", "2026.12.0")
    assert run_data(tmp_path, data) == []
    data["tools"]["cloudflared"]["surprise"] = 1
    assert rules_of(run_data(tmp_path, data)) == ["PV001"]
    data["tools"]["cloudflared"] = publish_tool("ab", "2026.12.0")
    data["tools"]["cloudflared"]["released"] = dt.date(2026, 12, 10)
    assert rules_of(run_data(tmp_path, data)) == ["PV007"]


def test_cosign_is_optional_in_non_real_documents(tmp_path: Path) -> None:
    assert run_data(tmp_path, real_doc()) == []


def test_pv014_rows_for_cosign_and_helm_read_the_pin_file() -> None:
    data = real_pins_document()
    cosign, helm = data["tools"]["cosign"], data["tools"]["helm"]
    assert pv._pin_value(data, ("tools", "cosign", "version")) == cosign["version"]
    assert pv._pin_value(data, ("tools", "helm", "version")) == helm["version"]
    sha = pv._pin_value(data, ("tools", "cosign", "sha256", "linux-amd64"))
    assert sha == cosign["sha256"]["linux-amd64"]


# PV015

PEM_BODY = "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE" + "A" * 24 + "\n" + "B" * 20 + "==\n"
PEM = f"-----BEGIN PUBLIC KEY-----\n{PEM_BODY}-----END PUBLIC KEY-----\n"


def signing_root(tmp_path: Path, declared: str, key_file: str | None) -> Path:
    target = copy_workflow(tmp_path)
    workflow = yaml.safe_load(target.read_text(encoding="utf-8"))
    workflow["env"]["COSIGN_PUBLIC_KEY"] = declared
    target.write_text(yaml.safe_dump(workflow), encoding="utf-8")
    if key_file is not None:
        key_path = tmp_path / pv.SIGNING_PUBLIC_KEY_PATH
        key_path.parent.mkdir(parents=True, exist_ok=True)
        key_path.write_text(key_file, encoding="utf-8")
    return tmp_path


def test_pv015_passes_while_the_key_file_and_the_env_copy_are_absent(
    tmp_path: Path,
) -> None:
    assert pv.signing_key_findings(signing_root(tmp_path, "", None)) == []


def test_pv015_real_repository_has_no_findings() -> None:
    assert pv.signing_key_findings(ROOT) == []


def test_pv015_declared_key_without_a_file_is_a_finding(tmp_path: Path) -> None:
    found = pv.signing_key_findings(signing_root(tmp_path, PEM, None))
    assert [item.rule for item in found] == ["PV015"]
    assert "missing" in found[0].message


def test_pv015_workflow_without_the_env_key_counts_as_empty(tmp_path: Path) -> None:
    target = copy_workflow(tmp_path)
    workflow = yaml.safe_load(target.read_text(encoding="utf-8"))
    del workflow["env"]["COSIGN_PUBLIC_KEY"]
    target.write_text(yaml.safe_dump(workflow), encoding="utf-8")
    assert pv.signing_key_findings(tmp_path) == []
    workflow["env"]["COSIGN_PUBLIC_KEY"] = 7
    target.write_text(yaml.safe_dump(workflow), encoding="utf-8")
    assert pv.signing_key_findings(tmp_path) == []


def test_pv015_is_silent_when_the_workflow_cannot_be_read(tmp_path: Path) -> None:
    assert pv.signing_key_findings(tmp_path) == []


@pytest.mark.parametrize("declared", [PEM, PEM.rstrip("\n"), PEM + "\n"])
def test_pv015_equal_key_ignores_trailing_whitespace(
    tmp_path: Path, declared: str
) -> None:
    assert pv.signing_key_findings(signing_root(tmp_path, declared, PEM)) == []


def test_pv015_file_without_trailing_newline_is_accepted(tmp_path: Path) -> None:
    root = signing_root(tmp_path, PEM.rstrip("\n"), PEM.rstrip("\n"))
    assert pv.signing_key_findings(root) == []


def test_pv015_differing_key_is_a_finding(tmp_path: Path) -> None:
    other = PEM.replace("AAAA", "CCCC")
    found = pv.signing_key_findings(signing_root(tmp_path, other, PEM))
    assert [item.rule for item in found] == ["PV015"]
    assert "differs" in found[0].message


def test_pv015_empty_env_with_a_key_file_is_a_finding(tmp_path: Path) -> None:
    found = pv.signing_key_findings(signing_root(tmp_path, "", PEM))
    assert [item.rule for item in found] == ["PV015"]


@pytest.mark.parametrize(
    "text",
    [
        PEM.replace("PUBLIC", "PRIVATE"),
        PEM + "-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\n",
    ],
)
def test_pv015_private_key_material_is_reported_first(
    tmp_path: Path, text: str
) -> None:
    found = pv.signing_key_findings(signing_root(tmp_path, PEM, text))
    assert [item.rule for item in found] == ["PV015"]
    assert "private key" in found[0].message
    assert found[0].file == pv.SIGNING_PUBLIC_KEY_PATH


@pytest.mark.parametrize(
    "text",
    [
        PEM + PEM,
        PEM.replace(PEM_BODY, "not base64!\n"),
        PEM.replace(PEM_BODY, ""),
        PEM.replace("A" * 24, "A" * 80),
        "garbage\n",
        "",
    ],
)
def test_pv015_malformed_key_file_is_a_finding(tmp_path: Path, text: str) -> None:
    found = pv.signing_key_findings(signing_root(tmp_path, text, text))
    assert [item.rule for item in found] == ["PV015"]
    assert "exactly one PEM" in found[0].message


# --- PV016: the one-time age waivers ------------------------------------------

# A day of the waiver on which no pin of the real file is from the future.
WAIVER_DAY = dt.date(2026, 12, 27)
WAIVER_END = dt.date(2026, 12, 31)


def waived_document() -> Any:
    """The committed pins as they were with both waivers."""
    path = ROOT / "tests/fixtures/platform/age_waivers.yaml"
    before = yaml.safe_load(path.read_text(encoding="utf-8"))
    doc = real_pins_document()
    for name, day in before["adopted"].items():
        doc["addons"][name]["adopted"] = day
    return {**doc, "age_waivers": before["age_waivers"]}


def waiver_findings(
    change: Callable[[Any], Any] = lambda _doc: None,
    today: dt.date = WAIVER_DAY,
    **context: Any,
) -> list[str]:
    """Rules and paths for the pins with both waivers after ``change``."""
    doc = waived_document()
    change(doc)
    ctx = pv.Context("pins", today, context.get("root", ROOT), False)
    found = pv.check_document(ctx, doc, None)
    return [f"{item.rule} {item.path}" for item in found if item.rule != "PV008"]


VOID = ["PV016 age_waivers[0]", "PV007 addons.edge.adopted"]


BOTH = ["PV007 addons.cert-manager.adopted", "PV007 addons.edge.adopted"]


def test_the_committed_pins_need_no_waiver_any_more(capsys: Any) -> None:
    doc = real_pins_document()
    assert "age_waivers" not in doc
    argv = ["check", "--pins", str(ROOT / pv.PINS_PATH), "--repo-root", str(ROOT)]
    assert pv.main(argv, clock=lambda: max(WAIVER_END, dt.date.today())) == 0
    assert "::warning" not in capsys.readouterr().out


def test_the_first_waiver_covers_exactly_the_edge_pin() -> None:
    assert waiver_findings() == []
    without = waiver_findings(lambda doc: doc["age_waivers"].pop(0))
    assert without == ["PV007 addons.edge.adopted"]


def edge(doc: Any) -> Any:
    return doc["addons"]["edge"]


WAIVER_CHANGES: dict[str, Callable[[Any], Any]] = {
    "chart version": lambda d: d["age_waivers"][0]["chart"].update(version="43.3.0"),
    "chart archive": lambda d: d["age_waivers"][0]["chart"].update(archive_sha256="a"),
    "image tag": lambda d: d["age_waivers"][0]["images"][0].update(tag="v3.8.2"),
    "image digest": lambda d: d["age_waivers"][0]["images"][0].update(
        digest="sha256:" + "a" * 64
    ),
    "release date": lambda d: d["age_waivers"][0].update(
        released=dt.date(2026, 12, 16)
    ),
    "end date": lambda d: d["age_waivers"][0].update(expires=dt.date(2027, 1, 31)),
    "approval in the future": lambda d: d["age_waivers"][0].update(
        approved=dt.date(2026, 12, 28)
    ),
    "approval before the release": lambda d: d["age_waivers"][0].update(
        approved=dt.date(2026, 12, 16)
    ),
    "pinned digest": lambda d: edge(d)["images"][0].update(digest="sha256:" + "b" * 64),
    "second image": lambda d: edge(d)["images"].append(
        {"name": "x/y", "tag": "1.0.0", "digest": "sha256:" + "c" * 64}
    ),
    "other add-on": lambda d: d["age_waivers"][0].update(addon="cloudflared"),
    "unknown add-on": lambda d: d["age_waivers"][0].update(addon="nothing"),
}


@pytest.mark.parametrize("name", WAIVER_CHANGES)
def test_a_waiver_that_does_not_match_is_void_and_reported(name: str) -> None:
    assert waiver_findings(WAIVER_CHANGES[name]) == VOID


def test_a_new_pinned_version_leaves_the_waiver_stale() -> None:
    def bump(doc: Any) -> None:
        edge(doc).update(released=dt.date(2026, 12, 20))
        edge(doc)["chart"]["version"] = "43.4.0"

    assert waiver_findings(bump) == VOID


def test_a_changed_chart_archive_voids_the_waiver(tmp_path: Path) -> None:
    chart = tmp_path / "platform/addons/edge/charts"
    chart.mkdir(parents=True)
    (chart / "traefik-43.3.1.tgz").write_bytes(b"other")
    assert set(VOID) <= set(waiver_findings(root=tmp_path))


def test_a_second_young_add_on_still_fails() -> None:
    def young(doc: Any) -> None:
        doc["addons"]["cloudflared"]["released"] = dt.date(2026, 12, 20)

    assert waiver_findings(young) == ["PV007 addons.cloudflared.adopted"]


def test_a_later_adoption_makes_the_waiver_stale_but_meets_the_rule() -> None:
    def adopt(doc: Any) -> None:
        edge(doc)["adopted"] = WAIVER_END

    assert waiver_findings(adopt, WAIVER_END) == ["PV016 age_waivers[0]"]

    def remove(doc: Any) -> None:
        adopt(doc)
        doc["age_waivers"].pop(0)

    assert waiver_findings(remove, WAIVER_END) == []


@pytest.mark.parametrize(
    ("change", "path"),
    [
        (lambda w: w.pop("approved_by"), "age_waivers[0].approved_by"),
        (lambda w: w.update(extra=1), "age_waivers[0]"),
        (lambda w: w["images"][0].pop("digest"), "age_waivers[0].images[0].digest"),
        (lambda w: w.update(chart="43.3.1"), "age_waivers[0].chart"),
        (
            lambda w: w.update(expires=dt.datetime(2026, 12, 31, 1)),
            "age_waivers[0].expires",
        ),
    ],
)
def test_a_malformed_waiver_waives_nothing(change: Any, path: str) -> None:
    found = waiver_findings(lambda doc: change(doc["age_waivers"][0]))
    assert found == [f"PV001 {path}", "PV007 addons.edge.adopted"]


def test_the_waivers_must_be_a_list_in_the_real_pin_file() -> None:
    found = waiver_findings(lambda d: d.update(age_waivers=d["age_waivers"][0]))
    assert found == ["PV001 age_waivers", *BOTH]
    doc = {**fixture_doc(), "age_waivers": []}
    ctx = pv.Context("pins", TODAY, ROOT, True)
    assert "PV001" in {item.rule for item in pv.check_document(ctx, doc, None)}


def test_the_end_date_warns_and_never_fails_by_itself(
    tmp_path: Path, capsys: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    for today in (WAIVER_END, dt.date(2027, 3, 1)):
        assert waiver_findings(today=today) == []
    pins = pins_file(tmp_path, waived_document())
    # Only the real file gets the reminder, and this one stands for it.
    monkeypatch.setattr(pv, "_is_real_pins", lambda *_args: True)
    argv = ["check", "--pins", str(pins), "--repo-root", str(ROOT)]
    assert pv.main(argv, clock=lambda: WAIVER_DAY) == 0
    assert "::warning" not in capsys.readouterr().out
    assert pv.main(argv, clock=lambda: WAIVER_END) == 0
    out = capsys.readouterr().out
    lines = out.splitlines()[:2]
    for line, name in zip(lines, ("edge", "cert-manager"), strict=True):
        start = f"::warning file=platform/versions.yaml::PV016 the age waiver of {name}"
        assert line.startswith(start)
        assert "delete its age_waivers entry" in line
        assert f"addons.{name}.adopted" in line


# --- PV016: the second waiver is as exact as the first ------------------------

SECOND = ["PV016 age_waivers[1]", "PV007 addons.cert-manager.adopted"]


def second(doc: Any) -> Any:
    return doc["age_waivers"][1]


def certs(doc: Any) -> Any:
    return doc["addons"]["cert-manager"]


SECOND_CHANGES: dict[str, Callable[[Any], Any]] = {
    "chart version": lambda d: second(d)["chart"].update(version="v1.21.5"),
    "chart archive": lambda d: second(d)["chart"].update(archive_sha256="a"),
    "one image fewer": lambda d: second(d)["images"].pop(),
    "no image": lambda d: second(d).update(images=[]),
    "no image in both": lambda d: (second(d).update(images=[]), certs(d).pop("images")),
    "other end date": lambda d: second(d).update(expires=dt.date(2027, 1, 31)),
    "add-on of the first": lambda d: second(d).update(addon="edge"),
    "other add-on": lambda d: second(d).update(addon="cloudflared"),
    "new pinned version": lambda d: certs(d)["chart"].update(version="v1.21.5"),
    **{
        f"digest of image {index}": lambda d, index=index: second(d)["images"][
            index
        ].update(digest="sha256:" + "a" * 64)
        for index in range(4)
    },
}


@pytest.mark.parametrize("name", SECOND_CHANGES)
def test_the_second_waiver_fits_exactly_one_release(name: str) -> None:
    found = waiver_findings(SECOND_CHANGES[name])
    assert set(SECOND) <= set(found)
    assert "PV007 addons.edge.adopted" not in found


def test_the_second_waiver_covers_only_cert_manager() -> None:
    without = waiver_findings(lambda doc: doc["age_waivers"].pop())
    assert without == ["PV007 addons.cert-manager.adopted"]


@pytest.mark.parametrize("instead", [True, False])
def test_a_release_that_the_owner_did_not_approve_gets_no_waiver(instead: bool) -> None:
    """Every value fits the pin of cloudflared, but the release is not on the list."""
    root = waived_document()

    def young(doc: Any) -> None:
        pin = doc["addons"]["cloudflared"]
        pin.update(released=dt.date(2026, 12, 17), adopted=dt.date(2026, 12, 27))
        chart = {
            "version": pin["chart"]["version"],
            "archive_sha256": pv._archive_sha256(ROOT, pin["chart"]),
        }
        images = [
            {key: image[key] for key in ("name", "tag", "digest")}
            for image in pin["images"]
        ]
        pin["images"] = images
        entry = {**second(root), "addon": "cloudflared", "chart": chart}
        entry["images"] = images
        if instead:
            doc["age_waivers"].pop()
        doc["age_waivers"].append(entry)

    found = waiver_findings(young)
    index = 1 if instead else 2
    want = [f"PV016 age_waivers[{index}]", "PV007 addons.cloudflared.adopted"]
    if instead:
        want.append("PV007 addons.cert-manager.adopted")
    assert sorted(found) == sorted(want)
