# Locked copy of the backups

Issues [#696](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/696) (S36.14, S36.13). The backups lie in R2, and
whoever has their token can delete them. So each object gets a second copy in `backups-copy-locked`, where nobody can delete or
overwrite it for 30 days. **Off until the owner switches it on.**

| What | Copied by | When |
| --- | --- | --- |
| etcd snapshots of prod, `backups-etcd` | [Backup Copy](../.github/workflows/backup-copy.yml) on GitHub | 14 and 44 minutes after 0, 6, 12 and 18 o'clock UTC, when k3s wrote one |
| Databases of prod, `backups-pg` | The chart `charts/backup-copy` in the cluster | Every 30 minutes |

The databases are copied in the cluster because each object is encrypted with a key of ours, which GitHub must not have. The etcd snapshots
are **not** copied there, because a snapshot holds the whole cluster. An object is copied with the same
encryption.

A database backup changes one of its files later (`backup.info`), and a locked object cannot change. So a copy is named
`<bucket>/<name>@<version>`, and every version stays.

## Switch it on

1. Prove the lock first: the drill [`backup-lock`](runbooks/live-drills.md#backup-lock).
2. Pull request: `contabo-state-backend:copies: true` in `pulumi/state-backend/Pulumi.state.yaml`, and the three tokens in
   `pulumi/clusters/account-baseline.json` ([Account baseline](account-baseline.md)). After the merge run
   `make state-backend-up` ([State backend](state-backend.md)). The preview must show 13 creates and nothing else.
3. Set the repository variable `BACKUP_COPY_ENABLED` to `true`, start **Backup Copy** by hand, and see that it is green.
4. The databases: the files of `charts/backup-copy` move into the add-on `databases` after
   [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905). Its Sealed Secret `backup-copy` needs two tokens: one that
   reads `backups-pg`, and one for the locked bucket. **Do this before prod holds real data.** Two things must be solved first:
   - **An own locked bucket for the databases.** Cloudflare has no token that writes and cannot read. With one bucket for both, a pod
     that is broken into could read the etcd snapshots. This is a change of the bucket layout and its guard.
   - The cleanup below.
5. Set the repository variable `BACKUP_COPY_DATABASES` to `true`. Only this check, and no alert in the cluster, tells us that the copy of the
   databases stopped. It runs with the etcd job, so it can take up to 6 hours.

Way back: set the variable to anything else. The copies stay until somebody deletes them after their 30 days.

**Known limit:** nothing deletes a copy after its lock has ended. The etcd snapshots are small, but the copy of the databases grows. Before
step 4, a rule that deletes copies after 35 days needs a pull request of its own, because the preview guard refuses every rule that deletes
backups today.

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
`backups-copy-locked`, `R2_ACCOUNT_ID` the account. For the databases also set `BACKUP_SSE_KEY`.

Into an empty bucket, with the copies that were **made** before a time. A copy is up to an hour younger than its backup, so take a time at least
an hour after the point that you want back. The script refuses the buckets in use:

```bash
uv run python scripts/backup_copy.py restore --bucket backups-pg --before 2026-12-25T10:00:00Z --to-bucket <scratch bucket>
```

Then follow [PostgreSQL restore](runbooks/postgresql-restore.md) or [etcd restore](runbooks/etcd-restore-contabo.md) with that bucket. The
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
