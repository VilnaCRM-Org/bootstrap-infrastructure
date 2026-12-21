# Scope cut (2026-12-21, Asia/Tbilisi)

The owner asked, through the coordinating session, to keep this PR to exactly
what PR 794 (S1.8) needs for the first reinstall. Deferred to issue 796
(S1.5b): `backups-pg`, `backups-pg-rehearsal`, `log-archive`,
`backups-copy-locked`, `pulumi-state-backup`, `key-escrow`, the
`R2BucketLock` support of the clusters program, and AC3 of issue 386.

Kept here: FR-1 limited to `backups-etcd` (main) and `backups-etcd-rehearsal`
(rehearsal); FR-2, FR-3, FR-5 (guard, including the lock and zone rules,
fail-closed for the follow-up), FR-6, FR-7, FR-8, FR-9, FR-10, FR-11; story E.
Stories A1, A2, A5 are amended accordingly (one bucket per stack, no lock).
Issue 386 stays open until issue 796 lands; the PR says "Part of #386".
