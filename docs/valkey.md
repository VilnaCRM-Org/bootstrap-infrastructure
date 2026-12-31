# Valkey

`platform/addons/valkey` holds two stores of the services (issue 317), both Valkey 9.2.2. It
is on in test and prod; [Turn it on](#turn-it-on) has the order.

| | Cache | History |
| --- | --- | --- |
| Used by | user-service, core-service, api-gateway-service | notification-service |
| Mode | One primary, a replica in prod | Cluster mode with one shard, a replica in prod |
| Failover | Three Sentinels promote the replica | [A person promotes the replica](#promote-the-history) |
| On disk | Nothing | Append-only file, written each second, on a 1 GiB volume |
| When all pods are lost | It starts empty | It starts empty; [a person lets the service read Kafka again](#fill-the-history-again) |
| `maxmemory` | 100 MB | 100 MB |

Test has one pod per store and no Sentinel.

A pod of the cache or the history may use at most 2 CPUs and a Sentinel 2.3. On 2026-12-28 the
busiest ones used 0.17 and 0.23 at rest. A change of a limit restarts all pods (the last row of
[Drills](#drills)); in test the cache is empty afterwards.

- Only TLS works, on 6379 (Sentinel: 26379). Every service has its own user and password; the
  user `default` is off.
- A full store **refuses writes** (`noeviction`). An evicted lockout counter would let an
  attacker continue, and the rate limits of the gateway expect it. So every key of the cache
  needs an expiry.
- No service may run administrative commands (`FLUSHALL`, `CONFIG`, `ACL`) or see the names of
  foreign keys (`KEYS`, `SCAN`, `CLIENT TRACKING`).
- Nothing here is the only copy of business data. PostgreSQL has it.

## Keys

`users` in `values.yaml` gives each user the beginnings of its keys. The render refuses a
pattern that is not a fixed beginning with one `*` at its end, and two users that share one.

| User | Store | Keys |
| --- | --- | --- |
| `user-service` | Cache | `us:*` only. The service writes all its keys with this prefix since its [pull request 627](https://github.com/VilnaCRM-Org/user-service/pull/627), which must be released first |
| `core-service` | Cache | `cs:*` |
| `api-gateway-service` | Cache | `rl:*` |
| `notification-service` | History | `nh:*` |

The cache has only database 0. A URL that ends in `/1` fails.

## How a client connects

| Store | Address in prod (test: `valkey-test` for the namespace) |
| --- | --- |
| Cache, prod | Sentinel `valkey-sentinel.valkey.svc.cluster.local:26379`, name of the primary `valkey`, with the user and password of the service for Sentinel too |
| Cache, test | `valkey-0.valkey-test.svc.cluster.local:6379` |
| History | Cluster client with the seed `valkey-history.valkey.svc.cluster.local:6379` |

The client must verify the certificate against the `ca.crt` of the platform and use the names
that Sentinel and the cluster return, not addresses. A service with the egress class `valkey`
or `valkey-history` gets that certificate as the ConfigMap `valkey-ca`, key `ca.crt`, once it is
in `authorities.valkey` of `platform/tenancy/values.yaml`. **Two services cannot use it yet:**
user-service and notification-service have no setting for a private CA for Valkey. They need
one before they can connect, in test too, because no store has a port without TLS.

Every service may run Lua, because all of them use it. An endless script blocks the store for
everybody until its pod is restarted.

A write that the primary confirmed can be lost when the primary dies before the replica has
it: replication is asynchronous.

A new pod of the cache starts empty, so it never becomes primary beside a replica with data. It
waits until Sentinel has promoted the replica, and follows it. When the replica is silent for 30
seconds, the pod starts as the primary, empty. When no Sentinel answers and no peer is primary for
90 seconds, it stops with a message and starts again.

## Secrets

The pods wait for these. `valkey-acl` comes as a SealedSecret from `sealed.acl`, and `valkey-tls`
from [cert-manager](kafka.md#how-the-certificate-gets-there).

| Secret | Keys |
| --- | --- |
| `valkey-acl` | `platform`: a password of at least 24 letters and digits for replication and Sentinel. One key per user of `users`: the SHA-256 of its password in lowercase hex |
| `valkey-exporter` | `password`, 24 to 128 letters and digits, only for the [metrics](#metrics). From `sealed.exporter` |
| `valkey-tls` | `tls.crt`, `tls.key`, `ca.crt`, for `*.valkey.svc` and `*.valkey.svc.cluster.local` (test: `valkey-test`) |

The passwords of the services are only in their own namespaces. A pod reads the Secrets only
when it starts:

- **New password of `api-gateway-service`:** nothing to restart here, [a CronJob](#the-login-of-the-gateway) sets it.
- **New password of another service, or a renewed certificate:** restart the three StatefulSets, one
  after the other. Automate this before the first renewal of a certificate.
- **New password `platform`:** the pods log in to each other with it, so an old and a new pod
  cannot work together. Delete all pods of the namespace at once. **This empties the cache**,
  with the lockout and rate-limit counters. The history comes back from its volume.

## The login of the gateway

A new login of `api-gateway-service` needs no restart and nobody with access to the cluster. The CronJob `gateway-login-sync`
(`gatewayLogin.enabled`, on in test and prod) runs every 10 minutes. It logs in as `platform` to each pod of the cache, in prod
to the three Sentinels too, and sets this one user with the hash of `valkey-acl` and the rules of the ConfigMap `valkey`. These
are what a server reads when it starts, so a restarted pod has the same user. The history does not know the gateway, so the Job
never goes there.

- **It waits for the SealedSecret.** The chart writes a checksum of the sealed values into the SealedSecret, and Sealed Secrets
  opens it as the key `_sealed` together with the logins. The pod of the Job does not start without that key. With an older one it
  waits 2 minutes, then it changes nothing and fails. The next Job tries again. A value that cannot be opened thus shows as a failing Job.
  The record of a failed Job goes after an hour.
- **It touches nothing else.** No other user changes, no pod restarts, and open connections stay, also those of the gateway. The Job
  has no right at the Kubernetes API and mounts only `platform`, the hash of the gateway, that checksum and `ca.crt`. No log has a
  password or a hash.
- **The old password stops at once** for new logins. A gateway that runs needs its own new Secret and a restart then, so change both in one merge.
- **It is safe to run again.** For a server that has the login already, the log says `no change`.

After a merge with a new value, this must be seen within 20 minutes in Argo CD or the [cluster view](kube-access.md):
the newest Job `gateway-login-sync-…` is complete and started after the sync. A complete Job means that every server has the login,
so nobody needs its log. The pods of the stores have the same age as before.

**Way back:** revert the sealed value, and the next Job sets the old login again. Only when that Job is complete may
`gatewayLogin.enabled: false` stop the CronJob. Both in one merge leave the new login in the running servers, and a server that
restarts has the old one.

**After a leak** the new login is not enough, because open connections stay. When the Job is complete, run
`CLIENT KILL USER api-gateway-service` as `platform` on each pod of the cache and each Sentinel. To shut the user out, first set
`gatewayLogin.enabled: false` and wait until no Job runs, then `ACL DELUSER api-gateway-service`: the Job would bring it back.

Why not a restart through Git, with an annotation on the pods: in test it empties the cache. In prod every service loses its
connections, and it takes three merges, each after a look whether the SealedSecret is open. Each later password would need them again.

Tried on 2026-12-28 with the pinned images, in the shape of test (one pod) and of prod (primary, replica, three Sentinels):

- In containers: open connections of user-service and of the gateway answered through the whole change. A second run changed
  nothing, and a restarted server had the same user. A bad hash, a wrong password of the platform and a silent pod failed the
  Job and changed no login. No password or hash was in a log.
- On three k3s nodes with the network policies and the real Sealed Secrets: while the SealedSecret was closed, the Job waited. Then it
  set the login in every server, 12 seconds after the controller came back for a new Job and 68 seconds for one that had an older
  checksum. No pod was replaced, and only this hash changed. The drill `valkey-login` repeats a part of it.

Not tried: the sync by Argo CD, and the clusters themselves.

## Turn it on

The order, the certificates and the commands of the owner are in [Kafka](kafka.md#turn-it-on),
one list for both. In step 7 set `sealed.acl` and `enabled: true` in
`platform/addons/valkey/values-test.yaml`. The render refuses a list that misses a user. Then add
`valkey` and `valkey-history` to `messaging` of the add-on observability. Test first, prod later.

The [alerts](kafka.md#alerts) tell when pods are missing. They do not see how full a store
is; that needs the [metrics](#metrics), which must come before the first real data in prod.

## Metrics

Built, and off in test and prod until the owner has sealed a password. They tell how full each
store is and whether its replica follows; the alerts are in [Observability](observability.md#metrics-of-valkey).

**No store restarts, not when they go on and not when they go off.** The Deployment `valkey-exporter` asks each pod as the
user `exporter`, which may run only `INFO` and `CLUSTER INFO`: it sees no key and no value. A
running server does not know this user. So the CronJob `exporter-user` logs in to each pod every 10 minutes as `platform` and adds it
when it is missing or its password is another one. It writes no other user. After the restart of a pod its metrics are missing for up to
10 minutes; the alert about missing metrics waits 20.

`/scrape` has no login; the NetworkPolicy admits only vmagent.

### Switch the metrics on

The stores may be running. Test first; prod after a day without a false alarm.

1. **Owner:** seal a password that nobody needs to know. The output may be committed. In prod use `--namespace valkey` and the certificate of
   the sealing key of prod, `sealing-prod.crt`:

   ```bash
   (p=$(openssl rand -hex 24) || exit 1; printf %s "$p" | kubeseal --raw --scope strict --namespace valkey-test --name valkey-exporter --cert sealing-test.crt --from-file=/dev/stdin)
   ```

2. One pull request, here for test (prod: `values-prod.yaml`, namespace `valkey`):
   - `platform/addons/valkey/values-test.yaml`: `sealed.exporter` and `exporter.enabled: true`.
   - `platform/addons/observability/values-test.yaml`: `{namespace: valkey-test, ports: [9121]}` in `targets`.
   - `platform/rbac/observability.yaml`: the Role and the RoleBinding `observability-scrape` in that namespace, like those of `databases`.
   - The digests of both add-ons in `platform/versions.yaml`.
3. Must be seen within 15 minutes:
   - The pods of the stores have the same age as before.
   - The newest Job `exporter-user-…` is complete. Its log has one line for each pod, `changed` the first time and `no change` after that.
   - No alert `MetricsSourceMissing` with `job="valkey-exporter"` fires after 20 minutes.

A wrong or emptied value does no harm to the services: the Job refuses it before its first connection. Argo CD never deletes the
SealedSecrets `valkey-acl` and `valkey-exporter`, so an emptied value also takes no login away.

**New password:** seal a new one, merge it, and when the Secret has changed, restart the exporter:
`kubectl rollout restart -n valkey deployment/valkey-exporter`. The next Job replaces the old password, which then no longer works.

**To take the access away**, for example after a leak. The order matters: while the CronJob is on, it adds the user again within
10 minutes.

1. Set `exporter.enabled: false`, take the target away, and wait for the sync. This must show nothing, also no pod (test: `-n valkey-test`):

   ```bash
   kubectl get cronjobs,jobs,pods -n valkey -l app.kubernetes.io/name=exporter-user
   ```

2. The user stays in the running servers until they restart, so remove it. Each pod answers `1`. In test use `-n valkey-test`, and only `valkey-0` and `valkey-history-0`:

   ```bash
   for p in valkey-0 valkey-1 valkey-history-0 valkey-history-1; do kubectl exec -n valkey "$p" -- sh -c 'REDISCLI_AUTH="$(cat /run/valkey/password)" valkey-cli --tls --cacert /etc/valkey/tls/ca.crt --user platform --no-auth-warning acl deluser exporter'; done
   ```

3. Delete the SealedSecret `valkey-exporter` by hand. Until then the Application `valkey` stays OutOfSync, because Argo CD keeps this object,
   and the alert `AppOutOfSync` can fire.

To keep the metrics after a leak, seal a new password instead ("New password" above).

Tried with the pinned images. On 2026-12-27 with the scripts of prod in containers: the user came without a restart, the second
run changed nothing, a restarted pod got it back, its user was refused every read, write and administrative command that was tried, and the other
users stayed the same. On 2026-12-28 the drill `valkey-metrics` passed on three k3s nodes with the network policies. It first failed:
the network rules of a new pod come some seconds late, so the Job now asks each pod up to 6 times.
The drill reads the metrics from a pod with the name and namespace of vmagent. Through the API server it worked only when the exporter
ran on the same node as the API server.

## Promote the history

Do this only when the node of the primary is lost and does not come back. When it comes back,
its pod starts with its data and nothing needs a person. It needs access to the cluster.

1. Find the pod that is not the lost one, `valkey-history-0` or `valkey-history-1`.
2. Make it the primary, but not in the first seconds after this pod has started: it may still be
   empty then ([Drills](#drills)). The password stays inside the pod:

   ```bash
   kubectl exec -n valkey valkey-history-1 -- sh -c 'REDISCLI_AUTH="$(cat /run/valkey/password)" valkey-cli --tls --cacert /etc/valkey/tls/ca.crt --user platform --no-auth-warning cluster failover takeover'
   ```

3. Make sure that the lost node is off, then delete its Node object. Without that its pod stays
   in `Terminating` and no new one starts.
4. Delete the claim of the lost pod, `data-valkey-history-<n>`, and the pod if it still exists.
   A new one starts empty on another node and follows the new primary.

There is no automatic failover, because one shard has no majority that could decide it.

## Fill the history again

After the loss of both volumes the history is empty, and it stays empty: the consumer group has
read the events already and continues after them. Kafka keeps the topic `notifications` for 7 days
and the service keeps an entry for 24 hours by default (`HISTORY_TTL`), so older entries and all
read marks are gone.

1. Stop the service, because Kafka refuses a change of a group that is in use:
   `kubectl scale -n notification-service rollout/notification-service --replicas=0`. Argo CD
   may start it again; then switch its automatic sync off first.
2. Send the group back to the beginning:

   ```bash
   kubectl exec -n kafka kafka-0 -- bash -c 'KAFKA_HEAP_OPTS=-Xmx128m KAFKA_LOG4J_OPTS= /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server "$POD_NAME.$HEADLESS_DOMAIN:9094" --command-config <(printf "%s\n" security.protocol=SSL ssl.truststore.type=PEM ssl.truststore.location=/run/kafka/truststore.pem ssl.keystore.type=PEM ssl.keystore.location=/run/kafka/keystore.pem) --group notification-history --all-topics --reset-offsets --to-earliest --execute'
   ```

3. Start the service again, and switch its automatic sync on again if you switched it off. Check
   that its Application is `Synced`. It must store each event once, also when it reads it twice.

The command resets every topic of the group `notification-history`. So this group may only store
the history; code that sends mail needs a group of its own, or it sends everything again.
notification-service uses this group for its history only (`HISTORY_CONSUMER_GROUP`).

## Bring the cache back by hand

When the primary and all Sentinels were gone together for about a minute, Sentinel may refuse to
promote the replica for good. The replica then keeps its data but refuses writes, and the other
pod restarts with `nobody says who is primary`. It needs access to the cluster. Make the pod that
runs the primary (here `valkey-1`); the other pod and Sentinel follow it:

```bash
kubectl exec -n valkey valkey-1 -- sh -c 'REDISCLI_AUTH="$(cat /run/valkey/password)" valkey-cli --tls --cacert /etc/valkey/tls/ca.crt --user platform --no-auth-warning replicaof no one'
```

## Drills

`make test-platform-messaging` runs them together with those of [Kafka](kafka.md#drills).

Measured on 2026-12-24 on a GitHub runner ([run 51480668220](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51480668220), commit `f672e690`):

| Drill | Result |
| --- | --- |
| Users | 4 users; all 12 reads of a foreign prefix are refused |
| Isolation of the services | 5 allowed commands work, 12 foreign or dangerous ones are refused |
| The primary of the cache is killed | No writes for 7.1 s; the key is kept |
| The history restarts | The data is kept |
| Both volumes of the history are lost | 10 of 10 events are back from Kafka after 46.1 s, with the command above; the read marks are gone |
| The replica of the history is promoted | Writes work 0.4 s after the command; the key is kept |
| New limits restart the cache, the history and the Sentinels at the same time, while a service writes to each store (2026-12-28, [run 52388224682](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/52388224682)) | All pods are new after 110.6 s. The cache took no write for 8 s and refused 21 of 507, the history 6 s and 2 of 555. **No confirmed key is lost** |

The drills `valkey-metrics` and `valkey-login` came later; their results are in [Metrics](#metrics) and
[The login of the gateway](#the-login-of-the-gateway).

A stand-in read the events from Kafka, from `iam.events.v1`, and not the notification-service from
`notifications`. A replica that has just
started is listed up to about 6 seconds before it holds the data, and a promotion in that time loses keys.
The drill waits until the primary shows it with `state=online`.
