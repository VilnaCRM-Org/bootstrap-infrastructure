# run-summary: issue-437-cosign-signing (S6.2)

Updated: 2026-12-20 (Asia/Tbilisi). Source: branch claude/437-cosign-signing-51d8a7 at 7827555e8a0a1a46e80396ea58766cdf53ba69aa (origin/main after #785).

## Identity and scope
- Task: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/437 (OPEN), adopted; body matches epics.md S6.2.
- Target: target-1 (pulumi, root "."), environment: <no-environment> (local checks and PR CI only; no cloud, no AWS).
- Profile: .claude/devops-sdlc.json (git-excluded) sha256 ca18f726a070576d874390ee28146582e748f9e65040604a8dc843ec0f0ffc3e, validate-profile VALID.
- Plugin: devops-sdlc 0.1.0, DEVOPS_PLUGIN_ROOT=~/.claude/plugins/cache/vilnacrm-plugins/devops-sdlc/0.1.0, TRUSTED_PYTHON=/usr/bin/python3.
- Ledger reference: tests/ledger_reference copied byte-identical (hashes match ledger-420 copy), read-only.

## Counters (authority: side-session-notes ledger-437-state/attempts.json, outside the repo)
- Keys: [issue-437-cosign-signing,<stage>,caller,target-1,<no-environment>], owner claude-session-437-cosign-signing.
- do-sdlc-issue: 1/5 PASSED.
- do-sdlc-plan: 1/5 PASSED (independent Opus gate: round 1 REVISE on SLSA provenance version, round 2 READY).
- do-sdlc-implement: 1/5 started.

## Plan artifacts (sha256)
- research.md 54b3e311bb4f12154fafeeede1838b238ab2059fbabf1e91a551c094db6d6c4c
- brief.md 626027e0fa55923d93f3f4b8ad64457fb508b838b34f3fe3a574f61d6bf46d1d
- prd.md c1257be2d8aedec975b14eb3139268f7fd5e8e00a777603d7281f46658812b5b
- architecture.md 408663ab0e6c9b8bda2409ec7818345d278d067492830d865e8604b0a3146018
- epics-stories.md 2671d8fac3c5de2b72a3b9a30bc9b358fc01da2d9dcf5866a5ded0fc3891d528
- readiness.md 1ec72b71d7fab7fd8828b0d16d81a31ec099c294812b93c88d2d0cfdc746e816

## Owner items (human-only)
- O1 cosign key set-up: steps in architecture.md "Owner key set-up". The owner generates the key pair locally, sets environment secrets COSIGN_PRIVATE_KEY and COSIGN_PASSWORD of the protected main-only environment in each publishing repository (not org secrets), and opens a PR that adds platform/signing/cosign.pub and the workflow COSIGN_PUBLIC_KEY copy. Automation never creates or handles the real key.

## Blocked (external)
- AC1 on real GHCR with the owner's key: BLOCKED until O1 and the first service main push (S24.2, then S16.2). Refs #437.

## Implementation handoff
- driver_mapping: `bmalph run --driver claude-code` UNEXECUTED (no owner-attested Ralph sandbox for this session). Implementation delegated to devops-sdlc infrastructure-implementer on Sonnet; Opus reviews and verifies.

## Implementation (attempt 1/5, do-sdlc-implement, owner claude-session-437-cosign-signing)
- Changed files: .github/workflows/service-publish.yml, .github/workflows/service-publish-selftest.yml, platform/versions.yaml (tools.cosign 3.1.6, adopted 2026-12-20), scripts/platform_versions.py (PUBLISH_TOOL_NAMES + cosign, four PV014 rows, PV015 `signing_key_findings`), tests/unit/test_service_publish_workflow_contracts.py, tests/unit/test_platform_versions.py, tests/unit/test_platform_versions_cli.py, tests/fixtures/platform/policy/fail/PV007-cosign-young.yaml, tests/fixtures/platform/policy/pass/build-images-and-publish-tools.yaml, tests/fixtures/service-publish/chart/Chart.yaml, docs/service-publish.md, docs/platform-versions.md, specs/issue-437-cosign-signing/research.md ("Local smoke"), this file.
- T0 smoke: F1-F8 and F10 confirmed locally, F9 (keyless error text, identity, extensions) deferred to the first PR CI run. Details and sizes in research.md "Local smoke". The extracted workflow step scripts were also run end to end locally (local target, ephemeral key, no keyless) with exit 0.
- Deviations from the plan: (1) provenance content comparison uses `.buildDefinition` (cosign stores only the typed SLSA v1 predicate, so BuildKit-specific `runDetails` fields are not in the attestation); SPDX compares the whole predicate. (2) The decoy-key error text is `no matching attestations: ... transparency log certificate does not match`; the matcher accepts `no matching (signatures|attestations)`. (3) `platform/versions.yaml` cosign `adopted` is 2026-12-20, so the frozen clock of `test_committed_real_pins_pass_with_the_committed_renovate_config` moved from 2026-12-18 to 2026-12-20. (4) The key-less helm step is named "Log helm in to the chart registry" (a step name must not contain another step name used by the contract tests). (5) The keyless owner check uses an `owner_ok` resolve output so `vilnacrm-org` stays out of other steps' logic.
- Local smoke wrote Rekor entries for throwaway keys (cosign 3 logs key signatures); no real key or secret was created or read.
- Validation (exit codes): make test-platform-versions 0; make test-unit 0 (100% line coverage of the unit scope); make test-integration-unprivileged 0; make test-policy 0; make test-coverage 0 (total 100%); make test-quality 0; make test-repo-hygiene 0 (actionlint, yamllint, hadolint); make test-dispatch-guards 0; make test-security 0 (gitleaks, dependency audit, bandit). No zizmor target exists in the Makefile.
- Not run: PR CI run of service-publish-selftest.yml (AC1 evidence, includes keyless and F9), real GHCR path (blocked on O1).

## Review round 1 fixes (attempt 2/5)
| Finding | Disposition | Test |
| --- | --- | --- |
| Security M1: `signing-key: secret` on the local target | Fixed: resolve fails when key_mode is secret and the target is not ghcr, unless `expect-signing-key-failure` is true; docs state the rule and defer a protected `publish` environment to S6.3 | `test_secret_key_is_refused_on_the_local_target_for_every_event` (push, branch push, pull_request, workflow_dispatch), `test_secret_key_is_refused_when_ghcr_falls_back_to_local`, `test_self_test_mode_and_chart_are_accepted_on_the_local_secret_path` |
| qlty gitleaks generic-api-key at contracts test line 1625 | Fixed: no literal key or password assignment (`dict.fromkeys` with a placeholder); gitleaks run per changed file | gitleaks `--no-git --config=.gitleaks.toml` exit 0 for each changed file |
| radarlint "Replace spaces with quantifier {2}" | Fixed: three regexes in test_platform_versions_cli.py use ` {2}` | ruff and unit run |
| F9 matcher too broad | Fixed: matcher narrowed to the wrong repository. Superseded in round 3 (CI): the bundle-path matcher `expected GithubWorkflowRepository to be "<wrong repo>"` is what the workflow requires; see research.md F9 update | `test_wrong_repository_must_be_rejected_for_the_expected_reason[accept\|network\|other]` |
| Security L1 tag before signature | Documented (docs/service-publish.md limitations) | n/a |
| Security L2 required keyless consumer policy | Documented in the S6.4 handoff | n/a |
| Security L3/L4 Rekor exposure, selftest permissions | Documented as accepted | n/a |
| Doc nit line 118 | Fixed wording | n/a |

## Owner item ordering (review round 1, INFO)
- O1 must wait until S6.3 adds the job-level protected `environment:` limited to main: org secrets visible to a selected repository can be read by any write-access PR workflow there, so the secrets go into that environment per repository. Until then the GHCR path stays fail-closed (no public key committed, no secret).
- The S6.4 consumer policy identity pins the workflow ref: `^https://github\.com/VilnaCRM-Org/bootstrap-infrastructure/\.github/workflows/service-publish\.yml@(refs/heads/main|<allowlisted SHA or release tag>)$`, plus trigger=push, ref=refs/heads/main and the repository.

## Later review rounds and final gate
| Round | Result | Disposition |
| --- | --- | --- |
| Review round 2 | Security re-review PASS; two INFO items | Workflow ref pinned in the consumer policy; O1 ordered after S6.3 (docs, architecture.md, this file) |
| Review round 3 | CI: bundle-path wrong-repository error text differs from the legacy text | Matcher requires `expected GithubWorkflowRepository to be "<wrong repo>"`, built from the variable passed to the flag (research.md F9 update) |
| Supersede | #786 replaced by #789 | Clean history on branch claude/437-cosign-signing-v2 because an old commit held a gitleaks false positive |
| CI evidence | Run 50634173877 on 3784f4e | 37/37 checks green |
| Opus QA | PASS | none |

### CI evidence for head 6d39d32 (final-gate iteration 2)
All 37 PR checks pass. Runs: Service Publish Self-test 50648610830 (ok, key-missing, arm64-fails and assert all success), Pulumi Unit Tests 50648610776, Python Quality Checks 50648610839, Security Scans 50648610947, Platform Versions 50648610808, Pulumi Local Test Battery 50648611047. "Infrastructure Promotion Scope" ends in startup_failure on every recent run repo-wide (11/11, including other branches); it is pre-existing and not a PR check.

### CI evidence for head 4875c83 (final-gate iteration 3)
All 37 PR checks pass. Runs: Service Publish Self-test 50652223434, Pulumi Unit Tests 50652223136, Python Quality Checks 50652223291, Security Scans 50652223344, Platform Versions 50652223239, Pulumi Local Test Battery 50652223282, Pulumi Integration Tests 50652223215, Mutation 50652223209, CodeQL 50652223238. "Infrastructure Promotion Scope" is startup_failure again; it is pre-existing.

### CI evidence for head b3d4236 (final-gate iteration 4)
All 37 PR checks pass. Some runs were cancelled on purpose to free runners for the #791 prod deploy and then re-run green. Runs: Service Publish Self-test 50654529628, Pulumi Unit Tests 50654529693, Python Quality Checks 50654529567, Security Scans 50654529626, Platform Versions 50654529568, Pulumi Local Test Battery 50654529612, Pulumi Integration Tests 50654529659, Pulumi Mutation Tests 50654529573, CodeQL 50654529606, Platform CI 50654529603. "Infrastructure Promotion Scope" is startup_failure again; it is pre-existing.

### Final gate
| Iteration | Head | fr-nfr-reviewer | code-review high | Disposition |
| --- | --- | --- | --- | --- |
| 1 | 3784f4e | PASS with 1 low (stale F9 text in this file and research.md) | 0 important, 3 nits (vacuous SPDX differ check; quoted or commented Chart.yaml values rejected; chart tag repoint undocumented) | All fixed in the next commit: item 1 (SPDX differ check) was first changed to compare `.packages`, which failed in CI (run 50642405331, job 156265330228: identical package lists on a multi-arch fixture) and was resolved by removing the SPDX difference check (provenance `.buildDefinition` check and attested-equals-exported check kept); chart metadata read with PyYAML (duplicate keys fail), limitation documented, F9 text superseded |
| 2 | 6d39d32 | PASS (Opus), 4 findings (2 low, 1 info, 1 nit) | 0 findings; the iteration-1 nits are reported as fixed | All fixed in the next commit: planning docs aligned with the SBOM coverage decision (prd, readiness, architecture, epics-stories), chart-tag limitation bullets merged, PyYAML dependency documented with a fail-closed preflight and a contract test, CI evidence logged |
| 3 | 4875c83 | PASS (Opus), 4 findings (3 nit, 1 info) | 0 findings | All fixed in the next commit: key-guard exceptions list, step 7 PyYAML read, readiness status, final negative matchers |
| 4 | b3d4236 | PASS (Opus), 0 findings | 0 findings | Gate PASSED at iteration 4/5 on b3d4236. The next commit only logs this row. |
