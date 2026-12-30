# Run summary

2026-12-28 to 2026-12-29, base `9909885e8`. The checks are listed in the pull requests, with what was not run.

| Step | Result |
| --- | --- |
| Research, brief, requirements, architecture, stories, readiness | Written |
| Stories 1 to 5 | Done, first pull request |
| Story 6, the stores | Done as one pull request, now split into three |
| Acceptance review by another session | FAIL on 2026-12-29 for the first version. Second look: `6de1d4b57` PASS with points, the stores FAIL on one setting (`switchoverDelay`). Third look: **PASS** for `94560916d` (this part) and `ee8ad02c7` (the stores), with small points, which are in now |
| Security review by another session | First part PASS for the head `8934b7f33` only; stores PASS on content, not as one merge. **PASS** on 2026-12-31 for `aed5ec512`, with `main` of #1028 merged in. Its three small points are for a later change: a projected token that is too long, the token of a CNPG `Cluster`, and `privileged` or `hostNetwork` |
| Canary E2E | Success at `662c31374`, [run 52391168213](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/52391168213) |
| Rollout of three-node stores under load | Done on GitHub runners, [the numbers](architecture.md#the-second-part-the-stores) |
| Merge and look at the clusters | **Open**: #1029 (the projects) goes first |

## What came up while building

- `platform/addon-exemptions.yaml` has seven entries for Argo CD without requests, and PT009 allows only one pod
  for each of its parts. Both stay until prod changes, and change with it.
- The budgets of vmalert and vmagent could not come from their operator, which has no right to write one.

## What the reviews changed

| Point | Now |
| --- | --- |
| Memory was a reason for one pod | Two vmagents and two release reports in prod; three shares of the plan grew ([Memory](architecture.md#memory)) |
| Argo CD requested half of its use | The requests equal the use in test. Prod has none until its own pull request, so its whole share counts there |
| Argo CD changed in both clusters at once | [Test first](architecture.md#argo-cd-test-first) |
| The projects came with their budgets | They are a commit of their own, `1dd0d4be7`, which can go first |
| A cold repo-server could be killed by its liveness probe | 30 seconds between looks, 10 seconds for an answer, ten failures |
| An empty render passed the gate | GR006 finds it, for each environment |
| `cpu: "0"`, a spread for other pods, unknown kinds, no containers, added containers of an operator's pod passed | Each is a finding, with a negative test |
| A reason for test covered prod too | `env: test`; eight old entries needed it |
| Exceptions were only counted | [exceptions.md](exceptions.md) names each |

## The merge, in this order

1. A quiet hour. Switch off five variables, that is, set them to `false`. The first four stop the promotions: `PROMOTION_AUTOMATION_ENABLED` (website),
   `CRM_PROMOTION_AUTOMATION_ENABLED`, `USER_SERVICE_PROMOTION_AUTOMATION_ENABLED` and
   `API_GATEWAY_PROMOTION_AUTOMATION_ENABLED`. The fifth, `RELEASE_AUTOMATION_ENABLED`, stops the releases: `release-pr.yml` could
   otherwise start a canary in test during the restarts. That holds for jobs that start later.
2. Check that nothing is under way: no run of `promote.yml` or `release-pr.yml` in progress (a soak is such a run), and no Rollout that
   is paused or progressing in test and prod.
3. **The projects first.** Commit `1dd0d4be7` alone, as an earlier pull request: `addon-databases`, `addon-logs`,
   `addon-observability`, `addon-release-report` and `addon-flags` may hold a PodDisruptionBudget. It restarts nothing. Wait until the root
   Application is Synced in test and prod.
4. Merge the first pull request, and not while the hourly restore drill of test runs: its pods and its admission policy get CPU limits here. In prod `databases`, `logs`, `observability` and `release-report` get their first budget; flags is off.
5. Do the checks below, then set all five back to `true`.

## After the merge

Look at once, in both clusters:

- The public pages from outside: website, app, status page and what else the edge serves.
- `root`, `databases`, `logs`, `observability` and `release-report` are Synced and healthy.
- In prod Traefik and cloudflared have 2 of 2 pods ready.
- No container ends with `OOMKilled`, and no pod restarts again and again.
- New metrics arrive again after the metric store has restarted.
- `NodeCpuMissing` may fire in prod, mostly for `main-3`. That is the new alert and no fault of the merge.

Then:

1. `databases`, `logs`, `observability` and `release-report` are Synced at the merged commit, in test and prod. If the projects came
   in the same merge and one of them is not, its project came too late: any commit on `main` at least 15 minutes later starts it again.
2. Read the audit again. Expected are 50 findings in test and 64 in prod; after the stores and Argo CD in prod 44 and 22.
   One more than in the table: the reader of the logs has one pod and came after the audit.
3. For a day, watch the containers with a new limit, first Traefik, cloudflared, VictoriaMetrics and, in test, Argo CD: in the
   cluster view their CPU and memory against the limit, their restarts and `OOMKilled`. The limits rest on one look at rest.
   **Throttled CPU periods are not collected**: that needs the right to read the metrics of the kubelet, an owner decision. Until then
   an admin reads them for one node:

```bash
kubectl get --raw /api/v1/nodes/main-3/proxy/metrics/cadvisor | grep -E 'container_cpu_cfs_(throttled_)?periods_total'
```

## Way back

- **One container is too tight:** raise or remove its limit in the values of its add-on, with the reason. Do not revert the rest.
- **More is wrong:** revert everything except `platform/projects`. An Application whose project no longer allows its
  PodDisruptionBudget cannot sync the revert. Revert the projects later, when no budget is left, or not at all.
