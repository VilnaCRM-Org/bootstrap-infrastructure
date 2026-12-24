# Retired AWS platform: decisions and removed specs

History, not in force. The AWS accounts are empty since 2026-12-11, and the owner decided on 2026-12-23 that AWS is fully removed.
The code went with [#898](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/898), the specs below with story S11.9
([#493](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/493)). The decisions in force are the ADRs in
[the architecture](../issue-307-k8s-native-platform/architecture.md); ADR-47 and ADR-49 replace this platform. The numbers
ADR-1 to ADR-6 and D1 to D7 below are the numbers of the old specs, not the ones of that page.

## Removed specs

The last commit that has them is `92758210fdeda425e106ff46a3d26993e4ea5e24`. To read one:

```bash
git show 92758210fdeda425e106ff46a3d26993e4ea5e24:specs/<folder>/<file>
```

| Folder | Subject | Files |
| --- | --- | --- |
| `217-seed-policy-name-uniqueness` | Unique names of the IAM policies | 1 |
| `219-test-workload-capability` | IAM rights of the user-service test on AWS | 4 |
| `affected-stack-deployment` | Which AWS stacks a change deploys | 2 |
| `issue-17-well-architected-5-of-5` | Evidence for the AWS Well-Architected review | 43 |
| `issue-18-multi-account-test-prod-pulumi-environments` | Two AWS accounts, one per environment | 5 |
| `issue-20-pulumi-esc-ci-config` | CI configuration in AWS Secrets Manager | 6 |
| `issue-59-github-ci-aws-bootstrap` | The first stack of the CI roles | 6 |
| `issue-77-multi-repo-governance` | IAM and OIDC roles per repository | 9 |
| `pr-comment-pulumi-promotion` | The old `/pulumi` commands for the AWS stacks | 4 |
| `security-completion` | Promotion proof and account barrier | 3 |
| `service-test-preview-trust-cutover` | A change of the trust of one AWS role | 1 |
| `test-poc-prerequisite-capability` | More IAM rights for the same test | 4 |
| `trusted-controller-installation` | The old controller of the `/pulumi` commands | 3 |

## Decision records

A selection, copied word for word from the removed files. More decisions are in `issue-77-multi-repo-governance/prd.md` (hard constraints,
accepted risks) and `security-completion/architecture.md` (trust boundaries, evidence App); read them with the command above.
File names and rules in them are the ones of that time.

### Issue 17: Well-Architected review

From `issue-17-well-architected-5-of-5/architecture.md`.

#### ADR-1: Separate Planning Baseline From Implementation Evidence

The original issue #17 package created the roadmap. The current branch adds
limited repo-owned controls, so specs must identify implemented evidence
separately from final 5/5 claims and external-control blockers.

#### ADR-2: Preserve P0/P1/P2 Sequencing

The priority order from issue #17 is retained. P0 closes mandatory safety and blast-radius risks, P1 adds operational proof and financial/quota controls, and P2 completes lifecycle, sustainability, and process maturity.

#### ADR-3: Require Evidence Contracts For External Controls

If a control is managed outside this repository, the implementation story must document the owner, evidence location, freshness requirement, review cadence, and fallback if the evidence is missing.

#### ADR-4: Keep Secret-Safe Validation As A First-Class Constraint

Future stories must prefer metadata-only validation and must not require stack exports, decrypted Pulumi config, cloud-secret payloads, or environment dumps.

#### ADR-5: Distinguish Issue Baseline From Current Branch Evidence

Issue #17 captured the original baseline, but the current branch already has evidence that changes parts of that picture. Replica defaults currently use the allowlisted `eu-west-1` paired region, automation IAM is already partly scoped with resource patterns and tag conditions, operations alerts have repo-owned SNS/EventBridge and CloudTrail management-event foundations, and cost controls now include AWS Budget plus Cost Anomaly Detection resources. Future stories should target the remaining proof gaps: explicit region policy evidence, RTO/RPO and transfer-cost rationale, residual wildcard justification, confirmed alert routes, FinOps ownership, restore evidence, and external-control attestations.

#### ADR-6: Use CI For Real Test-Account Apply Evidence

Because local developer machines may not have Pulumi installed or KMS backend variables configured, real AWS test-account validation should normally run through the existing `Pulumi Test Deploy` workflow on the PR branch. That path uses configured GitHub OIDC, environment metadata, saved plans, destructive diff checks, IAM validation, apply, and post-apply drift checks without printing secret values.

### Issue 18: two accounts

From `issue-18-multi-account-test-prod-pulumi-environments/architecture.md`.

- Use GitHub environments, not repository-wide variables, as the account trust
  boundary for privileged Pulumi jobs.
- Keep fork pull requests credential-free and run only local, unprivileged
  guardrails for those events.
- Use account-local S3 backends with AWS KMS Pulumi secrets providers for
  committed `test` and `prod` stacks.
- Save reviewed Pulumi update plans before apply jobs and apply those saved
  plans for mutation workflows.
- Keep shared backend stack creation explicit; automation may initialize only
  local file-backed scratch stacks with an AWS KMS secrets provider.

### Issue 20: CI configuration

From `issue-20-pulumi-esc-ci-config/implementation-readiness-report.md`.

- Fixed AWS Secrets Manager CI secret names are committed in workflows; user-controlled event
  payloads cannot select an AWS Secrets Manager CI secret.
- AWS Secrets Manager is the source of truth for account-local CI values; the
  workflow loader reads those JSON secrets directly through GitHub OIDC.
- Pulumi Cloud and Pulumi ESC are not used for CI configuration.
- The platform CI component manages AWS Secrets Manager containers and
  `GitHubCiConfigRead-*` roles. The separate operator component can also manage
  encrypted secret versions through `write_secret_values`; inspect ownership
  before rotating payloads manually.
- GitHub `prod` protects platform production apply. Protected `test`,
  `test-preview`, `prod-preview`, `governance`, `governance-preview` and
  `operations-alert-reconcile` environments remain in use for their jobs.
- AWS role trust uses each role's intended repository/ref, pull request,
  protected environment and workflow conditions, with immutable identity pins.
- AWS CI config validation happens after the config-read role loads the secret
  and before purpose-specific deployment credentials are requested.
- Operations alert dedupe uses a stable issue fingerprint and preserves the SQS
  message until GitHub write success.

### Issue 59: CI bootstrap

From `issue-59-github-ci-aws-bootstrap/implementation-readiness-report.md`.

- Pulumi Cloud and Pulumi ESC are excluded from the CI bootstrap design.
- AWS S3 is the Pulumi backend for the bootstrap project.
- AWS KMS is the Pulumi secrets provider for stack state secrets.
- AWS Secrets Manager owns the CI configuration payloads.
- GitHub Actions uses OIDC and short-lived AWS STS credentials only.
- Config-read, preview, apply, drift, and operations alert triage roles are
  separated by purpose.
- Production apply trust keeps the protected GitHub `prod` environment subject.
- Test pull request trust cannot reach apply roles.
- Generated BMAD/BMALPH/Ralph framework files remain local and ignored; the
  committed planning source is this `specs/` directory.

### Issue 77: governance of several repositories

From `issue-77-multi-repo-governance/architecture.md`.

| # | Open question | Decision |
|---|---|---|
| D1 | Account model (R1) | **Two accounts, region `eu-central-1`: the `test` stack asserts/deploys account `891377212104`, the `prod` stack asserts/deploys account `933245420672`.** `awsAccountId` is per-stack config; the component asserts `aws.get_caller_identity().account_id == configured awsAccountId` (no hardcoded literal in component code). Cross test↔prod blast radius is isolated by separate accounts (AWS best practice). The per-env KMS alias suffix (`-test`/`-prod`) and per-stack secrets providers are retained. |
| D2 | Project shape (FR9) | **New separate Pulumi project `pulumi/governance/`**, parity with `pulumi/github-ci-bootstrap/`. The existing bootstrap project is left intact for backward compat (NFR6). The new project hosts a multi-repo loop built from the **same generalized component code** in `pulumi/infra/`. |
| D3 | Trust unification (R2) | **Do NOT migrate the weak `PulumiDeploy-*` roles.** The governance project emits the *strong* trio (`GitHubCiPreview/Apply/Drift-*`) per repo using the bootstrap trust shape (`StringEquals` + `repository` pin + per-suffix subjects). `PulumiDeploy-*` is untouched (avoids import/replace churn). |
| D4 | Deny scoping (R3) | The shared read-only secret-read **Deny** attaches to `read-only` (preview/drift) and `config-read` policy documents; apply roles carry the separate surgical `DenySecretLeakingReadsApply` described in §5.2a. `kms:Decrypt` is **excluded from the `read-only` Deny** because preview/drift roles also carry the pulumi-backend policy's alias-scoped `kms:Decrypt` Allow (needed to decrypt the stack's encrypted config during `pulumi preview`/drift); a broad `kms:Decrypt` Deny would override that Allow and break preview/drift on encrypted-secret stacks. The apply role and the pulumi-backend policy likewise keep `kms:Decrypt`. Config-read uses separate conditional Decrypt Denies requiring both the regional Secrets Manager service and the exact owned CI-secret encryption context; it adds no KMS Allow. |
| D5 | CODEOWNERS precision (R4) | Exact globs in §7.1 scope **only** governance/IAM/policy paths to `@Kravalg`; no catch-all `*` line, so unrelated paths stay unowned. |
| D6 | Author-gate mechanism (FR13/FR14) | **Both layers, defense-in-depth:** (a) path-aware + login-aware gate in `scripts/pulumi_pr_comment.py` rejects `up` from the sole reviewer `@Kravalg`; the trusted runner independently verifies that the original requester still has repository write permission; (b) governance apply jobs declare `environment: governance` so the protected-environment reviewer gate is the hard backstop. |
| D7 | Import isolation (R8) | **Implemented split:** `infra` is a root package; Import Linter forbids `infra.governance` from `policy`/`app`. `tests/pulumi/test_governance_import_isolation.py` separately checks the AST for `policy`/`app`/`scripts`; CLI `scripts` is intentionally outside the import graph. Preserve the documented AST-only fallback for graphing failures (§9.4). |

### Trusted controller

From `trusted-controller-installation/prd.md`.

This bundle specifies PR #193 as the installation prerequisite for the full bootstrap completion. On 2026-09-06 the user explicitly permitted manual acceptance that is impossible before installation to be completed after PR #193 merges. The user retained green GitHub CI, resolved actionable review comments, substantive AI review approvals, and an organization BMAD FR/NFR PASS for this PR. PR #192 retains full live TEST/PROD comment-driven deployment and manual acceptance.

The shipped scope includes the trusted comment controller and evidence publisher, their complete helper/action closure, and the compatible platform program that references operator-owned controls. It excludes the independently applied operator entrypoint, new governed resources and service scaffold, and new alert processing features. Those remain part of the final bootstrap requirements. The installation review must inspect every changed and directly affected surface; this split does not exempt shipped security or correctness behavior.
