# Architecture: issue-417-crm-platform

| # | Decision | Reason | Rejected |
| --- | --- | --- | --- |
| 1 | A second Argo Rollouts controller, add-on `argo-rollouts-crm` | v1.10.2 watches one namespace or all. The website keeps its controller untouched | One controller with cluster-wide rights: it could write the workloads of every namespace |
| 2 | `deploy.test: false` until the launch, although the switch alone would do nothing | The first `release.yaml` would otherwise deploy into a namespace without a controller | `true` now, as `website` has it |
| 3 | One `promote.yml` with two schedules | `scripts/promote.py` trusts state only from runs of this file, and pull request 899 edits that script | A copy of the workflow |
| 4 | The variable of the switch is chosen by an index, `vars[...]` | `a && b \|\| c` would fall back to the switch of the website when the one of the CRM is empty | |
| 5 | Live values of the edge and of the observability stack stay as they are | A change restarts Traefik during the launch of the website | |
| 6 | `parked` in the holding page | `app` is its last host. An empty host list fails the render, and switching the add-on off leaves the route in place | Prune by hand, which needs kube credentials that nobody has |
| 7 | The cache rule is a second rule in the same ruleset | Cloudflare allows one ruleset for each phase of a zone | |

The later changes (pull requests A and B of `docs/crm-launch.md`) were applied to a scratch copy for test and prod.
`platform_tree.py check`, `platform_tenancy.py check` and `platform_edge.py check` passed after each of the four.
The chart tests that compare committed values must change with them.
