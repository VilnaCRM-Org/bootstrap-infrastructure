"""Library chart helper tests: LC001-LC009, exit codes and isolation (T10-T13, T16)."""

from __future__ import annotations

import datetime as dt
import importlib
import json
import shutil
import subprocess  # nosec B404
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
plc = importlib.import_module("platform_library_chart")
pv = importlib.import_module("platform_versions")

TODAY = dt.date(2026, 12, 20)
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
            return result(0, stdout="kind: ServiceAccount\n")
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


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(ROOT / "charts", root / "charts")
    shutil.copytree(ROOT / "tests" / "charts", root / "tests" / "charts")
    (root / "platform").mkdir()
    shutil.copy(ROOT / "platform" / "versions.yaml", root / "platform")
    return root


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
        f"LC00{n}" for n in range(1, 10)
    ]
    assert all(item["findings"] == 0 for item in data["checks"])
    assert len(installs) == 1
    pins, dest = installs[0][0], installs[0][1]
    assert pins == repo.resolve() / "platform" / "versions.yaml"
    assert dest == out.resolve() / "tools"
    assert installs[0][3] == ("helm", "kubeconform", "helm-unittest")
    assert sorted(path.name for path in (out / "render").iterdir()) == [
        "full.yaml",
        "minimal.yaml",
        "no-serviceaccount.yaml",
    ]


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
    assert len(runner.helm_calls("template")) == 3 + 8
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
    assert argv[argv.index("-schema-location") + 1] == pins["schema_location"]
    assert sorted(Path(item).name for item in argv[-3:]) == [
        "full.yaml",
        "minimal.yaml",
        "no-serviceaccount.yaml",
    ]
    assert set(kwargs["env"]) - set(pv._PASSTHROUGH_ENV) == {"PATH", "HOME"}
    assert kwargs["check"] is False and kwargs["capture_output"] is True


def test_t16_every_helm_call_gets_exactly_the_isolated_environment(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    runner = FakeRunner()
    _, out = run(repo, runner)
    home = out.resolve() / "helm-home"
    helm_calls = [c for c in runner.calls if Path(c[0][0]).name == "helm"]
    assert len(helm_calls) == 2 + 3 + 8 + 1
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
    "name", ["work", "render", "tools", "helm-home", "kubeconform-cache"]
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
    assert only_rules(out) == ["LC006"] * 3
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


def test_findings_do_not_stop_later_checks(
    repo: Path, installs: list[tuple[Any, ...]]
) -> None:
    runner = FakeRunner()
    runner.when(helm("lint"), result(1, stderr="lint\n"))
    runner.when(helm("unittest"), result(1, stderr="ut\n"))
    code, out = run(repo, runner)
    assert code == 1
    assert only_rules(out) == ["LC003", "LC004", "LC009"]
    assert len(report_of(out)["checks"]) == 9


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
