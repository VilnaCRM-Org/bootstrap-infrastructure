# Brief: issue 389 (S1.8) pinned k3s through cloud-init and idempotent first boot

Issue: VilnaCRM-Org/bootstrap-infrastructure#389 (adopted; title and acceptance
criteria equal `specs/issue-307-k8s-native-platform/epics.md` S1.8).

The four Contabo Cloud VPS 8 NVMe servers (main-1..3, rehearsal-1) were bought
by hand, so cloud-init never ran on them. Owner decision 2026-12-20, option 1:
apply cloud-init by reinstalling each server's OS through the Contabo API with
our user data, driven from reviewed stack config and the PR-comment flow. No
manual SSH install.

Deliver:

1. Pinned k3s (v1.34.13+k3s1) through cloud-init user data that holds no
   secret: secrets encryption, embedded NetworkPolicy controller, etcd
   snapshots to R2, listening on the WireGuard interface.
2. An idempotent first-boot script: Argo CD core, AppProjects and root
   Application through `scripts/platform_tree.py bootstrap`, the GitHub App
   credential and the sealing key, fingerprint check, bootstrap object deletion.
3. A controlled per-node reinstall trigger (generation in stack config, ledger
   in R2) with guards: one main node per apply, init only for a new cluster,
   rehearsal always a one-node cluster, destructive label acknowledgement,
   clear DESTRUCTIVE block in the PR summary. The API never orders a server.
4. A rollout runbook: rehearsal-1 first, then main-1, main-2, main-3, one per
   reviewed PR.

Out of scope: running `/pulumi ... up` (owner), the S1.3 network module, the
S1.4 secrets, S1.5 buckets, S1.9 key custody, the system-upgrade-controller
Plan.

Constraints: AGENTS.md rules (no new bash helpers, 100% coverage, no secrets,
`uv run`, `make` targets), the PR is draft until the final gate, never merged.
