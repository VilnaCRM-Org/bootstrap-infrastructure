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

## Final gate log

(filled in after CI is green)
