"""Tests of the umbrella chart and the client bundle (S7.9, S7.10, S23.3 to S23.5)."""

from __future__ import annotations

import copy
import hashlib
import importlib
import json
import subprocess
import tarfile
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from test_platform_tree_support import ROOT

bi = importlib.import_module("_bundle_images")
pb = importlib.import_module("platform_bundle")

DIGEST = "sha256:" + "a" * 64
POD = "kind: Pod\nsize: %d\nports:\n  - hostPort: 80\n"
SPACE = "metadata: {name: edge, labels: {pod-security.kubernetes.io/enforce: %s}}\n"
IMAGE = f"quay.io/a/b:v1@{DIGEST}"


def result(code: int = 0, out: str = "", err: str = "") -> SimpleNamespace:
    return SimpleNamespace(returncode=code, stdout=out, stderr=err)


class Helm:
    """Stands in for helm and kubeconform: renders one Deployment per component."""

    def __init__(self, change: Callable[[str, list[str]], Any] | None = None) -> None:
        self.change = change or (lambda name, argv: None)

    def __call__(self, argv: list[str], **_: Any) -> SimpleNamespace:
        if argv[1] == "package":
            Path(argv[-1], "vilna-platform-0.1.0.tgz").write_bytes(b"chart")
            return result()
        if argv[1] != "template":
            return result()
        name = argv[2]
        changed = self.change(name, argv)
        if changed is not None:
            return changed
        files = [Path(argv[i + 1]) for i, word in enumerate(argv) if word == "-f"]
        values = [yaml.safe_load(file.read_text()) for file in files[1:]]
        image = f"docker.io/traefik@{PINNED}"
        if any("global" in extra for extra in values):
            image = f"{bi.PLACEHOLDER}/{image}"
        schema = {"openAPIV3Schema": {"type": "object"}}
        definition = {
            "apiVersion": "apiextensions.k8s.io/v1",
            "kind": "CustomResourceDefinition",
            "metadata": {"name": f"{name}.example"},
            "spec": {
                "group": "example",
                "names": {"kind": "Edge"},
                "versions": [{"name": "v1", "schema": schema}],
                "image": "no image",
            },
        }
        pod = {"kind": "Pod", "image": image, "values": repr(values)}
        docs = [pod, definition] if name == "edge" else [pod]
        return result(out=yaml.safe_dump_all(docs))


VERSIONS = yaml.safe_load((ROOT / "platform/versions.yaml").read_text())
PINNED = next(
    image["digest"]
    for image in VERSIONS["addons"]["edge"]["images"]
    if image["name"] == "docker.io/traefik"
)


def bundle(tmp_path: Path, runner: Any = None, **changes: Any) -> Any:
    made = pb.Bundle(ROOT, tmp_path, kubeconform="kubeconform", runner=runner or Helm())
    for key, value in changes.items():
        setattr(made, key, value)
    return made


def rules(findings: Any) -> set[str]:
    return {finding.rule for finding in findings}


def test_the_repository_has_no_finding(tmp_path: Path) -> None:
    assert [str(item) for item in pb.check(bundle(tmp_path))] == []


def test_the_chart_has_every_addon_at_its_version(tmp_path: Path) -> None:
    made = bundle(tmp_path)
    made.meta["dependencies"][0]["version"] = "9.9.9"
    made.components.remove("edge")
    found = [str(item) for item in pb.component_findings(made)]
    assert len(found) == 2
    assert found[0].startswith("PB001 edge: is in only one")
    assert "9.9.9" not in found[1]


@pytest.mark.parametrize(
    ("answer", "rule", "words"),
    [
        (result(1, err="boom"), "PB002", "boom"),
        (result(1), "PB002", "helm failed"),
        (result(out="image: docker.io/a/b:latest\n"), "PB002", "docker.io/a/b:latest"),
        (result(out=f"image: {IMAGE}\n"), "PB003", "does not come from the mirror"),
        (result(out="name: AWS_ACCESS_KEY_ID\n"), "PB008", "AWS_ACCESS_KEY"),
        (result(out="a: eks.amazonaws.com/role-arn\n"), "PB008", "role-arn"),
    ],
)
def test_a_bad_render_is_found(
    tmp_path: Path, answer: SimpleNamespace, rule: str, words: str
) -> None:
    made = bundle(tmp_path, Helm(lambda name, _: answer if name == "edge" else None))
    found = [item for item in pb.render_findings(made, set()) if item.rule == rule]
    assert [item.where for item in found] == ["edge"]
    assert words in found[0].message


def test_a_schema_error_is_found(tmp_path: Path) -> None:
    bad = {"status": "statusInvalid", "kind": "Pod", "name": "x", "msg": "wrong"}
    skipped = {"status": "statusSkipped", "kind": "Gateway"}
    answers = [
        result(1, json.dumps({"resources": [skipped, bad]})),
        result(1, "{}"),
        result(0),
    ]
    made = bundle(tmp_path, lambda argv, **_: answers.pop(0))
    (tmp_path / "definition-schemas").mkdir()
    assert "Pod/x wrong" in str(pb._schema_problems(made, "a: 1", "one")[0])
    assert "kubeconform failed" in str(pb._schema_problems(made, "a: 1", "two")[0])
    assert pb._schema_problems(made, "a: 1", "three") == []
    made.kubeconform = ""
    assert pb._schema_problems(made, "a: 1", "four") == []


def test_a_failed_schema_download_is_tried_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pb.pv.time, "sleep", lambda _seconds: None)
    message = "failed downloading schema at https://x"
    lost = {"status": "statusError", "kind": "Pod", "name": "x", "msg": message}
    answers = [result(1, json.dumps({"resources": [lost]})), result(0)]
    made = bundle(tmp_path, lambda argv, **_: answers.pop(0))
    (tmp_path / "definition-schemas").mkdir()
    assert pb._schema_problems(made, "a: 1", "one") == []
    assert answers == []


@pytest.mark.parametrize(
    ("switch", "words"),
    [
        ({"default": "a"}, "needs default and choices"),
        ({"default": "a", "choices": {}, "more": 1}, "needs default and choices"),
        ({"default": "a", "choices": {"b": {}}, "pending": "S1"}, "is pending"),
    ],
)
def test_a_switch_needs_its_shape(
    tmp_path: Path, switch: dict[str, Any], words: str
) -> None:
    found = list(pb.switch_findings(bundle(tmp_path, switches={"x": switch})))
    assert [item.rule for item in found] == ["PB005"]
    assert words in found[0].message


def test_a_choice_must_render_and_change_something(tmp_path: Path) -> None:
    choice = {"component": "edge", "values": {"a": 1}}
    switches = {"x": {"default": "a", "choices": {"b": choice}}}
    fixed = result(out="kind: Pod\n")
    made = bundle(tmp_path / "a", Helm(lambda *_: fixed), switches=switches)
    assert "changes nothing" in str(next(pb.switch_findings(made)))
    made.switches = {"x": {"default": "off", "choices": {"b": choice}}}
    assert list(pb.switch_findings(made)) == []
    failing = Helm(lambda *_: result(1, err="no such value"))
    made = bundle(tmp_path / "b", failing, switches=switches)
    assert "no such value" in str(next(pb.switch_findings(made)))


def test_nonsense_in_a_custom_resource_is_refused_by_its_definition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = bundle(tmp_path)
    seen: list[Path] = []
    monkeypatch.setattr(
        pb.pv, "_rendered_crd_schemas", lambda files, dest: seen.extend([*files, dest])
    )
    flags = pb._definition_schemas(made, tmp_path / "s")
    assert flags[1].startswith(f"{tmp_path}/s/")
    assert "edge.example" in seen[0].read_text()
    assert pb._definition_schemas(made, tmp_path / "s") == flags
    assert len(seen) == 2

    def broken(*_: Any) -> None:
        raise pb.pv.ToolError("odd definition")

    monkeypatch.setattr(pb.pv, "_rendered_crd_schemas", broken)
    with pytest.raises(pb.BundleError, match="odd definition"):
        pb._definition_schemas(made, tmp_path / "t")


def test_a_port_of_the_node_needs_a_privileged_namespace(tmp_path: Path) -> None:
    def helm(name: str, argv: list[str]) -> Any:
        text = Path(argv[argv.index("--kube-version") - 3]).read_text()
        if name == "edge":
            return result(out=POD % len(text))
        level = "privileged" if "privileged" in text else "restricted"
        return result(out=SPACE % level)

    choice = {"component": "edge", "values": {"a": 1}}
    switches = {"x": {"default": "a", "choices": {"b": choice}}}
    made = bundle(tmp_path, Helm(helm), switches=switches)
    made.kubeconform = ""
    assert "a privileged namespace" in str(next(pb.switch_findings(made)))
    choice["with"] = {"namespaces": {"edge": "privileged"}}
    assert list(pb.switch_findings(made)) == []


def test_the_example_shares_only_the_address_of_the_api_server() -> None:
    """An anchor for a whole component hands its other settings to the next ones too."""
    values = yaml.safe_load((ROOT / pb.CHART / "example-values.yaml").read_text())
    parts = [id(part) for part in values.values()]
    assert len(parts) == len(set(parts))


def test_deny_sets_every_group_of_policies() -> None:
    def modes(node: Any, path: str = "") -> set[str]:
        if not isinstance(node, dict):
            return set()
        own = {path} if "mode" in node else set()
        return own.union(
            *(modes(value, f"{path}/{key}") for key, value in node.items())
        )

    addon = ROOT / pb.ADDONS / "admission-policies/values.yaml"
    switches = yaml.safe_load((ROOT / pb.CHART / "switches.yaml").read_text())
    names = ("admission-policies", "platform-images")
    parts = [switches["switches"][name]["choices"]["Deny"]["values"] for name in names]
    assert modes(parts[1]) == {"/platformImages"}
    assert modes(parts[0]) | modes(parts[1]) == modes(yaml.safe_load(addon.read_text()))


def test_only_a_reviewed_commit_may_sign(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    listed = (ROOT / pb.SIGNERS).read_text().split()
    assert pb.unreviewed_signers(ROOT, lambda _: "\n".join(listed)) == []
    assert pb.unreviewed_signers(ROOT, lambda _: "") == listed

    def shallow(_: Any) -> str:
        raise pb.rs.SignatureError("git failed")

    with pytest.raises(pb.BundleError, match="whole history"):
        pb.unreviewed_signers(ROOT, shallow)
    answers = iter([[], ["f" * 40]])
    monkeypatch.setattr(pb, "unreviewed_signers", lambda _: next(answers))
    assert [pb.main(["signers"]), pb.main(["signers"])] == [0, 1]
    assert "is not on main" in capsys.readouterr().out


def test_the_guide_explains_everything(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    guide = tmp_path / pb.GUIDE
    guide.write_text("| `edge` | yes |\n| `x` | `one` |\n| `later` | none |\n")
    choices = {"one": {}, "two": {}}
    made = SimpleNamespace(
        root=tmp_path,
        components=["edge", "cloudflared"],
        switches={
            "x": {"choices": choices},
            "later": {"choices": {}, "pending": "S1"},
        },
    )
    found = [str(item) for item in pb.guide_findings(made)]
    assert len(found) == 3
    assert "cloudflared: no row" in found[0]
    assert "`two`" in found[1]
    assert "not yet there" in found[2]


def test_the_bundle_has_the_runbooks_and_no_pulumi() -> None:
    good = [f"b/{name}" for name in pb.RUNBOOKS]
    assert list(pb.archive_findings(good)) == []
    found = list(pb.archive_findings([good[0], "b/Pulumi.prod.yaml"]))
    assert rules(found) == {"PB009"}
    assert len(found) == 2


def test_the_licences_fit_the_pins() -> None:
    table = yaml.safe_load((ROOT / pb.CHART / "licences.yaml").read_text())
    assert bi.licence_problems(table, VERSIONS, set()) == []
    bad = copy.deepcopy(table)
    bad["images"]["docker.io/traefik"]["licence"] = "AGPL-3.0-only"
    bad["images"]["docker.io/old/one"] = {"licence": "MIT", "bundle": True}
    del bad["images"]["docker.io/cloudflare/cloudflared"]
    del bad["images"]["docker.io/grafana/k6"]["reason"]
    k6 = f"docker.io/grafana/k6@{DIGEST}"
    problems = "\n".join(bi.licence_problems(bad, VERSIONS, {k6}))
    assert "docker.io/cloudflare/cloudflared has no licence entry" in problems
    assert "docker.io/old/one is not pinned any more" in problems
    assert "docker.io/traefik is AGPL-3.0-only" in problems
    assert "docker.io/grafana/k6 is not in the bundle and gives no reason" in problems
    assert "marked as not in the bundle, but it is rendered" in problems


@pytest.mark.parametrize("licence", ["BUSL-1.1", "SSPL-1.0", "RSALv2", "AGPL-3.0-only"])
def test_a_licence_without_osi_approval_is_refused(licence: str) -> None:
    assert not bi.licence_ok(licence)
    assert bi.licence_ok(f"{licence} OR MIT")


def test_images_move_to_the_mirror() -> None:
    values = {
        "plain": {"repository": "quay.io/a/b", "tag": "v1"},
        "split": {"registry": "quay.io", "repository": "a/b", "digest": DIGEST},
        "list": [{"name": "x", "image": IMAGE}, "other"],
        "names": ["no", "image"],
        "off": {"repository": "quay.io/a/b", "tag": ""},
        "number": 3,
    }
    assert bi.mirrored(values, "r") == {
        "plain": {"repository": "r/quay.io/a/b"},
        "split": {"registry": "r/quay.io"},
        "list": [{"name": "x", "image": f"r/{IMAGE}"}, "other"],
    }


def test_rendered_images_are_found_everywhere() -> None:
    docs = [
        {"kind": "CustomResourceDefinition", "image": "not/this"},
        {"kind": "ClusterImagePolicy", "glob": f"ghcr.io/a/b@{DIGEST}"},
        {"containers": [{"image": "a/b:1", "args": [f"--reload={IMAGE}", IMAGE]}]},
        {"image": {"repository": "c/d", "tag": "2"}},
        {"image": {"repository": "e/f", "digest": DIGEST}},
    ]
    assert bi.rendered_images(docs) == {"a/b:1", IMAGE, "c/d:2", f"e/f@{DIGEST}"}


def test_the_sbom_has_the_images_of_the_bundle_only() -> None:
    table = yaml.safe_load((ROOT / pb.CHART / "licences.yaml").read_text())
    document = bi.sbom(table, VERSIONS, "0.1.0")
    names = {package["name"] for package in document["packages"]}
    assert "docker.io/traefik" in names
    assert "docker.io/grafana/k6" not in names
    assert document == bi.sbom(table, VERSIONS, "0.1.0")
    other = copy.deepcopy(VERSIONS)
    other["addons"]["edge"]["images"][0]["digest"] = DIGEST
    changed = bi.sbom(table, other, "0.1.0")
    assert changed["documentNamespace"] != document["documentNamespace"]


def test_definitions_carry_the_marks_of_helm(tmp_path: Path) -> None:
    made = bundle(tmp_path)
    (doc,) = yaml.safe_load_all(pb.definitions(made, "edge"))
    assert doc["metadata"]["labels"] == {"app.kubernetes.io/managed-by": "Helm"}
    marks = doc["metadata"]["annotations"]
    assert marks["meta.helm.sh/release-name"] == "edge"
    assert marks["meta.helm.sh/release-namespace"] == "edge"
    assert pb.definitions(made, "replicator") == ""


def test_the_build_writes_the_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["--root", str(ROOT), "build", "--out", str(tmp_path / "out")]
    assert pb.main([*argv, "--commit", "0123456789abcdef"], Helm()) == 0
    archive = Path(capsys.readouterr().out.strip())
    assert archive.name.endswith("-0123456789ab.tar.gz")
    with tarfile.open(archive) as tar:
        names = {name.partition("/")[2] for name in tar.getnames()}
    assert {"definitions/edge.yaml", "images.txt", *pb.FILES, *pb.RUNBOOKS} <= names
    images = (tmp_path / "out/images.txt").read_text()
    assert bi.RELOADER in images
    assert "k6" not in images
    document = json.loads((tmp_path / "out/sbom.spdx.json").read_text())
    ids = [package["SPDXID"] for package in document["packages"]]
    listed = {
        package["externalRefs"][0]["referenceLocator"]
        for package in document["packages"]
    }
    assert len(ids) == len(set(ids)) == len(images.splitlines())
    for image in images.splitlines():
        digest = image.partition("@")[2].replace(":", "%3A")
        assert any(f"@{digest}?" in item for item in listed), image
    sums = (tmp_path / "out/SHA256SUMS").read_text().splitlines()
    data = archive.read_bytes()
    assert sums[0] == f"{hashlib.sha256(data).hexdigest()}  {archive.name}"
    assert len(sums) == 3


def test_stage_writes_the_chart_without_our_values(tmp_path: Path) -> None:
    out = tmp_path / "chart"
    assert pb.main(["--root", str(ROOT), "stage", "--out", str(out)]) == 0
    assert (out / "charts/edge/values.yaml").is_file()
    assert list(out.rglob("values-*.yaml")) == []


def test_main_reports_problems(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    check = ["--root", str(ROOT), "check", "--kubeconform", "x"]
    assert pb.main(check, Helm()) == 0
    broken = Helm(lambda name, _: result(1, err="bad") if name == "edge" else None)
    assert pb.main(check, broken) == 1
    assert "PB002 edge: bad" in capsys.readouterr().out
    build = ["--root", str(ROOT), "build", "--out", str(tmp_path)]
    assert pb.main(build, lambda *_, **__: result(1, err="no chart")) == 1

    def missing(*_: Any, **__: Any) -> None:
        raise subprocess.TimeoutExpired("helm", 1)

    assert pb.main(build, missing) == 1
    assert "cannot run helm" in capsys.readouterr().err


def test_the_page_of_the_components_is_kept_fresh(tmp_path: Path) -> None:
    for name in (pb.CHART, "platform"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).symlink_to(ROOT / name)
    (tmp_path / "docs").mkdir()
    page = tmp_path / pb.cl.PAGE
    used = pb.Bundle(tmp_path, tmp_path / "work", "helm", "", Helm())
    assert rules(pb.page_findings(used)) == {"PB010"}
    assert pb.main(["--root", str(tmp_path), "table"], Helm()) == 0
    assert page.read_bytes() == (ROOT / pb.cl.PAGE).read_bytes()
    assert pb.page_findings(used) == []
    page.write_text("old", encoding="utf-8")
    assert rules(pb.page_findings(used)) == {"PB010"}
    # A component without a licence is PB006, and no page can be written.
    used.licences["images"] = {}
    assert pb.page_findings(used) == []
