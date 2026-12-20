# PRD: S7.2 Rollout, Service, HPA, PDB and probes (#445)

Parent traces: FR-41 (library chart renders Rollout, Service, ServiceAccount,
ConfigMap, HPA, PDB, spread, probes, `preStop`, grace), FR-43 (zero-downtime
baseline). Also R5 (slow scale-down, drain budgets) and NFR-28 (thin
templates). Epic E7, issue #319. Depends on S7.1 (PR #783).

## Functional requirements

| ID | Requirement |
| --- | --- |
| S72-FR1 | `vilna-service.all` runs `vilna-service.validate` first, then renders `serviceaccount`, `configmap`, `service`, `rollout`, `hpa`, `pdb` in that order. Each component returns an empty string or one document. The consumer template stays the one include line. |
| S72-FR2 | The values contract adds `replicas`, `revisionHistoryLimit`, `ports`, `metrics`, `probes`, `lifecycle`, `drainSeconds`, `terminationGracePeriodSeconds`, `canary`, `topologySpread`, `autoscaling`, `resources` and `config` with the defaults and schema rules of architecture section 2, including required `resources.limits` with `limits.memory` (security F3), rejected identity-binding ServiceAccount annotation keys (security F2) and rejected controller-owned `commonLabels` keys. Every new object sets `additionalProperties: false`; `config` is a map with constrained keys and string values. |
| S72-FR3 | The Rollout (`argoproj.io/v1alpha1`) has `spec.replicas` from `replicas` (omitted when the HPA is on), `revisionHistoryLimit`, `selector.matchLabels` equal to `selectorLabels`, pod template labels equal to `vilna-service.podLabels` (the standard labels without `helm.sh/chart`, plus `commonLabels` without `helm.sh/chart`), and `strategy.canary` with `maxUnavailable: 0` (fixed, no values key), `maxSurge`, `steps` from values and an optional background `analysis` reference. Steps allow exactly one of `setWeight`, `pause` or `analysis` each. |
| S72-FR4 | The pod template sets `serviceAccountName` (only when the ServiceAccount is created), `automountServiceAccountToken: false`, `enableServiceLinks: false`, `terminationGracePeriodSeconds`, pod and container security contexts (non-root, `RuntimeDefault` seccomp, no privilege escalation, read-only root filesystem, drop ALL), hostname topology spread (`maxSkew: 1`, `whenUnsatisfiable` from values, `nodeTaintsPolicy: Honor`, `matchLabelKeys: [rollouts-pod-template-hash]`), image `<repository>@<digest>` with `IfNotPresent`, container ports, resources, a `/tmp` emptyDir of 64Mi and the annotation `vilna.io/drain-seconds`. |
| S72-FR5 | Startup, readiness and liveness probes are required and default to `/healthz/live`, `/healthz/ready` and `/healthz/live` on port `http`. Each is an HTTP GET on a named TCP port of this container. A probe that references a downstream service (architecture section 3 table: `host`, absolute or scheme-relative URL, `..`, query, `exec`, `tcpSocket`, `grpc`, `httpHeaders`, a foreign or numeric port, a removed probe) is rejected by the schema or by rule VS07. Paths are overridable. |
| S72-FR6 | `lifecycle.preStop.seconds` (default 10) renders the native `sleep` action; when `lifecycle.preStop.exec.command` is set, an `exec` action renders instead and `seconds` is its budget. Rule VS08 requires `terminationGracePeriodSeconds` (default 45) to be greater than `preStop.seconds + drainSeconds` (default 20). |
| S72-FR7 | The Service is `ClusterIP` with one port per `ports[]` entry (`targetPort` is the port name) plus the metrics port when `metrics.enabled`. The container declares the same ports (`containerPort` defaults to `port`). Rules VS01 to VS06 reject duplicate names, Service ports and container ports, container ports under 1024, and a metrics name or port that collides with `ports[]`. |
| S72-FR8 | A ConfigMap named `<name>` renders only when `config` is non-empty. The container then gets `envFrom` with that ConfigMap and the pod template gets `checksum/config` (sha256 of the config as JSON), so a config change rolls the pods. |
| S72-FR9 | With `autoscaling.enabled` (default `false`), an `autoscaling/v2` HPA targets the Rollout with `minReplicas = replicas`, `maxReplicas`, a CPU utilisation target and the fixed slow scale-down (`stabilizationWindowSeconds: 300`, one pod per 60 seconds). Rule VS09 requires `maxReplicas >= replicas`. |
| S72-FR10 | A `policy/v1` PDB always renders with `maxUnavailable: 1`, `unhealthyPodEvictionPolicy: AlwaysAllow` and the selector labels. |
| S72-FR11 | Default values are the prod profile (2 replicas). Setting `replicas: 1` gives the test profile: 1 replica and the same PDB, which does not block node drains. |
| S72-FR12 | LC007 validates the Rollout. The helper verifies the vendored Argo Rollouts v1.10.2 CRD (`tests/charts/vendor/argo-rollouts-v1.10.2/rollout-crd.yaml`, under a `vendor/` path that Qlty excludes, so it stays byte-exact) against its recorded sha256, parses it with the C safe loader when available, converts it to a strict JSON schema in `<out>/crd-schemas/`, and adds one local `-schema-location` after the pinned ones. `platform/versions.yaml`, the PV rules and `platform_versions._kubeconform_argv` stay unchanged. |
| S72-FR13 | The S7.1 deferrals are closed: `selectorLabels` equals the Rollout `spec.selector.matchLabels`, the Service selector, the PDB selector and the spread `labelSelector`, and is a subset of the pod template labels; the pod-level `automountServiceAccountToken` is `false` with and without a created ServiceAccount. |
| S72-FR14 | `docs/vilna-service-chart.md` documents the new keys, the defaults as the zero-downtime budget, the rules VS01 to VS09, the downstream-probe definition, the test profile, the CRD schema step and its refresh, and notes for S7.3, S7.4 and S37.x. |
| S72-FR15 | Every S7.1 fixture and helm-unittest case still passes. S7.1 positive cases are scoped to the ServiceAccount with `documentSelector`; document counts are updated; no assertion is removed. |

## Non-functional requirements

| ID | Requirement |
| --- | --- |
| S72-NFR1 | Thinness (NFR-28): the consumer template is unchanged and LC005 passes. |
| S72-NFR2 | Strict contract: no new object accepts unknown keys; every rule failure names the key path and the values involved. |
| S72-NFR3 | Determinism: templates use no `now`, `rand*`, `uuid*` or `lookup`. |
| S72-NFR4 | Quality: changed Python keeps 100 percent line and branch coverage and passes ruff, ty, radon/xenon and the other `make test-quality` gates. |
| S72-NFR5 | Supply chain: the CRD is the upstream file at the v1.10.2 tag commit, at least 14 days old at adoption, verified by sha256 before parsing; no network is used for CRD schemas. |
| S72-NFR6 | No live infrastructure, no registry push, no cloud credentials; no workflow, Makefile or Compose change. |
| S72-NFR7 | Admission fit: the default render meets the S6.x pod rules (digest pin, requests, non-root, read-only root filesystem). |
| S72-NFR8 | Compatibility: every rendered field is accepted by the pinned Kubernetes 1.34.0 strict schemas or the converted Rollout CRD schema (kubeconform `-strict`). |

## Test cases

Fixture paths are under `tests/charts/vilna-service-consumer/values/`. "U" is
a helm-unittest case; "F" is an LC006 or LC008 fixture.

| Case | Requirement | Type | Given / When / Then |
| --- | --- | --- | --- |
| T1 | AC1, FR3, FR4, FR6, FR10 | positive (U, F) | `valid/minimal.yaml` renders exactly 4 documents (ServiceAccount, Service, Rollout, PDB); Rollout `spec.replicas: 2`, `maxUnavailable: 0`, `maxSurge: 1`, the default steps; spread on `kubernetes.io/hostname` with `maxSkew: 1`, `DoNotSchedule`, `nodeTaintsPolicy: Honor`, the hash key; grace 45, `preStop.sleep.seconds: 10`, annotation `vilna.io/drain-seconds: "20"`; PDB `maxUnavailable: 1`, `AlwaysAllow`. |
| T2 | AC2, FR5 | negative (U, F) | `invalid/probe-host.yaml` (liveness `host: user-service`) fails with `additional properties 'host' not allowed`. |
| T3 | AC2, AC3, FR5 | negative (U, F) | `invalid/probe-url-path.yaml` (liveness path `http://user-service:8080/healthz`) fails at `/probes/liveness/path`. |
| T4 | AC3, FR5 | negative/boundary (U) | paths `//user-service/healthz`, `/healthz/../proxy`, `/healthz?deps=all`, `/a:b`, the empty string (`minLength`) and a 257-character path fail; `/`, `/healthz/live/` and a 256-character path pass. |
| T5 | AC2, FR5 | negative (U, F) | liveness `exec` (`invalid/probe-exec.yaml`), `tcpSocket`, `grpc` and `httpHeaders` fail with `additional properties '<key>' not allowed`; readiness and startup reject `host` too. |
| T6 | AC2, FR5 | negative (U, F) | liveness `port: db` (`invalid/probe-unknown-port.yaml`) fails with the VS07 message; `port: 5432` fails with `got number, want string`; a probe on a UDP entry fails with VS07; a probe on the metrics port name fails with VS07. |
| T7 | FR5 | negative (U, F) | `liveness: null` (`invalid/liveness-missing.yaml`) fails with `missing property 'liveness'`; `startup: null` and `readiness: null` fail likewise; `successThreshold` on liveness fails with `additional properties 'successThreshold' not allowed`. |
| T8 | AC3, FR5, FR6, FR7 | positive (U, F) | `valid/overrides.yaml`: the three probe paths are the overrides and the unchanged probe fields keep their defaults; `preStop.exec.command` is `[/bin/drain, --wait, "15"]` and `preStop.sleep` is absent; Service ports are `http` 80 to `http`, `grpc` 9000 to `grpc`, `metrics` 9464 to `metrics`; container ports are 8080, 9000 and 9464. |
| T9 | AC1, FR6 | boundary (U, F) | grace equal to `preStop.seconds + drainSeconds` (`invalid/grace-too-short.yaml`, 30) fails with the VS08 message; grace 31 passes; with `exec` and `seconds: 30`, `drainSeconds: 20`, grace 45 fails (the exec budget counts). |
| T10 | FR6 | negative (U) | `preStop.sleep` (unknown key) fails; an empty `exec.command` fails with `minItems`; `preStop.seconds: 0` and `121` fail. |
| T11 | FR7 | negative/positive (U, F) | duplicate names (`invalid/duplicate-port-name.yaml`), duplicate Service ports and duplicate effective container ports (keyed by port and protocol, so TCP and UDP may share one number; the message names `port/protocol`), container port 80 without `containerPort`, metrics name `http`, metrics port 8080 (`invalid/metrics-port-collision.yaml`), name `HTTP_1`, a 16-character name, `--` in a name, and `ports: []` each fail with their message; `metrics.enabled: false` removes the metrics port from the Service and the container. |
| T12 | FR3 | negative/positive (U, F) | `canary.maxUnavailable: 1` (`invalid/canary-max-unavailable.yaml`) fails; a step with two keys fails with `maxProperties`; `setWeight: 101` and `pause.duration: 1d` fail; `valid/overrides.yaml` renders `canary.analysis.templates[0].templateName: error-rate`, its `args`, and an analysis step. |
| T13 | FR9 | positive/negative (U, F) | `valid/autoscaling.yaml` renders 5 documents; the Rollout has no `spec.replicas`; the HPA has `minReplicas: 2`, `maxReplicas: 4`, CPU target 70, `scaleTargetRef` kind `Rollout` and the scale-down behaviour; `invalid/hpa-max-replicas.yaml` (`replicas: 3`, `maxReplicas: 2`) fails with the VS09 message; `maxReplicas == replicas` renders. |
| T14 | FR11 | positive (U, F) | `valid/test-replicas.yaml`: Rollout `spec.replicas: 1`; the PDB is present with `maxUnavailable: 1`. |
| T15 | FR8 | positive/negative (U, F) | with `config`, a ConfigMap renders with quoted string data, the container has `envFrom` to `<name>`, and `checksum/config` equals the expected sha256; without `config` there is no ConfigMap, no `envFrom` and no checksum; `invalid/config-not-string.yaml` fails with `got number, want string`; a key `9BAD` fails. |
| T16 | FR13 (S7.1 T8) | positive (U) | with `valid/full.yaml`: Rollout `spec.selector.matchLabels`, Service `spec.selector`, PDB `spec.selector.matchLabels` and the spread `labelSelector.matchLabels` all equal `{app.kubernetes.io/name: website, app.kubernetes.io/instance: RELEASE-NAME}`; they are a subset of the pod template labels (`isSubset`); `team: platform` is on the pod template and not in any selector; `helm.sh/chart` is on no pod template (also when set in `commonLabels`). |
| T17 | FR13 (S7.1 note) | positive (U) | pod `automountServiceAccountToken` is `false` with `minimal.yaml` and with `no-serviceaccount.yaml`; with `serviceAccount.create: false` there is no `serviceAccountName`. |
| T18 | FR4, NFR7 | positive (U) | image is `ghcr.io/vilnacrm-org/website@sha256:...` even when `image.tag` is set (`full.yaml`); `IfNotPresent`; requests and limits as defaults; the pod and container security contexts; `/tmp` emptyDir 64Mi; `enableServiceLinks: false`. |
| T19 | FR12, NFR8 | conformance | LC007 passes with `-strict` on every valid render, including the Rollout of each; the converted schema sets `additionalProperties: false` on the Rollout `spec`, pod template `spec` and container items (unit test on the real CRD, one of the two tests that use the real `CRD_SOURCES`), and leaves the root and `x-kubernetes-preserve-unknown-fields` objects open. |
| T20 | FR12, NFR5 | negative (unit) | a CRD whose bytes differ from the recorded hash, a missing CRD file, a non-CRD document, a CRD without versions or schema, a group or version name that fails its pattern, a `spec.names.kind` that fails `^[A-Z][A-Za-z0-9]{0,62}$` (for example `../Rollout`), and invalid YAML each exit 3 with `report.json` written and no kubeconform call (each case builds on the small synthetic CRD fixture with its own hash, not the 572 KB file); a stale file in `crd-schemas/` is removed; a symlink at `crd-schemas/` is refused. |
| T21 | FR12 | unit | kubeconform argv is the unchanged `pv._kubeconform_argv` output, then `-schema-location <out>/crd-schemas/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json`, then the renders (synthetic fixture); with the real `CRD_SOURCES`, every path starts with `tests/charts/vendor/` and the committed CRD file hashes to the recorded sha256. |
| T22 | FR15 | regression (U, F) | every S7.1 case (T1 to T18 of #444) passes in its scoped form; every committed invalid fixture fails with its header; LC006 renders all six valid fixtures. |
| T23 | NFR3 | static | `grep -nE '\bnow\b|rand|uuid|lookup' charts/vilna-service/templates/*.tpl` prints nothing. |
| T24 | FR2, NFR2 | negative (U) | an unknown key fails at each new object: `ports[0]`, `metrics`, `probes`, `probes.liveness`, `lifecycle`, `lifecycle.preStop`, `lifecycle.preStop.exec`, `canary`, `canary.steps[0].pause`, `canary.analysis`, `canary.analysis.templates[0]`, `topologySpread`, `autoscaling`, `resources`, `resources.requests`, `resources.limits`. |
| T25 | FR10 | positive (U) | the PDB renders with `maxUnavailable: 1` for 1, 2 and HPA-managed replicas, and its selector equals `selectorLabels`. |
| T26 | FR2 | negative (U, F) | `commonLabels` keys owned by the controller (`rollouts-pod-template-hash`, `pod-template-hash`; fixture `invalid/controller-label-key.yaml`) fail the schema with `invalid propertyName`; malformed label keys are covered by S7.1 T17; a prefixed key such as `example.com/pod-template-hash` is accepted. |
| T27 | FR2, NFR2 | negative (U, F) | security F2: the ServiceAccount annotation keys `eks.amazonaws.com/role-arn`, `iam.gke.io/gcp-service-account` and any `azure.workload.identity/` key fail with `invalid propertyName` (`invalid/sa-identity-annotation.yaml`); security F3: `resources.limits: null` and `resources.limits.memory: null` fail with `missing property` (`invalid/limits-null.yaml`, `invalid/limits-memory-null.yaml`); a `null` for a defaulted key fails with `missing property '<key>'` instead of dropping the default (`invalid/replicas-null.yaml`, `resources-null.yaml`, `prestop-null.yaml`, `topology-null.yaml`). |

## Risks and mitigations

- Argo Rollouts add-on version may differ from the vendored CRD: the doc and the
  readiness record the alignment duty; refresh both in one pull request.
- `DoNotSchedule` can leave a surge pod Pending on a full node, which stalls a
  release but keeps the old pods serving; `ScheduleAnyway` is one value away.
- With the HPA on, a new Rollout starts at 1 replica until the HPA acts;
  documented.
- The chart cannot inspect the service's liveness handler; documented as a
  service-review duty.
- Resource limits below requests are not caught at render time (the API
  server rejects them at apply).
