# Architecture: firewall attach order and checks (#792)

## Decision: attach order

1. `rehearsal` attaches first (this PR, `/pulumi test up`). Preconditions:
   rehearsal-1 is verified (RI019 enforces), the S38.3 tunnel reaches it,
   the VNC console works.
2. `main` rollout continues detached: main-1 init, then main-2 and main-3
   join over WireGuard. Each join is its own apply (existing rule).
3. Rehearsal-1 generation 2 reinstall under the attached firewall. A done
   report `ok` proves first boot survives the firewall.
4. `main` attaches in a separate one-line PR, after all three main nodes are
   verified (RI019 enforces) and step 3 passed.

Why after the joins, not before:

- A join's first boot needs outbound HTTPS and DNS and WireGuard to the init
  peer. Statefulness is undocumented. Attaching first would add an unproven
  failure mode to the most fragile step; a failed join costs a generation
  bump and an etcd member cleanup (RI017).
- During the joins the host `nftables` policy already drops every public
  port except UDP 51820 from peers, so delaying the provider layer by a few
  applies adds little exposure.
- The S38.3 precondition (tunnel on every node) is met only after each
  node's reinstall.
- One change per apply keeps a failure attributable.

## RI018 and RI019 (scripts/contabo_reinstall.py)

`attach_change(preview)`: true when a non-delete `Firewall` step of the
redacted preview (`create` or `update` only; `same` never counts) has a
non-empty `instanceIds`/`instance_ids` input that differs from the old value
(absent or empty old value counts as different). A non-list value, such as an
unknown, counts as an unknown id, so the check fails closed.

- RI018 (node ""): `attach_change` and any pending reinstall in the stack.
- RI019 (per node): `attach_change` and a configured node of the stack that
  is not verified (ledger `accepted` plus an `ok` done report).

`blocking(plan)` becomes: any RI018/RI019 finding, or (pending and any
finding). Existing behaviour for every other finding is unchanged. A preview
only reports; an `up` refuses through the existing exit-1 path of `plan`,
so no workflow change is needed. The plan hash still binds the apply.

## Network check (scripts/contabo_network_check.py)

- Input: `platform/tenancy/values.yaml` `cluster.nodeCidrs` (RI012 keeps it
  equal to the live `/32` set), or repeated `--address`.
- Ports: 22, 80, 443, 2379, 2380, 6443, 9100, 10249, 10250.
- Result per probe: `open` (connected), `closed` (refused/reset),
  `filtered` (timeout only), `error` (any other `OSError`, inconclusive). Output: one line per address and a
  JSON report with `--output`.
- Exit 0 when all are `filtered`; 1 when any port answered; 2 on input
  error or when an `error` probe leaves the result inconclusive.

## Risks

| Risk | Mitigation |
| --- | --- |
| Contabo firewall is stateless | Canary on rehearsal; recovery is a reviewed revert plus `/pulumi test up`, through the Contabo API, no node access needed |
| Main attached before joins by mistake | RI019 refuses while a main node is unverified |
| Attach in the same apply as a reinstall | RI018 |
| IPv6 default not documented | Host table is `inet` (drops v6 too); owner checks the v6 path in the panel; probe v4 only |
| Main firewall rules stale after an address change | Rules derive from instance outputs; preview shows them |
