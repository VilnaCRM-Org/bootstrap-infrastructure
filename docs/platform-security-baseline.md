# Platform security baseline

The baseline of the k3s platform (S36.35): the threats, the controls and the checklist for
a new add-on. [Security Baseline](security-baseline.md) covers the repository and its CI.

## Threat model

| Threat | Main controls |
| --- | --- |
| A changed Action, image, chart or tool brings foreign code | SB-001, SB-002, SB-003, SB-014, SB-015 |
| A secret gets out, or an old one still works | SB-004, SB-005 |
| A plan deletes, replaces or opens a server | SB-006 |
| An add-on may do more than it needs | SB-007, SB-008, SB-010 |
| A manifest edit deletes data | SB-009 |
| A tenant reaches another tenant | SB-003, SB-011 |
| Somebody outside reaches the API of a cluster or starts a workflow | SB-012, SB-013 |

## Controls

[`docs/registers/security-controls.json`](registers/security-controls.json) lists each
control with its evidence: a file, and a text that the file must contain. CI fails when the
evidence is gone. It proves that the check still exists, not that the check is right.

A control is never deleted. To drop one, set its `status` to `retired` and add `adr`, a
link such as `specs/issue-307-k8s-native-platform/architecture.md#ADR-47`. The job `Cost
delta and controls` compares the list with the base branch, so a missing entry fails.

## Checklist for a new add-on

The pull request template holds the short form.

1. **Pins.** Chart and images by digest in `platform/versions.yaml`
   ([Platform versions](platform-versions.md)).
2. **Owner.** A line in [`owners.json`](registers/owners.json).
3. **RBAC.** Prefer a Role to a ClusterRole, and `resourceNames` for a Secret. Pin it in
   `platform/rbac/`, add the add-on to `RBAC_PINNED` in `scripts/platform_tree.py`, and give a reason where a gate asks for one
   ([Platform guardrails](platform-guardrails.md)).
4. **Pods.** No root, no privileges, no host access, a read-only root file system where the
   image allows it, requests and limits.
5. **Network.** Deny by default. Allow only the traffic that it needs.
6. **Data.** `Prune=false,Delete=false`, a backup and a tested restore.
7. **Secrets.** Only as SealedSecrets, with a line in `clusterOnly` and a date in
   [`secret-rotation.json`](registers/secret-rotation.json).
8. **Admission.** Check it against the [admission policies](admission-policies.md).
