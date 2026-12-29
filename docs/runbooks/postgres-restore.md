# Restore PostgreSQL from its backups

For the drill of stories S2.8 and S22.1 and for a real loss. The guide of the add-on is
[In-cluster databases](../databases.md). Everything goes through git; nobody needs `kubectl` to
restore, but somebody must read the log of one Job.

A restore never changes `pg` or its archive. It makes a second cluster, `pg-restore`, beside it.
A Job, `pg-restore-check-<id>`, then reads every table of every service database and prints the
number of rows and a checksum. It never prints a row.

The short first drill with one-line commands, needed before user-service goes to prod:
[Restore drill of `users` in test](users-restore-drill.md).

## Drill

1. Check the room. The copy takes the memory and the disk of one more instance.
2. Seal the key from the escrow file for this drill. Without this step the copy reads the archive
   with the key that is installed, and `PASSED` says nothing about the escrow. `ESCROW_DIR` and
   the certificate are as in the [owner steps](../databases.md#owner-steps); for prod take
   `-prod`:

   ```bash
   (set -o pipefail; openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -in "$ESCROW_DIR/backup-sse-key-test.enc" | kubeseal --raw --scope strict --namespace databases --name backup-s3-restore --cert sealing-test.crt --from-file=/dev/stdin)
   ```

   It never replaces the installed key: it goes into a Secret and a store of its own, which only
   the copy uses.
3. Turn it on in `platform/addons/databases/values-<env>.yaml` and refresh the digest in
   `platform/versions.yaml`:

   ```yaml
   restore:
     enabled: true
     # What step 2 printed:
     encryptedSseKey: "Ag…"
     # Empty for the newest state, or a time in UTC:
     targetTime: "2026-12-23 21:41:53+00"
     # false for a time in the past, because `pg` has moved on
     compare: false
   ```

   In the same change add a reason to `stateful` in `platform/guardrails/reasons.yaml`, because the
   copy is a stateful object that Argo CD may delete. Without it `Platform checks` fails with
   [GR002](../platform-guardrails.md#stateful-objects):

   ```yaml
     - addon: databases
       object: Cluster/pg-restore
       reason: The copy of a restore drill. It is deleted after the drill, on purpose.
   ```

   For the newest state leave out `targetTime` and `compare`. The Job then compares the copy with `pg` and
   fails on any difference. Services must not write during it, or it fails for that reason: a row
   written after the restore is a difference too.
4. After the merge wait for the Job. It waits up to one hour for the copy.

   | Last lines of the log | Meaning |
   | --- | --- |
   | `PASSED` | Every database can be read, and without `compare: false` it is the same as `pg` |
   | `FAIL: <database> differs` | The lines after it name the tables: `<` is `pg`, `>` is the copy |
   | `waiting: …` | The operator restarts the copy once after its first answer. The Job tries again for two minutes |
   | `FAIL: pg-restore does not answer` | The restore did not finish. The log of the pod `pg-restore-1-full-recovery-…` has the cause. With a wrong key the store refuses every object |

   `no target backup found` there means that the time is before the first base backup or outside
   the retention (14 days in prod, 3 days in test).
5. Compare the rows of the chosen time with what you noted at that time.
6. Record the time from the merge to `PASSED` as the RTO, and the newest row of the copy as the
   RPO, in the [drill record](../../specs/issue-328-databases-spike/drill-record.md).
7. Set `enabled: false` again, remove `encryptedSseKey` and remove the reason of step 3: nothing
   needs it any more, so GR005 would fail. The pull request takes a stateful object away, so ask a
   maintainer for the label `approved-config-change`, then run the failed job again
   ([GR003](../platform-guardrails.md#stateful-objects)). Argo CD deletes the copy with its volume.
   For another time do this first: a restore happens only when the cluster is created.

A time before an upgrade of the major version needs the image of that version in `restore.image`
(`tag` and `digest`, both), and its pin in `platform/versions.yaml`. The archive follows from the
tag.

The copy gets the present passwords of the services, also for a time before a change of them.

What has been proven, with the times, and what changed after the drill, is in the
[drill record](../../specs/issue-328-databases-spike/drill-record.md).

## Real loss

- **Some data is wrong, `pg` runs:** restore the last good time as above. Then a person copies the
  rows back; the add-on does not do it.
- **`pg` or its volume is lost:** with three instances the operator makes a new instance from
  another one. With one instance, or with all lost, the cluster must be created again from the
  archive. The chart cannot do that yet: `bootstrap` of `pg` is `initdb`. The change is
  `bootstrap.recovery` as in `templates/restore.yaml`, and **a new `serverName`**, because the
  archive of the old cluster is not empty and the plugin refuses to write into it. Prepare it as a
  pull request when it is needed, and restore into `pg-restore` first to see that the archive is
  good.
- **The whole site is lost:** the same on another cluster. It needs the R2 token and `sse-key`
  from the escrow. Without the key nothing can be restored. On the test cluster the ObjectStore `pg` points
  to the bucket and the key of test, so it takes a second ObjectStore with the bucket, a read-only
  token and the key of prod, named in `barmanObjectName`. Nobody has prepared that yet.
- **The services still use `pg`:** they and the Pooler name it. Moving them to another cluster is a
  change of the add-on that nobody has prepared.

The same check can run every week by itself: [weekly drill](postgres-restore-drill.md), on in test and off in
prod. It uses other names than this one.
