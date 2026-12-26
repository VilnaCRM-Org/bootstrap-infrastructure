# ab-analysis

A Rust program that watches the experiments of all services (S37.12). One run:

1. reads the experiments from the [registry](../../docs/experiments.md#the-registry);
2. reads the new evaluation events and adds them to its state;
3. asks the metrics store the guardrail queries;
4. ends an experiment when it must, and writes a report;
5. opens one issue with the result of each experiment that is over;
6. sends its numbers to the metrics store, so that an alert notices when it does not run.

It never names a winner. The statistical method is still an open question (OQ-ABSTATS).

**Nothing runs it yet.** See [What is open](#what-is-open).

## Results

| Outcome | When |
| --- | --- |
| `killRequested` | A guardrail query returns a result, or the last day is over. `reason` says which. The workflow `flag-kill.yml` was asked to end it |
| `running` | There is enough data and no guardrail is broken |
| `inconclusive` | Not enough data, no guardrail query, or no answer from the metrics store or the events |
| `planned` | The experiment has not started |

- **Enough data** means: every variant has `minimumSampleSize` different users. Without that
  field it is 100. Before that no guardrail is asked, so nothing is killed.
- **At most 50000 users of a variant are remembered.** Anyone who can reach the relay can invent users, and
  without a limit the job would no longer fit into its memory. `minimumSampleSize` cannot be higher.
  About 40 full variants fit into the 256 MiB of the chart.
- **A request is not yet a kill.** The workflow can be off, or lose against another kill of the
  same file. The registry lists an experiment as long as its flag can serve a variant, also after
  the last day. So the job asks again every hour until the experiment is gone from the registry.
  From the fourth request on every run reports an error.
- **Another start date** in the registry is a new experiment. The counts of the old one end with its result.
- **Events that Kafka deleted before they were read** are an error with their number.
- **The last day** needs no data. An experiment ends on time also when the events or the metrics
  are down.
- A guardrail query returns a result only while the guardrail is broken. This is the machine form
  of the kill condition; the text `killCondition` of an experiment is for people.
- Events with `forced: true` are counted apart and are never part of a variant.

## The kill

The program starts `flag-kill.yml` in `bootstrap-infrastructure` with `repository`, `experiment`,
`environment` and `reason`. It uses the App `vilna-dispatch`; `--credentials` names the same
three files as for [github-verify](../github-verify/README.md#credentials).

## The result

When an experiment is gone from the registry, the program opens an issue in the repository of the service, with the
users of each variant and the broken guardrail. It opens none when the App already has an issue with this title, and none
when nobody was counted. If GitHub refuses, it tries again in the next run. The issue names no winner.

## The state

The state keeps each accepted kill, so a later run does not send it again. If the program stops
between the call and the write of the state, the kill can be sent twice. `flag-kill.yml` accepts
that. A refused kill is tried again in the next run.

## Run it

```bash
cargo run -- --environment test --experiments experiments.json --events events.jsonl --state state.json \
  --report report.json --metrics-url http://localhost:8428 --credentials <directory>
```

| Option | Value |
| --- | --- |
| `--environment` | `test` or `prod`. The experiments of the other one in the registry are left alone: this cluster does not see their events |
| `--experiments` | A file, or an `https://` address |
| `--events` | A file with one event in each line, or `kafka://<user>@<host>:<port>/<topic>` |
| `--kafka-credentials` | Only with Kafka: a directory with the files `password` and `ca.crt`. The connection always uses TLS and SCRAM-SHA-512 |
| `--credentials` | The directory of the App |
| `--api-url` | Only for tests: a stand-in for GitHub |

If Kafka does not answer within 30 seconds, the run goes on without new events and reports an error.

The exit code is 1 when the report has `errors`. The state file holds the offsets and the counts
together. After a day without a run the program goes on from there. The state contains hashes, so
keep it as safe as the topic. Two runs must never share a state at the same time.

`make test-ab-analysis` checks the format, runs clippy and the tests. They use no network.

## The evaluation event (S37.11)

[`schema/evaluation-event.schema.json`](schema/evaluation-event.schema.json) is the contract of
the topic `flags.evaluations.v1`. An [example](schema/examples/valid/evaluation.json):

```json
{
  "id": "0193f0a0-7c00-7000-8000-000000000001",
  "type": "flag.evaluated",
  "occurredAt": "2027-01-11T10:15:30.123Z",
  "data": {
    "flagKey": "website.new-banner",
    "variant": "blue",
    "targetingKeyHash": "3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b",
    "environment": "prod",
    "forced": false
  }
}
```

It is the event envelope of the platform. The key of the record is `targetingKeyHash`.

### Hash of the targeting key

`targetingKeyHash` = lower-case hex of `HMAC-SHA256(salt, flagKey + "\n" + targetingKey)`.

- The flag key is part of the input, so one user has a different hash in each experiment.
- The salt is a secret of the service, at least 32 random bytes. Without a secret, anybody could
  hash all known user ids and compare.
- The SDK makes the hash before the context leaves the service. The relay gets only the hash.
- A browser cannot keep a secret. There the targeting key is a random first-party id and never a
  user id or an e-mail address.
- Do not change the salt during an experiment. Every user would count twice.
- Test an SDK with this case: salt `example-salt-that-is-public-and-never-used`, flag
  `website.new-banner`, user `user-1`. The result is
  `1b541b2b994124e8407281afb618c6a5684eaade23db61d3ac33eb8a3637533b`.

The service marks a forced session in the context of the evaluation, when it has validated the
header `x-vilna-variant` or set `qa-agents`:
`"gofeatureflag": {"exporterMetadata": {"forced": true}}`. The shipper only copies the mark.

### Topic

| Rule | Value |
| --- | --- |
| Write | Only the user of the relay, or of its shipper |
| Read | Only the user of this program. It has no consumer group: the offsets are in its state |
| Retention | At least 7 days, so that a job that was down can catch up. The declaration needs a size limit too |
| Kafka is down | Evaluation goes on. The events wait on the disk of the node ([Flag events](../../docs/flag-events.md)) |
| The buffer is full | The shipper drops the new events. There is no counter, but an alert notices a full buffer, or a loss of more than 100 events in 15 minutes. S37.11 asks to drop the oldest, which Vector cannot do |

An event can arrive twice, for example after a retry. Users are counted by hash, so this does not
change the number of users.

## What is open

| Part | Why |
| --- | --- |
| Switch it on | It needs Kafka ([pull request 902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902)), the relay ([pull request 924](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/924)) and the App `vilna-dispatch`. [Flag events](../../docs/flag-events.md) has the steps |
| The image | No workflow publishes it with a signature |
| Licence and language-policy entries (T37.12.4) | The check of S4.7 reads the table of the platform images (`charts/vilna-platform/licences.yaml`). This program has no published image yet, so it has no entry |
| The statistical method | OQ-ABSTATS. The owner decides |
| The primary metric | It is only a name, without a query, so nothing evaluates it. The result has the users and evaluations of each variant, and no recommendation (FR-97). It needs the method first |
