# Run summary: issue #623 (S26.1 k3d edge harness, Traefik)

- Task: VilnaCRM-Org/bootstrap-infrastructure#623, PR #780, branch `claude/623-edge-harness-efe9e8`.
- Supersedes the agentgateway bundle `specs/issue-623-edge-harness/` (kept as history). Plugin provenance, preflight values, helper hashes and backend selection are recorded in that bundle's `run-summary.md` ("Plugin provenance") and are unchanged.
- Owner decision OQ-EDGE / S26.5 (2026-12-17): the edge gateway is Traefik, not agentgateway. Issue #623 was amended with the decision text.
- Ledger authority: `attempts.json` in this directory. Key `["issue-623","<stage>","caller","target-1","<no-environment>"]`.

## Stages

| Stage | Status | Attempts (from attempts.json) |
| --- | --- | --- |
| plan | PASSED | plan 5/5 (attempts 1-4 closed FAILED by gate REVISE verdicts, attempt 5 READY) |
| implement | PASSED | implement 5/5 (T0, T3+T4, T5+T6, RBAC cleanup, live-run settle/warm-up fixes) |
| review | see "Final gate" below | |
| qa | The live k3d run in CI is the runtime evidence (see `evidence/`) | |

## Disclosed deviations and lapses

- T1+T2 ran in the sandbox without a fresh implement reservation: `init_tr.sh implement` aborted with FileExistsError and I did not notice. I reserved attempt 2 afterwards for T3+T4. The work itself was reviewed and tested like the other batches.
- The digest-pin fix after the first fully green live run (commit `8ec026c`) ran as a sixth implement attempt. The ledger refused a reservation at count 5, so the run is not in `attempts.json`. The coordinating session authorised one extra attempt for findings from a required check. I did not edit the ledger.
- `bmalph` was not launched (see the old bundle); stories were delegated to the Sonnet sandbox run under the owner's sandbox rule.
- Evidence of the first live run (`7c03ea8`) showed H2 weight 100 (198/200) and H6 (HTTP 503 on the website route) failing. The run on `e49e490` failed only H1 (stale image digest). The run on `8ec026c` passed.

## Choices made under the no-questions directive

- Traefik trust boundary: Traefik cannot copy `CF-Connecting-IP` into another header, so the backend reads `CF-Connecting-IP`, the routes remove `Forwarded`, and the NetworkPolicy is the only trust boundary (H5a).
- Exposure variants (H9, H10, H11, H7a) use Helm base values plus overlays instead of `infrastructure.parametersRef`, which breaks the Gateway on Traefik.
- H7b (upstream PROXY v2) is recorded N/A: the HTTP ServersTransport has no `proxyProtocol`.
- The Rollouts plugin RBAC grants httproutes only; the ConfigMap Roles were removed after qlty flagged them (README records the assumption; the live run confirms the canary works).
- The image digest is enforced in the chart tag (`tag@digest`) and still verified against the pod `imageID`.

## CI and evidence

- Head `8ec026c`: all 30 checks passed, CodeRabbit skipped. Edge Spike run 50564475695: verdict pass (H2, H3, H4, H5a, H6, H9 PASS). Recorded findings H5b, H7a, H7c, H12 are non-blocking. See `evidence/README.md`.
- The cloudflared tunnel is emulated in-cluster. No cloud account was used; nothing touched AWS.

## Owner items

- Merge is the owner's. Nothing was merged.
- Decide on S26.5 whether to accept the recorded findings (alias-header handling, unknown-SNI certificate, malformed-certificate behaviour, downstream PROXY strictness).

## Final gate

(iterations are appended below)
