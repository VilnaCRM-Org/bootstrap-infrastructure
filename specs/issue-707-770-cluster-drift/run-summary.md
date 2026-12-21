# Run summary: issues 707 (S36.25) and 770 (S39.10)

Times in Asia/Tbilisi. Plugin: devops-sdlc (Sonnet implements through
claude-router:builder, Opus reviews). PR #805 (draft).

| Stage | Status | Evidence |
| --- | --- | --- |
| plan | PASSED | prd.md, architecture.md, readiness.md |
| implement | PASSED | 5bbd5f5; helper 100% branch coverage; actionlint, yamllint, dispatch-guard inventory clean |
| review round 1 | FAILED, fixed | Opus code review (4 important, 5 nits) and security review (M1 stale attempt, L1-L4) fixed in b21739d |

## Final gate (after CI green, at most 5 iterations)

| Iteration | Head | fr-nfr-reviewer | code-review (high) | Findings fixed |
| --- | --- | --- | --- | --- |
| 1 | b21739d | PASS (N1, N5, N6 non-blocking) | FAIL: real Pulumi refresh steps have old == new state, so drift never fired; error with partial changes reported as pending | fixed in 94dd86b with real captured preview fixtures |
| 2 | 94dd86b | PASS (NB1-NB6 non-blocking; NB1, NB3, NB4, NB5 doc fixes and NB6 record-keeping done in the next commit; NB2 documented) | PASS (live dynamic-provider scenarios A-G match; 2 nits accepted: whole-line redaction on a secret substring, `discard` op classed as drift fails closed) | docs only after the gate |

## Decisions (owner asleep; recommended defaults)

- Preview-only repository secrets and no GitHub Environment for drift and idempotence: least privilege; apply environments untouched.
- Drift versus pending classes: the controller applies unmerged PR heads, so a nightly against `main` must not block the same PR's prod promotion; only out-of-band drift or a failed check blocks.
- Reinstall-managed Instance properties are not drift: a reinstall changes them on purpose and the drift job never writes state; residual risk documented.
- Idempotence after the reinstall job and outside the `contabo-apply` concurrency group: a pending approval holds that group and GitHub cancels older pending jobs.
- One fixed concurrency group for the drift workflow; a cancelled scheduled run is caught by the next gap check.
- Prod block re-check during the apply approval wait is documented, not enforced: it would add `issues: read` to the credentialed apply job.
- `Refs #707, #770` rather than `Closes`: live evidence is owner-pending.

## Real versus fixture

All evidence is unit, contract and local Pulumi file-backend evidence (a
dynamic-provider experiment by the reviewer). No live Contabo, R2 or GitHub
issue call ran. The drift workflow is inert until merged.

## Side effect

The round-2 reviewer's local experiment ran `pulumi login file://...scratchpad/exp/state`, which changed this machine's current Pulumi backend. The owner should run `pulumi login <usual backend>`.
