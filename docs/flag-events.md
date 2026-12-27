# Flag events and the A/B analysis

How an evaluation of a flag gets into Kafka, and how the program that ends a harmful experiment runs (S37.11, S37.12).

**Nothing here is on.** The shipper is the add-on `platform/addons/flag-events`, off in every environment, and its namespace is
off too. The analysis is the prepared chart `charts/ab-analysis`, which no cluster has.

```mermaid
flowchart LR
  service[Service] -->|asks for a flag| relay[Flag relay]
  relay -->|one log line| vector[Vector on the node]
  vector -->|event| kafka[(Kafka)]
  kafka --> job[ab-analysis, every 5 minutes]
  metrics[(Metrics)] -->|guardrails| job
  job -->|kill, result| github[GitHub]
```

| Part | What it does |
| --- | --- |
| Relay ([Feature flags](feature-flags.md)) | Writes one line to its log for each evaluation. It never waits for Kafka |
| DaemonSet `flag-events` | Vector. It reads only the log files of the relay, checks each line and sends an event to the topic `flags.evaluations.v1` |
| CronJob `ab-analysis` | Counts users, asks the guardrails, starts the kill ([component](../components/ab-analysis/README.md)) |

## What gets lost, and when

| Case | Result |
| --- | --- |
| Kafka is down | The flags go on. Up to 256 MiB of events, about 750,000, wait on the disk of the node |
| The buffer is full | **New** events are dropped, and the alert `FlagEventsDropped` fires. Vector has no counter for them; the alert compares what came in with what the buffer took. S37.11 asks to drop the oldest, which Vector cannot do |
| The shipper restarts | It goes on where it stopped. A few events can arrive twice. Users are counted once |
| The node deletes the log first | These events are lost, and nobody can count them. This needs a shipper that is down for long: `FlagEventsShipperDown` fires after 10 minutes |
| A line breaks the contract | It is not sent, and `FlagEventsUnreadable` fires. The usual cause is a service that sends a plain user name |
| The analysis was down longer than Kafka keeps events | It reports the number of lost events as an error, and `ABAnalysisEventsLost` fires |

## What the relay needs

`evaluationLog.enabled: true` in the add-on `flags`. Each line then has the field `forced`, because a forced session
must not count as a user. A line without it is not sent.

The relay fills `.Metadata` only from `gofeatureflag.exporterMetadata` in the context of a request
([Experiments](experiments.md#force-a-variant)). A plain field `forced` does not reach the log. This was tried with relay
1.59.1.

## What Kafka needs

[Kafka](kafka.md) is off. The parts are in the repository, and off with it:

| Part | Where |
| --- | --- |
| Owner `flags` of the prefix `flags.` and of the two users | `files/grants.yaml` of the add-on `kafka` |
| Topic `flags.evaluations.v1`: 3 partitions, 7 days, at most 1 GiB for each | `files/kafka-declaration.yaml` of the add-on `flag-events` |
| User `flags-shipper`: only Write and Describe on the topic | the same file |
| User `flags-analysis`: only Read and Describe. It has no consumer group: the offsets are in its own state | the same file |
| Way in on port 9093 | `platformClients` in the values of the add-on `kafka`, empty |

A unit test runs the declaration through the real `provision.sh` with the real grants, and renders it with the library chart
for both namespaces.

**Nothing brings the declaration to Kafka yet.** The policy `vilna-kafka-tenant` admits the Job only from an Application
`flags-kafka` (test: `flags-test-kafka`), like the one of a service, and none exists. The add-on `kafka` must not run the Job
itself: its project allows no Job and no Secret.

## Switch it on

For the owner. First in test, one step at a time.

1. The relay, Kafka and the add-on `observability` run. The relay has `evaluationLog.enabled: true`.
2. An Application brings the declaration to Kafka, with a sealed password for each of the two users.
3. The namespace `flag-events` exists. It needs the Pod Security level `privileged`, because the shipper reads files of the node.
   PT014 refuses this level in our own values, so it needs a reviewed exception for `flag-events` first, as for the
   [log store](edge-and-logs.md#turn-on-the-log-store).
4. Let the add-on `sealed-secrets` reach the namespace: `additionalNamespaces`, its project, `ADDON_EXTRA_NAMESPACES` and
   `platform/rbac/sealed-secrets.yaml`. The namespace must exist first, or the controller does not start.
5. Seal the password of `flags-shipper` ([Cluster secrets](cluster-secrets.md)) for the Secret `flags-shipper-kafka` in
   `flag-events`, key `password`, **without a line break at the end**: Vector would take it as a part of the password. Put the
   result into `shipper.encryptedPassword`.
6. Set `platformClients: [flag-events]` in the add-on `kafka`. Put the public certificate of the authority of Kafka into
   `kafka.authority`, and set `enabled: true`. The same pull request needs an entry for `vector`, which runs as root, in
   `platform/addon-exemptions.yaml`, and a share of the memory plan in `SHARES` of `scripts/platform_budget.py`. The checks
   refuse the add-on without them, and refuse the entry for `vector` before the add-on is on.
7. Let the add-on `observability` read the metrics: `watch` and `targets`, and everything else that
   [Feature flags](feature-flags.md#switch-on), step 5, names for the namespace `flags`. The shipper does not ask the metrics store, so
   do not make it a client.
8. Check: ask the relay once, and read the topic. The record has the form of
   [the example](../components/ab-analysis/schema/examples/valid/evaluation.json).

Then the analysis. It holds the key of `vilna-dispatch`, so it does not share the `privileged` namespace of the shipper: it has a
chart of its own, `charts/ab-analysis`, for the namespace `ab-analysis` with the level `restricted`. The chart is no add-on yet,
because an add-on needs a pinned image, and none is published.

1. The registry runs ([Experiments](experiments.md#switch-it-on)), and the App `vilna-dispatch` exists
   ([QA hooks](qa-hooks.md#create-the-apps)).
2. Publish the image of `components/ab-analysis` with a signature. No workflow does this yet.
3. Move the chart to `platform/addons/ab-analysis`, and give it a pin, a project and a namespace like any other
   [add-on](platform-tree.md). Do steps 4, 6 and 7 above for this namespace too. The analysis does
   ask the metrics store, so it also needs an entry in `clients` of `observability`.
4. Seal the password of `flags-analysis` and the three keys of the App, as `values.yaml` names them.
5. Set `enabled: true`, the tag and the digest of the image. The cluster needs a storage class.
6. Check the log of the first Job. Without an experiment it ends green, and `ab_analysis_errors` is 0.

**Way back.** `enabled: false` in `ab-analysis` stops the analysis; then no experiment ends by itself any more. `enabled: false`
in `flag-events` stops the shipper. Remove `/var/lib/vector-flag-events` on each node: waiting events lie there. Revoke the two users in Kafka.

## Tests

| Command | What it proves |
| --- | --- |
| `make test-flag-events` | The pipeline in Vector and all alerts, without a network |
| `make test-platform-tenancy` | This and the templates of both charts |
| `make test-ab-analysis` | The analysis |
| `tests/k3d/flag-events/prove.py` | The whole way with the real relay, Kafka with TLS and logins, and Vector: [16 of 16 checks](../tests/k3d/flag-events/README.md). Not part of CI |
