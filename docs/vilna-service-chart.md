# vilna-service library chart

`charts/vilna-service` is a Helm library chart. It holds the Kubernetes objects
that every VilnaCRM service needs, so each service chart stays thin. A service
chart only supplies values and one include line. The library renders these
objects, in this order: ServiceAccount, ConfigMap (only when `config` is not
empty), Service, Gateway API `HTTPRoute` (only when `httpRoute.enabled`), Argo
Rollouts `Rollout`, HorizontalPodAutoscaler (only when `autoscaling.enabled`)
and PodDisruptionBudget. With `runtimeConfig.enabled` the Rollout also gets a
`runtime-config` init container. Later stories add more components. The chart
version is 0.15.0: 0.2.0 added `priorityClassName` (S38.5), 0.3.0 added
`runtimeConfig` and `httpRoute` (S7.8), 0.4.0 added `egress`,
`platformObjects` and `peerDiscovery` (S7.3), 0.5.0 added `configFiles` (S7.14),
0.6.0 added weighted canary traffic, canary analysis, a ServiceMonitor and a
PrometheusRule (S7.4), 0.7.0 added the synthetic load (S9.9), 0.8.0 added
absolute limits for a canary and `canary.fastRollbackMinutes`, 0.9.0 added `kafka` (S7.6), 0.9.1 sends the egress
class `databases` to the namespace `databases` in test too, and 0.12.0 adds, all off by
default, the egress classes `mail` and `logs` ([Backend launch](backend-launch.md#the-mail-catcher)),
`contentSmoke` (S36.2, S36.4), the shadow canary (S37.7), a migration Job, workers and a
flags ConfigMap (S7.5) and the route registration (S7.7). 0.13.0 sets
`followRedirects: false` in the ServiceMonitor. 0.14.0 gives each hook Job
[a new name per release](#names-of-the-hook-jobs). 0.15.0 adds the
[gateway check](gateway-check.md), off by default. A published version never
changes.

The library has no cloud, cluster or registry dependency. Everything here runs
locally.

## The `vilna-service:` values key

A service chart sets all library values under one top-level key,
`vilna-service`. Helm names a dependency's values subtree after the dependency.
This gives three guarantees:

- Helm validates that subtree against `charts/vilna-service/values.schema.json`
  on every `template`, `lint`, `install` and `helm unittest` run. A wrong value
  fails before any object is rendered.
- Helm merges the library `values.yaml` defaults into the subtree. The service
  only sets what differs.
- Helm adds `global`. The schema allows it, so the schema stays strict
  everywhere else.

The root and every object key below it use `additionalProperties: false`,
including each probe, `lifecycle.preStop`, `canary`, `resources`, each
`canary.steps` item, `runtimeConfig`, `httpRoute` and every route rule, match,
parent reference and header modifier. The maps `commonLabels`,
`serviceAccount.annotations`, `config` and `runtimeConfig.env` constrain their
keys and values instead, and `global` is free-form. A
typo such as `replica` fails and names the key.

### `priorityClassName`

Optional and absent by default (the pod then has priority 0). The schema allows
only `vilna-prod`, `vilna-batch` and `vilna-test`; `vilna-platform` and the
`system-*` classes are rejected. When set, the value is rendered into the pod
template of the Rollout. A test namespace admits only `vilna-test` pods
(`deny-other-priority`), so a test deploy must set it. The chart has no
environment input, so the schema cannot tie the class to the env: use
`vilna-test` in test values, and `vilna-prod` (services) or `vilna-batch`
(Jobs) in prod values. Admission enforces this in one direction only: a test
namespace rejects every class except `vilna-test`, but the prod quota
(`deny-platform-priority`) rejects only the platform and `system-*` classes,
so a prod release that sets `vilna-test` is admitted and runs at the lowest
priority. Review prod values for it. See
[platform-tenancy.md](platform-tenancy.md#scheduling-priority-s385). This
field was added in library version `0.2.0`; a consumer's `dependencies` entry
must name the current library version.

## Schema contract

| Key | Type | Required | Rule |
| --- | --- | --- | --- |
| `name` | string | yes | `^[a-z]([-a-z0-9]{0,61}[a-z0-9])?$` |
| `image` | object | yes | No other keys allowed. |
| `image.repository` | string | yes | Registry path with no tag, for example `ghcr.io/vilnacrm-org/website`. |
| `image.digest` | string | yes | `^sha256:[0-9a-f]{64}$` |
| `image.tag` | string | no | `^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$` |
| `commonLabels` | object | no | Keys are qualified names: an optional lower-case DNS-1123 subdomain prefix (dot-separated segments of at most 63 characters, at most 253 in total) and `/`, then a name of at most 63 characters. Values are valid label values (at most 63 characters). |
| `serviceAccount` | object | no | `create` is a boolean (default `true`). `annotations` is a map of strings; its keys follow the same qualified-name rule as `commonLabels` keys, and the identity-binding keys `eks.amazonaws.com/role-arn`, `iam.gke.io/gcp-service-account` and any key starting with `azure.workload.identity/` are rejected (case-sensitive). |
| `global` | object | no | Injected by Helm. |
| `replicas` | integer | yes | 1 to 10. Default `2`. The test profile sets `1`. |
| `revisionHistoryLimit` | integer | yes | 1 to 10. Default `3`. Not used with `canary.fastRollbackMinutes`. |
| `ports` | array | yes | 1 to 8 items. Default is one TCP port `http` on `8080`. A list replaces the default. See [Ports and metrics](#ports-and-metrics). |
| `ports[].name` | string | yes | Up to 15 characters, `^[a-z](-?[a-z0-9])*$`. |
| `ports[].port` | integer | yes | 1 to 65535. The Service port. |
| `ports[].containerPort` | integer | no | 1024 to 65535. Defaults to `port`. |
| `ports[].protocol` | string | no | `TCP` (default) or `UDP`. |
| `metrics` | object | yes | `enabled`, `name` and `port` are required once set; defaults `true`, `metrics`, `9090`. `name` follows the port-name pattern; `port` is 1024 to 65535. |
| `probes` | object | yes | `startup`, `readiness` and `liveness` are all required. See [Probes](#probes). |
| `lifecycle` | object | yes | `preStop` is required. |
| `lifecycle.preStop.seconds` | integer | yes | 1 to 120. Default `10`. Native `sleep` action. |
| `lifecycle.preStop.exec.command` | array of strings | no | 1 to 32 non-empty strings. When set, `preStop` runs this command and not `sleep`. It must finish within `preStop.seconds`; the kubelet does not enforce that. |
| `drainSeconds` | integer | yes | 0 to 300. Default `20`. Time the service needs to finish in-flight work after SIGTERM. |
| `terminationGracePeriodSeconds` | integer | yes | 1 to 600. Default `45`. Rule VS08. |
| `canary` | object | yes | `maxSurge` and `steps` are required. |
| `canary.maxSurge` | integer | yes | 1 to 10. Default `1`. There is no `maxUnavailable` key; the chart fixes it at `0`. |
| `canary.fastRollbackMinutes` | integer | yes | 0 to 60. Default `0`; keep it there, see [Going back to an older version](#going-back-to-an-older-version). Rule VS34. |
| `canary.steps` | array | yes | 1 to 20 items. Each item has exactly one key: `setWeight` (0 to 100), `pause` (`{duration}`, `^[1-9][0-9]{0,4}(s\|m\|h)$`; an empty `pause` waits for manual promotion) or `analysis`. Default: `setWeight 20`, pause 60s, `setWeight 60`, pause 60s. A list replaces the default. |
| `canary.trafficRouting.enabled` | boolean | yes | Default `false`. Weighted requests; see [Canary traffic and analysis](#canary-traffic-and-analysis-s74). Rules VS22 and VS23. |
| `canary.analysis` | object | no | Background analysis, rendered only when set. |
| `canary.shadow.enabled` | boolean | yes | Default `false`. See [Shadow canary](#shadow-canary-s377). Rules VS43 to VS47. |
| `canary.shadow.route` | string | with `enabled` | Only `static`. No default, so that nobody gets a route by mistake. |
| `canary.shadow.host` | string | no | The public host that is verified. Default: the first of `httpRoute.hostnames`. |
| `canary.shadow.verify` | object | with `enabled` | `repository` (`owner/name`, no default) and `deadlineMinutes` (default 20). |
| `canary.shadow.smoke` | object | with `enabled` | `paths` (default `/`), `content` (a text that every answer holds, no default), `headers` (exact values that every answer has) and `digestHeader` (optional: a header in which the service answers with `VILNA_IMAGE_DIGEST`). |
| `canary.steps[].analysis` | object | no | Analysis step. Same shape as `canary.analysis`. |
| analysis shape | object | no | `templates` is required: 1 to 8 items of `{templateName}` (DNS-1123 label). `args` is optional: up to 16 items of `{name, value}`, with `name` `^[A-Za-z0-9_-]{1,63}$` and a string `value`. |
| `analysis.enabled` | boolean | yes | Default `false`. The AnalysisTemplates `error-rate`, `latency-p95` and `restarts`. Rules VS24 to VS26. |
| `analysis.minRequestRate` | number | with `enabled` | More than 0. Requests per second that stable and canary must each have. No default. |
| `analysis.prometheusAddress` | string | yes | `http://` address without a path. Default: the store of the add-on `observability`. |
| `analysis.maxErrorRatio` | number | yes | More than 0, at most 0.1. Default `0.005`. |
| `analysis.errorRatioCap` | number | yes | More than 0, at most 0.1, and at least `maxErrorRatio` (VS35). Default `0.02`. No canary may have more, however bad stable is. |
| `analysis.maxLatencyFactor` | number | yes | 1 to 5. Default `1.5`. |
| `analysis.latencyFloorSeconds` | number | yes | 0 to 1. Default `0.05`. |
| `analysis.latencyCapSeconds` | number | yes | More than 0, at most 10, and at least `maxLatencyFactor` times `latencyFloorSeconds` (VS35). Default `1`. No canary may be slower at p95, however slow stable is. |
| `analysis.maxVisitorErrors` | integer | yes | 0 to 10. Default `1`. Only with `syntheticLoad`. |
| `syntheticLoad.enabled` | boolean | yes | Default `false`. See [Synthetic load](#synthetic-load-s99). Rules VS28 to VS33. |
| `syntheticLoad.continuous` | boolean | yes | Default `false`. The same load every hour, in a `-test` namespace only. |
| `syntheticLoad.host`, `.paths` | string, array | `paths` | The host is one of `httpRoute.hostnames` (default: the first). 1 to 20 paths, none under `/api` or `/graphql`. Default `/`. |
| `syntheticLoad.maxRequestsPerSecond` | integer | yes | 1 to 20. Default `10`. The render fails when the analysis needs more. |
| `syntheticLoad.maxDurationMinutes` | integer | yes | 10 to 120. Default `60`. |
| `syntheticLoad.target`, `.gateway` | string, object | yes | The Service and the Gateway (`name`, `namespace`) that only the load can reach. Default `http://traefik-load.edge.svc.cluster.local:8001` and Gateway `edge-load` in `edge`. Rule VS33. |
| `syntheticLoad.image`, `.resources` | | yes | k6 1.8.3 by digest, 64 MiB requested and at most 128 MiB. |
| `contentSmoke.enabled` | boolean | yes | Default `false`. See [Content smoke](#content-smoke-s362-s364). Rules VS36 and VS37. |
| `contentSmoke.marker` | string | yes | Text that every page of `syntheticLoad.paths` holds: 3 to 100 of `A-Za-z0-9 ._-`. |
| `contentSmoke.headers` | list | yes | Lower-case names of headers that every page has. Default `[]`. |
| `contentSmoke.requests` | integer | yes | 20 to 500. Default `100`. |
| `metrics.path` | string | yes | Default `/metrics`, used by the ServiceMonitor. |
| `metrics.serviceMonitor.enabled` | boolean | yes | Default `false`. Rule VS27. |
| `prometheusRule` | object | yes | `enabled` (default `false`) and `rules`, 1 to 50 alerts with `alert`, `expr` and optional `for`, `labels`, `annotations`. Recording rules are refused. |
| `topologySpread` | object | yes | `whenUnsatisfiable` is required. |
| `topologySpread.whenUnsatisfiable` | string | yes | `DoNotSchedule` (default) or `ScheduleAnyway`. |
| `autoscaling` | object | yes | `enabled`, `maxReplicas` and `targetCPUUtilizationPercentage` are required. |
| `autoscaling.enabled` | boolean | yes | Default `false`. See [HPA and replicas](#hpa-and-replicas). |
| `autoscaling.maxReplicas` | integer | yes | 2 to 20. Default `4`. Rule VS09. |
| `autoscaling.targetCPUUtilizationPercentage` | integer | yes | 10 to 95. Default `70`. |
| `resources` | object | yes | `requests` and `limits` are required. |
| `resources.requests` | object | yes | `cpu` and `memory` are required. Default `100m` and `128Mi`. |
| `resources.limits` | object | yes | `memory` is required (a container always has a memory limit); `cpu` is optional. Default memory `256Mi`, no CPU limit. |
| `egress` | object | yes | `classes` (unique, each one of `observability`, `flags`, `kafka`, `valkey`, `valkey-history`, `databases`, `mail`, `logs`, `gateway-control`) and `external` (boolean). Default none. See [Network isolation](#network-isolation-s73). |
| `platformObjects` | object | yes | Off-by-default chart-owned Namespace, ResourceQuota, LimitRange and NetworkPolicies: `enabled`, `env` (`prod` or `test`), `ingress.from` (`edge` or `api-gateway`), `ingress.scrape`, `nodeCidrs`, `quota`, `limitRange`. |
| `migration` | object | yes | Off. `phase` is `expand` or `contract`, `command`, `removes`, `codeNeeds`, `envFromSecrets`, `egress`, `resources`. See [Migrations](#migrations). Rules VS53 to VS56. |
| `workers` | array | yes | Default empty, at most 20. `name`, `command`, `replicas`, `resources` are required; `maxReplicas`, `egress`, `envFromSecrets`, `terminationGracePeriodSeconds` are optional. See [Workers](#workers). Rules VS50 to VS52. |
| `flagsConfigMap` | object | yes | Off. `flags` becomes the file `flags.yaml`. See [Flags in a ConfigMap](#flags-in-a-configmap). |
| `routeRegister` | object | yes | Off. `image`, `command`, `gatewayUrl`, `audience`, `routes`, `resources`. See [Route registration](#route-registration-s77). Rules VS57 to VS60 and VS62. |
| `gatewayCheck` | object | yes | Off, test only. `host`, `origin`, `gatewayUrl`, `mailCatcherUrl`, `resources`. See [Gateway check](gateway-check.md). Rules VS61 and VS63 to VS66. |
| `peerDiscovery` | object | yes | `enabled` (default `false`). Renders a namespaced read-only Role on EndpointSlices and mounts the pod token. |
| `kafka` | object | yes | Default `enabled: false`. See [Topics, users and ACLs in Kafka](#topics-users-and-acls-in-kafka-s76). Rules VS36 to VS42. |
| `kafka.image` | object | yes | `repository` and `digest` of the add-on Kafka. The admission policy admits only this one. |
| `kafka.topicPrefixes`, `.legacyTopics` | arrays | yes | Beginnings of the topic names (empty: the name without `-service` and a dot), and topics that have no version in their name. |
| `kafka.topics[]` | array | yes | `name`, `partitions` (1 to 99) and `config`, a map of strings with the allowed topic settings. |
| `kafka.users[]` | array | yes | `name`, `producerByteRate` and `consumerByteRate` in bytes per second and broker. |
| `kafka.acls[]` | array | yes | `user`, `type` (`topic`, `group`, `transactional-id`, `cluster`), `name`, `pattern` (`literal` or `prefixed`) and `operations`. |
| `kafka.grants` | array | yes | Only for a check before a release, see below. |
| `kafka.sealedUsers.platform`, `.service` | objects | yes | Output of `kubeseal`, one key per user, for the namespace of Kafka and for that of the service. |
| `config` | object | no | Up to 100 keys. Keys match `^[A-Za-z_][A-Za-z0-9_]{0,127}$`. Values are strings of at most 4096 characters; a YAML number such as `WORKERS: 4` is rejected, so quote it. Default empty. |
| `configFiles` | array | yes | Default `[]`. Up to 16 entries `{key, mountPath}`, no other field. `key` follows the `config` key pattern and must be a key of `config` (VS18). `mountPath` follows the `runtimeConfig.mountPath` pattern: absolute, no `..` or `.` segment, and not under `/tmp`, `/bin`, `/boot`, `/dev`, `/etc`, `/lib`, `/lib64`, `/proc`, `/root`, `/run`, `/sbin`, `/sys`, `/usr` or `/var`. See [Config files](#config-files-s714). |
| `runtimeConfig` | object | yes | `enabled`, `command`, `env`, `mountPath`, `sizeLimit` and `resources` are required once set (all defaulted). See [Web services](#web-services-runtime-config-and-httproute). |
| `runtimeConfig.enabled` | boolean | yes | Default `false`. |
| `runtimeConfig.command` | array of strings | yes | Up to 32 non-empty strings. At least 1 when `enabled` (schema `if`/`then`). Default empty. |
| `runtimeConfig.env` | object | yes | Up to 50 keys matching `^[A-Z_][A-Z0-9_]{0,127}$`; the key `RUNTIME_CONFIG_TARGET_DIR` is rejected because the chart sets it. String values of at most 4096 characters. Default empty. |
| `runtimeConfig.mountPath` | string | yes | Absolute path of at most 256 characters, `^(/[A-Za-z0-9_~-][A-Za-z0-9._~-]*)+$` (no `/`, no `..`, no trailing `/`), and not `/tmp`, `/bin`, `/boot`, `/dev`, `/etc`, `/lib`, `/lib64`, `/proc`, `/root`, `/run`, `/sbin`, `/sys`, `/usr` or `/var`, or under one of them: the `emptyDir` would hide those image files. Pick a dedicated empty directory. Default `/srv/runtime-config`. |
| `runtimeConfig.sizeLimit` | string | yes | Memory quantity. Default `64Mi`. |
| `runtimeConfig.resources` | object | yes | Same shape as `resources`. Default requests `50m` and `64Mi`, memory limit `128Mi`. |
| `httpRoute` | object | yes | `enabled`, `parentRefs`, `hostnames` and `rules` are required once set (all defaulted). |
| `httpRoute.enabled` | boolean | yes | Default `false`. |
| `httpRoute.parentRefs` | array | yes | Up to 4 items, at least 1 when `enabled`. Each is `{name, namespace, sectionName}`: `name` (required) and `namespace` are DNS-1123 labels; `sectionName` is a DNS-1123 subdomain. The kind is always `Gateway`. |
| `httpRoute.hostnames` | array | yes | Up to 16 unique items, at least 1 when `enabled`. Lower-case RFC 1123 hostnames with an optional leading `*.`, at most 253 characters, no port, and not an IPv4 literal (Gateway API forbids IP hostnames). |
| `httpRoute.rules` | array | yes | Up to 16 items, at least 1 when `enabled`. |
| `httpRoute.rules[].port` | string | yes | A `ports[].name` with protocol TCP. Rule VS10. |
| `httpRoute.rules[].matches` | array | no | Up to 8 items of `{path: {type, value}}`. `type` is `PathPrefix` or `Exact`; `value` is an absolute path of at most 1024 characters with the probe-path pattern (no `..`, `//`, `?`, `#`, `%` or `:`). Empty means one `PathPrefix /` match. |
| `httpRoute.rules[].requestHeaders`, `.responseHeaders` | object | no | Header modifier: `set` and `add` are up to 16 `{name, value}` items, `remove` up to 16 names. Names are HTTP tokens, ``^[A-Za-z0-9!#$%&'*+\-.^_`\|~]+$`` (at most 256 characters); values are 1 to 4096 characters with no CR, LF or NUL. Rule VS11. |

CPU quantities match `^([1-9][0-9]{0,5}m|[1-9][0-9]{0,2}(\.[0-9]{1,3})?|0\.[0-9]{1,3})$`.
Memory quantities match `^[1-9][0-9]{0,5}(Ki|Mi|Gi)$`.

The exact patterns live in `values.schema.json`. A key that a template uses must
exist in the schema.

`commonLabels` cannot override the standard labels
(`app.kubernetes.io/name`, `app.kubernetes.io/instance`,
`app.kubernetes.io/managed-by`, `app.kubernetes.io/part-of` and
`helm.sh/chart`): a `commonLabels` entry with one of those keys is ignored.
The keys `rollouts-pod-template-hash` and `pod-template-hash` are owned by the
Rollout controller and flow into the pod labels, so the schema rejects them.

A null `serviceAccount` means the defaults. The ServiceAccount name, namespace
and the name and instance label values render as quoted strings, so a name such
as `true` stays a string. The `helm.sh/chart` label is `<chart>-<version>` with
`+` replaced by `_`, cut to 63 characters, with every trailing `-`, `.` or `_`
removed.

## Coalescing notes

Helm merges the library defaults into the `vilna-service:` subtree before it
validates. Three rules follow:

- Maps merge key by key. A service that sets `probes.readiness.path` keeps the
  other default readiness keys.
- Lists replace. A service that sets `ports` or `canary.steps` supplies the
  whole list. Set the full list, not only the changed item.
- `null` removes a default map entry. Every defaulted key the templates read is
  `required` in the schema, so removing one fails with `missing property`: for
  example `replicas: null`, `resources: null`, `resources.limits: null`,
  `lifecycle.preStop: null`, `topologySpread.whenUnsatisfiable: null` and
  `probes.liveness: null`. A null `serviceAccount` still means the defaults.

The library only supports the `vilna-service:` key. `vilna-service.all` fails
in two cases, because the schema alone cannot catch a renamed dependency and
neither can `--skip-schema-validation`:

- The consumer does not load this library as a subchart named
  `vilna-service`, because its dependency has an `alias` or the library copy
  was renamed. The error is `the dependency must not use an alias or a rename`.
  The guard checks `.Subcharts`, where Helm lists the library under its alias or
  new name. The check runs first, so a stray top-level `vilna-service:` key
  cannot hide unvalidated values under the alias. Other dependencies of the
  consumer may still use an alias.
- The `vilna-service` subtree is missing: `values must be set under the
  "vilna-service" key`.

LC010 keeps the alias guard under test (see [Run the checks](#run-the-checks)).

The ConfigMap keys, `whenUnsatisfiable` and the other values the templates
write are quoted, so a value with a newline cannot add YAML keys.

`lifecycle.preStop` is flat on purpose. A consumer `exec` merges with the
default `seconds`, so the budget rule in VS08 still has one number to read.

## Rendered objects

Every object has `metadata.name: <name>`, the release namespace and the
standard labels. Every selector is exactly the selector labels (`name`,
`instance`), a subset of the pod template labels. The pod template labels
include `commonLabels`; the selectors do not. The pod template labels omit
`helm.sh/chart`, because the chart version changes on every library release and
a changed pod label would restart every service through a canary. The object
metadata keeps `helm.sh/chart`. Helm sorts documents by kind, so
tests select them by kind, not by position.

| Object | Notes |
| --- | --- |
| ServiceAccount | As in S7.1. |
| ConfigMap | Only when `config` is not empty. Each value is quoted. The pod gets `envFrom` the ConfigMap and a `checksum/config` annotation, so a config change rolls the pods. |
| Service | `ClusterIP`. One port per `ports[]` entry, then the metrics port when `metrics.enabled`. `targetPort` is the port name. |
| Rollout | `argoproj.io/v1alpha1`, canary strategy. The image is `<repository>@<digest>`; `image.tag` is informational and is not rendered. |
| HTTPRoute | `gateway.networking.k8s.io/v1`, only when `httpRoute.enabled`. See [Web services](#web-services-runtime-config-and-httproute). |
| HorizontalPodAutoscaler | `autoscaling/v2`, only when `autoscaling.enabled`. |
| PodDisruptionBudget | `policy/v1`, always. |
| Service `<name>-canary` | Only with `canary.trafficRouting.enabled`. |
| HTTPRoutes `<name>-shadow` and `<name>-qa`, ConfigMap `<name>-smoke`, AnalysisTemplate `shadow-verify` | Only with `canary.shadow.enabled`. |
| AnalysisTemplate `error-rate`, `latency-p95`, `restarts` | Only with `analysis.enabled`. Their names do not contain the service name, because a namespace holds one service. |
| HTTPRoute `<name>-synthetic`, ConfigMap `<name>-load`, AnalysisTemplate `synthetic-load` | Only with `syntheticLoad.enabled`. |
| CronJob `<name>-load` | Only with `syntheticLoad.continuous`. |
| Job `<name>-migrate-<hash>` | Only with `migration.enabled`. Hook `PreSync` of Argo CD, see [Names of the hook Jobs](#names-of-the-hook-jobs). |
| Deployment, HorizontalPodAutoscaler and PodDisruptionBudget `<name>-<worker>` | For each entry of `workers`. The budget only when the worker may have 2 or more pods. |
| ConfigMap `<name>-flags` | Only with `flagsConfigMap.enabled`. |
| ConfigMap `<name>-routes`, AnalysisTemplate `route-register` | Only with `routeRegister.enabled`. |
| ConfigMap `<name>-gateway-check`, Job `<name>-gateway-check-<hash>` | Only with `gatewayCheck.enabled`. Hook `PostSync` of Argo CD. |
| ServiceMonitor, PrometheusRule | `monitoring.coreos.com/v1`, only with `metrics.serviceMonitor.enabled` and `prometheusRule.enabled`. |

The pod meets the admission baseline: digest-pinned image, resource requests,
non-root user, read-only root filesystem (with an `emptyDir` on `/tmp`), no
privilege escalation, all capabilities dropped, `RuntimeDefault` seccomp, no
service links, and `automountServiceAccountToken: false`. The Rollout sets
`serviceAccountName` only when `serviceAccount.create` is true.

### Ports and metrics

`ports[]` entries become Service ports and container ports. The container port
is `containerPort`, or `port` when `containerPort` is not set. It must be at
least 1024, because the container is non-root and has no capabilities, so a
service that exposes port 80 sets `port: 80` and `containerPort: 8080`. When
`metrics.enabled` is true, the library adds one more TCP port named
`metrics.name` on `metrics.port`. A ServiceMonitor reads `metrics.path` there. With
`canary.trafficRouting` it matches the stable and the canary Service. Outside a canary
both select the same pods, so a sum must pick one value of the label `service`.

### Probes

The chart renders `startupProbe`, `readinessProbe` and `livenessProbe` as an
HTTP GET on a named TCP port of this container. Defaults:

| Probe | Path | Port | Period | Timeout | Failure threshold | Success threshold |
| --- | --- | --- | --- | --- | --- | --- |
| startup | `/healthz/live` | `http` | 5s | 2s | 30 | none |
| readiness | `/healthz/ready` | `http` | 5s | 2s | 3 | 1 |
| liveness | `/healthz/live` | `http` | 10s | 2s | 3 | none |

`initialDelaySeconds` (0 to 600) is optional on each probe and
`successThreshold` (1 to 10) on readiness.

A probe references a downstream service when the kubelet would send it
anywhere other than this pod, or would run a command that can. The chart
rejects each of these forms:

| Form | Example | Rejected by |
| --- | --- | --- |
| Host field | `host: user-service` | Schema: no `host` property. |
| Absolute URL as path | `path: http://user-service:8080/healthz` | Schema: the path must start with `/`. |
| Scheme-relative path | `path: //user-service/healthz` | Schema: no empty segment. |
| Path escape or query | `/healthz/../proxy`, `/healthz?deps=all` | Schema: no segment that starts with `.`, and no `?`, `#`, `%` or `:`. |
| Command probe | `exec: {command: [curl, http://user-service/health]}` | Schema: no `exec` property. |
| Socket or gRPC probe | `tcpSocket: {host: postgres, port: 5432}`, `grpc: ...` | Schema: no `tcpSocket` or `grpc` property. |
| Headers | `httpHeaders: [{name: Host, value: user-service}]` | Schema: no `httpHeaders` property. |
| Foreign or numeric port | `port: db`, `port: 5432` | VS07 for a name not in `ports`; schema type for a number. |
| Probe removed | `liveness: null` | Schema: `liveness` is required. |

The chart cannot see what the service's own handler does. A liveness handler
must not call dependencies. Service review owns that.

## Zero-downtime defaults

The defaults are the zero-downtime budget. A service that keeps them gets this
behavior:

- `replicas: 2` in prod. Test values set `replicas: 1` (the fixture
  `values/valid/test-replicas.yaml`). Replicas are fixed in values, inside the
  node capacity budget.
- The PodDisruptionBudget is always rendered with `maxUnavailable: 1` and
  `unhealthyPodEvictionPolicy: AlwaysAllow`. With one replica it never blocks a
  node drain; with two it keeps one pod up.
- Pods spread over hosts with `topologyKey: kubernetes.io/hostname`,
  `maxSkew: 1`, `whenUnsatisfiable: DoNotSchedule`, `nodeTaintsPolicy: Honor`
  and `matchLabelKeys: [rollouts-pod-template-hash]`. `Honor` drops cordoned or
  tainted nodes from the count, so a drain does not leave a pod Pending. The
  hash key spreads each revision on its own. Set `ScheduleAnyway` to relax the
  spread.
- The canary strategy sets `maxUnavailable: 0` and `maxSurge: 1`. The
  `maxUnavailable` value is fixed in the template; the schema has no key for
  it. Every stable pod stays until a canary pod is ready. Without
  `trafficRouting`, Argo Rollouts approximates `setWeight` with pod counts.
- Shutdown order: endpoint removal starts and `preStop` runs (`seconds`, 10),
  then SIGTERM, then the service drains (`drainSeconds`, 20). The kubelet kills
  the pod at `terminationGracePeriodSeconds` (45). The pod gets the annotation
  `vilna.io/drain-seconds` so the budget is visible to reviewers.

The native `sleep` action needs no binary in the image, so distroless images
work.

### HPA and replicas

The HorizontalPodAutoscaler is off by default. When `autoscaling.enabled` is
true:

- The Rollout omits `spec.replicas`. Argo CD would otherwise re-apply it and
  fight the autoscaler.
- The HPA targets the Rollout, with `minReplicas` equal to `replicas`,
  `maxReplicas` from `autoscaling.maxReplicas` and one CPU utilization metric.
  There is no separate `minReplicas` key.
- Scale-down is slow and fixed: a 300 second stabilization window and one pod
  per 60 seconds.
- Rule VS09 requires `maxReplicas` to be at least `replicas`. Equal values are
  allowed, which suits the two-step switch-over below.

Take care when you turn the HPA on, because the Rollout no longer carries a
replica count:

- A new Rollout with the HPA on starts at 1 replica until the HPA acts. Argo
  Rollouts sets a missing `spec.replicas` to 1.
- Switching an existing release to `autoscaling.enabled: true` drops
  `spec.replicas`. A service that ran 2 pods falls to 1 pod until the HPA
  scales it to `minReplicas`. This is scaling, not an eviction, so the
  PodDisruptionBudget does not stop it.
- To avoid the dip, switch in two steps. First create only the HPA while the
  live Rollout still has `spec.replicas` set (for example a selective Argo CD
  sync of the HorizontalPodAutoscaler resource from the render with
  `autoscaling.enabled: true`). Then sync the whole release, which removes
  `spec.replicas`. Check that the HPA reports its target and a current replica
  count at or above `minReplicas` before the second step. This is an
  operational procedure; the chart has no values key for it.

## Render-time rules

JSON Schema cannot compare two fields, so the library also checks these rules
before it renders any object. The first failure stops the render. Each message
starts with `vilna-service: ` and names the key path and the values. In the
messages `%d` stands for a number, `%q` for a quoted string and `%s` for a
word. The effective container port is `containerPort`, or `port` when
`containerPort` is not set. The metrics rules apply only when
`metrics.enabled` is true.

| ID | Rule | Error text |
| --- | --- | --- |
| VS01 | `ports[].name` is unique. | `ports[%d].name %q is used more than once` |
| VS02 | `ports[].port` is unique per protocol (default TCP). | `ports[%d].port %d/%s is used more than once` |
| VS03 | Effective container ports are unique per protocol (default TCP). | `ports[%d] container port %d/%s is used more than once` |
| VS04 | Every effective container port is at least 1024. | `ports[%d] container port %d must be at least 1024; set containerPort` |
| VS05 | `metrics.name` differs from every `ports[].name`. | `metrics.name %q must differ from every ports[].name` |
| VS06 | `metrics.port` differs from every `ports[].port` and every effective container port. | `metrics.port %d must differ from every ports[].port and container port` |
| VS07 | Each probe `port` names a `ports[]` entry with protocol TCP. Checked in the order startup, readiness, liveness. | `probes.%s.port %q must name a TCP entry of ports` |
| VS08 | `terminationGracePeriodSeconds` is greater than `lifecycle.preStop.seconds + drainSeconds`. | `terminationGracePeriodSeconds (%d) must be greater than lifecycle.preStop.seconds + drainSeconds (%d)` |
| VS09 | With `autoscaling.enabled`, `maxReplicas` is at least `replicas`. | `autoscaling.maxReplicas (%d) must be at least replicas (%d)` |
| VS10 | When `httpRoute.enabled`, each `httpRoute.rules[].port` names a `ports[]` entry with protocol TCP. The metrics port cannot be routed. | `httpRoute.rules[%d].port %q must name a TCP entry of ports` |
| VS11 | When `httpRoute.enabled`, within one `set`, `add` or `remove` list of a rule's `requestHeaders` or `responseHeaders`, each header name is unique, compared without regard to case. | `httpRoute.rules[%d].%s.%s[%d] header %q is used more than once; header names are case-insensitive` |
| VS12 | With `runtimeConfig.enabled`, `name` is not `runtime-config`, the init container name. | `name "runtime-config" is the init container name; choose another name or disable runtimeConfig` |
| VS13 | When `httpRoute.enabled`, each `parentRefs` entry is unique by namespace, name and `sectionName`, and a Gateway referenced more than once needs a `sectionName` on every reference. An omitted `namespace` counts as the release namespace, as in Gateway API. The Gateway API CRD enforces a similar rule with CEL, which kubeconform cannot evaluate; CEL compares namespaces only as written, so VS13 is slightly stricter. | `httpRoute.parentRefs[%d] repeats the Gateway %q; each parentRef must be unique` or `httpRoute.parentRefs[%d] needs a sectionName because the Gateway %q is referenced more than once` |
| VS14 | With `platformObjects.enabled` and `egress.external`, `platformObjects.nodeCidrs` is not empty, so the external rule excludes the node addresses. | `platformObjects.nodeCidrs must list the node CIDRs when egress.external and platformObjects.enabled are both true; the external rule must exclude the node addresses` |
| VS15 | With `peerDiscovery.enabled`, `serviceAccount.create` is true: the Role binds the service's own ServiceAccount, never the namespace default. | `peerDiscovery.enabled needs serviceAccount.create true; the read-only Role binds the service's own ServiceAccount, never the namespace default` |
| VS16 | `peerDiscovery.enabled` and `platformObjects.enabled` are not both true: the chart policies allow no egress to the API server or to peers, so the Role could not be used. | `peerDiscovery.enabled cannot be combined with platformObjects.enabled; the chart policies allow no egress to the API server or to peers, so the pod could not use its Role` |
| VS17 | With `platformObjects.enabled` in a namespace ending in `-test`, `platformObjects.env` is `test`. | `platformObjects.env %q must be "test" in the namespace %q; a "-test" namespace must not open the production data namespaces` |
| VS18 | Each `configFiles[].key` is a key of `config`. | `configFiles[%d].key %q is not a key of config` |
| VS19 | `configFiles[].mountPath` is unique. | `configFiles[%d].mountPath %q is used more than once` |
| VS20 | No `configFiles` path lies inside another one. | `configFiles[%d].mountPath %q lies inside configFiles[%d].mountPath %q` |
| VS21 | With `runtimeConfig.enabled`, no `configFiles` path equals, contains or lies inside `runtimeConfig.mountPath`. | `configFiles[%d].mountPath %q overlaps runtimeConfig.mountPath %q` |
| VS22 | `canary.trafficRouting.enabled` needs `httpRoute.enabled`. | `canary.trafficRouting.enabled needs httpRoute.enabled; the weights are set on the HTTPRoute` |
| VS23 | With `canary.trafficRouting.enabled`, `name` has at most 56 characters, so that `<name>-canary` is a valid Service name. | `name %q is too long for the canary Service %q; use at most 56 characters` |
| VS24 | `analysis.enabled` needs `canary.trafficRouting.enabled`. | `analysis.enabled needs canary.trafficRouting.enabled; with one Service the metrics of stable and canary cannot be told apart` |
| VS25 | With `analysis.enabled`, no analysis sets the argument `canary-hash`. | `%s must not set the argument "canary-hash"; the chart sets it` |
| VS26 | With `analysis.enabled`, a step after the last `setWeight` has an analysis with all three templates. | `analysis.enabled needs a step in canary.steps after the last setWeight whose analysis has the templates %s; without it a canary could be promoted unmeasured` |
| VS27 | `metrics.serviceMonitor.enabled` needs `metrics.enabled`. | `metrics.serviceMonitor.enabled needs metrics.enabled; there is no metrics port to scrape` |
| VS28 | `syntheticLoad.continuous` needs `syntheticLoad.enabled`, and a namespace ending in `-test`. | `syntheticLoad.continuous needs syntheticLoad.enabled` or `syntheticLoad.continuous is for test only, and the namespace %q does not end in -test; in prod the load runs only during a canary` |
| VS29 | `syntheticLoad.enabled` needs `analysis.enabled`. | `syntheticLoad.enabled needs analysis.enabled; without an analysis nobody reads the result` |
| VS30 | The rate that the analysis needs is within `syntheticLoad.maxRequestsPerSecond`. | `the analysis needs %d synthetic requests per minute, above the cap of %d (syntheticLoad.maxRequestsPerSecond); lower analysis.minRequestRate or raise the smallest setWeight` |
| VS31 | `syntheticLoad.host` is one of `httpRoute.hostnames` and not a wildcard. | `syntheticLoad.host %q must be one of httpRoute.hostnames and not a wildcard` |
| VS32 | `syntheticLoad.enabled` and `platformObjects.enabled` are not both true. | `syntheticLoad.enabled cannot be combined with platformObjects.enabled; the chart policies do not cover the load pods` |
| VS33 | With `syntheticLoad.enabled` no `httpRoute.parentRefs` entry names the Gateway `syntheticLoad.gateway`. A public entry needs no `sectionName`. | `httpRoute.parentRefs must not name the Gateway %s/%s of syntheticLoad; the route of the visitors would count as load` |
| VS34 | `canary.fastRollbackMinutes` needs `canary.trafficRouting.enabled`. | `canary.fastRollbackMinutes needs canary.trafficRouting.enabled; with one Service the old pods would still get requests` |
| VS35 | With `analysis.enabled`, `analysis.errorRatioCap` is at least `analysis.maxErrorRatio`, and `analysis.latencyCapSeconds` is at least `analysis.maxLatencyFactor` times `analysis.latencyFloorSeconds`. | `analysis.errorRatioCap (%v) must be at least analysis.maxErrorRatio (%v)` or `analysis.latencyCapSeconds (%v) must be at least analysis.maxLatencyFactor * analysis.latencyFloorSeconds` |
| VS36 | In the namespaces `kafka` and `kafka-test`, `kafka.enabled` is true. | `the namespace %q belongs to Kafka; only a chart with kafka.enabled may be installed there` |
| VS37 | With `kafka.enabled`, `name` has at most 42 characters. | `name %q is too long for the Job provision-<name>-<10 characters>; use at most 42 characters` |
| VS38 | No topic and no user is declared twice. | `kafka.topics: %s is declared twice` or `kafka.users: %s is declared twice` |
| VS39 | A topic begins with a prefix of the service and is named `<context>.<stream>.v<major>`, with `.retry` or `.dlq` after it if needed. `legacyTopics` are excepted. | `kafka.topics: %s does not begin with a prefix of %s (%s)` or `kafka.topics: %s must be named ...` |
| VS40 | There is at least one user. A user has the name of the service or begins with one of its prefixes, and has a key in `sealedUsers.platform`. | `kafka.users is empty; ...`, `kafka.users: %s does not begin with a prefix of %s` or `kafka.sealedUsers.platform has no password of %s` |
| VS41 | An ACL names a declared user and only operations that its type allows. On a topic of another service only a literal `Read` and `Describe`, and with `kafka.grants` only what is granted. | `kafka.acls: %s on %s %s: ...` |
| VS42 | An ACL of the type `cluster` has the name `kafka-cluster` and the pattern `literal`. | `kafka.acls: %s on %s %s: the name must be kafka-cluster and the pattern literal` |
| VS43 | `canary.shadow.enabled` needs `canary.trafficRouting.enabled`. | `canary.shadow.enabled needs canary.trafficRouting.enabled; without it a canary pod gets requests of visitors at once` |
| VS44 | `canary.shadow.enabled` and `platformObjects.enabled` are not both true. | `canary.shadow.enabled cannot be combined with platformObjects.enabled; the guard of the routes is part of platform/tenancy` |
| VS45 | `canary.shadow.host` is one of `httpRoute.hostnames` and not a wildcard. | `canary.shadow.host %q must be one of httpRoute.hostnames and not a wildcard` |
| VS46 | `canary.shadow.enabled` and `canary.analysis` are not both set. A background analysis would measure before the canary has visitors. | `canary.shadow.enabled cannot be combined with canary.analysis; it would measure the canary before it has visitors, so put the templates into canary.steps` |
| VS47 | With `canary.shadow.enabled` a rule has at most 12 `requestHeaders.remove` and 15 `responseHeaders.set` entries besides the internal headers and `Cache-Control`. | `with canary.shadow.enabled a rule of httpRoute may have at most 12 requestHeaders.remove and 15 responseHeaders.set entries; the chart adds its own, and the Gateway API allows 16` |
| VS48 | `contentSmoke.enabled` needs `syntheticLoad.enabled`. | `contentSmoke.enabled needs syntheticLoad.enabled; it uses its Gateway and its script` |
| VS49 | With `contentSmoke.enabled` an analysis step after the last `setWeight` has the template `content-smoke`. | `contentSmoke.enabled needs a step in canary.steps after the last setWeight whose analysis has the template content-smoke; without it nobody reads the result` |
| VS50 | `<name>-<worker>` has at most 63 characters. | `workers[%d].name gives the name %q, which is longer than 63 characters` |
| VS51 | Each worker name is used once. | `workers[%d].name %q is used more than once` |
| VS52 | `workers[].maxReplicas` is at least `replicas`. | `workers[%d].maxReplicas (%d) must be at least replicas (%d)` |
| VS53 | With `migration.enabled` the name has at most 44 characters. | `name %q is too long for the migration Job <name>-migrate-<10 characters>; use at most 44 characters` |
| VS54 | `phase: expand` has no `removes`. | `migration.phase expand must not remove anything, and migration.removes names %s; remove it in a later release with the phase contract` |
| VS55 | `phase: contract` has `removes`. | `migration.phase contract must name in migration.removes what it takes away` |
| VS56 | No entry of `removes` is in `codeNeeds`. | `migration.removes takes %q away, which migration.codeNeeds still names; expand first, and contract only when no running release needs it` |
| VS57 | With `routeRegister.enabled` the name has at most 48 characters. | `name %q is too long for the route registration; use at most 48 characters` |
| VS58 | `routeRegister.routes` is not empty. | `routeRegister.enabled needs routeRegister.routes, the content of deploy/routes/<service>.json` |
| VS59 | `routeRegister.image` is set. | `routeRegister.enabled needs routeRegister.image with repository and digest` |
| VS60 | `serviceAccount.create` is true. | `routeRegister.enabled needs serviceAccount.create true; the gateway trusts the ServiceAccount of the service, never the namespace default` |
| VS61 | `workers`, `migration`, `routeRegister` and `gatewayCheck` are not used with `platformObjects.enabled`. | `workers, migration, routeRegister and gatewayCheck cannot be combined with platformObjects.enabled; the network policies of the chart do not cover their pods` |
| VS62 | `routeRegister.gatewayUrl` does not name the gateway of the other environment. | `routeRegister.gatewayUrl %q is the gateway of the other environment; namespace %q needs the one in %s` |
| VS63 | With `gatewayCheck.enabled` the name has at most 38 characters. | `name %q is too long for the Job <name>-gateway-check-<10 characters>; use at most 38 characters` |
| VS64 | `gatewayCheck.host` and `gatewayCheck.origin` are set. | `gatewayCheck.enabled needs gatewayCheck.host and gatewayCheck.origin, the names of the API and of the app in test` |
| VS65 | The namespace ends in `-test`. | `gatewayCheck.enabled is for test only; it creates accounts and reads the mail catcher, and namespace %q is not a -test namespace` |
| VS66 | The library is the subchart `vilna-service`. | `gatewayCheck.enabled needs the library as the subchart "vilna-service", which holds the script` |

The same port number on TCP and UDP is allowed: VS02 and VS03 key on port plus
protocol. VS06 compares the metrics port as TCP.

## Network isolation (S7.3)

Network isolation has two layers. On our clusters `platform/tenancy` owns the
Namespace, ResourceQuota, LimitRange and NetworkPolicies of every service (see
[platform-tenancy.md](platform-tenancy.md)), and the service AppProject cannot
write them. With the default values the library therefore renders none of those
objects and only labels the pods:

- `egress.classes: [kafka, databases]` sets `vilna.io/egress-kafka: "true"` and
  `vilna.io/egress-databases: "true"` on the pod template (not on the selector).
- `egress.external: true` sets `vilna.io/egress: external`.
- With the defaults a pod has no egress label, so only the platform DNS rule
  applies. A static website needs nothing else: the `runtime-config` init
  container runs the same image and writes files into an `emptyDir`.
- The egress labels are reserved: `commonLabels` rejects any key `vilna.io/egress`
  or `vilna.io/egress-*`, so a label cannot be set around the `egress` values.
- The route-register Job label `vilna.io/egress-gateway-control` belongs to the
  Job of the [route registration](#route-registration-s77), and
  `vilna.io/egress-gateway-check` to the [gateway check](gateway-check.md).

A client cluster without `platform/tenancy` sets `platformObjects.enabled: true`.
The library then also renders, for this service's pods only (selector labels):

| Object | Rule |
| --- | --- |
| Namespace | The release namespace with Pod Security `restricted` labels. It is kept when the switch is turned off, on a downgrade and on uninstall (`helm.sh/resource-policy: keep`, Argo CD `Prune=false,Delete=false`), so delete it by hand when it is really empty. See the install note below. |
| ResourceQuota, LimitRange `tenancy` | From `quota` and `limitRange` (defaults: the `small` prod size of the tenancy chart, reduced to CPU, memory and pod count). |
| `<name>-default-deny` | Ingress and Egress, no rules. |
| `<name>-allow-dns` | Egress to CoreDNS in `kube-system`, 53 UDP and TCP. |
| `<name>-ingress-edge` or `-ingress-api-gateway` | From namespace `edge` (or `api-gateway`, `api-gateway-test` with `env: test`) on the container ports of `ports[]`. |
| `<name>-ingress-observability` | With `ingress.scrape` and `metrics.enabled`: from `observability` on the metrics port. |
| `<name>-egress-<class>` | One per entry of `egress.classes`: that class namespace and ports only, for pods that carry the class label. |
| `<name>-egress-external` | Only with `egress.external`: `0.0.0.0/0` on 443 and 587 except the reserved ranges and `nodeCidrs`, for pods that carry `vilna.io/egress: external`. |

`helm install` cannot use this switch: Helm stores the release in the namespace
before it creates the manifests, so a missing namespace fails the install, and
`--create-namespace` makes the namespace first, which the chart then cannot
create. Apply the render instead (`helm template ... | kubectl apply -f -`, or a
GitOps tool), or keep the switch off and create the namespace and its limits
yourself. Neither path has been tested on a client cluster yet.

The class table in `templates/_networkpolicy.tpl` equals `classes` in
`platform/tenancy/values.yaml`; `tests/unit/test_vilna_service_egress_table.py`
fails when the two differ. In `env: test` every class namespace except
`observability` and `databases` gets the `-test` suffix, as in the tenancy chart.

With `peerDiscovery.enabled` the library renders a Role with `get`, `list` and
`watch` on `endpointslices` of `discovery.k8s.io`, and a RoleBinding to the
service's own ServiceAccount, both in the release namespace. Nothing
cluster-wide is granted. Because the service must read the API, the pod and the
ServiceAccount set `automountServiceAccountToken: true`; with the switch off
they stay `false`. The Role needs the Deny-mode `vilna-tenancy-rbac` policy to
stay read-only on our clusters; the library itself never writes a verb other
than the three.

Limit: neither `platform/tenancy` nor the chart-owned policies allow egress to
the API server, so a pod cannot use `peerDiscovery` until a platform rule for it
exists. The library refuses the combination with `platformObjects.enabled`
(VS16); with `platform/tenancy` the Role renders but the pod stays blocked. The
website does not use it.

Set `platformObjects.env: test` for a release in a `-test` namespace (VS17); the
default `prod` would open the production data namespaces.

## Write a thin service chart

Put the service chart two directories below the checkout root, next to the
library, for example `services/website/`. The `file://` path below is relative
to the service chart directory, so it then resolves to `charts/vilna-service`.
Its `version` must be the one of that chart, or Helm refuses it.

`Chart.yaml`:

```yaml
apiVersion: v2
name: website
type: application
version: 0.1.0
appVersion: "0.1.0"
dependencies:
  - name: vilna-service
    version: 0.9.1
    repository: file://../../charts/vilna-service
```

`templates/all.yaml` holds exactly one line and nothing else:

```yaml
{{ include "vilna-service.all" . }}
```

`values.yaml`:

```yaml
vilna-service:
  name: website
  image:
    repository: ghcr.io/vilnacrm-org/website
    digest: sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
```

A `dependencies` entry does not fill the service chart's `charts/` directory.
Build the dependency before the first render and after every library change:

```bash
helm dependency build services/website
helm template website services/website
```

The helper checks the one-line rule for the test consumer (rule LC005).

## Web services: runtime config and HTTPRoute

S7.8 adds two opt-in features for a static web service such as the website.
Both are off by default; with them off, every existing values file renders the
same objects as chart 0.1.0.

### Runtime config init container

With `runtimeConfig.enabled: true` the Rollout gets one init container named
`runtime-config`:

- It runs the main `image` (`<repository>@<digest>`). There is no second image
  key, so one digest runs everywhere (D1).
- It runs `runtimeConfig.command`. The chart owns the volume, not the command
  (D2): it mounts an `emptyDir` named `runtime-config` read-write at
  `runtimeConfig.mountPath`, limited to `runtimeConfig.sizeLimit`, and sets
  `RUNTIME_CONFIG_TARGET_DIR` to that path. The main container mounts the same
  volume read-only at the same path. Both keep `/tmp`.
- Its env is `RUNTIME_CONFIG_TARGET_DIR` first, then `runtimeConfig.env` sorted
  by key. Kubernetes expands `$(NAME)` references in these values (and in
  `command`) against earlier entries, and `$$` becomes `$`; write `$$(` for a
  literal `$(`. These values reach only the init container (D3). `config` still
  reaches both containers through `envFrom` and rolls the pods through its
  checksum annotation.
- It has its own `runtimeConfig.resources` and the same security context as the
  main container: `readOnlyRootFilesystem: true`, non-root, no privilege
  escalation, all capabilities dropped. It writes only to the `emptyDir` and
  `/tmp`.

### HTTPRoute

With `httpRoute.enabled: true` the chart renders one Gateway API `HTTPRoute`
named like the service:

- `parentRefs` always carry `group: gateway.networking.k8s.io` and
  `kind: Gateway`; `namespace` and `sectionName` render only when set.
- Each rule backs onto this chart's Service only (D4). `port` names a
  `ports[]` entry, and the backendRef carries that entry's Service port number
  (`port`, not `containerPort`). VS10 rejects any other name. LC011 then proves
  that every backendRef of each rendered fixture resolves to a Service and port
  in the same render.
- A rule without `matches` gets one `PathPrefix /` match.
- Filters are typed (D5): `requestHeaders` renders a `RequestHeaderModifier`
  and then `responseHeaders` a `ResponseHeaderModifier`, each only when it has
  a `set`, `add` or `remove` entry; empty lists are omitted. Redirects and URL
  rewrites stay with the static web server and are out of scope.
- By default the canary is replica-weighted (D6) and the route has one Service. With
  `canary.trafficRouting.enabled` see
  [Canary traffic and analysis](#canary-traffic-and-analysis-s74).

### Website example

The fixture `tests/charts/vilna-service-consumer/values/valid/web.yaml` is the
website profile:

```yaml
vilna-service:
  name: website
  image:
    repository: ghcr.io/vilnacrm-org/website
    digest: sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
  ports:
    - name: http
      port: 8080
      containerPort: 8080
  metrics:
    enabled: false
    name: metrics
    port: 9090
  probes:
    startup: {path: /, port: http, periodSeconds: 5, timeoutSeconds: 2, failureThreshold: 30}
    readiness: {path: /index.html, port: http, periodSeconds: 5, timeoutSeconds: 2, failureThreshold: 3}
    liveness: {path: /, port: http, periodSeconds: 10, timeoutSeconds: 2, failureThreshold: 3}
  runtimeConfig:
    enabled: true
    command: [node, scripts/render-runtime-config.mjs, out, "$(RUNTIME_CONFIG_TARGET_DIR)"]
    env:
      RUNTIME_GRAPHQL_API_URL: https://api.vilnacrmtest.com/graphql
  httpRoute:
    enabled: true
    parentRefs:
      - name: edge
        namespace: edge
        sectionName: http
    hostnames:
      - vilnacrmtest.com
      - www.vilnacrmtest.com
    rules:
      - port: http
        responseHeaders:
          set:
            - name: X-Robots-Tag
              value: noindex, nofollow
```

The example names a listener `http`. The Gateway of the
[edge add-on](edge.md) has one listener per host instead, so leave
`sectionName` out there.
The Cloudflare tunnel ends TLS at Cloudflare and sends plain HTTP to the edge
Service `traefik.edge.svc.cluster.local:80`. The tunnel passes the original
`Host` header, so the `hostnames` above still match.

The test profile filter (OQ-1) is the `X-Robots-Tag: noindex, nofollow`
response header. The helm-unittest case `sets the X-Robots-Tag response header;
fails when the chart cannot express it` in `tests/httproute_test.yaml` asserts
the exact `ResponseHeaderModifier` filter, so a chart that cannot express it
fails LC009. The web fixture also proves per-probe path overrides (FR-4).

OQ-1 of the website epic is answered: the library chart expresses the
test-only response header and the per-probe paths, and the runtime config is
written by an init container from the same image into an `emptyDir`.

The cluster smoke (D8) runs in the PR Heavy Suites disposable-cluster e2e
(`make test-platform-cluster`, k3d on a pull request, kind at night) after the tenancy phase, through
`scripts/platform_chart_smoke.py`:

- It renders the consumer with `values/valid/web.yaml` and server-dry-runs
  the HTTPRoute against the vendored CRD, so the API server's OpenAPI and CEL
  rules admit it. A copy with two identical parentRefs must be rejected.
- It runs the rendered pod template as a Pod in a Pod Security `restricted`
  namespace, with only images and commands swapped for the pinned probe
  image. The init container writes into the `emptyDir`, the main container
  reads the file, and writes to the read-only mount and to `/` fail with
  EROFS.
- Evidence: `.artifacts/platform-tree/<run>/chart-smoke.txt`, uploaded as
  `platform-chart-smoke-<cluster>`.

Routing through a real Gateway (the `X-Robots-Tag` header on a response) is
proven by the website rollout on the rehearsal cluster (S19.5, S19.6), because
`platform/` has no Gateway yet.

## Canary traffic and analysis (S7.4)

```yaml
vilna-service:
  canary:
    trafficRouting: {enabled: true}
    steps:
      - setWeight: 5
      - analysis: &judge
          templates:
            - templateName: error-rate
            - templateName: latency-p95
            - templateName: restarts
      - setWeight: 50
      - analysis: *judge
  analysis:
    enabled: true
    minRequestRate: 0.5
```

**Traffic.** `canary.trafficRouting` adds the Service `<name>-canary`, names both
Services in every rule of the HTTPRoute with the weights 100 and 0, and lets the
Gateway API plugin of Argo Rollouts change the weights. Traefik counts requests per
Service, so this is also what makes the two versions measurable. The Role of the
Rollouts controller already covers it: it may patch every Service and update every
HTTPRoute of the namespace.

**Argo CD.** The weights in the chart are the state outside a canary. The Application of
the service must therefore ignore the weights, or a sync in the middle of a canary puts
them back to 100 and 0. The same holds for the pod hash that Argo Rollouts adds to the
selectors of the two Services. The ApplicationSet `services` has both entries:

```yaml
ignoreDifferences:
  - group: gateway.networking.k8s.io
    kind: HTTPRoute
    jqPathExpressions:
      - .spec.rules[].backendRefs[].weight
  - kind: Service
    jqPathExpressions:
      - .spec.selector["rollouts-pod-template-hash"]
syncPolicy:
  syncOptions:
    - ServerSideApply=true
    - ApplyOutOfSyncOnly=true
```

Do not add `RespectIgnoreDifferences=true`. The rules of an HTTPRoute are one atomic
list. With that option Argo CD v3.6.3 copies the whole live list, so a changed path or
header would never arrive from Git.

A commit that changes the HTTPRoute itself in the middle of a canary is applied with the
weights 100 and 0. Argo Rollouts sets its weights again when it next looks at the
Rollout, at the latest with the next measurement. Until then the canary gets no
requests, so the analysis can become inconclusive and the canary pauses. A change of a
Service removes the pod hash for a moment in the same way. Change a route on its own,
not during a canary.

**Analysis.** One analysis step takes about 10 minutes. It fails, and the canary is
rolled back, at the first bad measurement:

| Template | Fails when | Measured |
| --- | --- | --- |
| `error-rate` | the 5xx ratio is above `maxErrorRatio` and above twice the ratio of stable, or above `errorRatioCap` | 6 times, from minute 5 |
| `latency-p95` | the mean p95 of 10 minutes is above `maxLatencyFactor` times that of stable, or above `latencyCapSeconds` | once, after 10 minutes |
| `restarts` | a container of the canary has restarted | 6 times, from minute 5 |

`latencyFloorSeconds` is an addition to FR-48. A static page takes a few milliseconds,
so 1.5 times stable would be noise. A canary under 75 ms (0.05 times 1.5) always passes.

**Stable can be bad, too.** The comparison with stable is relative, so a stable version
with many errors would let a bad canary pass. The two caps prevent that: both the
comparison and the cap must hold. When stable itself is above a cap, the comparison
means nothing. The metrics `stable-errors` and `stable-latency` are then inconclusive
and the canary pauses, although it may be the repair. A person looks at it and runs
`kubectl argo rollouts promote <name> --full`, or aborts it. A canary that is above the
cap itself is always aborted.

**How many errors are tolerated.** Use `minRequestRate: 0.5`. The load then sends each
version at least 1 request per second, which is 300 requests in the 5 minutes of one
measurement. One 5xx is 0.33 percent and passes; two are 0.67 percent and abort the
canary, unless stable has errors as well. With `0.2` there are only 120 requests, and
one single 5xx aborts.

**No data is never success.** A query returns nothing when stable or canary has fewer
requests per second than `minRequestRate`, or when a series is missing. The measurement
is then inconclusive, and the Rollout pauses until somebody aborts it. If the store
does not answer, the measurement is an error and the canary is aborted. A restart fails
the canary even without traffic.

**A paused canary waits for a person, without a time limit.** The alert
`CanaryNeedsAttention` of the add-on `observability` fires after 15 minutes. The release
workflow of the service also sees it from outside.

An analysis in `canary.analysis` runs in the background and is not enough: Argo Rollouts
calls it successful when it is stopped before its first measurement. VS26 therefore
wants an analysis step after the last weight.

The series come from the rules of `platform/addons/observability`, which needs an entry
in its `services` for this service.

### Shadow canary (S37.7)

[Shadow canary](shadow-canary.md) has the idea, the tokens and the order to switch it on.

```yaml
vilna-service:
  canary:
    trafficRouting: {enabled: true}
    shadow:
      enabled: true
      route: static
      verify: {repository: VilnaCRM-Org/website}
      smoke:
        paths: [/]
        content: VilnaCRM
        headers: {X-Content-Type-Options: nosniff}
```

- **Steps.** In front of `canary.steps` come one pod, the analysis `shadow-verify`, and the pods for the first
  `setWeight`. After that weight the number of pods follows the weight again.
- **Routes.** `<name>-shadow` sends a request with `x-vilna-shadow` to the canary, `<name>-qa` one with
  `x-vilna-synthetic` to stable. Both ask the guard first, through the Middlewares of the namespace. The visitors' route
  removes all four `x-vilna-` headers.
- **Digest.** The container gets `VILNA_IMAGE_DIGEST`. A service can show it on its health route, so that
  `deployed-verify.yml` can prove which version it tests. For a static site the workflow needs another source (S37.3).
- **Time.** `verify.deadlineMinutes` counts for the 40 minutes of the promotion.
- **`route`** has one value because the plugin cannot put the guard on a managed route
  ([capability record](../specs/issue-307-k8s-native-platform/shadow-canary-capabilities.md)).

Without `canary.shadow.enabled` the manifests are the same as with 0.8.0.

### Going back to an older version

During a canary nobody has to act: the analysis aborts a bad version at its first
measurement, 5 minutes after the start, and all requests are back on stable within
seconds, because its pods still run.

After the promotion a rollback is a commit with the old version, and it is a canary like
any other. With one weight and one analysis it takes about 11 minutes, with two about 22.

`canary.fastRollbackMinutes` makes it seconds: the pods of the previous stable version
keep running for that time, and going back to them skips the steps and the analysis
(`rollbackWindow`). **It is 0 by default and stays 0 for the website.** Argo Rollouts
v1.10.2 decides by the age of the ReplicaSets and not by who was stable. The chart
therefore keeps no history, so that Argo Rollouts deletes the ReplicaSet of a version
without pods, and with it the way back. That leaves these cases:

| Applied again | Analysis |
| --- | --- |
| A version that was aborted, or left without an abort, before the present stable one | Runs, once its ReplicaSet is deleted: about 30 seconds after an abort |
| The version that was stable before the present one, within the time | Skipped; intended |
| A bad version that was promoted and rolled back, after another promotion within the time | **Skipped**, although it was bad |
| An aborted version, when a person fully promotes the next one within those 30 seconds | **Skipped** |

The release workflow never offers a version again that was rolled back, but a direct
commit can. Turn the value on only when the owner accepts the two last rows, and only
after the canary run of the [platform tree](platform-tree.md#canary-run) has passed: it
tries the first row in both forms. The second set of pods also needs its place in the
quota.

### The next version after a bad one

Traefik counts the requests of the canary Service, not of a version. A canary that starts
soon after a bad one still has the errors of the bad one in its window, and is then
aborted, although it is good. The error counts of a bad version are never made smaller by
this, so it does not pass because of it.

| The next canary starts | Counted wrongly |
| --- | --- |
| While the bad canary runs, or just after its end | The synthetic errors of the bad one: the first measurement looks back 5 minutes |
| Less than about 20 minutes after its end, when visitors got errors from it | Those errors: `visitor-errors` looks back 15 minutes |

So wait 20 minutes after a bad canary before the next release. When a good version was
aborted for errors that it did not make, release again.

## Synthetic load (S9.9)

A quiet site never reaches `minRequestRate`, so its canary would always pause. With
`syntheticLoad.enabled` a k6 Job supplies the requests:

- **When.** Only while a canary is in progress. The Rollout starts the Job as a
  background analysis, and Argo Rollouts deletes it when the canary ends. It stops by
  itself after `maxDurationMinutes`. In test, `continuous` adds the same load all the
  time, so that the soak has data too
  ([The load all the time, in test](#the-load-all-the-time-in-test)).
- **What.** GET requests for the public pages in `paths`, one after the other, with the
  User-Agent `VilnaCRM-Synthetic-Load/1.0`. Logs can leave it out by that name. k6 runs
  no JavaScript, so page analytics never sees it.
- **How much.** The chart computes the rate: twice `minRequestRate` for the version
  with the smallest share. With `minRequestRate: 0.5` that is 5 requests per second for a
  first weight of 20, 4 for 25 and 2 for 50.
- **Priority.** `vilna-test`, the lowest class, in every environment.

### Inside the cluster, not through Cloudflare

The Job talks to Traefik with the public host name, on a port of its own.

| | Straight to Traefik (chosen) | Through Cloudflare |
| --- | --- | --- |
| Reaches the new pods | Always | Not when Cloudflare answers from its cache |
| Bot and WAF rules | Not involved | Bot Fight Mode may challenge it, and on the Free plan no WAF rule can exempt it |
| Proves | Host and path routing, weights, the pods | Also DNS, TLS, the tunnel and the cache |

DNS, TLS and the tunnel do not change with a release; the external probes of S1.11
watch them.

### Visitors are judged on their own

Successes of the load must not dilute errors of visitors. The load therefore has its
own HTTPRoute `<name>-synthetic`. The plugin sets the same weights on both routes, and
Traefik counts each route apart. The route attaches only to a Gateway of its own,
`edge-load`. Its port admits only the load pods and the tunnel does not reach it, so no
visitor can spoil or fake the numbers of the load. The route of the visitors names only
the Gateway `edge`, without a `sectionName`, and never attaches to `edge-load`.

| Metric | Judges | Without data |
| --- | --- | --- |
| `error-rate`, `latency-p95` | the load | inconclusive: the canary pauses |
| `visitor-errors` | visitors, in any number: it fails when more than `maxVisitorErrors` of them got a 5xx in 15 minutes and their share is above the limit of `error-rate` | no failure, but no success either: `error-rate` still needs the load |
| `visitor-latency` | visitors, once they reach `minRequestRate` | the same |

Our own probes are visitors by design: no header or user agent exempts a client, so none
of them can be used to hide errors. They must therefore stay far below `minRequestRate`.
Today the release watch asks the website about 0.11 times per second while both versions
answer (20 answers every 180 seconds; in the last 13 minutes of its hour every 30), and the uptime page sends one request a minute per host.

The two visitor metrics are 0 without visitors only while the recording rules
`service:http_requests:rate5m` and `service:http_errors:increase15m` have a value.
Those rules are 0 without visitors, and absent when a scrape target of Traefik is down.
A missing rule, a target that is down and an error count without a ratio are therefore
inconclusive. `make test-library-chart` evaluates every query with vmalert-tool for these
cases (`tests/fixtures/platform/analysis/analysis_test.yaml`).

**Limit.** A pod is a load pod by its label `vilna.io/egress-synthetic-load`. The
[admission policies](admission-policies.md#jobs-of-argo-rollouts) let only the k6 image run
with it once they deny, only in a pod of a Job, and only when that Job has the form of the
load. No policy compares the script in the ConfigMap, so whoever can write it there can still
send requests that count as synthetic. That cannot hide errors of visitors, because those are
judged apart, but it can make up the traffic that `minRequestRate` asks for. Only Argo CD
writes ConfigMaps there, from reviewed commits.

### Before it is enabled

The values of steps 1 to 4 are committed and on in test and in prod
([Switching on prod](prod-switch-on.md)). One canary of the website ran in test on
2026-12-23 ([Drills](website-prod-record.md#drills)). None is recorded in prod yet.

**No load pod is normal without `continuous`.** The Job then exists only while a canary runs:
Argo Rollouts creates it with the background analysis and deletes it at the end. The first
release of a service has no canary, so the second one is the first proof. While it runs, the
[status page](status-page.md) shows the Rollout, its step and the pod `website-load`.

The order, first in test:

1. The edge, the holding page and `observability` run, and `targets` of `observability`
   names `edge` (9100) and `argo-rollouts` (8090)
   ([Observability](observability.md#enable)).
2. The [entry point of the load](edge.md#entry-point-of-the-synthetic-load) is on.
3. The tenant `website` has `syntheticLoad` for the environment
   ([Platform tenancy](platform-tenancy.md)). It lets only the load pods reach that entry
   point, and takes the traffic inside the namespace from them.
4. The website sets the values below.

The controller may create and delete Jobs in the website namespace; see
[Argo Rollouts](platform-tree.md#argo-rollouts). The class `vilna-test` exists in every
environment, so the Job has the lowest priority in prod as well.

The k6 image must be in `images.load` of the [admission policies](admission-policies.md#images),
with the digest of the library chart that the service uses. It has no signature of ours, so
a later signature check in the cluster needs an exemption for exactly the digests in
`images.load`, or a signed copy.

### Values of the website

They need version 0.8.0. In `values-test.yaml`:

```yaml
vilna-service:
  httpRoute:
    parentRefs:
      # No sectionName: one route for the apex and for www.
      - {name: edge, namespace: edge}
  canary:
    trafficRouting: {enabled: true}
    steps:
      - setWeight: 50
      - analysis: &judge
          templates:
            - templateName: error-rate
            - templateName: latency-p95
            - templateName: restarts
  analysis:
    enabled: true
    minRequestRate: 0.5
  syntheticLoad:
    enabled: true
    paths: [/]
```

`values-prod.yaml` is the same with these steps:

```yaml
    steps:
      - setWeight: 25
      - analysis: &judge
          templates:
            - templateName: error-rate
            - templateName: latency-p95
            - templateName: restarts
      - setWeight: 50
      - analysis: *judge
```

`paths` may name more public pages. Leave `fastRollbackMinutes`, `metrics.serviceMonitor` and
`prometheusRule` at their defaults, and `continuous` in prod.

If the load stops or cannot start, the analysis has no data and the canary pauses. A
broken load never passes a canary and never rolls one back.

### The load all the time, in test

`syntheticLoad.continuous` adds the CronJob `<name>-load`. It starts a Job at every full hour, and
each one runs for 61 minutes. So the next one is there before the last one ends. The load is the
same as that of a canary: for the website in test 120 requests a minute.

**Two gates, in this repository.** Both are on for the website:

1. `continuousTest: true` in `platform/tenancy/tenants/website.yaml`. It lets the project
   `website-test` write a CronJob ([Platform tenancy](platform-tenancy.md#the-load-all-the-time)).
2. The [admission policy](admission-policies.md#the-cronjob-of-the-load) that admits this one CronJob
   only.

In prod the project does not list the kind, the policy refuses the CronJob of the load, and the chart refuses
`continuous` outside a namespace that ends in `-test`.

**How the website turns it on.** Only after both gates are merged and synced in test. Before that,
the sync of the website fails there, because its project does not permit the CronJob. In the
repository `website`, add one line to `deploy/chart/values-test.yaml` and leave `values.yaml` and
`values-prod.yaml` alone:

```yaml
vilna-service:
  syntheticLoad:
    enabled: true
    continuous: true
    paths: [/]
```

The next release brings it to test. The first Job starts at the next full hour. To turn it off,
remove the line and release again. A change of the CronJob in the cluster does not last: Argo CD
puts it back.

**What changes for a canary.** Nothing in how it is judged. The load uses only the route
`<name>-synthetic`, so its requests never count as requests of visitors. While a canary runs, its
own Job adds to the load, so the synthetic rate is two or, in the overlap, three times as high. If
the Job of a canary does not start, the CronJob still gives real data and the canary can go on.
Without both it pauses.

**See that the rules have traffic above the threshold.** This needs [personal kube
credentials](cloudflare-access.md#personal-kube-credentials) for test, which nobody has yet. The
commands only read:

```bash
export KUBECONFIG="$HOME/.config/vilna-kube/test-<login>.yaml"
kubectl -n website-test get cronjob,job,pod
QUERY='min_over_time(service:http_requests:rate5m{service="website",revision="stable",source="synthetic"}[2h])'
kubectl -n observability exec deploy/vmsingle-metrics -- wget -qO- \
  "http://127.0.0.1:8428/api/v1/query?query=$(python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1]))' "$QUERY")"
```

Run it at least three hours after the first Job started, without a release in between. The answer
must have one result, and its value must be above 0.5 (`analysis.minRequestRate`). About 2 is
expected. Look for gaps too: the same command with `count_over_time(...[2h])` must give about 240,
because the rules write a value every 30 seconds. An empty result means that nothing was measured.
That is a failure and not a quiet hour. Without credentials the [status page](status-page.md) shows
only that the pods `website-load-<number>` run, and no numbers.

### Measure prod in the load-test window

The last open criterion of S9.9 (FR-106): a k6 run between 01:00 and 05:00 UTC leaves the prod
probes within their budget. **Not done yet.** The budget is that of NFR-1: at most 0.5 % of the
requests may fail. The owner, or Claude when asked, does this:

1. Choose a night when prod serves the website and no release runs, neither in test nor in prod. The
   clients of the measurement count as visitors, so they would take part in the verdict of a canary.
2. At about 01:50 UTC, look at the [status page](status-page.md): a pod `website-load-<number>` must be
   `Running` in `website-test`. Without it there is no k6 run, and the measurement proves nothing.
3. Probe every host once, then measure for 130 minutes. That holds two hours of the
   load, with the overlaps at 02:00 and 03:00:

   ```bash
   uv run python scripts/contabo_site_probe.py pulumi/clusters/Pulumi.rehearsal.yaml pulumi/clusters/Pulumi.main.yaml
   make measure-site HOST=vilnacrm.com MINUTES=130
   uv run python scripts/contabo_site_probe.py pulumi/clusters/Pulumi.rehearsal.yaml pulumi/clusters/Pulumi.main.yaml
   ```

4. Look at the status page again: the load still runs, in a newer pod.
5. Look for an alert of the scheduled probe in that time:

   ```bash
   gh issue list -R VilnaCRM-Org/bootstrap-infrastructure --label contabo-site-probe --state all --limit 5
   ```

It passes when both probes end with exit code 0, no issue of step 5 was opened in that time, and in
the report every code other than `200` together is at most 0.5 % of `Requests`. Names such as
`TimeoutError` count as failures too, unless your own network was the cause; then measure again.
Copy the report into issue 476.

**What it proves.** The hourly load is small, about 2 requests a second. A heavy load test needs its
own measurement with the same commands. And test and prod run on two clusters today, so the load of
test shares only Cloudflare with prod. Measure again when they share the main cluster.

## Content smoke (S36.2, S36.4)

A k6 Job that looks for a text and for headers on the pages of the synthetic load. One bad
answer fails the analysis, so the Rollout aborts and stable keeps all visitors. It is off by
default and needs version 0.12.0:

```yaml
vilna-service:
  contentSmoke:
    enabled: true
    marker: VilnaCRM
    headers: [x-content-type-options]
  canary:
    steps:
      - setWeight: 50
      - analysis:
          templates:
            - templateName: error-rate
            - templateName: latency-p95
            - templateName: restarts
            - templateName: content-smoke
```

- It is read-only. The script knows only GET, and the schema refuses a `method` or any other key.
- It uses the image, the Gateway and the ConfigMap of the load. The admission policy allows no
  other Job in a namespace of a service, and it needs no change for this one.
- The requests follow the weights, so stable answers a part of them. With 100 requests
  for one path a canary with 10 percent stays unseen in less than one of 30000 runs. The paths
  share the requests, so with several paths raise `requests` by the same factor. The marker must therefore be on the
  pages of both versions: release a new text first, and change the marker with a later release.
- The Job needs a free place in the quota of the namespace and has 10 minutes. A Job that cannot
  start fails the analysis too: the smoke never passes without an answer.

## Migrations, workers and flags (S7.5)

The Argo CD project of a service (`platform/projects/<service>.yaml`) lists the kinds that it
may write. Before a service uses a migration or a worker, `batch` `Job` or `apps` `Deployment` must be on
that list; `website` and `crm` have neither.

### Migrations

```yaml
vilna-service:
  migration:
    enabled: true
    phase: expand
    command: [bin/console, "doctrine:migrations:migrate", --no-interaction]
    codeNeeds: [users.email, users.email_new]
    envFromSecrets: [user-service-database]
```

Argo CD runs the Job before it applies anything else of the release. When the Job fails, the
release stops and the old version goes on. During the canary and after a rollback, old and
new code use the same database, so a release may only **add**:

| Release | `phase` | What it does |
| --- | --- | --- |
| 1 | `expand` | Adds `users.email_new`. The code writes both columns |
| 2 | `expand` | Moves the data. The code needs only `users.email_new` |
| 3 | `contract` | `removes: [users.email]`. No release that may still run needs it |

`codeNeeds` names what the code of this release reads or writes. A `contract` that removes
one of these entries does not render (VS56). **The chart compares only these two lists.** It
does not read the migration, and it does not know the release before. So wait with release 3
until nobody would go back to release 1.

- The Job is a hook, so it runs before the ConfigMap and the ServiceAccount of the release exist. It gets
  the values of `config` directly and uses the ServiceAccount `default` without a token.
- The Secrets of `envFromSecrets` must exist before the first release.
- **A migration must be safe to run again.** The Job itself does not retry (`backoffLimit: 0`), but
  Argo CD repeats a failed sync up to five times within about three minutes. Each time a new Job
  replaces the failed one, and its log is gone. So use a transaction, or steps that look
  first (`ADD COLUMN IF NOT EXISTS`). The last failed Job
  [stays for a day](#names-of-the-hook-jobs).
- Give the migration its own timeout, shorter than `activeDeadlineSeconds`. At that limit
  Kubernetes deletes the pod, and its log is gone.

### Names of the hook Jobs

Argo CD finds a hook by its name, in a cache that is about 0.1 s late. When an earlier sync
had a Job with the same name, Argo CD can take the result of that one for the new Job, and
then a broken hook counts as Succeeded
([issue 923](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/923),
[argo-cd 10077](https://github.com/argoproj/argo-cd/issues/10077), not fixed yet). So the Jobs
`<name>-migrate-<hash>`, `provision-<name>-<hash>` and `<name>-gateway-check-<hash>` get a new name with each release. The
hash is 10 characters of a SHA-256 over the version of the service chart, all values and the
spec of the Job. The same input gives the same name.

So a release is new when one of these differs. Every published image has another digest, and
the digest is a value. A change of only another template of the chart, for example in a
checkout on the [local cluster](local-cluster.md), keeps the name.

| Sync | By which Job Argo CD can judge it |
| --- | --- |
| A new release | Only by its own: no Job had this name before |
| The same release again, or a rollback to it, after a sync that succeeded | By its own. Argo CD deletes the old Job at the end of that sync (`HookSucceeded`). Only a sync that starts in the next few seconds, before the Job is gone, can still be judged by it, or hang |
| The same release again after a sync that failed or was cancelled, also an automatic retry | By its own, or by the Job of that sync, which is still there. If that one failed, the new sync is refused too: try again. If it completed, the new sync passes, and Argo CD deletes the new Job, even while it runs. To be sure, delete the old Job before the new sync |

So after a full sync, Succeeded means that a Job with this image, these values and this spec
completed, but in the last two cases not always the newest one. A sync of selected resources,
or with the strategy `apply`, runs no hook at all: do not release that way.

A failed Job stays, because the policy has no `HookFailed`. Its log stays too, unless the Job ran
into `activeDeadlineSeconds`: then Kubernetes deletes the pod. The Job is deleted after
a day (`ttlSecondsAfterFinished`), or failed releases would fill the
[quota of Jobs](platform-tenancy.md#jobs-in-a-namespace) of the namespace. When the quota is
full all the same, the Job of the next release is refused with `exceeded quota`. Then, while
no sync runs, delete the failed Jobs.

### Workers

Each entry of `workers` is a Deployment `<name>-<worker>` with the image, `config` and
security settings of the service, and without a port or a Service.

- **Fixed number:** without `maxReplicas` the HPA has the same lower and upper bound, `replicas`.
- **Scaled:** with a higher `maxReplicas` the HPA scales on 70 % CPU between the two, and
  the Deployment has no `replicas`, or Argo CD would reset the number.
- A worker that may have 2 or more pods gets a PodDisruptionBudget.
- **Workers have no canary.** They change to the new version when the canary of the service
  starts. So a message that the new version writes must be readable by the old one, and the other way round.
- A worker must finish or give back its message within `terminationGracePeriodSeconds`
  (default 60).

### Flags in a ConfigMap

`flagsConfigMap` writes `flags` as `flags.yaml` into the ConfigMap `<name>-flags`, in the
format of GO Feature Flag. Write `on` and `off` in quotes: YAML reads them as true and false
without, so the chart refuses variations with the names `true` and `false`. It is for a client cluster whose flag relay reads a ConfigMap.
On our clusters the relay is planned to read `deploy/flags/` of the service from GitHub, so it stays off there.

## Route registration (S7.7)

With `routeRegister.enabled` the canary ends with two more steps: `setWeight: 100` and an
analysis whose only metric is a Job. The Job starts the client of the API gateway with the
file `deploy/routes/<service>.json` (`routes`). So a new route appears when every canary step
has passed, and a failed Job aborts the release.

The client gets `ROUTE_SERVICE`, `ROUTE_FILE`, `ROUTE_GATEWAY_URL` and `ROUTE_TOKEN_FILE`.
The token is that of the ServiceAccount of the service, valid for 10 minutes and only for the
audience `api-gateway`, the only one that the chart accepts. A change of the routes alone also runs the canary, because the pods
have a checksum of the file.

`gatewayUrl` must be the gateway of the same environment: in a namespace that ends in `-test`
the chart refuses the one in `api-gateway`, which is the default, and elsewhere the one in
`api-gateway-test` (VS62). The pods of the Job do not get `commonLabels`, because the admission
policy admits only the labels of the chart.

**The client.** It is the command `route-register` in the image of `api-gateway-service`. The
admission policies of test and prod admit the Job only with the image that `images.routes`
lists. [Route registration](route-registration.md) has the contract of the client and the
steps to switch it on for a service. Argo Rollouts runs no steps for the
first version of a service, so register its first routes by hand or release a second one.

A rollback runs the steps of the older version, with its older routes. With
`canary.fastRollbackMinutes` above 0 it skips them, and the newer routes stay.

## Topics, users and ACLs in Kafka (S7.6)

A service that uses [Kafka](kafka.md) declares its topics, users and ACLs in its own chart.
Argo CD installs the chart a second time in the namespace `kafka` (test: `kafka-test`). There
the library renders only three objects: the ConfigMap with the declaration, the SealedSecret
`kafka-user-<name>` with the passwords, and the Job `provision-<name>-<hash>`, which applies them in
every sync. In the namespace of the service nothing changes, except that
`kafka.sealedUsers.service` adds the SealedSecret with the same passwords for the pods.

```yaml
vilna-service:
  name: user-service
  egress: {classes: [kafka]}
  kafka:
    enabled: true
    topics:
      - name: user.events.v1
        partitions: 3
        config: {retention.ms: "1209600000"}
    users:
      - {name: user-service, producerByteRate: 10485760, consumerByteRate: 10485760}
    acls:
      - {user: user-service, type: topic, name: user., pattern: prefixed, operations: [Read, Write, Describe]}
      - {user: user-service, type: group, name: user-service, pattern: prefixed, operations: [Read]}
    sealedUsers:
      platform: {user-service: AgB...}
      service: {user-service: AgC...}
```

The rules VS36 to VS42 find a mistake early. They are no protection, because a service can
change its own chart: the Job compares every line with
`platform/addons/kafka/files/grants.yaml`, and the admission policy `vilna-kafka-tenant`
admits no other Job. To see before a release whether a foreign topic is granted, pass the key
`grants` of that file as `kafka.grants`. The job [`Kafka grants`](service-release.md#kafka-grants)
of `service-ci.yml` compares them on each pull request of a service.

No tenant has `kafka: true` yet. [Kafka](kafka.md#turn-it-on) has the order.

## Publish and consume the library chart (S7.11)

`.github/workflows/library-chart-publish.yml` publishes the library to
`oci://ghcr.io/vilnacrm-org/charts/vilna-service` on a push to `main` that
changes `charts/vilna-service/**`, `platform/signing/cosign.pub` or the workflow.
It has no `workflow_dispatch` trigger. Committing the public key starts the
first run, so commit it last (see the owner steps); a failed run is re-run from
the Actions UI on the same commit.

The workflow is thin: it checks that the signing material exists, installs the
pinned helm and cosign, logs Helm and Docker in to `ghcr.io` (cosign reads
Docker's credentials, not Helm's), starts a scratch registry from the image
pinned in `platform/versions.yaml` and calls `scripts/library_chart_publish.py`.
It fails closed: without `COSIGN_PRIVATE_KEY`, `COSIGN_PASSWORD`,
`platform/signing/cosign.pub` and the OIDC token endpoint nothing is pushed, and
the secret key must derive exactly the committed public key.

What the helper does, in order:

1. **Deterministic package.** `helm package` stamps the build time, so the
   archive is rebuilt with sorted entries, fixed owner, group, mode and mtime and
   a gzip header without name or time; the file time is fixed (2000-01-01),
   which Helm copies into the OCI `created` annotation. The same chart gives the
   same bytes. That holds for the same Python (zlib) and Helm: an upgrade of
   either, or of the gzip level, can change the bytes of an unchanged chart, and
   then the next run for an already published version stops with `bump version`.
   Bump the version in that case.
2. **Expected manifest.** The package is pushed to the scratch registry with
   `helm push`; the digest it reports is the manifest digest this commit must
   have in the real registry (same config, layer and annotations).
3. **Lookup.** The helper asks the registry for the manifest of the version. A
   `404` with `MANIFEST_UNKNOWN` or `NAME_UNKNOWN` means absent. A `401` or `403`
   (GHCR can answer so for an absent package) is ambiguous: only the GitHub
   Packages API answering `404` then counts as absent. That cannot cause an
   overwrite: a token that cannot see the package cannot push to it either, and
   the lookup is repeated right before the push. Any other answer stops the run.
4. **Push or resume.** An absent version is pushed and must equal the expected
   digest. An existing version must have exactly the expected manifest digest,
   otherwise the run fails with `bump version`; so a manifest with an extra
   layer, another config or other annotations is never signed.
5. **Sign what is missing, then verify.** For the key signature and the keyless
   one it verifies, signs only when cosign reports no signature (`no signatures
   found`, `no matching signatures` or `no matching attestations`), and verifies
   again. Any other cosign error stops the run. A run that failed between push
   and signing therefore finishes on re-run.

A Sigstore outage while signing or verifying needs no retry loop here: the run is
resumable, so a re-run on the same commit signs only what is missing, costs seconds
and changes nothing else (the local-registry test covers it). The retries of
`service-publish.yml` exist because a failure after an image build would repeat the
whole build; a shared retry helper is not needed until a third caller wants one.

Change `charts/vilna-service/Chart.yaml` `version` with every library change.
GHCR has no tag immutability setting, so these checks and the digest are the
control.

### Tests

`tests/unit/test_library_chart_publish.py` covers the helper offline.
`.github/workflows/library-chart-publish-test.yml` runs it for real on pull
requests: the pinned helm and cosign, the pinned registry image as a throwaway
registry and a key generated in the job. Scenarios: first publish, a signing
failure followed by a re-run, a re-run on the same commit, an unchanged chart in
a later commit, a chart change without a version bump and a tampered manifest.
The job has no secrets and no write permissions and never runs on the publish
trigger. The keyless signature needs GitHub's OIDC token and cannot run there.

Only the first real publish proves: GHCR's answer for an absent package (`404`
or `401`, both handled), that the job token may call the Packages API after a
`401`, the keyless signature and its Rekor entry, and `docker login` reaching
cosign on the runner.

### Published versions

| Version | Digest | State |
| --- | --- | --- |
| 0.7.0 | `sha256:286aa4e4e4699dbdbaa4625bc80c5897672bc3ea8383620dbe90a446ee87e41d` | The first one; signed, and the package is public |
| 0.8.0 | `sha256:f599c192599aeb64b4e3d67b6fe2a4fff79f931d0575ef9fd3cfc0b9e177f572` | The one of the website and the CRM |
| 0.9.0 | `sha256:df92899a9707d96e6ab42e6a4e88a7c472ee6a54dee3e235fccc927bf0a4ba11` | Adds `kafka` |
| 0.9.1 | `sha256:b5f4060147d1d749922d2b9bcfa29d3c5abe81973d9fda18e1fc99231324f671` | Only for a service with the class `databases`; the others need no upgrade |
| 0.12.0 | `sha256:4708df543b4864fe5f8c3cfbb817e7a569d3de3fc4771c3dcbae6ea9d3f8995f` | The one of user-service |
| 0.13.0 | `sha256:c749e98e09d4971d5d1e41fc2922280ff9f83dc8cd91816ad046bdccb78c3b4a` | Only for a service with `metrics.serviceMonitor.enabled`: the platform refuses the older ServiceMonitor |
| 0.14.0 | `sha256:2d5a9725acbf3f3eb7596515677d664ad09e9b03781430ff8bbdff59ac2b94b1` | Read from GHCR on 2026-12-29. For a service with `migration` or `kafka`: [Upgrade to 0.14.0](#upgrade-to-0140) |
| 0.15.0 | In the summary of the publish job after the merge | For a service with the [gateway check](gateway-check.md) |

A published version never changes. A service moves to a newer one with a pull request of
its own. The website needs 0.8.0 or newer: with 0.7.0 its synthetic load does not fit the Gateway
of the edge.

### Upgrade to 0.14.0

The Jobs of `migration` and `kafka` get [a new name with each release](#names-of-the-hook-jobs).
Argo CD deletes them after a success, and Kubernetes deletes a failed one after a day. The new
name is longer, so `name` may have at most 44 characters with `migration` (before: 55) and at
most 42 with `kafka` (before: 50). Without both the manifests are the same as with 0.13.0.

The Job of the older version, `<name>-migrate` or `provision-<name>`, stays, because Argo CD
does not delete a hook that is no longer in the chart. Delete it by hand after the first
successful sync with 0.14.0. When the deletion hangs, a finalizer of Argo CD is still there:

```bash
kubectl -n <namespace> patch job <job> --type=merge -p '{"metadata":{"finalizers":null}}'
```

The admission policy of Kafka [admits both names](admission-policies.md#kafka-provision), so
each service can upgrade when it wants.

### Upgrade to 0.13.0

The ServiceMonitor sets `followRedirects: false` in its endpoint, which the policy
`vilna-tenancy-metrics` requires in test and prod. Without a ServiceMonitor the manifests are
the same as with 0.12.0.

### Upgrade from 0.8.0 to 0.12.0

Pin the new version and its digest. Everything new is off, and then the manifests are the
same as with 0.8.0.

### Upgrade from 0.7.0 to 0.8.0

1. Pin the version and its digest, as in
   [Consume it from a service chart](#consume-it-from-a-service-chart).
2. Remove `syntheticLoad.sectionName`; the schema refuses it. The load has a Gateway of
   its own, `syntheticLoad.gateway`, by default `edge-load` in the namespace `edge`. The
   edge must run with its load on, see [edge](edge.md).
3. An entry of `httpRoute.parentRefs` no longer needs a `sectionName`. With
   `syntheticLoad.enabled` it must not name the Gateway of the load (VS33).
4. With `analysis.enabled` two absolute limits now apply: `errorRatioCap` 0.02 and
   `latencyCapSeconds` 1. A `maxErrorRatio` above 0.02 needs a higher `errorRatioCap`,
   or the render fails (VS35). A service that is slower than 1 second at p95 needs a
   higher `latencyCapSeconds`, or its canary fails or waits for a person.
5. Leave `canary.fastRollbackMinutes` at 0.

With the analysis and the load off, the manifests are the same as with 0.7.0.

### Upgrade from 0.8.0 to 0.9.0

Pin the version and its digest. Nothing else changes: with `kafka.enabled: false`, the
default, the manifests are the same as with 0.8.0, except for the label `helm.sh/chart`. The
class `valkey` of `platformObjects` also opens port 26379, for Sentinel.

### Deferred

- The k3d half of S7.11 (a minimal render admitted and a `:latest` render denied
  by the live admission policies). Of S6.4 and S6.5 the
  [admission policies](admission-policies.md) are in `platform/`, among them the image
  list. The policies on resource requests and non-root users only warn so far, and the
  [signature check](image-signatures.md) is off. The offline admission checker below stands in
  for those until they deny.
- `vilna-platform` ("both charts" of the story) is published with S7.9, the
  umbrella chart. This workflow publishes `vilna-service` only.

### Owner steps (human only)

The complete sequence, with the commands, is in
[service-publish.md](service-publish.md#owner-key-set-up-human-only). In short,
in this order:

1. Create the GitHub environment `library-chart-publish` (deployment branches:
   `main`) before the workflow PR is merged; a missing environment is created
   without protection.
2. Generate the cosign key, store `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD` as
   secrets of that environment and keep the escrow copy.
3. Open and merge the PR that adds `platform/signing/cosign.pub` together with the
   same text in `COSIGN_PUBLIC_KEY` of `service-publish.yml` (PV015). The merge
   starts the first publish.
4. After the first successful run, open the package `charts/vilna-service` in the
   organisation packages, set its visibility to public (a package that
   `helm push` creates is private) and keep the repository linked with write
   access for Actions. An organisation policy that forbids public packages
   blocks this.
5. Record the first digest from the job summary.

### Consume it from a service chart

`Chart.yaml` of the service chart (the `website` repository):

```yaml
apiVersion: v2
name: website
type: application
version: 0.1.0
appVersion: "0.1.0"
dependencies:
  - name: vilna-service
    version: 0.8.0
    repository: oci://ghcr.io/vilnacrm-org/charts
```

Helm cannot pin a dependency by digest, so the service repository pins the
version in `Chart.yaml` and the digest next to it (for example in a
`vilna-service.digest` file), and its CI checks both before `helm dependency
build`:

```bash
cosign verify --key cosign.pub ghcr.io/vilnacrm-org/charts/vilna-service@"$DIGEST"
# helm pull prints "Pulled:" and "Digest:" on stderr, so capture both streams.
helm pull oci://ghcr.io/vilnacrm-org/charts/vilna-service --version 0.8.0 \
  --destination "$RUNNER_TEMP" > pull.log 2>&1
grep -qx "Digest: $DIGEST" pull.log
```

Use the public key committed as `platform/signing/cosign.pub`; the keyless
signature verifies with `--certificate-identity
https://github.com/VilnaCRM-Org/bootstrap-infrastructure/.github/workflows/library-chart-publish.yml@refs/heads/main`
and `--certificate-oidc-issuer https://token.actions.githubusercontent.com`.

### Admission fixtures

`scripts/platform_chart_admission.py` applies the admission rules to rendered
YAML offline. A service repository copies the one file (it needs only Python and
PyYAML) and runs

```bash
helm template website . --namespace website \
  | python3 platform_chart_admission.py check - --namespace website
```

| Rule | Denies |
| --- | --- |
| AD001 | an image that is not `repository@sha256:<64 hex>` in any container, init or ephemeral container: `:latest`, a tag, or a tag with a digest |
| AD002 | pod or container keys outside the allowlist (`sysctls`, `seLinuxOptions`, `windowsOptions`, `runtimeClassName`, `shareProcessNamespace` and so on), or values that are not restricted: `allowPrivilegeEscalation` not false, `capabilities.drop` without `ALL`, added capabilities, `privileged`, `procMount` other than `Default`, `appArmorProfile` or an AppArmor annotation other than runtime default or localhost, `runAsUser: 0`, `runAsNonRoot` not exactly true or a seccomp profile other than `RuntimeDefault` or `Localhost`. The container value wins when set, else the pod value counts |
| AD003 | `hostNetwork`, `hostPID`, `hostIPC`, `hostUsers: true`, `hostPort`, a volume type outside `configMap`, `downwardAPI`, `emptyDir`, `persistentVolumeClaim`, `projected` and `secret`, or a projected source other than `configMap`, `downwardAPI` and `secret` (no service account token) |
| AD004 | a container without a memory limit |
| AD005 | any (apiVersion, kind) pair outside an allowlist of the library's own kinds and SealedSecret, whose values only the controller of the cluster can open. A plain Secret is denied. The check does not know the service: Argo CD refuses a SealedSecret of a service with a route at the sync. Cluster-scoped kinds such as RuntimeClass and ClusterRole, Argo CD kinds and the tenancy kinds Namespace, ResourceQuota, LimitRange and NetworkPolicy are denied; `List` documents are expanded first |
| AD006 | an object outside the release namespace (a namespaced object with another namespace) |
| AD007 | RBAC outside the allowlist: a Role may grant only get, list and watch on `discovery.k8s.io` `endpointslices`; any wildcard, `nonResourceURLs`, `resourceNames` or other tuple is denied. A RoleBinding must name a `Role` present in the same render and bind only ServiceAccounts of the release namespace |
| AD008 | a `priorityClassName` other than `vilna-prod`, `vilna-batch` and `vilna-test` |
| AD009 | malformed or unrecognised structure: a wrongly typed field, a List item that is not a mapping, a workload without a pod spec, a duplicate YAML key |
| AD010 | a Service that is not ClusterIP (or headless) or has `externalIPs`, `nodePort`, `externalName` or `loadBalancerIP`; an HTTPRoute without explicit non-wildcard `hostnames`, with a parentRef other than Gateway `edge` or `edge-load` in namespace `edge`, or with both, a backend that is not a Service of the release namespace, a backend filter, or a rule filter other than the two header modifiers (so no `RequestMirror`, and no `ExtensionRef` but the Middlewares `shadow-guard` and `synthetic-guard` of the [shadow canary](shadow-canary.md)) |

Anything the checker cannot parse or does not recognise is a denial, and bad
input exits 2, never with a traceback. `--allow-tenancy-kinds` admits the four
tenancy kinds for a client cluster that renders them with
`platformObjects.enabled`. The library helper runs the rules as check LC012 over
every valid fixture render and over the built-in cases in
`scripts/platform_chart_admission_cases.py`: one valid Deployment and one case
per denial, each changing a single field. The cases are Python data, so no
manifest scanner reads insecure samples.

The cluster half of S7.11 is deferred (see above). Add it to the k3d suite when
the S6.4 and S6.5 policies land; the cases in
`platform_chart_admission_cases.py` are the manifests to apply.

### Config files (S7.14)

S7.14 is a small addition of 2026-12-22 to the runtime config of S7.8, made for the
website (S19.5). It has no entry in `epics.md` yet.

`configFiles` mounts single keys of the chart's own ConfigMap as read-only files
into the main container, with no init container. The website uses it for
`/layout/runtime-config.js`: the image holds an empty file there, and the
environment's version is mounted over it.

```yaml
vilna-service:
  config:
    RUNTIME_CONFIG_JS: 'window.__RUNTIME_CONFIG__ = JSON.parse("{...}");'  # the service chart fills this
  configFiles:
    - key: RUNTIME_CONFIG_JS                                  # a key of `config`
      mountPath: /srv/website/site/layout/runtime-config.js
```

Per entry the main container gets `volumeMounts: {name: config-files, mountPath,
subPath: <key>, readOnly: true}`. `subPath` is required because a plain
ConfigMap mount is a set of symbolic links, which static servers often refuse.
When the list is not empty the pod gets one volume `config-files` from the
ConfigMap with `defaultMode: 292` (0444) and `items` for the listed keys only.
The fixtures `values/valid/config-files.yaml` (the website's use) and
`config-files-two.yaml` show both shapes.

- A `subPath` mount does not follow ConfigMap updates. The pod template carries
  `checksum/config`, a hash of the whole `config` map, so any change to a mounted
  value changes the pod template and rolls the pods through the canary. The
  helm-unittest suite asserts the annotation for two different values.
- The ConfigMap is also the source of `envFrom`, so every key of `config`,
  including the mounted one, is an environment variable of the container too.
  Do not put a secret in `config`.
- Output for a service that does not set `configFiles` is unchanged (all 12 valid
  fixtures of 0.4.0 render byte for byte the same).
- The offline admission checker (below) admits this mount: the volume is a
  `configMap` and the mount is a read-only `subPath`. A `hostPath`, projected
  token or `csi` volume under the same name is still refused.

## Add a component

1. Add `templates/_<component>.tpl` in the library. Define
   `vilna-service.<component>`. It receives `(dict "root" . "v" <values>)`. It
   returns an empty string or one YAML document.
2. Add the template name to the `list` in `templates/_all.tpl`. The list order
   is the render order.
3. Add every new values key to `values.schema.json`, with a type and a pattern or
   enum where one fits. Add a default to `values.yaml` if one makes sense.
4. Add a helm-unittest suite in `tests/charts/vilna-service-consumer/tests/`.
5. Add fixtures in `tests/charts/vilna-service-consumer/values/valid/` and
   `values/invalid/`. Every invalid fixture starts with the line
   `# expect-error: <text>`. The text must appear in Helm's error.

A component that checks a cross-field rule adds it to `templates/_validate.tpl`
and gives it the next `VS` number, with an invalid fixture and a helm-unittest
case that asserts the exact error text.

### Closed S7.1 items

- The selector labels are a subset of the pod template labels. Tests prove it
  through the Rollout selector, the Service selector, the PDB selector and the
  spread `labelSelector`; all four equal the selector labels.
- The pod sets `automountServiceAccountToken: false` with and without a created
  ServiceAccount, so the pod never overrides `false` from the ServiceAccount.

### Notes for later stories

- S37.7 settled the header route: it is a static HTTPRoute of the chart, so the Application
  ignores nothing more than the weights.
- With `serviceAccount.create: false` the pod uses the namespace `default`
  ServiceAccount, with the token still unmounted
  (`automountServiceAccountToken: false`).
- The metrics Service port is reachable only as far as the namespace policy
  allows: platform/tenancy opens it to `observability` through `scrapePorts`.
- `serviceAccount.annotations` values are any string. The cluster-side trust
  policy stays the real control, not this schema.

## Run the checks

```bash
make test-library-chart
```

Do not run `helm unittest tests/charts/...` by hand. The consumer's
`file://` dependency path is not resolved in the repository, and no
`Chart.lock` is committed. The helper builds a staged copy: the consumer plus
an unpacked copy of the library under `charts/vilna-service`, without the
library's `ci/` directory. Helm renders from that copy only.

`make test-library-chart` runs in the `charts` Compose service. That service
mounts only what the check reads, read-only: `pyproject.toml`, `uv.lock`,
`scripts/`, `platform/`, `charts/`, `tests/charts/` and the canary query
tests, plus the output
directory `.artifacts/platform-library-chart`. `.env`, `~/.aws`, `.git` and
every other checkout-local file stay out of the container, and it gets no cloud
variables. Only that default output directory is mounted, so a run in this
service with another `--output-dir` loses its report when the container exits.
Its Compose profile keeps it out of `make start`. The helper locks
the output directory, so a second run on the same directory fails with exit
code 3. LC007 checks exactly the renders that LC006 wrote in this run, and it
fails when one of them is missing.

The helper downloads the pinned tools and checks their sha256 before it
extracts them. It needs network access to `github.com` and `get.helm.sh`. Helm
runs with its cache, config, data and plugin directories inside the output
directory. It uses a closed environment and no shell. kubeconform gets only
`PATH`, `HOME` and, when set, the proxy and CA variables (`HTTPS_PROXY`,
`HTTP_PROXY`, `NO_PROXY` in upper and lower case, `SSL_CERT_FILE`,
`SSL_CERT_DIR`) it needs to fetch
schemas.

Before it installs anything, the helper deletes `tools/`, `helm-home/`, `work/`,
`render/`, `crd-schemas/` and `kubeconform-cache/` in the output directory and recreates the
ones it needs, so stale or planted files, including cached schemas, cannot
survive. It refuses a symlink at any of those paths, and it
refuses symlinks anywhere in the consumer or library source trees (exit 3). The
output directory must not be the repository root, one of its ancestors, or
inside the library or consumer chart (exit 2). An unreadable or non-UTF-8 file that the
helper reads itself (`templates/all.yaml` and the invalid fixtures) is a tool
error (exit 3) with `report.json` written, never a traceback. Helm parses the
other chart files, such as `Chart.yaml`, so a problem there is a lint or render
finding (exit 1).
The `platformCommand` check matches `os` and `arch` without regard to case, as
Helm does. Tool-derived text in findings and `report.json` has control characters
removed and a leading `::` defused, so it cannot become a GitHub workflow
command.

The unit tests of the helper (`tests/unit/test_platform_library_chart.py`) run
without network or binaries.

### Pins

`platform/versions.yaml` pins `helm` 3.22.1, `kubeconform` 0.8.0 and
`helm-unittest` 1.3.0. The same file holds the Kubernetes version and the
schema location that kubeconform uses. The Argo Rollouts and Gateway API
`HTTPRoute` CRDs are vendored, not pinned there; see [CRD schema step](#crd-schema-step). See
[platform-versions.md](platform-versions.md) for how pins are refreshed. When a
pin bump changes Helm's error text, update the `# expect-error:` header of the
affected fixture in the same pull request.

### CRD schema step

kubeconform has no schema for the Argo Rollouts `Rollout` or the Gateway API
`HTTPRoute` kind, or for the kinds of S7.4, so LC007 builds them from vendored CRDs. The constant
`CRD_SOURCES` in `scripts/platform_library_chart.py` records the path and
sha256 of each file:

- `tests/charts/vendor/argo-rollouts-v1.10.2/rollout-crd.yaml`.
  `CRD_UPSTREAM_URL`, `CRD_UPSTREAM_TAG` and `CRD_UPSTREAM_COMMIT` record where
  it came from (tag `v1.10.2`, a 40-hex commit).
- `tests/charts/vendor/gateway-api-v1.7.0/httproute-crd.yaml`, the
  `HTTPRoute` document of the Gateway API v1.7.0 standard-channel bundle,
  verbatim, with versions `v1` and `v1beta1`. `GATEWAY_API_BUNDLE_URL`,
  `GATEWAY_API_BUNDLE_SHA256`, `GATEWAY_API_BUNDLE_DOCUMENT`, `GATEWAY_API_TAG`
  and `GATEWAY_API_CHANNEL` record the bundle. The bundle URL and sha256 equal
  the `gateway_api` pin of `tests/k3d/edge-spike/versions.json`; a unit test
  keeps them equal.

- `tests/charts/vendor/argo-rollouts-v1.10.2/analysis-template-crd.yaml`, from the
  same commit as the Rollout CRD.
- `tests/charts/vendor/prometheus-operator-v0.95.2/`: the ServiceMonitor and
  PrometheusRule CRDs. `MONITORING_CRD_DIRECTORY` records their origin. They must have
  the version that the add-on `monitoring-crds` installs.

The provenance constants are records only; nothing fetches the URLs. The parsing code lives in
`scripts/platform_library_chart_crd.py`.

Before kubeconform runs, the helper:

1. Reads the file and compares its sha256 with the recorded value. It parses the
   file only after the hash matches.
2. Checks that it is an `apiextensions.k8s.io/v1` `CustomResourceDefinition`,
   and that the group, kind and version names are valid, because they become a
   file path.
3. Writes one JSON schema per version to
   `crd-schemas/<group>/<kind lower>_<version>.json`, and closes every object
   schema with `additionalProperties: false`, except the root and objects
   marked `x-kubernetes-preserve-unknown-fields: true`. This is the rule of
   kubeconform's own converter.
4. Passes `-schema-location` for that directory to kubeconform. Core kinds
   still resolve from the pinned schemas first.

A hash mismatch, a broken CRD file or a CRD that is not JSON serializable (for
example a YAML timestamp default) is a tool error (exit 3). kubeconform does
not run and `report.json` is still written.

To refresh the CRD:

1. Download the file from the commit of the new Argo Rollouts release tag into
   a new directory `tests/charts/vendor/argo-rollouts-<version>/`. Never write
   outside `vendor/`.
2. Use a release that is at least 14 days old, as for other pins (see
   [platform-versions.md](platform-versions.md)).
3. Record the new path and its sha256 in `CRD_SOURCES`, and remove the old
   directory.
4. Run `make test-library-chart`.

When the Argo Rollouts add-on is pinned in `platform/versions.yaml`, the add-on
version and the vendored CRD version must be the same. Change both in one pull
request. To
refresh the `HTTPRoute` CRD, extract the `HTTPRoute` document verbatim from the
new standard-install bundle into `tests/charts/vendor/gateway-api-<version>/`,
and update `CRD_SOURCES`, the `GATEWAY_API_*` constants and the edge-spike pin
together.

### Outputs

Everything goes to `.artifacts/platform-library-chart/`:

| Path | Content |
| --- | --- |
| `report.json` | `checks` (one entry per rule), `findings`, `error`, `exit_code`. |
| `render/<fixture>.yaml` | Rendered output of each valid fixture. |
| `crd-schemas/` | kubeconform schemas converted from the vendored CRDs, as `<group>/<kind>_<version>.json`. They are rebuilt on every run. |
| `work/consumer` | The staged consumer. It is rebuilt on every run. |
| `tools/` | Pinned `helm`, `kubeconform` and the `helm-unittest` plugin. |
| `helm-home/` | Isolated Helm cache, config and data. |

The `Lint and test library chart` job of `PR Checks` runs the same target on pull requests and
on pushes to `main`. It uploads `report.json` as an artifact.

### Rules

Each finding prints one line: `LC0nn <file>: <message>`. The helper keeps going
after a finding, except when a tool fails. A tool, usage or file-system error
stops the run and prints `error: LC0nn <path>: <message>`, naming the active
check and its source path (for LC007 and LC011, the real `render/` directory under
`--output-dir`). It exits 3, or 2 for a usage error.

| Rule | Check |
| --- | --- |
| LC001 | Install the pinned tools. A download, checksum or plugin version error exits 3. |
| LC002 | Rebuild the staged consumer. Staging never leaves files from an earlier run. |
| LC003 | `helm lint --strict` on the library with `charts/vilna-service/ci/lint-values.yaml`. |
| LC004 | `helm lint --strict` on the staged consumer with `values/valid/minimal.yaml`. |
| LC005 | The consumer `templates/` holds only `all.yaml`, with the one include line. |
| LC006 | `helm template` succeeds for each `values/valid/*.yaml`. Any other file in `values/valid/`, such as `*.yml`, is a finding. |
| LC007 | `kubeconform -strict -summary` passes on every render that LC006 wrote in this run (a missing render is a finding), with the pinned Kubernetes version and schemas plus the converted CRD schemas (see [CRD schema step](#crd-schema-step)). The finding names the failing render file when kubeconform reports exactly one, otherwise the render directory. |
| LC011 | Runs after LC007. In every render that LC006 wrote, each `HTTPRoute` backendRef to a core Service (`kind` `Service` or absent, `group` `""` or absent) must match a `v1` Service of the same name and namespace (the route's namespace when unset) in the same render with that port number. Otherwise: `HTTPRoute <name> backendRef <service>:<port> has no matching Service port`. A render that is not YAML is a finding. |
| LC008 | Each `values/invalid/*.yaml` has the header, fails to render, and its error contains the header text. Any other file in `values/invalid/` is a finding. |
| LC009 | `helm unittest` passes on the staged consumer. |
| LC013 | Runs after LC012. In every render each workload that may have two or more pods, also through its HPA, has exactly one PodDisruptionBudget that lets a pod leave (`scripts/service_render_rules.py`, FR-37). |
| LC010 | The alias guard works: the staged `tests/charts/vilna-service-aliased-consumer` (its dependency has `alias: web`) fails `helm template` with `must not use an alias` for each `values/invalid/*.yaml`, even when those values also carry invalid top-level `vilna-service:` values. |

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | All checks passed. |
| 1 | At least one finding. |
| 2 | Usage error, such as a missing argument or a repository root without the chart. |
| 3 | A tool failed: download, checksum, staging, timeout or a binary that cannot run. |
