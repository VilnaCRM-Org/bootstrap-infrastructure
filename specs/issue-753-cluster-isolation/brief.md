# Brief: issue-753-cluster-isolation (S38.5)

Issue: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/753
Story: `specs/issue-307-k8s-native-platform/epics.md` S38.5 (FR-106, FR-29), R57.

## Goal

Test and prod share one k3s cluster (three Contabo VPS 8 nodes; the one-node
rehearsal cluster runs the same tree). Test must not hurt prod: a test quota
breach is rejected without evicting prod, a test pod cannot reach a prod pod,
and under node pressure test pods go first.

## Already shipped by S4.4 (#422, merged)

- Per-namespace `default-deny`, `allow-dns`, `allow-same-namespace`, ingress
  from `edge` or the same-env `api-gateway`, egress classes per env (data tier
  `databases`/`kafka`/`valkey` resolve to `<ns>-test` for test), TN009 forbids
  cross-env selectors, and the e2e probe matrix proves `T6 none -> prod-a`
  blocked on k3d in CI (`platform-ci.yml`, `make test-platform-cluster`).
- ResourceQuota `tenancy` (CPU, memory, pods, no LoadBalancer/NodePort) and
  LimitRange `tenancy` with placeholder sizes; test quota `deny-prod-priority`.

## This story adds

1. PriorityClasses `vilna-platform`, `vilna-prod`, `vilna-batch`, `vilna-test`
   (platform above services above batch, test lowest), shipped with the Argo CD
   add-on so they exist before any pod that names them.
2. Argo CD pods run at `vilna-platform`: deferred to a phase-2 follow-up PR
   (security review F1, PreSync hook ordering).
3. Priority enforcement quotas: test namespaces admit only `vilna-test`; prod
   namespaces refuse `vilna-platform` and the `system-*` classes.
4. The amended S4.4 hand-over: `requests.storage`, `persistentvolumeclaims`,
   ephemeral storage, `count/configmaps|secrets|services|jobs.batch` per env,
   plus LimitRange ephemeral-storage defaults.
5. Optional `priorityClassName` in the `vilna-service` library chart.
6. e2e admission cases for the new quotas and the "no prod eviction" check.
7. The off-peak load-test window, documented for the k6 story.

## Out of scope

- k6 Jobs and probes (no k6 harness exists yet; the window is recorded for
  the load-test story).
- CPU and memory size numbers beyond the current `small` size (S4.9 owns the
  capacity recheck against the node overhead budget).
- Any live cluster change. Argo CD applies the tree after the owner merges.
