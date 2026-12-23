"""Tests of the umbrella chart and the client bundle (S7.9, S7.10, S23.3 to S23.5)."""

from __future__ import annotations

import copy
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
        definition = {
            "kind": "CustomResourceDefinition",
            "metadata": {"name": f"{name}.example"},
            "spec": {"image": "no image"},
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
    assert "Pod/x wrong" in str(pb._schema_problems(made, "a: 1", "one")[0])
    assert "kubeconform failed" in str(pb._schema_problems(made, "a: 1", "two")[0])
    assert pb._schema_problems(made, "a: 1", "three") == []
    made.kubeconform = ""
    assert pb._schema_problems(made, "a: 1", "four") == []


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
    assert pb.main(argv, Helm()) == 0
    archive = Path(capsys.readouterr().out.strip())
    with tarfile.open(archive) as tar:
        names = {name.partition("/")[2] for name in tar.getnames()}
    assert {"definitions/edge.yaml", "images.txt", *pb.FILES, *pb.RUNBOOKS} <= names
    images = (tmp_path / "out/images.txt").read_text()
    assert bi.RELOADER in images
    assert "k6" not in images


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
