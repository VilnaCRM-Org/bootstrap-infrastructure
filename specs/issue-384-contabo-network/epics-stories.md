# S1.3 stories

One story, one PR (Pulumi single-writer lane).

| Id | Story | Files | Done when |
| --- | --- | --- | --- |
| S1.3-a | Pure network module and S1.8 seam | `pulumi/clusters/cluster_network.py`, `scripts/contabo_node_network.py`, `tests/unit/test_contabo_network.py` | Firewall rules, nftables ruleset, unit, drop-ins and `node_network` unit-tested at 100 % branch coverage |
| S1.3-b | Stack wiring | `pulumi/clusters/__main__.py`, `Pulumi.main.yaml`, `Pulumi.rehearsal.yaml` | Firewall rules from instance IPs; `firewallAttach` false; no `firewallSourceIpv4` |
| S1.3-c | Guard update | `scripts/contabo_preapply_guard.py`, `scripts/contabo_stack.py`, their tests | No `firewallSourceIpv4` requirement; ports outside the peer set refused |
| S1.3-d | Docs and hand-over | `docs/contabo-provider.md`, PR body, shared note for S1.8 | Admin path, break-glass, lockout analysis, S1.8 consumption documented |
