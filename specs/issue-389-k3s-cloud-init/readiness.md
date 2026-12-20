# Readiness: issue 389 (S1.8)

Gate: `claude-router:gate` (Opus, fresh context), 2026-12-21.

| Round | Verdict | Findings | Resolution |
| --- | --- | --- | --- |
| 1 | REVISE | secrets not readable by a non-environment job; one-phase ledger deadlock; reinstall of any live id; join version source; nodeCidrs owner | architecture section 9, stories B8, B9, A9-A11, C5, C6 |
| 2 | REVISE | two concurrent inits on main; verification URL expiry and health; `/version` needs auth | architecture section 10, stories B10-B12, A12, A13 |
| 3 | READY | two seams to record (SUC upgrade record, done-report URL on the node) | architecture section 11 |

S1.3 seam agreed with the S1.3 session on 2026-12-21 (D8). Status: PASSED.
