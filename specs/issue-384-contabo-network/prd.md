# S1.3 Contabo firewall, nftables, WireGuard and admin access: brief and PRD

Issue: VilnaCRM-Org/bootstrap-infrastructure#384. Epic E1 (#313). Plan:
`specs/issue-307-k8s-native-platform/epics.md` story S1.3. Traces FR-3,
NFR-13, NFR-16, risk R63 and R32.

## Research (facts from the repository and the generated SDK)

- `pulumi/clusters/__main__.py` (PR #791) declares one `cluster-fw` per stack
  with a single inbound TCP rule for ports 22 and 6443 from
  `firewallSourceIpv4` (`212.90.121.155/32`, the address of main-1 itself).
  The firewall is not attached to any instance, so it filters nothing today.
- The bridged provider `contabo/contabo` 0.1.44 `Firewall` has `rules`
  (inbound only; `action` is only `accept`; protocols `tcp`, `udp`, `icmp`),
  `status` and `instance_ids` (a list of numbers). An attached Contabo
  firewall drops every inbound packet that no rule accepts.
- `contabo.Instance.ip_configs[0].v4s[0].ip` is the public IPv4 address of a
  node. The node addresses are not in the repository; the stack reads them
  from the instance outputs.
- The pre-apply guard `scripts/contabo_preapply_guard.py` requires the
  `firewallSourceIpv4` key, checks it statically and checks every firewall
  rule of the preview JSON (no empty or open source).
- k3s with Flannel `wireguard-native` uses UDP 51820 (IPv4) between nodes.
  The supervisor and the kube API use TCP 6443, embedded etcd TCP 2379 and
  2380, and the kubelet TCP 10250. Flannel `wireguard-native` encrypts pod
  traffic only; etcd peer traffic, the supervisor and the kubelet use mutual
  TLS on the node addresses.
- S38.3 builds the Cloudflare Tunnel, the Access applications and the host
  `cloudflared`. S1.8 assembles the cloud-init user data, installs k3s and
  owns the reinstall mechanism.

## Problem

The cluster must have no administrative network surface (FR-3, NFR-13), and
node-to-node pod traffic over the public addresses must be encrypted (R63).

## Functional requirements

- FR-384-1: The firewall of the `main` stack accepts only TCP 6443, 2379,
  2380 and 10250 and UDP 51820, and only from the public IPv4 addresses of
  the declared main nodes. No rule accepts SSH (22), HTTP (80), HTTPS (443)
  or any other port. The `rehearsal` stack (a one-node cluster) has no
  inbound rule.
- FR-384-2: The peer list is derived from the instances of the same stack.
  An empty, invalid, non-host or open source is refused before the provider
  is called.
- FR-384-3: Attaching the firewall to the instances is controlled by the
  committed boolean config `firewallAttach` (default `false`). This PR
  commits `false` for both stacks. Attaching is a reviewed one-line change
  after the admin path through Cloudflare Access works (S38.3).
- FR-384-4: A host `nftables` policy, rendered from the same peer list and
  port set, drops every inbound packet on the host except loopback,
  established and related traffic, the ICMP and ICMPv6 messages needed for
  path MTU and neighbour discovery, traffic from the pod and service
  networks and the Flannel interfaces, and the peer ports from the peers. It
  has no SSH rule. It lives in its own table `inet vilna_host`, never runs
  `flush ruleset` and is loaded by its own oneshot unit, so it cannot remove
  the k3s, kube-proxy or Flannel tables.
- FR-384-5: The k3s network settings fragment sets
  `flannel-backend: wireguard-native`.
- FR-384-6: The nftables and k3s pieces are exposed as cloud-init fragments
  from a module that S1.8 imports. This PR does not change `userData`
  (in `ignoreChanges`) and does not reinstall a server.
- FR-384-7: The pre-apply guard refuses a firewall rule that accepts a port
  outside the S1.3 peer set, and no longer requires `firewallSourceIpv4`.
- FR-384-8: The admin path (Cloudflare Access over the host tunnel, S38.3)
  and the break-glass (Contabo VNC console) are documented with the lockout
  analysis.

## Non-functional requirements

- NFR-384-1: 100 % line and branch coverage of the new module and the
  changed guard code (`AGENTS.md` rule 15).
- NFR-384-2: No secret value is read, written or committed. No live apply
  runs from this session; applies go only through `/pulumi ... up`.
- NFR-384-3: No change locks the operator out: the firewall stays detached
  and no host policy is loaded until S1.8 reinstalls a node.
- NFR-384-4: The firewall keeps `protect` and `retain_on_delete`; the rule
  change is an in-place update, never a replace.

## Acceptance mapping

| Story AC | Delivered here | Proven by | Remaining live step |
| --- | --- | --- | --- |
| No application port answers on the four addresses | FR-384-1, FR-384-4, FR-384-7 | Unit tests of the rules and the guard | Port scan after `firewallAttach: true` and the S1.8 reinstall |
| No clear-text pod traffic between nodes (R63) | FR-384-5 | Unit test of the k3s fragment | Packet capture after S1.8 builds the cluster |
| 6443 and 10250 from another address are dropped by both layers | FR-384-1, FR-384-3, FR-384-4 | Unit tests of rules and ruleset | Connection test after attach and reinstall |

## Out of scope

Cloudflare Tunnel and Access resources (S38.3), cloud-init assembly, k3s
install and reinstall (S1.8), namespace NetworkPolicies (E4).

## Amendment (Revision 2, 2026-12-21)

FR-384-1 now reads: the `main` firewall accepts only UDP 51820 from the
peers' public /32 addresses; the k3s ports are reachable only inside the
WireGuard mesh `wg0`. FR-384-5 is replaced: S1.8 runs k3s over `wg0` with
`flannel-backend: vxlan`, so all node-to-node traffic is encrypted (R63).
FR-384-6 is delivered as `scripts/contabo_node_network.py` (see
`architecture.md`, "Revision 2"). The WireGuard private keys are GitHub
environment secrets read only from the environment.
