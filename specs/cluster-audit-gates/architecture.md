# Architecture

## The check

`scripts/platform_workloads.py` reads the rendered objects of an add-on and names what each workload
lacks. `scripts/platform_guardrails.py` compares that with `workloads` in
`platform/guardrails/reasons.yaml`, as it does for RBAC. The job and the Make target stay the same.

- **A custom resource counts as its pods**, because the operator makes them later: `Cluster`,
  `Pooler`, `ObjectStore`, and the four kinds of VictoriaMetrics. What the operator always sets is
  not asked for. This list is knowledge about a version, so an update of an operator must look at it.
- **An unknown kind with a pod template is judged like a Deployment**, so a new kind cannot slip through.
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
| Kafka (second part) | 447m | 4 | Start of the JVM, copies to a broker that comes back |
| PostgreSQL (second part) | 162m | 4 | Parallel queries, vacuum |
| Valkey, Sentinel (second part) | 168m, 230m | 2 | One thread and the threads for TLS |
| pgbouncer (second part) | 21m for the pod | 1 | It has one thread |
| The rest | up to 153m | 500m to 2 | At least ten times the use |

**There were no peaks to look at.** After the merge watch `container_cpu_cfs_throttled_periods_total`
for a day. Way back for one container: raise or remove its limit and write the reason.

## Two pods in prod

| Now two | Why it works |
| --- | --- |
| Argo CD repo-server | No state |
| Argo CD ApplicationSet controller | Leader election, which the chart turns on with the second pod |
| cert-manager cainjector, VictoriaMetrics operator | Leader election |
| vmalert | Both run each rule; Alertmanager and the store drop the copy |
| Proxy of the log store, flags (both still off) | No state |

Why the others stay at one is in `platform/guardrails/reasons.yaml`. Three of them are a matter of memory:

| Add-on | Two pods request | Share | |
| --- | --- | --- | --- |
| Cluster view | 201 MB | 105 MB | Each pod also has its own history and sessions |
| Release report | 101 MB | 55 MB | |
| Argo CD, with requests that equal its use | about 960 MB | 450 MB | Two pods run now, but they request less than they use |

## The second part: the stores

A changed pod template restarts a store, so the stores have a pull request of their own, on top of
the first. It has three commits that can be merged one by one, in this order:

| Step | What restarts in prod | What clients notice |
| --- | --- | --- |
| 1. Kafka | The three brokers, one at a time, 60 seconds apart | Two of three copies are enough for a write. A producer sends some messages again: when a broker crashed in the E2E, 9 of 6000 failed and none was lost |
| 2. Valkey | The cache, its Sentinels and the history, each one pod at a time. The three sets restart side by side | The cache changes its primary: about 7 seconds without writes in the E2E, then a new connection. The history has no automatic failover: some seconds without it when its primary restarts |
| 3. PostgreSQL | Both standbys, then the primary; the two pooler pods one at a time | Open connections break once at the primary and once at each pooler pod; seconds without writes |

In test each store has one pod, so each is away for some seconds to a minute, and the cache starts empty.
**Never at the same time as a canary.** Wait until all is healthy before the next step.
**Way back:** revert the commit of the step. That restarts the same pods once more, in the same way.
