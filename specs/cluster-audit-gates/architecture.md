# Architecture

## The check

`scripts/platform_workloads.py` reads the rendered objects of an add-on as pods, and
`scripts/platform_workload_risks.py` names what each of them lacks. `scripts/platform_guardrails.py` compares that with `workloads` in
`platform/guardrails/reasons.yaml`, as it does for RBAC. The job and the Make target stay the same.

- **A custom resource counts as its pods**, because the operator makes them later: `Cluster`,
  `Pooler`, `ObjectStore`, and the four kinds of VictoriaMetrics. What the operator always sets is
  not asked for, but only for its own containers: one that the manifest adds is judged in full.
  This list is knowledge about a version, so an update of an operator must look at it.
- **An unknown kind is not passed in silence.** With a pod template it is judged like a Deployment. Without
  one it is a finding (`unknown-kind`) when it belongs to the API group of one of these three operators. A kind of
  **another** group without a pod template is taken for one without pods, so a new operator needs its group here.
- **An empty render is a finding.** Each add-on must render a workload in test and in prod, or be in
  `NO_WORKLOADS`. Else a condition that hides all pods would pass every rule. One workload less is seen in the
  rendered diff of the pull request, not by this rule.
- **`env: test` limits a reason to one environment.** A reason that only test needs must say so, or it would
  hide the same gap in prod.
- **A token is judged as Kubernetes does it:** the pod, then the account, then yes. A mount by hand at
  the same path in every container counts as no automatic mount.

## CPU limits

A limit that is too low slows a pod down and nobody gets an error. So the limits are far above the use
at rest on the slowest node, and nothing gets less than 500m. They sum up to more than the CPUs of
a node; that is allowed for limits.

| Container | At rest | Limit | Based on |
| --- | --- | --- | --- |
| Traefik | 35m | 4 | In the path of each request; load tests of the services on one VPS used all CPUs |
| cloudflared | 24m | 2 | In the path of each request, TLS and QUIC |
| VictoriaMetrics | 349m | 4 | Queries of rules and canaries at the same time |
| Argo CD controller, repo-server | 23m, 29m | 4, 2 | A sync of all Applications; four renders at once |
| Kafka (second part) | 447m | 4.5 | Start of the JVM, copies to a broker that comes back |
| PostgreSQL (second part) | 162m | 4 | Parallel queries, vacuum |
| Valkey, Sentinel (second part) | 168m, 230m | 2, 2.3 | One thread and the threads for TLS |
| pgbouncer (second part) | 21m for the pod | 1 | It has one thread |
| The rest | up to 153m | 500m to 2 | At least ten times the use |

**The host can take CPU time too.** On 2026-12-28 main-3 did not get 17 to 47 percent of its CPU time, and
the metric for steal stayed at 0. The new alert `NodeCpuMissing` sees that; over 36 hours it would have fired for 6.5 hours
on main-3, 0.8 on main-1, 0.1 on main-2 and never in test. A limit adds its own pauses to such a stall, so it has
to stay far from the use.

**There were no peaks to look at.** After the merge somebody watches throttling and memory for a day
([how](run-summary.md#after-the-merge)). Way back for one container: raise or remove its limit and write the reason.

## Two pods in prod

| Now two | Why it works |
| --- | --- |
| Argo CD repo-server (with its own pull request) | No state |
| Argo CD ApplicationSet controller (with its own pull request) | Leader election, which the chart turns on with the second pod |
| cert-manager cainjector, VictoriaMetrics operator | Leader election |
| vmalert | Both run each rule; Alertmanager and the store drop the copy |
| vmagent | Both read each target, and the store keeps one sample for each 30 seconds (`dedup.minScrapeInterval`), so nothing is stored twice. The cost is 113 MB and 43m CPU more, and each target is asked twice |
| Proxy of the cluster view (`metrics-view`) | No state |
| Release report | Each pod writes its own report. For up to 30 seconds after a change the two can differ ([why that is safe](../../docs/release-report.md#two-pods-in-prod)) |
| Proxy of the log store, flags (flags are still off) | No state |

Why the others stay at one is in `platform/guardrails/reasons.yaml`, and [exceptions.md](exceptions.md) names each.

## Memory

The first version left the shares as they were and gave them as a reason. That is no reason, so three shares grew:

| Add-on | Share before | Share now | Requests in prod | Requests in test |
| --- | --- | --- | --- | --- |
| Argo CD, with requests that equal its use | 450 MB | 950 MB | None yet, so the share counts; 940 MB with its own pull request | 688 MB |
| Observability, two pods each of vmagent, vmalert and the proxy of the cluster view | 800 MB | 975 MB | 956 MB (973 on three nodes) | 621 MB |
| Release report, two pods | 55 MB | 105 MB | 101 MB | 50 MB |

| | Requests | Of the nodes | The limit of 60 percent | Left |
| --- | --- | --- | --- | --- |
| Test, one node | 9,426 MB | 39 percent | 14,400 MB | 4,974 MB |
| Prod, two of three nodes | 16,683 MB | 35 percent | 28,800 MB | 12,117 MB |

Before this change `main` had 9,239 MB in test and 15,797 MB in prod. The total of prod also has the 84 MB of
the backup copy and the reader of the logs, which came later. The [plan of the backend](../../docs/backend-launch.md)
adds about 0.8 GB in test for services that do not run yet, so about 4.1 GB stay free there. The restore
drill, on in test since #1009, takes 0.6 GB of it for some minutes every hour.

## Argo CD: test first

When Argo CD does not start after a change, Git cannot repair it, and nobody has proven the
[emergency access](../../docs/kube-access.md) to prod yet. So Argo CD does not change in both clusters at once:

- **The first pull request changes only test.** The limits, requests, probes and tokens are in
  `platform/addons/argocd/values-test.yaml`. Prod renders exactly what `main` renders. Six entries with `env: prod` in
  `platform/guardrails/reasons.yaml` and the seven old exemptions say so.
- **Prod changes in a pull request of its own**, after Kafka is healthy, or after the emergency access is proven. Never
  together with a store: if both failed, Git could revert neither. It moves that block to `values.yaml`, adds the second pods and
  removes those entries. Before it, Argo CD in test has run for a day without a restart, and has synced the merges of that day.
  The draft #1002 does not hold this step. The commit `6de1d4b57` has it ready, with the check PT009, its tests and the exemptions.

## The second part: the stores

A changed pod template restarts a store. Each store is an Argo CD Application of its own, and sync waves do
not order one Application after another, so one merge would restart all three at the same time. This
repository allows only squash merges, so the commits of one pull request cannot be merged one by one either.

So there are three pull requests for the stores, each on `main`. The first opens when the first part is live, and each next
one when the store before it is healthy. Until then the draft #1002 holds all three, only to run the drills.
Nobody merges it.

| Pull request | Its files, with its entries in `platform/guardrails/reasons.yaml` and its digest in `platform/versions.yaml` |
| --- | --- |
| 1. Kafka | `platform/addons/kafka`, `docs/kafka.md`, the drill `kafka-rollout`. Also the exporter that measures the links between the nodes (`platform/addons/observability`, `docs/observability.md`, its share in `scripts/platform_budget.py`), which restarts nothing that stores data |
| 2. Valkey | `platform/addons/valkey`, `docs/valkey.md`, the drill `valkey-rollout` |
| 3. PostgreSQL | `platform/addons/databases`, `docs/databases.md`, the drill `rollout` |

[Argo CD in prod](#argo-cd-test-first) is a fourth one, and does not run at the same time as any of these.

| Pull request | What restarts in prod | What clients notice |
| --- | --- | --- |
| 1. Kafka | The three brokers, one at a time, 60 seconds apart | Two of three copies are enough for a write. In the drill all brokers were new after 233 s, and writes stopped for at most 0.5 s, but for 4.9 s in [one later run](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/52415914166). A producer with the normal repeats had 0 failures in 48,978 writes; one that never repeats had 5 in 48,846. None was lost |
| 2. Valkey | The cache, its Sentinels and the history, each one pod at a time. The three sets restart side by side | In the drill all pods were new after 111 s. The cache changes its primary and took no write for 8 to 9 s; the history has no automatic failover and took none for 6 s. No confirmed key was lost |
| 3. PostgreSQL | Both standbys, then the primary; the two pooler pods one at a time | Open connections break once at the primary and once at each pooler pod. In the drill nobody could write for 6.5 s when a standby takes over first, and for 15.9 s when the primary restarts where it is, the default. So the chart now sets `primaryUpdateMethod: switchover`, and `switchoverDelay: 60`, so that an R2 that does not answer holds the writes back for 71 s in the drill and not for up to an hour ([the last WAL](../../docs/databases.md#when-r2-does-not-answer-meanwhile)). No confirmed row was lost. Afterwards look [where the primary is](../../docs/databases.md#where-the-primary-is) |

The drills ran on GitHub runners on 2026-12-28 ([Kafka and Valkey](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/52395782579),
[PostgreSQL](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/52388224528)): three nodes, from pods without the new limit
and spread to pods with them, while a client writes. They do not show R2, two pooler
pods, or the disks and the load of prod.

In test each store has one pod, so each is away for some seconds to a minute, and the cache starts empty.
**Never at the same time as a canary.** Wait until all is healthy before the next one.
**Way back:** revert the pull request. That restarts the same pods once more, in the same way.
**Not so for PostgreSQL:** revert only the limits, the spread and the probe. Never revert `primaryUpdateMethod: switchover` and
`switchoverDelay: 60`: the primary would restart in place under `stopDelay`, whose default is 1,800 s, and with an R2 that does not answer
nobody could write for up to 30 minutes.
