# R2 buckets runbook (issue 386, S1.5)

This runbook covers the Cloudflare R2 buckets that `pulumi/clusters` creates,
their protection, and the scoped tokens that reach them. The tokens and the
GitHub secrets come from the owner-run bootstrap project
`pulumi/state-backend/` (see `docs/state-backend.md`). The buckets come from
`/pulumi test|prod up` (see `docs/contabo-provider.md`).

## Buckets

The default jurisdiction is used, location hint `weur`. Every bucket, lifecycle and
lock has `protect` and `retainOnDelete`. Each bucket also gets a lifecycle
rule that aborts incomplete multipart uploads after 7 days.

| Stack | Bucket | Lock | Purpose |
| --- | --- | --- | --- |
| main (prod) | `backups-etcd` | none | k3s etcd snapshots (14 days, kept by k3s) |
| main (prod) | `backups-pg` | none | Barman backups and WAL of the prod databases |
| main (prod) | `log-archive` | Age, 400 days | log archive |
| main (prod) | `backups-copy-locked` | Age, 30 days | second copy of the etcd snapshots |
| main (prod) | `backups-pg-locked` | Age, 30 days | second copy of the database backups |
| main (prod) | `pulumi-state-backup` | none | encrypted Pulumi state exports |
| main (prod) | `key-escrow` | Indefinite | keys encrypted to the custodian |
| rehearsal (test) | `backups-etcd-rehearsal` | none | rehearsal etcd snapshots |
| rehearsal (test) | `backups-pg-rehearsal` | none | rehearsal Barman backups and WAL |

A lock covers the whole bucket. It stops mistakes and every token that may only read and
write objects: such a token cannot delete or overwrite an object before the period ends.
It does not stop a holder of the account-wide R2 write token (risk R1), who can change the
bucket itself. The pre-apply guard allows a lock only as a create with exactly the
period of this table (`R2_BUCKET_LOCKS`), and never an update or a delete. The lock
of `key-escrow` has no end, so write there only what the escrow story asks for.

All buckets but the etcd buckets are empty until their stories write to them. Their
tokens do not exist yet (issue 803). The add-on `databases` writes the layout of Barman, not of
pgBackRest ([In-cluster databases](databases.md)). The owner chose Barman on 2026-12-27; `pg-base` and `pg-wal` below still
look for the layout of pgBackRest and must change before the databases are switched on.

Lock check after the first prod `up`, with a token that can write objects in the
bucket: put one empty object in `backups-copy-locked`, then delete it. The delete must
fail. The object expires from the lock after 30 days. Do not test in `key-escrow`.
The script and its order are the drill [`backup-lock`](runbooks/live-drills.md#backup-lock).

## State bucket lifecycle

The state bucket `vilnacrm-pulumi-state` is owned by the bootstrap project, not
by `pulumi/clusters`. It has two rules: abort multipart uploads after 7 days,
and expire objects under `contabo-bootstrap-objects/` after 1 day. Expiry is
best effort, because R2 runs lifecycle rules asynchronously; the reinstall
story deletes each bootstrap object once it is used. Done reports under
`contabo-bootstrap/` and the ledger under `contabo-reinstall/` are kept.

## Tokens and secrets

Names only. No value is ever written down, printed or committed.

| Token (name in Cloudflare) | Grant | GitHub secret | Scope |
| --- | --- | --- | --- |
| `vilnacrm-pulumi-state-r2` (existing) | Item Read/Write on `vilnacrm-pulumi-state` (eu) | org `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` | unchanged |
| `contabo-clusters-r2-read` | Workers R2 Storage Read, account | org `CLOUDFLARE_R2_READ_TOKEN` | selected: this repository |
| `contabo-clusters-r2-admin` | Workers R2 Storage Write, account | env `CLOUDFLARE_R2_ADMIN_TOKEN` | `contabo-test`, `contabo-prod` |
| `contabo-clusters-test-admin` (issue 751) | Workers R2 Storage Write, Cloudflare Tunnel Write, Access: Apps and Policies Write (account) plus DNS Write, Zone Settings Write, Zone WAF Write (#691) and Cache Settings Write (#694) on the test zone only | env `CLOUDFLARE_CLUSTERS_ADMIN_TOKEN` | `contabo-test` |
| `contabo-clusters-prod-admin` (issue 751) | same, the four zone grants on the prod zone only | same name | `contabo-prod` |
| `k3s-etcd-main` | Item Read/Write on `backups-etcd` | env `K3S_ETCD_S3_ACCESS_KEY_ID`, `K3S_ETCD_S3_SECRET_ACCESS_KEY` | `contabo-prod` |
| `k3s-etcd-rehearsal` | Item Read/Write on `backups-etcd-rehearsal` | same names | `contabo-test` |

With `copies: true` in `Pulumi.state.yaml` there are three more ([Backup copy](backup-copy.md), [Custody](custody.md)). Cloudflare has no
permission that writes and cannot read, so "write only" is not possible; the lock protects the copies instead.

| Token | Grant | GitHub secret | Scope |
| --- | --- | --- | --- |
| `backup-copy-etcd-read` | Item Read on `backups-etcd` | env `SOURCE_ACCESS_KEY_ID`, `SOURCE_SECRET_ACCESS_KEY` | `backup-copy` |
| `backup-copy-locked` | Item Read/Write on `backups-copy-locked` | env `COPY_ACCESS_KEY_ID`, `COPY_SECRET_ACCESS_KEY` | `backup-copy` |
| `state-copy` | Item Read/Write on `pulumi-state-backup` | env `CUSTODY_ACCESS_KEY_ID`, `CUSTODY_SECRET_ACCESS_KEY` | `state-copy` |

The two tokens of the add-on `backup-copy` are not here: the owner makes them by hand and seals them
([Backup copy](backup-copy.md#owner-steps)).

In `contabo-pulumi.yml` the token reaches Pulumi as `CLOUDFLARE_API_TOKEN`:

- `preview-run` and `apply-plan`: from `CLOUDFLARE_R2_READ_TOKEN`, on the
  Pulumi step only.
- `apply-run`: from `CLOUDFLARE_CLUSTERS_ADMIN_TOKEN`, falling back to
  `CLOUDFLARE_R2_ADMIN_TOKEN` until the owner has run `make state-backend-up`
  (the R2 resources keep working, Zero Trust stays disabled meanwhile), on the
  `up --plan` step only, after the environment approval.
- `reinstall-run`: `CLOUDFLARE_CLUSTERS_ADMIN_TOKEN` on the reinstall step only,
  with no fallback; the helper fetches the tunnel tokens with it.
- The old shared `CLOUDFLARE_R2_ADMIN_TOKEN` is retired by a follow-up once the
  new secrets exist. The read token stays R2-read only and never gains a Tunnel
  permission (Tunnel Write can read connector tokens, and PR previews run
  PR-head code).
- `r2-backup-inventory.yml`: from `CLOUDFLARE_R2_READ_TOKEN`, on the fetch
  step only. It lists object metadata and uploads no artifact.
- `contabo-pulumi.yml` `idempotence` and `contabo-drift.yml` `drift`: from
  `CLOUDFLARE_R2_READ_TOKEN`, on their one Pulumi preview step. The nightly
  drift R2 pass excludes the Zero Trust, DNS, ruleset and zone setting types
  the token cannot read; its edge pass refreshes only those types with the
  separate read-only `CLOUDFLARE_EDGE_READ_TOKEN` of `contabo-<env>-drift`
  (issue 751; `docs/contabo-provider.md`, "Drift and idempotence"). Each
  Pulumi process gets exactly one of the two tokens.
- No other job or step holds either secret. The Pulumi program never passes the
  token to the provider, so it is not in state or in the plan digest. The
  preview redaction also scrubs it.

## Owner order of operations

Do these in order. Do not post any `/pulumi` command before step 3 is done.

1. Review the PR.
2. From the PR head, run the bootstrap project locally. It needs no merge.
   - Create a new short-lived Cloudflare bootstrap token with the same two
     permissions as in `docs/state-backend.md`.
   - Log in to GitHub with `gh auth login --scopes admin:org,repo`. The account
     must be a repository admin, because environment secrets need it.
   - Run `make state-backend-preview`. It must show only creates: four tokens,
     one org secret, six environment secrets and one lifecycle. Stop on
     anything else. The make targets always run against the owner-only local
     backend; the R2 copy of the `state` stack is a stale snapshot.
   - Run `make state-backend-up`, then export the `state` stack and store the
     export encrypted offline (`docs/state-backend.md` section 4).
   - Revoke the bootstrap token and remove it from the keyring.
   - If Cloudflare refuses an etcd token (`k3s-etcd-main` or
     `k3s-etcd-rehearsal`) because its bucket does not exist yet, the other
     resources are still applied. Continue with steps 3 to 6, which create
     the buckets, then run `make state-backend-preview` and
     `make state-backend-up` again with a new bootstrap token. The preview
     must show only the missing token and its two environment secrets.
3. Check the secret names (names only, never values):
   - `gh secret list --org VilnaCRM-Org` lists `CLOUDFLARE_R2_READ_TOKEN`.
   - `gh secret list --env contabo-test --repo VilnaCRM-Org/bootstrap-infrastructure`
     and the same with `contabo-prod` list `CLOUDFLARE_R2_ADMIN_TOKEN`,
     `K3S_ETCD_S3_ACCESS_KEY_ID` and `K3S_ETCD_S3_SECRET_ACCESS_KEY`.
4. On the PR: `/pulumi test preview`, then `/pulumi test up`. Approve
   `contabo-test` on the `apply-run` job.
5. Idempotence: post `/pulumi test preview` again. Every R2 step must be
   `same`. Any difference stops the rollout; fix it in a reviewed commit.
   A drift fix always needs a reviewed program or guard change.
6. `/pulumi prod preview`, `/pulumi prod up`, approve `contabo-prod`, then
   `/pulumi prod preview` again. Every R2 step must be `same`.
7. Merge last (owner). Main then never sees a Cloudflare resource without the
   read token in place.
8. After the rehearsal cluster is up (story S1.8), post `/pulumi test preview`
   and read the Backup inventory block in the comment. It must show the newest
   rehearsal snapshot under 13 h. This proves the etcd token resource key. It
   reads metadata only.

## Backup inventory and alerts

Issue 752. A read-only check lists the backup buckets and says whether fresh
backups exist. It reads metadata only and never changes any bucket.

Sources, per layout (`main` or `rehearsal`):

- `etcd`: snapshots under `<layout>/etcd-snapshot-*` in `backups-etcd` or
  `backups-etcd-rehearsal`. Metadata files and on-demand snapshots do not count.
- `pg-base`: the newest base backup in `backups-pg` or `backups-pg-rehearsal`.
- `pg-wal`: the newest WAL segment in the same bucket.

Expectation rule: etcd is expected when a node of the stack has a `reinstall`
entry in `pulumi/clusters/Pulumi.<layout>.yaml`. A missing bucket or an empty
source is an alert only when the source is expected. pg is expected only when
`backup/<stanza>/backup.info` exists; an absent bucket or a bucket without
`backup.info` is `pending`.

Thresholds (inclusive at the boundary):

| Source | Alert when the newest object is older than |
| --- | --- |
| etcd snapshot | 13 h |
| pg base backup | 26 h |
| pg WAL | 5 min |

Statuses of a source: `listed`, `absent` (no bucket), `error` (the listing
failed) and `truncated` (the listing hit the page cap). An `error` or
`truncated` source counts as an alert for the scheduled run. Evaluation also
reports `error: source missing` or `error: source duplicated` when the
inventory does not hold exactly one entry per source, and
`error: inventory unreadable` when the file cannot be evaluated.

Where it shows:

- The PR preview comment has a `Backup inventory` block. The block never
  changes the preview result. Without the durable R2 backend there is no block.
  With it but no inventory file the block says `error: inventory missing`.
- The daily `R2 Backup Inventory` workflow (cron `41 6 * * *`, plus a guarded
  manual dispatch) runs for `main` and `rehearsal`. An alert fails the run and
  the block goes to the run summary. It uploads no artifact. It runs 41
  minutes after the 06:00 UTC k3s snapshot, so a healthy cluster shows a fresh
  snapshot. A node reinstalled less than 13 hours ago may fire
  `EtcdSnapshotMissing` until its first scheduled snapshot (every 6 hours from
  00:00 UTC).

Limits:

- The scheduled workflow is a stopgap until the vmalert routing of S2.7.
- GitHub notifies only the actor who last changed the cron line. GitHub also
  disables scheduled workflows after 60 days without repository activity.
- WAL freshness needs `archive_timeout` of 5 minutes or less. S2.5 must set it.
- The pg directory walk is tested against fixtures only until S2.5 creates a
  real repository, and they have the layout of pgBackRest, not of Barman.
- `pg-base` and `pg-wal` judge the newest object across all stanzas of the
  bucket. A per-stanza rule is left to issue 803 for a bucket with several
  stanzas.
- Contabo snapshots are never backups. They do not count here.

## Approval gate notes

- The `contabo-<env>` environment gate sits on `apply-run`, not on
  `apply-plan`. One approval per `up` stays. The approver sees the saved plan
  and the guard result first.
- `apply-plan` now runs before the approval, with the same code and
  credentials as the preview.
- A pending `apply-run` holds the `contabo-apply` concurrency group. A pending
  test `up` blocks a prod `up` until it is approved, rejected or cancelled.

## Accepted risks

- R1: the admin token can change every R2 bucket of the account, including the
  state bucket. It exists only in the two protected environments. The guard
  refuses destructive bucket steps, buckets are protected, and the state bucket
  is owned by another stack.
- R2: the read token can read every object (etcd snapshots, pg backups) and is
  available to `preview-run`, `apply-plan` and the fetch step of the scheduled
  `r2-backup-inventory.yml`. The token is account-wide (Cloudflare has no
  narrower permission group for bucket configuration) and any same-repo
  workflow can reach it. This is comparable to the Contabo API credentials
  that preview-run already holds. Etcd snapshots contain Kubernetes Secrets and
  later pg backups hold customer data, so before those buckets hold data enable
  k3s `--secrets-encryption` (tracked as S1.8 and follow-up #796). The add-on
  `databases` encrypts every pg object with a customer key (SSE-C) that no R2 token
  can read, and does not render without it ([In-cluster databases](databases.md)).
- R3 (issue 751): R2 Storage Write, Tunnel Write and Access Write are
  account-wide on one Free account, so the test token
  (`contabo-clusters-test-admin`) can reach prod buckets, tunnels and Access
  applications by direct API calls; only the zone grants (DNS, Zone Settings,
  Zone WAF and Cache Settings Write) are limited to one zone. The pre-apply guard holds every
  reviewed plan to the stack's own resources (docs/cloudflare-access.md, "Test
  token reach and its mitigations").
  Keep the `contabo-test` environment approval as strict as `contabo-prod`. The
  zone ids come from the state-backend config `zoneIds` (`test`, `prod`); while
  one is a `REPLACE_WITH_` placeholder that token is created without its zone
  policy and a warning is shown.
- The provider behaviour (permission group names, `location` casing, lock
  condition fields) is verified only by the first owner preview.

## Follow-up

Issue 803 tracks the pg tokens and the live proof of AC2 (missing base backup
alert). The tokens for the other new buckets come with the stories that write to them.
