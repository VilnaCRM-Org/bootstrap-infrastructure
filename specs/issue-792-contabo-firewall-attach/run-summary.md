# Run summary: #792 attach the Contabo cluster firewall

Times are Asia/Tbilisi (UTC+4). Counter authority: `attempts.json`.

## Identity

- Task `issue-792`, target `contabo-clusters` (`pulumi/clusters`), stacks
  `rehearsal` (contabo-test) and `main` (contabo-prod).
- Branch `claude/792-firewall-attach-67ad33`, base `origin/main` f0fc333.
- Plugin flow: devops-sdlc. Plan and gates by Opus; implementation by a
  Sonnet `infrastructure-implementer`.

## Decisions (owner asleep; recommended option taken)

| Decision | Reason |
| --- | --- |
| Attach `rehearsal` in this PR, keep `main` detached | Statefulness is undocumented by Contabo; prove it on the disposable one-node stack first |
| `main` attaches after main-1 init and the main-2/main-3 joins | Join first boot needs outbound HTTPS/DNS and WireGuard; do not add an unproven failure mode to the joins; nftables already enforces the same policy meanwhile |
| Enforce the order in code (RI018, RI019) instead of only docs | A later preview cannot attach `main` before every node is verified, or together with a reinstall |
| `same` firewall steps never count as an attach | Avoid a permanent false positive if a refreshed old state lacks the ids |
| External probe is a local Make target, not a workflow step | No workflow or guard edit; needs no credential; any non-peer host can run it |
| No UDP 51820 probe | WireGuard never answers unauthenticated packets; peers-only is proven by the rule set and the pre-apply firewall guard |
| Rehearsal generation 2 reinstall under the attached firewall before the `main` attach | Only an IaC-native proof that first boot (R2, GitHub, apt, DNS) survives the firewall |

## Stages

| Stage | Attempt | Status | Evidence |
| --- | --- | --- | --- |
| issue | 1/5 | PASSED | #792 adopted |
| plan | 1/5 | PASSED | `prd.md`, `architecture.md`, `epics-stories.md` |
| implement | 1/5 | PASSED | see the commit list on the PR |

## QA evidence

- Unit: `test_contabo_reinstall.py` and `test_contabo_network_check.py`,
  244 passed; `contabo_reinstall.py` and `contabo_network_check.py` 100% line
  and branch. Full unit suite (builder run): 9599 passed, 3 skipped.
- Ruff, ruff format, xenon, deptry, import-linter: pass.
- Live baseline scan, 2026-12-21, from a non-peer host, firewall detached
  (`make contabo-network-check`):

  | Address | open | closed | filtered |
  | --- | --- | --- | --- |
  | 85.190.234.133 (rehearsal-1, reinstalled, nftables) | none | none | all 9 |
  | 185.177.116.94 (main, old OS) | 22 | 8 others | none |
  | 212.90.121.155 (main-1, old OS) | 22 | 8 others | none |
  | 217.76.61.160 (main, old OS) | 22 | 8 others | none |

  The host layer alone already drops every probed port on the reinstalled
  node. The old-OS main nodes answer SSH until their reinstall.

## Live previews (read-only, head e75edf1, posted on #806 2026-12-21)

- `/pulumi test preview` (`rehearsal`): one `update` of `cluster-fw`,
  changed property `instanceIds` only; `Reinstall: none`, no RI018/RI019
  (rehearsal-1 is verified); every guard ok, including `firewall-steps`.
- `/pulumi prod preview` (`main`): no change; `Reinstall: none`; every guard
  ok. `main` stays detached.

## Pre-gate review

- code-review high at 95e4f00 parent: 4 nits. Fixed: R63 capture filter,
  Makefile inputs passed as quoted shell variables, refusal message
  documented. Accepted by design: drift between old inputs and outputs reads
  as a re-target (fails closed).
- qlty: float equality in tests, empty `with` block, `not >` operator.
  Fixed in 5b2ed7b. The file-level complexity note on `contabo_reinstall.py`
  is pre-existing size, not a new hotspot (xenon B passes).

## Final gate log

### Iteration 1/5 (head 5b2ed7b, before CI finished): FAILED

- fr-nfr-reviewer: FAIL. B1 the probe counted local `OSError` (no route,
  EPERM) as `filtered`, so a probe that never left the host could exit 0.
  Minor: M1 unknown ids not treated as an attach; M2 stale `_run_plan`
  docstring; M3 Contabo API first-boot item; M4 stale table row; M5 PRD
  capture filter; M6 PR body closed #792 although live items remain;
  no CLI test for RI019 exit 1.
- Fixed: `filtered` is timeout only, new `error` state exits 2 (inconclusive);
  unknown ids count as an attach; docstring; docs say first boot never calls
  the Contabo API and that an outside probe cannot split the two layers;
  table row; PRD filter; PR body now says "Part of #792"; CLI test added.

### Iteration 2/5 (head e75edf1, CI 52 checks, 0 failing): PASSED

- fr-nfr-reviewer: PASS. Every iteration 1 fix verified at file:line; no
  blocking finding. Minor: m1 ledger count (fixed: count 2, closed); m2 the
  workflow message still says "pending node" (documented, NFR-2 forbids a
  workflow edit; follow-up); m3 stale `main`-only table row (fixed, docs
  only); m4 no positive control in the probe (accepted: an `error` state
  already catches local failures, and the owner runs the probe from a host
  with working egress; noted for the post-attach run); m5 QA observation
  lacked artifact paths (accepted).
- code-review high: PASS, no findings.
- The only commit after the gate is docs and spec text (m1, m3, this log).
  CI is re-checked green on that head.
- Live post-attach checks are owner steps on #792, not merge preconditions.
