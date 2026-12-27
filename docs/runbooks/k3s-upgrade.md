# Upgrade k3s

Issue [#642](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/642) (S29.5). Always the test cluster first, then two
weeks of waiting, then prod, one server at a time. One step is at most one minor version.

The system-upgrade-controller of [#423](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/423) is not in the
platform, and the owner accepted that on 2026-12-26. `scripts/k3s_node_ops.py upgrade` does the work on one server: it checks the
checksum of the download, takes a snapshot, keeps the old binary, replaces k3s, restarts it and waits until the node is
`Ready` with the new version. Running pods keep running during the restart of k3s.

## 1. The pull request

1. Read the release notes of k3s and the "Urgent Upgrade Notes" of Kubernetes for the new minor.
2. Change the version, the URL and the checksum in `pulumi/clusters/k3s-pin.json`. The checksum is in
   `sha256sum-amd64.txt` of the k3s release.
3. Change the k3d node image in `platform/versions.yaml` to the same version. The reinstall plan refuses another one
   (RI013). [Platform versions](../platform-versions.md) names the other pins that depend on the Kubernetes version.
4. Add the entry of the upgrade to `platform/k3s-upgrades.yaml`: [the record](../k3s-upgrades.md) with its rules KU001 to KU005.
5. CI installs the whole platform on k3d with the new version. Merge when it is green.
   **The merge changes no server,** but it stops joins in prod: [known limit](#known-limit-joins-after-an-upgrade).

**To Kubernetes 1.35 or later** the servers need cgroup v2, else the kubelet does not start. Ubuntu 24.04 has it. Check it
on each server, with `IMAGE` from [Upgrade one server](#2-upgrade-one-server):

```bash
kubectl debug node/<node> --profile=sysadmin --quiet -i --image="$IMAGE" -- chroot /host stat -fc %T /sys/fs/cgroup
```

It must print `cgroup2fs`.

## 2. Upgrade one server

Run this in a clean checkout of `main` after the merge. `kubectl` needs
[personal kube credentials](../cloudflare-access.md#personal-kube-credentials). In prod open the path through **another**
server than the one you upgrade (`kube-main-2.vilnacrm.com` for main-1).

The image is only a shell that starts `chroot`. It is the one that the platform already pins:

```bash
IMAGE=docker.io/library/python:3.14.10-alpine3.24@sha256:5862d971d1f0ae26b258cefa4e893556b1d3aba81bd2ff30888704ad378bab67
```

```bash
NODE=rehearsal-1
```

1. All servers are `Ready`, and the last [backup inventory](../r2-buckets.md#backup-inventory-and-alerts) is green:

   ```bash
   kubectl get nodes
   ```

2. **Prod only:** move the pods away. Test has one server, so there is nothing to move them to.

   ```bash
   kubectl drain "$NODE" --ignore-daemonsets --delete-emptydir-data --timeout=300s
   ```

3. Copy the script to the server. The two checksums must be equal:

   ```bash
   kubectl debug "node/$NODE" --profile=sysadmin --quiet -i --image="$IMAGE" -- chroot /host sh -c "mkdir -p /usr/local/lib/vilna && head -c $(wc -c < scripts/k3s_node_ops.py) > /usr/local/lib/vilna/k3s_node_ops.py && sha256sum /usr/local/lib/vilna/k3s_node_ops.py" < scripts/k3s_node_ops.py
   ```

   ```bash
   sha256sum scripts/k3s_node_ops.py
   ```

4. Start the upgrade. It runs as a unit of the server, so it goes on when the connection ends:

   ```bash
   kubectl debug "node/$NODE" --profile=sysadmin --quiet -i --image="$IMAGE" -- chroot /host systemd-run --unit=vilna-upgrade --collect python3 -I /usr/local/lib/vilna/k3s_node_ops.py upgrade --pin "$(cat pulumi/clusters/k3s-pin.json)"
   ```

5. Read what it did. The last line must be `<node> is Ready with <new version>`. **Write down the name of the snapshot.**

   ```bash
   kubectl debug "node/$NODE" --profile=sysadmin --quiet -i --image="$IMAGE" -- chroot /host journalctl -u vilna-upgrade -o cat --no-pager
   ```

6. **Prod only:** let pods in again, and wait until every pod runs:

   ```bash
   kubectl uncordon "$NODE"
   ```

7. Delete the debug pods:

   ```bash
   kubectl get pods -o name | grep '^pod/node-debugger-' | xargs -r kubectl delete
   ```

8. Check: `kubectl get --raw /readyz` prints `ok`, the condition `EtcdIsVoter` is `True` for every server
   ([command](etcd-restore-contabo.md#check)), and every Application is `Synced` and `Healthy`. For test this is also on
   `https://status.vilnacrmtest.com`.

**The upgrade stopped halfway,** for example because the server lost power? Run step 4 again. If the new binary is already on the
disk, it only restarts k3s and waits.

## 3. Prod, two weeks later

Go on only if test ran for two weeks with the new version without a problem from it, and the last snapshots of test are in
R2. Tell the others not to merge prod changes during the upgrade. Then do section 2 for main-1, main-2 and main-3, **one
after the other**, with all checks between them. A drained server and a broken one at the same time are two lost servers,
and etcd needs two of three.

**When all three run the new version,** write `prod.done` into [the record](../k3s-upgrades.md) in a pull request on the same
day. Until it is merged, a lost server cannot join again.

**A server is lost in the middle?** Stop the upgrade and go on with [the section below](#a-server-is-lost-in-the-middle-of-the-upgrade).

## A server is lost in the middle of the upgrade

Prod has no reserve then: do not restart, upgrade or drain another server ([node loss](node-loss.md)). First bring the third server back.

1. **Is another server drained or in its upgrade?** Let the upgrade that has started end, then let pods in again: steps 5 and 6 of section 2.
2. **The lost server starts again with its disk:** wait until all three are `Ready`, then go on with the upgrade, also of this server. Stop here.
3. **It is lost for good:** delete its node, step 1 of [Replace the server](node-loss.md#replace-the-server). How it joins again (the steps after
   that) depends on what the two others run (`kubectl get nodes`):

| The two others run | Do |
| --- | --- |
| Both the old version | Revert the pull request of the pin and join the server with the old version. Then merge the pin again, with the record as it was, and go on with the upgrade |
| Both the new version | Write `prod.done`, then join the server with the new version |
| One the old, one the new | No server can join. Upgrade the last old one, as below |

**One old and one new: do not try a join.** With the old pin the plan allows it, because an upgrade writes no boot report and so RI016 does not see the new
version. But the first boot asks the cluster, and stops k3s on the new server with
[exit 5](../k3s-node-bootstrap.md) when the servers have different versions. Was it tried? First delete that node again and merge the pin again,
else section 2 only restarts k3s with the old version.

**So the last old server must be upgraded without a reserve.** The owner decides it: etcd has no majority while k3s restarts there, so the API is away for
some minutes, and running pods go on. Nobody has drilled this. The lost node must be deleted.

1. See in the bucket `backups-etcd` that a snapshot of today is there ([how](etcd-restore-contabo.md#choose-the-snapshot)).
2. Do section 2 for that server **without the drain** in step 2.
3. It is `Ready`: write `prod.done`, then join the lost server with the new version.
4. It does not come back: [restore](etcd-restore-contabo.md#restore) the newest snapshot on the **other** server, which runs the new version, **without**
   `--previous-binary`. The API is away then, so take the full name of the snapshot from the bucket. That loses only minutes, or up to 6 hours if the
   snapshot of the upgrade did not reach R2. The [way back of the whole cluster](#way-back) loses everything since the first upgrade, so take it only
   when this fails too. If `kubectl get nodes` shows the lost server again, because the snapshot is older, delete its node again. The restored cluster also
   lists the last server with the old version, and that stops every join. So first bring that server back: step 8 of the restore, without
   `--previous-binary`.
5. It is back: look at its version with `kubectl get nodes`. It can still be the old one, because the server may have stopped before the new binary was on
   its disk. Then do step 2 again. Only when it shows the new version, write `prod.done` and join the lost server.
6. It is lost for good too: delete its node and stop it in the panel. Then write `prod.done` and replace both servers, **the lowest name first**. Deleting a
   node does not change which server a join uses: the plan takes the first other name with a verified report, also when that server is dead. So
   read `joinServer` before you approve. **Only main-3 is left?** Then this order does not work: see
   [step 9 of the restore](etcd-restore-contabo.md#restore).

**Write `prod.done` without a lost server only when it cannot come back with its old disk:** its node is deleted, the Contabo panel shows it as
stopped, and it comes back only by a reinstall. The plan takes the version in the record for every other server, so an old server that comes back
would be taken for a new one.

## Way back

**One server does not come back, the other two work.** Do not touch the others. The kubelet of the server is down, so this
goes through the rescue system. The upgrade kept the old binary:

1. Through another server: `kubectl delete node <node>`.
2. Steps 2 to 4 of [Restore etcd](etcd-restore-contabo.md#restore) on the broken server, then:

   ```bash
   chroot /mnt python3 -I /usr/local/lib/vilna/k3s_node_ops.py schedule rejoin --server <WireGuard address of a good server> --previous-binary <old version>
   ```

3. Unmount and boot normally. The server joins again with the old version. This works as long as not every server has the
   new version.

**The whole cluster must go back,** or test does not come back: a newer etcd state does not run with an older k3s. Restore
the snapshot from before the upgrade, with the old binary: [Restore etcd](etcd-restore-contabo.md#restore), with
`--previous-binary <old version>`, for example `v1.34.13+k3s1`, at the end of the command in step 6 and in step 8. A server that
you had not upgraded keeps its binary; one whose kept binary has another version is refused. The snapshot is the
`pre-upgrade-<old version>-<node>-<unix time>` of the first server that you upgraded. **Everything that changed in the
cluster after that snapshot is lost.** Argo CD brings back what is in git.

**A server that was reinstalled after the upgrade has no old binary,** so `--previous-binary` is refused there. Do the restore on a server that was
upgraded, not reinstalled. After it, [replace](node-loss.md#replace-the-server) the reinstalled one once more in place of step 8, when the
pull request below is merged: it gets the old version, and with it a boot report that is right again. **Were two or three servers
reinstalled since the upgrade?** Then the plan refuses this join, because the report of the other one still names the new version (RI016), or no server has the
old binary. [Rebuild from git](../k3s-node-bootstrap.md#rebuilding-the-main-cluster) instead. **It wipes every server, also the data on their disks.** Databases come back only from
their backups ([PostgreSQL](postgres-restore.md)), so check those first.

Then revert the pull request of section 1, and take the whole `prod` of the new version out of the record **in the same pull request**.
Otherwise the plan believes that the servers run the new version as soon as the pin is raised again.

## Known limit: joins after an upgrade

RI016 allows a join only when the pin equals the k3s version of every other server: that of its last boot report, or a newer
one with `prod.done` in [the record](../k3s-upgrades.md). So a lost prod server cannot be reinstalled as a `join`:

- **From the merge of the pin until prod is upgraded,** also during the two weeks of waiting. Remedy: revert the pull request
  of the pin, join the server, then merge the pin again.
- **After prod is upgraded, until `prod.done` is written.** Remedy: write it, but only when `kubectl get nodes` shows the new
  version for every other server and the lost one cannot come back with its old disk.
- **When a server was lost in the middle of the upgrade.** Remedy: [the section above](#a-server-is-lost-in-the-middle-of-the-upgrade).

Test is not affected, because its one server is always an `init`.

## What is proven

[Drill record](../../specs/issue-332-k3s-operations/drill-record.md), drills F and G, on 2026-12-23: three servers from v1.34.13+k3s1 to
v1.35.12+k3s1 with these commands, the way back of the whole cluster, and the way back of one server that did not start.
In containers. **Only a live drill can prove:** the download and the debug pod on a real server, the drain of the real
prod pods, and the time.
