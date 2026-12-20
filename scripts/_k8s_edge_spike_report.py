"""Edge-harness report: criteria table, verdict and JSON/Markdown output (H8).

The edge verdict looks at the blocking criteria plus H1 (the harness itself),
with the precedence ``fail`` > ``inconclusive`` > ``pass``: a blocking
criterion without a result is inconclusive, and a missing or non-PASS H1
keeps the verdict from reading ``pass`` even when every blocking criterion
passed. Every other non-blocking result never changes the verdict.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from _k8s_edge_spike_verdicts import FAIL, INCONCLUSIVE, PASS, CaseResult, aggregate

REPORT_JSON = "report.json"
REPORT_MD = "report.md"
REPORT_INCOMPLETE = "report.incomplete"
NOT_RUN = "not run"


class ReportIncomplete(RuntimeError):
    """The incomplete marker is present: a previous write did not finish."""


@dataclass(frozen=True)
class Criterion:
    """One PRD criterion row."""

    id: str
    blocking: bool
    informs: str
    title: str


CRITERIA: tuple[Criterion, ...] = (
    Criterion("H1", False, "all", "one-command harness and cleanup"),
    Criterion("H2", True, "S26.5 weights; S19.6 rollback", "canary weights"),
    Criterion("H3", True, "S3.1, S16.5", "trusted client address"),
    Criterion("H4", True, "S3.1, S16.5", "forged client headers removed"),
    Criterion("H5a", True, "S3.1 NetworkPolicy", "edge admits only cloudflared"),
    Criterion("H5b", False, "S16.5", "forged CF-Connecting-IP without policy"),
    Criterion("H6", True, "S3.10, S19.5, S19.6", "website HTTPRoute path"),
    Criterion("H7a", False, "S4.10, S16.5", "downstream PROXY v2"),
    Criterion("H7b", False, "S16.5", "upstream PROXY v2"),
    Criterion("H7c", False, "S16.6", "TLSRoute passthrough"),
    Criterion("H8", False, "S26.5", "report"),
    Criterion("H9", True, "S4.10, S3.1", "ClusterIP exposure"),
    Criterion("H10", False, "S4.10", "hostPort and ServiceLB Local switches"),
    Criterion("H11", False, "S3.1, S19.6", "replicas, PDB, rolling restart"),
    Criterion("H12", False, "S16.6, S3.2", "certificate rotation"),
    Criterion("H13", False, "S16.5", "backend NetworkPolicy"),
)
LIMITS = (
    "cloudflared is emulated by a stand-in pod; it is not the real tunnel",
    "the stand-in cannot prove that Cloudflare overwrites a client-sent "
    "CF-Connecting-IP; deferred to S3.1 and S16.11",
    "one k3d node: proxy spread across nodes is not tested",
    "Traefik cannot tie header trust to a namespace; NetworkPolicy is the "
    "trust boundary",
)


@dataclass
class CriterionResult:
    """Status and evidence for one criterion."""

    status: str
    evidence: list[str] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)


def result_from_cases(cases: list[CaseResult]) -> CriterionResult:
    """Fold evaluated cases into a criterion result."""
    status, evidence, findings = aggregate(cases)
    return CriterionResult(status, evidence, findings)


def edge_verdict(results: Mapping[str, CriterionResult]) -> str:
    """Derived verdict over the blocking criteria plus H1 (the harness itself).

    A failed harness must not read as a passing verdict: ``pass`` needs every
    blocking criterion PASS *and* H1 PASS; a missing or non-PASS H1 falls
    back to ``inconclusive`` rather than ``pass``, unless a blocking
    criterion already failed outright.
    """
    statuses = [
        results[c.id].status if c.id in results else INCONCLUSIVE
        for c in CRITERIA
        if c.blocking
    ]
    if FAIL in statuses:
        return "fail"
    harness = results.get("H1")
    blocking_passed = all(status == PASS for status in statuses)
    if blocking_passed and harness is not None and harness.status == PASS:
        return "pass"
    return "inconclusive"


def report_document(
    results: Mapping[str, CriterionResult],
    metadata: Mapping[str, Any],
    versions: Mapping[str, Any],
    images: Mapping[str, str],
) -> dict[str, Any]:
    """Build the machine-readable report."""
    rows = []
    for criterion in CRITERIA:
        result = results.get(criterion.id, CriterionResult(INCONCLUSIVE, [NOT_RUN]))
        rows.append(
            {
                "id": criterion.id,
                "title": criterion.title,
                "blocking": criterion.blocking,
                "status": result.status,
                "evidence": list(result.evidence),
                "findings": list(result.findings),
                "informs": criterion.informs,
            }
        )
    return {
        "schema_version": 1,
        "edge_verdict": edge_verdict(results),
        "metadata": dict(metadata),
        "versions": dict(versions),
        "image_digests": dict(sorted(images.items())),
        "limits": list(LIMITS),
        "criteria": rows,
    }


def results_from_document(document: Mapping[str, Any]) -> dict[str, CriterionResult]:
    """Rebuild criterion results from a saved report."""
    results: dict[str, CriterionResult] = {}
    for row in document.get("criteria", []):
        results[str(row["id"])] = CriterionResult(
            str(row["status"]),
            list(row.get("evidence", [])),
            list(row.get("findings", [])),
        )
    return results


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_markdown(document: Mapping[str, Any]) -> str:
    """Human-readable report."""
    lines = [
        "# k3d edge harness report (S26.1)",
        "",
        f"**Edge verdict: {document['edge_verdict']}** (blocking criteria and H1; "
        "fail > inconclusive > pass)",
        "",
        "| ID | Blocking | Status | Evidence | Findings | Informs |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in document["criteria"]:
        evidence = "<br>".join(_cell(item) for item in row["evidence"]) or "-"
        findings = "<br>".join(_cell(item) for item in row["findings"]) or "-"
        blocking = "yes" if row["blocking"] else "no"
        lines.append(
            f"| {row['id']} | {blocking} | {row['status']} | {evidence} | "
            f"{findings} | {_cell(row['informs'])} |"
        )
    lines += ["", "## Limits", ""] + [f"- {item}" for item in document["limits"]]
    lines += ["", "## Run metadata", ""]
    lines += [f"- {key}: {value}" for key, value in document["metadata"].items()]
    lines += ["", "## Versions", "", "```json"]
    lines += [json.dumps(document["versions"], indent=2, sort_keys=True), "```"]
    lines += ["", "## Image digests", ""]
    lines += [
        f"- `{name}`: `{digest}`" for name, digest in document["image_digests"].items()
    ]
    return "\n".join(lines) + "\n"


def write_report(document: Mapping[str, Any], directory: Path) -> tuple[Path, Path]:
    """Write report.json and report.md as one consistent pair.

    Both files are written to temporary names first, then an incomplete
    marker is created, then each temporary file replaces its final name in
    turn with ``os.replace``, and only then is the marker removed. A failure
    between the two replacements leaves the marker in place as a warning that
    the pair may not match.
    """
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / REPORT_JSON
    md_path = directory / REPORT_MD
    json_tmp = directory / f"{REPORT_JSON}.tmp"
    md_tmp = directory / f"{REPORT_MD}.tmp"
    marker = directory / REPORT_INCOMPLETE
    json_tmp.write_text(
        json.dumps(document, indent=2, sort_keys=False) + "\n", encoding="utf-8"
    )
    md_tmp.write_text(render_markdown(document), encoding="utf-8")
    marker.touch()
    os.replace(json_tmp, json_path)
    os.replace(md_tmp, md_path)
    marker.unlink()
    return json_path, md_path


def rerender(directory: Path) -> tuple[str, Path]:
    """Recompute the verdict of a saved report.json and rewrite report.md."""
    marker = directory / REPORT_INCOMPLETE
    if marker.exists():
        raise ReportIncomplete(
            f"{marker} exists; a previous write did not finish, refusing to re-render"
        )
    json_path = directory / REPORT_JSON
    document = json.loads(json_path.read_text(encoding="utf-8"))
    document["edge_verdict"] = edge_verdict(results_from_document(document))
    write_report(document, directory)
    return document["edge_verdict"], directory / REPORT_MD
