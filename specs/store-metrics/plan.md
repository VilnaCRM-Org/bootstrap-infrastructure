# Metrics and logs of Kafka and Valkey for people and AI agents

Order of the owner, 2026-12-31: Kafka and Valkey get metrics and logs that Radar MCP can read.
Occasion: main-3 loses CPU time, Kafka answers late, and nothing names the slow broker.

## What exists

- `kafka-exporter` and `valkey-exporter` with their users, policies, monitors and first alerts are built and off.
  They need a sealed password for each namespace. Neither restarts a store.
- Safe log records of `kafka` and `valkey` are readable in prod through `/logs/`. Radar MCP reads metrics, never raw
  pod logs, and that stays so. The test cluster has no log reader.

## Requirements

| Id | Requirement | Proof |
| --- | --- | --- |
| FR-1 | Both exporters are on, in test first, then in prod; no store restarts | Rendered StatefulSets do not change |
| FR-2 | Kafka: brokers, leader and in-sync replicas of each partition, offsets, consumer lag and members | Keep list, chart test |
| FR-3 | Valkey: scrape time and errors, clients, rejected and evicted, commands and their time, replication age, persistence state | Keep list, chart test |
| FR-4 | The time of a TLS connection to each broker and each store pod is measured, so a slow one has a name | Monitor, chart test |
| FR-5 | Alerts: one broker or store much slower than the others, broker missing, growing consumer lag, broken persistence | vmalert-tool cases, firing and silent |
| FR-6 | Safe log records of `kafka` and `valkey` are counted as a metric by level, container, event, reason, component and node, so Radar MCP can read them in test and prod | Collector test |
| FR-7 | The owner seals all four passwords with one command that prints none of them | Helper, tried with a throw-away certificate |
| NFR-1 | No text of a log line, key, value, user or address in a label; bounded number of series | Collector test, count |
| NFR-2 | Least privilege: Kafka user `Describe` only, Valkey user `INFO` and `CLUSTER INFO` only, scrape Role only in the two namespaces | Review |
| NFR-3 | Memory of the new pods fits the plan | `docs/observability.md` table |

## Not in this change

- JMX metrics of the brokers (time of each request type). They need a restart of every broker, so they go with
  the Kafka part of #1002.
- Any log text beyond the 30 of `candidates.md`, which the owner approved on 2026-12-31 (limit 280). They are part
  of this change.
- The Valkey probe that probably causes the steady warnings: it restarts the stores, so it goes with #1002.

## Steps

1. Metrics: keep lists, connection time, alerts, tests.
2. Log counters in the collector, tests.
3. Helper for the passwords, docs, versions.
4. Owner runs the helper; pull request for test.
5. After a check in test: a second, small pull request for prod.
