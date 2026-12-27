# Spike record: PostgreSQL 19 with CloudNativePG, and the backup plugin

- **Epics:** E25 (`VilnaCRM-Org/bootstrap-infrastructure#328`) and E31
  (`VilnaCRM-Org/bootstrap-infrastructure#334`); input for E2
  (`VilnaCRM-Org/bootstrap-infrastructure#314`)
- **Date of the runs:** 2026-12-24, 01:00 to 02:15 Asia/Tbilisi; encryption and TLS at 06:10
- **Status:** measured; the maintainers still accept it (S25.6, S31.5)
- **Stories:** S25.1 to S25.4 can close after the merge. S25.5, S25.6, S31.* and S2.* stay open

## Result

1. **CloudNativePG 1.31 with PostgreSQL 19.0 passes every case of E25 that this repository
   decides.** The services are not all on PostgreSQL 19 yet (S25.5). Prod no longer waits
   for 19.1: the owner decided on 2026-12-27 that it starts on 19.0.
2. **The pgBackRest plugin fails on PostgreSQL 19.** Both published sidecar images refuse the
   server version. It works on PostgreSQL 18.
3. **The Barman Cloud plugin passes on PostgreSQL 19**, including a restore to a timestamp.
   Recommendation: use Barman, the fallback that the plan names.
4. **One plugin pod is not enough in prod.** When it is lost together with the primary, the
   operator does not fail over at all. The add-on therefore runs two.

## Setup

One throwaway k3d cluster on a developer machine (4 cores, shared with other work): k3s
v1.34.13+k3s1, three nodes, Pod Security `restricted`, `local-path`. The object store was
versitygw v1.12.0 with TLS and throwaway keys; the real R2 was never used. The absolute
throughput numbers say little about the Contabo nodes; the comparisons and the times of the
failures are the result.

| Part | Version |
| --- | --- |
| Operator | CloudNativePG 1.31.0 (chart 0.30.0), one namespace |
| PostgreSQL | 19.0 and 18.7, `minimal-trixie` images |
| Pooler | PgBouncer 1.26.1 |
| Barman | plugin-barman-cloud v0.16.0 |
| pgBackRest | Dalibo cnpg-i-pgbackrest 0.0.3, sidecar `0.0.3` (pgBackRest 2.58.0) and `latest` (2.59.1) |

The first runs used the manifests of the vendors. The last ones used
`platform/addons/databases` as it was before the reviews, with its own RBAC and network
policies, plain Secrets and one more policy for the local store. The helper scripts of
these runs were not committed. Since 2026-12-27 `scripts/platform_databases_e2e.py` repeats the
cases of S25.1 to S25.3 in CI ([Drills](../../docs/databases.md#drills)).

## E25: cluster, logins, Pooler, sizing

| Case | Result | Evidence |
| --- | --- | --- |
| S25.1 settings | Pass | `data_checksums=on`, `io_method=worker`, `shared_buffers=256MB` (25 % of 1 GiB), `ssl_min_protocol_version=TLSv1.3` |
| S25.1 floating tag | Pass | The chart does not render `19-minimal-trixie` or `19.0-minimal-trixie`; `platform_versions.py` refuses them (PV004) |
| S25.2 isolation | Pass | Each of three logins against the other two databases and `postgres`: 9 of 9 refused with `User does not have CONNECT privilege` |
| S25.2 superuser | Pass | `enableSuperuserAccess: false`; no superuser Secret exists |
| S25.3 gateway direct | Pass | Of three concurrent sessions one gets the advisory lock; every listener receives the `NOTIFY` |
| S25.3 gateway through the Pooler | Fails, as the story expects | The lock stays on the server connection after the client has left, and the next direct session does not get it; `NOTIFY` never arrives |
| S25.3 prepared statements | Pass | `pgbench -M prepared` through the Pooler without an error; `max_prepared_statements=200` |
| S25.4 sizing | Pass | `scripts/platform_databases.py size`, below |
| S25.5 fallback to 18 | Pass | 18.7 upgraded in place to 19.0 in 42 s with one instance; 200,000 rows, the same sum, checksums on |
| S25.5 files of the services | **Open** | user-service has PostgreSQL 19, api-gateway still 16, core-service is on MongoDB. The check exists since 2026-12-27 (`platform_databases.py versions`); this repository runs it, the services do not yet |

Timeouts in `options` of the connection string reach the server through the Pooler
(`statement_timeout` was `1234ms` on both ways), although PgBouncer lists `options` under
`ignore_startup_parameters`. The reason is `track_extra_parameters`.

### Throughput

`pgbench`, scale 20, prepared, three instances, one synchronous standby:

| | 16 clients | 50 clients |
| --- | --- | --- |
| Direct | 901 tps, 17.8 ms | 1,050 tps, 47.6 ms |
| Pooler | 660 tps, 24.2 ms | 455 tps, 110 ms, two clients cut off by `query_wait_timeout` |

300 clients that only read got 5,643 tps through the Pooler. More than 40 clients that write
at once queue for the 2 x 20 server connections, and the Pooler drops them after 5 seconds.
That is the contract that user-service asks for; the service has to retry.

### Memory and connections

| Connections on the primary | Anonymous memory | Kernel memory | Shared buffers in use |
| --- | --- | --- | --- |
| idle | 42 MB | 19 MB | 304 MB |
| 50 | 133 MB | 55 MB | 305 MB |
| 100 | 224 MB | 84 MB | 305 MB |

That is 2.5 MB per connection. With 3 MiB as the planning value, `max_connections=150` fits a
limit of 1 GiB (962 MiB). Prod uses 140 for the three logins and keeps 10 in reserve. This
answers OQ-CONN: 150, a pool of 20 plus 5 per Pooler pod, and 30 direct connections for the
gateway.

Idle memory of the other parts: operator 24 to 32 MB, plugin 18 to 26 MB, sidecar 18 to
74 MB, Pooler 21 to 41 MB.

### Failover

A client wrote every 0.2 seconds. Outage until the first write that succeeded:

| Failure of the primary | Direct | Pooler |
| --- | --- | --- |
| Pod deleted | 16 s | 19 s |
| Pod deleted by force | 25 s | 35 s |
| Node stopped, two plugin pods, DNS elsewhere | 78 s | 79 s |
| Node stopped, the only plugin pod on the same node | none within 217 s | none |
| Node stopped, the only CoreDNS pod on the same node | none within 170 s | none |

One forced deletion in the first run took 135 seconds; the machine was busy with other work.
About 40 seconds of the 78 are the time until Kubernetes calls a node lost.

- **Plugin.** The operator asks the plugin in every reconciliation. Without an answer it logs
  `Error loading plugins, retrying` and does nothing else. With two pods the second one
  answers; every pod serves, only the leader reconciles.
- **CoreDNS.** Without name resolution the operator does not find the plugin either. k3s runs
  one CoreDNS pod. This concerns every service in prod and is a follow-up for the platform.
- **Pooler.** With the default `server_login_retry` of 15 seconds it kept refusing clients for
  up to 10 seconds after the primary was back. The add-on sets 1 second.

NFR-39 (recovery within 5 minutes, no data loss) holds only with these two conditions.

## E31: backup plugins side by side

| Case | Barman Cloud 0.16.0 | pgBackRest plugin 0.0.3 |
| --- | --- | --- |
| Archive and base backup on 19.0 | Pass, 69 s for 330 MB under load | **Fail:** `VersionNotSupportedError`, with the released sidecar and with `latest` (`unexpected control version = 1905 and catalog version = 202610061`) |
| Archive and base backup on 18.7 | Not run | Pass, 67 s for an almost empty database |
| Restore to a timestamp (S31.1) | Pass, 63 s; the row written after the target is missing, the table dropped after it is there | Not reached: no backup on 19 |
| Target before the first backup (S31.1) | Clear error: `no target backup found` | Not reached |
| Archive lag under load (S31.2) | 0.5 to 2.6 s per segment, no failure | Not reached |
| Store unreachable for 6 minutes (S31.3) | Database keeps writing; 3 segments wait; all archived 10 s after the store is back | Not run |
| Sidecar killed (S31.3) | Restarted in place, no failover, archiving went on; no client wrote at that moment | Not run |
| Key without rights (S31.3) | Archiving fails visibly; caught up 60 s after the right key | Not run |
| Plugin upgrade while archiving (S31.3) | 34 s for three instances; 27 of 900 writes refused in 13 s; no segment missing | Not run |
| Full disk (S31.3) | Not run | Not run |
| Status of the project | Maintained by the CloudNativePG project | Calls itself experimental; the last release is from 2026-06-25 |

The pgBackRest plugin has two more problems for our layout. Its Service is called
`pgbackrest`, so Kubernetes gives every pod of the same namespace variables like
`PGBACKREST_PORT`; pgBackRest reads them as options, prints warnings, and the plugin cannot
parse its answer. The Service had to be renamed. And its maintenance task logged
`stanza maintenance failed` on PostgreSQL 18.

A pgBackRest with support for the released 19.0 exists (2.60.2 is current). No published
sidecar contains it. Building our own image was not tried, because it would make this
repository the maintainer of an experimental backup path.

### Encryption and TLS, with the reviewed chart

This run used the chart of commit `b3009969` with `values-local.yaml`: one node, one instance
of PostgreSQL 19.0, and RustFS with TLS as the store.

| Case | Result | Evidence |
| --- | --- | --- |
| WAL and base backup with our key (SSE-C) | Pass | Base backup `completed`; 4 segments archived, 0 failed |
| Objects without the key, or with a wrong one | Pass | The store refused all 6 objects both times and returned all 6 with the right key |
| Restore of the encrypted archive to a timestamp | Pass | 1000 rows, the highest is 1000; row 1001, written after the target, is missing |
| Connections without TLS | Pass | `sslmode=disable` refused and `require` accepted, on `pg-rw` and on `pg-pooler` |

A database can be asked for before its login exists. The operator then reports
`role "core" does not exist` and tries again every 30 seconds. In a separate start of the same
chart, all three databases and logins were ready 55 seconds after the cluster was healthy,
without help.

The first try of this run stopped early because of an error in the helper script, before
PostgreSQL started. The network policies were opened for this run. The earlier runs enforced
the policies as they were before the reviews; the final ones are tested below.

### Three instances with the final network policies

Three nodes and the chart of commit `65e733fb` with `values-prod.yaml`, every policy enforced.
Differences from prod: PostgreSQL 19.0 is allowed, disks of 3 GiB, plain Secrets, the address
of the local API server, and one more rule for the local store, whose address is private.

| Case | Result | Evidence |
| --- | --- | --- |
| Standbys join and stream | Pass | Two standbys, `streaming`, `quorum`, TLS 1.3 |
| Replication without TLS | Pass | `pg_hba.conf rejects connection ... no encryption` |
| Clients, on `pg-rw` and on `pg-pooler` | Pass | A labelled pod of user-service gets in; one without the label and one of the website do not |
| Pooler to port 8000 of an instance | Pass | Closed; port 5432 is open for it, and port 8000 is open for a standby |
| Primary deleted by force while a client writes | Pass | Writes are back after 25 s on `pg-rw` and on `pg-pooler`; on the Pooler one more error half a second later |
| Data after the failover | Pass | 1009 confirmed writes, none missing; the same 1009 rows on all three instances |
| Cluster after the failover | Pass | The old primary is a standby again; both standbys stream over TLS 1.3 |
| Archive on the new primary | Pass | 4 segments archived after one failed attempt |

An earlier try ended without a result, because the machine ran low on disk.

### What the alert must look at

While the store was unreachable, the archive command hung for about five minutes before it
reported a failure. Until then `failed_count` was 0 and the condition `ContinuousArchiving`
was `True`. The alert therefore counts waiting segments
(`cnpg_collector_pg_wal_archive_status{value="ready"}`). The rule was tested with
`vmalert-tool` on recorded metric names, not in a running vmalert.

The data-loss window of a full loss of the site is what has not been archived: about one
minute in normal operation (`archive_timeout` 60 s), and the length of the outage plus that
minute when the store is unreachable. The alert fires after 5 to 6 minutes.

## Decisions to accept

| Decision | Recommendation |
| --- | --- |
| Backup plugin (S31.5) | Barman Cloud. It adds a Python program (barman-cloud) to the sidecar, so the language policy (NFR-32) needs an exception, as S31.4 foresees. pgBackRest leaves the component table. On 2026-12-27 the owner asked for open source only. Barman is: GPL-3.0-only, and the plugin around it Apache-2.0. So Barman stays |
| PostgreSQL in prod (S2.9) | **Decided by the owner on 2026-12-27:** the newest release of 19, from the start. That is 19.0 now, and 19.1 when it is out. Before, the recommendation was to wait for 19.1 or to start on 18.7. What the owner accepts: [PostgreSQL 19 in prod](../../docs/databases.md#postgresql-19-in-prod) |
| Kubernetes version | CloudNativePG 1.31 supports 1.35 to 1.37 and lists 1.34 as tested only. Nothing failed on 1.34; plan the k3s update before prod data moves |

## What the plan says and what is true now

| In the plan | Now |
| --- | --- |
| user-service is PHP with Doctrine (E33, architecture 3.x) | Rust with sqlx since user-service v2; it uses the Pooler in transaction mode, its migrations need the direct address |
| core-service uses PostgreSQL | It is still PHP on MongoDB; E32 has not started |
| Passwords in `platform/addons/databases/sealed/<env>/` | Sealed values are in `values-<env>.yaml`, as in the other add-ons |
| Node overhead 3.1 GB, steady state 17.5 GB | 7.0 GB and 21.4 GB (measured on 2026-12-17) |
| pgBackRest 2.59.2 and the Dalibo plugin on 19 | The newest published sidecar has 2.59.1 and refuses 19.0 |
| Namespace `databases-test` | `databases` in both clusters; the environment is the cluster |
| The bucket holds a pgBackRest repository; `scripts/r2_backup_rules.py` and `docs/r2-buckets.md` expect that layout | Barman writes `<server>/base` and `<server>/wals`; both need a change after the decision |
| The replicator copies the passwords to the services (FR-13, S2.3) | It would have to read every Secret of the cluster. The owner seals the password a second time for the namespace of the service |
| S2.2: prod pod on the node labelled `vilna.io/data=true` | Written for one data node; with three instances the anti-affinity decides |

## Not proven

- Nothing ran on the Contabo nodes or against R2.
- No alert fired in a running vmalert, so for a blocked store (S31.2) and for a key without
  rights (S31.3) only the rule tests show it. NFR-40 is not confirmed.
- After the restore the rows were compared, not a checksum.
- No PHP client went through the Pooler, and no Pooler pod was stopped under load (S2.4).
- No restore of a target near the end of the retention window, and no expiry of old backups.
- No full disk. `local-path` sets no limit, so the test would have filled the host.
- SSE-C ran against a local store. R2 documents it, but no run used R2 with a key.
- The loss of a whole node was measured with the network policies as they were before the
  reviews. With the final ones only a deleted primary was tested.
- No sealed values: the runs used plain Secrets with the same names.
- No minor update of the operator.
- The upgrade from 18 to 19 was checked for its rows and checksums, not for the archive; the
  [drill](drill-record.md) did that later. The
  vendor warns that both versions share one archive; the chart therefore gives each major
  version its own.
