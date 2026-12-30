# Platform tenancy

`platform/tenancy/` is a local Helm chart that gives every service its two
namespaces (`<name>` and `<name>-test`) with default-deny network policies,
egress classes, a ResourceQuota, a LimitRange and Pod Security `restricted`.
One catalog file per service, `platform/tenancy/tenants/<name>.yaml`, is the
only input. The ApplicationSet `tenancy` renders the chart once per catalog file
into Application `tenancy-<name>` (project `platform-tenancy`).
`scripts/platform_tenancy.py` checks the catalog and the render offline
(TN001-TN017), generates the tenant AppProjects, and runs the e2e tenancy phase.

## Catalog file

```yaml
# platform/tenancy/tenants/website.yaml
tenant:
  name: website         # equals the file stem; a DNS label of at most 45 characters
  team: web
  ingress:
    from: edge          # edge | api-gateway
    ports: [8080]       # 1-4 TCP ports; 8081 is reserved for the gateway control port
  scrapePorts: []       # 0-4 TCP ports that observability may scrape; 8081 only with gateway: true
  egress: []            # subset of: observability, flags, kafka, valkey, valkey-history, databases, mail, logs, gateway-control, external
  kafka: false          # true adds the projects and the second Application for Kafka, see below
  gateway: false        # true only for api-gateway (ingress.from must be edge)
  size: small           # a key of sizes in platform/tenancy/values.yaml
  deploy:               # optional; without it the service is deployed nowhere
    test: false
    prod: false
  syntheticLoad:        # optional; which environments may run the load of a canary
    test: true
    prod: false
    continuousTest: false # optional; true admits the load all the time, in test only
  shadow:               # optional; which environments may run the shadow canary
    test: false
    prod: false
```

A file may hold only the key `tenant`, so a tenant cannot override `classes`,
`sizes` or `cluster`. Names may not end in `-test` or `-kafka`, may not start
with `addon-` or `platform-`, and may not be a reserved platform namespace or an
add-on directory name (TN001). The reserved names include the k3s and system
namespaces `default`, `kube-public`, `kube-node-lease` and `local-path-storage`
(and every `kube-*` name). Every entry of `platform/tenancy/tenants/` must be a
regular top-level `*.yaml` file: a subdirectory, a `.yml` file, a symlink or any
other file fails TN001.

`kafka: true` gives the service its projects and its second Application in the namespace of
Kafka ([Service discovery](#service-discovery)). A unit test refuses it for a deployed service in
an environment where the add-on `kafka` is off ([Kafka](kafka.md#turn-it-on)).

## What each namespace gets

| Object | Rule |
| --- | --- |
| Namespace | labels `vilna.io/service`, `vilna.io/env` (`prod` or `test`), `vilna.io/team`, `vilna.io/tier=service`, `policy.sigstore.dev/include=true` and PSA `enforce`, `audit`, `warn` = `restricted`; annotation `argocd.argoproj.io/sync-options: Prune=false,Delete=false`, so removing a tenant from git never deletes a namespace. The pair `vilna.io/service` + `vilna.io/env` selects exactly one namespace. |
| NetworkPolicy `default-deny` | all pods, Ingress and Egress, no rules |
| NetworkPolicy `allow-dns` | egress to CoreDNS in `kube-system` on UDP and TCP 53 |
| NetworkPolicy `allow-same-namespace` | ingress and egress inside the namespace only |
| NetworkPolicy `ingress-edge` or `ingress-api-gateway` | from namespace `edge`, or from `api-gateway` of the same env, on `ingress.ports` |
| NetworkPolicy `ingress-observability` | from `observability` on `scrapePorts` (only when set). The gateway may name 8081 there, because `iam-control` has its metrics on its control port |
| NetworkPolicy `ingress-gateway-control` | gateway only: TCP 8081 from pods labelled `vilna.io/egress-gateway-control: "true"` in namespaces with `vilna.io/tier=service` and the same `vilna.io/env` |
| NetworkPolicy `egress-services` | gateway only: to TCP 8080 of the namespaces with `vilna.io/tier=service` and the same `vilna.io/env`. Each service lets the gateway in with its own `ingress-api-gateway`. With `syntheticLoad` for the environment it leaves out the load pods |
| NetworkPolicy `egress-<class>` | one per class in `egress`, selecting only pods that carry the class label |
| NetworkPolicy `egress-synthetic-load` | only with `syntheticLoad` for the environment: pods labelled `vilna.io/egress-synthetic-load: "true"` reach Traefik in `edge` on TCP 8001. `allow-same-namespace` then leaves these pods out, so they reach that port and DNS and nothing else. It is no egress class, and it needs `ingress.from: edge` (TN001). Every cluster renders the same catalog, so `test: true` also adds it to `<name>-test` on the prod cluster, where nothing runs. |
| RoleBinding `edge-traefik` | only with `ingress.from: edge`: binds Traefik of the [edge](edge.md) to the ClusterRole `edge-traefik-<env>`, which reads routes, Services, ConfigMaps and Secrets of the namespace. The edge creates that role only for its own environment and only while it is on; without the role the binding grants nothing. |
| ConfigMap `databases-ca`, `kafka-ca`, `valkey-ca` | the public certificate of the authority of that store, key `ca.crt`, for a tenant whose egress reaches the store. It comes from `authorities` in `platform/tenancy/values.yaml`, per environment; while that is empty there is no ConfigMap. Only public CA certificates are accepted (TN017). The names are reserved: a service chart must not create them. |
| ResourceQuota `tenancy` | `requests.cpu`, `requests.memory`, `limits.memory`, `requests.storage`, `persistentvolumeclaims`, `requests.ephemeral-storage`, `limits.ephemeral-storage`, `count/configmaps`, `count/secrets`, `count/services`, `count/jobs.batch` and `pods` from `sizes`; `services.loadbalancers` and `services.nodeports` are `"0"` |
| ResourceQuota `deny-other-priority` | test namespaces only: `pods: "0"` scoped to PriorityClass `NotIn [vilna-test]`; every test pod must name `vilna-test` (an unclassed pod has the class `""` and is refused) |
| ResourceQuota `deny-platform-priority` | prod namespaces only: `pods: "0"` scoped to PriorityClass `In [vilna-platform, system-cluster-critical, system-node-critical]` |
| LimitRange `tenancy` | container default requests (cpu, memory, ephemeral-storage), default limits (memory, ephemeral-storage) and a memory and ephemeral-storage maximum |

### The load all the time

With `syntheticLoad.continuousTest: true` the project `<name>-test` also lists the kind
`batch/CronJob`. Nothing else changes, and the project `<name>` of prod never lists it. There is
no such key for prod: every other key under `syntheticLoad` fails TN001, and so does
`continuousTest: true` without `test: true`. TN011 compares both generated projects with the
catalog, so nobody can add the kind by hand. The admission policy
[`vilna-tenancy-load-cronjobs`](admission-policies.md#the-cronjob-of-the-load) admits no other
CronJob than the load, and [one of user-service](admission-policies.md#the-cronjob-of-user-service). The website has it on.

The size `small` holds it in test without a change. This is the fullest moment for the website:
a canary, its load Job, and the two minutes in which two hourly Jobs overlap.

| | Requests CPU | Requests memory | Limits memory | Pods | Jobs |
| --- | --- | --- | --- | --- | --- |
| Website, stable and canary: 2 pods | 50m | 128Mi | 256Mi | 2 | 0 |
| Load, 2 pods of the CronJob and 1 of the canary | 150m | 192Mi | 384Mi | 3 | 3 |
| Finished Jobs that are kept | 0 | 0 | 0 | 0 | 2 |
| Together | 200m | 320Mi | 640Mi | 5 | 5 |
| Quota | 500m | 512Mi | 1Gi | 10 | 20 |

The five pods request 320Mi of ephemeral storage and have limits of 1280Mi, of 1Gi and 2Gi. A
service with other values must do this sum again: two pods of the website may become four pods with
the 100m and 128Mi that the chart sets by default, and those alone use 512Mi.

**Follow-up:** the tenant catalog must know its cluster before anything runs in a
`<name>-test` namespace of the prod cluster. Today every cluster renders the same objects.

### The shadow canary

`shadow: {test: true}` gives `<name>-test` the two Middlewares `shadow-guard` and `synthetic-guard`. They ask the guard
of the edge about the token of a request ([Shadow canary](shadow-canary.md)). It needs `ingress.from: edge`, and the
guard must be on in that environment. The service itself cannot write a Middleware, so it cannot replace the guard. It
could still render a route to its own canary without the guard. That shows only its own new version.

### Size table (`sizes.small`)

All keys are required for every size and env (TN010). CPU and memory are
unchanged; S4.9 rechecks them against the node budget.

| Key | Field | test | prod |
| --- | --- | --- | --- |
| `storage` | `requests.storage` | 5Gi | 20Gi |
| `pvcs` | `persistentvolumeclaims` | 2 | 4 |
| `ephemeral` | `requests.ephemeral-storage` | 1Gi | 2Gi |
| `ephemeralLimit` | `limits.ephemeral-storage` | 2Gi | 4Gi |
| `configmaps` | `count/configmaps` | 20 | 40 |
| `secrets` | `count/secrets` | 20 | 40 |
| `services` | `count/services` | 10 | 10 |
| `jobs` | `count/jobs.batch` | 20 | 20 |
| `defaultEphemeral` | LimitRange default request | 64Mi | 64Mi |
| `defaultEphemeralLimit` | LimitRange default limit | 256Mi | 256Mi |
| `maxEphemeral` | LimitRange maximum | 1Gi | 2Gi |

The LimitRange default fills `limits.ephemeral-storage` for containers that set
none, so the quota can track it.

#### Jobs in a namespace

`count/jobs.batch` also counts finished Jobs, which use no CPU and no memory. When a hook Job
has [a new name with each release](vilna-service-chart.md#names-of-the-hook-jobs), the Jobs of
failed releases stay beside each other until their `ttlSecondsAfterFinished` is over. The
fullest namespace is `user-service-test`. Its chart has its own hook Jobs, and once they get new
names too, it needs:

| | Jobs, at most |
| --- | --- |
| The reaper CronJob: 1 that runs, 1 that succeeded and 3 that failed | 5 |
| Each failed release that is kept for an hour: the migration, the registration of the OAuth client and three gate Jobs | 5 |
| The next release | 5 |

With 10, one release that fails in its last gate is enough to refuse a Job of the next one, and
then the reaper cannot start either. With 20, two failed releases in one hour leave room for
exactly the third.

## Scheduling priority (S38.5)

Four PriorityClasses ship with the Argo CD add-on
(`platform/addons/argocd/templates/priorityclasses.yaml`, static manifests, no
template actions) so they exist in the first-boot apply and are synced by Argo CD itself. Each carries `argocd.argoproj.io/sync-options:
Prune=false,Delete=false`, so neither an automatic prune (a removed template)
nor an Application deletion deletes a class that running pods still name;
`value` is immutable, so a new value needs a new class name. No
class is `globalDefault`: a pod without a class has priority 0.

| Class | value | preemptionPolicy | Used by |
| --- | --- | --- | --- |
| `vilna-platform` | 1000000 | PreemptLowerPriority | platform add-ons and the data tier opt in; Argo CD in phase 2 |
| `vilna-prod` | 0 | PreemptLowerPriority | prod services |
| `vilna-batch` | -1000 | Never | prod batch Jobs |
| `vilna-test` | -10000 | Never | every pod in a test namespace |

`vilna-prod` is 0 on purpose: it equals every unclassed platform pod (k3s
add-ons, data tier before it opts in), so a prod service never preempts a
platform component, while it still preempts batch and test. Test and batch are
negative and `Never`: they preempt nothing and the kubelet ranks them first for
eviction under memory pressure. k3s CoreDNS and metrics-server keep
`system-cluster-critical`. `scripts/platform_tree.py check` (PT013) pins the
strict order, the reviewed values (1000000, 0, -1000, -10000), the `Never`
policies, `globalDefault: false` and the annotation,
and, with `--helm`, that the PriorityClass objects of the rendered Argo CD
chart equal exactly the reviewed four (`make test-platform-tenancy` runs it).
`scripts/platform_tenancy.py check` (TN010) fails when a class above
`vilna-prod` is not in the prod `deny-platform-priority` list. A
service sets its class through the optional `priorityClassName` of the
[vilna-service chart](vilna-service-chart.md).

Nothing here touches a platform namespace: the quotas and policies live only in
catalog tenant namespaces.

Documented caveats:

- The kubelet ranks eviction candidates first by usage above requests, then by
  priority. A prod pod above its requests can go before a test pod within its
  requests; "test first" holds inside each group. Services keep requests honest
  through the LimitRange defaults and S4.9 sizing.
- `vilna-platform` (PreemptLowerPriority) may preempt prod pods and also
  unclassed platform pods (for example Sealed Secrets, or the data tier until
  it opts in), because those run at priority 0. Platform add-ons should opt
  into `vilna-platform`. This matters most on the one-node rehearsal cluster.
- The e2e rejection of an over-quota test pod is an admission-only control: the
  pod never reaches the scheduler, so it cannot prove that nothing is
  preempted. Preemption safety comes from `vilna-test` and `vilna-batch`
  having `preemptionPolicy: Never` and from the class order.

Rollout order: Argo CD syncs the classes (Application `argocd`) and the tenant
quotas (Applications `tenancy-<name>`) independently, in either order. Until a
tenant's `deny-other-priority` and `deny-platform-priority` exist, a pod created
in that tenant's namespaces could name `vilna-platform`, and a later quota
rejects only new pods. Phase 1 merges before any service Application deploys
into a tenant namespace (S8.1), so no tenant workload can use that window. If
tenant workloads already run when a new class is added, sync the
`tenancy-<name>` Applications before the `argocd` Application and confirm the
quotas exist (`kubectl get resourcequota -A`) before the class is synced.

Two-phase rollout: phase 1 (issue 753) ships the four classes only. Phase 2
(issue 809, after Argo CD has synced the classes on every cluster) sets
`argo-cd.global.priorityClassName: vilna-platform`. Doing it in one step would
also class the upstream `redis-secret-init` Job, a Helm pre-install and
pre-upgrade hook that Argo CD runs as PreSync, before the Sync-phase classes
exist, so on a running cluster it would wait on a missing class and block the
upgrade.

Load-test window: heavy k6 load tests run only between 01:00 and 05:00 UTC daily,
as Jobs in test namespaces at `vilna-test` priority. The window does not apply to the
synthetic load of the chart `vilna-service` (S9.9, issue 476): a few requests per
second at `vilna-test` priority, in test and, during a canary only, in prod (agreed
by the owner on 2026-12-22). The k6 run in the window with the prod probes (FR-106
acceptance) is not done yet: [how to measure it](vilna-service-chart.md#measure-prod-in-the-load-test-window).

Namespace selectors use `kubernetes.io/metadata.name`; no ingress rule uses an
`ipBlock`. A test namespace never names a prod namespace and the reverse
(shared: `databases`, `edge`, `observability`, `kube-system`). Data-plane class
namespaces get the `-test` suffix in the test env (`flags-test`, `kafka-test`,
`valkey-test`, `api-gateway-test`). `databases` has none: it is the namespace of an
add-on, which has the same name in every cluster, and each cluster has one environment.

## Egress classes and pod labels

Pods opt in with labels; the platform keeps the only copy of the rules.

| Class | Pod label | Destination |
| --- | --- | --- |
| DNS (always) | none | CoreDNS, 53 |
| `observability` | `vilna.io/egress-observability: "true"` | `observability` 8428, 9428 |
| `flags` | `vilna.io/egress-flags: "true"` | `flags[-test]` 1031 |
| `kafka` | `vilna.io/egress-kafka: "true"` | `kafka[-test]` 9093 |
| `valkey` | `vilna.io/egress-valkey: "true"` | `valkey[-test]` 6379, 26379 (Sentinel) |
| `valkey-history` | `vilna.io/egress-valkey-history: "true"` | `valkey[-test]` 6379, 16379 |
| `databases` | `vilna.io/egress-databases: "true"` | `databases` 5432 |
| `mail` | `vilna.io/egress-mail: "true"` | `mail-test` 1025, 8025: the [mail catcher](backend-launch.md#the-mail-catcher). In prod `mail`, which does not exist |
| `logs` | `vilna.io/egress-logs: "true"` | `logs` 9428, the [log store](backend-launch.md#the-log-store) of the cluster, shared by both environments as `observability` is. Only `api-gateway` has it |
| `gateway-control` | `vilna.io/egress-gateway-control: "true"` | `api-gateway[-test]` 8081 (route-register Job) |
| `gateway-check` | `vilna.io/egress-gateway-check: "true"` | `api-gateway[-test]` 8080 (Job of the [gateway check](gateway-check.md)). Only the gateway of test admits it, with `ingress-gateway-check`. `user-service` and `api-gateway` have it |
| `external` | `vilna.io/egress: external` | `0.0.0.0/0` on TCP 443 and 587, except `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `169.254.0.0/16`, `100.64.0.0/10` (CGNAT) and the node CIDRs |

`169.254.0.0/16` (including the metadata address `169.254.169.254`) is denied
everywhere: no rendered rule may allow it, and no IPv6 block exists (TN008). The
class table lives in `platform/tenancy/values.yaml` and must equal the constants
in `scripts/platform_tenancy.py` (TN007), so a port change needs both edits in
one reviewed change. The external `except` list is compared for exact equality
(TN008), so the `100.64.0.0/10` entry cannot be dropped or reordered silently.

`cluster.nodeCidrs` lists the four node public `/32`s (main-1..3 and
rehearsal-1, S1.8), appended after the reserved ranges, so the external class
cannot reach the node public IPs. A node IP change needs this list updated in
the same reviewed change: RI012 refuses a reinstall when the list and the
discovered node IPs disagree.

## Rendering like Argo CD

The checker renders each tenant as Argo CD does: `helm template tenancy-<name>
platform/tenancy --namespace <name> --kube-version <pinned k3s version>`, with
the version taken from `tools.k3d.node_image.tag` in `platform/versions.yaml`
(`v1.34.13-k3s1` gives `1.34.13`). Templates must not depend on anything that
differs between that render and the controller's, so TN002 is an allow-list
over every file under `platform/tenancy/templates/`. An action may use
`.Values`, `.Release.Name`, variables declared in the same file, a bare `.` only
inside a `define` body or a `range`/`with` block (as `{{ . }}`, a `range`/`with`
operand or the context argument of `include`/`template`; never `. |` and never
at file level), and a fixed function set
(`include`, `quote`, `nindent`, `indent`, `index` on values, `default`, `eq`,
`ne`, `and`, `or`, `not`, `printf`, `list`, `dict`, `hasKey`, `empty`,
`trimSuffix`). Everything else fails: `index $ "Capabilities"`, `dig`, `get`,
`pluck`, `tpl`, `lookup`, `required`, `date`, `now`, `rand*`, `.Capabilities`,
`.Files`, `.Template` and any `.Release` field but `.Release.Name`. Every
segment of a field or variable path is checked, so `.r.Capabilities` and
`$root.Capabilities` fail even when `$root` came from a `define` argument; the
root-context keys are `Capabilities`, `Release`, `Files`, `Template`, `Chart`,
`Subcharts`, `APIVersions`, `KubeVersion` and `HelmVersion` (`Values` is allowed
only as the first segment of `.Values`/`$.Values`). String literals naming a
root-context key also fail. The render also runs a second
time with `--api-versions` for `argoproj.io/v1alpha1`, `bitnami.com/v1alpha1`,
`monitoring.coreos.com/v1`, `kafka.strimzi.io/v1beta2`, `cert-manager.io/v1`,
`gateway.networking.k8s.io/v1` and `policy/v1`; any difference between the two
renders is TN002. Both renders pass `--include-crds`, and any entry of
`platform/tenancy/` other than `Chart.yaml`, `values.yaml`, `templates/`,
`tenants/` and `.helmignore` (for example `charts/` or `crds/`) is TN002, as
are chart dependencies. Helm parses every template into one set and renders each
file by its template name, so a `define` named like another file would replace
it. TN002 therefore also requires: `templates/` holds only `_helpers.tpl`,
`namespaces.yaml`, `networkpolicies.yaml`, `resourcequotas.yaml`, `edge-access.yaml`,
`limitranges.yaml` and `authorities.yaml` (a constant in the reviewed checker); `define` appears only in
`_`-prefixed partials; every `define`, `include` and `template` name is a string
literal matching `^vilna-tenancy\.[A-Za-z][A-Za-z0-9.-]*$` (no `/`), and each
included name is defined in the chart. In the e2e, each `tenancy-<name>` Application's
`status.resources` (group, kind, namespace, name) must equal the objects the
chart contract expects, exactly the catalog `tenancy-<name>` Applications may
use project `platform-tenancy`, and each live Namespace, NetworkPolicy,
ResourceQuota and LimitRange must match the contracted labels or spec. The live
comparison checks NetworkPolicy and LimitRange specs exactly (an extra key such
as `ingress: [{}]` or an extra peer selector is reported) and ignores only null
keys, `policyTypes` order and quantity spelling (`1000m` equals `1`); it requires `ResourceQuota.spec.hard` to carry
exactly the contracted resources, and requires the namespace label map to be equal apart
from `kubernetes.io/metadata.name`.

## Projects

`platform_tenancy.py projects [--write]` prints or writes these AppProjects from
the catalog; the root is their only writer.

| Project | Writes |
| --- | --- |
| `platform-tenancy` | Namespace, NetworkPolicy, ResourceQuota, LimitRange, RoleBinding, ConfigMap, only in catalog namespaces. Also Middleware of Traefik, but only while a tenant has `shadow` |
| `<name>`, `<name>-test` | workloads in that one namespace; no cluster-scoped kind; not AppProject, Application, ApplicationSet, NetworkPolicy, ResourceQuota or LimitRange. With `ingress.from: edge` only ConfigMap, Service, ServiceAccount, Rollout, AnalysisTemplate, HorizontalPodAutoscaler, PodDisruptionBudget and HTTPRoute, because Traefik can read Secrets there and many kinds create one (ADR-52). The gateway (`gateway: true`) may also write Job, ServiceMonitor and PrometheusRule |
| `<name>-kafka`, `<name>-test-kafka` (when `kafka: true`) | only Job, ConfigMap and SealedSecret in `kafka` or `kafka-test` |

Through Argo CD a service therefore cannot widen its own network or quota. A
runtime RBAC path is separate: a service project without `ingress.from: edge` may
write Roles and RoleBindings, so a Role granting write on `networkpolicies` would let its pods
widen egress. The control is the ValidatingAdmissionPolicy `vilna-tenancy-rbac`
([admission policies](admission-policies.md)). It denies in test and in
prod. TN016 refuses a deployed service in an environment that only audits.

## Service discovery

The ApplicationSet `services` creates the Applications of the services (S8.1). Each
cluster creates only its own: the test cluster `<service>-test`, the prod cluster
`<service>-prod`. A service gets one when all of these hold:

1. it is in the catalog, which is the allow-list;
2. `deploy.<env>` is `true` in its catalog file;
3. its repository holds a release record (`deploy/chart/release.yaml`, written by
   `release-pr.yml` of issue 438) with a chart digest, on `main` for test and on
   `deploy/prod` for prod, both by their full name `refs/heads/…`, so a tag cannot take their place;
4. its AppProject exists: `<service>-test` in test, `<service>` in prod.

| Taken from | What |
| --- | --- |
| The catalog | Name, repository, chart repository, project, namespace, environment |
| `release.yaml` | Digests of the chart and the image, and the annotations below |
| The chart, by digest | Templates, `values.yaml`, `values-<env>.yaml` |

The chart comes from the registry (`oci://ghcr.io/vilnacrm-org/charts/<service>`), not
from git, and its digest is the `targetRevision`. Argo CD v3.6.3 supports that for OCI
sources, so a chart with another digest cannot be deployed and no PreSync check is
needed. The e2e proves it (`scripts/platform_digest_e2e.py`, S8.2): after a version tag
has moved to a second chart, the digest still deploys the first one, and a digest that the
registry does not hold deploys nothing. The image digest is passed as the Helm value
`vilna-service.image.digest`.

Each Application states what it deploys. The values come from the deployed `release.yaml`
and not from the head of the branch, so they do not change when newer code reaches `main`
before its release:

| Annotation | Value |
| --- | --- |
| `vilna.io/source-sha` | The commit that was built |
| `vilna.io/artifact-digest` | The digest of the image |
| `vilna.io/chart-version` | The version of the chart, for people |

Argo CD does not validate `release.yaml`, so the template checks every value it takes.
Anything but 64 hex characters in a digest becomes the bare prefix `sha256:`. The Application of that service
then fails to pull its chart, and the other services are not affected. The check is needed
for safety too. Argo CD passes Helm parameters with `--set`, and v3.6.3 does not escape a
comma after a backslash, so an unchecked digest could add other Helm values. A unit test
shows both with real Helm.

`deploy.test: true` and `deploy.prod: true` are refused (TN016) until an add-on of that
environment renders the policies `vilna-tenancy-rbac`, `vilna-tenancy-externalips`,
`vilna-tenancy-metrics` and `vilna-route-secrets` of S6.5 and `vilna-tenancy-images`, `vilna-tenancy-load-jobs` and
`vilna-tenancy-load-cronjobs` of S6.4, failing closed and bound with `Deny`. `deploy.prod` also needs `deploy.test`,
and a tenant with `kafka: true` also needs `vilna-kafka-tenant`.

For such a tenant the ApplicationSet `services-kafka` makes the second Application from the same
release: `<service>-test-kafka` in `kafka-test`, `<service>-kafka` in `kafka` (S5.3).

### How fast a release arrives

A rollback commit on `deploy/prod` must reach prod in under 3 minutes (S8.8). Argo CD has
no webhook here, so it polls:

| Step | At most |
| --- | --- |
| The ApplicationSet looks at the release files (`requeueAfterSeconds: 60`) | 60 s |
| The answer comes from the cache of the repo-server (`--revision-cache-expiration=30s`) | 30 s more |
| Argo CD changes the Application, compares it at once and syncs | About 20 s, not measured |
| Argo Rollouts gives all traffic to the version before | Seconds during a canary |

The polling interval of the Applications does not matter for a release, because a change
of their source starts a comparison at once. So it stays at the default.

**Load on GitHub.** The clusters read public repositories without a credential. The cache
limits each cluster to 2 `git ls-remote` calls per minute and repository. That is no REST
API call, so the limit of 60 per hour does not apply, but GitHub publishes no limit for
anonymous git and may refuse some calls under load. Running services are not affected
then, but releases and rollbacks wait. If the ApplicationSet shows such errors in test,
give the clusters a read-only credential before prod.

**Measure it in test** before `deploy.prod: true`, five times, each under 180 seconds:

1. Let release A start its canary in test, with `make measure-site` running
   ([Measure from outside](service-release.md#measure-from-outside)). The live line names A
   and the old version. [Drill 2](release-drills.md#drill-2-a-newer-release-during-a-canary)
   has the commands.
2. Merge the release pull request of a newer version. The start is the time of the merge.
3. The end is the last answer of A in the report.
4. For the parts, compare `status.operationState.startedAt` and `finishedAt` of the
   Application `<service>-test` with the two times.

This is not a rollback, but it takes the same way through Argo CD. Test has no rollback:
nobody can put an older `release.yaml` back on `main`, because the check `Release shape`
admits only newer releases from the release App. In prod the workflow **Service rollback**
writes the older record to `deploy/prod`. Measure that once during the canary of the
second prod release.

After a canary has finished, Argo Rollouts runs all canary steps for the old version too,
unless the Rollout has a `rollbackWindow`.

### Weights of a canary

Argo Rollouts changes the weights in the HTTPRoute, and Argo CD must not put them back. The
Application therefore ignores exactly these weights, and `ApplyOutOfSyncOnly=true` leaves
a route alone in which nothing else has changed. The first sync creates the route with the
weights of the chart (100 and 0). A change of another field is applied as a whole, with the
weights 100 and 0; a canary that runs at that moment gets no traffic until Argo Rollouts
sets its weight again at its next look at the Rollout. **Every new version of the service
chart is such a change,** because the label `helm.sh/chart` on the route contains the
version. That is harmless: the same sync starts a new canary, which begins at 0 anyway.

Do not use `RespectIgnoreDifferences=true` here. It copies the ignored value from the
cluster, but the rules of an HTTPRoute are one atomic list, so Argo CD v3.6.3 copies the
whole list. A new path or header filter would then never arrive.

### Switching a service on and off

Create the branch `deploy/prod` before you set `deploy.prod: true`. A missing branch is
an error of the whole ApplicationSet: Applications that exist keep running, but no
service gets an update, and the root Application turns `Degraded`, which also stops a
first boot. A missing or placeholder `release.yaml` is not an error.

Setting a switch back to `false`, or deleting `release.yaml`, removes neither the
Application nor its workloads (`create-update` and `preserveResourcesOnDeletion`).
Delete the Application by hand after the switch is off.

There is no credential for this in the cluster. The plan named the SCM Provider
generator with a read-only App. It works in core mode, because the ApplicationSet
controller runs there, but it needs the App key in both clusters: without one GitHub
allows 60 requests per hour. It would only list repositories that must be in the catalog
anyway. A private service repository would need a credential here.

## Adding a tenant

1. Add `platform/tenancy/tenants/<name>.yaml` (one file, schema above).
2. Run `uv run python scripts/platform_tenancy.py projects --write`. It writes the
   tenant projects, the `platform-tenancy` destinations and the kustomization
   entries; a second run changes nothing.
3. Run `make test-platform-tree` and `make test-platform-tenancy`.
4. For a service behind the gateway, set the class labels from the table on its
   pods (the S7.3 library chart does this from values).

Removing a tenant for real is a manual step: namespaces and workloads survive
the removal of the catalog file and of the Application. Delete a `tenancy-<name>` Application only
without cascade: a cascade delete removes its NetworkPolicies and quotas (see
Limits).

## Checks

- `make test-platform-tenancy` installs the pinned helm and runs
  `platform_tenancy.py check` on the repository and with the fixture catalog
  (`tests/fixtures/platform/tenancy/tenants/`: `probe-svc`).
- `make test-platform-tree` runs the unit tests of both scripts at 100% coverage.
- `make test-platform-cluster CLUSTER=k3d|kind` runs the tenancy phase described
  in [Platform tree](platform-tree.md#tenancy-phase-of-the-e2e).
  On k3d its matrix proves the website case: a pod in `edge` reaches the
  `website-test` listener on 8080 (T10), and a pod in a policy-free namespace
  is refused (T11).

## Limits

- The e2e writes `netpol.txt` with the tested source HEAD, its clean or dirty
  state, the snapshot SHA and `cluster <k3d|kind>` on the first line; on kind
  the file holds the skip line instead of probes. CI uploads only these
  `netpol.txt` files (artifact `platform-tenancy-netpol-<cluster>`), always.
- Every negative probe needs a positive control: `unpaired()` accepts any open
  probe to the same target and port. For `gw-t:8081` that is the labelled route
  pod, because `tenancy-open` cannot reach the default-deny gateway namespace.
- The e2e also proves one more rejection: a service Application whose
  `managedNamespaceMetadata` relabels its namespace (T33). The Application
  must be rejected (`:Namespace is not permitted`) and the full namespace label
  map must stay the tenancy label map; a synced Application is an escalation.
- Argo CD does not check destinations for cluster-scoped kinds, so
  `platform-tenancy` may create any Namespace name in Argo CD terms and the
  e2e has no live rejection case for it. The guard is that its only source is
  the reviewed tenancy chart path in the canonical repo (the TN/PT static
  checks) plus the live `status.resources == expected_objects()` comparison
  (`tenancy Application resources equal the contract`).

- The external class admits any public host on 443 and 587. IP policy cannot
  name FQDNs; the class is label-gated and allow-listed per tenant in a reviewed
  catalog. FQDN egress needs a CNI decision.
- The live NetworkPolicy proof runs on k3d (kube-router) only. kind still proves
  sync, project scope and admission; its run prints
  `e2e: netpol probes skipped on kind (enforcement proof runs on k3d with kube-router)`.
- Among the tenancy chart objects, only the Namespaces carry `Delete=false`. A manual cascade delete of a
  `tenancy-<name>` Application (for example from the Argo CD UI) removes its
  NetworkPolicies, ResourceQuotas and LimitRange while the namespace and its
  workloads stay, so the namespace loses default-deny. Delete these
  Applications only without cascade; removing a catalog file is safe because
  the ApplicationSet sets `preserveResourcesOnDeletion`.
- S4.9 rechecks the CPU and memory quota numbers; the storage and
  object-count numbers are small S38.5 defaults.
