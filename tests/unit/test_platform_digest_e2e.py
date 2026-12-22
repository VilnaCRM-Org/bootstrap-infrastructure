"""The digest phase of the e2e with fake tools (S8.2)."""

from __future__ import annotations

import importlib
import json
import subprocess  # nosec B404
from pathlib import Path
from typing import Any

import pytest
from test_platform_tree_support import ROOT, load, pt

de = importlib.import_module("platform_digest_e2e")
FIRST, SECOND = "sha256:" + "1" * 64, "sha256:" + "2" * 64
ERROR = f"rpc error: cannot get digest for revision {de.NOWHERE}: not found"


class Lab:
    """Fake docker, helm and kubectl of one cluster whose Argo CD pins digests."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.charts: list[str] = []
        self.applied: list[Any] = []
        self.ports = "127.0.0.1:40001\n"
        self.digests = [FIRST, SECOND]
        self.push_failures = 0
        self.push_log = "Pushed: x\nDigest: {}\n"
        self.late = 0
        self.edit: Any = None
        self.deleted: list[str] = []
        self.now = 0.0

    def runner(self, argv: list[str], **kwargs: Any) -> Any:
        self.calls.append(list(argv))
        code, out, err = getattr(self, Path(argv[0]).name)(argv, kwargs)
        return subprocess.CompletedProcess(argv, code, out, err)

    def docker(self, argv: list[str], _kwargs: Any) -> tuple[int, str, str]:
        answers = {"run": "id\n", "port": self.ports, "inspect": "172.18.0.9\n"}
        answers["rm"] = "run-registry\n"
        return 0, answers[argv[1]], ""

    def helm(self, argv: list[str], _kwargs: Any) -> tuple[int, str, str]:
        if argv[1] == "package":
            text = (Path(argv[2]) / "templates/configmap.yaml").read_text()
            self.charts.append(text)
            return 0, "", ""
        if self.push_failures:
            self.push_failures -= 1
            return 1, "", "connection refused"
        return 0, "", self.push_log.format(self.digests[len(self.charts) - 1])

    def kubectl(self, argv: list[str], kwargs: Any) -> tuple[int, str, str]:
        if "delete" in argv:
            self.deleted = argv[argv.index("delete") + 1 :]
            return 0, "", ""
        if "apply" in argv:
            self.applied = json.loads(kwargs["input_text"])["items"]
            return 0, "", ""
        apps: dict[str, tuple[Any, ...]] = {
            de.PINNED: ("Synced", FIRST, "first", []),
            de.TAGGED: ("Synced", SECOND, "second", []),
            de.UNKNOWN: ("Unknown", None, None, [{"message": ERROR}]),
        }
        if self.late:
            apps[de.PINNED] = ("OutOfSync", None, None, [])
            self.late -= argv.count("applications.argoproj.io")
        if self.edit:
            self.edit(apps)
        items = []
        for name, (sync, revision, content, conditions) in apps.items():
            meta = {"name": name}
            if "configmaps" in argv:
                if content is not None:
                    items.append({"metadata": meta, "data": {"content": content}})
                continue
            status = {"sync": {"status": sync, "revision": revision}}
            items.append(
                {"metadata": meta, "status": {**status, "conditions": conditions}}
            )
        return 0, json.dumps({"items": items}), ""

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def main(self, cluster: str = "k3d") -> int:
        argv = ["e2e", "--cluster", cluster, "--helm", "helm", "--kubectl", "kubectl"]
        argv += ["--kubeconfig", "kc", "--run-name", "run", "--repo", str(ROOT)]
        deps = de.Deps(self.runner, self.sleep, lambda: self.now)
        return int(de.main([*argv, "--timeout", "20"], deps))


@pytest.mark.parametrize(("cluster", "network"), [("k3d", "k3d-run"), ("kind", "kind")])
def test_the_pin_holds_after_the_tag_moved(
    cluster: str, network: str, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = Lab()
    lab.push_failures, lab.late = 2, 1
    assert lab.main(cluster) == 0
    out = capsys.readouterr().out
    assert f"digest: {FIRST} deployed the first chart after its tag had moved" in out
    assert "digest: an unknown digest deploys nothing" in out
    start = lab.calls[0]
    assert start[:2] == ["docker", "run"] and network in start
    pin = load(ROOT, "platform/versions.yaml")["build_images"]["registry"]
    assert start[-1] == f"registry:{pin['tag']}@{pin['digest']}"
    # The teardown of the parent removes everything with this label.
    assert "127.0.0.1::5000" in start and f"{pt.E2E_LABEL}=run" in start
    contents = [text.split("content: ")[1] for text in lab.charts]
    assert contents == ["first\n", "second\n"]
    pushes = [call for call in lab.calls if call[1:2] == ["push"]]
    assert all("oci://127.0.0.1:40001/charts" in call for call in pushes)


REMOVE = ["docker", "rm", "--force", "--volumes", "run-registry"]


def test_the_registry_is_removed_by_name_after_the_applications() -> None:
    lab = Lab()
    assert lab.main() == 0
    names = (de.PINNED, de.TAGGED, de.UNKNOWN)
    assert lab.deleted == [f"applications.argoproj.io/{name}" for name in names]
    assert lab.calls[-1] == REMOVE
    assert lab.calls[0][lab.calls[0].index("--name") + 1] == REMOVE[-1]


def test_the_applications_differ_only_in_the_revision() -> None:
    lab = Lab()
    assert lab.main() == 0
    url = "oci://172.18.0.9:5000/charts/digest-probe"
    revisions = {}
    for item in lab.applied:
        if item["kind"] == "Application":
            source = item["spec"]["source"]
            revisions[item["metadata"]["name"]] = source.pop("targetRevision")
            assert source == {"repoURL": url, "path": "."}
    want = {de.PINNED: FIRST, de.TAGGED: "1.0.0", de.UNKNOWN: de.NOWHERE}
    assert revisions == want
    project = next(item for item in lab.applied if item["kind"] == "AppProject")
    assert project["spec"]["destinations"][0]["namespace"] == "digest-probe"


def change(name: str, *state: Any) -> Any:
    return lambda apps: apps.update({name: state})


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (
            change(de.PINNED, "Synced", SECOND, "second", []),
            f"digest-pinned should run first at {FIRST}",
        ),
        (
            change(de.TAGGED, "Synced", FIRST, "first", []),
            f"digest-tagged should run second at {SECOND}",
        ),
        (
            change(de.UNKNOWN, "Unknown", None, None, []),
            "digest-unknown should report the missing digest",
        ),
        (
            change(de.UNKNOWN, "Synced", SECOND, None, []),
            "a digest that does not exist was deployed",
        ),
        (
            change(de.UNKNOWN, "Unknown", None, "second", [{"message": ERROR}]),
            "a digest that does not exist was deployed",
        ),
    ],
)
def test_any_other_outcome_fails(
    edit: Any, message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = Lab()
    lab.edit = edit
    assert lab.main() == 1
    assert message in capsys.readouterr().err
    assert lab.calls[-1] == REMOVE


def test_equal_charts_prove_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    lab = Lab()
    lab.digests = [FIRST, FIRST]
    assert lab.main() == 1
    assert "both charts have the same digest" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("change_lab", "message"),
    [
        ({"push_failures": 99}, "connection refused"),
        ({"push_log": "Pushed: {}"}, "helm push reported no digest"),
        ({"ports": "0.0.0.0:40001\n"}, "unexpected registry address"),
    ],
)
def test_broken_tools_are_tool_errors(
    change_lab: dict[str, Any], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = Lab()
    for name, value in change_lab.items():
        setattr(lab, name, value)
    assert lab.main() == 3
    assert message in capsys.readouterr().err
    assert lab.calls[-1] == REMOVE
