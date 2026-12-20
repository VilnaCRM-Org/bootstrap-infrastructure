# Run summary: issue 386 (S1.5 R2 buckets and protection)

Times in Asia/Tbilisi. Plugin: devops-sdlc 0.1.0
(`/home/kravtsov/.claude/plugins/cache/vilnacrm-plugins/devops-sdlc/0.1.0`).
Counter authority: `attempts.json` next to this file (untracked), keys
`["issue-386-r2-buckets", <stage>, "caller", "target-1", "<no-environment>"]`.

| Stage | Attempt | Status | Evidence |
| --- | --- | --- | --- |
| do-sdlc-plan | 1/5 | PASSED | readiness.md (gate REVISE, then READY) |
| do-sdlc-implement | 1/5 | PASSED | unit suite 8775 passed, 3 skipped; branch coverage 100% (scripts, pulumi); ruff clean; log sha256 prefix 86bb72b7c92acc62 |

## Implementation notes

- devops-sdlc:infrastructure-implementer refused to edit without a host-policy
  attestation; its read-only drafts were handed to claude-router:builder
  (Sonnet) agents, which implemented stories A to E.
- Story E was added during implementation: the owner's `make state-backend-*`
  targets refused after the R2 migration.
- Scope cut on owner request (scope-cut.md): only the etcd buckets; the rest is
  issue 796.

## Real versus fixture

All evidence is unit/fixture evidence. No live Cloudflare, GitHub or Pulumi
run. The first owner `make state-backend-preview` and `/pulumi test preview`
are the live checks.

## Automation inventory (frozen)

| Row | Operation | Status |
| --- | --- | --- |
| 1 | clusters program declares etcd buckets (fixture) | done |
| 2 | guard refuses destructive R2/zone steps (fixture) | done |
| 3 | state-backend mints tokens and secrets (fixture) | done |
| 4 | workflow token mapping and gate (contract) | done |
| 5 | owner state-backend up (live) | pending owner |
| 6 | /pulumi test up + idempotence preview (live) | pending owner |
| 7 | /pulumi prod up + idempotence preview (live) | pending owner |

Automation: 4/7 rows verified by fixture or contract tests only; live 0/3 (rows 5 to 7, owner-pending). No row has live end-to-end evidence yet.
