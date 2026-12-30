# Exceptions, one by one

Read from both clusters on 2026-12-29 (`main` with #995): 119 findings in test, 117 in prod. The
reasons in full are in `platform/guardrails/reasons.yaml`. The names are those of the audit page.

| | Test | Prod |
| --- | --- | --- |
| Findings | 119 | 117 |
| Fixed by the first pull request | 69 | 54 |
| Fixed by the four pull requests after it: the three stores, and Argo CD in prod (32) | 6 | 42 |
| **Stay with a reason (this list)** | **40** | **17** |
| Belong to user-service (below) | 4 | 4 |

## Prod: 17

| # | Object | Finding | Why it stays |
| --- | --- | --- | --- |
| 1 | `argo-rollouts/argo-rollouts` | no readiness probe | Upstream took it out (argoproj/argo-rollouts#4704); no Service sends requests to the pod |
| 2 | `argo-rollouts-api-gateway/argo-rollouts-api-gateway` | no readiness probe | As 1 |
| 3 | `argo-rollouts-crm/argo-rollouts-crm` | no readiness probe | As 1 |
| 4 | `argo-rollouts-user-service/argo-rollouts-user-service` | no readiness probe | As 1 |
| 5 | `cert-manager/cert-manager` | no readiness probe | v1.21.4 documents no such address; nothing sends requests to it |
| 6 | `cert-manager/cert-manager-cainjector` | no readiness probe | The chart has no value for a probe of this pod |
| 7 | `cert-manager/cert-manager-cainjector` | no liveness probe | As 6; the second pod takes over when the leader stops |
| 8 | `argocd/argocd-notifications-controller` | one replica | No leader election: two would send each message twice |
| 9 | `argocd/argocd-redis` | one replica | A cache that fills again; two need another chart with six more pods |
| 10 | `cluster-view/cluster-view` | one replica | Each pod has its own history and sessions in memory |
| 11 | `sealed-secrets/sealed-secrets-controller` | one replica | Upstream does not support two (bitnami/sealed-secrets#62) |
| 12 | `observability/vmsingle-metrics` | one replica | A store of one node with one local volume; two need the cluster version |
| 13 | `observability/kube-state-metrics` | one replica | Two report each object twice, and every sum doubles |
| 14 | `observability/perses` | one replica | Only a person with a port-forward uses it, and that goes to one pod |
| 15 | `edge/traefik` | token mounted | The chart 43.3.1 writes the value fixed; the pod needs the token |
| 16 | `logs/vector` | runs as root | The log files of a node belong to root |
| 17 | `logs/vector` | folder of the node | It reads the logs there, and writes only into its own folder |

GR007 asks more than the audit does, so four more entries have a reason and no finding on the page: one pod of
the StatefulSets `argocd-application-controller`, `victoria-logs` and `vmalertmanager-metrics`, and of
`replicator`, which is off.

Added after the audit, by the check itself: `logs/victoria-logs-reader` has one pod in prod. Only the owner and the
agents read through it, and the store behind it has one pod too.

## Test: 40

| # | Object | Finding | Why it stays |
| --- | --- | --- | --- |
| 1 to 4 | `argo-rollouts`, `argo-rollouts-api-gateway`, `argo-rollouts-crm`, `argo-rollouts-user-service` | no readiness probe | As prod 1 |
| 5 to 7 | `cert-manager`, `cert-manager-cainjector` (two) | no readiness probe, no liveness probe | As prod 5 to 7 |
| 8 | `edge/traefik` | token mounted | As prod 15 |
| 9, 10 | `logs/vector` | runs as root, folder of the node | As prod 16 and 17 |
| 11 to 40 | The 30 Deployments below | one replica | Test has one node. A second pod would be lost with the first one, and it takes memory of a small node |

The 30, by namespace:

- `argo-rollouts`, `argo-rollouts-api-gateway`, `argo-rollouts-crm`, `argo-rollouts-user-service`: one each (11 to 14)
- `argocd`: `argocd-applicationset-controller`, `argocd-notifications-controller`, `argocd-redis`, `argocd-repo-server` (15 to 18)
- `cert-manager`: `cert-manager`, `cert-manager-cainjector`, `cert-manager-webhook` (19 to 21)
- `cloudflared/cloudflared`, `cluster-view/cluster-view`, `edge/traefik`, `holding-page/holding-page` (22 to 25)
- `databases`: `barman-cloud`, `cnpg-controller-manager`, `pg-pooler` (26 to 28)
- `mail-test/mailpit`, `release-report/release-report`, `sealed-secrets/sealed-secrets-controller` (29 to 31)
- `observability`: `kube-state-metrics`, `metrics-view`, `perses`, `victoria-metrics-operator`, `vmagent-metrics`, `vmalert-metrics`, `vmsingle-metrics` (32 to 38)
- `status-page/status-page`, `uptime-page/uptime-page` (39, 40)

## user-service: 4 in each cluster

The chart is in [VilnaCRM-Org/user-service](https://github.com/VilnaCRM-Org/user-service), so the change belongs there.

| Object | Finding | Where | File in that repository | Proposal |
| --- | --- | --- | --- | --- |
| `user-service-worker-events` | no readiness probe | test, prod | `deploy/chart/values.yaml`, `workers.probes` | None. The worker has no port and no Service. It has a startup and a liveness probe on its heartbeat. A readiness probe with the same command makes a rollout wait for the first heartbeat; the startup probe does that already |
| `user-service-worker-outbox` | no readiness probe (two containers) | test, prod | the same | The same |
| `user-service-worker-outbox` | one replica | test, prod | `deploy/chart/values.yaml`, `workers.outbox.replicaCount` | Two in prod only when two relays cannot send the same message or mail twice; the owner of the service decides |
| `user-service-worker-events` | one replica | test | the same, `workers.events` | None: one node |
| `user-service-worker-events` | no topology spread | prod | `deploy/chart/values-prod.yaml`, `workers.events` | Add a spread over `kubernetes.io/hostname`, as the web pods have it |
