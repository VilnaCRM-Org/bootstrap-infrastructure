# CI Architecture

This repository keeps CI intentionally close to the local developer workflow.
Docker-backed pull request checks use the same Docker workspace and the same
`make` entrypoints that developers use locally.

## Design Principles

- local/CI parity over bespoke workflow-only commands
- short feedback loops for structural and unit checks
- slow suites kept out of pull requests: mutation testing runs only locally (`make ci`), the k3d Edge Spike and the measured canary run nightly
- safe defaults: least privilege, cancellable duplicates, bounded run time

> **Removed with AWS (2026-12-11):** the AWS-dependent GitHub workflows (Pulumi PR Guardrails, PR Command Runner/Commands, account workflows, Test Deploy, Production, Nightly Guardrails drift, Reviewed PR Preview, Trusted Well-Architected publisher and the Operations Alert Issue Triage workflow) were deleted when the AWS accounts were emptied. Sections below that describe them are historical.

## Workflow Matrix

| Workflow | Primary command | Purpose |
| --- | --- | --- |
| `pr-checks.yml` | `make test-pulumi`, `make test-repository-catalogs`, `make test-repository-fanout`, `make test-dispatch-guards`, `make test-policy`, `make test-unit`, `make test-ruff`, `make test-ty`, `make test-maintainability`, `make test-architecture`, `make test-dependency-hygiene`, `make test-coverage`, `make test-secrets`, `make test-deps-security`, `make test-bandit`, `make test-actionlint`, `make test-yaml`, `make test-dockerfile`, `make test-cli`, `make test-integration`, `make test-platform-tree`, `make test-library-chart`, `make test-platform-versions` | The fast per-push jobs (structural, policy, unit, Python quality, security, Bats, platform checks) behind one shared `Detect changes` job, plus `dev_image` which primes the dev image cache |
| `pr-heavy.yml` | `make ci-guardrails`, `make test-platform-cluster` | Local Battery (the preview guardrails only) and the Argo CD e2e matrix, with the draft semantics below; also runs on `ready_for_review`. The e2e matrix runs only when a path it tests changes (`cluster` group of `scripts/ci_changes.py`) |
| `k8s-edge-spike.yml` | `make test-edge-spike` | Edge Spike (k3d), nightly and by `workflow_dispatch` only |
| `canary-e2e.yml` | `make test-platform-cluster CLUSTER=canary` | Canary E2E (k3d), about an hour, nightly and by `workflow_dispatch` only. Run it by hand on the branch before a merge that changes the analysis, the Rollout templates or the load (see [Canary run](platform-tree.md#canary-run)) |
| `nightly-failure-alert.yml` | `gh issue` | Opens or updates one issue when a scheduled `Edge Spike (k3d)`, `Canary E2E (k3d)` or `R2 Backup Inventory` run fails, times out or is cancelled, or when an automatic `Release PR` or `Promote` run fails or times out |
| `codeql.yml` | GitHub-native | Scans Python code and workflow code with CodeQL |
| `nightly-quality.yml` | `make report-quality` | Publishes maintainability, dead-code, docstring, and SBOM reports |
| `messaging-e2e.yml` | `make test-platform-messaging` | Messaging E2E (k3d), the drills of [Kafka](kafka.md#drills) and Valkey, about half an hour. Runs on pull requests that change the two add-ons and by `workflow_dispatch`. Not a required check |
| `scorecard.yml` | OpenSSF Scorecard | Runs the scheduled Scorecard repository-health check (dispatch-guarded) |
| `dispatch-guard.yml` | reusable guard | Rejects `workflow_dispatch` from actors outside the allowlist (see `dispatch-guards.md`) |

## Multi-Account Environments

AWS Secrets Manager stores account-local CI configuration in the fixed suffixes
`test-pr`, `test`, `prod-preview`, and `prod`. Independently pinned repository
variables `AWS_TEST_ACCOUNT_ID` and `AWS_PROD_ACCOUNT_ID` are validated before
configuration-role assumption; all returned role/backend/KMS values must agree.
The protected `test`, `test-preview`, `prod-preview`, `prod`, `governance`,
`governance-preview`, and `operations-alert-reconcile` environments remain in use.
Configuration suffixes do not replace approval or main-only branch restrictions.
The installed trusted main controller validates original comments, current
permissions, scope, fresh PR head and verified same-head deployment evidence.
No apply/drift role fallback is permitted.

The loader reads only the fixed account-local secret and exports validated keys
without logging the payload. Control roles and secret containers are owned by
an independently reviewed operator project; the platform consumes references.
That separate #60 program is not delivered by this alert cutover. Use the
[AWS Secrets Manager CI cutover manual](aws-secrets-manager-ci-cutover.md).
Shared state and saved plans retain the existing checkpoint's KMS provider state.


Production apply is intentionally split from production preview. The preview job
first verifies that the requested commit already has a successful `Pulumi Test
Deploy` run on `main`, then records sanitized evidence for the reviewed commit.
The apply job runs only in the protected `prod` environment after required
reviewers approve it and the commit SHA is still the reviewed SHA.

PR-comment production promotion follows the same account boundaries, but the
trusted runner performs the test sequence inside the command workflow before
any production job can start. `/pulumi prod plan` and `/pulumi prod up` both
save and validate a test plan, apply it to the `test` account, and run
post-apply drift detection for the exact PR head SHA. Only after that succeeds
does the runner enter `prod-preview`; `/pulumi prod up` then waits on the
protected `prod` environment and applies the saved production plan.

## Shared Controls

### Prepared Docker Context

Docker-backed CI workflows call `make start` before running checks. GitHub-native
jobs such as CodeQL, Dependency Review, and Scorecard do not invoke it because
they do not run inside the repository Docker workspace. For the Docker-backed
jobs, `make start` standardizes the expected local state:

- creates `${HOME}/.aws` with restrictive permissions
- materializes `.env` from `.env.empty` when needed
- enforces owner-only permissions on `.env`
- prepares the `.pulumi-backend` directory used by local-backend test flows
- starts the Compose service so later `make` targets share the same prepared workspace

Centralizing the setup keeps workflows consistent and reduces drift between
checks.

### Concurrency

Every pull-request-oriented validation workflow uses a concurrency group based on
the workflow name and PR number or ref. That prevents multiple stale runs from
contending on the same branch after rapid pushes.

### Timeouts

Every CI job declares `timeout-minutes`. Fast suites fail fast; slower suites
such as mutation testing and the full local battery are allowed more time but
still remain bounded.

### Minimal Permissions

Validation workflows use `contents: read`. `pr-checks.yml` and `pr-heavy.yml`
also hold read-only `actions: read` so the dev image restore can list the pull
request cache scope (see "Dev image cache"). Release and synchronization workflows
ask for broader access only where automation actually needs to write tags,
releases, or pull requests.

Privileged infrastructure jobs add `id-token: write` only when they need GitHub
OIDC. Fork pull-request jobs do not bind a GitHub environment and do not request
OIDC token permission. Privileged jobs should pass `allowed-account-ids` with
the active environment's `AWS_ACCOUNT_ID` and use purpose-specific roles:
preview/drift roles for non-mutating checks and apply roles for deployments.

### Workflow layout and shared `Detect changes`

Required checks are bare job names, so jobs can move between workflow files
without renaming a check. Reusable workflows are not used for this because
they rename checks to `caller / job`. The per-push pull request jobs are
grouped by trigger profile:

- `pr-checks.yml` ("PR Checks"): `push` to `main` and `pull_request` with the
  default types. One `Detect changes` job gates the fast jobs.
- `pr-heavy.yml` ("PR Heavy Suites"): adds `ready_for_review`, so the heavy
  suites run on the same head when a draft is marked ready. It has its own
  `Detect changes` job, skipped on drafts. The fast jobs stay out of it so
  `ready_for_review` does not re-run them.
- `service-publish-selftest.yml` stays separate because its jobs hold
  `packages: write` and `id-token: write`. `well-architected-evidence.yml`
  keeps its schedule, dispatch guard and concurrency. `codeql.yml` has no
  `Detect changes` job. `k8s-edge-spike.yml` uses workflow-level `paths` and
  is informational. `library-chart-publish.yml` runs only on a `main` push of
  `charts/vilna-service/**`, holds `packages: write` and `id-token: write` in a
  protected environment and fails closed without the cosign key
  ([docs/vilna-service-chart.md](vilna-service-chart.md)).
  `library-chart-publish-test.yml` runs the same helper for real on pull
  requests against a throwaway registry with no secrets and `contents: read`.
- The `contabo-*.yml` deploy workflows use none of these workflows, jobs,
  the dev-image action or its cache.

Each of the four workflows that gate jobs has one `Detect changes` job. A new
job that needs gating joins the matching workflow and adds `needs: changes`.

### Dev image cache

Jobs that run `make start` first run the `./.github/actions/dev-image` local
action in `restore` mode, which loads a zstd `docker save` tarball from
`actions/cache/restore` (pinned to a full SHA) so `docker compose up -d` finds
the image and skips the build. Two jobs are excluded because they build
images themselves, and a loaded image gives BuildKit no layer cache:
`Run Bats Tests` (`COMPOSE_TARGET=test` with `run --build`) and
`Lint and test library chart` (builds the separate `charts` image).
`make start` and
the Makefile are unchanged, so local runs use the developer's Docker cache.

- Key: `dev-image-v2-<os>-<arch>-<target>-u<uid>-g<gid>-<base digest>-<ISO week>-<hashFiles(Dockerfile, .dockerignore, pyproject.toml, uv.lock, docker-compose*.yml, .env.empty, scripts/prepare_docker_context.py)>`.
  The runner UID and GID are build arguments of the image, so they are in the key.
  The digest comes from the pinned `ARG BASE_IMAGE` line. The ISO week forces a
  weekly rebuild so unpinned apt packages pick up security updates. Matching is
  exact, with no `restore-keys`, so a stale image is never used.
- Only the `dev_image` job in `pr-checks.yml` writes (`prime` mode). It runs
  only for a `push` to `main`, and it runs `make build` and saves only on a
  cache miss. Pull requests never write, so every trusted entry was built from
  reviewed `main` code.
- A pull request run reads its own PR cache scope before `main`'s, and code in
  an earlier commit of the same PR could save a tampered image there under the
  key a later head computes. So on `pull_request`, after the download and
  before any `docker load`, the restore asks the cache API (`actions: read`)
  whether the PR scope holds an entry for the key. It loads the image only when
  the answer is zero; when an entry exists or the API cannot be read, it loads
  nothing and `make start` builds the image. An entry the restore could have
  used is still listed at that point, so one call per cache hit is enough, and
  it keeps the shared `GITHUB_TOKEN` rate limit free for the deploy workflows.
- Only pull requests into `main` use the cache. Any other base branch's scope
  can hold entries saved by PR-branch code, so those runs build the image.
- A loaded image must carry the expected tag. If load or inspect fails, the
  step removes the partial image, emits a warning and continues, so the cache
  can save time but never fail a job. `dev_image` is not a required check and
  no job needs it.

### Change-based job skipping

Heavy pull request jobs skip themselves when none of the files they read
changed. Each gated workflow starts with a `Detect changes` job that runs the
stdlib-only `scripts/ci_changes.py` on `git diff base...head` and exposes
boolean groups (`python`, `platform`, `bats`, `docker`, `yaml`, `evidence`,
`service_publish`). Heavy jobs declare `needs: changes` plus the condition
`!cancelled() && (needs.changes.result != 'success' || needs.changes.outputs.<group> == 'true')`,
so a failed or skipped `Detect changes` job runs the gated jobs instead of
silently skipping them. The path-to-group
table lives at the top of the script and is covered by
`tests/unit/test_ci_changes.py`.

Rules:

- Skipping happens at job level only. Never add `on.pull_request.paths` to a
  workflow that produces a required check: a check that never reports blocks
  merge, while a job skipped by `if:` reports `skipped` and satisfies it. Job
  `name:` values stay unchanged.
- Only `pull_request` events may skip. `push` to main, `merge_group`,
  `schedule`, `workflow_dispatch`, a missing base or head SHA and any failed or
  empty diff enable every group.
- A change under `.github/`, `Makefile`, `docker-compose*.yml`, `Dockerfile*`,
  `pyproject.toml`, `uv.lock` or `scripts/ci_changes.py` enables every group.
- `Secrets Scan`, `Dependency Review` and the CodeQL jobs never skip.
- The unit suite reads `docs/`, `specs/`, `platform/` and `charts/`, so those
  paths enable the `python` group. A pull request that only touches other
  files (for example `CHANGELOG.md`) skips every gated job. When a new gated
  job reads a path outside the existing groups, add the path to the table
  before relying on the skip.

### Draft PRs

Draft pull requests do not run the heavy suites (issue #257). They live in
`pr-heavy.yml`, which also listens for `ready_for_review`, so marking the PR ready runs the full set
on the same head SHA. To get the full run, mark the PR ready for review.

- The required `Local Battery` job runs only a
  stub step on a draft. The step fails at once with "Draft PR: ... runs when
  the PR is marked ready for review". A skipped job would report as passing,
  and after `ready` that stale result would satisfy branch protection until
  the real job is created, which can take minutes under runner contention. A
  failed check cannot let a merge through, and the real run replaces it. The
  `Detect changes` job in `pr-heavy.yml` is skipped on drafts.
- The informational `Argo CD e2e (k3d)` and `Argo CD e2e (kind)`
  jobs are not required checks, so drafts skip them with
  `!github.event.pull_request.draft` in their `if:`.
- On a draft PR, CI is "green" when every check passes except that
  stub. A PR-finishing flow therefore runs to fast-check green on the draft,
  marks the PR ready, and then waits for the full required set on the same
  head before its final review gate.
- "Re-run jobs" replays the original event, so re-running a stub that ran for
  a draft event fails again. To clear it, mark the PR ready (or toggle draft
  and ready) or push a new commit. Fast checks (unit, structural, policy, Python quality including
  coverage, security scans, CodeQL, Bats, platform tree checks) still run on
  every push, and `push` to `main` is unaffected.

## Local Parity

The repository intentionally avoids workflow-only logic for the core validation
battery.

- `make test` is the fast inner-loop command for the prerequisite sanity check, Pulumi structural tests, repository catalog validation, policy, quality, repo hygiene, unit, integration, coverage, and CLI checks.
- `make ci-pr` runs the whole non-mutation pull-request battery locally in one go. GitHub runs the same targets as separate jobs; `Local Battery` runs only `make ci-guardrails` (`make ci-guardrails-unprivileged` without AWS-backed variables), because every other target of `make ci-pr` is a required job of its own: Structural, Policy, Ruff, Ty, Maintainability, Architecture, Dependency Hygiene, Actionlint, Yamllint, Hadolint, Unit, Integration, Coverage, Run Bats Tests, Secrets Scan, Dependency Audit and Bandit.
- `make ci` is the full local superset, including the mutation suite. Mutation runs only locally; no GitHub workflow runs it.
- `Coverage` does not re-run the suites: it downloads the coverage data the `Unit`, `Policy` and `Integration` jobs uploaded and runs `make test-coverage` (the 100% gates of each suite stay in those jobs and in the combined gate).
- `make report-quality` mirrors the scheduled quality-report workflow locally.
- `make start` prepares the Docker-backed workspace before CI-style checks or manual Docker sessions.
- `make doctor` provides a quick prerequisite check before developers start
  debugging Docker or Pulumi behavior.

If you add a new CI check, prefer adding a Make target first and making GitHub
Actions call that target.

Privileged AWS validation is the exception: account checks can be GitHub-only
when they validate the deployed environment, but they must use metadata-only
commands such as `aws sts get-caller-identity`, `aws s3api head-bucket`, and
`aws kms describe-key`. Do not read secret payloads, decrypted parameters, or
raw Pulumi stack exports in CI evidence.

## Adding a New Workflow

Use this checklist:

1. add or reuse a Make target
2. keep the workflow on pinned actions
3. define `permissions`
4. add `concurrency`
5. set `timeout-minutes`
6. call `make start` if the job uses the Docker workspace
7. bind privileged jobs to the correct GitHub environment
8. use OIDC with explicit account allow-listing for AWS jobs
9. extend the structural tests and docs in the same PR

## Failure Triage

When a PR check fails:

1. reproduce with the matching local Make target
2. run `make doctor` if the failure looks environment-related
3. inspect the workflow job log only after the local path is understood
4. fix the underlying contract rather than weakening the check

CodeQL, GitHub Dependency Review, artifact attestations, and Scorecard remain
GitHub-native workflows. The repository keeps their definitions under
structural test coverage, but they are not reproduced inside the local Docker
battery.
