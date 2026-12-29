# Kafka

`platform/addons/kafka` is the event bus of the services (issues 330 and 317): Apache Kafka
4.3.2 in KRaft mode as a plain StatefulSet, without an operator. It is on in
test and prod; [Turn it on](#turn-it-on) has the order.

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
not in it, before it changes anything. A pull request of a service learns it earlier, from the job
[`Kafka grants`](service-release.md#kafka-grants).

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
- A producer also closes and flushes with a time limit. An idempotent producer needs an ID, which the
  brokers give out only while most controllers live. Without them the console producer of Kafka 4.3.2
  asked for it again and again, past its delivery timeout, and never ended.
- Only additive changes are allowed. `make test-platform-versions` compares the schema with
  the base branch and fails on anything else. A breaking change is a new file
  `v2.schema.json` and new topics `….v2`; the producer writes both until no consumer reads
  the old one.
- An event that a consumer cannot process goes to `<topic>.retry` and then to `<topic>.dlq`.

## kafka-provision

Argo CD installs the chart of a service twice: as `<service>` in its own namespace, and as
`<service>-kafka` in the namespace of Kafka (test: `<service>-test-kafka` in `kafka-test`). There the library chart renders only a
ConfigMap, a SealedSecret and the Job `provision-<service>-<hash>`, a hook that runs in every sync
([why the hash](vilna-service-chart.md#names-of-the-hook-jobs); before library chart 0.14.0 the name has none).
From 0.14.0 on a failed Job stays for a day; before, until the next sync replaces it.
The script `files/provision.sh`, the grants and the password of the administrator belong to
the add-on. The Job:

1. checks the whole declaration against the grants, and stops before the first change when a
   line is not allowed;
2. compares it with Kafka, and creates or changes only what differs. A second run reports
   `changes: 0`. A setting that is gone from the declaration goes back to that of the brokers;
3. refuses to delete a topic or to reduce its partitions. A person does that by hand;
4. sets the password and the quota of every user of the service;
5. removes every ACL of the users of the service that is not in the declaration.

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

The pods wait for these. `kafka-admin` comes as a SealedSecret from `sealed.admin`, `kafka-exporter` from `sealed.exporter`, and
`kafka-tls` from [cert-manager](#how-the-certificate-gets-there). Every password has only
letters and digits.

| Secret | Keys | Notes |
| --- | --- | --- |
| `kafka-admin` | `password` | 24 to 128 characters. For the user `admin`, which only the Jobs use. At the first start of a new cluster it is an argument of `kafka-storage.sh`, so root on the node could see it then |
| `kafka-tls` | `tls.crt`, `tls.key`, `ca.crt` | Subject exactly `CN=kafka`; valid for server and client; the names below |
| `kafka-exporter` | `password` | 24 to 128 characters. For the user `kafka-exporter`, which only reads names, offsets and replicas. Only the exporter and the CronJob that [creates its user](#switch-the-metrics-on) read it, never a broker |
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

The brokers read `kafka-tls` and `kafka-admin` only when they start. Argo CD never deletes the SealedSecrets
`kafka-admin` and `kafka-exporter`, also when a value is emptied by mistake.

- **Certificate:** after every renewal, restart the brokers one at a time
  (`kubectl rollout restart -n kafka statefulset/kafka`, in test `-n kafka-test`). Without it they use the old
  certificate until it expires, and an alert that watches cert-manager stays silent. Automate
  this before the first renewal.
- **Password of `admin`:** a new Secret alone locks out every Job, because Kafka keeps the old
  password. A person first sets the new one with `kafka-configs.sh --alter --entity-type users
  --entity-name admin --add-config-file <file>`, as `provision.sh` does for a service, and
  then changes the Secret.
- **Password of `kafka-exporter`:** change `sealed.exporter`. The CronJob `kafka-exporter-user` sets it within 10 minutes.
  Then restart the Deployment `kafka-exporter`, which reads it only at its start. An empty value changes nothing.
- **Password of a service:** change both SealedSecrets in one release. The next sync sets it,
  and the pods of the service need a restart.

## How the certificate gets there

cert-manager writes only into its own namespace. In test and prod it runs a private CA and issues
`kafka-tls` and `valkey-tls` (`storeCertificates` of that add-on). A small Job of the stores,
`tls-copy`, fetches the certificate every 10 minutes, at minute 3, 13 and so on. It does not start together with
`user-service-reap`: probes of prod failed near the full 10 minutes, and starting Jobs are one suspected cause:

| The account `tls-copy` of `kafka-test` may | It may not |
| --- | --- |
| read the one Secret `kafka-tls` in `cert-manager` | read the key of the CA, the certificate of Valkey or any other Secret there |
| create and change the one Secret `kafka-tls` in `kafka-test` | read or write another Secret in `kafka-test` |

The write is a server-side apply, and for that the API server also checks the name when it
creates. The account of `valkey-test` has the same rights on `valkey-tls`. The owner decided this
on 2026-12-27, instead of the replicator, which would have to read every Secret of the cluster,
the sealing key included. The replicator stays off.

The answer to a write shows the Secret, and while `kafka-tls` does not exist the account could
create it with another type, for example a token of an account of `kafka-test`. No other account
there has rights in the API. **Before one gets rights, check this again.**

Whoever can read `private-ca` in `cert-manager` can sign a certificate for `CN=kafka`, which is a
super user on the ports of the brokers. Only cert-manager can, and nobody but the brokers
reaches those ports.

A certificate lives a year and is renewed 30 days before its end. The Job copies the new one at once, but the
pods read it only when they start ([Renew them](#renew-them)). So somebody has 30 days for a
restart, and **nothing reminds them yet**.

## Turn it on

This is the order for each cluster, here with the files of test. Each row is a pull request of its own, one after the other.
`tests/unit/test_messaging_certificates.py` refuses an add-on that goes on before its namespaces,
its sealed values, Sealed Secrets or a safe cert-manager, and a service before Kafka or before the CA of
step 4. The alerts of step 6 are checked by hand. The databases go on
[before all this](backend-launch.md#order-in-test).

| # | Change, in the files of test | Before the next step |
| --- | --- | --- |
| 1 | `platform/addons/namespaces`: `sealed-secrets`, `cert-manager`, `kafka-test` and `valkey-test` with `enabled: true`. **Done in test** with [#970](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/970) | The four namespaces exist. Sealed Secrets does not start while one of its namespaces is missing |
| 2 | `platform/addons/sealed-secrets`: `enabled: true` ([Platform tree](platform-tree.md#switch-on-order)). **Done in test and prod** | The Application is Healthy |
| 3 | `platform/addons/cert-manager`: `enabled: true`. **Done in test and prod**. The pinned v1.21.4 has the fix of CVE-2026-97054. It requests 168 MB in test and 268 MB in prod; its share in `scripts/platform_budget.py` is 270 MB | The Certificates `private-ca`, `kafka-tls` and `valkey-tls` are Ready |
| 4 | `platform/tenancy/values.yaml`: the certificate of the CA (command 1) as `authorities.kafka.test` and `authorities.valkey.test`, and the recorded renders of the tenants | The namespaces of the services have `kafka-ca` and `valkey-ca` |
| 5 | `platform/addons/kafka`: `sealed.admin` (command 2) and `enabled: true`. The [metrics](#switch-the-metrics-on) can come later | `kafka-0` is ready, after 10 minutes at the latest |
| 6 | `messaging` of [observability](observability.md#kafka-and-valkey) with Kafka, and its rights in `platform/rbac/observability.yaml` | No alert fires |
| 7 | The same as 5 and 6 for [Valkey](valkey.md#turn-it-on) | |
| 8 | For each service: `kafka: true` in its tenant, then `uv run python scripts/platform_tenancy.py projects --write`, which writes its two projects and their kustomization. With `deploy.test: true` it gets the second Application | The Job `provision-<service>` ends with `changes:`. Then the target of the metrics in [observability](observability.md#kafka-and-valkey), when the exporter is on: before the first topic its alert would fire |

Each step also needs the new digest in `platform/versions.yaml` and changes the tests that say "is
off". These are the `tests/` of the add-on, in steps 1 and 7 also
`tests/unit/test_platform_messaging.py`, and in step 8 `tests/unit/test_platform_tenancy.py`.

Steps 5 and 7 also give the sealed Secret its class and date in `docs/registers/secret-rotation.json`.
`clusterId` stays as it is. It is not secret, and it must never change after the first start.
Then run the drills again (`make test-platform-messaging`), look at the checks of the table once more, and do the same in prod with `values-prod.yaml`, the
namespaces `kafka` and `valkey` and the keys `authorities.<store>.prod`. The namespaces, the
certificates and the copy of prod are prepared.

From library chart 0.14.0 on Argo CD deletes the Job of step 8 after a success. Then look at the last sync of
its Application instead: it must be `Succeeded`.

The second Application is `<service>-test-kafka`, in prod `<service>-kafka`. For the gateway the
name of its repository counts: `api-gateway-service-test-kafka`. It comes from the ApplicationSet
`services-kafka` and has the option `FailOnSharedResource=true`. Without it a hook with the name of a
foreign object makes Argo CD delete that object, and no admission policy sees a deletion.
Tested with Argo CD v3.6.3 on 2026-12-27: without the option the foreign ConfigMap was gone
after one sync; with it the sync failed five times and the object stayed the same, also when it was
a hook itself. Case T34 of the tenancy e2e repeats the second case with a normal object, and
its fixture was refused in the same cluster.

### Owner steps

No pull request and no agent does these. Take `sealing-test.crt` out of the escrow file first
([Platform tree](platform-tree.md#switch-on-order), owner step 3). What `kubeseal` prints may be
committed. Commands 2 to 4 show no password.

1. After step 3, the public certificate of the CA. It is no secret. Without `kubectl` the
   [cluster view](kube-access.md) shows it: `status.certificate` of the CertificateRequest
   `private-ca-1` in `cert-manager`, in base64. `status.ca` of `kafka-tls-1` and `valkey-tls-1` must be
   the same. Compare the subject: `vilnacrm-test-ca` or `vilnacrm-prod-ca`. With `kubectl`:

   ```bash
   kubectl -n cert-manager get secret private-ca -o jsonpath='{.data.tls\.crt}' | base64 -d
   ```

2. `sealed.admin` of Kafka. The password is made here and nobody needs to know it:

   ```bash
   (p=$(openssl rand -hex 24) || exit 1; printf %s "$p" | kubeseal --raw --scope strict --namespace kafka-test --name kafka-admin --cert sealing-test.crt --from-file=/dev/stdin)
   ```

3. `sealed.acl.platform` of Valkey, in the same way:

   ```bash
   (p=$(openssl rand -hex 24) || exit 1; printf %s "$p" | kubeseal --raw --scope strict --namespace valkey-test --name valkey-acl --cert sealing-test.crt --from-file=/dev/stdin)
   ```

4. `sealed.acl.<user>` of Valkey, here `user-service`: once for each of `user-service`,
   `core-service`, `api-gateway-service` and `notification-service`. The first line is the sealed hash
   for `sealed.acl`, the second the sealed password for the chart of the service. Put the name of the Secret
   that this chart uses in place of `SECRET`, and its namespace in place of `user-service-test`:

   ```bash
   (p=$(openssl rand -hex 24) || exit 1; printf %s "$p" | sha256sum | cut -c1-64 | tr -d '\n' | kubeseal --raw --scope strict --namespace valkey-test --name valkey-acl --cert sealing-test.crt --from-file=/dev/stdin; echo; printf %s "$p" | kubeseal --raw --scope strict --namespace user-service-test --name SECRET --cert sealing-test.crt --from-file=/dev/stdin; echo)
   ```

5. For step 8, the password of a Kafka user, here `user-service` (put the names of the service into the command). The first line is
   `kafka.sealedUsers.platform`, the second `kafka.sealedUsers.service` of the chart of the service:

   ```bash
   (p=$(openssl rand -hex 24) || exit 1; for n in kafka-test user-service-test; do printf %s "$p" | kubeseal --raw --scope strict --namespace "$n" --name kafka-user-user-service --cert sealing-test.crt --from-file=/dev/stdin; echo; done)
   ```

   The gateway has no Sealed Secrets in its namespace, so it needs its
   [own way](backend-launch.md#option-1-in-detail) for the second line, here and in command 4.

### Turn it off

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
Deployment `kafka-exporter` asks the brokers every 30 seconds as a user of its own. The CronJob
`kafka-exporter-user` gives that user `Describe` on all topics and groups and nothing else, so
it sees every name but no message.

`/metrics` has no login; the NetworkPolicy admits only vmagent.

**Not covered yet:** consumer lag, which is measured (`kafka_consumergroup_lag_sum`) but has no
alert, because each group needs a limit of its own, and the free space of the volumes.

### Switch the metrics on

They are off in test and prod and must be on before the first real data in prod. **No broker restarts**, so this
works while Kafka runs. Test first.

1. The owner seals a new password, here for test. For prod: `kafka` instead of `kafka-test`, and `sealing-prod.crt`:

   ```bash
   (p=$(openssl rand -hex 24) || exit 1; printf %s "$p" | kubeseal --raw --scope strict --namespace kafka-test --name kafka-exporter --cert sealing-test.crt --from-file=/dev/stdin)
   ```

2. One pull request: the output as `sealed.exporter` and `exporter.enabled: true` in the values of the environment, and the target
   of the metrics in [observability](observability.md#kafka-and-valkey) when the first topic exists.
3. Every 10 minutes the CronJob `kafka-exporter-user` looks whether the user can log in and has its rights, and adds what is
   missing. The log of its last run must end with `changes: 0`, that of the first with `changes: 3`. Until then the exporter keeps restarting and
   the add-on is not Healthy; nothing else depends on it.

**To take the access away**, for example after a leak: set `exporter.enabled: false` and wait for the sync, which removes the
CronJob. Check with `kubectl get jobs` that none of its Jobs still runs. Then delete the password with
`kafka-configs.sh --alter --entity-type users --entity-name kafka-exporter --delete-config SCRAM-SHA-512` and both rights with
`kafka-acls.sh --remove`, as for a user of a service. The SealedSecret and its Secret stay on purpose; a person deletes them.

## Memory

| | Requests | Limits |
| --- | --- | --- |
| Kafka and Valkey in prod, 3 nodes | 3.58 GiB | 5.00 GiB |
| Kafka and Valkey in test, 1 node | 1.28 GiB | 1.81 GiB |

It fits. The plan for test and prod together is 21.4 GB in steady use: the 17.5 GB of the
architecture, with 7.0 GB instead of 3.1 GB for the nodes themselves. Only those 7.0 GB were
measured (2026-12); the rest are estimates, and they already contain Kafka and Valkey. A
cautious estimate, with the whole limits of both add-ons **on top of** the plan:

- prod: 21.4 + 5.4 GB, about 27 GB of 72 GB, or of 48 GB while one node is down;
- test: 3.0 GB for the platform, 3.8 GB for data, services and extras, 2.35 GB for the node and
  1.9 GB for the limits, about 11 GB of 24 GB.

While a node is down its broker waits; it does not move to another node.

A broker may use at most 4.5 CPUs. On 2026-12-28 the busiest one used 0.45 at rest. A change of a limit
restarts the brokers, in prod one at a time.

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
| New limits replace all brokers, one by one, while a service writes (2026-12-29, [run 52395782579](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/52395782579)) | All are new after 233 s. 48,978 messages acknowledged, **0 failed, 0 lost**, no pause above 0.5 s. In [a later run](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/52415914166) the longest pause was 4.9 s, also with 0 failed and 0 lost; its cause is not known |
| All brokers and volumes are lost | Topics, users and ACLs are back after 169.1 s, all 5991 messages after 208.5 s |

**The 11 failed writes.** The drill writes with `kafka-verifiable-producer.sh`, which sets
`retries=0`, and that also switches idempotence off. So each write that meets the change of the
leader fails at once; its delivery timeout of 180 s does not help. Five runs had 0, 0, 2, 8 and
11 failures and never lost an acknowledged message. The drill keeps this tool on purpose, because
it shows every write that a client has to repeat. It does not prove that the retries of a service
hide a crash. None of the 11 was stored in this run: the topic held 5991 messages, the 5989 and
one each from two other drills. That is not a guarantee, see [Events](#events).

The rollout is another question: does a service notice it? So its producer has the settings of a normal
one, `retries` and idempotence, and the drill allows no failed write. The first run still used the tool
without repeats: 5 of 48,846 writes failed at a change of the leader, and writes never paused for more than
0.25 s ([run 52388224682](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/52388224682)). The CPU limit was not the cause: 4.5 CPUs are more than the 4 of that
runner, so it could not slow a broker down there. For the same reason the drill does not prove the limit for prod.

The evidence also names each change of a leader or of the active controller up to 10 seconds before and after the longest pause
(`leaders_around_it`, in seconds after its start), read from the metadata log when the writes are over. So the next long pause can be explained.

user-service (pull request 627) sets `acks=all` and idempotence, and its outbox sends an event
again when a write fails. Its delivery timeout is 5 s, so a crash can still fail a write there.

The values of test (one broker, single Valkey pods without Sentinel) were started once by hand,
on 2026-12-27 in a local k3d cluster with Kubernetes 1.34.13: cert-manager issued both
certificates, `tls-copy` copied them, and `kafka-0`, `valkey-0` and `valkey-history-0` became ready.
Argo CD synced Sealed Secrets with its real project under the admission policies, and a sealed
`kafka-admin` opened in `kafka-test`. No drill repeats this.

What the drills do not prove: behaviour on the real disks and network, a node that is lost with
its disk, and Argo CD running the hook of a service. They set the tracking annotation by hand and
create the passwords as plain Secrets.

### Recovery

- **A broker crashes or its node restarts:** nothing to do. It comes back with its volume.
- **A broker lost its volume:** delete the claim `data-kafka-<n>` and the pod. The broker
  formats an empty volume and copies everything from the other two. Never do this for two
  brokers at the same time.
- **Everything is lost:** Kafka has no backup. Sync the add-on, then every
  `<service>-kafka`, which creates the topics, users and ACLs again. The producers then send
  the events in their outbox again (architecture, "Kafka", rows Outbox and DR). An event that is no longer in an
  outbox is gone, and consumers must accept duplicates.
