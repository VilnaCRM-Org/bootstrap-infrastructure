# Research: S4.4 namespace and tenancy templates (#422)

Date: 2026-12-20. Base: `origin/main` at 7827555 (S4.2, PR #785, merged 2026-12-20).

## Sources read

- `specs/issue-307-k8s-native-platform/epics.md`: S4.4 (story and ACs), S4.3, S4.6, S4.10, S5.3, S6.5, S7.1, S7.3, S8.1, S16.7, S38.5.
- `specs/issue-307-k8s-native-platform/prd.md`: FR-13, FR-29 (with the 2026-12-12 amendment), FR-106, NFR-13, NFR-29, OQ-HOST-1.
- `specs/issue-307-k8s-native-platform/architecture.md`: "Namespaces and Tenancy (FR-29)", "Repository Layout", "Argo CD Discovery and Promotion".
- `specs/issue-307-k8s-native-platform/migration-strategy.md`: §3.2 (isolation of test and prod), §3.5 (tenancy, egress classes, AppProjects, replicator), §3.6 (edge and gateway ingress), §3.12 (portability row on NetworkPolicy and IMDS), §4.3 (allow-list in `platform/projects`).
- Merged code: `platform/` tree, `scripts/platform_tree.py` (PT001-PT012, `bootstrap`, `e2e`), `scripts/platform_versions.py` (`install-tools --only`, `build_images`), `Makefile` targets `test-platform-tree` and `test-platform-cluster`, `.github/workflows/platform-ci.yml`, `docs/platform-tree.md`, `tests/unit/test_platform_tree*.py`.
- `specs/issue-420-argocd-core/*` (structure and depth model for this plan).

## Facts that shape the design

1. FR-29: one namespace per service. Prod keeps the service name; test adds `-test`. Every namespace has a default-deny NetworkPolicy, an egress template by destination class, a ResourceQuota, a LimitRange, PSA `restricted` and the labels `vilna.io/env`, `vilna.io/team`, `vilna.io/tier=service`. Each service has an AppProject that may write only to its namespace and to three kinds in `kafka`.
2. Egress classes (architecture table, strategy §3.5):
   - Class 1: CoreDNS on 53 UDP and TCP, granted by default.
   - Class 2: in-cluster namespaces on fixed ports: `observability` (metrics and log push, only pods that push), `flags` (OFREP, 1031), `kafka` (9093), `valkey` (6379; 16379 for `valkey-history`), `databases` (5432), `api-gateway` (management API 8081, only pods of the route-register Job).
   - Class 3: external providers on 443 and 587 for pods labelled `vilna.io/egress=external`, `0.0.0.0/0` minus RFC1918, link-local and the public IPs of the nodes.
   - Class 4: `169.254.0.0/16` is denied everywhere. No rule may allow it.
3. Test namespaces of the data planes carry the `-test` suffix too: `kafka-test`, `valkey-test`, `databases-test`, `flags-test` (strategy §3.5). `observability`, `edge` and the controller namespaces are shared by both environments.
4. Ingress admission: a service behind the gateway admits only `api-gateway` (same env) plus `observability`. The website admits `edge` plus `observability`. The gateway admits only `edge` (namespace selector, no CIDR, strategy §3.6) on its serving port, plus its control port 8081 for route registration (S16.7), plus `observability`.
5. The kafka scope is three kinds: Job `provision-<service>`, its ConfigMap, SealedSecret `kafka-user-<service>`. Names are enforced by a ValidatingAdmissionPolicy and by render checks (S5.3, S6.5), not by Argo CD.
6. FR-106 and S38.5 own the PriorityClasses `vilna-test` and `vilna-prod`, the quota sizing and the eviction tests. S4.4 ships the per-namespace objects with placeholder sizes.
7. FR-13 (part): the replicator copies a role password only into the owning namespace. That needs a namespace identity that selects exactly one namespace per service and env.
8. NFR-13: default-deny everywhere; pods must not reach the host metadata or the provider API.
9. Strategy §4.3: the allow-list of services is the set of AppProject files in `platform/projects`; every service Application names its AppProject.
10. S4.2 constraints in code:
    - The root project `platform-root` may write only `AppProject` and `ApplicationSet` in `argocd`. A new Application therefore needs an ApplicationSet.
    - PT007 allows only the canonical repository in every `sourceRepos`.
    - PT008 allows only the project names `platform-root` and `addon-<dir>`, and forbids `Namespace` in every project.
    - PT011 requires exactly one ApplicationSet `addons`.
    - PT012 parses every YAML file under `platform/` outside projects, applicationsets and root. Helm templates with `{{` would fail to parse.
    - The e2e serves a snapshot of `platform/` over `git daemon` and already proves Argo CD rejections with real messages.

## Argo CD limits that matter

1. `namespaceResourceWhitelist` and `namespaceResourceBlacklist` apply to the whole project, not per destination. One project that allows Deployments in the service namespace and also lists `kafka` as a destination also allows Deployments in `kafka`. "Three kinds in `kafka`" therefore needs a second project.
2. Sync impersonation (`destinationServiceAccounts`) could restrict kinds per namespace through RBAC. It is alpha, off by default, and once enforced it needs a service account mapping in every project, including `platform-root` and `addon-argocd`. It is not adopted here.
3. A project cannot restrict resource names. Names stay with the admission policies of S5.3 and S6.5.
4. A project that allows the cluster-scoped kind `Namespace` can write any Namespace object, including labels on `kube-system`. The control is the render check (only catalog names) and CODEOWNERS review of `/platform/`.

## Feasibility spike (local k3d, 2026-12-20, deleted afterwards)

k3d v5.9.0 with the cached `rancher/k3s:v1.35.5-k3s1` image (the pinned 1.34.13 image behaves the same for NetworkPolicy; the first implementation run uses the pin). Traefik disabled, flannel plus the embedded kube-router policy controller (k3s default). Probe pods used `alpine:3.22` with busybox `nc -z -w 3`, ran as UID 65534 with the PSA `restricted` security context, and were admitted in a namespace labelled `pod-security.kubernetes.io/enforce=restricted`.

External stand-in: a Docker network `198.51.100.0/24` (TEST-NET-2, never routed on the internet), a listener container at `198.51.100.10` on 80, 443 and 587, and the k3d node attached to that network. Link-local stand-in, first try: a Docker network `169.254.169.0/24`. Second try: `169.254.169.254/32` added to `lo` inside the node's network namespace by a sidecar container (`--network container:<node> --cap-add NET_ADMIN`). The second form does not touch the host routing table.

| Probe | Result |
| --- | --- |
| Control namespace without policies → `198.51.100.10:443`, `:80` | open |
| Control → `169.254.169.254:80`, `:443` (both stand-in forms) | open |
| Tenant pod labelled `vilna.io/egress=external` → `198.51.100.10:443`, `:587` | open |
| Same pod → `198.51.100.10:80` | blocked |
| Same pod → `169.254.169.254:80`, `:443` (both forms) | blocked (`except 169.254.0.0/16`) |
| Same pod → a pod IP in `10.42.0.0/16` on 8080 | blocked (`except 10.0.0.0/8`) |
| Unlabelled tenant pod → `198.51.100.10:443`, `169.254.169.254:443` | blocked |
| Tenant pod → node IP `:6443` | blocked (kube-router also filters pod-to-node traffic) |
| Tenant pod DNS lookup with a DNS-only allow rule | resolves |
| `edge` pod → gateway pod `:8080` (ingress from namespace `edge` only) | open |
| `edge` pod → gateway `:8081`, `:9000` | blocked |
| Control namespace → gateway `:8080` | blocked |
| Tenant pod labelled for route registration → gateway `:8081` | open |
| Same pod → gateway `:8080`; unlabelled tenant pod → `:8081`; prod pod → test gateway `:8081` | blocked |
| Test pod → prod pod (both namespaces default-deny) | blocked |

Cluster create took 9 s. kube-router applied each policy within the 5 s settle time used. Conclusion: kube-router enforces `ipBlock.except`, namespace and pod selectors with ports, and pod-to-node traffic. The in-cluster stand-ins give real positive and negative egress proofs without the internet.

## Options considered

| Topic | Option | Decision |
| --- | --- | --- |
| Template engine | A. local Helm chart `platform/tenancy/` rendered by Argo CD per tenant; B. Python generator committing rendered YAML; C. kustomize base with one overlay per tenant | **A**: Argo CD renders it natively, there are no generated files to drift, and the "template rule" of AC3 is a real template. The checker renders it with the pinned helm. C needs a hand-written overlay per tenant and env. |
| Who writes the namespace objects | A. the service's own project; B. a platform project `platform-tenancy` | **B**: NetworkPolicies are additive, so any service-writable policy can undo the isolation and could allow `169.254.169.254`. Service projects blacklist NetworkPolicy, ResourceQuota and LimitRange. |
| How a service opts into an egress class | A. the library chart renders its own egress policies; B. the platform renders one label-gated policy per class allowed in the tenant catalog, and pods opt in with a label | **B**: the platform keeps the only copy of the rules; the catalog entry is the reviewed allow-list; the library chart (S7.3) only sets pod labels. |
| Three kinds in `kafka` | A. one project per service and env; B. project `<ns>` plus project `<ns>-kafka`; C. sync impersonation | **B**: the only Argo CD-native way to scope kinds per namespace today. A would allow any kind in `kafka`. C is alpha and touches every project. |
| Where tenant AppProjects live | A. in the tenancy chart; B. static files in `platform/projects/` checked against the catalog | **B**: the tenancy project would otherwise need write access to AppProjects and could widen any project. B matches strategy §4.3 (allow-list = project files) and keeps the root as the only writer of projects. |
| Env split | A. the env value file decides which env namespaces exist; B. every tenant always has both `<name>` and `<name>-test` | **B**: test and prod share one cluster (FR-106). The tenancy layer describes that cluster and has no env value file. |
| Live NetworkPolicy proof on kind | A. same probes on kind; B. k3d only | **B**: the AC names k3d with kube-router. kindnet policy support in kind 0.33 is not verified here. kind still runs the Argo CD project cases. |
| Probe image | A. a host tool; B. a pinned image in `platform/versions.yaml` `build_images` | **B**: every version comes from the pin file (S4.2 NFR-4). The entry follows the existing `build_images` rules. |

## Upstream facts (checked 2026-12-20)

- Argo CD `app-sync-using-impersonation` docs (release 3.x): alpha, `application.sync.impersonation.enabled` off by default; with enforcement on, a sync without a matching destination service account fails.
- Argo CD rejection messages already observed in S4.2: "do not match any of the allowed destinations in project '<p>'" and "resource <group>:<kind> is not permitted in project <p>".
- Kubernetes ResourceQuota supports `scopeSelector` on `PriorityClass`. A quota with `pods: "0"` scoped to `vilna-prod` stops a test namespace from using the prod priority.
