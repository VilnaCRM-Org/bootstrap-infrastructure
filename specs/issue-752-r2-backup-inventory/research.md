# Research: issue 752 (S38.4 R2 backup layout, tokens and alerts)

Times in Asia/Tbilisi. Baseline: `main` at f0fc333 (2026-12-21).

## What exists on main

- `pulumi/clusters/_r2_layout.py` declares `backups-etcd` (main) and
  `backups-etcd-rehearsal` (rehearsal), default jurisdiction, `weur`, with one
  lifecycle rule that only aborts incomplete multipart uploads after 7 days
  (PR 798, issue 386). Retention is left to k3s (`etcd-snapshot-retention: 56`).
- `pulumi/state-backend/__main__.py` mints the account-owned tokens
  `k3s-etcd-main` (Item Read/Write on `backups-etcd` only) and
  `k3s-etcd-rehearsal` (Item Read/Write on `backups-etcd-rehearsal` only), plus
  `contabo-clusters-r2-read` (account Workers R2 Storage Read, org secret
  `CLOUDFLARE_R2_READ_TOKEN`) and `contabo-clusters-r2-admin`. The owner applied
  it on 2026-12-21.
- `scripts/contabo_cloud_init.py` configures k3s etcd S3 snapshots: bucket per
  stack, folder `main` or `rehearsal`, cron `0 */6 * * *`, retention 56.
- `contabo-pulumi.yml` `preview-run` holds `CLOUDFLARE_R2_READ_TOKEN` as
  `CLOUDFLARE_API_TOKEN` and `vars.R2_ACCOUNT_ID`; `preview-check` is
  credential-free and renders the PR summary.
- `contabo-state-backup.yml` is the scheduled pattern (daily cron, dispatch
  guard, matrix of stacks, read-only R2 credentials).
- No metrics stack (vmalert, Alertmanager) and no Postgres/pgBackRest yet
  (S2.5, S2.7, S9.2 are not done).

## Cloudflare REST list objects (verified from the public docs)

`GET /client/v4/accounts/{account_id}/r2/buckets/{bucket}/objects`, GA.
Query `per_page` (1 to 1000, default 20), `prefix`, `cursor`, `start_after`
and `delimiter` (one character). With `delimiter`, common prefixes come back
in `result_info.delimited` (array of strings, S3 `CommonPrefixes`). Header `cf-r2-jurisdiction`
(default `default`). Response `result[]` with `key`, `size`, `last_modified`;
`result_info.is_truncated` and `result_info.cursor`. Accepted permissions
include account `Workers R2 Storage Read`, so the existing read token can list
objects without any new credential. Sources:
developers.cloudflare.com/api/r2/objects/methods/list/ and
developers.cloudflare.com/r2/api/tokens/, read 2026-12-21.
Only the etcd listing (no delimiter) is exercised live by AC4; the delimiter
walk for pg stays fixture-only until S2.5 writes to the pg buckets.

## k3s snapshot naming

Scheduled snapshots are uploaded as `<folder>/etcd-snapshot-<node>-<unix>`
(optionally with a compression suffix); k3s also writes sidecar metadata under
`<folder>/.metadata/`. On-demand snapshots start with `on-demand-`.

## pgBackRest layout (for S2.5, not yet live)

Repository path `<repo>/backup/<stanza>/<label>/backup.manifest` for each
completed backup (full label `YYYYMMDD-HHMMSSF`, diff/incr add a suffix) and
`<repo>/archive/<stanza>/<pg-version>-<n>/<timeline+log>/<segment>-<sha1>[.gz|.zst]`
for WAL. A completed base backup is proven by its `backup.manifest` object.

## Scope against issue 796

Issue 796 (S1.5b) owns the remaining buckets (`backups-pg`,
`backups-pg-rehearsal`, `log-archive`, `backups-copy-locked`,
`pulumi-state-backup`, `key-escrow`) and `R2BucketLock` support, including
"bucket lock on the locked copy". This change does not declare any bucket or
lock. It reads the pg buckets by name and reports them as `absent` until
issue 796 creates them.

pgBackRest writes `backup/<stanza>/backup.info` at `stanza-create`; before that
file exists no pg backup is expected. Without repo bundling a backup holds one
object per data file under `<label>/pg_data/`, so a flat listing of `backup/`
is unbounded; list labels with `delimiter=/` instead.

## Which stacks run k3s today

`Pulumi.rehearsal.yaml` gives `rehearsal-1` a `reinstall` entry (installed
2026-12-21). `Pulumi.main.yaml` has no `reinstall` entry, so main has no k3s and
no etcd snapshot is expected there yet.
