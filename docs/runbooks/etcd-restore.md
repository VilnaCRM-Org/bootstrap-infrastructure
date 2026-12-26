# Restore the cluster state from an etcd snapshot

For the k3s cluster of a client, with embedded etcd (S23.5). Our own servers have no shell and
therefore another runbook. Other distributions have their own way; only the first two sections
apply to them.

**Not exercised yet.** The commands come from the documentation of k3s. Try them on a scratch server
before you need them.

## What a snapshot is

It holds every object of Kubernetes, including all Secrets. It does **not** hold the data in
volumes: databases have their own backups. Treat a snapshot like a password.

A snapshot is useless without the server token of the cluster, because k3s encrypts parts of the
data with it. Keep the token (`/var/lib/rancher/k3s/server/token`) outside the cluster, apart from
the snapshots.

## Before you need it

- Take snapshots on a schedule and store them outside the cluster. k3s does both with
  `--etcd-snapshot-schedule-cron` and the `--etcd-s3` options, for any S3 store.
- Look once a week that the newest one is recent and not empty.

## Restore

Restore only when the cluster has lost its quorum or its state is damaged. If one of three servers
is broken, replace that server instead.

1. Stop k3s on **every** server:

   ```bash
   sudo systemctl stop k3s
   ```

2. On one server, put the snapshot into a file and check that it is not empty. Take the newest one
   from before the damage. Then restore it:

   ```bash
   sudo k3s server --cluster-reset --cluster-reset-restore-path=/root/snapshot --token-file=/root/server-token
   ```

   It ends with a message that the cluster can be started again without `--cluster-reset`.
   k3s keeps the old state beside the new one.

3. If it reports a hash or a corrupt file, the snapshot is damaged. Take the previous one and repeat
   step 2. Never use `--skip-hash-check`.

4. Start the server and wait until it is ready:

   ```bash
   sudo systemctl start k3s
   ```

   ```bash
   sudo k3s kubectl get nodes
   ```

5. On each other server, move the old state away and start k3s. It joins again and copies the state:

   ```bash
   sudo mv /var/lib/rancher/k3s/server/db /var/lib/rancher/k3s/server/db.before-restore
   ```

   ```bash
   sudo systemctl start k3s
   ```

## Check

- All nodes are `Ready`.
- `kubectl get pods -A` shows no pod that keeps restarting. Pods made after the snapshot are gone.
- Every Secret made by Sealed Secrets exists. If not, look at the
  [sealing key](sealing-key.md).
- Every host answers.
- Delete `/root/snapshot`, `/root/server-token` and the old state a week later.
