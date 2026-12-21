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

- Workflow contract tests (10 files): 579 passed.
- Full suites on the final tree: `tests/unit` 9,790 passed, 3 skipped; `tests/pulumi` 271 passed (single worker).
- `actionlint` and `yamllint -s` on the five workflows: clean.
- `ruff check` and `ruff format --check` on the edited tests: clean.

## Review gate log

| Loop | Head | fr-nfr-reviewer | code review (high) | Notes |
|---|---|---|---|---|
