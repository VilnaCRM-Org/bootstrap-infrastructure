# Brief: S38.1 Contabo hosting stack (replaces the spike design)

Issue: VilnaCRM-Org/bootstrap-infrastructure#749 (S38.1, epic E38/#367, FR-104). Owner direction of 2026-12-17 replaces the earlier "order, test and cancel" spike: ordering servers only to test and cancel them wastes money because Contabo bills by the month. PR #782 becomes the real, permanent Contabo stack.

## Goal

A Pulumi (Python) project `pulumi/clusters` with the bridged `contabo/contabo` provider, pinned exactly at 0.1.44, that declares the servers the platform keeps. The approved product is Cloud VPS 8 NVMe, at most 4 servers in total: the `main` stack has three EU nodes (k3s, embedded etcd) and the `rehearsal` stack has one node in a second region (strategy ADR-41, ADR-42, ADR-45; `specs/issue-307-k8s-native-platform/architecture.md`). The benchmark VPS that the owner already ordered (212.90.121.155, found read-only through the Contabo API) is imported into the `main` stack as its first node, not bought again.

## Scope

1. `pulumi/clusters/` (Pulumi.yaml with the exact provider pin in `packages:`, `__main__.py`, per-stack config examples). Instances use `protect=True`, `retain_on_delete=True` and `ignore_changes` on `userData` and `imageId`. The import id comes from stack config. Firewall resource with a non-empty source CIDR.
2. Pre-apply guards in `scripts/contabo_preapply_guard.py` (kept and reduced): empty firewall `src_cidr` (the provider panics), `product_id` drift (the provider silently ignores it), any `delete` or `replace` of a protected type, `ignoreChanges` on `userData` and `imageId`, the node cap of 4, and the pin guard that forces `docs/spikes/contabo-provider.md` (renamed `docs/contabo-provider.md`) to be re-read and re-signed when the provider version moves.
3. `scripts/contabo_stack.py`: read-only Contabo API client (list instances and firewalls, never create, cancel, delete or reinstall) plus preview analysis helpers for the workflow.
4. Apply through PR comments, as in the former flow (`pulumi/user-service-infrastructure/.github/workflows/pulumi-pr-commands.yml`, AGENTS.md): `/pulumi test preview` and `/pulumi prod preview` run a preview of the exact PR head SHA; `/pulumi test up` and `/pulumi prod up` wait for @Kravalg in the protected `test` or `prod` environment and then apply that previewed plan only. Main-only manual dispatch is gone.
5. Durable Pulumi state. Strategy ADR-49 chose Pulumi Cloud Free under the owner's personal account. The coordinating owner proposes Contabo Object Storage (S3 compatible) as the backend. This is an open owner decision; the PR states both, creates no live storage, and the workflow refuses to run `up` while no backend is configured.
6. No server is ever cancelled, destroyed or reinstalled by this code. The destroy, cancel-reversal and reinstall scenarios, the spike workflow, the spike runner and the always-cancel cleanup are removed.
7. Provider facts P1 to P5 (empty CIDR panic, ignored `product_id`, 422 on destroy, `userData`/`imageId` replace or reinstall, no uncancel) are verified by preview or non-destructive checks against the kept servers, or recorded as documented behaviour with a guard. Nothing is verified by destroying a server.

## Out of scope

`platform/`, `renovate.json`, `tests/k3d/edge-spike/`, any AWS resource, Cloudflare, R2 buckets, k3s installation, Contabo Object Storage creation, and any order. No server is ordered until the owner approves an apply on the PR. Never merge.

## Constraints

AGENTS.md: `uv run`, Make targets, no new bash helpers, 100 percent branch coverage on `scripts/*`, no secrets printed, actions pinned to full SHAs, the reusable dispatch guard pattern for any `workflow_dispatch`. Organization secrets `CONTABO_*` stay organization-level for this repository (owner decision 2026-12-17); jobs use `environment: test` or `prod` only as the approval and branch gate.

Docs: `docs/github-actions-secrets.md` lists the required `test` and `prod` environment settings (reviewer @Kravalg only, prevent self-review on, admin bypass off) and drops the "branch gate" wording, because `issue_comment` runs always use the default branch ref.
