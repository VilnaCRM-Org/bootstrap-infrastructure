# Readiness: S6.2 dual cosign signing, attestation and chart push (#437)

Date: 2026-12-20. Author: BMAD planner (do-sdlc-plan). Revised after the
independent Opus readiness gate (round 1: REVISE, 1 blocker, 7 advisories).

## Verdict: READY (revision 2, gate round 2 READY)

The story can start. Every acceptance criterion maps to a CI job and step on the
PR head and to named Make targets and tests. No real key is needed for any CI
evidence. One external item stays BLOCKED (real GHCR with the owner's key); it
does not block implementation or merge, and #437 must not be closed as fully
verified until it is recorded.

Conditions carried into implementation:

- T0 confirms research.md F1–F8 and F10 first (F9 needs keyless, so the first
  PR CI run confirms it). If the host cannot run the smoke, the first
  PR CI run of `service-publish-selftest.yml` confirms them before review, and any
  fallback is written into research.md.
- PV007: set `tools.cosign.adopted` to the implementation date (on or after
  2026-12-09).

## Acceptance checklist

| AC | Evidence in CI (workflow / job / step) | Make targets and tests | Status |
| --- | --- | --- | --- |
| AC1 both signatures verify | `Service Publish Self-test` / `ok` / "Verify the image signatures and attestations": key verify on index and both platforms, key verify `--offline=true`, keyless verify with issuer, identity regexp and caller repository, ref, trigger, SHA | `Pulumi Unit Tests` / `make test-unit`: `test_service_publish_workflow_contracts.py` (verify flags, key-before-keyless order) | Ready |
| AC1 attestations present | same step: `verify-attestation` for `spdxjson` and `slsaprovenance1`, key and keyless, exactly 2 statements each, subject = index digest | same contract tests | Ready |
| AC1 attestation content per platform | same step: decoded predicates of each type equal the two per-platform inputs; each provenance `.predicate.buildDefinition.buildType` is non-empty and equals the `imagetools inspect` value; "Sign and attest the image" rejects an empty or non-v1 predicate and equal per-platform provenance predicates before attesting | contract tests run the jq filters on sample JSON (pass, empty, missing `buildType`, mismatch, equal provenance predicates); `test_build_step_flags_are_atomic_and_attested` requires `version=v1` | Ready |
| AC1 chart signed both ways | `ok` / "Push the chart" and "Sign and verify the chart"; `assert` / chart and `chart-digest` outputs | contract tests (chart push after image verify, `--plain-http` local only) | Ready |
| AC1 verification is not vacuous | `ok` / verify steps: decoy key and wrong repository must fail with their expected error text; another error fails the step | contract tests (negatives and error-text matchers) | Ready |
| AC1 keyless really ran | `assert` / "Check the published outputs": `signatures == key+keyless` on same-repository runs of `VilnaCRM-Org/bootstrap-infrastructure`; `key` accepted only for fork PRs, Dependabot and forks of this repository | contract test of the assert script and of keyless eligibility | Ready |
| AC2 key missing fails, nothing published | `key-missing` / "Require the signing key" reports `missing`; checkout, build and push skipped; `assert` checks `signing-key=missing` and empty `digest`, `signatures`, `chart` | contract tests run the real requirement script: `ghcr` without secrets, without pin, without OIDC → exit 1; step 2 position, no `if:`, no `continue-on-error`; key guard on every later step except the four named steps (summary, failure catalog, cleanup, "Log out of GHCR") | Ready |
| AC2 never keyless only | contract: in "Sign and attest the image" and "Sign and verify the chart" every keyed cosign call precedes every keyless call; no `|| true`, no `continue-on-error` | `make test-unit` | Ready |
| AC2 wrong key fails before push | contract: "Prepare the signing key" with a stub `cosign` that prints a different key → exit 1; step order before registry, login and build | `make test-unit` | Ready |
| Pins (cosign, helm, public key) | `Platform Versions` workflow | `make test-platform-versions`; `test_platform_versions*.py` (PV007, PV009, PV014, PV015) | Ready |
| Hygiene and security | `Python Quality Checks`, `Security Scans`, actionlint | `make test-quality`, `make test-coverage`, `make test-repo-hygiene`, `make test-dispatch-guards`, `make test-security` | Ready |
| AC1 on real GHCR with the owner's key | first service main push after O1 (S24.2, then S16.2); `cosign verify` output recorded in #437 | none in this repository | BLOCKED (external), Refs #437 |

## Traceability

SG-FR1–SG-FR15 and SG-NFR1–SG-NFR7 map to tasks T0–T5 and to the case tables in
`epics-stories.md`. FR-35 (signing, attestation, chart push) and FR-78 (key
authority for on-prem clients) trace through SG-FR6–SG-FR11 and SG-FR13.

## Owner items

- O1 (human-only): create the cosign key pair, set the environment secrets
  `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD` of the protected main-only environment in each publishing repository, escrow the
  key, and publish the public key at `platform/signing/cosign.pub` with its
  workflow copy. Exact steps: architecture.md, "Owner key set-up". Until O1 is
  done, every real GHCR publish fails closed in "Require the signing key". That is
  the intended AC2 behaviour.

## Resolved planning questions

| # | Question | Decision |
| --- | --- | --- |
| Q1 | Secret names and scope | `COSIGN_PRIVATE_KEY`, `COSIGN_PASSWORD`; environment secrets of the protected main-only environment per publishing repository (S6.3); not organisation secrets |
| Q2 | Public key location | `platform/signing/cosign.pub` plus workflow literal `COSIGN_PUBLIC_KEY`, kept equal by PV015 |
| Q3 | cosign version | 3.1.6 (3.1.7 too young; v2 line rejected) |
| Q4 | Rekor for key signatures | Keep the upload (public record of key use) |
| Q5 | Attestation subject | Index digest; one statement per platform per type per method |
| Q6 | Keyless without OIDC | Skip only on the local target, with a warning; fail on `ghcr` |
| Q7 | Key in PR runs | `auto` uses an ephemeral key on the local target |
| Q8 | AC2 runtime proof | `expect-signing-key-failure` self-test mode plus script-level contract tests |
| Q9 | Chart naming | Chart name must equal the image name; no symlinks; no dependency update |
| Q10 | Protected `publish` environment for the key | Deferred to S6.3 (needs a job-level `environment:`) |
| Q11 | Provenance version | Pin `version=v1` in the S6.1 build flag; check content, not only type |
| Q12 | Forks of this repository | Keyless only when the owner is `vilnacrm-org`; `assert` accepts `key` elsewhere |
| Q13 | Rekor exposure | Documented limitation; private service repositories need an owner decision |
| Q14 | Size | 3.5–4 days; optional split into two PRs (epics-stories.md) |

## Unresolved external prerequisites

- O1 and the first real main push of a service (S24.2, S16.2).
- Public Sigstore (Fulcio, Rekor, TUF CDN) and GitHub OIDC must be reachable from
  GitHub-hosted runners; an outage fails the job closed.
- No cloud credentials, state, IAM or Pulumi stack changes are involved.

## Gate round 1 findings and resolution

| # | Finding | Resolution |
| --- | --- | --- |
| B1 | BuildKit provenance may default to SLSA v0.2 while the plan attests `slsaprovenance1` | S6.1 build flag gets `version=v1`; T0 fact F7 with fallback; step 17 and T4 check `buildDefinition.buildType` content; T2 negative cases for empty or mismatched predicates |
| A1 | Per-platform coverage not provable | Provenance `.buildDefinition` must differ by platform; SBOM coverage comes from the two `syft scan --platform` exports plus the attested-equals-exported check (research.md F8, CI run 50642405331); decoded predicate sets must equal the per-platform inputs |
| A2 | Wrong-repository negative passes on any error | Error-text match (F9); another error fails the step |
| A3 | `helm push` digest may be on stderr | Capture with `2>&1` before the regex (F10) |
| A4 | Key-guard exceptions not exact | Four named steps, including "Log out of GHCR"; contract test checks the exact set |
| A5 | Rekor exposure undocumented | Limitation in docs (T5), research.md and architecture.md security notes |
| A6 | Forks of this repository fail keyless identity | Keyless only for owner `vilnacrm-org`; `assert` accepts `key` when `github.repository` is not `VilnaCRM-Org/bootstrap-infrastructure` |
| A7 | Scope understated | 3.5–4 days with a T4/T5 split option |
