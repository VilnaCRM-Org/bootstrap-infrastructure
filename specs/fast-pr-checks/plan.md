# Fast pull request checks: plan

One short BMAD plan (brief, requirements, design, stories, readiness) for all active repositories. One epic, four stories, one
pull request per repository. Owner request of 2026-12-26: fast and efficient changes; bats and mutation tests may leave pull
requests and run at night.

## Brief: what is slow

The organization is on the GitHub Free plan: **20 jobs at the same time for all repositories**. On 2026-12-26 at 17:49
(Tbilisi) 20 jobs ran and 276 waited. On bootstrap-infrastructure#902 a check waited 36 minutes (median) and ran 0.9 minutes.
So the number of jobs and their minutes matter more than the speed of a single test.

One pull request, measured on its commit with the most finished runs (`crm` with its 79 finished mutation shards added):

| Repository | Jobs | Machine minutes | Largest parts, minutes | Jobs under 1 minute |
| --- | ---: | ---: | --- | ---: |
| api-gateway-service | 94 | 793 | mutation 515, bats about 150 | 33 |
| crm | 119 | 581 | mutation 363, load 36, Lighthouse 29, memory 12 | not measured |
| ui-toolkit | 53 | 283 | mutation shards 139, Lighthouse 71, memory 8 | 11 |
| core-service | 56 | 244 | memory soak 97, bats about 30, k6 27 | 14 |
| rust-service-template | 64 | 184 | mutation 83, bats 41 | 37 |
| notification-service | 56 | 121 | bats 55 | 36 |
| bootstrap-infrastructure | 42 | 91 | cluster tests about 42, unit 16 | 22 |
| php-service-template | 20 | 58 | bats 7, mutation 3 | 1 |
| website | 22 | 43 | unit 7, accessibility 6, bats 5 | 11 |
| user-service | 38 | 38 | CodeQL 10 | 29 |
| claude-plugins | 28 | 24 | bats 10 | 25 |

These are single samples. Some runs were not complete, so real numbers are a little higher.

## Requirements

| Id | Requirement |
| --- | --- |
| FR1 | Mutation tests do not run on pull requests or on a push to `main`. They run at night on `main`. In bootstrap-infrastructure they stay local only. |
| FR2 | Bats suites move to the same nightly run. Exception: a suite that needs 2 minutes or less in one job may stay. |
| FR3 | Memory soak, memory leak and load tests longer than smoke move to the nightly run. Smoke tests stay. |
| FR4 | A draft runs only the fast checks (format, lint, types, unit) and the security checks of NFR2. The rest runs when the pull request becomes ready (`ready_for_review`). |
| FR5 | A new push cancels the older run of the same pull request. Runs on `main`, releases and deployments are never cancelled. |
| FR6 | Checks under 1 minute with the same tools share one job, with one step per check so that the failing one is visible. |
| FR7 | A push to `main` does not repeat what the pull request has just proven, unless a release or a deployment reads that result. |
| FR8 | A failed nightly run opens one issue, or updates the open one, with the link to the run. The next green run closes it. |
| FR9 | Dependabot opens one grouped pull request per ecosystem and week. |
| NFR1 | No threshold, baseline, exclusion or test is weakened or deleted. Only the time of the run changes. |
| NFR2 | Security checks (secrets, dependencies, CodeQL, workflow audit, protected configuration, release shape) stay on every pull request, drafts included. |
| NFR3 | A pull request that is ready uses at most 25 jobs, and at least 50 % fewer machine minutes where the table shows more than 100. |
| NFR4 | Nightly runs start between 00:00 and 05:00 Tbilisi time (20:00 to 01:00 UTC), each repository at its own time. They can be started by hand. The moved mutation, bats, memory and load jobs run only when `main` changed since their last green run. Existing scheduled security, CodeQL and clean-build jobs keep their schedule and always run. |

## Design

- Edit the existing workflows. No new framework, no shared workflow, no change of the tests themselves.
- Extend the workflow that a repository already has for scheduled runs (`scheduled.yml`, `mutation-testing-full.yml`,
  `nightly-quality.yml`). Add one `nightly.yml` only where nothing exists.
- **A check that a branch rule requires must not just disappear**, or every pull request stays blocked. A workflow that never starts
  blocks the merge; a skipped *job* counts as passed. Therefore:
  - keep the names of required checks where a job still exists;
  - never replace a removed check by an empty job with the same name;
  - list each removed required check in the pull request, with the command for the owner. Known so far: `bats` in crm and
    claude-plugins, `Infection` in core-service.
- FR4 with required checks: **a required job is never skipped on a draft.** The skipped result would still count as passed for
  some minutes after the pull request becomes ready (issue #257, `docs/ci-architecture.md`). Its first step fails at once when
  `github.event.pull_request.draft` is true, as `Local Battery` in the bootstrap `pr-heavy.yml` does. Only jobs that are not
  required use `if: ${{ !github.event.pull_request.draft }}`. The workflow lists the types `opened`, `synchronize`,
  `reopened` and `ready_for_review`.
- A path filter goes on a job or a step, never on a workflow with a required check.
- Some workflows watch others by name (website `ci-health-alerts.yml`, bootstrap `nightly-failure-alert.yml`). Keep the name or
  change the list.
- A release or publish workflow that waits for a moved check must be changed in the same pull request.
- Keep the mutation score visible: the nightly run compares it with the same threshold as today.

**Accepted cost:** a weak test or a broken script can reach `main` and is found the next morning, not before the merge.

## Epic: pull request checks finish faster

Each story can be done alone and at the same time as the others.

| Story | Repositories | Main changes | Nightly start, UTC |
| --- | --- | --- | --- |
| S1 Rust services | rust-service-template first, then api-gateway-service, notification-service, user-service with the same change | FR1, FR2, FR6 (33 to 37 short jobs become about 4), FR7 | 20:00, 20:30, 22:00, 22:30 |
| S2 Frontends | crm, ui-toolkit, website | FR1, FR2, FR3; Lighthouse only when ready | 23:00, 00:00, 00:40 |
| S3 PHP | core-service, php-service-template | FR1, FR2, FR3 (soak), FR5 (missing in 18 workflows of the template) | 21:30, 21:50 |
| S4 Platform and plugins | bootstrap-infrastructure, claude-plugins | Bootstrap: the cluster tests already have a path filter; a ready pull request runs k3d only, and kind moves to the nightly run. FR6 combines the short jobs. FR5: `cancel-in-progress` only for `pull_request` in `pr-checks.yml` and `pr-heavy.yml`. `Coverage` must not queue a second time after `Unit`. The bats suite stays (1 minute). `nightly-failure-alert.yml` lists workflows by name and never closes an issue: change it for FR8. Plugins: bats at night, FR5, FR6 | 00:50, 21:10 |

**Acceptance of every story**

1. The run of its own pull request, once ready, meets NFR3. The description shows jobs and minutes before and after.
2. The nightly workflow is checked by the workflow linter of the repository. Its first run by hand on `main` after the merge is
   green, or its failure is an issue. Until then this point is open.
3. FR8 is tested, or shown with a forced failure in a run that is not on `main`.
4. The description lists: checks moved, checks kept, required checks to remove
   and to add (old name, new name or "nightly"), and what reads a moved check. Every old required security check maps to a
   required job.
5. No threshold, baseline or test file differs, except tests that describe the workflows themselves.

**Out of scope:** the paid plan with 60 jobs (decision of the owner), own runners, faster test code, other epics.

## Readiness

| Requirement | Story | Proof |
| --- | --- | --- |
| FR1, FR2, FR3 | S1 to S4 | list of checks of the pull request; nightly run |
| FR4, FR5 | S1 to S4 | one draft run, one ready run, one cancelled run |
| FR6, NFR3 | S1 to S4 | table before and after |
| FR7 | S1 to S4 | workflow triggers; what the release reads |
| FR8, NFR4 | S1 to S4 | acceptance points 2 and 3 |
| FR9 | S1 to S4 | `dependabot.yml` |
| NFR1, NFR2 | S1 to S4 | diff in review |

An independent check on 2026-12-26 answered REVISE with six corrections. All six are in this text.

Open for the owner, per repository, directly before its merge: in one rule change, remove the listed old names and add the name
of every combined job that replaces a required check; then merge. Other open pull requests must then update from `main`.
