# Valkey

`platform/addons/valkey` holds two stores of the services (issue 317), both Valkey 9.2.2. It
is on in test and off in prod; [Turn it on](#turn-it-on) has the order.

| | Cache | History |
| --- | --- | --- |
| Used by | user-service, core-service, api-gateway-service | notification-service |
| Mode | One primary, a replica in prod | Cluster mode with one shard, a replica in prod |
| Failover | Three Sentinels promote the replica | [A person promotes the replica](#promote-the-history) |
| On disk | Nothing | Append-only file, written each second, on a 1 GiB volume |
| When all pods are lost | It starts empty | It starts empty; [a person lets the service read Kafka again](#fill-the-history-again) |
| `maxmemory` | 100 MB | 100 MB |

Test has one pod per store and no Sentinel.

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
| `valkey-tls` | `tls.crt`, `tls.key`, `ca.crt`, for `*.valkey.svc` and `*.valkey.svc.cluster.local` (test: `valkey-test`) |

The passwords of the services are only in their own namespaces. A pod reads the Secrets only
when it starts:

- **New password of a service, or a renewed certificate:** restart the three StatefulSets, one
  after the other. Automate this before the first renewal of a certificate.
- **New password `platform`:** the pods log in to each other with it, so an old and a new pod
  cannot work together. Delete all pods of the namespace at once. **This empties the cache**,
  with the lockout and rate-limit counters. The history comes back from its volume.

## Turn it on

The order, the certificates and the commands of the owner are in [Kafka](kafka.md#turn-it-on),
one list for both. In step 7 set `sealed.acl` and `enabled: true` in
`platform/addons/valkey/values-test.yaml`. The render refuses a list that misses a user. Then add
`valkey` and `valkey-history` to `messaging` of the add-on observability. Test first, prod later.

The [alerts](kafka.md#alerts) tell when pods are missing. They do not see how full a store
is; that needs an exporter, which must come before the first real data in prod.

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

A stand-in read the events from Kafka, from `iam.events.v1`, and not the notification-service from
`notifications`. A replica that has just
started is listed up to about 6 seconds before it holds the data, and a promotion in that time loses keys.
The drill waits until the primary shows it with `state=online`.
