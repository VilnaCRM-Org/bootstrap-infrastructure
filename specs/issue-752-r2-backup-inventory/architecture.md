# Architecture: issue 752

## Components

1. `scripts/r2_backup_inventory.py` (new, stdlib only, no Pulumi import).
   - `SOURCES`: per layout (`main`, `rehearsal`; stack names `prod`/`test`
     map like `_r2_layout.layout_key`) the expected sources:
     `etcd` (bucket `backups-etcd[-rehearsal]`, prefix `<layout>/`),
     `pg-base` and `pg-wal` (bucket `backups-pg[-rehearsal]`).
   - `fetch --stack S --account-id A --output F`: reads
     `CLOUDFLARE_API_TOKEN` from the environment; GET list-objects with
     `per_page=1000`, `cf-r2-jurisdiction: default`, cursor pagination, cap of
     10 pages per listing, 20 s timeout, redirects refused. etcd lists the
     folder prefix. pg uses `PG_REPO_PREFIX` (module constant, default `""`):
     list `backup/` with `delimiter=/` for stanzas; per stanza check
     `backup/<stanza>/backup.info`, list `backup/<stanza>/` with
     `delimiter=/` for labels, take the newest label and list the exact key
     `<label>/backup.manifest`. pg-wal walks `archive/<stanza>/` with
     `delimiter=/` to the newest version directory (numeric sort of
     `<pg>-<n>`), then the newest timeline/log directory (hex sort), and lists
     that directory. Common prefixes come from `result_info.delimited`.
     Writes `{"version":1,"stack":..,"fetched_at":..,"sources":[{"name",
     "kind":"r2","bucket","status":"listed|absent|error|truncated",
     "objects":[{"key","size","last_modified"}]}]}`. Bucket missing = HTTP 404
     or Cloudflare error code 10006. Exit 0 even on `error` (the evaluation
     decides); exit 2 only on bad arguments or a missing token.
   - `evaluate --inventory F --root R --now ISO --output J [--markdown M] [--fail-on-alert]`:
     reads `pulumi/clusters/Pulumi.<layout>.yaml` under R to decide whether
     etcd is expected (any node with a `reinstall` entry);
     pure rules (FR-2), thresholds as module constants
     (`ETCD_MAX_AGE = 13 h`, `PG_BASE_MAX_AGE = 26 h`, `WAL_MAX_LAG = 5 min`),
     inclusive at the boundary. Sources with `kind != "r2"` are listed as not
     counted. etcd counts only `<layout>/etcd-snapshot-*` (not `.metadata/`,
     not `on-demand-*`, not another folder). Keys: control characters removed,
     Markdown-escaped, capped; nothing is printed to stdout except the
     command's own fixed status lines. Markdown: one line per source; each key is capped at 160
     characters before escaping; at most 10 keys per source. `--fail-on-alert` exits 1 when any alert fires or
     any source is `error`/`truncated`.
2. `contabo-pulumi.yml` (edited).
   - `preview-run`: inside the existing credentialed step (the contract test
     keeps the read token in exactly that step), after `redact-preview` and
     before the first `exit "${status}"`, guarded by `[ -n "${R2_ACCOUNT_ID}" ]`:
     `fetch ... || inventory_status=$?`; write the `.sha256` only when the file
     exists; add both paths to the upload list. The status never changes the
     step result.
   - `preview-check`: verify the SHA-256 when present, run `evaluate` with the
     job time, append the markdown block to `summary/summary.md`; with the
     durable backend but no inventory file, append `error: inventory missing`. No exit code
     from the inventory reaches the job result.
3. `.github/workflows/r2-backup-inventory.yml` (new): daily cron
   `41 6 * * *` UTC plus `workflow_dispatch`, `permissions: {}`, dispatch
   guard (Kravalg, dmytrocraft), concurrency group, `fail-fast: false`,
   refuse an empty `vars.R2_ACCOUNT_ID`, matrix `[main, rehearsal]`, job permission
   `contents: read`, `CLOUDFLARE_API_TOKEN` from
   `secrets.CLOUDFLARE_R2_READ_TOKEN` on the fetch step only, then
   `evaluate --fail-on-alert`, writing the markdown to `$GITHUB_STEP_SUMMARY`.
   Pinned action SHAs as in `contabo-state-backup.yml`.
4. Tests: `tests/unit/test_r2_backup_inventory.py` (fake opener, fixtures,
   boundaries), workflow contract tests for both workflows, and a token-scope
   test in `tests/unit/test_contabo_state_backend_program.py` (FR-6).
5. Docs: `docs/r2-buckets.md` section "Backup inventory and alerts"; step 8
   replaced; `docs/github-actions-secrets.md` lists the new consumer of
   `CLOUDFLARE_R2_READ_TOKEN`.

## Trust and risk

- No new secret; the read token gains one consumer (the scheduled job). The
  token is account-wide read (accepted risk R2 of issue 386); the job reads
  metadata only and does not upload artifacts.
- Untrusted data: object keys come from the node side. They are matched with
  strict patterns, escaped and capped before rendering.
- The inventory never gates `up`; it only reports. The scheduled run is the
  alert, a stopgap: GitHub notifies the actor of the last cron change and
  disables schedules after 60 days without repository activity. vmalert
  routing of the 5-minute WAL lag is S2.7; this check is a daily backstop and
  needs S2.5 to set `archive_timeout` to 5 minutes or less.
- State: no Pulumi state touched; no plan digest change.

## Scope split

- Issue 796: pg and other buckets, bucket locks (including the locked copy).
- S2.5: CNPG/pgBackRest writes to `backups-pg*`.
- Issue 803 (depends on 796): pg tokens
  `cnpg-pg-main` / `cnpg-pg-rehearsal` in `pulumi/state-backend` (owner-run),
  FR-6 tests extended to them, live AC2 once S2.5 writes backups.
- S2.7: vmalert rules and Alertmanager routing.
