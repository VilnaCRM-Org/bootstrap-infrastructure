# #257 run summary

## Implementation

- Workflows: `pulumi-mutation.yml`, `pulumi-integration.yml`,
  `pulumi-local.yml`, `platform-ci.yml`, `k8s-edge-spike.yml` (draft guard and
  `ready_for_review` type; see `decisions.md` D2-D5).
- Tests: `tests/unit/test_ci_changes.py` (new deferral and fast-check
  contracts), `tests/unit/test_platform_workflow_contracts.py` (platform-ci
  trigger and cluster `if`).
- Docs: `docs/ci-architecture.md` "Draft PRs" section.
- Makefile unchanged, so `make ci-pr` parity is unchanged (D10).

## Pre-PR audits (local, Opus, fresh context)

| Round | Verdict | Finding | Action |
|---|---|---|---|
| 1 | REFUTED | P1: a skipped required job passes protection after `gh pr ready` until the real job is created (12 min measured on run 50829786639); P3: draft/ready cancel race can leave `skipped` on a ready head | Required heavy jobs now fail on drafts via a stub step instead of skipping (decisions D3) |
| 2 | REFUTED (workflow safety held in every probed scenario) | P2: draft-until-green finishing flow cannot reach all-green on a draft; P3: re-running a draft-event stub fails again; P4: Well-Architected rollup sees draft stubs | Kept fail-closed design; documented the ready-then-final-gate order and the re-run behaviour in `docs/ci-architecture.md`; flagged the process change in the owner note. P4 matches existing path-filter skips, no change. |

## Local validation

- Workflow contract tests, worktree root, exit 0: `UV_PROJECT_ENVIRONMENT=$HOME/.venvs/bootstrap-infrastructure uv run pytest -q -p no:cacheprovider --no-cov tests/unit/test_ci_changes.py tests/unit/test_platform_workflow_contracts.py tests/pulumi/test_edge_spike_workflow.py tests/pulumi/test_delivery_contracts.py tests/pulumi/test_project_structure.py tests/pulumi/test_ci_guardrails.py tests/pulumi/test_quality_contracts.py tests/unit/test_service_publish_workflow_contracts.py tests/unit/test_workflow_dispatch_inventory.py tests/unit/test_protection_metadata_regressions.py`: 579 passed.
- Full suites on the final tree: `tests/unit` 9,790 passed, 3 skipped; `tests/pulumi` 271 passed (single worker).
- `actionlint` and `yamllint -s` on the five workflows: clean.
- `ruff check` and `ruff format --check` on the edited tests: clean.

## Live draft evidence (PR #822, head 97bd98c, event `opened`, draft)

- Mutation run 50856705462: `Detect changes` skipped, `Mutation` failure in 3 s at the stub.
- Integration run 50856705314: `Integration` failure in 2 s at the stub.
- Local Battery run 50856707769: `Local Battery` failure in 3 s at the stub.
- Edge Spike run 50856705313 and Platform CI run 50856705143: the deferred jobs were skipped.
- Immediately after `gh pr ready 822`, the three checks still showed failure,
  and the merge state was BLOCKED until the ready run reported.

## Review gate log

| Loop | Head | fr-nfr-reviewer | code review (high) | Notes |
|---|---|---|---|---|
| 1 | 97bd98c | FAIL (5: D8 cited a removed consumer; queue time not quantified; 2-day sample labelled as 7 days; FR3 not traced; tree changed mid-review) | 5 nits (misleading platform-ci comment; `always()` upload after the stub; fast-check list incomplete; assert lacks name; platform re-run cost not counted) | All fixed in the next head: decisions D8/D11, queue estimate, sample labels; workflow comment, upload guard, derived fast-check list |
| 2 | b35be42 | PASS, new_findings=0 (advisory: add ready-path run IDs; D8 call-path wording) | PASS, no findings | Gate passed |

## Security review

| Head | Reviewer | Verdict | Date |
|---|---|---|---|
| b35be427c30afb948c46471673dbb18edb88b1f0 | devops-sdlc:security-reviewer (fresh context) | PASS | 2026-12-21 |

- Required-check bypass: none. On a non-draft head, a passing Mutation,
  Integration or Local Battery check can only come from the real suite on that
  SHA; drafts always report failure. Checked: ready without push,
  ready-draft-ready, a draft run landing after the ready run, reopen, re-runs,
  fork PRs, and a PR editing its own workflow (pre-existing, not widened).
- Trust boundary: unchanged (`contents: read`, no `pull_request_target` or
  `workflow_run`, no secrets, OIDC or environments, no expressions in new
  `run:` blocks).
- Admission and deploy gates (`reviewed_source_admission.py`,
  `pulumi_command_preflight.py`, `deployment_promotion_scope.py`,
  `contabo-pr-commands.yml`, `governance-promotion.yml`): unaffected.
- INFO, accepted: a draft-event stub that lands last on a SHA keeps the check
  red until ready, re-run or push. It fails closed; documented in
  `docs/ci-architecture.md`.

The commit after b35be42 only adds this log (`specs/257-ci-runner-load/run-summary.md`).
