# PRD: S6.2 dual cosign signing, attestation and chart push (#437)

Story acceptance (from #437):

- AC1: Given a published digest, when both signatures are verified, then they
  verify, and the attestations are present.
- AC2: Given the key unavailable, when the workflow runs, then it fails rather
  than publishing keyless only.

## Functional requirements

| ID | Requirement | Acceptance (positive / negative / boundary) | Evidence |
| --- | --- | --- | --- |
| SG-FR1 | New inputs: `chart` (string, default empty), `signing-key` (`auto` default, `secret`, `ephemeral`), `expect-signing-key-failure` (boolean, default `false`). New `workflow_call` secrets `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD`, both `required: false`. New outputs `chart`, `chart-digest`, `signatures`, `signing-key`. | P: S6.1 callers without the new inputs still validate. N: an unknown `signing-key` value fails in the resolve step. B: empty `chart` skips every chart step. | Contract test; self-test. |
| SG-FR2 | Key mode: `auto` means `secret` when the effective target is `ghcr`, else `ephemeral`. `ephemeral` with an effective `ghcr` target fails in the resolve step. | P: PR run with `auto` signs with an ephemeral key. N: main push with `ephemeral` fails before checkout. B: `secret` on the local target is refused, except in the self-test mode `expect-signing-key-failure`, which never loads the secret. | Contract tests that run the resolve script. |
| SG-FR3 | Step "Require the signing key" runs right after the resolve step and before checkout. In `secret` mode it requires a non-empty `COSIGN_PRIVATE_KEY`, `COSIGN_PASSWORD` and `COSIGN_PUBLIC_KEY` pin. On the `ghcr` target it also requires the OIDC token endpoint. It reads the secrets only as `secrets.X != ''` booleans. It writes `key=present` or `key=missing` and fails on `missing`. | P: secrets, pin and OIDC present → `present`. N: each one missing on `ghcr` → exit 1, naming every missing item, before any push. B: `ephemeral` needs no secret. | Contract tests; self-test `key-missing`. |
| SG-FR4 | Every step after "Require the signing key" runs only when `key == present`, except exactly four: "Write the job summary", "List the local registry catalog after a failure", "Clean up the signing material" and "Log out of GHCR". | P: normal run unchanged. N: with `key=missing`, checkout, build, push, sign and chart steps are skipped. | Contract test over all steps; self-test `key-missing`. |
| SG-FR5 | `expect-signing-key-failure: true` is a self-test mode. It needs input `target: local`, `signing-key: secret` and `expect-build-failure: false`. The job succeeds only if the key check reports `missing`; a present key fails the job. | P: self-test `key-missing` green with output `signing-key=missing` and empty `digest`. N: with any other target or key mode it fails in the resolve step. | Self-test; contract tests. |
| SG-FR6 | Step "Prepare the signing key" runs before the registry, login and build steps. `secret`: `cosign public-key --key env://COSIGN_PRIVATE_KEY` must succeed (password right) and equal the `COSIGN_PUBLIC_KEY` pin. `ephemeral`: generate a key pair in `$RUNNER_TEMP/cosign` (mode 0700) with a random masked password. Both: generate a decoy key pair for the negative checks. | P: matching key passes. N: wrong password or a key that differs from the pin fails before the push. | Contract tests with a stub `cosign`; self-test `ok`. |
| SG-FR7 | Keyless runs when the OIDC endpoint exists and the lowercased owner is `vilnacrm-org`. On the local target otherwise (fork PR, Dependabot, a fork of this repository), keyless is skipped with a warning, a reason output and `signatures=key`. On `ghcr` it is never skipped (SG-FR3 fails first). | P: same-repository PR and main push → `signatures=key+keyless`. N: `ghcr` without OIDC fails before push. B: fork PR or a fork of this repository → `key`. | Contract tests; self-test `assert`. |
| SG-FR8 | The S6.1 build flag becomes `--attest type=provenance,mode=max,version=v1`. Step "Sign and attest the image": each per-platform provenance predicate must be a JSON object with a non-empty `.buildDefinition.buildType`, and the provenance `.buildDefinition` must differ per platform; SBOM per-platform coverage comes from the two `syft scan --platform` exports plus the attested-equals-exported check (research.md F8; CI run 50642405331 showed identical package lists on a multi-arch image, so no SPDX difference check exists); then `cosign sign --yes --recursive` on `<image>@<digest>` with the key, then keyless. Then `cosign attest --yes` on the index digest: the SPDX SBOM of each platform (`--type spdxjson`) and the SLSA v1 provenance of each platform (`--type slsaprovenance1`), all with the key first, then all keyless. | P: 1 signature per method on the index and each platform manifest; 2 SBOM and 2 provenance attestations per method. N: any cosign failure fails the step; an empty or non-v1 provenance predicate, or equal per-platform provenance predicates, fail before any attest call. | Self-test verify step; contract test of order. |
| SG-FR9 | Step "Verify the image signatures and attestations": `cosign verify` with the key (and once with `--offline=true`) and keyless on the index and both platform digests. `cosign verify-attestation` for both types and both methods must return exactly 2 statements, each with subject digest equal to the index digest and the expected predicate type. Keyless checks use issuer `https://token.actions.githubusercontent.com`, identity regexp `^https://github\.com/VilnaCRM-Org/bootstrap-infrastructure/\.github/workflows/service-publish\.yml@`, and the caller's repository, ref, trigger and SHA. | P: all verify. N: the decoy key and a wrong repository must not verify, and each failure must carry its expected error text; a success or another error fails the step. C: the decoded predicates of each type equal the two per-platform inputs, and each provenance `buildType` is non-empty and equals the `imagetools inspect` value; a mismatch fails. | Self-test `ok`; contract test. |
| SG-FR10 | Chart: `chart` passes the S6.1 path rules and the confine step (inside the workspace, `Chart.yaml` present, no symlink in the chart tree). `helm package` without dependency update runs before the build. Its chart name must equal the image name; otherwise the job fails before the build. | P: fixture chart named `bootstrap-infrastructure` packages. N: other name, symlink, missing `Chart.yaml` or `..` path fails before the build. | Contract tests; self-test `ok`. |
| SG-FR11 | After SG-FR9 passes, `helm push` sends the package to `oci://<registry>/charts` (`--plain-http` on the local target only). Its stdout and stderr are captured together (`2>&1`) and the digest from `Digest: sha256:<64 hex>` is validated. The chart digest is signed with the key, then keyless, and verified both ways plus the decoy negative. Outputs `chart` (`<registry>/charts/<name>`) and `chart-digest`. | P: self-test outputs `localhost:5000/vilnacrm-org/charts/bootstrap-infrastructure` and a valid digest. N: malformed digest or failed verify fails the job. | Self-test `ok` and `assert`; contract test. |
| SG-FR12 | `tools.cosign` (version, dates, per-arch sha256) is an optional publish tool in `platform/versions.yaml`. PV014 adds `COSIGN_VERSION`, `COSIGN_SHA256`, `HELM_VERSION` and `HELM_SHA256`. | P: real file passes. N: cosign adopted 13 days after release → PV007; changed `COSIGN_SHA256` in the workflow → PV014. | Unit tests; policy fixtures; `make test-platform-versions`. |
| SG-FR13 | New rule PV015, real pin file only: `platform/signing/cosign.pub` is either absent, with `COSIGN_PUBLIC_KEY: ""` in the workflow, or exactly one PEM `PUBLIC KEY` block whose text equals the workflow value. Any `PRIVATE KEY` marker fails. | P: absent file + empty env passes (today). N: file without env copy, env without file, a differing key, a private key or two PEM blocks fails. | Unit tests; `make test-platform-versions`. |
| SG-FR14 | Self-test: `ok` adds the fixture chart; `key-missing` runs with `target: local`, `signing-key: secret`, `expect-signing-key-failure: true` and no `secrets:`; every calling job grants `id-token: write`; `assert` checks the outputs of all three jobs. | P/N: see readiness.md. | Self-test run on the PR head. |
| SG-FR15 | Docs: caller snippet with explicit `secrets:` (no `secrets: inherit`) and `id-token: write`, key modes, outputs, client verification commands for both methods, the owner key set-up (O1), the handoffs, the Rekor exposure limitation and the rule that forks of this repository sign with the key only. | Doc review; links resolve. | `docs/service-publish.md`, `docs/platform-versions.md`. |

## Non-functional requirements

| ID | Requirement | Evidence |
| --- | --- | --- |
| SG-NFR1 Security | Top-level `permissions: contents: read`; `publish` adds `packages: write` and `id-token: write` only. Secrets reach only the steps that sign, through `env:` set to `secrets.X` only when the key mode is `secret` (empty otherwise). The private key stays in the environment (`env://`); only the ephemeral key is written to disk, and an `always()` step removes `$RUNNER_TEMP/cosign`. The build step never sees a secret. No new third-party action. | Contract tests; actionlint; CodeQL (actions). |
| SG-NFR2 Fail closed | Missing key material fails before checkout. A wrong key fails before the push. Signing order is key, then keyless, for every artifact. The chart is pushed only after the image verifies. No `continue-on-error`, no `|| true` after a cosign or helm command, no `--tlog-upload=false`, no `--insecure-ignore-tlog`. | Contract tests; self-test `key-missing`. |
| SG-NFR3 Injection safety | S6.1 rules hold for the new inputs, the secrets and the chart values. | `make test-dispatch-guards`; contract tests. |
| SG-NFR4 Reproducibility | cosign and helm come from `platform/versions.yaml` through PV014; the public key through PV015; 14-day rule. | `make test-platform-versions`. |
| SG-NFR5 Quality | 100% line and branch coverage of `scripts/`; unchanged ruff, ty, xenon and bandit limits. | `make test-unit`, `make test-coverage`, `make test-quality`. |
| SG-NFR6 Operability | Job summary lists key mode, signatures made, attestation counts, chart reference and digest, and the reason when keyless was skipped. | Self-test summary. |
| SG-NFR7 Cost and time | Signing adds a few minutes on `ubuntu-24.04`; `timeout-minutes: 60` stays. Public Sigstore services are free. | Self-test duration. |

## Owner items (human-only)

- O1: create the cosign key pair, store it as environment secrets of the protected main-only environment in each publishing repository (not organisation secrets), and publish the
  public key. Steps in architecture.md, "Owner key set-up". No key material in any
  file, issue or chat.

## Blocked (external)

- AC1 against real GHCR with the owner's key: needs O1 and the first service main
  push (S24.2 workflow test repository, then S16.2). Refs #437.
- First real-path evidence of AC2 on a GHCR main push without secrets is optional;
  CI proves AC2 through the same step script (see readiness.md).

## Risks

- cosign v3 bundle details (F1–F6 in research.md) may differ; the T0 smoke settles
  them before workflow code is written.
- Public Sigstore outage fails the job (fail closed by design; re-run).
- Public-good Sigstore keys may move to ECDSA P-384 (cosign v3.1.7). A pin bump is
  needed before that change; until then keyless verify fails closed.
- Rekor and Fulcio rate limits on busy days: few calls per run; re-run.
- Rekor exposure: keyless certificates name the calling repository, so a private
  service repository leaks its name; very large SBOMs may hit Rekor size limits.
  Documented as a limitation.
- Scope: the review findings raise the estimate to 3.5–4 days (see
  epics-stories.md, split option).
- A chart version pushed twice overwrites the tag on GHCR; digests stay pinned in
  `release.yaml` (S6.3). Tag immutability is S7.11.
