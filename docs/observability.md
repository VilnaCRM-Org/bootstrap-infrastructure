# Observability

`platform/addons/observability` stores the metrics that canaries and alerts are
judged by: VictoriaMetrics (one node), vmagent, vmalert and Alertmanager, all run by
the VictoriaMetrics operator, kube-state-metrics for container restarts, node-exporter for the
nodes, and Perses for dashboards.
`platform/addons/monitoring-crds` installs the two CRDs that service
charts use, ServiceMonitor and PrometheusRule. Stories: S9.1 (#468), S9.2 (#469), S36.11 (#693), S36.18 (#700) and S36.38 (#720); choice: ADR-13 in the [architecture](../specs/issue-307-k8s-native-platform/architecture.md).

Both add-ons are on in test, in prod and in the local end-to-end run.

| Setting | Test | Prod |
| --- | --- | --- |
| Retention | 3 days | 7 days |
| Volume | 2 GB | 10 GB |

## Where request metrics come from

The website is served by static-web-server 2.44.4. Its `/metrics` endpoint counts
requests, but it answers without authentication on the public port, so the website
keeps it off. Request metrics therefore come from Traefik v3.8.3.

- Traefik counts each request under a `service` label that it builds from the
  route and from the Kubernetes Service named in the `backendRef`
  (`loadService` in `pkg/provider/kubernetes/gateway/httproute.go`):
  `<route part>-svc-<namespace>-<service name>-<index>@kubernetesgateway`.
- Canary and stable are therefore told apart only when the HTTPRoute names two
  Services. The chart `vilna-service` renders one Service and one `backendRef`
  today, so Traefik would mix both versions. S7.4 adds the canary Service. The
  Gateway API plugin of Argo Rollouts needs the same: it changes the weights only of
  a rule that names both Services.
- A request that finds no ready pod is answered by Traefik itself. It is counted
  for the router and not for the service, so whole-site availability is measured on
  `traefik_router_requests_total`.
- The default buckets of Traefik (0.1, 0.3, 1.2 and 5 seconds) are too coarse for
  the p95 of a static site. The edge sets finer ones.

### What the edge add-on must set

The ServiceMonitor for Traefik exists as soon as `targets` names `edge`. The edge
add-on has to expose the metrics:

```yaml
traefik:
  metrics:
    prometheus:
      entryPoint: metrics
      addEntryPointsLabels: false
      addRoutersLabels: true
      addServicesLabels: true
      buckets: "0.005,0.01,0.025,0.05,0.1,0.25,0.5,1,2.5,5,10"
      service:
        enabled: true
  ports:
    metrics:
      port: 9100
      expose:
        default: false
```

Its NetworkPolicy for the Traefik pods needs this ingress rule:

```yaml
- from:
    - namespaceSelector:
        matchLabels:
          kubernetes.io/metadata.name: observability
      podSelector:
        matchLabels:
          app.kubernetes.io/name: vmagent
  ports:
    - protocol: TCP
      port: 9100
```

## Rules

Each entry of `services` gets these series, with `service="<name>"`:

| Series | Labels | Meaning |
| --- | --- | --- |
| `service:http_error_ratio:rate5m` | `revision`, `source` | Share of requests answered with 5xx |
| `service:http_server_request_duration_seconds:p95_5m` | `revision`, `source` | 95th percentile of the latency |
| `service:http_requests:rate5m` | `revision`, `source` | Requests per second; an analysis takes its minimum traffic from it |
| `service:http_errors:increase15m` | `revision`, `source` | Number of 5xx answers in 15 minutes |
| `service:container_restarts:increase15m` | `pod_template_hash` | Container restarts in 15 minutes |

`revision` is `all`, `stable` or `canary`. `all` counts at the router, so it includes
requests that found no ready pod. The other two count at the Kubernetes Service. A
canary is judged by its own restarts through the hash of its ReplicaSet.

`source` is `visitors` or `synthetic`. A load test sends its requests through its own
HTTPRoute `<name>-synthetic`, which has the same two Services and weights. Traefik
puts the name of the route into its labels, so the two are counted apart, and
successes of the load test cannot hide errors of visitors. Only the entry point `load`
counts as synthetic; the tunnel cannot reach it. The alerts look only at visitors.

With `shadow: true` for a service there are two more sources: `shadow` for tests of a new version through the route
`<name>-shadow`, and `qa-agent` for tests of the old one through `<name>-qa`. No alert and no canary analysis reads them,
so a test can neither break a release nor hide errors of visitors.

Without traffic the ratio and the latency have no value, and the number of requests and
of errors is 0. That 0 exists only while every Traefik target is up. When one is down,
or none is known, these series are absent, so an analysis can tell "no visitor saw an
error" from "nobody measured".

Two alerts per service watch the error budget of NFR-1 (99.5 percent):

| Alert | Fires when the 5xx ratio is above | Severity |
| --- | --- | --- |
| `ErrorBudgetBurnFast` | 7.2 percent over 1 hour and over 5 minutes | critical |
| `ErrorBudgetBurnSlow` | 3 percent over 6 hours and over 30 minutes | warning |

Both need at least 50 requests in the long window.

### Alerts of a service

They look only at visitors, and at the thresholds of `rules.traffic`. They succeed the alarms
that CloudFront and AWS WAF had (S36.11).

| Alert | Fires when | Severity |
| --- | --- | --- |
| `ServiceDown` | A Rollout wants pods and has none available for 2 minutes | critical |
| `ServerErrors` | More than 1 percent of the answers of 5 minutes are 5xx, and at least 5, for 1 minute. A pod of Traefik that was not measured for some minutes counts again about 5 minutes later | critical |
| `SlowResponses` | The p95 is above 0.25 seconds for 5 minutes, with at least 50 requests in each 5 minutes | warning |
| `TrafficFlood` | More than 1000 requests a minute for 5 minutes. A run of `measure_site.py` can cause it | warning |
| `TrafficDrop` | The last hour has less than a quarter of the quietest same hour of the days before. Two of those days must have data, and each at least 400 requests | warning |
| `ReplicasMissing` | Fewer pods are available than wanted for 15 minutes | warning |
| `ContainerRestarts` | 3 or more restarts in 15 minutes | warning |

`TrafficDrop` does not compare with the same hour a week ago, as S36.11 asks: the store keeps 7
days in prod and 3 in test, so that hour is already gone. It uses every day the store has.

`SlowResponses` uses 0.25 seconds and not the 0.2 of S36.11, because the histogram of Traefik has
the bounds 0.1 and 0.25. Between them the p95 is a guess: a site where 6 percent of the answers
take 0.11 seconds would show more than 0.2. For 0.2, add that bound in the edge first.

The owner accepted both, and that `ServerErrors` counts 5 minutes from 5 errors on, on 2026-12-24.

### Alerts of the platform

| Alert | Fires when | Severity |
| --- | --- | --- |
| `AppOutOfSync` | An Argo CD Application differs from Git for 15 minutes and no sync runs | warning |
| `AppSyncFailed` | The last sync of an Application failed and it is not Synced, for 5 minutes. After a revert it is Synced and the alert ends. A hook that fails in an app that is Synced shows only in Argo CD | critical |
| `AppUnhealthy` | An Application is Degraded, Missing or Unknown for 15 minutes | critical |
| `AppStuck` | A sync runs, or an Application is Progressing, for 2 hours | warning |
| `TunnelDown` | No connector has a connection to Cloudflare for 2 minutes | critical |
| `TunnelConnectorMissing` | Fewer connectors than `tunnel.connectors` are connected for 10 minutes | warning |
| `TunnelOriginErrors` | More than 5 percent of the requests of the tunnel, and at least 10, do not reach the edge | critical |
| `NodeMissing` | Fewer nodes than `nodes.count` report for 5 minutes | critical |
| `NodeCpuSteal` | Other machines of the host take more than 10 percent of the CPU for 15 minutes | warning |
| `NodeCpuStealBurst` | The same more than 30 percent over 2 minutes, for 1 minute. It can stall a store or a probe | warning |
| `NodeCpuMissing` | A node gets less than 85 percent of the time of its CPUs for 15 minutes: the host does not run our virtual CPUs and does not report it as steal. Compare with the other nodes, and write to the provider when only one is short for hours. A new pod of node-exporter and a missing scrape do not fire it | warning |
| `NodeMemoryLow`, `NodeDiskLow` | Less than 10 percent of the memory or 15 percent of the disk is free | critical |
| `NodeDiskGrow` | A disk is more than 70 percent full for 6 hours. Free room, or plan to [grow](runbooks/grow-rule.md) | warning |
| `NodeOomKill` | The kernel killed a process for memory in the last 15 minutes | warning |
| `CanaryNeedsAttention` | A Rollout is paused, aborted, invalid or failed for `rules.stuckCanaryMinutes` (15) | critical |

What to do when one about Argo CD fires. Nobody has kube credentials for the live clusters, so the
way is Git and the [status page](status-page.md) of test:

| Alert | Do |
| --- | --- |
| `AppSyncFailed` | Look at the last commit that changed the add-on or service. Revert it, or fix it with a new commit; both start a new sync. If a project was changed too, see [below](#after-a-merge-that-also-changes-a-project) |
| `AppOutOfSync` | Something changes the object in the cluster, or the sync never starts. Any commit on `main` starts one. When it stays, compare the fields that a controller writes with Git |
| `AppUnhealthy` | Look at the other alerts of the same time first (nodes, memory, metrics). When it began with a commit, revert that one |
| `AppStuck` | A release waits (see [`CanaryNeedsAttention`](#when-canaryneedsattention-fires)), or an object never becomes ready. Revert the commit it began with |

The first four need `argocd` in `targets`, and those of the tunnel need `cloudflared`. An alert
from inside the cluster is silent when the cluster is dead. For the website, the workflow
`Contabo Site Probe` looks from outside every 30 minutes and opens an issue.

### Alerts of a backend service

A backend service brings its own alerts. These two see a short stall, which those do not. They exist for each namespace in `workloads`.

| Alert | Fires when | Severity |
| --- | --- | --- |
| `PodsLoseReadiness` | Pods failed their readiness and came back, twice or more in 15 minutes. Pods that a release takes away do not count | warning |
| `RateLimitStoreFails` | user-service only: Valkey, the shared store of the rate limits and lockouts, did not answer once in 10 minutes. PostgreSQL takes its place, so sign-in goes on (ADR 0014 of user-service); a request gets a 503 only when both do not answer. The same metric aborts a canary | warning |

vmagent reads every 30 seconds, so a shorter loss can stay unseen. When one fires, look at the same minute at `NodeCpuStealBurst`, the flush time of the
disks (dashboard of the platform), the pods of Valkey and the log lines of the service.

### Alerts of the monitoring itself

| Alert | Fires when | Severity |
| --- | --- | --- |
| `NothingMeasured` | Nothing is stored for 5 minutes: vmagent or the store is down, or the disk of the store is full | critical |
| `MetricsSourceMissing` | Traefik, kube-state-metrics, Argo Rollouts or Argo CD is not scraped for 10 minutes | warning |
| `MetricsVolumeFilling` | The store uses 80 percent of the planned size of its volume | warning |
| `MetricsLost` | The queue of vmagent overflows, the store rejects its data, or vmalert drops data, for 10 minutes | critical |
| `MonitoringMemoryHigh` | VictoriaMetrics, vmagent or vmalert uses 80 percent of its memory limit. The other parts do not report theirs | warning |
| `RulesFail` | vmalert cannot evaluate a rule for 15 minutes | warning |
| `NotificationsFail` | Alertmanager cannot send, or vmalert cannot reach it, for 10 minutes | critical |
| `AlertsReachNobody` | No receiver is set | warning |

`rules.shadowTokens` holds the date of each token of the [shadow canary](shadow-canary.md). While it is not empty there
are two more alerts: `ShadowTokenAging` (older than 23 days, warning) and `ShadowTokenTooOld` (older than 30 days,
critical).

`local-path` does not enforce the size of a volume, and the alert about it only warns: it
stops nothing ([who sees it](#who-sees-an-alert)). What limits the store
is its retention and the number of its series. The kubelet of k3s evicts pods when less than
5 percent of the disk is free, whatever filled it, so `NodeDiskLow` fires before that.
Where `metrics.storageClass` puts the store on another volume, only `MetricsVolumeFilling` warns before it is full.
A pause step with a duration below 15 minutes does not fire `CanaryNeedsAttention`.
Alerts are also stored as the series `ALERTS`, so an analysis can read them.

While `NothingMeasured` fires, the alerts of the tunnel and the nodes are silent on purpose: they
could not tell a dead tunnel from a dead vmagent. Look at vmagent first, and at the website from
outside.

A counter of an exporter starts again as a new series when the pod of the exporter is replaced.
`increase` counts its first value as a rise, so an alert on such a counter uses
`increase_prometheus`, which does not. The series for the canary keeps `increase` on purpose: it
sees a restart before the first scrape, and a wrong value there stops a canary, not visitors.

vmalert sets the `namespace` label of every result to the namespace of its rule.
Consumers must select `namespace="observability"`: a service may bring its own
PrometheusRule, but it cannot produce that label.

`make test-platform-tenancy` runs the rules with `vmalert-tool` on the fixtures in
`tests/fixtures/platform/observability/`. The fixtures hold the label values as
Traefik v3.8.3 builds them, so an upgrade of Traefik must compare them again.

### Alerts that are built and off

Each needs a switch in the values, and `make test-platform-tenancy` tests all of them with
`tests/fixtures/platform/observability/options.yaml`.

| Alert | Switch | Fires when |
| --- | --- | --- |
| `FlagGuardrailBroken` | `flagGuardrails` | The query of a guardrail returns something. It also [stops the flag](alert-bridge.md#a-broken-guardrail-stops-a-flag) |
| `AlertBridgeDown`, `AlertBridgeFails`, `RestoreDrillFailed`, `RestoreDrillMissing` | `alertmanager.issues` | See [Alert bridge](alert-bridge.md) |
| `ProbeFailing` | `probes.enabled` | A public address gives no good answer for 2 minutes. See [Probes](#probes) |
| `RequestsGrow` | `capacity.enabled` | All pods together request more than 60 percent of the memory or 70 percent of the CPUs that are left when a node is lost, for 7 days. See [Capacity](#capacity) |

### Probes

`probes.enabled` starts the blackbox exporter (S9.8). It asks each address of `probes.targets` once a minute **from the cluster
through the internet**: DNS, Cloudflare, the tunnel and the edge. A good answer has the status 200, a valid certificate and the text
in `contains`, so an error page with status 200 fails.

- The story asks for k6. The admission policies refuse a CronJob, and one small process that runs all the time needs 16 MiB, so
  this is the blackbox exporter. k6 stays the tool for load.
- **It cannot see that its own cluster is dead.** For this somebody outside must ask: `Contabo Site Probe` does every 30 minutes,
  and the [uptime page](uptime-page.md) asks prod each minute, but from the test cluster at the same provider. A monitor at
  another provider needs an account of the owner.
- Its requests count as visitors, one a minute for each address. That is far below what the
  [analysis of a canary](vilna-service-chart.md#visitors-are-judged-on-their-own) needs to judge visitors.

### Capacity

`capacity.enabled` puts the [grow rule](runbooks/grow-rule.md) on live numbers (S38.11): the dashboard `Capacity` and `RequestsGrow`.
How long each disk takes to flush is measured without it, on the dashboard of the platform. A flush that takes long is what makes
etcd slow; the fsync times of etcd itself are only on the node, where nothing may read them.

**It cannot be switched on today.** kube-state-metrics must list the pods of every namespace for it, which needs a ClusterRole,
and the project `addon-observability` allows none on purpose. The specs of pods are not secret here, but the right goes further
than any other of this add-on, so it is an owner decision. Until then `platform_budget.py check` holds the same limits on every
pull request, for all that is in Git.

### A new metric

vmagent keeps only the series that the keep list of a ServiceMonitor names, so an alert on any
other metric is silent for ever. `scripts/platform_observability.py lint`, a part of
`make test-platform-tenancy`, fails when a rule or a dashboard asks for a metric that nothing
collects. Add the metric to the keep list of its ServiceMonitor. The parts of the monitoring
have no keep list; a metric of theirs goes into `OWN_METRICS` of the script, after you have
seen it on the `/metrics` page of the pinned version. A metric of a service, which its own chart collects, goes into `SERVICE_METRICS`. The check cannot tell whether a name in a
keep list exists upstream.

The same command fails when a service that Argo CD deploys to an environment (`deploy` of its
file in `platform/tenancy/tenants`) is not in `services` or `workloads` there, and so has no dashboard.

### When `CanaryNeedsAttention` fires

Look at the Rollout and its newest AnalysisRun:

| State | Meaning | Do |
| --- | --- | --- |
| Aborted, the measured errors are its own | The version is bad. Visitors have the old one | Release a fix, 20 minutes after the abort or later |
| Aborted, and another bad canary ran less than 20 minutes before its start | The abort can be wrong: the errors of the other one were [still counted](vilna-service-chart.md#the-next-version-after-a-bad-one) | Release again, after the 20 minutes |
| Paused | Metrics or load are missing, so nobody knows if the version is good | Bring them back (`MetricsSourceMissing`), then release again. Promote by hand only after a check of your own |

### Kafka and Valkey

`messaging` in the values lists the StatefulSets of [Kafka](kafka.md) and
[Valkey](valkey.md) that must run: `namespace`, `name`, `replicas` and `minReady`, the number
that a write needs. It names both in test and prod. An entry adds three
alerts:

| Alert | Fires when | Severity |
| --- | --- | --- |
| `MessagingUnavailable` | Fewer than `minReady` pods are ready for 1 minute | critical |
| `MessagingPodNotReady` | Fewer than `replicas` pods are ready for 10 minutes | warning |
| `MessagingPodRestarts` | A pod restarted more than 3 times in an hour | warning |

kube-state-metrics needs a Role in the namespace of each entry. Add it to
`platform/rbac/observability.yaml` in the same change. For prod the entries are:

```yaml
messaging:
  - {namespace: kafka, name: kafka, replicas: 3, minReady: 2}
  - {namespace: valkey, name: valkey, replicas: 2, minReady: 1}
  - {namespace: valkey, name: valkey-sentinel, replicas: 3, minReady: 2}
  - {namespace: valkey, name: valkey-history, replicas: 2, minReady: 1}
```

### Metrics of Kafka

The target `{namespace: kafka, ports: [9308, 9115]}` (`kafka-test` in test) reads the
[exporter](kafka.md#alerts) of the add-on kafka and the connection probe beside it, once for
each broker of `messaging`, and adds these alerts. vmagent needs the Role `observability-scrape`
there, which also belongs into `platform/rbac/observability.yaml`. With `waiting: true` a target
brings the Role and the way for vmagent only, no scrape and no alert: that is how test stays
quiet until the passwords are sealed.

| Alert | Fires when | Severity |
| --- | --- | --- |
| `KafkaUnderReplicatedPartitions` | A partition has too few replicas in sync for 10 minutes | warning |
| `KafkaBrokerMissing` | The cluster knows fewer brokers than `replicas` for 10 minutes. Not in test, which has one | warning |
| `KafkaBrokerSlow` | A TLS connection to a broker takes more than 0.25 s and 3 times as long as to the fastest one, over 10 minutes, for 15 minutes. Not in test | warning |
| `KafkaConsumerLagGrowing` | A group waits on more than 1000 messages of a topic, more than 30 minutes before, for 15 minutes | warning |
| `MetricsSourceMissing`, job `kafka-exporter` | No topic is measured, or no connection is timed (`source: connection`), for 15 minutes | warning |

### Metrics of Valkey

The target `{namespace: valkey, ports: [9121]}` (`valkey-test` in test) reads the
[exporter](valkey.md#metrics) of the add-on valkey, once for each pod of `valkey` and `valkey-history` in
`messaging`, and adds these alerts. vmagent needs the Role `observability-scrape` there, which also belongs into
`platform/rbac/observability.yaml`. `waiting: true` works as for Kafka.

| Alert | Fires when | Severity |
| --- | --- | --- |
| `ValkeyNearlyFull` | A store uses more than 80% of its `maxmemory` for 5 minutes. When it is full, it refuses every write | warning |
| `ValkeyReplicaMissing` | The replica of a store is gone or does not follow for 10 minutes. Not in test, which has no replica | warning |
| `ValkeySlow` | The answer of one pod takes more than 0.25 s and 3 times as long as that of the fastest pod of its store, for 15 minutes. Not in test | warning |
| `ValkeyPersistenceBroken` | A snapshot or a write of the append file failed, for 15 minutes | warning |
| `MetricsSourceMissing`, job `valkey-exporter` | A pod is not measured for 20 minutes | warning |

### What an agent asks

Radar MCP reads metrics (`discover_metrics`, then `query_prometheus`) and no log line. The
labels `namespace` and `container` of a counted record read as `exported_namespace` and
`exported_container`, because the scrape of the collector sets its own.

| Question | Query |
| --- | --- |
| Which broker answers slowly? | `probe_duration_seconds{job="kafka-exporter"}` by `broker` |
| Which partition lacks a replica? | `kafka_topic_partition_under_replicated_partition > 0` |
| Who leads which partition? | `kafka_topic_partition_leader` |
| Which group falls behind? | `sum by (consumergroup, topic) (kafka_consumergroup_lag_sum)`, members in `kafka_consumergroup_members` |
| Which pod of Valkey answers slowly? | `redis_exporter_last_scrape_duration_seconds` by `store_pod` |
| Which command takes the time? | `topk(5, rate(redis_commands_duration_seconds_total[5m]) / rate(redis_commands_total[5m]))` |
| Are clients refused or keys evicted? | `increase(redis_rejected_connections_total[1h])`, `increase(redis_evicted_keys_total[1h])` |
| How old is the data of a replica? | `redis_master_last_io_seconds_ago` |
| What do Kafka and Valkey warn about? | `sum by (exported_namespace, level, event, reason, component, node) (increase(safe_log_records_total[1h]))` |

`safe_log_records_total` comes from the collector of the add-on logs, so it is there in test and
prod even while the exporters are off. It counts the [safe records](edge-and-logs.md) of
`kafka`, `kafka-test`, `valkey` and `valkey-test`; their words come from closed lists, never
from the text of a line, and a label that a record lacks is `none`. A series with no new record
stays for an hour.

### Certificates

The group `certificates` and the ServiceMonitor of cert-manager exist only while `targets` has
the namespace `cert-manager`: `local` and test, prod follows. It needs no switch of its own.
They watch the certificates of the stores, which cert-manager issues. The public certificates are
those of Cloudflare, which renews them itself.

| Alert | Fires when |
| --- | --- |
| `CertificateExpiresSoon` (critical) | A certificate ends in less than 14 days. Let's Encrypt certificates renew 30 days before their end, so the renewal has then failed for two weeks |
| `CertificateNotReady` | A certificate is not ready for 1 hour |
| `MetricsSourceMissing` with `job="cert-manager"` | Nobody would be told about the two others |

What to do: [A failed certificate](runbooks/failed-certificate.md).

### Metrics of the pods

kube-state-metrics gives the platform rules one metric, the restarts of containers. A backend
service brings its own alerts, and they need more. Its namespace in `workloads` adds
`kube_pod_owner`, `kube_pod_status_ready` and `kube_deployment_status_replicas_available`,
and gives the four metrics the labels `namespace`, `pod` and `container` of the service
instead of those of the exporter. The `exported_` labels stay.

- `workloads` has only user-service: `user-service-test` in test, `user-service` in prod ([Backend launch](backend-launch.md)).
- The labels are changed in the VMAgent, not in the ServiceMonitor: the operator v0.76.0 drops
  a rule there that writes the label of `enforcedNamespaceLabel`, without an error.
- The rules match only series of the exporter in `observability`. A service cannot write such
  a series, because the policy `vilna-tenancy-metrics`
  ([Admission policies](admission-policies.md)) refuses `metricRelabelings`. Without the
  policy an action such as `labelmap` could set the label `namespace`.
- A namespace is in `services` or in `workloads`, never in both: the platform rules use the
  labels as they were. The render fails otherwise.

## Who sees an alert

**In test: the [status page](status-page.md).** It lists the pending and firing alerts of
vmalert, one request each minute, behind the GitHub login. It needs no secret. `alert.readers`
in `values-test.yaml` admits the page to vmalert on port 8080. The page cannot send anything
but fixed GET requests. The port also has `/flags`, `/metrics` and `/-/reload`, which only reads
the same rule files again; vmalert has no route that changes a rule and no secret in its flags.
Somebody has to open the page.

**In test and prod also a message in Slack** ([below](#slack)).

Where Alertmanager has the receiver `none` (the local cluster), which has no target, nobody gets a message. This does not
affect the analysis of a canary, which reads the store. While it is so, the alert
`AlertsReachNobody` fires all the time. Setting `alertmanager.receiver` to nothing or
to another name fails the render.

Everything works without Slack: a canary is aborted or paused by the controller, and the
release workflow sees a waiting canary from outside. Only nobody gets a message.

### Turn on a receiver

Slack is on in test and prod, everything else is prepared and off. Three are possible, together or alone:

- **GitHub issues** (`alertmanager.issues.enabled: true`): see [Alert bridge](alert-bridge.md).
- **Slack** (`alertmanager.receiver: slack` and `alertmanager.slack.channel`): one message for
  each group of alerts, again after 12 hours, and one when it is resolved.
- **Heartbeat** (`alertmanager.heartbeat.enabled: true`): the alert `Heartbeat` fires all the
  time and goes to a monitor outside the cluster about every 2 minutes. That monitor raises the
  alarm when it stops, for example because the cluster is dead (S36.23).

Each needs an address, which is a secret. Alertmanager reads it from the key `url` of the Secret
`alertmanager-slack` or `alertmanager-heartbeat` in `observability`. Never put an address in a
values file or into `configRawYaml`: Git is public.

#### Slack

The messages go to `#platform-events`, for test and prod alike. The add-on `alert-receiver` carries the sealed address, one
for each cluster. Steps 1 to 6 are done for both, and `testAlert` is off.
To test a receiver again, set it to `true` as in step 5 and take it out as in step 6. That changes only a rule and
restarts no pod, so the age of the Alertmanager pod says nothing. If the message does not arrive in 10 minutes, check in
this order:

1. The Application `observability` is `Synced` to the commit with `testAlert: true`.
2. The store answers the query `ALERTS{alertname="TestAlert"}` with `alertstate="firing"`. No answer means that vmalert
   has not read or cannot evaluate the rule: look at the alert `RulesFail` and the pod of vmalert.
3. The alert `NotificationsFail` does not fire. If it does, vmalert does not reach Alertmanager or Slack refuses the message.

**What restarts:** only the pod of Alertmanager, once, at step 5. Rules are read again without a restart, so step 6 restarts
nothing. While the pod starts, no message goes out, not even about a canary that waits. So start step 5 when no canary runs.

1. **Owner:** open <https://api.slack.com/apps> and create one app for each cluster, named `VilnaCRM test` and
   `VilnaCRM prod`. Turn on "Incoming Webhooks" and add one webhook for `#platform-events`. The name of the app is the only
   sign of the environment in a message, and the webhook alone decides the channel: Slack ignores the one in our values.
   Two apps also mean that one webhook can be revoked without the other.
2. **Owner:** seal the webhook. `sealing-test.crt` is the public certificate of the cluster
   ([how to get it](platform-tree.md#switch-on-order), owner step 3). Paste the webhook, then press Ctrl-D twice and not
   Enter, so it is in no file and in no shell history:

   ```bash
   kubeseal --raw --scope strict --cert sealing-test.crt --namespace observability --name alertmanager-slack --from-file=/dev/stdin
   ```

   For prod:

   ```bash
   kubeseal --raw --scope strict --cert sealing-prod.crt --namespace observability --name alertmanager-slack --from-file=/dev/stdin
   ```

   The output starts with `Ag` and is no secret. Give only this to whoever writes the pull request, never the webhook.
3. First pull request: in `platform/addons/alert-receiver/values-<env>.yaml` set `enabled: true` and `slack.encryptedUrl`,
   with the new digest in `platform/versions.yaml`. The render refuses a value that is not the output of `kubeseal`. In
   `docs/registers/secret-rotation.json` give `observability/alertmanager-slack` its class and date.
4. Check that the Application `alert-receiver` lists the SealedSecret `alertmanager-slack` and is Synced and Healthy. Healthy alone
   is not enough: an Application without objects is Healthy too. A value of the wrong cluster or name does not unseal, and
   the Application is Degraded.
5. Second pull request, **only after step 4**, because the new pod does not start without the Secret. In
   `platform/addons/observability/values-<env>.yaml`, with the new digest:

   ```yaml
   alertmanager:
     receiver: slack
     testAlert: true
     slack:
       channel: "#platform-events"
   ```

   The render then opens HTTPS to public addresses in the NetworkPolicy of Alertmanager. A NetworkPolicy knows no host
   names, so this is every public address.
6. `TestAlert` arrives a few minutes after the sync, and `AlertsReachNobody` ends. Take `testAlert` out again, and the message
   that it is resolved arrives too, about 5 minutes later. If `TestAlert` does not arrive in 10 minutes, look at the pod
   `vmalertmanager-metrics-0` in `observability`. An old age means that it was not replaced. `Pending` with the event
   `FailedMount` means that the Secret is missing.

**What a message holds:** the status and the name of the alert, and for each alert its severity and its `summary`. No other
label and no address of the cluster. A service writes the `summary` of its own rules, so any text in it reaches Slack: never
put a secret or personal data there.

**The way back:** `receiver: none` stops the messages. It does not help a new pod that waits for a missing Secret: that pod
starts only when the Secret exists. Leave `alert-receiver` on. When the webhook has leaked, revoke it in
the settings of the app first, then repeat steps 1 to 3 and restart nothing: Alertmanager reads the file again.

**Why an add-on of its own.** The project `addon-observability` reaches the namespaces of the website, where Traefik can read
Secrets, so check ED009 refuses it the kind SealedSecret. The project of `alert-receiver` has this one kind, and the checks
admit one object of it: `alertmanager-slack` in `observability` (PT015, PT019).

#### Heartbeat

It needs a monitor outside the cluster, which is not chosen yet. Then add its Secret `alertmanager-heartbeat` to `alert-receiver`
and to `ADDON_FOREIGN_OBJECTS` and `SEALED_OPAQUE` in `scripts/platform_tree.py`, a change with a security review. Let the
monitor wait 10 minutes. `AlertsReachNobody` stops with Slack or with `alertmanager.issues.enabled`.

## No data is never success

A query without traffic returns nothing, not 0, and an analysis must treat that as
inconclusive. The fixtures prove it for counters that do not move, for missing series
and for a canary without a ready pod. A quiet site can stay below the minimum traffic for as long as a
canary runs, so something has to send requests:
the synthetic load of S9.9 does, in test and prod, while a canary is in progress
([Synthetic load](vilna-service-chart.md#synthetic-load-s99)), and in test all the time where the
service asks for it. It is off by default. Where
it is off, a canary of a quiet site pauses.

## Access

- **Kubernetes API.** The upstream operator chart grants every verb on every Secret
  and ClusterRoleBinding of the cluster, so its RBAC is off. The operator and
  vmagent have Roles only in `observability` and in the namespaces of `watch`
  (operator) and `targets` (vmagent), and
  the operator reads Secrets only in `observability`. PT015 pins every rule in
  `platform/rbac/observability.yaml`, so a new entry in either list changes that file too.
- **ServiceMonitors.** vmagent sets the `namespace` label to the namespace of the
  ServiceMonitor, not of the target, so a service cannot report under another name. The policy `vilna-tenancy-metrics`
  closes the one gap of this, a `metricRelabelings` with `labelmap`. vmagent reaches the store, which has no login,
  so the policy also refuses `relabelings`, `params`, `proxyUrl`, a foreign `namespaceSelector`, an `interval` under 15 s
  and every path but `/metrics` and `/metrics/app`. vmagent follows redirects by default, so a program that was broken into
  could answer a scrape with the address of another endpoint, for example the snapshots of the store. So the policy
  requires `followRedirects: false` in each endpoint; the library chart sets it from 0.13.0 on.
  The one for Traefik is in `observability`, because PT015 allows an add-on only RBAC
  in another namespace. A `namespace` label of the target becomes
  `exported_namespace`.
- **Network.** The store has no authentication; its NetworkPolicy is the only access
  control. It admits vmagent, vmalert, the dashboards, `metrics-view` and the Argo Rollouts controller, on port 8428. The
  controller's own NetworkPolicy needs the matching egress rule. vmalert admits vmagent and
  the pods of `alert.readers` on port 8080, which are the status page in test and nobody in
  prod, and `metrics-view`, the proxy through which the [cluster view](kube-access.md#metrics-in-the-view) reads the
  store and the alerts. Its answers hold labels and expressions, no secret. The dashboards admit nobody and
  reach only the store. node-exporter admits only vmagent. Nothing is exposed
  outside the cluster. To query by hand, run `wget` inside the pod
  `vmsingle-metrics`.

- **Nodes.** node-exporter has no access to the host: no host network, no host path, no
  capability. It reads what the kernel shows every container in `/proc`, and the disk through an
  empty volume that lies on it. The namespace stays at the Pod Security level `restricted`.

## Dashboards

Perses shows three kinds of dashboards from `platform/addons/observability/dashboards`: the
platform, the edge, and one for each entry of `services` and of `workloads`. They are on in test and in
prod. Git is the only place to change one: Perses refuses every write, and its data is an empty
volume. There is no dashboard for databases, Kafka or cost yet.

No address leads to Perses, and its NetworkPolicy admits nobody. With kube credentials:

```bash
kubectl -n observability port-forward deployment/perses 8080:8080
```

**Before anybody else may reach it, it needs a login of its own.** Perses v0.55.1 has the route
`/proxy/unsaved/`, which ignores the list of allowed paths of a datasource. It does keep to the
allowed host, so a visitor could read every path of the store and also delete its data.

## Memory

| Pod | Request, test | Limit, test | Request, prod | Limit, prod |
| --- | --- | --- | --- | --- |
| Operator, two pods in prod | 64 MiB | 256 MiB | 128 MiB | 512 MiB |
| VictoriaMetrics | 192 MiB | 384 MiB | 256 MiB | 512 MiB |
| vmagent and its sidecar, two pods in prod | 112 MiB | 256 MiB | 224 MiB | 512 MiB |
| vmalert and its sidecar, two pods in prod | 48 MiB | 192 MiB | 96 MiB | 384 MiB |
| Alertmanager and its sidecar | 48 MiB | 160 MiB | 48 MiB | 160 MiB |
| kube-state-metrics | 32 MiB | 96 MiB | 32 MiB | 96 MiB |
| node-exporter, each node | 16 MiB | 64 MiB | 16 MiB | 64 MiB |
| Perses | 64 MiB | 256 MiB | 64 MiB | 256 MiB |
| metrics-view (vmauth), two pods in prod | 16 MiB | 64 MiB | 32 MiB | 128 MiB |
| blackbox exporter, off | (16 MiB) | (64 MiB) | (16 MiB) | (64 MiB) |
| Total, three nodes in prod | 592 MiB | 1728 MiB | 928 MiB | 2752 MiB |

The exporters run in the namespaces of their stores and count against the shares of `kafka` and
`valkey`, in test and prod alike, only while `exporter.enabled` is on:

| Pod | Request | Limit |
| --- | --- | --- |
| `kafka-exporter`: exporter and connection probe | 24 + 10 MiB | 64 + 64 MiB |
| `valkey-exporter` | 16 MiB | 64 MiB |

The counter of the log records adds a few series to the collector and no pod.

`scripts/platform_budget.py check`, a part of `make test-platform-tenancy`, adds up what all
add-ons and the quotas of the tenants request (S4.9). It fails, and names the add-on, when one
requests more than its share of the plan, when an add-on brings pods of a kind that it cannot
count, such as a CronJob, or when the sum is above 60 percent of the memory or 70
percent of the CPUs of the nodes that are left with one node down. On 2026-12-29:

| Cluster | Judged with | Memory requests | Memory if every limit is reached | CPU requests |
| --- | --- | --- | --- | --- |
| Test | its one node, 24 GB | 9.4 GB (39 percent) | 20.8 GB | 3.3 (42 percent) |
| Prod | 2 of 3 nodes, 48 GB | 16.6 GB (35 percent) | 34.0 GB | 6.4 (40 percent) |

These are the values in Git, not a measurement. Argo CD requests in test what it was measured to use on 2026-12-29,
0.69 GB. In prod it requests nothing yet, so its whole share of 0.95 GB counts, and no limit of its CPU or memory exists there. k3s and the system count
with estimates of their memory only: 2.35 GB for test and 1.03 GB for each node of prod. A few add-ons request more
than the plan gave them, first of all Argo Rollouts with 268 MB instead of 70 MB. The check allows
what is set now, and the comment at `SHARES` in the script names each of them.

## Enable

Do test first. When the [edge](edge.md#enable) is on and synced, one pull request for the
environment is enough:

1. Set `observability: {enabled: true}` in the add-on `namespaces`.
2. Set `enabled: true` in `monitoring-crds` and in `observability`.
3. Add `{namespace: argo-rollouts, ports: [8090]}` to `targets`, and
   `{namespace: edge, ports: [9100]}`. An analysis needs the edge;
   `CanaryNeedsAttention` needs Argo Rollouts. The controller of the CRM is a target of its own,
   `argo-rollouts-crm`, with its own alert, and so is the one
   of each backend service. `{namespace: argocd, ports: [8082]}` and
   `{namespace: cloudflared, ports: [2000]}` bring the alerts of Argo CD and of the tunnel. Each
   also changes `platform/rbac/observability.yaml` when it is not in it for the environment; the
   Role for Argo CD is in the add-on `argocd` (`metricsReader`). Test and prod have
   all of them. When a service chart ships a ServiceMonitor, add its namespace to `watch` and to
   `victoria-metrics-operator.watchNamespaces`, and to `targets`. A namespace must
   exist before it is named. The project `addon-observability`
   and `ADDON_EXTRA_NAMESPACES` list the allowed ones.
4. Turn on the synthetic load, in the edge and for the tenant
   ([Before it is enabled](vilna-service-chart.md#before-it-is-enabled)).

A new service needs an entry in `services` and, for its namespace, an entry in
`ADDON_EXTRA_NAMESPACES`, in the project and in `platform/rbac/observability.yaml`.

Nothing orders the Applications of one commit. Without its namespace or the CRDs the sync of
`observability` fails, which is intended: the operator looks for the CRDs only when it
starts. Argo CD retries five times within 155 seconds. It looks for a new commit every 2 to 3
minutes, for each Application apart, so in rare cases `namespaces` or `monitoring-crds` comes
after the last retry. Then `observability` stays failed until the next commit on `main`, of
any content, starts a new sync. The tenant catalog needs such a commit before the first
release anyway (`deploy.test: true`). Before that release, make sure that a commit followed.

Check that the pods run, and that the query `up` returns 1 for every target. Both need kube
credentials, which nobody has for the live clusters yet ([Edge](edge.md#enable)). Without
them the first proof is the canary of the second release: when metrics or load are missing,
it pauses. The first release has no canary, so it proves nothing here.

### After a merge that also changes a project

A new kind or namespace of an add-on needs its AppProject, which the Application `root` syncs.
Nothing orders it before the add-on. When the add-on comes first, Argo CD refuses the sync, tries
five times and then waits for the next commit. So check after such a merge that `root` and each
changed add-on are Synced at the merged commit. If one is not, any later commit on `main` starts
it again. The website keeps running meanwhile, because a refused sync changes nothing.

The [status page](status-page.md) shows this for test. In prod nobody can see it yet: there is no
status page, nobody has kube credentials, and the alerts that would tell are part of the add-on
that waits. So always follow such a merge with another commit on `main`, 15 minutes later or more,
when `root` has synced the projects. Any merge that is due anyway will do.

Go back in two pull requests:

1. Revert the whole merge, then put back `platform/projects` and the new namespaces in
   `ADDON_EXTRA_NAMESPACES` of `scripts/platform_tree.py`. The tests, the `Makefile` and the
   scripts must go back with the add-ons, or the checks fail.
2. Wait until Argo CD has removed the objects: the status page shows it for test. For prod, wait a
   day after the first merge and make sure that another commit followed it. Then revert
   `platform/projects` and `ADDON_EXTRA_NAMESPACES`. Waiting longer does no harm.

In one step the project may lose a namespace while objects are left in it, and Argo CD can then
not remove them.

Turning the add-on off leaves the volume and the CRDs in place.

## Limits

- One node and one local volume. When the store does not answer, a measurement is an
  error and the canary is **aborted**. When the store answers but has no data, because
  a source is not scraped, the canary is inconclusive and pauses.
- The image of the configuration sidecar is pinned by digest in `values.yaml` but
  not in `platform/versions.yaml`: rule PV004 refuses its tag
  (`config-reloader-v0.76.0`). A unit test ties it to the operator version, and
  Renovate does not update it.
- The CRDs of the operator chart accept any field under `spec`, so neither
  kubeconform nor the API server finds a misspelled one. The operator does: it sets
  `status.updateStatus: failed` and changes nothing. Before a change, validate
  every `VM` object against `config/crd/overlay/crd.yaml` of the operator
  release, which has the full schema.
- After a restart of vmagent and of Argo CD at once, `AppOutOfSync` needs its 15 minutes again.
- The memory of a node is that of the whole host in `/proc`. On k3d all nodes show the same.
- Rule PV020 does not see the images of custom resources; a unit test compares them
  with the pins.

## Upgrade

Replace the archive in `charts/` and compare its sha256 with the digest that GitHub
shows for the release asset. Then set the version and the annotation in `Chart.yaml`,
the images in `values.yaml` and the pins. Compare each image digest on Docker Hub
with the one on quay.io. Read the operator changelog for new controllers: each one
that is not used belongs in `controller.disableReconcileFor`, or the operator does
not start without access to its kind.
