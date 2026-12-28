# Run summary

2026-12-28 to 2026-12-29, base `a78125c91`. The checks are listed in the pull requests, with what was not run.

| Step | Result |
| --- | --- |
| Research, brief, requirements, architecture, stories, readiness | Written |
| Stories 1 to 5 | Done, first pull request |
| Story 6, the stores | Done as one pull request, now split into three |
| Acceptance review by another session | FAIL on 2026-12-29 for the first version; the points are fixed below, the second look is **open** |
| Security review by another session | First part PASS for the head `8934b7f33` only; stores PASS on content, not as one merge. The new heads are **open** |
| Canary E2E | Success at `662c31374`, [run 52391168213](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/52391168213) |
| Rollout of three-node stores under load | Done on GitHub runners, [the numbers](architecture.md#the-second-part-the-stores) |
| Merge and look at the clusters | **Open**: not before #996 and #997 |

## What came up while building

- The check of the exemptions (`platform/addon-exemptions.yaml`) refused seven old entries of Argo CD,
  because it has requests now. They are removed.
- PT009 allowed only one pod for each part of Argo CD. It now asks for exactly two of the repo-server and the
  ApplicationSet controller in prod, and one elsewhere.
- The budgets of vmalert and vmagent could not come from their operator, which has no right to write one.

## What the reviews changed

| Point | Now |
| --- | --- |
| Memory was a reason for one pod | Two vmagents and two release reports in prod; three shares of the plan grew ([Memory](architecture.md#memory)) |
| Argo CD requested half of its use | The requests equal the use, and the special case in the budget check is gone |
| A cold repo-server could be killed by its liveness probe | 30 seconds between looks, 10 seconds for an answer, ten failures |
| An empty render passed the gate | GR006 finds it, for each environment |
| `cpu: "0"`, a spread for other pods, unknown kinds, no containers, added containers of an operator's pod passed | Each is a finding, with a negative test |
| A reason for test covered prod too | `env: test`; eight old entries needed it |
| Exceptions were only counted | [exceptions.md](exceptions.md) names each |

## After the merge

1. `databases` and `observability` are Synced at the merged commit. If one is not, its project came too late: any commit on
   `main` at least 15 minutes later starts it again.
2. Read the audit again. Expected are 50 findings in test and 31 in prod, then 44 and 21 with the stores.
3. For a day, look at the throttled CPU periods of Traefik, cloudflared, Argo CD and VictoriaMetrics.
