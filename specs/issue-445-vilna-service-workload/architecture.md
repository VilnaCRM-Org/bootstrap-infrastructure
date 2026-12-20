# Architecture: S7.2 Rollout, Service, HPA, PDB and probes (#445)

## 1. Layout

```text
charts/vilna-service/
  values.yaml                       + new defaults (section 2)
  values.schema.json                + new keys, additionalProperties false at every new object
  templates/_all.tpl                validate first, then the six components
  templates/_validate.tpl           NEW vilna-service.validate (rules VS01-VS09)
  templates/_configmap.tpl          NEW vilna-service.configmap
  templates/_service.tpl            NEW vilna-service.service
  templates/_rollout.tpl            NEW vilna-service.rollout and vilna-service.probe
  templates/_hpa.tpl                NEW vilna-service.hpa
  templates/_pdb.tpl                NEW vilna-service.pdb
  templates/_helpers.tpl            unchanged
  templates/_serviceaccount.tpl     unchanged
  ci/lint-values.yaml               unchanged (defaults fill the rest)
tests/charts/vendor/argo-rollouts-v1.10.2/rollout-crd.yaml   NEW upstream bytes
tests/charts/vilna-service-consumer/
  templates/all.yaml                unchanged (one include line)
  values/valid/                     + test-replicas.yaml, overrides.yaml, autoscaling.yaml
  values/invalid/                   + 11 fixtures (section 7)
  tests/                            S7.1 suites scoped; new suites (section 7)
scripts/platform_library_chart.py   LC007 gains the CRD schema step (section 6)
tests/unit/test_platform_library_chart.py
docs/vilna-service-chart.md
charts/vilna-service/README.md
```

No change to `Chart.yaml` versions (the library is not published yet; S7.11
owns release versioning), `platform/versions.yaml`, `scripts/platform_versions.py`,
`Makefile`, `docker-compose.yml` or the workflow. `tests/charts/` is already
mounted read-only into the `charts` Compose service and copied by the unit-test
`repo` fixture.

The vendored CRD must stay byte-exact, so no linter may ask to reformat it.
It lives under a `vendor/` directory for that reason:

- Hosted Qlty enables `yamllint` (default `indent-sequences`) and has no
  exclude for `tests/charts/crds/**`. Its global `exclude_patterns` in
  `.qlty/qlty.toml` already holds `**/vendor/**`, which covers every Qlty
  plugin (yamllint, trivy, radarlint-iac, gitleaks, trufflehog). The protected
  `.qlty/qlty.toml` is not edited.
- `make test-yaml` lints only `YAML_LINT_PATHS` (`.github/workflows`,
  `.github/actionlint.yaml`, `docker-compose.yml`, `policy`, `pulumi`,
  `.hadolint.yaml`, `.yamllint.yml`); `tests/` is not in it.
- No repository-hygiene or structural scan walks `tests/charts/`: the
  `rglob` and `os.walk` calls in `scripts/platform_tree.py`,
  `scripts/platform_versions.py` and `scripts/scaffold_infrastructure_repository.py`
  start at chart, platform or staging directories, and
  `platform_library_chart.py` stages only the consumer and the library.
- Local `make test-secrets` (gitleaks over git history) still scans the file;
  Story C runs it as an acceptance check.

## 2. Values contract

All keys sit under `vilna-service:`. Helm coalesces these defaults, validates
the result against the schema, and replaces lists instead of merging them. A
consumer removes a default map entry with `null` (research E9).

```yaml
replicas: 2                       # prod; test values set 1
revisionHistoryLimit: 3
ports:
  - name: http
    port: 8080
    protocol: TCP
metrics:
  enabled: true
  name: metrics
  port: 9090
probes:
  startup:   {path: /healthz/live,  port: http, periodSeconds: 5,  timeoutSeconds: 2, failureThreshold: 30}
  readiness: {path: /healthz/ready, port: http, periodSeconds: 5,  timeoutSeconds: 2, failureThreshold: 3, successThreshold: 1}
  liveness:  {path: /healthz/live,  port: http, periodSeconds: 10, timeoutSeconds: 2, failureThreshold: 3}
lifecycle:
  preStop:
    seconds: 10                   # sleep length, or the budget of exec.command
drainSeconds: 20
terminationGracePeriodSeconds: 45 # must be > preStop.seconds + drainSeconds
canary:
  maxSurge: 1
  steps:
    - setWeight: 20
    - pause: {duration: 60s}
    - setWeight: 60
    - pause: {duration: 60s}
topologySpread:
  whenUnsatisfiable: DoNotSchedule
autoscaling:
  enabled: false
  maxReplicas: 4
  targetCPUUtilizationPercentage: 70
resources:
  requests: {cpu: 100m, memory: 128Mi}
  limits: {memory: 256Mi}
config: {}
```

Schema (draft 2020-12; every object below sets `additionalProperties: false`
unless it is a map):

| Key | Rule |
| --- | --- |
| `replicas` | integer 1 to 10 |
| `revisionHistoryLimit` | integer 1 to 10 |
| `ports` | array, 1 to 8 items; item requires `name`, `port` |
| `ports[].name` | string, `maxLength` 15, `^[a-z](-?[a-z0-9])*$` (IANA service name: starts with a letter, no `--`) |
| `ports[].port` | integer 1 to 65535 (Service port) |
| `ports[].containerPort` | integer 1024 to 65535; optional, defaults to `port` |
| `ports[].protocol` | enum `TCP`, `UDP`; optional, defaults to `TCP` |
| `metrics` | requires `enabled` (boolean), `name` (port-name rule), `port` (1024 to 65535) |
| `probes` | requires `startup`, `readiness`, `liveness` |
| `probes.<kind>` | requires `path`, `port`, `periodSeconds` (1 to 300), `timeoutSeconds` (1 to 60), `failureThreshold` (1 to 120); optional `initialDelaySeconds` (0 to 600); `readiness` alone also allows `successThreshold` (1 to 10), because Kubernetes requires 1 for startup and liveness |
| `probes.<kind>.path` | string, `minLength` 1, `maxLength` 256, `^(/[A-Za-z0-9_~-][A-Za-z0-9._~-]*)*/?$` (the pattern alone matches the empty string, so `minLength` is required) |
| `probes.<kind>.port` | string, port-name rule (a number is rejected) |
| `lifecycle.preStop` | requires `seconds` (1 to 120); optional `exec` requires `command` (array of 1 to 32 non-empty strings) |
| `drainSeconds` | integer 0 to 300 |
| `terminationGracePeriodSeconds` | integer 1 to 600 |
| `canary` | requires `maxSurge` (integer 1 to 10) and `steps`; optional `analysis`; no `maxUnavailable` key, so it cannot be changed |
| `canary.steps` | array, 1 to 20 items; each item has exactly one key (`minProperties` 1, `maxProperties` 1) out of `setWeight` (0 to 100), `pause` (`{duration?}`, duration `^[1-9][0-9]{0,4}(s\|m\|h)$`), `analysis` (`$defs.analysisRef`) |
| `canary.analysis` | `$defs.analysisRef` (background analysis) |
| `$defs.analysisRef` | requires `templates` (1 to 8 items of `{templateName}` with the DNS-1123 label pattern); optional `args` (up to 16 items of `{name, value}`, name `^[A-Za-z0-9_-]{1,63}$`, value string) |
| `topologySpread.whenUnsatisfiable` | enum `DoNotSchedule`, `ScheduleAnyway` |
| `autoscaling` | requires `enabled` (boolean), `maxReplicas` (2 to 20), `targetCPUUtilizationPercentage` (10 to 95) |
| `resources` | requires `requests` and `limits`; `requests` requires `cpu` and `memory`; `limits` requires `memory` and allows `cpu` (security F3: a pod without a memory limit can exhaust the node) |
| CPU quantity | `^([1-9][0-9]{0,5}m\|[1-9][0-9]{0,2}(\.[0-9]{1,3})?\|0\.[0-9]{1,3})$` |
| Memory quantity | `^[1-9][0-9]{0,5}(Ki\|Mi\|Gi)$` |
| `serviceAccount.annotations` | keys are qualified names; the identity-binding keys `eks.amazonaws.com/role-arn`, `iam.gke.io/gcp-service-account` and any key starting with `azure.workload.identity/` are rejected (security F2: a service chart must not bind a cloud identity) |
| `commonLabels` keys | qualified names; the controller-owned keys `rollouts-pod-template-hash` and `pod-template-hash` are rejected because they flow into pod labels |
| `config` | map, up to 100 keys; keys `^[A-Za-z_][A-Za-z0-9_]{0,127}$`; values strings of at most 4096 characters (a YAML number is rejected) |

The existing keys (`name`, `image`, `commonLabels`, `serviceAccount`,
`global`) are unchanged. `image.tag` stays informational and is not rendered.

### Changes from the recommended design

| Recommendation | Decision | Reason |
| --- | --- | --- |
| `preStop` as `oneOf {sleep} \| {exec}` | Flat `preStop.seconds` plus optional `exec.command` | Coalescing merges the default `sleep` with a consumer `exec`, so `oneOf` fails (E10). The flat shape also gives one budget for the grace rule. |
| `ports[].targetPort` | `ports[].containerPort` | The Service `targetPort` is always the port name; a separate number key with the Service field's name would mislead. |
| `metrics.path` | Not added | No S7.2 object uses it. S7.4 adds it with the ServiceMonitor. |
| HPA on by default, `spec.replicas` always rendered | HPA opt-in (`enabled: false`); when on, `spec.replicas` is omitted and `minReplicas = replicas` | Argo CD re-applies `spec.replicas` and fights the HPA. The architecture plans fixed replicas (2 prod, 1 test) inside the NFR-23 capacity budget. AC1's "2 replicas" is then plain `spec.replicas: 2`. No separate `minReplicas` key, so no min-versus-replicas rule. |
| PDB only for 2 or more replicas, or `minAvailable` | Always rendered, `maxUnavailable: 1` | AC1 needs the PDB. With 1 replica in test, `minAvailable: 1` would block node drains by the system-upgrade controller; `maxUnavailable: 1` never blocks and keeps one pod up in prod. |
| `resources.limits` optional, only `memory` in the default | `resources.limits` and `limits.memory` required (security F3) | A missing memory limit lets one pod exhaust a 3-node k3s budget. The default sets `limits.memory: 256Mi`. |
| Any `serviceAccount.annotations` key | Identity-binding keys rejected (security F2) | `eks.amazonaws.com/role-arn`, `iam.gke.io/gcp-service-account` and `azure.workload.identity/*` would let a service chart bind a cloud identity. |
| Pod labels equal object labels | Pod template labels omit `helm.sh/chart` | The chart version changes on every library release; a pod label change would restart every service through a canary. Object metadata keeps `helm.sh/chart`. |
| `whenUnsatisfiable` open | `DoNotSchedule` default with `nodeTaintsPolicy: Honor` and `matchLabelKeys: [rollouts-pod-template-hash]`; `ScheduleAnyway` by value | On three nodes a hard spread holds the AC1 promise. `Honor` drops cordoned or tainted nodes from the count, so a drain does not leave a pod Pending. The hash key spreads each revision on its own, so a promoted revision does not end on one node. |

## 3. Validation rules (`_validate.tpl`)

`vilna-service.all` calls `include "vilna-service.validate" $ctx` before any
component. JSON Schema cannot compare two fields, so these rules use `fail`.
They run in this order; the first failure stops the render. `<effective
container port>` is `containerPort` or else `port`. Metrics rules apply only
when `metrics.enabled`.

| ID | Rule | Message after `vilna-service: ` |
| --- | --- | --- |
| VS01 | `ports[].name` unique | `ports[%d].name %q is used more than once` |
| VS02 | `ports[].port` unique per protocol (default TCP) | `ports[%d].port %d/%s is used more than once` |
| VS03 | effective container ports unique per protocol (default TCP) | `ports[%d] container port %d/%s is used more than once` |
| VS04 | effective container port at least 1024 (non-root, no capabilities) | `ports[%d] container port %d must be at least 1024; set containerPort` |
| VS05 | `metrics.name` differs from every `ports[].name` | `metrics.name %q must differ from every ports[].name` |
| VS06 | `metrics.port` differs from every `ports[].port` and every effective container port | `metrics.port %d must differ from every ports[].port and container port` |
| VS07 | each probe `port` names a `ports[]` entry whose protocol is TCP | `probes.%s.port %q must name a TCP entry of ports` (checked in the order startup, readiness, liveness) |
| VS08 | `terminationGracePeriodSeconds > lifecycle.preStop.seconds + drainSeconds` | `terminationGracePeriodSeconds (%d) must be greater than lifecycle.preStop.seconds + drainSeconds (%d)` |
| VS09 | with `autoscaling.enabled`, `maxReplicas >= replicas` | `autoscaling.maxReplicas (%d) must be at least replicas (%d)` |

The same number on TCP and UDP is allowed, as Kubernetes allows it: VS02 and
VS03 key on port plus protocol. The metrics check (VS06) compares the number
as TCP, because the metrics port is TCP. VS09 allows `maxReplicas == replicas`,
which the HPA API accepts and which the two-step HPA switch-over uses.

### What "references a downstream service" means (AC2, AC3)

A probe references a downstream service when the kubelet would send it
anywhere other than this pod, or would run a command that can. The chart
allows only an HTTP GET on a named TCP port of this container. Each form is
rejected:

| Form | Example | Rejected by |
| --- | --- | --- |
| Host field | `host: user-service` | schema, no `host` property (`additional properties 'host' not allowed`) |
| Absolute URL as path | `path: http://user-service:8080/healthz` | schema path pattern (must start with `/`) |
| Scheme-relative path | `path: //user-service/healthz` | schema path pattern (empty segment) |
| Path escape or query | `/healthz/../proxy`, `/healthz?deps=all` | schema path pattern (no `.`-leading segment, no `?`, `#`, `%`, `:`) |
| Command probe | `exec: {command: [curl, http://user-service/health]}` | schema, no `exec` property |
| Socket or gRPC probe | `tcpSocket: {host: postgres, port: 5432}`, `grpc: ...` | schema, no `tcpSocket` or `grpc` property |
| Headers | `httpHeaders: [{name: Host, value: user-service}]` | schema, no `httpHeaders` property |
| Foreign or numeric port | `port: db`, `port: 5432` | VS07 (`db` is not in `ports`), schema type (a number is rejected) |
| Probe removed | `liveness: null` | schema `required` |

The chart cannot see what the service's own handler does. A liveness handler
must not call dependencies; the doc says so, and service review owns it.

## 4. Rendering

Component order in `_all.tpl`: `serviceaccount`, `configmap`, `service`,
`rollout`, `hpa`, `pdb`. Each returns an empty string or one document, as in
S7.1. Helm then sorts the documents by kind (E1), so tests select documents by
kind, never by index. Every object has `metadata.name: <name>`,
`metadata.namespace: {{ .Release.Namespace }}` (both quoted) and
`vilna-service.labels`. Every selector is exactly `vilna-service.selectorLabels`.

ConfigMap (only when `config` is non-empty): `data` with each value quoted.

Service: `type: ClusterIP`; one port per `ports[]` entry `{name, port,
targetPort: <name>, protocol}`; then, when `metrics.enabled`, `{name:
metrics.name, port: metrics.port, targetPort: metrics.name, protocol: TCP}`.

Rollout (`argoproj.io/v1alpha1`):

```yaml
spec:
  replicas: <replicas>                 # omitted when autoscaling.enabled
  revisionHistoryLimit: <revisionHistoryLimit>
  selector: {matchLabels: <selectorLabels>}
  strategy:
    canary:
      maxUnavailable: 0                # fixed
      maxSurge: <canary.maxSurge>
      analysis: <canary.analysis>      # only when set
      steps: <canary.steps>
  template:
    metadata:
      labels: <podLabels>              # labels minus helm.sh/chart, plus commonLabels; superset of selectorLabels
      annotations:
        vilna.io/drain-seconds: "<drainSeconds>"
        checksum/config: "<sha256 of toJson config>"   # only when config is non-empty
    spec:
      serviceAccountName: "<name>"     # only when serviceAccount.create
      automountServiceAccountToken: false
      enableServiceLinks: false
      terminationGracePeriodSeconds: <terminationGracePeriodSeconds>
      securityContext: {runAsNonRoot: true, seccompProfile: {type: RuntimeDefault}}
      topologySpreadConstraints:
        - maxSkew: 1
          topologyKey: kubernetes.io/hostname
          whenUnsatisfiable: <topologySpread.whenUnsatisfiable>
          nodeTaintsPolicy: Honor
          labelSelector: {matchLabels: <selectorLabels>}
          matchLabelKeys: [rollouts-pod-template-hash]
      containers:
        - name: "<name>"
          image: "<image.repository>@<image.digest>"
          imagePullPolicy: IfNotPresent
          ports: <ports as {name, containerPort, protocol}> + metrics port
          envFrom: [{configMapRef: {name: "<name>"}}]   # only when config is non-empty
          startupProbe / readinessProbe / livenessProbe:
            httpGet: {path: "<path>", port: <port name>}
            periodSeconds, timeoutSeconds, failureThreshold
            initialDelaySeconds, successThreshold     # only when set
          lifecycle:
            preStop: {sleep: {seconds: <seconds>}}    # or {exec: {command: [...]}} when exec is set
          resources: <resources>
          securityContext:
            allowPrivilegeEscalation: false
            readOnlyRootFilesystem: true
            runAsNonRoot: true
            capabilities: {drop: [ALL]}
          volumeMounts: [{name: tmp, mountPath: /tmp}]
      volumes: [{name: tmp, emptyDir: {sizeLimit: 64Mi}}]
```

The native `sleep` action needs no binary in the image (distroless images have
no `sleep`). The `drain-seconds` annotation makes the budget visible to
reviewers and to the S7.12 harness; the service reads its own drain setting.
The `/tmp` volume lets the read-only root filesystem work for common runtimes;
S7.8 adds the runtime-config volume under another name.

HPA (`autoscaling/v2`, only when `autoscaling.enabled`): `scaleTargetRef
{apiVersion: argoproj.io/v1alpha1, kind: Rollout, name}`, `minReplicas:
<replicas>`, `maxReplicas`, one CPU `Utilization` metric, and the fixed slow
scale-down of R5: `behavior.scaleDown {stabilizationWindowSeconds: 300,
policies: [{type: Pods, value: 1, periodSeconds: 60}]}`.

PDB (`policy/v1`, always): `maxUnavailable: 1`, `unhealthyPodEvictionPolicy:
AlwaysAllow`, `selector.matchLabels: <selectorLabels>`.

Templates use no `now`, `rand*`, `uuid*` or `lookup`, so renders are
deterministic.

## 5. Zero-downtime budget

Shutdown of one pod: endpoint removal starts and the `preStop` runs
(`seconds`, default 10), then SIGTERM, then the service drains in-flight work
(`drainSeconds`, default 20). The kubelet kills at
`terminationGracePeriodSeconds` (default 45). VS08 keeps the grace strictly
above the sum. An exec `preStop` must finish within `seconds`; the kubelet does
not enforce that, so the budget is a declaration that VS08 checks.

Rollout: `maxUnavailable: 0` and `maxSurge: 1` keep every stable pod until a
canary pod is ready. Without `trafficRouting`, `setWeight` is approximated by
pod counts, so the canary runs as a surge pod (architecture line "canary runs
as a surge pod"). AnalysisRuns come from `canary.analysis` or analysis steps;
S7.4 supplies the templates and the default reference.

## 6. kubeconform for the Rollout (`scripts/platform_library_chart.py`)

Constants:

```python
CRD_SOURCES: tuple[tuple[str, str], ...] = (
    (
        "tests/charts/vendor/argo-rollouts-v1.10.2/rollout-crd.yaml",
        "1562decc7b3720c31cbe382eeb62b6fbfd236f8e81a1f98644a9774d1e7d7933",
    ),
)
CRD_SCHEMA_TEMPLATE = "{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"
```

- `Context.crd_schemas` is `<out>/crd-schemas`. `_install` removes it with the
  other stale directories (`work/`, `render/`, `kubeconform-cache/`); the
  symlink and outside-path refusals of `_reset_dir` apply.
- In LC007, after the existing missing-render check and before kubeconform,
  `_write_crd_schemas(ctx)` runs for each source: read the bytes; compare the
  sha256 with the pin before parsing; parse with `yaml.load(raw,
  Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))` (the C loader when
  present, as `scripts/platform_tree.py` `_load_index` does; the 572 KB file
  parses several times faster; both are safe loaders, and the call carries
  the same `# nosec B506 - a SafeLoader` note); a `yaml.YAMLError` becomes
  `pv.ToolError`; require `apiVersion:
  apiextensions.k8s.io/v1`, `kind: CustomResourceDefinition`, `spec.group`
  matching a DNS-1123 subdomain, `spec.names.kind` matching
  `^[A-Z][A-Za-z0-9]{0,62}$` (checked before it becomes part of a file path),
  and `spec.versions[]`
  entries with a name matching `^v[0-9]+((alpha|beta)[0-9]+)?$` and a
  mapping at `schema.openAPIV3Schema`; write
  `<crd_schemas>/<group>/<kind lower>_<version>.json` (sorted keys, indent 2)
  with `pv._write_file`. Any failure raises `pv.ToolError` naming the CRD file
  (exit 3), as a pin checksum failure does.
- `_strict(node, root)` is a pure function: for every mapping that has
  `properties`, has no `additionalProperties` and is not marked
  `x-kubernetes-preserve-unknown-fields: true`, set `additionalProperties:
  false`; the root object is left open (kubeconform's default). Lists and
  nested mappings are walked. This is the kubeconform `openapi2jsonschema`
  rule plus the preserve-unknown-fields guard.
- kubeconform argv is `pv._kubeconform_argv(...)` unchanged, then
  `-schema-location <crd_schemas>/` + `CRD_SCHEMA_TEMPLATE`, then the render
  files. Core kinds still resolve from the pinned yannh locations first.
- `yaml` is imported directly (PyYAML is already a declared dependency).

Refreshing the CRD: download the file from the release tag's commit into a
new `tests/charts/vendor/argo-rollouts-<version>/` directory (never into a
path outside `vendor/`), record the new path, version and sha256 in
`CRD_SOURCES`, remove the old directory, and keep the release at
least 14 days old (S4.1 rule). When the Argo Rollouts add-on is pinned in
`platform/versions.yaml`, the two versions must match. S7.4 adds the
AnalysisTemplate CRD as a second `CRD_SOURCES` entry.

## 7. Tests

helm-unittest suites under `tests/charts/vilna-service-consumer/tests/`
(release `RELEASE-NAME`, namespace `NAMESPACE`):

| Suite | Cases (prd.md) |
| --- | --- |
| `serviceaccount_test.yaml` (S7.1, scoped) | T22: add `documentSelector: {path: kind, value: ServiceAccount}` to every positive case; counts become 4 (minimal, full) and 3 (no ServiceAccount) |
| `schema_test.yaml` (S7.1) | T22: the one positive case gains the ServiceAccount selector; S7.2 adds T26 and T27 |
| `rollout_test.yaml` | T1, T12, T14, T16, T17, T18 |
| `probes_test.yaml` | T2 to T8 |
| `lifecycle_test.yaml` | T9, T10 |
| `ports_test.yaml` | T11 (Service and container ports) |
| `configmap_test.yaml` | T15 |
| `hpa_pdb_test.yaml` | T13, T25 |
| `values_schema_test.yaml` | T24 (unknown key at every new object level) |

Patterns (E11): absence is proven by `hasDocuments` with the exact count plus
`containsDocument` with `any: true` for every expected kind. `containsDocument`
with `not` is not used. Rule failures use `failedTemplate.errorMessage` with
the exact text (E8); schema failures use `errorPattern`.

New valid fixtures (all render and pass LC007):

- `test-replicas.yaml`: minimal plus `replicas: 1`.
- `overrides.yaml` (AC3): ports `http` 80 to container 8080 and `grpc` 9000;
  metrics `metrics` 9464; readiness path `/api/health/ready`, liveness path
  `/api/health/live`, startup path `/api/health/live`; `preStop {seconds: 15,
  exec: {command: [/bin/drain, --wait, "15"]}}`, `drainSeconds: 25`,
  `terminationGracePeriodSeconds: 60`; `config {APP_ENV: prod, LOG_LEVEL:
  info}`; `topologySpread.whenUnsatisfiable: ScheduleAnyway`; background
  analysis `error-rate` with arg `service`; steps `setWeight 50`, `pause {}`,
  analysis `latency-p95`.
- `autoscaling.yaml`: minimal plus `autoscaling {enabled: true, maxReplicas: 4}`.

New invalid fixtures (line 1 is the header; each triggers one rule only):

| File | Header text after `# expect-error: ` |
| --- | --- |
| `probe-host.yaml` | `at '/probes/liveness': additional properties 'host' not allowed` |
| `probe-url-path.yaml` | `at '/probes/liveness/path': 'http://user-service:8080/healthz' does not match pattern` |
| `probe-exec.yaml` | `at '/probes/liveness': additional properties 'exec' not allowed` |
| `probe-unknown-port.yaml` | `vilna-service: probes.liveness.port "db" must name a TCP entry of ports` |
| `liveness-missing.yaml` | `at '/probes': missing property 'liveness'` |
| `grace-too-short.yaml` | `vilna-service: terminationGracePeriodSeconds (30) must be greater than lifecycle.preStop.seconds + drainSeconds (30)` |
| `metrics-port-collision.yaml` | `vilna-service: metrics.port 8080 must differ from every ports[].port and container port` |
| `duplicate-port-name.yaml` | `vilna-service: ports[1].name "http" is used more than once` |
| `controller-label-key.yaml` | `invalid propertyName 'rollouts-pod-template-hash'` |
| `hpa-max-replicas.yaml` | `vilna-service: autoscaling.maxReplicas (2) must be at least replicas (3)` (fixture sets `replicas: 3`) |
| `canary-max-unavailable.yaml` | `at '/canary': additional properties 'maxUnavailable' not allowed` |
| `config-not-string.yaml` | `at '/config/WORKERS': got number, want string` |

Unit tests (`tests/unit/test_platform_library_chart.py`, no network, no
binaries): T19 to T21 in prd.md. An autouse fixture writes a small synthetic
CRD (group `example.com`, kind `Widget`, version `v1`, a few nested objects,
one `x-kubernetes-preserve-unknown-fields` object) into the copied repo,
computes its sha256 and monkeypatches `plc.CRD_SOURCES` to point at it, so
the roughly 46 `run()` tests do not hash and parse the 572 KB file. Only T19
(conversion of the real CRD) and T21 (the committed file's hash equals the
recorded one) use the real `CRD_SOURCES`; they opt out of the fixture with a
marker or an explicit override. The existing tests stop hard-coding the
fixture counts (`3 + 8` template calls, the three render names, `argv[-3:]`)
and derive them from the committed `values/valid` and `values/invalid`
directories, so new fixtures do not break them.

## 8. Failure and recovery

- CRD hash mismatch or a broken CRD file: exit 3, kubeconform does not run,
  `report.json` is written.
- A Helm or helm-unittest error text changes on a pin bump: LC008 or LC009
  fails with expected and actual text; update headers and patterns in the same
  pull request.
- main drift (S7.3 or S7.4 in other worktrees editing `_all.tpl`, the schema or
  the doc): rebase and re-run the battery.

## 9. Security

No credentials, no cluster, no registry. The only new external input is the
vendored CRD; it is checked against a recorded sha256 before it is parsed, and
the group and version names that become file paths are pattern-checked. The
rendered pod meets the admission baseline: digest-pinned image, requests,
non-root, read-only root filesystem, no privilege escalation, all capabilities
dropped, `RuntimeDefault` seccomp, no service-account token, no service links.
