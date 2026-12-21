# Brief: S6.2 dual cosign signing, attestation and chart push (#437)

Epic #318 (E6) · Phase P1 · Milestone M-WEB · Size 3 days · Depends on: S6.1 (#436, merged).
Traces: FR-35, FR-78, ADR-25. Human-only part: the owner creates and stores the
cosign key pair (owner item O1).

## Problem

S6.1 publishes an unsigned image index with unsigned SBOM and provenance. Nothing
proves who built it. Admission (S6.4), the release PR (S6.3) and offline clients
(S6.8, S23.6) need two independent signatures: keyless for online checks of the
build identity, and a cosign key for clients that cannot reach Sigstore. There is
also no chart publication yet.

## Goal

1. **Signing in `service-publish.yml`.** After the S6.1 push and checks, the
   `publish` job signs the image index and its platform manifests with the cosign
   key, then keyless. It attests the per-platform SPDX SBOMs and SLSA provenance on
   the index digest, key first, then keyless. It verifies every signature and
   attestation both ways, and checks that a decoy key does not verify. The S6.1
   build pins its provenance to SLSA v1 (`version=v1`), and the job checks the
   attested provenance and SBOM content of each platform, not only their type.
2. **Fail closed.** A real publish (GHCR target) needs the key secrets, the
   committed public key and an OIDC token. A step right after input validation
   checks them, before checkout, build or push. A key that does not match the
   committed public key fails before the push. Any sign, attest or verify failure
   fails the job. The key always signs first, so a key failure never leaves a
   keyless-only artifact.
3. **Optional chart.** A `chart` input packages a chart directory with the pinned
   helm. Its name must equal the image name. After the image is signed and
   verified, the job pushes it to `oci://<registry>/charts`, signs the chart digest
   both ways and verifies it.
4. **Pins.** `tools.cosign` joins `platform/versions.yaml`. PV014 also covers the
   cosign and helm copies in the workflow. New rule PV015 keeps the workflow copy
   of the public key equal to `platform/signing/cosign.pub`.
5. **Self-test.** The S6.1 self-test signs with an ephemeral key generated in the
   job, signs keyless with the job's OIDC token, publishes a fixture chart, and
   adds a `key-missing` job that proves the workflow stops before any build when
   the key is absent.

## Users

- Service repositories, through the caller snippet in `docs/service-publish.md`.
- S6.3 (release PR verifies the attestation), S6.4 (admission policy), S6.8 and
  S23.6 (offline key authority), S7.11 (chart publication), S20.1 (ui-toolkit uses
  the same key secrets).
- The owner, who creates the key pair and publishes the public key.

## In scope

- Changed: `.github/workflows/service-publish.yml` (including the S6.1 build
  flag `version=v1`),
  `.github/workflows/service-publish-selftest.yml`, `platform/versions.yaml`
  (`tools.cosign`), `scripts/platform_versions.py` (cosign tool, PV014 rows, PV015),
  `tests/unit/test_platform_versions*.py`,
  `tests/unit/test_service_publish_workflow_contracts.py`, policy fixtures,
  `docs/service-publish.md`, `docs/platform-versions.md`.
- New: `tests/fixtures/service-publish/chart/Chart.yaml`.

## Out of scope

- Creating, storing or committing any real key. The public key file
  `platform/signing/cosign.pub` arrives in the owner's follow-up PR (O1).
- Real GHCR publication and verification with the owner's key (BLOCKED, external).
- Release PR dispatch (S6.3), admission policies (S6.4), custom trust root and
  air-gapped verification guide (S6.8, S23.6), chart version immutability and
  chart-only publication (S7.11).
- Moving the key into a protected `publish` environment (S6.3 creates those
  environments; see architecture.md, decision D5).
- CODEOWNERS changes for `platform/signing/`.

## Constraints

- No AWS, no Pulumi stack, no live apply. No cloud credentials in CI.
- No real private key anywhere: CI uses ephemeral keys made in the job.
- Actions pinned by 40-hex SHA; binaries checked by sha256; images by digest.
- `${{ inputs.* }}`, `${{ secrets.* }}` and `${{ github.event.* }}` never appear in
  `run:`; values pass through `env:`.
- 100% line and branch coverage for changed Python; PV007 14-day rule.
- Keep the change one reviewable PR. Estimate after the readiness review:
  3.5–4 days (epics-stories.md has a split option).
