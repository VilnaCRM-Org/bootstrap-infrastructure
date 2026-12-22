# Run summary: S3.10 (#416), public hosts

Times are Asia/Tbilisi (UTC+4). Plugin flow: devops-sdlc roles. Plan and
gates by Opus, implementation by a Sonnet builder (`claude-router:builder`;
the devops-sdlc implementer needs a host-policy attestation, as in #808).

## Identity

- Task `issue-416`, target `pulumi/clusters` (stacks rehearsal = test zone
  `vilnacrmtest.com`, main = prod zone `vilnacrm.com`) and the pre-apply guard.
- Branch `claude/416-public-hosts-4d23dd`. It was stacked on PR #808, which has
  merged; `origin/main` (91935fe, #835) was merged in on 2026-12-22 (no rebase).
  The own changes were re-applied on main's versions: the guard now extends
  main's exact-match Zero Trust model (see `architecture.md` D7b), and the new
  `publicHosts.hosts` list keeps `flags` out of M-WEB (D7e).

## Stages

| Stage | Status | Evidence |
| --- | --- | --- |
| plan | PASSED | `architecture.md` |
| design security gate R1 | REVISE, 8 findings folded in | exact edgeService allowlist; guard rules for tunnel ingress and DNS names; `serve` switch for rollback; MX/SPF owner pre-check; S3.7 reuses the record names; explicit HTTPRoute hostnames handed to S3.1/S7.8; import limits stated; regex edge tests |
| implement | PASSED | 0e678ec; 555 targeted tests, 735 contract tests; `_zero_trust.py`, `__main__.py`, guard 100% line+branch; ruff, bandit, xenon clean |
| post-implementation review | PASSED | security audit: 4 bypasses; code review PASS with 6 low findings; automated review 2 findings; all fixed in `fix(#416): fail-closed, zone-aware guard rules for public hosts`: ingress entries and the 404 tail validated (G1), `originRequest` refused on public hosts (G2), unknown tunnel-config values fail closed (G3), per-stack zone map and exact DNS/hostname/content rules (G4), flags rule pinned to the OFREP path (G5), `publicHosts`/`importIds` type errors and an ignored-switch warning (G6), program-to-guard round trip on real stacks and zones with create/import/update (G7), one import-mismatch behaviour in the docs (G8) |
| security recheck | PASSED | 3 findings fixed (config-level originRequest, unknown DNS content outside first create, originRequest on any rule); zoneId/tunnelId binding deferred until zone ids are committed (follow-up) |

## Final gate

| Round | FR/NFR review | Code review (high) | Notes |
| --- | --- | --- | --- |
| 1 | PASS (static; 6 non-blocking findings) | PASS (3 low findings) | fixes in `fix(#416): tolerate null provider keys and drop the unusable https edge form` |
| 2 | PASS (static; 4 non-blocking: R4 wording, run-summary evidence, follow-up issue, flags POST check) | PASS (2 informational) | doc fixes in `docs(#416): final gate round 2 log and doc corrections`; at ed9967b the builder ran 1009 tests, 100% line+branch on the guard, `_zero_trust.py`, `__main__.py`; the `/pulumi test preview` at efee37f was refused fail-closed (`head-sha-mismatch`: a push landed before its verify step, run 50809675384) |
| 3 | PASS (static; non-blocking: warning text, runtime evidence at the new head, run-summary row, id-binding follow-up) | PASS (merge resolutions intact, ruff F811 clean) | at 9925f81 (after merging `main` #817/#804 and #808 head 9b9ed82). Local full unit run: 10154 passed, 3 skipped; `pulumi/clusters` 100% line+branch. Warning text fixed in the next commit (672 targeted tests; guard, `_zero_trust.py`, `__main__.py` 100% line+branch). CI and previews at the new head wait for the owner's runner pause to end. |

## Previews and CI

| Head | Evidence |
| --- | --- |
| 6b7f753 | CI 52/52 green. `/pulumi test preview` run 50811975478 and `/pulumi prod preview` run 50812464714 succeeded: every resource `same`, no Zero Trust or DNS step (all switches off). The rehearsal summary also listed a stale reinstall block (RI001) from an older `main`; `main` (d5d77ac, #817) was merged in after this. |

## Decisions (made autonomously; each with its reason)

| Decision | Reason |
| --- | --- |
| Base on #808, not `main` | the ingress tunnel exists only there |
| Separate `publicHosts.enabled` and `serve` switches under `zeroTrust` | admin tunnels can go live before the edge exists; `serve: false` is a one-step take-down while the guard refuses DNS deletes |
| Fixed host list in code | a config list could publish a platform UI by typo |
| Edge Service exact allowlist, `traefik.edge` | no dashboard port, no other namespace, no kube API |
| Flags restricted at the tunnel to OFREP evaluate paths | defence in depth; the POST-only, CORS and rate-limit HTTPRoute waits for S9.6 (second part of S3.10) |
| HTTPRoutes not in this PR | S7.8 (#451) owns the website route, S39.12 the holding page, S3.1 the Gateway |
| Zone ids not committed | not secret, but unreadable here without a token; #808 already lists them as an owner step |
| No import path (`importIds` removed) | the preview and plan token cannot read DNS; a conflicting record is deleted by hand first |

## Not verified

- Nothing ran against Cloudflare. Apex CNAME next to MX/TXT, and the path
  regex at cloudflared are confirmed at the first rehearsal `up`.
