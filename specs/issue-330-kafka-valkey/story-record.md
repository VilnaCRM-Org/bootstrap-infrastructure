# Kafka and Valkey: record of E27, E5 and S7.6

Issues: E27 #330 (S27.1 #628, S27.2 #629, S27.3 #630, S27.4 #631, S27.5 #632), E5 #317
(S5.1 #430, S5.2 #431, S5.3 #432, S5.4 #433, S5.5 #434, S5.6 #435) and S7.6 #449. The plan is
in `specs/issue-307-k8s-native-platform/`; this file records where the result differs and
what is proven. The guides are `docs/kafka.md` and `docs/valkey.md`.

## What was outdated in the plan

| Plan | Now |
| --- | --- |
| Kafka 4.x and Valkey 9.x without a patch version | Kafka 4.3.2 (2026-10-20) and Valkey 9.2.2 (2026-12-09), read from the release pages on 2026-12-23. Kafka 4.4.0 (2026-10-22) exists; 4.3.2 is the bugfix release of the line before it |
| user-service is PHP with keys `us:` | It is Rust. It uses `us:` for all keys only since its open pull request 627, and it writes the topic `notifications` without a version |
| The id of an event is a UUID of version 7 | The schema accepts version 5 too, because user-service derives some ids from the data |
| 17.5 GB in steady use, 3.1 GB for the nodes | 21.4 GB and 7.0 GB. Only the 7.0 GB were measured (2026-12) |
| `kafka-provision` runs before the workloads (FR-31) | It is in an Application of its own, so nothing orders it before the pods of the service. Until follow-up 6 decides this, a new topic is one release and its first use the next |
| Topic and user names begin with the service name | They do not: `user.`, `iam.`, `iam-control`. So `grants.yaml` says who owns which prefix |
| `platform/kafka-grants.yaml` | `platform/addons/kafka/files/grants.yaml`, because Helm reads only files inside the chart |
| Test and prod share one cluster | Two clusters. The namespaces stay `kafka-test` and `valkey-test` in test, because the tenancy policies name them |
| Tenancy opens 6379 for the class `valkey` | Sentinel needs 26379 too; added |
| S5.2: an event that fails goes to PostgreSQL, not to a dead-letter topic | user-service writes to `user.events.v1.dlq`. The naming rule allows `.retry` and `.dlq`. **The owner decides** whether the plan or the service changes |
| S5.3: the policy forbids the Job to name the Secret `kafka-admin` | The Job needs the password of the administrator. The policy fixes the Job completely instead: image, command, script, volumes and environment |
| S7.6: `service-ci.yml` checks the grants | Done in a job of its own, `Kafka grants`, which reads the values of the service and renders nothing ([how](../../docs/service-release.md#kafka-grants)). It is no required check yet. The Job is still the check that counts |
| A provision tool in Rust or Go | Bash with the tools in the Kafka image, so no second image needs a build and a signature |

## Acceptance criteria

"Drill" is `make test-platform-messaging` on k3d; "unit" runs in the PR checks.

| Story | Criterion | Result |
| --- | --- | --- |
| S27.1 | Settings, no external listener, no Strimzi CRD | Proven (helm unittest, unit) |
| S27.1 | `kafka-native` fails | Proven (helm unittest) |
| S27.2 | A client without a login and a user without an ACL are refused | Proven (drill) |
| S27.3 | The second run changes nothing; fewer partitions and a lost topic are refused | Proven (drill, unit) |
| S27.4 | Own prefix works, another is denied | Proven (drill) |
| S27.5 | One broker stops: no acknowledged write is lost, it replicates again | Proven (drill) |
| S27.5 | Two brokers stop: `acks=all` fails and an alert fires | The write: proven (drill). The alert: proven only as a rule test with vmalert-tool, not end to end |
| S27.5 | Toggle of the S3 sink | **Not delivered.** The render refuses `true`; no connector is reviewed |
| S5.1 | A foreign prefix is denied | Proven (drill): every user of the values against every other |
| S5.1 | Every consumer survives an outage of Valkey in test | **Not proven.** Needs the services on the cluster. user-service answers 503 at sign-in on purpose |
| S5.2 | A valid envelope passes, a breaking change fails in CI | Proven (unit, `make test-platform-versions`) |
| S5.2 | Failed events go to PostgreSQL | **Contradicts user-service**, see above |
| S5.3 | No Strimzi CRD, no external listener; a foreign topic fails the render | Proven (unit, helm unittest). Since 2026-12-27 `service-ci.yml` also compares the declared topics and rights with `grants.yaml`; it renders nothing, see above |
| S5.3 | Policy `vilna-kafka-tenant` in `Deny` | Proven (drill), with the deviation above. `kafka: true` is accepted since 2026-12-27, no tenant has it. Since then the policy also lets Sealed Secrets write its one Role and RoleBinding in `kafka-test`: a second exception to the criterion, needed to open the passwords. The owner decided against the replicator: a Job copies one certificate |
| S5.4 | Topics and ACLs return after the loss of the cluster | Proven on k3d (drill), with a file that stands in for the outbox. **Not done** on the live test cluster, and the state of the gateway was not part of it |
| S5.4 | Loss window of a topic without an outbox | No such topic exists today. Kafka has no snapshot, so such a topic would lose everything |
| S5.4 | One broker with `acks=all` | Proven (drill) |
| S5.5 | The history comes back from Kafka; read marks reset | Proven with a stand-in for the consumer (drill). It does not happen by itself: a person must reset the offsets of the group first (`docs/valkey.md`). The real service repeats it later |
| S5.6 | A new service entry reaches nothing of others; a wildcard fails | Proven: topics, every entry of the grants against every other (unit) and three services on a real cluster (drill); keys, every user against every other (drill) |
| S7.6 | Render rules, grants, hook, quota, both SealedSecrets | Proven (helm unittest, unit, drill). Unsealing was tested once by hand, on 2026-12-27 with `kafka-admin`. `service-ci.yml` compares the declaration with the grants, see the deviation above |

## Drill results

[Run 51480668220](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51480668220) on commit `f672e690`, 2026-12-24, passed every drill in one run. The
numbers are in `docs/kafka.md` and `docs/valkey.md`, section "Drills". Later commits change
documents, a help line of the `Makefile`, `pyproject.toml` (it names `jsonschema` and the two new
scripts), and how the drill script collects failures, with its unit test. Merges of main changed
other policies of `admission-policies` and `scripts/platform_tree.py`, which the drills use. The
policy of Kafka got a switch, which is on in test and prod. No drill changed.

One broker crash: 5989 of 6000 writes acknowledged, 11 failed, none of the acknowledged lost.
The producer of the drill has no retries; `docs/kafka.md` says what a real producer must do.

## Follow-ups before the switch

1. An exporter for under-replicated partitions, consumer lag, Valkey memory and disk space.
2. A setting for the private CA of Valkey in user-service and notification-service.
3. An alert that is seen to fire on a real cluster.
4. A drill with the values of test. They were started once by hand on 2026-12-27 (`docs/kafka.md`,
   "Drills"); the drills use those of prod.
5. The unread counts of notification-service. It writes them to `notifications`, which belongs to
   user-service, and a grant never gives `Write`. Without a decision the history works, but every
   unread count is refused. **The owner decides:** a topic of its own (`notification.` belongs to
   the service already), which its code must support, or a grant that may write.
   S17.3 plans that write, so it cannot be delivered as written today. Once the counts may be
   written, record what a loss of Kafka costs, because they go through no outbox.
6. The order of the second Application before the pods of the service. The Application itself
   (ApplicationSet `services-kafka`) exists since 2026-12-27, TN001 accepts `kafka: true`, and TN016
   requires `vilna-kafka-tenant` for it.
7. The exception of `vilna-kafka-tenant` for observability checks only the kind and the name of the
   Role and RoleBinding `kube-state-metrics`. It should also check their rules and subject, with a
   refused case in the drill. Until then PT015 pins them.
8. A service behind the edge cannot have its Kafka password in its own namespace: its project
   refuses a SealedSecret and `vilna-route-secrets` a Secret. Decide how it gets the password
   before the first such service, without a broad exemption.
