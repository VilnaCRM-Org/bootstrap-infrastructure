# PRD: issue-753-cluster-isolation (S38.5)

Traces: FR-106, FR-29, R57. Design: `architecture.md`.

## Requirements

| ID | Requirement | Source | Tests |
| --- | --- | --- | --- |
| R1 | PriorityClasses `vilna-platform` > `vilna-prod` > `vilna-batch` > `vilna-test`; test and batch `preemptionPolicy: Never`; none `globalDefault`; shipped with the argocd add-on, `Prune=false,Delete=false` (pinned by PT013) | FR-106, story text | U1, U3 |
| R2 | Deferred to phase 2 (issue #809): Argo CD pods run at `vilna-platform` and PT009 pins the value. Phase 1 must not class Argo CD (PreSync hook deadlock, security review F1) | task (platform above services) | U1 (phase 2) |
| R3 | Test namespaces admit only `vilna-test` pods (`deny-other-priority`); prod namespaces refuse `vilna-platform` and `system-*` (`deny-platform-priority`) | AC1, AC3 | U2, E1 |
| R4 | `tenancy` quota adds `requests.storage`, `persistentvolumeclaims`, `requests.ephemeral-storage`, `limits.ephemeral-storage`, `count/configmaps`, `count/secrets`, `count/services`, `count/jobs.batch` per env; LimitRange adds ephemeral-storage default request, default limit and max | S4.4 amended AC | U2 |
| R5 | `vilna-service` chart accepts optional `priorityClassName` (enum) and renders it into pod templates | FR-106 (test workloads use `vilna-test`) | U4 |
| R6 | A test pod over quota is rejected; a prod control pod keeps its UID and Running phase | AC1 | E1 |
| R7 | A test pod cannot connect to a prod pod (CI) | AC2 | E2 (existing T6) |
| R8 | Under memory pressure test pods are evicted first | AC3 | U3 (ordering), E1 (classes live) |
| R9 | Off-peak load-test window documented (01:00-05:00 UTC) for the k6 story | FR-106 | doc review |
| R10 | No quota, policy or class change reaches platform namespaces (argocd, kube-system, sealed-secrets) | task safety | U2 (render keys only tenant ns), review |

## NFR

- NFR-29: Python helpers, 100 % branch coverage of `scripts/platform_tree.py`
  and `scripts/platform_tenancy.py`; `make test-platform-tree`,
  `make test-platform-tenancy`, `make test-library-chart` green.
- NFR-13: no public Service (unchanged `services.*: "0"`).
- No live infrastructure change; Argo CD applies after merge.

## Deferred

- k6 Jobs and the k6 run in the window with prod probes (FR-106 acceptance):
  S9.9, issue #476 (no k6 harness exists yet).
- Argo CD at `vilna-platform` (R2): phase 2, issue #809.
- CPU and memory size numbers: S4.9 capacity recheck.
- FR-106 "test workloads have single instances": out of S38.5 scope; it is a
  values choice of each service chart in test (E7/E8 stories), not a cluster
  control.
- AC3 interpretation: the kubelet ranks eviction candidates by usage above
  requests first, then by priority. "Test pods go first" holds within each
  group; the class order (`vilna-test` lowest) is the S38.5 control.
