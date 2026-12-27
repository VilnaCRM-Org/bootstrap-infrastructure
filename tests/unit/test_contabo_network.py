"""Unit tests for the S1.3 cluster network policy (issue 384)."""

from __future__ import annotations

import base64
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pulumi" / "clusters"))
sys.path.insert(0, str(ROOT / "scripts"))

import cluster_network as net  # noqa: E402
import contabo_node_network as node_net  # noqa: E402

PUBLIC = ["212.90.121.155", "8.8.8.8", "1.1.1.1"]
WIREGUARD = ["10.89.0.1", "10.89.0.2", "10.89.0.3"]


def _key(fill: int) -> str:
    """Return an obviously fake base64 WireGuard key (32 repeated bytes)."""
    return base64.b64encode(bytes([fill]) * 32).decode("ascii")


def _configs(*addresses: str) -> list[list[dict[str, Any]]]:
    """Return per-instance ip_configs as mappings (provider output shape)."""
    return [[{"v4s": [{"ip": address}]}] for address in addresses]


def _peers() -> dict[str, dict[str, str]]:
    """Return a three-node peer table with fake public keys."""
    return {
        f"main-{index + 1}": {
            "publicIpv4": PUBLIC[index],
            "wireguardIp": WIREGUARD[index],
            "publicKey": _key(index + 1),
        }
        for index in range(3)
    }


# ------------------------------------------------------------------ peer reading


def test_peer_ipv4_reads_mappings_sorted_and_deduplicated() -> None:
    """Addresses are validated, sorted numerically and de-duplicated."""
    configs = _configs("212.90.121.155", "8.8.8.8", "1.1.1.1", "8.8.8.8")
    assert net.peer_ipv4(configs) == ["1.1.1.1", "8.8.8.8", "212.90.121.155"]


def test_peer_ipv4_reads_attribute_style_objects() -> None:
    """Provider output objects may expose attributes instead of keys."""
    config = SimpleNamespace(v4s=[SimpleNamespace(ip="8.8.8.8")])
    other = SimpleNamespace(v4s=[SimpleNamespace(ip="1.1.1.1")])
    assert net.peer_ipv4([[config], [other]]) == ["1.1.1.1", "8.8.8.8"]


def test_a_fourth_server_adds_its_own_rule_source() -> None:
    """S1.12: the preview of a fourth server shows one more peer and nothing else."""
    three = ["8.8.8.8", "1.1.1.1", "9.9.9.9"]
    (before,) = net.firewall_rules(net.peer_ipv4(_configs(*three)))
    (after,) = net.firewall_rules(net.peer_ipv4(_configs(*three, "8.8.4.4")))
    (old,), (new,) = (rule["inbounds"][0]["src_cidrs"] for rule in (before, after))
    assert set(new["ipv4s"]) - set(old["ipv4s"]) == {"8.8.4.4/32"}
    new["ipv4s"].remove("8.8.4.4/32")
    assert after == before


def test_peer_ipv4_has_no_peers_for_a_single_node_or_none() -> None:
    """A one-node cluster (rehearsal) and an empty stack have no peers."""
    assert net.peer_ipv4(_configs("8.8.8.8")) == []
    assert net.peer_ipv4(_configs("8.8.8.8", "8.8.8.8")) == []
    assert net.peer_ipv4([]) == []


@pytest.mark.parametrize(
    ("configs", "fragment"),
    [
        ([[{"v4s": [{"ip": None}]}]], "empty or not a string"),
        ([[{"v4s": [{"ip": "  "}]}]], "empty or not a string"),
        ([[{"v4s": [{"ip": 7}]}]], "empty or not a string"),
        ([[{"v4s": [{}]}]], "empty or not a string"),
        ([[{"v4s": [{"ip": "not-an-ip"}]}]], "not an IP address"),
        ([[{"v4s": [{"ip": "2606:4700::1111"}]}]], "not IPv4"),
        ([[{"v4s": [{"ip": "10.0.0.1"}]}]], "not a public host"),
        ([[{"v4s": [{"ip": "0.0.0.0"}]}]], "not a public host"),
        ([[{"v4s": [{"ip": "8.8.8.0/24"}]}]], "not an IP address"),
        ([[{"v4s": []}]], "no public IPv4"),
        ([[]], "no public IPv4"),
        ([[{}]], "no v4s list"),
        ([[{"v4s": "unknown"}]], "no v4s list"),
        (["unknown"], "not a list"),
        ([None], "not a list"),
    ],
)
def test_peer_ipv4_refuses_unusable_addresses(
    configs: list[Any], fragment: str
) -> None:
    """A missing, unknown, private or invalid address raises."""
    with pytest.raises(ValueError, match=fragment):
        net.peer_ipv4(configs)


# ----------------------------------------------------------------- firewall rules


def test_firewall_rules_have_one_udp_rule_and_no_tcp_rule() -> None:
    """The only inbound rule is UDP 51820 from the peer /32 addresses."""
    assert net.firewall_rules(["8.8.8.8", "1.1.1.1"]) == [
        {
            "inbounds": [
                {
                    "protocol": "udp",
                    "dest_ports": ["51820"],
                    "src_cidrs": [{"ipv4s": ["1.1.1.1/32", "8.8.8.8/32"]}],
                    "action": "accept",
                    "status": "active",
                }
            ]
        }
    ]


def test_firewall_rules_are_empty_without_peers() -> None:
    """No peers means no rule, never an open or empty source."""
    assert net.firewall_rules([]) == []


@pytest.mark.parametrize("peer", ["0.0.0.0/0", "", None, "10.0.0.1", "x"])
def test_firewall_rules_refuse_open_or_invalid_peers(peer: object) -> None:
    """Open, empty and non-host peers are refused before the provider."""
    with pytest.raises(ValueError):
        net.firewall_rules([peer])


def test_firewall_instance_ids_are_sorted_numbers() -> None:
    """Instance ids from outputs become de-duplicated integers."""
    assert net.firewall_instance_ids(["203859931", 203850598, "203859931"]) == [
        203850598,
        203859931,
    ]
    assert net.firewall_instance_ids([]) == []


@pytest.mark.parametrize("value", ["", "abc", "12.5", True, None, "-1", "٣"])
def test_firewall_instance_ids_refuse_non_numbers(value: object) -> None:
    """Anything that is not a plain decimal id raises."""
    with pytest.raises(ValueError, match="not a number"):
        net.firewall_instance_ids([value])


# --------------------------------------------------------------------- addresses


@pytest.mark.parametrize("value", ["10.88.0.1", "10.90.0.1", "fd00::1", "x", "", 3])
def test_wireguard_address_refuses_values_outside_the_plan(value: object) -> None:
    """A WireGuard address must be an IPv4 host inside 10.89.0.0/16."""
    with pytest.raises(ValueError, match="WireGuard address"):
        net.wireguard_address(value)


def test_wireguard_address_accepts_the_plan() -> None:
    """Addresses of the plan, rehearsal included, pass."""
    assert net.wireguard_address(" 10.89.1.1 ") == "10.89.1.1"


# ----------------------------------------------------------------------- ruleset


def _golden(
    peers_block: list[str],
    mesh_block: list[str],
    public_rule: list[str],
    mesh: list[str],
) -> str:
    """Return the expected ruleset around the optional peer parts."""
    lines = [
        "table inet vilna_host {}",
        "delete table inet vilna_host",
        "",
        "table inet vilna_host {",
        *peers_block,
        *mesh_block,
        "  chain prerouting {",
        "    type filter hook prerouting priority dstnat - 10; policy accept;",
        '    iifname { "lo", "wg0", "cni0", "flannel.1" } accept',
        *public_rule,
        "    icmpv6 type { nd-router-advert, nd-neighbor-solicit, "
        "nd-neighbor-advert } accept",
        "    ip daddr { 10.42.0.0/16, 10.43.0.0/16 } ct state new drop",
        "    fib daddr type local ct state new drop",
        "  }",
        "  chain input {",
        "    type filter hook input priority filter - 10; policy drop;",
        '    iifname "lo" accept',
        "    ct state established,related accept",
        "    ct state invalid drop",
        '    iifname { "cni0", "flannel.1" } accept',
        '    iifname { "cni0", "flannel.1", "wg0" } ip saddr '
        "{ 10.42.0.0/16, 10.43.0.0/16 } accept",
        *public_rule,
        *mesh,
        "    icmp type { destination-unreachable, time-exceeded, "
        "parameter-problem } accept",
        "    icmpv6 type { destination-unreachable, packet-too-big, time-exceeded, "
        "parameter-problem, nd-router-advert, nd-neighbor-solicit, "
        "nd-neighbor-advert, mld-listener-query, mld-listener-report, "
        "mld2-listener-report } accept",
        "  }",
        "}",
        "",
    ]
    return "\n".join(lines)


def test_ruleset_golden_with_three_peers() -> None:
    """Golden text for a three-node cluster."""
    expected = _golden(
        [
            "  set peers_v4 {",
            "    type ipv4_addr",
            "    elements = { 1.1.1.1, 8.8.8.8, 212.90.121.155 }",
            "  }",
        ],
        [
            "  set wg_peers_v4 {",
            "    type ipv4_addr",
            "    elements = { 10.89.0.1, 10.89.0.2, 10.89.0.3 }",
            "  }",
        ],
        ["    ip saddr @peers_v4 udp dport 51820 accept"],
        [
            '    iifname "wg0" ip saddr @wg_peers_v4 tcp dport '
            "{ 6443, 2379, 2380, 10250 } accept",
            '    iifname "wg0" ip saddr @wg_peers_v4 udp dport 8472 accept',
        ],
    )
    assert net.nftables_ruleset(PUBLIC, WIREGUARD) == expected


def test_ruleset_golden_without_peers() -> None:
    """No peers: no set, no peer rule (an empty set is a syntax error)."""
    assert net.nftables_ruleset([]) == _golden([], [], [], [])


def test_ruleset_safety_properties() -> None:
    """No flush, no SSH, policy drop, k3s ports only on wg0, delete prelude."""
    text = net.nftables_ruleset(PUBLIC, WIREGUARD)
    assert "flush ruleset" not in text
    assert text.startswith("table inet vilna_host {}\ndelete table inet vilna_host\n")
    assert "policy drop" in text
    assert "dport 22" not in text and "22," not in text
    assert "80" not in text.replace("8.8.8.8", "").replace("10.89", "").replace(
        "10.42", ""
    ).replace("10.43", "").replace("2380", "").replace("8472", "").replace(
        "212.90.121.155", ""
    ).replace("10250", "").replace("51820", "")
    for line in text.splitlines():
        if "6443" in line or "2379" in line or "10250" in line or "8472" in line:
            assert 'iifname "wg0"' in line
    assert "@peers_v4 tcp" not in text


def test_ruleset_refuses_bad_addresses() -> None:
    """An address that is not a public host or not in the plan raises."""
    with pytest.raises(ValueError):
        net.nftables_ruleset(["0.0.0.0/0"])
    with pytest.raises(ValueError):
        net.nftables_ruleset(PUBLIC, ["10.0.0.1"])


def test_host_firewall_unit_is_ordered_early_and_never_stops_the_policy() -> None:
    """DefaultDependencies=no, before network-pre, no ExecStop."""
    unit = net.host_firewall_unit()
    assert "DefaultDependencies=no" in unit
    assert "Wants=network-pre.target" in unit
    assert "Before=network-pre.target shutdown.target" in unit
    assert "Type=oneshot" in unit and "RemainAfterExit=yes" in unit
    assert "ExecStop" not in unit
    assert "WantedBy=sysinit.target" in unit
    assert "ExecStart=/usr/sbin/nft -f /etc/vilna/host-firewall.nft" in unit


@pytest.mark.parametrize(
    ("peers", "mesh"), [(PUBLIC, WIREGUARD), ([], [])], ids=["three", "none"]
)
def test_ruleset_passes_nft_check_where_available(
    peers: list[str], mesh: list[str]
) -> None:
    """``nft -c`` accepts the ruleset when an unprivileged user namespace works."""
    if shutil.which("nft") is None or shutil.which("unshare") is None:
        pytest.skip("nft or unshare is not installed")
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "host.nft"
        path.write_text(net.nftables_ruleset(peers, mesh), encoding="utf-8")
        result = subprocess.run(  # noqa: S603
            ["unshare", "-rn", "nft", "-c", "-f", str(path)],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
        )
    if "Operation not permitted" in result.stderr:
        pytest.skip("nft cannot run in this environment")
    assert result.returncode == 0, result.stderr


# ----------------------------------------------------------------- node_network


def _environ(**extra: str) -> dict[str, str]:
    """Return an environment with fake private keys for the three nodes."""
    return {
        "CONTABO_WG_PRIVATE_KEY_MAIN_1": _key(11),
        "CONTABO_WG_PRIVATE_KEY_MAIN_2": _key(12),
        "CONTABO_WG_PRIVATE_KEY_MAIN_3": _key(13),
        **extra,
    }


def test_node_network_returns_files_units_and_interface() -> None:
    """The seam result has the five files, the units, the mask and wg0."""
    result = node_net.node_network("main", "main-2", _environ(), _peers())
    assert result["units"] == ["vilna-host-firewall", "wg-quick@wg0"]
    assert result["mask"] == ["nftables"]
    assert result["interface"] == "wg0"
    files = {item["path"]: item for item in result["files"]}
    assert set(files) == {
        "/etc/wireguard/wg0.conf",
        "/etc/vilna/host-firewall.nft",
        "/etc/systemd/system/vilna-host-firewall.service",
        "/etc/systemd/system/k3s.service.d/10-vilna-host-firewall.conf",
        "/etc/systemd/system/wg-quick@wg0.service.d/10-vilna-host-firewall.conf",
    }
    unit = "vilna-host-firewall.service"
    dropin = f"[Unit]\nRequires={unit}\nAfter={unit}\n"
    for path, item in files.items():
        if ".service.d/" in path:
            assert item["mode"] == "0644"
            assert item["content"] == dropin
    assert files["/etc/wireguard/wg0.conf"]["mode"] == "0600"
    assert files["/etc/vilna/host-firewall.nft"]["mode"] == "0600"
    assert files["/etc/systemd/system/vilna-host-firewall.service"]["mode"] == "0644"
    assert files["/etc/vilna/host-firewall.nft"]["content"] == net.nftables_ruleset(
        PUBLIC, WIREGUARD
    )
    assert (
        files["/etc/systemd/system/vilna-host-firewall.service"]["content"]
        == net.host_firewall_unit()
    )


def test_node_network_renders_wg0_conf_with_one_peer_per_other_node() -> None:
    """The own key is the interface key; the others are peers with /32 routes."""
    result = node_net.node_network("main", "main-1", _environ(), _peers())
    conf = result["files"][0]["content"]
    assert conf == "\n".join(
        [
            "# main/main-1: managed by Pulumi; do not edit",
            "[Interface]",
            "Address = 10.89.0.1/16",
            "ListenPort = 51820",
            f"PrivateKey = {_key(11)}",
            "",
            "# main-2",
            "[Peer]",
            f"PublicKey = {_key(2)}",
            "AllowedIPs = 10.89.0.2/32",
            "Endpoint = 8.8.8.8:51820",
            "PersistentKeepalive = 25",
            "",
            "# main-3",
            "[Peer]",
            f"PublicKey = {_key(3)}",
            "AllowedIPs = 10.89.0.3/32",
            "Endpoint = 1.1.1.1:51820",
            "PersistentKeepalive = 25",
            "",
        ]
    )
    assert _key(12) not in conf and _key(13) not in conf


def test_node_network_for_a_one_node_stack_has_no_peer_and_no_sets() -> None:
    """The rehearsal node gets an interface only and a peer-free ruleset."""
    peers = {
        "rehearsal-1": {
            "publicIpv4": "8.8.4.4",
            "wireguardIp": "10.89.1.1",
            "publicKey": _key(5),
        }
    }
    environ = {"CONTABO_WG_PRIVATE_KEY_REHEARSAL_1": _key(21)}
    result = node_net.node_network("rehearsal", "rehearsal-1", environ, peers)
    assert "[Peer]" not in result["files"][0]["content"]
    assert result["files"][1]["content"] == net.nftables_ruleset([])


def test_private_key_env_name() -> None:
    """The variable is the node name upper-cased with dashes as underscores."""
    assert node_net.private_key_env("main-1") == "CONTABO_WG_PRIVATE_KEY_MAIN_1"


def test_node_network_never_leaks_the_private_key_outside_wg0_conf() -> None:
    """The key appears only in the wg0.conf content."""
    result = node_net.node_network("main", "main-1", _environ(), _peers())
    others = [item["content"] for item in result["files"][1:]]
    assert all(_key(11) not in content for content in others)
    assert _key(11) not in repr({k: v for k, v in result.items() if k != "files"})


@pytest.mark.parametrize("value", [None, ""])
def test_node_network_requires_the_private_key(value: str | None) -> None:
    """A missing or empty key raises and names only the variable."""
    environ = _environ()
    if value is None:
        del environ["CONTABO_WG_PRIVATE_KEY_MAIN_1"]
    else:
        environ["CONTABO_WG_PRIVATE_KEY_MAIN_1"] = value
    with pytest.raises(ValueError, match="CONTABO_WG_PRIVATE_KEY_MAIN_1 is not set"):
        node_net.node_network("main", "main-1", environ, _peers())


@pytest.mark.parametrize(
    "bad", ["not base64 !!", "AAAA", base64.b64encode(bytes(31)).decode("ascii")]
)
def test_node_network_refuses_a_malformed_private_key_without_echoing_it(
    bad: str,
) -> None:
    """A malformed private key raises and the message omits its value."""
    environ = _environ(CONTABO_WG_PRIVATE_KEY_MAIN_1=bad)
    with pytest.raises(ValueError) as error:
        node_net.node_network("main", "main-1", environ, _peers())
    assert bad not in str(error.value)
    assert "CONTABO_WG_PRIVATE_KEY_MAIN_1" in str(error.value)


def test_node_network_refuses_a_non_canonical_key() -> None:
    """A key that decodes to 32 bytes but is not canonical base64 is refused."""
    raw = base64.b64encode(bytes(32)).decode("ascii")
    # Flip a padding-bit position: "AAAA...AAA=" -> "AAAA...AAB=" decodes equally.
    sloppy = raw[:-2] + "B="
    environ = _environ(CONTABO_WG_PRIVATE_KEY_MAIN_1=sloppy)
    with pytest.raises(ValueError, match="32-byte base64"):
        node_net.node_network("main", "main-1", environ, _peers())


def test_node_network_refuses_a_non_string_key() -> None:
    """A non-string public key raises."""
    peers = _peers()
    peers["main-2"]["publicKey"] = 5  # type: ignore[assignment]
    with pytest.raises(ValueError, match="must be a base64 string"):
        node_net.node_network("main", "main-1", _environ(), peers)


def _mutated(node: str, field: str, value: str) -> dict[str, dict[str, str]]:
    """Return the peer table with one field replaced."""
    peers = _peers()
    peers[node][field] = value
    return peers


@pytest.mark.parametrize(
    ("peers", "fragment"),
    [
        (_mutated("main-2", "wireguardIp", "10.90.0.2"), "outside 10.89.0.0/16"),
        (_mutated("main-2", "wireguardIp", "10.89.0.1"), "share the wireguardIp"),
        (_mutated("main-2", "publicIpv4", "212.90.121.155"), "share the publicIpv4"),
        (_mutated("main-2", "publicIpv4", "192.168.1.5"), "not a public host"),
        (_mutated("main-2", "publicKey", "short"), "not valid base64|32-byte"),
        (_mutated("main-2", "publicKey", "!!!!"), "not valid base64"),
    ],
)
def test_node_network_refuses_bad_peer_tables(
    peers: dict[str, dict[str, str]], fragment: str
) -> None:
    """Addresses outside the plan, duplicates and bad public keys raise."""
    with pytest.raises(ValueError, match=fragment):
        node_net.node_network("main", "main-1", _environ(), peers)


def test_node_network_refuses_missing_fields_nodes_and_names() -> None:
    """A missing field, unknown node, bad node name or bad stack raises."""
    peers = _peers()
    del peers["main-3"]["publicKey"]
    with pytest.raises(ValueError, match="is missing"):
        node_net.node_network("main", "main-1", _environ(), peers)
    with pytest.raises(ValueError, match="not part of stack"):
        node_net.node_network("main", "main-9", _environ(), _peers())
    renamed = {"Bad_Name": _peers()["main-1"]}
    with pytest.raises(ValueError, match="node name"):
        node_net.node_network("main", "Bad_Name", _environ(), renamed)
    with pytest.raises(ValueError, match="stack name"):
        node_net.node_network("Bad Stack", "main-1", _environ(), _peers())


def test_prerouting_drops_pod_and_service_destinations_before_the_local_drop() -> None:
    """A same-segment host cannot reach pods or ClusterIPs through eth0."""
    lines = net.nftables_ruleset(PUBLIC, WIREGUARD).splitlines()
    start = lines.index("  chain prerouting {")
    chain = lines[start : lines.index("  }", start)]
    pod_drop = "    ip daddr { 10.42.0.0/16, 10.43.0.0/16 } ct state new drop"
    local_drop = "    fib daddr type local ct state new drop"
    accept = next(i for i, line in enumerate(chain) if "iifname" in line)
    assert accept < chain.index(pod_drop) < chain.index(local_drop)


def test_input_pod_source_accept_is_bound_to_interfaces() -> None:
    """The pod/service source accept names the pod interfaces and wg0."""
    text = net.nftables_ruleset(PUBLIC, WIREGUARD)
    assert "\n    ip saddr { 10.42.0.0/16" not in text
    assert 'iifname { "cni0", "flannel.1", "wg0" } ip saddr {' in text


def test_icmpv6_allow_list_has_mld() -> None:
    """MLD queries and reports are accepted next to neighbour discovery."""
    text = net.nftables_ruleset([])
    for kind in ("mld-listener-query", "mld-listener-report", "mld2-listener-report"):
        assert kind in text


def test_unit_dropin_names_the_unit() -> None:
    """The drop-in requires and orders after the given unit."""
    assert (
        net.unit_dropin("x.service") == "[Unit]\nRequires=x.service\nAfter=x.service\n"
    )


def test_host_firewall_unit_reloads_atomically_and_documents_it() -> None:
    """ExecReload reuses the atomic ruleset; the seam docs say reload."""
    unit = net.host_firewall_unit()
    assert "ExecReload=/usr/sbin/nft -f /etc/vilna/host-firewall.nft" in unit
    assert "systemctl reload vilna-host-firewall" in (
        node_net.node_network.__doc__ or ""
    )
