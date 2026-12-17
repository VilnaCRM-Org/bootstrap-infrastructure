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
            "--extra-workflow",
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
        [
            "--check",
            "--workflows-dir",
            str(directory),
            "--baseline",
            str(baseline),
            "--extra-workflow",
        ]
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
        [
            "--check",
            "--workflows-dir",
            str(directory),
            "--baseline",
            str(baseline),
            "--extra-workflow",
        ]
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
        "!cancelled()",
        "!cancelled() && needs.build.result == 'success'",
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
        "!cancelled() && needs.dispatch-guard.result=='success'",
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


def _guarded_jobs(condition: str, needs: object = "dispatch-guard") -> dict:
    return {
        "dispatch-guard": {"uses": GUARD},
        "build": {"needs": needs, "if": f"({condition}) && ({RERUN})"},
    }


@pytest.mark.parametrize(
    "condition",
    [
        "success() || github.event_name == 'workflow_dispatch'",
        "success()",
        "always() || needs.dispatch-guard.result == 'success'",
        "always() && (needs.dispatch-guard.result == 'failure')",
        "always() && github.ref == 'needs.dispatch-guard.result == \\'success\\''",
        "always() && !(needs.dispatch-guard.result == 'success' && x)",
        "ALWAYS() && x",
        "Failure()",
    ],
)
def test_status_function_without_top_level_success_conjunct_fails(
    inventory: ModuleType, condition: str
) -> None:
    """Status functions need a top-level guard-success conjunct."""
    assert inventory.guard_problems(_guarded_jobs(condition)) == [  # nosec B101
        "job 'build' runs despite guard failure"
    ]


@pytest.mark.parametrize(
    "condition",
    [
        "always() && needs.dispatch-guard.result == 'success'",
        "always() && ((needs.dispatch-guard.result=='success') && x)",
        'success() && needs.dispatch-guard.result == "success" && y',
        "ALWAYS() && needs.dispatch-guard.result == 'success'",
    ],
)
def test_status_function_with_top_level_success_conjunct_passes(
    inventory: ModuleType, condition: str
) -> None:
    """A top-level success conjunct, possibly parenthesised, is accepted."""
    assert inventory.guard_problems(_guarded_jobs(condition)) == []  # nosec B101


def test_status_function_requires_direct_guard_need(inventory: ModuleType) -> None:
    """A transitive guard need does not satisfy status-function jobs."""
    condition = "always() && needs.dispatch-guard.result == 'success'"
    jobs = {
        "dispatch-guard": {"uses": GUARD},
        "first": {"needs": "dispatch-guard", "if": RERUN},
        "build": {"needs": ["first"], "if": f"({condition}) && ({RERUN})"},
    }
    assert inventory.guard_problems(jobs) == [  # nosec B101
        "job 'build' runs despite guard failure"
    ]


@pytest.mark.parametrize(
    "condition",
    [
        f"x || ({RERUN})",
        f"!({RERUN})",
        f"({RERUN}) || (x)",
        f"y && ({RERUN} || z)",
    ],
)
def test_rerun_condition_cannot_be_ored_away(
    inventory: ModuleType, condition: str
) -> None:
    """The re-run condition must be a top-level conjunct."""
    jobs = {
        "dispatch-guard": {"uses": GUARD},
        "build": {"needs": "dispatch-guard", "if": condition},
    }
    assert inventory.guard_problems(jobs) == [  # nosec B101
        "job 'build' can be re-run by another actor without the guard"
    ]


def test_rerun_condition_in_nested_parentheses_passes(inventory: ModuleType) -> None:
    """Nested parenthesised conjuncts and one outer wrapper are flattened."""
    jobs = {
        "dispatch-guard": {"uses": GUARD},
        "build": {
            "needs": "dispatch-guard",
            "if": f"${{{{ ((x) && (({RERUN}))) }}}}",
        },
    }
    assert inventory.guard_problems(jobs) == []  # nosec B101


def _rerun_problems(inventory: ModuleType, condition: str) -> list[str]:
    jobs = {
        "dispatch-guard": {"uses": GUARD},
        "build": {"needs": "dispatch-guard", "if": condition},
    }
    return inventory.guard_problems(jobs)


@pytest.mark.parametrize(
    "condition",
    [
        RERUN,
        f"${{{{ {RERUN} }}}}",
        f"  ${{{{ x && ({RERUN}) }}}}  ",
        f"x && ({RERUN})",
    ],
)
def test_plain_and_wrapped_rerun_conditions_are_accepted(
    inventory: ModuleType, condition: str
) -> None:
    """An unwrapped or fully wrapped valid condition passes."""
    assert _rerun_problems(inventory, condition) == []  # nosec B101


@pytest.mark.parametrize(
    "condition",
    [
        "github.event_name != 'workflow_}}dispatch' "
        "|| github.triggering_actor == github.actor",
        f"${{{{ x }}}} && ${{{{ {RERUN} }}}}",
        f"(${{{{ x }}}}) && ({RERUN})",
        f"x && ({RERUN}) }}}}",
    ],
)
def test_mixed_or_literal_delimiter_conditions_are_rejected(
    inventory: ModuleType, condition: str
) -> None:
    """Stray delimiters outside quotes make the condition a truthy string."""
    assert _rerun_problems(inventory, condition) == [  # nosec B101
        "job 'build' can be re-run by another actor without the guard"
    ]


@pytest.mark.parametrize(
    "run",
    [
        "echo ${{ github.event['inputs'].payload }}",
        'echo ${{ github.event["inputs"]["x"] }}',
        "echo ${{ inputs['x'] }}",
        "echo ${{ toJSON(inputs) }}",
        "echo ${{ toJSON(github.event.inputs) }}",
        "echo ${{ github['event']['inputs'].x }}",
        "echo ${{ github['event'].inputs.x }}",
        "echo ${{ (github.event).inputs.x }}",
        "echo ${{ fromJSON(toJSON(github.event)).inputs.x }}",
        "echo ${{ env.inputs }} ${{ inputs.x }}",
        "echo ${{ format('{0}', inputs.request) }}",
        "echo ${{ format('}}', inputs.request) }}",
        "echo ${{ format('{0}', \"}}\", INPUTS.request) }}",
        "echo ${{ github.sha }} ${{ inputs.request }}",
    ],
)
def test_bracket_input_access_in_run_is_flagged(
    inventory: ModuleType, run: str
) -> None:
    """Bracket and function access to inputs inside run is detected."""
    jobs = {"a": {"steps": [{"run": run}]}}
    assert inventory.input_run_violations(jobs) == ["a"]  # nosec B101


@pytest.mark.parametrize(
    "step",
    [
        {"run": "echo ${{ steps.prepare_inputs.outputs.x }}", "env": {}},
        {"run": 'echo "$SHA"', "env": {"SHA": "${{ inputs.sha }}"}},
        {"run": "echo ${{ github.event['pull_request'].number }}"},
        {"run": "echo ${{ format('{0}', github.sha) }} inputs"},
        {"run": "echo ${{ github.sha"},
        {"run": "echo ${{ env.inputs }}"},
        {"run": "echo ${{ steps.prep.outputs.inputs }}"},
        {"run": "echo ${{ matrix.inputs-list }}"},
        {"run": "echo ${{ env['inputs'] }}"},
        {"run": "echo ${{ vars.inputs }}"},
        {"run": "echo ${{ needs.prep.outputs.inputs }}"},
        {"run": "echo ${{ steps.prepare-inputs.outputs.x }}"},
    ],
)
def test_env_and_unrelated_expressions_are_accepted(
    inventory: ModuleType, step: dict
) -> None:
    """env: use and unrelated expressions are not flagged."""
    assert inventory.input_run_violations({"a": {"steps": [step]}}) == []  # nosec B101


def test_yaml_extension_and_extra_workflows_are_inventoried(
    inventory: ModuleType, tmp_path: Path
) -> None:
    """Both .yml and .yaml files plus extra staged templates are checked."""
    bare = "on:\n  workflow_dispatch:\njobs:\n  a:\n    runs-on: x\n"
    directory = tmp_path / "workflows"
    directory.mkdir()
    (directory / "one.yaml").write_text(bare, encoding="utf-8")
    staged = tmp_path / "staged.yml"
    staged.write_text(bare, encoding="utf-8")
    results = inventory.inspect_workflows(directory, [staged])
    assert sorted(i["workflow"] for i in results) == sorted(  # nosec B101
        ["one.yaml", staged.resolve().as_posix()]
    )
    assert all(i["problems"] for i in results)  # nosec B101


def test_no_extra_workflows_by_default(inventory: ModuleType) -> None:
    """No staged templates exist, so extras are empty unless requested."""
    assert inventory.parse_args([]).extra_workflow == []  # nosec B101


SUCCESS = "needs.dispatch-guard.result == 'success'"


@pytest.mark.parametrize(
    "condition",
    [
        f"always() || b && {SUCCESS}",
        f"always() || b && ({SUCCESS})",
        f"(a || b) || always() && {SUCCESS}",
    ],
)
def test_or_binds_looser_than_and_for_success(
    inventory: ModuleType, condition: str
) -> None:
    """`a || b && success` is a disjunction, so success is not a conjunct."""
    jobs = {
        "dispatch-guard": {"uses": GUARD},
        "build": {"needs": "dispatch-guard", "if": f"{condition} && ({RERUN})"},
    }
    problems = inventory.guard_problems(jobs)
    assert "job 'build' runs despite guard failure" in problems  # nosec B101


def test_parenthesised_disjunction_with_success_conjunct_passes(
    inventory: ModuleType,
) -> None:
    """`(a || b) && always() && success` keeps success as a conjunct."""
    jobs = {
        "dispatch-guard": {"uses": GUARD},
        "build": {
            "needs": "dispatch-guard",
            "if": f"(a || b) && always() && {SUCCESS} && ({RERUN})",
        },
    }
    assert inventory.guard_problems(jobs) == []  # nosec B101


@pytest.mark.parametrize(
    "condition",
    [
        f"x && {RERUN}",
        f"a || b && ({RERUN})",
        f"x || {RERUN}",
        f"{RERUN} && y || z",
    ],
)
def test_rerun_must_be_whole_atom_or_parenthesised_conjunct(
    inventory: ModuleType, condition: str
) -> None:
    """Unparenthesised or OR-combined re-run conditions fail closed."""
    jobs = {
        "dispatch-guard": {"uses": GUARD},
        "build": {"needs": "dispatch-guard", "if": condition},
    }
    assert inventory.guard_problems(jobs) == [  # nosec B101
        "job 'build' can be re-run by another actor without the guard"
    ]


@pytest.mark.parametrize("condition", [RERUN, f"({RERUN})", f"x && ({RERUN})"])
def test_rerun_whole_or_parenthesised_passes(
    inventory: ModuleType, condition: str
) -> None:
    """The whole `if:` or a parenthesised conjunct is accepted."""
    jobs = {
        "dispatch-guard": {"uses": GUARD},
        "build": {"needs": "dispatch-guard", "if": condition},
    }
    assert inventory.guard_problems(jobs) == []  # nosec B101


@pytest.mark.parametrize("style", [">-", "|"])
def test_multiline_precedence_bypass_is_reported(
    inventory: ModuleType, style: str
) -> None:
    """Folded and literal multi-line conditions are normalised before parsing."""
    import yaml

    document = f"""
jobs:
  dispatch-guard:
    uses: {GUARD}
  build:
    needs: dispatch-guard
    if: {style}
      always() || true &&
      needs.dispatch-guard.result == 'success' &&
      (github.event_name != 'workflow_dispatch' ||
      github.triggering_actor == github.actor)
"""
    jobs = yaml.safe_load(document)["jobs"]
    problems = inventory.guard_problems(jobs)
    assert "job 'build' runs despite guard failure" in problems  # nosec B101
    assert len(problems) == 2  # nosec B101 (re-run condition is also not top-level)


@pytest.mark.parametrize(
    "condition",
    [
        "github.ref == 'success()'",
        "github.ref == 'it''s always()'",
        "contains('failure() cancelled()', github.ref)",
    ],
)
def test_status_function_inside_string_literal_is_ignored(
    inventory: ModuleType, condition: str
) -> None:
    """Quoted status function text is not a real status function call."""
    jobs = {
        "dispatch-guard": {"uses": GUARD},
        "build": {"needs": "dispatch-guard", "if": f"({condition}) && ({RERUN})"},
    }
    assert not any(  # nosec B101
        "runs despite guard failure" in p for p in inventory.guard_problems(jobs)
    )


@pytest.mark.parametrize(
    "condition",
    [
        "github.ref == 'x' && always()",
        "always() && github.ref == 'always()'",
        "'it''s' == github.ref || failure()",
    ],
)
def test_real_status_function_beside_literals_still_detected(
    inventory: ModuleType, condition: str
) -> None:
    """Real calls still match when string literals appear in the condition."""
    jobs = {
        "dispatch-guard": {"uses": GUARD},
        "build": {"needs": "dispatch-guard", "if": f"({condition}) && ({RERUN})"},
    }
    assert any(  # nosec B101
        "runs despite guard failure" in p for p in inventory.guard_problems(jobs)
    )


@pytest.mark.parametrize(
    "run",
    [
        "echo ${{ inputs.x }}",
        "echo ${{ inputs['x'] }}",
        "echo ${{ github.event.inputs.x }}",
        "echo ${{ github.event['inputs'].x }}",
        "echo ${{ github.event[ 'inputs' ]['x'] }}",
        "echo ${{ format('{0}', inputs.x) }}",
    ],
)
def test_input_context_references_are_detected(inventory: ModuleType, run: str) -> None:
    """Dot and bracket access to the inputs context are flagged."""
    jobs = {"a": {"steps": [{"run": run}]}}
    assert inventory.input_run_violations(jobs) == ["a"]  # nosec B101


@pytest.mark.parametrize(
    "run",
    [
        "echo ${{ 'inputs' }}",
        "echo ${{ format('{0}', 'inputs') }}",
        "echo ${{ 'it''s inputs' }}",
        "echo ${{ github.sha == 'inputs' }}",
    ],
)
def test_input_word_inside_string_literal_is_ignored(
    inventory: ModuleType, run: str
) -> None:
    """The word inputs inside a string literal is not a context reference."""
    jobs = {"a": {"steps": [{"run": run}]}}
    assert inventory.input_run_violations(jobs) == []  # nosec B101


STAGED_INPUT_RUN = (
    "on:\n  workflow_dispatch:\n    inputs:\n      x:\n        type: string\n"
    f"jobs:\n  dispatch-guard:\n    uses: {GUARD}\n  build:\n"
    f"    needs: dispatch-guard\n    if: {RERUN}\n    runs-on: x\n"
    "    steps:\n      - run: echo ${{ inputs.x }}\n"
)


def test_baseline_for_root_workflow_does_not_exempt_same_named_extra(
    inventory: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A basename baseline entry covers only the workflows directory file."""
    monkeypatch.setattr(inventory, "ROOT_DIR", tmp_path)
    directory = write_workflows(tmp_path, same=STAGED_INPUT_RUN)
    staged_dir = tmp_path / "templates"
    staged_dir.mkdir()
    staged = staged_dir / "same.yml"
    staged.write_text(STAGED_INPUT_RUN, encoding="utf-8")
    baseline = tmp_path / "baseline.txt"
    baseline.write_text("same.yml:build\n", encoding="utf-8")
    args = ["--check", "--workflows-dir", str(directory), "--baseline"]
    code = inventory.main([*args, str(baseline), "--extra-workflow", str(staged)])
    assert code == 1  # nosec B101
    err = capsys.readouterr().err
    assert "same.yml:build: inputs interpolated in run (baselined)" in err  # nosec B101
    assert (  # nosec B101
        "templates/same.yml:build: inputs interpolated in run; use env:" in err
    )
    baseline.write_text("same.yml:build\ntemplates/same.yml:build\n", encoding="utf-8")
    code = inventory.main([*args, str(baseline), "--extra-workflow", str(staged)])
    assert code == 0  # nosec B101


def test_baseline_for_root_workflow_does_not_exempt_repo_root_extra(
    inventory: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A repo-root extra file is ./name, so a bare baseline entry misses it."""
    monkeypatch.setattr(inventory, "ROOT_DIR", tmp_path)
    directory = write_workflows(tmp_path, same=STAGED_INPUT_RUN)
    staged = tmp_path / "same.yml"
    staged.write_text(STAGED_INPUT_RUN, encoding="utf-8")
    baseline = tmp_path / "baseline.txt"
    baseline.write_text("same.yml:build\n", encoding="utf-8")
    args = ["--check", "--workflows-dir", str(directory), "--baseline"]
    code = inventory.main([*args, str(baseline), "--extra-workflow", str(staged)])
    assert code == 1  # nosec B101
    assert "./same.yml:build: inputs interpolated" in capsys.readouterr().err  # nosec B101


def test_workflow_identity_forms(
    inventory: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Identity is a bare name, a repo-relative path or an absolute path."""
    root = tmp_path / "repo"
    directory = root / ".github" / "workflows"
    directory.mkdir(parents=True)
    monkeypatch.setattr(inventory, "ROOT_DIR", root)
    ident = inventory.workflow_identity
    assert ident(directory / "a.yml", directory) == "a.yml"  # nosec B101
    assert ident(root / "t" / "a.yml", directory) == "t/a.yml"  # nosec B101
    assert ident(root / "a.yml", directory) == "./a.yml"  # nosec B101
    outside = tmp_path / "out" / "a.yml"
    assert ident(outside, directory) == outside.resolve().as_posix()  # nosec B101


@pytest.mark.parametrize(
    "run",
    [
        "echo ${{ github.event[format('in{0}', 'puts')].payload }}",
        "echo ${{ github.event[format('in{0}', 'puts')] }}",
        "echo ${{ github.event[inputs_key].x }}",
        "echo ${{ a[b[0]] }}",
        "echo ${{ github.event['inputs'].x }}",
    ],
)
def test_computed_bracket_keys_are_flagged(inventory: ModuleType, run: str) -> None:
    """A bracket key that is not a literal, integer or `*` cannot be proven safe."""
    jobs = {"a": {"steps": [{"run": run}]}}
    assert inventory.input_run_violations(jobs) == ["a"]  # nosec B101


@pytest.mark.parametrize(
    "run",
    [
        "echo ${{ matrix['os'] }}",
        "echo ${{ steps.a.outputs['x'] }}",
        "echo ${{ github.event.pull_request.labels[0] }}",
        "echo ${{ github.event.pull_request.labels[ 12 ].name }}",
        "echo ${{ github.event.pull_request.labels[*].name }}",
        "echo ${{ contains(x, '[a]') }}",
    ],
)
def test_literal_integer_and_star_bracket_keys_are_not_flagged(
    inventory: ModuleType, run: str
) -> None:
    """Literal, integer and wildcard bracket keys are not input mentions."""
    jobs = {"a": {"steps": [{"run": run}]}}
    assert inventory.input_run_violations(jobs) == []  # nosec B101
