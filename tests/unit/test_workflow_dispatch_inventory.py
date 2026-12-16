"""Unit tests for the workflow_dispatch guard inventory and input lint."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from types import ModuleType

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
GUARD = "./.github/workflows/dispatch-guard.yml"
RERUN = (
    "github.event_name != 'workflow_dispatch' "
    "|| github.triggering_actor == github.actor"
)

GUARDED = f"""
name: Guarded
on:
  workflow_dispatch:
jobs:
  dispatch-guard:
    uses: {GUARD}
    with:
      allowlist: a
  build:
    needs: dispatch-guard
    if: {RERUN}
    runs-on: ubuntu-latest
  deploy:
    needs: [build]
    if: {RERUN}
    runs-on: ubuntu-latest
  other:
    needs:
      - build
    if: (github.ref == 'x') && ({RERUN})
    runs-on: ubuntu-latest
"""


@pytest.fixture
def inventory(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """Import the inventory script from the repo-local scripts directory."""
    monkeypatch.syspath_prepend(str(SCRIPTS_DIR))
    importlib.invalidate_caches()
    sys.modules.pop("workflow_dispatch_inventory", None)
    return importlib.import_module("workflow_dispatch_inventory")


def write_workflows(tmp_path: Path, **files: str) -> Path:
    """Write named workflow files into a temporary workflows directory."""
    directory = tmp_path / "workflows"
    directory.mkdir()
    for name, content in files.items():
        (directory / f"{name}.yml").write_text(content, encoding="utf-8")
    return directory


def run_main(
    inventory: ModuleType, directory: Path, tmp_path: Path, *extra: str
) -> int:
    """Run main against a temporary workflows directory and empty baseline."""
    return inventory.main(
        [
            "--workflows-dir",
            str(directory),
            "--baseline",
            str(tmp_path / "baseline.txt"),
            *extra,
        ]
    )


def test_repository_workflows_pass_check(inventory: ModuleType) -> None:
    """Every real dispatchable workflow is guarded."""
    assert inventory.main(["--check"]) == 0  # nosec B101


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("workflow_dispatch", {"workflow_dispatch"}),
        (["push", "workflow_dispatch"], {"push", "workflow_dispatch"}),
        ({"push": None}, {"push"}),
        (None, set()),
    ],
)
def test_triggers_shapes(inventory: ModuleType, raw: object, expected: set) -> None:
    """Trigger parsing accepts string, list and mapping forms."""
    assert set(inventory._triggers({"on": raw})) == expected  # nosec B101


def test_triggers_reads_yaml_boolean_key(inventory: ModuleType) -> None:
    """PyYAML parses the `on` key as True."""
    assert "push" in inventory._triggers({True: {"push": None}})  # nosec B101


def test_jobs_and_needs_shapes(inventory: ModuleType) -> None:
    """Jobs and needs normalize unexpected shapes."""
    assert inventory._jobs({"jobs": "x"}) == {}  # nosec B101
    assert inventory._jobs({"jobs": {"a": {}}}) == {"a": {}}  # nosec B101
    assert inventory._needs({"needs": "a"}) == ["a"]  # nosec B101
    assert inventory._needs({"needs": ["a", "b"]}) == ["a", "b"]  # nosec B101
    assert inventory._needs({}) == []  # nosec B101


def test_guarded_workflow_passes(inventory: ModuleType, tmp_path: Path) -> None:
    """A first guard job that every job transitively needs passes."""
    directory = write_workflows(tmp_path, guarded=GUARDED)
    assert run_main(inventory, directory, tmp_path, "--check") == 0  # nosec B101


def test_missing_guard_fails(
    inventory: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dispatchable workflow without the guard fails the check."""
    directory = write_workflows(
        tmp_path,
        bare="on:\n  workflow_dispatch:\njobs:\n  a:\n    runs-on: x\n",
    )
    assert run_main(inventory, directory, tmp_path, "--check") == 1  # nosec B101
    assert "no job uses dispatch-guard.yml" in capsys.readouterr().err  # nosec B101
    assert run_main(inventory, directory, tmp_path) == 0  # nosec B101


def test_job_without_needs_fails(inventory: ModuleType) -> None:
    """A job that does not need the guard is reported."""
    jobs = {
        "dispatch-guard": {"uses": GUARD},
        "build": {"runs-on": "x", "if": RERUN},
    }
    assert inventory.guard_problems(jobs) == [  # nosec B101
        "job 'build' does not need guard job 'dispatch-guard'"
    ]


def test_guard_not_first_and_with_needs_fails(inventory: ModuleType) -> None:
    """The guard must be first and must not depend on other jobs."""
    jobs = {
        "build": {"needs": "dispatch-guard"},
        "dispatch-guard": {"uses": GUARD, "needs": ["build"]},
    }
    problems = inventory.guard_problems(jobs)
    assert "guard job 'dispatch-guard' is not the first job" in problems  # nosec B101
    assert "guard job 'dispatch-guard' must not have needs" in problems  # nosec B101


def test_transitive_needs_handles_cycles_and_unknown(inventory: ModuleType) -> None:
    """Transitive traversal tolerates cycles and unknown job names."""
    jobs = {"a": {"needs": ["b", "ghost"]}, "b": {"needs": ["a"]}}
    assert inventory._transitive_needs(jobs, "a") == {"a", "b"}  # nosec B101


def test_non_dispatch_workflow_ignored(inventory: ModuleType, tmp_path: Path) -> None:
    """Workflows without workflow_dispatch and non-mapping files are skipped."""
    directory = write_workflows(
        tmp_path,
        push="on: push\njobs:\n  a:\n    runs-on: x\n",
        scalar="just text\n",
    )
    results = inventory.inspect_workflows(directory)
    assert [item["workflow"] for item in results] == ["push.yml"]  # nosec B101
    assert results[0]["dispatchable"] is False  # nosec B101
    assert inventory.render_markdown(results).count("\n") == 1  # nosec B101


def test_markdown_inventory(inventory: ModuleType, tmp_path: Path, capsys) -> None:
    """The markdown format lists guarded and unguarded workflows."""
    directory = write_workflows(
        tmp_path,
        guarded=GUARDED,
        bare="on:\n  workflow_dispatch:\njobs:\n  a:\n    runs-on: x\n",
    )
    assert run_main(inventory, directory, tmp_path, "--format", "markdown") == 0  # nosec B101
    out = capsys.readouterr().out
    assert "| `guarded.yml` | yes | - |" in out  # nosec B101
    assert "| `bare.yml` | no | no job uses dispatch-guard.yml |" in out  # nosec B101


def test_text_inventory_states(inventory: ModuleType, tmp_path: Path, capsys) -> None:
    """The text format marks guarded and unguarded workflows."""
    directory = write_workflows(
        tmp_path,
        guarded=GUARDED,
        bare="on:\n  workflow_dispatch:\njobs:\n  a:\n    runs-on: x\n",
    )
    run_main(inventory, directory, tmp_path)
    out = capsys.readouterr().out
    assert "guarded.yml: guarded" in out  # nosec B101
    assert "bare.yml: UNGUARDED" in out  # nosec B101


INPUT_RUN = f"""
on:
  workflow_dispatch:
    inputs:
      sha:
        type: string
jobs:
  dispatch-guard:
    uses: {GUARD}
  build:
    needs: dispatch-guard
    if: {RERUN}
    runs-on: x
    steps:
      - uses: actions/checkout@abc
      - name: bad
        run: echo "${{{{ inputs.sha }}}}"
      - name: ok
        env:
          SHA: ${{{{ inputs.sha }}}}
        run: echo "$SHA"
  legacy:
    needs: dispatch-guard
    if: {RERUN}
    runs-on: x
    steps:
      - run: echo ${{{{ github.event.inputs.sha }}}}
  none:
    needs: dispatch-guard
    if: {RERUN}
    runs-on: x
  weird:
    needs: dispatch-guard
    if: {RERUN}
    steps:
      - not-a-mapping
      - run: [1]
  fine:
    needs: dispatch-guard
    if: {RERUN}
    runs-on: x
    steps:
      - run: echo ${{{{ steps.prepare_inputs.outputs.x }}}}
"""


def test_input_in_run_fails_unless_baselined(
    inventory: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Inputs in run values fail unless listed in the baseline file."""
    directory = write_workflows(tmp_path, bad=INPUT_RUN)
    assert run_main(inventory, directory, tmp_path, "--check") == 1  # nosec B101
    err = capsys.readouterr().err
    assert "bad.yml:build: inputs interpolated in run; use env:" in err  # nosec B101
    assert "bad.yml:legacy:" in err  # nosec B101
    assert "bad.yml:fine" not in err  # nosec B101
    baseline = tmp_path / "baseline.txt"
    baseline.write_text(
        "# comment\n\nbad.yml:build  # why\nbad.yml:legacy\n", encoding="utf-8"
    )
    code = inventory.main(
        ["--check", "--workflows-dir", str(directory), "--baseline", str(baseline)]
    )
    assert code == 0  # nosec B101
    assert "(baselined)" in capsys.readouterr().err  # nosec B101


def test_stale_baseline_entry_fails(
    inventory: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Baseline entries that no longer violate fail the check."""
    directory = write_workflows(tmp_path, guarded=GUARDED)
    baseline = tmp_path / "baseline.txt"
    baseline.write_text("guarded.yml:build\n", encoding="utf-8")
    code = inventory.main(
        ["--check", "--workflows-dir", str(directory), "--baseline", str(baseline)]
    )
    assert code == 1  # nosec B101
    assert "stale entry" in capsys.readouterr().err  # nosec B101


def test_workflow_call_inputs_are_checked(
    inventory: ModuleType, tmp_path: Path
) -> None:
    """workflow_call inputs are linted even without workflow_dispatch."""
    directory = write_workflows(
        tmp_path,
        call=(
            "on:\n  workflow_call:\n    inputs:\n      x:\n        type: string\n"
            "jobs:\n  a:\n    steps:\n      - run: echo ${{ inputs.x }}\n"
        ),
        noinputs=(
            "on:\n  workflow_call:\n  workflow_dispatch: 5\n"
            "jobs:\n  a:\n    steps:\n      - run: echo ${{ inputs.x }}\n"
        ),
    )
    results = {i["workflow"]: i for i in inventory.inspect_workflows(directory)}
    assert results["call.yml"]["input_runs"] == ["call.yml:a"]  # nosec B101
    assert results["noinputs.yml"]["input_runs"] == []  # nosec B101


@pytest.mark.parametrize(
    "condition",
    [
        "always()",
        "${{ always() }}",
        "!cancelled()",
        "${{ !cancelled() && needs.build.result == 'success' }}",
        "failure()",
        "needs.dispatch-guard.result == 'failure' || failure()",
    ],
)
def test_status_function_condition_bypasses_guard(
    inventory: ModuleType, condition: str
) -> None:
    """Jobs with status functions run even when the guard fails."""
    jobs = {
        "dispatch-guard": {"uses": GUARD},
        "build": {"needs": "dispatch-guard", "if": f"({condition}) && ({RERUN})"},
    }
    assert inventory.guard_problems(jobs) == [  # nosec B101
        "job 'build' runs despite guard failure"
    ]


@pytest.mark.parametrize(
    "condition",
    [
        "always() && needs.dispatch-guard.result == 'success'",
        "${{ !cancelled() && needs.dispatch-guard.result=='success' }}",
        "github.ref == 'refs/heads/main'",
        True,
    ],
)
def test_safe_conditions_are_allowed(inventory: ModuleType, condition: object) -> None:
    """Success-gated and status-function-free conditions pass."""
    jobs = {
        "dispatch-guard": {"uses": GUARD},
        "build": {"needs": "dispatch-guard", "if": f"({condition}) && ({RERUN})"},
    }
    assert inventory.guard_problems(jobs) == []  # nosec B101


@pytest.mark.parametrize(
    "condition",
    [
        RERUN,
        "(github.ref == 'x') && (github.event_name!='workflow_dispatch'"
        " || github.triggering_actor  ==  github.actor)",
        'github.event_name != "workflow_dispatch" || '
        "github.triggering_actor == github.actor",
    ],
)
def test_rerun_condition_accepted(inventory: ModuleType, condition: str) -> None:
    """The re-run condition is accepted with spacing and quote variants."""
    jobs = {
        "dispatch-guard": {"uses": GUARD},
        "build": {"needs": "dispatch-guard", "if": condition},
    }
    assert inventory.guard_problems(jobs) == []  # nosec B101


@pytest.mark.parametrize(
    "condition",
    [
        None,
        True,
        "github.ref == 'refs/heads/main'",
        "github.event_name != 'workflow_dispatch'",
        "github.event_name != 'workflow_dispatch' || github.actor == github.actor",
        "github.event_name != 'workflow_dispatch\" "
        "|| github.triggering_actor == github.actor",
    ],
)
def test_missing_rerun_condition_fails(
    inventory: ModuleType, condition: object
) -> None:
    """Jobs without the re-run condition can be re-run by another actor."""
    job: dict[str, object] = {"needs": "dispatch-guard"}
    if condition is not None:
        job["if"] = condition
    jobs = {"dispatch-guard": {"uses": GUARD}, "build": job}
    assert inventory.guard_problems(jobs) == [  # nosec B101
        "job 'build' can be re-run by another actor without the guard"
    ]
