# S1.3 architecture

## Components

- `pulumi/clusters/network.py` (new, pure Python, no Pulumi or provider
  import, unit-tested at 100 % branch coverage):
  - `PEER_TCP_PORTS = ("6443", "2379", "2380", "10250")`,
    `WIREGUARD_UDP_PORT = "51820"`, `POD_CIDR = "10.42.0.0/16"`,
    `SERVICE_CIDR = "10.43.0.0/16"` (k3s defaults).
  - `peer_ipv4(ip_configs)`: public IPv4 host addresses from the instance
    `ip_configs` outputs (mappings with `v4s[].ip`), validated, de-duplicated
    and sorted; raises on a missing, invalid, non-public or open address.
  - `firewall_rules(peers)`: the Contabo block-list rules. With peers: one TCP
    rule for the peer TCP ports and one UDP rule for 51820, each with
    `src_cidr: [{"ipv4": ["<ip>/32", ...]}]`. Without peers: `[]`.
  - `firewall_instance_ids(ids)`: numeric ids for `instance_ids`.
  - `nftables_ruleset(peers)`: the host policy text (table
    `inet vilna_host`, input chain, policy drop).
  - `k3s_network_config()`: `{"flannel-backend": "wireguard-native"}`.
  - `cloud_init_fragment(peers)`: a cloud-init mapping with `packages`
    (`nftables`), `write_files` (`/etc/vilna/host-firewall.nft` mode 0600,
    `/etc/systemd/system/vilna-host-firewall.service`,
    `/etc/rancher/k3s/config.yaml.d/10-network.yaml`) and `runcmd` (reload
    systemd, enable and start the unit). S1.8 merges it into its user data
    and runs it before the k3s install.
- `pulumi/clusters/__main__.py`: builds the firewall rules with
  `pulumi.Output.all(*ip_configs).apply(...)`, sets `instance_ids` only when
  `firewallAttach` is true, keeps `protect`, `retain_on_delete` and the
  resource name `cluster-fw` (in-place update, no replace).
- `scripts/contabo_preapply_guard.py`: drops the `firewallSourceIpv4`
  requirement and the static check built from it; `check_firewall` also
  refuses an inbound rule whose ports are outside the peer set for its
  protocol (any `icmp` rule is refused too).
- Config: `firewallSourceIpv4` removed from both stack files;
  `firewallAttach: false` added to both.

## Host policy (nftables)

```
table inet vilna_host {
  set peers_v4 { type ipv4_addr; elements = { <peers> } }
  chain input {
    type filter hook input priority filter - 10; policy drop;
    iifname "lo" accept
    ct state established,related accept
    ct state invalid drop
    iifname { "cni0", "flannel-wg", "flannel-wg-v6", "flannel.1" } accept
    ip saddr { 10.42.0.0/16, 10.43.0.0/16 } accept
    ip saddr @peers_v4 tcp dport { 6443, 2379, 2380, 10250 } accept
    ip saddr @peers_v4 udp dport 51820 accept
    icmp type { destination-unreachable, time-exceeded, parameter-problem } accept
    icmpv6 type { destination-unreachable, packet-too-big, time-exceeded,
      parameter-problem, nd-router-advert, nd-neighbor-solicit,
      nd-neighbor-advert } accept
  }
}
```

The file starts with `table inet vilna_host {}` and
`delete table inet vilna_host`, so a reload replaces only this table. The
unit is `Type=oneshot`, `RemainAfterExit=yes`, `Before=network-pre.target`,
has no `ExecStop`, and never touches other tables. The forward chain is left
to k3s, kube-proxy and Flannel; NodePorts are blocked by the Contabo layer.

## Decisions

- D1 Peers from instance outputs, not committed addresses: the addresses are
  not in the repository and must follow the real servers. Preview of the
  imported servers resolves them from state; an unknown address fails the
  guard closed.
- D2 Firewall stays detached (`firewallAttach: false`): attaching drops SSH
  for the operator before the Cloudflare Access host tunnel (S38.3) exists.
  Attach after S38.3, with the VNC console as break-glass.
- D3 Ports listed one by one (no `2379-2380` range): range support of the
  provider is not verified.
- D4 Etcd, supervisor and kubelet use the node addresses with mutual TLS,
  restricted to peers by both layers; Flannel `wireguard-native` encrypts pod
  traffic (R63), which matches FR-3 and ADR-41.
- D5 Rehearsal has no inbound rule: it is a one-node cluster that needs no
  inbound port (FR-3).

## Lockout analysis

| Change | Effect on live servers | Lockout risk |
| --- | --- | --- |
| Firewall rules replaced | In-place update of a detached firewall | None |
| `firewallAttach` stays false | No instance is filtered | None |
| nftables fragment | Loaded only after an S1.8 reinstall | After reinstall: no SSH; admin via Cloudflare Access (S38.3) or VNC |
| Future `firewallAttach: true` | All inbound except peer ports dropped | SSH from the internet stops; needs S38.3 or VNC |

## Validation

`make test-unit` (coverage of `pulumi/*` and `scripts/*` at 100 %),
`make test-ty`, `make lint`-family targets touched by the PR, and the
`contabo_preapply_guard.py firewall` check on the committed stack files.

## Gate revision 1 (Opus gate REVISE, 2026-12-21) — binding, overrides above

1. Published ports: add chain `prerouting` in `inet vilna_host`
   (`type filter hook prerouting priority dstnat - 10; policy accept;`) that
   accepts `iifname { lo, cni0, flannel-wg, flannel-wg-v6, flannel.1 }`,
   accepts the peer port rules from `@peers_v4`, and drops
   `fib daddr type local ct state new`. This closes NodePorts, hostPorts and
   ServiceLB (svclb 80/443) on the host layer while the Contabo firewall is
   detached.
2. Unit: `DefaultDependencies=no`, `Wants=network-pre.target`,
   `Before=network-pre.target shutdown.target`, `Type=oneshot`,
   `RemainAfterExit=yes`, no `ExecStop`. `runcmd` first masks the distro
   `nftables.service` (its config starts with `flush ruleset`), then
   `daemon-reload`, `enable --now vilna-host-firewall.service`.
3. No peers (rehearsal): render no `peers_v4` set and no peer rules (an empty
   `elements = { }` is an nft syntax error). Golden tests for 0 and 3 peers;
   `nft -c -f` check where available.
4. Guard fails closed: refuse non-list or unknown (string sentinel) `rules`,
   `inbound`/`inbounds`, `src_cidr`/`srcCidrs`, `dest_ports`/`destPorts`;
   refuse a missing or empty port list (all ports on Contabo); accept
   `ipv4`/`ipv4s`; refuse any source that is not a single /32 host; refuse
   ports outside the peer set and any protocol other than tcp/udp.
5. `firewall --stack-config` stays as a CLI mode (workflow line 615 is
   unchanged) but now validates that `firewallAttach`, when present, is a
   boolean and that `firewallSourceIpv4` is absent. `firewall_spec` and
   `source_ipv4` are removed; `contabo_stack.py run_checks` uses the new
   static check. Docs lines describing `firewallSourceIpv4` are updated; a
   grep for `firewallSourceIpv4` outside `specs/` returns only the guard's
   refusal of the legacy key and its test.
6. Provider behaviour (rehearsal `rules: []` update; `ip_configs` read from
   output objects) is verified by `/pulumi test preview` and
   `/pulumi prod preview` PR comments (preview only, never `up`). The
   program reads `ip_configs` with a helper that accepts both mappings and
   attribute objects.
7. The PR body says "Refs #384" (not Closes). A follow-up issue tracks the
   attach, the port scan, the packet capture and the check whether the
   Contabo firewall is stateful (replies to outbound cloudflared, apt, DNS,
   NTP, ICMP path MTU) before `firewallAttach: true`. The docs runbook
   section names that check as a precondition of attaching.
Note for monitoring: hostNetwork exporters (9100, 10249) scraped across
nodes are dropped by both layers; scrape through pods or add peer ports in a
reviewed change.

## Revision 2 (seam with S1.8, 2026-12-21) — binding, overrides everything above

Reason: the coordinator's brief requires "k3s/etcd ports only over
WireGuard", and S1.8 (#389) builds k3s on a WireGuard mesh `wg0` with
`flannel-iface: wg0` and `flannel-backend: vxlan`. This is stricter than
Flannel `wireguard-native` (etcd, supervisor and kubelet traffic is also
inside WireGuard, and no TCP port is open on the public address). It amends
the FR-3/ADR-41 wording "Flannel wireguard-native"; R63 is still met (all
node-to-node traffic, pod traffic included, is inside WireGuard).

- Address plan (owned by S1.8, non-secret, per-node stack key
  `wireguardIp` inside `10.89.0.0/16`): main-1 10.89.0.1, main-2 10.89.0.2,
  main-3 10.89.0.3, rehearsal-1 10.89.1.1. Interface `wg0`, listen port UDP
  51820.
- Contabo firewall (`main`): one inbound rule, UDP 51820 from the peers'
  public /32 addresses. No TCP rule. `rehearsal`: no rule. The guard allows
  only `udp` port `51820`.
- Host nftables (`inet vilna_host`, own unit `vilna-host-firewall.service`,
  distro `nftables.service` masked): input policy drop; accept lo,
  established/related, `cni0`, `flannel.1`, pod and service CIDRs, UDP 51820
  from the public peers, and on `iifname "wg0"` from the peer WireGuard
  addresses: TCP 6443, 2379, 2380, 10250 and UDP 8472 (VXLAN); ICMP/ICMPv6
  for PMTU and ND. The prerouting chain of revision 1 stays (accept lo, wg0,
  cni0, flannel.1 and the peer UDP 51820; drop other new connections to
  local addresses).
- `pulumi/clusters/network.py` is renamed `pulumi/clusters/cluster_network.py`
  (no generic module name on `sys.path`). It keeps the pure firewall-rule,
  peer, ruleset and unit renderers.
- New `scripts/contabo_node_network.py` (the S1.8 seam):
  `node_network(stack: str, node: str, environ: Mapping[str, str], peers: Mapping[str, Mapping[str, str]]) -> dict`
  where `peers` maps every node name of the stack (including `node`) to
  `{"publicIpv4": ..., "wireguardIp": ..., "publicKey": ...}`. It returns
  `{"files": [{"path", "mode", "content"}], "units": ["vilna-host-firewall", "wg-quick@wg0"], "mask": ["nftables"], "interface": "wg0"}`.
  Files: `/etc/wireguard/wg0.conf` (0600; `PrivateKey` from
  `environ["CONTABO_WG_PRIVATE_KEY_<NODE>"]`, node upper-cased with `-` to
  `_`; one `[Peer]` per other node with `AllowedIPs = <wireguardIp>/32`,
  `Endpoint = <publicIpv4>:51820`, `PersistentKeepalive = 25`),
  `/etc/vilna/host-firewall.nft` (0600),
  `/etc/systemd/system/vilna-host-firewall.service` (0644). It never logs or
  returns the key outside `files`. A missing key, an address outside the
  plan, a duplicate address or a malformed public key raises `ValueError`.
  Public keys are non-secret; private keys come only from `environ`
  (GitHub environment secrets, created in S1.4 or by the operator).
- k3s settings (node-ip, flannel-iface, flannel-backend) stay in S1.8.

Revision 2 addendum (security and code review): the seam also returns the
`k3s.service.d` and `wg-quick@wg0.service.d` drop-ins (`Requires=` and
`After=vilna-host-firewall.service`), and the unit has `ExecReload`; the
policy is changed with `systemctl reload`, never `restart`.
