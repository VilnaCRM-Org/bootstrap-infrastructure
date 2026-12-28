# Drill record: k3s operations and the restore drill

Issues [#332](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/332) (E29) and
[#325](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/325) (E22). All drills ran on 2026-12-23 (UTC) in containers on one
Linux machine. **None ran on a server of Contabo. No time here is an RTO.** The [runbooks](../../docs/runbooks/README.md) are written
from them.

## The k3s lab

Ubuntu containers with systemd and the real k3s v1.34.13+k3s1. The configuration came from `render_k3s_config` in
`scripts/contabo_cloud_init.py`, the one that the servers get. Snapshots went to an S3 server (versitygw) in the same network.
Differences to prod: the network interface, S3 without TLS, no metrics-server, cgroup v1 and one containerd setting that the
machine needs.

| Drill | What was done | Result |
| --- | --- | --- |
| Start | main-1 `init`, main-2 and main-3 `join` | Ready after 8 to 10 s and 13 to 22 s |
| A. Quorum lost | Two servers stopped, `schedule restore` from S3 on main-1, boot | API back 21 s after the start of the outage. An object from before the snapshot is there, one from after it is not, a Secret is readable |
| B. Rejoin | `schedule rejoin` on main-2 and main-3, boot | All three Ready. Without the rejoin k3s stops with `cluster ID mismatch`. For about a minute the restored state calls dead servers Ready |
| C. First server dead, bad snapshot | On main-2: a truncated snapshot, then a good one with `--source disk` | The first job fails, k3s stays down and the job stays. The second one works, API back after 30 s |
| D. New hardware | Three empty servers with the same token, restore from S3, old nodes deleted, two joins | State back after 21 s, the Secret decrypts, three servers after 69 s |
| E. Node loss | main-3 killed | NotReady after 52 s. A Deployment that tolerates it for 30 s had all pods on live servers after 83 s. With the default of 300 s and in a StatefulSet nothing had moved after 101 s; with the out-of-service taint they moved within 1 s and 12 s. The API worked with two members. The replacement joined after 17 s under the same name, without the taint |
| E. Fourth server | main-4 joins, is drained, stopped and deleted | Joined after 22 s with the existing token, left cleanly |
| F. Upgrade | v1.34.13+k3s1 to v1.35.12+k3s1 with `kubectl debug` and `systemd-run`, one server after another, with drain | All three upgraded, about 15 s each, all objects kept. A wrong checksum and a skipped minor version are refused |
| F. Way back of the cluster | Snapshot from before the upgrade with `--previous-binary` (then without a version) on main-2, rejoin of the others | API back after 11 s on v1.34.13. An object from after the upgrade is gone. All three Ready and etcd voters. The node that was drained in the snapshot had to be uncordoned |
| F. Way back of one server | Not planned: Kubernetes 1.35 refused cgroup v1, so main-1 did not start | The other two went on. `kubectl delete node`, `schedule rejoin --previous-binary`, boot: Ready on the old version after 22 s |
| G. Drill F again with the final script, one server not upgraded yet | main-1 and main-2 upgraded, then the whole cluster back with `--previous-binary v1.34.13+k3s1` on all three | All three Ready on v1.34.13. main-3 kept its binary. A second `upgrade` on main-1 only restarted k3s. The script refused the node's own address for `rejoin`, and a kept binary of another version |

What the drills changed in the runbooks: the check of cgroup v2 before 1.35, the copy of the script with `head -c` (a plain `cat`
never ends in `kubectl debug`), the clean-up of the debug pods, and `uncordon` after a restore.

## The tunnel rules for a site loss

`cloudflared` 2026.12.0, the version of the platform: `tunnel ingress validate` accepts the rules with `httpHostHeader`, and
`tunnel ingress rule` picks the right one for `vilnacrm.com` and `www.vilnacrm.com`; an unknown name gets the 404 rule. No request
went through Cloudflare.

## Restore drill

k3d with k3s v1.34.13+k3s1 and the chart of pull request [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905) (operator,
backup plugin, PostgreSQL 19.0) at commit `f9e464e`, with `charts/restore-drill` in the same namespace. Archive on versitygw with
TLS. Differences to the real one: **no encryption with our key** (versitygw does not support SSE-C), private addresses allowed in
the network policies, throwaway passwords, no Pooler, a shorter wait of 65 s before the restore and a limit of 3 minutes.

| Drill | Result |
| --- | --- |
| Newest state, while a program wrote one row a second into `users`, with 500 rows written after the base backup | **Passed.** Restored in 40 s. `core` 50,500 rows and `gateway` 1,000 rows equal to the source, `users` 1 of 2 tables equal and the busy one present. The scratch cluster was deleted. The whole job took 2 min 3 s |
| An earlier time, about 4 minutes back, before the 500 rows (`restore-drill-window`) | **Passed.** 50,000 rows, so the target time works |
| A database that accepts no connection | **Failed, as it must.** `FAIL gateway`, the other two `PASS`, exit code 1, scratch cluster deleted |
| A target from before the first backup | **Failed, as it must.** `no restored cluster after 3 minutes`, exit code 1, scratch cluster deleted |
| `check` by hand through two `port-forward` | **Passed**, exit code 0; with a wrong password for `users` it **failed** with exit code 1. `port-forward` ends after each connection, so the runbook starts it in a loop |
| A restore by hand to `pg-restore` (by a manifest; the add-on now does it, `docs/runbooks/postgres-restore.md`) | Without the two policies of the runbook it **failed**: the new pod reaches no object store. With them it was healthy after 53 s, and `clients` (50,000 rows), `sessions` (1,000) and `users` (2,000) had the checksums of the source |

The first run found two faults, both fixed: a new pod is let through the network policies only after some seconds, so the first
connections were refused. The reader and the calls of the Kubernetes API now try again for up to 30 seconds.

After these runs one rule was added to the comparison: a changed table that came back empty is a note, or a failure if its
database has no equal table. Only unit tests cover that rule.

`helm unittest` covers the rendered objects, and `tests/unit/test_restore_drill.py` the script with every branch.

### The add-on beside the databases of prod, 2026-12-28

Three k3s servers v1.34.13 in containers, the add-on `databases` with the values of prod (three instances, two operators, two plugin pods) and
the add-on `restore-drill`. The same differences to the real one as above, and no Pooler.

| Drill | Result |
| --- | --- |
| The values of test: the copy is compared with `pg` | **Passed.** Restored in 90 s. 53,000 rows in 4 tables equal to the source |
| The state of a few minutes ago, `ageHours`, 100 rows written after that time | **Passed.** `core` with 50,000 rows and without the 100 later ones |
| The same again, when nothing had been written to `pg` since the target time | **Failed.** PostgreSQL ends such a restore with an error. A quiet database would fail every drill of this kind, so prod restores the newest state |
| The values of prod: the newest state, only read, on an idle `pg` and with the admission policy `vilna-restore-drill` | **Passed.** Restored in 175 s, part of it the load of an image by hand. All 53,100 rows read. The logs of the three instances show no connection from the drill, no instance restarted, and the scratch cluster and its volume were gone afterwards |
| A pod with the label of the prod drill calls `pg-rw` and `pg-r` | **Refused**, as it must be |
| The account of the drill makes a cluster with one change: name, image, archive, priority, memory, a plugin, a mounted Secret, an annotation and others | **Refused**, 17 of 17. Its own cluster is allowed |
| The CronJob of `backup-copy` against an S3 server | A second run copied nothing. The clean-up deleted only the copy of the object that was gone. Without a finished base backup of the last two days it ended with an error and deleted nothing |

### With encrypted backups, 2026-12-28

Three k3s servers v1.34.13 in containers, the add-on `databases` with the values of prod, and SeaweedFS with TLS as the object store. It supports SSE-C: it refused a
wrong key and no key. So this time base backup, WAL and restore used a throw-away `sse-key`, as in the real clusters. Still different from them: the store is not R2,
private addresses are allowed in the network policies, throw-away passwords, no Pooler, and no certificate from cert-manager.

| Drill | Result |
| --- | --- |
| All 17 objects of the archive read without the key | **Refused**, as it must be |
| The values of test, `gateway` without any table | **Failed**, as it must. `FAIL gateway`, the other two `PASS`, scratch cluster deleted |
| The values of test, 3,000 rows in `gateway` and 50,020 in `users` | **Passed.** Restored in 50 s, the whole Job took 162 s. All 4 tables equal to the source, also one whose owner may not change its rows |
| The values of prod, on the same databases | **Passed.** Restored in 50 s, the whole Job 152 s. No connection from the drill in the logs of the three instances, no instance restarted, scratch cluster and volume gone |
| The last message of the pod | Held the seconds and one line for each database, in the passed drills and in the failed one |
| Started by its schedule, 17 minutes after the hour | **Passed** without a person, restored in 50 s |
| The restore container killed in the middle of a drill | No verdict, and the scratch cluster stayed. With `ttlSecondsAfterFinished` it went by itself: tried with 60 s, the add-on has a day |
| A row added after the first read and deleted before the last | **Passed.** The table counted as written to, although both reads saw no row. The copy did not hold the row this time; a unit test covers that case |
