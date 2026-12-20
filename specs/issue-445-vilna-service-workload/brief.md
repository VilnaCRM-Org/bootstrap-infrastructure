# Brief: S7.2 Rollout, Service, HPA, PDB and probes (#445)

## Problem

S7.1 shipped the `vilna-service` library chart with one object, a
ServiceAccount. A service still cannot run from it. Each service would write
its own Rollout, Service, probes and disruption settings, and the zero-downtime
rules of FR-43 would drift between repositories.

## Goal

Make the zero-downtime baseline the default output of `vilna-service.all`:

- a canary Argo Rollout with `maxUnavailable: 0`, 2 replicas by default
  (1 in test by one value), hostname topology spread, startup, readiness and
  liveness probes, a native `sleep` `preStop` and a grace period above
  `preStop` plus drain;
- a Service with several ports and a separate metrics port;
- the existing ServiceAccount, an optional ConfigMap, an opt-in HPA and a PDB;
- a schema and template checks that reject a liveness probe that could reach a
  downstream service, and a grace period that is too short.

## Target and environment

- Repository `VilnaCRM-Org/bootstrap-infrastructure`, profile target
  `target-1`, no environment. Local and CI static checks only.
- No cluster, no cloud, no registry push.

## Scope

In:

1. Components `configmap`, `service`, `rollout`, `hpa`, `pdb` and a
   `validate` step in the library; the ServiceAccount stays as is.
2. New values keys with defaults and a strict schema.
3. Valid and invalid fixtures and helm-unittest suites for AC1 to AC3, plus the
   two S7.1 deferrals (selector subset, pod-level token).
4. kubeconform for the Rollout kind: a vendored, hash-checked Argo Rollouts
   CRD converted to a strict schema inside the existing helper.
5. Documentation in `docs/vilna-service-chart.md`.

Out: NetworkPolicy, namespace objects, quota, LimitRange and PSA (S7.3,
S4.4); ServiceMonitor, PrometheusRule, AnalysisTemplate content and
`metrics.path` (S7.4); PreSync Job, workers and flags ConfigMap (S7.5);
`kafka-provision` (S7.6); `route-register` (S7.7); runtime-config init
container and HTTPRoute (S7.8); `trafficRouting`, shadow canary steps and
`setCanaryScale` (S37.x); the Argo Rollouts controller add-on and its pin; OCI
publish (S7.11).

## Acceptance

- AC1: Given default values, When rendered for prod, Then 2 replicas, a PDB,
  hostname spread and a grace period above preStop plus drain are present.
- AC2: Given a liveness probe that references a downstream service, When
  rendered, Then the schema or a unit test fails.
- AC3: Given values that override the probe path, add an exec `preStop`, list
  two Service ports and a separate metrics port, When rendered, Then each
  override appears and the schema rejects a probe path that references a
  downstream service.
- Verification: helm-unittest, run by `make test-library-chart` locally and in
  the `Platform Library Chart` workflow.

"Default values" are the prod profile. Test sets `replicas: 1`.

## Constraints

- Existing pins only: helm 3.22.1, helm-unittest 1.3.0, kubeconform 0.8.0 with
  Kubernetes 1.34.0 schemas. The Argo Rollouts CRD is v1.10.2 (the newest
  release at least 14 days old).
- The consumer template stays one include line (NFR-28, LC005).
- Repository rules: Make targets plus Python helpers, 100 percent line and
  branch coverage, no new bash helpers, no AWS credentials, no workflow change.
- S7.1 tests and fixtures keep passing; their assertions are scoped, not
  removed.

## Deployment authorization

None needed and none requested. The change adds chart code, test assets, a
helper extension and docs. Nothing is applied to a cluster.
