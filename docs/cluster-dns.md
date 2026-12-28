# Second CoreDNS pod

k3s starts one pod of CoreDNS. When its server is lost, no pod of the cluster finds a name until Kubernetes has moved it, which takes
more than five minutes. The add-on `platform/addons/cluster-dns` keeps two pods, on two servers. It is on in prod and off in test, which
has one server.

It adds two objects to `kube-system` and changes no file of k3s:

- An autoscaler with the fixed number 2. The manifest of k3s names no number of pods, so k3s never sets it back, and the
  autoscaler puts it right within seconds if somebody changes it. It works without metrics.
- A disruption budget. The drain of a server waits until the other pod answers.

The manifest of k3s itself puts the two pods on different servers.

Two other ways were rejected. A file in `/var/lib/rancher/k3s/server/manifests` is overwritten at each start of k3s. Turning off the
CoreDNS of k3s for one of our own would stop the names of the whole cluster at the change.

## Check it

```bash
kubectl -n kube-system get pods -l k8s-app=kube-dns -o wide
```

Two pods must be `Running`, on two servers.

## Way back

1. `enabled: false` in `values-prod.yaml`.
2. A manual sync of the Application `cluster-dns` with prune ([Turn it off](platform-tree.md#turn-it-off), step 2). Argo CD does not
   remove the last objects of an add-on by itself, and while the autoscaler stays, it sets CoreDNS back to two pods.
3. Both pods stay until somebody scales them down:

   ```bash
   kubectl -n kube-system scale deployment coredns --replicas=1
   ```

## What is proven

On 2026-12-28, on three k3s servers in containers:

| Test | Result |
| --- | --- |
| Restart of k3s on every server | Two pods |
| Upgrade of the three servers, one by one, from v1.33.6 to v1.34.13, with a new version of CoreDNS | Two pods of the new version. A client that asked every second lost no answer |
| A server with a CoreDNS pod killed | 12 of 83 questions failed, the last one 65 seconds after the loss |
| The same with one pod | All 90 questions failed until the end of the test, 2 minutes later |

So a lost server still costs some answers in the first minute: Kubernetes needs that long to see the loss.
