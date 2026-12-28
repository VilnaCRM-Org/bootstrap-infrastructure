# Run summary

2026-12-28, base `21d8b1a0d`. The checks are listed in the two pull requests, with what was not run.

| Step | Result |
| --- | --- |
| Research, brief, requirements, architecture, stories, readiness | Written. The readiness review by another person or session is **open** |
| Stories 1 to 5 | Done, first pull request |
| Story 6, the stores | Done, second pull request, three commits |
| Review of code, requirements and security | Only by the author so far. The independent ones are **open** |
| Merge and look at the clusters | **Open**: not before #993 to #997 |

## What came up while building

- The check of the exemptions (`platform/addon-exemptions.yaml`) refused seven old entries of Argo CD,
  because it has requests now. They are removed.
- PT009 allowed only one pod for each part of Argo CD. It now asks for exactly two of the repo-server and the
  ApplicationSet controller in prod, and one elsewhere.
- The budget of vmalert could not come from its operator, which has no right to write one.
- Two pods of the cluster view and of the release report do not fit into the memory plan. They stay at one.

## After the merge

1. `databases` and `observability` are Synced at the merged commit; if not, wait for the next commit on `main`.
2. Read the audit again. Expected are 49 findings in test and 30 in prod, then 43 and 20 with the stores.
3. For a day, look at the throttled CPU periods of Traefik, cloudflared, Argo CD and VictoriaMetrics.
