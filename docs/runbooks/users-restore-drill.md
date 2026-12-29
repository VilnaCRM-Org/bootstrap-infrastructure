# Restore drill of the database `users` in test

The short drill that must pass before user-service goes to prod. It writes 60 test rows, lets them reach the backup on R2,
restores a new cluster from R2 with the key from the escrow, compares both, and gives the two numbers for the
[availability record](#fill-the-availability-record) of user-service. It needs no service, no user and no pull request.

It never changes the backups or a table of a service. About 20 minutes, 7 of them waiting. The general guide is
[Restore PostgreSQL](postgres-restore.md).

## Before

- The add-on `databases` is on in test since 2026-12-27 and its first base backup is completed ([switch-on order](../databases.md#switch-on-order), step 3).
- The login for test exists: steps 1 to 8 of [Emergency access](../kube-access.md#emergency-access), about 30 minutes, once. They restart
  the test server, and the databases run on it: so not during the drill, a release or a sync. This first admin is `cluster-admin`, which is
  enough for every step here. Without the login see [Without a login](#without-a-login).
- `helm`, `kubeseal` and `openssl`, and `kubectl` 1.31 or newer, on Linux: the `awk` of macOS cannot do step 5.
- An up-to-date checkout of `main` after the switch-on, with `sealing-test.crt` in it and `ESCROW_DIR` set, as in the
  [owner steps](../databases.md#owner-steps).
- user-service does not write. Since 2026-12-27 it is switched on in test, so first do [With the service](#with-the-service).

- The [hourly drill](postgres-restore-drill.md) of test starts 17 minutes after every hour and uses the same server for some minutes. Start this one about 25 minutes
  after the hour. A cluster `pg-drill-latest` in step 1 belongs to that drill: wait until it is gone.
- Nobody else does a drill: ask first, because both would use the same names. And `restore.enabled` is not `true` in
  `platform/addons/databases/values-test.yaml`, and no open pull request switches it on: else Argo CD owns the objects of the drill.

The copy is made by hand and not through git, because it lives for a few minutes and is deleted at the end. Every other change
still goes through git. Argo CD does not know the copy and leaves it alone.

## Drill

**0. Open the way in.** The tunnel in a second terminal; leave it running until step 9 is done:

```bash
~/.local/bin/cloudflared access tcp --hostname kube-rehearsal-1.vilnacrmtest.com --url 127.0.0.1:16443
```

In the first terminal, in the checkout, with your GitHub login. All later commands use this login file. Must be seen: only `rehearsal-1`, `Ready`.

```bash
export ME=<your GitHub login>
```

```bash
export PATH="$HOME/.local/bin:$PATH" KUBECONFIG="$HOME/.config/vilna-kube/test-$ME.yaml" && kubectl get nodes
```

Run the other commands in this first terminal, in this order. Stop at the first one that does not show what must be seen.

**1. The backup exists, and nothing is left of an earlier drill.** Must be seen: `Cluster in healthy state`, a backup with the phase
`completed`, and nothing from the second command, which leaves out the objects of the [weekly drill](postgres-restore-drill.md). If it prints something, make sure
that it is no drill of somebody else that still runs. Then do step 9 first: else the drill compares an old copy.

```bash
kubectl -n databases get clusters.postgresql.cnpg.io,backups.postgresql.cnpg.io
```

```bash
kubectl -n databases get clusters.postgresql.cnpg.io,objectstores.barmancloud.cnpg.io,sealedsecrets,secrets,configmaps,jobs,pvc,networkpolicies -o name | grep -E 'restore|users-drill' | grep -v '/restore-drill'
```

**2. Write the test rows.** One row every 5 seconds for 5 minutes, then 90 seconds of waiting. Must be seen at the end: 60 `rows`, a
`data_loss` of about 1 minute, and `t` under `all_in_backup`. **Write down `data_loss`.** If the connection breaks, run the third command of
step 9 and then this step again.

```bash
printf '%s\n' 'set role users;' 'create schema restore_drill;' 'create table restore_drill.beat (at timestamptz primary key default clock_timestamp(), wal text not null, archived text);' 'insert into restore_drill.beat (wal, archived) select pg_walfile_name(pg_current_wal_insert_lsn()), left(last_archived_wal, 24) from pg_stat_archiver \watch i=5 c=60' 'select pg_sleep(90) \g /dev/null' 'select count(*) as rows, max(b.at - coalesce(s.at, (select min(at) from restore_drill.beat))) as data_loss, (select left(last_archived_wal, 24) from pg_stat_archiver) >= max(b.wal) as all_in_backup from restore_drill.beat b cross join lateral (select max(p.at) as at from restore_drill.beat p where p.wal <= b.archived) s;' | kubectl -n databases exec -i pg-1 -c postgres -- psql -v ON_ERROR_STOP=1 -Xq -d users
```

**3. Seal the key from the escrow.** It asks for the passphrase. Must be seen: `sealed`.

```bash
ENC=$(set -o pipefail; openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -in "$ESCROW_DIR/backup-sse-key-test.enc" | kubeseal --raw --scope strict --namespace databases --name backup-s3-restore --cert sealing-test.crt --from-file=/dev/stdin) && echo sealed
```

**4. Make the manifests of the copy** from the chart, with [two network policies](users-restore-drill.yaml) for the drill. The file holds no
secret. Must be seen: `9`.

```bash
(set -e; helm template databases platform/addons/databases --namespace databases -f platform/addons/databases/values-test.yaml --set restore.enabled=true --set-string restore.encryptedSseKey="$ENC" -s templates/restore.yaml; cat docs/runbooks/users-restore-drill.yaml) > /tmp/users-drill.yaml && grep -c '^kind:' /tmp/users-drill.yaml
```

**5. The key and the network first.** Must be seen: `secret/backup-s3-restore condition met`.

```bash
awk -v RS='---\n' '/\nkind: (SealedSecret|ObjectStore|NetworkPolicy)\n/{print "---\n" $0}' /tmp/users-drill.yaml | kubectl -n databases apply -f - && kubectl -n databases wait --for=create secret/backup-s3-restore --timeout=60s
```

**6. Restore.** The clock of `recovery_time` starts here.

```bash
kubectl -n databases apply -f /tmp/users-drill.yaml
```

**7. Compare.** Follow the log until it ends. Repeat the command when it says that no resource was found or that
the container is waiting to start, and whenever the last line is neither `PASSED` nor a `FAIL`: then only the connection has ended.

```bash
kubectl -n databases logs -f --tail=-1 -l app.kubernetes.io/name=pg-restore-check
```

Must be seen: `restore_drill.beat 60 …`, then `OK: users is the same in pg`, and `PASSED` as the last line. `core` is empty and says
`(no table)` and `OK`. `gateway` has the tables of the API gateway and must say `OK` too. For every other end see the table in [Restore PostgreSQL](postgres-restore.md#drill), step 4.

**8. The time,** only after `PASSED`. Must be seen: two lines, the start of the restore and the end of the comparison. **The difference is
`recovery_time`.** It does not contain steps 3 to 5.

```bash
kubectl -n databases get cluster.postgresql.cnpg.io/pg-restore -o jsonpath='{.metadata.creationTimestamp}{"\n"}' && kubectl -n databases get pods -l app.kubernetes.io/name=pg-restore-check -o jsonpath='{.items[0].status.containerStatuses[0].state.terminated.finishedAt}{"\n"}'
```

**9. Clean up,** also after a failed drill, once its log is saved. It goes by name, so it needs no file and anybody with the login can do it,
also when the drill broke off on another computer. A second drill always starts after this step.

```bash
kubectl -n databases delete --ignore-not-found clusters.postgresql.cnpg.io/pg-restore objectstores.barmancloud.cnpg.io/pg-restore sealedsecrets.bitnami.com/backup-s3-restore secret/backup-s3-restore configmap/pg-restore-check networkpolicy/pg-restore networkpolicy/pg-restore-check networkpolicy/users-drill-operator networkpolicy/users-drill-pg
```

```bash
kubectl -n databases get jobs -o name | grep '/pg-restore-check-' | xargs -r kubectl -n databases delete
```

```bash
echo 'drop schema if exists restore_drill cascade;' | kubectl -n databases exec -i pg-1 -c postgres -- psql -v ON_ERROR_STOP=1 -Xq -d users
```

Then run the second command of step 1 again. Must be seen: nothing. It can take a minute, so repeat it.

## Passed or not

It has passed only when all of this is true:

| What | Limit |
| --- | --- |
| `all_in_backup` | `t` |
| Last line of the comparison | `PASSED`, with 60 rows in `restore_drill.beat` |
| `data_loss` | At most 3 minutes. The limit of the platform is 5 (NFR-6), but a drill with 5 minutes of rows cannot judge that much |
| `recovery_time` | At most 1 hour. The rest of the 4 hours below is for the steps that this drill does not have |

Send Claude the date, the two numbers and the last lines of the log. They go into the
[drill record](../../specs/issue-328-databases-spike/drill-record.md) and the date into the [inventory](README.md).

## Fill the availability record

`deploy/flags/availability-record.yaml` in user-service holds what the owner **promises**, not what was measured. A drill with
60 rows on one server takes a few minutes and proves no such promise for prod. Recommended after a passed drill:

```yaml
recovery_time: '4 hours'
data_loss: '5 minutes'
```

Both are the planning values of the platform (NFR-43 and NFR-6 in the [PRD](../../specs/issue-307-k8s-native-platform/prd.md)). `signed`,
`signed_by` and `signed_at` stay as they are in the pull request that Claude or a colleague prepares. **Only the owner sets and signs them.**
If the drill has not passed, both values stay empty.

The signature decides two things, and neither check knows whether the drill has passed:

- **The promotion to prod** asks only for `signed`, `signed_by` and `signed_at` ([Service release](../service-release.md)). So sign only after a
  passed drill. To sign without one is an exception that the owner makes knowingly: write `# data_loss: not measured` and the reason above the value.
- **More than 5 percent of the visitors:** the shared check `flags-lint` reads no record yet, and its form is another one (`rto`, `rpo`,
  `signedBy`). So it refuses these steps also after a passed drill, until S36.44 joins the two.

What the owner accepts with the signature:

- **The way back into service is not built.** The drill proves that the data comes back in a second cluster. To put `pg` itself back from
  a backup, or to move the service to the copy, somebody must first write a change ([Real loss](postgres-restore.md#real-loss)). This is why
  the promise is 4 hours and not the measured minutes.
- **Prod has its own bucket, key and passwords.** This drill does not test them. Repeat it in prod after its first backup and before the first user.
- **The time grows with the data.** Repeat the drill with real amounts of data before the exposure goes above 5 percent.
- The loss of one server in prod is another case: a standby takes over without a restore.

## Without a login

Git and Argo CD alone can do a part of it, **but not the whole drill**:

| Part | Through git alone |
| --- | --- |
| Backup to R2 | Yes. It starts by itself when the databases are on |
| Rows to compare | Only when user-service has been deployed in test: its migration writes some. Before that the database is empty, and `PASSED` proves nothing |
| Restore with the key from the escrow, and compare | Yes, by the pull request of [Restore PostgreSQL](postgres-restore.md#drill), steps 2 and 3, and a second one that takes it away again and needs the label `approved-config-change` |
| The result | Only green or red: the [cluster view](../kube-access.md#open-the-view) shows whether the Job `pg-restore-check-…` succeeded, with its times, but no log |
| `recovery_time` | Yes, from the creation of the pod of that Job to its end |
| `data_loss` | **No.** Nobody writes the rows that measure it, and nobody can read them. The archive setting of one minute is a design value, not a result |

So it cannot fill `data_loss` with a proof. The owner can still sign on the design value, as the [written exception](#fill-the-availability-record) above.

## With the service

While user-service runs in test, its tables are compared too, and a row that it writes during the drill makes the comparison fail. Start no
release and no suite meanwhile, and stop its clean-up job, which deletes rows every 5 minutes, before step 2; wait until a run that has started is over. Must be seen: `True` under `SUSPEND`.
If there is no such job yet, the service has not started: then there is nothing to stop.

```bash
kubectl -n user-service-test get cronjobs -o name | grep -- '-reap$' | xargs -I{} kubectl -n user-service-test patch {} -p '{"spec":{"suspend":true}}' && kubectl -n user-service-test get cronjobs
```

Look once more before step 6: Argo CD should leave this field alone, because the chart does not set it, but nobody has tried that. Afterwards run the same command with `false`.

## How the loss is measured

Each row holds its time, the WAL segment it was written to, and the newest segment that was already on R2 at that moment. So for each
row the drill knows how old the newest saved row was: what a loss of the server at that moment would have cost. `data_loss` is the worst of
them, exact to about 5 seconds. For the first rows, before any of them was saved, it counts from the first row. A segment is archived after at most one minute, so about one minute is expected.

Tried on 2026-12-27 in containers with the PostgreSQL 19.0 image of the add-on and a local archive: the drill said 61 seconds at most, the server was
killed while it wrote, and the restored copy missed the last 60 seconds. The comparison of step 7 passed with 60 rows and failed after one row
was deleted. The commands of steps 1, 4, 5, 6, 8 and 9 ran against an empty Kubernetes 1.34 API without the operator, with placeholders for the
sealed values, and step 2 against the PostgreSQL. The clean-up by name removed all 9 objects and the Job of an older drill, and nothing else. **Not tried:** steps 0 and 3, R2, the operator, the network policies in force, and a real cluster.
