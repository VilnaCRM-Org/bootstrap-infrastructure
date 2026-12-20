# Run summary: S1.3 (#384), PR #793

Times are Asia/Tbilisi (UTC+4). Counter authority: `attempts.json` (same
directory); this file copies its observations.

## Identity

- Task: `issue-384-contabo-network`, target `contabo-clusters` (`pulumi/clusters`).
- Branch `claude/384-contabo-network-bd91d4`, base `origin/main` 6e349fc.
- PR: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/793 (draft).
- Follow-up (attach and live checks): https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/792.
- Roles: plan, review, gates by Opus; implementation by Sonnet
  (`devops-sdlc:infrastructure-implementer`).

## Stages

| Stage | Attempt | Status | Evidence |
| --- | --- | --- | --- |
| plan | 1/5 | PASSED | `prd.md`, `architecture.md` (Gate revision 1, Revision 2), `readiness.md`; Opus gate REVISE then revisions applied |
| implement | 1/5 | PASSED | commits 38d8c3c, ef08a57, 0cb6d50 |
| review (security) | 1/5 | PASSED with 3 medium (fixed in ef08a57) | security-reviewer report |
| qa (live preview) | 2/5 | attempt 1 FAILED (fixed), attempt 2 PASSED on 0cb6d50, re-confirmed on df323b7 | previews on 38d8c3c: `cluster-fw` `same` (provider ignored singular rule keys since #791) and the `firewallAttach` string; fixed in 0cb6d50 |
| finish-pr | 1/5 | in progress | CI on the final head; previews on df323b7 |

## Live evidence (metadata only)

- Previews on 0cb6d50 (PASSED, run=success check=success):
  - `/pulumi test preview` (stack `rehearsal`), run
    https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/50675889504:
    `cluster-fw` `same` (inputs `rules: []`), `rehearsal-1` `same`.
  - `/pulumi prod preview` (stack `main`), run
    https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/50675921048,
    digest in the PR comment: `cluster-fw` `update` (`rules` only) to UDP 51820
    from 185.177.116.94/32, 212.90.121.155/32, 217.76.61.160/32; no
    `instanceIds`; `main-1..3` `same`.
- Previews on df323b7 (PASSED, run=success check=success; 72c7db5 differs
  only by a typing `cast` in `_mappings`, no behaviour change):
  - `/pulumi test preview` (stack `rehearsal`), run
    https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/50677597784,
    digest `56e308eef131296fed681400975b1b4971a76418a2ed2f93927bb89cc3f07c10`:
    `cluster-fw` `same`, `rehearsal-1` `same`.
  - `/pulumi prod preview` (stack `main`), run
    https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/50677621909,
    digest `741a4c927e64cd706a64dbf78adcbea2d1ef89e62cc55276040395c08fe1ff7a`:
    `cluster-fw` `update` (`rules` only), `main-1..3` `same`.
  - Guards on both: `nodes`, `firewall` (stack and preview), `preview`,
    `creates`, `firewall-steps`, `unset-import`, `unset-product`: all ok.
- Preview on 38d8c3c, stack `main`: firewall `prod-cluster` state holds only
  Contabo's default empty drop rule, `instancesStatuses: []` (attached to no
  instance). Peers resolved at preview: 185.177.116.94, 212.90.121.155,
  217.76.61.160. No lockout risk.

## Decisions

- D-seam: WireGuard mesh `wg0` with S1.8 (#389), recorded in S1.8 `architecture.md` D8.
- Firewall stays detached (`firewallAttach: false`) until #792.

## Final gate log

### Iteration 1/5 (head 1fea138, CI 40/40 green)

- fr-nfr-reviewer: FAIL. F1 stale docs bullet (TCP 22/6443), F2 ledger
  mismatch, F3 preview evidence not recorded, F4 file count, F5 platform spec
  amendment. All fixed in the next commit (docs, specs, this file,
  `attempts.json`; re-preview on the new head).
- code-review high: 4 findings (1 important: firewall unit restart cascades
  through `Requires=`; nit: guard ignores attach vs `firewallAttach`; nit:
  empty rules list leaves stale accept rules; nit: docs wording). All fixed:
  `ExecReload` plus reload-only docs, new `firewall-steps` guard check, docs.

### Iteration 2/5 (head 72c7db5; df323b7 plus a typing-only fix for Ty)

- code-review high (range df323b7~1..72c7db5): 0 findings.
- fr-nfr-reviewer: FAIL on evidence only, no code defect. N1 df323b7
  previews not recorded, N2 ledger counts, N3 stale "three files" wording.
  Fixed in the next commit (this file, `attempts.json`, docstrings,
  `architecture.md` note). Note carried to #792: detaching may not diff.

### Iteration 3/5 (head 83b19b6)

- code-review high (72c7db5..83b19b6, docs/specs/docstrings only): 0 findings.
- fr-nfr-reviewer: FAIL on F-R3-1, a docstring line over 88 characters
  (ruff E501; also the blocking qlty issue). N1 to N3 fixed; detach note
  posted on #792. Fixed in the next commit, together with the qlty
  radarlint note (redundant `binascii.Error` in an `except` with
  `ValueError`). CodeRabbit full review requested; it is rate-limited.

### Iteration 4/5 (head 67ac96f): PASS

- code-review high (83b19b6..67ac96f: docstring rewrap, `except ValueError`,
  ledger): 0 findings.
- fr-nfr-reviewer: PASS, conditional on green CI. F-R3-1 fixed (no line over
  88 characters), the key is still never echoed, no regression.
- Final gate closed at 4/5. The next commit only records this round; CI on
  the PR head is the remaining condition.
