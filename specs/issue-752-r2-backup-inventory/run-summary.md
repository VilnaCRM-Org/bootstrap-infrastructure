# Run summary: issue 752 (S38.4 R2 backup layout, tokens and alerts)

Times in Asia/Tbilisi. Plugin: devops-sdlc 0.1.0. Baseline `main` f0fc333.
Counter authority: `attempts.json` in the session notes folder
`ledger-752-state/` (untracked, outside the repo), keys
`["issue-752-r2-backup-inventory", <stage>, "caller", "target-1", "<no-environment>"]`.
No `.claude/devops-sdlc.json` profile exists; target-1 is the repository
(Python/Pulumi, no environment), as in issues 386 and 437.

| Stage | Attempt | Status | Evidence |
| --- | --- | --- | --- |
| do-sdlc-plan | 1/5 | PASSED | readiness.md (gate REVISE, then READY) |

## Decisions (owner asleep; recommended choice taken)

- Alert channel: a daily scheduled workflow that fails red, plus the PR preview
  block. Reason: no vmalert/Alertmanager exists yet (S2.7, S9.2); a red run is
  the only notification path available without new infrastructure.
- Data path: Cloudflare REST list-objects with the existing account read
  token. Reason: no new credential; the etcd S3 keys live only behind the
  protected environments.
- pg tokens moved to issue 803. Reason: Cloudflare refuses a bucket-scoped
  token before its bucket exists (issue 796), and `pulumi/state-backend` is
  owner-run only.
- The inventory never gates `up`. Reason: a stale backup must not block the
  deploy that may fix it.
