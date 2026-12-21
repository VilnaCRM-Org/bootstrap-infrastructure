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
| do-sdlc-implement | 1/5 | PASSED | 692d82e; targeted tests pass, both modules 100% line and branch |
| do-sdlc-review | 1/5 | PASSED | final gate iteration 2 on d1946f0 |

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
- Daily check at 06:41 UTC (was 05:41). Reason: it runs 41 minutes after the
  06:00 UTC k3s snapshot, so it sees a fresh one.

## Live evidence (read-only `/pulumi test preview`)

| Head | Run | Result |
| --- | --- | --- |
| 692d82e | 50707511720 | etcd `error: bad response` (parser too strict); pg `pending (bucket absent)`; `r2-lifecycle-backups-etcd-rehearsal` `same` |
| 187e976 | 50714223446 | listing works: `rehearsal/` holds 0 objects, `EtcdSnapshotMissing` fires; rehearsal-1 was reinstalled 00:20–00:50 UTC and its first scheduled snapshot is due 06:00 UTC |
| 4e0753f | 50741080716 | AC4 proven: etcd `ok`, newest `rehearsal/etcd-snapshot-rehearsal-1-1797829200`, 74 min old; pg `pending (bucket absent)`; lifecycle `same` |
| d1946f0 | 50719932561 | etcd `firing EtcdSnapshotMissing` (0 objects, snapshot not yet due); pg `pending (bucket absent)` via Cloudflare code 10006; `r2-lifecycle-backups-etcd-rehearsal` `same` |

## Final gate (after CI green)

| Iteration | Head | fr-nfr-reviewer | code-review (high) | Findings fixed |
| --- | --- | --- | --- | --- |
| 1 | 4148550 (CI 52/52 green) | FAIL: F1 missing source evaluates green, F2 AC label in docs, F3 block dropped when evaluate fails; nits N1-N3 | FAIL: 2 important (missing source green; any 404 = absent), 4 nits (mentions/autolinks, null last_modified, sha-less inventory aborts preview-check, AC label) | all, in the next commit |
| 2 | d1946f0 (CI 52/52 green) | PASS, 0 new findings | PASS, 0 findings | docs nit (new error rows) in the logging commit |

AC4 (newest rehearsal snapshot shown) passed live on 4e0753f, run 50741080716,
after the 06:00 UTC snapshot. This closes the S1.5 check that etcd snapshots
reach R2.
