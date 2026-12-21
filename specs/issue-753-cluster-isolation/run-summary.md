# run-summary: issue-753-cluster-isolation (S38.5)

Updated: 2026-12-21. Branch `claude/753-cluster-isolation-398295`, based on
`origin/main` at f0fc333.

## Identity and scope

- Task: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/753
  (S38.5, FR-106, FR-29, R57).
- Target: repository templates, scripts, chart and docs only. Validation runs
  through local static checks and disposable CI clusters (k3d, kind). No live
  infrastructure is touched; Argo CD applies `platform/` after the owner merges.

## Decisions (owner standing instruction: recommended option, one-line reason)

| # | Decision | Reason |
| --- | --- | --- |
| 1 | PriorityClasses ship as a static template in the argocd add-on | They exist from the first-boot apply on every cluster; Argo CD itself is classed only in phase 2 (#809) |
| 2 | Values: platform 1000000, prod 0, batch -1000, test -10000; no globalDefault | Prod equals unclassed platform pods, so services never preempt platform components; test is lowest and evicted first |
| 3 | Test and batch use `preemptionPolicy: Never` | Test pods can never preempt prod pods |
| 4 | Test namespaces admit only `vilna-test` (`NotIn` quota) | An unclassed test pod would otherwise outrank classed test pods |
| 5 | Prod namespaces refuse `vilna-platform` and `system-*` classes | A service must not claim platform or system priority |
| 6 | Storage and object-count quota numbers are small defaults | The S4.4 hand-over asks for the keys; S4.9 owns the capacity recheck |
| 7 | `priorityClassName` is optional in the `vilna-service` chart | Additive and non-breaking for consumers; the test quota fails closed when it is missing |
| 8 | Off-peak window 01:00-05:00 UTC, recorded in the docs only | No k6 harness exists yet; the load-test story consumes the window |
| 9 | Implementation by a Sonnet subagent in this worktree, without a Ralph loop or attempt ledger | Same precedent as #422. The devops-sdlc implementer agent refused to start without a ledger reservation, and that refusal was not bypassed |

## Planning

- Gate (Opus, fresh context), round 1: REVISE with three findings, all
  accepted into architecture.md (e2e pods classed, live class assertion in
  place of stand-ins, render check that all Argo CD pods use `vilna-platform`;
  the last one moved to phase 2 after security review F1).

## Implementation

- 97db73e: Sonnet subagent, design D1-D6. Local evidence, run natively with
  `uv run` because Docker compose failed on exhausted address pools on the
  shared host: pytest on the platform and chart tests 874 passed; 100 % line
  and branch coverage of `platform_tree.py` and `platform_tenancy.py`;
  `platform_tree.py check` and `check --helm`; `platform_tenancy.py check
  --helm` (repo and fixture catalog); ruff; ty with the Makefile flags (one
  pre-existing warning in `scripts/deployment_controller.py`).
- ef7f68d: security round 1 fixes (Sonnet subagent), 868 passed, coverage
  100 %.
- Final head: R2-1 stale text and R2-2 dead constant fixed by the coordinator.

## Review rounds

Reviewer: `devops-sdlc:security-reviewer` (Opus), read-only.

| Round | Head | Verdict | Findings | Fixed in |
| --- | --- | --- | --- | --- |
| 1 | 97db73e | FAIL | F1 High: Argo CD upgrade deadlock (PreSync `redis-secret-init` hook names `vilna-platform` before the Sync-phase class exists); F2 Medium: prod priority deny-list; F3-F5 Low | ef7f68d: Argo CD priority moved to phase 2; TN010 deny-list completeness; PT013 rendered class set; docs |
| 2 | ef7f68d | PASS | R2-1 Low stale text; R2-2 Low dead constant | next commit |

Phase 2 (follow-up PR, after this PR is merged and synced on every cluster):
Argo CD `global.priorityClassName: vilna-platform`, PT009 pin, PT013 pod
template check (needs a render fixture with Argo CD workloads) and the e2e
live priority assertion. A reviewed patch is in the session notes folder
(`s38-5-argocd-priority-phase2.patch`).

## Final review gate

Reviewers: `devops-sdlc:fr-nfr-reviewer` (Opus, read-only) and the
`code-review` skill at high effort (coordinator, Opus).

| Iteration | Head | fr-nfr-reviewer | code-review (high) | Findings fixed in |
| --- | --- | --- | --- | --- |
| 1 | 408a32f / 44d5ca4 | CONDITIONAL: F1 Medium `vilna-prod` value not pinned; F2 Medium deferrals without tracked owners; F3-F6 Low (AC3 caveat, PT008 test name, stale rationale, FR-106 single-instance clause) | 1 important, judged no change needed (no service Application deploys to a test namespace before S8.1); 3 nits: 2 fixed in 44d5ca4, 1 skipped (T13 pod cleanup on the disposable cluster) | F1 exact values pinned in PT013; F2 phase 2 = #809, k6 window run = S9.9 #476; F3-F6 docs and test rename (next commit) |
| 2 | 85f56cd / 4e2ace6 | PASS (static; runtime rows pending current-head CI). 2 Low: S9.9 not amended for the k6 window hand-over; PT013 docs omit the value pin | PASS, 0 findings (delta 44d5ca4..4e2ace6: exact value pin and its tests, test rename, docs) | both Lows fixed in the next commit (epics.md S9.9 and S38.5 amendments, PT013 docs) |
| 3 | CI fix after 3fbc24e | not rerun: no requirement, test-intent or design change (refactor, type narrowing, pin digest, Makefile contract count) | PASS, 0 findings (coordinator, high, on the CI-fix delta: `priority_problems` split into two helpers with the same checks; `values or {}` narrowing; argocd chart digest from `platform_versions.py digest`; contract test counts the new PT013 `--helm` step) | - |

CI: `Infrastructure Promotion Scope` fails with startup_failure on every open PR tonight (#751, #752, #707 too). It is not caused by this change and is not a required check.

## CI fixes (head 3fbc24e: 46 pass, 6 fail)

- Ty: `_check_priority_deny` iterated an Optional dict (narrowed with `or {}`).
- Maintainability: xenon rank C on `priority_problems` (split into
  `_priority_value_problems` and `_priority_doc_problems`; same checks).
- Validate pins, Unit, Coverage: PV008, the argocd chart tree digest changed
  with the new `templates/priorityclasses.yaml`; `platform/versions.yaml`
  digest updated from `platform_versions.py digest` (version unchanged).
- Unit, Coverage: the Makefile contract test counted three compose runs in
  `test-platform-tenancy`; it now expects the fourth (PT013 `--helm`) and
  asserts that step.
- Local Battery: the same Ty failure.
- Local evidence: 1643 platform tests passed, 100 % line and branch on
  `platform_tree.py`, `platform_tenancy.py` and `platform_versions.py`;
  xenon and ty clean except the pre-existing `deployment_controller.py`
  warning.

## CodeRabbit review (head 5fb7506, CHANGES_REQUESTED)

- Merged `origin/main` (clean).
- Thread docs/vilna-service-chart.md: admission is one-way (prod admits
  `vilna-test`); docs now say so.
- Thread scripts/platform_tree.py `_render_findings`: a missing or malformed
  class file raised after PT010; the render check now skips and keeps PT010
  (new parametrized CLI test).
- Thread architecture.md: `Delete=false` does not stop sync pruning; the four
  classes now carry `Prune=false,Delete=false` and PT013 pins it. The argocd
  chart digest in `platform/versions.yaml` was refreshed.
- Architecture finding (class visible before tenant quotas): no service
  Application deploys into a tenant namespace before S8.1, so no tenant pod
  can use the window; docs/platform-tenancy.md records the sync order for
  later class additions.
- Local: 1645 platform tests passed, 100 % line and branch on
  `platform_tree.py`, `platform_tenancy.py` and `platform_versions.py`; ty and
  xenon clean (pre-existing `deployment_controller.py` warning).

## Local final gate (owner rule 2026-12-21: local reviewers only, no CodeRabbit)

| Loop | Head | fr-nfr-reviewer (Opus) | Code review (high) | Action |
|---|---|---|---|---|
| 1 | 4459053 | PASS (static), 3 Low: R1 annotation text, ambiguous "only the Namespaces" bullet, stale "S38.5 owns sizes" bullet | 0 important, 2 nits (same R1 text and stale bullet) | All docs-only; fixed in the next commit |
| final | this commit (main #804 and #815 merged in) | PASS carries forward: `git diff origin/main...HEAD` has the same 39 files as at 4459053 plus the loop-1 docs fixes; the merged main files (R2 backup inventory, cluster firewall) do not overlap this change | PASS carries forward, same reason | CI on 025ee1d was fully green; CI on d1eafe4 was cancelled by the owner for a runner freeze. CI on this head is the final CI evidence, reported on the PR. This row is pushed with the merge so the runners do only one CI run. |
