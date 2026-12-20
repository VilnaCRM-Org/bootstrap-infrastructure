"""Network policy of the Contabo clusters (issue 384, S1.3).

Pure Python, standard library only: no ``pulumi`` or provider import, so the
unit tests cover it fully without a Pulumi engine. ``__main__.py`` builds the
Contabo firewall rules from it, and ``scripts/contabo_node_network.py`` (the
S1.8 seam) renders the host files from it.

The nodes form a WireGuard mesh ``wg0`` (``10.89.0.0/16``, address plan owned by
S1.8). Two layers share one peer list:

* the Contabo firewall (provider layer) accepts only UDP 51820 from the peers'
  public ``/32`` addresses; it is attached only by a reviewed change;
* the host ``nftables`` table ``inet vilna_host`` (host layer) accepts the k3s
  ports only on ``wg0`` from the peers' WireGuard addresses. It is loaded by
  its own unit and never flushes the k3s, kube-proxy or Flannel tables.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

# Contabo firewall: the WireGuard handshake and data port, nothing else.
WIREGUARD_UDP_PORT = "51820"
WIREGUARD_INTERFACE = "wg0"
WIREGUARD_NETWORK = ipaddress.ip_network("10.89.0.0/16")
# Host layer, accepted only on wg0 from the peers' WireGuard addresses: k3s
# supervisor and API server, embedded etcd client and peer, kubelet.
K3S_TCP_PORTS = ("6443", "2379", "2380", "10250")
# Flannel VXLAN, carried inside wg0 (``flannel-iface: wg0``).
VXLAN_UDP_PORT = "8472"
# k3s defaults for the pod and service networks.
POD_CIDR = "10.42.0.0/16"
SERVICE_CIDR = "10.43.0.0/16"
# Pod-side interfaces created by k3s and Flannel.
POD_INTERFACES = ("cni0", "flannel.1")
# A cluster of fewer nodes than this has no peers and so no inbound rule.
MIN_PEER_NODES = 2

TABLE_NAME = "vilna_host"
RULESET_PATH = "/etc/vilna/host-firewall.nft"
UNIT_NAME = "vilna-host-firewall.service"
UNIT_PATH = f"/etc/systemd/system/{UNIT_NAME}"

_ICMP_TYPES = "destination-unreachable, time-exceeded, parameter-problem"
_ICMPV6_ND_TYPES = "nd-router-advert, nd-neighbor-solicit, nd-neighbor-advert"
_ICMPV6_TYPES = (
    "destination-unreachable, packet-too-big, time-exceeded, parameter-problem, "
    f"{_ICMPV6_ND_TYPES}, mld-listener-query, mld-listener-report, "
    "mld2-listener-report"
)


def _field(value: object, name: str) -> object:
    """Read ``name`` from a mapping or an attribute-style object; None if absent."""
    if isinstance(value, Mapping):
        return value.get(name)
    return getattr(value, name, None)


def host_address(value: object) -> str:
    """Return a public IPv4 host address or raise ``ValueError``."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"peer address {value!r} is empty or not a string")
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError as error:
        raise ValueError(f"peer address {value!r} is not an IP address") from error
    if address.version != 4:
        raise ValueError(f"peer address {value!r} is not IPv4")
    if not address.is_global:
        raise ValueError(f"peer address {value!r} is not a public host address")
    return str(address)


def wireguard_address(value: object) -> str:
    """Return a node WireGuard address inside the plan, or raise ``ValueError``."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"WireGuard address {value!r} is empty or not a string")
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError as error:
        raise ValueError(f"WireGuard address {value!r} is not an IP address") from error
    if address.version != 4 or address not in WIREGUARD_NETWORK:
        raise ValueError(f"WireGuard address {value!r} is outside {WIREGUARD_NETWORK}")
    return str(address)


def _instance_addresses(ip_configs: object) -> list[str]:
    """Return every ``v4s[].ip`` of one instance's ``ip_configs``."""
    if not isinstance(ip_configs, Sequence) or isinstance(ip_configs, (str, bytes)):
        raise ValueError("an instance ip_configs output is not a list")
    addresses = []
    for config in ip_configs:
        v4s = _field(config, "v4s")
        if not isinstance(v4s, Sequence) or isinstance(v4s, (str, bytes)):
            raise ValueError("an instance ip_config has no v4s list")
        addresses.extend(host_address(_field(v4, "ip")) for v4 in v4s)
    if not addresses:
        raise ValueError("an instance has no public IPv4 address")
    return addresses


def _validated_peers(peers: Iterable[object]) -> list[str]:
    """Return the validated, de-duplicated, sorted public peer addresses."""
    unique = {host_address(peer) for peer in peers}
    return sorted(unique, key=ipaddress.ip_address)


def peer_ipv4(ip_configs: Iterable[object]) -> list[str]:
    """Return the sorted public IPv4 peer addresses of a stack's instances.

    ``ip_configs`` holds one ``ip_configs`` output per instance; each entry may
    be a mapping or an attribute-style object (the provider output types are
    dict subclasses keyed by Python names). Every instance must expose at least
    one valid public IPv4 host address; a missing, unknown, private or invalid
    address raises, so nothing reaches the provider. A cluster with fewer than
    ``MIN_PEER_NODES`` distinct addresses has no peers and returns ``[]``.
    """
    addresses: list[str] = []
    for instance in ip_configs:
        addresses.extend(_instance_addresses(instance))
    peers = _validated_peers(addresses)
    return peers if len(peers) >= MIN_PEER_NODES else []


def firewall_rules(peers: Iterable[object]) -> list[dict[str, Any]]:
    """Return the Contabo block-list rules; ``[]`` without peers.

    One inbound rule: UDP 51820 from the peers' public /32 addresses.
    """
    sources = [f"{address}/32" for address in _validated_peers(peers)]
    if not sources:
        return []
    return [
        {
            "inbounds": [
                {
                    "protocol": "udp",
                    "dest_ports": [WIREGUARD_UDP_PORT],
                    "src_cidrs": [{"ipv4s": sources}],
                    "action": "accept",
                    "status": "active",
                }
            ]
        }
    ]


def firewall_instance_ids(ids: Iterable[object]) -> list[int]:
    """Return numeric Contabo instance ids for the firewall ``instance_ids``."""
    numbers = []
    for value in ids:
        text = str(value)
        if isinstance(value, bool) or not text.isascii() or not text.isdecimal():
            raise ValueError(f"instance id {value!r} is not a number")
        numbers.append(int(text))
    return sorted(set(numbers))


def _validated_wireguard(addresses: Iterable[object]) -> list[str]:
    """Return the validated, de-duplicated, sorted WireGuard addresses."""
    unique = {wireguard_address(item) for item in addresses}
    return sorted(unique, key=ipaddress.ip_address)


def _set_block(name: str, elements: Sequence[str]) -> list[str]:
    """Return a named IPv4 set; no set at all when it has no element."""
    if not elements:
        return []
    return [
        f"  set {name} {{",
        "    type ipv4_addr",
        f"    elements = {{ {', '.join(elements)} }}",
        "  }",
    ]


def _public_peer_rules(hosts: Sequence[str]) -> list[str]:
    """Return the public WireGuard accept; none without peers."""
    if not hosts:
        return []
    return [f"ip saddr @peers_v4 udp dport {WIREGUARD_UDP_PORT} accept"]


def _mesh_rules(mesh: Sequence[str]) -> list[str]:
    """Return the k3s port accepts on wg0; none without WireGuard peers."""
    if not mesh:
        return []
    wg = f'iifname "{WIREGUARD_INTERFACE}" ip saddr @wg_peers_v4'
    tcp = ", ".join(K3S_TCP_PORTS)
    return [
        f"{wg} tcp dport {{ {tcp} }} accept",
        f"{wg} udp dport {VXLAN_UDP_PORT} accept",
    ]


def _prerouting_chain(public_rules: Sequence[str]) -> list[str]:
    """Return the chain that drops new connections to local or pod addresses."""
    all_ifaces = ", ".join(
        f'"{n}"' for n in ("lo", WIREGUARD_INTERFACE, *POD_INTERFACES)
    )
    return [
        "  chain prerouting {",
        "    type filter hook prerouting priority dstnat - 10; policy accept;",
        f"    iifname {{ {all_ifaces} }} accept",
        *(f"    {rule}" for rule in public_rules),
        f"    icmpv6 type {{ {_ICMPV6_ND_TYPES} }} accept",
        f"    ip daddr {{ {POD_CIDR}, {SERVICE_CIDR} }} ct state new drop",
        "    fib daddr type local ct state new drop",
        "  }",
    ]


def _input_chain(public_rules: Sequence[str], mesh_rules: Sequence[str]) -> list[str]:
    """Return the input chain with policy drop."""
    pod_ifaces = ", ".join(f'"{name}"' for name in POD_INTERFACES)
    return [
        "  chain input {",
        "    type filter hook input priority filter - 10; policy drop;",
        '    iifname "lo" accept',
        "    ct state established,related accept",
        "    ct state invalid drop",
        f"    iifname {{ {pod_ifaces} }} accept",
        f'    iifname {{ {pod_ifaces}, "{WIREGUARD_INTERFACE}" }} '
        f"ip saddr {{ {POD_CIDR}, {SERVICE_CIDR} }} accept",
        *(f"    {rule}" for rule in public_rules),
        *(f"    {rule}" for rule in mesh_rules),
        f"    icmp type {{ {_ICMP_TYPES} }} accept",
        f"    icmpv6 type {{ {_ICMPV6_TYPES} }} accept",
        "  }",
    ]


def nftables_ruleset(
    peers: Iterable[object], wireguard_peers: Iterable[object] = ()
) -> str:
    """Return the host policy: table ``inet vilna_host``, input policy drop.

    ``peers`` are the public addresses (UDP 51820 only); ``wireguard_peers``
    are the WireGuard addresses allowed to reach the k3s ports on ``wg0``. The
    file starts with an empty declaration and a delete of the same table, so a
    reload replaces only this table. It never flushes the ruleset. With no
    peers it renders no set and no peer rule (an empty set is a syntax error).
    """
    hosts = _validated_peers(peers)
    mesh = _validated_wireguard(wireguard_peers)
    public_rules = _public_peer_rules(hosts)
    lines = [
        f"table inet {TABLE_NAME} {{}}",
        f"delete table inet {TABLE_NAME}",
        "",
        f"table inet {TABLE_NAME} {{",
        *_set_block("peers_v4", hosts),
        *_set_block("wg_peers_v4", mesh),
        *_prerouting_chain(public_rules),
        *_input_chain(public_rules, _mesh_rules(mesh)),
        "}",
        "",
    ]
    return "\n".join(lines)


def host_firewall_unit() -> str:
    """Return the systemd unit that loads the host policy early at boot."""
    return "\n".join(
        [
            "[Unit]",
            f"Description=VilnaCRM host firewall (nftables table inet {TABLE_NAME})",
            "DefaultDependencies=no",
            "Wants=network-pre.target",
            "Before=network-pre.target shutdown.target",
            "",
            "[Service]",
            "Type=oneshot",
            "RemainAfterExit=yes",
            f"ExecStart=/usr/sbin/nft -f {RULESET_PATH}",
            # The ruleset is atomic (delete table plus redefine): change the
            # policy with ``systemctl reload``, never ``restart``, because the
            # k3s and wg-quick drop-ins Require this unit.
            f"ExecReload=/usr/sbin/nft -f {RULESET_PATH}",
            "",
            "[Install]",
            "WantedBy=sysinit.target",
            "",
        ]
    )


def unit_dropin(unit: str = UNIT_NAME) -> str:
    """Return a drop-in making a service require the host firewall.

    If the firewall unit fails to load, the dependent service does not start,
    so the node is never left open with k3s or WireGuard running.
    """
    return f"[Unit]\nRequires={unit}\nAfter={unit}\n"
