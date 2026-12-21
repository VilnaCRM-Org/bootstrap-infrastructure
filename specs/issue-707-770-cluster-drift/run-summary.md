# Run summary: issues 707 (S36.25) and 770 (S39.10)

Times in Asia/Tbilisi. CodeRabbit skipped (rate limit); owner rule from 2026-12-21: the local gate (fr-nfr-reviewer plus high-effort code review) replaces it. Plugin: devops-sdlc (Sonnet implements through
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
| 3 | 1b51568 (merges 7ef0b17 and 1b51568 of origin/main: list-entry conflicts in pyproject.toml and the deptry contract; docs/github-actions-secrets.md kept both read-token consumer lists; #752 contract read-token count 2 to 3 for the idempotence job) | PASS (no blocking; NB1 this row) | PASS (156 contabo tests, 197 related contract tests, actionlint, dispatch inventory; 2 doc nits fixed in the next commit) | docs only after the gate |
| 4 | 04985d2 (merge b959b84 of origin/main with #808; token-map conflict kept both entries; `--exclude` of the Cloudflare edge types in both read-token previews) | PASS (NB1 scope-limit records, NB2 r2-buckets.md consumers, NB3 idempotence plans excluded types: fixed in the next commit) | PASS (patterns match pulumi-cloudflare 6.15.0 tokens; `**` wildcard, dependents and no-match verified on Pulumi 3.223; nit: excluded creates show as `same`, fixed by making idempotence a plain preview) | idempotence without refresh or exclude; docs and records |
| 5 | 51b043c (idempotence plain preview without refresh or exclude; scope-limit records; r2-buckets.md consumers) | PASS (NB1-NB3 resolved; nit: helper docstring said "previews") | PASS (read token plans the #808 types without refresh exactly as preview-run; contract still binds the drift step; 2 P4 stale comments) | wording-only fixes in the helper comment/docstring and AC D1; no behaviour change, gate loop closed at 5/5 |

## Decisions (owner asleep; recommended defaults)

- Preview-only repository secrets and no GitHub Environment for drift and idempotence: least privilege; apply environments untouched.
- Drift versus pending classes: the controller applies unmerged PR heads, so a nightly against `main` must not block the same PR's prod promotion; only out-of-band drift or a failed check blocks.
- Reinstall-managed Instance properties are not drift: a reinstall changes them on purpose and the drift job never writes state; residual risk documented.
- Idempotence after the reinstall job and outside the `contabo-apply` concurrency group: a pending approval holds that group and GitHub cancels older pending jobs.
- One fixed concurrency group for the drift workflow; a cancelled scheduled run is caught by the next gap check.
- Prod block re-check during the apply approval wait is documented, not enforced: it would add `issues: read` to the credentialed apply job.
- The nightly refresh excludes the Cloudflare Zero Trust, DNS, ruleset and zone setting types: the R2 read token cannot read them and NFR-1 forbids a wider token. Idempotence became a plain preview (no refresh, no exclude) so it still plans every resource. Follow-up for the owner: a read-only Zone, DNS, Tunnel and Access token for the nightly before `zeroTrust` or `edgeTls` is enabled.
- `Refs #707, #770` rather than `Closes`: live evidence is owner-pending.

## Real versus fixture

All evidence is unit, contract and local Pulumi file-backend evidence (a
dynamic-provider experiment by the reviewer). No live Contabo, R2 or GitHub
issue call ran. The drift workflow is inert until merged.

## Side effect

The round-2 reviewer's local experiment ran `pulumi login file://...scratchpad/exp/state`, which changed this machine's current Pulumi backend. The owner should run `pulumi login <usual backend>`.
