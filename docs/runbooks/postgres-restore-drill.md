# Weekly restore drill of PostgreSQL

Issues [#603](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/603) and
[#604](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/604) (S22.2, S22.3). To restore by hand, for a first drill or a
real loss, see [Restore PostgreSQL](postgres-restore.md). This page is the drill that runs by itself.

## What it does

The add-on `platform/addons/restore-drill` has the drill. **It is on in test once a week, and in prod every day until the first
drills have passed.** Each run makes a scratch cluster from
the backups in R2, reads every table of every database, prints one line per database, and deletes the
scratch cluster. It writes nothing to `pg` or to the backups, and it never restarts or changes `pg`.

| CronJob | Restores | Compares with |
| --- | --- | --- |
| `restore-drill-latest` in test | The newest state | `pg`: rows and a checksum of each table that nobody wrote to during the drill |
| `restore-drill-latest` in prod | The newest state | Nothing. Every table must be readable |

**In prod no step connects to `pg`.** The drill has no address of it, and no network rule opens the way. A unit test refuses a drill in prod that compares.

The scratch cluster needs about 600 MB of memory and a volume of 10 GiB for some minutes, on any server with room. It runs with the lowest priority,
so it never pushes out another pod.

It fails if a table is missing or different, if a table in use lost more rows than were written meanwhile, or if a database has only busy tables and one came back empty, a database does not answer, the restored state is more than one WAL segment (16 MiB)
behind, `users` or `gateway` has no table at all, or the scratch cluster cannot be made or deleted.

### Read the result without a login

Open the [cluster view](../kube-access.md#open-the-view), the namespace `databases`, and the newest pod `restore-drill-latest-…`. The status of
its container `verdict` has the last message. It names no table and no number of rows:

```text
restored in <n> seconds
PASS core
PASS gateway
PASS users
restore drill passed
```

`<n>` is the time of the restore for the RTO. After a failure the first line is the reason if there was no copy. A pod that ended without a
message was evicted, broke, or ran out of time. After a drill has passed once, a failed one shows the Application `restore-drill` as `Degraded` until the next one starts. Everything else is in the log.

**A result does not stay for long.** The next drill with the same result deletes it, and a day after its end it goes in any case. After that the CronJob still has the time of the last drill that passed, `lastSuccessfulTime`.

### Start it by hand

This needs a login that may create a Job ([emergency access](../kube-access.md#emergency-access)). All drills use the same scratch cluster, and a second
one deletes that of the first. So no other drill may run or start meanwhile:

1. Set `restoreDrill.suspend: true` in the values of the environment, with the new digest, and merge it.
2. Wait until this prints `true`, and until no pod `restore-drill-latest-…` is in the phase `Running` or `Pending`:

```bash
kubectl -n databases get cronjob restore-drill-latest -o jsonpath='{.spec.suspend}{"\n"}'
```

3. Start the drill and read its result:

```bash
kubectl -n databases create job --from=cronjob/restore-drill-latest restore-drill-by-hand
```

```bash
kubectl -n databases logs job/restore-drill-by-hand -c verdict -f
```

The first line, `restored in <n> seconds`, is the time of the restore for the RTO. If the log is not there yet, the steps before
still run: `source`, `restore`, `restored`, `source-after`.

4. Delete the job, and set `restoreDrill.suspend: false` again, with the new digest. **Without that no drill runs any more.**

### Compare two clusters by hand

The same script compares any two clusters. It needs `psql` and `python3` on the workstation. `<dir>` has one folder per database
with the files `username` and `password`. Keep it on a RAM disk and delete it afterwards. Run the first two commands in
terminals of their own. They need the loop, because `port-forward` ends when a PostgreSQL connection closes. The script tries again,
so its messages about a refused connection are normal while it runs.

```bash
while sleep 1; do kubectl -n databases port-forward service/pg-rw 5001:5432; done
```

```bash
while sleep 1; do kubectl -n databases port-forward service/pg-restore-rw 5002:5432; done
```

```bash
python3 platform/addons/restore-drill/files/restore-drill/restore_drill.py check --source 127.0.0.1:5001 --restored 127.0.0.1:5002 --logins <dir> core gateway users
```

Exit code 0 means that every table that did not change meanwhile is equal. A table that changed is checked to be there and not to have lost more rows than were written; a note names it if it came
back empty. Stop the writes first if you must know that everything is equal. Exit code 1 means that something differs or does not
answer.

## Turn the drill on

It has its own add-on, but works in the namespace `databases`, because the operator looks only there. `ADDON_FOREIGN_OBJECTS` names each of its
objects, and `platform/rbac/restore-drill.yaml` pins its rights. It may create a scratch cluster and delete only its own, and it has no right on a Secret.
Such a cluster could still mount a Secret or write into the archive, so the admission policy `vilna-restore-drill` allows only the scratch cluster of the
chart. After an upgrade of the operator with a new default field the drill fails with `has a field that the drill does not use`: add the field to the list.

1. Test: it is on, every Sunday at 02:17 UTC. The message must end with `restore drill passed`. Write the date and the seconds
   into [Times](#times).
2. Prod: it is on, every day at 17:17 UTC, so that the first run needs no login. Before the switch is merged a drill of test must have passed,
   `pg` must have a completed base backup, and each server the free space named below. After the first drills have passed set `schedule` in
   `values-prod.yaml` back to `17 2 * * 0`, with the new digest in `platform/versions.yaml`. The three servers must be up,
   because the scratch cluster needs room. The copy lies on a disk that `pg` uses too, and nothing limits its size there. So each server
   needs free space of three times the size of the databases: `df -h /var/lib/rancher` on each server.
3. After 15 days of backups add a second drill for the end of the recovery window to `values-prod.yaml`, and `CronJob/databases/restore-drill-window` to
   `ADDON_FOREIGN_OBJECTS`: `window: {schedule: "17 4 * * 0", ageHours: 335}` (13 days and 23 hours).
   Only when the services write every day: PostgreSQL ends a restore to a time with an error when nothing was written after that time.

The image, the settings and the databases of the drill repeat those of the add-on `databases`. A unit test fails when they differ, so change both.

If the pod of a drill is evicted or crashes, its scratch cluster stays until the next drill, at most for a day.

**Stop it:** `restoreDrill.suspend: true` in the values of the environment, with the new digest. A drill that runs ends as usual, no new one starts.

**Remove it:** `enabled: false`, then a manual sync of the Application `restore-drill` with prune ([Turn it off](../platform-tree.md#turn-it-off), step 2). Without
that sync the drill **goes on**, because Argo CD does not remove the last objects of an add-on by itself. If a scratch cluster is left, delete it: `kubectl -n databases delete cluster pg-drill-latest`. **Never `pg`.**

**No alarm reaches a person yet.** A failed drill is a failed Job. The issue and the page come from the alert bridge, S9.11. Until
then add an alert on `kube_job_status_failed` for these jobs or look within a day after
each drill, and before the next one: then its pod is deleted. After that a `lastSuccessfulTime` of the CronJob that is missing or older than its `lastScheduleTime` means that the last drill failed.

**A decision for the owner:** the weekly drill on the *test* cluster with the backups of *prod* (S38.8) puts personal data of
prod on the test server. The safe default is that each cluster restores its own backups.

## Is there a backup, and how old is it

The backup holds the whole cluster, so one backup has all databases. A drill of test proves that
base backup and WAL together give the present state. **It does not prove that the base backup is new:** an old one with all WAL since then passes too.
The drill of prod proves only that there is a backup that can be read, because it never asks `pg`.

The alert `DatabaseBackupTooOld` watches the base backup, but no person gets the alerts yet. With a login:

```bash
kubectl -n databases get objectstores.barmancloud.cnpg.io pg -o jsonpath='{.status.serverRecoveryWindow}{"\n"}'
```

`lastSuccessfulBackupTime` must be younger than 26 hours. The next one must say `True`:

```bash
kubectl -n databases get clusters.postgresql.cnpg.io pg -o jsonpath='{.status.conditions[?(@.type=="ContinuousArchiving")].status}{"\n"}'
```

Without a login look into the bucket in Cloudflare: the newest objects under `pg-19/base` and `pg-19/wals`. The daily
[inventory](../r2-buckets.md#backup-inventory-and-alerts) does not know this layout yet, so its green run says nothing about these backups.

## Times

| Time | Value |
| --- | --- |
| Restore of the newest state (RTO) | Not measured on a server. In the lab 40 to 175 seconds for about 50,000 rows |
| Age of the newest restored row (RPO) | Not measured on a server. `archive_timeout` allows one minute |

## What is proven

[Drill record](../../specs/issue-332-k3s-operations/drill-record.md), "Restore drill". On 2026-12-28 the add-on ran in containers beside the databases with the values of
prod: backups encrypted with a key of ours in a store that refuses every other key, a drill with the values of test and one with those of prod that passed, and one
that failed because `gateway` was empty. **Not proven** before the first live run: R2 itself, the keys and tokens that are installed, and the time on a server. **No drill proves**
the key in the escrow, because it uses the installed one ([Restore PostgreSQL](postgres-restore.md#drill), step 2), nor a restore with real amounts of data before there are any.
