# CI Guardrails

> **Removed with AWS (2026-12-11):** the AWS-dependent GitHub workflows (Pulumi PR Guardrails, PR Command Runner/Commands, account workflows, Test Deploy, Production, Nightly Guardrails drift, Reviewed PR Preview, Trusted Well-Architected publisher and the Operations Alert Issue Triage workflow) were deleted when the AWS accounts were emptied. Sections below that describe them are historical.

This repository treats infrastructure pull requests as high-risk changes. The
guardrail layer below is designed to catch the common failure modes of
AI-generated Pulumi and AWS code before anyone merges or applies it.

For the broader Python, dependency, workflow, Dockerfile, and scheduled
maintainability details behind these checks, use
[CI quality gates](ci-quality-gates.md).

## Required PR checks

These checks are intended to be marked as required in branch protection.
On this central repository, `Preview`, `Destructive Diff Gate` and
`IAM Validation` are retired and must not be required: their producers were
deleted with the AWS workflows, and `required_status_checks_for_repository`
excludes them. Generated service repositories still require them.


| Check | Local command | Purpose |
| --- | --- | --- |
| `Governance Promotion` | Trusted main controller and dedicated App | Same-head test/prod deployment proof; enroll after controller installation and real live validation |
| `Ruff` | `make test-ruff` | Lint, import-order, formatting drift, and McCabe complexity |
| `Ty` | `make test-ty` | Fast static typing diagnostics |
| `Maintainability` | `make test-maintainability` | Radon/Xenon complexity and maintainability gates |
| `Architecture` | `make test-architecture` | Import Linter contracts for package isolation and dependency direction |
| `Structural` | `make test-pulumi && make test-repository-catalogs && make test-repository-fanout` | Pulumi project, workflow, catalog, and static fanout checks |
| `Dependency Hygiene` | `make test-dependency-hygiene` | `uv lock --check` plus Deptry for missing, misplaced, and unused dependencies |
| `Coverage` | `make test-coverage` | Combined branch-coverage gate after unit, policy, and integration suites |
| `Local Battery` | `make ci-guardrails` or `make ci-guardrails-unprivileged` | Preview, destructive-diff, cost-proxy and IAM-input guardrails; the rest of `make ci-pr` is covered by the other required jobs |
| `Mutation` (local only) | `make test-mutation` | Mutation analysis of the Pulumi component layer; no GitHub workflow runs it, `make ci` does |
| `Run Bats Tests` | `make test-cli` | Makefile and CLI front-end regression suite |
| `Secrets Scan` | `make test-secrets` | Scans the full PR commit range, including merge resolutions; main pushes and default local runs scan the latest commit |
| `Dependency Audit` | `make test-deps-security` | Audits Python dependencies with `pip-audit --strict` |
| `Bandit` | `make test-bandit` | Lints repository Python code for common security hazards |
| `Dependency Review` | GitHub-native | Reviews pull-request dependency risk against GitHub advisories |
| `Actionlint` | `make test-actionlint` | Lints GitHub Actions workflow syntax and common security issues |
| `Yamllint` | `make test-yaml` | Lints GitHub workflow, Pulumi stack, and operational YAML |
| `Hadolint` | `make test-dockerfile` | Lints Dockerfile quality and safety rules |
| `Preview` | `make test-preview` | Generated service repositories only; retired and not required on this repository. Produces a non-destructive Pulumi preview artifact for every configured stack |
| `Destructive Diff Gate` | `make test-destructive-diff` | Generated service repositories only; retired and not required on this repository. Blocks deletes and replacements of critical infrastructure unless explicitly approved |
| `IAM Validation` | `make test-iam-validation` | Generated service repositories only; retired and not required on this repository. Validates previewed IAM policies with AWS IAM Access Analyzer |
| `Policy` | `make test-policy` | Enforces the custom Pulumi CrossGuard policy pack |
| `CodeQL (python)` | GitHub-native | Scans Python code for security issues |
| `CodeQL (actions)` | GitHub-native | Scans workflow code for insecure patterns |
| `Test Account Evidence` | Protected trusted publisher; complete live collector | App-pinned exact-head acceptance; unresolved readiness remains failure |

`make test-security` aggregates Gitleaks, dependency audit, and Bandit.
`make test-repo-hygiene` aggregates Actionlint, Yamllint, and Hadolint.
`make test-guardrails` aggregates real preview generation, destructive diff
gating, and static cost proxy checks. `make test-guardrails-unprivileged` uses
an empty preview artifact to exercise the destructive-diff parser, cost proxy,
and IAM-input extraction for fork pull requests. `make ci-pr` and `make ci`
keep the real preview path.

### Same-repo privileged check contract

> **Retired:** `Preview`, `Destructive Diff Gate` and `IAM Validation` are no
> longer required centrally (see `CENTRAL_RETIRED_CLASSIC_CONTEXTS` in
> `scripts/_github_repository_controls.py`); their producers were deleted with
> the AWS workflows. The text below is historical.

Historically, branch protection required the `Preview`, `Destructive Diff Gate`,
and `IAM Validation` contexts, produced by the legacy
`Pulumi PR Guardrails / Preview`, `Pulumi PR Guardrails / Destructive Diff Gate`,
and `Pulumi PR Guardrails / IAM Validation` jobs.

The clean publisher in the removed Reviewed PR Preview workflow emits three
additional contexts after exact-source admission and all real guardrails succeed:

| Required evidence after cutover | Trusted workflow / job | Job ID | Published context |
| --- | --- | --- | --- |
| AWS-backed Pulumi preview artifact | `Reviewed PR Preview / Execute reviewed preview` | `preview` | `Reviewed Preview` |
| Destructive diff review and static cost/quota proxy | `Reviewed PR Preview / Check reviewed destructive diff` | `destructive_diff` | `Reviewed Destructive Diff Gate` |
| AWS IAM Access Analyzer validation | `Reviewed PR Preview / Validate reviewed IAM` | `iam_validation` | `Reviewed IAM Validation` |

`Pulumi PR Guardrails / Preview (Unprivileged)` and
`Pulumi PR Guardrails / IAM Validation (Unprivileged)` are credential-free evidence.
They must not be treated as equivalent to same-repo AWS validation. A skipped
privileged check is not an acceptable skip for a same-repo infrastructure PR
unless its distinct reviewed-source replacement is already required and passing.
The branch-protection owner adds all three reviewed-source contexts with their
`integration_id` pinned to the new dedicated reviewed-source App, without removing
any existing required context or issuer, before enabling
`REVIEWED_SOURCE_PREVIEW_ACTIVE=true`. Bare names or the shared GitHub Actions
issuer cannot establish trusted publication. The destructive-diff gate rejects critical
destructive changes on the PoC route; a pull-request label cannot authorize an override.

## Preview model

The preview workflow uses the same Docker workspace and policy pack that local
developers use:

1. Source installation retains existing PR checks. After live trust retirement
   and additive ruleset cutover, the activation flag makes all ordinary PR runs
   select the credential-free Make preview/IAM path.
2. Completion of a PR check or review signal invokes the trusted main workflow.
3. Fresh GitHub evidence admits an independently approved exact PR head before
   either the CI config reader or TEST preview role can be assumed.
4. Real preview, destructive-diff/cost checks and IAM validation consume the same
   preview artifact. Separate jobs recheck source admission before credentials.
5. A clean publisher rechecks admission and reports the three required contexts
   on the PR head. Each admitted signal first marks those contexts pending.

The automatic reviewed-source preview uses main-ref OIDC with the `test-pr` CI
configuration. It adds no manual environment approval. Existing protected
comment-driven deployment and production preview environments remain unchanged.
Forks never receive preview credentials. See
[reviewed-source admission](reviewed-source-admission.md) for the installed trust
prerequisites, reviewer policy, revocation limits, and live activation rehearsals.

Preview artifacts are written under `.artifacts/pulumi-preview/` and uploaded to
GitHub Actions. The preview summary is appended to `GITHUB_STEP_SUMMARY` so
reviewers can inspect the plan without digging through raw logs first.

Test and production deployment workflows use `make pulumi-plan` to save the
Pulumi update plan and write the corresponding preview JSON artifact in the same
operation. Destructive-diff and IAM validation gates consume that uploaded
artifact, so apply jobs use a plan whose preview has already passed guardrails.
`make pulumi-plan` also writes `.artifacts/pulumi-plan/manifest.json` with the
selected stack, backend URL, commit SHA, plan hash, and preview hash. `make
pulumi-up-plan` refuses to apply when the manifest is missing, stale, from a
different commit or backend, or when the saved plan hash no longer matches.
Test and production applies remain saved-plan-only. A failed saved-plan apply
never cancels a stack lock or retries a direct apply. Repair the backend, KMS or
artifact issue, then generate and review a fresh plan. A failed command alone
is not evidence that a lock is stale.

For S3 backends, every command prepares a private temporary stack configuration
from the existing checkpoint before preview or apply. Set `AWS_ACCOUNT_ID` to
the independently expected account; Make forwards it into the container. The
helper checks the caller account, the exact project/stack checkpoint with S3's
expected-owner header, its version before and after export, and the KMS key's
account and region. It preserves the existing encrypted data key and never
initializes a missing shared stack or generates a replacement key. Exported
checkpoint contents stay in memory. Temporary configuration files have mode
0600 in a mode-0700 directory outside the checkout and are removed on exit;
encrypted-key metadata must not be committed to Git or copied into CI logs.

Each S3 plan entry binds the provider-state and effective configuration hashes,
the resolved KMS key ARN, and checkpoint VersionId/ETag. Apply derives these
again in its own job and rejects any difference or missing binding before
replaying the plan. An older S3 plan without this binding requires regeneration.
The same provider URI alone does not establish key continuity between jobs.
The credential role needs its existing scoped checkpoint read permissions plus
`kms:DescribeKey`; these checks do not require state writes or KMS encryption.
Local `file://` commands retain their isolated development behavior and do not
constitute shared-backend deployment evidence.

Stack selection follows this order:

1. `PULUMI_PREVIEW_STACKS` environment variable if set
2. committed `pulumi/Pulumi.<stack>.yaml` files

Committed example files are not deployment targets. Keep privileged jobs
explicit by setting `PULUMI_PREVIEW_STACKS` to account-local stacks such as
`test` or `prod`.

If local Pulumi plugin downloads hit anonymous GitHub rate limits, pass a token
explicitly only to the preview-oriented command you are running, for example:

```bash
GITHUB_TOKEN="$(gh auth token)" make test-preview
```

The Docker workspace does not inject `GITHUB_TOKEN` by default.

## Destructive change gate

The destructive-diff gate fails when the preview proposes deletes or
replacements against critical resource families such as:

- VPC and networking primitives
- IAM roles and policies
- KMS keys
- S3 buckets
- RDS and other database resources
- Secrets Manager resources
- Route53 records
- EKS resources

Critical deletes and replacements fail the destructive-diff gate and are
checked again before saved-plan replay. The operator route also rejects them
before sealing its plan. Revise the change to avoid a critical destructive
operation; the old pull-request label no longer authorizes an override.

## Cost and Quota Proxy

`make test-cost-proxy` reads the same Pulumi preview JSON artifact as the
destructive-diff gate. It counts create and replace operations for resource
families that usually affect cost, quotas, or operational fanout, including S3
buckets, KMS keys, IAM roles, AWS Backup resources, ECR repositories, SNS
topics, EventBridge rules, CloudTrail trails, S3 replication configuration,
GuardDuty, Security Hub, and AWS Config recorder resources.

The proxy is intentionally static. It does not estimate monthly spend and it
does not replace the repo-managed AWS Budget, Cost Anomaly Detection resources,
Service Quotas, or a FinOps review. It gives reviewers an early signal that a
pull request is adding or replacing unusually many durable resources before the
change reaches the test account.

The default weighted threshold is `66`, which matches the expected full
first-time bootstrap footprint after automation, management CloudTrail, backup,
cost, security detection, configuration inventory, and operations controls are
included. Pull requests that exceed that threshold need an explicit guardrail
change or a reduction in durable-resource fanout.

## IAM validation

`scripts/pulumi_ci_guardrails.py validate-iam` extracts IAM policy documents
from a real preview artifact and validates them with AWS IAM Access Analyzer.

Current behavior:

- No IAM policies in the preview: the check exits successfully and prints a
  short note
- IAM policies in the preview with valid AWS credentials: findings of type
  `ERROR` and `SECURITY_WARNING` fail the check
- Fork pull request previews: the workflow uses
  `make test-iam-validation-unprivileged` to extract IAM validation inputs from
  the uploaded artifact without calling AWS Access Analyzer

This complements the custom Pulumi CrossGuard pack. Direct S3 bucket and KMS
key policies retain resource-local `Resource: "*"` and matching service-wide
`s3:*` or `kms:*` compatibility. Their Allow statements still reject global
`Action: "*"`, cross-service wide grants, and nonempty `NotAction`/`NotResource`;
Deny semantics and exact reviewed IAM document pins remain unchanged. This does
not certify principals or conditions; stronger resource-policy pinning is tracked
in bootstrap-infrastructure#210. Access Analyzer adds AWS-native semantic checks.

## OIDC-based AWS access

The guardrail workflows are OIDC-first. They do not use long-lived
`AWS_ACCESS_KEY_ID` or `AWS_SECRET_ACCESS_KEY` repository secrets.

AWS Secrets Manager stores account-local CI configuration in the fixed suffixes
`test-pr`, `test`, `prod-preview`, and `prod`. Independently pinned repository
variables `AWS_TEST_ACCOUNT_ID` and `AWS_PROD_ACCOUNT_ID` are validated before
configuration-role assumption; all returned role/backend/KMS values must agree.
The protected `test`, `test-preview`, `prod-preview`, `prod`, `governance`,
`governance-preview`, `operations-alert-reconcile`, and the `governance-evidence`
evidence environment remain in use.
Configuration suffixes do not replace approval or main-only branch restrictions.
The installed trusted main controller validates original comments, current
permissions, scope, fresh PR head and verified same-head deployment evidence.
No apply/drift role fallback is permitted.

The [GitHub Actions secrets guide](github-actions-secrets.md) specifies the fixed
payload and loader inputs. Required payload fields include `AWS_ACCOUNT_ID`,
`AWS_PREVIEW_ROLE_ARN`, `AWS_APPLY_ROLE_ARN`, `AWS_DRIFT_ROLE_ARN`,
`PULUMI_BACKEND_URL` and `PULUMI_SECRETS_PROVIDER` as appropriate to the job.
The loader fails closed when a required role is missing. OIDC subject, audience, immutable repository IDs,
workflow and ref constraints remain those reviewed in the installed IAM source.

Fork pull requests always run the unprivileged artifact path and the
destructive diff gate. Same-repo pull requests fail fast when required
AWS-backed configuration values are missing instead of silently bypassing
privileged guardrails. The AWS-backed preview and Access Analyzer validation
paths remain same-repo only because they require OIDC-issued AWS credentials.

Privileged jobs should emit sanitized evidence in the job summary or logs:

- GitHub environment name
- expected AWS account ID and selected AWS region
- role purpose, such as preview, drift, or apply
- Pulumi backend type, stack names, and guardrail mode
- commit SHA and whether the run used a saved plan

Do not print raw secrets, stack exports, decrypted values, or secret-bearing
Pulumi output.

Use `make report-well-architected-evidence` to collect a metadata-only evidence
bundle for PR readiness, branch protection, protected production-environment
approval, AWS identity, aggregate IAM account-access posture, account cost
controls, optional operations topic routing, restore-job freshness, and
repository fanout. The report is written to
`.artifacts/well-architected/evidence.json` with a sanitized Markdown summary at
`.artifacts/well-architected/evidence.md`; missing external evidence is reported
as a blocker rather than treated as success. IAM account-access evidence is
aggregate only: do not emit user names or access key IDs.
The `Well-Architected Evidence` workflow runs the same collector against the
real test-account OIDC role for trusted PRs and pushes, uploads the JSON and
Markdown artifacts, and appends the Markdown summary to the GitHub job summary.
The trusted PR and push path is enforced: non-scheduled runs fail when the
collector exits non-zero. Fork PRs do not receive AWS credentials and record an
unprivileged skip summary instead.
The Make target only creates the output artifact paths; the Python collector
reads the standard environment variables directly when the matching CLI flags
are omitted. When set, `PR_NUMBER`, `AWS_ACCOUNT_ID`, `OPERATIONS_TOPIC_ARN`,
`OPERATIONS_CLOUDTRAIL_NAME`, `RESTORE_DRILL_EVIDENCE`,
`QUESTION_MATRIX_EVIDENCE`, `EXTERNAL_CONTROL_EVIDENCE`, and
`PRODUCTION_DR_OWNER_EVIDENCE` are standard evidence inputs, not secrets.
Restore evidence must be scoped to this bootstrap workload and include cleanup
confirmation for any isolated restore location.
The collector also reads non-secret Dependabot alert metadata for the configured
manifest path, or for an explicit dependency when `--dependabot-dependency` is
set. Unresolved high or critical default-branch alerts remain SEC11 blockers
until closed or covered by an owner-approved exception.
If `DEPENDABOT_EXCEPTION_EVIDENCE` is set, the collector reads a non-secret
JSON exception record and only treats it as coverage when it is current,
matches the dependency scope and manifest, covers the exact open alert numbers,
and records owner approval plus a remediation plan. Invalid or expired exception
records do not suppress live alert blockers.
When `report-dependabot-exception` writes JSON, it reads the latest collector
`github_dependabot_alerts` evidence, copies the exact open alert numbers, and
rejects missing evidence notes, invalid approvals, missing or expired
`DEPENDABOT_EXCEPTION_EXPIRY_DATE`, stale or future
`DEPENDABOT_EXCEPTION_REVIEW_DATE`, and missing dependency or manifest metadata
before producing a record for `DEPENDABOT_EXCEPTION_EVIDENCE`.
Set `DEPENDABOT_EXCEPTION_FORCE=1` only when intentionally replacing an
existing Markdown or JSON exception artifact.
If `ALERT_ROUTE_OBSERVATION_EVIDENCE` is set, the collector reads a non-secret
SRE-approved alert-route observation record. The record must be current,
unexpired, include an approved downstream route or queue-owner process,
evidence/remediation notes, and match the live stable SNS/SQS route metadata
exactly. Volatile queue-depth counts are retained as observation-only metadata
and are not used for exact matching.
When `report-alert-route-observation` writes JSON, it rejects missing or
expired `ALERT_ROUTE_EXPIRY_DATE`, stale or future `ALERT_ROUTE_REVIEW_DATE`,
and decision values the collector would reject.
Set `ALERT_ROUTE_OBSERVATION_FORCE=1` only when intentionally replacing an
existing Markdown or JSON observation artifact.
If `SECURITY_ACCOUNT_ATTESTATION_EVIDENCE` is set, the collector reads a
non-secret JSON security-owner attestation for aggregate IAM account-access
posture. The attestation must be current, unexpired, owner-approved, include
human MFA/SSO, active-key, permissions-boundary or exemption decisions, and
match the live aggregate IAM counts exactly. It can only cover the human-access
and active-key exception blockers; root MFA, root access keys, or unreadable IAM
metadata remain hard failures.
When `report-security-account-attestation` writes JSON, it rejects missing or
expired `SECURITY_ACCOUNT_EXPIRY_DATE`, stale or future
`SECURITY_ACCOUNT_REVIEW_DATE`, and owner decision values the collector would
reject.
Set `SECURITY_ACCOUNT_ATTESTATION_FORCE=1` only when intentionally replacing an
existing Markdown or JSON attestation artifact.
If `PRODUCTION_DR_OWNER_EVIDENCE` is set, the collector reads a non-secret JSON
production DR owner record. The record must be current, unexpired,
owner-approved, include production recovery ownership, escalation,
communications, RTO/RPO, latest accepted drill, next review, evidence retention,
and match the latest restore-drill metadata exactly.
When `report-production-dr-owner-evidence` writes JSON, it rejects missing or
expired `PRODUCTION_DR_EXPIRY_DATE`, stale or future
`PRODUCTION_DR_REVIEW_DATE`, missing owner actions, invalid approvals, and
restore-drill mismatches the collector would reject.
Set `PRODUCTION_DR_OWNER_FORCE=1` only when intentionally replacing an existing
Markdown or JSON production DR owner artifact.
Question-matrix and external-control records must include owner, freshness,
coverage, unresolved-count, evidence-location, and fallback fields; boolean
confirmation flags do not unlock final 5/5 scores.
Question-matrix records must also include `frameworkSourceVerification` with a
fresh `checkedAt`, source label, the official AWS Well-Architected TOC URL
(`https://docs.aws.amazon.com/wellarchitected/latest/framework/toc-contents.json`),
and pillar question counts matching the current AWS Well-Architected Framework
question set: Operational Excellence `11`, Security `11`, Reliability `13`,
Performance Efficiency `5`, Cost Optimization `11`, and Sustainability `6`.
Run `make verify-well-architected-questions` when refreshing the matrix to
compare the local Markdown matrix rows, `questionScores` IDs, `questionCount`,
pillar counts, `unresolvedQuestionCount`, `unresolvedQuestionIds`,
per-pillar unresolved counts, score averages, 1-5 score values, status values,
score/status consistency, and `frameworkSourceVerification` source metadata
against the AWS public Framework TOC; the verification artifact records its own
`checkedAt` timestamp for audit freshness and includes a sanitized copy of the
validated framework-source metadata. By default the Make target writes this
artifact to `.artifacts/well-architected/question-verification.json`; set
`AWS_WA_QUESTION_VERIFY_OUTPUT` only when a different path is needed.
The hosted Well-Architected Evidence workflow runs the verifier after the
collector, renders `.artifacts/well-architected/owner-closeout-bundle.md` with
`make report-well-architected-closeout`, appends the closeout audit to the job
summary, and uploads the full `.artifacts/well-architected` directory.
Non-passed `questionScores` entries must also retain non-empty `evidenceRefs`
so each remaining blocker maps to a concrete issue, collector check, script, workflow,
or evidence artifact.
External-control records are checked per control as well as at the file level:

- `controlCount` must match the number of objects in `controls`
- `unresolvedControlCount` must match controls whose `status` is not `passed`
- every required control ID must be present
- every control, passed or unresolved, must include a non-empty `evidence` string list
- every non-passed control must also include a non-empty `unresolvedReason`

The accepted shape is intentionally non-secret:

```json
{
  "id": "branch_protection",
  "status": "passed",
  "evidence": [
    "GitHub ruleset 13906584 requires Ruff, Ty, Maintainability, Architecture, Structural, Dependency Hygiene, Coverage, Local Battery, Mutation, Run Bats Tests, Secrets Scan, Dependency Audit, Bandit, Dependency Review, Actionlint, Yamllint, Hadolint, Preview, Destructive Diff Gate, IAM Validation, Policy, CodeQL (python), CodeQL (actions), and Test Account Evidence."
  ]
}
```

For unresolved controls, keep the evidence non-secret and explain the blocker:

```json
{
  "id": "security_account_controls",
  "status": "unresolved",
  "evidence": [
    "Aggregate IAM collector reports root/account MFA enabled and no root access keys."
  ],
  "unresolvedReason": "Security-owner attestation for human MFA/SSO and the active IAM user access-key exception is still pending."
}
```

The accepted Dependabot exception shape is also non-secret:

```json
{
  "workload": "bootstrap-infrastructure",
  "owner": "security-reviewer",
  "approvedBy": "Kravalg",
  "reviewedAt": "2026-06-10T09:00:00Z",
  "expiresAt": "2026-06-17T09:00:00Z",
  "dependencyName": "all",
  "dependencyNames": ["GitPython", "urllib3"],
  "manifestPath": "uv.lock",
  "alertNumbers": [4, 5, 6, 7, 8, 9, 10],
  "approval": "approved",
  "reason": "Patched lockfile is staged and default-branch alert closure is pending merge.",
  "remediationPlan": "Merge the patched lockfile or revisit the exception before expiry.",
  "evidence": [
    "Security owner approved this short exception window."
  ]
}
```

## Production protection

Production release automation has two boundaries:

- `prod-preview` can create review evidence but cannot apply changes
- `prod` can apply only after GitHub environment approval, branch protection,
  and commit SHA verification

The production workflow also checks that the requested commit SHA already has a
successful `Pulumi Test Deploy` workflow run on `main`. That keeps production
from bypassing the test-account deployment path.

Approvers should review the production preview summary, destructive diff result,
IAM validation result, target account evidence, and commit SHA before approving
`prod`. Keep preview artifacts on short retention and do not upload Pulumi stack
exports.

## Nightly-only checks

Nightly workflows are visible but do not block pull requests:

| Check | Purpose |
| --- | --- |
| `Drift Detection` | Runs `pulumi preview --refresh --expect-no-changes` against configured `test` and production preview stacks |
| `Scorecard` | Runs OpenSSF Scorecard and uploads SARIF results for repository health visibility |

Drift detection intentionally skips when `PULUMI_BACKEND_URL` is not configured
for a shared backend. Running a drift job against an ephemeral file backend on a
fresh GitHub runner would be misleading.

## Manual maintainer follow-up

The workflows are committed, but source installation is distinct from live cutover:

1. Use the separately reviewed operator program and ownership procedure to
   apply the Pulumi test and production stacks that own `GitHubCiConfigRead` roles and
   fixed AWS Secrets Manager containers. The shipped `pulumi/github-ci-bootstrap`
   project is documented in the [operator guide](github-ci-bootstrap-stack.md);
   its presence does not authorize a new live replay.
2. Populate the exact four payloads and independent repository account pins;
   verify all required privileged CI and saved-plan execution with current evidence.
3. Keep the protected `prod` approval boundary and every other installed command
   environment. Verify required reviewers, main-only branch rules and no stale AWS trust subjects.
4. Run **GitHub Environment Legacy Variable Cleanup** with `dry_run=true` first.
   Its temporary `GH_ENVIRONMENT_ADMIN_TOKEN` belongs only in protected
   `governance`; review exact variable deletions and remove the token afterward.
   No cleanup is automatic or permitted merely because local tests pass.
5. Before fingerprint-v2 consumption, reconcile streams through protected
   `operations-alert-reconcile`. Backfill and closure each require an HTTPS
   `sre_confirmation_reference` to sanitized SRE confirmation. Follow the
   [alert cutover procedure](alert-routing-evidence.md); preserve uncertainty if
   the full stable identity of an old stream cannot be recovered.
6. Retain every required check, independent review and genuine deployment gate.
   Record unavailable external evidence as blocked/deferred, never success.

Repository administrators can verify the installed protection settings with:

```bash
gh api graphql \
  -f query='query { repository(owner:"VilnaCRM-Org", name:"bootstrap-infrastructure") { viewerPermission viewerCanAdminister } }' \
  --jq '.data.repository'

GITHUB_REPOSITORY_CONTROLS_REPO=VilnaCRM-Org/bootstrap-infrastructure \
GITHUB_REPOSITORY_CONTROLS_PROD_REVIEWER=Kravalg \
GITHUB_REPOSITORY_CONTROLS_PROMOTION_APP_ID="${PROMOTION_APP_ID:?Set the dedicated App ID}" \
GITHUB_REPOSITORY_CONTROLS_MODE=--apply \
make configure-github-repository-controls
```

The GraphQL preflight must report an admin-capable identity before `--apply`
can update repository-owned rulesets or protected environments. The current
non-admin evidence for issue #17 is `viewerPermission=WRITE` and
`viewerCanAdminister=false`, so this command is intentionally expected to stop
at the admin-rights preflight until a repository administrator runs it.

Set `GITHUB_REPOSITORY_CONTROLS_MODE=--dry-run`, or omit the variable, to
inspect the ruleset and protected environment payloads. Dry runs resolve the
reviewer login to the numeric GitHub user ID used by the environment API. Set
`GITHUB_REPOSITORY_CONTROLS_MODE=--verify-only` after applying settings
manually or through another tool to re-read the active `main` ruleset and
`prod` environment without writing. With
`GITHUB_REPOSITORY_CONTROLS_MODE=--apply`, the helper writes the desired
controls and then runs the same verification. Verification exits non-zero unless
the required checks, pull-request review/thread-resolution rules,
protected-branch deployment policy, self-review prevention, and configured
production reviewer are visible in GitHub metadata.

`--apply` updates the `main` ruleset and the protected environments; it never edits classic `main` branch
protection. When `--verify-only` reports retired contexts in classic protection,
a repository administrator must remove every context the blocker names (for
example all three retired checks below), keeping all other classic requirements,
then rerun `--verify-only`:

```bash
printf '%s' '["Preview","Destructive Diff Gate","IAM Validation"]' | gh api \
  repos/OWNER/REPO/branches/main/protection/required_status_checks/contexts \
  -X DELETE --input -
```

## Current limitations

- CodeQL is GitHub-native; the repository keeps the workflow under structural
  test coverage, but there is no local `make` equivalent
- The custom VilnaCRM CrossGuard pack is the enforced policy-pack layer in this
  template; the workflow does not vendor the Node-based AWSGuard package into
  the Python/uv Docker image
- IAM validation is only as complete as the preview artifact; policies that are
  created entirely outside Pulumi still need separate review

## Controller scope limits

The controller's compare-based scope check supports at most 300 changed files. Both authenticated execution preflight and promotion scope reject incomplete file lists. Split larger changes into independently reviewed PRs; a truncated comparison never authorizes execution or success. Expanding this limit requires an exact-head/base-bound file-list contract in both paths.

The current platform supports the commercial AWS partition and the fixed TEST/PROD account contracts. A partition-shaped library argument or ARN does not establish GovCloud, China or isolated-region support. Those environments require a separately reviewed end-to-end credential, endpoint, IAM, backend and workflow contract.

The configuration helper requires the dedicated promotion App ID for apply, dry-run and verification. Set `PROMOTION_APP_ID` to the actual configured App's numeric ID before using the example; never use a guessed identity.

The CI loader trims surrounding whitespace from scalar configuration values before exporting them. Backend and KMS validation checks that effective environment value; it does not certify the original secret as byte-for-byte canonical. Embedded whitespace, control characters and malformed provider/backend structure remain rejected.


## Privileged operator project

See the [GitHub CI bootstrap operator guide](github-ci-bootstrap-stack.md) for
account and repository pins, protected ownership, provider continuity, saved-plan
replay and the distinction between operator receipts and comment deployments.

The delegated governance program and service scaffold inputs are included.
Generate the complete dependency closure with
[`scripts/scaffold_infrastructure_repository.py`](../scripts/scaffold_infrastructure_repository.py).
See [the governance runbook](governance-stack.md); real workload capability and
current-head deployment/manual acceptance remain separate prerequisites.

The Well-Architected Data Validation (Advisory) job checks selected committed evidence schemas and receipt hashes without cloud or GitHub API credentials. Its success does not satisfy `Test Account Evidence`, renew owner acceptance, or assert all questions are resolved. The protected main publisher retains the complete live collector and the existing required context with its pinned App issuer.

Central PR credential admission is documented in
[Independently reviewed source admission](reviewed-source-admission.md). Ordinary
PR guardrails become unprivileged after the staged activation; the trusted main
workflow admits an independently reviewed exact SHA for AWS-backed preview.
Installed IAM trust retirement, additive ruleset enrollment, the activation flag
and live negative/positive rehearsals are required before this boundary is active.
