# Epics and stories: S6.2 dual cosign signing, attestation and chart push (#437)

Epic E6 (#318). One story, one PR on top of `main` (7827555), in six ordered tasks.
The tasks share `service-publish.yml` and its contract test, so one implementer
runs them in order. The story card says 3 days; after the readiness review
(provenance content checks, per-platform coverage, error-text negatives) the
estimate is 3.5–4 days (T0 0.5, T1 0.5, T2 1.5, T3 0.5, T4 0.75, T5 0.25).

Split option, if the PR grows too large for one review: PR 1 carries T0–T3 and
the T4 cases that prove AC1 and AC2; PR 2 carries the remaining T4 contract
hardening and T5 docs. #437 stays open until PR 2 merges.

## Story S6.2

As a release manager, I want keyless and key cosign signatures of the image and
chart, attested SBOM and provenance, and the OCI chart push, so that clients can
verify offline with the key and online keylessly.

- AC1: Given a published digest, when both signatures are verified, then they
  verify, and the attestations are present.
- AC2: Given the key unavailable, when the workflow runs, then it fails rather
  than publishing keyless only.

Human-only part: owner item O1 (architecture.md, "Owner key set-up"). It is not a
task of this PR and does not block the merge.

### T0 Local smoke (research.md F1–F10; F9 needs the first PR CI run)

Pinned cosign 3.1.6 and helm 3.22.1 after sha256 checks, a disposable
`registry:3.0.0` on `127.0.0.1:5055`, the S6.1 `ok` fixture built multi-arch, an
ephemeral key pair with a random password, and the fixture chart. Record results
and any fallback in research.md, "Local smoke". Remove all containers, keys and
files afterwards. One E2E-style run at a time on the maintainer host. No keyless
step locally.

| Case | Type | Expected |
| --- | --- | --- |
| key sign `--recursive`, verify, verify `--offline=true` | positive | exit 0 |
| verify with the decoy key | negative | non-zero, error text recorded |
| attest spdxjson x2 and slsaprovenance1 x2, verify-attestation | positive | 2 envelopes per type, subject = index digest |
| helm push `--plain-http`, cosign sign and verify the chart digest | positive | digest line parsed from combined stdout and stderr; verify exit 0 |
| build with `--attest type=provenance,mode=max,version=v1` | positive (F7) | each platform predicate is SLSA v1 with a non-empty `buildDefinition.buildType`; `--type slsaprovenance1` accepts it |
| compare the per-platform provenance predicates | boundary (F8) | the pair differs after `jq -S -c`; no SPDX difference check (identical package lists are legitimate, CI run 50642405331) |
| record attestation sizes of the fixture | info | sizes written to research.md (Rekor limit note) |

### T1 Pins, PV014 rows and PV015 (SG-FR12, SG-FR13, SG-NFR4, SG-NFR5)

Files: `platform/versions.yaml`, `scripts/platform_versions.py`,
`tests/unit/test_platform_versions.py`, `tests/unit/test_platform_versions_cli.py`,
`tests/fixtures/platform/policy/**`, `docs/platform-versions.md`.

| Case | Type | Expected |
| --- | --- | --- |
| real file with `tools.cosign` and the workflow env copies | positive | `check` and `ci` exit 0 |
| cosign adopted 13 days after release | boundary | PV007; 14 days passes |
| `tools.cosign` without `linux-arm64` sha256 | negative | PV030 |
| cosign version changed against base with unchanged sha256 | negative | PV009 |
| `tools.cosign` absent in the real file | negative | PV014 (pin missing) |
| `tools.cosign` absent in a non-real document | boundary | pass; existing fixtures unchanged |
| `COSIGN_SHA256` or `HELM_VERSION` differs or is missing in the workflow | negative | PV014 naming the key |
| `platform/signing/cosign.pub` absent, `COSIGN_PUBLIC_KEY: ""` | positive | pass (state of this PR) |
| file absent, env set | negative | PV015 |
| file with one PEM public key, env equal (trailing newline differences) | positive | pass |
| file and env differ | negative | PV015 |
| file contains `PRIVATE KEY` | negative | PV015, private-key message |
| file with two PEM blocks or a bad body line | negative | PV015 |
| `fixtures` command and `real-*` policy files | regression | no PV014 or PV015 findings |
| `install-tools` | regression | still installs only helm and kubeconform by default |

### T2 Workflow signing, attestation and chart (SG-FR1–SG-FR11, SG-NFR1–SG-NFR3, SG-NFR6, SG-NFR7)

Files: `.github/workflows/service-publish.yml`.

| Case | Type | Expected |
| --- | --- | --- |
| self-test `ok` on a same-repository PR | positive (AC1 path) | index and both platforms verify with key, `--offline=true` and keyless; 2 SBOM and 2 provenance attestations per method; chart pushed, signed and verified both ways; `signatures=key+keyless` |
| decoy key and wrong repository | negative | both verify calls fail with their expected error text; step green |
| decoy or wrong-repository verify fails with another error (for example network) | negative | step fails (contract test of the matcher) |
| provenance predicate empty, missing `buildDefinition.buildType`, or not SLSA v1 | negative | "Sign and attest the image" fails before any attest call (contract test on sample JSON) |
| decoded provenance `buildType` differs from the `imagetools inspect` value, or the decoded predicates differ from the per-platform inputs | negative | "Verify the image signatures and attestations" fails (contract test on sample JSON) |
| the two per-platform provenance predicates are equal | negative | step fails: per-platform coverage cannot be proven; identical SBOM package lists pass (SBOM coverage: two `syft scan --platform` exports plus the attested-equals-exported check) |
| build step without `version=v1` | negative | `test_build_step_flags_are_atomic_and_attested` fails |
| main push of this repository | positive | same as `ok`, keyless identity with `refs/heads/main` |
| fork PR, Dependabot PR | boundary | keyless skipped with a warning and reason; `signatures=key`; job green |
| push in a fork of this repository (owner not `vilnacrm-org`) | boundary | keyless skipped (reason "not a vilnacrm-org repository"); `assert` accepts `key` because `github.repository` is not `VilnaCRM-Org/bootstrap-infrastructure` |
| `ghcr` effective target without secrets, pin or OIDC | negative (AC2) | "Require the signing key" exits 1; no checkout, build or push (contract test) |
| key that does not match the pin | negative | "Prepare the signing key" exits 1 before the registry and build steps (contract test with stub) |
| `ephemeral` on the `ghcr` target | negative | resolve exits 1 |
| chart named differently from the image, a symlink in the chart, missing `Chart.yaml` | negative | fail before the build |
| `expect-build-failure` run | regression | signing and chart steps skipped; S6.1 assertion unchanged |

### T3 Self-test and fixture (SG-FR5, SG-FR14)

Files: `.github/workflows/service-publish-selftest.yml`,
`tests/fixtures/service-publish/chart/Chart.yaml`.

| Case | Type | Expected |
| --- | --- | --- |
| `key-missing` job | negative (AC2 runtime) | green; `signing-key=missing`; `digest`, `signatures`, `chart` empty; build and push steps skipped; summary says nothing was built |
| `assert` job | positive | checks of architecture.md, "Self-test" pass |
| calling job without `id-token: write` | negative | actionlint or contract test fails |

### T4 Contract tests (all SG-FR, SG-NFR1–SG-NFR3)

Files: `tests/unit/test_service_publish_workflow_contracts.py`.
Cases: the list in architecture.md, "Tests". Each new assertion must fail on a
mutated copy of the workflow where that is cheap (S6.1 pattern).

### T5 Docs (SG-FR15)

Files: `docs/service-publish.md`, `docs/platform-versions.md`.
Content: caller snippet with `id-token: write` and explicit `secrets:`; key
modes; new inputs and outputs; verification commands for clients (keyless with
issuer, identity regexp and the extension flags for `refs/heads/main` and `push`;
key with `platform/signing/cosign.pub`); owner key set-up O1; limitations (GHCR
path unproven until O1 and S24.2/S16.2; chart tag overwrite; fork PRs and forks
of this repository skip keyless and sign with the key only; Rekor exposure:
keyless certificates name the calling repository, so private repositories leak
their names, and very large SBOMs may hit Rekor size limits); handoffs S6.3, S6.4, S6.8, S7.11, S20.1. Replace the S6.1 line "The
provenance and SBOM are unsigned".

## Validation commands (no cloud credentials)

- `make test-platform-versions` (PV014, PV015, fixtures)
- `make test-unit` and `make test-coverage` (contract tests, 100% coverage)
- `make test-quality`
- `make test-repo-hygiene` (actionlint, yamllint)
- `make test-dispatch-guards`
- `make test-security` (gitleaks: no private key committed)
- PR CI run of `service-publish-selftest.yml` on the PR head: the AC evidence.

Run at most two test runners at a time and the T0 smoke alone.

## Dependencies and order

T0 → T1 → T2 (PV014/PV015 read the workflow env) → T3 → T4 → T5. No state, IAM,
backend or Pulumi stack change. No AWS.
