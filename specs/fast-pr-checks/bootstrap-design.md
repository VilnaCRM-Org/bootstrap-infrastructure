# Story S4, bootstrap-infrastructure: design (issue #951)

## Measured before

Pull request #902, head `adcf5611`, every change group on: **42 jobs, 99.6 machine minutes**.
The largest parts are Unit (15.0), Argo CD e2e kind (11.4) and k3d (11.3), Platform tree
checks (8.6), and Platform CI on k3d (7.5) and on kind (4.1). Messaging drills (16.2) exist only on
that branch and are out of scope. 22 PR Checks jobs take about 1 minute each; most of that is
setup (checkout, image restore, `make start`), not the check.

The active rule is the `main` ruleset (id 13906584). It is strict and has 19 required names:

Ruff, Ty, Maintainability, Architecture, Structural, Dependency Hygiene, Coverage, Local Battery,
Run Bats Tests, Secrets Scan, Dependency Audit, Bandit, Dependency Review, Actionlint, Yamllint,
Hadolint, Policy, CodeQL (python), CodeQL (actions).

## Decisions

D1. **Joined jobs in `pr-checks.yml`.** Checks of the same tool chain share one job, with one step per
check. Every check step after setup has `if: ${{ !cancelled() && steps.start.outcome == 'success' &&
<its change group> }}`, so all checks run and each failing one is visible. The cached image restore
stays directly before `make start`.

| New job (name) | Checks, one step each | Replaces required names |
| --- | --- | --- |
| `python_tests` (Unit, policy and coverage) | unit suite, policy suite, combined coverage | Policy, Coverage (Unit was not required) |
| `python_static` (Python static checks) | structural with the dispatch-guard check, ruff, ty, maintainability, architecture, dependency hygiene | Structural, Ruff, Ty, Maintainability, Architecture, Dependency Hygiene |
| `security` (Security scans) | gitleaks (always), dependency audit, bandit (python group) | Secrets Scan, Dependency Audit, Bandit |
| `file_lint` (Workflow and file lint) | actionlint and yamllint (yaml group), hadolint (docker group) | Actionlint, Yamllint, Hadolint |
| `platform` (Platform checks) | platform tree checks, validate pins and render diff | not required |

Unchanged: `changes`, `bats_tests` (Run Bats Tests, about 1 minute), `lint-and-test` (builds the
`charts` image), `comment` (now needs `platform`), `dependency_review`. `dev_image` moves to `dev-image-cache.yml`
(push to `main` only), and `pr-checks.yml` has no `push` trigger (FR7).

D2. **Coverage does not queue a second time.** The combined coverage runs as a step in the same job
after the unit and policy suites. It uses the coverage data that the two suites just wrote, so no
second job and no artifact download are needed. The threshold and the make target do not change.

D3. **The security job runs on every pull request, drafts included.** It needs `changes` only for the
group of its python steps and runs with `if: ${{ !cancelled() }}`. Gitleaks always runs.

D4. **Cancel only replaced pull request runs.** `pr-checks.yml`, `pr-heavy.yml` and `platform-ci.yml` use
`cancel-in-progress: ${{ github.event_name == 'pull_request' }}`. `codeql.yml` and `service-publish-selftest.yml` use
the same rule and key a push by its commit. Runs on `main` are never cancelled, and the nightly workflow
cancels nothing.

D5. **kind moves to the nightly run at 00:50 UTC (04:50 Tbilisi), in its own workflow file.**
- `pr-heavy.yml`: a ready pull request runs `Argo CD e2e (k3d)` only. It has no `push` trigger: nothing
  reads that result, and the pull request has just proven k3d.
- `platform-ci.yml`: a ready pull request installs on `k3d` and `k3d-unenforced`.
- `nightly-clusters.yml` ("Nightly Clusters"): `schedule` (`50 0 * * *`) and `workflow_dispatch`, with the
  dispatch guard. It runs the Argo CD e2e, the client bundle and the install on `kind`. It never cancels
  and has no required job name. A contract test keeps its steps equal to the pull request jobs.
- Its `nightly_gate` job (`actions: read`) lets the scheduled run go on only when `main` changed since the
  last green scheduled run of the same workflow. A manual run always goes on.

Decision (2026-12-26): the nightly triggers are not added to `pr-heavy.yml` and `platform-ci.yml`. A
manual dispatch of `pr-heavy.yml` on a pull request branch, or a failed dispatch guard, would leave a
skipped `Local Battery` check run on the pull request head, and a skipped required check counts as
passed. So no workflow that holds a required job has `workflow_dispatch`, and none has a `schedule` that
would skip it (`codeql.yml` keeps its weekly schedule, on which its required jobs run).

D6. **Failure issue closes after a green run (FR8).** `nightly-failure-alert.yml` also watches `Nightly
Clusters`. A `resolve` job closes the open issue of the same title, opened by this bot, with a link to the
green run, when a scheduled run of `Edge Spike (k3d)`, `Canary E2E (k3d)`, `R2 Backup Inventory` or
`Nightly Clusters` succeeds. A green `Release PR` or `Promote` run starts no job (about 570 runs a day).

FR7: nothing reads the `PR Checks` results on `main` (no release, deployment or script), so it runs on
pull requests only. A push to `main` runs `dev-image-cache.yml` ("Main Push"): it primes the dev image
cache, which pull requests read, and runs Gitleaks on every commit of the push, so that a direct push by the
ruleset bypass actor is still scanned. Two other workflows keep their push trigger, each for a reader:
CodeQL, because code scanning compares every pull request with the latest analysis of `main`, and
`service-publish-selftest.yml`, because only a push to `main` signs keylessly with the `refs/heads/main`
identity that a real service publish uses; a pull request signs with its merge ref. FR9: Dependabot opens one grouped pull request per ecosystem and week.

D7. **Kept as they are:** the draft behaviour from issue #257 (draft stubs first in the required heavy
jobs, `Detect changes` fail-open), bats on pull requests, mutation local only, CodeQL,
`service-publish-selftest.yml` (its jobs hold `packages: write` and `id-token: write`), every threshold and
test.

## Required checks after the change

Keep: Local Battery, Run Bats Tests, Dependency Review, CodeQL (python), CodeQL (actions).
Remove (14): Ruff, Ty, Maintainability, Architecture, Structural, Dependency Hygiene, Coverage, Policy,
Secrets Scan, Dependency Audit, Bandit, Actionlint, Yamllint, Hadolint.
Add (4): Unit, policy and coverage; Python static checks; Security scans; Workflow and file lint.

Every old required security check maps to a required job: Secrets Scan, Dependency Audit and Bandit to
Security scans; Actionlint (workflow audit) to Workflow and file lint; Dependency Review and both CodeQL
names stay.

## Expected after

A ready pull request that touches `.github/**` (all groups): PR Checks 10, PR Heavy Suites 3, CodeQL 2,
Service Publish Self-test 6, Platform CI 3 (only when its paths change) = 24. kind leaves the pull request
(about 15.5 minutes), and about 12 setup overheads of about 0.5 minute leave with the joined jobs.

Open for the owner: a pin bump in `platform/versions.yaml` also starts Messaging drills (2), the library
chart publish test (1) and the service publish library test (1), so 28 jobs, above the 25 of NFR3. Those
workflows are not changed here.
