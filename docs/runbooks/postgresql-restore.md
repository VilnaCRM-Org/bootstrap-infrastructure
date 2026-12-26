# Restore PostgreSQL

Issues [#603](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/603) and
[#604](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/604) (S22.2, S22.3). **There is no database in the clusters yet.** It
comes with [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905): the cluster `pg` in the namespace `databases`, with
backups to R2. Its page `docs/databases.md` describes the cluster, the backups and the key.

## Which case

| Case | Do |
| --- | --- |
| One pod or one volume of `pg` is lost in prod | Nothing. The operator builds it again from the primary. See `kubectl get cluster pg -n databases` |
| Rows were deleted or changed by mistake | Restore a second cluster to the time before it, and copy the rows back. `docs/databases.md`, "Backups and point-in-time restore" has the manifest |
| All volumes of `pg` are lost | The same manifest without a target time. The services then use the new cluster. Never delete `pg` first |
| The prod site is lost | The same on the test cluster, with the bucket and the key of prod: [Site loss](site-loss.md) |

### Before you apply the manifest

The network policies of #905 name the cluster `pg` only. Without these two, `pg-restore` reaches neither R2 nor the operator:

```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata: {name: pg-restore, namespace: databases}
spec:
  podSelector: {matchLabels: {cnpg.io/cluster: pg-restore}}
  policyTypes: [Ingress, Egress]
  ingress:
    - from:
        - podSelector: {matchLabels: {cnpg.io/cluster: pg-restore}}
        - podSelector: {matchLabels: {app.kubernetes.io/name: cloudnative-pg}}
      ports: [{protocol: TCP, port: 5432}, {protocol: TCP, port: 8000}]
  egress:
    - to:
        - podSelector: {matchLabels: {cnpg.io/cluster: pg-restore}}
      ports: [{protocol: TCP, port: 5432}, {protocol: TCP, port: 8000}]
    - to:
        - ipBlock:
            cidr: 0.0.0.0/0
            except: [10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16, 100.64.0.0/10]
      ports: [{protocol: TCP, port: 443}]
---
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata: {name: pg-restore-operator, namespace: databases}
spec:
  podSelector: {matchLabels: {app.kubernetes.io/name: cloudnative-pg}}
  policyTypes: [Egress]
  egress:
    - to:
        - podSelector: {matchLabels: {cnpg.io/cluster: pg-restore}}
      ports: [{protocol: TCP, port: 5432}, {protocol: TCP, port: 8000}]
```

- **Services on `pg-restore`:** they and the Pooler name `pg`. That switch is a pull request to the add-on `databases`, and nobody has
  prepared it.
- **Backups of prod on the test cluster:** the ObjectStore `pg` of test points to the bucket and the key of test. Make a second
  ObjectStore with the bucket, a read-only token and the key of prod, and name it in `barmanObjectName`.
- Delete both policies together with `pg-restore`.

**Without the key `sse-key` no backup can be read.** It is in the escrow file, with both custodians.

## The weekly drill

The chart `charts/restore-drill` has the drill. **It is off and nothing deploys it.** Each run makes a scratch cluster from
the backups in R2, compares every table of every database with the source, prints one line per database, and deletes the
scratch cluster. It writes nothing to `pg` or to the backups.

| CronJob | Restores | Compares with |
| --- | --- | --- |
| `restore-drill-latest` | The newest state | `pg`: rows and a checksum of each table that did not change during the drill |
| `restore-drill-window` (optional) | The state 335 hours (13 days and 23 hours) ago | Nothing, because `pg` has moved on. Every table must be readable |

It fails if a table is missing or different, or if a database has only busy tables and one came back empty, a database does not answer, the restored state is more than one WAL segment (16 MiB)
behind, no table was found, or the scratch cluster cannot be made or deleted.

Start it by hand, and read the result:

```bash
kubectl -n databases create job --from=cronjob/restore-drill-latest restore-drill-by-hand
```

```bash
kubectl -n databases logs job/restore-drill-by-hand -c verdict -f
```

The first line, `restored in <n> seconds`, is the time of the restore for the RTO. If the log is not there yet, the steps before
still run: `source`, `restore`, `restored`, `source-after`. Afterwards delete the job.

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
python3 charts/restore-drill/files/restore-drill/restore_drill.py check --source 127.0.0.1:5001 --restored 127.0.0.1:5002 --logins <dir> core gateway users
```

Exit code 0 means that every table that did not change meanwhile is equal. A table that changed is only checked to be there; a note names it if it came
back empty. Stop the writes first if you must know that everything is equal. Exit code 1 means that something differs or does not
answer.

## Turn the drill on

After #905 is merged and the first base backup exists. One pull request for test, later one for prod.

1. Move the files into the add-on: `templates/`, `files/restore-drill` and `tests/` of `charts/restore-drill` to the same folders of
   `platform/addons/databases`, and `restoreDrill` of its `values.yaml` into the values of the add-on. Delete the chart. It cannot
   live in its own add-on, because PT015 lets only `databases` write in that namespace.
2. Set `restoreDrill.pythonImage` to the Python image that `platform/versions.yaml` pins for `status-page`, and add it to the pins
   of `databases`.
3. Add the Role and the RoleBinding of the drill to `platform/rbac/databases.yaml`, and the kinds that it creates to the AppProject of
   `databases`. `platform_tree.py check` names what is missing.
4. Move the path in `tests/unit/test_restore_drill.py` and take `charts/restore-drill` out of the target `test-platform-tenancy`.
5. `restoreDrill.enabled: true` in `values-test.yaml`. Start it by hand once, then write the date into the [inventory](README.md).
6. `window` only after 15 days of backups.

**No alarm reaches a person yet.** A failed drill is a failed Job. The issue and the page come from the alert bridge, S9.11. Until
then add an alert on `kube_job_status_failed` for these jobs or look every week.

**A decision for the owner:** the weekly drill on the *test* cluster with the backups of *prod* (S38.8) puts personal data of
prod on the test server. The safe default is that each cluster restores its own backups.

## Times

| Time | Value |
| --- | --- |
| Restore of the newest state (RTO) | Not measured on a server. In the lab 40 seconds for 50,500 rows |
| Age of the newest restored row (RPO) | Not measured on a server. `archive_timeout` allows one minute |

## What is proven

[Drill record](../../specs/issue-332-k3s-operations/drill-record.md), "Restore drill", on 2026-12-23, on k3d with the chart of #905: a good drill,
a drill to an earlier time, drills that must fail, and a restore by hand with the two policies above. **Not proven:** the encryption with our key, because the object store
of the lab does not know it, R2 itself, a restore with real amounts of data, and the alarm.
