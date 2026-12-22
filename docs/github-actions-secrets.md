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
(Tunnel, Access, Zone, DNS, Zone Settings and Zone WAF Read; no write and no
R2 group). It is an environment secret of `contabo-test-drift` and
`contabo-prod-drift` only: environments with no required reviewer whose only
deployment branch policy is `main`, so only default-branch code reads it. Its
one consumer is the edge pass of the nightly `drift` job of
`contabo-drift.yml`, which checks that branch policy before reading it. See
`docs/cloudflare-access.md`, "Tokens".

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

After AWS-only privileged CI is green, run **GitHub Environment Legacy Variable Cleanup**
with `dry_run=true`. The workflow needs a
`GH_ENVIRONMENT_ADMIN_TOKEN` with repository **Environments** write permission.
GitHub documents **Environments** read for inventory and write for deletion on
the [environment-variable endpoints](https://docs.github.com/en/rest/actions/variables#delete-an-environment-variable).
Repository **Variables** permission is a different scope and is not required
by this cleanup workflow.
Store it only in the protected `governance` environment, never as a repository
secret. The cleanup job is restricted to `main` and waits for the environment
reviewer before receiving this token. Remove the temporary token after cutover.
Review the planned deletion of legacy keys, including old `PULUMI_PR_*`
variables, then rerun with `dry_run=false` and the documented confirmation
sentence from the cutover manual.

If legacy operations-alert issues need reconciliation and no new queued alert
exists to create a canonical issue, use **Operations Alert Canonical Backfill**
with an SRE-confirmed `stable_event_json` object first. Then use
**Operations Alert Legacy Reconcile** and provide the required
`sre_confirmation_reference`.


## Organisation GitHub App key (issue #370)

Schedule: the owner does the steps below after the first website release,
not before. Until then the weakness described here stays open.

Status: planned. Owner steps below; nothing here is applied by a workflow.

### The weakness

The private key of the organisation App `vilnacrm-app` (App id 941231) is an
organisation secret, `VILNACRM_APP_PRIVATE_KEY`, visible to the repositories
selected for it (`gh api orgs/VilnaCRM-Org/actions/secrets/VILNACRM_APP_PRIVATE_KEY/repositories`
lists them). A workflow file on any branch of such a repository can read an
organisation or repository secret, so everyone who can push a branch there can
write a workflow that mints tokens as the App, with all permissions the App
installation holds (see #370 for the list), in every repository it is
installed on. An environment limited to `main` closes this: a job that names
the environment gets its secrets only on `main`, and `main` needs a reviewed
pull request.

### Uses today

Found by reading the workflows on the default branches of the repositories
that can read the secret (names and triggers only; re-run the search before
acting):

| Use | Trigger | What the token does | Needed rights | Environment on `main` possible |
| --- | --- | --- | --- | --- |
| Template sync (several repositories; here `template-sync-app.yml`) | schedule, manual | reads the template repository, opens a sync pull request, may change workflow files | contents, pull requests, workflows | yes (`user-service` already uses a `template-sync` environment) |
| Autorelease / release (`autorelease.yml`, `release.yml`) | push to `main` | pushes the changelog commit and tag, creates the release | contents write | yes; or a reviewed release pull request path (S0.2) instead of a push that skips review |
| GitHub token rotation (infrastructure repositories of the web projects) | push to `main`, schedule, manual, `repository_dispatch` | mints an installation token and stores it in a cloud secret for a pipeline | should be contents read on the one repository | yes, with a `repositories:` and `permission-*` limit on the token request |
| Lint, formatter and diff workflows (`super-linter.yml`, `code-lint-and-prettify.yml`, `graphql-diff.yml`) | `pull_request` | check out the PR head, push fixes, comment | contents, pull requests, checks | no: a pull request runs from its own branch, never from `main`; use `GITHUB_TOKEN` |

### Target

1. The key (and the id) only as secrets of an environment named
   `org-deploy-app`, with the deployment branch `main` only, a required
   reviewer where a human gate makes sense (not for the scheduled rotation),
   and no administrator bypass; only in the repositories with a use of the
   last-but-one column above. Not as an organisation or repository secret.
2. Every job that mints a token declares `environment: org-deploy-app` and
   requests the narrowest permissions and repositories with
   `permission-<name>` and `repositories:` of `actions/create-github-app-token`.
3. Jobs that run on `pull_request` stop using the App. They use
   `GITHUB_TOKEN` with an explicit `permissions:` block. If a fixer must push
   to the PR branch, make the job a check that fails with the diff, or run the
   fix as a separate reviewed step; do not keep the key for it. A push made
   with `GITHUB_TOKEN` does not start new workflow runs, which is the reason
   the App was used; accept that, or re-run checks by hand.
4. Pull requests from forks do not receive secrets with `pull_request`, and
   that must stay true: never use `pull_request_target` or `workflow_run` in a
   job that has the key, and never check out untrusted code in such a job.
5. Keep the App in the review-bypass lists (branch protection and rulesets)
   of the repositories whose automatic release pushes the changelog commit and
   the tag to `main` with it (owner decision, 2026-12-22). The protection then
   comes from the key: only jobs on `main` can use it. Until step 4 has put
   the key into `main`-only environments and removed the organisation
   secret, **everyone with push access to a repository that can read the key
   has that bypass as well**, because they can mint a token as the App.
   Remove the bypass from repositories that have no automatic release. Also
   narrow the App itself afterwards: remove the installation permissions that
   no use above needs (the list in #370, in particular secrets, organisation
   secrets, workflows and administration rights), and the repositories it is
   installed on that have no use.
6. GitHub Free: environments with deployment-branch policies and repository
   rulesets work for **public** repositories only. All repositories above are
   public today. If one becomes private, the environment limit stops being
   available there and the key must not be given to that repository.

### Owner steps, in order

The key is read from a file or prompt, never typed on a command line or
printed. Use a directory that only you can read, and delete the file at the
end. `ORG=VilnaCRM-Org`; repeat for each repository `REPO` that keeps a use.

1. **Create the environment** in each `REPO` that needs one, limited to
   `main`:

   ```bash
   gh api -X PUT repos/$ORG/$REPO/environments/org-deploy-app \
     -F deployment_branch_policy[protected_branches]=false \
     -F deployment_branch_policy[custom_branch_policies]=true
   gh api -X POST repos/$ORG/$REPO/environments/org-deploy-app/deployment-branch-policies \
     -f name=main
   ```

   Check: `gh api repos/$ORG/$REPO/environments/org-deploy-app --jq '.deployment_branch_policy'`
   shows custom policies, and `.../deployment-branch-policies --jq '[.branch_policies[].name]'`
   shows `["main"]`. If skipped: the secret of step 2 would be readable from any
   branch, which is the weakness itself.
2. **Put the current key into the environment** (the same value as the
   organisation secret; take it from your secure copy, not from GitHub, which
   never shows it):

   ```bash
   gh secret set VILNACRM_APP_PRIVATE_KEY --env org-deploy-app --repo $ORG/$REPO < /secure/dir/app-key.pem
   gh secret set VILNACRM_APP_ID --env org-deploy-app --repo $ORG/$REPO --body 941231
   ```

   Check: `gh secret list --env org-deploy-app --repo $ORG/$REPO` shows the two
   names and dates, no values. If skipped: step 3 workflows fail with an empty
   key.
3. **Workflow pull requests, one per repository**, merged with review: add
   `environment: org-deploy-app` to each App job, add the `permission-*` and
   `repositories:` limits, move the pull request jobs to `GITHUB_TOKEN`. Check
   after merge: one run of each changed workflow on `main` ends green, and a
   run from a test branch is refused by the environment. If skipped or merged
   after step 4: those workflows break because the organisation secret is gone.
4. **Remove the organisation secret** (or take the repository off its
   selected list, one repository at a time; an environment secret of the same
   name wins over the organisation one, and a missing one falls back to it) once no default-branch workflow reads it
   from the organisation level:

   ```bash
   gh secret delete VILNACRM_APP_PRIVATE_KEY --org $ORG
   gh secret delete VILNACRM_APP_ID --org $ORG
   ```

   Check: `gh api orgs/$ORG/actions/secrets --jq '[.secrets[].name]'` no longer
   lists them, and the next scheduled run of each use is green. If skipped:
   every branch of every repository selected for the secret can still use it.
5. **Rotate the key.** The old key may already have been copied, so it is not
   trusted. In the App settings (organisation settings, Developer settings,
   GitHub Apps, `vilnacrm-app`, Private keys) generate a new key; the browser
   saves a `.pem` file, move it into the private directory and `chmod 600` it.
   Set it as in step 2 in every environment, then delete the old key in the
   same settings page and securely delete the old and new files (`shred -u`).
   Check: the settings page lists exactly one key with today's date, the
   environment secrets show a new update time, and one run of each use is
   green. If skipped: a copied old key keeps working until it is deleted. If the
   old key is deleted before step 2 is repeated, the jobs fail until the
   secrets are replaced (no data is lost).
6. **Narrow the App** (item 5 of the target): remove the bypass entries
   of repositories without an automatic release, then edit the installation
   permissions and repositories in the App settings, then check them with
   `gh api orgs/$ORG/installations --jq '.installations[]|select(.app_slug=="vilnacrm-app")|.permissions'`.
   If skipped: whoever holds a key can still do more than any use needs. Never remove the bypass of a repository
   whose release pushes to `main` before that release works without it.

Rollback of steps 1 to 3 is a revert of the workflow pull requests. Step 4 is
reversed by setting the organisation secret again from the secure copy, with
visibility limited to the repositories that still need it.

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
