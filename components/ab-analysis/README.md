# ab-analysis

A Rust program that watches the experiments of all services (S37.12). One run:

1. reads the experiments from the [registry](../../docs/experiments.md#the-registry);
2. reads the new evaluation events and adds them to its state;
3. asks the metrics store the guardrail queries;
4. ends an experiment when it must, and writes a report.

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
- **A request is not yet a kill.** The workflow can be off, or lose against another kill of the
  same file. The registry lists an experiment as long as its flag can serve a variant, also after
  the last day. So the job asks again every hour until the experiment is gone from the registry.
  From the fourth request on the run reports an error.
- **The last day** needs no data. An experiment ends on time also when the events or the metrics
  are down.
- A guardrail query returns a result only while the guardrail is broken. This is the machine form
  of the kill condition; the text `killCondition` of an experiment is for people.
- Events with `forced: true` are counted apart and are never part of a variant.

## The kill

The program starts `flag-kill.yml` in `bootstrap-infrastructure` with `repository`, `experiment`,
`environment` and `reason`. It uses the App `vilna-dispatch`; `--credentials` names the same
three files as for [github-verify](../github-verify/README.md#credentials).

The state keeps each accepted kill, so a later run does not send it again. If the program stops
between the call and the write of the state, the kill can be sent twice. `flag-kill.yml` accepts
that. A refused kill is tried again in the next run.

## Run it

```bash
cargo run -- --experiments experiments.json --events events.jsonl --state state.json \
  --report report.json --metrics-url http://localhost:8428 --credentials <directory>
```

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

`forced` is a field of the evaluation context. The service sets it to `true` when it has
validated the header `x-vilna-variant`. The exporter only copies it.

### Topic

| Rule | Value |
| --- | --- |
| Write | Only the user of the relay, or of its shipper |
| Read | Only the user of this program, with its own consumer group |
| Retention | At least 7 days, so that a job that was down can catch up. The declaration needs a size limit too |
| Kafka is down | Evaluation goes on. The exporter retries in the background and never blocks it |
| The buffer is full | The exporter drops the oldest events and counts them in a metric |

An event can arrive twice, for example after a retry. Users are counted by hash, so this does not
change the number of users.

## What is open

| Part | Why |
| --- | --- |
| Kafka as source | The topic, its users and the relay come with pull requests 902 and 904, which are not merged. The trait `EventSource` is the place for it; now there is only `JsonLines` |
| CronJob, image and NetworkPolicy | The namespace `flags` comes with pull request 904, and nothing publishes the image |
| Exporter | The log of the relay in pull request 904 has no `forced` and no `environment` |
| Licence and language-policy entries (T37.12.4) | The check of S4.7 reads the table of the platform images (`charts/vilna-platform/licences.yaml`). This program has no image yet, so it has no entry |
| Result in the issue of the experiment | The metadata names no issue. The report has all numbers |
