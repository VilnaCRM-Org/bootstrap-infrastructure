# Live drills

The drills that only a person with the accounts can do, in the order to do them. This page is made from
[live-drills.json](live-drills.json) with `uv run python scripts/live_drill.py page`; change the catalog, not this page. **None of them has
been done yet.** Times without a record are estimates.

- **One sitting on test:** the drills 1 to 7, in about 4 hours. 8 and 9 need the databases of
  [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905). 10 and 11 touch prod and come last, at a quiet hour.
- **See a drill, nothing runs:** `uv run python scripts/live_drill.py run <drill>`
- **Do it:** `uv run python scripts/live_drill.py run <drill> --go --record <new file> --set kube=<your kubeconfig>`. It asks before every
  command, stops at the first failure and writes the times. A word in braces, such as `{kube}`, is a setting.
- **Afterwards:** put the record into the pull request that writes the date into the [inventory](README.md).
- Two prod servers lost at once are not stopped on purpose: `etcd-restore` on test shows the same runbook without an outage (S29.4).
- The WireGuard capture (S1.3) and the records of rights are steps 11 to 13 and 17 of the [closing record](../m-web-closing.md).

| # | Drill | Stories | Where | Downtime |
| --- | --- | --- | --- | --- |
| 1 | [backup-lock](#backup-lock): Prove that a locked copy cannot be deleted | S36.13, S36.14, S39.6 | R2 | none |
| 2 | [state-restore](#state-restore): Restore the Pulumi state with the key of one custodian | S1.14, S39.6 | your computer | none |
| 3 | [sealing-escrow](#sealing-escrow): Store the sealing key of test for the custodians and open it again | S39.9 | your computer and R2 | none |
| 4 | [break-glass](#break-glass): Reach a root shell when Cloudflare Access is away | S38.3 | rehearsal-1 | test is away for 10 to 15 minutes (an estimate) |
| 5 | [acceptance-test](#acceptance-test): Measure the disk and the CPU steal of the test server | S38.10 | rehearsal-1 | none; writes are slower for about two minutes |
| 6 | [etcd-restore](#etcd-restore): Turn the test cluster back to a snapshot from R2 | S1.13, S39.13 | rehearsal-1 | test is away for about 15 minutes (an estimate) |
| 7 | [rebuild](#rebuild): Wipe the test server and build it again from git | S1.12, S1.13, S39.9, S39.11 | rehearsal-1 | test is away until the end, about 30 minutes to 2 hours (an estimate). **Everything on the server is lost**, also its databases and its kube access |
| 8 | [locked-restore](#locked-restore): Restore PostgreSQL from the locked copy only | S36.14 | R2 and the test cluster | none: the restore makes a second database |
| 9 | [disaster-rebuild](#disaster-rebuild): Rebuild everything with data within 4 hours | S39.13, S1.13 | rehearsal-1; main is not touched | test is away for up to 4 hours. **Everything on the server is lost** |
| 10 | [tunnel-pod](#tunnel-pod): Lose one tunnel pod in prod | S1.11, S38.3 | prod | none expected: the other pod answers |
| 11 | [node-loss](#node-loss): Stop one prod server | S29.4, S3.7, S1.7, S38.10 | prod, one server at a time | visitors may see errors for up to 5 minutes |

## backup-lock

Prove that a locked copy cannot be deleted.

- **Needs:** an R2 token with Object Read & Write for the bucket `backups-copy-locked` only; its key pair in `COPY_ACCESS_KEY_ID` and `COPY_SECRET_ACCESS_KEY`, and `R2_ACCOUNT_ID`
- **Downtime:** none
- **Way back:** nothing to undo: one empty object stays until its lock ends after 30 days
- **Stop if:** the script says that the bucket has no lock: then a copy is not safe, and `docs/r2-buckets.md` shows the lock to repair

1. See what it would do.

   ```bash
   uv run python scripts/backup_copy.py lock
   ```

2. Write one empty object and try to delete it. The delete must be refused.

   ```bash
   uv run python scripts/backup_copy.py lock --go
   ```

3. Revoke the token in the Cloudflare dashboard, unless the backup copy uses it.

## state-restore

Restore the Pulumi state with the key of one custodian.

- **Needs:** the copy of [Custody](../custody.md) switched on, one custodian with the private key as a file, `gpg` and Pulumi, a token that reads `pulumi-state-backup` in `CUSTODY_ACCESS_KEY_ID` and `CUSTODY_SECRET_ACCESS_KEY`, `R2_ACCOUNT_ID`, and the provider credentials of the stack for the preview
- **Downtime:** none
- **Way back:** nothing to undo: the restored state is in a private folder that the script deletes
- **Stop if:** the script says that a copy is old or damaged: find out why the daily job did not alert
- **Stop if:** the preview shows a difference: do not apply anything, compare it with the last drift check

1. Check that the newest copies are younger than 24 hours and whole.

   ```bash
   uv run python scripts/custody.py state-check
   ```

2. Restore test and preview it.

   ```bash
   uv run python scripts/custody.py state-drill --stack test --identity {identity}
   ```

3. Restore prod and preview it.

   ```bash
   uv run python scripts/custody.py state-drill --stack prod --identity {identity}
   ```

## sealing-escrow

Store the sealing key of test for the custodians and open it again.

- **Needs:** two custodians in `pulumi/clusters/custodians.json`, the offline bundle of test with its passphrase, an R2 token with Object Read & Write for `key-escrow` only in `CUSTODY_ACCESS_KEY_ID` and `CUSTODY_SECRET_ACCESS_KEY`, `R2_ACCOUNT_ID`, and an empty private folder on an encrypted disk
- **Downtime:** none
- **Way back:** none: `key-escrow` never deletes an object. A wrong key is refused before the write
- **Stop if:** the script says that the fingerprint is not `sealingCertSha256`: you hold the bundle of another key

1. Check the offline bundle.

   ```bash
   make cluster-secrets-verify-escrow ENV=test ESCROW_DIR={escrow_dir}
   ```

2. Store it.

   ```bash
   uv run python scripts/custody.py escrow-put --environment test --bundle {bundle}
   ```

3. Open it with the key of one custodian. The fingerprints must match.

   ```bash
   uv run python scripts/custody.py escrow-open --environment test --identity {identity} --escrow-dir {new_dir}
   ```

4. Revoke the token.

## break-glass

Reach a root shell when Cloudflare Access is away.

- **Needs:** the owner account of the Contabo panel, and the page Emergency access in `docs/kube-access.md`
- **Downtime:** test is away for 10 to 15 minutes (an estimate)
- **Way back:** leave the rescue system in the panel; the server starts normally
- **Stop if:** the disk cannot be mounted: leave the rescue system
- **Stop if:** after 30 minutes without a root shell: leave the rescue system and note the step

1. Start the rescue system of `rehearsal-1` in the Contabo panel.
2. Log in as root on the VNC console, and sign your key as steps 4 to 6 of Emergency access say.
3. Leave the rescue system, and wait until the node is Ready.

   ```bash
   kubectl --kubeconfig {kube} wait --for=condition=Ready node/rehearsal-1 --timeout=15m
   ```

## acceptance-test

Measure the disk and the CPU steal of the test server.

- **Needs:** kube access to test; read [First-week acceptance](first-week-acceptance.md) first, it has the way for prod, the load tests and the verdict
- **Downtime:** none; writes are slower for about two minutes
- **Way back:** delete the pod that the command made
- **Stop if:** the server is not Ready

1. The server must be Ready.

   ```bash
   kubectl --kubeconfig {kube} get nodes
   ```

2. Print the two commands of the disk test, and run them in a second terminal one after the other.

   ```bash
   uv run python scripts/node_acceptance.py commands --node rehearsal-1
   ```

3. Print the command of the CPU steal. It needs three days of metrics.

   ```bash
   uv run python scripts/node_acceptance.py commands --steal test
   ```

## etcd-restore

Turn the test cluster back to a snapshot from R2.

- **Needs:** kube access to test, the owner account of the Contabo panel, and [Restore etcd](etcd-restore-contabo.md) open next to this page
- **Downtime:** test is away for about 15 minutes (an estimate)
- **Way back:** take the previous snapshot as [A corrupt snapshot](etcd-restore-contabo.md#a-corrupt-snapshot) says; if none works, do the drill `rebuild`
- **Stop if:** the newest snapshot is older than 6 hours
- **Stop if:** the job on the console says `failed`: do not start k3s without a decision

1. Make a mark that the snapshot will hold.

   ```bash
   kubectl --kubeconfig {kube} create configmap drill-before -n default
   ```

2. Wait for the next snapshot, at 0, 6, 12 or 18 o'clock UTC, and note its name from the bucket `backups-etcd-rehearsal`.
3. Make a mark that the snapshot does not hold.

   ```bash
   kubectl --kubeconfig {kube} create configmap drill-after -n default
   ```

4. Steps 2 to 7 of Restore etcd with the name of the snapshot. Press y when you stop the server.
5. The server must be Ready again.

   ```bash
   kubectl --kubeconfig {kube} wait --for=condition=Ready node/rehearsal-1 --timeout=30m
   ```

6. The site must answer.

   ```bash
   make edge-tls-probe HOST=vilnacrmtest.com WAF=1
   ```

7. The first mark must be there.

   ```bash
   kubectl --kubeconfig {kube} get configmap drill-before -n default
   ```

8. Look for the second mark: it must not be in the list.

   ```bash
   kubectl --kubeconfig {kube} get configmap -n default
   ```

9. Remove the first mark.

   ```bash
   kubectl --kubeconfig {kube} delete configmap drill-before -n default
   ```

## rebuild

Wipe the test server and build it again from git.

- **Needs:** kube access to test, two approvers, the two copies of the drills `state-restore` and `sealing-escrow`, and no other open change of test
- **Downtime:** test is away until the end, about 30 minutes to 2 hours (an estimate). **Everything on the server is lost**, also its databases and its kube access
- **Way back:** there is no way back to the old disk. A failed first boot: the exit codes in [k3s node bootstrap](../k3s-node-bootstrap.md) name the cause, then the next generation
- **Stop if:** before the approval: the plan names another server or another change
- **Stop if:** test holds data that nobody has saved
- **Stop if:** after 2 hours without the site: note the step, and raise it to the owner

1. Open the pull request that changes only the `reinstall` entry of `rehearsal-1` in `pulumi/clusters/Pulumi.rehearsal.yaml`: `generation` one higher, `role: init`. Get it reviewed, and add the label `allow-destructive-infra-change`.
2. Comment `/pulumi test preview` on it. The plan must name one reinstall, `rehearsal-1`, with the new generation and the role `init`, and no other change.
3. Save a sealed secret of test, to prove that the new cluster opens it.

   ```bash
   kubectl --kubeconfig {kube} get sealedsecrets -A
   ```

4. Comment `/pulumi test up`. Press y at the moment when the first approval is given.
5. Give the second approval, for the reinstall, and wait until the run is green.
6. The site must answer.

   ```bash
   make edge-tls-probe HOST=vilnacrmtest.com WAF=1
   ```

7. Make your kube access again (Emergency access in `docs/kube-access.md`): the old certificate belongs to the old cluster.
8. Every application must be Synced and Healthy.

   ```bash
   kubectl --kubeconfig {kube} get applications -n argocd
   ```

9. Every sealed secret must be Synced: the new cluster has the old key.

   ```bash
   kubectl --kubeconfig {kube} get sealedsecrets -A
   ```

10. Fetch the weekly copy outside Cloudflare again, if it was on this server ([Backup copy](../backup-copy.md)).
11. Write the time into `docs/time-to-first-serve.md`.

## locked-restore

Restore PostgreSQL from the locked copy only.

- **Needs:** the databases of #905 in test, the copy of `backups-pg` switched on, an empty scratch bucket with its own token in `RESTORE_ACCESS_KEY_ID` and `RESTORE_SECRET_ACCESS_KEY`, the read token of `backups-copy-locked`, and `BACKUP_SSE_KEY`
- **Downtime:** none: the restore makes a second database
- **Way back:** delete the scratch database and the scratch bucket
- **Stop if:** the scratch bucket is not empty
- **Stop if:** the script names a bucket in use as the target

1. See what it would write.

   ```bash
   uv run python scripts/backup_copy.py restore --bucket backups-pg --before {before} --to-bucket {scratch}
   ```

2. Write it.

   ```bash
   uv run python scripts/backup_copy.py restore --bucket backups-pg --before {before} --to-bucket {scratch} --go
   ```

3. Restore the scratch bucket as [PostgreSQL restore](postgresql-restore.md) says, to a point in time after the newest base backup. Its checks must pass.
4. Delete the scratch database, the scratch bucket and its token.

## disaster-rebuild

Rebuild everything with data within 4 hours.

- **Needs:** the drills `rebuild` and `locked-restore` passed, and the databases of #905 and Kafka of #902 in test
- **Downtime:** test is away for up to 4 hours. **Everything on the server is lost**
- **Way back:** the same as in `rebuild`
- **Stop if:** the newest base backup of test is not in R2
- **Stop if:** after 4 hours: note the step that cost the time, and the owner decides

1. Open the pull request that changes only the `reinstall` entry of `rehearsal-1` in `pulumi/clusters/Pulumi.rehearsal.yaml`: `generation` one higher, `role: init`. Get it reviewed, and add the label `allow-destructive-infra-change`.
2. Comment `/pulumi test preview` on it. The plan must name one reinstall, `rehearsal-1`, with the new generation and the role `init`, and no other change.
3. Comment `/pulumi test up`. Press y at the moment when the first approval is given.
4. Give the second approval, and wait until the run is green.
5. Restore the databases ([PostgreSQL restore](postgresql-restore.md)). Kafka starts empty.
6. The site must answer.

   ```bash
   make edge-tls-probe HOST=vilnacrmtest.com WAF=1
   ```

7. Write the times into the table of [Site loss](site-loss.md#times).

## tunnel-pod

Lose one tunnel pod in prod.

- **Needs:** kube access to prod; do the same in test first, with the host `vilnacrmtest.com`
- **Downtime:** none expected: the other pod answers
- **Way back:** nothing to undo: the Deployment starts a new pod
- **Stop if:** only one pod of the tunnel is Ready before you begin

1. Two pods must be Ready, on two servers.

   ```bash
   kubectl --kubeconfig {kube} get pods -n cloudflared -o wide
   ```

2. In a second terminal: `make measure-site HOST=vilnacrm.com MINUTES=10`
3. Delete one of them.

   ```bash
   kubectl --kubeconfig {kube} delete pod -n cloudflared {pod}
   ```

4. When the measurement ends, no answer may have failed.

## node-loss

Stop one prod server.

- **Needs:** kube access to prod, the owner account of the Contabo panel, a quiet hour, [Node loss](node-loss.md) open next to this page. Run it once for each of main-1, main-2 and main-3, with the path through another server
- **Downtime:** visitors may see errors for up to 5 minutes
- **Way back:** start the server in the panel, and remove the taint if you set it
- **Stop if:** before: not all three servers are Ready, or the newest etcd snapshot is older than 6 hours
- **Stop if:** the site gives bad answers for more than a minute: start the server at once
- **Stop if:** never stop a second server

1. All three servers must be Ready.

   ```bash
   kubectl --kubeconfig {kube} get nodes
   ```

2. In a second terminal: `make measure-site HOST=vilnacrm.com MINUTES=60`
3. Stop {node} in the Contabo panel. Press y at that moment.
4. The site must answer.

   ```bash
   make edge-tls-probe HOST=vilnacrm.com WAF=1
   ```

5. Wait until every Deployment is whole again. Press y at that moment.
6. With databases: the newest row before the stop must be on the standby.
7. Start the server in the panel, and wait for it.

   ```bash
   kubectl --kubeconfig {kube} wait --for=condition=Ready node/{node} --timeout=15m
   ```

8. Stop the measurement, and note its longest gap.
