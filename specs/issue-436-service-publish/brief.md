# Brief: S6.1 `service-publish.yml` (#436)

Epic #318 (E6) · Phase P1 · Milestone M-WEB · Size 3 days · Depends on: S4.1 (#419, PR #781).
Traces: FR-35 (build, SBOM, provenance, push by digest), FR-39 (multi-arch).

## Problem

Every service repository will publish container images to GHCR. Without one
reviewed reusable workflow, each repository would build differently, could push
single-architecture or partial images, and would have no SBOM or provenance for
S6.2 to sign and for S6.3/S6.4 to verify.

## Goal

1. **Reusable workflow** `.github/workflows/service-publish.yml` (`on: workflow_call`):
   - builds linux/amd64 and linux/arm64 in one BuildKit build;
   - attaches a syft SBOM attestation and SLSA provenance (`mode=max`) per platform
     to the image index;
   - pushes the untagged index by digest to `ghcr.io/vilnacrm-org/<repository name>`
     only for a `push` event on `refs/heads/main` of a `vilnacrm-org` repository; every other event pushes to a
     job-local registry instead (dry run with the same code path);
   - verifies the pushed index (both platforms, SBOM and provenance present);
   - exports per-platform SPDX SBOMs with the syft CLI as a workflow artifact;
   - outputs `image` and `digest`.
2. **Pins.** syft, buildx and every container image the workflow runs are pinned
   in `platform/versions.yaml` and copied into the workflow; a new validator rule
   fails when the copy drifts.
3. **Self-test.** `.github/workflows/service-publish-selftest.yml` calls the real
   reusable workflow on pull requests and pushes to `main` against the job-local
   registry: a passing fixture proves acceptance 1; a fixture that fails only on
   arm64 proves acceptance 2 (nothing in the registry).

## Users

- Service repositories (the gateway adopts it in S16.2; S24.2 first proves it in a
  workflow test repository) call the workflow pinned
  by commit SHA.
- S6.2 (signing, attestations), S6.3 (release PR), S6.4 (admission) and S24.2
  (native arch matrix with smoke tests) build on its outputs.
- Maintainers review pin bumps in `platform/versions.yaml`.

## In scope

- New: `service-publish.yml`, `service-publish-selftest.yml`, fixtures under
  `tests/fixtures/service-publish/`, `docs/service-publish.md`, contract tests.
- Changed: `platform/versions.yaml` (`tools.syft`, `tools.buildx`, new
  `build_images` block), `scripts/platform_versions.py` (schema + rule PV014),
  its tests and fixtures, `docs/platform-versions.md`, `scripts/deployment_scopes.py`
  (classify `.github/workflows/service-*.yml`) and its tests.

## Out of scope

- cosign keyless or key signatures, attestations pushed as signed bundles,
  `actions/attest-build-provenance`, OCI chart push (S6.2, human-gated key custody).
- Release PR dispatch (S6.3), admission policies (S6.4/S6.5).
- Native arm64 runners and per-architecture smoke tests (S24.2).
- The quality gate on the exact commit (S36.1).
- Any real GHCR push from this repository. Renovate automation for the new pins.

## Constraints

- No live cloud credentials in CI; no static credentials; GITHUB_TOKEN only, with
  `packages: write` on the publish job only.
- Actions pinned by 40-hex SHA; container images pinned by `sha256` digest.
- `${{ inputs.* }}` never appears inside `run:`; inputs pass through `env:`.
- 100% line and branch coverage for changed Python under `scripts/`.
- Tool releases at least 14 days old at adoption (PV007).
