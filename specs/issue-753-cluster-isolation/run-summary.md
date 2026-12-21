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
| 1 | PriorityClasses ship as a static template in the argocd add-on | Bootstrap applies them in the same apply as Argo CD, so Argo CD can name its own class without a first-boot deadlock |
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
  place of stand-ins, render check that all Argo CD pods use `vilna-platform`).

## Implementation

- Pending (Sonnet subagent running).

## Review rounds

- Pending.

## Final review gate

| Iteration | Head | fr-nfr-reviewer | code-review (high) | Findings fixed in |
| --- | --- | --- | --- | --- |
