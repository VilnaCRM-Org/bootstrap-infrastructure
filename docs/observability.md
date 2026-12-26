# Observability

`platform/addons/observability` stores the metrics that canaries and alerts are
judged by: VictoriaMetrics (one node), vmagent, vmalert and Alertmanager, all run by
the VictoriaMetrics operator, and kube-state-metrics for container restarts.
`platform/addons/monitoring-crds` installs the two CRDs that service
charts use, ServiceMonitor and PrometheusRule. Stories: S9.1 (#468) and S9.2 (#469); choice: ADR-13
in the [architecture](../specs/issue-307-k8s-native-platform/architecture.md).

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

Both need at least 50 requests in the long window. Four more alerts watch the canaries and
the store itself:

| Alert | Fires when | Severity |
| --- | --- | --- |
| `CanaryNeedsAttention` | A Rollout is paused, aborted, invalid or failed for `rules.stuckCanaryMinutes` (15) | critical |
| `MetricsSourceMissing` | Traefik, kube-state-metrics or Argo Rollouts is not scraped for 10 minutes | warning |
| `MetricsVolumeFilling` | The store uses 80 percent of the planned size of its volume | warning |
| `MetricsDiskLow` | The disk below the volume has less than 15 percent free | critical |

`rules.shadowTokens` holds the date of each token of the [shadow canary](shadow-canary.md). While it is not empty there
are two more alerts: `ShadowTokenAging` (older than 23 days, warning) and `ShadowTokenTooOld` (older than 30 days,
critical).

`local-path` does not enforce the size of a volume, and the last two alerts only warn: they
stop nothing, and [nobody receives them yet](#who-sees-an-alert). What limits the store
is its retention and the number of its series. The kubelet of k3s evicts pods when less than
5 percent of the disk is free, whatever filled it, so `MetricsDiskLow` fires before that.
A pause step with a duration below 15 minutes does not fire `CanaryNeedsAttention`.
Alerts are also stored as the series `ALERTS`, so an analysis can read them.

vmalert sets the `namespace` label of every result to the namespace of its rule.
Consumers must select `namespace="observability"`: a service may bring its own
PrometheusRule, but it cannot produce that label.

`make test-platform-tenancy` runs the rules with `vmalert-tool` on the fixtures in
`tests/fixtures/platform/observability/`. The fixtures hold the label values as
Traefik v3.8.3 builds them, so an upgrade of Traefik must compare them again.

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
that a write needs. It is empty everywhere, because both add-ons are off. An entry adds three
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

### Certificates

The group `certificates` and the ServiceMonitor of cert-manager exist only while `targets` has
the namespace `cert-manager` (now only `local`). It needs no switch of its own.

| Alert | Fires when |
| --- | --- |
| `CertificateExpiresSoon` (critical) | A certificate ends in less than 14 days. Let's Encrypt certificates renew 30 days before their end, so the renewal has then failed for two weeks |
| `CertificateNotReady` | A certificate is not ready for 1 hour |
| `MetricsSourceMissing` with `job="cert-manager"` | Nobody would be told about the two others |

### Metrics of the pods

kube-state-metrics gives the platform rules one metric, the restarts of containers. A backend
service brings its own alerts, and they need more. Its namespace in `workloads` adds
`kube_pod_owner`, `kube_pod_status_ready` and `kube_deployment_status_replicas_available`,
and gives the four metrics the labels `namespace`, `pod` and `container` of the service
instead of those of the exporter. The `exported_` labels stay.

- `workloads` is empty in every environment ([Backend launch](backend-launch.md)).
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

**Nobody gets a message.** Alertmanager has the receiver `none`, which has no target. This does not affect the
analysis of a canary, which reads the store. While it is so, the alert
`AlertsReachNobody` fires all the time. Setting `alertmanager.receiver` to nothing or
to another name fails the render.

No target works without a secret: the address of a webhook or a mail password is one.
Sealed Secrets, which brings it into the cluster, is there but still off
([Switch-on order](platform-tree.md#switch-on-order)).

Everything works without Slack: a canary is aborted or paused by the controller, and the
release workflow sees a waiting canary from outside. Only nobody gets a message.

Owner step, before prod is turned on ([Switching on prod](prod-switch-on.md)): choose the Slack
channel (ADR-30) and create an incoming webhook for it. Sealed Secrets must be on first
(step 1 there); it may already unseal in `observability`. Do not put the address in a values file and not in
`configRawYaml`, which is readable in Git. The follow-up change, with its own review:

1. A SealedSecret in the namespace `observability` with the address. The owner makes it like
   the [token of the zone](platform-tree.md#switch-on-order), with this namespace and with
   `--name alertmanager-slack`.
2. The kind SealedSecret in the `namespaceResourceWhitelist` of
   `platform/projects/addon-observability.yaml`.
3. The receiver in Alertmanager, which reads the address from the Secret as a file
   (`api_url_file`), and `alertmanager.receiver` with its name.
4. In the NetworkPolicy `alertmanager`, egress to TCP 443 outside the private address
   ranges. DNS is already allowed. NetworkPolicy knows no host names, so this opens
   HTTPS to every public address.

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
  and every path but `/metrics` and `/metrics/app`. **One way stays open:** vmagent follows redirects, so a program that
  was broken into can answer a scrape with the address of another endpoint, for example the snapshots of the store. The
  answer does not reach that program. It must be closed [before the metrics of a service are on](backend-launch.md#switch-on-the-metrics).
  The one for Traefik is in `observability`, because PT015 allows an add-on only RBAC
  in another namespace. A `namespace` label of the target becomes
  `exported_namespace`.
- **Network.** The store has no authentication; its NetworkPolicy is the only access
  control. It admits vmagent, vmalert and the Argo Rollouts controller, on port 8428. The
  controller's own NetworkPolicy needs the matching egress rule. vmalert admits vmagent and
  the pods of `alert.readers` on port 8080, which are the status page in test and nobody in
  prod. Its answers hold labels and expressions, no secret. Nothing is exposed
  outside the cluster. To query by hand, run `wget` inside the pod
  `vmsingle-metrics`.

## Memory

| Pod | Request, test | Limit, test | Request, prod | Limit, prod |
| --- | --- | --- | --- | --- |
| Operator | 64 MiB | 256 MiB | 64 MiB | 256 MiB |
| VictoriaMetrics | 192 MiB | 384 MiB | 256 MiB | 512 MiB |
| vmagent and its sidecar | 80 MiB | 256 MiB | 80 MiB | 256 MiB |
| vmalert and its sidecar | 64 MiB | 192 MiB | 64 MiB | 192 MiB |
| Alertmanager and its sidecar | 48 MiB | 160 MiB | 48 MiB | 160 MiB |
| kube-state-metrics | 32 MiB | 96 MiB | 32 MiB | 96 MiB |
| Total | 480 MiB | 1344 MiB | 544 MiB | 1472 MiB |

The architecture plans about 3.0 GB for all platform components of the main
cluster. These numbers are estimates until the add-on has run.

The one node of the test cluster has 24 GB. With this add-on, its add-ons request 788 MiB
together and may use 2432 MiB; Argo CD sets neither and is planned with 0.45 GB. The quota of
`website-test` adds at most 1 GiB. With 2.35 GB for k3s and the system this stays below
7 GB, even when every limit is reached and Argo CD uses what is planned.

## Enable

Do test first. When the [edge](edge.md#enable) is on and synced, one pull request for the
environment is enough:

1. Set `observability: {enabled: true}` in the add-on `namespaces`.
2. Set `enabled: true` in `monitoring-crds` and in `observability`.
3. Add `{namespace: argo-rollouts, ports: [8090]}` to `targets`, and
   `{namespace: edge, ports: [9100]}`. An analysis needs the edge;
   `CanaryNeedsAttention` needs Argo Rollouts. The controller of the CRM is a target of its own,
   `argo-rollouts-crm`, with its own alert, and so is the one of each backend service. Both also change
   `platform/rbac/observability.yaml` when they are not in it for the environment. Test and
   prod have both. When a
   service chart ships a ServiceMonitor, add its namespace to `watch` and to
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
- Rule PV020 does not see the images of custom resources; a unit test compares them
  with the pins.

## Upgrade

Replace the archive in `charts/` and compare its sha256 with the digest that GitHub
shows for the release asset. Then set the version and the annotation in `Chart.yaml`,
the images in `values.yaml` and the pins. Compare each image digest on Docker Hub
with the one on quay.io. Read the operator changelog for new controllers: each one
that is not used belongs in `controller.disableReconcileFor`, or the operator does
not start without access to its kind.
