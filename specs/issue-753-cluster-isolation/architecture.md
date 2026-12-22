# Architecture: issue-753-cluster-isolation (S38.5)

## Decisions

### D1 PriorityClasses ship with the Argo CD add-on (phase 1)

`platform/addons/argocd/templates/priorityclasses.yaml` holds four static
`scheduling.k8s.io/v1` PriorityClass objects (no template actions). Reason:
`scripts/platform_tree.py bootstrap` applies the argocd render server-side at
first boot, and afterwards the Application `argocd` self-manages the classes as
plain Sync-phase resources (no hook dependency). Any other home (root project,
a new add-on) is synced by Argo CD itself, so Argo CD could not name its own
class without a first-boot deadlock. In phase 1 no Argo CD pod names a class.

`addon-argocd` gains `scheduling.k8s.io/PriorityClass` in its
`clusterResourceWhitelist`, and `ADDON_CLUSTER_KINDS["argocd"]` in
`scripts/platform_tree.py` (PT008) gains the same kind. Each class carries
`argocd.argoproj.io/sync-options: Prune=false,Delete=false`: `Prune=false`
keeps a class when its template is removed (the add-on syncs with automatic
pruning), and `Delete=false` keeps it when the Application is deleted, so a
class that running pods still name is never deleted by Argo CD. `value` is immutable: changing a
value needs a new class name.

| Class | value | preemptionPolicy | Used by |
| --- | --- | --- | --- |
| `vilna-platform` | 1000000 | PreemptLowerPriority | platform add-ons and data tier opt in; Argo CD in phase 2 |
| `vilna-prod` | 0 | PreemptLowerPriority | prod services |
| `vilna-batch` | -1000 | Never | prod batch Jobs |
| `vilna-test` | -10000 | Never | every pod in a test namespace |

No class is `globalDefault`, so a pod without a class gets priority 0.
`vilna-prod` is deliberately 0: it equals every unclassed platform pod (k3s
add-ons, data tier before it opts in), so a prod service can never preempt a
platform component, while prod still preempts batch and test. Test and batch
are negative and `Never`: they cannot preempt anything, and the kubelet ranks
them first for eviction under memory pressure (after usage above requests).
k3s CoreDNS and metrics-server keep `system-cluster-critical`.

### D2 Argo CD at `vilna-platform` (phase 2, separate PR)

Not in this PR. Setting `argo-cd.global.priorityClassName: vilna-platform` on a
cluster where Argo CD already runs also classes the upstream `redis-secret-init`
Job, a Helm pre-install/pre-upgrade hook that Argo CD runs as PreSync, before
the Sync-phase PriorityClasses exist: the Job would wait on a missing class and
deadlock the upgrade. Phase 2 lands after Argo CD has synced the classes on
every cluster. It adds the value to `platform/addons/argocd/values.yaml`, pins
it in PT009 (`ARGOCD_VALUES`), requires every Argo CD pod template to name
`vilna-platform` in PT013 (`--helm`) and asserts in the e2e that live Argo CD
pods have priority 1000000. Phase 2 is issue #809, a separate pull request
opened only after this one is merged and synced; it also needs a PT013 render
fixture that contains Argo CD workloads.

### D3 Priority enforcement in tenant namespaces

ResourceQuota scope `PriorityClass` matches a pod through a label set
`{PriorityClass: <pod.spec.priorityClassName>}`; an unclassed pod has the
value `""`, so `NotIn` matches it.

| Namespace | Quota | Rule |
| --- | --- | --- |
| test | `deny-other-priority` | `pods: "0"`, scope `PriorityClass NotIn [vilna-test]`: every test pod must name `vilna-test` (replaces S4.4 `deny-prod-priority`) |
| prod | `deny-platform-priority` | `pods: "0"`, scope `PriorityClass In [vilna-platform, system-cluster-critical, system-node-critical]` |

Prod pods may stay unclassed (priority 0, same as `vilna-prod`). The old
`deny-prod-priority` object is pruned by the `tenancy-<name>` Application.

### D4 Storage and object-count quota (S4.4 hand-over)

New `sizes.<size>.<env>` keys, all required (TN010):

| key | quota/limit field | small test | small prod |
| --- | --- | --- | --- |
| `storage` | `requests.storage` | 5Gi | 20Gi |
| `pvcs` | `persistentvolumeclaims` | 2 | 4 |
| `ephemeral` | `requests.ephemeral-storage` | 1Gi | 2Gi |
| `ephemeralLimit` | `limits.ephemeral-storage` | 2Gi | 4Gi |
| `configmaps` | `count/configmaps` | 20 | 40 |
| `secrets` | `count/secrets` | 20 | 40 |
| `services` | `count/services` | 10 | 10 |
| `jobs` | `count/jobs.batch` | 10 | 20 |
| `defaultEphemeral` | LimitRange `defaultRequest.ephemeral-storage` | 64Mi | 64Mi |
| `defaultEphemeralLimit` | LimitRange `default.ephemeral-storage` | 256Mi | 256Mi |
| `maxEphemeral` | LimitRange `max.ephemeral-storage` | 1Gi | 2Gi |

Because the quota tracks `limits.ephemeral-storage`, the LimitRange default
fills it for containers without one. CPU and memory numbers are unchanged
(S4.9 rechecks them against the node budget).

### D5 `vilna-service` library chart

Optional `priorityClassName`, schema enum `vilna-prod`, `vilna-batch`,
`vilna-test`; rendered into every pod template when set. A test deploy that
omits it is rejected by D3, which is the intended fail-closed behaviour.

### D6 Off-peak load-test window

Load tests (k6 Jobs in test namespaces, S9.9 issue #476) run only 01:00-05:00
UTC daily, at `vilna-test` priority. Recorded in `docs/platform-tenancy.md`.

## Safety: nothing in the platform is cut off

- All new quotas and policies live only in catalog tenant namespaces
  (`website`, `website-test` today). `argocd`, `kube-system`, `sealed-secrets`
  and other platform namespaces get no quota and no NetworkPolicy here.
- In phase 1 no pod outside tenant namespaces names a new class; phase 2 moves
  Argo CD to `vilna-platform` only after the classes are synced everywhere.
- No class is `globalDefault`; unclassed platform pods keep priority 0, which
  is not below any service class.

## Tests

| Case | Kind | Proves |
| --- | --- | --- |
| U1 | unit (platform_tree) | PT008 accepts PriorityClass for `addon-argocd` only (PT009 pin of `global.priorityClassName` moves to phase 2) |
| U2 | unit (platform_tenancy) | expected objects: new quota keys, new priority quotas, LimitRange ephemeral; TN010 fixtures for a missing key and a missing priority quota |
| U3 | unit | the four classes: values strictly ordered platform > prod > batch > test, test and batch `Never`, none `globalDefault` |
| U4 | chart unit | `priorityClassName` rendered when set, rejected outside the enum |
| E1 | e2e T13 (k3d, CI) | test pod without class rejected by `deny-other-priority`; `vilna-prod` in test rejected; `vilna-platform` in prod rejected; over-quota test pod rejected (admission-only control: a prod pod keeps its UID and phase Running; preemption safety comes from `vilna-test` `Never` and the class order, not from this check) |
| U5 | unit (platform_tree) | the PriorityClass set of the `render_argocd` output equals the reviewed four (PT013 `--helm`); an extra, missing or changed class fails (the pod-template check moves to phase 2) |
| U6 | unit (platform_tenancy) | TN010: a class above `vilna-prod` that is not in `DENY_PRIORITY["prod"]` fails |
| E2 | e2e matrix (existing) | `T6 none (test) -> prod-a` blocked |
| E3 | e2e (k3d, CI) | the four classes exist live with the chart values, preemptionPolicy and `globalDefault: false`; the e2e no longer creates stand-in classes (`PRIORITY_CLASSES` fixture removed), so a missing or changed chart class fails the run |
| E4 | phase 2 | every live Argo CD core pod has `.spec.priority == 1000000` (removed from this PR) |

e2e adjustments forced by D3 and D4 (gate review, round 1):

- probe pods, Jobs and admission pods in `*-test` tenant namespaces set
  `priorityClassName: vilna-test`; prod probe pods stay unclassed;
- `_check_defaults` expects the new ephemeral-storage LimitRange defaults;
- the T13 rejection needle changes from `deny-prod-priority` to
  `deny-other-priority`;
- the render pass and fail fixtures are regenerated.

## Documented caveats

- The kubelet ranks eviction candidates first by usage above requests, then
  by priority. A prod pod above its requests can go before a test pod within
  its requests; "test first" holds inside each group. Services keep requests
  honest (LimitRange defaults, S4.9 sizing).
- `vilna-platform` (PreemptLowerPriority) may preempt prod pods and unclassed
  platform pods (Sealed Secrets, data tier until opt-in); platform add-ons
  should opt into `vilna-platform`. Notable on the one-node rehearsal cluster.
