# PRD: issue-417-crm-platform

The platform side of the CRM deployment, prepared and at first switched off. Traces: epic E18 of
`specs/issue-307-k8s-native-platform/epics.md`, FR-29 (tenancy), FR-48 (canary), FR-106 (quota), and
https://github.com/VilnaCRM-Org/crm/issues/417. Design: `architecture.md`. Launch order: `docs/crm-launch.md`.

| ID | Requirement | Proof |
| --- | --- | --- |
| R1 | `crm` is a tenant like `website`: namespaces, quota, network policies, projects. A deploy switch goes on only with its step of `docs/crm-launch.md`: test with step 7, prod with step 13 | TN and PT checks, `test_platform_tenancy.py` |
| R2 | No workload, route, DNS record, Cloudflare rule or promotion starts by the first merge (#901) | Renders of edge, holding page, observability, status page, namespaces, cloudflared and argo-rollouts equal those of `main`; the stacks had no `edgeCache.app`; workflow contract tests |
| R3 | The CRM has a rollouts controller with rights only in its own namespaces | PT015 pins, `test_platform_tree.py`, helm-unittest |
| R4 | Admission: no Secret in the CRM namespaces; its controller may create only the load Job. Each rollouts controller can be bound only in the namespaces of its own service | helm-unittest, `test_platform_admission.py` |
| R5 | Each promotion, watch and rollback run serves one service, with its own switch, token, artifact and concurrency group. Website names stay the same | `test_promote_workflow_contract.py` |
| R6 | Site probe and merge-origin check know the CRM | `test_site_probe.py`, `test_release_origin.py` |
| R6a | A broken file in one service repository does not end the release run of the other | `test_release_http.py`, `test_release_pr.py` |
| R7 | The edge checker accepts the CRM on `app` only, and on the load entry point only after that | `test_platform_edge.py` |
| R8 | The holding page can lose its last host without a manual prune | helm-unittest of `parked` |
| R9 | The cache rule for `app.<zone>/static/` is ready behind a switch, in the program and in the guard | the two edge-cache suites |
| R10 | The loss of one controller's metrics is not hidden by the other | helm-unittest of the rules |
| R11 | One page has the order, the owner of each step, the way back and the capacity numbers | `docs/crm-launch.md` |

| ID | Quality |
| --- | --- |
| N1 | Least privilege: no ClusterRole, no cluster-scoped kind, no right before it is needed |
| N2 | No threshold, check or protected setting is weakened |
| N3 | 100 percent branch coverage of the covered Python modules |
| N4 | Images and charts stay pinned by digest |
| N5 | No AWS resource, no secret, no live change |
