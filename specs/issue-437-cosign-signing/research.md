# Research: S6.2 dual cosign signing, attestation and chart push (issue #437)

Date: 2026-12-20. Story: `specs/issue-307-k8s-native-platform/epics.md`, S6.2.
Traces: FR-35 (sign image and chart both ways, attest SBOM and provenance, push the
OCI chart), FR-78 (key signature as the signature authority for on-prem and
air-gapped clients), ADR-25 (dual signing; keyless only is rejected).
Depends on S6.1 (#436, merged in a256546). This branch starts from 7827555.

## Question

How should `service-publish.yml` sign the published image index and an optional
service chart twice (cosign key and cosign keyless), attest the SBOM and the SLSA
provenance both ways, push the chart to `oci://<registry>/charts/<svc>`, and fail
closed when the key is missing, with every tool pinned through
`platform/versions.yaml` and with CI proof that needs no real key?

## Findings

### Where signing must run

- S6.1 pushes to a job-local `registry` container in every run except a main push
  of a `vilnacrm-org` repository. That registry dies with the job. Signing,
  attesting and verifying must therefore run in the same `publish` job, after the
  push and before the job ends. A second job cannot reach the image.
- A reusable workflow runs in the caller repository and cannot run this
  repository's `scripts/*.py` at its own ref (S6.1 decision D2). The new logic stays
  inline `bash` in the workflow, like S6.1. Python changes are limited to the pin
  validator `scripts/platform_versions.py`.

### cosign release

| Release | Published (UTC) | Note |
| --- | --- | --- |
| v3.1.7 | 2026-12-17 | ECDSA P-384 support for future public-good keys. Too young for PV007 (14 days). |
| v3.1.6 | 2026-11-25 | Fixes four security advisories. Passes PV007 from 2026-12-09. **Chosen.** |
| v2.6.6 | 2026-12-03 | v2 maintenance line. policy-controller v0.15 moved to cosign v3. Rejected. |

Pin evidence for v3.1.6, read from `cosign_checksums.txt` of the release on
2026-12-20 (single binaries, no archive):

- `cosign-linux-amd64`: `318a99ade4156a0c4113aa983b46c0a0830fa7896a096c63121ee47b610a94c6`
- `cosign-linux-arm64`: `bbb2ebc765f483cf9fac42da8763dddc2b55b350ee12ea0c44a520a6d6d52334`
- URL: `https://github.com/sigstore/cosign/releases/download/v3.1.6/cosign-linux-amd64`

cosign v3 defaults that matter here (to confirm in the T0 smoke, see below):

- `--new-bundle-format` is on: signatures and attestations are Sigstore bundles
  stored as OCI referrers, with the referrers tag schema as fallback when the
  registry has no referrers API.
- `--use-signing-config` is on: Fulcio, Rekor and timestamp URLs come from the
  signing config in the Sigstore TUF root. Key signatures are also logged in
  Rekor unless the caller turns the log off.
- `--yes` skips the upload consent prompt and is required in CI.
- `cosign generate-key-pair` reads the password from `COSIGN_PASSWORD` and writes
  an encrypted ECDSA P-256 key. `--key env://COSIGN_PRIVATE_KEY` reads the key from
  the environment, so the private key never touches the disk.
- Keyless signing in GitHub Actions uses the ambient OIDC token when the job has
  `id-token: write` (`ACTIONS_ID_TOKEN_REQUEST_URL` is set).
- go-containerregistry uses plain HTTP for `localhost:<port>`, so the job-local
  registry should need no extra cosign flag.

### helm

`tools.helm` is already pinned (3.22.1, released 2026-10-15, tarball sha256
`896cf636…a0ea` for linux-amd64, member `linux-amd64/helm`). The workflow reuses
that pin; no new helm pin is needed. `helm push <tgz> oci://<registry>/charts`
stores the chart as `<registry>/charts/<chart name>:<version>` and prints
`Digest: sha256:<hex>`. `--plain-http` is needed for `localhost:5000`.

### Keyless certificate identity of a reusable workflow

Fulcio sets the certificate SAN from the `job_workflow_ref` claim. For a reusable
workflow this is the called workflow, at the ref the caller used:
`https://github.com/VilnaCRM-Org/bootstrap-infrastructure/.github/workflows/service-publish.yml@<ref>`.
A service that pins by 40-hex SHA gets `@<sha>`; the self-test gets
`@refs/pull/<n>/merge` or `@refs/heads/main`. The calling service shows up in the
certificate extensions: source repository, workflow ref (`refs/heads/main`),
trigger (`push`) and commit SHA. In-workflow keyless verification therefore uses
an anchored identity regexp on the bootstrap workflow path plus the extension
flags `--certificate-github-workflow-repository`, `-ref`, `-trigger` and `-sha`.
This matters for S6.3 and S6.4 (see architecture.md, "Handoffs").

### Fork pull requests

A pull request from a fork gets a read-only `GITHUB_TOKEN`, no secrets and no OIDC
token. Keyless signing cannot run there. The local target signs with an ephemeral
key and needs no secret, so only keyless is affected.

A fork of this repository owned by another account can get an OIDC token on its
own pushes, but its certificate names `<fork owner>/<fork>/…/service-publish.yml`,
which the anchored identity regexp rejects. Keyless therefore runs only when the
calling repository's owner is `vilnacrm-org`.

### policy-controller compatibility

policy-controller merged Sigstore bundle support in April 2025 (PR 1725) and moved
to cosign v3 in v0.15.0 (2026-03-26). S6.4 must configure its policy for the bundle
format that S6.2 produces. This is a handoff, not an S6.2 change.

### Repository constraints

- `tools.*` accepts optional publish tools through `PUBLISH_TOOL_NAMES = ("syft",
  "buildx")`; adding `cosign` there keeps every existing fixture valid.
- PV014 maps workflow `env:` keys to pin paths in `_WORKFLOW_PINS`. New rows cover
  cosign and helm. PV015 is free for the signing public key file.
- `platform/` paths are already classified as Kubernetes platform inputs by
  `scripts/deployment_scopes.py`; `.github/workflows/service-*.yml` too.
- `.github/CODEOWNERS` has no catch-all and is kept equal to the governance path
  list. Adding `platform/signing/` there would widen governance scope; this story
  does not do it.
- The repository is public, so Rekor entries that name it reveal nothing new.
- No `COSIGN_*` secret exists in the repository or organisation today.

## Facts to confirm in the T0 local smoke

The implementer runs one local smoke before writing the workflow, against a
disposable `registry:3.0.0` container on `127.0.0.1:5055`, with the pinned cosign
and helm binaries after checksum verification. Keyless cannot run locally (no
GitHub OIDC); its first proof is the PR CI run.

| # | Fact | Fallback if false |
| --- | --- | --- |
| F1 | `cosign sign --yes --recursive --key env://COSIGN_PRIVATE_KEY` signs a localhost index and both platform manifests | Drop `--recursive`, sign the index only, and record it |
| F2 | `cosign verify --key` and `--offline=true` verify those signatures | Use `--offline=true` only after an online verify in the same job; record |
| F3 | `cosign attest --type spdxjson` and `--type slsaprovenance1` attach two attestations of each type to the index, and `verify-attestation` prints one JSON envelope per verified attestation | Adapt the jq count; keep the count assertion |
| F4 | Verify with a decoy public key exits non-zero with a "no matching signatures"-style error | Match the actual error text in the assertion |
| F5 | `helm push --plain-http` to `oci://localhost:5055/vilnacrm-org/charts` prints `Digest: sha256:…`, and cosign signs and verifies that digest | Read the digest from `helm push` JSON output or the registry API |
| F6 | No HTTP flag is needed for cosign on `localhost` | Add the HTTP flag on the local target only; a contract test keeps it off the GHCR path |
| F7 | With `--attest type=provenance,mode=max,version=v1`, BuildKit v0.35.1 writes an SLSA v1 predicate per platform (`predicateType` `https://slsa.dev/provenance/v1`, non-empty `.buildDefinition.buildType`); `imagetools inspect --format '{{json .Provenance}}'` returns it under `.["linux/<arch>"].SLSA`; `cosign attest --type slsaprovenance1` accepts it and `verify-attestation` returns it unchanged after `jq -S -c` normalisation | If the inspect path differs, read the provenance from the attestation manifest blob; if BuildKit rejects `version=v1`, stop and escalate (do not attest a v0.2 predicate as `slsaprovenance1`) |
| F8 | The two per-platform SPDX files differ, and the two per-platform provenance predicates differ, after `jq -S -c` | If the provenance predicates are equal, prove per-platform coverage through the SBOMs only and record it |
| F9 | Keyless verify with a wrong `--certificate-github-workflow-repository` fails with a certificate-extension mismatch error | Match the actual error text in the assertion (checked in the first PR CI run, keyless cannot run locally) |
| F10 | `helm push` writes the `Digest:` line to stdout or stderr | Capture both streams (`2>&1`) before the regex in every case |

### BuildKit provenance version

S6.1 passes `--attest type=provenance,mode=max` with no `version`. Depending on
the BuildKit and buildx defaults, that can produce an SLSA v0.2 predicate. S6.1's
local smoke saw SLSA v1 fields, but the plan must not depend on a default. S6.2
adds `version=v1` to the build flag, so the predicate always matches
`cosign attest --type slsaprovenance1`.

### Rekor exposure

Every keyless signature puts a Fulcio certificate in the public Rekor log. That
certificate names the calling repository, its ref and the workflow. A private
service repository therefore leaks its name. Key signatures and attestations are
logged too. Rekor limits entry size; with the bundle format it stores DSSE
envelope hashes, but a very large SBOM may still hit a limit. T0 records the
fixture sizes; the first large service is the real test (docs limitation).

If any fact fails without a fallback, the implementer stops and records it in this
file before changing the design.

## Local smoke (T0, 2026-12-20)

Run on the maintainer host with the pinned cosign 3.1.6 (sha256 verified against the
pin), helm 3.22.1 and syft 1.57.2 (sha256 verified), a disposable
`registry:3.0.0` on `127.0.0.1:5055`, the S6.1 `ok` fixture built multi-arch with
`--attest type=provenance,mode=max,version=v1` on BuildKit v0.35.1, and ephemeral key
pairs with random passwords. Everything (containers, builder, keys, files) was
removed afterwards. After the workflow was written, its extracted step scripts were
also run end to end in the same way on `localhost:5000` with the local target and an
ephemeral key (no keyless): resolve, key requirement, prepare, package, build,
verify, syft export, sign and attest, verify, chart push, chart sign and verify, all
exit 0.

| # | Result | Evidence |
| --- | --- | --- |
| F1 | Confirmed | `cosign sign --yes --recursive --key env://COSIGN_PRIVATE_KEY` on the index signed the index and both platform manifests (four `Signing artifact` rounds, including the attestation manifests); exit 0. |
| F2 | Confirmed | `cosign verify --key` exit 0 on the index and on both platform digests; `--offline=true` exit 0 ("Existence of the claims in the transparency log was verified offline"). cosign 3.1.6 prints that `--offline` is deprecated but honours it. |
| F3 | Confirmed | Two `attest` calls per type (`spdxjson`, `slsaprovenance1`) on the index; `verify-attestation` printed two envelopes per type, `predicateType` `https://spdx.dev/Document` and `https://slsa.dev/provenance/v1`, subject sha256 = index digest. |
| F4 | Confirmed with another text | A decoy public key exits 1 with `no matching attestations: failed to verify log inclusion: transparency log certificate does not match`, not "no matching signatures". The workflow matches `no matching (signatures\|attestations)`; a network error does not contain either. |
| F5 | Confirmed | `helm push --plain-http` printed `Pushed: localhost:5055/vilnacrm-org/charts/bootstrap-infrastructure:0.1.0` and `Digest: sha256:<64 hex>`; cosign signed and verified `charts/bootstrap-infrastructure@<digest>`. |
| F6 | Confirmed | No HTTP flag was needed for cosign on `localhost:<port>`; the workflow has none. |
| F7 | Confirmed, with one limit | BuildKit v0.35.1 accepts `version=v1`; each platform predicate has a non-empty `buildDefinition.buildType` (`https://github.com/moby/buildkit/blob/master/docs/attestations/slsa-definitions.md`); `imagetools inspect --format '{{json .Provenance}}'` returns it under `.["linux/<arch>"].SLSA`; `cosign attest --type slsaprovenance1` accepts it. The limit: `cosign attest` stores the typed SLSA v1 predicate, so the decoded predicate keeps `buildDefinition` byte-equal (after `jq -S -c`) but drops BuildKit's extra `runDetails` fields (`runDetails.builder.id`, `runDetails.metadata.buildkit_*`). The workflow therefore compares `.buildDefinition` for provenance and the whole predicate for SPDX (the SPDX sets are fully equal). Plan deviation, recorded in run-summary.md. |
| F8 | Confirmed for provenance; SPDX difference check removed (final gate 1, CI) | The two per-platform provenance `buildDefinition` objects differ after `jq -S -c`, and the workflow still requires that. For SPDX, a whole-document comparison is vacuous (syft writes a random `documentNamespace` and `created`), and a package-list comparison failed in CI (run 50642405331, job 156265330228, `the SPDX package lists of both platforms are equal`) because a multi-arch image can list the same packages on both platforms. Decision: no SPDX difference check. Per-platform SBOM coverage rests on the two `syft scan --platform` exports plus the verify-step check that the decoded attested predicates equal the two exported files. A contract test covers identical package lists passing the sign step. |
| F9 | Confirmed locally with a public GitHub-signed image (review round 1) | Command (scratch cosign 3.1.6, sha256-verified, read-only): `cosign verify --certificate-oidc-issuer https://token.actions.githubusercontent.com --certificate-identity-regexp '^https://github\.com/aquasecurity/trivy/' --certificate-github-workflow-repository VilnaCRM-Org/not-a-repository ghcr.io/aquasecurity/trivy:0.58.0`. Exit 1, text `Error: no matching signatures: expected GitHub Workflow Repository not found in certificate`. The correct repository `aquasecurity/trivy` exits 0. Other mismatches differ: a wrong trigger gives `no matching signatures: expected GitHub Workflow Trigger not found in certificate`, a wrong identity gives `no matching signatures: none of the expected identities matched ...`. The workflow now matches exactly `no matching signatures: expected GitHub Workflow Repository not found in certificate` for the wrong-repository negative; the decoy-key matcher is unchanged. PR CI confirmed the real keyless run (`signatures=key+keyless`). | **Superseded by the F9 update below: the matcher sentence in this row (`no matching signatures: expected GitHub Workflow Repository not found in certificate`) was replaced by the bundle-path matcher.**
| F10 | Confirmed | `helm push` writes `Pushed:` and `Digest:` to stderr and nothing to stdout, so the workflow captures `2>&1` before the regex. |

Sizes of the fixture attestations (Rekor limit note): SPDX document about 235 KB per
platform (235 410 and 235 413 bytes), SLSA v1 provenance about 7.6 KB per platform.
Both were accepted when signing with a key (key signatures are logged in the public
Rekor log, so the local smoke wrote entries for throwaway keys and a fixture digest).

## Rejected options

- Keyless only (ADR-25), or key only.
- `actions/attest-build-provenance`: keyless only, stores attestations in the
  GitHub attestation API, adds third-party action code.
- `sigstore/cosign-installer` and `azure/setup-helm`: third-party action code;
  checksum-verified binaries keep every pin in `versions.yaml` (S6.1 decision D3).
- `--tlog-upload=false` for key signatures: loses the public record of key use,
  which is the main way to detect a stolen key. Air-gapped verification is S6.8.
- cosign v2.6.6: older line; downstream policy-controller already uses v3.
- Signing in a second job: the job-local registry is gone by then.
- Running a Python helper from this repository inside the reusable workflow: no
  trusted ref to check it out at (S6.1 D2).

### F9 update (CI, review round 3)

The text recorded above came from a legacy (non-bundle) signature on the trivy image. Our own signatures are Sigstore bundles, and cosign 3.1.6 verifying them prints (PR CI, run 50627854630): `failed to verify certificate identity: no matching CertificateIdentity found, last error: expected GithubWorkflowRepository to be "VilnaCRM-Org/not-a-repository", got "VilnaCRM-Org/bootstrap-infrastructure"`. The workflow uses the bundle-path text: it requires `expected GithubWorkflowRepository to be "<wrong value>"`, built from the same variable passed to `--certificate-github-workflow-repository` and regex-escaped. Only the image has a wrong-repository check; the chart step has only the decoy check.
