# Loss of one server

Issue [#640](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/640) (S29.3). Prod has three servers. It
keeps running with two. Test has one server: if it is lost, go to [Test](#test).

**Two or three prod servers are down:** the API does not answer and nothing can be moved. Do not taint anything. Start the
servers in the panel, and if that does not help, [restore etcd](etcd-restore-contabo.md).

`kubectl` needs [personal kube credentials](../cloudflare-access.md#personal-kube-credentials) and the path through a server
that lives, for example `kube-main-2.vilnacrm.com`.

## What happens without you

| After | What |
| --- | --- |
| 0 s | The Cloudflare tunnels and the Services still try the pods of the lost server for some seconds |
| about 50 s | The node is `NotReady`, and Services stop sending requests to its pods |
| about 6 min | The pods of Deployments start on another server, also those of the edge and of the tunnel. They tolerate a lost node for 300 s |
| never | Pods with a volume or of a StatefulSet. Kubernetes cannot know if the server still writes, so a human must say it |

The edge and the tunnel have two pods on two servers, so the site stays up. For these minutes it has only one of each. A
tolerance of 30 seconds makes that shorter, but restarts both once, so it comes with a pull request of its own
([status](../../specs/issue-307-k8s-native-platform/e22-e29-e38-status.md), S29.3).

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
   another server.**

**The taint was set and the server still runs?** Remove it at once, and look for two running copies of a pod:

```bash
kubectl taint nodes <node> node.kubernetes.io/out-of-service=nodeshutdown:NoExecute-
```

## The server comes back

Start it in the panel, wait until `kubectl get nodes` shows it `Ready`, then remove the taint with the command above. It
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
3. Before you approve, read `joinServer` in the plan. It must be a server that lives. The plan takes the first server by name
   that has a verified report, and does not know which one is lost.
4. If RI016 refuses the join, the pin differs from the k3s version in the last reports. The cause and the remedy are in
   [Upgrade k3s](k3s-upgrade.md#known-limit-joins-after-an-upgrade).
5. **A new server with another id cannot take the place today.** Ask Contabo to repair the server under the same id. A changed
   `importId` replaces a protected server in the Pulumi state, and the preview guard refuses that for every server. It needs a
   reviewed procedure that first takes the lost server out of the state. That procedure is not written; until then prod
   stays on two servers.
6. A pod with a local volume waits until a person deletes its volume claim. Then it starts empty and copies the data from the
   other members: [Kafka](../kafka.md#recovery). If the primary of the Valkey history was lost,
   [promote the replica](../valkey.md#promote-the-history) first. For PostgreSQL see the pull request
   [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905) (`docs/databases.md`).

## Test

Test is one server. If it is lost, nobody but us sees it. Reinstall it with `role: init` and the next generation
([bootstrap](../k3s-node-bootstrap.md#rollout-order)), and everything comes back from git. If prod just moved to test
([Site loss](site-loss.md)), it is not test any more: use prod's rules.

## Data pods: one per server

PostgreSQL, Kafka and Valkey must never have two pods on one server, else one lost server takes the majority. The
add-ons Kafka and Valkey, and the open pull request for PostgreSQL, demand it with a required anti-affinity (`kubernetes.io/hostname`) and test it in the render. To see it:

```bash
kubectl get pods -n databases -o wide
```

## What is proven

[Drill record](../../specs/issue-332-k3s-operations/drill-record.md), drill E, on 2026-12-23: a server killed, its pods moved
with and without the taint, a replacement joined under the same name. In containers, with the k3s of prod. **Only a live
drill can prove** (S29.4, [#641](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/641)): the time until the
real site answers again, the tunnel and the edge on real servers, and the data services under load.
