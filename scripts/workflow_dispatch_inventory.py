#!/usr/bin/env python3
"""Inventory workflow_dispatch workflows and lint their dispatch guard."""

from __future__ import annotations

import argparse
import itertools
import re
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

import yaml
from _script_support import repo_root

ROOT_DIR = repo_root(__file__)
WORKFLOWS_DIR = ROOT_DIR / ".github" / "workflows"
EXTRA_WORKFLOWS: tuple[Path, ...] = ()
BASELINE_PATH = ROOT_DIR / ".github" / "dispatch-input-run-baseline.txt"
GUARD_USES = "./.github/workflows/dispatch-guard.yml"
GUARD_WORKFLOW_NAME = "dispatch-guard.yml"
STATUS_FUNCTION = re.compile(
    r"\b(?:always|failure|cancelled|success)\s*\(", re.IGNORECASE
)
RERUN_CONDITION = re.compile(
    r"github\.event_name\s*!=\s*(['\"])workflow_dispatch\1\s*\|\|\s*"
    r"github\.triggering_actor\s*==\s*github\.actor"
)
# Any `inputs` token that is not part of a longer identifier.
INPUT_TOKEN = re.compile(r"(?<![\w\-])inputs\b", re.IGNORECASE)
INPUT_BRACKET = re.compile(r"\[\s*'inputs'\s*\]", re.IGNORECASE)
# Bases whose `.inputs` member is not the workflow inputs context.
SAFE_INPUTS_BASE = re.compile(
    r"(?:\b(?:env|vars|matrix)|\b(?:steps|needs|jobs)\s*\.\s*[\w-]+\s*\.\s*outputs)"
    r"\s*\.\s*$",
    re.IGNORECASE,
)
BRACKET_KEY = re.compile(r"\[([^\]]*)\]")
BRACKET_SAFE_KEY = re.compile(r"\s*(?:''|\d+|\*)\s*")
STRING_LITERAL = re.compile(r"'(?:[^']|'')*'")
EXPRESSION_DELIMITERS = ("${{", "}}")
QUOTES = "'\""


def _strip_literals(expr: str) -> str:
    """Blank single-quoted literals (`''` escapes a quote) from an expression."""
    return STRING_LITERAL.sub("''", expr)


def _advance(char: str, depth: int, quote: str) -> tuple[int, str]:
    """Track parenthesis depth and the open quote while scanning an expression."""
    if quote:
        return depth, "" if char == quote else quote
    if char in QUOTES:
        return depth, char
    return depth + (char == "(") - (char == ")"), ""


def _split_top_level(expr: str, operator: str) -> list[str]:
    """Split on an operator outside parentheses and quoted strings."""
    parts: list[str] = []
    depth, quote, start = 0, "", 0
    for index, char in enumerate(expr):
        if depth == 0 and not quote and expr.startswith(operator, index):
            parts.append(expr[start:index])
            start = index + len(operator)
        depth, quote = _advance(char, depth, quote)
    parts.append(expr[start:])
    return [part.strip() for part in parts]


def _is_wrapped(expr: str) -> bool:
    """Return True when one pair of parentheses encloses the whole expression."""
    if not (expr.startswith("(") and expr.endswith(")")):
        return False
    depth, quote = 0, ""
    for index, char in enumerate(expr):
        depth, quote = _advance(char, depth, quote)
        if depth == 0 and index < len(expr) - 1:
            return False
    return True


def _flatten_conjuncts(expr: str) -> list[str]:
    """Return top-level conjuncts, honouring `&&` binding tighter than `||`."""
    expr = expr.strip()
    if _is_wrapped(expr):
        return _flatten_conjuncts(expr[1:-1])
    if len(_split_top_level(expr, "||")) > 1:
        return [expr]
    parts = _split_top_level(expr, "&&")
    if len(parts) == 1:
        return parts
    return list(itertools.chain.from_iterable(_flatten_conjuncts(p) for p in parts))


def _unwrap_expression(condition: str) -> str:
    """Strip one outer `${{ ... }}` wrapper and normalise whitespace."""
    text = condition.strip()
    if text.startswith("${{") and text.endswith("}}"):
        text = text[3:-2]
    return " ".join(text.split())


def _has_stray_delimiter(expr: str) -> bool:
    """Return True when `${{` or `}}` appears outside a quoted string."""
    quote = ""
    for index, char in enumerate(expr):
        if not quote and expr.startswith(EXPRESSION_DELIMITERS, index):
            return True
        _, quote = _advance(char, 0, quote)
    return False


def _has_conjunct(condition: str, pattern: re.Pattern[str]) -> bool:
    """Return True when a top-level `&&` conjunct fully matches the pattern.

    Mixed expression/literal conditions are rejected: GitHub evaluates them
    as a non-empty string, which is always truthy.
    """
    cleaned = _unwrap_expression(condition)
    if _has_stray_delimiter(cleaned):
        return False
    return any(pattern.fullmatch(part) for part in _flatten_conjuncts(cleaned))


def _triggers(workflow: Mapping[str, Any]) -> Mapping[str, Any]:
    """Return the workflow trigger mapping (PyYAML parses `on` as True)."""
    raw = workflow.get("on", workflow.get(True))
    if isinstance(raw, str):
        return {raw: None}
    if isinstance(raw, list):
        return {str(name): None for name in raw}
    if isinstance(raw, Mapping):
        return raw
    return {}


def _jobs(workflow: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    jobs = workflow.get("jobs")
    return dict(jobs) if isinstance(jobs, Mapping) else {}


def _needs(job: Mapping[str, Any]) -> list[str]:
    needs = job.get("needs")
    if isinstance(needs, str):
        return [needs]
    if isinstance(needs, list):
        return [str(item) for item in needs]
    return []


def _is_guard_job(job: Mapping[str, Any]) -> bool:
    return job.get("uses") == GUARD_USES


def _transitive_needs(jobs: Mapping[str, Mapping[str, Any]], name: str) -> set[str]:
    seen: set[str] = set()
    pending = list(_needs(jobs[name]))
    while pending:
        current = pending.pop()
        if current in seen or current not in jobs:
            continue
        seen.add(current)
        pending.extend(_needs(jobs[current]))
    return seen


def _runs_despite_guard(job: Mapping[str, Any], guard: str) -> bool:
    """Return True when a status function can run the job after a failed guard."""
    condition = job.get("if")
    if not isinstance(condition, str):
        return False
    if not STATUS_FUNCTION.search(_strip_literals(condition)):
        return False
    success = re.compile(rf"needs\.{re.escape(guard)}\.result\s*==\s*(['\"])success\1")
    return guard not in _needs(job) or not _has_conjunct(condition, success)


def _lacks_rerun_condition(job: Mapping[str, Any]) -> bool:
    """Return True when a re-run by another actor would skip the guard."""
    condition = job.get("if")
    return not isinstance(condition, str) or not _has_conjunct(
        condition, RERUN_CONDITION
    )


def _job_problems(
    jobs: Mapping[str, Mapping[str, Any]], guard: str, name: str
) -> list[str]:
    """Return guard problems for one non-guard job."""
    problems: list[str] = []
    if guard not in _transitive_needs(jobs, name):
        problems.append(f"job '{name}' does not need guard job '{guard}'")
    if _runs_despite_guard(jobs[name], guard):
        problems.append(f"job '{name}' runs despite guard failure")
    if _lacks_rerun_condition(jobs[name]):
        problems.append(
            f"job '{name}' can be re-run by another actor without the guard"
        )
    return problems


def guard_problems(jobs: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Return reasons why the jobs do not carry a valid dispatch guard."""
    guards = [name for name, job in jobs.items() if _is_guard_job(job)]
    if not guards:
        return ["no job uses dispatch-guard.yml"]
    guard = guards[0]
    problems: list[str] = []
    if next(iter(jobs)) != guard:
        problems.append(f"guard job '{guard}' is not the first job")
    if _needs(jobs[guard]):
        problems.append(f"guard job '{guard}' must not have needs")
    for name in jobs:
        if name != guard:
            problems.extend(_job_problems(jobs, guard, name))
    return problems


def _run_values(job: Mapping[str, Any]) -> list[str]:
    steps = job.get("steps")
    if not isinstance(steps, list):
        return []
    return [
        step["run"]
        for step in steps
        if isinstance(step, Mapping) and isinstance(step.get("run"), str)
    ]


def _expressions(text: str) -> list[str]:
    """Return the bodies of `${{ ... }}` expressions, honouring quoted braces."""
    bodies: list[str] = []
    start = text.find("${{")
    while start != -1:
        body_start, quote, index = start + 3, "", start + 3
        while index < len(text) and (quote or not text.startswith("}}", index)):
            _, quote = _advance(text[index], 0, quote)
            index += 1
        bodies.append(text[body_start:index])
        start = text.find("${{", index)
    return bodies


def _has_computed_key(text: str) -> bool:
    """Return True for a bracket key that is not a literal, integer or `*`."""
    return any(not BRACKET_SAFE_KEY.fullmatch(key) for key in BRACKET_KEY.findall(text))


def _mentions_inputs(body: str) -> bool:
    """Return True for an inputs reference; deny by default.

    `['inputs']` is treated as `.inputs`, literals are ignored, and an
    `inputs` member is safe only on env, vars, matrix or step/job outputs.
    A bracket key that is not a single literal, integer or `*` could compute
    `inputs`, so it is treated as a mention.
    """
    text = _strip_literals(INPUT_BRACKET.sub(".inputs", body))
    return _has_computed_key(text) or any(
        not SAFE_INPUTS_BASE.search(text[: match.start()])
        for match in INPUT_TOKEN.finditer(text)
    )


def _interpolates_inputs(run: str) -> bool:
    return any(_mentions_inputs(body) for body in _expressions(run))


def input_run_violations(jobs: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Return job names whose run steps interpolate workflow inputs."""
    return [
        name
        for name, job in jobs.items()
        if any(_interpolates_inputs(run) for run in _run_values(job))
    ]


def _has_inputs(triggers: Mapping[str, Any]) -> bool:
    for trigger in ("workflow_dispatch", "workflow_call"):
        config = triggers.get(trigger)
        if isinstance(config, Mapping) and config.get("inputs"):
            return True
    return False


def workflow_identity(path: Path, workflows_dir: Path) -> str:
    """Return the baseline identity: bare name in the workflows dir, else a path."""
    resolved = path.resolve()
    if resolved.parent == workflows_dir.resolve():
        return path.name
    try:
        relative = resolved.relative_to(ROOT_DIR.resolve()).as_posix()
    except ValueError:
        return resolved.as_posix()
    # A repo-root file gets "./" so it never collides with a workflows-dir name.
    return relative if "/" in relative else f"./{relative}"


def load_baseline(path: Path) -> set[str]:
    """Read baseline entries, ignoring comments.

    Entries are `workflow.yml:job` for files in the workflows directory and
    `repo/relative/path.yml:job` for staged extra workflows.
    """
    if not path.exists():
        return set()
    entries = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        entry = line.split("#", 1)[0].strip()
        if entry:
            entries.add(entry)
    return entries


def inspect_workflows(
    workflows_dir: Path, extra_files: Sequence[Path] = ()
) -> list[dict[str, Any]]:
    """Collect dispatch and input-interpolation facts for every workflow."""
    results: list[dict[str, Any]] = []
    discovered = itertools.chain(
        workflows_dir.glob("*.yml"), workflows_dir.glob("*.yaml"), extra_files
    )
    for path in sorted(discovered):
        identity = workflow_identity(path, workflows_dir)
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(workflow, Mapping):
            continue
        triggers = _triggers(workflow)
        jobs = _jobs(workflow)
        dispatchable = "workflow_dispatch" in triggers
        results.append(
            {
                "workflow": identity,
                "dispatchable": dispatchable,
                "problems": guard_problems(jobs) if dispatchable else [],
                "input_runs": (
                    [f"{identity}:{job}" for job in input_run_violations(jobs)]
                    if _has_inputs(triggers)
                    else []
                ),
            }
        )
    return results


def _input_findings(
    entries: Sequence[str], baseline: set[str]
) -> tuple[list[str], list[str]]:
    """Split input-in-run entries into failures and baselined warnings."""
    failures = [
        f"{entry}: inputs interpolated in run; use env:"
        for entry in entries
        if entry not in baseline
    ]
    warnings = [
        f"{entry}: inputs interpolated in run (baselined)"
        for entry in entries
        if entry in baseline
    ]
    return failures, warnings


def evaluate(
    results: Sequence[Mapping[str, Any]], baseline: set[str]
) -> tuple[list[str], list[str]]:
    """Return (failures, baselined warnings) for the inspected workflows."""
    failures = [
        f"{item['workflow']}: {problem}"
        for item in results
        for problem in item["problems"]
    ]
    found = [entry for item in results for entry in item["input_runs"]]
    input_failures, warnings = _input_findings(found, baseline)
    failures.extend(input_failures)
    failures.extend(
        f"{stale}: stale entry in dispatch input baseline"
        for stale in sorted(baseline - set(found))
    )
    return failures, warnings


def render_markdown(results: Sequence[Mapping[str, Any]]) -> str:
    """Render the dispatchable-workflow inventory as a markdown table."""
    lines = ["| Workflow | Guarded | Problems |", "| --- | --- | --- |"]
    for item in results:
        if not item["dispatchable"]:
            continue
        guarded = "yes" if not item["problems"] else "no"
        problems = "; ".join(item["problems"]) or "-"
        lines.append(f"| `{item['workflow']}` | {guarded} | {problems} |")
    return "\n".join(lines)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="exit 1 on violations")
    parser.add_argument("--format", choices=("text", "markdown"), default="text")
    parser.add_argument("--workflows-dir", type=Path, default=WORKFLOWS_DIR)
    parser.add_argument("--baseline", type=Path, default=BASELINE_PATH)
    parser.add_argument(
        "--extra-workflow",
        nargs="*",
        type=Path,
        default=list(EXTRA_WORKFLOWS),
        help="additional workflow files to check (staged templates)",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Print the inventory and optionally enforce the guard and input rules."""
    args = parse_args(argv)
    results = inspect_workflows(args.workflows_dir, args.extra_workflow)
    if args.format == "markdown":
        print(render_markdown(results))
    else:
        for item in results:
            if item["dispatchable"]:
                state = "guarded" if not item["problems"] else "UNGUARDED"
                print(f"{item['workflow']}: {state}")
    failures, warnings = evaluate(results, load_baseline(args.baseline))
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    if args.check and failures:
        for failure in failures:
            print(f"error: {failure}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
