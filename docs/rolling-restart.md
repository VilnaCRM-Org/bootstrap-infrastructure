# Rolling restart under load

NFR-5 asks that a restart loses no request (S7.12, issue 455). `scripts/platform_rolling_restart.py`
measures it for one service. It sends a steady load with k6, first without a restart, then with one,
and compares.

| Rule | Fails when |
| --- | --- |
| RR001 | `maxUnavailable` is above 0 or missing, or the strategy is `Recreate`. The load does not start |
| RR002 | An accepted request got no answer, or the edge had no pod for it (502 or 504) |
| RR003 | The error ratio is not under max(0.5 percent, 2 times the ratio without a restart) |
| RR004 | k6 sent too few requests, or the restart took longer than the load: nothing is proven |

## Measure a service in test

```bash
python scripts/platform_rolling_restart.py --kubeconfig <file> measure --namespace website-test --name website --url https://vilnacrmtest.com/
```

It restarts every pod of the service. It makes the namespace `restart-load` for k6 and deletes it.
`--rate` (20 requests a second) and `--seconds` (40) set the load. A namespace that does not end with
`-test` needs `--allow-namespace`: never use it for prod without the owner.

Know before the first run:

- A Rollout restarts through its field `restartAt`, a Deployment through `kubectl rollout restart`.
  **The path for a Rollout has not run on a cluster yet**, only the one for a Deployment. Argo Rollouts
  replaces pods in its own way there, so read the first result with care.
  It works for the gateway only: the other controllers of Argo Rollouts may not evict a pod
  ([why](platform-tree.md)), so for them it needs that right first, in a review of its own.
- The load goes through the edge, so limits of Cloudflare can answer with 429. They count as errors.
- The person needs the right to create a namespace and to change the workload.

## Self-test

On a throwaway cluster. It measures one good service and two bad ones, and fails unless it finds both.
`platform-ci.yml` runs it on k3d for a pull request.

```bash
python scripts/platform_rolling_restart.py --kubeconfig <file> self-test
```
