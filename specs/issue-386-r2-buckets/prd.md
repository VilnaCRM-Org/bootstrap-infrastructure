# PRD: S1.5 R2 buckets and protection (issue 386)

Traces: FR-4, FR-1, NFR-10 (issue 386); FR-108, FR-84, NFR-34, NFR-35 (bucket
layout, locks); PR 794 prerequisite 3 (etcd buckets) and the etcd keys of its
prerequisite 2.

## Functional requirements

- **FR-1 (buckets).** The `contabo-clusters` program declares, per stack:
  - `main` (backend stack `prod`): `backups-etcd`, `backups-pg`,
    `log-archive`, `backups-copy-locked`, `pulumi-state-backup`,
    `key-escrow`.
  - `rehearsal` (backend stack `test`): `backups-etcd-rehearsal`,
    `backups-pg-rehearsal`.
  Every bucket uses the default jurisdiction (k3s etcd-s3 uses the default
  endpoint, PR 794) and the location hint `weur`.
- **FR-2 (protection).** Every bucket, lifecycle and lock resource carries
  `protect=True` and `retainOnDelete=True`.
- **FR-3 (lifecycle).** Every bucket has exactly one lifecycle rule: abort
  incomplete multipart uploads after 7 days, prefix `""`. No expiry rule
  (FR-108: retention belongs to k3s and the pg plugin).
- **FR-4 (locks).** Bucket lock rules, whole bucket:
  `backups-copy-locked` Age 30 days (NFR-35); `log-archive` Age 400 days
  (covers 365 d access/WAF and 400 d audit, FR-84/NFR-34); `key-escrow`
  Indefinite. No other bucket has a lock. The lock rule leaves `prefix` unset
  (whole bucket), so the API echo cannot produce a perpetual diff.
- **FR-5 (policy gate).** `contabo_preapply_guard.py check-preview` (the
  policy gate of the `/pulumi` flow, run on every preview and before every
  apply):
  - allows creates and updates of the Cloudflare types `R2Bucket`,
    `R2BucketLifecycle` and `R2BucketLock`;
  - refuses `delete`, `replace`, `create-replacement`, `delete-replaced`,
    `import-replacement`, `discard`, `discard-replaced` of those types and of
    `cloudflare:index/zone:Zone`;
  - refuses any `update` of an `R2BucketLock` (weakening a lock needs a
    reviewed guard change);
  - refuses a create or update of a bucket, lifecycle, lock or zone whose
    `newState` lacks `protect: true` or `retainOnDelete: true`;
  - refuses a create or update of an `R2BucketLifecycle` in the clusters
    stack whose inputs carry any delete-objects transition (FR-3);
  - keeps refusing every other Cloudflare type (allowlist).
- **FR-6 (CI credentials).** The owner-run `state-backend` program mints:
  - `contabo-clusters-r2-read`: account-owned token, permission group
    `Workers R2 Storage Read`, account resource; stored as the organization
    secret `CLOUDFLARE_R2_READ_TOKEN` (visibility `selected`, only this
    repository). Used by `preview-run`.
  - `contabo-clusters-r2-admin`: account-owned token, `Workers R2 Storage
    Write`, account resource; stored as the environment secret
    `CLOUDFLARE_R2_ADMIN_TOKEN` of `contabo-test` and `contabo-prod`. Used only
    by the `up --plan` step of `apply-run`.
- **FR-7 (etcd keys).** The `state-backend` program mints one token per
  cluster, `Workers R2 Storage Bucket Item Read` and `Write` on exactly one
  bucket (`backups-etcd` for main, `backups-etcd-rehearsal` for rehearsal,
  default-jurisdiction resource key). It writes the derived S3 keys (id = token
  id, secret = SHA-256 of the value) as the environment secrets
  `K3S_ETCD_S3_ACCESS_KEY_ID` and `K3S_ETCD_S3_SECRET_ACCESS_KEY`:
  main into `contabo-prod`, rehearsal into `contabo-test`.
- **FR-8 (workflow).** `contabo-pulumi.yml`:
  - `CLOUDFLARE_API_TOKEN` comes from `CLOUDFLARE_R2_READ_TOKEN` on the
    Pulumi steps of `preview-run` and `apply-plan`, and from
    `CLOUDFLARE_R2_ADMIN_TOKEN` only on the Pulumi `up --plan` step of
    `apply-run`. No other job or step gets a Cloudflare token. The program
    never passes `api_token` to the provider, so the token is not in state or
    in the plan digest.
  - The one environment gate per up (owner decision 2026-12-20) moves from
    `apply-plan` to `apply-run`: `apply-run` declares
    `environment: contabo-<env>` (environment secrets are visible only to a
    job that declares the environment), and `apply-plan` no longer does. The
    "Verify environment protection" step moves with it. The approver now
    approves after the saved plan and the guard, right before `up --plan`.
  - `CLOUDFLARE_API_TOKEN` joins `PREVIEW_SCRUB_ENV` in
    `scripts/contabo_stack.py`, so `redact-preview` scrubs it.
- **FR-11 (bootstrap-object expiry).** The `state-backend` program adds one
  `R2BucketLifecycle` to the state bucket `vilnacrm-pulumi-state` (jurisdiction
  `eu`), `protect=True`, `retainOnDelete=True`: rule `abort-multipart` (prefix `""`, 7 days) and rule
  `expire-bootstrap-objects` (prefix `contabo-bootstrap-objects/`, delete after
  1 day). Nothing else expires; done reports under `contabo-bootstrap/` and the
  ledger under `contabo-reinstall/` are kept (agreed with S1.8, PR 794).
- **FR-9 (no P0-only token).** No token exists for the superseded S0.4; the
  token set of the `state-backend` program equals the four tokens above plus
  the existing state-bucket token.
- **FR-10 (docs).** `docs/r2-buckets.md` (new) is the runbook: layout, locks,
  tokens, the owner order of operations, verification. `docs/state-backend.md`
  lists the new tokens and secrets.

## Non-functional requirements

- **NFR-1.** No secret value in the repository, logs or plan artifacts; token
  values and derived keys are Pulumi secret outputs or GitHub secrets only.
- **NFR-2.** Least privilege: object keys are scoped to one bucket; the admin
  token exists only in protected environments.
- **NFR-3.** `make test-coverage` stays at 100% for the covered modules; the
  structural, unit and workflow-contract suites run without credentials.
- **NFR-4.** Additive change: no existing resource is replaced or deleted in
  either program's preview.

## Acceptance (from issue 386)

- AC1: every bucket (and server) carries `protect` and `retainOnDelete` —
  program test plus guard rule.
- AC2: a preview that replaces a protected resource fails the guard — forced
  replace fixture test for bucket, lock, lifecycle and zone.
- AC4 (idempotence): after the first `/pulumi test up`, a second
  `/pulumi test preview` shows every R2 step as `same` before any
  `/pulumi prod up`; a drift fix needs a reviewed program or guard change.
- AC5 (ordering): the secret-presence check (names only) passes before the
  first `/pulumi` preview that carries Cloudflare resources.
- AC3: `backups-copy-locked` and `key-escrow` carry a lock and `protect`, and
  no P0-only token exists — program and token-set tests.
