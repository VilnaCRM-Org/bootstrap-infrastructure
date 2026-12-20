# Brief: S4.4 namespace and tenancy templates

Issue: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/422 (epic #316, story S4.4, milestone M-WEB, traces FR-29, FR-13 part, NFR-13; repository rules NFR-29).
Target: `target-1` (repository root). Environment: none. Local static checks and disposable local k3d and kind clusters only.
Base: `main` at 7827555, which contains S4.2 (PR #785, merged).

## Problem

The platform tree can install Argo CD and add-ons, but nothing creates a service namespace. A service deployed today would land in a namespace with no NetworkPolicy, no quota and no Pod Security level. Nothing stops it from reaching the metadata address, a prod namespace from test, or any namespace through Argo CD. The website (M-WEB) is the first service and needs its namespaces before S8.1 discovery and the S19 website stories.

## Goal

Every service in a reviewed catalog gets a prod namespace `<service>` and a test namespace `<service>-test`. Each has PSA `restricted`, the tenancy labels, a ResourceQuota, a LimitRange and default-deny NetworkPolicies with label-gated egress by destination class. The gateway admits its serving port only from `edge` and its control port 8081 only from route-registration pods of the same env. Argo CD projects let a service write only to its own namespace (and, through a separate project, three kinds in `kafka`), and never NetworkPolicy, quota or limits. No rule allows `169.254.169.254`. A k3d test proves the denials and the positive egress cases; Argo CD fixtures prove the project scope.

## In scope

- `platform/tenancy/`: a local Helm chart (no dependency, no pin) and the tenant catalog `platform/tenancy/tenants/<service>.yaml`, starting with `website`.
- `platform/applicationsets/tenancy.yaml`: one Application `tenancy-<service>` per catalog file, in the new project `platform-tenancy`.
- `platform/projects/`: `platform-tenancy`, and per tenant `<service>`, `<service>-test` and, when the tenant uses Kafka, `<service>-kafka` and `<service>-test-kafka`.
- `scripts/platform_tenancy.py`: offline rules TN001-TN014 over the catalog, the projects and the helm render; a `projects` helper that writes the expected project files; the e2e phase that `platform_tree.py e2e` calls.
- `scripts/platform_tree.py`: PT007, PT008, PT011 and PT012 accept the tenancy objects; the e2e adds the tenancy phase and its cleanup.
- A pinned probe image in `platform/versions.yaml` `build_images`.
- Make target `test-platform-tenancy`, a step in `.github/workflows/platform-ci.yml`, unit tests at 100% branch coverage, docs.

## Out of scope

- PriorityClass objects, quota sizing, eviction tests and the off-peak window (S38.5).
- ValidatingAdmissionPolicies, including Kafka object names and RoleBinding limits (S5.3, S6.5).
- Pod labels in the library chart and the EndpointSlice Role (S7.3); the chart skeleton (S7.1, in progress elsewhere).
- `services.yaml` and the second Application for Kafka provisioning (S8.1).
- Policies of platform namespaces (`edge`, `cloudflared`, `observability`, `flags`, `kafka`, `valkey`, `databases`); each add-on story owns its own.
- Installing kubernetes-replicator or any S4.3 add-on; node public IPs (S1.8); any live cluster, cloud account or secret.

## Acceptance (verbatim from the issue)

1. Given a service namespace, When a denied connection is attempted in CI, Then it fails, and the positive egress cases (metrics push, flag evaluation, SMTP, route Job, R2 backup) pass.
2. Given an AppProject write outside its scope, When it syncs, Then it is rejected, and no rule allows 169.254.169.254.
3. Given the namespace templates, When rendered, Then a NetworkPolicy admits ingress to the gateway only from the `edge` namespace (a namespace selector, no CIDR), and the gateway control ingress on port 8081 is a template rule.

Verification: k3d NetworkPolicy tests with kube-router; AppProject fixtures. Depends on S4.2 (merged).
