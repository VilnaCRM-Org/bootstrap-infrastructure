# #257 Reduce hosted-runner load from PR CI

Planning output directory for issue #257. Scope: scheduling of the PR
workflows only. The self-hosted deploy runner is out of scope.

## Measurement (2026-12-14 .. 2026-12-21, all 6,237 workflow runs)

Run counts and workflow totals cover the full 7 days. Per-push job counts,
runner-minutes and the per-job table come from a 2-day sample (40 random PR
head SHAs from 2026-12-20/21, the busiest days: 5,069 of the 6,237 runs).

Data: `gh api repos/VilnaCRM-Org/bootstrap-infrastructure/actions/runs`
queried in 2-hour windows (each window under the 1,000-result search cap),
plus job-level data for a random sample of 40 PR head SHAs from
2026-12-20/21 and for all 311 Contabo deploy runs.

| Metric | Value |
|---|---|
| `pull_request` workflow runs | 4,607 (plus 583 `pull_request_target` startup failures, which use no runner) |
| Distinct PR head SHAs (pushes) | 331 |
| Workflow runs per push | 15.7 |
| Runner jobs per push (2-day sample) | mean 37, median 34, max 49 |
| Runner-minutes per push (2-day sample) | 73.5 |
| PR pushes made while the PR was a draft | 154 of 320 (48 %, 38 PRs) |
| `ready_for_review` events | 26 |
| Contabo deploy job queue (per job) | median 0.4 min, p90 5.9 min, max 23.4 min |
| Contabo Pulumi run queue (sum over its jobs) | median 5.2 min, p90 20.7 min, max 58.0 min |

Runner-minutes per push by job (top entries, 2-day 40-push sample):

| Workflow / job | min per push | median job min | max job min |
|---|---:|---:|---:|
| Pulumi Mutation Tests / Mutation | 7.6 | 8.6 | 11.8 |
| Pulumi Local Test Battery / Local Battery | 6.6 | 7.1 | 11.3 |
| Python Quality Checks / Coverage | 5.5 | 5.4 | 10.8 |
| Pulumi Unit Tests / Unit | 5.0 | 4.9 | 9.5 |
| Platform CI / Argo CD e2e (k3d) | 4.0 | 5.7 | 30.0 |
| Edge Spike (k3d) / Edge Spike | 3.3 | 8.2 | 9.8 |
| Platform CI / Argo CD e2e (kind) | 3.1 | 5.9 | 6.6 |
| Security Scans / 7 jobs (each ~1.1 min) | 11.5 | 1.1-1.4 | 23.6 |
| Pulumi Integration Tests / Integration | 2.0 | 2.0 | 10.8 |
| Pulumi Structural Tests / Structural | 2.0 | 1.7 | 10.8 |
| Python Quality Checks / 6 lint jobs | 9.3 | 1.1-1.3 | 10.8 |

About 60 s of every Docker-backed job is `make start` (image build). Across
about 20 such jobs this is about 20 runner-minutes per push.

Workflow wall-clock totals over the 7 days (run start to completion,
PR events only): Python Quality 3,213 min, Mutation 3,160, Local Battery 2,743,
Security Scans 2,510, Unit 2,352, Platform Versions 1,925, Platform CI 1,772.

## Decisions

D1. **Tracking issue: #257.** It already asks for the same outcome
("reduce avoidable PR workflow fanout ... preserve required checks"). No new
issue is created.

D2. **Defer heavy suites to non-draft PRs.** Draft PRs cannot merge, and 48 %
of pushes happen in draft. The heavy workflows add `ready_for_review` to the
`pull_request` activity types, so marking a PR ready runs them on the same
head SHA. Deferred: Mutation, Integration, Local Battery, Platform CI Argo CD
e2e (k3d, kind), Edge Spike. Rejected alternatives: a label (manual, easy to
forget, and a `labeled` trigger fans out on every label edit); a merge queue
(not enabled, needs a ruleset change, and the owner rule forbids editing
protected configuration to pass a check).

D3. **Required heavy jobs fail on drafts; they never skip.** The first audit
(see run-summary) refuted a plain job-level skip: a skipped required job
reports as passing, and after `gh pr ready` that stale result satisfies
protection until the ready run creates the real job (measured 12 min of
queue on run 50829786639). It also allowed a draft run, created after the
ready run, to cancel it and leave a skipped check on a ready head. So
`Mutation`, `Integration` and `Local Battery` keep their job `if` unchanged
and start with a stub step, `if: github.event.pull_request.draft`, that prints
an error and exits 1. The stub costs one short job (about 15 s) instead of a
5-12 minute suite. Their `Detect changes` job is skipped on drafts; because
`needs.changes.result != 'success'` is then true, the job still runs and the
stub fails it.

D4. **Required checks keep their names and can only pass after a real run.**
No required check is removed or renamed; protection is unchanged. On a draft
the three heavy required checks are `failure`; the ready run replaces them
with the real result. Non-required jobs (Argo CD e2e, Edge Spike) skip on
drafts with `!github.event.pull_request.draft`.

D5. **Same coverage at merge time.** A draft PR cannot be merged, and a
non-draft head can show a passing heavy required check only from a real run
on that SHA. `push` to `main` is unaffected (`github.event.pull_request` is
null there, so the stub step does not run and the draft guard is true).
Trade-off: on drafts those three checks are red by design; "draft CI green"
means every check except these stubs.

D6. **Fast checks stay on every push**: Unit, Structural, Policy, Coverage,
lint/type/architecture jobs, Security Scans, CodeQL, Bats, Platform tree
checks, Platform Versions, library chart, service-publish self-test,
Well-Architected. Coverage stays per-push because moving it out of
`python-quality.yml` would restructure a pinned workflow; adding
`ready_for_review` to `python-quality.yml` would rerun seven lint jobs.

D7. **No change to `governance-promotion.yml`.** It already has a per-PR
concurrency group with `cancel-in-progress: false`; it writes the promotion
commit status, so cancelling it mid-write could leave a stale status. All its
runs in the window ended in `startup_failure` (no runner used), which is
reported as a follow-up, not fixed here.

D8. **No change to `reviewed-source-signal.yml`.** It is a 5-second echo job
on `pull_request_review`. The old `workflow_run` consumer ("Reviewed PR
Preview") was removed; its last run was 2026-12-17, and no workflow uses
`workflow_run` now. The remaining consumer is
`scripts/reviewed_source_admission.py` (`SIGNALS`, line 27-30, read at line
153), reached through `deployment_scopes.py` and
`deployment_worker_recheck.py`. It looks up this workflow's runs, by path and
event, as evidence that a review happened on the exact PR head. A concurrency
group with `cancel-in-progress: true` would cancel that evidence. One with
`false` would drop runs, because GitHub keeps only one pending run per group.
The cost is about 250 five-second jobs a week, which is negligible.
`pulumi/infra/ci_config.py` still lists "Reviewed PR Preview"; that stale
entry is a follow-up, not part of this change.

D9. **Job merging and Docker caching are follow-ups.** Required contexts are
job names, so merging jobs across workflows would rename required checks.
One consolidated workflow could drop about 13 `Detect changes` jobs per push
while keeping the job names, and a GHA build cache for `make start` could save
about 20 runner-minutes per push; both touch about 20 pinned workflows and are
proposed separately.

D10. **`make ci-pr` parity is unchanged.** The Makefile is not edited;
the workflows still call the same targets.

D11. **Path filtering (FR3) uses the existing mechanism.** Every
required-check workflow already gates its jobs at job level through the
`Detect changes` job (`scripts/ci_changes.py`). Docs-only and `pulumi/`-only
diffs already skip unaffected groups, and a skipped job still reports, so
protection never hangs. Workflow-level `paths:` stays only on the
non-required Edge Spike workflow. One deliberate exception: on drafts, the
three required heavy workflows skip `Detect changes` and fail at the stub
even for a docs-only diff. Marking the PR ready restores the normal path skip.

## Changes of 2026-12-22 (owner decisions, PR 875)

These points supersede the parts of D2-D5, D10 and D11 that they contradict:

- **Mutation tests left GitHub CI.** They run only locally (`make test-mutation`,
  `make ci`). `Mutation` is no longer a required check of this repository.
- **Edge Spike runs nightly and on manual start**, not on pull requests. A failed
  scheduled run opens or updates an issue.
- **`Integration` and `Local Battery` are the required checks that stay deferred
  on drafts.** Local Battery runs only the preview guardrails; every other part of
  `make ci-pr` has a required job of its own.
- **Coverage reuses the coverage data** of Unit, Policy and Integration from the
  same run. The 100 % limits are unchanged.

## Expected effect

Per draft push the deferred set removes about 27 runner-minutes (about 36 %
of 73.5; the three failing stubs cost under 1 runner-minute) and about 5.5
jobs (about 15 % of 37). Applied to the measured week (154 draft pushes,
26 `ready_for_review` runs of the deferred workflows, including the
repeated Platform CI `Detect changes` and `Platform tree checks`, about
3 runner-minutes per ready event), PR CI drops from about
23,500 to about 20,000 runner-minutes (-15 %) and from about 11,800 to about
11,250 jobs (-5 %). The deferred jobs are the longest-running ones
(5-12 min), so they hold runner slots longest; while sessions iterate on
drafts, the slot-minutes this repo takes fall by about a third.

Expected deploy queue (estimate, not yet measured): the queue only forms when
org demand exceeds the 20 shared slots, and wait time rises much faster than
linearly near saturation. This change removes about 15 % of this repo's PR
slot-minutes overall. During draft-heavy bursts, like the 7-session burst
behind this issue, it removes about 36 % of them, and those are the longest
jobs (5-12 min), which also gate when a slot frees up. Assuming this repo
drives most of the org's load in such bursts, the Contabo Pulumi run queue
p90 should fall from 20.7 min to roughly 8-14 min. The single-job maximum
should fall from 23.4 min to roughly 10 min, because the longest jobs a
deploy job waits behind are gone on drafts. Re-measure one week after merge
with the same script (`gh api .../actions/runs` in 2-hour windows plus
per-run jobs).
