# Loss of one server

Issue [#640](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/640) (S29.3). Prod has three servers. It
keeps running with two. Test has one server: if it is lost, go to [Test](#test).

**Two or three prod servers are down:** the API does not answer and nothing can be moved. Do not taint anything. Start the
servers in the panel, but **not one that was away before and that a case of
[the list](#the-server-comes-back) fits**: it stays off for now. If that does not help, [restore etcd](etcd-restore-contabo.md).

`kubectl` needs [personal kube credentials](../cloudflare-access.md#personal-kube-credentials) and the path through a server
that lives, for example `kube-main-2.vilnacrm.com`.

## What happens without you

| After | What |
| --- | --- |
| 0 s | The Cloudflare tunnels and the Services still try the pods of the lost server for some seconds |
| about 50 s | The node is `NotReady`, and Services stop sending requests to its pods |
| about 1.5 min | The edge and the tunnel start their second pod on the third server. They tolerate a lost node for 30 s |
| about 6 min | The pods of all other Deployments start on another server. They tolerate a lost node for 300 s |
| never | Pods with a volume or of a StatefulSet. Kubernetes cannot know if the server still writes, so a human must say it |

The edge and the tunnel have two pods on two servers, so the site stays up. Until
then it has only one of each. The times are computed from the settings; the drill of S29.4 measures them. The one server of test
keeps the 300 s, because a pod has no other place there.

Known gap: k3s runs **one** CoreDNS pod. If it was on the lost server, no pod of the cluster resolves names until it
starts elsewhere. That is one more reason not to wait for the 6 minutes.

## Steps

1. **Look.** Which node, and does the API answer?

   ```bash
   kubectl get nodes
   ```

   ```bash
   kubectl get pods -A -o wide --field-selector spec.nodeName=<node>
   ```

2. **Look at the server in the Contabo panel.** If it runs and only the network is gone, wait for the network or restart
   the server there. After a restart it comes back by itself. Then stop here.
3. **Stop it in the panel, and see that the panel says it is stopped.** This is the step that a human confirms. While the
   server can still run, its pods can still write.
4. Only now set the taint. It tells Kubernetes that the server is off, and all its pods move at once:

   ```bash
   kubectl taint nodes <node> node.kubernetes.io/out-of-service=nodeshutdown:NoExecute
   ```

5. Check that nothing hangs. A data pod whose volume is on the local disk of the lost server stays `Pending`: its data
   is on that disk. The other members of the data service work without it.

   ```bash
   kubectl get pods -A --field-selector status.phase=Pending
   ```

6. Check the site: `make edge-tls-probe HOST=vilnacrm.com WAF=1`.
7. Server back, or lost for good? Continue below. Until then prod has no reserve: **do not restart, upgrade or drain
   another server.** What to do during an upgrade is in [Upgrade k3s](k3s-upgrade.md#a-server-is-lost-in-the-middle-of-the-upgrade).

**The taint was set and the server still runs?** Remove it at once, and look for two running copies of a pod:

```bash
kubectl taint nodes <node> node.kubernetes.io/out-of-service=nodeshutdown:NoExecute-
```

## The server comes back

**Look before you start it.** Was the whole cluster taken back to the old k3s version while it was away, or is that being done? Then the list does not
apply: do [Way back](k3s-upgrade.md#way-back) for this server too. Its step 8 needs `--previous-binary`, also here, and only a server without an old
k3s is replaced. In every other situation the first case that fits counts:

1. `prod.done` was written in [the record](../k3s-upgrades.md) while it was away, and it still has the older version, or you cannot tell, because
   its node was deleted or the API does not answer? Do not start it, also not for a restore: [replace it](#replace-the-server).
2. etcd was restored while it was away? Do not just start it: do step 8 of [Restore etcd](etcd-restore-contabo.md#restore). Its disk is kept,
   also when its node was deleted. The snapshot can hold the taint, so step 8 ends with a look at it.
3. Its node was deleted? Do not start it, [replace it](#replace-the-server).

None of these: start it in the panel, wait until `kubectl get nodes` shows it `Ready`, then remove the taint with the command above. It
stays on the node otherwise, and no pod starts there. etcd catches up by itself.

## Replace the server

For a server whose disk or hardware is lost. It gets the same name and the same place.

1. Remove the node. This also removes its etcd member, and a taint goes with it:

   ```bash
   kubectl delete node <node>
   ```

2. Reinstall it with a reviewed pull request: `generation` + 1, `role: join` and `previousMemberRemoved` with the same
   number. The steps are in
   [Re-joining a former member](../k3s-node-bootstrap.md#re-joining-a-former-member-generation-2-or-later). For main-1
   too the role is `join`, because the cluster lives.
3. Before you approve, read `joinServer` in the plan. It must be a server that lives. The only exception is step 9 of
   [Restore etcd](etcd-restore-contabo.md#restore), when only main-3 is left. The plan takes the first server by name
   that has a verified report, and does not know which one is lost.
   The plan also does not ask the servers for their version: `kubectl get nodes` must show the version of the pin for every other server.
   Otherwise the first boot stops k3s on the new server, after its disk was wiped.
4. If RI016 refuses the join, the pin differs from the k3s version of another server. The cause and the remedy are in
   [Upgrade k3s](k3s-upgrade.md#known-limit-joins-after-an-upgrade).
5. **A new server with another id cannot take the place today.** Ask Contabo to repair the server under the same id. A changed
   `importId` replaces a protected server in the Pulumi state, and the preview guard refuses that for every server. It needs a
   reviewed procedure that first takes the lost server out of the state. That procedure is not written; until then prod
   stays on two servers.
6. A pod with a local volume waits until a person deletes its volume claim. Then it starts empty and copies the data from the
   other members: [Kafka](../kafka.md#recovery). If the primary of the Valkey history was lost,
   [promote the replica](../valkey.md#promote-the-history) first. PostgreSQL does it alike; the
   commands are in [In-cluster databases](../databases.md#scale-out-path).

## Test

Test is one server. If it is lost, nobody but us sees it. Reinstall it with `role: init` and the next generation
([bootstrap](../k3s-node-bootstrap.md#rollout-order)), and everything comes back from git. If prod just moved to test
([Site loss](site-loss.md)), it is not test any more: use prod's rules.

## Data pods: one per server

PostgreSQL, Kafka and Valkey must never have two pods on one server, else one lost server takes the majority. The
three add-ons demand it with a required anti-affinity (`kubernetes.io/hostname`) and test it in the render. To see it:

```bash
kubectl get pods -n databases -o wide
```

## What is proven

[Drill record](../../specs/issue-332-k3s-operations/drill-record.md), drill E, on 2026-12-23: a server killed, its pods moved
with and without the taint, a replacement joined under the same name. In containers, with the k3s of prod. **Only a live
drill can prove** (S29.4, [#641](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/641)): the time until the
real site answers again, the tunnel and the edge on real servers, and the data services under load.
