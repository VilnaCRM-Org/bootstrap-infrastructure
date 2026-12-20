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
| qa (live preview) | 2/5 | attempt 1 FAILED (fixed), attempt 2 PASSED on 0cb6d50 | previews on 38d8c3c: `cluster-fw` `same` (provider ignored singular rule keys since #791) and the `firewallAttach` string; fixed in 0cb6d50 |
| finish-pr | 1/5 | in progress | CI and re-previews on 0cb6d50 |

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
  - A re-preview runs on the final head after the final-gate fixes.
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
