# CI Architecture

This repository keeps CI intentionally close to the local developer workflow.
Docker-backed pull request checks use the same Docker workspace and the same
`make` entrypoints that developers use locally.

## Design Principles

- local/CI parity over bespoke workflow-only commands
- short feedback loops for structural and unit checks
- slow suites kept out of pull requests: mutation testing runs only locally (`make ci`), the k3d Edge Spike and the measured canary run nightly
- safe defaults: least privilege, cancellable duplicates, bounded run time
- few jobs per pull request: the organization shares 20 concurrent jobs, so short checks share a job and `kind` runs at night

## Workflow Matrix

| Workflow | Primary command | Purpose |
| --- | --- | --- |
| `pr-checks.yml` | The targets of [Joined jobs](#joined-jobs), `make test-cli`, `make test-library-chart` | The fast per-push jobs (unit, policy and coverage, Python static checks, security scans, file lint, Bats, platform checks) behind one shared `Detect changes` job. Pull requests only |
| `dev-image-cache.yml` | `make build`, `make test-secrets` | On a push to `main`, primes the dev image cache ([Dev image cache](#dev-image-cache)) and scans every commit of the push with Gitleaks |
| `pr-heavy.yml` | `make ci-guardrails`, `make test-platform-cluster` | Local Battery (the offline run of the pre-apply guard) and the Argo CD e2e, with the draft semantics below; also runs on `ready_for_review`. On a pull request the e2e runs on k3d, and only when a path it tests changes (`cluster` group of `scripts/ci_changes.py`); `nightly-clusters.yml` runs it on kind |
| `platform-ci.yml` | `scripts/platform_bundle.py`, `scripts/platform_portability.py` | Installs the client bundle on throwaway clusters ([client install](client-install.md)): k3d and k3d without network policy, on pull requests |
| `nightly-clusters.yml` | `make test-platform-cluster`, `scripts/platform_bundle.py`, `scripts/platform_portability.py`, `tests/e2e/local_cluster_e2e.py` | Nightly Clusters: the Argo CD e2e and the client install on kind, and every scenario of the [local cluster](local-cluster.md), see [Nightly runs](#nightly-runs) |
| `k8s-edge-spike.yml` | `make test-edge-spike` | Edge Spike (k3d), nightly and by `workflow_dispatch` only |
| `canary-e2e.yml` | `make test-platform-cluster CLUSTER=canary` | Canary E2E (k3d), about an hour, nightly and by `workflow_dispatch` only. Run it by hand on the branch before a merge that changes the analysis, the Rollout templates or the load (see [Canary run](platform-tree.md#canary-run)) |
| `local-cluster.yml` | `tests/e2e/local_cluster_e2e.py` | Informational: starts the [local cluster](local-cluster.md) on a clean runner; only when one of its own files changes, also on drafts. `nightly-clusters.yml` runs the other scenarios |
| `service-install.yml` | `scripts/platform_local.py install` | Reusable: installs the chart of a service pull request into a throwaway k3d cluster ([Service pull requests](local-cluster.md#service-pull-requests)) |
| `nightly-failure-alert.yml` | `gh issue` | Opens or updates one issue when a scheduled `Edge Spike (k3d)`, `Canary E2E (k3d)`, `R2 Backup Inventory`, `Platform Registers`, `Nightly Clusters`, `Cross-service E2E`, `Deploy Status`, `Runner Minutes`, `Experiments Registry` or `Shadow Token Rotation` run fails, times out or is cancelled, or when an automatic `Release PR` or `Promote` run fails or times out. A later green run of the same title closes the issue |
| `codeql.yml` | GitHub-native | Scans Python code and workflow code with CodeQL |
| `nightly-quality.yml` | `make report-quality` | Publishes maintainability, dead-code, docstring, and SBOM reports |
| `runner-minutes.yml` | `scripts/runner_minutes.py` | Once a month: the [minutes of the GitHub runners](#runner-minutes) as information. Off by default |
| `qa-finding.yml` | `scripts/qa_finding.py` | Turns a finding of a QA run into one issue (see [QA hooks](qa-hooks.md)). Off by default |
| `flag-kill.yml` | `scripts/flag_kill.py`, `scripts/flag_kill_pr.py` | Kills one experiment of a service with a pull request (see [Experiments](experiments.md#kill-an-experiment)). Off by default |
| `shadow-token-rotation.yml` | `scripts/shadow_token_rotation.py` | Rotates one token of the [shadow canary](shadow-canary.md#rotate-with-the-workflow) after an approval, and fails daily when one is older than 30 days. Off by default |
| `sealing-key-recovery.yml` | `scripts/custody.py` | Encrypts the sealing keys to the owner after a [lost passphrase](cluster-secrets.md#the-passphrase-is-lost). By hand, with an approval for each environment; removed after its one use |
| `experiments-registry.yml` | `scripts/experiments_registry.py` | Publishes the [list of all experiments](experiments.md#the-registry) every 30 minutes and after a kill. Off by default |
| `flags-lint.yml` | `scripts/flags_lint.py` | Reusable: a service calls it to check its [flag files](experiments.md#the-check-in-a-service) |
| `deployed-verify.yml` | `scripts/deployed_verify.py` | Reusable: runs the suites of a service against its [deployed site](test-gates.md#suites-against-the-deployed-site-s373-s362-s365) |
| `deploy-status.yml` | `scripts/deploy_status.py` | Writes the [statuses](test-gates.md#commit-statuses) of a released commit once an hour. Off by default |
| `cross-service-e2e.yml` | `scripts/cross_service_e2e.py` | The [suite across the services](test-gates.md#cross-service-suite-s363) in test. Off by default |
| `arm64-images.yml` | `scripts/arm64_images.py` | Starts the base images on arm64, only when their fixtures change |
| `messaging-e2e.yml` | `make test-platform-messaging` | Messaging drills (k3d), the drills of [Kafka](kafka.md#drills) and Valkey, about half an hour. Runs on pull requests that change the two add-ons and by `workflow_dispatch`. Not a required check |
| `prune-e2e.yml` | `scripts/platform_prune_e2e.py` | Prune drill (k3d): Argo CD keeps the stateful objects of the add-ons ([Prune drill](platform-guardrails.md#prune-drill)). Runs on pull requests that change an add-on and by `workflow_dispatch`. Not a required check |
| `databases-e2e.yml` | `make test-platform-databases` | Database drills (k3d), the [drills](databases.md#drills) of the logins and the Pooler, a few minutes. Runs on pull requests that change the add-ons databases or sealed-secrets and by `workflow_dispatch`. Not a required check |
| `scorecard.yml` | OpenSSF Scorecard | Runs the scheduled Scorecard repository-health check (dispatch-guarded) |
| `service-publish.yml`, `service-ci.yml`, `service-rules.yml`, `release-pr.yml`, `promote.yml`, `service-rollback.yml` | the scripts that each names | The release of a service ([Service release](service-release.md), [Service publish](service-publish.md)) |
| `dispatch-guard.yml` | reusable guard | Rejects `workflow_dispatch` from actors outside the allowlist (see `dispatch-guards.md`) |

The workflows for servers, clusters and releases are not in this table. Start with
[Contabo provider](contabo-provider.md), [Service release](service-release.md), [Test gates](test-gates.md) and
[GitHub Actions secrets](github-actions-secrets.md).

### Required checks

The ruleset of `main` requires these check names. It is the only guard of the list, so
an administrator changes the ruleset and this list together. A test compares the list
with the job names of the workflows.

- `CodeQL (actions)`
- `CodeQL (python)`
- `Dependency Review`
- `Local Battery`
- `Python static checks`
- `Run Bats Tests`
- `Security scans`
- `Unit, policy and coverage`
- `Workflow and file lint`

### Joined jobs

Short checks of the same tool chain share one job (issue #951), with one step per
check. Each check step runs when `make start` succeeded and its change group is on,
also after an earlier check failed, so one run shows every failure.

| Job | Steps |
| --- | --- |
| `Unit, policy and coverage` | `make test-unit`, `make test-policy`, `make test-coverage` |
| `Python static checks` | `make test-pulumi`, `make test-dispatch-guards`, `make test-ruff`, `make test-ty`, `make test-maintainability`, `make test-architecture`, `make test-dependency-hygiene` |
| `Security scans` | `make test-secrets` (always), `make test-deps-security`, `make test-bandit` |
| `Workflow and file lint` | `make test-actionlint`, `make test-yaml`, `make test-dockerfile` |
| `Platform checks` (not required) | `make test-platform-tree`, `make test-platform-tenancy`, `make test-platform-versions`, `make test-platform-guardrails`, `make test-platform-upkeep` |
| `Lint and test library chart` (not required) | `make test-library-chart`; for a change of `components/`, on the host: `make test-github-verify`, `make test-ab-analysis` |

`Cost delta and controls` (not required) runs beside them without Docker: the [cost delta and the
registers](platform-guardrails.md#cost-delta) need only the standard library.

## Shared Controls

### Prepared Docker Context

Docker-backed CI workflows call `make start` before running checks. GitHub-native
jobs such as CodeQL, Dependency Review, and Scorecard do not invoke it because
they do not run inside the repository Docker workspace. For the Docker-backed
jobs, `make start` standardizes the expected local state:

- materializes `.env` from `.env.empty` when needed
- enforces owner-only permissions on `.env`
- prepares the `.pulumi-backend` directory used by local-backend test flows
- starts the Compose service so later `make` targets share the same prepared workspace

Centralizing the setup keeps workflows consistent and reduces drift between
checks.

### Concurrency

Every pull-request-oriented validation workflow uses a concurrency group based on
the workflow name and PR number, or the commit SHA outside a pull request. That prevents multiple stale runs from
contending on the same branch after rapid pushes. `pr-checks.yml`, `pr-heavy.yml`
and `platform-ci.yml` cancel only a replaced pull request run, as do `codeql.yml` and
`service-publish-selftest.yml`; a run on `main` has its own group per commit and is
never cancelled or replaced, and `nightly-clusters.yml` cancels nothing.

### Timeouts

Every CI job declares `timeout-minutes`. Fast suites fail fast; slower suites
such as mutation testing and the full local battery are allowed more time but
still remain bounded.

### Runner minutes

`runner-minutes.yml` lists the minutes of the GitHub-hosted runners for each repository and workflow in the summary of its run. The minutes cost $0 on
public repositories (decision of the owner, 2026-12-12). So there is no cap, and the report stops no run.

- The minutes are an estimate: the number of runs, times the mean of up to 3 of the newest 100 runs.
- A repository without data is `unmeasured`, never zero.
- A repository that is not public any more gets an issue here, because its minutes are not free. A renamed or deleted one looks the same.
- The list of repositories is in `scripts/runner_minutes.py`.
- `python3 scripts/runner_minutes.py --section` prints the same as a section for the cost report of
  S36.39 (`make report-evidence`), which does not use it yet. It is
  no line of the ledger.

It is off until the repository variable `RUNNER_MINUTES_ENABLED` is `true`. A maintainer can start it by hand for another month.

### Minimal Permissions

Validation workflows use `contents: read`. `pr-checks.yml` and `pr-heavy.yml`
also hold read-only `actions: read` so the dev image restore can list the pull
request cache scope (see "Dev image cache"). The `Nightly gate` job holds only
`actions: read`, to read the last green scheduled run. Release and synchronization workflows
ask for broader access only where automation actually needs to write tags,
releases, or pull requests.

Only the jobs that sign or publish an artifact ask for `id-token: write`.

### Workflow layout and shared `Detect changes`

Required checks are bare job names, so jobs can move between workflow files
without renaming a check. Reusable workflows are not used for this because
they rename checks to `caller / job`. The per-push pull request jobs are
grouped by trigger profile:

- `pr-checks.yml` ("PR Checks"): `pull_request` with the default types. One
  `Detect changes` job gates the fast jobs. It does not run on a push to `main`:
  no release, deployment or script reads its result there, and the ruleset makes
  the pull request prove the merged tree first.
- `pr-heavy.yml` ("PR Heavy Suites"): adds `ready_for_review`, so the heavy
  suites run on the same head when a draft is marked ready. It has its own
  `Detect changes` job, skipped on drafts. The fast jobs stay out of it so
  `ready_for_review` does not re-run them. It has no `push` trigger: a push to
  `main` would only repeat what the pull request has just proven.
- `service-publish-selftest.yml` stays separate because its jobs hold
  `packages: write` and `id-token: write`. `codeql.yml` has no
  `Detect changes` job. `k8s-edge-spike.yml` uses workflow-level `paths` and
  is informational. `library-chart-publish.yml` runs only on a `main` push of
  `charts/vilna-service/**`, holds `packages: write` and `id-token: write` in a
  protected environment and fails closed without the cosign key
  ([docs/vilna-service-chart.md](vilna-service-chart.md)).
  `library-chart-publish-test.yml` runs the same helper for real on pull
  requests against a throwaway registry with no secrets and `contents: read`.
  `platform-ci.yml` installs the client bundle on throwaway k3d clusters for a
  pull request (with `paths`), with no secrets; it skips drafts
  ([docs/client-install.md](client-install.md)).
- The `contabo-*.yml` deploy workflows use none of these workflows, jobs,
  the dev-image action or its cache.

Each of the three workflows that gate jobs has one `Detect changes` job. A new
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
- Only the `dev_image` job of `dev-image-cache.yml` writes (`prime` mode). It runs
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
  no pull request job needs it; `Main secrets scan` waits for it but runs
  whatever its result is.

### Change-based job skipping

Heavy pull request jobs skip themselves when none of the files they read
changed. Each gated workflow starts with a `Detect changes` job that runs the
stdlib-only `scripts/ci_changes.py` on `git diff base...head` and exposes
boolean groups (`python`, `platform`, `bats`, `docker`, `yaml`,
`service_publish`, and in `pr-heavy.yml` also `cluster`). Heavy jobs declare `needs: changes` plus the condition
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
- Only `pull_request` events may skip. A `push`, `merge_group`,
  `schedule`, `workflow_dispatch`, a missing base or head SHA and any failed or
  empty diff enable every group.
- A change under `.github/`, `Makefile`, `docker-compose*.yml`, `Dockerfile*`,
  `pyproject.toml`, `uv.lock` or `scripts/ci_changes.py` enables every group.
- The Gitleaks step of `Security scans`, `Dependency Review` and the CodeQL jobs never skip.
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
- The informational `Argo CD e2e (k3d)` job is not a required check, so drafts
  skip it with `!github.event.pull_request.draft` in its `if:`.
- On a draft PR, CI is "green" when every check passes except that
  stub. A PR-finishing flow therefore runs to fast-check green on the draft,
  marks the PR ready, and then waits for the full required set on the same
  head before its final review gate.
- "Re-run jobs" replays the original event, so re-running a stub that ran for
  a draft event fails again. To clear it, mark the PR ready (or toggle draft
  and ready) or push a new commit. Fast checks (unit, policy and coverage, Python static
  checks, security scans, file lint, CodeQL, Bats, platform checks) still run on
  every push of the pull request.

### Nightly runs

`nightly-clusters.yml` ("Nightly Clusters") runs at 00:50 UTC (04:50 in Tbilisi) on
`main` (issue #951): the Argo CD e2e, the client bundle and the install, all on
`kind`, and the four scenarios of the [local cluster](local-cluster.md) on k3d. Its `Nightly gate` job lets a scheduled run go on only when `main`
changed since the last green scheduled run of this workflow; a failed API call lets
it go on. A run by hand (`gh workflow run nightly-clusters.yml`) always goes on, and
is limited to the [dispatch allowlist](dispatch-guards.md). These faults are
therefore found the next morning, through the issue of `nightly-failure-alert.yml`,
not before a merge.

The nightly jobs repeat the steps of the jobs of `pr-heavy.yml`,
`platform-ci.yml` and `local-cluster.yml`; a contract test fails when they differ, so change both.

The nightly run is a separate file on purpose. A `schedule` or `workflow_dispatch`
trigger must never report a required job as skipped, because GitHub counts a skipped
required check as passed. So `pr-checks.yml` and `pr-heavy.yml` have neither trigger,
and `codeql.yml` has a schedule only, on which its required jobs run.

## Local Parity

The repository intentionally avoids workflow-only logic for the core validation
battery.

- `make test` is the fast inner-loop command for the prerequisite sanity check, structural tests, policy, quality, repo hygiene, unit, coverage, and CLI checks.
- `make ci-pr` runs the whole non-mutation pull-request battery locally in one go. GitHub runs the same targets as steps of the [joined jobs](#joined-jobs) and in `Run Bats Tests`; `Local Battery` runs only `make ci-guardrails`, because every other target of `make ci-pr` runs there.
- `make ci` is the full local superset, including the mutation suite. Mutation runs only locally; no GitHub workflow runs it.
- The combined coverage does not re-run the suites: `make test-coverage` reads the data that the unit and policy steps of the same job wrote (the 100% gates of each suite stay in those steps and in the combined gate).
- `make report-quality` mirrors the scheduled quality-report workflow locally.
- `make start` prepares the Docker-backed workspace before CI-style checks or manual Docker sessions.
- `make doctor` provides a quick prerequisite check before developers start
  debugging Docker or Pulumi behavior.

If you add a new CI check, prefer adding a Make target first and making GitHub
Actions call that target.

## Adding a New Workflow

Use this checklist:

1. add or reuse a Make target
2. keep the workflow on pinned actions
3. define `permissions`
4. add `concurrency`
5. set `timeout-minutes`
6. call `make start` if the job uses the Docker workspace
7. bind privileged jobs to the correct GitHub environment
8. extend the structural tests and docs in the same PR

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
