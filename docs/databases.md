# In-cluster databases

One CloudNativePG cluster `pg` per environment holds the databases of all services
(epic E2). The add-on is `platform/addons/databases`. It is **on in test and prod**;
the [owner steps](#owner-steps) and the [switch-on order](#switch-on-order) turn it on. The
measurements behind the settings are in the
[spike record](../specs/issue-328-databases-spike/spike-record.md).

| Part | Test | Prod |
| --- | --- | --- |
| Operator, CloudNativePG 1.31.0 | 1 pod | 2 pods on different nodes |
| Barman Cloud plugin 0.16.0 | 1 pod | 2 pods on different nodes |
| Cluster `pg`, PostgreSQL 19 | 1 instance | 3 instances, one per node; a commit waits for one standby |
| Pooler `pg-pooler`, PgBouncer 1.26 | 1 pod | 2 pods |
| Backups to R2 | `backups-pg-rehearsal`, 3 days | `backups-pg`, 14 days |

Two switches: `enabled` is the operator with the plugin, `cluster.enabled` everything that
needs a sealed value: the cluster, the databases, the logins, the Pooler and the backups.

> **Never turn a switch back off where the cluster holds data.** Argo CD prunes what no
> longer renders. The cluster and everything it needs carry `Prune=false`. The CRDs of CloudNativePG come from its chart with
> `helm.sh/resource-policy: keep`, and Argo CD reads that as `Delete=false` only. A manual
> sync with prune after `enabled: false` therefore deletes the CRDs, every Cluster and its
> volumes.

## Databases and logins

Each entry of `databases` in `values.yaml` makes one database and the login that owns it. The
login has the name of the database or the name in `owner`. The operator revokes `CONNECT` from `PUBLIC`, so no login
gets into another database. No service receives a superuser: `enableSuperuserAccess` is
`false`.

A new service needs one entry, its password and its namespace. Its pods need the label
`vilna.io/egress-databases: "true"`: the network policies admit only labelled pods of the
namespaces that the map names.

The password is the Secret `<name>-login` (`username`, `password`) in `databases`. How it
reaches the service:

| Service | Way | State |
| --- | --- | --- |
| user-service | The owner seals the same password twice more: as `databases.users.copy`, which this add-on puts as the Secret `pg-role-users` into the namespace of the service for the migration, and inside the `DATABASE_URL` that user-service seals itself (owner step 4) | Ready; needs Sealed Secrets on |
| core-service | The same way: `databases.core.copy` becomes the Secret `pg-role-core` in the namespace of the service | Ready; needs the same. Whether the service gets a second login for its migrations, so that the running service does not own its tables, is open: decide it before sealing |
| api-gateway | [Two logins](#the-two-logins-of-the-gateway). A sealed copy of each password, but in a namespace of its own, `api-gateway-secrets`. The namespace of the gateway has routes, so Traefik reads its Secrets (ADR-52). The owner chose this on 2026-12-26 | The add-on `api-gateway-secrets` is on, with the sealed values ([Backend launch](backend-launch.md#decision-secrets-of-the-gateway)). The gateway must first read its passwords through the Kubernetes API |

### The two logins of the gateway

| Login | Used by | Connections | Secret here | Rights |
| --- | --- | --- | --- | --- |
| `iam_owner` | The migration Job | 10 | `gateway-login` | Owns the database `gateway` and its schema `public` |
| `iam_runtime` | The service and the Job `iam-bootstrap` | 40 | `gateway-runtime-login` | May connect and use the schema. **No right on any table** |

So the running service cannot change its own audit log, as long as its owner does not allow it.
The platform grants no right on a table: only the service knows which ones are append-only. The
migration Job `iam-migrate` of the gateway does it as `iam_owner`, before `iam-bootstrap` starts: it
runs the migrations and then gives `iam_runtime` exactly its rights on each table and sequence, in
one transaction. Nobody runs a file by hand. The Job fails when `iam_runtime` does not exist.

If the Job has not run, the service fails with `permission denied`; it never gets too much. The
gateway's team tested the Job on a PostgreSQL of their own (commit `39f0224`), not yet against this
add-on. The drill `rights` repeats the principle.

`iam_runtime` exists without a password until `databases.gateway.runtime.encryptedPassword` is
sealed ([owner step 5](#owner-steps)), so nobody can log in with it before. `iam_owner` uses
the password that `gateway` had: only the name in the Secret changes.

Both connect to `pg-rw`, never through the Pooler. The three pods of the service hold up to 34
connections during a rollout. The other 6 are what `iam-bootstrap` keeps open; its pool may grow
to 10, and with all pods at their limit the last 4 are refused and it tries again. Do not run
it during a rollout of the service.

**An old login goes in two steps.** A name in `retired` stays as a role that nobody can log in
with. A later pull request takes it out of the list; then Argo CD deletes the object and the
operator drops the role. That fails, and changes nothing else, while the role owns something:
`gateway` owns nothing once the database and its schema belong to `iam_owner`. **Do it only after
prod has synced with `retired: [gateway]`**: else the old object stays in prod with
its login, because it carries `Prune=false`. A table
that `gateway` made itself would stay with it, so nothing may use the database `gateway` before
the change.

A [restore](runbooks/postgres-restore.md) to a time before the change has the database of the old
owner; the check of the copy then fails for `gateway`.

## Certificate of the server

The operator signs the server with a CA of its own that lives 90 days. A client cannot pin that,
so with it `sslmode=require` is all there is. With `cluster.certificate.enabled` the cluster and
the Pooler use `pg-server-tls` from the private CA of [cert-manager](kafka.md#how-the-certificate-gets-there),
the same CA as for Kafka and Valkey.

| Part | Where |
| --- | --- |
| The certificate, one year, renewed 30 days before its end | `storeCertificates` of the add-on cert-manager; its names are those of the Services `pg-rw`, `pg-ro`, `pg-r` and `pg-pooler` |
| The copy into `databases`, every 10 minutes (3, 13, …) and once in every sync before the cluster changes | The CronJob `tls-copy` and the Job `tls-copy-now` |
| The CA for the services | `authorities.databases` of `platform/tenancy/values.yaml`: every service with the egress class `databases` has the ConfigMap `databases-ca` with the key `ca.crt` |

A client then connects with `sslmode=verify-full` and `sslrootcert` on that file.

**Neither the switch nor a renewal restarts PostgreSQL**: the operator loads the files into the
running servers. The switch rolls the Pooler, one pod after the other: a client through it may see
some refused connections for a few seconds and must try again. Measured on 2026-12-27 on a copy
of prod (three instances, two Pooler pods, a write every 0.2 seconds):

| Step | PostgreSQL pods and volumes | Direct writes | Writes through the Pooler |
| --- | --- | --- | --- |
| All of the prod step below | The same pods, starts and volumes | 0 of 219 failed | 3 of 208 failed, within 4 seconds |
| Renewal by the same CA, then a failover | Loaded without a restart | 2 failed at the failover | 0 of 169 failed |
| Renewal by **another** CA | Loaded without a restart | None failed | Every one failed after the next failover, until the Pooler restarted |
| The switch back off | The same pods | None failed | 1 failed |

So:

- **The Pooler reads the files only when it starts.** After a renewal it shows the old certificate
  until its next restart. A service with `sslmode=require` does not notice. Before a service uses
  `verify-full` on `pg-pooler`, somebody must restart the Pooler within the 30 days after each
  renewal (`kubectl rollout restart -n databases deployment/pg-pooler`). No alert reminds of it; add one
  before the first such service.
- **For a new CA** put the old and the new certificate into `authorities.databases` first, and
  restart the Pooler right after the change.

The account `tls-copy` may write the one Secret `pg-server-tls` and read the one source in
`cert-manager`. Until that Secret exists, it could create it with another type, for example as a
token of the operator, whose account has many rights in this namespace. The time is the few
seconds of the first sync, and the image and the script are pinned. Nothing else can start a pod
with that account except who may already change this namespace.

### The switch in prod

One merge brings the certificate, the CA for the services and the two logins, after both have worked in test. PostgreSQL does
not restart. The Pooler rolls one pod after the other, so a service through it sees some refused connections for a few
seconds and tries again. **Look before the merge that the database `gateway` of prod has no table.**

If the certificate is not there within 15 minutes, `tls-copy-now` fails and the sync ends before
the cluster changes: PostgreSQL goes on as before. Fix the cause and sync again.

The way back:

- **Certificate:** `cluster.certificate.enabled: false`. First take every service back from
  `verify-full` to `require`: the CA of the operator is not in `databases-ca`, so they would all
  be refused.
- **Logins: a revert is not enough.** Git would give the database back to `gateway`, but the
  schema and the tables stay with `iam_owner`, and both new logins stay. Correct forward instead.

**The AppProject of this add-on stays as it is.** It lets the add-on write all its kinds in the
namespaces of core-service and user-service, not only the copies. An Application of its own for the
copies would narrow that. It would protect little: project and chart are in the same repository
and pass the same review, and PT015 already refuses every other object there in each pull request.
It would also split the two sealed forms of one password over two Applications.

Do not add `api-gateway` to `additionalNamespaces` as a shortcut: the password would then be
readable by the proxy that faces the internet. The replicator is no way either: it would have
to read every Secret of the cluster, the sealing key included.

**Change of the password of user-service.** Make all three sealed forms in one run (owner
step 4) and merge the two values of this add-on and the `DATABASE_URL` of user-service close
together. The operator sets the new password at once; until user-service has restarted with
the new `DATABASE_URL`, its new connections fail. Plan a short interruption.
Step 4 also prints new values for `core` and `gateway`: discard them, or their passwords change
too. For core-service the same rule holds with its two values.

**Take the copy away from a service.** To remove `copy` in git is not enough: the SealedSecret
carries `Prune=false`, so it and its Secret stay, and the service knows the password. Stop the
service or give it another login, remove `copy`, delete the SealedSecret in the namespace of the
service by hand, and seal a new `encryptedPassword`. Only the new password ends the access.

## Pooler

| Service | Address | Why |
| --- | --- | --- |
| core, users | `pg-pooler.databases.svc:5432` | Transaction mode, native prepared statements work |
| gateway | `pg-rw.databases.svc:5432` | Advisory locks and `LISTEN` need a session |
| migrations of every service | `pg-rw.databases.svc:5432` | They take an advisory lock |

All use at least `sslmode=require`; the cluster and the Pooler are set to refuse a connection without
TLS. In transaction mode a session lock stays on the server connection after the client has
left: the spike measured that a lock taken through the Pooler blocked the next direct session.
Never point the gateway or a migration at it.

`pgbouncer.parameters` keeps the contract of user-service: 200 prepared statements per
client, a wait of at most 5 seconds for a connection, and the four tracked settings
(`statement_timeout`, `lock_timeout`, `idle_in_transaction_session_timeout`,
`plan_cache_mode`). `server_login_retry: 1` lets the Pooler follow a failover within about
a second of the new primary.

## Drills

```bash
make test-platform-databases
```

It checks the [versions](#postgresql-19-in-prod), builds a k3d cluster with three nodes, seals a random password per login with a throwaway key,
installs [Sealed Secrets](platform-tree.md) and this add-on with the values of `local`, and deletes
the cluster at the end. It needs Docker and about 4 GB of memory. The workflow
`databases-e2e.yml` runs it when a file of the two add-ons or of the drills changes. It is not a
required check. `uv run python ./scripts/platform_databases_e2e.py --only isolation`
runs one drill.

| Drill | What it proves |
| --- | --- |
| `settings` | `data_checksums` is `on`, `io_method` is `worker`, `shared_buffers` is 25 % of the memory limit and the server is PostgreSQL 19 or newer. The chart refuses an image with a floating tag (S25.1) |
| `isolation` | From the namespace of its service and on both addresses, each login reaches its own database only. The other databases, `postgres`, `app` and `template1`, another login and a connection without TLS are refused (S2.3, S25.2) |
| `network` | With a right password, a pod without the label and a pod of a foreign namespace reach neither address (S2.3) |
| `session` | On `pg-rw` the gateway keeps an advisory lock against others, loses it when it leaves, and receives a `NOTIFY`. The same test fails on `pg-pooler` (S25.3) |
| `pooler` | PgBouncer is 1.21 or newer and runs with the settings of the values. 15 clients more than it has server connections work with prepared statements while each pauses for 7 seconds; in session mode they would be cut off after 5 (S25.3) |
| `rights` | `iam_owner` makes tables; `iam_runtime` reads and writes them, but cannot change or empty the one that its owner made append-only, make a table or become the owner |
| `certificate` | The certificate of another CA goes on and is renewed. A client with `verify-full` gets in on both addresses, the server does not restart, and its pod and volume stay the same |
| `rollout` | New limits replace three instances while a service writes on both addresses, once with each way to replace the primary. No confirmed row is lost ([the numbers](#when-every-instance-is-replaced)) |
| `secrets` | Each password is in exactly the Secrets that `databases` names, in a search through all Secrets of the cluster, and there is no Secret of a superuser (S2.3, S25.2) |

What the drills do not prove: backups, which need an object store; more than one Pooler pod; Argo CD applying the add-on; the Job `tls-copy` with its rights (the drill `certificate`
writes the Secret itself; the run of 2026-12-27 used the Job); and the copy of the passwords for
the gateway, which belongs to another add-on ([Databases and logins](#databases-and-logins)).

## When every instance is replaced

A new limit, a new image or a new version of the operator replaces the pods of all instances: first the
standbys, one at a time, then the primary. For the primary the chart sets `primaryUpdateMethod: switchover`:
a standby that is new already takes over first. The default of the operator restarts the primary where it is.

Measured on 2026-12-28 on a GitHub runner, and nearly the same in a second run ([run 52388224528](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/52388224528), [the second](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/52395782527)):
three instances on three nodes, one Pooler pod, one row about every 0.1 seconds in a session of its own.

| The primary | All instances are new after | Longest time without a row, `pg-rw` and `pg-pooler` | Failed | Confirmed rows that are lost |
| --- | --- | --- | --- | --- |
| Restarts in place | 38 s | 15.9 s and 15.9 s | 11 of 246 and 93 of 336 | 0 |
| Hands over (`switchover`) | 49 s | **6.5 s and 6.4 s** | 5 of 391 and 9 of 406 | 0 |

So a service must connect again and repeat a write that failed. Afterwards the primary is another pod than
before; both addresses follow it.

### When R2 does not answer meanwhile

The old primary sends the rest of its log (WAL) to R2 before it stops, and nobody can write until it has stopped.
The operator allows an hour for that. The chart allows a minute (`switchoverDelay: 60`); then the old primary
is stopped at once. The same limit counts at a failover.

**The minute is no hard cap.** When the standby that takes over lacks WAL, it waits until that arrives from the archive, or until an admin
decides. With an R2 that does not answer this can take longer.

**Keep both settings when you go back to an older version of the chart.** Without `switchover` the primary restarts in place under
`stopDelay` (default 1,800 s), and with a silent R2 nobody could write for up to 30 minutes.

Measured on 2026-12-29 ([run 52413626355](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/52413626355)) with an archiver that is held still while the primary
hands over: nobody could write for **71.4 s**, 442 rows were confirmed on `pg-rw` and 450 on `pg-pooler`, and none was lost.
All instances were new after 117 s, and no segment waited any more on the old primary. The drill has no R2: it shows the
waiting and the queue, not an upload.

What happens to the last WAL:

- **No confirmed row is lost.** The old primary has written its last checkpoint and sent the WAL to the standbys before it waits for
  R2. The new primary compares its position with that one, and waits when WAL is missing. Only when the disk is so slow that the checkpoint
  itself takes longer than the minute, that comparison is gone; then a commit is still on one standby, but maybe not on the new primary.
- **The segments that R2 does not have stay on the volume of the old primary.** They are sent when it starts again, before it joins as
  a standby. While R2 still does not answer it does not join, so prod runs with one standby. Writes go on, and
  `DatabaseArchiveLag` reports the new primary, whose segments wait too.
- **Do not delete that volume before.** The new primary does not send those segments again, so the archive would have a gap, and a restore to a
  time after it would need a newer base backup. If the volume is lost, make a base backup at once.

### Where the primary is

Each of the three nodes holds one instance, so after a switchover the primary may be on `main-3`, the node that loses CPU time to its host
(the alert `NodeCpuMissing`). Look after each rollout, also in the cluster view (Cluster `pg`, `status.currentPrimary`):

```bash
kubectl get pods -n databases -l cnpg.io/cluster=pg -L cnpg.io/instanceRole -o wide
```

To move it, an admin of the cluster names a healthy standby on another node. Nobody can write for some seconds, as above, so choose a
quiet hour:

```bash
kubectl cnpg promote pg <pod of the standby> -n databases
```

That needs the [plugin of the operator](https://cloudnative-pg.io/docs/current/kubectl-plugin) and a login that may change the cluster. In prod that
is the [emergency access](kube-access.md), which nobody has tried yet. Git cannot name the primary.

With one instance, as in test, nobody can take over: the database is away until its pod is back.

## Connection and memory sizing

```bash
uv run python ./scripts/platform_databases.py size
```

`make test-platform-tree` runs it too. It adds up the limits of the logins, which are the
direct connections plus the pool of each Pooler pod (20), and the memory at `max_connections`: 3 MiB per
connection (2.5 MB measured), `shared_buffers`, `work_mem` for 16 queries and the autovacuum
workers. Over a limit it fails and names the service to shrink.

| | core | gateway | users | Sum with reserve | Memory |
| --- | --- | --- | --- | --- | --- |
| Test | 25 | 10 + 40 | 25 | 110 of 150 | 962 of 1,024 MiB |
| Prod | 45 | 10 + 40 | 45 | 150 of 150 | 962 of 1,024 MiB |

The gateway got its 20 more connections from the reserve of the Pooler, 5 per service and pod.
PgBouncer uses a reserve only when a client has waited for 3 seconds. Without it a client waits
for one of the 20 connections, at most 5 seconds, as before. To raise `max_connections` instead
would restart every instance.

Prod is full. A fourth service, or a third Pooler pod, needs a larger memory limit first.

Memory of the add-on per environment:

| | Requests | Limits |
| --- | --- | --- |
| Test (one node) | 0.8 GiB | 1.9 GiB |
| Prod (three nodes) | 2.0 GiB | 5.1 GiB |

Measured at rest: about 0.25 GiB with one instance and 0.65 GiB with three.

An instance may use at most 4 CPUs, a Pooler pod 1. On 2026-12-28 the busiest instance used 0.16 at
rest. A change of a limit [replaces every instance](#when-every-instance-is-replaced). With one
instance, as in test, there is no Service `pg-ro`.

| | Test | Prod |
| --- | --- | --- |
| Plan for all data of the environment | 1.85 GB | 5.5 GB, also for Kafka and Valkey |
| Left of it at the requests of this add-on | 1.1 GB | 3.3 GB |
| Left of it at the limits | nothing, 0.2 GB over | nothing |
| Kafka and Valkey and this add-on, at the requests | 2.1 GB | 6.0 GB |
| The same at the limits | 3.9 GB | 10.8 GB |
| Memory of the cluster | 24 GB | 72 GB, 48 GB with one node down |

**Both clusters have room, the group "data" of the plan does not at full load.** The plan has a
peak of 25 GB with 7.0 GB of node overhead (measured on 2026-12-17; the table in
`architecture.md` still has 3.1 GB and a peak of 21 GB). If every part of this add-on reached
its limit, prod would need about 3.8 GB more, 29 of 48 GB; with Kafka and Valkey
([Kafka](kafka.md#memory)) at their limits too it would need 5.3 GB more, about 30 of 48 GB.
Test would need about 11 of 24 GB: 2.3 GB of overhead, 3.0 GB of platform, 1.95 GB of apps and
3.9 GB for the limits of all data.

## Failure behaviour

Measured with three instances, two Pooler pods and a client that writes every 0.2 seconds.
These runs used the network policies as they were before the reviews. With the final ones only
the forced deletion was repeated: 25 s on both paths, and one more Pooler error after that.

| Failure of the primary | Direct writes back after | Through the Pooler |
| --- | --- | --- |
| Pod deleted | 16 s | 19 s |
| Pod deleted by force | 25 s | 35 s |
| Node stopped | 78 s | 79 s |
| Node stopped, the only plugin pod on it | **no failover until the node came back** | same |

The last line is why prod runs two plugin pods. The operator asks the plugin during every
reconciliation and does nothing without an answer.

The same happens when the only CoreDNS pod is on the lost node: the operator cannot resolve
the plugin. So prod keeps two of them ([Second CoreDNS pod](cluster-dns.md)).

### A standby does not come back

`DatabaseStandbyNotStreaming` fires, or the cluster stays in the phase *Waiting for the
instances to become active*, while the primary and the other standby are healthy. Writes go
on, but with one more loss they stop. First give the standby 30 minutes: it may still replay.
Also check that no older sync of the Application `databases` is still running: no newer commit
starts before it ends. If one is, end it as described under
[It never ends](runbooks/stuck-application.md#it-never-ends).

Then rebuild it through git, in `values-prod.yaml`:

```yaml
standbyRepair:
  instance: pg-1
  # metadata.uid of the PersistentVolumeClaim pg-1, from the cluster view
  volumeUid: 00000000-0000-0000-0000-000000000000
```

1. Give `prod` in `platform/rbac/databases.yaml` its own list with the `Role` and `RoleBinding`
   `standby-repair` of that instance (`git show 60680670a -- platform/rbac/databases.yaml` shows
   them), open a pull request and merge it. **This deletes the data of that instance.**
2. The Job `standby-repair` stops with an error unless the instance is not a primary and has
   not been ready for 30 minutes, all others are healthy, and archive and last backup are good.
3. It then sets `alpha.cnpg.io/unrecoverable` on the Pod. The operator deletes the Pod and its
   volume, which can take up to 30 minutes, and clones a new standby from the primary.
4. When all three instances are healthy, take the values and the two pins out again.

The new instance has the old name but a new volume. So the Job, which runs in every sync, does
nothing to it. If the Job fails, the sync stops before the cluster: correct or remove the values.

The annotation is documented by CloudNativePG as experimental. Do not lower `instances`
instead: the operator chooses which instance goes.

First real use: 2026-12-30, `pg-1` in prod. The clone took about 20 seconds, and at 11:32 UTC
both standbys streamed.

## Backups and point-in-time restore

The Barman Cloud plugin (open source, and [the owner's choice](../specs/issue-307-k8s-native-platform/owner-decisions.md#backups-of-the-databases)) archives every WAL segment, at least one per minute while something
is written, and takes a base backup every day at 01:15 UTC and right after the start. It
needs no elevated right: it works in the namespace `databases` only.

Every object is encrypted with a key of ours (`sse-key` in the Secret `backup-s3`, SSE-C). R2
uses the key for the request and does not keep it, so another token that can read the bucket
gets nothing ([R2 buckets](r2-buckets.md), R2). It does not protect against Cloudflare itself.
**Without the key no backup can be restored**, so it is in the escrow (owner step 2). Never
change it in place: old objects would become unreadable. A new key needs a new
`destinationPath`, and the old key stays in the escrow until the old archive has expired. To
restore from that archive, make a second ObjectStore with the old key and path. The chart cannot
do that yet: its path is fixed. **In test**, where the backups may be lost, a wrong key is
replaced like this: empty the bucket, merge the new sealed `sse-key`, and take a new base backup.
Nothing reports a key that differs from the escrow file. Only the restore drill shows it.

The database can delete its own backups, because its token may write to the bucket and the
bucket has no lock. Before prod data moves, the [locked copy](backup-copy.md) must work, and one
restore from it must have passed. Reading an encrypted object needs the key, so the copy runs in
the cluster. Its chart exists and is not part of this add-on yet.

A restore never touches `pg`. `restore.enabled: true` makes a second cluster, `pg-restore`,
from the archive, at the newest state or at `restore.targetTime`, and a Job that counts the rows
of every service database and compares them with `pg`. How to run the drill and what to do after a
real loss: [Restore PostgreSQL](runbooks/postgres-restore.md). A target before the first base
backup fails with `no target backup found`, and the new cluster stays empty.

`serverName` is `pg-` and the major version that wrote the backup; each major version has its own
archive.

## Audit log

PostgreSQL writes to the log of its pod (S36.43):

| Event | Setting |
| --- | --- |
| Every login that is let in, with user, database and address | `log_connections: authorization` |
| Every `CREATE`, `ALTER`, `DROP`, `GRANT` and change of a role | `log_statement: ddl` |
| Every statement above 500 ms | `log_min_duration_statement: 500ms` |

The lists of bind values are never logged, but **the log can hold customer data**: the detail of
an error names the values, for example `Key (email)=(…) already exists` or `Failing row contains
(…)`. Treat the log as personal data. The collector of S9.3 drops the fields `detail`,
`context`, `query` and `internal_query` and the text of statements before the log leaves the node. A restored copy writes
the same audit log.

Never write a password into a statement: `ALTER ROLE … PASSWORD
'…'` would be logged with it. Passwords change only through the sealed Secret; the operator
hides its own statement.

In test the [log store](edge-and-logs.md) keeps these lines for 48 hours, in prod for three days or until it holds
8 GiB, whichever comes first, cut to fields of a known form.

## Alerts

`platform/addons/observability/templates/databases.yaml`, on once `databases` is a target:

| Alert | Fires when |
| --- | --- |
| `DatabaseArchiveLag` | A WAL segment waits and none has left for 5 minutes |
| `DatabaseBackupFailed` | The newest failed base backup is newer than the newest good one |
| `DatabaseBackupTooOld` | The newest base backup is older than 26 hours |
| `DatabaseStandbyMissing` | Fewer synchronous standbys than a commit waits for |
| `DatabaseStandbyNotStreaming` | One standby has not followed the primary for 15 minutes |
| `MetricsSourceMissing` | No instance reports that it is up |

`DatabaseArchiveLag` counts the waiting segments. When the object store does not answer, the
archive command hangs for about five minutes. Until then `failed_count` stays 0 and the
condition `ContinuousArchiving` stays `True`, so neither can carry the alert.

## PostgreSQL 19 in prod

**Test and prod start on the newest release of PostgreSQL 19.** The owner decided this on
2026-12-27: "Let's use the latest PostgreSQL as we can but starting from PostgreSQL 19". Today that
is 19.0. It replaces the rule of the plan that prod waits for 19.1. PostgreSQL 18 is no longer a
way to start.

**What the owner accepts with a first release:**

- 19.0 has run in few places. Errors that others find in the first months are repaired in 19.1 and
  later, not before. Such an error can cost data or give a wrong answer without any message.
- There is no way back to 18: no server of 18 reads the data of 19. The only way back is a restore
  into another 19.
- The drills cover our own use, not every feature: TLS, roles, the Pooler, a restore, a failover.

**What lowers the risk:**

- The [restore drill](runbooks/postgres-restore.md) passes in test before the first prod data.
- Prod has backups from the first day: without them the cluster does not render. The first base
  backup is completed before a service writes.
- Checksums find damaged pages, and a commit waits for a second server.
- Update to 19.1 soon after its release.

**The update to 19.1** changes files of the server only. It needs no `pg_upgrade`, and the
archive stays `pg-19`:

1. Read the release notes of 19.1. Some minor releases ask for a step after the update, such as
   `REINDEX`.
2. One pull request with the new tag and digest in `values.yaml` and in `platform/versions.yaml`.
   Set `cluster.allowFirstRelease` back to `false` in every environment in the same change. The
   [drills](#drills) run with the new image there.
3. Both clusters update with this one merge, because `platform/versions.yaml` allows one pin per
   major version. So before it a restore drill must pass with the new image on a throwaway cluster;
   the drills of the pull request do not cover backups.
4. The operator updates the standbys first and then the primary. The pod of the primary starts
   again without a switchover, so every environment is without a primary until then. Plan some
   minutes: a server that does not have the image yet must first load it.

The switch does not know which major version it was meant for. While it is `true`, 20.0 would render
too, so step 2 must not be forgotten. After it a tag `X.0-...` is refused again.

A second check covers the other files that name an image, in this repository or in the checkout
of a service (S25.5):

```bash
uv run python ./scripts/platform_databases.py versions --root .
```

It reads the YAML files, Dockerfiles and Tiltfiles and fails on an image of PostgreSQL that is
older than 19 or does not name its major version. In this repository it also fails on an operator
older than 1.31. A unit test runs it here on every pull request. It does not read `.env`
files, shell scripts, `node_modules`, `vendor`, `target` and the folders of tools such as `.venv`.
A version from a variable without a default, or from a matrix, counts as unknown. A default in the
line, as in `${POSTGRES_VERSION:-19}`, is checked, not the value at run time. So a workflow has to
name `postgres:19`. This holds for `image:`, `container:`, `uses: docker://` and `FROM`. In other places,
such as `docker run` or `{image: …}` on one line, the check sees only a version that is written out.
It does not see `{repository: postgres, tag: 16}` on one line, `newTag` of Kustomize, or an image
under another name.
The services do not run it yet: on 2026-12-24 api-gateway still had 16.

A later major version is another matter: the operator then runs `pg_upgrade` in place, the services
are down meanwhile, and the chart writes to a new archive. How that goes, and what the drill from 18
to 19 showed: [Upgrade PostgreSQL](runbooks/postgres-upgrade.md).

## Scale-out path

Do nothing below 300 transactions per second. That is about half of the 660 that the spike
measured through the Pooler with three instances on a developer computer, before the wait for a
connection grew; the servers have not been measured. No service is near it today: none uses `pg`
yet. Above it, or when clients wait at the Pooler or memory reaches its limit for a week, take
the first step that removes the cause:

1. **A slow statement.** Fix it: the audit log names statements above 500 ms.
2. **A bigger instance.** `cluster.resources` and `cluster.parameters`; `platform_databases.py
   size` checks them. The instances restart one by one.
3. **Reads on a standby.** Prod has two. A service reads from `pg-ro.databases.svc:5432` where it
   may see data that is some milliseconds old. This add-on has no Pooler for it yet.
4. **A cluster of its own** for the service that causes the load. Its database moves by a dump or by
   logical replication.
5. **Citus**, only when one table no longer fits on one node. It needs another image and a new
   review of the licence (AGPL-3.0).

Test has one node, and two instances never share a node by default, so `cluster.instances: 2`
alone leaves the second one Pending. **While it is Pending the operator does not replace `pg-1`:**
in the drill the database stayed down after the loss of that pod. So a dry run takes two changes:

1. Set `cluster.antiAffinity: preferred` alone. `pg-1` restarts. Wait until the cluster is Ready.
   The running pod keeps its old rule until then, and that rule also keeps other pods away.
2. Set `cluster.instances: 2` and wait for the standby.

Then set both back in one change. The operator deletes the volume of the second instance.

If the second instance is already Pending, `preferred` does not help any more. Set `instances: 1`,
and then an operator with cluster access deletes the claim and the pod of `pg-2`, and nothing of
`pg-1`:

```bash
kubectl -n databases delete pvc pg-2 --wait=false
```

```bash
kubectl -n databases delete pod pg-2 --wait=false
```

## Owner steps

No pull request and no agent does these. `kubeseal --raw` prints a value that is safe to
commit. Take `sealing-test.crt` or `sealing-prod.crt` out of the escrow file as in
[Platform tree](platform-tree.md), and run everything once per environment.

1. Create the R2 token `cnpg-backup-<env>` with Object Read & Write for the one bucket
   `backups-pg-rehearsal` (test) or `backups-pg` (prod); issue 803. Seal its two halves. The
   input stays invisible:

   ```bash
   (set -o pipefail; read -rsp 'Value, then Enter: ' v; echo; printf %s "$v" | kubeseal --raw --scope strict --namespace databases --name backup-s3 --cert sealing-test.crt --from-file=/dev/stdin)
   ```

   Run it once for the access key ID (`backup.encryptedCredentials.id`) and once for the
   secret access key (`backup.encryptedCredentials.secret`).
2. Make the key that encrypts the backups. Set `ESCROW_DIR` to the folder of
   [Cluster secrets](cluster-secrets.md), outside the repository. The first command writes it only in encrypted form,
   into the escrow folder, and asks twice for a passphrase; use the one of the escrow. The
   second one seals it for `backup.encryptedCredentials.sse-key`:

   ```bash
   (set -eo pipefail; umask 077; [ ! -e "$ESCROW_DIR/backup-sse-key-test.enc" ] || { echo "The key exists; do not replace it"; exit 1; }; openssl rand -base64 32 | tr -d '\n' | openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt -out "$ESCROW_DIR/backup-sse-key-test.enc")
   ```

   ```bash
   (set -o pipefail; openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -in "$ESCROW_DIR/backup-sse-key-test.enc" | kubeseal --raw --scope strict --namespace databases --name backup-s3 --cert sealing-test.crt --from-file=/dev/stdin)
   ```

   Keep two offline copies of the file in two places, for prod before any data moves there. For test
   one copy is enough to start. Use an own key for prod (`-prod`).
3. Make the two certificate pairs by which the operator and the plugin know each other. They
   are valid for 10 years and protect nothing outside the namespace:

   ```bash
   (set -eo pipefail; umask 077; d=$(mktemp -d -p /dev/shm); trap 'rm -rf "$d"' EXIT; for s in server:barman-cloud:serverAuth client:barman-cloud-client:clientAuth; do IFS=: read -r side name use <<< "$s"; openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 3650 -subj "/CN=$name" -addext "subjectAltName=DNS:$name" -addext "extendedKeyUsage=$use" -keyout "$d/$side.key" -out "$d/$side.crt"; for f in crt key; do echo "plugin.encryptedTls.$side.$f:"; kubeseal --raw --scope strict --namespace databases --name "barman-cloud-$side-tls" --cert sealing-test.crt --from-file="$d/$side.$f"; echo; done; done)
   ```

4. Make and seal the passwords. Nothing prints a password itself, and nobody can read it
   later, so every sealed form of one password comes from the same run. The two values of
   `users` come from user-service, because its own connection string holds the same password:
   its `scripts/service/seal-values.py --env test --cert sealing-test.crt`
   ([user-service#641](https://github.com/VilnaCRM-Org/user-service/pull/641)) prints them as
   `databases.users.encryptedPassword` and `databases.users.copy.encryptedPassword`. Run it
   once for each environment and use all of its lines together. This makes the other two:

   ```bash
   (set -eo pipefail; for name in core gateway; do echo "databases.$name.encryptedPassword:"; openssl rand -hex 24 | tr -d '\n' | kubeseal --raw --scope strict --namespace databases --name "$name-login" --cert sealing-test.crt --from-file=/dev/stdin; echo; done)
   ```

   For prod take `sealing-prod.crt` and `--env prod`. The copy of core-service waits for the
   decision about its second login. Nobody can read the first password later, so **make both
   values of `core` again in one run** when the copy comes.
5. For the [two logins of the gateway](#the-two-logins-of-the-gateway), when you seal the
   values of the gateway ([step 3](backend-launch.md#the-gateway-in-test)): nobody can read the first password of
   `gateway-login`, so make both new. Each password has two sealed forms from one run, one for
   this add-on and one for the Secret of the gateway:

   | Login | Value of this add-on | Name for `kubeseal` here | Secret of the gateway |
   | --- | --- | --- | --- |
   | `iam_owner` | `databases.gateway.encryptedPassword` | `gateway-login` | `iam-migrate-database` |
   | `iam_runtime` | `databases.gateway.runtime.encryptedPassword` | `gateway-runtime-login` | `iam-control-database` |

   Run it once for `iam_owner` and once for `iam_runtime`. It makes the password itself and never shows it. The first
   line belongs to this add-on, the second is `secrets.<Secret of the gateway>.encrypted` of `api-gateway-secrets`:

   ```bash
   (set -o pipefail; p=$(openssl rand -hex 32) || exit 1; for t in databases/gateway-login api-gateway-secrets/iam-migrate-database; do printf %s "$p" | kubeseal --raw --scope strict --namespace "${t%/*}" --name "${t#*/}" --cert sealing-test.crt --from-file=/dev/stdin; echo; done)
   ```

   ```bash
   (set -o pipefail; p=$(openssl rand -hex 32) || exit 1; for t in databases/gateway-runtime-login api-gateway-secrets/iam-control-database; do printf %s "$p" | kubeseal --raw --scope strict --namespace "${t%/*}" --name "${t#*/}" --cert sealing-test.crt --from-file=/dev/stdin; echo; done)
   ```

   For prod run both again with `sealing-prod.crt`. When you seal all values of the gateway at once, its
   [script](backend-launch.md#option-1-in-detail) prints these four lines too, and you need neither command.
6. Accept or reject the backup plugin in the spike record.

## Switch-on order

Test completely before prod. **Steps 2 to 4 go together in one pull request**: the order of the
sync puts the operator before the cluster, and the alerts watch from the first minute. In test
they are done. The daily check of the buckets does not see these backups yet (step 3, for test
too). Values may be committed before, while the add-on is off, but a certificate only
together with its key. The other steps are pull requests of their own.
Refresh the digests in
`platform/versions.yaml` each time.

| Step | Change | Check |
| --- | --- | --- |
| 0. Sealed Secrets | It is on in test and prod. Without it nothing below unseals. Step 1 of the switch-on order in [Platform tree](platform-tree.md#switch-on-order), with its custody step. Its namespaces, `cert-manager` too, must exist first | The controller is Healthy in this environment |
| 1. Namespace | Done. `databases: {enabled: true}` in `namespaces`; `databases` in `additionalNamespaces` of `sealed-secrets`, with its two pins in `platform/rbac/sealed-secrets.yaml`. The list in the values file of the environment replaces the default, so add to it and take nothing out | Both Applications are Healthy |
| 2. Operator | Done. `enabled: true` and `plugin.encryptedTls` in `databases` | Healthy; no cluster yet |
| 3. Cluster | Done. `cluster.enabled: true`, `backup.endpoint` (`https://<account>.r2.cloudflarestorage.com`), the other sealed values, and the `copy` of user-service. In prod first the second CoreDNS pod, the copy to `backups-pg-locked`, and `scripts/r2_backup_inventory.py` and `scripts/r2_backup_rules.py` for the layout of Barman, or the daily check does not see these backups | The Cluster is Ready and the first base backup is completed |
| 4. Alerts | Done. `{namespace: databases, ports: [9187]}` in `targets` of `observability`, with its two pins in `platform/rbac/observability.yaml` | No alert `MetricsSourceMissing`. Before prod data moves, a test alert must arrive in Slack (step 2 in [Platform tree](platform-tree.md#switch-on-order)) |
| 5. Restore drill | [Restore PostgreSQL](runbooks/postgres-restore.md) (S2.8, S22.1), with the key from the escrow file, not from the cluster (its step 2, `restore.encryptedSseKey`) | The rows of the chosen time |
| 6. Services | For core-service and user-service, whose namespaces are there, must have no routes (ADR-52), and are open to Sealed Secrets already: rule PT019 refuses a copy for a namespace with routes, for the other environment, or with another type or scope. The `copy` of core-service, after the decision about its second login, together with a new `core.encryptedPassword` ([step 4](#owner-steps)); then the connection of each service in its own chart | Its readiness probe |

**If the first sync does not end**, look at the SealedSecrets first, then at the pod of the plugin.
A sync that is running does not take a newer commit. A certificate pair that opens but does not
fit, for example client and server swapped, lets it run for ever. After the correction is merged,
end it as in [It never ends](runbooks/stuck-application.md#it-never-ends). A wrong R2 token shows
only in the alerts of the backups: seal it again, and the archive catches up.

**A new cluster needs an empty path in the bucket.** The plugin refuses to archive into `pg-19/` when files
of an earlier cluster are there. No backup is made then, and the WAL fills the disk. So after the loss of
the whole cluster in test, first empty `backups-pg-rehearsal`. In prod never empty the bucket: restore from it
([Restore PostgreSQL](runbooks/postgres-restore.md)).

**A Healthy Application does not prove a backup.** A quarter of an hour after the switch-on, look into the bucket
in Cloudflare: `pg-19/wals` and, after the first base backup, `pg-19/base` hold objects.

In the first minutes of step 3 a database may report `role "..." does not exist`. The operator
tries again every 30 seconds; the message goes away when the login is there.

## What prod still needs

State of 2026-12-29. The databases of prod are on since 2026-12-28 ([980](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/980)). The open rows were to be done before the first real data. The API has been public since 2026-12-30, and the rows marked Open are still open.

| # | What | Who | State |
| --- | --- | --- | --- |
| 1 | The namespaces `sealed-secrets`, `cert-manager` and `databases` in `platform/addons/namespaces/values-prod.yaml` | Claude, owner merges | Done. The tenancy has already made those of the services |
| 2 | Sealed Secrets on in prod, only after `make cluster-secrets-verify-escrow ENV=prod` and the prod row of the [custody record](cluster-secrets.md#custody-record) | Owner, Claude | Done. The copy was opened and its key compared on 2026-12-27. An offline copy and a second custodian are open |
| 3 | `databases` in `additionalNamespaces` of prod, with its pins | Claude, owner merges | Done |
| 4 | Own values for prod: [owner steps](#owner-steps) 1 to 4 with `sealing-prod.crt`, the bucket `backups-pg`, an own `sse-key` and the namespaces without `-test` | Owner | Done. The sealed values are in `platform/addons/databases/values-prod.yaml` |
| 5 | A second CoreDNS pod. Without it the loss of one server can stop the failover ([Failure behaviour](#failure-behaviour)) | Claude, owner merges | Done with the add-on [`cluster-dns`](cluster-dns.md) |
| 6 | The locked copy of the databases: the bucket `backups-pg-locked`, two tokens and five sealed values for the add-on `backup-copy` ([owner steps](backup-copy.md#owner-steps)) | Owner, Claude | On in prod. Open: the first copy, its check and the [restore from it](runbooks/live-drills.md#locked-restore) |
| 7 | `scripts/r2_backup_inventory.py` and `scripts/r2_backup_rules.py` read the layout of Barman. Today they look for pgBackRest, so the daily check would not see these backups | Claude, owner merges | Open |
| 8 | In test: a [restore drill](runbooks/postgres-restore.md) with the key from the escrow, and [`locked-restore`](runbooks/live-drills.md#locked-restore) | Owner | Open. The databases are on in test, and the [weekly drill](runbooks/postgres-restore-drill.md) is on there too |
| 9 | The alerts: `{namespace: databases, ports: [9187]}` in `targets` of `observability` in prod, with its pins, together with the cluster. Before that a test alert arrives in Slack | Claude, owner | The target is on. The test alert is open |
| 10 | The owner accepts the [open risk](#open-risk) and the backup plugin | Owner | Open |
| 11 | The version of PostgreSQL | Owner | Decided on 2026-12-27: 19.0 now, 19.1 when it is out ([PostgreSQL 19 in prod](#postgresql-19-in-prod)) |

## Open risk

The operator may patch its own two webhook configurations. Kubernetes limits that right to the
objects, not to their content, so somebody who takes over the operator pod could point a
webhook at other kinds of objects in the whole cluster. The operator needs the right to renew
its certificate. The owner has not accepted this risk yet; `enabled: true` in prod does.

## Upgrades

- **Plugin:** `platform/versions.yaml`, both images in `values.yaml` and
  `files/objectstores-crd.yaml` (indented for yamllint) change together; a unit test compares
  them. A new sidecar
  image restarts the instances one by one, the primary last.
- **Operator:** read the release notes for the next minor. Version 1.31 supports Kubernetes
  1.35 to 1.37 and lists 1.34, which the clusters run, as tested only.
- **PostgreSQL minor release:** a new tag and digest; standbys first, then the primary.
