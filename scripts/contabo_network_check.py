"""Read-only external port check of the Contabo node addresses (issue 792).

The check opens one TCP connection per address and port from the host that runs
it. It needs no credential and changes nothing. Run it from a host that is not
a WireGuard peer of the cluster. Every probe ends in one state:

* ``open``: the connection succeeded.
* ``closed``: the host refused or reset the connection.
* ``filtered``: no answer in time (a silent drop, the only proof of a filter).
* ``error``: any other local or network error, such as no route or a local
  egress block. It proves nothing, so the check is inconclusive.

The addresses come from ``cluster.nodeCidrs`` in ``platform/tenancy/values.yaml``
(each entry must be a public IPv4 ``/32``) or from repeated ``--address``
options. The ports are fixed: SSH, HTTP, HTTPS, the etcd, API server, node
exporter and kube-proxy ports, and the kubelet port. At most eight connections
run at the same time.

The exit code is 0 when every probe is ``filtered``, 1 when any probe is open
or closed, and 2 when an input is not valid or any probe ended in ``error``.
UDP 51820 cannot be probed from outside, because WireGuard never answers an
unauthenticated packet.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import math
import socket
import sys
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import yaml

EXIT_ALL_FILTERED = 0
EXIT_REACHABLE = 1
EXIT_INPUT = 2

SCHEMA = "contabo-network-check/v1"
PORTS = (22, 80, 443, 2379, 2380, 6443, 9100, 10249, 10250)
DEFAULT_TIMEOUT = 3.0
MAX_WORKERS = 8
DEFAULT_VALUES = Path(__file__).resolve().parents[1] / "platform/tenancy/values.yaml"
DESCRIPTION = "Probe the public Contabo node addresses with TCP connects."
STATES = ("filtered", "open", "closed", "error")

Connector = Callable[[str, int, float], None]


class InputError(ValueError):
    """An address, a file or an option is not valid."""


def tcp_connect(address: str, port: int, timeout: float) -> None:
    """Open and close one TCP connection; raise ``OSError`` when it fails."""
    socket.create_connection((address, port), timeout=timeout).close()


def parse_address(text: str) -> str:
    """Return a public IPv4 address from ``a.b.c.d`` or ``a.b.c.d/32``."""
    host, slash, prefix = str(text).partition("/")
    if slash and prefix != "32":
        raise InputError(f"{text!r} is not a /32 address")
    try:
        address = ipaddress.IPv4Address(host)
    except ValueError as error:
        raise InputError(f"{text!r} is not an IPv4 address") from error
    if not address.is_global:
        raise InputError(f"{text!r} is not a public address")
    return str(address)


def load_addresses(values: Path) -> list[str]:
    """Return the node addresses of ``cluster.nodeCidrs`` in a values file."""
    try:
        document = yaml.safe_load(values.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise InputError(f"cannot read {values}: {error.__class__.__name__}") from error
    cluster = document.get("cluster") if isinstance(document, Mapping) else None
    cidrs = cluster.get("nodeCidrs") if isinstance(cluster, Mapping) else None
    if not isinstance(cidrs, list) or not cidrs:
        raise InputError(f"{values} has no cluster.nodeCidrs list")
    return [parse_address(item) for item in cidrs]


def classify(
    connector: Connector, address: str, port: int, timeout: float
) -> dict[str, Any]:
    """Probe one port and return the address, the port and its state."""
    try:
        connector(address, port, timeout)
    except (ConnectionRefusedError, ConnectionResetError):
        state = "closed"
    except TimeoutError:
        state = "filtered"
    except OSError:
        state = "error"
    else:
        state = "open"
    return {"address": address, "port": port, "state": state}


def run_checks(
    addresses: Sequence[str], connector: Connector, timeout: float
) -> list[dict[str, Any]]:
    """Probe every address and port with a bounded pool; return sorted results."""
    ordered = sorted(set(addresses), key=ipaddress.IPv4Address)
    tasks = [(address, port) for address in ordered for port in PORTS]
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        return list(
            pool.map(lambda task: classify(connector, task[0], task[1], timeout), tasks)
        )


def summary_lines(results: Sequence[Mapping[str, Any]]) -> list[str]:
    """Return one summary line per address."""
    lines: list[str] = []
    for address in sorted(
        {item["address"] for item in results}, key=ipaddress.IPv4Address
    ):
        parts = []
        for state in STATES:
            ports = [
                str(item["port"])
                for item in results
                if item["address"] == address and item["state"] == state
            ]
            parts.append(f"{state} {','.join(ports) or 'none'}")
        lines.append(f"{address}: " + "; ".join(parts))
    return lines


def report(results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Return the JSON report of a check."""
    return {
        "schema": SCHEMA,
        "results": [dict(item) for item in results],
        "allFiltered": all(item["state"] == "filtered" for item in results),
    }


def _positive(text: str) -> float:
    """Parse a positive timeout in seconds."""
    try:
        value = float(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number") from error
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError(
            "the timeout must be a finite number above zero"
        )
    return value


def _build_parser() -> argparse.ArgumentParser:
    """Return the command line parser."""
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument(
        "--address",
        action="append",
        default=[],
        help="public IPv4 address to probe; repeat it. Default: cluster.nodeCidrs",
    )
    parser.add_argument("--values", type=Path, default=DEFAULT_VALUES)
    parser.add_argument("--timeout", type=_positive, default=DEFAULT_TIMEOUT)
    parser.add_argument("--output", type=Path, help="write the JSON report here")
    return parser


def main(
    argv: Sequence[str] | None = None, *, connector: Connector = tcp_connect
) -> int:
    """Run the check; the connector is injectable so tests never use the network."""
    args = _build_parser().parse_args(argv)
    try:
        addresses = (
            [parse_address(item) for item in args.address]
            if args.address
            else load_addresses(args.values)
        )
        results = run_checks(addresses, connector, args.timeout)
        document = report(results)
        if args.output is not None:
            args.output.write_text(json.dumps(document, indent=2) + "\n", "utf-8")
    except (InputError, OSError) as error:
        print(f"contabo network check refused: {error}", file=sys.stderr)
        return EXIT_INPUT
    print("\n".join(summary_lines(results)))
    return exit_code(results)


def exit_code(results: Sequence[Mapping[str, Any]]) -> int:
    """Return 1 when a port answered, else 2 on any error, else 0.

    An ``open`` or ``closed`` port is a definite exposure, so it wins over an
    ``error``. An ``error`` without an answer makes the check inconclusive.
    """
    states = {item["state"] for item in results}
    if states & {"open", "closed"}:
        return EXIT_REACHABLE
    if "error" in states:
        print(
            "contabo network check inconclusive: a probe failed locally",
            file=sys.stderr,
        )
        return EXIT_INPUT
    return EXIT_ALL_FILTERED


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
