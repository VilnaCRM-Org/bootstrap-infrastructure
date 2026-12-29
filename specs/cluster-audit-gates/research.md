# Research: what the audit of the clusters says

Source: the audit of the cluster view (Radar 1.23.1) of test and prod, read on 2026-12-28, and the
rendered manifests of all add-ons at `21d8b1a0d`. No log, no Secret and no `kubectl` was used.

| Finding of the audit | Test | Prod | Cause |
| --- | --- | --- | --- |
| CPU limit missing | 37 | 32 | The add-ons set none on purpose |
| Memory limit, memory request, CPU request missing | 15 | 15 | Argo CD: its chart sets nothing |
| Readiness probe missing | 14 | 11 | Off by default in the chart, or never written |
| Liveness probe missing | 11 | 8 | The same |
| One replica | 31 | 15 | Test has one node. In prod nobody asked for two |
| PodDisruptionBudget missing | 0 | 3 | The operator, the backup plugin and the pooler of the databases |
| Topology spread missing | 0 | 13 | Only an anti-affinity was set |
| Token mounted by Kubernetes | 5 | 5 | Default of the charts |
| Runs as root, folder of the node | 2 | 0 | The log collector; the owner approved it |
| Service without pods | 1 | 0 | `pg-ro` in test, where PostgreSQL has no standby |
| **Total** | **116** | **102** | |

The audit counts a workload once for each class. Four findings in each cluster belong to the workers
of user-service, so to the chart of another repository.

## What was learned on the way

- **The limits rest on one look at rest, on 2026-12-28.** No history of the metrics was reachable, so there are no
  peaks. So after each merge somebody watches the throttled CPU periods and the memory against its limit
  for a day ([how](run-summary.md#after-the-merge)). CPU in millicores: Kafka 447, VictoriaMetrics 349, Sentinel 230, Valkey history 168,
  PostgreSQL 162, cluster view 153, everything else below 145.
- **The node `main-3` of prod uses 5 to 10 times more CPU for the same work** than the two others
  (Kafka, CoreDNS, Sentinel, Valkey, PostgreSQL). That looks like a slow or a shared host. It is not
  a matter of this change and needs a look of its own.
- **Argo CD used more than its share** of the memory plan: about 580 MB against 450 MB. The share is 950 MB now, enough for two pods
  of two of its parts in prod.
- The operator of VictoriaMetrics may read a PodDisruptionBudget here and not write one. So the
  budget of vmalert is an object of the add-on, and no right grows.
- Two vmalerts write every result twice. The documentation of VictoriaMetrics asks for
  `dedup.minScrapeInterval`, equal to the interval of the rules.
- The service library chart already asks for probes, requests, a memory limit, no token, two pods in
  prod, a budget and a spread. A CPU limit is optional there, and a worker needs no probe.
