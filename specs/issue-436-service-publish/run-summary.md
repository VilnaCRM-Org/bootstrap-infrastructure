# run-summary: issue-436-service-publish (S6.1)

Updated: 2026-12-18. Source: branch claude/s6-1-service-publish-5ab456 at 84a326c (origin/main after #781 merged).

## Identity and scope
- Task: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/436 (OPEN), adopted; re-fetched title/body/AC match epics.md S6.1.
- Destination: VilnaCRM-Org/bootstrap-infrastructure (origin and profile agree).
- Target: target-1 (pulumi, root "."), environment: <no-environment> (local static checks and PR CI only; no cloud).
- Profile: .claude/devops-sdlc.json (local, git-excluded), validate-profile VALID.
- Plugin: devops-sdlc 0.1.0, DEVOPS_PLUGIN_ROOT=~/.claude/plugins/cache/vilnacrm-plugins/devops-sdlc/0.1.0. TRUSTED_PYTHON=/usr/bin/python3.
- bmalph initialized locally (git-ignored _bmad/, .ralph/, bmalph/); _bmad/config.yaml output_folder/planning_artifacts=specs.

## Counters (authority: side-session-notes ledger-436-state/attempts.json, outside the repo)
- do-sdlc-issue: 1/5 PASSED.
- do-sdlc-plan: 1/5 PASSED (independent Opus gate: round 1 REVISE, round 2 READY).
- Keys: [issue-436-service-publish,<stage>,caller,target-1,<no-environment>], owner claude-session-s6-1-service-publish.

## Plan artifacts (sha256)
- research.md c4897c49925efe784af39a3698c28f681014db3c52c94fb4524bef443820a719
- brief.md 72fdb267068d2ec789570d1c35bb4e6ac834ebf849eb75f2a1183c01fd9df12a
- prd.md 66bd059c0314f007d4ba4bf571d902eda97d64845c19bb214345c4dad8df446d
- architecture.md 84a237802b6a9a12534511b72107d60bd505ef4357f2726ce44b23f3eb7f6711
- epics-stories.md 55f5c63ede6a1a59c6a98a0ed87d2d2fefa5c248c624fd02f082c95f3d745ae3
- readiness.md 70e6c6d1949e83661afee61059efa13bc3e71fa90ffdddbb30a3457e115eccff

## Evidence
- Local smoke 2026-12-18 (research.md): both acceptance paths reproduced against a disposable local registry; resources removed.

## Open items
- AC1 against real GHCR deferred to first adoption (S16.2).

Generated ledger state is never committed.

## do-sdlc-implement checkpoint (2026-12-18, before start)
- reservation_reference: ledger-436-state/attempts.json, key [issue-436-service-publish,do-sdlc-implement,caller,target-1,<no-environment>], owner claude-session-s6-1-service-publish, token 1ad671049ead460faed25b15c39371c9.
- budget: do-sdlc-implement 1/5 used, 4 remaining, START_ONCE.
- Lock proof: fcntl LOCK_EX|LOCK_NB on attempts.lock; history/count validated under lock by ledger_reference before count+1; caller stop false; breaker clear; no Ralph run; no other active owner.
- driver_mapping: `bmalph run --driver claude-code` UNEXECUTED. Ralph blocked: no owner-attested sandbox exists for this session (prior stories ran Ralph only in owner-approved Coder CE sandboxes). Parent-owned handoff: implementation delegated to devops-sdlc infrastructure-implementer on Sonnet (coordinating session process: Sonnet implements, Opus reviews); independent Opus review follows.
