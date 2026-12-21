# Brief: issue 752 (S38.4)

Prove, from CI and read-only, that backups reach R2 and that they are fresh;
fire an alert when one is missing or stale; keep Contabo snapshots out of the
backup count; and pin the one-bucket-per-token scope with tests.

Also closes the open acceptance check of S1.5 (issue 386 runbook step 8):
rehearsal-1 etcd snapshots reaching `backups-etcd-rehearsal`, shown in the
`/pulumi test preview` summary, because the nodes have no SSH.

Out of scope: new buckets and bucket locks (issue 796), Postgres tokens (issue 803; they
need the issue 796 buckets and the S2.5 consumer), vmalert rules and
Alertmanager routing (S2.7 / S9.2), and any change to `pulumi/state-backend`.
