# Run summary: S1.8 (#389), PR #794

Times are Asia/Tbilisi (UTC+4). Counter authority: `attempts.json` (same
directory); this file copies its observations.

## Identity

- Task: `issue-389`, target `contabo-clusters` (`pulumi/clusters`), stacks
  `rehearsal` (contabo-test) and `main` (contabo-prod).
- Branch `claude/389-k3s-cloud-init-4d0901`, base `origin/main`; main merged
  in at 82ff4bd (brings S1.3 #793 and #788).
- PR: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/794.
- Rollout PR (stacked, draft):
  https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/797
  (`reinstall: {generation: 1, role: init}` on rehearsal-1).
- Plugin flow: devops-sdlc (`/do-sdlc`). Roles: plan, review and gates by
  Opus; implementation by Sonnet builders.

## Stages

| Stage | Attempt | Status | Evidence |
| --- | --- | --- | --- |
| issue | 1/5 | PASSED | #389 adopted; title and ACs match S1.8 |
| plan | 1/5 | PASSED | `research.md`, `brief.md`, `prd.md`, `architecture.md`, `epics-stories.md`; readiness gate R1 REVISE, R2 REVISE, R3 READY (`readiness.md`) |
| implement | 1/5 | PASSED | commits 1b16162, 0e1d201 |
| review (final gate) | 3/5 | PASSED | see the final gate log |

## Pre-gate review rounds

- Security review rounds 1 to 3 (13, 5 and 3 findings) and one high-effort
  code review (2 medium, 5 low): all fixed in 1b16162, 0e1d201 and 58c8c56.
- CI fixes: ty `invalid-return-type`, xenon rank C (5 functions), and a
  gitleaks private-key literal in a test (replaced by a runtime marker,
  history squashed before review).

## QA evidence

- Unit suite with coverage at f47648e: 9210 passed, 3 skipped, TOTAL 21130
  statements / 5878 branches, 100% line and branch, exit 0.
- Real S1.3 seam integration test at f47648e: the WireGuard key, ruleset,
  firewall unit and drop-ins go into the bootstrap object only; the user-data
  scanner passes.
- Live read-only previews at 2bb7311 (posted on #794, 2026-12-21 00:48 and
  00:51): `/pulumi test preview` (stack `rehearsal`) and
  `/pulumi prod preview` (stack `main`): all resources `same`,
  `Reinstall: none`, all guards ok.
- Not yet observed: the live rehearsal rebuild. It needs the merge
  prerequisites below and the owner's apply on #797.

## Final gate log

### Iteration 1/5 (head 58c8c56, CI 51/51 green): FAILED

- code-review high: FAIL. M1 RI017 used only the latest ledger status; M2
  the rejoin acknowledgement was a sticky boolean; L1 token-refresh transport
  error after a 401 left the bootstrap object; L2 preview summary showed
  `Reinstall: none` when no plan was computed.
- fr-nfr-reviewer: CONDITIONAL. F1 = L2; F2 NFR-389-4 deviation not recorded.
- Fixed in f3d9d54 (sticky `memberGeneration`, integer acknowledgement equal
  to the generation, definite rejection on refresh failure,
  `Reinstall: unavailable`, recorded deviation).

### Iteration 2/5 (head f3d9d54): PASSED, superseded

- code-review high: PASS (3 low). fr-nfr-reviewer: PASS (1 low).
- #794 then conflicted with main (S1.3 #793 merged), so the head changed.

### Iteration 3/5 (head f47648e, CI 51/51 green): PASSED

- Merge 82ff4bd: both sides kept; the retired `firewallSourceIpv4` and its
  parser dropped. f47648e: real-seam test, definite rejections settle
  `failed` without marking membership, `memberGeneration` validated,
  findings shown under `Reinstall: none`.
- code-review high: PASS (merge re-checked with `git merge-file`; no guard
  check lost or duplicated; 1487 targeted tests passed). 2 low.
- fr-nfr-reviewer: PASS. 2 low.
- Final gate closed at 3/5. The next commit only records this round.

## Follow-ups (low, non-blocking)

- `tests/unit/test_contabo_reinstall.py` stack fixture still writes the
  retired `firewallSourceIpv4`; add `firewallAttach: false` and a plan test
  on the committed stack files.
- Feed the real seam output through `FirstBoot` network parsing in a test.
- A failure before the Contabo PUT (R2 upload, first token fetch) keeps
  `intent`, so a never-joined node then needs the rejoin acknowledgement;
  settle `failed` from the pre-intent entry instead.
- NFR-389-4: hash-pin the apt packages and k3s system images.

## Follow-up PR #799: done reports in the preview

`fix(#389): show verified done reports in the preview`. Ships an allowlisted
projection of the first-boot done reports and the plan's verified set in the
preview and apply re-preview comments; no new credential, job or live change.

Live evidence (run 50704854210, `/pulumi test preview` on d5f9d2f, 2026-12-21
05:05 Tbilisi): rehearsal-1 generation 1, result ok, k3s v1.34.13+k3s1,
sealing 9129…3084, root and argocd Synced/Healthy.

Pre-gate review rounds (security + code, in parallel):

1. ebcefb2: security FAIL (medium: unbounded applications map could push the
   comment past GitHub's limit), code PASS (lows). Fixed in d5f9d2f.
2. d5f9d2f: both PASS (lows). Fixed in f6249c5.

Final gate (fr-nfr-reviewer + high-effort code review):

| Iteration | Head | FR/NFR | Code review | Fixed in |
| --- | --- | --- | --- | --- |
| 1/5 | 152d112 | CONDITIONAL (F1 medium: runbook said "verified", nothing rendered it) | PASS | 3fa83ff |
| 2/5 | 3fa83ff | CONDITIONAL (lows: dead size marker, apply re-preview lacked reports, doc gap) | PASS | 5624d57 |
| 3/5 | 5624d57 | PASS | PASS | - |

Decisions:

- `verified` is part of the hashed reinstall plan: preview and apply recompute
  it identically; a node verifying between preview and `up` makes `up` refuse
  (fail-closed, re-preview fixes it). Chosen over a separate unhashed file.
- The artifact holds only the allowlisted projection, never the raw report.
- The committed-config firewall guard reports as `firewall-config`.

Follow-ups (low): a report key outside the node-name pattern is dropped from
the projection rather than counted. The non-mapping `applications` case was
resolved in #816: the projection now shows it as `invalid/invalid`. Only the
raw, unprojected summary path still renders `missing`.

## Follow-up PR #814: redact hidden values in the done-report projection

A security review of merged #799 found that `project_reports` checked the
node-written fields only against their allowlist patterns. Unlike
`_report_field` on the summary path, it did not check them against the run
credentials. #814 passes every run credential (the `PREVIEW_SCRUB_ENV` set:
Contabo, R2, Pulumi passphrase, Cloudflare token) into the projection. A field that
equals or contains a credential becomes `invalid`, and a node name that does
is dropped. The apply re-preview now projects inside its credentialed step,
after the plaintext plan is shredded.

| Iteration | Head | FR/NFR reviewer | Code review (high) | Fixed next |
| --- | --- | --- | --- | --- |
| 1/5 | 36c39b2 | CONDITIONAL: F1 medium (apply re-preview projected without credentials), F2 low (wording), F3 info (falsy `failedCheck`) | PASS | 7612800 |
| 2/5 | 7612800 | CONDITIONAL: R1 low (runbook wording on dropped names), R2 low (projection before `shred`) | PASS | fbe20f5 |
| 3/5 | fbe20f5 | PASS | PASS | none |
| 4/5 | 15c99c3 | CONDITIONAL: C1 medium (coverage evidence without invocation, exit code and hash), P1 medium (gate count restarted at 1/5), L1–L3 low (test covered 3 of 8 credentials; stale evidence; wording) | PASS | 67d63b4 |
| 5/5 | 67d63b4 | PASS (low: summary CLI test covered one credential; stale evidence line) | PASS (low: date of the summary fix) | test and log text only |

Iteration 4 follows two changes: CodeRabbit asked for every run credential to
be scrubbed (1736532), and #816 was merged into this branch (561f830). From
1736532 on `project-reports`, and from 67d63b4 on `summarize`, scrub the full
`PREVIEW_SCRUB_ENV` set (Contabo OAuth2 values, R2 keys, Pulumi passphrase,
Cloudflare token) through `_run_secret_values`, the same helper as the redacted
preview. The `project-reports` and `summarize` CLI tests both run every name in
that set.

Local evidence at 67d63b4 (cwd: the #814 worktree):
- `uv run pytest -q -p no:cacheprovider tests/unit/test_contabo_{stack,reinstall,workflow_contract,preapply_guard}.py --cov=scripts --cov-branch --cov-report=json:…`
  exited 0 with 804 passed. Coverage: `contabo_stack.py` 701 statements and
  222 branches, 0 missed; `contabo_reinstall.py` 881 and 212, 0 missed.
  coverage.json sha256 starts with `d8de18ff08157a6c`.
- `-k "contabo or k3s or cluster or doc or workflow" tests/unit` exited 0
  with 2125 passed.
- `ruff check scripts tests` and `xenon -b B -m B -a A` on both scripts
  exited 0.
- CI on 67d63b4: 49 checks passed. The owner cancelled Ruff, Architecture and
  Dependency Hygiene when PR CI was paused for deployments. These lanes must
  run again after the pause.

Iteration 5/5 passed both reviews. Its low findings change only test and log
text, not behaviour.

Earlier local evidence, at fbe20f5: 212 passed in the two contabo test files, with
`scripts/contabo_stack.py` at 100% line and branch coverage (687 statements,
216 branches). ruff, xenon B/B/A, actionlint, yamllint and gitleaks are clean.
ty with the Make flags shows only the existing `deployment_controller.py:397`
warning.

Decisions:
- A node name that holds a credential is dropped, not renamed. A key renamed to
  `invalid` could collide with another key.
- The rule is "contains", not only "equals", to match `_scrub`/`redact_text`.
- An empty credential value is ignored, because it would otherwise invalidate
  every field.

Follow-ups (low, not blocking):
- No live workflow run yet shows that the artifact and both comments hold no
  credential substring.
- In apply-plan, a failure of `fetch` or `gpg` before the shred still leaves
  the plaintext `plan.json` on the runner (pre-existing). An EXIT trap that
  shreds it would close this.
- `result` and `generation` take only fixed values and are not checked
  against credentials. The risk is negligible.

## Follow-up PR #816: n/a for join-node applications

The rollout is complete. #802 merged at 12:40:45Z (16:40 Tbilisi), and the
#802 preview shows `Verified nodes: main-1, main-2, main-3`. A join node checks
no Argo CD Applications, so the main-2 report read `root missing, argocd
missing`, which looks like a failure. #816 adds `joinNodes` (the ledger's
join-role nodes) to the hashed reinstall plan. The summary shows
`applications n/a (join)` for such a node when its report names no
application. The role comes from the reviewed ledger, never from the node. A
malformed applications value is now projected as `invalid/invalid`, never
n/a.

| Iteration | Head | FR/NFR reviewer | Code review (high) | Fixed next |
| --- | --- | --- | --- | --- |
| 1/5 | 99f8eca | PASS (low: malformed value read as n/a; docs on hashing) | PASS (low: tests not tied to their node line) | 766cc69 |
| 2/5 | 766cc69 | PASS | PASS | none |

Local evidence at 766cc69: 795 tests passed in the four contabo unit files,
with `contabo_stack.py` and `contabo_reinstall.py` at 100% line and branch
coverage. The wider `-k` set passed 2077. ruff and xenon B/B/A are clean.

Decisions:
- The role comes from the ledger through the plan, not from the committed
  stack config. The ledger records the role applied for the generation that
  reported.
- The first `up` after this merges needs a fresh preview, because the plan hash
  now includes `joinNodes`. No reinstall is pending.

Follow-ups (low):
- A raw, unprojected report with a non-mapping applications value still
  renders `missing` in `summarize`. CI always passes the projection, so the
  comment is not affected.
- The main-cluster firewall attach (#806 step 5) is unblocked, because all
  three main nodes are verified.

## Owner steps

Merge prerequisites for the rollout (none block merging #794):

1. S1.4/S1.9 secrets in `contabo-test`/`contabo-prod`, including
   `CONTABO_WG_PRIVATE_KEY_<NODE>`.
2. The real `sealingCertSha256` and every node's `wireguardPublicKey`
   in the stack files.
3. S1.5 buckets and the 1-day expiry rule on `contabo-bootstrap-objects/`.

Rollout, rehearsal first (#797), then main-1 init, main-2 join, main-3 join,
one node per PR:

1. `/pulumi test preview`; check the DESTRUCTIVE block names only
   rehearsal-1.
2. Add the `allow-destructive-infra-change` label.
3. `/pulumi test up`; approve the apply-plan job, then the reinstall-run job.

The first `up` after this merge also shows an in-place `cluster-fw` rules
update: #793's rules were never applied live.
