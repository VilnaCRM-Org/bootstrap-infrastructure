"""Unit tests for repo-local Python script entrypoints."""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = PROJECT_ROOT / "scripts"


def load_script_module(monkeypatch: pytest.MonkeyPatch, module_name: str):
    """Import a script module from the repo-local scripts directory."""
    monkeypatch.syspath_prepend(str(SCRIPTS_DIR))
    importlib.invalidate_caches()
    sys.modules.pop(module_name, None)
    return importlib.import_module(module_name)


def test_script_support_helpers_cover_local_script_utilities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise the shared helper functions used by the new Python scripts."""
    module = load_script_module(monkeypatch, "_script_support")
    command_result = module.run(
        [sys.executable, "-c", "print('ok')"],
        capture_output=True,
    )

    assert module.repo_root("/tmp/repo/scripts/tool.py") == Path("/tmp/repo")
    assert module.split_values(None) == []
    assert module.split_values('dev, "qa env"') == ["dev", "qa env"]
    assert command_result.stdout == "ok\n"


def test_find_uv_binary_prefers_env_and_supports_fallbacks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Find uv from env, PATH, fallback, and surface a helpful error when absent."""
    module = load_script_module(monkeypatch, "_script_support")
    env_uv = tmp_path / "uv-env"
    env_uv.write_text("", encoding="utf-8")
    os.chmod(env_uv, 0o755)
    path_uv = tmp_path / "uv-path"
    path_uv.write_text("", encoding="utf-8")
    os.chmod(path_uv, 0o755)

    monkeypatch.setenv("UV_BIN", str(env_uv))
    assert module.find_uv_binary() == str(env_uv)

    missing_env_uv = tmp_path / "missing-uv"
    monkeypatch.setenv("UV_BIN", str(missing_env_uv))
    monkeypatch.setattr(module.shutil, "which", lambda name: str(path_uv))
    assert module.find_uv_binary() == str(path_uv)

    monkeypatch.delenv("UV_BIN", raising=False)
    monkeypatch.setattr(module.shutil, "which", lambda name: str(path_uv))
    assert module.find_uv_binary() == str(path_uv)

    monkeypatch.setattr(module.shutil, "which", lambda name: None)
    monkeypatch.setattr(
        module.Path, "is_file", lambda self: str(self) == "/usr/local/bin/uv"
    )
    monkeypatch.setattr(
        module.os, "access", lambda path, mode: str(path) == "/usr/local/bin/uv"
    )
    assert module.find_uv_binary() == "/usr/local/bin/uv"

    monkeypatch.setattr(module.Path, "is_file", lambda self: False)
    monkeypatch.setattr(module.os, "access", lambda path, mode: False)
    with pytest.raises(SystemExit, match="127"):
        module.find_uv_binary()
    assert "uv executable not found" in capsys.readouterr().err


def test_doctor_main_reports_missing_and_ready_states(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Cover prerequisite detection for the repo doctor command."""
    module = load_script_module(monkeypatch, "doctor")
    assert module._version([sys.executable, "-c", "print('version')"]) == "version"

    monkeypatch.setattr(module.shutil, "which", lambda name: None)
    assert module.main() == 1
    assert "docker: missing" in capsys.readouterr().err

    monkeypatch.setattr(module.shutil, "which", lambda name: "/usr/bin/docker")
    monkeypatch.setattr(
        module,
        "_version",
        lambda command: (_ for _ in ()).throw(
            subprocess.CalledProcessError(1, command)
        ),
    )
    assert module.main() == 1
    assert "docker: missing or not installed" in capsys.readouterr().err

    env_file = tmp_path / ".env"
    env_file.write_text("KEY=value\n", encoding="utf-8")
    monkeypatch.setenv("COMPOSE_ENV_FILE", str(env_file))
    monkeypatch.setenv("COMPOSE_SERVICE", "pulumi")
    monkeypatch.setenv("PULUMI_DIR", str(tmp_path / "missing"))
    monkeypatch.setattr(
        module,
        "_version",
        lambda command: (
            (_ for _ in ()).throw(subprocess.CalledProcessError(1, command))
            if "--short" in command
            else "Docker version 1.0.0"
        ),
    )
    assert module.main() == 1
    assert "docker compose: missing" in capsys.readouterr().err

    monkeypatch.setattr(
        module,
        "_version",
        lambda command: "2.0.0" if "--short" in command else "Docker version 1.0.0",
    )
    assert module.main() == 1
    assert "pulumi directory missing" in capsys.readouterr().err

    pulumi_dir = tmp_path / "pulumi"
    pulumi_dir.mkdir()
    monkeypatch.setenv("PULUMI_DIR", str(pulumi_dir))
    assert module.main() == 0
    output = capsys.readouterr().out
    assert "effective env file:" in output
    assert "env file present: yes" in output

    monkeypatch.setenv("COMPOSE_ENV_FILE", str(tmp_path / "absent.env"))
    assert module.main() == 1
    assert "env file present: no" in capsys.readouterr().err


def test_prepare_docker_context_main_bootstraps_and_rejects_invalid_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Create the local Docker context safely and reject invalid .env paths."""
    module = load_script_module(monkeypatch, "prepare_docker_context")
    home_dir = tmp_path / "home"
    repo_dir = tmp_path / "repo"
    home_dir.mkdir()
    repo_dir.mkdir()
    monkeypatch.setenv("HOME", str(home_dir))
    monkeypatch.chdir(repo_dir)

    assert module.main() == 1
    assert ".env.empty not found" in capsys.readouterr().err

    (repo_dir / ".env.empty").write_text("KEY=value\n", encoding="utf-8")
    target_env = tmp_path / "target.env"
    target_env.write_text("TARGET=value\n", encoding="utf-8")
    (repo_dir / ".env").symlink_to(target_env)
    assert module.main() == 1
    assert ".env must be a regular file" in capsys.readouterr().err
    (repo_dir / ".env").unlink()

    missing_env_target = tmp_path / "missing.env"
    (repo_dir / ".env").symlink_to(missing_env_target)
    assert module.main() == 1
    assert ".env must be a regular file" in capsys.readouterr().err
    (repo_dir / ".env").unlink()

    backend_target = tmp_path / "backend-target"
    backend_target.mkdir()
    (repo_dir / ".pulumi-backend").symlink_to(backend_target, target_is_directory=True)
    assert module.main() == 1
    assert ".pulumi-backend must be a regular directory" in capsys.readouterr().err
    (repo_dir / ".pulumi-backend").unlink()

    assert module.main() == 0
    assert not list(home_dir.iterdir())
    assert (repo_dir / ".env").read_text(encoding="utf-8") == "KEY=value\n"
    assert (repo_dir / ".pulumi-backend").is_dir()
    (repo_dir / ".env").write_text("LOCAL=value\n", encoding="utf-8")
    assert module.main() == 0
    assert (repo_dir / ".env").read_text(encoding="utf-8") == "LOCAL=value\n"


def test_prepare_docker_context_helpers_reject_non_directories(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Exercise helper guards that reject symlinks and non-directory paths."""
    module = load_script_module(monkeypatch, "prepare_docker_context")
    regular_dir = tmp_path / "regular-dir"
    regular_dir.mkdir()
    symlink_dir = tmp_path / "symlink-dir"
    symlink_dir.symlink_to(regular_dir, target_is_directory=True)
    plain_file = tmp_path / "plain-file"
    plain_file.write_text("x\n", encoding="utf-8")

    assert module._is_regular_directory_path(regular_dir, "regular-dir") is True
    assert module._is_regular_directory_path(symlink_dir, "symlink-dir") is False

    with pytest.raises(NotADirectoryError):
        module._ensure_dir(symlink_dir, 0o700)
    with pytest.raises(NotADirectoryError):
        module._ensure_dir(plain_file, 0o700)


def test_report_maintainability_trends_main_handles_git_and_wily_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Cover skipped and successful maintainability-report generation."""
    module = load_script_module(monkeypatch, "report_maintainability_trends")
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    monkeypatch.setattr(module, "repo_root", lambda _: repo_dir)
    monkeypatch.setenv("ROOT_DIR", str(repo_dir))
    monkeypatch.setenv("QUALITY_ARTIFACT_DIR", "reports")
    monkeypatch.setenv("WILY_TARGETS", "pulumi,policy")

    skip_calls: list[list[str]] = []

    def fake_skip_run(command, **kwargs):
        skip_calls.append(command)
        if command[:2] == ["git", "rev-parse"]:
            return subprocess.CompletedProcess(command, 1)
        if command[:4] == ["uv", "run", "radon", "mi"]:
            return subprocess.CompletedProcess(
                command, 0, stdout="pulumi/clusters.py - A (100.00)\n"
            )
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(module, "run", fake_skip_run)
    assert module.main() == 0
    skip_report = repo_dir / "reports" / "wily-rank.txt"
    skip_report_text = skip_report.read_text(encoding="utf-8")
    assert "Wily maintainability report skipped" in skip_report_text
    assert "Current maintainability snapshot from radon" in skip_report_text
    assert "pulumi/clusters.py - A (100.00)" in skip_report_text
    assert any(command[:4] == ["uv", "run", "radon", "mi"] for command in skip_calls)

    calls: list[list[str]] = []
    rank_stdout = "ranked output\n"
    cache_dir = repo_dir / "reports" / "wily-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "stale.txt").write_text("stale\n", encoding="utf-8")

    def fake_run(command, **kwargs):
        calls.append(command)
        if command[:3] == ["git", "rev-parse", "--is-inside-work-tree"]:
            return subprocess.CompletedProcess(command, 0)
        if command[:3] == ["git", "rev-parse", "--verify"]:
            return subprocess.CompletedProcess(command, 0)
        if "rank" in command:
            return subprocess.CompletedProcess(command, 0, stdout=rank_stdout)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(module, "run", fake_run)
    assert module.main() == 0
    monkeypatch.setenv("QUALITY_ARTIFACT_DIR", str(tmp_path / "absolute-reports"))
    assert module.main() == 0
    assert not cache_dir.joinpath("stale.txt").exists()
    assert (repo_dir / "reports" / "wily-rank.txt").read_text(
        encoding="utf-8"
    ) == rank_stdout
    assert any(
        command[:3] == ["uv", "run", "wily"] and "build" in command for command in calls
    )
    assert any(
        command[:3] == ["uv", "run", "wily"] and "rank" in command for command in calls
    )

    symlink_reports_dir = repo_dir / "symlink-reports"
    symlink_reports_dir.mkdir(parents=True, exist_ok=True)
    symlink_cache_target = tmp_path / "symlink-target"
    symlink_cache_target.write_text("stale\n", encoding="utf-8")
    symlink_cache_dir = symlink_reports_dir / "wily-cache"
    symlink_cache_dir.symlink_to(symlink_cache_target)
    monkeypatch.setenv("QUALITY_ARTIFACT_DIR", str(symlink_reports_dir))
    calls.clear()
    assert module.main() == 0
    assert not symlink_cache_dir.exists()


def test_report_maintainability_trends_snapshot_fallback_records_radon_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Keep fallback maintainability evidence useful when radon cannot run."""
    module = load_script_module(monkeypatch, "report_maintainability_trends")
    report_path = tmp_path / "wily-rank.txt"

    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(
            command,
            1,
            stdout="partial output\n",
            stderr="radon failed\n",
        )

    monkeypatch.setattr(module, "run", fake_run)
    module._write_current_snapshot_report(
        root_dir=tmp_path,
        wily_report=report_path,
        wily_targets=["pulumi"],
        reason="history unavailable",
    )

    report_text = report_path.read_text(encoding="utf-8")
    assert "Radon current snapshot unavailable" in report_text
    assert "partial output" in report_text
    assert "radon failed" in report_text

    def fake_empty_failure(command, **kwargs):
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="")

    empty_report_path = tmp_path / "empty-wily-rank.txt"
    monkeypatch.setattr(module, "run", fake_empty_failure)
    module._write_current_snapshot_report(
        root_dir=tmp_path,
        wily_report=empty_report_path,
        wily_targets=["pulumi"],
        reason="history unavailable",
    )

    empty_report_text = empty_report_path.read_text(encoding="utf-8")
    assert "Radon current snapshot unavailable" in empty_report_text
    assert "stdout:" not in empty_report_text
    assert "stderr:" not in empty_report_text


def test_run_mutation_tests_main_uses_configurable_paths_and_runner(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Build the coverage and mutmut commands from the configured environment."""
    module = load_script_module(monkeypatch, "run_mutation_tests")
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    coverage_file = repo_dir / ".coverage.old"
    coverage_file.write_text("stale\n", encoding="utf-8")
    coverage_config = repo_dir / ".coveragerc"
    coverage_config.write_text("[run]\nbranch = True\n", encoding="utf-8")
    (repo_dir / ".coverage-dir").mkdir()
    monkeypatch.setattr(module, "repo_root", lambda _: repo_dir)
    monkeypatch.setattr(module, "find_uv_binary", lambda: "uv")
    monkeypatch.setenv("MUTATION_PATHS", "pulumi/clusters,scripts")
    monkeypatch.setenv(
        "MUTATION_TEST_TARGETS",
        "tests/unit/test_environment_component.py tests/unit/test_guardrails.py",
    )
    monkeypatch.setenv("MUTATION_TESTS_DIR", "tests/unit")
    monkeypatch.setenv("MUTATION_COVERAGE_TARGETS", "tests/unit/test_guardrails.py")
    monkeypatch.setenv("MUTATION_TEST_TIME_MULTIPLIER", "4")
    monkeypatch.setenv(
        "MUTATION_RUNNER", "uv run pytest -q tests/unit/test_guardrails.py"
    )

    calls: list[list[str]] = []
    monkeypatch.setattr(
        module,
        "run",
        lambda command, **kwargs: (
            calls.append(command) or subprocess.CompletedProcess(command, 0)
        ),
    )

    assert module.main() == 0
    assert not coverage_file.exists()
    assert coverage_config.exists()
    assert calls[0] == [
        "uv",
        "run",
        "pytest",
        "-q",
        "--cov=pulumi/clusters",
        "--cov=scripts",
        "--cov-branch",
        "--cov-report=",
        "tests/unit/test_guardrails.py",
    ]
    assert calls[1] == [
        "uv",
        "run",
        "mutmut",
        "run",
        "--paths-to-mutate",
        "pulumi/clusters,scripts",
        "--runner",
        "uv run pytest -q tests/unit/test_guardrails.py",
        "--tests-dir",
        "tests/unit",
        "--test-time-multiplier",
        "4",
        "--use-coverage",
    ]


def test_mutation_runner_stops_at_first_failure_but_baseline_runs_all(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Repeated failing outputs must not inflate the time of a mutant."""
    module = load_script_module(monkeypatch, "run_mutation_tests")
    monkeypatch.setattr(module, "repo_root", lambda _: tmp_path)
    monkeypatch.setattr(module, "find_uv_binary", lambda: "uv")
    for name in (
        "MUTATION_PATHS",
        "MUTATION_RUNNER",
        "MUTATION_TEST_TARGETS",
        "MUTATION_COVERAGE_TARGETS",
        "MUTATION_TEST_TIME_MULTIPLIER",
    ):
        monkeypatch.delenv(name, raising=False)
    commands: list[list[str]] = []
    monkeypatch.setattr(module, "run", lambda command, **kw: commands.append(command))
    assert module.main() == 0
    targets = [
        "tests/unit/test_canary_gate.py",
        "tests/unit/test_holds.py",
        "tests/unit/test_soak.py",
    ]
    assert all((PROJECT_ROOT / target).is_file() for target in targets)
    baseline, mutation = commands
    assert baseline[-3:] == targets
    assert "-x" not in baseline
    assert mutation[mutation.index("--paths-to-mutate") + 1] == (
        "scripts/_canary_gate.py,scripts/_holds.py,scripts/_soak.py"
    )
    assert mutation[mutation.index("--runner") + 1] == (
        "uv run pytest -q -x " + " ".join(targets)
    )
    assert mutation[mutation.index("--test-time-multiplier") + 1] == "3"
