"""Monthly cost ledger of the clusters (issues 649, 651 and 722, S30.4, S30.6, S36.40).

Reads ``pulumi/clusters/cost-ledger.json`` and prints the total of each price
scenario in euros and dollars, VAT included. Exit code 1 when a scenario is over the
cap, or when the ledger counts other servers than the stack files declare.

With ``--base`` it writes the monthly difference to another revision as Markdown
instead, and still exits with 1 over the cap. That mode needs the standard library only.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

CLUSTERS = Path(__file__).resolve().parents[1] / "pulumi" / "clusters"
STACKS = ("main", "rehearsal")
PLAN_CHANGE = "over the cap: use fewer nodes, a smaller plan or another provider"
LEDGER = "cost-ledger.json"


def declared_servers(directory: Path) -> int:
    """Return how many servers the committed stack files declare."""
    # Imported here because it needs PyYAML, which the job of --base does not install.
    import contabo_preapply_guard as guard

    count = 0
    for stack in STACKS:
        text = (directory / f"Pulumi.{stack}.yaml").read_text(encoding="utf-8")
        count += len(guard.parse_stack_config(text, stack).nodes)
    return count


def total_eur(ledger: Mapping[str, Any], prices: Mapping[str, float]) -> float:
    """Return the euros of one month, VAT included."""
    net = ledger["servers"] * prices["serverEur"] + prices["regionFeeEur"]
    net += sum(ledger["monthlyEur"].values())
    return net * (1 + ledger["vatPercent"] / 100)


def scenario_lines(ledger: Mapping[str, Any]) -> tuple[list[str], bool]:
    """Return a line per price scenario, and whether one is over the cap."""
    # Without a price nothing shows that the total is under the cap.
    cap, over, lines = ledger["capUsd"], not ledger["scenarios"], []
    for name, prices in ledger["scenarios"].items():
        euros = total_eur(ledger, prices)
        dollars = euros * prices["usdPerEur"]
        over = over or dollars > cap
        verdict = PLAN_CHANGE if dollars > cap else "ok"
        lines.append(
            f"{name}: {euros:.2f} EUR, {dollars:.2f} USD of {cap} USD, {verdict}"
        )
    return lines, over


def delta(base: Mapping[str, Any], head: Mapping[str, Any]) -> tuple[str, bool]:
    """Return the monthly difference as Markdown, and whether the check fails.

    A price scenario of the base must stay, or a pull request could drop the worst one.

    The cap is the one of the base, so that a pull request cannot pass by raising it.
    """
    cap = min(base["capUsd"], head["capUsd"])
    lines = ["# Monthly cost", "", "| Prices | Base, USD | Head, USD | Difference |"]
    lines.append("| --- | --- | --- | --- |")
    gone = sorted(set(base["scenarios"]) - set(head["scenarios"]))
    over = changed = False
    for name, prices in head["scenarios"].items():
        old = base["scenarios"].get(name)
        before = total_eur(base, old) * old["usdPerEur"] if old else 0.0
        after = total_eur(head, prices) * prices["usdPerEur"]
        over = over or after > cap
        changed = changed or round(after - before, 2) != 0
        lines.append(f"| {name} | {before:.2f} | {after:.2f} | {after - before:+.2f} |")
    egress = head["monthlyEur"].get("internetEgress", 0)
    lines += ["", f"VAT included. Internet egress: {egress:.2f} EUR a month, net."]
    if not changed:
        lines.append(
            f"No difference in `{LEDGER}`. A resource with a price needs a line there."
        )
    lines.append(f"Over the cap of {cap} USD." if over else f"Within {cap} USD.")
    if gone:
        lines.append(f"Refused, these prices are gone: {', '.join(gone)}.")
    return "\n".join(lines) + "\n", over or bool(gone)


def _ledger(directory: Path) -> dict[str, Any]:
    return json.loads((directory / LEDGER).read_text(encoding="utf-8"))


def main(argv: Sequence[str] | None = None) -> int:
    """Print the ledger; return 1 when it is over the cap or out of date."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--directory", type=Path, default=CLUSTERS)
    parser.add_argument("--base", type=Path)
    args = parser.parse_args(argv)
    ledger = _ledger(args.directory)
    if args.base:
        text, over = delta(_ledger(args.base), ledger)
        print(text, end="")
        return 1 if over else 0
    lines, over = scenario_lines(ledger)
    print("\n".join(lines))
    fee = ledger["prices"]["setupFeeEur"]
    once = "to be recorded by the owner" if fee is None else f"{fee:.2f} EUR once"
    print(f"price source: {ledger['prices']['source']}; setup fee: {once}")
    servers = declared_servers(args.directory)
    if servers != ledger["servers"]:
        print(f"the stack files declare {servers} servers, not {ledger['servers']}")
        return 1
    return 1 if over else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
