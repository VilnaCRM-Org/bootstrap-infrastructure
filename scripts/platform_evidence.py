"""Collect the monthly evidence of the platform layers (S36.37) and owners (S36.39).

``layers`` writes one Markdown file per layer from the results of its scheduled
workflows in the last full month. ``owners`` writes what each owner requests in the
clusters and the total of the cost ledger. Both only read.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess  # nosec B404
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import guardrail_registers as registers

REPO = "VilnaCRM-Org/bootstrap-infrastructure"
CONCLUSIONS = ("success", "failure", "cancelled", "timed_out")
WORKLOADS = frozenset({"Deployment", "StatefulSet", "DaemonSet", "Rollout"})
NODES = {"test": 1, "prod": 3}
_QUANTITY = re.compile(r"([0-9.]+)(m|k|M|G|Ki|Mi|Gi)?")
_UNITS = {
    None: 1.0,
    "m": 0.001,
    "k": 1e3,
    "M": 1e6,
    "G": 1e9,
    "Ki": 1024.0,
    "Mi": 1024.0**2,
    "Gi": 1024.0**3,
}

Api = Callable[[str], Any]


class EvidenceError(Exception):
    """The evidence cannot be collected."""


def _api(path: str) -> Any:
    result = subprocess.run(  # nosec B603 B607
        ["gh", "api", path], capture_output=True, text=True, check=False, timeout=60
    )
    if result.returncode != 0:
        raise EvidenceError(f"gh api {path}: {result.stderr.strip()[-500:]}")
    return json.loads(result.stdout)


def last_month(today: dt.date) -> tuple[dt.date, dt.date]:
    """Return the first and the last day of the month before ``today``."""
    last = today.replace(day=1) - dt.timedelta(days=1)
    return last.replace(day=1), last


# ---------------------------------------------------------------------- layers


def workflow_row(api: Api, workflow: str, span: str) -> tuple[str, bool]:
    """Return the table row of one workflow, and whether a run succeeded."""
    counts, link = {}, "none"
    for conclusion in CONCLUSIONS:
        path = f"repos/{REPO}/actions/workflows/{workflow}/runs"
        path += f"?branch=main&status={conclusion}&created={span}&per_page=1"
        page = api(path)
        counts[conclusion] = int(page["total_count"])
        if conclusion == "success" and page["workflow_runs"]:
            run = page["workflow_runs"][0]
            link = f"[{run['created_at']}]({run['html_url']})"
    cells = " | ".join(str(counts[name]) for name in CONCLUSIONS)
    return f"| `{workflow}` | {cells} | {link} |", counts["success"] > 0


def layer_text(api: Api, name: str, layer: Mapping[str, Any], span: str) -> str:
    """Return the evidence file of one layer."""
    lines = [f"# Evidence of the layer {name}", ""]
    lines += [f"- Period: {span}", f"- Owner: {layer['owner']}", ""]
    if layer.get("notLive"):
        return "\n".join([*lines, f"Not live: {layer['notLive']}."]) + "\n"
    lines.append("| Workflow | " + " | ".join(CONCLUSIONS) + " | Last success |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    gaps = []
    for workflow in layer["workflows"]:
        row, proven = workflow_row(api, workflow, span)
        lines.append(row)
        gaps += [] if proven else [workflow]
    lines += ["", f"Gaps: {', '.join(gaps) if gaps else 'none'}."]
    return "\n".join(lines) + "\n"


def collect_layers(root: Path, out: Path, today: dt.date, api: Api) -> list[str]:
    """Write one file per layer and return the layers with a gap."""
    data = registers._load(root, registers.OWNERS)
    missing = sorted(registers.LAYERS - set(registers.layer_owners(data)))
    if missing:
        raise EvidenceError(f"without an owner: {', '.join(missing)}")
    first, last = last_month(today)
    out.mkdir(parents=True, exist_ok=True)
    gaps = []
    for name in sorted(registers.LAYERS):
        text = layer_text(api, name, data["layers"][name], f"{first}..{last}")
        (out / f"layer-{name}.md").write_text(text, encoding="utf-8")
        if "\nGaps: " in text and "\nGaps: none." not in text:
            gaps.append(name)
    return gaps


# ---------------------------------------------------------------------- owners


def quantity(value: Any) -> float:
    """Return a Kubernetes quantity as a number; nothing is 0."""
    if value is None:
        return 0.0
    match = _QUANTITY.fullmatch(str(value))
    if match is None:
        raise EvidenceError(f"unknown quantity {value!r}")
    return float(match[1]) * _UNITS[match[2]]


def _pod_requests(spec: Mapping[Any, Any]) -> tuple[float, float]:
    """Return the memory and CPU that one pod of a workload requests."""
    pod = (spec.get("template") or {}).get("spec") or {}
    wanted = [
        (container.get("resources") or {}).get("requests") or {}
        for container in pod.get("containers") or []
    ]
    memory = sum(quantity(item.get("memory")) for item in wanted)
    return memory, sum(quantity(item.get("cpu")) for item in wanted)


def requests(docs: Sequence[Mapping[Any, Any]], nodes: int) -> tuple[float, float]:
    """Return the memory (bytes) and CPU that the pods of a render request.

    A pod that an operator creates is not in a render and does not count.
    """
    total = (0.0, 0.0)
    for doc in docs:
        if doc.get("kind") in WORKLOADS:
            spec = doc.get("spec") or {}
            pods = nodes if doc["kind"] == "DaemonSet" else int(spec.get("replicas", 1))
            memory, cpu = _pod_requests(spec)
            total = (total[0] + pods * memory, total[1] + pods * cpu)
    return total


def _tenant_requests(root: Path, env: str) -> dict[str, tuple[float, float]]:
    """Return the quota of the live tenants by team."""
    import platform_tree as pt

    sizes = pt._load_yaml_file(root / "platform/tenancy/values.yaml")["sizes"]
    found: dict[str, tuple[float, float]] = {}
    for path in sorted((root / "platform/tenancy/tenants").glob("*.yaml")):
        tenant = pt._load_yaml_file(path)["tenant"]
        if tenant["deploy"][env]:
            size = sizes[tenant["size"]][env]
            memory, cpu = found.get(tenant["team"], (0.0, 0.0))
            memory += quantity(size["memory"])
            found[tenant["team"]] = (memory, cpu + quantity(size["cpu"]))
    return found


def owner_report(root: Path, render_dir: Path) -> str:
    """Return the requests by owner and the ledger total as Markdown.

    ``render_dir`` holds the committed renders of ``platform_versions.py render``.
    """
    import contabo_cost_ledger as cost
    import platform_guardrails as guardrails

    addons = registers._load(root, registers.OWNERS)["addons"]
    lines = ["# Requests by owner", ""]
    lines += ["| Cluster | Owner | Memory, MB | CPU |", "| --- | --- | --- | --- |"]
    for env, nodes in NODES.items():
        total = _tenant_requests(root, env)
        for name, owner in addons.items():
            path = render_dir / name / f"{env}.yaml"
            if not path.is_file():
                raise EvidenceError(f"{path} is missing")
            docs = guardrails.objects(path.read_text(encoding="utf-8"))
            have, more = total.get(owner, (0.0, 0.0)), requests(docs, nodes)
            total[owner] = (have[0] + more[0], have[1] + more[1])
        for owner, (memory, cpu) in sorted(total.items()):
            lines.append(f"| {env} | {owner} | {memory / 1e6:.0f} | {cpu:.2f} |")
    lines += ["", "Add-ons count what their pods request, teams count their quota."]
    lines += [
        "Pods that an operator or a chart without requests makes are missing.",
        "",
    ]
    ledger = json.loads((root / "pulumi/clusters/cost-ledger.json").read_text("utf-8"))
    lines += ["# Cost ledger", "", *cost.scenario_lines(ledger)[0]]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------- CLI


def main(
    argv: Sequence[str] | None = None,
    *,
    api: Api = _api,
    today: dt.date | None = None,
) -> int:
    """Write the files; 1 on a gap in the evidence, 2 on an error."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("command", choices=("layers", "owners"))
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--render-dir", type=Path, default=Path("render"))
    args = parser.parse_args(argv)
    try:
        if args.command == "layers":
            now = today or dt.datetime.now(dt.timezone.utc).date()
            gaps = collect_layers(args.root, args.out, now, api)
            for name in gaps:
                print(f"no successful run last month in the layer {name}")
            return 1 if gaps else 0
        args.out.mkdir(parents=True, exist_ok=True)
        text = owner_report(args.root, args.render_dir)
        (args.out / "owners.md").write_text(text, encoding="utf-8")
    except EvidenceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
