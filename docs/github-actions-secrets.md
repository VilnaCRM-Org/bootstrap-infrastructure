# GitHub Actions Secrets and Variables

> **Removed with AWS (2026-12-11):** the AWS-dependent GitHub workflows (Pulumi PR Guardrails, PR Command Runner/Commands, account workflows, Test Deploy, Production, Nightly Guardrails drift, Reviewed PR Preview, Trusted Well-Architected publisher and the Operations Alert Issue Triage workflow) were deleted when the AWS accounts were emptied. Sections below that describe them are historical.

Privileged Pulumi workflows use GitHub OIDC and AWS Secrets Manager. Pulumi
Cloud and Pulumi ESC are not used for CI configuration.

Release workflows may use `REPO_GITHUB_TOKEN` when present and fall back to `GITHUB_TOKEN`
for repository-scoped release automation.

## Source Of Truth

AWS Secrets Manager is the account-configuration boundary and stores
account-local CI values. GitHub stores only non-secret metadata needed to find
and read those values:

- `AWS_TEST_REGION`
- `AWS_TEST_ACCOUNT_ID`
- `AWS_TEST_PR_CI_CONFIG_ROLE_ARN`
- `AWS_TEST_CI_CONFIG_ROLE_ARN`
- `AWS_PROD_REGION`
- `AWS_PROD_ACCOUNT_ID`
- `AWS_PROD_PREVIEW_CI_CONFIG_ROLE_ARN`
- `AWS_PROD_CI_CONFIG_ROLE_ARN`

The role ARNs and account IDs are not secret. Each role is trusted by GitHub OIDC
and scoped to one fixed CI secret suffix. The loader checks the independently
configured account ID before assuming the role, then verifies the returned CI
configuration belongs to that same account.

The config-reader policy permits the AWS-managed Secrets Manager key's existing
decrypt grant only when the request comes through Secrets Manager in the expected
region and carries the exact owned secret ARN in its encryption context. Separate
explicit denials reject a missing or different service and a missing or different
secret ARN. Direct KMS decryption, Pulumi secrets decryption and other secrets
remain denied; no general KMS allow is added.

The installed trusted controller retains separate governance routing. The shipped
operator program owns the governor/boundary prerequisites; the delegated
governance program is included; its first live apply still requires the
[governance prerequisites](governance-stack.md). The config-reader repair changes
existing inline policies without provisioning roles or broadening platform
deployment permissions.

Every command environment allows exactly the `main` branch through a custom
deployment branch rule. Administrator bypass is disabled; the sole reviewer is
`Kravalg`, with self-review prevented. The evidence signing-key environment also
allows only `main`, with no reviewer gate because it publishes verified results
after the protected apply jobs. Verify the actual deployment branch rules through
the separate GitHub API endpoint; the environment mode alone is insufficient.

## Fixed Secret IDs

| CI suffix | AWS Secrets Manager secret ID |
| --- | --- |
| `test-pr` | `/bootstrap-infrastructure/ci/test-pr` |
| `test` | `/bootstrap-infrastructure/ci/test` |
| `prod-preview` | `/bootstrap-infrastructure/ci/prod-preview` |
| `prod` | `/bootstrap-infrastructure/ci/prod` |

The separately reviewed operator stack owns `test-pr` and `test` in the test
account, and `prod-preview` and `prod` in production. The platform consumes
references and must not take duplicate ownership. Operator stack outputs include
`ciConfigurationSecretIds`, `ciConfigurationSecretArns`, and
`githubCiConfigReadRoleArns`.

## Contabo stack secrets and environments

Two workflows implement issue 749 (`/pulumi test|prod preview|up`):
`contabo-pr-commands.yml` (intake, `issue_comment`) holds no secret of any
kind. `contabo-pulumi.yml` (`workflow_dispatch` only, dispatched by intake)
reads four Contabo secrets, `CONTABO_CLIENT_ID`, `CONTABO_CLIENT_SECRET`,
`CONTABO_API_USER` and `CONTABO_API_PASSWORD`. They map to the provider's
`CNTB_OAUTH2_*` environment variables only on the one credentialed step of
each credentialed job (`preview-run`, `apply-plan`, `apply-run`, `reinstall-run`, `idempotence`)
and on the one credentialed step of `contabo-drift.yml` (`drift`), which holds
`contents: read` only and no environment. Issue writes of the drift check happen
in its `report` job, which holds no secret.

The four Contabo credentials are organization secrets with visibility
limited to `VilnaCRM-Org/bootstrap-infrastructure`. Any workflow in this
repository can read them from any branch without an approval, and fork pull
requests do not receive them. The
owner accepted this risk on 2026-12-17, because only maintainers with write
access can push. These four Contabo credentials stay organization secrets;
no migration to environment secrets is planned.

Issue 386 adds a Cloudflare token for the R2 buckets of `pulumi/clusters`.
`contabo-pulumi.yml` maps it to `CLOUDFLARE_API_TOKEN` and reads it from two
places. The organization secret `CLOUDFLARE_R2_READ_TOKEN` (selected
repository: this one) goes to the Pulumi step of `preview-run`,
`apply-plan`, `idempotence` and the nightly `drift` job of
`contabo-drift.yml`. Issue 752 adds one more consumer of the read token: the fetch
step of `r2-backup-inventory.yml`, which lists bucket metadata daily and
uploads no artifact. `preview-run` also uses the same token for its inventory
fetch, inside the same Pulumi step. The environment secret `CLOUDFLARE_R2_ADMIN_TOKEN`, stored in
`contabo-test` and `contabo-prod` only, goes to the `up --plan` step of
`apply-run`, after the environment approval. The environment secrets
`K3S_ETCD_S3_ACCESS_KEY_ID` and `K3S_ETCD_S3_SECRET_ACCESS_KEY` live in the
same two environments and are not read by any workflow yet. The bootstrap
project writes all of them; see `docs/r2-buckets.md`.

Issue 751 adds the read-only Cloudflare edge token `CLOUDFLARE_EDGE_READ_TOKEN`
(Tunnel, Access, Zone, DNS, Zone Settings, Zone WAF and Cache Settings Read; no write and no
R2 group). It is an environment secret of `contabo-test-drift` and
`contabo-prod-drift` only: environments with no required reviewer whose only
deployment branch policy is `main`, so only default-branch code reads it. Its
one consumer is the edge pass of the nightly `drift` job of
`contabo-drift.yml`, which checks that branch policy before reading it. See
`docs/cloudflare-access.md`, "Tokens".

Issue 438 adds the environment `release` (`main` only, no reviewer) with one secret,
`RELEASE_APP_PRIVATE_KEY`, the key of the App `vilna-release`. Its consumers are
the job `open` of `release-pr.yml`, the jobs `promote` and `settle` of `promote.yml` and the job
`rollback` of `service-rollback.yml`. The repository variables `RELEASE_APP_CLIENT_ID`,
`RELEASE_AUTOMATION_ENABLED`, `RELEASE_AUTO_MERGE`, `PROMOTION_AUTOMATION_ENABLED` and
`CRM_PROMOTION_AUTOMATION_ENABLED` are not secret. See
[service-release.md](service-release.md) and [automatic-releases.md](automatic-releases.md).

The state backend is Cloudflare R2: organization secrets `R2_ACCESS_KEY_ID`,
`R2_SECRET_ACCESS_KEY` and `PULUMI_CONFIG_PASSPHRASE` (same visibility and
risk acceptance) and the organization variable `R2_ACCOUNT_ID` (not secret).
The bootstrap project `pulumi/state-backend/` writes them; nobody pastes a
value. They map to `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` and
`PULUMI_CONFIG_PASSPHRASE` only on the same credentialed steps of
`contabo-pulumi.yml`, on the `drift` step of `contabo-drift.yml` and on the
export step of `contabo-state-backup.yml`.
`PULUMI_ACCESS_TOKEN` and `vars.PULUMI_BACKEND_URL` are not read. See
`docs/state-backend.md`.

The cluster bootstrap secrets read by the reinstall job are different: they
are environment secrets of `contabo-test` and `contabo-prod`, never
repository or organization secrets. Their contract, owner commands and
custody record are in [cluster-secrets.md](cluster-secrets.md).

Those credentialed steps are not credential-free: in `preview-run` and
`apply-plan` the same step that runs `pulumi preview` also runs `discover`
and the full `check` (the live product checks; the duplicate-server and
live-inventory cap checks run for `up` only) with every Contabo and R2 credential present, and `apply-run` runs
`pulumi up`. Credential-free analysis happens only in the analyze jobs,
`preview-check` and `apply-guard`: they hold no secret, download only the
redacted preview (and, for `up`, the gpg-encrypted plan, which they cannot
decrypt) and verify its SHA-256. `preview-check` runs `check --skip-product`,
`digest` and `summarize`, and is where the preview evidence for the pull
request comes from. `apply-guard` verifies the saved plan, runs the `pin`, `nodes`, `firewall`,
`preview`, `unset` and `check` guards on the redacted preview of the saved plan
and compares its digest with the previewed one, so it is where to diagnose an
apply refusal. Both run from the one checkout `contabo-pulumi.yml` makes of its own
dispatched ref.

`contabo-pulumi.yml` is reachable only through `workflow_dispatch`, gated by
`dispatch-guard.yml` as defined on the dispatched ref (a branch author can change it; allowlist `Kravalg,dmytrocraft,github-actions[bot]`,
since intake dispatches with its own GitHub token) and by its own `verify`
job, which re-reads the pull request before any credentialed job runs.
`issue_comment` workflows always run from the default branch, so a
deployment branch policy gates nothing in intake; but `contabo-pulumi.yml`
runs on the dispatched PR branch, so its apply jobs use the dedicated
`contabo-test` and `contabo-prod` environments, which admit PR branches;
the shared `test`/`prod` environments stay limited to `main` (see
`docs/contabo-provider.md` "Workflow and availability"). The
approval for `up` is the required reviewer of the `contabo-test` and
`contabo-prod` GitHub environments; each `up` asks for one approval, on `apply-run`. Required settings for both environments: required reviewer
drawn only from `@Kravalg` and `@dmytrocraft` (self-review and admin
bypass are not enforced, by owner decision). The `apply-run`
job reads `GET /repos/{repo}/environments/{env}` before any secret-bearing
step and fails closed unless those settings hold. The environments do not
protect the secrets. The workflow touches no AWS account and writes no
secret into evidence or state. The intake workflow does nothing until the
owner merges `contabo-pr-commands.yml`, and it dispatches `contabo-pulumi.yml`
only once that workflow also exists on the default branch.

## Runtime Contract

`.github/actions/load-aws-ci-env`:

1. derives the fixed Secrets Manager secret ID from the workflow input suffix;
2. assumes the matching `GitHubCiConfigRead-*` role through GitHub OIDC;
3. reads the JSON payload with AWS CLI;
4. validates required keys and account ID without printing values;
5. exports the validated environment variables for later workflow steps.

Workflows must not accept account, role, backend, stack, or secret-provider
values from pull request text, issue comments, repository dispatch payloads, or
GitHub Environment variables.

## Required JSON Keys

Common keys:

- `AWS_ACCOUNT_ID`
- `AWS_REGION`
- `PULUMI_BACKEND_URL`
- `PULUMI_SECRETS_PROVIDER`

Purpose-specific keys:

- `AWS_PREVIEW_ROLE_ARN`
- `AWS_APPLY_ROLE_ARN`
- `AWS_DRIFT_ROLE_ARN`
- `AWS_OPERATIONS_ALERT_TRIAGE_ROLE_ARN`
- `PULUMI_PREVIEW_STACKS`
- `PULUMI_DRIFT_STACKS`
- `OPERATIONS_ALERT_QUEUE_NAME`
- `OPERATIONS_TOPIC_ARN`
- `OPERATIONS_CLOUDTRAIL_NAME`

## Operator Runbook

Follow [AWS Secrets Manager CI cutover manual](aws-secrets-manager-ci-cutover.md)
to refresh AWS CLI credentials, apply Pulumi stacks, populate Secrets Manager
payloads, set GitHub variables, verify privileged CI, and remove legacy GitHub
Environment variables.
The operator program at `pulumi/github-ci-bootstrap` is included in this source.
Use the [operator guide](github-ci-bootstrap-stack.md) and its independently
reviewed ownership/migration procedure; do not recreate live roles.

Never paste secret payloads into chat, GitHub issues, workflow logs, docs, or
Pulumi config. Use `put-secret-value` with a private local JSON file, and use
`describe-secret` for metadata-only verification.

## Legacy GitHub Environment Cleanup

The workflow **GitHub Environment Legacy Variable Cleanup** was deleted on 2026-12-23. It waited for
AWS-backed CI to be green, which can never happen again. An administrator removes old `AWS_*` and `PULUMI_*`
variables of an environment by hand: `gh variable list --env <environment>`, then
`gh variable delete <name> --env <environment>`. `GH_ENVIRONMENT_ADMIN_TOKEN` is not needed any more.

If legacy operations-alert issues need reconciliation and no new queued alert
exists to create a canonical issue, use **Operations Alert Canonical Backfill**
with an SRE-confirmed `stable_event_json` object first. Then use
**Operations Alert Legacy Reconcile** and provide the required
`sre_confirmation_reference`.


## Organisation GitHub App key (issue #370)

The private key of the App `vilnacrm-app` (id 941231) is the organisation secret `VILNACRM_APP_PRIVATE_KEY`. In a
repository that may read it, a workflow on **any branch** can read it. So everybody who may push a branch there can act as
the App: write contents, pull requests, issues, checks and workflow files in every repository where it is installed. An
environment that admits only `main` closes this, because a job gets its secrets only on `main`.

State on 2026-12-23, read from the default branches (names and triggers only):

| Repository | Workflows that use the key | Next step |
| --- | --- | --- |
| `website` | `autorelease.yml` | Done: environment `org-deploy-app`, no access to the organisation secret |
| `bootstrap-infrastructure` | `template-sync-app.yml` | Reads the environment `org-deploy-app`. Owner: take the repository off the list of the organisation secret |
| `core-service` | `autorelease.yml`, `template-sync-app.yml` | Environment |
| `core-service` | `code-lint-and-prettify.yml`, `graphql-diff.yml` | They run on `pull_request`, never on `main`: use `GITHUB_TOKEN` |
| `crm` | `autorelease.yml`, `main-verification.yml` | Environment |
| `php-service-template` | `autorelease.yml`, `template-sync-app.yml` | Environment |
| `ui-toolkit` | `autorelease.yml` | Environment |

Rules for every job with the key:

- it names `environment: org-deploy-app`, and asks `actions/create-github-app-token` for the smallest `permission-*` and
  `repositories:`;
- it never runs on `pull_request_target` or `workflow_run`, and never checks out code that nobody reviewed;
- the repository is public. On GitHub Free a private repository has no such environments.

`vilnacrm-app` stays in the bypass lists of the repositories whose release pushes the changelog to `main` (owner decision,
2026-12-22).

**Owner steps, one repository at a time.** Never print the key or type it on a command line.

1. Create the environment `org-deploy-app` with the only deployment branch `main`. Check:
   `gh api repos/VilnaCRM-Org/<repo>/environments/org-deploy-app/deployment-branch-policies --jq '[.branch_policies[].name]'`
   shows `["main"]`.
2. Store `VILNACRM_APP_ID` and `VILNACRM_APP_PRIVATE_KEY` in it, the key from a file:
   `gh secret set VILNACRM_APP_PRIVATE_KEY --env org-deploy-app --repo VilnaCRM-Org/<repo> < <key file>`. An environment
   secret wins over the organisation secret, so nothing breaks in between.
3. Merge the workflow change, and see one green run on `main`.
4. Take the repository off the list of the organisation secret. When the list is empty, delete the secret.
5. **Last, change the key,** because somebody may have copied the old one: create a new key in the App settings, store it in
   every environment, see one green run of each, then delete the old key and the files. If the old key is deleted first, the
   jobs fail until the new one is stored.

The way back for steps 3 and 4 is to revert the change and to add the repository to the list again.

## Privileged operator project

See the [GitHub CI bootstrap operator guide](github-ci-bootstrap-stack.md) for
account and repository pins, protected ownership, provider continuity, saved-plan
replay and the distinction between operator receipts and comment deployments.

The delegated governance program and service scaffold inputs are included.
Generate the complete dependency closure with
[`scripts/scaffold_infrastructure_repository.py`](../scripts/scaffold_infrastructure_repository.py).
See [the governance runbook](governance-stack.md); real workload capability and
current-head deployment/manual acceptance remain separate prerequisites.

After central bootstrap activation, `AWS_TEST_PR_CI_CONFIG_ROLE_ARN` belongs to
the trusted main `Reviewed PR Preview` workflow, following independent exact-head
review admission. Source installation retains legacy PR checks. Retire the generic
PR OIDC subject from both this reader and the runtime preview role, enroll all
three distinct reviewed-source statuses pinned to a new dedicated GitHub App while
preserving existing required checks, and then set
`REVIEWED_SOURCE_PREVIEW_ACTIVE=true` before declaring activation. The App key must
exist only in the main-only `reviewed-source-publisher` environment; neither
`GITHUB_TOKEN` nor the existing promotion App is an allowed publisher fallback. See
[reviewed-source admission](reviewed-source-admission.md) for rollout and the
separate downstream-service gap.
