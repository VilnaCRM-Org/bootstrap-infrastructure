# Readiness

Status: READY for implementation (2026-12-21, Asia/Tbilisi).

- Scope: `pulumi/clusters` drift check, test-drift prod block, post-apply
  idempotence gate. Owner decisions: IaC only, never merge, no live change by
  the agent, environment protection untouched.
- Live verification (nightly on R2 state, `/pulumi test up` idempotence) is
  owner-pending: the drift workflow is inert until merged, and only the owner
  applies.
- Conflict check: PR #799 edits `contabo-pulumi.yml` (preview-run and
  preview-check regions) and `contabo_stack.py`; this change adds a new helper
  and adds steps and jobs outside those regions.
- Residual risk accepted: a schedule GitHub disables (60 days without repo
  activity) cannot open its own gap issue; the gap check covers skipped,
  cancelled and late runs.
