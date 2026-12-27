# Grow the prod cluster

Issue [#643](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/643) (S29.6). Nothing grows by itself: there is no
autoscaler for servers, and CI refuses one in every add-on (PT018 in [Platform tree](../platform-tree.md)). More capacity is a
reviewed change that costs money, so `@Kravalg` decides it.

## When

One server must be able to fail. So look at the requests against the capacity of **two** servers. Grow when one of these holds
for a week (NFR-41):

| Limit | Value |
| --- | --- |
| Memory requests | above 60 % of two servers |
| CPU requests | above 70 % of two servers |
| A disk | above 70 % full |
| CPU steal | above 5 to 10 %: more of the same servers does not help; ask Contabo or change the region |

```bash
kubectl describe nodes | grep -A 8 'Allocated resources'
```

`NodeCpuSteal`, `NodeMemoryLow` and `NodeDiskLow` report a node that is short of something now, and `NodeDiskGrow` a disk above
70 %. The requests need no weekly check: `make test-platform-tenancy` refuses every pull request that would lift them above these
limits ([numbers](../observability.md#memory)). So when a new add-on or service does not fit, first look for a pod that
requests far more than it uses. That is cheaper. The same limits as an alert on the live cluster, `RequestsGrow`, are built and
[off](../observability.md#capacity).

## Which way

| | Cloud VPS 12 instead of VPS 8 | A fourth VPS 8 |
| --- | --- | --- |
| Good for | Memory or CPU of one big pod, data pods | Many small pods |
| etcd | Stays at three voters | Four voters tolerate one lost server, **the same as three**. A fourth server gives room, not safety |
| Work | One server after another is replaced | One new server |
| Cost | Three upgrades | 17.00 EUR net a month (VPS 8, monthly term), and the limit of four servers must go up |

**Recommended: VPS 12.** It keeps three voters, three addresses and all policies.

Check the money first. The cap is 125 USD a month for everything:

```bash
uv run python scripts/contabo_cost_ledger.py
```

It calculates with the servers and the price in the repository. Put the new price or number there first, in the same pull
request, so that the ledger test proves the cap. On 2026-12-23 the worst case is 112.91 USD of 125 USD for four servers, so
**a fifth VPS 8 does not fit under the cap** without a new decision.

## Way 1: VPS 12

`productId` cannot do it: the Contabo provider ignores a change of it ([facts](../contabo-provider.md#provider-facts-p1-to-p6)).

1. `@Kravalg` reads in the Contabo panel what the upgrade of one server does: does it keep the disk, the address and the id?
   This is not known. **If it gives another id, stop here:** a server with a new id cannot take the place of the old one today
   ([Replace the server](node-loss.md#replace-the-server), step 5).
2. Start with a server that is not the leader of a data service. Move its pods away:

   ```bash
   kubectl drain <node> --ignore-daemonsets --delete-emptydir-data --timeout=300s
   ```

3. Upgrade it in the panel.
   - It keeps the disk: it boots and is `Ready` again. `kubectl uncordon <node>`.
   - It comes empty, with the same id: [Replace the server](node-loss.md#replace-the-server).
4. Wait until the data services have copied everything and every server is an etcd voter
   ([command](etcd-restore-contabo.md#check)). Only then the next server.
5. Change `productId` in `pulumi/clusters/Pulumi.main.yaml` and the price in the ledger. The preview must show no create, delete
   or replace of a server.

## Way 2: a fourth server

`main-4` with `10.89.0.4`. Every place that knows the servers by name or address:

| Where | Change |
| --- | --- |
| `scripts/contabo_preapply_guard.py` | `MAX_NODES` and the number of creates of `main`. Both are limits that the owner decided, so this needs their approval |
| `pulumi/clusters/cluster-secrets.json`, `.github/workflows/contabo-pulumi.yml` | The secret `CONTABO_WG_PRIVATE_KEY_MAIN_4`, in both |
| `make cluster-secrets-generate ENV=prod ESCROW_DIR=<dir>` | The owner makes the WireGuard key and gets the public key ([Cluster secrets](../cluster-secrets.md)) |
| `pulumi/clusters/Pulumi.main.yaml` | The node with `wireguardIp` and `wireguardPublicKey`, first without `reinstall` |
| `platform/addons/*/values-prod.yaml` | `10.89.0.4/32` in every `apiServer.cidrs` |
| `platform/tenancy/values.yaml` | The public address in `cluster.nodeCidrs` |

1. Pull request with all of it. `/pulumi prod preview` shows one create of a server, its tunnel and the firewall with one more
   peer. The approval of the apply orders the server, and from then it costs money.
2. **The three old servers do not know the new peer yet.** `wg0.conf` is written only at the first boot. Reinstall main-1 to main-3
   one after the other, each as a re-join ([how](node-loss.md#replace-the-server)), or decide on a way to add a peer without it.
   This is the reason why way 2 is much more work.
3. Second pull request: `reinstall: {generation: 1, role: join}` for main-4 ([Rollout order](../k3s-node-bootstrap.md#rollout-order)).
4. Check: four servers `Ready`, `EtcdIsVoter` is `True` for all, `make contabo-network-check` shows everything filtered.

**Take it out again:** drain it, stop it in the panel, `kubectl delete node main-4`, then remove it from all places above. A
cancelled server is paid until the end of its term. The Pulumi guard refuses the delete of a server, so the removal is an owner
operation of its own.

## What is proven

[Drill record](../../specs/issue-332-k3s-operations/drill-record.md), drill E, on 2026-12-23: a fourth server joined with the
existing token and left cleanly, in containers. `make test-platform-tenancy` refuses an autoscaler. **Only a live run can prove:** what
Contabo does in an upgrade to VPS 12, and the new WireGuard peer on running servers.
