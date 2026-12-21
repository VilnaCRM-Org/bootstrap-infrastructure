# PRD: attach the Contabo cluster firewall and run the live network checks (#792)

Follow-up of S1.3 (#384, PR #793). Planning output directory:
`specs/issue-792-contabo-firewall-attach/`.

## Problem

`cluster-fw` exists in both stacks with reviewed rules, but stays detached
(`firewallAttach: false`). The provider layer of the network policy is
therefore not in force, and the S1.3 live acceptance checks (port scan,
packet capture, dropped 6443/10250) were never run.

## Facts that shape the change

- Contabo documents a permanent inbound DROP rule and unfiltered outbound
  traffic. It does not document whether replies to outbound connections pass
  (stateful). This is unknown until proven live.
- Attach and detach are Contabo API calls made by Pulumi. A wrong attach
  never needs node access to undo: a reviewed revert plus `up` detaches.
- The host `nftables` policy (input policy drop, k3s ports only on `wg0`)
  is already in force on every reinstalled node, independent of the
  Contabo firewall.
- First boot of a reinstall needs outbound HTTPS and DNS (R2, GitHub,
  Ubuntu archive, k3s release assets) and, for `join`, WireGuard to a
  verified peer.
- `rehearsal` is a one-node stack: its firewall has no accept rule, so an
  attach drops all inbound traffic. `main` accepts only UDP 51820 from the
  three main public `/32` addresses.

## Requirements

- FR-1: `rehearsal` sets `firewallAttach: true` in this PR. It is the canary
  that proves statefulness on a disposable node.
- FR-2: `main` keeps `firewallAttach: false` in this PR. Its attach is a
  later one-line PR after main-1 (init), main-2 and main-3 (join) are
  verified.
- FR-3: the reinstall plan refuses an `up` whose preview attaches or
  re-targets the firewall (RI018) in the same apply as a pending reinstall
  of the same stack.
- FR-4: the reinstall plan refuses an `up` whose preview attaches or
  re-targets the firewall while any configured node of the stack is not
  verified (RI019). Both findings block an `up` even when no node is
  pending, and they show in the preview comment.
- FR-5: a read-only, credential-free network check
  (`scripts/contabo_network_check.py`, `make contabo-network-check`) probes
  the public node addresses from `cluster.nodeCidrs` with TCP connects and
  reports per port `open`, `closed`, `filtered` (timeout only) or `error`
  (any other local failure). Exit 0 only when every probe is `filtered`;
  exit 2 when any probe is `error` and nothing answered.
- FR-6: docs record the order (rehearsal attach now; main attach after the
  joins), the preconditions, the live checks, what each proves, and the
  recovery path.

## Non-functional requirements

- NFR-1: no lockout of first boot. No attach happens in the same apply as a
  reinstall (RI018), and main attaches only after its joins.
- NFR-2: no new credential, no workflow or guard relaxation, no change to
  environment protection. The probe needs no secret.
- NFR-3: 100% line and branch coverage holds; the probe has no network in
  unit tests (injected connector).
- NFR-4: the probe is polite: a fixed small port list, one connect per
  port, a short timeout, at most 8 concurrent connects.

## Live acceptance (from #384 and #792)

| Check | How | When | Proves |
| --- | --- | --- | --- |
| Statefulness, normal traffic | After `/pulumi test up`: rehearsal-1 keeps its Cloudflare tunnel (S38.3) connected and Argo CD keeps syncing from GitHub | Right after the rehearsal attach | Replies to outbound TCP, QUIC/UDP and DNS pass |
| Statefulness, first boot | Rehearsal-1 generation 2 reinstall with the firewall attached; done report `"result": "ok"` | Before the main attach | First boot (R2, GitHub, apt, DNS, NTP) survives the firewall |
| External scan | `make contabo-network-check` from a non-peer host | Baseline now; again after each attach | Nothing answers TCP from a non-peer, including 6443 and 10250 |
| Provider layer | Preview after `up` shows `cluster-fw` `same` with the instance ids | After each attach | The Contabo firewall is attached with the reviewed rules |
| Host layer | `nft list table inet vilna_host` through Cloudflare Access | After each reinstall | nftables drops 6443/10250 from non-peers on its own |
| WireGuard only (R63) | `tcpdump -ni eth0 'host <main-3 public IPv4> and not udp port 51820'` on main-2 during a pod-to-pod request to main-3 captures no packet | After the main joins | Node-to-node traffic is only WireGuard |

UDP 51820 "only from peers" cannot be proven by an outside probe
(WireGuard never answers an unauthenticated packet). It is proven by the
reviewed rule set in the preview and the pre-apply firewall guard.

## Out of scope

Running `up`, approving deployments, reinstalling nodes, the S38.3 tunnel
itself, IPv6 probing (the host table is `inet`; Contabo IPv6 default drop is
not documented, see the risks in architecture.md).
