# Status of the epics E22, E29 and E38

State of 2026-12-26, after the pull request that adds this file. The stories are in [epics.md](epics.md). The owner
accepted the [drops and changes](#accepted-drops-and-changes) on 2026-12-26. Lab results are in the
[drill record](../issue-332-k3s-operations/drill-record.md).

- **Done**: the criteria that need no live system are met, and nothing else is open.
- **Code done**: code and runbook are here and were tried in containers. A live drill or a switch is open.
- **Possible now**: can be written without a live cluster, and is not written.
- **Needs live or owner**: only a live cluster or a person can go on.
- **Waits**: for the pull request or story that is named.

The later state of S29.1, S29.4, S38.4, S38.7, S38.10 and S38.12 is in [hosting-recovery-status.md](hosting-recovery-status.md).

## E22 Database operations (#325)

| Story | State | Reason or next step |
| --- | --- | --- |
| S22.1 (#602) Manual restore drill, measured RTO | Waits, then needs live | The add-on `databases` (#905) is here, off, with a restore that compares every table. Open: the first backup in test. Then one drill by hand gives the time ([Restore PostgreSQL](../../docs/runbooks/postgres-restore.md)) |
| S22.2 (#603) Drill check script | Done | `restore_drill.py check` compares two clusters: rows, checksum and a smoke query for each database. An unreachable one fails. 100 % branch coverage, tried against PostgreSQL 19 |
| S22.3 (#604) Weekly CronJob | Code done, off | The chart `charts/restore-drill`, both drills (newest state, and 13 days 23 hours). Tried on k3d with an earlier chart of #905. Open: the move into the add-on `databases`, the switch, and the issue and page for a failed drill (S9.11, #478) |
| S22.4 (#605) Runbook inventory | Code done | [Inventory](../../docs/runbooks/README.md) and `make test-runbooks`; the unit tests fail on a dead link, a missing owner or an unknown command. Open: no runbook has a live drill date |

## E29 k3s operations (#332)

| Story | State | Reason or next step |
| --- | --- | --- |
| S29.1 (#638) etcd snapshots to R2 | Done | Snapshots every 6 hours, 14 days, daily check with an alert at 13 hours; the scheduled check is green. The alert for a token without write access was never seen live; the owner accepted its unit test |
| S29.2 (#639) etcd restore | Code done | [Runbook](../../docs/runbooks/etcd-restore-contabo.md) and `scripts/k3s_node_ops.py`. Restore into a scratch server, the previous snapshot after a corrupt one, new hardware: all tried. Open: one drill on `rehearsal-1` through the rescue system |
| S29.3 (#640) Node loss | Code done | [Runbook](../../docs/runbooks/node-loss.md). Open: the edge and the tunnel of prod leave a lost node after 300 s. With 30 s (two `tolerations` for `node.kubernetes.io/not-ready` and `unreachable` in `platform/addons/cloudflared/templates/deployment.yaml` and in `platform/addons/edge/values-prod.yaml`) their pods restart once, so that is left for a pull request of its own. The anti-affinity of the data pods is in the add-ons of Kafka, Valkey and PostgreSQL. Possible now: a reviewed way to put a server with a **new** id in the place of a lost one, which the preview guard refuses today |
| S29.4 (#641) Node-loss drill on prod | Needs live or owner | A person stops real servers. With the data services, PostgreSQL, Kafka and Valkey must be on |
| S29.5 (#642) k3s upgrade | Code done | [Runbook](../../docs/runbooks/k3s-upgrade.md); upgrade and both ways back tried. Open: the first live upgrade of test. Possible now: a record of an upgrade, so that a server can join afterwards (RI016). Prod must wait for it. No controller for four servers |
| S29.6 (#643) Grow rule | Code done | [Runbook](../../docs/runbooks/grow-rule.md), a fourth server joined and left in containers, and CI refuses an autoscaler (PT018). The criterion names the test cluster, but a second server there would be bought |
| S29.7 (#644) Kafka failure drill | Part | One and two lost brokers are tried [on k3d](../issue-330-kafka-valkey/story-record.md) (S27.5). Open: no alert for under-replicated partitions, because nothing exports them, and no drill on a live cluster, because Kafka is off |
| S29.8 (#645) Site-loss runbook | Code done | [Runbook](../../docs/runbooks/site-loss.md) with the records and the order. Open: new servers with new ids (see S29.3), the move of the services to a restored database, and the time of the rebuild from S1.13 (#394), which was not measured |

## E38 Hosting on Contabo (#367)

S38.1 (#749), S38.3 (#751) and S38.5 (#753) are closed.

| Story | State | Reason or next step |
| --- | --- | --- |
| S38.2 (#750) Accounts | Needs live or owner | Grants and the terms of the orders ([open points](../../docs/m-web-closing.md)) |
| S38.4 (#752) Backup layout and alerts | Needs live or owner | Code is merged. The PostgreSQL part is S38.4b |
| S38.4b (#803) PostgreSQL tokens and alerts | Needs live or owner | The names and the layout of the check change with Barman (step 3 of the [switch-on order](../../docs/databases.md#switch-on-order)); the owner makes the tokens |
| S38.5b (#809) Argo CD priority | Possible now | A small change of the add-on `argocd` that restarts Argo CD. Not part of this task's list. The first condition (classes synced in test and prod) must be seen live |
| S38.6 (#754) Failure tests of the data tier | Needs live or owner | The add-on `databases` is off; the loss of its only pod was [tried on k3d](../issue-328-databases-spike/drill-record.md). The failure tests of Kafka and Valkey pass [on k3d](../issue-330-kafka-valkey/story-record.md) |
| S38.7 (#755) Test cluster first, prod two weeks later | Partly done | Both clusters follow `main`. Only k3s and the data services wait two weeks in test; open: that order for the data services (#902, #905) |
| S38.8 (#756) Weekly drill in test | Code done, off | The CronJob of S22.3. Open: the switch and a read-only token for the backups of test. Test does not restore the data of prod |
| S38.9 (#757) Switch of the records, rehearsal | Code done | `standInFor` and `standInTunnel`, off, with the preview guard, and `scripts/site_loss_records.py`, which proves that no record is lost. Open: the live rehearsal with its times |
| S38.10 (#758) Acceptance tests of the first week | Needs live or owner | Steal and load on the real servers. `fio` is needed only before the 12-month term; the monthly term stays until then |
| S38.11 (#759) Capacity and grow alert | Mostly done | The alerts for steal, `NodeCpuSteal`, and for a disk above 70 percent, `NodeDiskGrow`, are here. The requests are checked on every pull request against the same 60 and 70 percent ([budget](../../docs/observability.md#memory)), which is stricter than each week. Proposed: accept that in place of the weekly issue. The alert `RequestsGrow`, the dashboard `Capacity` and the flush time of each disk are built and [off](../../docs/observability.md#capacity): kube-state-metrics must list all pods, and the ClusterRole for it is an owner decision. Open: the fsync latency of etcd itself, which k3s serves only on the node. Nobody gets a message until a receiver is set |
| S38.12 (#760) No AWS left, price scenarios | Mostly done | The ledger prints the three scenarios, all below 125 USD. `scripts/close_out.py references` names each file that still speaks of AWS, against `docs/aws-references.json`. Open: the lines in `AGENTS.md`, which only the owner changes. After that it can become a check of each pull request |

## Accepted drops and changes

The owner accepted them on 2026-12-26 ("use recommended options and best practice ways"). They replace the criteria in [epics.md](epics.md).

1. **S29.5: drop the system-upgrade-controller** (S4.5, #423) and keep the script. Four servers, a few upgrades a year, and one
   privileged component less.
2. **S38.7: replace the two-week wait** of the whole platform by the order that the runbooks have: k3s and data services first in
   test, two weeks, then prod. Other platform changes go through the switch in `values-test.yaml` first.
3. **S38.8: drop the copy of the prod backups on the disk of the test server.** It puts data of prod on test, and R2 with a
   locked second copy already covers the loss of the site.
4. **S29.6: accept the dry run in containers** instead of the test cluster, because a server for a day is paid for a month.
5. **S29.1: close it** with the unit test of the alert.
6. **S38.12: keep only the script against new AWS names.** The table of the old design has no user any more.
7. **S38.10: drop `pg_test_fsync` and `fio` as a gate** if the 12-month term is not wanted soon. They are needed only for that
   decision.
