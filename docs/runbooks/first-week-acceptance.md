# First-week acceptance tests

Issue [#758](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/758) (S38.10). Are the servers good enough to pay for 12
months in advance? The five tests and their limits come from section 10.6 of
[the strategy](../../specs/issue-307-k8s-native-platform/migration-strategy.md). **Until the record says that all passed, the servers stay
on the monthly term.**

| | |
| --- | --- |
| Owner | `@Kravalg` runs the tests and signs the term |
| Downtime | None for tests 1 to 3. Tests 4 and 5 are other runbooks with their own downtime |
| Time | About 2 minutes a server, a wait of three days, then about 5 minutes |
| Way back | Nothing to undo: only temporary files. If a command was cut off, see [Clean up](#clean-up) |
| State | Never run on a real server. On 2026-12-25 the commands inside the pods and the check ran against real `fio`, `pg_test_fsync`, k6 and VictoriaMetrics in containers |

`kubectl` needs [personal kube credentials](../cloudflare-access.md#personal-kube-credentials). Run everything in a checkout of `main`, and
begin with `rehearsal-1`.

## Stop

- The site gives bad answers, or a server is not `Ready`: press Ctrl-C, [clean up](#clean-up) and stop.
- **Never test two prod servers at the same time.** etcd needs a fast disk on two of three.
- Not during a release, a backup (on the hour at 00, 06, 12 and 18 UTC) or another drill.

## 1. Disk

Both programs do what etcd and PostgreSQL do all day: a small write, then wait until it is on the disk. `fio` writes 256 MiB at most and
ends after 60 seconds at the latest, `pg_test_fsync` writes one file of 16 MiB for about 40 seconds. There is one writer, so etcd stays
usable, but its writes can get slower for that time. The pod has all rights on the server, so use only the printed commands.

1. `mkdir -p ~/acceptance`
2. Print the two commands for one server, and run them **one after the other**:

   ```bash
   uv run python scripts/node_acceptance.py commands --node rehearsal-1
   ```

3. Move the results: `mv fio-*.json fsync-*.txt ~/acceptance/`
4. See that every server is `Ready`, then do the same for `main-1`, `main-2` and `main-3`:

   ```bash
   kubectl get nodes
   ```

`fio` comes from the signed package of Alpine while the pod runs, because the project has no image of its own. If `apk` does not find the
version any more, change `FIO_PACKAGE` in the script. The PostgreSQL image is the one of the databases add-on.

## 2. CPU steal

The platform collects the numbers itself, so wait until the servers ran for three days, one of them with the k6 tests. Test keeps its metrics for
only three days, so take the samples at once.

1. In a second terminal, for each cluster:

   ```bash
   kubectl -n observability port-forward service/vmsingle-metrics 8428:8428
   ```

2. Print the command, run it in `~/acceptance`, and do the same with `prod`:

   ```bash
   uv run python scripts/node_acceptance.py commands --steal test
   ```

## 3. Load

Run the k6 profiles `smoke`, `average` and `stress` of a service against **test**, never against prod, while
`make measure-site HOST=vilnacrm.com` runs. Save each with `--summary-export` as `k6-smoke.json`, `k6-average.json` and
`k6-stress.json` in `~/acceptance`. The limits are the thresholds in the k6 script of the service; a profile without a threshold for
`http_req_duration` fails.

## 4 and 5. Node loss and full restore

Do them as [Node loss](node-loss.md) and [Site loss](site-loss.md) say. Then write the numbers into `~/acceptance/drills.json`:

```json
{
  "nodeLoss": {
    "main-1": {"seconds": 0, "lostWrites": 0},
    "main-2": {"seconds": 0, "lostWrites": 0},
    "main-3": {"seconds": 0, "lostWrites": 0}
  },
  "restore": {"seconds": 0, "checksumsEqual": false}
}
```

## The verdict

```bash
uv run python scripts/node_acceptance.py check ~/acceptance --output ~/acceptance/record.md
```

A missing or unreadable result counts as failed. Give the record to Claude for the repository.

| Test | Limit | Where the limit comes from |
| --- | --- | --- |
| Sync latency of `fio` | p99 below 10 ms | **Proposal.** Section 10.6 leaves it to a spike that was never run. This is the [recommendation for etcd](https://docs.redhat.com/en/documentation/openshift_container_platform/4.22/html/etcd/etcd-practices) |
| Sync writes of `fio` and `pg_test_fsync` | 500 a second or more | **Proposal**, the same page: 500 for a cluster under load |
| CPU steal | Not 5 % or more for 15 minutes, with 90 % of the samples of three days | 10.6; the 15 minutes are those of the alert `NodeCpuSteal`, which fires above 10 % |
| k6 | Every threshold of the service | 10.6 |
| Node loss | 300 seconds, no lost write | NFR-39 |
| Restore | Equal checksums; the time is only recorded | 10.6 |

- **Failed:** the servers stay on the monthly term, and a plan change is opened: a bigger plan, another region or another provider.
- **Passed:** the owner changes the term in the Contabo panel. Then a pull request puts the record into `specs/` and the new
  price into `pulumi/clusters/cost-ledger.json`. The ledger has the 12-month prices as a scenario already.

## Clean up

The commands delete their files. If one was cut off, look for a file that stayed, delete it, and then delete the finished debug pods:

```bash
NODE=rehearsal-1
IMAGE=docker.io/library/python:3.14.10-alpine3.24@sha256:5862d971d1f0ae26b258cefa4e893556b1d3aba81bd2ff30888704ad378bab67
```

```bash
kubectl debug "node/$NODE" --profile=sysadmin --quiet -i --image="$IMAGE" -- sh -c 'rm -fv /host/var/tmp/vilna-fio.tmp /host/var/tmp/vilna-fsync.tmp'
```

```bash
kubectl get pods -o name | grep "^pod/node-debugger-" | xargs -r kubectl delete
```
