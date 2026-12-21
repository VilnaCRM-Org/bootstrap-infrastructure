# Run summary: do-sdlc, issues 385 and 390 (cluster secrets)

- Task: `issue-385-390-cluster-secrets`; repository
  `VilnaCRM-Org/bootstrap-infrastructure`; target `bootstrap`; no live
  environment (no cloud action is authorized or run by agents).
- Branch: `claude/385-390-cluster-secrets-476f84`, base `origin/main` 50a2a61.
- Plugin: devops-sdlc (do-sdlc flow). Counter authority: `attempts.json`.
- Roles: Opus plans, gates and reviews; Sonnet builder implements;
  devops-sdlc security-reviewer and fr-nfr-reviewer are independent.

## Stages

- plan 1/5: PASSED after gate round 1 REVISE was folded in (readiness.md).
- implement 1/5: e4c6e60 (Sonnet builder). 53 unit tests, 100 % line and
  branch coverage of `scripts/cluster_secrets.py`. Draft PR #795.
- review round 1 (on e4c6e60): fr-nfr-reviewer BLOCKED (no runtime evidence;
  F1 one App per env, F2 hand-copied #794 names, F3 docs ENV=, F4 worktree
  escrow dir); security-reviewer FAIL (S1 High PKCS#8 KDF 2048 rounds, S2
  partial sealing wording, S3 branch policy not main-only, S4 admin bypass and
  self-review, S5 escrow dir ownership, S6 ROTATE quoting). CI Unit failed on
  a flaky sentinel test (app ID "123" in random hex).
- implement fix round 1: 62084ca. All of S1-S6, F1, F3, F4 and the flaky test
  fixed with regression tests; 70 tests, 100 % coverage. F2 deferred: add a
  workflow-derived name test once #794 merges.
- Consumer note sent to the S1.8 session: RI010 should also check the sealing
  key matches the certificate.
- fix round 2: d99d1ee (docs: subshell + mktemp for the environment PUT).
  Security review round 2 on 62084ca: PASS (lows only).
- Owner decision relayed by the orchestrating session (2026-12-20): keep the
  current environment settings; `check` requires only reviewers drawn from
  Kravalg and dmytrocraft. Hardening listed as optional follow-up.
- abd507e: module split for qlty complexity (78 -> < 50 per file), `\w`
  regex, owner-decision check scope. CI 51/51 green. CodeRabbit rate-limited,
  re-requested.

## Final gate

- Iteration 1/5 on abd507e (CI green): fr-nfr-reviewer FAIL (docs/spec only:
  G1 PKCS#12 not in FR-5, G2/G3 deferred list incomplete, date mismatch);
  code review high: 5 nits (partial-failure advice names, partly present
  pair skipped, WireGuard peer re-render docs, verify-escrow aborts on a
  stale bundle, check ENV default). All sent to one fix batch.
- Iteration 2/5 on 9630a22 (fixes of iteration 1): fr-nfr-reviewer PASS
  (static; runtime from CI), one non-blocking wording note ("must differ")
  applied; code review high: no findings. Final gate PASS at iteration 2.
- Deferred and owner-run (not claimed): live Cloudflare token grant review,
  state-export scan, H1-H3 and custody dates, unseal and strict-scope checks
  after S1.13, workflow-derived name test once #794 merges (F2), optional
  environment hardening.
