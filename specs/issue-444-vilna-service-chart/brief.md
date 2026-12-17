# Brief: S7.1 `vilna-service` skeleton, schema and test harness (#444)

## Problem

Every VilnaCRM service will deploy to k3s with a Helm chart. Without a shared
library chart, each repository copies Rollout, probe, policy and Job manifests,
and the copies drift. Epic E7 builds that library chart. S7.1 is its first
story: the skeleton that every later E7 story (S7.2 to S7.13) extends.

## Goal

Ship `charts/vilna-service/` as a Helm library chart with:

- a typed values contract in `values.schema.json` that Helm enforces on every
  render of a consuming chart;
- one entry point, `{{ include "vilna-service.all" . }}`, so that a service
  chart's template is one line (NFR-28);
- a helm-unittest harness, `helm lint` and a schema-rejection check that run
  through a Make target and a CI workflow, with helm and the helm-unittest
  plugin pinned in `platform/versions.yaml` (S4.1).

## Target and environment

- Repository `VilnaCRM-Org/bootstrap-infrastructure`, profile target
  `target-1`, no environment. Local and CI static checks only.
- No cluster, no cloud, no registry push (OCI publish is S7.11).

## Scope

In:

1. Library chart skeleton (`Chart.yaml`, `values.yaml`, `values.schema.json`,
   `templates/_*.tpl`, `.helmignore`, `README.md`).
2. A minimal skeleton render: the ServiceAccount of the service, with the
   standard labels, so that AC1 renders a real object. S7.2 adds the workloads.
3. A test consumer chart that is shaped like a real thin service chart.
4. helm-unittest suites, positive and negative values fixtures.
5. Pins for helm-unittest in `platform/versions.yaml` and validator support.
6. A Python helper, a Make target and the `platform-library-chart.yml` workflow (named to match the existing `platform-*` path scopes).
7. Documentation `docs/vilna-service-chart.md`.

Out: Rollout, Service, HPA, PDB, probes (S7.2), NetworkPolicy (S7.3),
monitoring (S7.4), Jobs (S7.5 to S7.7), runtime config and HTTPRoute (S7.8),
the umbrella chart (S7.9), OCI publish and admission fixtures (S7.11).

## Acceptance

- AC1: Given a minimal values file, when `helm template` runs, then it renders
  and passes the schema.
- AC2: Given a values file missing a required key, when rendered, then the
  schema rejects it with the key name.
- Verification: helm-unittest and `helm lint` in CI.

## Constraints

- Pins: helm 3.22.1 (existing), helm-unittest 1.3.0 (new), both with per-arch
  sha256 and at least 14 days old.
- Repository rules: Make targets plus Python helpers in `scripts/`, 100 percent
  branch coverage, no new bash helpers, SHA-pinned actions, no AWS credentials.
- S4.1 (PR #781) is merged; this change must not alter its behaviour except to
  add the third tool.

## Deployment authorization

None needed and none requested. The change adds files and CI checks only.
