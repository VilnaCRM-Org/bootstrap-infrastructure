# PRD: issue 752 (S38.4 R2 backup layout, tokens and alerts)

Traces: FR-108, FR-15; S1.5 open acceptance (etcd snapshots reach R2).
The PR says "Part of #752": the pg tokens and the live AC2 need issue 796 and
S2.5 (see the trace table).

## Functional requirements

- FR-1 Backup inventory fetch. A read-only command lists the objects of the
  stack's backup buckets through the Cloudflare REST API with the existing
  account read token: main reads `backups-etcd` and `backups-pg`; rehearsal
  reads `backups-etcd-rehearsal` and `backups-pg-rehearsal`. It records only
  key, size and `last_modified`, follows the cursor up to a fixed page cap,
  lists pg backup labels and WAL directories with `delimiter=/` (bounded),
  records a missing bucket as `absent` and any other failure as `error`, and
  never prints the token.
- FR-2 Evaluation. A credential-free command evaluates the inventory at a given
  time and returns, per source, `ok`, `firing`, `pending` or `error`:
  - etcd: the newest scheduled snapshot under the stack folder must be at most
    13 hours old (two missed 6-hour runs plus one hour), else
    `EtcdSnapshotStale` fires. An empty folder fires `EtcdSnapshotMissing`.
  - pg base backup: the newest `backup.manifest` must be at most 26 hours old,
    else `PgBaseBackupMissing` fires.
  - pg WAL: the newest archived segment must be at most 5 minutes old, else
    `PgWalArchiveLag` fires.
  - expectation: etcd is expected only when the stack config gives at least
    one node a `reinstall` entry (k3s installed); otherwise `pending`. pg is
    expected only when `backup/<stanza>/backup.info` exists; an absent pg
    bucket or a bucket without `backup.info` is `pending`. An expected source
    that is absent or empty fires.
- FR-3 Not a backup. Only R2 backup buckets are sources. A Contabo snapshot (or
  any source whose kind is not `r2`) is listed as "not counted" and never
  satisfies an expectation.
- FR-4 Preview evidence. `/pulumi <test|prod> preview` fetches the inventory in
  `preview-run` (only with the durable backend), uploads it with its SHA-256 in
  the redacted artifact, and `preview-check` verifies the digest, evaluates it
  and appends a "Backup inventory" block to the PR summary. The block never
  changes the preview exit status.
- FR-5 Scheduled alert. A daily workflow runs fetch and evaluate for main and
  rehearsal and fails (red run, GitHub notification) when any alert fires or
  a source is `error`/`truncated`. Manual dispatch is limited by the dispatch
  guard. This is a stopgap until S2.7 routes alerts through vmalert.
- FR-6 Token scope. Tests prove that every bucket-scoped token covers exactly
  one bucket of one cluster and one purpose; the etcd tokens cover no
  `backups-pg*` bucket, so a write or delete there is denied by Cloudflare.
- FR-7 Docs. `docs/r2-buckets.md` documents the inventory, the alerts, the
  thresholds, the scope split with issue 796, S2.7 and S2.5; updates the token
  section and accepted risk R2 (new read-token consumer); and replaces the
  SSH-based step 8 with the CI check. `docs/github-actions-secrets.md` lists
  the new consumer.

## Non-functional requirements

- NFR-1 No new credential, secret, token or GitHub permission. The read token
  is used only in the credentialed `preview-run` step and the scheduled
  fetch step.
- NFR-2 Metadata only: no object body is read. Keys are untrusted: control
  characters are stripped, keys are escaped and length-capped in the PR
  summary and in `$GITHUB_STEP_SUMMARY`, and never echoed to stdout or logs
  (no workflow-command injection). At most 10 entries per source.
- NFR-3 Bounded: page cap and request timeout; a failure produces `error`, never
  a hang or a silent `ok`.
- NFR-4 100% line and branch coverage of the new module; ruff, xenon, ty,
  actionlint, yamllint clean; workflow contract tests updated.
- NFR-5 No change to `pulumi/clusters` resources or `pulumi/state-backend`;
  the preview diff of the clusters stack is unchanged.

## Acceptance cases

| ID | Given | When | Then |
| --- | --- | --- | --- |
| AC1 | the etcd token | it writes to or deletes from `backups-pg` | denied: its only resource is `backups-etcd` (FR-6 test) |
| AC2 | no `backup.manifest` in the last 26 h | evaluate runs | `PgBaseBackupMissing` fires |
| AC2b | WAL newest older than 5 min | evaluate runs | `PgWalArchiveLag` fires |
| AC2c | etcd newest snapshot older than 13 h, or none | evaluate runs | `EtcdSnapshotStale` / `EtcdSnapshotMissing` fires |
| AC3 | a Contabo snapshot record | inventory evaluates | it is not counted |
| AC4 | rehearsal-1 snapshots in `backups-etcd-rehearsal` | `/pulumi test preview` | summary lists the newest snapshot and its age |
| N1 | API error, 403 or malformed JSON | fetch runs | source `error`, preview still passes, scheduled run fails |
| N2 | pg bucket absent | evaluate runs | `pending`, no alert |
| B1 | snapshot exactly 13 h old | evaluate | ok; 13 h + 1 s fires |
| B2 | more pages than the cap | fetch | stops at the cap and marks the source `truncated` |
| B3 | over 10,000 `pg_data` objects and one manifest | fetch + evaluate | `ok`, not `truncated` |
| B4 | WAL version dirs `19-2` and `19-10` | fetch | `19-10` chosen (numeric sort) |
| P1 | main stack without `reinstall`, pg bucket present but no `backup.info` | evaluate | both `pending`; scheduled run green |
| AC3b | a fresh Contabo snapshot record next to a stale etcd source | evaluate | etcd still fires |
| K1 | keys under `.metadata/`, `on-demand-*`, another folder, a newline or `::` | evaluate | not counted; rendered escaped |
| M1 | durable backend but no `backup-inventory.json` | preview-check | block says `error: inventory missing` |

## Trace of the issue text

| Issue item | Where | Status |
| --- | --- | --- |
| buckets `backups-etcd`, `backups-pg` | etcd: PR 798; pg: issue 796 | etcd done, pg open (796) |
| tokens per cluster and purpose, one bucket each | etcd tokens: PR 798 + FR-6 tests; pg tokens: issue 803 | partial |
| bucket lock on the locked copy | issue 796 | open (796) |
| lifecycle only aborts multipart | `_r2_layout.lifecycle_rules()` unit test; AC4 preview shows `abort-multipart` lifecycle `same` | done + live check |
| alert: failed backup | FR-2, FR-5 | done (live AC2 after S2.5) |
| alert: WAL archive lag | FR-2 rule; live after S2.5 (needs `archive_timeout` <= 5 min), routing S2.7 | rule done |
| Contabo snapshots not counted | FR-3, AC3, AC3b | done |
| S1.5 etcd snapshots reach R2 | FR-4, AC4 | live check |
