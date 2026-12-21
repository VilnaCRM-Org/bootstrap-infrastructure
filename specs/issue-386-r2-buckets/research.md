# Research: S1.5 R2 buckets and protection (issue 386)

Date: 2026-12-21 (Asia/Tbilisi). Base: `origin/main` at `50a2a61`.

## Sources read

- Issue 386 and `specs/issue-307-k8s-native-platform/epics.md` (E1, S1.5,
  S1.4, the M-WEB wave order).
- PRD of issue 307: FR-4, FR-84, FR-108, NFR-10, NFR-34, NFR-35.
- Architecture of issue 307: the Cloudflare row of the platform table
  (bucket list), ADR-44 (backups on R2, tokens per cluster and purpose, bucket
  lock), ADR-47 (greenfield), ADR-49 (state export to `pulumi-state-backup`).
- PR 794 (S1.8), branch `claude/389-k3s-cloud-init-4d0901`:
  `docs/k3s-node-bootstrap.md`, `pulumi/clusters/Pulumi.{main,rehearsal}.yaml`,
  `scripts/contabo_reinstall.py`.
- `pulumi/state-backend/` (owner-run bootstrap stack, issue 749) and
  `docs/state-backend.md`.
- `pulumi/clusters/__main__.py`, `scripts/contabo_preapply_guard.py`,
  `.github/workflows/contabo-pulumi.yml`.
- `pulumi-cloudflare==6.15.0` Python SDK (`R2Bucket`, `R2BucketLifecycle`,
  `R2BucketLock`, `AccountToken`), read from an installed copy.

## Findings

1. **Bucket set (FR-108, architecture table).** Main stack: `backups-etcd`,
   `backups-pg`, `log-archive` (locked), `backups-copy-locked` (locked, 30 d),
   `pulumi-state-backup`, `key-escrow` (locked). Rehearsal stack:
   `backups-etcd-rehearsal`, `backups-pg-rehearsal`.
2. **What PR 794 needs.** Only the etcd buckets named by `etcdS3Bucket`
   (`backups-etcd`, `backups-etcd-rehearsal`), created **without** the EU
   jurisdiction, because k3s uses the default endpoint
   `<account>.r2.cloudflarestorage.com`. The per-node bootstrap objects
   (`contabo-bootstrap/<stack>/<node>/<nonce>.json`), their done reports
   (`<nonce>.done.json`, same prefix) and the reinstall ledger
   (`contabo-reinstall/<stack>.json`) live in the existing state bucket
   `vilnacrm-pulumi-state`. No new bucket is needed for them.
3. **Credentials PR 794 reads.** `K3S_ETCD_S3_ACCESS_KEY_ID` and
   `K3S_ETCD_S3_SECRET_ACCESS_KEY` as environment secrets of `contabo-test`
   and `contabo-prod`. Today neither environment has any secret (metadata
   check, `gh secret list --env`).
4. **Lifecycle.** FR-108: retention is set by k3s (14 d) and the pg plugin; the
   R2 lifecycle rule only aborts incomplete multipart uploads. PR 794 suggests
   an expiry rule on `contabo-bootstrap/` of the state bucket, but the done
   reports share that prefix and RI016 reads them later, and R2 lifecycle
   conditions are prefix-only. An expiry there would delete evidence. Resolved
   with the S1.8 session on 2026-12-21: bootstrap objects move to
   `contabo-bootstrap-objects/`, which gets a 1-day expiry here.
5. **Locks.** FR-84/NFR-34: access and WAF logs 365 d, audit logs 400 d.
   NFR-35: `backups-copy-locked` 30 d. `key-escrow`: locked, no period given.
   `R2BucketLock` rule condition types: `Age`, `Date`, `Indefinite`.
6. **Policy gate.** There is no CrossGuard pack for `contabo-clusters`; the
   S38.1 design uses `scripts/contabo_preapply_guard.py check-preview` as the
   policy gate of the `/pulumi` flow. It refuses destructive ops only for the
   protected Contabo kinds, and its type allowlist refuses any Cloudflare
   create today.
7. **CI credentials.** The `/pulumi` workflow has only the Contabo API
   credentials and the R2 S3 keys of the state bucket (object read/write on one
   bucket). Nothing in CI can create a bucket. The only IaC root of trust for a
   Cloudflare token is the owner-run `pulumi/state-backend` stack, which
   already mints the state-bucket token and writes GitHub org secrets.
   `preview-run` has no GitHub environment; `apply-plan` and `apply-run` run
   in `contabo-<env>`.
8. **Zones.** No Cloudflare zone is in IaC yet (DNS moved by CLI, S39.3). The
   "zones carry protect" part of the S1.5 AC can only be enforced as a guard
   rule now.

## Open facts (verified at the first owner preview)

- Permission group names `Workers R2 Storage Read` and `Workers R2 Storage
  Write` (account level). The program looks them up by name and refuses on a
  mismatch, as the existing state-backend program does.
- Token resource key of a default-jurisdiction bucket:
  `com.cloudflare.edge.r2.bucket.<account>_default_<bucket>`.
