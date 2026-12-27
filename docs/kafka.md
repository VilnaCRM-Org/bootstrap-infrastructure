# Kafka

`platform/addons/kafka` is the event bus of the services (issues 330 and 317): Apache Kafka
4.3.2 in KRaft mode as a plain StatefulSet, without an operator. It is **off in test and
prod**. A reviewed change switches it on, see [Turn it on](#turn-it-on).

| | Prod | Test |
| --- | --- | --- |
| Namespace | `kafka` | `kafka-test` |
| Brokers | 3, one per node, each also a controller | 1 |
| Copies of a topic, needed for a write | 3, 2 | 1, 1 |
| Heap, memory request, memory limit per broker | 512 MiB, 1 GiB, 1280 MiB | the same |
| Volume per broker | 20 GiB, `local-path` | the same |

- Services connect to `kafka.kafka.svc:9093` (test: `kafka.kafka-test.svc:9093`) with TLS and
  SCRAM-SHA-512. No listener is reachable from outside the cluster.
- The brokers talk to each other with mutual TLS on 9094 and 9095. Only broker pods reach
  these ports, and only the certificate with the subject `CN=kafka` is a super user there.
- A user without an ACL can do nothing (`allow.everyone.if.no.acl.found=false`), and no
  topic appears by itself (`auto.create.topics.enable=false`).
- The GraalVM image `apache/kafka-native` is refused: upstream calls it experimental.
- `connectS3Sink.enabled: true` is refused. The Kafka image has no S3 connector and none is
  reviewed, so the archive in object storage of S27.5 is not delivered.

`local-path` does not enforce the size of a volume. Retention limits what a topic keeps, so
every topic needs a `retention.ms` or `retention.bytes` that fits.

## Names

`platform/addons/kafka/files/grants.yaml` says who owns which names. It is the only place
that opens a topic to another service. The `kafka-provision` Job refuses everything that is
not in it, before it changes anything.

| Name | Rule | Example |
| --- | --- | --- |
| Topic | `<context>.<stream>.v<major>`, then `.retry` or `.dlq` if needed. The beginning belongs to one service | `user.events.v1.dlq` |
| User | A name that `grants.yaml` lists for the service | `iam-control` |
| Consumer group, transactional id | Begins with a prefix of the service | `iam-relay` |

`notifications` is the one topic without a version. user-service already writes it.

A service declares its topics, users and ACLs in the values of its own chart, under
`vilna-service.kafka` ([library chart](vilna-service-chart.md#topics-users-and-acls-in-kafka-s76)).
To read a topic of another service, both changes are needed: an entry in `grants` here, and
the ACL in the chart of the consumer. A grant gives `Read` and `Describe`, never `Write`.

The fixtures in `tests/fixtures/platform/messaging/` hold what the three services need today,
except the write of the unread counts of notification-service (story record, follow-up 5).

## Events

`contracts/event-envelope/v1.schema.json` is the envelope of every event:

```json
{
  "id": "0193f0a0-7c00-7000-8000-000000000001",
  "type": "user.registered",
  "occurredAt": "2026-12-23T10:15:30.123Z",
  "data": {}
}
```

- The key of the message is the id of the entity, so its events stay in order.
- A producer of `user.events.v1` or `iam.*` writes the event into an outbox in the same database
  transaction as its data, and sends it from there. Other consumers decide on these events, and
  after the loss of Kafka the outbox is the only copy.
- The plan wants version 7 for `id`. The schema accepts version 5 too, because user-service
  derives some ids from the data.
- A consumer must accept the same `id` twice and must ignore members that it does not know.
- A producer sets `acks=all` and `enable.idempotence=true`, leaves the retries on, and gives a
  write a delivery timeout. A restart of one broker is then a delay and not an error, as long as
  the timeout is longer than the change of the leader. A write that still fails has an unknown
  result: Kafka may have stored it. So the producer sends the same event with the same `id` again,
  and the outbox keeps it until Kafka has acknowledged it.
- Only additive changes are allowed. `make test-platform-versions` compares the schema with
  the base branch and fails on anything else. A breaking change is a new file
  `v2.schema.json` and new topics `….v2`; the producer writes both until no consumer reads
  the old one.
- An event that a consumer cannot process goes to `<topic>.retry` and then to `<topic>.dlq`.

## kafka-provision

Argo CD installs the chart of a service twice: as `<service>` in its own namespace, and as
`<service>-kafka` in the namespace of Kafka (test: `<service>-test-kafka` in `kafka-test`). There the library chart renders only a
ConfigMap, a SealedSecret and the Job `provision-<service>`, a hook that runs in every sync.
The script `files/provision.sh`, the grants and the password of the administrator belong to
the add-on. The Job:

1. checks the whole declaration against the grants, and stops before the first change when a
   line is not allowed;
2. compares it with Kafka, and creates or changes only what differs. A second run reports
   `changes: 0`. A setting that is gone from the declaration goes back to that of the brokers;
3. refuses to delete a topic or to reduce its partitions. A person does that by hand;
4. sets the password and the quota of every user of the service;
5. removes every ACL of the users of the service that is not in the declaration;
6. gives `kafka-exporter` a right that it still misses, when the exporter is on. This comes
   last: when only this step fails, the Job fails too, but everything of the service is done.
   The `changed:` lines in its log show how far it came.

To take a grant away, remove it here **and** the ACL in the chart of the consumer. While the
consumer still declares it, its Job fails and the old right stays.

To remove a user, keep this order: remove it from the chart of the service and wait for the
sync, which removes its ACLs; delete its password by hand (`kafka-configs.sh --alter
--entity-type users --entity-name <user> --delete-config SCRAM-SHA-512`); then remove it here.
A user that is gone here first keeps its password and its rights, because no Job owns it.
For the last user of a service, which the chart does not let go, delete its Application of
Kafka first, then its ACLs (`kafka-acls.sh --remove`), its quota and its password by hand.

Limits per declaration: `retention.ms` (at most 90 days), `retention.bytes` (at most 2 GiB
per partition) or `cleanup.policy=compact` for every topic, segments of at least 1 MiB and
1 hour, messages of at most 1 MiB, and at most 100 MiB per second for a user. Nothing limits
the sum over all services, so a reviewer checks it against the 20 GiB.

The Job holds the password of the administrator. So the admission policy
`vilna-kafka-tenant` ([admission policies](admission-policies.md#kafka-provision)) admits in
the namespaces of Kafka exactly this Job with exactly this script, whoever changes the chart
of a service.

## Secrets

The chart creates no Secret. These must exist before the add-on goes on. Every password has
only letters and digits.

| Secret | Keys | Notes |
| --- | --- | --- |
| `kafka-admin` | `password` | 24 to 128 characters. For the user `admin`, which only the Jobs use. At the first start of a new cluster it is an argument of `kafka-storage.sh`, so root on the node could see it then |
| `kafka-tls` | `tls.crt`, `tls.key`, `ca.crt` | Subject exactly `CN=kafka`; valid for server and client; the names below |
| `kafka-exporter` | `password` | 24 to 128 characters. For the user `kafka-exporter`, which only reads names, offsets and replicas. At the first start it is an argument too, as for `admin`. The brokers also start without this Secret; then the user is missing |
| `kafka-user-<service>` | One key per user | The SealedSecret of the service chart, `kafka.sealedUsers.platform` |

Names in the certificate, here for prod (test: `kafka-test`):

```text
kafka.kafka.svc
kafka.kafka.svc.cluster.local
*.kafka-headless.kafka.svc.cluster.local
```

A service needs its own password and the certificate of the authority, which is public. Put it
into `authorities.kafka` of `platform/tenancy/values.yaml`, per environment. Every service with
the egress class `kafka` then has the ConfigMap `kafka-ca` with the key `ca.crt`
([Platform tenancy](platform-tenancy.md#what-each-namespace-gets)).

### Renew them

The brokers read `kafka-tls` and `kafka-admin` only when they start, and `kafka-exporter` only at their very first start.

- **Certificate:** after every renewal, restart the brokers one at a time
  (`kubectl rollout restart -n kafka statefulset/kafka`). Without it they use the old
  certificate until it expires, and an alert that watches cert-manager stays silent. Automate
  this before the first renewal.
- **Password of `admin`:** a new Secret alone locks out every Job, because Kafka keeps the old
  password. A person first sets the new one with `kafka-configs.sh --alter --entity-type users
  --entity-name admin --add-config-file <file>`, as `provision.sh` does for a service, and
  then changes the Secret.
- **Password of `kafka-exporter`:** the same command with `--entity-name kafka-exporter`, then
  the Secret, then restart the Deployment. The same command also creates the user in a cluster
  that was formatted without it. The next run of any `kafka-provision` gives it its rights.
  Switching the exporter off removes neither. To take the access away, for example after a leak, first
  set `exporter.enabled: false` and wait for the sync. Then wait until no `provision-<service>`
  Job from before it still runs (`kubectl get jobs` in the namespace of Kafka): such a Job knows the old grant
  and can add the rights again. Then delete the password with `--delete-config SCRAM-SHA-512`
  and both rights with `kafka-acls.sh --remove`, as for a user of a service. List the ACLs
  once more at the end (`kafka-acls.sh --list`).
- **Password of a service:** change both SealedSecrets in one release. The next sync sets it,
  and the pods of the service need a restart.

## Turn it on

Nothing here is decided by this repository yet; each line is a reviewed change or a decision
of the owner. The order matters.

1. **Decide where the certificates come from.** Proposal: a private CA of cert-manager in
   the cluster, with the certificates in `cert-manager` and the replicator that copies them.
   cert-manager, the replicator and sealed-secrets are still off
   ([Platform tree](platform-tree.md)).
2. **Let sealed-secrets work in `kafka` and `kafka-test`.** Today its `additionalNamespaces`
   lists neither. Add them in `values-test.yaml` and `values-prod.yaml` and keep the entries that
   are there. Before that the policy `vilna-kafka-tenant` must admit the Role and RoleBinding
   `sealed-secrets-unseal` of that add-on: today it refuses them, so the sync would fail.
3. Create the secrets above. A person does this; no key passes through this repository.
4. Leave `clusterId` in `values-test.yaml` and `values-prod.yaml` as it is. It is not secret,
   and it must never change after the first start.
5. Enable the namespace `kafka-test` in `platform/addons/namespaces/values-test.yaml`, in a
   change of its own, then `enabled: true` in `platform/addons/kafka/values-test.yaml`.
6. Add the workload to `messaging` in the values of
   [observability](observability.md#kafka-and-valkey), so that the alerts cover it. After step 7
   add the namespace to `targets` too. Before the first topic its alert would fire.
7. Generate the second Application, `<service>-test-kafka` in test and `<service>-kafka` in
   prod, and lift TN001 for `kafka: true`
   ([Platform tenancy](platform-tenancy.md)). Until then no service can provision anything.
   The Application needs the sync option `FailOnSharedResource=true`. Without it a hook with
   the name of a foreign object could make Argo CD delete that object, because the policy
   sees no deletions. Test this case with a real Argo CD first.
8. Run the drills again, watch test for a week, and repeat the steps for prod.

**To turn it off again**, set `enabled: false`. The pull request takes stateful objects away, so its
`Platform checks` need the label `approved-config-change` of a maintainer
([GR003](platform-guardrails.md#stateful-objects)). Argo CD then removes everything except the StatefulSet
`kafka`, which it never deletes. Its network policies are gone too, so delete it at once, with an
[approval](admission-policies.md#deleting-what-holds-data). The same holds for `valkey-history`. The volumes stay.

## Alerts

The rules are in the add-on observability. Three use the state of the pods: `MessagingUnavailable` fires when fewer pods are ready than a write needs,
`MessagingPodNotReady` when one is missing for longer than a restart takes, and
`MessagingPodRestarts` when one keeps restarting.

`KafkaUnderReplicatedPartitions` fires when a partition has too few replicas in sync for 10
minutes. A broker can be ready and still not follow, so the pods alone do not show it. The
Deployment `kafka-exporter` asks the brokers every 30 seconds as a user of its own. Every run
of `kafka-provision` gives that user `Describe` on all topics and groups and nothing else, so
it sees every name but no message. `exporter.enabled` is off by default and on in test and prod.

`/metrics` has no login; the NetworkPolicy admits only vmagent.

**Not covered yet:** consumer lag, which is measured (`kafka_consumergroup_lag_sum`) but has no
alert, because each group needs a limit of its own, and the free space of the volumes.

## Memory

| | Requests | Limits |
| --- | --- | --- |
| Kafka and Valkey in prod, 3 nodes | 3.58 GiB | 5.00 GiB |
| Kafka and Valkey in test, 1 node | 1.28 GiB | 1.81 GiB |

It fits. The plan for test and prod together is 21.4 GB in steady use: the 17.5 GB of the
architecture, with 7.0 GB instead of 3.1 GB for the nodes themselves. Only those 7.0 GB were
measured (2026-12); the rest are estimates, and they already contain Kafka and Valkey. A
cautious estimate, with the whole limits of both add-ons **on top of** the plan:

- prod: 21.4 + 5.3 GB, about 27 GB of 72 GB, or of 48 GB while one node is down;
- test: 3.0 GB for the platform, 3.8 GB for data, services and extras, 2.35 GB for the node and
  1.9 GB for the limits, about 11 GB of 24 GB.

While a node is down its broker waits; it does not move to another node.

In the drill, with almost no load, the brokers used 346 to 448 MiB each and every Valkey pod
5 or 6 MiB (`memory.current` of the container, which includes the page cache).

## Drills

`make test-platform-messaging` builds a k3d cluster with three nodes, installs this add-on
and [Valkey](valkey.md) with the values of prod and throwaway keys, and breaks them. The
workflow `messaging-e2e.yml` runs it when a file of the two add-ons changes. It is not a
required check. It needs Docker and about 6 GB of memory. One drill alone:

```bash
uv run python ./scripts/platform_messaging_e2e.py --only broker
```

It runs `provision` first when the drill needs the topics.

Measured on 2026-12-24 on a GitHub runner ([run 51480668220](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51480668220), commit `f672e690`):

| Drill | Result |
| --- | --- |
| Provision three services | 10, 18 and 5 changes; the second run changes nothing. Fewer partitions, a lost topic and a foreign topic are refused |
| Isolation | All 9 cases: own topic and granted read work; foreign topics and groups, a user without an ACL, a wrong password and no login are refused |
| One broker crashes while 6000 messages are written | 5989 acknowledged, 11 failed, **0 acknowledged messages lost**, 0 duplicates. Ready after 14.1 s, in sync 3.6 s later |
| Two brokers stop | A write fails with `NotEnoughReplicasException`; writes work 11.6 s after the start of the two |
| One broker loses its volume | In sync again after 17.5 s |
| All brokers and volumes are lost | Topics, users and ACLs are back after 169.1 s, all 5991 messages after 208.5 s |

**The 11 failed writes.** The drill writes with `kafka-verifiable-producer.sh`, which sets
`retries=0`, and that also switches idempotence off. So each write that meets the change of the
leader fails at once; its delivery timeout of 180 s does not help. Five runs had 0, 0, 2, 8 and
11 failures and never lost an acknowledged message. The drill keeps this tool on purpose, because
it shows every write that a client has to repeat. It does not prove that the retries of a service
hide a crash. None of the 11 was stored in this run: the topic held 5991 messages, the 5989 and
one each from two other drills. That is not a guarantee, see [Events](#events).

user-service (pull request 627) sets `acks=all` and idempotence, and its outbox sends an event
again when a write fails. Its delivery timeout is 5 s, so a crash can still fail a write there.

What the drills do not prove: the values of test (one broker, single Valkey pods without
Sentinel), which have only render tests and were never started; behaviour on the real disks and
network, the certificates of step 1, a node that is lost with its disk, and Argo CD running the
hook. They set the tracking annotation by hand and create the passwords as plain Secrets, not
through sealed-secrets.

### Recovery

- **A broker crashes or its node restarts:** nothing to do. It comes back with its volume.
- **A broker lost its volume:** delete the claim `data-kafka-<n>` and the pod. The broker
  formats an empty volume and copies everything from the other two. Never do this for two
  brokers at the same time.
- **Everything is lost:** Kafka has no backup. Sync the add-on, then every
  `<service>-kafka`, which creates the topics, users and ACLs again. The producers then send
  the events in their outbox again (architecture, "Kafka", rows Outbox and DR). An event that is no longer in an
  outbox is gone, and consumers must accept duplicates.
