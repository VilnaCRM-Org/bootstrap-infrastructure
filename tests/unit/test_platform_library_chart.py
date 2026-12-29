"""Library chart helper tests: LC001-LC012, exit codes, isolation and queries."""

from __future__ import annotations

import datetime as dt
import hashlib
import importlib
import itertools
import json
import re
import shutil
import subprocess  # nosec B404
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
plc = importlib.import_module("platform_library_chart")
pv = importlib.import_module("platform_versions")
crd = importlib.import_module("platform_library_chart_crd")

TODAY = dt.date(2026, 12, 23)
VALUES = ROOT / plc.CONSUMER / "values"
VALID = sorted(path.name for path in (VALUES / "valid").glob("*.yaml"))
INVALID = sorted(path.name for path in (VALUES / "invalid").glob("*.yaml"))
SYNTHETIC_CRD = "tests/charts/vendor/example/widget-crd.yaml"
HELM_ENV_KEYS = {
    "PATH",
    "HOME",
    "HELM_CACHE_HOME",
    "HELM_CONFIG_HOME",
    "HELM_DATA_HOME",
    "HELM_PLUGINS",
}
Predicate = Callable[[list[str]], bool]


def result(rc: int = 0, stdout: str = "", stderr: str = "") -> SimpleNamespace:
    return SimpleNamespace(returncode=rc, stdout=stdout, stderr=stderr)


class FakeRunner:
    """Record every call; answer from rules first, then a realistic default."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, Any]]] = []
        self.rules: list[tuple[Predicate, Any]] = []

    def when(self, predicate: Predicate, outcome: Any) -> None:
        self.rules.append((predicate, outcome))

    def __call__(self, argv: list[str], **kwargs: Any) -> Any:
        self.calls.append((list(argv), kwargs))
        for predicate, outcome in self.rules:
            if predicate(argv):
                if isinstance(outcome, BaseException):
                    raise outcome
                return outcome
        return self.default(argv)

    @staticmethod
    def default(argv: list[str]) -> Any:
        if Path(argv[0]).name == "helm" and argv[1] == "template":
            values = Path(argv[argv.index("-f") + 1])
            if values.parent.name == "invalid":
                header = values.read_text(encoding="utf-8").splitlines()[0]
                return result(1, stderr=f"Error: {header.split(': ', 1)[1]}\n")
            return result(0, stdout="apiVersion: v1\nkind: ServiceAccount\n")
        return result()

    def helm_calls(self, verb: str) -> list[list[str]]:
        return [
            argv
            for argv, _ in self.calls
            if Path(argv[0]).name == "helm" and argv[1] == verb
        ]


def helm(verb: str) -> Predicate:
    return lambda argv: Path(argv[0]).name == "helm" and argv[1] == verb


def kubeconform(argv: list[str]) -> bool:
    return Path(argv[0]).name == "kubeconform"


def invalid_fixture(name: str) -> Predicate:
    return lambda argv: helm("template")(argv) and argv[-1].endswith(name)


def synthetic_crd_document() -> dict[str, Any]:
    """A small CRD: nested objects and one preserve-unknown-fields object."""
    schema = {
        "type": "object",
        "properties": {
            "spec": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "nested": {
                        "type": "object",
                        "properties": {"leaf": {"type": "integer"}},
                    },
                    "open": {
                        "type": "object",
                        "x-kubernetes-preserve-unknown-fields": True,
                        "properties": {"known": {"type": "string"}},
                    },
                    "items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"id": {"type": "string"}},
                        },
                    },
                },
            }
        },
    }
    return {
        "apiVersion": "apiextensions.k8s.io/v1",
        "kind": "CustomResourceDefinition",
        "metadata": {"name": "widgets.example.com"},
        "spec": {
            "group": "example.com",
            "names": {"kind": "Widget", "plural": "widgets"},
            "scope": "Namespaced",
            "versions": [{"name": "v1", "schema": {"openAPIV3Schema": schema}}],
        },
    }


def use_crd(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    raw: bytes,
    pin: str | None = None,
) -> str:
    """Write raw CRD bytes into the repo copy and point CRD_SOURCES at them."""
    target = root / SYNTHETIC_CRD
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw)
    digest = pin or hashlib.sha256(raw).hexdigest()
    monkeypatch.setattr(plc, "CRD_SOURCES", ((SYNTHETIC_CRD, digest),))
    return SYNTHETIC_CRD


def use_crd_document(root: Path, monkeypatch: pytest.MonkeyPatch, document: Any) -> str:
    raw = yaml.safe_dump(document, sort_keys=True).encode()
    return use_crd(root, monkeypatch, raw)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Repo copy whose CRD source is the small synthetic CRD, not the real file."""
    root = tmp_path / "repo"
    shutil.copytree(ROOT / "charts", root / "charts")
    shutil.copytree(
        ROOT / "tests" / "charts",
        root / "tests" / "charts",
        ignore=shutil.ignore_patterns("vendor"),
    )
    (root / "platform").mkdir()
    shutil.copy(ROOT / "platform" / "versions.yaml", root / "platform")
    use_crd_document(root, monkeypatch, synthetic_crd_document())
    return root


@pytest.fixture
def without_admission(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop LC012 so a test can use a deliberately odd render for another check."""
    steps = tuple((c, (lambda ctx: []) if c == "LC012" else s) for c, s in plc.STEPS)
    monkeypatch.setattr(plc, "STEPS", steps)


@pytest.fixture
def installs(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    seen: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        plc.pv, "install_tools", lambda *args, **kw: seen.append(args) or None
    )
    return seen


def run(repo: Path, runner: FakeRunner, out: Path | None = None) -> tuple[int, Path]:
    out = out or repo.parent / "out"
    code = plc.main(
        ["ci", "--repo-root", str(repo), "--output-dir", str(out)],
        clock=lambda: TODAY,
        runner=runner,
        opener=lambda url, timeout: b"",
    )
    return code, out


def report_of(out: Path) -> dict[str, Any]:
    return json.loads((out / "report.json").read_text(encoding="utf-8"))


def only_rules(out: Path) -> list[str]:
    return [item["rule"] for item in report_of(out)["findings"]]


def test_success_runs_every_check_and_writes_report(
    repo: Path, installs: list[tuple[Any, ...]], capsys: pytest.CaptureFixture[str]
) -> None:
    runner = FakeRunner()
    code, out = run(repo, runner)
    assert code == 0
    assert capsys.readouterr().err == ""
    data = report_of(out)
    assert data["findings"] == [] and data["error"] is None and data["exit_code"] == 0
    assert [item["check"] for item in data["checks"]] == [
        *(f"LC{n:03d}" for n in range(1, 8)),
        "LC011",
        "LC012",
        "LC013",
        *(f"LC{n:03d}" for n in range(8, 11)),
    ]
    assert all(item["findings"] == 0 for item in data["checks"])
    assert len(installs) == 1
    pins, dest = installs[0][0], installs[0][1]
    assert pins == repo.resolve() / "platform" / "versions.yaml"
    assert dest == out.resolve() / "tools"
    assert installs[0][3] == ("helm", "kubeconform", "helm-unittest")
    assert sorted(path.name for path in (out / "render").iterdir()) == VALID


def test_helm_commands_use_strict_lint_and_staged_consumer(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    runner = FakeRunner()
    code, out = run(repo, runner)
    assert code == 0
    library, consumer = (
        repo.resolve() / "charts/vilna-service",
        out.resolve() / ("work/consumer"),
    )
    lints = runner.helm_calls("lint")
    assert lints[0][1:] == [
        "lint",
        "--strict",
        str(library),
        "-f",
        str(library / "ci/lint-values.yaml"),
    ]
    assert lints[1][2:4] == ["--strict", str(consumer)]
    assert lints[1][-1].endswith("values/valid/minimal.yaml")
    assert len(runner.helm_calls("template")) == len(VALID) + len(INVALID) + 1
    assert runner.helm_calls("unittest") == [
        [str(out.resolve() / "tools/bin/helm"), "unittest", str(consumer)]
    ]
    assert not (consumer / "charts/vilna-service/ci").exists()
    assert (consumer / "charts/vilna-service/Chart.yaml").is_file()


def test_kubeconform_uses_pinned_strict_arguments(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    runner = FakeRunner()
    _, out = run(repo, runner)
    argv, kwargs = next(c for c in runner.calls if kubeconform(c[0]))
    pins = pv._tool_pins(
        repo / "platform" / "versions.yaml",
        pv.Deps(lambda: TODAY, runner, lambda url, timeout: b""),
    )["kubeconform"]
    assert argv[0] == str(out.resolve() / "tools/bin/kubeconform")
    assert "-strict" in argv and "-summary" in argv
    assert argv[argv.index("-kubernetes-version") + 1] == pins["kubernetes_version"]
    locations = [b for a, b in itertools.pairwise(argv) if a == "-schema-location"]
    assert locations[1] == pins["schema_location"]
    assert sorted(Path(item).name for item in argv[-len(VALID) :]) == VALID
    assert set(kwargs["env"]) - set(pv._PASSTHROUGH_ENV) == {"PATH", "HOME"}
    assert kwargs["check"] is False and kwargs["capture_output"] is True


def test_t16_every_helm_call_gets_exactly_the_isolated_environment(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    runner = FakeRunner()
    _, out = run(repo, runner)
    home = out.resolve() / "helm-home"
    helm_calls = [c for c in runner.calls if Path(c[0][0]).name == "helm"]
    assert len(helm_calls) == 2 + len(VALID) + len(INVALID) + 2
    for _, kwargs in helm_calls:
        env = kwargs["env"]
        assert set(env) == HELM_ENV_KEYS
        assert env["HELM_CACHE_HOME"] == str(home / "cache")
        assert env["HELM_CONFIG_HOME"] == str(home / "config")
        assert env["HELM_DATA_HOME"] == str(home / "data")
        assert env["HELM_PLUGINS"] == str(out.resolve() / "tools/helm-plugins")
        assert env["HOME"] == str(home / "home")
        assert kwargs["timeout"] > 0
        assert kwargs["check"] is False and kwargs["capture_output"] is True


def test_t16_stale_work_files_are_removed_and_no_shell_is_used(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    out = repo.parent / "out"
    stale = out / "work" / "consumer" / "templates" / "stale.yaml"
    stale.parent.mkdir(parents=True)
    stale.write_text("kind: Stale\n", encoding="utf-8")
    other = out / "work" / "leftover.txt"
    other.write_text("x", encoding="utf-8")
    old_render = out / "render" / "old.yaml"
    old_render.parent.mkdir(parents=True)
    old_render.write_text("kind: Old\n", encoding="utf-8")
    cached = out / "kubeconform-cache" / "planted.json"
    cached.parent.mkdir(parents=True)
    cached.write_text("{}", encoding="utf-8")
    runner = FakeRunner()
    code, _ = run(repo, runner, out)
    assert code == 0
    assert not stale.exists() and not other.exists() and not old_render.exists()
    assert not cached.exists()
    assert all(isinstance(argv, list) for argv, _ in runner.calls)
    assert all("shell" not in kwargs for _, kwargs in runner.calls)


@pytest.mark.parametrize(
    "name",
    ["work", "render", "tools", "helm-home", "kubeconform-cache", "crd-schemas"],
)
def test_symlinked_output_directory_is_refused_and_victim_untouched(
    repo: Path,
    installs: list[tuple[Any, ...]],
    capsys: pytest.CaptureFixture[str],
    name: str,
) -> None:
    out = repo.parent / "out"
    victim = repo.parent / "victim"
    victim.mkdir()
    (victim / "keep.txt").write_text("keep", encoding="utf-8")
    out.mkdir()
    (out / name).symlink_to(victim, target_is_directory=True)
    code, _ = run(repo, FakeRunner(), out)
    assert code == 3
    assert "is a symlink" in capsys.readouterr().err
    assert "is a symlink" in report_of(out)["error"]
    assert [p.name for p in victim.iterdir()] == ["keep.txt"]
    assert (victim / "keep.txt").read_text(encoding="utf-8") == "keep"


def test_render_path_that_is_a_regular_file_is_exit_3_with_a_report(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    out = repo.parent / "out"
    out.mkdir()
    (out / "render").write_text("not a directory", encoding="utf-8")
    code, _ = run(repo, FakeRunner(), out)
    assert code == 3
    data = report_of(out)
    assert data["exit_code"] == 3 and "cannot reset" in data["error"]


def test_reset_dir_refuses_paths_outside_the_output_directory(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(pv.ToolError, match="outside"):
        plc._reset_dir(tmp_path / "elsewhere", out)
    with pytest.raises(pv.ToolError, match="outside"):
        plc._reset_dir(out, out)
    assert not (tmp_path / "elsewhere").exists()


def test_stale_tools_and_helm_home_are_removed_before_install(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    out = repo.parent / "out"
    planted = [
        out / "tools/helm-plugins/evil/plugin.yaml",
        out / "tools/helm-plugins/unittest/stale",
        out / "helm-home/stale",
    ]
    for item in planted:
        item.parent.mkdir(parents=True, exist_ok=True)
        item.write_text("planted", encoding="utf-8")
    code, _ = run(repo, FakeRunner(), out)
    assert code == 0
    assert not any(item.exists() for item in planted)
    assert not (out / "tools/helm-plugins/evil").exists()


@pytest.mark.parametrize("where", ["consumer", "library"])
def test_staging_refuses_symlinks_in_source_trees(
    repo: Path,
    installs: list[tuple[Any, ...]],
    capsys: pytest.CaptureFixture[str],
    where: str,
) -> None:
    base = repo / (plc.CONSUMER if where == "consumer" else plc.LIBRARY)
    (repo.parent / "secret.txt").write_text("secret", encoding="utf-8")
    (base / "templates").joinpath("link.txt").symlink_to(repo.parent / "secret.txt")
    out = repo.parent / "out"
    code, _ = run(repo, FakeRunner(), out)
    assert code == 3
    assert "link.txt is a symlink" in capsys.readouterr().err
    assert not (out / "work").exists()
    assert report_of(out)["exit_code"] == 3


def test_staging_refuses_a_symlinked_source_root(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    library = repo / plc.LIBRARY
    moved = repo.parent / "moved-library"
    library.rename(moved)
    library.symlink_to(moved, target_is_directory=True)
    code, out = run(repo, FakeRunner())
    assert code == 3 and "staging refuses symlinks" in report_of(out)["error"]


@pytest.mark.parametrize("relative", [".", ".."])
def test_output_directory_equal_to_or_above_the_repo_root_is_a_usage_error(
    repo: Path,
    installs: list[tuple[Any, ...]],
    capsys: pytest.CaptureFixture[str],
    relative: str,
) -> None:
    runner = FakeRunner()
    code, _ = run(repo, runner, repo / relative)
    assert code == 2
    assert "must not contain the repo root" in capsys.readouterr().err
    assert runner.calls == [] and not (repo / "report.json").exists()


@pytest.mark.parametrize(
    "relative", ["tests/charts/vilna-service-consumer/out", "charts/vilna-service/out"]
)
def test_output_directory_inside_a_chart_source_is_a_usage_error(
    repo: Path,
    installs: list[tuple[Any, ...]],
    capsys: pytest.CaptureFixture[str],
    relative: str,
) -> None:
    runner = FakeRunner()
    code, out = run(repo, runner, repo / relative)
    assert code == 2
    assert "must not be inside" in capsys.readouterr().err
    assert runner.calls == [] and not out.exists()


@pytest.mark.parametrize(
    "relative",
    [
        "tests/charts/vilna-service-consumer/values/invalid/zz.yaml",
        "tests/charts/vilna-service-consumer/templates/all.yaml",
    ],
)
def test_undecodable_chart_file_is_a_tool_error_with_a_report(
    repo: Path,
    installs: list[tuple[Any, ...]],
    capsys: pytest.CaptureFixture[str],
    relative: str,
) -> None:
    (repo / relative).write_bytes(b"# expect-error: x\n\xff\xfe\n")
    code, out = run(repo, FakeRunner())
    assert code == 3
    assert "UnicodeDecodeError" in report_of(out)["error"]
    assert "Traceback" not in capsys.readouterr().err


def test_usage_error_inside_a_step_still_writes_a_report(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: Any, **kwargs: Any) -> None:
        raise pv.UsageError("bad usage")

    monkeypatch.setattr(plc.pv, "install_tools", fail)
    code, out = run(repo, FakeRunner())
    assert code == 2
    data = report_of(out)
    assert data["error"] == "LC001 platform/versions.yaml: bad usage"
    assert data["exit_code"] == 2


def test_tool_text_is_neutralised_against_workflow_commands(
    repo: Path, installs: list[tuple[Any, ...]], capsys: pytest.CaptureFixture[str]
) -> None:
    runner = FakeRunner()
    runner.when(helm("unittest"), result(1, stderr="::error::x\x1b[31m\n"))
    code, out = run(repo, runner)
    assert code == 1
    assert report_of(out)["findings"][0]["message"] == (
        "helm unittest failed: : :error::x[31m"
    )
    assert "::error::x" not in capsys.readouterr().err.replace(": :error::x", "")
    assert plc._safe("::error::boom") == ": :error::boom"
    assert plc._safe("a\nb\x07") == "ab"


def test_error_text_is_neutralised(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(*args: Any, **kwargs: Any) -> None:
        raise pv.ToolError("::error::injected\n::warning::more")

    monkeypatch.setattr(plc.pv, "install_tools", fail)
    code, out = run(repo, FakeRunner())
    assert code == 3
    message = "LC001 platform/versions.yaml: ::error::injected::warning::more"
    assert report_of(out)["error"] == message
    assert capsys.readouterr().err == f"error: {message}\n"


def test_lc003_library_lint_failure(
    repo: Path, installs: list[tuple[Any, ...]], capsys: pytest.CaptureFixture[str]
) -> None:
    runner = FakeRunner()
    runner.when(
        lambda argv: helm("lint")(argv) and "--strict" in argv and "ci" in argv[-1],
        result(1, stderr="\n  Error: bad chart\nsecond\n"),
    )
    code, out = run(repo, runner)
    assert code == 1
    assert only_rules(out) == ["LC003"]
    assert (
        "LC003 charts/vilna-service: helm lint failed: Error: bad chart"
        in capsys.readouterr().err
    )


def test_lc004_consumer_lint_failure_uses_stdout_when_stderr_is_empty(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    runner = FakeRunner()
    runner.when(
        lambda argv: helm("lint")(argv) and "work" in argv[3],
        result(1, stdout="[ERROR] templates/: boom\n"),
    )
    code, out = run(repo, runner)
    assert code == 1
    finding = report_of(out)["findings"][0]
    assert finding["rule"] == "LC004"
    assert finding["file"] == "tests/charts/vilna-service-consumer"
    assert finding["message"] == "helm lint failed: [ERROR] templates/: boom"


def test_t12_thin_check_rejects_extra_content_and_extra_files(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    template = repo / "tests/charts/vilna-service-consumer/templates/all.yaml"
    template.write_text(
        '{{ include "vilna-service.all" . }}\nkind: Extra\n', encoding="utf-8"
    )
    code, out = run(repo, FakeRunner())
    assert code == 1 and only_rules(out) == ["LC005"]
    assert "all.yaml must be exactly" in report_of(out)["findings"][0]["message"]
    template.write_text('{{ include "vilna-service.all" . }}\n', encoding="utf-8")
    assert run(repo, FakeRunner())[0] == 0
    extra = template.with_name("extra.yaml")
    extra.write_text("kind: Extra\n", encoding="utf-8")
    code, out = run(repo, FakeRunner())
    assert code == 1 and only_rules(out) == ["LC005"]
    assert "found all.yaml, extra.yaml" in report_of(out)["findings"][0]["message"]


def test_t12_thin_check_reports_a_missing_templates_directory(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    shutil.rmtree(repo / "tests/charts/vilna-service-consumer/templates")
    code, out = run(repo, FakeRunner())
    assert code == 1 and only_rules(out) == ["LC005"]
    assert "found nothing" in report_of(out)["findings"][0]["message"]


def test_lc006_render_failure_writes_no_render_and_skips_kubeconform(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    runner = FakeRunner()
    runner.when(
        lambda argv: helm("template")(argv) and "valid" in Path(argv[-1]).parts,
        result(1, stderr="Error: render broke\n"),
    )
    code, out = run(repo, runner)
    assert code == 1
    assert only_rules(out) == ["LC006"] * len(VALID)
    assert list((out / "render").iterdir()) == []
    assert not any(kubeconform(argv) for argv, _ in runner.calls)
    assert (
        "helm template failed: Error: render broke"
        in report_of(out)["findings"][0]["message"]
    )


def test_lc006_requires_at_least_one_valid_fixture(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    shutil.rmtree(repo / "tests/charts/vilna-service-consumer/values/valid")
    code, out = run(repo, FakeRunner())
    assert code == 1 and only_rules(out) == ["LC006"]
    assert report_of(out)["findings"][0]["message"] == "no valid fixtures"


def test_lc007_kubeconform_failure_lists_invalid_resources(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    payload = {
        "resources": [
            {
                "kind": "ServiceAccount",
                "name": "x",
                "status": "statusInvalid",
                "msg": "bad",
            },
            {"kind": "ServiceAccount", "name": "y", "status": "statusValid"},
        ]
    }
    runner = FakeRunner()
    runner.when(kubeconform, result(1, stdout=json.dumps(payload)))
    code, out = run(repo, runner)
    assert code == 1
    finding = report_of(out)["findings"][0]
    assert finding["rule"] == "LC007"
    assert finding["file"] == str(out.resolve() / "render")
    assert finding["message"] == "kubeconform failed: ServiceAccount/x: bad"


def test_lc007_a_download_that_keeps_failing_is_a_finding_after_four_attempts(
    repo: Path, installs: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pv.time, "sleep", lambda _seconds: None)
    message = "failed downloading schema at https://x/namespace-v1.json"
    item = {"kind": "K", "name": "n", "status": "statusError", "msg": message}
    runner = FakeRunner()
    runner.when(kubeconform, result(1, stdout=json.dumps({"resources": [item]})))
    code, out = run(repo, runner)
    assert code == 1 and message in report_of(out)["findings"][0]["message"]
    assert len([call for call in runner.calls if kubeconform(call[0])]) == 4


def test_lc007_names_the_single_failing_render_file(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    def invalid(name: str, filename: str) -> dict[str, str]:
        return {
            "kind": "K",
            "name": name,
            "status": "statusInvalid",
            "filename": filename,
        }

    one = {
        "resources": [invalid("a", "/x/minimal.yaml"), invalid("b", "/x/minimal.yaml")]
    }
    two = {"resources": [invalid("a", "/x/minimal.yaml"), invalid("b", "/x/full.yaml")]}
    runner = FakeRunner()
    runner.when(kubeconform, result(1, stdout=json.dumps(one)))
    code, out = run(repo, runner)
    assert code == 1 and report_of(out)["findings"][0]["file"] == "/x/minimal.yaml"
    runner = FakeRunner()
    runner.when(kubeconform, result(1, stdout=json.dumps(two)))
    _, out = run(repo, runner)
    assert report_of(out)["findings"][0]["file"] == str(out.resolve() / "render")


def test_lc007_kubeconform_failure_falls_back_to_the_first_line(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    runner = FakeRunner()
    runner.when(kubeconform, result(1, stderr="could not download schema\nmore\n"))
    code, out = run(repo, runner)
    assert code == 1
    message = report_of(out)["findings"][0]["message"]
    assert message == "kubeconform failed: could not download schema"


def test_t13_invalid_fixture_without_header_is_a_finding(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    values = repo / "tests/charts/vilna-service-consumer/values/invalid"
    (values / "no-header.yaml").write_text("vilna-service: {}\n", encoding="utf-8")
    (values / "empty.yaml").write_text("", encoding="utf-8")
    code, out = run(repo, FakeRunner())
    assert code == 1
    findings = report_of(out)["findings"]
    assert {item["rule"] for item in findings} == {"LC008"}
    assert sorted(Path(item["file"]).name for item in findings) == [
        "empty.yaml",
        "no-header.yaml",
    ]
    assert all(
        "line 1 must be '# expect-error: <text>'" in i["message"] for i in findings
    )


def test_t13_invalid_fixture_that_renders_is_a_finding(
    repo: Path, installs: list[tuple[Any, ...]], capsys: pytest.CaptureFixture[str]
) -> None:
    runner = FakeRunner()
    runner.when(invalid_fixture("bad-name.yaml"), result(0, stdout="kind: X\n"))
    code, out = run(repo, runner)
    assert code == 1
    finding = report_of(out)["findings"][0]
    assert finding["rule"] == "LC008"
    assert finding["file"].endswith("values/invalid/bad-name.yaml")
    assert finding["message"] == "fixture rendered but must fail"
    assert "LC008 tests/charts" in capsys.readouterr().err


def test_t13_invalid_fixture_error_without_expected_text_is_a_finding(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    runner = FakeRunner()
    runner.when(
        invalid_fixture("bad-digest.yaml"), result(1, stderr="Error: something else\n")
    )
    code, out = run(repo, runner)
    assert code == 1
    message = report_of(out)["findings"][0]["message"]
    assert message.endswith("; got: Error: something else")
    assert message.startswith("error lacks '")


def test_t13_every_committed_invalid_fixture_has_a_header() -> None:
    values = ROOT / "tests/charts/vilna-service-consumer/values/invalid"
    files = sorted(values.glob("*.yaml"))
    assert files
    for path in files:
        first = path.read_text(encoding="utf-8").splitlines()[0]
        assert plc._EXPECT_HEADER.fullmatch(first), path


def test_lc008_requires_at_least_one_invalid_fixture(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    shutil.rmtree(repo / "tests/charts/vilna-service-consumer/values/invalid")
    code, out = run(repo, FakeRunner())
    assert code == 1 and only_rules(out) == ["LC008"]
    assert report_of(out)["findings"][0]["message"] == "no invalid fixtures"


def test_lc009_unittest_failure(repo: Path, installs: list[tuple[Any, ...]]) -> None:
    runner = FakeRunner()
    runner.when(helm("unittest"), result(1))
    code, out = run(repo, runner)
    assert code == 1
    assert report_of(out)["findings"][0]["message"] == (
        "helm unittest failed: no output"
    )
    assert only_rules(out) == ["LC009"]


ALIASED_VALUES = "tests/charts/vilna-service-aliased-consumer/values/invalid"
ALIAS_TEXT = "must not use an alias"


def test_lc010_aliased_consumer_is_staged_with_its_alias_and_the_library(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    runner = FakeRunner()
    code, out = run(repo, runner)
    assert code == 0
    staged = out / "work" / "aliased"
    chart = yaml.safe_load((staged / "Chart.yaml").read_text(encoding="utf-8"))
    assert chart["dependencies"][0]["alias"] == "web"
    assert (staged / "charts" / "vilna-service" / "Chart.yaml").is_file()
    assert not (staged / "charts" / "vilna-service" / "ci").exists()
    targets = [argv[3] for argv in runner.helm_calls("template")]
    assert str(staged) in targets


def test_lc010_fixture_is_headed_with_the_guard_text() -> None:
    path = ROOT / ALIASED_VALUES / "aliased.yaml"
    first = path.read_text(encoding="utf-8").splitlines()[0]
    match = plc._EXPECT_HEADER.fullmatch(first)
    assert match is not None and match.group(1) == ALIAS_TEXT
    values = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert {"web", "vilna-service"} <= set(values)


def test_lc010_guard_that_lets_the_render_succeed_is_a_finding(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    runner = FakeRunner()
    runner.when(invalid_fixture("aliased.yaml"), result(0, stdout="kind: X\n"))
    code, out = run(repo, runner)
    assert code == 1 and only_rules(out) == ["LC010"]
    finding = report_of(out)["findings"][0]
    assert finding["file"] == f"{ALIASED_VALUES}/aliased.yaml"
    assert finding["message"] == "fixture rendered but must fail"


def test_lc010_error_without_the_guard_text_is_a_finding(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    runner = FakeRunner()
    runner.when(
        invalid_fixture("aliased.yaml"), result(1, stderr="Error: nil pointer\n")
    )
    code, out = run(repo, runner)
    assert code == 1 and only_rules(out) == ["LC010"]
    assert report_of(out)["findings"][0]["message"].startswith(
        f"error lacks '{ALIAS_TEXT}'"
    )


def test_lc010_requires_an_aliased_fixture(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    (repo / ALIASED_VALUES / "aliased.yaml").unlink()
    code, out = run(repo, FakeRunner())
    assert code == 1 and only_rules(out) == ["LC010"]
    assert report_of(out)["findings"][0]["message"] == "no aliased fixtures"


def test_findings_do_not_stop_later_checks(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    runner = FakeRunner()
    runner.when(helm("lint"), result(1, stderr="lint\n"))
    runner.when(helm("unittest"), result(1, stderr="ut\n"))
    code, out = run(repo, runner)
    assert code == 1
    assert only_rules(out) == ["LC003", "LC004", "LC009"]
    assert len(report_of(out)["checks"]) == 13


def test_tool_install_failure_exits_3_with_a_report(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(*args: Any, **kwargs: Any) -> None:
        raise pv.ToolError("helm: sha256 mismatch")

    monkeypatch.setattr(plc.pv, "install_tools", fail)
    runner = FakeRunner()
    code, out = run(repo, runner)
    assert code == 3
    assert runner.calls == []
    data = report_of(out)
    assert data["error"] == "LC001 platform/versions.yaml: helm: sha256 mismatch"
    assert data["exit_code"] == 3
    assert data["checks"] == []
    assert "helm: sha256 mismatch" in capsys.readouterr().err


@pytest.mark.parametrize(
    "failure",
    [subprocess.TimeoutExpired("helm", 1), FileNotFoundError("no helm")],
)
def test_runner_failures_exit_3(
    repo: Path, installs: list[tuple[Any, ...]], failure: BaseException
) -> None:
    runner = FakeRunner()
    runner.when(helm("lint"), failure)
    code, out = run(repo, runner)
    assert code == 3
    assert report_of(out)["error"].startswith(
        (
            "LC003 charts/vilna-service: helm timed out",
            "LC003 charts/vilna-service: cannot run helm",
        )
    )


def test_staging_failure_exits_3(
    repo: Path,
    installs: list[tuple[Any, ...]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*args: Any, **kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(plc.shutil, "copytree", fail)
    code, out = run(repo, FakeRunner())
    assert code == 3
    assert "cannot stage the consumer chart: disk full" in report_of(out)["error"]


def test_invalid_pins_exit_3_before_kubeconform(
    repo: Path, installs: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    pins = repo / "platform" / "versions.yaml"
    original = plc._render_valid

    def corrupt(ctx: Any) -> list[Any]:
        # A pin file edited after install is rejected when kubeconform reloads it.
        found = original(ctx)
        pins.write_text("schema_version: 1\ntools: {}\naddons: {}\n", encoding="utf-8")
        return found

    steps = tuple((c, corrupt if c == "LC006" else s) for c, s in plc.STEPS)
    monkeypatch.setattr(plc, "STEPS", steps)
    code, out = run(repo, FakeRunner())
    assert code == 3
    assert "tool pins" in report_of(out)["error"]


def test_missing_repo_pieces_are_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = plc.main(
        ["ci", "--repo-root", str(tmp_path), "--output-dir", str(tmp_path / "o")],
        runner=FakeRunner(),
    )
    assert code == 2
    assert "has no charts/vilna-service" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [[], ["ci"], ["unknown"], ["ci", "--tools-dir", "x"]])
def test_usage_errors_exit_2(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        plc.main(argv)
    assert raised.value.code == 2


def test_default_output_dir_and_finding_rendering() -> None:
    args = plc._build_parser().parse_args(["ci", "--repo-root", "."])
    assert args.output_dir == ".artifacts/platform-library-chart"
    assert plc.Finding("LC001", "f", "m").render() == "LC001 f: m"


def test_report_json_symlink_is_not_followed(
    repo: Path, installs: list[tuple[Any, ...]], tmp_path: Path
) -> None:
    """A planted report.json symlink is replaced, never written through."""
    out = repo.parent / "out"
    out.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("keep", encoding="utf-8")
    (out / "report.json").symlink_to(victim)
    code, _ = run(repo, FakeRunner(), out)
    assert code == 0
    assert victim.read_text(encoding="utf-8") == "keep"
    assert not (out / "report.json").is_symlink()
    assert report_of(out)["exit_code"] == 0


def test_report_write_failure_exits_3(
    repo: Path, installs: list[tuple[Any, ...]], capsys: pytest.CaptureFixture[str]
) -> None:
    """An unwritable report path is a tool error, not a traceback."""
    out = repo.parent / "out"
    (out / "report.json").mkdir(parents=True)
    code, _ = run(repo, FakeRunner(), out)
    assert code == 3
    assert "cannot write" in capsys.readouterr().err


def test_stale_work_and_render_are_removed_before_install(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed install must not leave the previous run's outputs behind."""
    out = repo.parent / "out"
    for name in ("work", "render"):
        (out / name).mkdir(parents=True)
        (out / name / "old.yaml").write_text("stale", encoding="utf-8")

    def fail(*args: Any, **kwargs: Any) -> None:
        raise pv.ToolError("download failed")

    monkeypatch.setattr(plc.pv, "install_tools", fail)
    code, _ = run(repo, FakeRunner(), out)
    assert code == 3
    assert not (out / "work").exists() and not (out / "render").exists()


def test_output_directory_that_is_a_file_is_exit_3(
    repo: Path, installs: list[tuple[Any, ...]], capsys: pytest.CaptureFixture[str]
) -> None:
    out = repo.parent / "out"
    out.write_text("not a directory", encoding="utf-8")
    code, _ = run(repo, FakeRunner(), out)
    assert code == 3
    assert "cannot create output directory" in capsys.readouterr().err


def test_render_step_error_names_the_real_render_directory(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    """LC007 errors name the real render directory under --output-dir."""
    runner = FakeRunner()
    runner.when(lambda argv: "kubeconform" in argv[0], FileNotFoundError("gone"))
    code, out = run(repo, runner)
    assert code == 3
    assert report_of(out)["error"].startswith(f"LC007 {out / 'render'}: ")


def test_a_second_run_on_the_same_output_directory_is_exit_3(
    repo: Path, installs: list[tuple[Any, ...]], capsys: pytest.CaptureFixture[str]
) -> None:
    out = repo.parent / "out"
    with plc._lock_out(out):
        code, _ = run(repo, FakeRunner(), out)
    assert code == 3
    assert f"output directory {out} is in use by another run" in capsys.readouterr().err
    assert not (out / "report.json").exists()


def test_lc007_fails_when_renders_of_this_run_disappear(
    repo: Path, installs: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    original = dict(plc.STEPS)["LC006"]

    def render_then_lose(ctx: Any) -> list[Any]:
        findings = original(ctx)
        for path in ctx.rendered:
            path.unlink()
        return findings

    steps = tuple(
        (code, render_then_lose if code == "LC006" else step)
        for code, step in plc.STEPS
    )
    monkeypatch.setattr(plc, "STEPS", steps)
    runner = FakeRunner()
    code, out = run(repo, runner)
    assert code == 1 and only_rules(out) == ["LC007"]
    message = report_of(out)["findings"][0]["message"]
    assert message.startswith("renders of this run are missing: ")
    assert not any(kubeconform(argv) for argv, _ in runner.calls)


@pytest.mark.parametrize(("kind", "rule"), [("valid", "LC006"), ("invalid", "LC008")])
def test_fixture_with_another_suffix_is_a_finding(
    repo: Path, installs: list[tuple[Any, ...]], kind: str, rule: str
) -> None:
    """T13: a fixture not ending in .yaml is a finding, not skipped."""
    folder = repo / "tests/charts/vilna-service-consumer/values" / kind
    (folder / "extra.yml").write_text("vilna-service: {}\n", encoding="utf-8")
    code, out = run(repo, FakeRunner())
    assert code == 1 and only_rules(out) == [rule]
    finding = report_of(out)["findings"][0]
    assert finding["file"].endswith(f"values/{kind}/extra.yml")
    assert finding["message"] == "fixture must end in .yaml"


@pytest.mark.parametrize(("kind", "rule"), [("valid", "LC006"), ("invalid", "LC008")])
def test_stray_fixture_is_reported_even_without_yaml_fixtures(
    repo: Path, installs: list[tuple[Any, ...]], kind: str, rule: str
) -> None:
    """T13: the stray-file finding comes before the empty-folder finding."""
    folder = repo / "tests/charts/vilna-service-consumer/values" / kind
    for path in folder.glob("*.yaml"):
        path.unlink()
    (folder / "only.yml").write_text("x: 1\n", encoding="utf-8")
    code, out = run(repo, FakeRunner())
    assert code == 1
    messages = [f["message"] for f in report_of(out)["findings"] if f["rule"] == rule]
    assert messages[0] == "fixture must end in .yaml"
    assert messages[1] in ("no valid fixtures", "no invalid fixtures")


def schema_of(out: Path) -> dict[str, Any]:
    path = out / "crd-schemas" / "example.com" / "widget_v1.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_t19_conversion_of_the_real_crd_closes_objects_and_keeps_the_root_open() -> (
    None
):
    """T19 (unit part): uses the real CRD_SOURCES, no repo copy."""
    (rel, pin), *_others = plc.CRD_SOURCES
    found = crd._crd_schemas(crd._read_crd(ROOT / rel, rel, pin), rel)
    assert [name for name, _ in found] == ["argoproj.io/rollout_v1alpha1.json"]
    schema = found[0][1]
    assert "additionalProperties" not in schema
    spec = schema["properties"]["spec"]
    pod_spec = spec["properties"]["template"]["properties"]["spec"]
    containers = pod_spec["properties"]["containers"]["items"]
    for closed in (spec, pod_spec, containers):
        assert closed["additionalProperties"] is False
    assert "automountServiceAccountToken" in pod_spec["properties"]


def test_t19_strict_closes_nested_objects_only() -> None:
    schema: dict[str, Any] = {
        "properties": {
            "a": {"properties": {"b": {"type": "string"}}},
            "list": {"type": "array", "items": {"properties": {"c": {}}}},
            "open": {
                "x-kubernetes-preserve-unknown-fields": True,
                "properties": {"d": {}},
            },
            "kept": {"additionalProperties": True, "properties": {"e": {}}},
            "properties": {"properties": {"f": {}}},
        },
        "oneOf": [{"properties": {"g": {}}}, "text", 3],
    }
    crd._strict(schema, root=True)
    props = schema["properties"]
    assert "additionalProperties" not in schema
    assert props["a"]["additionalProperties"] is False
    assert props["list"]["items"]["additionalProperties"] is False
    assert "additionalProperties" not in props["open"]
    assert props["kept"]["additionalProperties"] is True
    assert "additionalProperties" not in props
    assert props["properties"]["additionalProperties"] is False
    assert schema["oneOf"][0]["additionalProperties"] is False
    crd._strict("scalar")


def test_t19_strict_does_not_walk_default_example_enum_or_const_data() -> None:
    data = {"properties": {"inner": {"type": "string"}}}
    schema: dict[str, Any] = {
        "properties": {
            "a": {
                "type": "object",
                "properties": {"b": {}},
                "default": {"properties": {"x": 1}},
                "example": {"properties": {"x": 1}},
                "enum": [{"properties": {"x": 1}}],
                "const": {"properties": {"x": 1}},
            }
        }
    }
    crd._strict(schema, root=True)
    leaf = schema["properties"]["a"]
    assert leaf["additionalProperties"] is False
    for key in ("default", "example", "const"):
        assert leaf[key] == {"properties": {"x": 1}}
    assert leaf["enum"] == [{"properties": {"x": 1}}]
    assert crd._schema_children("default", data) == []


def test_t19_a_properties_value_that_is_not_a_mapping_is_left_alone() -> None:
    schema: dict[str, Any] = {"properties": ["not", "a", "map"]}
    crd._strict(schema)
    assert schema == {"properties": ["not", "a", "map"], "additionalProperties": False}


def test_t19_run_converts_the_crd_into_sorted_schema_files(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    code, out = run(repo, FakeRunner())
    assert code == 0
    text = (out / "crd-schemas/example.com/widget_v1.json").read_text(encoding="utf-8")
    assert text == json.dumps(json.loads(text), indent=2, sort_keys=True) + "\n"
    schema = schema_of(out)
    spec = schema["properties"]["spec"]
    assert "additionalProperties" not in schema
    assert spec["additionalProperties"] is False
    assert spec["properties"]["nested"]["additionalProperties"] is False
    assert spec["properties"]["items"]["items"]["additionalProperties"] is False
    assert "additionalProperties" not in spec["properties"]["open"]


def bad_crd(**changes: Any) -> dict[str, Any]:
    document = synthetic_crd_document()
    for dotted, value in changes.items():
        *parents, leaf = dotted.split("__")
        node = document
        for key in parents:
            node = node[int(key) if key.isdigit() else key]
        node[leaf] = value
    return document


BAD_CRDS: list[tuple[str, Any, str]] = [
    ("not-a-mapping", ["a", "list"], "not an apiextensions.k8s.io/v1 CRD"),
    ("wrong-kind", bad_crd(kind="ConfigMap"), "not an apiextensions.k8s.io/v1 CRD"),
    (
        "wrong-api-version",
        bad_crd(apiVersion="apiextensions.k8s.io/v1beta1"),
        "not an apiextensions.k8s.io/v1 CRD",
    ),
    ("group-path", bad_crd(spec__group="../etc"), "spec.group is not a DNS-1123"),
    ("group-upper", bad_crd(spec__group="Example.com"), "spec.group is not a DNS"),
    ("group-number", bad_crd(spec__group=7), "spec.group is not a DNS-1123"),
    (
        "group-long",
        bad_crd(spec__group=".".join(["a" * 60] * 5)),
        "spec.group is not a DNS-1123",
    ),
    ("kind-path", bad_crd(spec__names__kind="../Rollout"), "spec.names.kind does not"),
    ("kind-lower", bad_crd(spec__names__kind="widget"), "spec.names.kind does not"),
    ("kind-long", bad_crd(spec__names__kind="W" * 64), "spec.names.kind does not"),
    ("kind-missing", bad_crd(spec__names=None), "spec.names.kind does not"),
    ("no-versions", bad_crd(spec__versions=[]), "spec.versions is empty"),
    ("versions-not-list", bad_crd(spec__versions="v1"), "spec.versions is empty"),
    (
        "version-name",
        bad_crd(spec__versions__0__name="../v1"),
        "a version lacks a valid name or schema",
    ),
    (
        "version-name-number",
        bad_crd(spec__versions__0__name=1),
        "a version lacks a valid name or schema",
    ),
    (
        "version-not-mapping",
        bad_crd(spec__versions=["v1"]),
        "a version lacks a valid name or schema",
    ),
    (
        "no-schema",
        bad_crd(spec__versions__0__schema={}),
        "a version lacks a valid name or schema",
    ),
    (
        "schema-not-mapping",
        bad_crd(spec__versions__0__schema={"openAPIV3Schema": "x"}),
        "a version lacks a valid name or schema",
    ),
]


@pytest.mark.parametrize(
    ("document", "message"),
    [pytest.param(d, m, id=i) for i, d, m in BAD_CRDS],
)
def test_t20_a_malformed_crd_is_exit_3_with_a_report_and_no_kubeconform(
    repo: Path,
    installs: list[tuple[Any, ...]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    document: Any,
    message: str,
) -> None:
    use_crd_document(repo, monkeypatch, document)
    runner = FakeRunner()
    code, out = run(repo, runner)
    assert code == 3
    error = report_of(out)["error"]
    assert error.startswith(f"LC007 {out.resolve() / 'render'}: {SYNTHETIC_CRD}: ")
    assert message in error
    assert message in capsys.readouterr().err
    assert report_of(out)["exit_code"] == 3
    assert not any(kubeconform(argv) for argv, _ in runner.calls)


def test_t20_bytes_that_differ_from_the_recorded_hash_are_not_parsed(
    repo: Path,
    installs: list[tuple[Any, ...]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Invalid YAML under a wrong pin must fail on the hash, before any parse.
    use_crd(repo, monkeypatch, b"a: [unclosed\n", pin="0" * 64)
    runner = FakeRunner()
    code, out = run(repo, runner)
    assert code == 3
    error = report_of(out)["error"]
    assert "does not match recorded " + "0" * 64 in error
    assert "invalid YAML" not in error
    assert not any(kubeconform(argv) for argv, _ in runner.calls)
    assert not (out / "crd-schemas/example.com").exists()


def test_t20_a_missing_crd_file_is_exit_3(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    (repo / SYNTHETIC_CRD).unlink()
    runner = FakeRunner()
    code, out = run(repo, runner)
    assert code == 3
    assert f"{SYNTHETIC_CRD}: cannot read the CRD" in report_of(out)["error"]
    assert not any(kubeconform(argv) for argv, _ in runner.calls)


def test_t20_invalid_yaml_is_exit_3(
    repo: Path,
    installs: list[tuple[Any, ...]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_crd(repo, monkeypatch, b"a: [unclosed\n")
    runner = FakeRunner()
    code, out = run(repo, runner)
    assert code == 3
    assert f"{SYNTHETIC_CRD}: invalid YAML" in report_of(out)["error"]
    assert not any(kubeconform(argv) for argv, _ in runner.calls)


def test_t20_the_crd_is_not_read_when_nothing_was_rendered(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    shutil.rmtree(repo / "tests/charts/vilna-service-consumer/values/valid")
    (repo / SYNTHETIC_CRD).unlink()
    code, out = run(repo, FakeRunner())
    assert code == 1 and only_rules(out) == ["LC006"]


def test_t20_a_stale_schema_file_is_removed(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    out = repo.parent / "out"
    stale = out / "crd-schemas" / "old.example" / "gone_v1.json"
    stale.parent.mkdir(parents=True)
    stale.write_text("{}", encoding="utf-8")
    code, _ = run(repo, FakeRunner(), out)
    assert code == 0
    assert not stale.exists()
    assert (out / "crd-schemas/example.com/widget_v1.json").is_file()


def test_t21_kubeconform_argv_asks_only_the_local_crd_schemas_first(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    runner = FakeRunner()
    _, out = run(repo, runner)
    argv, _ = next(c for c in runner.calls if kubeconform(c[0]))
    pins = pv._tool_pins(
        repo / "platform" / "versions.yaml",
        pv.Deps(lambda: TODAY, runner, lambda url, timeout: b""),
    )["kubeconform"]
    base = pv._kubeconform_argv(
        out.resolve() / "tools/bin/kubeconform",
        pins,
        out.resolve() / "kubeconform-cache",
    )
    location = f"{out.resolve()}/crd-schemas/{plc.CRD_SCHEMA_TEMPLATE}"
    assert plc.CRD_SCHEMA_TEMPLATE == (
        "{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"
    )
    first = base.index("-schema-location")
    assert argv[first : first + 2] == ["-schema-location", location]
    assert argv[:first] + argv[first + 2 : len(base) + 2] == base
    renders = argv[len(base) + 2 :]
    assert sorted(Path(item).name for item in renders) == VALID
    assert all(Path(item).parent == out.resolve() / "render" for item in renders)


def test_t21_the_committed_crd_is_under_vendor_and_matches_its_recorded_hash() -> None:
    """T21: uses the real CRD_SOURCES, no repo copy."""
    assert plc.CRD_SOURCES
    for rel, pin in plc.CRD_SOURCES:
        assert rel.startswith("tests/charts/vendor/")
        assert ".." not in Path(rel).parts
        assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == pin


def test_t19_a_crd_with_a_timestamp_default_is_exit_3_with_a_report(
    repo: Path,
    installs: list[tuple[Any, ...]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = synthetic_crd_document()
    schema = document["spec"]["versions"][0]["schema"]["openAPIV3Schema"]
    schema["properties"]["spec"]["properties"]["name"]["default"] = dt.datetime(
        2020, 1, 2, 3, 4, 5, tzinfo=dt.timezone.utc
    )
    use_crd_document(repo, monkeypatch, document)
    runner = FakeRunner()
    code, out = run(repo, runner)
    assert code == 3
    error = report_of(out)["error"]
    assert f"{SYNTHETIC_CRD}: CRD is not JSON serializable" in error
    assert report_of(out)["exit_code"] == 3
    assert not any(kubeconform(argv) for argv, _ in runner.calls)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_t19_a_crd_with_a_non_finite_number_is_exit_3_with_a_report(
    repo: Path,
    installs: list[tuple[Any, ...]],
    monkeypatch: pytest.MonkeyPatch,
    value: float,
) -> None:
    document = synthetic_crd_document()
    schema = document["spec"]["versions"][0]["schema"]["openAPIV3Schema"]
    schema["properties"]["spec"]["properties"]["name"]["default"] = value
    use_crd_document(repo, monkeypatch, document)
    runner = FakeRunner()
    code, out = run(repo, runner)
    assert code == 3
    assert f"{SYNTHETIC_CRD}: CRD is not JSON serializable" in report_of(out)["error"]
    assert not any(kubeconform(argv) for argv, _ in runner.calls)


def test_t21_the_crd_upstream_provenance_pins_a_commit_and_agrees_with_the_path() -> (
    None
):
    """T21: recorded provenance only; nothing fetches the URL."""
    assert re.fullmatch(r"[0-9a-f]{40}", plc.CRD_UPSTREAM_COMMIT)
    assert plc.CRD_UPSTREAM_URL == (
        "https://raw.githubusercontent.com/argoproj/argo-rollouts/"
        f"{plc.CRD_UPSTREAM_COMMIT}/manifests/crds/rollout-crd.yaml"
    )
    (rel, _pin), *_others = plc.CRD_SOURCES
    assert f"argo-rollouts-{plc.CRD_UPSTREAM_TAG}/" in rel
    assert Path(rel).name == Path(plc.CRD_UPSTREAM_URL).name


def test_t21_the_crd_sources_cover_every_custom_kind_of_the_chart() -> None:
    """NFR-3: every CRD is pinned; uses the real CRD_SOURCES."""
    assert [Path(rel).name for rel, _ in plc.CRD_SOURCES] == [
        "rollout-crd.yaml",
        "httproute-crd.yaml",
        "analysis-template-crd.yaml",
        "servicemonitors-crd.yaml",
        "prometheusrules-crd.yaml",
    ]
    assert dict(plc.CRD_SOURCES)[
        "tests/charts/vendor/gateway-api-v1.7.0/httproute-crd.yaml"
    ] == ("182df77ee164806b699437708e6b508c511c670adaabf117042b2f9a16d6a3e7")


def test_t21_the_monitoring_crds_come_from_the_recorded_release() -> None:
    """S7.4: recorded provenance only; nothing fetches the URL."""
    assert re.fullmatch(r"[0-9a-f]{40}", plc.MONITORING_CRD_COMMIT)
    assert plc.MONITORING_CRD_COMMIT in plc.MONITORING_CRD_DIRECTORY
    for rel, pin in plc.CRD_SOURCES[3:]:
        assert f"prometheus-operator-{plc.MONITORING_CRD_TAG}/" in rel
        document = crd._read_crd(ROOT / rel, rel, pin)
        version = document["metadata"]["annotations"]["operator.prometheus.io/version"]
        assert f"v{version}" == plc.MONITORING_CRD_TAG


def test_t19_conversion_of_the_real_httproute_crd_closes_objects() -> None:
    """NFR-3: the vendored HTTPRoute CRD converts to strict v1 and v1beta1."""
    rel, pin = plc.CRD_SOURCES[1]
    found = crd._crd_schemas(crd._read_crd(ROOT / rel, rel, pin), rel)
    assert [name for name, _ in found] == [
        "gateway.networking.k8s.io/httproute_v1.json",
        "gateway.networking.k8s.io/httproute_v1beta1.json",
    ]
    schema = found[0][1]
    assert "additionalProperties" not in schema
    spec = schema["properties"]["spec"]
    rules = spec["properties"]["rules"]["items"]
    backend = rules["properties"]["backendRefs"]["items"]
    for closed in (spec, rules, backend):
        assert closed["additionalProperties"] is False


def test_t21_the_httproute_crd_provenance_agrees_with_the_bundle_and_the_file() -> None:
    """NFR-3: recorded provenance only; nothing fetches the URL."""
    assert plc.GATEWAY_API_BUNDLE_URL == (
        "https://github.com/kubernetes-sigs/gateway-api/releases/download/"
        f"{plc.GATEWAY_API_TAG}/standard-install.yaml"
    )
    spike = json.loads(
        (ROOT / "tests/k3d/edge-spike/versions.json").read_text(encoding="utf-8")
    )["gateway_api"]
    assert spike["version"] == plc.GATEWAY_API_TAG
    assert spike["channel"] == plc.GATEWAY_API_CHANNEL
    assert spike["url"] == plc.GATEWAY_API_BUNDLE_URL
    assert spike["sha256"] == plc.GATEWAY_API_BUNDLE_SHA256
    rel, _pin = plc.CRD_SOURCES[1]
    assert f"gateway-api-{plc.GATEWAY_API_TAG}/" in rel
    raw = (ROOT / rel).read_text(encoding="utf-8")
    assert f"# {plc.GATEWAY_API_BUNDLE_DOCUMENT}\n" in raw.split("apiVersion:", 1)[0]
    annotations = yaml.safe_load(raw)["metadata"]["annotations"]
    assert annotations["gateway.networking.k8s.io/bundle-version"] == (
        plc.GATEWAY_API_TAG
    )
    assert annotations["gateway.networking.k8s.io/channel"] == plc.GATEWAY_API_CHANNEL


SERVICE_RENDER = """\
apiVersion: v1
kind: Service
metadata:
  name: website
  namespace: default
spec:
  ports:
    - name: http
      port: 8080
    - name: broken
"""


def route_render(*refs: dict[str, Any], namespace: str = "default") -> str:
    """A render with the Service above and one HTTPRoute with these backends."""
    route = {
        "apiVersion": "gateway.networking.k8s.io/v1",
        "kind": "HTTPRoute",
        "metadata": {"name": "website", "namespace": namespace},
        "spec": {"rules": [{"backendRefs": list(refs)}, {"matches": []}, "bad"]},
    }
    return SERVICE_RENDER + "---\n" + yaml.safe_dump(route) + "---\nnull\n"


def render_minimal_as(stdout: str) -> FakeRunner:
    runner = FakeRunner()
    runner.when(
        lambda argv: (
            helm("template")(argv) and argv[-1].endswith("/valid/minimal.yaml")
        ),
        result(0, stdout=stdout),
    )
    return runner


@pytest.mark.usefixtures("without_admission")
def test_lc011_backend_refs_that_resolve_pass(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    render = route_render(
        {"group": "", "kind": "Service", "name": "website", "port": 8080},
        {"name": "website", "port": 8080},
        {"name": "website", "namespace": "default", "port": 8080},
    )
    code, out = run(repo, render_minimal_as(render))
    assert code == 0
    assert {"check": "LC011", "findings": 0} in report_of(out)["checks"]


@pytest.mark.parametrize(
    ("ref", "shown"),
    [
        ({"kind": "Service", "name": "api", "port": 8080}, "api:8080"),
        ({"kind": "Service", "name": "website", "port": 9090}, "website:9090"),
        ({"name": "website", "namespace": "other", "port": 8080}, "website:8080"),
        ({"name": "website"}, "website:None"),
        ({"name": "website", "port": "8080"}, "website:8080"),
        ({"name": "website", "port": True}, "website:True"),
    ],
)
@pytest.mark.usefixtures("without_admission")
def test_lc011_backend_ref_without_a_matching_service_port_is_a_finding(
    repo: Path, installs: list[tuple[Any, ...]], ref: dict[str, Any], shown: str
) -> None:
    """FR-2/AC2: a missing Service, port, namespace or numeric port fails."""
    code, out = run(repo, render_minimal_as(route_render(ref)))
    assert code == 1 and only_rules(out) == ["LC011"]
    finding = report_of(out)["findings"][0]
    assert finding["file"] == str(out.resolve() / "render" / "minimal.yaml")
    assert finding["message"] == (
        f"HTTPRoute website backendRef {shown} has no matching Service port"
    )


@pytest.mark.usefixtures("without_admission")
def test_lc011_ignores_backends_that_are_not_core_services(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    render = route_render(
        {"group": "example.com", "kind": "Backend", "name": "x", "port": 1},
        {"group": "example.com", "kind": "Service", "name": "x", "port": 1},
        {"kind": "ServiceImport", "name": "x", "port": 1},
    )
    code, out = run(repo, render_minimal_as(render))
    assert code == 0 and only_rules(out) == []


@pytest.mark.usefixtures("without_admission")
def test_lc011_route_in_another_namespace_needs_its_own_service(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    render = route_render({"name": "website", "port": 8080}, namespace="edge")
    code, out = run(repo, render_minimal_as(render))
    assert code == 1 and only_rules(out) == ["LC011"]


def test_lc011_a_render_that_is_not_yaml_is_a_finding(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    code, out = run(repo, render_minimal_as("kind: [unclosed\n"))
    assert code == 1 and "LC011" in only_rules(out)
    finding = next(f for f in report_of(out)["findings"] if f["rule"] == "LC011")
    assert finding["message"].startswith("render is not valid YAML: ")


# ----------------------------------------------------- priorityClassName (S38.5)

LIBRARY = ROOT / "charts/vilna-service"
PRIORITY_ENUM = ["vilna-prod", "vilna-batch", "vilna-test"]


def test_priority_class_schema_is_an_optional_enum() -> None:
    schema = json.loads((LIBRARY / "values.schema.json").read_text(encoding="utf-8"))
    assert schema["properties"]["priorityClassName"] == {
        "type": "string",
        "enum": PRIORITY_ENUM,
    }
    assert "priorityClassName" not in schema["required"]
    assert "vilna-platform" not in PRIORITY_ENUM


def test_priority_class_is_absent_from_the_library_defaults() -> None:
    values = yaml.safe_load((LIBRARY / "values.yaml").read_text(encoding="utf-8"))
    assert "priorityClassName" not in values


def test_priority_class_reaches_the_pod_template_only_when_set() -> None:
    text = (LIBRARY / "templates/_rollout.tpl").read_text(encoding="utf-8")
    assert text.count("priorityClassName") == 2
    assert "{{- with $v.priorityClassName }}" in text
    template = text[text.index("  template:") :]
    assert template.index("priorityClassName") < template.index("containers:")


def test_library_version_matches_every_consumer_dependency() -> None:
    version = yaml.safe_load((LIBRARY / "Chart.yaml").read_text(encoding="utf-8"))[
        "version"
    ]
    assert version == "0.15.0"
    for name in ("vilna-service-consumer", "vilna-service-aliased-consumer"):
        chart = yaml.safe_load(
            (ROOT / "tests/charts" / name / "Chart.yaml").read_text(encoding="utf-8")
        )
        assert [d["version"] for d in chart["dependencies"]] == [version]


@pytest.mark.skipif(shutil.which("helm") is None, reason="helm is not installed")
@pytest.mark.parametrize("value", [None, *PRIORITY_ENUM, "vilna-platform", 5])
def test_priority_class_renders_or_is_rejected_by_real_helm(
    tmp_path: Path, value: Any
) -> None:
    consumer = tmp_path / "tests/charts/vilna-service-consumer"
    shutil.copytree(ROOT / "tests/charts/vilna-service-consumer", consumer)
    shutil.copytree(LIBRARY, tmp_path / "charts/vilna-service")
    shutil.copytree(LIBRARY, consumer / "charts/vilna-service")
    argv = ["helm", "template", "x", str(consumer)]
    argv += ["-f", str(consumer / "values/valid/minimal.yaml")]
    if value is not None:
        argv += ["--set", f"vilna-service.priorityClassName={value}"]
    home = str(tmp_path / "helm")
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": home}
    env["PATH"] += ":" + str(Path(str(shutil.which("helm"))).parent)
    out = subprocess.run(  # nosec B603
        argv, capture_output=True, text=True, check=False, env=env
    )
    if value in (None, *PRIORITY_ENUM):
        assert out.returncode == 0, out.stderr
        rendered = [d for d in yaml.safe_load_all(out.stdout) if d]
        rollout = next(d for d in rendered if d["kind"] == "Rollout")
        pod = rollout["spec"]["template"]["spec"]
        assert pod.get("priorityClassName") == value
    else:
        assert out.returncode != 0
        assert "at '/priorityClassName'" in out.stderr


@pytest.mark.skipif(shutil.which("helm") is None, reason="helm is not installed")
@pytest.mark.parametrize(
    ("namespace", "kinds"),
    [
        ("user-service-test", ["ConfigMap", "Job"]),
        ("kafka-test", []),
        ("user-service", None),
    ],
)
def test_the_gateway_check_alone_is_for_the_services_of_test_only(
    tmp_path: Path, namespace: str, kinds: list[str] | None
) -> None:
    consumer = tmp_path / "consumer"
    shutil.copytree(ROOT / "tests/charts/vilna-service-consumer", consumer)
    shutil.copytree(LIBRARY, consumer / "charts/vilna-service")
    # As a chart that does not use vilna-service.all.
    context = 'dict "root" . "v" (index .Values "vilna-service")'
    call = f'{{{{ include "vilna-service.gatewaycheck" ({context}) }}}}\n'
    (consumer / "templates/all.yaml").write_text(call, encoding="utf-8")
    check = {"enabled": True, "host": "api.example", "origin": "https://app.example"}
    values = consumer / "values/valid/minimal.yaml"
    argv = [str(shutil.which("helm")), "template", "x", str(consumer), "-n", namespace]
    argv += ["-f", str(values)]
    argv += ["--set-json", f"vilna-service.gatewayCheck={json.dumps(check)}"]
    out = subprocess.run(  # nosec B603
        argv, capture_output=True, text=True, check=False
    )
    if kinds is None:
        assert out.returncode != 0
        assert "gatewayCheck.enabled is for test only" in out.stderr
        return
    assert out.returncode == 0, out.stderr
    rendered = [doc["kind"] for doc in yaml.safe_load_all(out.stdout) if doc]
    assert sorted(rendered) == kinds


LATEST_DEPLOYMENT = (
    "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: x\n"
    "spec:\n  template:\n    spec:\n      containers:\n"
    "        - name: x\n          image: ghcr.io/vilnacrm-org/x:latest\n"
)


def test_lc012_a_render_with_latest_is_denied(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    code, out = run(repo, render_minimal_as(LATEST_DEPLOYMENT))
    assert code == 1 and set(only_rules(out)) == {"LC012"}
    finding = report_of(out)["findings"][0]
    assert finding["file"] == f"{plc.CONSUMER}/values/valid/minimal.yaml"
    assert finding["message"].startswith("AD001 Deployment/x container x: image")


def test_lc012_tenancy_kinds_are_denied_unless_the_fixture_enables_them(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    policy = "apiVersion: v1\nkind: ResourceQuota\nmetadata:\n  name: q\n"
    runner = FakeRunner()
    runner.when(
        lambda argv: helm("template")(argv) and argv[-1].endswith("/minimal.yaml"),
        result(0, stdout=policy),
    )
    runner.when(
        lambda argv: (
            helm("template")(argv) and argv[-1].endswith("/platform-objects.yaml")
        ),
        result(0, stdout=policy),
    )
    code, out = run(repo, runner)
    assert code == 1 and only_rules(out) == ["LC012"]
    assert report_of(out)["findings"][0]["file"].endswith("/valid/minimal.yaml")


def test_lc012_a_failing_base_case_is_a_finding(
    repo: Path, installs: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = yaml.safe_load(LATEST_DEPLOYMENT)
    monkeypatch.setattr(plc.cases, "base", lambda: broken)
    monkeypatch.setattr(plc.cases, "DENIED", {})
    code, out = run(repo, FakeRunner())
    assert code == 1 and set(only_rules(out)) == {"LC012"}
    assert report_of(out)["findings"][0]["file"].startswith("admission case ")


def test_lc012_a_case_that_is_not_denied_is_a_finding(
    repo: Path, installs: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(plc.cases, "DENIED", {"never": ("AD004", lambda doc: None)})
    code, out = run(repo, FakeRunner())
    assert code == 1 and only_rules(out) == ["LC012"]
    finding = report_of(out)["findings"][0]
    assert finding["file"] == "admission case never"
    assert "expected AD004" in finding["message"]


def test_lc012_a_render_with_a_non_mapping_document_is_a_finding(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    code, out = run(repo, render_minimal_as("- not a mapping\n"))
    assert code == 1 and "LC012" in only_rules(out)
    finding = next(f for f in report_of(out)["findings"] if f["rule"] == "LC012")
    assert finding["message"] == "every YAML document must be a mapping"


QUERY_TEMPLATE = """
kind: AnalysisTemplate
spec:
  metrics:
    - name: visitor-errors
      provider: {prometheus: {query: 'up{hash="{{args.canary-hash}}"}'}}
    - name: load
      provider: {job: {}}
---
kind: Service
"""


def queries(tmp_path: Path, render: str | None) -> tuple[int, Path]:
    if render is not None:
        (tmp_path / "render").mkdir()
        (tmp_path / "render" / plc.QUERIES_FIXTURE).write_text(render, "utf-8")
    argv = ["queries", "--repo-root", str(ROOT), "--output-dir", str(tmp_path)]
    return plc.main(argv), tmp_path / "queries"


def test_the_charts_container_mounts_the_query_tests() -> None:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    mounts = {item["target"]: item for item in compose["services"]["charts"]["volumes"]}
    folder = str(Path(plc.QUERIES_TESTS).parent)
    assert mounts[f"/workspace/{folder}"] == {
        "type": "bind",
        "source": f"./{folder}",
        "target": f"/workspace/{folder}",
        "read_only": True,
    }


def test_queries_become_recording_rules_next_to_their_tests(tmp_path: Path) -> None:
    code, out = queries(tmp_path, QUERY_TEMPLATE)
    assert code == 0
    groups = yaml.safe_load((out / "rules.yaml").read_text(encoding="utf-8"))["groups"]
    assert groups[0]["rules"] == [
        {"record": "analysis:visitor_errors", "expr": 'up{hash="canaryhash"}'}
    ]
    tests = yaml.safe_load((out / "analysis_test.yaml").read_text(encoding="utf-8"))
    assert tests["rule_files"] == ["rules.yaml"]


@pytest.mark.parametrize(
    ("render", "message"), [(None, "run ci first"), ("kind: Service", "no Analysis")]
)
def test_queries_without_a_render_or_a_query_fail(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    render: str | None,
    message: str,
) -> None:
    assert queries(tmp_path, render)[0] == 3
    assert message in capsys.readouterr().err
