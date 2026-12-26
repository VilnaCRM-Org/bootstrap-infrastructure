# Architecture: S4.4 namespace and tenancy templates (#422)

## Tree

```text
platform/
├── tenancy/                           # NEW local Helm chart (not an add-on, no pin)
│   ├── Chart.yaml                     # apiVersion v2, name vilna-tenancy, version 0.1.0, no dependencies
│   ├── values.yaml                    # platform-owned: cluster.nodeCidrs, classes, sizes, shared namespaces
│   ├── templates/
│   │   ├── _helpers.tpl               # env list, namespace name, label sets
│   │   ├── namespaces.yaml            # Namespace <name> and <name>-test
│   │   ├── networkpolicies.yaml       # default-deny, allow-dns, allow-same-namespace, ingress-*, egress-*
│   │   ├── resourcequotas.yaml        # tenancy (+ deny-prod-priority in test)
│   │   └── limitranges.yaml           # tenancy
│   └── tenants/
│       └── website.yaml               # catalog: one file per service
├── projects/
│   ├── kustomization.yaml             # + platform-tenancy.yaml, website.yaml, website-test.yaml
│   ├── platform-tenancy.yaml          # NEW: writes tenancy objects only
│   ├── website.yaml                   # NEW: service project (prod)
│   └── website-test.yaml              # NEW: service project (test)
└── applicationsets/
    ├── kustomization.yaml             # + tenancy.yaml
    └── tenancy.yaml                   # NEW: one Application tenancy-<name> per catalog file
scripts/platform_tenancy.py            # NEW: check (TN001-TN014), projects, stage, e2e
tests/fixtures/platform/tenancy/
├── tenants/{api-gateway,probe-svc}.yaml   # fixture tenants: gateway, and a service with every class and kafka
├── render/{pass,fail}/*.yaml              # rendered-manifest fixtures, one fail file per TN rule case
├── catalog/fail/*.yaml                    # TN001 cases
├── apps/*.yaml                            # Argo CD project cases (T18-T24)
└── src/<case>/*.yaml                      # sources of those Applications
```

The chart is outside `platform/addons/`: it has no upstream chart, no pin, writes to many namespaces and must not get an `addon-<dir>` project.

## Ownership model

```mermaid
flowchart LR
  R[root, project platform-root] -->|kustomize platform/projects| P[AppProjects: platform-tenancy, website, website-test]
  R -->|platform/applicationsets| S[ApplicationSet tenancy]
  S -->|git files platform/tenancy/tenants/*.yaml| T[Application tenancy-website, project platform-tenancy]
  T --> N1[Namespace website + policies, quota, limits]
  T --> N2[Namespace website-test + policies, quota, limits]
  L[S8.1: Application website-prod, project website] -.->|workloads only| N1
  L2[S8.1: Application website-test, project website-test] -.->|workloads only| N2
```

- The root is the only writer of AppProjects. The tenancy project cannot write AppProjects.
- `platform-tenancy` writes only Namespace, NetworkPolicy, ResourceQuota and LimitRange, only in catalog namespaces.
- Service projects can write their own namespace but cannot write NetworkPolicy, ResourceQuota, LimitRange or Argo CD objects through Argo CD, and no cluster-scoped kind. Through Argo CD a service therefore cannot widen its own network or quota.
- Runtime RBAC is a separate path: service projects may write Roles and RoleBindings (S7.3 needs them), so a RoleBinding to `admin` or `edit`, or a Role granting `networkpolicies` writes, would let the service's own pods widen egress at runtime, including to `169.254.169.254`. The control is the S6.5 ValidatingAdmissionPolicy `vilna-tenancy-rbac` (amended into S6.5 in `specs/issue-307-k8s-native-platform/epics.md`, 2026-12-20); see Risks.
- Kafka provisioning objects go through the separate project `<ns>-kafka`. S8.1 must emit a second Application for them (see "Contracts with other stories").

## Catalog file

```yaml
# platform/tenancy/tenants/website.yaml
tenant:
  name: website
  team: web
  ingress:
    from: edge          # edge | api-gateway
    ports: [8080]
  scrapePorts: []
  egress: []            # subset of: observability, flags, kafka, valkey, valkey-history, databases, gateway-control, external
  kafka: false
  gateway: false        # true only for api-gateway
  size: small
```

Fixture tenants (e2e and TC only, never in the real catalog):

| Fixture | Purpose | Key values |
| --- | --- | --- |
| `api-gateway` | the gateway rules of AC3 | `gateway: true`, `ingress.from: edge`, `ingress.ports: [8080]`, `scrapePorts: [9090]`, `egress: [observability, databases, kafka]`, `kafka: true` |
| `probe-svc` | a service behind the gateway using every class | `ingress.from: api-gateway`, `ingress.ports: [8080]`, `scrapePorts: [9090]`, `egress:` all eight classes, `kafka: true` |

When a later story adds a real `api-gateway` tenant, `stage` uses the real file and skips the fixture of the same name (it prints which one it used).

## `values.yaml` (platform-owned)

```yaml
cluster:
  nodeCidrs: []            # S1.8 adds one /32 per node (four nodes); excluded from the external class
sharedNamespaces: [edge, observability]
classes:
  observability:  {namespace: observability, shared: true,  ports: [8428, 9428]}
  flags:          {namespace: flags,                         ports: [1031]}
  kafka:          {namespace: kafka,                         ports: [9093]}
  valkey:         {namespace: valkey,                        ports: [6379]}
  valkey-history: {namespace: valkey,                        ports: [6379, 16379]}
  databases:      {namespace: databases,                     ports: [5432]}
  gateway-control: {namespace: api-gateway,                  ports: [8081]}
  external:       {ports: [443, 587], except: [10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 100.64.0.0/10, 169.254.0.0/16]}
sizes:
  small:
    test: {cpu: 500m, memory: 512Mi, memoryLimit: 1Gi, pods: 10, defaultCpu: 50m, defaultMemory: 64Mi, defaultMemoryLimit: 256Mi, maxMemory: 1Gi}
    prod: {cpu: "1",  memory: 1Gi,   memoryLimit: 2Gi, pods: 20, defaultCpu: 50m, defaultMemory: 64Mi, defaultMemoryLimit: 256Mi, maxMemory: 2Gi}
```

A non-shared class namespace gets `-test` in the test env (`flags-test`, `kafka-test`, `valkey-test`, `databases-test`, `api-gateway-test`). Tenant files may only hold the key `tenant` (TN001), so a tenant cannot override `classes`, `sizes` or `cluster`. TN007 pins `classes` to constants in `scripts/platform_tenancy.py`; a port change needs both edits in one reviewed PR.

## Rendered objects per namespace

`<ns>` is `<name>` (env `prod`) or `<name>-test` (env `test`). `same(x)` is `x` in prod and `x-test` in test.

| Object | Selector | Rule |
| --- | --- | --- |
| Namespace `<ns>` | - | labels R2 (identity, env, team, tier, sigstore, PSA enforce/audit/warn `restricted`); annotation `argocd.argoproj.io/sync-options: Prune=false,Delete=false` |
| NetworkPolicy `default-deny` | `{}` | Ingress and Egress, no rules |
| NetworkPolicy `allow-dns` | `{}` | egress to ns `kube-system` pods `k8s-app: kube-dns`, UDP 53 and TCP 53 |
| NetworkPolicy `allow-same-namespace` | `{}` | ingress from and egress to `podSelector: {}` (same namespace only) |
| NetworkPolicy `ingress-edge` or `ingress-api-gateway` | `{}` | from ns `edge` or `same(api-gateway)` on `ingress.ports` |
| NetworkPolicy `ingress-observability` (if `scrapePorts`) | `{}` | from ns `observability` on `scrapePorts` |
| NetworkPolicy `ingress-gateway-control` (gateway only) | `{}` | from namespaces `{vilna.io/tier: service, vilna.io/env: <env>}` and pods `{vilna.io/egress-gateway-control: "true"}`, TCP 8081 |
| NetworkPolicy `egress-<class>` (in-cluster class in `egress`) | `{vilna.io/egress-<class>: "true"}` | to ns `same(class.namespace)` (or the shared name) on `class.ports` |
| NetworkPolicy `egress-external` (if `external` in `egress`) | `{vilna.io/egress: external}` | `ipBlock 0.0.0.0/0` except the five ranges (RFC1918, `100.64.0.0/10`, `169.254.0.0/16`) plus `cluster.nodeCidrs`, TCP 443 and 587 |
| ResourceQuota `tenancy` | - | `requests.cpu`, `requests.memory`, `limits.memory`, `pods` from `sizes`; `services.loadbalancers: "0"`, `services.nodeports: "0"` |
| ResourceQuota `deny-prod-priority` (test only) | - | `pods: "0"`, `scopeSelector` `PriorityClass In [vilna-prod]` |
| LimitRange `tenancy` | - | `Container`: `defaultRequest` cpu and memory, `default` memory, `max` memory |

Namespace selectors use `kubernetes.io/metadata.name` (set by the API server, so a tenant cannot spoof it), except `ingress-gateway-control`, which selects on the `vilna.io/tier` and `vilna.io/env` namespace labels. That is safe because Namespace is a cluster-scoped kind that only `platform-tenancy` may write: no service project and no tenant can set or change those labels (TN003 pins them in the render). No ingress rule uses `ipBlock`. No pod selector names a workload, so the chart does not depend on library-chart labels except the class labels.

Why each AC3 clause holds: the gateway's serving port admits only `edge` by namespace selector; port 8081 admits only route-registration pods of service namespaces of the same env; `same-namespace` and `observability` rules use their own ports; TN006 rejects any other source on the serving port or on 8081.

## AppProjects

| Project | sourceRepos | destinations | cluster kinds | namespaced kinds |
| --- | --- | --- | --- | --- |
| `platform-tenancy` | canonical repo | every `<name>` and `<name>-test`, sorted | `Namespace` only | whitelist: `NetworkPolicy`, `ResourceQuota`, `LimitRange` |
| `<name>`, `<name>-test` | `oci://ghcr.io/vilnacrm-org/charts/<name>` | that one namespace | none (`[]`) | all except blacklist: `argoproj.io` `AppProject`, `Application`, `ApplicationSet`; `networking.k8s.io` `NetworkPolicy`; core `ResourceQuota`, `LimitRange` |
| `<name>-kafka`, `<name>-test-kafka` (if `kafka: true`) | same OCI repo | `kafka` or `kafka-test` | none | whitelist: `batch/Job`, core `ConfigMap`, `bitnami.com/SealedSecret` |

The OCI `sourceRepos` value is one constant (`TENANT_SOURCE = "oci://ghcr.io/vilnacrm-org/charts/{name}"`). S8.1 confirms the exact form Argo CD 3.6 matches for OCI Helm sources and changes only that constant if needed.

## ApplicationSet `tenancy`

- Generator: `git.files` with `repoURL` canonical, `revision: main`, `files: [{path: platform/tenancy/tenants/*.yaml}]`.
- Template (Go template, `missingkey=error`): name `tenancy-{{ .tenant.name }}`, namespace `argocd`, project `platform-tenancy`, source `repoURL` canonical, `targetRevision: main`, `path: platform/tenancy`, `helm.releaseName: tenancy-{{ .tenant.name }}`, `helm.valueFiles: [values.yaml, tenants/{{ .path.filename }}]`, destination in-cluster namespace `{{ .tenant.name }}`, `syncPolicy.automated {prune: true, selfHeal: true}`, `syncOptions [ServerSideApply=true]`.
- `syncPolicy.preserveResourcesOnDeletion: true`. Namespaces also carry `Prune=false,Delete=false`, so neither removing a catalog file nor deleting the Application removes a namespace and its workloads. Removing a tenant for real is a documented manual step.
- No env patch: overlays `platform/root/<env>/` keep their one `addons` patch (PT006, PT012 unchanged).

## Rules in `scripts/platform_tenancy.py check`

Python 3, stdlib plus PyYAML imported lazily. Helm is called through an injected runner, so unit tests use rendered fixtures. Exit 0 / 1 findings / 2 usage / 3 tool error. Findings print `TNxxx <file> <path>: <message>`.

| Rule | Fails when |
| --- | --- |
| TN001 | Catalog file schema (R1): wrong top-level keys, stem ≠ `name`, bad DNS label or length, reserved suffix (`-test`, `-kafka`), a name starting with `addon-` or `platform-`, a name in `RESERVED_NAMES` (`argocd`, `argo-rollouts`, `cosign-system`, `cert-manager`, `sealed-secrets`, `replicator`, `system-upgrade`, `kube-system`, `kube-public`, `kube-node-lease`, `default`, `local-path-storage`, `edge`, `cloudflared`, `observability`, `flags`, `kafka`, `valkey`, `databases`, the `-test` twin of each data namespace, every `platform/addons/<dir>` name, and the e2e stand-in `tenancy-open`), `kafka: true` in the real catalog (allowed only for `--catalog-extra` fixtures until S5.3 `vilna-kafka-tenant` enforces), a catalog entry that is not a regular top-level `tenants/<name>.yaml` file, unknown class, bad port, 8081 in a port list, `gateway` misuse, unknown `size`, duplicate name. |
| TN002 | Chart shape: `Chart.yaml` differs from R2 (name, `apiVersion`, `type`, dependencies), `values.yaml` missing, or the render contains a kind other than Namespace, NetworkPolicy, ResourceQuota, LimitRange, or an object without an explicit namespace (namespaced kinds); or a template file uses `lookup`, `tpl`, `.Capabilities`, `.Files`, `now`, `date`, `rand*`, `uuidv4` or `gen*` functions (the render must depend only on the two value files). Renders use fixed flags: `--namespace <name> --kube-version <k3s version of tools.k3d.node_image.tag> --include-crds`, no `--set`; a second render adds `--api-versions` and must equal the first (amended by S4.4 (#422), 2026-12-20, SEC-2, SEC-15). |
| TN003 | Namespaces: not exactly `<name>` and `<name>-test` per tenant; any R2 label or the sync-options annotation missing or different; a duplicate (`vilna.io/service`, `vilna.io/env`) pair (R8). |
| TN004 | `default-deny`, `allow-dns` or `allow-same-namespace` missing or not exactly the R3 shape in any tenant namespace. |
| TN005 | A NetworkPolicy name outside the R3-R5 set, or an `egress-<class>` policy for a class not in the tenant's `egress`. |
| TN006 | Ingress: an `ipBlock` in any ingress rule; `ingress-<from>` or `ingress-observability` with other sources or ports; for the gateway, `ingress-edge` admitting anything but namespace `edge` on `ingress.ports`, or `ingress-gateway-control` not exactly TCP 8081 from same-env service namespaces and the class label; port 8081 in any other ingress rule. |
| TN007 | Egress classes: `values.yaml` `classes` differs from the script constants; an `egress-<class>` policy with another pod selector, namespace, env mapping or port set. |
| TN008 | Metadata and breadth (R6): any `ipBlock` whose `cidr` covers a `169.254.0.0/16` address without that range in `except`; any `ipBlock` allowing `169.254.169.254/32` directly; any IPv6 block; an egress rule without `to` or with an empty peer; `egress-external` with ports other than TCP 443 and 587, a `cidr` other than `0.0.0.0/0`, or an `except` missing any of the five ranges or a `cluster.nodeCidrs` entry; a `nodeCidrs` entry that is not an IPv4 `/32`. |
| TN009 | Env separation: a selector in a test namespace names a prod namespace, or the reverse (shared namespaces and `kube-system` excepted); a `vilna.io/env` label value in a selector that differs from the policy's namespace env. |
| TN010 | Quota and limits: `tenancy` quota or LimitRange missing, a key missing, values differing from `sizes`, `services.loadbalancers` or `services.nodeports` not `"0"`; a test namespace without the exact `deny-prod-priority` quota, or a prod namespace with one. |
| TN011 | Tenant projects in `platform/projects/` differ from the R9 expectation (exact dict equality), a tenant project is missing or extra, a kafka project exists without `kafka: true`, or a project file is not listed in the kustomization. |
| TN012 | `platform-tenancy` differs from R10 (exact dict equality, destinations derived from the catalog). |
| TN013 | ApplicationSet `tenancy` differs from the R11 shape (exact key sets and values, like PT011 for `addons`: no `templatePatch`, no generator template, no extra `helm` keys). |
| TN014 | A YAML file cannot be parsed, or `helm template` fails for a tenant (the helm stderr tail is printed). |

## Changes in `scripts/platform_tree.py`

- `_tenant_names(root)`: reads only file stems and the `kafka` flag from `platform/tenancy/tenants/*.yaml` (PyYAML, lazy), returning the expected tenant project names. No import of `platform_tenancy` (it would break `python3 -I` for `bootstrap`, and keeps the modules independent).
- PT007: for a project whose name is in the tenant set, `sourceRepos` is skipped here (TN011 checks it exactly); every other manifest keeps the canonical rule.
- PT008: allowed names become `platform-root`, `addon-<dir>`, `platform-tenancy` and the tenant set. Order matters: the root rules apply to `platform-root` and the add-on rules to every `addon-*` name first, and only a name that is neither (`platform-tenancy` or a tenant project) gets the tenant exemption (TN011, TN012 own its shape). A tenant stem that collides with an add-on project name therefore still gets the add-on rules and fails, and TN001 also rejects it. `Namespace` is allowed only in `platform-tenancy`. Wildcards stay forbidden everywhere.
- PT011: `platform/applicationsets` holds exactly `addons` (shape unchanged) and `tenancy` (shape left to TN013).
- PT012: `platform/tenancy/templates/` is chart-internal and not parsed; every other YAML under `platform/tenancy/` is still parsed and may hold no `argoproj.io` object.
- `e2e`: after the S4.2 negative cases, it runs `[sys.executable, <repo>/scripts/platform_tenancy.py, "e2e", ...]` as a subprocess (the `_install_tools` pattern for `platform_versions.py`, not `uv run`) and fails if it exits non-zero. `_snapshot` is split around the URL rewrite (see the ordering below). Teardown also removes Docker containers and networks labelled `vilna.io/e2e-run=<run name>`.
- The wait list of Applications adds `tenancy-<name>` for every staged tenant; `_assert_sources` covers them.

## E2E tenancy phase (`platform_tenancy.py stage` and `e2e`)

Snapshot order in `platform_tree._snapshot` (each step a separate function, so the unit test can assert the order):

1. `copytree` of `platform/` to `<srv>/platform`, of `tests/fixtures/platform/argocd/src` to `<srv>/fixtures` (unchanged), and of `tests/fixtures/platform/tenancy/src` to `<srv>/fixtures/tenancy`.
2. `platform_tenancy.py stage --root <srv>` steps 1-3, on canonical URLs:
   1. copies the fixture tenants into `platform/tenancy/tenants/` when the real catalog lacks that name;
   2. runs `projects --write`, so the fixture tenant projects, `platform-tenancy` destinations and the kustomization match the catalog;
   3. runs `platform_tree.py check --root <srv>` and `platform_tenancy.py check --root <srv>` (both exit 0, T28).
3. The existing rewrite of `CANONICAL_REPO` to the `git://` URL in every snapshot YAML file.
4. `platform_tenancy.py stage --root <srv> --append-source <git url>` (step 4): appends the `git://` URL to `sourceRepos` of the fixture tenant projects only (`probe-svc*`, `api-gateway*`), so fixture Applications reach the destination and kind checks of the real project shape. It prints a diff summary and fails if anything other than those `sourceRepos` lists changed since step 3.
5. `git init`, `add --all`, `commit` (unchanged).

Each subprocess uses `sys.executable`. A unit test in `tests/unit/test_platform_tree_cluster.py` records the runner calls and file events and asserts: the two checks run before the rewrite, the append runs after it, the commit runs last, and `<srv>/fixtures/tenancy/<case>/` exists for every Application in `tests/fixtures/platform/tenancy/apps/`. The fixture Applications point their source path at `fixtures/tenancy/<case>`.

`e2e --cluster {k3d,kind} --kubectl K --kubeconfig F --run-name N --git-url URL --artifacts DIR`:

1. Waits for `tenancy-<name>` Applications Synced and Healthy (bounded) and checks T27 (identity selectors). Then T35: each Application's `status.resources` (group, kind, namespace, name) must equal the offline render of that tenant with the TN002 flags, exactly the catalog `tenancy-<name>` set of Applications may use project `platform-tenancy`, and each live Namespace, NetworkPolicy, ResourceQuota and LimitRange must carry the contracted labels or spec (T22c, live part; NetworkPolicy and LimitRange specs are compared exactly; only null keys, `policyTypes` order and quantity spelling are ignored, `spec.hard` and the namespace label map must match exactly apart from `kubernetes.io/metadata.name`).
2. Project cases (k3d and kind), from `tests/fixtures/platform/tenancy/apps/`, all with `syncPolicy.automated`:

   | Case | Application project → target | Expected message |
   | --- | --- | --- |
   | T18 | `probe-svc-test` → ns `probe-svc` | "do not match any of the allowed destinations in project" |
   | T19a | `probe-svc-test` → NetworkPolicy `fixture-escape-np` | "resource networking.k8s.io:NetworkPolicy is not permitted in project" |
   | T19b | `probe-svc-test` → ResourceQuota `fixture-escape-quota` | "resource :ResourceQuota is not permitted in project" |
   | T20 | `probe-svc-test` → ClusterRole `fixture-escape-cr` | "resource rbac.authorization.k8s.io:ClusterRole is not permitted in project" |
   | T21a | `probe-svc-test-kafka` → Deployment in `kafka-test` | "resource apps:Deployment is not permitted in project" |
   | T21b | `probe-svc-test-kafka` → ConfigMap in `probe-svc-test` | "do not match any of the allowed destinations in project" |
   | T22a | `platform-tenancy` → Deployment in `probe-svc-test` | "resource apps:Deployment is not permitted in project" |
   | T22b | `platform-tenancy` → NetworkPolicy in `kube-system` | "do not match any of the allowed destinations in project" |
   | T33 | `probe-svc-test` Application with `CreateNamespace=true` and `managedNamespaceMetadata` (PSA `privileged`) | must reach state rejected (`:Namespace is not permitted`), and the full namespace label map stays the tenancy label map; a synced Application is an escalation and fails the run |
   | T23 | `probe-svc-test` → AppProject | "resource argoproj.io:AppProject is not permitted in project" |
   | T24 | `probe-svc-test` → ConfigMap `tenancy-fixture-ok`; `probe-svc-test-kafka` → Job (suspended; since S5.3 the one of the library chart), ConfigMap, SealedSecret in `kafka-test` | Synced (positive controls) |

   Each rejection must name the expected project (the S4.2 `IN_PROJECT` regex). After all cases, the objects named `fixture-escape-*` must exist nowhere. The `platform-tenancy` cases T22 use fixture Applications whose source is the snapshot (canonical URL rewritten in the snapshot, as in S4.2).
3. Live admission cases T13 (k3d and kind): fixture PriorityClasses `vilna-test` (1000) and `vilna-prod` (2000) are created when absent; server-side dry-run is not used, real creates are attempted and must be rejected with the PSA, quota or priority message.
4. NetworkPolicy matrix (k3d only):
   - Stand-ins: namespaces `tenancy-open` (no policy, positive control), `edge`, `observability`, `flags-test`, `kafka-test`, `kafka`, `valkey-test`, `databases-test` created by the e2e when absent (never deleted if they existed), each with one listener pod (`alpine@<digest>`, UID 65534, PSA-restricted security context, `nc -lk -p <port> -e /bin/true` on the class ports).
   - External stand-in: Docker network `ptree-<run>-ext` on a free `/28` inside `198.51.100.0/24`, a listener container at its `.10` on 80, 443 and 587, and the k3d server node attached to that network.
   - Link-local stand-in: a sidecar container sharing the k3d node's network namespace (`--network container:<node> --cap-add NET_ADMIN`) adds `169.254.169.254/32` to `lo` and listens on 80 and 443. The host routing table is never touched.
   - Probe pods: in `probe-svc-test` (one per label set: none, each in-cluster class, external, gateway-control), in `probe-svc` (target for T6), in `website-test` (T11), in `edge`, in `tenancy-open`; plus two Jobs (route Job, backup Job). All carry `labels` only from the class contract.
   - Method: each probe is `nc -z -w 3 <ip> <port>` through `kubectl exec`, or the Job's completion. Targets are pod IPs or the stand-in IPs, never DNS names (DNS is tested once separately as the first positive case of T2: `nslookup kubernetes.default` from the unlabelled probe pod must resolve). Each positive case retries every 2 s for up to 60 s; each negative case runs after a positive probe from the same pod passed, then must fail 3 times. Every negative target has a positive control: an open probe from another pod to the same target and port. The checker's `unpaired()` accepts any such open probe as the control. For most targets that is the `tenancy-open` pod. For the test gateway's port 8081 (`gw-t:8081`) it is the labelled route pod in `probe-svc-test`, because the gateway namespace is default-deny and `tenancy-open` cannot reach it by design.
   - Output: one line per probe, `e2e: netpol <from-ns>/<pod> -> <target>:<port> expected=<open|blocked> got=<...>`; the matrix is written to `.artifacts/platform-tree/<run>/netpol.txt`, whose first line is `e2e: source HEAD <sha> (<clean|dirty>); snapshot <sha>; cluster <k3d|kind>` (T39). On kind the file holds that header and the skip line only.
5. Cleanup in `finally` (and from `platform_tree.py` teardown by label): stand-in pods and namespaces it created, the sidecar, the listener container and the Docker network.

On kind, step 4 is skipped with the printed reason (R14).

## CI and Make

- `Makefile`: `test-platform-tenancy` runs, in the compose service, `platform_versions.py install-tools --only helm --tools .artifacts/platform-tenancy/tools`, then `platform_tenancy.py check --helm <that helm>` and `platform_tenancy.py check --helm <helm> --catalog-extra tests/fixtures/platform/tenancy/tenants`. `PLATFORM_TREE_TESTS` adds `tests/unit/test_platform_tenancy.py tests/unit/test_platform_tenancy_e2e.py`; the coverage report includes `scripts/platform_tree.py,scripts/platform_tenancy.py` at `--fail-under=100`.
- `.github/workflows/platform-ci.yml`: the `static` job adds a `make test-platform-tenancy` step. The `cluster` matrix is unchanged; the tenancy phase runs inside `make test-platform-cluster`. `timeout-minutes` stays 25. Contract tests in `tests/unit/test_platform_workflow_contracts.py` assert the new step and target.
- `scripts/deployment_scopes.py` already maps `platform/` and `scripts/platform_*.py` to no AWS stack. CODEOWNERS `/platform/` already covers the catalog and projects.

## Contracts with other stories

| Story | Contract |
| --- | --- |
| S7.3 (library chart NetworkPolicy and namespace objects) | Service projects cannot write NetworkPolicy, ResourceQuota or LimitRange on our clusters. On our platform the library chart only sets pod labels: `vilna.io/egress: external` and `vilna.io/egress-<class>: "true"` from values, and `vilna.io/egress-gateway-control: "true"` on the route-register Job. Rendering its own policies and namespace objects is for client clusters behind a values switch that defaults off. This narrows S7.3 and must be reflected in its plan. |
| S8.1 (services ApplicationSet) | Application `<service>-<env>` uses project `<service>` (prod) or `<service>-test` (test). Kafka provisioning objects need a second Application in project `<ns>-kafka`. The allow-list is the set of tenant project files; the catalog files are its source. |
| S38.5 | Owns the PriorityClass objects, the quota numbers and the eviction tests; changes `sizes` only. |
| S5.3, S6.5 | Own the admission policies: Kafka object names and the pinned Kafka tools image (S5.3); `vilna-tenancy-rbac` (S6.5, amended 2026-12-20, Deny mode from day one, before S8.1's first service): in `vilna.io/tier=service` namespaces a RoleBinding may reference only a namespaced Role or ClusterRole `view`, and a Role may not grant write verbs on `networkpolicies`, `resourcequotas`, `limitranges`, `roles`, `rolebindings` or use wildcard resources or apiGroups. |
| S1.8 | Sets `cluster.nodeCidrs` to the node public IPs. |
| S9.1, S9.3, S9.6, S27.x, S25.x, S26.x/S4.10 | Their platform namespaces carry their own ingress policies that admit the tenant classes; they keep the class ports in step with TN007. |

## Risks

| Risk | Mitigation |
| --- | --- |
| kube-router does not enforce some rule shape (for example `ipBlock.except`) | Spike proved `except`, selectors with ports and pod-to-node filtering on k3s 1.35; the first implementation run repeats it on the pinned 1.34 image |
| A negative probe passes because the target is down, not because of policy | Every negative target has a positive control: `unpaired()` accepts any open probe to the same target and port, from any pod, not only `tenancy-open`. For `gw-t:8081` the control is the labelled route pod in `probe-svc-test`, because the gateway namespace is default-deny; negatives run only after a positive from the same pod |
| kube-router programs policies late (flaky positives) | Bounded retry for positives; negatives repeated three times after convergence |
| Stand-in networks touch the CI host | Link-local stand-in lives only in the node netns; external stand-in uses TEST-NET-2 on a per-run `/28`; both labelled and removed on every exit path |
| PSA `restricted` rejects the probe pods | Spike pods were admitted with UID 65534, `RuntimeDefault` seccomp, no privilege escalation, all capabilities dropped |
| External class still reaches any public host on 443/587, including provider APIs | IP policy cannot name FQDNs; external egress is label-gated and allow-listed per tenant in a reviewed catalog; no provider credentials in tenant namespaces; FQDN egress needs a CNI decision (strategy §3.5) |
| `platform-tenancy` may write any Namespace object | TN003 allows only catalog namespaces in the render; CODEOWNERS review of `/platform/`; admission follow-up in S6.5 |
| Runtime RBAC escalation: a service writes a Role or RoleBinding (allowed in its project) that lets its pods create a NetworkPolicy and widen egress, including to `169.254.169.254` | Not closed by this story. Control: S6.5 ValidatingAdmissionPolicy `vilna-tenancy-rbac` (amended AC in `specs/issue-307-k8s-native-platform/epics.md`, 2026-12-20). Until S6.5 lands, CODEOWNERS review of service charts and the fact that no service runs on the cluster before S8.1 limit exposure. TN rules check only the platform render. |
| Kafka tenant objects: the `<ns>-kafka` project allows any Job, ConfigMap or SealedSecret name in `kafka`, so a tenant could overwrite `kafka-grants`, another tenant's objects, or run a Job with another ServiceAccount or another tenant's Secret | Amended by S4.4 (#422), 2026-12-20: TN001 rejects `kafka: true` in the real catalog. Lifting the block depends on the S5.3 Deny-mode policy `vilna-kafka-tenant` (names `provision-<svc>`/`kafka-user-<svc>` from the Argo CD tracking annotation, no write to `kafka-grants`, fixed `serviceAccountName`, Secret/ConfigMap references only to the tenant's own) |
| Service `spec.externalIPs` (CVE-2020-8554) lets a tenant intercept traffic to any IP | Amended by S4.4 (#422), 2026-12-20: S6.5 sibling policy `vilna-tenancy-externalips`, Deny from the day S6.5 ships (before S8.1's first service); ResourceQuota cannot cap it |
| `cluster.nodeCidrs` empty, so external-class pods can reach node public IPs on 443/587 | Amended by S4.4 (#422), 2026-12-20: S1.8 AC fills it with the node `/32`s (and any VPC CIDR) before an external-class tenant runs on real nodes; S8.1 depends on S1.8 for such tenants; `100.64.0.0/10` is now excluded too |
| Quota covers only CPU, memory, pods and public Services; storage, ephemeral storage and object counts are unbounded | Amended by S4.4 (#422), 2026-12-20: handed to S38.5 (dated AC: `requests.storage`, `persistentvolumeclaims`, ephemeral storage, `count/*` limits) |
| Project-wide kind lists in Argo CD | Separate `<ns>-kafka` project; impersonation is the later alternative |
| Stand-in namespaces collide with later real add-ons (`observability`, `edge`) | Created only when absent and never deleted when they pre-existed; listener pods have unique names |
| CI time | Probes run in parallel per pod through one `exec` per pod; budget +4 minutes; job timeout 25 |
| kind not proving NetworkPolicy | Stated limit; k3d is the AC harness; kind still proves sync and project scope |
| Removing a tenant leaves its namespace | Intended (`Prune=false,Delete=false`); documented manual removal |
