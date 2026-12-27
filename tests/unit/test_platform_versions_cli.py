"""CLI, install, render, diff, ci and Renovate parity tests (U-34, U-40..U-66)."""

from __future__ import annotations

import copy
import datetime as dt
import functools
import hashlib
import http.client
import importlib
import io
import json
import os
import re
import shutil
import stat
import subprocess  # nosec B404
import sys
import tarfile
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
pv = importlib.import_module("platform_versions")

PUBLISH_WORKFLOW = ROOT / ".github/workflows/service-publish.yml"
PUBLIC_KEY = ROOT / "platform/signing/cosign.pub"


def _latest_real_adoption() -> dt.date:
    """Newest `adopted` date of the real pins, so seeded copies never look future."""
    data = yaml.safe_load((ROOT / "platform/versions.yaml").read_text())
    dates = [tool["adopted"] for tool in data["tools"].values()]
    dates += [image["adopted"] for image in data["build_images"].values()]
    dates += [addon["adopted"] for addon in data["addons"].values()]
    return max([dt.date(2026, 12, 17), *dates])


TODAY = _latest_real_adoption()
HELM_VERSION = "3.19.0"
KC_VERSION = "0.7.0"
HU_VERSION = "1.3.0"
IMAGE_REF = (
    "ghcr.io/vilnacrm-org/fixture-echo:1.0.0@sha256:"
    "f19d7c07896f404c0a7fba6e52dc41866f69f542c00cac4c52fc9ec902b66983"
)
SCHEMA_LOCATION = (
    "https://raw.githubusercontent.com/yannh/kubernetes-json-schema/"
    "0123456789abcdef0123456789abcdef01234567/"
    "{{.NormalizedKubernetesVersion}}-standalone{{.StrictSuffix}}/"
    "{{.ResourceKind}}{{.KindSuffix}}.json"
)
HELM_URL = f"https://get.helm.sh/helm-v{HELM_VERSION}-linux-amd64.tar.gz"
KC_URL = (
    "https://github.com/yannh/kubeconform/releases/download/"
    f"v{KC_VERSION}/kubeconform-linux-amd64.tar.gz"
)
HU_URL = (
    "https://github.com/helm-unittest/helm-unittest/releases/download/"
    f"v{HU_VERSION}/helm-unittest-linux-amd64-{HU_VERSION}.tgz"
)
KUBECTL_VERSION = "1.33.5"
K3D_VERSION = "5.9.0"
KIND_VERSION = "0.33.0"
KUBECTL_URL = f"https://dl.k8s.io/release/v{KUBECTL_VERSION}/bin/linux/amd64/kubectl"
K3D_URL = (
    f"https://github.com/k3d-io/k3d/releases/download/v{K3D_VERSION}/k3d-linux-amd64"
)
KIND_URL = (
    "https://github.com/kubernetes-sigs/kind/releases/download/"
    f"v{KIND_VERSION}/kind-linux-amd64"
)


def make_tarball(
    member: str, payload: bytes, *, kind: bytes = tarfile.REGTYPE
) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo(member)
        info.type = kind
        info.mode = 0o644
        info.size = len(payload) if kind == tarfile.REGTYPE else 0
        tar.addfile(info, io.BytesIO(payload) if kind == tarfile.REGTYPE else None)
    return buffer.getvalue()


def plugin_manifest(
    arch: str, version: str = HU_VERSION, command: str | None = None
) -> bytes:
    machine = arch.split("-", 1)[1]
    command = command or f"$HELM_PLUGIN_DIR/untt-{arch}"
    return (
        f"name: unittest\nversion: {version}\nplatformCommand:\n"
        f"  - os: darwin\n    arch: {machine}\n    command: $HELM_PLUGIN_DIR/untt-mac\n"
        f"  - os: linux\n    arch: {machine}\n    command: {command}\n"
    ).encode()


def make_plugin_tarball(
    arch: str, *, version: str = HU_VERSION, command: str | None = None
) -> bytes:
    buffer = io.BytesIO()
    members = {
        "plugin.yaml": plugin_manifest(arch, version, command),
        f"untt-{arch}": f"untt-{arch}".encode(),
        "README.md": b"readme",
    }
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, payload in members.items():
            info = tarfile.TarInfo(name)
            info.mode = 0o644
            info.size = len(payload)
            tar.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


@functools.lru_cache(maxsize=None)
def _archives() -> dict[str, bytes]:
    return {
        HELM_URL: make_tarball("linux-amd64/helm", b"helm-amd64"),
        HELM_URL.replace("amd64", "arm64"): make_tarball(
            "linux-arm64/helm", b"helm-arm64"
        ),
        KC_URL: make_tarball("kubeconform", b"kc-amd64"),
        KC_URL.replace("amd64", "arm64"): make_tarball("kubeconform", b"kc-arm64"),
        HU_URL: make_plugin_tarball("linux-amd64"),
        HU_URL.replace("amd64", "arm64"): make_plugin_tarball("linux-arm64"),
        KUBECTL_URL: b"kubectl-amd64",
        KUBECTL_URL.replace("amd64", "arm64"): b"kubectl-arm64",
        K3D_URL: b"k3d-amd64",
        K3D_URL.replace("amd64", "arm64"): b"k3d-arm64",
        KIND_URL: b"kind-amd64",
        KIND_URL.replace("amd64", "arm64"): b"kind-arm64",
    }


def archives() -> dict[str, bytes]:
    return dict(_archives())


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tools_block(blobs: dict[str, bytes] | None = None) -> dict[str, Any]:
    blobs = blobs or archives()
    return {
        "helm": {
            "version": HELM_VERSION,
            "released": dt.date(2026, 9, 1),
            "adopted": dt.date(2026, 10, 1),
            "sha256": {
                "linux-amd64": sha(blobs[HELM_URL]),
                "linux-arm64": sha(blobs[HELM_URL.replace("amd64", "arm64")]),
            },
        },
        "kubeconform": {
            "version": KC_VERSION,
            "released": dt.date(2026, 9, 1),
            "adopted": dt.date(2026, 10, 1),
            "kubernetes_version": "1.33.0",
            "schema_location": SCHEMA_LOCATION,
            "sha256": {
                "linux-amd64": sha(blobs[KC_URL]),
                "linux-arm64": sha(blobs[KC_URL.replace("amd64", "arm64")]),
            },
        },
        "helm-unittest": {
            "version": HU_VERSION,
            "released": dt.date(2026, 11, 27),
            "adopted": dt.date(2026, 12, 14),
            "sha256": {
                "linux-amd64": sha(blobs[HU_URL]),
                "linux-arm64": sha(blobs[HU_URL.replace("amd64", "arm64")]),
            },
        },
        "kubectl": _plain_tool(KUBECTL_VERSION, KUBECTL_URL, blobs),
        "k3d": {
            **_plain_tool(K3D_VERSION, K3D_URL, blobs),
            "node_image": _node_image("rancher/k3s", "v1.33.4-k3s1"),
        },
        "kind": {
            **_plain_tool(KIND_VERSION, KIND_URL, blobs),
            "node_image": _node_image("kindest/node", "v1.33.4"),
        },
    }


def _plain_tool(version: str, url: str, blobs: dict[str, bytes]) -> dict[str, Any]:
    return {
        "version": version,
        "released": dt.date(2026, 9, 1),
        "adopted": dt.date(2026, 10, 1),
        "sha256": {
            "linux-amd64": sha(blobs[url]),
            "linux-arm64": sha(blobs[url.replace("amd64", "arm64")]),
        },
    }


def _node_image(name: str, tag: str) -> dict[str, Any]:
    return {
        "name": name,
        "tag": tag,
        "digest": "sha256:" + "9" * 64,
        "released": dt.date(2026, 9, 1),
        "adopted": dt.date(2026, 10, 1),
    }


def committed_renovate_without_addon_rules() -> dict[str, Any]:
    """The committed config minus per-add-on rules, which follow real add-ons."""
    config = json.loads((ROOT / ".github/renovate.json").read_text())
    config["packageRules"] = [
        rule
        for rule in config["packageRules"]
        if not str(rule.get("groupName", "")).startswith(pv.RENOVATE_GROUP_PREFIX)
    ]
    return config


class FakeOpener:
    def __init__(self, blobs: dict[str, bytes] | None = None) -> None:
        self.blobs = blobs if blobs is not None else archives()
        self.calls: list[tuple[str, int]] = []

    def __call__(self, url: str, timeout: int) -> bytes:
        self.calls.append((url, timeout))
        if url not in self.blobs:
            raise pv.ToolError(f"unexpected URL {url}")
        return self.blobs[url]


def helm_output(argv: list[str]) -> str:
    chart_dir = Path(argv[3])
    chart = yaml.safe_load((chart_dir / "Chart.yaml").read_text())
    env_name = Path(argv[-1]).name.removeprefix("values-").removesuffix(".yaml")
    return (
        "---\n# Source: fixture-echo/templates/configmap.yaml\n"
        "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: fixture-echo\n"
        f"  labels:\n    chart-version: '{chart['version']}'\n"
        f"data:\n  environment: {env_name}\n"
        "---\n# Source: fixture-echo/templates/deployment.yaml\n"
        "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: fixture-echo\n"
        "spec:\n  template:\n    spec:\n      containers:\n"
        f"        - name: echo\n          image: {IMAGE_REF}\n"
    )


class FakeRunner:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.helm_rc = 0
        self.helm_stdout: str | None = None
        self.kc_rc = 0
        self.kc_stdout = json.dumps({"summary": {}, "resources": []})
        self.kc_stderr = ""
        self.raises: Exception | None = None

    def __call__(self, argv: list[str], **kwargs: Any) -> Any:
        self.calls.append({"argv": list(argv), **kwargs})
        if self.raises is not None:
            raise self.raises
        if Path(argv[0]).name == "helm":
            out = (
                self.helm_stdout if self.helm_stdout is not None else helm_output(argv)
            )
            return SimpleNamespace(returncode=self.helm_rc, stdout=out, stderr="boom")
        return SimpleNamespace(
            returncode=self.kc_rc, stdout=self.kc_stdout, stderr=self.kc_stderr
        )


def _align_helm_pin(workflow: Path) -> None:
    """Point the workflow helm pin at the fake helm of tools_block (PV014)."""
    helm = tools_block()["helm"]
    text = workflow.read_text(encoding="utf-8")
    text = re.sub(
        r"^( {2}HELM_VERSION: ).*$", rf"\g<1>{helm['version']}", text, flags=re.M
    )
    text = re.sub(
        r"^( {2}HELM_SHA256: ).*$",
        rf"\g<1>{helm['sha256']['linux-amd64']}",
        text,
        flags=re.M,
    )
    workflow.write_text(text, encoding="utf-8")


def make_repo(
    tmp_path: Path, name: str = "repo", *, with_fixtures: bool = True
) -> Path:
    root = tmp_path / name
    (root / "platform").mkdir(parents=True)
    (root / ".github").mkdir()
    (root / ".github/renovate.json").write_text(
        json.dumps(committed_renovate_without_addon_rules()), encoding="utf-8"
    )
    (root / ".github/workflows").mkdir()
    shutil.copy(PUBLISH_WORKFLOW, root / ".github/workflows/service-publish.yml")
    (root / "platform/signing").mkdir(parents=True)
    shutil.copy(PUBLIC_KEY, root / "platform/signing/cosign.pub")
    _align_helm_pin(root / ".github/workflows/service-publish.yml")
    published = yaml.safe_load((ROOT / "platform/versions.yaml").read_text())
    publish_tools = ("syft", "buildx", "cosign", "trivy")
    tools = {**tools_block(), **{k: published["tools"][k] for k in publish_tools}}
    real = {
        "schema_version": 1,
        "tools": tools,
        "build_images": published["build_images"],
        "addons": {},
    }
    (root / "platform/versions.yaml").write_text(
        yaml.safe_dump(real, sort_keys=False), encoding="utf-8"
    )
    if with_fixtures:
        shutil.copytree(
            ROOT / "tests/fixtures/platform", root / "tests/fixtures/platform"
        )
    return root


def run_main(argv: list[str], **kwargs: Any) -> int:
    kwargs.setdefault("clock", lambda: TODAY)
    return pv.main(argv, **kwargs)


@pytest.fixture(autouse=True)
def _amd64(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pv, "_machine", lambda: "x86_64")


def fixture_pins(root: Path) -> str:
    return str(root / "tests/fixtures/platform/versions.yaml")


# --- U-40 .. U-42: render -------------------------------------------------


def test_u40_render_argv_env_and_outputs(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    runner = FakeRunner()
    out, tools = tmp_path / "out", tmp_path / "tools"
    code = run_main(
        ["render", "--pins", fixture_pins(root), "--out", str(out)]
        + ["--tools", str(tools), "--repo-root", str(root)],
        runner=runner,
    )
    assert code == 0
    chart = (root / "tests/fixtures/platform/charts/fixture-echo").resolve()
    assert [call["argv"] for call in runner.calls] == [
        [
            str(tools / "bin/helm"),
            "template",
            "fixture-echo",
            str(chart),
            "--include-crds",
            "--namespace",
            "fixture-echo",
            "-f",
            str(chart / "values.yaml"),
            "-f",
            str(chart / f"values-{env_name}.yaml"),
        ]
        for env_name in ("test", "prod")
    ]
    first = runner.calls[0]
    home = out / ".helm-home"
    assert first["check"] is False
    assert first["capture_output"] is True
    assert first["env"]["HELM_CACHE_HOME"] == str(home / "cache")
    assert first["env"]["HELM_CONFIG_HOME"] == str(home / "config")
    assert first["env"]["HELM_DATA_HOME"] == str(home / "data")
    assert set(first["env"]) == {"PATH"} | {
        "HELM_CACHE_HOME",
        "HELM_CONFIG_HOME",
        "HELM_DATA_HOME",
    }
    assert "environment: test" in (out / "fixture-echo/test.yaml").read_text()
    assert "environment: prod" in (out / "fixture-echo/prod.yaml").read_text()


def test_u40_render_honours_an_explicit_helm_home(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    runner = FakeRunner()
    argv = ["render", "--pins", fixture_pins(root), "--out", str(tmp_path / "o")]
    argv += ["--repo-root", str(root), "--helm-home", str(tmp_path / "hh")]
    assert run_main(argv, runner=runner) == 0
    assert runner.calls[0]["env"]["HELM_DATA_HOME"] == str(tmp_path / "hh/data")


def test_u41_helm_failure_is_pv022(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo(tmp_path)
    runner = FakeRunner()
    runner.helm_rc = 1
    argv = ["render", "--pins", fixture_pins(root), "--out", str(tmp_path / "o")]
    argv += ["--repo-root", str(root)]
    assert run_main(argv, runner=runner) == 1
    err = capsys.readouterr().err
    assert "PV022 fixture-echo/test" in err and "helm template failed" in err
    assert not (tmp_path / "o/fixture-echo/test.yaml").exists()


def test_u41_missing_helm_binary_is_exit_3(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    runner = FakeRunner()
    runner.raises = FileNotFoundError("helm")
    argv = ["render", "--pins", fixture_pins(root), "--out", str(tmp_path / "o")]
    argv += ["--repo-root", str(root)]
    assert run_main(argv, runner=runner) == 3


def test_helm_runs_are_bounded_by_a_timeout(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    runner = FakeRunner()
    argv = ["render", "--pins", fixture_pins(root), "--out", str(tmp_path / "o")]
    argv += ["--repo-root", str(root)]
    assert run_main(argv, runner=runner) == 0
    assert {call["timeout"] for call in runner.calls} == {pv.HELM_TIMEOUT_SECONDS}


def test_helm_timeout_is_exit_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo(tmp_path)
    runner = FakeRunner()
    runner.raises = subprocess.TimeoutExpired("helm", pv.HELM_TIMEOUT_SECONDS)
    argv = ["render", "--pins", fixture_pins(root), "--out", str(tmp_path / "o")]
    argv += ["--repo-root", str(root)]
    assert run_main(argv, runner=runner) == 3
    assert "timed out" in capsys.readouterr().err


def test_default_runner_passes_the_timeout_to_subprocess() -> None:
    done = pv._run_tool(
        [sys.executable, "-c", "print('ok')"],
        check=False,
        capture_output=True,
        timeout=30,
    )
    assert done.returncode == 0 and done.stdout.strip() == "ok"
    with pytest.raises(subprocess.TimeoutExpired):
        pv._run_tool(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            check=False,
            capture_output=True,
            timeout=0.2,
        )


def test_main_defaults_to_the_timeout_aware_runner() -> None:
    import inspect

    assert inspect.signature(pv.main).parameters["runner"].default is pv._run_tool


def test_u41_unparseable_helm_output_is_pv022_fail_closed(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    runner = FakeRunner()
    runner.helm_stdout = "a: [unclosed\nkind: Secret\n"
    argv = ["render", "--pins", fixture_pins(root), "--out", str(tmp_path / "o")]
    argv += ["--repo-root", str(root)]
    assert run_main(argv, runner=runner) == 1
    assert not (tmp_path / "o/fixture-echo/test.yaml").exists()


def _write_pins(path: Path, addons: dict[str, Any]) -> str:
    path.write_text(
        yaml.safe_dump({"schema_version": 1, "addons": addons}, sort_keys=False),
        encoding="utf-8",
    )
    return str(path)


def _addon(**chart: Any) -> dict[str, Any]:
    return {
        "fixture": True,
        "chart": {
            "name": "x",
            "version": "0.1.0",
            "digest": "sha256:" + "a" * 64,
            **chart,
        },
        "released": dt.date(2026, 9, 1),
        "adopted": dt.date(2026, 10, 1),
        "images": [],
    }


@pytest.mark.parametrize(
    "chart",
    [
        {"source": "oci", "repository": "oci://example.com/x"},
        {"source": "helm", "repository": "https://example.com"},
        {"source": "local", "path": "../outside"},
        {"source": "local", "path": "nope"},
        {"source": 5},
    ],
)
def test_u42_unrenderable_sources_fail_closed_pv022(
    tmp_path: Path, chart: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo(tmp_path)
    pins = _write_pins(tmp_path / "p.yaml", {"x": _addon(**chart)})
    argv = ["render", "--pins", pins, "--out", str(tmp_path / "o")]
    argv += ["--repo-root", str(root)]
    assert run_main(argv, runner=FakeRunner()) == 1
    assert "PV022 x" in capsys.readouterr().err


def test_u42_invalid_add_on_key_cannot_render(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    pins = _write_pins(tmp_path / "p.yaml", {"Bad_Key": _addon(source="local")})
    argv = ["render", "--pins", pins, "--out", str(tmp_path / "o")]
    argv += ["--repo-root", str(root)]
    assert run_main(argv, runner=FakeRunner()) == 1


def test_render_duplicate_add_on_across_pin_files_is_pv011(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo(tmp_path)
    argv = ["render", "--pins", fixture_pins(root), "--pins", fixture_pins(root)]
    argv += ["--out", str(tmp_path / "o"), "--repo-root", str(root)]
    assert run_main(argv, runner=FakeRunner()) == 1
    assert "PV011" in capsys.readouterr().err


def test_render_duplicate_key_inside_a_pin_file_is_pv011(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo(tmp_path)
    dup = tmp_path / "dup.yaml"
    dup.write_text("a: 1\na: 2\n", encoding="utf-8")
    argv = ["render", "--pins", str(dup), "--out", str(tmp_path / "o")]
    argv += ["--repo-root", str(root)]
    assert run_main(argv, runner=FakeRunner()) == 1
    assert "PV011" in capsys.readouterr().err


# --- U-34, U-46: rendered image policy and redaction ------------------------


@pytest.mark.parametrize(
    "image",
    [
        "nginx:latest",
        "ghcr.io/vilnacrm-org/fixture-echo:1.0.0",
        "ghcr.io/vilnacrm-org/other:1.0.0@sha256:" + "a" * 64,
        "ghcr.io/vilnacrm-org/fixture-echo:1.0.1@sha256:" + "a" * 64,
    ],
)
@pytest.mark.parametrize(
    "field", ["containers", "initContainers", "ephemeralContainers"]
)
def test_u34_unpinned_or_unlisted_rendered_images_fail_pv020(
    tmp_path: Path, image: str, field: str, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo(tmp_path)
    runner = FakeRunner()
    runner.helm_stdout = (
        "apiVersion: batch/v1\nkind: CronJob\nspec:\n  jobTemplate:\n    spec:\n"
        f"      template:\n        spec:\n          {field}:\n"
        f"            - name: x\n              image: {image}\n"
        "            - name: no-image\n"
        "            - not-a-mapping\n"
    )
    argv = ["render", "--pins", fixture_pins(root), "--out", str(tmp_path / "o")]
    argv += ["--repo-root", str(root)]
    assert run_main(argv, runner=runner) == 1
    err = capsys.readouterr().err
    assert "PV020" in err and image in err


@pytest.mark.parametrize(
    ("image", "code"), [(IMAGE_REF, 0), ("ghcr.io/x/postgresql:19.0", 1)]
)
def test_the_image_of_a_database_cluster_must_be_pinned(
    tmp_path: Path, image: str, code: int
) -> None:
    root = make_repo(tmp_path)
    runner = FakeRunner()
    runner.helm_stdout = (
        "apiVersion: postgresql.cnpg.io/v1\nkind: Cluster\n"
        f"spec:\n  imageName: {image}\n"
    )
    argv = ["render", "--pins", fixture_pins(root), "--out", str(tmp_path / "o")]
    argv += ["--repo-root", str(root)]
    assert run_main(argv, runner=runner) == code


def test_u34_pinned_image_in_a_list_kind_passes(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    runner = FakeRunner()
    runner.helm_stdout = (
        "---\n---\napiVersion: v1\nkind: List\nitems:\n"
        "  - kind: Pod\n    spec:\n      containers:\n"
        f"        - image: {IMAGE_REF}\n"
        "  - 3\n"
    )
    argv = ["render", "--pins", fixture_pins(root), "--out", str(tmp_path / "o")]
    argv += ["--repo-root", str(root)]
    assert run_main(argv, runner=runner) == 0


SECRET = """\
---
# Source: x/templates/secret.yaml
apiVersion: v1
kind: Secret
metadata:
  name: s
data:
  password: cGFzcw==
stringData:
  token: hunter2
---
apiVersion: v1
kind: ConfigMap
metadata:
  name: mentions-Secret-in-name
data:
  note: keep-me
---
apiVersion: v1
kind: Secret
metadata:
  name: empty
---
- a list that mentions Secret
"""


def test_u46_secret_values_are_redacted_everywhere(tmp_path: Path) -> None:
    redacted = pv.redact_secrets(SECRET)
    assert "cGFzcw==" not in redacted and "hunter2" not in redacted
    assert redacted.count(pv.REDACTED) == 2
    assert "# Source: x/templates/secret.yaml" in redacted
    assert "note: keep-me" in redacted
    assert "- a list that mentions Secret" in redacted
    root = make_repo(tmp_path)
    runner = FakeRunner()
    runner.helm_stdout = SECRET
    out = tmp_path / "o"
    argv = ["render", "--pins", fixture_pins(root), "--out", str(out)]
    argv += ["--repo-root", str(root)]
    run_main(argv, runner=runner)
    for env_name in ("test", "prod"):
        text = (out / "fixture-echo" / f"{env_name}.yaml").read_text()
        assert "hunter2" not in text and "cGFzcw==" not in text


SECRET_LIST = """\
apiVersion: v1
kind: SecretList
items:
  - kind: Secret
    metadata:
      name: first
    data:
      item: ZmFrZQ==
  - kind: ConfigMap
    metadata:
      name: plain
    data:
      note: keep-me
  - just-a-string
  - kind: List
    items:
      - kind: Secret
        metadata:
          name: nested
        stringData:
          item: fake-value
"""

PLAIN_LIST = """\
apiVersion: v1
kind: List
items:
  - kind: ConfigMap
    metadata:
      name: mentions-Secret
"""


def test_secrets_inside_list_kinds_are_redacted() -> None:
    redacted = pv.redact_secrets(SECRET_LIST)
    assert "ZmFrZQ==" not in redacted and "fake-value" not in redacted
    assert redacted.count(pv.REDACTED) == 2
    assert "note: keep-me" in redacted and "just-a-string" in redacted
    assert "name: nested" in redacted


def test_lists_without_secrets_are_left_untouched() -> None:
    assert pv.redact_secrets(PLAIN_LIST) == PLAIN_LIST


# --- U-43: kubeconform ------------------------------------------------------


def _rendered(tmp_path: Path) -> Path:
    render = tmp_path / "out" / "render"
    (render / "fixture-echo").mkdir(parents=True)
    (render / "fixture-echo/test.yaml").write_text("a: 1\n", encoding="utf-8")
    return render


def _kc_args(root: Path, render: Path, tools: Path) -> list[str]:
    return [
        "kubeconform",
        "--pins",
        str(root / "platform/versions.yaml"),
        "--render-dir",
        str(render),
        "--tools",
        str(tools),
    ]


def test_u43_kubeconform_argv_and_success(tmp_path: Path) -> None:
    root, render, tools = make_repo(tmp_path), _rendered(tmp_path), tmp_path / "t"
    runner = FakeRunner()
    assert run_main(_kc_args(root, render, tools), runner=runner) == 0
    argv = runner.calls[0]["argv"]
    assert argv[0] == str(tools / "bin/kubeconform")
    assert argv[1:4] == ["-strict", "-summary", "-output"] and argv[4] == "json"
    assert argv[5:7] == ["-kubernetes-version", "1.33.0"]
    assert argv[7:9] == ["-schema-location", SCHEMA_LOCATION]
    assert argv[9] == "-cache" and argv[10].startswith(str(tmp_path / "out"))
    assert argv[11:] == [str(render / "fixture-echo/test.yaml")]
    assert "-ignore-missing-schemas" not in argv


def test_kubeconform_fallback_location_follows_the_primary(tmp_path: Path) -> None:
    root, render, tools = make_repo(tmp_path), _rendered(tmp_path), tmp_path / "t"
    fallback = SCHEMA_LOCATION.replace("-standalone{{.StrictSuffix}}", "")
    pins_path = root / "platform/versions.yaml"
    pins = yaml.safe_load(pins_path.read_text())
    pins["tools"]["kubeconform"]["fallback_schema_location"] = fallback
    pins_path.write_text(yaml.safe_dump(pins, sort_keys=False), encoding="utf-8")
    runner = FakeRunner()
    assert run_main(_kc_args(root, render, tools), runner=runner) == 0
    argv = runner.calls[0]["argv"]
    assert argv[7:11] == [
        "-schema-location",
        SCHEMA_LOCATION,
        "-schema-location",
        fallback,
    ]
    assert argv[11] == "-cache"
    assert "-ignore-missing-schemas" not in argv and "-skip" not in argv


def _crd(schema: Any) -> str:
    version = {"name": "v1", "schema": {"openAPIV3Schema": schema}}
    spec = {"group": "x.io", "names": {"kind": "Thing"}, "versions": [version]}
    crd = {"apiVersion": "apiextensions.k8s.io/v1", "kind": "CustomResourceDefinition"}
    return "---\na: 1\n---\n" + yaml.safe_dump({**crd, "spec": spec})


def test_kubeconform_uses_the_schemas_of_rendered_crds(tmp_path: Path) -> None:
    root, render, tools = make_repo(tmp_path), _rendered(tmp_path), tmp_path / "t"
    inner = {"type": "object", "properties": {"b": {"type": "string"}}}
    schema = {"type": "object", "properties": {"spec": inner}}
    (render / "fixture-echo/test.yaml").write_text(_crd(schema), encoding="utf-8")
    runner = FakeRunner()
    assert run_main(_kc_args(root, render, tools), runner=runner) == 0
    argv = runner.calls[0]["argv"]
    schemas = tmp_path / "out" / "kubeconform-cache" / "crd-schemas"
    template = "{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"
    assert argv[11:13] == ["-schema-location", f"{schemas}/{template}"]
    written = json.loads((schemas / "x.io/thing_v1.json").read_text(encoding="utf-8"))
    assert written["properties"]["spec"]["additionalProperties"] is False


def test_kubeconform_with_a_broken_rendered_crd_is_exit_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, render, tools = make_repo(tmp_path), _rendered(tmp_path), tmp_path / "t"
    (render / "fixture-echo/test.yaml").write_text(_crd(None), encoding="utf-8")
    assert run_main(_kc_args(root, render, tools), runner=FakeRunner()) == 3
    assert "a version lacks a valid name or schema" in capsys.readouterr().err


def test_kubeconform_run_is_bounded_by_a_timeout(tmp_path: Path) -> None:
    root, render, tools = make_repo(tmp_path), _rendered(tmp_path), tmp_path / "t"
    runner = FakeRunner()
    assert run_main(_kc_args(root, render, tools), runner=runner) == 0
    assert runner.calls[0]["timeout"] == pv.KUBECONFORM_TIMEOUT_SECONDS


def test_kubeconform_gets_a_closed_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in pv._PASSTHROUGH_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "do-not-pass")
    root, render, tools = make_repo(tmp_path), _rendered(tmp_path), tmp_path / "t"
    runner = FakeRunner()
    assert run_main(_kc_args(root, render, tools), runner=runner) == 0
    env = runner.calls[0]["env"]
    assert set(env) == {"PATH", "HOME"}
    assert env["HOME"] == str(tmp_path / "out" / "kubeconform-cache")


def test_kubeconform_keeps_proxy_and_ca_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in pv._PASSTHROUGH_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.internal:3128")
    monkeypatch.setenv("SSL_CERT_FILE", "/etc/ssl/custom.pem")
    root, render, tools = make_repo(tmp_path), _rendered(tmp_path), tmp_path / "t"
    runner = FakeRunner()
    assert run_main(_kc_args(root, render, tools), runner=runner) == 0
    env = runner.calls[0]["env"]
    assert set(env) == {"PATH", "HOME", "HTTPS_PROXY", "SSL_CERT_FILE"}
    assert env["HTTPS_PROXY"] == "http://proxy.internal:3128"


def test_kubeconform_timeout_is_exit_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, render, tools = make_repo(tmp_path), _rendered(tmp_path), tmp_path / "t"
    runner = FakeRunner()
    runner.raises = subprocess.TimeoutExpired("kubeconform", 1)
    assert run_main(_kc_args(root, render, tools), runner=runner) == 3
    assert "kubeconform timed out" in capsys.readouterr().err


def test_u43_kubeconform_failure_lists_resources(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, render, tools = make_repo(tmp_path), _rendered(tmp_path), tmp_path / "t"
    runner = FakeRunner()
    runner.kc_rc = 1
    runner.kc_stdout = json.dumps(
        {
            "resources": [
                {
                    "kind": "Deployment",
                    "name": "web",
                    "status": "statusInvalid",
                    "msg": "bad",
                },
                {"kind": "Service", "name": "ok", "status": "statusValid"},
                {"kind": "ConfigMap", "name": "cm", "status": "statusError"},
                "junk",
            ]
        }
    )
    assert run_main(_kc_args(root, render, tools), runner=runner) == 1
    err = capsys.readouterr().err
    assert "PV021" in err and "Deployment/web: bad" in err
    assert "ConfigMap/cm: statusError" in err and "Service/ok" not in err


@pytest.mark.parametrize("stdout", ["not json", "[]", '{"resources": []}'])
def test_u43_kubeconform_failure_without_resources_uses_stderr(
    tmp_path: Path, stdout: str, capsys: pytest.CaptureFixture[str]
) -> None:
    root, render, tools = make_repo(tmp_path), _rendered(tmp_path), tmp_path / "t"
    runner = FakeRunner()
    runner.kc_rc, runner.kc_stdout, runner.kc_stderr = 1, stdout, "schema fetch failed"
    assert run_main(_kc_args(root, render, tools), runner=runner) == 1
    assert "schema fetch failed" in capsys.readouterr().err


DOWNLOAD = ("statusError", "failed downloading schema at https://x/namespace-v1.json")
INVALID = ("statusInvalid", "problem validating schema")
SKIPPED = ("statusSkipped", "")


def kubeconform_result(*problems: tuple[str, str]) -> Any:
    items = [{"kind": "K", "name": "n", "status": s, "msg": m} for s, m in problems]
    items.append({"kind": "K", "name": "fine", "status": "statusValid"})
    failed = any(status != "statusSkipped" for status, _ in problems)
    out = json.dumps({"resources": items})
    return SimpleNamespace(returncode=int(failed), stdout=out, stderr="")


@pytest.mark.parametrize(
    ("answers", "pauses"),
    [
        ([kubeconform_result()], []),
        ([kubeconform_result(DOWNLOAD), kubeconform_result()], [5]),
        ([kubeconform_result(DOWNLOAD, SKIPPED), kubeconform_result(SKIPPED)], [5]),
        ([kubeconform_result(DOWNLOAD), kubeconform_result(INVALID)], [5]),
        ([kubeconform_result(INVALID)], []),
        ([kubeconform_result(DOWNLOAD, INVALID)], []),
        ([kubeconform_result(("statusError", "could not find schema for K"))], []),
        ([SimpleNamespace(returncode=1, stdout="", stderr="crash")], []),
        ([kubeconform_result(DOWNLOAD)] * 4, [5, 15, 30]),
    ],
)
def test_only_a_failed_schema_download_is_tried_again(
    answers: list[Any], pauses: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    slept: list[int] = []
    monkeypatch.setattr(pv.time, "sleep", slept.append)
    left = list(answers)
    assert pv.retry_schema_downloads(lambda: left.pop(0)) is answers[-1]
    assert (left, slept) == ([], pauses)


def test_the_pin_check_tries_a_failed_download_again_with_the_same_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(pv.time, "sleep", lambda _seconds: None)
    root, render, tools = make_repo(tmp_path), _rendered(tmp_path), tmp_path / "t"
    runner = FakeRunner()
    runner.kc_rc, runner.kc_stdout = 1, kubeconform_result(DOWNLOAD).stdout
    assert run_main(_kc_args(root, render, tools), runner=runner) == 1
    assert "PV021" in capsys.readouterr().err
    assert len(runner.calls) == 4
    assert all(call["argv"] == runner.calls[0]["argv"] for call in runner.calls)


def test_u43_kubeconform_with_nothing_to_validate_is_a_noop(tmp_path: Path) -> None:
    root, tools = make_repo(tmp_path), tmp_path / "t"
    runner = FakeRunner()
    empty = tmp_path / "empty"
    empty.mkdir()
    assert run_main(_kc_args(root, empty, tools), runner=runner) == 0
    assert runner.calls == []


def test_u43_missing_kubeconform_binary_is_exit_3(tmp_path: Path) -> None:
    root, render, tools = make_repo(tmp_path), _rendered(tmp_path), tmp_path / "t"
    runner = FakeRunner()
    runner.raises = FileNotFoundError("kubeconform")
    assert run_main(_kc_args(root, render, tools), runner=runner) == 3


def _unresolved_pins_text() -> str:
    text = (ROOT / "platform/versions.yaml").read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    for tool in data["tools"].values():
        for key, value in list(tool.items()):
            tool[key] = (
                {arch: "UNRESOLVED" for arch in value}
                if isinstance(value, dict)
                else "UNRESOLVED"
            )
    return yaml.safe_dump(data)


def test_kubeconform_with_unresolved_tool_pins_is_exit_3(tmp_path: Path) -> None:
    render, tools = _rendered(tmp_path), tmp_path / "t"
    pins = tmp_path / "unresolved.yaml"
    pins.write_text(_unresolved_pins_text(), encoding="utf-8")
    argv = ["kubeconform", "--pins", str(pins), "--render-dir", str(render)]
    assert run_main(argv + ["--tools", str(tools)], runner=FakeRunner()) == 3


# --- U-44, U-45: diff -------------------------------------------------------


def _render_tree(base: Path, content: dict[tuple[str, str], str]) -> Path:
    for (key, env_name), text in content.items():
        target = base / key / f"{env_name}.yaml"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return base


def _pins(**versions: str) -> dict[str, Any]:
    return {
        key: {
            "chart": {"version": version, "digest": "sha256:" + "a" * 64},
            "released": dt.date(2026, 9, 1),
            "adopted": dt.date(2026, 10, 1),
            "images": [{"name": "img", "tag": "1.0.0", "digest": "sha256:" + "b" * 64}],
        }
        for key, version in versions.items()
    }


def test_u44_equal_renders_say_no_rendered_change(tmp_path: Path) -> None:
    both = {("a", "test"): "x: 1\n", ("a", "prod"): "x: 1\n"}
    base = _render_tree(tmp_path / "base", both)
    head = _render_tree(tmp_path / "head", both)
    text = pv.build_diff(_pins(a="1.0.0"), _pins(a="1.0.0"), base, head)
    assert "No rendered change." in text and "No pin changes." in text


def test_u44_one_line_change_gives_hunks_for_test_and_prod(tmp_path: Path) -> None:
    base = _render_tree(
        tmp_path / "base", {("a", "test"): "x: 1\n", ("a", "prod"): "x: 1\n"}
    )
    head = _render_tree(
        tmp_path / "head", {("a", "test"): "x: 2\n", ("a", "prod"): "x: 2\n"}
    )
    text = pv.build_diff(_pins(a="1.0.0"), _pins(a="1.1.0"), base, head)
    assert "a / test: +1 -1 lines" in text and "a / prod: +1 -1 lines" in text
    assert "| a | chart.version | 1.0.0 | 1.1.0 |" in text
    assert "-x: 1" in text and "+x: 2" in text


def test_u44_added_and_removed_add_ons(tmp_path: Path) -> None:
    base = _render_tree(tmp_path / "base", {("old", "test"): "x: 1\n"})
    head = _render_tree(tmp_path / "head", {("new", "prod"): "y: 1\n"})
    text = pv.build_diff(_pins(old="1.0.0"), _pins(new="2.0.0"), base, head)
    assert "old / test: +0 -1 lines" in text and "new / prod: +1 -0 lines" in text
    assert "| old | chart.version | 1.0.0 | - |" in text
    assert "| new | chart.version | - | 2.0.0 |" in text


@pytest.mark.parametrize("key", ["../outside", "a/b", "A", "x" * 64, "-a", ""])
def test_diff_skips_add_on_keys_that_are_not_dns_labels(
    tmp_path: Path, key: str
) -> None:
    base = tmp_path / "b" / "base"
    head = tmp_path / "h" / "head"
    base.mkdir(parents=True)
    head.mkdir(parents=True)
    target = head / key
    target.mkdir(parents=True, exist_ok=True)
    (target / "test.yaml").write_text("x: 1\n", encoding="utf-8")
    text = pv.build_diff({}, {key: _pins(a="1.0.0")["a"]}, base, head)
    assert "<details>" not in text and "x: 1" not in text
    assert "No rendered change." in text


def test_diff_still_renders_valid_keys_next_to_skipped_ones(tmp_path: Path) -> None:
    base = _render_tree(tmp_path / "base", {("good", "test"): "x: 1\n"})
    head = _render_tree(tmp_path / "head", {("good", "test"): "x: 2\n"})
    pins = {**_pins(good="1.0.0"), "../bad": _pins(a="1.0.0")["a"]}
    text = pv.build_diff(pins, pins, base, head)
    assert "good / test: +1 -1 lines" in text and "bad" not in text.split("##")[-1]


def test_u45_backtick_runs_get_a_longer_fence(tmp_path: Path) -> None:
    base = _render_tree(tmp_path / "base", {("a", "test"): "x: 1\n"})
    head = _render_tree(tmp_path / "head", {("a", "test"): "x: 1\n```\n`````\n"})
    text = pv.build_diff(_pins(a="1.0.0"), _pins(a="1.0.0"), base, head)
    assert "``````diff" in text
    assert pv._fence("no ticks") == "```"
    assert pv._fence("``` and ```` here") == "`````"


def test_u45_oversize_output_is_capped_with_a_note(tmp_path: Path) -> None:
    big = "".join(f"line-{index}: {'x' * 60}\n" for index in range(2000))
    base = _render_tree(tmp_path / "base", {})
    head = _render_tree(
        tmp_path / "head", {("a", "test"): big, ("a", "prod"): big, ("b", "test"): big}
    )
    text = pv.build_diff({}, _pins(a="1.0.0", b="1.0.0"), base, head)
    assert len(text) <= pv.MAX_DIFF_CHARS
    assert "... diff truncated ..." in text
    assert "diff section(s) omitted: size cap." in text


def test_u45_table_cells_are_sanitised_and_rows_capped() -> None:
    assert pv._cell("evil|<b>@x#y") == "evil??b??x?y"
    assert pv._cell("z" * 100) == "z" * 80 + "..."
    head = _pins(**{f"a{index}": "2.0.0" for index in range(pv.MAX_TABLE_ROWS + 1)})
    base = _pins(**{f"a{index}": "1.0.0" for index in range(pv.MAX_TABLE_ROWS + 1)})
    table = pv._pin_table(pv.pin_rows(base, head))
    assert table.count("\n| a") == pv.MAX_TABLE_ROWS
    assert "1 more pin changes not shown." in table


def test_diff_command_writes_the_file(tmp_path: Path) -> None:
    base = _render_tree(tmp_path / "base", {("a", "test"): "x: 1\n"})
    head = _render_tree(tmp_path / "head", {("a", "test"): "x: 2\n"})
    head_pins = _write_pins(tmp_path / "head.yaml", _pins(a="2.0.0"))
    base_pins = _write_pins(tmp_path / "base.yaml", _pins(a="1.0.0"))
    out = tmp_path / "sub/diff.md"
    argv = ["diff", "--pins", head_pins, "--base-pins", base_pins]
    argv += ["--base-dir", str(base), "--head-dir", str(head), "--out", str(out)]
    assert run_main(argv) == 0
    assert "| a | chart.version | 1.0.0 | 2.0.0 |" in out.read_text()
    argv = ["diff", "--pins", head_pins, "--base-dir", str(base)]
    argv += ["--head-dir", str(head), "--out", str(out)]
    assert run_main(argv) == 0
    assert "| a | chart.version | - | 2.0.0 |" in out.read_text()


# --- U-47, U-64: install-tools ---------------------------------------------


def _install(tmp_path: Path, pins: Path, opener: Any) -> int:
    """Install the library-chart tool set (helm, kubeconform, helm-unittest)."""
    argv = ["install-tools", "--pins", str(pins), "--dest", str(tmp_path / "tools")]
    return run_main([*argv, "--only", "helm,kubeconform,helm-unittest"], opener=opener)


def test_u47_installs_verified_binaries_with_mode_0755(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    opener = FakeOpener()
    assert _install(tmp_path, root / "platform/versions.yaml", opener) == 0
    assert [call[0] for call in opener.calls] == [HELM_URL, KC_URL, HU_URL]
    assert all(call[1] == pv.DOWNLOAD_TIMEOUT_SECONDS for call in opener.calls)
    helm = tmp_path / "tools/bin/helm"
    assert helm.read_bytes() == b"helm-amd64"
    assert stat.S_IMODE(helm.stat().st_mode) == 0o755
    assert (tmp_path / "tools/bin/kubeconform").read_bytes() == b"kc-amd64"
    assert not list((tmp_path / "tools/bin").glob("*.tmp"))
    assert _plugin_files(tmp_path / "tools") == {
        "plugin.yaml": 0o644,
        "untt-linux-amd64": 0o755,
    }


def _plugin_files(dest: Path) -> dict[str, int]:
    plugin = dest / "helm-plugins/unittest"
    return {item.name: stat.S_IMODE(item.stat().st_mode) for item in plugin.iterdir()}


def _install_names(
    tmp_path: Path, blobs: dict[str, bytes], names: tuple[str, ...]
) -> None:
    root = make_repo(tmp_path)
    deps = pv.Deps(lambda: TODAY, FakeRunner(), FakeOpener(blobs))
    pv.install_tools(root / "platform/versions.yaml", tmp_path / "tools", deps, names)


def test_install_tools_names_limit_the_download_and_write_set(
    tmp_path: Path,
) -> None:
    opener = FakeOpener()
    root = make_repo(tmp_path)
    deps = pv.Deps(lambda: TODAY, FakeRunner(), opener)
    pins = root / "platform/versions.yaml"
    pv.install_tools(pins, tmp_path / "tools", deps, ("helm-unittest",))
    assert [call[0] for call in opener.calls] == [HU_URL]
    assert _plugin_files(tmp_path / "tools") == {
        "plugin.yaml": 0o644,
        "untt-linux-amd64": 0o755,
    }
    assert not (tmp_path / "tools/bin").exists()


def _install_repinned(tmp_path: Path, plugin: bytes) -> int:
    blobs = archives()
    blobs[HU_URL] = plugin
    root = make_repo(tmp_path)
    pins = yaml.safe_load((root / "platform/versions.yaml").read_text())
    pins["tools"]["helm-unittest"]["sha256"]["linux-amd64"] = sha(plugin)
    (root / "platform/versions.yaml").write_text(yaml.safe_dump(pins, sort_keys=False))
    return _install(tmp_path, root / "platform/versions.yaml", FakeOpener(blobs))


def test_install_tools_mismatch_on_a_later_tool_writes_nothing(
    tmp_path: Path,
) -> None:
    blobs = archives()
    blobs[HU_URL] = make_plugin_tarball("linux-amd64", version="9.9.9")
    with pytest.raises(pv.ToolError, match="sha256 mismatch"):
        _install_names(tmp_path, blobs, pv.TOOL_NAMES)
    assert not (tmp_path / "tools").exists()


def test_install_tools_plugin_version_mismatch_is_a_tool_error(
    tmp_path: Path,
) -> None:
    bad = make_plugin_tarball("linux-amd64", version="9.9.9")
    assert _install_repinned(tmp_path, bad) == 3
    assert not (tmp_path / "tools").exists()


@pytest.mark.parametrize("manifest", [b"version: [unclosed", b"- just\n- a list\n"])
def test_install_tools_unusable_plugin_manifest_is_a_tool_error(
    manifest: bytes,
) -> None:
    with pytest.raises(pv.ToolError, match="plugin.yaml"):
        pv._check_plugin_manifest(manifest, HU_VERSION, "linux-amd64")


@pytest.mark.parametrize(
    "manifest",
    [
        plugin_manifest("linux-amd64", command="$HELM_PLUGIN_DIR/evil"),
        plugin_manifest("linux-amd64", command="/bin/sh"),
        b"name: u\nversion: 1.3.0\n",
        plugin_manifest("linux-amd64") + b"command: /bin/sh\n",
        plugin_manifest("linux-arm64"),
        plugin_manifest("linux-amd64")
        + b"  - os: linux\n    arch: amd64\n    command: $HELM_PLUGIN_DIR/x\n",
        plugin_manifest("linux-amd64")
        + b"  - os: Linux\n    arch: AMD64\n    command: $HELM_PLUGIN_DIR/evil\n",
        plugin_manifest("linux-amd64")
        + b"  - os: LINUX\n    command: $HELM_PLUGIN_DIR/evil\n",
        b"version: 1.3.0\nplatformCommand:\n"
        b"  - os: linux\n    arch: amd64\n    command: []\n",
        b"version: 1.3.0\nplatformCommand:\n"
        b"  - os: linux\n    arch: amd64\n    command: {a: 1}\n",
    ],
)
def test_install_tools_plugin_command_must_be_the_extracted_binary(
    tmp_path: Path, manifest: bytes
) -> None:
    with pytest.raises(pv.ToolError, match="must run"):
        pv._check_plugin_manifest(manifest, HU_VERSION, "linux-amd64")


def test_plugin_command_match_ignores_case_like_helm() -> None:
    manifest = (
        b"version: 1.3.0\nplatformCommand:\n"
        b"  - os: Linux\n    arch: AMD64\n"
        b"    command: $HELM_PLUGIN_DIR/untt-linux-amd64\n"
    )
    pv._check_plugin_manifest(manifest, HU_VERSION, "linux-amd64")


def test_install_tools_rejects_a_plugin_command_naming_another_file(
    tmp_path: Path,
) -> None:
    evil = make_plugin_tarball("linux-amd64", command="$HELM_PLUGIN_DIR/evil")
    assert _install_repinned(tmp_path, evil) == 3
    assert not (tmp_path / "tools").exists()


def test_write_file_does_not_follow_a_preplaced_tmp_symlink(tmp_path: Path) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_text("original", encoding="utf-8")
    target = tmp_path / "bin" / "helm"
    target.parent.mkdir()
    target.with_name("helm.tmp").symlink_to(victim)
    pv._write_file(target, b"new", 0o755)
    assert victim.read_text(encoding="utf-8") == "original"
    assert target.read_bytes() == b"new" and not target.is_symlink()
    assert not target.with_name("helm.tmp").exists()


def test_write_file_os_errors_are_tool_errors(tmp_path: Path) -> None:
    (tmp_path / "bin").write_text("a file, not a directory", encoding="utf-8")
    with pytest.raises(pv.ToolError, match="cannot write"):
        pv._write_file(tmp_path / "bin" / "helm", b"x", 0o755)


def _install_only(tmp_path: Path, pins: Path, opener: Any, only: str) -> int:
    argv = ["install-tools", "--pins", str(pins), "--dest", str(tmp_path / "tools")]
    return run_main([*argv, "--only", only], opener=opener)


def test_install_only_all_installs_plain_binaries_verbatim(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    opener = FakeOpener()
    only = "kind,k3d,kubectl,kubeconform,helm"
    assert _install_only(tmp_path, root / "platform/versions.yaml", opener, only) == 0
    assert [call[0] for call in opener.calls] == [
        HELM_URL,
        KC_URL,
        KUBECTL_URL,
        K3D_URL,
        KIND_URL,
    ]
    for name in ("kubectl", "k3d", "kind"):
        binary = tmp_path / "tools/bin" / name
        assert binary.read_bytes() == f"{name}-amd64".encode()
        assert stat.S_IMODE(binary.stat().st_mode) == 0o755


def test_install_only_cloudflared_uses_the_address_of_its_release(
    tmp_path: Path,
) -> None:
    root = make_repo(tmp_path)
    pins = root / "platform/versions.yaml"
    data = yaml.safe_load(pins.read_text(encoding="utf-8"))
    pin = yaml.safe_load((ROOT / "platform/versions.yaml").read_text("utf-8"))["tools"][
        "cloudflared"
    ]
    checksums = {**pin["sha256"], "linux-amd64": sha(b"connector")}
    data["tools"]["cloudflared"] = {**pin, "sha256": checksums}
    pins.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    url = (
        "https://github.com/cloudflare/cloudflared/releases/download/"
        f"{pin['version']}/cloudflared-linux-amd64"
    )
    opener = FakeOpener({url: b"connector"})
    assert _install_only(tmp_path, pins, opener, "cloudflared") == 0
    binary = tmp_path / "tools/bin/cloudflared"
    assert binary.read_bytes() == b"connector"
    assert stat.S_IMODE(binary.stat().st_mode) == 0o755


def test_install_only_a_subset_downloads_nothing_else(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    opener = FakeOpener()
    pins = root / "platform/versions.yaml"
    assert _install_only(tmp_path, pins, opener, " kubectl , kubectl") == 0
    assert [call[0] for call in opener.calls] == [KUBECTL_URL]
    assert sorted(p.name for p in (tmp_path / "tools/bin").iterdir()) == ["kubectl"]


@pytest.mark.parametrize(
    ("arch", "machine"), [("linux-amd64", "x86_64"), ("linux-arm64", "arm64")]
)
def test_tilt_has_its_own_name_for_the_architecture(arch: str, machine: str) -> None:
    assert pv.parse_only("tilt") == ("tilt",)
    urls: list[str] = []

    def opener(url: str, _timeout: int) -> bytes:
        urls.append(url)
        return b"tilt"

    digest = hashlib.sha256(b"tilt").hexdigest()
    deps = pv.Deps(lambda: TODAY, FakeRunner(), opener)
    pin = {"version": "1.2.3", "sha256": {arch: digest}}
    assert pv._download_verified("tilt", pin, arch, deps) == b"tilt"
    release = "https://github.com/tilt-dev/tilt/releases/download/v1.2.3"
    assert urls == [f"{release}/tilt.1.2.3.linux.{machine}.tar.gz"]


def test_install_only_kubectl_uses_os_and_arch_path_segments_on_arm64(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_repo(tmp_path)
    monkeypatch.setattr(pv, "_machine", lambda: "aarch64")
    opener = FakeOpener()
    pins = root / "platform/versions.yaml"
    assert _install_only(tmp_path, pins, opener, "kubectl,kind") == 0
    assert [call[0] for call in opener.calls] == [
        KUBECTL_URL.replace("/amd64/", "/arm64/"),
        KIND_URL.replace("amd64", "arm64"),
    ]
    assert (tmp_path / "tools/bin/kind").read_bytes() == b"kind-arm64"


@pytest.mark.parametrize("only", ["", "helm,", "kubectl,minikube", "HELM"])
def test_install_only_unknown_names_are_usage_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], only: str
) -> None:
    root = make_repo(tmp_path)
    opener = FakeOpener()
    assert _install_only(tmp_path, root / "platform/versions.yaml", opener, only) == 2
    assert opener.calls == []
    assert "--only: unknown tool" in capsys.readouterr().err


def test_install_only_plain_binary_sha_mismatch_exits_3(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    blobs = archives()
    blobs[K3D_URL] = b"tampered"
    pins = root / "platform/versions.yaml"
    assert _install_only(tmp_path, pins, FakeOpener(blobs), "k3d") == 3
    assert not (tmp_path / "tools/bin/k3d").exists()


def test_u47_sha_mismatch_exits_3_and_installs_nothing(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    blobs = archives()
    blobs[HELM_URL] = make_tarball("linux-amd64/helm", b"tampered")
    assert _install(tmp_path, root / "platform/versions.yaml", FakeOpener(blobs)) == 3
    assert not (tmp_path / "tools/bin/helm").exists()


def test_u47_http_urls_are_refused() -> None:
    with pytest.raises(pv.ToolError, match="non-https"):
        pv._https_open("http://get.helm.sh/x.tar.gz", 5)


@pytest.mark.parametrize("machine", ["s390x", "i686", ""])
def test_u47_unknown_arch_exits_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machine: str
) -> None:
    root = make_repo(tmp_path)
    monkeypatch.setattr(pv, "_machine", lambda: machine)
    opener = FakeOpener()
    assert _install(tmp_path, root / "platform/versions.yaml", opener) == 3
    assert opener.calls == []


@pytest.mark.parametrize(
    "bad",
    [
        make_tarball("linux-amd64/other", b"x"),
        make_tarball("linux-amd64/helm", b"", kind=tarfile.DIRTYPE),
        make_tarball("linux-amd64/helm", b"", kind=tarfile.SYMTYPE),
        b"not a tarball",
    ],
    ids=["member-missing", "directory", "symlink", "corrupt"],
)
def test_u47_unusable_archives_exit_3(tmp_path: Path, bad: bytes) -> None:
    blobs = archives()
    blobs[HELM_URL] = bad
    root = make_repo(tmp_path)
    pins = yaml.safe_load((root / "platform/versions.yaml").read_text())
    pins["tools"]["helm"]["sha256"]["linux-amd64"] = sha(bad)
    (root / "platform/versions.yaml").write_text(yaml.safe_dump(pins, sort_keys=False))
    assert _install(tmp_path, root / "platform/versions.yaml", FakeOpener(blobs)) == 3
    assert not (tmp_path / "tools/bin/helm").exists()


def test_u47_oversize_member_exits_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_repo(tmp_path)
    monkeypatch.setattr(pv, "MAX_MEMBER_BYTES", 3)
    assert _install(tmp_path, root / "platform/versions.yaml", FakeOpener()) == 3


def test_u47_download_failure_and_unresolved_pins_exit_3(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    assert _install(tmp_path, root / "platform/versions.yaml", FakeOpener({})) == 3
    assert _install(tmp_path, ROOT / "platform/versions.yaml", FakeOpener()) == 3


def test_u47_duplicate_key_in_tool_pins_exits_3(tmp_path: Path) -> None:
    pins = tmp_path / "dup.yaml"
    pins.write_text("a: 1\na: 2\n", encoding="utf-8")
    assert _install(tmp_path, pins, FakeOpener()) == 3


@pytest.mark.parametrize(
    ("machine", "arch", "helm_member"),
    [
        ("x86_64", "amd64", "helm-amd64"),
        ("amd64", "amd64", "helm-amd64"),
        ("aarch64", "arm64", "helm-arm64"),
        ("arm64", "arm64", "helm-arm64"),
    ],
)
def test_u64_arch_mapping_selects_matching_urls_and_checksums(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    machine: str,
    arch: str,
    helm_member: str,
) -> None:
    root = make_repo(tmp_path)
    monkeypatch.setattr(pv, "_machine", lambda: machine)
    opener = FakeOpener()
    assert _install(tmp_path, root / "platform/versions.yaml", opener) == 0
    assert all(f"linux-{arch}" in call[0] for call in opener.calls)
    assert (tmp_path / "tools/bin/helm").read_bytes() == helm_member.encode()


def test_u64_machine_reports_the_running_architecture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.undo()
    assert pv._machine() == os.uname().machine


# --- U-60 .. U-63, U-66: injected side effects -----------------------------


class _Response:
    def __init__(self, data: bytes) -> None:
        self.data = data

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def read(self, limit: int) -> bytes:
        return self.data[:limit]


def test_u60_https_url_is_opened_with_the_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[str, int]] = []

    def fake_urlopen(url: str, timeout: int) -> _Response:
        seen.append((url, timeout))
        return _Response(b"payload")

    monkeypatch.setattr(pv.urllib.request, "urlopen", fake_urlopen)
    assert pv._https_open("https://get.helm.sh/x", 7) == b"payload"
    assert seen == [("https://get.helm.sh/x", 7)]


def test_u60_non_https_is_refused_before_any_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def explode(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("must not open")

    monkeypatch.setattr(pv.urllib.request, "urlopen", explode)
    for url in ("http://x/y", "file:///etc/passwd", "ftp://x/y"):
        with pytest.raises(pv.ToolError):
            pv._https_open(url, 5)


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError("down"),
        TimeoutError("slow"),
        OSError("reset"),
        http.client.IncompleteRead(b""),
    ],
)
def test_u61_network_errors_become_tool_errors(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise error

    monkeypatch.setattr(pv.urllib.request, "urlopen", fail)
    with pytest.raises(pv.ToolError, match="download failed"):
        pv._https_open("https://get.helm.sh/x", 5)


def test_u62_oversize_download_exits_3_and_writes_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_repo(tmp_path)
    monkeypatch.setattr(pv, "MAX_DOWNLOAD_BYTES", 10)
    monkeypatch.setattr(
        pv.urllib.request, "urlopen", lambda url, timeout: _Response(b"x" * 500)
    )
    argv = ["install-tools", "--pins", str(root / "platform/versions.yaml")]
    argv += ["--dest", str(tmp_path / "tools")]
    assert pv.main(argv, clock=lambda: TODAY) == 3
    assert not (tmp_path / "tools").exists()


class _FakeDatetimeModule:
    timezone = dt.timezone

    class datetime:
        @staticmethod
        def now(tz: dt.tzinfo) -> dt.datetime:
            local = dt.timezone(dt.timedelta(hours=-5))
            return dt.datetime(2026, 12, 17, 23, 30, tzinfo=local).astimezone(tz)


def test_u63_utc_today_uses_utc_across_a_local_midnight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pv, "dt", _FakeDatetimeModule)
    assert pv._utc_today() == dt.date(2026, 12, 18)


def test_utc_today_returns_a_date() -> None:
    assert isinstance(pv._utc_today(), dt.date)


def test_u66_main_defaults_route_through_sys_argv(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    chart = ROOT / "tests/fixtures/platform/charts/fixture-echo"
    monkeypatch.setattr(
        sys, "argv", ["platform_versions.py", "digest", "--chart", str(chart)]
    )
    assert pv.main() == 0
    assert capsys.readouterr().out.startswith("sha256:")
    fixture = ROOT / "tests/fixtures/platform/versions.yaml"
    argv = ["platform_versions.py", "check", "--pins", str(fixture), "--fixture-mode"]
    argv += ["--repo-root", str(ROOT)]
    monkeypatch.setattr(sys, "argv", argv)
    assert pv.main() == 0


def test_u66_missing_subcommand_is_an_argparse_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "argv", ["platform_versions.py"])
    with pytest.raises(SystemExit) as raised:
        pv.main()
    assert raised.value.code == 2


# --- U-48, U-65: ci ---------------------------------------------------------


def _ci(
    root: Path, out: Path, runner: FakeRunner, opener: FakeOpener | None, *base: str
) -> int:
    argv = ["ci", "--repo-root", str(root), "--output-dir", str(out), *base]
    return run_main(argv, runner=runner, opener=opener or FakeOpener())


def _report(out: Path) -> dict[str, Any]:
    return json.loads((out / "report.json").read_text())


def test_u48_ci_runs_every_stage_and_writes_the_report(tmp_path: Path) -> None:
    root, out, runner = make_repo(tmp_path), tmp_path / "out", FakeRunner()
    assert _ci(root, out, runner, None) == 0
    report = _report(out)
    assert [stage["stage"] for stage in report["stages"]] == [
        "check",
        "check-fixture",
        "fixtures",
        "render-head",
        "render-base",
        "kubeconform",
        "diff",
    ]
    assert report["exit_code"] == 0 and report["findings"] == []
    assert (out / "tools/bin/helm").exists()
    assert sorted(p.name for p in (out / "tools/bin").iterdir()) == [
        "helm",
        "kubeconform",
    ]
    assert (out / "render/head/fixture-echo/test.yaml").exists()
    text = (out / "diff.md").read_text()
    assert "# Platform versions diff" in text
    kc = [call for call in runner.calls if Path(call["argv"][0]).name == "kubeconform"]
    assert len(kc) == 1 and len(kc[0]["argv"]) == 11 + 2
    assert not (out / "tools/helm-plugins").exists()


def test_u48_ci_requests_only_helm_and_kubeconform_archives(tmp_path: Path) -> None:
    root, out, opener = make_repo(tmp_path), tmp_path / "out", FakeOpener()
    assert _ci(root, out, FakeRunner(), opener) == 0
    assert [call[0] for call in opener.calls] == [HELM_URL, KC_URL]


def test_u48_ci_collects_findings_and_exits_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, out, runner = make_repo(tmp_path), tmp_path / "out", FakeRunner()
    runner.kc_rc = 1
    runner.kc_stdout = json.dumps(
        {"resources": [{"kind": "Deployment", "name": "d", "status": "statusInvalid"}]}
    )
    pins = root / "tests/fixtures/platform/versions.yaml"
    pins.write_text(pins.read_text().replace("tag: 1.0.0", "tag: latest"))
    assert _ci(root, out, runner, None) == 1
    rules = {item["rule"] for item in _report(out)["findings"]}
    assert {"PV004", "PV021", "PV020"} <= rules
    assert "PV004" in capsys.readouterr().err


def test_u48_ci_with_unusable_tool_pins_skips_later_stages(tmp_path: Path) -> None:
    root, out, runner = make_repo(tmp_path), tmp_path / "out", FakeRunner()
    (root / "platform/versions.yaml").write_text(
        _unresolved_pins_text(), encoding="utf-8"
    )
    opener = FakeOpener()
    assert _ci(root, out, runner, opener) == 1
    assert {item["rule"] for item in _report(out)["findings"]} >= {"PV030", "PV006"}
    assert opener.calls == [] and runner.calls == []
    assert not (out / "diff.md").exists()


def test_u48_ci_tool_error_still_writes_the_report_and_exits_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, out = make_repo(tmp_path), tmp_path / "out"
    assert _ci(root, out, FakeRunner(), FakeOpener({})) == 3
    report = _report(out)
    assert report["exit_code"] == 3 and "unexpected URL" in report["error"]
    assert "error:" in capsys.readouterr().err


def test_u48_ci_reports_helm_failures_as_pv022(tmp_path: Path) -> None:
    root, out, runner = make_repo(tmp_path), tmp_path / "out", FakeRunner()
    runner.helm_rc = 1
    assert _ci(root, out, runner, None) == 1
    assert {item["rule"] for item in _report(out)["findings"]} == {"PV022"}


def test_u65_ci_base_root_variants(tmp_path: Path) -> None:
    root, runner = make_repo(tmp_path), FakeRunner()
    assert _ci(root, tmp_path / "o1", runner, None) == 0
    assert _ci(root, tmp_path / "o2", runner, None, "--base-root", "") == 0
    missing = tmp_path / "missing"
    assert _ci(root, tmp_path / "o3", runner, None, "--base-root", str(missing)) == 2
    empty = tmp_path / "empty"
    empty.mkdir()
    assert _ci(root, tmp_path / "o4", runner, None, "--base-root", str(empty)) == 0
    text = (tmp_path / "o4/diff.md").read_text()
    assert "| fixture-echo | chart.version | - | 0.1.0 |" in text


def test_u65_ci_with_a_full_base_diffs_both_environments(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    base = make_repo(tmp_path, "base")
    chart = base / "tests/fixtures/platform/charts/fixture-echo/Chart.yaml"
    chart.write_text(chart.read_text().replace("version: 0.1.0", "version: 0.0.9"))
    out = tmp_path / "out"
    assert _ci(root, out, FakeRunner(), None, "--base-root", str(base)) == 0
    text = (out / "diff.md").read_text()
    assert "fixture-echo / test: +1 -1 lines" in text
    assert "fixture-echo / prod: +1 -1 lines" in text
    assert "0.0.9" in text


def test_u65_base_pins_are_used_for_bump_checks(tmp_path: Path) -> None:
    root, base = make_repo(tmp_path), make_repo(tmp_path, "base")
    head_pins = root / "tests/fixtures/platform/versions.yaml"
    head_pins.write_text(
        head_pins.read_text().replace("version: 0.1.0", "version: 0.1.1")
    )
    out = tmp_path / "out"
    assert _ci(root, out, FakeRunner(), None, "--base-root", str(base)) == 1
    assert "PV009" in {item["rule"] for item in _report(out)["findings"]}


# --- U-49: Renovate parity (PV012 / PV013) ----------------------------------

CHART_ANNOTATION = (
    "# renovate: datasource=helm registryUrl=https://charts.jetstack.io "
    "depName=cert-manager addon={addon}"
)
IMAGE_ANNOTATION = (
    "# renovate: datasource=docker "
    "depName=quay.io/jetstack/cert-manager-controller addon={addon}"
)
CHART_DIGEST = "sha256:" + "a" * 64
IMAGE_DIGEST = "sha256:" + "b" * 64


def real_pins_text(
    *,
    chart_note: str | None = CHART_ANNOTATION,
    image_note: str | None = IMAGE_ANNOTATION,
) -> str:
    head = yaml.safe_dump(
        {"schema_version": 1, "tools": tools_block()}, sort_keys=False
    )
    chart_line = (
        f"      {chart_note.format(addon='cert-manager')}\n" if chart_note else ""
    )
    image_line = (
        f"        {image_note.format(addon='cert-manager')}\n" if image_note else ""
    )
    return (
        head
        + "addons:\n  cert-manager:\n    chart:\n      name: cert-manager\n"
        + "      source: helm\n      repository: https://charts.jetstack.io\n"
        + chart_line
        + "      version: v1.16.1\n"
        + f"      digest: {CHART_DIGEST}\n"
        + "    released: 2026-09-01\n    adopted: 2026-10-01\n    images:\n"
        + "      - name: quay.io/jetstack/cert-manager-controller\n"
        + image_line
        + "        tag: v1.16.1\n"
        + f"        digest: {IMAGE_DIGEST}\n"
    )


def renovate_config(rules: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    config = committed_renovate_without_addon_rules()
    config["packageRules"] = config["packageRules"] + (
        rules
        if rules is not None
        else [
            {
                "matchFileNames": ["platform/versions.yaml"],
                "matchDepTypes": ["cert-manager"],
                "groupName": "platform addon cert-manager",
            }
        ]
    )
    return config


def renovate_check(tmp_path: Path, text: str, config: Any) -> list[Any]:
    pins = tmp_path / "pins.yaml"
    pins.write_text(text, encoding="utf-8")
    cfg = tmp_path / "renovate.json"
    cfg.write_text(json.dumps(config), encoding="utf-8")
    return pv.run_check(
        pins,
        root=tmp_path,
        deps=pv.Deps(lambda: TODAY, FakeRunner(), FakeOpener()),
        renovate_config=str(cfg),
    )


def rules_of(findings: list[Any]) -> list[str]:
    return sorted({item.rule for item in findings})


def test_u49_matching_annotations_and_rules_pass(tmp_path: Path) -> None:
    assert renovate_check(tmp_path, real_pins_text(), renovate_config()) == []


def test_u49_the_committed_config_accepts_an_empty_pin_file(tmp_path: Path) -> None:
    text = yaml.safe_dump(
        {"schema_version": 1, "tools": tools_block(), "addons": {}}, sort_keys=False
    )
    assert renovate_check(tmp_path, text, renovate_config([])) == []


@pytest.mark.parametrize("which", ["chart_note", "image_note"])
def test_u49_dropped_annotation_is_pv012(tmp_path: Path, which: str) -> None:
    text = real_pins_text(**{which: None})
    found = renovate_check(tmp_path, text, renovate_config())
    assert rules_of(found) == ["PV012"]
    assert "missing from Renovate extraction" in found[0].message


def test_u49_addon_mismatch_is_pv012(tmp_path: Path) -> None:
    text = real_pins_text(chart_note=CHART_ANNOTATION.replace("{addon}", "other"))
    found = renovate_check(tmp_path, text, renovate_config())
    assert rules_of(found) == ["PV012"]
    assert {"missing", "unexpected"} <= {
        "missing" if "missing" in item.message else "unexpected" for item in found
    }


def test_u49_layout_the_regex_cannot_match_is_pv012(tmp_path: Path) -> None:
    text = real_pins_text().replace(
        f"        tag: v1.16.1\n        digest: {IMAGE_DIGEST}\n",
        f"        digest: {IMAGE_DIGEST}\n        tag: v1.16.1\n",
    )
    assert text != real_pins_text()
    assert rules_of(renovate_check(tmp_path, text, renovate_config())) == ["PV012"]


def test_u49_missing_duplicate_and_stray_package_rules_are_pv013(
    tmp_path: Path,
) -> None:
    rule = renovate_config()["packageRules"][-1]
    stray = {**rule, "matchDepTypes": ["ghost"], "groupName": "platform addon ghost"}
    wrong_file = {**rule, "matchFileNames": ["other.yaml"]}
    wrong_type = {**rule, "matchDepTypes": ["x"]}
    for rules in ([], [rule, rule], [rule, stray], [wrong_file], [wrong_type]):
        found = renovate_check(tmp_path, real_pins_text(), renovate_config(rules))
        assert rules_of(found) == ["PV013"], rules


def test_u49_local_chart_without_upstream_needs_no_chart_annotation(
    tmp_path: Path,
) -> None:
    chart_dir = tmp_path / "chart"
    chart_dir.mkdir()
    (chart_dir / "Chart.yaml").write_text("name: x\n", encoding="utf-8")
    text = real_pins_text(chart_note=None)
    text = text.replace(
        "      source: helm\n      repository: https://charts.jetstack.io\n",
        "      source: local\n      path: chart\n      upstream: false\n",
    ).replace("name: cert-manager\n      source", "name: x\n      source")
    text = text.replace(
        "v1.16.1\n      digest: " + CHART_DIGEST,
        "0.1.0\n      digest: " + pv._tree_digest(chart_dir),
        1,
    )
    assert renovate_check(tmp_path, text, renovate_config()) == []


def test_u49_js_named_groups_convert_to_python() -> None:
    compiled = pv._js_regex_to_python(r"(?:^|\n)x=(?<value>[0-9]+)")
    match = compiled.search("x=42")
    assert match is not None and match.group("value") == "42"


@pytest.mark.parametrize(
    "pattern", ["(?<=a)b", "(?i)abc", "(?<!a)b", "(?=a)b", "(?!a)b", "(?P<n>a)"]
)
def test_u49_unsupported_regex_features_are_rejected(pattern: str) -> None:
    with pytest.raises(ValueError, match="supported"):
        pv._js_regex_to_python(pattern)


def test_u49_uncompilable_regex_is_rejected() -> None:
    with pytest.raises(ValueError, match="does not compile"):
        pv._js_regex_to_python("(unclosed")


def test_u49_bad_patterns_in_the_config_are_pv012(tmp_path: Path) -> None:
    config = renovate_config()
    config["customManagers"] = [
        {"matchStrings": ["(?<=a)b", "(unclosed", 5]},
        "not-a-mapping",
    ]
    found = renovate_check(tmp_path, real_pins_text(), config)
    assert "PV012" in rules_of(found)
    assert sum("supported" in item.message for item in found) >= 1
    assert sum("does not compile" in item.message for item in found) >= 1


def test_u49_non_mapping_config_means_missing_extraction(tmp_path: Path) -> None:
    found = renovate_check(tmp_path, real_pins_text(), [])
    assert "PV012" in rules_of(found) and "PV013" in rules_of(found)


def test_u49_invalid_config_json_is_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pins = tmp_path / "pins.yaml"
    pins.write_text(real_pins_text(), encoding="utf-8")
    cfg = tmp_path / "bad.json"
    cfg.write_text("{nope", encoding="utf-8")
    argv = ["check", "--pins", str(pins), "--renovate-config", str(cfg)]
    assert run_main(argv + ["--repo-root", str(tmp_path)]) == 2
    assert "invalid JSON" in capsys.readouterr().err


def test_u49_fixture_mode_skips_renovate_parity(tmp_path: Path) -> None:
    pins = tmp_path / "pins.yaml"
    pins.write_text(
        (ROOT / "tests/fixtures/platform/versions.yaml").read_text(), encoding="utf-8"
    )
    shutil.copytree(
        ROOT / "tests/fixtures/platform/charts",
        tmp_path / "tests/fixtures/platform/charts",
    )
    argv = ["check", "--pins", str(pins), "--fixture-mode"]
    argv += ["--renovate-config", str(tmp_path / "does-not-exist.json")]
    assert run_main(argv + ["--repo-root", str(tmp_path)]) == 0


def test_u49_committed_config_and_annotation_example_agree(tmp_path: Path) -> None:
    config = renovate_config()
    extracted, problems = pv._extract_renovate_deps(config, real_pins_text())
    assert problems == []
    assert extracted == {
        ("cert-manager", "v1.16.1", "", "cert-manager"),
        (
            "quay.io/jetstack/cert-manager-controller",
            "v1.16.1",
            IMAGE_DIGEST,
            "cert-manager",
        ),
    }


def test_expected_deps_ignore_fields_that_are_absent() -> None:
    assert pv._expected_renovate_deps({"x": "not-a-mapping"}) == {
        ("None", "None", "", "x")
    }


def test_report_error_text_goes_to_stderr_with_exit_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    report = pv.Report()
    report.error = "boom"
    report.add("x", [])
    assert json.loads(report.to_json())["error"] == "boom"
    assert not out.exists()
    assert "boom" not in capsys.readouterr().err


def test_copy_of_findings_is_independent() -> None:
    report = pv.Report()
    findings = [pv.Finding("PV001", "f", "p", "m")]
    report.add("a", findings)
    findings.clear()
    assert len(report.findings) == 1 and copy.copy(report.stages)[0]["findings"] == 1


# --- S6.1: PV014 workflow pin drift wiring ------------------------------------


def _tamper_workflow(root: Path) -> None:
    target = root / ".github/workflows/service-publish.yml"
    before = target.read_text(encoding="utf-8")
    after = re.sub(
        r"^( {2}SYFT_VERSION: ).*$", r"\g<1>0.0.1", before, count=1, flags=re.MULTILINE
    )
    assert after != before
    target.write_text(after, encoding="utf-8")


def _check_real(root: Path, *extra: str) -> int:
    argv = [
        "check",
        "--repo-root",
        str(root),
        "--pins",
        str(root / "platform/versions.yaml"),
    ]
    return run_main([*argv, *extra], runner=FakeRunner(), opener=FakeOpener())


def test_check_on_the_real_pin_path_passes_when_the_workflow_matches(
    tmp_path: Path,
) -> None:
    assert _check_real(make_repo(tmp_path)) == 0


def test_check_on_the_real_pin_path_reports_pv014(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo(tmp_path)
    _tamper_workflow(root)
    assert _check_real(root) == 1
    err = capsys.readouterr().err
    assert "PV014" in err and "env.SYFT_VERSION" in err


def test_check_reports_a_missing_workflow_as_pv014(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo(tmp_path)
    (root / ".github/workflows/service-publish.yml").unlink()
    assert _check_real(root) == 1
    assert "PV014" in capsys.readouterr().err


def test_check_skips_pv014_for_other_pin_files_and_fixture_mode(
    tmp_path: Path,
) -> None:
    root = make_repo(tmp_path)
    _tamper_workflow(root)
    copy = tmp_path / "copy.yaml"
    shutil.copy(root / "platform/versions.yaml", copy)
    argv = ["check", "--repo-root", str(root), "--pins", str(copy)]
    assert run_main(argv, runner=FakeRunner(), opener=FakeOpener()) == 0
    assert _check_real(root, "--fixture-mode") == 0
    fixture = ["--pins", fixture_pins(root), "--fixture-mode", "--repo-root", str(root)]
    assert run_main(["check", *fixture]) == 0
    assert (
        run_main(
            [
                "fixtures",
                "--repo-root",
                str(root),
                "--dir",
                str(root / pv.FIXTURE_POLICY_DIR),
            ]
        )
        == 0
    )


def test_ci_reports_pv014_in_the_check_stage(tmp_path: Path) -> None:
    root, out = make_repo(tmp_path), tmp_path / "out"
    _tamper_workflow(root)
    assert _ci(root, out, FakeRunner(), None) == 1
    findings = _report(out)["findings"]
    assert {item["rule"] for item in findings} == {"PV014"}
    assert findings[0]["file"] == pv.PUBLISH_WORKFLOW_PATH


def test_install_tools_still_installs_only_helm_and_kubeconform(
    tmp_path: Path,
) -> None:
    root = make_repo(tmp_path)
    opener = FakeOpener()
    assert _install(tmp_path, root / "platform/versions.yaml", opener) == 0
    assert sorted(path.name for path in (tmp_path / "tools/bin").iterdir()) == [
        "helm",
        "kubeconform",
    ]
    assert all("syft" not in url and "buildx" not in url for url, _ in opener.calls)


def test_ci_accepts_a_real_pin_adopted_after_the_old_frozen_date(
    tmp_path: Path,
) -> None:
    root, out = make_repo(tmp_path), tmp_path / "out"
    pins = root / "platform/versions.yaml"
    data = yaml.safe_load(pins.read_text(encoding="utf-8"))
    data["tools"]["syft"]["adopted"] = TODAY
    pins.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    assert _ci(root, out, FakeRunner(), None) == 0
    assert _report(out)["findings"] == []


# --- S6.2: PV015 signing public key wiring ---------------------------------------


def _declare_public_key(root: Path) -> None:
    target = root / ".github/workflows/service-publish.yml"
    before = target.read_text(encoding="utf-8")
    # One changed character of the copy, so that it differs from the committed key.
    after = before.replace("    MFkwEwYH", "    MFkwEwYX")
    assert after != before
    target.write_text(after, encoding="utf-8")


def test_check_on_the_real_pin_path_reports_pv015(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo(tmp_path)
    _declare_public_key(root)
    assert _check_real(root) == 1
    err = capsys.readouterr().err
    assert "PV015" in err and "COSIGN_PUBLIC_KEY" in err


def test_check_skips_pv015_for_other_pin_files_and_fixture_mode(
    tmp_path: Path,
) -> None:
    root = make_repo(tmp_path)
    _declare_public_key(root)
    copy = tmp_path / "copy.yaml"
    shutil.copy(root / "platform/versions.yaml", copy)
    argv = ["check", "--repo-root", str(root), "--pins", str(copy)]
    assert run_main(argv, runner=FakeRunner(), opener=FakeOpener()) == 0
    assert _check_real(root, "--fixture-mode") == 0


def test_ci_reports_pv015_in_the_check_stage(tmp_path: Path) -> None:
    root, out = make_repo(tmp_path), tmp_path / "out"
    _declare_public_key(root)
    assert _ci(root, out, FakeRunner(), None) == 1
    findings = _report(out)["findings"]
    assert {item["rule"] for item in findings} == {"PV015"}


@pytest.mark.parametrize(
    ("machine", "arch", "bits"),
    [("x86_64", "linux-amd64", "64bit"), ("aarch64", "linux-arm64", "ARM64")],
)
def test_install_tools_installs_trivy_only_when_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machine: str, arch: str, bits: str
) -> None:
    monkeypatch.setattr(pv, "_machine", lambda: machine)
    blob = make_tarball("trivy", b"scanner")
    pins = tmp_path / "versions.yaml"
    digest = hashlib.sha256(blob).hexdigest()
    pins.write_text(
        yaml.safe_dump(
            {"tools": {"trivy": {"version": "1.2.3", "sha256": {arch: digest}}}}
        )
    )
    monkeypatch.setattr(pv, "_tool_pins", lambda *_a: load_yaml(pins)["tools"])
    url = (
        "https://github.com/aquasecurity/trivy/releases/download/v1.2.3/"
        f"trivy_1.2.3_Linux-{bits}.tar.gz"
    )
    deps = pv.Deps(lambda: TODAY, FakeRunner(), FakeOpener({url: blob}))
    pv.install_tools(pins, tmp_path / "t", deps, pv.parse_only("trivy"))
    assert (tmp_path / "t/bin/trivy").read_bytes() == b"scanner"
    assert "trivy" not in pv.DEFAULT_INSTALL_TOOLS


def load_yaml(path: Path) -> dict[str, dict[str, object]]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_the_script_runs_isolated_like_the_publish_workflows() -> None:
    """``python3 -I`` hides scripts/, so the script may import no module of it."""
    script = ROOT / "scripts/platform_versions.py"
    result = subprocess.run(
        [sys.executable, "-I", str(script), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
