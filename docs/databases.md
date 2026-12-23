# In-cluster databases

One CloudNativePG cluster `pg` per environment holds the databases of all services
(epic E2). The add-on is `platform/addons/databases`. It is **off in every environment**;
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
> longer renders. The objects of the cluster carry `Prune=false`, but the CRDs of
> CloudNativePG come from its chart with `helm.sh/resource-policy: keep`, and Argo CD reads
> that as `Delete=false` only. Pruning a CRD deletes every Cluster and its volumes.

## Databases and logins

Each entry of `databases` in `values.yaml` makes one database and one login with the same
name. The login owns the database. The operator revokes `CONNECT` from `PUBLIC`, so no login
gets into another database. No service receives a superuser: `enableSuperuserAccess` is
`false`.

A new service needs one entry, its password and its namespace. Its pods need the label
`vilna.io/egress-databases: "true"`: the network policies admit only labelled pods of the
namespaces that the map names.

The password is the Secret `<name>-login` (`username`, `password`) in `databases`. The
service needs the same Secret in its own namespace. There are two ways, and the owner picks
one:

- **Replicator.** The Secret already carries the annotation for the add-on `replicator`,
  which copies it. The replicator must then be allowed to read every Secret
  ([Platform tree](platform-tree.md), step 6).
- **Seal twice.** The owner seals the same password a second time for the namespace of the
  service. Sealed Secrets must then work in that namespace, which the rules forbid where a
  namespace has routes ([Platform tree](platform-tree.md)), and a rotation touches two files.

The replicator is the way of the plan and needs no change of a rule.

## Pooler

| Service | Address | Why |
| --- | --- | --- |
| core, users | `pg-pooler.databases.svc:5432` | Transaction mode, native prepared statements work |
| gateway | `pg-rw.databases.svc:5432` | Advisory locks and `LISTEN` need a session |
| migrations of every service | `pg-rw.databases.svc:5432` | They take an advisory lock |

All use `sslmode=require`. In transaction mode a session lock stays on the server
connection after the client has left: the spike measured that a lock taken through the
Pooler blocked the next direct session. Never point the gateway or a migration at it.

`pgbouncer.parameters` keeps the contract of user-service: 200 prepared statements per
client, a wait of at most 5 seconds for a connection, and the four tracked settings
(`statement_timeout`, `lock_timeout`, `idle_in_transaction_session_timeout`,
`plan_cache_mode`). `server_login_retry: 1` lets the Pooler follow a failover within about
a second of the new primary.

## Connection and memory sizing

```bash
uv run python ./scripts/platform_databases.py size
```

`make test-platform-tree` runs it too. It adds up the limits of the logins, which are the
direct connections plus 25 per Pooler pod, and the memory at `max_connections`: 3 MiB per
connection (2.5 MB measured), `shared_buffers`, `work_mem` for 16 queries and the autovacuum
workers. Over a limit it fails and names the service to shrink.

| | core | gateway | users | Sum with reserve | Memory |
| --- | --- | --- | --- | --- | --- |
| Test | 30 | 30 | 30 | 100 of 150 | 962 of 1,024 MiB |
| Prod | 55 | 30 | 55 | 150 of 150 | 962 of 1,024 MiB |

Prod is full. A fourth service, or a third Pooler pod, needs a larger memory limit first.

Memory of the add-on per environment:

| | Requests | Limits |
| --- | --- | --- |
| Test (one node) | 0.7 GiB | 1.9 GiB |
| Prod (three nodes) | 2.0 GiB | 5.1 GiB |

Both fit the plan, which reserves about 5.5 GB for all prod data. Of the 48 GB that are left
when one prod node is down, the plan uses 25 GB at its peak with 7.0 GB of node overhead.

## Failure behaviour

Measured with three instances, two Pooler pods and a client that writes every 0.2 seconds:

| Failure of the primary | Direct writes back after | Through the Pooler |
| --- | --- | --- |
| Pod deleted | 16 s | 19 s |
| Pod deleted by force | 25 s | 35 s |
| Node stopped | 78 s | 79 s |
| Node stopped, the only plugin pod on it | **no failover until the node came back** | same |

The last line is why prod runs two plugin pods. The operator asks the plugin during every
reconciliation and does nothing without an answer.

The same happens when the only CoreDNS pod is on the lost node: the operator cannot resolve
the plugin. k3s runs one CoreDNS pod. Give prod a second one before `cluster.enabled`.

## Backups and point-in-time restore

The Barman Cloud plugin archives every WAL segment, at least one per minute while something
is written, and takes a base backup every day at 01:15 UTC and right after the start. It
needs no elevated right: it works in the namespace `databases` only.

A restore never touches `pg`. It makes a second cluster from the archive:

```yaml
apiVersion: postgresql.cnpg.io/v1
kind: Cluster
metadata: {name: pg-restore, namespace: databases}
spec:
  instances: 1
  imageName: <the imageName of pg>
  storage: {size: 10Gi, storageClass: local-path}
  bootstrap:
    recovery:
      source: pg
      recoveryTarget: {targetTime: "2026-12-23 21:41:53+00"}
  externalClusters:
    - name: pg
      plugin:
        name: barman-cloud.cloudnative-pg.io
        parameters: {barmanObjectName: pg, serverName: pg}
```

The network policies select the cluster `pg` by name, so a restore through Argo CD needs its
own policy; story S2.8 adds it with the drill. A target before the first base backup fails
with `no target backup found`, and the new cluster stays empty.

## Alerts

`platform/addons/observability/templates/databases.yaml`, on once `databases` is a target:

| Alert | Fires when |
| --- | --- |
| `DatabaseArchiveLag` | A WAL segment waits and none has left for 5 minutes |
| `DatabaseBackupFailed` | The newest failed base backup is newer than the newest good one |
| `DatabaseBackupTooOld` | The newest base backup is older than 26 hours |
| `DatabaseStandbyMissing` | Fewer synchronous standbys than a commit waits for |
| `MetricsSourceMissing` | No instance reports that it is up |

`DatabaseArchiveLag` counts the waiting segments. When the object store does not answer, the
archive command hangs for about five minutes. Until then `failed_count` stays 0 and the
condition `ContinuousArchiving` stays `True`, so neither can carry the alert.

## PostgreSQL 19 in prod

The plan lets prod start on PostgreSQL 19 only when 19.1 is out and CloudNativePG 1.31 is
stable. On 2026-12-24 the second is true and the first is not: 19.0 is the only release. The
chart enforces it: a tag `X.0-...` renders only with `cluster.allowFirstRelease: true`, which
test and local have and prod does not.

If prod data must move before 19.1, set in `values-prod.yaml`:

```yaml
cluster:
  image:
    tag: 18.7-202612070809-minimal-trixie
    digest: sha256:549fb90bb0f5ec531b2e26fb3181f94f616e57d3e9661437522f0532860672c9
```

A later change of the tag to 19 makes the operator run `pg_upgrade` in place.

## Owner steps

No pull request and no agent does these. `kubeseal --raw` prints a value that is safe to
commit. Take `sealing-test.crt` or `sealing-prod.crt` out of the escrow file as in
[Platform tree](platform-tree.md), and run everything once per environment.

1. Create the R2 token `cnpg-backup-<env>` with Object Read & Write for the one bucket
   `backups-pg-rehearsal` (test) or `backups-pg` (prod); issue 803. Seal its two halves. End
   each input with Ctrl-D twice, without Enter:

   ```bash
   kubeseal --raw --scope strict --namespace databases --name backup-s3 --cert sealing-test.crt --from-file=/dev/stdin
   ```

   Run it once for the access key ID (`backup.encryptedCredentials.id`) and once for the
   secret access key (`backup.encryptedCredentials.secret`).
2. Make the two certificate pairs by which the operator and the plugin know each other. They
   are valid for 10 years and protect nothing outside the namespace:

   ```bash
   umask 077; d=$(mktemp -d); for s in server:barman-cloud:serverAuth client:barman-cloud-client:clientAuth; do IFS=: read -r side name use <<< "$s"; openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 3650 -subj "/CN=$name" -addext "subjectAltName=DNS:$name" -addext "extendedKeyUsage=$use" -keyout "$d/$side.key" -out "$d/$side.crt" 2>/dev/null; for f in crt key; do echo "plugin.encryptedTls.$side.$f:"; kubeseal --raw --scope strict --namespace databases --name "barman-cloud-$side-tls" --cert sealing-test.crt --from-file="$d/$side.$f"; echo; done; done; rm -rf "$d"
   ```

3. Make and seal one password per service. Nothing prints the password itself:

   ```bash
   for name in core gateway users; do echo "databases.$name.encryptedPassword:"; openssl rand -hex 24 | tr -d '\n' | kubeseal --raw --scope strict --namespace databases --name "$name-login" --cert sealing-test.crt --from-file=/dev/stdin; echo; done
   ```

4. Decide how a password reaches the service: replicator or sealing twice (above). For
   sealing twice, step 3 must seal each password for both namespaces in the same run.
5. Accept or reject the backup plugin and the decision rule for PostgreSQL 19 in the spike
   record.

## Switch-on order

One pull request per step, test completely before prod. Refresh the digests in
`platform/versions.yaml` each time.

| Step | Change | Check |
| --- | --- | --- |
| 1. Namespace | `databases: true` in `namespaces`; `databases` in `additionalNamespaces` of `sealed-secrets`, with the Roles that `local` has in `platform/rbac/sealed-secrets.yaml` | Both Applications are Healthy |
| 2. Operator | `enabled: true` and `plugin.encryptedTls` in `databases` | Healthy; no cluster yet |
| 3. Cluster | `cluster.enabled: true`, `backup.endpoint` (`https://<account>.r2.cloudflarestorage.com`), the other sealed values. In prod first a second CoreDNS pod and an image that is not `19.0` | The Cluster is Ready and the first base backup is completed |
| 4. Alerts | `{namespace: databases, ports: [9187]}` in `targets` of `observability`, with the Role that `local` has in `platform/rbac/observability.yaml` | No alert `MetricsSourceMissing` |
| 5. Restore drill | Story S2.8 | The rows of the chosen time |
| 6. Services | The connection of each service in its own chart | Its readiness probe |

## Upgrades

- **Plugin:** `platform/versions.yaml`, both images in `values.yaml` and
  `files/objectstores-crd.yaml` change together; a unit test compares them. A new sidecar
  image restarts the instances one by one, the primary last.
- **Operator:** read the release notes for the next minor. Version 1.31 supports Kubernetes
  1.35 to 1.37 and lists 1.34, which the clusters run, as tested only.
- **PostgreSQL minor release:** a new tag and digest; standbys first, then the primary.
