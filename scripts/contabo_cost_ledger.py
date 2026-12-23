"""Monthly cost ledger of the clusters (issues 649 and 651, S30.4 and S30.6).

Reads ``pulumi/clusters/cost-ledger.json`` and prints the total of each price
scenario in euros and dollars, VAT included. Exit code 1 when a scenario is over the
cap, or when the ledger counts other servers than the stack files declare.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import contabo_preapply_guard as guard

CLUSTERS = Path(__file__).resolve().parents[1] / "pulumi" / "clusters"
STACKS = ("main", "rehearsal")
PLAN_CHANGE = "over the cap: use fewer nodes, a smaller plan or another provider"


def declared_servers(directory: Path) -> int:
    """Return how many servers the committed stack files declare."""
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


def main(argv: Sequence[str] | None = None) -> int:
    """Print the ledger; return 1 when it is over the cap or out of date."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--directory", type=Path, default=CLUSTERS)
    directory = parser.parse_args(argv).directory
    ledger = json.loads((directory / "cost-ledger.json").read_text(encoding="utf-8"))
    cap, status = ledger["capUsd"], 0
    for name, prices in ledger["scenarios"].items():
        euros = total_eur(ledger, prices)
        dollars = euros * prices["usdPerEur"]
        verdict = "ok"
        if dollars > cap:
            verdict, status = PLAN_CHANGE, 1
        print(f"{name}: {euros:.2f} EUR, {dollars:.2f} USD of {cap} USD, {verdict}")
    fee = ledger["prices"]["setupFeeEur"]
    once = "to be recorded by the owner" if fee is None else f"{fee:.2f} EUR once"
    print(f"price source: {ledger['prices']['source']}; setup fee: {once}")
    servers = declared_servers(directory)
    if servers != ledger["servers"]:
        print(f"the stack files declare {servers} servers, not {ledger['servers']}")
        status = 1
    return status


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
