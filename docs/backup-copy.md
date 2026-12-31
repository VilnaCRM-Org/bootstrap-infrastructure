# Locked copy of the backups

Issues [#696](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/696) (S36.14, S36.13). The backups lie in R2, and
whoever has their token can delete them. So each object gets a second copy in a locked bucket, where nobody can delete or
overwrite it for 30 days. **The copy of the databases is on in prod. The copy of the etcd snapshots is off until the owner
switches it on.**

| What | Locked copy | Copied by | When |
| --- | --- | --- | --- |
| etcd snapshots of prod, `backups-etcd` | `backups-copy-locked` | [Backup Copy](../.github/workflows/backup-copy.yml) on GitHub | 14 and 44 minutes after 0, 6, 12 and 18 o'clock UTC, when k3s wrote one |
| Databases of prod, `backups-pg` | `backups-pg-locked` | The add-on `backup-copy` in the cluster | Every 30 minutes |

The databases are copied in the cluster because each object is encrypted with a key of ours, which GitHub must not have. The etcd snapshots
are **not** copied there, because a snapshot holds the whole cluster. An object is copied with the same
encryption.

A database backup changes one of its files later (`backup.info`), and a locked object cannot change. So a copy is named
`<bucket>/<name>@<version>`, and every version stays.

## Switch it on

### etcd snapshots

1. Prove the lock first: the drill [`backup-lock`](runbooks/live-drills.md#backup-lock).
2. Pull request: `contabo-state-backend:copies: true` in `pulumi/state-backend/Pulumi.state.yaml`, and the three tokens in
   `pulumi/clusters/account-baseline.json` ([Account baseline](account-baseline.md)). After the merge run
   `make state-backend-up` ([State backend](state-backend.md)). The preview must show 13 creates and nothing else.
3. Set the repository variable `BACKUP_COPY_ENABLED` to `true`, start **Backup Copy** by hand, and see that it is green.

### Databases

The add-on `platform/addons/backup-copy` has its own namespace, its own locked bucket and its own tokens. Cloudflare has no token that writes
and cannot read, so with one bucket for both a pod that is broken into could read the etcd snapshots. The namespace of the databases never holds the
token of the locked bucket.

Every run also deletes the copies that are older than 35 days **and** whose object is gone from `backups-pg`. It deletes nothing after
a failed copy, and nothing while `backups-pg` has no complete base backup of the last two days: the run then fails with
`no new base backup, so no copy may go`, and the old copies stay. No rule of the bucket deletes anything.

#### Owner steps

No pull request and no agent does these. Do the [drill of the lock](runbooks/live-drills.md#backup-lock) after step 1.

1. After the merge make the bucket `backups-pg-locked` with its lock. Comment on the pull request of the bucket, and check that the plan shows
   one new bucket, one lifecycle and one lock, and nothing else:

   ```text
   /pulumi prod up
   ```

2. In the Cloudflare dashboard make two R2 tokens: `backup-copy-pg-read` with Object Read for `backups-pg` only, and `backup-copy-pg-locked`
   with Object Read & Write for `backups-pg-locked` only.
3. Seal the four halves with `sealing-prod.crt` ([Platform tree](platform-tree.md)). The input stays invisible. Run it once for each half, and note which one it was:

   ```bash
   (set -o pipefail; read -rsp 'Value, then Enter: ' v; echo; printf %s "$v" | kubeseal --raw --scope strict --namespace backup-copy --name backup-copy --cert sealing-prod.crt --from-file=/dev/stdin)
   ```

4. Seal the key of the prod backups from its escrow file for this namespace. It must be the same key, so never make a new one:

   ```bash
   (set -o pipefail; openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -in "$ESCROW_DIR/backup-sse-key-prod.enc" | kubeseal --raw --scope strict --namespace backup-copy --name backup-copy --cert sealing-prod.crt --from-file=/dev/stdin)
   ```

5. One pull request with the five values:
   - `platform/addons/backup-copy/values-prod.yaml`: `enabled: true`, `backupCopy.enabled: true`, and under `backupCopy.encrypted` the values
     `SOURCE_ACCESS_KEY_ID`, `SOURCE_SECRET_ACCESS_KEY` (the token that reads), `COPY_ACCESS_KEY_ID`, `COPY_SECRET_ACCESS_KEY` (the locked bucket) and `BACKUP_SSE_KEY`.
   - `platform/addons/sealed-secrets/values-prod.yaml`: `backup-copy` in `additionalNamespaces`, and its Role and RoleBinding in
     `platform/rbac/sealed-secrets.yaml` like those of `valkey`. The namespace exists since the merge of the add-on.
   - The new digests in `platform/versions.yaml`.
6. After the merge start one copy, and read its log. It must end with `0 failed`:

   ```bash
   kubectl -n backup-copy create job --from=cronjob/backup-copy-backups-pg copy-by-hand
   ```

   ```bash
   kubectl -n backup-copy logs job/copy-by-hand -f
   ```

7. Turn on the check. Only it, and no alert in the cluster, tells us that this copy stopped. It runs with the etcd job, so it can take up to 6
   hours. It needs step 3 of the etcd snapshots:

   ```bash
   gh variable set BACKUP_COPY_DATABASES --body true
   ```

8. Restore once from the locked copy: the drill [`locked-restore`](runbooks/live-drills.md#locked-restore).

Without one of the five values the add-on does not render, and Argo CD changes nothing.

Way back: for etcd set its variable to anything else, for the databases `backupCopy.enabled: false`, with `backup-copy` instead of
`backup-copy/test` in `NO_WORKLOADS` of `scripts/platform_guardrails.py`, or `make test-platform-guardrails` refuses it. The copies stay.

**Known limit:** nothing deletes the copies of the etcd snapshots after their lock has ended. They are small.

## When the alert opens

The issue "Copy of the backups failed or is late" names the run.

| The log says | Do |
| --- | --- |
| `no copy after an hour` | Start the workflow again. It copies whatever is missing |
| `is empty, so there is no backup to copy` | The backup itself is gone or never ran. Look at [the inventory](r2-buckets.md#backup-inventory-and-alerts) first |
| `HTTP 403` | The token was revoked or has another bucket |
| `needs a multipart upload` | An object is larger than 5 GiB, which the script cannot write. It copies the others. Tell the maintainer: the copy is **not** complete |

## Restore from the copy

Without `--go` each command only says what it would do. `COPY_ACCESS_KEY_ID` and `COPY_SECRET_ACCESS_KEY` hold a key pair that reads
the locked bucket of the table above, `R2_ACCOUNT_ID` the account. For the databases also set `BACKUP_SSE_KEY`.

Into an empty bucket, with the copies that were **made** before a time. A copy is up to an hour younger than its backup, so take a time at least
an hour after the point that you want back. The script refuses the buckets in use:

```bash
uv run python scripts/backup_copy.py restore --bucket backups-pg --before 2026-12-25T10:00:00Z --to-bucket <scratch bucket>
```

Then follow [PostgreSQL restore](runbooks/postgres-restore.md) or [etcd restore](runbooks/etcd-restore-contabo.md) with that bucket. The
drill is [`locked-restore`](runbooks/live-drills.md#locked-restore).

## A copy outside Cloudflare

The locked copy does not help when the Cloudflare account is lost. S36.14 asks for a weekly copy on the disk of the test server. **The
owner chose an encrypted disk of their own instead:** the drills wipe the test server, and a token for the prod backups must not be on it. Once
a week, into a new folder:

```bash
uv run python scripts/backup_copy.py fetch --bucket backups-etcd --to <new folder> --go
```

The owner decides ([status](../specs/issue-307-k8s-native-platform/hosting-recovery-status.md#decisions-of-the-owner)).

## What is proven

On 2026-12-25 every command ran against a real S3 server (versitygw) in a container, also with changed objects and special characters. That
server has no lock and was not asked for our encryption key. **Only the live drills can prove** the lock, the encryption key with R2, and the
restore of a database.
