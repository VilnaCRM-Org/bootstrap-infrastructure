# Restore etcd on our Contabo servers

Issue [#639](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/639) (S29.2). etcd holds every
Kubernetes object of a cluster. k3s writes a snapshot every 6 hours to R2 and to the disk of each server, so a restore
loses at most 6 hours of cluster state. This page is for our servers `main-*` and `rehearsal-1`. The cluster of a client has
another way in and [another page](etcd-restore.md).

Nobody has a shell on a server. The restore therefore goes through the Contabo rescue system: there you leave a job on
the disk with `scripts/k3s_node_ops.py`, and the server runs it once at its next boot, before k3s.

## Is this the right runbook?

| Situation | Do |
| --- | --- |
| One of the three prod servers is down, the API answers | [Node loss](node-loss.md). **Do not restore** |
| Two or three prod servers are down, but their disks are good | Start the servers again, but not one that was away before and that a case of [the list](node-loss.md#the-server-comes-back) fits. etcd continues with the state it had. Restore only if they do not come back |
| Two or three prod servers are lost, or etcd is damaged on them | This runbook |
| A bad upgrade | [Upgrade k3s, way back](k3s-upgrade.md#way-back) |
| Somebody deleted objects | Usually **not** this runbook. Everything of the platform and of the services comes back from git through Argo CD. A restore turns the whole cluster back |
| Everything is lost, and nothing lives only in the cluster | A rebuild from git needs no snapshot and no rescue system: [Rebuilding the main cluster](../k3s-node-bootstrap.md#rebuilding-the-main-cluster) with the next number in `clusterRebuild` |

Today everything in the clusters comes from git and from the secrets in GitHub. So **for a total loss the rebuild from
git is the first choice.** The restore is for state that git does not have.

A snapshot holds the Secrets of the cluster. Never download one to a workstation and never attach one to an issue.

## What you need

- The owner account of the Contabo panel. Read the
  [break-glass drill](../cloudflare-access.md#break-glass-drill-access-or-cloudflare-unavailable) first: it describes the
  rescue system and the VNC console.
- [Personal kube credentials](../cloudflare-access.md#personal-kube-credentials) for the checks at the end.
- The k3s version of the snapshot. A server restores with the k3s that is installed on it, and that must not be older than
  the k3s that wrote the snapshot.

The join token does not change (`K3S_CLUSTER_TOKEN`), so a reinstalled server can read the old snapshots.

## Choose the snapshot

Snapshots are named `etcd-snapshot-<node>-<unix time>`. The newest one before the damage is the right one. Any server
can restore the snapshot of any other server of the same cluster.

- In the Cloudflare dashboard: R2, bucket `backups-etcd`, folder `main/` (test: `backups-etcd-rehearsal`, folder
  `rehearsal/`). The unix time in the name is the time of the snapshot: `date -u -d @<unix time>`.
- `R2 Backup Inventory` in GitHub Actions shows only how old the newest one is.
- On the disk of a server, when R2 is not reachable: the command `snapshots` in step 5 below.

## Restore

Do steps 1 to 7 on **one** server with a good disk: main-1 if it is alive, else main-2, because a reinstalled server joins the
first one by name. **All other servers must be off or in the rescue system until step 8.** An old server that runs k3s
next to the restored one is a second cluster with the same name.

**Do you take the whole cluster back to the old k3s version?** Then do not leave out a server because of its version: one that still has the old version is
as good as the others, and its disk can be the only good one. Follow [Way back](k3s-upgrade.md#way-back), with `--previous-binary` in steps 6 and 8.

**In every other restore, leave out a server that was away when `prod.done` was written** and still has the older version, or you cannot tell (case 1 of
[the list](node-loss.md#the-server-comes-back)): do not restore on it and do not do step 8 there. It goes to step 9. Is no other
good disk left? Then [rebuild from git](../k3s-node-bootstrap.md#rebuilding-the-main-cluster). That wipes every server.

1. In the Contabo panel stop the other servers of the cluster.
2. Start the rescue system of the chosen server, open its VNC console and log in.
3. Mount the disk. Take the root partition that `lsblk` shows:

   ```bash
   mount /dev/sda1 /mnt
   ```

4. Copy the script to the disk. `<commit>` is a commit of `main` that you have read. Compare the checksum with the one
   that `sha256sum scripts/k3s_node_ops.py` prints in a clean checkout of the same commit:

   ```bash
   mkdir -p /mnt/usr/local/lib/vilna
   ```

   ```bash
   curl -fsSL -o /mnt/usr/local/lib/vilna/k3s_node_ops.py https://raw.githubusercontent.com/VilnaCRM-Org/bootstrap-infrastructure/<commit>/scripts/k3s_node_ops.py
   ```

   ```bash
   sha256sum /mnt/usr/local/lib/vilna/k3s_node_ops.py
   ```

5. Only if you need a snapshot from the disk: list them, newest first.

   ```bash
   chroot /mnt python3 -I /usr/local/lib/vilna/k3s_node_ops.py snapshots
   ```

6. Schedule the restore. With `--source disk` it takes the file from the disk instead of R2.

   ```bash
   chroot /mnt python3 -I /usr/local/lib/vilna/k3s_node_ops.py schedule restore --snapshot <name>
   ```

   It answers `restore of main-1 runs at the next boot, before k3s`.
7. Unmount and leave the rescue system from the panel, so that the server boots normally:

   ```bash
   umount /mnt
   ```

   The console shows `restored; this node is now the only etcd member` and `job done, k3s starts now`. The API answers
   shortly after.
8. The other servers. A server with a good disk joins again with its old disk: do steps 2 to 4 there, then

   ```bash
   chroot /mnt python3 -I /usr/local/lib/vilna/k3s_node_ops.py schedule rejoin --server <WireGuard address of the restored server>
   ```

   and step 7. The address is `wireguardIp` in `pulumi/clusters/Pulumi.main.yaml`. The old datastore is renamed, not
   deleted. One server at a time: the next one starts when the last one is `Ready`. Then take away
   the taint of [a lost node](node-loss.md), which the snapshot can bring back; `not found` is right too. Else no pod starts there:

   ```bash
   kubectl taint nodes <node> node.kubernetes.io/out-of-service=nodeshutdown:NoExecute-
   ```

   **Without this step an old server does
   not start:** k3s stops with a cluster ID mismatch.
9. A server that is lost for good, or left out above: [replace it](node-loss.md#replace-the-server), the lowest name first. **Only main-3 is
   left, and main-1 and main-2 are both lost?** The plan sends each of the two to the other one, so the first join fails. Repair one of
   the two if you can. Else there is a way that follows from the code of the plan, and that nobody has drilled. The owner decides it:
   1. Reinstall main-1. **Only for this one reinstall** the plan is approved although its `joinServer`, main-2, is dead: both disks are lost, so
      nothing more can be lost there. main-1 cannot join, but the plan does not count it as a member any more.
   2. Reinstall main-2. Go on only if `joinServer` in the plan is main-3.
   3. When main-2 is verified: `kubectl delete node main-1` if it is listed, then reinstall main-1 with the next generation. It joins main-2.

   The last way is to rebuild from git. **That wipes every server, also main-3, the last one that lives,** so take a snapshot and
   check the backups of the databases first.

## A corrupt snapshot

The job fails and k3s stays down. The server does not start with half a state. The console and
`journalctl -u vilna-node-ops` show `node-ops: cluster-reset failed`, and the output of k3s is in
`/var/log/vilna-node-ops.log` on the server.

**Take the snapshot before it:** go to the rescue system again and repeat step 6 with the previous name. The new job
replaces the failed one. If the snapshots in R2 are all bad, use one from the disk with `--source disk`.

To give up and start k3s with what was on the disk, remove the job:

```bash
chroot /mnt python3 -I /usr/local/lib/vilna/k3s_node_ops.py cancel
```

Do this only if the failed restore did not begin, for example because the download failed. Otherwise the datastore can be
incomplete. **Never do it after a job with `--previous-binary`:** the old k3s is already in place and does not run with the newer
datastore. Schedule another snapshot instead.

**A server that already joined again once** has its older snapshots in
`/var/lib/rancher/k3s/server/db-before-rejoin-<unix time>/snapshots`. To use one with `--source disk`, first copy it:

```bash
mkdir -p /mnt/var/lib/rancher/k3s/server/db/snapshots
```

```bash
cp /mnt/var/lib/rancher/k3s/server/db-before-rejoin-<unix time>/snapshots/<name> /mnt/var/lib/rancher/k3s/server/db/snapshots/
```

## Check

| Check | Must be seen |
| --- | --- |
| `kubectl get nodes` | Every server `Ready`. For about a minute after the restore the others show the state of the snapshot, also when they are off |
| `kubectl get nodes -o custom-columns='NAME:.metadata.name,VOTER:.status.conditions[?(@.type=="EtcdIsVoter")].status'` | `True` for every server |
| `kubectl get --raw /readyz` | `ok` |
| `kubectl get applications -n argocd` | Every Application `Synced` and `Healthy` after some minutes. Argo CD brings back what is newer in git |
| `kubectl get nodes` shows `SchedulingDisabled` | The node was drained when the snapshot was made: `kubectl uncordon <node>` |
| `make edge-tls-probe HOST=vilnacrm.com WAF=1` | The site answers |
| `R2 Backup Inventory` after the next 0, 6, 12 or 18 o'clock UTC | A new snapshot |

The databases are on the local disks and not in etcd. After a restore on a server whose disk is lost, restore them too:
[PostgreSQL restore](postgres-restore.md).

## Practise it on test

Test has one server, so a drill stops test for some minutes and hurts nobody. The steps are the same with the bucket
`backups-etcd-rehearsal` and the server `rehearsal-1`, without steps 1, 8 and 9. Create a ConfigMap before and another
one after the snapshot; after the restore the first must be there and the second must not. Then write the date into the
[inventory](README.md).

## What is proven

[Drill record](../../specs/issue-332-k3s-operations/drill-record.md), drills A to D, on 2026-12-23 with the k3s version and the k3s
configuration of prod, in containers. Quorum lost, one server dead, a truncated snapshot and empty new hardware were all
tried. **Only a live drill can prove:** the Contabo rescue system with this script, the restore from the real R2 bucket
with the real token, and the time on the real servers.
