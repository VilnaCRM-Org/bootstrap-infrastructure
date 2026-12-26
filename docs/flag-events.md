# Flag events and the A/B analysis

How an evaluation of a flag gets into Kafka, and how the program that ends a harmful experiment runs (S37.11, S37.12).

**Nothing here is on.** No cluster has the chart `charts/flag-events`, because it does not lie below `platform/addons`.
Its switch `enabled` is `false` too.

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
| Relay ([pull request 924](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/924)) | Writes one line to its log for each evaluation. It never waits for Kafka |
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

The log format of pull request 924 has no field `forced`. Without it the shipper sends **nothing**, because a forced
session would count as a user. Add this at the end of `logFormat`:

```text
"forced":{{ eq (printf "%v" (index .Metadata "forced")) "true" }}
```

The relay fills `.Metadata` only from `gofeatureflag.exporterMetadata` in the context of a request
([Experiments](experiments.md#force-a-variant)). A plain field `forced` does not reach the log. This was tried with relay
1.59.1.

## What Kafka needs

[Pull request 902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) brings Kafka. It needs:

| Thing | Value |
| --- | --- |
| Owner in `files/grants.yaml` | `flags`, with `topicPrefixes: [flags.]` |
| Topic | `flags.evaluations.v1`, 3 partitions, retention 7 days **and** a size |
| User `flags-shipper` | Write and Describe on the topic |
| User `flags-analysis` | Read and Describe on the topic. It has no consumer group: the offsets are in its own state |
| Way in | Port 9093 for the namespace `flag-events` and pods with `vilna.io/egress-kafka: "true"` |

## Switch it on

For the owner. First in test, one step at a time.

1. The relay, Kafka and the add-on `observability` run. The relay has `evaluationLog.enabled: true` and the field above.
2. Kafka has the topic and the two users.
3. Move the chart to `platform/addons/flag-events`, and give it a pin, a project and a namespace like any other
   [add-on](platform-tree.md). The namespace needs the Pod Security level `privileged`, because the shipper reads files of the
   node. The [admission policies](admission-policies.md) need an exception for these two `hostPath` volumes.
4. Seal the password of `flags-shipper` ([Cluster secrets](cluster-secrets.md)) for the Secret `flags-shipper-kafka` in
   `flag-events`, key `password`, **without a line break at the end**: Vector would take it as a part of the password. Put the
   result into `shipper.encryptedPassword`.
5. Put the public certificate of the authority of Kafka into `kafka.authority`, and set `enabled: true`.
6. Add `flag-events` to `watch` and `targets` of the add-on `observability`, and to its clients of the metrics store.
7. Check: ask the relay once, and read the topic. The record has the form of
   [the example](../components/ab-analysis/schema/examples/valid/evaluation.json).

Then the analysis. **Decide first where it runs.** It holds the key of `vilna-dispatch`, and here it shares a `privileged`
namespace with the shipper: whoever may create a pod in it can take the node and the key. Better is a namespace of its own
with the level `restricted`. The chart cannot do that yet. It is a small change of `templates/analysis.yaml`, its network
policies and its alerts.

1. The registry runs ([Experiments](experiments.md#switch-it-on)), and the App `vilna-dispatch` exists
   ([QA hooks](qa-hooks.md#create-the-apps)).
2. Publish the image of `components/ab-analysis` with a signature. No workflow does this yet.
3. Seal the password of `flags-analysis` and the three keys of the App, as `values.yaml` names them.
4. Set `analysis.enabled: true`, the tag and the digest of the image. The cluster needs a storage class.
5. Check the log of the first Job. Without an experiment it ends green, and `ab_analysis_errors` is 0.

**Way back.** `analysis.enabled: false` stops the analysis; then no experiment ends by itself any more. `enabled: false` stops
both. Remove `/var/lib/vector-flag-events` on each node: waiting events lie there. Revoke the two users in Kafka.

## Tests

| Command | What it proves |
| --- | --- |
| `make test-flag-events` | The pipeline in Vector and all alerts, without a network |
| `make test-platform-tenancy` | This and the templates of the chart |
| `make test-ab-analysis` | The analysis |
| `tests/k3d/flag-events/prove.py` | The whole way with the real relay, Kafka with TLS and logins, and Vector: [16 of 16 checks](../tests/k3d/flag-events/README.md). Not part of CI |
