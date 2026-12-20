"""Orchestrate one k3d edge-harness run (H1, H8).

Check the client tools, create the edge-spike cluster, install the pinned
stack, run every phase, collect image digests and always tear down in
``finally`` (SIGTERM and SIGINT included). The cluster is owned before
``k3d cluster create`` starts, so an interrupted or failed create is cleaned up;
both signals are ignored while teardown and report writing run. A failing
phase marks its criteria inconclusive and the run goes on; a setup failure
fails H1. The report is written in every case.
"""

from __future__ import annotations

import datetime
import shutil
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from _k8s_edge_spike_cluster import (
    Harness,
    apply_manifest,
    check_k3d,
    client_mismatches,
    client_versions,
    cluster_absent,
    create_cluster,
    delete_cluster,
    deploy_base,
    edge_address,
    edge_image_ids,
    fetch_https,
    gateway_conditions,
    image_digests,
    install_gateway_api,
    install_rollouts,
    install_traefik,
    pod_ip,
    prepare_cluster,
    write_private,
)
from _k8s_edge_spike_phases import PHASES, TUNNEL, Certs, Phase, PhaseState, make_certs
from _k8s_edge_spike_pins import load_pins, pin_text, render_all
from _k8s_edge_spike_probes import PROBE_POD
from _k8s_edge_spike_report import (
    CriterionResult,
    report_document,
    write_report,
)
from _k8s_edge_spike_runner import (
    KubeTarget,
    RunInterrupted,
    Runner,
    SignalGuard,
    SubprocessRunner,
)
from _k8s_edge_spike_tls import secret_values
from _k8s_edge_spike_verdicts import FAIL, INCONCLUSIVE, PASS, worst

CLEAN_TEARDOWN = (
    "cluster deleted",
    "kept by --keep-cluster",
    "no cluster left (delete found none)",
)
STRICT_EXIT = 2
H4_CASE_NAMES = (
    "forged with CF-Connecting-IP",
    "forged without CF-Connecting-IP",
    "forged alias headers",
    "forged CF-Connecting-IP from other",
    "forged after canary",
)
REQUIRED_LISTENERS = ("http", "https", "tls-passthrough")


class ToolPinMismatch(RuntimeError):
    """kubectl or helm differ from the pin while strict tool checks are on."""


class SignalControl(Protocol):
    """Context that raises on SIGTERM/SIGINT and can switch to ignoring them."""

    def __enter__(self) -> SignalControl:
        """Install the raising handlers."""
        ...

    def __exit__(self, *exc: object) -> None:
        """Restore the original handlers."""
        ...

    def ignore(self) -> None:
        """Ignore both signals until exit."""
        ...


@dataclass(frozen=True)
class RunOptions:
    """Command-line choices for ``run``."""

    root: Path
    report_dir: Path
    replace: bool
    keep_cluster: bool
    metadata: Mapping[str, Any]
    strict_tools: bool = False


@dataclass(frozen=True)
class Dependencies:
    """Everything with a side effect, injectable for unit tests."""

    make_runner: Callable[[KubeTarget], Runner]
    fetch: Callable[[str], bytes]
    which: Callable[[str], str | None]
    sleep: Callable[[float], None]
    clock: Callable[[], float]
    signals: Callable[[], SignalControl]
    certs: Callable[[], Certs]


def default_dependencies(environ: Mapping[str, str]) -> Dependencies:
    """Real subprocess runner, HTTPS fetch and clocks."""
    return Dependencies(
        make_runner=lambda target: SubprocessRunner(target, environ),
        fetch=fetch_https,
        which=shutil.which,
        sleep=time.sleep,
        clock=time.monotonic,
        signals=SignalGuard,
        certs=make_certs,
    )


@dataclass
class RunState:
    """Mutable progress of a run."""

    results: dict[str, CriterionResult] = field(default_factory=dict)
    tools: dict[str, str] = field(default_factory=dict)
    images: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)
    gateway_evidence: list[str] = field(default_factory=list)
    created: bool = False
    setup_ok: bool = False
    pin_mismatch: bool = False
    interrupted: RunInterrupted | None = None


def merge(
    results: dict[str, CriterionResult], produced: Mapping[str, CriterionResult]
) -> None:
    """Add phase results; a criterion fed by two phases folds both."""
    for criterion, new in produced.items():
        old = results.get(criterion)
        if old is None:
            results[criterion] = new
            continue
        findings = old.findings + [
            item for item in new.findings if item not in old.findings
        ]
        results[criterion] = CriterionResult(
            worst([old.status, new.status]), old.evidence + new.evidence, findings
        )


def finalise_results(results: dict[str, CriterionResult]) -> None:
    """H4 completeness: every fixed case name must appear in its evidence.

    This runs after ``execute_cluster`` returns, on every path including an
    interrupted run, so a run that never reached every H4 case cannot show
    H4 as PASS. A missing case folds INCONCLUSIVE into H4 with ``worst()``.
    """
    h4 = results.get("H4")
    evidence = h4.evidence if h4 is not None else []
    present = {line.split(":", 1)[0] for line in evidence}
    missing = [name for name in H4_CASE_NAMES if name not in present]
    if not missing:
        return
    missing_lines: list[str] = [f"missing case: {name}" for name in missing]
    if h4 is None:
        results["H4"] = CriterionResult(INCONCLUSIVE, missing_lines)
        return
    results["H4"] = CriterionResult(
        worst([h4.status, INCONCLUSIVE]), h4.evidence + missing_lines, h4.findings
    )


def run_phase(
    h: Harness,
    state: PhaseState,
    results: dict[str, CriterionResult],
    criteria: tuple[str, ...],
    phase: Phase,
) -> None:
    """Run one phase; an error makes its criteria inconclusive."""
    try:
        produced = phase(h, state)
    except RunInterrupted:
        raise
    except Exception as error:
        produced = {
            criterion: CriterionResult(INCONCLUSIVE, [f"phase error: {error}"])
            for criterion in criteria
        }
    merge(results, produced)


def install_all(h: Harness, certs: Certs) -> None:
    """Install the pinned stack and the base manifests."""
    install_gateway_api(h)
    apply_manifest(h, "00-namespaces.yaml")
    install_traefik(h)
    install_rollouts(h)
    deploy_base(h, secret_values(certs.edge_v1, certs.backend))


def describe_gateway_conditions(conditions: list[dict[str, Any]]) -> list[str]:
    """One evidence line per Gateway/listener condition (Programmed included)."""
    lines = []
    for condition in conditions:
        line = f"{condition.get('listener', 'gateway')}: {condition.get('type')}="
        line += str(condition.get("status"))
        if condition.get("reason"):
            line += f" ({condition['reason']})"
        lines.append(line)
    return lines


def listener_errors(conditions: list[dict[str, Any]]) -> list[str]:
    """Every required listener missing an Accepted=True condition.

    H1 must fail unless each of ``http``, ``https`` and ``tls-passthrough``
    reports Accepted=True; a status of False or a missing listener are both
    named here.
    """
    errors = []
    for name in REQUIRED_LISTENERS:
        accepted = any(
            condition.get("listener") == name
            and condition.get("type") == "Accepted"
            and condition.get("status") == "True"
            for condition in conditions
        )
        if not accepted:
            errors.append(f"listener {name} not Accepted")
    return errors


def check_edge_image_digest(h: Harness) -> str | None:
    """``None`` when every Traefik pod image ID carries the pinned digest."""
    digest = pin_text(h.pins, "traefik.image_digest")
    ids = edge_image_ids(h)
    if ids and all(digest in image_id for image_id in ids):
        return None
    return "image digest differs from pin"


def preflight(
    h: Harness, options: RunOptions, deps: Dependencies, run: RunState
) -> None:
    """Check k3d, kubectl and helm before any cluster exists.

    A client version that differs from the pin is a finding; with strict tool
    checks (CI) it stops the run before cluster creation.
    """
    run.tools.update(check_k3d(h, deps.which))
    write_private(h.target.kubeconfig, "")
    versions = client_versions(h)
    run.tools.update(versions)
    mismatches = client_mismatches(h, versions)
    if mismatches and options.strict_tools:
        raise ToolPinMismatch("; ".join(mismatches))
    run.findings.extend(mismatches)


def drive(h: Harness, options: RunOptions, deps: Dependencies, run: RunState) -> None:
    """Preflight, create, install, run every phase, collect digests."""
    preflight(h, options, deps, run)
    prepare_cluster(h, replace=options.replace)
    run.created = True  # owned before create: a failed create is cleaned up
    create_cluster(h)
    certs = deps.certs()
    install_all(h, certs)
    run.setup_ok = True
    conditions = gateway_conditions(h)
    run.gateway_evidence = describe_gateway_conditions(conditions)
    run.errors.extend(listener_errors(conditions))
    mismatch = check_edge_image_digest(h)
    if mismatch is not None:
        run.errors.append(mismatch)
    state = PhaseState(edge_address(h), certs, pod_ip(h, TUNNEL, PROBE_POD))
    for criteria, phase in PHASES:
        run_phase(h, state, run.results, criteria, phase)
    run.images.update(image_digests(h))


def teardown(h: Harness, run: RunState, keep_cluster: bool) -> str:
    """Delete only a cluster this run created."""
    if not run.created:
        return "nothing deleted (cluster not created by this run)"
    if keep_cluster:
        return CLEAN_TEARDOWN[1]
    if delete_cluster(h):
        return CLEAN_TEARDOWN[0]
    return CLEAN_TEARDOWN[2] if cluster_absent(h) else "cluster delete FAILED"


def harness_result(run: RunState, cleanup: str) -> CriterionResult:
    """H1: setup worked, nothing crashed, and the teardown was clean."""
    evidence = [f"{key}: {value}" for key, value in sorted(run.tools.items())]
    evidence += run.gateway_evidence
    evidence += run.errors + [f"cleanup: {cleanup}"]
    passed = run.setup_ok and not run.errors and cleanup in CLEAN_TEARDOWN
    return CriterionResult(PASS if passed else FAIL, evidence, list(run.findings))


def utc_now() -> str:
    """ISO-8601 UTC timestamp."""
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def record_interrupt(run: RunState, error: RunInterrupted) -> None:
    """Keep the first signal for the exit code; log every one."""
    if run.interrupted is None:
        run.interrupted = error
    run.errors.append(str(error))


def guarded_drive(
    h: Harness,
    options: RunOptions,
    deps: Dependencies,
    run: RunState,
    guard: SignalControl,
) -> None:
    """``drive`` whose success path and every handler ignore signals first."""
    try:
        drive(h, options, deps, run)
        guard.ignore()
    except RunInterrupted as error:
        guard.ignore()
        record_interrupt(run, error)
    except ToolPinMismatch as error:
        guard.ignore()
        run.pin_mismatch = True
        run.errors.append(f"ToolPinMismatch: {error}")
    except Exception as error:
        guard.ignore()
        run.errors.append(f"{type(error).__name__}: {error}")


def execute_cluster(
    options: RunOptions,
    deps: Dependencies,
    pins: Mapping[str, Any],
    run: RunState,
    guard: SignalControl,
) -> None:
    """Everything that needs the cluster, with guaranteed teardown."""
    with tempfile.TemporaryDirectory(prefix="edge-spike-") as workdir:
        target = KubeTarget(Path(workdir) / "kubeconfig")
        h = Harness(
            deps.make_runner(target),
            target,
            pins,
            options.root,
            Path(workdir),
            deps.fetch,
            deps.sleep,
            deps.clock,
        )
        cleanup = "not reached"
        try:
            try:
                guarded_drive(h, options, deps, run, guard)
            except RunInterrupted as error:
                # a second signal arrived before a handler switched to ignoring
                guard.ignore()
                record_interrupt(run, error)
        finally:
            guard.ignore()
            cleanup = teardown(h, run, options.keep_cluster)
        run.results["H1"] = harness_result(run, cleanup)


def exit_code(run: RunState) -> int:
    """128+signal when interrupted, 2 on a strict tool pin mismatch, 1 when the
    harness failed, else 0."""
    if run.interrupted is not None:
        return 128 + run.interrupted.signum
    if run.pin_mismatch:
        return STRICT_EXIT
    return 0 if run.results["H1"].status == PASS else 1


def execute(options: RunOptions, deps: Dependencies) -> tuple[dict[str, Any], int]:
    """Run the harness and write report.json and report.md."""
    pins = load_pins(options.root / "versions.json")
    render_all(options.root, pins)
    run = RunState()
    started = utc_now()
    with deps.signals() as guard:
        execute_cluster(options, deps, pins, run, guard)
        finalise_results(run.results)
        # The guard ignores SIGTERM/SIGINT from teardown until the report exists.
        run.results["H8"] = CriterionResult(PASS, ["report.json and report.md written"])
        metadata = {**options.metadata, "started_at": started, "finished_at": utc_now()}
        versions = {"pins": dict(pins), "tools": dict(run.tools)}
        document = report_document(run.results, metadata, versions, run.images)
        write_report(document, options.report_dir)
    return document, exit_code(run)
