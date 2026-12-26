# Runbooks

What to do when something is broken, or about to be changed in a way that can break it. Issue
[#605](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/605) (S22.4). `make test-runbooks` checks this page and every
link and command in this folder. It also prints what was never tried live.

## Inventory

After a drill or a real incident write the date here in the same pull request that corrects the runbook. **Live** means a
server of Contabo or the real Cloudflare zone. **Lab** means containers. A lab drill does not prove a time.

| Runbook | Where | Owner | Last live drill | Last lab drill |
| --- | --- | --- | --- | --- |
| Node loss | [node-loss.md](node-loss.md) | `@Kravalg` | never | 2026-12-23 |
| etcd restore | [etcd-restore-contabo.md](etcd-restore-contabo.md) | `@Kravalg` | never | 2026-12-23 |
| Site loss | [site-loss.md](site-loss.md) | `@Kravalg` | never | never |
| k3s upgrade | [k3s-upgrade.md](k3s-upgrade.md) | `@Kravalg` | never | 2026-12-23 |
| Grow rule | [grow-rule.md](grow-rule.md) | `@Kravalg` | never | 2026-12-23 |
| PostgreSQL restore | [postgresql-restore.md](postgresql-restore.md) | `@Kravalg` | never | 2026-12-23 |
| Failed certificate | [failed-certificate.md](failed-certificate.md) | `@Kravalg` | never | never |
| Promote, hold and roll back | [release.md](release.md) | `@Kravalg` | never | never |
| Stuck or out-of-sync application | [stuck-application.md](stuck-application.md) | `@Kravalg` | never | never |
| Break-glass access | [cloudflare-access.md](../cloudflare-access.md#break-glass-drill-access-or-cloudflare-unavailable) | `@Kravalg` | never | never |
| Sealing key custody and rotation | [cluster-secrets.md](../cluster-secrets.md#custody-record) | `@Kravalg` | never | never |
| First-serve rollback | [release-drills.md](../release-drills.md#drill-3-rollback-during-a-canary) | `@Kravalg` | never | never |
| Close-out | [m-web-closing.md](../m-web-closing.md) | `@Kravalg` | never | never |
| Kafka restore | not written: comes with `docs/kafka.md` of #902 | `@Kravalg` | never | never |
| Client install | [client-install.md](../client-install.md) | `@Kravalg` | never | 2026-12-23 |
| etcd restore, cluster of a client | [etcd-restore.md](etcd-restore.md) | `@Kravalg` | never | never |
| Sealing key, cluster of a client | [sealing-key.md](sealing-key.md) | `@Kravalg` | never | never |

## Which one

| You see | Go to |
| --- | --- |
| One prod server is `NotReady` | [Node loss](node-loss.md) |
| The Kubernetes API of prod does not answer at all | [etcd restore](etcd-restore-contabo.md), its first table |
| All of prod is gone, and Contabo has no end time | [Site loss](site-loss.md) |
| The admin hostnames do not answer, the site does | [Break-glass access](../cloudflare-access.md#break-glass-drill-access-or-cloudflare-unavailable) |
| A certificate has failed or runs out | [Failed certificate](failed-certificate.md) |
| A release is bad, must not go, or does not go | [Release](release.md) |
| An alert about Argo CD, or a merged change does not arrive | [Stuck application](stuck-application.md) |
| Data is missing in a database | [PostgreSQL restore](postgresql-restore.md) |

Access to the clusters for daily work: [Kube access](../kube-access.md).
