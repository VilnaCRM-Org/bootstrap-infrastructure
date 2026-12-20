"""Render the host network files of one Contabo node (issue 384, S1.3 seam).

S1.8 calls :func:`node_network` while it builds the per-node bootstrap object.
That object goes to R2, never into the Instance ``userData``.
The result lists the WireGuard configuration, the host nftables policy, its
systemd unit and the ``Requires=`` drop-ins for k3s and wg-quick, plus the
units to enable and the distro unit to mask. The WireGuard private key is read
only from the ``environ`` argument (GitHub environment secrets); it appears
only in the content of ``wg0.conf`` and is never logged, printed or placed in
an error message. Public keys are not secret.
"""

from __future__ import annotations

import base64
import importlib.util
import re
from collections.abc import Mapping
from importlib.abc import Loader
from importlib.machinery import ModuleSpec
from pathlib import Path
from typing import Any, cast

_CLUSTERS = Path(__file__).resolve().parent.parent / "pulumi" / "clusters"
_NAME = "cluster_network"


def _load_cluster_network() -> Any:
    """Load ``pulumi/clusters/cluster_network.py`` without changing sys.path."""
    spec = importlib.util.spec_from_file_location(_NAME, _CLUSTERS / f"{_NAME}.py")
    module = importlib.util.module_from_spec(cast(ModuleSpec, spec))
    cast(Loader, cast(ModuleSpec, spec).loader).exec_module(module)
    return module


network = _load_cluster_network()

NODE_NAME = re.compile(r"[a-z][a-z0-9-]{0,39}")
STACK_NAME = re.compile(r"[a-z][a-z0-9-]*")
PRIVATE_KEY_ENV = "CONTABO_WG_PRIVATE_KEY_"
KEEPALIVE_SECONDS = 25
DROPIN = "10-vilna-host-firewall.conf"
DROPIN_SERVICES = ("k3s", "wg-quick@wg0")
PEER_FIELDS = ("publicIpv4", "wireguardIp", "publicKey")


def private_key_env(node: str) -> str:
    """Return the environment variable that holds the node's private key."""
    return PRIVATE_KEY_ENV + node.upper().replace("-", "_")


def _wireguard_key(value: object, label: str) -> str:
    """Return a canonical base64 WireGuard key (32 bytes); never echo the value."""
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a base64 string")
    try:
        raw = base64.b64decode(value, validate=True)
    except ValueError as error:  # binascii.Error is a ValueError
        raise ValueError(f"{label} is not valid base64") from error
    if len(raw) != 32 or base64.b64encode(raw).decode("ascii") != value:
        raise ValueError(f"{label} is not a 32-byte base64 WireGuard key")
    return value


def _validated_peers(
    stack: str, node: str, peers: Mapping[str, Mapping[str, str]]
) -> dict[str, dict[str, str]]:
    """Validate the node table: names, addresses, keys and uniqueness."""
    if not STACK_NAME.fullmatch(stack):
        raise ValueError(f"stack name {stack!r} is invalid")
    if node not in peers:
        raise ValueError(f"node {node!r} is not part of stack {stack}")
    checked: dict[str, dict[str, str]] = {}
    seen: dict[str, str] = {}
    for name, entry in peers.items():
        if not NODE_NAME.fullmatch(name):
            raise ValueError(f"node name {name!r} is invalid")
        missing = [field for field in PEER_FIELDS if field not in entry]
        if missing:
            raise ValueError(f"node {name} is missing {missing}")
        row = {
            "publicIpv4": network.host_address(entry["publicIpv4"]),
            "wireguardIp": network.wireguard_address(entry["wireguardIp"]),
            "publicKey": _wireguard_key(entry["publicKey"], f"node {name} publicKey"),
        }
        for field in ("publicIpv4", "wireguardIp"):
            key = f"{field}={row[field]}"
            if key in seen:
                raise ValueError(
                    f"nodes {seen[key]} and {name} share the {field} {row[field]}"
                )
            seen[key] = name
        checked[name] = row
    return checked


def _wg0_conf(
    stack: str, node: str, private_key: str, peers: Mapping[str, Mapping[str, str]]
) -> str:
    """Return ``wg0.conf``: this node's interface and one peer per other node."""
    lines = [
        f"# {stack}/{node}: managed by Pulumi; do not edit",
        "[Interface]",
        f"Address = {peers[node]['wireguardIp']}/{network.WIREGUARD_NETWORK.prefixlen}",
        f"ListenPort = {network.WIREGUARD_UDP_PORT}",
        f"PrivateKey = {private_key}",
    ]
    for name in sorted(peers):
        if name == node:
            continue
        peer = peers[name]
        lines += [
            "",
            f"# {name}",
            "[Peer]",
            f"PublicKey = {peer['publicKey']}",
            f"AllowedIPs = {peer['wireguardIp']}/32",
            f"Endpoint = {peer['publicIpv4']}:{network.WIREGUARD_UDP_PORT}",
            f"PersistentKeepalive = {KEEPALIVE_SECONDS}",
        ]
    lines.append("")
    return "\n".join(lines)


def node_network(
    stack: str,
    node: str,
    environ: Mapping[str, str],
    peers: Mapping[str, Mapping[str, str]],
) -> dict[str, Any]:
    """Return the host network files and units of ``node``.

    ``peers`` maps every node name of the stack, including ``node``, to its
    ``publicIpv4``, ``wireguardIp`` and ``publicKey``. The private key comes
    only from ``environ[CONTABO_WG_PRIVATE_KEY_<NODE>]``. Raises ``ValueError``
    for a missing key, an address outside the plan, a duplicate address or a
    malformed public key; messages never contain a private key.

    Change the host policy with ``systemctl reload vilna-host-firewall``, never
    ``restart``: the k3s and wg-quick drop-ins ``Require`` the unit, so a
    restart would also restart k3s and wg0.

    SECRET HANDLING: the content of ``/etc/wireguard/wg0.conf`` holds the
    node's WireGuard private key. The returned files must go only into the
    per-node R2 bootstrap object, never into the Instance ``userData``, Pulumi
    state, preview JSON, logs or PR comments. If any returned content reaches a
    Pulumi input, it must be wrapped in ``pulumi.Output.secret``.
    """
    table = _validated_peers(stack, node, peers)
    variable = private_key_env(node)
    secret = environ.get(variable)
    if not secret:
        raise ValueError(f"{variable} is not set; the WireGuard key is required")
    private_key = _wireguard_key(secret, variable)
    public = [row["publicIpv4"] for row in table.values()]
    mesh = [row["wireguardIp"] for row in table.values()]
    return {
        "files": [
            {
                "path": "/etc/wireguard/wg0.conf",
                "mode": "0600",
                "content": _wg0_conf(stack, node, private_key, table),
            },
            {
                "path": network.RULESET_PATH,
                "mode": "0600",
                "content": network.nftables_ruleset(
                    public if len(public) >= network.MIN_PEER_NODES else [],
                    mesh if len(mesh) >= network.MIN_PEER_NODES else [],
                ),
            },
            {
                "path": network.UNIT_PATH,
                "mode": "0644",
                "content": network.host_firewall_unit(),
            },
            *(
                {
                    "path": f"/etc/systemd/system/{service}.service.d/{DROPIN}",
                    "mode": "0644",
                    "content": network.unit_dropin(),
                }
                for service in DROPIN_SERVICES
            ),
        ],
        "units": ["vilna-host-firewall", "wg-quick@wg0"],
        "mask": ["nftables"],
        "interface": network.WIREGUARD_INTERFACE,
    }
